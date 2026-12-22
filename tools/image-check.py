# -*- coding: utf-8 -*-
"""镜像自检：发版流水线刚推完时跑一次，发版后验收再跑一次，两处用同一套判断。

判断三件事——版本标签下 x86 与 ARM 两种架构都在；latest 与版本标签是同一份；没有「构建证明」清单项
（老版本 Docker 拉到它会报错，构建时已关掉，这里兜底核对）。

清单怎么取，两种：
  --via-docker   问本机的 docker（发版流水线用：那台机器刚推完、已登录）
  默认            不用 docker，匿名问镜像仓库（发版后验收用：匿名都取得到，才算真的公开了）
                 按系统代理设置走；代理配着却连不上就自动改直连再试一次

用法：
  python tools/image-check.py --version 1.0.41 --image ghcr.io/kynnzhou/jianji
  python tools/image-check.py --version 1.0.41 --image ghcr.io/kynnzhou/jianji --via-docker
  python tools/image-check.py --version 1.0.50 --image docker.io/kynnzhou/jianji --expect-revision <40 位提交号>
    （再核一遍每个架构镜像的修订号：补发后版本号没变，只有它能说明镜像是这次提交构建的；只支持匿名方式）
退出码：0 全部通过；1 有问题（逐条列出）；2 参数不对。最后一行是 IMAGE_CHECK_OK 或 IMAGE_CHECK_FAILED。
自检：python tools/test-image-check.py（运行时带 -X utf8，中文输出才不乱码）
"""
import argparse
import hashlib
import http.client
import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

WANT_PLATFORMS = ("linux/amd64", "linux/arm64")
ACCEPT = ", ".join((
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
))
DOCKER = ["docker", "buildx", "imagetools", "inspect"]


class CheckError(Exception):
    """取不到清单。内容是一句给维护者看的说明，不含令牌。
    refused = 连接被拒（配了的代理没开时就是这样，换路时不必重试）。"""

    def __init__(self, message, refused=False):
        super().__init__(message)
        self.refused = refused


def _platform(item):
    platform = item.get("platform") if isinstance(item, dict) else None
    platform = platform if isinstance(platform, dict) else {}
    return "%s/%s" % (platform.get("os"), platform.get("architecture"))


def fingerprint(raw):
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def platforms_in(raw):
    """清单里列了哪些「系统/架构」（给汇报用）。"""
    try:
        items = json.loads(raw).get("manifests")
    except (ValueError, AttributeError):
        return []
    return sorted({_platform(i) for i in items if isinstance(i, dict)})


def media_type_in(raw):
    """清单自报的格式（OCI 或 Docker 两套；汇报用——老版本 Docker 只认 Docker 那套）。"""
    try:
        return str(json.loads(raw).get("mediaType") or "")
    except (ValueError, AttributeError):
        return ""


def manifest_problems(version_raw, latest_raw, version):
    """纯判断：版本标签与 latest 两份清单 → 问题列表（空列表 = 合格）。不联网，单独可测。"""
    try:
        index = json.loads(version_raw)
    except ValueError:
        return ["版本标签 %s 的清单不是合法的 JSON" % version]
    problems = []
    if not isinstance(index, dict) or not isinstance(index.get("manifests"), list):
        problems.append("版本标签 %s 不是「多架构清单」——两种架构没有合在同一个标签下" % version)
    else:
        found = platforms_in(version_raw)
        for want in WANT_PLATFORMS:
            if want not in found:
                problems.append("版本标签 %s 里没有 %s（清单里：%s）" % (version, want, ", ".join(found) or "没有架构"))
        stray = [p for p in found if p not in WANT_PLATFORMS]
        if stray:
            problems.append("版本标签 %s 里有计划外的清单项（%s）——构建证明或附件，老版本 Docker 拉到会报错"
                            % (version, ", ".join(stray)))
    if fingerprint(version_raw) != fingerprint(latest_raw):
        problems.append("latest 与版本标签 %s 不是同一份" % version)
    return problems


def revision_problems(labels_by_platform, expected, version=None):
    """纯判断：各架构镜像的标签 → 问题列表（空列表 = 合格）。不联网，单独可测。

    看的是构建时写进镜像的修订号（提交号）等于 expected——补发（标签挪到修复提交后重发）之后，
    版本号没变，只有它能说明镜像确实是这次提交构建的。给了 version 就一并看版本标签。
    """
    problems = []
    for platform in WANT_PLATFORMS:
        labels = labels_by_platform.get(platform)
        if labels is None:
            problems.append("%s 的镜像标签取不到" % platform)
            continue
        got = str(labels.get(REVISION_LABEL) or "")
        if got != expected:
            problems.append("%s 的镜像修订号是 %s，不是 %s（镜像不是这次提交构建的）"
                            % (platform, got[:7] or "（没有）", expected[:7]))
        if version is not None and str(labels.get(VERSION_LABEL) or "") != version:
            problems.append("%s 的镜像版本标签是 %s，不是 %s" % (platform, labels.get(VERSION_LABEL) or "（没有）", version))
    return problems


def registry_address(image):
    """镜像名 → (仓库地址, 仓库里的路径)。带域名的按域名；不带的按 Docker Hub（官方镜像在 library/ 下）。
    地址带协议头时照用（自检用的假仓库是本机的 http 地址）。"""
    scheme, _, rest = image.partition("://")
    if not rest:
        scheme, rest = "https", image
    head, _, path = rest.partition("/")
    if "." in head or ":" in head or head == "localhost":
        registry, path = head, path
    else:
        registry, path = "docker.io", rest if "/" in rest else "library/" + rest
    return scheme + "://" + ("registry-1.docker.io" if registry == "docker.io" else registry), path


def bearer_challenge(header):
    """`WWW-Authenticate: Bearer realm="…",service="…",scope="…"` → 取匿名令牌的完整地址。"""
    if not header or not header.lower().startswith("bearer "):
        return ""
    params = dict(re.findall(r'([a-z_]+)="([^"]*)"', header))
    if not params.get("realm"):
        return ""
    query = urllib.parse.urlencode([(k, v) for k, v in params.items() if k != "realm"])
    return params["realm"] + ("?" + query if query else "")


def _http(opener, url, headers):
    request = urllib.request.Request(url, headers=headers)
    try:
        with opener.open(request, timeout=30) as response:
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as err:
        return err.code, err.headers, err.read()
    except urllib.error.URLError as err:
        raise CheckError("连不上 %s（%s）" % (urllib.parse.urlsplit(url).netloc, err.reason or err),
                         refused=isinstance(err.reason, ConnectionRefusedError)) from None
    except (http.client.HTTPException, OSError) as err:
        raise CheckError("连不上 %s（%s）" % (urllib.parse.urlsplit(url).netloc, err),
                         refused=isinstance(err, ConnectionRefusedError)) from None


def _say(status, body):
    """把仓库的拒绝翻译成一句人话。"""
    code = ""
    try:
        errors = json.loads(body).get("errors")
        if isinstance(errors, list) and errors and isinstance(errors[0], dict):
            code = str(errors[0].get("code") or "")
    except (ValueError, AttributeError):
        pass
    said = "（仓库说 %s）" % code if code else ""
    if status in (401, 403):
        return "：匿名取不到——镜像不是公开的，或者名字、标签不对" + said
    if status == 404:
        return "：没有这个镜像或标签" + said
    if status == 429:
        return "：镜像仓库限流了，过一会儿再试"
    return said


def _anonymous_token(opener, challenge):
    status, _, body = _http(opener, challenge, {"Accept": "application/json"})
    if status != 200:
        return ""
    try:
        data = json.loads(body)
    except ValueError:
        return ""
    return (data.get("token") or data.get("access_token") or "") if isinstance(data, dict) else ""


def _anonymous_get(opener, url, accept):
    """匿名问仓库的一个地址：被要求登录（401）就取匿名令牌再问一次。→ (状态码, 响应头, 响应字节)"""
    status, headers, body = _http(opener, url, {"Accept": accept})
    if status == 401:
        challenge = bearer_challenge(headers.get("WWW-Authenticate"))
        if challenge:
            token = _anonymous_token(opener, challenge)
            if token:
                status, headers, body = _http(opener, url, {"Accept": accept, "Authorization": "Bearer " + token})
    return status, headers, body


def fetch_anonymous(image, tag, opener):
    """不带任何凭据去问镜像仓库——就像一个没登录的用户在 docker pull。"""
    base, path = registry_address(image)
    status, headers, body = _anonymous_get(opener, "%s/v2/%s/manifests/%s" % (base, path, tag), ACCEPT)
    if status != 200:
        raise CheckError("镜像仓库回 HTTP %d%s" % (status, _say(status, body)))
    return body, headers.get("Docker-Content-Digest")


REVISION_LABEL = "org.opencontainers.image.revision"
VERSION_LABEL = "org.opencontainers.image.version"


def labels_anonymous(image, digest, opener):
    """取一个架构清单对应镜像的标签（构建时写入的 org.opencontainers.image.*）：
    架构清单 → 配置块的摘要 → 配置块里的 Labels。取不到抛 CheckError；镜像没写标签就回空字典。"""
    base, path = registry_address(image)
    url = "%s/v2/%s/manifests/%s" % (base, path, digest)
    status, _, body = _anonymous_get(opener, url, ACCEPT)
    if status != 200:
        raise CheckError("取不到架构清单（HTTP %d%s）" % (status, _say(status, body)))
    try:
        config = json.loads(body)["config"]["digest"]
    except (ValueError, KeyError, TypeError):
        config = None
    if not config:
        raise CheckError("架构清单 %s 里没有配置块摘要" % digest[:19])
    status, _, body = _anonymous_get(opener, "%s/v2/%s/blobs/%s" % (base, path, config), "application/octet-stream")
    if status != 200:
        raise CheckError("取不到配置块（HTTP %d%s）" % (status, _say(status, body)))
    try:
        labels = json.loads(body)["config"]["Labels"]
    except (ValueError, KeyError, TypeError):
        labels = None
    return labels if isinstance(labels, dict) else {}


def fetch_docker(image, tag):
    result = subprocess.run(DOCKER + ["%s:%s" % (image, tag), "--raw"], capture_output=True, timeout=180)
    if result.returncode != 0:
        raise CheckError("docker 取不到清单：%s" % result.stderr.decode("utf-8", "replace").strip()[-300:])
    return result.stdout, None


PROXY_BUDGET = 45  # 秒：第一条路上（含重试）最多耗这么久，超过就换路


def routed_call(fn, call_args, first, second, out=print, sleep=time.sleep, clock=time.time):
    """取数先走第一条路（系统代理），连不上就换第二条路（直连）再试一次。fn 的最后一个参数是用的那条路。

    第一条路会一阵一阵地被掐断（2026-12-21 实测：坏的那阵约一半请求 SSL EOF、每次 5 秒，过了就全通）——
    所以在它上面按时间预算重试（PROXY_BUDGET），预算用完才换路；连接被拒（代理没开）的不重试，马上换路。
    换了路要打一行说明（换路后的失败原样抛出）。
    """
    begun, said = clock(), ""
    while True:
        try:
            return fn(*call_args, first)
        except CheckError as err:
            if not str(err).startswith("连不上"):
                raise
            said = str(err)  # except 块一结束 err 就没了，要留就得另存
            if err.refused or clock() - begun >= PROXY_BUDGET:
                break
            sleep(2)
    # 系统代理配着但没开：连不上代理不等于连不上仓库，改直连再试一次
    out("代理不通，改直连再试：%s" % said)
    return fn(*call_args, second)


def check_image(image, version, fetch, labels=None, expected_revision=None):
    """核对一个镜像 → (问题列表, 版本标签下的架构列表, 清单格式)。问题列表为空 = 合格。

    给了 expected_revision（和取标签用的 labels）时，再核一遍每个架构的修订号。
    """
    try:
        version_raw, declared = fetch(image, version)
        latest_raw, _ = fetch(image, "latest")
    except CheckError as err:
        return ["取不到清单——%s" % err], [], ""
    problems = manifest_problems(version_raw, latest_raw, version)
    if declared and declared != fingerprint(version_raw):
        problems.append("清单内容与仓库声明的不一致（仓库说 %s）" % declared)
    if expected_revision and labels is not None and not problems:
        # 清单本身先得合格，再看修订号（架构不全时没得比）；清单不合格的情况已经在上面报了
        found_labels, errored = {}, set()
        try:
            entries = [(item.get("digest"), _platform(item)) for item in json.loads(version_raw)["manifests"]]
        except (ValueError, KeyError, TypeError):
            entries = []
        for digest, platform in entries:
            if not digest or platform not in WANT_PLATFORMS:
                continue
            try:
                found_labels[platform] = labels(image, digest)
            except CheckError as err:
                problems.append(str(err))
                errored.add(platform)
        # 取标签已经报过错（比如配置块取不到）的架构，不再重复报一句「标签取不到」
        missing = " 的镜像标签取不到"
        problems += [p for p in revision_problems(found_labels, expected_revision, version)
                     if not (p.endswith(missing) and p[:-len(missing)] in errored)]
    return problems, platforms_in(version_raw), media_type_in(version_raw)


def report(image, version, fetch, labels=None, expected_revision=None):
    """核对一个镜像并打印结果，返回是否不合格。"""
    problems, found, media = check_image(image, version, fetch, labels, expected_revision)
    if problems:
        print("[FAIL] %s" % image)
        for problem in problems:
            print("       - " + problem)
        return True
    print("[PASS] %s：%s 下 %s 都在；latest 与 %s 是同一份（清单格式：%s%s）" % (
        image, version, "、".join(found), version, media or "未标注",
        "；修订号 %s" % expected_revision[:7] if expected_revision else ""))
    return False


def main(argv=None):
    parser = argparse.ArgumentParser(description="镜像自检：两种架构都在、latest 与版本标签是同一份、没有构建证明清单项")
    parser.add_argument("--version", required=True, help="版本号，也是镜像标签")
    parser.add_argument("--image", action="append", required=True,
                        help="镜像名，可重复；Docker Hub 的写成 docker.io/用户名/jianji")
    parser.add_argument("--via-docker", action="store_true",
                        help="用本机的 docker 取清单（已登录的构建机用）；不带则是匿名问镜像仓库")
    parser.add_argument("--direct", action="store_true", help="匿名取清单时不用系统代理，直连")
    parser.add_argument("--expect-revision",
                        help="再核一遍镜像的修订号：给完整的 40 位提交号（补发后确认镜像确实是这次提交构建的）")
    args = parser.parse_args(argv)
    if not re.fullmatch(r"\d+\.\d+\.\d+", args.version):
        parser.error("版本号格式应为 X.Y.Z，实际：" + args.version)
    if args.expect_revision and not re.fullmatch(r"[0-9a-f]{40}", args.expect_revision):
        parser.error("--expect-revision 要给完整的 40 位提交号，实际：" + args.expect_revision)
    if args.expect_revision and args.via_docker:
        parser.error("--expect-revision 只支持匿名方式（经 docker 取清单拿不到镜像标签）")
    no_proxy = [urllib.request.ProxyHandler({})] if args.direct else []
    routed, direct = urllib.request.build_opener(*no_proxy), urllib.request.build_opener(urllib.request.ProxyHandler({}))
    labels = None
    if args.via_docker:
        fetch = fetch_docker
        print("取清单方式：本机 docker（已登录）")
    else:
        if args.direct:
            def fetch(image, tag):
                return fetch_anonymous(image, tag, routed)

            def labels(image, digest):
                return labels_anonymous(image, digest, routed)
        else:
            def fetch(image, tag):
                return routed_call(fetch_anonymous, (image, tag), routed, direct)

            def labels(image, digest):
                return routed_call(labels_anonymous, (image, digest), routed, direct)
        print("取清单方式：匿名问镜像仓库（不需要 docker；取得到才算真的公开了）")
    failed = sum(1 for image in args.image if report(image, args.version, fetch, labels, args.expect_revision))
    print("IMAGE_CHECK_OK" if not failed else "IMAGE_CHECK_FAILED")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
