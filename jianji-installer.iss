; 简记 Windows 安装包（P3）
; 编译：ISCC.exe jianji-installer.iss   （Inno Setup 6）
; 产物：installer\JianJi-Setup-<VERSION>.exe —— 双击安装即用：
;   装到 C:\Jianji、开机自启计划任务、每日 03:17 备份任务、
;   默认放行局域网防火墙（可取消勾选）、桌面/开始菜单「打开简记」直连浏览器。
; 测试参数：/NOSTART 安装完不立即启动服务（本机已有开发实例时避免端口冲突）。

#define MyAppName "简记"
#ifndef MyAppVersion
  #error MyAppVersion must be passed by release.ps1 from the repository VERSION file
#endif
#define MyAppPort "8008"

[Setup]
AppId={{D3B6E9A4-7C21-4F5D-8E90-2A6B1C4D5E6F}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher=ZhouKe
DefaultDirName=C:\Jianji
DisableDirPage=no
DisableProgramGroupPage=yes
DefaultGroupName={#MyAppName}
OutputDir=installer
OutputBaseFilename=JianJi-Setup-{#MyAppVersion}
Compression=lzma2/max
SolidCompression=yes
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=admin
WizardStyle=modern
UninstallDisplayName={#MyAppName}
SetupIconFile=assets\windows\jianji-installer.ico
UninstallDisplayIcon={app}\jianji-shortcut.ico
CloseApplications=yes

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式（打开简记）"
Name: "lanopen"; Description: "允许局域网访问：绑定 0.0.0.0 并放行 Windows 防火墙 TCP {#MyAppPort}（取消则仅本机可访问）"

[Files]
Source: "backend\dist\jianji\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "tools\jianji-firewall.ps1"; DestDir: "{app}\tools"; Flags: ignoreversion
Source: "tools\jianji-watchdog.ps1"; DestDir: "{app}\tools"; Flags: ignoreversion
Source: "tools\jianji-service-manager.ps1"; DestDir: "{app}\tools"; Flags: ignoreversion
Source: "tools\jianji-scheduled-tasks.ps1"; DestDir: "{app}\tools"; Flags: ignoreversion
Source: "assets\windows\jianji-shortcut.ico"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\打开简记"; Filename: "http://127.0.0.1:{#MyAppPort}"; IconFilename: "{app}\jianji-shortcut.ico"
Name: "{group}\简记服务管理"; Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File ""{app}\tools\jianji-service-manager.ps1"""; WorkingDir: "{app}"; IconFilename: "{app}\jianji-shortcut.ico"
Name: "{autodesktop}\打开简记"; Filename: "http://127.0.0.1:{#MyAppPort}"; IconFilename: "{app}\jianji-shortcut.ico"; Tasks: desktopicon

[Run]
; 开机服务、每日备份和每分钟看门狗统一注册；已存在则先停止并重建（升级友好）。
Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; Parameters: "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File ""{app}\tools\jianji-scheduled-tasks.ps1"" -Mode Install -ProgramPath ""{app}\jianji.exe"""; Check: NotNoStart; StatusMsg: "注册服务与自动恢复任务…"; Flags: runhidden waituntilterminated
Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; Parameters: "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File ""{app}\tools\jianji-scheduled-tasks.ps1"" -Mode Install -ProgramPath ""{app}\jianji.exe"" -DisableWatchdog"; Check: NoStart; StatusMsg: "注册服务任务（暂不启用自动恢复）…"; Flags: runhidden waituntilterminated
; 选择局域网时监听所有本机地址；取消时只监听回环地址。命令只改 host，保留用户其他配置。
Filename: "{app}\jianji.exe"; Parameters: "--set-listen-host 0.0.0.0"; Tasks: lanopen; StatusMsg: "配置局域网监听…"; Flags: runhidden waituntilterminated
Filename: "{app}\jianji.exe"; Parameters: "--set-listen-host 127.0.0.1"; Tasks: not lanopen; StatusMsg: "配置仅本机访问…"; Flags: runhidden waituntilterminated
; 脚本先清理同名旧规则及同安装路径的 Windows 自动程序规则，再按当前选择重建，覆盖安装不会累积。
Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; Parameters: "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File ""{app}\tools\jianji-firewall.ps1"" -Mode Enable -ProgramPath ""{app}\jianji.exe"" -Port {#MyAppPort}"; Tasks: lanopen; StatusMsg: "配置局域网防火墙…"; Flags: runhidden waituntilterminated
Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; Parameters: "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File ""{app}\tools\jianji-firewall.ps1"" -Mode Disable -ProgramPath ""{app}\jianji.exe"" -Port {#MyAppPort}"; Tasks: not lanopen; StatusMsg: "清理简记防火墙规则…"; Flags: runhidden waituntilterminated
; 立即拉起服务并打开浏览器（/NOSTART 跳过，供本机共存测试）
Filename: "{app}\jianji.exe"; WorkingDir: "{app}"; StatusMsg: "启动简记服务…"; Check: NotNoStart; Flags: nowait runhidden
Filename: "http://127.0.0.1:{#MyAppPort}"; Description: "立即在浏览器打开简记"; Check: NotNoStart; Flags: shellexec nowait postinstall skipifsilent

[UninstallRun]
; 先停止并删除看门狗/启动/备份任务，避免卸载期间重新拉起服务。
Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; Parameters: "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File ""{app}\tools\jianji-scheduled-tasks.ps1"" -Mode Remove -ProgramPath ""{app}\jianji.exe"""; Flags: runhidden waituntilterminated; RunOnceId: "DelAllTasksPowerShell"
Filename: "{sys}\schtasks.exe"; Parameters: "/End /TN JianjiWatchdog"; Flags: runhidden waituntilterminated; RunOnceId: "EndWatchdogFallback"
Filename: "{sys}\schtasks.exe"; Parameters: "/Delete /F /TN JianjiWatchdog"; Flags: runhidden waituntilterminated; RunOnceId: "DelWatchdogFallback"
Filename: "{sys}\taskkill.exe"; Parameters: "/IM jianji.exe /F"; Flags: runhidden; RunOnceId: "KillJianji"
Filename: "{sys}\schtasks.exe"; Parameters: "/Delete /F /TN JianjiStart"; Flags: runhidden; RunOnceId: "DelStart"
Filename: "{sys}\schtasks.exe"; Parameters: "/Delete /F /TN JianjiBackup"; Flags: runhidden; RunOnceId: "DelBackup"
Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; Parameters: "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File ""{app}\tools\jianji-firewall.ps1"" -Mode Disable -ProgramPath ""{app}\jianji.exe"" -Port {#MyAppPort}"; Flags: runhidden waituntilterminated; RunOnceId: "DelFwPowerShell"
; 即使脚本文件意外缺失或 PowerShell 执行失败，仍按显示名和程序路径做三道卸载兜底。
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""简记（局域网 TCP 8008）"""; Flags: runhidden waituntilterminated; RunOnceId: "DelFwCanonical"
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=Jianji-LAN"; Flags: runhidden waituntilterminated; RunOnceId: "DelFwLegacy"
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=all program=""{app}\jianji.exe"""; Flags: runhidden waituntilterminated; RunOnceId: "DelFwProgram"

[Code]
function NotNoStart: Boolean;
begin
  Result := Pos('/NOSTART', UpperCase(GetCmdTail)) = 0;
end;

function NoStart: Boolean;
begin
  Result := not NotNoStart;
end;

function PurgeRequested: Boolean;
begin
  Result := Pos('/PURGE', UpperCase(GetCmdTail)) > 0;
end;

function IsJianjiStopped: Boolean;
var
  ResultCode: Integer;
begin
  Result := Exec(
    ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
    '-NoProfile -NonInteractive -Command "$p = Get-Process -Name ''jianji'' -ErrorAction SilentlyContinue; if ($p) { exit 1 } else { exit 0 }"',
    '', SW_HIDE, ewWaitUntilTerminated, ResultCode) and (ResultCode = 0);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ResultCode: Integer;
  Attempt: Integer;
begin
  Result := '';
  { 旧程序缺失但仍有数据库时，不能把损坏的安装当作全新安装。 }
  if not FileExists(ExpandConstant('{app}\jianji.exe')) then
  begin
    if FileExists(ExpandConstant('{app}\data.db')) then
    begin
      Result := '检测到已有数据库，但找不到旧版简记，无法备份。' + #13#10 +
                '请先恢复 ' + ExpandConstant('{app}\jianji.exe') + ' 后重试，或选择空目录安装。';
      Exit;
    end;
  end
  else
  begin
    if not Exec(ExpandConstant('{app}\jianji.exe'), '--backup', ExpandConstant('{app}'),
                SW_HIDE, ewWaitUntilTerminated, ResultCode) then
    begin
      Result := '无法启动旧版简记进行备份，已暂停安装。' + #13#10 +
                SysErrorMessage(ResultCode) + #13#10 +
                '请检查 ' + ExpandConstant('{app}\jianji.exe') + ' 是否完整且有运行权限，然后重试。';
      Exit;
    end;
    if ResultCode <> 0 then
    begin
      Result := '升级前备份失败（退出码 ' + IntToStr(ResultCode) + '），已暂停安装。' + #13#10 +
                '请检查磁盘空间、目录写入权限及备份日志，解决问题后重试。' + #13#10 +
                ExpandConstant('{app}\data\backup.log');
      Exit;
    end;
  end;
  Exec(ExpandConstant('{sys}\schtasks.exe'), '/Change /TN JianjiWatchdog /DISABLE', '',
       SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Exec(ExpandConstant('{sys}\schtasks.exe'), '/End /TN JianjiWatchdog', '',
       SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Exec(ExpandConstant('{sys}\schtasks.exe'), '/End /TN JianjiStart', '',
       SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Exec(ExpandConstant('{sys}\schtasks.exe'), '/End /TN JianjiBackup', '',
       SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /T /IM jianji.exe', '',
       SW_HIDE, ewWaitUntilTerminated, ResultCode);

  for Attempt := 1 to 12 do
  begin
    if IsJianjiStopped then
      Exit;
    Sleep(250);
  end;

  Result := '无法停止已安装的简记，安装尚未修改任何程序文件。' + #13#10 +
            '请在任务管理器中结束 jianji.exe，然后重新运行安装包。';
end;

procedure PurgeInstallDirectory;
begin
  DelTree(ExpandConstant('{app}\data'), True, True, True);
  DeleteFile(ExpandConstant('{app}\data.db'));
  DeleteFile(ExpandConstant('{app}\data.db-wal'));
  DeleteFile(ExpandConstant('{app}\data.db-shm'));
  DeleteFile(ExpandConstant('{app}\config.yaml'));
  DeleteFile(ExpandConstant('{app}\config.yaml.tmp'));
  { Inno 此前已尝试删除程序文件；数据在 usPostUninstall 才清理，必须再次递归删除根目录。 }
  if (not DelTree(ExpandConstant('{app}'), True, True, True)) and
     DirExists(ExpandConstant('{app}')) then
    MsgBox('简记已卸载，但安装目录仍被其他程序占用，无法完全删除：' + #13#10 +
           ExpandConstant('{app}') + #13#10 +
           '请关闭占用该目录的程序后手动删除。', mbError, MB_OK);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
  begin
    if PurgeRequested then
    begin
      PurgeInstallDirectory;
      Exit;
    end;
    if UninstallSilent then
      Exit;  { 静默卸载保守处理：保留数据 }
    if MsgBox('是否同时删除全部本地数据和设置（数据库/附件/备份/配置）？' + #13#10 +
              '「是」将彻底删除整个安装目录；「否」将保留 ' + ExpandConstant('{app}') +
              ' 中的数据和配置，重装后可继续使用。', mbConfirmation, MB_YESNO) = IDYES then
      PurgeInstallDirectory;
  end;
end;
