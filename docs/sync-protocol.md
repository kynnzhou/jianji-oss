# 简记同步协议（服务端 ⇄ Web 前端 ⇄ 安卓客户端）

> 三方共同实现的契约。改任何一侧同步代码前先读本页——两侧语义漂移已各造成过一次
> 真实缺陷（R6 P1：安卓清脏守卫移植丢失，在途编辑被静默吃掉）。关键常量由
> `tests/release/audit-regressions.test.ps1` 的静态契约闸钉住，漂移即发版红。

## 单批上限

- 服务端 `SYNC_MAX_BATCH_ITEMS = 500`（backend/main.py）：`upsertNotes` / `upsertNotebooks` /
  `deleteNoteIds` / `deleteNotebookIds` 各 ≤500 且合计 ≤500，超出 413。
- 安卓 `_maxBatchItems = 500`（mobile/lib/sync/sync_engine.dart）：按
  笔记 upsert → 笔记删 → 本 upsert → 本删 的顺序分配预算切片，循环发送直到无脏行。
- Web 端增量队列逐笔保存，天然远小于该值。

## LWW 裁决（服务端权威）

- 每条笔记带 `updatedAt`；SQL 级守卫 `notes.updated_at <= excluded.updated_at` 才放行
  （相等 = 后来者胜）。
- 客户端时钟超前会被钳到服务端当前时刻（`_sync_timestamp`，双向 clamp）——
  未来时间戳不得让该笔记后续的真实编辑永久 stale。
- id 属于其他用户 → 跳过不报错不覆写；回收站中的笔记不接受 upsert（防陈旧设备偷换内容）。
- 单条畸形数据进 `rejected` 回显（SAVEPOINT 回滚该条），绝不让整批 500 回滚
  ——否则该账号同步通道永久卡死。

## 客户端清脏契约（防丢改动，R6 P1 的核心教训）

- **发送前**取脏行快照；**响应后清脏必须带「自快照以来未被改过」守卫**：
  - 安卓：`WHERE id = ? AND updated_at = 快照.updatedAt`（墓碑行另比 deleted；笔记本无
    updated_at，upsert 比 name、墓碑比 deleted）。
  - Web（store.js）：clear-before-send——保存前置脏并清空 `taken`，失败时全量加回。
- 未命中守卫的行保持 dirty，同一轮或下一轮以最新内容重发。
- stale 冲突：本机内容先存冲突副本（宁多存不丢），再拉服务端权威版覆盖镜像。

## 会话失效

- 任一同步请求 401 → 安卓触发 `onUnauthenticated`（只清凭据、保留镜像，重登后 reconcile 对账）；
  Web 由 api.js 统一收敛到 `handleSessionExpired`（boot 探测期的 401 不触发已登录态清扫）。

## 修改清单

改本协议任何一条时，同步动：`backend/main.py`（sync_notes）、
`mobile/lib/sync/sync_engine.dart`、`frontend/store.js`，并跑
`tests/release/audit-regressions.test.ps1` + 后端 `tests.test_api` + `flutter test`。
