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

# 修订号核对用的样本：架构清单 → 配置块 → 标签（digest = sha256:<内容摘要>，和真仓库一样按内容寻址）
import hashlib
EXP = "a" * 40  # 期望的修订号（标签指向的提交）


def digest_of(body):
    return "sha256:" + hashlib.sha256(body).hexdigest()


def config_blob(revision=None, version=VERSION):
    labels = {}
    if revision:
        labels["org.opencontainers.image.revision"] = revision
    if version:
        labels["org.opencontainers.image.version"] = version
    return json.dumps({"architecture": "amd64", "config": {"Labels": labels}}).encode("utf-8")


def arch_manifest(config):
    return json.dumps({"schemaVersion": 2, "mediaType": "application/vnd.oci.image.manifest.v1+json",
                       "config": {"mediaType": "application/vnd.oci.image.config.v1+json", "digest": digest_of(config)},
                       "layers": []}).encode("utf-8")


def index_of(*manifest_digests):
    archs = ["amd64", "arm64"]
    return json.dumps({"schemaVersion": 2, "manifests": [
        {"platform": {"os": "linux", "architecture": archs[i]}, "digest": d}
        for i, d in enumerate(manifest_digests)]}).encode("utf-8")


CFG_OK, CFG_OLD, CFG_NONE = config_blob(EXP), config_blob("b" * 40), json.dumps({"architecture": "amd64", "config": {}}).encode("utf-8")
CFG_GONE = config_blob("c" * 40)  # 清单引用了它，但仓库里不提供（取不到配置块）
MAN_OK, MAN_OLD, MAN_NONE, MAN_GONE = arch_manifest(CFG_OK), arch_manifest(CFG_OLD), arch_manifest(CFG_NONE), arch_manifest(CFG_GONE)
# 仓库名 → (版本标签与 latest 的清单, 可取的架构清单, 可取的配置块)
REVISION_REPOS = {
    "rev": (index_of(digest_of(MAN_OK), digest_of(MAN_OK)), [MAN_OK], [CFG_OK]),
    "rev-old": (index_of(digest_of(MAN_OK), digest_of(MAN_OLD)), [MAN_OK, MAN_OLD], [CFG_OK, CFG_OLD]),
    "rev-none": (index_of(digest_of(MAN_NONE), digest_of(MAN_NONE)), [MAN_NONE], [CFG_NONE]),
    "rev-broken": (index_of(digest_of(MAN_GONE), digest_of(MAN_GONE)), [MAN_GONE], []),
}
LABELS_OK = {"org.opencontainers.image.revision": EXP, "org.opencontainers.image.version": VERSION}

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

# 修订号核对（纯判断）：补发后版本号没变，靠它确认镜像是这次提交构建的
judge = image_check.revision_problems
check(judge({"linux/amd64": LABELS_OK, "linux/arm64": LABELS_OK}, EXP, VERSION) == [],
      "修订号：两个架构都是这次提交 → 没有问题")
got = judge({"linux/amd64": LABELS_OK,
             "linux/arm64": dict(LABELS_OK, **{"org.opencontainers.image.revision": "b" * 40})}, EXP, VERSION)
check(got == ["linux/arm64 的镜像修订号是 bbbbbbb，不是 aaaaaaa（镜像不是这次提交构建的）"],
      "修订号：ARM 是别的提交构建的 → 只报 ARM\n  " + "\n  ".join(got))
got = judge({"linux/amd64": {}}, EXP, VERSION)
check(got == ["linux/amd64 的镜像修订号是 （没有），不是 aaaaaaa（镜像不是这次提交构建的）",
               "linux/amd64 的镜像版本标签是 （没有），不是 %s" % VERSION,
               "linux/arm64 的镜像标签取不到"],
      "修订号：缺一个架构、另一个没写标签 → 各报一条\n  " + "\n  ".join(got))
got = judge({"linux/amd64": dict(LABELS_OK, **{"org.opencontainers.image.version": "0.0.1"}),
             "linux/arm64": LABELS_OK}, EXP, VERSION)
check(got == ["linux/amd64 的镜像版本标签是 0.0.1，不是 %s" % VERSION], "修订号：版本标签不对 → 报出")
check(judge({"linux/amd64": dict(LABELS_OK, **{"org.opencontainers.image.version": "whatever"}),
             "linux/arm64": LABELS_OK}, EXP) == [], "修订号：不给 version 就不看版本标签")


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

    def _challenge(self):
        port = self.server.server_address[1]
        self._send(401, b'{"errors":[{"code":"UNAUTHORIZED","message":"authentication required"}]}',
                   [("WWW-Authenticate",
                     'Bearer realm="http://127.0.0.1:%d/token",service="fake.io",scope="repository:team/good:pull"' % port)])

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path
        if path == "/token":
            FakeRegistry.seen["token"] += 1
            self._send(200, b'{"token": "fake-anonymous-token"}')
            return
        # 修订号核对的样本仓库：/v2/team/<仓库>/manifests/<标签或摘要>、/blobs/<摘要>
        parts = path.split("/")
        if len(parts) == 6 and parts[2] == "team" and parts[3] in REVISION_REPOS:
            if self.headers.get("Authorization") != "Bearer fake-anonymous-token":
                self._challenge()
                return
            FakeRegistry.seen["authorized"] += 1
            idx, manifests, blobs = REVISION_REPOS[parts[3]]
            kind, ref = parts[4], urllib.parse.unquote(parts[5])
            pool = manifests if kind == "manifests" else blobs
            body = next((b for b in pool if digest_of(b) == ref), None)
            if kind == "manifests" and ref in (VERSION, "latest"):
                body = idx
            if body is None:
                self._send(404, b'{"errors":[{"code":"MANIFEST_UNKNOWN","message":"manifest unknown"}]}')
                return
            self._send(200, body)
            return
        if path.startswith("/v2/team/good/manifests/"):
            if self.headers.get("Authorization") != "Bearer fake-anonymous-token":
                self._challenge()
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

    # 4 换路的分寸（2026-12-21 真跑时抓到：代理那一路一阵一阵地被掐断，一失败就换直连，而直连在本机永远不通）
    PROXY, DIRECT = object(), object()

    class Clock:
        def __init__(self, step):
            self.now, self.step = 0.0, step

        def __call__(self):
            self.now += self.step
            return self.now

    def routed(flaky, clock):
        calls, out, slept = [], [], []

        def fn(*args):
            route = "代理" if args[-1] is PROXY else "直连"
            calls.append(route)
            return flaky(route, calls.count(route))

        try:
            return image_check.routed_call(fn, ("a",), PROXY, DIRECT, out=out.append, sleep=slept.append, clock=clock), calls, out, slept
        except image_check.CheckError as err:
            return "抛出：" + str(err), calls, out, slept

    def cut(message, refused=False):
        def fail(route, n):
            raise image_check.CheckError(message, refused=refused)
        return fail

    def flaky_first(count):
        """代理那一路前 count 次被掐断，之后（以及直连）都成功。"""
        def go(route, n):
            if route == "代理" and n <= count:
                raise image_check.CheckError("连不上 registry（SSL EOF）")
            return "取到"
        return go

    def on_direct_only(failure):
        """代理那一路每次都抛 failure，直连成功。"""
        def go(route, n):
            if route == "代理":
                raise failure
            return "取到"
        return go

    res, calls, out, slept = routed(flaky_first(2), Clock(1))
    check(res == "取到" and calls == ["代理"] * 3 and slept == [2, 2] and out == [],
          "代理那一路被掐断两次 → 还在代理上重试到成功，不换路、不打「代理不通」")
    # 时钟每走一次 23 秒：第一次失败后过了 23 秒（<45）再试一次，再失败已 46 秒 → 换路
    res, calls, out, slept = routed(on_direct_only(image_check.CheckError("连不上 registry（SSL EOF）")), Clock(23))
    check(res == "取到" and calls == ["代理"] * 2 + ["直连"] and slept == [2]
          and out == ["代理不通，改直连再试：连不上 registry（SSL EOF）"],
          "代理那一路一直被掐断 → 重试到时间预算（%d 秒）用完才换直连，并说明原因\n  %s" % (
              image_check.PROXY_BUDGET, " / ".join(out)))
    # 时钟每走一次 30 秒：干等 30 秒超时后预算还剩一点 → 再试一次；再超时就超预算了 → 换路（不无限等）
    res, calls, out, slept = routed(on_direct_only(image_check.CheckError("连不上 registry（超时）")), Clock(30))
    check(res == "取到" and calls == ["代理"] * 2 + ["直连"] and slept == [2],
          "代理那一路干等到超时 → 预算内再试一次就换路，不无限等")
    res, calls, out, slept = routed(cut("镜像仓库回 HTTP 404"), Clock(1))
    check(res.startswith("抛出：镜像仓库回 HTTP 404") and calls == ["代理"] and out == [],
          "不是「连不上」的错（仓库明明白白回了 404）→ 原样抛出，不换路也不重试")
    res, calls, out, slept = routed(on_direct_only(image_check.CheckError("连不上 registry（[WinError 10061] 积极拒绝）", refused=True)), Clock(1))
    check(res == "取到" and calls == ["代理", "直连"] and slept == [] and len(out) == 1,
          "连接被拒（配了的代理没开）→ 不重试、不白等预算，马上换直连")
    try:
        image_check._http(opener, "http://127.0.0.1:1/", {})
        got = None
    except image_check.CheckError as err:
        got = err
    check(got is not None and got.refused and "连不上 127.0.0.1:1" in str(got),
          "端口上没人听 → 报「连不上」并标成「被拒」（实际：%s）" % (str(got) + "，refused=%s" % got.refused if got else "没报错"))

    # 5 修订号核对：取标签的三步 + 整体判断 + 命令行
    got = image_check.labels_anonymous(FAKE + "team/rev", digest_of(MAN_OK), opener)
    check(got == LABELS_OK, "镜像标签：架构清单 → 配置块 → 标签，取到了")
    got = image_check.labels_anonymous(FAKE + "team/rev-none", digest_of(MAN_NONE), opener)
    check(got == {}, "镜像标签：镜像没写标签 → 空字典，不算错")
    try:
        image_check.labels_anonymous(FAKE + "team/rev", "sha256:" + "0" * 64, opener)
        got = ""
    except image_check.CheckError as err:
        got = str(err)
    check("取不到架构清单" in got and "HTTP 404" in got, "镜像标签：摘要不对 → 报「取不到架构清单」（实际：%s）" % got)

    def anon_fetch(image, tag):
        return image_check.fetch_anonymous(image, tag, opener)

    def anon_labels(image, digest):
        return image_check.labels_anonymous(image, digest, opener)

    got, found, _ = image_check.check_image(FAKE + "team/rev", VERSION, anon_fetch, anon_labels, EXP)
    check(got == [] and found == ["linux/amd64", "linux/arm64"], "修订号核对：合格镜像 → 通过")
    got, _, _ = image_check.check_image(FAKE + "team/rev-old", VERSION, anon_fetch, anon_labels, EXP)
    check(got == ["linux/arm64 的镜像修订号是 bbbbbbb，不是 aaaaaaa（镜像不是这次提交构建的）"],
          "修订号核对：ARM 是旧提交构建的 → 不通过\n  " + "\n  ".join(got))
    got, _, _ = image_check.check_image(FAKE + "team/rev-old", VERSION, anon_fetch, anon_labels)
    check(got == [], "不带修订号要求时：同一个镜像照旧通过（原有行为不变）")
    got, _, _ = image_check.check_image(FAKE + "team/rev-broken", VERSION, anon_fetch, anon_labels, EXP)
    check(len(got) == 2 and all("取不到配置块" in g for g in got),
          "修订号核对：配置块取不到 → 如实报出，不当成合格\n  " + "\n  ".join(got))
    rc, out = cli("--version", VERSION, "--image", FAKE + "team/rev", "--expect-revision", EXP)
    check(rc == 0 and "修订号 aaaaaaa" in out and "IMAGE_CHECK_OK" in out,
          "命令行：带 --expect-revision 的合格镜像 → 通过并写明修订号\n" + out.strip())
    rc, out = cli("--version", VERSION, "--image", FAKE + "team/rev-old", "--expect-revision", EXP)
    check(rc == 1 and "不是 aaaaaaa" in out and "IMAGE_CHECK_FAILED" in out,
          "命令行：修订号不对 → 不通过\n" + out.strip())
    rc, out = cli("--version", VERSION, "--image", FAKE + "team/rev", "--expect-revision", "abc")
    check(rc == 2 and "40" in out, "命令行：修订号不是 40 位 → 直接拒绝")
    rc, out = cli("--version", VERSION, "--image", FAKE + "team/rev", "--via-docker", "--expect-revision", EXP)
    check(rc == 2 and "匿名" in out, "命令行：--expect-revision 不能配 --via-docker → 直接拒绝")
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
