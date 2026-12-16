# updates.json 更新清单

桌面端与 Android 客户端使用签名清单检查产品更新。该机制用于验证版本信息和安装包完整性；仓库源码不包含正式更新签名私钥。

## 清单文件

清单为 JSON，配套签名文件为 `updates.json.sig`。签名是对清单原始字节执行的 Ed25519 detached signature，并以 Base64 编码。客户端下载后先使用客户端内置公钥验签，再比较版本；下载的文件还会按清单中的 SHA-256 校验。

清单包含 `manifest_version`、`version`、`channel`、`published_at`、`notes` 和 `files` 字段。`files` 中每个条目包括文件名、大小、SHA-256 和下载地址列表。版本号示例：

```json
{
  "manifest_version": 1,
  "version": "1.0.42",
  "channel": "stable",
  "published_at": "2026-12-15T00:00:00Z",
  "notes": "此处为面向用户的版本说明",
  "files": {}
}
```

## 获取与验证

客户端依次尝试配置的清单来源，并要求清单与签名同时可用。每个来源均须通过内置公钥验签；验签失败的来源不会被信任。下载完成后，客户端重新计算 SHA-256，只有与已验签清单匹配才进入对应安装流程。

镜像或 CDN 只是传输路径，不能替代签名校验。不要把签名私钥放进源码仓、安装包、镜像或客户端。

## 本地自检

`tools/test-updates-json.py` 使用临时生成的测试密钥，验证清单生成、签名、验签与篡改拒绝，不读取正式私钥。执行方式：

```bash
python tools/test-updates-json.py
```

正式密钥由项目维护者在受控环境管理。轮换密钥时，需要先更新客户端内置公钥并安排兼容过渡，再切换正式签名密钥；不要在公开 Issue 或文档中粘贴私钥。
