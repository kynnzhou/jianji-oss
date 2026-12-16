"""笔记乐观锁和撤销日志共用的纯比较逻辑。只保存正文摘要，冲突只返回字段名。"""
import hashlib
import json


def tags_of(raw) -> list:
    """tags 列（JSON 字符串）→ 列表（损坏容错）。"""
    try:
        parsed = json.loads(raw) if raw else []
    except (ValueError, TypeError, RecursionError):
        return []
    return parsed if isinstance(parsed, list) else []


def _digest(content: str) -> str:
    return hashlib.sha256(content.encode('utf-8')).hexdigest()


def state(row) -> dict:
    """从完整 notes 行生成可直接回传的状态。摘要和来源是派生信息，不参与编辑冲突判断。"""
    return {
        'title': row['title'], 'contentHash': _digest(row['content'] or ''),
        'tags': tags_of(row['tags']), 'notebookId': row['notebook_id'],
        'titleEdited': bool(row['title_edited']), 'pinned': bool(row['pinned']),
        'aiExcluded': bool(row['ai_excluded']), 'deletedAt': row['deleted_at'],
        'createdAt': row['created_at'], 'updatedAt': row['updated_at'],
    }


def differences(expected: dict, actual: dict, *, client=False, own_undo=False) -> list[str]:
    """客户端可传 /notes 原文或提案快照。日志则必须完整，缺字段一律不能撤销。

    同事务内已倒序撤销过本篇时，只有刚由我们推进的版本可以忽略，其他字段仍逐项核对。
    """
    if client and isinstance(expected.get('content'), str):
        expected = dict(expected, contentHash=_digest(expected['content']))
    fields = []
    for key, value in actual.items():
        if key == 'updatedAt' and own_undo:
            continue
        if client and key not in expected and key in ('createdAt', 'titleEdited', 'pinned', 'aiExcluded', 'deletedAt'):
            continue
        if (key not in expected or expected[key] != value
                or (key == 'updatedAt' and type(expected[key]) is not int)):
            fields.append('content' if key == 'contentHash' else key)
    return fields
