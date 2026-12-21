$ErrorActionPreference = 'Stop'
# 公开 Docker 部署契约：锁定部署文件和镜像定义中影响用户运行与更新的约定。
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
function Need([bool]$condition, [string]$message) { if (-not $condition) { throw $message } }
function Count-Of([string]$text, [string]$needle) { ([regex]::Matches($text, [regex]::Escape($needle))).Count }
$script:checks = 0
function Pass([bool]$condition, [string]$message) { $script:checks++; Need $condition $message }

$deploy = Get-Content (Join-Path $root 'deploy\docker-compose.yml') -Raw -Encoding UTF8
Pass ((Count-Of $deploy 'user: "10001:10001"') -eq 2) '主服务和备份容器都必须以非 root 用户运行（更新器挂 docker.sock 以 root 运行）'
Pass ((Count-Of $deploy 'read_only: true') -eq 3) '三个容器（含更新器）都必须使用只读根文件系统'
Pass ((Count-Of $deploy '- ALL') -eq 3) '三个容器（含更新器）都必须移除全部额外 Linux capabilities'
Pass ((Count-Of $deploy 'no-new-privileges:true') -eq 3) '三个容器（含更新器）都必须禁止进程提权'
Pass ((Count-Of $deploy 'image: ${JIANJI_IMAGE:-docker.io/kynnzhou/jianji:latest') -eq 3) '三个容器必须使用同一个 Docker Hub 公开默认镜像'
Pass (-not $deploy.Contains('ghcr.io/kynnzhou/jianji:latest')) '部署文件默认镜像不得指向私有 ghcr.io'
Pass ($deploy.Contains('container_name: jianji-updater') -and $deploy.Contains('updater_sidecar.py')) '部署文件必须包含一键更新器容器'
Pass ($deploy.Contains('/var/run/docker.sock:/var/run/docker.sock:ro')) '更新器必须以只读方式挂载 docker.sock'
Pass ($deploy.Contains('JIANJI_UPDATER_URL: http://updater:8082')) '主容器必须声明一键更新器内网地址'
Pass ($deploy.Contains('JIANJI_DEPLOY: docker')) '部署文件必须声明 Docker 部署形态'
Pass ($deploy.Contains('/opt/jianji/backend/backup_loop.py')) '部署文件必须包含每日备份容器'
Pass ($deploy.Contains('mem_limit: 768m')) '主服务必须设置内存上限'
Pass ((Count-Of $deploy 'disable: true') -eq 1) '备份容器必须关闭只适用于 Web 服务的健康检查'
Pass ($deploy.Contains('http://127.0.0.1:8082/ping')) '更新器必须配置指向 8082/ping 的健康检查'
Pass ($deploy.Contains('- DAC_OVERRIDE')) '更新器必须仅加回 DAC_OVERRIDE 以读写共享密钥与状态文件'

$dockerfile = Get-Content (Join-Path $root 'Dockerfile') -Raw -Encoding UTF8
Pass ($dockerfile -match '(?m)^ARG BASE_IMAGE=.*@sha256:[0-9a-f]{64}\r?$') '基础镜像必须按摘要固定'
Pass ($dockerfile.Contains('FROM ${BASE_IMAGE}')) 'Dockerfile 必须使用 BASE_IMAGE 参数'
Pass ($dockerfile.Contains('ARG PIP_INDEX=')) '依赖索引必须可由构建者配置'
Pass ($dockerfile.Contains('--require-hashes --requirement')) 'Python 依赖必须通过哈希锁安装'
Pass ($dockerfile.Contains('USER 10001:10001')) '容器必须切换到非 root 用户'
Pass ($dockerfile.Contains('COPY tools/instance_archive.py tools/instance_layout.py tools/instance_backup.py /opt/jianji/tools/')) 'Docker 镜像必须带整实例备份工具（管理员的实例备份页面依赖它）'
# .dockerignore 整体排除 tools 时，Dockerfile 要复制进镜像的工具文件会被挡在构建上下文外，
# 本机看不出来、到云端从仓库根构建才失败（私有仓 v1.0.50 run 50705458891）。每个 COPY 的 tools 源都必须有 ! 例外。
$dockerignore = Get-Content (Join-Path $root '.dockerignore') -Raw -Encoding UTF8
Pass (-not ($dockerignore -match '(?m)^tools\s*$')) '.dockerignore 不得整体排除 tools 目录（要排除请用 tools/* 并为要复制的文件加 ! 例外）'
foreach ($m in [regex]::Matches($dockerfile, '(?m)^COPY\s+(.+?)\s+\S+\s*$')) {
    foreach ($src in ($m.Groups[1].Value -split '\s+')) {
        if ($src -match '^tools/.+') {
            Pass ($dockerignore -match "(?m)^!$([regex]::Escape($src))\s*$") ".dockerignore 缺少 $src 的 ! 例外：构建时文件不在上下文里，镜像构建会失败"
        }
    }
}

$updateCheck = Get-Content (Join-Path $root 'backend\update_check.py') -Raw -Encoding UTF8
Pass ($updateCheck.Contains('"serverPlatform": deploy_kind.current()')) '更新检查必须从 deploy_kind 读取部署形态'
Pass (-not $updateCheck.Contains('sys.platform')) '部署形态判断只能由 deploy_kind 统一处理'

$spec = Get-Content (Join-Path $root 'backend\jianji.spec') -Raw -Encoding UTF8
Pass ($spec.Contains('("../LICENSE", ".")')) 'Windows 应用必须带项目许可证'
Pass ($spec.Contains('("../THIRD-PARTY-NOTICES.md", ".")')) 'Windows 应用必须带第三方声明'
Pass ($spec.Contains('("../licenses", "licenses")')) 'Windows 应用必须带第三方许可材料'

$gradle = Get-Content (Join-Path $root 'mobile\android\app\build.gradle.kts') -Raw -Encoding UTF8
Pass ($gradle.Contains('val syncLegalNotices by tasks.registering(Sync::class)')) 'Android 必须生成许可证资产'
Pass ($gradle.Contains('dependsOn(syncLegalNotices)')) 'Android 许可证资产必须接入构建任务'
Pass ($gradle.Contains('sourceSets.getByName("main").assets.srcDir(layout.buildDirectory.dir("generated/legalAssets").get().asFile)')) 'Android 必须打包许可证资产'

$dockerfile = Get-Content (Join-Path $root 'Dockerfile') -Raw -Encoding UTF8
Pass ($dockerfile.Contains('COPY LICENSE THIRD-PARTY-NOTICES.md /opt/jianji/')) 'Docker 镜像必须带根许可证和第三方声明'
Pass ($dockerfile.Contains('COPY licenses/ /opt/jianji/licenses/')) 'Docker 镜像必须带第三方许可材料'
Pass (Test-Path (Join-Path $root 'tools\test-license-materials.py')) '许可证材料哈希守卫必须随源码提供'

Write-Host "Docker 部署契约：全部通过（$script:checks 项）"
