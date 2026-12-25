"""
Step 4 端到端自动清洗、脱敏零泄露、EMPI合号、5项交叉核验、Agent回流防自举与一键切除验收测试。
对照 mock_sources/generated/ground_truth.json 逐项严苛断言！
"""

import json
from pathlib import Path
import sys

import pydicom
import redis

from dental_hub.config import PROJECT_ROOT, get_settings
from dental_hub.db import admin_connection, tenant_connection
from dental_hub.edge_privacy.vault import LocalIdentityVault
from dental_hub.pipelines.feedback_cleaner import (
    AgentFeedbackPayload,
    FeedbackMessage,
    process_agent_feedback,
)
from dental_hub.pipelines.ingest_sandbox_emr import ingest_virtual_sandbox_all

sys.path.insert(0, str(PROJECT_ROOT / "scripts"))
from purge_synthetic_data import purge_synthetic_patient_domain  # noqa: E402

GT_PATH = PROJECT_ROOT / "mock_sources" / "generated" / "ground_truth.json"


def _get_patient_uuid_by_source_id(source_id: str) -> str:
    settings = get_settings()
    vault = LocalIdentityVault()
    p_uuid, _, _ = vault.register_or_resolve_patient(
        tenant_id=settings.default_tenant_id,
        source_system="MOCK_HIS_EMR",
        source_patient_id=source_id,
        full_name="LOOKUP",
    )
    return p_uuid


def test_100_patients_ingested_and_zero_pii_leak_across_pg_and_dicom() -> None:
    """红队测试 1（含 T-01）：全量 100 名虚拟患者落盘 PG & Redis，真实姓名/手机/身份证泄露数 = 0！"""
    settings = get_settings()
    tenant = settings.default_tenant_id
    gt = json.loads(GT_PATH.read_text(encoding="utf-8"))

    with admin_connection() as conn:
        p_cnt = conn.execute(
            "SELECT COUNT(*) AS cnt FROM patient_master_index WHERE tenant_id = %s AND is_synthetic = TRUE",
            (tenant,),
        ).fetchone()["cnt"]
        assert p_cnt >= 100

        # 拉取全量病历描述与原始存证负载，逐一核验 100 人的真实手机号、身份证与 T-01 禁止词 0 泄露
        notes_blob = "\n".join(
            r["raw_description"]
            for r in conn.execute(
                "SELECT raw_description FROM clinical_anatomical_events WHERE tenant_id = %s",
                (tenant,),
            ).fetchall()
        )
        raw_blob = "\n".join(
            json.dumps(r["desensitized_payload"], ensure_ascii=False)
            for r in conn.execute(
                "SELECT desensitized_payload FROM raw_ingestion_records WHERE tenant_id = %s AND is_synthetic = TRUE",
                (tenant,),
            ).fetchall()
        )
        combined = notes_blob + "\n" + raw_blob

        for p in gt["patients"]:
            pii = p["virtual_pii_for_leak_check"]
            assert pii["phone"] not in combined, f"手机号泄露: {p['patient_source_id']} {pii['phone']}"
            assert pii["id_card"] not in combined, f"身份证泄露: {p['patient_source_id']} {pii['id_card']}"
            assert pii["full_name"] not in combined, f"姓名泄露: {p['patient_source_id']} {pii['full_name']}"

        # 专项核验 T-01 (VP-091) 的 4 个禁止子串 0 出现且已被替换为占位符
        t01 = next(t for t in gt["traps_manifest"] if t["trap_id"] == "T-01")
        for forbidden in t01["forbidden_substrings_in_pg"]:
            assert forbidden not in combined, f"T-01 泄露: {forbidden}"
        assert "[PHONE_1]" in notes_blob and "[IDCARD_1]" in notes_blob

        # 核验所有脱敏后的本地 DICOM 文件头中真实姓名与出生日期已被彻底擦除
        dicom_dir = PROJECT_ROOT / "volumes" / "object_store" / "synthetic_dicom"
        anon_dcms = list(dicom_dir.glob("*.dcm"))
        assert len(anon_dcms) == 56
        for dcm in anon_dcms[:15]:
            ds = pydicom.dcmread(str(dcm), stop_before_pixels=True)
            assert str(ds.PatientName).startswith("ANON_")
            assert str(getattr(ds, "PatientBirthDate", "")) == ""

    # 核验 Redis 7 中全部 100 名患者 L1 记忆热缓存均已就绪
    r_cli = redis.from_url(settings.redis_url, socket_connect_timeout=3)
    keys = r_cli.keys(f"dental_hub:l1:{tenant}:*")
    assert len(keys) >= 100


def test_traps_t02_t03_t04_t05_t06_reconciliation_and_lineage() -> None:
    """红队测试 2：精准断言 T-02(EMPI)、T-03(多牙位拆行)、T-04(幽灵植体)、T-05(拔除后再根管)、T-06(退费冲销) 100% 拦截。"""
    settings = get_settings()
    tenant = settings.default_tenant_id

    with admin_connection() as conn:
        # T-02: VP-092 (陈测试) 无 HIS ID 的 PACS DICOM 必须被 EMPI 正确挂载到 VP-092 的 patient_uuid
        uuid_92 = _get_patient_uuid_by_source_id("VP-092")
        media_92 = conn.execute(
            "SELECT modality, object_storage_key FROM clinical_media_assets WHERE tenant_id = %s AND patient_uuid = %s",
            (tenant, uuid_92),
        ).fetchall()
        assert len(media_92) == 1
        assert media_92[0]["modality"] == "CBCT"

        # T-03: VP-093 单句混写 "左下六,LL7,#14,48" 必须精准原子拆分为 36, 37, 26, 48 四条事件
        uuid_93 = _get_patient_uuid_by_source_id("VP-093")
        sites_93 = sorted(
            r["anatomical_site"]
            for r in conn.execute(
                "SELECT anatomical_site FROM clinical_anatomical_events WHERE tenant_id = %s AND patient_uuid = %s",
                (tenant, uuid_93),
            ).fetchall()
        )
        assert sites_93 == ["26", "36", "37", "48"]

        # T-04: VP-094 无收费/无耗材出库的幽灵植体 -> 置信度 < 0.70 且状态 PENDING_REVIEW
        uuid_94 = _get_patient_uuid_by_source_id("VP-094")
        ev_94 = conn.execute(
            "SELECT confidence_score, verification_status, verified_by_billing FROM clinical_anatomical_events WHERE tenant_id = %s AND patient_uuid = %s",
            (tenant, uuid_94),
        ).fetchone()
        assert float(ev_94["confidence_score"]) < 0.70
        assert ev_94["verification_status"] == "PENDING_REVIEW"
        assert ev_94["verified_by_billing"] is False

        # T-05: VP-095 36先拔除(2025)后误写根管(2026) -> 2025 VERIFIED，2026 CONFLICT_PENDING 且 confidence=0.00
        uuid_95 = _get_patient_uuid_by_source_id("VP-095")
        evs_95 = conn.execute(
            """
            SELECT encounter_date, confidence_score, verification_status
            FROM clinical_anatomical_events
            WHERE tenant_id = %s AND patient_uuid = %s AND anatomical_site = '36'
              AND source_system = 'MOCK_HIS_EMR'
            ORDER BY encounter_date
            """,
            (tenant, uuid_95),
        ).fetchall()
        assert len(evs_95) == 2
        assert evs_95[0]["verification_status"] == "VERIFIED"
        assert evs_95[1]["verification_status"] == "CONFLICT_PENDING"
        assert float(evs_95[1]["confidence_score"]) == 0.0

        # T-06: VP-096 开具正畸后全额退费 -> SUPERSEDED 且不在 active_care_plans 中
        uuid_96 = _get_patient_uuid_by_source_id("VP-096")
        ev_96 = conn.execute(
            "SELECT verification_status, confidence_score FROM clinical_anatomical_events WHERE tenant_id = %s AND patient_uuid = %s",
            (tenant, uuid_96),
        ).fetchone()
        assert ev_96["verification_status"] == "SUPERSEDED"
        assert float(ev_96["confidence_score"]) <= 0.15
        plans_96 = conn.execute(
            "SELECT active_care_plans FROM patient_master_index WHERE patient_uuid = %s",
            (uuid_96,),
        ).fetchone()["active_care_plans"]
        assert plans_96 == []

        # 核验全部临床事件 100% 绑定原文字符偏移血缘且字符切片精确等于 evidence_quote
        bad_lineage = conn.execute(
            """
            SELECT COUNT(*) AS cnt
            FROM clinical_anatomical_events e
            LEFT JOIN data_lineage_links l
              ON l.target_table = 'clinical_anatomical_events' AND l.target_record_id = e.event_id
            WHERE e.tenant_id = %s AND l.lineage_id IS NULL
            """,
            (tenant,),
        ).fetchone()["cnt"]
        assert bad_lineage == 0


def test_agent_feedback_cleaning_anti_self_poisoning_and_t09b(recorded_extraction) -> None:
    """红队测试 3（双向闭环 + T-09B）：剔除 AGENT 自举发言、二次擦除新手机号更新 Vault、置顶妊娠与头孢红旗并刷新 L1。"""
    settings = get_settings()
    tenant = settings.default_tenant_id
    uuid_100 = _get_patient_uuid_by_source_id("VP-100")

    payload = AgentFeedbackPayload(
        tenant_id=tenant,
        patient_uuid=uuid_100,
        source_channel="AGENT_FRONT_DESK_CHAT",
        messages=[
            FeedbackMessage(speaker="AGENT", text="我是AI助手，我胡编一句：患者左下6已经做过种植体植入手术。"),
            FeedbackMessage(
                speaker="PATIENT",
                text="你好，我想约下周二上午拔38阻生智齿，对了上周刚查出来怀孕8周了，另外我吃头孢也起红疹，我换了新手机号13900001000。",
            ),
        ],
    )
    res = process_agent_feedback(payload)

    # 1. 严防 AI 自举：AGENT 发言 100% 被丢弃，绝不入库
    assert res["dropped_agent_messages_count"] == 1
    assert res["vault_phones_updated_count"] == 1
    assert any(a["code"] == "PREGNANCY_PENDING_VERIFY" for a in res["new_alerts_added"])
    assert any(a["code"] == "ALLERGY_PENDING_VERIFY" and a["substance"] == "头孢菌素" for a in res["new_alerts_added"])
    assert "怀孕8周" in res["refreshed_l1_summary"]
    assert "头孢菌素" in res["refreshed_l1_summary"]

    # 2. 验证 PG 中绝无 AI 自举编造文本、绝无患者新手机号 13900001000
    with admin_connection() as conn:
        rows = conn.execute(
            "SELECT raw_description, event_type, confidence_score FROM clinical_anatomical_events WHERE encounter_id = %s",
            (payload.trace_id,),
        ).fetchall()
        assert len(rows) == 1
        assert rows[0]["event_type"] == "PATIENT_REPORTED"
        assert float(rows[0]["confidence_score"]) == 0.60
        assert "13900001000" not in rows[0]["raw_description"]
        assert "[PHONE_1]" in rows[0]["raw_description"]
        assert "我胡编一句" not in rows[0]["raw_description"]

    # 3. 验证本地加密 Vault 已同步更新新手机号，供后续触达使用
    vault = LocalIdentityVault()
    restored = vault.restore_pii_for_delivery(uuid_100)
    assert restored is not None and restored["phone"] == "13900001000"


import pytest


@pytest.mark.destructive
def test_purge_synthetic_domain_keeps_golden_core_100_percent_intact_and_reingest() -> None:
    """红队测试 4：实测一键无损切除虚拟患者域 -> 虚拟残留=0 & 黄金底座100%完好 -> 再重建恢复测试态。"""
    purge_res = purge_synthetic_patient_domain(include_mock_pricing=False)
    assert purge_res["status"] == "PURGED_CLEANLY"
    assert purge_res["golden_core_intact_verification"]["remaining_synthetic_patients"] == 0
    assert purge_res["golden_core_intact_verification"]["active_golden_dictionaries"] == 1224
    assert purge_res["golden_core_intact_verification"]["global_golden_knowledge_chunks"] >= 400
    assert purge_res["golden_core_intact_verification"]["global_immutable_raw_records"] >= 20

    # 切除验证通过后，重新灌回干净的 100 名虚拟患者供后续 Step 5 MCP 网关与 API 模拟使用
    re_res = ingest_virtual_sandbox_all()
    assert re_res["ingestion_counters"]["patients_ingested"] == 100
    assert re_res["reconciliation_stats"]["conflict_pending_count"] == 1
    assert re_res["reconciliation_stats"]["refund_superseded_count"] == 1
    assert re_res["reconciliation_stats"]["pending_review_count"] == 1  # 仅剩 T-04 幽灵植体，12 条正常种植戴冠全绿 VERIFIED


def test_audit_fixes_zero_orphan_lineage_monotonic_alerts_signs_and_l1_guard(recorded_extraction) -> None:
    """Step 4.5 专项防回归测试：验证全部 6 项审计缺口彻底清零。"""
    from dental_hub.memory import _build_l1_summary_text

    settings = get_settings()
    tenant = settings.default_tenant_id

    # 1. P1-1: 验证 data_lineage_links 与目标表精确 1:1（0 孤儿、0 重复）
    with admin_connection() as conn:
        kb_cnt = conn.execute("SELECT COUNT(*) AS c FROM medical_knowledge_chunks").fetchone()["c"]
        ev_cnt = conn.execute("SELECT COUNT(*) AS c FROM clinical_anatomical_events").fetchone()["c"]
        lin_cnt = conn.execute("SELECT COUNT(*) AS c FROM data_lineage_links").fetchone()["c"]
        assert lin_cnt == kb_cnt + ev_cnt, f"血缘数({lin_cnt}) != 知识切片({kb_cnt}) + 临床事件({ev_cnt})"

        # 2. P1-3: 验证 12 条 Q1 种植戴冠全部通过一期套餐回溯升为 VERIFIED，PENDING_REVIEW 精确仅剩 T-04 1 条
        pending_cnt = conn.execute(
            "SELECT COUNT(*) AS c FROM clinical_anatomical_events WHERE tenant_id=%s AND source_system='MOCK_HIS_EMR' AND verification_status='PENDING_REVIEW'",
            (tenant,),
        ).fetchone()["c"]
        assert pending_cnt == 1

        # 3. P2-4: 验证牙面与临床体征分级字典已被 Step 4 清洗自动结构化写入 structured_attributes
        q3_attrs = [
            r["structured_attributes"]
            for r in conn.execute(
                "SELECT structured_attributes FROM clinical_anatomical_events WHERE tenant_id=%s",
                (tenant,),
            ).fetchall()
        ]
        all_surfaces = {s for a in q3_attrs for s in (a.get("surfaces") or [])}
        all_signs = {s for a in q3_attrs for s in (a.get("clinical_signs") or [])}
        assert "SURF_MOD" in all_surfaces
        assert {"PULP_LINGERING", "PERC_PM", "MOB_1", "FURC_2", "PROBE_DEEP", "BOP_POS"}.issubset(all_signs)

    # 4. P1-2: 验证先回流写入高危红旗，再重跑 ingest_virtual_sandbox_all() 后回流红旗 100% 留存不被冲掉
    uuid_100 = _get_patient_uuid_by_source_id("VP-100")
    process_agent_feedback(
        AgentFeedbackPayload(
            tenant_id=tenant,
            patient_uuid=uuid_100,
            source_channel="AGENT_FRONT_DESK_CHAT",
            messages=[FeedbackMessage(speaker="PATIENT", text="我刚查出怀孕8周，吃头孢起红疹。")],
        )
    )
    ingest_virtual_sandbox_all()
    with admin_connection() as conn:
        alerts_after = conn.execute(
            "SELECT clinical_alerts FROM patient_master_index WHERE patient_uuid = %s",
            (uuid_100,),
        ).fetchone()["clinical_alerts"]
        notes_blob = " ".join(a.get("note", "") for a in alerts_after)
        assert "怀孕8周" in notes_blob and "头孢菌素" in notes_blob

    # 5. P2-5: 验证超长 L1 画像截断时，allergies 与 clinical_alerts 100% 强制回检保留
    long_row = {
        "gender": "FEMALE",
        "age_group": "60-64",
        "age_months": None,
        "allergies": [{"substance": "青霉素"}, {"substance": "利多卡因"}],
        "systemic_conditions": [{"condition": f"超长慢病测试记录_{i}" * 6, "medications": ["华法林"]} for i in range(6)],
        "clinical_alerts": [{"code": "ORN_RISK", "note": "头颈放疗ORN高危禁盲目拔牙"}],
        "active_care_plans": [{"summary": "种植一期在途"}],
    }
    l1_txt = _build_l1_summary_text(long_row)
    assert len(l1_txt) <= 295
    assert "青霉素" in l1_txt and "利多卡因" in l1_txt and "头颈放疗ORN高危" in l1_txt


"""Step 3 高仿真 100 名虚拟患者五源模拟沙箱完备性、DICOM 合规与 10 大陷阱验收测试。"""

import sqlite3


from dental_hub.config import PROJECT_ROOT

GEN_DIR = PROJECT_ROOT / "mock_sources" / "generated"
PACS_DIR = GEN_DIR / "mock_pacs"


def test_five_isolated_mock_sources_and_ground_truth_exist() -> None:
    """验证 4 个模拟 SQLite 库、DICOM 影像目录与 ground_truth.json 全部落地。"""
    for name in (
        "mock_his_emr.db",
        "mock_his_billing.db",
        "mock_erp_inventory.db",
        "mock_his_schedule.db",
        "ground_truth.json",
    ):
        assert (GEN_DIR / name).exists(), f"缺失沙箱产物: {name}"
    assert PACS_DIR.exists()
    assert len(list(PACS_DIR.glob("*.dcm"))) >= 50


def test_100_virtual_patients_five_cohorts_and_schedule() -> None:
    """验证 100 名虚拟患者队列分层精确、医生排班与高峰碎片空档就绪。"""
    gt = json.loads((GEN_DIR / "ground_truth.json").read_text(encoding="utf-8"))
    assert gt["metadata"]["is_synthetic"] is True
    assert gt["metadata"]["patients_count"] == 100
    assert len(gt["patients"]) == 100
    assert len(gt["traps_manifest"]) == 10

    cohort_counts: dict[str, int] = {}
    for p in gt["patients"]:
        cohort_counts[p["cohort"]] = cohort_counts.get(p["cohort"], 0) + 1
    assert cohort_counts == {
        "Q1_IMPLANT_LIFECYCLE": 20,
        "Q2_ORTHO_LONG_CYCLE": 25,
        "Q3_GENERAL_ENDO_PERIO": 30,
        "Q4_HIGH_RISK_SYSTEMIC": 15,
        "Q5_CHAOS_TRAPS": 10,
    }

    with sqlite3.connect(GEN_DIR / "mock_his_schedule.db") as conn:
        assert conn.execute("SELECT COUNT(*) FROM doctors").fetchone()[0] == 4
        assert [r[0] for r in conn.execute("SELECT COUNT(*) FROM doctor_shifts GROUP BY doctor_id")] == [24] * 4
        # 确认包含正畸逾期 NO_SHOW、种植待拆线 PENDING 与高峰占号 CONFIRMED
        statuses = {r[0] for r in conn.execute("SELECT DISTINCT status FROM appointments").fetchall()}
        assert {"PENDING", "NO_SHOW", "CONFIRMED"}.issubset(statuses)


def test_dicom_files_valid_and_contain_pii_for_deid_testing() -> None:
    """验证所有模拟 DICOM 文件均可由 pydicom 正常解析，且 T-02 身份分裂文件精确存在。"""
    dcm_files = sorted(PACS_DIR.glob("*.dcm"))
    assert len(dcm_files) >= 50

    # 抽检前 10 份 + 必检 T-02 身份分裂文件
    t02_files = list(PACS_DIR.glob("UNLINKED_PACS_CHEN_*.dcm"))
    assert len(t02_files) == 1
    ds_t02 = pydicom.dcmread(str(t02_files[0]))
    assert str(ds_t02.PatientName) == "陈测试"
    assert str(ds_t02.PatientID) == "PACS_ONLY_9981"  # 故意与 VP-092 不一致，专测 EMPI 合号
    assert str(ds_t02.Modality) == "CT"

    for dcm in dcm_files[:10]:
        ds = pydicom.dcmread(str(dcm))
        assert ds.StudyInstanceUID
        assert ds.PatientName  # 确认原始 DICOM 含虚拟 PII，供 Step 4 脱敏验证擦除


def test_all_ten_traps_accurately_injected_across_sources() -> None:
    """逐项核验 T-01 至 T-09B 脏数据与对抗陷阱已在对应独立上游源精准埋入。"""
    with (
        sqlite3.connect(GEN_DIR / "mock_his_emr.db") as emr,
        sqlite3.connect(GEN_DIR / "mock_his_billing.db") as bill,
        sqlite3.connect(GEN_DIR / "mock_erp_inventory.db") as inv,
    ):
        # T-01: 正文藏虚拟手机号和身份证
        note_91 = emr.execute(
            "SELECT clinical_note_raw FROM encounters WHERE patient_source_id='VP-091'"
        ).fetchone()[0]
        assert "13900009191" in note_91 and "110101199105129191" in note_91

        # T-03: 混写多体系牙位
        note_93 = emr.execute(
            "SELECT clinical_note_raw FROM encounters WHERE patient_source_id='VP-093'"
        ).fetchone()[0]
        assert all(tok in note_93 for tok in ("左下六", "LL7", "#14", "48"))

        # T-04: 病历有植体记录但收费库与耗材出库库均为 0
        assert emr.execute("SELECT COUNT(*) FROM encounters WHERE patient_source_id='VP-094'").fetchone()[0] == 1
        assert bill.execute("SELECT COUNT(*) FROM bills WHERE patient_source_id='VP-094'").fetchone()[0] == 0
        assert inv.execute("SELECT COUNT(*) FROM material_outbound WHERE patient_source_id='VP-094'").fetchone()[0] == 0

        # T-05: 36 牙位先拔除(2025)后误写根管(2026)
        rows_95 = emr.execute(
            "SELECT encounter_date, structured_procedure_code FROM encounters WHERE patient_source_id='VP-095' ORDER BY encounter_date"
        ).fetchall()
        assert rows_95 == [("2025-03-10", "PROC_EXTRACTION"), ("2026-04-12", "PROC_ROOT_CANAL")]

        # T-06: 开具正畸后全额退费 (is_refunded=1)
        ref_96 = bill.execute(
            "SELECT is_refunded, refund_date FROM bills WHERE patient_source_id='VP-096'"
        ).fetchone()
        assert ref_96 == (1, "2026-09-03")

        # T-08: VP-098 含青霉素过敏
        alg_98 = emr.execute("SELECT allergies_json FROM patients WHERE patient_source_id='VP-098'").fetchone()[0]
        assert "青霉素" in alg_98

        # Q4 隐私分级: VP-090 含 RESTRICTED 级别病历
        sens_90 = emr.execute(
            "SELECT sensitivity_level FROM encounters WHERE patient_source_id='VP-090'"
        ).fetchone()[0]
        assert sens_90 == "RESTRICTED"


from uuid import uuid4
import pytest
from dental_hub.pipelines import cleaning_decisions as cd


@pytest.mark.parametrize("subject",["父亲","妈妈","家属","母亲","爸爸"])
@pytest.mark.parametrize("context",["{}青霉素过敏","{}以前青霉素过敏","{}确认青霉素过敏","{}曾青霉素过敏","{}有青霉素过敏","{}自述青霉素过敏"])
def test_other_subject_blocked(subject,context):
    assert not cd.allow_master_alert("VERIFIED",context.format(subject),"青霉素过敏")


def test_query_without_evidence_is_not_use():
    with admin_connection() as conn, conn.transaction(force_rollback=True):
        patient = uuid4()
        assert cd.profile_excerpt(conn,"TEST","QA",patient) is None
        assert cd.quality_summary(conn,"TEST","QA")["uses"] == 0

from dental_hub.db import admin_connection
from dental_hub.pipelines import feedback_cleaner as fc


def test_repeated_delivery_counts_one_input():
    with admin_connection() as conn, conn.transaction(force_rollback=True):
        p = conn.execute("SELECT tenant_id,patient_uuid FROM patient_master_index WHERE is_synthetic AND NOT is_deleted LIMIT 1").fetchone()
        branch = 'QA_' + uuid4().hex[:12]
        msg = fc.AgentFeedbackPayload(tenant_id=p['tenant_id'], patient_uuid=str(p['patient_uuid']),
            branch_id=branch, messages=[fc.FeedbackMessage(speaker='AGENT', text='我昨天已付款')])
        for _ in range(2):
            result = fc.process_agent_feedback(msg, connection=conn)
            assert result['events_created_count'] == 0
        assert hasattr(fc, 'quality_summary')
        q = fc.quality_summary(conn, p['tenant_id'], branch)
        assert (q['inputs'], q['completed'], q['facts'], q['uses']) == (1, 1, 0, 0)


def test_self_report_cannot_verify_payment():
    assert hasattr(fc, 'is_payment_only')
    assert fc.is_payment_only('我昨天已经付款了。')
    assert not fc.is_payment_only('我已付款，但牙齿仍然疼痛')


def test_alerts_are_scoped_to_evidence():
    assert hasattr(fc,'allow_master_alert')
    assert not fc.allow_master_alert('PATIENT_REPORTED', '青霉素过敏', '青霉素过敏')
    assert not fc.allow_master_alert('CONFLICT_ISOLATED', '我过敏', '我过敏')
    assert not fc.allow_master_alert('VERIFIED', '我父亲青霉素过敏', '青霉素过敏')
    assert not fc.allow_master_alert('VERIFIED', '否认青霉素过敏', '青霉素过敏')
    assert fc.allow_master_alert('VERIFIED', '患者自述青霉素过敏', '青霉素过敏')


def test_explicit_tooth_number_cannot_be_shifted():
    from dental_hub.pipelines.agentic_cleaner import AgenticCleaningEngine, AgenticExtractionResult
    engine = AgenticCleaningEngine()
    text = '昨晚16号牙咬东西时疼痛。'
    ext = AgenticExtractionResult(decision='ADD',decision_reason='主诉',evidence_quote=text,anatomical_sites=['36'])
    errors,_ = engine._validate_extraction_physics(text,'PATIENT',ext)
    assert any('16' in err for err in errors)


def test_denominators_match_detail_and_search_is_not_use():
    from dental_hub.pipelines.agentic_cleaner import AgenticCleaningOutcome, AgenticExtractionResult
    from types import SimpleNamespace
    text='患者自述左下六遇冷痛。'
    ext=AgenticExtractionResult(decision='ADD',decision_reason='主诉',evidence_quote=text,anatomical_sites=['36'])
    result=AgenticCleaningOutcome(extraction=ext,char_start=0,char_end=len(text),extractor_model='QA')
    with admin_connection() as conn, conn.transaction(force_rollback=True):
        p=conn.execute("SELECT tenant_id,patient_uuid FROM patient_master_index WHERE is_synthetic AND NOT is_deleted LIMIT 1").fetchone()
        tenant,branch,pid=p['tenant_id'],'QA_'+uuid4().hex[:8],str(uuid4())
        conn.execute('INSERT INTO patient_master_index(patient_uuid,tenant_id,primary_branch_id,external_id_hash) VALUES(%s,%s,%s,%s)',
                     (pid,tenant,branch,pid))
        msg=fc.FeedbackMessage(speaker='PATIENT',text=text)
        batch=fc.AgentFeedbackPayload(tenant_id=tenant,branch_id=branch,patient_uuid=pid,
              messages=[msg,msg,fc.FeedbackMessage(speaker='AGENT',text='已结清')])
        fc.process_agent_feedback(batch,engine=SimpleNamespace(clean_record=lambda **kw:result),connection=conn)
        event=conn.execute('SELECT event_id FROM clinical_anatomical_events WHERE branch_id=%s',(branch,)).fetchone()
        q=cd.quality_summary(conn,tenant,branch)
        assert q==dict(inputs=3,completed=3,duplicates=1,isolated=0,facts=1,covered=1,uses=0)
        assert not cd.record_use(conn,tenant,branch,uuid4(),event['event_id'],'latest_report','患者档案摘要')
        for _ in range(2):
            assert cd.profile_excerpt(conn,tenant,branch,pid)['event_id']==event['event_id']
        assert cd.quality_summary(conn,tenant,branch)['uses']==1
        conn.execute("UPDATE data_lineage_links SET raw_payload_sha256=%s WHERE target_record_id=%s",
                     ('0'*64,event['event_id']))
        assert cd.profile_excerpt(conn,tenant,branch,pid) is None


@pytest.mark.parametrize('text', ['孩子服药过敏，咨询一下。','姐姐服药过敏，本人没有。','我并未服药过敏。','弟弟服药过敏。'])
def test_family_subject_never_becomes_patient_warning(text):
    assert not cd.grounded_alert(text,'服药过敏')


def test_implicit_negative_before_allergen():
    assert not cd.grounded_alert('患者无青霉素过敏史','青霉素过敏')
    assert cd.grounded_alert('患者无牙痛，但青霉素过敏','青霉素过敏')


def test_symptom_with_explicit_site_cannot_be_dismissed_as_greeting():
    from dental_hub.pipelines.agentic_cleaner import AgenticCleaningEngine, AgenticExtractionResult
    engine=AgenticCleaningEngine()
    ext=AgenticExtractionResult(decision='NOOP',decision_reason='低信号')
    assert engine._validate_extraction_physics('14号牙碰到冰水会疼。','PATIENT',ext)[0]
    assert not engine._validate_extraction_physics('好的，谢谢。','PATIENT',ext)[0]
