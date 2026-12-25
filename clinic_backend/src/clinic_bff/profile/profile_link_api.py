import hashlib
import secrets
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from ..auth.patient_session import patient
from ..auth.patient_session import phone_hash
from ..config import settings
from ..config import transaction
from ..hub_client import tool

router = APIRouter(prefix="/api/clinic/profile")


def digest(code):
    return hashlib.sha256(code.upper().encode()).hexdigest()


def issue_code(patient_uuid, confirmed_phone, staff_id):
    """供已核验身份的诊所人员签发，预留手机号由诊所独立核对。"""
    code = secrets.token_hex(6).upper()
    cfg = settings()
    with transaction() as conn:
        conn.execute("""INSERT INTO clinic_profile_link_codes
            (tenant_id,branch_id,patient_uuid,code_sha256,phone_sha256,issued_by) VALUES(%s,%s,%s,%s,%s,%s)""",
            (cfg.clinic_tenant_id,cfg.clinic_branch_id,patient_uuid,digest(code),phone_hash(confirmed_phone),staff_id))
    return code


def profiles(account):
    with transaction() as conn:
        return conn.execute("""SELECT link_id,patient_uuid,relation_type,expires_at FROM clinic_patient_profile_links
            WHERE account_id=%s AND branch_id=%s AND link_status='VERIFIED'
            AND (expires_at IS NULL OR expires_at>now()) ORDER BY relation_type DESC,verified_at""",
            (account,settings().clinic_branch_id)).fetchall()


def verified_link(account, patient_uuid=None):
    for link in profiles(account):
        if patient_uuid is None or str(link["patient_uuid"]) == str(patient_uuid):
            return link
    raise HTTPException(403, "请先关联本人档案或取得有效家庭授权")


class LinkCode(BaseModel):
    code: str = Field(pattern=r"^[A-Za-z0-9]{12}$")


class IntakeDetails(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    chief_complaint: str = Field(min_length=1,max_length=500)
    thread_id: UUID | None = None


class Intake(IntakeDetails):
    full_name: str = Field(min_length=1,max_length=64)
    phone: str = Field(pattern=r"^1[3-9][0-9]{9}$")


class GuestIntake(IntakeDetails):
    full_name: str = Field(min_length=1, max_length=64)
    contact_phone: str = Field(pattern=r"^1[3-9][0-9]{9}$")


@router.post("/intake")
def register(body:Intake,row=Depends(patient)):
    if phone_hash(body.phone) != row["phone_sha256"]:
        raise HTTPException(403,"请填写本人已验证的手机号")
    return bind_intake(row, body.thread_id, body.model_dump(exclude={"thread_id"}))


@router.post("/demo-intake")
def register_demo(body: GuestIntake, request: Request, row=Depends(patient)):
    if not request.state.demo_new:
        raise HTTPException(403, "此入口仅供无档案新客体验")
    return bind_intake(row, body.thread_id, {
        "synthetic_intake_id": str(row["account_id"]),
        "full_name": body.full_name,
        "chief_complaint": body.chief_complaint,
        "unverified_phone": body.contact_phone,
    }, demo=True)


def bind_intake(row, thread_id, data, *, demo=False):
    account = row["account_id"]
    branch = settings().clinic_branch_id
    with transaction() as conn:
        conn.execute("SELECT 1 FROM clinic_patient_accounts WHERE account_id=%s FOR UPDATE", (account,))
        existing = conn.execute("""SELECT patient_uuid FROM clinic_patient_profile_links WHERE account_id=%s AND branch_id=%s
            AND relation_type='SELF' AND link_status='VERIFIED' AND (expires_at IS NULL OR expires_at>now())""",
            (account, branch)).fetchone()
        if thread_id:
            thread = conn.execute("""SELECT patient_uuid FROM clinic_consult_threads WHERE thread_id=%s AND account_id=%s
                AND branch_id=%s AND status<>'RESOLVED' FOR UPDATE""", (thread_id, account, branch)).fetchone()
            if not thread:
                raise HTTPException(404, "未找到正在进行的咨询")
            if thread["patient_uuid"] and (not existing or thread["patient_uuid"] != existing["patient_uuid"]):
                raise HTTPException(409, "当前咨询已关联其他档案")
        if existing:
            if not demo:
                raise HTTPException(409, "已关联本人档案")
            patient_uuid = existing["patient_uuid"]
        else:
            result = tool("register_new_patient_intake", data)["data"]
            if result.get("is_new_identity") is not True and not (demo and result.get("match_method") == "EXACT_SOURCE_ALIAS"):
                raise HTTPException(409, "已有就诊档案，请通过诊所关联码或人工核验关联")
            patient_uuid = result["patient_uuid"]
            conn.execute("""INSERT INTO clinic_patient_profile_links(tenant_id,branch_id,account_id,patient_uuid,
                relation_type,link_status,verified_by,verified_at) VALUES(%s,%s,%s,%s,'SELF','VERIFIED',%s,now())""",
                (row["tenant_id"], branch, account, patient_uuid, "DEMO_INTAKE" if demo else "SMS_INTAKE"))
        if thread_id:
            conn.execute("UPDATE clinic_consult_threads SET patient_uuid=%s WHERE thread_id=%s", (patient_uuid, thread_id))
    return {"message":"新客档案已关联"}


@router.post("/link")
def consume(body: LinkCode, row=Depends(patient)):
    with transaction() as conn:
        item = conn.execute("""SELECT * FROM clinic_profile_link_codes WHERE code_sha256=%s AND branch_id=%s
            AND phone_sha256=%s AND status='ISSUED' AND expires_at>now() FOR UPDATE""",
            (digest(body.code),settings().clinic_branch_id,row["phone_sha256"])).fetchone()
        if not item:
            raise HTTPException(403, "关联码无效或与登录手机号不匹配")
        linked = conn.execute("""INSERT INTO clinic_patient_profile_links
            (tenant_id,branch_id,account_id,patient_uuid,relation_type,link_status,verified_by,verified_at)
            VALUES(%s,%s,%s,%s,'SELF','VERIFIED',%s,now()) ON CONFLICT DO NOTHING RETURNING link_id""",
            (item["tenant_id"],item["branch_id"],row["account_id"],item["patient_uuid"],item["issued_by"])).fetchone()
        if not linked:
            raise HTTPException(409, "该档案已有绑定，请由诊所核验")
        conn.execute("UPDATE clinic_profile_link_codes SET status='CONSUMED',consumed_by_account_id=%s WHERE code_id=%s",
                     (row["account_id"],item["code_id"]))
    return linked


class Grant(BaseModel):
    account_id: UUID
    patient_uuid: UUID


@router.post("/manual", status_code=202)
def request_review(row=Depends(patient)):
    with transaction() as conn:
        conn.execute("""INSERT INTO clinic_platform_audit_log(tenant_id,actor_type,actor_id,action,target_ref,decision)
            VALUES(%s,'PATIENT',%s,'PROFILE_REVIEW_REQUEST',%s,'ALLOW')""",
            (row["tenant_id"],str(row["account_id"]),settings().clinic_branch_id))
    return {"message":"已申请人工核验，请等候诊所联系"}


@router.get("/family")
def issued_grants(row=Depends(patient)):
    with transaction() as conn:
        return conn.execute("""SELECT link_id,account_id FROM clinic_patient_profile_links WHERE verified_by=%s
            AND branch_id=%s AND relation_type='FAMILY_DELEGATE' AND link_status='VERIFIED' AND expires_at>now()""",
            (str(row["account_id"]),settings().clinic_branch_id)).fetchall()


@router.post("/family")
def delegate(body: Grant, row=Depends(patient)):
    link = verified_link(row["account_id"], body.patient_uuid)
    if link["relation_type"] != "SELF" or row["account_id"] == body.account_id:
        raise HTTPException(403, "仅可代本人授权其他患者账号")
    with transaction() as conn:
        recipient = conn.execute("SELECT 1 FROM clinic_patient_accounts WHERE account_id=%s AND status='ACTIVE'",
                                 (body.account_id,)).fetchone()
        if not recipient:
            raise HTTPException(404, "未找到受托账号")
        result = conn.execute("""INSERT INTO clinic_patient_profile_links(tenant_id,branch_id,account_id,
            patient_uuid,relation_type,link_status,verified_by,verified_at,expires_at)
            VALUES(%s,%s,%s,%s,'FAMILY_DELEGATE','VERIFIED',%s,now(),now()+interval '30 days')
            ON CONFLICT(tenant_id,branch_id,account_id,patient_uuid) DO UPDATE SET link_status='VERIFIED',
            expires_at=EXCLUDED.expires_at,verified_by=EXCLUDED.verified_by,verified_at=now()
            WHERE clinic_patient_profile_links.relation_type='FAMILY_DELEGATE' RETURNING link_id""",
            (row["tenant_id"],settings().clinic_branch_id,body.account_id,body.patient_uuid,str(row["account_id"]))).fetchone()
        if not result:
            raise HTTPException(409, "授权关系冲突")
    return result


@router.delete("/family/{link_id}")
def revoke(link_id: UUID, row=Depends(patient)):
    with transaction() as conn:
        item = conn.execute("""UPDATE clinic_patient_profile_links SET link_status='REVOKED'
            WHERE branch_id=%s AND link_id=%s AND verified_by=%s AND relation_type='FAMILY_DELEGATE' RETURNING link_id""",
            (settings().clinic_branch_id,link_id,str(row["account_id"]))).fetchone()
    if not item:
        raise HTTPException(404, "未找到该授权")
    return item


import re
from fastapi import APIRouter, Depends

from ..hub_client import display_text

records_router = APIRouter(prefix="/api/clinic")

CARE_TOPICS = {
    "PROC_EXTRACTION": ("SOP-POST-EXT-CARE", "拔牙术后护理要点", "拔牙术后"),
    "PROC_EXTRACTION_IMPACTED": ("SOP-POST-EXT-CARE", "阻生齿拔除术后护理要点", "拔牙术后"),
    "PROC_IMPLANT_STAGE1": ("SOP-IMPLANT-PERIOP", "种植一期植入术后护理与时间节点", "一期植入术后"),
    "PROC_IMPLANT_IMMEDIATE": ("SOP-IMPLANT-PERIOP", "种植一期植入术后护理与时间节点", "一期植入术后"),
    "PROC_PREV_PROPHYLAXIS": ("SOP-PERIO-SYSTEMATIC", "洁牙术后护理", "洁牙与龈下刮治术后"),
    "PROC_PERIO_SRP": ("SOP-PERIO-SYSTEMATIC", "龈下刮治术后护理", "洁牙与龈下刮治术后"),
    "PROC_ROOT_CANAL": ("SOP-RCT-CLINICAL", "根管治疗 封药期间及术后常见反应处理", "封药期间及术后常见反应处理"),
}


def care_for_verified_treatment(events):
    searched = set()
    for event in events:
        if event.get("event_type") != "PROCEDURE" or event.get("verification_status") != "VERIFIED":
            continue
        attrs = event.get("structured_attributes") or {}
        topic = CARE_TOPICS.get(attrs.get("procedure_code") or event.get("standard_code"))
        if not topic or topic in searched:
            continue
        searched.add(topic)
        code, query, heading = topic
        doc_type = "GUIDELINE" if code == "SOP-RCT-CLINICAL" else "SOP"
        result = tool("search_grounded_medical_sop", {"query": query, "doc_type": doc_type, "top_k": 8})["data"]
        matches = [
            item for item in result.get("items", [])
            if item.get("doc_code") == code and heading in (item.get("section_heading") or "")
        ]
        if matches:
            return matches[:1]
    return []


def split_summary(summary):
    plain, alerts = [], []
    for part in re.split(r'\s*(?:\||｜|\n)\s*', display_text(summary or '')):
        part = part.strip()
        match = re.fullmatch(r'高危警示\s*[：:]\s*(.+)', part)
        if match:
            alerts.append(match.group(1))
        elif part:
            plain.append(part)
    return '\n'.join(plain), alerts


@records_router.get("/records")
def records(patient_uuid: UUID | None = None, row=Depends(patient)):
    link = verified_link(row["account_id"], patient_uuid)
    result = tool("get_patient_memory_bundle", {"patient_uuid":str(link["patient_uuid"])})["data"]
    if not result.get("found"):
        raise HTTPException(404, "诊所尚未提供就诊摘要")
    events = result.get("l2_recent_events", [])
    summary, alerts = split_summary((result.get("l1_profile") or {}).get("l1_profile_summary"))
    return display_text({"summary":summary, "summary_alerts":alerts,
                         "events":events, "reported":result.get("l2_patient_reports",[]),
                         "care":care_for_verified_treatment(events)})
