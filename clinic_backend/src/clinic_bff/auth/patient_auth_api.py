import re
from typing import Literal
from unicodedata import normalize
from uuid import UUID, uuid4

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from . import patient_session as sms
from .patient_session import CSRF, SESSION, establish, key, local_patient_demo, patient, same_origin
from ..config import settings
from ..config import cache, transaction
from ..hub_client import hub, read_resource, resolve_delivery_identities, tool
from ..consult.thread_service import enqueue_feedback
from ..consult.thread_service import append

router = APIRouter(prefix="/api/clinic")


class Phone(BaseModel):
    phone: str = Field(pattern=r"^1[3-9][0-9]{9}$")

    @field_validator("phone", mode="before")
    @classmethod
    def normalize_phone(cls, value):
        if isinstance(value, str):
            return re.sub(r"[\s-]+", "", normalize("NFKC", value)).removeprefix("+86")
        return value


class Verification(Phone):
    code: str = Field(pattern=r"^[0-9]{6}$")

    @field_validator("code", mode="before")
    @classmethod
    def normalize_code(cls, value):
        if isinstance(value, str):
            return "".join(normalize("NFKC", value).split())
        return value


@router.get("/auth/start")
def capabilities(request: Request):
    from .oidc_casdoor import channel
    cfg = settings()
    demo_ready = local_patient_demo(request)
    return dict(sms_enabled=sms.enabled(), sms_test_mode=cfg.clinic_sms_test_mode,
                patient_demo_login=demo_ready, linked_demo_available=demo_ready,
                wechat_enabled=bool(channel("WECHAT")), alipay_enabled=bool(channel("ALIPAY")), clinic_name=cfg.clinic_name,
                default_branch_id=cfg.clinic_branch_id)


def _require_synthetic_demo_hub(request: Request) -> None:
    if not local_patient_demo(request):
        raise HTTPException(404, "当前环境未开启患者体验")
    try:
        with hub() as client:
            health = client.get("/health", timeout=4)
            health.raise_for_status()
            synthetic = health.json().get("is_synthetic_mode") is True
    except (httpx.HTTPError, ValueError):
        raise HTTPException(503, "暂时无法核验体验环境，请稍后重试") from None
    if not synthetic:
        raise HTTPException(403, "患者体验仅对合成数据环境开放")


def _resolve_local_patient_name(patient_uuid: str, *, purpose: str = "CLINIC_DELIVERY_DISPLAY") -> str | None:
    """经标准 MCP 工具 `resolve_patient_delivery_identity` 受控获取患者中文姓名，彻底消除跨包直导 Vault。"""
    if settings().app_env.strip().lower() != "local_dev":
        return None
    uid = str(patient_uuid or "").strip()
    if not uid:
        return None
    mapping = resolve_delivery_identities([uid], purpose=purpose)
    return mapping.get(uid)


@router.get("/auth/demo-patients")
def list_demo_patients(request: Request):
    """本地测试专用：通过标准 MCP Resource + 批量受控身份工具列出数据中台已有档案患者，供患者端下拉框任意点选进入。"""
    _require_synthetic_demo_hub(request)
    payload = read_resource("dental-hub://patients/directory?limit=100&page=1")

    items = payload.get("items") or []
    all_pids = [str(item["patient_uuid"]) for item in items if item.get("patient_uuid")]
    name_map = (
        resolve_delivery_identities(all_pids, purpose="DEMO_PATIENT_PICKER")
        if settings().app_env.strip().lower() == "local_dev"
        else {}
    )
    result = []
    for item in items:
        pid = item.get("patient_uuid")
        if not pid:
            continue
        pid_str = str(pid)
        stable_code = item.get("stable_code") or pid_str[-8:]
        real_name = name_map.get(pid_str)
        display_name = real_name or item.get("display_label") or stable_code
        result.append({
            "patient_uuid": pid_str,
            "full_name": real_name or "",
            "display_label": display_name,
            "stable_code": stable_code,
            "gender": item.get("gender") or "UNKNOWN",
            "age_group": item.get("age_group") or "",
            "age_months": item.get("age_months"),
            "age_years": item.get("age_years"),
            "age_display": item.get("age_display") or "",
            "branch_id": item.get("branch_id") or settings().clinic_branch_id,
            "lifecycle_stage": item.get("lifecycle_stage") or "ACTIVE_PATIENT",
            "last_visit_date": item.get("last_visit_date"),
            "has_alerts": bool(item.get("has_alerts")),
            "alert_count": int(item.get("alert_count") or 0),
        })
    result.sort(
        key=lambda x: (
            not bool(x["full_name"]),
            not x["has_alerts"],
            -(x["alert_count"]),
            x["last_visit_date"] is None,
            x["display_label"],
        )
    )
    return {"total": len(result), "items": result}


class DemoSelection(BaseModel):
    profile: Literal["new", "linked"] = "new"
    patient_uuid: UUID | None = None


class DemoNewPatientRegister(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    full_name: str = Field(min_length=1, max_length=64)
    contact_phone: str = Field(pattern=r"^1[3-9][0-9]{9}$")
    gender: Literal["MALE", "FEMALE", "UNKNOWN"] = "UNKNOWN"
    age_years: int | None = Field(default=None, ge=1, le=120)
    allergies: str = Field(default="", max_length=200)
    medications: str = Field(default="", max_length=200)
    chief_complaint: str = Field(min_length=1, max_length=500)

    @field_validator("contact_phone", mode="before")
    @classmethod
    def _clean_phone(cls, value):
        if isinstance(value, str):
            return re.sub(r"[\s-]+", "", normalize("NFKC", value)).removeprefix("+86")
        return value


@router.post("/auth/demo-register", status_code=201)
def demo_new_patient_register(body: DemoNewPatientRegister, request: Request, response: Response):
    """
    无档案新患者弹窗填写建档全链路：
      1. 在诊所库建号 -> 在数据中台真实写入新患者档案（patient_master_index + Local Vault）；
      2. 自动建立 SELF + VERIFIED 患者档案绑定；
      3. 第一时间创建并绑定 AI 客服会话，将建档档案与主诉同步给 AI 客服；
      4. 立即将新客临床建档主诉/过敏/用药入队 clinic_feedback_jobs，触发数据中台 Agent 全自动清洗。
    """
    _require_synthetic_demo_hub(request)
    same_origin(request)
    cfg = settings()

    allergies_list = [s.strip() for s in re.split(r"[,，、;；\s]+", body.allergies) if s.strip()][:10]
    meds_list = [s.strip() for s in re.split(r"[,，、;；\s]+", body.medications) if s.strip()][:10]
    masked = body.contact_phone[:3] + "****" + body.contact_phone[-4:]

    # 1. 先调用数据中台预建档工具：真实落库至数据中台 patient_master_index 与本地加密 Vault
    #    （避免提前落孤儿诊所账号；若同一姓名+手机号重复建档，后续直接复用该档案已绑定的唯一主账号）
    intake_args = {
        "synthetic_intake_id": str(uuid4()),
        "full_name": body.full_name,
        "unverified_phone": body.contact_phone,
        "gender": body.gender,
        "chief_complaint": body.chief_complaint,
        "allergies": allergies_list,
        "medications": meds_list,
    }
    if body.age_years is not None:
        intake_args["age_years"] = body.age_years
    intake_res = tool("register_new_patient_intake", intake_args)["data"]
    patient_uuid = intake_res["patient_uuid"]

    # 2. 拼装建档同步摘要（传给 AI 客服 + 入队数据中台清洗）
    profile_lines = [f"新患者建档信息已同步：主诉「{body.chief_complaint}」"]
    if body.gender != "UNKNOWN":
        profile_lines.append("性别：" + ("男" if body.gender == "MALE" else "女"))
    if body.age_years is not None:
        profile_lines.append(f"年龄：{body.age_years}岁")
    if allergies_list:
        profile_lines.append("过敏史：" + "、".join(allergies_list))
    if meds_list:
        profile_lines.append("当前用药：" + "、".join(meds_list))
    intake_clinical_text = "；".join(profile_lines)

    with transaction() as conn:
        # 严格遵循 clinic_single_owner 唯一索引：若该 patient_uuid 已有活跃 SELF+VERIFIED 主账号，直接复用并刷新显示名称
        account_row = conn.execute(
            """SELECT a.* FROM clinic_patient_accounts a
               JOIN clinic_patient_profile_links l USING(tenant_id, account_id)
               WHERE l.tenant_id=%s AND l.branch_id=%s AND l.patient_uuid=%s
                 AND l.relation_type='SELF' AND l.link_status='VERIFIED'
                 AND a.status='ACTIVE'
               ORDER BY a.created_at DESC LIMIT 1 FOR UPDATE OF a""",
            (cfg.clinic_tenant_id, cfg.clinic_branch_id, patient_uuid),
        ).fetchone()
        if account_row:
            account_row = conn.execute(
                """UPDATE clinic_patient_accounts
                   SET display_alias=%s, phone_masked=%s, updated_at=now()
                   WHERE account_id=%s RETURNING *""",
                (body.full_name, masked, account_row["account_id"]),
            ).fetchone()
        else:
            account_row = conn.execute(
                "INSERT INTO clinic_patient_accounts(tenant_id,display_alias,phone_masked) VALUES(%s,%s,%s) RETURNING *",
                (cfg.clinic_tenant_id, body.full_name, masked),
            ).fetchone()
            conn.execute(
                """INSERT INTO clinic_patient_profile_links(tenant_id,branch_id,account_id,patient_uuid,
                   relation_type,link_status,verified_by,verified_at)
                   VALUES(%s,%s,%s,%s,'SELF','VERIFIED','DEMO_INTAKE',now())
                   ON CONFLICT DO NOTHING""",
                (cfg.clinic_tenant_id, cfg.clinic_branch_id, account_row["account_id"], patient_uuid),
            )
        account_id = account_row["account_id"]

        thread = conn.execute(
            """INSERT INTO clinic_consult_threads(tenant_id,branch_id,account_id,patient_uuid,status)
               VALUES(%s,%s,%s,%s,'AI_ACTIVE') RETURNING *""",
            (cfg.clinic_tenant_id, cfg.clinic_branch_id, account_id, patient_uuid),
        ).fetchone()
        msg_id = append(conn, thread, "PATIENT", account_id, intake_clinical_text, flags={"source": "NEW_PATIENT_INTAKE"})
        append(
            conn,
            thread,
            "AI_CUSTOMER_SERVICE",
            "诊所智能客服",
            f"您好，您的档案已建立，主诉已提交整理。您可以继续咨询，或在「我的账单」查看主治医生已执行的项目与发放物品。",
            flags={"source": "NEW_PATIENT_INTAKE_ACK"},
        )
        # 立即入队数据中台全自动清洗引擎（不阻塞前台响应）
        enqueue_feedback(conn, thread, "SYSTEM", "CLINIC_FRONT_DESK_AGENT", [msg_id], event_id=msg_id)
        establish(account_row, response, demo_new=False)

    return {
        "authenticated": True,
        "patient_uuid": str(patient_uuid),
        "thread_id": str(thread["thread_id"]),
    }


@router.post("/auth/demo")
def demo_login(request: Request, response: Response, choice: DemoSelection | None = None):
    _require_synthetic_demo_hub(request)
    same_origin(request)
    cfg = settings()
    with transaction() as conn:
        linked = choice is not None and choice.profile == "linked"
        if linked and choice is not None and choice.patient_uuid is not None:
            # 下拉框直选任意数据中台患者：按 patient_uuid 复用或新建独立本地体验账号，并写入真实中文姓名
            target_pid = choice.patient_uuid
            real_name = _resolve_local_patient_name(str(target_pid)) or f"患者 {str(target_pid)[-4:]}"
            row = conn.execute(
                """SELECT a.* FROM clinic_patient_accounts a
                   JOIN clinic_patient_profile_links l USING(tenant_id,account_id)
                   WHERE l.tenant_id=%s AND l.branch_id=%s AND l.patient_uuid=%s
                     AND l.link_status='VERIFIED' AND l.relation_type='SELF'
                     AND a.status='ACTIVE'
                   ORDER BY a.created_at DESC LIMIT 1 FOR UPDATE OF a""",
                (cfg.clinic_tenant_id, cfg.clinic_branch_id, target_pid),
            ).fetchone()
            if row:
                if row["display_alias"] != real_name:
                    row = conn.execute(
                        "UPDATE clinic_patient_accounts SET display_alias=%s, updated_at=now() WHERE account_id=%s RETURNING *",
                        (real_name, row["account_id"]),
                    ).fetchone()
            else:
                row = conn.execute(
                    "INSERT INTO clinic_patient_accounts(tenant_id,display_alias) VALUES(%s,%s) RETURNING *",
                    (cfg.clinic_tenant_id, real_name),
                ).fetchone()
                conn.execute(
                    """INSERT INTO clinic_patient_profile_links(tenant_id,branch_id,account_id,patient_uuid,
                       relation_type,link_status,verified_by,verified_at)
                       VALUES(%s,%s,%s,%s,'SELF','VERIFIED','LOCAL_SYNTHETIC_DEMO',now())
                       ON CONFLICT DO NOTHING""",
                    (cfg.clinic_tenant_id, cfg.clinic_branch_id, row["account_id"], target_pid),
                )
        elif linked:
            row = conn.execute(
                """SELECT a.* FROM clinic_patient_accounts a
                   JOIN clinic_patient_profile_links l USING(tenant_id,account_id)
                   WHERE a.account_id=%s AND l.branch_id=%s AND l.link_status='VERIFIED'
                     AND l.relation_type='SELF' AND l.verified_by='LOCAL_SYNTHETIC_DEMO'
                     AND a.phone_sha256 IS NULL AND a.status='ACTIVE'
                     AND (l.expires_at IS NULL OR l.expires_at>now())
                     AND NOT EXISTS (SELECT 1 FROM clinic_patient_identities i
                         WHERE i.tenant_id=a.tenant_id AND i.account_id=a.account_id AND i.is_active)""",
                (cfg.clinic_linked_demo_account_id, cfg.clinic_branch_id),
            ).fetchone()
            if not row:
                raise HTTPException(404, "请先在下拉框中选择一位数据中台患者")
        else:
            row = conn.execute(
                "INSERT INTO clinic_patient_accounts(tenant_id,display_alias) VALUES(%s,'体验患者') RETURNING *",
                (cfg.clinic_tenant_id,),
            ).fetchone()
        establish(row, response, demo_new=not linked)
    return {"authenticated": True}


@router.post("/auth/sms/send")
def send(body: Phone, request: Request):
    same_origin(request)
    delivery = sms.send(body.phone, request.client.host)
    return {"cooldown_seconds": 60, "expires_in_seconds": 300, "delivery": delivery}


@router.post("/auth/sms/verify")
def login(body: Verification, request: Request, response: Response):
    same_origin(request)
    if not sms.enabled():
        raise HTTPException(503, "短信登录暂不可用")
    sms.verify(body.phone, body.code)
    digest = sms.phone_hash(body.phone)
    tenant = settings().clinic_tenant_id
    with transaction() as conn:
        row = conn.execute("""INSERT INTO clinic_patient_accounts(tenant_id,phone_sha256,phone_masked)
            VALUES(%s,%s,%s) ON CONFLICT(tenant_id,phone_sha256) DO UPDATE SET updated_at=now()
            RETURNING *""", (tenant, digest, body.phone[:3]+"****"+body.phone[-4:])).fetchone()
        conn.execute("""INSERT INTO clinic_patient_identities(tenant_id,account_id,provider,provider_subject)
                    VALUES(%s,%s,'SMS',%s) ON CONFLICT DO NOTHING""", (tenant,row["account_id"],digest))
        identity = conn.execute("""SELECT is_active FROM clinic_patient_identities WHERE provider='SMS'
                               AND provider_subject=%s AND account_id=%s""", (digest,row["account_id"])).fetchone()
        if not identity or not identity["is_active"]:
            raise HTTPException(403, "该登录方式已解绑")
        establish(row, response)
    return {"authenticated": True}


@router.get("/me")
def me(request: Request, row=Depends(patient)):
    from ..profile.profile_link_api import profiles
    with transaction() as conn:
        methods = conn.execute("SELECT provider FROM clinic_patient_identities WHERE account_id=%s AND is_active",
                               (row["account_id"],)).fetchall()
    raw_profiles = profiles(row["account_id"])
    enriched_profiles = []
    primary_real_name: str | None = None
    for p in raw_profiles:
        item = dict(p)
        resolved = _resolve_local_patient_name(str(p["patient_uuid"]))
        if resolved:
            item["patient_name"] = resolved
            if p["relation_type"] == "SELF" and not primary_real_name:
                primary_real_name = resolved
        enriched_profiles.append(item)

    alias = (row.get("display_alias") or "").strip()
    if primary_real_name and (not alias or alias.startswith("中台患者") or alias in ("体验患者", "体验账号")):
        display_name = primary_real_name
    else:
        display_name = alias or primary_real_name or (row["phone_masked"] or "就诊患者")

    return dict(
        account_id=row["account_id"],
        display_name=display_name,
        phone_masked=row["phone_masked"],
        profiles=enriched_profiles,
        demo_new=request.state.demo_new,
        providers=[item["provider"] for item in methods],
    )


@router.get("/auth/devices")
def devices(request:Request,row=Depends(patient)):
    import json
    tokens=cache().zrevrange("clinic_app:account_sessions:"+str(row["account_id"]),0,-1)
    result=[]
    for token in tokens:
        raw=cache().get(key(token))
        if raw:
            state=json.loads(raw)
            if state["version"]==row["auth_version"] and state["tenant"]==row["tenant_id"]:
                result.append({"current":token==request.cookies.get(SESSION),"issued":state["issued"]})
    return result


@router.post("/auth/bind-sms")
def bind_sms(body:Verification,response:Response,row=Depends(patient)):
    if not sms.enabled(): raise HTTPException(503,"未开通短信渠道")
    sms.verify(body.phone,body.code)
    digest=sms.phone_hash(body.phone)
    with transaction() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",(digest,))
        existing=conn.execute("SELECT account_id FROM clinic_patient_identities WHERE provider='SMS' AND provider_subject=%s",
                              (digest,)).fetchone()
        if existing and existing["account_id"]!=row["account_id"]: raise HTTPException(409,"此手机号已被其他账号绑定")
        if row["phone_sha256"] and row["phone_sha256"]!=digest: raise HTTPException(409,"更换预留手机号请联系诊所核验")
        conn.execute("""INSERT INTO clinic_patient_identities(tenant_id,account_id,provider,provider_subject)
            VALUES(%s,%s,'SMS',%s) ON CONFLICT(tenant_id,provider,provider_subject) DO UPDATE SET is_active=true""",
            (row["tenant_id"],row["account_id"],digest))
        row=conn.execute("""UPDATE clinic_patient_accounts SET phone_sha256=%s,phone_masked=%s,auth_version=auth_version+1
            WHERE account_id=%s RETURNING *""",(digest,body.phone[:3]+"****"+body.phone[-4:],row["account_id"])).fetchone()
        establish(row,response)
    return {"message":"已绑定手机号"}


@router.post('/auth/devices/revoke-others')
def revoke_other_devices(request: Request, response: Response, row=Depends(patient)):
    with transaction() as conn:
        renewed = conn.execute("""UPDATE clinic_patient_accounts SET auth_version=auth_version+1
            WHERE account_id=%s AND auth_version=%s AND status='ACTIVE' RETURNING *""",
            (row['account_id'], row['auth_version'])).fetchone()
        if not renewed:
            raise HTTPException(409, '登录状态已经更新，请重新登录')
        establish(renewed, response, demo_new=request.state.demo_new)
    cache().delete(key(request.cookies[SESSION]))
    return {'message': '其他设备已下线'}


@router.post("/auth/logout")
def logout(request: Request, response: Response, row=Depends(patient)):
    with transaction() as conn:
        conn.execute("UPDATE clinic_patient_accounts SET auth_version=auth_version+1 WHERE account_id=%s",
                     (row["account_id"],))
    cache().delete(key(request.cookies[SESSION]))
    response.delete_cookie(SESSION, path="/api/clinic")
    response.delete_cookie(CSRF, path="/")
    return {"message":"已退出登录"}
