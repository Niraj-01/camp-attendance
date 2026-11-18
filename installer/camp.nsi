; Offline Windows installer. Built by tools/build_installer.sh, which fills ..\build\stage.
Unicode true
!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "x64.nsh"
!include "WinVer.nsh"
!include "publisher.nsh"

Name "Camp Attendance"
OutFile "..\dist\CampAttendance-Setup.exe"
InstallDir "C:\CampAttendance"
RequestExecutionLevel admin
SetCompressor /SOLID lzma
BrandingText "Camp Attendance ${APP_VERSION} by ${PUBLISHER}"

; Shown in the setup .exe's Properties > Details.
VIProductVersion "${APP_VERSION}.0"
VIAddVersionKey "ProductName" "Camp Attendance"
VIAddVersionKey "ProductVersion" "${APP_VERSION}"
VIAddVersionKey "FileVersion" "${APP_VERSION}"
VIAddVersionKey "FileDescription" "Camp Attendance setup"
VIAddVersionKey "CompanyName" "${PUBLISHER}"
VIAddVersionKey "LegalCopyright" "(c) ${COPYRIGHT_YEAR} ${PUBLISHER}"
VIAddVersionKey "Comments" "Contact: ${PUBLISHER_EMAIL}, ${PUBLISHER_PHONE}"
!define UNINSTALL_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\CampAttendance"

!define MUI_ICON "..\build\camp.ico"
!define MUI_UNICON "..\build\camp.ico"
; One step: say yes to Windows, watch the progress bar, and the app opens.
AutoCloseWindow true
ShowInstDetails nevershow
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

Function .onInit
  ${IfNot} ${RunningX64}
  ${OrIfNot} ${AtLeastWin10}
    MessageBox MB_ICONSTOP "Camp Attendance needs 64-bit Windows 10 or newer."
    Abort
  ${EndIf}
FunctionEnd

; Through Explorer, so the app doesn't inherit the installer's administrator rights.
Function .onInstSuccess
  Exec '"$WINDIR\explorer.exe" "$INSTDIR\Camp Attendance.bat"'
FunctionEnd

Section "Install"
  SetShellVarContext all
  ${If} ${FileExists} "$INSTDIR\python\python.exe"
    ClearErrors
    Delete "$INSTDIR\python\python.exe"     ; locked while the app is open
    ${If} ${Errors}
      MessageBox MB_ICONSTOP "Please close the Camp Attendance window, then run this setup again."
      Abort
    ${EndIf}
  ${EndIf}

  ; Everything except data is replaced, so an update can't leave old files behind.
  RMDir /r "$INSTDIR\python"
  RMDir /r "$INSTDIR\packages"
  RMDir /r "$INSTDIR\app"
  RMDir /r "$INSTDIR\models"

  SetOutPath "$INSTDIR"
  File /r "..\build\stage\*"
  File "..\build\camp.ico"

  InitPluginsDir
  SetOutPath "$PLUGINSDIR"
  DetailPrint "Installing Microsoft Visual C++ runtime..."
  File "..\build\cache\vc_redist.x64.exe"
  ExecWait '"$PLUGINSDIR\vc_redist.x64.exe" /install /quiet /norestart' $0
  ; 0 installed, 3010 needs a restart, 1638 a newer one is already there
  ${If} $0 != 0
  ${AndIf} $0 != 3010
  ${AndIf} $0 != 1638
    MessageBox MB_ICONEXCLAMATION "The Microsoft Visual C++ runtime did not install (code $0). If the app won't start, restart the laptop and run this setup again."
  ${EndIf}
  SetOutPath "$INSTDIR"

  CreateDirectory "$INSTDIR\data"
  nsExec::Exec 'icacls "$INSTDIR\data" /grant *S-1-5-32-545:(OI)(CI)M'

  ; Compiling now makes the first start quick, and importing proves the bundle runs on this laptop.
  DetailPrint "Getting Camp Attendance ready..."
  SetOutPath "$INSTDIR\app"
  nsExec::Exec '"$INSTDIR\python\python.exe" -m compileall -q "$INSTDIR\packages" "$INSTDIR\app"'
  Pop $0
  nsExec::Exec '"$INSTDIR\python\python.exe" -c "import cv2, onnxruntime, pymupdf, insightface, fastapi"'
  Pop $0
  ${If} $0 != 0
    MessageBox MB_ICONEXCLAMATION "Camp Attendance installed, but a part of it did not load on this laptop (code $0). Open Check this laptop from the Start menu and send a photo of the window to the developer."
  ${EndIf}
  SetOutPath "$INSTDIR"

  CreateShortcut "$DESKTOP\Camp Attendance.lnk" "$INSTDIR\Camp Attendance.bat" "" "$INSTDIR\camp.ico"
  CreateDirectory "$SMPROGRAMS\Camp Attendance"
  CreateShortcut "$SMPROGRAMS\Camp Attendance\Camp Attendance.lnk" "$INSTDIR\Camp Attendance.bat" "" "$INSTDIR\camp.ico"
  CreateShortcut "$SMPROGRAMS\Camp Attendance\Check this laptop.lnk" "$INSTDIR\Check Laptop.bat" "" "$INSTDIR\camp.ico"
  CreateShortcut "$SMPROGRAMS\Camp Attendance\User Manual.lnk" "$INSTDIR\User Manual.html"
  CreateShortcut "$SMPROGRAMS\Camp Attendance\Camp data folder (back this up).lnk" "$INSTDIR\data" "" "$INSTDIR\camp.ico"
  CreateShortcut "$SMPROGRAMS\Camp Attendance\Uninstall.lnk" "$INSTDIR\Uninstall.exe" "" "$INSTDIR\camp.ico"

  WriteUninstaller "$INSTDIR\Uninstall.exe"
  WriteRegStr HKLM "${UNINSTALL_KEY}" "DisplayName" "Camp Attendance"
  WriteRegStr HKLM "${UNINSTALL_KEY}" "DisplayIcon" "$INSTDIR\camp.ico"
  WriteRegStr HKLM "${UNINSTALL_KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr HKLM "${UNINSTALL_KEY}" "DisplayVersion" "${APP_VERSION}"
  WriteRegStr HKLM "${UNINSTALL_KEY}" "Publisher" "${PUBLISHER}"
  WriteRegStr HKLM "${UNINSTALL_KEY}" "Contact" "${PUBLISHER_EMAIL}"
  WriteRegStr HKLM "${UNINSTALL_KEY}" "HelpTelephone" "${PUBLISHER_PHONE}"
  WriteRegStr HKLM "${UNINSTALL_KEY}" "InstallLocation" "$INSTDIR"
  !if "${PUBLISHER_URL}" != ""
    WriteRegStr HKLM "${UNINSTALL_KEY}" "URLInfoAbout" "${PUBLISHER_URL}"
  !endif
  WriteRegDWORD HKLM "${UNINSTALL_KEY}" "NoModify" 1
  WriteRegDWORD HKLM "${UNINSTALL_KEY}" "NoRepair" 1
SectionEnd

; The data folder is never removed: it holds the camp's attendance and certificates.
Section "Uninstall"
  SetShellVarContext all
  Delete "$DESKTOP\Camp Attendance.lnk"
  RMDir /r "$SMPROGRAMS\Camp Attendance"
  RMDir /r "$INSTDIR\python"
  RMDir /r "$INSTDIR\packages"
  RMDir /r "$INSTDIR\app"
  RMDir /r "$INSTDIR\models"
  Delete "$INSTDIR\Camp Attendance.bat"
  Delete "$INSTDIR\Check Laptop.bat"
  Delete "$INSTDIR\User Manual.html"
  Delete "$INSTDIR\camp.ico"
  Delete "$INSTDIR\Uninstall.exe"
  DeleteRegKey HKLM "${UNINSTALL_KEY}"
  RMDir "$INSTDIR"
  MessageBox MB_ICONINFORMATION "Camp Attendance is removed. Any camp data is still in $INSTDIR\data."
SectionEnd
