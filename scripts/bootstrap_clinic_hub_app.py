"""在中台部署机初始化诊所专用角色及最小权限应用，已有凭证不会轮换。"""
from pathlib import Path
import secrets
import sys

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
from dotenv import dotenv_values, set_key

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from dental_hub.config import get_settings
from dental_hub.mcp_server.auth_and_quota import get_auth_registry

TOOLS = ("register_new_patient_intake", "query_verified_pricing_and_inventory", "search_grounded_medical_sop",
         "query_schedule_and_validate_booking", "create_appointment_draft", "create_followup_draft",
         "get_patient_memory_bundle", "verify_agent_response", "submit_interaction_feedback",
         "run_clinical_agent_turn", "resolve_patient_delivery_identity")


def provision():
    hub = get_settings()
    env = ROOT / ".env"
    values = dotenv_values(env)
    app_id = "CLINIC_FRONT_DESK_APP"
    registry = get_auth_registry()
    with psycopg.connect(hub.admin_dsn) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('clinic_bootstrap'))")
        role = conn.execute("SELECT 1 FROM pg_roles WHERE rolname='clinic_bff_login'").fetchone()
        if not role:
            password = secrets.token_urlsafe(40)
            conn.execute(sql.SQL("CREATE ROLE clinic_bff_login LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD {}")
                         .format(sql.Literal(password)))
            set_key(str(env), "CLINIC_DB_DSN", make_conninfo(host=hub.postgres_host, port=hub.postgres_port,
                    dbname=hub.postgres_db, user="clinic_bff_login", password=password))
        elif not values.get("CLINIC_DB_DSN"):
            raise RuntimeError("已有诊所数据库角色，请提供该角色连接配置后重试")
        conn.execute("GRANT clinic_service_role TO clinic_bff_login")
        registered = next((app for app in registry.list_apps() if app["app_id"] == app_id), None)
        if registered:
            principal = registry.authenticate_api_key(values.get("CLINIC_HUB_API_KEY") or "")
            if (principal.app_id != app_id or principal.allowed_roles != {"FRONT_DESK"}
                    or principal.allowed_tools != set(TOOLS) or principal.tenant_id != hub.default_tenant_id
                    or principal.branch_id != hub.default_branch_id):
                raise RuntimeError("已有应用权限与诊所配置不一致，请核对")
        else:
            created = registry.register_app(app_id=app_id, app_name="诊所患者客服", tenant_id=hub.default_tenant_id,
                        branch_id=hub.default_branch_id, allowed_roles=["FRONT_DESK"], allowed_tools=list(TOOLS))
            set_key(str(env), "CLINIC_HUB_API_KEY", created["api_key"])
        for key, value in {"CLINIC_REDIS_URL": hub.redis_url, "CLINIC_TENANT_ID": hub.default_tenant_id,
                           "CLINIC_BRANCH_ID": hub.default_branch_id}.items():
            if not values.get(key):
                set_key(str(env), key, value)
    if not values.get("CLINIC_PHONE_SECRET"):
        set_key(str(env), "CLINIC_PHONE_SECRET", secrets.token_hex(32))
    print("诊所数据库角色与中台客服应用已就绪")


if __name__ == "__main__":
    provision()
