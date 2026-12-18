# 依赖许可证与对应源码说明

简记后端自 2026-12-19（v1.0.44 之后）已将 PDF 解析依赖由 AGPL-3.0/商业双许可的 `pymupdf==1.28.2` 替换为宽松许可（Apache-2.0 / BSD-3-Clause）的 `pypdfium2==5.15.2`，后端运行时不再包含任何 AGPL 强传染依赖；历史版本 v1.0.42–v1.0.44 附带的 PyMuPDF/MuPDF 源码归档与校验记录保留在对应 Release 附件中。完整第三方许可清单见根目录 `THIRD-PARTY-NOTICES.md`。

## 独立核验

后端与前端/安卓全部依赖均锁定在仓库清单文件（`backend/requirements-service.txt`、`backend/requirements-locked.txt`、`package-lock.json`、`mobile/pubspec.lock`），其中 `pypdfium2` 使用 PyPI 官方预编译 wheel（Windows x64 / Linux x86_64 / Linux aarch64）且不修改上游源码。

## SBOM 与构建证明校验

仓库提供零外部依赖的校验脚本 `tools/gen-sbom.py`（纯 Python 标准库），用于生成确定性的 CycloneDX 1.5 JSON SBOM 与 `SHA256SUMS.txt`，并支持对照锁文件校验组件版本一致性：

```powershell
# 生成确定性 SBOM（按 backend/requirements-locked.txt 锁定版本）
backend/.venv/Scripts/python.exe tools/gen-sbom.py --requirements backend/requirements-locked.txt --output sbom.cdx.json

# 核对 SBOM 与依赖锁是否一致
backend/.venv/Scripts/python.exe tools/gen-sbom.py --requirements backend/requirements-locked.txt --verify sbom.cdx.json

# 为发布产物生成 SHA256SUMS.txt
backend/.venv/Scripts/python.exe tools/gen-sbom.py --checksums dist/file1 dist/file2 > SHA256SUMS.txt
```

### 为何镜像工作流保持 `provenance: false` 且不使用 GitHub Artifact Attestations

- `.github/workflows/image.yml` 明确设置 `provenance: false`（并经 `tests/release/image.test.ps1` 契约守卫）：部分老版本 NAS / Docker 引擎拉取含 OCI `unknown/unknown` attestation manifest 的多架构索引时会报错，因此必须保持关闭以保障 NAS 兼容性。
- GitHub 原生 `actions/attest-build-provenance` 仅对公开仓库或付费企业版私有仓免费可用；开源公开发布前不引入会阻断私有仓构建的付费依赖，改由「Ed25519 签名清单 + `SHA256SUMS.txt` + `tools/gen-sbom.py`」提供可独立复核的供应链证明链。
