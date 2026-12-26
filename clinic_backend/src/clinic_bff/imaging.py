"""诊所影像处理、患者外院影像上传、医生 AI 影像阅片与患者端受控影像查看。"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from PIL import Image, ImageOps, ImageStat, UnidentifiedImageError
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from .auth.doctor_bridge import actor
from .auth.patient_session import local_patient_demo, patient
from .config import settings, transaction
from .encounters.encounter_api import add_event, owned_visit, visit_row

router = APIRouter()
Modality = Literal["PHOTO", "PANORAMIC", "PERIAPICAL", "OTHER"]
MAX_BYTES = 8 * 1024 * 1024
MAX_PIXELS = 8_000_000
MIME_FORMATS = {"image/png": "PNG", "image/jpeg": "JPEG"}
BLOCKED_IMAGE_QUALITY = frozenset({"INSUFFICIENT", "UNDETERMINED"})

OWN_PROFILE = """EXISTS (SELECT 1 FROM clinic_patient_profile_links l
    WHERE l.tenant_id=t.tenant_id AND l.branch_id=t.branch_id AND l.patient_uuid=t.patient_uuid
      AND l.account_id=t.account_id AND l.relation_type='SELF' AND l.link_status='VERIFIED'
      AND (l.expires_at IS NULL OR l.expires_at>now()))"""
AVAILABLE_ENCOUNTER = f"""t.patient_uuid IS NOT NULL AND {OWN_PROFILE}
    AND clinic_image_patient_is_synthetic(t.patient_uuid) IS NOT NULL"""
ITEM_COLUMNS = """a.asset_id,a.thread_id,'档案 '||right(a.patient_uuid::text,8) AS patient_ref,
    a.modality,a.mime_type,a.width,a.height,a.byte_size,COALESCE(a.approved_description,a.description) AS description,
    a.description_mode,a.quality_status,a.uploader_role,
    a.status,a.review_note,a.created_at,a.reviewed_at,a.released_at,a.order_id,a.encounter_id"""
ITEM_FROM = """FROM clinic_image_assets a LEFT JOIN clinic_consult_threads t
    ON t.tenant_id=a.tenant_id AND t.thread_id=a.thread_id AND t.branch_id=a.branch_id AND t.patient_uuid=a.patient_uuid
    LEFT JOIN clinic_encounters e ON e.tenant_id=a.tenant_id AND e.encounter_id=a.encounter_id
    AND e.branch_id=a.branch_id AND e.patient_uuid=a.patient_uuid
    LEFT JOIN clinic_imaging_orders io ON io.tenant_id=a.tenant_id AND io.order_id=a.order_id"""
ITEM_ACCOUNT = "COALESCE(e.account_id,t.account_id)"
ITEM_DOCTOR = "COALESCE(e.assigned_doctor_id,t.assigned_doctor_id)"
ITEM_ACCESS = f"""clinic_image_patient_is_synthetic(a.patient_uuid) IS NOT NULL AND EXISTS (
    SELECT 1 FROM clinic_patient_profile_links l WHERE l.tenant_id=a.tenant_id AND l.branch_id=a.branch_id
    AND l.patient_uuid=a.patient_uuid AND l.account_id={ITEM_ACCOUNT} AND l.relation_type='SELF'
    AND l.link_status='VERIFIED' AND (l.expires_at IS NULL OR l.expires_at>now()))"""
STAFF_ITEM_FIELDS = ",a.description AS draft_description,a.original_for_asset_id"


@dataclass(frozen=True)
class PreparedImage:
    data: bytes
    digest: str
    source_digest: str
    width: int
    height: int
    description: str


async def receive_image(request: Request) -> bytes:
    size = request.headers.get("content-length", "")
    if size and (not size.isdecimal() or len(size) > 20 or int(size) > MAX_BYTES):
        raise HTTPException(413, "影像文件最大支持 8 MB")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_BYTES:
            raise HTTPException(413, "影像文件最大支持 8 MB")
        data.extend(chunk)
    return bytes(data)


def prepare_image(raw: bytes, content_type: str) -> PreparedImage:
    expected = MIME_FORMATS.get(content_type.lower().split(";", 1)[0].strip())
    if not expected:
        raise HTTPException(415, "仅支持 PNG 或 JPEG 图片")
    if not raw or len(raw) > MAX_BYTES:
        raise HTTPException(413, "请上传不超过 8 MB 的图片")
    try:
        with Image.open(BytesIO(raw), formats=[expected]) as image:
            if image.width * image.height > MAX_PIXELS:
                raise HTTPException(413, "影像最多支持 800 万像素")
            if getattr(image, "n_frames", 1) != 1:
                raise HTTPException(422, "请上传单帧图像")
            decoded = ImageOps.exif_transpose(image).convert("RGB")
            sanitized = Image.new("RGB", decoded.size)
            sanitized.paste(decoded)
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as error:
        raise HTTPException(422, "图片内容损坏或与声明格式不符") from error
    width, height = sanitized.size
    output = BytesIO()
    sanitized.save(output, format="PNG")
    data = output.getvalue()
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "处理后的图像超过 8 MB，请缩小后重试")
    preview = sanitized.copy()
    preview.thumbnail((512, 512))
    stats = ImageStat.Stat(preview.convert("L"))
    direction = "横向" if width > height else "纵向" if height > width else "方形"
    text = (
        f"影像技术描述：{direction}单帧图像，{width} × {height} 像素。"
        f"亮度均值 {round(stats.mean[0])}/255，亮度标准差 {round(stats.stddev[0])}/255。由医师复核影像内容。"
    )
    return PreparedImage(data, sha256(data).hexdigest(), sha256(raw).hexdigest(), width, height, text)


def imaging_actor(request: Request):
    return actor(request, {"DOCTOR"})


def audit(conn, asset, actor_role, actor_id, action, details=None):
    tenant_id = settings().clinic_tenant_id
    actor_type = "SYSTEM" if actor_role == "IMAGING" else actor_role
    conn.execute(
        """INSERT INTO clinic_platform_audit_log
        (tenant_id,actor_type,actor_id,action,target_ref,decision,detail)
        VALUES(%s,%s,%s,%s,%s,'ALLOW',%s)""",
        (
            tenant_id,
            actor_type,
            str(actor_id),
            action,
            str(asset["asset_id"]),
            Jsonb(
                {
                    "role": actor_role,
                    "thread_id": str(asset["thread_id"]) if asset["thread_id"] else None,
                    "order_id": str(asset["order_id"]) if asset["order_id"] else None,
                    **(details or {}),
                }
            ),
        ),
    )


def fetch_asset(conn, asset_id, *, patient_account=None, doctor_id=None, file=False, lock=False):
    columns = ITEM_COLUMNS + (",a.image_data" if file else "")
    if patient_account is None and not file:
        columns += STAFF_ITEM_FIELDS
    query = f"SELECT {columns} {ITEM_FROM} WHERE a.asset_id=%s AND a.branch_id=%s AND {ITEM_ACCESS}"
    args = [asset_id, settings().clinic_branch_id]
    if patient_account is not None:
        query += f""" AND {ITEM_ACCOUNT}=%s AND (a.order_id IS NULL OR io.status='COMPLETED') AND (a.status='RELEASED' OR
            (a.uploader_role='PATIENT' AND a.uploader_id={ITEM_ACCOUNT}::text AND a.status<>'REVOKED'))"""
        args.append(patient_account)
    if doctor_id is not None:
        query += f" AND {ITEM_DOCTOR}=%s"
        args.append(doctor_id)
    row = conn.execute(query + (" FOR UPDATE OF a" if lock else ""), args).fetchone()
    if not row:
        raise HTTPException(404, "未找到可访问的影像")
    if patient_account is not None and row["status"] != "RELEASED":
        row["review_note"] = None
    return row


def image_response(item):
    return Response(
        bytes(item["image_data"]),
        media_type=item["mime_type"],
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": f'inline; filename="clinic-image-{item["asset_id"]}.png"',
        },
    )


def _patient_encounter(conn, thread_id, *, patient_account):
    row = conn.execute(
        f"""SELECT t.*,clinic_image_patient_is_synthetic(t.patient_uuid) AS is_synthetic
        FROM clinic_consult_threads t WHERE t.thread_id=%s AND t.branch_id=%s
          AND t.assigned_doctor_id IS NOT NULL AND {AVAILABLE_ENCOUNTER}
          AND t.account_id=%s AND t.status='DOCTOR_ACTIVE'""",
        (thread_id, settings().clinic_branch_id, patient_account),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "未找到可办理影像的就诊会话")
    return row


def _matching_asset(conn, thread_id, modality, kind, digest):
    return conn.execute(
        f"""SELECT {ITEM_COLUMNS} FROM clinic_image_assets a
        WHERE a.branch_id=%s AND a.thread_id=%s AND a.modality=%s AND a.uploader_role=%s AND a.digest=%s
          AND a.original_for_asset_id IS NULL""",
        (settings().clinic_branch_id, thread_id, modality, kind, digest),
    ).fetchone()


def _save_patient_thread_image(raw, mime_type, thread_id, modality, account_id):
    media = prepare_image(raw, mime_type)
    with transaction() as conn:
        thread = _patient_encounter(conn, thread_id, patient_account=account_id)
        existing = _matching_asset(conn, thread_id, modality, "PATIENT", media.digest)
        if existing:
            return fetch_asset(conn, existing["asset_id"], patient_account=account_id)
        inserted = conn.execute(
            """INSERT INTO clinic_image_assets
            (tenant_id,branch_id,thread_id,patient_uuid,uploader_role,uploader_id,modality,mime_type,
             width,height,byte_size,digest,source_digest,image_data,description,description_mode)
            VALUES(%s,%s,%s,%s,'PATIENT',%s,%s,'image/png',%s,%s,%s,%s,%s,%s,%s,'TECHNICAL')
            ON CONFLICT DO NOTHING RETURNING asset_id""",
            (
                thread["tenant_id"], thread["branch_id"], thread_id, thread["patient_uuid"],
                str(account_id), modality, media.width, media.height, len(media.data),
                media.digest, media.source_digest, media.data, media.description,
            ),
        ).fetchone()
        if not inserted:
            inserted = _matching_asset(conn, thread_id, modality, "PATIENT", media.digest)
            return fetch_asset(conn, inserted["asset_id"], patient_account=account_id)
        item = fetch_asset(conn, inserted["asset_id"], patient_account=account_id)
        audit(conn, item, "PATIENT", account_id, "IMAGE_UPLOADED", {"saved_by": "clinic_bff", "description_mode": "TECHNICAL"})
        return item


def _save_external(raw, mime, encounter_id, modality, account):
    media = prepare_image(raw, mime)
    with transaction() as conn:
        visit = owned_visit(conn, encounter_id, account, lock=True)
        if visit["status"] not in ("WAITING", "ACTIVE"):
            raise HTTPException(409, "当前就诊状态不支持补充上传资料")
        existing = conn.execute(
            "SELECT asset_id FROM clinic_image_assets WHERE encounter_id=%s AND order_id IS NULL AND modality=%s AND digest=%s",
            (encounter_id, modality, media.digest),
        ).fetchone()
        if existing:
            return fetch_asset(conn, existing["asset_id"], patient_account=account["account_id"])
        result = conn.execute(
            """INSERT INTO clinic_image_assets(tenant_id,branch_id,encounter_id,patient_uuid,
            uploader_role,uploader_id,modality,mime_type,width,height,byte_size,digest,source_digest,image_data,
            description,description_mode) VALUES(%s,%s,%s,%s,'PATIENT',%s,%s,'image/png',%s,%s,%s,%s,%s,%s,%s,'TECHNICAL')
            RETURNING asset_id""",
            (
                visit["tenant_id"], visit["branch_id"], encounter_id, visit["patient_uuid"],
                str(account["account_id"]), modality, media.width, media.height, len(media.data),
                media.digest, media.source_digest, media.data, "患者提供的外院资料。" + media.description,
            ),
        ).fetchone()
        item = fetch_asset(conn, result["asset_id"], patient_account=account["account_id"])
        audit(conn, item, "PATIENT", account["account_id"], "EXTERNAL_IMAGE_SAVED", {"saved_by": "clinic_bff"})
        add_event(conn, visit, "EXTERNAL_IMAGE_SAVED", "PATIENT", account["account_id"], {"asset_id": str(item["asset_id"])})
        return item


def _refresh_order_task(conn, order_id):
    rows = conn.execute("SELECT status,quality_status,original_for_asset_id FROM clinic_image_assets WHERE order_id=%s", (order_id,)).fetchall()
    pending = [row for row in rows if row["status"] == "PENDING_REVIEW"]
    if any(row["status"] == "REJECTED" for row in rows) or any(
        not row["original_for_asset_id"] and row["quality_status"] in BLOCKED_IMAGE_QUALITY for row in pending
    ):
        status = "AWAITING_ORIGINAL"
    elif any(row["status"] == "RETAKE_REQUIRED" for row in rows):
        status = "RETAKE_AUTHORIZED"
    else:
        status = "RETURNED"
        if not pending and any(row["status"] in ("REVIEWED", "RELEASED", "REVOKED") for row in rows):
            conn.execute("UPDATE clinic_imaging_orders SET status='COMPLETED' WHERE order_id=%s AND status='ISSUED'", (order_id,))
    conn.execute("UPDATE clinic_imaging_tasks SET status=%s,updated_at=now() WHERE order_id=%s", (status, order_id))


def _validate_order_review(conn, image, principal, new_status, description):
    order = conn.execute("SELECT status FROM clinic_imaging_orders WHERE order_id=%s FOR UPDATE", (image["order_id"],)).fetchone()
    if order["status"] == "CANCELLED" and new_status != "REVOKED":
        raise HTTPException(409, "检查单已经取消")
    if principal["role"] == "DOCTOR" and new_status == "RELEASED":
        allowed = conn.execute(
            """SELECT 1 FROM clinic_image_assets a
            JOIN clinic_imaging_tasks t USING(tenant_id,branch_id,order_id)
            JOIN clinic_demo_patients p USING(patient_uuid)
            WHERE a.asset_id=%s AND a.uploader_id='IMAGING_AI_AGENT'
              AND a.description_mode='SYNTHETIC_VISION' AND a.quality_status='CLEAR'
              AND t.assigned_staff_id='IMAGING_AI_AGENT'
              AND ((a.width=2560 AND a.height=1160 AND a.modality='PANORAMIC')
                OR (a.width=1200 AND a.height=1500 AND a.modality='PERIAPICAL'))""",
            (image["asset_id"],),
        ).fetchone()
        if not allowed:
            raise HTTPException(403, "仅可发送本次门诊生成的影像")
    if image["status"] == new_status:
        return
    if new_status == "RELEASED" and order["status"] != "COMPLETED":
        raise HTTPException(409, "请完成该检查单的所有阅片后再发送")


class ReviewNote(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    note: str = Field(min_length=1, max_length=600)
    confirmed_original: bool = False


class Review(ReviewNote):
    description: str | None = Field(default=None, min_length=1, max_length=1200)


def _change_status(asset_id, principal, from_status, to_status, audit_action, *, note=None, description=None):
    role, staff_id = principal["role"], principal["staff_id"]
    with transaction() as conn:
        scoped = fetch_asset(conn, asset_id, doctor_id=staff_id)
        if scoped["order_id"]:
            conn.execute("SELECT 1 FROM clinic_imaging_orders WHERE order_id=%s FOR UPDATE", (scoped["order_id"],))
        current = fetch_asset(conn, asset_id, doctor_id=staff_id, lock=True)
        if to_status == "RELEASED" and not current["order_id"]:
            raise HTTPException(403, "仅可发送本次门诊生成的影像")
        if current["order_id"]:
            _validate_order_review(conn, current, principal, to_status, description)
        if current["status"] == to_status:
            return current
        if current["status"] != from_status:
            raise HTTPException(409, "当前影像状态无法执行该操作")
        if to_status in {"REVIEWED", "REJECTED"}:
            approved_desc = (description or current["description"]) if to_status == "REVIEWED" else None
            conn.execute(
                """UPDATE clinic_image_assets SET status=%s,review_note=%s,reviewed_by=%s,
                reviewed_at=clock_timestamp(),approved_description=%s WHERE asset_id=%s""",
                (to_status, note, staff_id, approved_desc, asset_id),
            )
        elif to_status == "RELEASED":
            conn.execute(
                "UPDATE clinic_image_assets SET status='RELEASED',released_by=%s,released_at=clock_timestamp() WHERE asset_id=%s",
                (staff_id, asset_id),
            )
        audit(conn, current, role, staff_id, audit_action)
        if current["order_id"]:
            if to_status in ("REVIEWED", "REJECTED"):
                _refresh_order_task(conn, current["order_id"])
            ev = {"REVIEWED": "IMAGING_REVIEWED", "RELEASED": "IMAGING_PUBLISHED", "REJECTED": "IMAGING_RETURNED_TO_TECH"}.get(to_status)
            if ev:
                add_event(conn, visit_row(conn, current["encounter_id"]), ev, role, staff_id,
                          {"order_id": str(current["order_id"]), "asset_id": str(current["asset_id"])})
        return fetch_asset(conn, asset_id, doctor_id=staff_id)


@router.get("/api/imaging/items/{asset_id}/file")
def staff_file(asset_id: UUID, principal=Depends(imaging_actor), projection: bool = False):
    with transaction() as conn:
        item = fetch_asset(conn, asset_id, doctor_id=principal["staff_id"], file=True)
        legacy = None
        if projection and item["width"] == 1280 and item["description_mode"] == "SYNTHETIC_VISION":
            legacy = conn.execute(
                """SELECT o.region FROM clinic_image_assets a JOIN clinic_imaging_orders o
                USING(tenant_id,branch_id,order_id) WHERE a.asset_id=%s AND a.uploader_id='IMAGING_AI_AGENT'
                AND a.modality IN ('PANORAMIC','PERIAPICAL')""",
                (asset_id,),
            ).fetchone()
        audit(conn, item, principal["role"], principal["staff_id"], "IMAGE_FILE_READ")
    if legacy:
        from .encounters.imaging_agent import legacy_preview

        item["image_data"] = legacy_preview(item["modality"], legacy["region"], item["description"])
    return image_response(item)


@router.post("/api/imaging/items/{asset_id}/review")
def review(asset_id: UUID, body: Review, principal=Depends(imaging_actor)):
    return _change_status(asset_id, principal, "PENDING_REVIEW", "REVIEWED", "IMAGE_REVIEWED", note=body.note, description=body.description)


@router.post("/api/imaging/items/{asset_id}/reject")
def reject(asset_id: UUID, body: ReviewNote, principal=Depends(imaging_actor)):
    return _change_status(asset_id, principal, "PENDING_REVIEW", "REJECTED", "IMAGE_REJECTED", note=body.note)


@router.post("/api/imaging/items/{asset_id}/release-simulation")
def release_simulation(asset_id: UUID, request: Request, principal=Depends(imaging_actor)):
    if not local_patient_demo(request):
        raise HTTPException(404, "仅限本地环境")
    return _change_status(asset_id, principal, "REVIEWED", "RELEASED", "IMAGE_RELEASED")


@router.post("/api/clinic/encounters/{encounter_id}/external-images", status_code=201)
async def external_upload(encounter_id: UUID, request: Request, modality: Modality = "OTHER", account=Depends(patient)):
    return await run_in_threadpool(_save_external, await receive_image(request), request.headers.get("content-type", ""), encounter_id, modality, account)


@router.get("/api/clinic/imaging/encounters")
def patient_encounters(row=Depends(patient)):
    with transaction() as conn:
        return conn.execute(
            f"""SELECT t.thread_id,'档案 '||right(t.patient_uuid::text,8) AS patient_ref,
            t.status,t.last_message_at AS updated_at FROM clinic_consult_threads t
            WHERE t.branch_id=%s AND {AVAILABLE_ENCOUNTER} AND t.assigned_doctor_id IS NOT NULL
              AND t.account_id=%s AND t.status='DOCTOR_ACTIVE'
            ORDER BY t.last_message_at DESC LIMIT 100""",
            (settings().clinic_branch_id, row["account_id"]),
        ).fetchall()


@router.get("/api/clinic/imaging")
def patient_items(row=Depends(patient)):
    with transaction() as conn:
        items = conn.execute(
            f"""SELECT {ITEM_COLUMNS},
            (a.uploader_id='IMAGING_AI_AGENT' AND a.description_mode='SYNTHETIC_VISION') AS simulated
            {ITEM_FROM} WHERE a.branch_id=%s AND {ITEM_ACCOUNT}=%s
            AND {ITEM_ACCESS} AND (a.order_id IS NULL OR io.status='COMPLETED') AND (a.status='RELEASED' OR (a.uploader_role='PATIENT' AND
            a.uploader_id={ITEM_ACCOUNT}::text AND a.status<>'REVOKED')) ORDER BY a.created_at DESC LIMIT 100""",
            (settings().clinic_branch_id, row["account_id"]),
        ).fetchall()
    for item in items:
        if item["status"] != "RELEASED":
            item["review_note"] = None
    return items


@router.post("/api/clinic/imaging", status_code=201)
async def patient_upload(request: Request, thread_id: UUID, modality: Modality = "PHOTO", row=Depends(patient)):
    return await run_in_threadpool(_save_patient_thread_image, await receive_image(request), request.headers.get("content-type", ""), thread_id, modality, row["account_id"])


@router.get("/api/clinic/imaging/{asset_id}/file")
def patient_file(asset_id: UUID, row=Depends(patient)):
    with transaction() as conn:
        item = fetch_asset(conn, asset_id, patient_account=row["account_id"], file=True)
        audit(conn, item, "PATIENT", row["account_id"], "IMAGE_FILE_READ")
    return image_response(item)
