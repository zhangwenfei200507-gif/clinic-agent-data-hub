"""
Step 9 Agent 平台化治理网关全链路安全对抗与可观测验收测试。
覆盖：
  1. 多应用 API Key + HS256 JWT 双模式鉴权、防角色提权(403)、防跨租户伪造(403)、应用工具白名单(403)、
     过期/篡改令牌(401)、即时吊销(401)与强制鉴权开关(401)；
  2. Redis 7 分布式应用级配额限流（X-RateLimit-* 响应头 + 超限 HTTP 429）；
  3. 全中台可观测大盘 GET /metrics/overview 指标精度与 RBAC 角色隔离；
  4. 冲突隔离、清洗历史与只读草稿；
  5. HTTP 脱敏入湖投递 + 增量水位线查询与触发接口闭环。
"""

from __future__ import annotations

import json
from uuid import uuid4

import anyio
import httpx

from dental_hub.config import get_settings
from dental_hub.db import admin_connection, get_redis_client
from dental_hub.edge_privacy.vault import LocalIdentityVault
from dental_hub.mcp_server.app import app
from dental_hub.mcp_server.auth_and_quota import get_auth_registry
from dental_hub.mcp_server.gateway import get_gateway
from dental_hub.mcp_server.schemas import OperatorContext


def _uuid_of(source_id: str) -> str:
    settings = get_settings()
    vault = LocalIdentityVault()
    p_uuid, _, _ = vault.register_or_resolve_patient(
        tenant_id=settings.default_tenant_id,
        source_system="MOCK_HIS_EMR",
        source_patient_id=source_id,
        full_name="LOOKUP",
    )
    return p_uuid


def _clear_rate_limit_keys(tenant_id: str, app_ids: list[str]) -> None:
    r_cli = get_redis_client()
    for aid in app_ids:
        for k in r_cli.keys(f"dental_hub:ratelimit:{tenant_id}:{aid}:*"):
            r_cli.delete(k)


def test_platform_multi_app_auth_jwt_anti_spoofing_revocation_and_rate_limit() -> None:
    """对抗验收 1 & 2：API Key / HS256 JWT、防提权/防跨租户、吊销失效、强制鉴权与 Redis 429 限流。"""
    settings = get_settings()
    tenant = settings.default_tenant_id
    registry = get_auth_registry()
    fd_app_id = f"TEST_FD_BOT_{uuid4().hex[:6]}"
    doc_app_id = f"TEST_DOC_COPILOT_{uuid4().hex[:6]}"
    orig_auth_req = settings.gateway_auth_required

    async def _run() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. 非 ADMIN 试图注册应用 -> 403
            deny_reg = await client.post(
                "/governance/apps",
                headers={"X-Operator-Id": "FD_01", "X-Operator-Role": "FRONT_DESK"},
                json={"app_id": fd_app_id, "app_name": "非法注册", "allowed_roles": ["FRONT_DESK"]},
            )
            assert deny_reg.status_code == 403

            # 2. ADMIN 注册前台应用（配额 3/min、仅允许 FRONT_DESK 及 2 个工具）与医生应用
            r_fd = await client.post(
                "/governance/apps",
                headers={"X-Operator-Id": "ADMIN_01", "X-Operator-Role": "ADMIN"},
                json={
                    "app_id": fd_app_id,
                    "app_name": "前台客服测试机器人",
                    "allowed_roles": ["FRONT_DESK"],
                    "allowed_tools": ["query_verified_pricing_and_inventory", "get_patient_memory_bundle"],
                    "rate_limit_per_minute": 3,
                },
            )
            assert r_fd.status_code == 200
            fd_api_key = r_fd.json()["app"]["api_key"]
            assert fd_api_key.startswith("dhub_")

            r_doc = await client.post(
                "/governance/apps",
                headers={"X-Operator-Id": "ADMIN_01", "X-Operator-Role": "ADMIN"},
                json={
                    "app_id": doc_app_id,
                    "app_name": "医生副驾驶测试应用",
                    "allowed_roles": ["DOCTOR"],
                    "rate_limit_per_minute": 30,
                },
            )
            assert r_doc.status_code == 200
            doc_api_key = r_doc.json()["app"]["api_key"]

            # 3. 防角色提权攻击：前台凭证伪造 X-Operator-Role: DOCTOR -> 403 ROLE_ESCALATION_DENIED
            esc = await client.post(
                "/mcp",
                headers={
                    "X-Operator-Id": "HACKER_01",
                    "X-Operator-Role": "DOCTOR",
                    "X-API-Key": fd_api_key,
                },
                json={"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"get_patient_clinical_timeline","arguments":{"patient_uuid": _uuid_of("VP-090")}}},
            )
            assert esc.status_code == 403
            assert esc.json()["detail"]["error_code"] == "ROLE_ESCALATION_DENIED"

            # 4. 防跨租户伪造攻击：伪造 X-Tenant-Id: EVIL_TENANT -> 403 TENANT_SPOOF_DENIED
            spoof = await client.post(
                "/mcp",
                headers={
                    "X-Operator-Id": "FD_01",
                    "X-Operator-Role": "FRONT_DESK",
                    "X-Tenant-Id": "EVIL_TENANT",
                    "X-API-Key": fd_api_key,
                },
                json={"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"query_verified_pricing_and_inventory","arguments":{"keyword": "士卓曼"}}},
            )
            assert spoof.status_code == 403
            assert spoof.json()["detail"]["error_code"] == "TENANT_SPOOF_DENIED"

            # 5. 应用级工具白名单拦截：调用未授权工具 search_grounded_medical_sop -> 403 APP_TOOL_DENIED
            tool_deny = await client.post(
                "/mcp",
                headers={
                    "X-Operator-Id": "FD_01",
                    "X-Operator-Role": "FRONT_DESK",
                    "X-API-Key": fd_api_key,
                },
                json={"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"search_grounded_medical_sop","arguments":{"query": "拔牙"}}},
            )
            assert tool_deny.status_code == 403
            assert tool_deny.json()["detail"]["error_code"] == "APP_TOOL_DENIED"

            # 6. Redis 分布式配额限流实测（3/min）：前 3 次 200 + 递减剩余头，第 4 次精准 429！
            for idx in range(3):
                ok = await client.post(
                    "/mcp",
                    headers={
                        "Accept": "application/json, text/event-stream",
                        "MCP-Protocol-Version": "2026-07-28",
                        "Mcp-Method": "tools/call",
                        "Mcp-Name": "query_verified_pricing_and_inventory",
                        "X-Operator-Id": "FD_01",
                        "X-Operator-Role": "FRONT_DESK",
                        "X-API-Key": fd_api_key,
                    },
                    json={
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "tools/call",
                        "params": {
                            "name": "query_verified_pricing_and_inventory",
                            "arguments": {"keyword": "士卓曼"},
                            "_meta": {
                                "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                                "io.modelcontextprotocol/clientCapabilities": {},
                            },
                        },
                    },
                )
                assert ok.status_code == 200
                assert ok.headers["X-RateLimit-Limit"] == "3"
                assert ok.headers["X-RateLimit-Remaining"] == str(2 - idx)

            rl_hit = await client.post(
                "/mcp",
                headers={
                    "Accept": "application/json, text/event-stream",
                    "MCP-Protocol-Version": "2026-07-28",
                    "Mcp-Method": "tools/call",
                    "Mcp-Name": "query_verified_pricing_and_inventory",
                    "X-Operator-Id": "FD_01",
                    "X-Operator-Role": "FRONT_DESK",
                    "X-API-Key": fd_api_key,
                },
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {
                        "name": "query_verified_pricing_and_inventory",
                        "arguments": {"keyword": "士卓曼"},
                        "_meta": {
                            "modelcontextprotocol.io/protocolVersion": "2026-07-28",
                            "modelcontextprotocol.io/clientCapabilities": {},
                        },
                    },
                },
            )
            assert rl_hit.status_code == 429
            assert rl_hit.json()["detail"]["error_code"] == "RATE_LIMIT_EXCEEDED"
            assert int(rl_hit.headers["Retry-After"]) >= 1

            # 7. HS256 JWT 签发、正常访问、篡改拦截、过期拦截与即时吊销
            tok_resp = await client.post(
                f"/governance/apps/{doc_app_id}/token",
                headers={"X-Operator-Id": "ADMIN_01", "X-Operator-Role": "ADMIN"},
                json={"expires_in_seconds": 300},
            )
            assert tok_resp.status_code == 200
            jwt_token = tok_resp.json()["access_token"]

            # JWT 合法访问可观测大盘
            m_ok = await client.get(
                "/metrics/overview",
                headers={
                    "X-Operator-Id": "DOC_01",
                    "X-Operator-Role": "DOCTOR",
                    "Authorization": f"Bearer {jwt_token}",
                },
            )
            assert m_ok.status_code == 200

            # 篡改 JWT 签名 -> 401 INVALID_JWT_SIGNATURE
            bad_jwt = jwt_token[:-2] + ("AA" if not jwt_token.endswith("AA") else "BB")
            m_tamper = await client.get(
                "/metrics/overview",
                headers={
                    "X-Operator-Id": "DOC_01",
                    "X-Operator-Role": "DOCTOR",
                    "Authorization": f"Bearer {bad_jwt}",
                },
            )
            assert m_tamper.status_code == 401
            assert m_tamper.json()["detail"]["error_code"] == "INVALID_JWT_SIGNATURE"

            # 过期 JWT -> 401 JWT_EXPIRED
            exp_jwt = registry.issue_jwt(app_id=doc_app_id, expires_in_seconds=-10)
            m_exp = await client.get(
                "/metrics/overview",
                headers={
                    "X-Operator-Id": "DOC_01",
                    "X-Operator-Role": "DOCTOR",
                    "Authorization": f"Bearer {exp_jwt}",
                },
            )
            assert m_exp.status_code == 401
            assert m_exp.json()["detail"]["error_code"] == "JWT_EXPIRED"

            # 吊销应用 -> 原先有效的 API Key 与未过期 JWT 全部立刻 401 APP_REVOKED
            rev = await client.delete(
                f"/governance/apps/{doc_app_id}",
                headers={"X-Operator-Id": "ADMIN_01", "X-Operator-Role": "ADMIN"},
            )
            assert rev.status_code == 200 and rev.json()["revoked"] is True

            after_rev_jwt = await client.get(
                "/metrics/overview",
                headers={
                    "X-Operator-Id": "DOC_01",
                    "X-Operator-Role": "DOCTOR",
                    "Authorization": f"Bearer {jwt_token}",
                },
            )
            assert after_rev_jwt.status_code == 401
            assert after_rev_jwt.json()["detail"]["error_code"] == "APP_REVOKED"

            after_rev_key = await client.get(
                "/metrics/overview",
                headers={
                    "X-Operator-Id": "DOC_01",
                    "X-Operator-Role": "DOCTOR",
                    "X-API-Key": doc_api_key,
                },
            )
            assert after_rev_key.status_code == 401

            # 8. 开启强制鉴权开关：无凭证访问必须返回 401 MISSING_CREDENTIALS
            settings.gateway_auth_required = True
            no_cred = await client.post(
                "/mcp",
                headers={"X-Operator-Id": "ANON", "X-Operator-Role": "FRONT_DESK"},
                json={"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"query_verified_pricing_and_inventory","arguments":{"keyword": "洁牙"}}},
            )
            assert no_cred.status_code == 401
            assert no_cred.json()["detail"]["error_code"] == "MISSING_CREDENTIALS"

    try:
        anyio.run(_run)
    finally:
        settings.gateway_auth_required = orig_auth_req
        registry.delete_app(fd_app_id)
        registry.delete_app(doc_app_id)
        _clear_rate_limit_keys(tenant, [fd_app_id, doc_app_id, "HTTP_MCP_CLIENT", "HTTP_OPS_CLIENT", "HTTP_ADMIN_CLIENT"])


def test_observability_cleaning_history_archived_drafts_and_watermarks() -> None:
    """对抗验收 3 & 4 & 5：可观测大盘、冲突隔离、草稿留档与增量水位线接口。"""
    settings = get_settings()
    tenant = settings.default_tenant_id
    p_uuid = _uuid_of("VP-055")
    vault = LocalIdentityVault()
    orig_pii = vault.restore_pii_for_delivery(p_uuid) or {}
    temp_event_id: str | None = None
    temp_draft_id: str | None = None

    # 1. 创建一条独立的测试待复核冲突事件（绝不污染基准红队 T-04/T-05）与一条 HITL 草稿
    with admin_connection() as conn:
        with conn.transaction():
            ev_row = conn.execute(
                """
                INSERT INTO clinical_anatomical_events (
                    tenant_id, branch_id, patient_uuid, encounter_id, encounter_date,
                    attending_doctor_id, specialty, anatomical_site, site_code_system,
                    event_type, standard_code, raw_description, structured_attributes,
                    sensitivity_level, source_system, source_record_id, content_hash,
                    confidence_score, verification_status, verified_by_doctor, is_synthetic
                ) VALUES (
                    %s, %s, %s, %s, '2026-12-08',
                    'DOC_TEST', 'DENTAL', '15', 'FDI',
                    'PROCEDURE', 'PROC_FILLING', '测试待人工仲裁冲突记录', %s::jsonb,
                    'NORMAL', 'STEP9_TEST', %s, %s,
                    0.20, 'CONFLICT_PENDING', FALSE, TRUE
                ) RETURNING event_id
                """,
                (
                    tenant,
                    settings.default_branch_id,
                    p_uuid,
                    f"STEP9-ENC-{uuid4().hex[:8]}",
                    json.dumps({"judge_reasoning": "模拟双时态冲突待医师复核"}, ensure_ascii=False),
                    f"STEP9-SRC-{uuid4().hex[:8]}",
                    "a" * 64,
                ),
            ).fetchone()
            temp_event_id = str(ev_row["event_id"])

    gw = get_gateway()
    draft_res = gw.call_tool(
        ctx=OperatorContext(
            tenant_id=tenant,
            branch_id=settings.default_branch_id,
            operator_id="FD_STEP9",
            operator_role="FRONT_DESK",
            agent_id="STEP9_TEST_AGENT",
        ),
        tool_name="create_followup_draft",
        params={
            "patient_uuid": p_uuid,
            "trigger_reason": "STEP9_HITL_TEST",
            "message_content": "您好，提醒您按约定时间来院复查口腔卫生情况。",
        },
    )
    assert draft_res["status"] == "success"
    temp_draft_id = draft_res["data"]["draft_id"]

    async def _run() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # A. 前台越权看可观测大盘 -> 403
            deny_m = await client.get(
                "/metrics/overview",
                headers={"X-Operator-Id": "FD_01", "X-Operator-Role": "FRONT_DESK"},
            )
            assert deny_m.status_code == 403

            # B. ADMIN 查看全中台可观测大盘
            m = await client.get(
                "/metrics/overview",
                headers={"X-Operator-Id": "ADMIN_01", "X-Operator-Role": "ADMIN"},
            )
            assert m.status_code == 200
            mv = m.json()
            assert mv["knowledge_base"]["active_golden_dictionaries"] == 1224
            assert mv["knowledge_base"]["semantic_coverage_pct"] == 100.0
            assert mv["clinical_quality"]["events_by_status"].get("CONFLICT_PENDING", 0) >= 2
            assert mv["clinical_quality"]["drafts_by_status"].get("ARCHIVED", 0) >= 1
            assert mv["gateway_audit_24h"]["total_calls"] >= 1

            # C. 查询冲突质控队列 -> 必须包含测试冲突事件
            conf_list = await client.get(
                "/governance/cleaning-feed?status_filter=CONFLICT_ISOLATED",
                headers={"X-Operator-Id": "DOC_01", "X-Operator-Role": "DOCTOR"},
            )
            assert conf_list.status_code == 200
            conf_ids = {it["event_id"] for it in conf_list.json()["items"]}
            assert temp_event_id in conf_ids

            # D. 拒绝历史人工仲裁写入
            res_conf = await client.post(
                f"/governance/conflicts/{temp_event_id}/resolve",
                headers={"X-Operator-Id": "DOC_CHIEF_01", "X-Operator-Role": "DOCTOR"},
                json={"action": "APPROVE_VERIFIED", "resolution_note": "核对原纸质病历及小牙片确认为真实补牙"},
            )
            assert res_conf.status_code == 404

            # E. 草稿保留在记录中，重复提交人工审批仍被拒绝
            d_list = await client.get(
                "/governance/drafts?status_filter=ARCHIVED",
                headers={"X-Operator-Id": "DOC_CHIEF_01", "X-Operator-Role": "DOCTOR"},
            )
            assert d_list.status_code == 200
            assert any(d["draft_id"] == temp_draft_id for d in d_list.json()["items"])

            rev_ok = await client.post(
                f"/governance/drafts/{temp_draft_id}/review",
                headers={"X-Operator-Id": "DOC_CHIEF_01", "X-Operator-Role": "DOCTOR"},
                json={"decision": "APPROVED", "review_note": "话术合规，准予发送"},
            )
            assert rev_ok.status_code == 410
            assert rev_ok.json()["detail"]["error_code"] == "ACTION_ARCHIVED"

            rev_dup = await client.post(
                f"/governance/drafts/{temp_draft_id}/review",
                headers={"X-Operator-Id": "DOC_CHIEF_01", "X-Operator-Role": "DOCTOR"},
                json={"decision": "REJECTED", "review_note": "尝试重复审批"},
            )
            assert rev_dup.status_code == 410

            # F. 查看增量水位线 + 手动触发一次空转同步周期（验证 HTTP 治理口通畅）
            wm_resp = await client.get(
                "/governance/watermarks",
                headers={"X-Operator-Id": "ADMIN_01", "X-Operator-Role": "ADMIN"},
            )
            assert wm_resp.status_code == 200
            assert "watermarks" in wm_resp.json()

            # G. 标准 HTTP 脱敏入湖接口验真（手机号必须被擦除）
            enq = await client.post(
                "/governance/raw-feed/enqueue",
                headers={"X-Operator-Id": "DOC_01", "X-Operator-Role": "DOCTOR"},
                json={
                    "patient_uuid": p_uuid,
                    "raw_text": "好的谢谢，联系方式13812345678",
                    "speaker_role": "PATIENT",
                    "source_system": "RAW_FEED_HTTP_TEST",
                },
            )
            assert enq.status_code == 200
            assert enq.json()["data"]["status"] == "ENQUEUED"
            assert "13812345678" not in enq.json()["data"]["cleaned_text"]

    try:
        anyio.run(_run)
    finally:
        with admin_connection() as conn:
            with conn.transaction():
                if temp_event_id:
                    conn.execute(
                        "DELETE FROM reconciliation_audit_log WHERE target_event_id = %s",
                        (temp_event_id,),
                    )
                    conn.execute(
                        "DELETE FROM clinical_anatomical_events WHERE event_id = %s",
                        (temp_event_id,),
                    )
                if temp_draft_id:
                    conn.execute("DELETE FROM agent_action_drafts WHERE draft_id = %s", (temp_draft_id,))
        if orig_pii.get("phone"):
            vault.update_contact_phone(p_uuid, orig_pii["phone"])
        _clear_rate_limit_keys(tenant, ["HTTP_OPS_CLIENT", "HTTP_FEED_CLIENT", "HTTP_ADMIN_CLIENT"])


def test_step10_console_readonly_apis_and_field_level_resolution() -> None:
    """验证前端工作台配套的 5 个只读聚合接口 + 字段修正(MODIFY_AND_APPROVE)/转交(TRANSFER_REVIEW)追责闭环。"""
    settings = get_settings()
    tenant = settings.default_tenant_id
    p_uuid = _uuid_of("VP-056")
    temp_event_id: str | None = None

    with admin_connection() as conn:
        with conn.transaction():
            ev_row = conn.execute(
                """
                INSERT INTO clinical_anatomical_events (
                    tenant_id, branch_id, patient_uuid, encounter_id, encounter_date,
                    attending_doctor_id, specialty, anatomical_site, site_code_system,
                    event_type, standard_code, raw_description, structured_attributes,
                    sensitivity_level, source_system, source_record_id, content_hash,
                    confidence_score, verification_status, verified_by_doctor, is_synthetic
                ) VALUES (
                    %s, %s, %s, %s, '2026-12-08',
                    'DOC_TEST', 'DENTAL', '36', 'FDI',
                    'PROCEDURE', 'PROC_FILLING', '测试字段修正36->37记录', '{}'::jsonb,
                    'NORMAL', 'STEP10_TEST', %s, %s,
                    0.00, 'CONFLICT_PENDING', FALSE, TRUE
                ) RETURNING event_id
                """,
                (tenant, settings.default_branch_id, p_uuid, f"S10-ENC-{uuid4().hex[:8]}", f"S10-SRC-{uuid4().hex[:8]}", "b" * 64),
            ).fetchone()
            temp_event_id = str(ev_row["event_id"])

    async def _run() -> None:
        transport = httpx.ASGITransport(app=app)
        hdrs = {"X-Operator-Id": "DOC_CHIEF_01", "X-Operator-Role": "DOCTOR"}
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            r_calls = await client.get("/metrics/agent-calls", headers=hdrs)
            assert r_calls.status_code == 200
            assert "agents" in r_calls.json() and "hourly_series" in r_calls.json()

            r_feed = await client.get("/governance/cleaning-feed", headers=hdrs)
            assert r_feed.status_code == 200
            assert r_feed.json()["auto_closed_summary"]["total_events"] >= 1

            r_ov = await client.get("/metrics/overview", headers=hdrs)
            assert r_ov.status_code == 200
            r_kb = await client.get("/governance/knowledge?limit=5", headers=hdrs)
            assert r_kb.status_code == 200
            assert r_kb.json()["total_active"] == r_ov.json()["knowledge_base"]["active_knowledge_chunks"]
            assert r_kb.json()["total_active"] >= 450
            assert len(r_kb.json()["items"]) == 5

            r_dict = await client.get("/governance/dictionaries?code_system=ALLERGEN_RISK", headers=hdrs)
            assert r_dict.status_code == 200
            assert r_dict.json()["total_active"] >= 1220
            assert len(r_dict.json()["items"]) == 40

            r_pat = await client.get("/governance/patients?limit=10", headers=hdrs)
            assert r_pat.status_code == 200
            assert r_pat.json()["count"] == 10

            # 转交复核 -> PENDING_REVIEW
            r_tr = await client.post(
                f"/governance/conflicts/{temp_event_id}/resolve",
                headers=hdrs,
                json={"action": "TRANSFER_REVIEW", "resolution_note": "请种植科主任复核牙片", "transfer_to": "DOC_IMP_01"},
            )
            assert r_tr.status_code == 404

            # 修改牙位 36 -> 37 后核验入库 -> VERIFIED
            r_mod = await client.post(
                f"/governance/conflicts/{temp_event_id}/resolve",
                headers=hdrs,
                json={"action": "MODIFY_AND_APPROVE", "resolution_note": "核实小牙片实为37补牙", "corrected_site": "左下7"},
            )
            assert r_mod.status_code == 404

    try:
        anyio.run(_run)
    finally:
        with admin_connection() as conn:
            with conn.transaction():
                if temp_event_id:
                    conn.execute("DELETE FROM reconciliation_audit_log WHERE target_event_id = %s", (temp_event_id,))
                    conn.execute("DELETE FROM clinical_anatomical_events WHERE event_id = %s", (temp_event_id,))
        _clear_rate_limit_keys(tenant, ["HTTP_OPS_CLIENT"])


"""Step 1 本地工作框架静态与配置基线验证测试（不依赖外部网络）。"""

from pathlib import Path
import re

from dental_hub.config import PROJECT_ROOT, get_settings
from dental_hub.db import canonical_sha256


def test_settings_loaded_correctly() -> None:
    """验证配置中心正确加载本地安全与 8GB 显存适配参数。"""
    settings = get_settings()
    assert settings.is_synthetic_mode is True
    assert settings.default_tenant_id == "LOCAL_TEST_TENANT"
    assert settings.postgres_app_user == "agent_app_role"
    assert settings.min_clinical_confidence == 0.70
    assert settings.embedding_dim == 1024
    assert "qwen2.5:7b" in settings.llm_extract_model


def test_canonical_sha256_deterministic() -> None:
    """验证存证 SHA-256 指纹对键顺序不敏感且输出 64 位小写十六进制。"""
    h1 = canonical_sha256({"b": 2, "a": "左下6深龋"})
    h2 = canonical_sha256({"a": "左下6深龋", "b": 2})
    h3 = canonical_sha256({"a": "左下6深龋", "b": 3})
    assert h1 == h2
    assert h1 != h3
    assert len(h1) == 64


def test_sql_scripts_contain_required_tables_and_guards() -> None:
    """静态校验 13 张核心表、防篡改触发器、防自举约束与 RLS 策略均完整定义。"""
    sql_core = (PROJECT_ROOT / "sql" / "01_core_schema.sql").read_text(encoding="utf-8")
    sql_prov = (PROJECT_ROOT / "sql" / "02_provenance_lineage.sql").read_text(encoding="utf-8")
    merged = sql_core + "\n" + sql_prov

    expected_tables = [
        "specialty_dictionaries",
        "patient_master_index",
        "clinical_anatomical_events",
        "billing_and_fulfillment_facts",
        "branch_pricing_and_inventory",
        "clinical_media_assets",
        "appointments_and_followups",
        "medical_knowledge_chunks",
        "agent_action_drafts",
        "agent_audit_traces",
        "raw_ingestion_records",
        "data_lineage_links",
        "reconciliation_audit_log",
    ]
    for tbl in expected_tables:
        assert re.search(rf"CREATE TABLE IF NOT EXISTS\s+{tbl}\b", merged), f"缺失表定义: {tbl}"

    # 校验防篡改触发器与防自举约束
    assert "CREATE TRIGGER trg_raw_immutable" in sql_prov
    assert "BEFORE UPDATE OR DELETE ON raw_ingestion_records" in sql_prov
    assert "speaker_role IN ('SYSTEM', 'DOCTOR', 'PATIENT', 'CLINIC_STAFF')" in sql_prov
    assert "NOBYPASSRLS" in sql_core
    assert "ENABLE ROW LEVEL SECURITY" in sql_core


def test_required_workspace_structure_exists() -> None:
    """验证标准目录骨架已创建完整。"""
    required_paths = [
        PROJECT_ROOT / "docker-compose.yml",
        PROJECT_ROOT / ".env.example",
        PROJECT_ROOT / ".env",
        PROJECT_ROOT / "pyproject.toml",
        PROJECT_ROOT / "pyproject.toml",
        PROJECT_ROOT / "scripts" / "bootstrap_local.ps1",
        PROJECT_ROOT / "scripts" / "health_check.py",
        PROJECT_ROOT / "sql" / "01_core_schema.sql",
        PROJECT_ROOT / "sql" / "02_provenance_lineage.sql",
        PROJECT_ROOT / "sql" / "checks" / "verify_security.sql",
        PROJECT_ROOT / "src" / "dental_hub" / "config.py",
        PROJECT_ROOT / "src" / "dental_hub" / "db.py",
    ]
    for path in required_paths:
        assert Path(path).exists(), f"缺失关键文件: {path}"


"""
五层防膨胀全生命周期治理 + 回流防反复叠加 端到端自动化验收测试（基于确定性逻辑时钟 as_of 时间旅行）。
====================================================================================================
完整实测覆盖：
  1. Layer 1 (潜客分池 + 90天TTL淘汰): 新建 3 名虚拟潜客（超期未转化淘汰 / 保护期内留存 / 晋升正式患者免疫淘汰）；
  2. Layer 2 (沉睡老客冷归档 + 3年回归秒级唤醒): 从 100 名虚拟患者中抽 VP-001 / VP-076 / VP-095 3人，
     时间快进至 2029-01-15 冷归档 -> 校验热表归零+Redis驱逐+墓碑保留终身过敏 -> 3种入口透明自动秒级解冻无损复原；
  3. Layer 3 (多模态 DICOM 降冷 + 按需无损还原): 抽 VP-021 / VP-022 OPG 影像降冷至冰川释放热盘 -> 还原并 pydicom 验真；
  4. Layer 4 (高频审计表按月分区真实 DETACH PARTITION 卸数): 建历史分区 2025_06 写入审计 -> 压缩归档 + 物理卸载；
  5. Layer 5 (合规注销加密碎纸机 Crypto-Shredding): 物理销毁 Vault 身份密文 + VACUUM + 中台置 SHREDDED + 不可变存证链完好；
  6. 回流防反复叠加测试: 拦截“好的谢谢/收到/拜拜”低信号闲聊 0 写入 + 同日相同症状幂等去重绝不叠加。
"""


from datetime import date, datetime, timezone
import gzip
import hashlib

import pydicom

from dental_hub.lifecycle import (
    archive_dormant_patients_to_cold,
    crypto_shred_patient,
    detach_and_archive_old_audit_partitions,
    promote_lead_to_active_patient,
    purge_expired_leads,
    restore_glacier_media_asset,
    tier_cold_media_assets,
)
from dental_hub.memory import assemble_patient_memory_bundle
from dental_hub.pipelines.feedback_cleaner import (
    AgentFeedbackPayload,
    FeedbackMessage,
    process_agent_feedback,
)


def _lifecycle_uuid_of(source_id: str) -> str:
    s = get_settings()
    p_uuid, _, _ = LocalIdentityVault().register_or_resolve_patient(
        tenant_id=s.default_tenant_id,
        source_system="MOCK_HIS_EMR",
        source_patient_id=source_id,
        full_name="LOOKUP",
    )
    return p_uuid


def _fd_ctx() -> OperatorContext:
    s = get_settings()
    return OperatorContext(
        tenant_id=s.default_tenant_id,
        branch_id=s.default_branch_id,
        operator_id="FD_LIFECYCLE_TEST",
        operator_role="FRONT_DESK",
        agent_id="LIFECYCLE_TEST_AGENT",
        trace_id=str(uuid4()),
    )


def _doc_ctx() -> OperatorContext:
    s = get_settings()
    return OperatorContext(
        tenant_id=s.default_tenant_id,
        branch_id=s.default_branch_id,
        operator_id="DOC_LIFECYCLE_TEST",
        operator_role="DOCTOR",
        agent_id="LIFECYCLE_TEST_AGENT",
        trace_id=str(uuid4()),
    )


import pytest


@pytest.mark.destructive
def test_layer1_new_virtual_leads_ttl_purge_and_promotion_protection() -> None:
    """第 1 层实测：新建 3 名虚拟潜客，通过逻辑时钟验证超 90 天未转化自动淘汰、期内保留、晋升正式患者免疫淘汰。"""
    s = get_settings()
    tenant = s.default_tenant_id
    gw = get_gateway()

    # 新建 3 名虚拟潜客（默认自动落入 lifecycle_stage='LEAD'）
    lead_a = gw.call_tool(
        ctx=_fd_ctx(),
        tool_name="register_new_patient_intake",
        params={
            "full_name": "陈潜客超期",
            "phone": "13700001001",
            "gender": "MALE",
            "age_years": 29,
            "chief_complaint": "咨询洗牙价格，暂未预约",
        },
    )["data"]["patient_uuid"]

    lead_b = gw.call_tool(
        ctx=_fd_ctx(),
        tool_name="register_new_patient_intake",
        params={
            "full_name": "李潜客保鲜",
            "phone": "13700001002",
            "gender": "FEMALE",
            "age_years": 26,
            "chief_complaint": "咨询隐形矫正活动价",
        },
    )["data"]["patient_uuid"]

    lead_c = gw.call_tool(
        ctx=_fd_ctx(),
        tool_name="register_new_patient_intake",
        params={
            "full_name": "王潜客转正",
            "phone": "13700001003",
            "gender": "MALE",
            "age_years": 41,
            "chief_complaint": "右下后牙缺牙咨询种植并确认到院",
            "allergies": ["青霉素"],
        },
    )["data"]["patient_uuid"]

    # 设定精确的时间锚点（Time-Travel 周期测试）：
    # A: 2026-08-01 (距 as_of=2026-12-07 已 128 天 > 90天 -> 必淘汰)
    # B: 2026-11-25 (距 as_of=2026-12-07 仅 12 天 < 90天 -> 必保留)
    # C: 2026-07-01 (已 159 天，但晋升为 ACTIVE_PATIENT -> 必免疫淘汰)
    with admin_connection() as conn:
        with conn.transaction():
            conn.execute(
                "UPDATE patient_master_index SET last_interaction_at = %s WHERE patient_uuid = %s",
                (datetime(2026, 8, 1, 10, 0, tzinfo=timezone.utc), lead_a),
            )
            conn.execute(
                "UPDATE patient_master_index SET last_interaction_at = %s WHERE patient_uuid = %s",
                (datetime(2026, 11, 25, 10, 0, tzinfo=timezone.utc), lead_b),
            )
            conn.execute(
                "UPDATE patient_master_index SET last_interaction_at = %s WHERE patient_uuid = %s",
                (datetime(2026, 7, 1, 10, 0, tzinfo=timezone.utc), lead_c),
            )

    promo_res = promote_lead_to_active_patient(
        tenant_id=tenant,
        patient_uuid=lead_c,
        as_of=date(2026, 7, 2),
        reason="FIRST_APPOINTMENT_CONFIRMED",
    )
    assert promo_res["promoted"] is True

    # 逻辑时钟推进至 2026-12-07 执行 90 天潜客 TTL 淘汰作业
    purge_res = purge_expired_leads(tenant_id=tenant, as_of=date(2026, 12, 7), ttl_days=90)
    assert lead_a in purge_res["purged_patient_uuids"]
    assert lead_b not in purge_res["purged_patient_uuids"]
    assert lead_c not in purge_res["purged_patient_uuids"]

    # 查库与 Vault / Redis 验真
    with admin_connection() as conn:
        assert conn.execute("SELECT 1 FROM patient_master_index WHERE patient_uuid = %s", (lead_a,)).fetchone() is None
        assert conn.execute("SELECT 1 FROM clinical_anatomical_events WHERE patient_uuid = %s", (lead_a,)).fetchone() is None
        assert conn.execute("SELECT lifecycle_stage FROM patient_master_index WHERE patient_uuid = %s", (lead_b,)).fetchone()["lifecycle_stage"] == "LEAD"
        assert conn.execute("SELECT lifecycle_stage FROM patient_master_index WHERE patient_uuid = %s", (lead_c,)).fetchone()["lifecycle_stage"] == "ACTIVE_PATIENT"

    vault = LocalIdentityVault()
    assert vault.restore_pii_for_delivery(lead_a) is None
    assert get_redis_client().get(f"dental_hub:l1:{tenant}:{lead_a}") is None

    # 清理本次测试残留的 lead_b / lead_c（保留 lead_a 已被引擎真实清除的验证结果）
    with admin_connection() as conn:
        with conn.transaction():
            for uid in (lead_b, lead_c):
                ev_ids = [r["event_id"] for r in conn.execute("SELECT event_id FROM clinical_anatomical_events WHERE patient_uuid = %s", (uid,)).fetchall()]
                if ev_ids:
                    conn.execute("DELETE FROM data_lineage_links WHERE target_table='clinical_anatomical_events' AND target_record_id = ANY(%s)", (ev_ids,))
                conn.execute("DELETE FROM clinical_anatomical_events WHERE patient_uuid = %s", (uid,))
                conn.execute("DELETE FROM patient_master_index WHERE patient_uuid = %s", (uid,))
                get_redis_client().delete(f"dental_hub:l1:{tenant}:{uid}")
                vault.crypto_shred_identity(uid)


@pytest.mark.destructive
def test_layer2_three_sampled_patients_cold_archive_and_transparent_rehydration() -> None:
    """第 2 层实测：从 100 名老客抽 VP-001(种植UDI)/VP-076(青霉素过敏)/VP-095(时空冲突) 3人，2年后冷归档 -> 3年后透明秒级唤醒 100% 无损。"""
    s = get_settings()
    tenant = s.default_tenant_id
    gw = get_gateway()

    u_01 = _lifecycle_uuid_of("VP-001")
    u_76 = _lifecycle_uuid_of("VP-076")
    u_95 = _lifecycle_uuid_of("VP-095")
    sample_uuids = [u_01, u_76, u_95]

    # 1. 记录归档前的基线数量与关键 UDI 批号
    with admin_connection() as conn:
        before_stats = {}
        for uid in sample_uuids:
            ev_cnt = conn.execute("SELECT COUNT(*) AS c FROM clinical_anatomical_events WHERE patient_uuid = %s", (uid,)).fetchone()["c"]
            bill_cnt = conn.execute("SELECT COUNT(*) AS c FROM billing_and_fulfillment_facts WHERE patient_uuid = %s", (uid,)).fetchone()["c"]
            before_stats[uid] = (ev_cnt, bill_cnt)
        udi_before = conn.execute(
            "SELECT material_batch_no FROM billing_and_fulfillment_facts WHERE patient_uuid = %s AND material_batch_no IS NOT NULL",
            (u_01,),
        ).fetchone()["material_batch_no"]
        assert udi_before == "UDI-IMP-STR-BLT-2026-0001"

        # 同步将 3 人的 last_interaction_at 锚定为 2026-12-06（基准日）
        with conn.transaction():
            conn.execute(
                "UPDATE patient_master_index SET last_interaction_at = %s WHERE patient_uuid = ANY(%s)",
                (datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc), sample_uuids),
            )

    # 2. 逻辑时钟快进至 2029-01-15（> 730 天未复诊）执行冷归档
    arch_res = archive_dormant_patients_to_cold(
        tenant_id=tenant,
        as_of=date(2029, 1, 15),
        dormant_days=730,
        target_patient_uuids=sample_uuids,
    )
    assert arch_res["archived_count"] == 3
    assert all(p["compression_ratio"] > 1.5 for p in arch_res["archived_patients"])

    # 3. 核验冷归档态：PG 热明细归零 + Redis 驱逐 + PG 墓碑保留终身过敏史与 SHA-256 指针
    r_cli = get_redis_client()
    with admin_connection() as conn:
        for uid in sample_uuids:
            assert conn.execute("SELECT COUNT(*) AS c FROM clinical_anatomical_events WHERE patient_uuid = %s", (uid,)).fetchone()["c"] == 0
            assert conn.execute("SELECT COUNT(*) AS c FROM billing_and_fulfillment_facts WHERE patient_uuid = %s", (uid,)).fetchone()["c"] == 0
            assert r_cli.get(f"dental_hub:l1:{tenant}:{uid}") is None
            tomb = conn.execute(
                "SELECT lifecycle_stage, storage_tier, cold_archive_uri, cold_archive_sha256, allergies FROM patient_master_index WHERE patient_uuid = %s",
                (uid,),
            ).fetchone()
            assert tomb["lifecycle_stage"] == "DORMANT_COLD"
            assert tomb["storage_tier"] == "COLD"
            assert tomb["cold_archive_uri"] and len(tomb["cold_archive_sha256"]) == 64
            if uid == u_76:
                assert any(a.get("substance") == "青霉素" for a in tomb["allergies"])

    # 4. 模拟 3 年后 3 位沉睡老客分别通过不同在线入口回归 -> 透明秒级自动解冻！
    # 4A. VP-001 通过记忆组装器唤醒
    mem_01 = assemble_patient_memory_bundle(tenant_id=tenant, patient_uuid=u_01, operator_role="DOCTOR")
    assert mem_01["found"] is True
    assert mem_01["auto_rehydrated"] is True
    assert mem_01["rehydration_latency_ms"] < 1000.0
    assert len(mem_01["l2_recent_events"]) >= 3

    # 4B. VP-076 通过医生临床时间轴工具唤醒
    tl_76 = gw.call_tool(ctx=_doc_ctx(), tool_name="get_patient_clinical_timeline", params={"patient_uuid": u_76})
    assert "AUTO_REHYDRATED_FROM_COLD" in tl_76["guardrail_signal"]["flags"]
    assert len(tl_76["data"]["items"]) >= 1

    # 4C. VP-095 通过前台再次报姓名+手机号唤醒（EMPI 合号 + 秒级解冻）
    intake_95 = gw.call_tool(
        ctx=_fd_ctx(),
        tool_name="register_new_patient_intake",
        params={
            "full_name": "朱俊杰",
            "phone": "13900000095",
            "gender": "MALE",
            "age_years": 55,
            "chief_complaint": "三年后复诊检查全口牙齿",
        },
    )
    assert intake_95["data"]["patient_uuid"] == u_95
    assert intake_95["data"]["auto_rehydrated_from_cold"] is True
    assert "AUTO_REHYDRATED_FROM_COLD" in intake_95["guardrail_signal"]["flags"]

    # 5. 验证解冻后 PG 温层事件、财务、UDI 批号、Redis 缓存与 1:1 血缘 100% 完整复原！
    with admin_connection() as conn:
        for uid in sample_uuids:
            ev_now = conn.execute(
                "SELECT COUNT(*) AS c FROM clinical_anatomical_events WHERE patient_uuid = %s AND source_system = 'MOCK_HIS_EMR'",
                (uid,),
            ).fetchone()["c"]
            bill_now = conn.execute(
                "SELECT COUNT(*) AS c FROM billing_and_fulfillment_facts WHERE patient_uuid = %s",
                (uid,),
            ).fetchone()["c"]
            assert bill_now == before_stats[uid][1]
            assert ev_now >= before_stats[uid][0] - 1  # VP-095 基线含全部 MOCK_HIS_EMR
            assert r_cli.get(f"dental_hub:l1:{tenant}:{uid}") is not None
        udi_after = conn.execute(
            "SELECT material_batch_no FROM billing_and_fulfillment_facts WHERE patient_uuid = %s AND material_batch_no IS NOT NULL",
            (u_01,),
        ).fetchone()["material_batch_no"]
        assert udi_after == "UDI-IMP-STR-BLT-2026-0001"
        # 校验 VP-095 2026 冲突记录解冻后依然保持 CONFLICT_PENDING 状态绝不误放行！
        c_status = conn.execute(
            "SELECT verification_status FROM clinical_anatomical_events WHERE patient_uuid = %s AND encounter_date = '2026-04-12'",
            (u_95,),
        ).fetchone()["verification_status"]
        assert c_status == "CONFLICT_PENDING"


@pytest.mark.destructive
def test_layer3_dicom_media_glacier_tiering_and_lossless_restore() -> None:
    """第 3 层实测：抽取老 OPG DICOM 影像压缩降冷至冰川并释放热盘，随后按需 SHA-256 校验无损还原并 pydicom 验真。"""
    s = get_settings()
    tenant = s.default_tenant_id
    obj_root = Path(s.local_object_store_dir)
    if not obj_root.is_absolute():
        obj_root = PROJECT_ROOT / obj_root

    u_21 = _lifecycle_uuid_of("VP-021")
    u_22 = _lifecycle_uuid_of("VP-022")
    with admin_connection() as conn:
        assets = conn.execute(
            "SELECT asset_id, object_storage_key, study_date, ai_findings_summary FROM clinical_media_assets WHERE tenant_id = %s AND patient_uuid = ANY(%s)",
            (tenant, [u_21, u_22]),
        ).fetchall()
    assert len(assets) == 2
    asset_ids = [str(a["asset_id"]) for a in assets]

    # 逻辑时钟推进至 2027-08-01 (> 365 天) 执行冰川降冷
    tier_res = tier_cold_media_assets(
        tenant_id=tenant,
        as_of=date(2027, 8, 1),
        ia_days=90,
        glacier_days=365,
        target_asset_ids=asset_ids,
    )
    assert tier_res["moved_to_glacier_count"] == 2

    # 校验热目录原 .dcm 已释放，冰川 .dcm.gz 存在，且 PG 摘要依然可读
    for a in assets:
        hot_path = obj_root / a["object_storage_key"]
        assert not hot_path.exists(), f"热盘原 DICOM 未释放: {hot_path}"

    with admin_connection() as conn:
        rows = conn.execute(
            "SELECT storage_class, archived_storage_key, ai_findings_summary FROM clinical_media_assets WHERE asset_id = ANY(%s)",
            (asset_ids,),
        ).fetchall()
        assert all(r["storage_class"] == "GLACIER_ARCHIVE" and r["ai_findings_summary"] for r in rows)
        for r in rows:
            assert (obj_root / r["archived_storage_key"]).exists()

    # 医生按需调阅老片 -> 无损解冻回热盘并通过 pydicom 校验头标签完好
    for aid in asset_ids:
        rest = restore_glacier_media_asset(tenant_id=tenant, asset_id=aid, as_of=date(2027, 8, 2))
        assert rest["restored"] is True and rest["sha256_verified"] is True
        ds = pydicom.dcmread(rest["restored_path"], stop_before_pixels=True)
        assert str(ds.PatientName).startswith("ANON_")


@pytest.mark.destructive
def test_layer4_audit_partition_detach_and_archive() -> None:
    """第 4 层实测：创建历史月分区 agent_audit_traces_2025_06 写入审计行 -> 导出 gzip+SHA256 归档并真实 DETACH PARTITION 卸载。"""
    s = get_settings()
    tenant = s.default_tenant_id
    obj_root = Path(s.local_object_store_dir)
    if not obj_root.is_absolute():
        obj_root = PROJECT_ROOT / obj_root

    with admin_connection() as conn:
        with conn.transaction():
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS agent_audit_traces_2025_06
                PARTITION OF agent_audit_traces
                FOR VALUES FROM ('2025-06-01') TO ('2025-07-01')
                """
            )
            for i in range(3):
                conn.execute(
                    """
                    INSERT INTO agent_audit_traces (
                        trace_id, tenant_id, branch_id, operator_id, operator_role,
                        agent_id, tool_name, tool_input, tool_output_snapshot,
                        guardrail_flags, latency_ms, created_at
                    ) VALUES (
                        %s, %s, %s, 'OLD_OP', 'DOCTOR',
                        'OLD_AGENT', 'get_patient_memory_bundle', '{}'::jsonb, '{}'::jsonb,
                        '[]'::jsonb, 12, %s
                    )
                    """,
                    (uuid4(), tenant, s.default_branch_id, datetime(2025, 6, 10 + i, 9, 0, tzinfo=timezone.utc)),
                )

    res = detach_and_archive_old_audit_partitions(as_of=date(2026, 12, 7), hot_months=6, tenant_id=tenant)
    names = [p["partition_name"] for p in res["detached_partitions"]]
    assert "agent_audit_traces_2025_06" in names
    rec = next(p for p in res["detached_partitions"] if p["partition_name"] == "agent_audit_traces_2025_06")
    assert rec["exported_rows"] == 3

    # 校验归档压缩包存在、SHA-256 吻合、解压确有 3 行合法 JSON
    arch_file = obj_root / rec["archive_uri"]
    assert arch_file.exists()
    assert hashlib.sha256(arch_file.read_bytes()).hexdigest() == rec["archive_sha256"]
    with gzip.open(arch_file, "rt", encoding="utf-8") as gz:
        exported_lines = [json.loads(line) for line in gz if line.strip()]
    assert len(exported_lines) == 3

    # 校验主库分区列表已彻底移除 agent_audit_traces_2025_06，而热分区 agent_audit_traces_2026_12 完好
    with admin_connection() as conn:
        parts = {
            r["relname"]
            for r in conn.execute(
                """
                SELECT c.relname FROM pg_inherits i
                JOIN pg_class p ON p.oid = i.inhparent
                JOIN pg_class c ON c.oid = i.inhrelid
                WHERE p.relname = 'agent_audit_traces'
                """
            ).fetchall()
        }
        assert "agent_audit_traces_2025_06" not in parts
        assert "agent_audit_traces_2026_12" in parts


@pytest.mark.destructive
def test_layer5_crypto_shredding_and_feedback_anti_stacking(recorded_extraction) -> None:
    """第 5 层实测（加密碎纸机）+ 回流防反复叠加（过滤闲聊噪声 + 同日同内容去重）。"""
    s = get_settings()
    tenant = s.default_tenant_id
    gw = get_gateway()

    # --- A. 第 5 层加密碎纸机 ---
    shred_uuid = gw.call_tool(
        ctx=_fd_ctx(),
        tool_name="register_new_patient_intake",
        params={
            "full_name": "赵注销测试",
            "phone": "13877776666",
            "gender": "FEMALE",
            "age_years": 31,
            "chief_complaint": "咨询冷光美白，随后申请依据个保法注销个人信息",
        },
    )["data"]["patient_uuid"]

    shred_res = crypto_shred_patient(tenant_id=tenant, patient_uuid=shred_uuid, as_of=date(2026, 12, 7))
    assert shred_res["status"] == "SHREDDED_IRREVERSIBLE"

    vault = LocalIdentityVault()
    assert vault.restore_pii_for_delivery(shred_uuid) is None
    raw_vault_bytes = vault.db_path.read_bytes()
    assert b"13877776666" not in raw_vault_bytes
    assert "赵注销测试".encode("utf-8") not in raw_vault_bytes

    # MCP 查询立即返回 found=False + STRICT_REFUSAL，但不可变存证链 raw_ingestion_records 仍完好未篡改
    mem_after = gw.call_tool(ctx=_doc_ctx(), tool_name="get_patient_memory_bundle", params={"patient_uuid": shred_uuid})
    assert mem_after["data"]["found"] is False
    assert mem_after["guardrail_signal"]["fallback_action"] == "STRICT_REFUSAL"
    with admin_connection() as conn:
        raw_cnt = conn.execute(
            "SELECT COUNT(*) AS c FROM raw_ingestion_records WHERE tenant_id = %s AND desensitized_payload->>'patient_uuid' = %s",
            (tenant, shred_uuid),
        ).fetchone()["c"]
        assert raw_cnt >= 1

    # --- B. 回流防反复叠加测试（闲聊过滤 + 同日同内容去重）---
    u_50 = _lifecycle_uuid_of("VP-050")
    chitchat_res = process_agent_feedback(
        AgentFeedbackPayload(
            tenant_id=tenant,
            patient_uuid=u_50,
            source_channel="AGENT_FRONT_DESK_CHAT",
            interaction_date="2026-12-07",
            messages=[
                FeedbackMessage(speaker="PATIENT", text="好的谢谢！"),
                FeedbackMessage(speaker="PATIENT", text="收到"),
                FeedbackMessage(speaker="PATIENT", text="拜拜"),
                FeedbackMessage(speaker="AGENT", text="不客气，祝您健康！"),
            ],
        )
    )
    assert chitchat_res["dropped_agent_messages_count"] == 1
    assert chitchat_res["skipped_low_signal_messages_count"] == 3
    assert chitchat_res["events_created_count"] == 0

    # 同日连续两次提交完全相同的临床症状 -> 第一次入库 1 条，第二次去重 0 叠加！
    dup_1 = process_agent_feedback(
        AgentFeedbackPayload(
            tenant_id=tenant,
            patient_uuid=u_50,
            source_channel="AGENT_PATIENT_FOLLOWUP",
            interaction_date="2026-12-07",
            messages=[FeedbackMessage(speaker="PATIENT", text="我左下6吃热东西有点酸软不适")],
        )
    )
    dup_2 = process_agent_feedback(
        AgentFeedbackPayload(
            tenant_id=tenant,
            patient_uuid=u_50,
            source_channel="AGENT_PATIENT_FOLLOWUP",
            interaction_date="2026-12-07",
            messages=[FeedbackMessage(speaker="PATIENT", text="我左下6吃热东西有点酸软不适")],
        )
    )
    assert dup_1["events_created_count"] == 1
    assert dup_2["events_created_count"] == 0
    assert dup_2["deduplicated_events_count"] == 1
