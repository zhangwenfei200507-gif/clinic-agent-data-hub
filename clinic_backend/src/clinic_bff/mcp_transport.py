"""诊所 BFF 统一 MCP (2026-07-28) 请求构造、回执严格校验与 SSE 终帧解析器。"""

from __future__ import annotations

import base64
from dataclasses import dataclass
import json
from typing import Any, Iterable, Iterator
from uuid import uuid4

from .mcp_contract import (
    MCP_CACHEABLE_COMPLETE_METHODS,
    MCP_META_PREFIX as META_PREFIX,
    MCP_PROTOCOL_VERSION as MCP_VERSION,
)


class McpReplyError(ValueError):
    """MCP 响应结构、绑定关系或流式帧完整性校验失败。"""

    def __init__(self, message: str, *, code: str = "INVALID_MCP_REPLY"):
        super().__init__(message)
        self.code = code


class McpRpcError(McpReplyError):
    """服务端返回了规范的 JSON-RPC error 对象。"""

    def __init__(self, rpc_code: int, message: str, data: Any = None):
        super().__init__(message, code=f"JSONRPC_{rpc_code}")
        self.rpc_code = rpc_code
        self.rpc_message = message
        self.data = data


class McpInputRequired(RuntimeError):
    """服务端返回 resultType='input_required'，表示未完成，调用方严禁入库或视为最终答复。"""

    def __init__(self, result: dict[str, Any]):
        super().__init__("MCP 请求尚需补充信息（input_required）")
        self.result = result


@dataclass(frozen=True)
class ExpectedReply:
    """单次 MCP 请求的预期回执绑定契约。"""

    request_id: str | int
    method: str
    target: str | None = None
    trace_id: str | None = None
    require_project_trace: bool = True
    require_cache_hints: bool = True
    allowed_uris: frozenset[str] | None = None

    def __post_init__(self) -> None:
        if isinstance(self.request_id, bool) or not isinstance(self.request_id, (str, int)):
            raise ValueError("ExpectedReply.request_id 必须为字符串或非布尔整数")


def encode_mcp_name_header(value: str) -> str:
    """对含非 ASCII 字符（如中文资源 URI）的 Mcp-Name 头做标准 Base64 编码。"""
    try:
        value.encode("ascii")
        return value
    except UnicodeEncodeError:
        b64 = base64.b64encode(value.encode("utf-8")).decode("ascii")
        return f"=?base64?{b64}?="


def build_mcp_request(
    *,
    method: str,
    params: dict[str, Any] | None = None,
    target_name: str | None = None,
    client_name: str = "clinic-bff",
    client_version: str = "0.2.0",
    request_id: str | None = None,
    trace_id: str | None = None,
    progress_token: str | None = None,
    extra_headers: dict[str, str] | None = None,
    protocol_version: str = MCP_VERSION,
) -> tuple[str, str, dict[str, str], dict[str, Any]]:
    """构造标准 MCP 2026-07-28 HTTP 头与 JSON-RPC 2.0 消息体。"""
    rid = request_id or str(uuid4())
    tid = trace_id or rid
    meta: dict[str, Any] = {
        f"{META_PREFIX}protocolVersion": protocol_version,
        f"{META_PREFIX}clientCapabilities": {},
        f"{META_PREFIX}clientInfo": {"name": client_name, "version": client_version},
        "traceId": tid,
    }
    if progress_token is not None:
        meta["progressToken"] = progress_token

    body_params = {**(params or {}), "_meta": meta}
    headers: dict[str, str] = {
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": protocol_version,
        "Mcp-Method": method,
        "X-Trace-Id": tid,
    }
    if target_name is not None:
        headers["Mcp-Name"] = encode_mcp_name_header(target_name)
    if extra_headers:
        headers.update(extra_headers)

    message = {
        "jsonrpc": "2.0",
        "id": rid,
        "method": method,
        "params": body_params,
    }
    return rid, tid, headers, message


def _is_matching_id(actual: Any, expected: str | int) -> bool:
    if isinstance(actual, bool):
        return False
    return type(actual) is type(expected) and actual == expected


def decode_reply(body: Any, expected: ExpectedReply) -> dict[str, Any]:
    """
    共享 MCP 2026-07-28 JSON-RPC 2.0 回执严格校验器：
    1. 校验 jsonrpc == "2.0"
    2. 校验 result / error 严格二选一
    3. 禁止 bool 充当整数 ID，且 ID 类型与值精确匹配
    4. 按官方规范校验 resultType：缺省按 complete、input_required 抛 McpInputRequired、未知值拒绝
    5. 按 method 分契约核对工具/资源/提示词结构与项目追踪绑定
    """
    if not isinstance(body, dict) or body.get("jsonrpc") != "2.0":
        raise McpReplyError("无效的 JSON-RPC 2.0 回执信封")

    has_result = "result" in body
    has_error = "error" in body
    if has_result == has_error:
        raise McpReplyError("JSON-RPC 回执必须且只能包含 result 或 error 之一")

    got_id = body.get("id")
    if not _is_matching_id(got_id, expected.request_id):
        raise McpReplyError("MCP 回执编号与请求不匹配或类型非法")

    if has_error:
        err = body.get("error")
        if not isinstance(err, dict):
            raise McpReplyError("JSON-RPC error 字段必须为对象")
        code = err.get("code")
        msg = err.get("message")
        if isinstance(code, bool) or not isinstance(code, int) or not isinstance(msg, str):
            raise McpReplyError("JSON-RPC error 缺少合法的整数 code 或字符串 message")
        raise McpRpcError(code, msg, err.get("data"))

    result = body.get("result")
    if not isinstance(result, dict):
        raise McpReplyError("JSON-RPC result 必须为对象")

    raw_rt = result.get("resultType")
    if raw_rt is None:
        result_type = "complete"
    elif raw_rt == "complete":
        result_type = "complete"
    elif raw_rt == "input_required":
        raise McpInputRequired(result)
    else:
        raise McpReplyError(f"不支持的 MCP resultType: {raw_rt!r}")

    method = expected.method
    if (
        result_type == "complete"
        and expected.require_cache_hints
        and method in MCP_CACHEABLE_COMPLETE_METHODS
    ):
        if "ttlMs" not in result:
            raise McpReplyError(f"{method} complete 回执缺少顶层 ttlMs")
        ttl_ms = result["ttlMs"]
        if isinstance(ttl_ms, bool) or not isinstance(ttl_ms, int) or ttl_ms < 0:
            raise McpReplyError(f"{method} complete 回执 ttlMs 必须为非负整数（拒绝布尔值），实际: {ttl_ms!r}")
        if "cacheScope" not in result:
            raise McpReplyError(f"{method} complete 回执缺少顶层 cacheScope")
        cache_scope = result["cacheScope"]
        if cache_scope not in ("private", "public"):
            raise McpReplyError(f"{method} complete 回执 cacheScope 非法: {cache_scope!r}")

    if method == "tools/call":
        raw_is_err = result.get("isError", False)
        if not isinstance(raw_is_err, bool):
            raise McpReplyError("tools/call 回执 isError 必须为布尔值")
        sc = result.get("structuredContent")
        if expected.require_project_trace:
            if not isinstance(sc, dict):
                raise McpReplyError("tools/call 缺少项目 structuredContent 载荷")
            if expected.target is not None and sc.get("tool_name") != expected.target:
                raise McpReplyError("MCP 工具名回执不匹配")
            if expected.trace_id is not None and sc.get("trace_id") != expected.trace_id:
                raise McpReplyError("MCP 追踪编号不匹配")
        elif sc is not None and not isinstance(sc, dict):
            raise McpReplyError("tools/call structuredContent 必须为对象")
        elif sc is None and not isinstance(result.get("content"), list):
            raise McpReplyError("tools/call 缺少 content 或 structuredContent")
        return {
            "result": result,
            "structuredContent": sc,
            "isError": raw_is_err,
            "resultType": result_type,
        }

    if method == "resources/read":
        contents = result.get("contents")
        if not isinstance(contents, list) or not contents:
            raise McpReplyError("resources/read 回执 contents 为空或结构非法")
        allowed = expected.allowed_uris
        if allowed is None and expected.target:
            allowed = frozenset({expected.target})
        for item in contents:
            if not isinstance(item, dict):
                raise McpReplyError("resources/read contents 元素必须为对象")
            uri = item.get("uri")
            if not isinstance(uri, str) or not uri.strip():
                raise McpReplyError("resources/read 内容缺少合法 uri")
            if allowed is not None and uri not in allowed:
                raise McpReplyError(f"resources/read 返回未请求的 URI: {uri}")
            if "text" not in item and "blob" not in item:
                raise McpReplyError("resources/read 内容缺少 text 或 blob")
        return {"result": result, "contents": contents, "resultType": result_type}

    if method == "prompts/get":
        messages = result.get("messages")
        if not isinstance(messages, list):
            raise McpReplyError("prompts/get 回执缺少 messages 列表")
        for msg in messages:
            if not isinstance(msg, dict) or not isinstance(msg.get("role"), str) or not isinstance(msg.get("content"), dict):
                raise McpReplyError("prompts/get messages 元素结构非法")
        return {"result": result, "messages": messages, "resultType": result_type}

    if method == "server/discover":
        if not isinstance(result.get("supportedVersions"), list) or not isinstance(result.get("capabilities"), dict):
            raise McpReplyError("server/discover 回执缺少 supportedVersions 或 capabilities")
    elif method == "tools/list":
        if not isinstance(result.get("tools"), list):
            raise McpReplyError("tools/list 回执缺少 tools 列表")
    elif method == "resources/list":
        if not isinstance(result.get("resources"), list):
            raise McpReplyError("resources/list 回执缺少 resources 列表")
    elif method == "resources/templates/list":
        if not isinstance(result.get("resourceTemplates"), list):
            raise McpReplyError("resources/templates/list 回执缺少 resourceTemplates 列表")
    elif method == "prompts/list":
        if not isinstance(result.get("prompts"), list):
            raise McpReplyError("prompts/list 回执缺少 prompts 列表")

    return {"result": result, "resultType": result_type}


def iter_sse_data_payloads(lines: Iterable[str]) -> Iterator[str]:
    """按 SSE 事件块（空行分隔）组装 data 载荷，兼容单行与多行 data 字段及 EOF flush。"""
    buf: list[str] = []
    for raw_line in lines:
        line = raw_line.rstrip("\r\n")
        if line == "":
            if buf:
                yield "\n".join(buf)
                buf.clear()
            continue
        if line.startswith(":"):
            continue
        if line.startswith("data:"):
            val = line[5:]
            if val.startswith(" "):
                val = val[1:]
            buf.append(val)
    if buf:
        yield "\n".join(buf)


def consume_sse_reply(
    lines: Iterable[str],
    expected: ExpectedReply,
    *,
    expected_progress_token: str | None = None,
) -> Iterator[tuple[str, dict[str, Any]]]:
    """
    严格消费 MCP Streamable HTTP SSE 响应流：
    - 实时产出合法的 ('progress', params) 心跳；若提供 expected_progress_token 则强制核对一致
    - 收到唯一合法终帧后暂存，继续读至流结束确保没有重复终帧或尾随污染帧，再唯一一次产出 ('result', decoded)
    - 缺失终帧、重复终帧、错 ID/Trace/Tool/resultType 或 JSON 截断一律抛出 McpReplyError，0 次产出 result
    """
    final_decoded: dict[str, Any] | None = None

    for payload_str in iter_sse_data_payloads(lines):
        if not payload_str.strip():
            continue
        try:
            frame = json.loads(payload_str)
        except ValueError as exc:
            raise McpReplyError("SSE 帧 JSON 解析失败（可能发生流截断）") from exc

        if not isinstance(frame, dict):
            raise McpReplyError("SSE 帧必须为 JSON 对象")

        if frame.get("method") == "notifications/progress" and "id" not in frame:
            if final_decoded is not None:
                raise McpReplyError("终帧之后不应再收到进度通知")
            params = frame.get("params")
            if not isinstance(params, dict):
                raise McpReplyError("notifications/progress 缺少对象 params")
            if expected_progress_token is not None and params.get("progressToken") != expected_progress_token:
                raise McpReplyError("notifications/progress 的 progressToken 不匹配")
            yield "progress", params
            continue

        if isinstance(frame.get("method"), str) and frame["method"].startswith("notifications/") and "id" not in frame:
            continue

        if final_decoded is not None:
            raise McpReplyError("MCP SSE 流中收到重复终帧")

        final_decoded = decode_reply(frame, expected)

    if final_decoded is None:
        raise McpReplyError("MCP SSE 响应流缺失终帧")

    yield "result", final_decoded
