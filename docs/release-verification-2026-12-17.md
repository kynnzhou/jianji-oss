# 2026-12-17 发行前核验记录

本页记录 v1.0.42 开源候选的发行前实测范围。产物和 SBOM 保存在本机隔离证据目录，不随源码仓库分发；正式发布前应对最终签名/发布产物重新生成并绑定哈希。

## Windows

- 从公开候选当前提交 `b75feece462ffde9ef436385eda2380eac26ab18` 的完整源码归档 clean build PyInstaller onedir，PyInstaller 版本 6.22.3；Inno Setup 6.7.3 生成未签名安装包。安装包 `JianJi-Setup-1.0.42.exe`（37,007,960 bytes）SHA-256：`131688809548c553e4ca8fac8468d9beda2c75a9a1798c00153311f96ca88377`；主程序 `jianji.exe`（9,855,723 bytes）SHA-256：`a0a962ab20a63f6b48fe4e6c53441366453a2a2495edda021c16d2a8ba015b58`。
- 最新 onedir 使用临时数据目录、loopback 随机端口完成 `/api/health` smoke，返回 `{"ok":true,"hasUsers":false,"v":1,"appVersion":"1.0.42","schemaVersion":3}`；子进程随后停止。Inno Setup 安装包未实际安装，避免触发计划任务/防火墙变更。
- 使用 Syft 1.58.0 对该 onedir 生成 CycloneDX 1.7 JSON，137 个组件，source version `1.0.42+b75feece`；SBOM SHA-256：`0ff94ba6a47e2db33b7516dcb2cf127b0fc71654c8c042cae3c138ac093c3ebb`。629 项文件级清单（627 个 onedir 文件、安装包、SBOM）SHA-256：`fc19f6df4c1793c1dbdddab76c73e7d5eec2a68d7415e64690924bca0a5d8b27`。
- 本地构建未使用 Authenticode 证书；安装包不能作为正式发布签名产物。

## Android

- 使用最终第三方声明重建 debug APK，版本 `1.0.42 (10042)`；重建法律资产 APK SHA-256：`a239d8d5b3ad9ad5979332554ad82a352e03ef334a015840a38ada5922215506`。APK `assets/legal/` 共 354 个文件，与候选材料逐字节一致；13 个 ELF 原生库及三种 ABI 的 `libsqlite3.so` 已记录哈希。
- SQLite 冷启动烟测使用同一构建链生成的 debug APK（SHA-256：`5f8d71e63a4093d43186b0f05fb0381e682b53674a26d0bb812f36e611794e6d`）：在全新 Android 16/API 36 AVD 中安装，SQLite migration 通过；首次写入/读取成功，强制停止应用后重新启动仍读回 `sqlite-write-read-persist-20261217`，`user_version=3`。重建法律资产 APK 与 smoke APK 的 354 个法律资产逐字节一致。
- Flutter runtime/non-dev 依赖图含 137 个包、20 个直接 runtime roots；Gradle `releaseRuntimeClasspath` 解析成功。
- 生成的 CycloneDX 运行清单包含上述 137 个 Flutter runtime 组件和 APK 内 13 个 ELF 库，根 APK SHA-256 为 `a239d8d5b3ad9ad5979332554ad82a352e03ef334a015840a38ada5922215506`（该值为清单生成脚本的输入 APK；正式发布应重新生成）。该清单明确标注未合并 Gradle/Maven 组件、为 debug APK，不是正式发布 SBOM。

## Docker

- 本机未发现 Docker、Podman 或 nerdctl，未找到可用的远程构建 runner。没有安装软件、启动服务、改防火墙或执行真实镜像构建。
- Dockerfile 的静态契约、许可证材料接线和 fnOS Docker 构建上下文契约已通过；真实镜像 OS 包、基础镜像运行内容、容器健康和镜像 SBOM仍需在有 Docker BuildKit/buildx 的隔离构建机完成。

## PyMuPDF / MuPDF 对应源码

- PyMuPDF 1.28.2 sdist SHA-256：`5e0be7908a715aa20333caddd73f1d6f01e4cd0c26e869fa2dd0b7f344da2249`。
- MuPDF 1.28.2 官方源码包 SHA-256：`44075a84e329db55b9bef5f342a70fd26d69e48ad1d33cb89d9664581c641156`。
- 候选 `licenses/mupdf/upstream/` 中保存的 87 份 MuPDF 许可/NOTICE/第三方材料已与官方源码包对应成员逐字节核验。
- MuPDF 发布源码包含可构建的精简第三方源码；其 `thirdparty/README` 说明完整上游子模块的测试和辅助文件需从 Artifex 官方 Git 仓库取得。最终二进制发布仍需依据实际构建参数和 SBOM确定启用的 MuPDF/第三方原生组件，并提供适用的对应源码与声明。

## 结论

Windows 本地未签名发行候选、Android debug APK/SQLite 冷启动路径和 PyMuPDF/MuPDF 官方源码归档均已完成可重复核验。Docker 真实构建和正式签名 Windows/Android 发布物仍受环境或凭据边界限制；这些限制不能用静态契约或 debug 产物替代。
