from uuid import uuid4
import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def patient_client(monkeypatch):
    from clinic_bff.config import settings
    from clinic_bff.main import app
    cfg = settings()
    assert cfg.app_env != "production"
    monkeypatch.setattr(cfg, "clinic_sms_test_mode", True)
    monkeypatch.setattr(cfg, "clinic_patient_demo_login", False)
    monkeypatch.setattr(cfg, "clinic_tenant_id", "CLINIC_QA_" + uuid4().hex)
    # 试点 HIS 快照按租户绑定。功能用例自行提供当前测试租户的快照。
    monkeypatch.setattr(cfg, "clinic_pilot_his_db_path", None)
    return TestClient(app, base_url=cfg.clinic_origin, headers={"Origin": cfg.clinic_origin})
