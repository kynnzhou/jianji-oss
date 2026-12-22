# 发版前 Web 侧门禁预检（铁律：三端改动发版前本机各跑一次；安卓本会话已全绿）
$ErrorActionPreference = 'Continue'
$root = 'D:\Project\notes-app'
$fail = 0

function Gate($name, $scriptblock) {
    Write-Host "==== 门禁：$name ===="
    & $scriptblock
    if ($LASTEXITCODE -ne 0) { Write-Host "[FAIL] $name (exit=$LASTEXITCODE)"; $script:fail++ }
    else { Write-Host "[PASS] $name" }
}

# 1 后端单测
Push-Location "$root\backend"
& .venv\Scripts\python.exe -m unittest tests.test_api tests.test_update_check tests.test_update_download tests.test_update_fetch tests.test_deploy_kind 2>&1 | Select-Object -Last 3
Gate 'backend-unittest' { if ($LASTEXITCODE -eq $null) { $global:LASTEXITCODE = 0 } else { $global:LASTEXITCODE = $LASTEXITCODE } }
Pop-Location

# 2 前端恢复测试
node "$root\tests\frontend\recovery.test.cjs" 2>&1 | Select-Object -Last 2
Gate 'recovery-cjs' { }

# 3 e2e smoke
Push-Location $root
node tests\e2e\smoke.test.cjs 2>&1 | Select-Object -Last 3
Gate 'e2e-smoke' { }
& "$root\tests\release\audit-regressions.test.ps1" 2>&1 | Select-Object -Last 2
Gate 'audit-regressions' { }
& "$root\tests\release\fnos.test.ps1" 2>&1 | Select-Object -Last 2
Gate 'fnos-contract' { }
& "$root\tests\release\image.test.ps1" 2>&1 | Select-Object -Last 2
Gate 'image-contract' { }
& "$root\tests\release\publish-release.test.ps1" 2>&1 | Select-Object -Last 2
Gate 'publish-release-contract' { }
node tools\check-css.mjs 2>&1 | Select-Object -Last 2
Gate 'check-css' { }
Pop-Location

# 4 JS 语法（非 vendor 全量）
$syntaxFail = 0
Get-ChildItem -LiteralPath "$root\frontend" -Filter '*.js' -File -Recurse | Where-Object { $_.FullName -notmatch '\\vendor\\' } | ForEach-Object {
    node --check $_.FullName 2>&1 | Out-Null
    if ($LASTEXITCODE -ne 0) { Write-Host "[SYNTAX-FAIL] $($_.Name)"; $syntaxFail++ }
}
if ($syntaxFail -gt 0) { Write-Host "[FAIL] js-syntax ($syntaxFail 个文件)"; $fail += $syntaxFail } else { Write-Host "[PASS] js-syntax" }

Write-Host "==== 预检完成：失败项=$fail ===="
if ($fail -gt 0) { exit 1 } else { exit 0 }
