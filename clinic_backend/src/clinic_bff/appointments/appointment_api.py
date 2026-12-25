from uuid import UUID
from datetime import date
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from psycopg.errors import ForeignKeyViolation
from psycopg.types.json import Jsonb
from ..auth.patient_session import patient
from ..config import settings
from ..consult.thread_service import enqueue_feedback
from ..consult.thread_service import append, handoff
from ..config import transaction
from ..hub_client import hub, tool
from ..pilot.pilot_api import check_consultation, get_snapshot, load_drafts, schedule_was_used, store_pilot_observation
from ..pilot.pilot_api import match_draft
from ..profile.profile_link_api import verified_link

router=APIRouter(prefix="/api/clinic")

PROCEDURE_LABELS = {
    "PROC_EXAM_COMPREHENSIVE": "口腔检查",
    "PROC_PREV_PROPHYLAXIS": "洁牙",
    "PROC_PERIO_SRP": "龈下刮治",
    "PROC_EXTRACTION": "拔牙",
    "PROC_EXTRACTION_IMPACTED": "拔智齿",
    "PROC_ROOT_CANAL": "根管治疗",
    "PROC_CROWN": "全瓷冠",
    "PROC_FILLING": "补牙",
    "PROC_IMPLANT_STAGE1": "种植一期",
    "PROC_IMPLANT_IMMEDIATE": "即刻种植",
    "PROC_IMPLANT_STAGE2": "种植二期",
    "PROC_IMPLANT_CROWN": "种植戴冠",
    "PROC_SUTURE_REMOVAL": "术后拆线",
    "PROC_ORTHO_ALIGNER_START": "隐形正畸开启",
    "PROC_ORTHO_FOLLOWUP": "正畸复诊",
    "PROC_PED_EARLY_ORTHO": "儿童早矫",
}


SCHEDULE_DOCTOR_TO_EMPLOYEE_NO = {
    "DOC_IMP_01": "DOC-0016",
    "DOC_IMP_02": "DOC-0019",
    "DOC_GEN_01": "DOC-0017",
    "DOC_ORT_01": "DOC-0020",
}


def _resolve_doctor_staff_id(doctor_id: str | None, doctor_name: str | None) -> str | None:
    """将排班主治医师编号或姓名解析为中台院内员工 staff_id，用于预约后严格隔离归属到对应主治医生。"""
    target_emp = SCHEDULE_DOCTOR_TO_EMPLOYEE_NO.get((doctor_id or "").strip().upper())
    clean_name = (doctor_name or "").strip()
    if not target_emp and not clean_name:
        return None
    try:
        cfg = settings()
        with hub() as client:
            res = client.get(
                "/auth/staff/demo-accounts",
                params={"scope": "clinic", "tenant_id": cfg.clinic_tenant_id},
                timeout=3,
            )
            if not res.is_success:
                return None
            items = res.json().get("items") or []
    except Exception:
        return None

    for item in items:
        if item.get("role") != "DOCTOR":
            continue
        if target_emp and str(item.get("employee_no") or "").upper() == target_emp:
            return str(item["staff_id"])
    if clean_name:
        for item in items:
            if item.get("role") != "DOCTOR":
                continue
            disp = str(item.get("display_name") or "")
            if disp.startswith(clean_name) or clean_name in disp:
                return str(item["staff_id"])
    return None


class Booking(BaseModel):
    patient_uuid: UUID|None=None
    consult_thread_id: UUID|None=None
    procedure_type: str=Field(min_length=1,max_length=64)
    patient_reported_note: str=Field(default="",max_length=500)
    doctor_id: str|None=Field(default=None,min_length=1,max_length=64)
    doctor_name: str|None=Field(default=None,max_length=64)
    requested_date: date|None=None
    requested_start_time: str|None=Field(default=None,pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")


@router.get("/catalog/pricing")
def pricing(keyword: str=Query(default="",max_length=100),row=Depends(patient)):
    items=tool("query_verified_pricing_and_inventory",{"keyword":keyword,"limit":30})["data"]["items"]
    return [{k:i.get(k) for k in ("item_name","item_code","standard_price","effective_price","available_stock")} for i in items]


def parameters(body,row):
    link=verified_link(row["account_id"],body.patient_uuid)
    # 提交以医生编号为准，显示姓名由中台排班校验产生。
    return {**body.model_dump(exclude={"doctor_name","consult_thread_id"},exclude_none=True,mode="json"),
            "patient_uuid":str(link["patient_uuid"])}


def require_current_pilot_schedule():
    if settings().clinic_pilot_his_db_path is not None and get_snapshot().status != 'FRESH':
        raise HTTPException(503,'院内排班暂不可核验，请联系诊所或稍后重试')


@router.post("/appointments/validate")
def validate(body:Booking,row=Depends(patient)):
    args = parameters(body,row)
    thread_id = body.consult_thread_id
    if thread_id:
        with transaction() as conn:
            check_consultation(conn,thread_id,row['account_id'],args['patient_uuid'],lock=True)
            store_pilot_observation(conn,row,thread_id,'PILOT_APPOINTMENT_INTENT',{})
    require_current_pilot_schedule()
    data=tool("query_schedule_and_validate_booking",args)["data"]
    if thread_id:
        slots = [[item['doctor_id'],item['date'],item['start_time']] for item in data['recommended_slots']]
        if body.doctor_id and body.requested_date and body.requested_start_time and data['is_bookable']:
            slots.append([body.doctor_id,body.requested_date.isoformat(),body.requested_start_time])
        with transaction() as conn:
            check_consultation(conn,thread_id,row['account_id'],args['patient_uuid'],lock=True)
            store_pilot_observation(conn,row,thread_id,'PILOT_SCHEDULE_EVIDENCE',
                                    {'procedure_type':data.get('normalized_procedure_type') or body.procedure_type,
                                     'slots':slots})
    return {k:data[k] for k in ("is_bookable","blocking_reasons","warnings","recommended_slots")}


@router.post("/appointments")
def book(body:Booking,row=Depends(patient)):
    args=parameters(body,row)
    if not all((body.doctor_id,body.requested_date,body.requested_start_time)):
        raise HTTPException(422,"请先选择推荐的医生和时段")
    thread_id = body.consult_thread_id
    if thread_id:
        with transaction() as conn:
            check_consultation(conn,thread_id,row['account_id'],args['patient_uuid'])
    require_current_pilot_schedule()
    args["appointment_date"]=args.pop("requested_date")
    args["start_time"]=args.pop("requested_start_time")
    draft=tool("create_appointment_draft",args)["data"]
    if not draft.get("draft_created"):
        reasons = "、".join(x["message"] for x in draft.get("blocking_reasons", []))
        raise HTTPException(409, reasons or draft.get("message") or "时段已变化，请重新选择")
    payload = draft.get("payload") or {}
    detail = {key: payload.get(key) or args[key]
              for key in ("doctor_id", "appointment_date", "start_time", "procedure_type")}
    detail.update(doctor_name=payload.get("doctor_name") or detail["doctor_id"],
                  patient_uuid=args["patient_uuid"], branch_id=settings().clinic_branch_id)
    target_doctor_staff_id = _resolve_doctor_staff_id(detail.get("doctor_id"), detail.get("doctor_name"))
    with transaction() as conn:
        # 预约完成后第一时间自动同步患者档案与预约信息给 AI 客服 -> AI 客服自动派单给执业医师 -> 同步触发中台清洗
        active_thread = None
        if thread_id:
            active_thread = conn.execute(
                "SELECT * FROM clinic_consult_threads WHERE thread_id=%s AND account_id=%s FOR UPDATE",
                (thread_id, row["account_id"]),
            ).fetchone()
        if active_thread is None:
            active_thread = conn.execute(
                """SELECT * FROM clinic_consult_threads
                   WHERE account_id=%s AND branch_id=%s
                     AND (patient_uuid=%s OR patient_uuid IS NULL)
                     AND status IN ('AI_ACTIVE','HANDOFF_REQUESTED','DOCTOR_ACTIVE')
                   ORDER BY (patient_uuid=%s) DESC, last_message_at DESC LIMIT 1 FOR UPDATE""",
                (row["account_id"], settings().clinic_branch_id, args["patient_uuid"], args["patient_uuid"]),
            ).fetchone()
        if active_thread is None:
            active_thread = conn.execute(
                """INSERT INTO clinic_consult_threads(tenant_id,branch_id,account_id,patient_uuid,status)
                   VALUES(%s,%s,%s,%s,'AI_ACTIVE') RETURNING *""",
                (row["tenant_id"], settings().clinic_branch_id, row["account_id"], args["patient_uuid"]),
            ).fetchone()
        elif not active_thread["patient_uuid"]:
            conn.execute(
                "UPDATE clinic_consult_threads SET patient_uuid=%s WHERE thread_id=%s",
                (args["patient_uuid"], active_thread["thread_id"]),
            )
            active_thread = dict(active_thread, patient_uuid=args["patient_uuid"])
        thread_id = active_thread["thread_id"]
        if thread_id:
            detail.update(consult_thread_id=str(thread_id),pilot_schedule_used=schedule_was_used(conn,thread_id,detail))
        conn.execute("""INSERT INTO clinic_platform_audit_log(tenant_id,actor_type,actor_id,action,target_ref,decision,detail)
            VALUES(%s,'PATIENT',%s,'APPOINTMENT_PENDING',%s,'ALLOW',%s)""",(row["tenant_id"],str(row["account_id"]),
            draft["draft_id"],Jsonb(detail)))


        proc_label = PROCEDURE_LABELS.get(detail["procedure_type"], detail["procedure_type"])
        note_clean = (body.patient_reported_note or "").strip()
        summary_text = f"患者已完成线上预约：{proc_label} · {detail['doctor_name']} · {detail['appointment_date']} {detail['start_time']}"
        if note_clean:
            summary_text += f"；患者预约自述：{note_clean}"
            note_msg_id = append(conn, active_thread, "PATIENT", row["account_id"], f"预约自述（{proc_label}）：{note_clean}")
            enqueue_feedback(conn, active_thread, "SYSTEM", "CLINIC_FRONT_DESK_AGENT", [note_msg_id], event_id=note_msg_id)
        append(
            conn,
            active_thread,
            "AI_CUSTOMER_SERVICE",
            "诊所智能客服",
            f"已收到您的预约申请（{proc_label} · {detail['doctor_name']} · {detail['appointment_date']} {detail['start_time']}）。AI 客服已第一时间将您的个人档案与预约信息同步推送给执业医师，并已同步提交数据中台自动清洗归档。",
            flags={"source": "BOOKING_AUTO_SYNC", "draft_id": str(draft["draft_id"])},
        )
        if active_thread["status"] == "AI_ACTIVE":
            handoff(conn, active_thread, f"患者已完成{proc_label}预约，AI 客服已自动将患者档案与预约信息同步给执业医师")
        if target_doctor_staff_id:
            conn.execute(
                """UPDATE clinic_consult_threads
                   SET assigned_doctor_id=%s
                   WHERE thread_id=%s AND status='HANDOFF_REQUESTED'""",
                (target_doctor_staff_id, active_thread["thread_id"]),
            )

        # 免签到直通：预约提交后若患者尚无进行中门诊，自动建立待接诊门诊记录并严格指派给所预约主治医师
        open_visit = conn.execute(
            """SELECT encounter_id, status, assigned_doctor_id FROM clinic_encounters
               WHERE branch_id=%s AND patient_uuid=%s AND status IN ('WAITING_VERIFICATION','WAITING','ACTIVE')
               LIMIT 1""",
            (settings().clinic_branch_id, args["patient_uuid"]),
        ).fetchone()
        if not open_visit:
            try:
                with conn.transaction():
                    conn.execute(
                        """INSERT INTO clinic_encounters(tenant_id,branch_id,patient_uuid,account_id,
                           source_thread_id,assigned_doctor_id,status,intake,arrival_source,arrived_at)
                           VALUES(%s,%s,%s,%s,%s,%s,'WAITING',%s,NULL,NULL)
                           ON CONFLICT (tenant_id, branch_id, patient_uuid)
                           WHERE status IN ('WAITING_VERIFICATION','WAITING','ACTIVE')
                           DO NOTHING""",
                        (
                            row["tenant_id"],
                            settings().clinic_branch_id,
                            args["patient_uuid"],
                            row["account_id"],
                            active_thread["thread_id"],
                            target_doctor_staff_id,
                            summary_text[:500],
                        ),
                    )
            except ForeignKeyViolation:
                # 仅在离线/未落 PMI 的测试患者场景安全跳过自动建诊，避免阻断预约主流程
                pass
        elif target_doctor_staff_id and open_visit["status"] in ("WAITING_VERIFICATION", "WAITING") and not open_visit["assigned_doctor_id"]:
            conn.execute(
                "UPDATE clinic_encounters SET assigned_doctor_id=%s WHERE encounter_id=%s",
                (target_doctor_staff_id, open_visit["encounter_id"]),
            )
    return {
        "draft_id": draft["draft_id"],
        "thread_id": str(active_thread["thread_id"]),
        "status": "PENDING",
        "label": "待医生确认（已由 AI 客服同步档案给医生）",
    }


@router.get("/appointments")
def mine(patient_uuid:UUID|None=None,row=Depends(patient)):
    link=verified_link(row["account_id"],patient_uuid)
    with transaction() as conn:
        rows = load_drafts(conn,settings().clinic_branch_id,patient_id=str(link['patient_uuid']))
    if rows:
        source = get_snapshot()
        for item in rows:
            external, _ = match_draft(source,item['draft_id'],str(link['patient_uuid']))
            item.update(external=external,external_source_status=source.status)
    return rows
