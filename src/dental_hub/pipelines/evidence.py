"""证据统一按原文绑定：全部牙位词法、分句局部描述与浏览器 UTF-16 高亮偏移均委托 Rust `dental-fdi`。"""
from __future__ import annotations

import re
from typing import Any

from dental_hub.knowledge.terminology import get_dental_core

RISK = re.compile(r"华法林|阿司匹林|利伐沙班|青霉素|双膦酸盐|地舒单抗|头孢|怀孕|孕\d+周")
ACTION = re.compile(r"树脂补牙|根管治疗|已拔除|拔智齿|拔牙|种植体|全瓷冠|洁牙|龈下刮治|酸软不适|冷热敏感|咬合痛")


def python_matches(text: str) -> list[tuple[int, int]]:
    """纯 Python 对照基准（供离线对比测试与显式 python 模式兜底）。"""
    spans: list[tuple[int, int]] = []
    for match in re.finditer(r"(?=([1-4][1-8]))", text or ""):
        i, j = match.span(1)
        before = text[max(0, i - 12) : i]
        left, right = before.rstrip(), text[j : j + 12].lstrip()
        if left.endswith(tuple("¥￥.:：/-岁月")) and not left.endswith("牙位："):
            continue
        if before.endswith(tuple("0123456789")) or right.startswith(tuple("0123456789元岁年月日天周时分点%％./:-：")):
            continue
        prefix = left.endswith(("牙位", "FDI", "牙号", "拔除", "拔牙", "缺牙", "拔", "补", "#"))
        suffix = right.startswith(
            ("牙", "号", "龋", "缺", "阻生", "根管", "种植", "补牙", "全瓷", "拔", "充填", "松动", "健康", "完好", "正常", "未见", "无龋", "残根", "（", "(")
        )
        if prefix or suffix or re.match(r"、\s*[1-4][1-8]", right) or (spans and text[spans[-1][1] : i].strip() == "、"):
            spans.append((i, j))
    return spans


def matches(text: str) -> list[tuple[int, int]]:
    """返回原文 Unicode 字符索引区间（优先调用 Rust `dental-fdi`）。"""
    if not text:
        return []
    core = get_dental_core()
    if core is not None:
        parsed = core.parse_clinical_text(text, False)
        # 将字节偏移精确换算为 Python str 字符偏移
        raw_bytes = text.encode("utf-8")
        out: list[tuple[int, int]] = []
        for s in parsed["spans"]:
            c_start = len(raw_bytes[: s["byte_start"]].decode("utf-8"))
            c_end = len(raw_bytes[: s["byte_end"]].decode("utf-8"))
            out.append((c_start, c_end))
        return out
    return python_matches(text)


def utf8_bytes_to_char_and_utf16_span(text: str, start_byte: int, end_byte: int) -> dict[str, Any]:
    """将原生引擎输出的 UTF-8 字节左闭右开区间精确换算为 Python 字符索引与浏览器 UTF-16 码元区间。"""
    if not text:
        return {"char_start": 0, "char_end": 0, "utf16_start": 0, "utf16_end": 0, "quote": ""}
    raw = text.encode("utf-8")
    sb = max(0, min(int(start_byte), len(raw)))
    eb = max(sb, min(int(end_byte), len(raw)))
    prefix = raw[:sb].decode("utf-8", errors="ignore")
    seg = raw[sb:eb].decode("utf-8", errors="ignore")
    char_start = len(prefix)
    char_end = char_start + len(seg)
    utf16_start = len(prefix.encode("utf-16-le")) // 2
    utf16_end = utf16_start + len(seg.encode("utf-16-le")) // 2
    return {
        "char_start": char_start,
        "char_end": char_end,
        "utf16_start": utf16_start,
        "utf16_end": utf16_end,
        "quote": text[char_start:char_end],
    }


def parse_cleaning_evidence(text: str, *, is_treatment_plan: bool = False) -> dict[str, Any]:
    """返回供中台清洗三栏解剖台使用的完整 Rust 确定性解析元数据、语义断言与精确 UTF-16 `evidence_spans`。"""
    if not text:
        return {
            "engine": "rust_core",
            "status": "ok",
            "assertion_schema_version": 1,
            "assertions": [],
            "elapsed_us": 0,
            "fdi_codes": [],
            "findings": [],
            "surfaces": [],
            "clinical_signs": [],
            "evidence_spans": [],
        }
    core = get_dental_core()
    if core is not None:
        parsed = core.parse_clinical_text(text, is_treatment_plan)
        schema_ver = parsed.get("assertion_schema_version")
        assertions = parsed.get("assertions") if isinstance(parsed.get("assertions"), list) else []
        return {
            "engine": "rust_core",
            "status": "ok" if schema_ver == 1 else "unavailable",
            "assertion_schema_version": schema_ver,
            "assertions": list(assertions),
            "elapsed_us": int(parsed["elapsed_us"]),
            "fdi_codes": list(parsed["fdi_codes"]),
            "findings": list(parsed["findings"]),
            "surfaces": list(parsed["surfaces"]),
            "clinical_signs": list(parsed["clinical_signs"]),
            "evidence_spans": [
                {"start": int(es["start"]), "end": int(es["end"]), "kind": str(es["kind"])}
                for es in parsed["evidence_spans"]
            ],
        }

    spans = [(a, b, "tooth") for a, b in python_matches(text)]
    for regex, kind in [(RISK, "risk"), (ACTION, "action")]:
        spans.extend((*m.span(), kind) for m in regex.finditer(text))
    offsets = [0]
    for ch in text:
        offsets.append(offsets[-1] + (2 if ord(ch) > 65535 else 1))
    return {
        "engine": "python_fallback",
        "status": "unavailable",
        "assertion_schema_version": None,
        "assertions": [],
        "elapsed_us": 0,
        "fdi_codes": [],
        "findings": [],
        "surfaces": [],
        "clinical_signs": [],
        "evidence_spans": [{"start": offsets[a], "end": offsets[b], "kind": kind} for a, b, kind in sorted(spans)],
    }


def evidence_spans(text: str) -> list[dict[str, Any]]:
    """直接返回前端零正则消费的 UTF-16 荧光高亮 Span 列表。"""
    return parse_cleaning_evidence(text)["evidence_spans"]


def local_description(text: str, site: str) -> str:
    """按牙位精确切分局部描述（多牙位绝不跨牙复制整句）。"""
    if not text:
        return str(site)
    core = get_dental_core()
    if core is not None:
        return str(core.local_description_for_site(text, str(site)))
    spans = python_matches(text)
    if len({text[a:b] for a, b in spans}) < 2:
        return text
    parts = []
    for index, (a, b) in enumerate(spans):
        if text[a:b] != str(site):
            continue
        start = a if index else 0
        stop = spans[index + 1][0] if index + 1 < len(spans) else len(text)
        parts.append(text[start:stop].strip(" ，,。；;、"))
    return "；".join(parts) or str(site)
