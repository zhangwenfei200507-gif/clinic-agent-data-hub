from __future__ import annotations

from contextvars import ContextVar
from uuid import uuid4

from fastapi import HTTPException, Response

from dental_hub.config import get_settings
from dental_hub.mcp_server.auth_and_quota import (
    AgentAppPrincipal,
    GatewayAuthError,
    check_redis_rate_limit,
    enforce_principal_binding,
    get_auth_registry,
)
from dental_hub.mcp_server.schemas import OperatorContext, OperatorRole
from dental_hub.mcp_server.staff_auth import (
    CURRENT_HTTP_REQUEST,
    StaffAuthError,
    StaffPrincipal,
    require_staff_mfa,
    resolve_staff_principal_from_request,
)



CURRENT_STAFF_PRINCIPAL: ContextVar[StaffPrincipal | None] = ContextVar("dental_hub_current_staff_principal", default=None)


def resolve_verified_context(
    *,
    response: Response,
    x_operator_id: str | None = None,
    x_operator_role: OperatorRole | None = None,
    x_tenant_id: str | None = None,
    x_branch_id: str | None = None,
    x_agent_id: str = "HTTP_MCP_CLIENT",
    x_trace_id: str | None = None,
    x_api_key: str | None = None,
    authorization: str | None = None,
    tool_name: str | None = None,
    allowed_roles: frozenset[str] | None = None,
    require_mfa: bool = False,
    mfa_operation: str = "",
    credential_required: bool = False,
    diagnostic: bool = False,
    allow_imaging: bool = False,
) -> tuple[OperatorContext, AgentAppPrincipal | None]:
    """
    全网关统一主体分流入口：
      1. 浏览器员工会话（HttpOnly Cookie + Redis + PG 实时校验 + CSRF）-> 构造 StaffPrincipal，
         角色/租户/当前门店完全由服务端授权决定，忽略客户端可编辑的 X-Operator-* 请求头；
      2. 机器 Agent / MCP 集成凭证（X-API-Key / Bearer JWT）-> 构造 AgentAppPrincipal（不具备员工实名患者访问权）；
      3. 本地开发/测试兼容通道（无 Cookie 无机器凭证且未强制开启鉴权时，须显式传 X-Operator-Id 与 X-Operator-Role）。
    """
    settings = get_settings()
    CURRENT_STAFF_PRINCIPAL.set(None)

    # 通道 A：优先检查同源员工 HttpOnly Cookie 会话
    current_req = CURRENT_HTTP_REQUEST.get()
    staff_principal: StaffPrincipal | None = None
    if current_req is not None:
        try:
            staff_principal = resolve_staff_principal_from_request(
                current_req,
                require_csrf=True,
                require_branch=True,
            )
        except StaffAuthError as exc:
            raise HTTPException(
                status_code=exc.status_code,
                detail={"status": "denied", "error_code": exc.code, "message": exc.message},
            ) from exc

    if staff_principal is not None:
        CURRENT_STAFF_PRINCIPAL.set(staff_principal)
        if staff_principal.role == "IMAGING" and not allow_imaging:
            raise HTTPException(
                status_code=403,
                detail={"status": "denied", "error_code": "IMAGING_WORKSPACE_ONLY",
                        "message": "请在诊所影像工作台操作"},
            )
        if diagnostic and staff_principal.tenant_id!=settings.diagnostics_synthetic_tenant_id:
            raise HTTPException(403,{"error_code":"DIAGNOSTICS_TENANT_FORBIDDEN","message":"仅允许隔离租户"})
        eff_role: OperatorRole = staff_principal.role
        if allowed_roles is not None and eff_role not in allowed_roles:
            raise HTTPException(
                status_code=403,
                detail={
                    "status": "denied",
                    "error_code": "GOVERNANCE_ROLE_DENIED",
                    "message": f"员工 {staff_principal.employee_no}（{eff_role}）无权访问该平台治理接口（仅允许 {sorted(allowed_roles)}）",
                },
            )
        if require_mfa:
            try:
                require_staff_mfa(
                    staff_principal,
                    operation=mfa_operation or (current_req.url.path if current_req is not None else "governance"),
                )
            except StaffAuthError as exc:
                raise HTTPException(
                    status_code=exc.status_code,
                    detail={"status": "denied", "error_code": exc.code, "message": exc.message},
                ) from exc
        eff_tenant = staff_principal.tenant_id
        eff_branch = staff_principal.current_branch_id or settings.default_branch_id
        eff_agent = f"STAFF_CONSOLE:{staff_principal.employee_no}"
        rpm_limit = max(settings.gateway_default_rpm, 180)

        rl = check_redis_rate_limit(tenant_id=eff_tenant, agent_id=eff_agent, limit_per_minute=rpm_limit)
        response.headers["X-RateLimit-Limit"] = str(rl.limit)
        response.headers["X-RateLimit-Remaining"] = str(rl.remaining)
        if not rl.allowed:
            response.headers["Retry-After"] = str(rl.reset_seconds)
            raise HTTPException(
                status_code=429,
                detail={
                    "status": "rate_limited",
                    "error_code": "RATE_LIMIT_EXCEEDED",
                    "message": f"员工会话 {staff_principal.employee_no} 超出每分钟配额上限 ({rl.limit}/min)，请在 {rl.reset_seconds} 秒后重试",
                },
                headers={
                    "X-RateLimit-Limit": str(rl.limit),
                    "X-RateLimit-Remaining": "0",
                    "Retry-After": str(rl.reset_seconds),
                },
            )
        ctx = OperatorContext(
            tenant_id=eff_tenant,
            branch_id=eff_branch,
            operator_id=staff_principal.employee_no,
            operator_role=eff_role,
            agent_id=eff_agent,
            trace_id=(x_trace_id or str(uuid4())).strip(),
        )
        if diagnostic:
            return ctx, AgentAppPrincipal(app_id=eff_agent,app_name="员工诊断会话",tenant_id=eff_tenant,
                branch_id=eff_branch,allowed_roles=frozenset({"ADMIN","DOCTOR","FRONT_DESK"}),allowed_tools=None,
                rate_limit_per_minute=rpm_limit,auth_mode="STAFF_SESSION")
        return ctx, None

    # 通道 B：机器 Agent / MCP 凭证验签（API Key / Bearer JWT）
    registry = get_auth_registry()
    try:
        principal = registry.authenticate_headers(
            x_api_key=x_api_key,
            authorization=authorization,
            auth_required=credential_required or diagnostic or settings.gateway_auth_required,
        )
        if principal is not None:
            req_role = x_operator_role or (sorted(principal.allowed_roles)[0] if principal.allowed_roles else "FRONT_DESK")  # type: ignore[assignment]
            if diagnostic:
                if "ADMIN" not in principal.allowed_roles or req_role!="ADMIN":
                    raise HTTPException(403,{"error_code":"DIAGNOSTICS_ADMIN_REQUIRED","message":"需要诊断管理员权限"})
                if principal.tenant_id!=settings.diagnostics_synthetic_tenant_id:
                    raise HTTPException(403,{"error_code":"DIAGNOSTICS_TENANT_FORBIDDEN","message":"仅允许隔离租户"})
                if x_branch_id and x_branch_id!=principal.branch_id:
                    raise HTTPException(403,{"error_code":"BRANCH_SCOPE_VIOLATION","message":"仅允许当前门店"})
            enforce_principal_binding(
                principal=principal,
                requested_tenant_id=x_tenant_id,
                requested_role=req_role,
                tool_name=tool_name,
            )
            eff_op_role: OperatorRole = req_role  # type: ignore[assignment]
            eff_op_id = (x_operator_id or principal.app_id).strip()
        else:
            if not x_operator_id or not x_operator_role:
                raise HTTPException(
                    status_code=401,
                    detail={
                        "status": "denied",
                        "error_code": "STAFF_AUTH_REQUIRED",
                        "message": "请先使用机构员工工号登录数据中台，或携带有效的应用接入凭证",
                    },
                )
            eff_op_role = x_operator_role
            eff_op_id = x_operator_id.strip()
    except GatewayAuthError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"status": "denied", "error_code": exc.code, "message": exc.message},
        ) from exc

    if allowed_roles is not None and eff_op_role not in allowed_roles:
        raise HTTPException(
            status_code=403,
            detail={
                "status": "denied",
                "error_code": "GOVERNANCE_ROLE_DENIED",
                "message": f"角色 {eff_op_role} 无权访问该平台治理接口（仅允许 {sorted(allowed_roles)}）",
            },
        )

    eff_tenant = principal.tenant_id if principal else (x_tenant_id or settings.default_tenant_id).strip()
    eff_branch = principal.branch_id if principal else (x_branch_id or settings.default_branch_id).strip()
    eff_agent = principal.app_id if principal else x_agent_id.strip()
    rpm_limit = principal.rate_limit_per_minute if principal else settings.gateway_default_rpm

    rl = check_redis_rate_limit(tenant_id=eff_tenant, agent_id=eff_agent, limit_per_minute=rpm_limit)
    response.headers["X-RateLimit-Limit"] = str(rl.limit)
    response.headers["X-RateLimit-Remaining"] = str(rl.remaining)
    if not rl.allowed:
        response.headers["Retry-After"] = str(rl.reset_seconds)
        raise HTTPException(
            status_code=429,
            detail={
                "status": "rate_limited",
                "error_code": "RATE_LIMIT_EXCEEDED",
                "message": f"应用 {eff_agent} 超出每分钟配额上限 ({rl.limit}/min)，请在 {rl.reset_seconds} 秒后重试",
            },
            headers={
                "X-RateLimit-Limit": str(rl.limit),
                "X-RateLimit-Remaining": "0",
                "Retry-After": str(rl.reset_seconds),
            },
        )

    ctx = OperatorContext(
        tenant_id=eff_tenant,
        branch_id=eff_branch,
        operator_id=eff_op_id,
        operator_role=eff_op_role,
        agent_id=eff_agent,
        trace_id=(x_trace_id or str(uuid4())).strip(),
    )
    return ctx, principal
