Unicode true
RequestExecutionLevel user
SetCompressor zlib
SetDatablockOptimize off
ManifestDPIAware true
!include "MUI2.nsh"
!include "x64.nsh"
!include "LogicLib.nsh"
!include "FileFunc.nsh"
!include "${STAGE}\sizes.nsh"
!define KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\EdithDesktop"
Name "이디스 (Edith)"
OutFile "${STAGE}\dist\Edith-${VERSION}-windows-x64-setup.exe"
InstallDir "$LOCALAPPDATA\Programs\Edith"
VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "Edith"
VIAddVersionKey "FileDescription" "이디스 Windows x64 설치"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "Edith and OpenJarvis contributors"
BrandingText "Edith ${VERSION}   |   Windows x64"
ShowInstDetails nevershow
ShowUninstDetails nevershow
Var VerifyOnly
!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TITLE "이디스 Windows 버전 설치"
!define MUI_WELCOMEPAGE_TEXT "이디스와 Python 실행 환경을 현재 사용자용으로 설치합니다.$\r$\n$\r$\nWindows x64 및 Microsoft Edge WebView2가 필요합니다. 로컬 대화를 사용하려면 Ollama를 별도로 설치하세요.$\r$\n$\r$\n대화 모델은 첫 실행 시 선택 후 다운로드합니다. 소희 음성은 별도 설정이 필요합니다."
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_LICENSE "${STAGE}\package\LICENSE"
!define MUI_PAGE_CUSTOMFUNCTION_LEAVE checkFolder
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN "$INSTDIR\Edith.exe"
!define MUI_FINISHPAGE_RUN_TEXT "이디스 실행"
!define MUI_FINISHPAGE_RUN_NOTCHECKED
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "Korean"

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_OK|MB_ICONSTOP "64비트 Windows가 필요합니다." /SD IDOK
    Abort
  ${EndIf}
  SetShellVarContext current
  IfFileExists "$SYSDIR\tar.exe" +3
    MessageBox MB_OK|MB_ICONSTOP "Windows 기본 구성 요소 tar.exe가 필요합니다." /SD IDOK
    Abort
  ${GetParameters} $0
  ClearErrors
  ${GetOptions} $0 "/VERIFYONLY" $1
  IfErrors normal
  StrCpy $VerifyOnly 1
  Return
  normal:
  ReadRegStr $0 HKCU "${KEY}" "InstallLocation"
  ${If} $0 != ""
    ${If} ${FileExists} "$0\Uninstall.exe"
      MessageBox MB_OK|MB_ICONSTOP "이디스를 완전히 종료하고 기존 설치판을 제거한 뒤 다시 설치하세요. 사용자 데이터는 유지됩니다." /SD IDOK
      Abort
    ${EndIf}
  ${EndIf}
FunctionEnd

Function checkFolder
  StrLen $0 "$INSTDIR"
  ${If} $0 > ${MAX_DEST}
    MessageBox MB_OK|MB_ICONSTOP "설치 경로를 ${MAX_DEST}자 이하로 선택하세요." /SD IDOK
    Abort
  ${EndIf}
  ${If} ${FileExists} "$INSTDIR\*.*"
    MessageBox MB_OK|MB_ICONSTOP "새 설치 폴더를 선택하세요. 기존 파일은 덮어쓰지 않습니다." /SD IDOK
    Abort
  ${EndIf}
FunctionEnd

Section "Edith" Main
  Call checkFolder
  SetOutPath "$INSTDIR"
  SetOverwrite off
  DetailPrint "이디스와 백엔드 설치 중"
  AddSize ${INSTALLED_KIB}
  InitPluginsDir
  SetCompress off
  File "/oname=$PLUGINSDIR\payload.zip" "${STAGE}\payload.zip"
  SetCompress auto
  DetailPrint "파일을 설치하고 있습니다. 몇 분이 걸릴 수 있습니다."
  nsExec::ExecToStack '"$SYSDIR\tar.exe" -xf "$PLUGINSDIR\payload.zip" -C "$INSTDIR"'
  Pop $0
  Pop $1
  ${If} $0 != 0
  ${OrIfNot} ${FileExists} "$INSTDIR\Edith.exe"
  ${OrIfNot} ${FileExists} "$INSTDIR\runtime\python.exe"
    SetErrorLevel 2
    MessageBox MB_OK|MB_ICONSTOP "설치 실패 ($0). 경로와 여유 공간을 확인하세요.$\r$\n$1" /SD IDOK
    Abort
  ${EndIf}
  SetOutPath "$INSTDIR"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  ${If} $VerifyOnly == 1
    FileOpen $0 "$INSTDIR\.verify-only" w
    FileClose $0
  ${Else}
    CreateShortcut "$DESKTOP\이디스 (Edith).lnk" "$INSTDIR\Edith.exe"
    CreateShortcut "$SMPROGRAMS\이디스 (Edith).lnk" "$INSTDIR\Edith.exe"
    WriteRegStr HKCU "${KEY}" "DisplayName" "이디스 (Edith)"
    WriteRegStr HKCU "${KEY}" "DisplayIcon" "$INSTDIR\Edith.exe"
    WriteRegStr HKCU "${KEY}" "DisplayVersion" "${VERSION}"
    WriteRegStr HKCU "${KEY}" "InstallLocation" "$INSTDIR"
    WriteRegStr HKCU "${KEY}" "UninstallString" '$\"$INSTDIR\Uninstall.exe$\"'
    WriteRegStr HKCU "${KEY}" "URLInfoAbout" "https://github.com/woohyun5689/Edith"
    WriteRegDWORD HKCU "${KEY}" "NoModify" 1
    WriteRegDWORD HKCU "${KEY}" "NoRepair" 1
    WriteRegDWORD HKCU "${KEY}" "EstimatedSize" ${INSTALLED_KIB}
  ${EndIf}
SectionEnd

Section "Uninstall"
  SetShellVarContext current
  ${IfNot} ${FileExists} "$INSTDIR\.verify-only"
    ReadRegStr $0 HKCU "${KEY}" "InstallLocation"
    ${If} $0 != "$INSTDIR"
      Abort
    ${EndIf}
  ${EndIf}
  ClearErrors
  Delete "$INSTDIR\Edith.exe"
  IfErrors 0 +3
    MessageBox MB_OK|MB_ICONSTOP "작업 표시줄에서 이디스를 완전히 종료한 후 다시 시도하세요." /SD IDOK
    Abort
  !include "${STAGE}\remove.nsh"
  ${If} ${FileExists} "$INSTDIR\.verify-only"
    Delete "$INSTDIR\.verify-only"
  ${Else}
    Delete "$DESKTOP\이디스 (Edith).lnk"
    Delete "$SMPROGRAMS\이디스 (Edith).lnk"
    DeleteRegKey HKCU "${KEY}"
  ${EndIf}
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
SectionEnd
