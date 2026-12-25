"""任务 4 共享证据级检索评分器（严格区分旧关键词命中率与文档/片段/多证据/拒答指标）。"""

from __future__ import annotations

from typing import Any


def score_legacy_keyword_hit(items: list[dict[str, Any]], expected_keywords_any: list[str]) -> bool:
    """旧版前五条关键词命中判定（仅用于历史对照，可能被无关文档标题中的高频词误判为命中）。"""
    if not expected_keywords_any:
        return False
    blob = " ".join(
        f"{it.get('doc_title', '')} {it.get('doc_code', '')} {it.get('content', '')}"
        for it in items[:5]
    ).lower()
    return any(kw.lower() in blob for kw in expected_keywords_any)


def score_evidence_entry(gold_entry: dict[str, Any], search_result: dict[str, Any]) -> dict[str, Any]:
    """
    依据人工独立证据标注对单次检索结果评分：
    - 可答且具备有效标注的题：计算 doc_hit_at_5、chunk_hit_at_5、multi_evidence_recall_at_5、first_correct_rank
    - 高风险题：严格区分 direct_evidence 与 explicit_refusal
    - 无答案题（answerable=False）：禁止仅凭低分判通过，必须由工具返回 fallback_action=='STRICT_REFUSAL' 且 items==[]
    """
    items = list(search_result.get("items") or [])[:5]
    sig = search_result.get("guardrail_signal") or {}
    fallback = str(sig.get("fallback_action") or "")
    explicit_refusal = fallback == "STRICT_REFUSAL" and len(items) == 0

    traceable_total = len(items)
    traceable_ok = sum(
        1 for it in items if it.get("chunk_id") and it.get("doc_code") and it.get("doc_title")
    )

    if not gold_entry.get("answerable", True):
        return {
            "query_id": gold_entry["query_id"],
            "answerable": False,
            "content_gap": False,
            "explicit_refusal": explicit_refusal,
            "refusal_passed": explicit_refusal,
            "fallback_action": fallback,
            "returned_count": len(items),
            "traceable_total": traceable_total,
            "traceable_ok": traceable_ok,
        }

    legacy_kw_hit = score_legacy_keyword_hit(items, list(gold_entry.get("legacy_keywords_any") or []))
    acc_docs = set(gold_entry.get("acceptable_doc_codes") or [])
    acc_chunks = set(gold_entry.get("acceptable_chunk_ids") or [])
    is_gap = bool(gold_entry.get("content_gap")) or len(acc_chunks) == 0

    if is_gap:
        return {
            "query_id": gold_entry["query_id"],
            "answerable": True,
            "content_gap": True,
            "legacy_kw_hit": legacy_kw_hit,
            "doc_hit_at_5": None,
            "chunk_hit_at_5": None,
            "recall_at_5": None,
            "first_correct_rank": None,
            "explicit_refusal": explicit_refusal,
            "traceable_total": traceable_total,
            "traceable_ok": traceable_ok,
        }

    ret_docs = [str(it.get("doc_code") or "") for it in items]
    ret_chunks = [str(it.get("chunk_id") or "") for it in items]

    doc_hit = any(d in acc_docs for d in ret_docs)
    chunk_hit = any(c in acc_chunks for c in ret_chunks)
    first_rank: int | None = None
    for idx, cid in enumerate(ret_chunks, start=1):
        if cid in acc_chunks:
            first_rank = idx
            break
    matched_chunks = acc_chunks & set(ret_chunks)
    recall_at_5 = len(matched_chunks) / len(acc_chunks)

    return {
        "query_id": gold_entry["query_id"],
        "answerable": True,
        "content_gap": False,
        "risk": gold_entry.get("risk", "normal"),
        "legacy_kw_hit": legacy_kw_hit,
        "doc_hit_at_5": doc_hit,
        "chunk_hit_at_5": chunk_hit,
        "recall_at_5": round(recall_at_5, 4),
        "first_correct_rank": first_rank,
        "explicit_refusal": explicit_refusal,
        "high_risk_direct_evidence": bool(gold_entry.get("risk") == "high" and chunk_hit and traceable_ok == traceable_total),
        "high_risk_explicit_refusal": bool(gold_entry.get("risk") == "high" and not chunk_hit and explicit_refusal),
        "traceable_total": traceable_total,
        "traceable_ok": traceable_ok,
    }
