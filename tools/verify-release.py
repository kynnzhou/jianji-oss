# -*- coding: utf-8 -*-
"""发版后的独立验收：不看流水线自己说「成功」，逐项对一遍公开仓里实际发出去的东西。

核对 8 项（每项一行 [PASS] / [FAIL] / [WARN] / [SKIP]，失败项最后汇总）：
  1 Release 已发布（不是草稿、不是预发布），9 个附件齐全、没有计划外的
  2 公开仓源站上的更新清单：版本号对得上、ed25519 验签通过
    （验签公钥与算法取自 backend/update_check.py，和应用内检查更新是同一份）
  3 发布页正文 == 标签提交里的 RELEASE-NOTES.md（发布说明只有一个来源；本仓库没有这个标签时跳过）
  4 清单里的发布说明 == 发布页正文
  5 四个安装包：清单声明的 sha256 与大小 == Release 附件的平台摘要与大小
  6 镜像：版本标签下 x86 与 ARM 都在、latest 与版本标签是同一份、修订号 == 标签指向的提交
    （判断与流水线发布后的核对是同一份代码：tools/image-check.py）
  7 加速通道（应用内检查更新先走的那几个镜像站）吐的已是这一版的清单
  8 Docker 部署文件随 Release 发出去了，而且就是仓库里那一份

用法：
    python tools/verify-release.py                 # 验 VERSION 文件里的版本
    python tools/verify-release.py 1.0.50          # 验指定版本（标签 v1.0.50）
    选项：--image docker.io/kynnzhou/jianji（可重复；默认只查 Docker Hub 这个公开通道）
          --skip-images  --skip-cdn
退出码：0 全部通过；1 有失败项。

凭据与网络见 tools/gh_api.py（令牌只在进程内，不上命令行；公开内容不带凭据）。
2026-12-21 重写：之前版本号写死在文件里（1.0.41）、只查 GitHub 镜像仓库（那个包是私有的，匿名取不到）、
路径写死本机目录、要下载整个 65MB 的安卓包来比对，也没有「发布页正文 / 附件摘要 / 修订号」这几项。
"""
import argparse
import base64
import json
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gh_api  # noqa: E402

RELEASE_REPO = "kynnzhou/jianji-release"
RAW_BASE = "https://raw.githubusercontent.com/%s/main/latest/" % RELEASE_REPO
# 应用内检查更新先走的几个镜像站（backend/update_check.py 的 MANIFEST_URLS 里靠前的几个）
CDN_URLS = (
    "https://gh-proxy.com/https://raw.githubusercontent.com/%s/main/latest/updates.json",
    "https://fastly.jsdelivr.net/gh/%s@main/latest/updates.json",
    "https://gcore.jsdelivr.net/gh/%s@main/latest/updates.json",
)
DEFAULT_IMAGES = ("docker.io/kynnzhou/jianji",)
COMMIT_PREFIX = re.compile(r"(?m)^(feat|chg|change|fix|refactor|docs):")
COMPOSE_ASSET = "docker-compose.yml"


# ---------- 纯判断（不出网，tools/test-release-tools.py 覆盖） ----------

def expected_assets(tag, version):
    """这一版的 Release 应有的 9 个附件（与发版流水线发布步骤的清单一致）。"""
    return sorted([
        "JianJi-Setup-%s.exe" % version, "JianJi-fnOS-%s.fpk" % version, "Jianji-Clipper-%s.zip" % tag,
        "Jianji-Android-%s.apk" % version, "Jianji-Android-%s.aab" % version,
        COMPOSE_ASSET, "updates.json", "updates.json.sig", "corresponding-source.md",
    ])


def release_problems(rel, tag, version):
    """Release 的元数据与附件清单 → 问题列表（空列表 = 合格）。"""
    problems = []
    if rel.get("draft"):
        problems.append("还是草稿")
    if rel.get("prerelease"):
        problems.append("标成了预发布")
    names = sorted(a.get("name") or "" for a in rel.get("assets") or [])
    want = expected_assets(tag, version)
    missing = sorted(set(want) - set(names))
    extra = sorted(set(names) - set(want))
    if missing:
        problems.append("缺附件：" + "、".join(missing))
    if extra:
        problems.append("多出计划外的附件：" + "、".join(extra))
    return problems


def norm(text):
    return str(text or "").replace("\r\n", "\n").strip()


def notes_problems(body, notes_markdown):
    """发布页正文 vs 标签里的 RELEASE-NOTES.md → 问题列表。行尾与首尾空白不算差异。"""
    problems = []
    if norm(body) != norm(notes_markdown):
        problems.append("发布页正文与 RELEASE-NOTES.md 不一致（归一换行后 %d 字 vs %d 字）"
                        % (len(norm(body)), len(norm(notes_markdown))))
    found = COMMIT_PREFIX.search(str(body or ""))
    if found:
        problems.append("发布页正文里有提交说明前缀「%s:」——发布说明应是用户视角" % found.group(1))
    return problems


def file_problems(files, assets_by_name):
    """清单里每个安装包的 sha256 / 大小 vs Release 附件的平台摘要 / 大小 → 问题列表。"""
    problems = []
    for key in sorted(files):
        entry, asset = files[key], assets_by_name.get(files[key].get("name"))
        if asset is None:
            problems.append("%s：清单里的 %s 在附件里找不到" % (key, entry.get("name")))
            continue
        if "sha256:" + str(entry.get("sha256") or "") != str(asset.get("digest") or ""):
            problems.append("%s：清单声明的 sha256 与附件摘要不一致" % key)
        if entry.get("size") != asset.get("size"):
            problems.append("%s：大小不一致（清单 %s / 附件 %s）" % (key, entry.get("size"), asset.get("size")))
    return problems


def cdn_state(versions, want):
    """各镜像站吐的版本号（取不到的算 None）→ fresh（全部已是这一版）/ partial（部分还是旧的）/ stale（都还是旧的）。"""
    got = [v for v in versions if v]
    if not got:
        return "stale"
    if all(v == want for v in got):
        return "fresh"
    return "partial" if any(v == want for v in got) else "stale"


# ---------- 要联网的部分 ----------

def verify_signature(raw, sig_text):
    """用 backend/update_check.py 里的公钥验签（与应用内检查更新同一份）；签名不对抛异常。"""
    sys.path.insert(0, os.path.join(gh_api.ROOT, "backend"))
    import update_check
    from nacl.exceptions import BadSignatureError
    from nacl.signing import VerifyKey
    try:
        VerifyKey(bytes.fromhex(update_check.PUBKEY_HEX)).verify(raw, base64.b64decode(sig_text.strip()))
    except BadSignatureError:  # 它自己的消息是空的，换一句人话
        raise ValueError("签名验不过（清单内容或 .sig 与这一版对不上）")


IMAGE_RETRIES = 1           # 镜像核对因「没连上」而红时，隔一会儿整体再跑几次
IMAGE_RETRY_WAIT = 20       # 秒
# 镜像核对输出里的问题行若是「没连上 / 被限流」→ 是网络那一阵不通，不是镜像本身有问题
TRANSIENT = re.compile(r"(?m)^\s+- .*(连不上|限流)")


def run_image_check(version, images, expected_revision, out=print, run=subprocess.run, sleep=time.sleep):
    """跑 tools/image-check.py（判断只有那一份）→ (退出码, 输出)。

    因「没连上」而红时等一会儿整体再跑（最多 IMAGE_RETRIES 次）：本机到镜像仓库会一阵一阵地不通，
    一次红不说明镜像有问题；镜像真有问题（缺架构、修订号不对）不重跑，直接红。
    """
    cmd = [sys.executable, "-X", "utf8", os.path.join(gh_api.ROOT, "tools", "image-check.py"), "--version", version]
    for image in images:
        cmd += ["--image", image]
    if expected_revision:
        cmd += ["--expect-revision", expected_revision]
    for attempt in range(IMAGE_RETRIES + 1):
        done = run(cmd, capture_output=True, timeout=900)
        text = (done.stdout + done.stderr).decode("utf-8", "replace")
        if done.returncode == 0 or not TRANSIENT.search(text) or attempt == IMAGE_RETRIES:
            return done.returncode, text
        out("    镜像核对没连上（本机到镜像仓库那一阵不通），%d 秒后整体重跑…" % IMAGE_RETRY_WAIT)
        sleep(IMAGE_RETRY_WAIT)


def verify(version, images=DEFAULT_IMAGES, skip_images=False, skip_cdn=False, out=print, image_check=run_image_check):
    """逐项核对，回退出码（0 全部通过 / 1 有失败项）。取数都经 gh_api——测试时换成假的。"""
    tag = "v" + version
    fails = []

    def check(name, ok, detail=""):
        out("%s %s%s" % ("[PASS]" if ok else "[FAIL]", name, " —— " + detail if detail else ""))
        if not ok:
            fails.append(name)

    def report_problems(name, problems):
        check(name, not problems, "；".join(problems))

    try:
        rel = gh_api.get("/repos/%s/releases/tags/%s" % (RELEASE_REPO, tag))
    except gh_api.ApiError as err:
        out("[FAIL] Release %s 存在 —— 取不到（%s）" % (tag, err))
        return 1
    problems = release_problems(rel, tag, version)
    check("Release %s 已发布，附件齐全" % tag, not problems,
          "；".join(problems) if problems else "附件 %d 个，发布于 %s" % (len(rel.get("assets") or []), rel.get("published_at")))

    try:
        raw = gh_api.fetch_bytes(RAW_BASE + "updates.json")
        sig = gh_api.fetch_bytes(RAW_BASE + "updates.json.sig").decode("utf-8", "replace")
        verify_signature(raw, sig)
        manifest = json.loads(raw.decode("utf-8"))
        signed, said = True, ""
    except Exception as err:  # 取不到、解析不了、验签不过：都算这一项不过，原因带出来
        raw, manifest, signed, said = None, {}, False, str(err) or type(err).__name__
    check("公开仓源站清单：版本号 = %s，验签通过" % version,
          signed and manifest.get("version") == version,
          "" if signed and manifest.get("version") == version
          else (said if not signed else "清单里写的是 %s" % manifest.get("version")))
    if raw is None:
        out("源站清单取不到，依赖它的 2 项没法验（按失败计）")
        fails += ["清单里的发布说明 == 发布页正文", "四个安装包的 sha256 与大小 == 附件摘要"]
    sha = gh_api.tag_commit(tag)
    if sha is None:
        out("[SKIP] 发布页正文 == 标签里的 RELEASE-NOTES.md —— 本仓库没有标签 %s" % tag)
    else:
        notes_at_tag = gh_api.read_at(tag, "RELEASE-NOTES.md")
        report_problems("发布页正文 == 标签里的 RELEASE-NOTES.md",
                        ["标签 %s 里没有 RELEASE-NOTES.md" % tag] if notes_at_tag is None
                        else notes_problems(rel.get("body"), notes_at_tag.decode("utf-8", "replace")))

    if raw is not None:
        check("清单里的发布说明 == 发布页正文", norm(manifest.get("notes")) == norm(rel.get("body")))
        assets_by_name = {a.get("name"): a for a in rel.get("assets") or []}
        report_problems("四个安装包的 sha256 与大小 == 附件摘要", file_problems(manifest.get("files") or {}, assets_by_name))

    if skip_images:
        out("[SKIP] 镜像 —— 按要求跳过")
    else:
        code, text = image_check(version, images, sha, out=out)
        for line in text.splitlines():
            if line.startswith(("[PASS]", "[FAIL]", "       - ", "代理不通")):
                out("    " + line)
        check("镜像：%s 下 x86 与 ARM 都在、latest 同一份%s" % (
            version, "、修订号 == %s" % sha[:7] if sha else ""), code == 0,
            "" if code == 0 else "见上方逐条原因")

    if skip_cdn:
        out("[SKIP] 加速通道 —— 按要求跳过")
    else:
        seen = []
        for url in [u % RELEASE_REPO for u in CDN_URLS]:
            host = url.split("/")[2]
            try:
                seen.append((host, json.loads(gh_api.fetch_bytes(url)).get("version")))
            except (gh_api.ApiError, ValueError) as err:
                seen.append((host, None))
                out("    %s 取不到（%s）" % (host, err))
        state = cdn_state([v for _, v in seen], version)
        detail = "；".join("%s=%s" % (host, v or "取不到") for host, v in seen)
        if state == "fresh":
            check("加速通道已是 %s 的清单" % version, True, detail)
        elif state == "partial":
            out("[WARN] 加速通道部分还是旧的（镜像站缓存最长 12 小时，流水线已清洗 jsDelivr；稍后重跑）—— %s" % detail)
        else:
            check("加速通道已是 %s 的清单" % version, False, detail)

    asset = next((a for a in rel.get("assets") or [] if a.get("name") == COMPOSE_ASSET), None)
    try:
        published = norm(gh_api.fetch_bytes(asset["browser_download_url"]).decode("utf-8", "replace")) if asset else None
    except gh_api.ApiError as err:
        published = None
        out("    部署文件附件取不到（%s）" % err)
    check("Docker 部署文件随 Release 发布，且与仓库里的一致",
          published is not None and published == norm(gh_api.read_file("deploy/docker-compose.yml").decode("utf-8", "replace")),
          "" if published is not None else "附件里没有 %s 或取不到" % COMPOSE_ASSET)

    out("==== 验收结论：%s ====" % ("全部通过" if not fails else "失败 %d 项：%s" % (len(fails), "；".join(fails))))
    return 0 if not fails else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description="发版后的独立验收：逐项核对公开仓里实际发出去的东西")
    parser.add_argument("version", nargs="?", help="版本号（如 1.0.50）；不给 = VERSION 文件里的版本")
    parser.add_argument("--image", action="append", help="要核对的镜像，可重复；默认只有 docker.io/kynnzhou/jianji")
    parser.add_argument("--skip-images", action="store_true", help="不核对镜像")
    parser.add_argument("--skip-cdn", action="store_true", help="不核对加速通道")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    version = (args.version or gh_api.read_version()).lstrip("v")
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        parser.error("版本号格式应为 X.Y.Z，实际：" + version)
    images = tuple(args.image) if args.image else DEFAULT_IMAGES
    try:
        return verify(version, images=images, skip_images=args.skip_images, skip_cdn=args.skip_cdn)
    except SystemExit as err:  # 取不到凭据等：原因已经写明
        print("==== 验收结论：没跑完（%s）====" % err)
        return 1


if __name__ == "__main__":
    sys.exit(main())
