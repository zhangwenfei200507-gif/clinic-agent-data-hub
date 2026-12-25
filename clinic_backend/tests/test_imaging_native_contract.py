"""任务 1：诊所影像 Rust 原生解析契约测试（R0 探针与调用计数，防正则静默回退）。"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import dental_core
import pytest

from clinic_bff.encounters import imaging_agent as ia


def _make_mock_conn():
    conn = MagicMock()
    conn.execute.return_value.fetchall.return_value = []
    return conn


def test_brief_preserves_confirmed_tooth_across_report_and_draft():
    conn = _make_mock_conn()
    conn.execute.return_value.fetchall.side_effect = [[
        {"kind": "PREPARATION", "payload": {"handoff": "38号牙缺失"}},
        {"kind": "SIGNED_NOTE", "payload": {"text": "主诉：36号牙缺失。检查：37号牙已充填。45号牙拔除"}},
        {"kind": "NOTE_DRAFT", "payload": {"text": "36号牙缺失，46号牙龋坏"}},
    ], []]
    visit = {"tenant_id": "QA", "branch_id": "QA", "patient_uuid": "synthetic", "encounter_id": "visit"}
    twin = {"teeth": [{"fdi": "36", "condition": "FILLING", "verified_source": "CLINICAL_VERIFIED"}]}
    with patch.object(ia, "_resolve_local_patient_name", return_value="合成患者"), \
            patch.object(ia, "fetch_hub_dental_twin", return_value=twin):
        brief = ia.build_clinical_brief(conn, visit)
    assert {i["fdi"]: i["condition"] for i in brief["detected_findings"]} == {
        "36": "FILLING", "37": "FILLING",
    }


def test_r0_imaging_native_contract_and_call_count(monkeypatch):
    """验证报价/日期不误标牙号、自述保留来源、否定不增异常、计划不增已拔事实，且真实经过 DentalCoreEngine 原生调用。"""
    from clinic_bff import clinical_core

    native_calls: list[tuple[str, bool]] = []
    engine = clinical_core.get_clinical_core()
    orig_parse = engine.parse_clinical_text

    class _CountingEngine:
        def __getattr__(self, name):
            return getattr(engine, name)

        def parse_clinical_text(self, text: str, is_treatment_plan: bool = False):
            native_calls.append((text, is_treatment_plan))
            return orig_parse(text, is_treatment_plan)

    monkeypatch.setattr(clinical_core, "get_clinical_core", lambda: _CountingEngine())

    # 1. 直接验证 parse_findings 原生解析器
    p_price = clinical_core.parse_findings("报价38元要补牙", source="PATIENT_REPORTED")
    assert p_price["status"] == "ok"
    assert p_price["engine"] == "rust_core"
    assert p_price["findings"] == {}, f"金额不应误标牙号: {p_price}"

    p_date = clinical_core.parse_findings("12月18日补牙", source="PATIENT_REPORTED")
    assert p_date["findings"] == {}, f"日期不应误标牙号: {p_date}"

    p_missing = clinical_core.parse_findings("36号牙缺牙", source="PATIENT_REPORTED")
    assert "36" in p_missing["findings"]
    assert p_missing["findings"]["36"]["condition"] == "MISSING"
    assert p_missing["findings"]["36"]["source"] == "PATIENT_REPORTED"

    p_neg = clinical_core.parse_findings("47未见龋坏", source="DOCTOR_NOTE")
    assert "47" not in p_neg["findings"], f"否定健康不应新增异常: {p_neg}"
    assert "47" in p_neg["negated_fdi"]

    p_plan = clinical_core.parse_findings("计划48拔除", source="DOCTOR_NOTE")
    assert "48" not in p_plan["findings"], f"治疗计划不应新增已拔事实: {p_plan}"
    assert any(item["fdi"] == "48" and item["is_plan_only"] for item in p_plan["plan_items"])

    p_plan_explicit = clinical_core.parse_findings("48拔除", is_treatment_plan=True, source="TREATMENT_PLAN")
    assert "48" not in p_plan_explicit["findings"]
    assert any(item["fdi"] == "48" and item["is_plan_only"] for item in p_plan_explicit["plan_items"])

    # 2. 联动 collect_patient_clinical_context 与 build_clinical_brief
    conn = _make_mock_conn()
    visit_base = {
        "tenant_id": "QA_TENANT",
        "branch_id": "QA_BRANCH",
        "patient_uuid": "00000000-0000-4000-8000-000000000001",
        "encounter_id": "00000000-0000-4000-8000-000000000002",
    }

    with (
        patch.object(ia, "_resolve_local_patient_name", return_value="测试患者"),
        patch.object(ia, "fetch_hub_dental_twin", return_value=None),
    ):
        for noisy in ("报价38元要补牙", "12月18日补牙", "47未见龋坏", "计划48拔除"):
            visit = {**visit_base, "intake": noisy}
            ctx = ia.collect_patient_clinical_context(conn, visit)
            brief = ia.build_clinical_brief(conn, visit)
            assert ctx["findings"] == {}, f"输入 '{noisy}' 不应产生异常牙位: {ctx['findings']}"
            assert ctx["projection_findings"] == {}
            assert "重点关注" not in brief["suggested_order"]["region"], f"输入 '{noisy}' 错出关注牙位: {brief['suggested_order']}"

        visit_ok = {**visit_base, "intake": "36号牙缺牙"}
        ctx_ok = ia.collect_patient_clinical_context(conn, visit_ok)
        brief_ok = ia.build_clinical_brief(conn, visit_ok)
        assert "36" in ctx_ok["findings"]
        assert ctx_ok["findings"]["36"]["condition"] == "MISSING"
        assert ctx_ok["findings"]["36"]["source"] == "PATIENT_REPORTED"
        # 未经中台确认的自述绝不进入 projection_findings
        assert ctx_ok["projection_findings"] == {}
        assert "36" in brief_ok["suggested_order"]["region"]
        assert any(item["fdi"] == "36" and item["source"] == "PATIENT_REPORTED" for item in brief_ok["detected_findings"])

    assert len(native_calls) >= 12, f"必须真实调用 DentalCoreEngine.parse_clinical_text，实际调用次数: {len(native_calls)}"


def test_r0_unavailable_native_core_stops_auto_tooth_suggestions(monkeypatch):
    """当原生解析核心不可用时，必须停止自动生成牙位建议（绝不静默回退宽泛正则），并保留原文证据。"""
    from clinic_bff import clinical_core

    monkeypatch.setattr(clinical_core, "get_clinical_core", lambda: (_ for _ in ()).throw(RuntimeError("native unavailable")))

    res = clinical_core.parse_findings("报价38元要补牙，36号牙缺牙", source="PATIENT_REPORTED")
    assert res["status"] == "unavailable"
    assert res["findings"] == {}

    conn = _make_mock_conn()
    visit = {
        "tenant_id": "QA_TENANT",
        "branch_id": "QA_BRANCH",
        "patient_uuid": "00000000-0000-4000-8000-000000000001",
        "encounter_id": "00000000-0000-4000-8000-000000000002",
        "intake": "报价38元要补牙，36号牙缺牙",
    }
    with (
        patch.object(ia, "_resolve_local_patient_name", return_value="测试患者"),
        patch.object(ia, "fetch_hub_dental_twin", return_value=None),
    ):
        ctx = ia.collect_patient_clinical_context(conn, visit)
        brief = ia.build_clinical_brief(conn, visit)
        assert ctx["findings"] == {}
        assert ctx["native_parser_status"] == "unavailable"
        assert "报价38元要补牙" in ctx["complaints_summary"]
        assert "重点关注" not in brief["suggested_order"]["region"]


def test_r0_startup_self_check_verifies_real_samples():
    """启动自检必须真正执行解析、脱敏、否定与计划四类样本校验。"""
    from clinic_bff.clinical_core import verify_clinical_core_startup

    report = verify_clinical_core_startup()
    assert report["ok"] is True
    assert report["engine"] == "rust_core"
    assert report["checks"]["noise_price_zero_fdi"] is True
    assert report["checks"]["noise_date_zero_fdi"] is True
    assert report["checks"]["missing_tooth_36"] is True
    assert report["checks"]["negated_47_healthy"] is True
    assert report["checks"]["plan_48_not_missing"] is True
    assert report["checks"]["privacy_phone_redacted"] is True


def test_task2_six_readonly_cases_and_partial_negation_preserves_filling():
    """任务 2：6 条只读函数对照与同牙局部否定保留充填（不推断整牙健康、不把咨询归否定）。"""
    from clinic_bff import clinical_core

    c_plan = clinical_core.parse_findings("计划48拔除", source="PATIENT_REPORTED")
    assert c_plan["findings"] == {}
    assert any(p["fdi"] == "48" for p in c_plan["plan_items"])
    assert c_plan["explicit_healthy_fdi"] == []

    c_not_ext = clinical_core.parse_findings("36号牙尚未拔除", source="PATIENT_REPORTED")
    assert c_not_ext["findings"] == {}
    assert c_not_ext["explicit_healthy_fdi"] == []
    assert any(n["fdi"] == "36" and n["condition"] == "MISSING" for n in c_not_ext["negated_conditions"])

    c_neg_caries = clinical_core.parse_findings("36号牙未见龋坏", source="DOCTOR_NOTE")
    assert c_neg_caries["findings"] == {}
    assert c_neg_caries["explicit_healthy_fdi"] == []
    assert any(n["fdi"] == "36" and n["condition"] == "CARIES" for n in c_neg_caries["negated_conditions"])

    c_mixed = clinical_core.parse_findings("36号牙未见龋坏，36号牙已充填", source="DOCTOR_NOTE")
    assert c_mixed["findings"].get("36", {}).get("condition") == "FILLING"
    assert c_mixed["explicit_healthy_fdi"] == []
    assert any(n["fdi"] == "36" and n["condition"] == "CARIES" for n in c_mixed["negated_conditions"])

    c_question = clinical_core.parse_findings("36号牙只咨询种植费用", source="PATIENT_REPORTED")
    assert c_question["findings"] == {}
    assert c_question["negated_fdi"] == []
    assert c_question["explicit_healthy_fdi"] == []
    assert any(u.get("fdi") == "36" and u.get("intent") == "QUESTION" for u in c_question["unresolved"])

    c_missing = clinical_core.parse_findings("36号牙缺牙", source="PATIENT_REPORTED")
    assert c_missing["findings"].get("36", {}).get("condition") == "MISSING"
    assert c_missing["explicit_healthy_fdi"] == []

    # 家属表述绝不进入患者建议；无明确牙位时不自动预填 36
    conn = _make_mock_conn()
    visit_base = {
        "tenant_id": "QA_TENANT",
        "branch_id": "QA_BRANCH",
        "patient_uuid": "00000000-0000-4000-8000-000000000001",
        "encounter_id": "00000000-0000-4000-8000-000000000002",
    }
    with (
        patch.object(ia, "_resolve_local_patient_name", return_value="测试患者"),
        patch.object(ia, "fetch_hub_dental_twin", return_value=None),
    ):
        brief_fam = ia.build_clinical_brief(conn, {**visit_base, "intake": "我妈妈36号牙缺失，我自己没有缺牙"})
        assert brief_fam["detected_findings"] == []
        assert brief_fam["suggested_note"]["tooth"] == ""
        assert "暂未识别到明确牙位" in brief_fam["suggested_note"]["finding"] or brief_fam.get("no_tooth_notice")

        brief_plan = ia.build_clinical_brief(conn, {**visit_base, "intake": "下周再拔除48号牙"})
        assert brief_plan["detected_findings"] == []
        assert any(p["fdi"] == "48" for p in brief_plan.get("plan_items") or [])
        assert "48" not in brief_plan["suggested_order"]["region"]
