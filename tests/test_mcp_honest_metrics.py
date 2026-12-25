"""MCP 通过实际网关构造审计行，隔离外部检索、回流和模型。"""
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from dental_hub.agent_core.role_agent import DentalRoleAgent
from dental_hub.mcp_server import gateway
from dental_hub.mcp_server.agent_observability import _trace_row_to_step
from dental_hub.mcp_server.guardrails import run_post_generation_guardrails
from dental_hub.mcp_server.schemas import OperatorContext

pytestmark = pytest.mark.unit


def test_legacy_worker_tree_uses_unique_receipt_and_never_the_nearest_turn():
    from dental_hub.mcp_server.agent_observability import _bind_consult_history

    roots = [
        {"trace_id": f"turn-{i}", "tool_name": "run_clinical_agent_turn",
         "tool_input": {"patient_uuid": "p", "client_turn_id": f"client-{i}"},
         "tool_output_snapshot": {"data": {"trace_id": f"child-{i}"}}}
        for i in range(3)
    ]
    messages = [
        {"patient_uuid": "p", "client_id": f"client-{i}", "source_id": f"msg-{i}",
         "hub_trace_id": f"child-{i}"} for i in (2, 0, 1)
    ]
    workers = [
        {"trace_id": f"job-{i}", "tool_name": "submit_interaction_feedback",
         "parent_trace_id": f"turn-{i-1}" if i else None} for i in range(4)
    ]
    links = [
        {"job_id": f"job-{i}", "message_id": f"msg-{i}", "hub_trace_id": None}
        for i in (3, 1, 2, 0)
    ]

    class History:
        def execute(self, sql, args=None):
            self.sql = sql
            if args:
                assert args[:2] == ("tenant", "branch")
            return self

        def fetchone(self):
            return {"ok": True}

        def fetchall(self):
            return [dict(row) for row in (links if "FROM clinic_feedback_jobs" in self.sql else messages)]

    corrected = _bind_consult_history(History(), roots + workers, "tenant", "branch")
    assert [r["hub_trace_id"] for r in corrected] == ["turn-2", "turn-0", "turn-1"]
    assert [w["parent_trace_id"] for w in workers] == ["turn-0", "turn-1", "turn-2", None]
    ambiguous = {**roots[0], "trace_id": "other"}
    _bind_consult_history(History(), [*roots, ambiguous, *workers], "tenant", "branch")
    assert workers[0]["parent_trace_id"] is None


def test_staff_probe_does_not_label_admin_tools_as_front_desk(monkeypatch):
    from types import SimpleNamespace
    from fastapi import HTTPException, Response
    from dental_hub.mcp_server import diagnostics_api as api

    ctx = SimpleNamespace(operator_role="ADMIN", operator_id="qa", tenant_id="t", branch_id="b")
    principal = SimpleNamespace(app_id="demo", auth_mode="STAFF_SESSION",
                                allowed_roles={"ADMIN", "DOCTOR", "FRONT_DESK"})
    monkeypatch.setattr(api, "_resolve_diagnostics_admin", lambda **kwargs: (ctx, principal))
    monkeypatch.setattr(api, "_http_post_jsonrpc", lambda *args: pytest.fail("拒绝前不得发探测请求"))
    config = api.get_diagnostics_mcp_config(Response())
    assert config["probe_roles"] == ["ADMIN"]
    with pytest.raises(HTTPException) as rejected:
        api.probe_diagnostics_mcp(api.DiagnosticMcpProbeRequest(target_role="FRONT_DESK"), Response())
    assert rejected.value.status_code == 403
    principal.auth_mode = "API_KEY"
    assert set(api.get_diagnostics_mcp_config(Response())["probe_roles"]) == principal.allowed_roles
SOP = "search_grounded_medical_sop"
CHECK = "verify_agent_response"
WORKER = "submit_interaction_feedback"
ITEM = {"chunk_id": "aaaa1111-0000-4000-b000-000000000000", "raw_id": "bbbb2222-0000-4000-b000-000000000000"}


class AuditSink:
    def execute(self, sql, params):
        columns = sql.split("(", 1)[1].split(")", 1)[0].split(",")
        self.row = dict(zip((c.strip() for c in columns), params, strict=True))
        for key in ("tool_input", "tool_output_snapshot", "guardrail_flags"):
            self.row[key] = json.loads(self.row[key])

    def step(self):
        return _trace_row_to_step(self.row, 1)


def invoke(tool, params, **kwargs):
    sink = AuditSink()
    gateway.get_gateway().call_tool(
        ctx=OperatorContext(operator_id="unit", operator_role="DOCTOR"),
        tool_name=tool, params=params, db_connection=sink, **kwargs,
    )
    return sink


def test_legacy_worker_separates_recorded_model_time_from_estimated_database_time():
    step = _trace_row_to_step({
        "tool_name": WORKER, "latency_ms": 12974, "db_duration_ms": 12974, "llm_duration_ms": 0,
        "tool_output_snapshot": {"data": {"agentic_decisions": [{"latency_ms": 12933}]}},
    }, 1)
    assert step["db_duration_ms"] is None
    assert step["llm_duration_ms"] == 12933
    assert step["native_duration_us"] is None


def test_unobserved_method_and_protocol_are_not_fabricated():
    step = _trace_row_to_step({"tool_name": CHECK, "trace_id": "abc"}, 1)
    assert step["jsonrpc_request"].get("method") is None
    assert step["jsonrpc_source"] == "audit_snapshot_reconstruction"
    assert step["mcp_protocol_version"] is None
    assert step["llm_duration_ms"] is None


@pytest.mark.parametrize(("decisions", "expected"), [
    ([{"latency_ms": 500}, {"latency_ms": 22}], 522),
    ([{"latency_ms": 0}], 0), ([], None), ([{"latency_ms": 1}, {}], None),
])
def test_worker_times_are_collected_only_for_complete_model_samples(decisions, expected):
    sink = invoke(WORKER, {"patient_uuid": str(uuid4()), "messages": [{"speaker": "PATIENT", "text": "测试"}]},
                  feedback_fn=lambda *a, **kw: {"agentic_decisions": decisions})
    assert sink.row["llm_duration_ms"] == (expected or 0)
    step = sink.step()
    assert step["llm_duration_ms"] == expected
    assert step["db_duration_ms"] is None


@pytest.mark.parametrize("elapsed", [0, 33])
def test_sop_captures_lookup_even_when_terms_not_requested(monkeypatch, elapsed):
    monkeypatch.setattr(gateway, "hybrid_search_knowledge", lambda **kw: {
        "items": [ITEM], "terminology": {"engine": "rust", "elapsed_us": elapsed},
        "guardrail_signal": {"fallback_action": "NONE", "max_relevance_score": 1.0},
    })
    step = invoke(SOP, {"query": "护理"}).step()
    assert step["native_business_us"] == elapsed
    assert step["native_business_invoked"] is True
    assert step["native_business_engine"] == "rust_core"
    assert step["native_audit_scrub_us"] > 0
    assert step["db_duration_ms"] is None


def test_contraindication_time_is_separate_and_missing_citation_is_not_a_pass():
    step = invoke(CHECK, {"proposed_text": "请咨询医生。"}).step()
    checks = step["raw_output"]["data"]["checks"]
    assert step["native_business_us"] == checks["contraindication_check"]["elapsed_us"]
    assert step["native_duration_us"] == step["native_business_us"] + step["native_audit_scrub_us"]
    assert checks["citation_check"]["passed"] is None
    assert "不可核验" in step["summary_zh"]


def test_old_zero_citations_and_recorded_contraindication_time_override_legacy_defaults():
    step = _trace_row_to_step({"tool_name": CHECK, "tool_output_snapshot": {
        "_timing_breakdown": {"native_business_us": 0, "native_audit_scrub_us": 543},
        "data": {"checks": {"citation_check": {"passed": True, "citations_count": 0},
                            "contraindication_check": {"elapsed_us": 37}}},
    }}, 1)
    assert step["native_business_us"] == 37
    assert "不可核验" in step["summary_zh"]
    assert "全部通过" not in step["summary_zh"]


def verdict(text, *, required=False):
    return run_post_generation_guardrails(
        proposed_text=text, tenant_id="LOCAL_TEST_TENANT", require_citation=required, verify_in_db=False,
        tool_snapshots=[{"tool_name": SOP, "status": "success", "data": {"items": [
            ITEM, {"chunk_id": "cccc3333-0000-4000-b000-000000000000", "raw_id": "dddd4444-0000-4000-b000-000000000000"},
        ]}}],
    )


def test_retrieval_is_not_a_citation_and_does_not_block_uncited_patient_text():
    result = verdict("请咨询医生。")
    assert result["passed"]
    check = result["checks"]["citation_check"]
    assert check["passed"] is None
    assert check["sop_hits"] == 2
    assert check["verified_chunk_codes"] == []


@pytest.mark.parametrize("citation", [
    "[依据: 来源不明]", "[依据: raw:bbbb2222]", "[依据: chunk:aaaa1111 | raw:dddd4444]",
    "[依据: chunk:aaaa1111] [依据: 无法追溯]", "[依据: chunk:deadbeef]",
])
def test_invalid_or_mixed_sop_references_never_appear_as_verified(citation):
    result = verdict(citation, required=True)
    assert not result["passed"]
    assert result["checks"]["citation_check"]["verified_chunk_codes"] == []


def test_matching_sop_citation_is_only_checked_against_snapshots_when_db_disabled():
    result = verdict("[依据: chunk:aaaa1111 | raw:bbbb2222]", required=True)
    assert result["passed"]
    assert result["checks"]["citation_check"]["verification_scope"] == "snapshot"
    assert result["checks"]["citation_check"]["verified_chunk_codes"] == ["aaaa1111"]


@pytest.mark.parametrize("role", ["DOCTOR", "FRONT_DESK"])
def test_only_clinician_must_cite_sop_retrieved_in_current_turn(role, monkeypatch):
    monkeypatch.setattr(gateway, "hybrid_search_knowledge", lambda **kw: {
        "items": [ITEM], "terminology": {"engine": "rust", "elapsed_us": 12},
        "guardrail_signal": {"fallback_action": "NONE", "max_relevance_score": 1.0},
    })
    calls = iter([[{"id": "one", "function": {"name": SOP, "arguments": '{"query":"术后护理"}'}}], [], [], []])

    class ScriptedLLM:
        def chat_completions(self, **kwargs):
            return SimpleNamespace(model="unit", content="请咨询医生。", prompt_tokens=1, completion_tokens=1,
                                   total_tokens=2, tool_calls=next(calls))

    class Gateway(gateway.DentalMcpGateway):
        def call_tool(self, **kwargs):
            return super().call_tool(**kwargs, db_connection=AuditSink())

    agent = DentalRoleAgent(role=role, llm_client=ScriptedLLM(), gateway=Gateway(), auto_feedback=False,
                            patient_portal=role == "FRONT_DESK")
    first = agent.chat("术后护理")
    assert first.guardrail_verdict["passed"] is (role == "FRONT_DESK")
    assert first.guardrail_verdict["checks"]["citation_check"]["passed"] is not True
    second = agent.chat("谢谢")
    assert second.guardrail_verdict["passed"]
    assert second.guardrail_verdict["checks"]["citation_check"]["sop_hits"] == 0
