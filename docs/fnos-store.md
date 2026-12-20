# 简记 · 飞牛应用中心个人开发者上架指南

**当前状态**　商店版面向 fnOS 1.2.1200 及以上。无签名试包只用于检查包结构。商店渠道更新说明已落地：软件内「检查更新」对商店版只显示「由飞牛应用中心管理更新」的角色分视角指引（管理员给应用中心操作路径，成员一句话说明），不查询 GitHub、不提供下载入口；升级动作一律在飞牛应用中心完成。送审前需：发布同版镜像、签名并实机验证。请勿用试包覆盖正在使用的手动安装版。

## 1. 申请个人开发者账号

在[开发者中心](https://developer.fnnas.com/console)选择个人开发者，按页面要求如实申请。审核通过后，点击邮件中的链接激活账号。

提交前逐项确认哪些资料会公开，尤其是开发者名称、头像、简介、联系邮箱和网站。公开联系方式建议使用专用支持邮箱。实名资料只填在平台要求的认证栏。核对包内 `maintainer`、`distributor` 及对应链接，避免展示私人联系方式。

**开发者简介建议**　简记的个人开发者，专注于自托管笔记工具，让个人和家庭在自己的 NAS 上记录、整理和查找资料。

## 2. 申请证书

官方从 fnpack **1.3.3** 开始支持签名，建议使用[官方下载页](https://developer.fnnas.com/docs/cli/fnpack)列出的 **1.3.4**。旧版 1.2.3 不适用于商店签名。先检查 OpenSSL 和本机工具支持的命令。

```powershell
openssl version
fnpack cert --help
fnpack build --help
```

已有有效证书可直接检查状态。首次申请时，在仓库外新建仅本人可访问的空目录，在该目录用 PowerShell 执行以下命令。

```powershell
openssl req -new -newkey rsa:2048 -nodes -keyout developer.key -out developer.csr -subj "/CN=fnOS Development/O=fnOS/OU=P1"
```

`-nodes` 生成无口令私钥。限制访问并安全备份，切勿上传、入库或打进 FPK。进入开发者中心的证书管理，**只上传 `developer.csr`**，将签发的证书下载为同目录下的 `developer.crt`。每位开发者同时最多一张有效证书。

```powershell
fnpack cert import -key ./developer.key -crt ./developer.crt
fnpack cert status
```

同一私钥续证可用 `fnpack cert import -crt ./developer.crt`。私钥泄露时注销证书，在新目录重新生成密钥和请求，再成对导入。导入仅做本地检查，上传时仍会核验有效性、账号和应用归属。

## 3. 商店文案与截图

将介绍与更新说明分别写入商店包 `manifest` 的 `desc` 和 `changelog`，签名前定稿。

**应用介绍**

> 简记是一款运行在飞牛 NAS 上的多用户笔记应用。把旅行计划、读书摘录和家庭资料按笔记本和标签整理，在三栏界面中边查边写。支持 Markdown、图片与附件，可搜索标题、正文和标签，也能按时间轴或日历回顾记录。笔记与附件保存在 NAS 上。管理员可按需配置 AI 服务，使用问答、摘要与标签建议。

**首次上架更新说明**

> 简记首次登陆飞牛应用中心。可通过浏览器记录笔记、添加附件、按标签筛选和搜索内容，并从回收站恢复误删的笔记。

**真实截图清单**　用最终签名包和演示账号实拍，另备应用图标。隐藏地址、账号和私人资料，不用设计稿或占位图。

- [ ] 三栏主页，同时显示「旅行计划」笔记本、笔记列表和一篇完整行程。
- [ ] 编辑行程，展示 Markdown 清单、图片和附件。
- [ ] 选中「出行」标签，搜索「车票」，展示命中的笔记和正文。
- [ ] 清除筛选后切换到日历，展示按日期回看笔记。
- [ ] 打开回收站，展示误删笔记与恢复操作。

**审核说明（仅供审核，500 字以内）**

> 简记首次上架，提供多用户笔记、标签、搜索和附件管理。需 fnOS 1.2.1200 或以上及 Docker，安装时需联网从 Docker Hub 拉取简记预构建镜像。请选择空闲端口（默认 18000），启动后从飞牛桌面打开。全新安装请点击「没有账号？创建新用户」，设置用户名和至少 8 位密码，点击「创建并进入」。首个账号为管理员，无需预置测试账号。请新建笔记本，写一篇带标签和附件的笔记，保存后按关键词搜索，刷新并打开附件，再删除笔记并从回收站恢复。AI 服务由管理员选配，基础笔记流程无需配置 AI。

## 4. 生成暂存目录并签名

商店包固定引用简记官方预构建镜像 `docker.io/kynnzhou/jianji:<version>`（Docker Hub 公开仓，匿名可拉；ghcr.io 包仅私有，不得用于商店），将 `<version>` 替换为仓库 `VERSION` 的值。不要使用 `latest` 或让 NAS 现场构建。先在仓库根目录运行独立的商店打包脚本。

```powershell
powershell -File .\tools\build-fnos-store.ps1 -SkipFnpack
powershell -File .\tests\release\fnos-store.test.ps1
```

`-SkipFnpack` 只生成暂存目录 `.build/fnos-store/jianji/`。本地调试用的无签名产物 `.build/fnos-store/JianJi-fnOS-Store-<VERSION>.fpk` 不能送审。

门禁通过后，核对暂存目录中的 `appname=jianji`、`display_name=简记`、`os_min_version=1.2.1200`、版本、镜像标签和图标。进入该目录，用已导入的证书签名。

```powershell
Set-Location .\.build\fnos-store\jianji
fnpack cert status
fnpack build
```

也可在暂存根目录显式指定仓库外的文件，例如 `fnpack build --key D:\fnos-sign\developer.key --cert D:\fnos-sign\developer.crt`。导入用 `-key`、`-crt`，打包用 `--key`、`--cert`。`fnpack build --nosign` 仅供本地调试。任何内容改动都需重新打包签名并复测，不要直接修改 `.fpk`。

## 5. 送审前验证与旧版迁移

- [ ] 确认目标标签已公开发布，干净设备无需登录即可拉取。分别在 x86_64 和 ARM64 设备核对对应镜像与最终签名包。仅在两端均验证通过且包内无架构专属二进制时使用 `platform=all`。
- [ ] 用新版 fnpack 核对正式包内 `cmd/` 脚本的执行权限。本地 Windows 旧版工具试包中脚本权限为 `0666`，仅在 Bash 中单独验证过，务必确认平台能正常执行安装与启动回调。
- [ ] 在测试设备核对主服务和备份容器的权限，确认首次自动备份产出，实际恢复一份数据库并比对笔记。用测试数据演练升级前归档和恢复，确认自定义端口保持不变。在应用中心版面板上核对更新说明，无 Windows 或手动 FPK 下载入口。
- [ ] 在最低支持版本上测试全新安装、默认及自定义端口、端口占用、桌面入口、停止与启动、重启后访问。安装和升级后访问 `http://<NAS地址>:<实际端口>/api/health`，确认 `appVersion` 与 `VERSION` 完全一致。
- [ ] 按审核说明走完整流程，再用第二个账号确认私有笔记与附件隔离。检查镜像拉取失败、AI 未配置或不可用时的提示和恢复方式。
- [ ] 从旧手动包迁移前，记录原版本和自定义端口，停写后将 `${TRIM_PKGETC}` 与 `${TRIM_PKGVAR}/jianji` 完整备份到应用目录之外，确认可恢复。用副本演练升级，核对账号、笔记、附件、端口及桌面入口。同包名不保证可直接覆盖，若平台拒绝升级，保留原安装与备份，先验证迁移方案。
- [ ] 在测试设备验证卸载保留数据后重装恢复。永久删除仅用可丢弃的测试数据验证。迁移失败时用原版本和配套备份恢复，避免旧程序直接打开已升级的数据库。

## 6. 提交与发布

1. 首次在开发者中心创建应用，更新时进入原应用的「新版本」。上传已实测的签名 `.fpk`，等待解析，核对包名、平台、版本、系统要求、介绍和更新说明。解析失败时按提示修正源文件，重新签名并复测。
2. 至少一个平台解析成功后，核对图标、上传真实截图、确认开发者公开信息，粘贴审核说明后提交。审核期间内容不可编辑，可在控制台或邮件查看结果。
3. 审核通过后进入「待发布」。确认准备就绪后，在开发者中心点击「发布上线」。待发布期间若需换包，先撤销版本再重新送审。

官方依据（核对本地 `llms-full.txt`）　[更新日志](https://developer.fnnas.com/docs/update-log) · [应用签名](https://developer.fnnas.com/docs/quick-started/app-signing) · [Manifest](https://developer.fnnas.com/docs/core-concepts/manifest) · [上架应用](https://developer.fnnas.com/docs/quick-started/publish-application)
