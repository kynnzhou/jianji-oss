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
  python tools/image-check.py --version 1.0.41 --version-manifest version.json --latest-manifest latest.json
退出码：0 全部通过；1 有问题（逐条列出）。最后一行是 IMAGE_CHECK_OK 或 IMAGE_CHECK_FAILED。
自检：python tools/test-image-check.py（运行时带 -X utf8，中文输出才不乱码）
"""
import argparse
import hashlib
import http.client
import json
import pathlib
import re
import subprocess
import sys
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
    """取不到清单。内容是一句给维护者看的说明，不含令牌。"""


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
    except (urllib.error.URLError, http.client.HTTPException, OSError) as err:
        raise CheckError("连不上 %s（%s）" % (urllib.parse.urlsplit(url).netloc, getattr(err, "reason", None) or err)) from None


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


def fetch_anonymous(image, tag, opener):
    """不带任何凭据去问镜像仓库——就像一个没登录的用户在 docker pull。"""
    base, path = registry_address(image)
    url = "%s/v2/%s/manifests/%s" % (base, path, tag)
    status, headers, body = _http(opener, url, {"Accept": ACCEPT})
    if status == 401:
        challenge = bearer_challenge(headers.get("WWW-Authenticate"))
        if challenge:
            token = _anonymous_token(opener, challenge)
            if token:
                status, headers, body = _http(opener, url, {"Accept": ACCEPT, "Authorization": "Bearer " + token})
    if status != 200:
        raise CheckError("镜像仓库回 HTTP %d%s" % (status, _say(status, body)))
    return body, headers.get("Docker-Content-Digest")


def fetch_docker(image, tag):
    result = subprocess.run(DOCKER + ["%s:%s" % (image, tag), "--raw"], capture_output=True, timeout=180)
    if result.returncode != 0:
        raise CheckError("docker 取不到清单：%s" % result.stderr.decode("utf-8", "replace").strip()[-300:])
    return result.stdout, None


def check_image(image, version, fetch):
    """核对一个镜像 → (问题列表, 版本标签下的架构列表, 清单格式)。问题列表为空 = 合格。"""
    try:
        version_raw, declared = fetch(image, version)
        latest_raw, _ = fetch(image, "latest")
    except CheckError as err:
        return ["取不到清单——%s" % err], [], ""
    problems = manifest_problems(version_raw, latest_raw, version)
    if declared and declared != fingerprint(version_raw):
        problems.append("清单内容与仓库声明的不一致（仓库说 %s）" % declared)
    return problems, platforms_in(version_raw), media_type_in(version_raw)


def report(image, version, fetch):
    """核对一个镜像并打印结果，返回是否不合格。"""
    problems, found, media = check_image(image, version, fetch)
    if problems:
        print("[FAIL] %s" % image)
        for problem in problems:
            print("       - " + problem)
        return True
    print("[PASS] %s：%s 下 %s 都在；latest 与 %s 是同一份（清单格式：%s）" % (
        image, version, "、".join(found), version, media or "未标注"))
    return False


def check_manifest_files(version, version_path, latest_path):
    """核对本地临时 Registry 导出的两个 manifest 原文，不联网、不用凭据。"""
    version_raw = version_path.read_bytes()
    latest_raw = latest_path.read_bytes()
    problems = manifest_problems(version_raw, latest_raw, version)
    if problems:
        for problem in problems:
            print("[FAIL] " + problem)
        print("IMAGE_CHECK_FAILED")
        return 1
    print("[PASS] 本地清单：%s 下 %s 都在；latest 与版本标签一致" % (
        version, "、".join(platforms_in(version_raw))))
    print("version_manifest_sha256=" + fingerprint(version_raw))
    print("latest_manifest_sha256=" + fingerprint(latest_raw))
    print("IMAGE_CHECK_OK")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="镜像自检：两种架构都在、latest 与版本标签是同一份、没有构建证明清单项")
    parser.add_argument("--version", required=True, help="版本号，也是镜像标签")
    parser.add_argument("--image", action="append", help="镜像名，可重复；Docker Hub 的写成 docker.io/用户名/jianji")
    parser.add_argument("--version-manifest", type=pathlib.Path,
                        help="本地版本标签 manifest JSON 文件（与 --latest-manifest 一起使用）")
    parser.add_argument("--latest-manifest", type=pathlib.Path,
                        help="本地 latest 标签 manifest JSON 文件（与 --version-manifest 一起使用）")
    parser.add_argument("--via-docker", action="store_true",
                        help="用本机的 docker 取清单（已登录的构建机用）；不带则是匿名问镜像仓库")
    parser.add_argument("--direct", action="store_true", help="匿名取清单时不用系统代理，直连")
    args = parser.parse_args(argv)
    if not re.fullmatch(r"\d+\.\d+\.\d+", args.version):
        parser.error("版本号格式应为 X.Y.Z，实际：" + args.version)
    local_files = (args.version_manifest, args.latest_manifest)
    if any(local_files) and not all(local_files):
        parser.error("--version-manifest 与 --latest-manifest 必须同时提供")
    if all(local_files):
        if args.image or args.via_docker or args.direct:
            parser.error("本地 manifest 模式不能和 --image/--via-docker/--direct 混用")
        return check_manifest_files(args.version, *local_files)
    if not args.image:
        parser.error("必须提供 --image，或同时提供两个本地 manifest 文件")
    no_proxy = [urllib.request.ProxyHandler({})] if args.direct else []
    routed, direct = urllib.request.build_opener(*no_proxy), urllib.request.build_opener(urllib.request.ProxyHandler({}))
    if args.via_docker:
        fetch = fetch_docker
        print("取清单方式：本机 docker（已登录）")
    else:
        def fetch(image, tag):
            try:
                return fetch_anonymous(image, tag, routed)
            except CheckError as err:
                # 系统代理配着但没开：连不上代理不等于连不上仓库，改直连再试一次
                if not str(err).startswith("连不上") or args.direct:
                    raise
                print("代理不通，改直连再试：%s" % err)
                return fetch_anonymous(image, tag, direct)
        print("取清单方式：匿名问镜像仓库（不需要 docker；取得到才算真的公开了）")
    failed = sum(1 for image in args.image if report(image, args.version, fetch))
    print("IMAGE_CHECK_OK" if not failed else "IMAGE_CHECK_FAILED")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
