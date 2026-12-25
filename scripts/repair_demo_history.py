"""仅纠正审计命中的合成档案展示字段，保留签署正文、患者自述和计划原件。"""
from dental_hub.config import get_settings
from dental_hub.db import admin_connection
from dental_hub.mcp_server.dental_twin import build_patient_dental_twin,build_patient_facing_dental_twin

PATIENT="163fa87a-dc79-5b2d-832f-aa007af2eecf"
EVENT="9fc9498f-2257-4d73-89d3-490e57594b1d"
SUMMARY="主治医生已记录本次检查情况。具体牙位请查看医生发布的牙位档案和治疗方案。"

def repair():
    cfg=get_settings()
    if cfg.app_env!="local_dev" or not cfg.is_synthetic_mode or cfg.postgres_host not in ("localhost","127.0.0.1"):
        raise RuntimeError("仅适用于本地合成演示库")
    with admin_connection() as conn, conn.transaction():
        scope=("LOCAL_TEST_TENANT","BRANCH_DEMO_01",PATIENT)
        row=conn.execute("""SELECT e.payload FROM clinic_encounter_events e
            JOIN patient_master_index p USING(tenant_id,patient_uuid)
            WHERE e.tenant_id=%s AND e.branch_id=%s AND e.patient_uuid=%s AND p.is_synthetic
            AND e.event_id=%s AND e.kind='SIGNED_NOTE' FOR UPDATE OF e""",(*scope,EVENT)).fetchone()
        if not row:
            return "无匹配的合成样本"
        args=dict(tenant_id=scope[0],branch_id=scope[1],patient_uuid=scope[2])
        def states(data):
            return {t["fdi"]:t["condition"] for t in data["teeth"]}
        patient=states(build_patient_facing_dental_twin(conn,**args))
        if any(patient.get(site)!=state for site,state in {"26":"CARIES","36":"MISSING","48":"IMPACTED","47":"HEALTHY"}.items()):
            raise RuntimeError("签发快照已变化，已回滚")
        for role in ("ADMIN","DOCTOR"):
            if states(build_patient_dental_twin(conn,viewer_role=role,**args))!=patient:
                raise RuntimeError("三端牙位不一致，已回滚")
        before=row["payload"]["patient_summary"]
        if before==SUMMARY:
            return "无需重复修复，三端32牙位一致"
        if not all(f"{site}(缺牙" in before for site in ("22","33","44","47")):
            raise RuntimeError("目标摘要不符合审计指纹")
        conn.execute("""CREATE TABLE IF NOT EXISTS local_demo_correction_audit(
            event_id uuid PRIMARY KEY, before_summary text NOT NULL, created_at timestamptz DEFAULT now())""")
        conn.execute("INSERT INTO local_demo_correction_audit(event_id,before_summary) VALUES (%s,%s)",(EVENT,before))
        conn.execute("""UPDATE clinic_encounter_events SET payload=jsonb_set(payload,'{patient_summary}',to_jsonb(%s::text))
                       WHERE event_id=%s""",(SUMMARY,EVENT))
        result=conn.execute("""UPDATE clinical_anatomical_events
            SET structured_attributes=structured_attributes || '{"exclude_from_tooth_state":true}'::jsonb,
                updated_at=now()
            WHERE tenant_id=%s AND branch_id=%s AND patient_uuid=%s AND is_synthetic AND
            ((source_system='FRONT_DESK_INTAKE' AND event_type='PATIENT_REPORTED'
              AND anatomical_site IN ('22','33','44','47') AND verification_status IN ('SUPERSEDED','CONFLICT_PENDING'))
              OR (event_type='TREATMENT_PLAN' AND standard_code='PLAN_CLINICAL' AND anatomical_site='ALL'))""",scope)
        return f"修复展示摘要1条，标记仅留痕事件{result.rowcount}条，三端32牙位一致"

if __name__=="__main__":
    print(repair())
