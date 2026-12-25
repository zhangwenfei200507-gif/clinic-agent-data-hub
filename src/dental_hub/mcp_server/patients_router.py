from __future__ import annotations

import json
import logging
import time
from typing import Any
from uuid import UUID, uuid4

from .clinical_labels import labels
from fastapi import APIRouter, Header, HTTPException, Query, Response

from dental_hub.config import get_settings
from dental_hub.db import tenant_connection
from dental_hub.edge_privacy.vault import LocalIdentityVault
from dental_hub.mcp_server.agent_observability import (
    format_exact_age,
)
from dental_hub.mcp_server.auth_and_quota import (
    AgentAppPrincipal,
)
from dental_hub.mcp_server.schemas import OperatorContext, OperatorRole
from dental_hub.memory import (
    RESTRICTED_VIEW_ROLES,
    _contains_restricted_keyword,
    assemble_patient_memory_bundle,
)
from dental_hub.pipelines.cleaning_decisions import profile_excerpt

from .auth_deps import resolve_verified_context,CURRENT_STAFF_PRINCIPAL
router=APIRouter()


_ANONYMOUS_OPERATOR_IDS = frozenset({"", "ANONYMOUS", "UNKNOWN", "GUEST", "NONE", "NULL", "BOT", "CRON", "SYSTEM_BOT"})


def _resolve_patient_identity_policy(
    ctx: OperatorContext,
    principal: AgentAppPrincipal | None,
) -> dict[str, Any]:
    """
    判定员工对患者身份与门店的访问策略（严格区分服务端员工会话 StaffPrincipal 与机器应用凭证 AgentAppPrincipal）：
    - 机器应用凭证（principal is not None 且无员工会话）：严禁开放员工实名访问权，一律走脱敏编号；
    - 已核验员工会话（StaffPrincipal）：按服务端授权岗位与门店决定姓名展示（DOCTOR/NURSE 完整姓名；FRONT_DESK/CONSULTANT 脱敏姓名；ADMIN 脱敏编号）；
    - 本地开发非强制鉴权测试兼容通道（无凭证无会话且合成模式）：保持兼容本地自动化测试。
    """
    settings = get_settings()
    staff_principal = CURRENT_STAFF_PRINCIPAL.get()
    role = ctx.operator_role

    # 机器应用凭证严禁获取员工实名患者访问权！
    if principal is not None and staff_principal is None:
        return {
            "name_mode": "NONE",
            "identity_mode": "DEIDENTIFIED_CODE",
            "allow_name_search": False,
            "branch_scope": "BOUND",
            "clinical_scope": "FULL" if role in ("ADMIN", "DOCTOR", "NURSE", "SYSTEM") else "TRIAGE_REDACTED",
            "staff_identity_verified": False,
            "policy_note": "应用集成凭证视图：机器凭证无员工实名访问权，仅返回稳定脱敏编号",
        }

    if staff_principal is not None:
        has_bound_staff_identity = True
    else:
        op_id = (ctx.operator_id or "").strip()
        has_bound_staff_identity = (
            settings.is_synthetic_mode
            and not settings.gateway_auth_required
            and len(op_id) >= 2
            and op_id.upper() not in _ANONYMOUS_OPERATOR_IDS
        )

    if role in ("DOCTOR", "NURSE") and has_bound_staff_identity:
        return {
            "name_mode": "FULL",
            "identity_mode": "FULL_NAME",
            "allow_name_search": True,
            "branch_scope": "BOUND",
            "clinical_scope": "FULL",
            "staff_identity_verified": True,
            "policy_note": "接诊医护授权视图：当前授权门店范围内可按姓名或病历号查找并核对完整姓名",
        }
    if role in ("FRONT_DESK", "CONSULTANT") and has_bound_staff_identity:
        return {
            "name_mode": "MASKED",
            "identity_mode": "MASKED_NAME",
            "allow_name_search": True,
            "branch_scope": "BOUND",
            "clinical_scope": "TRIAGE_REDACTED",
            "staff_identity_verified": True,
            "policy_note": "分诊预约受限视图：当前授权门店范围内按脱敏姓名与病历号尾号核对，敏感病史已自动裁剪",
        }
    return {
        "name_mode": "NONE",
        "identity_mode": "DEIDENTIFIED_CODE",
        "allow_name_search": False,
        "branch_scope": "ALL_TENANT" if role in ("ADMIN", "SYSTEM") else "BOUND",
        "clinical_scope": "FULL" if role in ("ADMIN", "SYSTEM") else "TRIAGE_REDACTED",
        "staff_identity_verified": has_bound_staff_identity,
        "policy_note": "数据治理/运维脱敏视图：默认展示稳定脱敏编号（虚拟患者显示 VP-xxx），不展示明文姓名",
    }


def _apply_no_store_identity_headers(response: Response) -> None:
    """身份与患者档案响应严格禁用共享缓存与代理缓存。"""
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, private"
    response.headers["Pragma"] = "no-cache"
    response.headers["Vary"] = "X-Operator-Role, X-Operator-Id, X-Branch-Id, X-Tenant-Id"


def _format_stable_patient_code(patient_uuid: str, source_patient_id: str | None, is_synthetic: bool) -> str:
    """生成稳定脱敏显示编号：虚拟患者沿用既有 VP-xxx，其余使用 PT-<8位大写UUID前缀>。"""
    if source_patient_id and source_patient_id.strip().upper().startswith("VP-"):
        return source_patient_id.strip().upper()
    if is_synthetic and source_patient_id and source_patient_id.strip():
        return source_patient_id.strip()
    return f"PT-{patient_uuid[:8].upper()}"


def _count_authorized_alerts(
    *,
    allergies: list[Any],
    systemic_conditions: list[Any],
    clinical_alerts: list[Any],
    operator_role: str,
) -> int:
    """计算按角色权限裁剪后的警示总数（前台/咨询师不把 RESTRICTED 敏感病史计入，防止侧信道泄露）。"""
    if operator_role in RESTRICTED_VIEW_ROLES:
        safe_alerts = [a for a in (clinical_alerts or []) if not _contains_restricted_keyword(json.dumps(a, ensure_ascii=False))]
        safe_allergies = [a for a in (allergies or []) if not _contains_restricted_keyword(json.dumps(a, ensure_ascii=False))]
        return len(safe_alerts) + len(safe_allergies)
    return len(clinical_alerts or []) + len(allergies or [])


def _write_patient_identity_audit(
    *,
    ctx: OperatorContext,
    tool_name: str,
    purpose: str,
    target_patient_uuid: str | None,
    result_status: str,
    identity_mode: str,
    result_count: int,
    has_keyword: bool = False,
    name_search_used: bool = False,
    branch_filter: str | None = None,
    lifecycle_stage: str | None = None,
    guardrail_flags: list[str] | None = None,
    latency_ms: int = 0,
) -> None:
    """
    记录患者身份查询/档案查看最小审计日志：
    仅记录查询人、角色、用途、目标标识、结果状态与脱敏统计，严禁记录姓名搜索词与任何返回明文！
    """
    try:
        trace_uuid = UUID(ctx.trace_id)
    except ValueError:
        trace_uuid = uuid4()

    safe_input = {
        "purpose": purpose,
        "target_patient_uuid": target_patient_uuid,
        "has_keyword": bool(has_keyword),
        "name_search_used": bool(name_search_used),
        "branch_filter": branch_filter,
        "lifecycle_stage": lifecycle_stage,
    }
    safe_output = {
        "result_status": result_status,
        "identity_mode": identity_mode,
        "result_count": int(result_count),
        "target_patient_uuid": target_patient_uuid,
    }
    try:
        with tenant_connection(ctx.tenant_id) as conn:
            conn.execute(
                """
                INSERT INTO agent_audit_traces (
                    trace_id, tenant_id, branch_id, operator_id, operator_role,
                    agent_id, tool_name, tool_input, tool_output_snapshot,
                    guardrail_flags, latency_ms,
                    transport, version_source, validation_outcome, actual_native_engine
                ) VALUES (
                    %s, %s, %s, %s, %s,
                    %s, %s, %s::jsonb, %s::jsonb,
                    %s::jsonb, %s,
                    'rest_http', 'absent', 'accepted', 'not_invoked'
                )
                """,
                (
                    trace_uuid,
                    ctx.tenant_id,
                    ctx.branch_id,
                    ctx.operator_id,
                    ctx.operator_role,
                    ctx.agent_id,
                    tool_name,
                    json.dumps(safe_input, ensure_ascii=False),
                    json.dumps(safe_output, ensure_ascii=False),
                    json.dumps(sorted(set(guardrail_flags or [])), ensure_ascii=False),
                    max(0, int(latency_ms)),
                ),
            )
    except Exception:
        logging.getLogger(__name__).error("档案访问审计失败 trace_id=%s",ctx.trace_id)


@router.get("/governance/patients", tags=["患者档案目录"])
def list_desensitized_patients(
    response: Response,
    branch_id: str | None = Query(default=None, max_length=64),
    lifecycle_stage: str | None = Query(default=None, max_length=24),
    keyword: str | None = Query(default=None, max_length=100),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=24, ge=1, le=120),
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: OperatorRole | None = Header(default=None, alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_agent_id: str = Header(default="HTTP_OPS_CLIENT", alias="X-Agent-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    """
    轻量患者目录接口：
    - 仅返回识别患者与分诊所需字段（不含完整过敏史、全身基础病、警示明细、照护计划与 L1 摘要）；
    - 按员工身份与角色授权决定姓名展示策略与门店访问边界；
    - 响应禁用共享缓存（Cache-Control: no-store），审计日志绝不记录搜索词或明文姓名。
    """
    ctx, principal = resolve_verified_context(
        response=response,
        x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,
        x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,
        x_agent_id=x_agent_id,
        x_api_key=x_api_key,
        authorization=authorization,
        allowed_roles=frozenset({"ADMIN", "DOCTOR", "NURSE", "FRONT_DESK", "CONSULTANT", "SYSTEM"}),
        require_mfa=True,
        mfa_operation="patients:list",
    )
    return _query_list_desensitized_patients(ctx,principal,response,keyword,page,limit,branch_id,lifecycle_stage)


def _query_list_desensitized_patients(ctx,principal,response,keyword,page,limit,branch_id,lifecycle_stage):
    t0=time.perf_counter()
    _apply_no_store_identity_headers(response)
    policy = _resolve_patient_identity_policy(ctx, principal)

    clean_branch_filter = branch_id.strip() if (branch_id and branch_id.strip() and branch_id.strip().upper() != "ALL") else None
    clean_stage_filter = lifecycle_stage.strip().upper() if (lifecycle_stage and lifecycle_stage.strip() and lifecycle_stage.strip().upper() != "ALL") else None
    clean_keyword = keyword.strip() if (keyword and keyword.strip()) else None

    # 门店授权边界校验：绑定门店角色仅能查看所属门店记录
    out_of_branch_scope = (
        policy["branch_scope"] == "BOUND"
        and clean_branch_filter is not None
        and clean_branch_filter != ctx.branch_id
    )

    offset = (page - 1) * limit
    vault = LocalIdentityVault()
    matched_vault_uuids: list[str] = []
    if clean_keyword and not out_of_branch_scope:
        matched_vault_uuids = vault.search_patient_uuids_by_identity(
            tenant_id=ctx.tenant_id,
            query=clean_keyword,
            allow_name_search=policy["allow_name_search"],
        )

    with tenant_connection(ctx.tenant_id) as conn:
        if policy["branch_scope"] == "ALL_TENANT":
            branch_rows = conn.execute(
                """
                SELECT DISTINCT primary_branch_id
                FROM patient_master_index
                WHERE is_deleted = FALSE AND primary_branch_id IS NOT NULL
                ORDER BY primary_branch_id ASC
                """
            ).fetchall()
            available_branches = [str(r["primary_branch_id"]) for r in branch_rows if r["primary_branch_id"]]
            if ctx.branch_id and ctx.branch_id not in available_branches:
                available_branches.append(ctx.branch_id)
                available_branches.sort()
        else:
            available_branches = [ctx.branch_id]

        if out_of_branch_scope:
            total = 0
            rows: list[dict[str, Any]] = []
        else:
            where_parts = ["p.is_deleted = FALSE"]
            filter_params: list[Any] = []

            if policy["branch_scope"] == "BOUND":
                where_parts.append("p.primary_branch_id = %s")
                filter_params.append(ctx.branch_id)
            elif clean_branch_filter:
                where_parts.append("p.primary_branch_id = %s")
                filter_params.append(clean_branch_filter)

            if clean_stage_filter:
                where_parts.append("p.lifecycle_stage = %s")
                filter_params.append(clean_stage_filter)

            if clean_keyword:
                kw_clauses: list[str] = []
                # 支持按稳定脱敏编号 PT-XXXXXXXX 或 UUID 子串定位（绝不搜索临床 L1 摘要）
                uuid_probe = clean_keyword[3:] if clean_keyword.upper().startswith("PT-") and len(clean_keyword) > 3 else clean_keyword
                kw_clauses.append("p.patient_uuid::text ILIKE %s")
                filter_params.append(f"%{uuid_probe}%")
                if matched_vault_uuids:
                    kw_clauses.append("p.patient_uuid::text = ANY(%s)")
                    filter_params.append(matched_vault_uuids)
                where_parts.append(f"({' OR '.join(kw_clauses)})")

            where_sql = " AND ".join(where_parts)

            total = int(
                conn.execute(
                    f"SELECT COUNT(*) AS cnt FROM patient_master_index p WHERE {where_sql}",
                    tuple(filter_params),
                ).fetchone()["cnt"]
                or 0
            )

            rows = conn.execute(
                f"""
                SELECT
                    p.patient_uuid,
                    p.primary_branch_id,
                    p.age_group,
                    p.age_months,
                    p.gender,
                    p.lifecycle_stage,
                    p.storage_tier,
                    p.is_synthetic,
                    p.allergies,
                    p.systemic_conditions,
                    p.clinical_alerts,
                    p.updated_at,
                    lv.last_visit_date
                FROM patient_master_index p
                LEFT JOIN LATERAL (
                    SELECT MAX(e.encounter_date) AS last_visit_date
                    FROM clinical_anatomical_events e
                    WHERE e.patient_uuid = p.patient_uuid
                      AND e.verification_status IN ('VERIFIED', 'EXTRACTED')
                ) lv ON TRUE
                WHERE {where_sql}
                ORDER BY lv.last_visit_date DESC NULLS LAST, p.updated_at DESC, p.patient_uuid ASC
                LIMIT %s OFFSET %s
                """,
                tuple(filter_params + [limit, offset]),
            ).fetchall()

    page_uuids = [str(r["patient_uuid"]) for r in rows]
    identity_map = vault.lookup_authorized_identities(
        tenant_id=ctx.tenant_id,
        patient_uuids=page_uuids,
        name_mode=policy["name_mode"],
    )

    items: list[dict[str, Any]] = []
    for r in rows:
        uid = str(r["patient_uuid"])
        is_syn = bool(r["is_synthetic"])
        id_info = identity_map.get(uid) or {}
        src_pid = id_info.get("source_patient_id")
        mrn_tail = id_info.get("mrn_tail")
        id_status = id_info.get("identity_status") or "PENDING_VERIFICATION"
        stable_code = _format_stable_patient_code(uid, src_pid, is_syn)

        if policy["name_mode"] in ("FULL", "MASKED") and id_info.get("display_name"):
            display_label = str(id_info["display_name"])
        else:
            display_label = stable_code

        alert_count = _count_authorized_alerts(
            allergies=list(r["allergies"] or []),
            systemic_conditions=list(r["systemic_conditions"] or []),
            clinical_alerts=list(r["clinical_alerts"] or []),
            operator_role=ctx.operator_role,
        )
        age_years, age_display = format_exact_age(r["age_months"], r["age_group"])
        items.append(
            {
                "patient_uuid": uid,
                "display_label": display_label,
                "stable_code": stable_code,
                "mrn_tail": mrn_tail,
                "source_patient_id": src_pid,
                "identity_status": id_status,
                "identity_mode": policy["identity_mode"],
                "is_synthetic": is_syn,
                "branch_id": r["primary_branch_id"] or ctx.branch_id,
                "age_group": r["age_group"],
                "age_months": r["age_months"],
                "age_years": age_years,
                "age_display": age_display,
                "gender": r["gender"],
                "lifecycle_stage": r["lifecycle_stage"],
                "storage_tier": r["storage_tier"],
                "last_visit_date": r["last_visit_date"].isoformat() if r["last_visit_date"] else None,
                "alert_count": alert_count,
                "updated_at": r["updated_at"].isoformat() if r["updated_at"] else None,
            }
        )

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    result_status = "EMPTY_OUT_OF_BRANCH_SCOPE" if out_of_branch_scope else ("SUCCESS" if items else "EMPTY")
    _write_patient_identity_audit(
        ctx=ctx,
        tool_name="patient_directory_lookup",
        purpose="PATIENT_DIRECTORY_LOOKUP",
        target_patient_uuid=None,
        result_status=result_status,
        identity_mode=policy["identity_mode"],
        result_count=len(items),
        has_keyword=bool(clean_keyword),
        name_search_used=bool(clean_keyword and policy["allow_name_search"]),
        branch_filter=clean_branch_filter,
        lifecycle_stage=clean_stage_filter,
        guardrail_flags=["OUT_OF_BRANCH_SCOPE"] if out_of_branch_scope else [],
        latency_ms=elapsed_ms,
    )

    total_pages = max(1, (total + limit - 1) // limit)
    return labels({
        "status": "success",
        "count": len(items),
        "total": total,
        "page": page,
        "page_size": limit,
        "total_pages": total_pages,
        "access_policy": {
            "identity_mode": policy["identity_mode"],
            "allow_name_search": policy["allow_name_search"],
            "branch_scope": policy["branch_scope"],
            "authorized_branches": available_branches,
            "clinical_scope": policy["clinical_scope"],
            "policy_note": policy["policy_note"],
        },
        "available_branches": available_branches,
        "items": items,
    })


@router.get("/governance/patients/{patient_uuid}", tags=["患者档案目录"])
def get_patient_detail(
    patient_uuid: UUID,
    response: Response,
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: OperatorRole | None = Header(default=None, alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_agent_id: str = Header(default="HTTP_OPS_CLIENT", alias="X-Agent-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    """
    按对象与用途授权加载单患者档案详情（概览 / 就诊记录 / 临床警示 + 技术信息区）：
    - 与患者目录执行完全一致的租户、门店、角色对象授权；
    - 前台/咨询师自动走 RBAC 敏感病史裁剪；
    - 响应禁用共享缓存（Cache-Control: no-store），审计绝不落明文 PII。
    """
    t0 = time.perf_counter()
    ctx, principal = resolve_verified_context(
        response=response,
        x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,
        x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,
        x_agent_id=x_agent_id,
        x_api_key=x_api_key,
        authorization=authorization,
        allowed_roles=frozenset({"ADMIN", "DOCTOR", "NURSE", "FRONT_DESK", "CONSULTANT", "SYSTEM"}),
        require_mfa=True,
        mfa_operation="patients:detail",
    )
    _apply_no_store_identity_headers(response)
    policy = _resolve_patient_identity_policy(ctx, principal)
    p_uid = str(patient_uuid)

    with tenant_connection(ctx.tenant_id) as conn:
        pmi = conn.execute(
            """
            SELECT
                patient_uuid, primary_branch_id, age_group, age_months, gender,
                lifecycle_stage, storage_tier, is_synthetic, l1_summary_version, updated_at
            FROM patient_master_index
            WHERE patient_uuid = %s AND is_deleted = FALSE
            """,
            (p_uid,),
        ).fetchone()

        if not pmi:
            _write_patient_identity_audit(
                ctx=ctx,
                tool_name="patient_detail_view",
                purpose="PATIENT_DETAIL_VIEW",
                target_patient_uuid=p_uid,
                result_status="NOT_FOUND",
                identity_mode=policy["identity_mode"],
                result_count=0,
                latency_ms=int((time.perf_counter() - t0) * 1000),
            )
            raise HTTPException(
                status_code=404,
                detail={"status": "not_found", "error_code": "PATIENT_NOT_FOUND", "message": "未找到对应患者档案或该档案已注销"},
            )

        patient_branch = pmi["primary_branch_id"] or ctx.branch_id
        if policy["branch_scope"] == "BOUND" and patient_branch != ctx.branch_id:
            _write_patient_identity_audit(
                ctx=ctx,
                tool_name="patient_detail_view",
                purpose="PATIENT_DETAIL_VIEW",
                target_patient_uuid=p_uid,
                result_status="DENIED_BRANCH_SCOPE",
                identity_mode=policy["identity_mode"],
                result_count=0,
                branch_filter=patient_branch,
                guardrail_flags=["PATIENT_BRANCH_FORBIDDEN"],
                latency_ms=int((time.perf_counter() - t0) * 1000),
            )
            raise HTTPException(
                status_code=403,
                detail={
                    "status": "denied",
                    "error_code": "PATIENT_BRANCH_FORBIDDEN",
                    "message": f"当前员工仅授权访问门店 {ctx.branch_id} 范围内的患者档案，无权查看跨门店档案",
                },
            )

        fees = None
        if CURRENT_STAFF_PRINCIPAL.get() and ctx.operator_role == 'ADMIN':
            fees = conn.execute("""SELECT encounter_id,updated_at,total,paid,due FROM patient_bill_summary
                WHERE tenant_id=%s AND branch_id=%s AND patient_uuid=%s ORDER BY updated_at DESC""",
                (ctx.tenant_id,ctx.branch_id,p_uid)).fetchall()
        excerpt = None
        if CURRENT_STAFF_PRINCIPAL.get() and ctx.operator_role in {"ADMIN","DOCTOR"}:
            excerpt = profile_excerpt(conn, ctx.tenant_id,ctx.branch_id,p_uid)
        visit_rows = conn.execute(
            """
            SELECT
                e.event_id, e.branch_id, e.encounter_id, e.encounter_date, e.attending_doctor_id,
                e.anatomical_site, e.event_type, e.standard_code, e.raw_description,
                e.structured_attributes, e.sensitivity_level, e.confidence_score,
                e.verification_status, e.verified_by_billing, e.verified_by_doctor,
                l.raw_id
            FROM clinical_anatomical_events e
            LEFT JOIN LATERAL (
                SELECT raw_id
                FROM data_lineage_links
                WHERE target_table = 'clinical_anatomical_events'
                  AND target_record_id = e.event_id
                LIMIT 1
            ) l ON TRUE
            WHERE e.patient_uuid = %s
              AND e.verification_status IN ('VERIFIED', 'EXTRACTED', 'PENDING_REVIEW', 'CONFLICT_PENDING')
            ORDER BY e.encounter_date DESC, e.created_at DESC
            LIMIT 30
            """,
            (p_uid,),
        ).fetchall()

    bundle = assemble_patient_memory_bundle(
        tenant_id=ctx.tenant_id,
        patient_uuid=p_uid,
        operator_role=ctx.operator_role,
        recent_limit=10,
    )
    l1 = bundle.get("l1_profile") or {}
    rbac_audit = bundle.get("rbac_audit") or {"rbac_redacted": False, "redacted_items_count": 0}
    is_restricted_role = ctx.operator_role in RESTRICTED_VIEW_ROLES

    visits: list[dict[str, Any]] = []
    redacted_visits = 0
    for vr in visit_rows:
        desc = str(vr["raw_description"] or "")
        is_sensitive_ev = str(vr["sensitivity_level"] or "NORMAL").upper() == "RESTRICTED" or _contains_restricted_keyword(desc)
        if is_restricted_role and is_sensitive_ev:
            redacted_visits += 1
            continue
        visits.append(
            {
                "event_id": str(vr["event_id"]),
                "branch_id": vr["branch_id"],
                "encounter_id": vr["encounter_id"],
                "encounter_date": vr["encounter_date"].isoformat() if vr["encounter_date"] else None,
                "attending_doctor_id": vr["attending_doctor_id"],
                "anatomical_site": vr["anatomical_site"],
                "event_type": vr["event_type"],
                "standard_code": vr["standard_code"],
                "description": (
                    f"{vr['event_type']}（牙位 {vr['anatomical_site']}，详细临床记录仅对接诊医护开放）"
                    if is_restricted_role and vr["event_type"] == "DIAGNOSIS"
                    else desc
                ),
                "confidence_score": float(vr["confidence_score"] or 0.0),
                "verification_status": vr["verification_status"],
                "verified_by_billing": bool(vr["verified_by_billing"]),
                "verified_by_doctor": bool(vr["verified_by_doctor"]),
                "citation": f"[依据: event:{str(vr['event_id'])[:8]} | raw:{str(vr['raw_id'])[:8] if vr['raw_id'] else 'unknown'}]",
            }
        )

    vault = LocalIdentityVault()
    id_info = vault.lookup_authorized_identities(
        tenant_id=ctx.tenant_id,
        patient_uuids=[p_uid],
        name_mode=policy["name_mode"],
    ).get(p_uid) or {}
    is_syn = bool(pmi["is_synthetic"])
    src_pid = id_info.get("source_patient_id")
    stable_code = _format_stable_patient_code(p_uid, src_pid, is_syn)
    if policy["name_mode"] in ("FULL", "MASKED") and id_info.get("display_name"):
        display_label = str(id_info["display_name"])
    else:
        display_label = stable_code

    last_visit_date = visits[0]["encounter_date"] if visits else None
    allergies = list(l1.get("allergies") or [])
    systemic_conditions = list(l1.get("systemic_conditions") or [])
    clinical_alerts = list(l1.get("clinical_alerts") or [])
    alert_count = len(clinical_alerts) + len(allergies)

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    _write_patient_identity_audit(
        ctx=ctx,
        tool_name="patient_detail_view",
        purpose="PATIENT_DETAIL_VIEW",
        target_patient_uuid=p_uid,
        result_status="SUCCESS",
        identity_mode=policy["identity_mode"],
        result_count=1,
        branch_filter=patient_branch,
        guardrail_flags=["RBAC_RESTRICTED_REDACTED"] if (rbac_audit.get("rbac_redacted") or redacted_visits > 0) else [],
        latency_ms=elapsed_ms,
    )

    return labels({
        "status": "success",
        "access_policy": {
            "identity_mode": policy["identity_mode"],
            "allow_name_search": policy["allow_name_search"],
            "branch_scope": policy["branch_scope"],
            "clinical_scope": policy["clinical_scope"],
            "policy_note": policy["policy_note"],
        },
        "identity": {
            "patient_uuid": p_uid,
            "display_label": display_label,
            "stable_code": stable_code,
            "mrn_tail": id_info.get("mrn_tail"),
            "source_patient_id": src_pid,
            "source_system": id_info.get("source_system"),
            "alias_codes": list(id_info.get("alias_codes") or []),
            "identity_status": id_info.get("identity_status") or "PENDING_VERIFICATION",
            "identity_mode": policy["identity_mode"],
            "is_synthetic": is_syn,
            "branch_id": patient_branch,
            "age_group": pmi["age_group"],
            "age_months": pmi["age_months"],
            "age_years": format_exact_age(pmi["age_months"], pmi["age_group"])[0],
            "age_display": format_exact_age(pmi["age_months"], pmi["age_group"])[1],
            "gender": pmi["gender"],
            "lifecycle_stage": pmi["lifecycle_stage"],
            "storage_tier": pmi["storage_tier"],
            "last_visit_date": last_visit_date,
            "updated_at": pmi["updated_at"].isoformat() if pmi["updated_at"] else None,
        },
        **({"fees":fees} if fees is not None else {}),
        "overview": {
            "latest_report": excerpt,
            "l1_profile_summary": l1.get("l1_profile_summary") or "",
            "active_care_plans": list(l1.get("active_care_plans") or []),
            "upcoming_appointments": list(bundle.get("l2_upcoming_appointments") or []),
            "l1_cache_hit": bool(bundle.get("l1_cache_hit", False)),
            "assembly_latency_ms": bundle.get("assembly_latency_ms"),
        },
        "visits": {
            "total": len(visits),
            "redacted_count": redacted_visits,
            "items": visits,
        },
        "alerts": {
            "alert_count": alert_count,
            "allergies": allergies,
            "systemic_conditions": systemic_conditions,
            "clinical_alerts": clinical_alerts,
            "rbac_redacted": bool(rbac_audit.get("rbac_redacted") or redacted_visits > 0),
            "redacted_items_count": int(rbac_audit.get("redacted_items_count") or 0) + redacted_visits,
        },
        "technical": {
            "patient_uuid": p_uid,
            "storage_tier": pmi["storage_tier"],
            "l1_summary_version": int(pmi["l1_summary_version"] or 1),
            "source_system": id_info.get("source_system") or "UNMAPPED",
            "source_patient_id": src_pid,
            "is_synthetic": is_syn,
            "updated_at": pmi["updated_at"].isoformat() if pmi["updated_at"] else None,
        },
    })
