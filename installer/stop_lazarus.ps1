# Cierra todos los procesos de Lazarus antes de instalar, actualizar o desinstalar.
#
# Busca:
#   1. Procesos cuyo ejecutable está dentro de la carpeta de instalación (python.exe, pythonw.exe).
#   2. Procesos de Python (python, python3, pythonw, py) que ejecutan Lazarus desde otra carpeta
#      (launcher.py, streamlit run ... app.py de Lazarus).
#   3. Procesos de Claude Code lanzados por Lazarus, aunque su proceso padre ya no exista
#      (huérfanos): se reconocen por las opciones con que Lazarus los ejecuta.
#   4. El proceso anotado en %USERPROFILE%\.lazarus\launcher.port.
# Después cierra también todos sus procesos hijos.
#
# Salida: una línea por proceso cerrado. Código de salida = cantidad de procesos que siguen vivos.
param([Parameter(Mandatory = $true)][string]$InstallDir)

$ErrorActionPreference = 'SilentlyContinue'
$install = [IO.Path]::GetFullPath($InstallDir).TrimEnd('\') + '\'
$all = @(Get-CimInstance Win32_Process)
$targets = @{}

function Add-Target($p, $why) {
    if ($p -and $p.ProcessId -ne $PID -and -not $targets.ContainsKey([int]$p.ProcessId)) {
        $targets[[int]$p.ProcessId] = "$($p.Name) (PID $($p.ProcessId)): $why"
    }
}

foreach ($p in $all) {
    $exe = [string]$p.ExecutablePath
    $cmd = [string]$p.CommandLine
    if ($exe -and $exe.StartsWith($install, [StringComparison]::OrdinalIgnoreCase)) {
        Add-Target $p 'programa de Lazarus'
    }
    elseif ($p.Name -match '^(python|python3|pythonw|py)(\d+(\.\d+)?)?\.exe$' -and
            ($cmd -match 'lazarus[\\/]+launcher\.py' -or ($cmd -match 'streamlit' -and $cmd -match 'lazarus'))) {
        Add-Target $p 'Lazarus ejecutado con Python'
    }
    elseif ($p.Name -match '^(claude|node)\.exe$' -and
            $cmd -match 'Bash,Edit,Write,Read,Glob,Grep,WebFetch') {
        Add-Target $p 'Claude Code lanzado por Lazarus'
    }
}

$portFile = Join-Path $env:USERPROFILE '.lazarus\launcher.port'
if (Test-Path $portFile) {
    $parts = (Get-Content $portFile -Raw) -split '\s+'
    if ($parts.Count -gt 1) {
        $p = $all | Where-Object { $_.ProcessId -eq [int]$parts[1] }
        if ($p -and $p.Name -match '^python') { Add-Target $p 'servidor anotado por Lazarus' }
    }
}

# Hijos de los procesos encontrados (por ejemplo, claude.exe lanzado por pythonw.exe).
do {
    $added = $false
    foreach ($p in $all) {
        if ($targets.ContainsKey([int]$p.ParentProcessId) -and -not $targets.ContainsKey([int]$p.ProcessId) -and
            $p.ProcessId -ne $PID) {
            Add-Target $p 'proceso abierto por Lazarus'
            $added = $true
        }
    }
} while ($added)

foreach ($id in $targets.Keys) {
    Write-Output "Cerrando $($targets[$id])"
    Stop-Process -Id $id -Force
}

# Esperar a que Windows libere los archivos.
$deadline = (Get-Date).AddSeconds(15)
do {
    Start-Sleep -Milliseconds 500
    $alive = @($targets.Keys | Where-Object { Get-Process -Id $_ -ErrorAction SilentlyContinue })
} while ($alive.Count -gt 0 -and (Get-Date) -lt $deadline)

foreach ($id in $alive) { Write-Output "No se pudo cerrar: $($targets[$id])" }
if ($targets.Count -eq 0) { Write-Output 'No había procesos de Lazarus abiertos.' }
if (Test-Path $portFile) { Remove-Item $portFile -Force }
exit $alive.Count
