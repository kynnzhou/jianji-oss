# -*- coding: utf-8 -*-
"""部署形态：这台简记装在什么上面——Windows / 飞牛 NAS / Docker 容器 / 其它。

「关于与更新」据此决定给哪一种升级方式：Windows 是安装包，飞牛是 FPK，Docker 是两条升级命令。
给错了的后果是「Linux 服务器上让管理员去下 Windows 安装包」。

判定顺序——先认声明，再看环境：
  1. 环境变量 JIANJI_DEPLOY 显式声明（fnos / docker）。飞牛应用也跑在容器里，
     靠它在「容器」里分出「飞牛」和「普通 Docker」；
  2. 没声明、但在容器里（存在 /.dockerenv）→ docker；
  3. 不在容器里 → 按操作系统：windows；其余一律按 linux。
"""
import os
import sys

CONTAINER_MARKER = "/.dockerenv"
DECLARED_KINDS = ("fnos", "docker")


def deploy_kind(platform, declared, in_container):
    """纯判断，不读环境（platform 传 sys.platform，declared 传 JIANJI_DEPLOY 的值）。"""
    declared = (declared or "").strip().lower()
    if declared in DECLARED_KINDS:
        return declared
    if in_container:
        return "docker"
    return "windows" if platform.startswith("win") else "linux"


def update_channel(kind, declared):
    """仅显式声明商店渠道的飞牛包由商店管理更新，其余沿用原更新流程。"""
    if kind == "fnos" and (declared or "").strip().lower() == "store":
        return "store"
    return None


def current_update_channel(kind):
    return update_channel(kind, os.environ.get("JIANJI_UPDATE_CHANNEL"))


def current():
    """读真实环境，给出当前这台的部署形态。"""
    return deploy_kind(sys.platform, os.environ.get("JIANJI_DEPLOY"), os.path.exists(CONTAINER_MARKER))
