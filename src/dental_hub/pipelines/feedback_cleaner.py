"""
Step 8 自主回流与自由文本清洗管线（Agentic Neuro-Symbolic Feedback & Dirty-EMR Cleaner）。
========================================================================================
彻底删除早期硬编码正则与关键词词表，改由中台内置多智能体自主完成语义门控、本体对齐与双时态仲裁，
代码仅保留极简“医疗安全宪法底线”：
  宪法 1：物理丢弃全部 speaker='AGENT' 发言（严防 AI 自举污染）；
  宪法 2：二次脱敏擦除新夹带手机号/身份证，新手机号静默更新本地加密 Vault；
  智能层：AgenticCleaningEngine（Gatekeeper + Grounded Extractor 自修复 + Bi-Temporal Judge）；
  宪法 3：原文字符级 char_span 物理硬核验 + 1:1 不可变存证与血缘绑定 + 患者自述置信度 <=0.60；
  宪法 4：高危警示单调追加（自动剔除否定语境假阳性）+ 即时刷新 L1 热记忆与 Redis 缓存。
"""

from __future__ import annotations

from contextlib import nullcontext

import json
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field

from dental_hub.db import admin_connection, canonical_sha256
from dental_hub.edge_privacy.deidentifier import desensitize_free_text
from dental_hub.edge_privacy.vault import LocalIdentityVault
from dental_hub.config import business_today_iso
from dental_hub.knowledge.terminology import get_dental_core
from dental_hub.memory import refresh_patient_l1_memory
from dental_hub.pipelines.agentic_cleaner import AgenticCleaningEngine, get_agentic_cleaning_engine

from .cleaning_decisions import (
    allow_master_alert,
    grounded_alert,
    is_payment_only,
    profile_excerpt as profile_excerpt,
    quality_summary as quality_summary,
    record_decision,
    record_use as record_use,
)

PIPELINE_VERSION = "agentic_cleaner_v2.2.0"


def resolve_cleaning_verification_contract(
    *,
    speaker_role: str,
    effective_decision: str,
    raw_confidence: float,
    dry_run: bool = False,
) -> dict[str, Any]:
    """兼容历史核验码，以处置结果区分自动留存、隔离与核验入库。"""
    role_upper = (speaker_role or "PATIENT").strip().upper()
    decision_upper = (effective_decision or "ACCEPT_NEW").strip().upper()
    conf = float(raw_confidence)
    if role_upper == "PATIENT":
        conf = min(conf, 0.60)
    conf = round(max(0.0, min(1.0, conf)), 2)

    if decision_upper in ("NOOP", "DUPLICATE_NOOP"):
        return {
            "verification_status": "NOOP",
            "cleaning_outcome": "DEDUPLICATED" if decision_upper == "DUPLICATE_NOOP" else "IGNORED",
            "effective_confidence": conf,
            "needs_manual_review": False,
            "verified_by_doctor": False,
            "review_status_label": "重复记录 · Agent 已自动去重" if decision_upper == "DUPLICATE_NOOP" else "低信号记录 · Agent 已自动过滤",
        }
    if decision_upper == "CONFLICT_PENDING":
        return {
            "verification_status": "CONFLICT_PENDING",
            "cleaning_outcome": "CONFLICT_ISOLATED",
            "effective_confidence": conf,
            "needs_manual_review": False,
            "verified_by_doctor": False,
            "review_status_label": "历史事实冲突 · Agent 已自动隔离归档",
        }
    if role_upper == "PATIENT":
        return {
            "verification_status": "PENDING_REVIEW",
            "cleaning_outcome": "PATIENT_REPORTED",
            "effective_confidence": conf,
            "needs_manual_review": False,
            "verified_by_doctor": False,
            "review_status_label": "患者自述 · Agent 已自动归档（置信度封顶 0.60）",
        }
    if role_upper == "DOCTOR" and conf >= 0.70:
        return {
            "verification_status": "VERIFIED",
            "cleaning_outcome": "VERIFIED",
            "effective_confidence": conf,
            "needs_manual_review": False,
            "verified_by_doctor": True,
            "review_status_label": "医生记录 · Agent 自动核验预演（未写库）" if dry_run else "医生记录 · Agent 已自动核验入库",
        }
    return {
        "verification_status": "PENDING_REVIEW",
        "cleaning_outcome": "EVIDENCE_ISOLATED",
        "effective_confidence": conf,
        "needs_manual_review": False,
        "verified_by_doctor": False,
        "review_status_label": "证据不足 · Agent 已自动隔离归档",
    }


class FeedbackMessage(BaseModel):
    message_id: str | None = None
    speaker: str = Field(..., description="说话人角色: DOCTOR / PATIENT / AGENT / CLINIC_STAFF")
    text: str = Field(..., min_length=1)


class AgentFeedbackPayload(BaseModel):
    tenant_id: str = "LOCAL_TEST_TENANT"
    branch_id: str = "BRANCH_DEMO_01"
    patient_uuid: str
    trace_id: str = Field(default_factory=lambda: str(uuid4()))
    source_channel: str = Field(default="AGENT_PATIENT_FOLLOWUP")
    interaction_date: str = Field(default_factory=business_today_iso)
    doctor_id: str | None = None
    messages: list[FeedbackMessage]
    is_synthetic: bool = True


def _load_patient_cleaning_context(
    conn,
    *,
    tenant_id: str,
    patient_uuid: str,
    branch_id: str | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """加载患者近期临床时间轴、既有高危警示与财务摘要，供内置清洗与双时态仲裁智能体自主判断。"""
    history_rows = conn.execute(
        """
        SELECT event_id, encounter_date, anatomical_site, event_type, standard_code,
               raw_description, verification_status, confidence_score
        FROM clinical_anatomical_events
        WHERE tenant_id = %s AND patient_uuid = %s AND (%s::text IS NULL OR branch_id=%s)
          AND verification_status IN ('VERIFIED', 'EXTRACTED', 'PENDING_REVIEW', 'CONFLICT_PENDING')
        ORDER BY encounter_date ASC, created_at ASC
        """,
        (tenant_id, patient_uuid,branch_id,branch_id),
    ).fetchall()

    pmi_row = conn.execute(
        "SELECT allergies, clinical_alerts FROM patient_master_index WHERE tenant_id = %s AND patient_uuid = %s AND (%s::text IS NULL OR primary_branch_id=%s)",
        (tenant_id, patient_uuid,branch_id,branch_id),
    ).fetchone()
    existing_alerts: list[dict[str, Any]] = []
    if pmi_row:
        for al in list(pmi_row["allergies"] or []):
            existing_alerts.append({"type": "ALLERGY", **al})
        existing_alerts.extend(list(pmi_row["clinical_alerts"] or []))

    bill_rows = conn.execute(
        """
        SELECT encounter_id, transaction_date::date AS tx_date, item_category,
               item_name, anatomical_site, net_amount, is_refunded
        FROM billing_and_fulfillment_facts
        WHERE tenant_id = %s AND patient_uuid = %s AND (%s::text IS NULL OR branch_id=%s)
        ORDER BY transaction_date DESC
        LIMIT 8
        """,
        (tenant_id, patient_uuid,branch_id,branch_id),
    ).fetchall()
    billing_summary = [
        {
            "encounter_id": b["encounter_id"],
            "tx_date": str(b["tx_date"]),
            "category": b["item_category"],
            "item_name": b["item_name"],
            "site": b["anatomical_site"],
            "net_amount": float(b["net_amount"]),
            "is_refunded": bool(b["is_refunded"]),
        }
        for b in bill_rows
    ]
    return list(history_rows), existing_alerts, billing_summary


from .evidence import local_description
from .feedback_facts import Fact, extract_fact, patient_facts


def _judge_fact(payload, role_upper, fact, outcome, verdict, history_rows):
    ext = outcome.extraction
    clean_text = fact.text
    sites = ext.anatomical_sites or ["00"]
    ev_type = "PATIENT_REPORTED" if role_upper == "PATIENT" else ext.event_type
    std_code = next(iter(ext.procedure_codes or ext.diagnosis_codes), None)
    reason = outcome.judgement.reasoning if outcome.judgement else ext.decision_reason
    if verdict != outcome.effective_decision:
        reason = "无同日同牙位等价事实，独立保留待核实自述"
    if outcome.evidence_invalid or (verdict != "NOOP" and not (
            ext.evidence_quote and outcome.char_start is not None and outcome.char_end is not None
            and 0 <= outcome.char_start < outcome.char_end <= len(clean_text)
            and clean_text[outcome.char_start:outcome.char_end] == ext.evidence_quote)):
        return "NOOP", {"cleaning_outcome": "EVIDENCE_ISOLATED"}, "经修复仍与原文证据不符"

    raw_conf = outcome.judgement.adjusted_confidence if outcome.judgement is not None else ext.confidence
    # Rust `dental-guard` 双时态确定性硬仲裁：兜底拦住不可逆时空冲突（如已拔除再补牙）与低权威越权
    core = get_dental_core()
    rust_guard_reason: str | None = None
    if core is not None and verdict not in {"CONFLICT_PENDING", "NOOP", "DUPLICATE_NOOP"}:
        existing_payload = [
            {
                "event_id": str(h.get("event_id") or ""),
                "patient_uuid": payload.patient_uuid,
                "fdi_code": str(h.get("anatomical_site") or ""),
                "event_type": str(h.get("event_type") or ""),
                "standard_code": h.get("standard_code"),
                "raw_description": str(h.get("raw_description") or ""),
                "encounter_date": str(h.get("encounter_date") or ""),
                "content_hash": "",
                "verification_status": str(h.get("verification_status") or ""),
                "confidence_score": float(h.get("confidence_score") or 0.0),
            }
            for h in history_rows
        ]
        existing_json = json.dumps(existing_payload, ensure_ascii=False)
        for site_cand in sites:
            if site_cand == "00":
                continue
            incoming_json = json.dumps(
                {
                    "patient_uuid": payload.patient_uuid,
                    "fdi_code": site_cand,
                    "event_type": ev_type,
                    "standard_code": std_code,
                    "raw_description": local_description(clean_text, site_cand),
                    "encounter_date": payload.interaction_date,
                    "content_hash": canonical_sha256({"site": site_cand, "text": clean_text, "role": role_upper}),
                    "speaker_role": role_upper,
                    "verification_status": "VERIFIED" if role_upper == "DOCTOR" else "PENDING_REVIEW",
                    "confidence_score": float(raw_conf),
                },
                ensure_ascii=False,
            )
            j_rust = core.judge_bitemporal_conflict(incoming_json, existing_json)
            if j_rust.get("decision") == "CONFLICT_ISOLATE":
                # 单纯主观症状没有声明牙位状态改变。
                if fact.kind == "SYMPTOM" and j_rust.get("incoming_condition") == "SUSPECTED":
                    continue
                verdict = "CONFLICT_PENDING"
                raw_conf = min(float(raw_conf), 0.25)
                rust_guard_reason = str(j_rust.get("reason") or "Rust 双时态仲裁检测到不可逆历史冲突")
                break

    contract = resolve_cleaning_verification_contract(
        speaker_role=role_upper, effective_decision=verdict, raw_confidence=raw_conf,
    )
    return verdict, contract, rust_guard_reason or reason


class CleaningService:
    """主动回流和已存证的增量输入使用同一事务、去重、证据和权威规则。"""
    @staticmethod
    def consume(raw, tenant, branch, patient, date, doctor, text, engine):
        payload = AgentFeedbackPayload(tenant_id=tenant,branch_id=branch, patient_uuid=patient,
            trace_id=str(raw["raw_id"]), doctor_id=doctor, source_channel=raw["source_system"],
            is_synthetic=raw["is_synthetic"], interaction_date=date,
            messages=[FeedbackMessage(message_id=str(raw["raw_id"]),speaker=raw["speaker_role"],text=text)])
        return process_agent_feedback(payload, engine=engine, existing_raw=raw)


def process_agent_feedback(
    payload: AgentFeedbackPayload,
    *,
    engine: AgenticCleaningEngine | None = None,
    force_judge: bool = False,
    existing_raw=None,
    connection=None,
) -> dict[str, Any]:
    """执行自主多 Agent 清洗、防自举过滤、双时态仲裁、精确原文溯源落盘与 L1 热刷新。"""
    cleaner = engine or get_agentic_cleaning_engine()
    vault = LocalIdentityVault()
    batch_id = uuid4()

    pii_restored = vault.restore_pii_for_delivery(payload.patient_uuid) or {}
    known_names = [pii_restored["full_name"]] if pii_restored.get("full_name") else []
    known_addrs = [pii_restored["address"]] if pii_restored.get("address") else []

    dropped_agent_msgs = 0
    skipped_low_signal_msgs = 0
    deduplicated_events_count = 0
    superseded_events_count = 0
    conflicts_flagged_count = 0
    vault_phones_updated: list[str] = []
    events_created: list[str] = []
    new_alerts_added: list[dict[str, Any]] = []
    agentic_decisions: list[dict[str, Any]] = []

    with (nullcontext(connection) if connection is not None else admin_connection()) as conn:
        with conn.transaction():
            def record_ignored(index: int, role: str, outcome: str, reason: str) -> None:
                record_decision(conn, payload, key, outcome, PIPELINE_VERSION, existing_raw["raw_id"] if existing_raw else None)
                if existing_raw:
                    return
                entry = {
                    "branch_id": payload.branch_id,
                    "patient_uuid": payload.patient_uuid,
                    "interaction_date": payload.interaction_date,
                    "source_channel": payload.source_channel,
                    "speaker_role": role,
                    "cleaning_outcome": outcome,
                    "reason": reason,
                }
                conn.execute(
                    """
                    INSERT INTO raw_ingestion_records (
                        batch_id, tenant_id, source_system, authority_tier, speaker_role,
                        source_record_id, desensitized_payload, payload_sha256, is_synthetic
                    ) VALUES (%s, %s, 'AGENT_CLEANING_LOG', 3, 'SYSTEM', %s, %s::jsonb, %s, %s)
                    ON CONFLICT (tenant_id, source_system, source_record_id, payload_sha256) DO NOTHING
                    """,
                    (batch_id, payload.tenant_id, f"{payload.trace_id}-decision-{index}",
                     json.dumps(entry, ensure_ascii=False), canonical_sha256(entry), payload.is_synthetic),
                )

            history_rows, existing_alerts_ctx, billing_summary = _load_patient_cleaning_context(
                conn, tenant_id=payload.tenant_id, patient_uuid=payload.patient_uuid, branch_id=payload.branch_id
            )

            for idx, msg in enumerate(payload.messages):
                key = msg.message_id or f"{payload.trace_id}-msg-{idx}"
                scope = (payload.tenant_id, payload.branch_id, payload.patient_uuid, key)
                conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", ("|".join(scope),))
                if conn.execute("""SELECT 1 FROM cleaning_decisions WHERE tenant_id=%s
                        AND branch_id=%s AND patient_uuid=%s AND source_key=%s""", scope).fetchone():
                    deduplicated_events_count += 1
                    continue
                role_upper = msg.speaker.strip().upper()
                # 宪法底线 1：严防 AI 自举污染，物理丢弃 AGENT 发言
                if role_upper == "AGENT":
                    dropped_agent_msgs += 1
                    record_ignored(idx, role_upper, "IGNORED", "排除 Agent 生成的内容，防止回流污染")
                    continue
                if not conn.execute("""SELECT 1 FROM patient_master_index WHERE tenant_id=%s
                        AND primary_branch_id=%s AND patient_uuid=%s AND NOT is_deleted""", scope[:3]).fetchone():
                    record_ignored(idx,role_upper,"EVIDENCE_ISOLATED","患者归属与来源门店不一致")
                    skipped_low_signal_msgs+=1
                    continue
                if role_upper not in ("DOCTOR", "PATIENT", "CLINIC_STAFF"):
                    continue

                # 宪法底线 2：二次脱敏擦除新夹带手机号/身份证并静默更新加密 Vault
                deid = desensitize_free_text(msg.text, known_names=known_names, known_addresses=known_addrs)
                if connection is None:
                    for new_phone in deid.extracted_phones:
                        if vault.update_contact_phone(payload.patient_uuid, new_phone):
                            vault_phones_updated.append(new_phone)

                # 原文坐标以整段脱敏消息为准，首尾空白也计入位置。
                clean_text = deid.cleaned_text
                if is_payment_only(clean_text):
                    skipped_low_signal_msgs += 1
                    record_ignored(idx, role_upper, "IGNORED", "支付自述仅可查账，不作为付款凭证或诊疗事实")
                    continue
                if not clean_text.strip():
                    skipped_low_signal_msgs += 1
                    record_ignored(idx, role_upper, "IGNORED", "脱敏后无可处理内容")
                    continue

                # 宪法底线 2.5：同患者同日同角色一字不差原文物理幂等去重（防接口重试刷屏且零 Token 浪费；
                # 异词同义的语义重复仍由下方内置 Bi-Temporal Judge Agent 自主识别为 DUPLICATE_NOOP）
                exact_dup = conn.execute(
                    """
                    SELECT event_id, anatomical_site FROM clinical_anatomical_events
                    WHERE tenant_id = %s AND patient_uuid = %s
                      AND branch_id = %s AND encounter_date = %s
                      AND (raw_description = %s OR structured_attributes->>'input_hash' = %s)
                      AND structured_attributes->>'speaker_role' = %s
                      AND verification_status <> 'SUPERSEDED'
                    LIMIT 1
                    """,
                    (payload.tenant_id, payload.patient_uuid, payload.branch_id, payload.interaction_date, clean_text, canonical_sha256(clean_text), role_upper),
                ).fetchone()
                if exact_dup and role_upper != "PATIENT":
                    deduplicated_events_count += 1
                    record_ignored(idx, role_upper, "DEDUPLICATED", "与同一患者当日同来源角色的原文相同")
                    continue

                facts = patient_facts(clean_text) if role_upper == "PATIENT" else [Fact(clean_text)]
                if exact_dup and len(facts) == 1:
                    facts[0].duplicate_of = str(exact_dup["event_id"])
                    facts[0].sites = (exact_dup["anatomical_site"],)
                prepared = []
                details = []
                for fact in facts:
                    outcome, verdict = extract_fact(
                        fact, cleaner, speaker_role=role_upper, interaction_date=payload.interaction_date,
                        source_channel=payload.source_channel, patient_history=history_rows,
                        existing_alerts=existing_alerts_ctx, billing_summary=billing_summary,
                        force_judge=force_judge,
                    )
                    ext = outcome.extraction
                    verdict, contract, reason = _judge_fact(payload, role_upper, fact, outcome, verdict, history_rows)
                    disposition = contract["cleaning_outcome"]
                    details.append({
                        "kind": fact.kind, "outcome": disposition, "reason": reason,
                        "char_start": fact.start, "char_end": fact.start + len(fact.text),
                        "evidence_quote": fact.text, "sites": ext.anatomical_sites,
                        "duplicate_of": fact.duplicate_of,
                    })
                    agentic_decisions.append(
                        {
                            "message_index": idx,
                            "speaker": role_upper,
                            "fact_kind": fact.kind,
                            "char_start": fact.start,
                            "char_end": fact.start + len(fact.text),
                            "gate_decision": ext.decision,
                            "effective_verdict": verdict,
                            "reason": reason,
                            "sites": ext.anatomical_sites,
                            "diagnosis_codes": ext.diagnosis_codes,
                            "procedure_codes": ext.procedure_codes,
                            "clinical_signs": ext.clinical_signs,
                            "extractor_model": outcome.extractor_model,
                            "judge_model": outcome.judge_model,
                            "repair_attempts": outcome.repair_attempts,
                            "tokens": outcome.total_tokens,
                            "latency_ms": outcome.total_latency_ms,
                        }
                    )
                    if disposition == "DEDUPLICATED":
                        deduplicated_events_count += 1
                    if contract.get("verification_status") not in (None, "NOOP"):
                        prepared.append((len(details), fact, outcome, verdict, contract, reason))

                outcomes = {item["outcome"] for item in details}
                # 每条输入只记一次决策；单项冲突不能遮蔽同源可用自述。
                priority = ("VERIFIED", "PATIENT_REPORTED", "CONFLICT_ISOLATED",
                            "EVIDENCE_ISOLATED", "DEDUPLICATED", "IGNORED")
                summary = next(status for status in priority if status in outcomes)
                if not prepared and summary != "DEDUPLICATED":
                    skipped_low_signal_msgs += 1

                tier = 2 if role_upper == "DOCTOR" else 3
                source_rec_id = f"{payload.trace_id}-msg-{idx}"

                bronze_obj = {
                    "trace_id": payload.trace_id,
                    "patient_uuid": payload.patient_uuid,
                    "speaker_role": role_upper,
                    "source_channel": payload.source_channel,
                    "interaction_date": payload.interaction_date,
                    "cleaned_text": clean_text,
                    "message_id": msg.message_id,
                    "fact_decisions": details,
                }
                raw_sha = canonical_sha256(bronze_obj)
                if existing_raw:
                    raw_row = existing_raw
                    raw_sha = raw_row["payload_sha256"]
                    source_rec_id = raw_row["source_record_id"]
                else:
                    raw_row = conn.execute(
                        """
                        INSERT INTO raw_ingestion_records (
                            batch_id, tenant_id, source_system, authority_tier, speaker_role,
                            source_record_id, desensitized_payload, payload_sha256, is_synthetic
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s)
                        ON CONFLICT (tenant_id, source_system, source_record_id, payload_sha256)
                        DO NOTHING
                        RETURNING raw_id
                        """,
                        (
                            batch_id,
                            payload.tenant_id,
                            payload.source_channel,
                            tier,
                            role_upper,
                            source_rec_id,
                            json.dumps(bronze_obj, ensure_ascii=False),
                            raw_sha,
                            payload.is_synthetic,
                        ),
                    ).fetchone()
                if not raw_row:
                    continue
                raw_id = raw_row["raw_id"]
                record_decision(conn, payload, key, summary, PIPELINE_VERSION, raw_id)
                original_source_id = source_rec_id
                seen_sites = set()
                for fact_no, fact, outcome, verdict, contract, reason in prepared:
                    ext = outcome.extraction
                    sites = ext.anatomical_sites or ["00"]
                    ev_type = "PATIENT_REPORTED" if role_upper == "PATIENT" else ext.event_type
                    std_code = next(iter(ext.procedure_codes or ext.diagnosis_codes), None)
                    final_conf = float(contract["effective_confidence"])
                    v_status = str(contract["verification_status"])
                    disposition = contract["cleaning_outcome"]
                    source_rec_id = original_source_id
                    if seen_sites.intersection(sites):
                        source_rec_id = f"{original_source_id[:110]}:fact:{fact_no}"
                    seen_sites.update(sites)
                    clean_text = fact.text

                    # 自动演进不得用患者自述或低证据结果替代已核验事实。
                    if verdict == "EVOLVE_SUPERSEDE" and outcome.judgement and disposition in {"VERIFIED", "PATIENT_REPORTED"}:
                        for old_eid in outcome.judgement.superseded_event_ids:
                            upd = conn.execute(
                                """
                                UPDATE clinical_anatomical_events
                                SET verification_status = 'SUPERSEDED', updated_at = NOW()
                                WHERE tenant_id = %s AND patient_uuid = %s AND branch_id = %s AND event_id = %s
                                  AND ((%s = 'VERIFIED' AND verification_status = 'VERIFIED')
                                    OR (%s = 'PATIENT_REPORTED' AND event_type = 'PATIENT_REPORTED'
                                        AND verification_status IN ('PENDING_REVIEW', 'EXTRACTED')
                                        AND verified_by_doctor IS NOT TRUE AND verified_by_billing IS NOT TRUE))
                                RETURNING event_id
                                """,
                                (payload.tenant_id, payload.patient_uuid, payload.branch_id, old_eid, disposition, disposition),
                            ).fetchone()
                            if upd:
                                superseded_events_count += 1

                    if v_status == "CONFLICT_PENDING":
                        conflicts_flagged_count += 1

                    for site in sites:
                        description = local_description(clean_text,site)
                        c_hash = canonical_sha256({"site": site, "text": clean_text, "role": role_upper})
                        attrs = {
                            "speaker_role": role_upper,
                            "fact_index": fact_no,
                            "fact_kind": fact.kind,
                            "channel": payload.source_channel,
                            "clinical_summary": description if len(sites)>1 else ext.clinical_summary,
                            "input_hash": canonical_sha256(clean_text),
                            "diagnosis_codes": ext.diagnosis_codes,
                            "procedure_codes": ext.procedure_codes,
                            "surfaces": ext.surfaces,
                            "reported_alerts": [a.model_dump() for a in outcome.active_alerts if grounded_alert(clean_text, a.evidence_quote)]
                                if disposition == "PATIENT_REPORTED" else [],
                            "clinical_signs": ext.clinical_signs,
                            "agentic_decision": ext.decision,
                            "judge_verdict": verdict,
                            "cleaning_outcome": disposition,
                            "judge_reasoning": reason,
                            "conflict_type": outcome.judgement.conflict_type if outcome.judgement else None,
                            "extractor_model": outcome.extractor_model,
                            "judge_model": outcome.judge_model,
                            **({"synced_by": "incremental_scheduler"} if existing_raw is not None else {}),
                        }
                        ev_row = conn.execute(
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
                                'NORMAL', %s, %s, %s,
                                %s, %s, %s, %s
                            )
                            ON CONFLICT (tenant_id, source_system, source_record_id, anatomical_site, event_type)
                            DO NOTHING
                            RETURNING event_id
                            """,
                            (
                                payload.tenant_id,
                                payload.branch_id,
                                payload.patient_uuid,
                                payload.trace_id,
                                payload.interaction_date,
                                payload.doctor_id,
                                site,
                                ev_type,
                                std_code,
                                description,
                                json.dumps(attrs, ensure_ascii=False),
                                payload.source_channel,
                                source_rec_id,
                                c_hash,
                                final_conf,
                                v_status,
                                role_upper == "DOCTOR" and v_status == "VERIFIED",
                                payload.is_synthetic,
                            ),
                        ).fetchone()
                        if ev_row:
                            ev_id = ev_row["event_id"]
                            events_created.append(str(ev_id))
                            conn.execute(
                                """
                                INSERT INTO data_lineage_links (
                                    tenant_id, target_table, target_record_id, raw_id, raw_payload_sha256,
                                    evidence_quote, char_start, char_end, extractor_model, pipeline_version
                                ) VALUES (%s, 'clinical_anatomical_events', %s, %s, %s, %s, %s, %s, %s, %s)
                                """,
                                (
                                    payload.tenant_id,
                                    ev_id,
                                    raw_id,
                                    raw_sha,
                                    ext.evidence_quote,
                                    fact.start + outcome.char_start,
                                    fact.start + outcome.char_end,
                                    outcome.extractor_model[:64],
                                    PIPELINE_VERSION,
                                ),
                            )

                            # 记录双时态 Judge 仲裁依据到审计表
                            if outcome.judgement is not None:
                                j_out = (
                                    "HARD_CONFLICT"
                                    if verdict == "CONFLICT_PENDING"
                                    else ("WARN" if v_status == "PENDING_REVIEW" else "PASS")
                                )
                                score_delta = round(final_conf - ext.confidence, 2)
                                conn.execute(
                                    """
                                    INSERT INTO reconciliation_audit_log (
                                        tenant_id, target_event_id, rule_code, outcome, score_delta, detail_message
                                    ) VALUES (%s, %s, 'AGENTIC_BITEMPORAL_JUDGE', %s, %s, %s)
                                    """,
                                    (
                                        payload.tenant_id,
                                        ev_id,
                                        j_out,
                                        score_delta,
                                        f"[{outcome.judge_model}] {verdict}: {reason}",
                                    ),
                                )

                            # 增量同步上下文，保证同一批次多轮消息前后互感知
                            history_rows.append(
                                {
                                    "event_id": str(ev_id),
                                    "encounter_date": payload.interaction_date,
                                    "anatomical_site": site,
                                    "event_type": ev_type,
                                    "standard_code": std_code,
                                    "raw_description": description,
                                    "verification_status": v_status,
                                    "confidence_score": final_conf,
                                }
                            )

                    # 宪法底线 4：仅追加非否定语境（negated=False）的真实高危警示
                    for al in outcome.active_alerts:
                        pending = (disposition == 'PATIENT_REPORTED' and al.code.endswith('_PENDING_VERIFY')
                                   and grounded_alert(clean_text, al.evidence_quote))
                        if not pending and not allow_master_alert(disposition, clean_text, al.evidence_quote):
                            continue
                        alert_item = {
                            "code": al.code,
                            "risk_code": al.risk_code,
                            "substance": al.substance,
                            "severity": al.severity,
                            "note": ("患者自述待核实 · " if pending else "") + ((al.substance + " · ") if al.substance and al.substance not in al.note else "") + al.note,
                            "patient_reported": pending,
                            "evidence_quote": al.evidence_quote,
                            "source_raw_id": str(raw_id),
                        }
                        new_alerts_added.append(alert_item)
                        existing_alerts_ctx.append(alert_item)

            # 单调追加高危警示至 patient_master_index（绝不覆盖历史过敏与旧警示）
            if new_alerts_added or superseded_events_count:
                p_row = conn.execute(
                    "SELECT clinical_alerts FROM patient_master_index WHERE tenant_id = %s AND patient_uuid = %s FOR UPDATE",
                    (payload.tenant_id, payload.patient_uuid),
                ).fetchone()
                existing_alerts = list((p_row["clinical_alerts"] if p_row else None) or [])
                if superseded_events_count:
                    ended = conn.execute("""
                        SELECT l.raw_id FROM data_lineage_links l JOIN clinical_anatomical_events e
                          ON e.tenant_id=l.tenant_id AND e.event_id=l.target_record_id
                        WHERE l.target_table='clinical_anatomical_events' AND e.event_type='PATIENT_REPORTED'
                          AND e.tenant_id=%s AND e.patient_uuid=%s
                        GROUP BY l.raw_id HAVING bool_and(e.verification_status='SUPERSEDED')
                        """, (payload.tenant_id, payload.patient_uuid)).fetchall()
                    inactive = {str(row["raw_id"]) for row in ended}
                    def current(alert):
                        return not alert.get("patient_reported") or alert.get("source_raw_id") not in inactive
                    existing_alerts = list(filter(current, existing_alerts))
                    new_alerts_added = list(filter(current, new_alerts_added))
                existing_keys = {
                    (a.get("code"), a.get("substance") or a.get("note"), bool(a.get("patient_reported"))) for a in existing_alerts
                }
                for al in new_alerts_added:
                    k = (al.get("code"), al.get("substance") or al.get("note"), bool(al.get("patient_reported")))
                    if k not in existing_keys:
                        existing_alerts.append(al)
                        existing_keys.add(k)
                conn.execute(
                    """
                    UPDATE patient_master_index
                    SET clinical_alerts = %s::jsonb, updated_at = NOW()
                    WHERE tenant_id = %s AND patient_uuid = %s
                    """,
                    (json.dumps(existing_alerts, ensure_ascii=False), payload.tenant_id, payload.patient_uuid),
                )

    if connection is None:
        updated_l1 = refresh_patient_l1_memory(payload.tenant_id, payload.patient_uuid)
    else:
        updated_l1 = refresh_patient_l1_memory(payload.tenant_id, payload.patient_uuid,
                                               connection=connection, populate_cache=False)

    return {
        "status": "CLEANED_AND_STORED",
        "trace_id": payload.trace_id,
        "dropped_agent_messages_count": dropped_agent_msgs,
        "skipped_low_signal_messages_count": skipped_low_signal_msgs,
        "deduplicated_events_count": deduplicated_events_count,
        "superseded_events_count": superseded_events_count,
        "conflicts_flagged_count": conflicts_flagged_count,
        "vault_phones_updated_count": len(vault_phones_updated),
        "events_created_count": len(events_created),
        "events_created": events_created,
        "new_alerts_added": new_alerts_added,
        "agentic_decisions": agentic_decisions,
        "refreshed_l1_summary": updated_l1,
    }


def clean_and_ingest_dirty_clinical_text(
    *,
    patient_uuid: str,
    raw_text: str,
    speaker: str = "DOCTOR",
    interaction_date: str = "2026-12-07",
    source_channel: str = "UNSTRUCTURED_EMR_INGEST",
    tenant_id: str = "LOCAL_TEST_TENANT",
    branch_id: str = "BRANCH_DEMO_01",
    doctor_id: str | None = None,
    force_judge: bool = True,
) -> dict[str, Any]:
    """任意无格式脏病历/语音转写自由文本一键自主清洗入湖入口（复用统一多 Agent 管线）。"""
    return process_agent_feedback(
        AgentFeedbackPayload(
            tenant_id=tenant_id,
            branch_id=branch_id,
            patient_uuid=patient_uuid,
            source_channel=source_channel,
            interaction_date=interaction_date,
            doctor_id=doctor_id,
            messages=[FeedbackMessage(speaker=speaker, text=raw_text)],
        ),
        force_judge=force_judge,
    )
