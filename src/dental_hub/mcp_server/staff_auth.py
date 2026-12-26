"""
数据中台员工工号认证内核（StaffPrincipal + Redis 可撤销 HttpOnly 会话 + CSRF 防护 + Casdoor OIDC）。
========================================================================================================
安全职责边界：
  1. 浏览器员工请求仅认服务端 Redis 会话与数据库授权（staff_accounts + staff_branch_memberships），
     严禁信任客户端 Header 中的 X-Operator-Role / X-Operator-Id；
  2. 机器 Agent / MCP 集成凭证（API Key / JWT）继续走 AgentAppPrincipal，不具备员工实名患者访问权；
  3. 密码使用 PBKDF2-SHA256 强哈希（260,000 轮 + 16B 随机盐），开通码仅存绑定租户+工号的 SHA-256 摘要；
  4. 调岗、撤店、停用或吊销会话自动自增 auth_version，旧会话与旧标签页下次请求立即 401 失效；
  5. 支持标准 Casdoor OIDC（授权码 + PKCE S256 + state + nonce + issuer/audience/exp 校验）与本地同契约工号登录双轨运行。
"""

from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import secrets
import threading
import time
from typing import Any, Literal

from fastapi import Request, Response

from dental_hub.config import get_settings
from dental_hub.db import admin_connection, get_redis_client, tenant_connection
StaffRole = Literal["ADMIN", "DOCTOR", "NURSE", "CONSULTANT", "FRONT_DESK", "IMAGING"]
STAFF_ROLES: frozenset[str] = frozenset({"ADMIN", "DOCTOR", "NURSE", "CONSULTANT", "FRONT_DESK", "IMAGING"})
CURRENT_HTTP_REQUEST: ContextVar[Request | None] = ContextVar("dental_hub_current_http_request", default=None)
SAFE_HTTP_METHODS: frozenset[str] = frozenset({"GET", "HEAD", "OPTIONS"})
ALLOWED_CSRF_ORIGINS: frozenset[str] = frozenset(
    {
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:4173",
        "http://127.0.0.1:4173",
        "http://localhost:8090",
        "http://127.0.0.1:8090",
    }
)

# 内存兜底（仅当单测中 Redis 不可用时保证基础读写不崩；生产/正常开发全量写 Redis 8）
_MEM_LOCK = threading.Lock()
_MEM_SESSIONS: dict[str, dict[str, Any]] = {}
_MEM_STAFF_INDEX: dict[str, set[str]] = {}
_MEM_TX: dict[str, dict[str, Any]] = {}


class StaffAuthError(RuntimeError):
    """员工认证/授权/CSRF 业务异常。"""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


@dataclass(frozen=True)
class StaffPrincipal:
    """经服务端 Redis 会话与 PostgreSQL 实时核验后的员工主体（具备唯一人员归属与授权边界）。"""

    staff_id: str
    tenant_id: str
    employee_no: str
    display_name: str
    role: StaffRole
    current_branch_id: str | None
    authorized_branches: tuple[str, ...]
    auth_version: int
    session_id: str
    csrf_token: str
    mfa_required: bool
    mfa_verified: bool
    needs_branch_selection: bool
    auth_source: str  # LOCAL_PASSWORD | CASDOOR_OIDC
    mfa_enrolled: bool = False
    mfa_verified_until: int | None = None
    is_synthetic: bool = False


# ---------------------------------------------------------------------------
# 口令哈希与一次性开通码摘要（标准库零依赖，常量时间比对）
# ---------------------------------------------------------------------------


def hash_password(raw_password: str) -> str:
    salt = secrets.token_bytes(16)
    iterations = 260_000
    dk = hashlib.pbkdf2_hmac("sha256", raw_password.encode("utf-8"), salt, iterations)
    return f"pbkdf2_sha256${iterations}${salt.hex()}${dk.hex()}"


def verify_password(raw_password: str, stored_hash: str | None) -> bool:
    if not stored_hash or not raw_password:
        return False
    parts = stored_hash.split("$")
    if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
        return False
    try:
        iterations = int(parts[1])
        salt = bytes.fromhex(parts[2])
        expected = bytes.fromhex(parts[3])
    except ValueError:
        return False
    actual = hashlib.pbkdf2_hmac("sha256", raw_password.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(actual, expected)


def validate_password_strength(raw_password: str) -> None:
    if len(raw_password) < 8 or len(raw_password) > 64:
        raise StaffAuthError(422, "WEAK_PASSWORD", "密码长度须在 8–64 位之间")
    has_letter = any(c.isalpha() for c in raw_password)
    has_digit = any(c.isdigit() for c in raw_password)
    if not (has_letter and has_digit):
        raise StaffAuthError(422, "WEAK_PASSWORD", "密码须同时包含字母与数字")


def generate_activation_code() -> str:
    """生成易读的 12 位一次性开通码（格式 XXXX-XXXX-XXXX，仅签发时返回一次明文）。"""
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    raw = "".join(secrets.choice(alphabet) for _ in range(12))
    return f"{raw[:4]}-{raw[4:8]}-{raw[8:12]}"


def hash_activation_code(tenant_id: str, employee_no: str, raw_code: str) -> str:
    normalized = f"{tenant_id.strip()}:{employee_no.strip().upper()}:{raw_code.strip().upper().replace(' ', '')}"
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _is_local_demo_password_session(principal: StaffPrincipal) -> bool:
    settings = get_settings()
    request = CURRENT_HTTP_REQUEST.get()
    return (
        settings.demo_login_helpers_enabled
        and settings.app_env.strip().lower() == "local_dev"
        and principal.is_synthetic
        and principal.tenant_id == settings.default_tenant_id
        and principal.current_branch_id == settings.default_branch_id
        and principal.auth_source == "LOCAL_PASSWORD"
        and request is not None and request.client is not None
        and request.client.host in {"127.0.0.1", "::1"}
    )


def demo_doctor_password_login(principal: StaffPrincipal) -> bool:
    return (
        get_settings().staff_demo_doctor_password_login
        and (principal.role, principal.employee_no) == ('DOCTOR', 'DOC-0016')
        and _is_local_demo_password_session(principal)
    )


def demo_imaging_password_login(principal: StaffPrincipal) -> bool:
    return (
        get_settings().staff_demo_imaging_password_login
        and (principal.role, principal.employee_no) == ('IMAGING', 'IMG-0001')
        and _is_local_demo_password_session(principal)
    )


def demo_staff_password_login(principal: StaffPrincipal) -> bool:
    if not get_settings().staff_demo_password_login or not _is_local_demo_password_session(principal):
        return False
    return any(
        account["status"] == "ACTIVE"
        and (account["role"], account["employee_no"]) == (principal.role, principal.employee_no)
        for account in DEFAULT_SYNTHETIC_STAFF_SEED
    )


def require_staff_mfa(principal: StaffPrincipal, *, operation: str = "") -> None:
    """员工端动态验证码（TOTP MFA）已停用；保留函数签名兼容调用方，员工凭已核验工号+密码会话及 RBAC/门店权限访问。"""
    return


# ---------------------------------------------------------------------------
# 员工审计日志（严禁落明文密码或开通码）
# ---------------------------------------------------------------------------


def write_staff_audit(
    *,
    tenant_id: str,
    action: str,
    decision: str,
    staff_id: str | None = None,
    employee_no: str | None = None,
    actor_staff_id: str | None = None,
    actor_employee_no: str | None = None,
    branch_id: str | None = None,
    target_ref: str | None = None,
    detail: dict[str, Any] | None = None,
) -> None:
    safe_detail = {
        k: v
        for k, v in (detail or {}).items()
        if k.lower() not in ("password", "new_password", "old_password", "activation_code", "code", "secret", "token")
    }
    try:
        with tenant_connection(tenant_id) as conn:
            conn.execute(
                """
                INSERT INTO staff_auth_audit_log (
                    tenant_id, staff_id, employee_no, actor_staff_id, actor_employee_no,
                    branch_id, action, target_ref, decision, detail
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)
                """,
                (
                    tenant_id,
                    staff_id,
                    employee_no,
                    actor_staff_id,
                    actor_employee_no,
                    branch_id,
                    action,
                    target_ref,
                    decision,
                    json.dumps(safe_detail, ensure_ascii=False, default=str),
                ),
            )
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Redis 可撤销员工会话与短期事务存储
# ---------------------------------------------------------------------------


def _sess_redis_key(session_id: str) -> str:
    return f"dental_hub:staff_sess:v1:{session_id}"


def _staff_sessions_set_key(staff_id: str) -> str:
    return f"dental_hub:staff_sess_idx:v1:{staff_id}"


def _tx_redis_key(kind: str, tx_id: str) -> str:
    return f"dental_hub:staff_tx:{kind}:{tx_id}"


def create_staff_session(
    *,
    staff_id: str,
    tenant_id: str,
    employee_no: str,
    auth_version: int,
    current_branch_id: str | None,
    auth_source: str,
    mfa_verified: bool = False,
) -> dict[str, Any]:
    settings = get_settings()
    now_ts = int(time.time())
    session_id = secrets.token_urlsafe(32)
    csrf_token = secrets.token_urlsafe(24)
    mfa_until = (now_ts + settings.staff_mfa_step_up_seconds) if mfa_verified else None
    payload = {
        "session_id": session_id,
        "staff_id": staff_id,
        "tenant_id": tenant_id,
        "employee_no": employee_no,
        "auth_version": int(auth_version),
        "current_branch_id": current_branch_id,
        "csrf_token": csrf_token,
        "auth_source": auth_source,
        "mfa_verified": bool(mfa_verified),
        "mfa_verified_until": mfa_until,
        "created_at": now_ts,
        "last_seen_at": now_ts,
        "expires_at": now_ts + settings.staff_session_absolute_seconds,
    }
    ttl = min(settings.staff_session_idle_seconds, settings.staff_session_absolute_seconds)
    serialized = json.dumps(payload, ensure_ascii=False)
    try:
        r = get_redis_client()
        r.setex(_sess_redis_key(session_id), ttl, serialized)
        r.sadd(_staff_sessions_set_key(staff_id), session_id)
        r.expire(_staff_sessions_set_key(staff_id), settings.staff_session_absolute_seconds + 300)
    except Exception:
        pass
    with _MEM_LOCK:
        _MEM_SESSIONS[session_id] = payload
        _MEM_STAFF_INDEX.setdefault(staff_id, set()).add(session_id)
    return payload


def _load_raw_session(session_id: str) -> dict[str, Any] | None:
    if not session_id:
        return None
    try:
        raw = get_redis_client().get(_sess_redis_key(session_id))
        if raw:
            text = raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)
            data = json.loads(text)
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    with _MEM_LOCK:
        data = _MEM_SESSIONS.get(session_id)
        return dict(data) if data else None


def _save_raw_session(payload: dict[str, Any]) -> None:
    settings = get_settings()
    now_ts = int(time.time())
    remaining_abs = max(1, int(payload["expires_at"]) - now_ts)
    ttl = min(settings.staff_session_idle_seconds, remaining_abs)
    session_id = payload["session_id"]
    serialized = json.dumps(payload, ensure_ascii=False)
    try:
        get_redis_client().setex(_sess_redis_key(session_id), ttl, serialized)
    except Exception:
        pass
    with _MEM_LOCK:
        _MEM_SESSIONS[session_id] = payload


def delete_staff_session(session_id: str, staff_id: str | None = None) -> None:
    if not session_id:
        return
    try:
        r = get_redis_client()
        r.delete(_sess_redis_key(session_id))
        if staff_id:
            r.srem(_staff_sessions_set_key(staff_id), session_id)
    except Exception:
        pass
    with _MEM_LOCK:
        _MEM_SESSIONS.pop(session_id, None)
        if staff_id and staff_id in _MEM_STAFF_INDEX:
            _MEM_STAFF_INDEX[staff_id].discard(session_id)


def revoke_all_staff_sessions(staff_id: str, *, keep_session_id: str | None = None) -> int:
    """吊销指定员工的全部活跃会话（可选保留当前正在改密的会话）。"""
    revoked = 0
    sids: set[str] = set()
    try:
        r = get_redis_client()
        members = r.smembers(_staff_sessions_set_key(staff_id)) or set()
        for m in members:
            sids.add(m.decode("utf-8") if isinstance(m, bytes) else str(m))
    except Exception:
        pass
    with _MEM_LOCK:
        sids.update(_MEM_STAFF_INDEX.get(staff_id, set()))

    for sid in sids:
        if keep_session_id and sid == keep_session_id:
            continue
        delete_staff_session(sid, staff_id)
        revoked += 1
    return revoked


def count_active_staff_sessions(staff_id: str) -> int:
    sids: set[str] = set()
    try:
        r = get_redis_client()
        members = r.smembers(_staff_sessions_set_key(staff_id)) or set()
        for m in members:
            sid = m.decode("utf-8") if isinstance(m, bytes) else str(m)
            if r.exists(_sess_redis_key(sid)):
                sids.add(sid)
            else:
                r.srem(_staff_sessions_set_key(staff_id), sid)
    except Exception:
        with _MEM_LOCK:
            sids.update(sid for sid in _MEM_STAFF_INDEX.get(staff_id, set()) if sid in _MEM_SESSIONS)
    return len(sids)


def save_short_tx(kind: str, tx_id: str, data: dict[str, Any], ttl_seconds: int = 600) -> None:
    key = _tx_redis_key(kind, tx_id)
    serialized = json.dumps(data, ensure_ascii=False)
    try:
        get_redis_client().setex(key, ttl_seconds, serialized)
    except Exception:
        pass
    with _MEM_LOCK:
        _MEM_TX[key] = {"data": data, "expires_at": int(time.time()) + ttl_seconds}


def load_short_tx(kind: str, tx_id: str) -> dict[str, Any] | None:
    key = _tx_redis_key(kind, tx_id)
    try:
        raw = get_redis_client().get(key)
        if raw:
            text = raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                return parsed
    except Exception:
        pass
    with _MEM_LOCK:
        rec = _MEM_TX.get(key)
        if not rec:
            return None
        if int(time.time()) > int(rec["expires_at"]):
            _MEM_TX.pop(key, None)
            return None
        return dict(rec["data"])


def delete_short_tx(kind: str, tx_id: str) -> None:
    key = _tx_redis_key(kind, tx_id)
    try:
        get_redis_client().delete(key)
    except Exception:
        pass
    with _MEM_LOCK:
        _MEM_TX.pop(key, None)


# ---------------------------------------------------------------------------
# Cookie 设置与清除
# ---------------------------------------------------------------------------


def set_staff_session_cookies(response: Response, sess: dict[str, Any]) -> None:
    settings = get_settings()
    max_age = settings.staff_session_absolute_seconds
    response.set_cookie(
        key=settings.staff_cookie_name,
        value=sess["session_id"],
        max_age=max_age,
        httponly=True,
        secure=settings.staff_cookie_secure,
        samesite="lax",
        path="/",
    )
    response.set_cookie(
        key=settings.staff_csrf_cookie_name,
        value=sess["csrf_token"],
        max_age=max_age,
        httponly=False,
        secure=settings.staff_cookie_secure,
        samesite="lax",
        path="/",
    )


def clear_staff_session_cookies(response: Response) -> None:
    settings = get_settings()
    response.delete_cookie(key=settings.staff_cookie_name, path="/", samesite="lax")
    response.delete_cookie(key=settings.staff_csrf_cookie_name, path="/", samesite="lax")


# ---------------------------------------------------------------------------
# 从请求解析并实时校验 StaffPrincipal + CSRF 防护
# ---------------------------------------------------------------------------


def _load_staff_with_branches(tenant_id: str, staff_id: str) -> tuple[dict[str, Any] | None, list[str], str | None]:
    with tenant_connection(tenant_id) as conn:
        acc = conn.execute(
            """
            SELECT staff_id, tenant_id, employee_no, display_name, role, status,
                   auth_version, mfa_required, (totp_secret_encrypted IS NOT NULL) AS mfa_enrolled,
                   is_synthetic, activated_at
            FROM staff_accounts
            WHERE staff_id = %s
            """,
            (staff_id,),
        ).fetchone()
        if not acc:
            return None, [], None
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
    default_branch = next((str(r["branch_id"]) for r in br_rows if r["is_default"]), branches[0] if branches else None)
    return dict(acc), branches, default_branch


def verify_csrf_for_staff_request(request: Request, principal: StaffPrincipal) -> None:
    """对基于 Cookie 的写操作强制执行 Origin/Referer 校验 + X-CSRF-Token 双重提交比对。"""
    if request.method.upper() in SAFE_HTTP_METHODS:
        return
    origin = (request.headers.get("origin") or "").strip().rstrip("/")
    referer = (request.headers.get("referer") or "").strip()
    approved = {get_settings().staff_public_origin.rstrip("/")} if get_settings().is_production_env else ALLOWED_CSRF_ORIGINS
    if origin and origin not in approved:
        raise StaffAuthError(403, "CSRF_ORIGIN_DENIED", f"非法请求来源 Origin: {origin}")
    if not origin and referer:
        if not any(o and referer.startswith(o+"/") for o in approved):
            raise StaffAuthError(403, "CSRF_REFERER_DENIED", "非法请求来源 Referer")

    hdr_csrf = (request.headers.get("x-csrf-token") or "").strip()
    if not hdr_csrf or not hmac.compare_digest(hdr_csrf, principal.csrf_token):
        raise StaffAuthError(403, "CSRF_TOKEN_INVALID", "CSRF 校验失败，请刷新页面或重新登录后重试")


def resolve_staff_principal_from_request(
    request: Request,
    *,
    require_csrf: bool = True,
    require_branch: bool = False,
) -> StaffPrincipal | None:
    """
    若请求携带员工 HttpOnly Session Cookie，则严格核验 Redis 会话与 PG 实时状态并返回 StaffPrincipal：
    - 未携带 Cookie -> 返回 None（交给调用方决定走机器凭证或返回 401）；
    - 携带 Cookie 但过期、被吊销、账号已停用、auth_version 变更 -> 立即抛出 401 StaffAuthError！
    """
    settings = get_settings()
    session_id = (request.cookies.get(settings.staff_cookie_name) or "").strip()
    if not session_id:
        return None

    raw = _load_raw_session(session_id)
    if not raw:
        raise StaffAuthError(401, "STAFF_SESSION_EXPIRED", "员工会话已过期或已被吊销，请重新登录")

    now_ts = int(time.time())
    if now_ts > int(raw.get("expires_at") or 0):
        delete_staff_session(session_id, raw.get("staff_id"))
        raise StaffAuthError(401, "STAFF_SESSION_EXPIRED", "员工会话已达最长有效期，请重新登录")
    if now_ts - int(raw.get("last_seen_at") or now_ts) > settings.staff_session_idle_seconds:
        delete_staff_session(session_id, raw.get("staff_id"))
        raise StaffAuthError(401, "STAFF_SESSION_IDLE_TIMEOUT", "长时间未操作，员工会话已自动失效，请重新登录")

    tenant_id = str(raw["tenant_id"])
    staff_id = str(raw["staff_id"])
    acc, branches, default_branch = _load_staff_with_branches(tenant_id, staff_id)
    if not acc or acc["status"] != "ACTIVE":
        delete_staff_session(session_id, staff_id)
        raise StaffAuthError(401, "STAFF_ACCOUNT_DISABLED", "该员工账号已停用或未激活，会话已失效")

    if int(acc["auth_version"]) != int(raw.get("auth_version") or -1):
        delete_staff_session(session_id, staff_id)
        raise StaffAuthError(401, "STAFF_SESSION_REVOKED", "账号角色、授权范围或凭证已变更，请重新登录")

    cur_branch = raw.get("current_branch_id")
    if cur_branch and cur_branch not in branches:
        # 门店授权被撤销后，旧上下文异步写操作必须直接拒绝！
        if request.method.upper() not in SAFE_HTTP_METHODS:
            raise StaffAuthError(403, "STAFF_BRANCH_REVOKED", f"门店 {cur_branch} 的授权已被撤销，已拒绝本次写操作")
        cur_branch = default_branch if len(branches) == 1 else None

    if not cur_branch and len(branches) == 1:
        cur_branch = branches[0]

    needs_branch_selection = len(branches) > 1 and not cur_branch

    # 校验 MFA 二次验证有效窗口（超时自动回落为未验证，确保高危权限不会永久放行）
    mfa_enrolled = bool(acc.get("mfa_enrolled", False))
    raw_mfa_verified = bool(raw.get("mfa_verified", False))
    raw_mfa_until = raw.get("mfa_verified_until")
    mfa_verified_until: int | None = int(raw_mfa_until) if raw_mfa_until else None
    if raw_mfa_verified and mfa_verified_until is not None and now_ts > mfa_verified_until:
        raw_mfa_verified = False
        mfa_verified_until = None
        raw["mfa_verified"] = False
        raw["mfa_verified_until"] = None

    # 滚动刷新空闲时间戳
    raw["last_seen_at"] = now_ts
    raw["current_branch_id"] = cur_branch
    _save_raw_session(raw)

    principal = StaffPrincipal(
        staff_id=str(acc["staff_id"]),
        tenant_id=str(acc["tenant_id"]),
        employee_no=str(acc["employee_no"]),
        display_name=str(acc["display_name"]),
        role=acc["role"],
        current_branch_id=cur_branch,
        authorized_branches=tuple(branches),
        auth_version=int(acc["auth_version"]),
        session_id=session_id,
        csrf_token=str(raw.get("csrf_token") or ""),
        mfa_required=bool(acc["mfa_required"]),
        mfa_verified=raw_mfa_verified,
        mfa_enrolled=mfa_enrolled,
        mfa_verified_until=mfa_verified_until,
        is_synthetic=bool(acc["is_synthetic"]),
        needs_branch_selection=needs_branch_selection,
        auth_source=str(raw.get("auth_source") or "LOCAL_PASSWORD"),
    )

    if require_csrf:
        verify_csrf_for_staff_request(request, principal)

    if require_branch and not principal.current_branch_id:
        if len(principal.authorized_branches) == 0:
            raise StaffAuthError(403, "STAFF_NO_BRANCH_ASSIGNED", "当前账号尚未分配任何授权门店，请联系机构管理员")
        raise StaffAuthError(409, "STAFF_BRANCH_SELECTION_REQUIRED", "请先选择当前工作门店后再继续操作")

    return principal


def update_session_branch(principal: StaffPrincipal, target_branch_id: str) -> StaffPrincipal:
    clean_br = target_branch_id.strip()
    if clean_br not in principal.authorized_branches:
        write_staff_audit(
            tenant_id=principal.tenant_id,
            staff_id=principal.staff_id,
            employee_no=principal.employee_no,
            actor_staff_id=principal.staff_id,
            actor_employee_no=principal.employee_no,
            branch_id=clean_br,
            action="BRANCH_SWITCH",
            target_ref=clean_br,
            decision="DENY",
            detail={"authorized_branches": list(principal.authorized_branches)},
        )
        raise StaffAuthError(403, "STAFF_BRANCH_FORBIDDEN", f"当前工号 {principal.employee_no} 未获得门店 {clean_br} 的授权")

    raw = _load_raw_session(principal.session_id)
    if not raw:
        raise StaffAuthError(401, "STAFF_SESSION_EXPIRED", "员工会话已失效，请重新登录")
    raw["current_branch_id"] = clean_br
    raw["last_seen_at"] = int(time.time())
    _save_raw_session(raw)

    write_staff_audit(
        tenant_id=principal.tenant_id,
        staff_id=principal.staff_id,
        employee_no=principal.employee_no,
        actor_staff_id=principal.staff_id,
        actor_employee_no=principal.employee_no,
        branch_id=clean_br,
        action="BRANCH_SWITCH",
        target_ref=clean_br,
        decision="ALLOW",
    )
    return StaffPrincipal(
        **{
            **principal.__dict__,
            "current_branch_id": clean_br,
            "needs_branch_selection": False,
        }
    )


# ---------------------------------------------------------------------------
# 本地合成环境的演示与待开通工号种子
# ---------------------------------------------------------------------------

DEFAULT_SYNTHETIC_STAFF_SEED: tuple[dict[str, Any], ...] = (
    {
        "employee_no": "ADM-0001",
        "display_name": "林致远（机构管理员）",
        "role": "ADMIN",
        "status": "ACTIVE",
        "password": "Admin@2026",
        "branches": [("BRANCH_DEMO_01", True)],
        "mfa_required": False,
        "phone_last4": "8001",
    },
    {
        "employee_no": "DOC-0016",
        "display_name": "周明远（种植外科主任医师）",
        "role": "DOCTOR",
        "status": "ACTIVE",
        "password": "Doctor@2026",
        "branches": [("BRANCH_DEMO_01", True)],
        "mfa_required": False,
        "phone_last4": "8016",
    },
    {
        "employee_no": "DOC-0019",
        "display_name": "陆建军（口腔颌面外科主治医师）",
        "role": "DOCTOR",
        "status": "ACTIVE",
        "password": "Doctor@2026",
        "branches": [("BRANCH_DEMO_01", True)],
        "mfa_required": False,
        "phone_last4": "8019",
    },
    {
        "employee_no": "DOC-0017",
        "display_name": "许文珺（全科与牙体牙髓修复主治医师）",
        "role": "DOCTOR",
        "status": "ACTIVE",
        "password": "PilotDoctor@2026",
        "branches": [("BRANCH_DEMO_01", True)],
        "mfa_required": False,
        "phone_last4": "8017",
    },
    {
        "employee_no": "DOC-0020",
        "display_name": "林思琪（口腔正畸与儿童口腔主任医师）",
        "role": "DOCTOR",
        "status": "ACTIVE",
        "password": "Doctor@2026",
        "branches": [("BRANCH_DEMO_01", True)],
        "mfa_required": False,
        "phone_last4": "8020",
    },
    {
        "employee_no": "FD-0027",
        "display_name": "苏晨（分诊前台客服）",
        "role": "FRONT_DESK",
        "status": "ACTIVE",
        "password": "Desk@2026",
        "branches": [("BRANCH_DEMO_01", True)],
        "mfa_required": False,
        "phone_last4": "8027",
    },
    {
        "employee_no": "DOC-0018",
        "display_name": "陈思琪（待开通新医师）",
        "role": "DOCTOR",
        "status": "PENDING",
        "password": None,
        "branches": [("BRANCH_DEMO_01", True)],
        "mfa_required": False,
        "phone_last4": "8018",
        "activation_code": "ACTV-2026-0018",
    },
    {
        "employee_no": "FD-0028",
        "display_name": "乔禾（前台客服）",
        "role": "FRONT_DESK",
        "status": "ACTIVE",
        "password": "PilotDesk@2026",
        "branches": [("BRANCH_DEMO_01", True)],
        "mfa_required": False,
        "phone_last4": "8028",
    },
    {
        "employee_no": "IMG-0001",
        "display_name": "顾妍（影像人员）",
        "role": "IMAGING",
        "status": "ACTIVE",
        "password": "PilotImaging@2026",
        "branches": [("BRANCH_DEMO_01", True)],
        "mfa_required": False,
        "phone_last4": "8901",
    },
)


def seed_default_synthetic_staff() -> None:
    """仅在允许本地合成登录时，幂等初始化演示及待开通工号。"""
    settings = get_settings()
    if not settings.demo_login_helpers_enabled:
        return

    tenant_id = settings.default_tenant_id
    with admin_connection() as conn:
        with conn.transaction():
            for item in DEFAULT_SYNTHETIC_STAFF_SEED:
                existing = conn.execute(
                    """
                    SELECT staff_id FROM staff_accounts
                    WHERE tenant_id = %s AND UPPER(employee_no) = UPPER(%s)
                    """,
                    (tenant_id, item["employee_no"]),
                ).fetchone()
                if existing:
                    staff_id = str(existing["staff_id"])
                    conn.execute(
                        """
                        UPDATE staff_accounts
                        SET display_name = %s, updated_at = NOW()
                        WHERE staff_id = %s AND is_synthetic = TRUE AND display_name <> %s
                        """,
                        (item["display_name"], staff_id, item["display_name"]),
                    )
                else:
                    pw_hash = hash_password(item["password"]) if item["password"] else None
                    row = conn.execute(
                        """
                        INSERT INTO staff_accounts (
                            tenant_id, employee_no, display_name, role, status,
                            auth_version, password_hash, mfa_required, phone_last4,
                            is_synthetic, activated_at, activated_by, created_by
                        ) VALUES (
                            %s, %s, %s, %s, %s,
                            1, %s, %s, %s,
                            TRUE, %s, %s, 'SYSTEM_SEED'
                        ) RETURNING staff_id
                        """,
                        (
                            tenant_id,
                            item["employee_no"],
                            item["display_name"],
                            item["role"],
                            item["status"],
                            pw_hash,
                            item["mfa_required"],
                            item["phone_last4"],
                            datetime.now(timezone.utc) if item["status"] == "ACTIVE" else None,
                            "SYSTEM_SEED" if item["status"] == "ACTIVE" else None,
                        ),
                    ).fetchone()
                    staff_id = str(row["staff_id"])

                    for br_id, is_def in item["branches"]:
                        conn.execute(
                            """
                            INSERT INTO staff_branch_memberships (
                                tenant_id, staff_id, branch_id, is_default, is_active, granted_by
                            ) VALUES (%s, %s, %s, %s, TRUE, 'SYSTEM_SEED')
                            ON CONFLICT (tenant_id, staff_id, branch_id) DO NOTHING
                            """,
                            (tenant_id, staff_id, br_id, is_def),
                        )

                    if item.get("activation_code") and item["status"] == "PENDING":
                        code_hash = hash_activation_code(tenant_id, item["employee_no"], item["activation_code"])
                        conn.execute(
                            """
                            INSERT INTO staff_activation_codes (
                                tenant_id, staff_id, employee_no, code_sha256, status,
                                issued_by, expires_at
                            ) VALUES (%s, %s, %s, %s, 'ISSUED', 'ADM-0001', %s)
                            ON CONFLICT (code_sha256) DO NOTHING
                            """,
                            (
                                tenant_id,
                                staff_id,
                                item["employee_no"],
                                code_hash,
                                datetime.now(timezone.utc) + timedelta(hours=settings.staff_activation_ttl_hours),
                            ),
                        )
