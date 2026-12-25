"""01 全栈审计的独立回归。"""
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]


def test_one_backend_per_web_entry():
    for directory in ("frontend", "clinic_frontend"):
        assert "PREVIEW_URL" not in (ROOT/directory/"vite.config.ts").read_text("utf8")


def test_migration_inventory(tmp_path):
    from scripts.apply_schema_migrations import migrations
    (tmp_path/"03_verify_security.sql").touch()
    (tmp_path/"04_empty.sql").mkdir()
    (tmp_path/"12_last.sql").touch()
    (tmp_path/"02_first.sql").touch()
    assert [p.name for p in migrations(tmp_path)] == ["02_first.sql", "12_last.sql"]
    (tmp_path/"02_again.sql").touch()
    with pytest.raises(ValueError):
        migrations(tmp_path)


def test_legacy_routes_removed():
    from dental_hub.mcp_server.app import app
    assert not any(p.startswith("/mcp/tools") for p in app.openapi()["paths"])


def test_patient_output_removes_citations():
    from clinic_bff.consult.patient_chat_api import patient_reply
    assert patient_reply("说明【依据：SOP-A | chunk:789 | raw:abc】") == "说明"
    assert patient_reply("内容［依据：来源］") == "内容"


def test_signed_summary_must_match_exam():
    from clinic_bff.encounters.encounter_api import summary_conflicts
    assert summary_conflicts("47牙体完好无龋坏，36缺牙", "47(缺牙（空槽）)")
    assert summary_conflicts("36缺牙", "22缺牙")
    assert not summary_conflicts("36缺牙，26龋坏", "36缺牙，26龋坏")
    assert not summary_conflicts("36缺牙", "治疗费用为￥120，请核对账单")


def test_3d_components_shared():
    assert not list((ROOT/"clinic_frontend/src/components/dental3d").glob("*.tsx"))
    assert not (ROOT/"clinic_frontend/public/models/dental_arch_core.glb").exists()

@pytest.mark.rust_parity
def test_parity_for_2500_numeric_contexts():
    import dental_core
    from dental_hub.pipelines.evidence import matches, python_matches, evidence_spans, local_description
    from dental_hub.edge_privacy.deidentifier import desensitize_free_text
    from dental_hub.knowledge.normalizer import get_contraindication_checker
    checker = get_contraindication_checker()
    assert dental_core.engine_manifest()["engine"] == "rust_core"
    for n in range(2500):
        site = str(10 * (1 + n % 4) + 1 + n % 8)
        text = f"🦷牙位 {site}，￥{n}，1380000{n:04d}，36、48，26补牙，16全瓷冠，36 种植体，12岁，18:30"
        assert matches(text) == python_matches(text)
        safe = desensitize_free_text(text).cleaned_text
        assert f"1380000{n:04d}" not in safe
        assert matches(safe) == python_matches(safe)
        assert any(hit.rule_id == "CONTRA_PENICILLIN_ALLERGY" for hit in checker.check_response("青霉素过敏，" + safe, "口服阿莫西林"))
        assert [text[a:b] for a, b in matches(text)] == [site, "36", "48", "26", "16", "36"]
    assert evidence_spans("🦷36缺牙")[0] == {"start": 2, "end": 4, "kind": "tooth"}
    assert local_description("26充填，36缺牙，48阻生", "36") == "36缺牙"


@pytest.mark.integration
def test_released_twin_three_views():
    from dental_hub.db import admin_connection
    from dental_hub.mcp_server.dental_twin import build_patient_dental_twin,build_patient_facing_dental_twin
    with admin_connection() as conn:
        row=conn.execute("""SELECT tenant_id,branch_id,patient_uuid FROM patient_dental_3d_snapshots
              WHERE status='RELEASED_TO_PATIENT' AND captured_by_staff_id='IMAGING_AI_AGENT'
              ORDER BY released_at DESC LIMIT 1""").fetchone()
        assert row
        row["patient_uuid"]=str(row["patient_uuid"])
        def mapping(result):
            return {t["fdi"]:t["condition"] for t in result["teeth"]}
        patient=mapping(build_patient_facing_dental_twin(conn,**row))
        assert len(patient)==32
        for role in ("ADMIN","DOCTOR"):
            assert mapping(build_patient_dental_twin(conn,viewer_role=role,**row))==patient


@pytest.mark.integration
def test_unified_search():
    from fastapi.testclient import TestClient
    from dental_hub.mcp_server.app import app
    result=TestClient(app).get("/governance/search",params={"q":"种植"},headers={"X-Operator-Id":"QA_SEARCH","X-Operator-Role":"ADMIN"})
    assert result.status_code==200
    assert result.json()["knowledge"] and result.json()["hint"]

@pytest.mark.integration
def test_mcp_auth_and_per_message_quota():
    from dental_hub.mcp_server.app import app
    from dental_hub.mcp_server.auth_and_quota import get_auth_registry
    from dental_hub.config import get_settings
    from fastapi.testclient import TestClient
    from uuid import uuid4
    c=TestClient(app)
    cfg=get_settings()
    message={"jsonrpc":"2.0","method":"ping","id":1}
    assert c.post("/mcp",json=message).status_code==401
    assert c.post("/mcp",json=message,headers={"X-Operator-Id":"anonymous","X-Operator-Role":"ADMIN"}).status_code==401
    registry=get_auth_registry()
    app_id="TEST_QUOTA_"+uuid4().hex[:10]
    account=registry.register_app(app_id=app_id,app_name="计费测试",tenant_id=cfg.default_tenant_id,
        branch_id=cfg.default_branch_id,allowed_roles=["FRONT_DESK"],rate_limit_per_minute=2)
    try:
        hdrs = {
            "X-API-Key": account["api_key"],
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": "2026-07-28",
            "Mcp-Method": "ping",
        }
        modern_ping = lambda idx: {
            "jsonrpc": "2.0",
            "method": "ping",
            "id": idx,
            "params": {
                "_meta": {
                    "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                    "io.modelcontextprotocol/clientCapabilities": {},
                }
            },
        }
        assert c.post("/mcp", headers=hdrs, json=modern_ping(1)).status_code == 200
        assert c.post("/mcp", headers=hdrs, json=modern_ping(2)).status_code == 200
        r3 = c.post("/mcp", headers=hdrs, json=modern_ping(3))
        assert r3.status_code == 429
        assert "Retry-After" in r3.headers
    finally:
        registry.delete_app(app_id)

 
@pytest.mark.integration
def test_other_branch_cannot_create_clinical_fact():
    from uuid import uuid4
    from dental_hub.db import admin_connection
    from dental_hub.pipelines import feedback_cleaner as fc
    with admin_connection() as conn, conn.transaction(force_rollback=True):
        row=conn.execute("SELECT tenant_id,patient_uuid FROM patient_master_index WHERE is_synthetic AND NOT is_deleted AND primary_branch_id IS NOT NULL LIMIT 1").fetchone()
        branch="QA_"+uuid4().hex
        payload=fc.AgentFeedbackPayload(tenant_id=row["tenant_id"],branch_id=branch,patient_uuid=str(row["patient_uuid"]),
            messages=[fc.FeedbackMessage(speaker="PATIENT",text="36牙咬合痛")])
        fc.process_agent_feedback(payload,connection=conn,engine=object())
        stats=fc.quality_summary(conn,row["tenant_id"],branch)
        assert stats["isolated"]==1 and stats["facts"]==0
