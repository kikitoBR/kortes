; Kortes installer additions (electron-builder includes build/installer.nsh).
;
; The app is ~29 thousand files (most of them the bundled Python). The stock
; installer removes an older version file by file and copies the new one with a
; frozen progress bar, so an update looked stuck for minutes. Here:
;  - after the running app is closed, the old version's resources (the bulk of the
;    files) are renamed aside in one step and deleted in the background;
;  - uninstalling renames the whole folder aside the same way (from this version on);
;  - the page says what is happening and how long it takes.
;  - an update never runs the old version's uninstaller over the same folder. It renames
;    the whole install folder, which fails while anything holds it (a program whose
;    working folder it is, an open file, an antivirus), and by then the resources were
;    already gone: "Falha ao desinstalar os arquivos do aplicativo antigo: 2" and a Kortes
;    that no longer opened (up to 1.0.27). The new files are copied over what stays;
;  - when the resources themselves are in use, the page says so and nothing was changed.

; The stock check below needs these; the template loads them only when
; customCheckAppRunning is not defined.
!include "getProcessInfo.nsh"
Var pid

; Delete, in the background and hidden, every "<install dir>.antigo-*" folder left
; by this or an earlier run (a reboot mid-delete leaves one behind).
!macro kortesDeleteOldFolders
  ExecShell "" "$SYSDIR\cmd.exe" '/c for /d %d in ("$INSTDIR.antigo-*") do rd /s /q "%d"' SW_HIDE
!macroend

; Stop what the old version left running. The stock check counts with ".Count", which is
; empty in Windows PowerShell for a single process, so one leftover service was never
; seen; and it pastes the folder inside quotes, which an apostrophe in the path breaks.
!macro kortesStopLeftovers
  ${If} $IsPowerShellAvailable == 0
    Push $0
    System::Call 'kernel32::SetEnvironmentVariable(t "KORTES_DIR", t "$INSTDIR\")i'
    nsExec::Exec `"$PowerShellPath" -NoProfile -NonInteractive -C "foreach ($$n in 1..10) { $$p = @(Get-CimInstance -ClassName Win32_Process | ? { $$_.Path -and $$_.Path.StartsWith($$env:KORTES_DIR, 'OrdinalIgnoreCase') -and $$_.Name -notlike 'Uninstall*' }); if ($$p.Length -eq 0) { break }; $$p | % { Stop-Process -Id $$_.ProcessId -Force -ErrorAction SilentlyContinue }; Start-Sleep -Milliseconds 300 }"`
    Pop $0
    Pop $0
  ${EndIf}
!macroend

; Rename the resources aside, trying for a few seconds (an antivirus lets go soon).
; The error flag is set when they are still in use; nothing was changed then.
!macro kortesMoveOldResources
  Push $0
  Push $1
  Push $2
  ClearErrors
  ${If} ${FileExists} "$INSTDIR\resources\*.*"
    ${For} $2 1 6
      System::Call 'kernel32::GetTickCount()i.r0'
      StrCpy $1 "$INSTDIR.antigo-$0"
      ClearErrors
      Rename "$INSTDIR\resources" "$1"
      ${IfNot} ${Errors}
        ${ExitFor}
      ${EndIf}
      Sleep 1000
      SetErrors
    ${Next}
  ${EndIf}
  Pop $2
  Pop $1
  Pop $0
!macroend

; The old version in this same folder is already out of the way: without its
; UninstallString the template does not run its uninstaller (the value is written
; again at the end). An old version in another folder is still uninstalled.
!macro kortesSkipOldUninstaller
  Push $0
  ReadRegStr $0 SHELL_CONTEXT "${INSTALL_REGISTRY_KEY}" InstallLocation
  ${If} $0 == $INSTDIR
    DeleteRegValue SHELL_CONTEXT "${UNINSTALL_REGISTRY_KEY}" UninstallString
    !ifdef UNINSTALL_REGISTRY_KEY_2
      DeleteRegValue SHELL_CONTEXT "${UNINSTALL_REGISTRY_KEY_2}" UninstallString
    !endif
  ${EndIf}
  ClearErrors
  Pop $0
!macroend

; An old version elsewhere (or one installed for all users) that could not be removed
; does not stop the new one.
!macro kortesIgnoreOldUninstaller
  ${If} $R0 != 0
    !insertmacro kortesMoveOldResources
    !insertmacro kortesDeleteOldFolders
  ${EndIf}
  ClearErrors
!macroend
!macro customUnInstallCheck
  !insertmacro kortesIgnoreOldUninstaller
!macroend
!macro customUnInstallCheckCurrentUser
  !insertmacro kortesIgnoreOldUninstaller
!macroend

; Runs where the stock "is the app running?" check runs: before the old version is
; removed. It keeps that check and then clears the way.
!macro customCheckAppRunning
  !ifndef BUILD_UNINSTALLER
    ; An update is started by the app, whose working folder is the install folder
    ; (the shortcut's "Start in"), and this installer inherits it. A process sitting
    ; in $INSTDIR keeps the old version's uninstaller from renaming it (1.0.6 on:
    ; customRemoveFiles), which then fails forever with "can't close the app". Leave it
    ; before anything else; the old uninstaller and the background deletes inherit it.
    SetOutPath $TEMP
  !endif
  !insertmacro IS_POWERSHELL_AVAILABLE
  !insertmacro _CHECK_APP_RUNNING
  !insertmacro kortesStopLeftovers
  !ifndef BUILD_UNINSTALLER
    ${IfNot} ${Silent}
      !insertmacro MUI_HEADER_TEXT "Instalando o Kortes" "Leva de 1 a 3 minutos. Pode deixar esta janela aberta."
      SetDetailsPrint textonly
      DetailPrint "Preparando a instalação..."
    ${EndIf}
    kortesMoveAgain:
    !insertmacro kortesMoveOldResources
    ${If} ${Errors}
      MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "Outro programa está usando os arquivos do Kortes, e a atualização não pode continuar.$\r$\n$\r$\nFeche as pastas e os programas abertos e clique em Repetir. Se não resolver, clique em Cancelar, reinicie o computador e abra este instalador de novo.$\r$\n$\r$\nNada foi alterado: seus vídeos e o Kortes que já estava instalado continuam no lugar." /SD IDCANCEL IDRETRY kortesMoveAgain
      SetErrorLevel 2
      Quit
    ${EndIf}
    !insertmacro kortesDeleteOldFolders
    !insertmacro kortesSkipOldUninstaller
    ${IfNot} ${Silent}
      DetailPrint "Copiando os arquivos do Kortes (são muitos, pode parecer parado por um tempo)..."
      ; The status line keeps this text while the files are copied.
      SetDetailsPrint none
    ${EndIf}
  !endif
!macroend

; Uninstall (and the old-version step of a future update): one rename instead of
; deleting the files one by one.
!macro customRemoveFiles
  SetOutPath $TEMP
  Push $0
  Push $1
  System::Call 'kernel32::GetTickCount()i.r0'
  StrCpy $1 "$INSTDIR.antigo-$0"
  ClearErrors
  Rename "$INSTDIR" "$1"
  ${If} ${Errors}
    ${If} ${isUpdated}
      ; The folder is held, but its bulk can usually still be moved; only a file in
      ; use among the resources stops the update, with nothing removed.
      !insertmacro kortesMoveOldResources
      ${If} ${Errors}
        Abort `Can't rename "$INSTDIR" to "$1".`
      ${EndIf}
      !insertmacro kortesDeleteOldFolders
    ${EndIf}
    RMDir /r $INSTDIR
  ${Else}
    ExecShell "" "$SYSDIR\cmd.exe" '/c rd /s /q "$1"' SW_HIDE
  ${EndIf}
  Pop $1
  Pop $0
!macroend
