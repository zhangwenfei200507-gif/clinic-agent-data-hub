from secrets import randbelow


def login(client):
    from clinic_bff.auth.patient_session import phone_hash, mailbox
    from clinic_bff.config import cache
    phone = "139" + str(randbelow(10**8)).zfill(8)
    sent = client.post("/api/clinic/auth/sms/send", json={"phone": phone})
    assert sent.status_code == 200
    assert client.post("/api/clinic/auth/sms/send", json={"phone": phone}).status_code == 429
    code = cache().get(mailbox(phone_hash(phone)))
    assert code and code not in sent.text
    assert client.post("/api/clinic/auth/sms/verify", json={"phone": phone, "code": code}).is_success
    client.headers["X-CSRF-Token"] = client.cookies["clinic_patient_csrf"]
    return phone


def test_login_and_revocation(patient_client):
    client = patient_client
    assert client.get("/api/clinic/auth/start").status_code == 200
    assert client.get("/api/clinic/me").status_code == 401
    phone = login(client)
    assert phone not in client.get("/api/clinic/me").text
    assert client.get("/api/clinic/me").is_success
    assert client.post("/api/clinic/auth/logout", headers={"X-CSRF-Token": ""}).status_code == 403
    assert client.post("/api/clinic/auth/logout").is_success
    assert client.get("/api/clinic/me").status_code == 401


def test_revoke_other_devices_keeps_current_session(patient_client):
    from fastapi.testclient import TestClient
    from clinic_bff.main import app

    client = patient_client
    login(client)
    other = TestClient(app, base_url=str(client.base_url))
    for cookie in client.cookies.jar:
        other.cookies.jar.set_cookie(cookie)
    assert other.get('/api/clinic/me').is_success
    assert client.post('/api/clinic/auth/devices/revoke-others').is_success
    assert client.get('/api/clinic/me').is_success
    assert other.get('/api/clinic/me').status_code == 401
    assert [device['current'] for device in client.get('/api/clinic/auth/devices').json()] == [True]


def test_sms_normalizes_formatted_phone_and_reports_test_delivery(patient_client):
    from clinic_bff.auth.patient_session import phone_hash, mailbox
    from clinic_bff.config import cache

    phone = "139" + str(randbelow(10**8)).zfill(8)
    formatted = f"　＋８６ {phone[:3]} {phone[3:7]}－{phone[7:]} "
    result = patient_client.post("/api/clinic/auth/sms/send", json={"phone": formatted})
    assert result.status_code == 200
    assert result.json() == {
        "cooldown_seconds": 60, "expires_in_seconds": 300, "delivery": "test_mailbox",
    }
    code = cache().get(mailbox(phone_hash(phone)))
    assert code and code not in result.text
    assert patient_client.get("/api/clinic/me").status_code == 401
    wrong = "000000" if code != "000000" else "111111"
    verify_path = "/api/clinic/auth/sms/verify"
    assert patient_client.post(verify_path, json={"phone": formatted, "code": wrong}).status_code == 401
    assert patient_client.get("/api/clinic/me").status_code == 401
    checked = patient_client.post(verify_path, json={"phone": formatted, "code": code[:3] + " " + code[3:]})
    assert checked.json() == {"authenticated": True}
    assert patient_client.get("/api/clinic/me").json()["phone_masked"] == f"{phone[:3]}****{phone[-4:]}"


def test_local_demo_creates_independent_unlinked_accounts(patient_client, monkeypatch):
    from fastapi.testclient import TestClient
    from clinic_bff.config import settings
    from clinic_bff.main import app

    cfg = settings()
    path = "/api/clinic/auth/demo"
    with TestClient(app, base_url=cfg.clinic_origin, client=("127.0.0.1", 50000)) as local:
        headers = {"Origin": cfg.clinic_origin}
        assert not local.get("/api/clinic/auth/start").json().get("patient_demo_login")
        assert local.post(path, headers=headers).status_code == 404
        monkeypatch.setattr(cfg, "clinic_patient_demo_login", True)
        assert local.get("/api/clinic/auth/start").json()["patient_demo_login"] is True
        assert local.post(path, headers={"Origin": "https://unrelated.example"}).status_code == 403
        assert local.post(path, headers=headers).json() == {"authenticated": True}
        first = local.get("/api/clinic/me").json()
        assert first["phone_masked"] is None and not first["profiles"]
        assert local.get("/api/clinic/records").status_code == 403
        assert local.get("/api/desk/queue").status_code == 404
        assert local.get("/api/doctor/encounters").status_code == 401
        local.cookies.clear()
        assert local.post(path, headers=headers).is_success
        assert local.get("/api/clinic/me").json()["account_id"] != first["account_id"]
    assert patient_client.post(path).status_code == 404


def test_linked_demo_reuses_only_prepared_account(patient_client, monkeypatch):
    from uuid import uuid4

    from fastapi.testclient import TestClient
    from clinic_bff.config import settings
    from clinic_bff.config import transaction
    from clinic_bff.main import app

    cfg = settings()
    account_id, sample_id = uuid4(), uuid4()
    monkeypatch.setattr(cfg, "clinic_patient_demo_login", True)
    monkeypatch.setattr(cfg, "clinic_linked_demo_account_id", account_id)
    with transaction() as conn:
        conn.execute(
            "INSERT INTO clinic_patient_accounts(account_id,tenant_id) VALUES(%s,%s)",
            (account_id, cfg.clinic_tenant_id),
        )
        conn.execute(
            """INSERT INTO clinic_patient_profile_links
               (tenant_id,account_id,patient_uuid,branch_id,relation_type,link_status,verified_by)
               VALUES(%s,%s,%s,%s,'SELF','VERIFIED','LOCAL_SYNTHETIC_DEMO')""",
            (cfg.clinic_tenant_id, account_id, sample_id, cfg.clinic_branch_id),
        )
    with TestClient(app, base_url=cfg.clinic_origin, client=("127.0.0.1", 50000),
                    headers={"Origin": cfg.clinic_origin}) as browser:
        assert browser.get("/api/clinic/auth/start").json()["linked_demo_available"] is True
        assert browser.post("/api/clinic/auth/demo", json={"profile": "linked"}).is_success
        account = browser.get("/api/clinic/me").json()
        assert account["account_id"] == str(account_id)
        assert account["profiles"][0]["patient_uuid"] == str(sample_id)
        assert browser.post("/api/clinic/auth/demo", json={"profile": "new"}).is_success
        account = browser.get("/api/clinic/me").json()
        assert account["account_id"] != str(account_id) and account["profiles"] == []


from urllib.parse import parse_qs,urlparse
from datetime import datetime,timezone,timedelta
import pytest
from fastapi import HTTPException
from pydantic import SecretStr

def test_closed_channels_and_last_method(patient_client):
    c=patient_client
    assert not c.get("/api/clinic/auth/start").json()["wechat_enabled"]
    assert c.get("/api/clinic/auth/oidc/WECHAT",follow_redirects=False).status_code==404
    login(c)
    assert c.delete("/api/clinic/auth/identities/SMS").status_code==409


def test_oidc_signed_claims_and_browser_transaction(patient_client,monkeypatch):
    import jwt
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives import serialization
    from clinic_bff.config import settings
    from clinic_bff.auth import oidc_casdoor as oidc
    cfg=settings()
    from clinic_bff.main import app
    if not cfg.clinic_oidc_issuer:
        monkeypatch.setattr(app.router,"routes",list(app.router.routes))
        app.include_router(oidc.router)
    key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    pem=key.public_key().public_bytes(serialization.Encoding.PEM,serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    for n,v in {"clinic_oidc_issuer":"https://idp.example.test","clinic_wechat_enabled":True,
                "clinic_wechat_client_id":"patient-wechat","clinic_wechat_client_secret":SecretStr("test"),
                "clinic_oidc_public_key":pem}.items():monkeypatch.setattr(cfg,n,v)
    c=patient_client
    r=c.get("/api/clinic/auth/oidc/WECHAT",follow_redirects=False)
    assert r.status_code==303
    query=parse_qs(urlparse(r.headers["location"]).query)
    assert query["code_challenge_method"]==["S256"]
    assert c.get("/api/clinic/auth/callback",params={"code":"fake","state":"invalid"}).status_code==400
    def token(nonce):
        return jwt.encode(dict(iss=cfg.clinic_oidc_issuer,aud="patient-wechat",owner="clinic-patients",
                sub="稳定主体",nonce=nonce,exp=datetime.now(timezone.utc)+timedelta(minutes=5)),key,algorithm="RS256")
    with pytest.raises(HTTPException):
        oidc.claims(token("不相符"),"patient-wechat",query["nonce"][0])
    monkeypatch.setattr(oidc,"exchange",lambda *a:token(query["nonce"][0]))
    callback=c.get("/api/clinic/auth/callback",params={"code":"testing","state":query["state"][0]},follow_redirects=False)
    assert callback.status_code==303
    assert c.get("/api/clinic/me").json()["providers"]==["WECHAT"]
    assert c.get("/api/clinic/auth/callback",params={"code":"testing","state":query["state"][0]}).status_code==400


from uuid import uuid4
from fastapi.testclient import TestClient

def test_link_code_bound_to_account_and_family_revocation(patient_client):
    from clinic_bff.profile.profile_link_api import issue_code, verified_link
    from clinic_bff.config import settings
    from clinic_bff.main import app
    client = patient_client
    phone = login(client)
    patient = str(uuid4())
    code = issue_code(patient, phone, "核验员")
    with TestClient(app, base_url=settings().clinic_origin, headers={"Origin": settings().clinic_origin}) as other:
        login(other)
        path = "/api/clinic/profile/link"
        assert other.post(path, json={"code": code}).status_code == 403
        assert client.post(path, json={"code": code}).is_success
        assert client.post(path, json={"code": code}).status_code == 403
        recipient = other.get("/api/clinic/me").json()["account_id"]
        grant = client.post("/api/clinic/profile/family", json={"account_id": recipient, "patient_uuid": patient})
        assert grant.is_success
        assert verified_link(recipient, patient)["relation_type"] == "FAMILY_DELEGATE"
        assert client.delete("/api/clinic/profile/family/" + grant.json()["link_id"]).is_success
        assert other.get("/api/clinic/me").json()["profiles"] == []


def test_local_new_patient_intake_preserves_consultation(patient_client, monkeypatch):
    from clinic_bff.config import settings
    from clinic_bff.main import app
    from clinic_bff.profile import profile_link_api

    cfg = settings()
    monkeypatch.setattr(cfg, "clinic_patient_demo_login", True)
    document = uuid4()
    calls = []

    def intake_tool(name, data):
        calls.append((name, data))
        return {"data": {"patient_uuid": str(document), "is_new_identity": True}}

    with TestClient(app, base_url=cfg.clinic_origin, client=("127.0.0.1", 50000),
                    headers={"Origin": cfg.clinic_origin}) as browser:
        assert browser.post("/api/clinic/auth/demo", json={"profile": "new"}).is_success
        browser.headers["X-CSRF-Token"] = browser.cookies["clinic_patient_csrf"]
        account = browser.get("/api/clinic/me").json()
        assert account["profiles"] == []
        thread = browser.post("/api/clinic/threads").json()["thread_id"]
        url = "/api/clinic/profile/demo-intake"
        monkeypatch.setattr(profile_link_api, "tool", intake_tool)
        body = {"chief_complaint": "首次口腔检查", "thread_id": thread, "contact_phone": "13900000000"}
        assert browser.post(url, json=body).status_code == 422
        body["full_name"] = "合成验收患者"
        assert browser.post(url, json=body).is_success
        assert browser.post(url, json=body).is_success
        assert len(calls) == 1 and calls[0][0] == "register_new_patient_intake"
        assert calls[0][1]["synthetic_intake_id"] == account["account_id"]
        assert "phone" not in calls[0][1]
        assert calls[0][1]["unverified_phone"] == body["contact_phone"]
        assert calls[0][1]["full_name"] == body["full_name"]
        assert browser.get("/api/clinic/me").json()["profiles"][0]["patient_uuid"] == str(document)
        from clinic_bff.config import transaction
        with transaction() as conn:
            row = conn.execute("SELECT patient_uuid FROM clinic_consult_threads WHERE thread_id=%s", (thread,)).fetchone()
            assert row["patient_uuid"] == document


def test_patient_records_only_return_care_for_matching_verified_procedure(patient_client, monkeypatch):
    from clinic_bff.profile import profile_link_api as record_api
    from clinic_bff.profile.profile_link_api import issue_code

    phone = login(patient_client)
    patient_id = uuid4()
    code = issue_code(patient_id, phone, "合成验收")
    assert patient_client.post("/api/clinic/profile/link", json={"code": code}).is_success
    events = [{"event_type": "PATIENT_REPORTED", "verification_status": "PENDING_REVIEW",
               "structured_attributes": {"procedure_code": "PROC_EXTRACTION"}}]
    calls = []

    def clinic_tool(name, params):
        calls.append(name)
        if name == "get_patient_memory_bundle":
            return {"data": {"found": True, "l2_recent_events": events}}
        return {"data": {"items": [
            {"doc_code": "SOP-PERIO-SYSTEMATIC", "content": "无关护理资料"},
            {"doc_code": "SOP-POST-EXT-CARE", "section_heading": "1. 拔牙术后护理要点", "content": "匹配护理资料"},
        ]}}

    monkeypatch.setattr(record_api, "tool", clinic_tool)
    assert patient_client.get("/api/clinic/records").json()["care"] == []
    assert calls == ["get_patient_memory_bundle"]
    events[0].update(event_type="PROCEDURE", verification_status="VERIFIED")
    data = patient_client.get("/api/clinic/records").json()
    assert [item["doc_code"] for item in data["care"]] == ["SOP-POST-EXT-CARE"]

def test_record_summary_separates_alerts_and_hides_internal_placeholders():
    from clinic_bff.profile.profile_link_api import split_summary

    plain, reports = split_summary('画像：患者[PER_1]，电话[PHONE_1] | 过敏史：否认已知药物过敏 | 高危警示:患者自述磺胺过敏')
    assert '否认已知药物过敏' in plain
    assert '[' not in plain
    assert reports == ['患者自述磺胺过敏']


from clinic_bff.config import Settings


@pytest.mark.parametrize("overrides",[
    {"clinic_sms_test_mode":True},{"clinic_patient_demo_login":True},{"enforce_https":False},{"clinic_cookie_secure":False},
    {"clinic_origin":"http://clinic.example.test"},{"clinic_phone_secret":"demo"},
])
def test_production_refuses_unsafe_settings(overrides):
    args=dict(app_env="production",enforce_https=True,clinic_cookie_secure=True,clinic_sms_test_mode=False,clinic_patient_demo_login=False,
              clinic_origin="https://clinic.example.test",clinic_phone_secret="b"*64,clinic_hub_url="https://dental-hub:8090")
    args.update(overrides)
    with pytest.raises(ValueError):
        Settings(**args)


@pytest.mark.parametrize(('enabled', 'source', 'proto', 'expected'), [
    (False, '127.0.0.1', 'https', 403),
    (True, '127.0.0.1', 'https', 200),
    (True, '192.0.2.30', 'https', 403),
    (True, '127.0.0.1', 'https,http', 403),
])
def test_forwarded_https_requires_enabled_and_trusted_proxy(monkeypatch, enabled, source, proto, expected):
    from fastapi.testclient import TestClient
    from clinic_bff.config import settings
    from clinic_bff.main import app

    cfg = settings()
    monkeypatch.setattr(cfg, 'enforce_https', True)
    monkeypatch.setattr(cfg, 'clinic_trust_proxy_headers', enabled)
    c = TestClient(app, client=(source, 49100))
    result = c.get('/openapi.json', headers={'X-Forwarded-Proto': proto})
    assert result.status_code == expected
    if expected == 200:
        assert result.headers['Strict-Transport-Security'] == 'max-age=31536000; includeSubDomains'


from pathlib import Path
import tomllib

ROOT = Path(__file__).resolve().parents[2]


def test_independent_service_and_scoped_tables():
    manifest = ROOT / "clinic_backend/pyproject.toml"
    assert manifest.exists(), "缺少独立诊所服务"
    assert tomllib.loads(manifest.read_text(encoding="utf8"))["project"]["name"] == "clinic-bff"
    from clinic_bff.config import transaction
    with transaction() as conn:
        tables = conn.execute("""
            SELECT tablename, rowsecurity FROM pg_tables
            WHERE schemaname='public' AND left(tablename,7)='clinic_'
        """).fetchall()
        assert len(tables) >= 7
        assert all(row["rowsecurity"] for row in tables)
        assert not conn.execute(
            "SELECT has_table_privilege(current_user,'patient_master_index','SELECT') AS allowed"
        ).fetchone()["allowed"]
        assert not conn.execute(
            "SELECT has_table_privilege(current_user,'clinic_platform_audit_log','UPDATE') AS allowed"
        ).fetchone()["allowed"]
