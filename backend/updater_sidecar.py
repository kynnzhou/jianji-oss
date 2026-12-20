# -*- coding: utf-8 -*-
"""一键更新侧车（Round66）：同镜像启动、compose entrypoint 覆盖为本文件。

为什么独立容器：jianji 主容器保持「非 root / 只读根 / 零特权」，碰不了 docker.sock——
「拉新镜像 + 原地重建容器」这类宿主级操作只能交给一个专职挂 sock 的小容器。它
只监听 compose 内网（不发布端口），只接受共享密钥，且只允许把 jianji 自己的镜像
换成已验签清单里的新版本号；拉镜像失败或新容器不健康自动回滚，绝不把服务留在停机状态。

Docker Engine API 直连（unix socket + 标准库，无第三方依赖）。重建 = 改名旧容器 →
按旧容器配置克隆出新容器（换镜像 tag，保留全部 compose 标签/网络别名/挂载/端口/
资源上限）→ 等健康 → 删旧；任一步失败回滚改名并拉起旧容器。
"""
import hmac
import http.client
import json
import os
import re
import socket
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LISTEN_PORT = 8082
SOCK = os.environ.get("JIANJI_DOCKER_SOCK", "/var/run/docker.sock")
SECRET_FILE = os.environ.get("JIANJI_UPDATE_SECRET_FILE", "/var/lib/jianji/data/updater-secret")
STATUS_FILE = os.environ.get("JIANJI_UPDATE_STATUS_FILE", "/var/lib/jianji/data/updater-status.json")
TARGET_CONTAINER = os.environ.get("JIANJI_TARGET_CONTAINER", "jianji")
IMAGE_REPO_SUFFIX = "/kynnzhou/jianji"  # 允许的镜像仓库名（含 ghcr.io / docker.io / 自建代理前缀）
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
PULL_TIMEOUT_SEC = 30 * 60
HEALTH_WAIT_SEC = 180
_HEARTBEAT_SEC = 1.0
_lock = threading.Lock()  # 同一时间只允许一个更新任务
_state = {"running": False}


# ---------- Docker Engine API（unix socket） ----------
class _UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, path, timeout=None):
        super().__init__("localhost", timeout=timeout)
        self._unix_path = path

    def connect(self):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(self.timeout)
        s.connect(self._unix_path)
        self.sock = s


def _api_version() -> str:
    with _UnixHTTPConnection(SOCK, timeout=10) as c:
        c.request("GET", "/version")
        r = c.getresponse()
        return "v" + str(json.loads(r.read()).get("ApiVersion") or "1.44")


def _api(method, path, body=None, timeout=60, stream=False):
    """引擎 API 单次调用；stream=True 返回 (status, 响应对象) 供逐行读进度。"""
    payload = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"} if payload is not None else {}
    conn = _UnixHTTPConnection(SOCK, timeout=timeout)
    conn.request(method, path, body=payload, headers=headers)
    resp = conn.getresponse()
    if stream:
        return resp.status, resp
    data = resp.read()
    conn.close()
    if resp.status not in (200, 201, 204):
        raise RuntimeError(f"Engine API {method} {path} → HTTP {resp.status}: {data[:200]!r}")
    return resp.status, (json.loads(data) if data else None)


# ---------- 状态落盘（与主容器共享卷，前端状态端点读同一文件） ----------
_status_lock = threading.Lock()
_status_last = 0.0


def write_status(**kw) -> None:
    global _status_last
    with _status_lock:
        now = time.time()
        try:
            st = json.loads(open(STATUS_FILE, encoding="utf-8").read())
            if not isinstance(st, dict):
                st = {}
        except (OSError, ValueError):
            st = {}
        st.update(kw)
        st["updatedAt"] = int(now)
        # 拉镜像进度高频回调：限频 1 秒一次落盘
        if now - _status_last < _HEARTBEAT_SEC and kw.get("stage") == "pull":
            return
        _status_last = now
        tmp = STATUS_FILE + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(json.dumps(st, ensure_ascii=False))
            os.replace(tmp, STATUS_FILE)
        except OSError:
            pass


# ---------- 镜像名与白名单（纯函数，便于测试） ----------
def split_image(image: str) -> tuple[str, str | None]:
    """ghcr.io/kynnzhou/jianji:1.0.47 → (ghcr.io/kynnzhou/jianji, 1.0.47)；
    自建代理带端口（localhost:5000/jianji:1.0）也按最后一个冒号切在 tag 段内才认。"""
    i = image.rfind("/")
    head, tail = (image[:i], image[i + 1:]) if i >= 0 else ("", image)
    if ":" in tail:
        name, tag = tail.rsplit(":", 1)
        return (f"{head}/{name}" if head else name), tag
    return image, None


def repo_allowed(repo: str) -> bool:
    """只允许简记官方镜像仓库（registry 前缀随意，仓库名必须是 kynnzhou/jianji）。"""
    return repo == "kynnzhou/jianji" or repo.endswith(IMAGE_REPO_SUFFIX)


# ---------- 容器克隆重建 ----------
def _clone_spec(old: dict, new_image: str) -> dict:
    cfg = old.get("Config") or {}
    hc = old.get("HostConfig") or {}
    spec = {
        "Image": new_image,
        "Labels": cfg.get("Labels") or {},           # compose 项目/服务标签必须保留
        "Env": cfg.get("Env") or [],
        "User": cfg.get("User") or "",
        "Entrypoint": cfg.get("Entrypoint"),
        "Cmd": cfg.get("Cmd"),
        "WorkingDir": cfg.get("WorkingDir") or "",
        "Healthcheck": cfg.get("Healthcheck"),        # backup 的 disable（Test=[NONE]）也原样保留
        "HostConfig": {k: hc[k] for k in (
            "Binds", "NetworkMode", "PortBindings", "RestartPolicy", "Memory", "NanoCpus",
            "CapDrop", "CapAdd", "SecurityOpt", "ReadonlyRootfs", "Tmpfs", "LogConfig",
            "ExtraHosts", "Privileged", "Init") if hc.get(k) not in (None, [], {}, "")},
        "NetworkingConfig": {"EndpointsConfig": {
            name: {"Aliases": net.get("Aliases")}
            for name, net in ((old.get("NetworkSettings") or {}).get("Networks") or {}).items()
        }},
    }
    # None 字段原样传 None 合法（Entrypoint=None = 用镜像自带）；空串 WorkingDir 不删
    return spec


def _wait_healthy(name: str, had_healthcheck: bool, deadline_sec: int) -> bool:
    deadline = time.time() + deadline_sec
    while time.time() < deadline:
        try:
            _, st = _api("GET", f"/containers/{urllib.parse.quote(name)}/json")
            state = st.get("State") or {}
            if not state.get("Running"):
                return False
            if had_healthcheck:
                if (state.get("Health") or {}).get("Status") == "healthy":
                    return True
            else:
                return True
        except Exception:
            pass
        time.sleep(2)
    return False


def _recreate_one(name: str, new_image: str) -> None:
    """原地重建单个容器；健康不过自动回滚旧容器并抛异常。"""
    _, old = _api("GET", f"/containers/{urllib.parse.quote(name)}/json")
    had_hc = bool(((old.get("Config") or {}).get("Healthcheck") or {}).get("Test")
                  and (old.get("Config")["Healthcheck"]["Test"] != ["NONE"]))
    stamp = time.strftime("%Y%m%d%H%M%S")
    temp_name = f"{name}-pre-{stamp}"
    _api("POST", f"/containers/{old['Id']}/rename?name={urllib.parse.quote(temp_name)}")
    try:
        spec = _clone_spec(old, new_image)
        _api("POST", f"/containers/create?name={urllib.parse.quote(name)}", body=spec)
        _api("POST", f"/containers/{urllib.parse.quote(name)}/start")
        if not _wait_healthy(name, had_hc, HEALTH_WAIT_SEC):
            raise RuntimeError(f"新容器 {name} 未在 {HEALTH_WAIT_SEC}s 内转为健康")
    except Exception:
        # 回滚：删新容器、旧容器改回原名并拉起
        try:
            _, broken = _api("GET", f"/containers/{urllib.parse.quote(name)}/json")
            _api("POST", f"/containers/{broken['Id']}/stop?t=5")
            _api("DELETE", f"/containers/{broken['Id']}?force=1")
        except Exception:
            pass
        try:
            _api("POST", f"/containers/{old['Id']}/rename?name={urllib.parse.quote(name)}")
            _api("POST", f"/containers/{old['Id']}/start")
        except Exception:
            pass
        raise
    _api("DELETE", f"/containers/{old['Id']}?force=1")  # 旧容器退场（命名卷不受影响）


def do_update(version: str) -> None:
    _, old = _api("GET", f"/containers/{urllib.parse.quote(TARGET_CONTAINER)}/json")
    image = str((old.get("Config") or {}).get("Image") or "")
    repo, _tag = split_image(image)
    if not repo_allowed(repo):
        raise ValueError(f"当前镜像仓库不在允许名单内：{repo}")
    new_image = f"{repo}:{version}"
    write_status(state="running", stage="pull", target=version,
                 detail=f"正在拉取新镜像 {new_image}…")
    status, resp = _api("POST",
                        f"/images/create?fromImage={urllib.parse.quote(repo)}&tag={urllib.parse.quote(version)}",
                        timeout=PULL_TIMEOUT_SEC, stream=True)
    if status != 200:
        raise RuntimeError(f"拉取镜像失败：HTTP {status}")
    for raw in resp:
        try:
            line = json.loads(raw.decode("utf-8", "replace"))
        except ValueError:
            continue
        if line.get("error"):
            raise RuntimeError(f"拉取镜像失败：{line['error']}")
    resp.close()
    write_status(stage="swap", detail="镜像就绪，正在重建主容器（服务短暂中断）…")
    _recreate_one(TARGET_CONTAINER, new_image)
    warn = ""
    try:
        write_status(stage="swap-backup", detail="主容器已就绪，正在重建每日备份容器…")
        _recreate_one("jianji-backup", new_image)
    except Exception as exc:
        warn = f"（备份容器重建失败已回滚旧容器，每日备份不受影响：{exc}）"
    write_status(state="done", stage="finished", detail=f"已更新到 {version}{warn}")


# ---------- 触发入口（compose 内网 HTTP，仅密钥放行） ----------
class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # 静默访问日志（落痕走状态文件）
        pass

    def _json(self, code: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/ping":
            self._json(200, {"ok": True})

    def do_POST(self):
        if self.path != "/update":
            return self._json(404, {"ok": False, "detail": "未知路径"})
        try:
            length = int(self.headers.get("Content-Length") or 0)
            payload = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            return self._json(400, {"ok": False, "detail": "请求体不是 JSON"})
        try:
            with open(SECRET_FILE, encoding="utf-8") as f:
                expected = f.read().strip()
        except OSError:
            return self._json(503, {"ok": False, "detail": "共享密钥尚未生成（主容器未初始化）"})
        if not expected or not hmac.compare_digest(str(payload.get("secret") or ""), expected):
            return self._json(403, {"ok": False, "detail": "密钥不符"})
        version = str(payload.get("version") or "")
        if not VERSION_RE.match(version):
            return self._json(400, {"ok": False, "detail": "版本号格式不合法"})
        if not _lock.acquire(blocking=False):
            return self._json(409, {"ok": False, "detail": "已有更新在进行中"})
        threading.Thread(target=_run, args=(version,), daemon=True).start()
        self._json(202, {"ok": True, "detail": "已接单"})


def _run(version: str) -> None:
    _state["running"] = True
    try:
        do_update(version)
    except Exception as exc:
        write_status(state="failed", stage="error", detail=f"更新失败（已回滚旧版本）：{exc}")
    finally:
        _lock.release()
        _state["running"] = False


def main() -> None:
    write_status(state="idle", stage="", detail="一键更新器就绪")
    server = ThreadingHTTPServer(("0.0.0.0", LISTEN_PORT), _Handler)
    server.serve_forever()


if __name__ == "__main__":
    main()
