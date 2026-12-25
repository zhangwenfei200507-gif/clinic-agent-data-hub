CREATE TABLE IF NOT EXISTS clinic_delivery_lots (
 tenant_id text NOT NULL, branch_id text NOT NULL, sku text NOT NULL, lot text NOT NULL,
 expires date NOT NULL, remaining integer NOT NULL CHECK(remaining>=0),
 PRIMARY KEY(tenant_id,branch_id,sku,lot)
);
CREATE TABLE IF NOT EXISTS clinic_delivery_moves (
 tenant_id text NOT NULL, branch_id text NOT NULL, sku text NOT NULL, lot text NOT NULL,
 source_id uuid NOT NULL, quantity integer NOT NULL CHECK(quantity<>0),
 created_at timestamptz DEFAULT now(), PRIMARY KEY(tenant_id,branch_id,source_id,sku,lot),
 FOREIGN KEY(tenant_id,branch_id,sku,lot) REFERENCES clinic_delivery_lots
);
CREATE TABLE IF NOT EXISTS clinic_bill_requests (
 tenant_id text NOT NULL, branch_id text NOT NULL, account_id uuid NOT NULL,
 request_id uuid NOT NULL, encounter_id uuid NOT NULL REFERENCES clinic_encounters,
 operation text NOT NULL, payload jsonb NOT NULL, created_at timestamptz DEFAULT now(),
 PRIMARY KEY(tenant_id,branch_id,account_id,request_id)
);
DO $$ DECLARE t text; BEGIN
 FOREACH t IN ARRAY ARRAY['clinic_delivery_lots','clinic_delivery_moves','clinic_bill_requests'] LOOP
   EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',t);
   EXECUTE format('DROP POLICY IF EXISTS scope ON %I',t);
   EXECUTE format('CREATE POLICY scope ON %I USING (tenant_id=current_setting(''app.current_tenant_id'', true))',t);
   EXECUTE format('GRANT SELECT, INSERT ON %I TO clinic_service_role',t);
 END LOOP;
END $$;
GRANT UPDATE(remaining) ON clinic_delivery_lots TO clinic_service_role;
CREATE OR REPLACE VIEW clinic_demo_patients WITH (security_barrier=true) AS
 SELECT patient_uuid FROM patient_master_index
 WHERE tenant_id=current_setting('app.current_tenant_id',true) AND is_synthetic AND NOT is_deleted;
GRANT SELECT ON clinic_demo_patients TO clinic_service_role;
CREATE OR REPLACE VIEW patient_bill_summary WITH (security_barrier=true) AS
 WITH sums AS (
 SELECT tenant_id,branch_id,patient_uuid,encounter_id,max(created_at) AS updated_at,
   sum(CASE kind WHEN 'PROCEDURE_DONE' THEN (payload->'procedure'->>'fee_cents')::bigint
                 WHEN 'REBATE' THEN -(payload->>'amount_cents')::bigint ELSE 0 END) AS total,
   sum(CASE kind WHEN 'PAYMENT' THEN (payload->>'amount_cents')::bigint
                 WHEN 'REFUND' THEN -(payload->>'amount_cents')::bigint ELSE 0 END) AS paid
 FROM clinic_encounter_events WHERE tenant_id=current_setting('app.current_tenant_id',true)
 AND kind IN ('PROCEDURE_DONE','PAYMENT','REFUND','REBATE')
 GROUP BY tenant_id,branch_id,patient_uuid,encounter_id)
 SELECT *, greatest(total-paid,0) AS due, greatest(paid-total,0) AS credit FROM sums;
GRANT SELECT ON patient_bill_summary TO agent_app_role,clinic_service_role;
