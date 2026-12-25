"""HTTP 价目请求合并。只共享读取前已到达的请求，不保留跨事务缓存。"""
from collections import defaultdict
from concurrent.futures import Future
from contextvars import ContextVar, copy_context
from threading import Condition
from time import perf_counter

from .perf_trace import bind_profile

from dental_hub.db import tenant_connection


class _PriceBatch:
    def __init__(self, conn, scope):
        self.conn = conn
        self.scope = scope
        self.rows = {}
        self.audits = defaultdict(list)

    def select(self, sql, params):
        key = (sql, params)
        if key not in self.rows:
            self.rows[key] = self.conn.execute(sql, params).fetchall()
        return self.rows[key]

    def audit(self, sql, params):
        self.audits[sql].append(params)

    def flush(self):
        for sql, records in self.audits.items():
            if len(records) == 1:
                self.conn.execute(sql, records[0])
            else:
                with self.conn.cursor() as cur:
                    cur.executemany(sql, records)


_active = ContextVar("mcp_price_batch", default=None)


def current_batch(tenant_id, branch_id):
    group = _active.get()
    if group is not None and group.scope == (tenant_id, branch_id):
        return group
    return None


def _invoke(group, call):
    token = _active.set(group)
    try:
        return call()
    finally:
        _active.reset(token)


class PriceGroups:
    """鉴权与配额逐条执行。利用获取 RLS 连接的时间合并排队请求，无额外等待窗口。"""

    def __init__(self):
        self.pending = {}
        self.changed = Condition()

    def run(self, key, call, profile=None):
        done = Future()
        with self.changed:
            jobs = self.pending.setdefault(key, [])
            jobs.append((copy_context(), call, done, profile))
            if len(jobs) >= 16:
                self.pending.pop(key)
            leader = len(jobs) == 1
            self.changed.notify_all()
        if leader:
            self._process(key, jobs)
        return done.result()

    def _seal(self, key, jobs):
        with self.changed:
            if self.pending.get(key) is jobs:
                del self.pending[key]

    def _process(self, key, jobs):
        try:
            shared = {} if jobs[0][3] is not None else None
            with bind_profile(shared), tenant_connection(key[0]) as conn:
                self._seal(key, jobs)
                group = _PriceBatch(conn, key[:2])
                results = [context.run(_invoke, group, call) for context, call, _, _ in jobs]
                start = perf_counter()
                group.flush()
                audit_ms = round((perf_counter() - start) * 1000, 3)
        except BaseException as exc:
            self._seal(key, jobs)
            for _, _, done, _ in jobs:
                done.set_exception(exc)
        else:
            # 事务提交失败时所有等待者一起失败，绝不提前回执。
            for (_, _, done, profile), result in zip(jobs, results):
                if profile is not None:
                    # 共享阶段记录整批墙钟耗时，不按条数摊薄。
                    profile.update(shared or {})
                    profile.update(audit_write_ms=audit_ms, price_batch_size=len(jobs))
                done.set_result(result)


http_price_groups = PriceGroups()
