"""
本地双层隐私脱敏网关（文本脱敏/JSON审计擦除/分受众整形统一委托 Rust `dental-privacy` 内核 + pydicom 影像头脱敏）。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
import json
import os
from pathlib import Path
import re
from typing import Any

import pydicom

# 保留常量引用兼容极少数旧调用方；真实执行路径默认由 Rust `dental_core` 单遍脱敏引擎接管
PHONE_RE = re.compile(r"(?<!\d)(?:(?:\+?86)[\s-]*)?(1[3-9](?:[\s-]*\d){9})(?!\d)")
ID_CARD_RE = re.compile(r"(?<!\d)([1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx])(?!\d)")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
ADDRESS_RE = re.compile(
    r"(?:住|地址[:：]?|家住)\s*([\u4e00-\u9fff]{2,12}(?:区|县|路|街|巷|胡同|花园|小区|广场|大厦|公寓)[\u4e00-\u9fff0-9A-Za-z\-]{1,18}(?:栋|号楼|单元|室|号院|号)?)"
)
NAMED_PATIENT_RE = re.compile(r"(?:虚拟患者|患者|病人)\s*([\u4e00-\u9fff]{2,4})(?=[，,。\s（(])")


def _native_privacy():
    if os.getenv("DENTAL_TERM_ENGINE", "auto").strip().lower() == "python":
        return None
    try:
        import dental_core

        return dental_core
    except ImportError:
        if os.getenv("DENTAL_TERM_ENGINE", "auto").strip().lower() == "rust":
            raise
        return None


@dataclass
class DesensitizedTextResult:
    cleaned_text: str
    extracted_phones: list[str]
    extracted_id_cards: list[str]
    redacted_count: int


def generalize_age(birth_date_iso: str, reference_date: date) -> tuple[str, int | None]:
    """年龄标准化提取：保留精确月龄 age_months 并生成兼容统计的 5 岁年龄段 age_group。"""
    b_dt = date.fromisoformat(birth_date_iso)
    months = (reference_date.year - b_dt.year) * 12 + (reference_date.month - b_dt.month)
    if reference_date.day < b_dt.day:
        months -= 1
    safe_months = max(0, months)
    years = safe_months // 12
    if years < 14:
        return "PEDIATRIC_0-13", safe_months
    bucket_low = (years // 5) * 5
    return f"{bucket_low}-{bucket_low + 4}", safe_months


def desensitize_free_text(
    text: str,
    *,
    known_names: list[str] | None = None,
    known_addresses: list[str] | None = None,
) -> DesensitizedTextResult:
    """统一单遍分层文本 PII 擦除（优先调用 Rust `dental-privacy`，含 GB 11643-1999 身份证校验与临床词防误杀）。"""
    src = text or ""
    native = _native_privacy()
    if native is not None:
        res = native.desensitize_text(src, known_names or None, known_addresses or None)
        return DesensitizedTextResult(
            cleaned_text=str(res["cleaned_text"]),
            extracted_phones=list(res["extracted_phones"]),
            extracted_id_cards=list(res["extracted_id_cards"]),
            redacted_count=int(res["redacted_count"]),
        )

    # 仅在显式 DENTAL_TERM_ENGINE=python 时的轻量兼容兜底
    cleaned = src
    redacted_count = 0
    found_phones: list[str] = []
    found_ids: list[str] = []

    def _sub_id(m: re.Match) -> str:
        nonlocal redacted_count
        found_ids.append(m.group(1))
        redacted_count += 1
        return f"[IDCARD_{len(found_ids)}]"

    cleaned = ID_CARD_RE.sub(_sub_id, cleaned)

    def _sub_phone(m: re.Match) -> str:
        nonlocal redacted_count
        digits = re.sub(r"\D", "", m.group(1))
        found_phones.append(digits)
        redacted_count += 1
        return f"[PHONE_{len(found_phones)}]"

    cleaned = PHONE_RE.sub(_sub_phone, cleaned)

    for idx, nm in enumerate(sorted(set(known_names or []), key=len, reverse=True), start=1):
        if nm and len(nm) >= 2 and nm in cleaned:
            redacted_count += cleaned.count(nm)
            cleaned = cleaned.replace(nm, f"[PER_{idx}]")
    for idx, ad in enumerate(sorted(set(known_addresses or []), key=len, reverse=True), start=1):
        if ad and len(ad) >= 4 and ad in cleaned:
            redacted_count += cleaned.count(ad)
            cleaned = cleaned.replace(ad, f"[ADDR_{idx}]")
    if EMAIL_RE.search(cleaned):
        cleaned, cnt = EMAIL_RE.subn("[EMAIL_REDACTED]", cleaned)
        redacted_count += cnt

    return DesensitizedTextResult(
        cleaned_text=cleaned,
        extracted_phones=found_phones,
        extracted_id_cards=found_ids,
        redacted_count=redacted_count,
    )


def sanitize_audit_json(
    obj: Any,
    *,
    known_names: list[str] | None = None,
    known_addresses: list[str] | None = None,
) -> tuple[str, int]:
    """整棵 JSON 审计树原地脱敏（直接委托 Rust `dental_core.sanitize_json_str`，零递归拷贝）。"""
    raw_str = json.dumps(obj, ensure_ascii=False, default=str)
    native = _native_privacy()
    if native is not None:
        safe_str, cnt = native.sanitize_json_str(raw_str, known_names or None, known_addresses or None)
        return str(safe_str), int(cnt)

    def _walk(node: Any) -> Any:
        if isinstance(node, str):
            return desensitize_free_text(node, known_names=known_names, known_addresses=known_addresses).cleaned_text
        if isinstance(node, list):
            return [_walk(x) for x in node]
        if isinstance(node, dict):
            out = {}
            for k, v in node.items():
                if k in ("full_name", "phone", "id_card") and v is not None:
                    out[k] = f"[VAULT_ENCRYPTED_{k.upper()}]"
                elif k == "birth_date" and v:
                    out[k] = "[GENERALIZED]"
                else:
                    out[k] = _walk(v)
            return out
        return node

    return json.dumps(_walk(json.loads(raw_str)), ensure_ascii=False), 0


def format_text_for_audience(text: str, audience: str = "PATIENT") -> tuple[str, int]:
    """分受众输出整形：PATIENT 彻底剥离半角/全角内部引用与孤立短码，并友好化隐私占位符。"""
    src = text or ""
    native = _native_privacy()
    if native is not None:
        out, stripped = native.format_for_audience(src, audience)
        return str(out), int(stripped)
    if audience.strip().upper() != "PATIENT":
        return src, 0
    cleaned = re.sub(r"\s*[\[［【]\s*(?:依据|来源|chunk|raw)\s*[:：][^\]］】]*[\]］】]", "", src, flags=re.I | re.S)
    cleaned = re.sub(r"\s*[|｜]?\s*\b(?:chunk|raw)\s*[:：]\s*[a-zA-Z0-9._:-]+", "", cleaned, flags=re.I)
    cleaned = re.sub(
        r"\[(?:PHONE|ID_CARD|IDCARD|NAME|PER|ADDRESS|ADDR|EMAIL|BANK_CARD|BANKCARD)(?:_\d+|_REDACTED)?\]",
        "（隐私信息已隐藏）",
        cleaned,
        flags=re.I,
    )
    return cleaned.strip(), 0


def desensitize_dicom_file(src_dicom: Path, dst_dicom: Path, patient_uuid: str) -> dict[str, str]:
    """真实 pydicom 脱敏：擦除 PatientName / PatientID / PatientBirthDate / InstitutionName 等 PII 标签。"""
    ds = pydicom.dcmread(str(src_dicom))
    study_uid = str(getattr(ds, "StudyInstanceUID", ""))
    modality_raw = str(getattr(ds, "Modality", "OT"))
    study_date_raw = str(getattr(ds, "StudyDate", "20260101"))
    study_desc = str(getattr(ds, "StudyDescription", ""))

    ds.PatientName = f"ANON_{patient_uuid[:8]}"
    ds.PatientID = patient_uuid
    ds.PatientBirthDate = ""
    if hasattr(ds, "InstitutionName"):
        ds.InstitutionName = "ANON_DENTAL_BRANCH"

    dst_dicom.parent.mkdir(parents=True, exist_ok=True)
    ds.save_as(str(dst_dicom), enforce_file_format=True)

    modality_map = {"CT": "CBCT", "PX": "PANORAMIC", "IO": "PERIAPICAL"}
    iso_date = (
        f"{study_date_raw[:4]}-{study_date_raw[4:6]}-{study_date_raw[6:8]}"
        if len(study_date_raw) == 8
        else "2026-01-01"
    )
    return {
        "source_uid": study_uid,
        "modality": modality_map.get(modality_raw, modality_raw),
        "study_date": iso_date,
        "study_description": study_desc,
    }
