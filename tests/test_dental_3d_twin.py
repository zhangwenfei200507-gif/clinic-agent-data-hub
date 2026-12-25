"""3D 32 颗 FDI 牙位数字孪生核心规则、真实缺牙演进、防冲突阻塞及患者零泄露脱敏单元测试。"""

from __future__ import annotations

from dental_hub.mcp_server.dental_twin import (
    FDI_TEETH_CATALOG,
    build_patient_dental_twin,
    build_patient_facing_dental_twin,
    infer_condition_from_clinical_event,
    normalize_teeth_override_list,
)


def test_fdi_catalog_has_exact_32_permanent_teeth() -> None:
    assert len(FDI_TEETH_CATALOG) == 32
    fdis = {m.fdi for m in FDI_TEETH_CATALOG}
    assert {"11", "16", "18", "21", "26", "28", "31", "36", "38", "41", "46", "48"} <= fdis


def test_infer_condition_handles_missing_vs_planned_extraction_and_treatments() -> None:
    assert infer_condition_from_clinical_event(raw_description="左下36号牙已拔除完成，牙槽窝愈合良好") == "MISSING"
    assert infer_condition_from_clinical_event(raw_description="左下36号牙已拔除缺牙，想咨询瑞士种植体价格与预约面诊") == "MISSING"
    assert infer_condition_from_clinical_event(raw_description="患者咨询想拔48阻生智齿，暂缓拔除") == "IMPACTED"
    assert infer_condition_from_clinical_event(raw_description="右上16号牙完成瑞士士卓曼种植体植入") == "IMPLANT"
    assert infer_condition_from_clinical_event(raw_description="左上26号牙根管治疗完成") == "ROOT_CANAL"
    assert infer_condition_from_clinical_event(raw_description="右下46号牙树脂补牙充填") == "FILLING"
    assert infer_condition_from_clinical_event(raw_description="右上14号牙全瓷冠修复完成") == "CROWN"


def test_normalize_teeth_override_list_drops_invalid_and_keeps_missing_and_notes() -> None:
    out = normalize_teeth_override_list(
        [
            {"fdi": "36", "condition": "MISSING", "note": "实拍真缺牙", "patient_note": "36号牙缺失"},
            {"fdi": "99", "condition": "MISSING", "note": "非法牙位应丢弃"},
            {"fdi": "11", "condition": "HEALTHY", "note": ""},
            {"fdi": "16", "condition": "IMPLANT", "note": "士卓曼种植体"},
        ]
    )
    assert [x["fdi"] for x in out] == ["16", "36"]
    assert out[1]["condition"] == "MISSING"


class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)


class _FakeConn:
    """无数据库依赖的内存替身：验证融合逻辑、真缺牙冲突隔离保留、以及患者严格脱敏零泄露。"""

    def __init__(self, *, snapshots, events):
        self._snapshots = snapshots
        self._events = events

    def execute(self, sql: str, params=None):
        q = " ".join(sql.split()).lower()
        if "to_regclass" in q:
            return _FakeResult([{"reg": "ok"}])
        if "from patient_master_index" in q:
            return _FakeResult(
                [
                    {
                        "patient_uuid": "11111111-1111-1111-1111-111111111111",
                        "tenant_id": "LOCAL_TEST_TENANT",
                        "primary_branch_id": "BRANCH_DEMO_01",
                        "gender": "FEMALE",
                        "age_group": "40-44",
                        "age_months": None,
                        "allergies": [{"substance": "青霉素"}],
                        "systemic_conditions": [],
                        "clinical_alerts": [{"alert": "服用华法林抗凝"}],
                        "l1_profile_summary": "测试患者画像",
                        "lifecycle_stage": "ACTIVE_PATIENT",
                    }
                ]
            )
        if "from patient_dental_3d_snapshots" in q:
            if "released_to_patient" in q:
                released = [s for s in self._snapshots if s["status"] == "RELEASED_TO_PATIENT"]
                return _FakeResult(released)
            return _FakeResult(self._snapshots)
        if "from clinical_anatomical_events" in q:
            return _FakeResult(self._events)
        if "from clinic_image_assets" in q:
            return _FakeResult([])
        return _FakeResult([])


def test_real_missing_tooth_with_conflict_isolation_and_zero_leak_patient_view() -> None:
    snap = {
        "snapshot_id": "22222222-2222-2222-2222-222222222222",
        "tenant_id": "LOCAL_TEST_TENANT",
        "branch_id": "BRANCH_DEMO_01",
        "patient_uuid": "11111111-1111-1111-1111-111111111111",
        "source_encounter_id": None,
        "source_order_id": None,
        "source_asset_ids": [],
        "scan_modality": "INTRAORAL_3D",
        "teeth_state": [
            {"fdi": "36", "condition": "MISSING", "note": "口扫确认36真实缺牙", "patient_note": "左下大牙已缺失，建议复诊评估修复"},
            {"fdi": "16", "condition": "IMPLANT", "note": "右上16种植体在位", "patient_note": "右上种植牙状态良好"},
        ],
        "summary_note": "影像室全口3D扫描",
        "captured_by_staff_id": "IMG-0001",
        "captured_by_name": "测试影像师",
        "captured_by_role": "IMAGING",
        "status": "RELEASED_TO_PATIENT",
        "doctor_review_note": "内部复核：确认与36冲突记录隔离一致",
        "patient_friendly_summary": "医生已为您核对全口3D牙位，点击缺牙位置可看建议。",
        "reviewed_by_staff_id": "DOC-0016",
        "reviewed_by_name": "张医生",
        "reviewed_at": "2026-12-15T12:00:00+00:00",
        "released_at": "2026-12-15T12:05:00+00:00",
        "created_at": "2026-12-15T11:50:00+00:00",
        "updated_at": "2026-12-15T12:05:00+00:00",
    }
    events = [
        {
            "event_id": "ev-1",
            "branch_id": "BRANCH_DEMO_01",
            "encounter_date": "2025-11-14",
            "anatomical_site": "36",
            "event_type": "PROCEDURE",
            "standard_code": "PROC_EXTRACTION",
            "raw_description": "左下36号牙残根拔除完成",
            "verification_status": "VERIFIED",
            "confidence_score": 0.98,
            "attending_doctor_id": "DOC-0016",
            "verified_by_billing": True,
            "created_at": "2025-11-14T10:00:00+00:00",
        },
        {
            "event_id": "ev-2",
            "branch_id": "BRANCH_DEMO_01",
            "encounter_date": "2026-12-10",
            "anatomical_site": "36",
            "event_type": "PROCEDURE",
            "standard_code": "PROC_FILLING",
            "raw_description": "患者称昨日36号牙做了树脂补牙",
            "verification_status": "CONFLICT_PENDING",
            "confidence_score": 0.55,
            "attending_doctor_id": None,
            "verified_by_billing": False,
            "created_at": "2026-12-10T10:00:00+00:00",
        },
    ]

    # 新的局部模拟快照不能替换既有口扫，也不能为其他牙位新增临床事实。
    simulation = dict(snap, status="CAPTURED", captured_by_staff_id="IMAGING_AI_AGENT",
                      teeth_state=[{"fdi":"36","condition":"CARIES"},{"fdi":"37","condition":"MISSING"}])
    comparison = build_patient_dental_twin(
        _FakeConn(snapshots=[simulation, snap], events=events),
        tenant_id=snap["tenant_id"], branch_id=snap["branch_id"],
        patient_uuid=snap["patient_uuid"], viewer_role="DOCTOR")
    compared = {t["fdi"]:t for t in comparison["teeth"]}
    assert compared["36"]["condition"] == "MISSING"
    assert compared["16"]["condition"] == "IMPLANT"
    assert compared["37"]["verified_source"] == "NONE"

    conn = _FakeConn(snapshots=[snap], events=events)
    hub_view = build_patient_dental_twin(
        conn,
        tenant_id="LOCAL_TEST_TENANT",
        branch_id="BRANCH_DEMO_01",
        patient_uuid="11111111-1111-1111-1111-111111111111",
        viewer_role="DOCTOR",
    )
    assert len(hub_view["teeth"]) == 32
    t36 = next(t for t in hub_view["teeth"] if t["fdi"] == "36")
    # 关键验证：影像室上传的 36 真实缺牙照常保存展示，同时冲突记录以红环叠加绝不覆盖真缺牙事实！
    assert t36["condition"] == "MISSING"
    assert t36["is_missing"] is True
    assert t36["has_conflict"] is True
    assert hub_view["stats"]["missing"] == 1
    assert hub_view["stats"]["conflict"] == 1

    # 关键验证：患者端严格脱敏视图绝不泄露内部冲突日志、置信度或医生内部复核意见
    patient_view = build_patient_facing_dental_twin(
        conn,
        tenant_id="LOCAL_TEST_TENANT",
        patient_uuid="11111111-1111-1111-1111-111111111111",
    )
    assert patient_view["released"] is True
    p36 = next(t for t in patient_view["teeth"] if t["fdi"] == "36")
    assert p36["condition"] == "MISSING"
    assert p36["is_missing"] is True
    assert p36["has_conflict"] is False
    assert "timeline" not in p36
    assert "conflict_records" not in p36
    assert "doctor_review_note" not in patient_view


def test_reconstruct_3d_teeth_from_xray_cleaning_respects_patient_description_and_ignores_normal_neighbors():
    from dental_hub.mcp_server.dental_twin import reconstruct_3d_teeth_from_xray_cleaning

    events = [
        {
            "event_id": "22222222-2222-2222-2222-222222222221",
            "branch_id": "BRANCH_DEMO_01",
            "encounter_date": "2026-12-16",
            "anatomical_site": "36",
            "event_type": "PATIENT_REPORTED",
            "standard_code": None,
            "raw_description": "左下36号牙已拔除缺牙，右下48智齿阻生肿痛，左上26号牙冷热敏感蛀牙",
            "verification_status": "PENDING_REVIEW",
            "confidence_score": 0.60,
            "attending_doctor_id": None,
            "verified_by_billing": False,
            "created_at": "2026-12-16T09:00:00+00:00",
        }
    ]
    conn = _FakeConn(snapshots=[], events=events)
    out = reconstruct_3d_teeth_from_xray_cleaning(
        conn,
        tenant_id="LOCAL_TEST_TENANT",
        branch_id="BRANCH_DEMO_01",
        patient_uuid="11111111-1111-1111-1111-111111111111",
        modality="PANORAMIC",
        region="全口上下颌（重点36缺牙、48阻生、26龋坏）",
        clinical_question="评估36缺牙区骨量及48阻生位置，邻牙35、37位置正常无明显倾斜，叩(-)。",
        xray_description="全景片可见36缺失、48近中阻生、26合面龋坏",
        clinical_notes="口内36缺失，邻牙35、37无明显倾斜，对颌26龋坏。",
    )
    by_fdi = {item["fdi"]: item["condition"] for item in out["teeth_state"]}
    assert by_fdi["36"] == "MISSING"
    assert by_fdi["48"] == "IMPACTED"
    assert by_fdi["26"] == "CARIES"
    # 健康邻牙 35、37 绝不能被误标为异常
    assert "35" not in by_fdi
    assert "37" not in by_fdi


def test_imaging_ai_agent_renders_valid_xray_png():
    from clinic_bff.encounters.imaging_agent import render_synthetic_dental_xray_png
    from clinic_bff.imaging_media import prepare_image

    png, desc = render_synthetic_dental_xray_png(
        modality="PANORAMIC",
        region="全口上下颌（重点36缺牙、48阻生、26龋坏）",
        clinical_question="评估36缺牙区骨量与48阻生智齿",
        findings={
            "36": {"fdi": "36", "condition": "MISSING", "note": "36缺失"},
            "48": {"fdi": "48", "condition": "IMPACTED", "note": "48阻生"},
            "26": {"fdi": "26", "condition": "CARIES", "note": "26龋坏"},
        },
        patient_name="测试患者",
        order_id="00000000-0000-0000-0000-000000000001",
    )
    media = prepare_image(png, "image/png")
    assert (media.width, media.height) == (2560, 1160)
    assert "模拟" in desc and "测试患者" not in desc
    assert "36号牙" in desc
    assert "48号牙" in desc
    assert "26号牙" in desc


def test_fdi_extraction_ignores_timestamps_colloquial_overlaps_and_respects_doctor_override():
    from dental_hub.mcp_server.dental_twin import (
        extract_teeth_findings_from_text,
        reconstruct_3d_teeth_from_xray_cleaning,
    )

    noisy_text = (
        "患者已完成线上预约：种植一期 · 陆建军 · 2026-12-17 13:30。"
        "左下36号牙已拔除缺牙，右下48号智齿阻生肿痛，左上26号牙冷热敏感蛀牙，预约29岁检查。"
    )
    items = extract_teeth_findings_from_text(noisy_text)
    by_fdi = {item["fdi"]: item["condition"] for item in items}
    assert by_fdi == {"26": "CARIES", "36": "MISSING", "48": "IMPACTED"}

    # 模拟患者口语误猜 47 蛀牙，但医生病历明确排除 47 完好无龋坏
    events = [
        {
            "event_id": "33333333-3333-3333-3333-333333333331",
            "branch_id": "BRANCH_DEMO_01",
            "encounter_date": "2026-12-16",
            "anatomical_site": "47",
            "event_type": "PATIENT_REPORTED",
            "standard_code": None,
            "raw_description": "患者口语自述感觉右下47号牙好像蛀了个洞，左下36缺牙",
            "verification_status": "PENDING_REVIEW",
            "confidence_score": 0.60,
            "attending_doctor_id": None,
            "verified_by_billing": False,
            "created_at": "2026-12-16T09:00:00+00:00",
        }
    ]
    conn = _FakeConn(snapshots=[], events=events)
    out = reconstruct_3d_teeth_from_xray_cleaning(
        conn,
        tenant_id="LOCAL_TEST_TENANT",
        branch_id="BRANCH_DEMO_01",
        patient_uuid="11111111-1111-1111-1111-111111111111",
        modality="PANORAMIC",
        region="全口上下颌（重点36缺牙、48阻生、26龋坏）",
        clinical_question="重点评估36缺牙区骨量、48近中阻生智齿及26龋坏深度",
        xray_description="全景片可见36缺失、48近中阻生、26合面龋坏",
        clinical_notes="专科检查：36牙位缺失；48近中低位阻生伴冠周炎；26合面深龋；47牙体完好无龋坏，排除47蛀牙。",
    )
    recon = {item["fdi"]: item["condition"] for item in out["teeth_state"]}
    assert recon == {"26": "CARIES", "36": "MISSING", "48": "IMPACTED"}
    assert "47" in out["cleared_healthy_fdi"]


def test_task2_six_readonly_dental_twin_extractors_and_no_fake_xray_prefix() -> None:
    """任务 2：验证 6 条只读对照，局部否定不推整牙健康、不清除充填、移除通用函数预置的 X 光片清洗确认前缀。"""
    from dental_hub.mcp_server.dental_twin import (
        extract_explicitly_healthy_fdi,
        extract_teeth_findings_from_text,
    )

    assert extract_teeth_findings_from_text("计划48拔除") == []
    assert extract_explicitly_healthy_fdi("计划48拔除") == set()

    assert extract_teeth_findings_from_text("36号牙尚未拔除") == []
    assert extract_explicitly_healthy_fdi("36号牙尚未拔除") == set()

    assert extract_teeth_findings_from_text("36号牙未见龋坏") == []
    assert extract_explicitly_healthy_fdi("36号牙未见龋坏") == set()

    mixed = extract_teeth_findings_from_text("36号牙未见龋坏，36号牙已充填")
    assert [(x["fdi"], x["condition"]) for x in mixed] == [("36", "FILLING")]
    assert "二维 X 光片清洗确认" not in (mixed[0].get("note") or "")
    assert extract_explicitly_healthy_fdi("36号牙未见龋坏，36号牙已充填") == set()

    assert extract_teeth_findings_from_text("36号牙只咨询种植费用") == []
    assert extract_explicitly_healthy_fdi("36号牙只咨询种植费用") == set()

    pos = extract_teeth_findings_from_text("36号牙缺牙")
    assert [(x["fdi"], x["condition"]) for x in pos] == [("36", "MISSING")]
    assert "二维 X 光片清洗确认" not in (pos[0].get("note") or "")
    assert extract_explicitly_healthy_fdi("36号牙缺牙") == set()

    # 仅整牙明确健康表述进入 explicit_healthy_fdi
    assert extract_explicitly_healthy_fdi("47号牙完好健康") == {"47"}


