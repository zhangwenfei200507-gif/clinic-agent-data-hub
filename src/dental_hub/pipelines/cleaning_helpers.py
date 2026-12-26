from __future__ import annotations
"""输入粒度的决定。逐项证据由现有血缘表维护。"""
import re


def is_payment_only(text):
    return bool(re.fullmatch(r'(?:我|患者)?(?:今天|昨天|刚才|刚刚)?(?:已经|已|刚)?(?:付过钱|付了钱|付了|付款|支付|交费|缴费|结账)(?:[¥￥]?\s*\d+(?:\.\d{1,2})?\s*(?:元|块钱|块))?(?:了)?[。！! ]*', text.strip()))


def allow_master_alert(outcome, text, quote):
    return outcome == 'VERIFIED' and grounded_alert(text, quote)


def grounded_alert(text, quote):
    if not quote or quote not in text:
        return False
    prefix = re.split(r'[。；，,;\n]', text[:text.index(quote)])[-1]
    return not re.search(r'父亲|母亲|家属|家族史|爸爸|妈妈|孩子|儿子|女儿|姐姐|妹妹|哥哥|弟弟|丈夫|妻子|爱人|否认|没有|并无|并未|从未|无[^，。；,;]{0,16}过敏|无过敏|不过敏|没怀孕|未怀孕', prefix + quote)


def record_decision(conn, payload, key, outcome, version, raw_id=None):
    conn.execute("""INSERT INTO cleaning_decisions
        (tenant_id,branch_id,patient_uuid,source_key,source_channel,outcome,rule_version,raw_id)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
        (payload.tenant_id,payload.branch_id,payload.patient_uuid,key,payload.source_channel,outcome,version,raw_id))


def record_use(conn, tenant, branch, patient, event_id, action_id, purpose):
    """只有实际采用且逐字核对通过的同一患者记录可登记引用。"""
    if purpose not in ('患者档案摘要','患者会话回复') or not action_id:
        return False
    return bool(conn.execute("""
        INSERT INTO evidence_uses(tenant_id,branch_id,patient_uuid,event_id,purpose,action_id)
        SELECT e.tenant_id,e.branch_id,e.patient_uuid,e.event_id,%s,%s
        FROM clinical_anatomical_events e
        JOIN data_lineage_links l ON l.tenant_id=e.tenant_id AND l.target_record_id=e.event_id
          AND l.target_table='clinical_anatomical_events'
        JOIN raw_ingestion_records r ON r.tenant_id=e.tenant_id AND r.raw_id=l.raw_id
          AND r.source_system=e.source_system AND (r.source_record_id=e.source_record_id OR
              e.source_record_id=left(r.source_record_id,110)||':fact:'||(e.structured_attributes->>'fact_index'))
          AND r.payload_sha256=l.raw_payload_sha256
        JOIN cleaning_decisions d ON d.raw_id=r.raw_id AND d.patient_uuid=e.patient_uuid
          AND d.branch_id=e.branch_id AND d.tenant_id=e.tenant_id
        WHERE e.tenant_id=%s AND e.branch_id=%s AND e.patient_uuid=%s AND e.event_id=%s
          AND e.sensitivity_level='NORMAL' AND l.char_start>=0 AND l.char_end>l.char_start
          AND d.outcome='PATIENT_REPORTED' AND e.event_type='PATIENT_REPORTED'
          AND e.verification_status IN ('PENDING_REVIEW','EXTRACTED')
          AND substring(r.desensitized_payload->>'cleaned_text' FROM l.char_start+1 FOR l.char_end-l.char_start)=l.evidence_quote
        ON CONFLICT DO NOTHING RETURNING event_id""",
        (purpose,action_id,tenant,branch,patient,event_id)).fetchone())


def profile_excerpt(conn, tenant, branch, patient):
    """仅在实际组装最新患者自述摘要时登记一次使用。"""
    item = conn.execute("""
        SELECT e.event_id, e.encounter_date, l.evidence_quote
        FROM clinical_anatomical_events e
        JOIN data_lineage_links l ON l.tenant_id=e.tenant_id AND l.target_record_id=e.event_id
          AND l.target_table='clinical_anatomical_events'
        JOIN raw_ingestion_records r ON r.tenant_id=e.tenant_id AND r.raw_id=l.raw_id
          AND r.source_system=e.source_system AND (r.source_record_id=e.source_record_id OR
              e.source_record_id=left(r.source_record_id,110)||':fact:'||(e.structured_attributes->>'fact_index'))
          AND r.payload_sha256=l.raw_payload_sha256 AND l.char_start>=0 AND l.char_end>l.char_start
          AND substring(r.desensitized_payload->>'cleaned_text' FROM l.char_start+1 FOR l.char_end-l.char_start)=l.evidence_quote
        JOIN cleaning_decisions d ON d.raw_id=l.raw_id AND d.patient_uuid=e.patient_uuid
          AND d.tenant_id=e.tenant_id AND d.branch_id=e.branch_id
        WHERE e.tenant_id=%s AND e.branch_id=%s AND e.patient_uuid=%s
          AND d.outcome='PATIENT_REPORTED' AND e.event_type='PATIENT_REPORTED'
          AND e.verification_status IN ('PENDING_REVIEW','EXTRACTED') AND e.sensitivity_level='NORMAL'
          AND (substring(e.raw_description FROM l.char_start+1 FOR l.char_end-l.char_start)=l.evidence_quote
               OR (e.structured_attributes ? 'fact_index' AND position(l.evidence_quote in e.raw_description)>0))
        ORDER BY e.encounter_date DESC,e.created_at DESC,e.event_id LIMIT 1""",
        (tenant,branch,patient)).fetchone()
    if item:
        record_use(conn,tenant,branch,patient,item['event_id'],'latest_report','患者档案摘要')
    return item


def quality_summary(conn, tenant, branch):
    return conn.execute("""
        WITH d AS (
          SELECT * FROM cleaning_decisions WHERE tenant_id=%s AND branch_id=%s
          AND created_at >= now()-interval '7 days'
        ), pending AS (
          SELECT DISTINCT j.patient_uuid,mid FROM clinic_feedback_jobs j
          CROSS JOIN LATERAL unnest(j.message_ids) mid
          WHERE j.tenant_id=%s AND j.branch_id=%s AND j.state='PENDING'
          AND j.created_at >= now()-interval '7 days'
          AND NOT EXISTS (SELECT FROM d WHERE d.patient_uuid=j.patient_uuid AND d.source_key=mid::text)
        ), facts AS (
          SELECT DISTINCT e.event_id,
            l.raw_payload_sha256=r.payload_sha256 AND l.char_start>=0 AND l.char_end>l.char_start
            AND substring(r.desensitized_payload->>'cleaned_text' FROM l.char_start+1 FOR l.char_end-l.char_start)=l.evidence_quote AS covered
          FROM d JOIN raw_ingestion_records r ON r.raw_id=d.raw_id AND r.tenant_id=d.tenant_id
          JOIN clinical_anatomical_events e ON e.tenant_id=d.tenant_id AND e.branch_id=d.branch_id
            AND e.patient_uuid=d.patient_uuid AND e.source_system=r.source_system
            AND (e.source_record_id=r.source_record_id OR
                 e.source_record_id=left(r.source_record_id,110)||':fact:'||(e.structured_attributes->>'fact_index'))
          LEFT JOIN data_lineage_links l ON l.raw_id=d.raw_id AND l.target_record_id=e.event_id
            AND l.tenant_id=d.tenant_id AND l.target_table='clinical_anatomical_events'
        )
        SELECT count(*)+(SELECT count(*) FROM pending) AS inputs, count(*) AS completed,
          count(*) FILTER (WHERE outcome='DEDUPLICATED') AS duplicates,
          count(*) FILTER (WHERE outcome IN ('CONFLICT_ISOLATED','EVIDENCE_ISOLATED')) AS isolated,
          (SELECT count(DISTINCT event_id) FROM facts) AS facts,
          (SELECT count(DISTINCT event_id) FROM facts WHERE covered) AS covered,
          (SELECT count(*) FROM evidence_uses u WHERE u.tenant_id=%s AND u.branch_id=%s
            AND u.event_id IN (SELECT event_id FROM facts)) AS uses
        FROM d""", (tenant,branch,tenant,branch,tenant,branch)).fetchone()

# --- Merged from evidence.py ---
"""证据统一按原文绑定：全部牙位词法、分句局部描述与浏览器 UTF-16 高亮偏移均委托 Rust `dental-fdi`。"""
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

# --- Merged from feedback_facts.py ---
"""患者反馈按原文分段。字符坐标始终相对于同一份脱敏消息。"""

from dataclasses import dataclass
import re

from .agentic_cleaner import AgenticCleaningOutcome, AgenticExtractionResult


@dataclass
class Fact:
    text: str
    start: int = 0
    kind: str = "REPORT"
    sites: tuple[str, ...] = ()
    duplicate_of: str | None = None


_CLAUSE = re.compile(r"[^，,。；;！!\r\n？?]+[？?]?")
_CONNECTOR = re.compile(
    r"但是|不过|而且|另外|我?想(?:了解|咨询|问问)|请问|但(?=没|未|还|现|已)|"
    r"(?:现在|目前)(?=咬|有|又|牙)|(?:下周|明天)(?=计划|准备|想|要)"
)
_SYMPTOM = re.compile(r"疼|痛|出血|松动|肿|不适|敏感|酸软|流脓|发热")
_QUESTION = re.compile(r"[？?]|咨询|想了解|想知道|请问|请.*查|告诉我|什么|怎么|多少|是否|能否|吗$")
_PLAN = re.compile(r"计划|准备|打算|下周|明天|下次|想(?:去|做|检查|预约)|预约")
_NEGATED = re.compile(r"没(?:有|做|拔|补)|尚未|并未|未曾|从未|还未|否认|不[疼痛]|无[疼痛]")
_HISTORY = re.compile(r"以前|之前|曾经|过去|既往|[拔补做种戴]过|已经|已做")


def _kind(text, assertions):
    if is_payment_only(text):
        return "PAYMENT"
    if _QUESTION.search(text) or any(a.get("intent") == "QUESTION" for a in assertions):
        return "QUESTION"
    # “牙齿完好，没有拔除”有明确的肯定陈述，不能整句按否定丢弃。
    if re.search(r"完好|牙还在|牙齿仍在", text):
        return "REPORT"
    if _NEGATED.search(text) or "没怀孕" in text or any(a.get("polarity") == "NEGATED" for a in assertions):
        return "NEGATION"
    if _PLAN.search(text) or any(a.get("temporality") == "PLANNED" for a in assertions):
        return "PLAN"
    if _SYMPTOM.search(text) and all(a.get("condition") in (None, "SUSPECTED") for a in assertions):
        return "SYMPTOM"
    if _HISTORY.search(text) or any(a.get("temporality") in ("COMPLETED", "HISTORICAL") for a in assertions):
        return "HISTORY"
    return "REPORT"


def patient_facts(text: str) -> list[Fact]:
    spans = []
    for clause in _CLAUSE.finditer(text):
        edges = [clause.start()]
        for marker in _CONNECTOR.finditer(text, *clause.span()):
            prefix = text[edges[-1]:marker.start()]
            if prefix.strip() and not _CONNECTOR.fullmatch(prefix):
                edges.append(marker.start())
        edges.append(clause.end())
        for left, right in zip(edges, edges[1:]):
            part = text[left:right]
            if part.strip():
                spans.append((part.strip(), left + len(part) - len(part.lstrip())))
    if len(spans) <= 1:
        spans = [(text, 0)]  # 单句保留末尾标点和旧版模型输入
    facts = []
    previous_sites = ()
    for part, start in spans:
        # 仅为定位规范方位口语，原话与坐标保持不变。
        location = re.sub(r"([左右][上下])(?:边)?(?:那颗|这颗)?大门牙", r"\1门牙", part)
        parsed = parse_cleaning_evidence(location)
        sites = tuple(dict.fromkeys(parsed["fdi_codes"]))
        kind = _kind(part, parsed["assertions"])
        if len(spans) > 1 and re.fullmatch(r"(?:医生)?您好?|你好|医生放心|谢谢(?:您)?", part):
            kind = "GREETING"
        # 保持相邻、未定位牙位的全身风险自述上下文，避免把家属或用药说明剥离。
        if (kind == "REPORT" and not sites and facts and facts[-1].kind == "REPORT"
                and not facts[-1].sites):
            facts[-1].text = text[facts[-1].start:start + len(part)]
            continue
        if facts and re.search(r"[。！？!?\n]", text[facts[-1].start:start]):
            previous_sites = ()
        if sites:
            previous_sites = sites
        elif len(previous_sites) == 1 and kind in {"HISTORY", "SYMPTOM", "NEGATION"}:
            sites = previous_sites
        facts.append(Fact(part, start, kind, sites))
    return facts


def _comparison_text(text):
    """仅归并等价措辞。保留时间、强度、诱因、部位及其他未识别的增量。"""
    text = re.sub(r"[\s。！!，,]|(?:我|患者自述)?(?:左下|右下|左上|右上)?[1-4][1-8]号牙", "", text)
    text = re.sub(r"^我?([左右][上下])(?:边)?(?:那颗|这颗)?大?门牙", r"\1门牙", text)
    text = re.sub(r"咬东西(?:时)?|吃东西受力|咀嚼(?:时)?|咬合时", "咬合", text)
    text = re.sub(r"(?:有点|还是)?隐隐作?[疼痛]", "隐隐痛", text)
    text = re.sub(r"疼痛|疼", "痛", text)
    text = re.sub(r"之前|以前|曾经", "既往", text)
    text = text.replace("补过牙", "补过")
    return re.sub(r"^最近(.+?[天周月])(.+)$", r"\2\1", text.removesuffix("了"))


def _prior(fact, history, day):
    if len(fact.sites) != 1 or fact.sites == ("00",):
        return None
    normalized = _comparison_text(fact.text)
    for row in reversed(history):
        if (row["event_type"] == "PATIENT_REPORTED" and row["anatomical_site"] == fact.sites[0]
                and str(row["encounter_date"]) == day and row["verification_status"] != "SUPERSEDED"
                and normalized == _comparison_text(row["raw_description"])):
            return str(row["event_id"])
    return None


def extract_fact(fact: Fact, cleaner, **kwargs):
    """咨询、计划和否定只存证。独立症状不从相邻操作继承诊断码或冲突。"""
    patient = kwargs["speaker_role"] == "PATIENT"
    notes = {
        "GREETING": "礼貌用语",
        "QUESTION": "咨询不代表诊疗已经发生",
        "PLAN": "计划尚未实施",
        "NEGATION": "否定陈述不作为阳性事实",
        "PAYMENT": "支付自述仅供查账",
    }
    if patient and fact.kind in notes:
        return AgenticCleaningOutcome(
            extraction=AgenticExtractionResult(
                decision="NOOP", decision_reason=notes[fact.kind], anatomical_sites=list(fact.sites),
                evidence_quote=fact.text,
            ),
            char_start=0, char_end=len(fact.text), extractor_model="patient_intent",
        ), "NOOP"

    if patient:
        fact.duplicate_of = fact.duplicate_of or _prior(fact, kwargs["patient_history"], kwargs["interaction_date"])
    if fact.duplicate_of:
        return AgenticCleaningOutcome(
            extraction=AgenticExtractionResult(
                decision="ADD", decision_reason="同日同牙位原有自述已覆盖该事实",
                anatomical_sites=list(fact.sites), evidence_quote=fact.text,
            ),
            char_start=0, char_end=len(fact.text), extractor_model="patient_equivalence",
        ), "DUPLICATE_NOOP"

    outcome = cleaner.clean_record(clean_text=fact.text, **kwargs)
    verdict = outcome.effective_decision
    if not patient:
        return outcome, verdict
    ext = outcome.extraction
    if fact.sites and ext.anatomical_sites in ([], ["00"]):
        ext.anatomical_sites = list(fact.sites)
    if fact.kind == "SYMPTOM":
        ext.diagnosis_codes = []
        ext.procedure_codes = []
        if verdict == "CONFLICT_PENDING":
            verdict = "ACCEPT_NEW"
    if verdict == "DUPLICATE_NOOP" and fact.kind in ("SYMPTOM", "HISTORY"):
        # 无同日同牙位同内容的证据时，宁可保留待核实自述。
        verdict = "ACCEPT_NEW"
    return outcome, verdict
