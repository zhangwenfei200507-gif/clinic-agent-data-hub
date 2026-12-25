"""文档 02《Rust 确定性临床内核 native/dental_core 深度融合》全维度验收与模糊测试套件。"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import time
from uuid import uuid4

import pytest

from dental_hub.edge_privacy.deidentifier import (
    desensitize_free_text,
    format_text_for_audience,
    sanitize_audit_json,
)
from dental_hub.knowledge.terminology import (
    GoldenOntologyIndex,
    TERM_RELOAD_CHANNEL,
    get_dental_core,
    publish_term_snapshot_reload,
    start_term_reload_listener,
    stop_term_reload_listener,
    sync_pg_dictionaries_to_core,
)
from dental_hub.mcp_server.guardrails import (
    verify_authoritative_prices,
    verify_clinical_contraindications,
)
from dental_hub.memory import apply_rbac_redaction
from dental_hub.pipelines.evidence import evidence_spans, local_description


@pytest.mark.rust_parity
def test_dental_core_2000_boundary_fuzz_and_zero_false_positive():
    """2,000+ 条边界样本库：货币/日期/体温/百分比/时长/口语防截断/否定健康/计划保护 0 误标、0 漏标。"""
    core = get_dental_core(require_rust=True)
    assert core.engine_manifest()["engine"] == "rust_core"
    assert core.engine_manifest()["rules"] == 26

    # 1. 核心临床棘手边界逐项断言
    tricky = (
        "报价¥120，RMB 38，38/次，12月18日，体温36.8℃，15%，24h。"
        "左下36号牙缺牙，右下48号智齿反复肿痛，左上26号牙蛀牙，47号牙完好无蛀牙。"
    )
    parsed = core.parse_clinical_text(tricky, False)
    assert parsed["fdi_codes"] == ["36", "48", "26", "47"]
    by_fdi = {f["fdi_code"]: f for f in parsed["findings"]}
    assert by_fdi["36"]["condition"] == "MISSING"
    assert by_fdi["48"]["condition"] == "IMPACTED"
    assert by_fdi["26"]["condition"] == "CARIES"
    assert by_fdi["47"]["condition"] == "HEALTHY" and by_fdi["47"]["is_negated"] is True

    # 2. 治疗方案保护（is_plan_only = True，绝不篡改当前牙位状态）
    plan = core.parse_clinical_text("治疗方案：26充填 / 48拔除 / 36种植一期", True)
    assert plan["fdi_codes"] == ["26", "48", "36"]
    assert all(f["is_plan_only"] is True for f in plan["findings"])

    # 3. 2,000+ 组合模糊压测
    sites = [f"{q}{p}" for q in range(1, 5) for p in range(1, 9)]
    for i in range(2048):
        s1 = sites[i % 32]
        s2 = sites[(i * 5 + 11) % 32]
        sample = (
            f"患者{18 + (i % 55)}岁，2026-{(i % 12) + 1:02d}-{(i % 27) + 1:02d} 09:30，"
            f"体温36.{i % 9}℃，¥{120 + i}，RMB {38 + (i % 50)}，{38 + (i % 40)}/次，"
            f"15%，24h，手机+86 138-0013-{i % 10000:04d}。"
            f"检查：左上26号牙蛀牙，{s1}补牙，{s2} 种植体，47号牙完好无蛀牙。"
        )
        deid = desensitize_free_text(sample)
        assert f"138-0013-{i % 10000:04d}" not in deid.cleaned_text
        res = core.parse_clinical_text(deid.cleaned_text, False)
        expected = list(dict.fromkeys(["26", s1, s2, "47"]))
        assert res["fdi_codes"] == expected, f"第 {i} 条样本解析偏差: {res['fdi_codes']} != {expected}"

    # 4. UTF-16 高亮偏移精确性（含 Emoji surrogate pair）
    sp = evidence_spans("🦷26深龋，青霉素过敏，36种植体")
    assert sp[0]["start"] == 2 and sp[0]["end"] == 4 and sp[0]["kind"] == "tooth"
    assert local_description("左下36号牙缺牙，右下48号智齿反复肿痛，左上26号牙蛀牙", "36") == "左下36号牙缺牙"

    # 5. Schema v1 断言：局部否定不清除同牙充填、未来计划仅入计划、家属表述与本人隔离
    assert parsed["assertion_schema_version"] == 1
    mixed_res = core.parse_clinical_text("36号牙未见龋坏，36号牙已充填", False)
    assert mixed_res["assertion_schema_version"] == 1
    assert any(
        a["fdi_code"] == "36" and a["condition"] == "FILLING" and a["polarity"] == "AFFIRMED"
        for a in mixed_res["assertions"]
    )
    assert any(
        a["fdi_code"] == "36" and a["condition"] == "CARIES" and a["polarity"] == "NEGATED"
        for a in mixed_res["assertions"]
    )
    assert all(a["intent"] != "EXPLICIT_HEALTHY" for a in mixed_res["assertions"])


@pytest.mark.rust_parity
def test_privacy_gb11643_json_tree_and_audience_formatting():
    """校验 GB 11643-1999 身份证防误杀、临床词排除表、JSON 树擦除与分受众引用清理。"""
    # 非法校验码 18 位设备流水号不误杀
    serial = "设备流水号 110105199001011234 正常在线"
    assert desensitize_free_text(serial).cleaned_text == serial
    # 合法 GB 11643 身份证必脱敏
    valid_id = "就诊人 11010519491231002X 复诊"
    assert "[IDCARD_1]" in desensitize_free_text(valid_id).cleaned_text
    # 显式“身份证”语境合成测试号必脱敏
    syn = "虚拟患者林小测试，手机号+86 139 0000 9191，身份证110101199105129191，住朝阳区虚拟花园3栋"
    r_syn = desensitize_free_text(syn, known_names=["林小测试"])
    assert "[IDCARD_1]" in r_syn.cleaned_text and "[PHONE_1]" in r_syn.cleaned_text
    assert "[PER_1]" in r_syn.cleaned_text and "[ADDR_1]" in r_syn.cleaned_text
    # 临床高频词绝不误脱敏
    clinical_phrase = "新患者建档完成，患者自述36牙冷热敏感，患者档案已同步。"
    assert desensitize_free_text(clinical_phrase).cleaned_text == clinical_phrase

    # JSON 审计树整树脱敏
    safe_json, cnt = sanitize_audit_json(
        {"full_name": "张三", "phone": "13800138000", "birth_date": "1990-01-01", "nested": {"msg": "张三电话138-0013-8000"}},
        known_names=["张三"],
    )
    assert cnt >= 4 and "张三" not in safe_json and "13800138000" not in safe_json
    assert "[VAULT_ENCRYPTED_FULL_NAME]" in safe_json and "[GENERALIZED]" in safe_json

    # 分受众输出整形（半角/全角/跨行引用与占位符）
    raw_reply = "现行价9800元【依据：SOP-IMPLANT v2.0\n| chunk:abcd1234 | raw:ef567890】，联系[PHONE_1]。"
    pat_out, stripped = format_text_for_audience(raw_reply, audience="PATIENT")
    assert stripped >= 2
    assert "依据" not in pat_out and "chunk:" not in pat_out and "raw:" not in pat_out
    assert "（隐私信息已隐藏）" in pat_out
    doc_out, doc_stripped = format_text_for_audience(raw_reply, audience="CLINICIAN")
    assert doc_stripped == 0 and doc_out == raw_reply


@pytest.mark.rust_parity
def test_guard_contraindications_bitemporal_and_rbac():
    """校验 26 条禁忌否定/转折窗、金额护栏、RBAC 21 类高敏词裁剪与双时态 3D 仲裁 4 铁律。"""
    core = get_dental_core(require_rust=True)

    # 禁忌红牌 + 中文否定 + 转折
    assert verify_clinical_contraindications(patient_risk_text="青霉素过敏", proposed_text="请口服阿莫西林")["passed"] is False
    assert verify_clinical_contraindications(patient_risk_text="青霉素过敏", proposed_text="因青霉素过敏，严禁服用阿莫西林。")["passed"] is True
    assert verify_clinical_contraindications(patient_risk_text="青霉素过敏", proposed_text="虽然禁用阿莫西林，但可以少量吃阿莫西林")["passed"] is False

    # 金额护栏
    assert verify_authoritative_prices(proposed_text="现行报价¥9,800元", authoritative_numbers=[9800.0])["passed"] is True
    assert "PRICE_MISMATCH" in verify_authoritative_prices(proposed_text="活动价12800元", authoritative_numbers=[9800.0])["flags"]

    # RBAC 21 类高敏病史裁剪
    l1 = {
        "gender": "MALE",
        "age_months": 420,
        "allergies": [{"substance": "青霉素"}],
        "systemic_conditions": [
            {"condition": "乙型肝炎病毒携带", "medications": ["舍曲林"]},
            {"condition": "高血压", "medications": ["氨氯地平"]},
        ],
        "clinical_alerts": [
            {"code": "RESTRICTED_HISTORY", "note": "HIV 隐私"},
            {"code": "ALLERGY", "note": "青霉素过敏"},
        ],
        "l1_profile_summary": "乙肝 | 舍曲林 | 青霉素过敏",
    }
    safe_l1, _, _, meta = apply_rbac_redaction(
        l1_profile=l1,
        recent_events=[{"sensitivity_level": "RESTRICTED", "description": "抑郁症随访"}, {"sensitivity_level": "NORMAL", "description": "36补牙"}],
        patient_reports=[],
        operator_role="FRONT_DESK",
    )
    assert meta["rbac_redacted"] is True
    assert meta["redacted_conditions_count"] == 1
    assert meta["redacted_alerts_count"] == 1
    assert meta["redacted_events_count"] == 1
    assert "舍曲林" not in safe_l1["l1_profile_summary"]
    assert "青霉素" in safe_l1["l1_profile_summary"]

    # 双时态 3D 仲裁 4 铁律
    snaps = json.dumps(
        [
            {
                "snapshot_id": "snap-rel",
                "status": "RELEASED_TO_PATIENT",
                "captured_by_staff_id": "IMAGING_AI_AGENT",
                "released_at": "2026-12-18T10:00:00Z",
                "teeth_state": [{"fdi": "36", "condition": "MISSING", "note": "36真实缺牙"}],
            }
        ]
    )
    evs = json.dumps(
        [
            {
                "fdi": "36",
                "condition": "IMPLANT",
                "event_type": "TREATMENT_PLAN",
                "standard_code": "PLAN_IMPLANT",
                "verification_status": "VERIFIED",
                "is_verified": True,
            }
        ]
    )
    twin = core.reconcile_dental_twin(snaps, evs)
    assert twin["selected_snapshot_id"] == "snap-rel"
    assert twin["teeth"]["36"]["condition"] == "MISSING"
    assert "PLAN_IMPLANT" in twin["teeth"]["36"]["plan_tags"]


@pytest.mark.rust_parity
def test_performance_baseline_and_64_thread_concurrency():
    """硬性性能验收：单次全套 P50 < 60μs、P95 < 120μs，64 线程并发压测 0 阻塞 0 错误。"""
    core = get_dental_core(require_rust=True)
    sample = (
        "患者林小测试，手机号139-0000-9191，身份证11010519491231002X，报价¥9800元，"
        "2026-12-18 18:30复诊，体温36.8℃，15%，24h。检查：左下36号牙缺牙，右下48号智齿反复肿痛，"
        "左上26号牙蛀牙，47号牙完好无蛀牙。[依据: SOP-1 | chunk:abcd1234 | raw:ef567890]"
    )
    for _ in range(200):
        d = core.desensitize_text(sample, ["林小测试"])
        core.parse_clinical_text(d["cleaned_text"], False)
        core.check_contraindications("青霉素过敏，高血压", "您有青霉素过敏史，严禁服用阿莫西林", True)
        core.verify_prices_and_citations(d["cleaned_text"], [9800.0], ["ef567890"], ["abcd1234"], False, False, True)

    times_us: list[float] = []
    for _ in range(1500):
        t0 = time.perf_counter_ns()
        d = core.desensitize_text(sample, ["林小测试"])
        p = core.parse_clinical_text(d["cleaned_text"], False)
        c = core.check_contraindications("青霉素过敏，高血压", "您有青霉素过敏史，严禁服用阿莫西林", True)
        v = core.verify_prices_and_citations(d["cleaned_text"], [9800.0], ["ef567890"], ["abcd1234"], False, False, True)
        times_us.append((time.perf_counter_ns() - t0) / 1000.0)
        assert p["fdi_codes"] == ["36", "48", "26", "47"]
        assert c["passed"] is True and v["passed"] is True

    times_us.sort()
    p50 = times_us[int(len(times_us) * 0.50)]
    p95 = times_us[int(len(times_us) * 0.95)]
    assert p50 < 60.0, f"P50 超标: {p50:.2f}us >= 60us"
    assert p95 < 120.0, f"P95 超标: {p95:.2f}us >= 120us"

    def _run_worker(wid: int) -> int:
        for _ in range(60):
            d = core.desensitize_text(sample, ["林小测试"])
            p = core.parse_clinical_text(d["cleaned_text"], False)
            assert p["fdi_codes"] == ["36", "48", "26", "47"]
        return wid

    with ThreadPoolExecutor(max_workers=64) as pool:
        assert len(list(pool.map(_run_worker, range(64)))) == 64


@pytest.mark.integration
def test_pg_dictionary_arcswap_hot_reload_via_redis_pubsub():
    """热更新验证：PG 词典新增词条并经 Redis Pub/Sub 广播，2 秒内全量快照版本号递增且并发读 0 报错。"""
    from dental_hub.db import admin_connection

    sync_pg_dictionaries_to_core()
    core = get_dental_core(require_rust=True)
    before_ver = int(core.engine_manifest()["snapshot_version"])
    test_code = f"ITI_HOT_{uuid4().hex[:8].upper()}"
    test_alias = f"热重载测试导板{uuid4().hex[:6]}"

    start_term_reload_listener()
    try:
        with admin_connection() as conn:
            with conn.transaction():
                conn.execute(
                    """
                    INSERT INTO specialty_dictionaries (
                        specialty, code_system, code_value, display_name_zh, aliases, attribute_schema, is_active
                    ) VALUES ('DENTAL', 'IMPLANT_ITI_EFP', %s, %s, %s::jsonb, '{}'::jsonb, TRUE)
                    """,
                    (test_code, f"测试种植导板({test_code})", json.dumps([test_alias], ensure_ascii=False)),
                )

        # 并发读期间执行热重载与 Redis Pub/Sub 广播，验证 0 报错且 2 秒内可召回新词
        errors: list[Exception] = []

        def _reader() -> None:
            try:
                for _ in range(100):
                    core.lookup_terms("根管治疗", 4, None)
            except Exception as exc:
                errors.append(exc)

        with ThreadPoolExecutor(max_workers=8) as pool:
            futs = [pool.submit(_reader) for _ in range(8)]
            reload_res = publish_term_snapshot_reload(reason=f"test:{test_code}")
            for f in futs:
                f.result()

        assert not errors
        assert reload_res["reloaded"] is True
        assert reload_res["snapshot_version"] > before_ver
        assert reload_res["total_terms"] >= 1200

        # 验证立即可召回新词条
        hit = core.lookup_terms(test_alias, 6, None)
        assert any(m["code"] == test_code for m in hit["matches"])
    finally:
        with admin_connection() as conn:
            with conn.transaction():
                conn.execute(
                    "DELETE FROM specialty_dictionaries WHERE specialty = 'DENTAL' AND code_system = 'IMPLANT_ITI_EFP' AND code_value = %s",
                    (test_code,),
                )
        publish_term_snapshot_reload(reason=f"cleanup:{test_code}")
        stop_term_reload_listener()
