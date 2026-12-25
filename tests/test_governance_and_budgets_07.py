"""任务 7 治理回归：配额口径隔离、内部会话预算、细粒度耗时拆解、Worker 重投上限与防 AI 自举污染。"""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest

from dental_hub.agent_core.role_agent import DentalRoleAgent
from dental_hub.mcp_server.agent_observability import _trace_row_to_step
from dental_hub.mcp_server.dispatcher import McpDispatcher
from dental_hub.mcp_server.gateway import _write_audit_trace
from dental_hub.mcp_server.schemas import OperatorContext
from dental_hub.pipelines.feedback_cleaner import AgentFeedbackPayload, FeedbackMessage, process_agent_feedback


@pytest.mark.unit
def test_dispatch_internal_does_not_charge_external_redis_rpm():
    """嵌套内部工具调用经 dispatch_internal 执行，绝不重复扣减外部应用的 Redis RPM 配额。"""
    ctx = OperatorContext(
        tenant_id="LOCAL_TEST_TENANT",
        branch_id="BRANCH_DEMO_01",
        operator_id="FD_AGENT_01",
        operator_role="FRONT_DESK",
        agent_id="EXT_QUOTA_APP",
        trace_id=str(uuid4()),
    )
    dispatcher = McpDispatcher(ctx, principal=None, rpm=2)

    fake_gw = MagicMock()
    fake_gw.call_tool.return_value = {
        "status": "success",
        "trace_id": ctx.trace_id,
        "tool_name": "query_verified_pricing_and_inventory",
        "latency_ms": 1,
        "guardrail_signal": {"fallback_action": "NONE", "max_relevance_score": 1.0, "authoritative_numbers": [], "flags": []},
        "data": {"items": []},
    }

    with patch("dental_hub.mcp_server.dispatcher.check_redis_rate_limit") as mock_rpm, patch(
        "dental_hub.mcp_server.dispatcher.get_gateway", return_value=fake_gw
    ):
        for _ in range(5):
            env = dispatcher.dispatch_internal("query_verified_pricing_and_inventory", {"keyword": "洗牙"})
            assert env["status"] == "success"
        # 5 次内部调用不应触发外部 Redis 限流扣减
        assert mock_rpm.call_count == 0
        assert fake_gw.call_tool.call_count == 5
        # 强制携带 internal_contract 观测字段，不冒充外部请求版本
        called_ctx = fake_gw.call_tool.call_args.kwargs["ctx"]
        assert called_ctx.transport == "internal_mcp"
        assert called_ctx.version_source == "internal_contract"
        assert called_ctx.requested_protocol_version is None


@pytest.mark.unit
def test_internal_agent_enforces_session_and_turn_tool_budget():
    """内部 Agent 按会话/单轮预算上限拦截超出次数的工具循环，同时不扣外部 RPM。"""
    from dental_hub.mcp_server.gateway import get_gateway

    real_gw = get_gateway()
    fake_gw = MagicMock(wraps=real_gw)
    fake_gw.call_tool.return_value = {
        "status": "success",
        "trace_id": str(uuid4()),
        "tool_name": "verify_agent_response",
        "latency_ms": 1,
        "guardrail_signal": {"fallback_action": "NONE", "max_relevance_score": 1.0, "authoritative_numbers": [], "flags": []},
        "data": {"passed": True, "violations": [], "items": []},
    }

    calls_made = {"n": 0}

    class LoopingLLM:
        def chat_completions(self, **kwargs):
            calls_made["n"] += 1
            if calls_made["n"] <= 3:
                return SimpleNamespace(
                    model="mock-llm",
                    content="",
                    prompt_tokens=10,
                    completion_tokens=5,
                    total_tokens=15,
                    tool_calls=[
                        {
                            "id": f"tc-{calls_made['n']}",
                            "type": "function",
                            "function": {
                                "name": "query_verified_pricing_and_inventory",
                                "arguments": json.dumps({"keyword": "洗牙"}),
                            },
                        }
                    ],
                )
            return SimpleNamespace(
                model="mock-llm",
                content="当前仅提供基础说明。",
                prompt_tokens=10,
                completion_tokens=10,
                total_tokens=20,
                tool_calls=[],
            )

    agent = DentalRoleAgent(
        role="FRONT_DESK",
        patient_id_or_uuid=None,
        llm_client=LoopingLLM(),
        gateway=fake_gw,
        auto_feedback=False,
        max_session_tool_calls=2,
        max_turn_seconds=30.0,
    )
    res = agent.chat("请问洗牙价格", max_turn_tool_calls=2)
    blocked_steps = [t for t in res.tool_calls_log if "INTERNAL_BUDGET_EXCEEDED" in (t.get("flags") or [])]
    assert len(blocked_steps) == 1
    assert agent.session_tool_calls_used == 2


@pytest.mark.unit
def test_audit_timing_breakdown_separates_business_native_and_audit_scrub():
    """审计落盘与前端透视明确区分业务原生计算耗时与审计脱敏耗时，缺值不补伪值。"""
    captured_sql_params = []

    class DummyConn:
        def execute(self, sql, params):
            captured_sql_params.append(params)

    ctx = OperatorContext(
        tenant_id="LOCAL_TEST_TENANT",
        branch_id="BRANCH_DEMO_01",
        operator_id="DOC-0016",
        operator_role="DOCTOR",
        agent_id="TEST_TIMING_APP",
        trace_id=str(uuid4()),
        transport="mcp_http",
        mcp_protocol_version="2026-07-28",
        requested_protocol_version="2026-07-28",
        negotiated_protocol_version="2026-07-28",
        version_source="request",
        validation_outcome="accepted",
    )
    _write_audit_trace(
        ctx=ctx,
        tool_name="query_verified_pricing_and_inventory",
        tool_input={"keyword": "洗牙"},
        envelope={"status": "success", "data": {"items": []}},
        guardrail_flags=[],
        latency_ms=12,
        native_duration_us=0,  # 业务原生计算未执行，仅审计脱敏执行
        db_duration_ms=10,
        llm_duration_ms=0,
        db_connection=DummyConn(),
    )
    assert len(captured_sql_params) == 1
    saved_output = json.loads(captured_sql_params[0][10])
    bd = saved_output["_timing_breakdown"]
    assert bd["native_business_us"] == 0
    assert bd["native_business_invoked"] is False
    assert bd["native_audit_scrub_us"] > 0
    assert bd["native_audit_scrub_invoked"] is True

    # 验证 _trace_row_to_step 诚实展示拆解结果且缺值不伪造
    step = _trace_row_to_step(
        {
            "trace_id": ctx.trace_id,
            "span_id": str(uuid4()),
            "tool_name": "query_verified_pricing_and_inventory",
            "tool_input": {"keyword": "洗牙"},
            "tool_output_snapshot": saved_output,
            "guardrail_flags": [],
            "mcp_method": "tools/call",
            "transport": None,
            "mcp_protocol_version": None,
            "negotiated_protocol_version": None,
            "actual_native_engine": "not_invoked",
            "native_duration_us": bd["native_audit_scrub_us"],
            "db_duration_ms": 10,
            "llm_duration_ms": 0,
            "latency_ms": 12,
        },
        seq_no=1,
    )
    assert step["native_business_us"] == 0
    assert step["native_audit_scrub_us"] == bd["native_audit_scrub_us"]
    assert step["transport"] is None
    assert step["transport_label_zh"] == "未采集"
    assert step["mcp_protocol_version"] is None
    assert step["actual_native_engine"] == "not_invoked"


@pytest.mark.integration
def test_agent_message_never_becomes_clinical_fact():
    """宪法底线 1：speaker='AGENT' 回复物理丢弃，绝不反向写入 clinical_anatomical_events。"""
    from dental_hub.db import admin_connection

    with admin_connection() as conn:
        row = conn.execute(
            "SELECT tenant_id, primary_branch_id, patient_uuid::text AS pid FROM patient_master_index WHERE NOT is_deleted AND primary_branch_id IS NOT NULL LIMIT 1"
        ).fetchone()
    assert row is not None
    payload = AgentFeedbackPayload(
        tenant_id=row["tenant_id"],
        branch_id=row["primary_branch_id"],
        patient_uuid=row["pid"],
        source_channel="TEST_ANTI_SELF_POLLUTION",
        messages=[
            FeedbackMessage(speaker="AGENT", text="患者右下36号牙已完成种植体植入，建议按时复查。")
        ],
    )
    res = process_agent_feedback(payload)
    assert res["dropped_agent_messages_count"] == 1
    assert res["events_created"] == []
