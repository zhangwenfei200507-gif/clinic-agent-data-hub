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


import hashlib
from typing import Literal



def phone_hash(phone):
    return hmac.new(settings().clinic_phone_secret.get_secret_value().encode(), phone.encode(), hashlib.sha256).hexdigest()


def prefix():
    return "clinic_app:sms:" + settings().clinic_tenant_id + ":"


def mailbox(digest):
    return prefix() + "test:" + digest


def enabled():
    cfg=settings()
    if cfg.clinic_sms_test_mode:
        return cfg.app_env != "production"
    return bool(cfg.clinic_sms_provider=="aliyun" and cfg.clinic_sms_access_key.get_secret_value()
                and cfg.clinic_sms_secret.get_secret_value() and cfg.clinic_sms_sign and cfg.clinic_sms_template)


def deliver(phone,code):
    from alibabacloud_dysmsapi20170525.client import Client
    from alibabacloud_dysmsapi20170525.models import SendSmsRequest
    from alibabacloud_tea_openapi.models import Config
    cfg=settings()
    config=Config(access_key_id=cfg.clinic_sms_access_key.get_secret_value(),
                  access_key_secret=cfg.clinic_sms_secret.get_secret_value(),endpoint="dysmsapi.aliyuncs.com",
                  connect_timeout=4000,read_timeout=8000)
    result=Client(config).send_sms(SendSmsRequest(phone_numbers=phone,sign_name=cfg.clinic_sms_sign,
                  template_code=cfg.clinic_sms_template,template_param=json.dumps({"code":code})))
    if result.body.code!="OK":
        raise RuntimeError("运营商未接受本次发送请求")


def send(phone, ip) -> Literal["test_mailbox", "provider_accepted"]:
    if not enabled():
        raise HTTPException(503, "诊所尚未开通短信登录")
    digest = phone_hash(phone)
    base = prefix()
    code = str(secrets.randbelow(1000000)).zfill(6)
    verdict = cache().eval("""
        if redis.call('exists',KEYS[1])==1 or tonumber(redis.call('get',KEYS[2]) or 0)>=10
            or tonumber(redis.call('get',KEYS[3]) or 0)>=30 then return 0 end
        redis.call('set',KEYS[1],1,'EX',60)
        for i=2,3 do
            if redis.call('incr',KEYS[i])==1 then redis.call('expire',KEYS[i],tonumber(ARGV[i])) end
        end
        redis.call('set',KEYS[4],ARGV[1],'EX',300)
        redis.call('del',KEYS[5])
        return 1
    """, 5, base+"wait:"+digest, base+"day:"+digest, base+"ip:"+phone_hash(ip),
        base+"code:"+digest, base+"attempt:"+digest, phone_hash(digest+code), 86400, 3600)
    if not verdict:
        raise HTTPException(429, "验证码发送频繁，请稍后再试")
    if settings().clinic_sms_test_mode:
        cache().set(mailbox(digest), code, ex=300)
        return "test_mailbox"
    try:
        deliver(phone, code)
    except Exception:
        cache().delete(base+"code:"+digest)
        raise HTTPException(503, "短信发送失败，请稍后重试") from None
    return "provider_accepted"


def verify(phone, code):
    digest = phone_hash(phone)
    base = prefix()
    result = cache().eval("""
        local stored=redis.call('get',KEYS[1])
        if not stored then return 0 end
        local tries=redis.call('incr',KEYS[2])
        redis.call('expire',KEYS[2],300)
        if stored==ARGV[1] then redis.call('del',KEYS[1],KEYS[2],KEYS[3]); return 1 end
        if tries>=5 then redis.call('del',KEYS[1],KEYS[3]) end
        return 0
    """, 3, base+"code:"+digest, base+"attempt:"+digest, mailbox(digest), phone_hash(digest+code))
    if not result:
        raise HTTPException(401, "验证码无效或已过期")
