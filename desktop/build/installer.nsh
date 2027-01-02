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

Var kortesPowerShell ; 1 when PowerShell answers (the template's own variable comes too late for a function)
Var kortesRunning ; 1 while the app, or anything it started, is still running

; Delete, in the background and hidden, every "<install dir>.antigo-*" folder left
; by this or an earlier run (a reboot mid-delete leaves one behind).
!macro kortesDeleteOldFolders
  ExecShell "" "$SYSDIR\cmd.exe" '/c for /d %d in ("$INSTDIR.antigo-*") do rd /s /q "%d"' SW_HIDE
!macroend

; Is anything from the install folder running (1 in $kortesRunning)? With STOP "1" it is
; also stopped, for up to ~10 s: the app first, since it starts again a part that stops.
; Replaces the stock check, which tried twice and gave up with "can't close Kortes",
; never saw a single leftover process (".Count" is empty for one in Windows PowerShell)
; and broke on an apostrophe in the path. An app opened as administrator hides its path:
; it is known by its name.
!macro kortesProcesses STOP
  Push $0
  ${If} $kortesPowerShell == 1
    System::Call 'kernel32::SetEnvironmentVariable(t "KORTES_DIR", t "$INSTDIR\")i'
    System::Call 'kernel32::SetEnvironmentVariable(t "KORTES_STOP", t "${STOP}")i'
    nsExec::Exec `"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NonInteractive -C "foreach ($$n in 1..25) { $$p = @(Get-CimInstance -ClassName Win32_Process | ? { ($$_.Path -and $$_.Path.StartsWith($$env:KORTES_DIR, 'OrdinalIgnoreCase') -and $$_.Name -notlike 'Uninstall*' -and $$_.Name -notlike 'KortesSetup*') -or (-not $$_.Path -and $$_.Name -eq '${APP_EXECUTABLE_FILENAME}') } | Sort-Object { $$_.Name -ne '${APP_EXECUTABLE_FILENAME}' }); if ($$p.Length -eq 0) { exit 0 }; if ($$env:KORTES_STOP -ne '1') { exit 7 }; $$p | % { Stop-Process -Id $$_.ProcessId -Force -ErrorAction SilentlyContinue }; Start-Sleep -Milliseconds 300 }; exit 7"`
    Pop $0
    ${If} $0 == 7
      StrCpy $kortesRunning 1
    ${Else}
      StrCpy $kortesRunning 0
    ${EndIf}
  ${Else}
    !if "${STOP}" == "1"
      nsExec::Exec `"$SYSDIR\taskkill.exe" /F /T /IM "${APP_EXECUTABLE_FILENAME}"`
      Pop $0
      Sleep 1500
    !endif
    nsExec::Exec `"$SYSDIR\cmd.exe" /C tasklist /FI "IMAGENAME eq ${APP_EXECUTABLE_FILENAME}" /FO CSV /NH | "$SYSDIR\findstr.exe" /B /I /C:"\"${APP_EXECUTABLE_FILENAME}\""`
    Pop $0
    ${If} $0 == 0
      StrCpy $kortesRunning 1
    ${Else}
      StrCpy $kortesRunning 0
    ${EndIf}
  ${EndIf}
  Pop $0
!macroend

; Close the app (asked once, unless it is the app itself updating) and all it started.
!macro kortesCloseApp
  ${If} ${isUpdated}
    ; The app is on its way out by itself.
    Sleep 1500
  ${EndIf}
  !insertmacro kortesProcesses "0"
  ${If} $kortesRunning == 1
    ${IfNot} ${isUpdated}
      MessageBox MB_OKCANCEL|MB_ICONINFORMATION "O Kortes está aberto. Clique em OK para fechá-lo e continuar.$\r$\n$\r$\nSe ele estiver cortando um vídeo, o trabalho continua quando você abrir o Kortes de novo." /SD IDOK IDOK +2
      Quit
    ${EndIf}
    DetailPrint "Fechando o Kortes..."
    !insertmacro kortesProcesses "1"
    ${DoWhile} $kortesRunning == 1
      MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "O Kortes não fechou. Ele pode ter sido aberto como administrador.$\r$\n$\r$\nClique em Repetir e, se o Windows pedir permissão, clique em Sim: o instalador fecha o Kortes e continua.$\r$\n$\r$\nSe não resolver, clique em Cancelar, reinicie o computador e abra este instalador de novo." /SD IDCANCEL IDRETRY +3
      SetErrorLevel 2
      Quit
      ExecShellWait "runas" "$SYSDIR\taskkill.exe" '/F /T /IM "${APP_EXECUTABLE_FILENAME}"' SW_HIDE
      ClearErrors
      !insertmacro kortesProcesses "1"
    ${Loop}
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

; Runs after the old version is out of the way and before the new files are copied.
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
  ; Nobody opens Kortes while its files are being copied: that kept the new Kortes.exe
  ; from being written.
  Delete "$INSTDIR\${APP_EXECUTABLE_FILENAME}"
  ${If} ${Errors}
    !insertmacro kortesProcesses "1"
    Delete "$INSTDIR\${APP_EXECUTABLE_FILENAME}"
  ${EndIf}
  ClearErrors
!macroend
!macro customUnInstallCheckCurrentUser
  !insertmacro kortesIgnoreOldUninstaller
!macroend

; Runs where the stock "is the app running?" check runs: before the old version is
; removed. It closes the app and then clears the way.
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
  ${If} $IsPowerShellAvailable == 0
    StrCpy $kortesPowerShell 1
  ${EndIf}
  !insertmacro kortesCloseApp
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
