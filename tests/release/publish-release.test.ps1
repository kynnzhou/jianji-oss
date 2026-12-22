$ErrorActionPreference = 'Stop'
# 发版流水线「发布公开仓 Release」的守卫：发布只走 tools/publish-release.ps1，且可重复执行——
# 同标签的 Release 不存在就新建；已存在（标签挪动后的补发、发布之后的步骤红了再重跑）就覆盖而不是失败。
# 2026-12-21 v1.0.50：镜像作业红在 .dockerignore，标签挪到修复提交后重跑，却要先手删公开仓的 Release——本文件为其固化。
# 本机没有 gh：用会记录每次调用的假 gh 顶上，整套不出网。被断言的字面量保持 ASCII（理由见 audit-regressions.test.ps1）。
# 调用方式有三种：流水线 `powershell -File`（看进程退出码）、release.ps1 进内调用（Stop 模式，靠抛出停住）、
# preflight-web.ps1 进程内调用（看 $LASTEXITCODE）——所以结束时显式归零、失败时显式置 1 再抛。
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$publishScript = if ($env:JIANJI_PUBLISH_SCRIPT) { $env:JIANJI_PUBLISH_SCRIPT } else { Join-Path $root 'tools\publish-release.ps1' }
function Need([bool]$condition, [string]$message) { if (-not $condition) { throw $message } }
$script:checks = 0
function Pass([bool]$condition, [string]$message) { $script:checks++; Need $condition $message }
function Has([string]$line, [string]$needle) { return ($null -ne $line) -and $line.Contains($needle) }

$tmp = Join-Path $env:TEMP ('jianji-publish-test-' + [guid]::NewGuid().ToString('N'))
$script:workDir = Join-Path $tmp 'work'
$script:logPath = Join-Path $tmp 'gh-calls.log'
$script:fakeGh = Join-Path $tmp 'gh.cmd'

# 起子进程跑被测脚本（与流水线的 `powershell -File` 同一种调用），带回退出码、输出与假 gh 记下的调用
function Invoke-Publish([string]$Mode, [string]$Tag = 'v9.9.9', [string]$Version = '9.9.9', [string]$Manifest = 'release-assets.txt') {
    $env:FAKE_GH_MODE = $Mode
    $env:FAKE_GH_LOG = $script:logPath
    if (Test-Path -LiteralPath $script:logPath) { Remove-Item -LiteralPath $script:logPath }
    $ErrorActionPreference = 'Continue'   # 被测脚本的报错走 stderr，不能在这里当异常
    # 被测脚本按 UTF-8 输出；这里按 UTF-8 解码，中文才不会被搅坏（结束前还原）
    $savedEncoding = [Console]::OutputEncoding
    try { [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false) } catch { }
    Push-Location $script:workDir
    try {
        $out = & powershell -NoProfile -ExecutionPolicy Bypass -File $publishScript -Repo 'o/r' -Tag $Tag -Version $Version `
            -Title 'JianJi 9.9.9' -NotesFile 'notes.txt' -AssetManifest $Manifest -Gh $script:fakeGh 2>&1
        $code = $LASTEXITCODE
    } finally {
        Pop-Location
        try { [Console]::OutputEncoding = $savedEncoding } catch { }
    }
    $calls = @()
    if (Test-Path -LiteralPath $script:logPath) { $calls = @(Get-Content -LiteralPath $script:logPath | Where-Object { $_ }) }
    return @{ Code = $code; Text = (@($out | ForEach-Object { "$_" }) -join "`n"); Calls = $calls }
}
# 每次调用的前两个词（release view / release create / …）——用来看调用的种类与顺序
function Get-CallKinds($calls) { return @($calls | ForEach-Object { $parts = $_ -split ' '; "$($parts[0]) $($parts[1])" }) }

try {
    # ---- 1 纯判断：查询结果三态（不联网） ----
    . $publishScript -Library
    Pass ((Get-ReleaseState 0 '') -eq 'exists') 'publish-release：查询成功应判为已存在'
    Pass ((Get-ReleaseState 1 'gh: release not found') -eq 'absent') 'publish-release：报 release not found 应判为不存在'
    Pass ((Get-ReleaseState 1 'gh: Not Found (HTTP 404)') -eq 'absent') 'publish-release：报 HTTP 404 应判为不存在'
    Pass ((Get-ReleaseState 1 'gh: Bad credentials (HTTP 401)') -eq 'error') 'publish-release：凭据错误必须判为状态不明，不能当成不存在'
    Pass ((Get-ReleaseState 1 'gh: API rate limit exceeded (HTTP 403)') -eq 'error') 'publish-release：限流必须判为状态不明，不能当成不存在'
    Pass ((Get-ReleaseState 1 '') -eq 'error') 'publish-release：失败但说不出原因必须判为状态不明'

    # ---- 2 纯判断：发布计划（不联网） ----
    $assets = @('installer\a.zip', 'installer\b.zip', 'docs\c.md')
    $plan = @(Get-PublishPlan 'absent' 'o/r' 'v9.9.9' 'T' 'notes.txt' $assets @())
    Pass ($plan.Count -eq 1 -and $plan[0].Name -eq 'create' -and ($plan[0].Args -join ' ') -eq 'release create v9.9.9 --repo o/r --title T --notes-file notes.txt --latest installer\a.zip installer\b.zip docs\c.md') 'publish-release：不存在时只应有一条新建，带标题、说明、--latest 与全部资产'
    $plan = @(Get-PublishPlan 'exists' 'o/r' 'v9.9.9' 'T' 'notes.txt' $assets @('installer\a.zip', 'installer\b.zip', 'docs\Old-Stale.zip'))
    Pass ((($plan | ForEach-Object { $_.Name }) -join ',') -eq 'upload,edit,delete-asset') 'publish-release：已存在时依次覆盖资产、更新标题与说明、删除旧资产'
    Pass (($plan[0].Args -join ' ') -eq 'release upload v9.9.9 --repo o/r --clobber installer\a.zip installer\b.zip docs\c.md') 'publish-release：覆盖上传必须带 --clobber 与全部资产'
    Pass (($plan[1].Args -join ' ') -eq 'release edit v9.9.9 --repo o/r --title T --notes-file notes.txt --latest') 'publish-release：已存在时标题与说明要更新到本次并标为最新'
    Pass (($plan[2].Args -join ' ') -eq 'release delete-asset v9.9.9 docs\Old-Stale.zip --repo o/r --yes') 'publish-release：只删这次清单里没有的旧资产'
    $plan = @(Get-PublishPlan 'exists' 'o/r' 'v9.9.9' 'T' 'notes.txt' $assets @('installer\a.zip', 'installer\b.zip', 'docs\c.md'))
    Pass ((($plan | ForEach-Object { $_.Name }) -join ',') -eq 'upload,edit') 'publish-release：没有旧资产时不该有删除步骤'
    $plan = @(Get-PublishPlan 'error' 'o/r' 'v9.9.9' 'T' 'notes.txt' $assets @())
    Pass ($plan.Count -eq 0) 'publish-release：状态不明时计划必须为空'

    # ---- 3 端到端：真脚本 + 假 gh（记录每次调用） ----
    New-Item -ItemType Directory -Path (Join-Path $script:workDir 'installer'), (Join-Path $script:workDir 'docs') -Force | Out-Null
    foreach ($rel in $assets) {
        Set-Content -LiteralPath (Join-Path $script:workDir $rel) -Value 'asset' -Encoding ASCII
    }
    Set-Content -LiteralPath (Join-Path $script:workDir 'notes.txt') -Value 'notes' -Encoding ASCII
    Set-Content -LiteralPath (Join-Path $script:workDir 'release-assets.txt') -Value $assets -Encoding ASCII

    # 假 gh：把每次调用的参数原样记进日志；按 FAKE_GH_MODE 决定查询与上传的结果。
    # 回给脚本的资产名里反斜杠要写成 \\（合法 JSON 的转义，真 gh 也这么输出）
    $fake = @(
        '@echo off',
        'setlocal',
        '>>"%FAKE_GH_LOG%" echo %*',
        'if "%FAKE_GH_MODE%"=="absent" goto absent',
        'if "%FAKE_GH_MODE%"=="exists" goto exists',
        'if "%FAKE_GH_MODE%"=="query-error" goto queryerror',
        'if "%FAKE_GH_MODE%"=="upload-fail" goto uploadfail',
        'exit /b 0',
        ':absent',
        'if "%1"=="release" if "%2"=="view" goto notfound',
        'exit /b 0',
        ':exists',
        'if "%1"=="release" if "%2"=="view" echo {"id":"R_1","assets":[{"name":"installer\\a.zip"},{"name":"installer\\b.zip"},{"name":"docs\\Old-Stale.zip"}]}',
        'exit /b 0',
        ':queryerror',
        'if "%1"=="release" if "%2"=="view" goto autherror',
        'exit /b 0',
        ':uploadfail',
        'if "%1"=="release" if "%2"=="view" echo {"id":"R_1","assets":[]}',
        'if "%1"=="release" if "%2"=="upload" goto uploaderror',
        'exit /b 0',
        ':notfound',
        'echo gh: release not found 1>&2',
        'exit /b 1',
        ':autherror',
        'echo gh: Bad credentials (HTTP 401) 1>&2',
        'exit /b 1',
        ':uploaderror',
        'echo upload failed (HTTP 502) 1>&2',
        'exit /b 1'
    )
    Set-Content -LiteralPath $script:fakeGh -Value $fake -Encoding ASCII

    $r = Invoke-Publish 'absent'
    Pass ($r.Code -eq 0 -and ((Get-CallKinds $r.Calls) -join ',') -eq 'release view,release create') 'publish-release：不存在时查一次、只新建'
    $create = if ($r.Calls.Count -gt 1) { $r.Calls[1] } else { $null }
    Pass ((Has $create 'release create v9.9.9 --repo o/r --title ') -and (Has $create 'JianJi 9.9.9') -and (Has $create '--notes-file notes.txt --latest installer\a.zip installer\b.zip docs\c.md') -and -not (Has $create '--clobber')) 'publish-release：新建要带标题、说明、--latest 与全部资产'
    Pass ($r.Text.Contains('RELEASE_PUBLISHED action=create')) 'publish-release：新建后输出里标明是新建'

    $r = Invoke-Publish 'exists'
    Pass ($r.Code -eq 0 -and ((Get-CallKinds $r.Calls) -join ',') -eq 'release view,release upload,release edit,release delete-asset') 'publish-release：已存在时不新建，依次覆盖资产、更新标题与说明、删旧资产'
    $upload = if ($r.Calls.Count -gt 1) { $r.Calls[1] } else { $null }
    $edit = if ($r.Calls.Count -gt 2) { $r.Calls[2] } else { $null }
    Pass ((Has $upload '--clobber') -and (Has $upload 'installer\a.zip installer\b.zip docs\c.md')) 'publish-release：覆盖上传要带 --clobber 与全部资产'
    Pass ((Has $edit 'release edit v9.9.9 --repo o/r --title ') -and (Has $edit 'JianJi 9.9.9') -and (Has $edit '--notes-file notes.txt --latest')) 'publish-release：已存在时标题与说明要更新到本次并标为最新'
    Pass ($r.Calls.Count -ge 4 -and $r.Calls[3] -eq 'release delete-asset v9.9.9 docs\Old-Stale.zip --repo o/r --yes') 'publish-release：只删这次清单里没有的旧资产'
    Pass ($r.Text.Contains('RELEASE_PUBLISHED action=update')) 'publish-release：覆盖后输出里标明是覆盖'

    $r = Invoke-Publish 'query-error'
    Pass ($r.Code -ne 0 -and ((Get-CallKinds $r.Calls) -join ',') -eq 'release view') 'publish-release：查询出错时一步都不发（不猜着新建）'

    $r = Invoke-Publish 'upload-fail'
    Pass ($r.Code -ne 0 -and ((Get-CallKinds $r.Calls) -join ',') -eq 'release view,release upload') 'publish-release：资产覆盖失败就到此为止，不更新说明、不删旧资产'

    # ---- 4 发布前自查：缺东西就不发（每个用例只缺一样，免得红在别的原因上） ----
    $cMd = Join-Path $script:workDir 'docs\c.md'
    $notes = Join-Path $script:workDir 'notes.txt'
    Remove-Item -LiteralPath $cMd
    $r = Invoke-Publish 'absent'
    Pass ($r.Code -ne 0 -and $r.Calls.Count -eq 0) 'publish-release：资产文件缺失时不发（不发半个 Release）'
    Set-Content -LiteralPath $cMd -Value 'asset' -Encoding ASCII
    Remove-Item -LiteralPath $notes
    $r = Invoke-Publish 'absent'
    Pass ($r.Code -ne 0 -and $r.Calls.Count -eq 0) 'publish-release：发布说明文件缺失时不发'
    Set-Content -LiteralPath $notes -Value 'notes' -Encoding ASCII
    Set-Content -LiteralPath (Join-Path $script:workDir 'empty.txt') -Value '' -Encoding ASCII
    $r = Invoke-Publish 'absent' -Manifest 'empty.txt'
    Pass ($r.Code -ne 0 -and $r.Calls.Count -eq 0) 'publish-release：资产清单为空时不发'
    $r = Invoke-Publish 'absent' -Tag 'v9.9.8'
    Pass ($r.Code -ne 0 -and $r.Calls.Count -eq 0) 'publish-release：标签与版本号对不上时不发'
} catch {
    $global:LASTEXITCODE = 1   # 只看 $LASTEXITCODE 的进程内调用方（preflight-web.ps1）据此判失败
    throw
} finally {
    Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
    Remove-Item Env:\FAKE_GH_MODE, Env:\FAKE_GH_LOG -ErrorAction SilentlyContinue
}
# 反向用例的子进程按设计以非零退出，最后一个就是 1：进程内调用方看 $LASTEXITCODE 判成败，这里归零
$global:LASTEXITCODE = 0
Write-Host "发布步骤契约：全部通过（$script:checks 项）"
