CREATE TABLE IF NOT EXISTS clinic_feedback_jobs (
    job_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id text NOT NULL,
    branch_id text NOT NULL,
    thread_id uuid NOT NULL,
    patient_uuid uuid NOT NULL,
    actor_type text NOT NULL CHECK (actor_type IN ('SYSTEM', 'DOCTOR')),
    actor_id text NOT NULL,
    event_id uuid NOT NULL,
    batch_no integer NOT NULL CHECK (batch_no >= 0),
    message_ids uuid[] NOT NULL CHECK (cardinality(message_ids) BETWEEN 1 AND 50),
    interaction_date date NOT NULL DEFAULT CURRENT_DATE,
    state text NOT NULL DEFAULT 'PENDING' CHECK (state IN ('PENDING', 'CACHE_PENDING', 'SYNCED')),
    attempts integer NOT NULL DEFAULT 0,
    available_at timestamptz NOT NULL DEFAULT now(),
    created_at timestamptz NOT NULL DEFAULT now(),
    clinical_committed_at timestamptz,
    synced_at timestamptz,
    last_error text,
    FOREIGN KEY (tenant_id, thread_id) REFERENCES clinic_consult_threads(tenant_id, thread_id),
    UNIQUE (tenant_id, actor_type, event_id, batch_no)
);

CREATE INDEX IF NOT EXISTS clinic_feedback_due ON clinic_feedback_jobs
    (tenant_id, branch_id, available_at, created_at, job_id) WHERE state <> 'SYNCED';

ALTER TABLE clinic_feedback_jobs ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS clinic_feedback_tenant ON clinic_feedback_jobs;
CREATE POLICY clinic_feedback_tenant ON clinic_feedback_jobs
    USING (tenant_id = current_setting('app.current_tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true));

GRANT SELECT ON clinic_feedback_jobs TO clinic_service_role, agent_app_role;
GRANT INSERT (tenant_id, branch_id, thread_id, patient_uuid, actor_type, actor_id, event_id, batch_no, message_ids)
    ON clinic_feedback_jobs TO clinic_service_role;
GRANT UPDATE (state, attempts, available_at, clinical_committed_at, synced_at, last_error)
    ON clinic_feedback_jobs TO agent_app_role;
