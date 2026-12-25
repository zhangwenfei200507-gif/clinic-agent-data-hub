"""原版 @modelcontextprotocol/client@2.6.0 独立互通测试（HTTP Streamable + stdio，共 18 项动作 + 损坏响应解析失败自检）。"""

from __future__ import annotations

from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import uuid

import pytest


def _archive_interop_report(tmp_path: Path, name: str, payload: dict) -> Path:
    env_dir = os.environ.get("DENTAL_VERIFY_DIR", "").strip()
    out_dir = Path(env_dir) if env_dir else tmp_path
    if out_dir.exists() and not out_dir.is_dir():
        raise NotADirectoryError(f"归档目标不是目录: {out_dir}")
    out_dir.mkdir(parents=True, exist_ok=True)
    utc_compact = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_file = out_dir / f"{name}_{utc_compact}_{uuid.uuid4().hex[:8]}.json"
    out_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return out_file


def test_standalone_sdk(tmp_path: Path):
    """在隔离合成库运行原版 @modelcontextprotocol/client@2.6.0，校验 HTTP + stdio 共 18/18 项且独立核查服务端审计与客户端解析结果。"""
    from dental_hub.config import get_settings
    from dental_hub.db import admin_connection, tenant_connection
    from dental_hub.mcp_server.auth_and_quota import get_auth_registry

    assert os.getenv("DENTAL_ISOLATED_DB", "").startswith("auditqa_"), "必须在隔离测试库中运行"
    assert os.getenv("CLINIC_HUB_URL", "").startswith("http://127.0.0.1:"), "必须指向隔离本机中台网关"

    here = Path(__file__).resolve().parent
    assert (here / "node_modules" / "@modelcontextprotocol" / "client" / "package.json").exists(), (
        "请先执行 npm --prefix tools/mcp-interop ci --ignore-scripts 安装精确锁版 SDK"
    )
    pkg_meta = json.loads(
        (here / "node_modules" / "@modelcontextprotocol" / "client" / "package.json").read_text(encoding="utf-8")
    )
    assert pkg_meta.get("version") == "2.6.0", f"SDK 版本漂移: {pkg_meta.get('version')}"

    cfg = get_settings()
    reg = get_auth_registry()

    # 从隔离库查询真实的洗牙价格，作为 SDK 返回金额的对账依据
    with tenant_connection(cfg.default_tenant_id) as conn:
        price_row = conn.execute(
            """
            SELECT item_name, standard_price, promo_price, promo_valid_until
            FROM branch_pricing_and_inventory
            WHERE branch_id = %s AND is_active = TRUE
              AND effective_date <= CURRENT_DATE
              AND (item_name ILIKE '%%洗牙%%' OR item_name ILIKE '%%洁治%%')
            ORDER BY item_code ASC
            LIMIT 1
            """,
            (cfg.default_branch_id,),
        ).fetchone()
    assert price_row is not None, "隔离库中未找到有效洗牙/洁治价目"
    expected_scaling_price = float(
        price_row["promo_price"] if price_row["promo_price"] is not None else price_row["standard_price"]
    )

    aid = "TEST_SDK_" + uuid.uuid4().hex[:9]
    auth = reg.register_app(
        tenant_id=cfg.default_tenant_id,
        branch_id=cfg.default_branch_id,
        app_id=aid,
        app_name="QA SDK 原版互通验证",
        allowed_roles=["FRONT_DESK"],
        allowed_tools=["search_grounded_medical_sop", "query_verified_pricing_and_inventory"],
        rate_limit_per_minute=100,
    )
    try:
        proc = subprocess.run(
            ["node", str(here / "check.mjs")],
            env=dict(
                os.environ,
                MCP_API_KEY=auth["api_key"],
                TEST_PYTHON=sys.executable,
                MCP_TEST_BRANCH_ID=cfg.default_branch_id,
                MCP_EXPECTED_SCALING_PRICE=str(expected_scaling_price),
            ),
            timeout=90,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        raw_stdout = proc.stdout.replace(auth["api_key"], "[redacted]")
        raw_stderr = proc.stderr.replace(auth["api_key"], "[redacted]")

        parsed_client = json.loads(raw_stdout) if raw_stdout.strip().startswith("{") else {"raw_stdout": raw_stdout}

        with admin_connection() as conn:
            audit_rows = conn.execute(
                """
                SELECT transport, mcp_method, tool_name, version_source,
                       validation_outcome, native_engine, native_duration_us
                FROM agent_audit_traces
                WHERE agent_id = %s OR operator_id = 'QA_SDK'
                ORDER BY created_at DESC
                LIMIT 32
                """,
                (aid,),
            ).fetchall()

        server_audit = [dict(r) for r in audit_rows]
        combined_report = {
            "utc_time": datetime.now(timezone.utc).isoformat(),
            "sdk_version": pkg_meta.get("version"),
            "app_id": aid,
            "expected_branch_id": cfg.default_branch_id,
            "expected_scaling_price": expected_scaling_price,
            "node_returncode": proc.returncode,
            "node_stderr": raw_stderr[:800],
            "client_result": parsed_client,
            "server_audit_traces": server_audit,
        }
        report_path = _archive_interop_report(tmp_path, "mcp_sdk_interop", combined_report)

        assert proc.returncode == 0, f"check.mjs 进程失败: stderr={raw_stderr} report={report_path}"
        assert parsed_client.get("raw_http_discover", {}).get("ok") is True, (
            f"原始 server/discover 缺少合规缓存字段或版本不符: {parsed_client.get('raw_http_discover')}"
        )

        # 逐传输、逐动作校验 18/18
        for mode in ("http", "stdio"):
            tr = parsed_client.get("transports", {}).get(mode, {})
            assert tr.get("passed") == 9 and tr.get("total") == 9, (
                f"{mode} 原版 SDK 未达 9/9 ({tr.get('passed')}/9)，详情见 {report_path}: "
                f"{json.dumps({k: v for k, v in tr.get('actions', {}).items() if not v.get('ok')}, ensure_ascii=False)}"
            )
            assert tr["actions"]["search"]["detail"]["engine"] == "rust"
            assert tr["actions"]["search"]["detail"]["has_proc_root_canal"] is True

        assert parsed_client.get("total_passed") == 18
        assert len(server_audit) >= 8, f"服务端审计条数不足: {len(server_audit)}"
        assert any(r["transport"] == "mcp_http" and r["validation_outcome"] == "accepted" for r in server_audit)
        assert any(r["transport"] == "mcp_stdio" and r["validation_outcome"] == "accepted" for r in server_audit)
    finally:
        reg.delete_app(aid)


def test_sdk_reports_client_parse_failure_on_corrupt_response(tmp_path: Path):
    """故意返回服务端 200 但缺缓存字段的损坏响应，断言原版 SDK 客户端明确标为 client_parse_failed=True 且不计入互通通过。"""
    here = Path(__file__).resolve().parent
    assert (here / "node_modules" / "@modelcontextprotocol" / "client" / "package.json").exists()

    class _CorruptHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            method = body.get("method")
            rid = body.get("id")
            if method == "server/discover":
                result = {
                    "resultType": "complete",
                    "supportedVersions": ["2026-07-28"],
                    "protocolVersion": "2026-07-28",
                    "capabilities": {
                        "tools": {"listChanged": False},
                        "resources": {"subscribe": False, "listChanged": False},
                        "prompts": {"listChanged": False},
                    },
                    "_meta": {
                        "io.modelcontextprotocol/serverInfo": {
                            "name": "corrupt-stub",
                            "version": "0.0.1",
                        }
                    },
                    "ttlMs": 0,
                    "cacheScope": "private",
                }
            else:
                # 故意缺少 ttlMs 与 cacheScope，且 prompts/get 返回非法 system 角色
                result = {"resultType": "complete", "tools": [], "messages": [{"role": "system", "content": {"type": "text", "text": "x"}}]}
            payload = json.dumps({"jsonrpc": "2.0", "id": rid, "result": result}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _CorruptHandler)
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        proc = subprocess.run(
            ["node", str(here / "check.mjs")],
            env=dict(
                os.environ,
                MCP_API_KEY="stub-key",
                MCP_PROBE_URL=f"http://127.0.0.1:{port}/mcp",
                MCP_MODES="http",
            ),
            timeout=30,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        assert proc.returncode == 0, proc.stderr
        parsed = json.loads(proc.stdout)
        http_actions = parsed["transports"]["http"]["actions"]
        assert http_actions["tools"]["ok"] is False
        assert http_actions["tools"]["client_parse_failed"] is True
        assert parsed["transports"]["http"]["passed"] < 9
        _archive_interop_report(tmp_path, "mcp_sdk_corrupt_negative", parsed)
    finally:
        srv.shutdown()
        srv.server_close()
