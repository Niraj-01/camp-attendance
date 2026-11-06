; Offline Windows installer. Built by tools/build_installer.sh, which fills ..\build\stage.
Unicode true
!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "x64.nsh"
!include "WinVer.nsh"

Name "Camp Attendance"
OutFile "..\dist\CampAttendance-Setup.exe"
InstallDir "C:\CampAttendance"
RequestExecutionLevel admin
SetCompressor /SOLID lzma
!define UNINSTALL_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\CampAttendance"

!define MUI_ICON "..\build\camp.ico"
!define MUI_UNICON "..\build\camp.ico"
!define MUI_WELCOMEPAGE_TEXT "This installs Camp Attendance on this laptop. No internet is needed.$\r$\n$\r$\nAny camp data already on this laptop is kept.$\r$\n$\r$\nClick Install to continue."
!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_TEXT "Open Camp Attendance now"
!define MUI_FINISHPAGE_RUN_FUNCTION OpenApp
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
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
Function OpenApp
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

  CreateShortcut "$DESKTOP\Camp Attendance.lnk" "$INSTDIR\Camp Attendance.bat" "" "$INSTDIR\camp.ico"
  CreateDirectory "$SMPROGRAMS\Camp Attendance"
  CreateShortcut "$SMPROGRAMS\Camp Attendance\Camp Attendance.lnk" "$INSTDIR\Camp Attendance.bat" "" "$INSTDIR\camp.ico"
  CreateShortcut "$SMPROGRAMS\Camp Attendance\Check this laptop.lnk" "$INSTDIR\Check Laptop.bat"
  CreateShortcut "$SMPROGRAMS\Camp Attendance\Camp data folder (back this up).lnk" "$INSTDIR\data"
  CreateShortcut "$SMPROGRAMS\Camp Attendance\Uninstall.lnk" "$INSTDIR\Uninstall.exe"

  WriteUninstaller "$INSTDIR\Uninstall.exe"
  WriteRegStr HKLM "${UNINSTALL_KEY}" "DisplayName" "Camp Attendance"
  WriteRegStr HKLM "${UNINSTALL_KEY}" "DisplayIcon" "$INSTDIR\camp.ico"
  WriteRegStr HKLM "${UNINSTALL_KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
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
  Delete "$INSTDIR\camp.ico"
  Delete "$INSTDIR\Uninstall.exe"
  DeleteRegKey HKLM "${UNINSTALL_KEY}"
  RMDir "$INSTDIR"
  MessageBox MB_ICONINFORMATION "Camp Attendance is removed. Any camp data is still in $INSTDIR\data."
SectionEnd
