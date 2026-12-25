"""复核知识检索页使用的阈值、证据片段和术语范围。"""

import pytest

from dental_hub.config import get_settings
from dental_hub.knowledge import hybrid_search
from dental_hub.knowledge.terminology import (
    GoldenOntologyIndex,
    sync_pg_dictionaries_to_core,
)
from dental_hub.mcp_server.gateway import get_gateway
from dental_hub.mcp_server.schemas import OperatorContext


@pytest.fixture(scope="module")
def loaded_terms():
    sync_pg_dictionaries_to_core()


@pytest.fixture
def offline(monkeypatch, loaded_terms):
    def unavailable(_):
        raise TimeoutError

    monkeypatch.setattr(
        hybrid_search.get_embedding_service(), "embed_query", unavailable
    )


def search(query, **options):
    return hybrid_search.hybrid_search_knowledge(
        tenant_id=get_settings().default_tenant_id,
        query=query,
        top_k=8,
        min_score_threshold=0.28,
        **options,
    )


CASES = [
    ("根管治疗", "根管治疗核心流程", "PROC_ROOT_CANAL"),
    ("杀牙神经", "根管治疗核心流程", "PROC_ROOT_CANAL"),
    ("洗牙", "洁牙与龈下刮治", "PROC_PREV_PROPHYLAXIS"),
    ("超声波洁治", "超声波洁治", "PROC_PREV_PROPHYLAXIS"),
    ("左下第一磨牙", None, "36"),
    ("青霉素过敏", "青霉素", "ALG_PENICILLIN"),
    ("拔牙后护理", "常规止血与护理", "PROC_EXTRACTION"),
    ("火星纳米量子种植牙", None, None),
]


def check_retrieval(result, query, heading, code):
    terms = result["terminology"]
    items = result["items"]
    if heading is None:
        assert result["guardrail_signal"]["fallback_action"] == "STRICT_REFUSAL"
        assert items == [] and terms["matches"] == []
        if code:
            assert terms["anatomy"] == [{"system": "FDI", "code": code, "label": query}]
        else:
            assert not terms.get("anatomy")
        return
    assert items and heading in items[0]["section_heading"]
    assert items[0]["raw_id"] and items[0]["citation"]
    assert code in {m["code"] for m in terms["matches"]}
    if code == "ALG_PENICILLIN":
        assert items[0]["metadata"]["rule_id"] == "CONTRA_PENICILLIN_ALLERGY"
        assert {m["system"] for m in terms["matches"]} == {
            "ALLERGEN_RISK",
            "CONTRA_RULE",
        }


@pytest.mark.parametrize(("query", "heading", "code"), CASES)
def test_search_without_embeddings(offline, query, heading, code):
    result = search(query)
    assert result["terminology"]["vector_candidates"] == 0
    check_retrieval(result, query, heading, code)


@pytest.mark.live
@pytest.mark.parametrize(("query", "heading", "code"), CASES)
def test_live_search(query, heading, code, request, loaded_terms):
    ctx = OperatorContext(
        operator_id="QA_SOP",
        operator_role="DOCTOR",
        transport="internal_mcp",
        tenant_id=get_settings().default_tenant_id,
    )
    reply = get_gateway().call_tool(
        ctx=ctx,
        tool_name="search_grounded_medical_sop",
        params={
            "query": query,
            "top_k": 8,
            "min_score_threshold": 0.28,
            "include_terms": True,
        },
    )
    result = {**reply["data"], "guardrail_signal": reply["guardrail_signal"]}
    terms = result["terminology"]
    request.node.user_properties.extend(
        [
            ("query", query),
            ("trace_id", reply["trace_id"]),
            ("engine", terms["engine"]),
            ("vector_candidates", terms["vector_candidates"]),
            ("keyword_candidates", terms["keyword_candidates"]),
            ("lookup_us", terms.get("elapsed_us")),
            ("outcome", reply["guardrail_signal"]["fallback_action"]),
            ("top_chunk", result["items"][0]["chunk_id"] if result["items"] else ""),
            (
                "codes",
                ",".join(m["code"] for m in (terms.get("anatomy") or terms["matches"])),
            ),
        ]
    )
    assert terms["vector_candidates"] > 0
    check_retrieval(result, query, heading, code)
    assert "EMBEDDING_DEGRADED_KEYWORD_ONLY" not in result["guardrail_signal"]["flags"]


@pytest.mark.parametrize("query", ["抽神经", "抽牙神经", "请问杀牙神经怎么处理"])
def test_endodontic_aliases(offline, query):
    check_retrieval(search(query), query, "根管治疗核心流程", "PROC_ROOT_CANAL")


def test_scope_is_specific_to_the_question(offline):
    assert search("右上第一磨牙")["terminology"]["anatomy"][0]["code"] == "16"
    mixed = search("左下第一磨牙根管治疗")
    assert {m["code"] for m in mixed["terminology"]["matches"]} >= {
        "36",
        "PROC_ROOT_CANAL",
    }
    assert "根管治疗" in mixed["items"][0]["doc_title"]
    for query in ("36岁拔牙后护理", "阿莫西林说明书", "拔牙后24小时"):
        result = search(query)
        assert not result["terminology"].get("anatomy")
        assert all(
            m["system"] in {"DENTAL_PROC", "CLINICAL_SIGN", "ICD-10"}
            for m in result["terminology"]["matches"]
        )


@pytest.mark.parametrize("engine", ["python", "rust"])
def test_universal_tooth_number_does_not_match_shorter_prefix(engine):
    index = GoldenOntologyIndex(engine, isolated_core=True)
    result, topic = hybrid_search._search_intent(index, "#19", risk_filter=False)
    assert result["anatomy"][0]["code"] == "36"
    assert topic == ""
