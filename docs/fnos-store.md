# 简记 · 飞牛应用中心包准备说明

本文介绍如何在本地生成并检查飞牛应用中心包。开发者资格、证书、审核规则和公开资料要求以[飞牛开发者中心](https://developer.fnnas.com/console)当前说明为准。

## 准备环境

- Windows 开发环境和简记源码。
- fnOS 官方 `fnpack`，按飞牛官方文档选择支持签名的版本并加入 `PATH`。
- 开发者中心签发的证书及对应私钥，保存在仓库外的安全目录中。
- 用于验证安装、升级和数据恢复的 fnOS 设备及测试数据。

不要将证书、私钥、账号凭据、真实用户数据或私人联系信息提交到源码仓库。

## 生成暂存目录

从仓库根目录执行：

```powershell
powershell -ExecutionPolicy Bypass -File tools/build-fnos-store.ps1 -SkipFnpack
powershell -ExecutionPolicy Bypass -File tests/release/fnos-store.test.ps1
```

暂存目录位于 `.build/fnos-store/jianji/`。请检查包名、应用版本、最低系统版本、镜像标签、端口设置和图标；产品版本应与根目录 `VERSION` 一致。

## 构建调试包

确认所用 fnpack 支持官方文档中的无签名构建选项后，执行：

```powershell
powershell -ExecutionPolicy Bypass -File tools/build-fnos-store.ps1
```

生成的包仅供本地调试，不得送审或分发。正式签名包应在暂存目录内按官方 fnpack 命令使用已批准的证书和私钥另行生成；私钥不得通过命令历史、日志或版本库泄露。

## 提交前验证

在目标设备上检查全新安装、首次创建管理员、常用端口、停止与启动、重启、升级、备份恢复及卸载数据策略。确认应用中心显示的信息与最终包一致，并检查包内维护者公开信息、应用介绍、更新说明和真实截图。

提交前确认拥有公开展示维护者姓名、联系邮箱、头像、网站和截图内容的权利。审核与发布操作由开发者在飞牛控制台完成。
