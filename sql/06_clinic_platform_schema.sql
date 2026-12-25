DO $$ BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='clinic_service_role') THEN
        CREATE ROLE clinic_service_role NOLOGIN NOSUPERUSER NOBYPASSRLS;
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS clinic_patient_accounts (
    account_id uuid PRIMARY KEY DEFAULT gen_random_uuid(), tenant_id text NOT NULL,
    phone_sha256 text, phone_masked text, display_alias text NOT NULL DEFAULT '患者',
    status text NOT NULL DEFAULT 'ACTIVE' CHECK(status IN ('ACTIVE','DISABLED')),
    auth_version integer NOT NULL DEFAULT 1, created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(), UNIQUE(tenant_id,account_id), UNIQUE(tenant_id,phone_sha256)
);
CREATE TABLE IF NOT EXISTS clinic_patient_identities (
    identity_id uuid PRIMARY KEY DEFAULT gen_random_uuid(), tenant_id text NOT NULL, account_id uuid NOT NULL,
    provider text NOT NULL CHECK(provider IN ('SMS','WECHAT','ALIPAY','CASDOOR')), provider_subject text NOT NULL,
    verified_at timestamptz NOT NULL DEFAULT now(), is_active boolean NOT NULL DEFAULT true,
    FOREIGN KEY (tenant_id,account_id) REFERENCES clinic_patient_accounts(tenant_id,account_id),
    UNIQUE(tenant_id,provider,provider_subject)
);
CREATE TABLE IF NOT EXISTS clinic_patient_profile_links (
    link_id uuid PRIMARY KEY DEFAULT gen_random_uuid(), tenant_id text NOT NULL, account_id uuid NOT NULL,
    patient_uuid uuid NOT NULL, branch_id text NOT NULL,
    relation_type text NOT NULL CHECK(relation_type IN ('SELF','FAMILY_DELEGATE')),
    link_status text NOT NULL CHECK(link_status IN ('PENDING_VERIFY','VERIFIED','REVOKED')),
    verified_by text, verified_at timestamptz, expires_at timestamptz,
    FOREIGN KEY (tenant_id,account_id) REFERENCES clinic_patient_accounts(tenant_id,account_id),
    UNIQUE(tenant_id,branch_id,account_id,patient_uuid),
    CHECK(relation_type <> 'FAMILY_DELEGATE' OR expires_at IS NOT NULL)
);
CREATE UNIQUE INDEX IF NOT EXISTS clinic_single_owner ON clinic_patient_profile_links
    (tenant_id,branch_id,patient_uuid) WHERE relation_type='SELF' AND link_status='VERIFIED';
CREATE TABLE IF NOT EXISTS clinic_profile_link_codes (
    code_id uuid PRIMARY KEY DEFAULT gen_random_uuid(), tenant_id text NOT NULL, branch_id text NOT NULL,
    patient_uuid uuid NOT NULL, code_sha256 text NOT NULL UNIQUE, phone_sha256 text NOT NULL,
    status text NOT NULL DEFAULT 'ISSUED' CHECK(status IN ('ISSUED','CONSUMED','REVOKED','EXPIRED')),
    issued_by text NOT NULL, expires_at timestamptz NOT NULL DEFAULT now()+interval '24 hours',
    consumed_by_account_id uuid, FOREIGN KEY (tenant_id,consumed_by_account_id)
        REFERENCES clinic_patient_accounts(tenant_id,account_id)
);
CREATE TABLE IF NOT EXISTS clinic_consult_threads (
    thread_id uuid PRIMARY KEY DEFAULT gen_random_uuid(), tenant_id text NOT NULL, branch_id text NOT NULL,
    account_id uuid NOT NULL, patient_uuid uuid, hub_session_id text NOT NULL DEFAULT gen_random_uuid()::text,
    status text NOT NULL DEFAULT 'AI_ACTIVE' CHECK(status IN ('AI_ACTIVE','HANDOFF_REQUESTED','DOCTOR_ACTIVE','RESOLVED')),
    priority text NOT NULL DEFAULT 'NORMAL' CHECK(priority IN ('NORMAL','HIGH_RISK')), assigned_doctor_id text,
    handoff_reason text, triage_summary jsonb NOT NULL DEFAULT '{}', last_message_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id,account_id) REFERENCES clinic_patient_accounts(tenant_id,account_id),
    UNIQUE(tenant_id,thread_id)
);
CREATE INDEX IF NOT EXISTS clinic_doctor_queue ON clinic_consult_threads(tenant_id,branch_id,status,last_message_at);
CREATE TABLE IF NOT EXISTS clinic_consult_messages (
    message_id uuid PRIMARY KEY DEFAULT gen_random_uuid(), thread_id uuid NOT NULL, tenant_id text NOT NULL,
    sender_type text NOT NULL CHECK(sender_type IN ('PATIENT','AI_CUSTOMER_SERVICE','REAL_DOCTOR','SYSTEM')),
    sender_id text, content text NOT NULL, structured_cards jsonb NOT NULL DEFAULT '[]',
    hub_trace_id text, guardrail_flags jsonb NOT NULL DEFAULT '{}', created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id,thread_id) REFERENCES clinic_consult_threads(tenant_id,thread_id)
);
CREATE INDEX IF NOT EXISTS clinic_thread_history ON clinic_consult_messages(tenant_id,thread_id,created_at,message_id);
CREATE TABLE IF NOT EXISTS clinic_platform_audit_log (
    audit_id uuid PRIMARY KEY DEFAULT gen_random_uuid(), tenant_id text NOT NULL,
    actor_type text NOT NULL CHECK(actor_type IN ('PATIENT','DOCTOR','SYSTEM')), actor_id text,
    action text NOT NULL, target_ref text, decision text NOT NULL CHECK(decision IN ('ALLOW','DENY')),
    detail jsonb NOT NULL DEFAULT '{}', created_at timestamptz NOT NULL DEFAULT now()
);

DO $$ DECLARE tbl text; BEGIN
    FOREACH tbl IN ARRAY ARRAY['clinic_patient_accounts','clinic_patient_identities','clinic_patient_profile_links',
        'clinic_profile_link_codes','clinic_consult_threads','clinic_consult_messages','clinic_platform_audit_log']
    LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',tbl);
        EXECUTE format('DROP POLICY IF EXISTS clinic_tenant ON %I',tbl);
        EXECUTE format('CREATE POLICY clinic_tenant ON %I USING
            (tenant_id=current_setting(''app.current_tenant_id'',true)) WITH CHECK
            (tenant_id=current_setting(''app.current_tenant_id'',true))',tbl);
        EXECUTE format('GRANT SELECT,INSERT ON %I TO clinic_service_role,agent_app_role',tbl);
        IF tbl NOT IN ('clinic_platform_audit_log','clinic_consult_messages') THEN
            EXECUTE format('GRANT UPDATE ON %I TO clinic_service_role,agent_app_role',tbl);
        END IF;
    END LOOP;
END $$;
