# 单一数据源：PyInstaller 版本信息文件生成——release.ps1 与 GitHub Actions
# release workflow 共用本脚本（R7 更新系统一期），避免两份 here-string 漂移。
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Version,
    [Parameter(Mandatory = $true)][string]$OutFile
)
$ErrorActionPreference = 'Stop'

$parts = (($Version -split '[-+]')[0]).Split('.')
$fileVersion = "$($parts[0]), $($parts[1]), $($parts[2]), 0"
$dir = Split-Path -Parent $OutFile
if ($dir -and -not (Test-Path -LiteralPath $dir -PathType Container)) {
    New-Item -ItemType Directory -Path $dir -Force | Out-Null
}

$body = @"
VSVersionInfo(
  ffi=FixedFileInfo(filevers=($fileVersion), prodvers=($fileVersion), mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[StringFileInfo([StringTable('080404b0', [
    StringStruct('CompanyName', 'ZhouKe'), StringStruct('FileDescription', '简记'),
    StringStruct('FileVersion', '$version'), StringStruct('InternalName', 'jianji'),
    StringStruct('OriginalFilename', 'jianji.exe'), StringStruct('ProductName', '简记'),
    StringStruct('ProductVersion', '$version')
  ])]), VarFileInfo([VarStruct('Translation', [2052, 1200])])]
)
"@
Set-Content -LiteralPath $OutFile -Value $body -Encoding UTF8
Write-Host "已生成版本信息：$OutFile（$Version）"
