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

- 本机未发现 Docker、Podman 或 nerdctl，因此先由 GitHub Actions 托管 Ubuntu runner 对候选提交 `a3704280f20ce3fb5318c9e65ad6d72f4afbf8b7` 做过 `linux/amd64` 真实镜像核验：[运行 49974384467](https://github.com/kynnzhou/jianji-oss/actions/runs/49974384467)。随后在多架构验证提交 `1ef2436e3d919d16012909f25ac72b26e82ca180` 上完成 ARM64 和最终清单核验：[运行 50003414060](https://github.com/kynnzhou/jianji-oss/actions/runs/50003414060)。
- 多架构运行安装 QEMU 和 Buildx，启动 runner 内随机端口的临时 Registry；分别构建并存入 `linux/amd64`、`linux/arm64` 镜像，再合并 `1.0.42` 与 `latest` 两个本地 manifest。最终清单包含且仅包含 `linux/amd64`、`linux/arm64`，`image-check.py` 返回 `IMAGE_CHECK_OK`；两个标签内容一致，manifest digest：`sha256:6f9075cfb981ecebf9a6b69dd499d66357beb0d33766dafa9eb115e7af14c2df`。
- 从同一个本地多架构 manifest 分别启动两个平台的隔离容器，并使用完整 `tools/docker-smoke.py`：amd64 与 ARM64 均通过健康和版本检查、首页与静态脚本、首个账号注册登录、笔记写入后读回；ARM64 通过 QEMU 运行，容器随后清理。基础镜像 digest、依赖哈希锁、许可证材料守卫和 Docker 静态契约也均通过。
- Syft 1.58.0 分别扫描两个架构镜像并生成 CycloneDX JSON：amd64 为 3,460 个组件，SBOM SHA-256 `8f86c0b00a25fd85739455ee939f4273fac7ee64c70a99217f379aee67fc4b0e`；ARM64 为 3,459 个组件，SBOM SHA-256 `9d4c2b9d7b2546d52705551681153340a234053a2022772e58f655cda16326bc`。
- 多架构验证文件作为 Actions artifact `docker-verification-50003414060-1` 保存，artifact SHA-256：`19c34fa7323b0c8bf5392e8b0493d2d490a3221331a3f80763f3c5f2c872b3bd`，保留至 2027-01-16。临时 Registry 在 job 结束时销毁；工作流没有登录或推送 GHCR/Docker Hub，`external_push=no`。
- 以上验证覆盖 QEMU 模拟下的 ARM64 用户态，不等价于真实 ARM 设备运行；manifest 未发布到外部 Registry，因此没有做公开仓库匿名拉取验收。

## PyMuPDF / MuPDF 对应源码

- PyMuPDF 1.28.2 sdist SHA-256：`5e0be7908a715aa20333caddd73f1d6f01e4cd0c26e869fa2dd0b7f344da2249`。
- MuPDF 1.28.2 官方源码包 SHA-256：`44075a84e329db55b9bef5f342a70fd26d69e48ad1d33cb89d9664581c641156`。
- 候选 `licenses/mupdf/upstream/` 中保存的 87 份 MuPDF 许可/NOTICE/第三方材料已与官方源码包对应成员逐字节核验。
- MuPDF 发布源码包含可构建的精简第三方源码；其 `thirdparty/README` 说明完整上游子模块的测试和辅助文件需从 Artifex 官方 Git 仓库取得。最终二进制发布仍需依据实际构建参数和 SBOM确定启用的 MuPDF/第三方原生组件，并提供适用的对应源码与声明。

## 结论

Windows 本地未签名发行候选、Android debug APK/SQLite 冷启动路径、Docker `linux/amd64` 与 `linux/arm64` 本地镜像运行、多架构 manifest 与双架构 SBOM，以及 PyMuPDF/MuPDF 官方源码归档均已完成可重复核验。Docker 公开仓库发布后的匿名拉取和正式签名 Windows/Android 发布物仍未验证；这些边界不能由本轮验证结果替代。
