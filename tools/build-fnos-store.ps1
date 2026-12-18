[CmdletBinding()]
param([switch]$SkipFnpack)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$template = Join-Path $root 'packaging\fnos-store'
$shared = Join-Path $root 'packaging\fnos'
$build = Join-Path $root '.build\fnos-store'
$stage = Join-Path $build 'jianji'
$version = [IO.File]::ReadAllText((Join-Path $root 'VERSION')).Trim()
if ($version -cnotmatch '^[0-9]+\.[0-9]+\.[0-9]+$') { throw 'VERSION 必须与镜像流水线的三段数字标签一致。' }

# 只清理商店暂存，不递归复制模板或手动包。
foreach ($path in @((Join-Path $root '.build'), $build, $stage)) {
    if ((Test-Path -LiteralPath $path) -and ((Get-Item -LiteralPath $path -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw "拒绝通过链接生成暂存目录：$path"
    }
}
if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
$utf8 = [Text.UTF8Encoding]::new($false, $true)
function Add-StoreFile([string]$base, [string]$source, [string]$target = $source) {
    $src = Join-Path $base $source
    $dest = Join-Path $stage $target
    [IO.Directory]::CreateDirectory((Split-Path -Parent $dest)) | Out-Null
    if ($source -like '*.png') {
        [IO.File]::Copy($src, $dest)
    } else {
        $text = [IO.File]::ReadAllText($src, $utf8).Replace("`r`n", "`n").Replace('@VERSION@', $version)
        [IO.File]::WriteAllText($dest, $text, $utf8)
    }
}
foreach ($file in @('ICON.PNG', 'ICON_256.PNG', 'app/ui/images/icon_64.png', 'app/ui/images/icon_256.png',
                    'config/resource', 'wizard/uninstall')) {
    Add-StoreFile $shared $file
}
foreach ($file in @('manifest', 'config/privilege', 'app/ui/config', 'app/docker/docker-compose.yaml',
                    'wizard/install', 'cmd/main', 'cmd/install_init', 'cmd/install_callback',
                    'cmd/upgrade_init', 'cmd/uninstall_callback')) {
    Add-StoreFile $template $file
}
# 装后修改不重复填写默认值，由 fnOS 回填当前端口。
$config = Get-Content -LiteralPath (Join-Path $stage 'wizard/install') -Raw -Encoding UTF8 | ConvertFrom-Json
$config.items[1].PSObject.Properties.Remove('initValue')
[IO.File]::WriteAllText((Join-Path $stage 'wizard/config'), (ConvertTo-Json -InputObject @($config) -Depth 10).Replace("`r`n", "`n") + "`n", $utf8)
Add-StoreFile $template 'cmd/install_init' 'cmd/config_init'
Add-StoreFile $template 'cmd/install_callback' 'cmd/upgrade_callback'
Add-StoreFile $template 'cmd/noop' 'cmd/config_callback'
Add-StoreFile $template 'cmd/noop' 'cmd/uninstall_init'
Write-Host "fnOS 商店暂存：$stage"
if ($SkipFnpack) { return }

# 仅本地无签名试包。旧版不支持 --nosign，限定为仓库已核对的无签名版本。
$fnpack = Join-Path $root '.ci\fnpack.exe'
if ((Get-FileHash -LiteralPath $fnpack -Algorithm SHA256).Hash -ne 'd7af4bd716b009c58f5bcd931615f39db121e7d4b75dc759e575c4fb2879b6ee') {
    throw '本地 fnpack 已变更。请用 -SkipFnpack 生成暂存，再用支持 --nosign 的 fnpack 手动试包。'
}
$out = Join-Path $build "JianJi-fnOS-Store-$version.fpk"
$work = New-Item -ItemType Directory -Path (Join-Path $build ([guid]::NewGuid().ToString('N')))
Push-Location -LiteralPath $work.FullName
try {
    & $fnpack build --directory $stage
    if ($LASTEXITCODE -ne 0) { throw "fnpack 构建失败：$LASTEXITCODE" }
    $files = @(Get-ChildItem -LiteralPath $work.FullName -File -Filter '*.fpk')
    if ($files.Count -ne 1 -or !$files[0].Length) { throw '未生成唯一有效的 FPK。' }
    Move-Item -LiteralPath $files[0].FullName -Destination $out -Force
} finally {
    Pop-Location
    Remove-Item -LiteralPath $work.FullName -Recurse -Force
}
Write-Host "fnOS 商店无签名试包（不可送审）：$out"
