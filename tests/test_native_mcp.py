"""两端共用的检索与清洗链路。无需外部模型或业务写入。"""

from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from dental_hub.mcp_server import app as server
from dental_hub.mcp_server import gateway
from dental_hub.mcp_server.mcp_protocol import MCP_STATELESS_VERSION as VERSION
from dental_hub.mcp_server.schemas import OperatorContext
from dental_hub.pipelines.agentic_cleaner import GoldenOntologyIndex


def test_native_dictionary_matches_python():
    pytest.importorskip("dental_core")
    reference, native = GoldenOntologyIndex("python"), GoldenOntologyIndex("rust", isolated_core=True)
    texts = {"", "🦷 左下6 根管治疗 根管治疗", "牙髓炎、根管治疗，K04.0", "  \n  ", "İΣa"}
    for system, table in reference.groups.items():
        for code, record in table.items():
            for text in [code, record["display_name_zh"], *record.get("aliases", [])]:
                assert reference._rank(text, table, 16) == native._rank(text, native.groups[system], 16)
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert list(pool.map(native.build_grounding_prompt, texts)) == list(map(reference.build_grounding_prompt, texts))
    assert native.lookup("🦷")["matches"] == []


def test_automatic_python_fallback():
    matcher = GoldenOntologyIndex("python")
    matcher._mode = "auto"
    matcher._core = Mock(
        lookup_terms=Mock(side_effect=RuntimeError()),
        rank_system=Mock(side_effect=RuntimeError()),
    )
    result = matcher.lookup("根管治疗")
    assert result["engine"] == "python"
    assert result["matches"][0]["code"] == "PROC_ROOT_CANAL"
    # 单次异常降级绝不破坏全局/实例原生内核引用（消除旧 self._native.clear() 永久降级竞态）
    assert matcher._core is not None


@pytest.fixture
def http(monkeypatch):
    principal = SimpleNamespace(allowed_tools=frozenset({"search_grounded_medical_sop"}))
    ctx = OperatorContext(operator_id="QA", operator_role="FRONT_DESK")
    monkeypatch.setattr(server, "resolve_verified_context", lambda **kw: (ctx, principal))
    monkeypatch.setattr(gateway, "_write_audit_trace", lambda **kw: None)
    return TestClient(server.app)


def rpc(client, method, *, name=None, params=None, version=VERSION, **headers):
    body = {"_meta": {"io.modelcontextprotocol/protocolVersion": version,
                      "io.modelcontextprotocol/clientCapabilities": {}}, **(params or {})}
    h = {"MCP-Protocol-Version": version, "Mcp-Method": method}
    if name:
        body["name"] = h["Mcp-Name"] = name
    return client.post("/mcp", json={"jsonrpc":"2.0", "id":17, "method":method, "params":body},
                       headers={**h, **headers})


def test_mcp_discovery_and_application_scope(http):
    info = rpc(http, "server/discover").json()["result"]
    assert info["resultType"] == "complete"
    assert VERSION in info["supportedVersions"]
    assert [t["name"] for t in rpc(http, "tools/list").json()["result"]["tools"]] == ["search_grounded_medical_sop"]
    response = rpc(http, "tools/list", version="2099-01-01")
    assert response.status_code == 400 and response.json()["error"]["code"] == -32022
    assert rpc(http, "tools/list", Origin="https://other.invalid").status_code == 403
    denied_single = rpc(http, "tools/call", name="get_patient_memory_bundle", params={"arguments": {}})
    assert denied_single.status_code == 200 and denied_single.json()["error"]["code"] == -32602
    batch_rejected = http.post("/mcp", json=[{"jsonrpc": "2.0", "id": 1, "method": "ping", "params": {}}])
    assert batch_rejected.status_code == 400 and batch_rejected.json()["error"]["code"] == -32600


def test_mcp_tool_and_no_unverified_hints(http, monkeypatch):
    name = "search_grounded_medical_sop"
    params = {"arguments":{"query":"根管治疗", "include_terms":True}}
    blocked = rpc(http, "tools/call", name=name, params=params, **{"Mcp-Name":"other"})
    assert blocked.status_code == 400 and blocked.json()["error"]["code"] == -32020
    for action in ("NONE", "STRICT_REFUSAL"):
        result = {"items":[], "guardrail_signal":{"fallback_action":action, "max_relevance_score":0.5}}
        monkeypatch.setattr(gateway, "hybrid_search_knowledge", lambda **kwargs: result)
        reply = rpc(http, "tools/call", name=name, params=params).json()
        terms = reply["result"]["structuredContent"]["data"]["terminology"]
        assert reply["id"] == 17
        assert bool(terms["matches"]) == (action == "NONE")
