# Linux 部署（Docker）

简记通过 Docker Compose 在 Linux 服务器、NAS 或其他 Docker 主机上运行。官方镜像支持 `amd64` 与 `arm64`。

镜像默认地址为 `ghcr.io/kynnzhou/jianji:latest`。部署文件为 [`deploy/docker-compose.yml`](../deploy/docker-compose.yml)。

## 首次安装

准备已安装 Docker Engine 和 Docker Compose 插件的主机，在服务器上执行：

```bash
mkdir -p ~/jianji && cd ~/jianji
curl -fsSLO https://cdn.jsdelivr.net/gh/kynnzhou/jianji-release@main/deploy/docker-compose.yml
docker compose up -d
```

首次启动会下载镜像。随后打开 `http://服务器地址:8008`，创建首个账号；首个账号为管理员。

## 升级

在保存 `docker-compose.yml` 的目录执行：

```bash
docker compose pull
docker compose up -d
```

服务将在更新期间短暂中断。笔记、附件和配置保存在 Docker 卷中。Compose 配置每天自动备份一次，并在首次启动后先生成一份备份；最近 14 份保存在配置卷的 `backup` 目录。

复制备份到当前目录：

```bash
docker cp jianji-backup:/etc/jianji/backup ./jianji-backup
```

定期将副本保存到主机以外的位置，并在升级前确认备份可用。

## 自定义端口或镜像地址

- **端口：** 修改部署文件 `ports` 中冒号前的主机端口，例如 `9000:8008`，再运行 `docker compose up -d`。容器端口 `8008` 保持不变。
- **镜像：** 在 Compose 文件同目录创建 `.env`，添加 `JIANJI_IMAGE=镜像地址`。此设置会同时用于主服务和备份容器。

Docker Hub 或其他镜像加速服务的可用性取决于网络与服务商设置。替换镜像地址前，请确认镜像来源可信且标签与本项目版本相符。

## 从源码构建

需要 Docker BuildKit 和 Python 依赖源。仓库根目录执行：

```bash
docker build -t jianji:local .
```

如需指定基础镜像或 Python 包索引，可传入 `BASE_IMAGE` 与 `PIP_INDEX` 构建参数。服务容器以非 root 用户运行，数据放在持久卷中。

部署形态自动检测与更新界面行为见服务端测试和 `backend/deploy_kind.py`。
