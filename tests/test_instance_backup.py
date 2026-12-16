"""Isolated subprocess tests. No backend imports, service startup or real data."""
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import zipfile
from contextlib import closing
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / 'tools/instance_backup.py'
APP = (ROOT / 'VERSION').read_text(encoding='utf-8-sig').strip()
SCHEMA = int(re.search(r'^DB_SCHEMA_VERSION\s*=\s*(\d+)',
                       (ROOT / 'backend/main.py').read_text(encoding='utf-8'), re.M)[1])
sys.path.insert(0, str(ROOT / 'tools'))
from instance_layout import SCHEMA_ADDITIONS, required_columns

REL = '202612/' + 'a' * 32 + '.png'
DATA = b'fixture image\x00\xff'


class InstanceBackup(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.source = self.base / 'sample source'
        self.source.mkdir()
        self.out = self.base / 'archives'
        self.target = self.base / 'restored'
        self.db = self.source / 'data.db'
        self.conn = sqlite3.connect(self.db)
        self.addCleanup(self.conn.close)
        self.assertEqual(max(SCHEMA_ADDITIONS), SCHEMA, '结构版本变更后请核对备份工具必需表列')
        for name, cols in required_columns(SCHEMA).items():
            self.conn.execute(f'CREATE TABLE {name} ({", ".join(sorted(cols))})')
        self.conn.executescript('''
            PRAGMA journal_mode=WAL;
            PRAGMA wal_autocheckpoint=0;
            INSERT INTO users(id) VALUES('u');
            INSERT INTO note_revisions(content) VALUES('revision');
            PRAGMA wal_checkpoint(TRUNCATE);
        ''')
        self.conn.execute("INSERT INTO app_meta(key,value) VALUES('schema_version',?)", (str(SCHEMA),))
        self.conn.execute("INSERT INTO notes(id,content) VALUES('n','仅在 WAL 中')")
        self.conn.execute("INSERT INTO attachments(id,path,size) VALUES('a',?,?)", (REL, len(DATA)))
        self.conn.commit()
        self.asset = self.source / 'data/attachments' / REL
        self.asset.parent.mkdir(parents=True)
        self.asset.write_bytes(DATA)
        self.cfg = self.source / 'config.yaml'
        self.cfg.write_bytes(b'port: 8123\nai:\n  marker: synthetic-only\n')

    def cli(self, *args, ok=True):
        cmd = [sys.executable, '-I', '-B', str(CLI), *map(str, args)]
        proc = subprocess.run(cmd, cwd=self.base, capture_output=True, timeout=25,
                              env=dict(os.environ, NOTES_APP_DB=str(self.base / 'ignored.db'),
                                       JIANJI_CONFIG_PATH=str(self.base / 'ignored.yaml')))
        self.assertEqual(proc.returncode, 0 if ok else 1, (cmd, proc.stdout, proc.stderr))
        self.assertNotIn(b'synthetic-only', proc.stdout + proc.stderr)
        response = json.loads(proc.stdout)
        self.assertIs(response['ok'], ok)
        self.assertEqual(response['command'], args[0])
        return response

    def create(self, *extra, ok=True):
        return self.cli('create', '--root', self.source, '--out', self.out, *extra, ok=ok)

    def test_wal_round_trip_native_fnos_docker_native(self):
        self.assertGreater(Path(str(self.db) + '-wal').stat().st_size, 0)
        self.conn.execute("INSERT INTO notes(id,content) VALUES('uncommitted','not included')")
        (self.source / 'other-app').mkdir()
        (self.source / 'other-app/private').write_bytes(b'not included')
        (self.asset.parent / 'extra.txt').write_bytes(b'not included')
        first = self.create()
        archive = Path(first['archive'])
        self.assertEqual(first['appVersion'], APP)
        self.assertEqual(first['schemaVersion'], SCHEMA)
        self.assertEqual(first['noteCount'], 1)
        self.assertEqual(first['attachmentBytes'], len(DATA))
        self.assertEqual(first['sha256'], hashlib.sha256(archive.read_bytes()).hexdigest())
        with zipfile.ZipFile(archive) as z:
            self.assertEqual(set(z.namelist()), {'data.db', 'config.yaml', 'manifest.json', 'attachments/' + REL})
        self.assertTrue(self.cli('verify', archive)['compatible'])
        self.assertFalse(self.target.exists())
        for kind, runtime, etc in [('fnos', 'var/jianji', 'etc'), ('docker', 'var/lib/jianji', 'etc/jianji'),
                                   ('native', '.', '.')]:
            dst = self.base / kind
            if kind == 'native':
                dst.mkdir()
            self.cli('restore', archive, '--target', dst, '--layout', kind)
            self.assertEqual((dst / runtime / 'data/attachments' / REL).read_bytes(), DATA)
            self.assertEqual((dst / etc / 'config.yaml').read_bytes(), self.cfg.read_bytes())
            with closing(sqlite3.connect((dst / runtime / 'data.db').as_uri() + '?mode=ro', uri=True)) as db:
                self.assertEqual(db.execute('SELECT content FROM notes').fetchall(), [('仅在 WAL 中',)])
                self.assertEqual(db.execute('SELECT content FROM note_revisions').fetchone(), ('revision',))
            if kind == 'fnos':
                (dst / 'etc/host-port').write_bytes(b'18099\n')
            info = self.cli('create', '--root', dst, '--layout', kind, '--out', self.out)
            archive = Path(info['archive'])
            if kind == 'fnos':
                self.assertTrue(info['hasHostPort'])
                self.cli('restore', archive, '--target', self.target, '--layout', 'fnos')
                self.assertEqual((self.target / 'etc/host-port').read_bytes(), b'18099\n')
        self.assertEqual(self.conn.execute('SELECT count(*) FROM notes').fetchone()[0], 2)

    def test_overrides_and_portable_config(self):
        self.cfg.write_bytes(b'attachments_dir: D:/obsolete/attachments\nport: 8111\n')
        self.create(ok=False)
        root = self.base / 'split'
        root.mkdir()
        result = self.cli('create', '--layout', 'fnos', '--root', root, '--out', self.out,
                          '--attachments', self.source / 'data/attachments', '--config', self.cfg, '--db', self.db)
        self.assertTrue(result['warnings'])
        self.cli('restore', result['archive'], '--target', self.target)
        self.assertEqual(yaml.safe_load((self.target / 'config.yaml').read_bytes()), {'port': 8111})
        self.assertIn(b'obsolete', self.cfg.read_bytes())

    def test_missing_assets_size_and_unsafe_path(self):
        self.asset.unlink()
        self.create(ok=False)
        self.asset.write_bytes(b'too short')
        self.create(ok=False)
        self.conn.execute("UPDATE attachments SET path='../other-app/file'")
        self.conn.commit()
        self.create(ok=False)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_empty_instance_defaults_and_missing_explicit_config(self):
        self.cfg.unlink()
        self.conn.execute('DELETE FROM attachments')
        self.conn.commit()
        self.create('--config', self.cfg, ok=False)
        info = self.create()
        self.assertFalse(info['hasConfig'])
        self.cli('restore', info['archive'], '--target', self.target, '--layout', 'fnos')
        self.assertTrue((self.target / 'var/jianji/data/attachments').is_dir())
        self.check_appendable_config(self.target, {})

    def check_appendable_config(self, target, expected):
        cfg = target / 'etc/config.yaml'
        raw = cfg.read_bytes()
        self.assertTrue(raw)
        self.assertEqual(yaml.safe_load(raw) or {}, expected)
        cfg.write_bytes(raw + b'\nai:\n  model: local\n')
        self.assertEqual(yaml.safe_load(cfg.read_bytes()), dict(expected, ai={'model': 'local'}))
        self.cli('create', '--root', target, '--layout', 'fnos', '--out', self.out)

    def test_empty_or_flow_mapping_restores_as_appendable_yaml(self):
        for index, raw in enumerate([b'', b'{}\n', b'null', b'attachments_dir: null', b'{port: 8008}']):
            with self.subTest(raw=raw):
                self.cfg.write_bytes(raw)
                target = self.base / f'fnos-{index}'
                self.cli('restore', self.create()['archive'], '--target', target, '--layout', 'fnos')
                self.check_appendable_config(target, {'port': 8008} if b'port:' in raw else {})

    def test_existing_instance_never_overwritten(self):
        archive = self.create()['archive']
        self.target.mkdir()
        for name in ['data.db', 'data.db-wal', 'config.yaml', '.hidden']:
            sentinel = self.target / name
            sentinel.write_bytes(b'keep me')
            self.cli('restore', archive, '--target', self.target, ok=False)
            self.assertEqual(sentinel.read_bytes(), b'keep me')
            self.assertEqual(list(self.target.iterdir()), [sentinel])
            sentinel.unlink()
        self.cli('restore', archive, '--target', self.source, ok=False)

    def test_bad_archive_and_external_digest(self):
        info = self.create()
        archive = Path(info['archive'])
        archive.with_suffix('.json').unlink()
        self.cli('verify', archive, ok=False)
        self.cli('verify', archive, '--sha256', info['sha256'])
        self.cli('verify', archive, '--sha256', 'f' * 64, ok=False)
        with zipfile.ZipFile(archive) as z:
            original = {name: z.read(name) for name in z.namelist()}
        for i, name in enumerate(['missing', 'digest', 'escape', 'schema', 'corrupt', 'foreign']):
            entries = original.copy()
            spec = json.loads(entries['manifest.json'])
            if name == 'missing':
                del entries['attachments/' + REL]
                del spec['files']['attachments/' + REL]
            if name == 'digest':
                entries['attachments/' + REL] = b'z' * len(DATA)
            if name == 'escape':
                entries['../escape'] = b'x'
            if name == 'schema':
                spec['schemaVersion'] += 1
            if name == 'corrupt':
                entries['data.db'] = b'not a database'
                spec['files']['data.db'] = dict(size=len(entries['data.db']),
                                               sha256=hashlib.sha256(entries['data.db']).hexdigest())
            if name == 'foreign':
                entries['other-app/data.db'] = b'x'
            entries['manifest.json'] = json.dumps(spec).encode()
            altered = self.base / f'bad{i}.zip'
            with zipfile.ZipFile(altered, 'x') as z:
                for key, data in entries.items():
                    z.writestr(key, data)
            self.cli('restore', altered, '--target', self.target, '--sha256',
                     hashlib.sha256(altered.read_bytes()).hexdigest(), ok=False)
            self.assertFalse(self.target.exists())
            self.assertFalse((self.base / 'escape').exists())

    def test_source_parent_version_and_precedence(self):
        parent = self.source.parent / 'VERSION'
        parent.write_text('1.0.40')
        self.assertEqual(self.create()['appVersion'], '1.0.40')
        parent.write_text('9999.0.0')
        future = self.create()
        self.assertFalse(future['compatible'])
        self.cli('restore', future['archive'], '--target', self.target, ok=False)
        (self.source / 'VERSION').write_text('1.0.2')
        self.assertEqual(self.create()['appVersion'], '1.0.2')
        (self.source / '_internal').mkdir()
        (self.source / '_internal/VERSION').write_text('1.0.3')
        self.assertEqual(self.create()['appVersion'], '1.0.3')
        self.assertEqual(self.create('--app-version', '1.0.4')['appVersion'], '1.0.4')

    def test_schema_thresholds(self):
        self.conn.execute('ALTER TABLE notes DROP COLUMN ai_excluded')
        self.conn.commit()
        self.assertIn('ai_excluded', self.create(ok=False)['error'])
        self.conn.execute("UPDATE app_meta SET value='2'")
        self.conn.commit()
        self.create()
        self.conn.execute('ALTER TABLE sessions DROP COLUMN token_hash')
        self.conn.commit()
        self.assertIn('token_hash', self.create(ok=False)['error'])
        self.conn.execute("UPDATE app_meta SET value='1'")
        self.conn.commit()
        self.create()
        self.conn.execute('ALTER TABLE notes DROP COLUMN user_id')
        self.conn.commit()
        self.assertIn('user_id', self.create(ok=False)['error'])

    def test_incomplete_schema_never_evicts_good_archive(self):
        good = Path(self.create()['archive'])
        damaged = Path(self.create()['archive'])
        self.conn.execute('DROP TABLE note_revisions')
        self.assertIn('note_revisions', self.create(ok=False)['error'])
        # 模拟旧工具生成的缺表包。内外摘要均正确，只有业务结构校验能拦下它。
        with zipfile.ZipFile(damaged) as z:
            entries = {name: z.read(name) for name in z.namelist()}
        snapshot = self.base / 'damaged.db'
        with closing(sqlite3.connect(snapshot)) as db:
            self.conn.backup(db)
        entries['data.db'] = raw = snapshot.read_bytes()
        spec = json.loads(entries['manifest.json'])
        spec['files']['data.db'] = dict(size=len(raw), sha256=hashlib.sha256(raw).hexdigest())
        entries['manifest.json'] = json.dumps(spec).encode()
        with zipfile.ZipFile(damaged, 'w') as z:
            for name, data in entries.items():
                z.writestr(name, data)
        record = damaged.with_suffix('.json')
        meta = json.loads(record.read_bytes())
        meta['sha256'] = hashlib.sha256(damaged.read_bytes()).hexdigest()
        record.write_bytes(json.dumps(meta).encode())
        self.assertIn('note_revisions', self.cli('verify', damaged, ok=False)['error'])
        self.cli('restore', damaged, '--target', self.target, ok=False)
        self.assertFalse(self.target.exists())
        result = self.cli('rotate', '--out', self.out, '--keep', 1, '--apply')
        self.assertEqual((result['candidates'], result['skipped']), ([], 1))
        self.cli('verify', good)

    def test_version_rules(self):
        future = self.create('--app-version', '9999.0.0')['archive']
        self.assertFalse(self.cli('verify', future)['compatible'])
        self.cli('restore', future, '--target', self.target, ok=False)
        self.conn.execute('UPDATE app_meta SET value=?', (str(SCHEMA + 1),))
        self.conn.commit()
        self.create(ok=False)
        self.conn.execute("UPDATE app_meta SET value='1'")
        self.conn.commit()
        old = self.create('--app-version', '1.0.0')
        self.assertTrue(old['warnings'])
        self.cli('restore', old['archive'], '--target', self.target)
        with closing(sqlite3.connect(self.target / 'data.db')) as db:
            self.assertEqual(db.execute('SELECT value FROM app_meta').fetchone()[0], '1')

    def test_history_and_opt_in_retention(self):
        a, b, c = [Path(self.create()['archive']) for _ in range(3)]
        c.write_bytes(b'damaged')
        other = self.out / 'other.zip'
        other.write_bytes(b'unrelated')
        rows = self.cli('list', '--out', self.out)['records']
        self.assertEqual([r['valid'] for r in rows], [False, True, True])
        self.cli('rotate', '--out', self.out, '--keep', '0', '--apply', ok=False)
        args = ('rotate', '--out', self.out, '--keep', '1')
        self.assertEqual(self.cli(*args)['candidates'], [str(a)])
        self.assertTrue(a.exists())
        self.cli(*args, '--apply')
        self.assertFalse(a.exists() or a.with_suffix('.json').exists())
        self.assertTrue(all(p.exists() for p in [b, c, other]))
        self.cli('verify', b)

    def test_packaged_version_and_missing_archive_record(self):
        folder = self.source / '_internal'
        folder.mkdir()
        (folder / 'VERSION').write_text('1.0.1\n', encoding='utf-8')
        info = self.create()
        self.assertEqual(info['appVersion'], '1.0.1')
        Path(info['archive']).unlink()
        rows = self.cli('list', '--out', self.out)['records']
        self.assertEqual(len(rows), 1)
        self.assertFalse(rows[0]['valid'])

    def test_directory_link_does_not_redirect_restore(self):
        archive = self.create()['archive']
        foreign = self.base / 'foreign'
        foreign.mkdir()
        try:
            self.target.symlink_to(foreign, target_is_directory=True)
        except OSError:
            if os.name != 'nt':
                raise
            subprocess.run(['cmd.exe', '/d', '/c', 'mklink', '/j', str(self.target), str(foreign)],
                           cwd=self.base, capture_output=True, check=True)
        self.cli('restore', archive, '--target', self.target / 'empty', ok=False)
        self.assertEqual(list(foreign.iterdir()), [])

    def test_reject_hardlinks(self):
        os.link(self.asset, self.base / 'foreign')
        self.create(ok=False)


if __name__ == '__main__':
    unittest.main()
