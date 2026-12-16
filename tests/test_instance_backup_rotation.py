"""每日备份与迁移快照轮转，只使用临时实例，绝不启动循环或应用。"""
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

with patch.object(sys, 'path', [str(Path(__file__).resolve().parents[1] / 'backend'), *sys.path]):
    import backup_db
    import backup_loop


class BackupRotation(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.runtime = self.base / 'var' / 'jianji'
        self.daily = self.base / 'etc' / 'backup'
        self.migrations = self.runtime / 'data' / 'backup'
        for folder in (self.daily, self.migrations):
            folder.mkdir(parents=True)
        self.db = self.runtime / 'data.db'
        self.log = self.daily.parent / 'backup.log'
        self.cfg = self.daily.parent / 'config.yaml'
        with closing(sqlite3.connect(self.db)) as db:
            db.executescript('PRAGMA journal_mode=WAL; CREATE TABLE users(id); CREATE TABLE notes(id);'
                             'INSERT INTO notes VALUES(42);')
        self.enterContext(patch.object(backup_db, '_LOG_PATH', self.log))
        self.enterContext(patch.object(backup_db.time, 'strftime', return_value='20261215-123456'))

    def backup(self, **kwargs):
        return backup_db.main(self.db, self.daily, self.log, self.cfg, **kwargs)

    @staticmethod
    def snapshots(folder, family, count):
        paths = []
        for index in range(1, count + 1):
            suffix = '' if index == 1 else f'-{index}'
            path = folder / f'{family}-20261214-224400{suffix}.db'
            path.write_bytes(b'fixture')
            paths.append(path)
        return paths

    def test_sidecar_rotates_each_volume_in_numeric_order(self):
        old = self.snapshots(self.daily, 'data', backup_db.KEEP + 2)
        cold = self.snapshots(self.migrations, 'pre-migration', 12)
        untouched = (self.snapshots(self.daily, 'pre-migration', 10)
                     + self.snapshots(self.migrations, 'data', 17))
        for path in (old[0], cold[0], cold[-1]):
            for suffix in ('-wal', '-shm'):
                Path(str(path) + suffix).touch()
        with patch.dict(os.environ, JIANJI_RUNTIME_DIR=str(self.runtime), JIANJI_DATA_DIR=''), \
                patch.multiple(backup_loop, DB=self.db, OUT_DIR=self.daily, LOG=self.log, CFG=self.cfg):
            backup_loop._run_once('test')
        current = self.daily / 'data-20261215-123456.db'
        self.assertEqual(set(self.daily.glob('data-*.db')), set(old[-13:] + [current]))
        self.assertEqual(set(self.migrations.glob('pre-migration-*.db')), set(cold[-7:]))
        for suffix in ('-wal', '-shm'):
            self.assertFalse(Path(str(old[0]) + suffix).exists())
            self.assertFalse(Path(str(cold[0]) + suffix).exists())
            self.assertTrue(Path(str(cold[-1]) + suffix).exists())
        self.assertTrue(all(p.exists() for p in untouched))
        with closing(sqlite3.connect(current.as_uri() + '?mode=ro', uri=True)) as db:
            self.assertEqual(db.execute('SELECT id FROM notes').fetchall(), [(42,)])

    def test_explicit_data_directory_overrides_runtime(self):
        custom = self.base / 'custom'
        with patch.dict(os.environ, JIANJI_RUNTIME_DIR=str(self.runtime), JIANJI_DATA_DIR=str(custom)), \
                patch.object(backup_db, 'main', return_value=0) as run:
            backup_loop._run_once('test')
        self.assertEqual(run.call_args.kwargs['migration_dir'], custom / 'backup')

    def test_native_shared_directory_and_same_second_retry(self):
        cold = self.snapshots(self.daily, 'pre-migration', 11)
        manual = [self.daily / 'pre-migration-manual.db', self.daily / 'data-private.db']
        for path in manual:
            path.touch()
        with patch.object(backup_db, 'KEEP', 2):
            for _ in range(11):
                self.assertEqual(self.backup(), 0)
        self.assertEqual({p.name for p in self.daily.glob('data-2026*.db')},
                         {'data-20261215-123456-10.db', 'data-20261215-123456-11.db'})
        self.assertEqual(set(self.daily.glob('pre-migration-2026*.db')), set(cold[-7:]))
        self.assertTrue(all(p.exists() for p in manual))

    def test_failure_never_replaces_or_rotates_existing_backups(self):
        self.assertEqual(self.backup(), 0)
        self.snapshots(self.daily, 'data', 16)
        self.snapshots(self.migrations, 'pre-migration', 12)

        def inventory():
            return {p: p.read_bytes() for folder in (self.daily, self.migrations) for p in folder.iterdir()}

        before = inventory()
        with patch.object(backup_db, '_publish', side_effect=OSError('disk full')):
            self.assertEqual(self.backup(migration_dir=self.migrations), 2)
        self.assertEqual(inventory(), before)
        with closing(sqlite3.connect(self.db)) as db:
            db.execute('DROP TABLE notes')
        self.assertEqual(self.backup(migration_dir=self.migrations), 3)
        self.assertEqual(inventory(), before)
