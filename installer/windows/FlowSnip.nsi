; FlowSnip NSIS installer script
; Produces a wizard-style installer that installs to Program Files,
; creates a Start Menu shortcut, and optionally creates a Desktop shortcut.
;
; Build (from repo root, after PyInstaller has run):
;   makensis /DVERSION=1.0.0 installer\windows\FlowSnip.nsi

!define APP_NAME    "FlowSnip"
!define APP_EXE     "FlowSnip.exe"
!define PUBLISHER   "Rajesh Subramaniam"
!define WEBSITE     "https://github.com/rajeshsub/FlowSnip"
!define REG_KEY     "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_NAME}"

; VERSION is passed in on the makensis command line: /DVERSION=x.y.z
!ifndef VERSION
  !define VERSION "0.0.0"
!endif

Name            "${APP_NAME} ${VERSION}"
OutFile         "..\..\dist\FlowSnip-${VERSION}-windows-setup.exe"
InstallDir      "$PROGRAMFILES64\${APP_NAME}"
InstallDirRegKey HKLM "${REG_KEY}" "InstallLocation"
RequestExecutionLevel admin
SetCompressor   lzma

!include "MUI2.nsh"

; MUI settings
!define MUI_ABORTWARNING
!define MUI_ICON "..\..\assets\icon.ico"
!define MUI_UNICON "..\..\assets\icon.ico"

; Pages
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_LICENSE "..\..\LICENSE"
!define MUI_PAGE_CUSTOMFUNCTION_LEAVE RequireOwnFolder
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH

!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES

!insertmacro MUI_LANGUAGE "English"

; ---------------------------------------------------------------------------
; Install folder
; ---------------------------------------------------------------------------

; The uninstaller deletes _internal whole and Uninstall.exe by name, so neither
; may be another program's: take a new or empty folder, or FlowSnip's own. What
; an interrupted uninstall leaves behind counts as its own.
Function RequireOwnFolder
  ${If} ${FileExists} "$INSTDIR\${APP_EXE}"
    Return
  ${EndIf}
  FindFirst $0 $1 "$INSTDIR\*.*"
  ${DoWhile} $1 != ""
    ${If} $1 != "."
    ${AndIf} $1 != ".."
    ${AndIf} $1 != "_internal"
    ${AndIf} $1 != "Uninstall.exe"
      FindClose $0
      MessageBox MB_OK|MB_ICONEXCLAMATION "$INSTDIR already has other files in it.$\r$\n$\r$\nChoose a new or empty folder, for example $INSTDIR\${APP_NAME}." /SD IDOK
      SetErrorLevel 2
      Abort
    ${EndIf}
    FindNext $0 $1
  ${Loop}
  FindClose $0
FunctionEnd

; ---------------------------------------------------------------------------
; Sections
; ---------------------------------------------------------------------------

Section "FlowSnip (required)" SecMain
  SectionIn RO
  Call RequireOwnFolder  ; a silent install shows no folder page
  SetOutPath "$INSTDIR"
  ; The uninstaller deletes these two by name.
  File "..\..\dist\FlowSnip\${APP_EXE}"
  File /r "..\..\dist\FlowSnip\_internal"

  ; Start Menu shortcut
  CreateDirectory "$SMPROGRAMS\${APP_NAME}"
  CreateShortcut "$SMPROGRAMS\${APP_NAME}\${APP_NAME}.lnk" "$INSTDIR\${APP_EXE}"
  CreateShortcut "$SMPROGRAMS\${APP_NAME}\Uninstall ${APP_NAME}.lnk" "$INSTDIR\Uninstall.exe"

  ; Registry entries for Add/Remove Programs
  WriteRegStr   HKLM "${REG_KEY}" "DisplayName"     "${APP_NAME}"
  WriteRegStr   HKLM "${REG_KEY}" "DisplayVersion"  "${VERSION}"
  WriteRegStr   HKLM "${REG_KEY}" "Publisher"       "${PUBLISHER}"
  WriteRegStr   HKLM "${REG_KEY}" "URLInfoAbout"    "${WEBSITE}"
  WriteRegStr   HKLM "${REG_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr   HKLM "${REG_KEY}" "UninstallString" "$INSTDIR\Uninstall.exe"
  WriteRegDWORD HKLM "${REG_KEY}" "NoModify"        1
  WriteRegDWORD HKLM "${REG_KEY}" "NoRepair"        1

  WriteUninstaller "$INSTDIR\Uninstall.exe"
SectionEnd

Section "Desktop Shortcut" SecDesktop
  CreateShortcut "$DESKTOP\${APP_NAME}.lnk" "$INSTDIR\${APP_EXE}"
SectionEnd

; ---------------------------------------------------------------------------
; Descriptions
; ---------------------------------------------------------------------------

!insertmacro MUI_FUNCTION_DESCRIPTION_BEGIN
  !insertmacro MUI_DESCRIPTION_TEXT ${SecMain}    "Core FlowSnip application files (required)."
  !insertmacro MUI_DESCRIPTION_TEXT ${SecDesktop} "Add a shortcut to your Desktop."
!insertmacro MUI_FUNCTION_DESCRIPTION_END

; ---------------------------------------------------------------------------
; Uninstaller
; ---------------------------------------------------------------------------

Section "Uninstall"
  ; Only what was installed: the folder may hold other files.
  RMDir /r "$INSTDIR\_internal"
  Delete "$INSTDIR\${APP_EXE}"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"  ; stays if anything is left in it
  Delete "$SMPROGRAMS\${APP_NAME}\${APP_NAME}.lnk"
  Delete "$SMPROGRAMS\${APP_NAME}\Uninstall ${APP_NAME}.lnk"
  RMDir  "$SMPROGRAMS\${APP_NAME}"
  Delete "$DESKTOP\${APP_NAME}.lnk"
  DeleteRegKey HKLM "${REG_KEY}"
SectionEnd
