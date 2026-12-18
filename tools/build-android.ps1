# 简记安卓端 release 构建：读根 VERSION 对齐版本，产出签名 universal APK + AAB。
# 用法：powershell -File tools/build-android.ps1
# 不递增 VERSION（版本对齐只读取）。
# 产物交付到 mobile/dist/Jianji-Android-<版本>.{apk,aab}（docs/release.md 口径），
# 并在 mobile/dist/SHA256SUMS.txt 写两个产物的 SHA-256。
# 签名门禁：缺 key.properties 构建前即中止（gradle 侧 release 同样 fail fast，审计 #4），
# 产物证书还必须 CN=Jianji（脚本尾部 apksigner 断言）——双闸防「假正式包」流出（审计 M3）。
$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
$versionPath = Join-Path $root "VERSION"
$version = (Get-Content $versionPath -Raw -Encoding UTF8).Trim()
# 版本格式与 release.ps1 / tools/build-fnos.ps1 三处必须同一条正则（2026-09-30 审计：
# 此前本脚本只认三位数字，另两处放行 [-+] 后缀 → 带后缀的候选版号安卓线单独红，
# 而 Windows/fnOS 线绿灯出包，行为漂移比统一报错更危险）。规则源见 docs/release.md。
if ($version -notmatch '^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$') {
    throw "VERSION 格式无效：$version（应为 1.2.3，候选版可带 -/+ 后缀；口径见 docs/release.md「VERSION 是产品版本号的唯一来源」）"
}

# versionCode 只取三段核心数字：带后缀时直接 Split('.') 会得到 4 段且第 3 段含非数字，
# [int] 转换当场报错（与 release.ps1 的 ($version -split '[-+]')[0] 同法）。
$core = (($version -split '[-+]')[0])
$parts = $core.Split(".")
$buildNumber = ([int]$parts[0] * 10000) + ([int]$parts[1] * 100) + ([int]$parts[2])
Write-Host "简记安卓构建：versionName=$version  versionCode=$buildNumber"

Push-Location (Join-Path $root "mobile")
try {
    # 签名前置闸（2026-10-11 OWASP 审计 #4 配套）：构建前先验 key.properties 在位，
    # 缺失即中止——gradle 侧 release 无 keystore 已 fail fast（build.gradle.kts），
    # 这里提前到 8 分钟构建开始前拦截，省一次注定失败的等待。
    if (-not (Test-Path -LiteralPath (Join-Path $PWD "android\key.properties") -PathType Leaf)) {
        throw "缺少 mobile/android/key.properties（正式签名配置），拒绝构建 release 产物（假正式包防护，见 build.gradle.kts）。"
    }
    # --obfuscate + --split-debug-info：Dart 符号混淆（Flutter 官方发布推荐），
    # 符号表留在 build/symbols 供还原堆栈，不入库。
    $obfuscate = @("--obfuscate", "--split-debug-info=build\symbols")
    flutter build apk --release --build-name=$version --build-number=$buildNumber @obfuscate
    flutter build appbundle --release --build-name=$version --build-number=$buildNumber @obfuscate

    # 交付位：复制改名到 mobile/dist/（此前该步骤靠手工，易拿错文件——审计新问题 #1）
    $dist = Join-Path $PWD "dist"
    New-Item -ItemType Directory -Path $dist -Force | Out-Null
    $apkSrc = Join-Path $PWD "build\app\outputs\flutter-apk\app-release.apk"
    $aabSrc = Join-Path $PWD "build\app\outputs\bundle\release\app-release.aab"
    $apk = Join-Path $dist "Jianji-Android-$version.apk"
    $aab = Join-Path $dist "Jianji-Android-$version.aab"
    Copy-Item $apkSrc $apk -Force
    Copy-Item $aabSrc $aab -Force

    # 签名门禁：APK 证书必须 CN=Jianji。必须用 apksigner（读 v2/v3 签名）——
    # keytool -jarfile 只认 v1，对现代 APK 误报「不是已签名的 jar 文件」（2026-09-30 实测）。
    $sdkDir = $null
    $localProps = Join-Path $PWD "android\local.properties"
    # Get-Content 必须显式 -Encoding UTF8：PS 5.1 默认按 ANSI/GBK 解码，
    # local.properties 里的非 ASCII 路径会被读成乱码后误判 SDK 位置。
    if (Test-Path -LiteralPath $localProps -PathType Leaf) {
        foreach ($line in Get-Content -LiteralPath $localProps -Encoding UTF8) {
            if ($line -match '^sdk\.dir=(.+)$') { $sdkDir = ($Matches[1].Trim() -replace '\\/', '/') }
        }
    }
    if (-not $sdkDir) { throw '未找到 Android SDK（mobile/android/local.properties 无 sdk.dir），无法验证 APK 签名。' }
    $buildTools = Join-Path $sdkDir 'build-tools'
    if (-not (Test-Path -LiteralPath $buildTools -PathType Container)) { throw "未找到 build-tools：$buildTools" }
    $btVer = Get-ChildItem -LiteralPath $buildTools -Directory | Sort-Object Name -Descending | Select-Object -First 1
    $apksigner = Join-Path $btVer.FullName 'apksigner.bat'
    if (-not (Test-Path -LiteralPath $apksigner -PathType Leaf)) { throw "未找到 apksigner：$($btVer.FullName)" }
    # apksigner.bat 依赖 JAVA_HOME/java：未配时从 Flutter doctor 惯例 JDK 位推导
    if (-not $env:JAVA_HOME) {
        $jdk = Get-ChildItem 'D:\dev\jdk*', 'C:\Program Files\Java\jdk*', 'C:\Program Files\Android\Android Studio\jbr' -Directory -ErrorAction SilentlyContinue |
            Where-Object { Test-Path (Join-Path $_.FullName 'bin\java.exe') } |
            Sort-Object Name -Descending | Select-Object -First 1
        if ($jdk) { $env:JAVA_HOME = $jdk.FullName; Write-Host "JAVA_HOME 推导为 $($jdk.FullName)" }
    }
    $certs = & $apksigner verify --print-certs $apk 2>&1 | Out-String
    if ($LASTEXITCODE -ne 0 -or $certs -notmatch "CN\s*=\s*Jianji") {
        throw "APK 签名验证失败：证书不含 CN=Jianji（大概率回落了 debug 签名，拒绝交付）。`n$certs"
    }
    Write-Host "签名验证通过：CN=Jianji"

    # 校验清单：两个产物各一行（此前 AAB 从无校验记录——审计新问题 #2）
    $hashLines = foreach ($f in @($apk, $aab)) {
        "{0}  {1}" -f (Get-FileHash -LiteralPath $f -Algorithm SHA256).Hash.ToLowerInvariant(), (Split-Path $f -Leaf)
    }
    Set-Content -LiteralPath (Join-Path $dist "SHA256SUMS.txt") -Value $hashLines -Encoding ASCII

    Write-Host "交付物（$dist）："
    foreach ($f in @($apk, $aab)) {
        $mb = [math]::Round((Get-Item $f).Length / 1MB, 1)
        Write-Host ("  {0}  ({1} MB)" -f (Split-Path $f -Leaf), $mb)
    }
    Write-Host "校验文件：$(Join-Path $dist 'SHA256SUMS.txt')"
} finally {
    Pop-Location
}
