$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$firewallScript = (Resolve-Path (Join-Path $PSScriptRoot '..\..\tools\jianji-firewall.ps1')).Path
$testProgram = 'C:\Jianji\jianji.exe'
$global:JianjiFwTestRemoved = [Collections.Generic.List[string]]::new()
$global:JianjiFwTestCreated = $null

$global:JianjiFwTestRules = @(
    [pscustomobject]@{ Name = 'Jianji-LAN-8008'; DisplayName = '简记（局域网 TCP 8008）'; Program = $testProgram },
    [pscustomobject]@{ Name = '{legacy-guid}'; DisplayName = 'Jianji-LAN'; Program = 'Any' },
    [pscustomobject]@{ Name = 'TCP Query User{guid}C:\Jianji\jianji.exe'; DisplayName = '简记'; Program = $testProgram }
)

function Get-NetFirewallRule {
    param(
        [string]$PolicyStore,
        [string]$Name,
        [string]$DisplayName,
        $AssociatedNetFirewallApplicationFilter,
        $ErrorAction
    )
    if ($PSBoundParameters.ContainsKey('Name')) {
        return @($global:JianjiFwTestRules | Where-Object { $_.Name -ieq $Name })
    }
    if ($PSBoundParameters.ContainsKey('DisplayName')) {
        return @($global:JianjiFwTestRules | Where-Object { $_.DisplayName -ieq $DisplayName })
    }
    if ($PSBoundParameters.ContainsKey('AssociatedNetFirewallApplicationFilter')) {
        return @($global:JianjiFwTestRules | Where-Object {
            $_.Program -ieq $AssociatedNetFirewallApplicationFilter.Program
        })
    }
    return @($global:JianjiFwTestRules)
}

function Get-NetFirewallApplicationFilter {
    param([string]$PolicyStore)
    return @([pscustomobject]@{ Program = $testProgram })
}

function Remove-NetFirewallRule {
    param([string]$PolicyStore, [string]$Name, $ErrorAction)
    $global:JianjiFwTestRemoved.Add($Name)
}

function New-NetFirewallRule {
    param(
        [string]$PolicyStore, [string]$Name, [string]$DisplayName, [string]$Description,
        $Enabled, $Direction, $Action, [string]$Program, $Protocol, $LocalPort,
        $RemoteAddress, $Profile
    )
    $global:JianjiFwTestCreated = [pscustomobject]@{
        Name = $Name; DisplayName = $DisplayName; Program = $Program
        Protocol = $Protocol; LocalPort = $LocalPort
        RemoteAddress = $RemoteAddress; Profile = $Profile
    }
}

& $firewallScript -Mode Disable -ProgramPath $testProgram -Port 8008
$actualRemoved = @($global:JianjiFwTestRemoved | Sort-Object -Unique)
$expectedRemoved = @('{legacy-guid}', 'Jianji-LAN-8008', 'TCP Query User{guid}C:\Jianji\jianji.exe') | Sort-Object
if (($actualRemoved -join '|') -ne ($expectedRemoved -join '|')) {
    throw "Disable 清理范围不正确：$($actualRemoved -join ', ')"
}

$global:JianjiFwTestRemoved.Clear()
& $firewallScript -Mode Enable -ProgramPath $testProgram -Port 8008
if (-not $global:JianjiFwTestCreated) { throw 'Enable 未创建规范规则' }
if ($global:JianjiFwTestCreated.Name -ne 'Jianji-LAN-8008' -or
    $global:JianjiFwTestCreated.Program -ine $testProgram -or
    [string]$global:JianjiFwTestCreated.LocalPort -ne '8008' -or
    [string]$global:JianjiFwTestCreated.RemoteAddress -ne 'LocalSubnet' -or
    [string]$global:JianjiFwTestCreated.Profile -ne 'Any') {
    throw "Enable 规则参数不正确：$($global:JianjiFwTestCreated | ConvertTo-Json -Compress)"
}

Write-Output '[ok] 安装器防火墙幂等与卸载清理测试通过'

$installerSource = Get-Content (Join-Path $PSScriptRoot '..\..\jianji-installer.iss') -Raw -Encoding UTF8
foreach ($requiredDelete in @('config.yaml', 'config.yaml.tmp')) {
    $escapedName = [regex]::Escape("DeleteFile(ExpandConstant('{app}\$requiredDelete'))")
    if ($installerSource -notmatch $escapedName) {
        throw "卸载器的完整清理分支未删除 $requiredDelete"
    }
}
if ($installerSource -notmatch '删除全部本地数据和设置（数据库/附件/备份/配置）') {
    throw '卸载确认文案没有明确说明会删除配置'
}
if (-not $installerSource.Contains("DelTree(ExpandConstant('{app}'), True, True, True)")) {
    throw '完整卸载后未再次递归删除安装根目录'
}
if ($installerSource -notmatch '安装目录仍被其他程序占用，无法完全删除') {
    throw '安装根目录清理失败时缺少可见提示'
}
if ($installerSource -notmatch '「是」将彻底删除整个安装目录') {
    throw '卸载确认文案没有明确说明完整清理范围'
}
if ($installerSource -notmatch "Pos\('/PURGE', UpperCase\(GetCmdTail\)\) > 0" -or
    $installerSource -notmatch 'if PurgeRequested then') {
    throw '卸载器缺少可自动验证的显式 /PURGE 完整清理入口'
}
Write-Output '[ok] 安装器完整卸载与根目录清理测试通过'

foreach ($upgradeContract in @(
    'function PrepareToInstall(var NeedsRestart: Boolean): String;',
    "'/End /TN JianjiStart'",
    "'/End /TN JianjiBackup'",
    "'/F /T /IM jianji.exe'",
    'if IsJianjiStopped then',
    '安装尚未修改任何程序文件'
)) {
    if (-not $installerSource.Contains($upgradeContract)) {
        throw "覆盖安装停机契约缺失：$upgradeContract"
    }
}
# F11：只读安装脚本。两个错误分支都必须在首条停机命令前返回非空错误。
$prepare = $installerSource.Substring($installerSource.IndexOf('function PrepareToInstall('))
$preflight = $prepare.Substring(0, $prepare.IndexOf("Exec(ExpandConstant('{sys}"))
if ($preflight -notmatch "(?s)if not FileExists\(ExpandConstant\('\{app\}\\jianji\.exe'\)\) then\s+begin\s+if FileExists\(ExpandConstant\('\{app\}\\data\.db'\)\) then\s+begin\s+Result := '[^']+'.*?Exit;\s+end;\s+end\s+else\s+begin") {
    throw '全新安装才可跳过备份，缺失旧程序但仍有库时须中止'
}
if ($preflight -notmatch "(?s)if not Exec\(ExpandConstant\('\{app\}\\jianji\.exe'\), '--backup',.*?ewWaitUntilTerminated, ResultCode\) then\s+begin\s+Result := '[^']+'.*?SysErrorMessage\(ResultCode\).*?Exit;\s+end;\s+if ResultCode <> 0 then\s+begin\s+Result := '[^']+'.*?IntToStr\(ResultCode\).*?backup\.log.*?Exit;\s+end;\s+end;\s*$") {
    throw '覆盖安装须等待备份，启动失败或退出非零时提示原因并在停止任何任务前退出'
}
Write-Output '[ok] 覆盖安装前备份、停机与失败可见性测试通过'

foreach ($serviceContract in @(
    'Source: "tools\jianji-watchdog.ps1"; DestDir: "{app}\tools"',
    'Source: "tools\jianji-service-manager.ps1"; DestDir: "{app}\tools"',
    'Source: "tools\jianji-scheduled-tasks.ps1"; DestDir: "{app}\tools"',
    'Name: "{group}\简记服务管理"',
    '-Mode Install -ProgramPath ""{app}\jianji.exe""',
    '-DisableWatchdog"; Check: NoStart',
    '-Mode Remove -ProgramPath ""{app}\jianji.exe""',
    '/Change /TN JianjiWatchdog /DISABLE',
    '/End /TN JianjiWatchdog',
    '/Delete /F /TN JianjiWatchdog'
)) {
    if (-not $installerSource.Contains($serviceContract)) {
        throw "服务管理与看门狗安装契约缺失：$serviceContract"
    }
}
$watchdogDisable = $installerSource.IndexOf("'/Change /TN JianjiWatchdog /DISABLE'")
$killJianji = $installerSource.IndexOf("'/F /T /IM jianji.exe'")
if ($watchdogDisable -lt 0 -or $killJianji -lt 0 -or $watchdogDisable -gt $killJianji) {
    throw '覆盖安装必须先停用看门狗，再结束旧版 jianji.exe'
}
$managerSource = Get-Content (Join-Path $PSScriptRoot '..\..\tools\jianji-service-manager.ps1') -Raw -Encoding UTF8
foreach ($actionName in @('StartService', 'StopService', 'RestartService', 'EnableWatchdog',
                           'DisableWatchdog', 'StopBoth', 'CheckNow')) {
    if (-not $managerSource.Contains("'$actionName'")) { throw "服务管理器缺少操作：$actionName" }
}
$watchdogSource = Get-Content (Join-Path $PSScriptRoot '..\..\tools\jianji-watchdog.ps1') -Raw -Encoding UTF8
foreach ($watchdogContract in @('/api/health', 'Start-Process -FilePath $ProgramPath',
                                 "-Result 'recovered'", 'Write-WatchdogStatus')) {
    if (-not $watchdogSource.Contains($watchdogContract)) { throw "看门狗恢复契约缺失：$watchdogContract" }
}
Write-Output '[ok] 服务管理、看门狗与卸载收口契约测试通过'

foreach ($contract in @(
    'SetupIconFile=assets\windows\jianji-installer.ico',
    'UninstallDisplayIcon={app}\jianji-shortcut.ico',
    'IconFilename: "{app}\jianji-shortcut.ico"'
)) {
    if (-not $installerSource.Contains($contract)) {
        throw "安装器图标契约缺失：$contract"
    }
}
Write-Output '[ok] 安装包、卸载列表与快捷方式图标契约测试通过'

Remove-Variable JianjiFwTestRemoved, JianjiFwTestCreated, JianjiFwTestRules -Scope Global
