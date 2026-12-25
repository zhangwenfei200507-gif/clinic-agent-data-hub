CREATE TABLE IF NOT EXISTS cleaning_decisions (
 tenant_id text NOT NULL, branch_id text NOT NULL, patient_uuid uuid NOT NULL,
 source_key text NOT NULL, source_channel text NOT NULL, outcome text NOT NULL,
 raw_id uuid, rule_version text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY (tenant_id, branch_id, patient_uuid, source_key)
);
CREATE INDEX IF NOT EXISTS cleaning_by_day ON cleaning_decisions(tenant_id,branch_id,created_at);
CREATE TABLE IF NOT EXISTS evidence_uses (
 tenant_id text NOT NULL, branch_id text NOT NULL, patient_uuid uuid NOT NULL,
 event_id uuid NOT NULL, purpose text NOT NULL, action_id text NOT NULL, created_at timestamptz DEFAULT now(),
 PRIMARY KEY (tenant_id,branch_id,patient_uuid,event_id,purpose,action_id)
);
DO $$ DECLARE t text; BEGIN
 FOREACH t IN ARRAY ARRAY['cleaning_decisions','evidence_uses'] LOOP
   EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',t);
   EXECUTE format('DROP POLICY IF EXISTS scope ON %I',t);
   EXECUTE format('CREATE POLICY scope ON %I USING (tenant_id=current_setting(''app.current_tenant_id'', true))',t);
   EXECUTE format('GRANT SELECT, INSERT ON %I TO agent_app_role',t);
 END LOOP;
END $$;
