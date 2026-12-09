; Instalador de Lazarus para Windows (requiere permisos de administrador).
; Se compila con installer/build.sh (makensis). Requiere ../build/stage con python/ y app/.

Unicode true
!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "x64.nsh"

!ifndef VERSION
  !define VERSION "0.1.0"
!endif
!ifndef PAYLOAD
  !define PAYLOAD "..\build\payload.zip"   ; zip con las carpetas python y app
!endif
!ifndef OUTFILE
  !define OUTFILE "..\dist\Lazarus-Setup-${VERSION}.exe"
!endif

Name "Lazarus"
OutFile "${OUTFILE}"
InstallDir "$PROGRAMFILES64\Lazarus"
InstallDirRegKey HKLM "Software\Lazarus" "InstallDir"
RequestExecutionLevel admin
SetCompressor /SOLID lzma
SetCompressorDictSize 64
BrandingText "Lazarus ${VERSION}"
VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "Lazarus"
VIAddVersionKey "FileDescription" "Instalador de Lazarus"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "Proyecto AWS re/Start"

!define MUI_ICON "lazarus.ico"
!define MUI_UNICON "lazarus.ico"
!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TITLE "Instalar Lazarus ${VERSION}"
!define MUI_WELCOMEPAGE_TEXT "Lazarus busca vacantes, las compara con su CV y escribe cartas de presentación.$\r$\n$\r$\nLa instalación se hace con permisos de administrador. Incluye Python y todas las librerías.$\r$\n$\r$\nRequisito aparte: un asistente de IA, Claude Code o Codex (ChatGPT). Si no hay ninguno, el instalador le pregunta con cuál tiene suscripción e instala el CLI correspondiente.$\r$\n$\r$\nSi Lazarus está abierto, el instalador lo cierra."
!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_FUNCTION LaunchLazarus
!define MUI_FINISHPAGE_RUN_TEXT "Abrir Lazarus"

!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "Spanish"

; Cierra Lazarus y TODO su árbol de procesos (python/pythonw del runtime y cualquier proceso
; cuya línea de comando referencie la carpeta de instalación), para no dejar huérfanos que
; bloqueen el reemplazo de archivos. Mata por árbol (taskkill /T) para incluir procesos hijos.
!macro STOP_LAZARUS
  DetailPrint "Cerrando Lazarus y sus procesos si están abiertos..."
  nsExec::ExecToLog `"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -Command "$$d='$INSTDIR'; Get-CimInstance Win32_Process -Filter 'Name=''python.exe'' or Name=''pythonw.exe''' -EA SilentlyContinue | ? { $$_.ExecutablePath -like ($$d+'\python\*') -or $$_.CommandLine -like ('*'+$$d+'*') } | % { & "$$env:SystemRoot\System32\taskkill.exe" /F /T /PID $$_.ProcessId 2>$$null }"`
  Pop $1
  Sleep 2500
!macroend

Function LaunchLazarus
  Exec '"$INSTDIR\python\pythonw.exe" "$INSTDIR\app\launcher.py"'
FunctionEnd

; El setup del asistente de IA (detección, elección e instalación) se hace en el asistente de
; primera ejecución DENTRO de la app, que corre como el usuario: así no se interrumpe la barra de
; progreso con diálogos y la instalación del CLI no corre elevada (cierra SEC-011). El instalador
; solo copia los archivos.

Section "Lazarus" SecMain
  SectionIn RO
  SetShellVarContext all
  !insertmacro STOP_LAZARUS
  ; Una actualización reemplaza el programa. Los datos del usuario (~/.lazarus) no se tocan.
  RMDir /r "$INSTDIR\app"
  RMDir /r "$INSTDIR\python"
  SetOutPath "$INSTDIR"
  File "lazarus.ico"
  InitPluginsDir
  SetCompress off
  File "/oname=$PLUGINSDIR\payload.zip" "${PAYLOAD}"
  SetCompress auto

  DetailPrint "Extrayendo Python y la aplicación (puede tardar un minuto)..."
  ${DisableX64FSRedirection}
  ${If} ${FileExists} "$WINDIR\System32\tar.exe"
    nsExec::ExecToLog '"$WINDIR\System32\tar.exe" -xf "$PLUGINSDIR\payload.zip" -C "$INSTDIR"'
    Pop $0
    ${EnableX64FSRedirection}
  ${Else}
    ${EnableX64FSRedirection}
    DetailPrint "tar.exe no existe en este Windows. Uso Expand-Archive (más lento)..."
    nsExec::ExecToLog '"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -Command "Expand-Archive -LiteralPath \"$PLUGINSDIR\payload.zip\" -DestinationPath \"$INSTDIR\" -Force"'
    Pop $0
  ${EndIf}
  ${If} $0 != 0
    MessageBox MB_ICONSTOP "No pude extraer todos los archivos (código $0).$\r$\n$\r$\nCierre Lazarus y cualquier ventana de Python, y ejecute el instalador otra vez."
    Abort
  ${EndIf}
  Delete "$PLUGINSDIR\payload.zip"
  ${IfNot} ${FileExists} "$INSTDIR\python\pythonw.exe"
  ${OrIfNot} ${FileExists} "$INSTDIR\app\launcher.py"
    MessageBox MB_ICONSTOP "No pude extraer los archivos de Lazarus (código $0)."
    Abort
  ${EndIf}

  CreateDirectory "$SMPROGRAMS\Lazarus"
  CreateShortcut "$SMPROGRAMS\Lazarus\Lazarus.lnk" "$INSTDIR\python\pythonw.exe" '"$INSTDIR\app\launcher.py"' "$INSTDIR\lazarus.ico" 0 SW_SHOWNORMAL "" "Abrir Lazarus"
  CreateShortcut "$SMPROGRAMS\Lazarus\Desinstalar Lazarus.lnk" "$INSTDIR\Uninstall.exe"
  CreateShortcut "$DESKTOP\Lazarus.lnk" "$INSTDIR\python\pythonw.exe" '"$INSTDIR\app\launcher.py"' "$INSTDIR\lazarus.ico" 0 SW_SHOWNORMAL "" "Abrir Lazarus"

  WriteUninstaller "$INSTDIR\Uninstall.exe"
  WriteRegStr HKLM "Software\Lazarus" "InstallDir" "$INSTDIR"
  !define UNINST "Software\Microsoft\Windows\CurrentVersion\Uninstall\Lazarus"
  WriteRegStr HKLM "${UNINST}" "DisplayName" "Lazarus"
  WriteRegStr HKLM "${UNINST}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKLM "${UNINST}" "Publisher" "Proyecto AWS re/Start"
  WriteRegStr HKLM "${UNINST}" "DisplayIcon" "$INSTDIR\lazarus.ico"
  WriteRegStr HKLM "${UNINST}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr HKLM "${UNINST}" "InstallLocation" "$INSTDIR"
  WriteRegDWORD HKLM "${UNINST}" "NoModify" 1
  WriteRegDWORD HKLM "${UNINST}" "NoRepair" 1
SectionEnd

Section "Uninstall"
  SetShellVarContext all
  !insertmacro STOP_LAZARUS
  RMDir /r "$INSTDIR\app"
  RMDir /r "$INSTDIR\python"
  RMDir /r "$INSTDIR\clis"
  Delete "$INSTDIR\lazarus.ico"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
  Delete "$SMPROGRAMS\Lazarus\Lazarus.lnk"
  Delete "$SMPROGRAMS\Lazarus\Desinstalar Lazarus.lnk"
  RMDir "$SMPROGRAMS\Lazarus"
  Delete "$DESKTOP\Lazarus.lnk"
  DeleteRegKey HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\Lazarus"
  DeleteRegKey HKLM "Software\Lazarus"
  ; Los datos del usuario (%USERPROFILE%\.lazarus: base, claves cifradas y logs) se conservan.
SectionEnd
