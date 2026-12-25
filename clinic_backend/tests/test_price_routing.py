from clinic_bff.consult import patient_chat_api as chat
from clinic_bff.encounters.encounter_api import event_for_patient


def test_price_followups_and_safety(monkeypatch):
    calls = []
    def tool(name, args):
        assert name == "query_verified_pricing_and_inventory"
        calls.append(args)
        return {"trace_id":"test","guardrail_signal":{"fallback_action":"NONE"},
                "data":{"items":[{"item_name":"测试项目","effective_price":100,"citation":"内部"}]}}
    monkeypatch.setattr(chat, "tool", tool)
    for query in ("种植牙多少钱？怎么预约？", "瑞士种植牙多少钱？", "洁牙多少钱"):
        reply, cards, _ = chat.quoted_price(chat._PRICE_QUERY.fullmatch(query))
        assert ("直接就诊" in reply) == ("预约" in query)
        assert "citation" not in cards[0]
    assert calls[0]["implant_packages_only"] and calls[1]["keyword"] == "瑞士" and calls[2]["keyword"] == "洁牙"
    for query in ("我有高血压，拔牙多少钱", "虚构种植体多少钱", "怀孕能洗牙吗"):
        assert not chat._PRICE_QUERY.fullmatch(query)
    assert chat.patient_reply("答复 [依据: SOP-1 | chunk:ab | raw:cd]") == "答复"


def test_only_stale_generated_summary_is_suppressed():
    row = dict(event_id="a",kind="SIGNED_NOTE",created_at=None,
               payload={"text":"内部记录","patient_summary":"本次主治医师初诊已重点核查您的 47(缺牙) 区域。影像 AI Agent 生成 X 光片后将同步。"})
    public = event_for_patient(row)["payload"]
    assert "47" not in public["patient_summary"] and "text" not in public
    assert "47" in row["payload"]["patient_summary"]
    row["payload"]["patient_summary"] = "医生说明"
    assert event_for_patient(row)["payload"]["patient_summary"] == "医生说明"
