# 简记 fnOS / FPK 打包说明

简记的 fnOS 版本采用 Docker FPK。Windows 安装包和 fnOS 包共用前后端源码、数据库结构和产品版本，平台服务管理脚本分别维护。

## 当前交付结构

- `Dockerfile`：简记 Linux 多架构镜像定义，基础镜像支持 amd64 与 arm64。
- `compose.yaml`：普通 Docker/Compose 本地验证入口，宿主端口为 `18000`。
- `packaging/fnos/`：fnOS FPK 模板，包括 manifest、资源声明、桌面入口、生命周期和卸载策略。
- `tools/build-fnos.ps1`：把当前源码复制到隔离的 `.build/fnos/jianji` 打包目录，再调用官方 `fnpack`。仓库根有 `LICENSE`、`THIRD-PARTY-NOTICES.md`、`licenses/` 时一并带入（开源仓的 `Dockerfile` 会用到它们）；`tests/release/fnos.test.ps1` 会核对 `Dockerfile` 里每一行 `COPY` 的每个源都在打包目录里。

当前开发包会在飞牛安装阶段从 FPK 内的源码构建本机架构镜像，因此首次安装需要联网拉取 Python 基础镜像和依赖。正式公开发布前，应在确定镜像仓库后由 CI 预构建并发布 amd64/arm64 多架构镜像，再让 FPK 固定引用与产品版本一致的镜像标签。

## 端口自定义（方案 A，2026-10-03 八轮实机终版）

安装向导和应用「设置」里都可以改 Web 服务端口（默认 `18000`，1-65535）。**平台实机机制（1.0.25 八轮 SSH 上机取证，改 FPK 前必读）**：

- **安装时序**：解压应用目录 → 平台**先按包内 compose 原样建容器** → 才跑 install_callback → 之后平台「启动」只是 start 旧容器。回调改文件后必须自己重建容器，否则文件与容器脱节。
- **向导值注入**：以裸字段名 `app_port` 注入环境（不是 `wizard_app_port`）；脚本内同名局部变量会遮蔽环境值——必须先存快照（`_wiz_env_port`）再进候选列表。
- **回调权限**：`config/privilege` 已写 `"run-as": "root"`（保留 username/groupname 管 etc/var 属主）——回调需要 root 做 docker 重建与 appcenter 库同步；root 新建/改写的持久文件必须 chown 回 `${TRIM_UID}:${TRIM_GID}`（否则容器内 958:952 读不了 config.yaml）。
- **向导默认值规则**：向导 initValue 打包期写死 18000、**不会记住自定义端口**。安装/升级回调把「向导值==18000 且已有持久化端口」视为用户未改动，沿用持久化端口；显式输入非默认值才视为改端口（改回 18000 走应用「设置」）。无向导数据的同版本重装沿用持久化端口（不再硬失败）。
- **数据流**（install/config/upgrade 三回调同源，差异见下）：向导端口四路候选 → 校验 → ① `${TRIM_PKGETC}/host-port` 持久化（升级不丢）→ ② compose 映射行 `"18000:8008"` 锚点 sed，**改完必须 grep 复查新端口行真实存在（sed 无匹配也返回 0），无效即安装失败 + 诊断落盘** → ③ `ui/config` 端口同步 → ④ `docker compose -p jianji up -d --force-recreate`（项目名取 `config/resource` 声明的 docker-project.name，不反查容器标签）→ ⑤ appcenter 库 `app_service.url/default_url` 直改——桌面图标与设置页「访问端口」的真身；**全新安装时该行在回调之后才由平台 INSERT**，install 里直改会打空，由 root 后台轮询补偿（5 分钟自灭，结果写落痕）。
- **装后改端口**：应用「设置」（`wizard/config`）→ `config_callback` 走同一链路（锚点用 host-port 里的旧端口）。
- **升级**：`upgrade_callback` 向导值优先、回落 host-port，升级前 tar 冷备 var 卷（留 3 份），重建容器并同步桌面入口（包内静态文件会被重解压覆盖）。
- **诊断**：`/vol1/@appconf/jianji/jj-env.log`（环境变量黑匣子，三路落盘）+ `/vol1/@appconf/jianji/jj-port-trace.log`（解析候选/改写前后 stat/逐树实测/重建结果全程落痕；`/vol1` 根有失败回滚幸存的镜像）。契约门禁 `tests/release/fnos.test.ps1` 把以上全部钉死。

## 桌面图标

桌面/开始菜单入口由平台在**容器创建之前**从包内 `app/ui/config` 渲染进应用中心数据库（`app_service.url`，模板 `http://${host}:端口/`），此后不再读该文件——运行期改 ui/config 影响不了已注册入口，端口同步靠回调直改库（见上节第⑤步）。图标取 `app/ui/images/icon_64.png` / `icon_256.png`（config 里 `icon_{0}.png` 的 `{0}` 由系统替换为尺寸）。若桌面暂时未显示，通常是排序在末尾或桌面未刷新，也可从开始菜单手动添加到桌面。

## 数据边界

FPK 使用 fnOS 提供的稳定路径：

- `${TRIM_PKGETC}/config.yaml`：服务配置。
- `${TRIM_PKGVAR}/jianji/data.db`：SQLite 数据库。
- `${TRIM_PKGVAR}/jianji/data/attachments`：附件。
- `${TRIM_PKGVAR}/jianji/data/backup`：迁移和定时备份。
- `${TRIM_PKGVAR}/jianji/data/*.log`：运行日志。

升级只替换应用程序和镜像，不删除上述数据。卸载向导默认保留数据；选择永久删除时，仅删除简记自己的配置文件和 `${TRIM_PKGVAR}/jianji` 子目录。

## 健康自检与告警（R7 审计 D8-003）

容器的 healthcheck 只会把状态标成 unhealthy，**不会通知任何人**（compose 的
`unless-stopped` 也不响应 unhealthy）。主动告警走 NAS 侧 cron：

1. 把 `tools/fnos-health-alert.sh` 拷到 NAS（如 `/usr/local/bin/`），**保持 LF 行尾**。
2. 注册计划任务（fnOS「计划任务」UI 或 crontab），每 5 分钟：
   `JIANJI_URL=http://127.0.0.1:<端口> NTFY_URL=https://<你的ntfy服务器>/jianji-alert /usr/local/bin/fnos-health-alert.sh >> /var/log/jianji-health-alert.log 2>&1`
3. 环境变量按需覆盖：`JIANJI_URL`（按简记实际配置的端口，默认 18000）、
   `NTFY_URL`（不配则只落日志不推送）、`TIMEOUT`（curl 超时秒）。

另：NAS 侧备份调度仍是空缺（R7 审计 D6-006——compose 无备份服务，库内唯一的
pre-migration 快照与数据同卷），启用告警后建议一并给数据卷配快照或离机备份。

## 构建

```powershell
powershell -ExecutionPolicy Bypass -File tools/build-fnos.ps1
```

需要先安装官方 `fnpack` 1.2.3 并加入 `PATH`。仅生成可检查的打包目录：

```powershell
powershell -ExecutionPolicy Bypass -File tools/build-fnos.ps1 -SkipFnpack
```

运行静态契约检查：

```powershell
powershell -ExecutionPolicy Bypass -File tests/release/fnos.test.ps1
```

## 发布前实机验证

在 x86_64 与 ARM64 飞牛设备分别完成：安装、首次注册、桌面打开、健康检查、停止、启动、重启设备、保留数据升级、卸载保留数据、重装恢复数据、彻底卸载。没有完成这些步骤前，FPK 只能视为候选包。

版本一致性必须实机断言，不能只看构建日志（2026-09-30 审计补入）：安装/升级完成后在 NAS 上执行

```sh
curl -s http://127.0.0.1:<端口>/api/health
```

返回 JSON 的 `appVersion` 必须逐字等于仓库根 `VERSION`（`schemaVersion` 一并核对）。FPK 里的 `VERSION` 文件是打包时复制进去的，若镜像层缓存了旧文件、或 manifest 版本与 `VERSION` 不同步，页面照常打开、健康检查照常 200，只有这条断言能发现「跑的是旧版本」。宿主机端口默认取 `packaging/fnos/manifest` 的 `service_port`（18000），可经安装向导或应用设置修改（见「端口自定义」），容器内固定 8008。
