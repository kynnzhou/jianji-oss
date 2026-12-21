# FROM 走 DaoCloud 镜像站 + pip 走清华源：fnOS 安装阶段在 NAS 现场构建镜像，
# 国内家宽直连 Docker Hub / PyPI 超时（2026-09-29 实测 docker pull 超时，
# 1.0.7-1.0.9 三版 FPK 均因此安装失败）。镜像站失效时优先排查这两行。
# 基础镜像按 digest pin（2026-10-11 OWASP 审计 #2：浮动 tag 可被镜像站/上游替换）。
# 升级基础镜像：用 docker.m.daocloud.io 匿名 token 取该 tag 现行
# Docker-Content-Digest 替换；digest 固定后不再自动吃安全更新，升级需主动换。
# 2026-11-01 取自 3.12-slim-bookworm 现行 manifest（Docker Hub 内容寻址同值）。
# 基础镜像与依赖源可由构建方覆盖：发版流水线在 GitHub 的构建机上直连 Docker Hub / PyPI 更快更稳
# （--build-arg BASE_IMAGE=python@sha256:<同一个 digest>）。不传就是下面的默认值——
# 飞牛安装时在 NAS 现场构建走默认值，行为不变。
ARG BASE_IMAGE=docker.m.daocloud.io/library/python@sha256:e697c81897302a4c4333bade000d98038fbb21eb064f8ee1fd42d02ebcd9d337
FROM ${BASE_IMAGE}

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    JIANJI_RUNTIME_DIR=/var/lib/jianji \
    JIANJI_DATA_DIR=/var/lib/jianji/data \
    JIANJI_CONFIG_PATH=/etc/jianji/config.yaml \
    NOTES_APP_DB=/var/lib/jianji/data.db \
    JIANJI_HOST=0.0.0.0 \
    JIANJI_PORT=8008

# 镜像信息（GitHub 与 Docker Hub 的镜像主页会显示；版本号与提交号由流水线传入）
ARG VERSION=dev
ARG REVISION=unknown
ARG BUILD_DATE=unknown
LABEL org.opencontainers.image.title="简记 JianJi" \
      org.opencontainers.image.description="局域网里跑的、全家可用的、AI 原生 Markdown 笔记" \
      org.opencontainers.image.source="https://github.com/kynnzhou/jianji-release" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.revision="${REVISION}" \
      org.opencontainers.image.created="${BUILD_DATE}"

WORKDIR /opt/jianji/backend

# R7 审计 D3-007/D8-004：安装期依赖走 hash 锁——requirements-locked.txt 含全部传递依赖的多平台哈希，
# NAS 现场构建时即使索引/镜像被污染，哈希不符即拒绝安装。
# 更新依赖流程：改 requirements-service.txt 后在仓库根目录重跑
#   uv pip compile --universal --generate-hashes --python-version 3.12 --no-strip-extras --output-file=backend/requirements-locked.txt backend/requirements-service.txt
# 必须 --universal（跨平台解析、保留环境标记）：pip-compile 在哪个平台编译就按哪个平台求值 marker，
# 在 Windows 上会把 pywin32 写成无条件依赖，这份 Linux 镜像 --require-hashes 直接装不上（2026-11-30 实测）。
COPY backend/requirements-locked.txt /tmp/requirements-locked.txt
# 依赖源同理可覆盖（--build-arg PIP_INDEX=https://pypi.org/simple）；哈希锁不受源影响。
ARG PIP_INDEX=https://pypi.tuna.tsinghua.edu.cn/simple
RUN python -m pip install -i ${PIP_INDEX} \
    --require-hashes --requirement /tmp/requirements-locked.txt \
    && rm -f /tmp/requirements-locked.txt

COPY backend/ /opt/jianji/backend/
COPY frontend/ /opt/jianji/frontend/
COPY VERSION /opt/jianji/VERSION
# 整实例备份工具随镜像分发（管理员的实例备份页面在进程内调用它）；本文件在开源仓独立维护，
# 私有开发仓 Dockerfile 增减 COPY 时这里要同步对齐。.dockerignore 为这三个文件留了 ! 例外。
COPY tools/instance_archive.py tools/instance_layout.py tools/instance_backup.py /opt/jianji/tools/
COPY LICENSE THIRD-PARTY-NOTICES.md /opt/jianji/
COPY licenses/ /opt/jianji/licenses/

RUN groupadd --gid 10001 jianji \
    && useradd --uid 10001 --gid 10001 --home-dir /nonexistent --shell /usr/sbin/nologin jianji \
    && mkdir -p /var/lib/jianji/data /etc/jianji \
    && chown -R 10001:10001 /var/lib/jianji /etc/jianji

USER 10001:10001

EXPOSE 8008

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
  CMD python -c "import json,os,urllib.request; r=urllib.request.urlopen('http://127.0.0.1:%s/api/health' % os.environ.get('JIANJI_PORT', '8008'),timeout=3); assert r.status == 200 and json.load(r).get('ok')" || exit 1

CMD ["python", "main.py"]
