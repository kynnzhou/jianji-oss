"""Versioned instance ZIP. Archive member names are never extraction paths."""
from __future__ import annotations

import hashlib
import io
import json
import re
import stat
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from instance_layout import (ATTACHMENT, CONFIG_LIMIT, LAYOUTS, Invalid, check_port,
                             inspect_db, local, parse_config, regular, require, snapshot,
                             source_version, supported, version_tuple)

FORMAT = 'jianji-instance-v1'
MANIFEST = 'manifest.json'
TIME_FORMAT = '%Y-%m-%dT%H:%M:%S.%fZ'
MANIFEST_LIMIT = 64 * 1024 * 1024


def encode(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()


def decode(raw):
    def unique(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs), '清单含重复字段')
        return obj
    try:
        obj = json.loads(raw, object_pairs_hook=unique)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise Invalid('备份清单损坏') from exc
    require(isinstance(obj, dict), '备份清单格式错误')
    return obj


def transfer(src, dst=None):
    h = hashlib.sha256()
    size = 0
    while chunk := src.read(1024 * 1024):
        size += len(chunk)
        h.update(chunk)
        if dst is not None:
            dst.write(chunk)
    return {'size': size, 'sha256': h.hexdigest()}


def digest(path):
    with regular(path).open('rb') as src:
        return transfer(src)['sha256']


def summary(schema, files, notes, config, port):
    return dict(schemaVersion=schema, noteCount=notes, attachmentCount=len(files),
                attachmentBytes=sum(files.values()), hasConfig=config, hasHostPort=port)


def build(path, source, args, config):
    app, ceiling = supported()
    source_app = source_version(args, app)
    db = path.parent / 'snapshot.db'
    snapshot(source.db, db)
    schema, files, notes = inspect_db(db)
    require(schema <= ceiling, '源库结构版本高于当前工具，请使用新版工具')
    port = None
    if source.port is not None and local(source.port).exists():
        require(regular(source.port).stat().st_size <= 7, 'fnOS host-port 无效')
        port = source.port.read_bytes()
        check_port(port)
    entries = {}
    meta = dict(format=FORMAT, createdAt=datetime.now(timezone.utc).strftime(TIME_FORMAT),
                appVersion=source_app, sourceLayout=args.layout,
                **summary(schema, files, notes, config is not None, port is not None))
    with zipfile.ZipFile(path, 'x', compression=zipfile.ZIP_DEFLATED, compresslevel=3) as z:
        def add(name, src):
            with src, z.open(name, 'w', force_zip64=True) as dst:
                entries[name] = transfer(src, dst)
        add('data.db', db.open('rb'))
        if config is not None:
            add('config.yaml', io.BytesIO(config))
        if port is not None:
            add('host-port', io.BytesIO(port))
        for rel, size in sorted(files.items()):
            name = 'attachments/' + rel
            try:
                asset = regular(source.attachments / rel)
                add(name, asset.open('rb'))
            except (OSError, Invalid) as exc:
                raise Invalid('附件缺失、不可读或路径不安全，未生成备份') from exc
            require(entries[name]['size'] == size, '附件大小与数据库不符')
        raw = encode(dict(meta, files=entries))
        require(len(raw) <= MANIFEST_LIMIT, '备份清单过大')
        z.writestr(MANIFEST, raw)
    db.unlink()
    return meta


def manifest(z):
    names = set()
    for info in z.infolist():
        name = info.filename
        require(name == info.orig_filename and name not in names, '重复或非法的归档条目')
        require(stat.S_IFMT(info.external_attr >> 16) in (0, stat.S_IFREG), '归档含链接或特殊文件')
        require(name in (MANIFEST, 'data.db', 'config.yaml', 'host-port') or
                (name.startswith('attachments/') and ATTACHMENT.fullmatch(name[12:])),
                '归档包含非实例文件')
        names.add(name)
    require({MANIFEST, 'data.db'} <= names, '缺少备份清单或数据库')
    require(z.getinfo(MANIFEST).file_size <= MANIFEST_LIMIT, '清单过大')
    meta = decode(z.read(MANIFEST))
    entries = meta.pop('files', None)
    require(meta.get('format') == FORMAT and meta.get('sourceLayout') in LAYOUTS, '不支持的备份格式或布局')
    require(isinstance(entries, dict) and set(entries) == names - {MANIFEST}, '清单与实际文件不一致，有缺失或多余文件')
    version_tuple(meta.get('appVersion'))
    require(isinstance(meta.get('createdAt'), str), '缺失备份时间')
    datetime.strptime(meta['createdAt'], TIME_FORMAT)
    for name, spec in entries.items():
        require(isinstance(spec, dict) and type(spec.get('size')) is int and
                spec['size'] == z.getinfo(name).file_size, '文件大小与清单不符')
    return meta, entries


def verify_to(archive, stage, expected):
    """Stage and inspect just one copy. Never open a DB at the restore destination."""
    require(isinstance(expected, str) and re.fullmatch('[0-9a-f]{64}', expected), '缺少有效的 SHA-256')
    with regular(archive).open('rb') as raw:
        require(transfer(raw)['sha256'] == expected, '整包 SHA-256 不匹配')
        with zipfile.ZipFile(raw) as z:
            meta, entries = manifest(z)

            def unpack(name, dest):
                dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                with z.open(name) as src, dest.open('xb') as dst:
                    require(transfer(src, dst) == entries[name], '文件 SHA-256 或大小与清单不符')

            db = stage / 'data.db'
            unpack('data.db', db)
            schema, files, notes = inspect_db(db)
            config = 'config.yaml' in entries
            port = 'host-port' in entries
            require(meta['sourceLayout'] != 'fnos' or config, '缺少 fnOS 配置')
            require(not port or meta['sourceLayout'] == 'fnos', '宿主端口与布局不一致')
            counts = summary(schema, files, notes, config, port)
            fields = {'format', 'sourceLayout', 'appVersion', 'createdAt'} | counts.keys()
            require(set(meta) == fields and all(type(meta[k]) is type(v) and meta[k] == v
                    for k, v in counts.items()), '清单统计或结构版本与数据库不一致')
            require(set(entries) - {'data.db', 'config.yaml', 'host-port'} ==
                    {'attachments/' + rel for rel in files}, '数据库与归档附件不一致，有缺失或多余文件')
            for rel, size in files.items():
                name = 'attachments/' + rel
                require(entries[name]['size'] == size, '附件大小与数据库不符')
                unpack(name, stage / name)
            if port:
                require(entries['host-port']['size'] <= 7, 'fnOS host-port 无效')
                unpack('host-port', stage / 'host-port')
                check_port((stage / 'host-port').read_bytes())
            custom = False
            if config:
                require(entries['config.yaml']['size'] <= CONFIG_LIMIT, '配置文件过大')
                unpack('config.yaml', stage / 'config.yaml')
                custom = 'attachments_dir' in parse_config((stage / 'config.yaml').read_bytes())
    app, ceiling = supported()
    warnings = []
    if not config:
        warnings.append('源实例无配置文件，将使用程序默认配置')
    if custom:
        warnings.append('恢复时将移除原附件路径，改用新实例默认目录')
    if schema < ceiling:
        warnings.append('旧库首次启动时由目标程序执行迁移，请保留原始备份')
    compatible = schema <= ceiling and version_tuple(meta['appVersion']) <= version_tuple(app)
    if not compatible:
        warnings.append('需要更新的简记版本，当前工具禁止恢复')
    return dict(meta, archive=str(archive), sha256=expected, warnings=warnings,
                compatible=compatible, targetVersion=app, targetSchemaVersion=ceiling)
