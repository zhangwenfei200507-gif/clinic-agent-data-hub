"""
Step 4 核心五源全量自动清洗入湖流水线（EMR + Billing + Inventory + Schedule + PACS DICOM）。
严格执行双域隔离：全部虚拟患者数据落盘 tenant_id='LOCAL_TEST_TENANT' 且 is_synthetic=TRUE。
"""

from __future__ import annotations

from datetime import date
import json
import sqlite3
from typing import Any
from uuid import UUID, uuid4

import pydicom

from dental_hub.config import PROJECT_ROOT, get_settings
from dental_hub.db import admin_connection, canonical_sha256, merge_monotonic_json_list
from dental_hub.edge_privacy.deidentifier import (
    desensitize_dicom_file,
    desensitize_free_text,
    generalize_age,
)
from dental_hub.edge_privacy.vault import LocalIdentityVault
from dental_hub.knowledge.normalizer import get_normalizer
from dental_hub.memory import refresh_all_l1_memories
from dental_hub.pipelines.reconciler import run_reconciliation

PIPELINE_VERSION = "sandbox_clean_ingest_v1.0.0"
SANDBOX_DIR = PROJECT_ROOT / "mock_sources" / "generated"
BASE_TODAY = date(2026, 12, 6)


def _upsert_synthetic_raw(
    conn,
    *,
    batch_id: UUID,
    tenant_id: str,
    source_system: str,
    authority_tier: int,
    speaker_role: str,
    source_record_id: str,
    payload: dict[str, Any],
) -> tuple[UUID, str]:
    sha = canonical_sha256(payload)
    row = conn.execute(
        """
        SELECT raw_id FROM raw_ingestion_records
        WHERE tenant_id = %s AND source_system = %s
          AND source_record_id = %s AND payload_sha256 = %s
        """,
        (tenant_id, source_system, source_record_id, sha),
    ).fetchone()
    if row:
        return row["raw_id"], sha

    inserted = conn.execute(
        """
        INSERT INTO raw_ingestion_records (
            batch_id, tenant_id, source_system, authority_tier, speaker_role,
            source_record_id, desensitized_payload, payload_sha256, is_synthetic
        ) VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s, TRUE)
        RETURNING raw_id
        """,
        (batch_id, tenant_id, source_system, authority_tier, speaker_role, source_record_id, json.dumps(payload, ensure_ascii=False), sha),
    ).fetchone()
    return inserted["raw_id"], sha


def ingest_virtual_sandbox_all() -> dict[str, Any]:
    """全量采集、脱敏、存证、原子拆行清洗、交叉核验并刷新 L1 记忆。"""
    settings = get_settings()
    tenant_id = settings.default_tenant_id
    batch_id = uuid4()
    batch_events = []
    vault = LocalIdentityVault()
    normalizer = get_normalizer()

    emr_conn = sqlite3.connect(SANDBOX_DIR / "mock_his_emr.db")
    emr_conn.row_factory = sqlite3.Row
    bill_conn = sqlite3.connect(SANDBOX_DIR / "mock_his_billing.db")
    bill_conn.row_factory = sqlite3.Row
    inv_conn = sqlite3.connect(SANDBOX_DIR / "mock_erp_inventory.db")
    inv_conn.row_factory = sqlite3.Row
    sched_conn = sqlite3.connect(SANDBOX_DIR / "mock_his_schedule.db")
    sched_conn.row_factory = sqlite3.Row

    # 预先按 (patient_source_id, encounter_id, item_code) 索引高值耗材出库批号
    outbound_map: dict[tuple[str, str, str], str] = {}
    for ob in inv_conn.execute("SELECT * FROM material_outbound").fetchall():
        outbound_map[(ob["patient_source_id"], ob["encounter_id"], ob["item_code"])] = ob["material_batch_no"]

    source_to_uuid: dict[str, str] = {}
    patient_pii_cache: dict[str, tuple[str, str]] = {}

    counters = {
        "patients_ingested": 0,
        "clinical_events_ingested": 0,
        "pii_items_redacted_in_notes": 0,
        "billing_facts_ingested": 0,
        "dicom_ingested": 0,
        "dicom_empi_merged_without_his_id": 0,
        "appointments_ingested": 0,
        "lineage_links_created": 0,
    }

    with admin_connection() as pg_conn:
        with pg_conn.transaction():
            # ---------------------------------------------------------
            # 1. 患者主索引 EMPI 建档 + 本地加密 Vault 隔离
            # ---------------------------------------------------------
            for p in emr_conn.execute("SELECT * FROM patients ORDER BY patient_source_id").fetchall():
                pid = p["patient_source_id"]
                p_uuid, ext_hash, _ = vault.register_or_resolve_patient(
                    tenant_id=tenant_id,
                    source_system="MOCK_HIS_EMR",
                    source_patient_id=pid,
                    full_name=p["full_name"],
                    phone=p["phone"],
                    id_card=p["id_card"],
                    address=p["address"],
                    wechat_mock_id=p["wechat_mock_id"],
                )
                source_to_uuid[pid] = p_uuid
                patient_pii_cache[pid] = (p["full_name"], p["address"])
                age_group, age_months = generalize_age(p["birth_date"], BASE_TODAY)
                inc_allergies = json.loads(p["allergies_json"])
                inc_systemic = json.loads(p["systemic_conditions_json"])
                inc_alerts = json.loads(p["clinical_alerts_json"])

                # P1-2 修复：若患者已存在，执行过敏史/基础病/高危警示单调并集合并（绝不冲掉回流红旗）
                existing_pmi = pg_conn.execute(
                    """
                    SELECT allergies, systemic_conditions, clinical_alerts
                    FROM patient_master_index
                    WHERE tenant_id = %s AND external_id_hash = %s
                    """,
                    (tenant_id, ext_hash),
                ).fetchone()
                if existing_pmi:
                    merged_allergies = merge_monotonic_json_list(existing_pmi["allergies"], inc_allergies, "substance")
                    merged_systemic = merge_monotonic_json_list(existing_pmi["systemic_conditions"], inc_systemic, "condition")
                    merged_alerts = merge_monotonic_json_list(existing_pmi["clinical_alerts"], inc_alerts, "note")
                else:
                    merged_allergies = inc_allergies
                    merged_systemic = inc_systemic
                    merged_alerts = inc_alerts

                pg_conn.execute(
                    """
                    INSERT INTO patient_master_index (
                        patient_uuid, tenant_id, primary_branch_id, external_id_hash,
                        age_group, age_months, gender, allergies, systemic_conditions,
                        clinical_alerts, is_synthetic
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s::jsonb, TRUE)
                    ON CONFLICT (tenant_id, external_id_hash)
                    DO UPDATE SET
                        age_group = EXCLUDED.age_group,
                        age_months = EXCLUDED.age_months,
                        allergies = EXCLUDED.allergies,
                        systemic_conditions = EXCLUDED.systemic_conditions,
                        clinical_alerts = EXCLUDED.clinical_alerts,
                        updated_at = NOW()
                    """,
                    (
                        p_uuid,
                        tenant_id,
                        settings.default_branch_id,
                        ext_hash,
                        age_group,
                        age_months,
                        p["gender"],
                        json.dumps(merged_allergies, ensure_ascii=False),
                        json.dumps(merged_systemic, ensure_ascii=False),
                        json.dumps(merged_alerts, ensure_ascii=False),
                    ),
                )
                counters["patients_ingested"] += 1

            # ---------------------------------------------------------
            # 2. 病历双层脱敏 -> Bronze 存证 -> 多牙位归一拆行 -> 原文偏移血缘
            # ---------------------------------------------------------
            for enc in emr_conn.execute("SELECT * FROM encounters ORDER BY encounter_date, encounter_id").fetchall():
                pid = enc["patient_source_id"]
                p_uuid = source_to_uuid[pid]
                vault.record_visit_date(p_uuid, enc["encounter_date"])
                known_name, known_addr = patient_pii_cache[pid]

                # 自由文本与主诉双层脱敏（专克 T-01）
                deid_note = desensitize_free_text(
                    enc["clinical_note_raw"],
                    known_names=[known_name],
                    known_addresses=[known_addr],
                )
                deid_cc = desensitize_free_text(
                    enc["chief_complaint"],
                    known_names=[known_name],
                    known_addresses=[known_addr],
                )
                counters["pii_items_redacted_in_notes"] += deid_note.redacted_count + deid_cc.redacted_count

                bronze_payload = {
                    "encounter_id": enc["encounter_id"],
                    "patient_uuid": p_uuid,
                    "branch_id": enc["branch_id"],
                    "doctor_id": enc["doctor_id"],
                    "encounter_date": enc["encounter_date"],
                    "chief_complaint": deid_cc.cleaned_text,
                    "clinical_note": deid_note.cleaned_text,
                    "raw_tooth_notation": enc["raw_tooth_notation"],
                    "structured_diagnosis_code": enc["structured_diagnosis_code"],
                    "structured_procedure_code": enc["structured_procedure_code"],
                    "is_signed_by_doctor": bool(enc["is_signed_by_doctor"]),
                }
                raw_id, raw_sha = _upsert_synthetic_raw(
                    pg_conn,
                    batch_id=batch_id,
                    tenant_id=tenant_id,
                    source_system="MOCK_HIS_EMR",
                    authority_tier=2 if enc["is_signed_by_doctor"] else 3,
                    speaker_role="DOCTOR",
                    source_record_id=enc["encounter_id"],
                    payload=bronze_payload,
                )

                # 确定性多体系牙位归一化与多牙位原子拆行（专克 T-03）
                normalized_sites: list[str] = []
                for tok in [t.strip() for t in enc["raw_tooth_notation"].split(",") if t.strip()]:
                    fdi = normalizer.normalize_token(tok)
                    if fdi and fdi not in normalized_sites:
                        normalized_sites.append(fdi)
                if not normalized_sites:
                    normalized_sites = normalizer.extract_fdi_codes_from_text(deid_note.cleaned_text) or ["00"]

                group_proc_id = str(uuid4()) if len(normalized_sites) > 1 else None
                evidence_quote = deid_note.cleaned_text
                char_start = 0
                char_end = len(evidence_quote)
                assert bronze_payload["clinical_note"][char_start:char_end] == evidence_quote

                # P2-4 修复：消费 Step 2 44 条标准牙面与临床体征分级字典，自动结构化写入 structured_attributes
                surf_signs = normalizer.extract_surfaces_and_signs(deid_note.cleaned_text)

                for site in normalized_sites:
                    ev_type = "PROCEDURE" if enc["structured_procedure_code"] else "DIAGNOSIS"
                    attrs = {
                        "diagnosis_code": enc["structured_diagnosis_code"],
                        "procedure_code": enc["structured_procedure_code"],
                        "raw_tooth_notation": enc["raw_tooth_notation"],
                        "chief_complaint": deid_cc.cleaned_text,
                        "surfaces": surf_signs["surfaces"],
                        "clinical_signs": surf_signs["clinical_signs"],
                    }
                    if group_proc_id:
                        attrs["group_procedure_id"] = group_proc_id

                    content_hash = canonical_sha256({"site": site, "note": deid_note.cleaned_text, "attrs": attrs})
                    row_ev = pg_conn.execute(
                        """
                        INSERT INTO clinical_anatomical_events (
                            tenant_id, branch_id, patient_uuid, encounter_id, encounter_date,
                            attending_doctor_id, specialty, anatomical_site, site_code_system,
                            event_type, standard_code, raw_description, structured_attributes,
                            sensitivity_level, source_system, source_record_id, content_hash,
                            confidence_score, verification_status, verified_by_doctor, is_synthetic
                        ) VALUES (
                            %s, %s, %s, %s, %s,
                            %s, 'DENTAL', %s, 'FDI',
                            %s, %s, %s, %s::jsonb,
                            %s, 'MOCK_HIS_EMR', %s, %s,
                            0.50, 'EXTRACTED', %s, TRUE
                        )
                        ON CONFLICT (tenant_id, source_system, source_record_id, anatomical_site, event_type)
                        DO UPDATE SET
                            raw_description = EXCLUDED.raw_description,
                            structured_attributes = EXCLUDED.structured_attributes,
                            verified_by_doctor = EXCLUDED.verified_by_doctor,
                            updated_at = NOW()
                        RETURNING event_id
                        """,
                        (
                            tenant_id,
                            enc["branch_id"],
                            p_uuid,
                            enc["encounter_id"],
                            enc["encounter_date"],
                            enc["doctor_id"],
                            site,
                            ev_type,
                            enc["structured_diagnosis_code"] or enc["structured_procedure_code"],
                            deid_note.cleaned_text,
                            json.dumps(attrs, ensure_ascii=False),
                            enc["sensitivity_level"],
                            enc["encounter_id"],
                            content_hash,
                            bool(enc["is_signed_by_doctor"]),
                        ),
                    ).fetchone()
                    batch_events.append(row_ev["event_id"])
                    counters["clinical_events_ingested"] += 1

                    # P1-1 修复：先删同 event_id 旧血缘再插入，保证多次重跑严格 1:1 零重复血缘
                    pg_conn.execute(
                        """
                        DELETE FROM data_lineage_links
                        WHERE tenant_id = %s AND target_table = 'clinical_anatomical_events' AND target_record_id = %s
                        """,
                        (tenant_id, row_ev["event_id"]),
                    )
                    pg_conn.execute(
                        """
                        INSERT INTO data_lineage_links (
                            tenant_id, target_table, target_record_id, raw_id, raw_payload_sha256,
                            evidence_quote, char_start, char_end, extractor_model, pipeline_version
                        ) VALUES (%s, 'clinical_anatomical_events', %s, %s, %s, %s, %s, %s, 'DENTAL_RULE_NORMALIZER_v2', %s)
                        """,
                        (tenant_id, row_ev["event_id"], raw_id, raw_sha, evidence_quote, char_start, char_end, PIPELINE_VERSION),
                    )
                    counters["lineage_links_created"] += 1

            # ---------------------------------------------------------
            # 3. 财务结算与耗材 UDI 批次入黄金事实表 (Tier 1)
            # ---------------------------------------------------------
            for b in bill_conn.execute("SELECT * FROM bills ORDER BY bill_id").fetchall():
                pid = b["patient_source_id"]
                p_uuid = source_to_uuid[pid]
                batch_no = outbound_map.get((pid, b["encounter_id"], b["item_code"]))

                b_payload = {
                    "bill_id": b["bill_id"],
                    "patient_uuid": p_uuid,
                    "encounter_id": b["encounter_id"],
                    "item_code": b["item_code"],
                    "net_amount": b["net_amount"],
                    "is_refunded": bool(b["is_refunded"]),
                    "material_batch_no": batch_no,
                }
                _upsert_synthetic_raw(
                    pg_conn,
                    batch_id=batch_id,
                    tenant_id=tenant_id,
                    source_system="MOCK_HIS_BILLING",
                    authority_tier=1,
                    speaker_role="SYSTEM",
                    source_record_id=b["bill_id"],
                    payload=b_payload,
                )

                site_norm = normalizer.normalize_token(b["anatomical_site"]) or "00"
                pg_conn.execute(
                    """
                    INSERT INTO billing_and_fulfillment_facts (
                        tenant_id, branch_id, patient_uuid, encounter_id, transaction_date,
                        item_category, item_code, item_name, anatomical_site, quantity,
                        unit_price, net_amount, material_batch_no, is_refunded, source_bill_id, is_synthetic
                    ) VALUES (
                        %s, %s, %s, %s, %s,
                        %s, %s, %s, %s, %s,
                        %s, %s, %s, %s, %s, TRUE
                    )
                    ON CONFLICT (tenant_id, source_bill_id, item_code, anatomical_site)
                    DO UPDATE SET
                        net_amount = EXCLUDED.net_amount,
                        material_batch_no = EXCLUDED.material_batch_no,
                        is_refunded = EXCLUDED.is_refunded
                    """,
                    (
                        tenant_id,
                        b["branch_id"],
                        p_uuid,
                        b["encounter_id"],
                        b["transaction_date"],
                        b["item_category"],
                        b["item_code"],
                        b["item_name"],
                        site_norm,
                        b["quantity"],
                        b["unit_price"],
                        b["net_amount"],
                        batch_no,
                        bool(b["is_refunded"]),
                        b["bill_id"],
                    ),
                )
                counters["billing_facts_ingested"] += 1

            # ---------------------------------------------------------
            # 4. PACS DICOM 跨源 EMPI 归并 + pydicom 脱敏归档 (专克 T-02)
            # ---------------------------------------------------------
            obj_root = settings.resolved_object_store_dir
            syn_dicom_out = obj_root / "synthetic_dicom"
            for src_dcm in sorted((SANDBOX_DIR / "mock_pacs").glob("*.dcm")):
                ds_raw = pydicom.dcmread(str(src_dcm), stop_before_pixels=True)
                pacs_pid = str(getattr(ds_raw, "PatientID", ""))
                pacs_name = str(getattr(ds_raw, "PatientName", ""))
                s_date_raw = str(getattr(ds_raw, "StudyDate", "20260101"))
                iso_study_date = (
                    f"{s_date_raw[:4]}-{s_date_raw[4:6]}-{s_date_raw[6:8]}"
                    if len(s_date_raw) == 8
                    else "2026-01-01"
                )

                resolved_uuid, match_method = vault.resolve_pacs_patient(
                    tenant_id=tenant_id,
                    pacs_patient_id=pacs_pid,
                    patient_name=pacs_name,
                    study_date=iso_study_date,
                )
                if not resolved_uuid:
                    continue
                if match_method == "EMPI_NAME_AND_VISIT_DATE":
                    counters["dicom_empi_merged_without_his_id"] += 1

                dst_name = f"{resolved_uuid}_{src_dcm.stem}_anon.dcm"
                dst_path = syn_dicom_out / dst_name
                meta = desensitize_dicom_file(src_dcm, dst_path, resolved_uuid)
                rel_key = f"synthetic_dicom/{dst_name}"

                pg_conn.execute(
                    """
                    INSERT INTO clinical_media_assets (
                        tenant_id, branch_id, patient_uuid, modality, study_date,
                        object_storage_key, ai_findings_summary, source_uid, is_synthetic
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, TRUE)
                    ON CONFLICT (tenant_id, source_uid)
                    DO UPDATE SET object_storage_key = EXCLUDED.object_storage_key
                    """,
                    (
                        tenant_id,
                        settings.default_branch_id,
                        resolved_uuid,
                        meta["modality"],
                        meta["study_date"],
                        rel_key,
                        meta["study_description"],
                        meta["source_uid"],
                    ),
                )
                counters["dicom_ingested"] += 1

            # ---------------------------------------------------------
            # 5. 同步预约排班表入 appointments_and_followups
            # ---------------------------------------------------------
            pg_conn.execute(
                "DELETE FROM appointments_and_followups WHERE tenant_id = %s AND is_synthetic = TRUE",
                (tenant_id,),
            )
            for ap in sched_conn.execute("SELECT * FROM appointments").fetchall():
                p_uuid = source_to_uuid.get(ap["patient_source_id"])
                if not p_uuid:
                    continue
                task_type = (
                    "OVERDUE_RECALL"
                    if ap["status"] == "NO_SHOW"
                    else ("POST_OP_CARE" if ap["procedure_type"] == "PROC_SUTURE_REMOVAL" else "APPOINTMENT")
                )
                pg_conn.execute(
                    """
                    INSERT INTO appointments_and_followups (
                        tenant_id, branch_id, patient_uuid, doctor_id, task_type,
                        scheduled_at, status, trigger_rule_code, source_appointment_id, is_synthetic
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, TRUE)
                    """,
                    (
                        tenant_id,
                        ap["branch_id"],
                        p_uuid,
                        ap["doctor_id"],
                        task_type,
                        f"{ap['appointment_date']}T{ap['start_time']}:00+08:00",
                        ap["status"],
                        ap["procedure_type"],
                        ap["appointment_id"],
                    ),
                )
                counters["appointments_ingested"] += 1

    emr_conn.close()
    bill_conn.close()
    inv_conn.close()
    sched_conn.close()

    # ---------------------------------------------------------
    # 6. 运行 5 项多源交叉核验引擎 + 刷新全部 100 名患者 L1 记忆与 Redis 缓存
    # ---------------------------------------------------------
    recon_stats = run_reconciliation(tenant_id,source_batch_id=str(batch_id),event_ids=batch_events)
    l1_refreshed = refresh_all_l1_memories(tenant_id)

    return {
        "batch_id": str(batch_id),
        "tenant_id": tenant_id,
        "ingestion_counters": counters,
        "reconciliation_stats": recon_stats,
        "l1_memories_refreshed": l1_refreshed,
    }


if __name__ == "__main__":
    result = ingest_virtual_sandbox_all()
    print("============================================================")
    print("Step 4 100名虚拟患者五源全量脱敏、存证、清洗与交叉核验完成")
    print("============================================================")
    print(json.dumps(result, ensure_ascii=False, indent=2))
