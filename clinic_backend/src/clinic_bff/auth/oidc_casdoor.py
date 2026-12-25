import base64
import hashlib
import hmac
import json
import secrets
from urllib.parse import urlencode

import httpx
import jwt
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from ..config import settings
from ..config import cache, transaction
from .patient_session import establish, patient

router=APIRouter(prefix="/api/clinic/auth")
BROWSER="clinic_oidc_browser"


def channel(provider):
    cfg=settings()
    if provider not in {"WECHAT","ALIPAY"} or not cfg.clinic_oidc_issuer.startswith("https://") or not cfg.clinic_oidc_public_key:
        return None
    prefix="clinic_"+provider.lower()
    cid=getattr(cfg,prefix+"_client_id")
    secret=getattr(cfg,prefix+"_client_secret").get_secret_value()
    if getattr(cfg,prefix+"_enabled") and cid and secret:
        return cid,secret
    return None


def redirect_uri():
    return settings().clinic_origin+"/api/clinic/auth/callback"


def start(provider,account=None):
    config=channel(provider)
    if not config: raise HTTPException(404,"该诊所尚未开通此登录方式")
    cfg=settings()
    state,nonce,verifier,browser=[secrets.token_urlsafe(40) for _ in range(4)]
    challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    cache().set("clinic_app:oidc:"+state,json.dumps(dict(nonce=nonce,verifier=verifier,provider=provider,
        browser=browser,account=str(account) if account else None,tenant=cfg.clinic_tenant_id)),ex=300)
    url=cfg.clinic_oidc_issuer.rstrip("/")+"/login/oauth/authorize?"+urlencode(dict(client_id=config[0],
        response_type="code",scope="openid profile",redirect_uri=redirect_uri(),state=state,nonce=nonce,
        code_challenge=challenge,code_challenge_method="S256",prompt="login"))
    return url,browser


def browser_cookie(response,browser):
    response.set_cookie(BROWSER,browser,max_age=300,path="/api/clinic/auth",secure=settings().clinic_cookie_secure,
                        httponly=True,samesite="lax")


@router.get("/oidc/{provider}")
def login(provider:str):
    url,browser=start(provider)
    response=RedirectResponse(url,303)
    browser_cookie(response,browser)
    return response


@router.post("/bind/{provider}")
def bind(provider:str,request:Request,row=Depends(patient)):
    from fastapi.responses import JSONResponse
    url,browser=start(provider,row["account_id"])
    response=JSONResponse({"url":url})
    browser_cookie(response,browser)
    return response


def exchange(provider,code,verifier):
    cid,secret=channel(provider)
    try:
        r=httpx.post(settings().clinic_oidc_issuer.rstrip("/")+"/api/login/oauth/access_token",
            data={"code":code,"grant_type":"authorization_code","client_id":cid,"client_secret":secret,
                  "redirect_uri":redirect_uri(),"code_verifier":verifier},timeout=10)
        r.raise_for_status()
        return r.json()["id_token"]
    except (httpx.HTTPError,ValueError,KeyError):
        raise HTTPException(401,"第三方授权未完成，请重新登录")


def claims(token,cid,nonce):
    cfg=settings()
    try:
        payload=jwt.decode(token,cfg.clinic_oidc_public_key.replace("\\n","\n"),algorithms=["RS256"],
                           audience=cid,issuer=cfg.clinic_oidc_issuer.rstrip("/"),
                           options={"require":["iss","aud","sub","nonce","exp"]})
        if (not hmac.compare_digest(payload["nonce"],nonce) or payload.get("owner")!="clinic-patients"
                or (isinstance(payload["aud"],list) and len(payload["aud"])>1 and payload.get("azp")!=cid)):
            raise ValueError()
        return payload
    except (jwt.PyJWTError,ValueError,TypeError):
        raise HTTPException(401,"患者授权身份校验失败")


@router.get("/callback")
def callback(request:Request,state:str="",code:str=""):
    raw=cache().getdel("clinic_app:oidc:"+state) if 16<=len(state)<=128 else None
    if not raw: raise HTTPException(400,"授权已过期，请重新登录")
    tx=json.loads(raw)
    if (not hmac.compare_digest(tx["browser"],request.cookies.get(BROWSER,"")) or
            tx["tenant"]!=settings().clinic_tenant_id or not code or not channel(tx["provider"])):
        raise HTTPException(400,"授权会话无效")
    if tx["account"] and str(patient(request)["account_id"])!=tx["account"]:
        raise HTTPException(403,"绑定账号已变更")
    cfg=settings()
    provider=tx["provider"]
    p=claims(exchange(provider,code,tx["verifier"]),channel(provider)[0],tx["nonce"])
    subject=hashlib.sha256((cfg.clinic_oidc_issuer+"|"+p["sub"]).encode()).hexdigest()
    response=RedirectResponse("/clinic/me" if tx["account"] else "/",303)
    with transaction() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",(cfg.clinic_tenant_id+provider+subject,))
        identity=conn.execute("""SELECT account_id,is_active FROM clinic_patient_identities WHERE provider=%s
            AND provider_subject=%s FOR UPDATE""",(provider,subject)).fetchone()
        if identity and tx["account"] and str(identity["account_id"])!=tx["account"]:
            raise HTTPException(409,"此登录方式已关联其他账号")
        if identity and not identity["is_active"] and not tx["account"]:
            raise HTTPException(403,"该登录方式已解绑")
        account=tx["account"] or (identity and identity["account_id"])
        if not account:
            account=conn.execute("INSERT INTO clinic_patient_accounts(tenant_id) VALUES(%s) RETURNING account_id",
                                 (cfg.clinic_tenant_id,)).fetchone()["account_id"]
        row=conn.execute("SELECT * FROM clinic_patient_accounts WHERE account_id=%s FOR UPDATE",(account,)).fetchone()
        if not row or row["status"]!="ACTIVE": raise HTTPException(403,"账号不可用")
        conn.execute("""INSERT INTO clinic_patient_identities(tenant_id,account_id,provider,provider_subject)
           VALUES(%s,%s,%s,%s) ON CONFLICT(tenant_id,provider,provider_subject) DO UPDATE SET is_active=true""",
           (cfg.clinic_tenant_id,account,provider,subject))
        if tx["account"]:
            row=conn.execute("UPDATE clinic_patient_accounts SET auth_version=auth_version+1 WHERE account_id=%s RETURNING *",
                             (account,)).fetchone()
        establish(row,response)
    response.delete_cookie(BROWSER,path="/api/clinic/auth")
    return response


identity_router = APIRouter(prefix="/api/clinic/auth")

@identity_router.delete("/identities/{provider}")
def unlink(provider:str,row=Depends(patient)):
    from fastapi.responses import JSONResponse
    from .patient_session import enabled
    response=JSONResponse({"message":"登录方式已解绑"})
    with transaction() as conn:
        conn.execute("SELECT 1 FROM clinic_patient_accounts WHERE account_id=%s FOR UPDATE",(row["account_id"],))
        methods=conn.execute("SELECT provider FROM clinic_patient_identities WHERE account_id=%s AND is_active",
                             (row["account_id"],)).fetchall()
        remaining=[m["provider"] for m in methods if m["provider"]!=provider]
        if not any((m=="SMS" and enabled()) or channel(m) for m in remaining):
            raise HTTPException(409,"请保留一种可用登录方式")
        updated=conn.execute("""UPDATE clinic_patient_identities SET is_active=false WHERE account_id=%s
            AND provider=%s AND is_active RETURNING identity_id""",(row["account_id"],provider)).fetchone()
        if not updated: raise HTTPException(404,"未找到该登录方式")
        row=conn.execute("UPDATE clinic_patient_accounts SET auth_version=auth_version+1 WHERE account_id=%s RETURNING *",
                         (row["account_id"],)).fetchone()
        establish(row,response)
    return response
