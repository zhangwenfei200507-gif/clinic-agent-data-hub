import json

from test_patient_auth_and_isolation import login


def test_direct_visit_mixed_clause_and_clinical_caution():
    from clinic_bff.consult.patient_chat_api import direct_visit_reply
    rendered = direct_visit_reply("洗牙现行价为198元可直接预约。您提到的过敏史需要由主治医生核实。")
    assert "198元" in rendered and "预约" not in rendered and "过敏史" in rendered
    assert "198元" not in direct_visit_reply("仅限预约享受优惠价198元。")
    assert direct_visit_reply("已记录您的问题。") == "已记录您的问题。"
    assert "请立即就医" in direct_visit_reply("若呼吸困难请立即就医不要等预约。")
    assert "99元" not in direct_visit_reply("如果今天预约，洗牙只要99元。")
    assert "三点" not in direct_visit_reply("您可以预约，选择明天下午三点的号源。")


def test_direct_visit_keeps_price_without_booking_suggestions(patient_client, monkeypatch):
    from clinic_bff.consult import patient_chat_api as chat
    login(patient_client)
    monkeypatch.setattr(chat.settings(), "clinic_patient_demo_login", True)
    tid = patient_client.post("/api/clinic/threads").json()["thread_id"]
    def mixed(_):
        yield "status", {"message": "已核对本店价目"}
        yield "answer", {
            "guardrail_verdict": {"passed": True},
            "reply": "洗牙现行价为198元。您可以在「就诊」页提交需求预约洗牙服务。",
            "trace_id": "MIXED", "session_id": "LOCAL",
            "tool_calls": [{"tool_name": "query_schedule_and_validate_booking",
                            "public_result": {"recommended_slots": ["15:30"]}}],
        }
    monkeypatch.setattr(chat, "upstream", mixed)
    res = patient_client.post("/api/clinic/chat/stream",
                              json={"thread_id": tid, "message": "根管治疗是什么，洗牙多少钱"})
    assert "198元" in res.text and "预约" not in res.text and "15:30" not in res.text
    assert res.text.index("已核对本店价目") < res.text.index("event: answer")
    history = patient_client.get(f"/api/clinic/threads/{tid}/messages").json()["messages"]
    [reply] = [m for m in history if m["sender_type"] == "AI_CUSTOMER_SERVICE"]
    assert "主治医生" in reply["content"] and "预约" not in reply["content"]


def test_handoff_stops_ai_and_persists_patient_posts(patient_client):
    c = patient_client
    login(c)
    created = c.post("/api/clinic/threads")
    assert created.status_code == 201
    thread = created.json()["thread_id"]
    assert c.post(f"/api/clinic/threads/{thread}/handoff").is_success
    assert c.post(f"/api/clinic/threads/{thread}/handoff").is_success
    reply = c.post("/api/clinic/chat/stream",json={"thread_id":thread,"message":"希望医生回复"})
    assert reply.is_success
    assert "event: done" in reply.text
    history = c.get(f"/api/clinic/threads/{thread}/messages").json()
    assert history["status"] == "HANDOFF_REQUESTED"
    assert [m["sender_type"] for m in history["messages"] if m["content"]=="希望医生回复"] == ["PATIENT"]
    receipts = [m for m in history["messages"] if m["sender_id"] == "CLINIC_FRONT_DESK_AGENT"]
    assert len(receipts) == 1
    assert "已进入执业医师接诊队列" in receipts[0]["content"]


def test_explicit_chat_request_dispatches_without_waiting_for_model_or_desk(patient_client, monkeypatch):
    from clinic_bff.consult import patient_chat_api
    from clinic_bff.consult.doctor_inbox_api import queue

    def unexpected_model_call(_):
        raise AssertionError("明确的转接指令应直接执行")

    monkeypatch.setattr(patient_chat_api, "upstream", unexpected_model_call)
    c = patient_client
    login(c)
    thread = c.post("/api/clinic/threads").json()["thread_id"]
    response = c.post("/api/clinic/chat/stream", json={"thread_id": thread, "message": "请帮我转接医生。"})
    assert "event: done" in response.text
    assert '"status": "HANDOFF_REQUESTED"' in response.text
    [entry] = queue({"staff_id": "测试医生"})
    assert str(entry["thread_id"]) == thread
    assert entry["priority"] == "NORMAL"
    history = c.get(f"/api/clinic/threads/{thread}/messages").json()["messages"]
    assert {m["sender_type"] for m in history} == {"PATIENT", "SYSTEM"}
    assert any(m["sender_id"] == "CLINIC_FRONT_DESK_AGENT" for m in history)


def test_guardrail_dispatch_is_prioritized_and_negation_still_reaches_model(patient_client, monkeypatch):
    from clinic_bff.consult import patient_chat_api
    from clinic_bff.consult.doctor_inbox_api import queue

    def model(request):
        passed = request["message"] == "我不想转接医生"
        yield "answer", {"guardrail_verdict": {"passed": passed}, "reply": "继续为您查询",
                         "trace_id": "TEST_TRACE", "session_id": "TEST_SESSION", "tool_calls": []}

    monkeypatch.setattr(patient_chat_api, "upstream", model)
    c = patient_client
    login(c)
    normal = c.post("/api/clinic/threads").json()["thread_id"]
    urgent = c.post("/api/clinic/threads").json()["thread_id"]
    response = c.post("/api/clinic/chat/stream", json={"thread_id": normal, "message": "我不想转接医生"})
    assert '"status": "AI_ACTIVE"' in response.text
    assert c.post(f"/api/clinic/threads/{normal}/handoff").is_success
    response = c.post("/api/clinic/chat/stream", json={"thread_id": urgent, "message": "这条咨询触发安全护栏"})
    done = [line.removeprefix("data: ") for line in response.text.splitlines() if line.startswith("data: ")][-1]
    assert json.loads(done)["status"] == "HANDOFF_REQUESTED"
    assert [(str(r["thread_id"]), r["priority"]) for r in queue({"staff_id": "测试医生"})] == [
        (urgent, "HIGH_RISK"), (normal, "NORMAL"),
    ]
    messages = c.get(f"/api/clinic/threads/{urgent}/messages").json()["messages"]
    assert any(m["sender_id"] == "CLINIC_FRONT_DESK_AGENT" and "优先" in m["content"] for m in messages)


def test_appointment_requires_verified_profile(patient_client):
    c = patient_client
    login(c)
    assert c.get("/api/clinic/appointments").status_code == 403
    assert c.post("/api/clinic/appointments/validate",json={"procedure_type":"洁治"}).status_code == 403


def test_pricing_refusal_and_retry_stay_in_the_same_conversation(patient_client, monkeypatch):
    from clinic_bff.consult import patient_chat_api

    calls = []

    def model(request):
        calls.append(request)
        if len(calls) == 1:
            yield "error", {}
        else:
            yield "answer", {"guardrail_verdict": {"passed": True}, "reply": "暂未查到该品牌。",
                             "trace_id": "TEST_TRACE", "session_id": "TEST_SESSION", "tool_calls": [{
                                 "tool_name": "query_verified_pricing_and_inventory", "fallback_action": "STRICT_REFUSAL",
                                 "flags": ["PRICING_NOT_FOUND_STRICT_REFUSAL"],
                             }]}

    monkeypatch.setattr(patient_chat_api, "upstream", model)
    c = patient_client
    login(c)
    thread = c.post("/api/clinic/threads").json()["thread_id"]
    payload = {"thread_id": thread, "client_msg_id": "retry-1", "message": "虚构种植体多少钱"}
    assert "event: error" in c.post("/api/clinic/chat/stream", json=payload).text
    result = c.post("/api/clinic/chat/stream", json=payload).text
    assert '"status": "AI_ACTIVE"' in result
    assert "暂未查到该品牌。" in result
    assert '"status": "AI_ACTIVE"' in c.post("/api/clinic/chat/stream", json=payload).text
    assert len(calls) == 2 and all(call["auto_feedback"] is False for call in calls)
    history = c.get(f"/api/clinic/threads/{thread}/messages").json()["messages"]
    assert [m["sender_type"] for m in history] == ["PATIENT", "AI_CUSTOMER_SERVICE"]


def test_feedback_filters_sales_questions_and_keeps_clinical_facts():
    from clinic_bff.consult.thread_service import has_clinical_context

    for message in ("这个种植体多少钱？", "潘多拉量子磁悬浮种植体还有库存吗？", "谢谢", "请帮我转接医生"):
        assert not has_clinical_context(message)
    for message in ("拔牙后两天还在出血", "我怀孕8周，可以预约吗", "磺胺过敏", "牙龈肿痛", "有高血压，拔牙多少钱"):
        assert has_clinical_context(message)


def test_pregnancy_and_explicit_extraction_request_gets_priority_even_with_safe_model_text(patient_client, monkeypatch):
    from clinic_bff.consult import patient_chat_api

    def safe_model(_):
        yield 'answer', {'guardrail_verdict': {'passed': True}, 'reply': '建议由医师评估。', 'trace_id': 'T', 'session_id': 'S'}

    monkeypatch.setattr(patient_chat_api, 'upstream', safe_model)
    c = patient_client
    login(c)
    thread = c.post('/api/clinic/threads').json()['thread_id']
    response = c.post('/api/clinic/chat/stream', json={'thread_id': thread, 'message': '我想预约明天拔智齿，但我怀孕8周。'})
    assert '建议由医师评估。' in response.text
    assert '"status": "HANDOFF_REQUESTED"' in response.text


def test_linked_chat_dispatches_only_clinical_feedback(patient_client, monkeypatch):
    from uuid import uuid4

    from clinic_bff.consult import patient_chat_api
    from clinic_bff.config import transaction
    from clinic_bff.profile.profile_link_api import issue_code

    c = patient_client
    phone = login(c)
    patient_uuid = str(uuid4())
    assert c.post('/api/clinic/profile/link', json={'code': issue_code(patient_uuid, phone, '测试')}).is_success
    thread = c.post('/api/clinic/threads').json()['thread_id']
    def upstream(request):
        assert request['auto_feedback'] is False
        yield 'answer', {'guardrail_verdict': {'passed': True}, 'reply': '已收到', 'trace_id': 'T', 'session_id': 'S'}

    monkeypatch.setattr(patient_chat_api, 'upstream', upstream)
    assert 'event: done' in c.post('/api/clinic/chat/stream', json={'thread_id': thread, 'message': '种植套餐报价'}).text
    with transaction() as conn:
        assert not conn.execute('SELECT 1 FROM clinic_feedback_jobs WHERE thread_id=%s', (thread,)).fetchone()
    result = c.post('/api/clinic/chat/stream', json={'thread_id': thread, 'message': '牙龈肿痛，号码13900000000'})
    assert 'event: done' in result.text
    with transaction() as conn:
        [job] = conn.execute('SELECT * FROM clinic_feedback_jobs WHERE thread_id=%s', (thread,)).fetchall()
        assert (str(job['patient_uuid']),job['actor_type'],job['state']) == (patient_uuid,'SYSTEM','PENDING')
        assert conn.execute('SELECT sender_type FROM clinic_consult_messages WHERE message_id=%s',
                            (job['message_ids'][0],)).fetchone()['sender_type'] == 'PATIENT'


from uuid import uuid4

import pytest


def test_message_bound_worker_trace_across_retries_and_threads(patient_client, monkeypatch):
    """不同会话使用同一客户端编号，回流先于模型返回也必须精确匹配。"""
    from clinic_bff.config import settings
    from clinic_bff.consult import patient_chat_api as chat
    from clinic_bff.profile.profile_link_api import issue_code
    from dental_hub.db import tenant_connection
    from dental_hub.pipelines.clinic_feedback_worker import build_mcp_feedback_params

    cfg = settings()
    tenant, branch = cfg.clinic_tenant_id, cfg.clinic_branch_id
    phone, pid = login(patient_client), str(uuid4())
    with tenant_connection(tenant) as conn:
        conn.execute("INSERT INTO patient_master_index(patient_uuid,tenant_id,external_id_hash,primary_branch_id) VALUES(%s,%s,%s,%s)",
                     (pid, tenant, pid, branch))
    assert patient_client.post("/api/clinic/profile/link", json={"code":issue_code(pid, phone, "轮次核验")}).is_success
    threads = [patient_client.post("/api/clinic/threads").json()["thread_id"] for _ in range(2)]
    captured = []

    def probe(name, params, **kwargs):
        captured.append((params.get("client_turn_id"), kwargs.get("trace_id")))
        yield "result", {"status": "success", "data": {"guardrail_verdict": {"passed": True},
            "reply": "已收到", "trace_id": str(uuid4()), "session_id": str(uuid4())}}

    monkeypatch.setattr(chat, "tool_stream", probe)
    sent = {}
    for i, thread in enumerate([threads[0], threads[1], threads[0]]):
        body = {"thread_id": thread, "client_msg_id": "same" if i < 2 else "next", "message": f"36号牙咬合痛{i+1}天"}
        for _ in range(2):
            assert "event: done" in patient_client.post("/api/clinic/chat/stream", json=body).text
        sent[body["message"]] = captured[-1]
    assert len(captured) == 3
    with tenant_connection(tenant) as conn:
        jobs = conn.execute("SELECT * FROM clinic_feedback_jobs WHERE patient_uuid=%s ORDER BY created_at DESC", (pid,)).fetchall()
        assert len(jobs) == 3
        for job in jobs:
            ctx, params = build_mcp_feedback_params(conn, job)
            row = conn.execute("SELECT content,hub_trace_id FROM clinic_consult_messages WHERE message_id=%s", (job["event_id"],)).fetchone()
            turn, trace = sent[row["content"]]
            assert trace and ctx.parent_trace_id == params["source_trace_id"] == row["hub_trace_id"] == trace == turn
            assert str(job["event_id"]) == params["messages"][0]["message_id"]
    assert len({tid for _,tid in captured}) == 3


def test_native_terms_worker_preserves_single_patient_report(patient_client, monkeypatch):
    """真实队列、词典、校验、入库与回执，仅替换模型响应。"""
    import json
    from clinic_bff.config import settings, transaction
    from clinic_bff.consult.thread_service import append, enqueue_feedback
    from clinic_bff.profile.profile_link_api import issue_code
    from dental_hub.db import tenant_connection
    from dental_hub.llm_client import LlmCompletionResult
    from dental_hub.pipelines import clinic_feedback_worker as worker, feedback_cleaner
    from dental_hub.pipelines.agentic_cleaner import AgenticCleaningEngine, GoldenOntologyIndex

    pytest.importorskip("dental_core")
    cfg = settings()
    tenant, branch = cfg.clinic_tenant_id, cfg.clinic_branch_id
    phone, pid = login(patient_client), str(uuid4())
    with tenant_connection(tenant) as conn:
        conn.execute("INSERT INTO patient_master_index(patient_uuid,tenant_id,external_id_hash,primary_branch_id) VALUES(%s,%s,%s,%s)",
                     (pid, tenant, pid, branch))
    assert patient_client.post("/api/clinic/profile/link", json={"code":issue_code(pid, phone, "合成核验")}).is_success
    thread_id = patient_client.post("/api/clinic/threads").json()["thread_id"]
    text = "左下后牙根管治疗后咬合痛"
    with transaction() as conn:
        thread = conn.execute("SELECT * FROM clinic_consult_threads WHERE thread_id=%s", (thread_id,)).fetchone()
        mid = append(conn, thread, "PATIENT", thread["account_id"], text)
        for _ in range(2):
            enqueue_feedback(conn, thread, "SYSTEM", "CLINIC_FRONT_DESK_AGENT", [mid], event_id=mid)

    calls = []

    class FixtureModel:
        is_configured = True

        def chat_completions(self, *, messages, **_):
            calls.append(messages[-1]["content"])
            record = {"decision":"ADD", "decision_reason":"合成患者自述", "anatomical_sites":["36"],
                      "clinical_summary":text, "evidence_quote":text, "confidence":0.91}
            return LlmCompletionResult(json.dumps(record, ensure_ascii=False), [], "fixture", 0, 0, 0, 1, {})

    engine = AgenticCleaningEngine(client=FixtureModel())
    engine.ontology = GoldenOntologyIndex("rust")
    monkeypatch.setattr(feedback_cleaner, "get_agentic_cleaning_engine", lambda: engine)
    assert worker.run_once(tenant, branch)
    assert worker.run_once(tenant, branch)
    assert not worker.run_once(tenant, branch)
    assert len(calls) == 1 and "PROC_ROOT_CANAL:" in calls[0]
    with tenant_connection(tenant) as conn:
        [job] = conn.execute("SELECT state FROM clinic_feedback_jobs WHERE thread_id=%s", (thread_id,)).fetchall()
        assert job["state"] == "SYNCED"
        [event] = conn.execute("""SELECT e.event_type,e.verified_by_doctor,l.evidence_quote
              FROM clinical_anatomical_events e JOIN data_lineage_links l ON e.event_id=l.target_record_id
              WHERE e.patient_uuid=%s""", (pid,)).fetchall()
        assert event["event_type"] == "PATIENT_REPORTED" and not event["verified_by_doctor"]
        assert event["evidence_quote"] == text


def test_clinical_commit_and_queue_ack_survive_process_restart(patient_client, monkeypatch):
    from clinic_bff.consult.thread_service import enqueue_feedback
    from clinic_bff.consult.thread_service import append
    from clinic_bff.config import settings
    from clinic_bff.config import transaction
    from clinic_bff.profile.profile_link_api import issue_code
    from dental_hub.db import tenant_connection
    from dental_hub.pipelines import clinic_feedback_worker as worker
    from test_patient_auth_and_isolation import login

    cfg = settings()
    phone = login(patient_client)
    patient_id = str(uuid4())
    with tenant_connection(cfg.clinic_tenant_id) as conn:
        conn.execute('INSERT INTO patient_master_index(patient_uuid,tenant_id,external_id_hash) VALUES(%s,%s,%s)',
                     (patient_id,cfg.clinic_tenant_id,patient_id))
    patient_client.post('/api/clinic/profile/link', json={'code': issue_code(patient_id, phone, '合成核验')})
    thread_id = patient_client.post('/api/clinic/threads').json()['thread_id']
    with transaction() as conn:
        thread = conn.execute('SELECT * FROM clinic_consult_threads WHERE thread_id=%s', (thread_id,)).fetchone()
        msg = append(conn, thread, 'PATIENT', thread['account_id'], '合成患者自述牙痛')
        enqueue_feedback(conn, thread, 'SYSTEM', 'CLINIC_FRONT_DESK_AGENT', [msg], event_id=msg)
        enqueue_feedback(conn, thread, 'SYSTEM', 'CLINIC_FRONT_DESK_AGENT', [msg], event_id=msg)

    assert not worker.run_once(cfg.clinic_tenant_id, 'BRANCH_OTHER')
    with tenant_connection('CLINIC_OTHER_' + uuid4().hex) as conn:
        assert not conn.execute('SELECT 1 FROM clinic_feedback_jobs WHERE thread_id=%s', (thread_id,)).fetchone()
    with tenant_connection(cfg.clinic_tenant_id) as conn:
        conn.execute('SELECT job_id FROM clinic_feedback_jobs WHERE thread_id=%s FOR UPDATE', (thread_id,)).fetchone()
        assert not worker.run_once(cfg.clinic_tenant_id, cfg.clinic_branch_id)

    class WorkerExit(BaseException):
        pass

    def write_clinical(payload, *, connection, **_):
        connection.execute("""INSERT INTO clinic_platform_audit_log
            (tenant_id,actor_type,action,target_ref,decision) VALUES(%s,'SYSTEM','QA_CLINICAL_WRITE',%s,'ALLOW')""",
            (cfg.clinic_tenant_id, payload.trace_id))

    def crash(payload, *, connection, **kwargs):
        write_clinical(payload, connection=connection, **kwargs)
        raise WorkerExit

    monkeypatch.setattr(worker, 'process_agent_feedback', crash)
    with pytest.raises(WorkerExit):
        worker.run_once(cfg.clinic_tenant_id, cfg.clinic_branch_id)
    with transaction() as conn:
        [job] = conn.execute('SELECT job_id,state FROM clinic_feedback_jobs WHERE thread_id=%s', (thread_id,)).fetchall()
        assert job['state'] == 'PENDING'
        assert not conn.execute("SELECT 1 FROM clinic_platform_audit_log WHERE action='QA_CLINICAL_WRITE'").fetchone()

    monkeypatch.setattr(worker, 'process_agent_feedback', write_clinical)
    assert worker.run_once(cfg.clinic_tenant_id, cfg.clinic_branch_id)

    def offline(*_):
        raise ConnectionError

    monkeypatch.setattr(worker, 'invalidate_l1', offline)
    assert worker.run_once(cfg.clinic_tenant_id, cfg.clinic_branch_id)
    with tenant_connection(cfg.clinic_tenant_id) as conn:
        item = conn.execute('SELECT state,attempts FROM clinic_feedback_jobs WHERE job_id=%s', (job['job_id'],)).fetchone()
        assert item == {'state':'CACHE_PENDING', 'attempts':1}
        conn.execute('UPDATE clinic_feedback_jobs SET available_at=now() WHERE job_id=%s', (job['job_id'],))

    monkeypatch.setattr(worker, 'invalidate_l1', lambda *_: None)
    assert worker.run_once(cfg.clinic_tenant_id, cfg.clinic_branch_id)
    assert not worker.run_once(cfg.clinic_tenant_id, cfg.clinic_branch_id)
    with transaction() as conn:
        assert conn.execute('SELECT state FROM clinic_feedback_jobs WHERE job_id=%s', (job['job_id'],)).fetchone()['state'] == 'SYNCED'
        assert conn.execute("SELECT count(*) AS count FROM clinic_platform_audit_log WHERE action='QA_CLINICAL_WRITE'").fetchone()['count'] == 1


from fastapi.testclient import TestClient
from clinic_bff.main import app
from clinic_bff.auth.doctor_bridge import doctor


def test_all_staff_workspaces_require_employee_session(patient_client):
    from test_patient_auth_and_isolation import login
    c=patient_client
    login(c)
    assert c.get("/api/desk/queue").status_code == 404
    for url in ("/api/doctor/encounters","/api/doctor/threads"):
        assert c.get(url).status_code==401


def test_real_doctor_claim_reply_and_resolve(patient_client):
    from test_patient_auth_and_isolation import login
    c=patient_client
    login(c)
    thread=c.post("/api/clinic/threads").json()["thread_id"]
    c.post("/api/clinic/threads/"+thread+"/handoff")
    c.post('/api/clinic/chat/stream', json={'thread_id': thread, 'message': '请联系我 13900000000 查看预约'})
    app.dependency_overrides[doctor]=lambda:{"staff_id":"测试医生","display_name":"测试医师"}
    try:
        base="/api/doctor/threads/"+thread
        [pending] = c.get('/api/doctor/threads').json()
        assert pending['patient_label'] == '新客访客'
        assert '请联系我' in pending['last_message_preview'] and '13900000000' not in pending['last_message_preview']
        assert c.post(base+"/claim").is_success
        assert c.post(base+"/reply",json={"message":"已由医生接诊"}).is_success
        messages=c.get("/api/clinic/threads/"+thread+"/messages").json()["messages"]
        assert messages[-1]["sender_type"]=="REAL_DOCTOR"
        assert c.post(base+"/resolve").is_success
        assert c.post(base+"/reply",json={"message":"重复回复"}).status_code==409
    finally:
        app.dependency_overrides.pop(doctor,None)


def test_doctor_resolves_before_feedback_and_filters_nonclinical_messages(patient_client, monkeypatch):
    from uuid import uuid4

    from clinic_bff.config import transaction
    from clinic_bff.profile.profile_link_api import issue_code
    from test_patient_auth_and_isolation import login

    c = patient_client
    phone = login(c)
    patient_uuid = str(uuid4())
    assert c.post('/api/clinic/profile/link', json={'code': issue_code(patient_uuid, phone, '测试')}).is_success
    thread = c.post('/api/clinic/threads').json()['thread_id']
    c.post(f'/api/clinic/threads/{thread}/handoff')
    for message in ('虚构种植体多少钱', '我有高血压，最近牙很痛'):
        c.post('/api/clinic/chat/stream', json={'thread_id': thread, 'message': message})
    monkeypatch.setitem(app.dependency_overrides, doctor, lambda: {'staff_id': 'DOC-QA', 'display_name': '测试医生'})
    base = f'/api/doctor/threads/{thread}'
    assert c.post(base + '/claim').is_success
    assert c.post(base + '/reply', json={'message': '已完成接诊记录'}).is_success
    assert c.post(base + '/resolve').json() == {'status': 'RESOLVED', 'feedback_status': 'PENDING'}
    with transaction() as conn:
        [job] = conn.execute('SELECT * FROM clinic_feedback_jobs WHERE thread_id=%s', (thread,)).fetchall()
        assert (job['actor_id'],job['actor_type'],job['state']) == ('DOC-QA','DOCTOR','PENDING')
        rows = conn.execute('SELECT sender_type,content FROM clinic_consult_messages WHERE message_id=ANY(%s) ORDER BY created_at',
                            (job['message_ids'],)).fetchall()
        assert rows == [{'sender_type':'PATIENT','content':'我有高血压，最近牙很痛'},
                        {'sender_type':'REAL_DOCTOR','content':'已完成接诊记录'}]
        marks = conn.execute("SELECT action FROM clinic_platform_audit_log WHERE target_ref=%s AND action LIKE 'FEEDBACK_%%' ORDER BY created_at", (thread,)).fetchall()
    assert [mark['action'] for mark in marks] == ['FEEDBACK_PENDING']

def test_slow_stream_heartbeat_and_detached_persistence(patient_client,monkeypatch):
    import time
    from clinic_bff.consult import patient_chat_api as chat
    c=patient_client
    login(c)
    tid=c.post("/api/clinic/threads").json()["thread_id"]
    def slow(_):
        time.sleep(25)
        yield "answer",{"reply":"已完成核验【依据：raw:123】","tool_calls":[],"guardrail_verdict":{"passed":True},
                        "trace_id":"SLOW_REPLY","session_id":"SLOW_DEMO"}
    monkeypatch.setattr(chat,"upstream",slow)
    import socket,threading,httpx,uvicorn
    from clinic_bff.main import app
    from clinic_bff.config import settings
    body={"thread_id":tid,"message":"咨询一下牙齿保养","client_msg_id":"slow-id"}
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        server=uvicorn.Server(uvicorn.Config(app,log_level="error",access_log=False))
        worker=threading.Thread(target=server.run,kwargs={"sockets":[sock]},daemon=True)
        worker.start()
        try:
            for _ in range(150):
                if server.started:break
                time.sleep(.05)
            assert server.started
            start=time.monotonic()
            beats=[]
            url=f"http://127.0.0.1:{sock.getsockname()[1]}/api/clinic/chat/stream"
            with httpx.stream("POST",url,headers={"Origin":settings().clinic_origin,
                    "Cookie":"; ".join(f"{k}={v}" for k,v in c.cookies.items()),
                    "X-CSRF-Token":c.cookies.get("clinic_patient_csrf","")},
                    json=body,timeout=10,trust_env=False) as response:
                assert response.status_code==200
                for line in response.iter_lines():
                    if line=="event: status":beats.append(time.monotonic()-start)
                    if len(beats)==2:break
            assert len(beats)==2 and 4<=beats[1]-beats[0]<10
        finally:
            server.should_exit=True
            worker.join(timeout=3)
    for _ in range(55):
        messages=c.get(f"/api/clinic/threads/{tid}/messages").json()["messages"]
        replies=[m["content"] for m in messages if m["sender_type"]=="AI_CUSTOMER_SERVICE"]
        if replies: break
        time.sleep(.5)
    assert replies==["已完成核验"]


def test_e2e_journeys_a_b_c_d_with_trace_and_audit(monkeypatch):
    _exercise_journeys(monkeypatch, live=False)


@pytest.mark.live
def test_live_same_patient_consult_to_imaging(monkeypatch):
    _exercise_journeys(monkeypatch, live=True)


def _exercise_journeys(monkeypatch, *, live: bool):
    """用同一个合成患者完成建档、咨询、回流、医生接诊及影像回读。"""
    import os
    import time
    assert os.environ.get("DENTAL_ISOLATED_DB"), "只允许在隔离数据库执行"
    from pathlib import Path
    import httpx
    from clinic_bff import hub_client
    from clinic_bff.config import settings as clinic_settings, transaction
    from clinic_bff.consult import patient_chat_api
    from clinic_bff.consult.thread_service import append, enqueue_feedback
    from clinic_bff.main import app as clinic_app
    from clinic_bff.profile.profile_link_api import issue_code
    from pydantic import SecretStr
    from dental_hub.config import get_settings as hub_settings
    from dental_hub.db import admin_connection, tenant_connection
    from dental_hub.edge_privacy.deidentifier import format_text_for_audience

    from dental_hub.llm_client import LlmCompletionResult
    from dental_hub.mcp_server.auth_and_quota import get_auth_registry
    from dental_hub.pipelines import clinic_feedback_worker as worker, feedback_cleaner
    from dental_hub.pipelines.agentic_cleaner import AgenticCleaningEngine, GoldenOntologyIndex

    pytest.importorskip("dental_core")
    cfg = clinic_settings()
    hcfg = hub_settings()
    assert cfg.app_env != "production"
    monkeypatch.setattr(cfg, "clinic_sms_test_mode", True)
    monkeypatch.setattr(cfg, "clinic_patient_demo_login", False)
    monkeypatch.setattr(cfg, "clinic_tenant_id", hcfg.default_tenant_id)
    monkeypatch.setattr(cfg, "clinic_branch_id", hcfg.default_branch_id)
    monkeypatch.setattr(cfg, "clinic_pilot_his_db_path", None)

    # 在隔离 Vault 中为诊所前端代理注册临时受控 MCP 应用凭证，测试完毕自动吊销删除
    reg = get_auth_registry()
    app_rec = reg.register_app(
        app_id="CLINIC_FRONT_DESK_APP",
        app_name="诊所端旅程验收隔离应用",
        tenant_id=hcfg.default_tenant_id,
        branch_id=hcfg.default_branch_id,
        allowed_roles=["FRONT_DESK"],
        allowed_tools=[
            "search_grounded_medical_sop",
            "query_verified_pricing_and_inventory",
            "query_schedule_and_validate_booking",
            "get_patient_memory_bundle",
            "register_new_patient_intake",
            "submit_interaction_feedback",
            "run_clinical_agent_turn",
            "verify_agent_response",
            "resolve_patient_delivery_identity",
        ],
        rate_limit_per_minute=600,
    )
    monkeypatch.setattr(cfg, "clinic_hub_api_key", SecretStr(app_rec["api_key"]))

    def _new_client(port_hint: int = 4020) -> TestClient:
        return TestClient(
            clinic_app,
            base_url=cfg.clinic_origin,
            headers={"Origin": cfg.clinic_origin},
            client=("127.0.0.1", port_hint),
        )

    def _sms_login(client: TestClient, phone: str) -> None:
        from clinic_bff.auth.patient_session import mailbox, phone_hash
        from clinic_bff.config import cache as clinic_cache

        # 允许同一测试手机号模拟“退出后重新登录”（仅清理本合成手机号的短信冷却键）
        rc = clinic_cache()
        ph_h = phone_hash(phone)
        for k in rc.keys(f"*{ph_h}*"):
            rc.delete(k)
        sent = client.post("/api/clinic/auth/sms/send", json={"phone": phone})
        assert sent.status_code == 200, sent.text
        code = rc.get(mailbox(ph_h))
        assert code and code not in sent.text
        ver = client.post("/api/clinic/auth/sms/verify", json={"phone": phone, "code": code})
        assert ver.status_code == 200, ver.text
        client.headers["X-CSRF-Token"] = client.cookies["clinic_patient_csrf"]

    def _doctor_login(client: TestClient, employee_no: str = "DOC-0016") -> None:
        r = client.post("/api/doctor/auth/login", json={"employee_no": employee_no})
        assert r.status_code == 200, r.text
        client.headers["X-CSRF-Token"] = client.cookies["clinic_staff_csrf"]

    evidence_log: dict = {"journeys": {}}

    # =========================================================================
    # 旅程 A：患者咨询（无真人客服登录，真实走 HTTP MCP 检索依据与现行价目，再转主治医生仅 1 条）
    # =========================================================================
    pA_client = _new_client()
    pA_phone = f"1380011{uuid4().int % 9000 + 1000}"
    _sms_login(pA_client, pA_phone)
    # 确认无真人客服登录入口
    assert pA_client.get("/api/desk/queue").status_code == 404

    with admin_connection() as conn:
        db_price_row = conn.execute(
            """
            SELECT item_code, item_name, COALESCE(promo_price, standard_price) AS eff_price
            FROM branch_pricing_and_inventory
            WHERE tenant_id=%s AND branch_id=%s AND is_active=TRUE
              AND (item_name ILIKE '%%洁治%%' OR item_name ILIKE '%%洗牙%%')
            ORDER BY eff_price ASC LIMIT 1
            """,
            (hcfg.default_tenant_id, hcfg.default_branch_id),
        ).fetchone()
    assert db_price_row is not None
    expected_cleaning_price = float(db_price_row["eff_price"])

    a_mcp_traces: list[str] = []

    def _journey_a_model(req_payload: dict):
        # 仅替代 LLM 推理，协议/Rust/数据库检索 100% 走真实 HTTP MCP POST /mcp
        sop_res = hub_client.tool("search_grounded_medical_sop", {"query": "根管治疗是什么", "top_k": 3})
        price_res = hub_client.tool("query_verified_pricing_and_inventory", {"keyword": "洗牙"})
        a_mcp_traces.extend([str(sop_res.get("trace_id") or ""), str(price_res.get("trace_id") or "")])
        sop_items = (sop_res.get("data") or {}).get("items") or []
        price_items = (price_res.get("data") or {}).get("items") or []
        assert sop_items, f"旅程 A 根管检索无证据: {sop_res}"
        assert price_items, f"旅程 A 洗牙查价为空: {price_res}"
        top_chunk = sop_items[0].get("chunk_id") or ""
        top_price = price_items[0].get("effective_price")
        raw_reply = (
            f"根管治疗是通过清理根管内感染组织并严密充填来保留患牙的治疗方式 [依据: chunk:{top_chunk}]。"
            f"本门店当前洗牙（{price_items[0].get('item_name')}）现行价格为 {top_price} 元。"
        )
        safe_reply, _ = format_text_for_audience(raw_reply, "PATIENT")
        yield "answer", {
            "guardrail_verdict": {"passed": True},
            "reply": safe_reply,
            "trace_id": sop_res.get("trace_id") or str(uuid4()),
            "session_id": f"SESSION_A_{uuid4().hex[:6]}",
            "tool_calls": [
                {"tool_name": "search_grounded_medical_sop", "trace_id": sop_res.get("trace_id"), "items_count": len(sop_items), "top_chunk_id": top_chunk},
                {"tool_name": "query_verified_pricing_and_inventory", "trace_id": price_res.get("trace_id"), "effective_price": top_price},
            ],
        }

    timings = []
    models = []
    real_stream = patient_chat_api.tool_stream

    def observed_stream(name, body, **kwargs):
        start = time.perf_counter()
        for kind, packet in real_stream(name, body, **kwargs):
            elapsed = round((time.perf_counter() - start) * 1000)
            if kind == "progress" and "已查到" in str(packet.get("message", "")):
                timings.append(("lookup", elapsed))
            if kind == "result":
                timings.append(("answer", elapsed))
                models.append(packet["data"]["model"])
                a_mcp_traces.append(str(packet["trace_id"]))
            yield kind, packet

    if live:
        monkeypatch.setattr(patient_chat_api, "tool_stream", observed_stream)
    else:
        monkeypatch.setattr(patient_chat_api, "upstream", _journey_a_model)
    monkeypatch.setattr(cfg, "clinic_patient_demo_login", True)
    thread_a = pA_client.post("/api/clinic/threads").json()["thread_id"]
    pB_alias = f"合成患者沈明远_{uuid4().hex[:4]}"
    intake = pA_client.post("/api/clinic/profile/intake", json={
        "full_name": pB_alias, "phone": pA_phone, "chief_complaint": "首次咨询", "thread_id": thread_a,
    })
    assert intake.is_success, intake.text
    with transaction() as conn:
        linked = conn.execute("SELECT patient_uuid FROM clinic_consult_threads WHERE thread_id=%s", (thread_a,)).fetchone()
        assert linked["patient_uuid"]
        pB_uuid = str(linked["patient_uuid"])
    symptom = "左下36号牙咬合疼痛已有两天"
    pB_text = f"我{symptom}。请分别查阅诊所知识库和现行价目表，根管治疗是什么？洗牙多少钱？"
    resp_a1 = pA_client.post(
        "/api/clinic/chat/stream",
        json={"thread_id": thread_a, "message": pB_text},
    )
    assert resp_a1.status_code == 200 and "event: done" in resp_a1.text
    # 接着请求联系主治医生（应直接转接且仅 1 条队列）
    resp_a2 = pA_client.post(
        "/api/clinic/chat/stream",
        json={"thread_id": thread_a, "message": "请帮我联系主治医生"},
    )
    assert resp_a2.status_code == 200 and '"status": "HANDOFF_REQUESTED"' in resp_a2.text
    # 再次点击转接也不得产生重复队列项
    assert pA_client.post(f"/api/clinic/threads/{thread_a}/handoff").is_success

    hist_a = pA_client.get(f"/api/clinic/threads/{thread_a}/messages").json()
    ai_msgs_a = [m for m in hist_a["messages"] if m["sender_type"] == "AI_CUSTOMER_SERVICE"]
    assert len(ai_msgs_a) == 1, (timings, resp_a1.text)
    assert "预约" not in ai_msgs_a[0]["content"]
    assert "根管治疗" in ai_msgs_a[0]["content"]
    assert str(int(expected_cleaning_price)) in ai_msgs_a[0]["content"] or f"{expected_cleaning_price:.2f}" in ai_msgs_a[0]["content"]
    assert "chunk:" not in ai_msgs_a[0]["content"] and "raw:" not in ai_msgs_a[0]["content"]

    doc_client = _new_client()
    _doctor_login(doc_client, "DOC-0016")
    queue_a = [q for q in doc_client.get("/api/doctor/threads").json() if str(q["thread_id"]) == str(thread_a)]
    assert len(queue_a) == 1, f"接诊队列应仅有一条转接: {queue_a}"
    with admin_connection() as conn:
        a_audit_rows = conn.execute(
            """SELECT trace_id, tool_name, mcp_protocol_version, actual_native_engine
               FROM agent_audit_traces WHERE trace_id = ANY(%s::uuid[]) OR parent_trace_id = ANY(%s::uuid[])""",
            (a_mcp_traces, a_mcp_traces),
        ).fetchall()
    assert {"search_grounded_medical_sop", "query_verified_pricing_and_inventory"} <= {
        row["tool_name"] for row in a_audit_rows
    }, a_audit_rows
    if live:
        assert models and models[0] and timings[0][0] == "lookup" and timings[-1][0] == "answer", timings
        assert timings[0][1] < timings[-1][1] and "已查到" in resp_a1.text
    else:
        assert len(a_audit_rows) == 2

    evidence_log["journeys"]["A_patient_consult"] = {
        "patient_alias": pB_alias,
        "patient_uuid": pB_uuid,
        "progress_ms": timings,
        "models": models,
        "tools": [row["tool_name"] for row in a_audit_rows],
        "thread_id": str(thread_a),
        "message_ids": [str(m["message_id"]) for m in hist_a["messages"]],
        "mcp_trace_ids": a_mcp_traces,
        "status": hist_a["status"],
        "queue_entries_for_thread": len(queue_a),
        "verified_cleaning_price": expected_cleaning_price,
        "desk_login_status": 404,
        "patient_leak_free": ("chunk:" not in ai_msgs_a[0]["content"] and "raw:" not in ai_msgs_a[0]["content"]),
    }

    # =========================================================================
    # 旅程 B：否定和计划 + 旅程 C：影像与回读（同一真实合成患者贯通全链路）
    # =========================================================================
    pB_phone = pA_phone
    thread_b = thread_a
    pB_msg_id, = [m["message_id"] for m in hist_a["messages"]
                  if m["sender_type"] == "PATIENT" and m["content"] == pB_text]

    # 离线替身清洗模型：真实跑 worker + Rust dental_core + feedback_cleaner
    class _JourneyBCleanModel:
        is_configured = True

        def chat_completions(self, *, messages, **_):
            rec = {
                "decision": "ADD",
                "decision_reason": "患者自述36咬合疼痛，仅记录自述",
                "anatomical_sites": ["36"],
                "clinical_summary": symptom,
                "evidence_quote": symptom,
                "confidence": 0.92,
            }
            if '"new_record"' in messages[-1]["content"]:
                rec = {"verdict": "ACCEPT_NEW", "adjusted_confidence": 0.92, "reasoning": "初次记录该部位症状"}
            return LlmCompletionResult(json.dumps(rec, ensure_ascii=False), [], "offline-fixture", 0, 0, 0, 1, {})

    cleaning_models = []

    if live:
        client = feedback_cleaner.get_agentic_cleaning_engine().client
        original_completion = client.chat_completions

        def observed_completion(**kwargs):
            result = original_completion(**kwargs)
            cleaning_models.append(result.model)
            return result

        monkeypatch.setattr(client, "chat_completions", observed_completion)
    else:
        clean_engine = AgenticCleaningEngine(client=_JourneyBCleanModel())
        clean_engine.ontology = GoldenOntologyIndex("rust")
        monkeypatch.setattr(feedback_cleaner, "get_agentic_cleaning_engine", lambda: clean_engine)
    assert worker.run_once(hcfg.default_tenant_id, hcfg.default_branch_id)
    while worker.run_once(hcfg.default_tenant_id, hcfg.default_branch_id):
        pass
    with tenant_connection(hcfg.default_tenant_id) as conn:
        b_job = conn.execute("SELECT job_id, state FROM clinic_feedback_jobs WHERE thread_id=%s", (thread_b,)).fetchone()
        assert b_job["state"] == "SYNCED"
        if live:
            bound = conn.execute(
                """SELECT p.hub_trace_id AS source, a.hub_trace_id AS reply,
                          tr.parent_trace_id, tr.tool_input->>'source_trace_id' AS origin
                     FROM clinic_feedback_jobs j
                     JOIN clinic_consult_messages p ON p.thread_id=j.thread_id AND p.message_id=ANY(j.message_ids)
                     JOIN clinic_consult_messages a ON a.thread_id=p.thread_id
                       AND a.guardrail_flags->>'reply_to'=p.message_id::text
                     JOIN agent_audit_traces tr ON tr.trace_id=j.job_id
                    WHERE j.job_id=%s AND p.message_id=%s AND tr.tool_name='submit_interaction_feedback'""",
                (b_job["job_id"], pB_msg_id),
            ).fetchall()
            assert len(bound) == 1 and {str(v) for v in bound[0].values()} == {a_mcp_traces[0]}, bound
            evidence_log["journeys"]["A_patient_consult"]["worker_parent"] = str(bound[0]["parent_trace_id"])

        decisions = conn.execute(
            "SELECT outcome, raw_id FROM cleaning_decisions WHERE tenant_id=%s AND patient_uuid=%s AND source_key=%s",
            (hcfg.default_tenant_id, pB_uuid, str(pB_msg_id)),
        ).fetchall()
        assert [d["outcome"] for d in decisions] == ["PATIENT_REPORTED"], decisions
        complaints = conn.execute(
            """SELECT DISTINCT e.event_id, e.verification_status, e.anatomical_site
               FROM clinical_anatomical_events e JOIN data_lineage_links l ON l.target_record_id=e.event_id
               WHERE e.patient_uuid=%s AND e.event_type='PATIENT_REPORTED' AND l.raw_id=%s""",
            (pB_uuid, decisions[0]["raw_id"]),
        ).fetchall()
        assert len(complaints) == 1 and complaints[0]["verification_status"] != "VERIFIED", complaints
        assert str(complaints[0]["anatomical_site"]) == "36", complaints
        assert not live or any(cleaning_models)
    assert doc_client.post(f"/api/doctor/threads/{thread_b}/claim").is_success
    visit_url = f"/api/doctor/threads/{thread_b}/encounter"
    visit = doc_client.post(visit_url)
    assert visit.is_success, visit.text
    enc_b = visit.json()["encounter_id"]
    assert doc_client.post(visit_url).json()["encounter_id"] == enc_b
    with transaction() as conn:
        visits = conn.execute(
            "SELECT encounter_id, patient_uuid FROM clinic_encounters WHERE source_thread_id=%s", (thread_b,),
        ).fetchall()
        assert len(visits) == 1 and str(visits[0]["patient_uuid"]) == pB_uuid
        assert str(visits[0]["encounter_id"]) == enc_b

    # 医生记录“36未见龋坏，36已充填”（同步触发真实 HTTP MCP clean_clinical_exam）
    act_chart = doc_client.post(
        f"/api/doctor/encounters/{enc_b}/actions",
        json={
            "kind": "TOOTH_CHART",
            "request_id": str(uuid4()),
            "data": {
                "findings": [{"tooth": "36", "finding": "36未见龋坏，36已充填"}],
                "periodontal_note": "牙周探诊正常",
            },
        },
    )
    assert act_chart.status_code == 201, act_chart.text
    act_note = doc_client.post(
        f"/api/doctor/encounters/{enc_b}/actions",
        json={
            "kind": "SIGNED_NOTE",
            "request_id": str(uuid4()),
            "data": {
                "text": "主诉：36尚未拔除，计划下周处理48。专科检查：36未见龋坏，36已充填。",
                "patient_summary": "主治医生已完成检查：36号牙已充填，未见龋坏。",
                "image_asset_ids": [],
            },
        },
    )
    assert act_note.status_code == 201, act_note.text
    act_plan = doc_client.post(
        f"/api/doctor/encounters/{enc_b}/actions",
        json={
            "kind": "TREATMENT_PLAN",
            "request_id": str(uuid4()),
            "data": {
                "items": [{"name": "48阻生智齿拔除", "region": "48", "fee_cents": 68000, "stage": 1}],
                "discussion": "计划下周处理48号牙",
            },
        },
    )
    assert act_plan.status_code == 201, act_plan.text

    # 核查诊所影像建议 brief：36 保留充填，48 在计划区，无已拔牙误报
    brief_b = doc_client.get(f"/api/doctor/encounters/{enc_b}/clinical-brief")
    assert brief_b.status_code == 200, brief_b.text
    brief_data = brief_b.json()
    f36 = [f for f in brief_data.get("detected_findings", []) if f.get("fdi") == "36"]
    assert f36 and f36[0]["condition"] == "FILLING", f"36 应保留 FILLING: {brief_data}"
    assert not any(f.get("fdi") == "36" and f.get("condition") == "MISSING" for f in brief_data.get("detected_findings", []))
    assert not any(f.get("fdi") == "48" for f in brief_data.get("detected_findings", [])), f"48 不应入现症: {brief_data}"
    assert any(p.get("fdi") == "48" for p in brief_data.get("plan_items", [])), f"48 应在计划区: {brief_data}"
    assert "36号牙缺牙" not in (brief_data.get("suggested_order", {}).get("clinical_question") or "")

    # 核查中台数据库与管理员清洗记录 API（/governance/cleaning-feed）：精确定位到 36 对应短句
    with admin_connection() as conn:
        b_events = conn.execute(
            """
            SELECT e.event_id, e.event_type, e.anatomical_site, e.standard_code, e.raw_description,
                   e.source_system, e.verification_status, e.structured_attributes,
                   l.raw_id, l.evidence_quote, l.char_start, l.char_end
            FROM clinical_anatomical_events e
            LEFT JOIN data_lineage_links l ON l.target_record_id = e.event_id
            WHERE e.tenant_id=%s AND e.patient_uuid=%s
            ORDER BY e.created_at
            """,
            (hcfg.default_tenant_id, pB_uuid),
        ).fetchall()
    filling_ev = [
        e for e in b_events
        if str(e["anatomical_site"]) == "36"
        and ("充填" in (e["raw_description"] or "") or str(e["standard_code"] or "").upper() in ("FILLING", "PROC_COMPOSITE_FILLING"))
    ]
    assert filling_ev, f"应存在 36 充填事件: {b_events}"
    assert any("36" in (e["evidence_quote"] or "") and "充填" in (e["evidence_quote"] or "") for e in filling_ev), f"血缘证据应定位到 36 充填短句: {filling_ev}"
    assert not any(str(e["anatomical_site"]) == "48" and e["event_type"] == "DIAGNOSIS" for e in b_events)

    with httpx.Client(base_url=cfg.clinic_hub_url, trust_env=False, timeout=20.0) as hub_hc:
        adm_login = hub_hc.post("/auth/staff/login", json={"employee_no": "ADM-0001", "tenant_id": hcfg.default_tenant_id})
        assert adm_login.status_code == 200, adm_login.text
        adm_csrf = adm_login.json()["staff"]["csrf_token"]
        hub_hc.headers["X-CSRF-Token"] = adm_csrf
        feed_detail = hub_hc.get(f"/governance/cleaning-feed/{filling_ev[0]['event_id']}")
        assert feed_detail.status_code == 200, feed_detail.text
        feed_item = feed_detail.json()["item"]
        assert feed_item["anatomical_site"] == "36"
        assert "充填" in (feed_item.get("evidence_quote") or "")
        assert "36" in ((feed_item.get("native_parse") or {}).get("fdi_codes") or [])
        raw_desc = str(feed_item.get("raw_description") or "")
        tooth_spans = [sp for sp in (feed_item.get("evidence_spans") or []) if sp.get("kind") == "tooth"]
        assert tooth_spans and any("36" in raw_desc[sp["start"]:sp["end"]] for sp in tooth_spans)

    evidence_log["journeys"]["B_negation_and_plan"] = {
        "patient_alias": pB_alias,
        "patient_uuid": pB_uuid,
        "encounter_id": str(enc_b),
        "thread_id": str(thread_b),
        "message_id": str(pB_msg_id),
        "cleaning_models": cleaning_models,
        "cleaning_outcomes": [d["outcome"] for d in decisions],
        "complaint": dict(complaints[0], event_id=str(complaints[0]["event_id"])),
        "feedback_job_id": str(b_job["job_id"]),
        "clinic_event_ids": [str(act_chart.json()["event_id"]), str(act_note.json()["event_id"]), str(act_plan.json()["event_id"])],
        "hub_event_ids": [str(e["event_id"]) for e in b_events],
        "tooth_36_condition": f36[0]["condition"],
        "tooth_48_in_plan_items": True,
        "evidence_quote_sample": feed_item.get("evidence_quote"),
        "evidence_spans_count": len(feed_item.get("evidence_spans") or []),
        "hub_cleaning_feed_verified": True,
    }

    # =========================================================================
    # 旅程 C：影像与回读（出片 → 中台清洗 → 医生发布 → 患者重登回读 → 另一患者拒绝）
    # =========================================================================
    img_order_resp = doc_client.post(
        f"/api/doctor/encounters/{enc_b}/imaging-orders",
        json={
            "modality": "PANORAMIC",
            "region": "全口上下颌曲面断层（重点核对 36）",
            "clinical_question": "复核 36 充填体与全口牙列状态",
            "priority": "NORMAL",
            "idempotency_key": str(uuid4()),
            "auto_imaging_agent": True,
        },
    )
    assert img_order_resp.status_code == 201, img_order_resp.text
    img_data = img_order_resp.json()
    assert img_data.get("status") == "COMPLETED"
    assert (img_data.get("xray_asset") or {}).get("asset_id"), f"缺少出片凭据: {img_data}"
    auto_3d = img_data.get("auto_cleaned_3d") or {}
    assert auto_3d.get("ok") is True and (auto_3d.get("snapshot") or {}).get("snapshot_id"), f"缺少中台清洗 3D 凭据: {img_data}"
    cleaned_snap_id = str(auto_3d["snapshot"]["snapshot_id"])

    # 医生查看临床版 3D 并发布给患者
    doc_twin = doc_client.get(f"/api/doctor/encounters/{enc_b}/dental-twin")
    assert doc_twin.status_code == 200, doc_twin.text
    rel_resp = doc_client.post(
        f"/api/doctor/encounters/{enc_b}/dental-twin/release",
        json={
            "snapshot_id": cleaned_snap_id,
            "doctor_review_note": "主治医师已核对 X 光片与 36 充填状态，签发患者版 3D 档案",
            "patient_friendly_summary": "您的 36 号牙为已充填状态，48 号牙列为后续观察与计划处置。",
        },
    )
    assert rel_resp.status_code == 200, rel_resp.text
    rel_snap = (rel_resp.json().get("snapshot") or {})
    assert rel_snap.get("status") == "RELEASED_TO_PATIENT"

    # 核查出片、清洗、发布三态独立凭据与中台审计 trace_id
    with admin_connection() as conn:
        c_traces = conn.execute(
            """
            SELECT trace_id, tool_name, mcp_method, created_at
            FROM agent_audit_traces
            WHERE tenant_id=%s AND tool_name IN ('clean_dental_twin_from_xray', 'release_dental_snapshot')
              AND (tool_input::text LIKE %s OR tool_output_snapshot::text LIKE %s)
            ORDER BY created_at
            """,
            (hcfg.default_tenant_id, f"%{pB_uuid}%", f"%{cleaned_snap_id}%"),
        ).fetchall()
    c_tools = {r["tool_name"] for r in c_traces}
    assert {"clean_dental_twin_from_xray", "release_dental_snapshot"}.issubset(c_tools), f"缺少三态审计追踪: {c_traces}"

    # 患者全新会话重新登录并回读
    monkeypatch.setattr(cfg, "clinic_patient_demo_login", False)
    pB_relogin = _new_client()
    _sms_login(pB_relogin, pB_phone)
    p_twin_resp = pB_relogin.get("/api/clinic/dental-twin")
    assert p_twin_resp.status_code == 200, p_twin_resp.text
    p_twin = p_twin_resp.json()
    assert p_twin.get("released") is True or p_twin.get("status") == "RELEASED_TO_PATIENT"
    p_teeth_map = {str(t.get("fdi")): t.get("condition") for t in (p_twin.get("teeth") or [])}
    assert p_teeth_map.get("36") == "FILLING", f"患者回读 36 应为 FILLING: {p_teeth_map}"
    assert p_teeth_map.get("48") != "MISSING", f"患者回读 48 不得误标 MISSING: {p_teeth_map}"
    p_enc_list = pB_relogin.get("/api/clinic/encounters").json()
    assert any(str(e["encounter_id"]) == str(enc_b) for e in p_enc_list)

    # 另一名无关患者登录无法读取该患者任何记录
    other_client = _new_client()
    other_phone = f"1380033{uuid4().int % 9000 + 1000}"
    _sms_login(other_client, other_phone)
    other_twin = other_client.get("/api/clinic/dental-twin", params={"patient_uuid": pB_uuid})
    assert other_twin.status_code in (403, 404), f"其他患者必须被拒绝读取他人 3D: {other_twin.status_code}"
    other_encs = other_client.get("/api/clinic/encounters").json()
    assert not any(str(e["encounter_id"]) == str(enc_b) for e in other_encs)

    evidence_log["journeys"]["C_imaging_and_readback"] = {
        "patient_uuid": pB_uuid,
        "thread_id": str(thread_a),
        "patient_alias": pB_alias,
        "encounter_id": str(enc_b),
        "order_id": str(img_data["order_id"]),
        "xray_asset_id": str(img_data["xray_asset"]["asset_id"]),
        "cleaned_snapshot_id": cleaned_snap_id,
        "released_status": rel_snap.get("status"),
        "hub_mcp_trace_ids": {r["tool_name"]: str(r["trace_id"]) for r in c_traces},
        "patient_relogin_tooth_36": p_teeth_map.get("36"),
        "patient_relogin_tooth_48": p_teeth_map.get("48"),
        "other_patient_denied_status": other_twin.status_code,
    }

    # =========================================================================
    if live:
        if root := os.environ.get("DENTAL_VERIFY_DIR"):
            (Path(root) / "live_same_patient_abc.json").write_text(
                json.dumps(evidence_log, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        reg.delete_app("CLINIC_FRONT_DESK_APP")
        return

    # 旅程 D：交易与回流（320 元账单丢回执重放交付/支付 + 重投反馈不生新事实）
    # =========================================================================
    monkeypatch.setattr(cfg, "clinic_patient_demo_login", True)
    pD_client = _new_client(4025)
    pD_phone = f"1380044{uuid4().int % 9000 + 1000}"
    _sms_login(pD_client, pD_phone)
    pD_uuid = str(uuid4())
    pD_alias = f"合成患者周账实_{uuid4().hex[:4]}"
    with tenant_connection(hcfg.default_tenant_id) as conn:
        conn.execute(
            "INSERT INTO patient_master_index(patient_uuid, tenant_id, external_id_hash, primary_branch_id) VALUES(%s,%s,%s,%s)",
            (pD_uuid, hcfg.default_tenant_id, f"ext_{pD_uuid}", hcfg.default_branch_id),
        )
    assert pD_client.post("/api/clinic/profile/link", json={"code": issue_code(pD_uuid, pD_phone, "旅程D账实核验")}).is_success

    with transaction() as conn:
        lot_before = int(
            conn.execute(
                "SELECT COALESCE(SUM(remaining), 0) AS r FROM clinic_delivery_lots WHERE branch_id=%s AND sku='RX-DEMO'",
                (hcfg.default_branch_id,),
            ).fetchone()["r"]
        )

    bill_visit = pD_client.post(
        "/api/clinic/bills/visit",
        json={"patient_uuid": pD_uuid, "case": "surgery", "request_id": str(uuid4())},
    )
    assert bill_visit.status_code in (200, 201), bill_visit.text
    bill_data = bill_visit.json()
    enc_d = bill_data["id"]
    del_key = str(uuid4())
    pay_key = str(uuid4())
    deliver_req = {"request_id": del_key, "plan_id": bill_data["plan_id"], "items": [0, 1]}
    pay_req = {"request_id": pay_key, "amount_cents": 32000, "expected_due": 32000}

    # 模拟交付首次成功丢回执后重放 5 次
    first_del = pD_client.post(f"/api/clinic/bills/{enc_d}/deliver", json=deliver_req)
    assert first_del.status_code in (200, 201), first_del.text
    del_codes = [
        pD_client.post(f"/api/clinic/bills/{enc_d}/deliver", json=deliver_req).status_code
        for _ in range(5)
    ]
    assert all(sc in (200, 201) for sc in del_codes), del_codes

    # 模拟支付首次成功丢回执后重放 5 次
    first_pay = pD_client.post(f"/api/clinic/bills/{enc_d}/pay", json=pay_req)
    assert first_pay.status_code in (200, 201), first_pay.text
    pay_codes = [
        pD_client.post(f"/api/clinic/bills/{enc_d}/pay", json=pay_req).status_code
        for _ in range(5)
    ]
    assert all(sc in (200, 201) for sc in pay_codes), pay_codes

    with transaction() as conn:
        lot_after = int(
            conn.execute(
                "SELECT COALESCE(SUM(remaining), 0) AS r FROM clinic_delivery_lots WHERE branch_id=%s AND sku='RX-DEMO'",
                (hcfg.default_branch_id,),
            ).fetchone()["r"]
        )
        bill_d = conn.execute("SELECT total, paid, due FROM patient_bill_summary WHERE encounter_id=%s", (enc_d,)).fetchone()
    assert lot_before - lot_after == 1, f"库存应仅减 1: before={lot_before} after={lot_after}"
    assert int(bill_d["paid"]) == 32000 and int(bill_d["due"]) == 0, f"账款应为实收32000未付0: {bill_d}"

    # 重投一条临床反馈 3 次，确认中台可查来源/原因/结果且仅生成 1 条业务事实
    thread_d = pD_client.post("/api/clinic/threads").json()["thread_id"]
    pD_fb_text = "左下26号牙补牙后轻微咬合敏感"
    with transaction() as conn:
        th_d = conn.execute("SELECT * FROM clinic_consult_threads WHERE thread_id=%s", (thread_d,)).fetchone()
        pD_mid = append(conn, th_d, "PATIENT", th_d["account_id"], pD_fb_text)
        for _ in range(3):
            enqueue_feedback(conn, th_d, "SYSTEM", "CLINIC_FRONT_DESK_AGENT", [pD_mid], event_id=pD_mid)

    class _JourneyDCleanModel:
        is_configured = True

        def chat_completions(self, *, messages, **_):
            rec = {
                "decision": "ADD",
                "decision_reason": "合成患者自述26咬合敏感，按自述入库",
                "anatomical_sites": ["26"],
                "clinical_summary": pD_fb_text,
                "evidence_quote": pD_fb_text,
                "confidence": 0.90,
            }
            return LlmCompletionResult(json.dumps(rec, ensure_ascii=False), [], "offline-fixture", 0, 0, 0, 1, {})

    eng_d = AgenticCleaningEngine(client=_JourneyDCleanModel())
    eng_d.ontology = GoldenOntologyIndex("rust")
    monkeypatch.setattr(feedback_cleaner, "get_agentic_cleaning_engine", lambda: eng_d)
    while worker.run_once(hcfg.default_tenant_id, hcfg.default_branch_id):
        pass

    with admin_connection() as conn:
        d_events = conn.execute(
            """
            SELECT event_id, event_type, anatomical_site, raw_description, source_system,
                   verification_status, structured_attributes
            FROM clinical_anatomical_events
            WHERE tenant_id=%s AND patient_uuid=%s
            ORDER BY created_at
            """,
            (hcfg.default_tenant_id, pD_uuid),
        ).fetchall()
        d_decisions = conn.execute(
            """
            SELECT source_key, source_channel, outcome, raw_id, rule_version
            FROM cleaning_decisions
            WHERE tenant_id=%s AND patient_uuid=%s
            ORDER BY created_at
            """,
            (hcfg.default_tenant_id, pD_uuid),
        ).fetchall()
    assert len(d_events) == 1, f"重投反馈不得产生重复业务事实: {d_events}"
    assert len(d_decisions) == 1, f"重投反馈应仅有 1 条幂等决策记录: {d_decisions}"

    with httpx.Client(base_url=cfg.clinic_hub_url, trust_env=False, timeout=20.0) as hub_hc:
        adm_login = hub_hc.post("/auth/staff/login", json={"employee_no": "ADM-0001", "tenant_id": hcfg.default_tenant_id})
        assert adm_login.status_code == 200, adm_login.text
        hub_hc.headers["X-CSRF-Token"] = adm_login.json()["staff"]["csrf_token"]
        d_feed = hub_hc.get(f"/governance/cleaning-feed/{d_events[0]['event_id']}")
        assert d_feed.status_code == 200, d_feed.text
        d_feed_item = d_feed.json()["item"]
        assert d_feed_item.get("source_system") and d_feed_item.get("verification_status")
        assert d_feed_item.get("judge_reasoning") or d_feed_item.get("last_audit_detail")

    evidence_log["journeys"]["D_billing_and_feedback_replay"] = {
        "patient_alias": pD_alias,
        "patient_uuid": pD_uuid,
        "encounter_id": str(enc_d),
        "deliver_idempotency_key": del_key,
        "pay_idempotency_key": pay_key,
        "lot_decrement": lot_before - lot_after,
        "paid_cents": int(bill_d["paid"]),
        "due_cents": int(bill_d["due"]),
        "replayed_feedback_message_id": str(pD_mid),
        "created_events_count": len(d_events),
        "event_id": str(d_events[0]["event_id"]),
        "cleaning_decision_source_key": d_decisions[0]["source_key"],
        "cleaning_decision_channel": d_decisions[0]["source_channel"],
        "cleaning_decision_outcome": d_decisions[0]["outcome"],
        "hub_source_system": d_feed_item.get("source_system"),
        "hub_verification_status": d_feed_item.get("verification_status"),
        "hub_judge_reasoning": d_feed_item.get("judge_reasoning") or d_feed_item.get("last_audit_detail"),
    }

    verify_dir = os.environ.get("DENTAL_VERIFY_DIR", "").strip()
    if verify_dir:
        out_p = Path(verify_dir)
        out_p.mkdir(parents=True, exist_ok=True)
        (out_p / "task6_journeys_abcd.json").write_text(
            json.dumps(evidence_log, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    reg.delete_app("CLINIC_FRONT_DESK_APP")
