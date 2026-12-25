"""PostgreSQL 连接管理（含受限角色连接池）、多租户 RLS 事务上下文、Redis 连接池与不可变存证哈希工具。"""

from __future__ import annotations

import atexit
from contextlib import contextmanager
import hashlib
import json
import os
import threading
from typing import Any, Iterator

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
import redis

from dental_hub.config import get_settings

_pool_lock = threading.Lock()
_app_pool: ConnectionPool | None = None
_redis_client: redis.Redis | None = None


def canonical_sha256(payload: Any) -> str:
    """对任意 JSON 可序列化负载计算规范化 SHA-256 指纹（键排序、去多余空格）。"""
    normalized = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def merge_monotonic_json_list(
    existing: list[dict[str, Any]] | None,
    incoming: list[dict[str, Any]] | None,
    key_field: str,
) -> list[dict[str, Any]]:
    """统一单调并集合并器：保留既有过敏史/基础病/高危警示，按 key_field 去重追加新项（消除多处重复实现）。"""
    merged = list(existing or [])
    seen = {item.get(key_field) for item in merged if isinstance(item, dict) and item.get(key_field)}
    for item in incoming or []:
        if not isinstance(item, dict):
            continue
        k = item.get(key_field)
        if k and k not in seen:
            merged.append(item)
            seen.add(k)
    return merged


def get_app_pool() -> ConnectionPool:
    """获取受限应用角色（agent_app_role, NOBYPASSRLS）的全局线程安全连接池，将单次查询延迟压至毫秒级。"""
    global _app_pool
    if _app_pool is None:
        with _pool_lock:
            if _app_pool is None:
                settings = get_settings()
                pg_max = max(8, int(os.environ.get("DENTAL_PG_POOL_MAX_SIZE", "24")))
                pool = ConnectionPool(
                    conninfo=settings.app_dsn,
                    min_size=min(2, pg_max),
                    max_size=pg_max,
                    max_idle=60.0,
                    kwargs={"row_factory": dict_row},
                    open=True,
                )
                atexit.register(pool.close)
                _app_pool = pool
    return _app_pool


def get_redis_client() -> redis.Redis:
    """获取复用底层连接池的全局 Redis 7 客户端，加速 L1 热记忆读取与防撞单分布式锁。"""
    global _redis_client
    if _redis_client is None:
        with _pool_lock:
            if _redis_client is None:
                settings = get_settings()
                _redis_client = redis.from_url(
                    settings.redis_url,
                    decode_responses=True,
                    socket_connect_timeout=2,
                    socket_timeout=2,
                    max_connections=64,
                )
    return _redis_client


@contextmanager
def admin_connection() -> Iterator[psycopg.Connection]:
    """管理员连接（仅限初始化、迁移与运维自检，禁止在 MCP 网关中调用）。"""
    settings = get_settings()
    with psycopg.connect(settings.admin_dsn, row_factory=dict_row) as conn:
        yield conn


@contextmanager
def tenant_connection(tenant_id: str) -> Iterator[psycopg.Connection]:
    """
    受限应用角色连接（复用连接池 + 事务级强制注入多租户 RLS 会话变量）。
    所有 MCP 查询、记忆组装与业务读写必须走此入口；事务结束时 SET LOCAL 自动复位，杜绝跨租户串号。
    """
    if not tenant_id or not tenant_id.strip():
        raise ValueError("tenant_id 不能为空，禁止在无租户上下文下访问数据库")

    pool = get_app_pool()
    from dental_hub.mcp_server.perf_trace import add_profile_ms, current_profile
    import time as _time

    prof = current_profile()
    t_wait0 = _time.perf_counter() if prof is not None else 0.0
    with pool.connection() as conn:
        if prof is not None:
            add_profile_ms("db_wait_ms", (_time.perf_counter() - t_wait0) * 1000.0)
        t_exec0 = _time.perf_counter() if prof is not None else 0.0
        with conn.transaction():
            conn.execute("SELECT set_config('app.current_tenant_id', %s, true)", (tenant_id.strip(),))
            yield conn
        if prof is not None:
            add_profile_ms("db_exec_ms", (_time.perf_counter() - t_exec0) * 1000.0)
