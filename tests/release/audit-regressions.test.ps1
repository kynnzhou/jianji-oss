$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
function Need([bool]$condition, [string]$message) { if (-not $condition) { throw $message } }
$fw = [IO.File]::ReadAllBytes((Join-Path $root 'tools\jianji-firewall.ps1'))
Need ($fw.Length -ge 3 -and $fw[0] -eq 0xEF -and $fw[1] -eq 0xBB -and $fw[2] -eq 0xBF) 'firewall.ps1 缺少 UTF-8 BOM'
$dockerignore = Get-Content (Join-Path $root '.dockerignore') -Raw -Encoding UTF8
Need ($dockerignore.Contains('**/__pycache__')) '.dockerignore 缺少递归排除'
$backend = Get-Content (Join-Path $root 'backend\main.py') -Raw -Encoding UTF8
Need (-not $backend.Contains('@app.post("/api/import/zip")')) '旧导入端点仍存在'
Need ($backend.IndexOf('_ai_slot()', $backend.IndexOf('async def ai_transcribe')) -lt $backend.IndexOf('_ai_count_usage', $backend.IndexOf('async def ai_transcribe'))) '转写未先占并发槽再扣额度'
Need ($backend.Contains('IMPORT_GATE') -and $backend.Contains('IMPORT_EXECUTOR')) '导入并发闸缺失'
Need ($backend.Contains('LP_EXECUTOR') -and $backend.Contains('run_in_executor(LP_EXECUTOR')) '链接预览未使用专用线程池'
Need ($backend.Contains('ATTACH_QUOTA_BYTES')) '附件总量配额缺失'
$html = Get-Content (Join-Path $root 'frontend\index.html') -Raw -Encoding UTF8
Need ($html.Contains('aria-live="polite"') -and $html.Contains('id="btnChatStop"')) '可访问反馈或停止生成入口缺失'
# 2026-12-25 R75：聊天逻辑自 chat.js 拆为 chat.js（共享状态）/ chat-session.js（会话代际）/ chat-stream.js（流式收尾），
# 分别钉住会话代际递增与流式收尾，避免仅靠共享声明过关
$chatSession = Get-Content (Join-Path $root 'frontend\chat-session.js') -Raw -Encoding UTF8
$chatStream = Get-Content (Join-Path $root 'frontend\chat-stream.js') -Raw -Encoding UTF8
Need ($chatStream.Contains('finally {') -and $chatSession.Contains('++chatRequestEpoch')) '聊天收尾或会话守卫缺失'
$api = Get-Content (Join-Path $root 'frontend\api.js') -Raw -Encoding UTF8
Need ($api.Contains('handleSessionExpired')) '401 登录态收敛缺失'
$tasks = Get-Content (Join-Path $root 'tools\jianji-scheduled-tasks.ps1') -Raw -Encoding UTF8
Need (-not $tasks.Contains("-UserId 'SYSTEM'")) '后台任务仍使用 SYSTEM'
Need ($tasks.Contains("-UserId 'S-1-5-19'") -and $tasks.Contains('-RunLevel Limited')) '后台任务未降权到 LocalService'
$dockerfile = Get-Content (Join-Path $root 'Dockerfile') -Raw -Encoding UTF8
Need ($dockerfile.Contains('USER 10001:10001')) '容器未切换非 root 用户'

# ---- 2026-09-30 全量审计 P0 回归闸（被搜索的字面量保持 ASCII：任一被测源文件哪天改用
# 默认 ANSI/GBK 读取，中文needle 会因双重转码假红/假绿。注：本文件的 Get-Content 现已全部
# 显式带 -Encoding UTF8，旧注释「多处未带 -Encoding」是 2026-09-29 的快照，已失真——2026-09-30 核对）----
$duStart = $backend.IndexOf('def delete_user')
$duEnd = $backend.IndexOf('@app.', $duStart + 10)
Need ($duStart -ge 0 -and $duEnd -gt $duStart) '无法定位 delete_user 函数体'
$du = $backend.Substring($duStart, $duEnd - $duStart)
Need ($du.Contains('purge_attach_paths')) 'P0 回归：delete_user 未先收集附件清单再统一删除'
Need ($du.IndexOf('conn.commit()') -lt $du.IndexOf('p.unlink()')) 'P0 回归：delete_user 必须在 commit 之后才物理删除附件文件，否则回滚会留下文件已丢的不可恢复状态'
$wd = Get-Content (Join-Path $root 'tools\jianji-watchdog.ps1') -Raw -Encoding UTF8
Need ($wd.Contains('Get-LiveJianjiProcess') -and $wd.Contains('BootGraceSeconds')) 'P0 回归：看门狗缺少存活实例守卫，会并发拉起多实例同时跑 init_db 迁移'
Need ($wd.IndexOf('$live = @(Get-LiveJianjiProcess)') -lt $wd.IndexOf('Start-Process -FilePath $ProgramPath')) 'P0 回归：看门狗存活实例检查未前置到拉起之前'
$rel = Get-Content (Join-Path $root 'release.ps1') -Raw -Encoding UTF8
Need ($rel.Contains('$ownPatterns')) 'P0 回归：SHA256SUMS 合并写缺失'
Need (-not $rel.Contains('Set-Content -LiteralPath $hashPath')) 'P0 回归：SHA256SUMS 仍是整文件覆写，会静默抹掉 build-fnos 维护的 FPK 校验行'

# ---- 2026-09-29 目录清理暴露的两处：备份轮转盲区 + 测试数据目录未隔离 ----
$bak = Get-Content (Join-Path $root 'backend\backup_db.py') -Raw -Encoding UTF8
Need ($bak.Contains('KEEP_PRE_MIGRATION')) '回归：pre-migration-* 启动快照未纳入轮转（实测两天堆 443 份/83MB）'
Need ($bak.Contains('"pre-migration-*.db", KEEP_PRE_MIGRATION')) '回归：轮转第二族 glob 缺失或保留数写错'
$slice = $bak.IndexOf('files[:max(0, len(files) - keep)]')
Need ($slice -gt 0) '回归：轮转切片方向错误（sorted()[keep:] 会删掉最新备份而不是最旧）'
$tst = Get-Content (Join-Path $root 'backend\tests\test_api.py') -Encoding UTF8 -Raw
$envAt = $tst.IndexOf('os.environ["JIANJI_DATA_DIR"]')
$impAt = $tst.IndexOf('import main  # noqa')
Need ($envAt -ge 0 -and $impAt -gt $envAt) '回归：测试未在 import main 之前隔离 JIANJI_DATA_DIR（会往真实 data/backup 与 attachments 写文件）'
# e2e 壳同样必须隔离数据目录（NOTES_APP_DB 只管库，不管冷备/附件/日志落点）
$e2e = Get-Content (Join-Path $root 'tests\e2e\smoke.test.cjs') -Raw -Encoding UTF8
Need ($e2e.Contains('JIANJI_DATA_DIR: dataDir')) '回归：e2e 壳未隔离 JIANJI_DATA_DIR，跑一次会污染真实 backend/data/'

# ---- 前端↔后端契约：管理员升权/降级必须打到 /role，不能把 {role} 发给裸 PUT /api/users/{id} ----
# 2026-12-25 湖山界面：用户详情抽屉（含会话管理）自 admin.js 拆到 admin-details.js。控制台 = admin.html 挂载的三个脚本
# （三者都必须挂在该页上，由 backend/tests/test_api.py::test_32 钉着），锚点按合并后的全文匹配——
# 代码拆到哪个文件里都不该躲开回归守卫
$adm = (@('admin.js', 'admin-details.js', 'admin-registration.js') | ForEach-Object {
    Get-Content (Join-Path $root ('frontend\' + $_)) -Raw -Encoding UTF8
}) -join "`n"
Need ($adm.Contains("/role', { method: 'PUT', body: { role:")) '回归：admin.js 升权/降级未调用 /role 端点（改角色会静默失效）'
Need (-not $adm.Contains("u.id), { method: 'PUT', body: { role:")) '回归：admin.js 仍在把 role 发给不处理它的裸 PUT /api/users/{id}'
$um = Get-Content (Join-Path $root 'backend\main.py') -Raw -Encoding UTF8
Need ($um.Contains('if req.role is not None:')) '回归：后端不再拒绝裸 PUT /api/users/{id} 的 role 载荷，假成功会复活'
# 草稿必须按标签页分把（曾因共享键被别的标签成功保存整块抹掉，丢用户未发送内容）
$st = Get-Content (Join-Path $root 'frontend\store.js') -Raw -Encoding UTF8
Need ($st.Contains("const TAB_TOKEN_KEY = 'jianji.tabToken'")) '回归：store.js 草稿键不再按标签页隔离，跨标签互相抹除会复现'
Need ($um.Contains('if req.role is not None:')) '回归：update_user 缺少 role 误调用拒绝分支（未知字段会被静默丢弃并回 200）'

# ---- 2026-09-30 第二轮审计 A 批：静默失效收口（红线⑩）----
# B1：保存后的增量向量曾长期 SELECT 只取 content 却读 note["title"]，
# sqlite3.Row 取缺失键必抛 IndexError 并被 except pass 全量吞掉。
$embAt = $backend.IndexOf('def _embed_note_async')
$embEnd = $backend.IndexOf('def ', $embAt + 10)
Need ($embAt -ge 0 -and $embEnd -gt $embAt) '无法定位 _embed_note_async'
$emb = $backend.Substring($embAt, $embEnd - $embAt)
Need ($emb.Contains('SELECT title, content FROM notes')) 'B1 回归：增量向量取列仍漏 title，整条路径会静默抛错'
Need ($emb.Contains('_boot_log(')) 'B1 回归：增量向量失败无痕（增强可以失败，不可以静默消失）'
# B12：小时级清理失败必须留痕（曾与备份/周报不同，唯独它没有 log）
Need ($backend.Contains('[PURGE]')) 'B12 回归：定时清理失败重新变成静默'
# B8a：附件先写盘后落库，落库失败要回收字节，否则留下不计配额/不被清理/不导出的隐形文件
$paAt = $backend.IndexOf('def _persist_attachment')
$paEnd = $backend.IndexOf('@app.', $paAt + 10)
$pa = $backend.Substring($paAt, $paEnd - $paAt)
Need ($pa.Contains('dest.unlink(missing_ok=True)')) 'B8 回归：附件落库失败后不再回收刚写的文件'
$paCommit = $pa.IndexOf('conn.commit()')
Need ($paCommit -gt 0 -and $pa.IndexOf('written = False', $paCommit) -gt $paCommit) 'B8 回归：written 标志未在 commit 之后复位，成功上传的文件会被误删'
# B8b：未引用附件清理必须 commit 之后才物理删除（与 delete_user 同族）
$apAt = $backend.IndexOf('def attachments_purge_unreferenced')
$apEnd = $backend.IndexOf('@app.', $apAt + 10)
$ap = $backend.Substring($apAt, $apEnd - $apAt)
Need ($ap.IndexOf('conn.commit()') -lt $ap.IndexOf('p.unlink(')) 'B8 回归：未引用附件仍是先删文件后提交，commit 失败会回滚出「库引用已丢文件」'
# B9：跨用户被守卫拦空的写入不能计入 applied
Need ($backend.Contains('if c_nb.rowcount:')) 'B9 回归：笔记本 upsert 未看 rowcount，空跑仍报「已应用」'
# F2：初始化失败要与「真的未登录」区分开，并把原因显示在登录页同一可见性域
# 2026-12-25 R75：启动恢复与账户信息自 users.js 拆出 account-profile.js / account-integrations.js，按合并全文匹配
$usr = Get-Content (Join-Path $root 'frontend\users.js') -Raw -Encoding UTF8
$usrAll = (@('users.js', 'account-profile.js', 'account-integrations.js') | ForEach-Object {
    Get-Content (Join-Path $root ('frontend\' + $_)) -Raw -Encoding UTF8
}) -join "`n"
Need ($usrAll.Contains("if (e && e.status === 401) showAuthError('');")) 'F2 回归：启动失败重新被当成登录失效且不给原因'
# F3：服务端搜索降级必须按「进入降级态」提示一次（Round28 W1 拆分后搜索逻辑在 events-list.js）
$ev = Get-Content (Join-Path $root 'frontend\events-list.js') -Raw -Encoding UTF8
Need ($ev.Contains('searchDegradeWarned')) 'F3 回归：服务端搜索挂了又变成静默降级，结果不全却看着像没有'
Need ($st.Contains('let searchDegradeWarned')) 'F3 回归：降级提示标志未在 store.js 单一数据源声明'
# F4：批量下线会话要如实报失败数，且不再有吞掉的空 catch（R74 接入 Vue 桥接后变量改 targets，保留 failed 计数与空跑判据）
Need ($adm.Contains('failed++;')) 'F4 回归：批量下线会话又把失败吞成成功'
Need (-not $adm.Contains("method: 'DELETE' }).catch(() => {})") -and -not $adm.Contains("method:'DELETE'}).catch(() => {})")) 'F4 回归：会话删除仍存在空 catch 假成功'
Need ($adm.Contains('if (!targets.length)')) 'F4 回归：零会话也报「已下线」的空跑判据缺失'

# ---- 2026-09-30 B 批首项 B2：同步的陈旧判定必须下推到 SQL ----
# sync_notes 整段不是 BEGIN IMMEDIATE，WAL 下并发双方的读快照都早于对方提交；
# 只在 Python 里比 updated_at 会双双通过检查，后提交者静默覆盖先提交者且两边都回 applied。
Need ($backend.Contains('AND notes.updated_at <= excluded.updated_at')) 'B2 回归：陈旧判定未下推到 SQL，双端同改一篇笔记会静默覆盖'
$noteUpsertAt = $backend.IndexOf('res = conn.execute(NOTE_UPSERT_SQL, vals)')
Need ($noteUpsertAt -gt 0 -and $backend.Substring($noteUpsertAt, 300).Contains('applied["stale"] += 1')) 'B2 回归：被 SQL 守卫拦下的写入仍被计入已应用/仍会改链发事件'

# ---- B5：语音转录端点里的同步写库必须下线程池（async 端点内直接写库会在写争用时
# 把整个事件循环卡到 busy_timeout 10s，全站一起僵）----
Need ($backend.Contains('def _ai_count_usage_for_user')) 'B5 回归：缺少自管短连接的扣额同步函数，无法下线程池执行'
$transcribeAt = $backend.IndexOf('async def _transcribe_core(')
$transcribeEnd = $backend.IndexOf('@app.', $transcribeAt + 10)
Need ($transcribeAt -ge 0 -and $transcribeEnd -gt $transcribeAt) '无法定位转录函数'
$transcribe = $backend.Substring($transcribeAt, $transcribeEnd - $transcribeAt)
Need ($transcribe.Contains('await run_in_threadpool(_ai_count_usage_for_user')) 'B5 回归：转录端点又把同步写库放回事件循环'
Need (([regex]::Matches($transcribe, 'await run_in_threadpool\(receipt\.refund\)')).Count -eq 2 -and $transcribe -notmatch 'receipt\.refund\(') 'B5 回归：转录异常和空结果都必须在线程池中按扣额凭据退额'

# ---- B13：客户端断开走 GeneratorExit（BaseException），except Exception 接不到 ----
$sseAt = $backend.IndexOf('def _ai_sse_events')
$sseEnd = $backend.IndexOf('@app.', $sseAt + 10)
Need ($sseAt -ge 0 -and $sseEnd -gt $sseAt) '无法定位 _ai_sse_events'
$sse = $backend.Substring($sseAt, $sseEnd - $sseAt)
Need ($sse.Contains('finally:')) 'B13 回归：流式生成器只剩 except Exception，断开既不退款也不留半截回答'
Need ($sse.Contains('if not finished:')) 'B13 回归：断开路径不再退额度/落库已生成的部分'

# ---- B3·甲：导入的附件复制必须在写锁之外，配额由事务内硬判保证刚性 ----
$impAt = $backend.IndexOf('def _apply_import_bundle')
$impEnd = $backend.IndexOf('@app.', $impAt + 10)
Need ($impAt -ge 0 -and $impEnd -gt $impAt) '无法定位 _apply_import_bundle'
$imp = $backend.Substring($impAt, $impEnd - $impAt)
$copyAt = $imp.IndexOf('dest.write_bytes(raw)')
$zipAt = $imp.IndexOf('zipfile.ZipFile')
$beginAt = $imp.IndexOf('conn.execute("BEGIN IMMEDIATE")')
Need ($copyAt -ge 0 -and $zipAt -ge 0 -and $beginAt -ge 0) '无法定位导入的复制循环或写事务起点'
Need ($copyAt -lt $beginAt -and $zipAt -lt $beginAt) 'B3 回归：附件复制又回到写锁内，大导入期间别人的保存会排到 busy_timeout 后 500'
$quotaQueries = ([regex]::Matches($imp, 'SELECT COALESCE\(SUM\(size\),0\) FROM attachments')).Count
Need ($quotaQueries -ge 2) 'B3 回归：缺少事务内的配额硬判（锁外复制后，软判到拿锁之间会被并发导入插队）'
Need ($imp.LastIndexOf('SELECT COALESCE(SUM(size),0) FROM attachments') -gt $beginAt) 'B3 回归：硬判没放在写事务内，配额形同虚设'

# ---- D 批：登出清扫本用户残影（F7）+ PAT 绑定凭据指纹（B6）----
$draft = Get-Content (Join-Path $root 'frontend\draft-recovery.js') -Raw -Encoding UTF8
Need ($draft.Contains('function purgeUserDataForLogout')) 'F7 回归：登出不再清本机用户残影（聊天历史/草稿明文会长留在同一浏览器）'
Need ($usr.Contains('purgeUserDataForLogout(leaving')) 'F7 回归：_clearAuthenticatedMemory 里没有调用清扫'
Need ($draft.Contains('if (fam === RECOVERY_KEY && keepDrafts)')) 'F7 回归：未发送草稿会被登出一起抹掉（用户唯一一份内容不可销毁）'
Need ($backend.Contains('def _pat_cred_stamp')) 'B6 回归：缺少 PAT 凭据指纹函数'
Need ($backend.Contains('t.pass_stamp AS token_pass_stamp')) 'B6 回归：PAT 校验不再比对凭据指纹，改密后旧令牌依旧可用（吊销盲区复现）'
Need ($backend.Contains('SET pass_stamp = ? WHERE user_id = ? AND pass_stamp IS NULL')) 'B6 回归：存量令牌未回填指纹，升级到本版本会误杀用户已有的 PAT'
Need ($backend.Contains('ALTER TABLE personal_tokens ADD COLUMN pass_stamp TEXT')) 'B6 回归：personal_tokens 缺少 pass_stamp 迁移'

# ---- 2026-09-30 第二轮审计 C 批：文档与代码一致（D2）----
# 上一节已有「脚本里不得出现 -UserId 'SYSTEM'」的反向断言，但它只盯代码；
# docs/release.md 当时仍写着「三个 SYSTEM 计划任务」，绿灯期间文档一直错。
$relDocs = Get-Content (Join-Path $root 'docs\release.md') -Raw -Encoding UTF8
Need (-not $relDocs.Contains('SYSTEM 计划任务')) 'D2 回归：docs/release.md 又把计划任务写成 SYSTEM（代码是 S-1-5-19 LocalService/Limited）'
Need ($relDocs.Contains('S-1-5-19')) 'D2 回归：docs/release.md 未记录计划任务的真实服务账户'

# ---- 2026-09-30 发布链审计：安卓门禁「查名不查值」+ Setup 静默洞 ----
# 这两条不做纯文本断言：把 release.ps1 里新加的断言段原文切出来当脚本块执行，
# 用临时假产物喂它（纯内存，不跑任何构建）。反证口径：
#   * 修复前这两段不存在 → 切片找不到锚点，本用例当场红；
#   * 即使存在但只查文件名（旧写法），「清单哈希属于上一版产物」也会被绿灯放行 → 红。
$fixture = Join-Path $env:TEMP ('jianji-release-gate-' + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $fixture -Force | Out-Null
try {
    $apk = Join-Path $fixture 'Jianji-Android-9.9.9.apk'
    $aab = Join-Path $fixture 'Jianji-Android-9.9.9.aab'
    Set-Content -LiteralPath $apk -Encoding ASCII -Value 'apk-payload-final-build'
    Set-Content -LiteralPath $aab -Encoding ASCII -Value 'aab-payload-final-build'
    $sumsPath = Join-Path $fixture 'SHA256SUMS.txt'

    $sumsGuardAt = $rel.IndexOf('$sumsByFile = @{}')
    Need ($sumsGuardAt -gt 0) 'P0 回归：release.ps1 缺少 SHA256SUMS 逐字段比对段（$sumsByFile 锚点找不到 = 仍是查名不查值）'
    $sumsEndAt = $rel.IndexOf('Write-Host ', $sumsGuardAt)
    Need ($sumsEndAt -gt $sumsGuardAt) '回归：SHA256SUMS 比对段尾部锚点（Write-Host）定位失败'
    $sumsRunner = [ScriptBlock]::Create('param($sumsPath, $androidApk, $androidAab)' + "`n" +
        $rel.Substring($sumsGuardAt, $sumsEndAt - $sumsGuardAt))

    # 正向：清单与实际产物一致 → 不应抛
    $goodLines = foreach ($f in @($apk, $aab)) {
        '{0}  {1}' -f (Get-FileHash -LiteralPath $f -Algorithm SHA256).Hash.ToLowerInvariant(), (Split-Path $f -Leaf)
    }
    [IO.File]::WriteAllLines($sumsPath, @($goodLines), [Text.UTF8Encoding]::new($false))
    $threw = $false
    try { & $sumsRunner $sumsPath $apk $aab } catch { $threw = $true }
    Need (-not $threw) '回归：SHA256SUMS 与产物完全一致时安卓门禁仍抛错（比对写歪了）'

    # 反向（核心）：文件名一字不差、哈希属于上一版产物 → 必须抛
    $staleCopy = Join-Path $fixture 'stale-previous.apk'
    Set-Content -LiteralPath $staleCopy -Encoding ASCII -Value 'apk-payload-PREVIOUS-build'
    $staleHash = (Get-FileHash -LiteralPath $staleCopy -Algorithm SHA256).Hash.ToLowerInvariant()
    $aabHash = (Get-FileHash -LiteralPath $aab -Algorithm SHA256).Hash.ToLowerInvariant()
    [IO.File]::WriteAllLines($sumsPath, @(
        "$staleHash  Jianji-Android-9.9.9.apk",
        "$aabHash  Jianji-Android-9.9.9.aab"), [Text.UTF8Encoding]::new($false))
    $threw = $false
    $why = ''
    try { & $sumsRunner $sumsPath $apk $aab } catch { $threw = $true; $why = $_.Exception.Message }
    Need ($threw -and ($why -match 'SHA-256')) "P0 回归：安卓门禁仍是「查名不查值」，清单哈希属于旧产物却放行（$why）"

    # 反向：APK 行正确但缺 AAB 行 → 必须抛
    $apkHash = (Get-FileHash -LiteralPath $apk -Algorithm SHA256).Hash.ToLowerInvariant()
    [IO.File]::WriteAllLines($sumsPath, @("$apkHash  Jianji-Android-9.9.9.apk"), [Text.UTF8Encoding]::new($false))
    $threw = $false
    try { & $sumsRunner $sumsPath $apk $aab } catch { $threw = $true }
    Need $threw '回归：AAB 缺校验行不再被拦（校验清单可以不完整）'

    # 正向：sha256sum -b 风格（大写哈希 + * 前缀）也要认（release/ 目录现存的就是这格式）
    $bLines = foreach ($f in @($apk, $aab)) {
        '{0} *{1}' -f (Get-FileHash -LiteralPath $f -Algorithm SHA256).Hash, (Split-Path $f -Leaf)
    }
    [IO.File]::WriteAllLines($sumsPath, @($bLines), [Text.UTF8Encoding]::new($false))
    $threw = $false
    try { & $sumsRunner $sumsPath $apk $aab } catch { $threw = $true }
    Need (-not $threw) '回归：大写哈希 / * 二进制前缀的清单被误判为不一致'

    # 静态口径：旧的「查名」实现不得复活；AAB 不得送进 apksigner（bundle 不是 APK）
    Need (-not $rel.Contains('[regex]::Escape($artifact)')) '回归：SHA256SUMS 仍用文件名正则匹配的「查名」实现'
    Need (-not $rel.Contains('--print-certs $androidAab')) '回归：AAB 被送去 apksigner verify（必失败），应只做 SHA-256 逐字段比对'
    Need ($rel.Contains('@($androidApk, $androidAab)')) '回归：逐字段比对未覆盖 APK + AAB 两个产物'

    # ---- Setup 静默洞：ISCC 退出码 0 但安装包不在位 ----
    $closeToken = '        }'
    $setupGuardAt = $rel.IndexOf('if (-not (Test-Path -LiteralPath $setup -PathType Leaf))')
    Need ($setupGuardAt -gt 0) 'P0 回归：release.ps1 缺少 ISCC 成功后的安装包在位断言（产物没了只打 [完成]）'
    $setupEndAt = $rel.IndexOf($closeToken, $rel.IndexOf('throw ', $setupGuardAt)) + $closeToken.Length
    $setupRunner = [ScriptBlock]::Create('param($setup)' + "`n" +
        $rel.Substring($setupGuardAt, $setupEndAt - $setupGuardAt))

    $threw = $false
    try { & $setupRunner (Join-Path $fixture 'installer\JianJi-Setup-9.9.9.exe') } catch { $threw = $true }
    Need $threw 'P0 回归：安装包没生成时 release.ps1 仍然静默通过'

    $presentSetup = Join-Path $fixture 'JianJi-Setup-9.9.9.exe'
    Set-Content -LiteralPath $presentSetup -Encoding ASCII -Value 'fake-setup-payload'
    $threw = $false
    try { & $setupRunner $presentSetup } catch { $threw = $true }
    Need (-not $threw) '回归：安装包在位时新的在位断言误报'
    Need (-not $rel.Contains('-and (Test-Path -LiteralPath $setup')) '回归：[5/5] 仍用 Test-Path 决定要不要给安装包写校验行（缺失即静默跳过）'

    # ---- 版本格式三处必须同一条正则；发版链脚本的 Get-Content 一律显式 -Encoding ----
    # 漂移史：release.ps1 / build-fnos.ps1 放行 [-+] 后缀，build-android.ps1 只认三位数字，
    # 带后缀的候选版号只有安卓线红，另外两条线照常出包（2026-09-30 审计 #5）。
    $verPattern = "'^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$'"
    $chainScripts = @('release.ps1', 'tools\build-fnos.ps1', 'tools\build-android.ps1')
    foreach ($chain in $chainScripts) {
        $chainPath = Join-Path $root $chain
        $chainSrc = Get-Content -LiteralPath $chainPath -Raw -Encoding UTF8
        Need ($chainSrc.Contains($verPattern)) "版本格式正则未与另两处对齐：$chain"
        # 只看真实调用行：注释里提到 Get-Content 是在解释规则，不算裸调用
        $bare = @(Get-Content -LiteralPath $chainPath -Encoding UTF8 |
            Where-Object { $_ -notmatch '^\s*#' -and $_ -match 'Get-Content' -and $_ -notmatch '-Encoding' })
        Need ($bare.Count -eq 0) ("$chain 有 " + $bare.Count + " 处裸 Get-Content（PS 5.1 默认按 GBK 解码，中文/非 ASCII 路径会读歪）：" + (($bare | ForEach-Object { $_.Trim() }) -join ' | '))
    }
} finally {
    Remove-Item -LiteralPath $fixture -Recurse -Force -ErrorAction SilentlyContinue
}

# ---- R7 审计（2026-10-01）契约回归闸（needle 保持 ASCII，同上口径）----
# D3-004：同步协议三方契约——单批上限两侧必须一致（语义全文见 docs/sync-protocol.md）
$syncDart = Get-Content (Join-Path $root 'mobile\lib\sync\sync_engine.dart') -Raw -Encoding UTF8
Need ($backend.Contains('SYNC_MAX_BATCH_ITEMS = 500') -and $syncDart.Contains('_maxBatchItems = 500')) 'R7 回归：同步单批上限 500 必须服务端与安卓两侧一致'
# R6 P1 的教训固化：安卓清脏必须带「自快照以来未被改过」守卫，移植丢失=在途编辑被静默吃掉
Need ($syncDart.Contains('t.updatedAt.equals(n.updatedAt)')) 'R7 回归：安卓 sync 清脏缺少 updatedAt 在途编辑守卫'
# D3-002：三页单源原语——shared.js 必须三页同载且进 SW 预缓存（漏一页=该页 esc/渲染回退到旧镜像时代）
foreach ($r7page in @('frontend\index.html', 'frontend\share.html', 'frontend\admin.html')) {
    $r7pageRaw = Get-Content (Join-Path $root $r7page) -Raw -Encoding UTF8
    Need ($r7pageRaw.Contains('shared.js')) "R7 回归：$r7page 必须挂载 shared.js（三页单源）"
}
$swRaw = Get-Content (Join-Path $root 'frontend\sw.js') -Raw -Encoding UTF8
Need ($swRaw.Contains("'/shared.js'")) 'R7 回归：sw.js 预缓存清单缺少 shared.js'
# Round67：「手机上用」扫码落地页、画码脚本、二维码库都要进 SW 预缓存（断网兜底时不缺页）
Need ($swRaw.Contains("'/mobile.html'") -and $swRaw.Contains("'/mobile.js'") -and $swRaw.Contains("'/mobile-entry.js'") -and $swRaw.Contains("'/vendor/qrcode-generator.js'")) 'Round67：sw.js 预缓存清单缺少「手机上用」的落地页 / 脚本 / 二维码库'
$mobilePageRaw = Get-Content (Join-Path $root 'frontend\mobile.html') -Raw -Encoding UTF8
Need ($mobilePageRaw.Contains('<script src="shared.js"></script>') -and $mobilePageRaw.Contains('<script src="mobile-entry.js"></script>') -and $mobilePageRaw.Contains('<script src="mobile.js"></script>')) 'Round67：mobile.html 必须挂载 shared.js / mobile-entry.js / mobile.js'
# Round67：深链契约——网页端发的链接必须正是安卓认的那个，两边各改各的就会「点了没反应」。
# 链接格式只在 mobile-entry.js 一处拼（落地页调用它）；安卓清单的 connect 入口要能从浏览器拉起（BROWSABLE）；
# 安卓侧先经用户确认才生效（任何网页都能发这个链接）。
$entryJsRaw = Get-Content (Join-Path $root 'frontend\mobile-entry.js') -Raw -Encoding UTF8
Need ($entryJsRaw.Contains("'jianji://connect?server=' + encodeURIComponent(origin)")) 'Round67：网页端深链格式应为 jianji://connect?server=<编码后的服务器地址>'
$bridgeJsRaw = Get-Content (Join-Path $root 'frontend\mobile.js') -Raw -Encoding UTF8
Need ($bridgeJsRaw.Contains('mobileEntryDeepLink(addr)') -and -not $bridgeJsRaw.Contains("'jianji://")) 'Round67：落地页应调用 mobileEntryDeepLink，不手拼深链'
$androidManifestRaw = Get-Content (Join-Path $root 'mobile\android\app\src\main\AndroidManifest.xml') -Raw -Encoding UTF8
$connectFilters = @([regex]::Matches($androidManifestRaw, '(?s)<intent-filter>.*?</intent-filter>') | Where-Object { $_.Value.Contains('android:host="connect"') })
Need ($connectFilters.Count -eq 1) 'Round67：安卓清单应有且只有一个 jianji://connect 入口'
Need ($connectFilters[0].Value.Contains('android:scheme="jianji"') -and $connectFilters[0].Value.Contains('android.intent.action.VIEW') -and $connectFilters[0].Value.Contains('android.intent.category.BROWSABLE')) 'Round67：安卓 jianji://connect 入口必须带 BROWSABLE（从浏览器扫码后拉起）'
$connectDartRaw = Get-Content (Join-Path $root 'mobile\lib\features\auth\server_connect.dart') -Raw -Encoding UTF8
Need ($connectDartRaw.Contains("MethodChannel('jianji/connect')") -and $connectDartRaw.Contains('await confirmConnect(') -and $connectDartRaw.Contains('if (!ok || !mounted) return;')) 'Round67：安卓收到连接请求必须先经用户确认才生效'
# Round31：sw.js 预缓存清单与磁盘实际文件一致性——W1 拆分后新增模块未进清单曾致离线壳
# 缺文件（v41 审计同型问题），字符串断言只能点名防漏，逐文件存在性检查才能治「漂移」。
# Round35 修正：旧正则只能匹配「整行单条目」，此前全清单恰好只有 hljs 一行单条目才没炸
# （等于只校验过 1 个文件）——改为先抓整个 ASSETS 块再逐条目匹配，多层级列表全量校验。
$swAssetsBlock = [regex]::Matches($swRaw, "(?s)const ASSETS = \[(.*?)\]")
if ($swAssetsBlock.Count -eq 0) {
    Need $false 'Round31：sw.js ASSETS 清单解析为空（正则与文件格式脱节，需修检查脚本）'
}
$swAssetsMatches = [regex]::Matches($swAssetsBlock[0].Groups[1].Value, "'(/[^']+)'")
if ($swAssetsMatches.Count -eq 0) {
    Need $false 'Round31：sw.js ASSETS 清单条目解析为空（正则与文件格式脱节，需修检查脚本）'
}
foreach ($m in $swAssetsMatches) {
    $assetPath = $m.Groups[1].Value.TrimStart('/')
    if ($assetPath -eq '') { $assetPath = 'index.html' }
    Need (Test-Path (Join-Path $root (Join-Path 'frontend' $assetPath))) "Round31：sw.js 预缓存清单里的 /$assetPath 在 frontend/ 不存在（清单漂移）"
}
# D6-002：shares (note_id,user_id) 库级唯一约束不得被移除（并发双 token 的最后防线）
Need ($backend.Contains('uq_shares_note_user')) 'R7 回归：shares 唯一索引迁移缺失'
# D5-001：422 日志只许记字段路径+错误类型（brief），不得把 errors() 原始输入写进日志；
# 提取字段路径那次 exc.errors()[0] 调用是合法用途，只禁「进日志」这一形态
Need ($backend.Contains('brief = ";".join(')) 'R7 回归：422 日志脱敏（只记字段路径+错误类型）缺失'
Need (-not $backend.Contains('request.url.path, exc.errors()')) 'R7 回归：422 日志仍把 exc.errors() 全量写日志'

# ---- R7 二期：应用内更新检查（契约 docs/updates-json.md）----
# 公钥三处一致：仓库公钥文件 = 后端 update_check.py = 安卓 update_check.dart
$pubKey = (Get-Content (Join-Path $root 'update-signing.public.key') -Raw).Trim()
Need ($pubKey.Length -eq 64) 'R7 回归：update-signing.public.key 应为 64 位 hex 公钥'
$backendUpd = Get-Content (Join-Path $root 'backend\update_check.py') -Raw -Encoding UTF8
Need ($backendUpd.Contains($pubKey)) 'R7 回归：后端更新验签公钥与 update-signing.public.key 不一致'
Need ($backendUpd.Contains('gh-proxy.com') -and $backendUpd.Contains('gh-proxy.org') -and $backendUpd.Contains('TIMEOUT_SEC')) 'R7 回归：后端更新检查缺少国内镜像源或超时配置'
$mobileUpd = Get-Content (Join-Path $root 'mobile\lib\features\update\update_check.dart') -Raw -Encoding UTF8
Need ($mobileUpd.Contains($pubKey)) 'R7 回归：安卓更新验签公钥与 update-signing.public.key 不一致'
Need ($mobileUpd.Contains('gh-proxy.com') -and $mobileUpd.Contains('gh-proxy.org') -and $mobileUpd.Contains('connectTimeout') -and $mobileUpd.Contains('receiveTimeout')) 'R7 回归：安卓更新检查缺少国内镜像源或硬超时配置（无代理会无限转圈）'
Need ($backend.Contains('/api/update/check')) 'R7 回归：更新检查端点缺失'
# 前端入口三件套：nav 按钮 / pane / 脚本挂载，且 SW 预缓存清单收录 update.js
# 2026-12-25 R75：设置中心页签与登录卡片迁入 Vue 源码（编译产物 vendor/jianji-ui/workspace.js 由 npm run check:ui 逐字节比对）
$indexRaw = Get-Content (Join-Path $root 'frontend\index.html') -Raw -Encoding UTF8
$settingsTabsVue = Get-Content (Join-Path $root 'web\workspace\SettingsTabs.vue') -Raw -Encoding UTF8
$settingsAboutVue = Get-Content (Join-Path $root 'web\workspace\SettingsAbout.vue') -Raw -Encoding UTF8
$authCardVue = Get-Content (Join-Path $root 'web\workspace\AuthCard.vue') -Raw -Encoding UTF8
Need ($indexRaw.Contains('<script src="vendor/jianji-ui/workspace.js">') -and $settingsTabsVue.Contains("['about','sync','关于与更新']") -and $settingsAboutVue.Contains('id="acAbout"')) 'R7 回归：设置中心「关于与更新」入口缺失'
Need ($indexRaw.Contains('<script src="update.js">')) 'R7 回归：index.html 未挂载 update.js'
Need ($swRaw.Contains("'/update.js'")) 'R7 回归：sw.js 预缓存清单缺少 update.js'

# 2026-12-24：注册入口不得按协议隐藏。2026-08-22 起 events.js 只要页面是 https 就把「创建新用户」藏起来，
# 而空库的第一个管理员只能靠它创建——新装的服务器用 https 打开就谁都登不进去（1.0.51 上架后用户实测）。
# 行为守卫在 tests/frontend/register-entry.test.cjs（真实 https 源上开页面）；这里钉三处源码锚点。
$registerBtnMatches = @([regex]::Matches(($indexRaw + "`n" + $authCardVue), '<button[^>]*id="btnShowRegister"[^>]*>'))
Need ($registerBtnMatches.Count -eq 1 -and -not $registerBtnMatches[0].Value.Contains('hidden')) '注册入口：登录视图里的「创建新用户」按钮不得带 hidden 属性'
$frontendRootJs = (Get-ChildItem (Join-Path $root 'frontend') -Filter *.js -File | ForEach-Object { Get-Content $_.FullName -Raw -Encoding UTF8 }) -join "`n"
$frontendUiJs = (Get-ChildItem (Join-Path $root 'frontend\vendor\jianji-ui') -Filter *.js -File | ForEach-Object { Get-Content $_.FullName -Raw -Encoding UTF8 }) -join "`n"
Need (([regex]::Matches($frontendRootJs, 'btnShowRegister')).Count -eq 1 -and ([regex]::Matches($frontendUiJs, 'btnShowRegister')).Count -eq 1) '注册入口：原生脚本与 Vue 构建产物对「创建新用户」入口各只允许一处引用（点击切到注册视图 + 模板按钮），不许在别处按协议隐藏'
Need ($backend.Contains('detail=INVITE_ONLY_DETAIL')) '注册入口：后端拒绝「没带邀请链接的注册」时应回说清下一步的指引（INVITE_ONLY_DETAIL）'

# 2026-12-24 Round68：注册方式（仅邀请 / 需管理员审核 / 自由注册）与审核。行为守卫在
# tests/frontend/auth-registration.test.cjs 与 tests/frontend/admin-registration.test.cjs；这里钉接线：
# 两个新模块入列加载并被 SW 预缓存、控制台有「注册」栏、前后端用同一个错误码响应头。被搜的字面量保持 ASCII。
$adminPage = Get-Content (Join-Path $root 'frontend\admin.html') -Raw -Encoding UTF8
Need ($indexRaw.Contains('<script src="auth-registration.js"></script>')) '注册方式：index.html 未挂载 auth-registration.js'
Need ($adminPage.Contains('data-view="register"') -and $adminPage.Contains('id="viewRegister"') -and $adminPage.Contains('<script src="admin-registration.js" defer>')) '注册方式：控制台缺「注册」栏，或未挂载 admin-registration.js'
Need ($swRaw.Contains("'/auth-registration.js'") -and $swRaw.Contains("'/admin-registration.js'")) '注册方式：sw.js 预缓存清单缺少新模块'
Need ($backend.Contains('ERR_CODE_HEADER = "X-Jianji-Error-Code"') -and $api.Contains("res.headers.get('X-Jianji-Error-Code')")) '注册方式：前后端的错误码响应头名字必须一致'
Need ($backend.Contains('DB_SCHEMA_VERSION = 4') -and $backend.Contains('registration.install_schema(conn)')) '注册方式：库结构版本与注册申请表的建表接线缺失'

Write-Host 'AUDIT_REGRESSIONS_OK'
