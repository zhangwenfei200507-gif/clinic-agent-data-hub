"""本机合成诊所的自动接诊。患者从不持有员工凭证，业务写入沿用原门诊权限。"""
import logging
import re
from uuid import NAMESPACE_URL, uuid5

from fastapi import HTTPException
from psycopg.types.json import Jsonb

from ..auth.doctor_bridge import demo_accounts, staff_call, staff_mcp_tool
from ..auth.patient_session import local_patient_demo
from ..config import cache, settings, transaction
from .patient_chat_api import (
    EXPLICIT_HANDOFF, _workers, append, get_thread, patient_reply, redact_for_feedback,
)

log = logging.getLogger(__name__)


def choose_doctor(roster, text, assigned):
    if assigned:
        return next((d for d in roster if d["staff_id"] == assigned), None)
    specialty = "全科"
    for cue, name in [(r"智齿|尽头牙|立事牙|阻生|拔牙|第三磨牙|冠周炎", "颌面外科"),
                      (r"种植|缺牙", "种植"), (r"矫正|牙套|正畸|儿童|乳牙", "正畸")]:
        if re.search(cue, text):
            specialty = name
            break
    return next((d for d in roster if specialty in d["display_name"]), roster[0] if roster else None)


def urgent(text):
    text = re.sub(r"(?:没有|无|否认)(?:呼吸困难|吞咽困难|张口受限)", "", text)
    return bool(re.search(r"呼吸困难|喘不过气|吞咽困难|咽不下|口底肿|张不开嘴|止不住|出血不止|面颈部迅速", text))


def image_request(text):
    if re.search(r"不|拒绝|取消|已经|是否|吗|么|[?？]|请问|想问|咨询|多少钱|价格|费用|有必要|能否|应该|如果", text):
        return False
    return bool(re.search(
        r"(?:请|帮我|麻烦|想看|想拍|同意|安排|生成|给我|我要|我想)"
        r"(?:给我|帮我|生成|安排|拍|看|发|一|个|张|做|口腔|全口|智齿|[1-4][1-8]号?牙|\s){0,10}"
        r"(?:拍片|拍张片|拍个片|全景片|全景示意图|影像示意图|拍一张片)(?:示意图)?[吧啊呀。！!\s]*$", text))


def schedule(request, thread_id, account):
    if settings().clinic_demo_auto_doctor and local_patient_demo(request):
        _workers.submit(_run, request, thread_id, account)


def _emit(thread_id, account, actor, ref, content, *, trace=None, cards=None, model=None):
    with transaction() as conn:
        thread = get_thread(conn, thread_id, account=account, lock=True)
        if (thread["status"] != "DOCTOR_ACTIVE" or thread["assigned_doctor_id"] != actor
                or not thread["triage_summary"].get("auto_doctor")):
            return
        exists = conn.execute("""SELECT 1 FROM clinic_consult_messages
            WHERE thread_id=%s AND guardrail_flags->>'auto_reply_to'=%s""", (thread_id, ref)).fetchone()
        if not exists:
            append(conn, thread, "REAL_DOCTOR", actor, content, cards, trace,
                   {"auto_reply_to": ref, "automatic": True, "model": model})


def _image(request, thread, staff, state, text, ref):
    from ..encounters.encounter_api import OrderInput, create_imaging_order
    from ..imaging import _change_status
    from .doctor_inbox_api import to_encounter

    visit = to_encounter(thread["thread_id"], request, staff)
    tooth = re.search(r"(?<!\d)([1-4][1-8])(?:号牙|牙)", text)
    region = tooth.group(1) + "号牙" if tooth else "全口"
    body = OrderInput(modality="PANORAMIC", region=region, clinical_question="展示口腔牙位与既有档案标记",
                      idempotency_key=uuid5(NAMESPACE_URL, f"clinic-demo:{thread['thread_id']}:{ref}"),
                      auto_imaging_agent=True)
    result = create_imaging_order(visit["encounter_id"], body, staff, state)
    image = result.get("xray_asset")
    if not image:
        raise HTTPException(409, "检查单已存在，请查看就诊进度")
    asset = _change_status(image["asset_id"], staff, "REVIEWED", "RELEASED", "IMAGE_RELEASED")
    card = {"kind":"demo_image", "asset_id":str(asset["asset_id"])}
    note = "已发送全景示意图，仅展示已有档案标记，不能用于诊断。"
    if not result["auto_cleaned_3d"]["ok"]:
        note += "本次牙位同步未完成。"
    return note, [card]


def _run(request, thread_id, account):
    try:
        from ..auth.patient_auth_api import _require_synthetic_demo_hub
        _require_synthetic_demo_hub(request)
        with cache().lock(f"clinic:auto:{thread_id}", timeout=300, blocking_timeout=120):
            _attend(request, thread_id, account)
    except Exception as exc:
        log.warning("自动接诊未完成 thread=%s error=%s", thread_id, type(exc).__name__)
        with transaction() as conn:
            t = get_thread(conn, thread_id, account=account, lock=True)
            if t["status"] == "HANDOFF_REQUESTED" or (
                    t["status"] == "DOCTOR_ACTIVE" and t["triage_summary"].get("auto_doctor")):
                append(conn, t, "SYSTEM", "CLINIC_FRONT_DESK_AGENT",
                       "自动接诊暂未完成，已保留会话。可稍后重试或从医生工作台继续。")


def _attend(request, thread_id, account):
    with transaction() as conn:
        t = get_thread(conn, thread_id, account=account)
        if t["status"] != "HANDOFF_REQUESTED" and not (
                t["status"] == "DOCTOR_ACTIVE" and t["triage_summary"].get("auto_doctor")):
            return
        if t["patient_uuid"]:
            from ..encounters.patient_billing import authorize
            authorize(conn, t, t["patient_uuid"])
        recent = conn.execute("""SELECT message_id, content FROM clinic_consult_messages
            WHERE thread_id=%s AND sender_type='PATIENT' ORDER BY created_at DESC LIMIT 4""",
            (thread_id,)).fetchall()
        ref = str(recent[0]["message_id"] if recent else thread_id)
        if conn.execute("""SELECT 1 FROM clinic_consult_messages
            WHERE thread_id=%s AND guardrail_flags->>'auto_reply_to'=%s""", (thread_id, ref)).fetchone():
            return
        assigned = t["assigned_doctor_id"]
        if t["patient_uuid"] and not assigned:
            active = conn.execute("""SELECT assigned_doctor_id FROM clinic_encounters
                WHERE patient_uuid=%s AND account_id=%s AND branch_id=%s AND status='ACTIVE'""",
                (t["patient_uuid"], account, t["branch_id"])).fetchone()
            assigned = active and active["assigned_doctor_id"]
    prompts = [m["content"] for m in recent if not EXPLICIT_HANDOFF.fullmatch(m["content"].strip(" 。！!"))]
    first = t["status"] == "HANDOFF_REQUESTED"
    text = "\n".join(reversed(prompts))[-1800:] if first else (recent[0]["content"] if recent else "")
    roster = [d for d in demo_accounts(request)["items"] if d["role"] == "DOCTOR"]
    doctor = choose_doctor(roster, text, assigned)
    if not doctor:
        raise HTTPException(409, "没有可用的本店医生")
    data, cookies = staff_call({}, "POST", "/auth/staff/login",
                               {"employee_no":doctor["employee_no"], "tenant_id":t["tenant_id"]})
    staff = data["staff"]
    actor = str(staff["staff_id"])
    state = {"cookies": cookies, "hub_csrf": staff["csrf_token"]}
    try:
        if (actor != doctor["staff_id"] or staff["role"] != "DOCTOR"
                or staff["current_branch_id"] != t["branch_id"] or staff["tenant_id"] != t["tenant_id"]):
            raise HTTPException(403, "接诊身份不匹配")
        with transaction() as conn:
            current = get_thread(conn, thread_id, account=account, lock=True)
            if (current["status"] != t["status"] or current["assigned_doctor_id"] != t["assigned_doctor_id"]
                    or current["patient_uuid"] != t["patient_uuid"]
                    or (not first and not current["triage_summary"].get("auto_doctor"))):
                return
            if first:
                info = {"doctor_name":staff["display_name"], "auto_doctor":True}
                conn.execute("""UPDATE clinic_consult_threads SET assigned_doctor_id=%s,
                    status='DOCTOR_ACTIVE', triage_summary=triage_summary || %s WHERE thread_id=%s""",
                    (actor, Jsonb(info), thread_id))
                append(conn, current, "SYSTEM", actor, f"主治医生 {staff['display_name']} 已接诊。")
        if not text:
            return _emit(thread_id, account, actor, ref, "您好，请说说哪里不舒服，持续多久了？有没有发热、面部肿胀或张口困难？")
        if urgent(text):
            return _emit(thread_id, account, actor, ref, "请立即前往医院急诊。如果呼吸或吞咽受影响，请马上呼叫急救服务，不要等待线上回复或拍片。")
        cards = []
        note = ""
        # 只有最新一条患者请求可以触发出图，转接、重试不能重放历史拍片意图。
        if recent and image_request(recent[0]["content"]):
            if not t["patient_uuid"]:
                note = "请先完成本人建档，再申请影像示意图。"
            else:
                try:
                    note, cards = _image(request, t, staff, state, recent[0]["content"], ref)
                except Exception as exc:
                    log.warning("影像未交付 thread=%s error=%s", thread_id, type(exc).__name__)
                    note = "影像示意图未能发送，请在就诊记录核对检查进度。"
        # 交付结果取自真实检查任务。避免让模型猜测图片有没有送达。
        if note:
            return _emit(thread_id, account, actor, ref, note, cards=cards)
        try:
            turn = staff_mcp_tool(state, "run_clinical_agent_turn", {
                "role":"DOCTOR", "session_id":"clinic_attending_" + str(thread_id),
                "auto_feedback":False, "client_turn_id":"attending_" + ref,
                "patient_uuid":str(t["patient_uuid"] or ""), "message":redact_for_feedback(text),
                "max_tool_rounds":3,
            })
            reply = patient_reply(turn["reply"]) if turn.get("guardrail_verdict", {}).get("passed") else ""
        except Exception as exc:
            log.warning("接诊对话未通过 thread=%s error=%s", thread_id, type(exc).__name__)
            turn, reply = {}, ""
        if not reply:
            reply = "本轮未能核实答复，请补充症状或到口腔科面诊。"
        _emit(thread_id, account, actor, ref, reply,
              cards=cards, trace=turn.get("trace_id"), model=turn.get("model"))
    finally:
        staff_call(state, "POST", "/auth/staff/logout")
