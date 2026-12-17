# -*- coding: utf-8 -*-
"""tools/image-check.py 的自检：判断逻辑、匿名取清单（含取令牌的一来一回）、docker 取清单三条路径都走一遍，
每条都配一个「不合格的样本」，确认它真的会报出来。只连本机起的假仓库，不出网、不需要 docker。
用法：python tools/test-image-check.py"""
import http.server
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import urllib.parse
import urllib.request

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
VERSION = "1.0.41"
problems = []


def check(ok, what):
    print("%-4s %s" % ("OK" if ok else "FAIL", what))
    if not ok:
        problems.append(what)


_spec = importlib.util.spec_from_file_location("image_check", os.path.join(HERE, "image-check.py"))
image_check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(image_check)


def index(*archs, extra=()):
    return json.dumps({"schemaVersion": 2, "manifests": [
        {"platform": {"os": "linux", "architecture": a}} for a in archs] + list(extra)}).encode("utf-8")


# 「构建证明」清单项在清单里长这样——系统与架构都是 unknown
STRAY = {"platform": {"os": "unknown", "architecture": "unknown"},
         "annotations": {"vnd.docker.reference.type": "attestation-manifest"}}
GOOD = index("amd64", "arm64")

# 1 纯判断
judge = image_check.manifest_problems
check(judge(GOOD, GOOD, VERSION) == [], "合格样本：两种架构都在、latest 同一份 → 没有问题")
for name, version_raw, latest_raw, want in (
        ("只有 x86", index("amd64"), index("amd64"), "里没有 linux/arm64"),
        ("只有 ARM", index("arm64"), index("arm64"), "里没有 linux/amd64"),
        ("带构建证明清单项", index("amd64", "arm64", extra=[STRAY]), GOOD, "计划外的清单项"),
        ("单架构镜像（不是清单）", b'{"schemaVersion": 2, "layers": []}', GOOD, "不是「多架构清单」"),
        ("latest 指向别的版本", GOOD, GOOD + b" ", "latest 与版本标签 %s 不是同一份" % VERSION),
        ("清单不是 JSON", b"<html>", GOOD, "不是合法的 JSON")):
    got = judge(version_raw, latest_raw, VERSION)
    check(got and any(want in g for g in got), "%s → 报「%s」" % (name, want))

# 本地 manifest 文件入口与内存中的纯判断使用同一套规则。
with tempfile.TemporaryDirectory(prefix="jianji-manifest-check-") as local:
    version_path = os.path.join(local, "version.json")
    latest_path = os.path.join(local, "latest.json")
    with open(version_path, "wb") as handle:
        handle.write(GOOD)
    with open(latest_path, "wb") as handle:
        handle.write(GOOD)
    rc = subprocess.run([sys.executable, "-X", "utf8", os.path.join(HERE, "image-check.py"),
                         "--version", VERSION, "--version-manifest", version_path,
                         "--latest-manifest", latest_path], capture_output=True, timeout=60)
    out = (rc.stdout + rc.stderr).decode("utf-8", "replace")
    check(rc.returncode == 0 and "IMAGE_CHECK_OK" in out and "linux/amd64" in out and "linux/arm64" in out,
          "本地 manifest 文件入口 → 通过\n" + out.strip())



# 2 匿名取清单：本机起一个假镜像仓库
class FakeRegistry(http.server.BaseHTTPRequestHandler):
    seen = {"token": 0, "authorized": 0}

    def log_message(self, *args):
        pass

    def _send(self, status, body, headers=()):
        self.send_response(status)
        for key, value in headers:
            self.send_header(key, value)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path
        if path == "/token":
            FakeRegistry.seen["token"] += 1
            self._send(200, b'{"token": "fake-anonymous-token"}')
        elif path.startswith("/v2/team/good/manifests/"):
            if self.headers.get("Authorization") != "Bearer fake-anonymous-token":
                port = self.server.server_address[1]
                self._send(401, b'{"errors":[{"code":"UNAUTHORIZED","message":"authentication required"}]}',
                           [("WWW-Authenticate",
                             'Bearer realm="http://127.0.0.1:%d/token",service="fake.io",scope="repository:team/good:pull"' % port)])
                return
            FakeRegistry.seen["authorized"] += 1
            self._send(200, GOOD, [("Docker-Content-Digest", image_check.fingerprint(GOOD))])
        elif path.startswith("/v2/team/old/manifests/"):
            self._send(200, index("amd64"))
        elif path.startswith("/v2/team/private/manifests/"):
            self._send(401, b'{"errors":[{"code":"DENIED","message":"requested access to the resource is denied"}]}')
        else:
            self._send(404, b'{"errors":[{"code":"MANIFEST_UNKNOWN","message":"manifest unknown"}]}')


server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeRegistry)
threading.Thread(target=server.serve_forever, daemon=True).start()
PORT = server.server_address[1]
FAKE = "http://127.0.0.1:%d/" % PORT
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
try:
    body, declared = image_check.fetch_anonymous(FAKE + "team/good", VERSION, opener)
    check(body == GOOD and declared == image_check.fingerprint(GOOD) and FakeRegistry.seen["authorized"] == 1
          and FakeRegistry.seen["token"] == 1, "公开镜像：先被要求登录 → 取匿名令牌 → 带着令牌取到清单")
    for name, image, want in (("不是公开的", "team/private", "匿名取不到"), ("没有这个镜像", "team/missing", "没有这个镜像或标签")):
        try:
            image_check.fetch_anonymous(FAKE + image, VERSION, opener)
            got = ""
        except image_check.CheckError as err:
            got = str(err)
        check(want in got, "%s → 报「%s」（实际：%s）" % (name, want, got))

    # 3 命令行整体：公开的通过，另外两个各自报出原因
    def cli(*args):
        r = subprocess.run([sys.executable, "-X", "utf8", os.path.join(HERE, "image-check.py"), "--direct"] + list(args),
                           capture_output=True, timeout=60)
        return r.returncode, (r.stdout + r.stderr).decode("utf-8", "replace")

    rc, out = cli("--version", VERSION, "--image", FAKE + "team/good")
    check(rc == 0 and "IMAGE_CHECK_OK" in out and "[PASS]" in out, "命令行：合格镜像 → 通过\n" + out.strip())
    rc, out = cli("--version", VERSION, "--image", FAKE + "team/old", "--image", FAKE + "team/private",
                  "--image", FAKE + "team/good")
    check(rc == 1 and "IMAGE_CHECK_FAILED" in out and "里没有 linux/arm64" in out and "匿名取不到" in out,
          "命令行：三个镜像一个合格两个不合格 → 整体不通过，逐个报出原因\n" + out.strip())
    rc, out = cli("--version", VERSION + "-beta", "--image", FAKE + "team/good")
    check(rc == 2 and "X.Y.Z" in out, "版本号格式不对 → 直接拒绝")

    # 系统代理配着却连不上（端口上没人听）：不该就此失败，改直连再试一次
    dead = dict(os.environ, http_proxy="http://127.0.0.1:1", https_proxy="http://127.0.0.1:1", no_proxy="")
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "all_proxy", "ALL_PROXY"):
        dead.pop(key, None)
    r = subprocess.run([sys.executable, "-X", "utf8", os.path.join(HERE, "image-check.py"),
                        "--version", VERSION, "--image", FAKE + "team/good"], env=dead, capture_output=True, timeout=60)
    out = (r.stdout + r.stderr).decode("utf-8", "replace")
    check(r.returncode == 0 and "改直连再试" in out and "IMAGE_CHECK_OK" in out,
          "代理配着却连不上 → 自动改直连，照样取到并说明\n" + out.strip())
finally:
    server.shutdown()
    server.server_close()

# 仓库关了：连不上要如实报出，不能当成通过
try:
    image_check.fetch_anonymous(FAKE + "team/good", VERSION, opener)
    got = ""
except image_check.CheckError as err:
    got = str(err)
check("连不上" in got, "仓库连不上 → 报「连不上」（实际：%s）" % got)

# 4 docker 取清单：用一个按参数回放清单的替身代替 docker
work = tempfile.mkdtemp(prefix="jianji-image-check-")
fake_docker = os.path.join(work, "fake-docker.py")
with open(fake_docker, "w", encoding="utf-8", newline="\n") as f:
    f.write("import json, sys\n"
            "image, _, tag = sys.argv[1].rpartition(':')\n"
            "if 'gone' in image:\n"
            "    sys.stderr.write('failed to fetch oauth token: unexpected status')\n"
            "    sys.exit(1)\n"
            "arch = ['amd64'] if 'old' in image and tag == 'latest' else ['amd64', 'arm64']\n"
            "sys.stdout.buffer.write(json.dumps({'mediaType': 'application/vnd.oci.image.index.v1+json', 'manifests': "
            "[{'platform': {'os': 'linux', 'architecture': a}} for a in arch]}).encode())\n")
image_check.DOCKER = [sys.executable, "-X", "utf8", fake_docker]
got, found, media = image_check.check_image("ghcr.io/team/good", VERSION, image_check.fetch_docker)
check(got == [] and found == ["linux/amd64", "linux/arm64"] and media.endswith("image.index.v1+json"),
      "docker 取清单：合格的镜像 → 通过（架构：%s；清单格式：%s）" % (found, media))
got, _, _ = image_check.check_image("ghcr.io/team/old", VERSION, image_check.fetch_docker)
check(any("latest 与版本标签" in g for g in got), "docker 取清单：latest 指向别的版本 → 报出\n  " + "\n  ".join(got))
got, _, _ = image_check.check_image("ghcr.io/team/gone", VERSION, image_check.fetch_docker)
check(len(got) == 1 and got[0].startswith("取不到清单") and "unexpected status" in got[0],
      "docker 取清单：docker 报错 → 原因带出来\n  " + "\n  ".join(got))
os.remove(fake_docker)
os.rmdir(work)

print("IMAGE_CHECK_SELFTEST_OK" if not problems else "IMAGE_CHECK_SELFTEST_PROBLEMS: %d" % len(problems))
sys.exit(0 if not problems else 1)
