"""任务 1：原生 Rust 临床语义断言层（主语 / 极性 / 时态 / 意图 / 偏移）逐句契约测试。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dental_hub.knowledge.terminology import get_dental_core

FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "dental_assertions.json"

VALID_SUBJECTS = {"PATIENT", "OTHER", "UNKNOWN"}
VALID_POLARITIES = {"AFFIRMED", "NEGATED", "UNCERTAIN"}
VALID_TEMPORALITIES = {"CURRENT", "COMPLETED", "PLANNED", "HISTORICAL", "UNKNOWN"}
VALID_INTENTS = {"FINDING", "PROCEDURE", "QUESTION", "EXPLICIT_HEALTHY", "UNKNOWN"}


def _load_fixture() -> dict:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def _match_required_assertion(actuals: list[dict], req: dict, text: str) -> bool:
    raw = text.encode("utf-8")
    for a in actuals:
        if a.get("fdi_code") != req.get("fdi_code"):
            continue
        if "condition" in req and a.get("condition") != req.get("condition"):
            continue
        if "subject" in req and a.get("subject") != req.get("subject"):
            continue
        if "polarity" in req and a.get("polarity") != req.get("polarity"):
            continue
        if "temporality" in req and a.get("temporality") != req.get("temporality"):
            continue
        if "temporality_in" in req and a.get("temporality") not in req["temporality_in"]:
            continue
        if "intent" in req and a.get("intent") != req.get("intent"):
            continue
        if "intent_in" in req and a.get("intent") not in req["intent_in"]:
            continue
        sb, eb = a.get("start_byte"), a.get("end_byte")
        if not (isinstance(sb, int) and isinstance(eb, int) and 0 <= sb <= eb <= len(raw)):
            return False
        raw[sb:eb].decode("utf-8")
        return True
    return False


def _active_patient_findings_from_assertions(assertions: list[dict]) -> dict[str, str]:
    """按任务 1 契约仅从 PATIENT + AFFIRMED + (CURRENT|COMPLETED) 无冲突断言投影现症。"""
    by_tooth: dict[str, list[dict]] = {}
    for a in assertions:
        fdi = a.get("fdi_code")
        if not fdi:
            continue
        if a.get("subject") != "PATIENT":
            continue
        if a.get("polarity") != "AFFIRMED":
            continue
        if a.get("temporality") not in ("CURRENT", "COMPLETED"):
            continue
        if a.get("intent") not in ("FINDING", "PROCEDURE"):
            continue
        if not a.get("condition") or a.get("condition") == "HEALTHY":
            continue
        by_tooth.setdefault(fdi, []).append(a)

    out: dict[str, str] = {}
    for fdi, items in by_tooth.items():
        if any(it.get("conflict_reason") for it in items):
            continue
        completed = [it for it in items if it.get("temporality") == "COMPLETED"]
        if completed:
            out[fdi] = completed[-1]["condition"]
        else:
            out[fdi] = items[-1]["condition"]
    return out


@pytest.mark.rust_parity
def test_assertions_by_subject_time_and_tooth():
    """任务 1.1：核查 assertion_schema_version=1、锁定 30 条挑战句与 30 条扩展回归集的逐字段语义及禁止误判边界。"""
    core = get_dental_core(require_rust=True)
    manifest = core.engine_manifest()
    assert manifest.get("engine") == "rust_core"
    assert manifest.get("assertion_schema_version") == 1, f"manifest 缺少 assertion_schema_version=1: {manifest}"

    fixture = _load_fixture()
    all_cases = [
        ("locked_30", c) for c in fixture["locked_30_challenges"]
    ] + [
        ("extended_30", c) for c in fixture["extended_regression_30"]
    ]

    for group_name, case in all_cases:
        text = case["text"]
        parsed = core.parse_clinical_text(text, False)
        assert parsed.get("assertion_schema_version") == 1, f"[{group_name}] 缺少 assertion_schema_version=1: {text}"
        assertions = parsed.get("assertions")
        assert isinstance(assertions, list), f"[{group_name}] 缺少 assertions 列表: {text}"

        # 校验每条断言字段枚举值与字节偏移合法性，禁止用 HEALTHY 表示未知
        raw_bytes = text.encode("utf-8")
        for a in assertions:
            assert a.get("subject") in VALID_SUBJECTS, f"非法 subject: {a}"
            assert a.get("polarity") in VALID_POLARITIES, f"非法 polarity: {a}"
            assert a.get("temporality") in VALID_TEMPORALITIES, f"非法 temporality: {a}"
            assert a.get("intent") in VALID_INTENTS, f"非法 intent: {a}"
            if a.get("condition") == "HEALTHY":
                assert a.get("intent") == "EXPLICIT_HEALTHY", f"禁止用 HEALTHY 表示未知或局部否定: {text} -> {a}"
            sb, eb = a.get("start_byte"), a.get("end_byte")
            assert isinstance(sb, int) and isinstance(eb, int) and 0 <= sb <= eb <= len(raw_bytes), f"越界偏移: {a}"
            raw_bytes[sb:eb].decode("utf-8")

        # 应出现断言
        for req in case.get("required_assertions") or []:
            assert _match_required_assertion(assertions, req, text), (
                f"[{group_name}:{case.get('id', case.get('idx'))}] {text!r}\n"
                f"缺少预期断言: {req}\n实际 assertions: {assertions}"
            )

        # 不得出现噪声牙位
        fdi_codes = parsed.get("fdi_codes") or []
        for forb in case.get("forbidden_fdi") or []:
            assert forb not in fdi_codes, f"[{group_name}] 噪声误标牙位 {forb}: {text} -> {fdi_codes}"

        # 现症投影严格等于预期，且绝不包含禁止牙位
        got_active = _active_patient_findings_from_assertions(assertions)
        if "expected_active_findings" in case:
            assert got_active == case["expected_active_findings"], (
                f"[{group_name}:{case.get('id', case.get('idx'))}] {text!r}\n"
                f"预期 active={case['expected_active_findings']}，实际={got_active}\nassertions={assertions}"
            )
        for forb in case.get("forbidden_active_fdi") or []:
            assert forb not in got_active, f"[{group_name}] 禁止牙位 {forb} 成为现症: {text} -> {got_active}"

        # 计划牙位核对
        if "expected_plans" in case:
            got_plans = sorted(
                {
                    a["fdi_code"]
                    for a in assertions
                    if a.get("fdi_code")
                    and a.get("subject") == "PATIENT"
                    and a.get("polarity") == "AFFIRMED"
                    and a.get("temporality") == "PLANNED"
                }
            )
            assert got_plans == sorted(case["expected_plans"]), (
                f"[{group_name}] {text!r} 计划集合不符: expected={sorted(case['expected_plans'])} got={got_plans}"
            )

        # 明确健康牙位核对（局部否定绝不进入）
        if "expected_explicit_healthy_fdi" in case:
            got_healthy = sorted(
                {
                    a["fdi_code"]
                    for a in assertions
                    if a.get("fdi_code")
                    and a.get("subject") == "PATIENT"
                    and a.get("polarity") == "AFFIRMED"
                    and a.get("intent") == "EXPLICIT_HEALTHY"
                }
            )
            assert got_healthy == sorted(case["expected_explicit_healthy_fdi"]), (
                f"[{group_name}] {text!r} explicit_healthy 不符: expected={sorted(case['expected_explicit_healthy_fdi'])} got={got_healthy}"
            )

        # 同牙冲突保留冲突原因
        for cf in case.get("expect_conflict_fdi") or []:
            assert any(a.get("fdi_code") == cf and a.get("conflict_reason") for a in assertions), (
                f"[{group_name}] {text!r} 牙位 {cf} 冲突未保留 conflict_reason: {assertions}"
            )


@pytest.mark.rust_parity
def test_guard_does_not_autofill_healthy_on_negated_or_planned_text():
    """任务 1.2：dental-guard 面对否定、计划、家属或咨询文本不得自动补成 HEALTHY 或误判为缺牙。"""
    core = get_dental_core(require_rust=True)
    existing = json.dumps(
        [
            {
                "event_id": "ev-36-fill",
                "patient_uuid": "p-guard-1",
                "fdi_code": "36",
                "condition": "FILLING",
                "event_type": "PROCEDURE",
                "standard_code": "PROC_FILLING",
                "raw_description": "36号牙已充填",
                "encounter_date": "2026-01-10",
                "content_hash": "h-fill",
                "verification_status": "VERIFIED",
                "confidence_score": 0.95,
            }
        ],
        ensure_ascii=False,
    )

    for text in ("36号牙尚未拔除", "我妈妈36号牙缺失", "36号牙只咨询种植费用", "36号牙未见龋坏"):
        incoming = json.dumps(
            {
                "patient_uuid": "p-guard-1",
                "fdi_code": "36",
                "event_type": "PATIENT_REPORTED",
                "raw_description": text,
                "encounter_date": "2026-06-10",
                "content_hash": f"h-{hash(text)}",
                "speaker_role": "PATIENT",
                "verification_status": "PENDING_REVIEW",
                "confidence_score": 0.55,
            },
            ensure_ascii=False,
        )
        res = core.judge_bitemporal_conflict(incoming, existing)
        assert res["incoming_condition"] is None, f"非肯定现症不应推断具体状态或自动补 HEALTHY: {text} -> {res}"
        assert res["decision"] != "EVOLVE_SUPERSEDE", f"非肯定现症不得演进覆盖已有充填: {text} -> {res}"

    # 计划句必须落入 PLAN_ONLY_NO_MUTATE，不得识别为 MISSING
    plan_incoming = json.dumps(
        {
            "patient_uuid": "p-guard-1",
            "fdi_code": "48",
            "event_type": "EXAM",
            "raw_description": "下周再拔除48号牙",
            "encounter_date": "2026-06-10",
            "content_hash": "h-plan-48",
            "speaker_role": "DOCTOR",
            "verification_status": "VERIFIED",
            "confidence_score": 0.9,
        },
        ensure_ascii=False,
    )
    res_plan = core.judge_bitemporal_conflict(plan_incoming, existing)
    assert res_plan["decision"] == "PLAN_ONLY_NO_MUTATE", res_plan
    assert res_plan["incoming_condition"] is None, res_plan
