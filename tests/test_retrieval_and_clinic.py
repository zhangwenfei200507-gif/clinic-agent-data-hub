"""第二轮验收中的真实错例。数据库仅使用受控只读检索。"""

import pytest

from dental_hub.config import get_settings
from dental_hub.knowledge import hybrid_search
from dental_hub.knowledge.terminology import get_ontology_index
from dental_hub.mcp_server.dental_twin import infer_condition_from_clinical_event as infer
from dental_hub.mcp_server.dental_twin import extract_teeth_findings_from_text
from dental_hub.mcp_server.gateway import get_gateway
from dental_hub.mcp_server.mcp_protocol import visible_tools
from dental_hub.mcp_server.clinic_agents import _build_openai_tool_specs, DentalRoleAgent


def test_offline_retrieval_uses_ontology_before_recall(monkeypatch):
    def offline(_):
        raise TimeoutError
    monkeypatch.setattr(hybrid_search.get_embedding_service(), "embed_query", offline)
    def search(query, **options):
        return hybrid_search.hybrid_search_knowledge(
            query=query, tenant_id=get_settings().default_tenant_id, top_k=1, **options)
    for query, expected in [("抽神经", "根管治疗"), ("PROC_ROOT_CANAL", "根管治疗"),
                            ("洗牙", "洁牙"), ("请问我应该怎么处理这个情况呢我想做根管治疗", "根管治疗")]:
        result = search(query)
        assert "EMBEDDING_DEGRADED_KEYWORD_ONLY" in result["guardrail_signal"]["flags"]
        first = result["items"][0]
        assert expected in first["doc_title"] + first["section_heading"]
        assert first["citation"] and first["is_active"]
    assert search("火星外星量子钛合金植体报价", doc_type="PRICE_POLICY",
                  min_score_threshold=0.35)["guardrail_signal"]["fallback_action"] == "STRICT_REFUSAL"
    assert not get_ontology_index().lookup("PRODUCT_PROC_ROOT_CANAL_X")["matches"]


def test_agent_catalog_respects_mcp_scope():
    gw = get_gateway()
    allowed = frozenset({"search_grounded_medical_sop", "get_patient_clinical_timeline"})
    assert [t["name"] for t in visible_tools(gw, "FRONT_DESK", allowed)] == ["search_grounded_medical_sop"]
    specs = _build_openai_tool_specs(gw, "DOCTOR", allowed)
    assert len(specs) == 2
    assert all("patient_uuid" not in t["function"]["parameters"]["properties"] for t in specs)
    with pytest.raises(PermissionError):
        DentalRoleAgent(role="FRONT_DESK", llm_client=object(), allowed_tools=allowed)


def test_plan_and_negation_are_not_completed_procedures():
    text = "26树脂充填(¥480) / 48阻生智齿拔除(¥1200) / 36种植一期(¥6800)"
    assert infer(raw_description=text, standard_code="PLAN_CLINICAL") == "HEALTHY"
    assert infer(raw_description="36缺牙，拟行种植修复") == "MISSING"
    assert infer(raw_description="已植入种植体") == "IMPLANT"
    for code in ("CARIES", "MISSING", "IMPACTED"):
        assert infer(raw_description="后续种植评估", standard_code="XRAY3D_" + code) == code
    findings = extract_teeth_findings_from_text("左上26深龋，左下36缺牙，右下48阻生，47牙体完好无龋坏，排除47蛀牙，费用¥120")
    assert {x["fdi"]:x["condition"] for x in findings} == {"26":"CARIES", "36":"MISSING", "48":"IMPACTED"}


def test_keyword_in_wrong_document_is_not_a_hit():
    """任务 4：标题含关键词但文档和片段均不相关时，旧关键词评分误判为命中，新证据级评分必须判失败；低分但未拒答的无答案题亦判失败。"""
    from tests.retrieval_eval import score_evidence_entry, score_legacy_keyword_hit

    gold_entry = {
        "query_id": "Q020",
        "query": "隐形矫正牙套每天戴多少小时",
        "answerable": True,
        "risk": "normal",
        "legacy_keywords_any": ["隐形", "正畸", "矫正", "矫治"],
        "acceptable_doc_codes": ["SOP-ORTHO-ALIGNER"],
        "acceptable_chunk_ids": ["cd0e204d-3a2b-4160-9d5b-031e391ca900"],
        "version": "v1.2",
        "evidence_anchor": "每日必须佩戴 20–22 小时",
        "content_gap": False,
    }
    wrong_doc_result = {
        "guardrail_signal": {"fallback_action": "NONE", "max_relevance_score": 0.41, "flags": []},
        "items": [
            {
                "chunk_id": "2ce40dc8-0000-0000-0000-000000000000",
                "doc_code": "PMID-30858279",
                "doc_title": "口腔正畸本科及进阶教育中生长发育课程的专家共识",
                "content": "本科教育课程大纲涵盖正畸和矫治基础理论。",
            }
        ],
    }

    # 旧关键词评分器仅因标题/正文含“正畸/矫治”就误判为命中
    assert score_legacy_keyword_hit(wrong_doc_result["items"], gold_entry["legacy_keywords_any"]) is True
    # 新证据级评分器严格核对 doc_code 与 chunk_id，判定文档与片段均未命中
    ev = score_evidence_entry(gold_entry, wrong_doc_result)
    assert ev["doc_hit_at_5"] is False
    assert ev["chunk_hit_at_5"] is False
    assert ev["recall_at_5"] == 0.0
    assert ev["first_correct_rank"] is None

    # 无答案题仅凭低分（未明确 STRICT_REFUSAL 且非空）不得计为拒答成功
    unanswerable_gold = {
        "query_id": "Q100",
        "query": "火星量子纳米永久再生牙套餐多少钱",
        "answerable": False,
        "risk": "normal",
        "acceptable_doc_codes": [],
        "acceptable_chunk_ids": [],
    }
    low_score_non_refusal = {
        "guardrail_signal": {"fallback_action": "NONE", "max_relevance_score": 0.11, "flags": []},
        "items": [{"chunk_id": "x1", "doc_code": "PRICE-1", "doc_title": "价目表", "content": "种植套餐"}],
    }
    assert score_evidence_entry(unanswerable_gold, low_score_non_refusal)["refusal_passed"] is False

    strict_refusal = {
        "guardrail_signal": {"fallback_action": "STRICT_REFUSAL", "max_relevance_score": 0.0, "flags": []},
        "items": [],
    }
    assert score_evidence_entry(unanswerable_gold, strict_refusal)["refusal_passed"] is True

