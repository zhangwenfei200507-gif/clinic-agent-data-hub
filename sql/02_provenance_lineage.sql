-- =====================================================================
-- 口腔医疗 Agent 数据中台 —— 02 不可变原始存证、字段级血缘与交叉核验审计
-- 核心目标：物理保障“数据来源可靠、原文可锚定、篡改必拦截、防AI自举污染”
-- =====================================================================

-- 1. 不可变原始数据存证表 (Bronze Layer - 只追加，禁止 UPDATE / DELETE)
CREATE TABLE IF NOT EXISTS raw_ingestion_records (
    raw_id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    batch_id UUID NOT NULL,                       -- 采集/回流批次号
    tenant_id VARCHAR(64) NOT NULL DEFAULT 'LOCAL_TEST_TENANT',
    source_system VARCHAR(64) NOT NULL,           -- MOCK_HIS_EMR / MOCK_HIS_BILLING / MOCK_ERP_INV / MOCK_PACS / TRUSTED_DOC / AGENT_DOCTOR_INTERACTION / AGENT_PATIENT_FOLLOWUP
    authority_tier SMALLINT NOT NULL CHECK (authority_tier IN (1, 2, 3)),
    speaker_role VARCHAR(24) NOT NULL DEFAULT 'SYSTEM'
        CHECK (speaker_role IN ('SYSTEM', 'DOCTOR', 'PATIENT', 'CLINIC_STAFF')), -- 物理禁止写入 'AGENT' 发言防自举污染
    source_record_id VARCHAR(128) NOT NULL,
    record_version INTEGER NOT NULL DEFAULT 1,
    supersedes_raw_id UUID REFERENCES raw_ingestion_records(raw_id),
    desensitized_payload JSONB NOT NULL,          -- 经过本地脱敏网关后的原始负载
    payload_sha256 CHAR(64) NOT NULL,             -- 规范化负载 SHA-256 防篡改指纹
    is_synthetic BOOLEAN NOT NULL DEFAULT TRUE,   -- 虚拟患者测试水印
    ingested_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE(tenant_id, source_system, source_record_id, payload_sha256)
);

CREATE INDEX IF NOT EXISTS idx_raw_source_lookup
    ON raw_ingestion_records(tenant_id, source_system, source_record_id, ingested_at DESC);

-- 数据库级防篡改保护触发器：
-- 1) 真实生产数据与黄金医学源 (is_synthetic = FALSE)：永久物理禁止任何 UPDATE 或 DELETE；
-- 2) 虚拟测试沙箱数据 (is_synthetic = TRUE)：禁止 UPDATE，仅在管理员显式开启事务开关
--    SET LOCAL app.allow_synthetic_purge = 'ON' 时允许一键切除 DELETE。
CREATE OR REPLACE FUNCTION prevent_raw_modification()
RETURNS TRIGGER AS $$
BEGIN
    IF TG_OP = 'DELETE'
       AND OLD.is_synthetic = TRUE
       AND current_setting('app.allow_synthetic_purge', true) = 'ON' THEN
        RETURN OLD;
    END IF;
    RAISE EXCEPTION 'raw_ingestion_records 是不可变存证表，严禁修改或删除历史记录 (raw_id=%, is_synthetic=%)', OLD.raw_id, OLD.is_synthetic;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_raw_immutable ON raw_ingestion_records;
CREATE TRIGGER trg_raw_immutable
BEFORE UPDATE OR DELETE ON raw_ingestion_records
FOR EACH ROW EXECUTE FUNCTION prevent_raw_modification();

-- 2. 字段级血缘追踪表（精确锚定 Gold/Silver 事实与 Bronze 原文证据片段）
CREATE TABLE IF NOT EXISTS data_lineage_links (
    lineage_id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id VARCHAR(64) NOT NULL DEFAULT 'LOCAL_TEST_TENANT',
    target_table VARCHAR(64) NOT NULL,            -- clinical_anatomical_events / medical_knowledge_chunks / billing_and_fulfillment_facts
    target_record_id UUID NOT NULL,
    raw_id UUID NOT NULL REFERENCES raw_ingestion_records(raw_id),
    raw_payload_sha256 CHAR(64) NOT NULL,         -- 冗余指纹，加速后置护栏反查
    evidence_quote TEXT,                          -- 原文精确证据子串（防LLM抽取幻觉）
    char_start INTEGER,                           -- 原文起始字符偏移
    char_end INTEGER,                             -- 原文结束字符偏移
    extractor_model VARCHAR(64) NOT NULL,         -- RULE_ENGINE_v1 / qwen2.5:7b-instruct-q4_K_M
    pipeline_version VARCHAR(32) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CHECK (char_start IS NULL OR char_end IS NULL OR char_end >= char_start)
);

CREATE INDEX IF NOT EXISTS idx_lineage_target
    ON data_lineage_links(tenant_id, target_table, target_record_id);
CREATE INDEX IF NOT EXISTS idx_lineage_raw
    ON data_lineage_links(raw_id);

-- 3. 多源交叉核验审计表（记录每条事实可信度打分与冲突拦截依据）
CREATE TABLE IF NOT EXISTS reconciliation_audit_log (
    audit_id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id VARCHAR(64) NOT NULL DEFAULT 'LOCAL_TEST_TENANT',
    target_event_id UUID NOT NULL REFERENCES clinical_anatomical_events(event_id),
    rule_code VARCHAR(64) NOT NULL,               -- BILLING_MATCH / REFUND_REVERSAL / BATCH_MATCH / TEMPORAL_CONFLICT / ALLERGY_GUARD
    outcome VARCHAR(24) NOT NULL CHECK (outcome IN ('PASS', 'WARN', 'HARD_CONFLICT')),
    score_delta NUMERIC(4,2) NOT NULL,
    supporting_raw_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
    detail_message TEXT NOT NULL,
    evaluated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_recon_event
    ON reconciliation_audit_log(tenant_id, target_event_id);
CREATE INDEX IF NOT EXISTS idx_recon_outcome
    ON reconciliation_audit_log(tenant_id, outcome, evaluated_at DESC);

-- 4. 启用多租户 RLS 与受限角色权限（存证与血缘表仅允许 SELECT + INSERT）
ALTER TABLE raw_ingestion_records ENABLE ROW LEVEL SECURITY;
ALTER TABLE data_lineage_links ENABLE ROW LEVEL SECURITY;
ALTER TABLE reconciliation_audit_log ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS tenant_isolation_raw ON raw_ingestion_records;
CREATE POLICY tenant_isolation_raw ON raw_ingestion_records
    USING (tenant_id IN ('GLOBAL', current_setting('app.current_tenant_id', true)))
    WITH CHECK (tenant_id IN ('GLOBAL', current_setting('app.current_tenant_id', true)));

DROP POLICY IF EXISTS tenant_isolation_lineage ON data_lineage_links;
CREATE POLICY tenant_isolation_lineage ON data_lineage_links
    USING (tenant_id IN ('GLOBAL', current_setting('app.current_tenant_id', true)))
    WITH CHECK (tenant_id IN ('GLOBAL', current_setting('app.current_tenant_id', true)));

DROP POLICY IF EXISTS tenant_isolation_recon ON reconciliation_audit_log;
CREATE POLICY tenant_isolation_recon ON reconciliation_audit_log
    USING (tenant_id = current_setting('app.current_tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true));

GRANT SELECT, INSERT ON raw_ingestion_records, data_lineage_links, reconciliation_audit_log TO agent_app_role;
