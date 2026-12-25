from fastapi import HTTPException
from psycopg.types.json import Jsonb
from ..config import settings
from ..profile.profile_link_api import verified_link


def get_thread(conn, thread_id, *, account=None, lock=False):
    query = "SELECT * FROM clinic_consult_threads WHERE thread_id=%s AND branch_id=%s"
    args = [thread_id,settings().clinic_branch_id]
    if account is not None:
        query += " AND account_id=%s"
        args.append(account)
    row = conn.execute(query + (" FOR UPDATE" if lock else ""), args).fetchone()
    if not row:
        raise HTTPException(404, "未找到该咨询")
    if account is not None and row["patient_uuid"]:
        verified_link(account,row["patient_uuid"])
    return row


def append(conn, thread, sender, actor, content, cards=None, trace=None, flags=None):
    message = conn.execute("""INSERT INTO clinic_consult_messages
        (tenant_id,thread_id,sender_type,sender_id,content,structured_cards,hub_trace_id,guardrail_flags,created_at)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,clock_timestamp()) RETURNING message_id""",
        (thread["tenant_id"],thread["thread_id"],sender,str(actor),content,Jsonb(cards or []),trace,Jsonb(flags or {}))).fetchone()
    conn.execute("UPDATE clinic_consult_threads SET last_message_at=clock_timestamp() WHERE thread_id=%s",(thread["thread_id"],))
    return message['message_id']


def handoff(conn, thread, reason, high=False):
    """将已锁定的咨询交给医师，并在同一事务内写入患者回执。"""
    if thread["status"] != "AI_ACTIVE":
        return thread["status"]
    conn.execute("""UPDATE clinic_consult_threads SET status='HANDOFF_REQUESTED',priority=%s,
        handoff_reason=%s,triage_summary=%s WHERE thread_id=%s""",
        ("HIGH_RISK" if high else "NORMAL",reason,Jsonb({"reason":reason}),thread["thread_id"]))
    receipt = ("本次咨询需要医师复核，已优先送入执业医师接诊队列。" if high else
               "您的请求已进入执业医师接诊队列，请在本会话查看接诊进度。")
    append(conn, thread, "SYSTEM", "CLINIC_FRONT_DESK_AGENT", receipt)
    return "HANDOFF_REQUESTED"


def messages(conn, thread_id, before=None):
    return conn.execute("""SELECT * FROM (SELECT message_id,sender_type,sender_id,content,structured_cards,created_at
        FROM clinic_consult_messages WHERE thread_id=%s AND (%s::uuid IS NULL OR (created_at,message_id) <
        (SELECT created_at,message_id FROM clinic_consult_messages WHERE thread_id=%s AND message_id=%s))
        ORDER BY created_at DESC,message_id DESC LIMIT 80) page ORDER BY created_at,message_id""",
        (thread_id,before,thread_id,before)).fetchall()


import re


CLINICAL_CONTEXT = re.compile(
    r"疼|痛|不适|肿|发炎|发烧|发热|出血|流血|脓|化脓|感染|麻木|松动|敏感|异味|"
    r"过敏|孕|备孕|哺乳|高血压|糖尿病|心脏病|心梗|肾病|肝病|哮喘|抗凝|阿司匹林|"
    r"华法林|用药|服药|吃药|既往|病史|曾经|术后|拔牙|拔了|拔除|治疗|做过|摔|断裂|张口受限|"
    r"缺牙|缺失|补过|种过|戴过|已(?:拔|补|种|做|戴)|智齿|阻生|龋|蛀牙|虫牙|[1-4][1-8]号?牙"
)
CONTACT_NUMBER = re.compile(r"(?<!\d)(?:(?:\+?86)[\s-]*)?1[3-9](?:[\s-]*\d){9}(?!\d)")
IDENTITY_NUMBER = re.compile(r"(?<!\d)\d{17}[0-9Xx](?!\w)")
EMAIL = re.compile(r"[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}")


def has_clinical_context(text):
    return bool(CLINICAL_CONTEXT.search(text))


def redact_for_feedback(text):
    try:
        import dental_core

        return str(dental_core.desensitize_text(text or "")["cleaned_text"])
    except ImportError:
        pass
    text = IDENTITY_NUMBER.sub("[ID_CARD_1]", text)
    text = CONTACT_NUMBER.sub("[PHONE_1]", text)
    return EMAIL.sub("[EMAIL_1]", text)


def enqueue_feedback(conn, thread, actor_type, actor, message_ids, *, event_id):
    """在来源会话事务内保存消息引用，避免复制病历正文或员工会话。"""
    for offset in range(0, len(message_ids), 50):
        batch = message_ids[offset:offset + 50]
        row = conn.execute("""INSERT INTO clinic_feedback_jobs
            (tenant_id,branch_id,thread_id,patient_uuid,actor_type,actor_id,event_id,batch_no,message_ids)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT(tenant_id,actor_type,event_id,batch_no) DO NOTHING RETURNING job_id""",
            (thread['tenant_id'],thread['branch_id'],thread['thread_id'],thread['patient_uuid'],
             actor_type,str(actor),event_id,offset // 50,batch)).fetchone()
        if row:
            conn.execute("""INSERT INTO clinic_platform_audit_log
                (tenant_id,actor_type,actor_id,action,target_ref,decision,detail)
                VALUES(%s,%s,%s,'FEEDBACK_PENDING',%s,'ALLOW',%s)""",
                (thread['tenant_id'],actor_type,str(actor),str(thread['thread_id']),
                 Jsonb({'job_id':str(row['job_id']), 'message_count':len(batch)})))
