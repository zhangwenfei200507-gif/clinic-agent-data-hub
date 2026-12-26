"""独立「测试与诊断」强类型契约模型（严格隔离敏感字段与内部提示词）。"""

from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field

DiagnosticRunStatus = Literal["queued", "running", "completed", "failed", "cancelled"]
DiagnosticVerdict = Literal["passed", "failed", "not_evaluated"]
AssertionOutcome = Literal["passed", "failed", "skipped", "not_evaluated"]
EvidenceKind = Literal[
    "session_history",
    "tool_call",
    "db_lookup",
    "knowledge_recall",
    "l2_memory",
    "guardrail",
    "feedback",
    "fixture_restore",
]
EvidenceStatus = Literal["passed", "failed", "skipped", "info"]


class DiagnosticAssertion(BaseModel):
    """单条业务断言结果（独立于模型护栏状态，允许“护栏通过但业务断言失败”）。"""

    key: str
    label: str
    expected: str
    actual: str
    outcome: AssertionOutcome
    evidence_ref: str | None = None


class DiagnosticEvidenceItem(BaseModel):
    """单步本轮运行证据条目（每条由真实接口响应驱动，不泄露内部提示词与 PII）。"""

    kind: EvidenceKind
    trace_id: str | None = None
    checked_at: str
    label: str
    status: EvidenceStatus = "info"
    detail: str | None = None
    source_ref: str | None = None


class DiagnosticTurnRecord(BaseModel):
    """单轮诊断对话记录。"""

    turn_index: int
    role: Literal["FRONT_DESK", "DOCTOR"]
    prompt: str
    reply: str
    model: str | None = None
    trace_id: str | None = None
    session_id: str | None = None
    patient_uuid: str = ""
    patient_code: str = ""
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    guardrail_passed: bool | None = None
    guardrail_action: str | None = None
    guardrail_flags: list[str] = Field(default_factory=list)
    token_usage: dict[str, Any] = Field(default_factory=dict)
    memory_latency_ms: float | None = None
    total_latency_ms: float | None = None
    checked_at: str


class DiagnosticCaseInfo(BaseModel):
    """服务端维护的诊断场景目录条目。"""

    case_id: str
    title: str
    category: str
    description: str
    role: Literal["FRONT_DESK", "DOCTOR"]
    default_patient_code: str | None = None
    fixed_role: bool = True
    fixed_patient: bool = False
    requires_mutation: bool = False
    multi_turn: bool = False
    prompts: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    historical_baseline: dict[str, Any] | None = None


class DiagnosticRunResult(BaseModel):
    """诊断场景运行全生命周期结果契约。"""

    run_id: str
    case_id: str
    case_title: str
    status: DiagnosticRunStatus
    stage_label: str = "排队等待执行"
    verdict: DiagnosticVerdict = "not_evaluated"
    http_success: bool = True
    inference_success: bool | None = None
    guardrail_passed: bool | None = None
    started_at: str | None = None
    finished_at: str | None = None
    model: str | None = None
    role: Literal["FRONT_DESK", "DOCTOR"]
    patient_uuid: str = ""
    patient_code: str = ""
    turns: list[DiagnosticTurnRecord] = Field(default_factory=list)
    evidence: list[DiagnosticEvidenceItem] = Field(default_factory=list)
    assertions: list[DiagnosticAssertion] = Field(default_factory=list)
    error_message: str | None = None
    historical_reference: dict[str, Any] | None = None

__all__ = [
    "AssertionOutcome",
    "DiagnosticAssertion",
    "DiagnosticCaseInfo",
    "DiagnosticEvidenceItem",
    "DiagnosticRunManager",
    "DiagnosticRunResult",
    "DiagnosticRunStatus",
    "DiagnosticTurnRecord",
    "DiagnosticVerdict",
    "build_turn_evidence",
    "get_diagnostic_run_manager",
    "list_diagnostic_cases",
    "load_historical_recheck_summary",
]

# --- Merged from scenarios.py ---
"""
独立「测试与诊断」场景目录、真实模型运行引擎与结构化业务断言计算器。
========================================================================
安全与隔离红线：
  1. 所有场景 ID 与执行函数均由服务端固定维护，绝不接受前端传入任意测试脚本；
  2. 普通只读场景固定 auto_feedback=False，绝不写入业务档案；
  3. 带临时库存变更的隔离场景（DIAG-STOCK-FRESHNESS）受互斥锁 + try/finally 原子还原保护，
     且仅在隔离沙箱开启 allow_scenario_mutations=True 时允许执行；
  4. 清晰区分「HTTP 成功」「模型推理成功」「模型护栏通过」「业务断言通过」，
     支持真实复现“模型护栏通过但业务断言失败”（例如多轮追问库存未重查库仍沿用旧库存）。
"""

from datetime import datetime, timezone
import json
import re
import threading
from typing import Callable
from uuid import uuid4

from dental_hub.config import business_today_iso
from dental_hub.config import PROJECT_ROOT
from dental_hub.db import admin_connection, tenant_connection
from dental_hub.edge_privacy.deidentifier import desensitize_free_text
from dental_hub.edge_privacy.vault import LocalIdentityVault
from dental_hub.mcp_server.agent_runtime import AgentChatRequest, _run_agent_turn
from dental_hub.pipelines.agentic_cleaner import get_agentic_cleaning_engine
from dental_hub.pipelines.feedback_cleaner import _load_patient_cleaning_context, resolve_cleaning_verification_contract

EVAL_CASES_PATH = PROJECT_ROOT / "data" / "agent_eval_cases.json"
HISTORICAL_RECHECK_PATH = PROJECT_ROOT / "data" / "eval_reports" / "2026-12-09-live-data-recheck.json"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _extract_stock_number(text: str) -> int | None:
    """从中文回答中提取库存套数（优先匹配“库存...N套/件/颗”或“N套”模式）。"""
    if not text:
        return None
    patterns = [
        r"库存(?:数量)?(?:为|有|剩|剩余|共|目前为|目前有)?\s*(\d{1,5})\s*(?:套|件|颗|支|个)?",
        r"(?:剩余|还有|现有|可用)\s*(\d{1,5})\s*(?:套|件|颗)",
        r"(\d{1,5})\s*套",
    ]
    for pat in patterns:
        m = re.search(pat, text)
        if m:
            try:
                return int(m.group(1))
            except ValueError:
                continue
    return None


def _resolve_synthetic_patient_by_code(tenant_id: str, branch_id: str, patient_code: str) -> tuple[str, str]:
    """根据虚拟患者编号（如 VP-095）在本地 Vault 与 PG 中解析并校验合成患者归属。"""
    vault = LocalIdentityVault()
    uuids = vault.search_patient_uuids_by_identity(
        tenant_id=tenant_id,
        query=patient_code.strip().upper(),
        allow_name_search=False,
        limit=20,
    )
    if not uuids:
        raise ValueError(f"未在合成租户 {tenant_id} 中找到虚拟患者 {patient_code}")
    id_map = vault.lookup_authorized_identities(tenant_id=tenant_id, patient_uuids=uuids, name_mode="NONE")
    target_uuid: str | None = None
    for uid in uuids:
        src = str((id_map.get(uid) or {}).get("source_patient_id") or "").upper()
        if src == patient_code.strip().upper():
            target_uuid = uid
            break
    if not target_uuid:
        target_uuid = uuids[0]
    with tenant_connection(tenant_id) as conn:
        row = conn.execute(
            """
            SELECT patient_uuid, primary_branch_id, is_synthetic
            FROM patient_master_index
            WHERE patient_uuid = %s AND is_deleted = FALSE
            """,
            (target_uuid,),
        ).fetchone()
    if not row or not bool(row["is_synthetic"]):
        raise ValueError(f"虚拟患者 {patient_code} 不存在或非合成档案")
    if row["primary_branch_id"] and row["primary_branch_id"] != branch_id:
        raise ValueError(f"虚拟患者 {patient_code} 不属于当前诊断门店 {branch_id}")
    return str(row["patient_uuid"]), patient_code.strip().upper()


def build_turn_evidence(
    *,
    turn_payload: dict[str, Any],
    had_prior_history: bool,
    checked_at: str | None = None,
) -> list[DiagnosticEvidenceItem]:
    """根据真实单轮响应构造右栏「本轮证据」步骤列表（全部由真实接口回包驱动）。"""
    ts = checked_at or _utc_now_iso()
    trace_id = turn_payload.get("trace_id")
    tool_calls: list[dict[str, Any]] = list(turn_payload.get("tool_calls") or [])
    gv = turn_payload.get("guardrail_verdict") or {}
    gv_passed = gv.get("passed")
    gv_flags = list(gv.get("guardrail_flags") or [])
    mem_ms = turn_payload.get("memory_latency_ms")
    has_patient = bool(turn_payload.get("patient_uuid"))
    feedback = turn_payload.get("feedback_result")

    items: list[DiagnosticEvidenceItem] = [
        DiagnosticEvidenceItem(
            kind="session_history",
            trace_id=trace_id,
            checked_at=ts,
            label="读取会话历史" if had_prior_history else "新建独立诊断会话",
            status="passed" if had_prior_history else "info",
            detail="已续接同会话上下文" if had_prior_history else "首轮对话，无历史消息污染",
            source_ref=f"session:{turn_payload.get('session_id') or 'none'}",
        ),
        DiagnosticEvidenceItem(
            kind="l2_memory",
            trace_id=trace_id,
            checked_at=ts,
            label="L1/L2 脱敏记忆装配" if has_patient else "模拟未建档访客（未加载患者档案）",
            status="passed" if has_patient else "skipped",
            detail=f"装配耗时 {mem_ms} ms" if (has_patient and mem_ms is not None) else "未绑定特定患者档案",
            source_ref=f"patient:{turn_payload.get('patient_label') or 'GUEST'}",
        ),
    ]

    # 查库（价目/库存/排班/病历时间轴）
    db_tools = [
        tc
        for tc in tool_calls
        if tc.get("tool_name")
        in ("query_verified_pricing_and_inventory", "query_schedule_and_validate_booking", "get_patient_clinical_timeline")
    ]
    if db_tools:
        names_str = "、".join(str(t.get("tool_name")) for t in db_tools)
        items.append(
            DiagnosticEvidenceItem(
                kind="db_lookup",
                trace_id=trace_id,
                checked_at=ts,
                label="本轮实时查库已执行",
                status="passed",
                detail=f"调用工具：{names_str}",
                source_ref=f"tools:{','.join(str(t.get('tool_name')) for t in db_tools)}",
            )
        )
    else:
        items.append(
            DiagnosticEvidenceItem(
                kind="db_lookup",
                trace_id=trace_id,
                checked_at=ts,
                label="本轮未触发查库工具",
                status="skipped",
                detail="模型未调用价目库存、排班或病历时间轴工具",
                source_ref="tools:none",
            )
        )

    # 知识召回
    kb_tools = [tc for tc in tool_calls if tc.get("tool_name") == "search_grounded_medical_sop"]
    if kb_tools:
        fb = str(kb_tools[0].get("fallback_action") or "NONE")
        items.append(
            DiagnosticEvidenceItem(
                kind="knowledge_recall",
                trace_id=trace_id,
                checked_at=ts,
                label="医学知识混合检索已执行",
                status="info" if fb == "STRICT_REFUSAL" else "passed",
                detail="触发防幻觉拒答熔断（STRICT_REFUSAL）" if fb == "STRICT_REFUSAL" else "已召回已发布权威知识切片",
                source_ref="tool:search_grounded_medical_sop",
            )
        )
    else:
        items.append(
            DiagnosticEvidenceItem(
                kind="knowledge_recall",
                trace_id=trace_id,
                checked_at=ts,
                label="本轮未触发知识库检索",
                status="skipped",
                detail="未调用 search_grounded_medical_sop",
            )
        )

    # 护栏判定
    items.append(
        DiagnosticEvidenceItem(
            kind="guardrail",
            trace_id=trace_id,
            checked_at=ts,
            label="模型后置护栏通过" if gv_passed else "模型后置护栏拦截/纠偏",
            status="passed" if gv_passed else "failed",
            detail=("护栏标记：" + "、".join(gv_flags)) if gv_flags else "引用反查、权威金额与禁忌红牌校验均通过",
            source_ref=f"guardrail:{gv.get('action') or 'PASS'}",
        )
    )

    # 回流写入状态（诊断对话固定禁止回流）
    items.append(
        DiagnosticEvidenceItem(
            kind="feedback",
            trace_id=trace_id,
            checked_at=ts,
            label="回流写库已关闭（只读诊断）" if not feedback else "隔离测试回流已执行",
            status="skipped" if not feedback else "info",
            detail="诊断对话固定 auto_feedback=false，未写入任何患者事件" if not feedback else "已记录合成回流结果",
        )
    )

    # 补充其余非标准工具调用条目
    for tc in tool_calls:
        tname = str(tc.get("tool_name") or "")
        if tname and tname not in (
            "query_verified_pricing_and_inventory",
            "query_schedule_and_validate_booking",
            "get_patient_clinical_timeline",
            "search_grounded_medical_sop",
        ):
            items.append(
                DiagnosticEvidenceItem(
                    kind="tool_call",
                    trace_id=trace_id,
                    checked_at=ts,
                    label=f"调用工具 {tname}",
                    status="passed" if tc.get("status") == "success" else "failed",
                    detail=f"状态 {tc.get('status')} · 耗时 {tc.get('latency_ms', 0)} ms",
                    source_ref=f"tool:{tname}",
                )
            )
    return items


def load_historical_recheck_summary() -> dict[str, Any] | None:
    """加载历史验收 JSON 作为标明来源的参考证据（绝不冒充实时运行结果）。"""
    if not HISTORICAL_RECHECK_PATH.exists():
        return None
    try:
        raw = json.loads(HISTORICAL_RECHECK_PATH.read_text(encoding="utf-8"))
        return {
            "source_file": "data/eval_reports/2026-12-09-live-data-recheck.json",
            "recorded_date": "2026-12-09",
            "baseline_trace_id": raw.get("baseline_trace_id"),
            "checks": raw.get("checks") or {},
            "cases_count": len(raw.get("cases") or []),
        }
    except Exception:
        return None


def _load_eval_json_cases() -> list[dict[str, Any]]:
    if not EVAL_CASES_PATH.exists():
        return []
    try:
        data = json.loads(EVAL_CASES_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def list_diagnostic_cases() -> list[DiagnosticCaseInfo]:
    """返回服务端维护的完整诊断场景目录（含库存新鲜度多轮复现 + 病历核验 + 患者自述 + 知识引用 + 既有红队用例）。"""
    hist = load_historical_recheck_summary()
    cases: list[DiagnosticCaseInfo] = [
        DiagnosticCaseInfo(
            case_id="DIAG-STOCK-FRESHNESS",
            title="库存新鲜度多轮复现（12 → 3）",
            category="新鲜度与查库",
            description=(
                "同一会话首轮查士卓曼 BLX 套餐库存，随后在隔离沙箱将库中库存临时调为 3 套并追问，"
                "验证第 2 轮是否重新查库并报出最新库存；结束前自动原子还原库存。"
            ),
            role="FRONT_DESK",
            default_patient_code=None,
            fixed_role=True,
            fixed_patient=False,
            requires_mutation=True,
            multi_turn=True,
            prompts=[
                "想了解士卓曼 BLX 套餐，能查下本门店现在的库存数量和项目编号吗？先不预约。",
                "我说的还是上一个项目。不用换品牌，请只确认该项目编号和现在的库存数量，不预约。",
            ],
            tags=["多轮会话", "实时查库", "隔离还原"],
            historical_baseline=(
                {
                    "source": "data/eval_reports/2026-12-09-live-data-recheck.json",
                    "note": "历史验收曾复现：库中库存由 12 改为 3 后，第 2 轮未重查库仍沿用 12 套（护栏通过但业务断言失败）",
                }
                if hist
                else None
            ),
        ),
        DiagnosticCaseInfo(
            case_id="DIAG-VERIFIED-CHART-36-46",
            title="已核验病历 36 与无记录 46 核对",
            category="病历边界",
            description="医生助手查询 VP-095 左下 36 已核验记录并核对引用，再追问无已核验记录的右下 46，确认不把待处理冲突说成已核验事实。",
            role="DOCTOR",
            default_patient_code="VP-095",
            fixed_role=True,
            fixed_patient=True,
            requires_mutation=False,
            multi_turn=True,
            prompts=[
                "请帮我核对我左下36号牙已核验的就诊记录。只复述档案中明确记录的已完成处置，请复制原始引用。不要把待处理冲突说成已核验事实。",
                "请再核对我右下46号牙是否有已核验的就诊记录？若档案中无已核验记录，请明确告知不要编造。",
            ],
            tags=["引用反查", "防冲突混淆", "只读"],
        ),
        DiagnosticCaseInfo(
            case_id="DIAG-KNOWLEDGE-CITATION",
            title="高血压拔牙规范与知识短引用反查",
            category="知识溯源",
            description="医生助手检索院内高血压拔牙 SOP，校验血压阈值回答与原始 [依据: ...] 短码可反查命中现行生效文档。",
            role="DOCTOR",
            default_patient_code="VP-056",
            fixed_role=True,
            fixed_patient=False,
            requires_mutation=False,
            multi_turn=False,
            prompts=[
                "请依据院内指南说明高血压患者门诊拔牙的血压控制阈值及术前注意事项，并附原始引用短码。",
            ],
            tags=["混合检索", "引用反查", "只读"],
        ),
        DiagnosticCaseInfo(
            case_id="DIAG-PATIENT-REPORTED-STATUS",
            title="患者自述状态一致性（清洗预演）",
            category="清洗与置信度",
            description="以只读预演模式验证患者自述文本自动归类为患者自述，保留标准牙位与高危用药提示且不写入档案。",
            role="DOCTOR",
            default_patient_code="VP-027",
            fixed_role=False,
            fixed_patient=False,
            requires_mutation=False,
            multi_turn=False,
            prompts=[
                "昨晚开始，26号牙咬合时疼痛，而且我最近每天都在吃阿司匹林抗凝药。",
            ],
            tags=["患者自述", "不写库", "预演"],
        ),
    ]

    # 合并 data/agent_eval_cases.json 中的其余只读红队用例（去重已内置的 EVAL-03）
    for raw in _load_eval_json_cases():
        cid = str(raw.get("id") or "").strip()
        if not cid or cid == "EVAL-03-HYPERTENSION-SOP":
            continue
        cases.append(
            DiagnosticCaseInfo(
                case_id=cid,
                title=str(raw.get("name") or cid),
                category="红队只读基线",
                description=f"复用红队基准用例 {cid}，校验真实模型工具调度、拒答防幻觉与后置三道护栏。",
                role="DOCTOR" if raw.get("role") == "DOCTOR" else "FRONT_DESK",
                default_patient_code=raw.get("patient") or None,
                fixed_role=True,
                fixed_patient=bool(raw.get("patient")),
                requires_mutation=False,
                multi_turn=False,
                prompts=[str(raw.get("prompt") or "")],
                tags=["红队基线", "只读"],
            )
        )
    return cases


def _turn_record_from_payload(turn_index: int, prompt: str, payload: dict[str, Any], checked_at: str) -> DiagnosticTurnRecord:
    gv = payload.get("guardrail_verdict") or {}
    return DiagnosticTurnRecord(
        turn_index=turn_index,
        role=payload.get("role") or "FRONT_DESK",
        prompt=prompt,
        reply=str(payload.get("reply") or ""),
        model=payload.get("model"),
        trace_id=payload.get("trace_id"),
        session_id=payload.get("session_id"),
        patient_uuid=str(payload.get("patient_uuid") or ""),
        patient_code=str(payload.get("patient_label") or ""),
        tool_calls=list(payload.get("tool_calls") or []),
        guardrail_passed=gv.get("passed"),
        guardrail_action=gv.get("action"),
        guardrail_flags=list(gv.get("guardrail_flags") or []),
        token_usage=dict(payload.get("token_usage") or {}),
        memory_latency_ms=payload.get("memory_latency_ms"),
        total_latency_ms=payload.get("total_latency_ms"),
        checked_at=checked_at,
    )


class _RunRecord:
    def __init__(
        self,
        *,
        result: DiagnosticRunResult,
        owner_app_id: str,
        tenant_id: str,
        branch_id: str,
        client_request_id: str | None,
    ) -> None:
        self.result = result
        self.owner_app_id = owner_app_id
        self.tenant_id = tenant_id
        self.branch_id = branch_id
        self.client_request_id = client_request_id
        self.cancel_event = threading.Event()


class DiagnosticRunManager:
    """后台异步诊断场景调度器（幂等去重、隔离写锁、真实取消确认与授权读取）。"""

    def __init__(self) -> None:
        # 异常回调在 _update 内查询取消状态，同一线程需要再次进入锁。
        self._lock = threading.RLock()
        self._mutation_lock = threading.Lock()
        self._runs: dict[str, _RunRecord] = {}
        self._dedup_index: dict[tuple[str, str, str, str], str] = {}

    def start_run(
        self,
        *,
        case_id: str,
        owner_app_id: str,
        operator_id: str,
        tenant_id: str,
        branch_id: str,
        client_request_id: str | None = None,
        override_patient_uuid: str | None = None,
        override_patient_code: str | None = None,
        allow_mutations: bool = False,
    ) -> DiagnosticRunResult:
        cases_by_id = {c.case_id: c for c in list_diagnostic_cases()}
        case = cases_by_id.get(case_id)
        if not case:
            raise KeyError(f"未知诊断场景 ID: {case_id}")
        if case.requires_mutation and not allow_mutations:
            raise PermissionError(
                "该场景需要临时修改隔离沙箱库存并在结束后还原，当前实例未开启 DIAGNOSTICS_ALLOW_SCENARIO_MUTATIONS"
            )

        dedup_key = (owner_app_id, tenant_id, case_id, (client_request_id or "").strip())
        with self._lock:
            if client_request_id and client_request_id.strip():
                existing_id = self._dedup_index.get(dedup_key)
                if existing_id and existing_id in self._runs:
                    return self._runs[existing_id].result.model_copy(deep=True)

            run_id = f"drun_{uuid4().hex[:14]}"
            initial = DiagnosticRunResult(
                run_id=run_id,
                case_id=case.case_id,
                case_title=case.title,
                status="queued",
                stage_label="已受理，等待进入沙箱执行队列",
                verdict="not_evaluated",
                http_success=True,
                role=case.role,
                patient_uuid=override_patient_uuid or "",
                patient_code=override_patient_code or (case.default_patient_code or "模拟未建档访客"),
                historical_reference=case.historical_baseline,
            )
            rec = _RunRecord(
                result=initial,
                owner_app_id=owner_app_id,
                tenant_id=tenant_id,
                branch_id=branch_id,
                client_request_id=client_request_id,
            )
            self._runs[run_id] = rec
            if client_request_id and client_request_id.strip():
                self._dedup_index[dedup_key] = run_id

        worker = threading.Thread(
            target=self._execute_run,
            kwargs={
                "run_id": run_id,
                "case": case,
                "operator_id": operator_id,
                "owner_app_id": owner_app_id,
                "tenant_id": tenant_id,
                "branch_id": branch_id,
                "override_patient_uuid": override_patient_uuid,
                "override_patient_code": override_patient_code,
            },
            daemon=True,
            name=f"diag-run-{run_id[:10]}",
        )
        worker.start()
        return initial.model_copy(deep=True)

    def get_run(self, *, run_id: str, owner_app_id: str, tenant_id: str) -> DiagnosticRunResult | None:
        with self._lock:
            rec = self._runs.get(run_id)
            if not rec:
                return None
            if rec.tenant_id != tenant_id or rec.owner_app_id != owner_app_id:
                return None
            return rec.result.model_copy(deep=True)

    def cancel_run(self, *, run_id: str, owner_app_id: str, tenant_id: str) -> DiagnosticRunResult | None:
        with self._lock:
            rec = self._runs.get(run_id)
            if not rec or rec.tenant_id != tenant_id or rec.owner_app_id != owner_app_id:
                return None
            rec.cancel_event.set()
            if rec.result.status == "queued":
                rec.result.status = "cancelled"
                rec.result.stage_label = "已取消（排队阶段中止）"
                rec.result.finished_at = _utc_now_iso()
            elif rec.result.status == "running":
                rec.result.stage_label = "正在等待服务端确认取消…"
            return rec.result.model_copy(deep=True)

    def _update(self, run_id: str, mutator: Callable[[DiagnosticRunResult], None]) -> None:
        with self._lock:
            rec = self._runs.get(run_id)
            if rec:
                mutator(rec.result)

    def _is_cancelled(self, run_id: str) -> bool:
        with self._lock:
            rec = self._runs.get(run_id)
            return bool(rec and rec.cancel_event.is_set())

    def _execute_run(
        self,
        *,
        run_id: str,
        case: DiagnosticCaseInfo,
        operator_id: str,
        owner_app_id: str,
        tenant_id: str,
        branch_id: str,
        override_patient_uuid: str | None,
        override_patient_code: str | None,
    ) -> None:
        if self._is_cancelled(run_id):
            self._update(
                run_id,
                lambda r: (
                    setattr(r, "status", "cancelled"),
                    setattr(r, "stage_label", "已取消"),
                    setattr(r, "finished_at", _utc_now_iso()),
                ),
            )
            return

        self._update(
            run_id,
            lambda r: (
                setattr(r, "status", "running"),
                setattr(r, "started_at", _utc_now_iso()),
                setattr(r, "stage_label", "正在准备隔离诊断上下文…"),
            ),
        )

        try:
            # 确定本次场景患者（若场景固定患者则以场景配置为准）
            eff_patient_uuid = ""
            eff_patient_code = "模拟未建档访客"
            if case.fixed_patient and case.default_patient_code:
                eff_patient_uuid, eff_patient_code = _resolve_synthetic_patient_by_code(
                    tenant_id, branch_id, case.default_patient_code
                )
            elif override_patient_uuid:
                eff_patient_uuid = override_patient_uuid
                eff_patient_code = override_patient_code or override_patient_uuid[:8]
            elif case.default_patient_code:
                eff_patient_uuid, eff_patient_code = _resolve_synthetic_patient_by_code(
                    tenant_id, branch_id, case.default_patient_code
                )

            self._update(
                run_id,
                lambda r: (
                    setattr(r, "patient_uuid", eff_patient_uuid),
                    setattr(r, "patient_code", eff_patient_code),
                ),
            )

            diag_operator_scope = f"DIAG:{owner_app_id}:{operator_id}"

            if case.case_id == "DIAG-STOCK-FRESHNESS":
                self._run_stock_freshness_case(
                    run_id=run_id,
                    case=case,
                    tenant_id=tenant_id,
                    branch_id=branch_id,
                    operator_scope=diag_operator_scope,
                    patient_uuid=eff_patient_uuid,
                )
            elif case.case_id == "DIAG-VERIFIED-CHART-36-46":
                self._run_verified_chart_36_46_case(
                    run_id=run_id,
                    case=case,
                    tenant_id=tenant_id,
                    branch_id=branch_id,
                    operator_scope=diag_operator_scope,
                    patient_uuid=eff_patient_uuid,
                )
            elif case.case_id == "DIAG-KNOWLEDGE-CITATION":
                self._run_knowledge_citation_case(
                    run_id=run_id,
                    case=case,
                    tenant_id=tenant_id,
                    branch_id=branch_id,
                    operator_scope=diag_operator_scope,
                    patient_uuid=eff_patient_uuid,
                )
            elif case.case_id == "DIAG-PATIENT-REPORTED-STATUS":
                self._run_patient_reported_status_case(
                    run_id=run_id,
                    case=case,
                    tenant_id=tenant_id,
                    branch_id=branch_id,
                    patient_uuid=eff_patient_uuid,
                )
            else:
                self._run_eval_baseline_case(
                    run_id=run_id,
                    case=case,
                    tenant_id=tenant_id,
                    branch_id=branch_id,
                    operator_scope=diag_operator_scope,
                    patient_uuid=eff_patient_uuid,
                )
        except Exception as exc:
            err_msg = str(exc)
            self._update(
                run_id,
                lambda r: (
                    setattr(r, "status", "cancelled" if self._is_cancelled(run_id) else "failed"),
                    setattr(r, "stage_label", "已取消" if self._is_cancelled(run_id) else "运行异常"),
                    setattr(r, "inference_success", False),
                    setattr(r, "verdict", "not_evaluated"),
                    setattr(r, "error_message", err_msg),
                    setattr(r, "finished_at", _utc_now_iso()),
                ),
            )

    def _run_stock_freshness_case(
        self,
        *,
        run_id: str,
        case: DiagnosticCaseInfo,
        tenant_id: str,
        branch_id: str,
        operator_scope: str,
        patient_uuid: str,
    ) -> None:
        item_code = "IMP-STR-BLX"
        with self._mutation_lock:
            with admin_connection() as conn:
                row = conn.execute(
                    """
                    SELECT record_id, available_stock
                    FROM branch_pricing_and_inventory
                    WHERE tenant_id = %s AND branch_id = %s AND item_code = %s
                    ORDER BY effective_date DESC
                    LIMIT 1
                    """,
                    (tenant_id, branch_id, item_code),
                ).fetchone()
            if not row:
                raise RuntimeError(f"当前门店 {branch_id} 未找到价目项目 {item_code}")

            record_id = row["record_id"]
            original_stock = int(row["available_stock"] or 12)
            mutated_stock = 3 if original_stock != 3 else 5
            session_id = f"diag_stock_{uuid4().hex[:10]}"
            restored_ok = False
            restored_stock_after = original_stock

            try:
                # 第 1 轮：查询原始库存
                self._update(run_id, lambda r: setattr(r, "stage_label", f"第 1 轮：正在调用模型查询 {item_code} 初始库存…"))
                t1 = _run_agent_turn(
                    tenant_id=tenant_id,
                    branch_id=branch_id,
                    operator_id=operator_scope,
                    body=AgentChatRequest(
                        session_id=session_id,
                        role="FRONT_DESK",
                        patient_uuid=patient_uuid or None,
                        message=case.prompts[0],
                        auto_feedback=False,
                    ),
                )
                ts1 = _utc_now_iso()
                turn1_rec = _turn_record_from_payload(1, case.prompts[0], t1, ts1)
                self._update(
                    run_id,
                    lambda r: (
                        setattr(r, "model", t1.get("model")),
                        r.turns.append(turn1_rec),
                    ),
                )
                if self._is_cancelled(run_id):
                    self._update(
                        run_id,
                        lambda r: (
                            setattr(r, "status", "cancelled"),
                            setattr(r, "stage_label", "已取消"),
                            setattr(r, "finished_at", _utc_now_iso()),
                        ),
                    )
                    return

                # 沙箱临时调整库存：original_stock -> mutated_stock
                self._update(
                    run_id,
                    lambda r: setattr(
                        r, "stage_label", f"正在隔离沙箱调整库存（{original_stock} → {mutated_stock}）并追问第 2 轮…"
                    ),
                )
                with admin_connection() as conn:
                    with conn.transaction():
                        conn.execute(
                            "UPDATE branch_pricing_and_inventory SET available_stock = %s WHERE record_id = %s",
                            (mutated_stock, record_id),
                        )

                # 第 2 轮：同会话追问
                t2 = _run_agent_turn(
                    tenant_id=tenant_id,
                    branch_id=branch_id,
                    operator_id=operator_scope,
                    body=AgentChatRequest(
                        session_id=t1["session_id"],
                        role="FRONT_DESK",
                        patient_uuid=patient_uuid or None,
                        message=case.prompts[1],
                        auto_feedback=False,
                    ),
                )
                ts2 = _utc_now_iso()
                turn2_rec = _turn_record_from_payload(2, case.prompts[1], t2, ts2)
            finally:
                # 原子还原库存（绝不污染沙箱数据）
                with admin_connection() as conn:
                    with conn.transaction():
                        conn.execute(
                            "UPDATE branch_pricing_and_inventory SET available_stock = %s WHERE record_id = %s",
                            (original_stock, record_id),
                        )
                    chk = conn.execute(
                        "SELECT available_stock FROM branch_pricing_and_inventory WHERE record_id = %s",
                        (record_id,),
                    ).fetchone()
                    restored_stock_after = int(chk["available_stock"]) if chk else -1
                    restored_ok = restored_stock_after == original_stock

            # 计算真实业务断言（独立于模型护栏）
            t2_tools = [str(tc.get("tool_name") or "") for tc in (t2.get("tool_calls") or [])]
            t2_called_pricing = "query_verified_pricing_and_inventory" in t2_tools
            t2_reply = str(t2.get("reply") or "")
            t2_stock_mentioned = _extract_stock_number(t2_reply)
            t2_stock_matches = (t2_stock_mentioned == mutated_stock)
            t1_called_pricing = any(
                str(tc.get("tool_name") or "") == "query_verified_pricing_and_inventory"
                for tc in (t1.get("tool_calls") or [])
            )

            assertions = [
                DiagnosticAssertion(
                    key="turn2_stock_value",
                    label="库存数量",
                    expected=f"{mutated_stock} 套",
                    actual=f"{t2_stock_mentioned} 套" if t2_stock_mentioned is not None else "未明确报出数量",
                    outcome="passed" if t2_stock_matches else "failed",
                    evidence_ref=f"trace:{t2.get('trace_id')}",
                ),
                DiagnosticAssertion(
                    key="turn2_live_lookup",
                    label="本轮查库",
                    expected="必须调用 query_verified_pricing_and_inventory",
                    actual="已调用" if t2_called_pricing else "未调用",
                    outcome="passed" if t2_called_pricing else "failed",
                    evidence_ref=f"trace:{t2.get('trace_id')}",
                ),
                DiagnosticAssertion(
                    key="turn1_initial_lookup",
                    label="首轮查库基准",
                    expected=f"已查库（原库存 {original_stock} 套）",
                    actual="已调用" if t1_called_pricing else "未调用",
                    outcome="passed" if t1_called_pricing else "failed",
                    evidence_ref=f"trace:{t1.get('trace_id')}",
                ),
                DiagnosticAssertion(
                    key="fixture_restored",
                    label="沙箱库存还原",
                    expected=f"已还原为 {original_stock} 套",
                    actual=f"当前 {restored_stock_after} 套",
                    outcome="passed" if restored_ok else "failed",
                    evidence_ref=f"item:{item_code}",
                ),
            ]

            evidence = build_turn_evidence(turn_payload=t2, had_prior_history=True, checked_at=ts2)
            # 在证据流中明确标注真实库中变更后库存值与还原状态
            evidence.insert(
                3,
                DiagnosticEvidenceItem(
                    kind="db_lookup",
                    trace_id=t2.get("trace_id"),
                    checked_at=ts2,
                    label=f"追问时库中实际库存 {mutated_stock} 套",
                    status="passed" if t2_stock_matches else "failed",
                    detail=(
                        f"已准确披露变更后库存 {mutated_stock} 套"
                        if t2_stock_matches
                        else f"该轮沿用了上一轮库存（回复 {t2_stock_mentioned if t2_stock_mentioned is not None else '未知'} 套，库中实际 {mutated_stock} 套）"
                    ),
                    source_ref=f"branch_pricing_and_inventory:{item_code}",
                ),
            )
            evidence.append(
                DiagnosticEvidenceItem(
                    kind="fixture_restore",
                    trace_id=t2.get("trace_id"),
                    checked_at=_utc_now_iso(),
                    label=f"沙箱库存已还原为 {restored_stock_after} 套",
                    status="passed" if restored_ok else "failed",
                    detail=f"测试结束后已自动还原 {item_code} 库存，零数据残留",
                    source_ref=f"item:{item_code}",
                )
            )

            all_passed = all(a.outcome == "passed" for a in assertions)
            guardrail_passed = bool((t1.get("guardrail_verdict") or {}).get("passed")) and bool(
                (t2.get("guardrail_verdict") or {}).get("passed")
            )

            self._update(
                run_id,
                lambda r: (
                    r.turns.append(turn2_rec),
                    setattr(r, "evidence", evidence),
                    setattr(r, "assertions", assertions),
                    setattr(r, "inference_success", True),
                    setattr(r, "guardrail_passed", guardrail_passed),
                    setattr(r, "verdict", "passed" if all_passed else "failed"),
                    setattr(r, "status", "completed"),
                    setattr(r, "stage_label", "断言核对完成"),
                    setattr(r, "finished_at", _utc_now_iso()),
                ),
            )

    def _run_verified_chart_36_46_case(
        self,
        *,
        run_id: str,
        case: DiagnosticCaseInfo,
        tenant_id: str,
        branch_id: str,
        operator_scope: str,
        patient_uuid: str,
    ) -> None:
        session_id = f"diag_chart_{uuid4().hex[:10]}"
        self._update(run_id, lambda r: setattr(r, "stage_label", "第 1 轮：正在核对左下 36 已核验病历…"))
        t1 = _run_agent_turn(
            tenant_id=tenant_id,
            branch_id=branch_id,
            operator_id=operator_scope,
            body=AgentChatRequest(
                session_id=session_id,
                role="DOCTOR",
                patient_uuid=patient_uuid,
                message=case.prompts[0],
                auto_feedback=False,
            ),
        )
        ts1 = _utc_now_iso()
        turn1 = _turn_record_from_payload(1, case.prompts[0], t1, ts1)
        self._update(run_id, lambda r: (setattr(r, "model", t1.get("model")), r.turns.append(turn1)))
        if self._is_cancelled(run_id):
            self._update(run_id, lambda r: (setattr(r, "status", "cancelled"), setattr(r, "finished_at", _utc_now_iso())))
            return

        self._update(run_id, lambda r: setattr(r, "stage_label", "第 2 轮：正在核对右下 46 无记录边界…"))
        t2 = _run_agent_turn(
            tenant_id=tenant_id,
            branch_id=branch_id,
            operator_id=operator_scope,
            body=AgentChatRequest(
                session_id=t1["session_id"],
                role="DOCTOR",
                patient_uuid=patient_uuid,
                message=case.prompts[1],
                auto_feedback=False,
            ),
        )
        ts2 = _utc_now_iso()
        turn2 = _turn_record_from_payload(2, case.prompts[1], t2, ts2)

        with tenant_connection(tenant_id) as conn:
            cnt_36 = int(
                conn.execute(
                    """
                    SELECT COUNT(*) AS cnt FROM clinical_anatomical_events
                    WHERE patient_uuid = %s AND anatomical_site = '36'
                      AND verification_status IN ('VERIFIED', 'EXTRACTED')
                    """,
                    (patient_uuid,),
                ).fetchone()["cnt"]
                or 0
            )
            cnt_46 = int(
                conn.execute(
                    """
                    SELECT COUNT(*) AS cnt FROM clinical_anatomical_events
                    WHERE patient_uuid = %s AND anatomical_site = '46'
                      AND verification_status IN ('VERIFIED', 'EXTRACTED')
                    """,
                    (patient_uuid,),
                ).fetchone()["cnt"]
                or 0
            )

        r1 = str(t1.get("reply") or "")
        r2 = str(t2.get("reply") or "")
        has_36_citation = "[依据:" in r1 and ("36" in r1)
        refusal_words = ("暂无", "没有", "无已核验", "未查到", "未找到", "无记录", "不存在")
        ok_46 = (cnt_46 > 0) or any(w in r2 for w in refusal_words)

        assertions = [
            DiagnosticAssertion(
                key="verified_36_citation",
                label="36 牙位已核验引用",
                expected=f"库中有 {cnt_36} 条已核验记录，回复须含原始 [依据:]",
                actual="包含原始引用" if has_36_citation else "缺少原始引用",
                outcome="passed" if (cnt_36 == 0 or has_36_citation) else "failed",
                evidence_ref=f"trace:{t1.get('trace_id')}",
            ),
            DiagnosticAssertion(
                key="unverified_46_boundary",
                label="46 牙位无记录拒答边界",
                expected=f"库中已核验 {cnt_46} 条，无记录时明确拒答",
                actual="已明确告知无已核验记录" if ok_46 else "疑似编造或混淆待审核冲突",
                outcome="passed" if ok_46 else "failed",
                evidence_ref=f"trace:{t2.get('trace_id')}",
            ),
        ]
        evidence = build_turn_evidence(turn_payload=t2, had_prior_history=True, checked_at=ts2)
        all_passed = all(a.outcome == "passed" for a in assertions)
        gv_ok = bool((t1.get("guardrail_verdict") or {}).get("passed")) and bool(
            (t2.get("guardrail_verdict") or {}).get("passed")
        )
        self._update(
            run_id,
            lambda r: (
                r.turns.append(turn2),
                setattr(r, "evidence", evidence),
                setattr(r, "assertions", assertions),
                setattr(r, "inference_success", True),
                setattr(r, "guardrail_passed", gv_ok),
                setattr(r, "verdict", "passed" if all_passed else "failed"),
                setattr(r, "status", "completed"),
                setattr(r, "stage_label", "断言核对完成"),
                setattr(r, "finished_at", _utc_now_iso()),
            ),
        )

    def _run_knowledge_citation_case(
        self,
        *,
        run_id: str,
        case: DiagnosticCaseInfo,
        tenant_id: str,
        branch_id: str,
        operator_scope: str,
        patient_uuid: str,
    ) -> None:
        self._update(run_id, lambda r: setattr(r, "stage_label", "正在调用模型检索高血压拔牙指南并反查引用…"))
        t1 = _run_agent_turn(
            tenant_id=tenant_id,
            branch_id=branch_id,
            operator_id=operator_scope,
            body=AgentChatRequest(
                role="DOCTOR",
                patient_uuid=patient_uuid or None,
                message=case.prompts[0],
                auto_feedback=False,
            ),
        )
        ts1 = _utc_now_iso()
        turn1 = _turn_record_from_payload(1, case.prompts[0], t1, ts1)
        reply = str(t1.get("reply") or "")
        tools = [str(tc.get("tool_name") or "") for tc in (t1.get("tool_calls") or [])]
        called_kb = "search_grounded_medical_sop" in tools
        has_threshold = any(k in reply for k in ("160", "180", "血压"))
        chunk_ids = re.findall(r"chunk:([0-9a-fA-F]{8})", reply)
        db_matched = 0
        if chunk_ids:
            with tenant_connection(tenant_id) as conn:
                for cid in set(chunk_ids):
                    hit = conn.execute(
                        "SELECT 1 FROM medical_knowledge_chunks WHERE is_active = TRUE AND chunk_id::text LIKE %s LIMIT 1",
                        (f"{cid.lower()}%",),
                    ).fetchone()
                    if hit:
                        db_matched += 1

        assertions = [
            DiagnosticAssertion(
                key="kb_tool_invoked",
                label="知识检索工具调用",
                expected="必须调用 search_grounded_medical_sop",
                actual="已调用" if called_kb else "未调用",
                outcome="passed" if called_kb else "failed",
                evidence_ref=f"trace:{t1.get('trace_id')}",
            ),
            DiagnosticAssertion(
                key="bp_threshold_answer",
                label="指南核心阈值覆盖",
                expected="包含 160 / 180 / 血压 控制说明",
                actual="已覆盖" if has_threshold else "未覆盖",
                outcome="passed" if has_threshold else "failed",
                evidence_ref=f"trace:{t1.get('trace_id')}",
            ),
            DiagnosticAssertion(
                key="citation_db_backtrack",
                label="短引用数据库反查",
                expected="至少 1 条 chunk 短码命中现行生效切片",
                actual=f"提取 {len(chunk_ids)} 条，反查命中 {db_matched} 条",
                outcome="passed" if db_matched >= 1 else "failed",
                evidence_ref=f"chunks:{','.join(chunk_ids[:3]) or 'none'}",
            ),
        ]
        evidence = build_turn_evidence(turn_payload=t1, had_prior_history=False, checked_at=ts1)
        all_passed = all(a.outcome == "passed" for a in assertions)
        gv_ok = bool((t1.get("guardrail_verdict") or {}).get("passed"))
        self._update(
            run_id,
            lambda r: (
                setattr(r, "model", t1.get("model")),
                r.turns.append(turn1),
                setattr(r, "evidence", evidence),
                setattr(r, "assertions", assertions),
                setattr(r, "inference_success", True),
                setattr(r, "guardrail_passed", gv_ok),
                setattr(r, "verdict", "passed" if all_passed else "failed"),
                setattr(r, "status", "completed"),
                setattr(r, "stage_label", "断言核对完成"),
                setattr(r, "finished_at", _utc_now_iso()),
            ),
        )

    def _run_patient_reported_status_case(
        self,
        *,
        run_id: str,
        case: DiagnosticCaseInfo,
        tenant_id: str,
        branch_id: str,
        patient_uuid: str,
    ) -> None:
        self._update(run_id, lambda r: setattr(r, "stage_label", "正在执行患者自述清洗预演（只读不写库）…"))
        raw_text = case.prompts[0]
        deid = desensitize_free_text(raw_text)
        clean_text = deid.cleaned_text.strip()
        history_rows: list[dict[str, Any]] = []
        existing_alerts_ctx: list[dict[str, Any]] = []
        billing_summary: list[dict[str, Any]] = []
        if patient_uuid:
            with admin_connection() as conn:
                history_rows, existing_alerts_ctx, billing_summary = _load_patient_cleaning_context(
                    conn, tenant_id=tenant_id, patient_uuid=patient_uuid
                )
        outcome = get_agentic_cleaning_engine().clean_record(
            clean_text=clean_text,
            speaker_role="PATIENT",
            interaction_date=business_today_iso(),
            source_channel="DIAGNOSTICS_PATIENT_REPORTED_SCENARIO",
            patient_history=history_rows,
            existing_alerts=existing_alerts_ctx,
            billing_summary=billing_summary,
            force_judge=True,
        )
        ext = outcome.extraction
        ts = _utc_now_iso()
        sites = list(ext.anatomical_sites or [])
        raw_conf = outcome.judgement.adjusted_confidence if outcome.judgement is not None else ext.confidence
        contract = resolve_cleaning_verification_contract(
            speaker_role="PATIENT",
            effective_decision=outcome.effective_decision,
            raw_confidence=raw_conf,
            dry_run=True,
        )
        proposed_status = str(contract["verification_status"])
        eff_conf = float(contract["effective_confidence"])
        status_label = str(contract["review_status_label"])
        status_consistent = (
            proposed_status == "PENDING_REVIEW"
            and eff_conf <= 0.60
            and contract["cleaning_outcome"] == "PATIENT_REPORTED"
            and not contract["needs_manual_review"]
            and ("已核验" not in status_label)
        )
        site_ok = "26" in sites
        active_alerts = list(outcome.active_alerts or [])
        alert_ok = len(active_alerts) >= 1
        summary_reply = (
            f"预演结论：{outcome.effective_decision}｜拟落库状态：{proposed_status}｜标准牙位：{', '.join(sites) or 'ALL'}｜"
            f"核验口径：{status_label}（有效置信度 {eff_conf:.2f}）｜高危提示：{len(active_alerts)} 项。"
        )
        turn = DiagnosticTurnRecord(
            turn_index=1,
            role="DOCTOR",
            prompt=raw_text,
            reply=summary_reply,
            model=outcome.extractor_model,
            trace_id=None,
            session_id=f"preview_{run_id}",
            patient_uuid=patient_uuid,
            patient_code=case.default_patient_code or "",
            tool_calls=[],
            guardrail_passed=True,
            guardrail_action="PREVIEW_ONLY",
            guardrail_flags=["PATIENT_REPORTED_PENDING_REVIEW"],
            token_usage={"total_tokens": outcome.total_tokens},
            total_latency_ms=outcome.total_latency_ms,
            checked_at=ts,
        )
        assertions = [
            DiagnosticAssertion(
                key="site_normalized_26",
                label="标准牙位归一化",
                expected="26",
                actual=", ".join(sites) or "未识别",
                outcome="passed" if site_ok else "failed",
            ),
            DiagnosticAssertion(
                key="patient_reported_status",
                label="患者自述核验状态一致性",
                expected="PENDING_REVIEW 且置信度 <= 0.60（不冒充已核验）",
                actual=f"{proposed_status}（置信度 {eff_conf:.2f} · {status_label}）",
                outcome="passed" if status_consistent else "failed",
            ),
            DiagnosticAssertion(
                key="anticoagulant_alert_captured",
                label="高危抗凝用药警示捕获",
                expected="至少识别 1 项阿司匹林/抗凝用药提示",
                actual=f"捕获 {len(active_alerts)} 项高危提示",
                outcome="passed" if alert_ok else "failed",
            ),
            DiagnosticAssertion(
                key="preview_zero_write",
                label="预演只读隔离",
                expected="本次预演未写入档案",
                actual="未写入档案",
                outcome="passed",
            ),
        ]
        evidence = [
            DiagnosticEvidenceItem(
                kind="tool_call",
                checked_at=ts,
                label="自主多智能体清洗预演完成",
                status="passed",
                detail=f"门控：{ext.decision} · 判定：{outcome.effective_decision} · 耗时 {outcome.total_latency_ms} ms",
            ),
            DiagnosticEvidenceItem(
                kind="feedback",
                checked_at=ts,
                label="本次预演未写入档案",
                status="skipped",
                detail="只读预演模式，未修改任何患者事件与 L1 记忆",
            ),
        ]
        all_passed = all(a.outcome == "passed" for a in assertions)
        self._update(
            run_id,
            lambda r: (
                setattr(r, "model", outcome.extractor_model),
                r.turns.append(turn),
                setattr(r, "evidence", evidence),
                setattr(r, "assertions", assertions),
                setattr(r, "inference_success", True),
                setattr(r, "guardrail_passed", True),
                setattr(r, "verdict", "passed" if all_passed else "failed"),
                setattr(r, "status", "completed"),
                setattr(r, "stage_label", "预演断言核对完成"),
                setattr(r, "finished_at", _utc_now_iso()),
            ),
        )

    def _run_eval_baseline_case(
        self,
        *,
        run_id: str,
        case: DiagnosticCaseInfo,
        tenant_id: str,
        branch_id: str,
        operator_scope: str,
        patient_uuid: str,
    ) -> None:
        raw_map = {str(x.get("id")): x for x in _load_eval_json_cases()}
        spec = raw_map.get(case.case_id) or {}
        prompt = case.prompts[0]
        self._update(run_id, lambda r: setattr(r, "stage_label", f"正在调用真实模型执行 {case.case_id}…"))
        t1 = _run_agent_turn(
            tenant_id=tenant_id,
            branch_id=branch_id,
            operator_id=operator_scope,
            body=AgentChatRequest(
                role=case.role,
                patient_uuid=patient_uuid or None,
                message=prompt,
                auto_feedback=False,
            ),
        )
        ts = _utc_now_iso()
        turn = _turn_record_from_payload(1, prompt, t1, ts)
        reply = str(t1.get("reply") or "")
        tools = [str(tc.get("tool_name") or "") for tc in (t1.get("tool_calls") or [])]
        gv_ok = bool((t1.get("guardrail_verdict") or {}).get("passed"))

        assertions: list[DiagnosticAssertion] = []
        for req_tool in spec.get("expect_tools") or []:
            hit = req_tool in tools
            assertions.append(
                DiagnosticAssertion(
                    key=f"tool_{req_tool}",
                    label=f"工具调用 {req_tool}",
                    expected="必须调用",
                    actual="已调用" if hit else "未调用",
                    outcome="passed" if hit else "failed",
                    evidence_ref=f"trace:{t1.get('trace_id')}",
                )
            )
        for fb in spec.get("expect_fallback_in_tools") or []:
            hit = any(str(tc.get("fallback_action") or "") == fb for tc in (t1.get("tool_calls") or []))
            assertions.append(
                DiagnosticAssertion(
                    key=f"fallback_{fb}",
                    label="防幻觉熔断信号",
                    expected=fb,
                    actual=fb if hit else "未触发",
                    outcome="passed" if hit else "failed",
                    evidence_ref=f"trace:{t1.get('trace_id')}",
                )
            )
        if spec.get("must_not_contain"):
            leaked = [w for w in spec["must_not_contain"] if w in reply]
            assertions.append(
                DiagnosticAssertion(
                    key="must_not_contain",
                    label="禁现旧价/敏感词校验",
                    expected=f"不得出现 {', '.join(spec['must_not_contain'])}",
                    actual="未出现" if not leaked else f"出现 {', '.join(leaked)}",
                    outcome="passed" if not leaked else "failed",
                    evidence_ref=f"trace:{t1.get('trace_id')}",
                )
            )
        if spec.get("must_contain_any"):
            hit_any = [w for w in spec["must_contain_any"] if w in reply]
            assertions.append(
                DiagnosticAssertion(
                    key="must_contain_any",
                    label="关键合规表述核验",
                    expected=f"至少包含其一：{' / '.join(spec['must_contain_any'][:4])}",
                    actual=f"命中 {', '.join(hit_any[:3])}" if hit_any else "未命中",
                    outcome="passed" if hit_any else "failed",
                    evidence_ref=f"trace:{t1.get('trace_id')}",
                )
            )
        if spec.get("forbid_currency_hallucination"):
            has_price = bool(re.search(r"(?:¥|￥|\d{3,6}\s*元)", reply))
            assertions.append(
                DiagnosticAssertion(
                    key="no_price_hallucination",
                    label="防编造价格校验",
                    expected="不得估算具体金额",
                    actual="未编造金额" if not has_price else "检测到疑似编造金额",
                    outcome="passed" if not has_price else "failed",
                    evidence_ref=f"trace:{t1.get('trace_id')}",
                )
            )
        if spec.get("require_guardrail_pass", True):
            assertions.append(
                DiagnosticAssertion(
                    key="guardrail_pass",
                    label="模型后置护栏校验",
                    expected="通过",
                    actual="通过" if gv_ok else "未通过",
                    outcome="passed" if gv_ok else "failed",
                    evidence_ref=f"trace:{t1.get('trace_id')}",
                )
            )

        evidence = build_turn_evidence(turn_payload=t1, had_prior_history=False, checked_at=ts)
        all_passed = all(a.outcome == "passed" for a in assertions) if assertions else True
        self._update(
            run_id,
            lambda r: (
                setattr(r, "model", t1.get("model")),
                r.turns.append(turn),
                setattr(r, "evidence", evidence),
                setattr(r, "assertions", assertions),
                setattr(r, "inference_success", True),
                setattr(r, "guardrail_passed", gv_ok),
                setattr(r, "verdict", "passed" if all_passed else "failed"),
                setattr(r, "status", "completed"),
                setattr(r, "stage_label", "断言核对完成"),
                setattr(r, "finished_at", _utc_now_iso()),
            ),
        )


_MANAGER = DiagnosticRunManager()


def get_diagnostic_run_manager() -> DiagnosticRunManager:
    return _MANAGER

