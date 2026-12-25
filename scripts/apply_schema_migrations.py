"""部署与本地共用的不可变 SQL 迁移序列。"""
import hashlib
from pathlib import Path
import re
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))


def migrations(folder):
    files = {}
    for path in folder.glob("*.sql"):
        if not path.is_file() or path.name == "03_verify_security.sql":
            continue
        match = re.fullmatch(r"(\d+)_.+\.sql", path.name)
        if not match or int(match[1]) in files:
            raise ValueError(f"迁移编号无效或重复 {path.name}")
        files[int(match[1])] = path
    if not files:
        raise ValueError("未发现迁移脚本")
    return [files[k] for k in sorted(files)]


def migrate(conn, folder=PROJECT_ROOT / "sql"):
    paths = migrations(folder)
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('dental_schema_migrations'))")
        conn.execute("""CREATE TABLE IF NOT EXISTS schema_migrations(
            version integer PRIMARY KEY, filename text NOT NULL UNIQUE,
            sha256 text NOT NULL, applied_at timestamptz NOT NULL DEFAULT now())""")
        from psycopg.rows import tuple_row
        with conn.cursor(row_factory=tuple_row) as cur:
            done = {v:(n,h) for v,n,h in cur.execute("SELECT version,filename,sha256 FROM schema_migrations")}
        remaining = set(done)
        applied = []
        for path in paths:
            version = int(path.name.split("_")[0])
            source = path.read_text(encoding="utf-8-sig")
            digest = hashlib.sha256(source.encode()).hexdigest()
            if version in done:
                if done[version] != (path.name, digest):
                    raise RuntimeError(f"已执行的迁移发生变更 {path.name}")
                remaining.remove(version)
                continue
            if version < max(done, default=-1):
                raise RuntimeError(f"禁止插入历史迁移 {path.name}")
            if re.search(r"(?im)^\s*(BEGIN|COMMIT|ROLLBACK)\s*;",source):
                raise ValueError(f"禁止在迁移文件内控制事务 {path.name}")
            conn.execute(source)
            conn.execute("INSERT INTO schema_migrations(version,filename,sha256) VALUES (%s,%s,%s)",
                         (version,path.name,digest))
            applied.append(path.name)
        if remaining:
            raise RuntimeError(f"缺少已执行迁移 {sorted(remaining)}")
        return applied


def apply_all_schema_migrations():
    import psycopg
    from dental_hub.config import get_settings
    with psycopg.connect(get_settings().admin_dsn, autocommit=True) as conn:
        return migrate(conn)


if __name__ == "__main__":
    print("已应用迁移", apply_all_schema_migrations())
