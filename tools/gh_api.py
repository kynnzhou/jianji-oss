# -*- coding: utf-8 -*-
"""GitHub 接口的共用部分：取凭据、调接口、看运行结果。

tools/watch-ci.py、tools/verify-release.py、tools/get-public-repo.py 都从这里拿——2026-12-21 之前这三个工具里
是三份一模一样的 token()（路径还写死），令牌还拼在 curl 的命令行上。

凭据：`git credential fill`（在本仓库取 github.com 的登录凭据），只留在本进程的内存里——
      不拼进命令行、不写盘、任何输出都不带它。取不到就直接失败，不弹窗、不等待输入。
网络：先走本机代理（7897 是混合端口，当 HTTP 代理用），代理没开或连不上再直连（2026-12-12 定的顺序）。
      抖动（空响应、连接被掐断）的判定是「没拿到 HTTP 响应」= 状态码 0；只对 GET 重试，重放 POST 会把同一次触发发两遍。

自检（不出网）：python tools/test-release-tools.py
联网自检（取最近几次运行，证明凭据与网络都通）：python tools/gh_api.py
"""
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
API = "https://api.github.com"
PROXY = "http://127.0.0.1:7897"  # 只给单次请求用，不写进任何配置
TIMEOUT = 45
_UA = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
       "User-Agent": "jianji-release-tools"}
_TOKEN = []


class ApiError(Exception):
    """接口没给 200。status 为 0 表示根本没拿到响应（网络层）。"""

    def __init__(self, status, said):
        self.status = status
        super().__init__("HTTP %s %s" % (status, said) if status else "没拿到响应：%s" % said)


def token():
    """GitHub 登录凭据，只在进程内用。"""
    if not _TOKEN:
        env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never", GIT_ASKPASS="echo")
        out = subprocess.run(["git", "-C", ROOT, "credential", "fill"],
                             input="protocol=https\nhost=github.com\n\n",
                             capture_output=True, text=True, timeout=30, env=env).stdout
        for line in out.splitlines():
            if line.startswith("password="):
                _TOKEN.append(line.split("=", 1)[1])
        if not _TOKEN:
            raise SystemExit("取不到 GitHub 凭据（在本仓库跑一次 git push，或检查凭据管理器里的 github.com 条目）")
    return _TOKEN[0]


def openers():
    """两条路：先代理、后直连。"""
    return [urllib.request.build_opener(urllib.request.ProxyHandler({"http": PROXY, "https": PROXY})),
            urllib.request.build_opener(urllib.request.ProxyHandler({}))]


def _request(method, url, data=None, auth=True, attempts=1):
    """发请求 → (状态码, 响应字节)。没拿到响应时状态码为 0，字节里是一句原因。

    两条路轮着试，最多 attempts 次；拿到了响应（哪怕不是 2xx）就不再试。
    """
    routes = openers()
    status, raw = 0, b""
    for i in range(attempts):
        headers = dict(_UA)
        if auth:
            headers["Authorization"] = "Bearer " + token()
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with routes[i % len(routes)].open(req, timeout=TIMEOUT) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.read()
        except (urllib.error.URLError, OSError) as err:
            status, raw = 0, str(getattr(err, "reason", err))[:200].encode("utf-8", "replace")
            if i + 1 < attempts:
                time.sleep(3)
    return status, raw


def call(method, path, body=None, auth=True, tries=3):
    """调一次接口 → (状态码, 解析后的 JSON；回的不是 JSON 时是 {"message": …}；没拿到响应时是 {"network_error": …})。

    path 可以是接口路径（接在 API 后面），也可以是完整地址。
    GET 遇到抖动按两条路轮着重试，最多 tries 轮；其它方法两条路各试一次。
    """
    url = path if path.startswith("http") else API + path
    data = json.dumps(body).encode("utf-8") if body is not None else None
    status, raw = _request(method, url, data, auth, attempts=tries * 2 if method == "GET" else 2)
    if status == 0:
        return 0, {"network_error": raw.decode("utf-8", "replace")}
    if not raw:
        return status, None
    try:
        return status, json.loads(raw)
    except ValueError:
        return status, {"message": raw[:300].decode("utf-8", "replace")}


def get(path, **kwargs):
    """GET 并要求 200，否则抛 ApiError。"""
    status, payload = call("GET", path, **kwargs)
    if status != 200:
        said = (payload.get("message") or payload.get("network_error") or "") if isinstance(payload, dict) else ""
        raise ApiError(status, said)
    return payload


def fetch_bytes(url, auth=False):
    """GET 一个地址并要求 200，回原始字节（取公开仓 main 上的清单、签名和附件；公开内容不带凭据）。"""
    status, raw = _request("GET", url, None, auth, attempts=6)
    if status != 200:
        raise ApiError(status, raw.decode("utf-8", "replace"))
    return raw


def list_runs(repo, per_page=20):
    return get("/repos/%s/actions/runs?per_page=%d" % (repo, per_page)).get("workflow_runs", [])


def get_run(repo, run_id):
    return get("/repos/%s/actions/runs/%s" % (repo, run_id))


def list_jobs(repo, run_id):
    return get("/repos/%s/actions/runs/%s/jobs?per_page=50" % (repo, run_id)).get("jobs", [])


def resolve_commit(rev):
    """标签 / 分支 / 提交号 → 完整提交号（在本仓库里解析）。"""
    out = subprocess.run(["git", "-C", ROOT, "rev-parse", rev + "^{commit}"],
                         capture_output=True, text=True, timeout=30)
    if out.returncode != 0:
        raise SystemExit("在本仓库里找不到：%s" % rev)
    return out.stdout.strip()


def tag_commit(tag):
    """标签 → 完整提交号；本仓库没有这个标签就回 None（开源仓里没有发版标签）。"""
    try:
        return resolve_commit(tag)
    except SystemExit:
        return None


def read_version():
    with open(os.path.join(ROOT, "VERSION"), encoding="utf-8") as handle:
        return handle.read().strip()


def read_file(rel):
    with open(os.path.join(ROOT, rel), "rb") as handle:
        return handle.read()


def read_at(rev, rel):
    """仓库里某个标签 / 提交上的文件内容（git show）；没有就回 None。"""
    out = subprocess.run(["git", "-C", ROOT, "show", "%s:%s" % (rev, rel)], capture_output=True, timeout=30)
    return out.stdout if out.returncode == 0 else None


# ---------- 纯判断（不出网，tools/test-release-tools.py 覆盖） ----------

def pick_run(runs, sha, ref=None, workflow=None):
    """一堆运行里挑要盯的那一次：提交号相同、（给了就）分支或标签名相同、（给了就）工作流名相同；
    取最先出现的（接口按时间倒序，就是最新的）。没有就回 None。"""
    for run in runs:
        if (run.get("head_sha") or "") != sha:
            continue
        if ref is not None and run.get("head_branch") != ref:
            continue
        if workflow and run.get("name") != workflow:
            continue
        return run
    return None


def verdict(run):
    """一次运行对应的退出码：0 成功；2 失败 / 取消 / 超时；还没结束回 None。"""
    if run.get("status") != "completed":
        return None
    return 0 if run.get("conclusion") == "success" else 2


def failed_steps(jobs):
    """各作业里没成功的步骤（跳过的不算）：[(作业名, 步骤号, 步骤名, 结论)]。"""
    out = []
    for job in jobs:
        for step in job.get("steps", []):
            conclusion = step.get("conclusion")
            if conclusion not in (None, "success", "skipped"):
                out.append((job.get("name") or "?", step.get("number"), step.get("name") or "?", conclusion))
    return out


def summary_lines(run, jobs):
    """结束时打印的几行：运行概况、每个作业的结论、没成功的步骤。"""
    lines = ["run %s：%s｜%s｜%s｜%s｜%s / %s" % (
        run.get("id"), run.get("name"), run.get("event"), run.get("head_branch"),
        (run.get("head_sha") or "")[:7], run.get("status"), run.get("conclusion"))]
    for job in jobs:
        lines.append("  - %s：%s / %s" % (job.get("name"), job.get("status"), job.get("conclusion")))
        for job_name, number, name, conclusion in failed_steps([job]):
            lines.append("      没成功的步骤 %s：%s → %s" % (number, name, conclusion))
    return lines


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    for item in list_runs("kynnzhou/jianji", 5):
        print(item["id"], "|", item["name"], "|", item["event"], "|", item["head_branch"], "|",
              item["status"], "|", item["conclusion"], "|", item["head_sha"][:7])
