# updates.json 更新清单契约（v1）

> 三端客户端与发版流水线共同遵守的更新分发契约。R7 更新系统一期定稿（2026-10-01）。
> 架构与选型背景见仓库根 AUDIT.md；签名单源 `tools/gen-update-keys.py`。

## 一、清单是什么

公开仓 `jianji-release` 每个版本的 Release 里有两份文件：

- `updates.json`：版本清单（见下）
- `updates.json.sig`：对 updates.json **原始字节**的 ed25519 detached 签名（base64）

同时，updates.json + sig 会提交到公开仓 main 分支的 `latest/` 目录——这是为了走 jsDelivr CDN（国内可达）。

## 二、清单结构

```json
{
  "manifest_version": 1,
  "version": "1.0.15",
  "channel": "stable",
  "published_at": "2026-10-01T04:00:00Z",
  "notes": "发布说明（tag 说明文本）",
  "files": {
    "windows_setup": { "name": "JianJi-Setup-1.0.15.exe", "sha256": "<hex>",
                       "size": 32192098, "urls": ["<直连>", "<镜像1+直连>", "<镜像2+直连>"] },
    "fnos_fpk":      { "name": "JianJi-fnOS-1.0.15.fpk",  "...": "同上" },
    "android_apk":   { "name": "Jianji-Android-1.0.15.apk", "...": "同上" },
    "android_aab":   { "name": "Jianji-Android-1.0.15.aab", "...": "同上" }
  }
}
```

- `urls[0]` 恒为 GitHub 直连，其后为镜像前缀拼接（前缀列表在发版 workflow 的 `MIRRORS` 环境变量里维护）
- `channel` 预留（stable/beta）；客户端一期只消费 stable

## 三、客户端校验顺序（安全语义，任何一步失败必须可见并中止）

1. **取清单**：按获取链逐源/分波并发尝试（单源硬超时 5～6 秒，避免无代理丢包时无限等待），每源同时取 `updates.json` 与 `updates.json.sig`：
   `gh-proxy.com` / `gh-proxy.org`（国内直连加速，60 秒短缓存）→
   多节点 jsDelivr（`fastly` / `gcore` / `testingcf` / `cdn.jsdelivr.net`）→
   `GitHub raw(https://raw.githubusercontent.com/<owner>/jianji-release/main/…)`
2. **验签**：`ed25519.verify(内置公钥, 清单原始字节, sig)`——公钥 hex 内置三端
   （当前公钥：`48ccd9ac0449030c62cdbe9d04673682cb6ced8ba9d8e50851dc59fd23a69762`，
   来自 `update-signing.public.key`）。验签失败 = 清单被篡改，弃用该源换下一源
3. **比版本**：清单 `version` 与本端当前版本比较（语义化比较，相等/更低提示「已是最新」）
4. **下载**：按 `urls` 顺序限时切换（建议单源 15s 无进展即换），下载完本地重算 SHA-256
   与清单比对——不符删文件换下一 URL；全失败给出全部直链供手动下载
5. **安装**：校验通过才进入各自安装流程（Windows 静默安装器 / 安卓系统安装器 /
   飞牛下载落盘+指引）

> **服务器代下载怎么取回一个源（Round57，`backend/update_fetch.py`）**：清单给了 `size` 时，先向源要 1 个字节
> （限时 15 秒）——回 206 且 `Content-Range` 里的总长等于清单 `size` 才分段，答得含糊或不支持就照旧单连接；
> 大小不符的源（比如加速站缓存了别的版本）立刻弃用，不必下完才发现。支持分段的源开 4 段并行
> （实测加速站开到 6 条会回 429），任何一段失败则整个源弃用、换下一个 `urls`。有两种情况退回单连接、
> 把同一个源再试一遍：被限流（429）；探测时认分段、真要某一段时却回整包（200，这样的源分段之前一直能用）。
> 完整性口径不变：落盘后仍对整文件重算 SHA-256 与清单比对。
> 起因是 2026-12-13 的实测：国内单连接下 63.6 MB 的安卓包要 7 分钟上下，4 段并行约 1–2 分钟。

> 为什么镜像敢用不可信的第三方：清单有 ed25519 验签 + 包体有 SHA-256，
> 镜像只是管道，任何篡改两层都会拦下（R7 方案「三层防线」）。

## 四、生成与签名单源

发版 workflow 调 `tools/make-updates-json.py`（私钥来自 secrets `UPDATE_SIGN_KEY`）；
本地可用 `tools/test-updates-json.py` 做签名→验签→防篡改的往返自检。
密钥对生成/轮换：`uvx --with pynacl python tools\gen-update-keys.py`
（私钥文件 `update-signing.key` 已 gitignore，轮换时同步换 secrets 与三端内置公钥）。

**CDN 清洗是发版必做步**：jsDelivr 对 `@main` 分支文件缓存最长 12h，不清洗则
三端（Web 后端与安卓的首选源都是 jsDelivr）查不到新版本、均报「已是最新」
（1.0.20 实测踩坑）。发版 workflow 已在清单推送后自动调
`https://purge.jsdelivr.net/gh/<PUBLIC_REPO>@main/latest/updates.json[.sig]`；
手动补救：浏览器/curl 直访上述 purge 地址即可（无需鉴权）。

## 五、客户端内置公钥的更新方式

公钥随客户端代码发布（更新公钥的那一版客户端本身由**旧公钥或安卓签名**背书——
安卓侧以 APK 签名为根，Web 端以后端下发的 update-check 响应为准，后端内置同一公钥）。
紧急轮换路径：新密钥对 → 发一版带新公钥的客户端 → 之后换 secrets 私钥。
