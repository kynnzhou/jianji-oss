$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$pkg = Join-Path $root 'packaging\fnos'
$version = (Get-Content (Join-Path $root 'VERSION') -Raw -Encoding UTF8).Trim()
$failures = [Collections.Generic.List[string]]::new()

function Assert-True([bool]$ok, [string]$message) {
    if (-not $ok) { $failures.Add($message) }
}

$required = @(
    'manifest', 'ICON.PNG', 'ICON_256.PNG', 'config\privilege', 'config\resource',
    'app\docker\docker-compose.yaml', 'app\ui\config', 'app\ui\images\icon_64.png',
    'app\ui\images\icon_256.png', 'cmd\main', 'cmd\install_init', 'cmd\install_callback',
    'cmd\upgrade_init', 'cmd\upgrade_callback', 'cmd\uninstall_init',
    'cmd\uninstall_callback', 'wizard\README.md', 'wizard\install', 'wizard\config', 'wizard\uninstall'
)
foreach ($rel in $required) {
    Assert-True (Test-Path (Join-Path $pkg $rel)) "缺少 FPK 文件：$rel"
}

foreach ($rel in @('config\privilege','config\resource','app\ui\config','wizard\install','wizard\config','wizard\uninstall')) {
    try { Get-Content (Join-Path $pkg $rel) -Raw -Encoding UTF8 | ConvertFrom-Json | Out-Null }
    catch { $failures.Add("JSON 无效：$rel ($($_.Exception.Message))") }
}

$manifest = Get-Content (Join-Path $pkg 'manifest') -Raw -Encoding UTF8
$manifestLines = $manifest -split "`r?`n"
Assert-True ($manifestLines -contains "version=$version") 'manifest 与 VERSION 不一致'
Assert-True ($manifestLines -contains 'service_port=18000') 'manifest 服务端口必须是 18000'
Assert-True ($manifestLines -contains 'platform=all') 'Docker 多架构包必须声明 platform=all'
# Round31：checkport=false——应用中心装后按包内 service_port（18000）探活，自定义端口
# （8000 等）必然探测失败 → 误报「无法更新」（1.0.29 实机：容器/服务全好却被判失败）。
# 真实健康由容器 healthcheck + 服务管理器兜底。
Assert-True ($manifestLines -contains 'checkport=false') 'manifest checkport 必须为 false——应用中心按写死的 18000 探活会在自定义端口下误报「无法更新」（1.0.29 实机）'

$compose = Get-Content (Join-Path $pkg 'app\docker\docker-compose.yaml') -Raw -Encoding UTF8
Assert-True ($compose.Contains('"18000:8008"')) 'Compose 映射行缺少 sed 锚点 "18000:8008"（callback 靠它改写用户端口）'
Assert-True ($compose.Contains('${TRIM_PKGVAR}/jianji')) 'Compose 未使用 TRIM_PKGVAR 持久化数据'
Assert-True ($compose.Contains('${TRIM_PKGETC}:/etc/jianji')) 'Compose 未使用 TRIM_PKGETC 持久化配置目录'
Assert-True ($compose.Contains('user: "${TRIM_UID}:${TRIM_GID}"')) '容器未使用 fnOS 应用用户运行'
# 部署形态声明：飞牛应用跑在容器里，不声明会被后端当成「普通 Docker」，更新面板就会给出 Docker 升级命令
Assert-True ($compose.Contains('JIANJI_DEPLOY: fnos')) 'Compose 未声明部署形态 JIANJI_DEPLOY: fnos——后端会把它当成普通 Docker，更新面板给错升级方式'

$uninstall = Get-Content (Join-Path $pkg 'cmd\uninstall_callback') -Raw -Encoding UTF8
Assert-True ($uninstall.Contains('rm -rf -- "${pkgvar%/}/jianji"')) '彻底卸载未限定到简记数据子目录'
Assert-True (-not $uninstall.Contains('rm -rf -- "${TRIM_PKGVAR}"')) '卸载脚本不得删除 TRIM_PKGVAR 根目录'
$uninstallWizard = Get-Content (Join-Path $pkg 'wizard\uninstall') -Raw -Encoding UTF8
Assert-True ($uninstallWizard.Contains('"initValue": "keep"')) '卸载向导必须默认保留数据'
Assert-True ($uninstall.Contains('${wizard_data_action:-keep}')) '卸载回调缺少保留数据兜底'

# ---- 端口自定义（方案 A）：向导/设置填端口 → callback 落盘 → compose 插值 + 桌面入口同步 ----
$installWizard = Get-Content (Join-Path $pkg 'wizard\install') -Raw -Encoding UTF8
Assert-True ($installWizard.Contains('"field": "app_port"')) '安装向导缺少 app_port 输入项（端口写死不可自定义）'
Assert-True ($installWizard.Contains('"initValue": "18000"')) '安装向导端口默认值必须是 18000'
$configWizard = Get-Content (Join-Path $pkg 'wizard\config') -Raw -Encoding UTF8
Assert-True ($configWizard.Contains('"field": "app_port"')) '配置向导缺少 app_port 输入项（装后改端口无入口）'
$installCb = Get-Content (Join-Path $pkg 'cmd\install_callback') -Raw -Encoding UTF8
# ---- Round34（1.0.25 实机确诊）：fnOS 未按「wizard_<字段>」注入向导值，用户填 8000
# host-port 落盘 18000——静默默认 18000 兜底正是端口 bug 根源，禁止回归 ----
Assert-True ($installCb.Contains('${WIZARD_APP_PORT:-}')) '安装回调未做向导端口四路候选（fnOS 不按 wizard_<字段> 注入，单路取值恒空）'
Assert-True (-not $installCb.Contains(':-18000}')) '安装回调仍静默默认 18000（1.0.25 实机确诊的端口 bug 根源，必须硬失败）'
Assert-True (-not $installCb.Contains("app_port='18000'")) '安装回调仍残留静默 18000 兜底（round-2 诊断分支漏进正式包，第三轮实机复现「还是 18000」）'
Assert-True ($installCb.Contains('未收到向导端口值')) '安装回调取不到端口时未硬失败提示（静默继续会装成 18000）'
Assert-True ($installCb.Contains('wizard-default-ignored')) '安装回调未做「向导默认不覆盖持久化端口」——1.0.27 实机：重装向导默认 18000 会把自定义端口打回'
Assert-True ($installCb.Contains('wizard-missing->persisted')) '安装回调同版本重装（无向导数据）未回退持久化端口（此前硬失败逼用户每次卸载重装）'
Assert-True ($installCb.Contains('jj-env.log')) '安装回调缺环境全量诊断落盘（向导传值机制未确诊前的黑匣子）'
Assert-True ($installCb.Contains('jj-port-trace.log')) '安装回调缺端口解析落痕（多轮实机往返无法定位走了哪条路）'
Assert-True ($installCb.Contains('service_port=')) '安装回调未同步 manifest service_port（应用中心 checkport 仍探旧端口显示异常）'
Assert-True ($installCb.Contains('*[!0-9]*')) '安装回调缺端口数值兜底校验（向导 pattern 只是 UI 层）'
Assert-True ($installCb.Contains('host-port')) '安装回调未落持久端口状态（升级后自定义端口会丢）'
Assert-True ($installCb.Contains('docker/docker-compose.yaml')) '安装回调未 sed 改写 compose 映射行（fnOS 下 .env 插值不生效，必须直接改映射）'
Assert-True ($installCb.Contains('ui/config')) '安装回调未同步桌面入口端口（图标会指向旧端口）'
Assert-True (-not $installCb.Contains('HOST_PORT=')) '安装回调仍写 .env（fnOS 调 compose 不读它，实测无效代码）'
$configCb = Get-Content (Join-Path $pkg 'cmd\config_callback') -Raw -Encoding UTF8
Assert-True ($configCb.Contains('${WIZARD_APP_PORT:-}')) '配置回调未做向导端口四路候选'
Assert-True ($configCb.Contains('未收到向导端口值')) '配置回调取不到端口时未硬失败提示'
Assert-True ($configCb.Contains('jj-port-trace.log')) '配置回调缺端口解析落痕'
Assert-True ($configCb.Contains('${TRIM_TEMP_LOGFILE:-')) '配置回调 fail 未兜底 TRIM_TEMP_LOGFILE 缺席（set -u 把真实报错炸成「原因未知」）'
Assert-True ($configCb.Contains('service_port=')) '配置回调未同步 manifest service_port'
Assert-True ($configCb.Contains('--force-recreate')) '配置回调未重建容器（docker restart 不会应用新端口映射）'
Assert-True ($configCb.Contains('com.docker.compose.project')) '配置回调未回读 compose 项目名（会另起项目产生孤儿容器）'
Assert-True ($configCb.Contains('docker/docker-compose.yaml')) '配置回调未 sed 改写 compose 映射行'
$upgradeCb = Get-Content (Join-Path $pkg 'cmd\upgrade_callback') -Raw -Encoding UTF8
Assert-True ($upgradeCb.Contains('_wiz_env_port')) '升级回调未做向导端口四路候选（同版本重装/升级时向导里改的端口被无视——1.0.25 第三轮实机复现「还是 18000」）'
Assert-True ($upgradeCb.Contains('wizard-default-ignored')) '升级回调未做「向导默认不覆盖持久化端口」——1.0.27 实机：升级默认安装会把 8000 打回 18000'
Assert-True ($upgradeCb.Contains('host-port')) '升级回调未从持久状态恢复自定义端口（升级后回落 18000）'
Assert-True ($upgradeCb.Contains('jj-port-trace.log')) '升级回调缺端口解析落痕'
Assert-True ($upgradeCb.Contains('jj-env.log')) '升级回调缺环境黑匣子（向导注入机制在升级流程是否一致无从确诊）'
Assert-True ($upgradeCb.Contains('service_port=')) '升级回调未同步 manifest service_port（升级重解压会把探活端口打回 18000）'
Assert-True ($upgradeCb.Contains('pre-upgrade-')) '升级回调缺少升级前冷备（2026-10-02 事故：卸载清 var 无后悔药）'
Assert-True ($upgradeCb.Contains('kept < 3') -and $upgradeCb.Contains('tar -tzf "$old"')) '升级回调须保留新包和最近两份有效旧包'
$pack = $upgradeCb.IndexOf('tar -czf "$tmp"')
$verify = $upgradeCb.IndexOf('tar -tzf "$tmp"')
$publish = $upgradeCb.IndexOf('mv -nT -- "$tmp" "$archive"')
$rotate = $upgradeCb.IndexOf('rm -f -- "$old"')
Assert-True ($pack -ge 0 -and $pack -lt $verify -and $verify -lt $publish -and $publish -lt $rotate) '升级备份须先打包校验、发布，再轮转'
Assert-True ($upgradeCb -match '(?m)^set -eu\s*$' -and $upgradeCb -match '(?m)^backup_before_upgrade "\$var_host" "\$etc_host"\s*$') '备份函数失败必须终止升级，禁止忽略返回码'
Assert-True ($upgradeCb.Contains('tar -czf "$tmp"') -and $upgradeCb.Contains('tar -tzf "$tmp" -- "$db_entry" >/dev/null || fail ')) '写满、残包或归档缺失数据库时必须停止升级'
Assert-True ($upgradeCb.Contains('mktemp "$etc_host/.pre-upgrade-XXXXXXXX"') -and $upgradeCb.Contains('trap ''rm -f -- "$tmp"'' EXIT')) '备份临时文件不得进入轮转，失败时必须回收'
Assert-True ($upgradeCb -match 'mv -nT -- "\$tmp" "\$archive" && \[ ! -e "\$tmp" \] \|\|\s+fail ') '同名冲突或发布失败不能放行升级或轮转'

# ---- Round66（2026-12-19 用户实机：FPK 覆盖更新被冷备竞速弹窗挡住 + 每日备份静默断供两个半月）----
Assert-True ($upgradeCb.Contains('docker stop -t 20 "$_c"')) '升级冷备未防停服竞速——平台停服与回调时序不保证，journal/WAL 生灭会被 tar 判「读取期间文件变化」（1.0.40 时代 || true 静默掩盖，1.0.44 起硬失败后集中爆发）'
Assert-True ($upgradeCb.Contains('--exclude="$base/data/updates"')) '升级冷备未排除 updates/ 可再生物（66MB 级安装包徒增打包时长与失败面）'
Assert-True ($upgradeCb.Contains('upgrade-backup retry')) '升级冷备失败未做停服重试（竞态窗口一过即可成功，直接中止会白白挡升级）'
$restoreIdx = $upgradeCb.IndexOf('docker start jianji jianji-backup')
$bkFailIdx = $upgradeCb.IndexOf("fail '升级前备份失败")
Assert-True ($restoreIdx -ge 0 -and $restoreIdx -lt $bkFailIdx) '冷备彻底失败必须先恢复容器原状再中止（绝不把应用留在停机状态）'
Assert-True ($upgradeCb.Contains('${TRIM_PKGETC}/backup')) '升级回调未归位备份区属主——root 遗留的 backup/、backup.log 会令容器用户每日备份 [Errno 13] 静默断供'
Assert-True ($installCb.Contains('${TRIM_PKGETC}/backup')) '安装回调未归位备份区属主（与 upgrade_callback 同源自愈）'
Assert-True ($configCb.Contains('${TRIM_PKGETC:-$etc_host}/backup')) '配置回调未归位备份区属主（与 upgrade_callback 同源自愈）'
Assert-True ($compose.Contains("glob('data-*.db')")) '备份 sidecar 仍继承镜像 Web 探针——备份容器无 Web 服务，永远 unhealthy 且掩盖真实断供；必须换备份新鲜度检查'
Assert-True ($compose.Contains('26*3600')) '备份新鲜度阈值缺失（26h 窗口，与商店包口径一致）'

# ---- 备份调度（R7 审计 D6-006 收口）：compose 备份 sidecar + 备份落 etc 区 ----
Assert-True ($compose.Contains('jianji-backup')) 'compose 缺少备份 sidecar 服务（NAS 每日备份调度）'
Assert-True ($compose.Contains('backup_loop.py')) '备份 sidecar 未指向备份循环脚本'
Assert-True ($compose.Contains('read_only: true')) '备份 sidecar 未按只读容器加固'
$backupLoop = Get-Content (Join-Path $root 'backend\backup_loop.py') -Raw -Encoding UTF8
Assert-True ($backupLoop.Contains('"/etc/jianji/backup"')) '备份循环未落 etc 区（var 卷卸载时同灭，2026-10-02 事故教训）'
Assert-True ($backupLoop.Contains('backup_db.main')) '备份循环未调用 backup_db（在线 API 备份）'
Assert-True ($backupLoop.Contains('3, 17')) '备份循环未定每日 03:17'
Assert-True (Test-Path (Join-Path $root 'backend\backup_loop.py')) '缺少 backup_loop.py'

# TRIM_* 实测不注入（NAS 日志 /docker/... 坐实；真实布局 etc=/vol1/@appconf/<app> 经 Mounts 反查实锤）
# ——三 callback 必须以容器 Mounts 反查为主力 + 固定路径兜底
foreach ($cbFile in @('cmd\install_callback','cmd\config_callback','cmd\upgrade_callback')) {
    $cbBody = Get-Content (Join-Path $pkg $cbFile) -Raw -Encoding UTF8
    Assert-True ($cbBody.Contains('TRIM_PKGMETA')) "$cbFile 缺平台树（@appmeta）同步——1.0.25 env dump 实锤 manifest 只在 PKGMETA、APPDEST 里没有，单树 sed 全落空"
    Assert-True ($cbBody.Contains('改写未生效')) "$cbFile compose 改写未验证生效——sed 无匹配也返回 0（第五轮实机：安装成功掩盖文件未改，端口病根最后一块）"
    Assert-True ($cbBody.Contains('app_service')) "$cbFile 缺桌面入口同步（app_service 表是桌面入口真身，平台渲染于容器创建前，SSH 实库取证）"
    if ($cbFile -eq 'cmd\install_callback') {
        Assert-True ($cbBody.Contains('db-watch')) '安装回调缺桌面入口守护——全新安装时平台在回调之后才 INSERT app_service 行（1.0.25 实机 UPDATE 0 实锤），且平台收尾会用包内默认值重写（1.0.28 实机），必须后台守护纠正'
    }
    Assert-True ($cbBody.Contains('com.docker.compose.project.working_dir')) "$cbFile 缺少容器 label 反查定位（TRIM_APPDEST 不可依赖）"
    Assert-True ($cbBody.Contains('Destination "/etc/jianji"')) "$cbFile 缺少 Mounts 反查 etc 真实路径（主力定位）"
    Assert-True ($cbBody.Contains('/var/apps/jianji')) "$cbFile 缺少固定路径终极兜底"
    # 1.0.30 实机双刀（升级误弹「无法更新」真根因，应用本体其实完好）：
    # ①bash 函数先调用后定义（jj_trace 77 行调用/82 行定义）——set -e 下秒杀且零落痕；
    # ②set -u 下引用未定义的 ${_dburl}——db-sync 块必死。两刀都只炸「向导留默认 18000」
    # 的自定义端口用户，故 1.0.28 起每次升级都误弹。
    $defIdx = [regex]::Match($cbBody, '(?m)^jj_trace\(\)').Index
    Assert-True ($defIdx -gt 0) "$cbFile 缺少 jj_trace 函数定义"
    $callIdx = [regex]::Match($cbBody, '(?m)^\s*jj_trace ').Index
    Assert-True ($callIdx -gt $defIdx) "$cbFile jj_trace 先调用后定义——bash 函数未定义即调用，set -e 下必死且零落痕（1.0.30 实机 UPGRADE_CALLBACK_SCRIPT_EXCEPTION 误弹「无法更新」）"
    if ($cbBody.Contains('${_dburl}')) {
        $dbIdx = $cbBody.IndexOf('_dburl=')
        $useIdx = $cbBody.IndexOf('${_dburl}')
        Assert-True ($dbIdx -ge 0 -and $dbIdx -lt $useIdx) "$cbFile 使用 `${_dburl}` 前未定义——set -u 下 unbound variable 必死（1.0.30 实机第二刀）"
    }
    # 1.0.30 实机第三发现 + 1.0.49 实机根治：桌面入口第二数据源——fnOS 主库 trim_sac.entry
    # （平台安装时写入，与 appcenter 库独立一份）。禁止硬编码 8000 与 heredoc 转义坑，
    # 必须使用独立 SQL 文件 + regexp_replace 配合 ${app_port}。
    Assert-True ($cbBody.Contains('trim_sac')) "$cbFile 缺桌面入口第二数据源（trim_sac.entry）同步"
    Assert-True ($cbBody.Contains('update entry set url')) "$cbFile 缺 trim_sac.entry 端口纠正语句"
    Assert-True (-not $cbBody.Contains('"port":"8000"') -and -not $cbBody.Contains('\"port\":\"8000\"')) "$cbFile 仍硬编码端口 8000（自定义其他端口会失效）"
    Assert-True ($cbBody.Contains('regexp_replace(url, ''"port"[[:space:]]*:[[:space:]]*"[0-9]+"'', ''"port":"${app_port}"'')')) "$cbFile trim_sac.entry 未用 regexp_replace 配合 `${app_port}"
    Assert-True ($cbBody.Contains('/var/apps/${TRIM_APPNAME:-jianji}/manifest')) "$cbFile 缺少 /var/apps/<app>/manifest 的 service_port 同步（PKGMETA/APPDEST 下均无 manifest）"
    if ($cbFile -ne 'cmd\config_callback') {
        Assert-True ($cbBody.Contains('trim_bad=\$(sudo -u postgres -H -- psql -d trim_sac -q -t -A -f "${_trim_sql}"')) "$cbFile db-watch 未以 -q -t -A 复查 trim_sac.entry（缺 -q 会把 UPDATE 1 印进 stdout 导致 trim_bad 永非空、db-watch 必超时）"
        Assert-True ($cbBody.Contains('${TRIM_PKGVAR}/jianji/\$_dbf')) "$cbFile db-watch 内层循环变量 `$_dbf 未转义（未转义会被外层 heredoc 提前展开，漏掉 data.db 归位）"
    }
}
$privilege = Get-Content (Join-Path $pkg 'config\privilege') -Raw -Encoding UTF8
Assert-True ($privilege.Contains('"run-as": "root"')) 'privilege 未提权 root——回调用户无 docker 权限（容器钉死 18000）、无权同步 appcenter 库（图标钉死 18000），fn-wireguard/easyprinter 实例佐证 run-as root 为官方支持'
Assert-True ($privilege.Contains('"username": "jianji"')) 'privilege 丢了 username——etc/var 目录与 config.yaml 的属主靠它创建，容器内 958:952 要读配置'
Assert-True ($installCb.Contains('--force-recreate')) '安装回调缺时序重建保险（实测飞牛先起容器后跑 callback）'
Assert-True ($installCb.Contains('docker info')) '安装回调重建前未探测 docker 可用性（无权限静默失败正是第四轮「容器沿用 18000」事故形态）'
Assert-True ($installCb.Contains('-p jianji')) '安装回调未用 config/resource 声明的项目名（docker-project.name=jianji）重建'
Assert-True ($configCb.Contains('-p jianji')) '配置回调未用 config/resource 声明的项目名（docker-project.name=jianji）重建'

# 实跑 bash 语法与 TRIMSQL heredoc 展开校验：确保生成的 trim_sac SQL 无多余单引号/反斜杠（1.0.49 实机回归）
$bashExe = $null
foreach ($cand in @('C:\Program Files\Git\bin\bash.exe', 'C:\Program Files\Git\usr\bin\bash.exe', 'bash')) {
    if ($cand -eq 'bash') {
        $cmd = Get-Command bash -ErrorAction SilentlyContinue
        if ($cmd) { $bashExe = $cmd.Source }
    } elseif (Test-Path $cand) {
        $bashExe = $cand
    }
    if ($bashExe) { break }
}
if ($bashExe) {
    foreach ($cbFile in @('cmd\install_callback','cmd\config_callback','cmd\upgrade_callback')) {
        $cbPath = (Join-Path $pkg $cbFile) -replace '\\', '/'
        & $bashExe -n $cbPath
        Assert-True ($LASTEXITCODE -eq 0) "$cbFile bash 语法校验失败"
        $sqlBody = ((Get-Content $cbPath -Raw -Encoding UTF8) -split '<<TRIMSQL\r?\n', 2)[1] -split '\r?\nTRIMSQL', 2 | Select-Object -First 1
        $tmpSh = Join-Path $env:TEMP ("jj-trim-chk-" + [guid]::NewGuid().ToString('N') + '.sh')
        $tmpShPosix = ($tmpSh -replace '\\', '/') -replace '^([A-Za-z]):', '/$1'
        $evalScript = ("app_port=9123`n_trim_sql=/tmp/jj-trim-test.sql`nrm -f /tmp/jj-trim-test.sql`ncat > `"`${_trim_sql}`" <<TRIMSQL`n$sqlBody`nTRIMSQL`ncat /tmp/jj-trim-test.sql`nrm -f /tmp/jj-trim-test.sql`n") -replace "`r`n", "`n"
        [IO.File]::WriteAllText($tmpSh, $evalScript, (New-Object System.Text.UTF8Encoding($false)))
        $sqlText = (& $bashExe $tmpShPosix 2>&1) -join "`n"
        $rc = $LASTEXITCODE
        Remove-Item $tmpSh -Force -ErrorAction SilentlyContinue
        Assert-True ($rc -eq 0) "$cbFile TRIMSQL heredoc 展开失败：$sqlText"
        Assert-True ($sqlText.Contains('''"port":"9123"''') -and -not $sqlText.Contains('${app_port}') -and -not $sqlText.Contains('\"')) "$cbFile 展开后的 trim_sac SQL 引号异常：$sqlText"
    }
    # 实跑 install/upgrade 的 db-watch 闭环仿真：验证平台收尾回写双库时能纠正并收敛，且必须带 -q 防 UPDATE 1 污染 trim_bad
    foreach ($cbFile in @('cmd\install_callback','cmd\upgrade_callback')) {
        $cbRaw = Get-Content (Join-Path $pkg $cbFile) -Raw -Encoding UTF8
        $mWatch = [regex]::Match($cbRaw, '(?s)cat > /tmp/jj-dbwatch\.sh <<JJSYNC\r?\n(.*?)\r?\n[ \t]*JJSYNC\b')
        Assert-True $mWatch.Success "$cbFile 未提取出 JJSYNC db-watch 脚本"
        if ($mWatch.Success) {
            $simDir = Join-Path $env:TEMP ("jj-watch-sim-" + [guid]::NewGuid().ToString('N'))
            New-Item -ItemType Directory -Path (Join-Path $simDir 'bin') -Force | Out-Null
            New-Item -ItemType Directory -Path (Join-Path $simDir 'var\jianji\data\updates') -Force | Out-Null
            $simPosix = ($simDir -replace '\\', '/') -replace '^([A-Za-z]):', '/$1'
            $watchLog = "$simPosix/watch.log"
            $trimSql = "$simPosix/jj-trim.sql"
            $watchBody = $mWatch.Groups[1].Value.Replace('/vol1/@appconf/jianji/jj-port-trace.log', $watchLog).Replace('sleep 1', 'sleep 0.01').Replace('sleep 10', 'sleep 0.01')
            $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
            # 模拟 sudo（剥掉 -u postgres -H --）与 psql（若无 -q 参数则按真实 PG 行为输出 UPDATE 1）
            $fakeSudo = "#!/bin/bash`nshift 4`nexec `"`$@`"`n" -replace "`r`n", "`n"
            [IO.File]::WriteAllText((Join-Path $simDir 'bin\sudo'), $fakeSudo, $utf8NoBom)
            $fakePsql = @"
#!/bin/bash
state="$simPosix/tick"
[ -f "`$state" ] || echo 0 > "`$state"
n=`$(( `$(cat "`$state") + 1 ))
echo "`$n" > "`$state"
has_q=0
for a in "`$@"; do [ "`$a" = "-q" ] && has_q=1; done
case "`$*" in
  *"select url from app_service"*)
    if [ "`$n" -le 2 ]; then echo 'http://`${host}:18000/'; else echo 'http://`${host}:9123/'; fi ;;
  *"trim_sac"*)
    [ "`$has_q" -eq 1 ] || echo 'UPDATE 1'
    if [ "`$n" -le 4 ]; then echo '{"protocol":"http","port":"18000","path":"/"}'; fi ;;
esac
"@ -replace "`r`n", "`n"
            [IO.File]::WriteAllText((Join-Path $simDir 'bin\psql'), $fakePsql, $utf8NoBom)
            $simRunner = @"
#!/bin/bash
set -eu
export PATH="$simPosix/bin:/usr/bin:/bin"
app_port=9123
TRIM_PKGVAR="$simPosix/var"
TRIM_UID=958
TRIM_GID=952
_trim_sql="$trimSql"
echo placeholder > "`$_trim_sql"
cat > "$simPosix/jj-dbwatch.sh" <<JJSYNC
$watchBody
JJSYNC
chmod 700 "$simPosix/jj-dbwatch.sh"
"$simPosix/jj-dbwatch.sh"
"@ -replace "`r`n", "`n"
            [IO.File]::WriteAllText((Join-Path $simDir 'run.sh'), $simRunner, $utf8NoBom)
            $simOut = (& $bashExe "$simPosix/run.sh" 2>&1) -join "`n"
            $simRc = $LASTEXITCODE
            $logText = if (Test-Path (Join-Path $simDir 'watch.log')) { Get-Content (Join-Path $simDir 'watch.log') -Raw -Encoding UTF8 } else { '' }
            Remove-Item $simDir -Recurse -Force -ErrorAction SilentlyContinue
            Assert-True ($simRc -eq 0) "$cbFile db-watch 仿真退出非零：$simOut"
            Assert-True ($logText.Contains('db-watch=corrected') -and $logText.Contains('db-watch=stable :9123')) "$cbFile db-watch 仿真未按预期收敛：$logText"
            Assert-True (-not (Test-Path (Join-Path $simDir 'jj-trim.sql'))) "$cbFile db-watch 收敛后未清理临时 SQL 文件"
        }
    }
}

$main = Get-Content (Join-Path $root 'backend\main.py') -Raw -Encoding UTF8
foreach ($token in @('JIANJI_RUNTIME_DIR','JIANJI_DATA_DIR','JIANJI_CONFIG_PATH','JIANJI_PORT','JIANJI_HOST')) {
    Assert-True ($main.Contains($token)) "后端缺少容器环境变量：$token"
}

& (Join-Path $root 'tools\build-fnos.ps1') -SkipFnpack
foreach ($cbFile in @('install_callback','upgrade_callback','config_callback')) {
    $stagedCb = Get-Content (Join-Path $root ".build\fnos\jianji\cmd\$cbFile") -Raw -Encoding UTF8
    Assert-True (-not $stagedCb.Contains("`r")) "FPK 暂存产物 cmd\$cbFile 含 CRLF 换行，飞牛 Linux 执行会报错"
}
Assert-True (Test-Path (Join-Path $root '.build\fnos\jianji\app\docker\image\backend\main.py')) '构建目录缺少后端源码'
Assert-True (Test-Path (Join-Path $root '.build\fnos\jianji\app\docker\image\frontend\index.html')) '构建目录缺少前端源码'

# Dockerfile COPY 的源必须在暂存目录真实存在：build-fnos 按清单挑选拷贝，
# Dockerfile 新增 COPY 而清单没跟上时，本机门禁全绿、NAS 安装期 docker build 才炸
# （2026-10-01 1.0.14 出包实测踩坑：requirements-locked.txt 漏暂存）。
$imageDir = Join-Path $root '.build\fnos\jianji\app\docker\image'
$stagedDockerfile = Get-Content (Join-Path $imageDir 'Dockerfile') -Raw -Encoding UTF8
# 一行 COPY 可以带多个源（最后一个 token 是目标位置）。此前只核每行的第一个源，
# 后面的源漏暂存照样放行——开源仓的 `COPY LICENSE THIRD-PARTY-NOTICES.md …` 就是这样漏掉的（2026-12-22）。
foreach ($m in [regex]::Matches($stagedDockerfile, '(?m)^COPY\s+([^\r\n]+)')) {
    $copyTokens = @($m.Groups[1].Value.Trim() -split '\s+' | Where-Object { $_ -and -not $_.StartsWith('--') })
    $copySources = @($copyTokens | Select-Object -First ([Math]::Max(0, $copyTokens.Count - 1)))
    Assert-True ($copySources.Count -gt 0) "Dockerfile COPY 行没有可识别的源（JSON 写法等）：$($m.Value.Trim())"
    foreach ($copySrc in $copySources) {
        $copySrc = $copySrc.TrimStart('/')
        Assert-True (Test-Path (Join-Path $imageDir $copySrc)) "Dockerfile COPY 源不在 FPK 暂存里：$copySrc"
    }
}

# 版本串单源核对（2026-09-30 审计 D3）：VERSION 是唯一真源，而 compose 镜像标签与
# 服务管理器界面文本都是手抄副本，此前没有任何断言把它们绑住 → 升版本时漏改，
# 界面/镜像标签会永久显示旧版本号且全链路绿灯通过。
$composeRoot = Get-Content (Join-Path $root 'compose.yaml') -Raw -Encoding UTF8
Assert-True ($composeRoot.Contains("image: jianji:$version")) "compose.yaml 的镜像标签与 VERSION $version 不一致"
$managerUi = Get-Content (Join-Path $root 'tools\jianji-service-manager.ps1') -Raw -Encoding UTF8
Assert-True ($managerUi.Contains("Text=`"$version`"")) "服务管理器界面版本串与 VERSION $version 不一致"

# R6 审计 P2：pubspec.yaml 是版本五处同步面中最后一处无门禁的。构建期 build-android.ps1
# 会用 VERSION 现算覆盖，漂移不影响出厂包，但会让开发构建与契约本身失真。
# versionCode 公式（tools/build-android.ps1）：major*10000 + minor*100 + patch。
if ($version -match '^(\d+)\.(\d+)\.(\d+)') {
    $expectedBuild = [int]$Matches[1] * 10000 + [int]$Matches[2] * 100 + [int]$Matches[3]
    $pubspec = Get-Content (Join-Path $root 'mobile\pubspec.yaml') -Raw -Encoding UTF8
    Assert-True ($pubspec.Contains("version: $version+$expectedBuild")) "pubspec 版本串与 VERSION 不一致（应为 version: $version+$expectedBuild）"
} else {
    Assert-True $false "VERSION 不是三段数字版本，无法推算 pubspec versionCode：$version"
}

if ($failures.Count) {
    $failures | ForEach-Object { Write-Error $_ }
    exit 1
}
Write-Host 'FNOS_PACKAGE_CONTRACT_OK'
