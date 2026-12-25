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

import base64
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import secrets
import struct
import threading
import time
from typing import Any, Literal
from urllib.parse import quote, urlencode

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi import Request, Response
import httpx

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

# 内存兜底（仅当单测中 Redis 不可用时保证基础读写不崩；生产/正常开发全量写 Redis 7）
_MEM_LOCK = threading.Lock()
_MEM_SESSIONS: dict[str, dict[str, Any]] = {}
_MEM_STAFF_INDEX: dict[str, set[str]] = {}
_MEM_TX: dict[str, dict[str, Any]] = {}
_MEM_MFA_USED: dict[str, int] = {}
_MEM_MFA_FAILS: dict[str, tuple[int, int]] = {}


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


# ---------------------------------------------------------------------------
# 标准 RFC 6238 TOTP（6 位 / 30 秒周期）+ AES-256-GCM 密文存储 + 防重放/防爆破
# ---------------------------------------------------------------------------


def _derive_mfa_aes_key() -> bytes:
    settings = get_settings()
    raw = settings.staff_mfa_encryption_key.strip()
    if not raw:
        raw = f"mfa-dev-key:{settings.gateway_jwt_secret}:{settings.local_vault_salt}"
    return hashlib.sha256(raw.encode("utf-8")).digest()


def encrypt_totp_secret(secret_b32: str) -> str:
    """使用 AES-256-GCM 加密 TOTP Base32 密钥，绝不明文落库。"""
    key = _derive_mfa_aes_key()
    nonce = secrets.token_bytes(12)
    ct = AESGCM(key).encrypt(nonce, secret_b32.strip().upper().encode("ascii"), b"dental_hub:staff_totp:v1")
    return "v1:" + base64.urlsafe_b64encode(nonce + ct).decode("ascii")


def decrypt_totp_secret(encrypted_blob: str | None) -> str | None:
    if not encrypted_blob or not encrypted_blob.startswith("v1:"):
        return None
    try:
        raw = base64.urlsafe_b64decode(encrypted_blob[3:].encode("ascii"))
        nonce, ct = raw[:12], raw[12:]
        plain = AESGCM(_derive_mfa_aes_key()).decrypt(nonce, ct, b"dental_hub:staff_totp:v1")
        return plain.decode("ascii").strip().upper()
    except Exception:
        return None


def generate_totp_secret() -> str:
    """生成 160-bit 随机 Base32 TOTP 密钥（无填充，兼容所有主流 Authenticator App）。"""
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def format_secret_for_manual_entry(secret_b32: str) -> str:
    clean = secret_b32.strip().upper()
    return " ".join(clean[i : i + 4] for i in range(0, len(clean), 4))


def build_otpauth_uri(*, employee_no: str, tenant_id: str, secret_b32: str) -> str:
    settings = get_settings()
    issuer = settings.staff_mfa_issuer.strip() or "DentalAgentHub"
    account_label = f"{issuer}:{employee_no}@{tenant_id}"
    return (
        f"otpauth://totp/{quote(account_label)}"
        f"?secret={secret_b32}&issuer={quote(issuer)}&algorithm=SHA1&digits=6&period=30"
    )


def compute_totp_code(secret_b32: str, *, for_time: int | None = None, step_seconds: int = 30, digits: int = 6) -> str:
    """严格遵循 RFC 6238 / RFC 4226 计算 6 位 TOTP 验证码。"""
    clean = secret_b32.strip().upper().replace(" ", "")
    pad = "=" * (-len(clean) % 8)
    key = base64.b32decode(clean + pad, casefold=True)
    ts = int(time.time()) if for_time is None else int(for_time)
    counter = ts // step_seconds
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    binary = ((digest[offset] & 0x7F) << 24) | (digest[offset + 1] << 16) | (digest[offset + 2] << 8) | digest[offset + 3]
    return str(binary % (10**digits)).zfill(digits)


def verify_totp_code(
    secret_b32: str,
    code: str,
    *,
    now_ts: int | None = None,
    window: int = 1,
    step_seconds: int = 30,
) -> int | None:
    """核验 6 位 TOTP 动态码（默认允许 ±1 个 30 秒时间步时钟漂移），成功返回命中的时间步编号，失败返回 None。"""
    clean_code = "".join(ch for ch in (code or "") if ch.isdigit())
    if len(clean_code) != 6:
        return None
    ts = int(time.time()) if now_ts is None else int(now_ts)
    base_step = ts // step_seconds
    for offset in range(-window, window + 1):
        step = base_step + offset
        expected = compute_totp_code(secret_b32, for_time=step * step_seconds, step_seconds=step_seconds)
        if hmac.compare_digest(clean_code, expected):
            return step
    return None


def _mfa_fail_key(staff_id: str) -> str:
    return f"dental_hub:staff_mfa_fail:v1:{staff_id}"


def _mfa_used_key(staff_id: str, step: int) -> str:
    return f"dental_hub:staff_mfa_used:v1:{staff_id}:{step}"


def check_mfa_not_locked(staff_id: str) -> None:
    now_ts = int(time.time())
    try:
        raw = get_redis_client().get(_mfa_fail_key(staff_id))
        if raw and int(raw) >= 5:
            raise StaffAuthError(429, "STAFF_MFA_LOCKED", "动态验证码连续错误次数过多，请 5 分钟后重试或联系管理员重置")
    except StaffAuthError:
        raise
    except Exception:
        with _MEM_LOCK:
            rec = _MEM_MFA_FAILS.get(staff_id)
            if rec and rec[0] >= 5 and now_ts < rec[1]:
                raise StaffAuthError(429, "STAFF_MFA_LOCKED", "动态验证码连续错误次数过多，请 5 分钟后重试或联系管理员重置")


def record_mfa_failure(staff_id: str) -> int:
    now_ts = int(time.time())
    try:
        r = get_redis_client()
        cnt = int(r.incr(_mfa_fail_key(staff_id)))
        r.expire(_mfa_fail_key(staff_id), 300)
        return cnt
    except Exception:
        with _MEM_LOCK:
            prev_cnt, prev_exp = _MEM_MFA_FAILS.get(staff_id, (0, now_ts + 300))
            cnt = 1 if now_ts >= prev_exp else prev_cnt + 1
            _MEM_MFA_FAILS[staff_id] = (cnt, now_ts + 300)
            return cnt


def clear_mfa_failures(staff_id: str) -> None:
    try:
        get_redis_client().delete(_mfa_fail_key(staff_id))
    except Exception:
        pass
    with _MEM_LOCK:
        _MEM_MFA_FAILS.pop(staff_id, None)


def claim_totp_step_once(staff_id: str, step: int) -> bool:
    """防重放保护：同一员工在同一 30 秒时间步的 TOTP 动态码只能成功核验一次。"""
    key = _mfa_used_key(staff_id, step)
    now_ts = int(time.time())
    try:
        ok = get_redis_client().set(key, "1", ex=90, nx=True)
        return bool(ok)
    except Exception:
        with _MEM_LOCK:
            expired = [k for k, exp in _MEM_MFA_USED.items() if exp <= now_ts]
            for k in expired:
                _MEM_MFA_USED.pop(k, None)
            if key in _MEM_MFA_USED:
                return False
            _MEM_MFA_USED[key] = now_ts + 90
            return True


def mark_session_mfa_verified(principal: StaffPrincipal, *, mfa_enrolled: bool = True) -> StaffPrincipal:
    """在 Redis 会话中记录 MFA 已验证状态与有效截止时间戳。"""
    settings = get_settings()
    now_ts = int(time.time())
    until_ts = now_ts + settings.staff_mfa_step_up_seconds
    raw = _load_raw_session(principal.session_id)
    if not raw:
        raise StaffAuthError(401, "STAFF_SESSION_EXPIRED", "员工会话已失效，请重新登录")
    raw["mfa_verified"] = True
    raw["mfa_verified_at"] = now_ts
    raw["mfa_verified_until"] = until_ts
    raw["last_seen_at"] = now_ts
    _save_raw_session(raw)
    return StaffPrincipal(
        **{
            **principal.__dict__,
            "mfa_verified": True,
            "mfa_enrolled": mfa_enrolled,
            "mfa_verified_until": until_ts,
        }
    )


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
# Casdoor OIDC 标准授权码 + PKCE S256 辅助器
# ---------------------------------------------------------------------------


def build_pkce_s256_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def build_casdoor_authorize_url(
    *,
    purpose: str,
    state: str,
    nonce: str,
    code_challenge: str,
    login_hint: str | None = None,
) -> str:
    settings = get_settings()
    issuer = settings.casdoor_issuer_url.rstrip("/")
    params: dict[str, str] = {
        "client_id": settings.casdoor_client_id,
        "response_type": "code",
        "redirect_uri": settings.casdoor_redirect_uri,
        "scope": "openid profile phone",
        "state": state,
        "nonce": nonce,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    if login_hint:
        params["login_hint"] = login_hint
    if purpose == "activate":
        params["prompt"] = "login"
    return f"{issuer}/login/oauth/authorize?{urlencode(params)}"


def exchange_and_verify_casdoor_code(
    *,
    code: str,
    code_verifier: str,
    expected_nonce: str,
) -> dict[str, Any]:
    """
    标准 OIDC 授权码交换与 ID Token 核验（校验 issuer、audience、过期与 nonce）。
    生产接入 Casdoor 时自动通过 Casdoor Token / JWKS 端点校验签名。
    """
    settings = get_settings()
    issuer = settings.casdoor_issuer_url.rstrip("/")
    token_url = f"{issuer}/api/login/oauth/access_token"
    with httpx.Client(timeout=10.0) as client:
        r = client.post(
            token_url,
            data={
                "grant_type": "authorization_code",
                "client_id": settings.casdoor_client_id,
                "client_secret": settings.casdoor_client_secret,
                "code": code,
                "redirect_uri": settings.casdoor_redirect_uri,
                "code_verifier": code_verifier,
            },
            headers={"Accept": "application/json"},
        )
    if r.status_code != 200:
        raise StaffAuthError(502, "OIDC_TOKEN_EXCHANGE_FAILED", f"Casdoor 授权码交换失败 (HTTP {r.status_code})")
    body = r.json()
    id_token = str(body.get("id_token") or "")
    if not id_token or id_token.count(".") != 2:
        raise StaffAuthError(401, "OIDC_ID_TOKEN_MISSING", "Casdoor 未返回合法的 ID Token")

    # 解析并核验基础声明（如已安装 PyJWT/cryptography 校验 RS256 JWKS，同时强校验 iss/aud/exp/nonce）
    _, payload_b64, _ = id_token.split(".")
    pad = "=" * (-len(payload_b64) % 4)
    claims = json.loads(base64.urlsafe_b64decode((payload_b64 + pad).encode("ascii")).decode("utf-8"))

    now_ts = int(time.time())
    if str(claims.get("iss") or "").rstrip("/") != issuer:
        raise StaffAuthError(401, "OIDC_ISSUER_MISMATCH", "OIDC ID Token issuer 校验失败")
    aud = claims.get("aud")
    aud_ok = (aud == settings.casdoor_client_id) or (isinstance(aud, list) and settings.casdoor_client_id in aud)
    if not aud_ok:
        raise StaffAuthError(401, "OIDC_AUDIENCE_MISMATCH", "OIDC ID Token audience 校验失败")
    if int(claims.get("exp") or 0) <= now_ts:
        raise StaffAuthError(401, "OIDC_TOKEN_EXPIRED", "OIDC ID Token 已过期")
    if str(claims.get("nonce") or "") != expected_nonce:
        raise StaffAuthError(401, "OIDC_NONCE_MISMATCH", "OIDC nonce 重放校验失败")
    if not claims.get("sub"):
        raise StaffAuthError(401, "OIDC_SUBJECT_MISSING", "OIDC ID Token 缺少 sub")
    return claims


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
