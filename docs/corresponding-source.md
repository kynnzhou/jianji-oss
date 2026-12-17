# PyMuPDF / MuPDF 对应源码入口

本文件记录简记 v1.0.42 锁定的 PyMuPDF/MuPDF 版本对应的上游源码归档，便于获取和核验源码。归档本身保留在上游下载地址；简记源码仓保存 URL、版本及 SHA-256，不把大型归档复制进应用运行包。

## 已核验归档

| 项目 | 版本 | 上游源码归档 | SHA-256 | 内容范围 |
|---|---:|---|---|---|
| PyMuPDF | 1.28.2 | [pymupdf-1.28.2.tar.gz](https://files.pythonhosted.org/packages/source/p/pymupdf/pymupdf-1.28.2.tar.gz) | `5e0be7908a715aa20333caddd73f1d6f01e4cd0c26e869fa2dd0b7f344da2249` | Python 绑定源码、setup/build 脚本和 PyMuPDF 许可文本；不含 MuPDF C/C++ 引擎源码。 |
| MuPDF | 1.28.2 | [mupdf-1.28.2-source.tar.gz](https://mupdf.com/downloads/archive/mupdf-1.28.2-source.tar.gz) | `44075a84e329db55b9bef5f342a70fd26d69e48ad1d33cb89d9664581c641156` | MuPDF 引擎源码、发布版构建脚本、资源、许可与第三方组件材料。 |

2026-12-17 已从上述地址下载两份归档并逐一计算 SHA-256，与来源记录一致。PyMuPDF 1.28.2 `setup.py` 将 MuPDF 归档作为独立输入，默认下载上述 MuPDF 1.28.2 源码包；PyMuPDF 归档本身没有 MuPDF 引擎源码。之前检查的官方 Windows/Linux wheel 构建记录指向 PyMuPDF Git commit `12786d12b2962a1d77fd13b103162eddf749644c`，其绑定源码与 PyPI sdist 对应。候选中另行保留的 87 个 MuPDF 许可证、NOTICE 和第三方材料均与 MuPDF 源包成员逐字节匹配。

MuPDF 发布源码中的 `thirdparty/README` 说明，发布归档为减小体积省略第三方子模块的测试和辅助文件；发布源码仍包含其构建所需的精简源码。需要完整上游子模块（含测试和辅助材料）时，应从 Artifex 官方 Git 仓库克隆并初始化对应子模块。MuPDF 的 `docs/other/third-party.rst` 列出必须库和可选库；MuPDF 原生库中出现过 Tesseract/Leptonica 相关字符串，因此实际发行构建须按构建参数和二进制 SBOM 确认启用组件，并提供相应版本的源码和许可文本。

## 获取后核验

下载后核对 SHA-256，再解压到各自新建的空目录。Windows 可用：

```powershell
Get-FileHash .\pymupdf-1.28.2.tar.gz -Algorithm SHA256
Get-FileHash .\mupdf-1.28.2-source.tar.gz -Algorithm SHA256
```

对应哈希和归档内许可证材料索引也记录在 [`licenses/mupdf/PYMUPDF-MUPDF-SOURCES.json`](../licenses/mupdf/PYMUPDF-MUPDF-SOURCES.json)。该记录与本页提供可重复取得源码的上游地址；最终发出某个二进制前，仍要将构建工具、实际启用的 MuPDF/第三方原生组件、产物 SBOM、源码版本及适用的源码提供方式逐一对账。此说明是来源与构建核验记录，不构成法律意见或针对所有发行方式的合规结论。
