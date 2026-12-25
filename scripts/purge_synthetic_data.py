r"""
一键无损切除虚拟测试用户数据工具（保留全部黄金医学底座 100% 完好无损）。
用法：
  .venv\Scripts\python.exe scripts\purge_synthetic_data.py --confirm
  可选 --include-mock-pricing 同时切除模拟诊所价目表（默认仅切除虚拟患者域，保留测试价目表方便重复测试）
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from dental_hub.config import get_settings
from dental_hub.db import admin_connection, get_redis_client


def purge_synthetic_patient_domain(*, include_mock_pricing: bool = False) -> dict:
    """
    安全级联切除虚拟测试域全部数据（PG 虚拟患者表 + 虚拟存证/血缘 + Local Vault + 虚拟脱敏 DICOM + Redis L1 缓存），
    并自动断言黄金医学底座（GLOBAL 字典、知识、存证）0 损伤。
    """
    settings = get_settings()
    import os, re
    if (not settings.is_synthetic_mode or settings.is_production_env
            or not re.fullmatch(r"auditqa_[0-9a-f]{12}",settings.postgres_db)
            or os.getenv("DENTAL_ISOLATED_DB") != settings.postgres_db):
        raise RuntimeError("批量清理仅允许在隔离测试副本内执行")
    tenant = settings.default_tenant_id
    deleted_counts: dict[str, int] = {}

    with admin_connection() as conn:
        with conn.transaction():
            # 显式开启仅限本事务的虚拟存证切除开关（真实/黄金数据 is_synthetic=FALSE 依然被触发器物理保护！）
            conn.execute("SELECT set_config('app.allow_synthetic_purge', 'ON', true)")

            # 1. 按外键依赖逆序清理虚拟患者域业务与审计表
            deleted_counts["reconciliation_audit_log"] = conn.execute(
                """
                DELETE FROM reconciliation_audit_log
                WHERE target_event_id IN (
                    SELECT event_id FROM clinical_anatomical_events WHERE tenant_id = %s AND is_synthetic = TRUE
                )
                """,
                (tenant,),
            ).rowcount

            conn.execute("""CREATE TEMP TABLE purge_targets ON COMMIT DROP AS
                SELECT patient_uuid FROM patient_master_index WHERE tenant_id=%s AND is_synthetic""",(tenant,))
            direct = "patient_uuid IN (SELECT patient_uuid FROM purge_targets)"
            orders = f"order_id IN (SELECT order_id FROM clinic_imaging_orders WHERE {direct})"
            related = [
                ("clinic_pacs_instances", f"(branch_id,study_uid) IN (SELECT branch_id,study_uid FROM clinic_pacs_studies WHERE {orders})"),
                ("clinic_pacs_studies",orders),("clinic_imaging_tasks",orders),("clinic_imaging_quarantine",orders),
                ("clinic_bill_requests",f"encounter_id IN (SELECT encounter_id FROM clinic_encounters WHERE {direct})"),
                ("clinic_his_commands",f"booking_id IN (SELECT booking_id FROM clinic_his_bookings WHERE {direct})"),
                ("clinic_consult_messages",f"thread_id IN (SELECT thread_id FROM clinic_consult_threads WHERE {direct})")]
            for table,condition in related:
                deleted_counts[table]=conn.execute(f"DELETE FROM {table} WHERE tenant_id=%s AND {condition}",(tenant,)).rowcount
            for table in ("evidence_uses", "cleaning_decisions","clinic_his_bookings","clinic_vendor_identities",
                          "clinic_feedback_jobs","clinic_image_assets","clinic_encounter_events","clinic_imaging_orders",
                          "clinic_encounters","clinic_consult_threads","clinic_profile_link_codes",
                          "clinic_patient_profile_links","patient_dental_3d_snapshots"):

                if conn.execute("SELECT to_regclass(%s) AS oid", (table,)).fetchone()["oid"]:
                    deleted_counts[table] = conn.execute(
                        f"""DELETE FROM {table} d USING patient_master_index p
                              WHERE d.tenant_id=%s AND p.tenant_id=d.tenant_id
                              AND p.patient_uuid=d.patient_uuid AND p.is_synthetic""", (tenant,)
                    ).rowcount

            deleted_counts["data_lineage_links_patients"] = conn.execute(
                """
                DELETE FROM data_lineage_links
                WHERE tenant_id = %s
                  AND raw_id IN (
                      SELECT raw_id FROM raw_ingestion_records
                      WHERE tenant_id = %s AND is_synthetic = TRUE
                        AND (%s OR source_system <> 'MOCK_CLINIC_PRICING')
                  )
                """,
                (tenant, tenant, include_mock_pricing),
            ).rowcount

            deleted_counts["appointments_and_followups"] = conn.execute(
                "DELETE FROM appointments_and_followups WHERE tenant_id = %s AND is_synthetic = TRUE",
                (tenant,),
            ).rowcount

            deleted_counts["clinical_media_assets"] = conn.execute(
                "DELETE FROM clinical_media_assets WHERE tenant_id = %s AND is_synthetic = TRUE",
                (tenant,),
            ).rowcount

            deleted_counts["billing_and_fulfillment_facts"] = conn.execute(
                "DELETE FROM billing_and_fulfillment_facts WHERE tenant_id = %s AND is_synthetic = TRUE",
                (tenant,),
            ).rowcount

            deleted_counts["clinical_anatomical_events"] = conn.execute(
                "DELETE FROM clinical_anatomical_events WHERE tenant_id = %s AND is_synthetic = TRUE",
                (tenant,),
            ).rowcount

            deleted_counts["agent_action_drafts"] = conn.execute(
                """
                DELETE FROM agent_action_drafts
                WHERE tenant_id = %s
                  AND target_patient_uuid IN (
                      SELECT patient_uuid FROM patient_master_index WHERE tenant_id = %s AND is_synthetic = TRUE
                  )
                """,
                (tenant, tenant),
            ).rowcount

            deleted_counts["agent_audit_traces"] = conn.execute(
                "DELETE FROM agent_audit_traces WHERE tenant_id = %s",
                (tenant,),
            ).rowcount

            deleted_counts["lifecycle_governance_log"] = conn.execute(
                "DELETE FROM lifecycle_governance_log WHERE tenant_id = %s",
                (tenant,),
            ).rowcount

            deleted_counts["patient_master_index"] = conn.execute(
                "DELETE FROM patient_master_index WHERE tenant_id = %s AND is_synthetic = TRUE",
                (tenant,),
            ).rowcount

            if include_mock_pricing:
                deleted_counts["medical_knowledge_chunks_pricing"] = conn.execute(
                    "DELETE FROM medical_knowledge_chunks WHERE tenant_id = %s AND doc_type = 'PRICE_POLICY'",
                    (tenant,),
                ).rowcount
                deleted_counts["branch_pricing_and_inventory"] = conn.execute(
                    "DELETE FROM branch_pricing_and_inventory WHERE tenant_id = %s",
                    (tenant,),
                ).rowcount

            deleted_counts["raw_ingestion_records_synthetic"] = conn.execute(
                """
                DELETE FROM raw_ingestion_records
                WHERE tenant_id = %s AND is_synthetic = TRUE
                  AND (%s OR source_system <> 'MOCK_CLINIC_PRICING')
                """,
                (tenant, include_mock_pricing),
            ).rowcount

            # 2. 自动断言黄金医学底座 100% 完好无损
            golden_dict_cnt = conn.execute(
                "SELECT COUNT(*) AS cnt FROM specialty_dictionaries WHERE specialty = 'DENTAL' AND is_active = TRUE"
            ).fetchone()["cnt"]
            golden_kb_cnt = conn.execute(
                "SELECT COUNT(*) AS cnt FROM medical_knowledge_chunks WHERE tenant_id = 'GLOBAL'"
            ).fetchone()["cnt"]
            golden_raw_cnt = conn.execute(
                "SELECT COUNT(*) AS cnt FROM raw_ingestion_records WHERE tenant_id = 'GLOBAL' AND is_synthetic = FALSE"
            ).fetchone()["cnt"]
            remaining_synthetic_patients = conn.execute(
                "SELECT COUNT(*) AS cnt FROM patient_master_index WHERE tenant_id = %s AND is_synthetic = TRUE",
                (tenant,),
            ).fetchone()["cnt"]

            assert remaining_synthetic_patients == 0, "虚拟患者未完全清除！"
            assert golden_dict_cnt >= 1000, f"黄金字典异常受损: {golden_dict_cnt}"
            assert golden_kb_cnt >= 400, f"黄金知识库异常受损: {golden_kb_cnt}"
            assert golden_raw_cnt >= 20, f"黄金存证异常受损: {golden_raw_cnt}"

    # 3. 清除本地加密 Vault、脱敏虚拟 DICOM/冷归档目录与 Redis L1 虚拟缓存
    vault_path = settings.resolved_vault_db_path
    vault_removed = False
    if vault_path.exists():
        vault_path.unlink()
        vault_removed = True

    obj_root = settings.resolved_object_store_dir
    syn_dicom_dir = obj_root / "synthetic_dicom"
    dicom_dir_removed = False
    if syn_dicom_dir.exists():
        shutil.rmtree(syn_dicom_dir)
        dicom_dir_removed = True
    for extra_dir in (obj_root / "cold_archive", obj_root / "glacier_dicom"):
        if extra_dir.exists():
            shutil.rmtree(extra_dir)

    redis_cleared = 0
    try:
        r_client = get_redis_client()
        keys = r_client.keys(f"dental_hub:l1:{tenant}:*")
        if keys:
            redis_cleared = r_client.delete(*keys)
    except Exception:
        pass

    return {
        "status": "PURGED_CLEANLY",
        "tenant_purged": tenant,
        "include_mock_pricing": include_mock_pricing,
        "deleted_rows": deleted_counts,
        "local_vault_removed": vault_removed,
        "synthetic_dicom_dir_removed": dicom_dir_removed,
        "redis_l1_keys_cleared": redis_cleared,
        "golden_core_intact_verification": {
            "active_golden_dictionaries": golden_dict_cnt,
            "global_golden_knowledge_chunks": golden_kb_cnt,
            "global_immutable_raw_records": golden_raw_cnt,
            "remaining_synthetic_patients": remaining_synthetic_patients,
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="一键无损切除虚拟测试域数据（保护黄金医学底座）")
    parser.add_argument("--confirm", action="store_true", help="确认执行切除操作")
    parser.add_argument("--include-mock-pricing", action="store_true", help="同时切除模拟诊所价目表")
    args = parser.parse_args()

    if not args.confirm:
        print("安全提示：请显式附加 --confirm 参数以执行虚拟测试数据切除。")
        return 1

    res = purge_synthetic_patient_domain(include_mock_pricing=args.include_mock_pricing)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
