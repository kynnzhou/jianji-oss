$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$stage = Join-Path $root '.build/fnos-store/jianji'
$version = [IO.File]::ReadAllText((Join-Path $root 'VERSION')).Trim()
& (Join-Path $root 'tools/build-fnos-store.ps1') -SkipFnpack

function Assert-Store([bool]$ok, [string]$message) {
    if (!$ok) { throw "fnOS 商店包：$message" }
}
function Read-Stage([string]$name) {
    [IO.File]::ReadAllText((Join-Path $stage $name), [Text.UTF8Encoding]::new($false, $true))
}
$expected = @('ICON.PNG','ICON_256.PNG','manifest','config/privilege','config/resource',
    'app/ui/config','app/ui/images/icon_64.png','app/ui/images/icon_256.png','app/docker/docker-compose.yaml',
    'wizard/install','wizard/config','wizard/uninstall','cmd/main','cmd/install_init','cmd/install_callback',
    'cmd/upgrade_init','cmd/upgrade_callback','cmd/config_init','cmd/config_callback','cmd/uninstall_init','cmd/uninstall_callback')
$actual = @(Get-ChildItem -LiteralPath $stage -Recurse -File -Force | ForEach-Object {
    $_.FullName.Substring($stage.Length + 1).Replace('\','/')
})
$delta = Compare-Object $expected $actual -CaseSensitive
Assert-Store (!$delta) "暂存白名单不符：$($delta.InputObject)"
foreach ($file in $actual) {
    if ($file -like '*.png') {
        $original = Join-Path $root "packaging/fnos/$file"
        Assert-Store ((Get-FileHash $original).Hash -eq (Get-FileHash (Join-Path $stage $file)).Hash) "图标不符：$file"
        continue
    }
    $body = Read-Stage $file
    Assert-Store ($body -and $body -notmatch "`r|@VERSION@") "换行或版本未处理：$file"
    if ($file -like 'cmd/*') {
        Assert-Store ($body.StartsWith("#!/bin/bash`n") -and [IO.File]::ReadAllBytes((Join-Path $stage $file))[0] -eq 35) "脚本头错误：$file"
        $commands = $body -replace '(?m)^\s*#.*$', ''
        Assert-Store ($commands -notmatch 'docker\s|docker\.sock|psql|app_service|trim_sac|/vol\d|/var/apps/|\bsed\b|\bprintenv\b|\benv\b|chown|sudo|jj-env|db-watch') "混入手动包特权操作：$file"
    }
}
$manifest = (Read-Stage 'manifest') -split "`n"
foreach ($line in @('appname=jianji',"version=$version",'display_name=简记','source=thirdparty','platform=all',
                     'os_min_version=1.2.1200','service_port=${wizard_port}','checkport=true','desktop_applaunchname=jianji.main',
                     'disable_authorization_path=true')) {
    Assert-Store ($manifest -ccontains $line) "清单缺少 $line"
}
# 简记不使用飞牛的目录授权：不声明的话应用设置页会多出一个没用的「授权目录」入口（官方文档建议这种情况设为 true）。
# 更新说明：首个商店版本 1.0.51 写的是「首次登陆」；之后每个版本都必须换成当版的更新内容，别把这句原样带上去。
$changelogLine = @($manifest | Where-Object { $_.StartsWith('changelog=') })
Assert-Store ($changelogLine.Count -eq 1 -and $changelogLine[0].Length -gt 40) '清单缺少更新说明（changelog）'
if ($version -ne '1.0.51') {
    Assert-Store ($changelogLine[0] -notmatch '首次登陆') "版本 $version 的更新说明还是首次上架的那句——改成当版 RELEASE-NOTES.md 里的内容"
}
$priv = Read-Stage 'config/privilege' | ConvertFrom-Json
Assert-Store ($priv.defaults.'run-as' -eq 'package' -and $priv.username -eq 'jianji' -and $priv.groupname -eq 'jianji' -and !$priv.'join-groups' -and !$priv.root) '必须用专属应用用户'
$resource = Read-Stage 'config/resource' | ConvertFrom-Json
$projects = $resource.'docker-project'.projects
Assert-Store ($projects.Count -eq 1 -and $projects[0].name -eq 'jianji' -and $projects[0].path -eq 'docker' -and @($resource.PSObject.Properties).Count -eq 1) '资源应仅声明简记 Docker 项目'
$desktop = Read-Stage 'app/ui/config' | ConvertFrom-Json
Assert-Store ($desktop.'.url'.'jianji.main'.port -ceq '${wizard_port}') '桌面端口与向导不一致'
foreach ($step in @('install','config')) {
    $wizard = Read-Stage "wizard/$step" | ConvertFrom-Json
    $port = @($wizard.items | Where-Object field -eq 'wizard_port')
    Assert-Store ($port.Count -eq 1 -and $port[0].rules.required -contains $true) "端口字段错误：$step"
    $pattern = ($port[0].rules | Where-Object pattern).pattern
    foreach ($sample in @('1','8000','18000','65535')) { Assert-Store ($sample -match $pattern) "拒绝有效端口 $sample" }
    foreach ($sample in @('','0','-1','65536','8000x','01')) { Assert-Store ($sample -notmatch $pattern) "误收端口 $sample" }
    if ($step -eq 'install') { Assert-Store ($port[0].initValue -eq '18000') '默认端口错误' }
    else { Assert-Store (!$port[0].initValue) '配置不能以安装默认值覆盖当前端口' }
}
$compose = Read-Stage 'app/docker/docker-compose.yaml'
$images = [regex]::Matches($compose,'(?m)^\s*image: *(\S+) *$')
Assert-Store ($images.Count -eq 2) '须有主服务和备份服务两个镜像'
foreach ($image in $images) { Assert-Store ($image.Groups[1].Value -ceq "docker.io/kynnzhou/jianji:$version") '镜像标签与 VERSION 不一致（商店镜像必须走 Docker Hub 公开仓——ghcr 包仅私有，用户拉不动）' }
Assert-Store ($compose -notmatch '(?m)^\s*(build|privileged|network_mode|env_file|devices):|docker\.sock|:latest|18000:') '禁止现场构建、提权、额外挂载或固定宿主端口'
# 飞牛审核整改（2026-12-22）：不得自建 Docker 网桥多占网段。networks 只能是下面这一段——default 指向系统
# 默认网络 trim-default 且声明 external（= 复用已存在的网络、不新建）；服务级不得另挂网络。
Assert-Store ([regex]::Matches($compose,'(?m)^\s*networks:').Count -eq 1) 'Compose 的 networks 只能出现一次（服务级不得另挂网络）'
$netAt = $compose.IndexOf("networks:`n")
Assert-Store ($netAt -ge 0 -and $compose.Substring($netAt) -ceq "networks:`n  default:`n    name: trim-default`n    external: true`n") 'Compose 必须且只能声明：default → 系统默认网络 trim-default（external，不新建网络）'
# 挂在系统共享网络上，服务名就是别的容器能解析到的网络别名：必须以 jianji 开头，不能用 backup 这类通用名。
$servicesBlock = [regex]::Match($compose,'(?s)services:\r?\n(.*?)\r?\nnetworks:\r?\n').Groups[1].Value
$serviceNames = @([regex]::Matches($servicesBlock,'(?m)^  ([A-Za-z0-9_-]+):') | ForEach-Object { $_.Groups[1].Value })
Assert-Store ($serviceNames.Count -eq 2 -and @($serviceNames | Where-Object { $_ -notlike 'jianji*' }).Count -eq 0) "服务名必须以 jianji 开头且只有两个（共享网络上的别名不能撞别的应用）：$($serviceNames -join ',')"
foreach ($token in @('"${TRIM_SERVICE_PORT}:8008"','JIANJI_DEPLOY: fnos','JIANJI_UPDATE_CHANNEL: store',
    'user: "${TRIM_UID}:${TRIM_GID}"','${TRIM_PKGVAR}:/var/lib"','${TRIM_PKGETC}:/etc/jianji"',
    'NOTES_APP_DB: /var/lib/jianji/data.db','JIANJI_CONFIG_PATH: /etc/jianji/config.yaml','read_only: true',
    'no-new-privileges:true','cap_drop: [ALL]','/api/health','service_healthy','backup_loop.py','/etc/jianji/backup')) {
    Assert-Store ($compose.Contains($token)) "Compose 缺少 $token"
}
foreach ($token in @('<<: *runtime','healthcheck:')) { Assert-Store ([regex]::Matches($compose,[regex]::Escape($token)).Count -eq 2) "双容器须设置 $token" }
$main = Read-Stage 'cmd/main'
Assert-Store ($main.Contains('TRIM_SERVICE_PORT') -and $main.Contains('/api/health') -and $main.Contains('exit 3')) '状态检查未使用平台端口'
$init = Read-Stage 'cmd/install_callback'
Assert-Store ($init.Contains('umask 077') -and $init.Contains('chmod 0700') -and $init.Contains('chmod 0600') -and $init.Contains('TRIM_UID')) '初始化权限错误'
Assert-Store ((Read-Stage 'cmd/upgrade_init').Contains('pre-upgrade-')) '缺少升级前归档'
$wizard = Read-Stage 'wizard/uninstall' | ConvertFrom-Json
$uninstall = Read-Stage 'cmd/uninstall_callback'
Assert-Store (($wizard.items | Where-Object field -eq 'wizard_data_action').initValue -eq 'keep') '卸载应默认保留数据'
Assert-Store ($uninstall.Contains('[[ ${wizard_data_action:-keep} == delete ]] || exit 0') -and $uninstall.Contains('"${var%/}/jianji"')) '未选择删除时不得清理数据'
Write-Host 'FNOS_STORE_PACKAGE_CONTRACT_OK'
