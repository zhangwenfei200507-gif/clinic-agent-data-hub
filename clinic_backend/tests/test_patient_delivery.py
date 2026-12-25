from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from test_patient_auth_and_isolation import login


@pytest.fixture
def demo(patient_client, monkeypatch):
    from clinic_bff.config import settings
    from clinic_bff.main import app
    from clinic_bff.profile.profile_link_api import issue_code
    from dental_hub.db import tenant_connection
    cfg = settings()
    client = TestClient(app, base_url=cfg.clinic_origin, headers={'Origin':cfg.clinic_origin},
                        client=('127.0.0.1',4000))
    phone = login(client)
    patient_id = str(uuid4())
    with tenant_connection(cfg.clinic_tenant_id) as conn:
        conn.execute('INSERT INTO patient_master_index(patient_uuid,tenant_id,external_id_hash,is_synthetic) VALUES(%s,%s,%s,true)',
                     (patient_id,cfg.clinic_tenant_id,patient_id))
    assert client.post('/api/clinic/profile/link',json={'code':issue_code(patient_id,phone,'QA')}).is_success
    monkeypatch.setattr(cfg,'clinic_patient_demo_login',True)
    return client,patient_id


def test_case_delivery_payment_and_isolation(demo,patient_client):
    from dental_hub.db import tenant_connection
    from clinic_bff.config import settings
    c,pid = demo
    root = '/api/clinic/bills'
    body={'patient_uuid':pid,'case':'surgery','request_id':str(uuid4())}
    resp=c.post(root+'/visit',json=body)
    assert resp.is_success,resp.text
    bill=resp.json()
    assert bill['due']==0 and len(bill['offer'])==2
    assert c.post(root+'/visit',json=body).json()['id']==bill['id']
    url=root+'/'+bill['id']
    confirm={'request_id':str(uuid4()),'plan_id':bill['plan_id'],'items':[0,1]}
    delivered=c.post(url+'/deliver',json=confirm)
    assert delivered.is_success,delivered.text
    assert delivered.json()['due']==32000
    assert c.post(url+'/deliver',json=confirm).json()['due']==32000
    assert c.post(url+'/deliver',json=dict(confirm,request_id=str(uuid4()))).status_code==409
    assert c.post(url+'/deliver',json=dict(confirm,items=[1])).status_code==409
    pay={'request_id':str(uuid4()),'amount_cents':5000,'expected_due':32000}
    for _ in range(2):
        res=c.post(url+'/pay',json=pay)
        assert res.is_success,res.text
        assert res.json()['due']==27000
    assert c.post(url+'/pay',json=dict(pay,request_id=str(uuid4()))).status_code==409
    assert c.post(url+'/pay',json={'request_id':str(uuid4()),'amount_cents':27000,'expected_due':27000}).json()['due']==0
    report=c.get(root,params={'patient_uuid':pid}).json()
    assert report['balance']==68000
    assert len(report['bills'][0]['lines'])==2
    login(patient_client)
    assert patient_client.get(root,params={'patient_uuid':pid}).status_code in (403,404)
    assert patient_client.post(url+'/pay',json=pay).status_code in (403,404)
    with tenant_connection(settings().clinic_tenant_id) as conn:
        row=conn.execute('select * from patient_bill_summary where encounter_id=%s',(bill['id'],)).fetchone()
        assert row['paid']==32000 and row['due']==0
        assert conn.execute('select count(*) n from patient_bill_summary where patient_uuid=%s',(pid,)).fetchone()['n']==1


def test_shortage_rolls_back_service(demo):
    from clinic_bff.config import transaction
    c,pid=demo
    path='/api/clinic/bills'
    r=c.post(path+'/visit',json={'patient_uuid':pid,'case':'surgery','request_id':str(uuid4())})
    assert r.is_success
    bill=r.json()
    with transaction() as conn:
        conn.execute("UPDATE clinic_delivery_lots SET remaining=0 WHERE sku='RX-DEMO'")
    body={'request_id':str(uuid4()),'plan_id':bill['plan_id'],'items':[0,1]}
    assert c.post(path+'/'+bill['id']+'/deliver',json=body).status_code==409
    assert c.get(path,params={'patient_uuid':pid}).json()['bills'][0]['lines']==[]
    assert c.post(path+'/'+bill['id']+'/deliver',json=dict(body,items=[0])).json()['due']==30000


def test_demo_off_and_booking_closed(demo,monkeypatch):
    from clinic_bff.config import settings
    c,pid=demo
    assert c.post('/api/clinic/appointments',json={'patient_uuid':pid,'procedure_type':'口腔检查'}).status_code==410
    monkeypatch.setattr(settings(),'clinic_patient_demo_login',False)
    assert c.post('/api/clinic/bills/visit',json={'patient_uuid':pid,'case':'surgery','request_id':str(uuid4())}).status_code==404


def test_refund_credit_and_stock_are_independent(demo, monkeypatch):
    from clinic_bff.config import transaction
    from clinic_bff.auth import doctor_bridge
    monkeypatch.setattr(doctor_bridge,'actor',lambda *_:{'display_name':'测试','staff_id':'QA'})
    c,pid=demo
    path='/api/clinic/bills'
    b=c.post(path+'/visit',json={'patient_uuid':pid,'case':'surgery','request_id':str(uuid4())}).json()
    vid=b['id']
    action=path+'/'+vid
    b=c.post(action+'/deliver',json={'request_id':str(uuid4()),'plan_id':b['plan_id'],'items':[1]}).json()
    assert b['due']==2000
    c.post(action+'/pay',json={'request_id':str(uuid4()),'amount_cents':2000,'expected_due':2000}).raise_for_status()
    pay=next(e for e in c.get('/api/desk/settlement').json()['visits'][0]['events'] if e['kind']=='PAYMENT')
    refund={'kind':'REFUND','request_id':str(uuid4()),'data':{'payment_id':pay['event_id'],
            'amount_cents':500,'receipt_no':'R123','reason':'退差价','reduce_charge':True}}
    for _ in range(2):
        assert c.post('/api/desk/settlement/'+vid+'/actions',json=refund).is_success
    record=c.get(path,params={'patient_uuid':pid}).json()
    assert record['balance']==98500
    assert record['bills'][0]['due']==0 and record['bills'][0]['paid']==1500
    with transaction() as conn:
        assert conn.execute("SELECT remaining FROM clinic_delivery_lots WHERE sku='RX-DEMO'").fetchone()['remaining']==29
    item=next(i for i in c.get('/api/desk/stock').json() if i['sku']=='RX-DEMO')
    assert item['remaining']==29
    supply=dict(request_id=str(uuid4()),sku='RX-DEMO',quantity=6,lot='TEST',expires='2040-01-01')
    for _ in range(2):
        assert c.post('/api/desk/stock',json=supply).is_success
    assert next(i for i in c.get('/api/desk/stock').json() if i['sku']=='RX-DEMO')['remaining']==35


def test_abandon_quote_without_charge(demo):
    c,pid = demo
    path='/api/clinic/bills'
    bill=c.post(path+'/visit',json=dict(patient_uuid=pid,case='exam',request_id=str(uuid4()))).json()
    url=path+'/'+bill['id']
    cancel=dict(plan_id=bill['plan_id'],request_id=str(uuid4()))
    for _ in range(2):
        assert c.post(url+'/cancel',json=cancel).is_success
    assert c.get(path,params=dict(patient_uuid=pid)).json()['in_progress'] is False
    assert c.post(url+'/deliver',json=dict(cancel,request_id=str(uuid4()),items=[1])).status_code==409


def test_doctor_issue_after_consent(demo,monkeypatch):
    from clinic_bff.auth import doctor_bridge
    from fastapi import HTTPException
    def doctor(request,roles):
        if 'DOCTOR' not in roles:
            raise HTTPException(403)
        return dict(role='DOCTOR',staff_id='QA-DOC',display_name='测试医生')
    monkeypatch.setattr(doctor_bridge,'actor',doctor)
    c,pid=demo
    body=dict(patient_uuid=pid,request_id=str(uuid4()),intake='测试')
    response=c.post('/api/clinic/bills/check-in',json=body)
    assert response.is_success,response.text
    vid=response.json()['id']
    assert c.post('/api/clinic/bills/check-in',json=body).json()['id']==vid
    assert c.post('/api/doctor/encounters/'+vid+'/start',json={'identity_confirmed':True}).is_success
    assert c.get('/api/desk/stock').status_code==403
    path='/api/doctor/encounters/'+vid+'/actions'
    rx=dict(name='测试',region='发放',sku='RX-DEMO',quantity=2,fee_cents=1)
    plan=c.post(path,json=dict(kind='TREATMENT_PLAN',request_id=str(uuid4()),data={'items':[rx]}))
    assert plan.is_success,plan.text
    assert plan.json()['payload']['items'][0]['fee_cents']==4000
    consent=c.post('/api/clinic/encounters/'+vid+'/actions',json=dict(kind='PLAN_DECISION',
            request_id=str(uuid4()),data=dict(plan_id=plan.json()['event_id'],accepted_items=[0]))).json()
    def remaining():
        return next(x['remaining'] for x in c.get('/api/doctor/delivery-items').json() if x['sku']=='RX-DEMO')
    assert remaining()==30
    issue=dict(kind='PROCEDURE_DONE',request_id=str(uuid4()),data=dict(consent_id=consent['event_id'],item=0))
    for _ in range(2):
        response=c.post(path,json=issue)
        assert response.is_success,response.text
    assert remaining()==28
    assert c.get('/api/clinic/bills',params=dict(patient_uuid=pid)).json()['bills'][0]['due']==4000


def test_earliest_valid_lot_is_issued_and_supply_keys_are_bound(demo,monkeypatch):
    from datetime import date, timedelta
    from clinic_bff.config import transaction
    from clinic_bff.auth import doctor_bridge
    monkeypatch.setattr(doctor_bridge,'actor',lambda *_:{'display_name':'测试','staff_id':'QA'})
    c,pid=demo
    stock='/api/desk/stock'
    def expiry(days):
        return (date.today()+timedelta(days=days)).isoformat()
    entry=dict(request_id=str(uuid4()),sku='RX-DEMO',lot='SOON',quantity=1,expires=expiry(7))
    assert c.post(stock,json=entry).is_success
    assert c.post(stock,json=dict(entry,quantity=2)).status_code==409
    assert c.post(stock,json=dict(entry,request_id=str(uuid4()),expires=expiry(28))).status_code==409
    assert c.post(stock,json=dict(entry,request_id=str(uuid4()),lot='OLD',expires=expiry(-3))).status_code==422
    path='/api/clinic/bills'
    b=c.post(path+'/visit',json=dict(patient_uuid=pid,case='surgery',request_id=str(uuid4()))).json()
    assert c.post(path+'/'+b['id']+'/deliver',json=dict(request_id=str(uuid4()),plan_id=b['plan_id'],items=[1])).is_success
    with transaction() as conn:
        lots=conn.execute("SELECT lot,remaining FROM clinic_delivery_lots WHERE sku='RX-DEMO'").fetchall()
        assert {l['lot']:l['remaining'] for l in lots}=={'SOON':0,'DEMO-01':30}


"""统一工作台使用同一患者绑定，医生接诊与费用边界保持独立。"""

from clinic_bff.auth import doctor_bridge
from clinic_bff.main import app


@pytest.fixture
def workspace(demo, monkeypatch):
    c, pid = demo
    actor = dict(staff_id='QA-1', display_name='测试医生')
    monkeypatch.setitem(app.dependency_overrides, doctor_bridge.doctor, lambda: actor)
    monkeypatch.setattr(doctor_bridge, 'actor', lambda *args: actor)
    thread = c.post('/api/clinic/threads').json()['thread_id']
    assert c.post('/api/clinic/threads/'+thread+'/handoff').is_success
    return c, pid, actor, '/api/doctor/threads/'+thread


def test_one_patient_one_queue_and_one_encounter(workspace):
    c, pid, actor, base = workspace
    url = '/api/doctor/workspace'
    assert c.post(base+'/encounter').status_code == 403
    assert c.post(base+'/claim').is_success
    [before] = c.get(url).json()
    assert not before['visits'] and len(before['threads']) == 1
    res = c.post(base+'/encounter')
    assert res.is_success, res.text
    vid = res.json()['encounter_id']
    assert c.post(base+'/encounter').json()['encounter_id'] == vid
    [after] = c.get(url).json()
    assert before['key'] == after['key'] == pid
    assert len(after['visits']) == 1 and after['visits'][0]['status']=='ACTIVE'
    assert len(after['threads']) == 1
    path = '/api/doctor/encounters/'+vid
    assert c.get(path).json()['statement']['due'] == 0
    assert c.get('/api/clinic/encounters').json()[0]['encounter_id'] == vid
    actor['staff_id']='QA-2'
    assert c.post(base+'/encounter').status_code == 403
    assert c.get(url).json() == []
    assert c.get(path).status_code == 404


def test_existing_check_in_reused_and_other_doctor_protected(workspace):
    c, pid, actor, base = workspace
    vid = c.post('/api/clinic/bills/check-in',json={'patient_uuid':pid, 'request_id':str(uuid4()),'intake':'演示到诊'}).json()['id']
    assert c.post(base+'/claim').is_success
    [row] = c.get('/api/doctor/workspace').json()
    assert len(row['visits']) == len(row['threads']) == 1
    assert c.post(base+'/encounter').json()['encounter_id'] == vid
    other = c.post('/api/clinic/threads').json()['thread_id']
    assert c.post('/api/clinic/threads/'+other+'/handoff').is_success
    actor['staff_id']='QA-2'
    assert c.post('/api/doctor/threads/'+other+'/claim').is_success
    assert c.post('/api/doctor/threads/'+other+'/encounter').status_code == 409


def test_no_unverified_or_non_demo_conversion(workspace, monkeypatch):
    from clinic_bff.config import settings
    from clinic_bff.config import transaction
    c, pid, actor, base = workspace
    assert c.post(base+'/claim').is_success
    with transaction() as conn:
        conn.execute("UPDATE clinic_patient_profile_links SET expires_at=now() WHERE patient_uuid=%s",(pid,))
    assert c.post(base+'/encounter').status_code == 403
    monkeypatch.setattr(settings(),'clinic_patient_demo_login',False)
    assert c.post(base+'/encounter').status_code == 404


def test_only_assigned_doctor_releases_demo_to_patient_once(workspace, monkeypatch):
    from contextlib import nullcontext
    import httpx
    from clinic_bff import imaging
    from clinic_bff.encounters import imaging_agent
    c, pid, actor, base = workspace
    actor['role']='DOCTOR'
    monkeypatch.setitem(app.dependency_overrides, imaging.imaging_actor, lambda: actor)
    monkeypatch.setattr(imaging_agent,'collect_patient_clinical_context',
                        lambda *a,**kw:dict(patient_name='测试',projection_findings={}))
    monkeypatch.setattr(imaging_agent, 'staff_mcp_tool', lambda *a, **kw: {'status': 'success'})
    assert c.post(base+'/claim').is_success
    path='/api/doctor/encounters/'+c.post(base+'/encounter').json()['encounter_id']
    res=c.post(path+'/imaging-orders',json=dict(modality='PERIAPICAL',region='36',clinical_question='测试',
                idempotency_key=str(uuid4()),auto_imaging_agent=True))
    assert res.is_success,res.text
    asset=res.json()['xray_asset']['asset_id']
    patient_url='/api/clinic/imaging/'+asset+'/file'
    url='/api/imaging/items/'+asset+'/release-simulation'
    assert c.get(patient_url).status_code==404
    actor['staff_id']='QA-2'
    assert c.post(url).status_code==404
    actor['staff_id']='QA-1'
    assert c.post(url).is_success
    assert c.post(url).is_success
    assert c.get(patient_url).content.startswith(b'\x89PNG')
    assert c.get('/api/clinic/imaging').json()[0]['simulated']
    assert len([r for r in c.get(path).json()['events'] if r['kind']=='IMAGING_PUBLISHED'])==1


from test_imaging import sample_png


def test_walk_in_order_release_treatment_and_followup_without_front_desk(patient_client, monkeypatch):
    from clinic_bff import imaging as legacy_imaging
    from clinic_bff.auth import doctor_bridge
    from clinic_bff.config import settings
    from clinic_bff.appointments import appointment_api
    from clinic_bff.main import app
    from clinic_bff.profile.profile_link_api import issue_code
    from dental_hub.db import tenant_connection

    cfg = settings()
    patient_id = str(uuid4())
    with tenant_connection(cfg.clinic_tenant_id) as conn:
        conn.execute('INSERT INTO patient_master_index(patient_uuid,tenant_id,external_id_hash,is_synthetic) VALUES(%s,%s,%s,true)',
                     (patient_id, cfg.clinic_tenant_id, patient_id))
    phone = login(patient_client)
    assert patient_client.post('/api/clinic/profile/link', json={'code': issue_code(patient_id, phone, 'QA')}).is_success
    clinician = {'staff_id': 'DOC-QA', 'role': 'DOCTOR', 'display_name': '测试医生'}
    imaging = {'staff_id': 'IMG-QA', 'role': 'IMAGING', 'display_name': '测试影像员'}
    cashier = {'staff_id': 'ADM-QA', 'role': 'ADMIN', 'display_name': '测试收费员'}
    nursing = {'staff_id': 'NRS-QA', 'role': 'NURSE', 'display_name': '测试护士'}
    actors = {item['role']: item for item in (clinician, imaging, cashier, nursing)}

    def staff_session(request, roles):
        role = request.headers.get('X-QA-Role')
        if role not in roles:
            from fastapi import HTTPException
            raise HTTPException(403, '岗位不匹配')
        return actors[role]

    monkeypatch.setattr(doctor_bridge, 'actor', staff_session)
    monkeypatch.setattr(legacy_imaging, 'actor', staff_session)
    base = cfg.clinic_origin
    doctor = TestClient(app, base_url=base, headers={'X-QA-Role': 'DOCTOR'})
    tech = TestClient(app, base_url=base, headers={'X-QA-Role': 'IMAGING'})
    billing = TestClient(app, base_url=base, headers={'X-QA-Role': 'ADMIN'})
    nurse = TestClient(app, base_url=base, headers={'X-QA-Role':'NURSE'})

    def reserve_appointment():
        draft_id = str(uuid4())
        monkeypatch.setattr(appointment_api, 'tool', lambda *args: {
            'data': {'draft_created': True, 'draft_id': draft_id, 'payload': {'doctor_name': '测试医生'}}
        })
        monkeypatch.setattr(appointment_api, '_resolve_doctor_staff_id', lambda *_: clinician['staff_id'])
        booked = patient_client.post('/api/clinic/appointments', json={
            'patient_uuid': patient_id, 'procedure_type': '口腔检查', 'doctor_id': 'DOC-QA',
            'requested_date': '2030-08-11', 'requested_start_time': '10:00',
        })
        assert booked.is_success, booked.text
        return patient_client.get('/api/clinic/encounters').json()[0]

    reserved = reserve_appointment()
    assert reserved['status'] == 'WAITING' and reserved['arrived_at'] is None
    visit = reserved['encounter_id']
    path = f'/api/doctor/encounters/{visit}'
    assert doctor.post(path+'/start', json={'identity_confirmed': False}).status_code == 409
    started = doctor.post(path+'/start', json={'identity_confirmed': True}).json()
    assert started['status'] == 'ACTIVE' and started['arrived_at']
    assert doctor.post(path+'/start', json={'identity_confirmed': True}).json()['arrived_at'] == started['arrived_at']
    assert nurse.get('/api/doctor/nursing').json()['visits'][0]['encounter_id']==visit
    assert nurse.post(f'/api/doctor/nursing/{visit}/actions',json={'kind':'PREPARATION','request_id':str(uuid4()),
        'data':{'room':'牙椅 1','handoff':'已完成现场核对'}}).status_code == 201
    assert nurse.post(f'/api/doctor/nursing/{visit}/actions',json={'kind':'SIGNED_NOTE','request_id':str(uuid4()),
        'data':{'text':'未授权'}}).status_code == 403

    external = patient_client.post(f'/api/clinic/encounters/{visit}/external-images',params={'modality':'PERIAPICAL'},
                                   content=sample_png(),headers={'Content-Type':'image/png'})
    assert external.status_code == 201, external.text
    assert tech.get('/api/imaging/tasks').json() == []
    assert doctor.get(path).json()['external_images'][0]['asset_id'] == external.json()['asset_id']
    stranger = TestClient(app, base_url=base, headers={'Origin':base})
    login(stranger)
    assert stranger.get(f'/api/clinic/imaging/{external.json()["asset_id"]}/file').status_code == 404

    request = {'modality':'PERIAPICAL', 'region':'36', 'clinical_question':'验收记录', 'idempotency_key':str(uuid4())}
    issued = doctor.post(path+'/imaging-orders', json=request)
    assert issued.status_code == 201, issued.text
    order = issued.json()['order_id']
    task = issued.json()['task_id']
    assert doctor.post(path+'/imaging-orders', json=request).json()['order_id'] == order
    assert doctor.post(path+'/imaging-orders', json={**request, 'region':'37'}).status_code == 409
    assert patient_client.get('/api/clinic/encounters').json()[0]['orders'][0]['order_id'] == order
    thread = patient_client.post('/api/clinic/threads').json()['thread_id']
    progress = patient_client.post('/api/clinic/chat/stream',json={'thread_id':thread,'message':'我的检查进度？',
                                                                  'client_msg_id':str(uuid4())})
    assert '医生已签发影像检查' in progress.text
    assert tech.get('/api/imaging/tasks').json()[0]['task_id'] == task
    task_path = f'/api/imaging/tasks/{task}'
    assert tech.post(task_path+'/claim', json={'identity_confirmed': True}).is_success
    assert tech.post(task_path+'/studies',params={'source_result_id':'wrong-type','observed_modality':'PANORAMIC'},
                     content=sample_png(),headers={'Content-Type':'image/png'}).status_code==409
    assert tech.get(task_path+'/studies').json()==[]
    result = tech.post(task_path+'/studies', params={'source_result_id':'device-test-1'},
                       content=sample_png(), headers={'Content-Type':'image/png'})
    assert result.status_code == 201, result.text
    asset = result.json()['asset_id']
    assert tech.post(task_path+'/studies', params={'source_result_id':'device-test-1'},
                     content=sample_png(), headers={'Content-Type':'image/png'}).json()['asset_id'] == asset
    image = f'/api/imaging/items/{asset}'
    second = tech.post(task_path+'/studies',params={'source_result_id':'device-test-2'},
                       content=sample_png(),headers={'Content-Type':'image/png'}).json()['asset_id']
    assert doctor.post(f'/api/imaging/items/{second}/reject',json={'note':'请重新核对原片'}).is_success
    assert tech.post(image+'/release').status_code == 409
    assert patient_client.get(f'/api/clinic/imaging/{asset}/file').status_code == 404
    assert doctor.get(image+'/source').is_success
    assert doctor.post(image+'/review', json={'note':'核对原片', 'description':'医生签署的影像说明'}).is_success
    assert tech.post(image+'/release').status_code == 409
    assert doctor.get(path).json()['orders'][0]['status']=='ISSUED'
    original = tech.post(task_path+'/studies',params={'source_result_id':'device-test-2-original','original_for':second},
                         content=sample_png(),headers={'Content-Type':'image/png'})
    assert original.status_code == 201 and 'asset_id' in original.json(), original.text
    supplement = f'/api/imaging/items/{original.json()["asset_id"]}'
    assert doctor.get(supplement+'/source').is_success
    assert doctor.post(supplement+'/reject',json={'note':'还需核对','confirmed_original':True}).is_success
    corrected = tech.post(task_path+'/studies',params={'source_result_id':'device-test-2-corrected','original_for':original.json()['asset_id']},
                         content=sample_png(),headers={'Content-Type':'image/png'})
    assert corrected.status_code==201 and 'asset_id' in corrected.json(), corrected.text
    corrected_path = f'/api/imaging/items/{corrected.json()["asset_id"]}'
    assert doctor.get(corrected_path+'/source').is_success
    assert doctor.post(corrected_path+'/retake',json={'note':'医生已核对原片并要求重新采集','confirmed_original':True}).is_success
    assert tech.post(image+'/release').status_code==409
    replacement = tech.post(task_path+'/studies',params={'source_result_id':'device-test-2-retake','original_for':corrected.json()['asset_id']},
                            content=sample_png(),headers={'Content-Type':'image/png'})
    assert replacement.status_code==201 and 'asset_id' in replacement.json(), replacement.text
    replacement_path=f'/api/imaging/items/{replacement.json()["asset_id"]}'
    assert doctor.get(replacement_path+'/source').is_success
    assert doctor.post(replacement_path+'/review',json={'note':'已复核','description':'重采影像获确认','confirmed_original':True}).is_success
    assert tech.post(image+'/release').is_success
    assert tech.post(image+'/release').is_success
    assert patient_client.get(f'/api/clinic/imaging/{asset}/file').is_success
    cancelled = doctor.post(path+'/imaging-orders', json={**request,'idempotency_key':str(uuid4())}).json()
    late_path = f'/api/imaging/tasks/{cancelled["task_id"]}'
    assert tech.post(late_path+'/claim',json={'identity_confirmed':True}).is_success
    assert doctor.post(path+f'/imaging-orders/{cancelled["order_id"]}/cancel',json={'reason':'无需追加检查'}).is_success
    late = tech.post(late_path+'/studies',params={'source_result_id':'after-cancel'},
                     content=sample_png(),headers={'Content-Type':'image/png'})
    assert late.json()['status']=='QUARANTINED'
    assert len(tech.get(late_path+'/quarantine').json())==1
    assert tech.get(late_path+'/studies').json()==[]

    def action(client, prefix, kind, data):
        response = client.post(prefix+'/actions', json={'kind':kind, 'request_id':str(uuid4()), 'data':data})
        assert response.is_success, response.text
        return response.json()

    action(doctor, path, 'SIGNED_NOTE', {'text':'本次检查与治疗病历', 'image_asset_ids':[asset]})
    plan = action(doctor, path, 'TREATMENT_PLAN', {'items':[{'name':'口腔检查', 'region':'36', 'fee_cents':8000}]})
    consent = action(patient_client, f'/api/clinic/encounters/{visit}', 'PLAN_DECISION',
                     {'plan_id':plan['event_id'], 'accepted_items':[0]})
    execution = action(doctor, path, 'PROCEDURE_DONE', {'consent_id':consent['event_id'], 'item':0})
    payment = action(billing, f'/api/desk/settlement/{visit}', 'PAYMENT',
                     {'procedure_id':execution['event_id'], 'receipt_no':'PILOT-1', 'amount_cents':8000})
    action(billing, f'/api/desk/settlement/{visit}', 'REFUND',
           {'payment_id':payment['event_id'], 'receipt_no':'REFUND-1', 'amount_cents':1000, 'reason':'测试部分退款'})
    follow = action(doctor, path, 'FOLLOW_UP', {'date':'2090-01-01', 'instructions':'复诊登记'})
    assert doctor.post(path+'/close').json()['status'] == 'CLOSED'
    reply = action(patient_client, f'/api/clinic/encounters/{visit}', 'FOLLOW_UP_REPLY',
                   {'follow_up_id':follow['event_id'],'feedback':'已收到安排'})
    action(doctor,path,'FOLLOW_UP_REVIEW',{'reply_id':reply['event_id'],'note':'已处理'})
    result = patient_client.get('/api/clinic/encounters').json()[0]
    assert result['status'] == 'CLOSED'
    assert {'SIGNED_NOTE','FOLLOW_UP','PROCEDURE_DONE','PAYMENT','REFUND'} <= {event['kind'] for event in result['events']}
    assert 'text' not in next(event for event in result['events'] if event['kind']=='SIGNED_NOTE')['payload']
    new_visit = reserve_appointment()
    assert new_visit['status'] == 'WAITING' and new_visit['arrived_at'] is None
    assert new_visit['encounter_id'] != visit
    assert reserve_appointment()['encounter_id'] == new_visit['encounter_id']
