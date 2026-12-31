; The 3D mark turns on the first installer page (AH-188). NSIS shows only still pictures,
; so a timer swaps 60 frames (15 fps, one turn in 4 s) in the page's own bitmap control.
; With animations switched off in Windows the mark makes a single turn and stops.
!include nsDialogs.nsh
!include LogicLib.nsh
!include WinMessages.nsh

!define MOZOK_FRAMES 60
Var MozokCtl
Var MozokBmp
Var MozokFrame
Var MozokOnce
Var MozokW
Var MozokH

; Taken by the first page macro of the template, which is the welcome page
!define MUI_PAGE_CUSTOMFUNCTION_SHOW MozokWelcomeShow

Function MozokWelcomeShow
  Push $0
  Push $1
  ; The page is the inner dialog, the picture is its first static control
  FindWindow $0 "#32770" "" $HWNDPARENT
  FindWindow $MozokCtl "Static" "" $0
  ${If} $MozokCtl <> 0
    Push $OUTDIR
    SetOutPath "$PLUGINSDIR\mozok"
    File "${__FILEDIR__}\frames\*.bmp"
    Pop $0
    SetOutPath "$0"
    System::Call '*(i, i, i, i) p .r0'
    System::Call "user32::GetClientRect(p $MozokCtl, p r0)"
    System::Call '*$0(i, i, i .r1, i .s)'
    Pop $MozokH
    StrCpy $MozokW $1
    System::Free $0
    StrCpy $MozokFrame 0
    StrCpy $MozokBmp 0
    StrCpy $1 1
    System::Call 'user32::SystemParametersInfoW(i 0x1042, i 0, *i .r1, i 0)' ; SPI_GETCLIENTAREAANIMATION
    StrCpy $MozokOnce 0
    ${If} $1 = 0
      StrCpy $MozokOnce 1
    ${EndIf}
    ${NSD_CreateTimer} MozokTick 66
  ${EndIf}
  Pop $1
  Pop $0
FunctionEnd

Function MozokTick
  Push $0
  Push $1
  IntOp $MozokFrame $MozokFrame + 1
  ${If} $MozokFrame >= ${MOZOK_FRAMES}
    StrCpy $MozokFrame 0
    ${If} $MozokOnce = 1
      ${NSD_KillTimer} MozokTick
    ${EndIf}
  ${EndIf}
  IntFmt $1 "%02d" $MozokFrame
  System::Call 'user32::LoadImageW(p 0, w "$PLUGINSDIR\mozok\$1.bmp", i 0, i $MozokW, i $MozokH, i 0x10) p .r0'
  ${If} $0 P<> 0
    SendMessage $MozokCtl ${STM_SETIMAGE} 0 $0
    ${If} $MozokBmp P<> 0
      System::Call 'gdi32::DeleteObject(p $MozokBmp)'
    ${EndIf}
    StrCpy $MozokBmp $0
  ${EndIf}
  Pop $1
  Pop $0
FunctionEnd

; "Uninstall" chosen in the installer and then the installer closed: the program is gone, its task must go too.
!define MUI_CUSTOMFUNCTION_ABORT MozokAbort
Function MozokAbort
  ; The uninstaller removes this key; $INSTDIR may already be another folder the person was only looking at.
  ReadRegStr $0 HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Mozok" "UninstallString"
  ${If} $0 == ""
    nsExec::Exec '"$SYSDIR\schtasks.exe" /delete /tn "Mozok" /f'
    Pop $0
  ${EndIf}
FunctionEnd

; What the app itself writes next to its files (mode.rs home_dir): the uninstaller knows only what it installed.
; shell.json holds the person's choice of this computer's role, so it goes only together with the app data.
!macro NSIS_HOOK_POSTUNINSTALL
  ${If} $UpdateMode <> 1
    ; The task made by the setup wizard would start a missing file every 5 minutes. When the installer runs this
    ; uninstaller itself (reinstalling by hand), it starts it right from the program folder: then the task stays.
    ${If} $EXEDIR != $INSTDIR
      nsExec::Exec '"$SYSDIR\schtasks.exe" /delete /tn "Mozok" /f'
      Pop $0
    ${EndIf}
    Delete "$LOCALAPPDATA\Mozok\exit.marker"
    Delete "$LOCALAPPDATA\Mozok\shell.json.tmp"
    ${If} $DeleteAppDataCheckboxState = 1
      Delete "$LOCALAPPDATA\Mozok\shell.json"
    ${EndIf}
    RMDir "$LOCALAPPDATA\Mozok"
  ${EndIf}
!macroend
