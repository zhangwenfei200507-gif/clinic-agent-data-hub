-- =====================================================================
-- 口腔医疗 Agent 数据中台 —— 04 患者全生命周期与五层防膨胀存储治理增量 DDL
-- 幂等执行，零破坏现有 13 张表与 RLS 安全策略
-- =====================================================================

-- 1. patient_master_index：潜客/正式患者分池 + 热温冷温度分层 + 冷归档索引指针
ALTER TABLE patient_master_index
    ADD COLUMN IF NOT EXISTS lifecycle_stage VARCHAR(24) NOT NULL DEFAULT 'ACTIVE_PATIENT',
    ADD COLUMN IF NOT EXISTS storage_tier VARCHAR(16) NOT NULL DEFAULT 'WARM',
    ADD COLUMN IF NOT EXISTS last_interaction_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    ADD COLUMN IF NOT EXISTS cold_archive_uri TEXT,
    ADD COLUMN IF NOT EXISTS cold_archive_sha256 CHAR(64),
    ADD COLUMN IF NOT EXISTS archived_at TIMESTAMPTZ;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'chk_pmi_lifecycle_stage'
    ) THEN
        ALTER TABLE patient_master_index
            ADD CONSTRAINT chk_pmi_lifecycle_stage
            CHECK (lifecycle_stage IN ('LEAD', 'ACTIVE_PATIENT', 'DORMANT_COLD', 'SHREDDED'));
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'chk_pmi_storage_tier'
    ) THEN
        ALTER TABLE patient_master_index
            ADD CONSTRAINT chk_pmi_storage_tier
            CHECK (storage_tier IN ('WARM', 'COLD'));
    END IF;
END
$$;

CREATE INDEX IF NOT EXISTS idx_pmi_lifecycle_scan
    ON patient_master_index(tenant_id, lifecycle_stage, storage_tier, last_interaction_at)
    WHERE is_deleted = FALSE;

-- 2. clinical_media_assets：多模态影像（CBCT/OPG/口扫）温度降冷元数据
ALTER TABLE clinical_media_assets
    ADD COLUMN IF NOT EXISTS storage_class VARCHAR(24) NOT NULL DEFAULT 'STANDARD',
    ADD COLUMN IF NOT EXISTS archived_storage_key VARCHAR(512),
    ADD COLUMN IF NOT EXISTS archive_sha256 CHAR(64),
    ADD COLUMN IF NOT EXISTS archived_at TIMESTAMPTZ;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'chk_media_storage_class'
    ) THEN
        ALTER TABLE clinical_media_assets
            ADD CONSTRAINT chk_media_storage_class
            CHECK (storage_class IN ('STANDARD', 'INFREQUENT_ACCESS', 'GLACIER_ARCHIVE'));
    END IF;
END
$$;

CREATE INDEX IF NOT EXISTS idx_media_tier_scan
    ON clinical_media_assets(tenant_id, storage_class, study_date);

-- 3. 生命周期治理审计表（记录每一次潜客淘汰、冷归档、老客唤醒、影像降冷、分区卸数与加密碎纸）
CREATE TABLE IF NOT EXISTS lifecycle_governance_log (
    gov_id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id VARCHAR(64) NOT NULL,
    layer_code VARCHAR(32) NOT NULL,       -- L1_LEAD_TTL / L2_COLD_ARCHIVE / L2_REHYDRATE / L3_MEDIA_TIER / L4_AUDIT_DETACH / L5_CRYPTO_SHRED
    target_ref VARCHAR(128) NOT NULL,      -- patient_uuid / asset_id / partition_name
    action VARCHAR(32) NOT NULL,           -- EXPIRED_PURGED / ARCHIVED / REHYDRATED / TIERED / DETACHED / SHREDDED
    archive_uri TEXT,
    archive_sha256 CHAR(64),
    detail JSONB NOT NULL DEFAULT '{}'::jsonb,
    as_of_time TIMESTAMPTZ NOT NULL,
    executed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_gov_log_tenant_layer
    ON lifecycle_governance_log(tenant_id, layer_code, executed_at DESC);

ALTER TABLE lifecycle_governance_log ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS tenant_isolation_gov_log ON lifecycle_governance_log;
CREATE POLICY tenant_isolation_gov_log ON lifecycle_governance_log
    USING (tenant_id = current_setting('app.current_tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true));

GRANT SELECT, INSERT ON lifecycle_governance_log TO agent_app_role;
