"""
标准 MCP (2026-07-28) stdio 服务端入口（可直接配置进 Cursor / Claude Desktop / OpenAI Agents SDK / LangGraph）。
========================================================================================================
强鉴权接入（通过 `--api-key` 或环境变量 `MCP_API_KEY` / `MCP_AUTHORIZATION` 注入凭证，支持 `--role IMAGING` 与 `_meta.traceId` 透传）：
  PYTHONPATH=src python -m dental_hub.mcp_server.mcp_stdio --role DOCTOR --operator-id DOC_MCP_01 --api-key <YOUR_KEY>
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from uuid import uuid4

from dental_hub.config import get_settings
from dental_hub.mcp_server.schemas import OperatorContext, OperatorRole
from .auth_and_quota import enforce_principal_binding, get_auth_registry
from .dispatcher import McpDispatcher
from .gateway import write_mcp_rejection_audit
from .mcp_contract import MCP_ERROR_CODES
from .mcp_protocol import MCP_STATELESS_VERSION


def _build_stdio_context(args: argparse.Namespace) -> OperatorContext:
    settings = get_settings()
    role: OperatorRole = args.role  # type: ignore[assignment]
    return OperatorContext(
        tenant_id=args.tenant_id or settings.default_tenant_id,
        branch_id=args.branch_id or settings.default_branch_id,
        operator_id=args.operator_id,
        operator_role=role,
        agent_id=args.agent_id,
        trace_id=str(uuid4()),
        transport="mcp_stdio",
        mcp_protocol_version=MCP_STATELESS_VERSION,
    )


def _extract_meta_trace(msg: object) -> str | None:
    if not isinstance(msg, dict):
        return None
    params = msg.get("params")
    if not isinstance(params, dict):
        return None
    meta = params.get("_meta")
    if not isinstance(meta, dict):
        return None
    val = meta.get("traceId") or meta.get("io.modelcontextprotocol/traceId")
    return val.strip() if isinstance(val, str) and val.strip() else None


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="口腔医疗 Agent 数据中台标准 MCP (2026-07-28) stdio Server")
    parser.add_argument(
        "--role",
        default=os.getenv("MCP_OPERATOR_ROLE", "DOCTOR"),
        choices=["DOCTOR", "NURSE", "CONSULTANT", "FRONT_DESK", "IMAGING", "ADMIN", "SYSTEM"],
    )
    parser.add_argument("--operator-id", default=os.getenv("MCP_OPERATOR_ID", "STDIO_MCP_OPERATOR"))
    parser.add_argument("--agent-id", default=os.getenv("MCP_AGENT_ID", "EXTERNAL_STDIO_MCP_HOST"))
    parser.add_argument("--tenant-id", default=os.getenv("MCP_TENANT_ID", ""))
    parser.add_argument("--branch-id", default=os.getenv("MCP_BRANCH_ID", ""))
    parser.add_argument("--api-key", default=os.getenv("MCP_API_KEY", ""))
    parser.add_argument("--authorization", default=os.getenv("MCP_AUTHORIZATION", ""))
    args = parser.parse_args(argv)

    base_ctx = _build_stdio_context(args)

    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as exc:
            err = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}}
            sys.stdout.write(json.dumps(err, ensure_ascii=False) + "\n")
            sys.stdout.flush()
            continue

        try:
            principal = get_auth_registry().authenticate_headers(
                x_api_key=(args.api_key or "").strip() or None,
                authorization=(args.authorization or "").strip() or None,
                auth_required=True,
            )
            enforce_principal_binding(
                principal=principal,
                requested_tenant_id=args.tenant_id or None,
                requested_role=base_ctx.operator_role,
                tool_name=None,
            )
            if args.branch_id and args.branch_id != principal.branch_id:
                raise PermissionError("目标门店不在应用凭证授权范围内")
        except Exception:
            raise SystemExit("应用认证或授权失败，请检查 --api-key / MCP_API_KEY 与应用授权范围") from None

        bound_ctx = base_ctx.model_copy(
            update={
                "agent_id": principal.app_id,
                "tenant_id": principal.tenant_id,
                "branch_id": principal.branch_id,
                "operator_id": args.operator_id or principal.app_id,
                "transport": "mcp_stdio",
                "mcp_protocol_version": MCP_STATELESS_VERSION,
            }
        )

        trace_id = _extract_meta_trace(msg) or str(uuid4())
        item_ctx = bound_ctx.model_copy(update={"trace_id": trace_id})
        dispatcher = McpDispatcher(item_ctx, principal, principal.rate_limit_per_minute)
        if not dispatcher.reserve().allowed:
            if isinstance(msg, dict) and "id" in msg:
                rate_err = {
                    "jsonrpc": "2.0",
                    "id": msg.get("id"),
                    "error": {
                        "code": MCP_ERROR_CODES["stdio_rate_limited"],
                        "message": "应用请求超过配额，请稍后重试",
                    },
                }
                sys.stdout.write(json.dumps(rate_err, ensure_ascii=False) + "\n")
                sys.stdout.flush()
            continue

        # 标准 MCP 2026-07-28 stdio 仅允许一行一条单消息，拒绝数组批处理扩展
        if isinstance(msg, list):
            write_mcp_rejection_audit(
                ctx=item_ctx,
                mcp_method="batch",
                error_code=MCP_ERROR_CODES["invalid_request"],
                reason_code="BATCH_REJECTED",
                reason_message="标准 MCP 2026-07-28 stdio 不接受数组批处理请求",
                requested_protocol_version=None,
                version_source="absent",
            )
            err = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {
                    "code": MCP_ERROR_CODES["invalid_request"],
                    "message": "标准 MCP 2026-07-28 stdio 不接受数组批处理请求",
                },
            }
            sys.stdout.write(json.dumps(err, ensure_ascii=False) + "\n")
            sys.stdout.flush()
            continue

        rep = dispatcher.call(msg)
        if rep is not None:
            sys.stdout.write(json.dumps(rep, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
