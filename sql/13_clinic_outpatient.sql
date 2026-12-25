CREATE TABLE IF NOT EXISTS clinic_encounters (
    encounter_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id text NOT NULL,
    branch_id text NOT NULL,
    patient_uuid uuid NOT NULL REFERENCES patient_master_index(patient_uuid),
    account_id uuid NOT NULL,
    source_thread_id uuid,
    booking_ref text,
    previous_encounter_id uuid,
    status text NOT NULL CHECK (status IN ('WAITING_VERIFICATION','WAITING','ACTIVE','CLOSED','CANCELLED')),
    intake text NOT NULL,
    assigned_doctor_id text,
    arrival_source text CHECK (arrival_source IN ('HIS','ON_SITE')),
    arrived_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    closed_at timestamptz,
    UNIQUE (tenant_id,branch_id,patient_uuid,encounter_id),
    UNIQUE (tenant_id,branch_id,booking_ref),
    FOREIGN KEY (tenant_id,account_id) REFERENCES clinic_patient_accounts(tenant_id,account_id),
    FOREIGN KEY (tenant_id,source_thread_id) REFERENCES clinic_consult_threads(tenant_id,thread_id),
    FOREIGN KEY (tenant_id,branch_id,patient_uuid,previous_encounter_id)
        REFERENCES clinic_encounters(tenant_id,branch_id,patient_uuid,encounter_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS clinic_active_encounter ON clinic_encounters(tenant_id,branch_id,patient_uuid)
    WHERE status IN ('WAITING_VERIFICATION','WAITING','ACTIVE');

CREATE TABLE IF NOT EXISTS clinic_imaging_orders (
    order_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id text NOT NULL,
    branch_id text NOT NULL,
    patient_uuid uuid NOT NULL,
    encounter_id uuid NOT NULL,
    idempotency_key uuid NOT NULL,
    modality text NOT NULL CHECK (modality IN ('PANORAMIC','PERIAPICAL','PHOTO','OTHER')),
    region text NOT NULL,
    clinical_question text NOT NULL,
    priority text NOT NULL CHECK (priority IN ('NORMAL','URGENT')),
    ordered_by text NOT NULL,
    status text NOT NULL DEFAULT 'ISSUED' CHECK (status IN ('ISSUED','COMPLETED','CANCELLED')),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (encounter_id,idempotency_key),
    UNIQUE (tenant_id,branch_id,patient_uuid,encounter_id,order_id),
    FOREIGN KEY (tenant_id,branch_id,patient_uuid,encounter_id)
        REFERENCES clinic_encounters(tenant_id,branch_id,patient_uuid,encounter_id)
);

CREATE TABLE IF NOT EXISTS clinic_imaging_tasks (
    task_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    order_id uuid NOT NULL UNIQUE REFERENCES clinic_imaging_orders(order_id),
    tenant_id text NOT NULL,
    branch_id text NOT NULL,
    status text NOT NULL DEFAULT 'QUEUED' CHECK (status IN
        ('QUEUED','CLAIMED','AWAITING_ORIGINAL','RETURNED','RETAKE_AUTHORIZED','CANCELLED')),
    assigned_staff_id text,
    updated_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE clinic_image_assets
    ALTER COLUMN thread_id DROP NOT NULL,
    ADD COLUMN IF NOT EXISTS encounter_id uuid,
    ADD COLUMN IF NOT EXISTS order_id uuid,
    ADD COLUMN IF NOT EXISTS source_result_id text,
    ADD COLUMN IF NOT EXISTS source_mime_type text,
    ADD COLUMN IF NOT EXISTS source_data bytea;
ALTER TABLE clinic_image_assets DROP CONSTRAINT IF EXISTS clinic_image_context;
ALTER TABLE clinic_image_assets ADD CONSTRAINT clinic_image_context CHECK (
    (thread_id IS NOT NULL AND encounter_id IS NULL AND order_id IS NULL AND source_result_id IS NULL)
    OR (thread_id IS NULL AND encounter_id IS NOT NULL AND order_id IS NULL AND source_result_id IS NULL AND uploader_role='PATIENT')
    OR (thread_id IS NULL AND encounter_id IS NOT NULL AND order_id IS NOT NULL AND source_result_id IS NOT NULL)
);
ALTER TABLE clinic_image_assets DROP CONSTRAINT IF EXISTS clinic_image_encounter_fk;
ALTER TABLE clinic_image_assets ADD CONSTRAINT clinic_image_encounter_fk
    FOREIGN KEY (tenant_id,branch_id,patient_uuid,encounter_id)
    REFERENCES clinic_encounters(tenant_id,branch_id,patient_uuid,encounter_id);
ALTER TABLE clinic_image_assets DROP CONSTRAINT IF EXISTS clinic_image_source_bounds;
ALTER TABLE clinic_image_assets ADD CONSTRAINT clinic_image_source_bounds CHECK (
    (source_data IS NULL AND source_mime_type IS NULL) OR
    (source_data IS NOT NULL AND source_mime_type IN ('image/jpeg','image/png') AND octet_length(source_data) BETWEEN 1 AND 8388608)
);
ALTER TABLE clinic_image_assets DROP CONSTRAINT IF EXISTS clinic_image_order_fk;
ALTER TABLE clinic_image_assets ADD CONSTRAINT clinic_image_order_fk
    FOREIGN KEY (tenant_id,branch_id,patient_uuid,encounter_id,order_id)
    REFERENCES clinic_imaging_orders(tenant_id,branch_id,patient_uuid,encounter_id,order_id);
CREATE UNIQUE INDEX IF NOT EXISTS clinic_image_source_result ON clinic_image_assets(order_id,source_result_id)
    WHERE order_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS clinic_external_image_digest ON clinic_image_assets(encounter_id,modality,digest)
    WHERE encounter_id IS NOT NULL AND order_id IS NULL;

CREATE TABLE IF NOT EXISTS clinic_encounter_events (
    event_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id text NOT NULL,
    branch_id text NOT NULL,
    patient_uuid uuid NOT NULL,
    encounter_id uuid NOT NULL,
    kind text NOT NULL,
    actor_role text NOT NULL,
    actor_id text NOT NULL,
    request_id uuid,
    payload jsonb NOT NULL DEFAULT '{}',
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (tenant_id,branch_id,patient_uuid,encounter_id)
        REFERENCES clinic_encounters(tenant_id,branch_id,patient_uuid,encounter_id),
    UNIQUE (encounter_id,request_id)
);
CREATE TABLE IF NOT EXISTS clinic_imaging_quarantine (
    quarantine_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id text NOT NULL,
    branch_id text NOT NULL,
    order_id uuid NOT NULL REFERENCES clinic_imaging_orders(order_id),
    source_result_id text NOT NULL,
    source_digest text NOT NULL,
    source_data bytea NOT NULL CHECK (octet_length(source_data) BETWEEN 1 AND 8388608),
    reason text NOT NULL,
    received_by text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(order_id,source_result_id)
);
CREATE INDEX IF NOT EXISTS clinic_encounter_events_by_visit
    ON clinic_encounter_events(tenant_id,branch_id,encounter_id,created_at,event_id);
CREATE UNIQUE INDEX IF NOT EXISTS clinic_financial_receipt ON clinic_encounter_events
    (tenant_id,branch_id,(payload->>'receipt_no')) WHERE kind IN ('PAYMENT','REFUND');
CREATE UNIQUE INDEX IF NOT EXISTS clinic_performed_plan_item ON clinic_encounter_events
    (tenant_id,branch_id,(payload->>'plan_id'),(payload->>'item')) WHERE kind='PROCEDURE_DONE';

DO $$ DECLARE tbl text; BEGIN
    FOREACH tbl IN ARRAY ARRAY['clinic_encounters','clinic_imaging_orders','clinic_imaging_tasks','clinic_encounter_events','clinic_imaging_quarantine'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',tbl);
        EXECUTE format('DROP POLICY IF EXISTS clinic_outpatient_tenant ON %I',tbl);
        EXECUTE format('CREATE POLICY clinic_outpatient_tenant ON %I USING
            (tenant_id=current_setting(''app.current_tenant_id'',true)) WITH CHECK
            (tenant_id=current_setting(''app.current_tenant_id'',true))',tbl);
        EXECUTE format('GRANT SELECT,INSERT ON %I TO clinic_service_role',tbl);
    END LOOP;
END $$;
GRANT UPDATE (status,assigned_doctor_id,arrival_source,arrived_at,closed_at) ON clinic_encounters TO clinic_service_role;
GRANT UPDATE (status) ON clinic_imaging_orders TO clinic_service_role;
GRANT UPDATE (status,assigned_staff_id,updated_at) ON clinic_imaging_tasks TO clinic_service_role;

CREATE OR REPLACE FUNCTION clinic_outpatient_metrics(scope_branch text, window_days integer) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
    WITH visits AS (
        SELECT encounter_id,status,arrived_at,assigned_doctor_id,previous_encounter_id FROM public.clinic_encounters
        WHERE tenant_id=current_setting('app.current_tenant_id',true) AND branch_id=scope_branch
          AND created_at>=now()-make_interval(days=>greatest(1,least(90,window_days)))
    ), events AS (
        SELECT ev.* FROM public.clinic_encounter_events ev JOIN visits v USING(encounter_id)
        WHERE ev.tenant_id=current_setting('app.current_tenant_id',true) AND ev.branch_id=scope_branch
    ), orders AS (
        SELECT o.order_id,o.status,o.created_at,t.status AS task_status FROM public.clinic_imaging_orders o
        JOIN visits v USING(encounter_id) JOIN public.clinic_imaging_tasks t USING(order_id)
        WHERE o.tenant_id=current_setting('app.current_tenant_id',true) AND o.branch_id=scope_branch
    ), first_results AS (
        SELECT a.order_id,min(a.created_at) AS returned_at FROM public.clinic_image_assets a JOIN orders o USING(order_id)
        WHERE a.tenant_id=current_setting('app.current_tenant_id',true) AND a.branch_id=scope_branch AND o.status<>'CANCELLED'
        GROUP BY a.order_id
    ), utilized AS (
        SELECT DISTINCT a.order_id FROM events ev CROSS JOIN LATERAL jsonb_array_elements_text(ev.payload->'image_asset_ids') ref(asset_id)
        JOIN public.clinic_image_assets a ON a.asset_id::text=ref.asset_id
        WHERE ev.kind IN ('SIGNED_NOTE','NOTE_ADDENDUM') AND a.tenant_id=ev.tenant_id AND a.branch_id=ev.branch_id
          AND a.encounter_id=ev.encounter_id AND a.reviewed_at IS NOT NULL
    ) SELECT jsonb_build_object(
        'checked_in',(SELECT count(*) FROM visits WHERE arrived_at IS NOT NULL),
        'seen',(SELECT count(*) FROM visits WHERE arrived_at IS NOT NULL AND status IN ('ACTIVE','CLOSED')),
        'treated',(SELECT count(DISTINCT encounter_id) FROM events WHERE kind='PROCEDURE_DONE'),
        'closed',(SELECT count(*) FROM visits WHERE status='CLOSED'),
        'return_visits',(SELECT count(*) FROM visits WHERE previous_encounter_id IS NOT NULL AND arrived_at IS NOT NULL),
        'imaging_orders',(SELECT count(*) FROM orders WHERE status<>'CANCELLED'),
        'awaiting_read',(SELECT count(*) FROM orders WHERE status='ISSUED' AND task_status='RETURNED'),
        'needs_original',(SELECT count(*) FROM orders WHERE status='ISSUED' AND task_status='AWAITING_ORIGINAL'),
        'retake_authorizations',(SELECT count(*) FROM events WHERE kind='IMAGING_RETAKE_AUTHORIZED'),
        'imaging_return_minutes',(SELECT round(avg(extract(epoch FROM (f.returned_at-o.created_at))/60),1)
            FROM first_results f JOIN orders o USING(order_id)),
        'eligible_results',(SELECT count(*) FROM first_results WHERE returned_at<=now()-interval '24 hours'),
        'referenced_results',(SELECT count(*) FROM first_results f JOIN utilized u USING(order_id) WHERE f.returned_at<=now()-interval '24 hours'),
        'updated_at',now()
    );
$$;
REVOKE ALL ON FUNCTION clinic_outpatient_metrics(text,integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION clinic_outpatient_metrics(text,integer) TO clinic_service_role,agent_app_role;
