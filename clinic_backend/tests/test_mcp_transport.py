"""任务 2：统一 MCP 请求与回执校验契约测试（MockTransport + 真实回环 HTTP 双组验证）。"""

from __future__ import annotations

from contextlib import nullcontext
import http.server
import json
import socketserver
import threading

from fastapi import HTTPException
import httpx
import pytest

from clinic_bff import hub_client
from clinic_bff.auth import doctor_bridge
from clinic_bff.consult.patient_chat_api import upstream


def _make_tool_body(
    req_id,
    trace_id,
    tool_name="run_clinical_agent_turn",
    *,
    kind: str = "ok",
    reply_text: str = "合成回执",
):
    if kind == "wrong_id":
        req_id = "wrong-id"
    elif kind == "bool_id":
        req_id = True
    if kind == "wrong_trace":
        trace_id = "wrong-trace"
    if kind == "wrong_tool":
        tool_name = "other_tool"

    if kind == "error_object":
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32001, "message": "业务拒绝"}}
    if kind == "both_result_and_error":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {"resultType": "complete", "structuredContent": {"tool_name": tool_name, "trace_id": trace_id, "status": "success", "data": {"reply": reply_text}}},
            "error": {"code": -32603, "message": "同时出现"},
        }
    if kind == "neither_result_nor_error":
        return {"jsonrpc": "2.0", "id": req_id}

    result: dict = {
        "isError": False,
        "structuredContent": {
            "tool_name": tool_name,
            "trace_id": trace_id,
            "status": "success",
            "data": {"reply": reply_text, "trace_id": trace_id, "session_id": "sess_qa"},
        },
    }
    if kind == "unknown_result_type":
        result["resultType"] = "bad_unknown"
    elif kind == "input_required":
        result["resultType"] = "input_required"
    elif kind != "missing_result_type_defaults_complete":
        result["resultType"] = "complete"
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


@pytest.mark.parametrize(
    "kind,should_pass",
    [
        ("ok", True),
        ("missing_result_type_defaults_complete", True),
        ("wrong_id", False),
        ("bool_id", False),
        ("wrong_trace", False),
        ("wrong_tool", False),
        ("error_object", False),
        ("both_result_and_error", False),
        ("neither_result_nor_error", False),
        ("unknown_result_type", False),
        ("input_required", False),
        ("timeout", False),
    ],
)
def test_mcp_tool_json_strict_binding_and_no_replay(monkeypatch, kind, should_pass):
    """普通 JSON 工具调用：验证全部异常维度，且绝不自动重放。"""
    calls: list[str] = []

    def handle(req: httpx.Request):
        body = json.loads(req.content)
        calls.append(body["id"])
        assert req.url.path == "/mcp"
        assert req.headers["Mcp-Method"] == body["method"] == "tools/call"
        assert req.headers["Mcp-Name"] == body["params"]["name"] == "register_new_patient_intake"
        assert body["params"]["_meta"]["io.modelcontextprotocol/protocolVersion"] == req.headers["MCP-Protocol-Version"]
        if kind == "timeout":
            raise httpx.ReadTimeout("超时")
        resp_body = _make_tool_body(
            body["id"],
            req.headers["X-Trace-Id"],
            tool_name="register_new_patient_intake",
            kind=kind,
        )
        return httpx.Response(200, json=resp_body)

    with httpx.Client(transport=httpx.MockTransport(handle), base_url="http://testserver") as client:
        monkeypatch.setattr(hub_client, "hub", lambda: nullcontext(client))
        if should_pass:
            res = hub_client.tool("register_new_patient_intake", {})
            assert res["status"] == "success"
        else:
            with pytest.raises(HTTPException) as err:
                hub_client.tool("register_new_patient_intake", {})
            assert err.value.status_code in (409, 503)
    assert len(calls) == 1


@pytest.mark.parametrize("wire_mode", ["stream_json_fallback", "stream_sse"])
@pytest.mark.parametrize(
    "kind,should_pass",
    [
        ("ok", True),
        ("missing_result_type_defaults_complete", True),
        ("wrong_id", False),
        ("bool_id", False),
        ("wrong_trace", False),
        ("wrong_tool", False),
        ("error_object", False),
        ("both_result_and_error", False),
        ("neither_result_nor_error", False),
        ("unknown_result_type", False),
        ("input_required", False),
    ],
)
def test_mcp_stream_json_and_sse_binding(monkeypatch, wire_mode, kind, should_pass):
    """M0 关键探针参数化：流式请求收到普通 JSON 或 SSE 时采用完全一致的严格回执校验。"""
    def handle(req: httpx.Request):
        body = json.loads(req.content)
        resp_body = _make_tool_body(
            body["id"],
            req.headers["X-Trace-Id"],
            tool_name="run_clinical_agent_turn",
            kind=kind,
        )
        if wire_mode == "stream_json_fallback":
            return httpx.Response(200, json=resp_body)
        req_token = body["params"]["_meta"]["progressToken"]
        sse_text = (
            f'event: message\ndata: {{"jsonrpc":"2.0","method":"notifications/progress","params":{{"progressToken":"{req_token}","progress":1,"message":"处理中"}}}}\n\n'
            f"event: message\ndata: {json.dumps(resp_body, ensure_ascii=False)}\n\n"
        )
        return httpx.Response(200, content=sse_text.encode("utf-8"), headers={"content-type": "text/event-stream"})

    with httpx.Client(transport=httpx.MockTransport(handle), base_url="http://testserver") as client:
        monkeypatch.setattr(hub_client, "hub", lambda: nullcontext(client))
        if should_pass:
            events = list(upstream({"role": "FRONT_DESK", "message": "洗牙多少钱"}))
            answers = [ev for ev in events if ev[0] == "answer"]
            assert len(answers) == 1
            assert answers[0][1]["reply"] == "合成回执"
        else:
            collected: list[tuple[str, dict]] = []
            with pytest.raises(Exception):
                for ev in upstream({"role": "FRONT_DESK", "message": "洗牙多少钱"}):
                    collected.append(ev)
            assert not any(ev[0] == "answer" for ev in collected), f"非法回执绝不可产出 answer: {collected}"


@pytest.mark.parametrize("sse_fault", ["missing_final_frame", "duplicate_final_frame", "wrong_progress_token"])
def test_mcp_sse_missing_or_duplicate_final_frame_rejected(monkeypatch, sse_fault):
    """SSE 缺失终帧、重复终帧或错误 progressToken 必须严格拒绝，且绝不产出 answer。"""
    def handle(req: httpx.Request):
        body = json.loads(req.content)
        valid = _make_tool_body(body["id"], req.headers["X-Trace-Id"], tool_name="run_clinical_agent_turn", kind="ok")
        if sse_fault == "missing_final_frame":
            req_token = body["params"]["_meta"]["progressToken"]
            sse_text = f'event: message\ndata: {{"jsonrpc":"2.0","method":"notifications/progress","params":{{"progressToken":"{req_token}","progress":1,"message":"仅进度"}}}}\n\n'
        elif sse_fault == "wrong_progress_token":
            sse_text = (
                'event: message\ndata: {"jsonrpc":"2.0","method":"notifications/progress","params":{"progressToken":"mismatched-token","progress":1,"message":"串台进度"}}\n\n'
                f"event: message\ndata: {json.dumps(valid, ensure_ascii=False)}\n\n"
            )
        else:
            sse_text = (
                f"event: message\ndata: {json.dumps(valid, ensure_ascii=False)}\n\n"
                f"event: message\ndata: {json.dumps(valid, ensure_ascii=False)}\n\n"
            )
        return httpx.Response(200, content=sse_text.encode("utf-8"), headers={"content-type": "text/event-stream"})

    with httpx.Client(transport=httpx.MockTransport(handle), base_url="http://testserver") as client:
        monkeypatch.setattr(hub_client, "hub", lambda: nullcontext(client))
        collected: list[tuple[str, dict]] = []
        with pytest.raises(Exception):
            for ev in upstream({"role": "FRONT_DESK", "message": "洗牙多少钱"}):
                collected.append(ev)
        assert not any(ev[0] == "answer" for ev in collected), f"{sse_fault} 不得产出 answer"


@pytest.mark.parametrize("res_fault", ["ok", "wrong_uri", "wrong_id", "empty_contents"])
def test_mcp_resource_and_staff_bridge_binding(monkeypatch, res_fault):
    """核对普通资源读取与员工桥工具/资源共享同一严格回执校验。"""
    target_uri = "dental-hub://pricing/BRANCH_DEMO_01/active"

    def handle_resource(req: httpx.Request):
        body = json.loads(req.content)
        ret_id = "bad-id" if res_fault == "wrong_id" else body["id"]
        ret_uri = "dental-hub://pricing/OTHER_BRANCH/active" if res_fault == "wrong_uri" else target_uri
        contents = [] if res_fault == "empty_contents" else [{"uri": ret_uri, "mimeType": "application/json", "text": '{"ok":true}'}]
        return httpx.Response(
            200,
            json={
                "jsonrpc": "2.0",
                "id": ret_id,
                "result": {"resultType": "complete", "ttlMs": 0, "cacheScope": "private", "contents": contents},
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handle_resource), base_url="http://testserver") as client:
        monkeypatch.setattr(hub_client, "hub", lambda: nullcontext(client))
        if res_fault == "ok":
            assert hub_client.read_resource(target_uri) == {"ok": True}
        else:
            with pytest.raises(HTTPException) as err:
                hub_client.read_resource(target_uri)
            assert err.value.status_code == 503

    # 员工桥工具校验错 trace / 错工具名 / 未知 resultType
    def handle_staff_bad(req: httpx.Request):
        body = json.loads(req.content)
        bad_body = _make_tool_body(body["id"], "wrong-trace", tool_name="review_action_draft", kind="unknown_result_type")
        return httpx.Response(200, json=bad_body)

    orig_client = httpx.Client

    def _patched_client(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handle_staff_bad)
        return orig_client(*args, **kwargs)

    monkeypatch.setattr(doctor_bridge.httpx, "Client", _patched_client)
    with pytest.raises(HTTPException) as err:
        doctor_bridge.staff_mcp_tool({"cookies": {}, "hub_csrf": "tok"}, "review_action_draft", {"draft_id": "1"})
    assert err.value.status_code == 503


def test_mcp_real_loopback_http_transport_parity(monkeypatch):
    """真实回环 HTTP 服务器测试：分别验证普通 JSON 正确回执、错 trace 拒绝与 SSE 重复终帧拒绝。"""
    mode_box = {"mode": "ok_json"}

    class _Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            body = json.loads(raw.decode("utf-8"))
            req_id = body["id"]
            trace_id = self.headers.get("X-Trace-Id", req_id)
            mode = mode_box["mode"]

            if mode == "ok_json":
                payload = json.dumps(_make_tool_body(req_id, trace_id, tool_name="run_clinical_agent_turn", kind="ok")).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
            elif mode == "bad_trace_json":
                payload = json.dumps(_make_tool_body(req_id, "tampered-trace", tool_name="run_clinical_agent_turn", kind="ok")).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
            elif mode == "dup_sse":
                one = json.dumps(_make_tool_body(req_id, trace_id, tool_name="run_clinical_agent_turn", kind="ok"))
                sse = f"event: message\ndata: {one}\n\nevent: message\ndata: {one}\n\n".encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(sse)))
                self.end_headers()
                self.wfile.write(sse)

    httpd = socketserver.TCPServer(("127.0.0.1", 0), _Handler)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        def _loopback_hub():
            return httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=5, trust_env=False)

        monkeypatch.setattr(hub_client, "hub", _loopback_hub)

        mode_box["mode"] = "ok_json"
        evs = list(upstream({"role": "FRONT_DESK", "message": "回环正常"}))
        assert [e[0] for e in evs] == ["answer"]

        mode_box["mode"] = "bad_trace_json"
        with pytest.raises(Exception):
            list(upstream({"role": "FRONT_DESK", "message": "回环错trace"}))

        mode_box["mode"] = "dup_sse"
        with pytest.raises(Exception):
            list(upstream({"role": "FRONT_DESK", "message": "回环重复终帧"}))
    finally:
        httpd.shutdown()
        httpd.server_close()


@pytest.mark.parametrize(
    "method,base_result",
    [
        ("server/discover", {"supportedVersions": ["2026-07-28"], "capabilities": {}}),
        ("tools/list", {"tools": []}),
        ("prompts/list", {"prompts": []}),
        ("resources/list", {"resources": []}),
        ("resources/templates/list", {"resourceTemplates": []}),
        ("resources/read", {"contents": [{"uri": "dental-hub://pricing/BRANCH_DEMO_01/active", "text": "{}"}]}),
    ],
)
@pytest.mark.parametrize(
    "cache_patch,should_pass",
    [
        ({"ttlMs": 0, "cacheScope": "private"}, True),
        ({"ttlMs": 5000, "cacheScope": "public"}, True),
        ({"cacheScope": "private"}, False),  # 缺少 ttlMs
        ({"ttlMs": -1, "cacheScope": "private"}, False),  # 负数 ttlMs
        ({"ttlMs": True, "cacheScope": "private"}, False),  # 布尔值不能充当整数
        ({"ttlMs": False, "cacheScope": "private"}, False),  # 布尔值不能充当整数
        ({"ttlMs": 1.5, "cacheScope": "private"}, False),  # 浮点数非法
        ({"ttlMs": 0}, False),  # 缺少 cacheScope
        ({"ttlMs": 0, "cacheScope": "shared"}, False),  # 非法 scope
    ],
)
def test_decode_reply_cache_hints_strict_validation(method, base_result, cache_patch, should_pass):
    """任务 3.2：诊所 decode_reply 对 6 个可缓存方法的 complete 结果严格校验非负整数 ttlMs（拒绝 bool）与合法 cacheScope。"""
    from clinic_bff.mcp_transport import ExpectedReply, McpInputRequired, McpReplyError, decode_reply

    target = "dental-hub://pricing/BRANCH_DEMO_01/active" if method == "resources/read" else None
    exp = ExpectedReply(request_id="cid-1", method=method, target=target)
    body = {"jsonrpc": "2.0", "id": "cid-1", "result": {"resultType": "complete", **base_result, **cache_patch}}
    if should_pass:
        out = decode_reply(body, exp)
        assert out["resultType"] == "complete"
    else:
        with pytest.raises(McpReplyError):
            decode_reply(body, exp)

    # input_required 不得因为未携带缓存字段误报错类型，应正常抛出 McpInputRequired
    if cache_patch == {"ttlMs": 0, "cacheScope": "private"}:
        req_body = {"jsonrpc": "2.0", "id": "cid-1", "result": {"resultType": "input_required", **base_result}}
        with pytest.raises(McpInputRequired):
            decode_reply(req_body, exp)

