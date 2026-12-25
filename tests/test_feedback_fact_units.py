"""在隔离库复现患者混合自述误隔离、误去重，检查实际事件和不可变证据。"""

import os
from decimal import Decimal
from uuid import uuid4

import pytest

from dental_hub.config import get_settings
from dental_hub.db import tenant_connection
from dental_hub.pipelines.agentic_cleaner import (
    AgenticCleaningOutcome,
    AgenticExtractionResult,
    BiTemporalJudgement,
)
from dental_hub.pipelines.cleaning_decisions import profile_excerpt, quality_summary
from dental_hub.pipelines.feedback_cleaner import AgentFeedbackPayload, FeedbackMessage, process_agent_feedback

pytestmark = pytest.mark.integration
AUDIT = [
    "我左下36号牙咬合疼痛两天了，请分别查阅诊所知识库和现行价目表，告诉我根管治疗是什么，以及洗牙多少钱？",
    "我左下36号牙最近两天咬东西疼，以前补过牙，但是还没有拔牙，下周可能要去检查48号牙。",
    "我36号牙之前补过，现在咬东西有点疼，但是还没拔牙。我想了解根管治疗，另外洗牙多少钱？",
]


class OfflineJudge:
    """模拟不可靠的外部模型。咨询被赋予治疗码，连续消息可能被误判为重复。"""

    def clean_record(self, *, clean_text, **kwargs):
        verdict = "ACCEPT_NEW"
        if "根管" in clean_text or "完好" in clean_text:
            verdict = "CONFLICT_PENDING"
        elif "最近" in clean_text or "出血" in clean_text:
            verdict = "DUPLICATE_NOOP"
        return AgenticCleaningOutcome(
            extraction=AgenticExtractionResult(
                decision="ADD",
                decision_reason="自述记录",
                anatomical_sites=[s for s in ("36", "48", "27") if s in clean_text] or ["00"],
                procedure_codes=["PROC_ROOT_CANAL"] if "根管" in clean_text else [],
                evidence_quote=clean_text,
            ),
            judgement=BiTemporalJudgement(verdict=verdict, adjusted_confidence=0.9, reasoning="离线复现"),
            char_start=0,
            char_end=len(clean_text),
            extractor_model="offline",
        )


@pytest.fixture
def patient(request):
    assert os.environ["DENTAL_ISOLATED_DB"].startswith("auditqa_")
    tenant, branch, pid = get_settings().default_tenant_id, uuid4().hex, str(uuid4())
    with tenant_connection(tenant) as conn, conn.transaction(force_rollback=True):
        conn.execute("""INSERT INTO patient_master_index(patient_uuid,tenant_id,primary_branch_id,external_id_hash)
                        VALUES (%s,%s,%s,%s)""", (pid, tenant, branch, pid))
        conn.execute("""INSERT INTO clinical_anatomical_events
            (tenant_id,branch_id,patient_uuid,encounter_id,encounter_date,anatomical_site,event_type,
             standard_code,raw_description,source_system,source_record_id,content_hash,confidence_score,
             verification_status,verified_by_doctor)
            VALUES (%s,%s,%s,'baseline','2026-01-01','36','DIAGNOSIS','DX_IMPLANT','36号牙种植体',
                    'QA',%s,repeat('a',64),1,'VERIFIED',true)""", (tenant, branch, pid, pid))

        def send(text, key=None):
            msg = FeedbackMessage(message_id=key or str(uuid4()), speaker="PATIENT", text=text)
            batch = AgentFeedbackPayload(tenant_id=tenant, branch_id=branch, patient_uuid=pid,
                                         messages=[msg], interaction_date="2026-12-22")
            live = request.node.get_closest_marker("live") is not None
            result = process_agent_feedback(batch, connection=conn, engine=None if live else OfflineJudge())
            if live and result["events_created_count"]:
                models = [d["extractor_model"] for d in result["agentic_decisions"]]
                assert any(m and ("gpt-" in m.lower() or "qwen" in m.lower()) for m in models), models
                request.node.user_properties.append((key, str([
                    (d["fact_kind"], d["sites"], d["effective_verdict"], d["extractor_model"])
                    for d in result["agentic_decisions"]
                ])))
            return result["events_created_count"]

        yield conn, tenant, branch, pid, send


def _facts(conn, pid, key, original):
    [row] = conn.execute("""SELECT r.desensitized_payload FROM cleaning_decisions d
        JOIN raw_ingestion_records r ON r.raw_id=d.raw_id
        WHERE d.patient_uuid=%s AND d.source_key=%s""", (pid, key)).fetchall()
    raw = row["desensitized_payload"]
    assert raw["cleaned_text"] == original
    facts = raw["fact_decisions"]
    for fact in facts:
        assert original[fact["char_start"]:fact["char_end"]] == fact["evidence_quote"]
        assert fact["evidence_quote"] and fact["reason"]
    return facts


@pytest.mark.parametrize("mode", ["offline", pytest.param("online", marks=pytest.mark.live)])
def test_audit_three_messages_keep_symptom_history_and_nonclinical_intents(patient, mode):
    conn, tenant, branch, pid, send = patient
    assert send(AUDIT[0], "first") == 1
    assert send(AUDIT[0], "first") == 0
    first = _facts(conn, pid, "first", AUDIT[0])
    assert first[0]["outcome"] == "PATIENT_REPORTED"
    assert first[0]["evidence_quote"] == "我左下36号牙咬合疼痛两天了"
    assert all(f["kind"] == "QUESTION" and f["outcome"] == "IGNORED" for f in first[1:])
    assert any("根管" in f["evidence_quote"] for f in first[1:])
    assert send(AUDIT[1], "second") == 1
    second = _facts(conn, pid, "second", AUDIT[1])
    assert [f["kind"] for f in second] == ["SYMPTOM", "HISTORY", "NEGATION", "PLAN"]
    assert second[0]["outcome"] == "DEDUPLICATED" and second[0]["duplicate_of"]
    assert second[1]["sites"] == ["36"] and second[3]["sites"] == ["48"]
    assert [f["outcome"] for f in second[2:]] == ["IGNORED", "IGNORED"]
    send(AUDIT[2], "third")
    third = _facts(conn, pid, "third", AUDIT[2])
    assert third[0]["kind"] == "HISTORY" and third[0]["outcome"] == "DEDUPLICATED"
    assert third[1]["kind"] == "SYMPTOM" and third[1]["sites"] == ["36"]
    assert {f["kind"] for f in third[2:]} == {"NEGATION", "QUESTION"}
    rows = conn.execute("""SELECT event_type, anatomical_site, verification_status, standard_code,
                           verified_by_doctor, confidence_score, raw_description
                           FROM clinical_anatomical_events WHERE patient_uuid=%s""", (pid,)).fetchall()
    assert all(e["anatomical_site"] == "36" for e in rows)
    [verified] = [e for e in rows if e["verification_status"] == "VERIFIED"]
    assert verified["standard_code"] == "DX_IMPLANT" and verified["verified_by_doctor"]
    for event in rows:
        if event != verified:
            assert event["event_type"] == "PATIENT_REPORTED" and event["confidence_score"] <= Decimal("0.60")
            assert "根管" not in event["raw_description"] and event["standard_code"] != "PROC_ROOT_CANAL"
    assert quality_summary(conn, tenant, branch)["inputs"] == 3


def test_same_site_conflict_preserves_new_symptom_and_offsets(patient):
    conn, tenant, branch, pid, send = patient
    text = "🦷我36号牙其实完好，但是现在牙龈出血。"
    assert send(text, "mixed") == 2
    assert send(text, "mixed") == 0
    facts = _facts(conn, pid, "mixed", text)
    assert [f["outcome"] for f in facts] == ["CONFLICT_ISOLATED", "PATIENT_REPORTED"]
    rows = conn.execute("""SELECT e.verification_status,e.anatomical_site,l.evidence_quote,l.char_start,l.char_end
                        FROM clinical_anatomical_events e JOIN data_lineage_links l ON l.target_record_id=e.event_id
                        JOIN cleaning_decisions d ON d.raw_id=l.raw_id AND d.patient_uuid=e.patient_uuid
                        WHERE d.patient_uuid=%s ORDER BY l.char_start""", (pid,)).fetchall()
    assert [e["verification_status"] for e in rows] == ["CONFLICT_PENDING", "PENDING_REVIEW"]
    for ev in rows:
        assert ev["anatomical_site"] == "36"
        assert text[ev["char_start"]:ev["char_end"]] == ev["evidence_quote"]
    assert "出血" in profile_excerpt(conn, tenant, branch, pid)["evidence_quote"]
    summary = quality_summary(conn, tenant, branch)
    assert summary["covered"] == summary["facts"] == 2


def test_paraphrase_preserves_new_information_and_new_tooth(patient):
    conn, _, _, pid, send = patient
    assert send("我36号牙咬东西疼") == 1
    assert send("36号牙咬合痛") == 0
    assert send("我36号牙咬合痛，牙龈还出血，27号牙也疼", "more") == 2
    facts = _facts(conn, pid, "more", "我36号牙咬合痛，牙龈还出血，27号牙也疼")
    assert [f["outcome"] for f in facts] == ["DEDUPLICATED", "PATIENT_REPORTED", "PATIENT_REPORTED"]
    assert [f["sites"] for f in facts] == [["36"], ["36"], ["27"]]


def test_same_text_new_source_preserves_duplicate_evidence(patient):
    conn, _, _, pid, send = patient
    text = "27号牙咬合痛"
    assert send(text, "one") == 1
    assert send(text, "two") == 0
    [fact] = _facts(conn, pid, "two", text)
    assert fact["outcome"] == "DEDUPLICATED" and fact["duplicate_of"]


def test_preview_shares_fact_policy_without_writes(patient, monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace
    from fastapi import Response
    from dental_hub.mcp_server import diagnostics_api as api

    conn, tenant, branch, pid, _ = patient
    ctx = SimpleNamespace(tenant_id=tenant, branch_id=branch)
    monkeypatch.setattr(api, "_resolve_diagnostics_admin", lambda **kw: (ctx, None))
    monkeypatch.setattr(api, "_validate_synthetic_patient_in_scope", lambda **kw: (pid, "QA"))
    monkeypatch.setattr(api, "admin_connection", lambda: nullcontext(conn))
    monkeypatch.setattr(api, "get_agentic_cleaning_engine", OfflineJudge)
    req = api.DiagnosticCleaningPreviewRequest(patient_uuid=pid, raw_text=AUDIT[0])
    result = api.diagnostics_cleaning_preview(req, Response())
    assert not result["written_to_archive"]
    assert result["effective_verdict"] == "ACCEPT_NEW" and result["procedure_codes"] == []
    assert [f["outcome"] for f in result["fact_decisions"]] == ["PATIENT_REPORTED"] + ["IGNORED"] * 3
    assert conn.execute("SELECT count(*) n FROM clinical_anatomical_events WHERE patient_uuid=%s", (pid,)).fetchone()["n"] == 1
    assert not conn.execute("SELECT 1 FROM cleaning_decisions WHERE patient_uuid=%s", (pid,)).fetchone()


def test_repeated_quote_uses_source_coordinates_not_first_occurrence(patient):
    conn, _, _, pid, send = patient
    text = "  🦷36号牙补过，咬东西痛；27号牙补过，咬东西痛。 "
    assert send(text, "offsets") == 4
    facts = _facts(conn, pid, "offsets", text)
    assert [f["sites"] for f in facts] == [["36"], ["36"], ["27"], ["27"]]
    spans = conn.execute("""SELECT e.anatomical_site,l.char_start FROM clinical_anatomical_events e
                            JOIN data_lineage_links l ON l.target_record_id=e.event_id
                            WHERE e.patient_uuid=%s AND l.evidence_quote='咬东西痛'
                            ORDER BY l.char_start""", (pid,)).fetchall()
    assert [(s["anatomical_site"], s["char_start"]) for s in spans] == [
        ("36", text.index("咬东西痛")), ("27", text.rindex("咬东西痛")),
    ]
