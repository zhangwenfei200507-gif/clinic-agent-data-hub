from __future__ import annotations
"""门诊影像模拟与牙位示意。使用现有档案标记，不从模拟图推断临床事实。"""
import logging
from typing import Any

from fastapi import HTTPException
import httpx
from ..auth.doctor_bridge import staff_mcp_resource, staff_mcp_tool
from ..auth.patient_auth_api import _resolve_local_patient_name
from ..clinical_core import parse_findings
from ..config import transaction
from ..hub_client import read_resource
from ..imaging import audit, fetch_asset
from ..imaging import prepare_image
logger = logging.getLogger(__name__)

CONDITION_LABELS_ZH = {
    "HEALTHY": "健康完整",
    "MISSING": "缺牙（空槽）",
    "IMPLANT": "种植体修复",
    "ROOT_CANAL": "根管治疗",
    "CROWN": "牙冠修复",
    "FILLING": "补牙充填",
    "CARIES": "龋坏/蛀牙",
    "IMPACTED": "阻生智齿",
    "PERIO": "牙周炎症/松动",
}

FDI_QUADRANT_NAME = {
    "1": "右上",
    "2": "左上",
    "3": "左下",
    "4": "右下",
}

SOURCE_LABELS_ZH = {
    "HUB_CONFIRMED": "中台已核验档案",
    "PATIENT_REPORTED": "患者自述",
    "DOCTOR_NOTE": "医生门诊记录",
    "TOOTH_CHART": "医生牙位检查",
    "IMAGING_ORDER": "检查申请单",
    "TREATMENT_PLAN": "治疗计划",
}


def _format_alert(item: Any) -> str:
    if isinstance(item, str):
        return item
    if isinstance(item, dict):
        primary = item.get("substance") or item.get("name") or item.get("note") or item.get("alert") or item.get("condition")
        detail = item.get("severity") or item.get("detail")
        if primary and detail and str(detail) != str(primary):
            return f"{primary}（{detail}）"
        if primary:
            return str(primary)
    return str(item)


def fetch_hub_dental_twin(patient_uuid: str, *, staff_state: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """经标准 MCP Resource `dental-hub://patients/{uuid}/dental-twin?view=clinical` 读取患者牙位上下文。"""
    uri = f"dental-hub://patients/{patient_uuid}/dental-twin?view=clinical"
    try:
        if staff_state:
            data = staff_mcp_resource(staff_state, uri)
        else:
            data = read_resource(uri)
        return (data or {}).get("dental_twin")
    except (HTTPException, httpx.HTTPError, ValueError) as exc:
        logger.warning("经 MCP Resource 读取中台患者牙位上下文失败 patient=%s err=%s", patient_uuid, exc)
    return None


def collect_patient_clinical_context(
    conn,
    visit: dict[str, Any],
    *,
    order_region: str = "",
    order_question: str = "",
    staff_state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """收集并整合该患者全渠道真实描述：中台历史/自述 + 诊所新客建档/咨询自述 + 医生门诊检查与病历。"""
    patient_uuid = str(visit["patient_uuid"])
    patient_name = _resolve_local_patient_name(patient_uuid) or f"患者 {patient_uuid[-4:]}"

    # 1. 本次门诊已记录事件（准备记录 / FDI 牙位检查 / 病历草稿与正式病历）
    enc_events = conn.execute(
        """
        SELECT kind, payload, created_at
        FROM clinic_encounter_events
        WHERE encounter_id = %s AND branch_id = %s
        ORDER BY created_at, event_id
        """,
        (visit["encounter_id"], visit["branch_id"]),
    ).fetchall()

    doctor_notes_parts: list[str] = []
    signed_notes: list[str] = []
    treatment_plan_parts: list[str] = []
    tooth_chart_entries: list[dict[str, str]] = []
    prep_allergies = ""
    prep_meds = ""
    for ev in enc_events:
        kind = ev["kind"]
        payload = ev["payload"] or {}
        if kind == "PREPARATION":
            if payload.get("allergies_reported"):
                prep_allergies = str(payload["allergies_reported"])
                doctor_notes_parts.append(f"诊前过敏核对：{prep_allergies}")
            if payload.get("medications_reported"):
                prep_meds = str(payload["medications_reported"])
                doctor_notes_parts.append(f"诊前用药核对：{prep_meds}")
            if payload.get("handoff"):
                doctor_notes_parts.append(f"诊前交接：{payload['handoff']}")
        elif kind == "TOOTH_CHART":
            for tf in payload.get("findings") or []:
                tooth = str(tf.get("tooth") or "").strip()
                finding = str(tf.get("finding") or "").strip()
                if tooth and finding:
                    tooth_chart_entries.append({"tooth": tooth, "finding": finding})
                    doctor_notes_parts.append(f"医生牙位检查 {tooth}号牙：{finding}")
            if payload.get("periodontal_note"):
                doctor_notes_parts.append(f"牙周检查：{payload['periodontal_note']}")
                signed_notes.append(str(payload["periodontal_note"]))
        elif kind in ("SIGNED_NOTE", "NOTE_ADDENDUM"):
            text = str(payload.get("text") or "").strip()
            if text:
                doctor_notes_parts.append(f"门诊病历：{text}")
                signed_notes.append(text)
        elif kind == "TREATMENT_PLAN":
            for plan_item in payload.get("items") or []:
                tooth = str(plan_item.get("tooth") or plan_item.get("region") or "").strip()
                action = str(plan_item.get("action") or plan_item.get("procedure") or plan_item.get("name") or "").strip()
                if tooth or action:
                    if tooth and tooth not in action:
                        treatment_plan_parts.append(f"{tooth}号牙{action}" if action else f"{tooth}号牙计划处置")
                    else:
                        treatment_plan_parts.append(action)
            for note_key in ("summary", "discussion"):
                if payload.get(note_key):
                    treatment_plan_parts.append(str(payload[note_key]).strip())

    # 2. 该患者在诊所的新客建档自述与最近患者发出的咨询消息（保证刚建档新患者 0 延迟可提取）
    patient_msg_rows = conn.execute(
        """
        SELECT m.content
        FROM clinic_consult_messages m
        JOIN clinic_consult_threads t
          ON t.tenant_id = m.tenant_id AND t.thread_id = m.thread_id
        WHERE t.tenant_id = %s AND t.branch_id = %s AND t.patient_uuid = %s
          AND m.sender_type = 'PATIENT'
        ORDER BY m.created_at DESC
        LIMIT 8
        """,
        (visit["tenant_id"], visit["branch_id"], visit["patient_uuid"]),
    ).fetchall()
    patient_messages = [
        str(r["content"]).strip()
        for r in reversed(patient_msg_rows)
        if str(r["content"]).strip()
        and not str(r["content"]).strip().startswith("患者已完成线上预约")
        and not str(r["content"]).strip().startswith("已收到您的预约申请")
    ]

    intake_text = str(visit.get("intake") or "").strip()

    # 3. 从数据中台拉取患者画像、过敏/红旗、既有事件与已识别牙位
    hub_twin = fetch_hub_dental_twin(patient_uuid, staff_state=staff_state)
    allergies_list: list[str] = []
    alerts_list: list[str] = []
    hub_findings: dict[str, dict[str, str]] = {}

    confirmed_codes: set[str] = set()
    if hub_twin:
        risk = hub_twin.get("risk_alerts") or {}
        allergies_list = [_format_alert(a) for a in (risk.get("allergies") or []) if _format_alert(a)]
        alerts_list = [_format_alert(a) for a in (risk.get("clinical_alerts") or []) if _format_alert(a)]
        for t in hub_twin.get("teeth") or []:
            fdi = str(t.get("fdi") or "")
            cond = str(t.get("condition") or "HEALTHY")
            if t.get("verified_source") in ("IMAGING_SCAN", "CLINICAL_VERIFIED") and not t.get("has_conflict"):
                confirmed_codes.add(fdi)
            if cond != "HEALTHY" and fdi in confirmed_codes:
                note = str(t.get("imaging_note") or t.get("patient_note") or "").strip()
                if not note:
                    tl = t.get("timeline") or []
                    if tl:
                        note = str(tl[0].get("description") or "")
                hub_findings[fdi] = {"fdi": fdi, "condition": cond, "note": note, "source": "HUB_CONFIRMED"}
    if prep_allergies and prep_allergies not in allergies_list:
        allergies_list.append(prep_allergies)

    # 4. 按优先级融合牙位发现（统一走 Rust DentalCoreEngine 语义断言层；严禁静默回退宽泛正则）
    # 明确区分来源与计划项：中台已核验事实不可被患者自述覆盖；局部否定仅排除对应病灶不清除同牙充填；治疗计划绝不成为既往/已拔事实。
    merged_findings: dict[str, dict[str, Any]] = dict(hub_findings)
    plan_items: list[dict[str, Any]] = []
    negated_conditions_all: list[dict[str, Any]] = []
    explicit_healthy_from_authority: set[str] = set()
    negated_pairs_from_authority: set[tuple[str, str]] = set()
    unresolved_all: list[dict[str, Any]] = []
    native_parser_status = "ok"
    native_engine_version: str | None = None

    ordered_text_sources: list[tuple[str, str, bool]] = [
        ("\n".join(patient_messages), "PATIENT_REPORTED", False),
        (intake_text, "PATIENT_REPORTED", False),
        # 每份已签署记录独立判断章节，诊前交接与草稿不进入确诊来源。
        *((note, "DOCTOR_NOTE", False) for note in signed_notes),
        (f"{order_region}\n{order_question}".strip(), "IMAGING_ORDER", False),
        ("\n".join(treatment_plan_parts), "TREATMENT_PLAN", True),
    ]
    for src_text, src_tag, is_plan_ctx in ordered_text_sources:
        if not src_text:
            continue
        parsed_res = parse_findings(src_text, is_treatment_plan=is_plan_ctx, source=src_tag)
        if parsed_res["status"] != "ok":
            native_parser_status = "unavailable"
            continue
        native_engine_version = parsed_res.get("version") or native_engine_version
        for pi in parsed_res.get("plan_items") or []:
            if not any(
                x.get("fdi") == pi.get("fdi") and x.get("condition") == pi.get("condition") and x.get("clause_excerpt") == pi.get("clause_excerpt")
                for x in plan_items
            ):
                plan_items.append(pi)
        for nc in parsed_res.get("negated_conditions") or []:
            negated_conditions_all.append(nc)
            if src_tag in ("DOCTOR_NOTE", "IMAGING_ORDER"):
                negated_pairs_from_authority.add((str(nc["fdi"]), str(nc["condition"])))
        if src_tag in ("DOCTOR_NOTE", "IMAGING_ORDER"):
            explicit_healthy_from_authority.update(parsed_res.get("explicit_healthy_fdi") or [])
        unresolved_all.extend(parsed_res.get("unresolved") or [])
        for fdi, info in (parsed_res.get("findings") or {}).items():
            # 患者自述不得覆盖中台已核验临床/影像事实
            if src_tag in ("PATIENT_REPORTED", "IMAGING_ORDER") and fdi in confirmed_codes:
                continue
            merged_findings[fdi] = info

    # 医生显式在牙位检查表中填写的牙位（保持高权威与明确来源，沿用同一语义规则）
    for tf in tooth_chart_entries:
        fdi = tf["tooth"]
        parsed_single = parse_findings(f"{fdi}号牙{tf['finding']}", is_treatment_plan=False, source="TOOTH_CHART")
        if parsed_single["status"] != "ok":
            native_parser_status = "unavailable"
            continue
        plan_items.extend(parsed_single.get("plan_items") or [])
        explicit_healthy_from_authority.update(parsed_single.get("explicit_healthy_fdi") or [])
        for nc in parsed_single.get("negated_conditions") or []:
            negated_conditions_all.append(nc)
            negated_pairs_from_authority.add((str(nc["fdi"]), str(nc["condition"])))
        if fdi in parsed_single["findings"]:
            merged_findings[fdi] = parsed_single["findings"][fdi]

    # 仅整牙明确健康声明才清除未确认的猜测牙位；局部否定只清除对应的 (fdi, condition)，绝不清除同牙已有充填等其他状态
    for healthy_fdi in explicit_healthy_from_authority:
        if healthy_fdi not in confirmed_codes:
            merged_findings.pop(healthy_fdi, None)
    for neg_fdi, neg_cond in negated_pairs_from_authority:
        if neg_fdi in confirmed_codes:
            continue
        cur = merged_findings.get(neg_fdi)
        if cur and cur.get("source") == "PATIENT_REPORTED" and cur.get("condition") == neg_cond:
            merged_findings.pop(neg_fdi, None)

    # 原生解析引擎不可用时，停止生成自动牙位建议（仅保留中台已核验投影，绝不输出猜测牙位）
    if native_parser_status != "ok":
        merged_findings = dict(hub_findings)

    complaints_summary = "；".join(
        dict.fromkeys([t for t in [*patient_messages, intake_text] if t])
    )[:600]
    combined_clinical_notes = "\n".join(
        [
            *(f"【患者建档/咨询自述】{m}" for m in patient_messages),
            *([f"【门诊登记主诉】{intake_text}"] if intake_text else []),
            *doctor_notes_parts,
        ]
    )[:3600]

    return {
        "patient_uuid": patient_uuid,
        "patient_name": patient_name,
        "gender": (hub_twin or {}).get("patient_gender"),
        "age_group": (hub_twin or {}).get("patient_age_group"),
        "allergies": allergies_list,
        "clinical_alerts": alerts_list,
        "intake": intake_text,
        "patient_messages": patient_messages,
        "complaints_summary": complaints_summary,
        "doctor_notes_parts": doctor_notes_parts,
        "combined_clinical_notes": combined_clinical_notes,
        "findings": merged_findings,
        "plan_items": plan_items,
        "negated_conditions": negated_conditions_all,
        "explicit_healthy_fdi": sorted(explicit_healthy_from_authority),
        "unresolved": unresolved_all,
        "projection_findings": {k: v for k, v in hub_findings.items() if k in confirmed_codes},
        "native_parser_status": native_parser_status,
        "native_engine_version": native_engine_version,
        "has_existing_3d": bool((hub_twin or {}).get("latest_snapshot")),
    }


def build_clinical_brief(conn, visit: dict[str, Any], *, staff_state: dict[str, Any] | None = None) -> dict[str, Any]:
    """为医生接诊台生成贴合当前患者真实描述的病历与检查建议：严格区分“患者自述”“治疗计划”“已确认”，无明确牙位时不自动预填。"""
    ctx = collect_patient_clinical_context(conn, visit, staff_state=staff_state)
    findings_dict: dict[str, dict[str, Any]] = ctx["findings"]

    def _source_badge(src: str) -> str:
        if src in ("HUB_CONFIRMED", "TOOTH_CHART", "DOCTOR_NOTE"):
            return "已确认"
        if src == "TREATMENT_PLAN":
            return "治疗计划"
        return "患者自述"

    findings_list = [
        {
            "fdi": fdi,
            "condition": info["condition"],
            "condition_label": CONDITION_LABELS_ZH.get(info["condition"], info["condition"]),
            "note": info.get("note") or "",
            "source": info.get("source") or "PATIENT_REPORTED",
            "source_label": SOURCE_LABELS_ZH.get(info.get("source") or "PATIENT_REPORTED", info.get("source") or "患者自述"),
            "source_badge": _source_badge(str(info.get("source") or "PATIENT_REPORTED")),
        }
        for fdi, info in sorted(findings_dict.items())
    ]

    plan_list = [
        {
            "fdi": str(item.get("fdi") or ""),
            "condition": str(item.get("condition") or "PLAN"),
            "condition_label": CONDITION_LABELS_ZH.get(str(item.get("condition") or ""), "待定处置"),
            "note": str(item.get("clause_excerpt") or item.get("note") or "")[:120],
            "source": str(item.get("source") or "TREATMENT_PLAN"),
            "source_label": "治疗计划",
            "source_badge": "治疗计划",
            "is_plan_only": True,
        }
        for item in (ctx.get("plan_items") or [])
        if item.get("fdi")
    ]

    complaints = ctx["complaints_summary"] or ctx["intake"] or "常规口腔初诊检查与全景评估"
    allergy_text = "、".join(ctx["allergies"]) if ctx["allergies"] else "否认已知药物及口腔材料过敏史"
    alert_text = "；".join(ctx["clinical_alerts"]) if ctx["clinical_alerts"] else "全身情况平稳，未见特殊高危禁忌"
    no_tooth_notice = "" if findings_list else "暂未识别到明确牙位"

    confirmed_only = [item for item in findings_list if item["source_badge"] == "已确认"]

    if findings_list:
        focus_codes = "、".join(
            f"{item['fdi']}({item['source_badge']}：{item['condition_label']})" for item in findings_list
        )
        # 仅当存在医生/中台已确认牙位时才预填牙位检查确认栏，纯患者自述不直接填入医生确认牙位
        primary_tooth = confirmed_only[0]["fdi"] if confirmed_only else ""
        primary_finding = "；".join(
            f"{item['fdi']}号牙（{FDI_QUADRANT_NAME.get(item['fdi'][0], '')} · {item['source_badge']}）{item['condition_label']}"
            + (f"（{item['note']}）" if item["note"] and len(item["note"]) <= 40 else "")
            for item in findings_list
        )
        modality = "PANORAMIC"
        has_urgent = any(item["condition"] in ("IMPACTED", "CARIES") for item in findings_list) and (
            "肿" in complaints or "痛" in complaints
        )
        priority = "URGENT" if has_urgent else "NORMAL"
        region = f"全口上下颌（重点关注 {focus_codes}）"[:78]

        question_parts: list[str] = []
        for item in findings_list:
            fdi = item["fdi"]
            cond = item["condition"]
            src_prefix = "核实患者自述的" if item["source_badge"] == "患者自述" else "重点评估"
            if cond == "MISSING":
                question_parts.append(f"{src_prefix}{fdi}牙位情况及牙槽嵴骨量、邻牙根周解剖位置")
            elif cond == "IMPACTED":
                question_parts.append(f"{src_prefix}{fdi}阻生智齿倾斜角度、牙根形态及与下牙槽神经管毗邻关系")
            elif cond == "CARIES":
                question_parts.append(f"{src_prefix}{fdi}龋坏深度与髓腔距离及根尖周有无低密度透射影")
            elif cond == "IMPLANT":
                question_parts.append(f"复查{fdi}种植体骨结合状态及边缘骨水平")
            elif cond == "ROOT_CANAL":
                question_parts.append(f"复查{fdi}根管充填致密度及根尖周组织愈合情况")
            else:
                question_parts.append(f"{src_prefix}{fdi}号牙（{item['condition_label']}）牙体及牙周支持骨状态")
        clinical_question = (
            "结合患者主诉与门诊专科检查，拍摄标准数字化全口曲面断层 X 光片："
            + "；".join(question_parts)
            + "。拍片后由医生结合影像复核确认。"
        )[:480]

        if confirmed_only:
            diagnosis = "；".join(f"{item['fdi']}号牙{item['condition_label']}" for item in confirmed_only)
        else:
            diagnosis = "待主治医生口内及影像检查后确认（以上牙位线索仅来自患者自述）"
        note_text = (
            f"【主诉】{complaints}\n"
            f"【现病史】患者因上述口腔诉求来诊，经 AI 客服预问诊同步建档并转入主治医师门诊评估。\n"
            f"【既往史与高危核对】过敏史：{allergy_text}；系统及警示核对：{alert_text}。\n"
            f"【专科检查】口外颌面部左右对称，开口度及开口型正常。线索提示：{primary_finding}（请主治医师按实际口内检查核对填写）。\n"
            f"【初步诊断】{diagnosis}。\n"
            f"【处理与影像医嘱】1. 签发数字化 X 光检查单（{region}），由医生结合影像复核确认牙位；"
            f"2. 待医生复核后制定精细化治疗与修复方案。"
        )
        patient_summary = "主治医生已记录本次检查情况。具体牙位请查看医生发布的牙位档案和治疗方案。"
    else:
        primary_tooth = ""
        primary_finding = "暂未识别到明确牙位，请主治医生结合口内视诊探诊手填关注牙位与检查所见。"
        modality = "PANORAMIC"
        priority = "NORMAL"
        region = "全口上下颌曲面断层全景评估"
        clinical_question = (
            f"针对患者主诉「{complaints[:120]}」拍摄标准全口曲面断层 X 光片，全面排查牙列缺损、邻面隐匿龋、根尖周及牙槽骨吸收情况，并由主治医生复核确认。"
        )[:480]
        note_text = (
            f"【主诉】{complaints}\n"
            f"【既往史与高危核对】过敏史：{allergy_text}；系统及警示核对：{alert_text}。\n"
            f"【专科检查】口外颌面部对称，开口度正常。暂未从主诉识别到明确牙位，请医生结合口内检查手填。\n"
            f"【初步诊断】口腔初诊待查（结合口内与影像进一步明确）。\n"
            f"【处理与影像医嘱】按需签发数字化 X 光检查单，由主治医生复核确认后同步档案。"
        )
        patient_summary = "已完成初诊登记与基础评估，具体牙位结论请以主治医生核验后的档案为准。"

    return {
        "encounter_id": str(visit.get("encounter_id") or ""),
        "patient_uuid": ctx["patient_uuid"],
        "patient_name": ctx["patient_name"],
        "gender": ctx["gender"],
        "age_group": ctx["age_group"],
        "allergies": ctx["allergies"],
        "clinical_alerts": ctx["clinical_alerts"],
        "complaints_summary": complaints,
        "detected_findings": findings_list,
        "plan_items": plan_list,
        "negated_conditions": ctx.get("negated_conditions") or [],
        "unresolved": ctx.get("unresolved") or [],
        "no_tooth_notice": no_tooth_notice,
        "native_parser_status": ctx.get("native_parser_status") or "ok",
        "has_existing_3d": ctx["has_existing_3d"],
        "suggested_note": {
            "room": "主治医师数字化诊室（牙椅01）",
            "allergies": allergy_text,
            "medications": alert_text,
            "handoff": f"患者主诉：{complaints[:180]}",
            "tooth": primary_tooth,
            "finding": primary_finding[:380],
            "periodontal": "全口牙周探诊已评估，重点关注患牙邻面菌斑及牙槽嵴高度。",
            "note_text": note_text,
            "patient_summary": patient_summary,
        },
        "suggested_order": {
            "modality": modality,
            "region": region,
            "priority": priority,
            "clinical_question": clinical_question,
        },
    }


def render_synthetic_dental_xray_png(
    *,
    modality: str,
    region: str,
    clinical_question: str,
    findings: dict[str, dict[str, str]],
    patient_name: str,
    order_id: str,
) -> tuple[bytes, str]:
    """仅投影牙位与状态，姓名、检查单号和自由文本不烧录到图像。"""
    return render(modality, region, findings)


def run_imaging_agent_and_hub_3d_clean(
    *,
    visit: dict[str, Any],
    order_id: str,
    task_id: str,
    modality: str,
    region: str,
    clinical_question: str,
    doctor_actor: dict[str, Any],
    staff_state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """保存合成图并经标准 MCP 工具 `clean_dental_twin_from_xray` 同步牙位示意快照。"""
    from .encounter_api import add_event, visit_row

    with transaction() as conn:
        ctx = collect_patient_clinical_context(
            conn,
            visit,
            order_region="",
            order_question="",
            staff_state=staff_state,
        )

    # 检查申请中的排查目标不能充当本次检查结论。
    shown = layout(modality,region)
    states = [dict(fdi=fdi,condition=item['condition']) for fdi,item in ctx['projection_findings'].items()
              if fdi in shown and item.get('condition') in TYPES]
    png_bytes, xray_description = render_synthetic_dental_xray_png(
        modality=modality,
        region=region,
        clinical_question=clinical_question,
        findings=ctx["projection_findings"],
        patient_name=ctx["patient_name"],
        order_id=order_id,
    )
    media = prepare_image(png_bytes, "image/png")
    source_result_id = f"AI-XRAY-{order_id}"
    full_description = xray_description

    with transaction() as conn:
        inserted = conn.execute(
            """
            INSERT INTO clinic_image_assets(
                tenant_id, branch_id, encounter_id, order_id, patient_uuid,
                uploader_role, uploader_id, modality, mime_type,
                width, height, byte_size, digest, source_digest, image_data,
                description, approved_description, description_mode, quality_status,
                status, review_note, reviewed_by, reviewed_at,
                source_result_id, source_mime_type, source_data
            ) VALUES (
                %s, %s, %s, %s, %s,
                'IMAGING', 'IMAGING_AI_AGENT', %s, 'image/png',
                %s, %s, %s, %s, %s, %s,
                %s, %s, 'SYNTHETIC_VISION', 'CLEAR',
                'REVIEWED', '影像 Agent 模拟生成，仅供演示',
                %s, clock_timestamp(),
                %s, 'image/png', %s
            )
            RETURNING asset_id
            """,
            (
                visit["tenant_id"],
                visit["branch_id"],
                visit["encounter_id"],
                order_id,
                visit["patient_uuid"],
                modality,
                media.width,
                media.height,
                len(media.data),
                media.digest,
                media.source_digest,
                media.data,
                full_description,
                xray_description,
                str(doctor_actor["staff_id"]),
                source_result_id,
                png_bytes,
            ),
        ).fetchone()
        asset_id = str(inserted["asset_id"])

        conn.execute(
            """
            UPDATE clinic_imaging_tasks
            SET status = 'RETURNED', assigned_staff_id = 'IMAGING_AI_AGENT', updated_at = now()
            WHERE order_id = %s
            """,
            (order_id,),
        )
        conn.execute(
            "UPDATE clinic_imaging_orders SET status = 'COMPLETED' WHERE order_id = %s",
            (order_id,),
        )

        asset = fetch_asset(conn, asset_id)
        audit(
            conn,
            asset,
            "IMAGING",
            "IMAGING_AI_AGENT",
            "IMAGE_UPLOADED",
            {"saved_by": "imaging_ai_agent", "auto_generated": True, "source_result_id": source_result_id},
        )
        fresh_visit = visit_row(conn, visit["encounter_id"])
        add_event(
            conn,
            fresh_visit,
            "IMAGING_STUDY_SAVED",
            "IMAGING",
            "IMAGING_AI_AGENT",
            {
                "order_id": order_id,
                "asset_id": asset_id,
                "modality": modality,
                "region": region,
                "agent": "IMAGING_AI_AGENT",
                "summary": xray_description,
            },
        )

    # Step 3: 经标准 MCP 工具 `clean_dental_twin_from_xray` 推送数据中台自动清洗为 3D 32 牙位图
    hub_clean_result: dict[str, Any] | None = None
    hub_error: str | None = None
    if staff_state:
        try:
            payload = {
                "patient_uuid": str(visit["patient_uuid"]),
                "asset_id": asset_id,
                "source_encounter_id": str(visit["encounter_id"]),
                "source_order_id": order_id,
                "modality": modality,
                "region": region,
                "clinical_question": clinical_question,
                "xray_description": xray_description,
                "clinical_notes": "",
                "simulation_teeth": states,
                "captured_by_staff_id": "IMAGING_AI_AGENT",
                "captured_by_name": "影像 AI Agent",
                "ordered_by_doctor_id": str(doctor_actor["staff_id"]),
            }
            hub_clean_result = staff_mcp_tool(staff_state, "clean_dental_twin_from_xray", payload)
        except HTTPException as exc:
            hub_error = f"中台 MCP 清洗拒绝：{exc.detail}"
            logger.warning("中台 MCP clean_dental_twin_from_xray 失败 status=%s detail=%s", exc.status_code, exc.detail)
        except (httpx.HTTPError, ValueError) as exc:
            hub_error = f"调用数据中台 MCP 清洗失败：{type(exc).__name__}"
            logger.warning("调用中台 MCP clean_dental_twin_from_xray 异常 err=%s", exc)
    else:
        hub_error = "缺少医生会话凭证，未触发中台 3D 清洗"

    if hub_clean_result:
        snap = hub_clean_result.get("snapshot") or {}
        report = hub_clean_result.get("cleaning_report") or {}
        with transaction() as conn:
            fresh_visit = visit_row(conn, visit["encounter_id"])
            add_event(
                conn,
                fresh_visit,
                "DENTAL_3D_CAPTURED",
                "IMAGING",
                "XRAY_2D_TO_3D_CLEANING_AGENT",
                {
                    "order_id": order_id,
                    "asset_id": asset_id,
                    "snapshot_id": snap.get("snapshot_id"),
                    "scan_modality": "PANORAMIC_MAPPED",
                    "annotated_teeth_count": snap.get("annotated_teeth_count", 0),
                    "cleaning_summary": report.get("summary") or "",
                },
            )

    return {
        "order_id": order_id,
        "task_id": task_id,
        "status": "COMPLETED",
        "xray_asset": {
            "asset_id": asset_id,
            "order_id": order_id,
            "modality": modality,
            "region": region,
            "description": xray_description,
            "status": "REVIEWED",
            "file_url": f"/api/imaging/items/{asset_id}/file",
            "width": media.width,
            "height": media.height,
        },
        "auto_cleaned_3d": {
            "ok": bool(hub_clean_result),
            "error": hub_error,
            "snapshot": (hub_clean_result or {}).get("snapshot"),
            "cleaning_report": (hub_clean_result or {}).get("cleaning_report"),
        },
    }


def sync_doctor_exam_to_hub(
    *,
    visit: dict[str, Any],
    event_kind: str,
    event_data: dict[str, Any],
    doctor_id: str,
    staff_state: dict[str, Any] | None = None,
) -> None:
    """医生在门诊保存准备记录、牙位检查、签署病历或发布治疗方案后，经标准 MCP 工具 `clean_clinical_exam` 同步至数据中台。"""
    text_parts: list[str] = []
    tooth_findings: list[dict[str, str]] = []
    plan_items: list[dict[str, Any]] = []

    if event_kind == "PREPARATION":
        if event_data.get("allergies_reported"):
            text_parts.append(f"过敏核对：{event_data['allergies_reported']}")
        if event_data.get("medications_reported"):
            text_parts.append(f"用药核对：{event_data['medications_reported']}")
        if event_data.get("handoff"):
            text_parts.append(f"交接备注：{event_data['handoff']}")
    elif event_kind == "TOOTH_CHART":
        for item in event_data.get("findings") or []:
            tooth = str(item.get("tooth") or "").strip()
            finding = str(item.get("finding") or "").strip()
            if tooth and finding:
                tooth_findings.append({"tooth": tooth, "finding": finding})
                text_parts.append(f"{tooth}号牙检查：{finding}")
        if event_data.get("periodontal_note"):
            text_parts.append(f"牙周记录：{event_data['periodontal_note']}")
    elif event_kind in ("SIGNED_NOTE", "NOTE_ADDENDUM"):
        if event_data.get("text"):
            text_parts.append(str(event_data["text"]))
    elif event_kind == "TREATMENT_PLAN":
        for item in event_data.get("items") or []:
            name = str(item.get("name") or "").strip()
            region = str(item.get("region") or "").strip()
            fee_cents = int(item.get("fee_cents") or 0)
            stage = int(item.get("stage") or 1)
            if name:
                plan_items.append(
                    {"name": name, "region": region, "fee_cents": fee_cents, "stage": stage}
                )
                text_parts.append(f"第{stage}阶段 {region} {name}（¥{fee_cents / 100:.0f}）")
        if event_data.get("discussion"):
            text_parts.append(f"方案说明：{event_data['discussion']}")
    else:
        return

    clinical_text = "\n".join(text_parts).strip()
    if not clinical_text or not staff_state:
        return

    try:
        staff_mcp_tool(
            staff_state,
            "clean_clinical_exam",
            {
                "patient_uuid": str(visit["patient_uuid"]),
                "source_encounter_id": str(visit["encounter_id"]),
                "event_kind": event_kind,
                "clinical_text": clinical_text[:3800],
                "doctor_id": str(doctor_id),
                "tooth_findings": tooth_findings,
                "plan_items": plan_items,
            },
        )
    except (HTTPException, httpx.HTTPError) as exc:
        logger.warning("医生检查信息经 MCP 同步中台清洗失败 encounter=%s err=%s", visit["encounter_id"], exc)

# --- Merged from projection.py ---
"""基于仓库三维牙列的二维教学投影。模拟纹理和标记均不具备诊断含义。"""
from functools import lru_cache
from io import BytesIO
from pathlib import Path
import re
import zlib

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

UPPER = '18 17 16 15 14 13 12 11 21 22 23 24 25 26 27 28'.split()
LOWER = '48 47 46 45 44 43 42 41 31 32 33 34 35 36 37 38'.split()
TYPES = {'MISSING':'缺牙', 'IMPLANT':'种植体', 'CROWN':'修复冠', 'CARIES':'龋坏',
         'FILLING':'充填', 'IMPACTED':'阻生', 'ROOT_CANAL':'根管治疗', 'PERIO':'牙周标记'}
SIZES = {'PANORAMIC':(2560,1160), 'PERIAPICAL':(1200,1500)}
MINT = (97, 242, 212)


def targets(region):
    return list(dict.fromkeys(re.findall(r'(?<![#0-9])([1-4][1-8])(?![0-9])',region)))


def layout(modality, region):
    """各牙独立配准到目标画布，坐标为中心、宽、高。"""
    positions = {}
    if modality == 'PERIAPICAL':
        ids = targets(region)
        if len(ids)!=1:
            raise ValueError('根尖片请指定一颗目标牙，例如 36。多个区域请分开开单。')
        arch = UPPER if ids[0] in UPPER else LOWER
        start = max(0,min(13,arch.index(ids[0])-1))
        for i,fdi in enumerate(arch[start:start+3]):
            w = [288,268,301,314,314,362,355,340][int(fdi[1])-1]
            h = [986,928,1094,934,932,905,870,826][int(fdi[1])-1]
            positions[fdi]=(236+i*364,750,w,h)
    elif modality == 'PANORAMIC':
        for arch in (UPPER,LOWER):
            top = arch is UPPER
            widths = [121,96,111,104,102,149,142,123] if top else [82,85,97,104,108,165,157,138]
            heights = [314,289,350,298,282,269,253,230] if top else [269,281,328,300,295,279,265,241]
            for index,fdi in enumerate(arch):
                n = int(fdi[1])-1
                offset = sum(widths[:n])+widths[n]/2+6*n+4
                x = 1280+round(offset)*(1 if index>=8 else -1)
                bite = 603-round(124*(offset/1000)**2)
                h = heights[n]
                positions[fdi]=(x,bite+(-1 if top else 1)*(h//2+12),widths[n],h)
    else:
        raise ValueError('二维牙位模拟仅支持全景片或根尖片')
    return positions


@lru_cache(maxsize=1)
def atlas():
    data=zlib.decompress(Path(__file__).with_name('teeth.bin').read_bytes())
    arrays=np.frombuffer(data,dtype='uint8').reshape(32,456,240)
    return dict(zip(sorted(UPPER+LOWER),arrays))


def smooth(x):
    return np.clip(x,0,1)


@lru_cache(maxsize=2)
def background(kind,upper):
    width,height=SIZES[kind]
    rng=np.random.default_rng(364718)
    x=np.linspace(-1,1,width,dtype='float32')[None,:]
    y=np.linspace(0,1,height,dtype='float32')[:,None]
    # 多尺度明暗层模拟颌骨外轮廓及骨小梁纹理，刻意不提供毫米标尺和曝光参数。
    def bell(v,s):
        return np.exp(-((v/s)**2))
    if kind=='PANORAMIC':
        a=np.abs(x)
        v=y+.176*x*x
        jaw_edge=.938-.115*x*x-.91*smooth((a-.75)*4)**2
        lower=smooth((v-.615)*14)*smooth((jaw_edge-y)*60)
        upper_bone=smooth((.420-v)*13)*smooth((.94-a)*12)
        process=bell(a-.876,.067)*smooth((y-.10)*8)*smooth((.62-y)*10)
        bone=smooth(lower+upper_bone+process)
        light=13+66*bone+16*bell(v-.53,.29)
        light+=31*bell(y-jaw_edge,.012)+11*bell(y-jaw_edge,.031)
        light+=8*bell(v-.408,.024)+8*bell(v-.634,.024)
        light-=40*bell(a-.449,.233)*bell(v-.155,.121)
        light+=18*bell(v-.245+.68*(a-.5)**2,.010)*bell(a-.48,.28)
        light+=19*bell(y-.173+.40*(a-.61),.017)*bell(a-.684,.178)
        light-=27*bell(a-.096,.063)*bell(y-.148,.131)
        light+=18*bell(x,.009)*bell(y-.16,.15)
        light-=18*bell(v-.858+.135*a,.023)*smooth((a-.23)*10)*smooth((.9-a)*12)
        light+=18*process+14*bell(a-.909,.019)*bell(y-.424,.26)
        mask=smooth((1-a)*12)*smooth((1-y)*19)*smooth(y*12)
    else:
        v=y if upper else 1-y
        bone=smooth((.55-v)*7)
        light=19+79*bone+8*bell(v-.478,.05)
        mask=.95-.19*x*x
    grain=np.zeros((height,width),dtype='float32')
    for size,level in [(110,6),(38,5),(14,6),(6,5),(3,4),(1,4)]:
        z=rng.standard_normal((height//size,width//size),dtype='float32')
        grain+=np.asarray(Image.fromarray(z).resize((width,height),Image.Resampling.BICUBIC))*level
    return ((light+grain*(.28+.73*bone))*mask).astype('float32')


@lru_cache(maxsize=72)
def tooth(fdi,w,h,condition):
    # 网格的实际射线厚度提供牙冠、根分叉和根尖轮廓，边缘增强用于小屏阅读。
    z=atlas()[fdi].astype('float32')/255
    density=Image.fromarray(z)
    z=np.asarray(density.resize((w,h),Image.Resampling.BICUBIC)).clip(0,1)
    mask=Image.fromarray((smooth(z*22)*255).astype('uint8'))
    rim=np.array(mask.filter(ImageFilter.GaussianBlur(max(2,w*.044))),dtype='float32')/255
    inside=smooth(z*23)
    t=np.linspace(0,1,h,dtype='float32')[:,None]
    v=1-t if fdi in UPPER else t
    u=np.linspace(-1,1,w,dtype='float32')[None,:]
    crown=smooth((.50-v)*4.1)
    border=inside*(1-rim)
    diff=(z**.58)*(89+72*crown)+border*(80+67*crown)-38*rim*(1-inside)
    # 沿网格投影中的每束牙根估计中央透亮带，不使用固定数量的直线。
    x=np.arange(w,dtype='float32')[None,:]
    left=np.maximum.accumulate(np.where(z<.04,x,0),axis=1)
    right=np.minimum.accumulate(np.where(z<.04,x,w)[:,::-1],axis=1)[:,::-1]
    central=(x-.5*(left+right))/(1+right-left)
    core=np.exp(-(central/(.064+.126*smooth((.52-v)*4)))**2)*inside
    core=core*smooth((v-.135)*8)*smooth((1-v)*4)
    canal=np.asarray(Image.fromarray((core*255).astype("uint8")).filter(ImageFilter.GaussianBlur(max(w*.016,1))),dtype="float32")/255
    diff-=canal*(25+18*crown)
    diff-=18*smooth((z-.67)*3)*smooth((v-.12)*7)
    diff+=23*inside*crown*smooth((.79-z)*3)
    if condition=='CROWN':
        diff+=120*crown*inside
    if condition=='FILLING':
        diff+=135*inside*smooth((.17-v+.03*np.cos(9*u))*48)*smooth((.50-np.abs(u))*14)
    if condition=='CARIES':
        diff-=68*inside*np.exp(-((u-.63)/.24)**2-((v-.22)/.084)**2)
    if condition=='IMPLANT':
        screw=smooth((.32-.18*v+.041*np.cos(v*151)-np.abs(u))*70)*smooth((.987-v)*34)
        diff=np.where(v<.32,inside*174,screw*183)
    if condition=='ROOT_CANAL':
        diff+=168*canal
    if condition=='IMPACTED':
        angle=(26 if fdi[0] in '13' else -26)
        diff=np.array(Image.fromarray(diff).rotate(angle,resample=Image.Resampling.BICUBIC))
    return diff


@lru_cache(maxsize=12)
def font(size):
    for name in ('C:/Windows/Fonts/msyhbd.ttc','/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc'):
        if Path(name).is_file():
            return ImageFont.truetype(name,size=size)
    return ImageFont.load_default(size=size)


def render(modality,region,findings):
    positions=layout(modality,region)
    w,h=SIZES[modality]
    upper=next(iter(positions)) in UPPER
    field=background(modality,upper).copy()
    focus=set(targets(region))
    marked={k:v['condition'] for k,v in findings.items() if k in positions and v.get('condition') in TYPES}
    for fdi,(x,y,tw,th) in positions.items():
        code=marked.get(fdi,'')
        if code=='MISSING':
            continue
        left,top=x-tw//2,y-th//2
        field[top:top+th,left:left+tw]+=tooth(fdi,tw,th,code)
    layer=Image.fromarray(np.clip(field,0,255).astype('uint8')).filter(ImageFilter.GaussianBlur(1.25))
    lut=[int(i*.95) for i in range(256)]
    img=Image.merge('RGB',(layer.point(lut),layer,layer.point([min(255,int(i*1.035)) for i in range(256)])))
    d=ImageDraw.Draw(img)
    local=modality=='PERIAPICAL'
    cyan=MINT
    ink=(211,225,235)
    cn=Path('C:/Windows/Fonts/msyhbd.ttc').exists() or Path('/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc').exists()
    for fdi,(x,y,tw,th) in positions.items():
        active=fdi in focus or fdi in marked
        row=(116 if fdi in UPPER else h-111) if not local else (125 if upper else h-121)
        if active:
            d.rounded_rectangle((x-37,row-28,x+37,row+28),radius=15,fill=cyan)
            sign=1 if row<h/2 else -1
            end=y-sign*(th//2+14)
            d.line((x,row+sign*32,x,end),fill=(88,185,173),width=2)
            d.ellipse((x-5,end-5,x+5,end+5),fill=cyan)
        d.text((x,row),fdi,font=font(34 if active else 31),anchor='mm',fill=(7,40,43) if active else ink)
        if fdi in marked:
            code=marked[fdi]
            label=TYPES[code] if cn else '•'
            d.text((x,row+(-51 if row<h/2 else 51)),label,anchor='mm',font=font(25),fill=cyan)
    for x,txt in [(64,'R'),(w-64,'L')]:
        d.text((x,h//2),txt,fill=ink,font=font(46),anchor='mm')
    caption='二维口腔影像投影' if cn else 'DENTAL PROJECTION'
    d.text((w//2, h-27 if not local or upper else 31),caption,anchor='mm',font=font(27),fill=(157,192,203))
    label='根尖局部' if local else '全景'
    info='、'.join(f'{fdi}号牙{TYPES[code]}' for fdi,code in marked.items())
    desc=f'二维{label}模拟示意图。'
    if focus:
        desc+='关注牙位 '+'、'.join(sorted(focus.intersection(positions)))+'。'
    desc+=('档案标记：'+info+'。' if info else '未提供明确的牙位状态标记。')
    desc+='其余轮廓为参考模型，不能据此判断病变。'
    buf=BytesIO()
    img.save(buf,format='PNG',compress_level=3)
    return buf.getvalue(),desc


def legacy_preview(kind,region,description):
    """限定为旧版生成器的已存档标签，不把检查目的作为结论，也不改写原文件。"""
    normalized=description.partition('清晰可见：')[2].split('；余留')[0]
    labels={'缺牙':'MISSING','种植体修复':'IMPLANT','牙冠修复':'CROWN','龋坏':'CARIES',
            '补牙充填':'FILLING','阻生智齿':'IMPACTED','根管治疗':'ROOT_CANAL','牙周炎症':'PERIO'}
    matches=re.findall(r'(?:^|；)([1-4][1-8])号牙('+'|'.join(labels)+')',normalized)
    if kind=='PERIAPICAL' and len(targets(region))!=1:
        kind='PANORAMIC'
    return render(kind,region,{fdi:{'condition':labels[text]} for fdi,text in matches})[0]


