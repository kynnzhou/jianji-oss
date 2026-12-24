# -*- coding: utf-8 -*-
"""明文 HTTP 暴露提示的判断——纯函数，不碰请求对象，便于无环境测试。

目的：用户从公网、未经加密（明文 HTTP）打开简记时提醒一句：登录密码和笔记内容在途中可能被看到。
三个条件**同时成立**才提示，缺一个都不提示，把误报压到最低：
  1. 这一次请求不是 HTTPS（经已登记的反向代理时看 X-Forwarded-Proto）；
  2. 访问地址（Host）像公网地址：公网域名或公网 IP；
  3. 客户端来源也像来自公网。
所以下面这些一律不提示：本机（localhost / 127.0.0.1）、局域网（192.168.x.x、nas、*.lan）、
经反向代理或内网隧道进来的（来源是代理或私网地址）、Tailscale 这类共享地址段（100.64.0.0/10）。
已知会误报的情形：内网机器直接分到公网 IP 的网络（少数校园网 / 企业网）——界面上的提示要能手动关掉。
"""
from __future__ import annotations

import ipaddress

# 这些名字（以及以它们结尾的域名）一律当作内网 / 保留名称，不算公网地址
_PRIVATE_NAME_SUFFIXES = (
    "localhost", "local", "lan", "home", "home.arpa", "internal", "intranet", "private", "corp",
    "test", "invalid", "example", "onion",
)


def split_host(host_header: str) -> str:
    """Host 头 → 主机名或 IP 字面量。去端口；IPv6 的 [::1]:8000 取方括号里的；裸 IPv6 原样返回。"""
    value = str(host_header or "").strip()
    if not value:
        return ""
    if value.startswith("["):
        return value[1:value.index("]")] if "]" in value else ""
    if value.count(":") == 1:  # 主机名:端口；不带端口的裸 IPv6 有多个冒号
        return value.split(":", 1)[0]
    return value


def ip_is_public(value: str) -> bool:
    """IP 是否公网可达。私网、回环、链路本地、共享地址段（Tailscale）、ULA、保留段都算「不是」；
    不是 IP 字面量时也返回 False（拿不准就不提示）。"""
    try:
        addr = ipaddress.ip_address(str(value or "").strip().strip("[]"))
    except ValueError:
        return False
    mapped = getattr(addr, "ipv4_mapped", None)  # ::ffff:192.168.0.1 这种 IPv4 映射地址按里面的 IPv4 判
    target = mapped or addr
    # is_global 对组播地址放行（它只排除私网与保留段），组播 / 保留 / 未指定地址都不该当成公网来源
    return target.is_global and not (target.is_multicast or target.is_reserved or target.is_unspecified)


def host_is_public(host_header: str) -> bool:
    """访问地址是否像公网地址：公网 IP 算；域名里只有带点的、且不是内网 / 保留后缀的才算。"""
    host = split_host(host_header).lower().rstrip(".")
    if not host:
        return False
    try:
        return ipaddress.ip_address(host).is_global
    except ValueError:
        pass
    if "." not in host:  # nas、jianji 这类单段内网名
        return False
    return not any(host == suffix or host.endswith("." + suffix) for suffix in _PRIVATE_NAME_SUFFIXES)


def plain_http_exposure(scheme: str, host_header: str, client: str) -> bool:
    """这次访问是否「从公网、明文进来」。

    scheme 取用户实际用到的那一跳（经已登记的可信反向代理时是 X-Forwarded-Proto，否则是直连协议）；
    client 取真实客户端地址（可信反向代理取 X-Forwarded-For 末元素，否则是直连来源）。
    """
    if str(scheme or "").strip().lower() == "https":
        return False
    return host_is_public(host_header) and ip_is_public(client)


# 三种访问状态（设置页「访问加密」一节如实显示；前端按这三个值分支）
STATE_HTTPS = "https"  # 已加密
STATE_LAN = "lan"      # 未加密，但不出内网：本机、局域网、Tailscale 这类加密组网
STATE_PLAIN = "plain"  # 公网地址 + 未加密——要提醒的那种


def access_state(scheme: str, host_header: str, client: str) -> str:
    """这次访问属于三种状态里的哪一种。plain 一定同时意味着 plain_http_exposure 为真（同一个判定），
    提醒条与设置页因此不会互相打架。"""
    if plain_http_exposure(scheme, host_header, client):
        return STATE_PLAIN
    return STATE_HTTPS if str(scheme or "").strip().lower() == "https" else STATE_LAN


def split_port(host_header: str) -> str:
    """Host 头 → 端口字符串（没有就返回空串）。[::1]:8008 → 8008；localhost:8008 → 8008；
    不带端口的裸 IPv6（多个冒号、没有方括号）不算带端口。"""
    value = str(host_header or "").strip()
    if value.startswith("["):
        return value.split("]", 1)[1][1:] if "]:" in value else ""
    return value.rsplit(":", 1)[1] if value.count(":") == 1 else ""


def candidate_addresses(ips, scheme: str, port: str) -> list[str]:
    """把探测到的本机地址拼成手机能直接用的地址列表（「手机上用」卡片用）。

    ips 的第一项是默认出口网卡上的地址（最可能是手机能连上的那个），保持排第一；其余按
    「192.168 → 10 → 172.16~31 → 其它」排——Docker 默认网段也在 172.16~31 里，而手机连不上
    容器内部地址，所以这一档往后放。回环、链路本地、组播、认不出的值与手机连不上的虚拟网卡地址
    （见 _usable_lan）一律不要。
    """
    seen, out = set(), []
    for raw in ips:
        try:
            addr = ipaddress.IPv4Address(str(raw or "").strip().strip("[]"))
        except ValueError:
            continue
        if str(addr) in seen or not _usable_lan(addr):
            continue
        seen.add(str(addr))
        out.append(addr)
    head, rest = out[:1], sorted(out[1:], key=_lan_rank)
    port_part = ":" + port if port else ""
    return [f"{scheme}://{addr}{port_part}" for addr in head + rest]


def _usable_lan(addr) -> bool:
    """这个本机地址值不值得给手机当「服务器地址」候选。
    回环、链路本地、组播、保留段一律不要；「不算公网」的段里只留手机真可能和它在同一网段的几类：
    家里 / 办公室路由器分的（10 / 172.16~31 / 192.168）与 Tailscale 这类组网工具分的（100.64~127）。
    其余私网段——基准测试段 198.18~19（Clash 等代理的 TUN 虚拟网卡常用它）、文档示例段等——手机连不上。
    公网地址保留：服务器直接挂在公网 IP 上时手机也能连。"""
    if (addr.is_loopback or addr.is_link_local or addr.is_multicast or addr.is_unspecified
            or addr.is_reserved):
        return False
    if not addr.is_private:
        return True
    o = int(addr).to_bytes(4, "big")
    return (o[0] == 10 or (o[0] == 172 and 16 <= o[1] <= 31) or (o[0] == 192 and o[1] == 168)
            or (o[0] == 100 and 64 <= o[1] <= 127))


def _lan_rank(addr) -> tuple:
    octets = int(addr).to_bytes(4, "big")
    if octets[0] == 192 and octets[1] == 168:
        group = 0
    elif octets[0] == 10:
        group = 1
    elif octets[0] == 172 and 16 <= octets[1] <= 31:
        group = 2
    else:
        group = 3
    return group, str(addr)
