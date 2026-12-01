# Firma el instalador final con un certificado accesible desde el almacen de Windows.
# El proveedor conserva la clave privada en su token o servicio compatible con SignTool.
[CmdletBinding(SupportsShouldProcess, DefaultParameterSetName = 'Sign')]
param(
    [Parameter(Mandatory)]
    [string]$Installer,

    [Parameter(Mandatory, ParameterSetName = 'Sign')]
    [ValidatePattern('^[A-Fa-f0-9]{40}$')]
    [string]$CertificateThumbprint,

    [Parameter(ParameterSetName = 'Sign')]
    [ValidateSet('CurrentUser', 'LocalMachine')]
    [string]$CertificateStore = 'CurrentUser',

    [Parameter(ParameterSetName = 'Sign')]
    [uri]$TimestampUrl = 'http://timestamp.digicert.com',

    [Parameter(ParameterSetName = 'Sign')]
    [string]$OutputDirectory = (Join-Path $PSScriptRoot '..\dist\signed'),

    [Parameter(Mandatory, ParameterSetName = 'Verify')]
    [switch]$VerifyOnly,

    [string]$SignToolPath
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$inputPath = (Resolve-Path -LiteralPath $Installer).Path
if ([IO.Path]::GetExtension($inputPath) -ne '.exe') {
    throw 'El instalador debe ser un archivo .exe.'
}

if (-not $SignToolPath) {
    $sdkBin = Join-Path ${env:ProgramFiles(x86)} 'Windows Kits\10\bin'
    $tools = @(Get-ChildItem -Path "$sdkBin\*\x64\signtool.exe" -ErrorAction SilentlyContinue |
        Sort-Object { [version]$_.Directory.Parent.Name } -Descending)
    if ($tools.Count -eq 0) {
        throw 'No encontre SignTool. Instala Windows SDK o indica -SignToolPath.'
    }
    $SignToolPath = $tools[0].FullName
}
$SignToolPath = (Resolve-Path -LiteralPath $SignToolPath).Path

function Assert-Signature([string]$Path) {
    & $SignToolPath verify /pa /all /v /tw $Path
    if ($LASTEXITCODE -ne 0) {
        throw "La firma o su sello de tiempo no superaron la verificacion (codigo $LASTEXITCODE)."
    }
    $signature = Get-AuthenticodeSignature -LiteralPath $Path
    if ($signature.Status -ne 'Valid' -or -not $signature.TimeStamperCertificate) {
        throw 'Se requiere una firma confiable con sello de tiempo.'
    }
}

if ($VerifyOnly) {
    Assert-Signature $inputPath
    return
}

if ($TimestampUrl.Scheme -notin @('http', 'https') -or -not $TimestampUrl.Host) {
    throw 'El servidor de sello de tiempo debe ser una URL HTTP o HTTPS.'
}
$certificate = Get-Item -LiteralPath "Cert:\$CertificateStore\My\$CertificateThumbprint"
if (-not $certificate.HasPrivateKey) {
    throw 'El certificado no tiene acceso a su clave privada. Revisa el token o cliente del proveedor.'
}
if ($certificate.NotBefore -gt (Get-Date) -or $certificate.NotAfter -le (Get-Date)) {
    throw 'El certificado no esta vigente.'
}
$codeSigningOid = '1.3.6.1.5.5.7.3.3'
if ($codeSigningOid -notin @($certificate.EnhancedKeyUsageList | ForEach-Object { $_.ObjectId })) {
    throw 'El certificado debe permitir firma de codigo (Code Signing).'
}

$outputDir = [IO.Path]::GetFullPath($OutputDirectory)
$outputPath = Join-Path $outputDir ([IO.Path]::GetFileName($inputPath))
if (Test-Path -LiteralPath $outputPath) {
    throw "Ya existe $outputPath. No se reemplazan instaladores publicados."
}
if (-not $PSCmdlet.ShouldProcess($outputPath, "Firmar con $($certificate.Subject) y verificar")) {
    return
}

New-Item -ItemType Directory -Path $outputDir -Force | Out-Null
$temporaryPath = Join-Path $outputDir (".signing-" + [guid]::NewGuid().ToString('N') + '.exe')
try {
    Copy-Item -LiteralPath $inputPath -Destination $temporaryPath
    $signArgs = @('sign', '/sha1', $CertificateThumbprint, '/s', 'My',
        '/fd', 'SHA256', '/tr', $TimestampUrl.AbsoluteUri, '/td', 'SHA256', '/d', 'Lazarus')
    if ($CertificateStore -eq 'LocalMachine') { $signArgs += '/sm' }
    & $SignToolPath @signArgs $temporaryPath
    if ($LASTEXITCODE -ne 0) {
        throw "SignTool no completo la firma (codigo $LASTEXITCODE)."
    }
    Assert-Signature $temporaryPath
    $signature = Get-AuthenticodeSignature -LiteralPath $temporaryPath
    if ($signature.SignerCertificate.Thumbprint -ne $CertificateThumbprint) {
        throw 'El firmante no coincide con el certificado solicitado.'
    }
    Move-Item -LiteralPath $temporaryPath -Destination $outputPath
    $hash = (Get-FileHash -LiteralPath $outputPath -Algorithm SHA256).Hash.ToLowerInvariant()
    "$hash  $([IO.Path]::GetFileName($outputPath))" |
        Set-Content -LiteralPath "$outputPath.sha256" -Encoding ASCII
    Write-Output "Instalador firmado y verificado: $outputPath"
    Write-Output "Editor: $($signature.SignerCertificate.Subject)"
}
finally {
    if (Test-Path -LiteralPath $temporaryPath) {
        Remove-Item -LiteralPath $temporaryPath
    }
}
