from __future__ import annotations

import json

from typing import Any, Literal
from uuid import UUID

from .schemas import labels
from fastapi import APIRouter, Header, HTTPException, Query, Response
from pydantic import BaseModel, Field

from dental_hub.config import business_today_iso
from dental_hub.db import admin_connection, tenant_connection
from dental_hub.edge_privacy.deidentifier import desensitize_free_text
from dental_hub.edge_privacy.vault import LocalIdentityVault
from dental_hub.mcp_server.schemas import OperatorContext, OperatorRole
from dental_hub.pipelines.agentic_cleaner import get_agentic_cleaning_engine
from dental_hub.pipelines.cleaning_helpers import evidence_spans, parse_cleaning_evidence
from dental_hub.pipelines.cleaning_helpers import quality_summary
from dental_hub.pipelines.feedback_cleaner import _load_patient_cleaning_context, resolve_cleaning_verification_contract

from .auth_and_quota import resolve_verified_context
router=APIRouter()


class CleaningPreviewRequest(BaseModel):
    patient_uuid: UUID
    raw_text: str = Field(..., min_length=1, max_length=3000)
    speaker_role: Literal["DOCTOR", "PATIENT", "CLINIC_STAFF"] = "DOCTOR"
    interaction_date: str = Field(default_factory=business_today_iso, pattern=r"^\d{4}-\d{2}-\d{2}$")
    force_judge: bool = True


class DraftReviewRequest(BaseModel):
    decision: Literal["APPROVED", "REJECTED"]
    review_note: str = Field(default="", max_length=500)


def _build_conflict_item(conn, r: dict[str, Any]) -> dict[str, Any]:
    hist_rows = conn.execute(
        """
        SELECT event_id, encounter_date, anatomical_site, event_type, standard_code,
               raw_description, confidence_score, verification_status, verified_by_billing
        FROM clinical_anatomical_events
        WHERE patient_uuid = %s AND anatomical_site = %s AND branch_id = %s
          AND event_id <> %s AND verification_status = 'VERIFIED'
        ORDER BY encounter_date DESC
        LIMIT 3
        """,
        (r["patient_uuid"], r["anatomical_site"], r["branch_id"], r["event_id"]),
    ).fetchall()
    attrs = r["structured_attributes"] or {}
    native_parse = parse_cleaning_evidence(
        r["raw_description"],
        is_treatment_plan=(r["event_type"] == "TREATMENT_PLAN" or str(r["standard_code"] or "").startswith("PLAN_")),
    )
    return labels({
        "event_id": str(r["event_id"]),
        "patient_uuid": str(r["patient_uuid"]),
        "encounter_date": str(r["encounter_date"]),
        "anatomical_site": r["anatomical_site"],
        "event_type": r["event_type"],
        "standard_code": r["standard_code"],
        "raw_description": r["raw_description"],
        "evidence_spans": native_parse["evidence_spans"],
        "native_parse": {
            "engine": native_parse["engine"],
            "elapsed_us": native_parse["elapsed_us"],
            "fdi_codes": native_parse["fdi_codes"],
            "findings": native_parse["findings"],
            "surfaces": native_parse["surfaces"],
            "clinical_signs": native_parse["clinical_signs"],
        },
        "confidence_score": float(r["confidence_score"]),
        "verification_status": r["verification_status"],
        "source_system": r["source_system"],
        "created_at": r["created_at"].isoformat() if r["created_at"] else None,
        "updated_at": r["updated_at"].isoformat() if r["updated_at"] else None,
        "last_audit_rule": r["last_audit_rule"],
        "last_audit_detail": r["last_audit_detail"],
        "judge_reasoning": attrs.get("judge_reasoning"),
        "extractor_model": r["extractor_model"] or attrs.get("extractor_model"),
        "judge_model": attrs.get("judge_model"),
        "raw_id": str(r["raw_id"]) if r["raw_id"] else None,
        "fact_decisions": [
            {key: fact.get(key) for key in ("kind", "outcome", "char_start", "char_end", "evidence_quote", "sites", "reason")}
            for fact in (r.get("fact_decisions") or []) if isinstance(fact, dict)
        ],
        "evidence_quote": r["evidence_quote"],
        "char_start": r["char_start"],
        "char_end": r["char_end"],
        "structured_attributes": attrs,
        "conflicting_history": [
            {
                "event_id": str(h["event_id"]),
                "encounter_date": str(h["encounter_date"]),
                "anatomical_site": h["anatomical_site"],
                "standard_code": h["standard_code"],
                "raw_description": h["raw_description"],
                "confidence_score": float(h["confidence_score"]),
                "verification_status": h["verification_status"],
                "verified_by_billing": bool(h["verified_by_billing"]),
            }
            for h in hist_rows
        ],
    })


@router.get("/governance/cleaning-feed/{event_id}", tags=["平台可观测与质控"])
@router.get("/governance/conflicts/{event_id}", tags=["平台可观测与质控"], include_in_schema=False)
def get_clinical_conflict_detail(
    event_id: UUID,
    response: Response,
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: OperatorRole | None = Header(default=None, alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_agent_id: str = Header(default="HTTP_OPS_CLIENT", alias="X-Agent-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    """按事件编号读取清洗结果、原文证据和同部位历史。"""
    ctx, _ = resolve_verified_context(
        response=response,
        x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,
        x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,
        x_agent_id=x_agent_id,
        x_api_key=x_api_key,
        authorization=authorization,
        allowed_roles=frozenset({"ADMIN", "DOCTOR", "SYSTEM"}),
        require_mfa=True,
        mfa_operation="conflicts:detail",
    )
    with tenant_connection(ctx.tenant_id) as conn:
        row = conn.execute(
            """
            SELECT e.event_id, e.patient_uuid, e.branch_id, e.encounter_date, e.anatomical_site,
                   e.event_type, e.standard_code, e.raw_description, e.confidence_score,
                   e.verification_status, e.structured_attributes, e.source_system,
                   e.created_at, e.updated_at,
                   a.rule_code AS last_audit_rule, a.detail_message AS last_audit_detail,
                   l.raw_id, l.evidence_quote, l.char_start, l.char_end, l.extractor_model,
                   raw.desensitized_payload->'fact_decisions' AS fact_decisions
            FROM clinical_anatomical_events e
            LEFT JOIN LATERAL (
                SELECT rule_code, detail_message
                FROM reconciliation_audit_log
                WHERE target_event_id = e.event_id
                ORDER BY evaluated_at DESC
                LIMIT 1
            ) a ON TRUE
            LEFT JOIN LATERAL (
                SELECT raw_id, evidence_quote, char_start, char_end, extractor_model
                FROM data_lineage_links
                WHERE target_table = 'clinical_anatomical_events' AND target_record_id = e.event_id
                ORDER BY created_at DESC
                LIMIT 1
            ) l ON TRUE
            LEFT JOIN raw_ingestion_records raw ON raw.tenant_id=e.tenant_id AND raw.raw_id=l.raw_id
              AND raw.desensitized_payload->>'patient_uuid'=e.patient_uuid::text
            WHERE e.event_id = %s AND (%s OR e.branch_id = %s)
            """,
            (event_id, ctx.operator_role in {"ADMIN", "SYSTEM"}, ctx.branch_id),
        ).fetchone()
        if not row:
            raise HTTPException(
                status_code=404,
                detail={"error_code": "EVENT_NOT_FOUND", "message": f"未找到目标临床事件 {event_id}"},
            )
        item = _build_conflict_item(conn, row)
    return {"status": "success", "item": item}


@router.get("/governance/conflicts", tags=["平台可观测与质控"], include_in_schema=False)
def list_clinical_conflicts(
    response: Response,
    status_filter: Literal["ALL", "CONFLICT_PENDING", "PENDING_REVIEW"] = Query(default="ALL"),
    limit: int = Query(default=20, ge=1, le=100),
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: OperatorRole | None = Header(default=None, alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_agent_id: str = Header(default="HTTP_OPS_CLIENT", alias="X-Agent-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    ctx, _ = resolve_verified_context(
        response=response,
        x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,
        x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,
        x_agent_id=x_agent_id,
        x_api_key=x_api_key,
        authorization=authorization,
        allowed_roles=frozenset({"ADMIN", "DOCTOR", "SYSTEM"}),
        require_mfa=True,
        mfa_operation="conflicts:list",
    )
    target_statuses = (
        ["CONFLICT_PENDING", "PENDING_REVIEW"] if status_filter == "ALL" else [status_filter]
    )
    with tenant_connection(ctx.tenant_id) as conn:
        rows = conn.execute(
            """
            SELECT e.event_id, e.patient_uuid, e.branch_id, e.encounter_date, e.anatomical_site,
                   e.event_type, e.standard_code, e.raw_description, e.confidence_score,
                   e.verification_status, e.structured_attributes, e.source_system,
                   e.created_at, e.updated_at,
                   a.rule_code AS last_audit_rule, a.detail_message AS last_audit_detail,
                   l.raw_id, l.evidence_quote, l.char_start, l.char_end, l.extractor_model
            FROM clinical_anatomical_events e
            LEFT JOIN LATERAL (
                SELECT rule_code, detail_message
                FROM reconciliation_audit_log
                WHERE target_event_id = e.event_id
                ORDER BY evaluated_at DESC
                LIMIT 1
            ) a ON TRUE
            LEFT JOIN LATERAL (
                SELECT raw_id, evidence_quote, char_start, char_end, extractor_model
                FROM data_lineage_links
                WHERE target_table = 'clinical_anatomical_events' AND target_record_id = e.event_id
                ORDER BY created_at DESC
                LIMIT 1
            ) l ON TRUE
            WHERE e.verification_status = ANY(%s) AND e.branch_id = %s
            ORDER BY e.updated_at DESC
            LIMIT %s
            """,
            (target_statuses, ctx.branch_id, limit),
        ).fetchall()

        items = [_build_conflict_item(conn, r) for r in rows]
    return {"status": "success", "count": len(items), "items": items}


@router.get("/governance/drafts", tags=["平台可观测与质控"])
def list_action_drafts(
    response: Response,
    status_filter: str = Query(default="PENDING_APPROVAL"),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=20, ge=1, le=100),
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: OperatorRole | None = Header(default=None, alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_agent_id: str = Header(default="HTTP_OPS_CLIENT", alias="X-Agent-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    ctx, _ = resolve_verified_context(
        response=response,
        x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,
        x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,
        x_agent_id=x_agent_id,
        x_api_key=x_api_key,
        authorization=authorization,
        allowed_roles=frozenset({"ADMIN", "DOCTOR", "SYSTEM"}),
        require_mfa=True,
        mfa_operation="drafts:list",
    )
    offset = (page - 1) * limit
    with tenant_connection(ctx.tenant_id) as conn:
        total = int(
            conn.execute(
                "SELECT COUNT(*) AS cnt FROM agent_action_drafts WHERE status = %s AND branch_id = %s",
                (status_filter,ctx.branch_id),
            ).fetchone()["cnt"]
            or 0
        )
        rows = conn.execute(
            """
            SELECT draft_id, branch_id, agent_id, action_type, target_patient_uuid,
                   payload, citations, status, reviewer_id, created_at
            FROM agent_action_drafts
            WHERE status = %s AND branch_id = %s
            ORDER BY created_at DESC
            LIMIT %s OFFSET %s
            """,
            (status_filter, ctx.branch_id, limit, offset),
        ).fetchall()
    total_pages = max(1, (total + limit - 1) // limit)
    return labels({
        "status": "success",
        "count": len(rows),
        "total": total,
        "page": page,
        "page_size": limit,
        "total_pages": total_pages,
        "items": [
            {
                "draft_id": str(r["draft_id"]),
                "branch_id": r["branch_id"],
                "agent_id": r["agent_id"],
                "action_type": r["action_type"],
                "target_patient_uuid": str(r["target_patient_uuid"]),
                "payload": r["payload"],
                "citations": r["citations"],
                "status": r["status"],
                "reviewer_id": r["reviewer_id"],
                "created_at": r["created_at"].isoformat(),
            }
            for r in rows
        ],
    })


def execute_review_action_draft(
    ctx: OperatorContext,
    draft_id: UUID,
    decision: str,
    review_note: str = "",
) -> dict[str, Any]:
    with tenant_connection(ctx.tenant_id) as conn:
        with conn.transaction():
            row = conn.execute(
                "SELECT draft_id, status, action_type FROM agent_action_drafts WHERE draft_id = %s AND branch_id = %s FOR UPDATE",
                (draft_id, ctx.branch_id),
            ).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail={"error_code": "DRAFT_NOT_FOUND", "message": "未找到目标草稿"})
            if row["action_type"] != "MODIFY_APPOINTMENT":
                raise HTTPException(
                    status_code=410,
                    detail={"error_code": "ACTION_ARCHIVED", "message": "中台操作草稿只读留存"},
                )
            if row["status"] != "PENDING_APPROVAL":
                raise HTTPException(
                    status_code=409,
                    detail={"error_code": "DRAFT_ALREADY_REVIEWED", "message": f"草稿当前状态为 {row['status']}，不可重复审批"},
                )
            conn.execute(
                """
                UPDATE agent_action_drafts
                SET status = %s,
                    reviewer_id = %s,
                    reviewer_modifications = %s::jsonb,
                    reviewed_at = NOW()
                WHERE draft_id = %s
                """,
                (
                    decision,
                    ctx.operator_id,
                    json.dumps({"review_note": review_note, "reviewer_role": ctx.operator_role}, ensure_ascii=False),
                    draft_id,
                ),
            )
    return {
        "status": "success",
        "draft_id": str(draft_id),
        "decision": decision,
        "reviewer_id": ctx.operator_id,
    }


@router.post("/governance/drafts/{draft_id}/review", tags=["平台可观测与质控"])
def review_action_draft(
    draft_id: UUID,
    body: DraftReviewRequest,
    response: Response,
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: OperatorRole | None = Header(default=None, alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_agent_id: str = Header(default="HTTP_OPS_CLIENT", alias="X-Agent-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    ctx, _ = resolve_verified_context(
        response=response,
        x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,
        x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,
        x_agent_id=x_agent_id,
        x_api_key=x_api_key,
        authorization=authorization,
        allowed_roles=frozenset({"ADMIN", "DOCTOR"}),
        require_mfa=True,
        mfa_operation="drafts:review",
    )
    return execute_review_action_draft(ctx, draft_id, body.decision, body.review_note)


@router.get("/governance/cleaning-feed", tags=["平台可观测与质控"])
def get_cleaning_feed(
    response: Response,
    status_filter: str | None = Query(default=None, max_length=32),
    keyword: str | None = Query(default=None, max_length=100),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=15, ge=1, le=100),
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: OperatorRole | None = Header(default=None, alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_agent_id: str = Header(default="HTTP_OPS_CLIENT", alias="X-Agent-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    """查询临床事件清洗与状态变更流（支持状态/关键词过滤与真实分页），以及自动闭环处理占比统计。"""
    ctx, principal = resolve_verified_context(
        response=response,
        x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,
        x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,
        x_agent_id=x_agent_id,
        x_api_key=x_api_key,
        authorization=authorization,
        allowed_roles=frozenset({"ADMIN", "DOCTOR", "SYSTEM"}),
        require_mfa=True,
        mfa_operation="cleaning:read",
    )
    return _query_get_cleaning_feed(ctx,principal,response,keyword,page,limit,status_filter)


def _query_get_cleaning_feed(ctx,principal,response,keyword,page,limit,status_filter):

    branch_scope = ctx.operator_role in {"ADMIN", "SYSTEM"}
    offset = (page - 1) * limit
    params: list[Any] = [branch_scope, ctx.branch_id] * 3
    with tenant_connection(ctx.tenant_id) as conn:
        quality = quality_summary(conn,ctx.tenant_id,ctx.branch_id)
        ratio_row = conn.execute(
            """
            SELECT COUNT(*) AS total_events,
                   COUNT(*) FILTER (WHERE verification_status IN ('VERIFIED', 'EXTRACTED', 'SUPERSEDED')) AS auto_closed
            FROM clinical_anatomical_events
            WHERE %s OR branch_id = %s
            """,
            (branch_scope, ctx.branch_id),
        ).fetchone()

        conditions: list[str] = []
        if status_filter and status_filter.strip().upper() != "ALL":
            conditions.append("(e.verification_status = %s OR e.cleaning_outcome = %s)")
            params.extend([status_filter.strip().upper()] * 2)
        if keyword and keyword.strip():
            pat = f"%{keyword.strip()}%"
            conditions.append(
                "(e.raw_description ILIKE %s OR e.anatomical_site ILIKE %s OR "
                "COALESCE(e.standard_code, '') ILIKE %s OR e.patient_uuid::text ILIKE %s OR e.event_id::text ILIKE %s)"
            )
            params.extend([pat] * 5)
        where_sql = "WHERE " + " AND ".join(conditions) if conditions else ""
        records = """
            WITH items AS (
                SELECT event_id, patient_uuid, encounter_date, anatomical_site, event_type,
                       standard_code, raw_description, confidence_score, verification_status,
                       source_system, structured_attributes, updated_at,
                       CASE
                           WHEN verification_status IN ('VERIFIED', 'SUPERSEDED') THEN verification_status
                           WHEN verification_status = 'CONFLICT_PENDING' THEN 'CONFLICT_ISOLATED'
                           WHEN event_type = 'PATIENT_REPORTED' THEN 'PATIENT_REPORTED'
                           WHEN verification_status IN ('PENDING_REVIEW', 'EXTRACTED') THEN 'EVIDENCE_ISOLATED'
                           ELSE verification_status
                       END AS cleaning_outcome
                FROM clinical_anatomical_events
                WHERE %s OR branch_id = %s
                UNION ALL
                SELECT raw_id, (desensitized_payload->>'patient_uuid')::uuid,
                       (desensitized_payload->>'interaction_date')::date, '', 'CLEANING_NOOP',
                       NULL, desensitized_payload->>'reason', 0, 'NOOP',
                       desensitized_payload->>'source_channel', '{}'::jsonb, ingested_at,
                       desensitized_payload->>'cleaning_outcome'
                FROM raw_ingestion_records
                WHERE source_system = 'AGENT_CLEANING_LOG'
                  AND (%s OR desensitized_payload->>'branch_id' = %s)
                UNION ALL
                SELECT job_id, patient_uuid, interaction_date, '', 'CLEANING_NOOP', NULL,
                       '诊所回流处理中断，系统将自动重试。已尝试 ' || attempts || ' 次。',
                       0, 'RETRYING', 'CLINIC_FEEDBACK', '{}'::jsonb, available_at, 'RETRYING'
                FROM clinic_feedback_jobs
                WHERE state <> 'SYNCED' AND last_error IS NOT NULL AND (%s OR branch_id = %s)
            )
        """
        filtered_total = int(conn.execute(
            f"{records} SELECT COUNT(*) AS cnt FROM items e {where_sql}", tuple(params)
        ).fetchone()["cnt"] or 0)
        outcome_rows = conn.execute(
            f"{records} SELECT cleaning_outcome, COUNT(*) AS cnt FROM items GROUP BY cleaning_outcome",
            tuple(params[:6]),
        ).fetchall()
        rows = conn.execute(
            f"""
            {records}
            SELECT e.*, l.extractor_model, l.char_start, l.char_end,
                   ARRAY(SELECT DISTINCT purpose FROM evidence_uses WHERE event_id=e.event_id AND patient_uuid=e.patient_uuid) AS uses
            FROM (SELECT * FROM items e {where_sql}
                  ORDER BY updated_at DESC, event_id LIMIT %s OFFSET %s) e
            LEFT JOIN LATERAL (
                SELECT extractor_model, char_start, char_end
                FROM data_lineage_links
                WHERE target_table = 'clinical_anatomical_events' AND target_record_id = e.event_id
                ORDER BY created_at DESC LIMIT 1
            ) l ON TRUE
            ORDER BY e.updated_at DESC, e.event_id
            """,
            tuple(params + [limit, offset]),
        ).fetchall()

    total_ev = int(ratio_row["total_events"] or 0)
    auto_ev = int(ratio_row["auto_closed"] or 0)
    outcome_counts = {
        "VERIFIED": 0,
        "PATIENT_REPORTED": 0,
        "CONFLICT_ISOLATED": 0,
        "EVIDENCE_ISOLATED": 0,
        "SUPERSEDED": 0,
        "DEDUPLICATED": 0,
        "IGNORED": 0,
        "RETRYING": 0,
    }
    for o_row in outcome_rows:
        key = str(o_row["cleaning_outcome"] or "").upper()
        if key in outcome_counts:
            outcome_counts[key] += int(o_row["cnt"] or 0)
    outcome_counts["total_records"] = sum(outcome_counts.values())
    return labels({
        "status": "success",
        "total": filtered_total,
        "page": page,
        "page_size": limit,
        "total_pages": max(1, (filtered_total + limit - 1) // limit),
        "quality": quality,
        "outcome_counts": outcome_counts,
        "auto_closed_summary": {
            "total_events": total_ev,
            "auto_closed_events": auto_ev,
            "auto_closed_ratio_pct": round((auto_ev / total_ev * 100.0), 1) if total_ev else 0.0,
        },
        "items": [
            {
                "event_id": str(r["event_id"]),
                "patient_uuid": str(r["patient_uuid"]),
                "encounter_date": str(r["encounter_date"]),
                "anatomical_site": r["anatomical_site"],
                "event_type": r["event_type"],
                "standard_code": r["standard_code"],
                "raw_description": r["raw_description"],
        "evidence_spans": evidence_spans(r["raw_description"]),
                "confidence_score": float(r["confidence_score"]),
                "verification_status": r["verification_status"],
                "cleaning_outcome": r["cleaning_outcome"],
                "uses": r["uses"],
                "source_system": r["source_system"],
                "extractor_model": r["extractor_model"] or (r["structured_attributes"] or {}).get("extractor_model"),
                "char_start": r["char_start"],
                "char_end": r["char_end"],
                "updated_at": r["updated_at"].isoformat() if r["updated_at"] else None,
            }
            for r in rows
        ],
    })


@router.post("/governance/cleaning/preview", tags=["自主清洗试验"])
def preview_agentic_cleaning(
    body: CleaningPreviewRequest,
    response: Response,
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: OperatorRole | None = Header(default=None, alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_agent_id: str = Header(default="HTTP_CLEANING_LAB", alias="X-Agent-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    """干跑试算 Step 8 自主多智能体清洗引擎（真实执行脱敏 + 门控 + 本体对齐 + 双时态仲裁，绝不写入污染数据库）。"""
    ctx, _ = resolve_verified_context(
        response=response,
        x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,
        x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,
        x_agent_id=x_agent_id,
        x_api_key=x_api_key,
        authorization=authorization,
        allowed_roles=frozenset({"ADMIN", "DOCTOR", "SYSTEM"}),
        require_mfa=True,
        mfa_operation="cleaning:preview",
    )
    p_uuid = str(body.patient_uuid)
    with tenant_connection(ctx.tenant_id) as conn:
        if not conn.execute("""SELECT 1 FROM patient_master_index WHERE tenant_id=%s AND
            primary_branch_id=%s AND patient_uuid=%s AND NOT is_deleted""",
            (ctx.tenant_id, ctx.branch_id, p_uuid)).fetchone():
            raise HTTPException(404, "当前门店未找到该患者")
    vault = LocalIdentityVault()
    pii = vault.restore_pii_for_delivery(p_uuid) or {}
    deid = desensitize_free_text(
        body.raw_text,
        known_names=[pii["full_name"]] if pii.get("full_name") else [],
        known_addresses=[pii["address"]] if pii.get("address") else [],
    )
    clean_text = deid.cleaned_text.strip()

    with admin_connection() as conn:
        history_rows, existing_alerts_ctx, billing_summary = _load_patient_cleaning_context(
            conn, tenant_id=ctx.tenant_id, patient_uuid=p_uuid,branch_id=ctx.branch_id
        )

    outcome = get_agentic_cleaning_engine().clean_record(
        clean_text=clean_text,
        speaker_role=body.speaker_role,
        interaction_date=body.interaction_date,
        source_channel="DRY_RUN_CLEANING_LAB",
        patient_history=history_rows,
        existing_alerts=existing_alerts_ctx,
        billing_summary=billing_summary,
        force_judge=body.force_judge,
    )
    ext = outcome.extraction
    raw_conf = outcome.judgement.adjusted_confidence if outcome.judgement is not None else ext.confidence
    contract = resolve_cleaning_verification_contract(
        speaker_role=body.speaker_role,
        effective_decision=outcome.effective_decision,
        raw_confidence=raw_conf,
        dry_run=True,
    )
    return {
        "status": "success",
        "dry_run": True,
        "cleaned_text": clean_text,
        "redacted_pii_count": deid.redacted_count,
        "gate_decision": ext.decision,
        "decision_reason": ext.decision_reason,
        "effective_verdict": outcome.effective_decision,
        "proposed_verification_status": contract["verification_status"],
        "effective_confidence": contract["effective_confidence"],
        "needs_manual_review": contract["needs_manual_review"],
        "review_status_label": contract["review_status_label"],
        "anatomical_sites": ext.anatomical_sites,
        "event_type": ext.event_type,
        "diagnosis_codes": ext.diagnosis_codes,
        "procedure_codes": ext.procedure_codes,
        "surfaces": ext.surfaces,
        "clinical_signs": ext.clinical_signs,
        "clinical_summary": ext.clinical_summary,
        "evidence_quote": ext.evidence_quote,
        "char_start": outcome.char_start,
        "char_end": outcome.char_end,
        "active_alerts": [a.model_dump() for a in outcome.active_alerts],
        "negated_alerts": [a.model_dump() for a in ext.clinical_alerts if a.negated],
        "judgement": outcome.judgement.model_dump() if outcome.judgement else None,
        "extractor_model": outcome.extractor_model,
        "judge_model": outcome.judge_model,
        "repair_attempts": outcome.repair_attempts,
        "total_tokens": outcome.total_tokens,
        "total_latency_ms": outcome.total_latency_ms,
    }
