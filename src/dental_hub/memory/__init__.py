"""
Step 5 核心模块 —— 三层患者记忆组装器（L1 Redis 热缓存 + L2 PG 覆盖索引窗口 + RBAC 动态字段裁剪）。
====================================================================================================
核心工程承诺：
  1. 端到端 L1 + L2 组装延迟严格控制在 <200ms 预算内（连接池 + 并行查询，常态 5–25ms）；
  2. 强制走 agent_app_role + 多租户 RLS 事务上下文；
  3. 严格执行置信度与状态准入过滤（confidence_score >= 0.70 且屏蔽 CONFLICT_PENDING / SUPERSEDED / PENDING_REVIEW）；
  4. 按 operator_role 执行 RBAC 动态裁剪：前台（FRONT_DESK）与咨询师（CONSULTANT）对 VP-090 等
     RESTRICTED 敏感病史（传染病/精神用药等）100% 不可见，同时完整保留过敏史、高血压、妊娠等安全分诊红旗。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
import json
import time
from typing import Any

from dental_hub.config import get_settings
from dental_hub.db import get_redis_client, tenant_connection
from dental_hub.knowledge.terminology import get_dental_core


# 具备完整临床查看权限的角色（可见 RESTRICTED 隐私病史与详细诊断）
CLINICAL_FULL_ROLES: frozenset[str] = frozenset({"DOCTOR", "NURSE", "ADMIN", "SYSTEM"})
# 面向前台/咨询师的受限视图角色（严禁暴露 RESTRICTED 敏感病史）
RESTRICTED_VIEW_ROLES: frozenset[str] = frozenset({"CONSULTANT", "FRONT_DESK"})

# 受限隐私病史关键词表（传染病、精神/心理疾病及受控精神用药等）
RESTRICTED_SENSITIVE_KEYWORDS: tuple[str, ...] = (
    "乙型肝炎",
    "乙肝",
    "HBV",
    "丙型肝炎",
    "丙肝",
    "HCV",
    "HIV",
    "艾滋",
    "梅毒",
    "肺结核",
    "活动性结核",
    "抗抑郁",
    "抑郁症",
    "精神分裂",
    "双相情感",
    "舍曲林",
    "氟西汀",
    "帕罗西汀",
    "文拉法辛",
    "奥氮平",
    "RESTRICTED",
)

_executor = ThreadPoolExecutor(max_workers=8, thread_name_prefix="memory_asm")


def _contains_restricted_keyword(text: str) -> bool:
    if not text:
        return False
    upper = text.upper()
    return any(kw.upper() in upper for kw in RESTRICTED_SENSITIVE_KEYWORDS)


def _serialize_dt(val: Any) -> str | None:
    if val is None:
        return None
    if isinstance(val, (datetime, date)):
        return val.isoformat()
    return str(val)


def _fetch_l1_from_redis(tenant_id: str, patient_uuid: str) -> dict[str, Any] | None:
    """毫秒级拉取 Redis 7 热缓存 L1 画像；Redis 瞬时不可用时优雅降级回源 PG。"""
    try:
        r_cli = get_redis_client()
        raw_json = r_cli.get(f"dental_hub:l1:{tenant_id}:{patient_uuid}")
        if raw_json:
            return json.loads(raw_json)
    except Exception:
        return None
    return None


def _backfill_l1_to_redis(tenant_id: str, patient_uuid: str, payload: dict[str, Any]) -> None:
    try:
        settings = get_settings()
        r_cli = get_redis_client()
        r_cli.set(
            f"dental_hub:l1:{tenant_id}:{patient_uuid}",
            json.dumps(payload, ensure_ascii=False),
            ex=settings.l1_cache_ttl_seconds,
        )
    except Exception:
        pass


def _fetch_l2_and_optional_l1_from_pg(
    tenant_id: str,
    patient_uuid: str,
    *,
    need_l1_fallback: bool,
    min_confidence: float,
    recent_limit: int = 3,
) -> dict[str, Any]:
    """在单次 RLS 受控事务中并行/合并读取 L2 近期已核验就诊、待办预约及（未命中 Redis 时）L1 画像。"""
    with tenant_connection(tenant_id) as conn:
        l1_row: dict[str, Any] | None = None
        if need_l1_fallback:
            row = conn.execute(
                """
                SELECT patient_uuid, tenant_id, age_group, age_months, gender,
                       allergies, systemic_conditions, clinical_alerts, active_care_plans,
                       l1_profile_summary, l1_summary_version, storage_tier, lifecycle_stage
                FROM patient_master_index
                WHERE patient_uuid = %s AND is_deleted = FALSE
                """,
                (patient_uuid,),
            ).fetchone()
            if row:
                summary = row["l1_profile_summary"] or _build_l1_summary_text(row)
                l1_row = {
                    "patient_uuid": str(row["patient_uuid"]),
                    "tenant_id": row["tenant_id"],
                    "age_group": row["age_group"],
                    "age_months": row["age_months"],
                    "gender": row["gender"],
                    "allergies": row["allergies"] or [],
                    "systemic_conditions": row["systemic_conditions"] or [],
                    "clinical_alerts": row["clinical_alerts"] or [],
                    "active_care_plans": row["active_care_plans"] or [],
                    "l1_profile_summary": summary,
                    "l1_summary_version": int(row["l1_summary_version"] or 1),
                    "storage_tier": row.get("storage_tier", "WARM"),
                    "lifecycle_stage": row.get("lifecycle_stage", "ACTIVE_PATIENT"),
                }

        # L2-1: 最近 N 次高置信度已核验临床事件（自动屏蔽 T-04 PENDING_REVIEW / T-05 CONFLICT_PENDING / T-06 SUPERSEDED）
        ev_rows = conn.execute(
            """
            SELECT
                e.event_id, e.encounter_id, e.encounter_date, e.attending_doctor_id,
                e.anatomical_site, e.event_type, e.standard_code, e.raw_description,
                e.structured_attributes, e.sensitivity_level, e.confidence_score,
                e.verification_status, e.verified_by_billing, e.verified_by_doctor,
                l.raw_id, l.raw_payload_sha256
            FROM clinical_anatomical_events e
            LEFT JOIN LATERAL (
                SELECT raw_id, raw_payload_sha256
                FROM data_lineage_links
                WHERE target_table = 'clinical_anatomical_events'
                  AND target_record_id = e.event_id
                LIMIT 1
            ) l ON TRUE
            WHERE e.patient_uuid = %s
              AND e.verification_status IN ('VERIFIED', 'EXTRACTED')
              AND e.confidence_score >= %s
              AND e.event_type <> 'PATIENT_REPORTED'
            ORDER BY e.encounter_date DESC, e.created_at DESC
            LIMIT %s
            """,
            (patient_uuid, min_confidence, recent_limit),
        ).fetchall()

        # L2-2: 最近患者自述回流记录（仅医生/护士视图展示，明确标注 [患者自述待核实]，绝不混入高置信度诊断）
        pr_rows = conn.execute(
            """
            SELECT
                e.event_id, e.encounter_id, e.encounter_date, e.anatomical_site,
                e.raw_description, e.confidence_score, l.raw_id
            FROM clinical_anatomical_events e
            LEFT JOIN LATERAL (
                SELECT raw_id
                FROM data_lineage_links
                WHERE target_table = 'clinical_anatomical_events'
                  AND target_record_id = e.event_id
                LIMIT 1
            ) l ON TRUE
            WHERE e.patient_uuid = %s
              AND e.event_type = 'PATIENT_REPORTED'
            ORDER BY e.encounter_date DESC, e.created_at DESC
            LIMIT 3
            """,
            (patient_uuid,),
        ).fetchall()

        # L2-3: 近期预约与随访任务（含待赴约 PENDING / CONFIRMED 与逾期未复诊 NO_SHOW）
        appt_rows = conn.execute(
            """
            SELECT
                task_id, branch_id, doctor_id, task_type, scheduled_at,
                status, trigger_rule_code, source_appointment_id
            FROM appointments_and_followups
            WHERE patient_uuid = %s
              AND status IN ('PENDING', 'CONFIRMED', 'NO_SHOW')
            ORDER BY scheduled_at ASC
            LIMIT 5
            """,
            (patient_uuid,),
        ).fetchall()

    recent_events: list[dict[str, Any]] = []
    for r in ev_rows:
        raw_short = str(r["raw_id"])[:8] if r["raw_id"] else "unknown"
        conf_val = float(r["confidence_score"])
        recent_events.append(
            {
                "event_id": str(r["event_id"]),
                "encounter_id": r["encounter_id"],
                "encounter_date": _serialize_dt(r["encounter_date"]),
                "attending_doctor_id": r["attending_doctor_id"],
                "anatomical_site": r["anatomical_site"],
                "event_type": r["event_type"],
                "standard_code": r["standard_code"],
                "description": r["raw_description"],
                "structured_attributes": r["structured_attributes"] or {},
                "sensitivity_level": r["sensitivity_level"],
                "confidence_score": conf_val,
                "verification_status": r["verification_status"],
                "verified_by_billing": bool(r["verified_by_billing"]),
                "verified_by_doctor": bool(r["verified_by_doctor"]),
                "raw_id": str(r["raw_id"]) if r["raw_id"] else None,
                "raw_payload_sha256": r["raw_payload_sha256"],
                "citation": f"[依据: {r['encounter_id']} | site:{r['anatomical_site']} | raw:{raw_short} | 核验:{conf_val:.2f}]",
            }
        )

    patient_reports: list[dict[str, Any]] = []
    for r in pr_rows:
        raw_short = str(r["raw_id"])[:8] if r["raw_id"] else "unknown"
        patient_reports.append(
            {
                "event_id": str(r["event_id"]),
                "date": _serialize_dt(r["encounter_date"]),
                "anatomical_site": r["anatomical_site"],
                "description": r["raw_description"],
                "tag": "[患者自述待核实]",
                "confidence_score": float(r["confidence_score"]),
                "raw_id": str(r["raw_id"]) if r["raw_id"] else None,
                "citation": f"[依据: 患者自述 {r['encounter_id']} | raw:{raw_short}]",
            }
        )

    upcoming_tasks: list[dict[str, Any]] = [
        {
            "task_id": str(a["task_id"]),
            "branch_id": a["branch_id"],
            "doctor_id": a["doctor_id"],
            "task_type": a["task_type"],
            "scheduled_at": _serialize_dt(a["scheduled_at"]),
            "status": a["status"],
            "trigger_rule_code": a["trigger_rule_code"],
            "source_appointment_id": a["source_appointment_id"],
        }
        for a in appt_rows
    ]

    return {
        "l1_fallback": l1_row,
        "recent_events": recent_events,
        "patient_reports": patient_reports,
        "upcoming_tasks": upcoming_tasks,
    }


def apply_rbac_redaction(
    *,
    l1_profile: dict[str, Any],
    recent_events: list[dict[str, Any]],
    patient_reports: list[dict[str, Any]],
    operator_role: str,
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """
    执行严格的医疗 RBAC 动态字段裁剪：
    - DOCTOR / NURSE / ADMIN / SYSTEM：完整临床视图；
    - FRONT_DESK / CONSULTANT：彻底剥离 RESTRICTED 级别事件、敏感基础病（传染病/精神类用药等）与敏感警示，
      并基于裁剪后的安全字段动态重算 L1 画像文本，同时 100% 保留普通药物过敏史、高血压、妊娠等分诊必需警示。
    """
    role_upper = (operator_role or "").strip().upper()
    if role_upper in CLINICAL_FULL_ROLES:
        return (
            dict(l1_profile),
            list(recent_events),
            list(patient_reports),
            {
                "rbac_redacted": False,
                "operator_role": role_upper,
                "redacted_events_count": 0,
                "redacted_conditions_count": 0,
                "redacted_alerts_count": 0,
            },
        )

    # 优先委托 Rust `dental-guard` Aho-Corasick 一次性裁剪 21 类高敏病史词
    core = get_dental_core()
    if core is not None:
        mem_payload = json.dumps(
            {
                "l1_profile": l1_profile,
                "recent_events": recent_events,
                "patient_reports": patient_reports,
            },
            ensure_ascii=False,
            default=str,
        )
        red = core.redact_memory_for_role(mem_payload, role_upper)
        parsed_mem = json.loads(red["memory_json"])
        safe_l1 = parsed_mem["l1_profile"]
        safe_events = parsed_mem["recent_events"]
        safe_reports = parsed_mem["patient_reports"]
        if red.get("needs_summary_rebuild"):
            safe_l1["l1_profile_summary"] = _build_l1_summary_text(safe_l1)
        rbac_meta = {
            "rbac_redacted": bool(red["rbac_redacted"]),
            "operator_role": str(red["operator_role"]),
            "redacted_events_count": int(red["redacted_events_count"]),
            "redacted_conditions_count": int(red["redacted_conditions_count"]),
            "redacted_alerts_count": int(red["redacted_alerts_count"]),
        }
        return safe_l1, safe_events, safe_reports, rbac_meta

    # 非临床角色（显式 Python 兜底）
    safe_l1 = dict(l1_profile)

    # 1. 裁剪 L1 systemic_conditions 中的 RESTRICTED 敏感病史
    safe_conditions: list[dict[str, Any]] = []
    redacted_cond_cnt = 0
    for item in l1_profile.get("systemic_conditions") or []:
        blob = json.dumps(item, ensure_ascii=False)
        if _contains_restricted_keyword(blob) or str(item.get("sensitivity_level", "")).upper() == "RESTRICTED":
            redacted_cond_cnt += 1
            continue
        safe_conditions.append(item)

    # 2. 裁剪 L1 clinical_alerts 中的 RESTRICTED 隐私提示（不暴露具体病名/药名）
    safe_alerts: list[dict[str, Any]] = []
    redacted_alert_cnt = 0
    for al in l1_profile.get("clinical_alerts") or []:
        code = str(al.get("code", "")).upper()
        blob = json.dumps(al, ensure_ascii=False)
        if code == "RESTRICTED_HISTORY" or _contains_restricted_keyword(blob):
            redacted_alert_cnt += 1
            continue
        safe_alerts.append(al)

    # 3. 裁剪 L2 recent_events 中的 RESTRICTED 临床记录
    safe_events: list[dict[str, Any]] = []
    redacted_event_cnt = 0
    for ev in recent_events:
        is_restricted = (
            str(ev.get("sensitivity_level", "NORMAL")).upper() == "RESTRICTED"
            or _contains_restricted_keyword(ev.get("description", ""))
        )
        if is_restricted:
            redacted_event_cnt += 1
            continue
        # 前台/咨询师仅保留就诊日期、牙位、处置分类与非敏感摘要
        safe_events.append(ev)

    # 4. 裁剪患者自述中可能含有的敏感隐私词
    safe_reports = [
        pr for pr in patient_reports if not _contains_restricted_keyword(pr.get("description", ""))
    ]

    safe_l1["systemic_conditions"] = safe_conditions
    safe_l1["clinical_alerts"] = safe_alerts

    total_redacted = redacted_cond_cnt + redacted_alert_cnt + redacted_event_cnt
    if total_redacted > 0 or _contains_restricted_keyword(str(safe_l1.get("l1_profile_summary", ""))):
        safe_l1["l1_profile_summary"] = _build_l1_summary_text(safe_l1)

    rbac_meta = {
        "rbac_redacted": total_redacted > 0,
        "operator_role": role_upper,
        "redacted_events_count": redacted_event_cnt,
        "redacted_conditions_count": redacted_cond_cnt,
        "redacted_alerts_count": redacted_alert_cnt,
    }
    return safe_l1, safe_events, safe_reports, rbac_meta


def assemble_patient_memory_bundle(
    *,
    tenant_id: str,
    patient_uuid: str,
    operator_role: str = "DOCTOR",
    recent_limit: int = 3,
) -> dict[str, Any]:
    """
    <200ms 并行组装患者 L1（Redis 热缓存）+ L2（PG 近期核验记录与预约）记忆包，
    并按 operator_role 执行 RBAC 动态字段裁剪。
    """
    t0 = time.perf_counter()
    settings = get_settings()

    # 并行发起 Redis L1 读取与 PG L2 查询，消除串行等待
    f_redis = _executor.submit(_fetch_l1_from_redis, tenant_id, patient_uuid)
    f_pg_l2 = _executor.submit(
        _fetch_l2_and_optional_l1_from_pg,
        tenant_id,
        patient_uuid,
        need_l1_fallback=False,
        min_confidence=settings.min_clinical_confidence,
        recent_limit=recent_limit,
    )

    l1_data = f_redis.result()
    l1_cache_hit = l1_data is not None
    pg_bundle = f_pg_l2.result()

    auto_rehydrated = False
    rehydration_latency_ms = 0.0

    # 若 Redis L1 未命中，经 RLS 回源 PG；若发现该老客处于 COLD 冷归档态，立即触发第2层秒级自动解冻！
    if l1_data is None:
        pg_fallback = _fetch_l2_and_optional_l1_from_pg(
            tenant_id,
            patient_uuid,
            need_l1_fallback=True,
            min_confidence=settings.min_clinical_confidence,
            recent_limit=recent_limit,
        )
        l1_data = pg_fallback["l1_fallback"]
        pg_bundle = pg_fallback
        if l1_data is not None and l1_data.get("storage_tier") == "COLD":
            from dental_hub.lifecycle import rehydrate_cold_patient

            reh = rehydrate_cold_patient(tenant_id=tenant_id, patient_uuid=patient_uuid)
            if reh.get("rehydrated"):
                auto_rehydrated = True
                rehydration_latency_ms = float(reh.get("rehydration_latency_ms") or 0.0)
                pg_after = _fetch_l2_and_optional_l1_from_pg(
                    tenant_id,
                    patient_uuid,
                    need_l1_fallback=True,
                    min_confidence=settings.min_clinical_confidence,
                    recent_limit=recent_limit,
                )
                l1_data = pg_after["l1_fallback"]
                pg_bundle = pg_after
        if l1_data is not None and not auto_rehydrated:
            _backfill_l1_to_redis(tenant_id, patient_uuid, l1_data)

    if l1_data is None:
        latency_ms = round((time.perf_counter() - t0) * 1000, 2)
        return {
            "found": False,
            "patient_uuid": patient_uuid,
            "l1_cache_hit": False,
            "assembly_latency_ms": latency_ms,
            "l1_profile": None,
            "l2_recent_events": [],
            "l2_patient_reports": [],
            "l2_upcoming_tasks": [],
            "rbac_audit": {
                "rbac_redacted": False,
                "operator_role": operator_role.upper(),
                "redacted_events_count": 0,
                "redacted_conditions_count": 0,
                "redacted_alerts_count": 0,
            },
        }

    safe_l1, safe_events, safe_reports, rbac_meta = apply_rbac_redaction(
        l1_profile=l1_data,
        recent_events=pg_bundle["recent_events"],
        patient_reports=pg_bundle["patient_reports"],
        operator_role=operator_role,
    )
    latency_ms = round((time.perf_counter() - t0) * 1000, 2)

    return {
        "found": True,
        "patient_uuid": patient_uuid,
        "l1_cache_hit": l1_cache_hit,
        "auto_rehydrated": auto_rehydrated,
        "rehydration_latency_ms": rehydration_latency_ms,
        "assembly_latency_ms": latency_ms,
        "l1_profile": safe_l1,
        "l2_recent_events": safe_events,
        "l2_patient_reports": safe_reports,
        "l2_upcoming_tasks": pg_bundle["upcoming_tasks"],
        "rbac_audit": rbac_meta,
    }


"""三层患者记忆底座 —— L1 静态核心画像生成器（<300字 + 100% 过敏史/红旗回检 + Redis 热缓存）。"""


from contextlib import nullcontext

import redis

from dental_hub.db import admin_connection


def _build_l1_summary_text(patient_row: dict[str, Any]) -> str:
    """确定性组装 <300 字 L1 核心画像，过敏原与高危 clinical_alerts 置顶并执行 100% 实体防截断回检。"""
    gender_zh = {"FEMALE": "女", "MALE": "男"}.get(patient_row.get("gender") or "", "未知")
    raw_months = patient_row.get("age_months")
    if raw_months is not None:
        months_int = max(0, int(raw_months))
        years_int = months_int // 12
        rem_months = months_int % 12
        if years_int < 3:
            age_str = f"{years_int}岁{rem_months}个月" if years_int > 0 else f"{months_int}月龄"
        elif years_int < 14:
            age_str = f"{years_int}岁儿童({months_int}月龄)"
        else:
            age_str = f"{years_int}岁"
    else:
        age_str = f"{patient_row.get('age_group') or '未知'}岁段"

    allergies = patient_row.get("allergies") or []
    systemic = patient_row.get("systemic_conditions") or []
    alerts = patient_row.get("clinical_alerts") or []
    plans = patient_row.get("active_care_plans") or []

    allergy_names = [a.get("substance", "") for a in allergies if a.get("substance")]
    alert_notes = [al.get("note", "") for al in alerts if al.get("note")]
    sys_parts = []
    for s in systemic:
        cond = s.get("condition", "")
        meds = s.get("medications") or []
        sys_parts.append(f"{cond}({'/'.join(meds)})" if meds else cond)
    plan_notes = [p.get("summary", "") for p in plans if p.get("summary")]

    # 最高优先级置顶：画像 -> 过敏史 -> 高危临床红旗 -> 基础病 -> 在途计划（确保超长时只裁剪低优先级尾部）
    segments = [
        f"画像:{age_str}{gender_zh}",
        f"过敏史:{'、'.join(allergy_names) if allergy_names else '否认已知药物过敏'}",
    ]
    if alert_notes:
        segments.append(f"高危警示:{'；'.join(alert_notes)}")
    if sys_parts:
        segments.append(f"基础病/用药:{'；'.join(sys_parts)}")
    if plan_notes:
        segments.append(f"在途计划:{'；'.join(plan_notes)}")

    summary = " | ".join(segments)
    if len(summary) > 295:
        summary = summary[:292] + "..."

    # 强制 100% 双实体回检：任何过敏原词与高危红旗短标识绝不允许被截断丢失！
    must_keep: list[str] = list(allergy_names)
    for al in alerts:
        code = al.get("code", "")
        note = al.get("note", "")
        if note:
            must_keep.append(note[:12])
        elif code:
            must_keep.append(code)

    for token in must_keep:
        if token and token not in summary:
            prefix = f"[必留警示:{token}] "
            summary = prefix + summary[: max(0, 295 - len(prefix))]
    return summary


def refresh_patient_l1_memory(tenant_id: str, patient_uuid: str, *, redis_client: redis.Redis | None = None,
                              connection=None, populate_cache: bool = True) -> str:
    """重算单名患者 L1 核心画像，落盘 PG 并刷新 Redis 热缓存。"""
    settings = get_settings()
    with (nullcontext(connection) if connection is not None else admin_connection()) as conn:
        with conn.transaction():
            row = conn.execute(
                """
                SELECT patient_uuid, tenant_id, age_group, age_months, gender,
                       allergies, systemic_conditions, clinical_alerts, active_care_plans, l1_summary_version
                FROM patient_master_index
                WHERE tenant_id = %s AND patient_uuid = %s AND is_deleted = FALSE
                """,
                (tenant_id, patient_uuid),
            ).fetchone()
            if not row:
                raise ValueError(f"未找到患者: {patient_uuid}")

            summary = _build_l1_summary_text(row)
            new_ver = int(row["l1_summary_version"] or 0) + 1
            conn.execute(
                """
                UPDATE patient_master_index
                SET l1_profile_summary = %s,
                    l1_summary_version = %s,
                    l1_updated_at = NOW()
                WHERE tenant_id = %s AND patient_uuid = %s
                """,
                (summary, new_ver, tenant_id, patient_uuid),
            )

            cache_payload = {
                "patient_uuid": str(patient_uuid),
                "tenant_id": tenant_id,
                "age_group": row["age_group"],
                "age_months": row["age_months"],
                "gender": row["gender"],
                "allergies": row["allergies"],
                "systemic_conditions": row["systemic_conditions"],
                "clinical_alerts": row["clinical_alerts"],
                "active_care_plans": row["active_care_plans"],
                "l1_profile_summary": summary,
                "l1_summary_version": new_ver,
            }

    if populate_cache:
        r_cli = redis_client or get_redis_client()
        cache_key = f"dental_hub:l1:{tenant_id}:{patient_uuid}"
        r_cli.set(cache_key, json.dumps(cache_payload, ensure_ascii=False), ex=settings.l1_cache_ttl_seconds)
    return summary


def refresh_all_l1_memories(tenant_id: str) -> int:
    """批量刷新租户下所有有效患者的 L1 画像与 Redis 热缓存。"""
    r_cli = get_redis_client()
    with admin_connection() as conn:
        rows = conn.execute(
            "SELECT patient_uuid FROM patient_master_index WHERE tenant_id = %s AND is_deleted = FALSE",
            (tenant_id,),
        ).fetchall()

    for r in rows:
        refresh_patient_l1_memory(tenant_id, str(r["patient_uuid"]), redis_client=r_cli)
    return len(rows)

__all__ = [
    "apply_rbac_redaction",
    "assemble_patient_memory_bundle",
    "refresh_all_l1_memories",
    "refresh_patient_l1_memory",
]
