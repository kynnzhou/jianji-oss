param(
    # 公开仓 owner/name（如 kynnzhou/jianji-release）
    [string]$Repo = '',
    # 标签（如 v1.0.50）与版本号（如 1.0.50）
    [string]$Tag = '',
    [string]$Version = '',
    # Release 标题与发布说明文件（整份 RELEASE-NOTES.md）
    [string]$Title = '',
    [string]$NotesFile = '',
    # 随 Release 发布的文件清单：一行一个路径（相对当前目录）
    [string]$AssetManifest = '',
    # gh 可执行文件；测试时换成会记录调用的假 gh
    [string]$Gh = 'gh',
    # 只载入函数、不执行（测试 dot-source 本文件后直接调纯判断函数）
    [switch]$Library
)

# 发版流水线的「发布公开仓 Release」只走这一个脚本：同标签的 Release 不存在就新建，已存在就覆盖。
# 已存在有两种来源，都不是「发错了」——
#   补发：标签挪到修复提交后强推，流水线重跑（2026-12-21 v1.0.50，当时要先手删 Release）；
#   重跑：Release 发出去之后的步骤红了，在 Actions 页面重跑失败的作业。
# 以前这里是一条 gh release create，两种情况都直接失败。
# 守卫：tests/release/publish-release.test.ps1（用假 gh 记录调用）。
# 流水线经 `powershell -File` 调用（Windows PowerShell 5.1），所以写法要同时兼容 5.1 与 7。

# 查询结果 → exists / absent / error（纯判断，不联网）。
# gh release view 找不到时报「release not found」或「Not Found (HTTP 404)」；
# 凭据、网络、限流等其它失败一律当 error——分不清就不发，宁可让这一步红。
function Get-ReleaseState([int]$QueryExitCode, [string]$QueryText) {
    if ($QueryExitCode -eq 0) { return 'exists' }
    if ($QueryText -match 'not found|HTTP 404') { return 'absent' }
    return 'error'
}

# 发布计划（纯判断）：每一步 = @{ Name = create | upload | edit | delete-asset; Args = gh 的参数 }。
function Get-PublishPlan([string]$State, [string]$Repo, [string]$Tag, [string]$Title, [string]$NotesFile,
                        [string[]]$Assets, [string[]]$ExistingAssets) {
    $plan = @()
    if ($State -eq 'absent') {
        $plan += @{ Name = 'create'; Args = @('release', 'create', $Tag, '--repo', $Repo, '--title', $Title, '--notes-file', $NotesFile, '--latest') + $Assets }
        return $plan
    }
    if ($State -ne 'exists') { return $plan }   # 状态不明：什么都不发
    # 已存在：先换资产，再改标题与说明（资产没换成就不更新说明）；
    # 这次清单里没有的旧资产删掉——补发后的 Release 与首发一致，不留上一轮的尾巴。
    $plan += @{ Name = 'upload'; Args = @('release', 'upload', $Tag, '--repo', $Repo, '--clobber') + $Assets }
    $plan += @{ Name = 'edit'; Args = @('release', 'edit', $Tag, '--repo', $Repo, '--title', $Title, '--notes-file', $NotesFile, '--latest') }
    foreach ($stale in @($ExistingAssets | Where-Object { $Assets -notcontains $_ })) {
        $plan += @{ Name = 'delete-asset'; Args = @('release', 'delete-asset', $Tag, $stale, '--repo', $Repo, '--yes') }
    }
    return $plan
}

# 跑一次 gh，带回退出码与输出（stdout 与 stderr 合并）。只有 Publish-Release 调它。
function Invoke-Gh([string]$GhPath, [string[]]$GhArgs) {
    # gh 查不到 Release 时往 stderr 写一行并以 1 退出；PowerShell 5.1 在 Stop 模式下会把原生命令的
    # stderr 当错误抛出。这里只在本次调用内放宽，退出码由调用方判断。
    $ErrorActionPreference = 'Continue'
    $lines = & $GhPath @GhArgs 2>&1
    $code = $LASTEXITCODE
    $text = (@($lines | ForEach-Object { "$_" }) -join "`n").Trim()
    return @{ ExitCode = $code; Text = $text }
}

# 给 Actions 的步骤摘要写一行（文件不存在就新建；UTF-8 不带 BOM，5.1 与 7 一致）。
function Add-StepSummary([string]$Line) {
    if ($env:GITHUB_STEP_SUMMARY) {
        [IO.File]::AppendAllText($env:GITHUB_STEP_SUMMARY, "$Line`n", [Text.UTF8Encoding]::new($false))
    }
}

function Publish-Release {
    foreach ($name in 'Repo', 'Tag', 'Version', 'Title', 'NotesFile', 'AssetManifest') {
        if (-not (Get-Variable -Name $name -ValueOnly)) { throw "缺少参数：-$name" }
    }
    if ($Tag -ne "v$Version") { throw "标签与版本号对不上：-$Tag $Tag、-$Version $Version" }
    if (-not (Test-Path -LiteralPath $NotesFile -PathType Leaf)) { throw "发布说明文件不存在：$NotesFile" }
    $assets = @(Get-Content -LiteralPath $AssetManifest -Encoding UTF8 | ForEach-Object { $_.Trim() } | Where-Object { $_ })
    if ($assets.Count -eq 0) { throw "资产清单是空的：$AssetManifest" }
    foreach ($asset in $assets) {
        if (-not (Test-Path -LiteralPath $asset -PathType Leaf)) { throw "资产文件不存在（不发半个 Release）：$asset" }
    }

    $query = Invoke-Gh $Gh @('release', 'view', $Tag, '--repo', $Repo, '--json', 'id,assets')
    $state = Get-ReleaseState $query.ExitCode $query.Text
    if ($state -eq 'error') { throw "查不到 $Repo 上 $Tag 的 Release 状态，不做任何发布：$($query.Text)" }
    $existing = @()
    if ($state -eq 'exists') {
        $existing = @(($query.Text | ConvertFrom-Json).assets | ForEach-Object { $_.name })
    }
    $plan = @(Get-PublishPlan $state $Repo $Tag $Title $NotesFile $assets $existing)
    foreach ($step in $plan) {
        $result = Invoke-Gh $Gh $step.Args
        if ($result.ExitCode -ne 0) { throw "gh $($step.Args[0]) $($step.Args[1]) 失败：$($result.Text)" }
    }

    $action = if ($state -eq 'exists') { 'update' } else { 'create' }
    $said = if ($state -eq 'exists') { '已存在，已覆盖（补发或重跑）' } else { '已新建' }
    Write-Host "Release $Tag -> $Repo：$said（资产 $($assets.Count) 个）"
    Add-StepSummary "### Release $Tag：$said"
    Write-Output "RELEASE_PUBLISHED action=$action assets=$($assets.Count)"
}

if ($Library) { return }

try {
    # Actions 的日志按 UTF-8 解码；没有控制台的极端环境下设不了也不影响发布
    try { [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false) } catch { }
    Publish-Release
    exit 0
} catch {
    [Console]::Error.WriteLine("发布 Release 失败：$($_.Exception.Message)")
    exit 1
}
