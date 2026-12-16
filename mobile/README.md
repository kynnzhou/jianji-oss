# 简记 Android 客户端

简记客户端基于 Flutter，支持手机和平板布局。客户端可离线编辑，并与简记服务器同步笔记；首次使用时需要输入服务器地址和账号。

## 开发环境

安装 Flutter stable、Android SDK 和项目构建所需的 JDK。运行 `flutter doctor` 确认环境已就绪，再从本目录执行：

```bash
flutter pub get
flutter analyze
flutter test
flutter run
```

修改 Drift 数据库 schema 后运行：

```bash
dart run build_runner build --delete-conflicting-outputs
```

## 构建

调试包可使用 Flutter 的常规 debug 构建。生成正式 APK/AAB 时，在仓库根目录执行：

```powershell
powershell -File tools/build-android.ps1
```

脚本从根目录的 `VERSION` 读取产品版本，输出到 `mobile/dist/`。正式构建需要本地 Android 签名配置；将 `key.properties` 与 keystore 保存在安全位置，不要提交到版本库。没有正式签名材料时，可直接用 Flutter 构建 debug 包进行开发验证。

## 结构

```text
lib/
  core/       主题、网络客户端、模型与通用工具
  data/       本地 Drift 数据库
  sync/       与服务端同步及冲突处理
  features/   登录、笔记、搜索、回收站、历史记录等页面
```

服务端接口与同步约定见 [`docs/sync-protocol.md`](../docs/sync-protocol.md)。
