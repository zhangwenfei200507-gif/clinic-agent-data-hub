"""
诊所端 3D 32 颗 FDI 牙位数字孪生全链路 BFF 路由：
  1. 影像部门（IMAGING）：在影像检查队列中拍片/口扫并逐牙标注 3D 牙位 -> 直接上传存储至数据中台；
  2. 执业医师（DOCTOR）：在门诊接诊台实时从数据中台调取患者 3D 牙位（含影像室上传版本）-> 复核并一键发送给患者；
  3. 患者端（PATIENT）：在我的就诊档案页查看医生已发布的脱敏 3D 32 颗牙位图（严禁泄露中台内部技术字段）。
"""

from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from .auth.doctor_bridge import actor, bridge_state, staff_mcp_resource, staff_mcp_tool
from .auth.patient_session import patient
from .config import settings
from .config import transaction
from .encounters.encounter_api import add_event, require_doctor, visit_row
from .encounters.imaging_orders import task_row
from .hub_client import read_resource
from .profile.profile_link_api import verified_link

router = APIRouter()


class ToothAnnotationPayload(BaseModel):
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


class Capture3DScanBody(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    scan_modality: Literal["INTRAORAL_3D", "CBCT_3D", "PANORAMIC_MAPPED", "CLINICAL_CHART"] = "INTRAORAL_3D"
    teeth_state: list[ToothAnnotationPayload] = Field(default_factory=list, max_length=32)
    summary_note: str = Field(default="", max_length=1000)


class Release3DToPatientBody(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    snapshot_id: UUID | None = None
    scan_modality: Literal["INTRAORAL_3D", "CBCT_3D", "PANORAMIC_MAPPED", "CLINICAL_CHART"] = "INTRAORAL_3D"
    teeth_state: list[ToothAnnotationPayload] | None = Field(default=None, max_length=32)
    doctor_review_note: str = Field(default="", max_length=1000)
    patient_friendly_summary: str = Field(default="", max_length=1000)


def _audit_clinic_3d(conn, *, actor_role: str, actor_id: str, action: str, target_ref: str, detail: dict[str, Any]):
    actor_type = "SYSTEM" if actor_role == "IMAGING" else actor_role
    conn.execute(
        """
        INSERT INTO clinic_platform_audit_log
            (tenant_id, actor_type, actor_id, action, target_ref, decision, detail)
        VALUES (%s, %s, %s, %s, %s, 'ALLOW', %s)
        """,
        (settings().clinic_tenant_id, actor_type, str(actor_id), action, target_ref, Jsonb(detail)),
    )


def _imaging_or_doctor(request: Request):
    return actor(request, {"IMAGING", "DOCTOR"})


def _doctor_only(request: Request):
    return actor(request, {"DOCTOR"})


def _imaging_only(request: Request):
    return actor(request, {"IMAGING"})


# =========================================================================
# 1. 影像部门：读取患者中台 3D 牙位基准 & 拍片标注直接存储至数据中台
# =========================================================================

@router.get("/api/imaging/tasks/{task_id}/dental-twin")
def imaging_task_dental_twin(task_id: UUID, request: Request, principal=Depends(_imaging_or_doctor)):
    state = bridge_state(request)
    with transaction() as conn:
        task = task_row(conn, task_id)
        if principal["role"] == "DOCTOR":
            visit = visit_row(conn, task["encounter_id"])
            require_doctor(visit, principal)
        patient_uuid = str(task["patient_uuid"])
        encounter_id = str(task["encounter_id"])
        order_id = str(task["order_id"])
    data = staff_mcp_resource(state, f"dental-hub://patients/{patient_uuid}/dental-twin?view=clinical")
    return {
        "encounter_id": encounter_id,
        "order_id": order_id,
        "task_id": str(task_id),
        "dental_twin": data.get("dental_twin"),
    }


@router.post("/api/imaging/tasks/{task_id}/dental-twin/capture", status_code=201)
def imaging_task_capture_dental_twin(
    task_id: UUID,
    body: Capture3DScanBody,
    request: Request,
    principal=Depends(_imaging_only),
):
    state = bridge_state(request)
    with transaction() as conn:
        task = task_row(conn, task_id)
        if task["order_status"] == "CANCELLED":
            raise HTTPException(409, "该影像检查单已取消，无法同步 3D 牙位模型")
        patient_uuid = str(task["patient_uuid"])
        encounter_id = str(task["encounter_id"])
        order_id = str(task["order_id"])
        asset_rows = conn.execute(
            "SELECT asset_id FROM clinic_image_assets WHERE order_id=%s AND status<>'REVOKED' ORDER BY created_at DESC LIMIT 12",
            (task["order_id"],),
        ).fetchall()
        asset_ids = [str(r["asset_id"]) for r in asset_rows]

    payload = {
        "patient_uuid": patient_uuid,
        "scan_modality": body.scan_modality,
        "teeth_state": [t.model_dump() for t in body.teeth_state],
        "summary_note": body.summary_note,
        "source_encounter_id": encounter_id,
        "source_order_id": order_id,
        "source_asset_ids": asset_ids,
        "auto_release_for_patient": False,
        "staff_display_name": principal.get("display_name"),
    }
    res = staff_mcp_tool(state, "save_dental_snapshot", payload)
    snap = res.get("snapshot") or {}

    with transaction() as conn:
        visit = visit_row(conn, UUID(encounter_id))
        add_event(
            conn,
            visit,
            "DENTAL_3D_CAPTURED",
            "IMAGING",
            principal["staff_id"],
            {
                "order_id": order_id,
                "snapshot_id": snap.get("snapshot_id"),
                "scan_modality": body.scan_modality,
                "annotated_teeth_count": snap.get("annotated_teeth_count", len(body.teeth_state)),
            },
        )
        _audit_clinic_3d(
            conn,
            actor_role="IMAGING",
            actor_id=str(principal["staff_id"]),
            action="DENTAL_3D_CAPTURED_TO_HUB",
            target_ref=str(snap.get("snapshot_id") or patient_uuid),
            detail={"patient_uuid": patient_uuid, "order_id": order_id, "scan_modality": body.scan_modality},
        )
    return res


# =========================================================================
# 2. 执业医师：在门诊接诊台实时从中台调取 3D 32 牙位 & 复核发送给患者
# =========================================================================

@router.get("/api/doctor/encounters/{encounter_id}/dental-twin")
def doctor_encounter_dental_twin(encounter_id: UUID, request: Request, principal=Depends(_doctor_only)):
    state = bridge_state(request)
    with transaction() as conn:
        visit = visit_row(conn, encounter_id)
        require_doctor(visit, principal)
        patient_uuid = str(visit["patient_uuid"])
    data = staff_mcp_resource(state, f"dental-hub://patients/{patient_uuid}/dental-twin?view=clinical")
    return {
        "encounter_id": str(encounter_id),
        "patient_uuid": patient_uuid,
        "dental_twin": data.get("dental_twin"),
    }


@router.post("/api/doctor/encounters/{encounter_id}/dental-twin/release")
def doctor_release_dental_twin_to_patient(
    encounter_id: UUID,
    body: Release3DToPatientBody,
    request: Request,
    principal=Depends(_doctor_only),
):
    state = bridge_state(request)
    with transaction() as conn:
        visit = visit_row(conn, encounter_id)
        require_doctor(visit, principal)
        patient_uuid = str(visit["patient_uuid"])

    if body.snapshot_id is not None:
        release_payload: dict[str, Any] = {
            "patient_uuid": patient_uuid,
            "snapshot_id": str(body.snapshot_id),
            "doctor_review_note": body.doctor_review_note,
            "patient_friendly_summary": body.patient_friendly_summary,
            "staff_display_name": principal.get("display_name"),
        }
        if body.teeth_state is not None:
            release_payload["teeth_state"] = [t.model_dump() for t in body.teeth_state]
        res = staff_mcp_tool(state, "release_dental_snapshot", release_payload)
    else:
        create_payload = {
            "patient_uuid": patient_uuid,
            "scan_modality": body.scan_modality,
            "teeth_state": [t.model_dump() for t in (body.teeth_state or [])],
            "summary_note": body.doctor_review_note,
            "source_encounter_id": str(encounter_id),
            "auto_release_for_patient": True,
            "doctor_review_note": body.doctor_review_note,
            "patient_friendly_summary": body.patient_friendly_summary,
            "staff_display_name": principal.get("display_name"),
        }
        res = staff_mcp_tool(state, "save_dental_snapshot", create_payload)

    snap = res.get("snapshot") or {}
    with transaction() as conn:
        visit = visit_row(conn, encounter_id)
        add_event(
            conn,
            visit,
            "DENTAL_3D_RELEASED",
            "DOCTOR",
            principal["staff_id"],
            {
                "snapshot_id": snap.get("snapshot_id"),
                "patient_summary": body.patient_friendly_summary or "医生已核对并发送全口 3D 牙位档案",
            },
        )
        _audit_clinic_3d(
            conn,
            actor_role="DOCTOR",
            actor_id=str(principal["staff_id"]),
            action="DENTAL_3D_RELEASED_TO_PATIENT",
            target_ref=str(snap.get("snapshot_id") or patient_uuid),
            detail={"patient_uuid": patient_uuid, "encounter_id": str(encounter_id)},
        )
    return res


# =========================================================================
# 3. 患者端：仅查看医生已核验发布的严格脱敏 3D 32 颗牙位图（零中台泄露）
# =========================================================================

@router.get("/api/clinic/dental-twin")
def patient_released_dental_twin(patient_uuid: UUID | None = None, account=Depends(patient)):
    link = verified_link(account["account_id"], patient_uuid)
    target_uuid = str(link["patient_uuid"])
    body = read_resource(f"dental-hub://patients/{target_uuid}/dental-twin?view=patient")
    return body.get("dental_twin") or {"released": False, "teeth": []}
