# 参与简记开发指南（CONTRIBUTING）

感谢关注并参与简记（Jianji）的开发。简记是一个自托管、多端同步的个人知识库（Python FastAPI + SQLite 后端、无构建原生 JS Web 前端、Flutter 安卓客户端）。

## 一、项目结构与架构约定

| 目录 | 技术栈 | 说明 |
|---|---|---|
| `backend/` | Python 3 / FastAPI / SQLite / FTS5 | 数据存储、鉴权、同步、搜索、AI 代理、开放 API、远程 MCP、导入导出 |
| `frontend/` | 原生 ES2020 JS / CSS（无构建） | FastAPI 直接静态伺服；Service Worker 网络优先兜底（`frontend/sw.js`） |
| `mobile/` | Flutter / Dart / Drift / Riverpod | 安卓客户端，本地 SQLite 镜像 + 增量同步 |
| `tests/` | Node.js `node:test` / Playwright / PowerShell | 前端纯函数/浏览器测试、发布契约门禁 |
| `tools/` | Python / PowerShell | 镜像自检、SBOM 与校验和生成、服务与构建脚本 |
| `docs/` | Markdown | 协议、发版、部署与使用说明 |

## 二、本地开发与验证

### 1. 后端

```bash
# 使用项目虚拟环境运行测试（串行执行，勿并发写共享测试库）
backend/.venv/Scripts/python.exe -m unittest discover -s backend/tests -v
```

新增测试类若需要管理员身份，请复用已有 `ADMIN_H`，不要重复登录管理员账号（每用户并发会话上限为 10，超出会挤掉共享测试会话）。

### 2. Web 前端

```bash
# 语法检查与前端测试
node --check frontend/<修改的文件>.js
node --test tests/frontend/*.test.cjs
```

修改前端静态资源（新增/改动 JS/CSS）后，必须同步更新 `frontend/sw.js` 的 `ASSETS` 清单并递增 `CACHE` 版本号（并同步钉住该版本号的前端测试文件）。

### 3. 安卓客户端（`mobile/`）

Flutter 命令必须**串行**执行，切勿在构建或测试期间并发运行 `flutter analyze` 或 `build_runner`：

```bash
cd mobile
flutter analyze
flutter test
```

### 4. 发布契约与 SBOM 校验

```powershell
# 校验 SBOM 与依赖锁一致
backend/.venv/Scripts/python.exe tools/gen-sbom.py --requirements backend/requirements-locked.txt --output sbom.cdx.json
backend/.venv/Scripts/python.exe tools/gen-sbom.py --requirements backend/requirements-locked.txt --verify sbom.cdx.json
```

涉及发版/部署/更新逻辑时，还需运行 `tests/release/` 下对应的契约门禁脚本。

## 三、代码硬性规范

1. **单组件文件上限 300 行**：Web 前端单个 `.js` 文件与安卓单个 `.dart` 组件文件不超过 300 行（不含纯样式/类型声明）。若目标文件已接近 300 行，先按职责拆分独立模块再增加功能。
2. **单一数据源（Single Source of Truth）**：
   - 多处共用的纯函数统一收口到唯一文件（Web 放 `frontend/shared.js` / `core.js` / `ui.js`，安卓放 `mobile/lib/core/`）。
   - 新增「某类特殊条件/过滤分支」时，先全局检索同类调用点并收口成一个函数，再补纯函数/结构守卫单测防止后续漏改。
3. **版本号与发版红线**：
   - 任何 PR **不得**自动递增 `VERSION` 或五处同步版本号（由维护者在发版时统一决定）。
   - 不得修改或覆盖已公开的 Release / Tag 资产。
4. **UI 改动规范**：
   - 修改界面前先阅读对应真实组件源码与 CSS，复用既有设计变量与交互约定（鼠标全流程可达、键盘作加速器、操作反馈与触发在同一可见区域、误触低成本、Esc 取消）。
   - 页面文案使用面向普通用户的业务术语，避免把内部表名、变量名或实现细节直接暴露给用户。

## 四、AI 辅助 / AI 生成 PR 规范

欢迎在开发过程中合理使用 AI 编程工具，但提交者本人对 PR 的每一行代码负完全责任。提交含 AI 辅助生成内容的 PR 必须满足：

1. **如实披露**：在 PR 描述中注明是否使用了 AI 辅助以及人工审查与修改的范围。
2. **先理解再提交**：禁止提交未经逐行阅读、无法解释原理或脱离真实代码上下文的补丁。
3. **必须本地实测**：所有新增/修改逻辑必须有对应单测，并在 PR 中贴出真实运行命令与通过结果；禁止编造测试输出、跳过失败用例或通过删改既有守卫断言来“凑绿”。
4. **拒绝无关噪声**：不要夹带全仓格式化、无关重构或未经确认的依赖升级与文档重写。

## 五、提交信息约定

Commit 标题使用约定前缀：`feat:`（新功能）、`fix:`（修复）、`chg:`（变更）、`refactor:`（重构）、`docs:`（文档），标题简明清晰，正文列出关键改动点与验证结论。
