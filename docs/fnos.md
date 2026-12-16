# fnOS / FPK 打包说明

简记使用 Docker FPK 在 fnOS 上运行。普通 Docker 主机的部署方式见 [Linux 部署](linux.md)。

## 包含内容

- `packaging/fnos/`：手动安装版 FPK 模板。
- `packaging/fnos-store/`：应用中心包模板。
- `tools/build-fnos.ps1` 与 `tools/build-fnos-store.ps1`：生成隔离暂存目录并调用官方 `fnpack`。
- `Dockerfile`：Linux 容器镜像定义。

数据保存在 fnOS 为应用分配的持久化目录。升级会替换应用程序和容器镜像；卸载时请按平台提示选择是否保留数据。正式部署前应先备份并确认能恢复。

## 构建手动安装包

在 Windows 上安装 fnOS 官方 `fnpack`，并确保 `fnpack` 命令在 `PATH` 中。仓库根目录执行：

```powershell
powershell -ExecutionPolicy Bypass -File tools/build-fnos.ps1
```

只生成可检查的暂存目录，不执行 FPK 构建：

```powershell
powershell -ExecutionPolicy Bypass -File tools/build-fnos.ps1 -SkipFnpack
```

构建前脚本会检查 `VERSION` 与包内版本一致。静态契约检查：

```powershell
powershell -ExecutionPolicy Bypass -File tests/release/fnos.test.ps1
```

## 构建商店包

使用官方当前版本的 `fnpack`，并依照飞牛开发者文档配置证书。先生成暂存目录：

```powershell
powershell -ExecutionPolicy Bypass -File tools/build-fnos-store.ps1 -SkipFnpack
powershell -ExecutionPolicy Bypass -File tests/release/fnos-store.test.ps1
```

确认包名、版本、最低系统版本、镜像标签和图标后，再运行脚本构建。签名私钥、证书和商店账号凭据必须保存在仓库外。无签名调试包不能提交到应用中心。

## 发布前验证

请在目标 fnOS 版本和设备架构上检查全新安装、首次注册、健康状态、停止与启动、重启、升级、备份恢复及卸载保留数据。确认实际服务版本与 `VERSION` 一致后，再分发安装包。

商店提交还需依据[飞牛开发者中心](https://developer.fnnas.com/console)的最新要求核对应用说明、截图、包签名和开发者公开信息。只有在明确拥有公开权的情况下，才填写维护者名称、联系方式或网站。
