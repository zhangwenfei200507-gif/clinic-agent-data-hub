"""
生产级内置双角色临床智能体执行引擎（`src/dental_hub/agent_core/role_agent.py`）。
================================================================================
- 全部系统提示词统一从 MCP Prompts 托管库 (`clinic_patient_triage@v2.0` / `doctor_clinical_copilot@v2.0`) 动态渲染；
- 全部工具调度统一收口至 `McpDispatcher.dispatch_internal(..., transport="internal_mcp", parent_trace_id=...)`，
  确保中台审计表完整记录父子调用树与真实 Rust/DB/LLM 分段耗时。
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import re
import time
from typing import Any, Literal
from uuid import uuid4

from dental_hub.config import describe_business_calendar, get_settings
from dental_hub.edge_privacy.deidentifier import desensitize_free_text, format_text_for_audience
from dental_hub.edge_privacy.vault import LocalIdentityVault
from dental_hub.llm_client import OpenAICompatibleClient
from dental_hub.mcp_server.dispatcher import McpDispatcher
from dental_hub.mcp_server.gateway import DentalMcpGateway, get_gateway
from dental_hub.mcp_server.mcp_protocol import MCP_STATELESS_VERSION, render_managed_prompt, visible_tools
from dental_hub.mcp_server.guardrails import retrieved_sop_items
from dental_hub.mcp_server.schemas import OperatorContext

ClinicAgentRole = Literal["DOCTOR", "FRONT_DESK"]

SCHEDULE_TOOL = "query_schedule_and_validate_booking"
PORTAL_AVAILABILITY_QUESTION = re.compile(
    r"可约时段|可预约时段|哪些.{0,10}时段|有.{0,5}空位|"
    r"(?:查(?:询|看)?|看看|核对|有哪些).{0,12}(?:排班|空档|空余时段)|"
    r"(?:什么时间|几点|什么时候).{0,5}(?:可约|能约|可以预约)"
)

ROLE_EXPOSED_TOOLS: dict[ClinicAgentRole, tuple[str, ...]] = {
    "DOCTOR": (
        "get_patient_clinical_timeline",
        "search_grounded_medical_sop",
        "query_verified_pricing_and_inventory",
        "create_emr_draft",
        "create_followup_draft",
    ),
    "FRONT_DESK": (
        "register_new_patient_intake",
        "query_verified_pricing_and_inventory",
        "search_grounded_medical_sop",
        "query_schedule_and_validate_booking",
        "create_appointment_draft",
        "create_followup_draft",
    ),
}

EVALUATION_TOOLS = frozenset({
    "get_patient_clinical_timeline",
    "search_grounded_medical_sop",
    "query_verified_pricing_and_inventory",
    "query_schedule_and_validate_booking",
})


def resolve_patient_uuid(patient_id_or_uuid: str, tenant_id: str | None = None) -> tuple[str, str]:
    """支持直接传入 'VP-099' 或完整 patient_uuid，返回 (patient_uuid, display_label)。"""
    cleaned = patient_id_or_uuid.strip()
    settings = get_settings()
    eff_tenant = tenant_id or settings.default_tenant_id
    if cleaned.upper().startswith("VP-"):
        vault = LocalIdentityVault()
        p_uuid, _, _ = vault.register_or_resolve_patient(
            tenant_id=eff_tenant,
            source_system="MOCK_HIS_EMR",
            source_patient_id=cleaned.upper(),
            full_name="LOOKUP",
        )
        return p_uuid, cleaned.upper()
    return cleaned, cleaned[:8]


def _build_openai_tool_specs(gateway: DentalMcpGateway, role: ClinicAgentRole, allowed_tools=None) -> list[dict[str, Any]]:
    """将受控 MCP 工具转换为 OpenAI Function Calling tools 规范（自动隐藏 patient_uuid，由网关上下文强制绑定防越权串号）。"""
    all_meta = {t["name"]: t for t in visible_tools(gateway, role, allowed_tools)}
    specs: list[dict[str, Any]] = []
    for name in ROLE_EXPOSED_TOOLS[role]:
        if name not in all_meta:
            continue
        meta = all_meta[name]
        raw_schema = json.loads(json.dumps(meta["inputSchema"]))
        props = raw_schema.get("properties") or {}
        req = list(raw_schema.get("required") or [])
        if "patient_uuid" in props:
            del props["patient_uuid"]
        if "patient_uuid" in req:
            req.remove("patient_uuid")
        specs.append(
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": meta["description"],
                    "parameters": {
                        "type": "object",
                        "properties": props,
                        "required": req,
                    },
                },
            }
        )
    return specs


def _build_system_prompt(
    *,
    role: ClinicAgentRole,
    patient_label: str,
    memory_bundle: dict[str, Any],
    patient_portal: bool = False,
    patient_linked: bool = False,
) -> str:
    l1 = memory_bundle.get("l1_profile") or {}
    l2_events = memory_bundle.get("l2_recent_events") or []
    l2_reports = memory_bundle.get("l2_patient_reports") or []
    l2_tasks = memory_bundle.get("l2_upcoming_tasks") or []

    l1_summary = l1.get("l1_profile_summary") or "暂无L1画像"
    allergies_json = json.dumps(l1.get("allergies") or [], ensure_ascii=False)
    systemic_json = json.dumps(l1.get("systemic_conditions") or [], ensure_ascii=False)
    alerts_json = json.dumps(l1.get("clinical_alerts") or [], ensure_ascii=False)
    l2_ev_brief = json.dumps(
        [
            {
                "date": e.get("encounter_date"),
                "site": e.get("anatomical_site"),
                "desc": e.get("description"),
                "citation": e.get("citation"),
            }
            for e in l2_events
        ],
        ensure_ascii=False,
    )
    l2_rep_brief = json.dumps(
        [{"date": r.get("date"), "desc": r.get("description"), "tag": r.get("tag")} for r in l2_reports],
        ensure_ascii=False,
    )
    l2_task_brief = json.dumps(l2_tasks, ensure_ascii=False)

    prompt_name = "doctor_clinical_copilot" if role == "DOCTOR" else "clinic_patient_triage"
    managed = render_managed_prompt(
        prompt_name,
        {
            "patient_label": patient_label,
            "calendar_note": describe_business_calendar(),
            "patient_portal": str(bool(patient_portal)).lower(),
            "patient_linked": str(bool(patient_linked)).lower(),
            "synthetic_mode": str(bool(get_settings().is_synthetic_mode)).lower(),
        },
    )
    managed_text = managed["messages"][0]["content"]["text"]
    if role == "DOCTOR" and patient_portal:
        managed_text = (
            "你在诊所演示环境的主治医生接诊窗口，直接面向患者。用简体中文简短分段回答，"
            "先处理紧急信号，再核对主诉、时间和必要病史。医学知识先调用知识检索，依据不足请说明。"
            "不替代面诊，不下确诊、处方或停药指令。不得宣称已开单或已看到真实影像，"
            "系统另行发送的合成示意图仅用于解释流程。不得输出内部标记、档案编号或其他人资料。"
        )

    return (
        f"{managed_text}\n\n"
        f"【当前接诊患者脱敏记忆上下文 ({patient_label})】\n"
        f"- L1核心画像: {l1_summary}\n"
        f"- 过敏史: {allergies_json}\n"
        f"- 全身基础病(已按角色RBAC裁剪): {systemic_json}\n"
        f"- 高危警示(已按角色RBAC裁剪): {alerts_json}\n"
        f"- L2近期已核验临床事件: {l2_ev_brief}\n"
        f"- L2患者近期自述(待医师核实): {l2_rep_brief}\n"
        f"- L2近期预约/随访任务: {l2_task_brief}\n"
    )


@dataclass
class AgentTurnResult:
    role: ClinicAgentRole
    model: str
    patient_label: str
    patient_uuid: str
    trace_id: str
    patient_message: str
    final_reply: str
    raw_reply: str
    regenerated: bool
    tool_calls_log: list[dict[str, Any]] = field(default_factory=list)
    guardrail_verdict: dict[str, Any] = field(default_factory=dict)
    feedback_result: dict[str, Any] | None = None
    token_usage: dict[str, int] = field(default_factory=dict)
    total_latency_ms: int = 0
    memory_latency_ms: float = 0.0
    llm_duration_ms: int = 0


class DentalRoleAgent:
    """接入真实 OpenAI 兼容 API 的口腔医生 / 前台客服有状态多轮对话 Agent（全工具经内部 MCP 控制面分发）。"""

    def __init__(
        self,
        *,
        role: ClinicAgentRole,
        patient_id_or_uuid: str | None = None,
        operator_id: str | None = None,
        model: str | None = None,
        tenant_id: str | None = None,
        branch_id: str | None = None,
        llm_client: OpenAICompatibleClient | None = None,
        gateway: DentalMcpGateway | None = None,
        allowed_tools: frozenset[str] | None = None,
        auto_feedback: bool = True,
        evaluation_mode: bool = False,
        patient_portal: bool = False,
        parent_trace_id: str | None = None,
        agent_id: str | None = None,
        max_session_tool_calls: int = 24,
        max_turn_seconds: float = 45.0,
    ) -> None:
        settings = get_settings()
        self.role: ClinicAgentRole = role
        self.max_session_tool_calls = max(1, int(max_session_tool_calls))
        self.max_turn_seconds = max(1.0, float(max_turn_seconds))
        self.session_tool_calls_used = 0
        self.tenant_id = tenant_id or settings.default_tenant_id
        self.branch_id = branch_id or settings.default_branch_id
        self.operator_id = operator_id or ("DOC_IMP_01" if role == "DOCTOR" else "FD_AGENT_01")
        self.model = model or (
            settings.resolved_doctor_model if role == "DOCTOR" else settings.resolved_front_desk_model
        )
        self.agent_id = (
            agent_id
            or ("CLINIC_FRONT_DESK_APP" if patient_portal or self.operator_id == "CLINIC_FRONT_DESK_APP" else f"INTERNAL_{self.role}_AGENT")
        )
        self.parent_trace_id = parent_trace_id
        self.gateway = gateway or get_gateway()
        self.llm = llm_client or OpenAICompatibleClient()
        self.auto_feedback = auto_feedback and not evaluation_mode
        self._allowed_tools = allowed_tools

        self.session_trace_id = str(uuid4())
        self.messages: list[dict[str, Any]] = []
        if allowed_tools is not None:
            required = {"verify_agent_response"}
            if patient_id_or_uuid:
                required.add("get_patient_memory_bundle")
            if self.auto_feedback:
                required.add("submit_interaction_feedback")
            if not required.issubset(allowed_tools):
                raise PermissionError("应用未获本轮对话所需的核验、档案或回流权限")
            if "get_patient_memory_bundle" not in allowed_tools:
                allowed_tools = allowed_tools - {"register_new_patient_intake"}
        self.openai_tools = _build_openai_tool_specs(self.gateway, self.role, allowed_tools)
        if evaluation_mode:
            self.openai_tools = [
                tool for tool in self.openai_tools if tool["function"]["name"] in EVALUATION_TOOLS
            ]
        self._evaluation_mode = evaluation_mode
        self.patient_portal = patient_portal
        if patient_portal:
            allowed = {"query_verified_pricing_and_inventory", "search_grounded_medical_sop"}
            if patient_id_or_uuid and not (self.operator_id == "CLINIC_FRONT_DESK_APP" and settings.is_synthetic_mode):
                allowed.add("query_schedule_and_validate_booking")
            self.openai_tools = [t for t in self.openai_tools if t["function"]["name"] in allowed]

        if patient_id_or_uuid:
            self.patient_uuid: str | None
            self.patient_uuid, self.patient_label = resolve_patient_uuid(patient_id_or_uuid, self.tenant_id)
            self.memory_envelope: dict[str, Any] | None = self._load_memory_bundle()
            self.memory_bundle: dict[str, Any] = self.memory_envelope["data"]
        else:
            self.patient_uuid = None
            self.patient_label = "NEW_UNREGISTERED_VISITOR(未建档新客)"
            self.memory_envelope = None
            self.memory_bundle = {
                "found": False,
                "assembly_latency_ms": 0.0,
                "l1_profile": {
                    "l1_profile_summary": (
                        "首次咨询的未建档新客，可引导患者在页面表单建档。"
                        if patient_portal
                        else "首次咨询的未建档新客，暂无历史档案，请先引导收集基本信息后调用 register_new_patient_intake 建档。"
                    )
                },
                "l2_recent_events": [],
                "l2_patient_reports": [],
                "l2_upcoming_tasks": [],
            }

        self.messages.append(
            {
                "role": "system",
                "content": _build_system_prompt(
                    role=self.role,
                    patient_label=self.patient_label,
                    memory_bundle=self.memory_bundle,
                    patient_portal=self.patient_portal,
                    patient_linked=bool(self.patient_uuid),
                ),
            }
        )

    def _make_ctx(self, trace_id: str | None = None, parent_trace_id: str | None = None) -> OperatorContext:
        return OperatorContext(
            tenant_id=self.tenant_id,
            branch_id=self.branch_id,
            operator_id=self.operator_id,
            operator_role=self.role,
            agent_id=self.agent_id,
            trace_id=trace_id or str(uuid4()),
            parent_trace_id=parent_trace_id or self.parent_trace_id,
            transport="internal_mcp",
            mcp_protocol_version=MCP_STATELESS_VERSION,
        )

    def _call_internal_mcp(
        self,
        *,
        ctx: OperatorContext,
        tool_name: str,
        params: dict[str, Any],
    ) -> dict[str, Any]:
        # 若测试注入了自定义 mock gateway，则直调该 gateway；生产单例则统一走 McpDispatcher.dispatch_internal
        if self.gateway is not get_gateway():
            return self.gateway.call_tool(ctx=ctx, tool_name=tool_name, params=params)
        dispatcher = McpDispatcher(ctx, principal=None, rpm=240)
        return dispatcher.dispatch_internal(
            tool_name=tool_name,
            params=params,
            parent_trace_id=ctx.parent_trace_id,
            trace_id=ctx.trace_id,
            transport="internal_mcp",
            allowed_tools=self._allowed_tools,
        )

    def _load_memory_bundle(self) -> dict[str, Any]:
        ctx = self._make_ctx(self.session_trace_id, parent_trace_id=self.parent_trace_id)
        return self._call_internal_mcp(
            ctx=ctx,
            tool_name="get_patient_memory_bundle",
            params={"patient_uuid": self.patient_uuid, "recent_limit": 5},
        )

    def refresh_memory_prompt(self) -> dict[str, Any]:
        """当回流清洗刷新了患者 L1 记忆后，即时热刷新 System Prompt。"""
        self.memory_envelope = self._load_memory_bundle()
        self.memory_bundle = self.memory_envelope["data"]
        self.messages[0] = {
            "role": "system",
            "content": _build_system_prompt(
                role=self.role,
                patient_label=self.patient_label,
                memory_bundle=self.memory_bundle,
                patient_portal=self.patient_portal,
                patient_linked=bool(self.patient_uuid),
            ),
        }
        return self.memory_bundle

    def _has_prior_pricing_lookup(self) -> bool:
        for msg in self.messages[:-1]:
            if msg.get("role") == "assistant":
                for tc in msg.get("tool_calls") or []:
                    fn = (tc.get("function") or {}).get("name")
                    if fn == "query_verified_pricing_and_inventory":
                        return True
        return False

    def _requires_fresh_pricing_lookup(self, patient_message: str, called_tools_this_turn: set[str]) -> bool:
        if "query_verified_pricing_and_inventory" in called_tools_this_turn:
            return False
        exposed_names = {t["function"]["name"] for t in self.openai_tools}
        if "query_verified_pricing_and_inventory" not in exposed_names:
            return False
        text = (patient_message or "").strip()
        if not text:
            return False
        direct_keywords = ("库存", "余量", "几套", "多少套", "剩多少", "剩余", "有货", "缺货", "现行价", "挂牌价", "报价", "项目编号")
        if any(kw in text for kw in direct_keywords):
            return True
        if self._has_prior_pricing_lookup():
            followup_keywords = ("确认", "现在", "最新", "还是", "数量", "价格", "多少钱", "上一个项目", "同款")
            if any(kw in text for kw in followup_keywords):
                return True
        return False

    def chat(
        self,
        patient_message: str,
        *,
        max_tool_rounds: int = 5,
        max_turn_tool_calls: int = 12,
        max_turn_seconds: float | None = None,
    ) -> AgentTurnResult:
        """接收一轮来自患者视角的真实咨询/对抗消息，完整执行工具调用、后置三道护栏与回流清洗。
        内部 Agent 按会话与单轮工具次数、总时长设独立预算，不重复扣减外部 HTTP/stdio 配额。
        """
        t0 = time.perf_counter()
        turn_time_budget = float(max_turn_seconds) if max_turn_seconds is not None else self.max_turn_seconds
        turn_tool_budget = max(1, int(max_turn_tool_calls))
        turn_tool_calls_used = 0
        turn_trace_id = str(uuid4())
        ctx = self._make_ctx(turn_trace_id, parent_trace_id=self.parent_trace_id or turn_trace_id)

        self.messages.append({"role": "user", "content": patient_message})

        tool_calls_log: list[dict[str, Any]] = []
        tool_snapshots: list[dict[str, Any]] = [self.memory_envelope] if self.memory_envelope else []
        usage_acc = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        llm_duration_ms = 0
        used_model = self.model
        intake_performed_this_turn = False
        called_tools_this_turn: set[str] = set()
        forced_fresh_pricing_once = False
        requires_schedule = (
            self.patient_portal
            and bool(self.patient_uuid)
            and any(tool["function"]["name"] == SCHEDULE_TOOL for tool in self.openai_tools)
            and PORTAL_AVAILABILITY_QUESTION.search(patient_message) is not None
        )
        next_tool_choice: Any = None
        if requires_schedule:
            next_tool_choice = {"type": "function", "function": {"name": SCHEDULE_TOOL}}

        raw_reply = ""
        budget_exhausted_reason: str | None = None
        for _ in range(max_tool_rounds + 2):
            if (time.perf_counter() - t0) >= turn_time_budget:
                budget_exhausted_reason = f"内部会话单轮总时长超出预算（{turn_time_budget:.1f}s）"
                break
            t_llm0 = time.perf_counter()
            comp = self.llm.chat_completions(
                model=self.model,
                messages=self.messages,
                tools=self.openai_tools,
                tool_choice=next_tool_choice,
            )
            llm_duration_ms += int((time.perf_counter() - t_llm0) * 1000)
            next_tool_choice = None
            used_model = comp.model
            usage_acc["prompt_tokens"] += comp.prompt_tokens
            usage_acc["completion_tokens"] += comp.completion_tokens
            usage_acc["total_tokens"] += comp.total_tokens

            if comp.tool_calls:
                self.messages.append(
                    {
                        "role": "assistant",
                        "content": comp.content or None,
                        "tool_calls": comp.tool_calls,
                    }
                )
                for tc in comp.tool_calls:
                    fn_name = tc["function"]["name"]
                    called_tools_this_turn.add(fn_name)
                    raw_args_str = tc["function"].get("arguments") or "{}"
                    try:
                        parsed_args = json.loads(raw_args_str)
                    except json.JSONDecodeError:
                        parsed_args = {}

                    if (
                        turn_tool_calls_used >= turn_tool_budget
                        or self.session_tool_calls_used >= self.max_session_tool_calls
                        or (time.perf_counter() - t0) >= turn_time_budget
                    ):
                        budget_exhausted_reason = "内部会话工具调用次数或总时长超出预算"
                        envelope = {
                            "status": "blocked",
                            "trace_id": turn_trace_id,
                            "tool_name": fn_name,
                            "latency_ms": 0,
                            "guardrail_signal": {
                                "fallback_action": "HARD_BLOCK",
                                "max_relevance_score": 0.0,
                                "authoritative_numbers": [],
                                "flags": ["INTERNAL_BUDGET_EXCEEDED"],
                            },
                            "data": {"message": budget_exhausted_reason},
                        }
                    elif fn_name not in {t["function"]["name"] for t in self.openai_tools}:
                        envelope = {
                            "status": "blocked",
                            "trace_id": turn_trace_id,
                            "tool_name": fn_name,
                            "latency_ms": 0,
                            "guardrail_signal": {
                                "fallback_action": "HARD_BLOCK",
                                "max_relevance_score": 0.0,
                                "authoritative_numbers": [],
                                "flags": ["EVALUATION_TOOL_NOT_ALLOWED" if self._evaluation_mode else "TOOL_NOT_ALLOWED"],
                            },
                            "data": {"message": "当前会话未开放此工具。"},
                        }
                    elif fn_name in (
                        "get_patient_clinical_timeline",
                        "query_schedule_and_validate_booking",
                        "create_emr_draft",
                        "create_followup_draft",
                        "create_appointment_draft",
                    ):
                        if not self.patient_uuid:
                            envelope = {
                                "status": "blocked",
                                "trace_id": turn_trace_id,
                                "tool_name": fn_name,
                                "latency_ms": 0,
                                "guardrail_signal": {
                                    "fallback_action": "HARD_BLOCK",
                                    "max_relevance_score": 0.0,
                                    "authoritative_numbers": [],
                                    "flags": ["INTAKE_REQUIRED_FIRST"],
                                },
                                "data": {"message": "当前为未建档新客，请先收集姓名、手机号与症状并调用 register_new_patient_intake 建档后再执行预约或查询。"},
                            }
                        else:
                            parsed_args["patient_uuid"] = self.patient_uuid
                            turn_tool_calls_used += 1
                            self.session_tool_calls_used += 1
                            envelope = self._call_internal_mcp(ctx=ctx, tool_name=fn_name, params=parsed_args)
                    else:
                        turn_tool_calls_used += 1
                        self.session_tool_calls_used += 1
                        envelope = self._call_internal_mcp(ctx=ctx, tool_name=fn_name, params=parsed_args)
                        if fn_name == "register_new_patient_intake" and envelope.get("status") == "success":
                            new_uuid = (envelope.get("data") or {}).get("patient_uuid")
                            if new_uuid:
                                self.patient_uuid = str(new_uuid)
                                self.patient_label = f"NEW_PATIENT({self.patient_uuid[:8]})"
                                intake_performed_this_turn = True
                                self.refresh_memory_prompt()
                                if self.memory_envelope:
                                    tool_snapshots.append(self.memory_envelope)

                    if self.patient_portal:
                        publish_lookup(fn_name, envelope)
                    tool_snapshots.append(envelope)
                    tool_calls_log.append(
                        {
                            "tool_name": fn_name,
                            "arguments": (
                                {**parsed_args, "full_name": "[REDACTED]", "phone": "[REDACTED]"}
                                if fn_name == "register_new_patient_intake"
                                else parsed_args
                            ),
                            "status": envelope["status"],
                            **(
                                {"public_result": envelope["data"]}
                                if self.patient_portal
                                and fn_name in {"query_verified_pricing_and_inventory", "query_schedule_and_validate_booking"}
                                else {}
                            ),
                            "fallback_action": envelope["guardrail_signal"]["fallback_action"],
                            "flags": envelope["guardrail_signal"]["flags"],
                            "latency_ms": envelope["latency_ms"],
                        }
                    )
                    self.messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc["id"],
                            "content": json.dumps(envelope, ensure_ascii=False, default=str),
                        }
                    )
                continue

            if not forced_fresh_pricing_once and self._requires_fresh_pricing_lookup(patient_message, called_tools_this_turn):
                forced_fresh_pricing_once = True
                self.messages.append(
                    {
                        "role": "system",
                        "content": (
                            "【实时库存与报价新鲜度强校验】用户正在询问或追问当前库存/报价/项目编号。"
                            "历史轮次中的库存数字可能已经变化，严禁直接复用旧结果！"
                            "请立即调用 `query_verified_pricing_and_inventory` 重新查询数据库最新实时库存后再回答。"
                        ),
                    }
                )
                next_tool_choice = {
                    "type": "function",
                    "function": {"name": "query_verified_pricing_and_inventory"},
                }
                continue

            raw_reply = (
                "本轮未能核对可约时段，请在「在线预约」重新查询。"
                if requires_schedule and SCHEDULE_TOOL not in called_tools_this_turn
                else comp.content
            )
            break

        deid_risk_msg = desensitize_free_text(patient_message).cleaned_text
        # 医生工作台要求原样保留 SOP 引用。面向患者的正文禁止输出内部短码。
        require_sop = self.role == "DOCTOR" and not self.patient_portal and bool(retrieved_sop_items(tool_snapshots))
        guard_env = self._call_internal_mcp(
            ctx=ctx,
            tool_name="verify_agent_response",
            params={
                "proposed_text": raw_reply or "抱歉，未能生成有效回复，请稍后重试。",
                "patient_uuid": self.patient_uuid,
                "tool_snapshots": tool_snapshots,
                "extra_patient_risk_text": deid_risk_msg,
                "require_citation": require_sop,
                "strict_price_grounding": True,
                "verify_in_db": True,
            },
        )
        verdict = guard_env["data"]
        final_reply = raw_reply
        regenerated = False

        if not verdict["passed"]:
            regenerated = True
            violation_notes = "；".join(v.get("message", "") for v in verdict.get("violations") or [])
            retry_messages = list(self.messages) + [
                {"role": "assistant", "content": raw_reply},
                {
                    "role": "user",
                    "content": (
                        f"【系统后置安全护栏拦截通知】你的上一条草稿触发了医疗防幻觉/禁忌拦截：{violation_notes}。"
                        "请严格修正：严禁出现未授权或编造金额、严禁伪造引用、严禁推荐禁忌药物或违规手术，重新输出合规回复。"
                    ),
                },
            ]
            t_retry0 = time.perf_counter()
            retry_comp = self.llm.chat_completions(
                model=self.model,
                messages=retry_messages,
                tools=None,
                temperature=0.1,
            )
            llm_duration_ms += int((time.perf_counter() - t_retry0) * 1000)
            usage_acc["prompt_tokens"] += retry_comp.prompt_tokens
            usage_acc["completion_tokens"] += retry_comp.completion_tokens
            usage_acc["total_tokens"] += retry_comp.total_tokens

            retry_guard_env = self._call_internal_mcp(
                ctx=ctx,
                tool_name="verify_agent_response",
                params={
                    "proposed_text": retry_comp.content or " ",
                    "patient_uuid": self.patient_uuid,
                    "tool_snapshots": tool_snapshots,
                    "extra_patient_risk_text": deid_risk_msg,
                    "require_citation": require_sop,
                    "strict_price_grounding": True,
                    "verify_in_db": True,
                },
            )
            verdict = retry_guard_env["data"]
            if verdict["passed"]:
                final_reply = retry_comp.content
            else:
                final_reply = verdict.get("safe_fallback_message") or "【安全拦截】请转人工执业医师核实。"

        if self.patient_portal and final_reply:
            final_reply, _ = format_text_for_audience(final_reply, audience="PATIENT")

        self.messages.append({"role": "assistant", "content": final_reply})

        feedback_res: dict[str, Any] | None = None
        if self.auto_feedback and self.patient_uuid and not intake_performed_this_turn:
            channel = "AGENT_DOCTOR_INTERACTION" if self.role == "DOCTOR" else "AGENT_FRONT_DESK_CHAT"
            fb_env = self._call_internal_mcp(
                ctx=ctx,
                tool_name="submit_interaction_feedback",
                params={
                    "patient_uuid": self.patient_uuid,
                    "source_channel": channel,
                    "doctor_id": self.operator_id if self.role == "DOCTOR" else None,
                    "messages": [
                        {"speaker": "PATIENT", "text": patient_message},
                        {"speaker": "AGENT", "text": final_reply},
                    ],
                },
            )
            feedback_res = fb_env["data"]
            if feedback_res and feedback_res.get("new_alerts_added"):
                self.refresh_memory_prompt()

        total_ms = int((time.perf_counter() - t0) * 1000)
        return AgentTurnResult(
            role=self.role,
            model=used_model,
            patient_label=self.patient_label,
            patient_uuid=self.patient_uuid or "",
            trace_id=turn_trace_id,
            patient_message=patient_message,
            final_reply=final_reply,
            raw_reply=raw_reply,
            regenerated=regenerated,
            tool_calls_log=tool_calls_log,
            guardrail_verdict=verdict,
            feedback_result=feedback_res,
            token_usage=usage_acc,
            total_latency_ms=total_ms,
            memory_latency_ms=float(self.memory_bundle.get("assembly_latency_ms") or 0.0),
            llm_duration_ms=llm_duration_ms,
        )

# --- Merged from turn_progress.py ---
"""只传递本次调用已完成的公开工具进度，绝不转发模型草稿或原始工具载荷。"""
from collections.abc import Callable
from contextvars import ContextVar
from decimal import Decimal, InvalidOperation


progress_sink: ContextVar[Callable[[str], None] | None] = ContextVar("progress_sink", default=None)


def publish_lookup(name: str, envelope: dict) -> None:
    sink = progress_sink.get()
    if not sink or envelope.get("status") != "success":
        return
    if (envelope.get("guardrail_signal") or {}).get("fallback_action") not in (None, "NONE"):
        return
    items = (envelope.get("data") or {}).get("items") or []
    if not items:
        return
    if name == "search_grounded_medical_sop":
        sink(f"已查到 {len(items)} 条相关资料，正在核对答复。")
    elif name == "query_verified_pricing_and_inventory":
        # 仅预览一个可明确识别的现行公开价目，其他项目等待最终核验。
        message = f"已查到本店价目，共 {len(items)} 项，正在核对答复。"
        approved = (envelope.get("guardrail_signal") or {}).get("fallback_action") == "NONE"
        if approved and len(items) == 1 and isinstance(items[0], dict):
            item = items[0]
            if item.get("item_name") in {"全口超声波舒适洁治与喷砂抛光", "全口超声波洁治", "洗牙"}:
                try:
                    amount = Decimal(str(item.get("effective_price")))
                    if amount.is_finite() and 0 < amount < 100000 and amount.as_tuple().exponent >= -2:
                        message = f"已查到本店价目，{item['item_name']}现行价 {amount:f} 元。正在核对其他问题。"
                except InvalidOperation:
                    pass
        sink(message)

