"""HTTP 并发请求只能共享同批只读快照，每次调用必须独立审计。"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Event

import pytest

from dental_hub.mcp_server import price_dispatch as pd

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("abort", [False, True])
def test_group_seals_before_read_and_acknowledges_after_commit(monkeypatch, abort):
    entered, open_tx, writing, commit = (Event() for _ in range(4))
    caller = ContextVar("caller")
    reads, audits, scopes = [], [], []

    class Conn:
        def execute(self, sql, params):
            reads.append(params)
            return self

        def fetchall(self):
            return [len(reads)]

        def cursor(self):
            from contextlib import nullcontext
            return nullcontext(self)

        def executemany(self, sql, args):
            audits.extend(args)

    @contextmanager
    def tx(tenant):
        scopes.append(tenant)
        entered.set()
        assert open_tx.wait(5)
        yield Conn()
        writing.set()
        assert commit.wait(5)
        if abort:
            raise RuntimeError("回滚")

    monkeypatch.setattr(pd, "tenant_connection", tx)
    groups = pd.PriceGroups()
    key = ("tenant", "branch", "app", "FRONT_DESK")
    def request(i):
        caller.set(i)
        def read():
            batch = pd.current_batch("tenant", "branch")
            assert pd.current_batch("other", "branch") is None
            assert pd.current_batch("tenant", "other") is None
            batch.audit("INSERT", (caller.get(),))
            return batch.select("SELECT", (i % 2,))[0]
        return groups.run(key, read)

    with ThreadPoolExecutor(5) as pool:
        tasks = [pool.submit(request, 0)]
        assert entered.wait(5)
        tasks.extend(pool.submit(request, i) for i in range(1, 4))
        with groups.changed:
            assert groups.changed.wait_for(lambda: len(groups.pending.get(key, [])) == 4, 5)
        open_tx.set()
        assert writing.wait(5)
        assert not any(t.done() for t in tasks)
        assert len(reads) == 2 and sorted(audits) == [(0,), (1,), (2,), (3,)]
        commit.set()
        if abort:
            for t in tasks:
                with pytest.raises(RuntimeError, match="回滚"):
                    t.result(5)
        else:
            results = [t.result(5) for t in tasks]
            assert results[0] == results[2] != results[1] == results[3]
            assert request(4) == 3
    assert not groups.pending
    assert pd.current_batch("tenant", "branch") is None
