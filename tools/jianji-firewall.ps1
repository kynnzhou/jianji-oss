[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('Enable', 'Disable')]
    [string]$Mode,

    [Parameter(Mandatory = $true)]
    [string]$ProgramPath,

    [ValidateRange(1, 65535)]
    [int]$Port = 8008
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$canonicalRuleName = 'Jianji-LAN-8008'
$canonicalDisplayName = '简记（局域网 TCP 8008）'
$legacyRuleName = 'Jianji-LAN'
$resolvedProgram = [IO.Path]::GetFullPath($ProgramPath)

# 覆盖安装必须幂等：先收集本安装器管理的规则，再逐条删除。
# 删除阶段使用 SilentlyContinue，避免一条规则已被系统/用户移除后中断余下清理。
$ruleNames = [Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
foreach ($ruleKey in @($canonicalRuleName, $legacyRuleName)) {
    @(Get-NetFirewallRule -PolicyStore PersistentStore -Name $ruleKey -ErrorAction SilentlyContinue) |
        ForEach-Object { [void]$ruleNames.Add($_.Name) }
}
foreach ($displayName in @($canonicalDisplayName, $legacyRuleName, '简记')) {
    @(Get-NetFirewallRule -PolicyStore PersistentStore -DisplayName $displayName -ErrorAction SilentlyContinue) |
        ForEach-Object { [void]$ruleNames.Add($_.Name) }
}

# Windows 在未被现有规则覆盖时会为监听程序自动创建 TCP/UDP “Query User”规则。
# 仅清理与本次安装路径完全一致的程序规则，避免旧规则随覆盖安装不断累积。
$programFilters = @(Get-NetFirewallApplicationFilter -PolicyStore PersistentStore |
    Where-Object { $_.Program -ieq $resolvedProgram })
foreach ($filter in $programFilters) {
    @(Get-NetFirewallRule -PolicyStore PersistentStore `
        -AssociatedNetFirewallApplicationFilter $filter -ErrorAction SilentlyContinue) |
        ForEach-Object { [void]$ruleNames.Add($_.Name) }
}

foreach ($ruleName in $ruleNames) {
    Remove-NetFirewallRule -PolicyStore PersistentStore -Name $ruleName -ErrorAction SilentlyContinue
}

if ($Mode -eq 'Enable') {
    New-NetFirewallRule `
        -PolicyStore PersistentStore `
        -Name $canonicalRuleName `
        -DisplayName $canonicalDisplayName `
        -Description '允许同一局域网设备访问简记；由简记安装器管理。' `
        -Enabled True `
        -Direction Inbound `
        -Action Allow `
        -Program $resolvedProgram `
        -Protocol TCP `
        -LocalPort $Port `
        -RemoteAddress LocalSubnet `
        -Profile Any | Out-Null
}
