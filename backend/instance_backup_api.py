"""Round61 管理员整实例备份与迁移网页接口（复用 tools/instance_backup.py 单一数据源）。

安全边界：
- 仅管理员可用（走主应用 _AuthBeforeBodyRoute + get_current_user + role == 'admin' 校验）；
- 归档文件名严格按 instance_backup.NAME 白名单 + local() 符号链接拒绝校验；
- 网页端仅提供创建、列表、复验、下载、轮转和隔离恢复命令生成，禁止原位覆盖恢复正在运行的实例。
"""
from __future__ import annotations

import os
import sys
import tempfile
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

from fastapi import Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field


class InstanceRotateReq(BaseModel):
    model_config = ConfigDict(extra='forbid')
    keep: int = Field(ge=1, le=100, default=3)
    apply: bool = False


def _load_engine():
    """按运行形态定位 tools/instance_backup.py（开发态 / Docker / 飞牛 / 冻结 EXE 四端同源）。"""
    candidates = []
    if getattr(sys, 'frozen', False) and hasattr(sys, '_MEIPASS'):
        candidates.append(Path(sys._MEIPASS) / 'tools')
    here = Path(__file__).resolve().parent
    candidates.extend([here.parent / 'tools', here.parent.parent / 'tools', Path('/opt/jianji/tools')])
    for cand in candidates:
        if (cand / 'instance_backup.py').is_file():
            s = str(cand)
            if s not in sys.path:
                sys.path.insert(0, s)
            break
    import instance_backup as ib
    return ib


def _detect_layout() -> str:
    deploy = (os.environ.get('JIANJI_DEPLOY') or '').strip().lower()
    if deploy == 'fnos':
        return 'fnos'
    if deploy == 'docker' or Path('/.dockerenv').exists():
        return 'docker'
    return 'native'


def _backup_dir(host) -> Path:
    override = (os.environ.get('JIANJI_INSTANCE_BACKUP_DIR') or '').strip()
    return Path(override) if override else (Path(host.CONFIG_PATH).parent / 'instance-backups')


def _require_admin(user: dict) -> None:
    if not user or user.get('role') != 'admin':
        raise HTTPException(status_code=403, detail='仅管理员可管理整实例备份')


def _resolve_archive(host, name: str):
    ib = _load_engine()
    if not ib.NAME.fullmatch(name or ''):
        raise HTTPException(status_code=400, detail='备份文件名无效')
    bdir = _backup_dir(host)
    try:
        archive = ib.local(bdir / name)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=ib.message(exc)) from None
    if not archive.is_file():
        raise HTTPException(status_code=404, detail='备份文件不存在')
    return ib, archive


def _restore_cmd(archive_name: str, kind: str) -> str:
    extra = f' --layout {kind}' if kind != 'native' else ''
    return f'python tools/instance_backup.py restore <备份目录>/{archive_name} --target <全新空目录>{extra}'


def attach(app, host):
    auth = Depends(host.get_current_user)

    @app.get('/api/admin/instance-backups')
    def list_instance_backups(user: dict = auth):
        _require_admin(user)
        ib = _load_engine()
        bdir = _backup_dir(host)
        app_ver, schema_ver = host.APP_VERSION, host.DB_SCHEMA_VERSION
        if not bdir.is_dir():
            return {'ok': True, 'dir': str(bdir), 'layout': _detect_layout(),
                    'appVersion': app_ver, 'schemaVersion': schema_ver, 'records': []}
        try:
            res = ib.history(SimpleNamespace(command='list', out=bdir))
        except Exception as exc:
            raise HTTPException(status_code=500, detail=ib.message(exc)) from None
        return {'ok': True, 'dir': str(bdir), 'layout': _detect_layout(),
                'appVersion': app_ver, 'schemaVersion': schema_ver, 'records': res['records']}

    @app.post('/api/admin/instance-backups/create')
    def create_instance_backup(user: dict = auth):
        _require_admin(user)
        ib = _load_engine()
        bdir = _backup_dir(host)
        attach_dir = Path(host.ATTACH_DIR)
        cfg_path = Path(host.CONFIG_PATH)
        args = SimpleNamespace(
            root=Path(host.DB_PATH).parent,
            layout=_detect_layout(),
            db=Path(host.DB_PATH),
            config=cfg_path if cfg_path.is_file() else None,
            attachments=attach_dir if attach_dir.is_dir() else None,
            out=bdir,
            app_version=host.APP_VERSION,
        )
        try:
            rec = ib.create(args)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=ib.message(exc)) from None
        with closing(host.get_db()) as conn, conn:
            host.audit(conn, user, 'instance_backup.create', 'backup', rec['archive'], f"notes={rec.get('noteCount', 0)}")
        return {'ok': True, 'record': rec}

    @app.post('/api/admin/instance-backups/{name}/verify')
    def verify_instance_backup(name: str, user: dict = auth):
        _require_admin(user)
        ib, archive = _resolve_archive(host, name)
        try:
            with tempfile.TemporaryDirectory() as work:
                rec = ib.check(archive, Path(work))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=ib.message(exc)) from None
        return {'ok': True, 'record': rec}

    @app.get('/api/admin/instance-backups/{name}/download')
    def download_instance_backup(name: str, user: dict = auth):
        _require_admin(user)
        _, archive = _resolve_archive(host, name)
        return FileResponse(archive, media_type='application/zip', filename=archive.name)

    @app.post('/api/admin/instance-backups/{name}/restore-plan')
    def restore_plan_instance_backup(name: str, user: dict = auth):
        _require_admin(user)
        ib, archive = _resolve_archive(host, name)
        try:
            with tempfile.TemporaryDirectory() as work:
                rec = ib.check(archive, Path(work))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=ib.message(exc)) from None
        return {
            'ok': True,
            'record': rec,
            'commands': {k: _restore_cmd(archive.name, k) for k in ('native', 'docker', 'fnos')},
            'note': '为保护运行中的实例，恢复只允许写入全新空目录，不会覆盖或合并现有数据；请先停止目标服务后再切换目录。',
        }

    @app.post('/api/admin/instance-backups/rotate')
    def rotate_instance_backups(req: InstanceRotateReq, user: dict = auth):
        _require_admin(user)
        ib = _load_engine()
        bdir = _backup_dir(host)
        if not bdir.is_dir():
            return {'ok': True, 'applied': False, 'candidates': [], 'skipped': 0, 'keep': req.keep}
        try:
            res = ib.history(SimpleNamespace(command='rotate', out=bdir, keep=req.keep, apply=req.apply))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=ib.message(exc)) from None
        if req.apply and res.get('candidates'):
            with closing(host.get_db()) as conn, conn:
                host.audit(conn, user, 'instance_backup.rotate', 'backup', '', f"removed={len(res['candidates'])} keep={req.keep}")
        return {'ok': True, **res}
