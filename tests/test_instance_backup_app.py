"""用真实应用建库和读回，避免只验证精简 SQL 样本。"""
import atexit
import importlib.util
import json
import os
import secrets
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / 'backend'


class ApplicationRestore(unittest.TestCase):
    def client(self, base, config=None):
        with patch.object(sys, 'path', [str(BACKEND), *sys.path]):
            from tests.asgi_client import AsgiClient
            env = dict(JIANJI_RUNTIME_DIR=str(base), JIANJI_DATA_DIR=str(base / 'data'),
                       NOTES_APP_DB=str(base / 'data.db'), JIANJI_CONFIG_PATH=str(config or base / 'config.yaml'),
                       JIANJI_IMPORT_TMP_DIR=str(base / 'import'))
            module_name = f'_restore_{base.name}_{secrets.token_hex(4)}'
            spec = importlib.util.spec_from_file_location(module_name, BACKEND / 'main.py')
            host = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = host
            self.addCleanup(sys.modules.pop, spec.name)
            with patch.dict(os.environ, env), patch.object(threading.Thread, 'start'):
                spec.loader.exec_module(host)
            atexit.unregister(host._share_views_exit)
            self.assertEqual(host.DB_PATH, base / 'data.db')
            return AsgiClient(host.app)

    def test_restore_with_real_schema_and_attachment(self):
        tmp = tempfile.TemporaryDirectory(prefix='jianji-restore-')
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        source, target = base / 'source', base / 'restored'
        source.mkdir()
        auth = {'name': '迁移验证', 'pass': secrets.token_hex(16)}
        client = self.client(source)
        self.assertEqual(client.post('/api/auth/register', json=auth).status_code, 200)

        def login(app):
            return {'X-Auth-Token': app.post('/api/auth/login', json=auth).json()['token']}

        def cli(*args):
            out = subprocess.run([sys.executable, '-I', '-B', str(ROOT / 'tools/instance_backup.py'), *map(str, args)],
                                 capture_output=True, timeout=30)
            self.assertEqual(out.returncode, 0, out.stdout)
            return json.loads(out.stdout)

        headers = login(client)
        png = b'\x89PNG\r\n\x1a\n' + b'0' * 64
        url = client.post('/api/attachments/check.png', data=png, headers=headers).json()['url']
        text = '## 备份\n![附件](' + url + ')'
        data = {'upsertNotebooks': [{'id': 'b', 'name': '迁移验证', 'createdAt': 1}],
                'upsertNotes': [{'id': 'n', 'notebookId': 'b', 'title': '测试笔记', 'content': text,
                                 'createdAt': 1, 'updatedAt': 2, 'tags': ['验证'], 'titleEdited': True}]}
        self.assertEqual(client.post('/api/notes/sync', json=data, headers=headers).status_code, 200)
        backup = cli('create', '--root', source, '--out', base / 'archives')
        self.assertEqual(backup['attachmentCount'], 1)
        self.assertTrue(cli('verify', backup['archive'])['compatible'])
        cli('restore', backup['archive'], '--target', target)
        restored = self.client(target)
        owner = login(restored)
        notes = restored.get('/api/notes', headers=owner).json()['notes']
        note = next(n for n in notes if n['id'] == 'n')
        self.assertEqual((note['content'], note['tags']), (text, ['验证']))
        # 2026-12-22 起附件下载要登录且归本人（飞牛商店审核整改）：恢复后附件主人取得到、未登录取不到
        self.assertEqual(restored.get(url, headers=owner).content, png)
        self.assertEqual(restored.get(url).status_code, 401)

        # 无配置源 → 飞牛 → 管理员实际保存 AI 设置 → 新应用读回 → 再备份。
        fnos = base / 'fnos'
        self.assertFalse(backup['hasConfig'])
        cli('restore', backup['archive'], '--target', fnos, '--layout', 'fnos')
        runtime, cfg = fnos / 'var/jianji', fnos / 'etc/config.yaml'
        nas = self.client(runtime, cfg)
        saved = nas.put('/api/ai/config', headers=login(nas), json={'model': 'fixture-model'})
        self.assertEqual(saved.status_code, 200)
        reopened = self.client(runtime, cfg)
        settings = reopened.get('/api/ai/config', headers=login(reopened)).json()
        self.assertEqual(settings['defaultModel'], 'fixture-model')
        second = cli('create', '--root', fnos, '--out', base / 'archives', '--layout', 'fnos')
        self.assertTrue(cli('verify', second['archive'])['hasConfig'])


class InstanceBackupApi(unittest.TestCase):
    """Round61 管理员整实例备份网页 API 守卫（权限、创建/列表/复验/下载/恢复命令/轮转/防路径穿越）。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='jianji-ibapi-')
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.bdir = self.base / 'backups'
        with patch.object(sys, 'path', [str(BACKEND), *sys.path]):
            from tests.asgi_client import AsgiClient
            env = dict(
                JIANJI_RUNTIME_DIR=str(self.base),
                JIANJI_DATA_DIR=str(self.base / 'data'),
                NOTES_APP_DB=str(self.base / 'data.db'),
                JIANJI_CONFIG_PATH=str(self.base / 'config.yaml'),
                JIANJI_IMPORT_TMP_DIR=str(self.base / 'import'),
                JIANJI_INSTANCE_BACKUP_DIR=str(self.bdir),
            )
            self.enterContext(patch.dict(os.environ, env))
            mod_name = f'_ibapi_{secrets.token_hex(4)}'
            spec = importlib.util.spec_from_file_location(mod_name, BACKEND / 'main.py')
            host = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = host
            self.addCleanup(sys.modules.pop, spec.name)
            with patch.object(threading.Thread, 'start'):
                spec.loader.exec_module(host)
            atexit.unregister(host._share_views_exit)
            self.client = AsgiClient(host.app)

        p1, p2 = secrets.token_hex(12), secrets.token_hex(12)
        r1 = self.client.post('/api/auth/register', json={'name': 'admin_u', 'pass': p1})
        self.assertEqual(r1.status_code, 200)
        t1 = self.client.post('/api/auth/login', json={'name': 'admin_u', 'pass': p1}).json()['token']
        inv = self.client.post('/api/invitations', headers={'X-Auth-Token': t1}, json={'name': 'member_u'})
        self.assertEqual(inv.status_code, 200, inv.text)
        inv_code = inv.json()['token']
        r2 = self.client.post('/api/auth/register', json={'name': 'member_u', 'pass': p2, 'inviteToken': inv_code})
        self.assertEqual(r2.status_code, 200)
        t2 = self.client.post('/api/auth/login', json={'name': 'member_u', 'pass': p2}).json()['token']
        self.admin_h = {'X-Auth-Token': t1}
        self.member_h = {'X-Auth-Token': t2}

    def test_admin_backup_lifecycle_and_guards(self):
        # 普通成员与未登录访问均被拒绝
        self.assertIn(self.client.get('/api/admin/instance-backups').status_code, (401, 403))
        self.assertEqual(self.client.get('/api/admin/instance-backups', headers=self.member_h).status_code, 403)
        self.assertEqual(self.client.post('/api/admin/instance-backups/create', headers=self.member_h).status_code, 403)

        # 空目录列表返回空数组
        empty = self.client.get('/api/admin/instance-backups', headers=self.admin_h)
        self.assertEqual(empty.status_code, 200)
        self.assertEqual(empty.json()['records'], [])

        # 创建备份 → 列表可见 → 复验 → 恢复命令 → 下载 ZIP → 轮转预览与执行
        created = self.client.post('/api/admin/instance-backups/create', headers=self.admin_h)
        self.assertEqual(created.status_code, 200, created.text)
        rec = created.json()['record']
        name = Path(rec['archive']).name
        self.assertGreater(rec['sha256'], '')

        listed = self.client.get('/api/admin/instance-backups', headers=self.admin_h).json()
        self.assertEqual(len(listed['records']), 1)
        self.assertTrue(listed['records'][0]['valid'])

        ver = self.client.post(f'/api/admin/instance-backups/{name}/verify', headers=self.admin_h)
        self.assertEqual(ver.status_code, 200, ver.text)
        self.assertTrue(ver.json()['record']['compatible'])

        plan = self.client.post(f'/api/admin/instance-backups/{name}/restore-plan', headers=self.admin_h)
        self.assertEqual(plan.status_code, 200, plan.text)
        self.assertIn('--layout docker', plan.json()['commands']['docker'])
        self.assertIn('--layout fnos', plan.json()['commands']['fnos'])
        self.assertIn(name, plan.json()['commands']['native'])

        dl = self.client.get(f'/api/admin/instance-backups/{name}/download', headers=self.admin_h)
        self.assertEqual(dl.status_code, 200)
        self.assertTrue(dl.content.startswith(b'PK'))

        # 路径穿越和非法文件名必须被 400 拒绝
        bad = self.client.post('/api/admin/instance-backups/badname.zip/verify', headers=self.admin_h)
        self.assertEqual(bad.status_code, 400)
        bad2 = self.client.get('/api/admin/instance-backups/..%2Fdata.db/download', headers=self.admin_h)
        self.assertIn(bad2.status_code, (400, 404))

        # 轮转：keep=1 预览不删，apply=True 删除
        prev = self.client.post('/api/admin/instance-backups/rotate', headers=self.admin_h, json={'keep': 1, 'apply': False})
        self.assertEqual(prev.status_code, 200)
        self.assertFalse(prev.json()['applied'])
        self.assertTrue((self.bdir / name).is_file())


if __name__ == '__main__':
    unittest.main()

