"""
口腔 3D 32 颗 FDI 牙位数字孪生融合与脱敏投影引擎。
========================================================================
核心职责：
  1. 维护标准 ISO 3950 FDI 成人 32 颗恒牙完整解剖元数据（11–18, 21–28, 31–38, 41–48）；
  2. 融合「影像部门拍出上传的 3D 牙位扫描快照」+「PG16 临床时间轴」+「Agent 自动清洗冲突隔离/患者自述层」
     +「全身高危用药/过敏警示」+「诊所关联影像元数据」，实时生成每一颗牙的真实 3D 形态与全量临床数据；
  3. 严格处理“真实缺牙（MISSING）”及演进逻辑：
     - 已核验拔除/缺牙 -> 真实缺牙空位（is_missing=True），若后续有已核验种植体植入 -> 演进为 IMPLANT 且保留拔牙历史；
     - 已核验缺牙后若收到冲突补牙/治疗记录 -> 保持真实缺牙空位并点亮红色冲突隔离环（has_conflict=True）；
     - 患者自述（置信度封顶 0.60）叠加琥珀自述提示环，绝不覆盖医生已核验实体事实；
  4. 提供面向患者的严格脱敏投影（build_patient_facing_dental_twin）：
     仅输出医生已发布（RELEASED_TO_PATIENT）的 3D 牙位状态与通俗说明，绝不泄露中台内部置信度、清洗冲突日志或工号。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import json
import re
from typing import Any, Literal

from dental_hub.knowledge.terminology import get_dental_core

ToothCondition = Literal[
    "HEALTHY",
    "MISSING",
    "IMPLANT",
    "ROOT_CANAL",
    "CROWN",
    "FILLING",
    "CARIES",
    "IMPACTED",
    "PERIO",
]

ToothType = Literal["INCISOR", "CANINE", "PREMOLAR", "MOLAR"]

CONDITION_LABELS: dict[str, str] = {
    "HEALTHY": "健康正常",
    "MISSING": "缺牙（已拔除/缺失）",
    "IMPLANT": "种植体修复",
    "ROOT_CANAL": "根管治疗",
    "CROWN": "全瓷冠/修复体",
    "FILLING": "补牙（树脂充填）",
    "CARIES": "龋齿/病灶待治",
    "IMPACTED": "阻生齿",
    "PERIO": "牙周异常",
}

SCAN_MODALITY_LABELS: dict[str, str] = {
    "INTRAORAL_3D": "口内 3D 光学扫描",
    "CBCT_3D": "CBCT 锥形束三维重建",
    "PANORAMIC_MAPPED": "二维 X 光片自动清洗重建 3D",
    "CLINICAL_CHART": "临床全口牙位建档",
}

SNAPSHOT_STATUS_LABELS: dict[str, str] = {
    "CAPTURED": "数据中台已由 X 光片自动清洗生成 3D · 待医生核验",
    "DOCTOR_REVIEWED": "医生已复核 · 未发患者",
    "RELEASED_TO_PATIENT": "医生已核验并发送给患者",
}

# 标准 FDI 32 颗恒牙：按象限位置和解剖名完整定义
_QUADRANT_NAME = {1: "右上", 2: "左上", 3: "左下", 4: "右下"}
_POSITION_SPEC: dict[int, tuple[str, ToothType]] = {
    1: ("中切牙", "INCISOR"),
    2: ("侧切牙", "INCISOR"),
    3: ("尖牙", "CANINE"),
    4: ("第一前磨牙", "PREMOLAR"),
    5: ("第二前磨牙", "PREMOLAR"),
    6: ("第一磨牙", "MOLAR"),
    7: ("第二磨牙", "MOLAR"),
    8: ("第三磨牙（智齿）", "MOLAR"),
}


@dataclass(frozen=True)
class ToothMeta:
    fdi: str
    quadrant: int
    position: int
    arch: Literal["UPPER", "LOWER"]
    side: Literal["RIGHT", "LEFT"]
    tooth_type: ToothType
    name_zh: str


FDI_TEETH_CATALOG: list[ToothMeta] = []
for _q in (1, 2, 3, 4):
    for _pos in range(1, 9):
        _p_name, _t_type = _POSITION_SPEC[_pos]
        FDI_TEETH_CATALOG.append(
            ToothMeta(
                fdi=f"{_q}{_pos}",
                quadrant=_q,
                position=_pos,
                arch="UPPER" if _q in (1, 2) else "LOWER",
                side="RIGHT" if _q in (1, 4) else "LEFT",
                tooth_type=_t_type,
                name_zh=f"{_QUADRANT_NAME[_q]}{_p_name}",
            )
        )

FDI_META_BY_CODE: dict[str, ToothMeta] = {m.fdi: m for m in FDI_TEETH_CATALOG}
VALID_FDI_CODES: frozenset[str] = frozenset(FDI_META_BY_CODE.keys())
VALID_CONDITIONS: frozenset[str] = frozenset(CONDITION_LABELS.keys())

# 临床关键词 -> 3D 真实形态识别规则（按临床决定性排列）
_RE_MISSING = re.compile(r"拔除|已拔|拔牙|拔智齿|缺牙|缺失|失牙|游离端缺|MISSING|EXTRACTION|K08\.1", re.I)
_RE_ROOT_CANAL = re.compile(r"根管|牙髓治疗|抽神经|RCT|ROOT_CANAL|PROC_ROOT_CANAL", re.I)
_RE_CROWN = re.compile(r"全瓷冠|牙冠|戴冠|烤瓷|贴面|嵌体|桥体|CROWN|PROC_CROWN|RESTORATION", re.I)
_RE_FILLING = re.compile(r"补牙|树脂|充填|垫底|FILLING|PROC_FILLING|COMPOSITE", re.I)
_RE_IMPACTED = re.compile(r"阻生|水平阻生|低位阻生|萌出不全|智齿冠周|智齿.{0,8}(?:肿|痛|发炎|疼|冠周)|IMPACTED", re.I)
_RE_CARIES = re.compile(r"龋|蛀牙|虫牙|深龋|中龋|浅龋|牙髓炎|根尖周炎|冷热敏感|咬合痛|牙痛|CARIES|K02|K04", re.I)
_RE_PERIO = re.compile(r"牙周炎|牙周病|牙周袋|牙周萎缩|牙周支持骨|龈下刮治|牙槽骨(?:水平|垂直)?吸收|松动|牙龈退缩|牙龈萎缩|PERIO|SRP|K05", re.I)
_RE_FDI_EXPLICIT = re.compile(r"(?<![0-9])([1-4][1-8])(?![0-9])")
# 关键防误匹配：单个数字牙位（如“左下2”）后严禁紧跟第二个数字（避免把“左下36”误切成“左下3 -> 33”）
_RE_COLLOQUIAL_TOOTH = re.compile(
    r"(右上|左上|左下|右下)\s*(?:([1-8])(?![0-9])|(一|二|三|四|五|六|七|八|中切牙|侧切牙|门牙|尖牙|虎牙|第一前磨牙|第二前磨牙|第一磨牙|第二磨牙|第三磨牙|智齿|尽头牙|大牙|六龄齿))"
)
_RE_STRIP_NON_FDI = re.compile(
    r"(?:患者已完成线上预约|已收到您的预约申请|预约医生|预约时段)[^。！？!\n]*"
    r"|20\d{2}[-/.年]\d{1,2}[-/.月]\d{1,2}日?"
    r"|\b\d{1,2}:\d{2}(?::\d{2})?\b"
    r"|(?<!\d)1[3-9]\d{9}(?!\d)"
    r"|[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
    r"|[¥￥]\s*\d+(?:\.\d+)?"
    r"|\d+(?:\.\d+)?\s*(?:元|块|万|岁|个月|月龄|天|周|年|mm|cm|小时|分钟|颗|次|kVp|mA)"
    r"|第\s*\d+\s*阶段"
    r"|(?:DOC|IMG|ADM|PT|VP|OPG|PA)[-_]?\d+"
)
_RE_NORMAL_NEGATIVE = re.compile(
    r"无明显|无异常|未见异常|位置正常|形态完整|叩\s*\(-\)|松\s*\(-\)|未见松动|对颌.*正常|邻牙.*无明显|无红肿|保护邻牙|排除.*吸收"
)
_QUAD_PREFIX = {"右上": "1", "左上": "2", "左下": "3", "右下": "4"}
_POS_TOKEN_MAP = {
    "1": "1", "一": "1", "中切牙": "1", "门牙": "1",
    "2": "2", "二": "2", "侧切牙": "2",
    "3": "3", "三": "3", "尖牙": "3", "虎牙": "3",
    "4": "4", "四": "4", "第一前磨牙": "4",
    "5": "5", "五": "5", "第二前磨牙": "5",
    "6": "6", "六": "6", "第一磨牙": "6", "大牙": "6", "六龄齿": "6",
    "7": "7", "七": "7", "第二磨牙": "7",
    "8": "8", "八": "8", "第三磨牙": "8", "智齿": "8", "尽头牙": "8",
}


def _sanitize_text_for_fdi(text: str | None) -> str:
    """提取牙位前先剥离日期时间、手机号、金额、年龄、UUID、预约播报等非牙位数字噪音。"""
    if not text:
        return ""
    return _RE_STRIP_NON_FDI.sub(" ", text)


def _extract_colloquial_fdi_codes(text: str | None) -> list[str]:
    """将患者中文口语象限描述（如「左下2右下2缺牙」「右下智齿」「左下大牙」）精准映射为标准 FDI 编码。"""
    cleaned = _sanitize_text_for_fdi(text)
    if not cleaned:
        return []
    found: list[str] = []
    for m in _RE_COLLOQUIAL_TOOTH.finditer(cleaned):
        q = _QUAD_PREFIX.get(m.group(1))
        pos_raw = m.group(2) or m.group(3)
        p = _POS_TOKEN_MAP.get(pos_raw or "")
        if q and p:
            code = f"{q}{p}"
            if code in VALID_FDI_CODES and code not in found:
                found.append(code)
    return found


_RE_SUBCLAUSE_SPLIT = re.compile(
    r"[、/|]|(?:\s*(?:以及|及|与|和)\s*(?=(?:[1-4][1-8]|右上|左上|左下|右下|上右|上左|下左|下右)))"
)


def _extract_codes_in_span(span: str) -> list[str]:
    cleaned = _sanitize_text_for_fdi(span)
    codes: list[str] = []
    for m in _RE_FDI_EXPLICIT.finditer(cleaned):
        c = m.group(1)
        if c in VALID_FDI_CODES and c not in codes:
            codes.append(c)
    for c in _extract_colloquial_fdi_codes(cleaned):
        if c not in codes:
            codes.append(c)
    return codes


def extract_clinical_semantic_bundle(
    text: str | None,
    *,
    is_treatment_plan: bool = False,
    signed_exam: bool = False,
) -> dict[str, Any]:
    """
    统一调用 Rust `dental-fdi` 语义断言层（Schema v1），严格分流：
    - active_findings: 仅患者本人、肯定、当前/已完成、无冲突的现症与修复体；
    - plan_items: 未来/治疗计划项（绝不混入现症）；
    - negated_conditions: 局部否定列表（绝不清除同牙已有修复体，绝不推整牙健康）；
    - explicit_healthy_fdi: 明确整牙健康集合；
    - unresolved: 他人表述、咨询、不确定、冲突或未知语义；
    原生扩展故障或缺失 Schema v1 时停止新语义推断并返回 status='unavailable'，严禁回退宽泛正则。
    """
    if not text or not text.strip():
        return {
            "status": "ok",
            "assertion_schema_version": 1,
            "active_findings": [],
            "plan_items": [],
            "negated_conditions": [],
            "explicit_healthy_fdi": [],
            "unresolved": [],
            "assertions": [],
        }

    core = get_dental_core()
    if core is None:
        return {
            "status": "unavailable",
            "assertion_schema_version": None,
            "active_findings": [],
            "plan_items": [],
            "negated_conditions": [],
            "explicit_healthy_fdi": [],
            "unresolved": [],
            "assertions": [],
            "error": "native_core_unavailable",
        }

    try:
        source_text = core.signed_exam_text(text) if signed_exam else text
        parsed = core.parse_clinical_text(source_text, bool(is_treatment_plan))
    except Exception as exc:
        return {
            "status": "unavailable",
            "assertion_schema_version": None,
            "active_findings": [],
            "plan_items": [],
            "negated_conditions": [],
            "explicit_healthy_fdi": [],
            "unresolved": [],
            "assertions": [],
            "error": f"{type(exc).__name__}: {exc}",
        }

    schema_ver = parsed.get("assertion_schema_version")
    assertions = parsed.get("assertions")
    if schema_ver != 1 or not isinstance(assertions, list):
        return {
            "status": "unavailable",
            "assertion_schema_version": schema_ver,
            "active_findings": [],
            "plan_items": [],
            "negated_conditions": [],
            "explicit_healthy_fdi": [],
            "unresolved": [],
            "assertions": [],
            "error": f"assertion_schema_mismatch:{schema_ver!r}",
        }

    by_fdi_candidates: dict[str, list[dict[str, Any]]] = {}
    conflicted_fdis: set[str] = set()
    plan_items: list[dict[str, Any]] = []
    negated_conditions: list[dict[str, Any]] = []
    explicit_healthy_set: set[str] = set()
    unresolved: list[dict[str, Any]] = []

    for a in assertions:
        fdi = str(a.get("fdi_code") or "").strip()
        cond = a.get("condition")
        subject = str(a.get("subject") or "UNKNOWN")
        polarity = str(a.get("polarity") or "UNCERTAIN")
        temporality = str(a.get("temporality") or "UNKNOWN")
        intent = str(a.get("intent") or "UNKNOWN")
        excerpt = str(a.get("clause_excerpt") or "").strip()
        sb = int(a.get("start_byte") or 0)
        eb = int(a.get("end_byte") or 0)
        conflict_reason = a.get("conflict_reason")

        if conflict_reason:
            if fdi in VALID_FDI_CODES:
                conflicted_fdis.add(fdi)
            unresolved.append({"fdi": fdi or None, "condition": cond, "reason": "CONFLICTING_ASSERTIONS", "detail": str(conflict_reason), "start_byte": sb, "end_byte": eb})
            continue
        if subject != "PATIENT":
            unresolved.append({"fdi": fdi or None, "condition": cond, "reason": "OTHER_SUBJECT", "start_byte": sb, "end_byte": eb})
            continue
        if intent == "QUESTION":
            unresolved.append({"fdi": fdi or None, "condition": None, "reason": "QUESTION", "start_byte": sb, "end_byte": eb})
            continue
        if polarity == "AFFIRMED" and intent == "EXPLICIT_HEALTHY" and fdi in VALID_FDI_CODES:
            if temporality in ("CURRENT", "COMPLETED"):
                explicit_healthy_set.add(fdi)
            continue
        if polarity == "NEGATED":
            if fdi in VALID_FDI_CODES and cond in VALID_CONDITIONS and cond != "HEALTHY":
                negated_conditions.append(
                    {
                        "fdi": fdi,
                        "condition": str(cond),
                        "temporality": temporality,
                        "intent": intent,
                        "clause_excerpt": excerpt[:180],
                        "start_byte": sb,
                        "end_byte": eb,
                    }
                )
            else:
                unresolved.append({"fdi": fdi or None, "condition": cond, "reason": "NEGATED_UNSPECIFIED", "start_byte": sb, "end_byte": eb})
            continue
        if polarity == "UNCERTAIN":
            unresolved.append({"fdi": fdi or None, "condition": cond, "reason": "UNCERTAIN", "start_byte": sb, "end_byte": eb})
            continue
        if temporality == "PLANNED" or is_treatment_plan:
            if fdi in VALID_FDI_CODES:
                plan_items.append(
                    {
                        "fdi": fdi,
                        "condition": str(cond) if cond else "PLAN",
                        "clause_excerpt": excerpt[:180],
                        "start_byte": sb,
                        "end_byte": eb,
                    }
                )
            continue
        if temporality == "HISTORICAL":
            unresolved.append({"fdi": fdi or None, "condition": cond, "reason": "HISTORICAL_ONLY", "start_byte": sb, "end_byte": eb})
            continue
        if (
            polarity == "AFFIRMED"
            and fdi in VALID_FDI_CODES
            and cond in VALID_CONDITIONS
            and cond != "HEALTHY"
            and temporality in ("CURRENT", "COMPLETED")
            and intent in ("FINDING", "PROCEDURE")
        ):
            by_fdi_candidates.setdefault(fdi, []).append(
                {
                    "fdi": fdi,
                    "condition": str(cond),
                    "temporality": temporality,
                    "intent": intent,
                    "clause_excerpt": excerpt[:180],
                    "start_byte": sb,
                    "end_byte": eb,
                }
            )

    active_findings: list[dict[str, Any]] = []
    for fdi in sorted(by_fdi_candidates.keys()):
        if fdi in conflicted_fdis:
            continue
        cands = by_fdi_candidates[fdi]
        completed = [c for c in cands if c["temporality"] == "COMPLETED"]
        chosen = completed[-1] if completed else cands[-1]
        meta = FDI_META_BY_CODE[fdi]
        cond = chosen["condition"]
        excerpt = chosen["clause_excerpt"]
        active_findings.append(
            {
                "fdi": fdi,
                "condition": cond,
                "note": excerpt,
                "clause_excerpt": excerpt,
                "patient_note": f"{meta.name_zh}（{fdi}号牙）：{CONDITION_LABELS.get(cond, cond)}",
                "temporality": chosen["temporality"],
                "intent": chosen["intent"],
                "start_byte": chosen["start_byte"],
                "end_byte": chosen["end_byte"],
            }
        )

    active_fdi_set = {x["fdi"] for x in active_findings}
    explicit_healthy_fdi = sorted(explicit_healthy_set - conflicted_fdis - active_fdi_set)

    return {
        "status": "ok",
        "assertion_schema_version": 1,
        "active_findings": active_findings,
        "plan_items": plan_items,
        "negated_conditions": negated_conditions,
        "explicit_healthy_fdi": explicit_healthy_fdi,
        "unresolved": unresolved,
        "assertions": assertions,
    }


def extract_teeth_findings_from_text(text: str | None) -> list[dict[str, Any]]:
    """
    委托 Rust `dental-fdi` 语义断言层提取患者本人、肯定、当前/已完成、无冲突的牙位发现。
    明确过滤计划、非患者、未决、局部否定与纯咨询；不再附加预置的“二维 X 光片清洗确认”等失真来源前缀；
    原生扩展不可用时停止推断并返回空列表，严禁回退宽泛正则。
    """
    bundle = extract_clinical_semantic_bundle(text, is_treatment_plan=False)
    if bundle["status"] != "ok":
        return []
    return list(bundle["active_findings"])


_RE_EXPLICIT_HEALTHY_CLEAR = re.compile(
    r"(?:完好|健康|正常牙|形态完整|位置正常|(?:号牙|牙位|牙)正常|未见(?:明显)?异常|无明显异常|无异常)"
)


def extract_explicitly_healthy_fdi(text: str | None) -> set[str]:
    """仅提取明确断言整牙健康/完好/正常的牙位（绝不由“未见龋坏”“尚未拔除”等局部否定填充）。"""
    bundle = extract_clinical_semantic_bundle(text, is_treatment_plan=False)
    if bundle["status"] != "ok":
        return set()
    return set(bundle["explicit_healthy_fdi"])


def _format_concise_tooth_fact(fdi: str, cond: str, raw_hint: str = "") -> str:
    """将冗长口语或长病历蒸馏为极简、精确的临床原子事实短句（<= 42 字，绝无重复括号）。"""
    meta = FDI_META_BY_CODE.get(fdi)
    name_zh = meta.name_zh if meta else f"{fdi}号牙"
    short_cond_label = {
        "MISSING": "真实缺牙",
        "CARIES": "龋坏",
        "IMPACTED": "阻生智齿",
        "IMPLANT": "种植体修复",
        "ROOT_CANAL": "根管治疗",
        "CROWN": "牙冠修复",
        "FILLING": "补牙充填",
        "PERIO": "牙周炎症",
        "HEALTHY": "健康正常",
    }.get(cond, CONDITION_LABELS.get(cond, cond))
    qualifiers: list[str] = []
    if cond == "MISSING":
        if re.search(r"骨量|骨高度|种植", raw_hint):
            qualifiers.append("拟种植骨量评估")
        elif re.search(r"已拔|拔除", raw_hint):
            qualifiers.append("已拔除空槽")
    elif cond == "IMPACTED":
        if re.search(r"水平", raw_hint):
            qualifiers.append("水平阻生")
        elif re.search(r"近中", raw_hint):
            qualifiers.append("近中阻生")
        if re.search(r"冠周|肿痛|发炎", raw_hint):
            qualifiers.append("伴冠周炎")
    elif cond == "CARIES":
        if re.search(r"深龋", raw_hint):
            qualifiers.append("深龋")
        elif re.search(r"浅龋", raw_hint):
            qualifiers.append("浅龋")
        elif re.search(r"中龋", raw_hint):
            qualifiers.append("中龋")
        if re.search(r"冷热|敏感", raw_hint):
            qualifiers.append("冷热敏感")
    elif cond == "IMPLANT":
        if re.search(r"士卓曼|ITI|瑞士", raw_hint, re.I):
            qualifiers.append("瑞士种植体")
        elif re.search(r"诺贝尔", raw_hint):
            qualifiers.append("诺贝尔种植体")
    elif cond == "ROOT_CANAL":
        if re.search(r"完成|已做|充填", raw_hint):
            qualifiers.append("充填良好")
    elif cond == "PERIO":
        if re.search(r"松动", raw_hint):
            qualifiers.append("伴松动")
    suffix = f"（{'，'.join(qualifiers)}）" if qualifiers else ""
    return f"{fdi} {name_zh}：{short_cond_label}{suffix}"


def reconstruct_3d_teeth_from_xray_cleaning(
    conn,
    *,
    tenant_id: str,
    branch_id: str,
    patient_uuid: str,
    modality: str,
    region: str = "",
    clinical_question: str = "",
    xray_description: str = "",
    clinical_notes: str = "",
) -> dict[str, Any]:
    """
    数据中台核心自动清洗能力：
    接收影像 AI Agent 拍出的二维 X 光片元数据，结合该患者在中台的真实描述/病史 + 医生门诊检查与详细检查单，
    自动去噪、精炼并执行权威收敛（若医生明确排除某颗患者误猜的牙位，如“47完好无龋坏”，自动纠偏剔除），
    将二维 X 光片清洗重建为精确、精简、无冗余的 3D 32 颗 FDI 牙位状态集合。
    """
    # 1. 拉取该患者在中台的全部真实患者自述与历史临床记录
    event_rows = conn.execute(
        """
        SELECT event_id, anatomical_site, event_type, standard_code, raw_description, verification_status, confidence_score
        FROM clinical_anatomical_events
        WHERE tenant_id = %s AND patient_uuid = %s
          AND verification_status IN ('VERIFIED', 'EXTRACTED', 'PENDING_REVIEW')
        ORDER BY encounter_date ASC, created_at ASC
        LIMIT 200
        """,
        (tenant_id, patient_uuid),
    ).fetchall()

    merged_by_fdi: dict[str, dict[str, Any]] = {}
    low_authority_fdi: set[str] = set()

    # 1a) 先融合中台已有患者自述与历史临床记录
    patient_story_snippets: list[str] = []
    for ev in event_rows:
        if ev["event_type"] == "TREATMENT_PLAN" or (ev["standard_code"] or "").startswith("PLAN_"):
            continue
        desc = (ev["raw_description"] or "").strip()
        is_low_auth = (
            ev.get("event_type") == "PATIENT_REPORTED"
            or ev.get("verification_status") == "PENDING_REVIEW"
            or float(ev.get("confidence_score") or 0) <= 0.65
        )
        if desc and len(patient_story_snippets) < 6 and desc not in patient_story_snippets:
            patient_story_snippets.append(desc[:160])
        parsed_from_desc = extract_teeth_findings_from_text(desc)
        if parsed_from_desc:
            for item in parsed_from_desc:
                fdi = item["fdi"]
                if fdi in merged_by_fdi and merged_by_fdi[fdi]["condition"] == "MISSING" and item["condition"] != "IMPLANT":
                    continue
                merged_by_fdi[fdi] = item
                if is_low_auth:
                    low_authority_fdi.add(fdi)
                else:
                    low_authority_fdi.discard(fdi)
            continue
        fdi_codes = _extract_fdi_codes(ev["anatomical_site"], desc)
        if not fdi_codes:
            continue
        cond = infer_condition_from_clinical_event(
            raw_description=desc,
            standard_code=ev["standard_code"],
            event_type=ev["event_type"],
        )
        if cond == "HEALTHY":
            continue
        for fdi in fdi_codes:
            meta = FDI_META_BY_CODE[fdi]
            if fdi in merged_by_fdi and merged_by_fdi[fdi]["condition"] == "MISSING" and cond != "IMPLANT":
                continue
            merged_by_fdi[fdi] = {
                "fdi": fdi,
                "condition": cond,
                "note": _format_concise_tooth_fact(fdi, cond, desc),
                "patient_note": f"{meta.name_zh}（{fdi}号牙）：{CONDITION_LABELS.get(cond, cond)}",
            }
            if is_low_auth:
                low_authority_fdi.add(fdi)
            else:
                low_authority_fdi.discard(fdi)

    # 1b) 融合高权威医生病历、详细检查单与二维 X 光片读片结果（权威级覆盖患者口语偏差）
    high_auth_blob = "\n".join(p for p in (clinical_notes, region, clinical_question, xray_description) if p)
    high_auth_bundle = extract_clinical_semantic_bundle(high_auth_blob, is_treatment_plan=False)
    cleared_healthy = set(high_auth_bundle["explicit_healthy_fdi"])
    negated_pairs = {(n["fdi"], n["condition"]) for n in high_auth_bundle["negated_conditions"]}
    high_auth_fdi: set[str] = set()

    for source_label, text_block in (
        ("门诊检查", clinical_notes),
        ("检查申请单", f"{region}。{clinical_question}".strip("。")),
        ("二维X光读片", xray_description),
    ):
        for item in extract_teeth_findings_from_text(text_block):
            fdi = item["fdi"]
            if fdi in cleared_healthy:
                continue
            high_auth_fdi.add(fdi)
            low_authority_fdi.discard(fdi)
            concise_note = _format_concise_tooth_fact(fdi, item["condition"], item.get("note") or text_block)
            meta = FDI_META_BY_CODE[fdi]
            merged_by_fdi[fdi] = {
                "fdi": fdi,
                "condition": item["condition"],
                "note": concise_note,
                "patient_note": f"{meta.name_zh}（{fdi}号牙）：{CONDITION_LABELS.get(item['condition'], item['condition'])}",
            }

    # 1c) 自动纠偏：整牙明确健康才清除整牙；局部否定仅清除匹配 (fdi, cond) 的低权威口语，绝不清除同牙已有充填
    for healthy_fdi in cleared_healthy:
        merged_by_fdi.pop(healthy_fdi, None)
    for neg_fdi, neg_cond in negated_pairs:
        if neg_fdi in low_authority_fdi and neg_fdi not in high_auth_fdi:
            cur = merged_by_fdi.get(neg_fdi)
            if cur and cur["condition"] == neg_cond:
                merged_by_fdi.pop(neg_fdi, None)

    # 若高权威医生+X光已经明确给出异常牙位，且某条仅来自患者早期低置信口语的牙位在医生明确写明完好时已被清除；
    # 其余高权威牙位全部输出精简原子化 note
    for fdi, item in list(merged_by_fdi.items()):
        item["note"] = _format_concise_tooth_fact(fdi, item["condition"], item.get("note") or "")

    teeth_state = normalize_teeth_override_list(list(merged_by_fdi.values()))
    modality_zh = {
        "PANORAMIC": "全口二维全景 X 光片",
        "PERIAPICAL": "二维根尖 X 光片",
        "PHOTO": "口内数字影像",
        "OTHER": "口腔二维影像",
    }.get(modality.upper(), "二维 X 光片")

    if teeth_state:
        highlights = "、".join(
            f"{t['fdi']}({CONDITION_LABELS.get(t['condition'], t['condition'])})" for t in teeth_state[:8]
        )
        cleared_hint = (
            f"；已自动纠偏排除口语误猜健康牙位：{'、'.join(sorted(cleared_healthy))}"
            if cleared_healthy
            else ""
        )
        cleaning_summary = (
            f"中台已自动清洗{modality_zh}并重建 3D 牙位图，精炼确认 {len(teeth_state)} 颗异常牙位：{highlights}{cleared_hint}。"
        )
    else:
        cleaning_summary = (
            f"中台已自动清洗{modality_zh}并重建 3D 牙位图，全口 32 颗恒牙形态完整，未见明确缺牙或器质性病灶。"
        )

    evidence_parts = [
        f"片型：{modality_zh}",
        f"部位：{region}" if region else "",
        f"检查目的：{clinical_question[:160]}" if clinical_question else "",
    ]
    evidence_text = " | ".join(p for p in evidence_parts if p)

    return {
        "teeth_state": teeth_state,
        "cleared_healthy_fdi": sorted(cleared_healthy),
        "cleaning_summary": cleaning_summary,
        "evidence_text": evidence_text,
        "modality_zh": modality_zh,
        "patient_story_snippets": patient_story_snippets,
    }


def infer_condition_from_clinical_event(
    *,
    raw_description: str,
    standard_code: str | None = None,
    event_type: str | None = None,
) -> ToothCondition:
    """从临床描述、ICD/治疗标准码和事件类型推演单颗牙的 3D 真实视觉形态（优先结构化码，自由文本统一走 Rust 语义断言层）。"""
    code = (standard_code or "").upper()
    if code.startswith("PLAN_") or (event_type or "").upper() == "TREATMENT_PLAN":
        return "HEALTHY"  # 无新增形态事实，保留既往状态
    for prefix in ("XRAY3D_", "DX_", "RESTORED_"):
        if code.startswith(prefix):
            condition = code.removeprefix(prefix)
            if condition == "ABSENT":
                return "MISSING"
            if condition in VALID_CONDITIONS:
                return condition
    if code in ("IMPLANT", "PROC_IMPLANT", "PROC_IMPLANT_PLACEMENT", "PROC_IMPLANT_STAGE1"):
        return "IMPLANT"
    if code in ("K08.1", "PROC_EXT", "PROC_EXT_IMPACTED", "PROC_EXTRACTION"):
        return "MISSING"
    if code in ("PROC_FILLING", "PROC_COMPOSITE_FILLING"):
        return "FILLING"
    if code in ("PROC_ROOT_CANAL",):
        return "ROOT_CANAL"
    if code in ("PROC_CROWN", "PROC_ALL_CERAMIC_CROWN"):
        return "CROWN"
    if code.startswith(("K02", "K04")):
        return "CARIES"
    if code.startswith("K05"):
        return "PERIO"

    desc = (raw_description or "").strip()
    if not desc:
        return "HEALTHY"

    bundle = extract_clinical_semantic_bundle(desc, is_treatment_plan=False)
    if bundle["status"] != "ok":
        return "HEALTHY"
    if bundle["active_findings"]:
        return bundle["active_findings"][-1]["condition"]  # type: ignore[return-value]

    # 兼容无明确牙号的纯单句临床描述（例如牙位检查单单元格“树脂补牙充填”）
    for a in bundle["assertions"]:
        if (
            a.get("subject") == "PATIENT"
            and a.get("polarity") == "AFFIRMED"
            and a.get("temporality") in ("CURRENT", "COMPLETED")
            and a.get("intent") in ("FINDING", "PROCEDURE")
            and not a.get("conflict_reason")
            and a.get("condition") in VALID_CONDITIONS
            and a.get("condition") != "HEALTHY"
        ):
            return a["condition"]  # type: ignore[return-value]

    # 兼容“咨询想拔48阻生智齿，暂缓拔除”：拔除为暂缓计划但明确描述阻生智齿解剖形态
    if re.search(r"暂缓拔|想拔", desc) and _RE_IMPACTED.search(desc) and not re.search(r"没有阻生|未见阻生|排除阻生", desc):
        return "IMPACTED"

    return "HEALTHY"


def _extract_fdi_codes(anatomical_site: str | None, raw_description: str | None) -> list[str]:
    """提取事件关联的合法恒牙 FDI 牙位号（优先委托 Rust `dental-fdi` 词法引擎）。"""
    core = get_dental_core()
    if core is not None:
        found: list[str] = []
        if anatomical_site:
            for token in re.split(r"[,，、/\s;；]+", anatomical_site.strip()):
                t = token.strip()
                if t in VALID_FDI_CODES and t not in found:
                    found.append(t)
            for c in core.extract_fdi_codes(anatomical_site, False):
                if c in VALID_FDI_CODES and c not in found:
                    found.append(c)
        if not found and raw_description:
            for c in core.extract_fdi_codes(raw_description, False):
                if c in VALID_FDI_CODES and c not in found:
                    found.append(c)
        return found

    found = []
    if anatomical_site:
        for token in re.split(r"[,，、/\s;；]+", anatomical_site.strip()):
            t = token.strip()
            if t in VALID_FDI_CODES and t not in found:
                found.append(t)
        for code in _extract_colloquial_fdi_codes(anatomical_site):
            if code not in found:
                found.append(code)
    if not found and raw_description:
        cleaned = _sanitize_text_for_fdi(raw_description)
        for m in _RE_FDI_EXPLICIT.finditer(cleaned):
            code = m.group(1)
            if code in VALID_FDI_CODES and code not in found:
                found.append(code)
        for code in _extract_colloquial_fdi_codes(cleaned):
            if code not in found:
                found.append(code)
    return found


def _iso(val: Any) -> str | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.isoformat()
    return str(val)


def normalize_teeth_override_list(raw_items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """规范化影像部门/医生提交的牙位状态数组，仅保留合法 FDI 编码与合法形态。"""
    by_fdi: dict[str, dict[str, Any]] = {}
    for item in raw_items or []:
        fdi = str(item.get("fdi") or "").strip()
        if fdi not in VALID_FDI_CODES:
            continue
        cond = str(item.get("condition") or "HEALTHY").strip().upper()
        if cond not in VALID_CONDITIONS:
            cond = "HEALTHY"
        note = str(item.get("note") or "").strip()[:300]
        patient_note = str(item.get("patient_note") or "").strip()[:300]
        if cond == "HEALTHY" and not note and not patient_note:
            by_fdi.pop(fdi, None)
            continue
        by_fdi[fdi] = {
            "fdi": fdi,
            "condition": cond,
            "note": note,
            "patient_note": patient_note,
        }
    return [by_fdi[code] for code in sorted(by_fdi.keys())]


def _table_exists(conn, table_name: str) -> bool:
    fq = f"public.{table_name}"
    row = conn.execute(
        """
        SELECT to_regclass(%s) AS reg,
               CASE
                 WHEN to_regclass(%s) IS NOT NULL
                 THEN has_table_privilege(current_user, %s, 'SELECT')
                 ELSE FALSE
               END AS readable
        """,
        (fq, fq, fq),
    ).fetchone()
    if not row or not row.get("reg"):
        return False
    return bool(row.get("readable", True))


def _safe_json_list(val: Any) -> list[Any]:
    if isinstance(val, list):
        return val
    return []


def build_patient_dental_twin(
    conn,
    *,
    tenant_id: str,
    branch_id: str,
    patient_uuid: str,
    viewer_role: str = "DOCTOR",
) -> dict[str, Any]:
    """构建数据中台/医生/影像室使用的全量 3D 32 颗 FDI 牙位数字孪生数据包。"""
    pmi = conn.execute(
        """
        SELECT patient_uuid, tenant_id, primary_branch_id, gender, age_group, age_months,
               allergies, systemic_conditions, clinical_alerts, l1_profile_summary, lifecycle_stage
        FROM patient_master_index
        WHERE tenant_id = %s AND patient_uuid = %s AND primary_branch_id = %s AND NOT is_deleted
        """,
        (tenant_id, patient_uuid, branch_id),
    ).fetchone()
    if not pmi:
        return {}

    has_snapshots_table = _table_exists(conn, "patient_dental_3d_snapshots")
    snapshots: list[dict[str, Any]] = []
    if has_snapshots_table:
        snap_rows = conn.execute(
            """
            SELECT snapshot_id, tenant_id, branch_id, patient_uuid,
                   source_encounter_id, source_order_id, source_asset_ids,
                   scan_modality, teeth_state, summary_note,
                   captured_by_staff_id, captured_by_name, captured_by_role,
                   status, doctor_review_note, patient_friendly_summary,
                   reviewed_by_staff_id, reviewed_by_name, reviewed_at, released_at,
                   created_at, updated_at
            FROM patient_dental_3d_snapshots
            WHERE tenant_id = %s AND patient_uuid = %s AND branch_id = %s
            ORDER BY created_at DESC
            LIMIT 8
            """,
            (tenant_id, patient_uuid, branch_id),
        ).fetchall()
        for r in snap_rows:
            snapshots.append(
                {
                    "snapshot_id": str(r["snapshot_id"]),
                    "branch_id": r["branch_id"],
                    "source_encounter_id": str(r["source_encounter_id"]) if r["source_encounter_id"] else None,
                    "source_order_id": str(r["source_order_id"]) if r["source_order_id"] else None,
                    "source_asset_ids": _safe_json_list(r["source_asset_ids"]),
                    "scan_modality": r["scan_modality"],
                    "scan_modality_label": ("二维模拟示意" if r["captured_by_staff_id"] == "IMAGING_AI_AGENT" else SCAN_MODALITY_LABELS.get(r["scan_modality"], r["scan_modality"])),
                    "teeth_state": _safe_json_list(r["teeth_state"]),
                    "summary_note": r["summary_note"] or "",
                    "captured_by_staff_id": r["captured_by_staff_id"],
                    "captured_by_name": r["captured_by_name"] or r["captured_by_staff_id"],
                    "captured_by_role": r["captured_by_role"],
                    "status": r["status"],
                    "status_label": SNAPSHOT_STATUS_LABELS.get(r["status"], r["status"]),
                    "doctor_review_note": r["doctor_review_note"] or "",
                    "patient_friendly_summary": r["patient_friendly_summary"] or "",
                    "reviewed_by_staff_id": r["reviewed_by_staff_id"],
                    "reviewed_by_name": r["reviewed_by_name"] or r["reviewed_by_staff_id"],
                    "reviewed_at": _iso(r["reviewed_at"]),
                    "released_at": _iso(r["released_at"]),
                    "created_at": _iso(r["created_at"]),
                    "updated_at": _iso(r["updated_at"]),
                }
            )

    latest_snapshot = snapshots[0] if snapshots else None
    snapshot_map: dict[str, dict[str, Any]] = {}
    # 签发者与采集者是两条独立审计信息，不能通过改写采集者来提升权限。
    source = conn.execute("""
        SELECT teeth_state FROM patient_dental_3d_snapshots
        WHERE tenant_id = %s AND branch_id = %s AND patient_uuid = %s
          AND (status = 'RELEASED_TO_PATIENT' OR captured_by_staff_id IS DISTINCT FROM 'IMAGING_AI_AGENT')
        ORDER BY (status = 'RELEASED_TO_PATIENT') DESC, released_at DESC NULLS LAST,
                 created_at DESC, snapshot_id DESC LIMIT 1
    """, (tenant_id, branch_id, patient_uuid)).fetchone()
    if source:
        for entry in _safe_json_list(source["teeth_state"]):
            if isinstance(entry, dict) and entry.get("fdi") in VALID_FDI_CODES:
                snapshot_map[entry["fdi"]] = entry

    # 读取该患者全部非 NOOP 临床事件（按发生日期与创建时间正序演进）
    event_rows = conn.execute(
        """
        SELECT event_id, branch_id, encounter_date, anatomical_site, event_type,
               standard_code, raw_description, verification_status, confidence_score,
               attending_doctor_id, verified_by_billing, created_at
        FROM clinical_anatomical_events
        WHERE tenant_id = %s AND patient_uuid = %s AND branch_id = %s
          AND structured_attributes->>'exclude_from_tooth_state' IS DISTINCT FROM 'true'
          AND verification_status IN ('VERIFIED', 'EXTRACTED', 'PENDING_REVIEW', 'CONFLICT_PENDING', 'SUPERSEDED')
        ORDER BY encounter_date ASC, created_at ASC
        LIMIT 300
        """,
        (tenant_id, patient_uuid, branch_id),
    ).fetchall()

    # 读取诊所关联影像元数据（如表存在）
    linked_images: list[dict[str, Any]] = []
    if _table_exists(conn, "clinic_image_assets"):
        img_rows = conn.execute(
            """
            SELECT asset_id, encounter_id, order_id, modality, description,
                   approved_description, status, quality_status, uploader_role, created_at, released_at
            FROM clinic_image_assets
            WHERE tenant_id = %s AND patient_uuid = %s AND branch_id = %s
              AND status <> 'REVOKED'
            ORDER BY created_at DESC
            LIMIT 24
            """,
            (tenant_id, patient_uuid, branch_id),
        ).fetchall()
        for ir in img_rows:
            linked_images.append(
                {
                    "asset_id": str(ir["asset_id"]),
                    "encounter_id": str(ir["encounter_id"]) if ir["encounter_id"] else None,
                    "order_id": str(ir["order_id"]) if ir["order_id"] else None,
                    "modality": ir["modality"],
                    "description": ir["approved_description"] or ir["description"] or "",
                    "status": ir["status"],
                    "quality_status": ir["quality_status"],
                    "uploader_role": ir["uploader_role"],
                    "created_at": _iso(ir["created_at"]),
                    "released_at": _iso(ir["released_at"]),
                    "file_url": f"/api/imaging/items/{ir['asset_id']}/file",
                }
            )

    # 按 32 颗 FDI 聚合事件
    per_tooth_events: dict[str, list[dict[str, Any]]] = {m.fdi: [] for m in FDI_TEETH_CATALOG}
    global_events: list[dict[str, Any]] = []

    for ev in event_rows:
        plan = ev["event_type"] == "TREATMENT_PLAN" or (ev["standard_code"] or "").startswith("PLAN_")
        if plan:
            fdi_list = []  # 方案只留全局时间线，不能将整段方案套到每颗牙上
        elif (ev["anatomical_site"] or "").upper() in ("ALL", "00", "") and (ev["event_type"] or "").upper() == "EXAM":
            # 通用 EXAM 摘要仅在包含明确肯定现症断言时归牙，计划/局部否定摘要绝不再次扫成确诊
            fdi_list = [x["fdi"] for x in extract_teeth_findings_from_text(ev["raw_description"])]
        else:
            fdi_list = _extract_fdi_codes(ev["anatomical_site"], ev["raw_description"])
        inferred = infer_condition_from_clinical_event(
            raw_description=ev["raw_description"] or "",
            standard_code=ev["standard_code"],
            event_type=ev["event_type"],
        )
        v_status = (ev["verification_status"] or "").upper()
        ev_type = (ev["event_type"] or "").upper()
        is_conflict = v_status == "CONFLICT_PENDING"
        is_patient_reported = v_status == "PENDING_REVIEW" and (
            ev_type == "PATIENT_REPORTED" or float(ev["confidence_score"] or 0.0) <= 0.60
        )
        is_verified = v_status in ("VERIFIED", "EXTRACTED")
        item = {
            "event_id": str(ev["event_id"]),
            "encounter_date": str(ev["encounter_date"]) if ev["encounter_date"] else "",
            "anatomical_site": ev["anatomical_site"] or "ALL",
            "event_type": ev["event_type"] or "",
            "standard_code": ev["standard_code"] or "",
            "description": ev["raw_description"] or "",
            "verification_status": v_status,
            "confidence_score": round(float(ev["confidence_score"] or 0.0), 2),
            "attending_doctor_id": ev["attending_doctor_id"],
            "verified_by_billing": bool(ev["verified_by_billing"]),
            "inferred_condition": inferred,
            "is_conflict": is_conflict,
            "is_patient_reported": is_patient_reported,
            "is_verified": is_verified,
            "created_at": _iso(ev["created_at"]),
        }
        if not fdi_list:
            global_events.append(item)
        else:
            localized = {x["fdi"]: x["condition"] for x in extract_teeth_findings_from_text(ev["raw_description"])}
            multi = len(_extract_codes_in_span(ev["raw_description"] or "")) > 1
            for code in fdi_list:
                # 事件可能在每颗牙下保存相同主诉，只有该牙对应的分句能提供状态。
                if multi and not (ev["standard_code"] or "").startswith(("XRAY3D_", "DX_")):
                    per_tooth_events[code].append(dict(item, inferred_condition=localized.get(code, "HEALTHY")))
                else:
                    per_tooth_events[code].append(item)

    teeth_output: list[dict[str, Any]] = []
    stats = {
        "total": 32,
        "healthy": 0,
        "missing": 0,
        "restored": 0,
        "attention": 0,
        "conflict": 0,
        "patient_reported": 0,
    }

    # 统一委托 Rust `dental-guard::reconcile_dental_twin` 执行双时态 3D 权威状态合并（永久消除三端双源分裂）
    rust_reconciled: dict[str, Any] | None = None
    core = get_dental_core()
    if core is not None:
        rust_snaps = [
            {
                "snapshot_id": s["snapshot_id"],
                "status": s["status"],
                "captured_by_staff_id": s["captured_by_staff_id"],
                "released_at": s["released_at"],
                "created_at": s["created_at"],
                "teeth_state": s["teeth_state"],
            }
            for s in snapshots
        ]
        rust_evs = [
            {
                "fdi": fdi_code,
                "condition": e["inferred_condition"],
                "event_type": e["event_type"],
                "standard_code": e["standard_code"],
                "verification_status": e["verification_status"],
                "confidence_score": e["confidence_score"],
                "is_conflict": e["is_conflict"],
                "is_patient_reported": e["is_patient_reported"],
                "is_verified": e["is_verified"],
            }
            for fdi_code, ev_list in per_tooth_events.items()
            for e in ev_list
        ]
        rust_reconciled = core.reconcile_dental_twin(
            json.dumps(rust_snaps, ensure_ascii=False),
            json.dumps(rust_evs, ensure_ascii=False),
        )

    for meta in FDI_TEETH_CATALOG:
        evs = per_tooth_events[meta.fdi]
        verified_evs = [e for e in evs if e["is_verified"]]
        conflict_evs = [e for e in evs if e["is_conflict"]]
        reported_evs = [e for e in evs if e["is_patient_reported"]]

        # 推演单牙 3D 权威状态：优先使用 Rust 双时态状态机统一裁决
        imaging_note = ""
        patient_note = ""
        if rust_reconciled is not None and meta.fdi in rust_reconciled["teeth"]:
            rt = rust_reconciled["teeth"][meta.fdi]
            raw_cond = str(rt["condition"]).upper()
            condition: ToothCondition = raw_cond if raw_cond in VALID_CONDITIONS else "HEALTHY"  # type: ignore[assignment]
            verified_source: Literal["IMAGING_SCAN", "CLINICAL_VERIFIED", "PATIENT_REPORTED", "NONE"] = rt["verified_source"]
            imaging_note = str(rt.get("imaging_note") or "")
            patient_note = str(rt.get("patient_note") or "")
        else:
            condition = "HEALTHY"
            verified_source = "NONE"
            for e in verified_evs:
                inferred = e["inferred_condition"]
                if inferred == "HEALTHY":
                    continue
                if condition == "MISSING":
                    if inferred == "IMPLANT":
                        condition = "IMPLANT"
                        verified_source = "CLINICAL_VERIFIED"
                else:
                    condition = inferred
                    verified_source = "CLINICAL_VERIFIED"
            if condition == "HEALTHY" and reported_evs:
                for e in reported_evs:
                    inferred = e["inferred_condition"]
                    if inferred != "HEALTHY":
                        condition = inferred
                        verified_source = "PATIENT_REPORTED"
            snap_override = snapshot_map.get(meta.fdi)
            if snap_override:
                snap_cond = str(snap_override.get("condition") or "HEALTHY").upper()
                if snap_cond in VALID_CONDITIONS:
                    condition = snap_cond  # type: ignore[assignment]
                    verified_source = "IMAGING_SCAN"
                imaging_note = str(snap_override.get("note") or "")
                patient_note = str(snap_override.get("patient_note") or "")

        is_missing = condition == "MISSING"
        has_conflict = len(conflict_evs) > 0
        has_patient_reported = len(reported_evs) > 0

        # 汇总单牙一句话摘要
        summary_parts: list[str] = []
        if imaging_note:
            summary_parts.append(f"影像标注：{imaging_note}")
        if verified_evs:
            summary_parts.append(verified_evs[-1]["description"][:120])
        elif reported_evs:
            summary_parts.append(f"患者自述：{reported_evs[-1]['description'][:120]}")
        elif is_missing:
            summary_parts.append("该牙位缺失（3D 模型已呈现真实缺牙空槽）")

        # 统计归类
        if condition == "MISSING":
            stats["missing"] += 1
        elif condition in ("IMPLANT", "ROOT_CANAL", "CROWN", "FILLING"):
            stats["restored"] += 1
        elif condition in ("CARIES", "IMPACTED", "PERIO"):
            stats["attention"] += 1
        else:
            stats["healthy"] += 1
        if has_conflict:
            stats["conflict"] += 1
        if has_patient_reported:
            stats["patient_reported"] += 1

        # 关联到该牙位的影像（通过描述文本提及 FDI 号或最新全口全景片）
        tooth_images = [
            img
            for img in linked_images
            if meta.fdi in (img["description"] or "") or img["modality"] == "PANORAMIC"
        ][:4]

        teeth_output.append(
            {
                "fdi": meta.fdi,
                "quadrant": meta.quadrant,
                "position": meta.position,
                "arch": meta.arch,
                "side": meta.side,
                "tooth_type": meta.tooth_type,
                "name_zh": meta.name_zh,
                "condition": condition,
                "condition_label": CONDITION_LABELS[condition],
                "is_missing": is_missing,
                "has_conflict": has_conflict,
                "has_patient_reported": has_patient_reported,
                "verified_source": verified_source,
                "imaging_note": imaging_note,
                "patient_note": patient_note,
                "clinical_summary": "；".join(summary_parts) if summary_parts else "当前无异常临床记录",
                "event_count": len(evs),
                "timeline": list(reversed(evs)),  # 最新记录置顶
                "conflict_records": list(reversed(conflict_evs)),
                "patient_reported_records": list(reversed(reported_evs)),
                "linked_images": tooth_images,
            }
        )

    # 组织患者全局风险警示
    alerts = _safe_json_list(pmi["clinical_alerts"])
    allergies = _safe_json_list(pmi["allergies"])
    systemic = _safe_json_list(pmi["systemic_conditions"])

    return {
        "patient_uuid": str(pmi["patient_uuid"]),
        "tenant_id": pmi["tenant_id"],
        "branch_id": pmi.get("primary_branch_id") or branch_id,
        "viewer_role": viewer_role,
        "patient_profile": {
            "gender": pmi["gender"],
            "age_group": pmi["age_group"],
            "age_months": pmi["age_months"],
            "lifecycle_stage": pmi["lifecycle_stage"],
            "l1_profile_summary": pmi["l1_profile_summary"] or "",
        },
        "risk_alerts": {
            "clinical_alerts": alerts,
            "allergies": allergies,
            "systemic_conditions": systemic,
        },
        "stats": stats,
        "latest_snapshot": latest_snapshot,
        "snapshot_history": [
            {
                "snapshot_id": s["snapshot_id"],
                "scan_modality": s["scan_modality"],
                "scan_modality_label": s["scan_modality_label"],
                "status": s["status"],
                "status_label": s["status_label"],
                "captured_by_name": s["captured_by_name"],
                "captured_by_role": s["captured_by_role"],
                "reviewed_by_name": s["reviewed_by_name"],
                "created_at": s["created_at"],
                "released_at": s["released_at"],
            }
            for s in snapshots
        ],
        "linked_images": linked_images,
        "global_events": list(reversed(global_events))[:20],
        "teeth": teeth_output,
    }


def build_patient_facing_dental_twin(
    conn,
    *,
    tenant_id: str,
    patient_uuid: str,
    branch_id: str | None = None,
) -> dict[str, Any]:
    """
    构建严格脱敏的患者端 3D 32 颗牙位视图（零中台技术字段泄露）：
      - 仅当存在医生已核验并签发（RELEASED_TO_PATIENT）的快照时返回；
      - 绝不包含置信度分数、内部冲突隔离日志、Agent 推理依据、内部工号或未发布草稿。
    """
    if not _table_exists(conn, "patient_dental_3d_snapshots"):
        return {"released": False, "teeth": []}

    snap = conn.execute(
        """
        SELECT snapshot_id, scan_modality, teeth_state, summary_note,
               patient_friendly_summary, reviewed_by_name, released_at, created_at, source_asset_ids
        FROM patient_dental_3d_snapshots
        WHERE tenant_id = %s AND patient_uuid = %s AND (%s::text IS NULL OR branch_id=%s) AND status = 'RELEASED_TO_PATIENT'
        ORDER BY released_at DESC NULLS LAST, created_at DESC
        LIMIT 1
        """,
        (tenant_id, patient_uuid, branch_id, branch_id),
    ).fetchone()
    if not snap:
        return {"released": False, "teeth": []}

    snap_map: dict[str, dict[str, Any]] = {}
    for entry in _safe_json_list(snap["teeth_state"]):
        if isinstance(entry, dict) and entry.get("fdi") in VALID_FDI_CODES:
            snap_map[entry["fdi"]] = entry

    # 仅返回患者可见的已发布影像链接
    released_images: list[dict[str, Any]] = []
    if _table_exists(conn, "clinic_image_assets"):
        rows = conn.execute(
            """
            SELECT asset_id, modality, COALESCE(approved_description, description) AS description, released_at
            FROM clinic_image_assets
            WHERE tenant_id = %s AND patient_uuid = %s AND (%s::text IS NULL OR branch_id=%s) AND status = 'RELEASED'
            ORDER BY released_at DESC NULLS LAST, created_at DESC
            LIMIT 12
            """,
            (tenant_id, patient_uuid, branch_id, branch_id),
        ).fetchall()
        for r in rows:
            released_images.append(
                {
                    "asset_id": str(r["asset_id"]),
                    "modality": r["modality"],
                    "description": r["description"] or "",
                    "released_at": _iso(r["released_at"]),
                    "file_url": f"/api/clinic/imaging/{r['asset_id']}/file",
                }
            )

    teeth: list[dict[str, Any]] = []
    stats = {"total": 32, "healthy": 0, "missing": 0, "restored": 0, "attention": 0}
    for meta in FDI_TEETH_CATALOG:
        ov = snap_map.get(meta.fdi)
        cond: ToothCondition = "HEALTHY"
        patient_note = ""
        if ov:
            raw_c = str(ov.get("condition") or "HEALTHY").upper()
            if raw_c in VALID_CONDITIONS:
                cond = raw_c  # type: ignore[assignment]
            patient_note = str(ov.get("patient_note") or "").strip()

        if cond == "MISSING":
            stats["missing"] += 1
        elif cond in ("IMPLANT", "ROOT_CANAL", "CROWN", "FILLING"):
            stats["restored"] += 1
        elif cond in ("CARIES", "IMPACTED", "PERIO"):
            stats["attention"] += 1
        else:
            stats["healthy"] += 1

        teeth.append(
            {
                "fdi": meta.fdi,
                "quadrant": meta.quadrant,
                "position": meta.position,
                "arch": meta.arch,
                "side": meta.side,
                "tooth_type": meta.tooth_type,
                "name_zh": meta.name_zh,
                "condition": cond,
                "condition_label": CONDITION_LABELS[cond],
                "is_missing": cond == "MISSING",
                "has_conflict": False,
                "has_patient_reported": False,
                "clinical_summary": patient_note or ("该牙位缺失" if cond == "MISSING" else CONDITION_LABELS[cond]),
                "patient_note": patient_note,
            }
        )

    return {
        "released": True,
        "snapshot_id": str(snap["snapshot_id"]),
        "scan_modality": snap["scan_modality"],
        "scan_modality_label": SCAN_MODALITY_LABELS.get(snap["scan_modality"], snap["scan_modality"]),
        "doctor_summary": snap["patient_friendly_summary"] or snap["summary_note"] or "医生已核对您的全口 3D 牙位状态。",
        "reviewed_by_name": snap["reviewed_by_name"] or "接诊医师",
        "released_at": _iso(snap["released_at"]),
        "captured_at": _iso(snap["created_at"]),
        "stats": stats,
        "released_images": released_images,
        "teeth": teeth,
    }
