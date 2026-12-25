-- =====================================================================
-- 14. 患者 3D 32 颗 FDI 牙位数字孪生快照表（影像室采集 -> 中台存储 -> 医生核验 -> 发布给患者）
-- =====================================================================

CREATE TABLE IF NOT EXISTS patient_dental_3d_snapshots (
    snapshot_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id VARCHAR(64) NOT NULL,
    branch_id VARCHAR(64) NOT NULL,
    patient_uuid UUID NOT NULL REFERENCES patient_master_index(patient_uuid) ON DELETE CASCADE,
    source_encounter_id UUID,
    source_order_id UUID,
    source_asset_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
    scan_modality VARCHAR(32) NOT NULL DEFAULT 'INTRAORAL_3D'
        CHECK (scan_modality IN ('INTRAORAL_3D', 'CBCT_3D', 'PANORAMIC_MAPPED', 'CLINICAL_CHART')),
    teeth_state JSONB NOT NULL DEFAULT '[]'::jsonb,
    summary_note TEXT NOT NULL DEFAULT '',
    captured_by_staff_id VARCHAR(64) NOT NULL,
    captured_by_name VARCHAR(128) NOT NULL DEFAULT '',
    captured_by_role VARCHAR(32) NOT NULL DEFAULT 'IMAGING',
    status VARCHAR(32) NOT NULL DEFAULT 'CAPTURED'
        CHECK (status IN ('CAPTURED', 'DOCTOR_REVIEWED', 'RELEASED_TO_PATIENT')),
    doctor_review_note TEXT NOT NULL DEFAULT '',
    patient_friendly_summary TEXT NOT NULL DEFAULT '',
    reviewed_by_staff_id VARCHAR(64),
    reviewed_by_name VARCHAR(128),
    reviewed_at TIMESTAMPTZ,
    released_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_dental_3d_patient_created
    ON patient_dental_3d_snapshots(tenant_id, patient_uuid, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_dental_3d_patient_status
    ON patient_dental_3d_snapshots(tenant_id, patient_uuid, status, released_at DESC);

ALTER TABLE patient_dental_3d_snapshots ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS tenant_isolation_dental_3d ON patient_dental_3d_snapshots;
CREATE POLICY tenant_isolation_dental_3d ON patient_dental_3d_snapshots
    USING (tenant_id = current_setting('app.current_tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true));

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'agent_app_role') THEN
        GRANT SELECT, INSERT, UPDATE ON patient_dental_3d_snapshots TO agent_app_role;
        IF to_regclass('public.clinic_image_assets') IS NOT NULL THEN
            GRANT SELECT ON clinic_image_assets TO agent_app_role;
        END IF;
    END IF;
END $$;
