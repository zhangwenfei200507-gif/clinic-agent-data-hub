"""在本机合成库中为诊所体验入口准备一个有档案的患者。"""
from pathlib import Path
import sys
from uuid import uuid4

from dotenv import dotenv_values, set_key

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "clinic_backend" / "src")]

from clinic_bff.config import settings as clinic_settings
from dental_hub.config import get_settings
from dental_hub.db import admin_connection
from dental_hub.mcp_server.clinic_agents import resolve_patient_uuid


def main():
    hub, clinic = get_settings(), clinic_settings()
    if (not hub.demo_login_helpers_enabled or not clinic.clinic_patient_demo_login
            or clinic.clinic_tenant_id != hub.default_tenant_id
            or clinic.clinic_branch_id != hub.default_branch_id):
        raise SystemExit("需要在同一机构和门店的本机合成环境运行。")
    sample, _ = resolve_patient_uuid("VP-054", tenant_id=hub.default_tenant_id)
    account = clinic.clinic_linked_demo_account_id or uuid4()
    with admin_connection() as conn:
        patient = conn.execute(
            """SELECT 1 FROM patient_master_index WHERE patient_uuid=%s AND tenant_id=%s
               AND primary_branch_id=%s AND is_synthetic AND NOT is_deleted""",
            (sample, clinic.clinic_tenant_id, clinic.clinic_branch_id),
        ).fetchone()
        if not patient:
            raise SystemExit("当前合成库没有可用的 VP-054 档案。")
        conn.execute(
            """INSERT INTO clinic_patient_accounts(account_id,tenant_id,display_alias)
               VALUES(%s,%s,'有档案体验患者') ON CONFLICT(account_id) DO NOTHING""",
            (account, clinic.clinic_tenant_id),
        )
        saved = conn.execute(
            """INSERT INTO clinic_patient_profile_links
               (tenant_id,account_id,patient_uuid,branch_id,relation_type,link_status,verified_by,verified_at)
               VALUES(%s,%s,%s,%s,'SELF','VERIFIED','LOCAL_SYNTHETIC_DEMO',now())
               ON CONFLICT (tenant_id,branch_id,account_id,patient_uuid)
               DO UPDATE SET verified_at=EXCLUDED.verified_at
               WHERE clinic_patient_profile_links.verified_by='LOCAL_SYNTHETIC_DEMO'
                 AND clinic_patient_profile_links.link_status='VERIFIED'
               RETURNING link_id""",
            (clinic.clinic_tenant_id, account, sample, clinic.clinic_branch_id),
        ).fetchone()
        if not saved:
            raise SystemExit("现有档案关联与演示账号不符。")

    env = ROOT / ".env"
    if dotenv_values(env).get("CLINIC_LINKED_DEMO_ACCOUNT_ID") != str(account):
        set_key(str(env), "CLINIC_LINKED_DEMO_ACCOUNT_ID", str(account))
    print("合成患者 VP-054 已关联到有档案体验入口。")


if __name__ == "__main__":
    main()
