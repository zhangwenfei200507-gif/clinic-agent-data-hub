"""
数据中台员工工号登录、首次开通、门店范围切换与员工管理 REST 路由。
======================================================================
所有浏览器员工认证走同源 HttpOnly Cookie + Redis 可撤销会话 + CSRF 双重防护；
员工管理高风险接口严格要求已核验的 ADMIN 员工会话，并全量写入 staff_auth_audit_log。
"""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Literal
from uuid import UUID

from fastapi import HTTPException, Query, Request, Response, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict, Field

from dental_hub.config import get_settings
from dental_hub.db import tenant_connection
from dental_hub.mcp_server.staff_auth import (
    StaffAuthError,
    StaffPrincipal,
    StaffRole,
    build_casdoor_authorize_url,
    build_pkce_s256_pair,
    clear_staff_session_cookies,
    count_active_staff_sessions,
    create_staff_session,
    delete_short_tx,
    delete_staff_session,
    demo_doctor_password_login,
    demo_imaging_password_login,
    demo_staff_password_login,
    exchange_and_verify_casdoor_code,
    generate_activation_code,
    hash_activation_code,
    hash_password,
    load_short_tx,
    require_staff_mfa,
    resolve_staff_principal_from_request,
    revoke_all_staff_sessions,
    save_short_tx,
    set_staff_session_cookies,
    update_session_branch,
    validate_password_strength,
    verify_password,
    write_staff_audit,
)


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, private"
    response.headers["Pragma"] = "no-cache"


def _raise_staff_http(exc: StaffAuthError) -> None:
    raise HTTPException(
        status_code=exc.status_code,
        detail={"status": "denied", "error_code": exc.code, "message": exc.message},
    ) from exc


def _require_staff_session(
    request: Request,
    *,
    require_admin: bool = False,
    require_branch: bool = False,
    require_mfa: bool = False,
    operation: str = "",
) -> StaffPrincipal:
    try:
        principal = resolve_staff_principal_from_request(
            request,
            require_csrf=True,
            require_branch=require_branch,
        )
    except StaffAuthError as exc:
        _raise_staff_http(exc)
    if principal is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"status": "denied", "error_code": "STAFF_AUTH_REQUIRED", "message": "请先使用机构员工工号登录数据中台"},
        )
    if require_admin and principal.role != "ADMIN":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"status": "denied", "error_code": "STAFF_ADMIN_REQUIRED", "message": "仅机构管理员（ADMIN）可执行员工与权限管理操作"},
        )
    if require_mfa:
        try:
            require_staff_mfa(principal, operation=operation or request.url.path)
        except StaffAuthError as exc:
            _raise_staff_http(exc)
    return principal


def _serialize_principal(principal: StaffPrincipal) -> dict[str, Any]:
    settings = get_settings()
    demo_password = demo_staff_password_login(principal)
    diag_allowed = (
        settings.diagnostics_enabled
        and settings.is_synthetic_mode
        and not settings.is_production_env
        and principal.role == "ADMIN"
        and principal.tenant_id == settings.diagnostics_synthetic_tenant_id
    )
    return {
        "staff_id": principal.staff_id,
        "tenant_id": principal.tenant_id,
        "employee_no": principal.employee_no,
        "display_name": principal.display_name,
        "role": principal.role,
        "current_branch_id": principal.current_branch_id,
        "authorized_branches": list(principal.authorized_branches),
        "needs_branch_selection": principal.needs_branch_selection,
        "auth_version": principal.auth_version,
        "mfa_required": False,
        "mfa_enrolled": False,
        "mfa_verified": False,
        "mfa_verified_until": None,
        "mfa_enforced": False,
        "demo_staff_password_login": demo_password,
        "demo_doctor_password_login": demo_doctor_password_login(principal),
        "demo_imaging_password_login": demo_imaging_password_login(principal),
        "auth_source": principal.auth_source,
        "csrf_token": principal.csrf_token,
        "active_sessions_count": count_active_staff_sessions(principal.staff_id),
        "diagnostics_allowed": diag_allowed,
    }


# ---------------------------------------------------------------------------
# 请求模型
# ---------------------------------------------------------------------------




class StaffLoginRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    employee_no: str = Field(..., min_length=2, max_length=64)
    password: str | None = Field(default=None, max_length=128)
    tenant_id: str | None = Field(default=None, max_length=64)


class StaffActivateBeginRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    employee_no: str = Field(..., min_length=2, max_length=64)
    activation_code: str = Field(..., min_length=6, max_length=64)
    tenant_id: str | None = Field(default=None, max_length=64)


class StaffActivateCompleteRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    tx_id: str = Field(..., min_length=8, max_length=128)
    new_password: str = Field(..., min_length=8, max_length=64)
    phone_last4: str | None = Field(default=None, max_length=8)


class StaffScopeSwitchRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    branch_id: str = Field(..., min_length=1, max_length=64)


class StaffChangePasswordRequest(BaseModel):
    old_password: str | None = Field(default=None, min_length=1, max_length=128)
    current_password: str | None = Field(default=None, min_length=1, max_length=128)
    new_password: str = Field(..., min_length=8, max_length=64)


class CreateStaffRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    employee_no: str = Field(..., min_length=2, max_length=64, pattern=r"^[A-Za-z0-9_\-]+$")
    display_name: str = Field(..., min_length=1, max_length=128)
    role: StaffRole
    branch_ids: list[str] = Field(..., min_length=1, max_length=20)
    mfa_required: bool | None = None
    phone_last4: str | None = Field(default=None, max_length=8)
    idp_subject: str | None = Field(default=None, max_length=255)
    issue_activation_code: bool = True


class UpdateStaffRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    display_name: str | None = Field(default=None, min_length=1, max_length=128)
    role: StaffRole | None = None
    status: Literal["ACTIVE", "DISABLED"] | None = None
    branch_ids: list[str] | None = Field(default=None, max_length=20)
    mfa_required: bool | None = None
    phone_last4: str | None = Field(default=None, max_length=8)


def staff_auth_start(
    response: Response,
    purpose: Literal["login", "activate"] = Query(default="login"),
    login_hint: str | None = Query(default=None, max_length=64),
    tx_id: str | None = Query(default=None, max_length=128),
) -> dict[str, Any]:
    """返回当前登录认证模式；若启用 Casdoor OIDC，生成 PKCE S256 + state + nonce 并返回授权地址。"""
    _no_store(response)
    settings = get_settings()
    is_synthetic_dev = settings.demo_login_helpers_enabled
    payload: dict[str, Any] = {
        "status": "success",
        "tenant_id": settings.default_tenant_id,
        "oidc_enabled": bool(settings.staff_oidc_enabled and settings.casdoor_issuer_url.strip()),
        "local_password_enabled": not bool(settings.staff_oidc_enabled and settings.casdoor_issuer_url.strip()),
        "is_synthetic_dev": is_synthetic_dev,
        "mfa_enforced": settings.staff_mfa_enforced,
        "https_enforced": settings.enforce_https,
        "auth_required": settings.gateway_auth_required,
        "authorize_url": None,
    }
    if payload["oidc_enabled"]:
        state = secrets.token_urlsafe(24)
        nonce = secrets.token_urlsafe(24)
        verifier, challenge = build_pkce_s256_pair()
        save_short_tx(
            "oidc",
            state,
            {
                "state": state,
                "nonce": nonce,
                "code_verifier": verifier,
                "purpose": purpose,
                "activation_tx_id": tx_id,
                "tenant_id": settings.default_tenant_id,
            },
            ttl_seconds=600,
        )
        payload["authorize_url"] = build_casdoor_authorize_url(
            purpose=purpose,
            state=state,
            nonce=nonce,
            code_challenge=challenge,
            login_hint=login_hint,
        )
    return payload


def list_demo_staff_accounts(
    response: Response,
    scope: Literal["hub", "clinic"] = Query(default="hub"),
    tenant_id: str | None = Query(default=None, max_length=64),
) -> dict[str, Any]:
    """本地测试专用：返回可选的在岗员工账号目录（支持前端下拉免密直选；客服已全 Agent 化自动隐藏，诊所端不含管理员）。"""
    _no_store(response)
    settings = get_settings()
    if not settings.demo_login_helpers_enabled:
        return {"status": "disabled", "items": []}

    tid = (tenant_id or settings.default_tenant_id).strip()
    allowed_roles = ("DOCTOR", "IMAGING", "NURSE") if scope == "clinic" else ("ADMIN", "DOCTOR", "IMAGING", "NURSE")
    with tenant_connection(tid) as conn:
        rows = conn.execute(
            """
            SELECT s.staff_id, s.employee_no, s.display_name, s.role, s.status,
                   COALESCE(
                     array_agg(m.branch_id ORDER BY m.is_default DESC, m.branch_id ASC)
                     FILTER (WHERE m.branch_id IS NOT NULL AND m.is_active = TRUE),
                     ARRAY[]::text[]
                   ) AS branches
            FROM staff_accounts s
            LEFT JOIN staff_branch_memberships m ON m.staff_id = s.staff_id
            WHERE s.status = 'ACTIVE' AND s.role = ANY(%s)
            GROUP BY s.staff_id
            ORDER BY CASE s.role
                WHEN 'ADMIN' THEN 1
                WHEN 'DOCTOR' THEN 2
                WHEN 'IMAGING' THEN 3
                WHEN 'NURSE' THEN 4
                ELSE 9
            END, s.employee_no ASC
            """,
            (list(allowed_roles),),
        ).fetchall()

    items = [
        {
            "staff_id": str(r["staff_id"]),
            "employee_no": str(r["employee_no"]),
            "display_name": str(r["display_name"]),
            "role": str(r["role"]),
            "branches": [str(b) for b in (r["branches"] or [])],
        }
        for r in rows
    ]
    return {"status": "success", "items": items}


def staff_login_local(body: StaffLoginRequest, response: Response) -> dict[str, Any]:
    """员工工号登录（本地合成模式支持下拉选择免密直登，核验后签发 Redis 可撤销会话与 HttpOnly Cookie）。"""
    _no_store(response)
    settings = get_settings()
    tenant_id = (body.tenant_id or settings.default_tenant_id).strip()
    emp_no = body.employee_no.strip().upper()
    raw_password = (body.password or "").strip()
    allow_passwordless = bool(settings.demo_login_helpers_enabled and not raw_password)

    with tenant_connection(tenant_id) as conn:
        acc = conn.execute(
            """
            SELECT staff_id, tenant_id, employee_no, display_name, role, status,
                   auth_version, password_hash, mfa_required, is_synthetic,
                   (totp_secret_encrypted IS NOT NULL) AS mfa_enrolled
            FROM staff_accounts
            WHERE UPPER(employee_no) = %s
            LIMIT 1
            """,
            (emp_no,),
        ).fetchone()
        if not acc:
            write_staff_audit(
                tenant_id=tenant_id,
                employee_no=emp_no,
                action="STAFF_LOGIN",
                decision="DENY",
                detail={"reason": "EMPLOYEE_NOT_FOUND"},
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"status": "denied", "error_code": "INVALID_STAFF_CREDENTIALS", "message": "工号或密码错误"},
            )

        staff_id = str(acc["staff_id"])
        if acc["status"] == "PENDING":
            write_staff_audit(
                tenant_id=tenant_id,
                staff_id=staff_id,
                employee_no=acc["employee_no"],
                action="STAFF_LOGIN",
                decision="DENY",
                detail={"reason": "ACCOUNT_PENDING_ACTIVATION"},
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "status": "denied",
                    "error_code": "STAFF_ACCOUNT_PENDING",
                    "message": "该工号尚未完成首次开通，请点击「首次开通」并使用管理员发放的开通码激活",
                },
            )
        if acc["status"] != "ACTIVE":
            write_staff_audit(
                tenant_id=tenant_id,
                staff_id=staff_id,
                employee_no=acc["employee_no"],
                action="STAFF_LOGIN",
                decision="DENY",
                detail={"reason": "ACCOUNT_DISABLED"},
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "status": "denied",
                    "error_code": "STAFF_ACCOUNT_DISABLED",
                    "message": "该工号已被机构管理员停用，请联系管理员处理",
                },
            )

        if not allow_passwordless:
            if not raw_password or not verify_password(raw_password, acc["password_hash"]):
                write_staff_audit(
                    tenant_id=tenant_id,
                    staff_id=staff_id,
                    employee_no=acc["employee_no"],
                    action="STAFF_LOGIN",
                    decision="DENY",
                    detail={"reason": "PASSWORD_MISMATCH"},
                )
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail={"status": "denied", "error_code": "INVALID_STAFF_CREDENTIALS", "message": "工号或密码错误"},
                )

        br_rows = conn.execute(
            """
            SELECT branch_id, is_default
            FROM staff_branch_memberships
            WHERE staff_id = %s AND is_active = TRUE
            ORDER BY is_default DESC, branch_id ASC
            """,
            (staff_id,),
        ).fetchall()

    branches = [str(r["branch_id"]) for r in br_rows]
    # 单授权门店自动进入；多授权门店置 None 触发门店选择页；未分配门店也允许进入并提示联系管理员
    initial_branch = branches[0] if len(branches) == 1 else None

    sess = create_staff_session(
        staff_id=staff_id,
        tenant_id=tenant_id,
        employee_no=str(acc["employee_no"]),
        auth_version=int(acc["auth_version"]),
        current_branch_id=initial_branch,
        auth_source="LOCAL_PASSWORD",
        mfa_verified=False,
    )
    set_staff_session_cookies(response, sess)
    write_staff_audit(
        tenant_id=tenant_id,
        staff_id=staff_id,
        employee_no=str(acc["employee_no"]),
        actor_staff_id=staff_id,
        actor_employee_no=str(acc["employee_no"]),
        branch_id=initial_branch,
        action="STAFF_LOGIN",
        decision="ALLOW",
        detail={"authorized_branches_count": len(branches), "auth_source": "LOCAL_PASSWORD"},
    )

    principal = StaffPrincipal(
        staff_id=staff_id,
        tenant_id=tenant_id,
        employee_no=str(acc["employee_no"]),
        display_name=str(acc["display_name"]),
        role=acc["role"],
        current_branch_id=initial_branch,
        authorized_branches=tuple(branches),
        auth_version=int(acc["auth_version"]),
        session_id=sess["session_id"],
        csrf_token=sess["csrf_token"],
        mfa_required=bool(acc["mfa_required"]),
        mfa_verified=False,
        mfa_enrolled=bool(acc["mfa_enrolled"]),
        is_synthetic=bool(acc["is_synthetic"]),
        needs_branch_selection=len(branches) > 1,
        auth_source="LOCAL_PASSWORD",
    )
    return {"status": "success", "authenticated": True, "staff": _serialize_principal(principal)}


def staff_oidc_callback(
    code: str = Query(..., min_length=1),
    state: str = Query(..., min_length=1),
) -> RedirectResponse:
    """标准 Casdoor OIDC 授权码回调（核验 state/nonce/PKCE/issuer/subject 并签发员工 HttpOnly 会话）。"""
    tx = load_short_tx("oidc", state)
    if not tx:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"status": "denied", "error_code": "OIDC_STATE_INVALID", "message": "登录状态已失效或重放，请重新发起登录"},
        )
    delete_short_tx("oidc", state)

    try:
        claims = exchange_and_verify_casdoor_code(
            code=code,
            code_verifier=str(tx["code_verifier"]),
            expected_nonce=str(tx["nonce"]),
        )
    except StaffAuthError as exc:
        _raise_staff_http(exc)

    tenant_id = str(tx["tenant_id"])
    issuer = str(claims.get("iss") or "").rstrip("/")
    subject = str(claims.get("sub") or "")

    with tenant_connection(tenant_id) as conn:
        with conn.transaction():
            acc = conn.execute(
                """
                SELECT staff_id, tenant_id, employee_no, display_name, role, status,
                       auth_version, idp_issuer, idp_subject, mfa_required
                FROM staff_accounts
                WHERE idp_issuer = %s AND idp_subject = %s
                FOR UPDATE
                """,
                (issuer, subject),
            ).fetchone()
            if not acc:
                write_staff_audit(
                    tenant_id=tenant_id,
                    action="STAFF_OIDC_CALLBACK",
                    decision="DENY",
                    detail={"reason": "IDP_SUBJECT_NOT_BOUND"},
                )
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={"status": "denied", "error_code": "STAFF_SUBJECT_UNBOUND", "message": "该外部身份未绑定机构预建工号，禁止登录"},
                )

            staff_id = str(acc["staff_id"])
            if tx.get("purpose") == "activate" and tx.get("activation_tx_id"):
                act_tx = load_short_tx("activate", str(tx["activation_tx_id"]))
                if not act_tx or act_tx.get("staff_id") != staff_id:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail={"status": "denied", "error_code": "ACTIVATION_TX_MISMATCH", "message": "开通事务与身份主体不匹配"},
                    )
                code_row = conn.execute(
                    """
                    SELECT code_id, status, expires_at FROM staff_activation_codes
                    WHERE code_id = %s AND staff_id = %s
                    FOR UPDATE
                    """,
                    (act_tx["code_id"], staff_id),
                ).fetchone()
                if not code_row or code_row["status"] != "ISSUED" or code_row["expires_at"] <= datetime.now(timezone.utc):
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail={"status": "denied", "error_code": "ACTIVATION_CODE_UNAVAILABLE", "message": "开通码已被使用、撤销或过期"},
                    )
                conn.execute(
                    "UPDATE staff_activation_codes SET status = 'CONSUMED', consumed_at = NOW() WHERE code_id = %s",
                    (code_row["code_id"],),
                )
                conn.execute(
                    """
                    UPDATE staff_accounts
                    SET status = 'ACTIVE', activated_at = NOW(), activated_by = 'CASDOOR_OIDC', updated_at = NOW()
                    WHERE staff_id = %s
                    """,
                    (staff_id,),
                )
                delete_short_tx("activate", str(tx["activation_tx_id"]))
            elif acc["status"] != "ACTIVE":
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={"status": "denied", "error_code": "STAFF_ACCOUNT_NOT_ACTIVE", "message": "账号未激活或已停用"},
                )

            br_rows = conn.execute(
                """
                SELECT branch_id, is_default
                FROM staff_branch_memberships
                WHERE staff_id = %s AND is_active = TRUE
                ORDER BY is_default DESC, branch_id ASC
                """,
                (staff_id,),
            ).fetchall()

    branches = [str(r["branch_id"]) for r in br_rows]
    initial_branch = branches[0] if len(branches) == 1 else None
    sess = create_staff_session(
        staff_id=staff_id,
        tenant_id=tenant_id,
        employee_no=str(acc["employee_no"]),
        auth_version=int(acc["auth_version"]),
        current_branch_id=initial_branch,
        auth_source="CASDOOR_OIDC",
        mfa_verified=bool(claims.get("amr") and "mfa" in str(claims.get("amr")).lower()),
    )
    write_staff_audit(
        tenant_id=tenant_id,
        staff_id=staff_id,
        employee_no=str(acc["employee_no"]),
        actor_staff_id=staff_id,
        actor_employee_no=str(acc["employee_no"]),
        branch_id=initial_branch,
        action="STAFF_OIDC_LOGIN",
        decision="ALLOW",
    )
    redirect = RedirectResponse(url="/?page=workbench", status_code=status.HTTP_302_FOUND)
    set_staff_session_cookies(redirect, sess)
    return redirect


def staff_activate_begin(body: StaffActivateBeginRequest, response: Response) -> dict[str, Any]:
    """首次开通第 1 步：校验工号与一次性开通码有效性，签发短期激活事务。"""
    _no_store(response)
    settings = get_settings()
    tenant_id = (body.tenant_id or settings.default_tenant_id).strip()
    emp_no = body.employee_no.strip().upper()
    code_hash = hash_activation_code(tenant_id, emp_no, body.activation_code)

    with tenant_connection(tenant_id) as conn:
        acc = conn.execute(
            """
            SELECT staff_id, employee_no, display_name, role, status, phone_last4, mfa_required
            FROM staff_accounts
            WHERE UPPER(employee_no) = %s
            """,
            (emp_no,),
        ).fetchone()
        if not acc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"status": "not_found", "error_code": "STAFF_NOT_FOUND", "message": "未找到该机构工号，请联系管理员核对"},
            )
        if acc["status"] == "ACTIVE":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"status": "conflict", "error_code": "STAFF_ALREADY_ACTIVE", "message": "该工号已完成开通，请直接返回登录页使用工号登录"},
            )
        if acc["status"] == "DISABLED":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"status": "denied", "error_code": "STAFF_ACCOUNT_DISABLED", "message": "该工号已被停用，请联系机构管理员"},
            )

        code_row = conn.execute(
            """
            SELECT code_id, status, expires_at, issued_by
            FROM staff_activation_codes
            WHERE staff_id = %s AND code_sha256 = %s
            LIMIT 1
            """,
            (acc["staff_id"], code_hash),
        ).fetchone()

        if not code_row:
            write_staff_audit(
                tenant_id=tenant_id,
                staff_id=str(acc["staff_id"]),
                employee_no=acc["employee_no"],
                action="STAFF_ACTIVATE_BEGIN",
                decision="DENY",
                detail={"reason": "INVALID_CODE"},
            )
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"status": "denied", "error_code": "ACTIVATION_CODE_INVALID", "message": "开通码无效，请核对或联系管理员重新发放"},
            )
        if code_row["status"] == "CONSUMED":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"status": "denied", "error_code": "ACTIVATION_CODE_CONSUMED", "message": "该开通码已被使用，请直接登录或联系管理员"},
            )
        if code_row["status"] == "REVOKED":
            raise HTTPException(
                status_code=status.HTTP_410_GONE,
                detail={"status": "denied", "error_code": "ACTIVATION_CODE_REVOKED", "message": "该开通码已被管理员撤销（可能已重发新码），请联系管理员获取最新开通码"},
            )
        if code_row["expires_at"] <= datetime.now(timezone.utc):
            conn.execute(
                "UPDATE staff_activation_codes SET status = 'EXPIRED' WHERE code_id = %s AND status = 'ISSUED'",
                (code_row["code_id"],),
            )
            raise HTTPException(
                status_code=status.HTTP_410_GONE,
                detail={"status": "denied", "error_code": "ACTIVATION_CODE_EXPIRED", "message": "该开通码已过期（超过 24 小时），请联系管理员重新发放"},
            )

        br_rows = conn.execute(
            "SELECT branch_id FROM staff_branch_memberships WHERE staff_id = %s AND is_active = TRUE ORDER BY branch_id ASC",
            (acc["staff_id"],),
        ).fetchall()

    tx_id = f"acttx_{secrets.token_urlsafe(24)}"
    save_short_tx(
        "activate",
        tx_id,
        {
            "tx_id": tx_id,
            "tenant_id": tenant_id,
            "staff_id": str(acc["staff_id"]),
            "employee_no": str(acc["employee_no"]),
            "code_id": str(code_row["code_id"]),
            "issued_by": str(code_row["issued_by"]),
        },
        ttl_seconds=600,
    )
    write_staff_audit(
        tenant_id=tenant_id,
        staff_id=str(acc["staff_id"]),
        employee_no=str(acc["employee_no"]),
        action="STAFF_ACTIVATE_BEGIN",
        decision="ALLOW",
    )
    return {
        "status": "success",
        "tx_id": tx_id,
        "employee_no": acc["employee_no"],
        "display_name": acc["display_name"],
        "role": acc["role"],
        "authorized_branches": [str(r["branch_id"]) for r in br_rows],
        "phone_last4": acc["phone_last4"],
        "mfa_required": bool(acc["mfa_required"]),
        "expires_in_seconds": 600,
    }


def staff_activate_complete(body: StaffActivateCompleteRequest, response: Response) -> dict[str, Any]:
    """
    首次开通第 2 步：单事务 FOR UPDATE 原子消费开通码并设置初始密码、置账号为 ACTIVE。
    并发重复提交时仅有 1 次成功，其余立即 409 拒绝。
    """
    _no_store(response)
    try:
        validate_password_strength(body.new_password)
    except StaffAuthError as exc:
        _raise_staff_http(exc)

    tx = load_short_tx("activate", body.tx_id)
    if not tx:
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail={"status": "denied", "error_code": "ACTIVATION_TX_EXPIRED", "message": "开通验证已超时，请重新输入工号与开通码"},
        )

    tenant_id = str(tx["tenant_id"])
    staff_id = str(tx["staff_id"])
    code_id = str(tx["code_id"])
    pw_hash = hash_password(body.new_password)

    with tenant_connection(tenant_id) as conn:
        with conn.transaction():
            acc = conn.execute(
                """
                SELECT staff_id, employee_no, display_name, role, status, auth_version, phone_last4, mfa_required,
                       (totp_secret_encrypted IS NOT NULL) AS mfa_enrolled
                FROM staff_accounts
                WHERE staff_id = %s
                FOR UPDATE
                """,
                (staff_id,),
            ).fetchone()
            code_row = conn.execute(
                """
                SELECT code_id, status, expires_at, issued_by
                FROM staff_activation_codes
                WHERE code_id = %s AND staff_id = %s
                FOR UPDATE
                """,
                (code_id, staff_id),
            ).fetchone()

            if not acc or acc["status"] != "PENDING":
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={"status": "conflict", "error_code": "STAFF_ALREADY_ACTIVATED", "message": "该工号已激活或状态已变更，无法重复开通"},
                )
            if not code_row or code_row["status"] != "ISSUED":
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={"status": "conflict", "error_code": "ACTIVATION_CODE_ALREADY_USED", "message": "开通码已被消费或撤销，无法重复使用"},
                )
            if code_row["expires_at"] <= datetime.now(timezone.utc):
                conn.execute("UPDATE staff_activation_codes SET status = 'EXPIRED' WHERE code_id = %s", (code_id,))
                raise HTTPException(
                    status_code=status.HTTP_410_GONE,
                    detail={"status": "denied", "error_code": "ACTIVATION_CODE_EXPIRED", "message": "开通码已过期，请联系管理员重发"},
                )
            if acc["phone_last4"] and body.phone_last4 and body.phone_last4.strip() != str(acc["phone_last4"]).strip():
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail={"status": "denied", "error_code": "PHONE_LAST4_MISMATCH", "message": "预留手机号后 4 位核验不匹配"},
                )

            # 原子消费开通码 + 激活账号
            conn.execute(
                "UPDATE staff_activation_codes SET status = 'CONSUMED', consumed_at = NOW() WHERE code_id = %s",
                (code_id,),
            )
            conn.execute(
                """
                UPDATE staff_accounts
                SET status = 'ACTIVE',
                    password_hash = %s,
                    activated_at = NOW(),
                    activated_by = %s,
                    updated_at = NOW()
                WHERE staff_id = %s
                """,
                (pw_hash, str(code_row["issued_by"]), staff_id),
            )
            br_rows = conn.execute(
                """
                SELECT branch_id, is_default
                FROM staff_branch_memberships
                WHERE staff_id = %s AND is_active = TRUE
                ORDER BY is_default DESC, branch_id ASC
                """,
                (staff_id,),
            ).fetchall()

    delete_short_tx("activate", body.tx_id)
    branches = [str(r["branch_id"]) for r in br_rows]
    initial_branch = branches[0] if len(branches) == 1 else None
    sess = create_staff_session(
        staff_id=staff_id,
        tenant_id=tenant_id,
        employee_no=str(acc["employee_no"]),
        auth_version=int(acc["auth_version"]),
        current_branch_id=initial_branch,
        auth_source="LOCAL_PASSWORD",
        mfa_verified=False,
    )
    set_staff_session_cookies(response, sess)
    write_staff_audit(
        tenant_id=tenant_id,
        staff_id=staff_id,
        employee_no=str(acc["employee_no"]),
        actor_staff_id=staff_id,
        actor_employee_no=str(acc["employee_no"]),
        branch_id=initial_branch,
        action="STAFF_ACTIVATE_COMPLETE",
        decision="ALLOW",
        detail={"issued_by": str(code_row["issued_by"])},
    )

    principal = StaffPrincipal(
        staff_id=staff_id,
        tenant_id=tenant_id,
        employee_no=str(acc["employee_no"]),
        display_name=str(acc["display_name"]),
        role=acc["role"],
        current_branch_id=initial_branch,
        authorized_branches=tuple(branches),
        auth_version=int(acc["auth_version"]),
        session_id=sess["session_id"],
        csrf_token=sess["csrf_token"],
        mfa_required=bool(acc["mfa_required"]),
        mfa_verified=False,
        mfa_enrolled=bool(acc["mfa_enrolled"]),
        needs_branch_selection=len(branches) > 1,
        auth_source="LOCAL_PASSWORD",
    )
    return {"status": "success", "authenticated": True, "staff": _serialize_principal(principal)}


def get_staff_session(request: Request, response: Response) -> dict[str, Any]:
    """查询当前浏览器员工会话（未登录或失效时返回 authenticated: false，绝不伪造登录态）。"""
    _no_store(response)
    try:
        principal = resolve_staff_principal_from_request(request, require_csrf=False, require_branch=False)
    except StaffAuthError as exc:
        clear_staff_session_cookies(response)
        return {
            "status": "unauthenticated",
            "authenticated": False,
            "reason_code": exc.code,
            "message": exc.message,
            "staff": None,
        }
    if principal is None:
        return {"status": "unauthenticated", "authenticated": False, "staff": None}
    return {"status": "success", "authenticated": True, "staff": _serialize_principal(principal)}


def switch_staff_branch_scope(
    body: StaffScopeSwitchRequest,
    request: Request,
    response: Response,
) -> dict[str, Any]:
    """切换员工当前工作门店（服务端严格核验该门店位于授权成员关系表内并更新 Redis 会话）。"""
    _no_store(response)
    principal = _require_staff_session(request, require_admin=False, require_branch=False)
    try:
        updated = update_session_branch(principal, body.branch_id)
    except StaffAuthError as exc:
        _raise_staff_http(exc)
    return {"status": "success", "staff": _serialize_principal(updated)}


def change_own_staff_password(
    body: StaffChangePasswordRequest,
    request: Request,
    response: Response,
) -> dict[str, Any]:
    """当前员工自助修改登录密码（校验旧密码 + 自增 auth_version 并吊销其他设备会话）。"""
    _no_store(response)
    principal = _require_staff_session(request, require_admin=False, require_branch=False)
    try:
        validate_password_strength(body.new_password)
    except StaffAuthError as exc:
        _raise_staff_http(exc)

    old_pwd = (body.current_password or body.old_password or "").strip()
    if not old_pwd:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"status": "validation_error", "error_code": "OLD_PASSWORD_REQUIRED", "message": "请输入当前登录密码"},
        )
    with tenant_connection(principal.tenant_id) as conn:
        with conn.transaction():
            row = conn.execute(
                "SELECT password_hash, auth_version FROM staff_accounts WHERE staff_id = %s FOR UPDATE",
                (principal.staff_id,),
            ).fetchone()
            if not row or not verify_password(old_pwd, row["password_hash"]):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail={"status": "denied", "error_code": "OLD_PASSWORD_INVALID", "message": "当前密码核验失败"},
                )
            new_ver = int(row["auth_version"]) + 1
            conn.execute(
                """
                UPDATE staff_accounts
                SET password_hash = %s, auth_version = %s, updated_at = NOW()
                WHERE staff_id = %s
                """,
                (hash_password(body.new_password), new_ver, principal.staff_id),
            )

    # 吊销其他所有旧会话，并为当前浏览器签发新版本会话 Cookie
    revoked_others = revoke_all_staff_sessions(principal.staff_id)
    new_sess = create_staff_session(
        staff_id=principal.staff_id,
        tenant_id=principal.tenant_id,
        employee_no=principal.employee_no,
        auth_version=new_ver,
        current_branch_id=principal.current_branch_id,
        auth_source=principal.auth_source,
        mfa_verified=principal.mfa_verified,
    )
    set_staff_session_cookies(response, new_sess)
    write_staff_audit(
        tenant_id=principal.tenant_id,
        staff_id=principal.staff_id,
        employee_no=principal.employee_no,
        actor_staff_id=principal.staff_id,
        actor_employee_no=principal.employee_no,
        branch_id=principal.current_branch_id,
        action="STAFF_PASSWORD_CHANGE",
        decision="ALLOW",
        detail={"revoked_sessions": revoked_others, "new_auth_version": new_ver},
    )
    updated_principal = StaffPrincipal(
        **{
            **principal.__dict__,
            "auth_version": new_ver,
            "session_id": new_sess["session_id"],
            "csrf_token": new_sess["csrf_token"],
        }
    )
    return {
        "status": "success",
        "revoked_other_sessions": max(0, revoked_others - 1),
        "staff": _serialize_principal(updated_principal),
    }


def staff_logout(request: Request, response: Response) -> dict[str, Any]:
    """退出当前员工会话：服务端删除 Redis 会话并清除 HttpOnly Cookie。"""
    _no_store(response)
    try:
        principal = resolve_staff_principal_from_request(request, require_csrf=True, require_branch=False)
    except StaffAuthError as exc:
        # 会话已失效也顺手清理浏览器残余 Cookie
        if exc.status_code == 401:
            clear_staff_session_cookies(response)
            return {"status": "success", "logged_out": True}
        _raise_staff_http(exc)

    if principal is not None:
        delete_staff_session(principal.session_id, principal.staff_id)
        write_staff_audit(
            tenant_id=principal.tenant_id,
            staff_id=principal.staff_id,
            employee_no=principal.employee_no,
            actor_staff_id=principal.staff_id,
            actor_employee_no=principal.employee_no,
            branch_id=principal.current_branch_id,
            action="STAFF_LOGOUT",
            decision="ALLOW",
        )
    clear_staff_session_cookies(response)
    return {"status": "success", "logged_out": True}


def list_staff_accounts(
    request: Request,
    response: Response,
    role: str | None = Query(default=None, max_length=24),
    status_filter: str | None = Query(default=None, max_length=24),
    keyword: str | None = Query(default=None, max_length=64),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=20, ge=1, le=100),
) -> dict[str, Any]:
    _no_store(response)
    admin = _require_staff_session(request, require_admin=True, require_mfa=True, operation="staff:list")
    offset = (page - 1) * limit

    with tenant_connection(admin.tenant_id) as conn:
        where_parts = ["1=1"]
        params: list[Any] = []
        if role and role.upper() != "ALL":
            where_parts.append("role = %s")
            params.append(role.strip().upper())
        if status_filter and status_filter.upper() != "ALL":
            where_parts.append("status = %s")
            params.append(status_filter.strip().upper())
        if keyword and keyword.strip():
            pat = f"%{keyword.strip()}%"
            where_parts.append("(employee_no ILIKE %s OR display_name ILIKE %s)")
            params.extend([pat, pat])
        where_sql = " AND ".join(where_parts)

        total = int(
            conn.execute(f"SELECT COUNT(*) AS cnt FROM staff_accounts WHERE {where_sql}", tuple(params)).fetchone()["cnt"]
            or 0
        )
        rows = conn.execute(
            f"""
            SELECT staff_id, tenant_id, employee_no, display_name, role, status,
                   auth_version, mfa_required, (totp_secret_encrypted IS NOT NULL) AS mfa_enrolled,
                   mfa_enrolled_at, phone_last4, is_synthetic,
                   activated_at, activated_by, created_by, created_at, updated_at
            FROM staff_accounts
            WHERE {where_sql}
            ORDER BY CASE status WHEN 'ACTIVE' THEN 0 WHEN 'PENDING' THEN 1 ELSE 2 END, employee_no ASC
            LIMIT %s OFFSET %s
            """,
            tuple(params + [limit, offset]),
        ).fetchall()

        staff_ids = [str(r["staff_id"]) for r in rows]
        br_map: dict[str, list[str]] = {}
        code_map: dict[str, dict[str, Any]] = {}
        if staff_ids:
            br_rows = conn.execute(
                """
                SELECT staff_id, branch_id
                FROM staff_branch_memberships
                WHERE staff_id = ANY(%s::uuid[]) AND is_active = TRUE
                ORDER BY is_default DESC, branch_id ASC
                """,
                (staff_ids,),
            ).fetchall()
            for br in br_rows:
                br_map.setdefault(str(br["staff_id"]), []).append(str(br["branch_id"]))

            code_rows = conn.execute(
                """
                SELECT DISTINCT ON (staff_id) staff_id, code_id, status, issued_by, issued_at, expires_at
                FROM staff_activation_codes
                WHERE staff_id = ANY(%s::uuid[])
                ORDER BY staff_id, issued_at DESC
                """,
                (staff_ids,),
            ).fetchall()
            for cr in code_rows:
                code_map[str(cr["staff_id"])] = {
                    "code_id": str(cr["code_id"]),
                    "status": cr["status"],
                    "issued_by": cr["issued_by"],
                    "issued_at": cr["issued_at"].isoformat() if cr["issued_at"] else None,
                    "expires_at": cr["expires_at"].isoformat() if cr["expires_at"] else None,
                }

    items = []
    for r in rows:
        sid = str(r["staff_id"])
        items.append(
            {
                "staff_id": sid,
                "employee_no": r["employee_no"],
                "display_name": r["display_name"],
                "role": r["role"],
                "status": r["status"],
                "auth_version": int(r["auth_version"]),
                "mfa_required": bool(r["mfa_required"]),
                "mfa_enrolled": bool(r["mfa_enrolled"]),
                "mfa_enrolled_at": r["mfa_enrolled_at"].isoformat() if r["mfa_enrolled_at"] else None,
                "phone_last4": r["phone_last4"],
                "is_synthetic": bool(r["is_synthetic"]),
                "authorized_branches": br_map.get(sid, []),
                "active_sessions_count": count_active_staff_sessions(sid),
                "latest_activation_code": code_map.get(sid),
                "activated_at": r["activated_at"].isoformat() if r["activated_at"] else None,
                "created_at": r["created_at"].isoformat() if r["created_at"] else None,
                "updated_at": r["updated_at"].isoformat() if r["updated_at"] else None,
            }
        )

    return {
        "status": "success",
        "total": total,
        "page": page,
        "page_size": limit,
        "total_pages": max(1, (total + limit - 1) // limit),
        "items": items,
    }


def create_staff_account(body: CreateStaffRequest, request: Request, response: Response) -> dict[str, Any]:
    """机构管理员预建 PENDING 员工账号、配置岗位与授权门店，并签发一次性 24h 开通码。"""
    _no_store(response)
    admin = _require_staff_session(request, require_admin=True, require_mfa=True, operation="staff:create")
    settings = get_settings()
    emp_no = body.employee_no.strip().upper()
    branches = sorted({b.strip() for b in body.branch_ids if b and b.strip()})
    if not branches:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"status": "validation_error", "error_code": "BRANCHES_REQUIRED", "message": "至少需要配置一个授权门店"},
        )

    mfa_flag = False
    raw_code: str | None = None
    expires_at: datetime | None = None

    with tenant_connection(admin.tenant_id) as conn:
        with conn.transaction():
            dup = conn.execute(
                "SELECT 1 FROM staff_accounts WHERE UPPER(employee_no) = %s LIMIT 1",
                (emp_no,),
            ).fetchone()
            if dup:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={"status": "conflict", "error_code": "EMPLOYEE_NO_EXISTS", "message": f"工号 {emp_no} 在当前机构中已存在"},
                )

            idp_issuer = settings.casdoor_issuer_url.rstrip("/") if (body.idp_subject and settings.casdoor_issuer_url) else None
            row = conn.execute(
                """
                INSERT INTO staff_accounts (
                    tenant_id, employee_no, display_name, role, status,
                    auth_version, idp_issuer, idp_subject, mfa_required, phone_last4,
                    is_synthetic, created_by
                ) VALUES (
                    %s, %s, %s, %s, 'PENDING',
                    1, %s, %s, %s, %s,
                    %s, %s
                ) RETURNING staff_id
                """,
                (
                    admin.tenant_id,
                    emp_no,
                    body.display_name.strip(),
                    body.role,
                    idp_issuer,
                    body.idp_subject.strip() if body.idp_subject else None,
                    mfa_flag,
                    body.phone_last4.strip() if body.phone_last4 else None,
                    settings.is_synthetic_mode,
                    admin.employee_no,
                ),
            ).fetchone()
            staff_id = str(row["staff_id"])

            for idx, br in enumerate(branches):
                conn.execute(
                    """
                    INSERT INTO staff_branch_memberships (
                        tenant_id, staff_id, branch_id, is_default, is_active, granted_by
                    ) VALUES (%s, %s, %s, %s, TRUE, %s)
                    """,
                    (admin.tenant_id, staff_id, br, idx == 0, admin.employee_no),
                )

            if body.issue_activation_code:
                raw_code = generate_activation_code()
                expires_at = datetime.now(timezone.utc) + timedelta(hours=settings.staff_activation_ttl_hours)
                conn.execute(
                    """
                    INSERT INTO staff_activation_codes (
                        tenant_id, staff_id, employee_no, code_sha256, status, issued_by, expires_at
                    ) VALUES (%s, %s, %s, %s, 'ISSUED', %s, %s)
                    """,
                    (
                        admin.tenant_id,
                        staff_id,
                        emp_no,
                        hash_activation_code(admin.tenant_id, emp_no, raw_code),
                        admin.employee_no,
                        expires_at,
                    ),
                )

    write_staff_audit(
        tenant_id=admin.tenant_id,
        staff_id=staff_id,
        employee_no=emp_no,
        actor_staff_id=admin.staff_id,
        actor_employee_no=admin.employee_no,
        branch_id=admin.current_branch_id,
        action="STAFF_CREATE",
        target_ref=emp_no,
        decision="ALLOW",
        detail={"role": body.role, "branches": branches, "issued_code": bool(raw_code)},
    )
    return {
        "status": "success",
        "staff_id": staff_id,
        "employee_no": emp_no,
        "display_name": body.display_name.strip(),
        "role": body.role,
        "account_status": "PENDING",
        "authorized_branches": branches,
        "one_time_activation_code": raw_code,
        "activation_expires_at": expires_at.isoformat() if expires_at else None,
    }


def update_staff_account(
    staff_id: UUID,
    body: UpdateStaffRequest,
    request: Request,
    response: Response,
) -> dict[str, Any]:
    """修改员工岗位、授权门店、停用/恢复账号；角色/门店/状态变更自动递增 auth_version 并吊销旧会话。"""
    _no_store(response)
    admin = _require_staff_session(request, require_admin=True, require_mfa=True, operation="staff:update")
    target_sid = str(staff_id)

    if target_sid == admin.staff_id and body.status == "DISABLED":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"status": "denied", "error_code": "CANNOT_DISABLE_SELF", "message": "不能停用当前正在登录的管理员自身账号"},
        )

    bump_auth_version = False
    revoked_sessions = 0
    with tenant_connection(admin.tenant_id) as conn:
        with conn.transaction():
            cur = conn.execute(
                """
                SELECT staff_id, employee_no, display_name, role, status, auth_version, mfa_required, phone_last4
                FROM staff_accounts
                WHERE staff_id = %s
                FOR UPDATE
                """,
                (target_sid,),
            ).fetchone()
            if not cur:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail={"status": "not_found", "error_code": "STAFF_NOT_FOUND", "message": "未找到目标员工账号"},
                )

            new_name = body.display_name.strip() if body.display_name is not None else cur["display_name"]
            new_role = body.role if body.role is not None else cur["role"]
            new_status = body.status if body.status is not None else cur["status"]
            new_mfa = body.mfa_required if body.mfa_required is not None else bool(cur["mfa_required"])
            new_mfa = new_mfa or new_role == "IMAGING"
            new_phone4 = body.phone_last4.strip() if body.phone_last4 is not None else cur["phone_last4"]

            if new_role != cur["role"] or new_status != cur["status"] or new_mfa != cur["mfa_required"]:
                bump_auth_version = True

            if body.branch_ids is not None:
                new_branches = sorted({b.strip() for b in body.branch_ids if b and b.strip()})
                old_rows = conn.execute(
                    "SELECT branch_id FROM staff_branch_memberships WHERE staff_id = %s AND is_active = TRUE",
                    (target_sid,),
                ).fetchall()
                old_branches = sorted(str(r["branch_id"]) for r in old_rows)
                if new_branches != old_branches:
                    bump_auth_version = True
                    conn.execute("DELETE FROM staff_branch_memberships WHERE staff_id = %s", (target_sid,))
                    for idx, br in enumerate(new_branches):
                        conn.execute(
                            """
                            INSERT INTO staff_branch_memberships (
                                tenant_id, staff_id, branch_id, is_default, is_active, granted_by
                            ) VALUES (%s, %s, %s, %s, TRUE, %s)
                            """,
                            (admin.tenant_id, target_sid, br, idx == 0, admin.employee_no),
                        )

            new_ver = int(cur["auth_version"]) + (1 if bump_auth_version else 0)
            conn.execute(
                """
                UPDATE staff_accounts
                SET display_name = %s, role = %s, status = %s, auth_version = %s,
                    mfa_required = %s, phone_last4 = %s, updated_at = NOW()
                WHERE staff_id = %s
                """,
                (new_name, new_role, new_status, new_ver, new_mfa, new_phone4, target_sid),
            )

    if bump_auth_version:
        keep_sid = admin.session_id if (target_sid == admin.staff_id and new_status == "ACTIVE") else None
        revoked_sessions = revoke_all_staff_sessions(target_sid, keep_session_id=keep_sid)

    write_staff_audit(
        tenant_id=admin.tenant_id,
        staff_id=target_sid,
        employee_no=str(cur["employee_no"]),
        actor_staff_id=admin.staff_id,
        actor_employee_no=admin.employee_no,
        branch_id=admin.current_branch_id,
        action="STAFF_UPDATE",
        target_ref=str(cur["employee_no"]),
        decision="ALLOW",
        detail={
            "role": new_role,
            "status": new_status,
            "branches": body.branch_ids,
            "auth_version": new_ver,
            "revoked_sessions": revoked_sessions,
        },
    )
    return {
        "status": "success",
        "staff_id": target_sid,
        "employee_no": cur["employee_no"],
        "role": new_role,
        "account_status": new_status,
        "auth_version": new_ver,
        "revoked_sessions": revoked_sessions,
    }


def reissue_staff_activation_code(
    staff_id: UUID,
    request: Request,
    response: Response,
) -> dict[str, Any]:
    """重发一次性开通码：单事务立即撤销该员工所有旧未消费开通码并签发新码（仅本次明文展示）。"""
    _no_store(response)
    admin = _require_staff_session(request, require_admin=True, require_mfa=True, operation="staff:reissue_code")
    settings = get_settings()
    target_sid = str(staff_id)

    raw_code = generate_activation_code()
    expires_at = datetime.now(timezone.utc) + timedelta(hours=settings.staff_activation_ttl_hours)

    with tenant_connection(admin.tenant_id) as conn:
        with conn.transaction():
            acc = conn.execute(
                "SELECT staff_id, employee_no, status FROM staff_accounts WHERE staff_id = %s FOR UPDATE",
                (target_sid,),
            ).fetchone()
            if not acc:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail={"status": "not_found", "error_code": "STAFF_NOT_FOUND", "message": "未找到目标员工账号"},
                )
            if acc["status"] == "DISABLED":
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail={"status": "denied", "error_code": "STAFF_DISABLED", "message": "已停用账号不可发放开通码，请先恢复账号状态"},
                )

            revoked_old = conn.execute(
                """
                UPDATE staff_activation_codes
                SET status = 'REVOKED', revoked_at = NOW(), revoked_reason = 'REISSUED_BY_ADMIN'
                WHERE staff_id = %s AND status = 'ISSUED'
                """,
                (target_sid,),
            ).rowcount

            # 若账号为已激活但管理员主动重发开通码（如密码遗忘/重置），同步切回 PENDING 并吊销旧会话
            if acc["status"] == "ACTIVE":
                conn.execute(
                    "UPDATE staff_accounts SET status = 'PENDING', password_hash = NULL, auth_version = auth_version + 1, updated_at = NOW() WHERE staff_id = %s",
                    (target_sid,),
                )
                revoke_all_staff_sessions(target_sid)

            conn.execute(
                """
                INSERT INTO staff_activation_codes (
                    tenant_id, staff_id, employee_no, code_sha256, status, issued_by, expires_at
                ) VALUES (%s, %s, %s, %s, 'ISSUED', %s, %s)
                """,
                (
                    admin.tenant_id,
                    target_sid,
                    acc["employee_no"],
                    hash_activation_code(admin.tenant_id, str(acc["employee_no"]), raw_code),
                    admin.employee_no,
                    expires_at,
                ),
            )

    write_staff_audit(
        tenant_id=admin.tenant_id,
        staff_id=target_sid,
        employee_no=str(acc["employee_no"]),
        actor_staff_id=admin.staff_id,
        actor_employee_no=admin.employee_no,
        branch_id=admin.current_branch_id,
        action="STAFF_ACTIVATION_CODE_REISSUE",
        target_ref=str(acc["employee_no"]),
        decision="ALLOW",
        detail={"revoked_old_codes": int(revoked_old or 0)},
    )
    return {
        "status": "success",
        "staff_id": target_sid,
        "employee_no": acc["employee_no"],
        "revoked_old_codes": int(revoked_old or 0),
        "one_time_activation_code": raw_code,
        "activation_expires_at": expires_at.isoformat(),
    }


def revoke_staff_activation_codes(
    staff_id: UUID,
    request: Request,
    response: Response,
) -> dict[str, Any]:
    """主动撤销目标员工尚未使用的开通码。"""
    _no_store(response)
    admin = _require_staff_session(request, require_admin=True, require_mfa=True, operation="staff:revoke_code")
    target_sid = str(staff_id)

    with tenant_connection(admin.tenant_id) as conn:
        with conn.transaction():
            acc = conn.execute(
                "SELECT employee_no FROM staff_accounts WHERE staff_id = %s",
                (target_sid,),
            ).fetchone()
            if not acc:
                raise HTTPException(status_code=404, detail={"status": "not_found", "error_code": "STAFF_NOT_FOUND", "message": "未找到员工"})
            cnt = conn.execute(
                """
                UPDATE staff_activation_codes
                SET status = 'REVOKED', revoked_at = NOW(), revoked_reason = 'REVOKED_BY_ADMIN'
                WHERE staff_id = %s AND status = 'ISSUED'
                """,
                (target_sid,),
            ).rowcount

    write_staff_audit(
        tenant_id=admin.tenant_id,
        staff_id=target_sid,
        employee_no=str(acc["employee_no"]),
        actor_staff_id=admin.staff_id,
        actor_employee_no=admin.employee_no,
        action="STAFF_ACTIVATION_CODE_REVOKE",
        target_ref=str(acc["employee_no"]),
        decision="ALLOW",
        detail={"revoked_count": int(cnt or 0)},
    )
    return {"status": "success", "staff_id": target_sid, "revoked_count": int(cnt or 0)}


def force_revoke_staff_sessions(
    staff_id: UUID,
    request: Request,
    response: Response,
) -> dict[str, Any]:
    """强制吊销目标员工全部活跃会话（递增 auth_version + 清空 Redis 会话）。"""
    _no_store(response)
    admin = _require_staff_session(request, require_admin=True, require_mfa=True, operation="staff:revoke_sessions")
    target_sid = str(staff_id)

    with tenant_connection(admin.tenant_id) as conn:
        with conn.transaction():
            row = conn.execute(
                """
                UPDATE staff_accounts
                SET auth_version = auth_version + 1, updated_at = NOW()
                WHERE staff_id = %s
                RETURNING employee_no, auth_version
                """,
                (target_sid,),
            ).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail={"status": "not_found", "error_code": "STAFF_NOT_FOUND", "message": "未找到员工"})

    revoked = revoke_all_staff_sessions(target_sid)
    write_staff_audit(
        tenant_id=admin.tenant_id,
        staff_id=target_sid,
        employee_no=str(row["employee_no"]),
        actor_staff_id=admin.staff_id,
        actor_employee_no=admin.employee_no,
        branch_id=admin.current_branch_id,
        action="STAFF_SESSIONS_REVOKE",
        target_ref=str(row["employee_no"]),
        decision="ALLOW",
        detail={"revoked_sessions": revoked, "new_auth_version": int(row["auth_version"])},
    )
    return {"status": "success", "staff_id": target_sid, "revoked_sessions": revoked, "auth_version": int(row["auth_version"])}


def list_staff_auth_audit(
    request: Request,
    response: Response,
    employee_no: str | None = Query(default=None, max_length=64),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=20, ge=1, le=100),
) -> dict[str, Any]:
    _no_store(response)
    admin = _require_staff_session(request, require_admin=True, require_mfa=True, operation="staff:audit")
    offset = (page - 1) * limit
    with tenant_connection(admin.tenant_id) as conn:
        where_sql = "1=1"
        params: list[Any] = []
        if employee_no and employee_no.strip():
            where_sql = "(employee_no ILIKE %s OR actor_employee_no ILIKE %s)"
            pat = f"%{employee_no.strip()}%"
            params = [pat, pat]
        total = int(
            conn.execute(f"SELECT COUNT(*) AS cnt FROM staff_auth_audit_log WHERE {where_sql}", tuple(params)).fetchone()["cnt"]
            or 0
        )
        rows = conn.execute(
            f"""
            SELECT audit_id, staff_id, employee_no, actor_employee_no, branch_id,
                   action, target_ref, decision, detail, created_at
            FROM staff_auth_audit_log
            WHERE {where_sql}
            ORDER BY created_at DESC
            LIMIT %s OFFSET %s
            """,
            tuple(params + [limit, offset]),
        ).fetchall()

    return {
        "status": "success",
        "total": total,
        "page": page,
        "page_size": limit,
        "total_pages": max(1, (total + limit - 1) // limit),
        "items": [
            {
                "audit_id": str(r["audit_id"]),
                "staff_id": str(r["staff_id"]) if r["staff_id"] else None,
                "employee_no": r["employee_no"],
                "actor_employee_no": r["actor_employee_no"],
                "branch_id": r["branch_id"],
                "action": r["action"],
                "target_ref": r["target_ref"],
                "decision": r["decision"],
                "detail": r["detail"] or {},
                "created_at": r["created_at"].isoformat() if r["created_at"] else None,
            }
            for r in rows
        ],
    }
