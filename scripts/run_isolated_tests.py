"""本机专用。每次运行使用独立 PostgreSQL 库、Redis、身份库与对象目录（按 Compose 服务名发现目标，无容器名硬编码），并按次归档元数据。"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import importlib.metadata as importlib_metadata
import json
import os
from pathlib import Path
import socket
import subprocess as sp
import sys
import tempfile
import time
import urllib.request
import uuid
import xml.etree.ElementTree as ET

from dotenv import dotenv_values
from psycopg.conninfo import conninfo_to_dict, make_conninfo


def _discover_pg_container() -> str:
    override = os.environ.get("ISOLATED_PG_CONTAINER", "").strip()
    if override:
        return override
    project = os.environ.get("COMPOSE_PROJECT_NAME", "dental-agent-data-hub").strip()
    out = sp.check_output(
        [
            "docker",
            "ps",
            "--filter",
            f"label=com.docker.compose.project={project}",
            "--filter",
            "label=com.docker.compose.service=postgres",
            "--format",
            "{{.Names}}",
        ],
        text=True,
    ).strip()
    if out:
        return out.splitlines()[0].strip()
    for ancestor in ("pgvector/pgvector:0.8.7-pg19", "pgvector/pgvector:pg16"):
        fallback = sp.check_output(
            ["docker", "ps", "--filter", f"ancestor={ancestor}", "--format", "{{.Names}}"],
            text=True,
        ).strip()
        if fallback:
            return fallback.splitlines()[0].strip()
    raise RuntimeError("未发现运行中的本地 PostgreSQL 容器，请先启动 docker compose 或设置 ISOLATED_PG_CONTAINER")


def _discover_redis_image() -> str:
    override = os.environ.get("ISOLATED_REDIS_IMAGE", "").strip()
    if override:
        return override
    project = os.environ.get("COMPOSE_PROJECT_NAME", "dental-agent-data-hub").strip()
    out = sp.check_output(
        [
            "docker",
            "ps",
            "--filter",
            f"label=com.docker.compose.project={project}",
            "--filter",
            "label=com.docker.compose.service=redis",
            "--format",
            "{{.Image}}",
        ],
        text=True,
    ).strip()
    if out:
        return out.splitlines()[0].strip()
    return "redis:8.12.2-alpine"


def _inspect_docker_image(target: str, *, is_container: bool) -> dict[str, str]:
    try:
        if is_container:
            raw = sp.check_output(
                ["docker", "inspect", "--format", "{{.Config.Image}}\t{{.Image}}", target],
                text=True,
            ).strip()
            parts = raw.split("\t")
            return {
                "container": target,
                "image": parts[0] if len(parts) > 0 else "",
                "image_id": parts[1] if len(parts) > 1 else "",
            }
        img_id = sp.check_output(
            ["docker", "image", "inspect", "--format", "{{.Id}}", target],
            text=True,
        ).strip()
        return {"image": target, "image_id": img_id}
    except Exception as exc:
        return {"target": target, "error": f"{type(exc).__name__}: {exc}"}


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _sha256_tree(root: Path, suffixes: tuple[str, ...]) -> dict[str, object]:
    h = hashlib.sha256()
    count = 0
    if root.exists():
        for p in sorted(root.rglob("*")):
            if not p.is_file():
                continue
            if any(part in ("__pycache__", "target", "node_modules", ".pytest_cache") for part in p.parts):
                continue
            if suffixes and p.suffix not in suffixes:
                continue
            rel = p.relative_to(root).as_posix()
            h.update(rel.encode("utf-8"))
            h.update(b"\0")
            h.update(p.read_bytes())
            count += 1
    return {"file_count": count, "sha256": h.hexdigest()}


def _collect_run_environment(root: Path, pg_container: str, redis_image: str, env: dict[str, str]) -> dict[str, object]:
    key_pkgs = [
        "fastapi",
        "pydantic",
        "psycopg",
        "redis",
        "httpx",
        "uvicorn",
        "pytest",
        "numpy",
        "cryptography",
        "dental-core",
    ]
    deps: dict[str, str | None] = {}
    for pkg in key_pkgs:
        try:
            deps[pkg] = importlib_metadata.version(pkg)
        except importlib_metadata.PackageNotFoundError:
            deps[pkg] = None

    key_files = [
        "shared/mcp-contract.json",
        "scripts/run_isolated_tests.py",
        "scripts/sync_mcp_contract.py",
        "scripts/verify_dental_rules.py",
        "native/dental_core/Cargo.lock",
        "native/dental_core/crates/dental-fdi/src/lib.rs",
        "src/dental_hub/mcp_server/mcp_protocol.py",
        "clinic_backend/src/clinic_bff/clinical_core.py",
        "clinic_backend/src/clinic_bff/encounters/imaging_agent.py",
    ]
    file_hashes = {rel: _sha256_file(root / rel) for rel in key_files if (root / rel).exists()}

    # 规则与词典摘要
    dicts_dir = root / "trusted_sources" / "dicts"
    rules_dir = root / "trusted_sources" / "rules"
    core_3 = [
        dicts_dir / "fdi_tooth_codes.json",
        dicts_dir / "tooth_surfaces_and_signs.json",
        rules_dir / "clinical_contraindications.json",
    ]
    h3 = hashlib.sha256()
    for p in core_3:
        if p.exists():
            h3.update(p.name.encode("utf-8"))
            h3.update(p.read_bytes())

    # 实际加载的原生扩展路径与清单
    probe_code = (
        "import json, pathlib, dental_core;"
        "eng = dental_core.DentalCoreEngine('trusted_sources/dicts', 'trusted_sources/rules/clinical_contraindications.json');"
        "print(json.dumps({'file': str(pathlib.Path(dental_core.__file__).resolve()), 'manifest': eng.engine_manifest()}, ensure_ascii=False))"
    )
    native_info: dict[str, object]
    try:
        out = sp.check_output([sys.executable, "-c", probe_code], env=env, text=True, encoding="utf-8")
        native_info = json.loads(out.strip().splitlines()[-1])
    except Exception as exc:
        native_info = {"error": f"{type(exc).__name__}: {exc}"}

    return {
        "python": {"executable": sys.executable, "version": sys.version.split()[0]},
        "dependencies": deps,
        "source_hashes": {
            "files": file_hashes,
            "trees": {
                "src": _sha256_tree(root / "src", (".py",)),
                "clinic_backend_src": _sha256_tree(root / "clinic_backend" / "src", (".py",)),
                "native_dental_core": _sha256_tree(root / "native" / "dental_core" / "crates", (".rs", ".toml")),
            },
        },
        "docker_images": {
            "postgres": _inspect_docker_image(pg_container, is_container=True),
            "redis": _inspect_docker_image(redis_image, is_container=False),
        },
        "native_extension": native_info,
        "dicts_and_rules_digest": {
            "core_3_sha256": h3.hexdigest(),
            "dicts_tree": _sha256_tree(dicts_dir, (".json",)),
            "rules_tree": _sha256_tree(rules_dir, (".json",)),
        },
    }


def _parse_junit_xml(junit_path: Path) -> dict[str, object]:
    if not junit_path.exists():
        return {"parsed": False}
    tree = ET.parse(junit_path)
    root = tree.getroot()
    suites = [root] if root.tag == "testsuite" else list(root.findall("testsuite"))
    total = failures = errors = skipped = 0
    total_time = 0.0
    all_cases: list[str] = []
    skipped_cases: list[dict[str, str]] = []
    failed_cases: list[dict[str, str]] = []

    for suite in suites:
        total += int(suite.attrib.get("tests", 0))
        failures += int(suite.attrib.get("failures", 0))
        errors += int(suite.attrib.get("errors", 0))
        skipped += int(suite.attrib.get("skipped", 0))
        total_time += float(suite.attrib.get("time", 0.0))
        for tc in suite.findall("testcase"):
            classname = tc.attrib.get("classname", "")
            name = tc.attrib.get("name", "")
            nodeid = f"{classname}::{name}" if classname else name
            all_cases.append(nodeid)
            sk = tc.find("skipped")
            if sk is not None:
                skipped_cases.append(
                    {
                        "nodeid": nodeid,
                        "type": sk.attrib.get("type", ""),
                        "reason": sk.attrib.get("message", "") or (sk.text or "").strip(),
                    }
                )
            for tag in ("failure", "error"):
                el = tc.find(tag)
                if el is not None:
                    failed_cases.append(
                        {
                            "nodeid": nodeid,
                            "kind": tag,
                            "message": el.attrib.get("message", "")[:300],
                        }
                    )

    passed = max(0, total - failures - errors - skipped)
    return {
        "parsed": True,
        "collected": total,
        "passed": passed,
        "failures": failures,
        "errors": errors,
        "skipped": skipped,
        "duration_s": round(total_time, 3),
        "all_cases": all_cases,
        "skipped_cases": skipped_cases,
        "failed_cases": failed_cases,
    }


def _write_run_archive(verify_dir: Path, run_id: str, utc_compact: str, payload: dict[str, object]) -> Path:
    if verify_dir.exists() and not verify_dir.is_dir():
        raise NotADirectoryError(f"归档目录无效（目标是文件）: {verify_dir}")
    runs_dir = verify_dir / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    out_file = runs_dir / f"run_{utc_compact}_{run_id}.json"
    if out_file.exists():
        raise FileExistsError(f"禁止覆盖已有运行归档: {out_file}")
    out_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return out_file


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    os.chdir(root)
    argv = list(sys.argv[1:])

    verify_dir_arg: str | None = None
    if "--verify-dir" in argv:
        idx = argv.index("--verify-dir")
        if idx + 1 >= len(argv):
            raise ValueError("--verify-dir 缺少目录参数")
        verify_dir_arg = argv[idx + 1]
        del argv[idx : idx + 2]

    is_fresh = "--fresh" in argv
    no_seed = "--no-seed" in argv
    if no_seed:
        argv.remove("--no-seed")
    if is_fresh:
        argv.remove("--fresh")

    explicit_verify_dir = verify_dir_arg or os.environ.get("DENTAL_VERIFY_DIR", "").strip() or None

    cfg = dotenv_values(".env")
    run_id = uuid.uuid4().hex[:12]
    utc_now = datetime.now(timezone.utc)
    utc_iso = utc_now.isoformat()
    utc_compact = utc_now.strftime("%Y%m%dT%H%M%SZ")

    db = "auditqa_" + uuid.uuid4().hex[:12]
    dsn = cfg["CLINIC_DB_DSN"]
    src = cfg["POSTGRES_DB"]
    is_syn = str(cfg.get("IS_SYNTHETIC_MODE", "")).strip().lower() in ("1", "true", "yes")
    if not is_syn or src != "dental_agent_hub" or conninfo_to_dict(dsn)["dbname"] != src:
        raise RuntimeError("安全拦截：只允许在 IS_SYNTHETIC_MODE=true 且目标为本机演示库时执行隔离测试，拒绝操作业务库")
    pg_container = _discover_pg_container()
    redis_image = _discover_redis_image()
    docker = ["docker", "exec", pg_container]

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)
        archive_root = Path(explicit_verify_dir) if explicit_verify_dir else None
        if archive_root is not None:
            if archive_root.exists() and not archive_root.is_dir():
                raise NotADirectoryError(f"DENTAL_VERIFY_DIR 不是目录: {archive_root}")
            (archive_root / "runs").mkdir(parents=True, exist_ok=True)
            junit_path = archive_root / "runs" / f"junit_{utc_compact}_{run_id}.xml"
        else:
            junit_path = path / f"junit_{run_id}.xml"

        env = dict(
            os.environ,
            POSTGRES_DB=db,
            CLINIC_DB_DSN=make_conninfo(dsn, dbname=db),
            PYTHONUTF8="1",
            PYTHONPATH=os.pathsep.join(["src", "clinic_backend/src", "."]),
            DENTAL_ISOLATED_DB=db,
            LOCAL_VAULT_DB_PATH=str(path / "vault.db"),
            LOCAL_OBJECT_STORE_DIR=str(path / "objects"),
            INCREMENTAL_SCHEDULER_ENABLED="false",
            CLINIC_IMAGE_VISION_API_KEY="",
        )
        if explicit_verify_dir:
            env["DENTAL_VERIFY_DIR"] = str(Path(explicit_verify_dir).resolve())
        if env.get("RUN_LIVE") != "1":
            env.update(SIM_LLM_API_KEY="", CLEANER_LLM_API_KEY="", EMBEDDING_API_KEY="")

        sp.run(docker + ["createdb", "-U", "postgres", db], check=True)
        process = None
        exit_code = 1
        migration_rounds: list[dict[str, object]] = []
        try:
            sp.check_output(
                [
                    "docker",
                    "run",
                    "--rm",
                    "-d",
                    "--name",
                    db,
                    "-p",
                    "127.0.0.1::6379",
                    redis_image,
                    "redis-server",
                    "--requirepass",
                    db,
                ]
            )
            redis_port = sp.check_output(["docker", "port", db, "6379/tcp"], text=True).strip().split(":")[-1]
            env.update(
                REDIS_PORT=redis_port,
                REDIS_PASSWORD=db,
                CLINIC_REDIS_URL="redis://:" + db + "@127.0.0.1:" + redis_port + "/4",
            )
            if not is_fresh:
                raw = sp.check_output(docker + ["pg_dump", "-U", "postgres", "-Fc", src])
                sp.run(["docker", "exec", "-i", pg_container, "pg_restore", "-U", "postgres", "-e", "-d", db], input=raw, check=True)
            for rnd in range(1, 3):
                mig_proc = sp.run([sys.executable, "scripts/apply_schema_migrations.py"], env=env, capture_output=True, text=True, encoding="utf-8", check=True)
                sys.stdout.write(mig_proc.stdout)
                if mig_proc.stderr:
                    sys.stderr.write(mig_proc.stderr)
                migration_rounds.append({"round": rnd, "stdout": mig_proc.stdout.strip()})
            if is_fresh:
                exit_code = 0
                if archive_root is not None:
                    meta = _collect_run_environment(root, pg_container, redis_image, env)
                    _write_run_archive(
                        archive_root,
                        run_id,
                        utc_compact,
                        {
                            "run_id": run_id,
                            "utc_time": utc_iso,
                            "mode": "fresh_migration",
                            "isolated_db": db,
                            "exit_code": exit_code,
                            "migration_rounds": migration_rounds,
                            **meta,
                        },
                    )
                return 0

            for _ in range(2):
                sp.run([sys.executable, "scripts/repair_demo_history.py"], env=env, check=True)

            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                hub_port = sock.getsockname()[1]
            env.update(CLINIC_HUB_URL=f"http://127.0.0.1:{hub_port}")
            if not no_seed:
                sp.run(
                    [
                        sys.executable,
                        "-c",
                        "from dental_hub.pipelines.ingest_sandbox_emr import ingest_virtual_sandbox_all; ingest_virtual_sandbox_all()",
                    ],
                    env=env,
                    check=True,
                )
            process = sp.Popen(
                [sys.executable, "-m", "uvicorn", "dental_hub.mcp_server.app:app", "--port", str(hub_port), "--no-access-log"],
                env=env,
            )
            for _ in range(100):
                if process.poll() is not None:
                    raise RuntimeError("临时网关启动失败")
                try:
                    with urllib.request.urlopen(env["CLINIC_HUB_URL"] + "/health", timeout=1) as response:
                        if response.status == 200:
                            break
                except OSError:
                    time.sleep(0.15)
            else:
                raise RuntimeError("临时网关未就绪")

            pytest_cmd = [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "--tb=short",
                f"--junitxml={junit_path}",
                *argv,
            ]
            exit_code = sp.run(pytest_cmd, env=env).returncode

            if archive_root is not None:
                meta = _collect_run_environment(root, pg_container, redis_image, env)
                test_summary = _parse_junit_xml(junit_path)
                _write_run_archive(
                    archive_root,
                    run_id,
                    utc_compact,
                    {
                        "run_id": run_id,
                        "utc_time": utc_iso,
                        "mode": "pytest",
                        "args": argv,
                        "no_seed": no_seed,
                        "isolated_db": db,
                        "exit_code": exit_code,
                        "junit_xml": str(junit_path),
                        "test_summary": test_summary,
                        **meta,
                    },
                )
            return exit_code
        finally:
            if process is not None:
                process.terminate()
                process.wait(timeout=15)
            sp.run(["docker", "stop", db], stdout=sp.DEVNULL)
            sp.run(docker + ["dropdb", "-U", "postgres", db], check=True)


if __name__ == "__main__":
    sys.exit(main())
