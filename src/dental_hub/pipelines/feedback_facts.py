"""患者反馈按原文分段。字符坐标始终相对于同一份脱敏消息。"""

from __future__ import annotations

from dataclasses import dataclass
import re

from .agentic_cleaner import AgenticCleaningOutcome, AgenticExtractionResult
from .cleaning_decisions import is_payment_only
from .evidence import parse_cleaning_evidence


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
