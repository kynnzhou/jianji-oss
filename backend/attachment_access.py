"""附件访问控制（2026-12-22 飞牛商店审核整改）。

此前 GET /attachments/<月>/<文件> 不验登录，靠「文件名随机，地址即凭证」。地址一旦流出
（转发、浏览器历史、截图、日志），任何人都能下载，绕过了笔记的登录限制。现在的口径：

1. 私有附件：必须登录，且附件归本人所有；
2. 分享页里的附件：只能经分享专用地址取——必须是这篇被分享笔记**当前正文引用**的、
   归分享属主所有的附件；分享撤销 / 过期 / 属主被停用，随之失效；
3. 带密码的分享：图片请求带不了密码头，改发短效签名地址——密码验过才签发，换密码即失效。

本模块只放纯判断与纯计算（不碰库、不碰文件），单测直接钉；取库、发文件在 main.py。
"""
import hashlib
import hmac
import re
import time

# 附件路径两段：月份目录 + 随机 32hex 文件名。正文里的引用写作 /attachments/<月>/<文件>。
# 全仓只在这里定义一份：下载路由的格式校验、开放 API 的附件收集、分享页的地址改写都用它。
ATTACH_PATH_RE = re.compile(r"^/attachments/(\d{6})/([0-9a-f]{32}\.[a-z0-9]+)$")
ATTACH_REF_RE = re.compile(r"/attachments/(\d{6})/([0-9a-f]{32}\.[a-z0-9]+)")

# 分享页签名地址的有效期（秒）。按小时取整：同一小时内两次打开分享页拿到的地址相同，
# 浏览器缓存才命中；于是单个地址的实际有效期落在 1~2 小时之间。
SHARE_ATTACHMENT_TTL = 3600


def valid_attach_path(month: str, fname: str) -> bool:
    """路径分量白名单：月 = 6 位数字，文件名 = 32 位小写十六进制 + 小写扩展名。"""
    return bool(ATTACH_PATH_RE.match("/attachments/%s/%s" % (month, fname)))


def private_allowed(owner_id, user_id: str, referenced_by_user: bool) -> bool:
    """私有附件归不归这个人。

    owner_id = attachments.user_id。有归属记录就必须是本人；没有归属记录的是存量文件
    （附件表建立之前上传的），退一步要求「本人的笔记里引用过」——引用关系由调用方查库传入。"""
    if owner_id:
        return owner_id == user_id
    return bool(referenced_by_user)


def referenced_in(content, rel: str) -> bool:
    """正文里是否引用了这个附件。rel 形如 202612/<32hex>.png（附件表的 path）。"""
    return ("/attachments/" + rel) in (content or "")


def shared_allowed(owner_id, share_owner_id: str, referenced_by_note: bool) -> bool:
    """被分享的笔记能不能带出这个附件。

    两个条件都要满足：这篇笔记当前正文确实引用了它（不是属主随手贴的别人的附件地址，
    也不是笔记改掉之后遗留在分享页上的旧图）；附件归分享属主所有（没有归属记录的存量文件
    只看引用）。"""
    if not referenced_by_note:
        return False
    if owner_id:
        return owner_id == share_owner_id
    return True


# ---------- 带密码的分享：图片地址签名 ----------
# 密钥用该分享**当前的密码摘要**（库里本来就有，换密码就变）：验过密码才会拿到签名地址；
# 属主改密码后，旧地址随摘要变化立即失效。不新增任何全局密钥或存储。

def _sig(key: str, token: str, rel: str, expires: int) -> str:
    msg = ("%s|%s|%d" % (token, rel, expires)).encode("utf-8")
    return hmac.new(str(key).encode("utf-8"), msg, hashlib.sha256).hexdigest()


def sign_expiry(now: float = None) -> int:
    now = int(time.time() if now is None else now)
    return (now // SHARE_ATTACHMENT_TTL + 1) * SHARE_ATTACHMENT_TTL


def make_share_signer(key: str, token: str, now: float = None):
    """给 rewrite_shared_content 用的签名函数：传入附件路径，返回地址里的签名段。"""
    expires = sign_expiry(now)

    def sign(rel: str) -> str:
        return "%d.%s" % (expires, _sig(key, token, rel, expires))

    return sign


def verify_share_sig(key: str, token: str, rel: str, proof: str, now: float = None) -> bool:
    try:
        expires_text, sig = str(proof).split(".", 1)
        expires = int(expires_text)
    except ValueError:
        return False
    if expires < int(time.time() if now is None else now):
        return False
    return hmac.compare_digest(_sig(key, token, rel, expires), sig)


def share_attachment_url(token: str, rel: str, proof: str = "") -> str:
    """分享页专用的附件地址；proof 非空即带密码分享的签名地址。"""
    url = "/api/public/notes/%s/attachments/%s" % (token, rel)
    return url + ("?p=" + proof if proof else "")


def rewrite_shared_content(content: str, token: str, signer=None) -> str:
    """把分享正文里的附件地址换成分享专用地址。signer 传入即带密码的分享（地址带签名）。
    页面脚本不用改：换好的仍是站内绝对路径，<img> 照常加载。"""
    def repl(m):
        rel = "%s/%s" % (m.group(1), m.group(2))
        return share_attachment_url(token, rel, signer(rel) if signer else "")

    return ATTACH_REF_RE.sub(repl, content or "")
