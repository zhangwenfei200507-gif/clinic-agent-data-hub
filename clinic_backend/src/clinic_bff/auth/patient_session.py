import hashlib
import hmac
import json
import secrets
import time

from fastapi import HTTPException, Request, Response

from ..config import is_local_host, settings
from ..config import cache, transaction

SESSION = "clinic_patient_session"
CSRF = "clinic_patient_csrf"
IDLE = 86400
ABSOLUTE = 7 * IDLE


def key(token):
    return "clinic_app:patient_sess:" + token


def same_origin(request):
    if request.headers.get("origin") != settings().clinic_origin:
        raise HTTPException(403, "请从诊所页面重新操作")


def local_patient_demo(request: Request) -> bool:
    cfg = settings()
    return (
        cfg.clinic_patient_demo_login and cfg.app_env.strip().lower() == "local_dev"
        and request.client is not None and is_local_host(request.client.host)
    )


def establish(row, response: Response, *, demo_new: bool = False):
    if row["status"] != "ACTIVE":
        raise HTTPException(403, "账号已停用，请联系诊所")
    token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    value = dict(account_id=str(row["account_id"]), version=row["auth_version"], issued=int(time.time()),
                 tenant=settings().clinic_tenant_id, csrf=csrf, demo_new=demo_new)
    cache().set(key(token), json.dumps(value), ex=IDLE)
    index="clinic_app:account_sessions:"+str(row["account_id"])
    now=int(time.time())
    with cache().pipeline() as pipe:
        pipe.zremrangebyscore(index,0,now-ABSOLUTE)
        pipe.zadd(index,{token:now})
        pipe.expire(index,ABSOLUTE)
        pipe.execute()
    for name, val, path in [(SESSION, token, "/api/clinic"), (CSRF, csrf, "/")]:
        response.set_cookie(name, val, max_age=ABSOLUTE, path=path, secure=settings().clinic_cookie_secure,
                            httponly=name == SESSION, samesite="lax")


def patient(request: Request):
    token = request.cookies.get(SESSION, "")
    raw = cache().get(key(token)) if token else None
    if not raw:
        raise HTTPException(401, "请先登录患者账号")
    state = json.loads(raw)
    remaining = state["issued"] + ABSOLUTE - int(time.time())
    if remaining <= 0 or state["tenant"] != settings().clinic_tenant_id:
        raise HTTPException(401, "患者会话已过期")
    with transaction() as conn:
        row = conn.execute("SELECT * FROM clinic_patient_accounts WHERE account_id=%s AND status='ACTIVE'",
                           (state["account_id"],)).fetchone()
    if not row or row["auth_version"] != state["version"]:
        raise HTTPException(401, "请重新登录")
    cfg = settings()
    request.state.demo_new = state.get("demo_new") is True
    if request.state.demo_new and not local_patient_demo(request):
        raise HTTPException(401, "体验会话已关闭")
    if row["account_id"] == cfg.clinic_linked_demo_account_id:
        if (not cfg.clinic_patient_demo_login or cfg.app_env.strip().lower() != "local_dev"
                or request.client is None or not is_local_host(request.client.host)):
            raise HTTPException(401, "体验会话已关闭")
        if request.method not in {"GET", "HEAD"} and request.url.path.startswith((
            "/api/clinic/profile/", "/api/clinic/auth/bind", "/api/clinic/auth/identities/",
        )):
            raise HTTPException(403, "该体验账号使用预置的合成档案")
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        same_origin(request)
        if not all(hmac.compare_digest(state["csrf"], item) for item in
                   (request.headers.get("X-CSRF-Token", ""), request.cookies.get(CSRF, ""))):
            raise HTTPException(403, "请刷新页面后重试")
    cache().expire(key(token), min(IDLE, remaining))
    return row


def phone_hash(phone: str) -> str:
    return hmac.new(settings().clinic_phone_secret.get_secret_value().encode(), phone.encode(), hashlib.sha256).hexdigest()


