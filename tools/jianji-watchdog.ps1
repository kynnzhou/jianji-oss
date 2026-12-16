[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$ProgramPath,
    [Parameter(Mandatory = $true)][string]$ConfigPath,
    [Parameter(Mandatory = $true)][string]$StatusPath,
    [Parameter(Mandatory = $true)][string]$LogPath,
    # 拉起后允许的最慢冷启动时长：期间视为「正在启动」，不再重复 spawn。
    [int]$BootGraceSeconds = 120,
    [switch]$SelfTest
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

# 注意：本函数与 tools/jianji-service-manager.ps1 的 Get-JianjiPort 为镜像实现
#（安装器各自分发脚本、无共享模块），改动两边要同步。
function Get-JianjiPort {
    if (Test-Path -LiteralPath $ConfigPath -PathType Leaf) {
        $match = Select-String -LiteralPath $ConfigPath -Pattern '^\s*port\s*:\s*([0-9]+)' | Select-Object -First 1
        if ($match -and [int]$match.Matches[0].Groups[1].Value -ge 1 -and
            [int]$match.Matches[0].Groups[1].Value -le 65535) {
            return [int]$match.Matches[0].Groups[1].Value
        }
    }
    return 8008
}

function Test-JianjiHealth([int]$Port) {
    try {
        $response = Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:$Port/api/health" -TimeoutSec 3
        return [int]$response.StatusCode -eq 200
    } catch {
        return $false
    }
}

function Read-PreviousStatus {
    try {
        if (Test-Path -LiteralPath $StatusPath -PathType Leaf) {
            return Get-Content -LiteralPath $StatusPath -Raw -Encoding UTF8 | ConvertFrom-Json
        }
    } catch {}
    return $null
}

function Write-WatchdogStatus([string]$Result, [string]$Message, [int]$Port, [string]$LastRecovery) {
    $parent = Split-Path -Parent $StatusPath
    if ($parent) { New-Item -ItemType Directory -Path $parent -Force | Out-Null }
    $payload = [ordered]@{
        checkedAt = (Get-Date).ToString('yyyy-MM-ddTHH:mm:ss')
        result = $Result
        message = $Message
        port = $Port
        lastRecovery = $LastRecovery
    } | ConvertTo-Json -Compress
    $temporary = "$StatusPath.$PID.tmp"
    [IO.File]::WriteAllText($temporary, $payload, [Text.UTF8Encoding]::new($false))
    Move-Item -LiteralPath $temporary -Destination $StatusPath -Force
}

function Write-WatchdogLog([string]$Message) {
    $parent = Split-Path -Parent $LogPath
    if ($parent) { New-Item -ItemType Directory -Path $parent -Force | Out-Null }
    Add-Content -LiteralPath $LogPath -Encoding UTF8 -Value "[$((Get-Date).ToString('yyyy-MM-dd HH:mm:ss'))] $Message"
}

# 只认「就是被看护的这个程序」的存活实例：先按 exe 名筛，能读到路径时再精确比对，
# 读不到路径（跨账户权限受限）时保守当作本程序的实例——宁可少拉起，不可并发拉起。
function Get-LiveJianjiProcess {
    $exeName = [IO.Path]::GetFileNameWithoutExtension($ProgramPath)
    @(Get-Process -Name $exeName -ErrorAction SilentlyContinue | Where-Object {
        try {
            if ($_.Path) { return $_.Path -ieq $ProgramPath }
        } catch {}
        return $true
    })
}

if ($SelfTest) {
    $port = Get-JianjiPort
    if ($port -lt 1 -or $port -gt 65535) { throw '端口解析失败' }
    Write-Output "SELFTEST_OK port=$port"
    exit 0
}

$port = Get-JianjiPort
$previous = Read-PreviousStatus
$lastRecovery = if ($previous -and $previous.lastRecovery) { [string]$previous.lastRecovery } else { '' }

if (Test-JianjiHealth $port) {
    Write-WatchdogStatus -Result 'healthy' -Message '服务正常' -Port $port -LastRecovery $lastRecovery
    exit 0
}

if (-not (Test-Path -LiteralPath $ProgramPath -PathType Leaf)) {
    Write-WatchdogStatus -Result 'failed' -Message '程序文件不存在' -Port $port -LastRecovery $lastRecovery
    Write-WatchdogLog "恢复失败：找不到 $ProgramPath"
    exit 2
}

# 存活实例守卫（2026-09-29 审计 P0）：init_db() 在模块导入期执行（main.py:773），早于
# 端口绑定，所以「端口不健康」不等于「没有实例在跑」。慢启动/假死期间再 spawn 一个实例，
# 会出现两个进程并发跑数据库迁移与 FTS 全量重建。故：有存活实例就一律不拉起。
$live = @(Get-LiveJianjiProcess)
if ($live.Count -gt 0) {
    $newest = $null
    foreach ($proc in $live) {
        try { if ($proc.StartTime -and (-not $newest -or $proc.StartTime -gt $newest)) { $newest = $proc.StartTime } } catch {}
    }
    if ($newest -and ((Get-Date) - $newest).TotalSeconds -lt $BootGraceSeconds) {
        $ageSec = [int]((Get-Date) - $newest).TotalSeconds
        Write-WatchdogStatus -Result 'booting' -Message "实例启动中（$ageSec 秒），暂不重复拉起" -Port $port -LastRecovery $lastRecovery
        Write-WatchdogLog "健康检查未通过，但检测到启动中的实例（$ageSec 秒 < 宽限 $BootGraceSeconds 秒），跳过拉起"
        exit 0
    }
    Write-WatchdogStatus -Result 'failed' -Message "实例存活但未响应健康检查（$($live.Count) 个），未重复拉起；请用「简记服务管理」重启" -Port $port -LastRecovery $lastRecovery
    Write-WatchdogLog "检测到 $($live.Count) 个存活实例但未通过健康检查（疑似假死）；为避免并发迁移已跳过拉起，需经服务管理或手动重启"
    exit 5
}

try {
    Start-Process -FilePath $ProgramPath -WorkingDirectory (Split-Path -Parent $ProgramPath) -WindowStyle Hidden
} catch {
    Write-WatchdogStatus -Result 'failed' -Message '无法启动服务' -Port $port -LastRecovery $lastRecovery
    Write-WatchdogLog "恢复失败：$($_.Exception.Message)"
    exit 3
}

for ($attempt = 0; $attempt -lt 20; $attempt++) {
    Start-Sleep -Milliseconds 500
    if (Test-JianjiHealth $port) {
        $lastRecovery = (Get-Date).ToString('yyyy-MM-ddTHH:mm:ss')
        Write-WatchdogStatus -Result 'recovered' -Message '已自动恢复服务' -Port $port -LastRecovery $lastRecovery
        Write-WatchdogLog "检测到服务异常，已成功恢复端口 $port"
        exit 0
    }
}

Write-WatchdogStatus -Result 'failed' -Message '启动后健康检查仍失败' -Port $port -LastRecovery $lastRecovery
Write-WatchdogLog "恢复失败：启动后端口 $port 在 10 秒内未通过健康检查"
exit 4
