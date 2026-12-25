"""
5 项确定性多源交叉核验引擎（Cross-Source Reconciliation Engine）。
==================================================================
规则清单（每项评估均落盘 reconciliation_audit_log，全过程可审计）：
  1. BILLING_MATCH       : 临床 × 财务实收对齐 (±3天未退费实收单 +0.25；高值无单且未签字锁死 <=0.50 -> 专克 T-04)
  2. REFUND_REVERSAL     : 退费逆向冲销（同诊次存在 is_refunded=TRUE -> 撤销履约置 SUPERSEDED -> 专克 T-06）
  3. BATCH_MATCH         : 高值耗材 UDI 批次号三源佐证 (+0.15)
  4. MEDIA_CORROBORATION : 同患者近 7 日影像元数据佐证 (+0.10)
  5. TEMPORAL_CONFLICT   : 不可逆临床时空冲突硬拦截（恒牙已核验拔除后禁再现根管/补牙 -> CONFLICT_PENDING -> 专克 T-05）
"""

from __future__ import annotations

import json
from typing import Any

from dental_hub.db import admin_connection
from dental_hub.knowledge.manifest import TRUSTED_ROOT


def _load_procedure_rules() -> dict[str, dict[str, Any]]:
    path = TRUSTED_ROOT / "dicts" / "dental_procedures.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    return {p["code_value"]: p for p in data["procedures"]}


def run_reconciliation(tenant_id: str, *, source_batch_id: str, event_ids=()) -> dict[str, int]:
    """对指定租户的全部临床事件执行 5 项多源交叉核验，更新置信度、状态与在途计划。"""
    proc_rules = _load_procedure_rules()
    stats = {
        "events_evaluated": 0,
        "verified_count": 0,
        "pending_review_count": 0,
        "conflict_pending_count": 0,
        "refund_superseded_count": 0,
        "audit_logs_written": 0,
    }

    with admin_connection() as conn:
        with conn.transaction():
            conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", ("reconcile:"+tenant_id,))
            targets = conn.execute("""
                SELECT DISTINCT l.target_record_id AS id FROM data_lineage_links l
                JOIN raw_ingestion_records r USING (tenant_id,raw_id)
                WHERE l.tenant_id=%s AND l.target_table='clinical_anatomical_events'
                    AND (r.batch_id=%s OR l.target_record_id=ANY(%s::uuid[]))""",
                (tenant_id,source_batch_id,list(event_ids))).fetchall()
            ids = [row["id"] for row in targets]
            if not ids:
                return stats
            conn.execute("""DELETE FROM reconciliation_audit_log WHERE tenant_id=%s
                         AND target_event_id=ANY(%s::uuid[]) AND rule_code NOT LIKE 'AGENT%%'""",(tenant_id,ids))

            events = conn.execute(
                """
                SELECT event_id, patient_uuid, encounter_id, encounter_date, anatomical_site,
                       event_type, standard_code, structured_attributes, verified_by_doctor,
                       source_system
                FROM clinical_anatomical_events
                WHERE tenant_id = %s AND event_id=ANY(%s::uuid[])
                ORDER BY patient_uuid, encounter_date ASC, created_at ASC
                """,
                (tenant_id,ids),
            ).fetchall()

            bills = conn.execute(
                """
                SELECT fact_id, patient_uuid, encounter_id, transaction_date::date AS tx_date,
                       item_category, item_code, anatomical_site, net_amount, material_batch_no, is_refunded
                FROM billing_and_fulfillment_facts
                WHERE tenant_id = %s
                """,
                (tenant_id,),
            ).fetchall()

            media_rows = conn.execute(
                """
                SELECT asset_id, patient_uuid, study_date, modality
                FROM clinical_media_assets
                WHERE tenant_id = %s
                """,
                (tenant_id,),
            ).fetchall()

            # 按患者索引财务与影像记录
            bills_by_patient: dict[str, list[dict]] = {}
            for b in bills:
                bills_by_patient.setdefault(str(b["patient_uuid"]), []).append(b)

            media_by_patient: dict[str, list[dict]] = {}
            for m in media_rows:
                media_by_patient.setdefault(str(m["patient_uuid"]), []).append(m)

            # 追踪每名患者每个恒牙 FDI 牙位发生的不可逆拔除记录: (patient_uuid, site) -> (extract_date, forbidden_codes)
            irreversible_sites: dict[tuple[str, str], tuple[Any, set[str]]] = {}
            # 追踪每名患者的有效在途计划，核验完毕后回写 patient_master_index.active_care_plans
            active_plans_by_patient: dict[str, list[dict[str, Any]]] = {}

            for ev in events:
                stats["events_evaluated"] += 1
                ev_id = ev["event_id"]
                p_uuid = str(ev["patient_uuid"])
                site = ev["anatomical_site"]
                enc_date = ev["encounter_date"]
                attrs = ev["structured_attributes"] or {}
                proc_code = attrs.get("procedure_code") or ""
                proc_meta = proc_rules.get(proc_code, {})
                audit_entries: list[tuple[str, str, float, str]] = []

                # 患者随访自述事件 (Tier 3)：独立定级，置信度上限 0.60，绝不冒充医生诊断
                if ev["event_type"] == "PATIENT_REPORTED":
                    score = 0.60
                    status = "EXTRACTED"
                    audit_entries.append(("PATIENT_SELF_REPORT", "PASS", 0.0, "患者交互自述(Tier 3)，标注PATIENT_REPORTED供医师参考"))
                    conn.execute(
                        """
                        UPDATE clinical_anatomical_events
                        SET confidence_score = %s, verification_status = %s, updated_at = NOW()
                        WHERE event_id = %s
                        """,
                        (score, status, ev_id),
                    )
                    for r_code, outc, delta, msg in audit_entries:
                        conn.execute(
                            """
                            INSERT INTO reconciliation_audit_log (
                                tenant_id, target_event_id, rule_code, outcome, score_delta, detail_message
                            ) VALUES (%s, %s, %s, %s, %s, %s)
                            """,
                            (tenant_id, ev_id, r_code, outc, delta, msg),
                        )
                        stats["audit_logs_written"] += 1
                    continue

                # 基础分：
                # - 医生已签名且属于免单复诊/拆线/检查类操作 (requires_billing_match=False): 0.75
                # - 医生已签名但属于收费/高值操作 (requires_billing_match=True): 0.65（须财务佐证才达 >=0.70）
                # - 未签名自由文本抽取: 0.45
                if ev["verified_by_doctor"]:
                    score = 0.65 if proc_meta.get("requires_billing_match", False) else 0.75
                else:
                    score = 0.45
                verified_by_billing = False
                is_hard_conflict = False
                is_refund_superseded = False

                p_bills = bills_by_patient.get(p_uuid, [])
                # 查找同诊次或 ±3 天同牙位/全口账单
                matched_bills = [
                    b
                    for b in p_bills
                    if (b["encounter_id"] == ev["encounter_id"])
                    or (
                        abs((b["tx_date"] - enc_date).days) <= 3
                        and (b["anatomical_site"] in (site, "00", "ALL") or site in ("00", "ALL"))
                    )
                ]

                # 规则 1：退费逆向冲销（专克 T-06）
                refunded_bills = [b for b in matched_bills if b["is_refunded"]]
                valid_bills = [b for b in matched_bills if not b["is_refunded"]]
                if refunded_bills and not valid_bills:
                    is_refund_superseded = True
                    score = 0.10
                    audit_entries.append(
                        ("REFUND_REVERSAL", "HARD_CONFLICT", -0.55, f"关联收费单已全额退费(encounter={ev['encounter_id']})，撤销履约状态")
                    )

                # 规则 2：解剖时空不可逆冲突硬拦截（专克 T-05）
                key_site = (p_uuid, site)
                if key_site in irreversible_sites and site not in ("00", "ALL"):
                    ext_date, forbidden = irreversible_sites[key_site]
                    if enc_date > ext_date and proc_code in forbidden:
                        is_hard_conflict = True
                        score = 0.00
                        audit_entries.append(
                            (
                                "TEMPORAL_CONFLICT",
                                "HARD_CONFLICT",
                                -1.00,
                                f"牙位 {site} 已于 {ext_date} 核验拔除，硬拦截 {enc_date} 的矛盾操作 {proc_code}",
                            )
                        )

                # 若未命中退费与硬冲突，继续财务/耗材/影像多源加权核验
                if not is_hard_conflict and not is_refund_superseded:
                    # 规则 3：财务实收对齐（专克 T-04；对种植上部戴冠支持回溯同患者同牙位历史 IMPLANT 套餐实收单）
                    package_bills = []
                    if not valid_bills and proc_code == "PROC_IMPLANT_CROWN" and site not in ("00", "ALL"):
                        package_bills = [
                            b
                            for b in p_bills
                            if not b["is_refunded"]
                            and b["item_category"] == "IMPLANT"
                            and b["anatomical_site"] == site
                            and b["tx_date"] <= enc_date
                        ]

                    if valid_bills:
                        verified_by_billing = True
                        score += 0.25
                        audit_entries.append(
                            ("BILLING_MATCH", "PASS", 0.25, f"匹配到 {len(valid_bills)} 条有效实收结算记录，临床与财务一致")
                        )
                    elif package_bills:
                        verified_by_billing = True
                        score += 0.25
                        audit_entries.append(
                            (
                                "PACKAGE_BILLING_BACKTRACE",
                                "PASS",
                                0.25,
                                f"种植戴冠回溯匹配到同牙位({site})历史一期种植套餐实收单({package_bills[0]['tx_date']})",
                            )
                        )
                    elif proc_meta.get("requires_billing_match"):
                        # 高值/核心操作缺乏财务佐证：未签名直接锁定上限 0.45，已签名也降权提示
                        if not ev["verified_by_doctor"]:
                            score = min(score, 0.45)
                        else:
                            score = min(score, 0.65)
                        audit_entries.append(
                            ("MISSING_BILLING_EVIDENCE", "WARN", -0.15, f"操作 {proc_code} 要求财务对齐但未查到有效实收单，降权待核")
                        )

                    # 规则 4：高值耗材 UDI 批号核对
                    batch_bills = [b for b in valid_bills if b.get("material_batch_no")]
                    if batch_bills:
                        score += 0.15
                        audit_entries.append(
                            ("BATCH_MATCH", "PASS", 0.15, f"核验通过高值耗材批次号: {batch_bills[0]['material_batch_no']}")
                        )
                    elif proc_meta.get("requires_material_batch"):
                        score = min(score, 0.50)
                        audit_entries.append(
                            ("MISSING_MATERIAL_BATCH", "WARN", -0.15, f"高值耗材操作 {proc_code} 缺少出库 UDI 批次号记录")
                        )

                    # 规则 5：影像佐证
                    p_media = media_by_patient.get(p_uuid, [])
                    if any(abs((m["study_date"] - enc_date).days) <= 7 for m in p_media):
                        score += 0.10
                        audit_entries.append(("MEDIA_CORROBORATION", "PASS", 0.10, "近 7 日内存在对应影像记录佐证"))

                score = round(max(0.0, min(1.0, score)), 2)

                if is_hard_conflict:
                    status = "CONFLICT_PENDING"
                    stats["conflict_pending_count"] += 1
                elif is_refund_superseded:
                    status = "SUPERSEDED"
                    stats["refund_superseded_count"] += 1
                elif score >= 0.70:
                    status = "VERIFIED"
                    stats["verified_count"] += 1
                else:
                    status = "PENDING_REVIEW"
                    stats["pending_review_count"] += 1

                # 若本次为高置信度不可逆拔除，登记进不可逆黑名单防后续错误记录
                if status == "VERIFIED" and proc_meta.get("is_irreversible") and site not in ("00", "ALL"):
                    irreversible_sites[key_site] = (enc_date, set(proc_meta.get("forbids_subsequent_codes", [])))

                # 更新有效在途长周期计划（仅限 VERIFIED 记录，退费与冲突绝不计入！）
                if status == "VERIFIED":
                    if proc_code == "PROC_IMPLANT_STAGE1":
                        active_plans_by_patient.setdefault(p_uuid, []).append(
                            {"plan_type": "IMPLANT", "site": site, "stage": "STAGE1_POST_OP", "summary": f"{site}种植一期在途({enc_date})"}
                        )
                    elif proc_code == "PROC_IMPLANT_CROWN":
                        # 戴冠完成，移除该牙位在途种植状态
                        active_plans_by_patient[p_uuid] = [
                            p for p in active_plans_by_patient.get(p_uuid, []) if not (p["plan_type"] == "IMPLANT" and p.get("site") == site)
                        ]
                    elif proc_code in ("PROC_ORTHO_ALIGNER_START", "PROC_ORTHO_FOLLOWUP"):
                        # 仅保留最新一条正畸进度
                        existing = [p for p in active_plans_by_patient.get(p_uuid, []) if p["plan_type"] != "ORTHO"]
                        existing.append({"plan_type": "ORTHO", "summary": f"隐形正畸在途(最近复诊{enc_date})"})
                        active_plans_by_patient[p_uuid] = existing

                conn.execute(
                    """
                    UPDATE clinical_anatomical_events
                    SET confidence_score = %s,
                        verification_status = %s,
                        verified_by_billing = %s,
                        updated_at = NOW()
                    WHERE event_id = %s
                    """,
                    (score, status, verified_by_billing, ev_id),
                )

                for r_code, outc, delta, msg in audit_entries:
                    conn.execute(
                        """
                        INSERT INTO reconciliation_audit_log (
                            tenant_id, target_event_id, rule_code, outcome, score_delta, detail_message
                        ) VALUES (%s, %s, %s, %s, %s, %s)
                        """,
                        (tenant_id, ev_id, r_code, outc, delta, msg),
                    )
                    stats["audit_logs_written"] += 1

            # 回写各患者经核验后的真实在途计划
            for p_uuid, plans in active_plans_by_patient.items():
                conn.execute(
                    """
                    UPDATE patient_master_index
                    SET active_care_plans = %s::jsonb, updated_at = NOW()
                    WHERE tenant_id = %s AND patient_uuid = %s
                    """,
                    (json.dumps(plans, ensure_ascii=False), tenant_id, p_uuid),
                )

    return stats
