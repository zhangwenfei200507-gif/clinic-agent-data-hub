"""
独立「测试与诊断」受控 REST 路由（强制默认关闭 + 合成沙箱校验 + 管理员凭证验签）。
===================================================================================
路由清单：
  1. GET    /diagnostics/capabilities          查询诊断能力开关、可用页签、角色、模型与沙箱边界
  2. GET    /diagnostics/patients              仅返回当前合成租户与门店下的虚拟患者目录（VP-xxx）
  3. POST   /diagnostics/chat                  自由对话诊断（固定 auto_feedback=False，拒绝写回参数）
  4. DELETE /diagnostics/sessions/{session_id} 仅清理当前诊断身份作用域内的会话，以 Redis 实测为准
  5. POST   /diagnostics/cleaning/preview      校验合成对象后的只读清洗预演（绝不写库）
  6. GET    /diagnostics/mcp/config            返回服务器生成的脱敏 HTTP / stdio 模板（无真密钥）
  7. POST   /diagnostics/mcp/probe             按预配置 HTTP 地址执行两阶段 MCP 握手检测（解析 HTTP 200 JSON-RPC error）
  8. GET    /diagnostics/cases                 服务端固定维护的诊断场景目录与历史验收参考摘要
  9. POST   /diagnostics/runs                  创建异步诊断场景运行任务（202 Accepted + 幂等去重）
 10. GET    /diagnostics/runs/{run_id}         轮询指定运行任务的真实阶段、证据与业务断言
 11. POST   /diagnostics/runs/{run_id}/cancel  请求取消运行任务（仅服务端确认中止后置 cancelled）
"""

from __future__ import annotations

from datetime import datetime, timezone
import time
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Query, Response, status
import httpx
from pydantic import BaseModel, ConfigDict, Field

from dental_hub.config import business_today_iso
from dental_hub.config import PROJECT_ROOT, get_settings
from dental_hub.db import admin_connection, tenant_connection
from dental_hub.diagnostics.scenarios import (
    build_turn_evidence,
    get_diagnostic_run_manager,
    list_diagnostic_cases,
    load_historical_recheck_summary,
)
from dental_hub.edge_privacy.deidentifier import desensitize_free_text
from dental_hub.edge_privacy.vault import LocalIdentityVault
from dental_hub.mcp_server.agent_runtime import (
    AgentChatRequest,
    _delete_session_state,
    _load_session_state,
    _redis_session_key,
    _run_agent_turn,
)
from dental_hub.mcp_server.auth_and_quota import (
    AgentAppPrincipal,
)
from dental_hub.mcp_server.mcp_protocol import MCP_PROTOCOL_VERSION, MCP_SERVER_NAME, MCP_SERVER_VERSION
from dental_hub.mcp_server.schemas import OperatorContext, OperatorRole
from dental_hub.mcp_server.staff_auth import (
    CURRENT_HTTP_REQUEST,
)
from dental_hub.pipelines.agentic_cleaner import get_agentic_cleaning_engine
from dental_hub.pipelines.feedback_cleaner import AgentFeedbackPayload, _judge_fact, _load_patient_cleaning_context
from dental_hub.pipelines.feedback_facts import Fact, extract_fact, patient_facts
from dental_hub.mcp_server.clinic_agents import ClinicAgentRole

router = APIRouter(prefix="/diagnostics", tags=["测试与诊断（管理员隔离沙箱）"])


def _apply_diag_headers(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, private"
    response.headers["Pragma"] = "no-cache"


def _resolve_diagnostics_admin(
    *,
    response: Response,
    x_operator_id: str | None,
    x_operator_role: str | None,
    x_tenant_id: str | None,
    x_branch_id: str | None,
    x_api_key: str | None,
    authorization: str | None,
) -> tuple[OperatorContext, AgentAppPrincipal]:
    """
    诊断能力总门槛（先于任何模型调用与档案读取执行）：
    1. 检查独立诊断总开关 diagnostics_enabled（默认关闭）；
    2. 拒绝生产环境或非合成模式；
    3. 强制核验已注册 API Key 或 HS256 JWT（不信任可编辑的 Header）；
    4. 以已验签 principal 的权限范围为准，要求具备 ADMIN 权限且属于专用合成租户；
    5. 应用级 Redis 限流并返回标准限流响应头。
    """
    _apply_diag_headers(response)
    settings = get_settings()
    if not settings.diagnostics_enabled:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "status": "disabled",
                "error_code": "DIAGNOSTICS_DISABLED",
                "message": "当前实例未开启「测试与诊断」能力（生产环境默认关闭）",
            },
        )
    if settings.app_env.strip().lower() in ("prod", "production") or not settings.is_synthetic_mode:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "status": "denied",
                "error_code": "DIAGNOSTICS_PRODUCTION_BLOCKED",
                "message": "当前实例处于生产或非合成数据模式，禁止启用诊断实验能力",
            },
        )

    from .auth_deps import resolve_verified_context
    ctx,principal = resolve_verified_context(response=response,x_operator_id=x_operator_id,
        x_operator_role=x_operator_role or "ADMIN",x_tenant_id=x_tenant_id,x_branch_id=x_branch_id,
        x_api_key=x_api_key,authorization=authorization,allowed_roles=frozenset({"ADMIN"}),
        require_mfa=True,mfa_operation="diagnostics:access",diagnostic=True)
    if principal is None:
        raise HTTPException(401,"需要诊断凭证")
    return ctx,principal


def _validate_synthetic_patient_in_scope(
    *,
    tenant_id: str,
    branch_id: str,
    patient_id_or_uuid: str | None,
) -> tuple[str | None, str]:
    """
    在调用模型或执行预演前强制校验目标患者：
    - None / "" -> 模拟未建档访客（允许在合成环境中以只读权限运行）
    - 支持传入患者 UUID 或 VP-xxx；必须存在于当前合成租户、当前门店、未注销且 is_synthetic=TRUE！
    """
    if patient_id_or_uuid is None or not patient_id_or_uuid.strip():
        return None, "模拟未建档访客"

    raw = patient_id_or_uuid.strip()
    vault = LocalIdentityVault()
    target_uuid: str | None = None

    if raw.upper().startswith("VP-"):
        candidates = vault.search_patient_uuids_by_identity(
            tenant_id=tenant_id,
            query=raw.upper(),
            allow_name_search=False,
            limit=20,
        )
        if candidates:
            id_map = vault.lookup_authorized_identities(tenant_id=tenant_id, patient_uuids=candidates, name_mode="NONE")
            for uid in candidates:
                src = str((id_map.get(uid) or {}).get("source_patient_id") or "").upper()
                if src == raw.upper():
                    target_uuid = uid
                    break
            if not target_uuid:
                target_uuid = candidates[0]
    else:
        try:
            target_uuid = str(UUID(raw))
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={
                    "status": "validation_error",
                    "error_code": "INVALID_DIAGNOSTIC_PATIENT_ID",
                    "message": "目标患者标识格式无效，请从合成虚拟患者目录中重新选择",
                },
            ) from exc

    if not target_uuid:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "status": "not_found",
                "error_code": "DIAGNOSTICS_PATIENT_NOT_FOUND",
                "message": "当前合成租户下未找到该诊断患者，请重新选择",
            },
        )

    with tenant_connection(tenant_id) as conn:
        row = conn.execute(
            """
            SELECT patient_uuid, primary_branch_id, is_synthetic, is_deleted
            FROM patient_master_index
            WHERE patient_uuid = %s
            """,
            (target_uuid,),
        ).fetchone()

    if not row or bool(row["is_deleted"]):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "status": "not_found",
                "error_code": "DIAGNOSTICS_PATIENT_NOT_FOUND",
                "message": "目标患者不存在、不属于当前合成租户或已注销",
            },
        )

    if not bool(row["is_synthetic"]):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "status": "denied",
                "error_code": "DIAGNOSTICS_NON_SYNTHETIC_FORBIDDEN",
                "message": "安全拦截：真实普通患者档案严禁用于诊断测试，仅允许选择合成虚拟患者（VP-xxx）",
            },
        )

    if row["primary_branch_id"] and row["primary_branch_id"] != branch_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "status": "denied",
                "error_code": "DIAGNOSTICS_PATIENT_BRANCH_FORBIDDEN",
                "message": f"目标虚拟患者不属于当前诊断门店 {branch_id}，已拒绝访问",
            },
        )

    id_info = vault.lookup_authorized_identities(tenant_id=tenant_id, patient_uuids=[target_uuid], name_mode="NONE").get(
        target_uuid
    ) or {}
    src_code = str(id_info.get("source_patient_id") or "").strip()
    patient_code = src_code.upper() if src_code.upper().startswith("VP-") else f"PT-{target_uuid[:8].upper()}"
    return target_uuid, patient_code


def _diag_operator_scope(principal: AgentAppPrincipal, operator_id: str) -> str:
    return f"DIAG:{principal.app_id}:{operator_id}"


# ---------------------------------------------------------------------------
# 请求模型
# ---------------------------------------------------------------------------


class DiagnosticChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: ClinicAgentRole = Field(default="FRONT_DESK")
    patient_uuid: str | None = Field(default=None, max_length=64)
    session_id: str | None = Field(default=None, max_length=64)
    message: str = Field(..., min_length=1, max_length=2000)
    auto_feedback: bool | None = Field(default=None, description="诊断自由对话禁止开启写回，传 true 将被拒绝")


class DiagnosticCleaningPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    patient_uuid: str = Field(..., min_length=1, max_length=64)
    raw_text: str = Field(..., min_length=1, max_length=3000)
    speaker_role: Literal["DOCTOR", "PATIENT", "CLINIC_STAFF"] = "PATIENT"
    interaction_date: str = Field(default_factory=business_today_iso, pattern=r"^\d{4}-\d{2}-\d{2}$")
    force_judge: bool = True


class DiagnosticMcpProbeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_role: OperatorRole = Field(default="FRONT_DESK", description="按目标角色验证可见工具范围")


class DiagnosticRunCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(..., min_length=2, max_length=64)
    client_request_id: str | None = Field(default=None, max_length=80)
    patient_uuid: str | None = Field(default=None, max_length=64)


# ---------------------------------------------------------------------------
# 1. 能力探测与合成患者目录
# ---------------------------------------------------------------------------


@router.get("/capabilities")
def get_diagnostics_capabilities(
    response: Response,
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: str | None = Header(default="ADMIN", alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    ctx, principal = _resolve_diagnostics_admin(
        response=response,
        x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,
        x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,
        x_api_key=x_api_key,
        authorization=authorization,
    )
    settings = get_settings()
    return {
        "status": "success",
        "enabled": True,
        "environment": settings.diagnostics_environment,
        "environment_label": "合成数据沙箱",
        "app_env": settings.app_env,
        "synthetic_tenant_id": ctx.tenant_id,
        "authorized_branch_id": ctx.branch_id,
        "principal_app_id": principal.app_id,
        "tabs": ["agent", "cleaning", "mcp"],
        "roles": ["FRONT_DESK", "DOCTOR"],
        "can_run_scenarios": True,
        "allow_scenario_mutations": settings.diagnostics_allow_scenario_mutations,
        "models": {
            "front_desk_model": settings.resolved_front_desk_model or None,
            "doctor_model": settings.resolved_doctor_model or None,
            "cleaner_fast_model": settings.resolved_cleaner_fast_model or None,
            "cleaner_judge_model": settings.resolved_cleaner_judge_model or None,
        },
    }


@router.get("/patients")
def list_diagnostics_synthetic_patients(
    response: Response,
    keyword: str | None = Query(default=None, max_length=64),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=40, ge=1, le=120),
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: str | None = Header(default="ADMIN", alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    ctx, _ = _resolve_diagnostics_admin(
        response=response,
        x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,
        x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,
        x_api_key=x_api_key,
        authorization=authorization,
    )
    vault = LocalIdentityVault()
    clean_kw = keyword.strip() if (keyword and keyword.strip()) else None
    matched_vault_uuids = (
        vault.search_patient_uuids_by_identity(tenant_id=ctx.tenant_id, query=clean_kw, allow_name_search=False)
        if clean_kw
        else []
    )

    offset = (page - 1) * limit
    with tenant_connection(ctx.tenant_id) as conn:
        where_parts = [
            "is_deleted = FALSE",
            "is_synthetic = TRUE",
            "(primary_branch_id IS NULL OR primary_branch_id = %s)",
        ]
        params: list[Any] = [ctx.branch_id]
        if clean_kw:
            kw_clauses = ["patient_uuid::text ILIKE %s"]
            params.append(f"%{clean_kw}%")
            if matched_vault_uuids:
                kw_clauses.append("patient_uuid::text = ANY(%s)")
                params.append(matched_vault_uuids)
            where_parts.append(f"({' OR '.join(kw_clauses)})")
        where_sql = " AND ".join(where_parts)

        total = int(
            conn.execute(
                f"SELECT COUNT(*) AS cnt FROM patient_master_index WHERE {where_sql}",
                tuple(params),
            ).fetchone()["cnt"]
            or 0
        )
        rows = conn.execute(
            f"""
            SELECT patient_uuid, primary_branch_id, age_group, gender, lifecycle_stage,
                   jsonb_array_length(clinical_alerts) + jsonb_array_length(allergies) AS alert_count
            FROM patient_master_index
            WHERE {where_sql}
            ORDER BY updated_at DESC, patient_uuid ASC
            LIMIT %s OFFSET %s
            """,
            tuple(params + [limit, offset]),
        ).fetchall()

    uuids = [str(r["patient_uuid"]) for r in rows]
    id_map = vault.lookup_authorized_identities(tenant_id=ctx.tenant_id, patient_uuids=uuids, name_mode="NONE")
    items = []
    for r in rows:
        uid = str(r["patient_uuid"])
        src = str((id_map.get(uid) or {}).get("source_patient_id") or "").strip()
        p_code = src.upper() if src.upper().startswith("VP-") else f"PT-{uid[:8].upper()}"
        items.append(
            {
                "patient_uuid": uid,
                "patient_code": p_code,
                "branch_id": r["primary_branch_id"] or ctx.branch_id,
                "age_group": r["age_group"],
                "gender": r["gender"],
                "lifecycle_stage": r["lifecycle_stage"],
                "alert_count": int(r["alert_count"] or 0),
                "is_synthetic": True,
            }
        )
    # 优先按 VP 编号有序展示，便于测试人员查找 VP-001 / VP-027 / VP-095
    items.sort(key=lambda x: (0 if x["patient_code"].startswith("VP-") else 1, x["patient_code"]))
    total_pages = max(1, (total + limit - 1) // limit)
    return {
        "status": "success",
        "count": len(items),
        "total": total,
        "page": page,
        "page_size": limit,
        "total_pages": total_pages,
        "items": items,
    }


# ---------------------------------------------------------------------------
# 2. 自由对话诊断与会话隔离清理
# ---------------------------------------------------------------------------


@router.post("/chat")
def diagnostics_chat(
    body: DiagnosticChatRequest,
    response: Response,
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: str | None = Header(default="ADMIN", alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    ctx, principal = _resolve_diagnostics_admin(
        response=response,
        x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,
        x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,
        x_api_key=x_api_key,
        authorization=authorization,
    )
    if body.auto_feedback is True:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "status": "denied",
                "error_code": "DIAGNOSTICS_WRITEBACK_FORBIDDEN",
                "message": "诊断自由对话禁止开启回流写库（auto_feedback 固定关闭）",
            },
        )

    validated_uuid, patient_code = _validate_synthetic_patient_in_scope(
        tenant_id=ctx.tenant_id,
        branch_id=ctx.branch_id,
        patient_id_or_uuid=body.patient_uuid,
    )

    op_scope = _diag_operator_scope(principal, ctx.operator_id)
    req_sid = (body.session_id or "").strip()
    had_prior = False
    if req_sid:
        saved = _load_session_state(_redis_session_key(ctx.tenant_id, ctx.branch_id, op_scope, req_sid))
        had_prior = bool(saved and isinstance(saved.get("history"), list) and len(saved["history"]) > 0)

    try:
        turn = _run_agent_turn(
            tenant_id=ctx.tenant_id,
            branch_id=ctx.branch_id,
            operator_id=op_scope,
            body=AgentChatRequest(
                session_id=req_sid or None,
                role=body.role,
                patient_uuid=validated_uuid if validated_uuid is not None else ("" if body.patient_uuid == "" else None),
                message=body.message.strip(),
                auto_feedback=False,
            ),
        )
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"status": "error", "error_code": "DIAGNOSTICS_LLM_UNAVAILABLE", "message": str(exc)},
        ) from exc

    checked_at = datetime.now(timezone.utc).isoformat()
    evidence = build_turn_evidence(turn_payload=turn, had_prior_history=had_prior, checked_at=checked_at)
    gv = turn.get("guardrail_verdict") or {}
    return {
        **turn,
        "patient_code": patient_code if validated_uuid else "模拟未建档访客",
        "checked_at": checked_at,
        "verdict": "not_evaluated",
        "guardrail_passed": bool(gv.get("passed", False)),
        "evidence": [e.model_dump() for e in evidence],
        "assertions": [],
    }


@router.delete("/sessions/{session_id}")
def delete_diagnostics_session(
    session_id: str,
    response: Response,
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: str | None = Header(default="ADMIN", alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    ctx, principal = _resolve_diagnostics_admin(
        response=response,
        x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,
        x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,
        x_api_key=x_api_key,
        authorization=authorization,
    )
    op_scope = _diag_operator_scope(principal, ctx.operator_id)
    existed, redis_ok = _delete_session_state(_redis_session_key(ctx.tenant_id, ctx.branch_id, op_scope, session_id))
    if not redis_ok:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "status": "error",
                "error_code": "SESSION_STORE_UNAVAILABLE",
                "message": "Redis 会话存储暂时不可用，无法确认诊断会话已清空，请稍后重试",
            },
        )
    return {"status": "success", "session_id": session_id, "cleared": existed}


# ---------------------------------------------------------------------------
# 3. 只读清洗预演（绝不写库）
# ---------------------------------------------------------------------------


@router.post("/cleaning/preview")
def diagnostics_cleaning_preview(
    body: DiagnosticCleaningPreviewRequest,
    response: Response,
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: str | None = Header(default="ADMIN", alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    ctx, _ = _resolve_diagnostics_admin(
        response=response,
        x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,
        x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,
        x_api_key=x_api_key,
        authorization=authorization,
    )
    validated_uuid, patient_code = _validate_synthetic_patient_in_scope(
        tenant_id=ctx.tenant_id,
        branch_id=ctx.branch_id,
        patient_id_or_uuid=body.patient_uuid,
    )
    assert validated_uuid is not None

    deid = desensitize_free_text(body.raw_text)
    clean_text = deid.cleaned_text
    if not clean_text.strip():
        raise HTTPException(422, "请填写有效文本")
    with admin_connection() as conn:
        history_rows, existing_alerts_ctx, billing_summary = _load_patient_cleaning_context(
            conn, tenant_id=ctx.tenant_id, patient_uuid=validated_uuid,branch_id=ctx.branch_id
        )
    payload = AgentFeedbackPayload(tenant_id=ctx.tenant_id, branch_id=ctx.branch_id,
                                   patient_uuid=validated_uuid, interaction_date=body.interaction_date,
                                   source_channel="DIAGNOSTICS_CLEANING_PREVIEW", messages=[])
    facts = patient_facts(clean_text) if body.speaker_role == "PATIENT" else [Fact(clean_text)]
    cleaner = get_agentic_cleaning_engine()
    decisions = []
    assessed = []
    for fact in facts:
        outcome, verdict = extract_fact(
            fact, cleaner, speaker_role=body.speaker_role, interaction_date=body.interaction_date,
            source_channel=payload.source_channel, patient_history=history_rows,
            existing_alerts=existing_alerts_ctx, billing_summary=billing_summary, force_judge=body.force_judge,
        )
        verdict, contract, reason = _judge_fact(payload, body.speaker_role, fact, outcome, verdict, history_rows)
        decisions.append({
            "kind": fact.kind, "outcome": contract["cleaning_outcome"], "reason": reason,
            "evidence_quote": fact.text, "char_start": fact.start, "char_end": fact.start + len(fact.text),
            "sites": outcome.extraction.anatomical_sites,
        })
        assessed.append((fact, outcome, verdict, contract, reason))
    priority = ("VERIFIED", "PATIENT_REPORTED", "CONFLICT_ISOLATED", "EVIDENCE_ISOLATED", "DEDUPLICATED", "IGNORED")
    fact, outcome, verdict, contract, reason = min(assessed, key=lambda row: priority.index(row[3]["cleaning_outcome"]))
    ext = outcome.extraction
    jud = outcome.judgement

    return {
        "status": "success",
        "dry_run": True,
        "written_to_archive": False,
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "patient_uuid": validated_uuid,
        "patient_code": patient_code,
        "speaker_role": body.speaker_role,
        "cleaned_text": clean_text,
        "redacted_pii_count": deid.redacted_count,
        "gate_decision": ext.decision,
        "decision_reason": reason,
        "fact_decisions": decisions,
        "cleaning_outcome": contract["cleaning_outcome"],
        "effective_verdict": verdict,
        "proposed_verification_status": contract.get("verification_status", "NOOP"),
        "effective_confidence": contract.get("effective_confidence", 0),
        "needs_manual_review": contract.get("needs_manual_review", False),
        "review_status_label": contract.get("review_status_label", "证据不符，隔离存证"),
        "anatomical_sites": list(ext.anatomical_sites or []),
        "event_type": ext.event_type,
        "diagnosis_codes": list(ext.diagnosis_codes or []),
        "procedure_codes": list(ext.procedure_codes or []),
        "surfaces": list(ext.surfaces or []),
        "clinical_signs": list(ext.clinical_signs or []),
        "clinical_summary": fact.text if body.speaker_role == "PATIENT" else ext.clinical_summary or "",
        "evidence_quote": ext.evidence_quote,
        "char_start": fact.start + outcome.char_start if outcome.char_start is not None else None,
        "char_end": fact.start + outcome.char_end if outcome.char_end is not None else None,
        "active_alerts": [a.model_dump() for a in outcome.active_alerts],
        "negated_alerts": [a.model_dump() for a in ext.clinical_alerts if a.negated],
        "judgement": jud.model_dump() if jud else None,
        "extractor_model": outcome.extractor_model,
        "judge_model": outcome.judge_model,
        "repair_attempts": outcome.repair_attempts,
        "total_tokens": sum(item[1].total_tokens for item in assessed),
        "total_latency_ms": sum(item[1].total_latency_ms for item in assessed),
    }


# ---------------------------------------------------------------------------
# 4. MCP 接入模板（脱敏）与按需 HTTP 两阶段探测
# ---------------------------------------------------------------------------


def _probe_roles(ctx, principal) -> list[str]:
    # 员工 Cookie 的角色由会话决定。模拟对话的角色范围不能用于 HTTP 探测。
    if principal.auth_mode == "STAFF_SESSION":
        return [ctx.operator_role]
    return [role for role in ("ADMIN", "DOCTOR", "FRONT_DESK") if role in principal.allowed_roles]


@router.get("/mcp/config")
def get_diagnostics_mcp_config(
    response: Response,
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: str | None = Header(default="ADMIN", alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    ctx, principal = _resolve_diagnostics_admin(
        response=response,
        x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,
        x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,
        x_api_key=x_api_key,
        authorization=authorization,
    )
    settings = get_settings()
    probe_url = (
        settings.diagnostics_mcp_probe_url.strip()
        or settings.public_mcp_base_url.strip()
        or f"http://{settings.mcp_host}:{settings.mcp_port}/mcp"
    )
    modern_meta = {
        "io.modelcontextprotocol/protocolVersion": MCP_PROTOCOL_VERSION,
        "io.modelcontextprotocol/clientCapabilities": {},
        "io.modelcontextprotocol/clientInfo": {"name": "clinic-mcp-host", "version": "2.2.0"},
    }
    return {
        "status": "success",
        "server_name": MCP_SERVER_NAME,
        "server_version": MCP_SERVER_VERSION,
        "protocol_version": MCP_PROTOCOL_VERSION,
        "probe_roles": _probe_roles(ctx, principal),
        "probe_scope_note": "员工登录仅检测当前身份。外部客户端的可见工具由各自的凭证决定。",
        "streamable_http": {
            "url": probe_url,
            "method": "POST",
            "required_headers": {
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                "MCP-Protocol-Version": MCP_PROTOCOL_VERSION,
                "Mcp-Method": "server/discover",
                "X-Operator-Id": "<OPERATOR_ID>",
                "X-Operator-Role": "<AUTHORIZED_ROLE>",
                "X-Tenant-Id": ctx.tenant_id,
                "X-Branch-Id": ctx.branch_id,
                "X-API-Key": "<YOUR_REGISTERED_API_KEY>",
            },
            "sample_discover": {
                "jsonrpc": "2.0",
                "id": "discover-1",
                "method": "server/discover",
                "params": {"_meta": modern_meta},
            },
            "sample_tools_list": {
                "jsonrpc": "2.0",
                "id": "tools-list-1",
                "method": "tools/list",
                "params": {"_meta": modern_meta},
            },
        },
        "stdio_template": {
            "working_directory": str(PROJECT_ROOT),
            "command": "python",
            "args": [
                "-m",
                "dental_hub.mcp_server.mcp_stdio",
                "--role",
                "DOCTOR",
                "--operator-id",
                "<OPERATOR_ID>",
                "--api-key",
                "<YOUR_REGISTERED_API_KEY>",
            ],
            "env": {
                "PYTHONPATH": "src",
                "DEFAULT_TENANT_ID": ctx.tenant_id,
                "DEFAULT_BRANCH_ID": ctx.branch_id,
            },
            "mcp_json": {
                "mcpServers": {
                    "dental-agent-data-hub": {
                        "command": "python",
                        "args": [
                            "-m",
                            "dental_hub.mcp_server.mcp_stdio",
                            "--role",
                            "DOCTOR",
                            "--operator-id",
                            "<OPERATOR_ID>",
                            "--api-key",
                            "<YOUR_REGISTERED_API_KEY>",
                        ],
                        "cwd": str(PROJECT_ROOT),
                        "env": {"PYTHONPATH": "src"},
                    }
                }
            },
        },
    }


def _encode_mcp_name(value: str) -> str:
    import base64

    try:
        value.encode("ascii")
        return value
    except UnicodeEncodeError:
        return f"=?base64?{base64.b64encode(value.encode('utf-8')).decode('ascii')}?="


def _http_post_jsonrpc(url: str, headers: dict[str, str], payload: dict[str, Any]) -> tuple[int, dict[str, Any] | None, str | None]:
    """向预配置 HTTP MCP 端点发送 JSON-RPC 请求（兼容 JSON 与 SSE 响应），返回 (http_status, json_body, transport_error)。"""
    import json as _json

    try:
        with httpx.Client(timeout=6.0, trust_env=False) as client:
            r = client.post(url, headers=headers, json=payload)
        ctype = (r.headers.get("content-type") or "").lower()
        if "text/event-stream" in ctype:
            final_frame = None
            for line in r.text.splitlines():
                if line.startswith("data:"):
                    raw = line[5:].strip()
                    if not raw:
                        continue
                    try:
                        obj = _json.loads(raw)
                    except ValueError:
                        return r.status_code, None, "SSE 响应帧 JSON 损坏"
                    if isinstance(obj, dict) and ("result" in obj or "error" in obj):
                        final_frame = obj
            if final_frame is None:
                return r.status_code, None, "SSE 响应缺少终帧"
            return r.status_code, final_frame, None
        try:
            body = r.json()
        except Exception:
            return r.status_code, None, f"端点返回非 JSON 响应 (HTTP {r.status_code})"
        return r.status_code, body if isinstance(body, dict) else None, None
    except Exception as exc:
        return 0, None, f"HTTP 传输连接失败：{exc}"


def _build_probe_envelope(method: str, req_id: str, extra_params: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "method": method,
        "params": {
            **(extra_params or {}),
            "_meta": {
                "io.modelcontextprotocol/protocolVersion": MCP_PROTOCOL_VERSION,
                "io.modelcontextprotocol/clientCapabilities": {},
                "io.modelcontextprotocol/clientInfo": {"name": "dental-hub-diagnostics-probe", "version": "2.2.0"},
                "traceId": req_id,
            },
        },
    }


def _check_rpc_stage(
    *,
    expected_id: str,
    http_status: int,
    body: dict[str, Any] | None,
    transport_err: str | None,
    stage_label: str,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    if transport_err:
        return None, {"status": "failed", "http_status": http_status, "error_message": transport_err}
    if http_status != 200 or not body:
        detail_msg = (
            (body.get("detail") or {}).get("message")
            if isinstance(body, dict) and isinstance(body.get("detail"), dict)
            else ((body.get("error") or {}).get("message") if isinstance(body, dict) and isinstance(body.get("error"), dict) else f"HTTP {http_status}")
        )
        return None, {"status": "failed", "http_status": http_status, "error_message": f"{stage_label} HTTP 异常：{detail_msg}"}
    if body.get("jsonrpc") != "2.0" or body.get("id") != expected_id or isinstance(body.get("id"), bool):
        return None, {"status": "failed", "http_status": http_status, "error_message": f"{stage_label} 响应 ID 绑定不匹配"}
    if "error" in body and body["error"] is not None:
        err_obj = body["error"]
        msg = err_obj.get("message") if isinstance(err_obj, dict) else str(err_obj)
        code = err_obj.get("code") if isinstance(err_obj, dict) else None
        return None, {
            "status": "failed",
            "http_status": http_status,
            "jsonrpc_error_code": code,
            "error_message": f"JSON-RPC error ({code}): {msg}",
        }
    res_obj = body.get("result")
    if not isinstance(res_obj, dict):
        return None, {"status": "failed", "http_status": http_status, "error_message": f"{stage_label} 缺少对象 result"}
    return res_obj, None


@router.post("/mcp/probe")
def probe_diagnostics_mcp(
    body: DiagnosticMcpProbeRequest,
    response: Response,
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: str | None = Header(default="ADMIN", alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    """
    按标准 MCP (2026-07-28) 执行三阶段只读探测：
    1. server/discover：核对请求 id、supportedVersions、capabilities 与服务端信息；失败立即停止后续阶段；
    2. tools/list：核对按目标角色过滤后的真实可见工具集合；
    3. resources/read：读取目标角色授权的只读资源（ADMIN -> gateway/health；其余角色 -> 门店现行价目表）。
    """
    from uuid import uuid4

    ctx, principal = _resolve_diagnostics_admin(
        response=response,
        x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,
        x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,
        x_api_key=x_api_key,
        authorization=authorization,
    )
    settings = get_settings()
    probe_url = settings.diagnostics_mcp_probe_url.strip() or f"http://{settings.mcp_host}:{settings.mcp_port}/mcp"
    checked_at = datetime.now(timezone.utc).isoformat()
    t0 = time.perf_counter()

    if body.target_role not in _probe_roles(ctx, principal):
        raise HTTPException(status_code=403, detail="当前凭证无法检测该角色，请使用对应的授权凭证")
    effective_probe_role: OperatorRole = body.target_role
    base_headers: dict[str, str] = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": MCP_PROTOCOL_VERSION,
        "X-Operator-Id": ctx.operator_id,
        "X-Operator-Role": effective_probe_role,
        "X-Tenant-Id": ctx.tenant_id,
        "X-Branch-Id": ctx.branch_id,
        "X-Agent-Id": principal.app_id,
    }
    if principal.auth_mode == "STAFF_SESSION":
        cur_req = CURRENT_HTTP_REQUEST.get()
        if cur_req and cur_req.headers.get("cookie"):
            base_headers["Cookie"] = cur_req.headers["cookie"]
            if cur_req.headers.get("x-csrf-token"):
                base_headers["X-CSRF-Token"] = cur_req.headers["x-csrf-token"]
            if cur_req.headers.get("origin"):
                base_headers["Origin"] = cur_req.headers["origin"]
    elif x_api_key:
        base_headers["X-API-Key"] = x_api_key
    elif authorization:
        base_headers["Authorization"] = authorization

    # 阶段 1：server/discover
    disc_id = str(uuid4())
    disc_hdrs = {**base_headers, "Mcp-Method": "server/discover", "X-Trace-Id": disc_id}
    disc_payload = _build_probe_envelope("server/discover", disc_id)
    disc_http, disc_body, disc_err = _http_post_jsonrpc(probe_url, disc_hdrs, disc_payload)
    disc_res, disc_fail = _check_rpc_stage(
        expected_id=disc_id,
        http_status=disc_http,
        body=disc_body,
        transport_err=disc_err,
        stage_label="server/discover",
    )
    if disc_fail is not None:
        discover_stage = disc_fail
    else:
        assert disc_res is not None
        sup_vers = disc_res.get("supportedVersions")
        caps = disc_res.get("capabilities")
        if not isinstance(sup_vers, list) or MCP_PROTOCOL_VERSION not in sup_vers or not isinstance(caps, dict):
            discover_stage = {
                "status": "failed",
                "http_status": disc_http,
                "error_message": "server/discover 缺少有效的 supportedVersions 或 capabilities",
            }
        else:
            meta_obj = disc_res.get("_meta") if isinstance(disc_res.get("_meta"), dict) else {}
            server_info = meta_obj.get("io.modelcontextprotocol/serverInfo")
            if not isinstance(server_info, dict):
                server_info = {}
            discover_stage = {
                "status": "passed",
                "http_status": disc_http,
                "protocol_version": str(disc_res.get("protocolVersion") or MCP_PROTOCOL_VERSION),
                "supported_versions": [str(v) for v in sup_vers],
                "capabilities": sorted(str(k) for k in caps.keys()),
                "server_name": str(server_info.get("name") or MCP_SERVER_NAME),
                "server_version": str(server_info.get("version") or MCP_SERVER_VERSION),
            }

    if discover_stage["status"] != "passed":
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        return {
            "status": "failed",
            "checked_at": checked_at,
            "probe_url": probe_url,
            "effective_role": effective_probe_role,
            "latency_ms": elapsed_ms,
            "discover": discover_stage,
            "tools_list": {
                "status": "skipped",
                "reason": "server/discover 未通过，已停止后续 tools/list 检测",
            },
            "resource_read": {
                "status": "skipped",
                "reason": "server/discover 未通过，已停止后续授权只读资源检测",
            },
            "tools": [],
        }

    # 阶段 2：tools/list
    list_id = str(uuid4())
    list_hdrs = {**base_headers, "Mcp-Method": "tools/list", "X-Trace-Id": list_id}
    list_payload = _build_probe_envelope("tools/list", list_id)
    list_http, list_body, list_err = _http_post_jsonrpc(probe_url, list_hdrs, list_payload)
    list_res, list_fail = _check_rpc_stage(
        expected_id=list_id,
        http_status=list_http,
        body=list_body,
        transport_err=list_err,
        stage_label="tools/list",
    )
    tools: list[dict[str, Any]] = []
    if list_fail is not None:
        list_stage: dict[str, Any] = list_fail
    else:
        assert list_res is not None
        raw_tools = list_res.get("tools")
        if not isinstance(raw_tools, list):
            list_stage = {
                "status": "failed",
                "http_status": list_http,
                "error_message": "响应缺少预期字段 result.tools 数组",
            }
        else:
            tools = [t for t in raw_tools if isinstance(t, dict)]
            list_stage = {"status": "passed", "http_status": list_http, "count": len(tools)}

    # 阶段 3：授权只读资源验证（resources/read）
    probe_uri = (
        "dental-hub://gateway/health"
        if effective_probe_role in ("ADMIN", "SYSTEM")
        else f"dental-hub://pricing/{ctx.branch_id}/active"
    )
    if list_stage["status"] != "passed":
        resource_stage: dict[str, Any] = {
            "status": "skipped",
            "uri": probe_uri,
            "reason": "tools/list 未通过，已停止授权只读资源检测",
        }
    else:
        res_id = str(uuid4())
        res_hdrs = {
            **base_headers,
            "Mcp-Method": "resources/read",
            "Mcp-Name": _encode_mcp_name(probe_uri),
            "X-Trace-Id": res_id,
        }
        res_payload = _build_probe_envelope("resources/read", res_id, {"uri": probe_uri})
        res_http, res_body, res_err = _http_post_jsonrpc(probe_url, res_hdrs, res_payload)
        res_obj, res_fail = _check_rpc_stage(
            expected_id=res_id,
            http_status=res_http,
            body=res_body,
            transport_err=res_err,
            stage_label="resources/read",
        )
        if res_fail is not None:
            resource_stage = {**res_fail, "uri": probe_uri}
        else:
            assert res_obj is not None
            contents = res_obj.get("contents")
            if not isinstance(contents, list) or not contents or contents[0].get("uri") != probe_uri:
                resource_stage = {
                    "status": "failed",
                    "uri": probe_uri,
                    "http_status": res_http,
                    "error_message": "授权只读资源返回内容缺失或 URI 不匹配",
                }
            else:
                resource_stage = {
                    "status": "passed",
                    "uri": probe_uri,
                    "http_status": res_http,
                    "mime_type": contents[0].get("mimeType"),
                }

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    overall = (
        "passed"
        if discover_stage["status"] == "passed"
        and list_stage["status"] == "passed"
        and resource_stage["status"] == "passed"
        else "failed"
    )
    return {
        "status": overall,
        "checked_at": checked_at,
        "probe_url": probe_url,
        "effective_role": effective_probe_role,
        "latency_ms": elapsed_ms,
        "discover": discover_stage,
        "tools_list": list_stage,
        "resource_read": resource_stage,
        "tools": tools,
    }


# ---------------------------------------------------------------------------
# 5. 诊断场景目录与异步运行器
# ---------------------------------------------------------------------------


@router.get("/cases")
def get_diagnostics_cases(
    response: Response,
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: str | None = Header(default="ADMIN", alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    _resolve_diagnostics_admin(
        response=response,
        x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,
        x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,
        x_api_key=x_api_key,
        authorization=authorization,
    )
    settings = get_settings()
    cases = list_diagnostic_cases()
    return {
        "status": "success",
        "allow_scenario_mutations": settings.diagnostics_allow_scenario_mutations,
        "historical_report": load_historical_recheck_summary(),
        "items": [c.model_dump() for c in cases],
    }


@router.post("/runs", status_code=status.HTTP_202_ACCEPTED)
def create_diagnostics_run(
    body: DiagnosticRunCreateRequest,
    response: Response,
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: str | None = Header(default="ADMIN", alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    ctx, principal = _resolve_diagnostics_admin(
        response=response,
        x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,
        x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,
        x_api_key=x_api_key,
        authorization=authorization,
    )
    override_uuid, override_code = _validate_synthetic_patient_in_scope(
        tenant_id=ctx.tenant_id,
        branch_id=ctx.branch_id,
        patient_id_or_uuid=body.patient_uuid,
    )
    settings = get_settings()
    mgr = get_diagnostic_run_manager()
    try:
        run = mgr.start_run(
            case_id=body.case_id.strip(),
            owner_app_id=principal.app_id,
            operator_id=ctx.operator_id,
            tenant_id=ctx.tenant_id,
            branch_id=ctx.branch_id,
            client_request_id=body.client_request_id,
            override_patient_uuid=override_uuid,
            override_patient_code=override_code if override_uuid else None,
            allow_mutations=settings.diagnostics_allow_scenario_mutations,
        )
    except KeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"status": "not_found", "error_code": "DIAGNOSTICS_CASE_NOT_FOUND", "message": str(exc)},
        ) from exc
    except PermissionError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"status": "denied", "error_code": "DIAGNOSTICS_MUTATION_DISABLED", "message": str(exc)},
        ) from exc
    return run.model_dump()


@router.get("/runs/{run_id}")
def get_diagnostics_run(
    run_id: str,
    response: Response,
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: str | None = Header(default="ADMIN", alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    ctx, principal = _resolve_diagnostics_admin(
        response=response,
        x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,
        x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,
        x_api_key=x_api_key,
        authorization=authorization,
    )
    run = get_diagnostic_run_manager().get_run(
        run_id=run_id.strip(),
        owner_app_id=principal.app_id,
        tenant_id=ctx.tenant_id,
    )
    if not run:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"status": "not_found", "error_code": "DIAGNOSTICS_RUN_NOT_FOUND", "message": "未找到该诊断运行记录或无权查看"},
        )
    return run.model_dump()


@router.post("/runs/{run_id}/cancel")
def cancel_diagnostics_run(
    run_id: str,
    response: Response,
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: str | None = Header(default="ADMIN", alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    ctx, principal = _resolve_diagnostics_admin(
        response=response,
        x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,
        x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,
        x_api_key=x_api_key,
        authorization=authorization,
    )
    run = get_diagnostic_run_manager().cancel_run(
        run_id=run_id.strip(),
        owner_app_id=principal.app_id,
        tenant_id=ctx.tenant_id,
    )
    if not run:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"status": "not_found", "error_code": "DIAGNOSTICS_RUN_NOT_FOUND", "message": "未找到该诊断运行记录或无权操作"},
        )
    return run.model_dump()
