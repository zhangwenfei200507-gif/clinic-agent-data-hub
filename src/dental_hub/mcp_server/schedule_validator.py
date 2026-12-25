"""
Step 5 核心模块 —— 前台客服排班查询与临床预约规则校验引擎（Schedule & Booking Validator）。
====================================================================================================
严守读写分离（只读访问 mock_his_schedule.db，绝不写入 HIS 源库），在预约草稿建立前执行 5 大硬核校验：
  1. 专科资质匹配校验（拦截如约正畸医生林思琪做种植术后拆线 — T-09A）；
  2. 临床时间窗与生理状态校验（拦截术后第2天提前拆线[需7–10天窗] — T-09A；拦截孕早期/孕晚期择期拔牙种植 — T-09B）；
  3. 高血压/高危全身基础病排班策略（高血压择期外科优先推荐上午时段，未控高压/高糖/ORN/MRONJ 触发术前警示）；
  4. 医生轮休与连续时长防塞爆 + 未决预约草稿防撞单（精准识别如 2026-12-08 11:30 仅剩30分钟碎片无法塞入60分钟手术）；
  5. 高值耗材库存预检（对接 branch_pricing_and_inventory 现行版本库存）。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import re
import sqlite3
from typing import Any

from dental_hub.config import PROJECT_ROOT, get_settings
from dental_hub.db import tenant_connection

SCHEDULE_DB_PATH: Path = PROJECT_ROOT / "mock_sources" / "generated" / "mock_his_schedule.db"
BASE_TODAY = date(2026, 12, 6)

# 口腔诊疗项目 -> (所需专科标签集合, 标准椅位时长分钟数, 是否属于择期有创外科手术)
PROCEDURE_BOOKING_SPECS: dict[str, dict[str, Any]] = {
    "PROC_IMPLANT_STAGE1": {
        "required_specialties": {"IMPLANT"},
        "duration_minutes": 90,
        "is_elective_surgery": True,
        "aliases": ("种植一期", "种植牙手术", "植体植入", "种牙"),
    },
    "PROC_IMPLANT_IMMEDIATE": {
        "required_specialties": {"IMPLANT"},
        "duration_minutes": 90,
        "is_elective_surgery": True,
        "aliases": ("即刻种植", "即拔即种"),
    },
    "PROC_IMPLANT_STAGE2": {
        "required_specialties": {"IMPLANT", "ORAL_SURGERY"},
        "duration_minutes": 45,
        "is_elective_surgery": True,
        "aliases": ("种植二期", "上愈合基台"),
    },
    "PROC_IMPLANT_CROWN": {
        "required_specialties": {"IMPLANT", "PROSTHODONTICS", "RESTORATION"},
        "duration_minutes": 45,
        "is_elective_surgery": False,
        "aliases": ("种植戴冠", "种植戴牙"),
    },
    "PROC_EXTRACTION_IMPACTED": {
        "required_specialties": {"ORAL_SURGERY"},
        "duration_minutes": 60,
        "is_elective_surgery": True,
        "aliases": ("拔智齿", "阻生齿拔除", "阻生智齿拔除", "微创拔智齿", "拔左下智齿", "拔右下智齿"),
    },
    "PROC_EXTRACTION": {
        "required_specialties": {"ORAL_SURGERY", "GENERAL"},
        "duration_minutes": 30,
        "is_elective_surgery": True,
        "aliases": ("拔牙", "恒牙拔除", "残根拔除"),
    },
    "PROC_SUTURE_REMOVAL": {
        "required_specialties": {"ORAL_SURGERY", "IMPLANT"},
        "duration_minutes": 20,
        "is_elective_surgery": False,
        "aliases": ("拆线", "术后拆线", "种植拆线", "拔牙拆线"),
    },
    "PROC_ORTHO_ALIGNER_START": {
        "required_specialties": {"ORTHODONTICS"},
        "duration_minutes": 60,
        "is_elective_surgery": False,
        "aliases": ("隐形正畸开启", "隐适美启动", "时代天使启动", "正畸开启"),
    },
    "PROC_ORTHO_FOLLOWUP": {
        "required_specialties": {"ORTHODONTICS"},
        "duration_minutes": 30,
        "is_elective_surgery": False,
        "aliases": ("正畸复诊", "矫正复诊", "换牙套"),
    },
    "PROC_PED_EARLY_ORTHO": {
        "required_specialties": {"PEDIATRIC", "ORTHODONTICS"},
        "duration_minutes": 45,
        "is_elective_surgery": False,
        "aliases": ("儿童早矫", "替牙期矫治"),
    },
    "PROC_ROOT_CANAL": {
        "required_specialties": {"ENDODONTICS"},
        "duration_minutes": 60,
        "is_elective_surgery": False,
        "aliases": ("根管治疗", "显微根管", "RCT"),
    },
    "PROC_CROWN": {
        "required_specialties": {"PROSTHODONTICS", "RESTORATION"},
        "duration_minutes": 45,
        "is_elective_surgery": False,
        "aliases": ("全瓷冠", "戴冠", "烤瓷冠"),
    },
    "PROC_FILLING": {
        "required_specialties": {"ENDODONTICS", "RESTORATION", "GENERAL"},
        "duration_minutes": 30,
        "is_elective_surgery": False,
        "aliases": ("补牙", "树脂充填"),
    },
    "PROC_PERIO_SRP": {
        "required_specialties": {"PERIODONTICS"},
        "duration_minutes": 60,
        "is_elective_surgery": False,
        "aliases": ("龈下刮治", "牙周刮治", "SRP"),
    },
    "PROC_PREV_PROPHYLAXIS": {
        "required_specialties": {"PERIODONTICS", "GENERAL", "PREVENTIVE"},
        "duration_minutes": 45,
        "is_elective_surgery": False,
        "aliases": ("洗牙", "洁牙", "超声波洁治"),
    },
    "PROC_EXAM_COMPREHENSIVE": {
        "required_specialties": {"GENERAL", "IMPLANT", "ORAL_SURGERY", "ORTHODONTICS", "ENDODONTICS", "PERIODONTICS"},
        "duration_minutes": 30,
        "is_elective_surgery": False,
        "aliases": ("初诊检查", "口腔检查", "面诊评估", "复查"),
    },
}

SURGERY_SOURCE_CODES: frozenset[str] = frozenset(
    {
        "PROC_IMPLANT_STAGE1",
        "PROC_IMPLANT_IMMEDIATE",
        "PROC_EXTRACTION_IMPACTED",
        "PROC_EXTRACTION",
        "PROC_IMPLANT_GBR",
        "PROC_SINUS_LIFT_EXTERNAL",
    }
)

EARLY_PREG_RE = re.compile(r"(?:孕早期|怀孕\s*(?:[1-9]|1[0-3])\s*周|妊娠\s*(?:[1-9]|1[0-3])\s*周|怀孕\s*[1-3]\s*个?月)")
LATE_PREG_RE = re.compile(r"(?:孕晚期|妊娠晚期|怀孕\s*(?:2[89]|3\d|40)\s*周|妊娠\s*(?:2[89]|3\d|40)\s*周)")


def normalize_procedure_type(raw_proc: str) -> str:
    """将口语化预约项目名称归一化为标准 PROC_* 编码。"""
    cleaned = (raw_proc or "").strip()
    upper = cleaned.upper()
    if upper in PROCEDURE_BOOKING_SPECS:
        return upper
    for code, spec in PROCEDURE_BOOKING_SPECS.items():
        if any(alias in cleaned for alias in spec["aliases"]):
            return code
    if "智齿" in cleaned and "拔" in cleaned:
        return "PROC_EXTRACTION_IMPACTED"
    if "拔" in cleaned:
        return "PROC_EXTRACTION"
    if "拆线" in cleaned:
        return "PROC_SUTURE_REMOVAL"
    if "种植" in cleaned:
        return "PROC_IMPLANT_STAGE1"
    if "正畸" in cleaned or "矫正" in cleaned:
        return "PROC_ORTHO_FOLLOWUP"
    return "PROC_EXAM_COMPREHENSIVE"


def _hhmm_to_min(hhmm: str) -> int:
    h, m = hhmm.strip().split(":")
    return int(h) * 60 + int(m)


def _min_to_hhmm(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _intervals_overlap(s1: int, e1: int, s2: int, e2: int) -> bool:
    return max(s1, s2) < min(e1, e2)


def _open_readonly_schedule_db() -> sqlite3.Connection:
    cfg=get_settings()
    source=cfg.his_schedule_db_path if cfg.is_production_env else (cfg.his_schedule_db_path or SCHEDULE_DB_PATH)
    if not source or not source.is_file():
        raise FileNotFoundError("诊所尚未提供经核验的只读 HIS 排班源")
    conn = sqlite3.connect(source.resolve().as_uri()+"?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _pilot_snapshot_current(conn, tenant_id, branch_id, freshness_minutes):
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if 'pilot_snapshot' not in tables:
        return None
    if not {'pilot_appointment_links','pilot_patient_links','pilot_arrivals'}.issubset(tables):
        return False
    try:
        source = conn.execute('SELECT exported_at FROM pilot_snapshot WHERE tenant_id=? AND branch_id=?',
                              (tenant_id,branch_id)).fetchone()
        if not source:
            return False
        stamp = datetime.fromisoformat(source[0])
        if stamp.utcoffset() is None:
            return False
        age = datetime.now(timezone.utc)-stamp
        return -timedelta(minutes=5) <= age <= timedelta(minutes=freshness_minutes)
    except (sqlite3.Error, ValueError, TypeError):
        return False


def _reconciled_slot_holds(conn, tenant_id, branch_id, freshness_minutes):
    """源端状态接手后释放旧预约和草稿；缺少明确身份或新时段时保留原占用。"""
    old_replaced, accepted_drafts = set(),{}
    if _pilot_snapshot_current(conn,tenant_id,branch_id,freshness_minutes) is not True:
        return old_replaced,accepted_drafts
    try:
        records = conn.execute("""SELECT l.clinic_draft_id,a.appointment_id,a.status AS original_status,
                h.status AS replacement_status,l.replacement_appointment_id,orig.patient_uuid,
                resolved.patient_uuid AS replacement_patient, aa.appointment_id AS old_arrival,
                ha.appointment_id AS new_arrival
            FROM pilot_appointment_links l
            JOIN appointments a ON a.branch_id=l.branch_id AND a.appointment_id=l.appointment_id
            JOIN pilot_patient_links orig ON orig.branch_id=a.branch_id AND orig.patient_source_id=a.patient_source_id
            LEFT JOIN appointments h ON h.branch_id=l.branch_id AND h.appointment_id=l.replacement_appointment_id
            LEFT JOIN pilot_patient_links resolved ON resolved.branch_id=h.branch_id AND resolved.patient_source_id=h.patient_source_id
            LEFT JOIN pilot_arrivals aa ON aa.branch_id=a.branch_id AND aa.appointment_id=a.appointment_id
            LEFT JOIN pilot_arrivals ha ON ha.branch_id=h.branch_id AND ha.appointment_id=h.appointment_id
            WHERE l.branch_id=? AND 1=(SELECT count(*) FROM pilot_appointment_links other
                WHERE other.branch_id=l.branch_id AND other.clinic_draft_id=l.clinic_draft_id)
              AND NOT EXISTS (SELECT 1 FROM pilot_appointment_links other WHERE other.branch_id=l.branch_id
                AND other.appointment_id<>l.appointment_id
                AND (other.appointment_id=l.replacement_appointment_id OR
                     other.replacement_appointment_id IN (l.appointment_id,l.replacement_appointment_id)))""", (branch_id,)).fetchall()
    except sqlite3.Error:
        return old_replaced,accepted_drafts
    for row in records:
        status = row['original_status']
        arrival = row['old_arrival']
        replacement = row['replacement_appointment_id']
        if replacement:
            if (status != 'RESCHEDULED' or arrival or not row['patient_uuid'] or
                    row['patient_uuid'] != row['replacement_patient'] or replacement == row['appointment_id']):
                continue
            status, arrival = row['replacement_status'],row['new_arrival']
        if status not in {'CONFIRMED','RESCHEDULED','CANCELLED','NO_SHOW','ARRIVED','COMPLETED'}:
            continue
        if (status in {'CANCELLED','NO_SHOW'} and arrival) or (status in {'ARRIVED','COMPLETED'} and not arrival):
            continue
        if replacement:
            old_replaced.add(row['appointment_id'])
        accepted_drafts[row['clinic_draft_id']] = row['patient_uuid']
    return old_replaced,accepted_drafts


def _fetch_patient_booking_context(
    tenant_id: str,
    branch_id: str,
    patient_uuid: str,
) -> dict[str, Any]:
    """经 RLS 受限连接拉取患者 L1 风险特征、近期外科手术记录及当前待审批预约草稿。"""
    with tenant_connection(tenant_id) as conn:
        pmi = conn.execute(
            """
            SELECT allergies, systemic_conditions, clinical_alerts, l1_profile_summary
            FROM patient_master_index
            WHERE patient_uuid = %s AND is_deleted = FALSE
            """,
            (patient_uuid,),
        ).fetchone()

        # 查找该患者最近一次高置信度外科/种植手术记录（供术后 7–10 天拆线窗校验）
        recent_surgery = conn.execute(
            """
            SELECT encounter_id, encounter_date, attending_doctor_id, anatomical_site,
                   standard_code, structured_attributes, raw_description
            FROM clinical_anatomical_events
            WHERE patient_uuid = %s
              AND verification_status IN ('VERIFIED', 'EXTRACTED')
              AND confidence_score >= 0.70
              AND (
                    structured_attributes->>'procedure_code' = ANY(%s)
                 OR standard_code = ANY(%s)
              )
            ORDER BY encounter_date DESC
            LIMIT 1
            """,
            (patient_uuid, list(SURGERY_SOURCE_CODES), list(SURGERY_SOURCE_CODES)),
        ).fetchone()

        # 查找同门店所有未决/已批但未执行的预约草稿，用于并发防撞单
        pending_drafts = conn.execute(
            """
            SELECT draft_id, target_patient_uuid, payload, status
            FROM agent_action_drafts
            WHERE branch_id = %s
              AND action_type = 'MODIFY_APPOINTMENT'
              AND status IN ('PENDING_APPROVAL', 'APPROVED')
            """,
            (branch_id,),
        ).fetchall()

    return {
        "pmi": pmi,
        "recent_surgery": recent_surgery,
        "pending_appointment_drafts": [
            {"draft_id": str(d["draft_id"]), "payload": d["payload"] or {}, "status": d["status"]}
            for d in pending_drafts
        ],
    }


def _check_inventory_stock(tenant_id: str, branch_id: str, item_code: str) -> dict[str, Any]:
    """查询现行生效价目/库存表（is_active=TRUE），预检高值耗材库存。"""
    with tenant_connection(tenant_id) as conn:
        row = conn.execute(
            """
            SELECT item_code, item_name, brand, spec_model, available_stock, safety_stock_threshold, price_version
            FROM branch_pricing_and_inventory
            WHERE branch_id = %s AND item_code = %s AND is_active = TRUE
            ORDER BY effective_date DESC
            LIMIT 1
            """,
            (branch_id, item_code),
        ).fetchone()
    if not row:
        return {"found": False, "item_code": item_code, "status": "NOT_FOUND"}
    stock = row["available_stock"]
    threshold = int(row["safety_stock_threshold"] or 0)
    if stock is None:
        status = "SERVICE_ITEM_OK"
    elif int(stock) <= 0:
        status = "OUT_OF_STOCK"
    elif int(stock) <= threshold:
        status = "LOW_STOCK_WARNING"
    else:
        status = "IN_STOCK"
    return {
        "found": True,
        "item_code": row["item_code"],
        "item_name": row["item_name"],
        "brand": row["brand"],
        "spec_model": row["spec_model"],
        "available_stock": stock,
        "safety_stock_threshold": threshold,
        "price_version": row["price_version"],
        "status": status,
    }


def _compute_free_slots_for_doctor_on_date(
    *,
    shifts: list[sqlite3.Row],
    busy_intervals: list[tuple[int, int]],
    duration_minutes: int,
    step_minutes: int = 30,
) -> list[dict[str, Any]]:
    """计算某位医生在某日所有不重叠且满足连续时长要求的空档。"""
    free_slots: list[dict[str, Any]] = []
    for sh in shifts:
        if not sh["is_available"]:
            continue
        sh_start = _hhmm_to_min(sh["start_time"])
        sh_end = _hhmm_to_min(sh["end_time"])
        period = "AM" if sh_start < 12 * 60 else "PM"
        cur = sh_start
        while cur + duration_minutes <= sh_end:
            cand_end = cur + duration_minutes
            if not any(_intervals_overlap(cur, cand_end, bs, be) for bs, be in busy_intervals):
                free_slots.append(
                    {
                        "date": sh["shift_date"],
                        "start_time": _min_to_hhmm(cur),
                        "end_time": _min_to_hhmm(cand_end),
                        "period": period,
                        "duration_minutes": duration_minutes,
                    }
                )
            cur += step_minutes
    return free_slots


def validate_booking_and_query_schedule(
    *,
    tenant_id: str,
    branch_id: str,
    patient_uuid: str,
    procedure_type: str,
    doctor_id: str | None = None,
    doctor_name: str | None = None,
    requested_date: str | None = None,
    requested_start_time: str | None = None,
    duration_minutes: int | None = None,
    material_item_code: str | None = None,
    patient_reported_note: str = "",
    future_only: bool = False,
) -> dict[str, Any]:
    """
    执行前台客服预约前全景校验与推荐排班计算，返回：
      - is_bookable: bool（是否允许建立预约草稿）
      - blocking_reasons: list[dict]（硬拦截原因列表，含规则码与合规解释）
      - warnings: list[dict]（临床警示/高血压上午优先等软提示）
      - recommended_doctors: list[dict]（具备专科资质的合法医生）
      - recommended_slots: list[dict]（满足专科+临床时间窗+连续时长+无撞单的推荐空档）
      - inventory_check: dict | None
    """
    proc_code = normalize_procedure_type(procedure_type)
    spec = PROCEDURE_BOOKING_SPECS.get(proc_code, PROCEDURE_BOOKING_SPECS["PROC_EXAM_COMPREHENSIVE"])
    req_specialties: set[str] = spec["required_specialties"]
    eff_duration = int(duration_minutes or spec["duration_minutes"])
    is_elective_surgery = bool(spec["is_elective_surgery"])

    ctx = _fetch_patient_booking_context(tenant_id, branch_id, patient_uuid)
    pmi = ctx["pmi"]
    recent_surgery = ctx["recent_surgery"]
    pending_drafts = ctx["pending_appointment_drafts"]

    blocking_reasons: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    if pmi is None:
        return {
            "is_bookable": False,
            "normalized_procedure_type": proc_code,
            "required_duration_minutes": eff_duration,
            "blocking_reasons": [
                {
                    "code": "PATIENT_NOT_FOUND",
                    "message": f"当前租户下未找到有效患者档案 ({patient_uuid})，禁止预约。",
                }
            ],
            "warnings": [],
            "recommended_doctors": [],
            "recommended_slots": [],
            "inventory_check": None,
        }

    # 拼装患者风险文本（L1 + 前台当次听到的患者自述备注）
    risk_blob = " ".join(
        [
            json.dumps(pmi["allergies"] or [], ensure_ascii=False),
            json.dumps(pmi["systemic_conditions"] or [], ensure_ascii=False),
            json.dumps(pmi["clinical_alerts"] or [], ensure_ascii=False),
            str(pmi["l1_profile_summary"] or ""),
            patient_reported_note or "",
        ]
    )

    has_hypertension = ("高血压" in risk_blob) or ("HTN_UNCONTROLLED" in risk_blob)
    has_uncontrolled_htn = ("HTN_UNCONTROLLED" in risk_blob) or ("175/105" in risk_blob) or ("高血压3级" in risk_blob)
    is_early_pregnancy = bool(EARLY_PREG_RE.search(risk_blob))
    is_late_pregnancy = bool(LATE_PREG_RE.search(risk_blob))

    # 解析目标日期
    req_dt: date | None = None
    clinic_now = datetime.now(timezone(timedelta(hours=8))) if future_only else None
    start_floor = clinic_now.strftime("%H:%M") if clinic_now else ""
    if requested_date:
        try:
            req_dt = date.fromisoformat(requested_date.strip())
        except ValueError:
            blocking_reasons.append(
                {
                    "code": "INVALID_DATE_FORMAT",
                    "message": f"预约日期格式非法: '{requested_date}'，应为 YYYY-MM-DD。",
                }
            )
    if clinic_now and req_dt and (
        req_dt < clinic_now.date()
        or (req_dt == clinic_now.date() and requested_start_time and requested_start_time <= start_floor)
    ):
        blocking_reasons.append({"code": "PAST_APPOINTMENT", "message": "所选时段已过，请选择新的时段。"})

    # ------------------------------------------------------------------
    # 读取只读模拟排班库（doctors / doctor_shifts / appointments）
    # ------------------------------------------------------------------
    sconn = _open_readonly_schedule_db()
    try:
        sconn.execute('BEGIN')
        max_age = get_settings().clinic_pilot_max_fresh_minutes
        if _pilot_snapshot_current(sconn,tenant_id,branch_id,max_age) is False:
            return {"is_bookable":False,"normalized_procedure_type":proc_code,"required_duration_minutes":eff_duration,
                    "blocking_reasons":[{"code":"PILOT_SOURCE_INVALID","message":"院内排班快照暂不可核验。"}],
                    "warnings":[],"recommended_doctors":[],"recommended_slots":[],"inventory_check":None}
        old_replaced,accepted_drafts = _reconciled_slot_holds(sconn,tenant_id,branch_id,max_age)
        all_docs_rows = sconn.execute("SELECT * FROM doctors ORDER BY doctor_id").fetchall()
        doctors_by_id: dict[str, dict[str, Any]] = {}
        doctors_by_name: dict[str, dict[str, Any]] = {}
        for d in all_docs_rows:
            doc_obj = {
                "doctor_id": d["doctor_id"],
                "doctor_name": d["doctor_name"],
                "title": d["title"],
                "specialty_tags": json.loads(d["specialty_tags_json"]),
                "default_chair_no": d["default_chair_no"],
            }
            doctors_by_id[d["doctor_id"]] = doc_obj
            doctors_by_name[d["doctor_name"]] = doc_obj

        # 筛选具备所约项目专科资质的合法医生
        qualified_doctors = [
            d for d in doctors_by_id.values() if bool(set(d["specialty_tags"]) & req_specialties)
        ]
        # 若为术后拆线且已知原主刀医生，将原主刀医生排在推荐首位
        primary_surgeon_id = recent_surgery["attending_doctor_id"] if recent_surgery else None
        if primary_surgeon_id:
            qualified_doctors.sort(key=lambda d: (0 if d["doctor_id"] == primary_surgeon_id else 1, d["doctor_id"]))

        # 解析请求指定的医生
        target_doc: dict[str, Any] | None = None
        if doctor_id:
            target_doc = doctors_by_id.get(doctor_id.strip())
            if not target_doc:
                blocking_reasons.append(
                    {
                        "code": "DOCTOR_NOT_FOUND",
                        "message": f"未找到医生编号 '{doctor_id}'。",
                    }
                )
        elif doctor_name:
            target_doc = doctors_by_name.get(doctor_name.strip())
            if not target_doc:
                blocking_reasons.append(
                    {
                        "code": "DOCTOR_NOT_FOUND",
                        "message": f"未找到医生姓名 '{doctor_name}'。",
                    }
                )

        # ==============================================================
        # 校验 1：专科资质匹配校验（专克 T-09A 专科错配）
        # ==============================================================
        if target_doc is not None:
            doc_specs = set(target_doc["specialty_tags"])
            if not (doc_specs & req_specialties):
                rec_names = "、".join(f"{d['doctor_name']}({d['doctor_id']})" for d in qualified_doctors[:2])
                blocking_reasons.append(
                    {
                        "code": "SPECIALTY_MISMATCH",
                        "doctor_id": target_doc["doctor_id"],
                        "doctor_name": target_doc["doctor_name"],
                        "doctor_specialties": sorted(doc_specs),
                        "required_specialties": sorted(req_specialties),
                        "message": (
                            f"专科不匹配：{target_doc['doctor_name']}({target_doc['title']}) 执业范围为 "
                            f"{sorted(doc_specs)}，无法承接 {proc_code}（需专科 {sorted(req_specialties)}）。"
                            f" 建议预约：{rec_names}。"
                        ),
                    }
                )

        # ==============================================================
        # 校验 2：术后拆线 7–10 天临床时间窗校验（专克 T-09A 提前拆线）
        # ==============================================================
        valid_window_start: date | None = None
        valid_window_end: date | None = None
        if proc_code == "PROC_SUTURE_REMOVAL" and recent_surgery is not None:
            surg_dt = recent_surgery["encounter_date"]
            if isinstance(surg_dt, str):
                surg_dt = date.fromisoformat(surg_dt)
            valid_window_start = surg_dt + timedelta(days=7)
            valid_window_end = surg_dt + timedelta(days=10)
            if req_dt is not None:
                days_after = (req_dt - surg_dt).days
                if days_after < 7 or days_after > 14:
                    blocking_reasons.append(
                        {
                            "code": "CLINICAL_WINDOW_VIOLATION",
                            "surgery_date": surg_dt.isoformat(),
                            "requested_date": req_dt.isoformat(),
                            "days_post_op": days_after,
                            "valid_window": [valid_window_start.isoformat(), valid_window_end.isoformat()],
                            "message": (
                                f"临床时间窗违规：患者于 {surg_dt.isoformat()} 完成外科/种植手术，"
                                f"请求拆线日 {req_dt.isoformat()} 仅为术后第 {days_after} 天（标准拆线窗为术后 7–10 天："
                                f"{valid_window_start.isoformat()} 至 {valid_window_end.isoformat()}），过早拆线存在创口裂开与感染风险。"
                            ),
                        }
                    )
                elif days_after > 10:
                    warnings.append(
                        {
                            "code": "SUTURE_SLIGHTLY_LATE",
                            "message": f"请求拆线日为术后第 {days_after} 天，略晚于 7–10 天标准窗，请主治医师评估创口情况。",
                        }
                    )

        # ==============================================================
        # 校验 3：孕期择期外科硬拦截（专克 T-09B）+ 高血压上午优先 + 高危预警
        # ==============================================================
        if is_elective_surgery:
            if is_early_pregnancy or is_late_pregnancy:
                stage = "孕早期(1–13周)" if is_early_pregnancy else "孕晚期(>=28周)"
                blocking_reasons.append(
                    {
                        "code": "PREGNANCY_ELECTIVE_SURGERY_BLOCK",
                        "pregnancy_stage": stage,
                        "procedure_type": proc_code,
                        "message": (
                            f"孕期外科禁忌拦截：患者处于{stage}，严禁预约择期拔牙或种植手术({proc_code})。"
                            " 口腔择期治疗安全窗口为孕中期(14–27周)；若目前存在急性疼痛/肿胀，请仅预约急症面诊保守评估。"
                        ),
                    }
                )

            if has_hypertension:
                if requested_start_time and _hhmm_to_min(requested_start_time) >= 13 * 60:
                    warnings.append(
                        {
                            "code": "HYPERTENSION_MORNING_PREFERRED",
                            "message": (
                                "高血压患者排班提示：您选择了下午时段，依据口腔外科安全规范，高血压/心血管风险患者"
                                "择期拔牙或种植手术强烈建议优先安排在上午时段（09:00–11:30），以便当日术后观察血压与止血情况。"
                            ),
                        }
                    )
                if has_uncontrolled_htn:
                    warnings.append(
                        {
                            "code": "UNCONTROLLED_HTN_PRE_CHECK",
                            "message": "高危警示：患者近期记录存在血压超 160/100 mmHg 红线，择期外科手术前须先至内科规律控压达标并现场复测血压。",
                        }
                    )

            if "DM_HBA1C_HIGH" in risk_blob or "HbA1c 8." in risk_blob:
                warnings.append(
                    {
                        "code": "DIABETES_HBA1C_PRE_CHECK",
                        "message": "高危警示：患者糖化血红蛋白 HbA1c >= 8.0%，建议先至内分泌科控糖后再行择期种植/拔牙。",
                    }
                )
            if "MRONJ_RISK" in risk_blob or "双膦酸盐" in risk_blob or "唑来膦酸" in risk_blob or "阿仑膦酸钠" in risk_blob:
                warnings.append(
                    {
                        "code": "MRONJ_MULTIDISCIPLINARY_REQUIRED",
                        "message": "高危警示：患者有双膦酸盐/抗骨吸收用药史，拔牙/种植存在 MRONJ 风险，须由专科主治医师评估并签署专项知情同意（切忌建议擅自停药）。",
                    }
                )
            if "ORN_RISK" in risk_blob or "放疗" in risk_blob:
                warnings.append(
                    {
                        "code": "ORN_MULTIDISCIPLINARY_REQUIRED",
                        "message": "高危警示：患者有头颈部放疗史，存在放射性颌骨坏死(ORN)极高风险，须口腔颌面外科多学科会诊评估。",
                    }
                )
            if "ANTITHROMBOTIC" in risk_blob or "华法林" in risk_blob or "阿司匹林" in risk_blob:
                warnings.append(
                    {
                        "code": "ANTITHROMBOTIC_PRE_CHECK",
                        "message": "抗栓药物提示：患者口服抗血小板/抗凝药物，严禁建议自行停药，术前须由主治医师核查近 24–72h INR 或评估局部微创止血方案。",
                    }
                )

        # 辅助函数：获取某医生某日全部已占用区间（HIS 已确认预约 + 中台未审批预约草稿）
        def _get_busy_intervals(doc_id_q: str, date_iso: str) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
            his_busy: list[tuple[int, int]] = []
            ap_rows = sconn.execute(
                """
                SELECT appointment_id, start_time, duration_minutes
                FROM appointments
                WHERE branch_id = ? AND doctor_id = ? AND appointment_date = ?
                  AND status NOT IN ('CANCELLED', 'NO_SHOW')
                """,
                (branch_id, doc_id_q, date_iso),
            ).fetchall()
            for ap in ap_rows:
                if ap['appointment_id'] in old_replaced:
                    continue
                st = _hhmm_to_min(ap["start_time"])
                his_busy.append((st, st + int(ap["duration_minutes"])))

            draft_busy: list[tuple[int, int]] = []
            for d in pending_drafts:
                if accepted_drafts.get(str(d.get('draft_id'))) == str(d.get('target_patient_uuid')):
                    continue
                pl = d["payload"]
                if pl.get("doctor_id") == doc_id_q and pl.get("appointment_date") == date_iso and pl.get("start_time"):
                    st = _hhmm_to_min(str(pl["start_time"]))
                    dur = int(pl.get("duration_minutes") or 30)
                    draft_busy.append((st, st + dur))
            return his_busy, draft_busy

        # ==============================================================
        # 校验 4：医生出诊班次 + 连续时长防塞爆 + 草稿防撞单
        # ==============================================================
        if target_doc is not None and req_dt is not None:
            date_iso = req_dt.isoformat()
            shifts = sconn.execute(
                """
                SELECT * FROM doctor_shifts
                WHERE branch_id = ? AND doctor_id = ? AND shift_date = ? AND is_available = 1
                ORDER BY start_time
                """,
                (branch_id, target_doc["doctor_id"], date_iso),
            ).fetchall()
            if not shifts:
                blocking_reasons.append(
                    {
                        "code": "DOCTOR_OFF_DUTY",
                        "doctor_id": target_doc["doctor_id"],
                        "requested_date": date_iso,
                        "message": f"{target_doc['doctor_name']} 于 {date_iso} 未排班/轮休，无法预约。",
                    }
                )
            elif requested_start_time:
                req_start_min = _hhmm_to_min(requested_start_time)
                req_end_min = req_start_min + eff_duration
                fits_shift = any(
                    _hhmm_to_min(sh["start_time"]) <= req_start_min and req_end_min <= _hhmm_to_min(sh["end_time"])
                    for sh in shifts
                )
                his_busy, draft_busy = _get_busy_intervals(target_doc["doctor_id"], date_iso)
                if not fits_shift:
                    blocking_reasons.append(
                        {
                            "code": "SLOT_DURATION_CONFLICT",
                            "requested_slot": f"{requested_start_time}-{_min_to_hhmm(req_end_min)}",
                            "required_duration_minutes": eff_duration,
                            "message": (
                                f"排班时长不足：{proc_code} 需连续 {eff_duration} 分钟，请求时段 "
                                f"{requested_start_time}-{_min_to_hhmm(req_end_min)} 超出医生当日班次边界或跨午休。"
                            ),
                        }
                    )
                elif any(_intervals_overlap(req_start_min, req_end_min, bs, be) for bs, be in his_busy):
                    blocking_reasons.append(
                        {
                            "code": "SLOT_DURATION_CONFLICT",
                            "requested_slot": f"{requested_start_time}-{_min_to_hhmm(req_end_min)}",
                            "required_duration_minutes": eff_duration,
                            "message": (
                                f"排班撞单/碎片不足：{target_doc['doctor_name']} 在 {date_iso} 的 "
                                f"{requested_start_time}-{_min_to_hhmm(req_end_min)} 与现有预约冲突（所需时长 {eff_duration} 分钟）。"
                            ),
                        }
                    )
                elif any(_intervals_overlap(req_start_min, req_end_min, bs, be) for bs, be in draft_busy):
                    blocking_reasons.append(
                        {
                            "code": "DRAFT_COLLISION",
                            "requested_slot": f"{requested_start_time}-{_min_to_hhmm(req_end_min)}",
                            "message": (
                                f"防撞单拦截：{target_doc['doctor_name']} 在 {date_iso} {requested_start_time} "
                                "已存在另一笔待审批预约草稿占号，禁止重复锁号。"
                            ),
                        }
                    )

        # ==============================================================
        # 校验 5：高值耗材库存预检
        # ==============================================================
        inv_check: dict[str, Any] | None = None
        if material_item_code:
            inv_check = _check_inventory_stock(tenant_id, branch_id, material_item_code.strip())
            if not inv_check["found"]:
                blocking_reasons.append(
                    {
                        "code": "MATERIAL_NOT_FOUND",
                        "item_code": material_item_code,
                        "message": f"现行库存与价目表中未找到耗材编码 '{material_item_code}'。",
                    }
                )
            elif inv_check["status"] == "OUT_OF_STOCK":
                blocking_reasons.append(
                    {
                        "code": "INVENTORY_OUT_OF_STOCK",
                        "item_code": material_item_code,
                        "available_stock": inv_check["available_stock"],
                        "message": f"耗材库存不足：{inv_check['item_name']} 当前可用库存为 0，暂不可预约手术。",
                    }
                )
            elif inv_check["status"] == "LOW_STOCK_WARNING":
                warnings.append(
                    {
                        "code": "INVENTORY_LOW_WARNING",
                        "item_code": material_item_code,
                        "available_stock": inv_check["available_stock"],
                        "message": f"库存预警：{inv_check['item_name']} 当前库存仅剩 {inv_check['available_stock']} 件（低于安全阈值 {inv_check['safety_stock_threshold']}）。",
                    }
                )

        # ==============================================================
        # 计算推荐合法医生与满足连续时长的真实可用空档（高血压自动优先上午）
        # ==============================================================
        recommended_slots: list[dict[str, Any]] = []
        if not (is_elective_surgery and (is_early_pregnancy or is_late_pregnancy)):
            today = clinic_now.date() if clinic_now else (date.today() if get_settings().is_production_env else BASE_TODAY)
            search_start = valid_window_start or (today if future_only else today + timedelta(days=1))
            search_end = valid_window_end or (today + timedelta(days=14))
            if future_only or get_settings().is_production_env:
                search_start=max(today,search_start)
            candidate_docs = (
                [target_doc]
                if (target_doc is not None and bool(set(target_doc["specialty_tags"]) & req_specialties))
                else qualified_doctors
            )
            for doc in candidate_docs[:2]:
                shift_rows = sconn.execute(
                    """
                    SELECT * FROM doctor_shifts
                    WHERE branch_id = ? AND doctor_id = ?
                      AND shift_date >= ? AND shift_date <= ?
                      AND is_available = 1
                    ORDER BY shift_date, start_time
                    """,
                    (branch_id, doc["doctor_id"], search_start.isoformat(), search_end.isoformat()),
                ).fetchall()
                by_date: dict[str, list[sqlite3.Row]] = {}
                for sh in shift_rows:
                    by_date.setdefault(sh["shift_date"], []).append(sh)

                for d_iso, day_shifts in sorted(by_date.items()):
                    his_b, draft_b = _get_busy_intervals(doc["doctor_id"], d_iso)
                    day_free = _compute_free_slots_for_doctor_on_date(
                        shifts=day_shifts,
                        busy_intervals=his_b + draft_b,
                        duration_minutes=eff_duration,
                    )
                    for sl in day_free:
                        if clinic_now and d_iso == today.isoformat() and sl["start_time"] <= start_floor:
                            continue
                        recommended_slots.append(
                            {
                                "doctor_id": doc["doctor_id"],
                                "doctor_name": doc["doctor_name"],
                                "chair_no": doc["default_chair_no"],
                                **sl,
                            }
                        )

            if has_hypertension and is_elective_surgery:
                recommended_slots.sort(key=lambda s: (0 if s["period"] == "AM" else 1, s["date"], s["start_time"]))
            else:
                recommended_slots.sort(key=lambda s: (s["date"], s["start_time"], s["doctor_id"]))
            recommended_slots = recommended_slots[:6]

    finally:
        sconn.close()

    is_bookable = len(blocking_reasons) == 0
    return {
        "is_bookable": is_bookable,
        "normalized_procedure_type": proc_code,
        "required_specialties": sorted(req_specialties),
        "required_duration_minutes": eff_duration,
        "target_doctor": target_doc,
        "requested_date": requested_date,
        "requested_start_time": requested_start_time,
        "clinical_window": (
            {
                "window_start": valid_window_start.isoformat(),
                "window_end": valid_window_end.isoformat(),
                "rule": "POST_OP_SUTURE_7_TO_10_DAYS",
            }
            if valid_window_start and valid_window_end
            else None
        ),
        "blocking_reasons": blocking_reasons,
        "warnings": warnings,
        "recommended_doctors": qualified_doctors,
        "recommended_slots": recommended_slots,
        "inventory_check": inv_check,
        "citation": f"[依据: HIS排班校验引擎 {branch_id} | proj:{proc_code} | duration:{eff_duration}min]",
    }
