# 第三方组件与许可证

此清单覆盖源码仓库中能确认的主要直接运行依赖和随应用分发的前端组件。版本以对应锁文件或随包文件为准。传递依赖、平台系统库和构建工具可能另有许可证；对外分发安装包或容器镜像前，维护者仍需依据实际产物生成完整依赖清单并保留相应版权声明与许可证文本。

## 已保留的许可材料

`licenses/` 保存上游许可原文、版权声明和来源记录，不改变这些组件的独立许可。`licenses/FILES-SHA256.json` 可用于核对材料是否缺失或被改动；运行 `python tools/test-license-materials.py` 检查文本哈希、锁定依赖对应关系及三端打包入口。

- `licenses/python/PYTHON-SOURCES.json`：37 个锁定包的官方归档及许可文件来源；36 个 sdist 和 1 个 Windows wheel 的哈希均匹配锁文件。
- `licenses/web/WEB-SOURCES.json`：前端资源、CodeMirror/Lezer、可确认版本的 Mermaid 内嵌依赖及字体许可材料。两个 WOFF2 的精确上游二进制版本尚未确立；本地文件哈希只是指纹，不是来源认证。Mermaid 无版本内嵌依赖仍需按实际 bundle 核对。
- `licenses/mupdf/PYMUPDF-MUPDF-SOURCES.json`：PyMuPDF/MuPDF 源码归档地址、哈希与上游法律材料。这里不内置完整引擎源码，也不是源码提供义务已履行的证明。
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
| PyMuPDF | 1.28.2 | AGPL-3.0 或 Artifex 商业许可 |
| PyNaCl | 1.5.0 | Apache-2.0 |
| MCP Python SDK | 2.2.0 | MIT |

**PyMuPDF 许可提示：** PyMuPDF 官方文档说明 PyMuPDF 与 MuPDF 均采用 AGPL 与 Artifex 商业双许可。对锁定版本 1.28.2 的官方 Windows 与 Linux wheel 检查确认：发行物包含 MuPDF 原生二进制库及 `COPYING`，但不含 MuPDF C/C++ 源码。PyMuPDF 1.28.2 sdist 含 Python 绑定源码和 `COPYING`，其 `setup.py` 明确说明 MuPDF 源码不嵌入 sdist；构建时另行取得 MuPDF 1.28.2 源码。PyPI sdist 的 SHA-256 为 `5e0be7908a715aa20333caddd73f1d6f01e4cd0c26e869fa2dd0b7f344da2249`；对应 [MuPDF 1.28.2 源码包](https://mupdf.com/downloads/archive/mupdf-1.28.2-source.tar.gz) SHA-256 为 `44075a84e329db55b9bef5f342a70fd26d69e48ad1d33cb89d9664581c641156`。2026-12-17 已从这两个上游地址取得归档并核对哈希；PyMuPDF/MuPDF 对应源码的版本、URL、哈希及构建范围见 [`docs/corresponding-source.md`](docs/corresponding-source.md)。wheel 构建记录指向 PyMuPDF Git commit [`12786d12b2962a1d77fd13b103162eddf749644c`](https://github.com/pymupdf/PyMuPDF/commit/12786d12b2962a1d77fd13b103162eddf749644c)，其 PyMuPDF 许可证、构建脚本及主要绑定源码与 sdist 文件逐项 Git blob 校验一致。因此，PyMuPDF sdist 单独不足以作为这些 wheel 中原生引擎的完整源码材料。MuPDF 发布源包包含可构建的精简第三方源码；构建所用组件和编译选项仍须按最终 Windows/Linux 二进制与 SBOM 对账，并确保对应源码及第三方声明可供二进制接收者取得。上述盘点不是法律意见，也不代表未来发行义务已经履行；项目 AGPL-3.0-only 不替代 PyMuPDF/MuPDF 各自的许可要求。

MuPDF 1.28.2 的 `docs/other/third-party.rst` 将 FreeType、Harfbuzz、libjpeg、lcms2、OpenJPEG、zlib、Gumbo、Brotli、cmark-gfm 列为必需库，并列出 Tesseract、Leptonica、Zint、ZXing-C++、JPEG-XR 等可选库；源码包中带有该清单及多项组件许可证/版权文件。Windows 与 Linux wheel 的 MuPDF 原生库均发现 Tesseract/Leptonica 相关字符串。发行前仍须依据该构建实际启用组件和随包 SBOM，逐项核实许可证文本及归属；不能仅凭 MuPDF 总许可证覆盖这些独立声明。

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

**公开发行检查：** 本项目源码采用 AGPL-3.0-only（完整条款见仓库根目录 `LICENSE`）。此清单不是完整 SBOM；发行可执行安装包、Android 客户端或容器镜像前，仍须按各自实际产物补齐第三方组件、原生库、基础镜像和打包资产的许可证清单与必需文本，并确认对应版本的完整源码及适用的源码提供方式。2026-12-17 已在隔离环境完成一次 Windows PyInstaller onedir 和未签名 Inno Setup 安装包构建，并用 Syft 生成该 onedir 的 CycloneDX 清单；该构建可作为本版本的本地发行核验记录，但安装包未签名，不能替代正式签名发布检查。Android 已完成 debug APK 许可证资产、原生库及应用层 SQLite 冷启动烟测，并生成明确标注范围的运行依赖/原生库清单；它不是正式签名 APK/AAB 的完整 SBOM。Docker daemon 在本机不可用，未完成真实镜像构建、容器运行或镜像 SBOM。Windows 安装包与 Docker 镜像包含 PyMuPDF/MuPDF；已核实 PyMuPDF 1.28.2 sdist 不包含构建所用的 MuPDF 1.28.2 源码，因此不能只依赖该 sdist 作为完整源码材料。对应 PyMuPDF/MuPDF 归档、构建范围和源码取得方式见 [`docs/corresponding-source.md`](docs/corresponding-source.md)。
