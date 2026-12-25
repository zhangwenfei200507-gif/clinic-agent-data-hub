from datetime import date, datetime, timedelta, timezone
from sqlite3 import Row, connect
from uuid import uuid4


def fixtures(path, branch, patient_id, draft_id, *, wrong_identity=False, tenant='PILOT-QA'):
    with connect(path) as conn:
        conn.executescript("""
            CREATE TABLE pilot_snapshot(tenant_id TEXT NOT NULL, branch_id TEXT PRIMARY KEY, exported_at TEXT NOT NULL);
            CREATE TABLE doctors(doctor_id TEXT PRIMARY KEY, doctor_name TEXT NOT NULL);
            CREATE TABLE doctor_shifts(shift_id TEXT PRIMARY KEY, branch_id TEXT, doctor_id TEXT, shift_date TEXT,
                start_time TEXT, end_time TEXT, is_available INTEGER);
            CREATE TABLE appointments(appointment_id TEXT PRIMARY KEY, branch_id TEXT, patient_source_id TEXT,
                doctor_id TEXT, appointment_date TEXT, start_time TEXT, status TEXT);
            CREATE TABLE pilot_appointment_links(branch_id TEXT, appointment_id TEXT, clinic_draft_id TEXT,
                replacement_appointment_id TEXT, PRIMARY KEY(branch_id, appointment_id));
            CREATE TABLE pilot_patient_links(branch_id TEXT, patient_source_id TEXT, patient_uuid TEXT,
                PRIMARY KEY(branch_id, patient_source_id));
            CREATE TABLE pilot_arrivals(branch_id TEXT, appointment_id TEXT, arrived_at TEXT,
                PRIMARY KEY(branch_id, appointment_id));
            INSERT INTO doctors VALUES('D-1','医生合成账号');
        """)
        today = date.today().isoformat()
        now = datetime.now(timezone.utc).isoformat()
        conn.execute('INSERT INTO pilot_snapshot VALUES (?,?,?)', (tenant,branch,now))
        conn.execute('INSERT INTO doctor_shifts VALUES (?,?,?,?,?,?,?)', ('shift',branch,'D-1',today,'09:00','12:00',1))
        conn.executemany('INSERT INTO appointments VALUES (?,?,?,?,?,?,?)', [
            ('A-OLD',branch,'SOURCE-1','D-1',today,'09:00','RESCHEDULED'),
            ('A-NEW',branch,'SOURCE-1','D-1',today,'10:00','CONFIRMED'),
            ('A-OTHER','BRANCH-OTHER','SOURCE-X','D-1',today,'09:00','CONFIRMED'),
        ])
        conn.execute('INSERT INTO pilot_appointment_links VALUES (?,?,?,?)', (branch,'A-OLD',str(draft_id),'A-NEW'))
        conn.execute('INSERT INTO pilot_patient_links VALUES (?,?,?)', (branch,'SOURCE-1',str(uuid4() if wrong_identity else patient_id)))
        conn.execute('INSERT INTO pilot_arrivals VALUES (?,?,?)', (branch,'A-NEW',now))


def test_read_only_snapshot_reconciles_replacement_and_arrival_without_writes(tmp_path):
    from clinic_bff.pilot.pilot_api import load_snapshot, match_draft

    path = tmp_path / 'schedule.db'
    branch, patient_id, draft_id = 'BRANCH-PILOT', uuid4(), uuid4()
    fixtures(path,branch,patient_id,draft_id)
    before = path.read_bytes()
    source = load_snapshot(path,branch,15)
    detail, reason = match_draft(source,str(draft_id),str(patient_id))
    assert source.status == 'FRESH' and len(source.shifts) == 1
    assert reason is None and detail['status'] == 'ARRIVED'
    assert detail['appointment_id'] == 'A-NEW' and detail['start_time'] == '10:00'
    assert detail['rescheduled'] is True and detail['arrived_at']
    assert 'A-OTHER' not in source.appointments
    assert path.read_bytes() == before


def test_wrong_patient_or_stale_snapshot_never_makes_current_authority_claim(tmp_path):
    from clinic_bff.pilot.pilot_api import load_snapshot, match_draft

    path = tmp_path / 'schedule.db'
    branch, patient_id, draft_id = 'BRANCH-PILOT', uuid4(), uuid4()
    fixtures(path,branch,patient_id,draft_id,wrong_identity=True)
    source = load_snapshot(path,branch,15)
    assert match_draft(source,str(draft_id),str(patient_id)) == (None,'IDENTITY_MISMATCH')
    with connect(path) as conn:
        past = (datetime.now(timezone.utc)-timedelta(hours=3)).isoformat()
        conn.execute('UPDATE pilot_snapshot SET exported_at=?', (past,))
        conn.execute('UPDATE pilot_arrivals SET arrived_at=?', (past,))
        conn.execute('UPDATE pilot_patient_links SET patient_uuid=?', (str(patient_id),))
    stale = load_snapshot(path,branch,15)
    detail, reason = match_draft(stale,str(draft_id),str(patient_id))
    assert stale.status == 'STALE' and detail['stale'] and reason is None


def test_cancelled_and_rescheduled_his_outcomes_are_not_local_approval(tmp_path):
    from clinic_bff.pilot.pilot_api import load_snapshot, match_draft

    path = tmp_path/'schedule.db'
    branch,patient,draft = 'BRANCH-PILOT',uuid4(),uuid4()
    fixtures(path,branch,patient,draft)
    with connect(path) as conn:
        conn.execute('DELETE FROM pilot_arrivals')
    scheduled = match_draft(load_snapshot(path,branch,15),str(draft),str(patient))[0]
    assert scheduled['status'] == 'RESCHEDULED' and scheduled['start_time']=='10:00'
    with connect(path) as conn:
        conn.execute("UPDATE appointments SET status='CANCELLED' WHERE appointment_id='A-NEW'")
    cancelled = match_draft(load_snapshot(path,branch,15),str(draft),str(patient))[0]
    assert cancelled['status'] == 'CANCELLED' and cancelled['arrived_at'] is None
    with connect(path) as conn:
        conn.execute('UPDATE pilot_appointment_links SET replacement_appointment_id=NULL')
    source = load_snapshot(path,branch,15)
    assert match_draft(source,str(draft),str(patient)) == (None,'MISSING_REPLACEMENT_APPOINTMENT')
    assert match_draft(source,str(draft),None) == (None,'IDENTITY_MISMATCH')
    with connect(path) as conn:
        conn.execute("UPDATE pilot_appointment_links SET replacement_appointment_id='A-NEW'")
        conn.execute('INSERT INTO pilot_appointment_links VALUES (?,?,?,NULL)', (branch,'A-NEW',str(uuid4())))
    assert match_draft(load_snapshot(path,branch,15),str(draft),str(patient)) == (None,'AMBIGUOUS_APPOINTMENT_LINK')


def test_funnel_counts_distinct_consultations_and_keeps_unavailable_unknown():
    from clinic_bff.pilot.pilot_api import calculate_overview
    from clinic_bff.pilot.pilot_api import load_snapshot

    consultation = str(uuid4())
    drafts = [{'draft_id':str(uuid4()),'status':'APPOINTMENT_APPROVED',
               'booking':{'consult_thread_id':consultation,'patient_uuid':str(uuid4()),'pilot_schedule_used':True}} for _ in range(2)]
    report = calculate_overview(load_snapshot(None,'BRANCH-PILOT',15),{consultation: True},drafts,30)
    assert report['funnel'] == {'consultations':1,'drafts':1,'confirmed':None,'arrived':None}
    assert report['reconciliation']['approved'] == 2
    assert report['reconciliation']['confirmed'] is None
    assert report['utilization'] == {'eligible':1,'used':None,'rate':None}


def test_patient_route_and_staff_funnel_follow_read_only_his(patient_client, monkeypatch, tmp_path):
    from clinic_bff.appointments import appointment_api
    from clinic_bff.config import settings
    from clinic_bff.consult.patient_chat_api import guarded_answer
    from clinic_bff.consult.thread_service import append
    from clinic_bff.config import transaction
    from clinic_bff.main import app
    from clinic_bff.pilot.pilot_api import pilot_staff
    from clinic_bff.profile.profile_link_api import issue_code
    from test_patient_auth_and_isolation import login

    cfg = settings()
    patient_id,draft_id = uuid4(),uuid4()
    client = patient_client
    phone = login(client)
    assert client.post('/api/clinic/profile/link',json={'code':issue_code(str(patient_id),phone,'试点测试')}).is_success
    account = client.get('/api/clinic/me').json()['account_id']
    thread_id = client.post('/api/clinic/threads').json()['thread_id']
    with transaction() as conn:
        thread = conn.execute('SELECT * FROM clinic_consult_threads WHERE thread_id=%s',(thread_id,)).fetchone()
        append(conn,thread,'PATIENT',account,'查询首诊排班')

    procedure = 'PROC_EXAM_COMPREHENSIVE'
    today = date.today().isoformat()
    calls = []
    initial_path = tmp_path/'schedule-before-booking.db'
    fixtures(initial_path,cfg.clinic_branch_id,patient_id,uuid4(),tenant=cfg.clinic_tenant_id)
    monkeypatch.setattr(cfg,'clinic_pilot_his_db_path',initial_path)

    def fake_tool(name, args):
        assert 'consult_thread_id' not in args
        calls.append(name)
        if name == 'query_schedule_and_validate_booking':
            return {'data':{'is_bookable':True,'blocking_reasons':[],'warnings':[],
                            'normalized_procedure_type':procedure,
                            'recommended_slots':[{'doctor_id':'D-1','date':today,'start_time':'09:00'}]}}
        assert name == 'create_appointment_draft'
        return {'data':{'draft_created':True,'draft_id':str(draft_id),'payload':{'procedure_type':procedure}}}

    monkeypatch.setattr(appointment_api,'tool',fake_tool)
    payload = {'consult_thread_id':thread_id,'patient_uuid':str(patient_id),'procedure_type':procedure,
               'doctor_id':'D-1','requested_date':today,'requested_start_time':'09:00'}
    assert client.post('/api/clinic/appointments/validate',json={**payload,'consult_thread_id':str(uuid4())}).status_code == 404
    assert not calls
    assert client.post('/api/clinic/appointments/validate',json=payload).is_success
    assert client.post('/api/clinic/appointments',json=payload).is_success
    assert client.get('/api/pilot/overview').status_code == 401

    path = tmp_path/'schedule.db'
    fixtures(path,cfg.clinic_branch_id,patient_id,draft_id,tenant=cfg.clinic_tenant_id)
    monkeypatch.setattr(cfg,'clinic_pilot_his_db_path',path)
    fixture_before = path.read_bytes()
    result = client.get('/api/clinic/appointments').json()[0]
    assert result['status'] == 'APPOINTMENT_PENDING'
    assert result['external']['status'] == 'ARRIVED'
    assert result['external']['rescheduled'] is True

    monkeypatch.setitem(app.dependency_overrides,pilot_staff,lambda: {'role':'DOCTOR','display_name':'演示医生'})
    report = client.get('/api/pilot/overview').json()
    assert report['source']['status'] == 'FRESH'
    assert report['viewer']['role'] == 'DOCTOR'
    assert report['funnel'] == {'consultations':1,'drafts':1,'confirmed':1,'arrived':1}
    assert report['utilization'] == {'eligible':1,'used':1,'rate':1}
    assert path.read_bytes() == fixture_before
    monkeypatch.setattr(cfg,'clinic_pilot_his_db_path',tmp_path/'missing.db')
    assert client.post('/api/clinic/appointments/validate',json=payload).status_code == 503
    assert client.post('/api/clinic/appointments',json=payload).status_code == 503
    assert calls == ['query_schedule_and_validate_booking','create_appointment_draft']
    legacy_turn = {
        'guardrail_verdict': {'passed': True}, 'reply': '旧来源仍给出 09:00。',
        'tool_calls': [{'tool_name':'query_schedule_and_validate_booking',
                        'public_result':{'recommended_slots':[{'start_time':'09:00'}]}}],
    }
    reply, cards, transferred, flags = guarded_answer(legacy_turn, '查询可约时段')
    assert '暂时无法核验' in reply and not cards and not transferred and 'PILOT_SOURCE_INVALID' in flags


def test_hub_retains_local_hold_without_fresh_and_verified_replacement(tmp_path):
    from dental_hub.mcp_server.schedule_validator import _reconciled_slot_holds

    path = tmp_path/'schedule.db'
    branch, patient_id, draft_id = 'BRANCH-PILOT',uuid4(),uuid4()
    fixtures(path,branch,patient_id,draft_id)
    with connect(path) as conn:
        conn.row_factory = Row
        assert _reconciled_slot_holds(conn,'PILOT-QA',branch,120) == ({'A-OLD'},{str(draft_id):str(patient_id)})
        assert _reconciled_slot_holds(conn,'WRONG',branch,120) == (set(),{})
        assert _reconciled_slot_holds(conn,'PILOT-QA','WRONG',120) == (set(),{})
        conn.execute('UPDATE pilot_snapshot SET exported_at=?', ('2020-01-01T00:00:00+00:00',))
        assert _reconciled_slot_holds(conn,'PILOT-QA',branch,120) == (set(),{})


from psycopg.types.json import Jsonb

from test_patient_auth_and_isolation import login


def test_appointment_displays_verified_doctor_and_reviews_correct_draft(patient_client, monkeypatch):
    from clinic_bff.appointments import appointment_api
    from clinic_bff.auth.doctor_bridge import doctor
    from clinic_bff.config import settings
    from clinic_bff.consult import doctor_inbox_api
    from clinic_bff.config import transaction
    from clinic_bff.main import app
    from clinic_bff.profile.profile_link_api import issue_code

    client = patient_client
    phone = login(client)
    patient_id, older, latest = (str(uuid4()) for _ in range(3))
    code = issue_code(patient_id, phone, "合成测试核验")
    assert client.post("/api/clinic/profile/link", json={"code": code}).is_success
    account_id = client.get("/api/clinic/me").json()["account_id"]
    settings_for_test = settings()

    with transaction() as conn:
        conn.execute("""INSERT INTO clinic_platform_audit_log
            (tenant_id, actor_type, actor_id, action, target_ref, decision, detail, created_at)
            VALUES (%s, 'PATIENT', %s, 'APPOINTMENT_PENDING', %s, 'ALLOW', %s, now() - interval '1 day')""",
            (settings_for_test.clinic_tenant_id, account_id, older, Jsonb({
                "branch_id": settings_for_test.clinic_branch_id, "patient_uuid": patient_id,
                "doctor_id": "原有排班编号", "procedure_type": "洁牙",
                "appointment_date": "2030-08-10", "start_time": "09:00",
            })))

    def verified_draft(name, args):
        assert name == "create_appointment_draft"
        assert "doctor_name" not in args
        assert args["doctor_id"] == "SYN-D1"
        return {"data": {"draft_created": True, "draft_id": latest, "payload": {
            "procedure_type": "PROC_EXAM_COMPREHENSIVE", "doctor_id": "SYN-D1",
            "doctor_name": "演示医师", "appointment_date": "2030-08-11", "start_time": "10:00",
        }}}

    monkeypatch.setattr(appointment_api, "tool", verified_draft)
    booking = client.post("/api/clinic/appointments", json={
        "patient_uuid": patient_id, "procedure_type": "口腔检查", "doctor_id": "SYN-D1",
        "doctor_name": "客户端传入的错误姓名", "requested_date": "2030-08-11", "requested_start_time": "10:00",
    })
    assert booking.is_success
    mine = client.get("/api/clinic/appointments").json()
    assert [row["draft_id"] for row in mine] == [latest, older]
    assert mine[0]["created_at"]
    assert mine[0]["booking"]["doctor_name"] == "演示医师"
    assert mine[0]["booking"]["procedure_type"] == "PROC_EXAM_COMPREHENSIVE"

    thread_id = client.post("/api/clinic/threads").json()["thread_id"]
    assert client.post(f"/api/clinic/threads/{thread_id}/handoff").is_success
    monkeypatch.setitem(app.dependency_overrides, doctor, lambda: {"staff_id": "DOC-QA", "display_name": "测试医生"})
    monkeypatch.setattr(doctor_inbox_api, "bridge_state", lambda request: {})
    reviews = []

    def review_call(state, tool_name, arguments):
        reviews.append((tool_name, arguments))
        return {"status": "success"}

    monkeypatch.setattr(doctor_inbox_api, "staff_mcp_tool", review_call)
    doctor_thread = f"/api/doctor/threads/{thread_id}"
    assert client.post(f"{doctor_thread}/claim").is_success
    drafts = client.get(doctor_thread).json()["drafts"]
    assert [row["draft_id"] for row in drafts] == [latest, older]
    assert drafts[0] == {
        "draft_id": latest, "title": "口腔检查", "procedure_type": "PROC_EXAM_COMPREHENSIVE",
        "doctor_id": "SYN-D1", "doctor_name": "演示医师", "appointment_date": "2030-08-11",
        "start_time": "10:00", "created_at": mine[0]["created_at"],
    }
    assert drafts[1]["doctor_name"] == "原有排班编号"

    assert client.post(f"/api/doctor/drafts/{latest}/review", json={
        "thread_id": thread_id, "decision": "APPROVED",
    }).is_success
    assert reviews == [("review_action_draft", {"draft_id": latest, "decision": "APPROVED"})]
    assert [row["draft_id"] for row in client.get(doctor_thread).json()["drafts"]] == [older]
    messages = client.get(f"/api/clinic/threads/{thread_id}/messages").json()["messages"]
    assert any(message["sender_type"] == "SYSTEM" and message["content"] ==
               "预约草稿审批通过，待院内确认：口腔检查 · 演示医师 · 2030-08-11 10:00" for message in messages)
    assert client.get("/api/clinic/appointments").json()[0]["status"] == "APPOINTMENT_APPROVED"
