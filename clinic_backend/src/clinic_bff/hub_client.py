"""诊所应用的 HTTP/1.1 连接池与标准 MCP (2026-07-28) 客户端封装。"""
from __future__ import annotations

import atexit
import ssl
from contextlib import contextmanager
from functools import lru_cache

import httpx
import urllib3
from urllib3 import exceptions as errors


@contextmanager
def _map_errors(request):
    try:
        yield
    except errors.EmptyPoolError as exc:
        raise httpx.PoolTimeout("中台连接池等待超时", request=request) from exc
    except errors.ReadTimeoutError as exc:
        raise httpx.ReadTimeout("中台响应超时", request=request) from exc
    except errors.NewConnectionError as exc:
        raise httpx.ConnectError("中台无法连接", request=request) from exc
    except errors.ConnectTimeoutError as exc:
        raise httpx.ConnectTimeout("中台连接超时", request=request) from exc
    except (errors.HTTPError, OSError) as exc:
        raise httpx.TransportError("中台传输失败", request=request) from exc


class _Stream(httpx.SyncByteStream):
    def __init__(self, raw, request):
        self.raw = raw
        self.request = request

    def __iter__(self):
        with _map_errors(self.request):
            # read1 返回当前可用数据，不等待 SSE 填满缓冲区。解压由 HTTPX 负责。
            while data := self.raw.read1(65536, decode_content=False):
                yield data

    def close(self):
        self.raw.close()
        self.raw.release_conn()


class _Transport(httpx.BaseTransport):
    def __init__(self, pool):
        self.pool = pool

    def handle_request(self, request):
        timeout = request.extensions.get("timeout", {})
        with _map_errors(request):
            raw = self.pool.request(
                request.method, str(request.url), body=request.read(),
                headers=urllib3.HTTPHeaderDict(request.headers.multi_items()),
                retries=False, redirect=False, preload_content=False, decode_content=False,
                pool_timeout=timeout.get("pool"),
                timeout=urllib3.Timeout(connect=timeout.get("connect"), read=timeout.get("read")),
            )
        return httpx.Response(raw.status, headers=list(raw.headers.items()), stream=_Stream(raw, request))


class HubPool:
    def __init__(self, size=48, ca_file=None):
        context = ssl.create_default_context(cafile=ca_file or None)
        self.pool = urllib3.PoolManager(
            num_pools=1, maxsize=size, block=True, ssl_context=context, cert_reqs="CERT_REQUIRED",
        )

    def borrow(self):
        return _Transport(self.pool)

    def close(self):
        self.pool.clear()


@lru_cache(maxsize=4)
def hub_pool(url, ca_file):
    pool = HubPool(ca_file=ca_file)
    atexit.register(pool.close)
    return pool

# --- hub_client.py ---
"""诊所 BFF 统一标准 MCP (2026-07-28) 客户端封装（含 Tools、Resources、Streamable SSE 与受控身份触达）。"""


import json
import re
import time
from typing import Any, Iterator
from uuid import uuid4

from fastapi import HTTPException
import httpx

from .config import settings
from .mcp_transport import (
    MCP_VERSION as MCP_VERSION,
    ExpectedReply,
    McpInputRequired,
    McpReplyError,
    McpRpcError,
    build_mcp_request,
    consume_sse_reply,
    decode_reply,
    encode_mcp_name_header,
)


def transport_trust():
    cafile = settings().clinic_hub_ca_file
    return ssl.create_default_context(cafile=cafile) if cafile else True


def hub():
    cfg = settings()
    return httpx.Client(
        base_url=cfg.clinic_hub_url,
        timeout=httpx.Timeout(90, connect=4),
        trust_env=False,
        transport=hub_pool(cfg.clinic_hub_url, cfg.clinic_hub_ca_file).borrow(),
        headers={
            "X-API-Key": cfg.clinic_hub_api_key.get_secret_value(),
            "X-Operator-Role": "FRONT_DESK",
            "X-Operator-Id": "CLINIC_FRONT_DESK_APP",
            "X-Agent-Id": "CLINIC_FRONT_DESK_APP",
            "X-Tenant-Id": cfg.clinic_tenant_id,
            "X-Branch-Id": cfg.clinic_branch_id,
        },
    )


def _encode_mcp_name_header(value: str) -> str:
    return encode_mcp_name_header(value)


def _decode_http_response(response: httpx.Response, expected: ExpectedReply) -> dict[str, Any]:
    """统一解包普通 JSON 或 SSE 响应，消除双分支校验差异。"""
    content_type = (response.headers.get("content-type") or "").lower()
    if "text/event-stream" in content_type:
        decoded: dict[str, Any] | None = None
        for kind, payload in consume_sse_reply(response.iter_lines(), expected):
            if kind == "result":
                decoded = payload
        if decoded is None:
            raise McpReplyError("MCP SSE 响应缺失结果")
        return decoded
    return decode_reply(response.json(), expected)


def tool(name: str, params: dict[str, Any]):
    """同步调用标准 MCP Tool（单次请求不重放，经共享 decode_reply 严格绑定 id/tool_name/trace_id）。"""
    request_id, trace_id, headers, message = build_mcp_request(
        method="tools/call",
        params={"name": name, "arguments": params},
        target_name=name,
        client_name="clinic-bff",
        client_version="0.2.0",
    )
    expected = ExpectedReply(
        request_id=request_id,
        method="tools/call",
        target=name,
        trace_id=trace_id,
        require_project_trace=True,
    )
    try:
        with hub() as client:
            response = client.post("/mcp", json=message, headers=headers)
            response.raise_for_status()
            decoded = _decode_http_response(response, expected)
    except McpRpcError as exc:
        if exc.rpc_code == -32003:
            raise HTTPException(403, exc.rpc_message) from None
        raise HTTPException(503, "诊所数据服务暂不可用，请稍后再试") from None
    except (httpx.HTTPError, ValueError, McpReplyError, McpInputRequired):
        raise HTTPException(503, "诊所数据服务暂不可用，请稍后再试") from None

    result = decoded["structuredContent"]
    if decoded["isError"] or result.get("status") not in ("success", "blocked"):
        raise HTTPException(409, "诊所未接受本次请求")
    return result


def tool_stream(
    name: str,
    params: dict[str, Any],
    *,
    progress_token: str | None = None,
    request_progress: bool = True,
    trace_id: str | None = None,
) -> Iterator[tuple[str, dict[str, Any]]]:
    """
    通过标准 MCP Streamable HTTP 调用长耗时工具（支持 SSE 与普通 JSON 响应）：
      - 无论上游返回 SSE 还是普通 JSON，统一经共享 decode_reply / consume_sse_reply 校验
      - 仅在申请进度时附带唯一 progressToken，并严格核对服务端回传的 progressToken 一致
      - 仅在收到唯一且完全通过绑定的完整终帧后产出唯一一次 ('result', envelope)
    """
    eff_token = (progress_token or f"pt-{uuid4().hex}") if request_progress else None
    request_id, trace_id, headers, message = build_mcp_request(
        method="tools/call",
        params={"name": name, "arguments": params},
        target_name=name,
        client_name="clinic-bff",
        client_version="0.2.0",
        progress_token=eff_token,
        trace_id=trace_id,
        extra_headers={"X-MCP-Stream": "1"},
    )
    expected = ExpectedReply(
        request_id=request_id,
        method="tools/call",
        target=name,
        trace_id=trace_id,
        require_project_trace=True,
    )
    with hub() as client, client.stream("POST", "/mcp", json=message, headers=headers) as response:
        response.raise_for_status()
        content_type = (response.headers.get("content-type") or "").lower()
        if "text/event-stream" not in content_type:
            raw_bytes = response.read()
            decoded = decode_reply(json.loads(raw_bytes.decode("utf-8")), expected)
            if decoded["isError"]:
                raise McpReplyError("MCP 工具返回错误标记")
            yield "result", decoded["structuredContent"]
            return

        for kind, payload in consume_sse_reply(
            response.iter_lines(),
            expected,
            expected_progress_token=eff_token,
        ):
            if kind == "progress":
                yield "progress", payload
            elif kind == "result":
                if payload["isError"]:
                    raise McpReplyError("MCP 流式工具返回错误标记")
                yield "result", payload["structuredContent"]
                return


def read_resource(uri: str) -> dict[str, Any]:
    """通过标准 MCP resources/read 读取业务资源模板并经共享 decode_reply 严格核对 URI 与结构。"""
    request_id, trace_id, headers, message = build_mcp_request(
        method="resources/read",
        params={"uri": uri},
        target_name=uri,
        client_name="clinic-bff",
        client_version="0.2.0",
    )
    expected = ExpectedReply(
        request_id=request_id,
        method="resources/read",
        target=uri,
        trace_id=trace_id,
        allowed_uris=frozenset({uri}),
    )
    try:
        with hub() as client:
            response = client.post("/mcp", json=message, headers=headers)
            response.raise_for_status()
            decoded = _decode_http_response(response, expected)
            text = decoded["contents"][0].get("text")
            if not isinstance(text, str):
                raise McpReplyError("MCP 资源文本为空")
            return json.loads(text)
    except HTTPException:
        raise
    except McpRpcError as exc:
        if exc.rpc_code == -32003:
            raise HTTPException(403, "无权读取该中台资源") from None
        if exc.rpc_code == -32002 or (exc.rpc_code == -32602 and "未找到" in exc.rpc_message):
            raise HTTPException(404, "未找到对应的中台档案资源") from None
        raise HTTPException(503, "诊所数据服务暂不可用，请稍后再试") from None
    except (httpx.HTTPError, ValueError, McpReplyError, McpInputRequired):
        raise HTTPException(503, "诊所数据服务暂不可用，请稍后再试") from None


# 短时内存缓存受控身份展示名（15 秒 TTL，既消除 N+1 又能及时反映更名）
_IDENTITY_CACHE: dict[str, tuple[float, str | None]] = {}
_IDENTITY_TTL_SECONDS = 15.0


def resolve_delivery_identities(
    patient_uuids: list[str],
    *,
    purpose: str = "CLINIC_DELIVERY_DISPLAY",
    encounter_id: str | None = None,
) -> dict[str, str]:
    """经标准 MCP 工具 `resolve_patient_delivery_identity` 受控获取患者中文姓名（替代违规直导 Vault）。"""
    clean_ids = [str(u).strip() for u in patient_uuids if str(u).strip()]
    if not clean_ids:
        return {}

    now = time.monotonic()
    resolved: dict[str, str] = {}
    missing: list[str] = []
    for uid in dict.fromkeys(clean_ids):
        cached = _IDENTITY_CACHE.get(uid)
        if cached and (now - cached[0]) < _IDENTITY_TTL_SECONDS:
            if cached[1]:
                resolved[uid] = cached[1]
        else:
            missing.append(uid)

    if missing:
        try:
            args: dict[str, Any] = {
                "patient_uuids": missing[:120],
                "purpose": purpose,
            }
            if encounter_id:
                args["encounter_id"] = str(encounter_id)
            env = tool("resolve_patient_delivery_identity", args)
            id_map = (env.get("data") or {}).get("identities") or {}
            for uid in missing:
                name = ((id_map.get(uid) or {}).get("full_name") or "").strip() or None
                _IDENTITY_CACHE[uid] = (now, name)
                if name:
                    resolved[uid] = name
        except HTTPException:
            pass
    return resolved


PRIVATE_MARKER = re.compile(r"\[(PHONE|ID_CARD|IDCARD|NAME|PER|ADDRESS|ADDR|EMAIL|BANK_CARD|BANKCARD)_\d+\]", re.I)


def display_text(value):
    if isinstance(value, str):
        try:
            import dental_core

            cleaned, _ = dental_core.format_for_audience(value, "PATIENT")
            return cleaned
        except ImportError:
            return PRIVATE_MARKER.sub("（隐私信息已隐藏）", value)
    if isinstance(value, list):
        return [display_text(item) for item in value]
    if isinstance(value, dict):
        return {key: display_text(item) for key, item in value.items()}
    return value
