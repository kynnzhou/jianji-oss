# 简记完整实例备份与迁移演练

在项目根目录使用 Python 3.12+ 和项目已有的 PyYAML。Windows 下可将示例中的 `python` 替换为 `backend\.venv\Scripts\python.exe`。工具从本地仓库读取 `VERSION` 和 `backend/main.py` 中的结构版本常量，不导入后端，不启动服务，不联网，不创建定时任务。请使用与目标程序匹配的仓库版本。

## 先在隔离样本上演练

```console
python -I -B tests/test_instance_backup.py -v
```

在已安装完整后端依赖的项目环境里，运行 `python -X utf8 -m unittest discover -s tests -p "test_instance_backup*.py"` 可连同应用读回测试一起执行。测试通过简记接口在临时目录注册账号、上传图片并保存带标签的笔记，恢复到新的空目录后重新登录，逐项核对正文、标签和图片字节。

测试在临时目录创建 SQLite、配置和附件，经 `native → fnos → docker → native` 往返，检查 WAL、历史记录、附件字节、配置及端口。它只在当前系统上模拟磁盘布局，不连接 NAS 或 Docker，也不验证操作系统权限、服务启动或真实升级。

## 备份、校验、恢复

以下示例假设 `lab/source` 是独立样本目录，`lab` 已存在。将后续命令的 `ARCHIVE.zip` 换成第一次输出的 `archive` 完整路径。

```console
python -I -B tools/instance_backup.py create --root lab/source --out lab/backups
python -I -B tools/instance_backup.py verify ARCHIVE.zip
python -I -B tools/instance_backup.py restore ARCHIVE.zip --target lab/new-fnos --layout fnos
python -I -B tools/instance_backup.py create --root lab/new-fnos --layout fnos --out lab/return-backups
```

- 一次备份得到同名 `.zip` 和 `.json`，后者记录 UTC 时间、版本、数量及整包 SHA-256。迁移时两份一起复制，另将摘要保存到可信位置。只有 ZIP 时，可在 `verify` 或 `restore` 后加 `--sha256` 和独立保存的 64 位小写十六进制值。摘要能发现损坏，不提供签名认证。只处理来源可信的备份。
- **备份未加密**。数据库和配置可能包含私人笔记、账号、会话或服务凭据。请使用访问受限的本地目录，妥善保护临时目录和副本。建议每个实例单独使用一个备份目录，放在实例目录和应用卸载范围之外，另保存离机副本。
- `verify` 会解包到临时目录，核对整包和各文件 SHA-256、大小、清单、SQLite 完整性、数据库结构版本和附件表，不写恢复目标。为临时目录和输出目录预留足够空间。`restore` 独立复验，不依赖上次预览结果。
- `--target` 的父目录须存在。只接受不存在的新目录或已有空目录，隐藏文件也会触发拒绝。禁止覆盖、合并和原位恢复。不要让服务或其他进程同时写入演练目录。普通写入失败时尽量回收本次创建的文件。若进程异常中断，请保留现场，另选空目录重试。
- 切换实例前，先把当前实例单独备份并校验，保留旧实例和升级前的备份。核对新目录的用户、笔记、历史、附件、服务地址和属主权限后再另行决定是否切换。本工具不执行切换、重启、数据库迁移或端口映射，也不会修改现有部署。

## 布局和来源

`--layout` 在 `create` 表示来源，在 `restore` 表示目标，默认 `native`。以下路径均相对于各自的根目录。

| 布局 | 数据库 | 附件目录 | 配置和端口 |
| --- | --- | --- | --- |
| `native` | `data.db` | `data/attachments` | `config.yaml` |
| `docker` | `var/lib/jianji/data.db` | `var/lib/jianji/data/attachments` | `etc/jianji/config.yaml` |
| `fnos` | `var/jianji/data.db` | `var/jianji/data/attachments` | `etc/config.yaml`、可选 `etc/host-port` |

原生布局的根目录对应源码版 `backend` 或 Windows EXE 所在目录。Docker 布局对应两个挂载点的镜像目录。飞牛的 `var` 代表 `${TRIM_PKGVAR}`，`etc` 代表 `${TRIM_PKGETC}`。飞牛配置必需，宿主端口随飞牛布局恢复，迁到其他布局时留在归档中。缺少默认配置的原生或 Docker 实例会收到提醒，恢复为飞牛时会生成空映射配置。

工具不自动读取服务环境变量。`--root` 对应运行根目录，分离挂载时用 `--db` 指向 `NOTES_APP_DB`、`--config` 指向 `JIANJI_CONFIG_PATH`、`--attachments` 指向 `JIANJI_DATA_DIR/attachments` 或自定义附件根。所有显式路径相对于执行命令的工作目录或使用绝对路径。配置内的自定义附件位置须显式确认，恢复时删除 `attachments_dir`，交由目标按默认布局定位。这个过程会重新序列化 YAML，可能丢失注释，原文仍在包内。示例使用两个不相邻的飞牛样本目录。

```console
python -I -B tools/instance_backup.py create --root lab/pkgvar --layout fnos --db lab/pkgvar/jianji/data.db --attachments lab/pkgvar/jianji/data/attachments --config lab/pkgconf/config.yaml --out lab/backups
```

备份使用 SQLite 只读连接和在线快照，包含 WAL 中已提交的事务。以快照的 `attachments` 表为准，收录全部登记附件，含未被笔记引用的条目。每个文件必须符合后端的月份和随机文件名规则，存在且大小匹配。没有登记的孤立文件、其他应用目录、程序、日志、更新缓存、历史备份及 WAL 旁文件不入包。源路径不允许符号链接、目录联接或硬链接文件。数据库、附件和配置没有跨文件事务，正式迁移时请避开配置修改、上传和清理操作。缺件时先检查来源和挂载，再重做备份。

## 版本与输出

源应用版本优先取 `--app-version X.Y.Z`，原生版其次读取 `_internal/VERSION` 或实例内 `VERSION`，其余使用本仓库 `VERSION`。若工具与源实例版本不同，尤其是分离挂载的容器，显式传入真实源版本。数据库版本读取 `app_meta.schema_version`，不使用 SQLite 内部结构计数。缺少核心表或有效结构版本会拒绝备份。工具拒绝创建结构版本高于自身支持范围的快照包。

正常命令输出一行 JSON。成功退出码为 `0`，业务失败为 `1`，含 `ok:false` 和 `error`。参数格式错误由命令行解析器报告并返回 `2`。`create`、`verify`、`restore` 返回 `archive`、`sha256`、`createdAt`、`sourceLayout`、`appVersion`、`schemaVersion`、`noteCount`（含回收站）、`attachmentCount`、`attachmentBytes`、`hasConfig`、`hasHostPort` 和 `warnings`。

校验成功后还需检查 `compatible`。源应用的三段数字版本或库结构版本高于 `targetVersion`、`targetSchemaVersion` 时，预览会提示不兼容，恢复会拒绝降级。旧库原样恢复，首次启动时由目标程序执行已有迁移逻辑。此处只做版本门槛判断，不保证任意旧版本都能自动迁移成功。

## 记录和可选轮转

```console
python -I -B tools/instance_backup.py list --out lab/backups
python -I -B tools/instance_backup.py rotate --out lab/backups --keep 7
python -I -B tools/instance_backup.py rotate --out lab/backups --keep 7 --apply
```

`list` 对目录内符合命名规则的记录及归档逐份完整复验，按文件名中的 UTC 时间倒序返回 `records`。`valid:false` 表示损坏、缺件或读取失败。`rotate` 默认只列出 `candidates`。加 `--apply` 会永久删除候选 ZIP 及同名记录，至少保留一份校验通过且版本兼容的备份。校验失败、版本不兼容以及无关文件不会被清理。轮转以目录为单位，不区分其中的实例，请勿混放或并发轮转。
