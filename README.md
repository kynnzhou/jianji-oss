# 简记（JianJi）

简记是一款可自行部署的多用户 Markdown 笔记应用。通过浏览器管理笔记本、标签、附件和回收站；也提供 Android 客户端，可离线编辑并与自己的服务器同步。管理员可以按需配置 AI 服务。

## 使用方式

- [Docker 部署](docs/linux.md)：适用于 Linux 服务器、NAS 和其他 Docker 主机。
- [Windows 安装包与本地构建](docs/release.md)：构建 Windows 程序和安装包。
- [fnOS 部署与打包](docs/fnos.md)：在飞牛 NAS 上运行或构建 FPK。
- [飞牛应用中心上架说明](docs/fnos-store.md)：个人开发者的商店包准备流程。
- [Android 客户端](mobile/README.md)：开发、测试和构建客户端。

全新安装后，第一个注册账号会成为管理员。笔记和附件保存在部署主机上；请按部署方式配置持久化存储并定期备份。

## 项目结构

| 目录 | 内容 |
|---|---|
| `backend/` | FastAPI 服务端、SQLite 数据库与 API |
| `frontend/` | 原生 JavaScript 网页端，无前端构建步骤 |
| `mobile/` | Flutter Android 客户端 |
| `deploy/` | Docker Compose 部署文件 |
| `packaging/` | fnOS FPK 模板 |
| `tools/` | 本地运维、构建与维护工具 |
| `tests/`、`backend/tests/` | 前端、后端、浏览器和部署契约检查 |
| `docs/` | 部署、开发与协议说明 |

## 本地开发

后端需要 Python 和 `uv`，前端测试需要 Node.js；Android 开发还需 Flutter、Android SDK 与 JDK。

```powershell
cd backend
uv venv .venv
uv pip install -r requirements.txt
cd ..
.\release.ps1 -VerifyOnly -AllowDirty
```

验证脚本会运行项目现有的后端、前端、浏览器和平台契约检查，不生成安装包。首次运行时可能需要安装 Node.js 测试依赖。Android 单测由 Flutter 环境可用时运行。

不同平台的构建依赖和操作步骤见上方对应指南。不要把本机配置文件、签名私钥、运行数据库或用户数据提交到仓库。

## 参与贡献

请先阅读[贡献指南](docs/CONTRIBUTING.md)。报告安全问题时，请按[安全问题报告](docs/SECURITY.md)私下联系维护者。

## 许可证

本项目源码采用 GNU Affero General Public License v3.0（AGPL-3.0-only），完整条款见 [LICENSE](LICENSE)。第三方组件另受其各自许可证约束；主要依赖及发行前需补齐的核查项见 [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md)。
