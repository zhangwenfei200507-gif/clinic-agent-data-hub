"""统一 MCP 控制面分派器：收口 HTTP / stdio / 进程内 Agent / 后台 Worker 四类通道，统一鉴权、配额与审计关联。"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from .auth_and_quota import check_redis_rate_limit
from .gateway import get_gateway
from .mcp_protocol import (
    MCP_STATELESS_VERSION,
    _read_mcp_resource,
    dispatch_mcp_jsonrpc,
    render_managed_prompt,
)
from .schemas import McpTransport, OperatorContext


class McpDispatcher:
    def __init__(self, ctx: OperatorContext, principal: Any = None, rpm: int = 120):
        self.ctx = ctx
        self.principal = principal
        self.rpm = rpm

    @property
    def allowed_tools(self) -> frozenset[str] | None:
        return self.principal.allowed_tools if self.principal else None

    def reserve(self):
        return check_redis_rate_limit(
            tenant_id=self.ctx.tenant_id,
            agent_id=self.ctx.agent_id,
            limit_per_minute=self.rpm,
        )

    def call(
        self,
        item: dict[str, Any],
        headers=None,
        *,
        span_trace_id: str | None = None,
        prevalidated_ctx: OperatorContext | None = None,
    ):
        if prevalidated_ctx is not None:
            call_ctx = prevalidated_ctx.model_copy(update={"trace_id": span_trace_id}) if span_trace_id else prevalidated_ctx
            return dispatch_mcp_jsonrpc(
                item,
                call_ctx,
                headers=headers,
                allowed_tools=self.allowed_tools,
                prevalidated_ctx=call_ctx,
            )
        call_ctx = self.ctx.model_copy(update={"trace_id": span_trace_id}) if span_trace_id else self.ctx
        return dispatch_mcp_jsonrpc(
            item,
            call_ctx,
            headers=headers,
            allowed_tools=self.allowed_tools,
        )

    def dispatch_internal(
        self,
        tool_name: str,
        params: dict[str, Any],
        *,
        parent_trace_id: str | None = None,
        trace_id: str | None = None,
        transport: McpTransport = "internal_mcp",
        allowed_tools: frozenset[str] | None = None,
        db_connection: Any = None,
        feedback_fn: Any = None,
    ) -> dict[str, Any]:
        """进程内内置 Agent 与后台 Worker 统一 MCP 工具调用入口（强制记 transport 与 parent_trace_id）。"""
        eff_allowed = allowed_tools if allowed_tools is not None else self.allowed_tools
        if eff_allowed is not None and tool_name not in eff_allowed:
            return {
                "status": "denied",
                "trace_id": trace_id or self.ctx.trace_id,
                "tool_name": tool_name,
                "latency_ms": 0,
                "guardrail_signal": {
                    "fallback_action": "HARD_BLOCK",
                    "max_relevance_score": 0.0,
                    "authoritative_numbers": [],
                    "flags": ["TOOL_NOT_ALLOWED"],
                },
                "data": {"message": f"应用权限范围未包含工具 {tool_name}"},
            }
        call_ctx = self.ctx.model_copy(
            update={
                "trace_id": trace_id or self.ctx.trace_id or str(uuid4()),
                "parent_trace_id": parent_trace_id or self.ctx.parent_trace_id,
                "transport": transport,
                "mcp_protocol_version": MCP_STATELESS_VERSION,
                "requested_protocol_version": None,
                "negotiated_protocol_version": MCP_STATELESS_VERSION,
                "version_source": "internal_contract",
                "validation_outcome": "accepted",
            }
        )
        return get_gateway().call_tool(
            ctx=call_ctx,
            tool_name=tool_name,
            params=params,
            allowed_tools_scope=eff_allowed,
            db_connection=db_connection,
            feedback_fn=feedback_fn,
        )

    def read_resource_internal(
        self,
        uri: str,
        *,
        parent_trace_id: str | None = None,
        transport: McpTransport = "internal_mcp",
    ) -> dict[str, Any]:
        call_ctx = self.ctx.model_copy(
            update={
                "parent_trace_id": parent_trace_id or self.ctx.parent_trace_id,
                "transport": transport,
                "mcp_protocol_version": MCP_STATELESS_VERSION,
                "requested_protocol_version": None,
                "negotiated_protocol_version": MCP_STATELESS_VERSION,
                "version_source": "internal_contract",
                "validation_outcome": "accepted",
            }
        )
        return _read_mcp_resource(call_ctx, uri, self.allowed_tools)

    def get_prompt_internal(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        return render_managed_prompt(name, arguments)
