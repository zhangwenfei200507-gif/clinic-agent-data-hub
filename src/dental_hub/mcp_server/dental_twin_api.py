"""
数据中台 3D 32 颗 FDI 牙位数字孪生全链路 REST 路由：
  1. GET  /governance/patients/{patient_uuid}/dental-twin
     - 管理员 / 医生 / 客服 / 影像岗按最小权限实时查看 3D 32 颗牙位数字孪生
  2. POST /governance/patients/{patient_uuid}/dental-twin/snapshots
     - 影像部门（IMAGING）拍片采集并直接上传 3D 牙位模型至数据中台永久存储（亦允许医生/管理员建档更新）
  3. POST /governance/patients/{patient_uuid}/dental-twin/snapshots/{snapshot_id}/release
     - 执业医师（DOCTOR）或管理员复核 3D 牙位并签发面向患者的脱敏版本
  4. GET  /governance/patients/{patient_uuid}/dental-twin/patient-view
     - 供诊所 BFF 持受控应用凭证调用，拉取已发布给该患者的严格脱敏 3D 牙位（零中台内部技术字段）
"""

from __future__ import annotations
import logging

from datetime import date
import hashlib
import json
import re
import time
from typing import Any, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, HTTPException, Response
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from dental_hub.db import admin_connection, get_redis_client, tenant_connection
from dental_hub.edge_privacy.deidentifier import desensitize_free_text
from dental_hub.memory import refresh_patient_l1_memory
from dental_hub.mcp_server.dental_twin import (
    CONDITION_LABELS,
    FDI_META_BY_CODE,
    SCAN_MODALITY_LABELS,
    SNAPSHOT_STATUS_LABELS,
    _format_concise_tooth_fact,
    build_patient_dental_twin,
    build_patient_facing_dental_twin,
    extract_clinical_semantic_bundle,
    extract_teeth_findings_from_text,
    infer_condition_from_clinical_event,
    normalize_teeth_override_list,
    reconstruct_3d_teeth_from_xray_cleaning,
)
from dental_hub.mcp_server.governance_api import CURRENT_STAFF_PRINCIPAL, resolve_verified_context
from dental_hub.mcp_server.schemas import OperatorContext, OperatorRole
from dental_hub.pipelines.cleaning_helpers import utf8_bytes_to_char_and_utf16_span

router = APIRouter()


class ToothAnnotationInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    fdi: str = Field(..., min_length=2, max_length=2)
    condition: Literal[
        "HEALTHY",
        "MISSING",
        "IMPLANT",
        "ROOT_CANAL",
        "CROWN",
        "FILLING",
        "CARIES",
        "IMPACTED",
        "PERIO",
    ] = "HEALTHY"
    note: str = Field(default="", max_length=300)
    patient_note: str = Field(default="", max_length=300)


class CreateDentalSnapshotRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    scan_modality: Literal["INTRAORAL_3D", "CBCT_3D", "PANORAMIC_MAPPED", "CLINICAL_CHART"] = "INTRAORAL_3D"
    teeth_state: list[ToothAnnotationInput] = Field(default_factory=list, max_length=32)
    summary_note: str = Field(default="", max_length=1000)
    source_encounter_id: UUID | None = None
    source_order_id: UUID | None = None
    source_asset_ids: list[UUID] = Field(default_factory=list, max_length=20)
    auto_release_for_patient: bool = False
    doctor_review_note: str = Field(default="", max_length=1000)
    patient_friendly_summary: str = Field(default="", max_length=1000)


class ReleaseDentalSnapshotRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    teeth_state: list[ToothAnnotationInput] | None = Field(default=None, max_length=32)
    doctor_review_note: str = Field(default="", max_length=1000)
    patient_friendly_summary: str = Field(default="", max_length=1000)


class CleanXrayTo3DRequest(BaseModel):
    """影像 AI Agent 提交二维 X 光片后，触发数据中台自动清洗患者检查信息并重建 3D 32 颗牙位图的请求体。"""

    model_config = ConfigDict(str_strip_whitespace=True)

    simulation_teeth: list[ToothAnnotationInput] | None = Field(default=None, max_length=32)
    asset_id: UUID
    source_encounter_id: UUID | None = None
    source_order_id: UUID | None = None
    modality: Literal["PANORAMIC", "PERIAPICAL", "PHOTO", "OTHER"] = "PANORAMIC"
    region: str = Field(default="", max_length=120)
    clinical_question: str = Field(default="", max_length=600)
    xray_description: str = Field(default="", max_length=1200)
    clinical_notes: str = Field(default="", max_length=4000)
    captured_by_staff_id: str = Field(default="IMAGING_AI_AGENT", max_length=64)
    captured_by_name: str = Field(default="影像 AI Agent", max_length=64)
    ordered_by_doctor_id: str | None = Field(default=None, max_length=64)


class CleanDoctorExamRequest(BaseModel):
    """主治医师在门诊录入准备记录、牙位检查、签署病历或发布治疗方案后，实时同步至数据中台自动精炼清洗归档。"""

    model_config = ConfigDict(str_strip_whitespace=True)

    source_encounter_id: UUID
    event_kind: str = Field(default="SIGNED_NOTE", max_length=40)
    clinical_text: str = Field(default="", max_length=4000)
    doctor_id: str | None = Field(default=None, max_length=64)
    tooth_findings: list[dict[str, str]] = Field(default_factory=list, max_length=32)
    plan_items: list[dict[str, Any]] = Field(default_factory=list, max_length=20)


_ALLERGY_KEYWORDS = ("青霉素", "头孢", "磺胺", "阿莫西林", "利多卡因", "阿替卡因", "局麻药", "碘伏", "金属镍", "乳胶")
_ALERT_PATTERNS = (
    ("ANTICOAGULANT_WARFARIN", "华法林", "抗凝用药(华法林)：有创拔牙/种植前须评估INR"),
    ("ANTICOAGULANT_ASPIRIN", "阿司匹林", "抗血小板用药(阿司匹林)：有创手术前须评估出血风险"),
    ("ANTICOAGULANT_CLOPIDOGREL", "氯吡格雷", "抗血小板用药(氯吡格雷)：有创手术前须专科会诊"),
    ("HYPERTENSION", "高血压", "高血压史：操作前核查血压并控制局麻肾上腺素用量"),
    ("DIABETES", "糖尿病", "糖尿病史：拔牙/种植术前核查空腹血糖"),
)
_NEGATION_BEFORE = re.compile(r"(?:否认|无|未见|不过敏|无已知|未服用|停用多年|无特殊)[^，,。；;\n]{0,12}$")


def _sync_patient_master_structured_updates(
    *,
    tenant_id: str,
    patient_uuid: str,
    clinical_text: str = "",
    plan_items: list[dict[str, Any]] | None = None,
    teeth_summary: str = "",
) -> None:
    """使用高权限连接安全更新患者主表结构化过敏史、高危红旗与在途诊疗计划，并重算精简 L1 画像。"""
    detected_allergies: list[str] = []
    detected_alerts: list[tuple[str, str]] = []

    for clause in [c.strip() for c in re.split(r"[，,。；;\n]+", clinical_text or "") if c.strip()]:
        for kw in _ALLERGY_KEYWORDS:
            idx = clause.find(kw)
            if idx != -1 and not _NEGATION_BEFORE.search(clause[:idx]):
                if re.search(r"过敏|皮疹|休克|红疹", clause) and not re.search(r"否认.*过敏|无.*过敏", clause):
                    if kw not in detected_allergies:
                        detected_allergies.append(kw)
        for code, kw, note in _ALERT_PATTERNS:
            idx = clause.find(kw)
            if idx != -1 and not _NEGATION_BEFORE.search(clause[:idx]):
                if not re.search(r"否认|无|未见|未服", clause[max(0, idx - 8) : idx]):
                    detected_alerts.append((code, note))

    new_plan_entry: dict[str, Any] | None = None
    if plan_items:
        compact_parts = []
        total_cents = 0
        for item in plan_items:
            name = str(item.get("name") or "").strip()
            region = str(item.get("region") or "").strip()
            fee_cents = int(item.get("fee_cents") or 0)
            total_cents += fee_cents
            if name:
                compact_parts.append(f"{region}{name}(¥{fee_cents // 100})" if region else f"{name}(¥{fee_cents // 100})")
        if compact_parts:
            new_plan_entry = {
                "plan_type": "DOCTOR_TREATMENT_PLAN",
                "status": "ACTIVE",
                "summary": " / ".join(compact_parts)[:220],
                "total_yuan": round(total_cents / 100, 2),
                "items": plan_items[:10],
                "updated_date": date.today().isoformat(),
            }

    if not detected_allergies and not detected_alerts and not new_plan_entry and not teeth_summary:
        return

    with admin_connection() as aconn:
        with aconn.transaction():
            row = aconn.execute(
                """
                SELECT allergies, clinical_alerts, active_care_plans
                FROM patient_master_index
                WHERE tenant_id = %s AND patient_uuid = %s
                FOR UPDATE
                """,
                (tenant_id, patient_uuid),
            ).fetchone()
            if not row:
                return
            allergies = list(row["allergies"] or [])
            existing_allergy_names = {str(a.get("substance") or "") for a in allergies if isinstance(a, dict)}
            for sub in detected_allergies:
                matched_existing = False
                for a in allergies:
                    if isinstance(a, dict) and sub in str(a.get("substance") or ""):
                        a["verified"] = True
                        a["severity"] = "HIGH"
                        matched_existing = True
                if not matched_existing and sub not in existing_allergy_names:
                    allergies.append({"substance": sub, "severity": "HIGH", "verified": True})
                    existing_allergy_names.add(sub)

            alerts = list(row["clinical_alerts"] or [])
            # 医生已明确核实的过敏原：自动清理旧的「待首诊医师核实」重复待办警示，收敛为唯一精简已核验红旗
            if detected_allergies:
                alerts = [
                    a for a in alerts
                    if not (
                        isinstance(a, dict)
                        and a.get("code") == "ALLERGY_PENDING_VERIFY"
                        and any(sub in (str(a.get("note") or "") + str(a.get("substance") or "")) for sub in detected_allergies)
                    )
                ]
            existing_alert_codes = {str(a.get("code") or "") for a in alerts if isinstance(a, dict)}
            for sub in detected_allergies:
                acode = f"ALLERGY_VERIFIED_{sub}"
                if acode not in existing_alert_codes:
                    alerts.append({"code": acode, "level": "HIGH", "note": f"{sub}过敏（医师已核验，禁开同类药物）"})
                    existing_alert_codes.add(acode)
            for code, note in detected_alerts:
                if code not in existing_alert_codes:
                    alerts.append({"code": code, "level": "HIGH", "note": note})
                    existing_alert_codes.add(code)

            plans = [p for p in (row["active_care_plans"] or []) if isinstance(p, dict)]
            if new_plan_entry:
                plans = [p for p in plans if p.get("plan_type") != "DOCTOR_TREATMENT_PLAN"]
                plans.insert(0, new_plan_entry)
            elif teeth_summary and not any(p.get("plan_type") == "DOCTOR_TREATMENT_PLAN" for p in plans):
                plans = [p for p in plans if p.get("plan_type") != "XRAY_3D_SUMMARY"]
                plans.append({"plan_type": "XRAY_3D_SUMMARY", "status": "ACTIVE", "summary": teeth_summary[:180]})

            aconn.execute(
                """
                UPDATE patient_master_index
                SET allergies = %s,
                    clinical_alerts = %s,
                    active_care_plans = %s,
                    lifecycle_stage = 'ACTIVE_PATIENT',
                    last_interaction_at = NOW(),
                    updated_at = NOW()
                WHERE tenant_id = %s AND patient_uuid = %s
                """,
                (Jsonb(allergies), Jsonb(alerts), Jsonb(plans), tenant_id, patient_uuid),
            )


def _reconcile_low_authority_patient_reports(
    conn,
    *,
    tenant_id: str,
    patient_uuid: str,
    verified_teeth_by_fdi: dict[str, str],
    cleared_healthy_fdi: set[str],
    raw_id: str,
) -> dict[str, int]:
    """
    数据中台核心自动权威收敛（解决患者口语自述与医生/X光客观检查不一致问题）：
    1. 若患者早期低置信自述的牙位被医生/X光明确排除异常（如患者误猜47蛀牙，客观完好）或形态矛盾 ->
       自动隔离为 CONFLICT_PENDING 并写 reconciliation_audit_log；
    2. 若患者自述与医生/X光客观确诊一致（或已被更精确 FDI 覆盖）->
       自动升级收敛为 SUPERSEDED，让患者有效结构化时间轴保持极简无冗余。
    """
    superseded = 0
    conflicts = 0
    low_rows = conn.execute(
        """
        SELECT event_id, anatomical_site, event_type, raw_description, verification_status, confidence_score
        FROM clinical_anatomical_events
        WHERE tenant_id = %s AND patient_uuid = %s
          AND verification_status IN ('PENDING_REVIEW', 'EXTRACTED')
          AND (event_type = 'PATIENT_REPORTED' OR confidence_score <= 0.65)
        """,
        (tenant_id, patient_uuid),
    ).fetchall()

    for row in low_rows:
        ev_id = str(row["event_id"])
        site = str(row["anatomical_site"] or "").strip()
        desc = str(row["raw_description"] or "")
        reported_items = extract_teeth_findings_from_text(desc)
        reported_map = {item["fdi"]: item["condition"] for item in reported_items}
        # 严格按当前事件对应的单个牙位 site 作用域判断（绝不用整段含其他牙的话误染当前牙位）
        if site in FDI_META_BY_CODE:
            target_cond = reported_map.get(site)
            if not target_cond:
                site_clauses = [c for c in re.split(r"[，,。；;\n]+", desc) if site in c]
                if site_clauses:
                    inferred = infer_condition_from_clinical_event(raw_description="；".join(site_clauses))
                    if inferred != "HEALTHY":
                        target_cond = inferred
            scoped_map = {site: target_cond} if target_cond else {}
        else:
            scoped_map = reported_map

        conflict_reasons: list[str] = []
        for fdi, rep_cond in scoped_map.items():
            if fdi in cleared_healthy_fdi:
                conflict_reasons.append(f"患者口语自述{fdi}号牙异常({CONDITION_LABELS.get(rep_cond, rep_cond)})，医生检查与X光证实{fdi}号牙健康完好")
            elif fdi in verified_teeth_by_fdi and verified_teeth_by_fdi[fdi] != rep_cond:
                v_cond = verified_teeth_by_fdi[fdi]
                conflict_reasons.append(
                    f"患者自述{fdi}号牙为{CONDITION_LABELS.get(rep_cond, rep_cond)}，与客观X光清洗结果({CONDITION_LABELS.get(v_cond, v_cond)})不一致"
                )

        if conflict_reasons:
            conn.execute(
                """
                UPDATE clinical_anatomical_events
                SET verification_status = 'CONFLICT_PENDING', updated_at = NOW()
                WHERE event_id = %s
                """,
                (ev_id,),
            )
            conn.execute(
                """
                INSERT INTO reconciliation_audit_log (
                    tenant_id, target_event_id, rule_code, outcome, score_delta, supporting_raw_ids, detail_message
                ) VALUES (%s, %s, 'XRAY_AUTHORITY_OVERRIDE', 'HARD_CONFLICT', -0.40, %s, %s)
                """,
                (tenant_id, ev_id, Jsonb([raw_id]), "；".join(conflict_reasons)[:400]),
            )
            conflicts += 1
        elif verified_teeth_by_fdi:
            conn.execute(
                """
                UPDATE clinical_anatomical_events
                SET verification_status = 'SUPERSEDED', updated_at = NOW()
                WHERE event_id = %s
                """,
                (ev_id,),
            )
            superseded += 1

    return {"superseded": superseded, "conflicts": conflicts}


@router.get("/governance/patients/{patient_uuid}/dental-twin", tags=["3D牙位数字孪生"])
def get_patient_dental_twin(
    patient_uuid: UUID,
    response: Response,
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: OperatorRole | None = Header(default=None, alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_agent_id: str = Header(default="GOVERNANCE_CONSOLE", alias="X-Agent-Id"),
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
        allowed_roles=frozenset({"ADMIN", "DOCTOR", "FRONT_DESK", "IMAGING"}),
        allow_imaging=True,
    )
    response.headers["Cache-Control"] = "no-store"
    with tenant_connection(ctx.tenant_id) as conn:
        data = build_patient_dental_twin(
            conn,
            tenant_id=ctx.tenant_id,
            branch_id=ctx.branch_id,
            patient_uuid=str(patient_uuid),
            viewer_role=ctx.operator_role,
        )
    if not data:
        raise HTTPException(
            status_code=404,
            detail={"status": "not_found", "error_code": "PATIENT_NOT_FOUND", "message": "未找到该患者档案"},
        )
    return {"status": "success", "dental_twin": data}


def execute_create_dental_snapshot(
    ctx: OperatorContext,
    patient_uuid: UUID,
    body: CreateDentalSnapshotRequest,
    *,
    staff_name: str | None = None,
) -> dict[str, Any]:
    eff_staff_name = (staff_name or "").strip()
    if not eff_staff_name:
        staff = CURRENT_STAFF_PRINCIPAL.get()
        eff_staff_name = staff.display_name if staff is not None else ctx.operator_id
    normalized = normalize_teeth_override_list([item.model_dump() for item in body.teeth_state])

    # 影像岗提交固定为 CAPTURED（待医生核验发布）；医生/管理员若勾选直接发布则一步发布
    can_release = ctx.operator_role in ("DOCTOR", "ADMIN") and body.auto_release_for_patient
    status = "RELEASED_TO_PATIENT" if can_release else "CAPTURED"

    with tenant_connection(ctx.tenant_id) as conn:
        exists = conn.execute(
            "SELECT 1 FROM patient_master_index WHERE tenant_id = %s AND patient_uuid = %s AND primary_branch_id = %s AND NOT is_deleted",
            (ctx.tenant_id, str(patient_uuid), ctx.branch_id),
        ).fetchone()
        if not exists:
            raise HTTPException(
                status_code=404,
                detail={"status": "not_found", "error_code": "PATIENT_NOT_FOUND", "message": "未找到该患者档案"},
            )
        with conn.transaction():
            row = conn.execute(
                """
                INSERT INTO patient_dental_3d_snapshots (
                    tenant_id, branch_id, patient_uuid,
                    source_encounter_id, source_order_id, source_asset_ids,
                    scan_modality, teeth_state, summary_note,
                    captured_by_staff_id, captured_by_name, captured_by_role,
                    status, doctor_review_note, patient_friendly_summary,
                    reviewed_by_staff_id, reviewed_by_name, reviewed_at, released_at
                ) VALUES (
                    %s, %s, %s,
                    %s, %s, %s,
                    %s, %s, %s,
                    %s, %s, %s,
                    %s, %s, %s,
                    %s, %s, CASE WHEN %s THEN NOW() ELSE NULL END, CASE WHEN %s THEN NOW() ELSE NULL END
                )
                RETURNING snapshot_id, status, created_at, released_at
                """,
                (
                    ctx.tenant_id,
                    ctx.branch_id,
                    str(patient_uuid),
                    str(body.source_encounter_id) if body.source_encounter_id else None,
                    str(body.source_order_id) if body.source_order_id else None,
                    Jsonb([str(a) for a in body.source_asset_ids]),
                    body.scan_modality,
                    Jsonb(normalized),
                    body.summary_note,
                    ctx.operator_id,
                    eff_staff_name,
                    ctx.operator_role,
                    status,
                    body.doctor_review_note if can_release else "",
                    body.patient_friendly_summary if can_release else "",
                    ctx.operator_id if can_release else None,
                    eff_staff_name if can_release else None,
                    can_release,
                    can_release,
                ),
            ).fetchone()
        twin = build_patient_dental_twin(
            conn,
            tenant_id=ctx.tenant_id,
            branch_id=ctx.branch_id,
            patient_uuid=str(patient_uuid),
            viewer_role=ctx.operator_role,
        )

    return {
        "status": "success",
        "snapshot": {
            "snapshot_id": str(row["snapshot_id"]),
            "status": row["status"],
            "status_label": SNAPSHOT_STATUS_LABELS.get(row["status"], row["status"]),
            "scan_modality": body.scan_modality,
            "scan_modality_label": SCAN_MODALITY_LABELS.get(body.scan_modality, body.scan_modality),
            "annotated_teeth_count": len(normalized),
            "created_at": row["created_at"].isoformat() if row["created_at"] else None,
            "released_at": row["released_at"].isoformat() if row["released_at"] else None,
        },
        "dental_twin": twin,
    }


@router.post("/governance/patients/{patient_uuid}/dental-twin/snapshots", status_code=201, tags=["3D牙位数字孪生"])
def create_patient_dental_snapshot(
    patient_uuid: UUID,
    body: CreateDentalSnapshotRequest,
    response: Response,
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: OperatorRole | None = Header(default=None, alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_agent_id: str = Header(default="IMAGING_WORKSTATION", alias="X-Agent-Id"),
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
        allowed_roles=frozenset({"IMAGING", "DOCTOR", "ADMIN"}),
        allow_imaging=True,
    )
    response.headers["Cache-Control"] = "no-store"
    return execute_create_dental_snapshot(ctx, patient_uuid, body)


def execute_clean_xray_to_3d(
    ctx: OperatorContext,
    patient_uuid: UUID,
    body: CleanXrayTo3DRequest,
    *,
    write_legacy_audit: bool = True,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    with tenant_connection(ctx.tenant_id) as conn:
        pmi = conn.execute(
            "SELECT patient_uuid, is_synthetic FROM patient_master_index WHERE tenant_id = %s AND patient_uuid = %s AND primary_branch_id = %s AND NOT is_deleted",
            (ctx.tenant_id, str(patient_uuid), ctx.branch_id),
        ).fetchone()
        if not pmi:
            raise HTTPException(
                status_code=404,
                detail={"status": "not_found", "error_code": "PATIENT_NOT_FOUND", "message": "未找到该患者档案"},
            )
        is_synthetic = bool(pmi.get("is_synthetic", True))

        simulated = body.simulation_teeth is not None or body.captured_by_staff_id == "IMAGING_AI_AGENT"
        pipeline = "SIMULATED_DENTAL_PROJECTION" if simulated else "XRAY_2D_TO_3D_AUTO_CLEAN"
        if simulated:
            if not is_synthetic:
                raise HTTPException(403, "模拟投影仅可用于演示档案")
            marks = normalize_teeth_override_list([
                {"fdi": item.fdi, "condition": item.condition, "note": "模拟图沿用的档案标记"}
                for item in (body.simulation_teeth or []) if item.condition != "HEALTHY"
            ])
            reconstructed = {
                "teeth_state": marks,
                "cleaning_summary": f"已同步二维模拟图及 {len(marks)} 个档案标记。模拟图不产生新诊断。",
                "evidence_text": body.xray_description,
            }
        else:
            reconstructed = reconstruct_3d_teeth_from_xray_cleaning(
                conn,
                tenant_id=ctx.tenant_id,
                branch_id=ctx.branch_id,
                patient_uuid=str(patient_uuid),
                modality=body.modality,
                region=body.region,
                clinical_question=body.clinical_question,
                xray_description=body.xray_description,
                clinical_notes=body.clinical_notes,
            )
        teeth_state = reconstructed["teeth_state"]
        cleaning_summary = reconstructed["cleaning_summary"]
        evidence_text = reconstructed["evidence_text"]

        with conn.transaction():
            snap_row = conn.execute(
                """
                INSERT INTO patient_dental_3d_snapshots (
                    tenant_id, branch_id, patient_uuid,
                    source_encounter_id, source_order_id, source_asset_ids,
                    scan_modality, teeth_state, summary_note,
                    captured_by_staff_id, captured_by_name, captured_by_role,
                    status, doctor_review_note, patient_friendly_summary
                ) VALUES (
                    %s, %s, %s,
                    %s, %s, %s,
                    'PANORAMIC_MAPPED', %s, %s,
                    %s, %s, 'IMAGING',
                    'CAPTURED', '', ''
                )
                RETURNING snapshot_id, status, created_at
                """,
                (
                    ctx.tenant_id,
                    ctx.branch_id,
                    str(patient_uuid),
                    str(body.source_encounter_id) if body.source_encounter_id else None,
                    str(body.source_order_id) if body.source_order_id else None,
                    Jsonb([str(body.asset_id)]),
                    Jsonb(teeth_state),
                    cleaning_summary,
                    "IMAGING_AI_AGENT" if simulated else body.captured_by_staff_id,
                    "影像 Agent · 二维模拟示意" if simulated else body.captured_by_name,
                ),
            ).fetchone()
            snapshot_id = str(snap_row["snapshot_id"])

            raw_payload = {
                "patient_uuid": str(patient_uuid),
                "branch_id": ctx.branch_id,
                "pipeline": pipeline,
                "xray_asset_id": str(body.asset_id),
                "order_id": str(body.source_order_id) if body.source_order_id else None,
                "modality": body.modality,
                "region": body.region,
                "clinical_question": body.clinical_question,
                "xray_description": body.xray_description,
                "evidence_text": evidence_text,
                "reconstructed_snapshot_id": snapshot_id,
                "reconstructed_teeth_count": len(teeth_state),
                "raw_text": evidence_text,
            }
            payload_sha = hashlib.sha256(
                json.dumps(raw_payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
            ).hexdigest()
            raw_id = str(uuid4())
            raw_row = conn.execute(
                """
                INSERT INTO raw_ingestion_records (
                    raw_id, batch_id, tenant_id, source_system, authority_tier,
                    speaker_role, source_record_id, record_version,
                    desensitized_payload, payload_sha256, is_synthetic
                ) VALUES (
                    %s, %s, %s, 'IMAGING_2D_XRAY', 2,
                    'CLINIC_STAFF', %s, 1,
                    %s, %s, %s
                )
                ON CONFLICT (tenant_id, source_system, source_record_id, payload_sha256)
                DO NOTHING
                RETURNING raw_id
                """,
                (
                    raw_id,
                    str(uuid4()),
                    ctx.tenant_id,
                    f"XRAY_{body.asset_id}",
                    Jsonb(raw_payload),
                    payload_sha,
                    is_synthetic,
                ),
            ).fetchone()
            if raw_row:
                raw_id = str(raw_row["raw_id"])
            else:
                existing_raw = conn.execute(
                    """
                    SELECT raw_id FROM raw_ingestion_records
                    WHERE tenant_id = %s AND source_system = 'IMAGING_2D_XRAY'
                      AND source_record_id = %s AND payload_sha256 = %s
                    LIMIT 1
                    """,
                    (ctx.tenant_id, f"XRAY_{body.asset_id}", payload_sha),
                ).fetchone()
                raw_id = str(existing_raw["raw_id"]) if existing_raw else raw_id

            cleaned_event_ids: list[str] = []
            events_to_record = teeth_state if teeth_state else [
                {
                    "fdi": "ALL",
                    "condition": "HEALTHY",
                    "note": "全口 32 颗牙位形态完整，未见缺牙或器质性病灶",
                    "patient_note": "全口 32 颗牙位形态完整",
                }
            ]
            enc_ref = f"XRAY3D_{str(body.source_encounter_id or body.asset_id)[:18]}"
            for item in ([] if simulated else events_to_record):
                site = item["fdi"]
                cond = item["condition"]
                cond_zh = CONDITION_LABELS.get(cond, cond)
                concise_fact = _format_concise_tooth_fact(site, cond, item.get("note") or "") if site in FDI_META_BY_CODE else str(item.get("note") or cleaning_summary)
                desc_text = f"[2D X光→3D] {concise_fact}"[:120]
                c_hash = hashlib.sha256(
                    f"{ctx.tenant_id}|{patient_uuid}|{body.asset_id}|{site}|{cond}".encode("utf-8")
                ).hexdigest()
                ev_row = conn.execute(
                    """
                    INSERT INTO clinical_anatomical_events (
                        tenant_id, branch_id, patient_uuid, encounter_id, encounter_date,
                        attending_doctor_id, specialty, anatomical_site, site_code_system,
                        event_type, standard_code, raw_description, structured_attributes,
                        sensitivity_level, source_system, source_record_id, content_hash,
                        confidence_score, verification_status, verified_by_billing, verified_by_doctor, is_synthetic
                    ) VALUES (
                        %s, %s, %s, %s, %s,
                        %s, 'IMAGING_3D_RECON', %s, 'FDI',
                        'IMAGING_3D_RECONSTRUCTED', %s, %s, %s,
                        'RESTRICTED', 'IMAGING_XRAY_TO_3D_CLEANER', %s, %s,
                        0.96, 'VERIFIED', FALSE, FALSE, %s
                    )
                    ON CONFLICT (tenant_id, source_system, source_record_id, anatomical_site, event_type)
                    DO UPDATE SET
                        standard_code = EXCLUDED.standard_code,
                        raw_description = EXCLUDED.raw_description,
                        structured_attributes = EXCLUDED.structured_attributes,
                        updated_at = NOW()
                    RETURNING event_id
                    """,
                    (
                        ctx.tenant_id,
                        ctx.branch_id,
                        str(patient_uuid),
                        enc_ref,
                        date.today(),
                        body.ordered_by_doctor_id,
                        site,
                        f"XRAY3D_{cond}",
                        desc_text,
                        Jsonb(
                            {
                                "pipeline": pipeline,
                                "xray_asset_id": str(body.asset_id),
                                "snapshot_id": snapshot_id,
                                "modality": body.modality,
                                "condition": cond,
                                "condition_label": cond_zh,
                                "reconstructed_from_2d_xray": True,
                            }
                        ),
                        f"XRAY_{body.asset_id}",
                        c_hash,
                        is_synthetic,
                    ),
                ).fetchone()
                ev_id = str(ev_row["event_id"])
                cleaned_event_ids.append(ev_id)
                safe_ev_text = desensitize_free_text(evidence_text).cleaned_text
                q_str = safe_ev_text[:300]
                c_end = len(q_str)
                dup_lin = conn.execute(
                    """
                    SELECT 1 FROM data_lineage_links
                    WHERE tenant_id = %s AND target_table = 'clinical_anatomical_events'
                      AND target_record_id = %s AND raw_id = %s
                      AND char_start = 0 AND char_end = %s
                    LIMIT 1
                    """,
                    (ctx.tenant_id, ev_id, raw_id, c_end),
                ).fetchone()
                if not dup_lin:
                    conn.execute(
                        """
                        INSERT INTO data_lineage_links (
                            tenant_id, target_table, target_record_id, raw_id,
                            raw_payload_sha256, evidence_quote, char_start, char_end,
                            extractor_model, pipeline_version
                        ) VALUES (
                            %s, 'clinical_anatomical_events', %s, %s,
                            %s, %s, 0, %s,
                            'XRAY_2D_TO_3D_CLEANER_v2', 'xray_to_3d_auto_v1'
                        )
                        """,
                        (
                            ctx.tenant_id,
                            ev_id,
                            raw_id,
                            payload_sha,
                            q_str,
                            c_end,
                        ),
                    )

            reconcile_stats = {"superseded": 0, "conflicts": 0} if simulated else _reconcile_low_authority_patient_reports(
                conn,
                tenant_id=ctx.tenant_id,
                patient_uuid=str(patient_uuid),
                verified_teeth_by_fdi={t["fdi"]: t["condition"] for t in teeth_state},
                cleared_healthy_fdi=set(reconstructed.get("cleared_healthy_fdi") or []),
                raw_id=raw_id,
            )

            latency_ms = max(1, int((time.perf_counter() - t0) * 1000))
            if write_legacy_audit:
                conn.execute(
                    """
                    INSERT INTO agent_audit_traces (
                        trace_id, tenant_id, branch_id, operator_id, operator_role,
                        agent_id, tool_name, tool_input, tool_output_snapshot, guardrail_flags, latency_ms,
                        transport, version_source, validation_outcome, actual_native_engine
                    ) VALUES (
                        %s, %s, %s, %s, %s,
                        'XRAY_2D_TO_3D_CLEANING_AGENT', 'clean_dental_twin_from_xray',
                        %s, %s, '[]'::jsonb, %s,
                        'rest_http', 'absent', 'accepted', 'rust_core'
                    )
                    """,
                    (
                        ctx.trace_id,
                        ctx.tenant_id,
                        ctx.branch_id,
                        ctx.operator_id,
                        ctx.operator_role,
                        Jsonb({"patient_uuid": str(patient_uuid), "asset_id": str(body.asset_id), "modality": body.modality}),
                        Jsonb({
                            "snapshot_id": snapshot_id,
                            "reconstructed_teeth_count": len(teeth_state),
                            "superseded_reports": reconcile_stats["superseded"],
                            "isolated_conflicts": reconcile_stats["conflicts"],
                        }),
                        latency_ms,
                    ),
                )

        twin = build_patient_dental_twin(
            conn,
            tenant_id=ctx.tenant_id,
            branch_id=ctx.branch_id,
            patient_uuid=str(patient_uuid),
            viewer_role=ctx.operator_role,
        )

    if not simulated:
        try:
            concise_teeth_summary = (
                "异常牙位：" + "、".join(f"{t['fdi']}{CONDITION_LABELS.get(t['condition'], t['condition'])}" for t in teeth_state[:6])
                if teeth_state
                else "全口32颗牙位形态完整"
            )
            _sync_patient_master_structured_updates(
                tenant_id=ctx.tenant_id,
                patient_uuid=str(patient_uuid),
                clinical_text=body.clinical_notes or "",
                teeth_summary=concise_teeth_summary,
            )
            refresh_patient_l1_memory(ctx.tenant_id, str(patient_uuid))
        except Exception as exc:
            logging.getLogger(__name__).error("牙位档案刷新失败 trace_id=%s error=%s", ctx.trace_id, type(exc).__name__)
            try:
                get_redis_client().delete(f"dental_hub:l1:{ctx.tenant_id}:{patient_uuid}")
            except Exception as exc2:
                logging.getLogger(__name__).error("牙位缓存失效失败 trace_id=%s error=%s", ctx.trace_id, type(exc2).__name__)

    return {
        "status": "success",
        "snapshot": {
            "snapshot_id": snapshot_id,
            "status": snap_row["status"],
            "status_label": SNAPSHOT_STATUS_LABELS.get(snap_row["status"], snap_row["status"]),
            "scan_modality": "PANORAMIC_MAPPED",
            "scan_modality_label": "二维模拟示意" if simulated else SCAN_MODALITY_LABELS["PANORAMIC_MAPPED"],
            "annotated_teeth_count": len(teeth_state),
            "created_at": snap_row["created_at"].isoformat() if snap_row["created_at"] else None,
        },
        "cleaning_report": {
            "pipeline": pipeline,
            "summary": cleaning_summary,
            "reconstructed_teeth": teeth_state,
            "cleared_healthy_fdi": reconstructed.get("cleared_healthy_fdi") or [],
            "reconciled": reconcile_stats,
            "cleaned_event_ids": cleaned_event_ids,
            "raw_id": raw_id,
            "latency_ms": latency_ms,
        },
        "dental_twin": twin,
    }


@router.post("/governance/patients/{patient_uuid}/dental-twin/clean-from-xray", status_code=201, tags=["3D牙位数字孪生"])
def clean_xray_2d_to_3d_dental_twin(
    patient_uuid: UUID,
    body: CleanXrayTo3DRequest,
    response: Response,
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: OperatorRole | None = Header(default=None, alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_agent_id: str = Header(default="XRAY_2D_TO_3D_CLEANING_AGENT", alias="X-Agent-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    """核心全自动链路：二维 X 光片自动清洗重建 3D 32 颗 FDI 牙位图。"""
    ctx, _ = resolve_verified_context(
        response=response,
        x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,
        x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,
        x_agent_id=x_agent_id,
        x_api_key=x_api_key,
        authorization=authorization,
        allowed_roles=frozenset({"IMAGING", "DOCTOR", "ADMIN", "FRONT_DESK"}),
        allow_imaging=True,
    )
    response.headers["Cache-Control"] = "no-store"
    return execute_clean_xray_to_3d(ctx, patient_uuid, body, write_legacy_audit=True)


def _insert_lineage_link_idempotent(
    conn,
    *,
    tenant_id: str,
    target_record_id: str,
    raw_id: str,
    payload_sha: str,
    evidence_quote: str,
    char_start: int | None,
    char_end: int | None,
    extractor_model: str = "CLINICAL_EXAM_CLEANER_v2",
    pipeline_version: str = "doctor_exam_auto_v2",
) -> None:
    """幂等写入血缘关联：重放同一目标事件与原始证据时不产生重复等价关联。"""
    exists = conn.execute(
        """
        SELECT 1 FROM data_lineage_links
        WHERE tenant_id = %s
          AND target_table = 'clinical_anatomical_events'
          AND target_record_id = %s
          AND raw_id = %s
          AND char_start IS NOT DISTINCT FROM %s
          AND char_end IS NOT DISTINCT FROM %s
          AND evidence_quote = %s
        LIMIT 1
        """,
        (tenant_id, target_record_id, raw_id, char_start, char_end, evidence_quote),
    ).fetchone()
    if exists:
        return
    conn.execute(
        """
        INSERT INTO data_lineage_links (
            tenant_id, target_table, target_record_id, raw_id,
            raw_payload_sha256, evidence_quote, char_start, char_end,
            extractor_model, pipeline_version
        ) VALUES (
            %s, 'clinical_anatomical_events', %s, %s,
            %s, %s, %s, %s,
            %s, %s
        )
        """,
        (
            tenant_id,
            target_record_id,
            raw_id,
            payload_sha,
            evidence_quote,
            char_start,
            char_end,
            extractor_model,
            pipeline_version,
        ),
    )





def _diagnostic_evidence(text: str, item: dict, event_kind: str) -> dict | None:
    """签署是文档来源，具体诊断仍须有本人的肯定、可定位检查证据。"""
    if event_kind not in {"TOOTH_CHART", "SIGNED_NOTE", "NOTE_ADDENDUM"}:
        return None
    start, end = item["start_byte"], item["end_byte"]
    if not 0 <= start < end <= len(text.encode("utf-8")):
        return None
    span = utf8_bytes_to_char_and_utf16_span(text, start, end)
    quote = span["quote"]
    if not quote or quote[:180] != item["clause_excerpt"]:
        return None
    # 主诉与计划在 Rust 冲突判定之前已按原文的字节位置隔离。
    if re.search(r"自述|亲属|家族史|代诉|转述|待核实|待明确|假设|[?？]", quote):
        return None
    # 简写的项目名不能证明已完成。明确的缺牙状态与已实施拔除分别处理。
    if item["intent"] == "PROCEDURE" and item["temporality"] != "COMPLETED":
        return None
    if item["condition"] == "SUSPECTED":
        return None
    return span


def execute_clean_doctor_exam(
    ctx: OperatorContext,
    patient_uuid: UUID,
    body: CleanDoctorExamRequest,
    *,
    write_legacy_audit: bool = True,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    raw_input_text = (body.clinical_text or "").strip()
    if not raw_input_text and not body.plan_items and not body.tooth_findings:
        raise HTTPException(
            status_code=422,
            detail={"status": "validation_error", "message": "临床检查或治疗方案内容不能为空"},
        )

    # 先执行确定性 PII 脱敏，确保 raw_ingestion_records.desensitized_payload 与血缘片段零原始身份信息
    desensitized_text = desensitize_free_text(raw_input_text).cleaned_text if raw_input_text else ""
    desensitized_tooth_findings = [
        {
            "tooth": str(tf.get("tooth") or "").strip(),
            "finding": desensitize_free_text(str(tf.get("finding") or "").strip()).cleaned_text,
        }
        for tf in (body.tooth_findings or [])
    ]

    with tenant_connection(ctx.tenant_id) as conn:
        pmi = conn.execute(
            "SELECT patient_uuid, is_synthetic FROM patient_master_index WHERE tenant_id = %s AND patient_uuid = %s AND primary_branch_id = %s AND NOT is_deleted",
            (ctx.tenant_id, str(patient_uuid), ctx.branch_id),
        ).fetchone()
        if not pmi:
            raise HTTPException(
                status_code=404,
                detail={"status": "not_found", "error_code": "PATIENT_NOT_FOUND", "message": "未找到该患者档案"},
            )
        is_synthetic = bool(pmi.get("is_synthetic", True))
        raw_payload = {
            "patient_uuid": str(patient_uuid),
            "branch_id": ctx.branch_id,
            "pipeline": "CLINIC_DOCTOR_EXAM_AUTO_CLEAN",
            "encounter_id": str(body.source_encounter_id),
            "event_kind": body.event_kind,
            "doctor_id": body.doctor_id,
            "raw_text": desensitized_text,
            "tooth_findings": desensitized_tooth_findings,
        }
        payload_sha = hashlib.sha256(
            json.dumps(raw_payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        source_rec_id = f"EXAM_{body.source_encounter_id}_{body.event_kind}"
        enc_ref = f"ENC_{str(body.source_encounter_id)[:18]}"

        with conn.transaction():
            raw_id = str(uuid4())
            raw_row = conn.execute(
                """
                INSERT INTO raw_ingestion_records (
                    raw_id, batch_id, tenant_id, source_system, authority_tier,
                    speaker_role, source_record_id, record_version,
                    desensitized_payload, payload_sha256, is_synthetic
                ) VALUES (
                    %s, %s, %s, 'CLINIC_DOCTOR_EXAM', 1,
                    'DOCTOR', %s, 1,
                    %s, %s, %s
                )
                ON CONFLICT (tenant_id, source_system, source_record_id, payload_sha256)
                DO NOTHING
                RETURNING raw_id
                """,
                (raw_id, str(uuid4()), ctx.tenant_id, source_rec_id, Jsonb(raw_payload), payload_sha, is_synthetic),
            ).fetchone()
            if raw_row:
                raw_id = str(raw_row["raw_id"])
            else:
                existing_raw = conn.execute(
                    """
                    SELECT raw_id FROM raw_ingestion_records
                    WHERE tenant_id = %s AND source_system = 'CLINIC_DOCTOR_EXAM'
                      AND source_record_id = %s AND payload_sha256 = %s
                    LIMIT 1
                    """,
                    (ctx.tenant_id, source_rec_id, payload_sha),
                ).fetchone()
                raw_id = str(existing_raw["raw_id"]) if existing_raw else raw_id

            # 每条待写事件携带精确血缘元数据：(site, ev_type, std_code, desc, extra_attrs, lin_quote, lin_start, lin_end)
            entries: list[tuple[str, str, str, str, dict[str, Any], str, int | None, int | None]] = []
            signed_exam = body.event_kind in {"TOOTH_CHART", "SIGNED_NOTE", "NOTE_ADDENDUM"}
            bundle = extract_clinical_semantic_bundle(
                desensitized_text, signed_exam=signed_exam,
                is_treatment_plan=(body.event_kind == "TREATMENT_PLAN"),
            )
            native_ok = bundle["status"] == "ok"
            cleared_healthy = set(bundle["explicit_healthy_fdi"]) if native_ok and signed_exam else set()
            negated_pairs = {(n["fdi"], n["condition"]) for n in (bundle["negated_conditions"] if native_ok else [])}

            if body.event_kind == "TREATMENT_PLAN":
                # 只要 event_kind == TREATMENT_PLAN，即使 plan_items 为空也严禁落入 DIAGNOSIS 分支
                compact_items = []
                for pi in body.plan_items or []:
                    p_name = str(pi.get("name") or "").strip()
                    p_reg = str(pi.get("region") or "").strip()
                    p_yuan = int(pi.get("fee_cents") or 0) // 100
                    if p_name:
                        compact_items.append(f"{p_reg}{p_name}(¥{p_yuan})" if p_reg else f"{p_name}(¥{p_yuan})")
                if compact_items:
                    desc_plan = f"治疗方案：{' / '.join(compact_items)}"[:160]
                    entries.append(
                        (
                            "ALL",
                            "TREATMENT_PLAN",
                            "PLAN_CLINICAL",
                            desc_plan,
                            {"exclude_from_tooth_state": True, "evidence_field_path": "plan_items"},
                            desensitized_text[:300] if desensitized_text else desc_plan,
                            0 if desensitized_text else None,
                            min(len(desensitized_text), 300) if desensitized_text else None,
                        )
                    )
                elif desensitized_text:
                    desc_disc = f"治疗方案说明：{desensitized_text[:140]}"
                    entries.append(
                        (
                            "ALL",
                            "TREATMENT_PLAN",
                            "PLAN_DISCUSSION",
                            desc_disc,
                            {"exclude_from_tooth_state": True, "plan_items_empty": True},
                            desensitized_text[:300],
                            0,
                            min(len(desensitized_text), 300),
                        )
                    )
                else:
                    raise HTTPException(
                        status_code=422,
                        detail={"status": "validation_error", "message": "治疗方案至少需提供项目或方案说明"},
                    )
            elif not native_ok:
                # 原生扩展不可用时停止新语义推断并隔离留证，禁止回退宽泛正则
                short_line = (desensitized_text.splitlines()[0].strip() if desensitized_text else "临床检查记录")[:90]
                entries.append(
                    (
                        "ALL",
                        "EXAM",
                        f"EXAM_{body.event_kind}",
                        f"临床检查（待原生语义核验）：{short_line}",
                        {
                            "exclude_from_tooth_state": True,
                            "semantic_status": "unavailable_isolated",
                            "semantic_error": bundle.get("error"),
                        },
                        short_line,
                        0 if desensitized_text else None,
                        len(short_line) if desensitized_text else None,
                    )
                )
            else:
                # 同牙位记录 (cond, fact_str, extra_attrs, lin_quote, lin_start, lin_end)
                distilled_by_fdi: dict[str, tuple[str, str, dict[str, Any], str, int | None, int | None]] = {}

                # 1. 结构化牙位检查表（沿用同一语义规则，无原文区间时记录字段路径，禁止伪造偏移）
                for idx, tf in enumerate(desensitized_tooth_findings):
                    fdi = tf["tooth"]
                    finding = tf["finding"]
                    if fdi not in FDI_META_BY_CODE or not finding or fdi in cleared_healthy:
                        continue
                    if not signed_exam:
                        continue
                    tooth_text = f"{fdi}号牙{finding}"
                    tf_bundle = extract_clinical_semantic_bundle(tooth_text, signed_exam=True)
                    if tf_bundle["status"] != "ok":
                        continue
                    if fdi in tf_bundle["explicit_healthy_fdi"]:
                        cleared_healthy.add(fdi)
                        continue
                    for af in tf_bundle["active_findings"]:
                        if af["fdi"] == fdi and _diagnostic_evidence(tooth_text, af, body.event_kind):
                            cond = af["condition"]
                            if (fdi, cond) in negated_pairs:
                                continue
                            distilled_by_fdi[fdi] = (
                                cond,
                                _format_concise_tooth_fact(fdi, cond, finding),
                                {"evidence_field_path": f"tooth_findings[{idx}].finding"},
                                f"tooth_findings[{idx}]: {fdi}号牙 {finding[:240]}",
                                None,
                                None,
                            )

                # 2. 自由文本断言（仅取患者本人、肯定、当前/已完成、无冲突断言；按每条断言精确字节区间换算字符与 UTF-16 偏移）
                for item in bundle["active_findings"]:
                    fdi = item["fdi"]
                    cond = item["condition"]
                    if fdi in cleared_healthy:
                        continue
                    span_info = _diagnostic_evidence(desensitized_text, item, body.event_kind)
                    if not span_info or (fdi, cond) in negated_pairs:
                        continue
                    if fdi in distilled_by_fdi and distilled_by_fdi[fdi][0] != cond:
                        continue  # 已有明确的结构化牙位记录优先
                    quote = span_info["quote"]
                    c_start = span_info["char_start"]
                    c_end = span_info["char_end"]
                    distilled_by_fdi[fdi] = (
                        cond,
                        _format_concise_tooth_fact(fdi, cond, quote or desensitized_text),
                        {
                            "assertion_temporality": item.get("temporality"),
                            "assertion_intent": item.get("intent"),
                            "utf16_start": span_info["utf16_start"],
                            "utf16_end": span_info["utf16_end"],
                        },
                        quote[:300],
                        c_start,
                        c_end,
                    )

                for fdi, (cond, fact_str, ex_attr, l_quote, l_start, l_end) in sorted(distilled_by_fdi.items()):
                    entries.append((fdi, "DIAGNOSIS", f"DX_{cond}", fact_str[:120], ex_attr, l_quote, l_start, l_end))

                if not entries:
                    diag_match = re.search(r"【初步诊断】([^\n]+)", desensitized_text)
                    short_line = (
                        diag_match.group(1).strip()
                        if diag_match
                        else (desensitized_text.splitlines()[0].strip() if desensitized_text else "临床检查记录")
                    )[:90]
                    # 仅含计划、否定、他人或问价的 EXAM 摘要显式标记 exclude_from_tooth_state=True，禁止后续聚合再次扫成确诊
                    entries.append(
                        (
                            "ALL",
                            "EXAM",
                            f"EXAM_{body.event_kind}",
                            f"临床检查：{short_line}",
                            {
                                "exclude_from_tooth_state": True,
                                "plan_items": bundle["plan_items"],
                                "negated_conditions": bundle["negated_conditions"],
                                "unresolved_count": len(bundle["unresolved"]),
                            },
                            desensitized_text[:300] if desensitized_text else short_line,
                            0 if desensitized_text else None,
                            min(len(desensitized_text), 300) if desensitized_text else None,
                        )
                    )

            cleaned_ids: list[str] = []
            verified_map: dict[str, str] = {}
            for site, ev_type, std_code, desc, extra_attrs, lin_quote, lin_start, lin_end in entries:
                if site in FDI_META_BY_CODE and std_code.startswith("DX_"):
                    verified_map[site] = std_code.removeprefix("DX_")
                c_hash = hashlib.sha256(
                    f"{ctx.tenant_id}|{patient_uuid}|{source_rec_id}|{site}|{desc}".encode("utf-8")
                ).hexdigest()
                attrs = {
                    "pipeline": "CLINIC_DOCTOR_EXAM_AUTO_CLEAN",
                    "event_kind": body.event_kind,
                    "distilled": True,
                    "original_chars": len(desensitized_text),
                    "distilled_chars": len(desc),
                    "assertion_schema_version": 1 if native_ok else None,
                    **extra_attrs,
                }
                ev_row = conn.execute(
                    """
                    INSERT INTO clinical_anatomical_events (
                        tenant_id, branch_id, patient_uuid, encounter_id, encounter_date,
                        attending_doctor_id, specialty, anatomical_site, site_code_system,
                        event_type, standard_code, raw_description, structured_attributes,
                        sensitivity_level, source_system, source_record_id, content_hash,
                        confidence_score, verification_status, verified_by_billing, verified_by_doctor, is_synthetic
                    ) VALUES (
                        %s, %s, %s, %s, %s,
                        %s, 'CLINICAL_EXAM', %s, 'FDI',
                        %s, %s, %s, %s,
                        'RESTRICTED', 'CLINIC_DOCTOR_EXAM', %s, %s,
                        0.95, 'VERIFIED', FALSE, TRUE, %s
                    )
                    ON CONFLICT (tenant_id, source_system, source_record_id, anatomical_site, event_type)
                    DO UPDATE SET
                        standard_code = EXCLUDED.standard_code,
                        raw_description = EXCLUDED.raw_description,
                        structured_attributes = EXCLUDED.structured_attributes,
                        updated_at = NOW()
                    RETURNING event_id
                    """,
                    (
                        ctx.tenant_id,
                        ctx.branch_id,
                        str(patient_uuid),
                        enc_ref,
                        date.today(),
                        body.doctor_id,
                        site,
                        ev_type,
                        std_code,
                        desc,
                        Jsonb(attrs),
                        source_rec_id,
                        c_hash,
                        is_synthetic,
                    ),
                ).fetchone()
                ev_id = str(ev_row["event_id"])
                cleaned_ids.append(ev_id)
                _insert_lineage_link_idempotent(
                    conn,
                    tenant_id=ctx.tenant_id,
                    target_record_id=ev_id,
                    raw_id=raw_id,
                    payload_sha=payload_sha,
                    evidence_quote=lin_quote,
                    char_start=lin_start,
                    char_end=lin_end,
                )

            if verified_map or cleared_healthy:
                _reconcile_low_authority_patient_reports(
                    conn,
                    tenant_id=ctx.tenant_id,
                    patient_uuid=str(patient_uuid),
                    verified_teeth_by_fdi=verified_map,
                    cleared_healthy_fdi=cleared_healthy,
                    raw_id=raw_id,
                )

            latency_ms = max(1, int((time.perf_counter() - t0) * 1000))
            if write_legacy_audit:
                conn.execute(
                    """
                    INSERT INTO agent_audit_traces (
                        trace_id, tenant_id, branch_id, operator_id, operator_role,
                        agent_id, tool_name, tool_input, tool_output_snapshot, guardrail_flags, latency_ms,
                        transport, version_source, validation_outcome, actual_native_engine
                    ) VALUES (
                        %s, %s, %s, %s, %s,
                        'CLINICAL_EXAM_CLEANING_AGENT', 'clean_clinical_exam',
                        %s, %s, '[]'::jsonb, %s,
                        'rest_http', 'absent', 'accepted', 'rust_core'
                    )
                    """,
                    (
                        ctx.trace_id,
                        ctx.tenant_id,
                        ctx.branch_id,
                        ctx.operator_id,
                        ctx.operator_role,
                        Jsonb({"patient_uuid": str(patient_uuid), "event_kind": body.event_kind}),
                        Jsonb({"cleaned_event_count": len(cleaned_ids)}),
                        latency_ms,
                    ),
                )

    try:
        _sync_patient_master_structured_updates(
            tenant_id=ctx.tenant_id,
            patient_uuid=str(patient_uuid),
            clinical_text=body.clinical_text,
            plan_items=body.plan_items if body.event_kind == "TREATMENT_PLAN" else None,
        )
        refresh_patient_l1_memory(ctx.tenant_id, str(patient_uuid))
    except Exception as exc:
        logging.getLogger(__name__).error("牙位档案刷新失败 trace_id=%s error=%s", ctx.trace_id, type(exc).__name__)
        try:
            get_redis_client().delete(f"dental_hub:l1:{ctx.tenant_id}:{patient_uuid}")
        except Exception as exc2:
            logging.getLogger(__name__).error("牙位缓存失效失败 trace_id=%s error=%s", ctx.trace_id, type(exc2).__name__)

    return {
        "status": "success",
        "cleaned_event_ids": cleaned_ids,
        "raw_id": raw_id,
        "latency_ms": latency_ms,
    }


@router.post("/governance/patients/{patient_uuid}/clinical-exam/clean", status_code=201, tags=["3D牙位数字孪生"])
def clean_doctor_clinical_exam(
    patient_uuid: UUID,
    body: CleanDoctorExamRequest,
    response: Response,
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: OperatorRole | None = Header(default=None, alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_agent_id: str = Header(default="CLINICAL_EXAM_CLEANING_AGENT", alias="X-Agent-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    """主治医师提交门诊检查、牙位记录或签署病历后，数据中台即刻自动清洗入库。"""
    ctx, _ = resolve_verified_context(
        response=response,
        x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,
        x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,
        x_agent_id=x_agent_id,
        x_api_key=x_api_key,
        authorization=authorization,
        allowed_roles=frozenset({"DOCTOR", "ADMIN", "FRONT_DESK"}),
    )
    response.headers["Cache-Control"] = "no-store"
    return execute_clean_doctor_exam(ctx, patient_uuid, body, write_legacy_audit=True)


def execute_release_dental_snapshot(
    ctx: OperatorContext,
    patient_uuid: UUID,
    snapshot_id: UUID,
    body: ReleaseDentalSnapshotRequest,
    *,
    staff_name: str | None = None,
) -> dict[str, Any]:
    eff_staff_name = (staff_name or "").strip()
    if not eff_staff_name:
        staff = CURRENT_STAFF_PRINCIPAL.get()
        eff_staff_name = staff.display_name if staff is not None else ctx.operator_id

    with tenant_connection(ctx.tenant_id) as conn:
        existing = conn.execute(
            """
            SELECT snapshot_id, teeth_state
            FROM patient_dental_3d_snapshots
            WHERE tenant_id = %s AND patient_uuid = %s AND snapshot_id = %s AND branch_id=%s FOR UPDATE
            """,
            (ctx.tenant_id, str(patient_uuid), str(snapshot_id), ctx.branch_id),
        ).fetchone()
        if not existing:
            raise HTTPException(
                status_code=404,
                detail={"status": "not_found", "error_code": "SNAPSHOT_NOT_FOUND", "message": "未找到对应的 3D 牙位扫描档案"},
            )
        next_teeth = (
            normalize_teeth_override_list([item.model_dump() for item in body.teeth_state])
            if body.teeth_state is not None
            else existing["teeth_state"]
        )
        with conn.transaction():
            row = conn.execute(
                """
                UPDATE patient_dental_3d_snapshots
                SET teeth_state = %s,
                    status = 'RELEASED_TO_PATIENT',
                    doctor_review_note = %s,
                    patient_friendly_summary = %s,
                    reviewed_by_staff_id = %s,
                    reviewed_by_name = %s,
                    reviewed_at = NOW(),
                    released_at = NOW(),
                    updated_at = NOW()
                WHERE tenant_id = %s AND patient_uuid = %s AND snapshot_id = %s AND branch_id=%s
                RETURNING snapshot_id, status, reviewed_at, released_at
                """,
                (
                    Jsonb(next_teeth),
                    body.doctor_review_note,
                    body.patient_friendly_summary,
                    ctx.operator_id,
                    eff_staff_name,
                    ctx.tenant_id,
                    str(patient_uuid),
                    str(snapshot_id),
                    ctx.branch_id,
                ),
            ).fetchone()
        twin = build_patient_dental_twin(
            conn,
            tenant_id=ctx.tenant_id,
            branch_id=ctx.branch_id,
            patient_uuid=str(patient_uuid),
            viewer_role=ctx.operator_role,
        )

    return {
        "status": "success",
        "snapshot": {
            "snapshot_id": str(row["snapshot_id"]),
            "status": row["status"],
            "status_label": SNAPSHOT_STATUS_LABELS.get(row["status"], row["status"]),
            "reviewed_at": row["reviewed_at"].isoformat() if row["reviewed_at"] else None,
            "released_at": row["released_at"].isoformat() if row["released_at"] else None,
        },
        "dental_twin": twin,
    }


@router.post(
    "/governance/patients/{patient_uuid}/dental-twin/snapshots/{snapshot_id}/release",
    tags=["3D牙位数字孪生"],
)
def release_patient_dental_snapshot(
    patient_uuid: UUID,
    snapshot_id: UUID,
    body: ReleaseDentalSnapshotRequest,
    response: Response,
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: OperatorRole | None = Header(default=None, alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_agent_id: str = Header(default="DOCTOR_WORKSTATION", alias="X-Agent-Id"),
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
        allowed_roles=frozenset({"DOCTOR", "ADMIN"}),
    )
    response.headers["Cache-Control"] = "no-store"
    return execute_release_dental_snapshot(ctx, patient_uuid, snapshot_id, body)


@router.get("/governance/patients/{patient_uuid}/dental-twin/patient-view", tags=["3D牙位数字孪生"])
def get_patient_released_dental_twin(
    patient_uuid: UUID,
    response: Response,
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: OperatorRole | None = Header(default=None, alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_agent_id: str = Header(default="CLINIC_FRONT_DESK_APP", alias="X-Agent-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    """仅供诊所 BFF 持受控凭证调用，仅返回医生已发布的严格脱敏患者 3D 牙位。"""
    ctx, _ = resolve_verified_context(
        response=response,
        x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,
        x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,
        x_agent_id=x_agent_id,
        x_api_key=x_api_key,
        authorization=authorization,
        allowed_roles=frozenset({"FRONT_DESK", "DOCTOR", "ADMIN"}),
    )
    response.headers["Cache-Control"] = "no-store"
    with tenant_connection(ctx.tenant_id) as conn:
        view = build_patient_facing_dental_twin(
            conn,
            tenant_id=ctx.tenant_id,
            patient_uuid=str(patient_uuid), branch_id=ctx.branch_id,
        )
    return {"status": "success", "dental_twin": view}
