-- =====================================================================
-- 口腔医疗 Agent 数据中台 —— 03 数据库安全基线自动化自检脚本
-- 验证项：
--   1. 13 张核心表与 pgvector/pg_trgm 扩展就绪
--   2. raw_ingestion_records 防篡改触发器 100% 拦截 UPDATE/DELETE
--   3. speaker_role 约束 100% 拦截 'AGENT' 自举写入
--   4. 多租户 RLS 100% 隔离跨租户读取
-- =====================================================================

BEGIN;

DO $$
DECLARE
    v_table_count INTEGER;
    v_ext_count INTEGER;
    v_raw_id UUID;
    v_golden_raw_id UUID;
    v_blocked BOOLEAN := FALSE;
    v_golden_del_blocked BOOLEAN := FALSE;
    v_self_poison_blocked BOOLEAN := FALSE;
    v_visible_without_tenant INTEGER;
    v_visible_wrong_tenant INTEGER;
    v_visible_right_tenant INTEGER;
BEGIN
    -- 1. 校验 13 张核心表存在
    SELECT COUNT(*) INTO v_table_count
    FROM information_schema.tables
    WHERE table_schema = 'public'
      AND table_name IN (
          'specialty_dictionaries',
          'patient_master_index',
          'clinical_anatomical_events',
          'billing_and_fulfillment_facts',
          'branch_pricing_and_inventory',
          'clinical_media_assets',
          'appointments_and_followups',
          'medical_knowledge_chunks',
          'agent_action_drafts',
          'agent_audit_traces',
          'raw_ingestion_records',
          'data_lineage_links',
          'reconciliation_audit_log'
      );
    IF v_table_count <> 13 THEN
        RAISE EXCEPTION '[FAIL] 期望 13 张核心表，实际检测到 % 张', v_table_count;
    END IF;

    -- 2. 校验必需扩展
    SELECT COUNT(*) INTO v_ext_count
    FROM pg_extension
    WHERE extname IN ('uuid-ossp', 'vector', 'pg_trgm');
    IF v_ext_count <> 3 THEN
        RAISE EXCEPTION '[FAIL] 扩展缺失，期望 uuid-ossp/vector/pg_trgm 共 3 个，实际 % 个', v_ext_count;
    END IF;

    -- 3. 验证防篡改触发器
    INSERT INTO raw_ingestion_records (
        batch_id, tenant_id, source_system, authority_tier, speaker_role,
        source_record_id, desensitized_payload, payload_sha256, is_synthetic
    ) VALUES (
        uuid_generate_v4(), 'TENANT_VERIFY_A', 'MOCK_HIS_EMR', 2, 'DOCTOR',
        'VERIFY_REC_001', '{"note":"测试防篡改"}'::jsonb, repeat('a', 64), TRUE
    ) RETURNING raw_id INTO v_raw_id;

    BEGIN
        UPDATE raw_ingestion_records SET source_record_id = 'TAMPERED' WHERE raw_id = v_raw_id;
    EXCEPTION WHEN OTHERS THEN
        v_blocked := TRUE;
    END;
    IF NOT v_blocked THEN
        RAISE EXCEPTION '[FAIL] raw_ingestion_records 防篡改触发器未生效！';
    END IF;

    -- 3.1 验证双域红线：即使显式开启 allow_synthetic_purge='ON'，依然 100% 物理拦截删除黄金/真实存证 (is_synthetic=FALSE)
    INSERT INTO raw_ingestion_records (
        batch_id, tenant_id, source_system, authority_tier, speaker_role,
        source_record_id, desensitized_payload, payload_sha256, is_synthetic
    ) VALUES (
        uuid_generate_v4(), 'GLOBAL', 'TRUSTED_DOC', 1, 'SYSTEM',
        'VERIFY_GOLDEN_001', '{"note":"黄金源不可删"}'::jsonb, repeat('c', 64), FALSE
    ) RETURNING raw_id INTO v_golden_raw_id;

    PERFORM set_config('app.allow_synthetic_purge', 'ON', true);
    BEGIN
        DELETE FROM raw_ingestion_records WHERE raw_id = v_golden_raw_id;
    EXCEPTION WHEN OTHERS THEN
        v_golden_del_blocked := TRUE;
    END;
    PERFORM set_config('app.allow_synthetic_purge', 'OFF', true);
    IF NOT v_golden_del_blocked THEN
        RAISE EXCEPTION '[FAIL] 开启虚拟切除开关后竟允许删除黄金存证 (is_synthetic=FALSE)！';
    END IF;

    -- 4. 验证物理拦截 'AGENT' 自举写入
    BEGIN
        INSERT INTO raw_ingestion_records (
            batch_id, tenant_id, source_system, authority_tier, speaker_role,
            source_record_id, desensitized_payload, payload_sha256, is_synthetic
        ) VALUES (
            uuid_generate_v4(), 'TENANT_VERIFY_A', 'AGENT_PATIENT_FOLLOWUP', 3, 'AGENT',
            'VERIFY_POISON_001', '{"text":"AI自说自话"}'::jsonb, repeat('b', 64), TRUE
        );
    EXCEPTION WHEN check_violation THEN
        v_self_poison_blocked := TRUE;
    END;
    IF NOT v_self_poison_blocked THEN
        RAISE EXCEPTION '[FAIL] 未拦截 speaker_role = AGENT 的自举污染写入！';
    END IF;

    -- 5. 验证多租户 RLS 隔离（切换至受限角色 agent_app_role）
    INSERT INTO patient_master_index (tenant_id, external_id_hash, age_group, gender, is_synthetic)
    VALUES ('TENANT_VERIFY_A', 'hash_verify_001', '30-35', 'FEMALE', TRUE);

    SET LOCAL ROLE agent_app_role;

    -- 5.1 未设置租户上下文，应不可见
    PERFORM set_config('app.current_tenant_id', '', true);
    SELECT COUNT(*) INTO v_visible_without_tenant FROM patient_master_index;
    IF v_visible_without_tenant <> 0 THEN
        RAISE EXCEPTION '[FAIL] 未设租户时 RLS 泄露了 % 条记录', v_visible_without_tenant;
    END IF;

    -- 5.2 设置错误租户 TENANT_VERIFY_B，应不可见
    PERFORM set_config('app.current_tenant_id', 'TENANT_VERIFY_B', true);
    SELECT COUNT(*) INTO v_visible_wrong_tenant FROM patient_master_index;
    IF v_visible_wrong_tenant <> 0 THEN
        RAISE EXCEPTION '[FAIL] 跨租户访问泄露了 % 条记录', v_visible_wrong_tenant;
    END IF;

    -- 5.3 设置正确租户 TENANT_VERIFY_A，应准确可见 1 条
    PERFORM set_config('app.current_tenant_id', 'TENANT_VERIFY_A', true);
    SELECT COUNT(*) INTO v_visible_right_tenant FROM patient_master_index WHERE external_id_hash = 'hash_verify_001';
    IF v_visible_right_tenant <> 1 THEN
        RAISE EXCEPTION '[FAIL] 本租户查询期望 1 条，实际 % 条', v_visible_right_tenant;
    END IF;

    RESET ROLE;
    RAISE NOTICE '[PASS] 全部数据库结构、防篡改触发器、防自举约束与多租户 RLS 安全自检 100%% 通过！';
END
$$;

-- 回滚测试插入的临时校验数据，保持空库干净
ROLLBACK;
