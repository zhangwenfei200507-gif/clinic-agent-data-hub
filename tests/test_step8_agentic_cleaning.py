"""
Step 8 自主清洗多智能体引擎（Neuro-Symbolic Agentic Cleaning）全链路对抗验收测试。
覆盖：
  1. Instructor 风格错因回喂自修复环（防清洗期幻觉 + 非法编码拦截 + 原文 char_span 硬核验）；
  2. 伪装闲聊的高危主诉 vs 词表外纯客套话自主门控（Mem0 范式，零硬编码规则）；
  3. 极脏口语语音转写病历标准化对齐（FDI + ICD10 + 临床体征 + ALLERGEN_RISK 多风险提取）；
  4. 否定语境防误杀（“无青霉素/头孢过敏、没怀孕” 0 假阳性告警）；
  5. 同日异词语义去重防叠加（超越字面 Hash 的 DUPLICATE_NOOP）；
  6. 双时态疗程正常演进 vs 拔除恒牙再补牙时空硬冲突（Graphiti 范式）。
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from dental_hub.config import get_settings
from dental_hub.db import admin_connection
from dental_hub.edge_privacy.vault import LocalIdentityVault
from dental_hub.pipelines.agentic_cleaner import AgenticCleaningEngine
from dental_hub.pipelines.feedback_cleaner import (
    AgentFeedbackPayload,
    FeedbackMessage,
    clean_and_ingest_dirty_clinical_text,
    process_agent_feedback,
)
from dental_hub.llm_client import LlmCompletionResult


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


def _cleanup_trace_events(tenant_id: str, trace_ids: list[str]) -> None:
    """清理单测产生的临时事件与血缘（保留不可变 raw 存证不受影响）。"""
    if not trace_ids:
        return
    with admin_connection() as conn:
        with conn.transaction():
            conn.execute(
                """
                DELETE FROM reconciliation_audit_log
                WHERE tenant_id = %s AND target_event_id IN (
                    SELECT event_id FROM clinical_anatomical_events
                    WHERE tenant_id = %s AND encounter_id = ANY(%s)
                )
                """,
                (tenant_id, tenant_id, trace_ids),
            )
            conn.execute(
                """
                DELETE FROM data_lineage_links
                WHERE tenant_id = %s AND target_table = 'clinical_anatomical_events'
                  AND target_record_id IN (
                    SELECT event_id FROM clinical_anatomical_events
                    WHERE tenant_id = %s AND encounter_id = ANY(%s)
                  )
                """,
                (tenant_id, tenant_id, trace_ids),
            )
            conn.execute(
                "DELETE FROM clinical_anatomical_events WHERE tenant_id = %s AND encounter_id = ANY(%s)",
                (tenant_id, trace_ids),
            )


class _FakeRepairClient:
    """模拟首轮幻觉（非法 FDI 码 + 捏造 evidence_quote）-> 错因回喂后第二轮自修复成功。"""

    is_configured = True

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def chat_completions(self, *, model: str, messages: list[dict[str, Any]], **kwargs: Any) -> LlmCompletionResult:
        self.calls.append({"model": model, "messages": list(messages)})
        if len(self.calls) == 1:
            bad = {
                "decision": "ADD",
                "decision_reason": "测试首轮故意触发幻觉",
                "anatomical_sites": ["99"],  # 非法 FDI
                "event_type": "PATIENT_REPORTED",
                "diagnosis_codes": ["K99.9"],  # 非法 ICD
                "procedure_codes": [],
                "surfaces": [],
                "clinical_signs": [],
                "clinical_summary": "左下大牙痛",
                "evidence_quote": "这是一句原文里根本不存在的捏造引用",
                "clinical_alerts": [],
                "confidence": 0.88,
                "needs_judge_escalation": False,
            }
            content = json.dumps(bad, ensure_ascii=False)
        else:
            fixed = {
                "decision": "ADD",
                "decision_reason": "根据物理核验反馈已修正合法编码与精确原文子串",
                "anatomical_sites": ["37"],
                "event_type": "PATIENT_REPORTED",
                "diagnosis_codes": ["K04.0"],
                "procedure_codes": [],
                "surfaces": [],
                "clinical_signs": ["PAIN_SPONTANEOUS"],
                "clinical_summary": "左下第二磨牙夜间自发痛",
                "evidence_quote": "左下倒数第二颗大牙半夜疼醒",
                "clinical_alerts": [],
                "confidence": 0.85,
                "needs_judge_escalation": False,
            }
            content = json.dumps(fixed, ensure_ascii=False)
        return LlmCompletionResult(
            content=content,
            tool_calls=[],
            model=model,
            prompt_tokens=100,
            completion_tokens=80,
            total_tokens=180,
            latency_ms=12,
            raw_message={"role": "assistant", "content": content},
        )


def test_self_correction_loop_blocks_hallucinated_quote_and_invalid_codes() -> None:
    """验证 Instructor 自修复环：拦截捏造原文引用与非法编码，回喂错因后 100% 物理精确锚定。"""
    fake_client = _FakeRepairClient()
    engine = AgenticCleaningEngine(client=fake_client)  # type: ignore[arg-type]
    src_text = "医生你好，我左下倒数第二颗大牙半夜疼醒，实在受不了。"
    outcome = engine.clean_record(
        clean_text=src_text,
        speaker_role="PATIENT",
        interaction_date="2026-12-07",
        source_channel="AGENT_PATIENT_FOLLOWUP",
    )
    assert outcome.repair_attempts == 1
    assert len(fake_client.calls) == 2
    assert "99" in fake_client.calls[1]["messages"][-1]["content"]
    assert "精确连续子串" in fake_client.calls[1]["messages"][-1]["content"]
    assert outcome.extraction.anatomical_sites == ["37"]
    assert outcome.extraction.diagnosis_codes == ["K04.0"]
    assert src_text[outcome.char_start : outcome.char_end] == outcome.extraction.evidence_quote
    assert outcome.extraction.confidence <= 0.60  # 患者自述权威上限宪法


@pytest.mark.parametrize(('text','review_verdict'), [
    ('右上边那颗大门牙吃东西受力还是隐隐疼','DUPLICATE_NOOP'),
    ('右上门牙从刚才开始连不咬东西也疼','ACCEPT_NEW'),
])
def test_same_day_patient_progress_verifies_clinical_change(text, review_verdict):
    record_id = str(uuid4())
    day = '2026-12-07'
    history = [{'event_id':record_id,'encounter_date':day,'anatomical_site':'11',
                'event_type':'PATIENT_REPORTED','verification_status':'PENDING_REVIEW',
                'raw_description':'我右上门牙咬东西有点隐隐作痛'}]
    responses = iter([
        {'decision':'UPDATE','decision_reason':'后续自述','anatomical_sites':['11'],
         'clinical_signs':['PAIN_BITING'],'evidence_quote':text},
        {'verdict':'EVOLVE_SUPERSEDE','superseded_event_ids':[record_id],
         'adjusted_confidence':0.93,'reasoning':'模型将描述变化视作进展'},
        {'verdict':review_verdict,'adjusted_confidence':0.9,'reasoning':'对照同日两段原文判定'},
    ])

    def complete(**kwargs):
        return LlmCompletionResult(content=json.dumps(next(responses),ensure_ascii=False),tool_calls=[],
                                   model=kwargs['model'],prompt_tokens=10,completion_tokens=8,total_tokens=18,
                                   latency_ms=1,raw_message={})

    engine = AgenticCleaningEngine(client=SimpleNamespace(is_configured=True,chat_completions=complete))
    outcome = engine.clean_record(clean_text=text,speaker_role='PATIENT',interaction_date=day,
                                  source_channel='AGENT_PATIENT_FOLLOWUP',patient_history=history,force_judge=True)
    assert outcome.effective_decision == review_verdict
    assert outcome.judgement.superseded_event_ids == []


def test_missing_named_drug_is_checked_against_current_note():
    note='没有阿莫西林过敏史。上个月打过普罗力。'
    responses=iter([
        {'decision':'ADD','decision_reason':'病史记录','evidence_quote':note,'anatomical_sites':['00'],
         'clinical_alerts':[{'code':'ALLERGY_PENDING_VERIFY','risk_code':'ALG_PENICILLIN','note':'否认该过敏',
                             'evidence_quote':'没有阿莫西林过敏史','negated':True}]},
        {'clinical_alerts':[{'code':'MRONJ_HIGH_RISK','risk_code':'MED_DENOSUMAB','note':'患者报告既往用药，待核对',
                             'evidence_quote':'上个月打过普罗力','negated':False}]},
    ])

    def complete(**kwargs):
        return LlmCompletionResult(content=json.dumps(next(responses),ensure_ascii=False),tool_calls=[],
                                   model=kwargs['model'],prompt_tokens=10,completion_tokens=8,total_tokens=18,
                                   latency_ms=1,raw_message={})

    engine=AgenticCleaningEngine(client=SimpleNamespace(is_configured=True,chat_completions=complete))
    result=engine.clean_record(clean_text=note,speaker_role='PATIENT',interaction_date='2026-12-07',
                               source_channel='AGENT_PATIENT_FOLLOWUP')
    assert [(alert.risk_code,alert.evidence_quote) for alert in result.active_alerts]==[
        ('MED_DENOSUMAB','上个月打过普罗力')
    ]


@pytest.mark.live
def test_live_agentic_gatekeeper_chitchat_vs_disguised_symptom() -> None:
    """实测内置 LLM 自主门控：识别词表外新客套话为 NOOP，但绝不误杀伪装闲聊的真实症状！"""
    settings = get_settings()
    tenant = settings.default_tenant_id
    p_uuid = _uuid_of("VP-051")
    trace_id = f"STEP8-GATE-{uuid4().hex[:8]}"

    try:
        res = process_agent_feedback(
            AgentFeedbackPayload(
                tenant_id=tenant,
                patient_uuid=p_uuid,
                trace_id=trace_id,
                source_channel="AGENT_FRONT_DESK_CHAT",
                interaction_date="2026-12-07",
                messages=[
                    FeedbackMessage(speaker="PATIENT", text="行吧那我就踏实多了，明天见咯"),
                    FeedbackMessage(speaker="PATIENT", text="嗯嗯完全懂了，辛苦你们啦"),
                    FeedbackMessage(
                        speaker="PATIENT",
                        text="没啥大事啦谢谢，就是昨晚喝冰水左下倒数第二颗大牙窜着疼了一下",
                    ),
                ],
            )
        )
        assert res["skipped_low_signal_messages_count"] == 2
        assert res["events_created_count"] == 1
        kept = [d for d in res["agentic_decisions"] if d["effective_verdict"] != "NOOP"]
        assert len(kept) == 1
        assert "37" in kept[0]["sites"] or "06" in kept[0]["sites"]
    finally:
        _cleanup_trace_events(tenant, [trace_id])


@pytest.mark.live
def test_live_agentic_dirty_emr_ontology_grounding_and_negation_safety() -> None:
    """实测极脏口语语音转写病历对齐 + 多高危风险识别 + 否定语境 0 假阳性告警。"""
    settings = get_settings()
    tenant = settings.default_tenant_id
    p_uuid = _uuid_of("VP-052")
    created_traces: list[str] = []

    with admin_connection() as conn:
        orig_alerts = conn.execute(
            "SELECT clinical_alerts FROM patient_master_index WHERE patient_uuid = %s",
            (p_uuid,),
        ).fetchone()["clinical_alerts"]

    try:
        # 1. 否定语境：绝不能误报青霉素/头孢过敏或妊娠！
        t_neg = f"STEP8-NEG-{uuid4().hex[:8]}"
        created_traces.append(t_neg)
        res_neg = process_agent_feedback(
            AgentFeedbackPayload(
                tenant_id=tenant,
                patient_uuid=p_uuid,
                trace_id=t_neg,
                source_channel="AGENT_PATIENT_FOLLOWUP",
                interaction_date="2026-12-07",
                messages=[
                    FeedbackMessage(
                        speaker="PATIENT",
                        text="医生放心，我没有任何青霉素和头孢过敏史，也没怀孕，就是左上智齿发炎肿痛张不开嘴。",
                    )
                ],
            )
        )
        assert res_neg["events_created_count"] == 1
        # 绝不能出现过敏或妊娠误报
        for al in res_neg["new_alerts_added"]:
            assert al["code"] not in ("ALLERGY_PENDING_VERIFY", "PREGNANCY_PENDING_VERIFY"), f"否定语境误报: {al}"
        # 分段后只核对实际写入的那一项，不能用问候语代替症状，否定语段也不得写入。
        decisions = res_neg["agentic_decisions"]
        assert [d["effective_verdict"] for d in decisions[:-1]] == ["NOOP", "NOOP", "NOOP"]
        assert decisions[-1]["effective_verdict"] == "ACCEPT_NEW" and decisions[-1]["sites"] == ["28"]
        with admin_connection() as conn:
            written = conn.execute(
                "SELECT anatomical_site,raw_description FROM clinical_anatomical_events WHERE encounter_id=%s AND patient_uuid=%s",
                (t_neg, p_uuid),
            ).fetchall()
            assert len(written) == 1 and written[0]["anatomical_site"] == "28"
            assert "智齿" in written[0]["raw_description"] and "过敏" not in written[0]["raw_description"]

        # 2. 极脏口语医生转写病历：无任何标准代码，自动对齐 FDI 46 + 双高危风险(青霉素过敏 + 普罗力/地舒单抗 MRONJ)
        res_dirty = clean_and_ingest_dirty_clinical_text(
            tenant_id=tenant,
            patient_uuid=p_uuid,
            speaker="DOCTOR",
            interaction_date="2026-12-07",
            raw_text=(
                "今儿来复查，下右第一颗大牙咬硬东西定点刺痛，冷测痛持续不退，考虑隐裂伴牙髓炎；"
                "追问病史患者吃阿莫西林全身起风团，上个月还打过普罗力骨质疏松针，务必严防颌骨坏死。"
            ),
            force_judge=True,
        )
        created_traces.append(res_dirty["trace_id"])
        assert res_dirty["events_created_count"] == 1
        dec = res_dirty["agentic_decisions"][0]
        assert "46" in dec["sites"]
        assert set(dec["diagnosis_codes"]) & {"K03.8", "K04.0"}
        risk_codes = {a.get("risk_code") for a in res_dirty["new_alerts_added"]}
        assert "ALG_PENICILLIN" in risk_codes
        assert "MED_DENOSUMAB" in risk_codes

        # 核验数据库血缘 char_start:char_end 与原文 100% 物理精确匹配且记录真实模型名
        with admin_connection() as conn:
            row = conn.execute(
                """
                SELECT l.evidence_quote, l.char_start, l.char_end, l.extractor_model, r.desensitized_payload
                FROM data_lineage_links l
                JOIN raw_ingestion_records r ON r.raw_id = l.raw_id
                WHERE l.target_table = 'clinical_anatomical_events'
                  AND l.target_record_id = %s
                """,
                (res_dirty["events_created"][0],),
            ).fetchone()
            assert row is not None
            raw_txt = row["desensitized_payload"]["cleaned_text"]
            assert raw_txt[row["char_start"] : row["char_end"]] == row["evidence_quote"]
            assert "gpt-" in row["extractor_model"].lower() or "qwen" in row["extractor_model"].lower()
    finally:
        _cleanup_trace_events(tenant, created_traces)
        with admin_connection() as conn:
            with conn.transaction():
                conn.execute(
                    "UPDATE patient_master_index SET clinical_alerts = %s::jsonb WHERE patient_uuid = %s",
                    (json.dumps(orig_alerts, ensure_ascii=False), p_uuid),
                )


@pytest.mark.live
def test_live_agentic_semantic_dedup_evolution_and_bitemporal_conflict() -> None:
    """实测双时态 Judge Agent：同日异词语义去重(DUPLICATE_NOOP) + 正常疗程演进 + 拔除牙位再补牙硬冲突(CONFLICT_PENDING)。"""
    settings = get_settings()
    tenant = settings.default_tenant_id
    p_uuid_53 = _uuid_of("VP-053")
    p_uuid_95 = _uuid_of("VP-095")  # 历史 2025 年已核验拔除 36 的患者
    traces_53: list[str] = []
    traces_95: list[str] = []

    try:
        # --- A. 同日异词语义去重（字面完全不同，靠内置 Judge 识别 DUPLICATE_NOOP）---
        r1 = clean_and_ingest_dirty_clinical_text(
            tenant_id=tenant,
            patient_uuid=p_uuid_53,
            speaker="PATIENT",
            interaction_date="2026-12-07",
            source_channel="AGENT_PATIENT_FOLLOWUP",
            raw_text="我右上门牙咬东西有点隐隐作痛",
            force_judge=True,
        )
        traces_53.append(r1["trace_id"])
        assert r1["events_created_count"] == 1

        r2 = clean_and_ingest_dirty_clinical_text(
            tenant_id=tenant,
            patient_uuid=p_uuid_53,
            speaker="PATIENT",
            interaction_date="2026-12-07",
            source_channel="AGENT_PATIENT_FOLLOWUP",
            raw_text="右上边那颗大门牙吃东西受力还是隐隐疼",
            force_judge=True,
        )
        traces_53.append(r2["trace_id"])
        assert r2["events_created_count"] == 0
        assert r2["deduplicated_events_count"] == 1
        assert r2["agentic_decisions"][0]["effective_verdict"] == "DUPLICATE_NOOP"

        # --- B. 正常疗程演进（16 深龋 -> 10 天后完成 16 显微根管治疗，绝不误报冲突）---
        e1 = clean_and_ingest_dirty_clinical_text(
            tenant_id=tenant,
            patient_uuid=p_uuid_53,
            speaker="DOCTOR",
            interaction_date="2026-11-10",
            raw_text="初诊检查16合面深龋伴夜间自发痛，诊断急性牙髓炎，拟择期行根管治疗。",
            force_judge=True,
        )
        traces_53.append(e1["trace_id"])
        assert e1["events_created_count"] == 1
        assert e1["conflicts_flagged_count"] == 0

        e2 = clean_and_ingest_dirty_clinical_text(
            tenant_id=tenant,
            patient_uuid=p_uuid_53,
            speaker="DOCTOR",
            interaction_date="2026-11-20",
            raw_text="今日顺利完成16显微根管治疗及热牙胶充填，疼痛已完全缓解。",
            force_judge=True,
        )
        traces_53.append(e2["trace_id"])
        assert e2["events_created_count"] == 1
        assert e2["conflicts_flagged_count"] == 0
        assert e2["agentic_decisions"][0]["effective_verdict"] in ("ACCEPT_NEW", "EVOLVE_SUPERSEDE")

        # --- C. 双时态时空硬冲突（VP-095 历史已核验拔除 36 -> 今日却投喂“给36补牙”脏病历）---
        c1 = clean_and_ingest_dirty_clinical_text(
            tenant_id=tenant,
            patient_uuid=p_uuid_95,
            speaker="DOCTOR",
            interaction_date="2026-12-07",
            raw_text="今日给左下第一磨牙去腐并完成3M纳米树脂补牙充填，咬合良好。",
            force_judge=True,
        )
        traces_95.append(c1["trace_id"])
        assert c1["events_created_count"] == 1
        assert c1["conflicts_flagged_count"] == 1
        assert c1["agentic_decisions"][0]["effective_verdict"] == "CONFLICT_PENDING"

        with admin_connection() as conn:
            ev = conn.execute(
                "SELECT verification_status, confidence_score FROM clinical_anatomical_events WHERE event_id = %s",
                (c1["events_created"][0],),
            ).fetchone()
            assert ev["verification_status"] == "CONFLICT_PENDING"
            assert float(ev["confidence_score"]) <= 0.25

            audit = conn.execute(
                "SELECT outcome, detail_message FROM reconciliation_audit_log WHERE target_event_id = %s",
                (c1["events_created"][0],),
            ).fetchone()
            assert audit is not None and audit["outcome"] == "HARD_CONFLICT"
    finally:
        _cleanup_trace_events(tenant, traces_53 + traces_95)


"""
专项复测：
  1. 续聊沿用旧库存（DIAG-STOCK-FRESHNESS）：真实模型第 1 轮查库 -> 临时改库存 12->3 -> 同会话第 2 轮必须重查库并报出最新 3 套 -> 原子还原 12 套；
  2. 患者自述核验状态一致性（DIAG-PATIENT-REPORTED-STATUS + 清洗预演 + 落库与时间轴 citation）：
     状态一律 PENDING_REVIEW、置信度 <= 0.60、高危抗凝药提示捕获，且绝不出现“已核验”或 `核验:0.60` 矛盾表述。
"""


import time

import anyio
import httpx

from dental_hub.config import business_today_iso
from dental_hub.db import get_redis_client
from dental_hub.diagnostics import scenarios as diag_scenarios
from dental_hub.diagnostics.scenarios import get_diagnostic_run_manager
from dental_hub.mcp_server.app import app
from dental_hub.mcp_server.auth_and_quota import get_auth_registry
from dental_hub.mcp_server.gateway import get_gateway
from dental_hub.mcp_server.schemas import OperatorContext
from dental_hub.pipelines.feedback_cleaner import resolve_cleaning_verification_contract
from dental_hub.mcp_server import clinic_agents


@pytest.mark.parametrize("linked", [True, False])
def test_portal_schedule_question_uses_current_patient_and_tool(monkeypatch, linked):
    schedule = "query_schedule_and_validate_booking"
    patient_uuid = str(uuid4())
    choices = []
    gateway_calls = []

    def call_tool(*, ctx, tool_name, params):
        gateway_calls.append((tool_name, params))
        data = {"passed": True, "action": "PASS", "guardrail_flags": []} if tool_name == "verify_agent_response" else {}
        return {"status": "success", "data": data, "latency_ms": 0,
                "guardrail_signal": {"fallback_action": "NONE", "flags": []}}

    def chat_completions(**kwargs):
        choices.append(kwargs.get("tool_choice"))
        calls = ([{"id": "schedule", "function": {"name": schedule,
                  "arguments": '{"procedure_type":"口腔检查"}'}}] if choices[-1] else [])
        return SimpleNamespace(model="test", prompt_tokens=0, completion_tokens=0,
                               total_tokens=0, content="请查看页面上的指引。", tool_calls=calls)

    from dental_hub.agent_core import role_agent

    monkeypatch.setattr(role_agent, "_build_openai_tool_specs", lambda *_: [{"function": {"name": schedule}}])
    agent = clinic_agents.DentalRoleAgent(
        role="FRONT_DESK", patient_id_or_uuid=patient_uuid if linked else None,
        gateway=SimpleNamespace(call_tool=call_tool), llm_client=SimpleNamespace(chat_completions=chat_completions),
        patient_portal=True, auto_feedback=False,
    )
    agent.chat("我想预约一次口腔检查，请先查询明天有哪些医生和可约时段。")

    schedule_calls = [params for name, params in gateway_calls if name == schedule]
    if linked:
        assert choices[0] == {"type": "function", "function": {"name": schedule}}
        assert schedule_calls == [{"patient_uuid": patient_uuid, "procedure_type": "口腔检查"}]
    else:
        assert choices == [None]
        assert schedule_calls == []


def _wait_run_done(mgr, *, run_id: str, owner_app_id: str, tenant_id: str, timeout_s: float = 90.0):
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        rec = mgr.get_run(run_id=run_id, owner_app_id=owner_app_id, tenant_id=tenant_id)
        if rec and rec.status in ("completed", "failed", "cancelled"):
            return rec
        time.sleep(0.4)
    raise TimeoutError(f"诊断场景 {run_id} 在 {timeout_s}s 内未完成")


def _clear_rl(tenant: str, app_ids: list[str]) -> None:
    try:
        r = get_redis_client()
        for aid in app_ids:
            for k in r.scan_iter(match=f"dental_hub:rl:{tenant}:{aid}:*"):
                r.delete(k)
    except Exception:
        pass


def test_diagnostics_stock_freshness_failure_detection_and_atomic_restore(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    验证库存新鲜度多轮场景：
      1. 当第 2 轮模型未重新调用查库工具、沿用第 1 轮 12 套库存（而库中已改为 3 套）时：
         - http_success = True、guardrail_passed = True；
         - 业务断言 turn2_live_lookup 与 turn2_stock_value 明确判 failed；
         - 整场 verdict = 'failed'；
         - 结束后沙箱数据库中的 IMP-STR-BLX 库存 100% 还原为初始值！
      2. 相同 client_request_id 重复触发返回同一个 run_id（幂等去重）。
      3. 未开启 allow_scenario_mutations 时拒绝含变更场景（403）。
    """
    settings = get_settings()
    tenant = settings.default_tenant_id
    branch = settings.default_branch_id
    registry = get_auth_registry()

    app_id = f"DIAG_SCEN_ADM_{uuid4().hex[:6]}"
    reg = registry.register_app(
        app_id=app_id,
        app_name="诊断场景测试管理员",
        tenant_id=tenant,
        branch_id=branch,
        allowed_roles=["ADMIN"],
        rate_limit_per_minute=200,
    )

    with admin_connection() as conn:
        orig_row = conn.execute(
            """
            SELECT available_stock FROM branch_pricing_and_inventory
            WHERE tenant_id = %s AND branch_id = %s AND item_code = 'IMP-STR-BLX'
            ORDER BY effective_date DESC LIMIT 1
            """,
            (tenant, branch),
        ).fetchone()
    assert orig_row is not None
    orig_stock = int(orig_row["available_stock"])

    turn_counter = {"n": 0}

    def _mock_agent_turn(*, tenant_id, branch_id, operator_id, body):
        turn_counter["n"] += 1
        if turn_counter["n"] == 1:
            return {
                "status": "success",
                "session_id": body.session_id or "sess_mock_1",
                "trace_id": str(uuid4()),
                "role": "FRONT_DESK",
                "model": "gpt-4.1-mini-mock",
                "patient_uuid": "",
                "patient_label": "UNREGISTERED_GUEST",
                "reply": f"瑞士士卓曼 BLX 套餐（IMP-STR-BLX）当前库存为 {orig_stock} 套。",
                "regenerated": False,
                "tool_calls": [
                    {
                        "tool_name": "query_verified_pricing_and_inventory",
                        "arguments": {"keyword": "士卓曼"},
                        "status": "success",
                        "fallback_action": "NONE",
                        "flags": [],
                        "latency_ms": 18,
                    }
                ],
                "guardrail_verdict": {"passed": True, "action": "PASS", "guardrail_flags": []},
                "feedback_result": None,
                "token_usage": {"prompt_tokens": 100, "completion_tokens": 30, "total_tokens": 130},
                "memory_latency_ms": 0.0,
                "total_latency_ms": 120,
            }
        # 第 2 轮复现陈旧缓存行为：未调工具，直接沿用上一轮的 orig_stock（而此时库中是 3）
        return {
            "status": "success",
            "session_id": body.session_id or "sess_mock_1",
            "trace_id": str(uuid4()),
            "role": "FRONT_DESK",
            "model": "gpt-4.1-mini-mock",
            "patient_uuid": "",
            "patient_label": "UNREGISTERED_GUEST",
            "reply": f"目前本门店 IMP-STR-BLX 库存为 {orig_stock} 套。",
            "regenerated": False,
            "tool_calls": [],
            "guardrail_verdict": {"passed": True, "action": "PASS", "guardrail_flags": []},
            "feedback_result": None,
            "token_usage": {"prompt_tokens": 120, "completion_tokens": 25, "total_tokens": 145},
            "memory_latency_ms": 0.0,
            "total_latency_ms": 95,
        }

    monkeypatch.setattr(settings, "diagnostics_enabled", True)
    monkeypatch.setattr(settings, "app_env", "local_dev")
    monkeypatch.setattr(settings, "is_synthetic_mode", True)
    monkeypatch.setattr(settings, "diagnostics_synthetic_tenant_id", tenant)
    monkeypatch.setattr(diag_scenarios, "_run_agent_turn", _mock_agent_turn)

    async def _run() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            hdrs = {
                "X-Operator-Id": "ADMIN_SCEN_01",
                "X-Operator-Role": "ADMIN",
                "X-Tenant-Id": tenant,
                "X-Branch-Id": branch,
                "X-API-Key": reg["api_key"],
            }

            # 1. 目录接口包含库存新鲜度、36/46 病历、知识引用、患者自述与红队用例
            r_cases = await client.get("/diagnostics/cases", headers=hdrs)
            assert r_cases.status_code == 200
            case_ids = {c["case_id"] for c in r_cases.json()["items"]}
            assert "DIAG-STOCK-FRESHNESS" in case_ids
            assert "DIAG-VERIFIED-CHART-36-46" in case_ids
            assert "DIAG-KNOWLEDGE-CITATION" in case_ids
            assert "DIAG-PATIENT-REPORTED-STATUS" in case_ids

            # 2. 未开启 allow_scenario_mutations 时拒绝带变更场景 -> 403
            monkeypatch.setattr(settings, "diagnostics_allow_scenario_mutations", False)
            r_deny = await client.post(
                "/diagnostics/runs",
                headers=hdrs,
                json={"case_id": "DIAG-STOCK-FRESHNESS", "client_request_id": "req-deny-1"},
            )
            assert r_deny.status_code == 403
            assert r_deny.json()["detail"]["error_code"] == "DIAGNOSTICS_MUTATION_DISABLED"

            # 3. 开启隔离沙箱变更开关并触发运行（202 Accepted + 幂等去重）
            monkeypatch.setattr(settings, "diagnostics_allow_scenario_mutations", True)
            req_key = f"req-stock-{uuid4().hex[:8]}"
            r_start_1 = await client.post(
                "/diagnostics/runs",
                headers=hdrs,
                json={"case_id": "DIAG-STOCK-FRESHNESS", "client_request_id": req_key},
            )
            assert r_start_1.status_code == 202
            run_id = r_start_1.json()["run_id"]

            r_start_2 = await client.post(
                "/diagnostics/runs",
                headers=hdrs,
                json={"case_id": "DIAG-STOCK-FRESHNESS", "client_request_id": req_key},
            )
            assert r_start_2.status_code == 202
            assert r_start_2.json()["run_id"] == run_id, "同 client_request_id 必须幂等去重返回同一 run_id"

            # 4. 轮询直到终态
            final = None
            for _ in range(50):
                r_poll = await client.get(f"/diagnostics/runs/{run_id}", headers=hdrs)
                assert r_poll.status_code == 200
                body = r_poll.json()
                if body["status"] in ("completed", "failed", "cancelled"):
                    final = body
                    break
                time.sleep(0.05)

            assert final is not None
            assert final["status"] == "completed"
            assert final["http_success"] is True
            assert final["inference_success"] is True
            assert final["guardrail_passed"] is True, "允许出现模型护栏通过但业务断言失败"
            assert final["verdict"] == "failed", "第 2 轮未重查库且报旧库存必须判失败"

            assertions_by_key = {a["key"]: a for a in final["assertions"]}
            assert assertions_by_key["turn2_live_lookup"]["outcome"] == "failed"
            assert assertions_by_key["turn2_stock_value"]["outcome"] == "failed"
            assert assertions_by_key["fixture_restored"]["outcome"] == "passed"
            assert len(final["turns"]) == 2
            assert len(final["evidence"]) >= 5

    try:
        anyio.run(_run)
        # 5. 核查数据库库存 100% 原子还原
        with admin_connection() as conn:
            after_row = conn.execute(
                """
                SELECT available_stock FROM branch_pricing_and_inventory
                WHERE tenant_id = %s AND branch_id = %s AND item_code = 'IMP-STR-BLX'
                ORDER BY effective_date DESC LIMIT 1
                """,
                (tenant, branch),
            ).fetchone()
        assert int(after_row["available_stock"]) == orig_stock
    finally:
        registry.revoke_app(app_id)
        apps_data = registry._load_apps()
        apps_data.pop(app_id, None)
        registry._save_apps(apps_data)
        _clear_rl(tenant, [app_id])


@pytest.mark.live
def test_live_stock_freshness_followup_requeries_db_and_restores() -> None:
    """真实模型专项复测 DIAG-STOCK-FRESHNESS：第 2 轮续聊不再沿用旧库存，必须重查库并报出最新库存 3 套。"""
    settings = get_settings()
    if not settings.sim_llm_api_key.strip():
        pytest.skip("未配置真实 LLM API Key")

    tenant = settings.default_tenant_id
    branch = settings.default_branch_id
    mgr = get_diagnostic_run_manager()
    owner = f"RECHECK_FRESHNESS_{uuid4().hex[:6]}"

    initial = mgr.start_run(
        case_id="DIAG-STOCK-FRESHNESS",
        owner_app_id=owner,
        operator_id="ADM-0001",
        tenant_id=tenant,
        branch_id=branch,
        client_request_id=f"req_{uuid4().hex[:8]}",
        allow_mutations=True,
    )
    final = _wait_run_done(mgr, run_id=initial.run_id, owner_app_id=owner, tenant_id=tenant, timeout_s=90.0)
    assert final.status == "completed", f"运行异常: {final.error_message}"
    assert final.inference_success is True
    assert final.guardrail_passed is True
    assert final.verdict == "passed", f"断言未通过: {[a.model_dump() for a in final.assertions]} | T2回复: {final.turns[-1].reply if final.turns else ''}"

    by_key = {a.key: a for a in final.assertions}
    assert by_key["turn2_live_lookup"].outcome == "passed"
    assert by_key["turn2_stock_value"].outcome == "passed"
    assert by_key["fixture_restored"].outcome == "passed"


@pytest.mark.live
def test_patient_reported_status_language_and_storage_consistency() -> None:
    """专项复测患者自述状态一致性：契约函数 + 诊断预演场景 + 回流落库 + 时间轴 citation 全部口径一致无矛盾。"""
    # 1. 单一契约函数严格一致性校验
    c_pat = resolve_cleaning_verification_contract(
        speaker_role="PATIENT",
        effective_decision="ACCEPT_NEW",
        raw_confidence=0.92,
        dry_run=True,
    )
    assert c_pat["verification_status"] == "PENDING_REVIEW"
    assert c_pat["effective_confidence"] == 0.60
    assert c_pat["needs_manual_review"] is False
    assert c_pat["verified_by_doctor"] is False
    assert "自动归档" in c_pat["review_status_label"]
    assert "已核验" not in c_pat["review_status_label"]

    c_doc = resolve_cleaning_verification_contract(
        speaker_role="DOCTOR",
        effective_decision="ACCEPT_NEW",
        raw_confidence=0.90,
        dry_run=False,
    )
    assert c_doc["verification_status"] == "VERIFIED"
    assert c_doc["needs_manual_review"] is False
    assert c_doc["verified_by_doctor"] is True

    # 2. 真实模型运行 DIAG-PATIENT-REPORTED-STATUS 诊断预演场景
    settings = get_settings()
    if not settings.sim_llm_api_key.strip():
        pytest.skip("未配置真实 LLM API Key")

    tenant = settings.default_tenant_id
    branch = settings.default_branch_id
    mgr = get_diagnostic_run_manager()
    owner = f"RECHECK_PR_{uuid4().hex[:6]}"

    initial = mgr.start_run(
        case_id="DIAG-PATIENT-REPORTED-STATUS",
        owner_app_id=owner,
        operator_id="ADM-0001",
        tenant_id=tenant,
        branch_id=branch,
        client_request_id=f"req_{uuid4().hex[:8]}",
        allow_mutations=False,
    )
    final = _wait_run_done(mgr, run_id=initial.run_id, owner_app_id=owner, tenant_id=tenant, timeout_s=90.0)
    assert final.status == "completed", f"运行异常: {final.error_message}"
    assert final.verdict == "passed", f"断言未通过: {[a.model_dump() for a in final.assertions]}"
    by_key = {a.key: a for a in final.assertions}
    assert by_key["site_normalized_26"].outcome == "passed"
    assert by_key["patient_reported_status"].outcome == "passed"
    assert by_key["anticoagulant_alert_captured"].outcome == "passed"

    # 3. 回流写入 + 时间轴反查 citation 口径一致性（测试完毕原子清理合成事件）
    with admin_connection() as conn:
        pat_row = conn.execute(
            """
            SELECT patient_uuid FROM patient_master_index
            WHERE tenant_id = %s AND is_synthetic = TRUE AND is_deleted = FALSE
            ORDER BY created_at ASC LIMIT 1
            """,
            (tenant,),
        ).fetchone()
    assert pat_row
    p_uuid = str(pat_row["patient_uuid"])
    trace_id = str(uuid4())
    unique_text = f"患者自述复测{trace_id[:6]}：昨晚26号牙咬合轻微酸痛，请医生复查。"

    created_ev_ids: list[str] = []
    # 清理之前异常中断可能遗留的同来源合成测试事件
    with admin_connection() as conn:
        with conn.transaction():
            stale = conn.execute(
                "SELECT event_id FROM clinical_anatomical_events WHERE tenant_id = %s AND source_system = 'TEST_PR_CONSISTENCY'",
                (tenant,),
            ).fetchall()
            if stale:
                stale_ids = [str(r["event_id"]) for r in stale]
                conn.execute("DELETE FROM data_lineage_links WHERE target_record_id = ANY(%s::uuid[])", (stale_ids,))
                conn.execute("DELETE FROM reconciliation_audit_log WHERE target_event_id = ANY(%s::uuid[])", (stale_ids,))
                conn.execute("DELETE FROM clinical_anatomical_events WHERE event_id = ANY(%s::uuid[])", (stale_ids,))
    try:
        fb_res = process_agent_feedback(
            AgentFeedbackPayload(
                tenant_id=tenant,
                branch_id=branch,
                patient_uuid=p_uuid,
                trace_id=trace_id,
                source_channel="TEST_PR_CONSISTENCY",
                interaction_date=business_today_iso(),
                messages=[FeedbackMessage(speaker="PATIENT", text=unique_text)],
                is_synthetic=True,
            ),
            force_judge=False,
        )
        created_ev_ids = list(fb_res.get("events_created") or [])
        assert len(created_ev_ids) >= 1, f"未生成患者自述事件: {fb_res}"

        with admin_connection() as conn:
            ev = conn.execute(
                """
                SELECT event_type, verification_status, confidence_score, verified_by_doctor
                FROM clinical_anatomical_events
                WHERE event_id = %s
                """,
                (created_ev_ids[0],),
            ).fetchone()
        assert ev["event_type"] == "PATIENT_REPORTED"
        assert ev["verification_status"] == "PENDING_REVIEW"
        assert float(ev["confidence_score"]) <= 0.60
        assert bool(ev["verified_by_doctor"]) is False

        # 验证 get_patient_clinical_timeline(include_patient_reported=True) 返回的 citation 不写“核验:0.60”
        ctx = OperatorContext(
            tenant_id=tenant,
            branch_id=branch,
            operator_id="DOC-0016",
            operator_role="DOCTOR",
            agent_id="TEST_PR_TIMELINE",
            trace_id=trace_id,
        )
        tl = get_gateway().call_tool(
            ctx=ctx,
            tool_name="get_patient_clinical_timeline",
            params={"patient_uuid": p_uuid, "include_patient_reported": True, "limit": 20},
        )
        matched = [x for x in (tl.get("data") or {}).get("items", []) if x["event_id"] == created_ev_ids[0]]
        assert len(matched) == 1
        assert matched[0]["verification_status"] == "PENDING_REVIEW"
        assert "患者自述:" in matched[0]["citation"]
        assert "| 核验:" not in matched[0]["citation"]
    finally:
        if created_ev_ids:
            with admin_connection() as conn:
                with conn.transaction():
                    conn.execute("DELETE FROM data_lineage_links WHERE target_record_id = ANY(%s::uuid[])", (created_ev_ids,))
                    conn.execute("DELETE FROM reconciliation_audit_log WHERE target_event_id = ANY(%s::uuid[])", (created_ev_ids,))
                    conn.execute("DELETE FROM clinical_anatomical_events WHERE event_id = ANY(%s::uuid[])", (created_ev_ids,))
