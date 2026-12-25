"""任务 4：严格执行 MCP 2026-07-28 契约（彻底移除旧协议、数组批处理与 -32029）验收测试。"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from dental_hub.config import PROJECT_ROOT, get_settings
from dental_hub.mcp_server import app as server
from dental_hub.mcp_server import gateway, mcp_protocol
from dental_hub.mcp_server.auth_and_quota import get_auth_registry
from dental_hub.mcp_server.mcp_contract import (
    MCP_ERROR_CODES,
    MCP_META_PREFIX,
    MCP_PROTOCOL_VERSION,
    MCP_SUPPORTED_VERSIONS,
)
from dental_hub.mcp_server.schemas import OperatorContext


def _modern_body(method: str, rid="req-1", *, version=MCP_PROTOCOL_VERSION, extra_params=None, caps=None):
    meta = {f"{MCP_META_PREFIX}protocolVersion": version}
    if caps is not None:
        meta[f"{MCP_META_PREFIX}clientCapabilities"] = caps
    else:
        meta[f"{MCP_META_PREFIX}clientCapabilities"] = {}
    return {
        "jsonrpc": "2.0",
        "id": rid,
        "method": method,
        "params": {**(extra_params or {}), "_meta": meta},
    }


def _modern_headers(method: str, *, version=MCP_PROTOCOL_VERSION, name: str | None = None, extra=None):
    hdrs = {
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": version,
        "Mcp-Method": method,
    }
    if name is not None:
        try:
            name.encode("ascii")
            hdrs["Mcp-Name"] = name
        except UnicodeEncodeError:
            hdrs["Mcp-Name"] = f"=?base64?{base64.b64encode(name.encode('utf-8')).decode('ascii')}?="
    if extra:
        hdrs.update(extra)
    return hdrs


def test_only_current_protocol_announced_and_legacy_constants_removed():
    """健康页、模块常量与 server/discover 只发布 2026-07-28，彻底移除 MCP_LEGACY_VERSION。"""
    assert not hasattr(mcp_protocol, "MCP_LEGACY_VERSION")
    assert list(mcp_protocol.SUPPORTED_VERSIONS) == [MCP_PROTOCOL_VERSION] == list(MCP_SUPPORTED_VERSIONS)

    client = TestClient(server.app)
    health = client.get("/health").json()
    assert health["mcp_protocol_version"] == MCP_PROTOCOL_VERSION
    assert health["mcp_supported_versions"] == [MCP_PROTOCOL_VERSION]


def test_task4_strict_protocol_matrix(monkeypatch):
    """严格对照任务 4 契约表：覆盖 discover、缺头/冲突 400/-32020、下线版本 400/-32022、initialize 404/-32601、数组/坏JSON 400、SSE 前置拒错。"""
    ctx = OperatorContext(operator_id="T4_QA", operator_role="ADMIN", agent_id="T4_CLIENT")
    principal = SimpleNamespace(allowed_tools=frozenset({"query_verified_pricing_and_inventory", "run_clinical_agent_turn"}))
    monkeypatch.setattr(server, "resolve_verified_context", lambda **kw: (ctx, principal))
    monkeypatch.setattr(gateway, "_write_audit_trace", lambda **kw: None)

    client = TestClient(server.app)

    # 1. 有效现代 server/discover -> 200，仅含当前版本
    r_disc = client.post("/mcp", json=_modern_body("server/discover", "d1"), headers=_modern_headers("server/discover"))
    assert r_disc.status_code == 200
    disc_res = r_disc.json()["result"]
    assert disc_res["supportedVersions"] == [MCP_PROTOCOL_VERSION]
    assert disc_res["resultType"] == "complete"
    assert "tools" in disc_res["capabilities"]

    # 2. 已认证但缺必填头或头体不一致 -> HTTP 400, -32020
    r_no_hdr = client.post("/mcp", json=_modern_body("tools/list", "nh1"))
    assert r_no_hdr.status_code == 400
    assert r_no_hdr.json()["error"]["code"] == MCP_ERROR_CODES["header_mismatch"]

    r_legacy_no_hdr = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": "old1", "method": "initialize", "params": {"protocolVersion": "2025-03-26", "capabilities": {}}},
    )
    assert r_legacy_no_hdr.status_code == 400
    assert r_legacy_no_hdr.json()["error"]["code"] == MCP_ERROR_CODES["header_mismatch"]
    assert MCP_PROTOCOL_VERSION in str(r_legacy_no_hdr.json()["error"].get("data"))

    r_mismatch = client.post(
        "/mcp",
        json=_modern_body("tools/list", "mm1", version=MCP_PROTOCOL_VERSION),
        headers=_modern_headers("tools/list", version="2025-03-26"),
    )
    assert r_mismatch.status_code == 400
    assert r_mismatch.json()["error"]["code"] == MCP_ERROR_CODES["header_mismatch"]

    # 3. 头体版本一致但版本已下线（2025-03-26 / 2099-01-01）-> HTTP 400, -32022，列出支持版本
    for dead_ver in ("2025-03-26", "2099-01-01"):
        r_old = client.post(
            "/mcp",
            json=_modern_body("tools/list", f"dead-{dead_ver}", version=dead_ver),
            headers=_modern_headers("tools/list", version=dead_ver),
        )
        assert r_old.status_code == 400
        err = r_old.json()["error"]
        assert err["code"] == MCP_ERROR_CODES["unsupported_protocol_version"]
        assert err["data"]["supported"] == [MCP_PROTOCOL_VERSION]

    # 4. 有效现代信封中 method=initialize 或其他未知方法 -> HTTP 404, -32601
    for bad_method in ("initialize", "notifications/initialized", "unknown/method"):
        r_bad = client.post(
            "/mcp",
            json=_modern_body(bad_method, f"bm-{bad_method}"),
            headers=_modern_headers(bad_method),
        )
        assert r_bad.status_code == 404, f"{bad_method} 应返回 404，实际 {r_bad.status_code}: {r_bad.text}"
        assert r_bad.json()["error"]["code"] == MCP_ERROR_CODES["method_not_found"]

    # 5. 数组批处理与损坏 JSON -> HTTP 400 拒绝
    r_batch = client.post(
        "/mcp",
        json=[_modern_body("ping", "b1")],
        headers=_modern_headers("ping"),
    )
    assert r_batch.status_code == 400
    assert r_batch.json()["error"]["code"] == MCP_ERROR_CODES["invalid_request"]

    r_broken = client.post(
        "/mcp",
        content=b"{not-valid-json",
        headers={"Content-Type": "application/json", **_modern_headers("ping")},
    )
    assert r_broken.status_code == 400
    assert r_broken.json()["error"]["code"] == MCP_ERROR_CODES["parse_error"]

    # 6. SSE 请求若协议头不匹配，必须先于 SSE 输出返回 HTTP 400（绝不被 HTTP 200 text/event-stream 包裹）
    r_sse_bad = client.post(
        "/mcp",
        json=_modern_body("tools/call", "sse-bad", extra_params={"name": "run_clinical_agent_turn", "arguments": {}}),
        headers={
            "Accept": "text/event-stream",
            "X-MCP-Stream": "1",
            "MCP-Protocol-Version": MCP_PROTOCOL_VERSION,
            "Mcp-Method": "tools/call",
            "Mcp-Name": "wrong_tool_name",
        },
    )
    assert r_sse_bad.status_code == 400
    assert "application/json" in r_sse_bad.headers["content-type"]
    assert r_sse_bad.json()["error"]["code"] == MCP_ERROR_CODES["header_mismatch"]

    # 7. 中文资源 URI Base64 编码 Mcp-Name 镜像被正确解码（不应误报 -32020）
    cn_uri = "dental-hub://knowledge/sops/种植牙术前评估"
    r_cn = client.post(
        "/mcp",
        json=_modern_body("resources/read", "cn-1", extra_params={"uri": cn_uri}),
        headers=_modern_headers("resources/read", name=cn_uri),
    )
    assert r_cn.json().get("error", {}).get("code") != MCP_ERROR_CODES["header_mismatch"]

    # 8. 现代通知 notifications/cancelled 返回 HTTP 202 且无普通响应体
    r_notif = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "method": "notifications/cancelled",
            "params": {
                "requestId": "req-x",
                "_meta": {
                    f"{MCP_META_PREFIX}protocolVersion": MCP_PROTOCOL_VERSION,
                    f"{MCP_META_PREFIX}clientCapabilities": {},
                },
            },
        },
        headers=_modern_headers("notifications/cancelled"),
    )
    assert r_notif.status_code == 202


def test_http_rate_limit_429_and_independent_stdio_client_roundtrip():
    """HTTP 三次独立调用触发 429 + Retry-After（无 -32029）；独立子进程 stdio 客户端完成 discover/tools/resources/prompts 及 10029 限额与数组拒绝。"""
    cfg = get_settings()
    registry = get_auth_registry()
    http_app_id = f"T4_HTTP_RL_{uuid4().hex[:8]}"
    stdio_app_id = f"T4_STDIO_{uuid4().hex[:8]}"
    http_acc = registry.register_app(
        app_id=http_app_id,
        app_name="任务4 HTTP 限流测试",
        tenant_id=cfg.default_tenant_id,
        branch_id=cfg.default_branch_id,
        allowed_roles=["FRONT_DESK"],
        rate_limit_per_minute=2,
    )
    stdio_acc = registry.register_app(
        app_id=stdio_app_id,
        app_name="任务4 stdio 独立客户端测试",
        tenant_id=cfg.default_tenant_id,
        branch_id=cfg.default_branch_id,
        allowed_roles=["ADMIN", "DOCTOR"],
        rate_limit_per_minute=5,
    )
    try:
        # A. HTTP 同一时间窗 3 次独立调用 -> 第 3 次 429 + Retry-After
        c = TestClient(server.app)
        hdrs = {"X-API-Key": http_acc["api_key"], **_modern_headers("ping")}
        r1 = c.post("/mcp", json=_modern_body("ping", "p1"), headers=hdrs)
        r2 = c.post("/mcp", json=_modern_body("ping", "p2"), headers=hdrs)
        r3 = c.post("/mcp", json=_modern_body("ping", "p3"), headers=hdrs)
        assert r1.status_code == 200
        assert r2.status_code == 200
        assert r3.status_code == 429
        assert "Retry-After" in r3.headers

        # B. 独立子进程 stdio 往返（discover + tools/list + resources/read + prompts/get + 拒数组 + 拒旧握手 + 第 6 条 10029）
        lines = [
            json.dumps(_modern_body("server/discover", "s1")),
            json.dumps(_modern_body("tools/list", "s2")),
            json.dumps(_modern_body("resources/read", "s3", extra_params={"uri": "dental-hub://gateway/health"})),
            json.dumps(_modern_body("prompts/get", "s4", extra_params={"name": "doctor_clinical_copilot", "arguments": {}})),
            json.dumps([_modern_body("ping", "s-batch")]),
            json.dumps(_modern_body("ping", "s6")),  # 第 6 条超限 -> 10029
        ]
        env = dict(os.environ, PYTHONPATH=str(PROJECT_ROOT / "src"), PYTHONUTF8="1", DENTAL_TERM_ENGINE="rust")
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "dental_hub.mcp_server.mcp_stdio",
                "--role",
                "ADMIN",
                "--operator-id",
                "STDIO_SUBPROC_01",
                "--api-key",
                stdio_acc["api_key"],
            ],
            input="\n".join(lines) + "\n",
            text=True,
            capture_output=True,
            env=env,
            cwd=str(PROJECT_ROOT),
            timeout=30,
        )
        assert proc.returncode == 0, f"stdio 退出码非 0: stderr={proc.stderr}"
        replies = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
        assert len(replies) == 6
        assert replies[0]["id"] == "s1" and replies[0]["result"]["supportedVersions"] == [MCP_PROTOCOL_VERSION]
        assert replies[1]["id"] == "s2" and len(replies[1]["result"]["tools"]) == 18
        assert replies[2]["id"] == "s3" and "contents" in replies[2]["result"]
        assert replies[3]["id"] == "s4" and "messages" in replies[3]["result"]
        assert replies[4]["error"]["code"] == MCP_ERROR_CODES["invalid_request"]
        assert replies[5]["error"]["code"] == MCP_ERROR_CODES["stdio_rate_limited"] == 10029
    finally:
        registry.delete_app(http_app_id)
        registry.delete_app(stdio_app_id)


# 独立于生成代码的 6 方法缓存预期（防止契约源遗漏导致生成代码与自测同时错通）
_INDEPENDENT_CACHEABLE_COMPLETE_METHODS = (
    "server/discover",
    "tools/list",
    "prompts/list",
    "resources/list",
    "resources/templates/list",
    "resources/read",
)
_INDEPENDENT_NON_CACHEABLE_METHODS = (
    "tools/call",
    "prompts/get",
    "ping",
)


@pytest.mark.parametrize(
    "method,extra_params,target_name,expect_cache",
    [
        ("server/discover", {}, None, True),
        ("tools/list", {}, None, True),
        ("prompts/list", {}, None, True),
        ("resources/list", {}, None, True),
        ("resources/templates/list", {}, None, True),
        ("resources/read", {"uri": "dental-hub://gateway/health"}, "dental-hub://gateway/health", True),
        (
            "tools/call",
            {"name": "query_verified_pricing_and_inventory", "arguments": {"keyword": "洗牙"}},
            "query_verified_pricing_and_inventory",
            False,
        ),
        (
            "prompts/get",
            {"name": "clinic_patient_triage", "arguments": {"patient_portal": "true"}},
            "clinic_patient_triage",
            False,
        ),
        ("ping", {}, None, False),
    ],
)
def test_complete_cache_hints(monkeypatch, method, extra_params, target_name, expect_cache):
    """任务 3.2：逐方法校验 complete 响应顶层缓存字段、层级、类型与取值，另校验失败响应与 input_required。"""
    from dental_hub.mcp_server import mcp_contract

    # 校验生成常量与独立预期严格一致
    assert hasattr(mcp_contract, "MCP_CACHEABLE_COMPLETE_METHODS"), "缺少生成常量 MCP_CACHEABLE_COMPLETE_METHODS"
    assert set(mcp_contract.MCP_CACHEABLE_COMPLETE_METHODS) == set(_INDEPENDENT_CACHEABLE_COMPLETE_METHODS)

    ctx = OperatorContext(operator_id="T3_CACHE_QA", operator_role="ADMIN", agent_id="T3_CACHE_CLIENT")
    principal = SimpleNamespace(allowed_tools=frozenset({"query_verified_pricing_and_inventory"}))
    monkeypatch.setattr(server, "resolve_verified_context", lambda **kw: (ctx, principal))
    monkeypatch.setattr(gateway, "_write_audit_trace", lambda **kw: None)

    client = TestClient(server.app)
    resp = client.post(
        "/mcp",
        json=_modern_body(method, f"cache-{method}", extra_params=extra_params),
        headers=_modern_headers(method, name=target_name),
    )
    assert resp.status_code == 200, f"{method} 应返回 200，实际 {resp.status_code}: {resp.text}"
    body = resp.json()
    assert "result" in body and "error" not in body
    result = body["result"]
    assert result["resultType"] == "complete"
    assert isinstance(result.get("_meta"), dict)
    assert f"{MCP_META_PREFIX}serverInfo" in result["_meta"]

    if expect_cache:
        assert "ttlMs" in result and "cacheScope" in result, f"{method} 顶层缺少 ttlMs / cacheScope: {result.keys()}"
        assert type(result["ttlMs"]) is int and result["ttlMs"] == 0
        assert result["cacheScope"] == "private"
    else:
        assert "ttlMs" not in result, f"非缓存方法 {method} 不得附带 ttlMs"
        assert "cacheScope" not in result, f"非缓存方法 {method} 不得附带 cacheScope"

    # 仅在首个参数组合额外验证：JSON-RPC error、input_required 与共享对象不可变性
    if method == "server/discover":
        assert hasattr(mcp_protocol, "finalize_result"), "缺少统一出口函数 finalize_result"

        # 失败响应不应附带缓存字段
        err_resp = client.post(
            "/mcp",
            json=_modern_body("resources/read", "err-res", extra_params={"uri": "dental-hub://unknown/nope"}),
            headers=_modern_headers("resources/read", name="dental-hub://unknown/nope"),
        )
        err_body = err_resp.json()
        assert "error" in err_body and "result" not in err_body
        assert "ttlMs" not in err_body and "cacheScope" not in err_body

        # input_required 必须保留原 resultType 且绝不附加缓存字段，且不污染入参 dict
        shared_in = {"resultType": "input_required", "tools": [], "_meta": {"custom": 1}}
        out_req = mcp_protocol.finalize_result("tools/list", shared_in)
        assert out_req is not shared_in
        assert out_req["resultType"] == "input_required"
        assert "ttlMs" not in out_req and "cacheScope" not in out_req
        assert out_req["_meta"]["custom"] == 1
        assert f"{MCP_META_PREFIX}serverInfo" in out_req["_meta"]
        assert f"{MCP_META_PREFIX}serverInfo" not in shared_in["_meta"]

        # 绝不依据 payload 里出现 tools/contents 猜方法（tools/call 即使含 tools 字段也不能补 ttlMs）
        out_non_cache = mcp_protocol.finalize_result("tools/call", {"tools": [], "contents": []})
        assert out_non_cache["resultType"] == "complete"
        assert "ttlMs" not in out_non_cache and "cacheScope" not in out_non_cache

