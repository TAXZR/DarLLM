; Installs DarLLM for the current user. No administrator, no model, nothing downloaded,
; except Microsoft's WebView2 when Windows lacks it. Built by build.py.
;
; Program:  %LOCALAPPDATA%\Programs\DarLLM   replaced by an update, removed by the uninstaller
; The user: %LOCALAPPDATA%\DarLLM            chats and models; removed only if the user says so
;
; DarLLM starts it with /UPDATE /D=<its folder> after the user agreed there: only the progress
; shows, the shortcuts stay as the user has them, and DarLLM opens again.
;
; Silent: DarLLM-Setup-<version>.exe /S, and Uninstall.exe /S, which always keeps the user's files.

Unicode true
SetCompressor /SOLID lzma
SetCompressorDictSize 64
RequestExecutionLevel user
ManifestDPIAware true

!include MUI2.nsh
!include LogicLib.nsh
!include FileFunc.nsh
!include WinVer.nsh
!include x64.nsh

!define UNINSTALL_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\DarLLM"
!define WEBVIEW_KEY "Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"

Name "DarLLM"
OutFile "${OUTPUT}"
InstallDir "$LOCALAPPDATA\Programs\DarLLM"
BrandingText "DarLLM ${VERSION}"
ShowInstDetails nevershow
ShowUninstDetails nevershow

VIProductVersion "${VERSION}.0"
VIAddVersionKey /LANG=1025 "ProductName" "DarLLM"
VIAddVersionKey /LANG=1025 "FileDescription" "DarLLM Setup"
VIAddVersionKey /LANG=1025 "FileVersion" "${VERSION}"
VIAddVersionKey /LANG=1025 "ProductVersion" "${VERSION}"
VIAddVersionKey /LANG=1025 "LegalCopyright" "DarLLM"

!define MUI_ICON "${ICON}"
!define MUI_UNICON "${ICON}"
!define MUI_WELCOMEFINISHPAGE_BITMAP "side.bmp"
!define MUI_UNWELCOMEFINISHPAGE_BITMAP "side.bmp"
!define MUI_ABORTWARNING

Var Updating ; "yes" when DarLLM started it.
Var Swapped ; "yes" while the version before this one is in $INSTDIR\old.

Function SkipInUpdate
  ${If} $Updating == "yes"
    Abort
  ${EndIf}
FunctionEnd

Function CloseAfterUpdate
  ${If} $Updating == "yes"
    SetAutoClose true
  ${EndIf}
FunctionEnd

; Each paragraph starts with a right-to-left mark, because one that starts with DarLLM would run left to right.
!define R "${U+200F}"

!define MUI_WELCOMEPAGE_TITLE "${R}تثبيت DarLLM"
!define MUI_WELCOMEPAGE_TEXT "${R}اضغط $\"تثبيت$\" ويتثبت كل شي يحتاجه البرنامج.$\r$\n$\r$\n${R}ما فيه مودل مع التثبيت. أول ما تفتح البرنامج، ادخل شاشة المودلات واختر اللي يناسب جهازك. وإذا كان WebView2 من Microsoft ناقص في جهازك، ينزله التثبيت من موقعهم.$\r$\n$\r$\n${R}إذا كان DarLLM مثبت عندك من قبل، يتحدث وتبقى محادثاتك ومودلاتك."
!define MUI_PAGE_CUSTOMFUNCTION_PRE SkipInUpdate
!insertmacro MUI_PAGE_WELCOME
!define MUI_PAGE_HEADER_TEXT "${R}نثبت DarLLM"
!define MUI_PAGE_HEADER_SUBTEXT "${R}ياخذ دقيقة تقريبًا."
!define MUI_PAGE_CUSTOMFUNCTION_SHOW CloseAfterUpdate
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_TITLE "${R}DarLLM جاهز"
!define MUI_FINISHPAGE_TEXT "${R}تلقاه في قائمة ابدأ وعلى سطح المكتب."
!define MUI_FINISHPAGE_RUN "$INSTDIR\DarLLM.exe"
!define MUI_FINISHPAGE_RUN_TEXT "${R}افتح DarLLM الحين"
!define MUI_PAGE_CUSTOMFUNCTION_PRE SkipInUpdate
!insertmacro MUI_PAGE_FINISH

!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "Arabic"
InstallButtonText "تثبيت"

; Only the copy in $INSTDIR matters: one run from another folder is left alone. A program
; that is running cannot be opened for writing, and its own Core and engine close after it.
!macro WAIT_UNTIL_CLOSED un
Function ${un}WaitForFile
  Exch $0
  Push $1
  Push $2
  StrCpy $1 0
  ${Do}
    ${IfNot} ${FileExists} "$0"
      ${ExitDo}
    ${EndIf}
    ClearErrors
    FileOpen $2 "$0" a
    ${IfNot} ${Errors}
      FileClose $2
      ${ExitDo}
    ${EndIf}
    IntOp $1 $1 + 1
    ${If} $1 >= 16
      MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "${R}DarLLM مفتوح. سكره، ثم اضغط إعادة المحاولة." /SD IDCANCEL IDRETRY again
      ; Cancelled. In an update the window is closed already, unless it is what we wait for.
      !if "${un}" == ""
        ${If} $0 != "$INSTDIR\DarLLM.exe"
          Call OpenAfterUpdate
        ${EndIf}
      !endif
      SetErrorLevel 2
      Quit
      again:
      StrCpy $1 0
    ${EndIf}
    Sleep 500
  ${Loop}
  Pop $2
  Pop $1
  Pop $0
FunctionEnd

Function ${un}WaitUntilClosed
  Push "$INSTDIR\DarLLM.exe"
  Call ${un}WaitForFile
  Push "$INSTDIR\Python\python.exe"
  Call ${un}WaitForFile
  Push "$INSTDIR\Engines\llama.cpp\llama-server.exe"
  Call ${un}WaitForFile
FunctionEnd
!macroend
!insertmacro WAIT_UNTIL_CLOSED ""
!insertmacro WAIT_UNTIL_CLOSED "un."

; By name, never the whole folder: $INSTDIR could be one the user chose with /D=.
!macro REMOVE_PROGRAM
  RMDir /r "$INSTDIR\Python"
  RMDir /r "$INSTDIR\DarLLM_Core"
  RMDir /r "$INSTDIR\Engines"
  Delete "$INSTDIR\DarLLM.exe"
  Delete "$INSTDIR\WebView2Loader.dll"
  Delete "$INSTDIR\LICENSE.txt"
!macroend

; The old version goes aside first and comes back if the new one does not fit on the disk, so
; there is always one that works. Moving also fails when a file is in use, before anything is lost.
!macro FOR_EACH_PART DO
  !insertmacro ${DO} "Python"
  !insertmacro ${DO} "DarLLM_Core"
  !insertmacro ${DO} "Engines"
  !insertmacro ${DO} "DarLLM.exe"
  !insertmacro ${DO} "WebView2Loader.dll"
  !insertmacro ${DO} "LICENSE.txt"
!macroend

!macro MOVE_ASIDE PART
  ${If} ${FileExists} "$INSTDIR\${PART}"
    ClearErrors
    Rename "$INSTDIR\${PART}" "$INSTDIR\old\${PART}"
    ${If} ${Errors}
      StrCpy $0 "in use"
    ${EndIf}
  ${EndIf}
!macroend

!macro BRING_BACK PART
  ${If} ${FileExists} "$INSTDIR\old\${PART}"
    RMDir /r "$INSTDIR\${PART}"
    Delete "$INSTDIR\${PART}"
    Rename "$INSTDIR\old\${PART}" "$INSTDIR\${PART}"
  ${EndIf}
!macroend

Function MoveAside
  Push $0
  ; A computer that went off in the middle left the only complete version there. With old.done
  ; the new version was complete, and only something that held the old one kept it from going.
  ${IfNot} ${FileExists} "$INSTDIR\old.done"
    !insertmacro FOR_EACH_PART BRING_BACK
  ${EndIf}
  RMDir /r "$INSTDIR\old"
  RMDir /r "$INSTDIR\gone"
  ${If} ${FileExists} "$INSTDIR\old\*.*"
    Abort "${R}فيه برنامج ثاني يستخدم ملفات DarLLM. ما تغير شي."
  ${EndIf}
  Delete "$INSTDIR\old.done"
  CreateDirectory "$INSTDIR\old"
  StrCpy $Swapped "yes"
  StrCpy $0 ""
  !insertmacro FOR_EACH_PART MOVE_ASIDE
  ${If} $0 != ""
    Call BringBack
    Abort "${R}فيه برنامج ثاني يستخدم ملفات DarLLM. ما تغير شي."
  ${EndIf}
  Pop $0
FunctionEnd

Function BringBack
  ${If} $Swapped == "yes"
    SetOutPath "$TEMP" ; Windows keeps the current folder in use.
    !insertmacro FOR_EACH_PART BRING_BACK
    RMDir /r "$INSTDIR\old"
    StrCpy $Swapped ""
  ${EndIf}
FunctionEnd

Function OpenAfterUpdate
  ${If} $Updating == "yes"
  ${AndIf} ${FileExists} "$INSTDIR\DarLLM.exe"
    SetOutPath "$INSTDIR"
    Exec '"$INSTDIR\DarLLM.exe"'
  ${EndIf}
FunctionEnd

Function .onInstSuccess
  Call OpenAfterUpdate
FunctionEnd

Function .onInstFailed
  Call BringBack
  ${If} $Updating == "yes"
    MessageBox MB_OK|MB_ICONEXCLAMATION "${R}ما كمل التثبيت. ممكن المساحة ما تكفي، أو فيه برنامج منعه. نسختك السابقة رجعت مثل ما كانت، ومحادثاتك ومودلاتك ما تغيرت." /SD IDOK
  ${EndIf}
  Call OpenAfterUpdate
FunctionEnd

Function .onInit
  ${IfNot} ${RunningX64}
  ${OrIfNot} ${AtLeastWin10}
    MessageBox MB_OK|MB_ICONSTOP "${R}DarLLM يحتاج Windows 10 أو أحدث، نسخة 64 بت." /SD IDOK
    SetErrorLevel 3
    Quit
  ${EndIf}
  ; The program is made for x64. Windows 10 on ARM cannot run it; Windows 11 on ARM translates it.
  ${If} ${IsNativeARM64}
  ${AndIfNot} ${AtLeastBuild} 22000
    MessageBox MB_OK|MB_ICONSTOP "${R}معالج جهازك ARM، ويحتاج Windows 11 عشان يشتغل عليه DarLLM." /SD IDOK
    SetErrorLevel 3
    Quit
  ${EndIf}
  ${GetParameters} $0
  ClearErrors
  ${GetOptions} $0 "/UPDATE" $1
  ${IfNot} ${Errors}
    StrCpy $Updating "yes"
    Return
  ${EndIf}
  ; An update goes where the program is, which /D= may have chosen the first time. A new /D= wins.
  ${If} $INSTDIR == "$LOCALAPPDATA\Programs\DarLLM"
    SetRegView 64
    ReadRegStr $0 HKCU "${UNINSTALL_KEY}" "InstallLocation"
    ${If} $0 != ""
      ; In "old" when the computer went off in the middle of an update.
      ${If} ${FileExists} "$0\DarLLM.exe"
      ${OrIf} ${FileExists} "$0\old\DarLLM.exe"
        StrCpy $INSTDIR $0
      ${EndIf}
    ${EndIf}
  ${Else}
    ; A folder that holds something else may have an Engines or a Python of its own.
    ${Do}
      ${DirState} "$INSTDIR" $0
      ${If} $0 != 1
      ${OrIf} ${FileExists} "$INSTDIR\DarLLM.exe"
      ${OrIf} ${FileExists} "$INSTDIR\old\DarLLM.exe"
      ${OrIf} ${FileExists} "$INSTDIR\home.txt"
        ${ExitDo}
      ${EndIf}
      StrCpy $INSTDIR "$INSTDIR\DarLLM"
    ${Loop}
  ${EndIf}
FunctionEnd

Function InstallWebView2
  SetRegView 32
  ReadRegStr $0 HKLM "SOFTWARE\${WEBVIEW_KEY}" "pv"
  ${If} $0 == ""
  ${OrIf} $0 == "0.0.0.0"
    ReadRegStr $0 HKCU "Software\${WEBVIEW_KEY}" "pv"
  ${EndIf}
  SetRegView 64
  ${If} $0 != ""
  ${AndIf} $0 != "0.0.0.0"
    Return
  ${EndIf}
  DetailPrint "${R}ننزل WebView2 من Microsoft..."
  System::Call 'urlmon::URLDownloadToFileW(p 0, w "https://go.microsoft.com/fwlink/p/?LinkId=2124703", w "$PLUGINSDIR\webview2.exe", i 0, p 0) i .r0'
  ${If} $0 == 0
    ExecWait '"$PLUGINSDIR\webview2.exe" /silent /install' $0
  ${EndIf}
  ${If} $0 != 0
    MessageBox MB_OK|MB_ICONEXCLAMATION "${R}البرنامج تثبت، لكن ناقصه WebView2 من Microsoft عشان تطلع نافذته. تأكد من الإنترنت وشغل ملف التثبيت مرة ثانية." /SD IDOK
  ${EndIf}
FunctionEnd

Section
  SetRegView 64
  InitPluginsDir
  Call WaitUntilClosed
  Call MoveAside
  SetOutPath "$INSTDIR"
  DetailPrint "${R}ننسخ ملفات البرنامج..."
  SetDetailsPrint none
  ClearErrors
  File /r "${ROOT}/*"
  SetDetailsPrint both
  ${If} ${Errors}
    Call BringBack
    Abort "${R}ما قدرت أكتب ملفات البرنامج كلها."
  ${EndIf}
  StrCpy $Swapped ""
  ; Renamed first, so that a half deleted one is never taken for a version to bring back.
  ClearErrors
  Rename "$INSTDIR\old" "$INSTDIR\gone"
  ${If} ${Errors}
    FileOpen $0 "$INSTDIR\old.done" w
    FileClose $0
    RMDir /r "$INSTDIR\old"
    ${IfNot} ${FileExists} "$INSTDIR\old\*.*"
      Delete "$INSTDIR\old.done"
    ${EndIf}
  ${EndIf}
  RMDir /r "$INSTDIR\gone"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  ${If} $Updating != "yes"
    CreateShortcut "$SMPROGRAMS\DarLLM.lnk" "$INSTDIR\DarLLM.exe"
    CreateShortcut "$DESKTOP\DarLLM.lnk" "$INSTDIR\DarLLM.exe"
  ${EndIf}
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayName" "DarLLM"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayIcon" "$INSTDIR\DarLLM.exe"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "Publisher" "DarLLM"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr HKCU "${UNINSTALL_KEY}" "QuietUninstallString" '"$INSTDIR\Uninstall.exe" /S'
  WriteRegDWORD HKCU "${UNINSTALL_KEY}" "EstimatedSize" ${SIZE_KB}
  WriteRegDWORD HKCU "${UNINSTALL_KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINSTALL_KEY}" "NoRepair" 1
  Call InstallWebView2
SectionEnd

Section "Uninstall"
  SetRegView 64
  Call un.WaitUntilClosed
  !insertmacro REMOVE_PROGRAM
  RMDir /r "$INSTDIR\old"
  RMDir /r "$INSTDIR\gone"
  Delete "$INSTDIR\old.done"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
  Delete "$SMPROGRAMS\DarLLM.lnk"
  Delete "$DESKTOP\DarLLM.lnk"
  DeleteRegKey HKCU "${UNINSTALL_KEY}"
  RMDir /r "$LOCALAPPDATA\DarLLM\Window"
  RMDir /r "$LOCALAPPDATA\DarLLM\Updates"
  ${If} ${FileExists} "$LOCALAPPDATA\DarLLM\*.*"
    MessageBox MB_YESNO|MB_ICONQUESTION|MB_DEFBUTTON2 "${R}تبي تحذف محادثاتك وملفاتك والمودلات اللي نزلتها بعد؟$\r$\n$\r$\n${R}إذا ضغطت نعم ما ترجع. إذا ضغطت لا، تلقاها لو ثبت البرنامج مرة ثانية." /SD IDNO IDNO keep
    RMDir /r "$LOCALAPPDATA\DarLLM"
    keep:
  ${EndIf}
SectionEnd
