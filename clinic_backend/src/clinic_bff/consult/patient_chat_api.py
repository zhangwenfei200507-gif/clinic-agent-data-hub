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
    return conn.execute("""SELECT * FROM (SELECT message_id,sender_type,sender_id,content,structured_cards,created_at,
        COALESCE(guardrail_flags->>'automatic'='true', false) AS automatic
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

# --- patient_chat_api.py ---
import json
import re
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
import httpx
from pydantic import BaseModel, Field
from ..auth.patient_session import patient
from ..config import transaction
from ..hub_client import tool, tool_stream
from ..mcp_transport import McpInputRequired, McpReplyError
from ..profile.profile_link_api import profiles

import logging
from concurrent.futures import ThreadPoolExecutor
from queue import SimpleQueue, Empty
from psycopg import Error as DatabaseError

log = logging.getLogger(__name__)
_workers = ThreadPoolExecutor(max_workers=16,thread_name_prefix="consult")

def detached_stream(producer, trace_id):
    # 在返回响应前启动，患者断开只会结束消费者，生产者继续核验及提交事务。
    output = SimpleQueue()
    def run():
        try:
            for item in producer():
                output.put(item)
        except Exception as exc:
            log.error("咨询任务失败 trace_id=%s error=%s", trace_id, type(exc).__name__)
            output.put(event("error", {"message":"本轮咨询暂不可用，请稍后重试"}))
        finally:
            output.put(None)

    def consume():
        while True:
            try:
                item = output.get(timeout=5)
            except Empty:
                yield event("status", {"message":"正在核对诊所数据，请稍候"})
                continue
            if item is None:
                return
            yield item

    _workers.submit(run)
    return consume()

router = APIRouter(prefix="/api/clinic")
EXPLICIT_HANDOFF = re.compile(
    r"(?:麻烦|请)?(?:帮我|我要|我想)?(?:转人工(?:医生|医师)?|转接?(?:执业|主治)?(?:医生|医师)|联系(?:执业|主治)?(?:医生|医师))"
)
PATIENT_PREGNANCY = re.compile(r'(?<!未)(?<!没有)(?:怀孕|已孕|妊娠|孕期|孕早期|孕\s*\d+\s*周)')
EXTRACTION_BOOKING = re.compile(r'(?:想|预约|安排|可以|能否|能不能).{0,14}拔(?:牙|智齿)|拔(?:牙|智齿).{0,14}(?:可以约|能预约)')


@router.post("/threads",status_code=201)
def create(row=Depends(patient)):
    links = profiles(row["account_id"])
    own = next((link["patient_uuid"] for link in links if link["relation_type"]=="SELF"),None)
    with transaction() as conn:
        return conn.execute("""INSERT INTO clinic_consult_threads(tenant_id,branch_id,account_id,patient_uuid)
            VALUES(%s,%s,%s,%s) RETURNING thread_id,status""",
            (row["tenant_id"],settings().clinic_branch_id,row["account_id"],own)).fetchone()


@router.get("/threads")
def listing(row=Depends(patient)):
    with transaction() as conn:
        return conn.execute("""SELECT thread_id,status FROM clinic_consult_threads WHERE account_id=%s AND branch_id=%s
            ORDER BY last_message_at DESC LIMIT 50""",(row["account_id"],settings().clinic_branch_id)).fetchall()


@router.get("/threads/{thread_id}/messages")
def history(thread_id: UUID,before: UUID|None=None,row=Depends(patient)):
    with transaction() as conn:
        thread=get_thread(conn,thread_id,account=row["account_id"])
        rows = messages(conn,thread_id,before)
        for msg in rows:
            if msg["sender_type"] == "AI_CUSTOMER_SERVICE":
                msg["content"] = patient_reply(msg["content"])
        info = thread["triage_summary"] or {}
        return dict(status=thread["status"], messages=rows, doctor_name=info.get("doctor_name"),
                    automatic=bool(info.get("auto_doctor")))


@router.post("/threads/{thread_id}/handoff")
def request_handoff(thread_id: UUID,request: Request,row=Depends(patient)):
    with transaction() as conn:
        thread=get_thread(conn,thread_id,account=row["account_id"],lock=True)
        if thread["status"]=="RESOLVED":
            raise HTTPException(409,"咨询已结案，请新建咨询")
        status = handoff(conn, thread, "患者申请转接医师")
    from .demo_attending import schedule
    schedule(request, thread_id, row["account_id"])
    return {"message":"转接申请已受理", "status":status}


class Turn(BaseModel):
    thread_id: UUID
    message: str = Field(min_length=1,max_length=2000)
    client_msg_id: str | None = Field(default=None, min_length=1, max_length=64)


def event(kind,data):
    return f"event: {kind}\ndata: {json.dumps(data,ensure_ascii=False,default=str)}\n\n"


def upstream(body):
    """经标准 MCP Streamable HTTP 工具 `run_clinical_agent_turn` 发起受控多轮对话并实时透传进度心跳。"""
    emitted_answer = False
    for ev_kind, payload in tool_stream("run_clinical_agent_turn", body, trace_id=body.get("client_turn_id")):
        if ev_kind == "progress":
            yield "status", {"message": payload.get("message") or "正在核验现行价目与权威临床指南…"}
        elif ev_kind == "result":
            if emitted_answer:
                raise McpReplyError("收到重复的合法答复帧")
            status_val = payload.get("status")
            data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
            if status_val not in ("success", "blocked") or not data.get("reply"):
                yield "error", {"message": data.get("message") or "中台暂不可用"}
                return
            emitted_answer = True
            yield "answer", data
            return


def cards(turn):
    result=[]
    for call in turn.get("tool_calls",[]):
        data=call.get("public_result") or {}
        if call["tool_name"]=="query_verified_pricing_and_inventory":
            for item in data.get("items",[])[:8]:
                result.append({"kind":"pricing",**{k:item.get(k) for k in
                    ("item_name","standard_price","effective_price","available_stock")}})
        elif call["tool_name"]=="query_schedule_and_validate_booking":
            result.append({"kind":"schedule","procedure_type":data.get("normalized_procedure_type"),
                           "reasons":data.get("blocking_reasons",[]),
                           "slots":data.get("recommended_slots",[])})
    return result


def patient_reply(text: str) -> str:
    try:
        import dental_core

        cleaned, _ = dental_core.format_for_audience(text or "", "PATIENT")
        return cleaned
    except ImportError:
        pass
    text = re.sub(r"\s*[\[［【]\s*(?:依据|来源|chunk|raw)\s*[:：][^\]］】]*[\]］】]", "", text or "", flags=re.I | re.S)
    text = re.sub(r"\s*[|｜]?\s*\b(?:chunk|raw)\s*[:：]\s*[a-zA-Z0-9._:-]+", "", text, flags=re.I)
    return re.sub(
        r"\[(?:PHONE|ID_CARD|IDCARD|NAME|PER|ADDRESS|ADDR|EMAIL|BANK_CARD|BANKCARD)(?:_\d+|_REDACTED)?\]",
        "（隐私信息已隐藏）",
        text,
        flags=re.I,
    ).strip()


# 只接管单纯价目查询。夹带症状、用药、过敏或未知品牌时仍交由完整护栏路径。
_PRICE_QUERY = re.compile(
    r"(?:请问|想问一下|我想查询|查一下|查)?(?:诊所的?|本院)?(?:现行)?"
    r"(?P<item>(?:(?:瑞士|瑞典|韩国|美国|国产|德国)(?:士卓曼|诺贝尔|奥齿泰|登腾)?)?种植[牙体]|洗牙|洁牙|超声波洁治|根管治疗|抽神经|价目表?)"
    r"(?:大概|一般|要)?(?:多少钱|价格|费用|报价|怎么收费|贵吗)?(?:一颗|一次)?[？?，,。!！\s]*"
    r"(?P<visit>(?:怎么|如何|可以|能否)?预约(?:吗)?)?[？?。!！\s]*"
)


def quoted_price(match):
    item = match["item"]
    args = {"limit": 8}
    if item.endswith(("种植体", "种植牙")):
        args["implant_packages_only"] = True
        country_brand = item[:-3]
        if country_brand:
            args["keyword"] = country_brand
    elif not item.startswith("价目"):
        args["keyword"] = item
    result = tool("query_verified_pricing_and_inventory", args)
    data = result["data"]
    public = cards({"tool_calls": [{"tool_name": "query_verified_pricing_and_inventory", "public_result": data}]})
    if not public or result["guardrail_signal"]["fallback_action"] != "NONE":
        return "暂未查到匹配的现行价目，请核对项目或品牌。", [], result["trace_id"]
    reply = "以下是本店现行价目，最终费用以确认的治疗方案为准。"
    if match["visit"]:
        reply += "\n本店支持直接就诊。打开「就诊」，简述需求后提交给主治医生即可。"
    return reply, public, result["trace_id"]


def prior_turn(conn, thread_id, sender, client_id):
    if client_id is None:
        return None
    return conn.execute("""SELECT content,hub_trace_id,message_id FROM clinic_consult_messages
        WHERE thread_id=%s AND sender_type=%s AND guardrail_flags->>'client_msg_id'=%s LIMIT 1""",
        (thread_id, sender, client_id)).fetchone()


# 只替换引导操作的分句，保留同一回答中的费用、风险提示和就诊说明。
_BOOKING_GUIDANCE = re.compile(
    r"(?:预约|挂号|改约|可约时段|排班|选时段|选时间段|约号|订号|已为您安排.*时段)"
)
_DIRECT_VISIT = "本店支持直接就诊。请在「就诊」页简述需求，提交给主治医生。"


def direct_visit_reply(reply: str) -> str:
    if not _BOOKING_GUIDANCE.search(reply):
        return reply
    kept = []
    for sentence in re.findall(r"[^。！？!?\n]+[。！？!?\n]*", reply):
        if not _BOOKING_GUIDANCE.search(sentence):
            kept.append(sentence)
            continue
        # 警示优先。否定等待的提示不应被替换为常规就诊引导。
        if re.search(r"立即就医|尽快就医|急诊|急救|紧急|呼吸困难|不要等|不能等|切勿等", sentence):
            kept.append(re.sub(r"(?:请)?(?:不要|不能|切勿|无需)等(?:待)?预约", "请勿等待", sentence))
            continue
        # 不把条件优惠或后续选号指引拆成独立承诺。只保留此前已完整核验的费用或提醒。
        for part in re.split(r"[，,；;]", sentence):
            if not _BOOKING_GUIDANCE.search(part):
                if re.search(r"风险|过敏|禁忌|注意|医生核实|元", part) and not re.search(
                    r"如果|仅限|优惠|只要|若|满减|条件|需要先|必须先", part
                ):
                    kept.append(part.strip() + "。")
                continue
            price = re.fullmatch(
                r"(.{1,60}?(?:现行价|标准价|门店价|价)格?(?:为|是)?\s*\d+(?:\.\d{1,2})?\s*元)"
                r"\s*(?:您)?(?:可|可以|建议您)(?:直接|在线|立即)?预约[。！!\n]*", part,
            )
            if price and not re.search(r"预约|仅限|优惠|如果|若|满减", price[1]):
                kept.append(price[1] + "。")
            break
    text = "".join(kept).strip()
    if re.search(r"立即就医|急诊|急救|请勿等待", text):
        return text
    return f"{text}\n\n{_DIRECT_VISIT}" if text else _DIRECT_VISIT


def guarded_answer(data, message):
    verdict = data.get("guardrail_verdict") or {}
    calls = data.get("tool_calls") or []
    flags = set(verdict.get("guardrail_flags") or [])
    flags.update(flag for call in calls for flag in (call.get("flags") or []))
    clinical_block = any(flag == "CONTRAINDICATION_BLOCKED" or flag.startswith("CONTRA_") for flag in flags)
    hard_block = any(call.get("fallback_action") == "HARD_BLOCK" for call in calls)
    nonclinical_refusal = bool(flags & {"PRICING_NOT_FOUND_STRICT_REFUSAL", "SOP_STRICT_REFUSAL", "SOP_NOT_FOUND_STRICT_REFUSAL"})
    needs_pregnancy_review = bool(PATIENT_PREGNANCY.search(message) and EXTRACTION_BOOKING.search(message))
    if needs_pregnancy_review:
        flags.add('CLINIC_PREGNANCY_EXTRACTION_REVIEW')
    cfg = settings()
    direct = cfg.app_env == "local_dev" and cfg.clinic_patient_demo_login
    if not clinical_block and not hard_block and verdict.get("passed") is True:
        reply = direct_visit_reply(data["reply"]) if direct else data["reply"]
        if needs_pregnancy_review:
            return reply, [], True, flags
        public_cards = cards(data)
        if direct:
            public_cards = [card for card in public_cards if card["kind"] != "schedule"]
        return reply, public_cards, False, flags
    if nonclinical_refusal and not clinical_block and not hard_block and not needs_pregnancy_review and verdict.get("action") == "FORCE_REFUSAL":
        reply = ("暂未查到该品牌或项目的有效价格。您可以核对名称，或查询其他项目。"
                 if "PRICING_NOT_FOUND_STRICT_REFUSAL" in flags else "暂未查到可核验的指引。您可以补充咨询事项，或申请医师接诊。")
        return reply, [], False, flags
    reply = ("您提到的情况需要结合个人病史和实际检查评估，暂请不要自行安排相关操作。"
             "我已为您申请医师优先接诊，您可以在这里查看进度。")
    return reply, [], True, flags


@router.post("/chat/stream")
def chat(body: Turn, http_request: Request, row=Depends(patient)):
    from .demo_attending import schedule
    turn_key = {"client_msg_id": body.client_msg_id} if body.client_msg_id else {}
    local_answer = None
    price = None
    with transaction() as conn:
        thread=get_thread(conn,body.thread_id,account=row["account_id"],lock=True)
        if thread["status"]=="RESOLVED":
            raise HTTPException(409,"咨询已结案")
        patient_turn = prior_turn(conn, body.thread_id, "PATIENT", body.client_msg_id)
        if patient_turn and patient_turn["content"] != body.message:
            raise HTTPException(409, "此消息编号已用于其他内容")
        answered = prior_turn(conn, body.thread_id, "AI_CUSTOMER_SERVICE", body.client_msg_id)
        status = thread["status"]
        explicit = status == "AI_ACTIVE" and EXPLICIT_HANDOFF.fullmatch(body.message.strip().rstrip("。！! "))
        if not answered and status == "AI_ACTIVE" and not explicit:
            cfg=settings()
            demo=cfg.app_env=='local_dev' and cfg.clinic_patient_demo_login
            if demo and re.search('账单|欠费|待付|已付|付过钱|还要付|还没付',body.message):
                local_answer='请先绑定本人档案，再打开「账单」查看费用。'
                if thread['patient_uuid']:
                    bill=conn.execute("""SELECT sum(b.due) due,sum(b.paid) paid FROM patient_bill_summary b
                        JOIN clinic_encounters e USING(encounter_id,branch_id,tenant_id,patient_uuid)
                        JOIN clinic_patient_profile_links l USING(patient_uuid,branch_id,account_id,tenant_id)
                        WHERE e.account_id=%s AND b.patient_uuid=%s AND b.branch_id=%s AND l.link_status='VERIFIED'
                        AND l.relation_type='SELF' AND (l.expires_at IS NULL OR l.expires_at>now())""",
                        (row['account_id'],thread['patient_uuid'],cfg.clinic_branch_id)).fetchone()
                    if bill['due'] is not None:
                        local_answer=f"账单累计净收 {bill['paid']/100:.2f} 元，待付 {bill['due']/100:.2f} 元。请在「账单」核对项目与收据。"
                    else:
                        local_answer='当前没有可查看的账单。请在「账单」确认就诊人与已完成项目。'
            elif demo and (price := _PRICE_QUERY.fullmatch(body.message.strip())):
                pass  # 退出事务后再请求中台，避免长时间锁住会话
            elif demo and re.search('预约|改约|排班|可约时段',body.message) and not re.search('价格|多少钱|报价|费用|过敏|怀孕|出血|疼|痛', body.message):
                local_answer = _DIRECT_VISIT
            else:
                from ..encounters.encounter_api import clinic_progress

                local_answer = clinic_progress(conn,thread,body.message)
        # 同一事务锁内选定路由、持久化服务端轮次及回流消息。客户端编号仅用于本会话去重。
        uses_agent = status == "AI_ACTIVE" and not (explicit or local_answer or price or answered)
        trace_id = patient_turn["hub_trace_id"] if patient_turn else (str(uuid4()) if uses_agent else None)
        if not patient_turn:
            message_id = append(conn, thread, "PATIENT", row["account_id"], body.message, trace=trace_id, flags=turn_key)
            if status == "AI_ACTIVE" and thread["patient_uuid"] and has_clinical_context(body.message):
                enqueue_feedback(conn, thread, "SYSTEM", "CLINIC_FRONT_DESK_AGENT", [message_id], event_id=message_id)
        else:
            message_id = patient_turn["message_id"]
        if explicit:
            status = handoff(conn, thread, "患者在会话中申请转接医师")
        if local_answer:
            append(conn, thread, "AI_CUSTOMER_SERVICE", "诊所智能客服", local_answer,
                   flags={**turn_key, "source":"CLINIC_ENCOUNTER", "reply_to": str(message_id)})
    if status == "HANDOFF_REQUESTED" or (status == "DOCTOR_ACTIVE" and thread["triage_summary"].get("auto_doctor")):
        schedule(http_request, body.thread_id, row["account_id"])
    def stream():
        if status=="HANDOFF_REQUESTED":
            yield event("status",{"message":"已将信息交给主治医生，请等待接诊"})
        if answered or status!="AI_ACTIVE":
            yield event("done",{"status":status})
            return
        if local_answer:
            yield event('answer',{'reply':local_answer,'cards':[],'sender_type':'AI_CUSTOMER_SERVICE'})
            yield event('done',{'status':'AI_ACTIVE'})
            return
        yield event("status",{"message":"正在核验诊所数据"})
        try:
            if price:
                reply, public_cards, trace = quoted_price(price)
                with transaction() as conn:
                    current = get_thread(conn, body.thread_id, account=row["account_id"], lock=True)
                    accepted = current["status"] == "AI_ACTIVE" and not prior_turn(
                        conn, body.thread_id, "AI_CUSTOMER_SERVICE", body.client_msg_id)
                    if accepted:
                        append(conn, current, "AI_CUSTOMER_SERVICE", "诊所智能客服", reply, public_cards, trace,
                               {**turn_key, "source": "MCP_PRICING", "reply_to": str(message_id)})
                if accepted:
                    yield event("answer", {"reply": reply, "cards": public_cards, "sender_type": "AI_CUSTOMER_SERVICE"})
                yield event("done", {"status": current["status"]})
                return
            request=dict(
                session_id=thread["hub_session_id"],
                patient_uuid=str(thread["patient_uuid"] or ""),
                auto_feedback=False,
                role="FRONT_DESK",
                message=body.message,
                client_turn_id=trace_id or str(message_id),
            )
            for kind,data in upstream(request):
                if kind in {"tool_call", "status"}:
                    yield event("status", {"message": data.get("message") or "正在核对本轮查询结果"})
                if kind=="error":
                    raise ValueError("中台暂不可用")
                if kind!="answer":
                    continue
                reply, public_cards, high, flags = guarded_answer(data, body.message)
                reply = patient_reply(reply)
                if not reply:
                    raise ValueError("回复为空")
                with transaction() as conn:
                    current=get_thread(conn,body.thread_id,account=row["account_id"],lock=True)
                    completed = prior_turn(conn, body.thread_id, "AI_CUSTOMER_SERVICE", body.client_msg_id)
                    accepted = current["status"] == "AI_ACTIVE" and not completed
                    if accepted:
                        append(conn,current,"AI_CUSTOMER_SERVICE","诊所智能客服",reply,public_cards,request["client_turn_id"],
                               {**turn_key, "reply_to": str(message_id), "agent_trace_id": data.get("trace_id"),
                                "passed": (data.get("guardrail_verdict") or {}).get("passed") is True,
                                "flags": sorted(flags)})
                        conn.execute("UPDATE clinic_consult_threads SET hub_session_id=%s WHERE thread_id=%s",
                                     (data["session_id"],body.thread_id))
                        if high:
                            reason = ('孕期有创操作咨询需主治医生评估' if 'CLINIC_PREGNANCY_EXTRACTION_REVIEW' in flags
                                      else '中台护栏提示需医生核实')
                            handoff(conn, current, reason, True)
                if accepted and high:
                    schedule(http_request, body.thread_id, row["account_id"])
                if not accepted:
                    yield event("done",{"status":current["status"]})
                    return
                yield event("answer",{"reply":reply,"cards":public_cards,"sender_type":"AI_CUSTOMER_SERVICE"})
                yield event("done",{"status":"HANDOFF_REQUESTED" if high else "AI_ACTIVE"})
                return
            raise ValueError("缺少校验结果")
        except McpInputRequired:
            log.info("咨询返回 input_required 未完成状态（不入库）trace_id=%s", body.thread_id)
            yield event("status", {"message": "需要您补充更多信息后继续核验"})
            yield event("done", {"status": "INPUT_REQUIRED"})
        except (httpx.HTTPError, HTTPException, ValueError, KeyError, TypeError, DatabaseError, McpReplyError) as exc:
            log.warning("咨询失败 trace_id=%s error=%s", body.thread_id, type(exc).__name__)
            yield event("error",{"message":"智能客服暂不可用，可重试或联系主治医生"})
    return StreamingResponse(detached_stream(stream, body.thread_id),media_type="text/event-stream",headers={"X-Accel-Buffering":"no"})
