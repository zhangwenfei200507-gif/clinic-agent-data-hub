"""Step 5 / Step 9 / Step 11 受控 MCP (2026-07-28) / FastAPI 平台化治理网关入口。

核心能力：
  - 标准 Model Context Protocol (MCP 2026-07-28) Streamable HTTP 端点：`POST /mcp`（支持 JSON 与 SSE 5 秒进度心跳）
  - 真实多轮 Agent 运行时服务化：`POST /agent/chat`、`POST /agent/chat/stream`（SSE）
  - 平台可观测、质控仲裁、在线知识热更新与多应用凭证治理路由
  - 支持独立单实例增量调度器容器部署（多 Worker 下默认关闭进程内定时线程）
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import json
import os
import time
from typing import Any
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.concurrency import run_in_threadpool
from .dispatcher import McpDispatcher
from .price_dispatch import http_price_groups
from dental_hub.agent_core.turn_progress import progress_sink

from dental_hub.config import get_settings
from dental_hub.mcp_server.agent_runtime import router as agent_runtime_router
from dental_hub.mcp_server.dental_twin_api import router as dental_twin_router
from dental_hub.mcp_server.diagnostics_api import router as diagnostics_router
from dental_hub.mcp_server.gateway import get_gateway
from dental_hub.mcp_server.governance_api import resolve_verified_context, router as governance_router
from dental_hub.mcp_server.mcp_protocol import MCP_PROTOCOL_VERSION, SUPPORTED_VERSIONS, validate_mcp_request
from dental_hub.mcp_server.schemas import OperatorRole
from dental_hub.mcp_server.staff_auth import ALLOWED_CSRF_ORIGINS, CURRENT_HTTP_REQUEST, seed_default_synthetic_staff
from dental_hub.knowledge.terminology import (
    get_ontology_index,
    start_term_reload_listener,
    stop_term_reload_listener,
    sync_pg_dictionaries_to_core,
)
from dental_hub.mcp_server.staff_auth_api import router as staff_auth_router
from dental_hub.pipelines.incremental_scheduler import IncrementalSyncScheduler

_background_scheduler: IncrementalSyncScheduler | None = None


def _verify_hub_native_core_startup() -> dict[str, Any]:
    """启动期真实样本自检：覆盖 Schema v1、金额/日期噪声、缺牙、局部否定、混合充填、计划隔离与隐私脱敏。"""
    import os
    from dental_hub.edge_privacy.deidentifier import desensitize_free_text
    from dental_hub.knowledge.normalizer import get_normalizer
    from dental_hub.mcp_server.dental_twin import extract_explicitly_healthy_fdi, extract_teeth_findings_from_text

    strict_rust = os.getenv("DENTAL_TERM_ENGINE", "auto").strip().lower() == "rust"
    norm = get_normalizer()
    idx = get_ontology_index()
    manifest = idx.manifest()
    if strict_rust and manifest.get("engine") != "rust_core":
        raise RuntimeError(f"严格 Rust 模式下原生内核未激活: {manifest}")

    p_not_ext = norm.parse_clinical_text("36号牙尚未拔除", is_treatment_plan=False)
    p_mixed = norm.parse_clinical_text("36号牙未见龋坏，36号牙已充填", is_treatment_plan=False)
    p_plan = norm.parse_clinical_text("下周再拔除48号牙", is_treatment_plan=False)

    checks = {
        "assertion_schema_v1": manifest.get("assertion_schema_version") == 1 and p_not_ext.get("assertion_schema_version") == 1,
        "noise_price_zero_fdi": norm.parse_clinical_text("报价38元要补牙", is_treatment_plan=False)["fdi_codes"] == [],
        "noise_date_zero_fdi": norm.parse_clinical_text("12月18日补牙", is_treatment_plan=False)["fdi_codes"] == [],
        "missing_tooth_36": "36" in norm.parse_clinical_text("36号牙缺牙", is_treatment_plan=False)["fdi_codes"],
        "negated_47_healthy": any(
            f.get("fdi_code") == "47" and f.get("is_negated")
            for f in norm.parse_clinical_text("47未见龋坏", is_treatment_plan=False).get("findings", [])
        ),
        "not_extracted_36_not_missing": extract_teeth_findings_from_text("36号牙尚未拔除") == []
        and extract_explicitly_healthy_fdi("36号牙尚未拔除") == set(),
        "mixed_negation_preserves_filling": [(x["fdi"], x["condition"]) for x in extract_teeth_findings_from_text("36号牙未见龋坏，36号牙已充填")] == [("36", "FILLING")]
        and extract_explicitly_healthy_fdi("36号牙未见龋坏，36号牙已充填") == set()
        and any(a.get("fdi_code") == "36" and a.get("polarity") == "NEGATED" for a in p_mixed.get("assertions", [])),
        "plan_48_is_plan_only": extract_teeth_findings_from_text("计划48拔除") == []
        and any(a.get("fdi_code") == "48" and a.get("temporality") == "PLANNED" for a in p_plan.get("assertions", [])),
        "privacy_phone_redacted": "13800138000"
        not in desensitize_free_text("患者联系手机13800138000").cleaned_text,
    }
    ok = all(checks.values())
    if not ok and strict_rust:
        raise RuntimeError(f"中台原生内核启动样本自检失败: {checks}")
    return {
        "ok": ok,
        "engine": manifest.get("engine"),
        "assertion_schema_version": manifest.get("assertion_schema_version"),
        "checks": checks,
    }


@asynccontextmanager
async def _app_lifespan(_app: FastAPI):
    global _background_scheduler
    settings = get_settings()
    # 生产环境安全基线 fail-closed 启动强校验（HTTPS / 强制鉴权 / 强制 MFA / 关闭演示入口 / 非默认强密钥）
    settings.validate_production_security_baseline()
    _verify_hub_native_core_startup()
    if settings.demo_login_helpers_enabled:
        try:
            seed_default_synthetic_staff()
        except Exception:
            pass
    # 启动时将 PostgreSQL 全量激活词典（1,224+ 条）灌入 Rust ArcSwap 内核并监听 Redis 热重载频道
    try:
        sync_pg_dictionaries_to_core(tenant_id=settings.default_tenant_id)
        start_term_reload_listener()
    except Exception:
        pass
    if settings.incremental_scheduler_enabled:
        _background_scheduler = IncrementalSyncScheduler(tenant_id=settings.default_tenant_id)
        _background_scheduler.start(interval_seconds=settings.incremental_scheduler_interval_seconds)
    try:
        yield
    finally:
        stop_term_reload_listener()
        if _background_scheduler is not None:
            _background_scheduler.stop()
            _background_scheduler = None


app = FastAPI(
    title="口腔医疗 Agent 数据中台 — 标准 MCP (2026-07-28) 统一临床控制面",
    version="2.2.0",
    description="提供标准 MCP (2026-07-28) 协议、18 大受控临床工具、业务 Resources 模板、版本化 Prompts 托管与全链路可观测治理接口。",
    lifespan=_app_lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:4173",
        "http://127.0.0.1:4173",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-RateLimit-Limit", "X-RateLimit-Remaining", "Retry-After"],
)
app.include_router(staff_auth_router)
app.include_router(governance_router)
app.include_router(dental_twin_router)
app.include_router(agent_runtime_router)
app.include_router(diagnostics_router)


class _HttpRequestContextMiddleware:
    """纯 ASGI 中间件（替代高开销 BaseHTTPMiddleware）：强制 HTTPS 校验、绑定 CURRENT_HTTP_REQUEST 与 HSTS 头。"""

    def __init__(self, asgi_app: Any) -> None:
        self.asgi_app = asgi_app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.asgi_app(scope, receive, send)
            return

        request = Request(scope)
        settings = get_settings()
        if settings.enforce_https:
            fwd_proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
            is_https = request.url.scheme.lower() == "https" or fwd_proto == "https"
            if not is_https:
                resp = JSONResponse(
                    status_code=403,
                    content={
                        "detail": {
                            "status": "denied",
                            "error_code": "HTTPS_REQUIRED",
                            "message": "当前实例已启用强制 HTTPS 传输加密，已拒绝明文 HTTP 请求",
                        }
                    },
                )
                await resp(scope, receive, send)
                return

            async def _send_with_hsts(message: dict[str, Any]) -> None:
                if message.get("type") == "http.response.start":
                    headers = list(message.get("headers") or [])
                    if not any(k.lower() == b"strict-transport-security" for k, _ in headers):
                        headers.append((b"strict-transport-security", b"max-age=31536000; includeSubDomains"))
                    message = {**message, "headers": headers}
                await send(message)

            eff_send = _send_with_hsts
        else:
            eff_send = send

        token = CURRENT_HTTP_REQUEST.set(request)
        try:
            await self.asgi_app(scope, receive, eff_send)
        finally:
            CURRENT_HTTP_REQUEST.reset(token)


app.add_middleware(_HttpRequestContextMiddleware)


@app.get("/health", tags=["系统状态"])
def health() -> dict[str, Any]:
    settings = get_settings()
    sched_running = bool(
        _background_scheduler is not None
        and _background_scheduler._thread is not None
        and _background_scheduler._thread.is_alive()
    )
    ontology = get_ontology_index()
    return {
        "status": "ok",
        "service": "dental-agent-mcp-gateway",
        "version": "2.2.0",
        "mcp_protocol_version": MCP_PROTOCOL_VERSION,
        "mcp_supported_versions": SUPPORTED_VERSIONS,
        "term_engine": ontology.engine,
        "rust_core_manifest": ontology.manifest(),
        "app_env": settings.app_env,
        "is_synthetic_mode": settings.is_synthetic_mode,
        "auth_required": settings.gateway_auth_required,
        "mfa_enforced": settings.staff_mfa_enforced,
        "https_enforced": settings.enforce_https,
        "cookie_secure": settings.staff_cookie_secure,
        "demo_login_helpers_enabled": settings.demo_login_helpers_enabled,
        "rate_limit_enabled": settings.gateway_rate_limit_enabled,
        "scheduler_enabled": settings.incremental_scheduler_enabled,
        "scheduler_running": sched_running,
        "tools_count": len(get_gateway().list_tools()),
    }


_STREAMABLE_LONG_TOOLS = frozenset({"run_clinical_agent_turn", "clean_dental_twin_from_xray"})


def _wants_sse_stream(request: Request, requested_tool: str | None) -> bool:
    if requested_tool not in _STREAMABLE_LONG_TOOLS:
        return False
    accept = (request.headers.get("accept") or "").lower()
    # 当客户端显式以 text/event-stream 为首选（不含 application/json）或携带 X-MCP-Stream: 1 时开启 Streamable SSE 进度心跳
    if request.headers.get("x-mcp-stream") == "1":
        return True
    return "text/event-stream" in accept and "application/json" not in accept


class _HeaderBag:
    """轻量响应头收集容器，避免构造空 Response() 带出 content-length: 0。"""

    __slots__ = ("headers",)

    def __init__(self) -> None:
        self.headers: dict[str, str] = {}


_VALID_OPERATOR_ROLES: frozenset[str] = frozenset({"DOCTOR", "NURSE", "CONSULTANT", "FRONT_DESK", "IMAGING", "ADMIN", "SYSTEM"})


@app.post("/mcp", tags=["标准 MCP 协议 (JSON-RPC 2.0)"])
async def mcp_streamable_http_endpoint(request: Request) -> Response:
    """标准 MCP (2026-07-28) Streamable HTTP JSON-RPC 2.0 端点（支持单条 JSON 与长耗时 SSE 5 秒进度心跳）。"""
    hdrs_in = request.headers
    want_profile = hdrs_in.get("x-mcp-profile") == "1"
    t_req0 = time.perf_counter() if want_profile else 0.0
    origin = hdrs_in.get("origin")
    settings = get_settings()
    if origin is not None:
        origins = {settings.staff_public_origin.rstrip("/")} if settings.is_production_env else ALLOWED_CSRF_ORIGINS
        if not origin or origin.rstrip("/") not in origins:
            raise HTTPException(403, "不允许的 MCP 请求来源")

    t_parse0 = time.perf_counter() if want_profile else 0.0
    raw_bytes = await request.body()
    body_read_ms = round((time.perf_counter() - t_parse0) * 1000.0, 3) if want_profile else 0.0

    t_enq = time.perf_counter() if want_profile else 0.0

    def _sync_handle_http_mcp():
        from dental_hub.mcp_server.perf_trace import bind_profile

        queue_ms = round((time.perf_counter() - t_enq) * 1000.0, 3) if want_profile else 0.0
        x_operator_id = hdrs_in.get("x-operator-id")
        raw_role = hdrs_in.get("x-operator-role")
        x_operator_role: OperatorRole | None = None
        if raw_role is not None:
            if raw_role not in _VALID_OPERATOR_ROLES:
                raise HTTPException(422, detail=[{"loc": ["header", "X-Operator-Role"], "msg": f"非法操作员角色: {raw_role}"}])
            x_operator_role = raw_role  # type: ignore[assignment]
        x_tenant_id = hdrs_in.get("x-tenant-id")
        x_branch_id = hdrs_in.get("x-branch-id")
        x_agent_id = hdrs_in.get("x-agent-id") or "EXTERNAL_MCP_HOST"
        x_trace_id = hdrs_in.get("x-trace-id")
        x_api_key = hdrs_in.get("x-api-key")
        authorization = hdrs_in.get("authorization")
        response: Any = _HeaderBag()

        t_json0 = time.perf_counter() if want_profile else 0.0
        try:
            payload = json.loads(raw_bytes)
        except Exception:
            return (
                "json_response",
                400,
                {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error: 非法 JSON 请求体"}},
                {},
                None,
            )
        json_ms = round((time.perf_counter() - t_json0) * 1000.0, 3) if want_profile else 0.0

        requested_tool: str | None = None
        if isinstance(payload, dict) and payload.get("method") == "tools/call":
            p = payload.get("params")
            if isinstance(p, dict) and isinstance(p.get("name"), str):
                requested_tool = p["name"].strip()

        t_auth0 = time.perf_counter() if want_profile else 0.0
        ctx, principal = resolve_verified_context(
            response=response,
            x_operator_id=x_operator_id,
            x_operator_role=x_operator_role,
            x_tenant_id=x_tenant_id,
            x_branch_id=x_branch_id,
            x_agent_id=x_agent_id,
            x_trace_id=x_trace_id,
            x_api_key=x_api_key,
            authorization=authorization,
            tool_name=requested_tool,
            credential_required=True,
            allow_imaging=True,
        )
        auth_quota_ms = round((time.perf_counter() - t_auth0) * 1000.0, 3) if want_profile else 0.0

        # 标准 MCP 2026-07-28 仅支持单条消息，彻底移除数组批处理扩展
        if isinstance(payload, list):
            from dental_hub.mcp_server.gateway import normalize_observed_protocol_version, write_mcp_rejection_audit

            raw_ver = request.headers.get("mcp-protocol-version")
            req_v = normalize_observed_protocol_version(raw_ver) if isinstance(raw_ver, str) and raw_ver.strip() else None
            write_mcp_rejection_audit(
                ctx=ctx,
                mcp_method="batch",
                error_code=-32600,
                reason_code="BATCH_REJECTED",
                reason_message="标准 MCP 2026-07-28 端点不接受数组批处理请求",
                requested_protocol_version=req_v,
                version_source="request" if req_v is not None else "absent",
            )
            return (
                "json_response",
                400,
                {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "标准 MCP 2026-07-28 不接受数组批处理请求"}},
                dict(response.headers),
                None,
            )

        prof_box: dict[str, Any] | None = (
            {
                "trace_id": ctx.trace_id,
                "worker_pid": os.getpid(),
                "body_parse_ms": round(body_read_ms + json_ms, 3),
                "auth_quota_ms": auth_quota_ms,
                "pre_validate_ms": 0.0,
                "dispatch_queue_ms": queue_ms,
                "dispatch_run_ms": 0.0,
                "tool_exec_ms": 0.0,
                "db_wait_ms": 0.0,
                "db_exec_ms": 0.0,
                "audit_write_ms": 0.0,
                "serialize_ms": 0.0,
                "server_total_ms": 0.0,
            }
            if want_profile
            else None
        )

        # 单次协议前置校验（同一请求内后续直接复用 validated_ctx，绝不重复校验）
        t_val0 = time.perf_counter() if want_profile else 0.0
        pre_err, pre_status, validated_ctx = validate_mcp_request(payload, ctx, headers=request.headers)
        if prof_box is not None:
            prof_box["pre_validate_ms"] = round((time.perf_counter() - t_val0) * 1000.0, 3)
            prof_box["trace_id"] = validated_ctx.trace_id
        if pre_err is not None:
            return ("json_response", pre_status, pre_err, dict(response.headers), prof_box)

        dispatcher = McpDispatcher(
            validated_ctx,
            principal,
            int(response.headers.get("X-RateLimit-Limit", settings.gateway_default_rpm)),
        )

        # 若为长耗时 SSE 工具，交回异步层输出 StreamingResponse（此时已完成前置协议校验）
        if isinstance(payload, dict) and _wants_sse_stream(request, requested_tool):
            return ("sse", 200, (payload, requested_tool, dispatcher, validated_ctx), dict(response.headers), prof_box)

        # 常规 JSON-RPC 请求：在同一工作线程内直接执行业务分发与序列化，零二次线程切换
        t_run0 = time.perf_counter() if want_profile else 0.0
        def dispatch():
            if prof_box is not None:
                with bind_profile(prof_box):
                    return dispatcher.call(payload, request.headers, prevalidated_ctx=validated_ctx)
            return dispatcher.call(payload, request.headers, prevalidated_ctx=validated_ctx)

        if requested_tool == "query_verified_pricing_and_inventory":
            key = (ctx.tenant_id, ctx.branch_id, ctx.agent_id, ctx.operator_role)
            reply = http_price_groups.run(key, dispatch, prof_box)
        else:
            reply = dispatch()
        if prof_box is not None:
            prof_box["dispatch_run_ms"] = round((time.perf_counter() - t_run0) * 1000.0, 3)

        if reply is None:
            return ("empty_202", 202, None, dict(response.headers), prof_box)

        status = 200
        if "error" in reply:
            err_code = reply["error"].get("code")
            if err_code == -32601:
                status = 404
            elif err_code in (-32020, -32022, -32600, -32700):
                status = 400

        t_ser0 = time.perf_counter() if want_profile else 0.0
        encoded_bytes = json.dumps(reply, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        hdrs_out = dict(response.headers)
        if prof_box is not None:
            prof_box["serialize_ms"] = round((time.perf_counter() - t_ser0) * 1000.0, 3)
            prof_box["server_total_ms"] = round((time.perf_counter() - t_req0) * 1000.0, 3)
            hdrs_out["X-MCP-Timing"] = json.dumps(prof_box, separators=(",", ":"))
        return ("raw_json", status, encoded_bytes, hdrs_out, prof_box)

    kind, status_code, data, hdrs_out, _prof = await run_in_threadpool(_sync_handle_http_mcp)

    if kind == "raw_json":
        return Response(content=data, status_code=status_code, media_type="application/json", headers=hdrs_out)
    if kind == "empty_202":
        return Response(status_code=202, headers=hdrs_out)
    if kind == "json_response":
        return JSONResponse(content=data, status_code=status_code, headers=hdrs_out)

    # Streamable HTTP SSE 进度流（仅当客户端显式提供 _meta.progressToken 时原样回传 notifications/progress，绝不虚构 token）
    payload, requested_tool, dispatcher, validated_ctx = data
    req_id = payload.get("id")
    raw_params = payload.get("params") if isinstance(payload.get("params"), dict) else {}
    raw_meta = raw_params.get("_meta") if isinstance(raw_params.get("_meta"), dict) else {}
    raw_token = raw_meta.get("progressToken")
    progress_token: str | int | None = (
        raw_token
        if isinstance(raw_token, (str, int)) and not isinstance(raw_token, bool) and str(raw_token).strip()
        else None
    )
    hdrs_out.update({"X-Accel-Buffering": "no", "Cache-Control": "no-store"})

    async def _mcp_sse_gen():
        progress_step = 0
        if progress_token is not None:
            start_msg = (
                "正在核验现行价目与权威临床指南…"
                if requested_tool == "run_clinical_agent_turn"
                else "正在运行 Rust 确定性牙位引擎重建 3D 牙位模型…"
            )
            init_notif = {
                "jsonrpc": "2.0",
                "method": "notifications/progress",
                "params": {"progressToken": progress_token, "progress": 0, "message": start_msg},
            }
            yield f"event: message\ndata: {json.dumps(init_notif, ensure_ascii=False)}\n\n"

        # 每个请求单独传递回调，线程池只通过事件循环投递已核验的公开进度。
        updates: asyncio.Queue[str | None] = asyncio.Queue()
        loop = asyncio.get_running_loop()

        async def run_turn():
            token = progress_sink.set(
                (lambda msg: loop.call_soon_threadsafe(updates.put_nowait, msg))
                if progress_token is not None and requested_tool == "run_clinical_agent_turn" else None
            )
            try:
                return await run_in_threadpool(dispatcher.call, payload, request.headers, prevalidated_ctx=validated_ctx)
            finally:
                progress_sink.reset(token)
                updates.put_nowait(None)

        task = asyncio.create_task(run_turn())
        while True:
            try:
                message = await asyncio.wait_for(updates.get(), timeout=5.0)
            except asyncio.TimeoutError:
                message = "正在核验现行价目、禁忌红线与临床数据，请稍候…"
            if message is None:
                break
            if progress_token is not None:
                progress_step += 1
                hb = {
                    "jsonrpc": "2.0",
                    "method": "notifications/progress",
                    "params": {
                        "progressToken": progress_token,
                        "progress": progress_step,
                        "message": message,
                    },
                }
                yield f"event: message\ndata: {json.dumps(hb, ensure_ascii=False)}\n\n"

        try:
            reply_obj = await task
        except Exception as exc:
            reply_obj = {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32603, "message": f"MCP 工具执行异常: {type(exc).__name__}"},
            }
        if reply_obj is not None:
            yield f"event: message\ndata: {json.dumps(reply_obj, ensure_ascii=False, default=str)}\n\n"

    return StreamingResponse(_mcp_sse_gen(), media_type="text/event-stream", headers=hdrs_out)


if __name__ == "__main__":
    import uvicorn

    cfg = get_settings()
    uvicorn.run("dental_hub.mcp_server.app:app", host=cfg.mcp_host, port=cfg.mcp_port, reload=False)
