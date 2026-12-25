-- 18｜MCP 统一临床控制面与 Rust 内核真实可观测元数据扩展
-- 向后兼容扩展分区表 agent_audit_traces，用于记录真实协议通道、调用树父子关联与 Rust/DB/LLM 分段耗时。

ALTER TABLE agent_audit_traces
    ADD COLUMN IF NOT EXISTS parent_trace_id UUID,
    ADD COLUMN IF NOT EXISTS span_id UUID NOT NULL DEFAULT uuid_generate_v4(),
    ADD COLUMN IF NOT EXISTS transport VARCHAR(24) NOT NULL DEFAULT 'mcp_http',
    ADD COLUMN IF NOT EXISTS mcp_protocol_version VARCHAR(16) NOT NULL DEFAULT '2026-07-28',
    ADD COLUMN IF NOT EXISTS mcp_method VARCHAR(32) NOT NULL DEFAULT 'tools/call',
    ADD COLUMN IF NOT EXISTS resource_uri VARCHAR(255),
    ADD COLUMN IF NOT EXISTS native_engine VARCHAR(24) NOT NULL DEFAULT 'rust_core',
    ADD COLUMN IF NOT EXISTS native_version VARCHAR(32),
    ADD COLUMN IF NOT EXISTS native_duration_us INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS db_duration_ms INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS llm_duration_ms INTEGER NOT NULL DEFAULT 0;

CREATE INDEX IF NOT EXISTS idx_audit_parent_trace
    ON agent_audit_traces (tenant_id, parent_trace_id, created_at DESC)
    WHERE parent_trace_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_audit_transport_engine
    ON agent_audit_traces (tenant_id, created_at DESC, transport, native_engine);
