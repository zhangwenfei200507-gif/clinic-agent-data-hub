"""多智能体可观测性聚合与「双层渐进式」中文对话/执行链路透视引擎（100% 真实指标，零硬编码假耗时）。"""

from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Any

from dental_hub.db import admin_connection, tenant_connection
from dental_hub.edge_privacy.deidentifier import desensitize_free_text
from dental_hub.edge_privacy.vault import LocalIdentityVault
from dental_hub.knowledge.terminology import get_ontology_index
from dental_hub.mcp_server.auth_and_quota import get_auth_registry
from dental_hub.mcp_server.gateway import worker_model_ms
from dental_hub.mcp_server.mcp_protocol import MCP_PROTOCOL_VERSION

# 人类员工网页后台操作、离线模拟器与自动化测试脚本标识（严禁混入「接入 AI Agent」榜单）
NON_AI_AGENT_SQL_REGEX = (
    r"^(TEST_|LIFECYCLE_TEST_|OFFLINE_SCRIPT_|STEP[0-9]+_TEST_|STAFF_TEST_|"
    r"STAFF_CONSOLE:|HUB_WEB_CONSOLE|HTTP_OPS_CLIENT|HTTP_ADMIN_CLIENT|"
    r"HTTP_CLEANING_LAB|HTTP_MCP_CLIENT|SIM_DOCTOR_)"
)

TOOL_LABELS_ZH: dict[str, str] = {
    "get_patient_memory_bundle": "读取患者热记忆画像",
    "get_patient_clinical_timeline": "检索既往诊疗时间轴",
    "query_verified_pricing_and_inventory": "核验现行价目与库存",
    "search_grounded_medical_sop": "检索权威医学知识库",
    "query_schedule_and_validate_booking": "查询排班与预约校验",
    "create_appointment_draft": "提交诊所预约申请",
    "create_emr_draft": "生成临床病历草稿",
    "create_followup_draft": "生成术后随访消息",
    "register_new_patient_intake": "新患者首诊建档",
    "submit_interaction_feedback": "对话回流自动清洗",
    "verify_agent_response": "安全护栏发话前审查",
    "clean_dental_twin_from_xray": "X 光片自动清洗为 3D 牙位",
    "clean_clinical_exam": "门诊检查自动清洗归档",
    "save_dental_snapshot": "保存 3D 牙位快照",
    "release_dental_snapshot": "签发患者 3D 牙位档案",
    "review_action_draft": "审批业务操作草稿",
    "run_clinical_agent_turn": "临床与客服多轮智能体编排",
    "resolve_patient_delivery_identity": "受控边缘 Vault 姓名触达",
    "resource:patient_dental_twin": "读取 3D 牙位数字孪生资源",
    "resource:patient_memory": "读取患者脱敏记忆资源",
    "resource:patient_timeline": "读取患者临床时间轴资源",
    "resource:knowledge_sop": "读取权威诊疗指南正文",
    "resource:pricing_active": "读取门店现行生效价目表",
    "resource:patients_directory": "读取脱敏患者目录资源",
    "resource:gateway_health": "读取中台健康与 Rust 内核清单",
    "resource:dictionaries_summary": "读取黄金医学词典统计",
    "resource:knowledge_active_docs": "读取生效知识库统计",
    "patient_directory_lookup": "检索脱敏患者目录",
    "patient_detail_view": "读取患者档案详情",
    "imaging_generate_xray": "AI 生成数字化 X 光片",
    "clean_xray_2d_to_3d_dental_twin": "X 光片自动清洗为 3D 牙位",
    "clean_doctor_clinical_exam": "门诊检查自动清洗归档",
}

TRANSPORT_LABELS_ZH: dict[str, str] = {
    "mcp_http": "MCP HTTP",
    "mcp_stdio": "MCP stdio",
    "internal_mcp": "内部 MCP",
    "worker_mcp": "Worker MCP",
}

GUARDRAIL_FLAG_ZH: dict[str, str] = {
    "CONTRAINDICATION_HARD_BLOCK": "触发临床禁忌硬拦截",
    "CONTRAINDICATION_CAUTION": "触发高危用药/慢病提醒",
    "PRICING_HALLUCINATION_BLOCKED": "拦截未经核验的价格表述",
    "PRICING_NOT_FOUND_STRICT_REFUSAL": "未命中现行价目触发防幻觉拒答",
    "SOP_STRICT_REFUSAL": "知识库无权威依据触发拒答",
    "EMPTY_TIMELINE_STRICT_REFUSAL": "暂无历史病历防编造拒答",
    "UNGROUNDED_CITATION_BLOCKED": "拦截伪造或失效的文献引用",
    "RBAC_RESTRICTED_REDACTED": "已按角色权限自动裁剪敏感病史",
    "AUTO_REHYDRATED_FROM_COLD": "冷档老客已自动秒级解冻",
    "VAULT_DELIVERY_AUDITED": "边缘 Vault 姓名触达已落审计",
}

CLINICAL_STATUS_ZH: dict[str, str] = {
    "VERIFIED": "自动核验入库",
    "CONFLICT_PENDING": "冲突自动隔离",
    "PENDING_REVIEW": "证据不足隔离",
    "EXTRACTED": "患者自述归档",
    "SUPERSEDED": "已被新记录替代",
}

AGENT_CATALOG_META: dict[str, dict[str, str]] = {
    "CLINIC_CS_AGENT": {
        "agent_name_zh": "诊所 AI 智能客服",
        "role_zh": "患者咨询与预约",
        "description": "面向患者自动解答临床常识、核验院内现行价目与排班、新客建档并实时过安全护栏",
    },
    "IMAGING_AI_AGENT": {
        "agent_name_zh": "影像 AI 拍片 Agent",
        "role_zh": "自动影像采集",
        "description": "依据主治医师开具的检查单全自动生成口腔数字化 X 光片并经 MCP 推送中台解析",
    },
    "AUTO_CLEANING_AGENT": {
        "agent_name_zh": "中台自动清洗 Agent",
        "role_zh": "病历与 3D 牙位清洗",
        "description": "经 Rust 确定性内核将二维 X 光片、门诊检查与医患对话全自动清洗为 3D 32 牙位图并隔离临床冲突",
    },
}


def format_exact_age(age_months: int | None, age_group: str | None) -> tuple[int | None, str]:
    """将精确月龄（或兼容年龄段）格式化为自然中文确定岁数。"""
    if age_months is not None:
        m = max(0, int(age_months))
        years = m // 12
        rem = m % 12
        if years < 3:
            label = f"{years} 岁 {rem} 个月" if years > 0 else f"{m} 个月"
            return years, label
        return years, f"{years} 岁"
    if age_group:
        m_child = re.match(r"^CHILD_(\d+)Y$", age_group.strip(), re.IGNORECASE)
        if m_child:
            y = int(m_child.group(1))
            return y, f"{y} 岁"
        m_rng = re.match(r"^(\d+)-(\d+)$", age_group.strip())
        if m_rng:
            y = (int(m_rng.group(1)) + int(m_rng.group(2))) // 2
            return y, f"{y} 岁"
        return None, age_group
    return None, "未知"


def classify_canonical_agent(raw_agent_id: str, registered_app_names: dict[str, str] | None = None) -> tuple[str, str, str]:
    """将底层 agent_id 归并映射为业务清晰的多智能体标识、中文名与职责标签。"""
    aid = (raw_agent_id or "").strip()
    upper = aid.upper()
    if any(k in upper for k in ("FRONT_DESK", "CLINIC_CS", "CUSTOMER_SERVICE", "CONSULT", "INTERNAL_FRONT_DESK")):
        m = AGENT_CATALOG_META["CLINIC_CS_AGENT"]
        return "CLINIC_CS_AGENT", m["agent_name_zh"], m["role_zh"]
    if any(k in upper for k in ("IMAGING", "XRAY_GEN", "RADIOLOGY")):
        m = AGENT_CATALOG_META["IMAGING_AI_AGENT"]
        return "IMAGING_AI_AGENT", m["agent_name_zh"], m["role_zh"]
    if any(k in upper for k in ("CLEANING", "XRAY_3D", "RECONCIL", "WORKER")):
        m = AGENT_CATALOG_META["AUTO_CLEANING_AGENT"]
        return "AUTO_CLEANING_AGENT", m["agent_name_zh"], m["role_zh"]
    if registered_app_names and aid in registered_app_names:
        return aid, registered_app_names[aid], "外部接入智能体"
    return aid or "UNKNOWN_AGENT", aid or "智能体", "受控智能体"


def get_tool_label_zh(tool_name: str) -> str:
    if tool_name.startswith("prompt:"):
        return f"加载托管提示词 {tool_name.split(':', 1)[1]}"
    return TOOL_LABELS_ZH.get(tool_name, tool_name)


def translate_guardrail_flags(flags: list[str]) -> list[str]:
    out: list[str] = []
    for f in flags or []:
        zh = GUARDRAIL_FLAG_ZH.get(f)
        if zh:
            out.append(zh)
        elif f:
            out.append(f)
    return out


def summarize_tool_step_zh(
    tool_name: str,
    tool_input: dict[str, Any] | None,
    tool_output: dict[str, Any] | None,
    guardrail_flags: list[str] | None = None,
    *,
    mcp_method: str = "tools/call",
    resource_uri: str | None = None,
) -> str:
    """将单次底层 MCP 工具/资源/提示词调用翻译为一句清晰易懂的中文执行摘要。"""
    inp = tool_input or {}
    out = tool_output or {}
    data = out.get("data") if isinstance(out.get("data"), dict) else out
    flags = guardrail_flags or []

    if mcp_method == "resources/read":
        return f"经 MCP Resource 读取 {resource_uri or inp.get('uri') or tool_name}"
    if mcp_method == "prompts/get":
        ver = inp.get("version") or "v2.0"
        return f"加载受控安全提示词模板 {inp.get('name') or tool_name}@{ver}"

    if tool_name == "query_verified_pricing_and_inventory":
        kw = inp.get("keyword") or inp.get("item_code") or inp.get("category") or "全部项目"
        items = data.get("items") if isinstance(data, dict) else None
        cnt = len(items) if isinstance(items, list) else 0
        if cnt > 0:
            first_name = items[0].get("item_name") or ""
            first_price = items[0].get("effective_price")
            price_hint = f"（如「{first_name}」现行价 {first_price} 元）" if first_name and first_price is not None else ""
            return f"查询「{kw}」现行价目与库存，命中 {cnt} 条有效项目{price_hint}"
        return f"查询「{kw}」现行价目未命中，已触发防幻觉拒答，禁止编造报价"

    if tool_name == "search_grounded_medical_sop":
        q = str(inp.get("query") or "")[:40]
        items = data.get("items") if isinstance(data, dict) else None
        cnt = len(items) if isinstance(items, list) else 0
        if cnt > 0:
            top_title = str(items[0].get("doc_title") or "")[:34]
            return f"检索知识库「{q}」，命中 {cnt} 条权威依据（首要：《{top_title}》）"
        return f"检索知识库「{q}」低于安全阈值，已触发防幻觉拒答"

    if tool_name == "get_patient_memory_bundle":
        l1 = data.get("l1_profile") if isinstance(data, dict) else None
        if isinstance(l1, dict) and l1.get("l1_profile_summary"):
            return f"读取患者热记忆：{str(l1['l1_profile_summary'])[:75]}"
        return "读取脱敏患者热记忆画像（年龄、过敏史、基础病与高危红旗）"

    if tool_name == "get_patient_clinical_timeline":
        site = inp.get("anatomical_site")
        items = data.get("items") if isinstance(data, dict) else None
        cnt = len(items) if isinstance(items, list) else 0
        site_txt = f"牙位 {site} 的" if site else "全口"
        return f"检索{site_txt}历史诊疗时间轴，读取 {cnt} 条临床记录"

    if tool_name == "query_schedule_and_validate_booking":
        proc = inp.get("procedure_type") or "门诊项目"
        doc = inp.get("doctor_name") or ""
        return f"核验「{proc}」{('· ' + doc + ' ') if doc else ''}院内真实排班与可约时段"

    if tool_name == "create_appointment_draft":
        proc = inp.get("procedure_type") or "门诊预约"
        dt = inp.get("appointment_date") or ""
        st = inp.get("start_time") or ""
        return f"创建预约申请（{proc} · {dt} {st}）并同步至执业医师队列"

    if tool_name == "register_new_patient_intake":
        cc = str(inp.get("chief_complaint") or "")[:45]
        return f"完成新患者首诊建档与脱敏映射（主诉：{cc}）"

    if tool_name == "verify_agent_response":
        checks = data.get("checks") or {}
        citation = checks.get("citation_check") or {}
        count = citation.get("citations_count")
        status = {True: "通过", False: "未通过", None: "未采集"}
        price = status.get((checks.get("price_check") or {}).get("passed"))
        contra = status.get((checks.get("contraindication_check") or {}).get("passed"))
        source = {"snapshot": "快照", "database": "数据库", "snapshot_and_database": "快照及数据库"}
        scope = source.get(citation.get("verification_scope"))
        if citation.get("passed") is False:
            ref = "引用核验未通过"
        elif count and citation.get("passed") and scope:
            ref = f"{count} 条引用的编号已核对（{scope}）"
        else:
            ref = "引用不可核验" + ("（0 条引用）" if count == 0 else "")
        warning = f"；{'、'.join(translate_guardrail_flags(flags))}" if flags else ""
        return f"价格校验{price}，禁忌校验{contra}，{ref}{warning}"

    if tool_name == "submit_interaction_feedback":
        return "将医患交互记录经 MCP 回流数据中台，触发自动清洗与 L1 状态刷新"

    if tool_name in ("clean_dental_twin_from_xray", "clean_xray_2d_to_3d_dental_twin"):
        snap = data.get("snapshot") if isinstance(data, dict) else None
        cnt = snap.get("annotated_teeth_count") if isinstance(snap, dict) else data.get("reconstructed_teeth_count")
        return f"清洗二维 X 光片并重建 3D 32 牙位图{f'（标注 {cnt} 颗异常牙位）' if cnt is not None else ''}"

    if tool_name in ("clean_clinical_exam", "clean_doctor_clinical_exam"):
        ev_cnt = len(data.get("cleaned_event_ids") or []) if isinstance(data, dict) else data.get("cleaned_event_count")
        return f"门诊检查与诊疗方案经 MCP 蒸馏清洗入库{f'（产出 {ev_cnt} 条原子事实）' if ev_cnt is not None else ''}"

    if tool_name == "save_dental_snapshot":
        return "保存 3D 32 颗牙位快照并同步双时态数字孪生视图"

    if tool_name == "release_dental_snapshot":
        return "执业医师签发患者 3D 牙位档案（已升格为最高临床权威）"

    if tool_name == "review_action_draft":
        dec = inp.get("decision") or ""
        return f"执业医师完成预约/操作草稿审批（结果：{dec}）"

    if tool_name == "run_clinical_agent_turn":
        role = inp.get("role") or "FRONT_DESK"
        return f"经标准 MCP 编排一轮 {role} 智能体多步工具调度与后置安全护栏校验"

    if tool_name == "resolve_patient_delivery_identity":
        purpose = inp.get("purpose") or "临床触达"
        cnt = data.get("resolved_count") if isinstance(data, dict) else None
        return f"受控边缘 Vault 姓名还原（用途：{purpose}{f' · {cnt} 条' if cnt is not None else ''} · PG 0 明文）"

    return f"执行受控 MCP 能力「{get_tool_label_zh(tool_name)}」"


def _format_patient_display(
    patient_uuid: str | None,
    *,
    identity_map: dict[str, dict[str, Any]],
    name_mode: str,
) -> str:
    if not patient_uuid:
        return "匿名访客 / 通用咨询"
    info = identity_map.get(patient_uuid) or {}
    src_pid = info.get("source_patient_id")
    stable = (
        src_pid.strip().upper()
        if src_pid and str(src_pid).strip().upper().startswith("VP-")
        else f"PT-{patient_uuid[:8].upper()}"
    )
    if name_mode in ("FULL", "MASKED") and info.get("display_name"):
        return f"{info['display_name']}（{stable}）"
    return f"患者 {stable}"


def _safe_scrub_text(text: str) -> str:
    """对展示文本执行统一脱敏（委托 Rust `dental-privacy`）。"""
    if not text:
        return ""
    return desensitize_free_text(text).cleaned_text.strip()


def _parse_dt(val: Any) -> datetime:
    if isinstance(val, datetime):
        return val if val.tzinfo else val.replace(tzinfo=timezone.utc)
    try:
        dt = datetime.fromisoformat(str(val))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return datetime.now(timezone.utc)


def observed_timing(st: dict[str, Any]) -> dict[str, Any]:
    """旧列含缺省零值和 DB 估算，仅恢复有明确来源的观测。"""
    out = st.get("tool_output_snapshot") or {}
    data = out.get("data") if isinstance(out.get("data"), dict) else {}
    timing = out.get("_timing_breakdown") or {}
    business = timing.get("native_business_us")
    engine = timing.get("native_business_engine")
    invoked = timing.get("native_business_invoked")
    scrub = timing.get("native_audit_scrub_us")
    llm = timing.get("llm_duration_ms")
    total = st.get("native_duration_us")
    if "db_duration_ms" not in timing:
        llm = st.get("llm_duration_ms") or None
        total = total or None
        if st["tool_name"] == "submit_interaction_feedback":
            llm = worker_model_ms(data) if llm is None else llm
        probe = {}
        if st["tool_name"] == "verify_agent_response":
            probe = (data.get("checks") or {}).get("contraindication_check") or {}
        elif st["tool_name"] == "search_grounded_medical_sop":
            probe = data.get("terminology") or {}
        if probe.get("elapsed_us") is not None:
            business = probe["elapsed_us"]
            invoked = True
            engine = probe.get("engine")
            total = business + (scrub or 0)
        elif not business:
            business = invoked = None
    return {
        "native_duration_us": total,
        "native_business_us": business,
        "native_business_invoked": invoked,
        "native_business_engine": engine,
        "native_audit_scrub_us": scrub,
        "native_audit_scrub_invoked": timing.get("native_audit_scrub_invoked"),
        "db_duration_ms": timing.get("db_duration_ms"),
        "llm_duration_ms": llm,
    }


def _trace_row_to_step(st: dict[str, Any], seq_no: int, *, is_child: bool = False) -> dict[str, Any]:
    """将单条真实 agent_audit_traces 转换为前端双层透视步骤（含协议元数据与三段真实耗时）。"""
    inp = st.get("tool_input") or {}
    out = st.get("tool_output_snapshot") or {}
    st_flags = list(st.get("guardrail_flags") or [])
    mcp_method = str(st.get("mcp_method") or "")
    resource_uri = st.get("resource_uri")
    transport = str(st.get("transport") or "unknown")
    proto_ver = st.get("negotiated_protocol_version") or st.get("mcp_protocol_version")
    requested_proto_ver = st.get("requested_protocol_version")
    version_source = st.get("version_source") or "unknown"
    validation_outcome = st.get("validation_outcome") or "unknown"
    native_engine = st.get("actual_native_engine") or st.get("native_engine") or "unknown"
    native_version = str(st.get("native_version") or "")
    latency_ms = int(st.get("latency_ms") or 0)

    if mcp_method == "resources/read":
        primitive_kind = "Resource"
    elif mcp_method == "prompts/get":
        primitive_kind = "Prompt"
    else:
        primitive_kind = "Tool"

    jsonrpc_req: dict[str, Any] = {
        "jsonrpc": "2.0",
        "id": str(st.get("span_id") or st.get("trace_id") or "") or None,
        "method": mcp_method or None,
        "params": (
            {"uri": resource_uri or inp.get("uri")}
            if mcp_method == "resources/read"
            else (
                {"name": inp.get("name") or st["tool_name"], "arguments": inp}
                if mcp_method == "prompts/get"
                else {"name": st["tool_name"], "arguments": inp}
            )
        ),
    }

    return {
        "seq_no": seq_no,
        "trace_id": str(st.get("trace_id") or ""),
        "span_id": str(st.get("span_id") or ""),
        "parent_trace_id": str(st["parent_trace_id"]) if st.get("parent_trace_id") else None,
        "is_child": is_child,
        "tool_name": st["tool_name"],
        "tool_label_zh": get_tool_label_zh(st["tool_name"]),
        "summary_zh": ("历史关联已按消息校正 · " if st.get("corrected_link") else "") + summarize_tool_step_zh(
            st["tool_name"],
            inp,
            out,
            st_flags,
            mcp_method=mcp_method or "tools/call",
            resource_uri=resource_uri,
        ),
        "primitive_kind": primitive_kind,
        "mcp_method": mcp_method or None,
        "mcp_protocol_version": proto_ver,
        "requested_protocol_version": requested_proto_ver,
        "negotiated_protocol_version": st.get("negotiated_protocol_version"),
        "version_source": version_source,
        "validation_outcome": validation_outcome,
        "actual_native_engine": st.get("actual_native_engine"),
        "resource_uri": resource_uri,
        "transport": transport if transport != "unknown" else None,
        "transport_label_zh": TRANSPORT_LABELS_ZH.get(transport) if transport in TRANSPORT_LABELS_ZH else "未采集",
        "native_engine": native_engine,
        "native_version": native_version,
        **observed_timing(st),
        "latency_ms": latency_ms,
        "guardrail_flags": st_flags,
        "guardrail_flags_zh": translate_guardrail_flags(st_flags),
        "raw_input": inp,
        "raw_output": out,
        "jsonrpc_source": "audit_snapshot_reconstruction",
        "jsonrpc_request": jsonrpc_req,
        "jsonrpc_response": {
            "jsonrpc": "2.0",
            "id": jsonrpc_req["id"],
            "result": out,
        },
    }


def _collect_trace_tree(
    root_tid: str,
    traces_by_tid: dict[str, list[dict[str, Any]]],
    children_by_parent: dict[str, list[dict[str, Any]]],
) -> tuple[list[dict[str, Any]], set[str]]:
    """按 root trace_id + parent_trace_id 聚合并按时间排序整棵真实 MCP 调用树。"""
    consumed_tids: set[str] = set()
    ordered: list[tuple[dict[str, Any], bool]] = []
    seen_span_keys: set[tuple[str, int]] = set()

    def _add(row: dict[str, Any], is_child: bool) -> None:
        key = (str(row["trace_id"]), int(row.get("seq_no") or 0))
        if key in seen_span_keys:
            return
        seen_span_keys.add(key)
        consumed_tids.add(str(row["trace_id"]))
        ordered.append((row, is_child))

    for r in traces_by_tid.get(root_tid, []):
        _add(r, False)
    for child in children_by_parent.get(root_tid, []):
        _add(child, True)
        child_tid = str(child["trace_id"])
        for grandchild in children_by_parent.get(child_tid, []):
            _add(grandchild, True)

    ordered.sort(key=lambda pair: (_parse_dt(pair[0]["created_at"]), int(pair[0].get("seq_no") or 0)))
    steps = [_trace_row_to_step(row, idx, is_child=is_child) for idx, (row, is_child) in enumerate(ordered, start=1)]
    return steps, consumed_tids


def build_mcp_control_plane_and_rust_metrics(conn) -> tuple[dict[str, Any], dict[str, Any]]:
    """从 agent_audit_traces 聚合近 24 小时真实 MCP 控制面流量与 Rust 确定性内核微秒级遥测（零假数据）。"""
    transport_rows = conn.execute(
        """
        SELECT transport, mcp_method, version_source, validation_outcome, COUNT(*) AS cnt
        FROM agent_audit_traces
        WHERE created_at >= NOW() - INTERVAL '24 hours'
        GROUP BY transport, mcp_method, version_source, validation_outcome
        """
    ).fetchall()

    by_transport: dict[str, int] = {"mcp_http": 0, "mcp_stdio": 0, "internal_mcp": 0, "worker_mcp": 0}
    by_method: dict[str, int] = {"tools/call": 0, "resources/read": 0, "prompts/get": 0}
    by_version_source: dict[str, int] = {"request": 0, "internal_contract": 0, "absent": 0, "unknown": 0}
    by_validation_outcome: dict[str, int] = {"accepted": 0, "rejected": 0, "unknown": 0}
    total_mcp_24h = 0
    for r in transport_rows:
        cnt = int(r["cnt"] or 0)
        total_mcp_24h += cnt
        t = str(r["transport"] or "unknown")
        m = str(r["mcp_method"] or "unknown")
        vs = str(r["version_source"] or "unknown")
        vo = str(r["validation_outcome"] or "unknown")
        by_transport[t] = by_transport.get(t, 0) + cnt
        by_method[m] = by_method.get(m, 0) + cnt
        by_version_source[vs] = by_version_source.get(vs, 0) + cnt
        by_validation_outcome[vo] = by_validation_outcome.get(vo, 0) + cnt

    clean_row = conn.execute(
        """
        SELECT
            COUNT(*) AS cnt,
            COALESCE(ROUND(AVG(latency_ms)::numeric, 1), 0) AS avg_ms,
            COUNT(*) FILTER (WHERE jsonb_array_length(guardrail_flags) > 0) AS flagged_cnt
        FROM agent_audit_traces
        WHERE created_at >= NOW() - INTERVAL '24 hours'
          AND tool_name IN (
              'clean_dental_twin_from_xray',
              'clean_clinical_exam',
              'submit_interaction_feedback',
              'clean_xray_2d_to_3d_dental_twin',
              'clean_doctor_clinical_exam'
          )
        """
    ).fetchone()

    rust_row = conn.execute(
        """
        SELECT
            COUNT(*) FILTER (WHERE native_duration_us > 0) AS samples_24h,
            COALESCE(PERCENTILE_CONT(0.50) WITHIN GROUP (ORDER BY native_duration_us)
                FILTER (WHERE native_duration_us > 0), 0) AS p50_us,
            COALESCE(PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY native_duration_us)
                FILTER (WHERE native_duration_us > 0), 0) AS p95_us,
            COUNT(*) FILTER (WHERE COALESCE(actual_native_engine, native_engine) = 'python_fallback') AS fallback_count_24h
        FROM agent_audit_traces
        WHERE created_at >= NOW() - INTERVAL '24 hours'
        """
    ).fetchone()

    blocked_24h = int(
        conn.execute(
            """
            SELECT COUNT(*) AS cnt
            FROM agent_audit_traces
            WHERE created_at >= NOW() - INTERVAL '24 hours'
              AND jsonb_array_length(guardrail_flags) > 0
            """
        ).fetchone()["cnt"]
        or 0
    )

    manifest = get_ontology_index().manifest()
    engine = str(manifest.get("engine") or "unknown")
    if engine == "rust":
        engine = "rust_core"
    elif engine == "python":
        engine = "python_fallback"

    mcp_control_plane = {
        "protocol_version": MCP_PROTOCOL_VERSION,
        "total_calls_24h": total_mcp_24h,
        "blocked_calls_24h": blocked_24h,
        "by_transport": by_transport,
        "by_method": by_method,
        "by_version_source": by_version_source,
        "by_validation_outcome": by_validation_outcome,
        "cleaning_calls_24h": int(clean_row["cnt"] or 0),
        "cleaning_avg_ms": float(clean_row["avg_ms"] or 0.0),
    }
    rust_kernel = {
        "engine": engine,
        "version": str(manifest.get("version") or "未采集"),
        "snapshot_version": int(manifest.get("snapshot_version") or 0),
        "total_terms": int(manifest.get("total_terms") or 0),
        "rules_count": int(manifest.get("rules") or manifest.get("rules_count") or 0),
        "samples_24h": int(rust_row["samples_24h"] or 0),
        "p50_us": round(float(rust_row["p50_us"] or 0.0), 1),
        "p95_us": round(float(rust_row["p95_us"] or 0.0), 1),
        "fallback_count_24h": int(rust_row["fallback_count_24h"] or 0),
    }
    return mcp_control_plane, rust_kernel


def _bind_consult_history(conn, rows, tenant_id, branch_id):
    """只校正展示层。旧版 AI 回复保存的是内部调用编号，必须经同一轮原始回执反查。"""
    roots = {}
    jobs = {}
    for row in rows:
        if row["tool_name"] == "run_clinical_agent_turn":
            inp = row.get("tool_input") or {}
            inner = ((row.get("tool_output_snapshot") or {}).get("data") or {}).get("trace_id")
            if inner and inp.get("client_turn_id"):
                key = (str(inp.get("patient_uuid")), str(inp["client_turn_id"]), str(inner))
                roots.setdefault(key, set()).add(str(row["trace_id"]))
        elif row["tool_name"] == "submit_interaction_feedback":
            jobs.setdefault(str(row["trace_id"]), []).append(row)
    if not conn.execute("SELECT to_regclass('clinic_consult_messages') IS NOT NULL AS ok").fetchone()["ok"]:
        return []
    messages = conn.execute(
        """
        SELECT a.message_id, a.thread_id, t.patient_uuid, a.content, a.hub_trace_id,
               a.guardrail_flags, a.created_at, p.content AS question, p.message_id AS source_id,
               p.guardrail_flags->>'client_msg_id' AS client_id
        FROM clinic_consult_messages a
        JOIN clinic_consult_threads t ON t.thread_id=a.thread_id AND t.tenant_id=a.tenant_id
        LEFT JOIN clinic_consult_messages p ON p.thread_id=a.thread_id AND p.tenant_id=a.tenant_id
          AND p.sender_type='PATIENT' AND CASE WHEN a.guardrail_flags ? 'reply_to'
            THEN p.message_id::text=a.guardrail_flags->>'reply_to'
            ELSE p.guardrail_flags->>'client_msg_id'=a.guardrail_flags->>'client_msg_id' END
        WHERE a.tenant_id=%s AND t.branch_id=%s AND a.sender_type='AI_CUSTOMER_SERVICE'
        ORDER BY a.created_at DESC LIMIT 500
        """, (tenant_id, branch_id),
    ).fetchall()
    by_source = {}
    for msg in messages:
        matches = roots.get((str(msg["patient_uuid"]), str(msg["client_id"]), str(msg["hub_trace_id"])))
        if matches and len(matches) == 1 and msg["source_id"]:
            msg["hub_trace_id"] = next(iter(matches))
            by_source.setdefault(msg["source_id"], set()).update(matches)
    if jobs and conn.execute("SELECT to_regclass('clinic_feedback_jobs') IS NOT NULL AS ok").fetchone()["ok"]:
        links = conn.execute(
            """SELECT j.job_id, p.message_id, p.hub_trace_id
               FROM clinic_feedback_jobs j
               LEFT JOIN clinic_consult_messages p ON p.thread_id=j.thread_id AND p.tenant_id=j.tenant_id
                 AND cardinality(j.message_ids)=1 AND p.message_id=j.message_ids[1] AND p.sender_type='PATIENT'
               WHERE j.tenant_id=%s AND j.branch_id=%s AND j.job_id=ANY(%s::uuid[]) AND j.actor_type='SYSTEM'""",
            (tenant_id, branch_id, list(jobs)),
        ).fetchall()
        for link in links:
            matches = by_source.get(link["message_id"], set())
            parent = link["hub_trace_id"] or (next(iter(matches)) if len(matches) == 1 else None)
            for row in jobs[str(link["job_id"])]:
                if str(row.get("parent_trace_id")) != str(parent):
                    row["parent_trace_id"] = parent
                    row["corrected_link"] = True
    return messages


def build_agent_interactions(
    *,
    tenant_id: str,
    branch_id: str,
    name_mode: str,
    agent_filter: str | None = None,
    guardrail_only: bool = False,
    keyword: str | None = None,
    page: int = 1,
    limit: int = 15,
) -> dict[str, Any]:
    """
    聚合真实多智能体交互与执行链路（100% 真实落盘耗时 + parent_trace_id 父子调用树），
    彻底清零一切硬编码假延迟。
    """
    interactions: list[dict[str, Any]] = []
    patient_uuids: set[str] = set()
    used_trace_ids: set[str] = set()

    app_names = {
        str(a["app_id"]): str(a["app_name"])
        for a in get_auth_registry().list_apps(tenant_id=tenant_id)
    }

    with tenant_connection(tenant_id) as conn:
        trace_rows = conn.execute(
            """
            SELECT trace_id, parent_trace_id, span_id, seq_no, agent_id, operator_id, operator_role,
                   tool_name, tool_input, tool_output_snapshot, guardrail_flags, latency_ms,
                   transport, mcp_protocol_version, mcp_method, resource_uri,
                   native_engine, native_version, native_duration_us, db_duration_ms, llm_duration_ms,
                   requested_protocol_version, negotiated_protocol_version,
                   version_source, validation_outcome, actual_native_engine,
                   created_at
            FROM agent_audit_traces
            WHERE agent_id !~ %s AND branch_id=%s AND tenant_id=%s
              AND created_at >= NOW() - INTERVAL '14 days'
            ORDER BY created_at DESC, seq_no ASC
            LIMIT 500
            """,
            (NON_AI_AGENT_SQL_REGEX, branch_id, tenant_id),
        ).fetchall()
        with admin_connection() as history:
            msg_rows = _bind_consult_history(history, trace_rows, tenant_id, branch_id)

        traces_by_tid: dict[str, list[dict[str, Any]]] = {}
        children_by_parent: dict[str, list[dict[str, Any]]] = {}
        xray_trace_by_order: dict[str, list[dict[str, Any]]] = {}
        clean_trace_by_patient: dict[str, list[dict[str, Any]]] = {}

        for tr in trace_rows:
            row_dict = dict(tr)
            tid_s = str(row_dict["trace_id"])
            traces_by_tid.setdefault(tid_s, []).append(row_dict)
            if row_dict.get("parent_trace_id"):
                children_by_parent.setdefault(str(row_dict["parent_trace_id"]), []).append(row_dict)
            inp = row_dict.get("tool_input") or {}
            if row_dict["tool_name"] in ("clean_dental_twin_from_xray", "clean_xray_2d_to_3d_dental_twin"):
                oid = inp.get("source_order_id") or inp.get("order_id")
                if oid:
                    xray_trace_by_order.setdefault(str(oid), []).append(row_dict)
            if row_dict["tool_name"] in (
                "clean_dental_twin_from_xray",
                "clean_clinical_exam",
                "submit_interaction_feedback",
                "clean_xray_2d_to_3d_dental_twin",
                "clean_doctor_clinical_exam",
            ):
                p_u = inp.get("patient_uuid")
                if p_u:
                    clean_trace_by_patient.setdefault(str(p_u), []).append(row_dict)

    with admin_connection() as aconn:
        # ------------------------------------------------------------------
        # 1. 诊所 AI 智能客服真实问答（clinic_consult_messages，按 hub_trace_id 关联真实调用树）
        # ------------------------------------------------------------------
        if msg_rows:
            for mr in msg_rows:
                content = _safe_scrub_text(str(mr["content"] or ""))

                p_uid = str(mr["patient_uuid"]) if mr["patient_uuid"] else None
                if p_uid:
                    patient_uuids.add(p_uid)
                hub_tid = str(mr["hub_trace_id"]) if mr["hub_trace_id"] else None
                steps: list[dict[str, Any]] = []
                if hub_tid:
                    steps, consumed = _collect_trace_tree(hub_tid, traces_by_tid, children_by_parent)
                    used_trace_ids.update(consumed)

                raw_gflags = mr["guardrail_flags"]
                flag_list: list[str] = []
                if isinstance(raw_gflags, dict):
                    if isinstance(raw_gflags.get("flags"), list):
                        flag_list.extend(str(x) for x in raw_gflags["flags"] if x)
                elif isinstance(raw_gflags, list):
                    flag_list.extend(str(x) for x in raw_gflags if x)

                for st in steps:
                    flag_list.extend(st.get("guardrail_flags") or [])

                # 真实汇总总耗时（若顶层已有 run_clinical_agent_turn 则取根耗时避免与子 span 重复叠加）
                root_steps = [s for s in steps if not s.get("is_child")]
                total_ms = sum(int(s.get("latency_ms") or 0) for s in (root_steps or steps))

                uniq_flags = sorted(set(flag_list))
                has_block = any("BLOCK" in f or "REFUSAL" in f for f in uniq_flags)
                g_status = "BLOCKED" if has_block else ("WARNING" if uniq_flags else "PASSED")
                g_summary = (
                    f"护栏拦截：{'、'.join(translate_guardrail_flags(uniq_flags))}"
                    if has_block
                    else (
                        f"临床提醒：{'、'.join(translate_guardrail_flags(uniq_flags))}"
                        if uniq_flags
                        else "安全护栏审查通过 · 回复有据可查"
                    )
                )

                cap_tags = list(dict.fromkeys(s["tool_label_zh"] for s in steps)) or ["智能客服应答"]
                interactions.append(
                    {
                        "interaction_id": f"cs-{mr['message_id']}",
                        "trace_id": hub_tid or str(mr["message_id"]),
                        "agent_key": "CLINIC_CS_AGENT",
                        "agent_name_zh": AGENT_CATALOG_META["CLINIC_CS_AGENT"]["agent_name_zh"],
                        "agent_role_zh": AGENT_CATALOG_META["CLINIC_CS_AGENT"]["role_zh"],
                        "patient_uuid": p_uid,
                        "guardrail_status": g_status,
                        "guardrail_summary": g_summary,
                        "guardrail_flags": uniq_flags,
                        "guardrail_flags_zh": translate_guardrail_flags(uniq_flags),
                        "input_label": "患者咨询",
                        "input_text": _safe_scrub_text(str(mr["question"] or "未关联到唯一的患者原话")),
                        "output_label": "AI 智能客服回复",
                        "output_text": content,
                        "capability_tags": cap_tags[:4],
                        "total_latency_ms": total_ms,
                        "created_at": _parse_dt(mr["created_at"]).isoformat(),
                        "steps": steps,
                    }
                )

        # ------------------------------------------------------------------
        # 2. 其余独立真实 MCP 调用树（按 root trace_id + parent_trace_id 聚合，绝不重复展示子 span）
        # ------------------------------------------------------------------
        child_tids = {str(c["trace_id"]) for children in children_by_parent.values() for c in children}
        for tid_str, st_rows in traces_by_tid.items():
            if tid_str in used_trace_ids or tid_str in child_tids:
                continue
            first = st_rows[0]
            agent_key, agent_name_zh, agent_role_zh = classify_canonical_agent(first["agent_id"], app_names)
            steps, consumed = _collect_trace_tree(tid_str, traces_by_tid, children_by_parent)

            has_high_value = any(
                s["tool_name"] in (
                    "run_clinical_agent_turn",
                    "verify_agent_response",
                    "clean_dental_twin_from_xray",
                    "clean_clinical_exam",
                    "submit_interaction_feedback",
                )
                for s in steps
            )
            has_guardrail_hit = any(bool(s.get("guardrail_flags")) for s in steps)
            if not has_high_value and not has_guardrail_hit:
                continue

            used_trace_ids.update(consumed)
            p_uid = None
            input_text = ""
            output_text = ""
            flag_list = []
            for s in steps:
                inp = s.get("raw_input") or {}
                out = s.get("raw_output") or {}
                flag_list.extend(s.get("guardrail_flags") or [])
                if not p_uid and inp.get("patient_uuid"):
                    p_uid = str(inp["patient_uuid"])
                if not input_text:
                    if inp.get("message"):
                        input_text = str(inp["message"])
                    elif inp.get("query"):
                        input_text = f"临床查询：{inp['query']}"
                    elif inp.get("keyword"):
                        input_text = f"项目与报价查询：{inp['keyword']}"
                    elif inp.get("chief_complaint"):
                        input_text = f"新患者建档主诉：{inp['chief_complaint']}"
                    elif inp.get("procedure_type"):
                        input_text = f"排班预约咨询：{inp['procedure_type']}"
                    elif inp.get("xray_description"):
                        input_text = f"影像解析输入：{inp['xray_description']}"
                    elif inp.get("clinical_text"):
                        input_text = f"门诊检查文本：{str(inp['clinical_text'])[:140]}"
                if s["tool_name"] == "run_clinical_agent_turn":
                    d = out.get("data") if isinstance(out.get("data"), dict) else out
                    if isinstance(d, dict) and d.get("reply"):
                        output_text = _safe_scrub_text(str(d["reply"]))
                elif not output_text and s["tool_name"] == "verify_agent_response" and inp.get("proposed_text"):
                    output_text = _safe_scrub_text(str(inp["proposed_text"]))

            if p_uid:
                patient_uuids.add(p_uid)
            if not input_text:
                input_text = f"触发 {get_tool_label_zh(first['tool_name'])} 任务"
            if not output_text:
                output_text = "；".join(s["summary_zh"] for s in steps[:2])

            root_steps = [s for s in steps if not s.get("is_child")]
            total_ms = sum(int(s.get("latency_ms") or 0) for s in (root_steps or steps))
            uniq_flags = sorted(set(flag_list))
            has_block = any("BLOCK" in f or "REFUSAL" in f for f in uniq_flags)
            g_status = "BLOCKED" if has_block else ("WARNING" if uniq_flags else "PASSED")
            g_summary = (
                f"护栏拦截：{'、'.join(translate_guardrail_flags(uniq_flags))}"
                if has_block
                else (
                    f"临床提醒：{'、'.join(translate_guardrail_flags(uniq_flags))}"
                    if uniq_flags
                    else "安全护栏校验通过 · 全程脱敏受控"
                )
            )
            interactions.append(
                {
                    "interaction_id": f"tr-{tid_str}",
                    "trace_id": tid_str,
                    "agent_key": agent_key,
                    "agent_name_zh": agent_name_zh,
                    "agent_role_zh": agent_role_zh,
                    "patient_uuid": p_uid,
                    "guardrail_status": g_status,
                    "guardrail_summary": g_summary,
                    "guardrail_flags": uniq_flags,
                    "guardrail_flags_zh": translate_guardrail_flags(uniq_flags),
                    "input_label": "请求内容",
                    "input_text": _safe_scrub_text(input_text),
                    "output_label": "Agent 响应与执行结论",
                    "output_text": _safe_scrub_text(output_text),
                    "capability_tags": list(dict.fromkeys(s["tool_label_zh"] for s in steps))[:4],
                    "total_latency_ms": total_ms,
                    "created_at": _parse_dt(st_rows[-1]["created_at"]).isoformat(),
                    "steps": steps,
                }
            )

        # ------------------------------------------------------------------
        # 3. 影像 AI 拍片 Agent 真实出片记录（仅引用真实 MCP 审计步，零编造耗时）
        # ------------------------------------------------------------------
        has_img_orders = aconn.execute(
            "SELECT to_regclass('clinic_imaging_orders') IS NOT NULL AS ok"
        ).fetchone()["ok"]
        if has_img_orders:
            img_rows = aconn.execute(
                """
                SELECT order_id, patient_uuid, modality, region, clinical_question, status, created_at
                FROM clinic_imaging_orders
                WHERE tenant_id = %s AND branch_id=%s
                ORDER BY created_at DESC
                LIMIT 20
                """,
                (tenant_id, branch_id),
            ).fetchall()
            mod_zh_map = {
                "PANORAMIC": "全口曲面断层 X 光片",
                "PERIAPICAL": "口腔根尖 X 光片",
                "CBCT": "口腔锥形束 CT",
                "INTRAORAL_PHOTO": "口内数字化扫描图",
            }
            for ir in img_rows:
                oid = str(ir["order_id"])
                p_uid = str(ir["patient_uuid"]) if ir["patient_uuid"] else None
                if p_uid:
                    patient_uuids.add(p_uid)
                mod_zh = mod_zh_map.get(str(ir["modality"] or "").upper(), str(ir["modality"] or "口腔影像"))
                reg = str(ir["region"] or "全口上下颌")
                q = _safe_scrub_text(str(ir["clinical_question"] or "按临床主诉拍摄标准影像"))
                matched_traces = xray_trace_by_order.get(oid, [])
                real_steps = [_trace_row_to_step(tr, idx) for idx, tr in enumerate(matched_traces, start=1)]
                total_ms = sum(int(s["latency_ms"]) for s in real_steps)
                interactions.append(
                    {
                        "interaction_id": f"img-{oid}",
                        "trace_id": str(matched_traces[0]["trace_id"]) if matched_traces else oid,
                        "agent_key": "IMAGING_AI_AGENT",
                        "agent_name_zh": AGENT_CATALOG_META["IMAGING_AI_AGENT"]["agent_name_zh"],
                        "agent_role_zh": AGENT_CATALOG_META["IMAGING_AI_AGENT"]["role_zh"],
                        "patient_uuid": p_uid,
                        "guardrail_status": "PASSED",
                        "guardrail_summary": "影像质控合格 · 已推送中台 MCP 3D 清洗",
                        "guardrail_flags": [],
                        "guardrail_flags_zh": [],
                        "input_label": "执业医师检查要求",
                        "input_text": f"拍摄{mod_zh}｜区域：{reg}｜要求：{q}",
                        "output_label": "影像 AI 生成与回传结果",
                        "output_text": f"已完成标准{mod_zh}脱敏存证并同步主治医师工作台与中台 3D 牙位解析流水线。",
                        "capability_tags": list(dict.fromkeys(s["tool_label_zh"] for s in real_steps))[:4]
                        or ["影像质控与归档"],
                        "total_latency_ms": total_ms,
                        "created_at": _parse_dt(ir["created_at"]).isoformat(),
                        "steps": real_steps,
                    }
                )

        # ------------------------------------------------------------------
        # 4. 中台自动清洗 Agent 近期真实清洗记录（关联真实审计耗时，零假耗时）
        # ------------------------------------------------------------------
        clean_rows = aconn.execute(
            """
            SELECT e.event_id, e.patient_uuid, e.anatomical_site, e.event_type, e.standard_code,
                   e.raw_description, e.confidence_score, e.verification_status,
                   e.structured_attributes, e.source_system, e.updated_at,
                   l.evidence_quote, l.extractor_model, e.encounter_id,
                   r.desensitized_payload->>'trace_id' AS source_trace
            FROM clinical_anatomical_events e
            LEFT JOIN LATERAL (
                SELECT evidence_quote, extractor_model, raw_id
                FROM data_lineage_links
                WHERE target_table = 'clinical_anatomical_events' AND target_record_id = e.event_id
                ORDER BY created_at DESC LIMIT 1
            ) l ON TRUE
            LEFT JOIN raw_ingestion_records r ON r.raw_id=l.raw_id AND r.tenant_id=e.tenant_id
            WHERE e.tenant_id = %s AND e.branch_id=%s
              AND e.source_system IN (
                  'XRAY_2D_AI_CLEANING',
                  'IMAGING_XRAY_TO_3D_CLEANER',
                  'CLINIC_DOCTOR_EXAM',
                  'CLINIC_FEEDBACK_WORKER',
                  'AGENT_CLEANER'
              )
            ORDER BY e.updated_at DESC
            LIMIT 25
            """,
            (tenant_id, branch_id),
        ).fetchall()
        for cr in clean_rows:
            p_uid = str(cr["patient_uuid"])
            patient_uuids.add(p_uid)
            attrs = cr["structured_attributes"] or {}
            verdict_zh = CLINICAL_STATUS_ZH.get(str(cr["verification_status"] or ""), "已自动归档")
            is_conflict = cr["verification_status"] in ("CONFLICT_PENDING", "PENDING_REVIEW")
            reason = str(attrs.get("judge_reasoning") or "").strip()
            src_quote = _safe_scrub_text(str(cr["evidence_quote"] or cr["raw_description"] or ""))
            site = str(cr["anatomical_site"] or "00")
            site_txt = f"牙位 #{site}" if site != "00" else "全口方案"
            out_msg = f"【{verdict_zh}】{site_txt}：{cr['raw_description']}"
            if reason:
                out_msg += f"（推理依据：{reason[:120]}）"
            is_xray = str(cr["source_system"] or "").startswith(("XRAY", "IMAGING"))
            # 仅按来源编号关联。即便同患者两条清洗只差一秒，也不能据此推断血缘。
            source = str(cr["source_trace"] or cr["encounter_id"] or "")
            matched_clean = [
                tr for tr in clean_trace_by_patient.get(p_uid, [])
                if source and str(tr["trace_id"]) == source
            ]
            real_steps = [_trace_row_to_step(tr, idx) for idx, tr in enumerate(matched_clean, start=1)]
            total_ms = sum(int(s["latency_ms"]) for s in real_steps)

            interactions.append(
                {
                    "interaction_id": f"cln-{cr['event_id']}",
                    "trace_id": str(matched_clean[0]["trace_id"]) if matched_clean else str(cr["event_id"]),
                    "agent_key": "AUTO_CLEANING_AGENT",
                    "agent_name_zh": AGENT_CATALOG_META["AUTO_CLEANING_AGENT"]["agent_name_zh"],
                    "agent_role_zh": AGENT_CATALOG_META["AUTO_CLEANING_AGENT"]["role_zh"],
                    "patient_uuid": p_uid,
                    "guardrail_status": "BLOCKED" if cr["verification_status"] == "CONFLICT_PENDING" else ("WARNING" if is_conflict else "PASSED"),
                    "guardrail_summary": f"自动裁决：{verdict_zh}（置信度 {round(float(cr['confidence_score'] or 0) * 100)}%）",
                    "guardrail_flags": ["CONFLICT_ISOLATED"] if cr["verification_status"] == "CONFLICT_PENDING" else [],
                    "guardrail_flags_zh": ["发现历史冲突并已自动隔离保护主档案"] if cr["verification_status"] == "CONFLICT_PENDING" else [],
                    "input_label": "二维 X 光片解析输入" if is_xray else "原始病历脱敏片段",
                    "input_text": src_quote,
                    "output_label": "自动清洗结构化结论",
                    "output_text": out_msg,
                    "capability_tags": list(dict.fromkeys(s["tool_label_zh"] for s in real_steps))[:4]
                    or [get_tool_label_zh("clean_dental_twin_from_xray" if is_xray else "clean_clinical_exam"), "双时态冲突校验"],
                    "total_latency_ms": total_ms,
                    "created_at": _parse_dt(cr["updated_at"]).isoformat(),
                    "steps": real_steps,
                }
            )

    vault = LocalIdentityVault()
    id_map = vault.lookup_authorized_identities(
        tenant_id=tenant_id,
        patient_uuids=sorted(patient_uuids),
        name_mode=name_mode,
    )
    for it in interactions:
        it["patient_label"] = _format_patient_display(it.get("patient_uuid"), identity_map=id_map, name_mode=name_mode)

    interactions.sort(key=lambda x: x["created_at"], reverse=True)

    filtered = interactions
    if agent_filter and agent_filter.strip().upper() != "ALL":
        af = agent_filter.strip().upper()
        filtered = [
            it
            for it in filtered
            if it["agent_key"].upper() == af or af in it["agent_name_zh"].upper()
        ]
    if guardrail_only:
        filtered = [it for it in filtered if it["guardrail_status"] in ("BLOCKED", "WARNING")]
    if keyword and keyword.strip():
        kw = keyword.strip().lower()
        filtered = [
            it
            for it in filtered
            if kw in it["input_text"].lower()
            or kw in it["output_text"].lower()
            or kw in it["agent_name_zh"].lower()
            or kw in it["patient_label"].lower()
            or kw in it["trace_id"].lower()
        ]

    total = len(filtered)
    total_pages = max(1, (total + limit - 1) // limit)
    start = (page - 1) * limit
    paged = filtered[start : start + limit]

    counts_by_agent: dict[str, int] = {}
    for it in interactions:
        counts_by_agent[it["agent_key"]] = counts_by_agent.get(it["agent_key"], 0) + 1

    return {
        "status": "success",
        "total": total,
        "page": page,
        "page_size": limit,
        "total_pages": total_pages,
        "counts_by_agent": counts_by_agent,
        "items": paged,
    }


def build_real_ai_agents_summary(
    *,
    conn,
    tenant_id: str,
    include_test_agents: bool = False,
) -> tuple[list[dict[str, Any]], int]:
    """
    构建「仅包含真实 AI Agent（剔除人类后台 STAFF_CONSOLE 点击与测试脚本）」的多智能体运行画像。
    所有调用数与 P95 延迟 100% 取自真实数据库统计，绝不使用硬编码假延迟兜底。
    """
    app_names = {
        str(a["app_id"]): str(a["app_name"])
        for a in get_auth_registry().list_apps(tenant_id=tenant_id)
    }

    hidden_non_ai = int(
        conn.execute(
            """
            SELECT COUNT(DISTINCT agent_id) AS cnt
            FROM agent_audit_traces
            WHERE created_at >= NOW() - INTERVAL '24 hours'
              AND agent_id ~ %s
            """,
            (NON_AI_AGENT_SQL_REGEX,),
        ).fetchone()["cnt"]
        or 0
    )

    filter_sql = "" if include_test_agents else " AND agent_id !~ %s"
    filter_params: tuple[Any, ...] = () if include_test_agents else (NON_AI_AGENT_SQL_REGEX,)

    raw_rows = conn.execute(
        f"""
        SELECT
            agent_id,
            tool_name,
            COUNT(*) AS cnt,
            COUNT(*) FILTER (WHERE jsonb_array_length(guardrail_flags) > 0) AS blocked_cnt,
            COALESCE(PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY latency_ms), 0) AS p95_ms
        FROM agent_audit_traces
        WHERE created_at >= NOW() - INTERVAL '7 days'{filter_sql}
        GROUP BY agent_id, tool_name
        """,
        filter_params,
    ).fetchall()

    bucket: dict[str, dict[str, Any]] = {}
    for canonical_key, meta in AGENT_CATALOG_META.items():
        bucket[canonical_key] = {
            "agent_id": canonical_key,
            "agent_name_zh": meta["agent_name_zh"],
            "primary_role": meta["role_zh"],
            "description": meta["description"],
            "calls_24h": 0,
            "blocked_24h": 0,
            "p95_ms": 0.0,
            "tool_counts": {},
        }

    for r in raw_rows:
        if r["tool_name"] == "patient_directory_lookup":
            continue
        ckey, cname, crole = classify_canonical_agent(r["agent_id"], app_names)
        entry = bucket.setdefault(
            ckey,
            {
                "agent_id": ckey,
                "agent_name_zh": cname,
                "primary_role": crole,
                "description": "接入数据中台的受控外部智能体",
                "calls_24h": 0,
                "blocked_24h": 0,
                "p95_ms": 0.0,
                "tool_counts": {},
            },
        )
        entry["calls_24h"] += int(r["cnt"] or 0)
        entry["blocked_24h"] += int(r["blocked_cnt"] or 0)
        entry["p95_ms"] = max(entry["p95_ms"], round(float(r["p95_ms"] or 0.0), 1))
        tname = str(r["tool_name"])
        entry["tool_counts"][tname] = entry["tool_counts"].get(tname, 0) + int(r["cnt"] or 0)

    # 仅补充真实业务记录计数，绝不填入任何假延迟！
    with admin_connection() as aconn:
        has_consult = aconn.execute("SELECT to_regclass('clinic_consult_messages') IS NOT NULL AS ok").fetchone()["ok"]
        if has_consult:
            cs_cnt = int(
                aconn.execute(
                    "SELECT COUNT(*) AS cnt FROM clinic_consult_messages WHERE tenant_id = %s AND sender_type = 'AI_CUSTOMER_SERVICE'",
                    (tenant_id,),
                ).fetchone()["cnt"]
                or 0
            )
            if cs_cnt > 0 and bucket["CLINIC_CS_AGENT"]["calls_24h"] < cs_cnt:
                bucket["CLINIC_CS_AGENT"]["calls_24h"] = cs_cnt
                bucket["CLINIC_CS_AGENT"]["tool_counts"].setdefault("run_clinical_agent_turn", cs_cnt)

        has_img = aconn.execute("SELECT to_regclass('clinic_imaging_orders') IS NOT NULL AS ok").fetchone()["ok"]
        if has_img:
            img_cnt = int(
                aconn.execute(
                    "SELECT COUNT(*) AS cnt FROM clinic_imaging_orders WHERE tenant_id = %s",
                    (tenant_id,),
                ).fetchone()["cnt"]
                or 0
            )
            if img_cnt > 0:
                bucket["IMAGING_AI_AGENT"]["calls_24h"] = max(bucket["IMAGING_AI_AGENT"]["calls_24h"], img_cnt)
                bucket["IMAGING_AI_AGENT"]["tool_counts"].setdefault("clean_dental_twin_from_xray", img_cnt)

    cln_row = conn.execute(
        """
        SELECT
            COUNT(*) AS cnt,
            COUNT(*) FILTER (WHERE verification_status IN ('CONFLICT_PENDING', 'PENDING_REVIEW')) AS isolated_cnt
        FROM clinical_anatomical_events
        WHERE source_system IN (
            'XRAY_2D_AI_CLEANING',
            'IMAGING_XRAY_TO_3D_CLEANER',
            'CLINIC_DOCTOR_EXAM',
            'CLINIC_FEEDBACK_WORKER',
            'AGENT_CLEANER'
        )
        """
    ).fetchone()
    cln_cnt = int(cln_row["cnt"] or 0)
    cln_iso = int(cln_row["isolated_cnt"] or 0)
    if cln_cnt > 0:
        bucket["AUTO_CLEANING_AGENT"]["calls_24h"] = max(bucket["AUTO_CLEANING_AGENT"]["calls_24h"], cln_cnt)
        bucket["AUTO_CLEANING_AGENT"]["blocked_24h"] = max(bucket["AUTO_CLEANING_AGENT"]["blocked_24h"], cln_iso)
        bucket["AUTO_CLEANING_AGENT"]["tool_counts"].setdefault("clean_dental_twin_from_xray", cln_cnt)

    agents_out: list[dict[str, Any]] = []
    for entry in bucket.values():
        merged_by_label: dict[str, tuple[str, int]] = {}
        for tname, cnt in entry["tool_counts"].items():
            lbl = get_tool_label_zh(tname)
            prev_t, prev_c = merged_by_label.get(lbl, (tname, 0))
            merged_by_label[lbl] = (prev_t, prev_c + cnt)
        sorted_tools = sorted(merged_by_label.items(), key=lambda kv: kv[1][1], reverse=True)[:4]
        agents_out.append(
            {
                "agent_id": entry["agent_id"],
                "agent_name_zh": entry["agent_name_zh"],
                "primary_role": entry["primary_role"],
                "description": entry["description"],
                "calls_24h": entry["calls_24h"],
                "blocked_24h": entry["blocked_24h"],
                "p95_ms": entry["p95_ms"],
                "top_tools": [
                    {"tool_name": tname, "tool_label_zh": lbl, "count": cnt}
                    for lbl, (tname, cnt) in sorted_tools
                ],
            }
        )

    agents_out.sort(key=lambda x: x["calls_24h"], reverse=True)
    return agents_out, hidden_non_ai
