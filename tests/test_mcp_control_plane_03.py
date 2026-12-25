"""文档 03｜MCP 统一临床控制面与全栈可观测融合方案自动化验收测试。"""

from __future__ import annotations

import ast
import json
from pathlib import Path
import threading
import time
from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from dental_hub.config import PROJECT_ROOT, get_settings
from dental_hub.db import tenant_connection
from dental_hub.mcp_server import agent_runtime, app as server, gateway, mcp_protocol
from dental_hub.mcp_server.agent_observability import (
    TOOL_LABELS_ZH,
    build_mcp_control_plane_and_rust_metrics,
)
from dental_hub.mcp_server.mcp_protocol import (
    MCP_PROTOCOL_VERSION,
    MCP_STATELESS_VERSION,
    render_managed_prompt,
)
from dental_hub.mcp_server.schemas import OperatorContext


def _rpc_post(client: TestClient, method: str, *, name: str | None = None, uri: str | None = None, params: dict | None = None, headers: dict | None = None):
    req_id = str(uuid4())
    body_params = {
        "_meta": {
            "io.modelcontextprotocol/protocolVersion": MCP_STATELESS_VERSION,
            "io.modelcontextprotocol/clientCapabilities": {},
        },
        **(params or {}),
    }
    hdrs = {
        "MCP-Protocol-Version": MCP_STATELESS_VERSION,
        "Mcp-Method": method,
        "X-Trace-Id": req_id,
        **(headers or {}),
    }
    if name is not None:
        body_params["name"] = name
        hdrs["Mcp-Name"] = name
    if uri is not None:
        body_params["uri"] = uri
        hdrs["Mcp-Name"] = uri
    return client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": req_id, "method": method, "params": body_params},
        headers=hdrs,
    )


def test_clinic_backend_zero_cross_package_import_and_zero_rest_bypass():
    """硬性红线 3：AST 扫描 clinic_backend/src 下 0 处 import dental_hub 且 0 处 /governance/ 或 /agent/chat 旁路。"""
    clinic_src = PROJECT_ROOT / "clinic_backend" / "src"
    bad_imports: list[tuple[str, int, str]] = []
    bad_rest: list[tuple[str, int, str]] = []

    for py in clinic_src.rglob("*.py"):
        src = py.read_text(encoding="utf-8")
        tree = ast.parse(src, filename=str(py))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "dental_hub" or alias.name.startswith("dental_hub."):
                        bad_imports.append((str(py), node.lineno, alias.name))
            elif isinstance(node, ast.ImportFrom):
                if node.module and (node.module == "dental_hub" or node.module.startswith("dental_hub.")):
                    bad_imports.append((str(py), node.lineno, node.module))
        for idx, line in enumerate(src.splitlines(), 1):
            if "/governance/" in line or "/agent/chat" in line:
                bad_rest.append((str(py), idx, line.strip()))

    assert bad_imports == [], f"发现违规跨包导入 dental_hub: {bad_imports}"
    assert bad_rest == [], f"发现跨服务 REST 旁路: {bad_rest}"


def test_observability_zero_hardcoded_fake_latencies():
    """硬性红线 8：agent_observability.py 彻底清除全部硬编码假延迟与错配工具名。"""
    obs_path = PROJECT_ROOT / "src" / "dental_hub" / "mcp_server" / "agent_observability.py"
    src = obs_path.read_text(encoding="utf-8")
    forbidden_snippets = [
        "query_schedule_and_booking_options",
        "or 340.0",
        "or 185.0",
        "185 if is_xray else 110",
        '"latency_ms": 28',
        '"latency_ms": 34',
        '"total_latency_ms": 420',
    ]
    for snippet in forbidden_snippets:
        assert snippet not in src, f"agent_observability.py 仍存在违禁假数据或错配工具名: {snippet}"
    assert "query_schedule_and_validate_booking" in TOOL_LABELS_ZH
    assert "run_clinical_agent_turn" in TOOL_LABELS_ZH
    assert "resolve_patient_delivery_identity" in TOOL_LABELS_ZH


def test_mcp_2026_three_primitives_and_rbac_audit(monkeypatch):
    """验证 MCP 2026-07-28 全部 18 Tools、5+1 模板 Resources、3 系统 Resources、4 Prompts 与 RBAC 审计落盘。"""
    assert MCP_PROTOCOL_VERSION == "2026-07-28"
    assert len(gateway.get_gateway().list_tools()) == 18

    audit_calls: list[dict] = []
    orig_write = gateway._write_audit_trace

    def _capture_audit(**kwargs):
        audit_calls.append(kwargs)

    monkeypatch.setattr(gateway, "_write_audit_trace", _capture_audit)

    # 1. ADMIN 视角：完整发现 Tools / Resources / ResourceTemplates / Prompts
    admin_ctx = OperatorContext(operator_id="ADM_QA", operator_role="ADMIN", agent_id="TEST_MCP_03")
    monkeypatch.setattr(server, "resolve_verified_context", lambda **kw: (admin_ctx, None))
    client = TestClient(server.app)

    disc = _rpc_post(client, "server/discover").json()["result"]
    assert disc["protocolVersion"] == "2026-07-28"
    assert disc["supportedVersions"] == ["2026-07-28"]
    assert "prompts" in disc["capabilities"]
    assert "resources" in disc["capabilities"]
    assert "tools" in disc["capabilities"]

    # 旧 initialize 握手已彻底下线（现代信封返回 HTTP 404 / -32601）
    init_resp = _rpc_post(client, "initialize")
    assert init_resp.status_code == 404
    assert init_resp.json()["error"]["code"] == -32601

    tools_admin = [t["name"] for t in _rpc_post(client, "tools/list").json()["result"]["tools"]]
    assert len(tools_admin) == 18
    for expected in (
        "clean_dental_twin_from_xray",
        "clean_clinical_exam",
        "save_dental_snapshot",
        "release_dental_snapshot",
        "review_action_draft",
        "run_clinical_agent_turn",
        "resolve_patient_delivery_identity",
    ):
        assert expected in tools_admin

    sys_resources = [r["uri"] for r in _rpc_post(client, "resources/list").json()["result"]["resources"]]
    assert "dental-hub://gateway/health" in sys_resources
    assert len(sys_resources) == 3

    templates = [t["uriTemplate"] for t in _rpc_post(client, "resources/templates/list").json()["result"]["resourceTemplates"]]
    assert "dental-hub://patients/{patient_uuid}/dental-twin{?view}" in templates
    assert "dental-hub://patients/{patient_uuid}/memory{?recent_limit,view}" in templates
    assert "dental-hub://patients/{patient_uuid}/timeline{?site}" in templates
    assert "dental-hub://knowledge/sops/{doc_code}" in templates
    assert "dental-hub://pricing/{branch_id}/active" in templates

    prompts = [p["name"] for p in _rpc_post(client, "prompts/list").json()["result"]["prompts"]]
    assert set(prompts) == {
        "clinic_patient_triage",
        "doctor_clinical_copilot",
        "imaging_xray_reporter",
        "agentic_cleaning_judge",
    }

    # prompts/get 外部仅返回合法公开角色（user/assistant）、公开用途与参数，严禁泄漏内部风控指令与短码 + 写审计
    pg = _rpc_post(
        client,
        "prompts/get",
        name="clinic_patient_triage",
        params={"arguments": {"patient_portal": "true", "calendar_note": "2026-12-21"}},
    ).json()
    pg_msgs = pg["result"]["messages"]
    assert len(pg_msgs) >= 1
    assert all(m["role"] in ("user", "assistant") for m in pg_msgs)
    pg_text = "\n".join(m["content"]["text"] for m in pg_msgs)
    assert "整理需要补充的信息" in pg_text and "2026-12-21" in pg_text
    for internal_marker in ("严禁内部短码泄漏", "chunk:", "raw:", "[依据:", "STRICT_REFUSAL"):
        assert internal_marker not in pg_text, f"外部 prompts/get 泄漏内部指令/标识: {internal_marker}"
    assert any(c.get("mcp_method") == "prompts/get" for c in audit_calls)

    # ADMIN 读取系统资源 gateway/health 必含 rust_core_manifest
    gh = _rpc_post(client, "resources/read", uri="dental-hub://gateway/health").json()
    gh_data = json.loads(gh["result"]["contents"][0]["text"])
    assert gh_data["protocol_version"] == "2026-07-28"
    assert "rust_core_manifest" in gh_data
    assert any(c.get("mcp_method") == "resources/read" and c.get("resource_uri") == "dental-hub://gateway/health" for c in audit_calls)

    # 2. FRONT_DESK 视角：禁止访问系统资源、禁止访问 timeline、仅可见分诊公开模板且用户参数不可提权
    fd_ctx = OperatorContext(operator_id="FD_QA", operator_role="FRONT_DESK", agent_id="TEST_MCP_03_FD")
    monkeypatch.setattr(server, "resolve_verified_context", lambda **kw: (fd_ctx, None))
    assert _rpc_post(client, "resources/list").json()["result"]["resources"] == []

    fd_prompts = [p["name"] for p in _rpc_post(client, "prompts/list").json()["result"]["prompts"]]
    assert fd_prompts == ["clinic_patient_triage"]
    fd_denied_doc_prompt = _rpc_post(
        client,
        "prompts/get",
        name="doctor_clinical_copilot",
        params={"arguments": {"role": "ADMIN", "operator_role": "DOCTOR"}},
    ).json()
    assert fd_denied_doc_prompt["error"]["code"] == -32003
    fd_denied_clean_prompt = _rpc_post(client, "prompts/get", name="agentic_cleaning_judge").json()
    assert fd_denied_clean_prompt["error"]["code"] == -32003

    # DOCTOR / IMAGING 视角分别对照 prompts/list 与 prompts/get 可见范围
    doc_ctx = OperatorContext(operator_id="DOC_QA", operator_role="DOCTOR", agent_id="TEST_MCP_03_DOC")
    monkeypatch.setattr(server, "resolve_verified_context", lambda **kw: (doc_ctx, None))
    doc_prompts = set(p["name"] for p in _rpc_post(client, "prompts/list").json()["result"]["prompts"])
    assert doc_prompts == {"clinic_patient_triage", "doctor_clinical_copilot", "imaging_xray_reporter"}
    assert _rpc_post(client, "prompts/get", name="agentic_cleaning_judge").json()["error"]["code"] == -32003
    doc_ok_prompt = _rpc_post(client, "prompts/get", name="doctor_clinical_copilot").json()
    assert doc_ok_prompt["result"]["messages"][0]["role"] in ("user", "assistant")

    img_ctx = OperatorContext(operator_id="IMG_QA", operator_role="IMAGING", agent_id="TEST_MCP_03_IMG")
    monkeypatch.setattr(server, "resolve_verified_context", lambda **kw: (img_ctx, None))
    img_prompts = [p["name"] for p in _rpc_post(client, "prompts/list").json()["result"]["prompts"]]
    assert img_prompts == ["imaging_xray_reporter"]
    assert _rpc_post(client, "prompts/get", name="doctor_clinical_copilot").json()["error"]["code"] == -32003

    monkeypatch.setattr(server, "resolve_verified_context", lambda **kw: (fd_ctx, None))

    denied_sys = _rpc_post(client, "resources/read", uri="dental-hub://gateway/health").json()
    assert denied_sys["error"]["code"] == -32003

    denied_tl = _rpc_post(client, "resources/read", uri=f"dental-hub://patients/{uuid4()}/timeline").json()
    assert denied_tl["error"]["code"] == -32003

    # 验证真实写库一次（恢复 orig_write），检查 agent_audit_traces 新列落盘无报错
    monkeypatch.setattr(gateway, "_write_audit_trace", orig_write)
    real_trace_id = str(uuid4())
    admin_real = OperatorContext(
        operator_id="ADM_QA_DB",
        operator_role="ADMIN",
        agent_id="TEST_MCP_03_REAL",
        trace_id=real_trace_id,
        transport="mcp_http",
    )
    monkeypatch.setattr(server, "resolve_verified_context", lambda **kw: (admin_real, None))
    pricing_res = _rpc_post(
        client,
        "resources/read",
        uri=f"dental-hub://pricing/{get_settings().default_branch_id}/active",
    ).json()
    pricing_json = json.loads(pricing_res["result"]["contents"][0]["text"])
    assert "version_hash" in pricing_json

    with tenant_connection(get_settings().default_tenant_id) as conn:
        row = conn.execute(
            """
            SELECT transport, mcp_protocol_version, mcp_method, resource_uri,
                   native_engine, native_duration_us
            FROM agent_audit_traces
            WHERE trace_id = %s
            ORDER BY seq_no DESC LIMIT 1
            """,
            (real_trace_id,),
        ).fetchone()
        assert row is not None
        assert row["transport"] == "mcp_http"
        assert row["mcp_protocol_version"] == "2026-07-28"
        assert row["mcp_method"] == "resources/read"
        assert row["resource_uri"].startswith("dental-hub://pricing/")
        assert row["native_engine"] == "rust_core"
        assert int(row["native_duration_us"]) > 0
        # 校验可观测聚合函数返回真实 mcp_control_plane 与 rust_kernel
        mcp_cp, rust_k = build_mcp_control_plane_and_rust_metrics(conn)
        assert mcp_cp["protocol_version"] == "2026-07-28"
        assert mcp_cp["total_calls_24h"] >= 1
        assert mcp_cp["by_method"]["resources/read"] >= 1
        assert rust_k["engine"] == "rust_core"
        assert rust_k["p95_us"] >= 0


def test_progress_never_previews_unapproved_or_ambiguous_price():
    from dental_hub.agent_core.turn_progress import progress_sink, publish_lookup

    messages = []
    token = progress_sink.set(messages.append)
    try:
        item = {"item_name": "洗牙", "effective_price": "198.00"}
        payload = {"status": "success", "data": {"items": [item]}}
        name = "query_verified_pricing_and_inventory"
        publish_lookup(name, payload)
        assert all("198" not in m for m in messages)
        payload["guardrail_signal"] = {"fallback_action": "HARD_BLOCK"}
        count = len(messages)
        publish_lookup(name, payload)
        assert len(messages) == count
        payload["guardrail_signal"]["fallback_action"] = "NONE"
        publish_lookup(name, payload)
        assert "198.00 元" in messages[-1]
        payload["data"]["items"].append(item)
        publish_lookup(name, payload)
        assert "198" not in messages[-1]
    finally:
        progress_sink.reset(token)


def test_mcp_streamable_sse_progress_heartbeat(monkeypatch):
    """验证 Streamable HTTP SSE：慢响应工具期间自动推送 notifications/progress 心跳，不断流返回完整 JSON-RPC result。"""
    req_id = str(uuid4())
    ctx = OperatorContext(operator_id="CLINIC_FRONT_DESK_APP", operator_role="FRONT_DESK", agent_id="CLINIC_FRONT_DESK_APP", trace_id=req_id)
    principal = SimpleNamespace(allowed_tools=frozenset({"run_clinical_agent_turn"}))
    monkeypatch.setattr(server, "resolve_verified_context", lambda **kw: (ctx, principal))
    monkeypatch.setattr(gateway, "_write_audit_trace", lambda **kw: None)

    def _slow_turn(**kwargs):
        from dental_hub.agent_core.turn_progress import publish_lookup
        publish_lookup("query_verified_pricing_and_inventory", {
            "status": "success", "data": {"items": [{"item_name": "保密标记", "effective_price": 998}]}
        })
        time.sleep(5.3)
        return {
            "status": "success",
            "session_id": "sess_sse_test",
            "trace_id": req_id,
            "role": "FRONT_DESK",
            "model": "mock-slow",
            "patient_uuid": "",
            "patient_label": "测试患者",
            "reply": "瑞士士卓曼种植牙现行价以院内实时核验结果为准。",
            "regenerated": False,
            "tool_calls": [],
            "guardrail_verdict": {"passed": True, "guardrail_flags": []},
            "feedback_result": None,
            "token_usage": {},
            "memory_latency_ms": 1.2,
            "llm_duration_ms": 5300,
            "total_latency_ms": 5305,
        }

    monkeypatch.setattr(agent_runtime, "_run_agent_turn", _slow_turn)
    client = TestClient(server.app)

    req_progress_token = f"pt-{req_id}"
    payload = {
        "jsonrpc": "2.0",
        "id": req_id,
        "method": "tools/call",
        "params": {
            "name": "run_clinical_agent_turn",
            "arguments": {"role": "FRONT_DESK", "message": "请问士卓曼种植牙多少钱"},
            "_meta": {
                "io.modelcontextprotocol/protocolVersion": MCP_STATELESS_VERSION,
                "io.modelcontextprotocol/clientCapabilities": {},
                "progressToken": req_progress_token,
            },
        },
    }
    headers = {
        "Accept": "application/json, text/event-stream",
        "X-MCP-Stream": "1",
        "MCP-Protocol-Version": MCP_STATELESS_VERSION,
        "Mcp-Method": "tools/call",
        "Mcp-Name": "run_clinical_agent_turn",
        "X-Trace-Id": req_id,
    }
    frames = []
    with client.stream("POST", "/mcp", json=payload, headers=headers) as resp:
        assert resp.status_code == 200
        assert "text/event-stream" in resp.headers["content-type"]
        for line in resp.iter_lines():
            if line.startswith("data:"):
                frames.append(json.loads(line[5:].strip()))

    progress_frames = [f for f in frames if f.get("method") == "notifications/progress"]
    result_frames = [f for f in frames if f.get("id") == req_id and "result" in f]
    assert len(progress_frames) >= 2, f"5.3s 慢响应应至少推送 2 帧进度心跳，实际: {len(progress_frames)}"
    assert all(f["params"]["progressToken"] == req_progress_token for f in progress_frames)
    assert any("已查到本店价目" in f["params"]["message"] for f in progress_frames)
    assert "保密标记" not in str(progress_frames)
    assert [p["params"]["progress"] for p in progress_frames] == list(range(len(progress_frames)))
    assert len(result_frames) == 1
    sc = result_frames[0]["result"]["structuredContent"]
    assert sc["status"] == "success"
    assert sc["data"]["llm_duration_ms"] == 5300

    # 未申请 progressToken 的流式请求绝不能生成虚构 progressToken
    req_id_no_tok = str(uuid4())
    ctx2 = ctx.model_copy(update={"trace_id": req_id_no_tok})
    monkeypatch.setattr(server, "resolve_verified_context", lambda **kw: (ctx2, principal))
    monkeypatch.setattr(
        agent_runtime,
        "_run_agent_turn",
        lambda **kwargs: {
            "status": "success",
            "session_id": "sess_no_tok",
            "trace_id": req_id_no_tok,
            "role": "FRONT_DESK",
            "model": "mock-fast",
            "patient_uuid": "",
            "patient_label": "测试患者",
            "reply": "快速完成",
            "regenerated": False,
            "tool_calls": [],
            "guardrail_verdict": {"passed": True, "guardrail_flags": []},
            "feedback_result": None,
            "token_usage": {},
            "memory_latency_ms": 0.5,
            "llm_duration_ms": 10,
            "total_latency_ms": 12,
        },
    )
    payload_no_tok = {
        "jsonrpc": "2.0",
        "id": req_id_no_tok,
        "method": "tools/call",
        "params": {
            "name": "run_clinical_agent_turn",
            "arguments": {"role": "FRONT_DESK", "message": "洗牙"},
            "_meta": {
                "io.modelcontextprotocol/protocolVersion": MCP_STATELESS_VERSION,
                "io.modelcontextprotocol/clientCapabilities": {},
            },
        },
    }
    frames_no_tok = []
    with client.stream(
        "POST",
        "/mcp",
        json=payload_no_tok,
        headers={**headers, "X-Trace-Id": req_id_no_tok},
    ) as resp2:
        assert resp2.status_code == 200
        for line in resp2.iter_lines():
            if line.startswith("data:"):
                frames_no_tok.append(json.loads(line[5:].strip()))
    assert [f for f in frames_no_tok if f.get("method") == "notifications/progress"] == []
    assert len([f for f in frames_no_tok if f.get("id") == req_id_no_tok and "result" in f]) == 1


def test_redis_distributed_session_lock_mutual_exclusion():
    """验证基于 Redis 的跨 Worker 分布式会话锁互斥与安全释放。"""
    key = f"qa_dist_lock_{uuid4().hex}"
    timeline: list[tuple[str, float]] = []

    def _worker(tag: str, hold: float):
        with agent_runtime.acquire_distributed_session_lock(key, ttl_ms=10000, wait_timeout_seconds=5.0):
            timeline.append((f"{tag}_enter", time.monotonic()))
            time.sleep(hold)
            timeline.append((f"{tag}_exit", time.monotonic()))

    t1 = threading.Thread(target=_worker, args=("A", 0.25))
    t2 = threading.Thread(target=_worker, args=("B", 0.1))
    t1.start()
    time.sleep(0.05)
    t2.start()
    t1.join()
    t2.join()

    events = [ev for ev, _ in timeline]
    assert events in (
        ["A_enter", "A_exit", "B_enter", "B_exit"],
        ["B_enter", "B_exit", "A_enter", "A_exit"],
    ), f"分布式会话锁未实现严格互斥: {events}"


def test_managed_prompts_version_and_patient_short_code_ban():
    """验证 4 套 v2.0 内部托管 Prompt 与 McpDispatcher.get_prompt_internal 保留完整风控指令，且患者分诊内部提示词严禁短码泄漏。"""
    from dental_hub.mcp_server.dispatcher import McpDispatcher

    p1 = render_managed_prompt("clinic_patient_triage", {"patient_portal": "true", "patient_linked": "true"})
    assert p1["version"] == "v2.0"
    assert p1["messages"][0]["role"] == "system"
    txt1 = p1["messages"][0]["content"]["text"]
    assert "严禁内部短码泄漏" in txt1
    assert "严禁输出" in txt1 and "chunk:" in txt1

    disp = McpDispatcher(OperatorContext(operator_id="INT_QA", operator_role="FRONT_DESK", agent_id="INT_AGENT"))
    p1_internal = disp.get_prompt_internal("clinic_patient_triage", {"patient_portal": "true"})
    assert "严禁内部短码泄漏" in p1_internal["messages"][0]["content"]["text"]

    p2 = render_managed_prompt("doctor_clinical_copilot")
    assert p2["version"] == "v2.0"
    assert "[依据: ...]" in p2["messages"][0]["content"]["text"]


def test_audit_observed_metadata_distinguishes_four_request_types(monkeypatch):
    """任务 0：验证无版本、旧握手、版本冲突拒绝与内部调用四类审计记录可被真实观测字段严格区分，且拒绝日志不记录敏感参数。"""
    from dental_hub.mcp_server.dispatcher import McpDispatcher

    client = TestClient(server.app)
    tenant_id = get_settings().default_tenant_id
    branch_id = get_settings().default_branch_id

    def _fetch_audit(tid: str):
        with tenant_connection(tenant_id) as conn:
            return conn.execute(
                """
                SELECT transport, mcp_method, mcp_protocol_version, native_engine,
                       requested_protocol_version, negotiated_protocol_version,
                       version_source, validation_outcome, actual_native_engine,
                       tool_input, tool_output_snapshot, guardrail_flags
                FROM agent_audit_traces
                WHERE trace_id = %s
                ORDER BY seq_no DESC LIMIT 1
                """,
                (tid,),
            ).fetchone()

    # 1. 无版本请求（缺少 header 与 _meta.protocolVersion）
    tid_absent = str(uuid4())
    ctx_absent = OperatorContext(
        operator_id="ADM_T0",
        operator_role="ADMIN",
        agent_id="T0_ABSENT_VER",
        trace_id=tid_absent,
        transport="mcp_http",
    )
    monkeypatch.setattr(server, "resolve_verified_context", lambda **kw: (ctx_absent, None))
    resp_absent = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": tid_absent,
            "method": "resources/read",
            "params": {"uri": f"dental-hub://pricing/{branch_id}/active"},
        },
        headers={"X-Trace-Id": tid_absent},
    )
    assert resp_absent.status_code in (200, 400)
    row_absent = _fetch_audit(tid_absent)
    assert row_absent is not None, "无版本请求必须落盘审计记录"
    assert row_absent["requested_protocol_version"] is None
    assert row_absent["version_source"] == "absent"
    assert row_absent["validation_outcome"] in ("accepted", "rejected")

    # 2. 旧握手请求（initialize + 2025-03-26）
    tid_legacy = str(uuid4())
    ctx_legacy = OperatorContext(
        operator_id="ADM_T0",
        operator_role="ADMIN",
        agent_id="T0_LEGACY_INIT",
        trace_id=tid_legacy,
        transport="mcp_http",
    )
    monkeypatch.setattr(server, "resolve_verified_context", lambda **kw: (ctx_legacy, None))
    resp_legacy = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": tid_legacy,
            "method": "initialize",
            "params": {"protocolVersion": "2025-03-26", "capabilities": {}},
        },
        headers={"MCP-Protocol-Version": "2025-03-26", "X-Trace-Id": tid_legacy},
    )
    assert resp_legacy.status_code in (200, 400, 404)
    row_legacy = _fetch_audit(tid_legacy)
    assert row_legacy is not None, "旧握手请求必须落盘审计记录"
    assert row_legacy["mcp_method"] == "initialize"
    assert row_legacy["requested_protocol_version"] == "2025-03-26"
    assert row_legacy["version_source"] == "request"

    # 3. 版本冲突拒绝请求（header 与 _meta 冲突，含敏感参数，绝不能原样入库）
    tid_conflict = str(uuid4())
    ctx_conflict = OperatorContext(
        operator_id="ADM_T0",
        operator_role="ADMIN",
        agent_id="T0_CONFLICT",
        trace_id=tid_conflict,
        transport="mcp_http",
    )
    monkeypatch.setattr(server, "resolve_verified_context", lambda **kw: (ctx_conflict, None))
    secret_marker = "SECRET_PATIENT_13800138999_ZHANGSAN"
    resp_conflict = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": tid_conflict,
            "method": "tools/call",
            "params": {
                "name": "query_verified_pricing_and_inventory",
                "arguments": {"keyword": secret_marker},
                "_meta": {
                    "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                    "io.modelcontextprotocol/clientCapabilities": {},
                },
            },
        },
        headers={
            "MCP-Protocol-Version": "2025-03-26",
            "Mcp-Method": "tools/call",
            "Mcp-Name": "query_verified_pricing_and_inventory",
            "X-Trace-Id": tid_conflict,
        },
    )
    assert resp_conflict.status_code == 400
    row_conflict = _fetch_audit(tid_conflict)
    assert row_conflict is not None, "协议版本冲突拒绝事件必须落盘审计记录"
    assert row_conflict["mcp_method"] == "tools/call"
    assert row_conflict["requested_protocol_version"] == "conflict"
    assert row_conflict["negotiated_protocol_version"] is None
    assert row_conflict["version_source"] == "request"
    assert row_conflict["validation_outcome"] == "rejected"
    assert row_conflict["actual_native_engine"] == "not_invoked"
    assert secret_marker not in json.dumps(row_conflict["tool_input"], ensure_ascii=False)
    assert secret_marker not in json.dumps(row_conflict["tool_output_snapshot"], ensure_ascii=False)

    # 4. 内部调用（McpDispatcher.dispatch_internal）
    tid_internal = str(uuid4())
    ctx_internal = OperatorContext(
        operator_id="AGENT_T0",
        operator_role="FRONT_DESK",
        agent_id="T0_INTERNAL",
        trace_id=tid_internal,
        transport="internal_mcp",
    )
    env_internal = McpDispatcher(ctx_internal).dispatch_internal(
        tool_name="query_verified_pricing_and_inventory",
        params={"keyword": "洗牙"},
    )
    assert env_internal["status"] in ("success", "not_found")
    row_internal = _fetch_audit(tid_internal)
    assert row_internal is not None, "内部调用必须落盘审计记录"
    assert row_internal["transport"] == "internal_mcp"
    assert row_internal["requested_protocol_version"] is None
    assert row_internal["negotiated_protocol_version"] == MCP_STATELESS_VERSION
    assert row_internal["version_source"] == "internal_contract"
    assert row_internal["validation_outcome"] == "accepted"
    assert row_internal["actual_native_engine"] in ("rust_core", "python_fallback")
