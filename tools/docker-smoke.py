# -*- coding: utf-8 -*-
"""镜像自检：对一个刚启动的简记实例走一遍最小闭环，只用标准库。

发版流程在构建出镜像后就地起一个容器并调用本脚本；本机装了 Docker 也可以手动跑。
只对**全新**实例使用（要注册第一个账号）。

用法：python tools/docker-smoke.py <实例地址> [--version 期望版本] [--health-only] [--wait 秒数]
  例：python tools/docker-smoke.py http://127.0.0.1:18080 --version 1.0.40

检查项：
  1 健康自检接口可用（给了 --version 就核对版本号一致）
  2 首页与静态脚本取得到（前端资源随镜像）
  3 注册第一个账号（即管理员）并登录
  4 同步写入一篇笔记，再读回，逐字一致
账号密码每次随机生成，只用于这一次自检。任一项失败即非零退出，并打印状态码与响应片段。
--health-only 只做第 1 项：给模拟运行的 ARM 镜像用（模拟环境起得慢，只验能启动）。
"""
import argparse
import json
import secrets
import sys
import time
import urllib.error
import urllib.request

# 不走环境里的代理：自检对象就在本机
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
UA = "jianji-image-smoke"


class SmokeError(Exception):
    pass


def call(base, method, path, body=None, headers=None, timeout=20):
    """返回 (状态码, 响应原始字节)。HTTP 4xx/5xx 也照常返回，由调用方判定。"""
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(base.rstrip("/") + path, data=data, method=method)
    req.add_header("User-Agent", UA)
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    try:
        with _opener.open(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def snippet(raw):
    return raw[:200].decode("utf-8", "replace").strip()


def expect_json(label, result, want_status=200):
    status, raw = result
    if status != want_status:
        raise SmokeError("%s：期望 HTTP %s，实际 HTTP %s，响应 %s" % (label, want_status, status, snippet(raw)))
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise SmokeError("%s：响应不是 JSON，收到 %s" % (label, snippet(raw)))


def wait_healthy(base, wait):
    deadline = time.time() + wait
    last = ""
    while time.time() < deadline:
        try:
            status, raw = call(base, "GET", "/api/health", timeout=5)
            if status == 200 and json.loads(raw.decode("utf-8")).get("ok"):
                return json.loads(raw.decode("utf-8"))
            last = "HTTP %s %s" % (status, snippet(raw))
        except Exception as exc:
            last = repr(exc)
        time.sleep(2)
    raise SmokeError("健康自检接口在 %s 秒内没有就绪：%s" % (wait, last))


def check_static(base):
    status, raw = call(base, "GET", "/")
    if status != 200 or b"<html" not in raw.lower():
        raise SmokeError("首页：期望 HTTP 200 且是 HTML，实际 HTTP %s，响应 %s" % (status, snippet(raw)))
    status, raw = call(base, "GET", "/shared.js")
    if status != 200 or len(raw) < 1000:
        raise SmokeError("静态脚本 /shared.js：期望 HTTP 200 且有内容，实际 HTTP %s，%d 字节" % (status, len(raw)))


def check_write_readback(base, token):
    headers = {"X-Auth-Token": token, "Content-Type": "application/json"}
    write = dict(headers, **{"X-Jianji-CSRF": "1"})
    # 笔记必须落在某个笔记本里：优先用账号自带的笔记本，没有就同步建一个
    status, raw = call(base, "GET", "/api/notes", headers=headers)
    nb = expect_json("读取笔记本", (status, raw))["notebooks"]
    stamp = int(time.time() * 1000)
    if not nb:
        body = {"upsertNotebooks": [{"id": "smoke-nb", "name": "自检", "createdAt": stamp}]}
        expect_json("新建笔记本", call(base, "POST", "/api/notes/sync", body, write))
        nb = [{"id": "smoke-nb"}]
    content = "镜像自检 %s\n\n这一篇由自检脚本创建，可以删除。" % secrets.token_hex(4)
    note = {"id": "smoke-note-" + secrets.token_hex(4), "title": "镜像自检", "content": content,
            "notebookId": nb[0]["id"], "tags": [], "pinned": False, "createdAt": stamp, "updatedAt": stamp}
    expect_json("写入笔记", call(base, "POST", "/api/notes/sync", {"upsertNotes": [note]}, write))
    got = expect_json("读回笔记", call(base, "GET", "/api/notes", headers=headers))["notes"]
    hit = next((n for n in got if n.get("id") == note["id"]), None)
    if not hit:
        raise SmokeError("读回笔记：没找到刚写入的那篇（共 %d 篇）" % len(got))
    if hit.get("content") != content:
        raise SmokeError("读回笔记：内容与写入的不一致——写入 %r，读回 %r" % (content[:60], str(hit.get("content"))[:60]))


def check_register_login(base):
    name = "smoke" + secrets.token_hex(4)
    password = "Smk-" + secrets.token_hex(8) + "-a1"
    json_headers = {"Content-Type": "application/json"}
    expect_json("注册第一个账号", call(base, "POST", "/api/auth/register", {"name": name, "pass": password}, json_headers))
    r = expect_json("登录", call(base, "POST", "/api/auth/login",
                                 {"name": name, "pass": password, "mode": "token"}, json_headers))
    token = r.get("token")
    if not token:
        raise SmokeError("登录：响应里没有会话令牌")
    if not (r.get("user") or {}).get("id"):
        raise SmokeError("登录：响应里没有用户信息")
    return token


def main():
    ap = argparse.ArgumentParser(description="简记镜像自检")
    ap.add_argument("base", help="实例地址，如 http://127.0.0.1:18080")
    ap.add_argument("--version", default="", help="期望的版本号（与 /api/health 的 appVersion 比对）")
    ap.add_argument("--health-only", action="store_true", help="只验健康自检接口")
    ap.add_argument("--wait", type=int, default=120, help="等实例就绪的秒数（默认 120）")
    args = ap.parse_args()

    try:
        health = wait_healthy(args.base, args.wait)
        if args.version and health.get("appVersion") != args.version:
            raise SmokeError("版本号：期望 %s，实际 %s" % (args.version, health.get("appVersion")))
        print("[PASS] 健康自检接口可用（版本 %s）" % health.get("appVersion"))
        if not args.health_only:
            check_static(args.base)
            print("[PASS] 首页与静态脚本取得到")
            token = check_register_login(args.base)
            print("[PASS] 注册第一个账号并登录")
            check_write_readback(args.base, token)
            print("[PASS] 写入一篇笔记并读回，内容一致")
        print("IMAGE_SMOKE_OK")
        return 0
    except SmokeError as exc:
        print("[FAIL] %s" % exc)
        print("IMAGE_SMOKE_FAILED")
        return 1
    except Exception as exc:  # 网络层异常等：同样算失败，带上类型名便于定位
        print("[FAIL] 自检中途出错：%r" % (exc,))
        print("IMAGE_SMOKE_FAILED")
        return 1


if __name__ == "__main__":
    sys.exit(main())
