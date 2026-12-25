from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Header, HTTPException, Response
from pydantic import BaseModel, Field

from dental_hub.mcp_server.auth_and_quota import (
    GatewayAuthError,
    get_auth_registry,
)
from dental_hub.mcp_server.schemas import OperatorRole

from .auth_deps import resolve_verified_context
router=APIRouter()


class RegisterAppRequest(BaseModel):
    app_id: str = Field(..., min_length=2, max_length=64, pattern=r"^[A-Za-z0-9_\-]+$")
    app_name: str = Field(..., min_length=1, max_length=128)
    allowed_roles: list[OperatorRole] = Field(..., min_length=1)
    allowed_tools: list[str] | None = None
    rate_limit_per_minute: int = Field(default=120, ge=1, le=10000)


class IssueTokenRequest(BaseModel):
    expires_in_seconds: int = Field(default=3600, ge=60, le=86400)


@router.get("/governance/apps", tags=["多应用凭证与鉴权"])
def list_registered_apps(
    response: Response,
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: OperatorRole | None = Header(default=None, alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_agent_id: str = Header(default="HTTP_ADMIN_CLIENT", alias="X-Agent-Id"),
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
        allowed_roles=frozenset({"ADMIN"}),
        require_mfa=True,
        mfa_operation="apps:list",
    )
    apps = get_auth_registry().list_apps(tenant_id=ctx.tenant_id)
    return {"status": "success", "count": len(apps), "apps": apps}


@router.post("/governance/apps", tags=["多应用凭证与鉴权"])
def register_agent_app(
    body: RegisterAppRequest,
    response: Response,
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: OperatorRole | None = Header(default=None, alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_agent_id: str = Header(default="HTTP_ADMIN_CLIENT", alias="X-Agent-Id"),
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
        allowed_roles=frozenset({"ADMIN"}),
        require_mfa=True,
        mfa_operation="apps:register",
    )
    created = get_auth_registry().register_app(
        app_id=body.app_id,
        app_name=body.app_name,
        tenant_id=ctx.tenant_id,
        branch_id=ctx.branch_id,
        allowed_roles=list(body.allowed_roles),
        allowed_tools=body.allowed_tools,
        rate_limit_per_minute=body.rate_limit_per_minute,
    )
    return {"status": "success", "app": created}


@router.post("/governance/apps/{app_id}/token", tags=["多应用凭证与鉴权"])
def issue_app_jwt_token(
    app_id: str,
    body: IssueTokenRequest,
    response: Response,
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: OperatorRole | None = Header(default=None, alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_agent_id: str = Header(default="HTTP_ADMIN_CLIENT", alias="X-Agent-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    resolve_verified_context(
        response=response,
        x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,
        x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,
        x_agent_id=x_agent_id,
        x_api_key=x_api_key,
        authorization=authorization,
        allowed_roles=frozenset({"ADMIN"}),
        require_mfa=True,
        mfa_operation="apps:issue_token",
    )
    try:
        token = get_auth_registry().issue_jwt(app_id=app_id, expires_in_seconds=body.expires_in_seconds)
    except GatewayAuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"error_code": exc.code, "message": exc.message}) from exc
    return {"status": "success", "app_id": app_id, "token_type": "Bearer", "access_token": token, "expires_in": body.expires_in_seconds}


@router.delete("/governance/apps/{app_id}", tags=["多应用凭证与鉴权"])
def revoke_agent_app(
    app_id: str,
    response: Response,
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: OperatorRole | None = Header(default=None, alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_agent_id: str = Header(default="HTTP_ADMIN_CLIENT", alias="X-Agent-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    resolve_verified_context(
        response=response,
        x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,
        x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,
        x_agent_id=x_agent_id,
        x_api_key=x_api_key,
        authorization=authorization,
        allowed_roles=frozenset({"ADMIN"}),
        require_mfa=True,
        mfa_operation="apps:revoke",
    )
    if not get_auth_registry().revoke_app(app_id):
        raise HTTPException(status_code=404, detail={"error_code": "APP_NOT_FOUND", "message": f"未找到应用: {app_id}"})
    return {"status": "success", "app_id": app_id, "revoked": True}
