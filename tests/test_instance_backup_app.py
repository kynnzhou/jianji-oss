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
        notes = restored.get('/api/notes', headers=login(restored)).json()['notes']
        note = next(n for n in notes if n['id'] == 'n')
        self.assertEqual((note['content'], note['tags']), (text, ['验证']))
        self.assertEqual(restored.get(url).content, png)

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
