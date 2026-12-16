# Windows 本地构建与验证

本指南介绍从源码验证和构建 Windows 版本。产品版本号来自仓库根目录的 `VERSION`；构建脚本不会自动递增版本号。

## 环境准备

安装 Python、`uv`、Node.js 和 Inno Setup 6。需要运行 Android 检查时还需 Flutter、Android SDK 与 JDK。

在仓库根目录准备后端环境：

```powershell
cd backend
uv venv .venv
uv pip install -r requirements.txt
cd ..
```

运行现有验证（不生成安装包）：

```powershell
.\release.ps1 -VerifyOnly -AllowDirty
```

脚本会在需要时安装 Node 测试依赖，并运行后端、前端、浏览器、部署契约和可用的 Android 检查。部分浏览器测试需要 Playwright 浏览器；首次执行时按错误提示安装对应浏览器。

## 构建 Windows 版本

确保后端虚拟环境和 Inno Setup 6 已安装，再从项目根目录执行：

```powershell
.\release.ps1
```

脚本会运行验证，创建隔离构建环境，生成 Windows 程序与安装包，并写入 SHA-256 清单。主要产物位于 `backend/dist/` 与 `installer/`。

版本号必须由维护者明确确定并同步到对应平台配置。签名密钥、真实生产数据和本机配置文件不要提交到仓库。

安装包会注册开机启动、每日备份和健康检查任务。后台任务使用 Windows `LocalService`（SID `S-1-5-19`）服务账户与标准权限运行；普通开发者无需改动系统任务或防火墙即可执行 `-VerifyOnly` 验证。

## Docker 与 fnOS

Docker 部署见 [Linux 部署](linux.md)；飞牛包构建见 [fnOS 打包说明](fnos.md)。构建 fnOS FPK 需要从 fnOS 官方渠道单独取得 `fnpack`。
