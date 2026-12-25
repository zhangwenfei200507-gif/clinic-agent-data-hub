-- 19｜MCP 真实观测元数据扩展（消除历史默认值与缺失版本推断误判）
-- 旧迁移 01–18 保持不可变；本迁移去除 agent_audit_traces 的误导性新写入默认值，
-- 新增可空观测列区分请求声明版本、协商版本、版本来源、校验结果与实际执行引擎。

ALTER TABLE agent_audit_traces
    ALTER COLUMN mcp_protocol_version DROP NOT NULL,
    ALTER COLUMN mcp_protocol_version DROP DEFAULT,
    ALTER COLUMN native_engine DROP NOT NULL,
    ALTER COLUMN native_engine DROP DEFAULT,
    ALTER COLUMN transport DROP NOT NULL,
    ALTER COLUMN transport DROP DEFAULT,
    ALTER COLUMN mcp_method DROP NOT NULL,
    ALTER COLUMN mcp_method DROP DEFAULT,
    ADD COLUMN IF NOT EXISTS requested_protocol_version VARCHAR(24),
    ADD COLUMN IF NOT EXISTS negotiated_protocol_version VARCHAR(24),
    ADD COLUMN IF NOT EXISTS version_source VARCHAR(24)
        CHECK (version_source IS NULL OR version_source IN ('request', 'internal_contract', 'absent', 'unknown')),
    ADD COLUMN IF NOT EXISTS validation_outcome VARCHAR(24)
        CHECK (validation_outcome IS NULL OR validation_outcome IN ('accepted', 'rejected', 'unknown')),
    ADD COLUMN IF NOT EXISTS actual_native_engine VARCHAR(24)
        CHECK (actual_native_engine IS NULL OR actual_native_engine IN ('rust_core', 'python_fallback', 'not_invoked', 'unknown'));

-- 保留历史记录原样，将未证实来源的存量记录统一标为 unknown，绝不伪造版本或引擎证据
UPDATE agent_audit_traces
SET
    version_source = 'unknown',
    validation_outcome = 'unknown',
    actual_native_engine = 'unknown'
WHERE version_source IS NULL
  AND validation_outcome IS NULL
  AND actual_native_engine IS NULL;

CREATE INDEX IF NOT EXISTS idx_audit_observed_version
    ON agent_audit_traces (tenant_id, created_at DESC, version_source, validation_outcome);
