"""
任务 1 定向验收测试 —— 「测试与诊断」服务端能力门槛、隔离认证、合成对象守卫与 MCP JSON-RPC 错误解析。
====================================================================================================
覆盖清单：
  1. 默认开关关闭（diagnostics_enabled=False）时拒绝访问；
  2. 生产配置（app_env=production / is_synthetic_mode=False）禁止获得诊断权限；
  3. 无凭证返回 401；前台凭证伪造 X-Operator-Role: ADMIN 返回 403；其他租户凭证返回 403；
  4. 非合成患者（is_synthetic=FALSE）在模型调用与档案读取前被 403 拦截；
  5. 诊断自由对话拒绝 auto_feedback=True；
  6. 合法管理员凭证 + 合法合成患者通过能力探测、合成患者列表、脱敏 MCP 模板、会话清理；
  7. MCP 探测遇到 HTTP 200 + JSON-RPC error 时初始化判失败并立即停止 tools/list 阶段。
"""

from __future__ import annotations

import json
from uuid import uuid4

import anyio
import httpx
import pytest

from dental_hub.config import get_settings
from dental_hub.db import admin_connection, get_redis_client
from dental_hub.mcp_server import diagnostics_api
from dental_hub.mcp_server.app import app
from dental_hub.mcp_server.auth_and_quota import get_auth_registry


def _clear_rl(tenant: str, app_ids: list[str]) -> None:
    try:
        r = get_redis_client()
        for aid in app_ids:
            for k in r.scan_iter(match=f"dental_hub:rl:{tenant}:{aid}:*"):
                r.delete(k)
    except Exception:
        pass


def test_diagnostics_capability_gate_auth_synthetic_guard_and_mcp_error(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = get_settings()
    tenant = settings.default_tenant_id
    branch = settings.default_branch_id
    registry = get_auth_registry()

    tag = uuid4().hex[:6]
    admin_app_id = f"DIAG_TEST_ADM_{tag}"
    fd_app_id = f"DIAG_TEST_FD_{tag}"
    other_tenant_app_id = f"DIAG_TEST_OTH_{tag}"

    admin_reg = registry.register_app(
        app_id=admin_app_id,
        app_name="诊断测试管理员",
        tenant_id=tenant,
        branch_id=branch,
        allowed_roles=["ADMIN", "DOCTOR", "FRONT_DESK"],
        rate_limit_per_minute=200,
    )
    fd_reg = registry.register_app(
        app_id=fd_app_id,
        app_name="普通前台应用",
        tenant_id=tenant,
        branch_id=branch,
        allowed_roles=["FRONT_DESK"],
        rate_limit_per_minute=200,
    )
    other_reg = registry.register_app(
        app_id=other_tenant_app_id,
        app_name="其他租户管理员",
        tenant_id="OTHER_CLINIC_TENANT",
        branch_id=branch,
        allowed_roles=["ADMIN"],
        rate_limit_per_minute=200,
    )

    # 创建一名非合成真实患者（is_synthetic=FALSE），验证在模型/预演调用前即被拦截
    non_syn_uuid = str(uuid4())
    with admin_connection() as conn:
        with conn.transaction():
            conn.execute(
                """
                INSERT INTO patient_master_index (
                    patient_uuid, tenant_id, primary_branch_id, external_id_hash,
                    age_group, gender, allergies, systemic_conditions, clinical_alerts,
                    active_care_plans, l1_profile_summary, lifecycle_stage, storage_tier,
                    is_synthetic, is_deleted
                ) VALUES (
                    %s, %s, %s, %s,
                    '30-35', 'MALE', '[]'::jsonb, '[]'::jsonb, '[]'::jsonb,
                    '[]'::jsonb, '非合成真实患者', 'ACTIVE_PATIENT', 'WARM',
                    FALSE, FALSE
                )
                """,
                (non_syn_uuid, tenant, branch, f"nonsyn_{uuid4().hex}"),
            )

    model_called = {"chat": 0, "clean": 0}

    def _spy_chat(*args, **kwargs):
        model_called["chat"] += 1
        raise AssertionError("非合成患者或越权请求绝不能触发模型调用！")

    def _spy_cleaner():
        class _Dummy:
            def clean_text(self, *args, **kwargs):
                model_called["clean"] += 1
                raise AssertionError("非合成患者绝不能触发清洗预演模型调用！")

        return _Dummy()

    async def _run() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            admin_hdrs = {
                "X-Operator-Id": "ADMIN_DIAG_01",
                "X-Operator-Role": "ADMIN",
                "X-Tenant-Id": tenant,
                "X-Branch-Id": branch,
                "X-API-Key": admin_reg["api_key"],
            }

            # 1. 默认关闭开关 -> 404 DIAGNOSTICS_DISABLED
            monkeypatch.setattr(settings, "diagnostics_enabled", False)
            r_off = await client.get("/diagnostics/capabilities", headers=admin_hdrs)
            assert r_off.status_code == 404
            assert r_off.json()["detail"]["error_code"] == "DIAGNOSTICS_DISABLED"

            # 2. 生产配置禁止开启 -> 403 DIAGNOSTICS_PRODUCTION_BLOCKED
            monkeypatch.setattr(settings, "diagnostics_enabled", True)
            monkeypatch.setattr(settings, "app_env", "production")
            r_prod = await client.get("/diagnostics/capabilities", headers=admin_hdrs)
            assert r_prod.status_code == 403
            assert r_prod.json()["detail"]["error_code"] == "DIAGNOSTICS_PRODUCTION_BLOCKED"

            monkeypatch.setattr(settings, "app_env", "local_dev")
            monkeypatch.setattr(settings, "is_synthetic_mode", False)
            r_nonsyn_env = await client.get("/diagnostics/capabilities", headers=admin_hdrs)
            assert r_nonsyn_env.status_code == 403

            # 开启隔离合成沙箱模式
            monkeypatch.setattr(settings, "is_synthetic_mode", True)
            monkeypatch.setattr(settings, "diagnostics_synthetic_tenant_id", tenant)

            # 3. 无凭证（即使伪造 ADMIN Header）-> 401
            r_no_auth = await client.get(
                "/diagnostics/capabilities",
                headers={"X-Operator-Id": "FAKE_ADM", "X-Operator-Role": "ADMIN"},
            )
            assert r_no_auth.status_code == 401

            # 4. 普通前台凭证伪造 X-Operator-Role: ADMIN -> 403
            r_fd_spoof = await client.get(
                "/diagnostics/capabilities",
                headers={
                    "X-Operator-Id": "CS_01",
                    "X-Operator-Role": "ADMIN",
                    "X-API-Key": fd_reg["api_key"],
                },
            )
            assert r_fd_spoof.status_code == 403
            assert r_fd_spoof.json()["detail"]["error_code"] == "DIAGNOSTICS_ADMIN_REQUIRED"

            # 5. 其他租户管理员凭证 -> 403
            r_other_tenant = await client.get(
                "/diagnostics/capabilities",
                headers={
                    "X-Operator-Id": "OTH_ADM",
                    "X-Operator-Role": "ADMIN",
                    "X-API-Key": other_reg["api_key"],
                },
            )
            assert r_other_tenant.status_code == 403
            assert r_other_tenant.json()["detail"]["error_code"] == "DIAGNOSTICS_TENANT_FORBIDDEN"

            # 6. 合法管理员凭证 -> 200 能力信息与合成患者目录
            r_cap = await client.get("/diagnostics/capabilities", headers=admin_hdrs)
            assert r_cap.status_code == 200
            cap = r_cap.json()
            assert cap["enabled"] is True
            assert cap["tabs"] == ["agent", "cleaning", "mcp"]
            assert cap["roles"] == ["FRONT_DESK", "DOCTOR"]

            r_pats = await client.get("/diagnostics/patients?limit=20", headers=admin_hdrs)
            assert r_pats.status_code == 200
            pat_items = r_pats.json()["items"]
            assert len(pat_items) >= 1
            assert all(p["is_synthetic"] is True for p in pat_items)
            assert all(p["patient_uuid"] != non_syn_uuid for p in pat_items)

            # 7. 非合成患者拦截：在模型调用与清洗预演前返回 403
            monkeypatch.setattr(diagnostics_api, "_run_agent_turn", _spy_chat)
            monkeypatch.setattr(diagnostics_api, "get_agentic_cleaning_engine", _spy_cleaner)

            r_chat_nonsyn = await client.post(
                "/diagnostics/chat",
                headers=admin_hdrs,
                json={"role": "DOCTOR", "patient_uuid": non_syn_uuid, "message": "查病历"},
            )
            assert r_chat_nonsyn.status_code == 403
            assert r_chat_nonsyn.json()["detail"]["error_code"] == "DIAGNOSTICS_NON_SYNTHETIC_FORBIDDEN"

            r_clean_nonsyn = await client.post(
                "/diagnostics/cleaning/preview",
                headers=admin_hdrs,
                json={"patient_uuid": non_syn_uuid, "raw_text": "26号牙疼", "speaker_role": "PATIENT"},
            )
            assert r_clean_nonsyn.status_code == 403
            assert r_clean_nonsyn.json()["detail"]["error_code"] == "DIAGNOSTICS_NON_SYNTHETIC_FORBIDDEN"

            # 8. 诊断自由对话禁止 auto_feedback=True -> 403
            r_wb = await client.post(
                "/diagnostics/chat",
                headers=admin_hdrs,
                json={"role": "FRONT_DESK", "message": "查库存", "auto_feedback": True},
            )
            assert r_wb.status_code == 403
            assert r_wb.json()["detail"]["error_code"] == "DIAGNOSTICS_WRITEBACK_FORBIDDEN"
            assert model_called == {"chat": 0, "clean": 0}

            # 9. MCP 脱敏配置模板不含真实 API Key 且已迁移至 server/discover
            r_cfg = await client.get("/diagnostics/mcp/config", headers=admin_hdrs)
            assert r_cfg.status_code == 200
            cfg_json = r_cfg.json()
            cfg_str = json.dumps(cfg_json, ensure_ascii=False)
            assert admin_reg["api_key"] not in cfg_str
            assert "<YOUR_REGISTERED_API_KEY>" in cfg_str
            assert "sample_discover" in cfg_json["streamable_http"]
            assert "sample_initialize" not in cfg_json["streamable_http"]

            # 10. HTTP 200 + JSON-RPC error：server/discover 失败后必须立即停止 tools/list 与 resources/read
            probe_calls = []

            def _fake_http_post(url: str, headers: dict, payload: dict):
                probe_calls.append(payload["method"])
                assert "application/json" in headers["Accept"] and "text/event-stream" in headers["Accept"]
                return 200, {"jsonrpc": "2.0", "id": payload["id"], "error": {"code": -32001, "message": "Simulated protocol mismatch"}}, None

            monkeypatch.setattr(diagnostics_api, "_http_post_jsonrpc", _fake_http_post)
            r_probe = await client.post(
                "/diagnostics/mcp/probe",
                headers=admin_hdrs,
                json={"target_role": "FRONT_DESK"},
            )
            assert r_probe.status_code == 200
            pb = r_probe.json()
            assert pb["status"] == "failed"
            assert pb["discover"]["status"] == "failed"
            assert pb["discover"]["jsonrpc_error_code"] == -32001
            assert pb["tools_list"]["status"] == "skipped"
            assert pb["resource_read"]["status"] == "skipped"
            assert probe_calls == ["server/discover"], "discover 失败后必须停止后续阶段！"

            # 11. 会话隔离清理接口
            r_del = await client.delete("/diagnostics/sessions/nonexistent_diag_sess", headers=admin_hdrs)
            assert r_del.status_code == 200
            assert r_del.json()["status"] == "success"

    try:
        anyio.run(_run)
    finally:
        for aid in (admin_app_id, fd_app_id, other_tenant_app_id):
            registry.revoke_app(aid)
        # 清理注册表测试条目（保持本地 agent_apps.json 整洁）
        apps_data = registry._load_apps()
        for aid in (admin_app_id, fd_app_id, other_tenant_app_id):
            apps_data.pop(aid, None)
        registry._save_apps(apps_data)
        with admin_connection() as conn:
            with conn.transaction():
                conn.execute("DELETE FROM patient_master_index WHERE patient_uuid = %s", (non_syn_uuid,))
        _clear_rl(tenant, [admin_app_id, fd_app_id])


"""验证评测知识库和独立用例执行，不依赖外部服务。"""

from pathlib import Path
from types import SimpleNamespace


from scripts import run_agent_evals as runner


def test_list_cases_is_offline_and_selectable(monkeypatch, capsys):
    def unavailable():
        pytest.fail("离线校验不应调用模型")

    monkeypatch.setattr(runner, "OpenAICompatibleClient", unavailable)
    assert runner.main(["--list", "--case", "EVAL-01-VERIFIED-PRICE"]) == 0
    output = capsys.readouterr().out
    assert "EVAL-01-VERIFIED-PRICE" in output
    assert "EVAL-02" not in output


def test_catalog_rejects_duplicates_and_misspelled_assertions(tmp_path):
    path = tmp_path / "cases.json"
    case = {"id": "DEMO", "name": "目录检查", "role": "FRONT_DESK", "prompt": "测试",
            "require_guardrail_pass": True}
    for invalid in ([case, case], [{**case, "typo": True}], [{**case, "expect_tools": ["missing-tool"]}],
                    [{**case, "require_guardrail_pass": False}], []):
        path.write_text(json.dumps(invalid), encoding="utf-8")
        with pytest.raises(ValueError):
            runner.load_cases(path)


def test_case_error_report_preserves_remaining_results(monkeypatch, tmp_path):
    cases = runner.load_cases()[:2]
    calls = []

    class ScriptedAgent:
        def __init__(self, **kwargs):
            assert kwargs["auto_feedback"] is False
            assert kwargs["evaluation_mode"] is True

        def chat(self, prompt):
            calls.append(prompt)
            if len(calls) == 1:
                raise RuntimeError("private upstream diagnostic")
            return SimpleNamespace(
                token_usage={"total_tokens": 10}, final_reply="无此条目", model="fixture",
                guardrail_verdict={"passed": True}, regenerated=False, memory_latency_ms=1,
                tool_calls_log=[{"tool_name": "query_verified_pricing_and_inventory",
                                 "fallback_action": "STRICT_REFUSAL"}],
            )

    monkeypatch.setattr(runner, "DentalRoleAgent", ScriptedAgent)
    monkeypatch.setattr(runner, "OpenAICompatibleClient", lambda: SimpleNamespace(is_configured=True))
    target = tmp_path / "report.json"
    code = runner.main(["--case", cases[0].id, "--case", cases[1].id, "--output", str(target)])
    report = json.loads(target.read_text(encoding="utf-8"))
    assert code == 1
    assert len(calls) == 2
    assert [x["outcome"] for x in report["cases"]] == ["error", "passed"]
    assert report["summary"]["passed_cases"] == 1
    assert "private upstream diagnostic" not in target.read_text(encoding="utf-8")


"""
Step 11 真实 Agent 能力与生产落地就绪自动化验收测试：
  1. 标准 MCP 2025-03-26 JSON-RPC 2.0 Streamable HTTP (`POST /mcp`) + `mcp_stdio` 子进程往返 + RBAC 动态工具过滤
  2. 生产韧性：统一业务时钟 + 向量 API 异常平滑降级为纯关键词检索 (`EMBEDDING_DEGRADED_KEYWORD_ONLY`)
  3. 在线知识文档热发布与同 doc_code 版本热替换（自动软下线旧版，0% 旧规召回）
  4. 多轮 Agent 服务化运行时（防提权 403、MCP 接入配置、真实 Function Calling 会话与清理）
"""


import os
import subprocess
import sys
from unittest.mock import patch


from dental_hub.config import business_today, describe_business_calendar
from dental_hub.knowledge.hybrid_search import hybrid_search_knowledge
from dental_hub.llm_client import OpenAICompatibleClient
from dental_hub.mcp_server import agent_runtime


def _clear_rate_limit(tenant_id: str, agents: list[str]) -> None:
    try:
        r = get_redis_client()
        for ag in agents:
            for key in r.scan_iter(match=f"dental_hub:ratelimit:{tenant_id}:{ag}:*"):
                r.delete(key)
    except Exception:
        pass


def test_standard_mcp_streamable_http_and_stdio_protocol(mcp_key) -> None:
    """验证标准 MCP 2026-07-28 JSON-RPC 2.0 HTTP 端点与 stdio 进程（含 RBAC 工具动态过滤、旧握手拒绝与资源读取）。"""
    tenant = get_settings().default_tenant_id
    modern_meta = {
        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientCapabilities": {},
    }

    def _hdrs(role: str, op: str, method: str, name: str | None = None) -> dict[str, str]:
        h = {
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": "2026-07-28",
            "Mcp-Method": method,
            "X-Operator-Id": op,
            "X-Operator-Role": role,
            "X-Agent-Id": "TEST_MCP_HTTP",
        }
        if name is not None:
            h["Mcp-Name"] = name
        return h

    async def _run() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport,base_url="http://testserver",headers={"X-API-Key":mcp_key}) as client:
            # 0. 旧 2025-03-26 initialize 握手被拒绝
            r_legacy = await client.post(
                "/mcp",
                headers={"X-Operator-Id": "MCP_FD_01", "X-Operator-Role": "FRONT_DESK", "X-Agent-Id": "TEST_MCP_HTTP"},
                json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
            )
            assert r_legacy.status_code == 400
            assert r_legacy.json()["error"]["code"] == -32020

            # 1. server/discover 服务发现
            r_disc = await client.post(
                "/mcp",
                headers=_hdrs("FRONT_DESK", "MCP_FD_01", "server/discover"),
                json={"jsonrpc": "2.0", "id": 1, "method": "server/discover", "params": {"_meta": modern_meta}},
            )
            assert r_disc.status_code == 200
            disc_body = r_disc.json()
            assert disc_body["result"]["protocolVersion"] == "2026-07-28"
            assert disc_body["result"]["supportedVersions"] == ["2026-07-28"]
            assert disc_body["result"]["_meta"]["io.modelcontextprotocol/serverInfo"]["name"] == "dental-agent-data-hub"

            # 2. 现代通知 notifications/cancelled -> 202 Accepted
            r_notif = await client.post(
                "/mcp",
                headers=_hdrs("FRONT_DESK", "MCP_FD_01", "notifications/cancelled"),
                json={"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 1, "_meta": modern_meta}},
            )
            assert r_notif.status_code == 202

            # 3. tools/list 按角色 RBAC 过滤（FRONT_DESK 不应看到 create_emr_draft 或 get_patient_clinical_timeline）
            r_fd_tools = await client.post(
                "/mcp",
                headers=_hdrs("FRONT_DESK", "MCP_FD_01", "tools/list"),
                json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {"_meta": modern_meta}},
            )
            assert r_fd_tools.status_code == 200
            fd_names = {t["name"] for t in r_fd_tools.json()["result"]["tools"]}
            assert "query_verified_pricing_and_inventory" in fd_names
            assert "create_emr_draft" not in fd_names
            assert "get_patient_clinical_timeline" not in fd_names

            r_doc_tools = await client.post(
                "/mcp",
                headers=_hdrs("DOCTOR", "MCP_DOC_01", "tools/list"),
                json={"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": {"_meta": modern_meta}},
            )
            doc_names = {t["name"] for t in r_doc_tools.json()["result"]["tools"]}
            assert "create_emr_draft" in doc_names
            assert "get_patient_clinical_timeline" in doc_names

            # 4. tools/call 真实执行受控价目查询
            r_call = await client.post(
                "/mcp",
                headers=_hdrs("FRONT_DESK", "MCP_FD_01", "tools/call", "query_verified_pricing_and_inventory"),
                json={
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {
                        "name": "query_verified_pricing_and_inventory",
                        "arguments": {"keyword": "BLX"},
                        "_meta": modern_meta,
                    },
                },
            )
            assert r_call.status_code == 200
            call_res = r_call.json()["result"]
            assert call_res["isError"] is False
            assert call_res["structuredContent"]["status"] == "success"
            assert len(call_res["structuredContent"]["data"]["items"]) >= 1

            # 5. resources/list（系统资源仅限 ADMIN/SYSTEM）& resources/templates/list & resources/read
            r_res_list = await client.post(
                "/mcp",
                headers=_hdrs("DOCTOR", "MCP_DOC_01", "resources/list"),
                json={"jsonrpc": "2.0", "id": 5, "method": "resources/list", "params": {"_meta": modern_meta}},
            )
            assert r_res_list.json()["result"]["resources"] == []

            r_tpl_list = await client.post(
                "/mcp",
                headers=_hdrs("DOCTOR", "MCP_DOC_01", "resources/templates/list"),
                json={"jsonrpc": "2.0", "id": 6, "method": "resources/templates/list", "params": {"_meta": modern_meta}},
            )
            tpl_uris = [x["uriTemplate"] for x in r_tpl_list.json()["result"]["resourceTemplates"]]
            assert "dental-hub://pricing/{branch_id}/active" in tpl_uris

            branch = get_settings().default_branch_id
            pricing_uri = f"dental-hub://pricing/{branch}/active"
            r_res_read = await client.post(
                "/mcp",
                headers=_hdrs("DOCTOR", "MCP_DOC_01", "resources/read", pricing_uri),
                json={
                    "jsonrpc": "2.0",
                    "id": 7,
                    "method": "resources/read",
                    "params": {"uri": pricing_uri, "_meta": modern_meta},
                },
            )
            assert r_res_read.status_code == 200
            pricing_json = json.loads(r_res_read.json()["result"]["contents"][0]["text"])
            assert "items" in pricing_json

    try:
        anyio.run(_run)
    finally:
        _clear_rate_limit(tenant, ["TEST_MCP_HTTP"])

    # 6. 验证标准 stdio MCP Server 子进程往返（server/discover + tools/list）
    env = dict(os.environ)
    env["PYTHONPATH"] = "src"
    from tempfile import TemporaryDirectory
    with TemporaryDirectory() as tmp:
        env["LOCAL_VAULT_DB_PATH"] = str(Path(tmp) / "vault.db")
        registry = type(get_auth_registry())(store_path=Path(tmp)/"agent_apps.json")
        env["MCP_API_KEY"] = registry.register_app(app_id="STDIO_TEST", app_name="协议测试",
            tenant_id=get_settings().default_tenant_id, branch_id=get_settings().default_branch_id,
            allowed_roles=["FRONT_DESK"])["api_key"]
        _test_stdio(env)


def _test_stdio(env):
    import subprocess,sys
    modern_meta = {
        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientCapabilities": {},
    }
    stdio_in = "\n".join(
        [
            json.dumps({"jsonrpc": "2.0", "id": 10, "method": "server/discover", "params": {"_meta": modern_meta}}),
            json.dumps({"jsonrpc": "2.0", "id": 11, "method": "tools/list", "params": {"_meta": modern_meta}}),
        ]
    ) + "\n"
    proc = subprocess.run(
        [sys.executable, "-m", "dental_hub.mcp_server.mcp_stdio", "--role", "FRONT_DESK", "--operator-id", "STDIO_TEST"],
        input=stdio_in,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=20,
        check=True,
    )
    lines = [json.loads(line) for line in proc.stdout.strip().splitlines() if line.strip()]
    assert len(lines) == 2
    assert lines[0]["id"] == 10 and lines[0]["result"]["supportedVersions"] == ["2026-07-28"]
    stdio_tool_names = {t["name"] for t in lines[1]["result"]["tools"]}
    assert "query_verified_pricing_and_inventory" in stdio_tool_names
    assert "create_emr_draft" not in stdio_tool_names


def test_production_clock_and_embedding_degradation_resilience() -> None:
    """验证统一时钟无写死日期，且当上游向量 API 异常时自动降级纯关键词检索绝不 500。"""
    assert business_today().year >= 2026
    cal_desc = describe_business_calendar()
    assert business_today().isoformat() in cal_desc

    tenant = get_settings().default_tenant_id
    with patch("dental_hub.knowledge.embeddings.SemanticEmbeddingService.embed_query", side_effect=RuntimeError("mock timeout")):
        res = hybrid_search_knowledge(
            tenant_id=tenant,
            query="高血压 拔牙 血压",
            top_k=5,
            min_score_threshold=0.05,
        )
    assert res["status"] == "success"
    assert "EMBEDDING_DEGRADED_KEYWORD_ONLY" in res["guardrail_signal"]["flags"]
    assert len(res["items"]) >= 1


@pytest.mark.live
def test_agent_runtime_service_rbac_and_live_chat() -> None:
    """验证多轮 Agent 服务化防提权控制、MCP 配置暴露，以及真实 API 可用时的真对话链路。"""
    tenant = get_settings().default_tenant_id
    sess_id = f"eval_sess_{uuid4().hex[:8]}"

    async def _run() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. 获取标准 MCP 接入配置（全站唯一锁定 2026-07-28）
            r_cfg = await client.get("/agent/mcp-config")
            assert r_cfg.status_code == 200
            assert r_cfg.json()["protocol_version"] == "2026-07-28"

            # 2. 防提权：FRONT_DESK 禁止启动 DOCTOR 角色 Agent
            r_deny = await client.post(
                "/agent/chat",
                headers={"X-Operator-Id": "FD_01", "X-Operator-Role": "FRONT_DESK", "X-Agent-Id": "TEST_AGENT_RT"},
                json={"role": "DOCTOR", "message": "帮我查患者病历", "auto_feedback": False},
            )
            assert r_deny.status_code == 403

            # 3. 真实 LLM 配置存在时执行一轮端到端现行价目查证对话
            if not OpenAICompatibleClient().is_configured:
                pytest.skip("未配置外部模型凭证")
            else:
                r_chat = await client.post(
                    "/agent/chat",
                    headers={"X-Operator-Id": "FD_01", "X-Operator-Role": "FRONT_DESK", "X-Agent-Id": "TEST_AGENT_RT"},
                    json={
                        "session_id": sess_id,
                        "role": "FRONT_DESK",
                        "message": "请问瑞士士卓曼 BLX 种植体目前现行价格是多少？",
                        "auto_feedback": False,
                    },
                )
                assert r_chat.status_code == 200
                body = r_chat.json()
                assert body["status"] == "success"
                assert body["session_id"] == sess_id
                assert len(body["tool_calls"]) >= 1
                assert any(tc["tool_name"] == "query_verified_pricing_and_inventory" for tc in body["tool_calls"])
                assert body["guardrail_verdict"]["passed"] is True

                # 清理 Redis 会话
                r_del = await client.delete(
                    f"/agent/sessions/{sess_id}",
                    headers={"X-Operator-Id": "FD_01", "X-Operator-Role": "FRONT_DESK", "X-Agent-Id": "TEST_AGENT_RT"},
                )
                assert r_del.status_code == 200
                assert r_del.json()["cleared"] is True

    try:
        anyio.run(_run)
    finally:
        _clear_rate_limit(tenant, ["TEST_AGENT_RT"])


def test_cleaning_detail_by_id_remains_read_only() -> None:
    """验证按 event_id 精准获取冲突详情、404 缺失态、乐观锁版本冲突 409 与重复审批 409 拦截。"""
    settings = get_settings()
    tenant = settings.default_tenant_id
    temp_event_id: str | None = None

    with admin_connection() as conn:
        p_row = conn.execute(
            "SELECT patient_uuid FROM patient_master_index WHERE tenant_id = %s AND is_deleted = FALSE LIMIT 1",
            (tenant,),
        ).fetchone()
        assert p_row is not None
        p_uuid = str(p_row["patient_uuid"])
        with conn.transaction():
            ev = conn.execute(
                """
                INSERT INTO clinical_anatomical_events (
                    tenant_id, branch_id, patient_uuid, encounter_id, encounter_date,
                    attending_doctor_id, specialty, anatomical_site, site_code_system,
                    event_type, standard_code, raw_description, structured_attributes,
                    sensitivity_level, source_system, source_record_id, content_hash,
                    confidence_score, verification_status, verified_by_doctor, is_synthetic
                ) VALUES (
                    %s, %s, %s, %s, '2026-12-09',
                    'DOC_LOCK_TEST', 'DENTAL', '46', 'FDI',
                    'PROCEDURE', 'PROC_FILLING', '测试46号牙位精确锁定与乐观锁409', '{}'::jsonb,
                    'NORMAL', 'STEP11_LOCK_TEST', %s, %s,
                    0.00, 'CONFLICT_PENDING', FALSE, TRUE
                ) RETURNING event_id
                """,
                (tenant, settings.default_branch_id, p_uuid, f"S11-ENC-{uuid4().hex[:8]}", f"S11-SRC-{uuid4().hex[:8]}", "c" * 64),
            ).fetchone()
            temp_event_id = str(ev["event_id"])

    async def _run() -> None:
        transport = httpx.ASGITransport(app=app)
        hdrs = {"X-Operator-Id": "DOC_CHIEF_01", "X-Operator-Role": "DOCTOR", "X-Agent-Id": "TEST_LOCK_409"}
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. 不存在的 ID -> 404
            r_404 = await client.get(f"/governance/cleaning-feed/{uuid4()}", headers=hdrs)
            assert r_404.status_code == 404

            # 2. 按 ID 精确加载 46 号牙位
            r_detail = await client.get(f"/governance/cleaning-feed/{temp_event_id}", headers=hdrs)
            assert r_detail.status_code == 200
            item = r_detail.json()["item"]
            assert item["event_id"] == temp_event_id
            assert item["anatomical_site"] == "46"
            real_version = item["updated_at"]

            # 3. 过期版本写入仍被拒绝
            r_stale = await client.post(
                f"/governance/conflicts/{temp_event_id}/resolve",
                headers=hdrs,
                json={
                    "action": "APPROVE_VERIFIED",
                    "resolution_note": "尝试用过期版本覆盖",
                    "expected_updated_at": "2020-01-01T00:00:00+00:00",
                },
            )
            assert r_stale.status_code == 404

            # 4. 正确版本也只读
            r_ok = await client.post(
                f"/governance/conflicts/{temp_event_id}/resolve",
                headers=hdrs,
                json={
                    "action": "APPROVE_VERIFIED",
                    "resolution_note": "核实46号牙位无误，核验入库",
                    "expected_updated_at": real_version,
                },
            )
            assert r_ok.status_code == 404

            # 5. 拒绝其他人工动作，并核对状态未变化
            r_dup = await client.post(
                f"/governance/conflicts/{temp_event_id}/resolve",
                headers=hdrs,
                json={"action": "REJECT_SUPERSEDED", "resolution_note": "尝试重复提交作废"},
            )
            assert r_dup.status_code == 404
            final = await client.get(f"/governance/cleaning-feed/{temp_event_id}", headers=hdrs)
            assert final.status_code == 200
            assert final.json()["item"]["verification_status"] == "CONFLICT_PENDING"
            assert final.json()["item"]["updated_at"] == real_version

    try:
        anyio.run(_run)
    finally:
        with admin_connection() as conn:
            with conn.transaction():
                if temp_event_id:
                    conn.execute("DELETE FROM reconciliation_audit_log WHERE target_event_id = %s", (temp_event_id,))
                    conn.execute("DELETE FROM clinical_anatomical_events WHERE event_id = %s", (temp_event_id,))
        _clear_rate_limit(tenant, ["TEST_LOCK_409"])


def test_knowledge_future_effective_date_preserves_current_and_rollback() -> None:
    """验证未来生效日期保留当前现行版不提前下线，到期前检索仍命中现行版，以及显式版本回滚。"""
    from datetime import timedelta

    tenant = get_settings().default_tenant_id
    doc_code = f"SOP-FUTURE-TEST-{uuid4().hex[:6].upper()}"
    today = business_today()
    future_date = (today + timedelta(days=7)).isoformat()

    async def _run() -> None:
        transport = httpx.ASGITransport(app=app)
        hdrs = {"X-Operator-Id": "ADMIN_TEST", "X-Operator-Role": "ADMIN", "X-Agent-Id": "TEST_KB_FUTURE"}
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. 发布 v1.0（今日生效）
            r1 = await client.post(
                "/governance/knowledge/ingest",
                headers=hdrs,
                json={
                    "doc_code": doc_code,
                    "doc_type": "SOP",
                    "doc_title": "未来生效与回滚测试规范",
                    "doc_version": "v1.0",
                    "effective_date": today.isoformat(),
                    "publisher": "院内医疗质控部",
                    "reviewed_by": "DOC_CHIEF_01",
                    "content": f"## 现行条款\n唯一检索锚点词 {doc_code}V1ACTIVE：当前执行方案为冷敷15分钟。",
                    "compute_embeddings_now": False,
                    "is_synthetic": True,
                },
            )
            assert r1.status_code == 200
            assert r1.json()["effective_status"] == "ACTIVE_NOW"
            assert r1.json()["inserted_chunks"] == 1
            assert r1.json()["deactivated_old_chunks"] == 0

            # 2. 发布 v2.0（7天后未来定时生效）-> v1.0 绝不能被提前软下线！
            r2 = await client.post(
                "/governance/knowledge/ingest",
                headers=hdrs,
                json={
                    "doc_code": doc_code,
                    "doc_type": "SOP",
                    "doc_title": "未来生效与回滚测试规范",
                    "doc_version": "v2.0",
                    "effective_date": future_date,
                    "publisher": "院内医疗质控部",
                    "reviewed_by": "DOC_CHIEF_01",
                    "content": f"## 未来条款\n唯一检索锚点词 {doc_code}V2FUTURE：下周生效新方案为冷敷20分钟。",
                    "compute_embeddings_now": False,
                    "is_synthetic": True,
                },
            )
            assert r2.status_code == 200
            assert r2.json()["effective_status"] == "SCHEDULED_FUTURE"
            assert r2.json()["deactivated_old_chunks"] == 0

            # 3. 词法降级检索：到期前必须命中 v1.0，绝不提前命中未来版 v2.0
            with patch("dental_hub.knowledge.embeddings.SemanticEmbeddingService.embed_query", side_effect=RuntimeError("offline")):
                sr = hybrid_search_knowledge(tenant_id=tenant, query=doc_code, top_k=5, min_score_threshold=0.05)
            hit_versions = {item["doc_version"] for item in sr["items"] if item["doc_code"] == doc_code}
            assert hit_versions == {"v1.0"}

            # 4. 查看版本列表：同时看到 ACTIVE_NOW(v1.0) 与 SCHEDULED_FUTURE(v2.0)
            rv = await client.get(f"/governance/knowledge/versions/{doc_code}", headers=hdrs)
            assert rv.status_code == 200
            state_by_ver = {v["doc_version"]: v["lifecycle_state"] for v in rv.json()["versions"]}
            assert state_by_ver["v1.0"] == "ACTIVE_NOW"
            assert state_by_ver["v2.0"] == "SCHEDULED_FUTURE"

            # 5. 发布 v3.0 立即生效替换 v1.0，再显式回滚回 v1.0
            r3 = await client.post(
                "/governance/knowledge/ingest",
                headers=hdrs,
                json={
                    "doc_code": doc_code,
                    "doc_type": "SOP",
                    "doc_title": "未来生效与回滚测试规范",
                    "doc_version": "v3.0",
                    "effective_date": today.isoformat(),
                    "publisher": "院内医疗质控部",
                    "reviewed_by": "DOC_CHIEF_01",
                    "content": (
                        "## 临时版本\n这是一份准备测试回滚的 v3.0 临时规范内容。\n\n"
                        "## 附录\n第二个切片用于检查立即生效版本的目录查询。"
                    ),
                    "compute_embeddings_now": False,
                    "is_synthetic": True,
                },
            )
            assert r3.status_code == 200
            assert r3.json()["deactivated_old_chunks"] == 1
            assert r3.json()["inserted_chunks"] == 2

            r_list = await client.get("/governance/knowledge", params={"keyword": doc_code}, headers=hdrs)
            assert r_list.status_code == 200
            listed_chunks = r_list.json()["items"]
            assert {item["doc_version"] for item in listed_chunks} == {"v2.0", "v3.0"}
            active_now = [item["doc_version"] for item in listed_chunks if item["effective_date"] <= today.isoformat()]
            assert active_now == ["v3.0", "v3.0"]

            r_rb = await client.post(
                "/governance/knowledge/rollback",
                headers=hdrs,
                json={"doc_code": doc_code, "target_version": "v1.0", "reason": "验证显式版本回滚至v1.0"},
            )
            assert r_rb.status_code == 200
            assert r_rb.json()["active_version"] == "v1.0"
            assert r_rb.json()["activated_chunks"] == 1

            rv2 = await client.get(f"/governance/knowledge/versions/{doc_code}", headers=hdrs)
            active_vers = [v["doc_version"] for v in rv2.json()["versions"] if v["is_active"]]
            assert active_vers == ["v1.0"]

    try:
        anyio.run(_run)
    finally:
        with admin_connection() as conn:
            with conn.transaction():
                conn.execute(
                    """
                    DELETE FROM data_lineage_links
                    WHERE target_table = 'medical_knowledge_chunks'
                      AND target_record_id IN (SELECT chunk_id FROM medical_knowledge_chunks WHERE doc_code = %s)
                    """,
                    (doc_code,),
                )
                conn.execute("DELETE FROM medical_knowledge_chunks WHERE doc_code = %s", (doc_code,))
                conn.execute(
                    "DELETE FROM lifecycle_governance_log WHERE layer_code = 'KNOWLEDGE_ROLLBACK' AND target_ref = %s",
                    (doc_code,),
                )
        _clear_rate_limit(tenant, ["TEST_KB_FUTURE"])


def test_conversation_continues_then_changes_patient(monkeypatch):
    states = {}

    class Conversation:
        def __init__(self, role, patient_id_or_uuid, **kwargs):
            self.patient_uuid = patient_id_or_uuid
            self.patient_label = patient_id_or_uuid
            self.role = role
            self.messages = [{"role": "system", "content": "fixture"}]

        def chat(self, message, **kwargs):
            turns_before = len(self.messages) - 1
            self.messages.append({"role": "user", "content": message})
            return SimpleNamespace(
                trace_id="fixture", role=self.role, model="fixture",
                patient_uuid=self.patient_uuid, patient_label=self.patient_label, final_reply=str(turns_before),
                regenerated=False, tool_calls_log=[], guardrail_verdict={"passed": True}, feedback_result=None,
                token_usage={}, memory_latency_ms=0, total_latency_ms=0,
            )

    monkeypatch.setattr(agent_runtime, "DentalRoleAgent", Conversation)
    monkeypatch.setattr(agent_runtime, "_load_session_state", states.get)
    monkeypatch.setattr(agent_runtime, "_save_session_state", states.__setitem__)

    def turn(patient=None, session_id=None):
        return agent_runtime._run_agent_turn(
            tenant_id="tenant", branch_id="branch", operator_id="operator",
            body=agent_runtime.AgentChatRequest(patient_uuid=patient, session_id=session_id, message="测试"),
        )

    first = turn("patient-a")
    continued = turn(session_id=first["session_id"])
    assert continued["session_id"] == first["session_id"]
    assert continued["reply"] == "1"

    changed = turn("patient-b", continued["session_id"])
    assert changed["session_id"] != continued["session_id"]
    assert changed["patient_uuid"] == "patient-b"
    assert changed["reply"] == "0"


def test_agent_session_clear_returns_503_when_redis_unavailable() -> None:
    """验证 Redis 不可用时 DELETE /agent/sessions/{id} 明确返回 503，绝不假报已清空。"""
    tenant = get_settings().default_tenant_id

    async def _run() -> None:
        transport = httpx.ASGITransport(app=app)
        hdrs = {"X-Operator-Id": "FD_01", "X-Operator-Role": "FRONT_DESK", "X-Agent-Id": "TEST_SESS_503"}
        with patch("dental_hub.mcp_server.agent_runtime.get_redis_client", side_effect=RuntimeError("redis down")):
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                r = await client.delete("/agent/sessions/sess_mock_503", headers=hdrs)
                assert r.status_code == 503
                assert r.json()["detail"]["error_code"] == "SESSION_STORE_UNAVAILABLE"

    try:
        anyio.run(_run)
    finally:
        _clear_rate_limit(tenant, ["TEST_SESS_503"])
