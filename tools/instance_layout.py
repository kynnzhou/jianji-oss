"""Jianji instance paths and SQLite invariants. Never import backend.main."""
from __future__ import annotations

import os
import re
import sqlite3
import stat
import sys
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

try:
    import yaml
except ImportError:
    yaml = None

REPO = Path(__file__).resolve().parents[1]
LAYOUTS = ('native', 'docker', 'fnos')
ATTACHMENT = re.compile(r'[0-9]{6}/[0-9a-f]{32}\.[a-z0-9]+')
VERSION = re.compile(r'([0-9]+)\.([0-9]+)\.([0-9]+)(?:[-+][0-9A-Za-z.-]+)?')
CONFIG_LIMIT = 4 * 1024 * 1024


class Invalid(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise Invalid(message)


def version_tuple(value):
    match = VERSION.fullmatch(value) if isinstance(value, str) else None
    require(match, '应用版本无效')
    return tuple(map(int, match.groups()))


def supported():
    # Keep the schema ceiling in sync without executing module-level init_db().
    if getattr(sys, 'frozen', False):
        main_mod = sys.modules.get('__main__') or sys.modules.get('main')
        app = getattr(main_mod, 'APP_VERSION', None)
        schema = getattr(main_mod, 'DB_SCHEMA_VERSION', None)
        if isinstance(app, str) and isinstance(schema, int):
            version_tuple(app)
            return app, schema
    app = (REPO / 'VERSION').read_text(encoding='utf-8-sig').strip()
    version_tuple(app)
    source = (REPO / 'backend/main.py').read_text(encoding='utf-8-sig')
    match = re.search(r'^DB_SCHEMA_VERSION\s*=\s*([0-9]+)\s*(?:#.*)?$', source, re.M)
    require(match, '无法读取程序支持的数据库结构版本')
    return app, int(match[1])


def local(path):
    """Reject links (including Windows junctions) before following any component."""
    path = Path(path)
    require(not path.drive.startswith('\\\\') and '..' not in path.parts, '请使用本地路径，不含上级跳转')
    path = path.absolute()
    for part in (*reversed(path.parents), path):
        try:
            info = part.lstat()
        except FileNotFoundError:
            break
        require(not stat.S_ISLNK(info.st_mode) and not (
            getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT),
            '路径不能经过符号链接或目录联接')
    return path


def regular(path):
    path = local(path)
    require(path.is_file() and path.stat().st_nlink == 1, '文件缺失、非常规文件或硬链接')
    return path


@dataclass(frozen=True)
class Paths:
    db: Path
    config: Path
    attachments: Path
    port: Path | None


def layout(root, kind, db=None, config=None, attachments=None):
    runtime, etc = {
        'native': (root, root),
        'docker': (root / 'var/lib/jianji', root / 'etc/jianji'),
        'fnos': (root / 'var/jianji', root / 'etc'),
    }[kind]
    cfg = config or etc / 'config.yaml'
    return Paths(db or runtime / 'data.db', cfg, attachments or runtime / 'data/attachments',
                 cfg.parent / 'host-port' if kind == 'fnos' else None)


def source_version(args, fallback):
    if args.app_version:
        value = args.app_version
    elif args.layout == 'native':
        value = fallback
        root = local(args.root)
        for path in (root / '_internal/VERSION', root / 'VERSION', root.parent / 'VERSION'):
            if local(path).exists():
                require(regular(path).stat().st_size <= 256, '源实例版本文件过大')
                value = path.read_text(encoding='utf-8-sig').strip()
                if VERSION.fullmatch(value):
                    break
    else:
        value = fallback
    version_tuple(value)
    return value


def parse_config(raw):
    require(yaml is not None, '请使用已安装 PyYAML 的项目 Python 环境')
    require(len(raw) <= CONFIG_LIMIT, '配置文件过大')
    try:
        cfg = yaml.safe_load(raw.decode('utf-8-sig'))
    except (UnicodeError, yaml.YAMLError, ValueError, RecursionError) as exc:
        raise Invalid('无法解析 config.yaml，请检查格式') from exc
    if cfg is None:
        return {}
    require(isinstance(cfg, dict), 'config.yaml 顶层必须为映射')
    return cfg


def portable_config(raw):
    cfg = parse_config(raw)
    # 设置保存会逐行追加顶层键。空映射 {}、null 和流式映射都不能直接追加。
    custom = 'attachments_dir' in cfg
    cfg.pop('attachments_dir', None)
    if not cfg:
        return b'# Jianji config\n'
    if not custom and not yaml.compose(raw, Loader=yaml.SafeLoader).flow_style:
        return raw
    return yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False).encode('utf-8')


def read_config(paths, args):
    cfg = local(paths.config)
    if not cfg.exists() and args.config is None and args.layout != 'fnos':
        return None
    require(regular(cfg).stat().st_size <= CONFIG_LIMIT, '配置文件过大')
    raw = cfg.read_bytes()
    custom = parse_config(raw).get('attachments_dir')
    # Do not follow arbitrary paths from a config. Relative paths depend on service cwd.
    if custom and not args.attachments:
        allowed = {str(paths.attachments.absolute())}
        if args.layout != 'native':
            allowed.add('/var/lib/jianji/data/attachments')
        require(custom in allowed, '配置指定了自定义附件目录，请用 --attachments 明确对应的本地目录')
    return raw


def check_port(raw):
    require(re.fullmatch(rb'[0-9]{1,5}(?:\r?\n)?', raw) and 1 <= int(raw) <= 65535,
            'fnOS host-port 无效')


def snapshot(db, dest):
    # mode=ro includes committed WAL frames. immutable=1 would silently ignore them.
    uri = regular(db).as_uri() + '?mode=ro'
    with closing(sqlite3.connect(uri, uri=True, timeout=5)) as src, \
            closing(sqlite3.connect(dest)) as dst:
        busy_since = None

        def progress(status, remaining, total):
            nonlocal busy_since
            if status in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                busy_since = busy_since or time.monotonic()
                require(time.monotonic() - busy_since < 10, '数据库持续繁忙，请稍后重试')
            else:
                busy_since = None

        src.execute('BEGIN')
        src.execute('SELECT count(*) FROM sqlite_master').fetchone()
        src.backup(dst, pages=256, progress=progress)
        dst.execute('PRAGMA journal_mode=DELETE')


# 各结构版本首次发布时已存在的持久表列。增量累加，允许后续版本补列。
# FTS5 为可选、可重建的索引。personal_tokens.scope 在 v3 发布后才加入。
SCHEMA_ADDITIONS = {
    1: {
        'app_meta': 'key value',
        'users': ('id name role obsidian salt pass_hash security_question security_answer_hash '
                  'created_at cred_version last_login_at status created_by'),
        'notebooks': 'id user_id name created_at',
        'notes': ('id user_id notebook_id title content tags title_edited obsidian_path '
                  'created_at updated_at deleted_at ai_summary pinned'),
        'sessions': 'token user_id created_at cred_version user_agent ip last_used_at sid',
        'login_attempts': 'id name client_ip ok created_at',
        'note_revisions': 'id note_id user_id title content tags created_at',
        'attachments': 'id user_id filename path size mime created_at ocr_text',
        'links': 'note_id target_note_id target_title user_id',
        'shares': 'token note_id user_id created_at expires_at pass_hash salt views',
        'conversations': 'id user_id title created_at updated_at',
        'messages': 'id conversation_id user_id role content sources created_at',
        'personal_tokens': 'id user_id name token_hash created_at last_used_at',
        'webhooks': 'user_id url secret updated_at',
        'audit_log': 'id ts actor_id actor_name action target_type target_id detail ip',
        'invitations': 'id token name role created_by created_at expires_at used_at used_by',
        'ai_usage': 'user_id day count',
        'ai_prefs': 'user_id auto_summary auto_tag_mode',
        'import_fingerprints': 'user_id fingerprint note_id source created_at',
        'templates': 'id user_id name content created_at updated_at',
        'link_previews': 'url title description image fetched_at',
        'weekly_reports': 'week user_id note_id created_at',
        'note_vectors': 'note_id user_id dim vec model updated_at',
    },
    2: {'sessions': 'token_hash', 'personal_tokens': 'pass_stamp'},
    3: {
        'users': 'ai_enabled display_name',
        'notes': 'content_source ai_excluded',
        'note_revisions': 'source',
        'ai_prefs': 'daily_limit chat_mode chat_base_url chat_api_key chat_model chat_protocol custom_instructions',
        'agent_ops': 'id user_id batch_id op args_json before_json created_at reverted_at',
    },
    # Round68（v4）：注册方式那一轮加的两张表——待审核的注册申请、注册与取验证码的频率计数。
    # 旧备份（v3 及以前）没有它们：恢复到新版上首次启动会补建，不算残缺。
    4: {
        'registration_requests': ('id name pass_hash salt note ip created_at expires_at '
                                  'status decided_at decided_by reason'),
        'throttle_attempts': 'id kind client_ip created_at',
    },
}


def required_columns(schema):
    result = {}
    for version, additions in SCHEMA_ADDITIONS.items():
        if version <= schema:
            for table, columns in additions.items():
                result.setdefault(table, set()).update(columns.split())
    return result


def inspect_schema(db):
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    require('app_meta' in tables, '缺少数据库版本表 app_meta')
    rows = db.execute("SELECT value FROM app_meta WHERE key='schema_version'").fetchmany(2)
    require(len(rows) == 1 and re.fullmatch('[1-9][0-9]*', str(rows[0][0])), '缺少唯一有效的数据库结构版本')
    schema = int(rows[0][0])
    for table, required in required_columns(schema).items():
        require(table in tables, f'数据库结构版本 {schema} 缺少表 {table}')
        columns = {row[1] for row in db.execute(f'PRAGMA table_info({table})')}
        missing = sorted(required - columns)
        require(not missing, f'数据库表 {table} 缺少字段 {", ".join(missing)}')
    return schema


def inspect_db(path):
    uri = path.as_uri() + '?mode=ro&immutable=1'
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        require(db.execute('PRAGMA integrity_check').fetchone() == ('ok',), 'SQLite 完整性检查失败')
        schema = inspect_schema(db)
        files = {}
        for name, size in db.execute('SELECT path,size FROM attachments'):
            require(isinstance(name, str) and ATTACHMENT.fullmatch(name), '附件路径不符合简记的月份和文件名规则')
            require(type(size) is int and size >= 0 and name not in files, '附件大小无效或路径重复')
            files[name] = size
        return schema, files, db.execute('SELECT count(*) FROM notes').fetchone()[0]
