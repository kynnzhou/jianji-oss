[CmdletBinding()]
param(
    [switch]$VerifyOnly,
    [switch]$SkipTests,
    [switch]$SkipInstaller,
    [switch]$AllowDirty
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$projectRoot = $PSScriptRoot
$backendDir = Join-Path $projectRoot 'backend'
$pythonExe = Join-Path $backendDir '.venv\Scripts\python.exe'
$buildVenv = Join-Path $backendDir '.venv-build'
$buildPython = Join-Path $buildVenv 'Scripts\python.exe'
$versionPath = Join-Path $projectRoot 'VERSION'
$version = (Get-Content -LiteralPath $versionPath -Raw -Encoding UTF8).Trim()

if ($version -notmatch '^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$') {
    throw "VERSION 格式无效：$version（应为 1.2.3 形式）"
}

# R6 审计 P2：版本五处同步面的廉价一致性预检——原自检整体位于可被 -SkipTests 跳过的
# 测试段（fnos.test.ps1），pubspec 更是从无断言。这里不参与 -SkipTests，失败即拒发。
$versionEchoes = @(
    @{ Name = 'compose.yaml 镜像标签';       File = 'compose.yaml';                    Needle = "image: jianji:$version" },
    @{ Name = 'packaging/fnos/manifest';     File = 'packaging\fnos\manifest';         Needle = "version=$version" },
    @{ Name = '服务管理器界面文本';          File = 'tools\jianji-service-manager.ps1'; Needle = "Text=`"$version`"" }
)
foreach ($echo in $versionEchoes) {
    $raw = Get-Content -LiteralPath (Join-Path $projectRoot $echo.File) -Raw -Encoding UTF8
    if (-not $raw.Contains($echo.Needle)) {
        throw "$($echo.Name) 与 VERSION $version 不一致（发版前请同步五处版本号）"
    }
}
if ($version -match '^(\d+)\.(\d+)\.(\d+)') {
    $expectedBuild = [int]$Matches[1] * 10000 + [int]$Matches[2] * 100 + [int]$Matches[3]
    $pubspecRaw = Get-Content -LiteralPath (Join-Path $projectRoot 'mobile\pubspec.yaml') -Raw -Encoding UTF8
    if (-not $pubspecRaw.Contains("version: $version+$expectedBuild")) {
        throw "mobile\pubspec.yaml 版本串与 VERSION 不一致（应为 version: $version+$expectedBuild）"
    }
}

if (-not (Test-Path -LiteralPath $pythonExe -PathType Leaf)) {
    throw '缺少 backend\.venv。请先创建虚拟环境并安装 backend\requirements.txt。'
}

Push-Location $projectRoot
try {
    if (-not $AllowDirty) {
        $dirty = git status --porcelain
        if ($LASTEXITCODE -ne 0) { throw '无法读取 Git 工作区状态。' }
        if ($dirty) { throw '工作区存在未提交改动。正式发版前请提交，或仅在验证时使用 -AllowDirty。' }
    }

    Write-Host "[1/5] 验证简记 $version"
    if (-not $SkipTests) {
        if (-not (Test-Path -LiteralPath (Join-Path $projectRoot 'node_modules\@playwright\test')) -or
            -not (Test-Path -LiteralPath (Join-Path $projectRoot 'node_modules\vue-tsc'))) {
            $previousSkipBrowser = $env:PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD
            $env:PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD = '1'
            try {
                npm ci
                if ($LASTEXITCODE -ne 0) { throw '前端测试依赖安装失败。' }
            } finally {
                if ($null -eq $previousSkipBrowser) {
                    Remove-Item Env:PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD -ErrorAction SilentlyContinue
                } else {
                    $env:PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD = $previousSkipBrowser
                }
            }
        }
        Push-Location $backendDir
        try {
            # 与 release.yml 同步发现全部后端用例，新增测试文件也自动入闸。
            & $pythonExe -X utf8 -m unittest discover -s tests -t .
            if ($LASTEXITCODE -ne 0) { throw '后端全量测试失败。' }
        } finally {
            Pop-Location
        }

        & $pythonExe -X utf8 -m unittest discover -s tests -p 'test_instance_backup*.py'
        if ($LASTEXITCODE -ne 0) { throw '实例备份恢复测试失败。' }

        node tests/frontend/wikilink-navigation.test.cjs
        if ($LASTEXITCODE -ne 0) { throw '章节双链跳转测试失败。' }

        node tests/frontend/recovery.test.cjs
        if ($LASTEXITCODE -ne 0) { throw '前端恢复测试失败。' }

        node tests/frontend/update-docker.test.cjs
        if ($LASTEXITCODE -ne 0) { throw '各部署方式更新入口测试失败。' }

        node tests/frontend/update-ready-card.test.cjs
        if ($LASTEXITCODE -ne 0) { throw '更新就绪卡测试失败。' }

        node tests/frontend/pwa-hint.test.cjs
        if ($LASTEXITCODE -ne 0) { throw 'iOS 加屏引导测试失败。' }

        node tests/frontend/ai-entry-gating.test.cjs
        if ($LASTEXITCODE -ne 0) { throw 'AI 入口联动测试失败。' }

        node tests/frontend/cm6-editor.test.cjs
        if ($LASTEXITCODE -ne 0) { throw 'CM6 编辑器测试失败。' }

        # Round50：「个人 AI 服务限制」管理员卡（真实浏览器）：成员看不到、只提交改动、
        # 个人服务等管理员配置保存成功后再提交、与设计稿逐字一致
        node tests/frontend/ai-admin-limits.test.cjs
        if ($LASTEXITCODE -ne 0) { throw '个人 AI 服务限制卡测试失败（成员可见性/保存时序/设计稿一致性）。' }

        # Round51：管理员卡「默认模型」回填来源（真实浏览器：回填 → 保存提交的是全员共用的默认模型，
        # 不是管理员自己的个人模型名）+ 标签建议带已有标签的调用点接线
        node tests/frontend/ai-default-model.test.cjs
        if ($LASTEXITCODE -ne 0) { throw 'AI 设置默认模型回填测试失败（回填来源/保存提交/已有标签接线）。' }

        # Round51：历史版本来源与差异 /「不参与 AI」/ 个人 AI 指令——差异算法与接线收口（纯 Node）
        # + 三个真实浏览器测试（入口状态、撤销、部分失败、回填与提交、超限拦截）
        node tests/frontend/history-diff.test.cjs
        if ($LASTEXITCODE -ne 0) { throw 'Round51 差异算法与接线守卫失败。' }

        node tests/frontend/note-history.test.cjs
        if ($LASTEXITCODE -ne 0) { throw '历史版本弹窗测试失败（来源行/差异方向/折叠/回滚/迟到回包）。' }

        node tests/frontend/note-ai-exclusion.test.cjs
        if ($LASTEXITCODE -ne 0) { throw '「不参与 AI」前端测试失败（四个入口/一处写入/撤销/部分失败）。' }

        node tests/frontend/ai-instructions.test.cjs
        if ($LASTEXITCODE -ne 0) { throw '个人 AI 指令输入框测试失败（回填/提交/超限拦截）。' }

        # 2026-11-29 走查发现的三个布局问题（真实浏览器 + 真实 CSS，量几何不靠眼看）：AI 面板开着时
        # 编辑器头部与工具栏的按钮不被盖住、手机宽度往返后桌面布局原样、AI 面板状态行固定一行
        node tests/frontend/panel-layout.test.cjs
        if ($LASTEXITCODE -ne 0) { throw '面板布局守卫失败（AI 面板让位/手机宽度往返/状态行单行）。' }

        # Round52：搜索多个词（空格分开 = 每个词都要出现）——拆词只有一处、本地即时过滤与列表 / 正文高亮
        # 都按词、与服务端同口径（纯 Node + 真实浏览器）
        node tests/frontend/search-terms.test.cjs
        if ($LASTEXITCODE -ne 0) { throw '多词搜索守卫失败（拆词单一数据源/本地过滤/高亮按词）。' }

        # Round53：远程 MCP 接入——设置「MCP 工具」区按「令牌状态 × 客户端页签」生成配置、与设计稿逐字一致、
        # 工具数与后端清单一致、登出后明文不留在 DOM（纯 Node + 真实浏览器）
        node tests/frontend/mcp-remote.test.cjs
        if ($LASTEXITCODE -ne 0) { throw '远程 MCP 设置区守卫失败（配置生成/设计稿一致/接线/登出清扫）。' }

        # Round54：令牌权限（可读写 / 只读）与技能包在界面上的呈现——与设计稿逐字一致、权限显示只有一处定义、
        # 技能包复制 / 下载取服务端那两个地址；外加一条通用守卫：全站下载只有 downloadBlob 一处（纯 Node + 真实浏览器）
        node tests/frontend/mcp-safety.test.cjs
        if ($LASTEXITCODE -ne 0) { throw '令牌权限与技能包界面守卫失败（设计稿一致/权限显示/技能包/下载收口）。' }

        # 点击绑定守卫（纯 Node）：bindBusyClick 直接绑的处理函数不得带参数——它会把点击事件对象当第一个实参，
        # 「新建令牌」曾因此不弹命名框（2026-10 起，2026-12 修）；与具体功能无关，单独一个文件
        node tests/frontend/click-binding.test.cjs
        if ($LASTEXITCODE -ne 0) { throw '点击绑定守卫失败（带参数的处理函数必须包一层箭头函数）。' }

        # 2026-11 安全专项修复的前端回归（真实浏览器 DOM）：Markdown 渲染器属性注入、
        # 右键复制分享链接、更新入口仅管理员、剪藏书签不含令牌——安全守卫必须进发版门禁
        node tests/frontend/security-hardening.test.cjs
        if ($LASTEXITCODE -ne 0) { throw '前端安全回归测试失败（渲染器注入/分享链接/更新入口/剪藏）。' }

        # 2026-12-24：注册入口不得按协议隐藏（新装的服务器用 https 打开时建不出第一个管理员）
        node tests/frontend/register-entry.test.cjs
        if ($LASTEXITCODE -ne 0) { throw '注册入口守卫失败（http 与 https 下都必须显示「创建新用户」）。' }

        # Round68：注册方式（仅邀请 / 需管理员审核 / 自由注册）——登录卡片（真实 http / https 源）与管理控制台「注册」栏
        node tests/frontend/auth-registration.test.cjs
        if ($LASTEXITCODE -ne 0) { throw '登录卡片注册方式守卫失败（三档说明 / 验证码 / 申请已提交 / 审核状态 / 退路）。' }

        # 2026-12-25：湖山·晨雾——三态主题色同步、长书架整列滚动、窄窗速记不换行与正文图片原比例
        node tests/frontend/mist-ui.test.cjs
        if ($LASTEXITCODE -ne 0) { throw '湖山·晨雾守卫失败（三态主题色 / 长书架滚动 / 窄窗速记 / 正文图片）。' }

        npm run check:ui
        if ($LASTEXITCODE -ne 0) { throw '控制台组件类型检查失败或构建产物与源码不一致。' }
        npm run test:ui
        if ($LASTEXITCODE -ne 0) { throw '控制台 Vue 组件回归失败。' }

        node tests/frontend/admin-registration.test.cjs
        if ($LASTEXITCODE -ne 0) { throw '控制台「注册」栏守卫失败（三选一 / 通过拒绝 / 导航数字 / 窄屏图标 / 非管理员）。' }

        # 2026-12-25：界面改版「湖山」——登录 / 设置 / 弹窗 / 控制台 / 分享页 / 手机入口页，浅色与深色、窄屏都不横向溢出，
        # 弹窗两级取消后焦点回到原处；离线资源清单含湖山样式与插画
        node tests/frontend/lake-ui.test.cjs
        if ($LASTEXITCODE -ne 0) { throw '湖山界面守卫失败（横向溢出 / 两档主题 / 弹窗取消 / 离线资源）。' }

        node tests/e2e/smoke.test.cjs
        if ($LASTEXITCODE -ne 0) { throw '浏览器端核心流程测试失败。' }

        & (Join-Path $projectRoot 'tests\release\firewall.test.ps1')
        if ($LASTEXITCODE -ne 0) { throw '安装器防火墙测试失败。' }
        & (Join-Path $projectRoot 'tests\release\audit-regressions.test.ps1')
        if ($LASTEXITCODE -ne 0) { throw '审计回归契约测试失败。' }
        & (Join-Path $projectRoot 'tests\release\fnos.test.ps1')
        if ($LASTEXITCODE -ne 0) { throw '飞牛安装包契约测试失败。' }
        & (Join-Path $projectRoot 'tests\release\image.test.ps1')
        if ($LASTEXITCODE -ne 0) { throw 'Linux 镜像契约测试失败。' }
        & (Join-Path $projectRoot 'tests\release\publish-release.test.ps1')
        if ($LASTEXITCODE -ne 0) { throw '发版流水线发布步骤契约测试失败。' }

        $windowsPowerShell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
        & $windowsPowerShell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $projectRoot 'tools\jianji-watchdog.ps1') `
            -ProgramPath (Join-Path $backendDir 'dist\jianji\jianji.exe') `
            -ConfigPath (Join-Path $backendDir 'config.yaml') `
            -StatusPath (Join-Path $env:TEMP 'jianji-watchdog-selftest.json') `
            -LogPath (Join-Path $env:TEMP 'jianji-watchdog-selftest.log') -SelfTest
        if ($LASTEXITCODE -ne 0) { throw '看门狗脚本自检失败。' }
        & $windowsPowerShell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $projectRoot 'tools\jianji-service-manager.ps1') -SelfTest
        if ($LASTEXITCODE -ne 0) { throw '服务管理器脚本自检失败。' }
        & $windowsPowerShell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $projectRoot 'tools\jianji-service-manager.ps1') -UiSmokeTest
        if ($LASTEXITCODE -ne 0) { throw '服务管理器界面装载测试失败。' }
        & $windowsPowerShell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $projectRoot 'tools\jianji-scheduled-tasks.ps1') `
            -Mode Install -ProgramPath (Join-Path $backendDir 'dist\jianji\jianji.exe') -SelfTest
        if ($LASTEXITCODE -ne 0) { throw '计划任务定义自检失败。' }

        node tools/check-css.mjs
        if ($LASTEXITCODE -ne 0) { throw 'CSS 自查失败。' }

        $scripts = Get-ChildItem -LiteralPath (Join-Path $projectRoot 'frontend') -Filter '*.js' -File -Recurse |
            Where-Object { $_.FullName -notmatch '\\vendor\\' }
        foreach ($script in $scripts) {
            node --check $script.FullName
            if ($LASTEXITCODE -ne 0) { throw "JavaScript 语法检查失败：$($script.FullName)" }
        }

        # 安卓单测门禁（R7 审计 D4-003：mobile 已写的测试此前不在任何门禁里，
        # `flutter test` 在发版链 0 命中——写了永远没人跑）。发版机有 Flutter 就必跑；
        # 没装 Flutter 且本版带安卓产物时直接拒绝（不能跑测试就不许出安卓包）。
        $androidDist = Join-Path $projectRoot 'mobile\dist'
        $androidApk = Join-Path $androidDist "Jianji-Android-$version.apk"
        $flutterExe = Get-Command flutter -ErrorAction SilentlyContinue
        if ($flutterExe) {
            Push-Location (Join-Path $projectRoot 'mobile')
            try {
                & flutter test
                if ($LASTEXITCODE -ne 0) { throw '安卓单测（flutter test）失败。' }
            } finally {
                Pop-Location
            }
            Write-Host '  [安卓] flutter test 通过'
        } elseif (Test-Path -LiteralPath $androidApk -PathType Leaf) {
            throw '本版带安卓产物但发版机无 flutter 命令，无法跑安卓单测门禁（R7 审计 D4-003）。'
        } else {
            Write-Host '  [安卓] 本版未带安卓产物且无 flutter，跳过安卓单测'
        }
        if (Test-Path -LiteralPath $androidApk -PathType Leaf) {
            $androidAab = Join-Path $androidDist "Jianji-Android-$version.aab"
            if (-not (Test-Path -LiteralPath $androidAab -PathType Leaf)) { throw "缺少 $androidAab。" }
            # 签名校验必须用 apksigner（读 v2/v3 签名）——keytool -jarfile 只认 v1，
            # 对现代 APK 会误报「不是已签名的 jar 文件」（2026-09-30 实测）。
            $sdkDir = $null
            $localProps = Join-Path $projectRoot 'mobile\android\local.properties'
            # Get-Content 必须显式 -Encoding UTF8：PS 5.1 默认按 ANSI/GBK 解码，
            # local.properties / SHA256SUMS.txt 里的非 ASCII 路径会被读成乱码后误判。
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
            # apksigner.bat 依赖 JAVA_HOME/java：发版机未配时从 Flutter doctor 惯例 JDK 位推导
            if (-not $env:JAVA_HOME) {
                $jdk = Get-ChildItem 'D:\dev\jdk*', 'C:\Program Files\Java\jdk*', 'C:\Program Files\Android\Android Studio\jbr' -Directory -ErrorAction SilentlyContinue |
                    Where-Object { Test-Path (Join-Path $_.FullName 'bin\java.exe') } |
                    Sort-Object Name -Descending | Select-Object -First 1
                if ($jdk) { $env:JAVA_HOME = $jdk.FullName; Write-Host "  [安卓] JAVA_HOME 推导为 $($jdk.FullName)" }
            }
            $certs = & $apksigner verify --print-certs $androidApk 2>&1 | Out-String
            if ($LASTEXITCODE -ne 0 -or $certs -notmatch "CN\s*=\s*Jianji") {
                throw 'APK 签名验证失败：证书不含 CN=Jianji（疑似 debug 签名的假正式包）。'
            }
            # AAB 不跑 apksigner verify：bundle 不是 APK，签名位于构建期由 bundle 生成的
            # 各内部 APK 上，apksigner 直接对 .aab 执行 verify 会报「不是可识别的 APK/zip 条目」
            # （2026-09-30 实测口径）。AAB 的完整性由下面的 SHA-256 逐字段比对锚定。
            $sumsPath = Join-Path $androidDist 'SHA256SUMS.txt'
            if (-not (Test-Path -LiteralPath $sumsPath)) { throw '缺少 mobile\dist\SHA256SUMS.txt（运行 tools/build-android.ps1 生成）。' }
            # 校验清单要「查名也查值」：此前只断言产物文件名出现在 SHA256SUMS.txt 里，
            # 清单属于上一版产物、或产物被换包，都照样绿灯（2026-09-30 审计：查名不查值）。
            # 这里把每行拆成「哈希 + 文件名」两字段（兼容 sha256sum 的 text/binary 前缀 * / =），
            # 再对实际产物 Get-FileHash 逐字段比对，缺行或哈希不符一律 throw。
            $sumsByFile = @{}
            foreach ($line in @(Get-Content -LiteralPath $sumsPath -Encoding UTF8)) {
                $fields = @($line.Trim() -split '\s+')
                if ($fields.Count -lt 2) { continue }
                $entryName = ($fields[-1] -replace '^[*=]', '')
                $entryHash = $fields[-2]
                if ($entryName -and $entryHash -match '^[0-9A-Fa-f]{64}$') {
                    $sumsByFile[$entryName.ToLowerInvariant()] = $entryHash.ToLowerInvariant()
                }
            }
            foreach ($artifact in @($androidApk, $androidAab)) {
                $leaf = Split-Path $artifact -Leaf
                $key = $leaf.ToLowerInvariant()
                if (-not $sumsByFile.ContainsKey($key)) { throw "SHA256SUMS.txt 缺少 $leaf 的校验行。" }
                $actualHash = (Get-FileHash -LiteralPath $artifact -Algorithm SHA256).Hash.ToLowerInvariant()
                if ($actualHash -ne $sumsByFile[$key]) {
                    throw "SHA256SUMS.txt 与 $leaf 的实际 SHA-256 不一致（清单 $($sumsByFile[$key]) / 实际 $actualHash）：产物与校验清单不是同一次构建，拒绝发版。"
                }
            }
            Write-Host '  [安卓] APK 签名 CN=Jianji + APK/AAB SHA-256 与清单逐字段一致'
        } else {
            Write-Host '  [安卓] 本版未包含安卓产物（mobile\dist 无 APK），跳过安卓门禁'
        }
    }

    if ($VerifyOnly) {
        Write-Host '[完成] 验证通过；未生成安装包。'
        return
    }

    Write-Host '[2/5] 安装固定版本的构建依赖'
    if (-not (Test-Path -LiteralPath $buildPython -PathType Leaf)) {
        uv venv $buildVenv --python $pythonExe
        if ($LASTEXITCODE -ne 0) { throw '独立构建虚拟环境创建失败。' }
    }
    uv pip install --python $buildPython -r (Join-Path $backendDir 'requirements.txt') -r (Join-Path $backendDir 'requirements-build.txt')
    if ($LASTEXITCODE -ne 0) { throw '构建依赖安装失败。' }

    node tools/build-windows-icons.mjs
    if ($LASTEXITCODE -ne 0) { throw 'Windows 图标生成失败。' }

    $parts = (($version -split '[-+]')[0]).Split('.')
    $fileVersion = "$($parts[0]), $($parts[1]), $($parts[2]), 0"
    $buildDir = Join-Path $backendDir 'build'
    New-Item -ItemType Directory -Path $buildDir -Force | Out-Null
    $versionInfo = Join-Path $buildDir 'jianji-version-info.txt'
    # 版本信息生成已抽为 tools\gen-version-info.ps1（R7 更新系统：与 GitHub Actions workflow 共用单一数据源）
    & (Join-Path $projectRoot 'tools\gen-version-info.ps1') -Version $version -OutFile $versionInfo
    if ($LASTEXITCODE -ne 0) { throw '版本信息文件生成失败。' }

    Write-Host '[3/5] 构建目录式 EXE'
    $env:JIANJI_VERSION_FILE = $versionInfo
    try {
        Push-Location $backendDir
        try {
            & $buildPython -m PyInstaller --clean --noconfirm jianji.spec
            if ($LASTEXITCODE -ne 0) { throw 'PyInstaller 构建失败。' }
        } finally {
            Pop-Location
        }
    } finally {
        Remove-Item Env:JIANJI_VERSION_FILE -ErrorAction SilentlyContinue
    }

    $packagedExe = Join-Path $backendDir 'dist\jianji\jianji.exe'
    if (-not (Test-Path -LiteralPath $packagedExe -PathType Leaf)) {
        throw '未找到打包后的 jianji.exe。'
    }

    $setup = Join-Path $projectRoot "installer\JianJi-Setup-$version.exe"
    if (-not $SkipInstaller) {
        Write-Host '[4/5] 构建 Windows 安装包'
        $isccCandidates = @(
            (Join-Path $env:LOCALAPPDATA 'Programs\Inno Setup 6\ISCC.exe'),
            (Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6\ISCC.exe'),
            (Join-Path $env:ProgramFiles 'Inno Setup 6\ISCC.exe')
        )
        $iscc = $isccCandidates | Where-Object { $_ -and (Test-Path -LiteralPath $_ -PathType Leaf) } |
            Select-Object -First 1
        if (-not $iscc) { throw '未找到 Inno Setup 6（ISCC.exe）。请安装后重新执行。' }
        & $iscc "/DMyAppVersion=$version" (Join-Path $projectRoot 'jianji-installer.iss')
        if ($LASTEXITCODE -ne 0) { throw '安装包构建失败。' }
        # ISCC 退出码 0 但产物不在位 = 静默没打出包（iss 的 OutputDir/OutputBaseFilename
        # 被改动、或同名旧文件被占用/杀软拦截时 ISCC 仍可正常收尾）。此前 [5/5] 只是
        # 「Test-Path 为假就不写校验行」，然后照打 [完成]——安装包整族消失都无人知晓，
        # 与安卓门禁的硬断言不对齐（2026-09-30 审计）。
        if (-not (Test-Path -LiteralPath $setup -PathType Leaf)) {
            throw "安装包未生成：$setup（ISCC 退出码 0 但产物缺失，请检查 jianji-installer.iss 的 OutputDir/OutputBaseFilename 或文件占用）。"
        }
    }

    Write-Host '[5/5] 生成校验值'
    $artifacts = @($packagedExe)
    if (-not $SkipInstaller) { $artifacts += $setup }
    $hashLines = foreach ($artifact in $artifacts) {
        $hash = Get-FileHash -LiteralPath $artifact -Algorithm SHA256
        "$($hash.Hash.ToLowerInvariant())  $([IO.Path]::GetFileName($artifact))"
    }
    $hashPath = Join-Path $projectRoot 'installer\SHA256SUMS.txt'
    New-Item -ItemType Directory -Path (Split-Path $hashPath) -Force | Out-Null
    # 合并写：本脚本只拥有 jianji.exe / JianJi-Setup-*，按族替换（含清掉上一版号的陈旧行），
    # 保留 tools\build-fnos.ps1 维护的 JianJi-fnOS-*.fpk 行——整文件覆写会在每次 release 后
    # 静默抹掉 FPK 校验值（2026-09-29 审计 P0）。
    $ownPatterns = @('^jianji\.exe$', '^JianJi-Setup-.*\.exe$')
    $kept = New-Object System.Collections.Generic.List[string]
    if (Test-Path -LiteralPath $hashPath -PathType Leaf) {
        foreach ($line in @(Get-Content -LiteralPath $hashPath -Encoding UTF8)) {
            $fields = @($line -split '\s+')
            $entryName = if ($fields.Count -ge 2) { $fields[-1] } else { '' }
            if (-not $entryName) { if ($line.Trim()) { $kept.Add($line) }; continue }
            $owned = $false
            foreach ($pattern in $ownPatterns) { if ($entryName -match $pattern) { $owned = $true; break } }
            if (-not $owned) { $kept.Add($line) }
        }
    }
    [IO.File]::WriteAllLines($hashPath, @(@($kept) + @($hashLines)), [Text.UTF8Encoding]::new($false))
    Write-Host "[完成] 简记 $version 构建完成；校验文件：$hashPath（本次重写 $(@($hashLines).Count) 行，保留 $($kept.Count) 行）"
} finally {
    Pop-Location
}
