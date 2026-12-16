"""Round62 定时动手：静态导入无副作用。迁移时显式 install_schema，静态挂载前 attach。"""
import json
import threading
import uuid
from contextlib import asynccontextmanager, closing

from fastapi import Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StrictBool

import ai_task_schedule as calendar
import ai_task_runner as runner


ROOT = '/api/ai/tasks'


def install_schema(conn):
    """由 init_db 的迁移事务或独立测试库调用。不提交调用方的事务。"""
    if not conn.execute('PRAGMA foreign_keys').fetchone()[0]:
        raise RuntimeError('任务表需要开启外键级联')
    conn.execute('''CREATE TABLE IF NOT EXISTS ai_tasks (
        id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        title TEXT NOT NULL, prompt TEXT NOT NULL, schedule TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('paused','active','cancelled','completed')),
        next_at INTEGER, created_at INTEGER NOT NULL)''')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_ai_tasks_user ON ai_tasks(user_id, created_at)')
    conn.execute("CREATE INDEX IF NOT EXISTS idx_ai_tasks_due ON ai_tasks(next_at) WHERE status='active'")
    conn.execute('''CREATE TABLE IF NOT EXISTS ai_task_runs (
        id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES ai_tasks(id) ON DELETE CASCADE,
        scheduled_at INTEGER NOT NULL, started_at INTEGER NOT NULL, finished_at INTEGER,
        status TEXT NOT NULL CHECK (status IN ('running','success','failed','skipped','cancelled')),
        note_id TEXT, message TEXT NOT NULL DEFAULT '', UNIQUE(task_id, scheduled_at))''')
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_ai_task_running ON ai_task_runs(task_id) WHERE status='running'")
    conn.execute('CREATE INDEX IF NOT EXISTS idx_ai_task_notes ON ai_task_runs(note_id) WHERE note_id IS NOT NULL')


class _Request(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)


class Preview(_Request):
    text: str = Field(min_length=1, max_length=2200)


class Create(_Request):
    title: str = Field(min_length=1, max_length=100)
    prompt: str = Field(min_length=1, max_length=2000)
    schedule: dict
    confirmed: StrictBool = False
    enabled: StrictBool = False


class Toggle(_Request):
    enabled: StrictBool


def _run(row):
    return {'id': row['id'], 'taskId': row['task_id'], 'scheduledAt': row['scheduled_at'],
            'startedAt': row['started_at'], 'finishedAt': row['finished_at'],
            'status': row['status'], 'message': row['message'], 'noteId': row['note_id']}


def _owned(conn, uid, tid):
    row = conn.execute('SELECT * FROM ai_tasks WHERE user_id=? AND id=?', (uid, tid)).fetchone()
    if not row:
        raise HTTPException(404, '任务不存在')
    return row


def _task(conn, row):
    last = conn.execute('SELECT * FROM ai_task_runs WHERE task_id=? ORDER BY scheduled_at DESC LIMIT 1',
                        (row['id'],)).fetchone()
    spec = json.loads(row['schedule'])
    return {'id': row['id'], 'title': row['title'], 'prompt': row['prompt'], 'schedule': spec,
            'summary': calendar.describe(spec), 'enabled': row['status'] == 'active', 'status': row['status'],
            'nextRunAt': row['next_at'], 'createdAt': row['created_at'], 'lastRun': _run(last) if last else None}


def _first(spec, now):
    try:
        due = calendar.next_run(spec, now)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    if due is None:
        raise HTTPException(400, '单次任务的执行时间必须晚于现在')
    return due


def _success(**fields):
    """生产 apiFetch 同时检查 HTTP 状态和 JSON 顶层的 ok。"""
    return {'ok': True, **fields}


def _change(host, uid, tid, status):
    with closing(host.get_db()) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        row = _owned(conn, uid, tid)
        if row['status'] == status:
            return _success(task=_task(conn, row))
        if row['status'] in ('completed', 'cancelled'):
            raise HTTPException(409, '任务已结束，不能再切换状态')
        now, due = host.now_ms(), None
        if status == 'active':
            runner.require_ai(host, conn, uid)
            due = _first(json.loads(row['schedule']), now)
        else:
            # 停用即作废执行凭据。即使很快重新启用，旧请求返回也不能再写笔记。
            conn.execute("UPDATE ai_task_runs SET status='cancelled',finished_at=?,message=? "
                         "WHERE task_id=? AND status='running'", (now, '任务已暂停或取消', tid))
        conn.execute('UPDATE ai_tasks SET status=?,next_at=? WHERE id=? AND user_id=?', (status, due, tid, uid))
        return _success(task=_task(conn, _owned(conn, uid, tid)))


def attach(app, host, *, start_scheduler=False):
    """host 是 main 模块（包括冻结态的 __main__）。沿用主应用的会话鉴权和预鉴权路由类。"""
    auth = Depends(host.get_current_user)

    @app.get(ROOT)
    def list_tasks(user: dict = auth):
        with closing(host.get_db()) as conn:
            rows = conn.execute('SELECT * FROM ai_tasks WHERE user_id=? ORDER BY created_at DESC, rowid DESC',
                                (user['id'],))
            return _success(tasks=[_task(conn, row) for row in rows], serverTime=host.now_ms())

    @app.post(ROOT + '/preview')
    def preview_task(req: Preview, user: dict = auth):
        try:
            task = calendar.preview(req.text, host.now_ms())
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        return _success(task=task, summary=calendar.describe(task['schedule']))

    @app.post(ROOT)
    def create_task(req: Create, user: dict = auth):
        if not req.confirmed:
            raise HTTPException(400, '请先确认任务内容和执行时间')
        uid, tid, now = user['id'], uuid.uuid4().hex, host.now_ms()
        due = _first(req.schedule, now)
        with closing(host.get_db()) as conn, conn:
            conn.execute('BEGIN IMMEDIATE')
            runner.require_ai(host, conn, uid, configured=req.enabled)
            conn.execute('INSERT INTO ai_tasks(id,user_id,title,prompt,schedule,status,next_at,created_at) '
                         'VALUES (?,?,?,?,?,?,?,?)', (tid, uid, req.title, req.prompt, json.dumps(req.schedule),
                          'active' if req.enabled else 'paused', due if req.enabled else None, now))
            return _success(task=_task(conn, _owned(conn, uid, tid)))

    @app.patch(ROOT + '/{task_id}')
    def toggle_task(task_id: str, req: Toggle, user: dict = auth):
        return _change(host, user['id'], task_id, 'active' if req.enabled else 'paused')

    @app.delete(ROOT + '/{task_id}')
    def cancel_task(task_id: str, user: dict = auth):
        return _change(host, user['id'], task_id, 'cancelled')

    @app.get(ROOT + '/{task_id}/runs')
    def task_runs(task_id: str, limit: int = Query(50, ge=1, le=200), user: dict = auth):
        with closing(host.get_db()) as conn:
            _owned(conn, user['id'], task_id)
            rows = conn.execute('SELECT * FROM ai_task_runs WHERE task_id=? ORDER BY scheduled_at DESC LIMIT ?',
                                (task_id, limit))
            return _success(runs=[_run(row) for row in rows])

    if start_scheduler:
        _attach_scheduler(app, host)


def _attach_scheduler(app, host):
    previous = app.router.lifespan_context

    def loop(stop):
        while not stop.is_set():
            try:
                runner.tick(host, stop=stop)
            except Exception as exc:
                host._quiet_log(f'定时任务轮询失败：{type(exc).__name__}')
            stop.wait(30)

    @asynccontextmanager
    async def lifespan(application):
        async with previous(application) as state:
            stop = threading.Event()
            thread = threading.Thread(target=loop, args=(stop,), daemon=True, name='ai-tasks')
            thread.start()
            try:
                yield state
            finally:
                stop.set()

    app.router.lifespan_context = lifespan
