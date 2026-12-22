[CmdletBinding()]
param(
    [switch]$SkipFnpack
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$template = Join-Path $root 'packaging\fnos'
$buildRoot = Join-Path $root '.build\fnos'
$stage = Join-Path $buildRoot 'jianji'
$version = (Get-Content (Join-Path $root 'VERSION') -Raw -Encoding UTF8).Trim()

if ($version -notmatch '^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$') {
    throw "VERSION 格式无效：$version"
}

$manifestVersion = ((Get-Content (Join-Path $template 'manifest') -Encoding UTF8) |
    Where-Object { $_ -match '^version=' } | Select-Object -First 1) -replace '^version=', ''
if ($manifestVersion.Trim() -ne $version) {
    throw "FPK manifest 版本 $manifestVersion 与 VERSION $version 不一致。请先获得用户许可再统一修改版本。"
}

$resolvedRoot = [IO.Path]::GetFullPath($root).TrimEnd('\')
$resolvedBuild = [IO.Path]::GetFullPath($buildRoot)
if (-not $resolvedBuild.StartsWith($resolvedRoot + '\', [StringComparison]::OrdinalIgnoreCase)) {
    throw "拒绝清理工作区之外的目录：$resolvedBuild"
}

if (Test-Path $stage) {
    Remove-Item -LiteralPath $stage -Recurse -Force
}
New-Item -ItemType Directory -Path $stage -Force | Out-Null
Copy-Item -Path (Join-Path $template '*') -Destination $stage -Recurse -Force

$image = Join-Path $stage 'app\docker\image'
New-Item -ItemType Directory -Path (Join-Path $image 'backend') -Force | Out-Null
New-Item -ItemType Directory -Path (Join-Path $image 'frontend') -Force | Out-Null
Copy-Item (Join-Path $root 'Dockerfile') (Join-Path $image 'Dockerfile')
Copy-Item (Join-Path $root 'VERSION') (Join-Path $image 'VERSION')
Copy-Item (Join-Path $root 'backend\*.py') (Join-Path $image 'backend')
Copy-Item (Join-Path $root 'backend\requirements.txt') (Join-Path $image 'backend\requirements.txt')
Copy-Item (Join-Path $root 'backend\requirements-service.txt') (Join-Path $image 'backend\requirements-service.txt')
# hash 锁清单（Dockerfile 以 --require-hashes 安装）：漏拷会让 NAS 安装期 docker build
# 在 COPY 一步失败——本机全绿、装 NAS 才炸（2026-10-01 1.0.14 出包实测踩坑）。
# fnos.test.ps1 的「COPY 源必须在暂存里」契约闸负责防复发。
Copy-Item (Join-Path $root 'backend\requirements-locked.txt') (Join-Path $image 'backend\requirements-locked.txt')
Copy-Item (Join-Path $root 'frontend\*') (Join-Path $image 'frontend') -Recurse -Force
$imageTools = Join-Path $image 'tools'
New-Item -ItemType Directory -Path $imageTools -Force | Out-Null
foreach ($tFile in @('instance_archive.py', 'instance_layout.py', 'instance_backup.py')) {
    Copy-Item (Join-Path $root "tools\$tFile") (Join-Path $imageTools $tFile)
}

# 许可证材料：开源仓的 Dockerfile 还会 COPY LICENSE、第三方声明与 licenses/（私有仓的 Dockerfile
# 不 COPY，带上只是包里多两个小文件，不进镜像）。仓库根有才带、没有就跳过——漏了的话本机一切正常，
# 要等开源仓用户把手动包装到 NAS 上构建镜像时才报错（2026-12-22 发现）。
foreach ($licenseItem in @('LICENSE', 'THIRD-PARTY-NOTICES.md', 'licenses')) {
    $licensePath = Join-Path $root $licenseItem
    if (Test-Path -LiteralPath $licensePath) {
        Copy-Item -LiteralPath $licensePath -Destination (Join-Path $image $licenseItem) -Recurse -Force
    }
}

# Dockerfile 的 COPY 路径以仓库根为上下文；FPK 内镜像上下文需要同样的目录层级。
# Get-Content 必须显式 -Encoding UTF8：PS 5.1 默认按 ANSI/GBK 读，UTF-8 中文
# （注释、manifest 应用名、cmd 脚本 fail 消息）会被双重转码成乱码固化进 FPK。
$dockerfile = Get-Content (Join-Path $image 'Dockerfile') -Raw -Encoding UTF8
# 这里原本有一行 `$dockerfile -replace 'COPY VERSION /opt/jianji/VERSION', 'COPY VERSION /opt/jianji/VERSION'`
# ——查找串与替换串完全相同的 no-op（2026-09-30 审计）：镜像上下文层级由上面的 Copy 布局
# 保证，Dockerfile 的 COPY 路径无需改写，因此直接删除；下方只做 CRLF→LF 归一。
[IO.File]::WriteAllText((Join-Path $image 'Dockerfile'), $dockerfile.Replace("`r`n", "`n"), [Text.UTF8Encoding]::new($false))

Get-ChildItem (Join-Path $stage 'cmd') -File | ForEach-Object {
    $text = Get-Content $_.FullName -Raw -Encoding UTF8
    [IO.File]::WriteAllText($_.FullName, $text.Replace("`r`n", "`n"), [Text.UTF8Encoding]::new($false))
}

Write-Host "fnOS 打包目录已生成：$stage"
if ($SkipFnpack) {
    return
}

$fnpackCommand = Get-Command fnpack -ErrorAction SilentlyContinue
$fnpackPath = if ($fnpackCommand) { $fnpackCommand.Source } else { $null }
if (-not $fnpackPath) {
    $bundledFnpack = Join-Path $root '.build\tools\fnpack.exe'
    if (Test-Path -LiteralPath $bundledFnpack -PathType Leaf) {
        $fnpackPath = $bundledFnpack
    }
}
if (-not $fnpackPath) {
    # GitHub Actions 从私有仓 .ci\fnpack.exe 取（R7 更新系统）：fnpack 是 3.8MB 二进制，
    # 超过 secrets 64KB 上限放不进 secrets，提交进**私有**源码仓 = 仅自己可见，非公开分发。
    $ciFnpack = Join-Path $root '.ci\fnpack.exe'
    if (Test-Path -LiteralPath $ciFnpack -PathType Leaf) {
        $fnpackPath = $ciFnpack
    }
}
if (-not $fnpackPath) {
    throw "未找到 fnpack。打包目录已经生成；安装官方 fnpack 1.2.3 后重新运行本脚本。"
}

Push-Location $buildRoot
try {
    & $fnpackPath build --directory $stage
    if ($LASTEXITCODE -ne 0) { throw "fnpack 构建失败，退出码 $LASTEXITCODE" }
} finally {
    Pop-Location
}

$fpk = Get-ChildItem $buildRoot -Filter '*.fpk' | Sort-Object LastWriteTime -Descending | Select-Object -First 1
if (-not $fpk) { throw 'fnpack 返回成功，但没有找到 .fpk 产物。' }
$installerDir = Join-Path $root 'installer'
New-Item -ItemType Directory -Path $installerDir -Force | Out-Null
$releaseFpk = Join-Path $installerDir "JianJi-fnOS-$version.fpk"
Copy-Item -LiteralPath $fpk.FullName -Destination $releaseFpk -Force
$hashPath = Join-Path $installerDir 'SHA256SUMS.txt'
$existing = if (Test-Path -LiteralPath $hashPath) {
    @(Get-Content -LiteralPath $hashPath -Encoding UTF8 | Where-Object { $_ -notmatch '\.fpk$' })
} else { @() }
$hash = Get-FileHash -LiteralPath $releaseFpk -Algorithm SHA256
Set-Content -LiteralPath $hashPath -Encoding ASCII -Value @(
    $existing
    "$($hash.Hash.ToLowerInvariant())  $([IO.Path]::GetFileName($releaseFpk))"
)
Write-Host "FPK 构建完成：$releaseFpk"
