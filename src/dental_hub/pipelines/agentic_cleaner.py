"""
Step 8 自主清洗多智能体引擎（Neuro-Symbolic Agentic Cleaning Engine）。
====================================================================
融合前沿开源架构范式，彻底取代死板正则与硬编码词表限制：
  1. Cascade Model Router（借鉴 docetl / lotus）：常规门控与抽取走轻量模型，复杂冲突/疑难脏文本自动升档强模型；
  2. Ontology Grounding（借鉴 cognee）：动态加载扩充后的五大黄金词典作为标准编码推理锚点；
  3. Gatekeeper + Grounded Extractor + Self-Correction（借鉴 mem0 / langextract / instructor）：
     自主决策 NOOP / ADD / UPDATE / FLAG_CONFLICT，强制原文字符级精确溯源，校验失败自动回喂错因自修复；
  4. Bi-Temporal Judge Agent（借鉴 graphiti / structsense）：结合患者历史时间轴与财务摘要，
     自主分辨“语义重复(DUPLICATE_NOOP)”、“正常疗程演进(EVOLVE_SUPERSEDE)”与“时空硬冲突(CONFLICT_PENDING)”。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
import json
import re
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from dental_hub.config import get_settings
from dental_hub.knowledge.terminology import (
    GoldenOntologyIndex as GoldenOntologyIndex,
    get_ontology_index,
)
from dental_hub.llm_client import OpenAICompatibleClient


# ---------------------------------------------------------------------------
# 2. 强类型 Pydantic 契约（Extractor + Bi-Temporal Judge）
# ---------------------------------------------------------------------------


class ExtractedAlert(BaseModel):
    code: str = Field(..., description="高危警示码，优先取 ALLERGEN_RISK 的 alert_code")
    risk_code: str | None = Field(default=None, description="对应 ALLERGEN_RISK 字典的 code_value")
    substance: str = Field(default="", description="过敏原/慢病/高危药/特殊状态标准中文名")
    note: str = Field(..., min_length=2, description="供医师核实或前置警示的中文摘要")
    severity: Literal["HIGH", "MEDIUM", "LOW"] = "HIGH"
    evidence_quote: str = Field(..., min_length=1, description="必须从原文逐字截取的连续子串")
    negated: bool = Field(default=False, description="若原文是在明确否定该风险（如'没有青霉素过敏'/'没怀孕'），必须置 True")


class DrugRiskReview(BaseModel):
    clinical_alerts: list[ExtractedAlert]


class AgenticExtractionResult(BaseModel):
    decision: Literal["NOOP", "ADD", "UPDATE", "FLAG_CONFLICT"]
    decision_reason: str = Field(..., min_length=2)
    anatomical_sites: list[str] = Field(default_factory=lambda: ["00"])
    event_type: Literal["DIAGNOSIS", "PROCEDURE", "EXAM", "PRESCRIPTION", "PATIENT_REPORTED"] = "PATIENT_REPORTED"
    diagnosis_codes: list[str] = Field(default_factory=list)
    procedure_codes: list[str] = Field(default_factory=list)
    surfaces: list[str] = Field(default_factory=list)
    clinical_signs: list[str] = Field(default_factory=list)
    clinical_summary: str = Field(default="")
    evidence_quote: str = Field(default="")
    clinical_alerts: list[ExtractedAlert] = Field(default_factory=list)
    confidence: float = Field(default=0.75, ge=0.0, le=1.0)
    needs_judge_escalation: bool = Field(default=False)


class BiTemporalJudgement(BaseModel):
    verdict: Literal["ACCEPT_NEW", "EVOLVE_SUPERSEDE", "CONFLICT_PENDING", "DUPLICATE_NOOP"]
    superseded_event_ids: list[str] = Field(default_factory=list)
    conflict_type: str | None = None
    adjusted_confidence: float = Field(..., ge=0.0, le=1.0)
    reasoning: str = Field(..., min_length=2)


@dataclass
class AgenticCleaningOutcome:
    extraction: AgenticExtractionResult
    char_start: int
    char_end: int
    judgement: BiTemporalJudgement | None = None
    extractor_model: str = ""
    judge_model: str | None = None
    repair_attempts: int = 0
    total_tokens: int = 0
    total_latency_ms: int = 0
    evidence_invalid: bool = False
    validation_notes: list[str] = field(default_factory=list)

    @property
    def effective_decision(self) -> str:
        if self.extraction.decision == "NOOP":
            return "NOOP"
        if self.judgement is not None:
            return self.judgement.verdict
        return "CONFLICT_PENDING" if self.extraction.decision == "FLAG_CONFLICT" else "ACCEPT_NEW"

    @property
    def active_alerts(self) -> list[ExtractedAlert]:
        """过滤掉模型已识别为明确否定语境（negated=True）的假阳性告警。"""
        return [a for a in self.extraction.clinical_alerts if not a.negated]


# ---------------------------------------------------------------------------
# 3. 级联模型路由器 + 多智能体清洗核心引擎
# ---------------------------------------------------------------------------


EXTRACTOR_SYSTEM_PROMPT = """你是口腔医疗 Agent 数据中台内置的【自主门控与溯源抽取智能体（Gatekeeper + Extractor + Normalizer）】。
你必须完全依靠临床医学理解自主判断，绝不机械匹配关键词。

核心任务（严格输出单个 JSON 对象，不要输出任何 Markdown 围栏以外的多余文字）：
1. **自主门控决策（decision）**：
   - `NOOP`：纯礼貌寒暄、确认收到、再见等无任何临床/症状/预约意图/安全风险增量的文本（如“好的谢谢”“收到”“拜拜”“辛苦了”）。注意：只要夹带任何哪怕轻描淡写的症状、牙痛、出血、过敏、怀孕、用药或处置信息（例如“没事了就是昨晚喝冰水左下后牙窜痛一下”），绝不是 NOOP！
   - `ADD`：包含新的临床主诉、检查、诊断、处置、预约诉求或安全风险。
   - `UPDATE`：对患者既有症状、在途疗程或病史状态作出进展更新、纠偏或补充。
   - `FLAG_CONFLICT`：文本内部自相矛盾或与下方提供的患者历史事实明显存在临床/时空冲突。
2. **口腔本体标准化对齐**：
   - 将口语、方言、错别字、美式/Palmer 牙位统一映射到标准 ISO 3950 FDI 码（如“左下倒数第二颗大牙/左下七”→`"37"`，“右下六龄齿/右下第一大牙”→`"46"`，“左上智齿”→`"28"`，“上排右侧虎牙”→`"13"`；无法定位具体牙位时用 `"00"` 或对应区域码）。
   - 将诊断、操作、牙面、临床体征、过敏/慢病/高危用药/妊娠等对齐到提供的黄金词典标准码。
   - 若说话人角色为 `PATIENT`，`event_type` 固定填 `"PATIENT_REPORTED"`；若为 `DOCTOR`/`CLINIC_STAFF`，按内容填 `"PROCEDURE"` / `"DIAGNOSIS"` / `"EXAM"` / `"PRESCRIPTION"`。
3. **否定语境精准判别（防误杀）**：
   - 若原文明确否定某过敏或状态（例如“我没有青霉素过敏”、“否认高血压糖尿病”、“医生说不是怀孕”），不要生成有效告警；若列出该项则必须将 `negated` 设为 `true`。
   - 仅对**真实存在或疑似存在**的过敏、妊娠、哺乳、高危用药（双膦酸盐/地舒单抗/华法林/阿司匹林等）、全身慢病、术后异常出血/张口受限/呼吸困难生成 `negated=false` 的 `clinical_alerts`。
   - 先分清本人、家属与否定语境。仅家属病史不得生成患者本人阳性警示。本人自述的风险须单独截取本人原话，严禁由支付自述推导治疗完成。
   - 凡命中 `ALLERGEN_RISK` 本体目录的每一项风险，**必须逐一独立生成告警对象**并准确填写对应 `risk_code`（如 `STATE_PREGNANCY`、`ALG_CEPHALOSPORIN`）与 `code`（如 `PREGNANCY_PENDING_VERIFY`、`ALLERGY_PENDING_VERIFY`）；`note` 必须保留原文关键定量/事实并标注客观来源（如“患者自述怀孕8周”、“患者随访自述疑似头孢菌素过敏”）。
4. **原文精确溯源宪法（绝对红线）**：
   - 当 `decision != "NOOP"` 时，`evidence_quote` 及每条 `clinical_alerts[].evidence_quote` **必须逐字原样复制输入原文中的连续子串**（不可增删改任何标点或汉字！）。
5. **级联升级信号（needs_judge_escalation）**：
   - 遇到复杂脏文本、多牙位错综表述、疑似与历史记录冲突或置信度低于 0.75 时，将 `needs_judge_escalation` 设为 `true`。

严格输出 JSON Schema：
{
  "decision": "NOOP | ADD | UPDATE | FLAG_CONFLICT",
  "decision_reason": "简明中文判断理由",
  "anatomical_sites": ["36"],
  "event_type": "DIAGNOSIS | PROCEDURE | EXAM | PRESCRIPTION | PATIENT_REPORTED",
  "diagnosis_codes": ["K04.0"],
  "procedure_codes": ["PROC_ROOT_CANAL"],
  "surfaces": ["SURF_MOD"],
  "clinical_signs": ["PAIN_SPONTANEOUS"],
  "clinical_summary": "简洁标准化中文临床摘要",
  "evidence_quote": "逐字截取自原文的连续子串",
  "clinical_alerts": [
    {
      "code": "ALLERGY_PENDING_VERIFY",
      "risk_code": "ALG_CEPHALOSPORIN",
      "substance": "头孢菌素",
      "note": "患者随访自述疑似头孢菌素过敏",
      "severity": "HIGH",
      "evidence_quote": "逐字截取自原文的连续子串",
      "negated": false
    }
  ],
  "confidence": 0.85,
  "needs_judge_escalation": false
}"""


JUDGE_SYSTEM_PROMPT = """你是口腔医疗 Agent 数据中台内置的【双时态临床仲裁智能体（Bi-Temporal Judge Agent）】。
你需要结合“新抽取临床事实”、“患者历史黄金时间轴”与“财务/高危画像摘要”，站在严谨口腔主治医师与医疗质控专家视角，做出最终裁决。

裁决原语（严格输出单个 JSON 对象）：
1. `DUPLICATE_NOOP`：仅当同患者在同一天（或极近时段）的新记录中，**所有牙位、症状、诊疗诉求与安全风险均已被历史同日记录完整覆盖、没有任何新增牙位或新临床诉求**时，才判为 `DUPLICATE_NOOP`。只要包含新的具体牙位（例如历史是全口`00`，新记录出现`38`阻生智齿）或新的诊疗/预约诉求，绝不能判 `DUPLICATE_NOOP`！
2. `EVOLVE_SUPERSEDE`：患者明确撤回并更正同牙位本人的旧自述时，仅替代那条旧自述。原文明确记录临床状态或已实施操作变化（例如深龋后已行根管治疗，或术后渗血后复查创口愈合）。同日换词、描述更具体、说“仍然”或“还是”均不足以证明进展。只列出确被新状态取代的旧事件 UUID，保留已完成的治疗记录。
3. `CONFLICT_PENDING`：存在不可逆时空硬冲突或严重临床逻辑矛盾：
   - 例如：某恒牙历史上已核验拔除（`PROC_EXTRACTION` / `PROC_EXTRACTION_IMPACTED` 且 VERIFIED），之后日期却再次出现对该同一牙位做补牙、根管治疗或牙髓炎治疗；
   - 例如：某种植体已核验取出（`PROC_IMPLANT_REMOVAL`），后续却记录对该牙位种植冠拧紧/戴牙；
   - 例如：历史存在明确且已核实的高危事实，新记录出现无法合理解释的直接矛盾。
   一旦判定 `CONFLICT_PENDING`，`adjusted_confidence` 必须压低至 `<= 0.25`（不可逆拔除后再治疗压至 `0.0`）。
4. `ACCEPT_NEW`：合理、无冲突的新增临床事实或随访补充。

严格输出 JSON Schema：
{
  "verdict": "ACCEPT_NEW | EVOLVE_SUPERSEDE | CONFLICT_PENDING | DUPLICATE_NOOP",
  "superseded_event_ids": [],
  "conflict_type": null,
  "adjusted_confidence": 0.85,
  "reasoning": "清晰、可审计的中文临床时序推理依据"
}"""


PATIENT_UPDATE_RECHECK_PROMPT = """复核同一天、同一牙位的患者自述。对照本次脱敏原文与该牙位既往原文，核对新增事实。
输出单个 JSON 对象，字段为 verdict、reasoning、adjusted_confidence。
只有原文中的部位、症状、触发条件、程度、时间、疗程、诉求和风险都已被既往自述覆盖，才将 verdict 设为 DUPLICATE_NOOP。
术语换词和相同触发条件的改写属于重复。描述“仍有”与既往同日事实相符时，没有明确变化。
如果患者明确撤回本人刚才的描述并改正同一牙位、同一症状，返回 EVOLVE_SUPERSEDE 并用 superseded_event_ids 指明被更正的自述编号。
其他有任何新的临床事实、明确变化或无法确认是否重复时，将 verdict 设为 ACCEPT_NEW，保留两次客观自述记录。解释必须依据双方原文。"""


DRUG_RISK_RECHECK_PROMPT = """逐项复核新记录中明确出现的药品名。按给定药品别名的字典编码逐项核对，仅使用本轮原文。
药品名称仅用于定位证据。过敏类必须有患者本人的过敏史或服药后反应。高危用药必须有患者本人的实际用药或给药史。
忽略被否认、计划使用、他人用药、提问或仅列举的药名。不要根据历史或相近商品名生成告警。
只返回 {"clinical_alerts": [...]}。每条含 code、risk_code、substance、note、severity、evidence_quote、negated。
evidence_quote 必须逐字取自原文，并包含对应药品别名以及可判定过敏反应或给药史的上下文。"""


def _extract_json_dict(raw_content: str) -> dict[str, Any]:
    """容错解析模型输出的 JSON 对象（兼容偶发 Markdown 代码块包裹）。"""
    text = raw_content.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass
    m = re.search(r"\{.*\}", text, flags=re.DOTALL)
    if m:
        obj = json.loads(m.group(0))
        if isinstance(obj, dict):
            return obj
    raise ValueError(f"模型输出不是合法 JSON 对象: {text[:200]}")


def _find_exact_span(source_text: str, quote: str) -> tuple[int, int] | None:
    """原文字符级物理硬核验：仅当 quote 是 source_text 的真实精确连续子串时返回 (start, end)。"""
    if not quote:
        return None
    idx = source_text.find(quote)
    if idx >= 0:
        return idx, idx + len(quote)
    return None


class AgenticCleaningEngine:
    """中台内置自主清洗与双时态仲裁多智能体引擎（支持 OpenAI API 与本地 Ollama 级联路由）。"""

    def __init__(self, client: OpenAICompatibleClient | None = None) -> None:
        self.settings = get_settings()
        self.ontology = get_ontology_index()
        self.client = client or OpenAICompatibleClient(
            base_url=self.settings.resolved_cleaner_base_url,
            api_key=self.settings.resolved_cleaner_api_key,
            timeout_seconds=self.settings.sim_llm_timeout_seconds,
        )

    @property
    def is_available(self) -> bool:
        return bool(self.settings.cleaner_llm_enabled and self.client.is_configured)

    def _validate_extraction_physics(
        self,
        source_text: str,
        speaker_role: str,
        ext: AgenticExtractionResult,
    ) -> tuple[list[str], tuple[int, int]]:
        """宪法级物理核验：原文偏移存在性 + 黄金词典编码合法性。"""
        errors: list[str] = []
        span = (0, 0)

        # 1. 合法化牙位码
        if not ext.anatomical_sites:
            ext.anatomical_sites = ["00"]
        bad_sites = [s for s in ext.anatomical_sites if s not in self.ontology.fdi_codes]
        if bad_sites:
            errors.append(f"anatomical_sites 包含非法 FDI 码 {bad_sites}，请使用 ISO 3950 标准两位数码（未知填 '00'）。")

        # 保留明确的 FDI 两位数。带 # 的美式编号仍交给原归一化逻辑。
        explicit = set(re.findall(r"(?<![0-9#])([1-4][1-8])号牙", source_text))
        if ext.decision == "NOOP" and explicit and re.search(r"痛|疼|出血|松动|肿|不适|敏感", source_text):
            errors.append("有明确牙位与症状，请提取原话，是否重复由后续历史比对判断。")
        if ext.decision != "NOOP" and explicit and not explicit.intersection(ext.anatomical_sites):
            errors.append(f"原文明确提到牙位 {sorted(explicit)}，请核对牙位编号及其原文证据。")

        # 2. 合法化标准编码（非黄金词典编码直接指正）
        bad_icds = [c for c in ext.diagnosis_codes if c not in self.ontology.icd10]
        if bad_icds:
            errors.append(f"diagnosis_codes 包含不在 WHO ICD-10 黄金字典中的码 {bad_icds}。")
        bad_procs = [c for c in ext.procedure_codes if c not in self.ontology.procedures]
        if bad_procs:
            errors.append(f"procedure_codes 包含不在 DENTAL_PROC 黄金字典中的码 {bad_procs}。")
        bad_surfs = [c for c in ext.surfaces if c not in self.ontology.surfaces]
        if bad_surfs:
            errors.append(f"surfaces 包含非法牙面码 {bad_surfs}。")
        bad_signs = [c for c in ext.clinical_signs if c not in self.ontology.clinical_signs]
        if bad_signs:
            errors.append(f"clinical_signs 包含非法体征码 {bad_signs}。")

        for al in ext.clinical_alerts:
            if al.risk_code and al.risk_code not in self.ontology.risk_entities:
                errors.append(f"clinical_alerts 中 risk_code={al.risk_code} 不在 ALLERGEN_RISK 黄金字典中。")
            terms = self.ontology.named_drug_mentions(al.evidence_quote)
            if al.risk_code in self.ontology.drug_risk_aliases and terms and al.risk_code not in terms:
                errors.append(f"告警 {al.risk_code} 的原文药名对应编码 {list(terms)}，请按药名重新核验。")

        # 3. 原文字符级精确溯源硬核验（防清洗期幻觉）
        if ext.decision != "NOOP":
            found = _find_exact_span(source_text, ext.evidence_quote)
            if found is None:
                errors.append(
                    f"evidence_quote='{ext.evidence_quote}' 不是输入原文的精确连续子串，必须逐字原样截取原文！"
                )
            else:
                span = found

            for al in ext.clinical_alerts:
                if not al.negated and _find_exact_span(source_text, al.evidence_quote) is None:
                    errors.append(
                        f"告警({al.substance or al.code})的 evidence_quote='{al.evidence_quote}' 未在原文逐字命中！"
                    )

        # 4. 权威分层底线：患者自述 event_type 强制锁定 PATIENT_REPORTED（置信度封顶留到级联路由判断之后）
        if speaker_role == "PATIENT" and ext.decision != "NOOP":
            ext.event_type = "PATIENT_REPORTED"

        return errors, span

    def clean_record(
        self,
        *,
        clean_text: str,
        speaker_role: str,
        interaction_date: str,
        source_channel: str,
        patient_history: list[dict[str, Any]] | None = None,
        existing_alerts: list[dict[str, Any]] | None = None,
        billing_summary: list[dict[str, Any]] | None = None,
        force_judge: bool = False,
    ) -> AgenticCleaningOutcome:
        """执行完整多 Agent 自主清洗（门控 -> 溯源抽取与自修复 -> 双时态仲裁）。"""
        if not self.is_available:
            raise RuntimeError(
                "中台内置自主清洗引擎未启用或未配置有效模型 API（请检查 .env 中的 CLEANER_LLM_* / SIM_LLM_API_KEY）。"
            )

        history_list = patient_history or []
        alerts_list = existing_alerts or []
        billing_list = billing_summary or []

        grounding_ctx = self.ontology.build_grounding_prompt(clean_text)
        history_preview = [
            {
                "event_id": str(h.get("event_id", "")),
                "date": str(h.get("encounter_date", "")),
                "site": h.get("anatomical_site"),
                "type": h.get("event_type"),
                "code": h.get("standard_code"),
                "status": h.get("verification_status"),
                "desc": str(h.get("raw_description", ""))[:120],
            }
            for h in history_list[-12:]
        ]

        user_prompt = (
            f"{grounding_ctx}\n\n"
            f"【待清洗脱敏记录】\n"
            f"- 说话人角色：{speaker_role}\n"
            f"- 来源渠道：{source_channel}\n"
            f"- 发生日期：{interaction_date}\n"
            f"- 原文文本（evidence_quote 必须逐字取自此段）：\n{clean_text}\n\n"
            f"【患者已有高危警示】：{json.dumps(alerts_list[-8:], ensure_ascii=False)}\n"
            f"【患者近期历史事件摘要】：{json.dumps(history_preview, ensure_ascii=False)}"
        )

        messages: list[dict[str, Any]] = [
            {"role": "system", "content": EXTRACTOR_SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ]

        fast_model = self.settings.resolved_cleaner_fast_model
        judge_model = self.settings.resolved_cleaner_judge_model

        total_tokens = 0
        total_latency_ms = 0
        repair_attempts = 0
        validation_notes: list[str] = []
        used_extractor_model = fast_model
        extraction: AgenticExtractionResult | None = None
        verified_span = (0, 0)

        # Stage 1 + 2: 门控抽取 + Instructor 风格错因回喂自修复环（最多 3 轮：首轮 fast + 2 轮自修复，末轮自动升档 judge）
        for attempt in range(3):
            target_model = judge_model if attempt == 2 else fast_model
            used_extractor_model = target_model
            resp = self.client.chat_completions(
                model=target_model,
                messages=messages,
                response_format={"type": "json_object"},
                temperature=0.0,
                max_tokens=900,
            )
            total_tokens += resp.total_tokens
            total_latency_ms += resp.latency_ms

            try:
                parsed = _extract_json_dict(resp.content)
                candidate = AgenticExtractionResult.model_validate(parsed)
            except (ValueError, ValidationError) as exc:
                repair_attempts += 1
                err_msg = f"JSON/Schema 校验失败: {exc}"
                validation_notes.append(err_msg)
                messages.append({"role": "assistant", "content": resp.content})
                messages.append(
                    {"role": "user", "content": f"你的输出未通过强类型校验，请修正后仅输出合法 JSON：{err_msg}"}
                )
                continue

            phys_errors, span = self._validate_extraction_physics(clean_text, speaker_role, candidate)
            if not phys_errors:
                extraction = candidate
                verified_span = span
                break

            repair_attempts += 1
            validation_notes.extend(phys_errors)
            messages.append({"role": "assistant", "content": resp.content})
            messages.append(
                {
                    "role": "user",
                    "content": (
                        "你的抽取未通过医疗中台物理溯源/字典核验，请逐项修正后重新输出完整 JSON：\n"
                        + "\n".join(f"- {e}" for e in phys_errors)
                    ),
                }
            )

        evidence_invalid = False
        # 三轮修复后仍无法定位证据的记录单独隔离。
        if extraction is None:
            parsed = _extract_json_dict(resp.content)
            extraction = AgenticExtractionResult.model_validate(parsed)
            extraction.anatomical_sites = [s for s in extraction.anatomical_sites if s in self.ontology.fdi_codes] or ["00"]
            extraction.diagnosis_codes = [c for c in extraction.diagnosis_codes if c in self.ontology.icd10]
            extraction.procedure_codes = [c for c in extraction.procedure_codes if c in self.ontology.procedures]
            extraction.surfaces = [c for c in extraction.surfaces if c in self.ontology.surfaces]
            extraction.clinical_signs = [c for c in extraction.clinical_signs if c in self.ontology.clinical_signs]
            grounded_alerts=[]
            for al in extraction.clinical_alerts:
                if al.risk_code and al.risk_code not in self.ontology.risk_entities:
                    al.risk_code = None
                named=self.ontology.named_drug_mentions(al.evidence_quote)
                if _find_exact_span(clean_text,al.evidence_quote) is None or (
                    al.risk_code in self.ontology.drug_risk_aliases and named and al.risk_code not in named
                ):
                    continue
                grounded_alerts.append(al)
            extraction.clinical_alerts=grounded_alerts
            if extraction.decision != "NOOP":
                found = _find_exact_span(clean_text, extraction.evidence_quote)
                if found is None:
                    evidence_invalid = True
                    verified_span = (0, 0)
                else:
                    verified_span = found
            if speaker_role == "PATIENT" and extraction.decision != "NOOP":
                extraction.event_type = "PATIENT_REPORTED"
            remaining_errors, _ = self._validate_extraction_physics(clean_text,speaker_role,extraction)
            evidence_invalid = evidence_invalid or bool(remaining_errors)
            validation_notes.append("证据未通过，自动隔离" if evidence_invalid else "已裁剪无效编码")

        named=self.ontology.named_drug_mentions(clean_text)
        covered={al.risk_code for al in extraction.clinical_alerts
                 if al.risk_code in self.ontology.named_drug_mentions(al.evidence_quote)
                 and _find_exact_span(clean_text,al.evidence_quote) is not None}
        missing={code:aliases for code,aliases in named.items() if code not in covered}
        if missing and extraction.decision!="NOOP":
            response=self.client.chat_completions(
                model=judge_model,
                messages=[{"role":"system","content":DRUG_RISK_RECHECK_PROMPT},
                          {"role":"user","content":json.dumps({"source":clean_text,"candidates":missing},ensure_ascii=False)}],
                response_format={"type":"json_object"},temperature=0.0,max_tokens=620,
            )
            total_tokens+=response.total_tokens
            total_latency_ms+=response.latency_ms
            reviewed=DrugRiskReview.model_validate(_extract_json_dict(response.content))
            for al in reviewed.clinical_alerts:
                if (not al.negated and al.risk_code in missing
                        and al.risk_code in self.ontology.named_drug_mentions(al.evidence_quote)
                        and _find_exact_span(clean_text,al.evidence_quote) is not None):
                    extraction.clinical_alerts.append(al)
                    missing.pop(al.risk_code)

        # 统一归一化告警标准字段（命中 ALLERGEN_RISK 本体时强制对齐标准中文名与标准 alert_code）
        for al in extraction.clinical_alerts:
            if al.risk_code and al.risk_code in self.ontology.risk_entities:
                meta = self.ontology.risk_entities[al.risk_code]
                al.substance = meta["display_name_zh"]
                al.code = meta["alert_code"]

        # Stage 3: 双时态 Judge 仲裁智能体（级联路由：仅当非 NOOP 且存在历史上下文或触发升档信号时启用强模型）
        judgement: BiTemporalJudgement | None = None
        used_judge_model: str | None = None
        has_relevant_history = bool(history_preview)
        should_run_judge = extraction.decision != "NOOP" and (
            force_judge
            or has_relevant_history
            or extraction.needs_judge_escalation
            or extraction.decision in ("UPDATE", "FLAG_CONFLICT")
            or extraction.confidence < 0.75
        )

        if should_run_judge:
            used_judge_model = judge_model
            judge_payload = {
                "new_record": {
                    "interaction_date": interaction_date,
                    "speaker_role": speaker_role,
                    "source_channel": source_channel,
                    "clean_text": clean_text,
                    "extraction": extraction.model_dump(),
                },
                "patient_history_timeline": history_preview,
                "existing_alerts": alerts_list[-8:],
                "billing_summary": billing_list[-8:],
            }
            j_resp = self.client.chat_completions(
                model=judge_model,
                messages=[
                    {"role": "system", "content": JUDGE_SYSTEM_PROMPT},
                    {"role": "user", "content": json.dumps(judge_payload, ensure_ascii=False)},
                ],
                response_format={"type": "json_object"},
                temperature=0.0,
                max_tokens=500,
            )
            total_tokens += j_resp.total_tokens
            total_latency_ms += j_resp.latency_ms
            j_dict = _extract_json_dict(j_resp.content)
            judgement = BiTemporalJudgement.model_validate(j_dict)

            # 物理校验：superseded_event_ids 必须是真实传入的历史 event_id，杜绝幻觉 UUID
            valid_hist_ids = {h["event_id"] for h in history_preview if h.get("event_id")}
            judgement.superseded_event_ids = [eid for eid in judgement.superseded_event_ids if eid in valid_hist_ids]
            if (speaker_role == 'PATIENT' and judgement.verdict in ('ACCEPT_NEW','EVOLVE_SUPERSEDE')
                    and len(extraction.anatomical_sites)==1 and extraction.anatomical_sites[0]!='00'):
                earlier_reports = [h for h in history_preview if h['date']==interaction_date
                                   and h['type']=='PATIENT_REPORTED' and h['site']==extraction.anatomical_sites[0]
                                   and h['status']!='CONFLICT_PENDING']
                if earlier_reports:
                    review_response = self.client.chat_completions(
                        model=judge_model,
                        messages=[
                            {'role':'system','content':PATIENT_UPDATE_RECHECK_PROMPT},
                            {'role':'user','content':json.dumps({'new_record':judge_payload['new_record'],
                                                               'prior_reports':earlier_reports},ensure_ascii=False)},
                        ],
                        response_format={'type':'json_object'},temperature=0.0,max_tokens=300,
                    )
                    total_tokens += review_response.total_tokens
                    total_latency_ms += review_response.latency_ms
                    judgement = BiTemporalJudgement.model_validate(_extract_json_dict(review_response.content))
                    eligible = {h['event_id'] for h in earlier_reports if h['status'] in ('PENDING_REVIEW','EXTRACTED')}
                    targets = set(judgement.superseded_event_ids)
                    correction = (judgement.verdict == 'EVOLVE_SUPERSEDE' and len(targets) == 1
                                  and targets <= eligible and re.search(r'说错|记错|更正|撤回|描述有误', clean_text))
                    if not correction:
                        if judgement.verdict != 'DUPLICATE_NOOP':
                            judgement.verdict = 'ACCEPT_NEW'
                        judgement.superseded_event_ids = []
            if speaker_role == "PATIENT" and judgement.verdict in ("ACCEPT_NEW", "EVOLVE_SUPERSEDE"):
                judgement.adjusted_confidence = min(judgement.adjusted_confidence, 0.60)

        # 最终权威分层底线：患者自述（Tier 3）置信度上限锁定 <= 0.60
        if speaker_role == "PATIENT" and extraction.decision != "NOOP":
            extraction.confidence = min(extraction.confidence, 0.60)

        return AgenticCleaningOutcome(
            evidence_invalid=evidence_invalid,
            extraction=extraction,
            char_start=verified_span[0],
            char_end=verified_span[1],
            judgement=judgement,
            extractor_model=used_extractor_model,
            judge_model=used_judge_model,
            repair_attempts=repair_attempts,
            total_tokens=total_tokens,
            total_latency_ms=total_latency_ms,
            validation_notes=validation_notes,
        )


@lru_cache(maxsize=1)
def get_agentic_cleaning_engine() -> AgenticCleaningEngine:
    return AgenticCleaningEngine()
