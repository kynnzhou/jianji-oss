# -*- coding: utf-8 -*-
"""简记剪藏扩展 · 构建与门禁（Round32 W3）。

门禁（失败即退出非 0，CI 直接红）：
  1. manifest.json 可解析且必备字段齐全（MV3/action popup/权限三件套/图标文件存在）
  2. popup.js 过 node --check
  3. __jjCompose 纯函数单测（node 直测，@compose-start/end 标记切源）
  4. popup.html 结构断言：三个视图容器、必备 id、popup.js 已挂载
产出：dist/Jianji-Clipper.zip（--zip 指定输出路径；不传则只跑门禁）
"""
import json
import re
import subprocess
import sys
import zipfile

ROOT = "clipper"
fail = []


def check(name, ok, detail=""):
    print(("OK  " if ok else "FAIL"), name, detail if not ok else "")
    if not ok:
        fail.append(name)


# ---------- 1. manifest ----------
try:
    mf = json.load(open(f"{ROOT}/manifest.json", encoding="utf-8"))
    check("manifest.mv3", mf.get("manifest_version") == 3)
    check("manifest.popup", mf.get("action", {}).get("default_popup") == "popup.html")
    perms = set(mf.get("permissions") or [])
    check("manifest.perms", {"activeTab", "storage", "scripting"} <= perms, str(perms))
    for icon in (mf.get("icons") or {}).values():
        check(f"icon.exists {icon}", bool(__import__("os").path.exists(f"{ROOT}/{icon}")))
except Exception as e:  # noqa: BLE001
    check("manifest.parse", False, str(e))
    finish()

# ---------- 2. popup.js 语法 ----------
r = subprocess.run(["node", "--check", f"{ROOT}/popup.js"], capture_output=True, text=True)
check("popupjs.syntax", r.returncode == 0, (r.stderr or "")[:300])

# ---------- 3. compose 纯函数单测 ----------
src = open(f"{ROOT}/popup.js", encoding="utf-8").read()
m = re.search(r"/\* @compose-start \*/(.*?)/\* @compose-end \*/", src, re.S)
check("compose.markers", bool(m))
if m:
    test = """
const assert = require('assert');
""" + m.group(1) + """
const c = { url: 'https://a.b/c', selection: '第一行\\n第二行', text: 'BODY' };
assert.strictEqual(__jjCompose('selection', c), '> 第一行\\n> 第二行\\n\\n> 来源：https://a.b/c');
assert.strictEqual(__jjCompose('page', c), '> 来源：https://a.b/c\\n\\nBODY');
assert.strictEqual(__jjCompose('selection', { url: 'u', selection: '', text: 'T' }).indexOf('> 来源：'), 0,
  '无选区时 selection 模式应回退整页');
console.log('COMPOSE_TESTS_OK');
"""
    r2 = subprocess.run(["node", "-e", test], capture_output=True, text=True)
    check("compose.tests", r2.returncode == 0 and "COMPOSE_TESTS_OK" in (r2.stdout or ""),
          (r2.stderr or "")[:400])

# ---------- 4. popup.html 结构 ----------
html = open(f"{ROOT}/popup.html", encoding="utf-8").read()
for need in ("viewMain", "viewDone", "viewSettings", "noteTitle", "noteBody",
             "nbSelect", "tagRow", "tagInput", "btnSave", "btnSaveSet", "connState"):
    check(f"html.id {need}", f'id="{need}"' in html)
check("html.script", 'src="popup.js"' in html)
check("html.views", html.count('class="ph"') == 3)

# ---------- 产出 zip ----------
def finish():
    if fail:
        print("门禁失败：", fail)
        sys.exit(1)
    print("CLIPPER_GATES_OK")


finish()

if len(sys.argv) > 2 and sys.argv[1] == "--zip":
    out = sys.argv[2]
    import os
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for path, arc in [
            (f"{ROOT}/manifest.json", "manifest.json"),
            (f"{ROOT}/popup.html", "popup.html"),
            (f"{ROOT}/popup.css", "popup.css"),
            (f"{ROOT}/popup.js", "popup.js"),
            (f"{ROOT}/icons/icon16.png", "icons/icon16.png"),
            (f"{ROOT}/icons/icon48.png", "icons/icon48.png"),
            (f"{ROOT}/icons/icon128.png", "icons/icon128.png"),
        ]:
            z.write(path, arc)
    print("ZIP_OK", out)
