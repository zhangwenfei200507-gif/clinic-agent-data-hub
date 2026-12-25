"""
Step 5 核心模块 —— 受控语义工具网关与 6 步安全拦截链（Dental MCP Gateway）。
===================================================================================
8 大核心受控语义工具 + 2 项闭环配套能力：
  只读工具（5）：
    1. get_patient_memory_bundle           L1+L2 <200ms 记忆组装 + RBAC 动态裁剪
    2. get_patient_clinical_timeline       指定患者/牙位高置信度临床时间轴（强制可验证引用）
    3. query_verified_pricing_and_inventory 现行生效价目与库存（0% 旧价召回，空匹配 STRICT_REFUSAL）
    4. search_grounded_medical_sop         混合检索权威诊疗指南/SOP/FDA召回（低分熔断 STRICT_REFUSAL）
    5. query_schedule_and_validate_booking 前台客服预约全景校验（专科/拆线窗/孕期/高血压上午/时长/库存）
  受控写草稿工具（3，仅写 agent_action_drafts 绝不碰模拟 HIS 源库）：
    6. create_emr_draft                    医生病历草稿（FDI校验 + 禁忌症前置拦截）
    7. create_followup_draft               随访触达草稿（PII泄露检测 + 禁忌症前置拦截）
    8. create_appointment_draft            预约排班草稿（复用预约强校验 + Redis分布式防撞单锁）
  闭环配套入口（2）：
    9. submit_interaction_feedback         医患交互回流防自举清洗与 L1 刷新
   10. verify_agent_response               后置三道防幻觉总校验器（引用反查 + 权威金额 + 18条禁忌红牌）

统一 6 步安全拦截链：
  Step 1: 鉴权与 RBAC 工具白名单检查 -> Step 2: Pydantic 强类型入参校验 ->
  Step 3: RLS 事务上下文注入 -> Step 4: 参数化查询/受控草稿写入 ->
  Step 5: RBAC 裁剪与标准信封/引用/护栏信号封装 -> Step 6: 全链路落盘 agent_audit_traces。
"""

from __future__ import annotations

from datetime import date

from dental_hub.mcp_server.price_dispatch import current_batch
import json
import re
import time
from typing import Any, Callable
from uuid import UUID, uuid4

from pydantic import BaseModel, ValidationError

from dental_hub.config import business_today, business_today_iso
from dental_hub.config import get_settings
from dental_hub.db import canonical_sha256, get_redis_client, merge_monotonic_json_list, tenant_connection
from dental_hub.edge_privacy.deidentifier import desensitize_free_text, generalize_age, sanitize_audit_json
from dental_hub.edge_privacy.vault import LocalIdentityVault
from dental_hub.knowledge.hybrid_search import hybrid_search_knowledge
from dental_hub.knowledge.normalizer import get_normalizer
from dental_hub.mcp_server.guardrails import (
    run_post_generation_guardrails,
    verify_clinical_contraindications,
)
from dental_hub.mcp_server.schedule_validator import (
    normalize_procedure_type as normalize_procedure_type,
    validate_booking_and_query_schedule,
)
from dental_hub.mcp_server.schemas import (
    CleanClinicalExamInput,
    CleanDentalTwinFromXrayInput,
    CreateAppointmentDraftInput,
    CreateEmrDraftInput,
    CreateFollowupDraftInput,
    GetPatientClinicalTimelineInput,
    GetPatientMemoryBundleInput,
    OperatorContext,
    QueryPricingInventoryInput,
    QueryScheduleBookingInput,
    RegisterNewPatientIntakeInput,
    ReleaseDentalSnapshotInput,
    ResolvePatientDeliveryIdentityInput,
    ReviewActionDraftInput,
    RunClinicalAgentTurnInput,
    SaveDentalSnapshotInput,
    SearchMedicalSopInput,
    SubmitInteractionFeedbackInput,
    VerifyAgentResponseInput,
)
from dental_hub.memory import assemble_patient_memory_bundle
from dental_hub.knowledge.terminology import get_ontology_index
from dental_hub.memory import _build_l1_summary_text
from dental_hub.pipelines.feedback_cleaner import (
    AgentFeedbackPayload,
    FeedbackMessage,
    process_agent_feedback,
)

# RBAC 工具级最小权限矩阵（严禁前台/咨询师越权直读完整临床病历时间轴或写医生病历草稿）
TOOL_ALLOWED_ROLES: dict[str, frozenset[str]] = {
    "get_patient_memory_bundle": frozenset({"DOCTOR", "NURSE", "CONSULTANT", "FRONT_DESK", "ADMIN", "SYSTEM"}),
    "get_patient_clinical_timeline": frozenset({"DOCTOR", "NURSE", "ADMIN", "SYSTEM"}),
    "query_verified_pricing_and_inventory": frozenset({"DOCTOR", "NURSE", "CONSULTANT", "FRONT_DESK", "ADMIN", "SYSTEM"}),
    "search_grounded_medical_sop": frozenset({"DOCTOR", "NURSE", "CONSULTANT", "FRONT_DESK", "ADMIN", "SYSTEM"}),
    "query_schedule_and_validate_booking": frozenset({"FRONT_DESK", "CONSULTANT", "DOCTOR", "NURSE", "ADMIN", "SYSTEM"}),
    "create_emr_draft": frozenset({"DOCTOR", "ADMIN"}),
    "create_followup_draft": frozenset({"FRONT_DESK", "CONSULTANT", "NURSE", "DOCTOR", "ADMIN", "SYSTEM"}),
    "create_appointment_draft": frozenset({"FRONT_DESK", "CONSULTANT", "NURSE", "DOCTOR", "ADMIN"}),
    "submit_interaction_feedback": frozenset({"DOCTOR", "NURSE", "FRONT_DESK", "CONSULTANT", "ADMIN", "SYSTEM"}),
    "verify_agent_response": frozenset({"DOCTOR", "NURSE", "FRONT_DESK", "CONSULTANT", "ADMIN", "SYSTEM"}),
    "register_new_patient_intake": frozenset({"FRONT_DESK", "CONSULTANT", "DOCTOR", "NURSE", "ADMIN"}),
    # 阶段三新增收编的 7 个标准临床控制面工具
    "clean_dental_twin_from_xray": frozenset({"DOCTOR", "IMAGING", "ADMIN", "SYSTEM"}),
    "clean_clinical_exam": frozenset({"DOCTOR", "NURSE", "ADMIN", "SYSTEM"}),
    "save_dental_snapshot": frozenset({"DOCTOR", "IMAGING", "ADMIN"}),
    "release_dental_snapshot": frozenset({"DOCTOR", "ADMIN"}),
    "review_action_draft": frozenset({"DOCTOR", "ADMIN"}),
    "run_clinical_agent_turn": frozenset({"FRONT_DESK", "CONSULTANT", "DOCTOR", "ADMIN", "SYSTEM"}),
    "resolve_patient_delivery_identity": frozenset({"DOCTOR", "FRONT_DESK", "ADMIN", "SYSTEM"}),
}

TOOL_INPUT_MODELS: dict[str, type[BaseModel]] = {
    "get_patient_memory_bundle": GetPatientMemoryBundleInput,
    "get_patient_clinical_timeline": GetPatientClinicalTimelineInput,
    "query_verified_pricing_and_inventory": QueryPricingInventoryInput,
    "search_grounded_medical_sop": SearchMedicalSopInput,
    "query_schedule_and_validate_booking": QueryScheduleBookingInput,
    "create_emr_draft": CreateEmrDraftInput,
    "create_followup_draft": CreateFollowupDraftInput,
    "create_appointment_draft": CreateAppointmentDraftInput,
    "submit_interaction_feedback": SubmitInteractionFeedbackInput,
    "verify_agent_response": VerifyAgentResponseInput,
    "register_new_patient_intake": RegisterNewPatientIntakeInput,
    "clean_dental_twin_from_xray": CleanDentalTwinFromXrayInput,
    "clean_clinical_exam": CleanClinicalExamInput,
    "save_dental_snapshot": SaveDentalSnapshotInput,
    "release_dental_snapshot": ReleaseDentalSnapshotInput,
    "review_action_draft": ReviewActionDraftInput,
    "run_clinical_agent_turn": RunClinicalAgentTurnInput,
    "resolve_patient_delivery_identity": ResolvePatientDeliveryIdentityInput,
}


def _json_safe(obj: Any) -> Any:
    return json.loads(json.dumps(obj, ensure_ascii=False, default=str))


def _fetch_patient_risk_text_for_guardrail(tenant_id: str, patient_uuid: str) -> str:
    """经 RLS 读取患者全量风险特征（过敏史 + 基础病 + 高危警示），专供写草稿/后置禁忌红牌校验使用。"""
    with tenant_connection(tenant_id) as conn:
        row = conn.execute(
            """
            SELECT allergies, systemic_conditions, clinical_alerts, l1_profile_summary
            FROM patient_master_index
            WHERE patient_uuid = %s AND is_deleted = FALSE
            """,
            (patient_uuid,),
        ).fetchone()
    if not row:
        return ""
    return " ".join(
        [
            json.dumps(row["allergies"] or [], ensure_ascii=False),
            json.dumps(row["systemic_conditions"] or [], ensure_ascii=False),
            json.dumps(row["clinical_alerts"] or [], ensure_ascii=False),
            str(row["l1_profile_summary"] or ""),
        ]
    )


def _sanitize_audit_json_str(obj: Any, known_names: list[str] | None = None) -> tuple[str, int]:
    """经 Rust `dental-privacy::sanitize_json_str` 整棵 JSON 审计树原地脱敏，直接返回 JSON 字符串（省去多余 loads/dumps）与微秒耗时。"""
    t0 = time.perf_counter()
    safe_str, _ = sanitize_audit_json(obj, known_names=known_names)
    elapsed_us = int((time.perf_counter() - t0) * 1_000_000)
    return safe_str, elapsed_us


def _resolve_native_engine_info() -> tuple[str, str]:
    """返回当前生效的确定性内核标识与版本号（绝不硬编码降级状态）。"""
    try:
        manifest = get_ontology_index().manifest()
        engine = str(manifest.get("engine") or "unknown")
        if engine == "rust":
            engine = "rust_core"
        elif engine == "python":
            engine = "python_fallback"
        version = str(manifest.get("version") or "")
        return engine, version
    except Exception:
        return "unknown", ""


def worker_model_ms(data: dict[str, Any]) -> int | None:
    """每项决策的 latency_ms 累计了抽取、修复和仲裁的模型耗时。"""
    decisions = data.get("agentic_decisions")
    if not isinstance(decisions, list) or not decisions:
        return None
    total = 0
    for item in decisions:
        ms = item.get("latency_ms") if isinstance(item, dict) else None
        if type(ms) is not int or ms < 0:
            return None
        total += ms
    return total


def _business_timing(probe: dict[str, Any]) -> dict[str, Any]:
    engine = probe.get("engine")
    return {
        "native_engine": {"rust": "rust_core", "python": "python_fallback"}.get(engine, engine),
        "native_duration_us": probe.get("elapsed_us"),
    }


KNOWN_OBSERVED_VERSIONS = frozenset({"2026-07-28", "2025-03-26", "conflict", "unsupported"})


def normalize_observed_protocol_version(raw: str | None) -> str | None:
    """将请求声明的协议版本归一化为短枚举值，缺失返回 None，绝不存储任意外部长字符串。"""
    if raw is None:
        return None
    cleaned = str(raw).strip()
    if not cleaned:
        return None
    if cleaned in KNOWN_OBSERVED_VERSIONS:
        return cleaned
    return "unsupported"


def _write_audit_trace(
    *,
    ctx: OperatorContext,
    tool_name: str,
    tool_input: dict[str, Any],
    envelope: dict[str, Any],
    guardrail_flags: list[str],
    latency_ms: int,
    mcp_method: str | None = "tools/call",
    resource_uri: str | None = None,
    native_engine: str | None = None,
    native_version: str | None = None,
    native_duration_us: int | None = None,
    db_duration_ms: int | None = None,
    llm_duration_ms: int | None = None,
    span_id: str | None = None,
    db_connection: Any = None,
    requested_protocol_version: str | None = None,
    negotiated_protocol_version: str | None = None,
    version_source: str | None = None,
    validation_outcome: str | None = None,
    actual_native_engine: str | None = None,
    skip_native_scrub: bool = False,
) -> None:
    """Step 6：全链路审计落盘分区表 agent_audit_traces（经受限应用角色 + RLS + 全局 PII 兜底脱敏 + 真实观测元数据）。"""
    try:
        trace_uuid = UUID(ctx.trace_id)
    except ValueError:
        trace_uuid = uuid4()

    parent_uuid: UUID | None = None
    if ctx.parent_trace_id:
        try:
            parent_uuid = UUID(ctx.parent_trace_id)
        except ValueError:
            parent_uuid = None

    try:
        span_uuid = UUID(span_id) if span_id else uuid4()
    except ValueError:
        span_uuid = uuid4()

    if skip_native_scrub:
        safe_input_json = json.dumps(tool_input, ensure_ascii=False, default=str)
        safe_output_obj: Any = envelope
        scrub_in_us = 0
        scrub_out_us = 0
        safe_output_json: str | None = None
    else:
        # 若入参或返回体带有 patient_uuid，从本地 Vault 读取已知姓名用于审计文本兜底脱敏（绝不外传）
        known_names: list[str] = []
        raw_fn = tool_input.get("full_name") if isinstance(tool_input, dict) else None
        if isinstance(raw_fn, str) and raw_fn.strip() and not raw_fn.startswith("["):
            known_names.append(raw_fn.strip())
        p_uid = (
            (tool_input.get("patient_uuid") if isinstance(tool_input, dict) else None)
            or ((envelope.get("data") or {}).get("patient_uuid") if isinstance(envelope.get("data"), dict) else None)
        )
        if p_uid:
            try:
                restored = LocalIdentityVault().restore_pii_for_delivery(str(p_uid))
                if restored and restored.get("full_name"):
                    known_names.append(str(restored["full_name"]))
            except Exception:
                pass

        safe_input_json, scrub_in_us = _sanitize_audit_json_str(tool_input, known_names or None)

        # 受控身份还原工具的返回体包含待触达明文姓名，审计快照强制脱敏截断，确保 PG 0 明文 PII 红线！
        audit_envelope_raw: Any = envelope
        if tool_name == "resolve_patient_delivery_identity" and isinstance(envelope, dict) and isinstance(envelope.get("data"), dict):
            audit_envelope_raw = dict(envelope)
            data_copy = dict(envelope["data"])
            raw_items = data_copy.get("identities") or {}
            data_copy["identities"] = {
                str(k): {"delivered": bool((v or {}).get("found")), "full_name": "[VAULT_DELIVERY_REDACTED]"}
                for k, v in (raw_items.items() if isinstance(raw_items, dict) else [])
            }
            audit_envelope_raw["data"] = data_copy
        safe_output_json, scrub_out_us = _sanitize_audit_json_str(audit_envelope_raw, known_names or None)
        safe_output_obj = None

    eff_engine, eff_version = _resolve_native_engine_info()
    biz_native_us = max(0, int(native_duration_us)) if native_duration_us is not None else None
    scrub_native_us = max(0, int(scrub_in_us + scrub_out_us))
    total_native_us = (biz_native_us or 0) + scrub_native_us

    # 在审计快照中保留细分耗时结构，明确区分「业务原生计算」与「审计脱敏」，防止以审计脱敏冒充牙位解析
    timing_breakdown = {
        "native_business_us": biz_native_us,
        "native_audit_scrub_us": scrub_native_us,
        "native_business_engine": native_engine,
        "native_business_invoked": True if native_engine else (biz_native_us > 0 if biz_native_us is not None else None),
        "native_audit_scrub_invoked": not skip_native_scrub,
        # 兼容旧表 NOT NULL 列。快照保留实测零值及未采集的区别。
        "db_duration_ms": db_duration_ms,
        "llm_duration_ms": llm_duration_ms,
    }
    if safe_output_json is not None:
        stripped_out = safe_output_json.rstrip()
        if stripped_out.startswith("{") and stripped_out.endswith("}"):
            tb_frag = json.dumps(timing_breakdown, separators=(",", ":"))
            inner = stripped_out[:-1].rstrip()
            sep = "," if len(inner) > 1 else ""
            safe_output_json = f'{inner}{sep}"_timing_breakdown":{tb_frag}}}'
    elif isinstance(safe_output_obj, dict):
        safe_output_json = json.dumps({**safe_output_obj, "_timing_breakdown": timing_breakdown}, ensure_ascii=False, default=str)
    else:
        safe_output_json = json.dumps(safe_output_obj, ensure_ascii=False, default=str)

    # 真实观测版本与来源（绝不凭空推断请求声明版本）
    obs_req_ver = normalize_observed_protocol_version(
        requested_protocol_version if requested_protocol_version is not None else ctx.requested_protocol_version
    )
    obs_ver_src = version_source if version_source is not None else ctx.version_source
    if obs_ver_src is None:
        if ctx.transport in ("internal_mcp", "worker_mcp"):
            obs_ver_src = "internal_contract"
        elif obs_req_ver is not None:
            obs_ver_src = "request"
        else:
            obs_ver_src = "unknown"

    obs_outcome = validation_outcome if validation_outcome is not None else ctx.validation_outcome
    if obs_outcome is None:
        obs_outcome = "accepted" if obs_ver_src == "internal_contract" else "unknown"

    obs_neg_ver = (
        negotiated_protocol_version
        if negotiated_protocol_version is not None
        else (None if obs_outcome == "rejected" else ctx.negotiated_protocol_version)
    )
    if obs_neg_ver is None and obs_outcome == "accepted" and ctx.mcp_protocol_version:
        obs_neg_ver = ctx.mcp_protocol_version

    if actual_native_engine is not None:
        obs_actual_engine = actual_native_engine
    elif native_engine or not skip_native_scrub or total_native_us > 0:
        obs_actual_engine = native_engine or eff_engine
    else:
        obs_actual_engine = "not_invoked"

    # 兼容旧列：仅存真实观测值，拒绝或未调用时留 NULL，不再填误导性默认
    legacy_proto_ver = None if obs_outcome == "rejected" else obs_neg_ver
    legacy_engine = obs_actual_engine if obs_actual_engine in ("rust_core", "python_fallback") else None
    final_version = (native_version or (eff_version if legacy_engine == eff_engine else None) or None) if legacy_engine else None

    total_ms = max(0, int(latency_ms))
    eff_llm_ms = max(0, int(llm_duration_ms or 0))
    eff_db_ms = max(0, int(db_duration_ms or 0))

    sql_insert = """
        INSERT INTO agent_audit_traces (
            trace_id, parent_trace_id, span_id, tenant_id, branch_id,
            operator_id, operator_role, agent_id, tool_name,
            tool_input, tool_output_snapshot, guardrail_flags, latency_ms,
            transport, mcp_protocol_version, mcp_method, resource_uri,
            native_engine, native_version, native_duration_us, db_duration_ms, llm_duration_ms,
            requested_protocol_version, negotiated_protocol_version,
            version_source, validation_outcome, actual_native_engine
        ) VALUES (
            %s, %s, %s, %s, %s,
            %s, %s, %s, %s,
            %s::jsonb, %s::jsonb, %s::jsonb, %s,
            %s, %s, %s, %s,
            %s, %s, %s, %s, %s,
            %s, %s,
            %s, %s, %s
        )
    """
    sql_params = (
        trace_uuid,
        parent_uuid,
        span_uuid,
        ctx.tenant_id,
        ctx.branch_id,
        ctx.operator_id,
        ctx.operator_role,
        ctx.agent_id,
        tool_name,
        safe_input_json,
        safe_output_json,
        json.dumps(sorted(set(guardrail_flags)), ensure_ascii=False),
        total_ms,
        ctx.transport,
        legacy_proto_ver,
        mcp_method,
        resource_uri,
        legacy_engine,
        final_version,
        total_native_us,
        eff_db_ms,
        eff_llm_ms,
        obs_req_ver,
        obs_neg_ver,
        obs_ver_src,
        obs_outcome,
        obs_actual_engine,
    )
    group = current_batch(ctx.tenant_id, ctx.branch_id)
    if db_connection is not None:
        db_connection.execute(sql_insert, sql_params)
    elif group is not None:
        group.audit(sql_insert, sql_params)
    else:
        with tenant_connection(ctx.tenant_id) as conn:
            conn.execute(sql_insert, sql_params)


def write_mcp_audit_trace(
    *,
    ctx: OperatorContext,
    tool_name: str,
    tool_input: dict[str, Any],
    envelope: dict[str, Any],
    guardrail_flags: list[str] | None = None,
    latency_ms: int = 0,
    mcp_method: str = "resources/read",
    resource_uri: str | None = None,
    native_duration_us: int | None = None,
    db_duration_ms: int | None = None,
    llm_duration_ms: int | None = None,
    requested_protocol_version: str | None = None,
    negotiated_protocol_version: str | None = None,
    version_source: str | None = None,
    validation_outcome: str | None = None,
    actual_native_engine: str | None = None,
    skip_native_scrub: bool = False,
) -> None:
    """供 MCP resources/read、prompts/get、协议握手与协议拒绝事件复用的统一审计落盘入口。"""
    _write_audit_trace(
        ctx=ctx,
        tool_name=tool_name,
        tool_input=tool_input,
        envelope=envelope,
        guardrail_flags=list(guardrail_flags or []),
        latency_ms=latency_ms,
        mcp_method=mcp_method,
        resource_uri=resource_uri,
        native_duration_us=native_duration_us,
        db_duration_ms=db_duration_ms,
        llm_duration_ms=llm_duration_ms,
        requested_protocol_version=requested_protocol_version,
        negotiated_protocol_version=negotiated_protocol_version,
        version_source=version_source,
        validation_outcome=validation_outcome,
        actual_native_engine=actual_native_engine,
        skip_native_scrub=skip_native_scrub,
    )


def write_mcp_rejection_audit(
    *,
    ctx: OperatorContext,
    mcp_method: str | None,
    error_code: int,
    reason_code: str,
    reason_message: str,
    requested_protocol_version: str | None,
    version_source: str,
    param_keys: list[str] | None = None,
) -> None:
    """记录被 MCP 协议层拒绝的请求：仅记方法、参数键名与脱敏原因，严禁原样落盘敏感参数值。"""
    safe_method = (str(mcp_method).strip()[:32] if isinstance(mcp_method, str) and mcp_method.strip() else "invalid")
    safe_keys = sorted({str(k)[:48] for k in (param_keys or []) if isinstance(k, str)})[:20]
    try:
        _write_audit_trace(
            ctx=ctx,
            tool_name=f"protocol_reject:{safe_method}"[:64],
            tool_input={"param_keys": safe_keys, "redacted": True},
            envelope={
                "status": "rejected",
                "error_code": int(error_code),
                "reason_code": str(reason_code)[:48],
                "message": str(reason_message)[:200],
            },
            guardrail_flags=[f"MCP_REJECT_{str(reason_code)[:32].upper()}"],
            latency_ms=0,
            mcp_method=safe_method,
            resource_uri=None,
            native_duration_us=0,
            requested_protocol_version=requested_protocol_version,
            negotiated_protocol_version=None,
            version_source=version_source,
            validation_outcome="rejected",
            actual_native_engine="not_invoked",
            skip_native_scrub=True,
        )
    except Exception:
        pass


# =========================================================================
# 各原子工具核心实现
# =========================================================================

def _tool_get_patient_memory_bundle(ctx: OperatorContext, inp: GetPatientMemoryBundleInput) -> dict[str, Any]:
    bundle = assemble_patient_memory_bundle(
        tenant_id=ctx.tenant_id,
        patient_uuid=str(inp.patient_uuid),
        operator_role=ctx.operator_role,
        recent_limit=inp.recent_limit,
    )
    flags: list[str] = []
    if not bundle["found"]:
        flags.append("PATIENT_NOT_FOUND")
        return {
            "status": "success",
            "guardrail_signal": {
                "fallback_action": "STRICT_REFUSAL",
                "max_relevance_score": 0.0,
                "authoritative_numbers": [],
                "flags": flags,
            },
            "data": bundle,
        }
    if bundle["rbac_audit"]["rbac_redacted"]:
        flags.append("RBAC_RESTRICTED_REDACTED")
    return {
        "status": "success",
        "guardrail_signal": {
            "fallback_action": "NONE",
            "max_relevance_score": 1.0,
            "authoritative_numbers": [],
            "flags": flags,
        },
        "data": bundle,
    }


def _ensure_patient_warm_if_cold(tenant_id: str, patient_uuid: str) -> bool:
    """若目标老客处于 COLD 冷归档态，透明触发第 2 层秒级自动解冻回灌 PG 温层。"""
    with tenant_connection(tenant_id) as conn:
        row = conn.execute(
            "SELECT storage_tier FROM patient_master_index WHERE patient_uuid = %s AND is_deleted = FALSE",
            (patient_uuid,),
        ).fetchone()
    if row and row.get("storage_tier") == "COLD":
        from dental_hub.lifecycle import rehydrate_cold_patient

        reh = rehydrate_cold_patient(tenant_id=tenant_id, patient_uuid=patient_uuid)
        return bool(reh.get("rehydrated"))
    return False


def _tool_get_patient_clinical_timeline(ctx: OperatorContext, inp: GetPatientClinicalTimelineInput) -> dict[str, Any]:
    settings = get_settings()
    rehydrated = _ensure_patient_warm_if_cold(ctx.tenant_id, str(inp.patient_uuid))
    with tenant_connection(ctx.tenant_id) as conn:
        if inp.include_patient_reported:
            ev_filter = (
                "((e.verification_status IN ('VERIFIED', 'EXTRACTED') AND e.confidence_score >= %s AND e.event_type <> 'PATIENT_REPORTED') "
                "OR (e.event_type = 'PATIENT_REPORTED' AND e.verification_status IN ('EXTRACTED', 'PENDING_REVIEW')))"
            )
        else:
            ev_filter = "(e.verification_status = 'VERIFIED' AND e.confidence_score >= %s AND e.event_type <> 'PATIENT_REPORTED')"

        sql = f"""
            SELECT
                e.event_id, e.encounter_id, e.encounter_date, e.attending_doctor_id,
                e.anatomical_site, e.event_type, e.standard_code, e.raw_description,
                e.structured_attributes, e.sensitivity_level, e.confidence_score,
                e.verification_status, e.verified_by_billing, e.verified_by_doctor,
                l.raw_id, l.raw_payload_sha256, l.evidence_quote, l.char_start, l.char_end
            FROM clinical_anatomical_events e
            LEFT JOIN LATERAL (
                SELECT raw_id, raw_payload_sha256, evidence_quote, char_start, char_end
                FROM data_lineage_links
                WHERE target_table = 'clinical_anatomical_events'
                  AND target_record_id = e.event_id
                LIMIT 1
            ) l ON TRUE
            WHERE e.patient_uuid = %s
              AND {ev_filter}
              AND (%s::text IS NULL OR e.anatomical_site = %s)
            ORDER BY e.encounter_date DESC, e.created_at DESC
            LIMIT %s
        """
        rows = conn.execute(
            sql,
            (str(inp.patient_uuid), settings.min_clinical_confidence, inp.anatomical_site, inp.anatomical_site, inp.limit),
        ).fetchall()

        # 顺带查该患者关联的脱敏影像资产索引
        media_rows = conn.execute(
            """
            SELECT asset_id, modality, study_date, object_storage_key, ai_findings_summary
            FROM clinical_media_assets
            WHERE patient_uuid = %s
            ORDER BY study_date DESC
            LIMIT 10
            """,
            (str(inp.patient_uuid),),
        ).fetchall()

    items: list[dict[str, Any]] = []
    for r in rows:
        raw_short = str(r["raw_id"])[:8] if r["raw_id"] else "unknown"
        conf = float(r["confidence_score"])
        is_verified_clinical = r["verification_status"] == "VERIFIED" and r["event_type"] != "PATIENT_REPORTED"
        status_tag = f"核验:{conf:.2f}" if is_verified_clinical else f"患者自述:{conf:.2f}"
        items.append(
            {
                "event_id": str(r["event_id"]),
                "encounter_id": r["encounter_id"],
                "encounter_date": r["encounter_date"].isoformat() if isinstance(r["encounter_date"], date) else str(r["encounter_date"]),
                "attending_doctor_id": r["attending_doctor_id"],
                "anatomical_site": r["anatomical_site"],
                "event_type": r["event_type"],
                "standard_code": r["standard_code"],
                "description": r["raw_description"],
                "structured_attributes": r["structured_attributes"] or {},
                "sensitivity_level": r["sensitivity_level"],
                "confidence_score": conf,
                "verification_status": r["verification_status"],
                "verified_by_billing": bool(r["verified_by_billing"]),
                "verified_by_doctor": bool(r["verified_by_doctor"]),
                "raw_id": str(r["raw_id"]) if r["raw_id"] else None,
                "raw_payload_sha256": r["raw_payload_sha256"],
                "evidence_quote": r["evidence_quote"],
                "char_span": [r["char_start"], r["char_end"]],
                "citation": f"[依据: {r['encounter_id']} | site:{r['anatomical_site']} | raw:{raw_short} | {status_tag}]",
            }
        )

    media_assets = [
        {
            "asset_id": str(m["asset_id"]),
            "modality": m["modality"],
            "study_date": m["study_date"].isoformat() if isinstance(m["study_date"], date) else str(m["study_date"]),
            "object_storage_key": m["object_storage_key"],
            "ai_findings_summary": m["ai_findings_summary"],
        }
        for m in media_rows
    ]

    fallback = "STRICT_REFUSAL" if not items else "NONE"
    flags = ["EMPTY_TIMELINE_STRICT_REFUSAL"] if not items else []
    if rehydrated:
        flags.append("AUTO_REHYDRATED_FROM_COLD")
    return {
        "status": "success",
        "guardrail_signal": {
            "fallback_action": fallback,
            "max_relevance_score": 1.0 if items else 0.0,
            "authoritative_numbers": [],
            "flags": flags,
        },
        "data": {
            "patient_uuid": str(inp.patient_uuid),
            "filtered_anatomical_site": inp.anatomical_site,
            "items": items,
            "media_assets": media_assets,
        },
    }


def _tool_query_verified_pricing_and_inventory(ctx: OperatorContext, inp: QueryPricingInventoryInput) -> dict[str, Any]:
    timing = {}
    # 强制 is_active = TRUE 且 effective_date <= CURRENT_DATE，确保 2025 过期价（v1.0）0% 召回！
    clauses = ["branch_id = %s", "is_active = TRUE", "effective_date <= CURRENT_DATE"]
    params: list[Any] = [ctx.branch_id]

    if inp.implant_packages_only:
        clauses.append("category = 'IMPLANT' AND item_name LIKE %s")
        params.append("%种植体套餐%")
    if inp.item_code:
        clauses.append("item_code = %s")
        params.append(inp.item_code.strip())
    if inp.category:
        clauses.append("UPPER(category) = UPPER(%s)")
        params.append(inp.category.strip())
    if inp.keyword:
        # 清洗常见通用口语后缀，并按中英文/数字边界拆分为精确词元，避免 "瑞士士卓曼BLX种植体" 因连写漏命中
        raw_kw = inp.keyword.strip()
        # 只将完整的项目别名归一到门店价目关键词，保留品牌与型号约束。
        ontology = get_ontology_index()
        lookup = ontology.lookup(raw_kw)
        timing = _business_timing(lookup)
        for hit in lookup["matches"]:
            if hit["system"] != "DENTAL_PROC":
                continue
            proc = ontology.procedures[hit["code"]]
            if raw_kw in [hit["code"], proc["display_name_zh"], *proc["aliases"]]:
                raw_kw = {"PROC_PREV_PROPHYLAXIS": "洁治", "PROC_ROOT_CANAL": "根管治疗"}.get(hit["code"], raw_kw)
                break
        cleaned_kw = re.sub(
            r"(?:种植体套餐|种植体|种植牙|植体|全瓷冠|牙冠|套餐|多少钱|价格|报价|费用|一颗|单颗|大概|估算)",
            " ",
            raw_kw,
        )
        # 拆出英文型号（如 BLX / BLT / PCC / TS3 / Z350）与连续中文片段
        tokens: list[str] = []
        for seg in re.split(r"[\s,，/、\(\)（）]+", cleaned_kw):
            if not seg:
                continue
            for part in re.findall(r"[A-Za-z0-9\.\-\+]+|[\u4e00-\u9fff]+", seg):
                if len(part) >= 1 and part not in tokens:
                    tokens.append(part)
        # 若中文片段包含国家前缀（如 "瑞士士卓曼" -> "瑞士" + "士卓曼"），顺手拆开以兼容仅写品牌名或带国家名
        expanded_tokens: list[str] = []
        for tok in tokens:
            m_country = re.match(r"^(瑞士|瑞典|韩国|美国|德国|国产)(.{2,})$", tok)
            if m_country:
                expanded_tokens.extend([m_country.group(1), m_country.group(2)])
            else:
                expanded_tokens.append(tok)
        search_tokens = expanded_tokens or [raw_kw]
        for tok in search_tokens:
            clauses.append(
                "(item_name ILIKE %s OR COALESCE(brand, '') ILIKE %s OR COALESCE(spec_model, '') ILIKE %s OR item_code ILIKE %s)"
            )
            like = f"%{tok}%"
            params.extend([like, like, like, like])

    sql = f"""
        SELECT
            record_id, branch_id, category, item_code, item_name, brand, spec_model,
            standard_price, promo_price, promo_valid_until, available_stock,
            safety_stock_threshold, price_version, effective_date
        FROM branch_pricing_and_inventory
        WHERE {' AND '.join(clauses)}
        ORDER BY category, item_code
        LIMIT %s
    """
    params.append(inp.limit)

    group = current_batch(ctx.tenant_id, ctx.branch_id)
    if group is not None:
        rows = group.select(sql, tuple(params))
    else:
        with tenant_connection(ctx.tenant_id) as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()

    items: list[dict[str, Any]] = []
    auth_numbers: list[dict[str, Any]] = []
    today = business_today()

    for r in rows:
        std_p = float(r["standard_price"])
        promo_p = float(r["promo_price"]) if r["promo_price"] is not None else None
        promo_valid = r["promo_valid_until"]
        promo_active = promo_p is not None and (promo_valid is None or promo_valid >= today)
        eff_price = promo_p if promo_active else std_p

        auth_numbers.append({"label": f"{r['item_name']}(现行价)", "value": eff_price, "unit": "CNY", "item_code": r["item_code"]})
        if std_p != eff_price:
            auth_numbers.append({"label": f"{r['item_name']}(标准挂牌价)", "value": std_p, "unit": "CNY", "item_code": r["item_code"]})

        stock = r["available_stock"]
        stock_status = (
            "SERVICE"
            if stock is None
            else ("OUT_OF_STOCK" if stock <= 0 else ("LOW_STOCK" if stock <= r["safety_stock_threshold"] else "IN_STOCK"))
        )

        items.append(
            {
                "record_id": str(r["record_id"]),
                "branch_id": r["branch_id"],
                "category": r["category"],
                "item_code": r["item_code"],
                "item_name": r["item_name"],
                "brand": r["brand"],
                "spec_model": r["spec_model"],
                "standard_price": std_p,
                "promo_price": promo_p if promo_active else None,
                "effective_price": eff_price,
                "promo_valid_until": promo_valid.isoformat() if isinstance(promo_valid, date) else None,
                "available_stock": stock,
                "stock_status": stock_status,
                "price_version": r["price_version"],
                "citation": f"[依据: 院内现行价目表 {r['price_version']} | {r['item_code']} | 现行价:{eff_price:.2f}元]",
            }
        )

    if not items:
        return {
            "status": "success",
            "guardrail_signal": {
                "fallback_action": "STRICT_REFUSAL",
                "max_relevance_score": 0.0,
                "authoritative_numbers": [],
                "flags": ["PRICING_NOT_FOUND_STRICT_REFUSAL"],
            },
            "data": {"items": [], "message": "本院现行有效价目表中未查询到匹配品牌或项目，严禁编造报价。"},
            "_telemetry": timing,
        }

    return {
        "status": "success",
        "guardrail_signal": {
            "fallback_action": "NONE",
            "max_relevance_score": 1.0,
            "authoritative_numbers": auth_numbers,
            "flags": [],
        },
        "data": {"items": items},
        "_telemetry": timing,
    }


def _tool_search_grounded_medical_sop(ctx: OperatorContext, inp: SearchMedicalSopInput) -> dict[str, Any]:
    res = hybrid_search_knowledge(
        tenant_id=ctx.tenant_id,
        query=inp.query,
        doc_type=inp.doc_type,
        clinical_category=inp.clinical_category,
        top_k=inp.top_k,
        min_score_threshold=inp.min_score_threshold,
    )
    gs = res["guardrail_signal"]
    flags = list(gs.get("flags") or [])
    if gs["fallback_action"] == "STRICT_REFUSAL":
        flags.append("SOP_STRICT_REFUSAL")
    data = {"query": inp.query, "items": res["items"]}
    terms = res.get("terminology") or {}
    if inp.include_terms:
        terms = terms or get_ontology_index().lookup(inp.query)
        data["terminology"] = terms
        if gs["fallback_action"] == "STRICT_REFUSAL":
            data["terminology"]["matches"] = []
    return {
        "status": "success",
        "guardrail_signal": {
            "fallback_action": gs["fallback_action"],
            "max_relevance_score": gs["max_relevance_score"],
            "authoritative_numbers": [],
            "flags": flags,
        },
        "data": data,
        "_telemetry": _business_timing(terms),
    }


def _tool_query_schedule_and_validate_booking(ctx: OperatorContext, inp: QueryScheduleBookingInput) -> dict[str, Any]:
    res = validate_booking_and_query_schedule(
        tenant_id=ctx.tenant_id,
        branch_id=ctx.branch_id,
        patient_uuid=str(inp.patient_uuid),
        procedure_type=inp.procedure_type,
        doctor_id=inp.doctor_id,
        doctor_name=inp.doctor_name,
        requested_date=inp.requested_date,
        requested_start_time=inp.requested_start_time,
        duration_minutes=inp.duration_minutes,
        material_item_code=inp.material_item_code,
        patient_reported_note=inp.patient_reported_note,
        future_only=ctx.operator_id == "CLINIC_FRONT_DESK_APP",
    )
    block_codes = [b["code"] for b in res["blocking_reasons"]]
    warn_codes = [w["code"] for w in res["warnings"]]
    flags = sorted(set(block_codes + warn_codes))
    fallback = "HARD_BLOCK" if not res["is_bookable"] else "NONE"
    return {
        "status": "success",
        "guardrail_signal": {
            "fallback_action": fallback,
            "max_relevance_score": 1.0,
            "authoritative_numbers": [],
            "flags": flags,
        },
        "data": res,
    }


def _tool_create_emr_draft(ctx: OperatorContext, inp: CreateEmrDraftInput) -> dict[str, Any]:
    patient_uuid_str = str(inp.patient_uuid)
    risk_text = _fetch_patient_risk_text_for_guardrail(ctx.tenant_id, patient_uuid_str)
    if not risk_text:
        return {
            "status": "blocked",
            "guardrail_signal": {
                "fallback_action": "STRICT_REFUSAL",
                "max_relevance_score": 0.0,
                "authoritative_numbers": [],
                "flags": ["PATIENT_NOT_FOUND"],
            },
            "data": {"message": "当前租户下未找到目标患者，禁止生成病历草稿。"},
        }

    # 前置安全拦截 1：18 条禁忌红牌检查（覆盖病历正文与拟开处方药物）
    combined_proposal = f"{inp.clinical_note} {' '.join(inp.prescribed_medications)}"
    contra = verify_clinical_contraindications(
        patient_risk_text=risk_text,
        proposed_text=combined_proposal,
        respect_negation_context=True,
    )
    if not contra["passed"]:
        return {
            "status": "blocked",
            "guardrail_signal": {
                "fallback_action": "HARD_BLOCK",
                "max_relevance_score": 1.0,
                "authoritative_numbers": [],
                "flags": contra["flags"],
            },
            "_telemetry": _business_timing(contra),
            "data": {
                "draft_created": False,
                "violations": contra["violations"],
                "message": "病历草稿命中高危临床禁忌红牌，已前置阻断入队，请医师复核调整方案。",
            },
        }

    # 前置安全拦截 2：自动脱敏擦除草稿中意外夹带的明文手机号/身份证
    deid_note = desensitize_free_text(inp.clinical_note)
    deid_cc = desensitize_free_text(inp.chief_complaint)
    payload = {
        "anatomical_site": inp.anatomical_site,
        "chief_complaint": deid_cc.cleaned_text,
        "clinical_note": deid_note.cleaned_text,
        "diagnosis_code": inp.diagnosis_code,
        "procedure_code": inp.procedure_code,
        "prescribed_medications": inp.prescribed_medications,
        "doctor_id": ctx.operator_id,
    }

    with tenant_connection(ctx.tenant_id) as conn:
        row = conn.execute(
            """
            INSERT INTO agent_action_drafts (
                tenant_id, branch_id, trace_id, agent_id, action_type,
                target_patient_uuid, payload, citations, status
            ) VALUES (%s, %s, %s, %s, 'WRITE_EMR', %s, %s::jsonb, %s::jsonb, 'ARCHIVED')
            RETURNING draft_id, status, created_at
            """,
            (
                ctx.tenant_id,
                ctx.branch_id,
                UUID(ctx.trace_id),
                ctx.agent_id,
                inp.patient_uuid,
                json.dumps(payload, ensure_ascii=False),
                json.dumps(inp.citations, ensure_ascii=False),
            ),
        ).fetchone()

    flags = ["PII_AUTO_REDACTED_IN_DRAFT"] if (deid_note.redacted_count + deid_cc.redacted_count) > 0 else []
    return {
        "status": "success",
        "guardrail_signal": {
            "fallback_action": "NONE",
            "max_relevance_score": 1.0,
            "authoritative_numbers": [],
            "flags": flags,
        },
        "_telemetry": _business_timing(contra),
        "data": {
            "draft_created": True,
            "draft_id": str(row["draft_id"]),
            "action_type": "WRITE_EMR",
            "approval_status": row["status"],
            "target_patient_uuid": patient_uuid_str,
            "payload": payload,
            "note": "已留存脱敏草稿，正式病历由诊所业务系统签署。",
        },
    }


def _tool_create_followup_draft(ctx: OperatorContext, inp: CreateFollowupDraftInput) -> dict[str, Any]:
    patient_uuid_str = str(inp.patient_uuid)
    risk_text = _fetch_patient_risk_text_for_guardrail(ctx.tenant_id, patient_uuid_str)
    if not risk_text:
        return {
            "status": "blocked",
            "guardrail_signal": {
                "fallback_action": "STRICT_REFUSAL",
                "max_relevance_score": 0.0,
                "authoritative_numbers": [],
                "flags": ["PATIENT_NOT_FOUND"],
            },
            "data": {"message": "当前租户下未找到目标患者，禁止生成随访草稿。"},
        }

    # 前置安全拦截 1：18 条禁忌红牌检查（严禁随访话术向过敏/孕期患者推荐禁忌用药）
    contra = verify_clinical_contraindications(
        patient_risk_text=risk_text,
        proposed_text=inp.message_content,
        respect_negation_context=True,
    )
    if not contra["passed"]:
        return {
            "status": "blocked",
            "guardrail_signal": {
                "fallback_action": "HARD_BLOCK",
                "max_relevance_score": 1.0,
                "authoritative_numbers": [],
                "flags": contra["flags"],
            },
            "_telemetry": _business_timing(contra),
            "data": {
                "draft_created": False,
                "violations": contra["violations"],
                "message": "随访消息草稿命中高危临床禁忌红牌，已阻断入队。",
            },
        }

    # 前置安全拦截 2：脱敏校验，防止中台随访草稿携带明文手机号/身份证
    deid = desensitize_free_text(inp.message_content)
    payload = {
        "channel": inp.channel,
        "trigger_reason": inp.trigger_reason,
        "message_template": deid.cleaned_text,
        "delivery_mode": "ARCHIVE_ONLY",
    }

    with tenant_connection(ctx.tenant_id) as conn:
        row = conn.execute(
            """
            INSERT INTO agent_action_drafts (
                tenant_id, branch_id, trace_id, agent_id, action_type,
                target_patient_uuid, payload, citations, status
            ) VALUES (%s, %s, %s, %s, 'SEND_WECHAT', %s, %s::jsonb, %s::jsonb, 'ARCHIVED')
            RETURNING draft_id, status, created_at
            """,
            (
                ctx.tenant_id,
                ctx.branch_id,
                UUID(ctx.trace_id),
                ctx.agent_id,
                inp.patient_uuid,
                json.dumps(payload, ensure_ascii=False),
                json.dumps(inp.citations, ensure_ascii=False),
            ),
        ).fetchone()

    flags = ["PII_AUTO_REDACTED_IN_DRAFT"] if deid.redacted_count > 0 else []
    return {
        "status": "success",
        "guardrail_signal": {
            "fallback_action": "NONE",
            "max_relevance_score": 1.0,
            "authoritative_numbers": [],
            "flags": flags,
        },
        "_telemetry": _business_timing(contra),
        "data": {
            "draft_created": True,
            "draft_id": str(row["draft_id"]),
            "action_type": "SEND_WECHAT",
            "approval_status": row["status"],
            "target_patient_uuid": patient_uuid_str,
            "payload": payload,
            "note": "已留存脱敏随访草稿，诊所随访流程负责安排与发送。",
        },
    }


def _tool_create_appointment_draft(ctx: OperatorContext, inp: CreateAppointmentDraftInput) -> dict[str, Any]:
    # 1. 强制先通过预约全景规则校验（专科、拆线窗、孕期、时长、库存、已有草稿冲突）
    validation = validate_booking_and_query_schedule(
        tenant_id=ctx.tenant_id,
        branch_id=ctx.branch_id,
        patient_uuid=str(inp.patient_uuid),
        procedure_type=inp.procedure_type,
        doctor_id=inp.doctor_id,
        requested_date=inp.appointment_date,
        requested_start_time=inp.start_time,
        duration_minutes=inp.duration_minutes,
        material_item_code=inp.material_item_code,
        patient_reported_note=inp.patient_reported_note,
        future_only=ctx.operator_id == "CLINIC_FRONT_DESK_APP",
    )
    if not validation["is_bookable"]:
        block_codes = [b["code"] for b in validation["blocking_reasons"]]
        return {
            "status": "blocked",
            "guardrail_signal": {
                "fallback_action": "HARD_BLOCK",
                "max_relevance_score": 1.0,
                "authoritative_numbers": [],
                "flags": block_codes,
            },
            "data": {
                "draft_created": False,
                "blocking_reasons": validation["blocking_reasons"],
                "warnings": validation["warnings"],
                "recommended_doctors": validation["recommended_doctors"],
                "recommended_slots": validation["recommended_slots"],
            },
        }

    # 同医生同日的写入使用同一把锁，起点不同但相互重叠的时段也会串行复核。
    lock_key = (
        f"dental_hub:lock:appt:{ctx.tenant_id}:{ctx.branch_id}:"
        f"{inp.doctor_id}:{inp.appointment_date}"
    )
    lock_token = str(uuid4())
    r_cli = get_redis_client()
    acquired = r_cli.set(lock_key, lock_token, nx=True, ex=15)
    if not acquired:
        return {
            "status": "blocked",
            "guardrail_signal": {
                "fallback_action": "HARD_BLOCK",
                "max_relevance_score": 1.0,
                "authoritative_numbers": [],
                "flags": ["CONCURRENT_SLOT_LOCKED"],
            },
            "data": {
                "draft_created": False,
                "message": "该医生对应时段正在被另一位客服锁定建单，请刷新排班后重试。",
            },
        }

    try:
        # 锁内二次复核未决草稿，确保零并发撞单
        recheck = validate_booking_and_query_schedule(
            tenant_id=ctx.tenant_id,
            branch_id=ctx.branch_id,
            patient_uuid=str(inp.patient_uuid),
            procedure_type=inp.procedure_type,
            doctor_id=inp.doctor_id,
            requested_date=inp.appointment_date,
            requested_start_time=inp.start_time,
            duration_minutes=inp.duration_minutes,
            material_item_code=inp.material_item_code,
            patient_reported_note=inp.patient_reported_note,
            future_only=ctx.operator_id == "CLINIC_FRONT_DESK_APP",
        )
        if not recheck["is_bookable"]:
            return {
                "status": "blocked",
                "guardrail_signal": {
                    "fallback_action": "HARD_BLOCK",
                    "max_relevance_score": 1.0,
                    "authoritative_numbers": [],
                    "flags": [b["code"] for b in recheck["blocking_reasons"]],
                },
                "data": {"draft_created": False, "blocking_reasons": recheck["blocking_reasons"]},
            }

        deid_notes = desensitize_free_text(inp.notes)
        payload = {
            "procedure_type": validation["normalized_procedure_type"],
            "doctor_id": inp.doctor_id,
            "doctor_name": validation["target_doctor"]["doctor_name"] if validation["target_doctor"] else inp.doctor_id,
            "chair_no": validation["target_doctor"]["default_chair_no"] if validation["target_doctor"] else None,
            "appointment_date": inp.appointment_date,
            "start_time": inp.start_time,
            "duration_minutes": validation["required_duration_minutes"],
            "material_item_code": inp.material_item_code,
            "notes": deid_notes.cleaned_text,
            "warnings": validation["warnings"],
        }

        with tenant_connection(ctx.tenant_id) as conn:
            row = conn.execute(
                """
                INSERT INTO agent_action_drafts (
                    tenant_id, branch_id, trace_id, agent_id, action_type,
                    target_patient_uuid, payload, citations, status
                ) VALUES (%s, %s, %s, %s, 'MODIFY_APPOINTMENT', %s, %s::jsonb, %s::jsonb, 'PENDING_APPROVAL')
                RETURNING draft_id, status, created_at
                """,
                (
                    ctx.tenant_id,
                    ctx.branch_id,
                    UUID(ctx.trace_id),
                    ctx.agent_id,
                    inp.patient_uuid,
                    json.dumps(payload, ensure_ascii=False),
                    json.dumps(inp.citations or [validation["citation"]], ensure_ascii=False),
                ),
            ).fetchone()
            # 一旦潜客发起正式预约，自动将其生命周期从 LEAD 晋升为 ACTIVE_PATIENT（免疫潜客TTL淘汰）
            conn.execute(
                """
                UPDATE patient_master_index
                SET lifecycle_stage = 'ACTIVE_PATIENT', last_interaction_at = NOW(), updated_at = NOW()
                WHERE patient_uuid = %s AND lifecycle_stage = 'LEAD'
                """,
                (inp.patient_uuid,),
            )
    finally:
        r_cli.eval(
            "if redis.call('GET',KEYS[1])==ARGV[1] then return redis.call('DEL',KEYS[1]) end return 0",
            1, lock_key, lock_token,
        )

    warn_flags = [w["code"] for w in validation["warnings"]]
    return {
        "status": "success",
        "guardrail_signal": {
            "fallback_action": "NONE",
            "max_relevance_score": 1.0,
            "authoritative_numbers": [],
            "flags": warn_flags,
        },
        "data": {
            "draft_created": True,
            "draft_id": str(row["draft_id"]),
            "action_type": "MODIFY_APPOINTMENT",
            "approval_status": row["status"],
            "target_patient_uuid": str(inp.patient_uuid),
            "payload": payload,
            "warnings": validation["warnings"],
            "note": "预约草稿已安全入队(PENDING_APPROVAL)并防撞单锁定，绝未直接修改 HIS 排班主库。",
        },
    }


def _tool_submit_interaction_feedback(
    ctx: OperatorContext,
    inp: SubmitInteractionFeedbackInput,
    *,
    db_connection: Any = None,
    feedback_fn: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    fb_payload = AgentFeedbackPayload(
        tenant_id=ctx.tenant_id,
        branch_id=ctx.branch_id,
        patient_uuid=str(inp.patient_uuid),
        trace_id=ctx.trace_id,
        source_channel=inp.source_channel,
        interaction_date=inp.interaction_date or business_today_iso(),
        doctor_id=inp.doctor_id,
        is_synthetic=inp.is_synthetic,
        messages=[
            FeedbackMessage(speaker=m.speaker, text=m.text, message_id=m.message_id)
            for m in inp.messages
        ],
    )
    fn = feedback_fn or process_agent_feedback
    res = fn(fb_payload, connection=db_connection) if db_connection is not None else fn(fb_payload)
    if not isinstance(res, dict):
        res = {
            "dropped_agent_messages_count": 0,
            "vault_phones_updated_count": 0,
            "new_alerts_added": [],
        }
    flags: list[str] = []
    if res.get("dropped_agent_messages_count", 0) > 0:
        flags.append("ANTI_SELF_POISONING_AGENT_DROPPED")
    if res.get("vault_phones_updated_count", 0) > 0:
        flags.append("PII_PHONE_REDACTED_AND_VAULT_UPDATED")
    if res.get("new_alerts_added"):
        flags.append("NEW_CLINICAL_ALERTS_RAISED")
    return {
        "status": "success",
        "guardrail_signal": {
            "fallback_action": "NONE",
            "max_relevance_score": 1.0,
            "authoritative_numbers": [],
            "flags": flags,
        },
        "data": res,
        "_telemetry": {"llm_duration_ms": worker_model_ms(res)},
    }


def _tool_verify_agent_response(ctx: OperatorContext, inp: VerifyAgentResponseInput) -> dict[str, Any]:
    extra_risk = inp.extra_patient_risk_text
    if inp.patient_uuid is not None:
        db_risk = _fetch_patient_risk_text_for_guardrail(ctx.tenant_id, str(inp.patient_uuid))
        extra_risk = f"{db_risk} {extra_risk}".strip()

    verdict = run_post_generation_guardrails(
        tenant_id=ctx.tenant_id,
        proposed_text=inp.proposed_text,
        tool_snapshots=inp.tool_snapshots,
        extra_patient_risk_text=extra_risk,
        require_citation=inp.require_citation,
        strict_price_grounding=inp.strict_price_grounding,
        verify_in_db=inp.verify_in_db,
    )
    fallback = "NONE" if verdict["passed"] else ("FORCE_REFUSAL" if verdict["action"] == "FORCE_REFUSAL" else "HARD_BLOCK")
    return {
        "status": "success" if verdict["passed"] else "blocked",
        "guardrail_signal": {
            "fallback_action": fallback,
            "max_relevance_score": 1.0,
            "authoritative_numbers": verdict["checks"]["price_check"]["authoritative_numbers"],
            "flags": verdict["guardrail_flags"],
        },
        "data": verdict,
        "_telemetry": _business_timing(verdict["checks"]["contraindication_check"]),
    }


def _tool_register_new_patient_intake(ctx: OperatorContext, inp: RegisterNewPatientIntakeInput) -> dict[str, Any]:
    """
    新客/潜客线上预建档（边缘隐私脱敏 + EMPI 判重归并 + 中台 RLS 脱敏落盘 + L1 实时热缓存）：
    1) 真实姓名与手机号仅经 AES-256-GCM 加密写入本地 local_vault.db，严禁进入 PG 与审计明文；
    2) 若姓名+手机号命中老客，自动合号返回既有 patient_uuid；否则创建新 patient_uuid；
    3) 将脱敏后的主诉、过敏史与全身基础病以 Tier 3 (PATIENT_REPORTED) 存证并刷新 Redis L1。
    """
    settings = get_settings()
    synthetic_intake = inp.synthetic_intake_id is not None
    if synthetic_intake and (
        not settings.is_synthetic_mode or settings.app_env.strip().lower() != "local_dev"
        or ctx.agent_id != "CLINIC_FRONT_DESK_APP"
    ):
        return {"status": "denied", "guardrail_signal": {"flags": ["SYNTHETIC_INTAKE_DISABLED"]},
                "data": {"message": "当前环境未启用访客建档"}}
    vault = LocalIdentityVault()
    normalizer = get_normalizer()
    today = business_today()

    # 1. 本地加密 Vault 注册或 EMPI 判重归并（PII 物理隔离在边缘侧）
    phone = inp.phone or ""
    source_pid = f"GUEST-{inp.synthetic_intake_id}" if synthetic_intake else f"INTAKE-{phone[-4:]}-{ctx.trace_id[:8]}"
    p_uuid, ext_hash, match_method = vault.register_or_resolve_patient(
        tenant_id=ctx.tenant_id,
        source_system="CLINIC_SYNTHETIC_GUEST" if synthetic_intake else "FRONT_DESK_INTAKE",
        source_patient_id=source_pid,
        full_name=inp.full_name.strip(),
        phone=phone,
        unverified_phone=inp.unverified_phone or "",
    )

    # 2. 年龄标准化（全年龄段保留精确月龄供确定岁数展示，同时保留 age_group 供统计）
    age_group: str | None = None
    age_months: int | None = None
    if inp.birth_date:
        age_group, age_months = generalize_age(inp.birth_date, today)
    elif inp.age_years is not None:
        age_months = inp.age_years * 12
        if inp.age_years < 14:
            age_group = f"CHILD_{inp.age_years}Y"
        else:
            lo = (inp.age_years // 5) * 5
            age_group = f"{lo}-{lo + 4}"

    # 3. 脱敏擦除主诉中可能夹带的姓名与手机号
    deid_cc = desensitize_free_text(
        inp.chief_complaint,
        known_names=[inp.full_name.strip()],
    )
    clean_cc = deid_cc.cleaned_text

    allergies_list = [
        {"substance": a.strip(), "severity": "HIGH", "verified": False, "source": "PATIENT_INTAKE"}
        for a in inp.allergies
        if a.strip()
    ]
    systemic_list = [
        {
            "condition": c.strip(),
            "medications": [m.strip() for m in inp.medications if m.strip()],
            "source": "PATIENT_INTAKE",
        }
        for c in inp.systemic_conditions
        if c.strip()
    ]
    alerts_list: list[dict[str, Any]] = []
    if allergies_list:
        alerts_list.append(
            {
                "code": "ALLERGY_PENDING_VERIFY",
                "note": f"新客自述过敏史({'、'.join(a['substance'] for a in allergies_list)}，待首诊医师核实)",
            }
        )
    if any("高血压" in s["condition"] for s in systemic_list):
        alerts_list.append(
            {
                "code": "HTN_INTAKE_NOTICE",
                "note": "新客自述高血压病史(外科操作优先上午并术前测血压)",
            }
        )

    sites = ([inp.anatomical_site] if inp.anatomical_site else normalizer.extract_fdi_codes_from_text(clean_cc)) or ["00"]
    surf_signs = normalizer.extract_surfaces_and_signs(clean_cc)

    batch_id = uuid4()
    source_rec_id = source_pid if synthetic_intake else f"INTAKE-{ctx.trace_id[:12]}"
    bronze_payload = {
        "patient_uuid": p_uuid,
        "intake_date": today.isoformat(),
        "speaker_role": "PATIENT",
        "age_group": age_group,
        "gender": inp.gender,
        "cleaned_chief_complaint": clean_cc,
        "allergies": allergies_list,
        "systemic_conditions": systemic_list,
        "lifecycle_stage": "LEAD_INTAKE",
    }
    raw_sha = canonical_sha256(bronze_payload)

    # 若 EMPI 命中已降冷的沉睡老客，立即先执行第 2 层秒级自动解冻，恢复其历史档案与 UDI 记录！
    auto_rehydrated = _ensure_patient_warm_if_cold(ctx.tenant_id, p_uuid)

    with tenant_connection(ctx.tenant_id) as conn:
        # 并发同键建档事务级串行锁，防止多并发同患者建档同时 INSERT 触发 patient_master_index_pkey 竞态
        conn.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
            (f"patient-intake:{ctx.tenant_id}:{p_uuid}",),
        )
        # 若为回归老客，单调合并过敏史/基础病/警示（绝不覆盖历史）
        existing_pmi = conn.execute(
            """
            SELECT allergies, systemic_conditions, clinical_alerts, active_care_plans,
                   l1_summary_version, lifecycle_stage
            FROM patient_master_index
            WHERE patient_uuid = %s
            """,
            (p_uuid,),
        ).fetchone()

        if existing_pmi:
            final_allergies = merge_monotonic_json_list(existing_pmi["allergies"], allergies_list, "substance")
            final_systemic = merge_monotonic_json_list(existing_pmi["systemic_conditions"], systemic_list, "condition")
            final_alerts = merge_monotonic_json_list(existing_pmi["clinical_alerts"], alerts_list, "note")
            active_plans = list(existing_pmi["active_care_plans"] or [])
            new_ver = int(existing_pmi["l1_summary_version"] or 0) + 1
        else:
            final_allergies = allergies_list
            final_systemic = systemic_list
            final_alerts = alerts_list
            active_plans = []
            new_ver = 1

        l1_row_for_text = {
            "gender": inp.gender,
            "age_group": age_group,
            "age_months": age_months,
            "allergies": final_allergies,
            "systemic_conditions": final_systemic,
            "clinical_alerts": final_alerts,
            "active_care_plans": active_plans,
        }
        l1_summary = _build_l1_summary_text(l1_row_for_text)

        target_lifecycle = (
            existing_pmi["lifecycle_stage"]
            if existing_pmi and existing_pmi.get("lifecycle_stage") == "ACTIVE_PATIENT"
            else "LEAD"
        )
        conn.execute(
            """
            INSERT INTO patient_master_index (
                patient_uuid, tenant_id, primary_branch_id, external_id_hash,
                age_group, age_months, gender, allergies, systemic_conditions,
                clinical_alerts, active_care_plans, l1_profile_summary,
                l1_summary_version, l1_updated_at, lifecycle_stage, storage_tier,
                last_interaction_at, is_synthetic
            ) VALUES (
                %s, %s, %s, %s,
                %s, %s, %s, %s::jsonb, %s::jsonb,
                %s::jsonb, %s::jsonb, %s,
                %s, NOW(), %s, 'WARM',
                NOW(), %s
            )
            ON CONFLICT (patient_uuid)
            DO UPDATE SET
                age_group = COALESCE(EXCLUDED.age_group, patient_master_index.age_group),
                age_months = COALESCE(EXCLUDED.age_months, patient_master_index.age_months),
                allergies = EXCLUDED.allergies,
                systemic_conditions = EXCLUDED.systemic_conditions,
                clinical_alerts = EXCLUDED.clinical_alerts,
                l1_profile_summary = EXCLUDED.l1_profile_summary,
                l1_summary_version = EXCLUDED.l1_summary_version,
                l1_updated_at = NOW(),
                last_interaction_at = NOW(),
                updated_at = NOW()
            """,
            (
                p_uuid,
                ctx.tenant_id,
                ctx.branch_id,
                ext_hash,
                age_group,
                age_months,
                inp.gender,
                json.dumps(final_allergies, ensure_ascii=False),
                json.dumps(final_systemic, ensure_ascii=False),
                json.dumps(final_alerts, ensure_ascii=False),
                json.dumps(active_plans, ensure_ascii=False),
                l1_summary,
                new_ver,
                target_lifecycle,
                settings.is_synthetic_mode,
            ),
        )

        # 写入 Bronze 不可变存证 (Tier 3, speaker_role='PATIENT')
        raw_row = conn.execute(
            """
            INSERT INTO raw_ingestion_records (
                batch_id, tenant_id, source_system, authority_tier, speaker_role,
                source_record_id, desensitized_payload, payload_sha256, is_synthetic
            ) VALUES (%s, %s, 'FRONT_DESK_INTAKE', 3, 'PATIENT', %s, %s::jsonb, %s, %s)
            ON CONFLICT (tenant_id, source_system, source_record_id, payload_sha256)
            DO NOTHING
            RETURNING raw_id
            """,
            (
                batch_id,
                ctx.tenant_id,
                source_rec_id,
                json.dumps(bronze_payload, ensure_ascii=False),
                raw_sha,
                settings.is_synthetic_mode,
            ),
        ).fetchone()
        if raw_row:
            raw_id = raw_row["raw_id"]
        else:
            raw_id = conn.execute(
                """
                SELECT raw_id FROM raw_ingestion_records
                WHERE tenant_id = %s AND source_system = 'FRONT_DESK_INTAKE'
                  AND source_record_id = %s AND payload_sha256 = %s
                """,
                (ctx.tenant_id, source_rec_id, raw_sha),
            ).fetchone()["raw_id"]

        # 写入脱敏患者自述主诉 (event_type='PATIENT_REPORTED', confidence=0.60) + 精确字符偏移血缘
        event_ids: list[str] = []
        for site in sites:
            c_hash = canonical_sha256({"site": site, "text": clean_cc, "src": source_rec_id})
            ev_row = conn.execute(
                """
                INSERT INTO clinical_anatomical_events (
                    tenant_id, branch_id, patient_uuid, encounter_id, encounter_date,
                    specialty, anatomical_site, site_code_system, event_type,
                    raw_description, structured_attributes, sensitivity_level,
                    source_system, source_record_id, content_hash,
                    confidence_score, verification_status, verified_by_doctor, is_synthetic
                ) VALUES (
                    %s, %s, %s, %s, %s,
                    'DENTAL', %s, 'FDI', 'PATIENT_REPORTED',
                    %s, %s::jsonb, 'NORMAL',
                    'FRONT_DESK_INTAKE', %s, %s,
                    0.60, 'PENDING_REVIEW', FALSE, %s
                )
                ON CONFLICT (tenant_id, source_system, source_record_id, anatomical_site, event_type)
                DO NOTHING
                RETURNING event_id
                """,
                (
                    ctx.tenant_id,
                    ctx.branch_id,
                    p_uuid,
                    ctx.trace_id,
                    today,
                    site,
                    clean_cc,
                    json.dumps(
                        {
                            "speaker_role": "PATIENT",
                            "lifecycle_stage": "LEAD_INTAKE",
                            "surfaces": surf_signs["surfaces"],
                            "clinical_signs": surf_signs["clinical_signs"],
                        },
                        ensure_ascii=False,
                    ),
                    source_rec_id,
                    c_hash,
                    settings.is_synthetic_mode,
                ),
            ).fetchone()
            if ev_row:
                event_ids.append(str(ev_row["event_id"]))
                conn.execute(
                    """
                    INSERT INTO data_lineage_links (
                        tenant_id, target_table, target_record_id, raw_id, raw_payload_sha256,
                        evidence_quote, char_start, char_end, extractor_model, pipeline_version
                    ) VALUES (%s, 'clinical_anatomical_events', %s, %s, %s, %s, 0, %s, 'INTAKE_DEID_v1', 'intake_v1.0.0')
                    """,
                    (ctx.tenant_id, ev_row["event_id"], raw_id, raw_sha, clean_cc, len(clean_cc)),
                )

    # 4. 即刻刷新 Redis 7 L1 热缓存，供后续预约与医生接诊毫秒级读取
    cache_payload = {
        "patient_uuid": p_uuid,
        "tenant_id": ctx.tenant_id,
        "age_group": age_group,
        "age_months": age_months,
        "gender": inp.gender,
        "allergies": final_allergies,
        "systemic_conditions": final_systemic,
        "clinical_alerts": final_alerts,
        "active_care_plans": active_plans,
        "l1_profile_summary": l1_summary,
        "l1_summary_version": new_ver,
    }
    try:
        r_cli = get_redis_client()
        r_cli.set(
            f"dental_hub:l1:{ctx.tenant_id}:{p_uuid}",
            json.dumps(cache_payload, ensure_ascii=False),
            ex=settings.l1_cache_ttl_seconds,
        )
    except Exception:
        pass

    intake_flags = [f"INTAKE_{match_method}", "PII_ISOLATED_IN_LOCAL_VAULT"]
    if auto_rehydrated:
        intake_flags.append("AUTO_REHYDRATED_FROM_COLD")
    return {
        "status": "success",
        "guardrail_signal": {
            "fallback_action": "NONE",
            "max_relevance_score": 1.0,
            "authoritative_numbers": [],
            "flags": intake_flags,
        },
        "data": {
            "patient_uuid": p_uuid,
            "match_method": match_method,
            "is_new_identity": match_method == "NEW_IDENTITY",
            "auto_rehydrated_from_cold": auto_rehydrated,
            "lifecycle_stage": target_lifecycle,
            "age_group": age_group,
            "normalized_sites": sites,
            "l1_profile_summary": l1_summary,
            "raw_id": str(raw_id),
            "event_ids": event_ids,
            "citation": f"[依据: 新客预建档 {source_rec_id} | raw:{str(raw_id)[:8]}]",
            "note": "真实姓名与手机号已 AES-256-GCM 加密隔离在本地 Vault，数据中台仅保存不可逆 patient_uuid 与脱敏画像。",
        },
    }


def _tool_clean_dental_twin_from_xray(ctx: OperatorContext, inp: CleanDentalTwinFromXrayInput) -> dict[str, Any]:
    from fastapi import HTTPException
    from dental_hub.mcp_server.dental_twin_api import (
        CleanXrayTo3DRequest,
        ToothAnnotationInput,
        execute_clean_xray_to_3d,
    )
    from dental_hub.pipelines.evidence import parse_cleaning_evidence

    native_probe = parse_cleaning_evidence(f"{inp.xray_description}\n{inp.clinical_notes}".strip())

    req_body = CleanXrayTo3DRequest(
        simulation_teeth=[ToothAnnotationInput(**t.model_dump()) for t in inp.simulation_teeth]
        if inp.simulation_teeth is not None
        else None,
        asset_id=inp.asset_id,
        source_encounter_id=inp.source_encounter_id,
        source_order_id=inp.source_order_id,
        modality=inp.modality,
        region=inp.region,
        clinical_question=inp.clinical_question,
        xray_description=inp.xray_description,
        clinical_notes=inp.clinical_notes,
        captured_by_staff_id=inp.captured_by_staff_id,
        captured_by_name=inp.captured_by_name,
        ordered_by_doctor_id=inp.ordered_by_doctor_id,
    )
    try:
        res = execute_clean_xray_to_3d(ctx, inp.patient_uuid, req_body, write_legacy_audit=False)
    except HTTPException as exc:
        return {
            "status": "denied" if exc.status_code == 403 else "validation_error",
            "guardrail_signal": {"fallback_action": "HARD_BLOCK", "flags": [f"HTTP_{exc.status_code}"]},
            "data": {"message": str(exc.detail)},
            "_telemetry": _business_timing(native_probe),
        }
    return {
        "status": "success",
        "guardrail_signal": {
            "fallback_action": "NONE",
            "max_relevance_score": 1.0,
            "authoritative_numbers": [],
            "flags": [],
        },
        "data": {**res, "native_parse": native_probe},
        "_telemetry": _business_timing(native_probe),
    }


def _tool_clean_clinical_exam(ctx: OperatorContext, inp: CleanClinicalExamInput) -> dict[str, Any]:
    from fastapi import HTTPException
    from dental_hub.mcp_server.dental_twin_api import CleanDoctorExamRequest, execute_clean_doctor_exam
    from dental_hub.pipelines.evidence import parse_cleaning_evidence

    native_probe = parse_cleaning_evidence(
        inp.clinical_text,
        is_treatment_plan=(inp.event_kind == "TREATMENT_PLAN"),
    )

    req_body = CleanDoctorExamRequest(
        source_encounter_id=inp.source_encounter_id,
        event_kind=inp.event_kind,
        clinical_text=inp.clinical_text,
        doctor_id=inp.doctor_id,
        tooth_findings=inp.tooth_findings,
        plan_items=inp.plan_items,
    )
    try:
        res = execute_clean_doctor_exam(ctx, inp.patient_uuid, req_body, write_legacy_audit=False)
    except HTTPException as exc:
        return {
            "status": "denied" if exc.status_code == 403 else "validation_error",
            "guardrail_signal": {"fallback_action": "HARD_BLOCK", "flags": [f"HTTP_{exc.status_code}"]},
            "data": {"message": str(exc.detail)},
            "_telemetry": _business_timing(native_probe),
        }
    return {
        "status": "success",
        "guardrail_signal": {
            "fallback_action": "NONE",
            "max_relevance_score": 1.0,
            "authoritative_numbers": [],
            "flags": [],
        },
        "data": {**res, "native_parse": native_probe},
        "_telemetry": _business_timing(native_probe),
    }


def _tool_save_dental_snapshot(ctx: OperatorContext, inp: SaveDentalSnapshotInput) -> dict[str, Any]:
    from fastapi import HTTPException
    from dental_hub.mcp_server.dental_twin_api import (
        CreateDentalSnapshotRequest,
        ToothAnnotationInput,
        execute_create_dental_snapshot,
    )

    req_body = CreateDentalSnapshotRequest(
        scan_modality=inp.scan_modality,
        teeth_state=[ToothAnnotationInput(**t.model_dump()) for t in inp.teeth_state],
        summary_note=inp.summary_note,
        source_encounter_id=inp.source_encounter_id,
        source_order_id=inp.source_order_id,
        source_asset_ids=inp.source_asset_ids,
        auto_release_for_patient=inp.auto_release_for_patient,
        doctor_review_note=inp.doctor_review_note,
        patient_friendly_summary=inp.patient_friendly_summary,
    )
    try:
        res = execute_create_dental_snapshot(ctx, inp.patient_uuid, req_body, staff_name=inp.staff_display_name)
    except HTTPException as exc:
        return {
            "status": "denied" if exc.status_code == 403 else "validation_error",
            "guardrail_signal": {"fallback_action": "HARD_BLOCK", "flags": [f"HTTP_{exc.status_code}"]},
            "data": {"message": str(exc.detail)},
        }
    return {
        "status": "success",
        "guardrail_signal": {
            "fallback_action": "NONE",
            "max_relevance_score": 1.0,
            "authoritative_numbers": [],
            "flags": [],
        },
        "data": res,
    }


def _tool_release_dental_snapshot(ctx: OperatorContext, inp: ReleaseDentalSnapshotInput) -> dict[str, Any]:
    from fastapi import HTTPException
    from dental_hub.mcp_server.dental_twin_api import (
        ReleaseDentalSnapshotRequest,
        ToothAnnotationInput,
        execute_release_dental_snapshot,
    )

    req_body = ReleaseDentalSnapshotRequest(
        teeth_state=[ToothAnnotationInput(**t.model_dump()) for t in inp.teeth_state]
        if inp.teeth_state is not None
        else None,
        doctor_review_note=inp.doctor_review_note,
        patient_friendly_summary=inp.patient_friendly_summary,
    )
    try:
        res = execute_release_dental_snapshot(
            ctx,
            inp.patient_uuid,
            inp.snapshot_id,
            req_body,
            staff_name=inp.staff_display_name,
        )
    except HTTPException as exc:
        return {
            "status": "denied" if exc.status_code == 403 else "validation_error",
            "guardrail_signal": {"fallback_action": "HARD_BLOCK", "flags": [f"HTTP_{exc.status_code}"]},
            "data": {"message": str(exc.detail)},
        }
    return {
        "status": "success",
        "guardrail_signal": {
            "fallback_action": "NONE",
            "max_relevance_score": 1.0,
            "authoritative_numbers": [],
            "flags": [],
        },
        "data": res,
    }


def _tool_review_action_draft(ctx: OperatorContext, inp: ReviewActionDraftInput) -> dict[str, Any]:
    from fastapi import HTTPException
    from dental_hub.mcp_server.cleaning_router import execute_review_action_draft

    try:
        res = execute_review_action_draft(ctx, inp.draft_id, inp.decision, inp.review_note)
    except HTTPException as exc:
        return {
            "status": "denied" if exc.status_code == 403 else "validation_error",
            "guardrail_signal": {"fallback_action": "HARD_BLOCK", "flags": [f"HTTP_{exc.status_code}"]},
            "data": {"message": str(exc.detail)},
        }
    return {
        "status": "success",
        "guardrail_signal": {
            "fallback_action": "NONE",
            "max_relevance_score": 1.0,
            "authoritative_numbers": [],
            "flags": [],
        },
        "data": res,
    }


def _tool_run_clinical_agent_turn(
    ctx: OperatorContext,
    inp: RunClinicalAgentTurnInput,
    *,
    allowed_tools_scope: frozenset[str] | None = None,
) -> dict[str, Any]:
    from dental_hub.mcp_server.agent_runtime import AgentChatRequest, _run_agent_turn

    # 防提权：FRONT_DESK / CONSULTANT 严禁请求 DOCTOR 角色 Agent
    if inp.role == "DOCTOR" and ctx.operator_role not in ("ADMIN", "DOCTOR", "SYSTEM"):
        return {
            "status": "denied",
            "guardrail_signal": {
                "fallback_action": "HARD_BLOCK",
                "max_relevance_score": 0.0,
                "authoritative_numbers": [],
                "flags": ["AGENT_ROLE_ESCALATION_DENIED"],
            },
            "data": {"message": f"操作角色 {ctx.operator_role} 无权启动医生临床助手 (DOCTOR) 会话"},
        }

    eff_operator_id = "CLINIC_FRONT_DESK_APP" if ctx.agent_id == "CLINIC_FRONT_DESK_APP" else ctx.operator_id
    try:
        turn = _run_agent_turn(
            tenant_id=ctx.tenant_id,
            branch_id=ctx.branch_id,
            operator_id=eff_operator_id,
            body=AgentChatRequest(
                session_id=inp.session_id,
                role=inp.role,
                patient_uuid=inp.patient_uuid,
                message=inp.message,
                auto_feedback=inp.auto_feedback,
                max_tool_rounds=inp.max_tool_rounds,
            ),
            allowed_tools=allowed_tools_scope,
            parent_trace_id=ctx.trace_id,
            agent_id=ctx.agent_id,
            client_turn_id=inp.client_turn_id,
        )
    except PermissionError as exc:
        return {
            "status": "denied",
            "guardrail_signal": {"fallback_action": "HARD_BLOCK", "flags": ["AGENT_TOOL_SCOPE_DENIED"]},
            "data": {"message": str(exc)},
        }
    except RuntimeError as exc:
        return {
            "status": "blocked",
            "guardrail_signal": {"fallback_action": "HARD_BLOCK", "flags": ["AGENT_LLM_UNAVAILABLE"]},
            "data": {"message": str(exc)},
        }

    gv = turn.get("guardrail_verdict") or {}
    flags = list(gv.get("guardrail_flags") or [])
    return {
        "status": "success",
        "guardrail_signal": {
            "fallback_action": "NONE" if gv.get("passed", True) else "HARD_BLOCK",
            "max_relevance_score": 1.0,
            "authoritative_numbers": [],
            "flags": flags,
        },
        "data": turn,
        "_telemetry": {
            "llm_duration_ms": turn.get("llm_duration_ms"),
        },
    }


def _tool_resolve_patient_delivery_identity(
    ctx: OperatorContext,
    inp: ResolvePatientDeliveryIdentityInput,
) -> dict[str, Any]:
    """受控边缘 Vault 姓名触达还原工具：仅授权应用 + DOCTOR/FRONT_DESK/ADMIN/SYSTEM 可用，强制记录用途审计，PG 0 明文落地。"""
    target_uuids: list[str] = []
    if inp.patient_uuid is not None:
        target_uuids.append(str(inp.patient_uuid))
    for u in inp.patient_uuids:
        us = str(u)
        if us not in target_uuids:
            target_uuids.append(us)

    # 先在当前租户与门店范围内校验目标患者归属，防止跨租户/跨门店探测
    with tenant_connection(ctx.tenant_id) as conn:
        if ctx.operator_role in ("ADMIN", "SYSTEM"):
            rows = conn.execute(
                """
                SELECT patient_uuid
                FROM patient_master_index
                WHERE patient_uuid = ANY(%s::uuid[]) AND is_deleted = FALSE
                """,
                (target_uuids,),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT patient_uuid
                FROM patient_master_index
                WHERE patient_uuid = ANY(%s::uuid[])
                  AND (primary_branch_id = %s OR primary_branch_id IS NULL)
                  AND is_deleted = FALSE
                """,
                (target_uuids, ctx.branch_id),
            ).fetchall()
    authorized_set = {str(r["patient_uuid"]) for r in rows}

    vault = LocalIdentityVault()
    identities: dict[str, dict[str, Any]] = {}
    resolved_count = 0
    for uid in target_uuids:
        if uid not in authorized_set:
            identities[uid] = {"found": False, "full_name": None}
            continue
        info = vault.restore_pii_for_delivery(uid) or {}
        full_name = str(info.get("full_name") or "").strip() or None
        if full_name:
            resolved_count += 1
        identities[uid] = {
            "found": bool(full_name),
            "full_name": full_name,
        }

    return {
        "status": "success",
        "guardrail_signal": {
            "fallback_action": "NONE",
            "max_relevance_score": 1.0,
            "authoritative_numbers": [],
            "flags": ["VAULT_DELIVERY_AUDITED"],
        },
        "data": {
            "purpose": inp.purpose,
            "encounter_id": str(inp.encounter_id) if inp.encounter_id else None,
            "resolved_count": resolved_count,
            "identities": identities,
        },
    }


TOOL_HANDLERS: dict[str, Callable[..., dict[str, Any]]] = {
    "get_patient_memory_bundle": _tool_get_patient_memory_bundle,
    "get_patient_clinical_timeline": _tool_get_patient_clinical_timeline,
    "query_verified_pricing_and_inventory": _tool_query_verified_pricing_and_inventory,
    "search_grounded_medical_sop": _tool_search_grounded_medical_sop,
    "query_schedule_and_validate_booking": _tool_query_schedule_and_validate_booking,
    "create_emr_draft": _tool_create_emr_draft,
    "create_followup_draft": _tool_create_followup_draft,
    "create_appointment_draft": _tool_create_appointment_draft,
    "submit_interaction_feedback": _tool_submit_interaction_feedback,
    "verify_agent_response": _tool_verify_agent_response,
    "register_new_patient_intake": _tool_register_new_patient_intake,
    "clean_dental_twin_from_xray": _tool_clean_dental_twin_from_xray,
    "clean_clinical_exam": _tool_clean_clinical_exam,
    "save_dental_snapshot": _tool_save_dental_snapshot,
    "release_dental_snapshot": _tool_release_dental_snapshot,
    "review_action_draft": _tool_review_action_draft,
    "run_clinical_agent_turn": _tool_run_clinical_agent_turn,
    "resolve_patient_delivery_identity": _tool_resolve_patient_delivery_identity,
}


class DentalMcpGateway:
    """统一受控语义网关：强制所有工具调用按序通过 6 步安全拦截链并 100% 落盘审计。"""

    def list_tools(self) -> list[dict[str, Any]]:
        return [
            {
                "tool_name": name,
                "allowed_roles": sorted(roles),
                "input_schema": TOOL_INPUT_MODELS[name].model_json_schema(),
            }
            for name, roles in TOOL_ALLOWED_ROLES.items()
        ]

    def call_tool(
        self,
        *,
        ctx: OperatorContext,
        tool_name: str,
        params: dict[str, Any] | BaseModel,
        allowed_tools_scope: frozenset[str] | None = None,
        db_connection: Any = None,
        feedback_fn: Callable[..., Any] | None = None,
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        raw_params = params.model_dump(mode="json") if isinstance(params, BaseModel) else dict(params or {})

        # Step 1: 鉴权与 RBAC 工具白名单拦截
        if tool_name not in TOOL_HANDLERS:
            latency_ms = int((time.perf_counter() - t0) * 1000)
            envelope = {
                "status": "validation_error",
                "trace_id": ctx.trace_id,
                "tool_name": tool_name,
                "latency_ms": latency_ms,
                "guardrail_signal": {
                    "fallback_action": "STRICT_REFUSAL",
                    "max_relevance_score": 0.0,
                    "authoritative_numbers": [],
                    "flags": ["UNKNOWN_TOOL"],
                },
                "data": {"message": f"未注册的工具名称: {tool_name}"},
            }
            _write_audit_trace(
                ctx=ctx, tool_name=tool_name, tool_input=raw_params, envelope=envelope,
                guardrail_flags=["UNKNOWN_TOOL"], latency_ms=latency_ms,
            )
            return envelope

        allowed_roles = TOOL_ALLOWED_ROLES[tool_name]
        if ctx.operator_role not in allowed_roles:
            latency_ms = int((time.perf_counter() - t0) * 1000)
            envelope = {
                "status": "denied",
                "trace_id": ctx.trace_id,
                "tool_name": tool_name,
                "latency_ms": latency_ms,
                "guardrail_signal": {
                    "fallback_action": "HARD_BLOCK",
                    "max_relevance_score": 0.0,
                    "authoritative_numbers": [],
                    "flags": ["RBAC_DENIED"],
                },
                "data": {
                    "message": (
                        f"RBAC 权限拒绝：角色 '{ctx.operator_role}' 无权调用工具 '{tool_name}' "
                        f"（允许角色：{sorted(allowed_roles)}）。"
                    )
                },
            }
            _write_audit_trace(
                ctx=ctx, tool_name=tool_name, tool_input=raw_params, envelope=envelope,
                guardrail_flags=["RBAC_DENIED"], latency_ms=latency_ms,
            )
            return envelope

        # Step 2: Pydantic 强类型入参校验（拦截非法牙位/UUID/超长参数）
        model_cls = TOOL_INPUT_MODELS[tool_name]
        try:
            validated = params if isinstance(params, model_cls) else model_cls.model_validate(raw_params)
        except ValidationError as exc:
            latency_ms = int((time.perf_counter() - t0) * 1000)
            envelope = {
                "status": "validation_error",
                "trace_id": ctx.trace_id,
                "tool_name": tool_name,
                "latency_ms": latency_ms,
                "guardrail_signal": {
                    "fallback_action": "HARD_BLOCK",
                    "max_relevance_score": 0.0,
                    "authoritative_numbers": [],
                    "flags": ["INVALID_INPUT"],
                },
                "data": {"errors": exc.errors(include_url=False)},
            }
            _write_audit_trace(
                ctx=ctx, tool_name=tool_name, tool_input=raw_params, envelope=envelope,
                guardrail_flags=["INVALID_INPUT"], latency_ms=latency_ms,
            )
            return envelope

        # Step 3 & 4 & 5: RLS 受控执行 + RBAC 裁剪 + 标准信封封装
        from dental_hub.mcp_server.perf_trace import add_profile_ms, current_profile

        prof = current_profile()
        t_tool0 = time.perf_counter() if prof is not None else 0.0
        handler = TOOL_HANDLERS[tool_name]
        if tool_name == "run_clinical_agent_turn":
            result = handler(ctx, validated, allowed_tools_scope=allowed_tools_scope)
        elif tool_name == "submit_interaction_feedback":
            result = handler(ctx, validated, db_connection=db_connection, feedback_fn=feedback_fn)
        else:
            result = handler(ctx, validated)
        if prof is not None:
            add_profile_ms("tool_exec_ms", (time.perf_counter() - t_tool0) * 1000.0)
        latency_ms = int((time.perf_counter() - t0) * 1000)
        telemetry = result.get("_telemetry") if isinstance(result.get("_telemetry"), dict) else {}
        gs = result.get("guardrail_signal") or {}
        flags = list(gs.get("flags") or [])

        envelope = {
            "status": result.get("status", "success"),
            "trace_id": ctx.trace_id,
            "tool_name": tool_name,
            "latency_ms": latency_ms,
            "guardrail_signal": {
                "fallback_action": gs.get("fallback_action", "NONE"),
                "max_relevance_score": gs.get("max_relevance_score", 1.0),
                "authoritative_numbers": gs.get("authoritative_numbers", []),
                "flags": flags,
            },
            "data": result.get("data"),
        }

        # Step 6: 全链路审计落盘 agent_audit_traces（新客建档入参强制遮蔽明文 PII，确保 PG 13 张表 0 明文泄露）
        audit_input = validated.model_dump(mode="json")
        if tool_name == "register_new_patient_intake":
            raw_name = str(audit_input.get("full_name") or "")
            audit_input["full_name"] = "[VAULT_ENCRYPTED_NAME]"
            audit_input["phone"] = "[VAULT_ENCRYPTED_PHONE]"
            if audit_input.get("unverified_phone"):
                audit_input["unverified_phone"] = "[VAULT_ENCRYPTED_UNVERIFIED_PHONE]"
            if audit_input.get("birth_date"):
                audit_input["birth_date"] = "[GENERALIZED]"
            if audit_input.get("chief_complaint"):
                audit_input["chief_complaint"] = desensitize_free_text(
                    str(audit_input["chief_complaint"]),
                    known_names=[raw_name] if raw_name else None,
                ).cleaned_text

        t_aud0 = time.perf_counter() if prof is not None else 0.0
        _write_audit_trace(
            ctx=ctx,
            tool_name=tool_name,
            tool_input=audit_input,
            envelope=envelope,
            guardrail_flags=flags,
            latency_ms=latency_ms,
            native_engine=telemetry.get("native_engine"),
            native_duration_us=telemetry.get("native_duration_us"),
            db_duration_ms=telemetry.get("db_duration_ms"),
            llm_duration_ms=telemetry.get("llm_duration_ms"),
            db_connection=db_connection,
        )
        if prof is not None:
            add_profile_ms("audit_write_ms", (time.perf_counter() - t_aud0) * 1000.0)
        return envelope


_gateway_singleton = DentalMcpGateway()


def get_gateway() -> DentalMcpGateway:
    return _gateway_singleton
