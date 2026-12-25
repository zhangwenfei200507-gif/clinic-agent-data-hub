"""口腔医疗 Agent 数据中台 —— 本地基础设施与数据库安全基线自检脚本。"""

from __future__ import annotations

from pathlib import Path
import sys

# 确保从仓库根目录直接执行脚本时可导入 src/dental_hub
PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import psycopg
import redis

from dental_hub.config import get_settings


def check_postgres_and_security() -> tuple[bool, str]:
    """检查 PostgreSQL 连通性并执行 sql/checks/verify_security.sql 安全断言。"""
    settings = get_settings()
    verify_sql_path = PROJECT_ROOT / "sql" / "checks" / "verify_security.sql"
    verify_sql = verify_sql_path.read_text(encoding="utf-8")

    try:
        with psycopg.connect(settings.admin_dsn, autocommit=True) as conn:
            notices: list[str] = []
            conn.add_notice_handler(lambda diag: notices.append(diag.message_primary or ""))
            conn.execute(verify_sql)
            msg = " | ".join(n for n in notices if n) or "SQL 安全断言全部通过"
            return True, msg
    except Exception as exc:
        return False, f"PostgreSQL 连接或安全断言失败: {exc}"


def check_redis() -> tuple[bool, str]:
    """检查 Redis 7 连通性与读写。"""
    settings = get_settings()
    try:
        client = redis.from_url(settings.redis_url, socket_connect_timeout=3)
        pong = client.ping()
        client.set("dental_hub:healthcheck", "ok", ex=30)
        val = client.get("dental_hub:healthcheck")
        if pong and val == b"ok":
            return True, "Redis 7 连通性及读写正常"
        return False, f"Redis 响应异常: pong={pong}, val={val}"
    except Exception as exc:
        return False, f"Redis 连接失败: {exc}"


def main() -> int:
    print("============================================================")
    print("口腔医疗 Agent 数据中台 —— 本地工作框架健康与安全基线自检")
    print("============================================================")
    settings = get_settings()
    print(f"运行环境: {settings.app_env} | 虚拟测试模式: {settings.is_synthetic_mode}")
    print(f"本地默认抽取模型: {settings.llm_extract_model}")

    pg_ok, pg_msg = check_postgres_and_security()
    print(f"[{'PASS' if pg_ok else 'FAIL'}] PostgreSQL & 安全基线: {pg_msg}")

    rd_ok, rd_msg = check_redis()
    print(f"[{'PASS' if rd_ok else 'FAIL'}] Redis 7 缓存底座: {rd_msg}")

    if pg_ok and rd_ok:
        print("------------------------------------------------------------")
        print("结论: 本地工作框架全部服务与数据库安全防线验证通过！")
        return 0

    print("------------------------------------------------------------")
    print("结论: 部分本地服务未就绪，请先确认 Docker Desktop 已启动并执行 scripts/bootstrap_local.ps1")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
