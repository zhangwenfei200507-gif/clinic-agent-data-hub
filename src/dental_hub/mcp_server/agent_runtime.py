"""
生产级多轮 Agent 运行时服务化路由（Redis 7 分布式会话锁 + 会话持久化 + SSE 流式输出 + 标准 MCP 2026-07-28 接入清单）。
=================================================================================================================
- 彻底移除进程内 `_SESSION_LOCKS`，采用 Redis 分布式锁 (`SET NX PX` + Lua 原子释放) 支持多 Worker 安全扩容；
- 复用 `DentalRoleAgent` 的内部 MCP 分发、托管 Prompt 与真实 LLM 耗时采集；
- 支持 `client_turn_id` 幂等缓存，防弱网重放重复扣费。
"""

from __future__ import annotations

from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor, wait
import json
import logging
import threading
import time
from typing import Any, Iterator
from uuid import uuid4

from fastapi import APIRouter, Header, HTTPException, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from dental_hub.agent_core import ClinicAgentRole, DentalRoleAgent
from dental_hub.config import get_settings
from dental_hub.db import canonical_sha256, get_redis_client
from dental_hub.mcp_server.governance_api import resolve_verified_context
from dental_hub.mcp_server.mcp_protocol import MCP_PROTOCOL_VERSION, MCP_SERVER_NAME, MCP_SERVER_VERSION
from dental_hub.mcp_server.schemas import OperatorRole

router = APIRouter(prefix="/agent", tags=["真实 Agent 运行时与标准 MCP"])
_turns = ThreadPoolExecutor(max_workers=16, thread_name_prefix="agent")

# 仅在 Redis 不可用的离线单测环境下作为兜底存储与进程锁
_MEM_LOCK = threading.Lock()
_MEM_SESSIONS: dict[str, dict[str, Any]] = {}
_FALLBACK_LOCKS: dict[str, threading.Lock] = {}

_REDIS_UNLOCK_LUA = """
if redis.call("get", KEYS[1]) == ARGV[1] then
    return redis.call("del", KEYS[1])
else
    return 0
end
"""


def _get_fallback_lock(key: str) -> threading.Lock:
    with _MEM_LOCK:
        lock = _FALLBACK_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _FALLBACK_LOCKS[key] = lock
        return lock


@contextmanager
def acquire_distributed_session_lock(
    session_key: str,
    *,
    ttl_ms: int = 60000,
    wait_timeout_seconds: float = 30.0,
) -> Iterator[str]:
    """
    基于 Redis 7 的跨 Worker 分布式会话互斥锁：
      - 加锁：`SET dental_hub:lock:session:{hash} {token} NX PX 60000`
      - 释放：Lua 脚本原子比对 token 后 DEL，绝不误删其他持有者锁
      - 若 Redis 暂不可达（如离线单测），平滑降级为本进程锁保证流程不中断。
    """
    lock_key = f"dental_hub:lock:session:{canonical_sha256([session_key])[:32]}"
    token = uuid4().hex
    redis_acquired = False
    use_fallback = False

    deadline = time.monotonic() + wait_timeout_seconds
    try:
        r_cli = get_redis_client()
        while time.monotonic() < deadline:
            if r_cli.set(lock_key, token, nx=True, px=ttl_ms):
                redis_acquired = True
                break
            time.sleep(0.08)
        if not redis_acquired:
            raise RuntimeError("当前会话正在处理上一轮对话，请稍后再试")
    except RuntimeError:
        raise
    except Exception:
        use_fallback = True

    if use_fallback:
        fb = _get_fallback_lock(session_key)
        if not fb.acquire(timeout=wait_timeout_seconds):
            raise RuntimeError("当前会话正在处理上一轮对话，请稍后再试")
        try:
            yield "local_fallback"
        finally:
            fb.release()
        return

    try:
        yield token
    finally:
        if redis_acquired:
            try:
                get_redis_client().eval(_REDIS_UNLOCK_LUA, 1, lock_key, token)
            except Exception:
                pass


def _redis_session_key(tenant_id: str, branch_id: str, operator_id: str, session_id: str) -> str:
    scope = canonical_sha256([tenant_id, branch_id, operator_id, session_id])
    return f"dental_hub:agent_session:v2:{scope}"


def _turn_idempotency_key(tenant_id: str, branch_id: str, operator_id: str, client_turn_id: str) -> str:
    scope = canonical_sha256([tenant_id, branch_id, operator_id, client_turn_id])
    return f"dental_hub:agent_turn_idem:v1:{scope}"


def _load_idempotent_turn(key: str) -> dict[str, Any] | None:
    try:
        raw = get_redis_client().get(key)
        if raw:
            text = raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)
            data = json.loads(text)
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return None


def _save_idempotent_turn(key: str, payload: dict[str, Any], ttl_seconds: int = 600) -> None:
    try:
        get_redis_client().setex(key, ttl_seconds, json.dumps(payload, ensure_ascii=False, default=str))
    except Exception:
        pass


def _load_session_state(key: str) -> dict[str, Any] | None:
    try:
        raw = get_redis_client().get(key)
        if raw:
            text = raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)
            data = json.loads(text)
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    with _MEM_LOCK:
        return _MEM_SESSIONS.get(key)


def _save_session_state(key: str, state: dict[str, Any]) -> None:
    ttl = get_settings().agent_session_ttl_seconds
    serialized = json.dumps(state, ensure_ascii=False, default=str)
    try:
        get_redis_client().setex(key, ttl, serialized)
    except Exception:
        pass
    with _MEM_LOCK:
        _MEM_SESSIONS[key] = state


def _delete_session_state(key: str) -> tuple[bool, bool]:
    """返回 (existed, redis_ok)。Redis 异常时不再静默假报成功，交由路由明确反馈 503。"""
    redis_deleted = False
    redis_ok = True
    try:
        redis_deleted = bool(get_redis_client().delete(key))
    except Exception:
        redis_ok = False
    mem_deleted = False
    with _MEM_LOCK:
        if key in _MEM_SESSIONS:
            del _MEM_SESSIONS[key]
            mem_deleted = True
    return (redis_deleted or mem_deleted), redis_ok


class AgentChatRequest(BaseModel):
    session_id: str | None = Field(default=None, max_length=64)
    role: ClinicAgentRole = Field(default="FRONT_DESK", description="Agent 角色：DOCTOR（医生助手）或 FRONT_DESK（患者客服）")
    patient_uuid: str | None = Field(default=None, max_length=64, description="脱敏患者 UUID 或 VP-XXX；留空视为未建档陌生新客")
    message: str = Field(..., min_length=1, max_length=2000)
    auto_feedback: bool = Field(default=False, description="是否将本轮患者发言送入回流清洗并刷新 L1")
    max_tool_rounds: int = Field(default=5, ge=1, le=8)


def _trim_history_messages(messages: list[dict[str, Any]], max_tail: int = 16) -> list[dict[str, Any]]:
    if len(messages) <= max_tail + 1:
        return messages
    head = messages[:1]
    tail = messages[-max_tail:]
    while tail and tail[0].get("role") == "tool":
        tail = tail[1:]
    return head + tail


def _run_agent_turn(
    *,
    tenant_id: str,
    branch_id: str,
    operator_id: str,
    body: AgentChatRequest,
    allowed_tools: frozenset[str] | None = None,
    parent_trace_id: str | None = None,
    agent_id: str | None = None,
    client_turn_id: str | None = None,
) -> dict[str, Any]:
    session_id = (body.session_id or "").strip() or f"sess_{uuid4().hex[:12]}"
    session_key = _redis_session_key(tenant_id, branch_id, operator_id, session_id)
    idem_key = (
        _turn_idempotency_key(tenant_id, branch_id, operator_id, client_turn_id.strip())
        if client_turn_id and client_turn_id.strip()
        else None
    )

    with acquire_distributed_session_lock(session_key):
        if idem_key:
            cached_turn = _load_idempotent_turn(idem_key)
            if cached_turn is not None:
                return cached_turn

        saved = _load_session_state(session_key)
        portal_doctor = body.role == "DOCTOR" and session_id.startswith("clinic_attending_")
        if portal_doctor:
            # 门户患者输入绝不可触发内部医生写操作，也不能切换到其他患者。
            restricted = frozenset({"verify_agent_response", "get_patient_memory_bundle",
                                    "query_verified_pricing_and_inventory", "search_grounded_medical_sop"})
            allowed_tools = restricted if allowed_tools is None else restricted & allowed_tools
        scope = sorted(allowed_tools) if allowed_tools is not None else None
        if saved and saved.get("tool_scope") != scope:
            saved = None

        effective_role: ClinicAgentRole = body.role
        explicit_clear_patient = body.patient_uuid is not None and body.patient_uuid.strip() == ""
        effective_patient = body.patient_uuid.strip() if body.patient_uuid and body.patient_uuid.strip() else None

        if saved and saved.get("role") == effective_role and not explicit_clear_patient:
            if not effective_patient and saved.get("patient_uuid"):
                effective_patient = str(saved["patient_uuid"])

        agent = DentalRoleAgent(
            role=effective_role,
            patient_id_or_uuid=effective_patient,
            operator_id=operator_id,
            tenant_id=tenant_id,
            branch_id=branch_id,
            auto_feedback=body.auto_feedback,
            parent_trace_id=parent_trace_id,
            agent_id=agent_id,
            **({"allowed_tools": allowed_tools} if allowed_tools is not None else {}),
            **({"patient_portal": True} if portal_doctor or operator_id == "CLINIC_FRONT_DESK_APP" else {}),
        )

        if saved:
            same_scope = (
                saved.get("tenant_id", tenant_id) == tenant_id
                and saved.get("branch_id", branch_id) == branch_id
                and saved.get("operator_id", operator_id) == operator_id
                and saved.get("role") == effective_role
                and saved.get("patient_uuid") == agent.patient_uuid
            )
            if same_scope and isinstance(saved.get("history"), list):
                agent.messages.extend(saved["history"])
            else:
                session_id = f"sess_{uuid4().hex[:12]}"
                session_key = _redis_session_key(tenant_id, branch_id, operator_id, session_id)

        result = agent.chat(body.message.strip(), max_tool_rounds=body.max_tool_rounds)

        trimmed = _trim_history_messages(agent.messages)
        _save_session_state(
            session_key,
            {
                "session_id": session_id,
                "tenant_id": tenant_id,
                "branch_id": branch_id,
                "operator_id": operator_id,
                "role": effective_role,
                "patient_uuid": agent.patient_uuid,
                "patient_label": agent.patient_label,
                "history": trimmed[1:],
                "tool_scope": scope,
            },
        )

        payload = {
            "status": "success",
            "session_id": session_id,
            "trace_id": result.trace_id,
            "role": result.role,
            "model": result.model,
            "patient_uuid": result.patient_uuid,
            "patient_label": result.patient_label,
            "reply": result.final_reply,
            "regenerated": result.regenerated,
            "tool_calls": result.tool_calls_log,
            "guardrail_verdict": result.guardrail_verdict,
            "feedback_result": result.feedback_result,
            "token_usage": result.token_usage,
            "memory_latency_ms": result.memory_latency_ms,
            "llm_duration_ms": getattr(result, "llm_duration_ms", 0),
            "total_latency_ms": result.total_latency_ms,
        }
        if idem_key:
            _save_idempotent_turn(idem_key, payload)
        return payload


@router.post("/chat")
def agent_chat(
    body: AgentChatRequest,
    response: Response,
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: OperatorRole | None = Header(default=None, alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_agent_id: str = Header(default="AGENT_RUNTIME_CLIENT", alias="X-Agent-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    """执行一轮受控多步工具调度与后置三道护栏校验的多轮对话。"""
    ctx, principal = resolve_verified_context(
        response=response,
        x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,
        x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,
        x_agent_id=x_agent_id,
        x_api_key=x_api_key,
        authorization=authorization,
        allowed_roles=frozenset({"ADMIN", "DOCTOR", "FRONT_DESK", "CONSULTANT", "SYSTEM"}),
        require_mfa=True,
        mfa_operation="agent:chat",
    )
    if body.role == "DOCTOR" and ctx.operator_role not in ("ADMIN", "DOCTOR", "SYSTEM"):
        raise HTTPException(
            status_code=403,
            detail={
                "status": "denied",
                "error_code": "AGENT_ROLE_ESCALATION_DENIED",
                "message": f"操作角色 {ctx.operator_role} 无权启动医生临床助手 (DOCTOR) 会话",
            },
        )
    try:
        return _run_agent_turn(
            tenant_id=ctx.tenant_id,
            branch_id=ctx.branch_id,
            operator_id="CLINIC_FRONT_DESK_APP" if ctx.agent_id == "CLINIC_FRONT_DESK_APP" else ctx.operator_id,
            body=body,
            allowed_tools=principal.allowed_tools if principal else None,
            parent_trace_id=ctx.trace_id,
            agent_id=ctx.agent_id,
        )
    except PermissionError as exc:
        raise HTTPException(403, "应用缺少对话所需的工具授权") from exc
    except RuntimeError as exc:
        raise HTTPException(
            status_code=503,
            detail={"status": "error", "error_code": "AGENT_LLM_UNAVAILABLE", "message": str(exc)},
        ) from exc


@router.post("/chat/stream")
def agent_chat_stream(
    body: AgentChatRequest,
    response: Response,
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: OperatorRole | None = Header(default=None, alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_agent_id: str = Header(default="AGENT_RUNTIME_STREAM", alias="X-Agent-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> StreamingResponse:
    """标准 SSE 流式接口：依次推送开始状态、5 秒心跳、工具调用轨迹、护栏判定、最终回答与结束信号。"""
    ctx, principal = resolve_verified_context(
        response=response,
        x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,
        x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,
        x_agent_id=x_agent_id,
        x_api_key=x_api_key,
        authorization=authorization,
        allowed_roles=frozenset({"ADMIN", "DOCTOR", "FRONT_DESK", "CONSULTANT", "SYSTEM"}),
        require_mfa=True,
        mfa_operation="agent:chat",
    )
    if body.role == "DOCTOR" and ctx.operator_role not in ("ADMIN", "DOCTOR", "SYSTEM"):
        raise HTTPException(
            status_code=403,
            detail={
                "status": "denied",
                "error_code": "AGENT_ROLE_ESCALATION_DENIED",
                "message": f"操作角色 {ctx.operator_role} 无权启动医生临床助手 (DOCTOR) 会话",
            },
        )

    def _sse(event: str, data: dict[str, Any]) -> str:
        return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"

    future = _turns.submit(
        _run_agent_turn,
        tenant_id=ctx.tenant_id,
        branch_id=ctx.branch_id,
        operator_id="CLINIC_FRONT_DESK_APP" if ctx.agent_id == "CLINIC_FRONT_DESK_APP" else ctx.operator_id,
        body=body,
        allowed_tools=principal.allowed_tools if principal else None,
        parent_trace_id=ctx.trace_id,
        agent_id=ctx.agent_id,
    )

    def _event_gen() -> Iterator[str]:
        yield _sse("status", {"stage": "thinking", "message": "正在组装患者脱敏记忆并规划受控 MCP 工具调用…"})
        try:
            while not wait([future], timeout=5).done:
                yield _sse("status", {"stage": "thinking", "message": "正在核验现行价目与权威临床指南…"})
            turn = future.result()
            for tc in turn["tool_calls"]:
                yield _sse("tool_call", tc)
            yield _sse("guardrail", turn["guardrail_verdict"])
            yield _sse("answer", turn)
            yield _sse("done", {"session_id": turn["session_id"], "trace_id": turn["trace_id"]})
        except Exception as exc:
            logging.getLogger(__name__).error("问答失败 trace_id=%s error=%s", ctx.trace_id, type(exc).__name__)
            yield _sse("error", {"message": "本轮咨询暂时无法完成，请稍后重试。"})

    return StreamingResponse(
        _event_gen(),
        media_type="text/event-stream",
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-store"},
    )


@router.delete("/sessions/{session_id}")
def clear_agent_session(
    session_id: str,
    response: Response,
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: OperatorRole | None = Header(default=None, alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_agent_id: str = Header(default="AGENT_RUNTIME_CLIENT", alias="X-Agent-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    ctx, _ = resolve_verified_context(
        response=response,
        x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,
        x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,
        x_agent_id=x_agent_id,
        x_api_key=x_api_key,
        authorization=authorization,
        allowed_roles=frozenset({"ADMIN", "DOCTOR", "FRONT_DESK", "CONSULTANT", "SYSTEM"}),
        require_mfa=True,
        mfa_operation="agent:chat",
    )
    existed, redis_ok = _delete_session_state(
        _redis_session_key(ctx.tenant_id, ctx.branch_id, ctx.operator_id, session_id)
    )
    if not redis_ok:
        raise HTTPException(
            status_code=503,
            detail={
                "status": "error",
                "error_code": "SESSION_STORE_UNAVAILABLE",
                "message": "Redis 会话存储暂时不可用，无法确认会话已清空，请稍后重试",
            },
        )
    return {"status": "success", "session_id": session_id, "cleared": existed}


def resolve_public_mcp_url() -> str:
    settings = get_settings()
    if settings.public_mcp_base_url.strip():
        return settings.public_mcp_base_url.strip().rstrip("/")
    return f"http://{settings.mcp_host}:{settings.mcp_port}/mcp"


@router.get("/mcp-config")
def get_mcp_connection_config() -> dict[str, Any]:
    """返回标准 MCP 协议 (2026-07-28) Streamable HTTP 与 stdio 一键接入配置模板（仅现代 server/discover 契约）。"""
    settings = get_settings()
    mcp_url = resolve_public_mcp_url()
    modern_meta = {
        "io.modelcontextprotocol/protocolVersion": MCP_PROTOCOL_VERSION,
        "io.modelcontextprotocol/clientCapabilities": {},
        "io.modelcontextprotocol/clientInfo": {"name": "clinic-platform", "version": "2.2.0"},
    }
    return {
        "status": "success",
        "server_name": MCP_SERVER_NAME,
        "server_version": MCP_SERVER_VERSION,
        "protocol_version": MCP_PROTOCOL_VERSION,
        "streamable_http": {
            "url": mcp_url,
            "method": "POST",
            "required_headers": {
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                "MCP-Protocol-Version": MCP_PROTOCOL_VERSION,
                "Mcp-Method": "server/discover",
                "X-Operator-Id": "CS_AGENT_01",
                "X-Operator-Role": "FRONT_DESK",
                "X-API-Key": "<在主控工作台注册应用后获取>",
            },
            "sample_discover": {
                "jsonrpc": "2.0",
                "id": "discover-1",
                "method": "server/discover",
                "params": {"_meta": modern_meta},
            },
            "sample_tools_list": {
                "jsonrpc": "2.0",
                "id": "tools-list-1",
                "method": "tools/list",
                "params": {"_meta": modern_meta},
            },
            "sample_resources_templates": {
                "jsonrpc": "2.0",
                "id": "res-tpl-1",
                "method": "resources/templates/list",
                "params": {"_meta": modern_meta},
            },
            "sample_prompts_list": {
                "jsonrpc": "2.0",
                "id": "prompts-list-1",
                "method": "prompts/list",
                "params": {"_meta": modern_meta},
            },
        },
        "stdio_mcp_json": {
            "mcpServers": {
                "dental-agent-data-hub": {
                    "command": "python",
                    "args": [
                        "-m",
                        "dental_hub.mcp_server.mcp_stdio",
                        "--role",
                        "DOCTOR",
                        "--operator-id",
                        "DOC_MCP_01",
                        "--api-key",
                        "<YOUR_REGISTERED_API_KEY>",
                    ],
                    "env": {"PYTHONPATH": "src"},
                }
            }
        },
        "models": {
            "doctor_model": settings.resolved_doctor_model,
            "front_desk_model": settings.resolved_front_desk_model,
            "embedding_model": settings.resolved_embedding_model,
        },
    }
