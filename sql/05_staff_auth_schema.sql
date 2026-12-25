-- =====================================================================
-- 口腔医疗 Agent 数据中台 —— 05 员工工号登录、门店授权、开通码与审计迁移
-- 幂等执行，完全兼容多租户 RLS 策略与 agent_app_role 最小权限模型
-- =====================================================================

-- 1. 员工主账号表（内部以稳定 staff_id 关联权限与审计，同机构 employee_no 唯一）
CREATE TABLE IF NOT EXISTS staff_accounts (
    staff_id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id VARCHAR(64) NOT NULL,
    employee_no VARCHAR(64) NOT NULL,
    display_name VARCHAR(128) NOT NULL,
    role VARCHAR(24) NOT NULL,
    status VARCHAR(24) NOT NULL DEFAULT 'PENDING',
    auth_version INTEGER NOT NULL DEFAULT 1,
    idp_issuer VARCHAR(255),
    idp_subject VARCHAR(255),
    password_hash TEXT,
    mfa_required BOOLEAN NOT NULL DEFAULT FALSE,
    totp_secret_encrypted TEXT,
    mfa_enrolled_at TIMESTAMPTZ,
    phone_last4 VARCHAR(8),
    is_synthetic BOOLEAN NOT NULL DEFAULT FALSE,
    activated_at TIMESTAMPTZ,
    activated_by VARCHAR(64),
    created_by VARCHAR(64) NOT NULL DEFAULT 'SYSTEM_BOOTSTRAP',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT chk_staff_role CHECK (role IN ('ADMIN', 'DOCTOR', 'NURSE', 'CONSULTANT', 'FRONT_DESK', 'IMAGING')),
    CONSTRAINT chk_staff_status CHECK (status IN ('PENDING', 'ACTIVE', 'DISABLED'))
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_staff_tenant_empno_ci
    ON staff_accounts(tenant_id, UPPER(employee_no));

CREATE UNIQUE INDEX IF NOT EXISTS uq_staff_idp_subject
    ON staff_accounts(idp_issuer, idp_subject)
    WHERE idp_issuer IS NOT NULL AND idp_subject IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_staff_tenant_status
    ON staff_accounts(tenant_id, status, role);

-- 2. 员工门店授权成员关系表（单门店自动进入，多门店显示服务端授权列表）
CREATE TABLE IF NOT EXISTS staff_branch_memberships (
    membership_id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id VARCHAR(64) NOT NULL,
    staff_id UUID NOT NULL REFERENCES staff_accounts(staff_id) ON DELETE CASCADE,
    branch_id VARCHAR(64) NOT NULL,
    is_default BOOLEAN NOT NULL DEFAULT FALSE,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    granted_by VARCHAR(64) NOT NULL DEFAULT 'SYSTEM_BOOTSTRAP',
    granted_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE(tenant_id, staff_id, branch_id)
);

CREATE INDEX IF NOT EXISTS idx_staff_branch_active
    ON staff_branch_memberships(tenant_id, staff_id, is_active);

-- 3. 一次性开通码表（仅存 SHA-256 摘要，重发立即撤销旧码，并发激活仅消费一次）
CREATE TABLE IF NOT EXISTS staff_activation_codes (
    code_id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id VARCHAR(64) NOT NULL,
    staff_id UUID NOT NULL REFERENCES staff_accounts(staff_id) ON DELETE CASCADE,
    employee_no VARCHAR(64) NOT NULL,
    code_sha256 CHAR(64) NOT NULL UNIQUE,
    status VARCHAR(24) NOT NULL DEFAULT 'ISSUED',
    issued_by VARCHAR(64) NOT NULL,
    issued_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at TIMESTAMPTZ NOT NULL,
    consumed_at TIMESTAMPTZ,
    revoked_at TIMESTAMPTZ,
    revoked_reason TEXT,
    CONSTRAINT chk_activation_status CHECK (status IN ('ISSUED', 'CONSUMED', 'REVOKED', 'EXPIRED'))
);

CREATE INDEX IF NOT EXISTS idx_activation_staff_status
    ON staff_activation_codes(tenant_id, staff_id, status, expires_at DESC);

-- 4. 员工身份与授权审计日志（仅追加，严禁记录明文密码或开通码）
CREATE TABLE IF NOT EXISTS staff_auth_audit_log (
    audit_id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id VARCHAR(64) NOT NULL,
    staff_id UUID,
    employee_no VARCHAR(64),
    actor_staff_id UUID,
    actor_employee_no VARCHAR(64),
    branch_id VARCHAR(64),
    action VARCHAR(48) NOT NULL,
    target_ref VARCHAR(128),
    decision VARCHAR(24) NOT NULL,
    detail JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_staff_audit_tenant_time
    ON staff_auth_audit_log(tenant_id, created_at DESC);

ALTER TABLE staff_accounts ADD COLUMN IF NOT EXISTS totp_secret_encrypted TEXT;
ALTER TABLE staff_accounts ADD COLUMN IF NOT EXISTS mfa_enrolled_at TIMESTAMPTZ;

-- 5. 全部 4 表启用多租户行级安全（RLS）并授予受限应用角色最小权限
ALTER TABLE staff_accounts ENABLE ROW LEVEL SECURITY;
ALTER TABLE staff_branch_memberships ENABLE ROW LEVEL SECURITY;
ALTER TABLE staff_activation_codes ENABLE ROW LEVEL SECURITY;
ALTER TABLE staff_auth_audit_log ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS tenant_isolation_staff_accounts ON staff_accounts;
CREATE POLICY tenant_isolation_staff_accounts ON staff_accounts
    USING (tenant_id = current_setting('app.current_tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true));

DROP POLICY IF EXISTS tenant_isolation_staff_branches ON staff_branch_memberships;
CREATE POLICY tenant_isolation_staff_branches ON staff_branch_memberships
    USING (tenant_id = current_setting('app.current_tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true));

DROP POLICY IF EXISTS tenant_isolation_staff_codes ON staff_activation_codes;
CREATE POLICY tenant_isolation_staff_codes ON staff_activation_codes
    USING (tenant_id = current_setting('app.current_tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true));

DROP POLICY IF EXISTS tenant_isolation_staff_audit ON staff_auth_audit_log;
CREATE POLICY tenant_isolation_staff_audit ON staff_auth_audit_log
    USING (tenant_id = current_setting('app.current_tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true));

GRANT SELECT, INSERT, UPDATE ON staff_accounts TO agent_app_role;
GRANT SELECT, INSERT, UPDATE, DELETE ON staff_branch_memberships TO agent_app_role;
GRANT SELECT, INSERT, UPDATE ON staff_activation_codes TO agent_app_role;
GRANT SELECT, INSERT ON staff_auth_audit_log TO agent_app_role;
