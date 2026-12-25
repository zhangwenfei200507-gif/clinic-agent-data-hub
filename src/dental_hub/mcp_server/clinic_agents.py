"""向后兼容导出层：生产内置 Agent 已迁至 `dental_hub.agent_core.role_agent` 并统一走内部 MCP 通道。"""

from dental_hub.agent_core.role_agent import (
    AgentTurnResult,
    ClinicAgentRole,
    DentalRoleAgent,
    EVALUATION_TOOLS,
    PORTAL_AVAILABILITY_QUESTION,
    ROLE_EXPOSED_TOOLS,
    SCHEDULE_TOOL,
    _build_openai_tool_specs,
    _build_system_prompt,
    resolve_patient_uuid,
)

__all__ = [
    "AgentTurnResult",
    "ClinicAgentRole",
    "DentalRoleAgent",
    "EVALUATION_TOOLS",
    "PORTAL_AVAILABILITY_QUESTION",
    "ROLE_EXPOSED_TOOLS",
    "SCHEDULE_TOOL",
    "_build_openai_tool_specs",
    "_build_system_prompt",
    "resolve_patient_uuid",
]
