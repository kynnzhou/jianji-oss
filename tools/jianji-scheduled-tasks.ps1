[CmdletBinding()]
param(
    [ValidateSet('Install', 'Remove')][string]$Mode,
    [string]$ProgramPath = '',
    [switch]$DisableWatchdog,
    [switch]$SelfTest
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$startTask = 'JianjiStart'
$backupTask = 'JianjiBackup'
$watchdogTask = 'JianjiWatchdog'
$appDir = Split-Path -Parent $PSScriptRoot
if (-not $ProgramPath) { $ProgramPath = Join-Path $appDir 'jianji.exe' }
$watchdogScript = Join-Path $PSScriptRoot 'jianji-watchdog.ps1'
$configPath = Join-Path $appDir 'config.yaml'
$statusPath = Join-Path $appDir 'data\watchdog-status.json'
$logPath = Join-Path $appDir 'data\watchdog.log'
$powershellExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'

function Remove-JianjiTasks {
    foreach ($taskName in @($watchdogTask, $startTask, $backupTask)) {
        try { Stop-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue } catch {}
        Unregister-ScheduledTask -TaskName $taskName -Confirm:$false -ErrorAction SilentlyContinue
    }
}

function New-JianjiTaskDefinitions {
    # Built-in LocalService has no interactive sign-in and only standard local rights.
    # It replaces the previous SYSTEM/Highest principal for every background task.
    $principal = New-ScheduledTaskPrincipal -UserId 'S-1-5-19' -LogonType ServiceAccount -RunLevel Limited
    $startSettings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) `
        -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
    $backupSettings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 12)
    $watchdogSettings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 2)
    $start = [pscustomobject]@{
        Name = $startTask
        Action = New-ScheduledTaskAction -Execute $ProgramPath -WorkingDirectory $appDir
        Trigger = New-ScheduledTaskTrigger -AtStartup
        Settings = $startSettings
        Description = '电脑启动时运行简记服务。'
    }
    $backup = [pscustomobject]@{
        Name = $backupTask
        Action = New-ScheduledTaskAction -Execute $ProgramPath -Argument '--backup' -WorkingDirectory $appDir
        Trigger = New-ScheduledTaskTrigger -Daily -At '03:17'
        Settings = $backupSettings
        Description = '每天执行简记数据库备份。'
    }
    $watchdogArguments = '-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass ' +
        "-File `"$watchdogScript`" -ProgramPath `"$ProgramPath`" -ConfigPath `"$configPath`" " +
        "-StatusPath `"$statusPath`" -LogPath `"$logPath`""
    $watchdog = [pscustomobject]@{
        Name = $watchdogTask
        Action = New-ScheduledTaskAction -Execute $powershellExe -Argument $watchdogArguments -WorkingDirectory $appDir
        Trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
            -RepetitionInterval (New-TimeSpan -Minutes 1)
        Settings = $watchdogSettings
        Description = '每分钟检查简记健康状态，异常时自动恢复。'
    }
    return [pscustomobject]@{ Principal = $principal; Tasks = @($start, $backup, $watchdog) }
}

$definitions = New-JianjiTaskDefinitions
if ($SelfTest) {
    if ($definitions.Tasks.Count -ne 3) { throw '任务定义数量不正确' }
    foreach ($task in $definitions.Tasks) {
        if (-not $task.Action.Execute -or -not $task.Trigger) { throw "任务定义不完整：$($task.Name)" }
    }
    Write-Output "SELFTEST_OK tasks=$($definitions.Tasks.Name -join ',')"
    exit 0
}

if ($Mode -eq 'Remove') {
    Remove-JianjiTasks
    exit 0
}

if (-not (Test-Path -LiteralPath $ProgramPath -PathType Leaf)) { throw "找不到程序文件：$ProgramPath" }
if (-not (Test-Path -LiteralPath $watchdogScript -PathType Leaf)) { throw "找不到看门狗脚本：$watchdogScript" }
# SQLite、配置、附件和日志位于应用目录；只授予服务账户 Modify，避免后台进程拥有系统权限。
$acl = Get-Acl -LiteralPath $appDir
$localServiceSid = [System.Security.Principal.SecurityIdentifier]::new('S-1-5-19')
$rule = [System.Security.AccessControl.FileSystemAccessRule]::new(
    $localServiceSid, 'Modify', 'ContainerInherit,ObjectInherit', 'None', 'Allow')
$acl.SetAccessRule($rule)
Set-Acl -LiteralPath $appDir -AclObject $acl
Remove-JianjiTasks
foreach ($task in $definitions.Tasks) {
    Register-ScheduledTask -TaskName $task.Name -Action $task.Action -Trigger $task.Trigger `
        -Principal $definitions.Principal -Settings $task.Settings `
        -Description $task.Description -Force | Out-Null
}
if ($DisableWatchdog) {
    Disable-ScheduledTask -TaskName $watchdogTask | Out-Null
}
