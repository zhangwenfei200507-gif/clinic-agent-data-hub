"""
数据中台员工工号登录、首次开通、门店范围切换与员工管理 REST 路由。
======================================================================
所有浏览器员工认证走同源 HttpOnly Cookie + Redis 可撤销会话 + CSRF 双重防护；
员工管理高风险接口严格要求已核验的 ADMIN 员工会话，并全量写入 staff_auth_audit_log。
"""

from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response, status
from fastapi.responses import RedirectResponse

router = APIRouter()


from . import staff_auth_service as service
from .staff_auth_service import (
    CreateStaffRequest,
    StaffActivateBeginRequest,
    StaffActivateCompleteRequest,
    StaffChangePasswordRequest,
    StaffLoginRequest,
    StaffScopeSwitchRequest,
    UpdateStaffRequest,
)


@router.get("/auth/staff/start", tags=["员工工号认证"])
def staff_auth_start(
    response: Response,
    purpose: Literal["login", "activate"] = Query(default="login"),
    login_hint: str | None = Query(default=None, max_length=64),
    tx_id: str | None = Query(default=None, max_length=128),
) -> dict[str, Any]:
    return service.staff_auth_start(response=response, purpose=purpose, login_hint=login_hint, tx_id=tx_id)


@router.get("/auth/staff/demo-accounts", tags=["员工工号认证"])
def list_demo_staff_accounts(
    response: Response,
    scope: Literal["hub", "clinic"] = Query(default="hub"),
    tenant_id: str | None = Query(default=None, max_length=64),
) -> dict[str, Any]:
    return service.list_demo_staff_accounts(response=response, scope=scope, tenant_id=tenant_id)


@router.post("/auth/staff/login", tags=["员工工号认证"])
def staff_login_local(body: StaffLoginRequest, response: Response) -> dict[str, Any]:
    return service.staff_login_local(body=body, response=response)


@router.get("/auth/staff/callback", tags=["员工工号认证"])
def staff_oidc_callback(
    code: str = Query(..., min_length=1),
    state: str = Query(..., min_length=1),
) -> RedirectResponse:
    return service.staff_oidc_callback(code=code, state=state)


@router.post("/auth/staff/activate/begin", tags=["员工工号认证"])
def staff_activate_begin(body: StaffActivateBeginRequest, response: Response) -> dict[str, Any]:
    return service.staff_activate_begin(body=body, response=response)


@router.post("/auth/staff/activate/complete", tags=["员工工号认证"])
def staff_activate_complete(body: StaffActivateCompleteRequest, response: Response) -> dict[str, Any]:
    return service.staff_activate_complete(body=body, response=response)


@router.get("/auth/staff/session", tags=["员工工号认证"])
def get_staff_session(request: Request, response: Response) -> dict[str, Any]:
    return service.get_staff_session(request=request, response=response)


@router.post("/auth/staff/scope", tags=["员工工号认证"])
def switch_staff_branch_scope(
    body: StaffScopeSwitchRequest,
    request: Request,
    response: Response,
) -> dict[str, Any]:
    return service.switch_staff_branch_scope(body=body, request=request, response=response)


@router.post("/auth/staff/password", tags=["员工工号认证"])
def change_own_staff_password(
    body: StaffChangePasswordRequest,
    request: Request,
    response: Response,
) -> dict[str, Any]:
    return service.change_own_staff_password(body=body, request=request, response=response)


@router.post("/auth/staff/logout", tags=["员工工号认证"])
def staff_logout(request: Request, response: Response) -> dict[str, Any]:
    return service.staff_logout(request=request, response=response)


@router.get("/governance/staff", tags=["员工与权限管理"])
def list_staff_accounts(
    request: Request,
    response: Response,
    role: str | None = Query(default=None, max_length=24),
    status_filter: str | None = Query(default=None, max_length=24),
    keyword: str | None = Query(default=None, max_length=64),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=20, ge=1, le=100),
) -> dict[str, Any]:
    return service.list_staff_accounts(request=request, response=response, role=role, status_filter=status_filter, keyword=keyword, page=page, limit=limit)


@router.post("/governance/staff", status_code=status.HTTP_201_CREATED, tags=["员工与权限管理"])
def create_staff_account(body: CreateStaffRequest, request: Request, response: Response) -> dict[str, Any]:
    return service.create_staff_account(body=body, request=request, response=response)


@router.patch("/governance/staff/{staff_id}", tags=["员工与权限管理"])
def update_staff_account(
    staff_id: UUID,
    body: UpdateStaffRequest,
    request: Request,
    response: Response,
) -> dict[str, Any]:
    return service.update_staff_account(staff_id=staff_id, body=body, request=request, response=response)


@router.post("/governance/staff/{staff_id}/activation-code", tags=["员工与权限管理"])
def reissue_staff_activation_code(
    staff_id: UUID,
    request: Request,
    response: Response,
) -> dict[str, Any]:
    return service.reissue_staff_activation_code(staff_id=staff_id, request=request, response=response)


@router.delete("/governance/staff/{staff_id}/activation-code", tags=["员工与权限管理"])
def revoke_staff_activation_codes(
    staff_id: UUID,
    request: Request,
    response: Response,
) -> dict[str, Any]:
    return service.revoke_staff_activation_codes(staff_id=staff_id, request=request, response=response)


@router.post("/governance/staff/{staff_id}/revoke-sessions", tags=["员工与权限管理"])
def force_revoke_staff_sessions(
    staff_id: UUID,
    request: Request,
    response: Response,
) -> dict[str, Any]:
    return service.force_revoke_staff_sessions(staff_id=staff_id, request=request, response=response)


@router.get("/governance/staff/audit", tags=["员工与权限管理"])
def list_staff_auth_audit(
    request: Request,
    response: Response,
    employee_no: str | None = Query(default=None, max_length=64),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=20, ge=1, le=100),
) -> dict[str, Any]:
    return service.list_staff_auth_audit(request=request, response=response, employee_no=employee_no, page=page, limit=limit)


