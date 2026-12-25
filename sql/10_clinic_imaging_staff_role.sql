ALTER TABLE staff_accounts DROP CONSTRAINT IF EXISTS chk_staff_role;
ALTER TABLE staff_accounts ADD CONSTRAINT chk_staff_role
    CHECK (role IN ('ADMIN', 'DOCTOR', 'NURSE', 'CONSULTANT', 'FRONT_DESK', 'IMAGING'));
