import io
import json
from uuid import uuid4

from PIL import Image, PngImagePlugin


def sample_png():
    metadata = PngImagePlugin.PngInfo()
    metadata.add_text('fixture_private_label', 'EXAMPLE-HEADER-DO-NOT-SEND')
    output = io.BytesIO()
    Image.new('RGB', (120, 80), '#516f8a').save(output, 'PNG', pnginfo=metadata)
    return output.getvalue()


def test_actual_pixels_reencoded_without_metadata_and_digest_is_stable():
    from clinic_bff.imaging import prepare_image

    raw = sample_png()
    media = prepare_image(raw, 'image/png')
    with Image.open(io.BytesIO(media.data)) as clean:
        assert clean.size == (120, 80)
        assert clean.getpixel((0, 0)) == (81, 111, 138)
    assert b'EXAMPLE-HEADER-DO-NOT-SEND' not in media.data
    assert media.digest == prepare_image(media.data, 'image/png').digest
    assert '120 × 80' in media.description


def test_panorama_vision_describes_visible_structures_and_ignores_model_diagnosis(monkeypatch):
    import httpx

    from clinic_bff import imaging_media

    model_response = {'quality':'clear', 'scope':'wide_arches', 'color':'grayscale', 'upper_teeth':'visible', 'lower_teeth':'visible',
                      'root_outlines':'unknown', 'bright_areas':'visible', 'edge_marker':'visible',
                      'diagnosis':'DO NOT PUBLISH', 'jaw_outlines':'possible pathology'}

    def reply(request):
        messages = json.loads(request.content)['messages']
        assert 'quality' in messages[0]['content']
        assert messages[1]['content'][0]['image_url']['url'].startswith('data:image/png;base64,')
        return httpx.Response(200, json={'choices':[{'message':{'content':json.dumps(model_response)}}]})

    client = httpx.Client
    monkeypatch.setattr(imaging_media.httpx,'Client',lambda **kwargs: client(transport=httpx.MockTransport(reply), **kwargs))
    media = imaging_media.prepare_image(sample_png(), 'image/png')
    result = imaging_media.synthetic_appearance(media, 'PANORAMIC')
    assert result.quality == 'CLEAR'
    assert result.description == '全景片可见内容：灰度画面，可见上下牙列。部分牙齿区域可见高亮影，图像边缘可见标记。'
    model_response.update(quality='blurred')
    result = imaging_media.synthetic_appearance(media, 'PANORAMIC')
    assert result.quality == 'INSUFFICIENT' and '清晰度不足' in result.description
    assert '重拍' not in result.description and '牙列' not in result.description
    model_response.clear()
    model_response.update(quality='clear', scope='local_teeth', crowns='visible', apices='visible')
    result = imaging_media.synthetic_appearance(media, 'PERIAPICAL')
    assert result.quality == 'CLEAR' and '根尖片可见内容' in result.description and '可见根尖' in result.description
    model_response.clear()
    assert imaging_media.synthetic_appearance(media, 'PERIAPICAL').quality == 'UNDETERMINED'


def test_upload_review_release_and_revoke_are_patient_and_role_scoped(patient_client, monkeypatch):
    from fastapi.testclient import TestClient

    from clinic_bff import imaging
    from clinic_bff.config import settings
    from clinic_bff.config import transaction
    from clinic_bff.main import app
    from clinic_bff.profile.profile_link_api import issue_code
    from dental_hub.db import tenant_connection
    from test_patient_auth_and_isolation import login

    branch, tenant = settings().clinic_branch_id, settings().clinic_tenant_id
    patient_uuid = uuid4()
    with tenant_connection(tenant) as conn:
        conn.execute('INSERT INTO patient_master_index(patient_uuid,tenant_id,external_id_hash,is_synthetic) VALUES(%s,%s,%s,true)',
                     (patient_uuid, tenant, str(patient_uuid)))
    phone = login(patient_client)
    assert patient_client.post('/api/clinic/profile/link', json={'code':issue_code(str(patient_uuid), phone, '影像测试')}).is_success
    thread_id = patient_client.post('/api/clinic/threads').json()['thread_id']
    with transaction() as conn:
        conn.execute("UPDATE clinic_consult_threads SET status='DOCTOR_ACTIVE',assigned_doctor_id='QA-DOCTOR' WHERE thread_id=%s", (thread_id,))

    principal = {'staff_id':'QA-IMAGE', 'role':'IMAGING', 'display_name':'影像测试人员'}
    monkeypatch.setitem(app.dependency_overrides, imaging.imaging_actor, lambda: principal)
    staff = TestClient(app, base_url=settings().clinic_origin)
    params = {'thread_id':thread_id, 'modality':'PHOTO'}
    raw = sample_png()
    assert staff.get('/api/imaging/encounters').json()[0]['thread_id'] == thread_id
    assert staff.post('/api/imaging/items', params=params, content=b'broken', headers={'Content-Type':'image/png'}).status_code == 422
    uploaded = staff.post('/api/imaging/items', params=params, content=raw, headers={'Content-Type':'image/png'})
    assert uploaded.status_code == 201
    asset = uploaded.json()['asset_id']
    assert uploaded.json()['status'] == 'PENDING_REVIEW'
    repeated = staff.post('/api/imaging/items', params=params, content=raw, headers={'Content-Type':'image/png'})
    assert repeated.json()['asset_id'] == asset
    assert len(staff.get('/api/imaging/items', params={'thread_id':thread_id}).json()) == 1
    assert staff.post(f'/api/imaging/items/{asset}/review', json={'note':'已复核图像可读性'}).status_code == 403
    assert staff.post(f'/api/imaging/items/{asset}/release').status_code == 409
    assert patient_client.get(f'/api/clinic/imaging/{asset}/file').status_code == 404
    principal.update(staff_id='WRONG-DOCTOR', role='DOCTOR')
    assert staff.post(f'/api/imaging/items/{asset}/review', json={'note':'已复核'}).status_code == 404
    assert staff.post('/api/imaging/items', params=params, content=raw, headers={'Content-Type':'image/png'}).status_code==404
    principal['staff_id'] = 'QA-DOCTOR'
    doctor_asset = staff.post('/api/imaging/items', params=params, content=raw, headers={'Content-Type':'image/png'})
    assert doctor_asset.status_code==201
    assert doctor_asset.json()["uploader_role"]=="DOCTOR"
    assert patient_client.get('/api/clinic/imaging/'+doctor_asset.json()["asset_id"]+'/file').status_code==404
    principal['staff_id'] = 'QA-DOCTOR'
    assert staff.post(f'/api/imaging/items/{asset}/review', json={'note':'本图用于接诊沟通', 'description':'复核后的影像文字'}).json()['status'] == 'REVIEWED'
    principal.update(staff_id='QA-IMAGE', role='IMAGING')
    assert staff.post(f'/api/imaging/items/{asset}/release').json()['status'] == 'RELEASED'
    released_item = patient_client.get('/api/clinic/imaging').json()[0]
    assert released_item['asset_id'] == asset and released_item['description'] == '复核后的影像文字'
    assert 'draft_description' not in released_item
    result = patient_client.get(f'/api/clinic/imaging/{asset}/file')
    assert result.headers['Content-Type'] == 'image/png'
    assert b'EXAMPLE-HEADER-DO-NOT-SEND' not in result.content
    assert Image.open(io.BytesIO(result.content)).getpixel((0, 0)) == (81, 111, 138)
    stranger = TestClient(app, base_url=settings().clinic_origin, headers={'Origin':settings().clinic_origin})
    login(stranger)
    assert stranger.get(f'/api/clinic/imaging/{asset}/file').status_code == 404
    assert stranger.post('/api/clinic/imaging', params=params, content=raw, headers={'Content-Type':'image/png'}).status_code == 404
    assert staff.post(f'/api/imaging/items/{asset}/revoke').json()['status'] == 'REVOKED'
    assert patient_client.get(f'/api/clinic/imaging/{asset}/file').status_code == 404
    monkeypatch.setattr(imaging,'vision_enabled',lambda: True)
    monkeypatch.setattr(imaging,'synthetic_appearance',lambda *_: imaging.VisionAssessment('影像清晰度不足。','INSUFFICIENT'))
    headers = {'Content-Type':'image/png'}
    for modality in ('PANORAMIC', 'PERIAPICAL'):
        poor = staff.post('/api/imaging/items',params={**params,'modality':modality,'use_vision':True},content=raw,headers=headers).json()
        poor_id = poor['asset_id']
        assert poor['quality_status'] == 'INSUFFICIENT'
        assert '重拍' not in poor['description']
        principal.update(staff_id='QA-DOCTOR',role='DOCTOR')
        assert staff.post(f'/api/imaging/items/{poor_id}/retake',json={'note':'尝试跳过原片'}).status_code == 409
        assert staff.post(f'/api/imaging/items/{poor_id}/original',content=raw,headers=headers).status_code == 403
        principal.update(staff_id='QA-IMAGE',role='IMAGING')
        original_path = f'/api/imaging/items/{poor_id}/original'
        original = staff.post(original_path, content=raw, headers=headers).json()
        original_id = original['asset_id']
        assert original_id != poor_id and original['original_for_asset_id'] == poor_id
        assert staff.post(original_path, content=raw, headers=headers).json()['asset_id'] == original_id
        assert staff.post(f'/api/imaging/items/{original_id}/retake',json={'note':'非医生'}).status_code == 403
        principal.update(staff_id='QA-DOCTOR',role='DOCTOR')
        action = 'review' if modality == 'PANORAMIC' else 'retake'
        body = {'note':'已核对', 'description':'医生核对后的正式说明'} if action == 'review' else {'note':'原片细节不足'}
        decision = f'/api/imaging/items/{original_id}/{action}'
        assert staff.post(decision, json={**body,'confirmed_original':True}).status_code == 409
        assert staff.get(f'/api/imaging/items/{original_id}/file').is_success
        assert staff.post(decision, json=body).status_code == 409
        assert staff.post(decision, json={**body,'confirmed_original':True}).json()['status'] == ('REVIEWED' if action == 'review' else 'RETAKE_REQUIRED')
        assert patient_client.get(f'/api/clinic/imaging/{original_id}/file').status_code == 404
        principal.update(staff_id='QA-IMAGE',role='IMAGING')
        assert staff.post(f'/api/imaging/items/{poor_id}/release').status_code == 409
        assert patient_client.get(f'/api/clinic/imaging/{poor_id}/file').status_code == 404
        result=staff.post(f'/api/imaging/items/{original_id}/release')
        assert result.status_code == (200 if action == 'review' else 409)
        assert patient_client.get(f'/api/clinic/imaging/{original_id}/file').status_code == (200 if action == 'review' else 404)
    submitted = patient_client.post('/api/clinic/imaging', params=params, content=raw, headers={'Content-Type':'image/png'})
    assert submitted.status_code == 201 and submitted.json()['uploader_role'] == 'PATIENT'
    assert patient_client.get(f"/api/clinic/imaging/{submitted.json()['asset_id']}/file").is_success
    with transaction() as conn:
        entries=conn.execute("SELECT action,count(*) AS n FROM clinic_platform_audit_log WHERE target_ref=%s GROUP BY action", (asset,)).fetchall()
        assert {entry['action']:entry['n'] for entry in entries} == {
            'IMAGE_UPLOADED':1, 'IMAGE_REVIEWED':1, 'IMAGE_RELEASED':1, 'IMAGE_REVOKED':1, 'IMAGE_FILE_READ':1,
        }


from fastapi import Depends, FastAPI, Request
from fastapi.testclient import TestClient

from clinic_bff.auth import doctor_bridge
from clinic_bff.config import settings


def test_clinic_staff_mfa_is_disabled_for_all_requests(monkeypatch):
    cfg = settings()
    monkeypatch.setattr(cfg, 'app_env', 'production')
    staff = {'employee_no': 'IMG-0001', 'role': 'IMAGING', 'mfa_verified': False, 'mfa_required': False}
    local = Request({'type': 'http', 'client': ('127.0.0.1', 42000)})
    remote = Request({'type': 'http', 'client': ('192.0.2.1', 42000)})
    assert not doctor_bridge.needs_mfa(local, staff)
    assert not doctor_bridge.needs_mfa(remote, staff)


def test_imaging_staff_login_uses_password_directly_and_keeps_role_and_branch_isolation(monkeypatch):
    cfg = settings()
    staff = {
        "staff_id": "test-image-staff",
        "employee_no": "IMG-0001",
        "display_name": "影像人员",
        "role": "IMAGING",
        "tenant_id": cfg.clinic_tenant_id,
        "current_branch_id": cfg.clinic_branch_id,
        "csrf_token": "hub-csrf-fixture",
        "mfa_verified": False,
        "mfa_required": False,
        "mfa_enrolled": False,
    }

    def call(state, method, path, body=None):
        return {"staff": staff}, {"staff_session": "fixture"}

    class SessionStore(dict):
        def set(self, name, value, *, ex):
            self[name] = value

    store = SessionStore()
    monkeypatch.setattr(doctor_bridge, "staff_call", call)
    monkeypatch.setattr(doctor_bridge, "cache", lambda: store)
    clinic = FastAPI()
    clinic.include_router(doctor_bridge.router)

    @clinic.get("/api/imaging/staff-check")
    def imaging_check(principal=Depends(doctor_bridge.imaging)):
        return {"role": principal["role"]}

    client = TestClient(clinic, base_url=cfg.clinic_origin, headers={"Origin": cfg.clinic_origin})
    login = client.post("/api/doctor/auth/login", json={"employee_no": "IMG-0001", "password": "fixture"})
    assert login.status_code == 200
    assert login.json() == {"role": "IMAGING", "mfa_needed": False, "enrolled": False}
    assert client.get("/api/imaging/staff-check").json() == {"role": "IMAGING"}

    # 旧动态验证码端点已停用返回 410
    headers = {"X-CSRF-Token": client.cookies["clinic_staff_csrf"]}
    assert client.post("/api/doctor/auth/verify", json={"code": "123456"}, headers=headers).status_code == 404
    assert client.post("/api/doctor/auth/enroll", headers=headers).status_code == 404

    # 跨门店与越权岗位隔离保持严格 403；人工客服 FRONT_DESK 彻底禁止登录诊所前端（客服全 Agent）
    staff["current_branch_id"] = "OTHER_BRANCH"
    assert client.get("/api/imaging/staff-check").status_code == 403
    staff["current_branch_id"] = cfg.clinic_branch_id
    assert client.get("/api/doctor/session").status_code == 403

    staff["role"] = "FRONT_DESK"
    fd_login = client.post("/api/doctor/auth/login", json={"employee_no": "FD-0027", "password": "fixture"})
    assert fd_login.status_code == 403


def test_pilot_synthetic_staff_seeds_add_two_clinic_staff_and_imaging():
    from dental_hub.mcp_server.staff_auth import DEFAULT_SYNTHETIC_STAFF_SEED

    accounts = {entry["employee_no"]: entry for entry in DEFAULT_SYNTHETIC_STAFF_SEED}
    assert accounts["DOC-0017"]["role"] == "DOCTOR"
    assert accounts["DOC-0017"]["mfa_required"] is False
    assert accounts["FD-0028"]["role"] == "FRONT_DESK"
    assert accounts["IMG-0001"]["role"] == "IMAGING"
    assert accounts["IMG-0001"]["mfa_required"] is False


"""二维示意的范围、布局、真实性提示和隐私边界。"""
from io import BytesIO

import pytest
from PIL import Image, ImageStat

from clinic_bff.encounters.imaging_agent import render_synthetic_dental_xray_png
from clinic_bff.imaging_media import prepare_image


def render(kind='PANORAMIC', region='36牙位', findings=None, name='测试姓名'):
    return render_synthetic_dental_xray_png(modality=kind, region=region, clinical_question='排查36缺牙',
            findings=findings or {}, patient_name=name, order_id='测试检查单号')


def test_panorama_is_deidentified_and_reproducible():
    raw, desc = render()
    assert '模拟' in desc and '缺牙' not in desc and '未见' not in desc
    assert raw == render(name='另一个人')[0]
    image=Image.open(BytesIO(raw))
    assert image.width >= 2400 and image.width / image.height > 2
    assert prepare_image(raw,'image/png').width == image.width


def test_missing_is_local_and_never_changes_the_opposite_arch():
    from clinic_bff.encounters.projection import layout
    positions=layout('PANORAMIC','36')
    assert len(positions)==32 and positions['46'][0]<positions['36'][0]
    assert positions['16'][1]<positions['46'][1]
    x,y,w,h=positions['36']
    missing,desc=render(findings={'36':{'condition':'MISSING','note':'绝密信息'}})
    assert '36' in desc and '缺牙' in desc and '绝密信息' not in desc
    def brightness(raw):
        im=Image.open(BytesIO(raw)).convert('L')
        return ImageStat.Stat(im.crop((x-w//3,y-h//3,x+w//3,y+h//3))).mean[0]
    assert brightness(render()[0]) > brightness(missing)+25


def test_local_projection_uses_only_requested_arch():
    from clinic_bff.encounters.projection import layout
    p=layout('PERIAPICAL','36')
    assert set(p)=={'35','36','37'} and p['35'][0]<p['36'][0]<p['37'][0]
    raw,desc=render('PERIAPICAL','36',{'16':{'condition':'CROWN'}})
    assert '16' not in desc and '36' in desc
    assert Image.open(BytesIO(raw)).height>Image.open(BytesIO(raw)).width
    with pytest.raises(ValueError):
        layout('PERIAPICAL','全口')
