import json
import time
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from ..appointments.appointment_api import PROCEDURE_LABELS
from ..auth.doctor_bridge import bridge_state, doctor, staff_mcp_resource, staff_mcp_tool
from ..auth.patient_auth_api import _resolve_local_patient_name
from ..config import settings
from ..config import transaction
from ..hub_client import display_text
from .thread_service import append,get_thread,messages
from .thread_service import enqueue_feedback, has_clinical_context, redact_for_feedback

router=APIRouter(prefix="/api/doctor")


def queue(principal):
    with transaction() as conn:
        items = conn.execute("""SELECT t.thread_id,t.patient_uuid,t.status,t.priority,t.handoff_reason,t.last_message_at,
            CASE WHEN t.patient_uuid IS NULL THEN '新客访客' ELSE '已建档患者 · ' || right(t.patient_uuid::text,4) END AS patient_label,
            m.content AS last_message_preview
            FROM clinic_consult_threads t LEFT JOIN LATERAL (
                SELECT left(content,180) AS content FROM clinic_consult_messages
                WHERE thread_id=t.thread_id AND sender_type='PATIENT' ORDER BY created_at DESC,message_id DESC LIMIT 1
            ) m ON true
            WHERE t.branch_id=%s AND (
                (t.status='HANDOFF_REQUESTED' AND (t.assigned_doctor_id IS NULL OR t.assigned_doctor_id=%s))
                OR (t.assigned_doctor_id=%s AND (t.status='DOCTOR_ACTIVE' OR (t.status='RESOLVED' AND t.last_message_at>=current_date)))
            )
            ORDER BY (t.priority='HIGH_RISK') DESC,t.last_message_at""",(settings().clinic_branch_id,str(principal["staff_id"]),str(principal["staff_id"]))).fetchall()
    for item in items:
        if item.get('patient_uuid'):
            real_name = _resolve_local_patient_name(str(item['patient_uuid']))
            if real_name:
                item['patient_label'] = f"{real_name} · {str(item['patient_uuid'])[-4:]}"
        cleaned = display_text(redact_for_feedback(item['last_message_preview'] or ''))
        item['last_message_preview'] = ' '.join(cleaned.split())[:40]
    return items


@router.get("/workspace")
def workspace(principal=Depends(doctor)):
    """按档案归组，保留每个会话与就诊单的独立状态。未绑定档案的访客互不合并。"""
    from ..encounters.encounter_api import visit_queue
    groups = {}
    for thread in queue(principal):
        key = str(thread['patient_uuid'] or thread['thread_id'])
        row = groups.setdefault(key, dict(key=key, label=thread['patient_label'], threads=[], visits=[]))
        row['threads'].append(thread)
    for visit in visit_queue(principal, workspace=True):
        key = str(visit.pop('patient_uuid'))
        row = groups.setdefault(key, dict(key=key, label=visit['patient_ref'], threads=[], visits=[]))
        row['visits'].append(visit)
    return list(groups.values())


@router.get("/threads")
def inbox(principal=Depends(doctor)):
    return queue(principal)


@router.get("/events")
def events(request:Request,principal=Depends(doctor)):
    def stream():
        previous=None
        for _ in range(20):
            try:
                payload=json.dumps(queue(doctor(request)),default=str,ensure_ascii=False)
            except HTTPException:
                yield "event: expired\ndata: {}\n\n"
                return
            if payload!=previous:
                yield "data: "+payload+"\n\n"
                previous=payload
            else:
                yield ": 等待更新\n\n"
            time.sleep(2)
    return StreamingResponse(stream(),media_type="text/event-stream",headers={"X-Accel-Buffering":"no"})


def assigned(conn,thread_id,principal,locked=False):
    thread=get_thread(conn,thread_id,lock=locked)
    if thread["assigned_doctor_id"]!=str(principal["staff_id"]):
        raise HTTPException(403,"请先接诊")
    if locked and thread["status"]!="DOCTOR_ACTIVE":
        raise HTTPException(409,"咨询已经结束")
    return thread


@router.post("/threads/{thread_id}/claim")
def claim(thread_id:UUID,principal=Depends(doctor)):
    with transaction() as conn:
        thread=get_thread(conn,thread_id,lock=True)
        if thread["status"]!="HANDOFF_REQUESTED":
            raise HTTPException(409,"该咨询已被接诊或结案")
        if thread["assigned_doctor_id"] and thread["assigned_doctor_id"]!=str(principal["staff_id"]):
            raise HTTPException(403,"该预约咨询已指派给其他主治医师，当前账号无权认领")
        conn.execute("UPDATE clinic_consult_threads SET status='DOCTOR_ACTIVE',assigned_doctor_id=%s WHERE thread_id=%s",
                     (str(principal["staff_id"]),thread_id))
        append(conn,thread,"SYSTEM",principal["staff_id"],"执业医师 "+principal["display_name"]+" 已接诊")
    return {"status":"DOCTOR_ACTIVE"}


@router.post("/threads/{thread_id}/encounter")
def to_encounter(thread_id: UUID, request: Request, principal=Depends(doctor)):
    """本地演示转诊。锁定会话，复用本人有效门诊，重复提交返回同一结果。"""
    from ..auth.patient_session import local_patient_demo
    from ..encounters.patient_billing import authorize
    from ..encounters.encounter_api import add_event, patient_visit
    if not local_patient_demo(request):
        raise HTTPException(404, "只允许本地演示转入门诊")
    actor = str(principal["staff_id"])
    with transaction() as conn:
        t = assigned(conn, thread_id, principal, True)
        if not t['patient_uuid']:
            raise HTTPException(409, '请先让患者完成本人建档')
        authorize(conn, t, t['patient_uuid'])
        args = (t['tenant_id'], t['branch_id'], t['patient_uuid'])
        previous = conn.execute("""
            SELECT e.* FROM clinic_encounters e
            WHERE e.tenant_id=%s AND e.branch_id=%s AND e.patient_uuid=%s
              AND (e.source_thread_id=%s OR EXISTS (
                SELECT 1 FROM clinic_encounter_events ev WHERE ev.encounter_id=e.encounter_id
                AND ev.kind='CONSULT_LINKED' AND ev.payload->>'thread_id'=%s))
            LIMIT 1 FOR UPDATE""", (*args, thread_id, str(thread_id))).fetchone()
        if previous:
            if previous['account_id'] != t['account_id'] or previous['assigned_doctor_id'] != actor:
                raise HTTPException(409, '该会话已关联其他就诊')
            if previous['status'] != 'ACTIVE':
                raise HTTPException(409, '关联门诊已结束，请发起新的就诊')
            return patient_visit(previous)
        result = conn.execute("""
            INSERT INTO clinic_encounters(tenant_id,branch_id,patient_uuid,account_id,source_thread_id,
                status,intake,assigned_doctor_id,arrived_at,arrival_source)
            VALUES (%s,%s,%s,%s,%s,'ACTIVE',%s,%s,now(),'ON_SITE')
            ON CONFLICT (tenant_id,branch_id,patient_uuid)
                WHERE status IN ('WAITING_VERIFICATION','WAITING','ACTIVE')
            DO NOTHING RETURNING *""", (*args, t['account_id'],thread_id,
            '线上转入 · '+(t['handoff_reason'] or '医生接诊'), actor)).fetchone()
        started = bool(result)
        if not result:
            result = conn.execute("""SELECT * FROM clinic_encounters
                WHERE tenant_id=%s AND branch_id=%s AND patient_uuid=%s
                AND status IN ('WAITING_VERIFICATION','WAITING','ACTIVE') FOR UPDATE""",args).fetchone()
            if not result or result['account_id'] != t['account_id'] or result['assigned_doctor_id'] not in (None,actor):
                raise HTTPException(409,'患者已有其他门诊，请核对当前主治医生')
            if result['status']=='WAITING_VERIFICATION':
                raise HTTPException(409,'请先完成门诊身份核对')
            if result['status']=='WAITING':
                result = conn.execute("""UPDATE clinic_encounters SET status='ACTIVE',assigned_doctor_id=%s,
                    arrived_at=COALESCE(arrived_at,now()),arrival_source=COALESCE(arrival_source,'ON_SITE')
                    WHERE encounter_id=%s RETURNING *""",(actor,result['encounter_id'])).fetchone()
                started = True
        if started:
            add_event(conn,result,'ENCOUNTER_STARTED','DOCTOR',actor,{'arrival_source':result['arrival_source']})
        add_event(conn,result,'CONSULT_LINKED','DOCTOR',actor,{'thread_id':str(thread_id)})
        append(conn,t,'SYSTEM',actor,'主治医生已接诊，请在「就诊」查看检查和治疗方案。')
        return patient_visit(result)


@router.get("/threads/{thread_id}")
def detail(thread_id:UUID,principal=Depends(doctor)):
    with transaction() as conn:
        thread=assigned(conn,thread_id,principal)
        drafts=conn.execute("""SELECT p.target_ref AS draft_id,p.created_at,p.detail->>'procedure_type' AS procedure_type,
            p.detail->>'appointment_date' AS appointment_date,p.detail->>'start_time' AS start_time,
            p.detail->>'doctor_id' AS doctor_id,coalesce(nullif(p.detail->>'doctor_name',''),p.detail->>'doctor_id') AS doctor_name
            FROM clinic_platform_audit_log p
            WHERE p.action='APPOINTMENT_PENDING' AND p.detail->>'patient_uuid'=%s AND p.detail->>'branch_id'=%s
            AND NOT EXISTS(SELECT FROM clinic_platform_audit_log r WHERE r.target_ref=p.target_ref
            AND r.action IN ('APPOINTMENT_APPROVED','APPOINTMENT_REJECTED','APPOINTMENT_COMPLETED','APPOINTMENT_CANCELLED'))
            ORDER BY p.created_at DESC,p.audit_id DESC""",
            (str(thread["patient_uuid"]),thread["branch_id"])).fetchall()
        for draft in drafts:
            procedure = draft["procedure_type"] or "预约项目"
            draft["title"] = PROCEDURE_LABELS.get(procedure, procedure)
        return {"messages":messages(conn,thread_id),"patient_uuid":thread["patient_uuid"],"drafts":drafts,"status":thread["status"]}


class Message(BaseModel):
    message:str=Field(min_length=1,max_length=2000)


@router.post("/threads/{thread_id}/reply")
def reply(thread_id:UUID,body:Message,principal=Depends(doctor)):
    with transaction() as conn:
        thread=assigned(conn,thread_id,principal,True)
        append(conn,thread,"REAL_DOCTOR",principal["staff_id"],body.message)
    return {"message":"已发送执业医师回复"}


@router.get("/patients/{patient_uuid}")
def profile(patient_uuid:UUID,request:Request,principal=Depends(doctor)):
    with transaction() as conn:
        found=conn.execute("""SELECT 1 FROM clinic_consult_threads
            WHERE patient_uuid=%s AND branch_id=%s
              AND ((status='HANDOFF_REQUESTED' AND (assigned_doctor_id IS NULL OR assigned_doctor_id=%s))
                   OR (assigned_doctor_id=%s AND status IN ('DOCTOR_ACTIVE','RESOLVED')))
            LIMIT 1""",(patient_uuid,settings().clinic_branch_id,str(principal["staff_id"]),str(principal["staff_id"]))).fetchone()
        if not found:
            found = conn.execute("""SELECT 1 FROM clinic_encounters
                WHERE patient_uuid=%s AND branch_id=%s AND assigned_doctor_id=%s
                AND status IN ('ACTIVE','CLOSED') LIMIT 1""",
                (patient_uuid, settings().clinic_branch_id, str(principal["staff_id"]))).fetchone()
        if not found: raise HTTPException(403,"仅待接诊或已接诊该患者的医生可查阅档案")
    try:
        return staff_mcp_resource(bridge_state(request), f"dental-hub://patients/{patient_uuid}/memory?view=detail")
    except HTTPException as exc:
        if exc.status_code == 404:
            raise HTTPException(404, "该历史会话关联的中台患者档案已归档或不存在") from exc
        raise


@router.get("/patients/{patient_uuid}/dental-twin")
def patient_dental_twin_for_chat(patient_uuid:UUID,request:Request,principal=Depends(doctor)):
    """医生在线跟患者聊天时，可直接实时通过标准 MCP Resource 调取该患者数据中台的 3D 32 颗 FDI 牙位数字孪生。"""
    with transaction() as conn:
        found=conn.execute("""SELECT 1 FROM clinic_consult_threads
            WHERE patient_uuid=%s AND branch_id=%s
              AND ((status='HANDOFF_REQUESTED' AND (assigned_doctor_id IS NULL OR assigned_doctor_id=%s))
                   OR (assigned_doctor_id=%s AND status IN ('DOCTOR_ACTIVE','RESOLVED')))
            LIMIT 1""",(patient_uuid,settings().clinic_branch_id,str(principal["staff_id"]),str(principal["staff_id"]))).fetchone()
        if not found: raise HTTPException(403,"仅待接诊或已接诊该患者的医生可查阅 3D 牙位")
    try:
        data = staff_mcp_resource(bridge_state(request), f"dental-hub://patients/{patient_uuid}/dental-twin?view=clinical")
        return data.get("dental_twin")
    except HTTPException as exc:
        if exc.status_code == 404:
            return None
        raise


@router.post("/threads/{thread_id}/ai-assist")
def assist(thread_id:UUID,body:Message,request:Request,principal=Depends(doctor)):
    with transaction() as conn:
        thread=assigned(conn,thread_id,principal,True)
    turn = staff_mcp_tool(
        bridge_state(request),
        "run_clinical_agent_turn",
        {
            "role": "DOCTOR",
            "auto_feedback": False,
            "session_id": "assist_" + thread_id.hex,
            "patient_uuid": str(thread["patient_uuid"] or ""),
            "message": body.message,
        },
    )
    return {"draft": turn["reply"], "trace_id": turn["trace_id"]}


class Review(BaseModel):
    decision: str=Field(pattern=r"^(APPROVED|REJECTED)$")
    thread_id:UUID


@router.post("/drafts/{draft_id}/review")
def review(draft_id:UUID,body:Review,request:Request,principal=Depends(doctor)):
    with transaction() as conn:
        thread=assigned(conn,body.thread_id,principal,True)
        draft=conn.execute("""SELECT detail FROM clinic_platform_audit_log WHERE action='APPOINTMENT_PENDING' AND
            target_ref=%s AND detail->>'patient_uuid'=%s AND detail->>'branch_id'=%s""",
            (str(draft_id),str(thread["patient_uuid"]),thread["branch_id"])).fetchone()
        if not draft: raise HTTPException(404,"未找到此患者的预约草稿")
        staff_mcp_tool(
            bridge_state(request),
            "review_action_draft",
            {"draft_id": str(draft_id), "decision": body.decision},
        )
        conn.execute("""INSERT INTO clinic_platform_audit_log(tenant_id,actor_type,actor_id,action,target_ref,decision)
           VALUES(%s,'DOCTOR',%s,%s,%s,'ALLOW')""",(thread["tenant_id"],str(principal["staff_id"]),
           "APPOINTMENT_"+body.decision,str(draft_id)))
        detail = draft["detail"]
        procedure = detail.get("procedure_type") or "预约项目"
        date_and_time = " ".join(filter(None, (detail.get("appointment_date"), detail.get("start_time"))))
        booking_label = " · ".join(filter(None, (PROCEDURE_LABELS.get(procedure, procedure),
                                                detail.get("doctor_name") or detail.get("doctor_id"), date_and_time)))
        decision_label = "预约草稿审批通过，待院内确认" if body.decision == "APPROVED" else "预约申请已驳回"
        append(conn, thread, "SYSTEM", principal["staff_id"], f"{decision_label}：{booking_label}")
    return {"message":"已处理"}


@router.post("/threads/{thread_id}/resolve")
def resolve(thread_id:UUID,principal=Depends(doctor)):
    actor = principal["staff_id"]
    pending = []
    with transaction() as conn:
        thread=assigned(conn,thread_id,principal,True)
        if thread["patient_uuid"]:
            rows=conn.execute("""SELECT m.message_id,m.sender_type,m.content FROM clinic_consult_messages m
                WHERE m.thread_id=%s AND m.sender_type IN ('PATIENT','REAL_DOCTOR')
                  AND NOT EXISTS(SELECT 1 FROM clinic_feedback_jobs j
                      WHERE j.tenant_id=m.tenant_id AND j.actor_type='SYSTEM'
                        AND j.event_id=m.message_id)
                ORDER BY m.created_at,m.message_id""",(thread_id,)).fetchall()
            pending = [item['message_id'] for item in rows
                       if item["sender_type"] == "REAL_DOCTOR" or has_clinical_context(item["content"])]
        conn.execute("UPDATE clinic_consult_threads SET status='RESOLVED' WHERE thread_id=%s",(thread_id,))
        append(conn,thread,"SYSTEM",actor,"本次接诊已结束")
        if pending:
            enqueue_feedback(conn, thread, 'DOCTOR', actor, pending, event_id=thread_id)
    return {"status":"RESOLVED", "feedback_status": "PENDING" if pending else "NOT_REQUIRED"}
