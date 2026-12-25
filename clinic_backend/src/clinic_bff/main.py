from uuid import uuid4
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from psycopg import Error
from redis.exceptions import RedisError

from .config import cache, transaction
from .hub_client import hub
from .auth.patient_auth_api import router as auth
from .profile.profile_link_api import router as profiles
from .profile.profile_link_api import records_router as records
from .auth.doctor_bridge import router as doctors
from .consult.patient_chat_api import router as consult
from .appointments.appointment_api import router as appointments
from .consult.doctor_inbox_api import router as inbox
from .auth.doctor_bridge import actor
from .pilot.pilot_api import router as pilot
from .imaging import router as imaging
from .encounters.encounter_api import router as outpatient
from .encounters.imaging_orders import router as imaging_orders, patient_router as external_images
from .encounters.patient_billing import router as billing
from .encounters.care_api import router as care
from .dental_twin_api import router as dental_twin

from .config import settings
from .clinical_core import last_startup_report, verify_clinical_core_startup

@asynccontextmanager
async def lifespan(_):
    settings()
    verify_clinical_core_startup(raise_on_failure=True)
    yield

app = FastAPI(title="口腔诊所服务平台", docs_url=None, redoc_url=None,lifespan=lifespan)
app.include_router(auth)
app.include_router(profiles)
app.include_router(records)
app.include_router(doctors)
app.include_router(consult)
app.include_router(appointments)
app.include_router(inbox)
from .auth.oidc_casdoor import identity_router
app.include_router(identity_router)
if settings().clinic_oidc_issuer and settings().clinic_oidc_public_key:
    from .auth.oidc_casdoor import router as social
    app.include_router(social)

@app.get("/api/staff/session")
def staff_session(request: Request):
    landing = {"ADMIN":"/settlement","DOCTOR":"/doctor/encounters","IMAGING":"/imaging","NURSE":"/doctor/nursing"}
    staff = actor(request, set(landing))
    return {"role":staff["role"], "display_name":staff["display_name"],
            "branch_id":staff["current_branch_id"],"default_route":landing[staff["role"]]}

app.include_router(pilot)
app.include_router(imaging)
app.include_router(outpatient)
app.include_router(imaging_orders)
app.include_router(external_images)
app.include_router(care)
app.include_router(billing)
app.include_router(dental_twin)


@app.middleware("http")
async def request_identity(request: Request, call_next):
    cfg = settings()
    if (cfg.app_env=='local_dev' and cfg.clinic_patient_demo_login
            and (request.url.path.rstrip('/').lower().startswith('/api/clinic/appointments')
                 or request.url.path.startswith('/api/doctor/drafts/'))):
        return JSONResponse({'detail':'本店支持直接就诊，请前往账单与就诊。'},status_code=410)
    secure = request.url.scheme == 'https'
    if cfg.enforce_https and not secure and cfg.clinic_trust_proxy_headers and request.client:
        trusted_ips = {ip.strip() for ip in cfg.clinic_trusted_proxy_ips.split(',')}
        forwarded = request.headers.getlist('x-forwarded-proto')
        secure = request.client.host in trusted_ips and len(forwarded) == 1 and forwarded[0].strip().lower() == 'https'
    if cfg.enforce_https and not secure:
        return JSONResponse({"detail":"请使用安全连接"},status_code=403)
    response = await call_next(request)
    if cfg.enforce_https:
        response.headers['Strict-Transport-Security'] = 'max-age=31536000; includeSubDomains'
    response.headers["X-Request-Id"] = str(uuid4())
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/api/clinic/health")
def health():
    database = redis = reachable = False
    try:
        with transaction() as conn:
            database = bool(conn.execute("SELECT 1 FROM clinic_patient_accounts LIMIT 0").description)
        redis = bool(cache().ping())
    except (Error, RedisError):
        pass
    try:
        with hub() as client:
            response = client.get("/health", timeout=4)
            reachable = response.is_success and response.json().get("service") == "dental-agent-mcp-gateway"
    except (httpx.HTTPError, ValueError):
        pass
    native_report = last_startup_report() or verify_clinical_core_startup(raise_on_failure=False)
    native_ok = bool(native_report.get("ok"))
    return JSONResponse(
        {
            "hub_reachable": reachable,
            "database": database,
            "redis": redis,
            "native_core": native_report,
        },
        status_code=200 if all((reachable, database, redis, native_ok)) else 503,
    )
