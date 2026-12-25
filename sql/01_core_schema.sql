-- =====================================================================
-- 口腔医疗 Agent 数据中台 —— 01 核心通用数据模型与多租户 RLS 策略
-- 兼容版本：PostgreSQL 16+ (pgvector + pg_trgm)
-- 设计原则：底座通用（专科可插拔）、读写分离、多租户强隔离、虚拟数据水印
-- =====================================================================

-- 0. 启用基础扩展
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
CREATE EXTENSION IF NOT EXISTS "vector";
CREATE EXTENSION IF NOT EXISTS "pg_trgm";

-- 0.1 幂等创建受限应用角色（严禁 BYPASSRLS，业务与 MCP 网关强制使用）
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'agent_app_role') THEN
        CREATE ROLE agent_app_role LOGIN PASSWORD 'dental_app_local_2026'
            NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS;
    END IF;
END
$$;

-- =====================================================================
-- 1. 专科配置与解剖靶点编码字典表（底座通用、专科可插拔核心）
-- =====================================================================
CREATE TABLE IF NOT EXISTS specialty_dictionaries (
    dict_id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    specialty VARCHAR(32) NOT NULL,               -- DENTAL / OPHTHALMOLOGY / DERMATOLOGY / GENERAL
    code_system VARCHAR(32) NOT NULL,             -- FDI / EYE_LATERALITY / BODY_REGION / ICD10 / CDT
    code_value VARCHAR(64) NOT NULL,              -- 如 '36', 'OD', 'K02.1'
    display_name_zh VARCHAR(128) NOT NULL,        -- 如 '左下第一磨牙', '右眼', '牙本质龋'
    aliases JSONB NOT NULL DEFAULT '[]'::jsonb,   -- 口语/多体系别名 ["左下6", "L6", "#19"]
    attribute_schema JSONB NOT NULL DEFAULT '{}'::jsonb,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE(specialty, code_system, code_value)
);

-- =====================================================================
-- 2. 脱敏患者主索引与 L1 记忆底座表 (EMPI & L1 Memory)
-- =====================================================================
CREATE TABLE IF NOT EXISTS patient_master_index (
    patient_uuid UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id VARCHAR(64) NOT NULL,
    primary_branch_id VARCHAR(64),
    external_id_hash VARCHAR(128) NOT NULL,       -- 本地脱敏网关单向加盐哈希
    age_group VARCHAR(20),                        -- 成人年龄段 '30-35'
    age_months INTEGER,                           -- 儿童专科保留精确月龄，成人置 NULL
    gender VARCHAR(16),                           -- MALE / FEMALE / UNKNOWN
    allergies JSONB NOT NULL DEFAULT '[]'::jsonb, -- [{"substance":"青霉素","severity":"HIGH","verified":true}]
    systemic_conditions JSONB NOT NULL DEFAULT '[]'::jsonb,
    clinical_alerts JSONB NOT NULL DEFAULT '[]'::jsonb, -- 高危警示（如双膦酸盐禁忌、患者自述待核实过敏）
    active_care_plans JSONB NOT NULL DEFAULT '[]'::jsonb,
    l1_profile_summary TEXT,                      -- <300字静态核心画像
    l1_summary_version INTEGER NOT NULL DEFAULT 1,
    l1_updated_at TIMESTAMPTZ,
    is_synthetic BOOLEAN NOT NULL DEFAULT TRUE,   -- 虚拟患者测试水印
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE,    -- 逻辑删除（支持合规注销）
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE(tenant_id, external_id_hash)
);

CREATE INDEX IF NOT EXISTS idx_pmi_tenant_active
    ON patient_master_index(tenant_id, patient_uuid) WHERE is_deleted = FALSE;

-- =====================================================================
-- 3. 通用解剖靶点临床事件流表（支持牙位/眼别/器官平滑扩展）
-- =====================================================================
CREATE TABLE IF NOT EXISTS clinical_anatomical_events (
    event_id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id VARCHAR(64) NOT NULL,
    branch_id VARCHAR(64) NOT NULL,
    patient_uuid UUID NOT NULL REFERENCES patient_master_index(patient_uuid),
    encounter_id VARCHAR(128) NOT NULL,
    encounter_date DATE NOT NULL,
    attending_doctor_id VARCHAR(64),
    specialty VARCHAR(32) NOT NULL DEFAULT 'DENTAL',

    -- 解剖靶点抽象
    anatomical_site VARCHAR(32) NOT NULL,         -- FDI ('11'-'85','ALL') / 'OD','OS'
    site_code_system VARCHAR(32) NOT NULL DEFAULT 'FDI',

    -- 事件类型包含 PATIENT_REPORTED（专门区分患者随访自述与医生诊断）
    event_type VARCHAR(32) NOT NULL,              -- DIAGNOSIS / PROCEDURE / EXAM / PRESCRIPTION / PATIENT_REPORTED
    standard_code VARCHAR(64),                    -- ICD-10 或标准诊疗项目码
    raw_description TEXT NOT NULL,                -- 二次脱敏后的原始临床描述
    structured_attributes JSONB NOT NULL DEFAULT '{}'::jsonb,
    sensitivity_level VARCHAR(16) NOT NULL DEFAULT 'NORMAL', -- NORMAL / RESTRICTED

    -- 溯源、治理与置信度字段
    source_system VARCHAR(64) NOT NULL,           -- MOCK_HIS_EMR / AGENT_DOCTOR_INTERACTION / AGENT_PATIENT_FOLLOWUP
    source_record_id VARCHAR(128) NOT NULL,
    content_hash VARCHAR(64) NOT NULL,
    confidence_score NUMERIC(3,2) NOT NULL DEFAULT 0.50 CHECK (confidence_score >= 0 AND confidence_score <= 1),
    verification_status VARCHAR(24) NOT NULL DEFAULT 'EXTRACTED', -- RAW / EXTRACTED / VERIFIED / PENDING_REVIEW / CONFLICT_PENDING / SUPERSEDED
    verified_by_billing BOOLEAN NOT NULL DEFAULT FALSE,
    verified_by_doctor BOOLEAN NOT NULL DEFAULT FALSE,
    is_synthetic BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE(tenant_id, source_system, source_record_id, anatomical_site, event_type)
);

CREATE INDEX IF NOT EXISTS idx_cae_patient_date
    ON clinical_anatomical_events(tenant_id, patient_uuid, encounter_date DESC)
    WHERE verification_status IN ('EXTRACTED', 'VERIFIED');
CREATE INDEX IF NOT EXISTS idx_cae_patient_site
    ON clinical_anatomical_events(tenant_id, patient_uuid, anatomical_site);
CREATE INDEX IF NOT EXISTS idx_cae_attrs_gin
    ON clinical_anatomical_events USING GIN (structured_attributes);

-- =====================================================================
-- 4. 黄金事实表：财务结算与高值耗材履约流水（Tier 1 权威源）
-- =====================================================================
CREATE TABLE IF NOT EXISTS billing_and_fulfillment_facts (
    fact_id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id VARCHAR(64) NOT NULL,
    branch_id VARCHAR(64) NOT NULL,
    patient_uuid UUID NOT NULL REFERENCES patient_master_index(patient_uuid),
    encounter_id VARCHAR(128),
    transaction_date TIMESTAMPTZ NOT NULL,
    item_category VARCHAR(32) NOT NULL,           -- IMPLANT / ALIGNER / CROWN / TREATMENT / EXAM / MEDICATION
    item_code VARCHAR(64) NOT NULL,
    item_name VARCHAR(255) NOT NULL,
    anatomical_site VARCHAR(32) NOT NULL DEFAULT 'ALL',
    quantity NUMERIC(10,2) NOT NULL,
    unit_price NUMERIC(12,2) NOT NULL,
    net_amount NUMERIC(12,2) NOT NULL,            -- 实收金额（权威金额校验源）
    material_brand VARCHAR(128),
    material_batch_no VARCHAR(128),               -- 医疗器械 UDI / 批次号
    is_refunded BOOLEAN NOT NULL DEFAULT FALSE,   -- 退费标记（防幽灵履约）
    source_bill_id VARCHAR(128) NOT NULL,
    is_synthetic BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE(tenant_id, source_bill_id, item_code, anatomical_site)
);

CREATE INDEX IF NOT EXISTS idx_billing_patient_date
    ON billing_and_fulfillment_facts(tenant_id, patient_uuid, transaction_date DESC);

-- =====================================================================
-- 5. 院内实时价目与耗材库存快照表
-- =====================================================================
CREATE TABLE IF NOT EXISTS branch_pricing_and_inventory (
    record_id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id VARCHAR(64) NOT NULL,
    branch_id VARCHAR(64) NOT NULL,
    specialty VARCHAR(32) NOT NULL DEFAULT 'DENTAL',
    category VARCHAR(32) NOT NULL,
    item_code VARCHAR(64) NOT NULL,
    item_name VARCHAR(255) NOT NULL,
    brand VARCHAR(128),
    spec_model VARCHAR(128),
    standard_price NUMERIC(12,2) NOT NULL,
    promo_price NUMERIC(12,2),
    promo_valid_until DATE,
    available_stock INTEGER,
    safety_stock_threshold INTEGER NOT NULL DEFAULT 5,
    price_version VARCHAR(32) NOT NULL,
    effective_date DATE NOT NULL DEFAULT CURRENT_DATE,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    synced_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE(tenant_id, branch_id, item_code, price_version)
);

CREATE INDEX IF NOT EXISTS idx_pricing_lookup
    ON branch_pricing_and_inventory(tenant_id, branch_id, category, is_active);

-- =====================================================================
-- 6. 多模态影像与附件索引表 (CBCT / 全景片 / 口扫 3D)
-- =====================================================================
CREATE TABLE IF NOT EXISTS clinical_media_assets (
    asset_id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id VARCHAR(64) NOT NULL,
    branch_id VARCHAR(64) NOT NULL,
    patient_uuid UUID NOT NULL REFERENCES patient_master_index(patient_uuid),
    encounter_id VARCHAR(128),
    modality VARCHAR(32) NOT NULL,                -- CBCT / PANORAMIC / PERIAPICAL / INTRAORAL_SCAN / PHOTO
    study_date DATE NOT NULL,
    anatomical_sites JSONB NOT NULL DEFAULT '[]'::jsonb,
    object_storage_key VARCHAR(512) NOT NULL,     -- 本地脱敏归档相对路径
    ai_findings_summary TEXT,
    source_uid VARCHAR(128) NOT NULL,
    is_synthetic BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE(tenant_id, source_uid)
);

-- =====================================================================
-- 7. 预约排班与长周期随访任务表
-- =====================================================================
CREATE TABLE IF NOT EXISTS appointments_and_followups (
    task_id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id VARCHAR(64) NOT NULL,
    branch_id VARCHAR(64) NOT NULL,
    patient_uuid UUID NOT NULL REFERENCES patient_master_index(patient_uuid),
    doctor_id VARCHAR(64),
    task_type VARCHAR(32) NOT NULL,               -- APPOINTMENT / POST_OP_CARE / OVERDUE_RECALL / ALIGNER_CHECK
    scheduled_at TIMESTAMPTZ NOT NULL,
    status VARCHAR(24) NOT NULL DEFAULT 'PENDING',-- PENDING / COMPLETED / NO_SHOW / CANCELLED
    related_event_id UUID REFERENCES clinical_anatomical_events(event_id),
    trigger_rule_code VARCHAR(64),
    source_appointment_id VARCHAR(128),
    is_synthetic BOOLEAN NOT NULL DEFAULT TRUE,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_appt_scan
    ON appointments_and_followups(tenant_id, branch_id, status, scheduled_at);

-- =====================================================================
-- 8. 混合检索知识库切片表（权威来源白名单 + 版本控制 + 向量/全文双索引）
-- =====================================================================
CREATE TABLE IF NOT EXISTS medical_knowledge_chunks (
    chunk_id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id VARCHAR(64) NOT NULL,               -- 'GLOBAL' 表示公开权威规范，机构ID表示私有规则
    specialty VARCHAR(32) NOT NULL DEFAULT 'DENTAL',
    doc_code VARCHAR(64) NOT NULL,
    doc_type VARCHAR(32) NOT NULL,                -- GUIDELINE / SOP / MATERIAL_SPEC / PRICE_POLICY / CONTRAINDICATION
    doc_title VARCHAR(255) NOT NULL,
    section_heading VARCHAR(255),
    publisher VARCHAR(128) NOT NULL,              -- 强制发布机构（防AI自举污染）
    reviewed_by VARCHAR(64) NOT NULL,             -- 强制审核人标识
    file_sha256 CHAR(64) NOT NULL,                -- 源文件指纹
    doc_version VARCHAR(32) NOT NULL,
    effective_date DATE NOT NULL,
    expiry_date DATE,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    content TEXT NOT NULL,
    content_tsv TSVECTOR GENERATED ALWAYS AS (to_tsvector('simple', content)) STORED,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    embedding vector(1024),                       -- 适配 bge-m3 (1024维)
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_kb_filter
    ON medical_knowledge_chunks(tenant_id, specialty, doc_type, is_active);
CREATE INDEX IF NOT EXISTS idx_kb_tsv
    ON medical_knowledge_chunks USING GIN (content_tsv);
CREATE INDEX IF NOT EXISTS idx_kb_embedding_hnsw
    ON medical_knowledge_chunks USING hnsw (embedding vector_cosine_ops)
    WITH (m = 16, ef_construction = 128);

-- =====================================================================
-- 9. 高风险动作人工审批门禁表 (HITL Draft Queue)
-- =====================================================================
CREATE TABLE IF NOT EXISTS agent_action_drafts (
    draft_id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id VARCHAR(64) NOT NULL,
    branch_id VARCHAR(64) NOT NULL,
    trace_id UUID NOT NULL,
    agent_id VARCHAR(64) NOT NULL,                -- VOICE_EMR_AGENT / FOLLOWUP_AGENT
    action_type VARCHAR(32) NOT NULL,             -- WRITE_EMR / SEND_WECHAT / MODIFY_APPOINTMENT
    target_patient_uuid UUID NOT NULL,
    payload JSONB NOT NULL,
    citations JSONB NOT NULL DEFAULT '[]'::jsonb,
    status VARCHAR(24) NOT NULL DEFAULT 'PENDING_APPROVAL', -- PENDING_APPROVAL / APPROVED / REJECTED / EXECUTED / FAILED
    reviewer_id VARCHAR(64),
    reviewer_modifications JSONB,
    reviewed_at TIMESTAMPTZ,
    executed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_drafts_pending
    ON agent_action_drafts(tenant_id, branch_id, status, created_at DESC);

-- =====================================================================
-- 10. 全链路审计与血缘追踪表（按月分区 + 默认分区兜底）
-- =====================================================================
CREATE TABLE IF NOT EXISTS agent_audit_traces (
    trace_id UUID NOT NULL,
    seq_no BIGSERIAL,
    tenant_id VARCHAR(64) NOT NULL,
    branch_id VARCHAR(64),
    operator_id VARCHAR(64) NOT NULL,
    operator_role VARCHAR(32) NOT NULL,           -- DOCTOR / NURSE / CONSULTANT / ADMIN / SYSTEM
    agent_id VARCHAR(64) NOT NULL,
    tool_name VARCHAR(64) NOT NULL,
    tool_input JSONB NOT NULL,
    tool_output_snapshot JSONB NOT NULL,
    guardrail_flags JSONB NOT NULL DEFAULT '[]'::jsonb,
    latency_ms INTEGER NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (trace_id, seq_no, created_at)
) PARTITION BY RANGE (created_at);

CREATE TABLE IF NOT EXISTS agent_audit_traces_2026_12 PARTITION OF agent_audit_traces
    FOR VALUES FROM ('2026-12-01') TO ('2027-01-01');
CREATE TABLE IF NOT EXISTS agent_audit_traces_2027_01 PARTITION OF agent_audit_traces
    FOR VALUES FROM ('2027-01-01') TO ('2027-02-01');
CREATE TABLE IF NOT EXISTS agent_audit_traces_2027_02 PARTITION OF agent_audit_traces
    FOR VALUES FROM ('2027-02-01') TO ('2027-03-01');
CREATE TABLE IF NOT EXISTS agent_audit_traces_default PARTITION OF agent_audit_traces DEFAULT;

-- =====================================================================
-- 11. 强制多租户行级安全策略（RLS）与受限角色最小权限授权
-- =====================================================================
ALTER TABLE patient_master_index ENABLE ROW LEVEL SECURITY;
ALTER TABLE clinical_anatomical_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE billing_and_fulfillment_facts ENABLE ROW LEVEL SECURITY;
ALTER TABLE branch_pricing_and_inventory ENABLE ROW LEVEL SECURITY;
ALTER TABLE clinical_media_assets ENABLE ROW LEVEL SECURITY;
ALTER TABLE appointments_and_followups ENABLE ROW LEVEL SECURITY;
ALTER TABLE medical_knowledge_chunks ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_action_drafts ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_audit_traces ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS tenant_isolation_pmi ON patient_master_index;
CREATE POLICY tenant_isolation_pmi ON patient_master_index
    USING (tenant_id = current_setting('app.current_tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true));

DROP POLICY IF EXISTS tenant_isolation_cae ON clinical_anatomical_events;
CREATE POLICY tenant_isolation_cae ON clinical_anatomical_events
    USING (tenant_id = current_setting('app.current_tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true));

DROP POLICY IF EXISTS tenant_isolation_billing ON billing_and_fulfillment_facts;
CREATE POLICY tenant_isolation_billing ON billing_and_fulfillment_facts
    USING (tenant_id = current_setting('app.current_tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true));

DROP POLICY IF EXISTS tenant_isolation_pricing ON branch_pricing_and_inventory;
CREATE POLICY tenant_isolation_pricing ON branch_pricing_and_inventory
    USING (tenant_id = current_setting('app.current_tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true));

DROP POLICY IF EXISTS tenant_isolation_media ON clinical_media_assets;
CREATE POLICY tenant_isolation_media ON clinical_media_assets
    USING (tenant_id = current_setting('app.current_tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true));

DROP POLICY IF EXISTS tenant_isolation_appt ON appointments_and_followups;
CREATE POLICY tenant_isolation_appt ON appointments_and_followups
    USING (tenant_id = current_setting('app.current_tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true));

DROP POLICY IF EXISTS tenant_isolation_kb ON medical_knowledge_chunks;
CREATE POLICY tenant_isolation_kb ON medical_knowledge_chunks
    USING (tenant_id IN ('GLOBAL', current_setting('app.current_tenant_id', true)))
    WITH CHECK (tenant_id IN ('GLOBAL', current_setting('app.current_tenant_id', true)));

DROP POLICY IF EXISTS tenant_isolation_drafts ON agent_action_drafts;
CREATE POLICY tenant_isolation_drafts ON agent_action_drafts
    USING (tenant_id = current_setting('app.current_tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true));

DROP POLICY IF EXISTS tenant_isolation_traces ON agent_audit_traces;
CREATE POLICY tenant_isolation_traces ON agent_audit_traces
    USING (tenant_id = current_setting('app.current_tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true));

-- 最小权限授予受限应用角色（禁止 TRUNCATE / DROP / 越权修改）
GRANT USAGE ON SCHEMA public TO agent_app_role;
GRANT SELECT ON specialty_dictionaries TO agent_app_role;
GRANT SELECT, INSERT, UPDATE ON
    patient_master_index,
    clinical_anatomical_events,
    billing_and_fulfillment_facts,
    branch_pricing_and_inventory,
    clinical_media_assets,
    appointments_and_followups,
    medical_knowledge_chunks,
    agent_action_drafts
TO agent_app_role;
GRANT SELECT, INSERT ON agent_audit_traces TO agent_app_role;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO agent_app_role;
