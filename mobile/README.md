# 简记 · 安卓/平板客户端（jianji_mobile）

简记笔记应用的 Android 客户端（Flutter，后续可复用同库出 iOS）。手机 + 平板自适应，离线可写，走简记服务器既有的会话 token + 增量同步协议，**后端零改动**。

## 环境（本机已配）

- Flutter 3.50.1 stable / Dart 3.14，装于 `D:\dev\flutter-sdk`（2026-11-30 由 3.47.5 升级；3.50 起 Material 组件库改为独立的 `package:material_ui`，全仓 import 已迁移）
- JDK 17（`D:\dev\jdk-17.0.20.1+1`）、Android SDK 36（`D:\dev\android-sdk`）
- 国内镜像：`PUB_HOSTED_URL`/`FLUTTER_STORAGE_BASE_URL`=flutter-io.cn；Gradle 依赖走阿里云、发行包走腾讯镜像（`~/.gradle/init.d/aliyun-mirror.gradle` + wrapper 指向腾讯）；`sqlite3` 编译钩子配 `source: system` 走随包系统库（零 GitHub 下载）
- 模拟器 AVD：`jianji_phone`；调试连本机服务用 `http://10.0.2.2:8008`

## 常用命令

```bash
flutter pub get
flutter analyze                         # 静态检查（应零告警）
dart run build_runner build --delete-conflicting-outputs   # 改 Drift schema 后重新生成
flutter run -d emulator-5554            # 调试运行
flutter test integration_test/m0_flow_test.dart -d emulator-5554 \
  --dart-define=TUSER=<账号> --dart-define=TPASS=<密码>     # 集成测试（凭据运行时注入，不落盘）
```

正式签名产物（读根 `VERSION` 对齐版本，不自动递增）：

```powershell
powershell -File ../tools/build-android.ps1   # 出 mobile/dist/Jianji-Android-<版本>.{apk,aab}
```

## 架构

```
lib/
  core/        theme.dart(M3令牌镜像前端) · api_client.dart(Dio+X-Auth-Token) · models.dart · tags.dart(标签工具单一源)
  data/        app_database.dart(Drift：Notes/Notebooks/ConflictNotes 镜像表)
  sync/        sync_engine.dart(全量对账保脏 + delta回写 + in-flight补发 + stale→冲突副本)
  features/    auth(登录/服务器配置/token存储) · notes(列表/编辑/抽屉) · search · trash · revisions · sync(同步面板)
```

- **鉴权**：`POST /api/auth/login {mode:"token"}` → 64hex token 存 Android Keystore（flutter_secure_storage）；请求头 `X-Auth-Token`（不受 CSRF 约束）。
- **同步**：`GET /api/notes` 全量对账 + `POST /api/notes/sync` delta 回写；服务端 `updated_at` 单调守卫丢弃陈旧写，客户端把被丢弃内容存冲突副本并弹「保留两份/用我的覆盖/丢弃」，绝不静默丢。
- **断点**：<600 单栏 Navigator；600-839 双栏；≥840 三栏（侧栏常驻 + 列表 + 编辑分屏）。

## 签名与密钥

release 用 `jianji-release.keystore` 正式签名，口令存 `android/key.properties`（**已 gitignore，绝不入库**）。密钥备份与重建见知识库《简记安卓签名密钥备份》。缺 key.properties 时构建回落 debug 签名，保证他人 clone 可构建。

## 里程碑

M0 登录/token/冷启恢复 · M1 离线写/同步/冲突 · M2 搜索/标签/笔记本/深色/双栏 · M3 回收站/版本历史/冲突处置 · M4 附件上传/预览/三栏/手势 · M5 签名 APK+AAB/版本对齐。每里程碑均 `integration_test` 真机实测通过。详见 `../design/android-flutter-client.md`。
