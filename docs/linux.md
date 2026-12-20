# Linux 版（Docker 镜像）

Linux 版不是一个安装包，而是一个 Docker 镜像：和飞牛安装包用的是同一份代码、同一个 `Dockerfile`，由发版流水线构建好，
在 Release 发布成功之后自动推到公开镜像仓库，x86（amd64）与 ARM（arm64）两种架构都有。
装了 Docker 的 Linux 服务器、NAS、软路由都能跑。Windows 请用 Windows 安装包。

- 镜像地址：GitHub 镜像仓库 `ghcr.io/kynnzhou/jianji:<版本号>`、`ghcr.io/kynnzhou/jianji:latest`；同一份镜像也发
  Docker Hub `kynnzhou/jianji`，两个仓库的标签一致。国内拉不动 GitHub 时可换 Docker Hub 试（见下文「国内网络」）。
- 部署文件：[`deploy/docker-compose.yml`](../deploy/docker-compose.yml)，随每个版本一起发到公开仓的
  Release 附件和 main 分支 `deploy/` 目录。
- 构建与发布流程：[`.github/workflows/image.yml`](../.github/workflows/image.yml)，由 `release.yml` 在发版作业成功后调用。
  流程怎么跑、怎么演练、发版后怎么验收，见[发版流程](release.md#linux-镜像)。

## 用户怎么装

### 首次安装

登录服务器，建一个空目录，下载部署文件并启动：

```bash
mkdir -p ~/jianji && cd ~/jianji
wget https://cdn.jsdelivr.net/gh/kynnzhou/jianji-release@main/deploy/docker-compose.yml
docker compose up -d
```

第一次要下载镜像（一两百 MB）。装好后浏览器打开 `http://服务器地址:8008`，**第一个注册的账号是管理员**。

GitHub 畅通的网络也可以改用发布附件：`https://github.com/kynnzhou/jianji-release/releases/latest/download/docker-compose.yml`。

### 升级

**方式一（推荐）：网页一键升级。** 管理员登录简记，打开「设置 → 关于与更新」，有新版本时点一下「立即更新」即可：服务器自动拉取已验签清单对应的新镜像并原地重建容器，新容器未就绪会自动回滚旧版本。切换期间服务短暂中断，页面会自动恢复。

**方式二：手动命令。** 在部署文件所在的目录执行：

```bash
docker compose pull && docker compose up -d
```

服务会短暂中断。笔记、附件与配置保存在宿主机挂载卷中，重建容器不会丢失；但容器重建不等于自动备份，升级前建议先拷贝一份备份或于网页端「设置 → 数据与存储」导出完整 ZIP。若升级后出现异常，可在部署文件或 `.env` 中将 `JIANJI_IMAGE` 切回上一个版本标签重启回退；涉及数据库结构升级时需使用升级前快照恢复。

### 备份在哪、怎么拿走

每天 03:17 自动备份一次（启动约一分钟后也会先备份一次），保留最近 14 份，放在配置卷的 `backup` 目录。
拷一份到服务器当前目录：

```bash
docker cp jianji-backup:/etc/jianji/backup ./jianji-backup
```

### 换端口、换镜像地址

- **换端口**：改部署文件里 `ports` 冒号前面的数字（例如 `"9000:8008"`），再执行 `docker compose up -d`。
- **换镜像地址**：不动部署文件，在它的同目录建一个 `.env` 文件，写一行 `JIANJI_IMAGE=<镜像地址>`。
  写进 `.env` 而不是只在命令前带环境变量，是为了升级时不会悄悄换回默认地址。

### 国内网络

2026-12-13 在国内家宽实测（本机）：Docker Hub 直连不通（连接超时）；GitHub 镜像仓库直连能通但很慢
（一次约 88 KB/s、一次读超时），走代理约 450 KB/s。第三方镜像站各有白名单与限制，没有对简记的镜像验证过。

- 有代理：给 Docker 配上代理（实测走代理约 450 KB/s）。
- 已配 Docker Hub 加速：在 `.env` 里把 `JIANJI_IMAGE` 换成 `docker.io/kynnzhou/jianji:latest`，走自己已配的加速拉取。
- 用 GitHub 镜像仓库的加速地址：确认它能取到简记的镜像后，同样写进 `.env` 的 `JIANJI_IMAGE`。
- 都没有：默认地址也能装，只是第一次下载要等比较久；中断了就再执行一次 `docker compose up -d`，已经下完的层不用重下。

## 这版是怎么做出来的（维护者）

### 部署形态

后端只有一处判定「这台简记装在什么上面」：`backend/deploy_kind.py`。更新检查接口把它作为 `serverPlatform`
下发（`windows` / `fnos` / `docker` / `linux`），前端据此决定给哪一种升级方式。

判定顺序——先认声明，再看环境：

1. 环境变量 `JIANJI_DEPLOY` 声明了 `fnos` 或 `docker`，就用它。飞牛应用也跑在容器里，
   所以飞牛的 compose 必须声明 `fnos`，否则会被当成普通 Docker。
2. 没声明、但存在 `/.dockerenv`（在容器里）→ `docker`。自己写 `docker run` 的用户走这条。
3. 不在容器里 → 按操作系统：`windows`，其余一律 `linux`。

钉住它的测试：`backend/tests/test_deploy_kind.py`（判定逻辑）、`backend/tests/test_update_check.py`
（四种形态都原样下发）、`tests/release/image.test.ps1` 与 `fnos.test.ps1`（两个部署文件的声明、更新检查只许问 `deploy_kind`）。

### 发版时发生了什么

`release.yml` 的发版作业全部成功、Release 已发布之后，才调用 `image.yml`：

1. **Linux 上跑一遍后端全量测试**。不过就不往下走——发版时宁可不发镜像，也不发没在 Linux 上验过的。
2. **构建 x86 镜像**，用发给用户的 `deploy/docker-compose.yml` **原样启动**（只把镜像换成刚构建的这份）：
   确认容器以非 root 运行、注册、写笔记读回、不声明时也能认出 Docker、等到第一份自动备份产出。
3. **构建 ARM 镜像**（QEMU 模拟，较慢），起容器确认能启动。
4. **发布**：x86 + ARM 合在同一个标签下，推 `<版本号>` 与 `latest` 到 GitHub 镜像仓库与 Docker Hub
   （两样凭据都没配时静默跳过、只发 GitHub 镜像仓库，见 `image.yml` 文件头）。
5. **核对**：`tools/image-check.py` 确认版本标签下两种架构都在、`latest` 与版本标签是同一份、没有「构建证明」清单项
   （老版本 Docker 拉到它会报错，所以构建时关掉了）。

镜像作业自己红了不影响已经发布的 Release，由发版后验收（[验收](release.md#linux-镜像)）发现。

### 改了镜像相关的东西之后

先在 Actions 页面手动跑一次 `image` 流程（Run workflow）。演练**不发布任何东西**，只验证依赖装得上、
两种架构构建得出、容器起得来。后端测试还没在 Linux 上修绿时，可以勾「跳过 Linux 测试」先验证构建。

`image.yml` 的文件必须在默认分支上才能手动触发，所以演练之前流程文件要先推上去。

### 自检工具

- `tools/docker-smoke.py`：对一个正在运行的实例做冒烟——健康检查、首页与静态脚本、注册第一个账号、写笔记读回。
  不需要 Docker，只有标准库。
- `tools/image-check.py`：核对已发布的镜像。流水线用 `--via-docker`（已登录的构建机取清单）；
  发版后验收不带参数，**匿名**问镜像仓库——匿名都取得到，才算真的公开了。两种取法共用同一份判断。
  自检：`python tools/test-image-check.py`（只连本机假仓库，不出网）。
- 依赖有没有 ARM 版轮子：锁文件只有哈希没有文件名，看不出来。2026-12-13 对 PyPI 公开数据逐个核对过，
  35 个 Linux 上会装的依赖都有（9 个带二进制扩展的是 ARM 轮子，其余是纯 Python），ARM 构建不需要现场编译。
  换依赖版本后值得再核对一次。

### 已知边界

- **发布后 GitHub 镜像包默认是私有的**，第一次要在 GitHub 上手动改公开（一次性，见发版流程）。
- 国内直连 GitHub 镜像仓库很慢，见上文「国内网络」。没有提供离线镜像包。
- 镜像里的代码是明文的，和公开发布页上的飞牛安装包一样（那个包里本来就是源码）。
- `LICENSE` 是「保留所有权利」，所以镜像没有标注开源许可证。
