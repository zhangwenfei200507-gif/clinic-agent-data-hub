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

from dental_hub.diagnostics.scenarios import (
    DiagnosticRunManager,
    build_turn_evidence,
    get_diagnostic_run_manager,
    list_diagnostic_cases,
    load_historical_recheck_summary,
)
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
