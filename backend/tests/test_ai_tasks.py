"""Round62 定时动手。每例独立加载主模块和临时库，不导入 test_api，不接触共享库或上游。"""
import atexit
import importlib.util
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi import FastAPI

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import ai_task_runner as runner
import ai_task_schedule as schedule
import ai_tasks
from tests.asgi_client import AsgiClient


def ms(year, month, day, hour=0, minute=0):
    return int(datetime(year, month, day, hour, minute).timestamp() * 1000)


class TestTaskSchedule(unittest.TestCase):
    def test_natural_language_and_calendar(self):
        now = ms(2026, 12, 14, 10)
        for text, kind, expected in (
            ('明天下午三点半', 'once', ms(2026, 12, 15, 15, 30)),
            ('2027-01-03 15:30', 'once', ms(2027, 1, 3, 15, 30)),
            ('十分钟后', 'once', now + 600000),
            ('每隔两小时', 'interval', now + 7200000),
            ('每天 08:30', 'daily', ms(2026, 12, 15, 8, 30)),
            ('每周五下午 6 点', 'weekly', ms(2026, 12, 18, 18)),
            ('每周一10点', 'weekly', ms(2026, 12, 21, 10)),
            ('每月1号8点', 'monthly', ms(2027, 1, 1, 8)),
        ):
            with self.subTest(text=text):
                task = schedule.preview(text + ' 整理工作笔记', now)
                self.assertEqual((task['prompt'], task['enabled']), ('整理工作笔记', False))
                self.assertEqual(task['schedule']['kind'], kind)
                self.assertEqual(schedule.next_run(task['schedule'], now), expected)
        spec = {'kind': 'monthly', 'day': 31, 'time': '09:00'}
        self.assertEqual(schedule.next_run(spec, ms(2028, 1, 31, 9)), ms(2028, 2, 29, 9))
        self.assertEqual(schedule.next_run(spec, ms(2028, 2, 29, 9)), ms(2028, 3, 31, 9))

    def test_single_digit_dates_keep_clock_and_prompt_boundaries(self):
        now = ms(2026, 12, 14)
        prompt = '整理 A 组 2027-01-08 的笔记'
        for text, expected in (
            ('2027-01-1 08:30', ms(2027, 1, 1, 8, 30)),
            ('2027-1-2 10:30', ms(2027, 1, 2, 10, 30)),
            ('2027/1/3\t 9 ： 05', ms(2027, 1, 3, 9, 5)),
            ('2027 年 1 月 4 日下午 3 点半', ms(2027, 1, 4, 15, 30)),
        ):
            with self.subTest(text=text):
                task = schedule.preview(f'请在 {text}，{prompt}', now)
                self.assertEqual(task['prompt'], prompt)
                self.assertEqual(task['schedule'], {'kind': 'once', 'at': expected})
                self.assertEqual(schedule.next_run(task['schedule'], now), expected)
        for text in ('2027-02-29 08:30', '2027-1-2 24:30', '2027-1-210:30', '2027-1-1 08:300'):
            with self.assertRaises(ValueError, msg=text):
                schedule.preview(f'{text} 整理笔记', now)

    def test_material_bounds_use_original_due_and_last_cutoff(self):
        spec = {'kind': 'interval', 'minutes': 10}
        due = ms(2026, 12, 14, 9)
        self.assertEqual(runner._start(spec, due), due - 600000)
        self.assertEqual(runner._start(spec, due + 600000, due + 2000), due + 2001)
        monthly = {'kind': 'monthly', 'day': 31, 'time': '09:00'}
        self.assertEqual(runner._start(monthly, ms(2028, 2, 29, 9)), ms(2028, 1, 31, 9))

    def test_invalid_never_defaults_to_another_schedule(self):
        now = ms(2026, 12, 14, 10)
        for text in ('随便写点', '每天整理笔记', '每月32号8点整理', '今天8点整理', '每天25点整理', '每天8点'):
            with self.assertRaises(ValueError, msg=text):
                schedule.preview(text, now)
        for spec in ({'kind': 'interval', 'minutes': True}, {'kind': 'interval', 'minutes': 0},
                     {'kind': 'weekly', 'weekday': 7, 'time': '08:00'}, {'kind': 'daily', 'time': '8:90'},
                     {'kind': 'once', 'at': now + 1, 'unexpected': 0}, {'kind': []}):
            with self.assertRaises(ValueError, msg=str(spec)):
                schedule.next_run(spec, now)


class TestTaskApi(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='jianji-ai-task-')
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        env = dict(JIANJI_RUNTIME_DIR=tmp.name, JIANJI_DATA_DIR=str(base / 'data'),
                   JIANJI_CONFIG_PATH=str(base / 'config.yaml'), NOTES_APP_DB=str(base / 'tasks.db'),
                   JIANJI_IMPORT_TMP_DIR=str(base / 'import'))
        spec = importlib.util.spec_from_file_location('_isolated_task_host', BACKEND / 'main.py')
        host = self.host = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = host
        self.addCleanup(sys.modules.pop, spec.name)
        with patch.dict(os.environ, env), patch.object(threading.Thread, 'start'):
            spec.loader.exec_module(host)
        atexit.unregister(host._share_views_exit)
        self.assertEqual(host.DB_PATH, base / 'tasks.db')
        self.assertTrue(any(getattr(r, 'path', '') == ai_tasks.ROOT for r in host.app.routes))
        self.assertTrue(self.sql("SELECT name FROM sqlite_master WHERE type='table' AND name='ai_tasks'"))
        self.assertTrue(self.sql("SELECT name FROM sqlite_master WHERE type='table' AND name='ai_task_runs'"))
        with closing(host.get_db()) as conn, conn:
            ai_tasks.install_schema(conn)
            ai_tasks.install_schema(conn)
        self.now = host.now_ms()
        host.now_ms = lambda: self.now
        host._ai_stream_upstream = Mock(side_effect=self.fake)
        host.fire_webhooks_for_user = Mock()
        host._touch = Mock()
        self.uid = 'a'
        host.app.dependency_overrides[host.get_current_user] = lambda: {'id': self.uid}
        self.addCleanup(host.app.dependency_overrides.pop, host.get_current_user, None)
        self.client = AsgiClient(host.app)
        self.sql("INSERT INTO users(id,name,role) VALUES ('a','甲','user'),('b','乙','user')")
        self.sql('INSERT INTO ai_prefs(user_id,chat_mode,chat_base_url,chat_model,custom_instructions,daily_limit) '
                 "VALUES ('a','custom','https://test.invalid/v1','个人模型','按主题列举',1)")
        self.sql('INSERT INTO notes(id,user_id,title,content,updated_at,ai_excluded,deleted_at) VALUES '
                 "('n','a','工作','可用摘录',?,0,NULL),('x','a','排除','秘密一',?,1,NULL),"
                 "('y','a','回收站','秘密二',?,0,1),('z','b','他人','秘密三',?,0,NULL)", (self.now,) * 4)

    @staticmethod
    def fake(cfg, payload):
        content = '{"op":"trash","noteIds":["n"]}'
        return io.BytesIO(json.dumps({'choices': [{'message': {'content': content}}]}).encode())

    def sql(self, query, args=()):
        with closing(self.host.get_db()) as conn, conn:
            return [tuple(row) for row in conn.execute(query, args)]

    def api(self, method='GET', path='', body=None, code=200):
        res = self.client.request(method, ai_tasks.ROOT + path, json=body)
        self.assertEqual(res.status_code, code, res.text)
        data = res.json()
        if 200 <= code < 300:
            self.assertIs(data.get('ok'), True, f'{method} {path} 缺少成功标记：{res.text}')
        return data

    def create(self, text='每隔10分钟总结进度'):
        task = self.api('POST', '/preview', {'text': text})['task']
        result = self.api('POST', '', dict(task, confirmed=True, enabled=True))['task']
        return '/' + result['id']

    def test_preview_and_creation_agree_on_single_digit_dates(self):
        self.now = ms(2026, 12, 14)
        for text, expected in (('2027-01-1 08:30', ms(2027, 1, 1, 8, 30)),
                               ('2027-1-2 10:30', ms(2027, 1, 2, 10, 30))):
            with self.subTest(text=text):
                preview = self.api('POST', '/preview', {'text': text + ' 整理工作'})
                draft = preview['task']
                self.assertFalse(draft['enabled'])
                self.assertEqual(draft['schedule']['at'], expected)
                self.assertEqual(preview['summary'], datetime.fromtimestamp(expected / 1000).strftime('%Y-%m-%d %H:%M 执行一次'))
                created = self.api('POST', '', dict(draft, confirmed=True, enabled=True))['task']
                self.assertEqual(created['nextRunAt'], expected)
                self.assertEqual(created['schedule'], draft['schedule'])

    def test_confirmation_isolation_pause_cancel_and_account_cleanup(self):
        draft = self.api('POST', '/preview', {'text': '每天8点总结进度'})['task']
        self.api('POST', '', draft, 400)
        self.api('POST', '', dict(draft, confirmed=True, op='trash'), 422)
        self.assertEqual(self.api()['tasks'], [])
        created = self.api('POST', '', dict(draft, confirmed=True))['task']
        self.assertEqual((created['status'], created['nextRunAt']), ('paused', None))
        path = '/' + created['id']
        self.uid = 'b'
        self.assertEqual(self.api()['tasks'], [])
        self.api('PATCH', path, {'enabled': True}, 404)
        self.api('GET', path + '/runs', code=404)
        self.api('DELETE', path, code=404)
        self.uid = 'a'
        self.assertEqual(self.api('GET', path + '/runs')['runs'], [])
        for enabled in (True, False):
            result = self.api('PATCH', path, {'enabled': enabled})
            self.assertIs(result['task']['enabled'], enabled)
            self.assertEqual(self.api('PATCH', path, {'enabled': enabled}), result)
        cancelled = self.api('DELETE', path)
        self.assertEqual(self.api('DELETE', path), cancelled)
        self.api('PATCH', path, {'enabled': True}, 409)
        self.create('1分钟后整理工作')
        self.assertEqual(len(self.api()['tasks']), 2)
        self.now += 60000
        runner.tick(self.host)
        self.assertEqual(len(self.sql('SELECT * FROM ai_task_runs')), 1)
        self.sql("DELETE FROM users WHERE id='a'")
        self.assertFalse(self.sql('SELECT * FROM ai_tasks'))
        self.assertFalse(self.sql('SELECT * FROM ai_task_runs'))

    def test_delayed_concurrent_tick_only_creates_one_new_note(self):
        self.create()
        self.now += 1801000
        self.sql('UPDATE notes SET updated_at=?', (self.now,))
        with ThreadPoolExecutor(2) as pool:
            list(pool.map(lambda _: runner.tick(self.host), range(2)))
        self.host._ai_stream_upstream.assert_called_once()
        cfg, payload = self.host._ai_stream_upstream.call_args.args
        self.assertEqual((cfg['source'], payload['model']), ('personal', '个人模型'))
        messages = str(payload['messages'])
        self.assertIn('按主题列举', messages)
        self.assertIn('可用摘录', messages)
        self.assertNotIn('秘密', messages)
        self.assertEqual(self.sql("SELECT content,deleted_at FROM notes WHERE id='n'"), [('可用摘录', None)])
        self.assertEqual(self.sql("SELECT COUNT(*) FROM notes WHERE content_source='ai'"), [(1,)])
        self.host.fire_webhooks_for_user.assert_called_once()
        task = self.api()['tasks'][0]
        self.assertEqual(task['nextRunAt'], self.now + 599000)
        self.assertEqual(task['lastRun']['status'], 'success')
        self.assertTrue(task['lastRun']['noteId'])
        self.now += 600000
        self.sql("UPDATE notes SET updated_at=? WHERE id='n'", (self.now,))
        runner.tick(self.host)
        self.assertIn('上限', self.api()['tasks'][0]['lastRun']['message'])
        self.host._ai_stream_upstream.assert_called_once()

    def test_jitter_collects_notes_during_generation_without_repeating_cutoff(self):
        due = ms(2026, 12, 14, 9)
        self.now = due - 600000
        self.sql("UPDATE ai_prefs SET daily_limit=5 WHERE user_id='a'")
        self.create()
        self.now = due + 2000
        self.sql("UPDATE notes SET updated_at=? WHERE id='n'", (self.now,))

        def slow_reply(cfg, payload):
            self.now = due + 20000
            return self.fake(cfg, payload)

        upstream = self.host._ai_stream_upstream
        upstream.side_effect = slow_reply
        runner.tick(self.host)
        upstream.assert_called_once()
        self.assertIn('可用摘录', str(upstream.call_args.args[1]['messages']))
        upstream.side_effect = self.fake
        self.now = due + 624000
        self.sql('INSERT INTO notes(id,user_id,title,content,updated_at) VALUES '
                 "('p','a','紧邻','下一毫秒',?),('q','a','生成中','九点零分十秒',?),"
                 "('r','a','截止','当轮终点',?),('s','a','未来','下一轮资料',?)",
                 (due + 2001, due + 10000, self.now, self.now + 1))
        runner.tick(self.host)
        self.assertEqual(upstream.call_count, 2)
        messages = str(upstream.call_args.args[1]['messages'])
        for text in ('下一毫秒', '九点零分十秒', '当轮终点'):
            self.assertIn(text, messages)
        for text in ('可用摘录', '下一轮资料'):
            self.assertNotIn(text, messages)

    def test_downtime_catches_up_once_from_original_due_then_last_cutoff(self):
        base = self.now
        path = self.create()
        self.sql("UPDATE ai_prefs SET daily_limit=5 WHERE user_id='a'")
        for step, expected in ((3, '可用摘录'), (7, '停机初期')):
            with self.subTest(step=step):
                self.now = base + step * 600000 + 24000
                runner.tick(self.host)
                runner.tick(self.host)
                upstream = self.host._ai_stream_upstream
                self.assertEqual(upstream.call_count, 1)
                messages = str(upstream.call_args.args[1]['messages'])
                self.assertIn(expected, messages)
                if step == 7:
                    self.assertNotIn('可用摘录', messages)
                self.assertEqual(self.api()['tasks'][0]['nextRunAt'], base + (step + 1) * 600000)
                upstream.reset_mock()
                if step == 3:
                    self.sql('INSERT INTO notes(id,user_id,title,content,updated_at) '
                             "VALUES ('early','a','进度','停机初期',?)", (self.now + 10000,))
        runs = self.api('GET', path + '/runs')['runs']
        self.assertEqual([r['scheduledAt'] for r in runs], [base + 2400000, base + 600000])

    def test_interrupted_first_interval_keeps_unprocessed_window(self):
        base = self.now
        path = self.create()
        self.now += 600000
        self.assertIsNotNone(runner._claim(self.host, path[1:], self.now))
        self.now += runner.LEASE_MS
        runner.tick(self.host)
        self.assertEqual(self.api()['tasks'][0]['lastRun']['status'], 'failed')
        self.host._ai_stream_upstream.assert_not_called()
        self.now = base + 1800000
        runner.tick(self.host)
        self.host._ai_stream_upstream.assert_called_once()
        self.assertIn('可用摘录', str(self.host._ai_stream_upstream.call_args.args[1]['messages']))

    def test_no_material_and_runtime_permissions(self):
        self.create()
        for sql, reason in (("UPDATE notes SET ai_excluded=1 WHERE id='n'", '没有'),
                            ("UPDATE users SET status='disabled' WHERE id='a'", '停用'),
                            ("UPDATE users SET status='active',ai_enabled=0 WHERE id='a'", '开通'),
                            ("UPDATE ai_prefs SET chat_mode='global'", '配置')):
            self.now += 600000
            self.sql("UPDATE notes SET updated_at=?,ai_excluded=0 WHERE id='n'", (self.now,))
            self.sql("UPDATE users SET ai_enabled=1 WHERE id='a'")
            self.sql(sql)
            runner.tick(self.host)
            last = self.api()['tasks'][0]['lastRun']
            self.assertEqual(last['status'], 'skipped')
            self.assertIn(reason, last['message'])
        self.host._ai_stream_upstream.assert_not_called()
        self.assertFalse(self.sql('SELECT * FROM ai_usage'))

    def test_refund_on_failure_cancellation_and_revoked_permission(self):
        path = self.create()
        def revoke(cfg, payload):
            self.sql("UPDATE users SET ai_enabled=0 WHERE id='a'")
            return self.fake(cfg, payload)

        def cancel(cfg, payload):
            self.api('DELETE', path)
            return self.fake(cfg, payload)

        for side_effect, status in ((RuntimeError('上游私密信息'), 'failed'), (revoke, 'skipped'), (cancel, 'cancelled')):
            self.now += 600000
            self.sql("UPDATE users SET ai_enabled=1 WHERE id='a'")
            self.sql('UPDATE notes SET updated_at=?', (self.now,))
            self.host._ai_stream_upstream.side_effect = side_effect
            runner.tick(self.host)
            last = self.api()['tasks'][0]['lastRun']
            self.assertEqual(last['status'], status)
            self.assertNotIn('上游私密信息', last['message'])
            self.assertEqual(self.sql('SELECT count FROM ai_usage'), [(0,)])
            self.assertEqual(self.sql('SELECT COUNT(*) FROM notes'), [(4,)])

    def test_once_and_interrupted_run(self):
        path = self.create('1分钟后整理工作')
        self.create('2分钟后整理会议')
        self.now += 120000
        self.assertIsNotNone(runner._claim(self.host, path[1:], self.now))
        runner.tick(self.host)
        self.now += runner.LEASE_MS
        runner.tick(self.host)
        tasks = self.api()['tasks']
        self.assertEqual({t['status'] for t in tasks}, {'completed'})
        self.assertEqual({t['lastRun']['status'] for t in tasks}, {'success', 'failed'})
        self.host._ai_stream_upstream.assert_called_once()
