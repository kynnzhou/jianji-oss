# 第三方组件与许可证

此清单覆盖源码仓库中能确认的主要直接运行依赖和随应用分发的前端组件。版本以对应锁文件或随包文件为准。传递依赖、平台系统库和构建工具可能另有许可证；对外分发安装包或容器镜像前，维护者仍需依据实际产物生成完整依赖清单并保留相应版权声明与许可证文本。

## 已保留的许可材料

`licenses/` 保存上游许可原文、版权声明和来源记录，不改变这些组件的独立许可。`licenses/FILES-SHA256.json` 可用于核对材料是否缺失或被改动；运行 `python tools/test-license-materials.py` 检查文本哈希、锁定依赖对应关系及三端打包入口。

- `licenses/python/PYTHON-SOURCES.json`：37 个锁定包的官方归档及许可文件来源；36 个 sdist 和 1 个 Windows wheel 的哈希均匹配锁文件（自 1.0.45 起已移除 AGPL 协议的 PyMuPDF/MuPDF，改用宽松协议的 `pypdfium2==5.15.2`）。
- `licenses/web/WEB-SOURCES.json`：前端资源、CodeMirror/Lezer、可确认版本的 Mermaid 内嵌依赖及字体许可材料。两个 WOFF2 的精确上游二进制版本尚未确立；本地文件哈希只是指纹，不是来源认证。Mermaid 无版本内嵌依赖仍需按实际 bundle 核对。
- `licenses/android/SOURCES.json`：172 个托管包的许可文本和 Flutter SDK/Material Icons 许可。其中 164 项为包缓存名称/版本对应，未认证原始归档哈希；8 项官方归档已匹配锁文件。覆盖范围含开发包和非 Android 平台包，不是 APK 的实际依赖闭包。

Windows 打包配置、Dockerfile 和 Android Gradle 配置均显式收录根目录 `LICENSE`、本说明及 `licenses/`。Android 放入 APK 的 `assets/legal/`；这项配置不替代对最终安装包、镜像及原生库的发行核验。

## 服务端运行依赖

| 组件 | 锁定版本 | 许可证 |
|---|---:|---|
| FastAPI | 0.141.1 | MIT |
| Starlette | 1.7.0 | BSD-3-Clause |
| Uvicorn | 0.52.1 | BSD-3-Clause |
| PyYAML | 6.0.3 | MIT |
| argon2-cffi | 25.1.0 | MIT |
| pypdfium2 | 5.15.2 | Apache-2.0 / BSD-3-Clause（含 PDFium BSD-3-Clause） |
| PyNaCl | 1.5.0 | Apache-2.0 |
| MCP Python SDK | 2.2.0 | MIT |

**PDF 解析组件说明（1.0.45 起）：** 服务端已将原 AGPL-3.0 / 商业双许可的 PyMuPDF 替换为宽松许可的 `pypdfium2==5.15.2`，不再捆绑或依赖 MuPDF 原生引擎。`pypdfium2` 5.15.2 官方源码归档（`pypdfium2-5.15.2.tar.gz`，SHA-256 `0185193bbdf0cc39f0bf31954c25f12edb81048bcb628ea4fc3dccf8d2ce2aef`，已与 `backend/requirements-locked.txt` 核对一致）内的全部上游许可文本已收录在 `licenses/python/pypdfium2/`。详见 [`docs/corresponding-source.md`](docs/corresponding-source.md)。

## Web 前端与资源

| 组件 | 版本 / 文件 | 许可证 |
|---|---|---|
| Highlight.js | `frontend/vendor/hljs.min.js` | BSD-3-Clause（文件头声明） |
| Mermaid | `frontend/vendor/mermaid/mermaid.min.js` | MIT；随文件保留的第三方许可块还包含以下依赖声明 |
| DOMPurify | Mermaid bundle 内 | Apache-2.0 与 MPL-2.0（bundle 许可块） |
| Lodash | Mermaid bundle 内 | MIT（bundle 许可块） |
| Cytoscape helpers / included utilities | Mermaid bundle 内 | MIT（bundle 许可块） |
| KaTeX | `frontend/vendor/katex/` | MIT |
| CodeMirror 6 / Lezer | 源码构建的 `frontend/cm6.bundle.js` | MIT；依赖版本与许可证字段见 `package-lock.json` |
| Inter Variable、JetBrains Mono Variable | `frontend/vendor/*.woff2` | SIL Open Font License 1.1 |

Mermaid 文件包含其依赖的版权和许可片段，应随分发继续保留。CodeMirror bundle 由本项目脚本生成；修改或重建时应确保所需许可声明仍可获得。

## Android

`mobile/pubspec.lock` 有 180 个锁定项：8 个 Flutter SDK 包、172 个托管包；`flutter pub deps --json` 显示 20 个直接运行依赖和 144 个非开发依赖图节点，另有 36 个开发依赖节点。172 个托管包均已将其许可原文纳入 `licenses/android/`，对应包名、版本、锁文件 checksum、来源类型与文本 SHA-256 见 `licenses/android/SOURCES.json`。对 164 个缓存包，仅核对了缓存中的 pubspec 名称/版本，未验证原始归档哈希；其余 8 个官方归档哈希与锁文件一致。

| 组件 | 版本 | 许可证 |
|---|---:|---|
| `material_ui` | 1.11.1 | BSD-3-Clause |
| `flutter_riverpod` | 3.4.3 | MIT |
| `dio` | 5.11.1 | MIT |
| `flutter_secure_storage` | 11.2.0 | BSD-3-Clause |
| `shared_preferences` | 2.5.5 | BSD-3-Clause |
| `drift` | 2.35.0 | MIT |
| `drift_flutter` | 0.3.1 | MIT |
| `image_picker` | 1.2.3 | Apache-2.0 |
| `markdown_widget` | 2.3.2+8 | MIT |
| `url_launcher` | 6.3.2 | BSD-3-Clause |
| `cryptography` | 2.9.0 | Apache-2.0 |
| `path_provider` | 2.1.6 | BSD-3-Clause |
| `open_filex` | 4.7.0 | BSD-3-Clause |
| `package_info_plus` | 10.2.2 | BSD-3-Clause |
| `share_plus` | 13.3.1 | BSD-3-Clause |
| `receive_sharing_intent` | 1.9.0 | Apache-2.0 |
| `local_auth` | 2.3.0 | BSD-3-Clause |
| `record` | 7.1.1 | BSD-3-Clause |
| `connectivity_plus` | 6.1.5 | BSD-3-Clause |

Android 平台实现包的锁定版本及许可证文本初核如下：

| 组件 | 版本 | 许可证 |
|---|---:|---|
| `flutter_plugin_android_lifecycle` | 2.0.35 | BSD-3-Clause |
| `image_picker_android` | 0.8.13+23 | Apache-2.0 |
| `local_auth_android` | 1.0.56 | BSD-3-Clause |
| `path_provider_android` | 2.3.1 | BSD-3-Clause |
| `record_android` | 2.2.0 | BSD-3-Clause |
| `shared_preferences_android` | 2.4.28 | BSD-3-Clause |
| `url_launcher_android` | 6.3.33 | BSD-3-Clause |
| `jni` | 1.0.3 | BSD-3-Clause |
| `jni_flutter` | 1.0.3 | BSD-3-Clause |

传递包的自动分类只能用于定位；部分许可证文件带有额外第三方声明，尚未逐项复核，因此不能把扫描分类当成最终清单。

SQLite 相关锁定包的 Dart 代码许可如下：`sqlite3` 3.6.0、`sqlite3_flutter_libs` 0.6.0+eol 与 `sqlcipher_flutter_libs` 0.7.0+eol 均带 MIT 许可证文本；后两个版本的上游说明称其不再提供原生库。`sqlcipher_flutter_libs` 的许可证文件还附有 OpenSSL Apache-2.0 许可文本。候选采用 `sqlite3` 3.6.0 默认的版本锁定预编译原生 SQLite；其 hook 校验下载文件 SHA-256，上游说明每个 native build 提供 CycloneDX SBOM。隔离副本的 Android debug APK 构建确认三个 ABI 均包含 `libsqlite3.so`；构建 hook 选择 `dynamic_loading_bundle`，字体及 Flutter `NOTICES.Z` 也存在。新 APK 的 `assets/legal/` 共 354 个文件（根许可证、本文及 `licenses/` 下 352 个文件），均与候选内容逐字节一致。随后在全新、独立的 Android 16/API 36 AVD 中安装同一 APK，SQLite migration 通过；应用首次写入并读回成功，强制停止进程后重新启动仍读回标记值 `sqlite-write-read-persist-20261217`，设备内 `user_version=3`。该验证覆盖此 debug APK 的许可证资产、SQLite 库和应用层持久化路径，不替代正式签名 APK/AAB 的完整 SBOM/原生依赖核验。Flutter runtime/non-dev 依赖图为 137 个包、20 个直接运行根；Gradle `releaseRuntimeClasspath` 解析成功。

锁文件还包含开发/构建依赖及非 Android 平台插件，不能直接代表 APK 的实际依赖闭包。Flutter SDK 附带的许可证文本为 BSD-3-Clause；`material_ui` 1.11.1 许可证文本同为 BSD-3-Clause。`uses-material-design: true` 会使用 Flutter SDK 的 Material Icons 字体；SDK 随字体提供的许可为 CC BY 4.0。隔离副本重建的 Android debug APK 已确认该原文位于 `assets/legal/licenses/android/materialicons_license.txt`，且与候选文件逐字节一致。另一个前次测试 APK 未包含新加的 `assets/legal/`，不作为本次资产验证证据；上述 debug APK 验证也不替代正式发行物完整 SBOM/原生依赖核查。

## 构建依赖与传递依赖

- Python 运行依赖和传递依赖版本由 `backend/requirements-locked.txt` 锁定，共 37 项（含平台条件依赖）。`licenses/python/PYTHON-SOURCES.json` 记录 36 个官方 sdist 及 pywin32 的官方 Windows wheel；归档哈希均在锁文件中，许可原文已收集。此材料不等于各平台 wheel 内嵌原生依赖已全部核验。
- Web 测试及构建依赖由 `package-lock.json` 锁定，共 51 项：48 项元数据标为 MIT，3 项 Playwright 包标为 Apache-2.0。`licenses/web/WEB-SOURCES.json` 为 25 项保存许可全文；另有 26 个 esbuild 平台包的 npm tarball 未带许可全文。锁文件含平台可选项；最终仍须按实际构建闭包及随应用分发的 bundle 核对声明和许可文本。
- Android 依赖版本由 `mobile/pubspec.lock` 锁定；该文件本身不含完整许可证结论，也不等于 APK 物料清单。
- PyInstaller 构建依赖为 GPL-2.0 with Bootloader Exception；仅作为构建工具使用。若分发其生成物，仍应检查对应版本和生成物条款。
- Docker 基础镜像、操作系统软件包和平台构建工具须按最终产物单独核对。

**公开发行检查：** 本项目源码采用 AGPL-3.0-only（完整条款见仓库根目录 `LICENSE`）。此清单不是完整 SBOM；发行可执行安装包、Android 客户端或容器镜像前，仍须按各自实际产物补齐第三方组件、原生库、基础镜像和打包资产的许可证清单与必需文本，并确认对应版本的完整源码及适用的源码提供方式。1.0.45 起服务端已移除 PyMuPDF/MuPDF 依赖并改用宽松许可的 `pypdfium2==5.15.2`，三端打包均随附根目录 `LICENSE`、`THIRD-PARTY-NOTICES.md` 及 `licenses/`，并可通过 `tools/gen-sbom.py` 生成确定性 CycloneDX 1.5 依赖清单。
