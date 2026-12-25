"""全部测试在收集时分类。破坏性场景需在独立副本中单独选择。"""
import os, re
import pytest
from psycopg.conninfo import conninfo_to_dict

def pytest_collection_modifyitems(items):
    db = os.getenv("DENTAL_ISOLATED_DB","")
    isolated = bool(re.fullmatch(r"auditqa_[0-9a-f]{12}", db) and db == os.getenv("POSTGRES_DB")
                    and db == conninfo_to_dict(os.getenv("CLINIC_DB_DSN","")).get("dbname"))
    for item in items:
        if item.get_closest_marker("live"):
            if os.getenv("RUN_LIVE") != "1":
                item.add_marker(pytest.mark.skip(reason="外部模型联调未启用"))
        if item.get_closest_marker("destructive"):
            if not isolated or os.getenv("RUN_DESTRUCTIVE") != "1":
                item.add_marker(pytest.mark.skip(reason="必须显式启用独立临时库破坏性测试"))
        if not any(item.get_closest_marker(tag) for tag in ("integration","unit","live","destructive","rust_parity")):
            item.add_marker(pytest.mark.unit if item.path.stem in {"test_audit_01","test_agent_eval_catalog","test_agent_session_continuity"} else pytest.mark.integration)

@pytest.fixture
def recorded_extraction(monkeypatch):
    """回放固定的抽取结果，仅替代模型推理。证据校验、去重、仲裁、写库与读取仍执行原实现。"""
    from dental_hub.pipelines.agentic_cleaner import AgenticCleaningEngine,AgenticCleaningOutcome,AgenticExtractionResult, ExtractedAlert
    def recorded(self, *, clean_text, **kwargs):
        alerts=[]
        if "怀孕8周" in clean_text:
            alerts.append(ExtractedAlert(code="PREGNANCY_PENDING_VERIFY",substance="妊娠",note="怀孕8周",evidence_quote="怀孕8周"))
        if "头孢" in clean_text:
            alerts.append(ExtractedAlert(code="ALLERGY_PENDING_VERIFY",substance="头孢菌素",note="服用头孢后起红疹",evidence_quote="头孢"))
        site="38" if "智齿" in clean_text else "48" if "48" in clean_text else "36" if "左下6" in clean_text else "00"
        ext=AgenticExtractionResult(decision="NOOP" if clean_text in ("好的谢谢！","收到","拜拜") else "ADD",
              decision_reason="离线样本回放",anatomical_sites=[site],clinical_alerts=alerts,
              evidence_quote=clean_text,clinical_summary=clean_text,confidence=.95)
        return AgenticCleaningOutcome(extraction=ext,char_start=0,char_end=len(clean_text),extractor_model="offline-fixture")
    monkeypatch.setattr(AgenticCleaningEngine,"clean_record",recorded)

@pytest.fixture
def mcp_key():
    """只在测试期持有短期应用身份。"""
    from uuid import uuid4
    from dental_hub.mcp_server.auth_and_quota import get_auth_registry
    from dental_hub.config import get_settings
    cfg=get_settings()
    registry=get_auth_registry()
    app_id="TEST_RPC_"+uuid4().hex[:12]
    auth=registry.register_app(app_id=app_id,app_name="隔离协议回归",
        tenant_id=cfg.default_tenant_id,branch_id=cfg.default_branch_id,
        allowed_roles=["DOCTOR","FRONT_DESK"])
    try:
        yield auth["api_key"]
    finally:
        registry.delete_app(app_id)
