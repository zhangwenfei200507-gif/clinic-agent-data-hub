"""
Step 9 Agent 平台化治理内核 —— 多应用身份鉴权（API Key + HS256 JWT）与 Redis 7 分布式配额限流。
==============================================================================================
设计目标（零新增第三方包、零表结构改动）：
  1. 多应用最小权限绑定：每个接入 Agent 应用绑定独立 tenant_id / branch_id / allowed_roles / allowed_tools / rpm；
  2. 双凭证核验：支持长期 API Key（仅持久化 SHA-256 摘要，常量时间比对）与短期 HS256 JWT（支持过期与即时吊销）；
  3. 防提权与防跨租户伪造：严禁客户端通过伪造 Header 越权切租户或提权角色；
  4. Redis 7 原子窗口配额限流：按 (tenant_id, agent_id) 精准计数，超限返回 HTTP 429 与标准限流响应头。
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache
import hashlib
import hmac
import json
from pathlib import Path
import secrets
import threading
import time
from typing import Any

from dental_hub.config import get_settings
from dental_hub.db import get_redis_client


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode((text + pad).encode("ascii"))


def _sha256_hex(secret_text: str) -> str:
    return hashlib.sha256(secret_text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class AgentAppPrincipal:
    """经网关验签后的可信 Agent 应用身份主体。"""

    app_id: str
    app_name: str
    tenant_id: str
    branch_id: str
    allowed_roles: frozenset[str]
    allowed_tools: frozenset[str] | None
    rate_limit_per_minute: int
    auth_mode: str  # API_KEY | JWT


@dataclass(frozen=True)
class RateLimitResult:
    """单次配额限流检查结果。"""

    allowed: bool
    limit: int
    remaining: int
    reset_seconds: int


class GatewayAuthError(RuntimeError):
    """鉴权失败（对应 HTTP 401）或越权绑定冲突（对应 HTTP 403）。"""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


class PlatformAuthRegistry:
    """多应用 API Key 摘要仓库与 HS256 JWT 签发/核验器（持久化在本地私有 vault 目录，绝不落明文密钥）。"""

    def __init__(self, store_path: Path | None = None, jwt_secret: str | None = None) -> None:
        settings = get_settings()
        self.store_path = store_path or (settings.resolved_vault_db_path.parent / "agent_apps.json")
        self.jwt_secret = (jwt_secret or settings.gateway_jwt_secret).encode("utf-8")
        self._lock = threading.RLock()
        self._cache_sig: tuple[int, int] | None = None
        self._cache_apps: dict[str, dict[str, Any]] = {}
        self._cache_by_sha256: dict[str, dict[str, Any]] = {}
        self._cache_principals_api: dict[str, AgentAppPrincipal] = {}
        self._cache_principals_jwt: dict[str, AgentAppPrincipal] = {}

    def _rebuild_index_locked(self, apps: dict[str, dict[str, Any]], sig: tuple[int, int] | None) -> None:
        self._cache_sig = sig
        self._cache_apps = apps
        by_sha: dict[str, dict[str, Any]] = {}
        p_api: dict[str, AgentAppPrincipal] = {}
        p_jwt: dict[str, AgentAppPrincipal] = {}
        for rec in apps.values():
            if not isinstance(rec, dict):
                continue
            sha = rec.get("api_key_sha256")
            if isinstance(sha, str) and sha:
                by_sha[sha] = rec
            app_id = rec.get("app_id")
            if isinstance(app_id, str) and app_id:
                p_api[app_id] = self._record_to_principal(rec, "API_KEY")
                p_jwt[app_id] = self._record_to_principal(rec, "JWT")
        self._cache_by_sha256 = by_sha
        self._cache_principals_api = p_api
        self._cache_principals_jwt = p_jwt

    def _ensure_cache_locked(self) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
        try:
            st = self.store_path.stat()
        except FileNotFoundError:
            if self._cache_sig is not None or self._cache_apps:
                self._rebuild_index_locked({}, None)
            return self._cache_apps, self._cache_by_sha256
        sig = (st.st_mtime_ns, st.st_size)
        if sig == self._cache_sig:
            return self._cache_apps, self._cache_by_sha256
        try:
            raw = json.loads(self.store_path.read_text(encoding="utf-8"))
            apps = raw if isinstance(raw, dict) else {}
        except Exception:
            apps = {}
        self._rebuild_index_locked(apps, sig)
        return self._cache_apps, self._cache_by_sha256

    def _load_apps(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            apps, _ = self._ensure_cache_locked()
            return {k: dict(v) for k, v in apps.items()}

    def _save_apps(self, apps: dict[str, dict[str, Any]]) -> None:
        with self._lock:
            self.store_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.store_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(apps, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self.store_path)
            try:
                st = self.store_path.stat()
                sig: tuple[int, int] | None = (st.st_mtime_ns, st.st_size)
            except OSError:
                sig = None
            self._rebuild_index_locked({k: dict(v) for k, v in apps.items()}, sig)

    def register_app(
        self,
        *,
        app_id: str,
        app_name: str,
        tenant_id: str,
        branch_id: str,
        allowed_roles: list[str],
        allowed_tools: list[str] | None = None,
        rate_limit_per_minute: int | None = None,
    ) -> dict[str, Any]:
        """注册或重置 Agent 应用并签发一次性明文 API Key（本地仅保存 SHA-256 摘要）。"""
        settings = get_settings()
        clean_id = app_id.strip()
        if not clean_id:
            raise ValueError("app_id 不能为空")
        roles_norm = sorted({r.strip().upper() for r in allowed_roles if r.strip()})
        if not roles_norm:
            raise ValueError("allowed_roles 至少包含一个合法角色")

        raw_key = f"dhub_{clean_id.lower()}_{secrets.token_urlsafe(24)}"
        record = {
            "app_id": clean_id,
            "app_name": app_name.strip() or clean_id,
            "tenant_id": tenant_id.strip(),
            "branch_id": branch_id.strip(),
            "allowed_roles": roles_norm,
            "allowed_tools": sorted({t.strip() for t in allowed_tools if t.strip()}) if allowed_tools else None,
            "rate_limit_per_minute": int(rate_limit_per_minute or settings.gateway_default_rpm),
            "api_key_sha256": _sha256_hex(raw_key),
            "is_active": True,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        apps = self._load_apps()
        apps[clean_id] = record
        self._save_apps(apps)
        return {
            "app_id": clean_id,
            "app_name": record["app_name"],
            "tenant_id": record["tenant_id"],
            "branch_id": record["branch_id"],
            "allowed_roles": record["allowed_roles"],
            "allowed_tools": record["allowed_tools"],
            "rate_limit_per_minute": record["rate_limit_per_minute"],
            "api_key": raw_key,  # 仅签发时展示一次，仓库仅存 SHA-256
        }

    def revoke_app(self, app_id: str) -> bool:
        """即时吊销应用凭证（同时令其 API Key 与已签发 JWT 立刻失效）。"""
        apps = self._load_apps()
        rec = apps.get(app_id)
        if not rec:
            return False
        rec["is_active"] = False
        rec["revoked_at"] = datetime.now(timezone.utc).isoformat()
        self._save_apps(apps)
        return True

    def delete_app(self, app_id: str) -> bool:
        """物理移除应用记录（常用于测试清理）。"""
        apps = self._load_apps()
        if app_id not in apps:
            return False
        del apps[app_id]
        self._save_apps(apps)
        return True

    def list_apps(self, tenant_id: str | None = None) -> list[dict[str, Any]]:
        """列出已注册应用元数据（绝不暴露 api_key_sha256）。"""
        out: list[dict[str, Any]] = []
        for rec in self._load_apps().values():
            if tenant_id and rec.get("tenant_id") != tenant_id:
                continue
            out.append(
                {
                    "app_id": rec["app_id"],
                    "app_name": rec["app_name"],
                    "tenant_id": rec["tenant_id"],
                    "branch_id": rec["branch_id"],
                    "allowed_roles": rec["allowed_roles"],
                    "allowed_tools": rec["allowed_tools"],
                    "rate_limit_per_minute": rec["rate_limit_per_minute"],
                    "is_active": bool(rec.get("is_active", True)),
                    "created_at": rec.get("created_at"),
                }
            )
        return sorted(out, key=lambda x: x["app_id"])

    def _record_to_principal(self, rec: dict[str, Any], auth_mode: str) -> AgentAppPrincipal:
        return AgentAppPrincipal(
            app_id=rec["app_id"],
            app_name=rec["app_name"],
            tenant_id=rec["tenant_id"],
            branch_id=rec["branch_id"],
            allowed_roles=frozenset(rec["allowed_roles"]),
            allowed_tools=frozenset(rec["allowed_tools"]) if rec.get("allowed_tools") else None,
            rate_limit_per_minute=int(rec["rate_limit_per_minute"]),
            auth_mode=auth_mode,
        )

    def authenticate_api_key(self, api_key: str) -> AgentAppPrincipal:
        digest = _sha256_hex(api_key.strip())
        with self._lock:
            _, by_sha = self._ensure_cache_locked()
            rec = by_sha.get(digest)
            if rec is not None and hmac.compare_digest(rec.get("api_key_sha256", ""), digest):
                if not rec.get("is_active", True):
                    raise GatewayAuthError(401, "APP_REVOKED", f"应用凭证已吊销: {rec['app_id']}")
                principal = self._cache_principals_api.get(rec["app_id"])
                return principal if principal is not None else self._record_to_principal(rec, "API_KEY")
        raise GatewayAuthError(401, "INVALID_API_KEY", "无效的 X-API-Key 凭证")

    def issue_jwt(self, *, app_id: str, expires_in_seconds: int = 3600) -> str:
        """为已激活应用签发标准 HS256 JWT 令牌。"""
        apps = self._load_apps()
        rec = apps.get(app_id)
        if not rec or not rec.get("is_active", True):
            raise GatewayAuthError(401, "APP_NOT_ACTIVE", f"应用不存在或已吊销: {app_id}")

        now_ts = int(time.time())
        header = {"alg": "HS256", "typ": "JWT"}
        payload = {
            "iss": "dental-agent-hub",
            "sub": rec["app_id"],
            "tenant_id": rec["tenant_id"],
            "branch_id": rec["branch_id"],
            "roles": rec["allowed_roles"],
            "iat": now_ts,
            "exp": now_ts + int(expires_in_seconds),
        }
        h_b64 = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
        p_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
        signing_input = f"{h_b64}.{p_b64}".encode("ascii")
        sig = hmac.new(self.jwt_secret, signing_input, hashlib.sha256).digest()
        return f"{h_b64}.{p_b64}.{_b64url_encode(sig)}"

    def authenticate_jwt(self, token: str) -> AgentAppPrincipal:
        parts = token.strip().split(".")
        if len(parts) != 3:
            raise GatewayAuthError(401, "INVALID_JWT_FORMAT", "Bearer JWT 格式非法")
        h_b64, p_b64, s_b64 = parts
        signing_input = f"{h_b64}.{p_b64}".encode("ascii")
        expected_sig = _b64url_encode(hmac.new(self.jwt_secret, signing_input, hashlib.sha256).digest())
        if not hmac.compare_digest(expected_sig, s_b64):
            raise GatewayAuthError(401, "INVALID_JWT_SIGNATURE", "JWT 签名校验失败")

        try:
            payload = json.loads(_b64url_decode(p_b64).decode("utf-8"))
        except Exception as exc:
            raise GatewayAuthError(401, "INVALID_JWT_PAYLOAD", f"JWT 载荷解析失败: {exc}") from exc

        if int(payload.get("exp", 0)) < int(time.time()):
            raise GatewayAuthError(401, "JWT_EXPIRED", "Bearer JWT 已过期，请重新签发")

        app_id = str(payload.get("sub") or "")
        with self._lock:
            apps, _ = self._ensure_cache_locked()
            rec = apps.get(app_id)
            if not rec or not rec.get("is_active", True):
                raise GatewayAuthError(401, "APP_REVOKED", f"令牌对应应用不存在或已被吊销: {app_id}")
            principal = self._cache_principals_jwt.get(app_id)
            return principal if principal is not None else self._record_to_principal(rec, "JWT")

    def authenticate_headers(
        self,
        *,
        x_api_key: str | None,
        authorization: str | None,
        auth_required: bool,
    ) -> AgentAppPrincipal | None:
        """统一入口解析 X-API-Key 或 Authorization: Bearer <JWT>。"""
        if authorization and authorization.strip():
            parts = authorization.strip().split(None, 1)
            if len(parts) != 2 or parts[0].lower() != "bearer":
                raise GatewayAuthError(401, "INVALID_AUTH_HEADER", "Authorization 头必须为 Bearer <token>")
            return self.authenticate_jwt(parts[1])
        if x_api_key and x_api_key.strip():
            return self.authenticate_api_key(x_api_key)
        if auth_required:
            raise GatewayAuthError(401, "MISSING_CREDENTIALS", "网关已启用强制鉴权，请提供 X-API-Key 或 Bearer JWT")
        return None


def enforce_principal_binding(
    *,
    principal: AgentAppPrincipal,
    requested_tenant_id: str | None,
    requested_role: str,
    tool_name: str | None = None,
) -> None:
    """强制核验请求头中的租户、角色与工具均未越出应用凭证边界（防跨租户伪造与提权攻击）。"""
    if requested_tenant_id and requested_tenant_id.strip() != principal.tenant_id:
        raise GatewayAuthError(
            403,
            "TENANT_SPOOF_DENIED",
            f"凭证绑定租户为 {principal.tenant_id}，严禁越权访问租户 {requested_tenant_id}",
        )
    role_upper = requested_role.strip().upper()
    if role_upper not in principal.allowed_roles:
        raise GatewayAuthError(
            403,
            "ROLE_ESCALATION_DENIED",
            f"应用 {principal.app_id} 仅允许角色 {sorted(principal.allowed_roles)}，拒绝提权为 {role_upper}",
        )
    if tool_name and principal.allowed_tools is not None and tool_name not in principal.allowed_tools:
        raise GatewayAuthError(
            403,
            "APP_TOOL_DENIED",
            f"应用 {principal.app_id} 未获授权调用工具 {tool_name}",
        )


_RATELIMIT_LUA = """
local c = redis.call('INCR', KEYS[1])
if c == 1 then
  redis.call('EXPIRE', KEYS[1], ARGV[1])
end
return c
"""
_RATELIMIT_SCRIPT_LOCK = threading.Lock()
_RATELIMIT_SCRIPT_CLIENT_ID: int | None = None
_RATELIMIT_SCRIPT: Any = None


def _get_ratelimit_script(r_cli: Any) -> Any:
    global _RATELIMIT_SCRIPT_CLIENT_ID, _RATELIMIT_SCRIPT
    cid = id(r_cli)
    if _RATELIMIT_SCRIPT is not None and _RATELIMIT_SCRIPT_CLIENT_ID == cid:
        return _RATELIMIT_SCRIPT
    with _RATELIMIT_SCRIPT_LOCK:
        if _RATELIMIT_SCRIPT is None or _RATELIMIT_SCRIPT_CLIENT_ID != cid:
            _RATELIMIT_SCRIPT = r_cli.register_script(_RATELIMIT_LUA)
            _RATELIMIT_SCRIPT_CLIENT_ID = cid
        return _RATELIMIT_SCRIPT


def check_redis_rate_limit(
    *,
    tenant_id: str,
    agent_id: str,
    limit_per_minute: int,
) -> RateLimitResult:
    """基于 Redis 7 原子 Lua (INCR + 首次 EXPIRE) 的分钟级配额限流。"""
    settings = get_settings()
    if not settings.gateway_rate_limit_enabled:
        return RateLimitResult(allowed=True, limit=limit_per_minute, remaining=limit_per_minute, reset_seconds=60)

    now = int(time.time())
    bucket = now // 60
    reset_seconds = 60 - (now % 60)
    key = f"dental_hub:ratelimit:{tenant_id}:{agent_id}:{bucket}"

    r_cli = get_redis_client()
    script = _get_ratelimit_script(r_cli)
    current_count = int(script(keys=[key], args=[65]))
    remaining = max(0, limit_per_minute - current_count)
    return RateLimitResult(
        allowed=current_count <= limit_per_minute,
        limit=limit_per_minute,
        remaining=remaining,
        reset_seconds=reset_seconds,
    )


@lru_cache(maxsize=1)
def get_auth_registry() -> PlatformAuthRegistry:
    return PlatformAuthRegistry()

# --- Merged from auth_deps.py ---
from contextvars import ContextVar
from uuid import uuid4

from fastapi import HTTPException, Response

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

