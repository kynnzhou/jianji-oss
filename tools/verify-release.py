import json, subprocess, sys, io, time

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
REPO = "kynnzhou/jianji-release"  # 公开仓（Release + latest 清单；CI 由私有仓 kynnzhou/jianji 触发）
PROXY = "socks5h://127.0.0.1:7897"
VER = "1.0.41"
# 发布说明里挑一句这一版才有、而且是用户视角的话：确认发布页正文来自 RELEASE-NOTES.md，而不是 commit message
NOTES_MARK = "Docker"
# Linux 镜像（1.0.41 起每次发版都发）：匿名问镜像仓库核对；只发 GitHub 镜像仓库（2026-12-13 决定不发 Docker Hub）
IMAGES = ["ghcr.io/kynnzhou/jianji"]

def token():
    out = subprocess.run(
        ["git", "-C", r"D:\Project\notes-app", "credential", "fill"],
        input="protocol=https\nhost=github.com\n\n", capture_output=True, text=True, timeout=30).stdout
    for line in out.splitlines():
        if line.startswith("password="):
            return line.split("=", 1)[1]
    raise SystemExit("取不到 token")

TOKEN = token()

def curl(url, raw=False, auth=False):
    # 双路自适应 + 抖动重试（2026-11-01：代理常不开、直连时断，单路空响应会炸 JSON 解析）
    for attempt in range(3):
        for extra in (["--proxy", PROXY], []):
            cmd = ["curl.exe", "-sfL", "--max-time", "60"] + extra + [url]
            if auth:
                cmd[2:2] = ["-H", f"Authorization: Bearer {TOKEN}"]
            r = subprocess.run(cmd, capture_output=True, timeout=90)
            if r.returncode == 0 and r.stdout.strip():
                return r.stdout if raw else r.stdout.decode("utf-8", "replace")
        time.sleep(5)
    raise SystemExit(f"网络三连失败（代理+直连均不可达）：{url}")

fails = []
def check(name, ok, detail=""):
    print(("[PASS] " if ok else "[FAIL] ") + name + ((" —— " + detail) if detail else ""))
    if not ok:
        fails.append(name)

# 1 Release 资产
rel = json.loads(curl(f"https://api.github.com/repos/{REPO}/releases/tags/v{VER}", auth=True))
assets = [a["name"] for a in rel.get("assets", [])]
check("Release 存在且发布", rel.get("message") != "Not Found" and rel.get("draft") is False,
      f"资产 {len(assets)} 个")
print("  资产清单:", ", ".join(sorted(assets)))

# 2 latest/updates.json（raw 清单）
upd_raw = curl(f"https://raw.githubusercontent.com/{REPO}/main/latest/updates.json").encode("utf-8")
upd = json.loads(upd_raw)
check(f"updates.json version={VER}", upd.get("version") == VER, f"实际 {upd.get('version')}")
notes = upd.get("notes", "")
check("notes 为用户视角文案（非 commit message）", NOTES_MARK in notes and "feat:" not in notes)

# 3 ed25519 验签（公钥为裸 32 字节 hex，非 PEM——gen-update-keys.py 生成格式）
sig_b64 = curl(f"https://raw.githubusercontent.com/{REPO}/main/latest/updates.json.sig").strip()
try:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    from cryptography.exceptions import InvalidSignature
    import base64
    pub_hex = open(r"D:\Project\notes-app\update-signing.public.key").read().strip()
    pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(pub_hex))
    pub.verify(base64.b64decode(sig_b64), upd_raw)
    check("ed25519 验签", True)
except InvalidSignature:
    check("ed25519 验签", False)
except Exception as e:
    check("ed25519 验签", False, repr(e))

# 4 jsDelivr CDN 同步（先清洗再取）
curl(f"https://purge.jsdelivr.net/gh/{REPO}@main/latest/updates.json")
time.sleep(2)
cdn = curl(f"https://cdn.jsdelivr.net/gh/{REPO}@main/latest/updates.json")
try:
    check(f"jsDelivr CDN 已同步 {VER}", json.loads(cdn).get("version") == VER)
except Exception:
    check(f"jsDelivr CDN 已同步 {VER}", False, cdn[:120])

# 5 APK 完整性：Release 实包 sha256 == updates.json 清单声明（升级链闭环）
apk_asset = next((a for a in rel.get("assets", []) if a["name"].endswith(".apk")), None)
apk_entry = (upd.get("files") or {}).get("android_apk")
if apk_asset and apk_entry:
    import hashlib
    declared = str(apk_entry.get("sha256") or apk_entry.get("sha") or "")
    try:
        r = subprocess.run(
            ["curl.exe", "-sL", "--proxy", PROXY, "-H", f"Authorization: Bearer {TOKEN}", apk_asset["browser_download_url"]],
            capture_output=True, timeout=600)
        actual = hashlib.sha256(r.stdout).hexdigest()
        # 代理可能吐截断包（1.0.35 实测 65MB 只拉到 7.3MB）——字节数对不上就不可信，
        # 回退 GitHub 资产 digest（平台侧 sha256，与清单比对同样闭环）
        if len(r.stdout) == int(apk_asset.get("size") or -1):
            check("APK sha256 与 updates.json 清单一致", actual == declared,
                  f"清单声明 {declared[:16]}… / 实际 {actual[:16]}…（{len(r.stdout)} 字节）")
        else:
            raise subprocess.TimeoutExpired("download", 600)
    except subprocess.TimeoutExpired:
        # 代理下载整包超时/截断的回退：GitHub 资产 digest 是平台侧 sha256，比对同样闭环
        digest = str(apk_asset.get("digest") or "")
        check("APK sha256 与清单一致（整包下载超时/截断，回退 GitHub 资产 digest）",
              digest.split(":")[-1] == declared,
              f"GitHub {digest[-16:]} / 清单 {declared[-16:]}")
else:
    check("APK 资产与清单条目存在", False, f"asset={bool(apk_asset)} entry={bool(apk_entry)}")

# 6 Linux 镜像：匿名问镜像仓库（取得到才算真的公开了）——x86 与 ARM 都在、latest 与版本标签是同一份。
# 判断与流水线发布后的核对是同一份代码（tools/image-check.py）
if IMAGES:
    cmd = [sys.executable, "-X", "utf8", r"D:\Project\notes-app\tools\image-check.py", "--version", VER]
    for image in IMAGES:
        cmd += ["--image", image]
    r = subprocess.run(cmd, capture_output=True, timeout=600)
    out = (r.stdout + r.stderr).decode("utf-8", "replace").strip()
    for line in out.splitlines():
        if line.startswith(("[PASS]", "[FAIL]", "       - ")):
            print("  " + line)
    check("Linux 镜像（匿名可取、x86 与 ARM 都在、latest 与版本标签一致）", r.returncode == 0,
          "" if r.returncode == 0 else "见上方逐条原因")

# 7 Docker 部署文件随 Release 发出去了，而且就是仓库里的那一份（发版构建机是 Windows 检出，换行符按 LF 归一后再比）
compose_asset = next((a for a in rel.get("assets", []) if a["name"] == "docker-compose.yml"), None)
if compose_asset:
    published = curl(compose_asset["browser_download_url"], raw=True, auth=True).replace(b"\r\n", b"\n").strip()
    local = open(r"D:\Project\notes-app\deploy\docker-compose.yml", "rb").read().replace(b"\r\n", b"\n").strip()
    check("Docker 部署文件已随 Release 发布，且与仓库里的一致", published == local)
else:
    check("Docker 部署文件已随 Release 发布", False, "Release 附件里没有 docker-compose.yml")

print("==== 验收结论：", "全部通过" if not fails else f"失败 {len(fails)} 项: {fails}", "====")
sys.exit(0 if not fails else 1)
