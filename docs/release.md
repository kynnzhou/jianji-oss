# 简记发版流程

`VERSION` 是产品版本号的唯一来源。修改版本号必须先由项目负责人明确确认；构建脚本不会自动递增版本。

## 日常验证

```powershell
.\release.ps1 -VerifyOnly -AllowDirty
```

验证命令会在缺少依赖时自动执行 `npm ci`，随后运行后端 API 测试、前端保存恢复测试、隔离数据库浏览器核心流程、CSS 自查和全部前端 JavaScript 语法检查，不生成发行物。

## 正式发版

1. 确认版本号并手动更新 `VERSION`。
2. 提交全部改动，保证 Git 工作区干净。
3. 安装 Inno Setup 6。
4. 在项目根目录执行：

```powershell
.\release.ps1
```

脚本会在 `backend/.venv-build` 使用隔离的固定构建依赖，运行测试，生成目录式程序和安装包，并在 `installer/SHA256SUMS.txt` 写入 SHA-256。

发版完成后同步公开开源仓 `kynnzhou/jianji-oss`（每次更新保持同步）：

```powershell
# 先预览无历史快照差异并执行内置密钥防漏扫描
backend/.venv/Scripts/python.exe tools/sync-oss.py --target <jianji-oss本地目录>
# 确认无告警后落盘提交并推送（保留目标仓 AGPL-3.0-only LICENSE）
backend/.venv/Scripts/python.exe tools/sync-oss.py --target <jianji-oss本地目录> --apply --commit "sync: v<版本号>" --push
```

**这一版改了依赖锁（`backend/requirements-locked.txt`）时要多一步。** 开源仓的 `licenses/` 是它自己维护的：`licenses/python/PYTHON-SOURCES.json` 记着每个 Python 依赖的版本与许可证文件，开源仓 CI 会逐项核对；依赖锁一变而它没跟上，推上去必红。预演会直接报出来（`[WARN] 开源仓许可证清单与待同步的依赖锁不一致`）。这时改成四步：

```powershell
backend/.venv/Scripts/python.exe tools/sync-oss.py --target <jianji-oss本地目录> --apply      # 1. 先落盘，不提交
backend/.venv/Scripts/python.exe tools/oss-licenses.py --target <jianji-oss本地目录>          # 2. 预览要刷新哪些包
backend/.venv/Scripts/python.exe tools/oss-licenses.py --target <jianji-oss本地目录> --apply  # 3. 从 PyPI 取源码包，刷新许可证材料
backend/.venv/Scripts/python.exe tools/sync-oss.py --target <jianji-oss本地目录> --commit "sync: v<版本号>" --push  # 4. 提交推送
```

第 4 步在提交之前会先在本地跑一遍开源仓自己的许可证检查（`tools/test-license-materials.py`，与开源仓 CI 是同一条命令），不过就停在提交之前（退出码 3），别绕过去硬推。带了 `--commit` / `--push` 却还有没同步的改动时也会直接报错（退出码 2），不会只做预演就当完成。两个工具的自检：`tools/test-sync-oss.py`、`tools/test-oss-licenses.py`（都不出网、不碰真实的开源仓检出）。

发行物：

- `backend/dist/jianji/`：目录式程序，用于安装包取材和现场诊断。
- `installer/JianJi-Setup-<版本>.exe`：交付普通用户的安装包。
- `installer/SHA256SUMS.txt`：发行物校验值。

Windows 图标源文件位于 `assets/windows/`：安装包使用带下载徽章的 `jianji-installer.ico`，桌面/开始菜单快捷方式和卸载列表使用 `jianji-shortcut.ico`。发版脚本会从对应 SVG 自动生成包含 16/24/32/48/64/128/256px 的多尺寸 ICO。

安装器中的“允许局域网访问”是幂等配置：启用时监听 `0.0.0.0`，并只保留一条允许 `LocalSubnet` 访问 TCP 8008 的程序规则；取消时监听 `127.0.0.1` 并清理相关规则。覆盖安装不会累积规则。卸载先用 PowerShell 清理安装器规则和与安装路径精确匹配的残留程序规则，再用 `netsh` 按显示名、旧规则名和程序路径兜底删除。

覆盖安装会在复制文件前结束 `JianjiStart`、`JianjiBackup` 的当前任务实例并强制关闭旧版 `jianji.exe`，最多等待 3 秒确认进程退出。若仍无法停止，安装器会在修改程序文件前中止并显示处理方法，避免 Python 运行库被占用时形成半覆盖状态。

1.0.6 起，安装器统一创建三个计划任务，全部以 **LocalService 服务账户（`S-1-5-19`）+ 标准权限（`-RunLevel Limited`）** 运行，不再用 SYSTEM/最高权限：`JianjiStart` 在开机时启动服务，`JianjiBackup` 每日 03:17 备份，`JianjiWatchdog` 每分钟检查实际配置端口的 `/api/health`，异常时后台拉起服务。开始菜单中的“简记服务管理”可查看服务与看门狗状态，并执行启动、停止、重启、启用、停用和立即检查；只有控制操作请求管理员权限。停止服务时若看门狗仍启用，会明确选择同时停用或允许其约一分钟后恢复。

普通安装默认启用看门狗；维护和隔离测试使用 `/NOSTART` 时仍创建三个任务，但 `JianjiWatchdog` 保持停用，不会在一分钟后绕过“不启动服务”的选择。

## Linux 镜像

Release 发布成功之后，流水线会自动构建并发布 Docker 镜像（x86 + ARM）到 GitHub 镜像仓库（ghcr.io）与 Docker Hub，
部署文件 `deploy/docker-compose.yml` 随 Release 附件和公开仓 main 分支一起发出去。怎么构建、怎么自检见 [Linux 版](linux.md)；与发版有关的只有下面几件事。

### 首次发带镜像的版本之前（一次性）

1. **Docker Hub 已配**（2026-12-14，凭据由负责人自己配，见[发布设置](github-release-setup.md)第 5 节）：
   镜像同时发 GitHub 镜像仓库与 Docker Hub。两样凭据都没配时流程静默跳过、只发 GitHub 镜像仓库；
   令牌到期或停用时在同一节按步骤重建。
2. **GitHub 镜像包改公开**：第一次发布后包默认是私有的，别人匿名拉不到。第一次发版之后到 GitHub：头像 → Your packages → `jianji`
   → 右侧 Package settings → 页底 Danger Zone → Change visibility → Public。**公开之后不能再改回私有**。只需做一次，之后的版本沿用。
3. 确认 `.github/workflows/image.yml` 已经在默认分支上——手动演练要求流程文件在默认分支。

### 演练

改了 `Dockerfile`、依赖锁、`image.yml` 或后端代码之后，先到 Actions 页面手动跑一次 `image` 流程。演练不发布任何东西。
后端测试还没在 Linux 上修绿时，可以勾选「跳过 Linux 测试」先验证构建与启动；发版时一律要求测试通过。

### 发版后验收

不看流水线自己说「成功」，逐项对一遍公开仓里实际发出去的东西。三个工具都不写死版本号，给版本号（或读 `VERSION`）就行：

```powershell
# 盯流水线到结束：列出各作业与没成功的步骤；退出码 0 成功 / 2 失败 / 3 超时
python tools\watch-ci.py v<版本号>
python tools\watch-ci.py --run-id <运行号> --repo kynnzhou/jianji-oss    # 别的仓库 / 别的运行（如开源仓同步后的检查）

# 独立验收 8 项，每项一行 [PASS] / [FAIL] / [WARN] / [SKIP]：
#   Release 已发布且 9 个附件齐全 → 源站清单的版本号与验签 → 发布页正文 == 标签里的 RELEASE-NOTES.md
#   → 清单里的说明 == 发布页正文 → 四个安装包的摘要与大小 == 附件 → 镜像 → 加速通道 → Docker 部署文件
python tools\verify-release.py <版本号>       # 选项：--image <镜像>（可重复）  --skip-images  --skip-cdn
```

镜像一项与流水线发版后的核对是同一份判断（`tools\image-check.py`）：版本标签下 x86 与 ARM 都在、`latest` 与版本标签是同一份、镜像里写的修订号 == 标签指向的提交（补发之后版本号没变，只有它能说明镜像确实是这次提交构建的）。默认核 Docker Hub 这个公开通道（`docker.io/kynnzhou/jianji`）；GitHub 镜像仓库的包公开之后可以加 `--image ghcr.io/kynnzhou/jianji`。单独核镜像：

```powershell
python tools\image-check.py --version <版本号> --image docker.io/kynnzhou/jianji --expect-revision <标签指向的 40 位提交号>
```

本机访问 Docker Hub 要走代理，而代理到镜像仓库会一阵一阵地不通：核镜像时某一步没连上，工具会先在代理上按时间预算（45 秒）重试、仍不行才换直连，
验收脚本还会隔 20 秒把镜像核对整体重跑一次，这些都记在输出里；镜像真有问题（缺架构、修订号不对）不重跑，直接红。
加速通道部分还是旧的只提醒不判失败（镜像站缓存最长 12 小时，稍后重跑）。这几个工具的判断逻辑有离线自检：`python tools\test-release-tools.py`、`python tools\test-image-check.py`。

## 回滚（R7 审计 D8-002）

> ⚠️ **重发必须先请示（2026-10-04 用户明令）**：已发布的 Release/Tag 一旦公开，任何重发、挪 tag、覆盖已发布资产的动作都视为一次新的对外发布，必须先向用户请示（哪怕版本号不变、哪怕理由是补修复）。同一提交的 CI 红了重跑不算重发。发布前发现内容有问题需要换提交重发时，先给用户两个选项（补发同版本 / 攒到下一版本）等拍板——1.0.30 当日三挪 tag 补发修复版属越权，本条为其固化。

### 补发同版本

拿到「补发」的明确口令之后才做（没口令不做）：

1. 修复提交推上 `main`，版本号不变。
2. 把标签挪到修复提交并强推：`git tag -f v<版本> <提交>` → `git push github -f v<版本>`（HTTPS 失败按规则 15 走单命令代理）。
   **NAS 上的 `origin` 也要强推一次**（`git push origin -f v<版本>`）：每晚 21:00 的自动备份按非强推推标签，旧标签留在 NAS 上会让备份报失败；
   本机镜像仓 `D:\git-mirror` 由备份以 `--mirror` 推送，会自己跟上。
3. 流水线的发布步骤（`tools\publish-release.ps1`）发现同标签的 Release 已存在就覆盖：附件 `gh release upload --clobber`，
   标题与正文 `gh release edit`，计划外的旧附件删掉；更新清单与镜像随之重建。查不到现有 Release（凭据、权限、网络问题）时
   什么都不发、直接失败，不会发出一个半截的 Release。这一步的行为由 `tests\release\publish-release.test.ps1` 钉住，本机预检与流水线门禁都会跑。
4. 验收与正式发版相同：`watch-ci.py` → `verify-release.py <版本>`（镜像一项带修订号核对）→ 开源仓同步。
5. 知识库记一笔：为什么补发、标签从哪个提交挪到了哪个。

> 标签触发的运行用的是**标签所指提交上的流程文件**。1.0.50 的补发走的还是旧流程（当时得先删掉公开仓的 Release 再挪标签）；
> 从下一个带新流程的版本起，才能直接挪标签。

版本互斥由库内 `app_meta.schema_version` 把守（1.0.38 = 2，1.0.39 起 = 3，Round68 的注册申请表起 = 4）：**新代码 + 旧库**可以启动（迁移幂等）；**旧代码 + 新库**会在启动时直接拒绝（防旧代码误写新结构）。因此「换回旧包」之前必须先把库回退到旧版本对应的结构——用升级前快照盖回去。

升级前快照（1.0.39 起）：库里的结构版本低于程序时，启动会**先**留一份完整的升级前快照再动结构，快照里的版本号仍是旧的；之后同一版本的启动不再留新的。快照备完即做完整性校验（`quick_check`），校验不过的当场删除并在日志里记 `[MIGRATE] 迁移前备份失败`。没备成时升级照常进行——那种情况只能退回每日备份（`data-*.db`）再升级。

步骤（Windows 安装版 / 源码运行同型）：

1. 停服务（开始菜单「简记服务管理」→ 停止；源码运行则结束 pythonw/python 进程）。
2. 找到**升级那次启动**留下的快照：`backend\data\backup\pre-migration-<时间戳>.db`，并确认它的结构版本是旧版本对应的号（退回 1.0.38 应打印 `2`；打印 `3` 的是升级后才备的，不能用来回退）：

   ```powershell
   python -c "import sqlite3,sys;print(sqlite3.connect(sys.argv[1]).execute(\"SELECT value FROM app_meta WHERE key='schema_version'\").fetchone()[0])" backend\data\backup\pre-migration-<时间戳>.db
   ```

3. 覆盖回填：`copy /y backend\data\backup\pre-migration-<时间戳>.db backend\data.db`，并删除同目录的 `data.db-wal` / `data.db-shm`。
4. 换回旧版本程序（重装旧 Setup.exe，或源码运行 `git checkout <旧提交>`）。
5. 启动后验证：`curl http://127.0.0.1:8008/api/health` 应返回旧版本号且 `ok:true`。

注意：pre-migration 快照只保留最近 7 份（`backend/backup_db.py` 轮转）；回滚到更早的版本可能没有对应快照。每次实际执行回滚，在知识库 `05_日志/log.md` 追加一行演练/实滚记录——从未演练过的回滚视同没有回滚（R7 审计 D6-006/D8-002）。

覆盖安装会先停用并结束 `JianjiWatchdog`，再结束旧服务，防止替换文件期间被自动拉起。卸载会先通过统一任务脚本停止并删除三个任务，再以 `schtasks` 对看门狗、启动和备份任务逐项兜底删除，之后结束进程、清理防火墙和文件。完整卸载选择删除数据时会删除看门狗状态与日志所在的整个安装目录；选择保留数据时只保留运行数据和配置。

交互式卸载会询问是否删除全部本地数据和设置。选择“是”时删除 `data/`、`data.db*`、`config.yaml`、临时配置和其他运行时残留，并再次递归删除整个安装目录；若仍被占用，会明确提示残留路径。选择“否”时保留运行时数据与配置，供后续重装恢复，因此安装目录会有意保留。静默卸载默认保留数据与配置；自动化环境只有显式传入 `/PURGE` 才执行完整清理。

正式发布前仍需在干净 Windows 环境完成全新安装、覆盖升级、数据保留、备份任务和卸载保留数据验证。

当前安装包尚未配置 Authenticode 代码签名。对外分发前应采购或接入代码签名证书，并在签名后重新生成 SHA-256；未签名包只适合内部验证。

## 安卓客户端交付

安卓/平板客户端（`mobile/`，Flutter）与上面的 Windows 服务端安装包是**两条独立交付线**，共用根 `VERSION`。工程说明见 `mobile/README.md`，方案与逐里程碑记录见 `design/android-flutter-client.md`。

### 构建

```powershell
powershell -File tools/build-android.ps1
```

脚本读根 `VERSION` → `--build-name=<版本>`、`--build-number=major*10000+minor*100+patch`（不自动递增 VERSION），产出签名 universal APK 与 AAB 到 `mobile/dist/Jianji-Android-<版本>.{apk,aab}`（`dist/` 已 gitignore）。

### 交付物清单

- `mobile/dist/Jianji-Android-<版本>.apk`：内部直装/分发（universal，含 arm64+x86_64 等）。
- `mobile/dist/Jianji-Android-<版本>.aab`：备将来 Google Play 上架。
- 校验：`apksigner verify --print-certs <apk>` 应为 `CN=Jianji` + 知识库登记的证书 SHA-256。

### 升级前确认与恢复边界

- **Windows**：安装期间服务短暂中断（约 10–30 秒），覆盖安装保留数据目录与附件；建议升级前先在网页端「设置 → 数据与存储」导出完整 ZIP 备份；如遇异常可重新运行安装包覆盖，或安装历史版本并按上方回滚步骤恢复快照。
- **Docker / Linux**：重建容器期间服务短暂中断，数据保留在宿主机卷中；升级前请先备份卷内数据或导出 ZIP，异常时切回旧版本镜像标签回退。
- **飞牛 FPK**：应用中心手动上传安装期间服务短暂重启，不提供自动回滚；升级前请先导出 ZIP 备份并确认飞牛快照可用；若升级后桌面图标仍指向旧端口，刷新网页桌面（F5）即可。
- **安卓 APK**：覆盖安装保留登录态与本地草稿，应用内无自动降级回滚；升级前先同步全部笔记并留存 ZIP 备份，异常时卸载装回历史版 APK 后重新登录同步。

### 签名

release 用 `jianji-release.keystore` 正式签名，口令在 `mobile/android/key.properties`（**gitignore，绝不入库**）；密钥与重建流程见知识库《简记安卓签名密钥备份》。缺 key.properties 时构建自动回落 debug 签名，保证他人 clone 可构建。

### 发版前验证（干净环境）

1. `flutter analyze` 零告警；`flutter build apk --release` 成功。
2. 集成测试全过：`m0_flow`（登录/token/冷启恢复）、`m1_sync`（离线写→回写→冲突）、`m2_features`（搜索/标签/笔记本/深色）、`m3_trash_revisions`（回收站/版本/冲突处置）、`m4`（附件上传下载/三栏）——凭据经 `--dart-define` 注入，测试数据测后清理。
3. release APK 装真机（手机 + 平板各一）冒烟：无 debug banner、登录、离线写联网回写、双栏/三栏断点、附件上传。
4. 首次连服务器需填地址（局域网 `http://<内网IP>:8008`；HTTPS 部署走证书）。

> 与 Windows 安装包一样，安卓 APK 目前也未做 Play Protect/应用商店上架，仅内部直发；对外分发前再评估上架与代码签名策略。
