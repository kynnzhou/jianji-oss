"""F02/F04/D01/F14/F15。临时实例、真实接口、假上游，不连接外部 AI。"""
import atexit
import datetime
import importlib.util
import json
import os
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import note_guard
from tests.asgi_client import AsgiClient


class NoteComparison(unittest.TestCase):
    def test_same_version_does_not_mask_changes(self):
        row = dict(title='标题', content='原文', tags='["工作"]', notebook_id='a', pinned=0,
                   title_edited=1, ai_excluded=0, deleted_at=None, created_at=1, updated_at=9)
        base = note_guard.state(row)
        self.assertNotIn('原文', json.dumps(base, ensure_ascii=False))
        for column, value, key in [('title', '改名', 'title'), ('content', '原文 ', 'content'),
                                   ('tags', '["新"]', 'tags'), ('notebook_id', 'b', 'notebookId'),
                                   ('deleted_at', 42, 'deletedAt'), ('ai_excluded', 1, 'aiExcluded'),
                                   ('pinned', 1, 'pinned'), ('title_edited', 0, 'titleEdited')]:
            actual = note_guard.state(dict(row, **{column: value}))
            self.assertEqual(note_guard.differences(base, actual, own_undo=True), [key])
        self.assertEqual(note_guard.differences(base, dict(base, updatedAt=10)), ['updatedAt'])
        self.assertIn('content', note_guard.differences({'updatedAt': 9}, base, client=True))


class AuditApi(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='jianji-note-guard-')
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        env = dict(JIANJI_RUNTIME_DIR=temp.name, JIANJI_DATA_DIR=str(root / 'data'),
                   JIANJI_CONFIG_PATH=str(root / 'config.yaml'), NOTES_APP_DB=str(root / 'notes.db'),
                   JIANJI_IMPORT_TMP_DIR=str(root / 'import'))
        spec = importlib.util.spec_from_file_location('_note_guard_host', BACKEND / 'main.py')
        host = self.host = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = host
        self.addCleanup(sys.modules.pop, spec.name)
        with patch.dict(os.environ, env), patch.object(threading.Thread, 'start'):
            spec.loader.exec_module(host)
        atexit.unregister(host._share_views_exit)
        self.addCleanup(host.IMPORT_EXECUTOR.shutdown)
        self.addCleanup(host.AI_EXECUTOR.shutdown)
        self.assertEqual(host.DB_PATH, root / 'notes.db')
        host.fire_webhooks_for_user = Mock()
        host._ai_stream_upstream = Mock(side_effect=AssertionError('不能访问外部模型'))
        host._embed_configured = Mock(return_value=False)
        self.client = AsgiClient(host.app)
        account = {'name': 'audit', 'pass': 'temporary-password'}
        self.assertEqual(self.client.post('/api/auth/register', json=account).status_code, 200)
        logged = self.client.post('/api/auth/login', json=account).json()
        self.uid = logged['user']['id']
        self.headers = {'X-Auth-Token': logged['token']}
        token = self.post('/api/tokens', {'name': '版本检查'})['token']
        self.pat = {'X-Access-Token': token}
        self.conn = host.get_db()
        self.addCleanup(self.conn.close)
        self.ts = host.now_ms()
        host.now_ms = lambda: self.ts
        self.note = dict(id='n', title='标题', content='原文', notebookId='a', tags=['甲'],
                         titleEdited=True, createdAt=self.ts, updatedAt=self.ts)
        result = self.sync(upsertNotes=[self.note], upsertNotebooks=[{'id': k, 'name': k} for k in 'ab'])
        self.assertEqual(result['noteVersions'], {'n': self.ts})

    def post(self, url, body, status=200, headers=None):
        r = self.client.post(url, headers=headers or self.headers, json=body)
        self.assertEqual(r.status_code, status, r.text[:300])
        return r.json()

    def sync(self, **data):
        return self.post('/api/notes/sync', data)

    def notes(self):
        return {n['id']: n for n in self.client.get('/api/notes', headers=self.headers).json()['notes']}

    def apply(self, *actions, **extra):
        result = self.post('/api/ai/agent/apply', dict(actions=actions, **extra))
        self.assertEqual(result['applied'], len(actions))
        return result['batchId']

    def revert(self, batch, status=200):
        return self.post('/api/ai/agent/revert', {'batchId': batch}, status)

    def execute(self, sql, *args):
        with self.conn:
            self.conn.execute(sql, args)

    def stale_pat(self, version):
        with patch.object(self.host, '_snapshot_revision_if_changed') as snapshot:
            result = self.client.put('/api/open/v1/notes/n', headers=self.pat,
                                     json={'content': '旧稿', 'expectedUpdatedAt': version})
            self.assertEqual(result.status_code, 409, result.text)
            snapshot.assert_not_called()

    def test_sync_versions_retry_and_restore_replay(self):
        changed = dict(self.note, content='同毫秒改写')
        for _ in range(2):
            saved = self.sync(upsertNotes=[changed])
            self.assertEqual(saved['noteVersions'], {'n': self.ts + 1})
            self.assertEqual(saved['applied']['notes'], 1)
        self.assertEqual(self.conn.execute('SELECT count(*) FROM note_revisions').fetchone()[0], 1)
        self.stale_pat(self.ts)
        self.assertEqual(self.sync(upsertNotes=[self.note])['noteVersions'], {})
        # 逻辑版本暂时领先墙钟，回传该版本仍可编辑。
        changed = dict(changed, updatedAt=self.ts + 1, tags=['乙'])
        version = self.sync(upsertNotes=[changed])['noteVersions']['n']
        self.assertEqual(version, self.ts + 2)
        old = dict(deleteNoteIds=['n'], deleteNoteVersions={'n': version})
        self.assertEqual(self.sync(**old)['applied']['deletedNotes'], 1)
        self.assertEqual(self.sync(**old)['applied']['deletedNotes'], 0)
        restored = self.post('/api/trash/n/restore', {})['note']
        self.assertGreater(restored['updatedAt'], version)
        replay = self.sync(**old)['applied']
        self.assertEqual((replay['deletedNotes'], replay['stale'], replay['staleDeleteNoteIds']), (0, 1, ['n']))
        self.assertEqual(self.notes()['n'], restored)
        self.assertEqual(self.sync(deleteNoteIds=['n'], deleteNoteVersions={'n': restored['updatedAt']})
                         ['applied']['deletedNotes'], 1)
        pat_note = self.post('/api/open/v1/notes/n/restore', {}, headers=self.pat)['note']
        self.assertGreater(pat_note['updatedAt'], restored['updatedAt'])
        self.stale_pat(restored['updatedAt'])

    def test_delete_mapping_partial_bad_values_and_legacy(self):
        self.sync(upsertNotes=[dict(self.note, id='m')])
        for value in (True, '1', 1.2):
            self.post('/api/notes/sync', {'deleteNoteIds': ['n'], 'deleteNoteVersions': {'n': value}}, 422)
        result = self.sync(deleteNoteIds=['m', 'n'], deleteNoteVersions={'m': self.ts})['applied']
        self.assertEqual((result['staleDeleteNoteIds'], result['deletedNotes']), (['n'], 1))
        self.assertIn('n', self.notes())
        self.assertEqual(self.sync(deleteNoteIds=['n'])['applied']['deletedNotes'], 1)
        self.assertEqual(self.notes(), {})

    def test_expected_states_check_initial_state_before_any_write(self):
        actions = [{'op': 'append', 'noteId': 'n', 'text': '追加'}, {'op': 'tag', 'noteIds': ['n'], 'add': ['乙']}]
        before = self.notes()
        with patch.object(self.host, '_snapshot_revision_if_changed') as snapshot:
            for state in ({}, {'n': {'updatedAt': self.ts}}, {'n': dict(self.note, content='旧正文')},
                          {'n': dict(self.note, updatedAt=self.ts - 1)}):
                self.post('/api/ai/agent/apply', {'actions': actions, 'expectedStates': state}, 409)
            snapshot.assert_not_called()
        self.assertEqual(self.notes(), before)
        self.assertEqual(self.conn.execute('SELECT count(*) FROM agent_ops').fetchone()[0], 0)
        batch = self.apply(*actions, expectedStates=before)
        self.assertEqual(self.notes()['n']['updatedAt'], self.ts + 2)
        self.stale_pat(self.ts + 1)
        self.assertEqual(self.revert(batch), dict(ok=True, reverted=2, skipped=0, conflicts=[]))
        self.assertEqual(self.notes()['n']['updatedAt'], self.ts + 4)
        self.assertEqual(self.notes()['n']['content'], '原文')
        self.stale_pat(self.ts + 2)
        self.revert(batch, 404)

    def test_proposal_keeps_first_read_even_if_edited_during_generation(self):
        def upstream(cfg, messages):
            if len(messages) == 2:
                return json.dumps({'tool': 'read', 'noteId': 'n'})
            self.execute("UPDATE notes SET content = '新手稿' WHERE id = 'n'")
            return json.dumps({'actions': [{'op': 'content', 'noteId': 'n', 'content': '提案'}]})
        with patch.object(self.host, '_agent_call_once', side_effect=upstream):
            events = list(self.host._agent_loop_events({}, self.uid, '修改', [], 'n', self.host._AiCharge(self.uid)))
        final = json.loads(events[-1].removeprefix('data: '))
        self.assertEqual(final['type'], 'final')
        self.assertIn('contentHash', final['expectedStates']['n'])
        self.assertNotIn('content', final['expectedStates']['n'])
        self.post('/api/ai/agent/apply', final, 409)
        self.assertEqual(self.notes()['n']['content'], '新手稿')
        self.execute("UPDATE notes SET content = '原文' WHERE id = 'n'")
        self.post('/api/ai/agent/apply', final)
        self.assertEqual(self.notes()['n']['content'], '提案')

    def test_reverse_repeated_operations_and_metadata_versions(self):
        move = {'op': 'move', 'noteIds': ['n', 'n'], 'notebookId': 'b'}
        tag = {'op': 'tag', 'noteIds': ['n'], 'add': ['乙']}
        batch = self.apply(move)
        self.stale_pat(self.ts)
        self.assertEqual(self.revert(batch)['reverted'], 1)
        self.stale_pat(self.ts + 1)
        batch = self.apply(tag)
        self.revert(batch)
        self.stale_pat(self.ts + 3)
        self.assertEqual(self.conn.execute('SELECT count(*) FROM note_revisions').fetchone()[0], 0)
        batch = self.apply({'op': 'content', 'noteId': 'n', 'content': '第一版'},
                           {'op': 'append', 'noteId': 'n', 'text': '第二版'}, tag, move,
                           {'op': 'trash', 'noteIds': ['n']})
        self.assertEqual(self.revert(batch), dict(ok=True, reverted=5, skipped=0, conflicts=[]))
        n = self.notes()['n']
        self.assertEqual((n['content'], n['tags'], n['notebookId'], n['updatedAt']), ('原文', ['甲'], 'a', self.ts + 14))

    def test_revert_keeps_manual_edits_and_rolls_back_unaffected_notes(self):
        self.sync(upsertNotes=[dict(self.note, id=k) for k in 'mtu'])
        batch = self.apply({'op': 'append', 'noteId': 'n', 'text': 'AI'},
                           {'op': 'content', 'noteId': 'n', 'content': '重写'},
                           {'op': 'move', 'noteIds': ['m'], 'notebookId': 'b'},
                           {'op': 'tag', 'noteIds': ['t', 'u'], 'add': ['自动']},
                           {'op': 'create', 'title': '新建'})
        created = next(iter(self.notes().keys() - set('nmtu')))
        self.execute("UPDATE notes SET content = '保留人工正文' WHERE id = 'n'")
        self.execute("UPDATE notes SET notebook_id = 'a' WHERE id = 'm'")
        self.execute('UPDATE notes SET tags = ? WHERE id = ?', '["人工"]', 't')
        self.execute("UPDATE notes SET title = '人工改名' WHERE id = ?", created)
        before = self.notes()
        with patch.object(self.host, '_snapshot_revision_if_changed') as snapshot:
            result = self.revert(batch)
            snapshot.assert_not_called()
        self.assertEqual((result['reverted'], result['skipped']), (1, 5))
        self.assertEqual(result['conflicts'], [dict(noteId=nid, op=op, reason='changed', fields=[field])
                         for nid, op, field in [(created, 'create', 'title'), ('t', 'tag', 'tags'),
                                               ('m', 'move', 'notebookId'), ('n', 'content', 'content'),
                                               ('n', 'append', 'content')]])
        after = self.notes()
        self.assertEqual(after['u']['tags'], ['甲'])
        for nid in ('n', 'm', 't', created):
            self.assertEqual(after[nid], before[nid])

    def test_legacy_journal_and_manual_restore_are_never_overwritten(self):
        batch = self.apply({'op': 'append', 'noteId': 'n', 'text': '后缀'})
        self.execute('UPDATE agent_ops SET before_json=? WHERE batch_id=?', json.dumps({'notes': {'n': '原文'}}), batch)
        self.assertEqual(self.revert(batch)['conflicts'][0]['reason'], 'missing_snapshot')
        self.assertIn('后缀', self.notes()['n']['content'])
        batch = self.apply({'op': 'trash', 'noteIds': ['n']})
        restored = self.post('/api/trash/n/restore', {})['note']
        self.sync(deleteNoteIds=['n'], deleteNoteVersions={'n': restored['updatedAt']})
        self.assertEqual(self.revert(batch)['skipped'], 1)
        self.assertNotIn('n', self.notes())

    def test_today_counts_across_midnight_and_detail_cap(self):
        today = datetime.date.today()
        midnight = datetime.datetime.combine(today, datetime.time.min)
        start = int(midnight.timestamp() * 1000)
        end = int((midnight + datetime.timedelta(days=1)).timestamp() * 1000)
        self.execute("UPDATE notes SET created_at=? WHERE id='n'", start - 1)
        def insert(nid, created, deleted=None):
            self.execute('INSERT INTO notes(id,user_id,title,created_at,updated_at,deleted_at) VALUES(?,?,?,?,?,?)',
                         nid, self.uid, nid, created, created, deleted)
        insert('tomorrow', end)
        insert('trash', start, start + 1)
        for count in (0, 20, 21):
            if count == 20:
                for i in range(20):
                    insert(str(i), start + i)
            if count == 21:
                insert('late', end - 1)
            data = self.client.get('/api/stats/daily', headers=self.headers).json()
            self.assertEqual(data['todayCount'], count)
            self.assertEqual(len(data['today']), min(20, count))
            self.assertEqual(count, {r['day']: r['count'] for r in data['days']}.get(today.isoformat(), 0))
            self.assertTrue(all(start <= r['createdAt'] < end for r in data['today']))
        self.assertEqual(data['today'][0]['id'], 'late')
        self.assertNotIn('0', [r['id'] for r in data['today']])

    def test_effective_limit_and_refund_are_shared(self):
        h = self.host
        for shared, personal, limit in [(1, None, 1), (10, 1, 1), (1, 3, 3), (0, 1, 1), (1, 0, 0), (0, None, 0)]:
            with self.subTest(shared=shared, personal=personal):
                h.AI_CFG['daily_limit_per_user'] = shared
                self.execute('INSERT OR REPLACE INTO ai_prefs(user_id,daily_limit) VALUES(?,?)', self.uid, personal)
                self.execute('INSERT OR REPLACE INTO ai_usage(user_id,day,count) VALUES(?,?,1)', self.uid, h._ai_today())
                receipt = h._AiCharge(self.uid)
                allowed = h._ai_try_count_usage_quiet(self.conn, self.uid, receipt=receipt)
                self.assertEqual(allowed, limit != 1)
                self.assertEqual(h._ai_quota_used(self.conn, self.uid), 2 if limit > 1 else 1)
                receipt.refund()
                receipt.refund()
                self.assertEqual(h._ai_quota_used(self.conn, self.uid), 1)
                if not allowed:
                    with self.assertRaises(h.HTTPException) as exc:
                        h._ai_count_usage(self.conn, self.uid)
                    self.assertEqual(exc.exception.status_code, 429)
                    self.assertFalse(self.conn.in_transaction)
                else:
                    self.assertEqual(h._ai_count_usage(self.conn, self.uid), (2 if limit else 1, limit))

    def test_last_quota_slot_and_refund_after_midnight(self):
        h = self.host
        h.AI_CFG['daily_limit_per_user'] = 1
        barrier = threading.Barrier(2)
        def charge(_):
            with closing(h.get_db()) as conn:
                receipt = h._AiCharge(self.uid)
                barrier.wait(timeout=5)
                return receipt if h._ai_try_count_usage_quiet(conn, self.uid, receipt=receipt) else None
        with patch.object(h, '_ai_today', return_value='2026-12-15'), ThreadPoolExecutor(max_workers=2) as pool:
            winners = [r for r in pool.map(charge, range(2)) if r]
        self.assertEqual(len(winners), 1)
        with patch.object(h, '_ai_today', return_value='2026-12-16'):
            self.assertEqual(h._ai_count_usage(self.conn, self.uid), (1, 1))
            winners[0].refund()
            self.assertEqual(h._ai_quota_used(self.conn, self.uid), 1)
            self.assertEqual(h._ai_quota_used(self.conn, self.uid, '2026-12-15'), 0)

    def test_auto_assist_rechecks_content_and_tags_advance_version(self):
        h = self.host
        self.execute("INSERT OR REPLACE INTO ai_prefs(user_id,auto_summary,auto_tag_mode,daily_limit) VALUES(?,1,'apply',1)", self.uid)
        self.execute("UPDATE notes SET content=? WHERE id='n'", '初稿' * 100)
        h._chat_cfg_for = Mock(return_value={})
        h._chat_ready = Mock(return_value=True)
        def edit_during_call(*args):
            self.execute("UPDATE notes SET content=? WHERE id='n'", '手改' * 100)
            return '过期摘要', ['过期标签']
        h._ai_call_assist_model = Mock(side_effect=edit_during_call)
        h._auto_assist_async(self.uid, 'n')
        self.assertEqual(self.notes()['n']['tags'], ['甲'])
        self.assertEqual(self.notes()['n']['content'], '手改' * 100)
        self.assertEqual(h._ai_quota_used(self.conn, self.uid), 0)
        h._ai_call_assist_model = Mock(side_effect=RuntimeError('上游失败'))
        h._auto_assist_async(self.uid, 'n')
        self.assertEqual(h._ai_quota_used(self.conn, self.uid), 0)
        h._ai_call_assist_model = Mock(return_value=('有效摘要', ['新增']))
        h._auto_assist_async(self.uid, 'n')
        h._auto_assist_async(self.uid, 'n')
        h._ai_call_assist_model.assert_called_once()
        note = self.notes()['n']
        self.assertEqual((note['tags'], note['aiSummary'], note['updatedAt']), (['甲', '新增'], '有效摘要', self.ts + 1))
        self.assertEqual(h._ai_quota_used(self.conn, self.uid), 1)
        self.stale_pat(self.ts)
