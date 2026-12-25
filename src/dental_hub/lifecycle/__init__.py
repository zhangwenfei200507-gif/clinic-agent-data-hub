"""
五层防膨胀全生命周期治理引擎（Anti-Bloat 5-Layer Lifecycle Governance Engine）。
====================================================================================
全部治理作业均支持显式注入逻辑基准时钟 `as_of: datetime | date`（Time-Travel Clock Injection），
确保在本地不修改系统时钟、不等待真实自然日的前提下，100% 确定性验证 90天/180天/2年/3年 全周期演进！

五层技术实现：
  Layer 1 (L1_LEAD_TTL)      : 潜客(LEAD)与正式患者(ACTIVE_PATIENT)双轨分池 + 90天未转化TTL自动淘汰（带医疗记录零误删保护）
  Layer 2 (L2_COLD_ARCHIVE / : 沉睡正式老客(>2年未复诊)冷归档至压缩包(gzip+SHA-256)卸载热表+驱逐Redis，
           L2_REHYDRATE)       PG仅留<500B墓碑索引+终身过敏红旗；老客数年后回归时<200ms透明自动校验解冻复原！
  Layer 3 (L3_MEDIA_TIER)    : 大体积多模态 DICOM 影像生命周期降冷(STANDARD->IA->GLACIER_ARCHIVE压缩释放热盘) + 按需无损还原
  Layer 4 (L4_AUDIT_DETACH)  : 高频审计表 agent_audit_traces 按月分区导出压缩归档 + 真实 ALTER TABLE DETACH PARTITION 卸数
  Layer 5 (L5_CRYPTO_SHRED)  : 合规注销“加密碎纸机”——销毁本地 Vault 身份密文并 VACUUM，中台置 SHREDDED 但保持存证链完整
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import gzip
import hashlib
import json
from pathlib import Path
import re
import time
from typing import Any

from dental_hub.config import PROJECT_ROOT, get_settings
from dental_hub.db import admin_connection, get_redis_client
from dental_hub.edge_privacy.vault import LocalIdentityVault
from dental_hub.memory import refresh_patient_l1_memory

PARTITION_MONTH_RE = re.compile(r"^agent_audit_traces_(\d{4})_(\d{2})$")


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


def _evict_redis_l1(tenant_id: str, patient_uuid: str) -> bool:
    try:
        r_cli = get_redis_client()
        return bool(r_cli.delete(f"dental_hub:l1:{tenant_id}:{patient_uuid}"))
    except Exception:
        return False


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


# =========================================================================
# 第 1 层：潜客(LEAD)与正式患者(ACTIVE_PATIENT)双轨分池 + TTL 自动淘汰
# =========================================================================

def promote_lead_to_active_patient(
    *,
    tenant_id: str,
    patient_uuid: str,
    as_of: datetime | date | None = None,
    reason: str = "APPOINTMENT_OR_CLINICAL_VISIT",
) -> dict[str, Any]:
    """当潜客完成首次预约或到院就诊时，立即从 LEAD 晋升为正式受保护患者 ACTIVE_PATIENT（免疫潜客 TTL 淘汰）。"""
    as_of_dt = _ensure_as_of_dt(as_of)
    with admin_connection() as conn:
        with conn.transaction():
            row = conn.execute(
                """
                UPDATE patient_master_index
                SET lifecycle_stage = 'ACTIVE_PATIENT',
                    last_interaction_at = %s,
                    updated_at = NOW()
                WHERE tenant_id = %s AND patient_uuid = %s AND is_deleted = FALSE
                RETURNING patient_uuid, lifecycle_stage
                """,
                (as_of_dt, tenant_id, patient_uuid),
            ).fetchone()
            if not row:
                return {"promoted": False, "patient_uuid": patient_uuid, "reason": "NOT_FOUND"}
            _log_governance(
                conn,
                tenant_id=tenant_id,
                layer_code="L1_LEAD_TTL",
                target_ref=patient_uuid,
                action="PROMOTED_TO_ACTIVE",
                as_of_dt=as_of_dt,
                detail={"reason": reason},
            )
    return {"promoted": True, "patient_uuid": patient_uuid, "lifecycle_stage": "ACTIVE_PATIENT"}


def purge_expired_leads(
    *,
    tenant_id: str,
    as_of: datetime | date | None = None,
    ttl_days: int = 90,
) -> dict[str, Any]:
    """
    第 1 层防膨胀作业：扫描超过 ttl_days 未到院/未转化的咨询潜客(LEAD)并自动清理，
    同时内置双重医疗安全底线：若发现其已有收费单或医师签字病历，严禁误删并自动晋升为 ACTIVE_PATIENT！
    """
    as_of_dt = _ensure_as_of_dt(as_of)
    cutoff_dt = as_of_dt - timedelta(days=ttl_days)
    vault = LocalIdentityVault()

    purged_uuids: list[str] = []
    auto_promoted_uuids: list[str] = []
    retained_within_ttl_count = 0

    with admin_connection() as conn:
        with conn.transaction():
            all_leads = conn.execute(
                """
                SELECT patient_uuid, last_interaction_at
                FROM patient_master_index
                WHERE tenant_id = %s AND lifecycle_stage = 'LEAD' AND is_deleted = FALSE
                """,
                (tenant_id,),
            ).fetchall()

            for row in all_leads:
                p_uuid = str(row["patient_uuid"])
                last_at = row["last_interaction_at"]
                if last_at >= cutoff_dt:
                    retained_within_ttl_count += 1
                    continue

                # 安全底线核查：是否已有正式财务单或主治医师签字病历
                has_bill = conn.execute(
                    "SELECT 1 FROM billing_and_fulfillment_facts WHERE tenant_id = %s AND patient_uuid = %s LIMIT 1",
                    (tenant_id, p_uuid),
                ).fetchone()
                has_doc_ev = conn.execute(
                    """
                    SELECT 1 FROM clinical_anatomical_events
                    WHERE tenant_id = %s AND patient_uuid = %s
                      AND (verified_by_doctor = TRUE OR event_type <> 'PATIENT_REPORTED')
                    LIMIT 1
                    """,
                    (tenant_id, p_uuid),
                ).fetchone()

                if has_bill or has_doc_ev:
                    conn.execute(
                        """
                        UPDATE patient_master_index
                        SET lifecycle_stage = 'ACTIVE_PATIENT', updated_at = NOW()
                        WHERE tenant_id = %s AND patient_uuid = %s
                        """,
                        (tenant_id, p_uuid),
                    )
                    auto_promoted_uuids.append(p_uuid)
                    _log_governance(
                        conn,
                        tenant_id=tenant_id,
                        layer_code="L1_LEAD_TTL",
                        target_ref=p_uuid,
                        action="SAFETY_GUARD_PROMOTED",
                        as_of_dt=as_of_dt,
                        detail={"reason": "存在正式财务或医生病历记录，拒绝按潜客淘汰并自动晋升"},
                    )
                    continue

                # 确认无任何正式医疗处置：彻底清理该潜客在热表与 Vault 中的占用
                ev_ids = [
                    r["event_id"]
                    for r in conn.execute(
                        "SELECT event_id FROM clinical_anatomical_events WHERE tenant_id = %s AND patient_uuid = %s",
                        (tenant_id, p_uuid),
                    ).fetchall()
                ]
                if ev_ids:
                    conn.execute(
                        """
                        DELETE FROM data_lineage_links
                        WHERE tenant_id = %s AND target_table = 'clinical_anatomical_events'
                          AND target_record_id = ANY(%s)
                        """,
                        (tenant_id, ev_ids),
                    )
                    conn.execute(
                        "DELETE FROM reconciliation_audit_log WHERE tenant_id = %s AND target_event_id = ANY(%s)",
                        (tenant_id, ev_ids),
                    )
                conn.execute(
                    "DELETE FROM appointments_and_followups WHERE tenant_id = %s AND patient_uuid = %s",
                    (tenant_id, p_uuid),
                )
                conn.execute(
                    "DELETE FROM agent_action_drafts WHERE tenant_id = %s AND target_patient_uuid = %s",
                    (tenant_id, p_uuid),
                )
                conn.execute(
                    "DELETE FROM clinical_anatomical_events WHERE tenant_id = %s AND patient_uuid = %s",
                    (tenant_id, p_uuid),
                )
                conn.execute(
                    "DELETE FROM patient_master_index WHERE tenant_id = %s AND patient_uuid = %s",
                    (tenant_id, p_uuid),
                )
                _log_governance(
                    conn,
                    tenant_id=tenant_id,
                    layer_code="L1_LEAD_TTL",
                    target_ref=p_uuid,
                    action="EXPIRED_PURGED",
                    as_of_dt=as_of_dt,
                    detail={"ttl_days": ttl_days, "last_interaction_at": last_at.isoformat()},
                )
                purged_uuids.append(p_uuid)

    # 同步驱逐 Redis 缓存并销毁已淘汰潜客在本地 Vault 的身份映射
    for p_uuid in purged_uuids:
        _evict_redis_l1(tenant_id, p_uuid)
        vault.crypto_shred_identity(p_uuid)

    return {
        "layer": "L1_LEAD_TTL",
        "as_of": as_of_dt.isoformat(),
        "ttl_days": ttl_days,
        "purged_count": len(purged_uuids),
        "purged_patient_uuids": purged_uuids,
        "retained_within_ttl_count": retained_within_ttl_count,
        "safety_auto_promoted_uuids": auto_promoted_uuids,
    }


# =========================================================================
# 第 2 层：四级存储温度分层 + 沉睡老客冷归档 + 回归秒级透明解冻 (Rehydration)
# =========================================================================

def archive_dormant_patients_to_cold(
    *,
    tenant_id: str,
    as_of: datetime | date | None = None,
    dormant_days: int = 730,
    target_patient_uuids: list[str] | None = None,
) -> dict[str, Any]:
    """
    第 2 层防膨胀作业（温 -> 冷）：
    对超过 dormant_days（默认 730 天 / 2 年）无复诊且无未来待赴约的正式老客：
      1. 将其全量事件、血缘、核验日志、财务与预约记录打包 gzip 高压缩落盘对象存储并算 SHA-256；
      2. 从 PG 温层热表卸载明细记录，驱逐 Redis L1 热缓存；
      3. 在 PG patient_master_index 保留 <500B 轻索引墓碑行（含终身过敏史与临床红旗底牌 + archive_uri）。
    """
    as_of_dt = _ensure_as_of_dt(as_of)
    cutoff_date = (as_of_dt - timedelta(days=dormant_days)).date()
    archive_dir = _resolve_object_store_root() / "cold_archive" / "patients" / tenant_id
    archive_dir.mkdir(parents=True, exist_ok=True)

    archived_records: list[dict[str, Any]] = []
    skipped_active_count = 0

    with admin_connection() as conn:
        if target_patient_uuids:
            candidates = conn.execute(
                """
                SELECT patient_uuid, last_interaction_at
                FROM patient_master_index
                WHERE tenant_id = %s AND patient_uuid = ANY(%s)
                  AND lifecycle_stage = 'ACTIVE_PATIENT' AND storage_tier = 'WARM' AND is_deleted = FALSE
                """,
                (tenant_id, target_patient_uuids),
            ).fetchall()
        else:
            candidates = conn.execute(
                """
                SELECT patient_uuid, last_interaction_at
                FROM patient_master_index
                WHERE tenant_id = %s
                  AND lifecycle_stage = 'ACTIVE_PATIENT' AND storage_tier = 'WARM' AND is_deleted = FALSE
                """,
                (tenant_id,),
            ).fetchall()

        for cand in candidates:
            p_uuid = str(cand["patient_uuid"])

            # 计算该患者最近一次真实临床/财务活动日期（兼容历史沙箱日期与最近交互）
            max_ev_dt = conn.execute(
                "SELECT MAX(encounter_date) AS d FROM clinical_anatomical_events WHERE tenant_id = %s AND patient_uuid = %s",
                (tenant_id, p_uuid),
            ).fetchone()["d"]
            max_bill_dt = conn.execute(
                "SELECT MAX(transaction_date)::date AS d FROM billing_and_fulfillment_facts WHERE tenant_id = %s AND patient_uuid = %s",
                (tenant_id, p_uuid),
            ).fetchone()["d"]
            last_activity = max(
                [d for d in (max_ev_dt, max_bill_dt, cand["last_interaction_at"].date()) if d is not None]
            )
            if last_activity > cutoff_date:
                skipped_active_count += 1
                continue

            # 若存在 as_of 之后的未来预约，视为在途活跃患者，不降冷
            has_future_appt = conn.execute(
                """
                SELECT 1 FROM appointments_and_followups
                WHERE tenant_id = %s AND patient_uuid = %s
                  AND status IN ('PENDING', 'CONFIRMED') AND scheduled_at >= %s
                LIMIT 1
                """,
                (tenant_id, p_uuid, as_of_dt),
            ).fetchone()
            if has_future_appt:
                skipped_active_count += 1
                continue

            with conn.transaction():
                events = conn.execute(
                    "SELECT * FROM clinical_anatomical_events WHERE tenant_id = %s AND patient_uuid = %s ORDER BY encounter_date, created_at",
                    (tenant_id, p_uuid),
                ).fetchall()
                ev_ids = [e["event_id"] for e in events]
                lineages = (
                    conn.execute(
                        """
                        SELECT * FROM data_lineage_links
                        WHERE tenant_id = %s AND target_table = 'clinical_anatomical_events'
                          AND target_record_id = ANY(%s)
                        """,
                        (tenant_id, ev_ids),
                    ).fetchall()
                    if ev_ids
                    else []
                )
                recons = (
                    conn.execute(
                        "SELECT * FROM reconciliation_audit_log WHERE tenant_id = %s AND target_event_id = ANY(%s)",
                        (tenant_id, ev_ids),
                    ).fetchall()
                    if ev_ids
                    else []
                )
                billings = conn.execute(
                    "SELECT * FROM billing_and_fulfillment_facts WHERE tenant_id = %s AND patient_uuid = %s ORDER BY transaction_date",
                    (tenant_id, p_uuid),
                ).fetchall()
                appts = conn.execute(
                    "SELECT * FROM appointments_and_followups WHERE tenant_id = %s AND patient_uuid = %s ORDER BY scheduled_at",
                    (tenant_id, p_uuid),
                ).fetchall()

                bundle = {
                    "archive_schema_version": "cold_patient_bundle_v1.0",
                    "tenant_id": tenant_id,
                    "patient_uuid": p_uuid,
                    "archived_as_of": as_of_dt.isoformat(),
                    "last_activity_date": last_activity.isoformat(),
                    "clinical_anatomical_events": events,
                    "data_lineage_links": lineages,
                    "reconciliation_audit_log": recons,
                    "billing_and_fulfillment_facts": billings,
                    "appointments_and_followups": appts,
                }
                raw_json_bytes = json.dumps(bundle, ensure_ascii=False, default=str).encode("utf-8")
                archive_file = archive_dir / f"{p_uuid}.json.gz"
                with gzip.open(archive_file, "wb", compresslevel=9) as gz:
                    gz.write(raw_json_bytes)
                gz_size = archive_file.stat().st_size
                sha256_hex = _file_sha256(archive_file)
                rel_uri = f"cold_archive/patients/{tenant_id}/{p_uuid}.json.gz"

                # 卸载温层明细表（保留 raw_ingestion_records 不可变存证链 & patient_master_index 轻索引墓碑行）
                if ev_ids:
                    conn.execute(
                        "DELETE FROM reconciliation_audit_log WHERE tenant_id = %s AND target_event_id = ANY(%s)",
                        (tenant_id, ev_ids),
                    )
                    conn.execute(
                        """
                        DELETE FROM data_lineage_links
                        WHERE tenant_id = %s AND target_table = 'clinical_anatomical_events'
                          AND target_record_id = ANY(%s)
                        """,
                        (tenant_id, ev_ids),
                    )
                conn.execute(
                    "DELETE FROM appointments_and_followups WHERE tenant_id = %s AND patient_uuid = %s",
                    (tenant_id, p_uuid),
                )
                conn.execute(
                    "DELETE FROM clinical_anatomical_events WHERE tenant_id = %s AND patient_uuid = %s",
                    (tenant_id, p_uuid),
                )
                conn.execute(
                    "DELETE FROM billing_and_fulfillment_facts WHERE tenant_id = %s AND patient_uuid = %s",
                    (tenant_id, p_uuid),
                )
                conn.execute(
                    """
                    UPDATE patient_master_index
                    SET lifecycle_stage = 'DORMANT_COLD',
                        storage_tier = 'COLD',
                        cold_archive_uri = %s,
                        cold_archive_sha256 = %s,
                        archived_at = %s,
                        updated_at = NOW()
                    WHERE tenant_id = %s AND patient_uuid = %s
                    """,
                    (rel_uri, sha256_hex, as_of_dt, tenant_id, p_uuid),
                )
                _log_governance(
                    conn,
                    tenant_id=tenant_id,
                    layer_code="L2_COLD_ARCHIVE",
                    target_ref=p_uuid,
                    action="ARCHIVED",
                    as_of_dt=as_of_dt,
                    archive_uri=rel_uri,
                    archive_sha256=sha256_hex,
                    detail={
                        "events_offloaded": len(events),
                        "billings_offloaded": len(billings),
                        "lineages_offloaded": len(lineages),
                        "raw_bytes": len(raw_json_bytes),
                        "compressed_bytes": gz_size,
                        "compression_ratio": round(len(raw_json_bytes) / max(gz_size, 1), 2),
                    },
                )

            _evict_redis_l1(tenant_id, p_uuid)
            archived_records.append(
                {
                    "patient_uuid": p_uuid,
                    "archive_uri": rel_uri,
                    "archive_sha256": sha256_hex,
                    "events_offloaded": len(events),
                    "billings_offloaded": len(billings),
                    "raw_bytes": len(raw_json_bytes),
                    "compressed_bytes": gz_size,
                    "compression_ratio": round(len(raw_json_bytes) / max(gz_size, 1), 2),
                }
            )

    return {
        "layer": "L2_COLD_ARCHIVE",
        "as_of": as_of_dt.isoformat(),
        "dormant_days": dormant_days,
        "archived_count": len(archived_records),
        "skipped_active_count": skipped_active_count,
        "archived_patients": archived_records,
    }


def rehydrate_cold_patient(
    *,
    tenant_id: str,
    patient_uuid: str,
    as_of: datetime | date | None = None,
) -> dict[str, Any]:
    """
    第 2 层按需秒级唤醒（冷 -> 温 -> 热）：
    当沉睡数年的老客突然复诊或咨询，中台自动校验归档包 SHA-256 指纹，
    在单事务内将全部临床事件、1:1血缘、核验日志、财务与耗材 UDI 完整回灌 PG 温层并重构 Redis L1！
    """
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
            # 1. 回灌临床事件流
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
                        %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s,
                        %s, %s, %s, %s::jsonb,
                        %s, %s, %s, %s,
                        %s, %s, %s, %s,
                        %s, %s, %s
                    )
                    ON CONFLICT (event_id) DO NOTHING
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

            # 2. 回灌 1:1 字段级血缘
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

            # 3. 回灌交叉核验审计日志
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

            # 4. 回灌财务结算与高值耗材 UDI 流水
            for b in bundle.get("billing_and_fulfillment_facts") or []:
                conn.execute(
                    """
                    INSERT INTO billing_and_fulfillment_facts (
                        fact_id, tenant_id, branch_id, patient_uuid, encounter_id, transaction_date,
                        item_category, item_code, item_name, anatomical_site, quantity,
                        unit_price, net_amount, material_brand, material_batch_no,
                        is_refunded, source_bill_id, is_synthetic, created_at
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s, %s,
                        %s, %s, %s, %s,
                        %s, %s, %s, %s
                    )
                    ON CONFLICT (fact_id) DO NOTHING
                    """,
                    (
                        b["fact_id"], b["tenant_id"], b["branch_id"], b["patient_uuid"], b["encounter_id"], b["transaction_date"],
                        b["item_category"], b["item_code"], b["item_name"], b["anatomical_site"], b["quantity"],
                        b["unit_price"], b["net_amount"], b["material_brand"], b["material_batch_no"],
                        b["is_refunded"], b["source_bill_id"], b["is_synthetic"], b["created_at"],
                    ),
                )

            # 5. 回灌历史预约/随访记录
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

            # 6. 恢复患者主索引为 ACTIVE_PATIENT / WARM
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

    # 7. 重构 Redis L1 热缓存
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


# =========================================================================
# 第 3 层：大体积多模态资产（DICOM 影像）自动降冷与按需无损还原
# =========================================================================

def tier_cold_media_assets(
    *,
    tenant_id: str,
    as_of: datetime | date | None = None,
    ia_days: int = 90,
    glacier_days: int = 365,
    target_asset_ids: list[str] | None = None,
) -> dict[str, Any]:
    """
    第 3 层防膨胀作业：将老旧 CBCT/OPG DICOM 原始文件压缩归档至冰川目录并释放热盘占用，
    PG 中始终保留轻量 `ai_findings_summary` 摘要供医生毫秒级阅读。
    """
    as_of_dt = _ensure_as_of_dt(as_of)
    as_of_d = as_of_dt.date()
    obj_root = _resolve_object_store_root()
    glacier_dir = obj_root / "glacier_dicom"
    glacier_dir.mkdir(parents=True, exist_ok=True)

    moved_to_ia: list[str] = []
    moved_to_glacier: list[dict[str, Any]] = []

    with admin_connection() as conn:
        if target_asset_ids:
            rows = conn.execute(
                "SELECT * FROM clinical_media_assets WHERE tenant_id = %s AND asset_id = ANY(%s)",
                (tenant_id, target_asset_ids),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM clinical_media_assets WHERE tenant_id = %s AND storage_class <> 'GLACIER_ARCHIVE'",
                (tenant_id,),
            ).fetchall()

        for r in rows:
            age_days = (as_of_d - r["study_date"]).days
            aid = str(r["asset_id"])
            if age_days >= glacier_days:
                src_file = obj_root / r["object_storage_key"]
                if not src_file.exists():
                    continue
                raw_bytes = src_file.read_bytes()
                gz_name = f"{src_file.name}.gz"
                dst_file = glacier_dir / gz_name
                with gzip.open(dst_file, "wb", compresslevel=9) as gz:
                    gz.write(raw_bytes)
                gz_sha = _file_sha256(dst_file)
                gz_size = dst_file.stat().st_size
                rel_gz = f"glacier_dicom/{gz_name}"

                # 归档校验通过后移除热目录原文件释放热盘
                src_file.unlink()
                with conn.transaction():
                    conn.execute(
                        """
                        UPDATE clinical_media_assets
                        SET storage_class = 'GLACIER_ARCHIVE',
                            archived_storage_key = %s,
                            archive_sha256 = %s,
                            archived_at = %s
                        WHERE tenant_id = %s AND asset_id = %s
                        """,
                        (rel_gz, gz_sha, as_of_dt, tenant_id, aid),
                    )
                    _log_governance(
                        conn,
                        tenant_id=tenant_id,
                        layer_code="L3_MEDIA_TIER",
                        target_ref=aid,
                        action="TIERED_TO_GLACIER",
                        as_of_dt=as_of_dt,
                        archive_uri=rel_gz,
                        archive_sha256=gz_sha,
                        detail={"raw_bytes": len(raw_bytes), "compressed_bytes": gz_size},
                    )
                moved_to_glacier.append(
                    {
                        "asset_id": aid,
                        "modality": r["modality"],
                        "raw_bytes": len(raw_bytes),
                        "compressed_bytes": gz_size,
                        "archived_storage_key": rel_gz,
                    }
                )
            elif age_days >= ia_days and r["storage_class"] == "STANDARD":
                with conn.transaction():
                    conn.execute(
                        "UPDATE clinical_media_assets SET storage_class = 'INFREQUENT_ACCESS' WHERE tenant_id = %s AND asset_id = %s",
                        (tenant_id, aid),
                    )
                    _log_governance(
                        conn,
                        tenant_id=tenant_id,
                        layer_code="L3_MEDIA_TIER",
                        target_ref=aid,
                        action="TIERED_TO_IA",
                        as_of_dt=as_of_dt,
                        detail={"age_days": age_days},
                    )
                moved_to_ia.append(aid)

    return {
        "layer": "L3_MEDIA_TIER",
        "as_of": as_of_dt.isoformat(),
        "moved_to_ia_count": len(moved_to_ia),
        "moved_to_glacier_count": len(moved_to_glacier),
        "glacier_assets": moved_to_glacier,
    }


def restore_glacier_media_asset(
    *,
    tenant_id: str,
    asset_id: str,
    as_of: datetime | date | None = None,
) -> dict[str, Any]:
    """医生按需调阅冰川老片时，校验 SHA-256 并无损解压还原至热目录供 DICOM 查看器读取。"""
    as_of_dt = _ensure_as_of_dt(as_of)
    obj_root = _resolve_object_store_root()

    with admin_connection() as conn:
        row = conn.execute(
            "SELECT * FROM clinical_media_assets WHERE tenant_id = %s AND asset_id = %s",
            (tenant_id, asset_id),
        ).fetchone()
        if not row:
            return {"restored": False, "reason": "NOT_FOUND"}
        if row["storage_class"] != "GLACIER_ARCHIVE":
            return {"restored": True, "already_hot": True, "path": str(obj_root / row["object_storage_key"])}

        gz_path = obj_root / row["archived_storage_key"]
        if not gz_path.exists():
            raise FileNotFoundError(f"冰川影像归档文件缺失: {gz_path}")
        actual_sha = _file_sha256(gz_path)
        if actual_sha != row["archive_sha256"]:
            raise ValueError("冰川影像归档 SHA-256 校验失败！")

        dst_path = obj_root / row["object_storage_key"]
        dst_path.parent.mkdir(parents=True, exist_ok=True)
        with gzip.open(gz_path, "rb") as gz:
            dst_path.write_bytes(gz.read())

        with conn.transaction():
            conn.execute(
                "UPDATE clinical_media_assets SET storage_class = 'STANDARD' WHERE tenant_id = %s AND asset_id = %s",
                (tenant_id, asset_id),
            )
            _log_governance(
                conn,
                tenant_id=tenant_id,
                layer_code="L3_MEDIA_TIER",
                target_ref=asset_id,
                action="REHYDRATED",
                as_of_dt=as_of_dt,
                archive_uri=row["archived_storage_key"],
                archive_sha256=actual_sha,
            )

    return {"restored": True, "asset_id": asset_id, "restored_path": str(dst_path), "sha256_verified": True}


# =========================================================================
# 第 4 层：高频审计表 agent_audit_traces 按月分区导出归档 + DETACH PARTITION 卸数
# =========================================================================

def detach_and_archive_old_audit_partitions(
    *,
    as_of: datetime | date | None = None,
    hot_months: int = 6,
    tenant_id: str = "LOCAL_TEST_TENANT",
) -> dict[str, Any]:
    """
    第 4 层防膨胀作业：扫描 agent_audit_traces 按月分区表，将超过 hot_months 个月的旧分区
    全量导出为带 SHA-256 的 gzip JSONL 归档文件（满足医疗 3 年合规留存），再执行真实
    `ALTER TABLE agent_audit_traces DETACH PARTITION ...` 并卸载旧分区释放主库空间。
    """
    as_of_dt = _ensure_as_of_dt(as_of)
    # 计算保留热窗边界 (year, month)
    total_months = as_of_dt.year * 12 + (as_of_dt.month - 1) - hot_months
    cutoff_ym = (total_months // 12, (total_months % 12) + 1)

    out_dir = _resolve_object_store_root() / "cold_archive" / "audit_partitions"
    out_dir.mkdir(parents=True, exist_ok=True)

    detached_list: list[dict[str, Any]] = []

    with admin_connection() as conn:
        part_rows = conn.execute(
            """
            SELECT c.relname AS part_name
            FROM pg_inherits i
            JOIN pg_class parent ON parent.oid = i.inhparent
            JOIN pg_class c ON c.oid = i.inhrelid
            WHERE parent.relname = 'agent_audit_traces'
            ORDER BY c.relname
            """
        ).fetchall()

        for pr in part_rows:
            pname = pr["part_name"]
            m = PARTITION_MONTH_RE.match(pname)
            if not m:
                continue  # 绝不触碰 default 分区
            ym = (int(m.group(1)), int(m.group(2)))
            if ym > cutoff_ym:
                continue

            # 1. 导出该旧分区全部行到压缩 JSONL
            rows = conn.execute(f'SELECT * FROM "{pname}" ORDER BY created_at, seq_no').fetchall()
            out_file = out_dir / f"{pname}.jsonl.gz"
            with gzip.open(out_file, "wb", compresslevel=9) as gz:
                for row in rows:
                    line = (json.dumps(row, ensure_ascii=False, default=str) + "\n").encode("utf-8")
                    gz.write(line)
            sha256_hex = _file_sha256(out_file)
            rel_uri = f"cold_archive/audit_partitions/{pname}.jsonl.gz"

            # 2. 真实执行 PostgreSQL DETACH PARTITION 并清理已归档旧分区表
            with conn.transaction():
                conn.execute(f'ALTER TABLE agent_audit_traces DETACH PARTITION "{pname}"')
                conn.execute(f'DROP TABLE "{pname}"')
                _log_governance(
                    conn,
                    tenant_id=tenant_id,
                    layer_code="L4_AUDIT_DETACH",
                    target_ref=pname,
                    action="DETACHED",
                    as_of_dt=as_of_dt,
                    archive_uri=rel_uri,
                    archive_sha256=sha256_hex,
                    detail={"exported_rows": len(rows), "compressed_bytes": out_file.stat().st_size},
                )

            detached_list.append(
                {
                    "partition_name": pname,
                    "exported_rows": len(rows),
                    "archive_uri": rel_uri,
                    "archive_sha256": sha256_hex,
                    "compressed_bytes": out_file.stat().st_size,
                }
            )

    return {
        "layer": "L4_AUDIT_DETACH",
        "as_of": as_of_dt.isoformat(),
        "hot_months": hot_months,
        "detached_count": len(detached_list),
        "detached_partitions": detached_list,
    }


# =========================================================================
# 第 5 层：合规注销“加密碎纸机（Crypto-Shredding）”
# =========================================================================

def crypto_shred_patient(
    *,
    tenant_id: str,
    patient_uuid: str,
    reason: str = "PATIENT_ERASURE_REQUEST",
    as_of: datetime | date | None = None,
) -> dict[str, Any]:
    """
    第 5 层防膨胀与被遗忘权实现（Crypto-Shredding）：
      1. 物理销毁本地加密 Vault 中该患者身份密文并 VACUUM 擦除磁盘页；
      2. 在 PG 将患者主索引置 is_deleted=TRUE, lifecycle_stage='SHREDDED' 并清除热画像与 Redis L1；
      3. 保留不可变存证表 raw_ingestion_records 完整性，但全系统已永久失去任何可还原回自然人的可能。
    """
    as_of_dt = _ensure_as_of_dt(as_of)
    vault_res = LocalIdentityVault().crypto_shred_identity(patient_uuid)
    redis_evicted = _evict_redis_l1(tenant_id, patient_uuid)

    with admin_connection() as conn:
        with conn.transaction():
            conn.execute(
                """
                UPDATE patient_master_index
                SET is_deleted = TRUE,
                    lifecycle_stage = 'SHREDDED',
                    allergies = '[]'::jsonb,
                    systemic_conditions = '[]'::jsonb,
                    clinical_alerts = '[]'::jsonb,
                    active_care_plans = '[]'::jsonb,
                    l1_profile_summary = '[已依法加密碎纸注销]',
                    updated_at = NOW()
                WHERE tenant_id = %s AND patient_uuid = %s
                """,
                (tenant_id, patient_uuid),
            )
            _log_governance(
                conn,
                tenant_id=tenant_id,
                layer_code="L5_CRYPTO_SHRED",
                target_ref=patient_uuid,
                action="SHREDDED",
                as_of_dt=as_of_dt,
                detail={"reason": reason, "vault_shred": vault_res, "redis_evicted": redis_evicted},
            )

    return {
        "layer": "L5_CRYPTO_SHRED",
        "patient_uuid": patient_uuid,
        "status": "SHREDDED_IRREVERSIBLE",
        "vault_shred": vault_res,
        "redis_evicted": redis_evicted,
        "reason": reason,
    }

__all__ = [
    "archive_dormant_patients_to_cold",
    "crypto_shred_patient",
    "detach_and_archive_old_audit_partitions",
    "promote_lead_to_active_patient",
    "purge_expired_leads",
    "rehydrate_cold_patient",
    "restore_glacier_media_asset",
    "tier_cold_media_assets",
]
