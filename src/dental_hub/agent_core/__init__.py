"""口腔医疗数据中台内置核心智能体引擎（统一经 McpDispatcher 内部 MCP 通道调度，零直绕）。"""

from .role_agent import (
    ClinicAgentRole,
    EVALUATION_TOOLS,
    PORTAL_AVAILABILITY_QUESTION,
    ROLE_EXPOSED_TOOLS,
    SCHEDULE_TOOL,
    AgentTurnResult,
    DentalRoleAgent,
    _build_openai_tool_specs,
    _build_system_prompt,
    resolve_patient_uuid,
)

__all__ = [
    "ClinicAgentRole",
    "EVALUATION_TOOLS",
    "PORTAL_AVAILABILITY_QUESTION",
    "ROLE_EXPOSED_TOOLS",
    "SCHEDULE_TOOL",
    "AgentTurnResult",
    "DentalRoleAgent",
    "_build_openai_tool_specs",
    "_build_system_prompt",
    "resolve_patient_uuid",
]
