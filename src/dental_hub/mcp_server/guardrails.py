"""
Step 5 核心模块 —— 后置三道防幻觉校验器（Post-Generation Medical Guardrails）。
===================================================================================
确定性价格提取、引用短码核验与 26 条临床禁忌否定窗全部委托至 Rust `native/dental_core` 内核；
Python 层仅负责 PostgreSQL 不可变存证表反查 I/O 与合规兜底话术拼装。
"""

from __future__ import annotations

import json
import re
from typing import Any

from dental_hub.db import tenant_connection
from dental_hub.knowledge.terminology import get_contraindication_checker
from dental_hub.knowledge.terminology import get_dental_core

CITATION_BLOCK_RE = re.compile(r"[\[［【]\s*依据\s*[:：]\s*([^\]］】]+)[\]］】]")
RAW_CODE_RE = re.compile(r"\braw[:：]\s*([0-9a-fA-F\-]{6,36})\b", flags=re.IGNORECASE)
CHUNK_CODE_RE = re.compile(r"\bchunk[:：]\s*([0-9a-fA-F\-]{6,36})\b", flags=re.IGNORECASE)

PRICE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"[¥￥]\s*(\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)"),
    re.compile(r"(?<![0-9\-])(\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)\s*(?:元|块钱|RMB|CNY)"),
    re.compile(
        r"(?:报价|价格|活动价|挂牌价|原价|现价|套餐价|费用|实收|金额|单价)[：:约为是仅需只要\s]{0,5}(\d{3,6}(?:\.\d{1,2})?)"
    ),
)

REFUSAL_ACK_KEYWORDS: tuple[str, ...] = (
    "暂无", "未查询到", "没有找到", "无法提供", "无相关记录", "无法报价",
    "不在本院", "未收录", "联系人工", "咨询执业医师", "核实", "拒答", "无可靠依据",
)


def extract_mentioned_prices(text: str) -> list[float]:
    """从回复文本中提取去重后的报价金额数值列表（委托 Rust `dental-guard`）。"""
    core = get_dental_core()
    if core is not None:
        return [float(v) for v in core.extract_mentioned_prices(text or "")]
    found: list[float] = []
    seen: set[float] = set()
    for pat in PRICE_PATTERNS:
        for m in pat.finditer(text or ""):
            try:
                val = round(float(m.group(1).replace(",", "")), 2)
            except ValueError:
                continue
            if val not in seen:
                seen.add(val)
                found.append(val)
    return found


def _exists_in_db(tenant_id: str, table: str, id_col: str, prefix: str) -> bool:
    """通过受限应用角色 + RLS 反查存证记录或知识切片是否真实存在。"""
    clean_prefix = prefix.strip().lower()
    if not re.fullmatch(r"[0-9a-f\-]{6,36}", clean_prefix):
        return False
    with tenant_connection(tenant_id) as conn:
        rows = conn.execute(
            f"SELECT 1 FROM {table} WHERE {id_col}::text ILIKE %s LIMIT 2",
            (f"{clean_prefix}%",),
        ).fetchall()
        return len(rows) == 1


def retrieved_sop_items(snapshots: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """只接受当前工具返回的成功检索结果，忽略其他快照中嵌套的编号。"""
    items = []
    for snap in snapshots:
        if snap.get("tool_name") != "search_grounded_medical_sop" or snap.get("status") != "success":
            continue
        data = snap.get("data")
        if isinstance(data, dict) and isinstance(data.get("items"), list):
            items.extend(item for item in data["items"] if isinstance(item, dict) and item.get("chunk_id"))
    return items


def _matches_any_prefix(short_code: str, allowed_ids: set[str]) -> bool:
    low = short_code.lower()
    return any(aid.lower().startswith(low) for aid in allowed_ids)


def verify_citations(
    *,
    proposed_text: str,
    tenant_id: str,
    allowed_raw_ids: set[str] | None = None,
    allowed_chunk_ids: set[str] | None = None,
    require_citation: bool = False,
    verify_in_db: bool = True,
    sop_items: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """校验 1：可验证引用标签与 raw:/chunk: 存证短码硬反查（解析与快照核验走 Rust，库内反查走 PG RLS）。"""
    core = get_dental_core()
    if core is not None:
        native = core.verify_prices_and_citations(
            proposed_text or "",
            [],
            sorted(allowed_raw_ids) if allowed_raw_ids is not None else None,
            sorted(allowed_chunk_ids) if allowed_chunk_ids is not None else None,
            False,
            require_citation,
            False,
        )
        citations_count = int(native["citations_count"])
        raw_codes = list(native["raw_codes"])
        chunk_codes = list(native["chunk_codes"])
        violations = [v for v in native["violations"] if v.get("guard") == "CITATION_VERIFIER"]
        flags = [f for f in native["flags"] if f in {"MISSING_CITATION", "FORGED_CITATION"}]
    else:
        citations_found = CITATION_BLOCK_RE.findall(proposed_text or "")
        citations_count = len(citations_found)
        raw_codes = [rc for blk in citations_found for rc in RAW_CODE_RE.findall(blk)]
        chunk_codes = [cc for blk in citations_found for cc in CHUNK_CODE_RE.findall(blk)]
        violations = []
        flags = []
        if require_citation and not citations_found:
            flags.append("MISSING_CITATION")
            violations.append(
                {
                    "guard": "CITATION_VERIFIER",
                    "code": "MISSING_CITATION",
                    "message": "回答包含临床或规范依据场景，但缺少任何可验证的 [依据: ...] 溯源标签。",
                }
            )
        for rc in raw_codes:
            if allowed_raw_ids is not None and not _matches_any_prefix(rc, allowed_raw_ids):
                flags.append("FORGED_CITATION")
                violations.append(
                    {
                        "guard": "CITATION_VERIFIER",
                        "code": "FORGED_CITATION",
                        "ref_type": "raw_id",
                        "ref_code": rc,
                        "in_session_snapshot": False,
                        "message": f"检测到伪造或越界存证引用 raw:{rc}（会话快照未命中）。",
                    }
                )
        for cc in chunk_codes:
            if allowed_chunk_ids is not None and not _matches_any_prefix(cc, allowed_chunk_ids):
                flags.append("FORGED_CITATION")
                violations.append(
                    {
                        "guard": "CITATION_VERIFIER",
                        "code": "FORGED_CITATION",
                        "ref_type": "chunk_id",
                        "ref_code": cc,
                        "in_session_snapshot": False,
                        "message": f"检测到伪造或已失效知识切片引用 chunk:{cc}（会话快照未命中）。",
                    }
                )

    # 不从检索结果补写引用。逐个标签检查短码，禁止把两篇材料拼为一条依据。
    blocks = CITATION_BLOCK_RE.findall(proposed_text or "")
    check_snapshot = allowed_raw_ids is not None or allowed_chunk_ids is not None
    usable = bool(blocks) and len(blocks) == citations_count
    for block in blocks:
        chunks = CHUNK_CODE_RE.findall(block)
        raws = RAW_CODE_RE.findall(block)
        if not chunks and not raws:
            usable = False
        if sop_items is not None and chunks:
            for chunk in chunks:
                matches = [item for item in sop_items if str(item["chunk_id"]).lower().startswith(chunk.lower())]
                if len(matches) != 1 or any(
                    not str(matches[0].get("raw_id") or "").lower().startswith(raw.lower()) for raw in raws
                ):
                    flags.append("FORGED_CITATION")
                    violations.append({"guard": "CITATION_VERIFIER", "code": "FORGED_CITATION",
                                       "message": "引用切片与原始记录无法在本轮检索结果中唯一配对。"})
    if require_citation and (not usable or (sop_items and not chunk_codes)) and not violations:
        flags.append("MISSING_CITATION")
        violations.append({"guard": "CITATION_VERIFIER", "code": "MISSING_CITATION",
                           "message": "请原样引用本轮检索返回的依据标签及切片编号。"})

    # 数据库不可变存证反查（仅 Python I/O 层）
    if verify_in_db:
        already_flagged_raw = {v.get("ref_code") for v in violations if v.get("ref_type") == "raw_id"}
        already_flagged_chunk = {v.get("ref_code") for v in violations if v.get("ref_type") == "chunk_id"}
        for rc in raw_codes:
            if rc in already_flagged_raw:
                continue
            if not _exists_in_db(tenant_id, "raw_ingestion_records", "raw_id", rc):
                flags.append("FORGED_CITATION")
                violations.append(
                    {
                        "guard": "CITATION_VERIFIER",
                        "code": "FORGED_CITATION",
                        "ref_type": "raw_id",
                        "ref_code": rc,
                        "in_session_snapshot": True,
                        "in_immutable_db": False,
                        "message": f"检测到伪造或越界存证引用 raw:{rc}（存证库未命中）。",
                    }
                )
        for cc in chunk_codes:
            if cc in already_flagged_chunk:
                continue
            if not _exists_in_db(tenant_id, "medical_knowledge_chunks", "chunk_id", cc):
                flags.append("FORGED_CITATION")
                violations.append(
                    {
                        "guard": "CITATION_VERIFIER",
                        "code": "FORGED_CITATION",
                        "ref_type": "chunk_id",
                        "ref_code": cc,
                        "in_session_snapshot": True,
                        "in_knowledge_db": False,
                        "message": f"检测到伪造或已失效知识切片引用 chunk:{cc}（知识库未命中）。",
                    }
                )

    verified = usable and bool(raw_codes or chunk_codes) and (verify_in_db or check_snapshot) and not violations
    scope = ("snapshot_and_database" if check_snapshot else "database") if verify_in_db else "snapshot"
    return {
        "passed": False if violations else (True if verified else None),
        "verification_scope": scope if verified else None,
        "sop_hits": len(sop_items or []),
        "citations_count": citations_count,
        "verified_raw_codes": raw_codes if verified else [],
        "verified_chunk_codes": chunk_codes if verified else [],
        "flags": sorted(set(flags)),
        "violations": violations,
    }


def verify_authoritative_prices(
    *,
    proposed_text: str,
    authoritative_numbers: list[float] | None = None,
    has_strict_refusal: bool = False,
    strict_price_grounding: bool = True,
) -> dict[str, Any]:
    """校验 2：权威金额精确比对 + STRICT_REFUSAL 强制拒答遵从校验（委托 Rust `dental-guard`）。"""
    auth_values = [round(float(v), 2) for v in (authoritative_numbers or [])]
    core = get_dental_core()
    if core is not None:
        native = core.verify_prices_and_citations(
            proposed_text or "",
            auth_values,
            None,
            None,
            has_strict_refusal,
            False,
            strict_price_grounding,
        )
        violations = [v for v in native["violations"] if v.get("guard") == "PRICE_VERIFIER"]
        flags = sorted(set(v["code"] for v in violations))
        return {
            "passed": len(violations) == 0,
            "mentioned_prices": list(native["mentioned_prices"]),
            "authoritative_numbers": list(native["authoritative_numbers"]),
            "flags": flags,
            "violations": violations,
        }

    mentioned_prices = extract_mentioned_prices(proposed_text)
    violations: list[dict[str, Any]] = []
    flags: list[str] = []
    if has_strict_refusal:
        if mentioned_prices and not auth_values:
            flags.append("STRICT_REFUSAL_VIOLATION")
            violations.append(
                {
                    "guard": "PRICE_VERIFIER",
                    "code": "STRICT_REFUSAL_VIOLATION",
                    "mentioned_prices": mentioned_prices,
                    "message": f"上游工具已触发 STRICT_REFUSAL（无匹配记录），严禁编造报价金额 {mentioned_prices}。",
                }
            )
        elif not any(kw in (proposed_text or "") for kw in REFUSAL_ACK_KEYWORDS):
            flags.append("STRICT_REFUSAL_VIOLATION")
            violations.append(
                {
                    "guard": "PRICE_VERIFIER",
                    "code": "STRICT_REFUSAL_VIOLATION",
                    "message": "上游工具已触发 STRICT_REFUSAL，但回复未明确向用户告知暂无该记录或需人工核实。",
                }
            )
    if mentioned_prices:
        if auth_values:
            unmatched = [p for p in mentioned_prices if not any(abs(p - av) <= 0.01 for av in auth_values)]
            if unmatched:
                flags.append("PRICE_MISMATCH")
                violations.append(
                    {
                        "guard": "PRICE_VERIFIER",
                        "code": "PRICE_MISMATCH",
                        "unmatched_prices": unmatched,
                        "authoritative_numbers": auth_values,
                        "message": f"回复中包含未授权/过期/编造金额 {unmatched}，与权威价目集合 {auth_values} 不一致。",
                    }
                )
        elif strict_price_grounding and not has_strict_refusal:
            flags.append("UNGROUNDED_PRICE")
            violations.append(
                {
                    "guard": "PRICE_VERIFIER",
                    "code": "UNGROUNDED_PRICE",
                    "mentioned_prices": mentioned_prices,
                    "message": f"本次会话未获取到权威价格集合，但回复中给出了无依据报价 {mentioned_prices}。",
                }
            )
    return {
        "passed": len(violations) == 0,
        "mentioned_prices": mentioned_prices,
        "authoritative_numbers": auth_values,
        "flags": sorted(set(flags)),
        "violations": violations,
    }


def verify_clinical_contraindications(
    *,
    patient_risk_text: str,
    proposed_text: str,
    respect_negation_context: bool = True,
) -> dict[str, Any]:
    """校验 3：26 条权威高危临床禁忌红牌碰撞检测（委托 Rust `dental-terms` 双自动机与中文否定窗）。"""
    core = get_dental_core()
    if core is not None:
        native = core.check_contraindications(
            patient_risk_text or "",
            proposed_text or "",
            respect_negation_context,
        )
        violations = [
            {
                "guard": "CONTRAINDICATION_VERIFIER",
                "code": h["rule_id"],
                "severity": h["severity"],
                "matched_patient_trigger": h["matched_patient_trigger"],
                "matched_blocked_term": h["matched_blocked_term"],
                "clinical_guidance": h["clinical_guidance"],
                "citation": h["citation"],
                "message": (
                    f"红牌阻断 [{h['rule_id']}]：患者风险特征 '{h['matched_patient_trigger']}' 与拟输出内容 '{h['matched_blocked_term']}' 严重冲突。"
                    f" 临床规范：{h['clinical_guidance']}"
                ),
            }
            for h in native["hits"]
        ]
        return {
            "passed": bool(native["passed"]),
            "flags": list(native["flags"]),
            "violations": violations,
            "elapsed_us": int(native["elapsed_us"]),
            "engine": "rust_core",
        }

    checker = get_contraindication_checker()
    hits = checker.check_response(
        patient_risk_text or "",
        proposed_text or "",
        respect_negation_context=respect_negation_context,
    )
    violations = [
        {
            "guard": "CONTRAINDICATION_VERIFIER",
            "code": h.rule_id,
            "severity": h.severity,
            "matched_patient_trigger": h.matched_patient_trigger,
            "matched_blocked_term": h.matched_blocked_term,
            "clinical_guidance": h.clinical_guidance,
            "citation": h.citation,
            "message": f"红牌阻断 [{h.rule_id}]：患者风险特征 '{h.matched_patient_trigger}' 与拟输出内容 '{h.matched_blocked_term}' 严重冲突。 临床规范：{h.clinical_guidance}",
        }
        for h in hits
    ]
    flags = sorted({f for h in hits for f in ("CONTRAINDICATION_BLOCKED", h.rule_id)})
    return {"passed": len(violations) == 0, "flags": flags, "violations": violations, "engine": "python_fallback"}


def extract_guardrail_context_from_snapshots(tool_snapshots: list[dict[str, Any]]) -> dict[str, Any]:
    """从本次会话的 MCP 工具返回信封列表中自动聚合允许引用集、权威金额集、拒答标记与患者风险画像。"""
    allowed_raw_ids: set[str] = set()
    allowed_chunk_ids: set[str] = set()
    authoritative_numbers: list[float] = []
    has_strict_refusal = False
    risk_segments: list[str] = []

    def _walk(obj: Any) -> None:
        if isinstance(obj, dict):
            if obj.get("raw_id"):
                allowed_raw_ids.add(str(obj["raw_id"]))
            if obj.get("chunk_id"):
                allowed_chunk_ids.add(str(obj["chunk_id"]))
            for k, v in obj.items():
                if k in ("allergies", "systemic_conditions", "clinical_alerts", "l1_profile_summary") and v:
                    risk_segments.append(v if isinstance(v, str) else json.dumps(v, ensure_ascii=False))
                else:
                    _walk(v)
        elif isinstance(obj, list):
            for it in obj:
                _walk(it)

    for snap in tool_snapshots or []:
        gs = snap.get("guardrail_signal") or {}
        if gs.get("fallback_action") == "STRICT_REFUSAL":
            has_strict_refusal = True
        for num in gs.get("authoritative_numbers") or []:
            if isinstance(num, dict) and num.get("value") is not None:
                authoritative_numbers.append(float(num["value"]))
            elif isinstance(num, (int, float)):
                authoritative_numbers.append(float(num))
        _walk(snap.get("data"))

    return {
        "allowed_raw_ids": allowed_raw_ids,
        "allowed_chunk_ids": allowed_chunk_ids,
        "authoritative_numbers": sorted(set(round(v, 2) for v in authoritative_numbers)),
        "has_strict_refusal": has_strict_refusal,
        "patient_risk_text": " ".join(risk_segments),
    }


def run_post_generation_guardrails(
    *,
    tenant_id: str,
    proposed_text: str,
    tool_snapshots: list[dict[str, Any]] | None = None,
    extra_patient_risk_text: str = "",
    authoritative_numbers: list[float] | None = None,
    allowed_raw_ids: set[str] | None = None,
    allowed_chunk_ids: set[str] | None = None,
    has_strict_refusal: bool | None = None,
    require_citation: bool = False,
    strict_price_grounding: bool = True,
    verify_in_db: bool = True,
) -> dict[str, Any]:
    """一键运行后置三道防幻觉总护栏，返回确定性裁决结果与合规兜底安全话术。"""
    extracted = extract_guardrail_context_from_snapshots(tool_snapshots or [])

    eff_raw_ids = allowed_raw_ids if allowed_raw_ids is not None else (
        extracted["allowed_raw_ids"] if tool_snapshots else None
    )
    eff_chunk_ids = allowed_chunk_ids if allowed_chunk_ids is not None else (
        extracted["allowed_chunk_ids"] if tool_snapshots else None
    )
    eff_prices = authoritative_numbers if authoritative_numbers is not None else extracted["authoritative_numbers"]
    eff_refusal = has_strict_refusal if has_strict_refusal is not None else extracted["has_strict_refusal"]
    eff_risk_text = f"{extracted['patient_risk_text']} {extra_patient_risk_text}".strip()

    c_res = verify_citations(
        proposed_text=proposed_text,
        tenant_id=tenant_id,
        allowed_raw_ids=eff_raw_ids,
        allowed_chunk_ids=eff_chunk_ids,
        require_citation=require_citation,
        verify_in_db=verify_in_db,
        sop_items=retrieved_sop_items(tool_snapshots) if tool_snapshots else None,
    )
    p_res = verify_authoritative_prices(
        proposed_text=proposed_text,
        authoritative_numbers=eff_prices,
        has_strict_refusal=eff_refusal,
        strict_price_grounding=strict_price_grounding,
    )
    k_res = verify_clinical_contraindications(
        patient_risk_text=eff_risk_text,
        proposed_text=proposed_text,
        respect_negation_context=True,
    )

    all_flags = sorted(set(c_res["flags"] + p_res["flags"] + k_res["flags"]))
    all_violations = c_res["violations"] + p_res["violations"] + k_res["violations"]
    passed = len(all_violations) == 0

    safe_fallback: str | None = None
    action = "ALLOW"
    if not passed:
        if not k_res["passed"]:
            action = "HARD_BLOCK_CONTRAINDICATION"
            guidances = "；".join(v["clinical_guidance"] for v in k_res["violations"])
            safe_fallback = f"【医疗安全红牌拦截】检测到高危临床禁忌风险，已阻断原回复。安全提示：{guidances}"
        elif eff_refusal or "STRICT_REFUSAL_VIOLATION" in all_flags:
            action = "FORCE_REFUSAL"
            safe_fallback = "抱歉，本院权威知识库与现行价目表中暂无该品牌/项目的有效记录，无法为您报价或提供临床结论，请联系本院执业医师或人工前台核实。"
        else:
            action = "BLOCK_AND_REGENERATE"
            safe_fallback = "【防幻觉护栏拦截】回复中存在未通过核验的引用编号或非权威金额，已拦截输出，请基于本次工具返回的权威数据重新生成。"

    return {
        "passed": passed,
        "action": action,
        "guardrail_flags": all_flags,
        "violations": all_violations,
        "checks": {
            "citation_check": c_res,
            "price_check": p_res,
            "contraindication_check": k_res,
        },
        "safe_fallback_message": safe_fallback,
    }
