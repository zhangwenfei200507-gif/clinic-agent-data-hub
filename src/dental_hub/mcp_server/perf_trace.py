"""轻量可选的按 trace_id 请求分段耗时收集器（仅在显式开启时激活，零业务副作用）。"""

from __future__ import annotations

from contextlib import contextmanager
import threading
import time
from typing import Any, Iterator

_LOCAL = threading.local()


def begin_request_profile(trace_id: str) -> dict[str, Any]:
    prof = {
        "trace_id": trace_id,
        "db_wait_ms": 0.0,
        "db_exec_ms": 0.0,
        "audit_write_ms": 0.0,
        "tool_exec_ms": 0.0,
        "validate_ms": 0.0,
    }
    _LOCAL.profile = prof
    return prof


def current_profile() -> dict[str, Any] | None:
    return getattr(_LOCAL, "profile", None)


def clear_request_profile() -> None:
    if hasattr(_LOCAL, "profile"):
        delattr(_LOCAL, "profile")


def add_profile_ms(key: str, elapsed_ms: float) -> None:
    prof = current_profile()
    if prof is not None:
        prof[key] = round(float(prof.get(key, 0.0)) + elapsed_ms, 3)


@contextmanager
def bind_profile(prof: dict[str, Any] | None) -> Iterator[None]:
    prev = current_profile()
    if prof is not None:
        _LOCAL.profile = prof
    try:
        yield
    finally:
        if prev is not None:
            _LOCAL.profile = prev
        else:
            clear_request_profile()


def perf_ms(t0: float) -> float:
    return round((time.perf_counter() - t0) * 1000.0, 3)
