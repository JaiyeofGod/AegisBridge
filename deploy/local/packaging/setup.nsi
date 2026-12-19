Unicode True
!include "MUI2.nsh"
!define PRODUCT "AegisBridge Setup"
Name "${PRODUCT}"
OutFile "dist/AegisBridgeSetup-windows.exe"
InstallDir "$LOCALAPPDATA\Programs\AegisBridgeSetup"
RequestExecutionLevel user
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN "$INSTDIR\AegisBridgeSetup.exe"
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

Section "Install"
  SetOutPath "$INSTDIR"
  File /r "dist\AegisBridgeSetup\*"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  CreateDirectory "$SMPROGRAMS\AegisBridge"
  CreateShortcut "$SMPROGRAMS\AegisBridge\AegisBridge Setup.lnk" "$INSTDIR\AegisBridgeSetup.exe"
  CreateShortcut "$DESKTOP\AegisBridge.lnk" "$INSTDIR\AegisBridgeSetup.exe"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\AegisBridgeSetup" "DisplayName" "${PRODUCT}"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\AegisBridgeSetup" "UninstallString" '"$INSTDIR\Uninstall.exe"'
SectionEnd

Section "Uninstall"
  ; Only packaged application binaries. Never touch Docker, .aegisbridge,
  ; monitoring volumes, recovery files, or the user's installed runtime.
  Delete "$DESKTOP\AegisBridge.lnk"
  Delete "$SMPROGRAMS\AegisBridge\AegisBridge Setup.lnk"
  RMDir "$SMPROGRAMS\AegisBridge"
  DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\AegisBridgeSetup"
  Delete "$INSTDIR\AegisBridgeSetup.exe"
  RMDir /r "$INSTDIR\_internal"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
SectionEnd
