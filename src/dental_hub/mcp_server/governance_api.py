from __future__ import annotations
"""中台路由组合与按当前员工权限进行的一次性全局检索。"""
from .schemas import labels
from fastapi import APIRouter, Header, Query, Response
from .auth_and_quota import CURRENT_STAFF_PRINCIPAL as CURRENT_STAFF_PRINCIPAL, resolve_verified_context
from . import knowledge_router, patients_router, cleaning_router
from .schemas import OperatorRole
from .knowledge_router import _chunk_online_document as _chunk_online_document

router = APIRouter()
for module in (knowledge_router,patients_router,cleaning_router):
    router.include_router(module.router)


@router.get("/governance/search")
def search(response:Response,q:str=Query(min_length=2,max_length=100),
           x_operator_id:str|None=Header(None),x_operator_role:OperatorRole|None=Header(None),
           x_agent_id:str=Header("GLOBAL_SEARCH"), x_tenant_id:str|None=Header(None),
           x_branch_id:str|None=Header(None), x_api_key:str|None=Header(None),authorization:str|None=Header(None)):
    ctx, principal=resolve_verified_context(response=response,x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,x_agent_id=x_agent_id,x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,x_api_key=x_api_key,authorization=authorization,
        allowed_roles=frozenset({"ADMIN","DOCTOR","FRONT_DESK","SYSTEM"}),require_mfa=True,
        mfa_operation="patients:list")
    if len(q.strip())<2:
        from fastapi import HTTPException
        raise HTTPException(422,"请输入至少两个字符")
    args=(ctx,principal,response,q.strip(),1,5)
    patients=patients_router._query_list_desensitized_patients(*args,ctx.branch_id,None)
    knowledge=knowledge_router._query_list_knowledge_chunks(*args,None,None)
    dictionary=knowledge_router._query_list_golden_dictionaries(*args,None)
    records=[]
    if ctx.operator_role in {"ADMIN","DOCTOR","SYSTEM"}:
        records=cleaning_router._query_get_cleaning_feed(*args,None)["items"]
    return labels({"patients":patients["items"],"knowledge":[{"doc_title":row["doc_title"]} for row in knowledge["items"]],
            "dictionary":dictionary["items"],"cleaning":[{"event_id":row["event_id"],"event_type":row["event_type"],
            "encounter_date":row["encounter_date"]} for row in records],
            "hint":"" if patients["access_policy"]["allow_name_search"] else "当前为脱敏视图，请使用患者编码检索档案。"})

# --- Merged from apps_router.py ---
from typing import Any

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from dental_hub.mcp_server.auth_and_quota import (
    GatewayAuthError,
    get_auth_registry,
)

class RegisterAppRequest(BaseModel):
    app_id: str = Field(..., min_length=2, max_length=64, pattern=r"^[A-Za-z0-9_\-]+$")
    app_name: str = Field(..., min_length=1, max_length=128)
    allowed_roles: list[OperatorRole] = Field(..., min_length=1)
    allowed_tools: list[str] | None = None
    rate_limit_per_minute: int = Field(default=120, ge=1, le=10000)


class IssueTokenRequest(BaseModel):
    expires_in_seconds: int = Field(default=3600, ge=60, le=86400)


@router.get("/governance/apps", tags=["多应用凭证与鉴权"])
def list_registered_apps(
    response: Response,
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: OperatorRole | None = Header(default=None, alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_agent_id: str = Header(default="HTTP_ADMIN_CLIENT", alias="X-Agent-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    ctx, _ = resolve_verified_context(
        response=response,
        x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,
        x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,
        x_agent_id=x_agent_id,
        x_api_key=x_api_key,
        authorization=authorization,
        allowed_roles=frozenset({"ADMIN"}),
        require_mfa=True,
        mfa_operation="apps:list",
    )
    apps = get_auth_registry().list_apps(tenant_id=ctx.tenant_id)
    return {"status": "success", "count": len(apps), "apps": apps}


@router.post("/governance/apps", tags=["多应用凭证与鉴权"])
def register_agent_app(
    body: RegisterAppRequest,
    response: Response,
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: OperatorRole | None = Header(default=None, alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_agent_id: str = Header(default="HTTP_ADMIN_CLIENT", alias="X-Agent-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    ctx, _ = resolve_verified_context(
        response=response,
        x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,
        x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,
        x_agent_id=x_agent_id,
        x_api_key=x_api_key,
        authorization=authorization,
        allowed_roles=frozenset({"ADMIN"}),
        require_mfa=True,
        mfa_operation="apps:register",
    )
    created = get_auth_registry().register_app(
        app_id=body.app_id,
        app_name=body.app_name,
        tenant_id=ctx.tenant_id,
        branch_id=ctx.branch_id,
        allowed_roles=list(body.allowed_roles),
        allowed_tools=body.allowed_tools,
        rate_limit_per_minute=body.rate_limit_per_minute,
    )
    return {"status": "success", "app": created}


@router.post("/governance/apps/{app_id}/token", tags=["多应用凭证与鉴权"])
def issue_app_jwt_token(
    app_id: str,
    body: IssueTokenRequest,
    response: Response,
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: OperatorRole | None = Header(default=None, alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_agent_id: str = Header(default="HTTP_ADMIN_CLIENT", alias="X-Agent-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    resolve_verified_context(
        response=response,
        x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,
        x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,
        x_agent_id=x_agent_id,
        x_api_key=x_api_key,
        authorization=authorization,
        allowed_roles=frozenset({"ADMIN"}),
        require_mfa=True,
        mfa_operation="apps:issue_token",
    )
    try:
        token = get_auth_registry().issue_jwt(app_id=app_id, expires_in_seconds=body.expires_in_seconds)
    except GatewayAuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"error_code": exc.code, "message": exc.message}) from exc
    return {"status": "success", "app_id": app_id, "token_type": "Bearer", "access_token": token, "expires_in": body.expires_in_seconds}


@router.delete("/governance/apps/{app_id}", tags=["多应用凭证与鉴权"])
def revoke_agent_app(
    app_id: str,
    response: Response,
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: OperatorRole | None = Header(default=None, alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_agent_id: str = Header(default="HTTP_ADMIN_CLIENT", alias="X-Agent-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    resolve_verified_context(
        response=response,
        x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,
        x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,
        x_agent_id=x_agent_id,
        x_api_key=x_api_key,
        authorization=authorization,
        allowed_roles=frozenset({"ADMIN"}),
        require_mfa=True,
        mfa_operation="apps:revoke",
    )
    if not get_auth_registry().revoke_app(app_id):
        raise HTTPException(status_code=404, detail={"error_code": "APP_NOT_FOUND", "message": f"未找到应用: {app_id}"})
    return {"status": "success", "app_id": app_id, "revoked": True}


# --- Merged from metrics_router.py ---
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Header, Query
from pydantic import BaseModel, Field

from dental_hub.config import business_today_iso
from dental_hub.db import admin_connection, tenant_connection
from dental_hub.mcp_server.agent_observability import (
    NON_AI_AGENT_SQL_REGEX,
    build_agent_interactions,
    build_mcp_control_plane_and_rust_metrics,
    build_real_ai_agents_summary,
    observed_timing,
)
from dental_hub.pipelines.incremental_scheduler import (
    IncrementalSyncScheduler,
    WatermarkStore,
    enqueue_raw_clinical_record,
)

from .patients_router import _resolve_patient_identity_policy
@router.get('/governance/outpatient-metrics', tags=['诊所门诊治理'])
def outpatient_metrics(response: Response, days: int = Query(30,ge=1,le=90)) -> dict[str, Any]:
    ctx, _ = resolve_verified_context(response=response,allowed_roles=frozenset({'ADMIN','DOCTOR'}),
                                      require_mfa=True,mfa_operation='outpatient:metrics')
    if CURRENT_STAFF_PRINCIPAL.get() is None:
        raise HTTPException(403,'请使用授权员工会话')
    response.headers['Cache-Control'] = 'no-store'
    with tenant_connection(ctx.tenant_id) as conn:
        configured = conn.execute("SELECT to_regprocedure('clinic_outpatient_metrics(text,integer)') IS NOT NULL AS ready").fetchone()
        if not configured['ready']:
            return {'status':'NOT_CONNECTED','metrics':None}
        metrics = conn.execute('SELECT clinic_outpatient_metrics(%s,%s) AS value',(ctx.branch_id,days)).fetchone()['value']
    return {'status':'CONNECTED','metrics':metrics,'window_days':days}


class RawFeedEnqueueRequest(BaseModel):
    patient_uuid: UUID
    raw_text: str = Field(..., min_length=1, max_length=3000)
    speaker_role: Literal["DOCTOR", "PATIENT", "CLINIC_STAFF"] = "DOCTOR"
    source_system: str = Field(default="RAW_FEED_PLATFORM_API", pattern=r"^RAW_FEED_[A-Z0-9_]+$")
    interaction_date: str = Field(default_factory=business_today_iso, pattern=r"^\d{4}-\d{2}-\d{2}$")
    doctor_id: str | None = None


@router.get("/metrics/overview", tags=["平台可观测与质控"])
def metrics_overview(
    response: Response,
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: OperatorRole | None = Header(default=None, alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_agent_id: str = Header(default="HTTP_OPS_CLIENT", alias="X-Agent-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    ctx, _ = resolve_verified_context(
        response=response,
        x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,
        x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,
        x_agent_id=x_agent_id,
        x_api_key=x_api_key,
        authorization=authorization,
        allowed_roles=frozenset({"ADMIN", "DOCTOR", "SYSTEM"}),
    )
    with tenant_connection(ctx.tenant_id) as conn:
        lifecycle_rows = conn.execute(
            """
            SELECT lifecycle_stage, COUNT(*) AS cnt
            FROM patient_master_index
            GROUP BY lifecycle_stage
            """
        ).fetchall()
        kb_row = conn.execute(
            """
            SELECT
                COUNT(*) AS total_chunks,
                COUNT(*) FILTER (WHERE embedding IS NOT NULL AND (metadata->>'embedding_dim')::int = 1024) AS semantic_1024_chunks
            FROM medical_knowledge_chunks
            WHERE is_active = TRUE
            """
        ).fetchone()
        dict_cnt = conn.execute(
            "SELECT COUNT(*) AS cnt FROM specialty_dictionaries WHERE is_active = TRUE"
        ).fetchone()["cnt"]
        ev_rows = conn.execute(
            """
            SELECT verification_status, COUNT(*) AS cnt
            FROM clinical_anatomical_events
            GROUP BY verification_status
            """
        ).fetchall()
        draft_rows = conn.execute(
            """
            SELECT status, COUNT(*) AS cnt
            FROM agent_action_drafts
            GROUP BY status
            """
        ).fetchall()
        audit_row = conn.execute(
            """
            SELECT
                COUNT(*) AS calls_24h,
                COUNT(*) FILTER (WHERE jsonb_array_length(guardrail_flags) > 0) AS guardrail_triggered_24h,
                COALESCE(ROUND(AVG(latency_ms)::numeric, 2), 0) AS avg_latency_ms,
                COALESCE(PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY latency_ms), 0) AS p95_latency_ms
            FROM agent_audit_traces
            WHERE created_at >= NOW() - INTERVAL '24 hours'
              AND agent_id !~ %s
            """,
            (NON_AI_AGENT_SQL_REGEX,),
        ).fetchone()
        mcp_control_plane, rust_kernel = build_mcp_control_plane_and_rust_metrics(conn)

    total_chunks = int(kb_row["total_chunks"] or 0)
    sem_chunks = int(kb_row["semantic_1024_chunks"] or 0)
    calls_24h = int(audit_row["calls_24h"] or 0)
    guard_24h = int(audit_row["guardrail_triggered_24h"] or 0)

    return {
        "status": "success",
        "tenant_id": ctx.tenant_id,
        "patients_lifecycle": {r["lifecycle_stage"]: int(r["cnt"]) for r in lifecycle_rows},
        "knowledge_base": {
            "active_golden_dictionaries": int(dict_cnt),
            "active_knowledge_chunks": total_chunks,
            "semantic_1024_chunks": sem_chunks,
            "semantic_coverage_pct": round((sem_chunks / total_chunks * 100.0), 2) if total_chunks else 0.0,
        },
        "clinical_quality": {
            "events_by_status": {r["verification_status"]: int(r["cnt"]) for r in ev_rows},
            "drafts_by_status": {r["status"]: int(r["cnt"]) for r in draft_rows},
        },
        "gateway_audit_24h": {
            "total_calls": calls_24h,
            "guardrail_triggered_calls": guard_24h,
            "guardrail_rate_pct": round((guard_24h / calls_24h * 100.0), 2) if calls_24h else 0.0,
            "avg_latency_ms": float(audit_row["avg_latency_ms"] or 0.0),
            "p95_latency_ms": round(float(audit_row["p95_latency_ms"] or 0.0), 2),
        },
        "mcp_control_plane": mcp_control_plane,
        "rust_kernel": rust_kernel,
        "incremental_watermarks": WatermarkStore().get_all(ctx.tenant_id),
    }


@router.get("/governance/watermarks", tags=["增量调度与入湖"])
def get_incremental_watermarks(
    response: Response,
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: OperatorRole | None = Header(default=None, alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_agent_id: str = Header(default="HTTP_OPS_CLIENT", alias="X-Agent-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    ctx, _ = resolve_verified_context(
        response=response,
        x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,
        x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,
        x_agent_id=x_agent_id,
        x_api_key=x_api_key,
        authorization=authorization,
        allowed_roles=frozenset({"ADMIN", "DOCTOR", "SYSTEM"}),
    )
    with admin_connection() as conn:
        logs = conn.execute(
            """
            SELECT target_ref, action, detail, executed_at
            FROM lifecycle_governance_log
            WHERE tenant_id = %s AND layer_code = 'INCREMENTAL_SYNC'
            ORDER BY executed_at DESC
            LIMIT 10
            """,
            (ctx.tenant_id,),
        ).fetchall()
    return {
        "status": "success",
        "tenant_id": ctx.tenant_id,
        "watermarks": WatermarkStore().get_all(ctx.tenant_id),
        "recent_sync_runs": [
            {
                "cycle_ref": r["target_ref"],
                "action": r["action"],
                "detail": r["detail"],
                "executed_at": r["executed_at"].isoformat(),
            }
            for r in logs
        ],
    }


@router.post("/governance/incremental-sync/trigger", tags=["增量调度与入湖"])
def trigger_incremental_sync(
    response: Response,
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: OperatorRole | None = Header(default=None, alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_agent_id: str = Header(default="HTTP_OPS_CLIENT", alias="X-Agent-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    ctx, _ = resolve_verified_context(
        response=response,
        x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,
        x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,
        x_agent_id=x_agent_id,
        x_api_key=x_api_key,
        authorization=authorization,
        allowed_roles=frozenset({"ADMIN", "SYSTEM"}),
        require_mfa=True,
        mfa_operation="incremental_sync:trigger",
    )
    report = IncrementalSyncScheduler(tenant_id=ctx.tenant_id).run_cycle()
    return {"status": "success", "report": report}


@router.post("/governance/raw-feed/enqueue", tags=["增量调度与入湖"])
def enqueue_raw_feed_via_http(
    body: RawFeedEnqueueRequest,
    response: Response,
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: OperatorRole | None = Header(default=None, alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_agent_id: str = Header(default="HTTP_FEED_CLIENT", alias="X-Agent-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    ctx, _ = resolve_verified_context(
        response=response,
        x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,
        x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,
        x_agent_id=x_agent_id,
        x_api_key=x_api_key,
        authorization=authorization,
        allowed_roles=frozenset({"ADMIN", "DOCTOR", "FRONT_DESK", "SYSTEM"}),
    )
    res = enqueue_raw_clinical_record(
        tenant_id=ctx.tenant_id,
        branch_id=ctx.branch_id,
        patient_uuid=str(body.patient_uuid),
        raw_text=body.raw_text,
        speaker_role=body.speaker_role,
        source_system=body.source_system,
        interaction_date=body.interaction_date,
        doctor_id=body.doctor_id or (ctx.operator_id if ctx.operator_role == "DOCTOR" else None),
    )
    return {"status": "success", "data": res}


_TEST_AGENT_SQL_REGEX = NON_AI_AGENT_SQL_REGEX


@router.get("/metrics/agent-calls", tags=["平台可观测与质控"])
def metrics_agent_calls(
    response: Response,
    agent_id: str | None = Query(default=None, max_length=64),
    trace_id: str | None = Query(default=None, max_length=64),
    include_test_agents: bool = Query(default=False, description="是否包含自动化测试脚本与网页后台操作记录"),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=20, ge=1, le=100),
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: OperatorRole | None = Header(default=None, alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_agent_id: str = Header(default="HTTP_OPS_CLIENT", alias="X-Agent-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    """聚合真实接入的 AI Agent 调用排行（自动过滤人类后台点击）、按小时分桶趋势与可分页调用轨迹。"""
    ctx, _ = resolve_verified_context(
        response=response,
        x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,
        x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,
        x_agent_id=x_agent_id,
        x_api_key=x_api_key,
        authorization=authorization,
        allowed_roles=frozenset({"ADMIN", "DOCTOR", "SYSTEM"}),
    )
    offset = (page - 1) * limit
    agent_filter_sql = "" if include_test_agents else " AND agent_id !~ %s"
    agent_filter_params: tuple[Any, ...] = () if include_test_agents else (_TEST_AGENT_SQL_REGEX,)

    with tenant_connection(ctx.tenant_id) as conn:
        real_agents, hidden_test_agents = build_real_ai_agents_summary(
            conn=conn,
            tenant_id=ctx.tenant_id,
            include_test_agents=include_test_agents,
        )
        mcp_control_plane, rust_kernel = build_mcp_control_plane_and_rust_metrics(conn)

        hourly_rows = conn.execute(
            f"""
            SELECT
                to_char(date_trunc('hour', created_at AT TIME ZONE 'Asia/Shanghai'), 'HH24:00') AS hour_label,
                COUNT(*) AS total_calls,
                COUNT(*) FILTER (WHERE jsonb_array_length(guardrail_flags) > 0) AS blocked_calls
            FROM agent_audit_traces
            WHERE created_at >= NOW() - INTERVAL '24 hours'{agent_filter_sql}
            GROUP BY date_trunc('hour', created_at AT TIME ZONE 'Asia/Shanghai')
            ORDER BY date_trunc('hour', created_at AT TIME ZONE 'Asia/Shanghai') ASC
            """,
            agent_filter_params,
        ).fetchall()

        where_parts = ["1=1"]
        filter_params: list[Any] = []
        if agent_id:
            where_parts.append("agent_id = %s")
            filter_params.append(agent_id.strip())
        elif not include_test_agents and not trace_id:
            where_parts.append("agent_id !~ %s")
            filter_params.append(_TEST_AGENT_SQL_REGEX)
        if trace_id:
            where_parts.append("trace_id::text ILIKE %s")
            filter_params.append(f"%{trace_id.strip()}%")
        where_sql = " AND ".join(where_parts)

        total_traces = int(
            conn.execute(
                f"SELECT COUNT(*) AS cnt FROM agent_audit_traces WHERE {where_sql}",
                tuple(filter_params),
            ).fetchone()["cnt"]
            or 0
        )

        recent_rows = conn.execute(
            f"""
            SELECT trace_id, parent_trace_id, span_id, seq_no, agent_id, operator_id, operator_role,
                   tool_name, tool_input, guardrail_flags, latency_ms, tool_output_snapshot,
                   transport, mcp_protocol_version, mcp_method, resource_uri,
                   native_engine, native_version, native_duration_us, db_duration_ms, llm_duration_ms,
                   requested_protocol_version, negotiated_protocol_version,
                   version_source, validation_outcome, actual_native_engine,
                   created_at
            FROM agent_audit_traces
            WHERE {where_sql}
            ORDER BY created_at DESC, seq_no DESC
            LIMIT %s OFFSET %s
            """,
            tuple(filter_params + [limit, offset]),
        ).fetchall()

    total_trace_pages = max(1, (total_traces + limit - 1) // limit)
    return labels({
        "status": "success",
        "period": "last_24_hours",
        "timezone": "Asia/Shanghai",
        "total_agents": len(real_agents),
        "hidden_test_agents": hidden_test_agents,
        "include_test_agents": include_test_agents,
        "total_traces": total_traces,
        "page": page,
        "page_size": limit,
        "total_pages": total_trace_pages,
        "mcp_control_plane": mcp_control_plane,
        "rust_kernel": rust_kernel,
        "agents": real_agents,
        "hourly_series": [
            {
                "hour": r["hour_label"],
                "total_calls": int(r["total_calls"]),
                "blocked_calls": int(r["blocked_calls"]),
            }
            for r in hourly_rows
        ],
        "recent_traces": [
            {
                "trace_id": str(r["trace_id"]),
                "parent_trace_id": str(r["parent_trace_id"]) if r["parent_trace_id"] else None,
                "span_id": str(r["span_id"]) if r["span_id"] else None,
                "seq_no": int(r["seq_no"]),
                "agent_id": r["agent_id"],
                "operator_id": r["operator_id"],
                "operator_role": r["operator_role"],
                "tool_name": r["tool_name"],
                "tool_input": r["tool_input"],
                "guardrail_flags": list(r["guardrail_flags"] or []),
                "latency_ms": int(r["latency_ms"]),
                "transport": r["transport"],
                "mcp_protocol_version": r["mcp_protocol_version"],
                "requested_protocol_version": r["requested_protocol_version"],
                "negotiated_protocol_version": r["negotiated_protocol_version"],
                "version_source": r["version_source"],
                "validation_outcome": r["validation_outcome"],
                "actual_native_engine": r["actual_native_engine"],
                "mcp_method": r["mcp_method"],
                "resource_uri": r["resource_uri"],
                "native_engine": r["native_engine"],
                "native_version": r["native_version"],
                **observed_timing(r),
                "created_at": r["created_at"].isoformat(),
            }
            for r in recent_rows
        ],
    })


@router.get("/governance/agent-interactions", tags=["平台可观测与质控"])
def list_agent_interactions(
    response: Response,
    agent_key: str | None = Query(default=None, max_length=64),
    guardrail_only: bool = Query(default=False),
    keyword: str | None = Query(default=None, max_length=100),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=12, ge=1, le=50),
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: OperatorRole | None = Header(default=None, alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_agent_id: str = Header(default="HTTP_OPS_CLIENT", alias="X-Agent-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    """查询双层渐进式多智能体对话与执行透视流（第一层中文问答回复，第二层点击展开底层工具链路与报文）。"""
    ctx, principal = resolve_verified_context(
        response=response,
        x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,
        x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,
        x_agent_id=x_agent_id,
        x_api_key=x_api_key,
        authorization=authorization,
        allowed_roles=frozenset({"ADMIN", "DOCTOR", "SYSTEM"}),
    )
    policy = _resolve_patient_identity_policy(ctx, principal)
    return build_agent_interactions(
        tenant_id=ctx.tenant_id,
        branch_id=ctx.branch_id,
        name_mode=policy["name_mode"],
        agent_filter=agent_key,
        guardrail_only=guardrail_only,
        keyword=keyword,
        page=page,
        limit=limit,
    )

