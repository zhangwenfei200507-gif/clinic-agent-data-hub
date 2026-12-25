"""任务 2：真实隔离库写入、血缘区间（>300 字 + Emoji）、4 组既有快照保护与双端权限回读闭环测试。"""

from __future__ import annotations

import os
from uuid import UUID, uuid4

import pytest

from dental_hub.config import get_settings
from dental_hub.db import tenant_connection
from dental_hub.mcp_server.dental_twin import build_patient_dental_twin, build_patient_facing_dental_twin
from dental_hub.mcp_server.dental_twin_api import (
    CleanDoctorExamRequest,
    CleanXrayTo3DRequest,
    CreateDentalSnapshotRequest,
    ReleaseDentalSnapshotRequest,
    ToothAnnotationInput,
    execute_clean_doctor_exam,
    execute_clean_xray_to_3d,
    execute_create_dental_snapshot,
    execute_release_dental_snapshot,
)
from dental_hub.mcp_server.schemas import OperatorContext
from dental_hub.pipelines.evidence import evidence_spans


@pytest.mark.integration
@pytest.mark.parametrize(("sentence", "expected"), [
    ("我舅舅的36号牙缺失", {}),
    ("36号牙未行根管治疗", {}),
    ("专科检查：36号牙未缺失", {}),
    ("36号牙未患龋齿", {}),
    ("36号牙已完成检查拟拔除", {}),
    ("36号牙根管治疗完成", {"36": "ROOT_CANAL"}),
    ("36号牙已做根管治疗", {"36": "ROOT_CANAL"}),
    ("36号牙充填完成", {"36": "FILLING"}),
    ("患者自述，36号牙缺失", {}),
    ("患者自述36号牙缺失，37号牙龋坏", {}),
    ("主诉：36号牙疼痛。检查：36号牙已充填", {"36": "FILLING"}),
    ("36号牙未曾拔除", {}),
    ("下次就诊拔除48号牙", {}),
    ("如果拔除48号牙会怎样？", {}),
    ("36号牙无龋坏但已充填", {"36": "FILLING"}),
    ("36号牙已充填，48号牙尚未拔除", {"36": "FILLING"}),
    ("36号牙未见龋坏，37号牙龋坏", {"37": "CARIES"}),
    ("36号牙尚未拔除", {}),
    ("计划48拔除", {}),
    ("36号牙缺牙", {"36": "MISSING"}),
    ("姑姑36号牙缺失，我自己37号牙已充填", {"37": "FILLING"}),
    ("若拔除48号牙，费用多少", {}),
    ("36号牙已充填但没有根管治疗", {"36": "FILLING"}),
    ("36号牙有龋坏吗？", {}),
    ("36号牙未做充填但37号牙已充填", {"37": "FILLING"}),
    ("建议下次复诊时拔除48号牙", {}),
    ("下周不拔48号牙", {}),
    ("主诉：36号牙缺失", {}),
    ("主诉：36号牙健康。专科检查：36号牙龋坏", {"36": "CARIES"}),
    ("家族史：36号牙缺失。专科检查：36号牙已充填", {"36": "FILLING"}),
    ("家族史：父系亲属36号牙已拔除", {}),
    ("专科检查：36号牙拔除", {}),
    ("36号牙根管治疗", {}),
    ("主诉：36号牙缺失。专科检查：37号牙龋坏", {"37": "CARIES"}),
    ("36号牙已拔除", {"36": "MISSING"}),
    ("36号牙已经拔除", {"36": "MISSING"}),
    ("36号牙已经充填", {"36": "FILLING"}),
    ("检查：36号牙已经做过根管治疗", {"36": "ROOT_CANAL"}),
    ("36号牙已经完成检查拟拔除", {}),
    ("36号牙已经不需要拔除了", {}),
    ("36号牙已经拔除了吗？", {}),
    ("想了解36号牙根管治疗", {}),
    ("36号牙已经充填，37号牙尚未拔除", {"36": "FILLING"}),
    ("36号牙已完成根管治疗", {"36": "ROOT_CANAL"}),
])
def test_signed_note_verified_projection(sentence, expected):
    """同一份签署病历的入库诊断与医生回读必须同时正确。"""
    assert os.environ["DENTAL_ISOLATED_DB"].startswith("auditqa_")
    cfg = get_settings()
    tenant, branch = cfg.default_tenant_id, cfg.default_branch_id
    with tenant_connection(tenant) as conn:
        with conn.transaction():
            pid = _create_isolated_patient(conn, tenant, branch)
    req = CleanDoctorExamRequest(source_encounter_id=uuid4(), event_kind="SIGNED_NOTE",
                                 clinical_text=sentence, doctor_id="DOC-0016")
    execute_clean_doctor_exam(_make_doctor_ctx(), pid, req)
    with tenant_connection(tenant) as conn:
        evs = conn.execute(
            """SELECT e.anatomical_site, e.standard_code, e.verification_status,
                      l.evidence_quote, l.char_start, l.char_end
               FROM clinical_anatomical_events e
               LEFT JOIN data_lineage_links l ON l.target_record_id=e.event_id
               WHERE e.tenant_id=%s AND e.patient_uuid=%s AND e.event_type='DIAGNOSIS'""",
            (tenant, str(pid)),
        ).fetchall()
        twin = build_patient_dental_twin(conn, tenant_id=tenant, branch_id=branch,
                                         patient_uuid=str(pid), viewer_role="DOCTOR")
    actual = sorted((e["anatomical_site"], e["standard_code"], e["verification_status"]) for e in evs)
    assert actual == sorted((k, "DX_" + v, "VERIFIED") for k, v in expected.items()), sentence
    for ev in evs:
        assert ev["evidence_quote"] and sentence[ev["char_start"]:ev["char_end"]] == ev["evidence_quote"], sentence
    assert {k: v for k, v in _teeth_map(twin).items() if v != "HEALTHY"} == expected, sentence


def _make_doctor_ctx() -> OperatorContext:
    cfg = get_settings()
    return OperatorContext(
        tenant_id=cfg.default_tenant_id,
        branch_id=cfg.default_branch_id,
        operator_id="DOC-0016",
        operator_role="DOCTOR",
        agent_id="TASK2_ROUNDTRIP_QA",
        trace_id=str(uuid4()),
        transport="internal_mcp",
    )


def _create_isolated_patient(conn, tenant_id: str, branch_id: str) -> UUID:
    pid = uuid4()
    ext_hash = f"qa_t2_{pid.hex}"
    conn.execute(
        """
        INSERT INTO patient_master_index (
            patient_uuid, tenant_id, primary_branch_id, external_id_hash, gender, age_group,
            allergies, systemic_conditions, clinical_alerts, l1_profile_summary,
            lifecycle_stage, is_synthetic
        ) VALUES (
            %s, %s, %s, %s, 'FEMALE', '30-34',
            '[]'::jsonb, '[]'::jsonb, '[]'::jsonb, '任务2隔离写入测试档案',
            'ACTIVE_PATIENT', TRUE
        )
        """,
        (str(pid), tenant_id, branch_id, ext_hash),
    )
    return pid


def _teeth_map(twin: dict) -> dict[str, str]:
    return {t["fdi"]: t["condition"] for t in twin["teeth"]}


@pytest.mark.integration
def test_four_confirmed_snapshots_protected_against_opposing_self_report_and_negation():
    """任务 2：构造 4 组既有快照（临床/影像 × 充填/健康），走真实隔离写入，核对 32 颗牙零篡改与双端回读。"""
    assert os.getenv("DENTAL_ISOLATED_DB", "").startswith("auditqa_"), "必须在隔离库执行真实写入"
    cfg = get_settings()
    ctx = _make_doctor_ctx()

    for source_kind in ("CLINICAL_VERIFIED", "IMAGING_SCAN"):
        for base_cond in ("FILLING", "HEALTHY"):
            with tenant_connection(cfg.default_tenant_id) as conn:
                with conn.transaction():
                    pid = _create_isolated_patient(conn, cfg.default_tenant_id, cfg.default_branch_id)

            # 建立既有已确认快照（含全口 32 颗牙基线）
            teeth_override = [ToothAnnotationInput(fdi="36", condition=base_cond, note=f"基线-{source_kind}-{base_cond}")] if base_cond != "HEALTHY" else []
            created = execute_create_dental_snapshot(
                ctx,
                pid,
                CreateDentalSnapshotRequest(
                    scan_modality="CLINICAL_CHART" if source_kind == "CLINICAL_VERIFIED" else "INTRAORAL_3D",
                    teeth_state=teeth_override,
                    summary_note=f"既有确认快照 {source_kind} {base_cond}",
                ),
            )
            snap_id = UUID(created["snapshot"]["snapshot_id"])
            execute_release_dental_snapshot(
                ctx,
                pid,
                snap_id,
                ReleaseDentalSnapshotRequest(
                    teeth_state=teeth_override,
                    doctor_review_note="基线复核",
                    patient_friendly_summary="基线已发布",
                ),
            )

            with tenant_connection(cfg.default_tenant_id) as conn:
                before_doctor = _teeth_map(
                    build_patient_dental_twin(conn, tenant_id=cfg.default_tenant_id, branch_id=cfg.default_branch_id, patient_uuid=str(pid), viewer_role="DOCTOR")
                )
                before_patient = _teeth_map(
                    build_patient_facing_dental_twin(conn, tenant_id=cfg.default_tenant_id, patient_uuid=str(pid), branch_id=cfg.default_branch_id)
                )
            assert before_doctor == before_patient
            assert before_doctor["36"] == base_cond

            # 输入相反自述与局部否定（“36号牙尚未拔除，36号牙未见龋坏，我妈妈36号牙缺失”）走 clean_clinical_exam
            enc_id = uuid4()
            execute_clean_doctor_exam(
                ctx,
                pid,
                CleanDoctorExamRequest(
                    source_encounter_id=enc_id,
                    event_kind="SIGNED_NOTE",
                    clinical_text="36号牙尚未拔除，36号牙未见龋坏，我妈妈36号牙缺失，36号牙只咨询种植费用。",
                    doctor_id="DOC-0016",
                ),
            )
            # 再走 clean_dental_twin_from_xray（模拟投影继承已确认，不得以自由文本覆盖）
            execute_clean_xray_to_3d(
                ctx,
                pid,
                CleanXrayTo3DRequest(
                    asset_id=uuid4(),
                    source_encounter_id=enc_id,
                    source_order_id=uuid4(),
                    modality="PANORAMIC",
                    region="全口上下颌",
                    clinical_question="复查 36号牙尚未拔除，未见龋坏",
                    xray_description="二维模拟影像：继承已核验状态",
                    clinical_notes="36号牙尚未拔除，未见龋坏",
                    simulation_teeth=[ToothAnnotationInput(fdi="36", condition=base_cond)] if base_cond != "HEALTHY" else [],
                    captured_by_staff_id="IMAGING_AI_AGENT",
                    ordered_by_doctor_id="DOC-0016",
                ),
            )

            with tenant_connection(cfg.default_tenant_id) as conn:
                dx_rows = conn.execute(
                    """
                    SELECT event_type, anatomical_site, standard_code
                    FROM clinical_anatomical_events
                    WHERE tenant_id = %s AND patient_uuid = %s AND event_type = 'DIAGNOSIS'
                    """,
                    (cfg.default_tenant_id, str(pid)),
                ).fetchall()
                assert len(dx_rows) == 0, f"{source_kind}/{base_cond} 否定/家属/咨询不应生成肯定 DX 事件: {dx_rows}"

                after_doctor = _teeth_map(
                    build_patient_dental_twin(conn, tenant_id=cfg.default_tenant_id, branch_id=cfg.default_branch_id, patient_uuid=str(pid), viewer_role="DOCTOR")
                )
                after_patient_view = build_patient_facing_dental_twin(
                    conn, tenant_id=cfg.default_tenant_id, patient_uuid=str(pid), branch_id=cfg.default_branch_id
                )
                after_patient = _teeth_map(after_patient_view)

            # 比较全部 32 颗牙位差异
            assert after_doctor == before_doctor, f"{source_kind}/{base_cond} 医生回读 32 颗牙被改写"
            assert after_patient == before_patient, f"{source_kind}/{base_cond} 患者回读 32 颗牙被改写"
            assert "doctor_review_note" not in after_patient_view
            assert all("conflict_records" not in t and "timeline" not in t for t in after_patient_view["teeth"])


@pytest.mark.integration
def test_plan_empty_items_and_mixed_exam_and_replay_idempotency():
    """任务 2：验证医生签署“计划48拔除”、空项目讨论计划、同牙局部否定+充填、以及同一请求重放零重复血缘。"""
    assert os.getenv("DENTAL_ISOLATED_DB", "").startswith("auditqa_")
    cfg = get_settings()
    ctx = _make_doctor_ctx()

    with tenant_connection(cfg.default_tenant_id) as conn:
        with conn.transaction():
            pid = _create_isolated_patient(conn, cfg.default_tenant_id, cfg.default_branch_id)

    # 1. 空项目但含 discussion 的 TREATMENT_PLAN：必须留作 TREATMENT_PLAN，严禁转诊断
    enc_plan = uuid4()
    plan_req = CleanDoctorExamRequest(
        source_encounter_id=enc_plan,
        event_kind="TREATMENT_PLAN",
        clinical_text="方案说明：计划48拔除，下周复诊评估。",
        doctor_id="DOC-0016",
        plan_items=[],
    )
    execute_clean_doctor_exam(ctx, pid, plan_req)

    # 2. 签署仅含计划句的病历：不得产生 48 MISSING 诊断
    enc_note_plan = uuid4()
    execute_clean_doctor_exam(
        ctx,
        pid,
        CleanDoctorExamRequest(
            source_encounter_id=enc_note_plan,
            event_kind="SIGNED_NOTE",
            clinical_text="计划48拔除，36号牙尚未拔除。",
            doctor_id="DOC-0016",
        ),
    )

    # 3. 医生完成独立检查“36号牙未见龋坏，36号牙已充填”并重放一次
    enc_exam = uuid4()
    exam_req = CleanDoctorExamRequest(
        source_encounter_id=enc_exam,
        event_kind="SIGNED_NOTE",
        clinical_text="专科检查：36号牙未见龋坏，36号牙已充填。",
        doctor_id="DOC-0016",
    )
    res1 = execute_clean_doctor_exam(ctx, pid, exam_req)
    res2 = execute_clean_doctor_exam(ctx, pid, exam_req)
    assert res1["raw_id"] == res2["raw_id"]
    assert res1["cleaned_event_ids"] == res2["cleaned_event_ids"]

    with tenant_connection(cfg.default_tenant_id) as conn:
        evs = conn.execute(
            """
            SELECT event_id, anatomical_site, event_type, standard_code, raw_description
            FROM clinical_anatomical_events
            WHERE tenant_id = %s AND patient_uuid = %s
            ORDER BY created_at
            """,
            (cfg.default_tenant_id, str(pid)),
        ).fetchall()

        dx_events = [e for e in evs if e["event_type"] == "DIAGNOSIS"]
        plan_events = [e for e in evs if e["event_type"] == "TREATMENT_PLAN"]
        # 48 绝不能变成 DIAGNOSIS / DX_MISSING
        assert not any(e["anatomical_site"] == "48" and e["event_type"] == "DIAGNOSIS" for e in evs), evs
        # 空项目讨论计划保留为 TREATMENT_PLAN
        assert len(plan_events) >= 1, f"空项目讨论计划未写入 TREATMENT_PLAN: {evs}"
        # 36 必须保留 DX_FILLING（绝不被局部否定“未见龋坏”跳过！）
        dx_36 = [e for e in dx_events if e["anatomical_site"] == "36"]
        assert len(dx_36) == 1 and dx_36[0]["standard_code"] == "DX_FILLING", f"36 充填被误删: {evs}"

        # 重放后同一目标事件 + raw_id 无重复等价血缘记录
        lin_rows = conn.execute(
            """
            SELECT target_record_id, raw_id, evidence_quote, char_start, char_end
            FROM data_lineage_links
            WHERE tenant_id = %s AND target_record_id = %s
            """,
            (cfg.default_tenant_id, str(dx_36[0]["event_id"])),
        ).fetchall()
        assert len(lin_rows) == 1, f"重放产生了重复等价血缘记录: {lin_rows}"

        # 后续聚合（build_patient_dental_twin）不得把仅含计划/否定的 EXAM 摘要再次扫成确诊
        twin = build_patient_dental_twin(
            conn, tenant_id=cfg.default_tenant_id, branch_id=cfg.default_branch_id, patient_uuid=str(pid), viewer_role="DOCTOR"
        )
        tmap = _teeth_map(twin)
        assert tmap["36"] == "FILLING", f"聚合后 36 应保持 FILLING: {tmap['36']}"
        assert tmap["48"] == "HEALTHY", f"计划48拔除被聚合误标为 {tmap['48']}"


@pytest.mark.integration
def test_second_tooth_evidence_after_300_chars():
    """任务 2：开头插入表情与超过 300 字填充，断言第二牙位血缘定位精准匹配，脱敏视图无原始身份信息。"""
    assert os.getenv("DENTAL_ISOLATED_DB", "").startswith("auditqa_")
    cfg = get_settings()
    ctx = _make_doctor_ctx()

    with tenant_connection(cfg.default_tenant_id) as conn:
        with conn.transaction():
            pid = _create_isolated_patient(conn, cfg.default_tenant_id, cfg.default_branch_id)

    filler = "常规口内粘膜及牙龈组织色泽正常，开口度及开口型未见异常，咬合关系基本稳定。" * 10
    assert len(filler) > 320
    clinical_text = (
        f"🦷😀患者张测试（联系13800138999）初诊检查：左上26号牙深龋。{filler}复查确认右下48号牙水平阻生。"
    )
    enc_id = uuid4()
    res = execute_clean_doctor_exam(
        ctx,
        pid,
        CleanDoctorExamRequest(
            source_encounter_id=enc_id,
            event_kind="SIGNED_NOTE",
            clinical_text=clinical_text,
            doctor_id="DOC-0016",
        ),
    )

    with tenant_connection(cfg.default_tenant_id) as conn:
        raw_row = conn.execute(
            "SELECT desensitized_payload FROM raw_ingestion_records WHERE raw_id = %s",
            (res["raw_id"],),
        ).fetchone()
        stored_text = str((raw_row["desensitized_payload"] or {}).get("raw_text") or "")
        # 脱敏视图不含原始手机号
        assert "13800138999" not in stored_text, "raw_ingestion_records 泄漏原始手机号"

        ev48 = conn.execute(
            """
            SELECT event_id, standard_code
            FROM clinical_anatomical_events
            WHERE tenant_id = %s AND patient_uuid = %s AND anatomical_site = '48' AND event_type = 'DIAGNOSIS'
            """,
            (cfg.default_tenant_id, str(pid)),
        ).fetchone()
        assert ev48 is not None and ev48["standard_code"] == "DX_IMPACTED"

        lin = conn.execute(
            """
            SELECT evidence_quote, char_start, char_end
            FROM data_lineage_links
            WHERE tenant_id = %s AND target_record_id = %s
            """,
            (cfg.default_tenant_id, str(ev48["event_id"])),
        ).fetchone()
        assert lin is not None
        cs, ce = int(lin["char_start"]), int(lin["char_end"])
        assert cs > 300, f"48 位于 300 字之后，但血缘起点仍为 {cs}（疑被硬编码 [:300] 起点 0）"
        assert stored_text[cs:ce] == lin["evidence_quote"], (
            f"血缘字符区间与存储原文不一致: slice={stored_text[cs:ce]!r} quote={lin['evidence_quote']!r}"
        )
        assert "48" in lin["evidence_quote"]

        # 使用证据层 UTF-16 高亮精准对齐 48 牙位
        u16_spans = evidence_spans(stored_text)
        raw_u16 = stored_text.encode("utf-16-le")
        matched_48 = [
            raw_u16[sp["start"] * 2 : sp["end"] * 2].decode("utf-16-le")
            for sp in u16_spans
            if sp["kind"] == "tooth" and "48" in raw_u16[sp["start"] * 2 : sp["end"] * 2].decode("utf-16-le")
        ]
        assert matched_48, f"UTF-16 高亮未命中 300 字后的 48 牙位: {u16_spans}"
