"""F08/F09/F13：原生 ZIP 跨实例往返、解压不覆盖、检索先筛选再限量。"""
import atexit
import importlib.util
import io
import json
import os
import re
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import importers
from tests.asgi_client import AsgiClient


def archive_bytes(entries):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return buf.getvalue()


class TestArchiveClassification(unittest.TestCase):
    def test_attachment_directory_is_specific_to_native_packages(self):
        for ext in ('.txt', '.md', '.pdf', '.docx', '.csv', '.enex'):
            name = '附件/202612/sample' + ext
            with self.subTest(ext=ext):
                self.assertFalse(importers._archive_is_note('jianji', name, ext))
                self.assertTrue(importers._archive_is_note('obsidian', name, ext))
                self.assertTrue(importers._archive_is_note('jianji', '笔记/' + name, ext))
        data = archive_bytes({'附件/笔记.md': '保留正文'})
        self.assertEqual(importers.parse_import(data, 'vault.zip')['notes'][0]['content'], '保留正文')

    def test_trash_only_auto_and_explicit_streaming(self):
        key = '附件/202612/abc.md'
        data = archive_bytes({'回收站/abc.md': '[文稿](/attachments/202612/abc.md)', key: b'asset'})
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'spool.upload'
            path.write_bytes(data)
            for source in ('auto', 'jianji'):
                memory = importers.parse_import(data, 'a.zip', source)
                disk = importers.parse_import_path(path, 'a.zip', source)
                self.assertEqual(memory['source'], 'jianji')
                self.assertEqual(memory['notes'], disk['notes'])
                self.assertEqual(len(disk['notes']), 1)
                self.assertTrue(disk['notes'][0]['deleted'])
                self.assertEqual(disk['notes'][0]['content'], f'[文稿](jianji-asset://{key})')
                self.assertEqual(memory['attachments'][0]['data'], b'asset')
                self.assertEqual(disk['attachments'][0]['archive_member'], key)
                self.assertNotIn('data', disk['attachments'][0])


class TestExportAndSearch(unittest.TestCase):
    def instance(self, name):
        # 每个实例有自己的库、附件、临时文件和配置。只禁用无关的后台任务和外部请求。
        tmp = tempfile.TemporaryDirectory(prefix='jianji-archive-')
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        env = dict(JIANJI_RUNTIME_DIR=tmp.name, JIANJI_DATA_DIR=str(base / 'data'),
                   JIANJI_CONFIG_PATH=str(base / 'config.yaml'), NOTES_APP_DB=str(base / 'notes.db'),
                   JIANJI_IMPORT_TMP_DIR=str(base / 'import'))
        spec = importlib.util.spec_from_file_location('_archive_host_' + name, BACKEND / 'main.py')
        host = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = host
        self.addCleanup(sys.modules.pop, spec.name)
        with patch.dict(os.environ, env), patch.object(threading.Thread, 'start'):
            spec.loader.exec_module(host)
        atexit.unregister(host._share_views_exit)
        self.addCleanup(host.IMPORT_EXECUTOR.shutdown)
        host._OCR_EXECUTOR.submit = Mock()
        host._embed_configured = Mock(return_value=False)
        self.assertEqual(host.DB_PATH, base / 'notes.db')
        self.assertEqual(host.ATTACH_DIR, base / 'data' / 'attachments')
        client = AsgiClient(host.app)
        account = {'name': name, 'pass': 'temporary-password'}
        registered = client.post('/api/auth/register', json=account)
        self.assertEqual(registered.status_code, 200, registered.text)
        logged = client.post('/api/auth/login', json=account).json()
        return host, client, {'X-Auth-Token': logged['token']}, logged['user']['id']

    def setUp(self):
        self.host, self.client, self.headers, self.uid = self.instance('origin')
        self.conn = self.host.get_db()
        self.addCleanup(self.conn.close)
        self.conn.execute("INSERT INTO notebooks(id,user_id,name,created_at) VALUES ('nb',?,'工作',1)", (self.uid,))
        self.conn.commit()

    def note(self, nid, title, body, tags=(), *, order=0, deleted=False, book='nb'):
        stamp = 1_750_000_000_000
        self.conn.execute('INSERT INTO notes(id,user_id,notebook_id,title,content,tags,created_at,updated_at,deleted_at)'
                          ' VALUES (?,?,?,?,?,?,?,?,?)', (nid, self.uid, book, title, body,
                          json.dumps(tags, ensure_ascii=False), stamp, stamp + order, stamp + 100 - order if deleted else None))

    def export(self, **params):
        response = self.client.get('/api/export/all', headers=self.headers, params=params)
        self.assertEqual(response.status_code, 200, response.text[:200])
        return response.content

    def test_upload_export_import_and_read_from_empty_instance(self):
        files = {'one.txt': '附件正文'.encode(), 'two.md': b'# embedded\n', 'three.pdf': b'%PDF-1.7\n%%EOF',
                 'four.docx': archive_bytes({'word/document.xml': '<document/>'}),
                 'five.png': b'\x89PNG\r\n\x1a\n' + bytes(range(24)), 'six.csv': b'k,v\na,1'}
        old = []
        for name, data in files.items():
            response = self.client.post('/api/attachments/' + name, data=data, headers=self.headers)
            self.assertEqual(response.status_code, 200, response.text)
            old.append(response.json()['url'])
        body = '    原文\n' + '\n'.join(('!' if name.endswith('.png') else '') + f'[{name}]({url})'
                                       for name, url in zip(files, old)) + f'\n[再次引用]({old[0]})\n'
        self.note('source', '迁移', body, ['工作/资料'])
        self.conn.commit()
        data = self.export()
        bundle = importers.parse_import(data, 'backup.zip')
        self.assertEqual(len(bundle['notes']), 1)
        self.assertCountEqual([a['data'] for a in bundle['attachments']], files.values())
        target, client, headers, _ = self.instance('destination')
        self.assertNotEqual(self.host.ATTACH_DIR, target.ATTACH_DIR)
        for action in ('preview', 'apply'):
            self.assertEqual(client.get('/api/notes', headers=headers).json()['notes'], [])
            response = client.post('/api/import/' + action + '?filename=backup.zip', data=data, headers=headers)
            self.assertEqual(response.status_code, 200, response.text)
            report = response.json()
            self.assertEqual((report['notes'], report['attachments'], report['warnings']), (1, len(files), []))
            if action == 'preview':
                self.assertEqual(report['attachmentBytes'], sum(map(len, files.values())))
        [note] = client.get('/api/notes', headers=headers).json()['notes']
        self.assertEqual((note['title'], note['tags']), ('迁移', ['工作/资料']))
        urls = re.findall(r'\]\((/attachments/[^)]+)\)', note['content'])
        self.assertEqual(len(urls), len(files) + 1)
        self.assertEqual(urls[-1], urls[0])
        expected = body
        for original, url, payload in zip(old, urls, files.values()):
            self.assertNotIn(url, old)
            expected = expected.replace(original, url)
            # 附件下载要登录且归本人（2026-12-22 审核）：导入后的附件由导入者本人下载
            download = client.get(url, headers=headers)
            self.assertEqual(download.status_code, 200)
            self.assertEqual(download.content, payload)
        self.assertEqual(note['content'], expected)
        retry = client.post('/api/import/apply?filename=backup.zip', data=data, headers=headers).json()
        self.assertEqual((retry['duplicatesSkipped'], retry['attachments']), (1, 0))

    def test_unique_final_paths_survive_extraction(self):
        titles = ['纪要', '纪要', '纪要-2', '纪要', 'A', 'a', 'A-2', '一/二', '一:二', '一_二-2',
                  'x' * 61, 'x' * 62, '先占-2', '先占', '先占']
        expected = []
        for folder in ('笔记', '回收站'):
            for order, title in enumerate(titles):
                marker = folder + str(order)
                expected.append(marker)
                self.note(marker, title, marker, order=order, deleted=folder == '回收站')
        self.conn.commit()
        with zipfile.ZipFile(io.BytesIO(self.export(trash=1))) as archive, tempfile.TemporaryDirectory() as tmp:
            paths = archive.namelist()
            self.assertEqual(len(paths), len(expected))
            self.assertEqual(len({name.casefold() for name in paths}), len(expected))
            archive.extractall(tmp)
            self.assertCountEqual([p.read_text(encoding='utf-8').split('\n\n', 1)[1]
                                   for p in Path(tmp).rglob('*.md')], expected)

    def search(self, q='计划', **kwargs):
        return [h['id'] for h in self.host._search_notes_db(self.conn, self.uid, q, **kwargs)]

    def test_tag_search_with_unfinished_cursor(self):
        # 同一连接还有未读完的结果时，SQLite 不允许替换已注册的函数。
        self.note('a', '计划', '', ['工作/会议'])
        self.note('b', '计划', '', ['生活'])
        cursor = self.conn.execute('SELECT id FROM notes ORDER BY id')
        self.addCleanup(cursor.close)
        self.assertEqual(cursor.fetchone()[0], 'a')
        self.assertEqual(self.search(tag='工作'), ['a'])
        self.assertEqual(self.search(tag='生活'), ['b'])
        self.assertEqual(cursor.fetchone()[0], 'b')

    def test_tag_before_limit_all_scopes_and_literal_boundaries(self):
        parent = '项目%_A'
        for i, tag in enumerate([parent, parent + '/子/孙', parent + '组', '项目00A', '项目%_a',
                                 '其他/' + parent, '项目', '无关', '其他', '项目%_AB']):
            self.note(str(i), '计划 日程', '计划 日程', [tag, '计划 日程'], order=i)
        for scope in ('title', 'body', 'tag', 'all'):
            for q in ('计划', '计划 日程'):
                with self.subTest(scope=scope, q=q):
                    self.assertEqual(self.search(q, scope=scope, tag=parent, limit=2), ['1', '0'])
                    self.assertEqual(self.search(q, scope=scope, tag=parent + '/子', limit=1), ['1'])
        self.assertEqual(self.search(tag=parent, limit=1), ['1'])
        self.assertEqual(self.search(tag=parent + '/没有', limit=2), [])

    def test_rank_after_filter_including_tag_only_supplement(self):
        self.note('title', '计划', '', ['工作'], order=1)
        self.note('tag', '日志', '', ['工作/子', '计划'], order=2)
        self.note('body', '新日志', '计划', ['工作'], order=3)
        for i in range(10):
            self.note(str(i), '计划', '计划', ['工作组', '计划'], order=10 + i)
        self.assertEqual(self.search(tag='工作', limit=2), ['title', 'tag'])
        self.assertEqual(self.search(tag='工作', limit=3), ['title', 'tag', 'body'])

    def test_ocr_and_semantic_supplements_respect_filters_before_limit(self):
        for i, (nid, book, tag) in enumerate([('ok', 'nb', '工作/子'), ('wrong-tag', 'nb', '工作组'),
                                              ('wrong-book', 'other', '工作')]):
            self.note(nid, '扫描件', '[图](/attachments/img.png)', [tag], order=i, book=book)
            self.host._embed_store(self.conn, self.uid, nid, [1, 0.2 if nid == 'ok' else 0], 'local')
        self.conn.execute("INSERT INTO attachments(id,user_id,filename,path,size,mime,created_at,ocr_text)"
                          " VALUES ('pic',?,'img.png','img.png',1,'image/png',1,'计划')", (self.uid,))
        filters = dict(tag='工作', notebook_id='nb', limit=1)
        self.assertEqual(self.search(scope='body', **filters), ['ok'])
        self.host._embed_configured.return_value = True
        self.host._embed_upstream = Mock(return_value=[[1, 0]])
        self.assertEqual(self.search('向量补充', **filters), ['ok'])
