"""Local full-instance backups. See docs/instance-backup.md."""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys
import tempfile
import uuid
from datetime import datetime
from pathlib import Path

if __name__ == '__main__' and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from instance_archive import TIME_FORMAT, build, decode, digest, encode, transfer, verify_to
from instance_layout import (LAYOUTS, Invalid, layout, local, portable_config,
                             read_config, regular, require)

NAME = re.compile(r'jianji-[0-9]{8}T[0-9]{12}Z-[0-9a-f]{32}\.zip')


def record(archive):
    path = regular(archive.with_suffix('.json'))
    require(path.stat().st_size <= 16384, '备份记录过大')
    data = decode(path.read_bytes())
    require(data.get('archive') == archive.name, '备份记录与文件名不符')
    return data


def check(archive, stage, expected=None):
    if expected is not None:
        return verify_to(archive, stage, expected)
    saved = record(archive)
    result = verify_to(archive, stage, saved.get('sha256'))
    require(saved == public_record(result), '备份记录与内容不一致')
    return result


def public_record(result):
    dynamic = {'targetVersion', 'targetSchemaVersion', 'compatible', 'warnings'}
    return dict({k: v for k, v in result.items() if k not in dynamic},
                archive=Path(result['archive']).name)


class Publish:
    """Exclusive creates only. Roll back only files and directories we created."""
    def __init__(self):
        self.paths = []

    def __enter__(self):
        return self

    def __exit__(self, error, *_):
        if error:
            for path, folder in reversed(self.paths):
                try:
                    path.rmdir() if folder else path.unlink()
                except OSError:
                    pass

    def mkdir(self, path):
        local(path).mkdir(mode=0o700)
        self.paths.append((path, True))

    def write(self, path, source, expected=None):
        local(path)
        with source.open('rb') if isinstance(source, Path) else io.BytesIO(source) as src:
            with path.open('xb') as dst:
                self.paths.append((path, False))
                actual = transfer(src, dst)
                dst.flush()
                os.fsync(dst.fileno())
            if expected:
                require(actual['sha256'] == expected, '写入期间备份发生变化')


def create(args):
    root = local(args.root)
    require(root.is_dir(), '请明确指定存在的实例根目录')
    source = layout(root, args.layout, args.db, args.config, args.attachments)
    regular(source.db)
    for suffix in ('-wal', '-shm', '-journal'):
        side = local(Path(str(source.db) + suffix))
        if side.exists():
            regular(side)
    assets = local(source.attachments)
    if args.attachments:
        require(assets.is_dir(), '指定的附件目录不存在')
    config = read_config(source, args)
    out = local(args.out)
    require(not out.is_relative_to(assets), '备份目录不能在附件目录中')
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out) as work:
        archive = Path(work) / 'instance.zip'
        info = build(archive, source, args, config)
        stamp = datetime.strptime(info['createdAt'], TIME_FORMAT).strftime('%Y%m%dT%H%M%S%fZ')
        final = out / f'jianji-{stamp}-{uuid.uuid4().hex}.zip'
        with tempfile.TemporaryDirectory(dir=work) as scratch:
            result = verify_to(archive, Path(scratch), digest(archive))
        result['archive'] = str(final)
        with Publish() as pub:
            pub.write(final, archive, result['sha256'])
            pub.write(final.with_suffix('.json'), encode(public_record(result)))
    return result


def empty_target(path):
    local(path)
    require(path.parent.is_dir(), '请先创建目标的父目录')
    require(not path.exists() or (path.is_dir() and not any(path.iterdir())),
            '仅允许恢复到全新空目录，请保留现有实例并另选位置')


def restore(stage, target, kind, result):
    require(result['compatible'], '源库或应用版本高于当前程序，禁止降级恢复')
    empty_target(target)
    dst = layout(target, kind)
    with Publish() as pub:
        if not target.exists():
            pub.mkdir(target)
        dirs = set()
        for path in (dst.db.parent, dst.config.parent, dst.attachments):
            while path != target:
                dirs.add(path)
                path = path.parent
        for folder in sorted(dirs, key=lambda p: len(p.parts)):
            pub.mkdir(folder)
        if result['hasConfig'] or kind == 'fnos':
            raw = (stage / 'config.yaml').read_bytes() if result['hasConfig'] else b''
            pub.write(dst.config, portable_config(raw))
        if result['hasHostPort']:
            if dst.port:
                pub.write(dst.port, stage / 'host-port')
            else:
                result['warnings'].append('目标布局不使用 fnOS 宿主端口，原值保留在备份中')
        for month in (stage / 'attachments').iterdir() if result['attachmentCount'] else ():
            pub.mkdir(dst.attachments / month.name)
            for asset in month.iterdir():
                pub.write(dst.attachments / month.name / asset.name, asset)
        # Publish the database last. Never merge into an existing WAL or journal.
        require(not any(dst.db.parent.glob('data.db-*')), '目标位置出现数据库旁文件')
        pub.write(dst.db, stage / 'data.db')
    result.update(target=str(target), targetLayout=kind)


def history(args):
    out = local(args.out)
    require(out.is_dir(), '备份目录不存在')
    archives = set()
    for item in out.iterdir():
        if item.suffix in ('.json', '.zip') and NAME.fullmatch(item.with_suffix('.zip').name):
            archives.add(item.with_suffix('.zip'))
    rows = []
    for archive in sorted(archives, reverse=True):
        try:
            with tempfile.TemporaryDirectory() as work:
                result = check(archive, Path(work))
            rows.append(dict(result, valid=True))
        except Exception as exc:
            rows.append(dict(archive=str(archive), valid=False, error=message(exc)))
    if args.command == 'list':
        return dict(records=rows)
    require(args.keep > 0, '至少保留一份可恢复的备份')
    good = [r for r in rows if r['valid'] and r['compatible']]
    candidates = good[args.keep:]
    if args.apply:
        for row in candidates:
            path = Path(row['archive'])
            require(record(path) == public_record({k: v for k, v in row.items() if k != 'valid'})
                    and digest(path) == row['sha256'], '轮转期间备份发生变化，已停止')
            path.unlink()
            path.with_suffix('.json').unlink()
    return dict(applied=args.apply, candidates=[r['archive'] for r in candidates],
                skipped=len(rows) - len(good), keep=args.keep)


def run(args):
    if args.command == 'create':
        return create(args)
    if args.command in ('list', 'rotate'):
        return history(args)
    archive = local(args.archive)
    if args.command == 'restore':
        target = local(args.target)
        empty_target(target)
    with tempfile.TemporaryDirectory() as work:
        result = check(archive, Path(work), args.sha256)
        if args.command == 'restore':
            restore(Path(work), target, args.layout, result)
        return result


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    commands = p.add_subparsers(dest='command', required=True)
    for name in ('create', 'verify', 'restore', 'list', 'rotate'):
        cmd = commands.add_parser(name)
        if name in ('create', 'restore'):
            cmd.add_argument('--layout', choices=LAYOUTS, default='native')
        if name in ('create', 'list', 'rotate'):
            cmd.add_argument('--out', type=Path, required=True)
        if name == 'create':
            cmd.add_argument('--root', type=Path, required=True)
            for opt in ('db', 'config', 'attachments'):
                cmd.add_argument('--' + opt, type=Path)
            cmd.add_argument('--app-version')
        if name in ('verify', 'restore'):
            cmd.add_argument('archive', type=Path)
            cmd.add_argument('--sha256', help='independently recorded SHA-256 instead of sibling JSON')
        if name == 'restore':
            cmd.add_argument('--target', type=Path, required=True)
        if name == 'rotate':
            cmd.add_argument('--keep', type=int, required=True)
            cmd.add_argument('--apply', action='store_true')
    return p


def message(exc):
    if isinstance(exc, Invalid):
        return str(exc)
    if isinstance(exc, OSError):
        return '文件缺失、无法访问或磁盘空间不足，请检查本地目录和权限'
    return '备份、配置或数据库格式异常，操作未完成'


def main():
    args = parser().parse_args()
    if os.name == 'posix':
        os.umask(0o077)
    try:
        response = dict(ok=True, command=args.command, **run(args))
    except Exception as exc:
        response = dict(ok=False, command=args.command, error=message(exc))
    print(json.dumps(response, ensure_ascii=True))
    return 0 if response['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
