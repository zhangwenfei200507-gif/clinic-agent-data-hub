"""沉睡患者冷归档按需解冻（L2_REHYDRATE）引擎。"""

from __future__ import annotations

from datetime import date, datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path
import time
from typing import Any

from dental_hub.config import get_settings
from dental_hub.db import admin_connection
from dental_hub.memory import refresh_patient_l1_memory


def _resolve_object_store_root() -> Path:
    root = get_settings().resolved_object_store_dir
    root.mkdir(parents=True, exist_ok=True)
    return root


def _ensure_as_of_dt(as_of: datetime | date | None) -> datetime:
    if as_of is None:
        return datetime.now(timezone.utc)
    if isinstance(as_of, datetime):
        return as_of if as_of.tzinfo is not None else as_of.replace(tzinfo=timezone.utc)
    return datetime(as_of.year, as_of.month, as_of.day, 12, 0, 0, tzinfo=timezone.utc)


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _log_governance(
    conn,
    *,
    tenant_id: str,
    layer_code: str,
    target_ref: str,
    action: str,
    as_of_dt: datetime,
    archive_uri: str | None = None,
    archive_sha256: str | None = None,
    detail: dict[str, Any] | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO lifecycle_governance_log (
            tenant_id, layer_code, target_ref, action, archive_uri, archive_sha256, detail, as_of_time
        ) VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s)
        """,
        (
            tenant_id,
            layer_code,
            target_ref,
            action,
            archive_uri,
            archive_sha256,
            json.dumps(detail or {}, ensure_ascii=False, default=str),
            as_of_dt,
        ),
    )


def rehydrate_cold_patient(
    *,
    tenant_id: str,
    patient_uuid: str,
    as_of: datetime | date | None = None,
) -> dict[str, Any]:
    """按需唤醒冷归档患者：校验归档包 SHA-256，单事务回灌 PG 温层并重构 Redis L1 缓存。"""
    t0 = time.perf_counter()
    as_of_dt = _ensure_as_of_dt(as_of)

    with admin_connection() as conn:
        pmi = conn.execute(
            """
            SELECT storage_tier, lifecycle_stage, cold_archive_uri, cold_archive_sha256, is_deleted
            FROM patient_master_index
            WHERE tenant_id = %s AND patient_uuid = %s
            """,
            (tenant_id, patient_uuid),
        ).fetchone()
        if not pmi or pmi["is_deleted"]:
            return {"rehydrated": False, "reason": "PATIENT_NOT_FOUND_OR_DELETED", "patient_uuid": patient_uuid}
        if pmi["storage_tier"] != "COLD":
            return {"rehydrated": False, "reason": "ALREADY_WARM", "patient_uuid": patient_uuid}

        rel_uri = pmi["cold_archive_uri"]
        expected_sha = pmi["cold_archive_sha256"]
        archive_path = _resolve_object_store_root() / rel_uri
        if not archive_path.exists():
            raise FileNotFoundError(f"冷归档文件缺失，无法唤醒老客: {archive_path}")

        actual_sha = _file_sha256(archive_path)
        if actual_sha != expected_sha:
            raise ValueError(f"冷归档 SHA-256 校验失败（疑似篡改）: expected={expected_sha}, actual={actual_sha}")

        with gzip.open(archive_path, "rb") as gz:
            bundle = json.loads(gz.read().decode("utf-8"))

        with conn.transaction():
            for e in bundle.get("clinical_anatomical_events") or []:
                conn.execute(
                    """
                    INSERT INTO clinical_anatomical_events (
                        event_id, tenant_id, branch_id, patient_uuid, encounter_id, encounter_date,
                        attending_doctor_id, specialty, anatomical_site, site_code_system,
                        event_type, standard_code, raw_description, structured_attributes,
                        sensitivity_level, source_system, source_record_id, content_hash,
                        confidence_score, verification_status, verified_by_billing, verified_by_doctor,
                        is_synthetic, created_at, updated_at
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s::jsonb, %s, %s, %s, %s,
                        %s, %s, %s, %s, %s, %s, %s
                    ) ON CONFLICT (event_id) DO NOTHING
                    """,
                    (
                        e["event_id"], e["tenant_id"], e["branch_id"], e["patient_uuid"], e["encounter_id"], e["encounter_date"],
                        e["attending_doctor_id"], e["specialty"], e["anatomical_site"], e["site_code_system"],
                        e["event_type"], e["standard_code"], e["raw_description"],
                        json.dumps(e["structured_attributes"] or {}, ensure_ascii=False),
                        e["sensitivity_level"], e["source_system"], e["source_record_id"], e["content_hash"],
                        e["confidence_score"], e["verification_status"], e["verified_by_billing"], e["verified_by_doctor"],
                        e["is_synthetic"], e["created_at"], e["updated_at"],
                    ),
                )

            for l in bundle.get("data_lineage_links") or []:
                conn.execute(
                    """
                    INSERT INTO data_lineage_links (
                        lineage_id, tenant_id, target_table, target_record_id, raw_id,
                        raw_payload_sha256, evidence_quote, char_start, char_end,
                        extractor_model, pipeline_version, created_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (lineage_id) DO NOTHING
                    """,
                    (
                        l["lineage_id"], l["tenant_id"], l["target_table"], l["target_record_id"], l["raw_id"],
                        l["raw_payload_sha256"], l["evidence_quote"], l["char_start"], l["char_end"],
                        l["extractor_model"], l["pipeline_version"], l["created_at"],
                    ),
                )

            for rc in bundle.get("reconciliation_audit_log") or []:
                conn.execute(
                    """
                    INSERT INTO reconciliation_audit_log (
                        audit_id, tenant_id, target_event_id, rule_code, outcome,
                        score_delta, supporting_raw_ids, detail_message, evaluated_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s)
                    ON CONFLICT (audit_id) DO NOTHING
                    """,
                    (
                        rc["audit_id"], rc["tenant_id"], rc["target_event_id"], rc["rule_code"], rc["outcome"],
                        rc["score_delta"], json.dumps(rc["supporting_raw_ids"] or [], ensure_ascii=False),
                        rc["detail_message"], rc["evaluated_at"],
                    ),
                )

            for b in bundle.get("billing_and_fulfillment_facts") or []:
                conn.execute(
                    """
                    INSERT INTO billing_and_fulfillment_facts (
                        fact_id, tenant_id, branch_id, patient_uuid, encounter_id, transaction_date,
                        item_category, item_code, item_name, anatomical_site, quantity,
                        unit_price, net_amount, material_brand, material_batch_no,
                        is_refunded, source_bill_id, is_synthetic, created_at
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s, %s, %s, %s, %s, %s
                    ) ON CONFLICT (fact_id) DO NOTHING
                    """,
                    (
                        b["fact_id"], b["tenant_id"], b["branch_id"], b["patient_uuid"], b["encounter_id"], b["transaction_date"],
                        b["item_category"], b["item_code"], b["item_name"], b["anatomical_site"], b["quantity"],
                        b["unit_price"], b["net_amount"], b["material_brand"], b["material_batch_no"],
                        b["is_refunded"], b["source_bill_id"], b["is_synthetic"], b["created_at"],
                    ),
                )

            for ap in bundle.get("appointments_and_followups") or []:
                conn.execute(
                    """
                    INSERT INTO appointments_and_followups (
                        task_id, tenant_id, branch_id, patient_uuid, doctor_id, task_type,
                        scheduled_at, status, related_event_id, trigger_rule_code,
                        source_appointment_id, is_synthetic, updated_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (task_id) DO NOTHING
                    """,
                    (
                        ap["task_id"], ap["tenant_id"], ap["branch_id"], ap["patient_uuid"], ap["doctor_id"], ap["task_type"],
                        ap["scheduled_at"], ap["status"], ap["related_event_id"], ap["trigger_rule_code"],
                        ap["source_appointment_id"], ap["is_synthetic"], ap["updated_at"],
                    ),
                )

            conn.execute(
                """
                UPDATE patient_master_index
                SET lifecycle_stage = 'ACTIVE_PATIENT',
                    storage_tier = 'WARM',
                    last_interaction_at = %s,
                    updated_at = NOW()
                WHERE tenant_id = %s AND patient_uuid = %s
                """,
                (as_of_dt, tenant_id, patient_uuid),
            )
            _log_governance(
                conn,
                tenant_id=tenant_id,
                layer_code="L2_REHYDRATE",
                target_ref=patient_uuid,
                action="REHYDRATED",
                as_of_dt=as_of_dt,
                archive_uri=rel_uri,
                archive_sha256=actual_sha,
                detail={
                    "events_restored": len(bundle.get("clinical_anatomical_events") or []),
                    "billings_restored": len(bundle.get("billing_and_fulfillment_facts") or []),
                    "lineages_restored": len(bundle.get("data_lineage_links") or []),
                },
            )

    refresh_patient_l1_memory(tenant_id, patient_uuid)
    latency_ms = round((time.perf_counter() - t0) * 1000, 2)
    return {
        "rehydrated": True,
        "patient_uuid": patient_uuid,
        "rehydration_latency_ms": latency_ms,
        "events_restored": len(bundle.get("clinical_anatomical_events") or []),
        "billings_restored": len(bundle.get("billing_and_fulfillment_facts") or []),
        "lineages_restored": len(bundle.get("data_lineage_links") or []),
        "archive_sha256_verified": True,
    }
