"""Step 5 MCP/API 网关强类型 Pydantic 请求模型与操作员鉴权上下文。"""

from __future__ import annotations

from typing import Any, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, Field, field_validator, model_validator

from dental_hub.knowledge.terminology import get_normalizer

OperatorRole = Literal["DOCTOR", "NURSE", "CONSULTANT", "FRONT_DESK", "IMAGING", "ADMIN", "SYSTEM"]
McpTransport = Literal["mcp_http", "mcp_stdio", "internal_mcp", "worker_mcp", "rest_http"]
VersionSource = Literal["request", "internal_contract", "absent", "unknown"]
ValidationOutcome = Literal["accepted", "rejected", "unknown"]
ActualNativeEngine = Literal["rust_core", "python_fallback", "not_invoked", "unknown"]


class OperatorContext(BaseModel):
    """每次 MCP 工具调用必须携带的鉴权与多租户上下文（由网关从 JWT / Header / 会话解析）。"""

    tenant_id: str = Field(default="LOCAL_TEST_TENANT", min_length=1, max_length=64)
    branch_id: str = Field(default="BRANCH_DEMO_01", min_length=1, max_length=64)
    operator_id: str = Field(..., min_length=1, max_length=64)
    operator_role: OperatorRole
    agent_id: str = Field(default="LOCAL_AGENT_GATEWAY", min_length=1, max_length=64)
    trace_id: str = Field(default_factory=lambda: str(uuid4()))
    parent_trace_id: str | None = Field(default=None, max_length=64)
    transport: McpTransport = Field(default="mcp_http")
    mcp_protocol_version: str | None = Field(default=None, max_length=24)
    requested_protocol_version: str | None = Field(default=None, max_length=24)
    negotiated_protocol_version: str | None = Field(default=None, max_length=24)
    version_source: VersionSource | None = Field(default=None)
    validation_outcome: ValidationOutcome | None = Field(default=None)


def _validate_and_normalize_fdi(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    norm = get_normalizer().normalize_token(cleaned)
    if not norm:
        raise ValueError(f"非法口腔牙位编码 '{value}'，必须符合 ISO 3950 FDI 标准或合法别名（如 36、左下6、ALL、00）")
    return norm


# =========================================================================
# 8 大核心受控语义工具入参模型（5 只读 + 3 受控写草稿）
# =========================================================================

class GetPatientMemoryBundleInput(BaseModel):
    patient_uuid: UUID
    recent_limit: int = Field(default=3, ge=1, le=10)


class GetPatientClinicalTimelineInput(BaseModel):
    patient_uuid: UUID
    anatomical_site: str | None = Field(default=None, max_length=32)
    include_patient_reported: bool = Field(default=False)
    limit: int = Field(default=20, ge=1, le=100)

    @field_validator("anatomical_site")
    @classmethod
    def _check_fdi(cls, v: str | None) -> str | None:
        return _validate_and_normalize_fdi(v)


class QueryPricingInventoryInput(BaseModel):
    implant_packages_only: bool = Field(default=False, description="只查种植牙套餐，排除骨粉等材料和附加手术费")
    keyword: str | None = Field(default=None, max_length=100)
    category: str | None = Field(default=None, max_length=32)
    item_code: str | None = Field(default=None, max_length=64)
    limit: int = Field(default=10, ge=1, le=50)


class SearchMedicalSopInput(BaseModel):
    include_terms: bool = Field(default=False, description="附带仅供检索的词典直接命中项")
    query: str = Field(..., min_length=1, max_length=300)
    doc_type: str | None = Field(default=None, max_length=32)
    clinical_category: str | None = Field(default=None, max_length=32)
    top_k: int = Field(default=5, ge=1, le=10)
    min_score_threshold: float = Field(default=0.08, ge=0.0, le=1.0)


class QueryScheduleBookingInput(BaseModel):
    patient_uuid: UUID
    procedure_type: str = Field(..., min_length=1, max_length=64)
    doctor_id: str | None = Field(default=None, max_length=64)
    doctor_name: str | None = Field(default=None, max_length=64)
    requested_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    requested_start_time: str | None = Field(default=None, pattern=r"^\d{2}:\d{2}$")
    duration_minutes: int | None = Field(default=None, ge=10, le=240)
    material_item_code: str | None = Field(default=None, max_length=64)
    patient_reported_note: str = Field(default="", max_length=500)


class CreateEmrDraftInput(BaseModel):
    patient_uuid: UUID
    anatomical_site: str = Field(..., min_length=1, max_length=32)
    chief_complaint: str = Field(..., min_length=1, max_length=300)
    clinical_note: str = Field(..., min_length=1, max_length=2000)
    diagnosis_code: str | None = Field(default=None, max_length=32)
    procedure_code: str | None = Field(default=None, max_length=64)
    prescribed_medications: list[str] = Field(default_factory=list, max_length=20)
    citations: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("anatomical_site")
    @classmethod
    def _check_fdi_required(cls, v: str) -> str:
        norm = _validate_and_normalize_fdi(v)
        if not norm:
            raise ValueError("anatomical_site 不能为空")
        return norm


class CreateFollowupDraftInput(BaseModel):
    patient_uuid: UUID
    channel: Literal["WECHAT", "SMS"] = "WECHAT"
    trigger_reason: str = Field(..., min_length=1, max_length=128)
    message_content: str = Field(..., min_length=1, max_length=1000)
    citations: list[str] = Field(default_factory=list, max_length=20)


class CreateAppointmentDraftInput(BaseModel):
    patient_uuid: UUID
    procedure_type: str = Field(..., min_length=1, max_length=64)
    doctor_id: str = Field(..., min_length=1, max_length=64)
    appointment_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    start_time: str = Field(..., pattern=r"^\d{2}:\d{2}$")
    duration_minutes: int | None = Field(default=None, ge=10, le=240)
    material_item_code: str | None = Field(default=None, max_length=64)
    patient_reported_note: str = Field(default="", max_length=500)
    notes: str = Field(default="", max_length=500)
    citations: list[str] = Field(default_factory=list, max_length=20)


# =========================================================================
# 配套闭环工具入参模型（医患回流清洗 + 后置三道防幻觉校验）
# =========================================================================

class FeedbackMessageInput(BaseModel):
    source_trace_id: str | None = Field(default=None, max_length=64)
    speaker: Literal["DOCTOR", "PATIENT", "AGENT", "CLINIC_STAFF"]
    text: str = Field(..., min_length=1, max_length=2000)
    message_id: str | None = Field(default=None, max_length=64)


class SubmitInteractionFeedbackInput(BaseModel):
    patient_uuid: UUID
    source_channel: str = Field(default="AGENT_PATIENT_FOLLOWUP", max_length=64)
    interaction_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    doctor_id: str | None = Field(default=None, max_length=64)
    is_synthetic: bool = Field(default=True)
    job_id: str | None = Field(default=None, max_length=64)
    thread_id: str | None = Field(default=None, max_length=64)
    source_trace_id: str | None = Field(default=None, max_length=64)
    messages: list[FeedbackMessageInput] = Field(..., min_length=1, max_length=50)


class VerifyAgentResponseInput(BaseModel):
    proposed_text: str = Field(..., min_length=1, max_length=6000)
    patient_uuid: UUID | None = None
    tool_snapshots: list[dict[str, Any]] = Field(default_factory=list)
    extra_patient_risk_text: str = Field(default="", max_length=1000)
    require_citation: bool = False
    strict_price_grounding: bool = True
    verify_in_db: bool = True


class RegisterNewPatientIntakeInput(BaseModel):
    """陌生新客/潜客线上预建档入参（真实 PII 仅写本地加密 Vault，中台仅存不可逆 UUID 与脱敏画像）。"""

    full_name: str = Field(..., min_length=1, max_length=64)
    phone: str | None = Field(default=None, pattern=r"^1[3-9]\d{9}$")
    synthetic_intake_id: UUID | None = None
    unverified_phone: str | None = Field(default=None, pattern=r"^1[3-9][0-9]{9}$")
    gender: Literal["MALE", "FEMALE", "UNKNOWN"] = "UNKNOWN"
    age_years: int | None = Field(default=None, ge=0, le=120)
    birth_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    chief_complaint: str = Field(..., min_length=1, max_length=500)
    anatomical_site: str | None = Field(default=None, max_length=32)
    allergies: list[str] = Field(default_factory=list, max_length=20)
    systemic_conditions: list[str] = Field(default_factory=list, max_length=20)
    medications: list[str] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def validate_intake_identity(self):
        if self.synthetic_intake_id is not None:
            if self.phone is not None:
                raise ValueError("本地新客联络号码须标记为待核实")
        elif self.phone is None or self.unverified_phone is not None:
            raise ValueError("正式建档需提供已验证的手机号")
        return self

    @field_validator("anatomical_site")
    @classmethod
    def _check_intake_fdi(cls, v: str | None) -> str | None:
        return _validate_and_normalize_fdi(v)


# =========================================================================
# 阶段三新增收编的标准 MCP 临床工具入参模型（3D 清洗/审签、对话轮次、受控身份）
# =========================================================================

ToothConditionLiteral = Literal[
    "HEALTHY",
    "MISSING",
    "IMPLANT",
    "ROOT_CANAL",
    "CROWN",
    "FILLING",
    "CARIES",
    "IMPACTED",
    "PERIO",
]


class ToothAnnotationToolInput(BaseModel):
    fdi: str = Field(..., min_length=2, max_length=2)
    condition: ToothConditionLiteral = "HEALTHY"
    note: str = Field(default="", max_length=300)
    patient_note: str = Field(default="", max_length=300)


class CleanDentalTwinFromXrayInput(BaseModel):
    patient_uuid: UUID
    asset_id: UUID
    source_encounter_id: UUID | None = None
    source_order_id: UUID | None = None
    modality: Literal["PANORAMIC", "PERIAPICAL", "PHOTO", "OTHER"] = "PANORAMIC"
    region: str = Field(default="", max_length=120)
    clinical_question: str = Field(default="", max_length=600)
    xray_description: str = Field(default="", max_length=1200)
    clinical_notes: str = Field(default="", max_length=4000)
    simulation_teeth: list[ToothAnnotationToolInput] | None = Field(default=None, max_length=32)
    captured_by_staff_id: str = Field(default="IMAGING_AI_AGENT", max_length=64)
    captured_by_name: str = Field(default="影像 AI Agent", max_length=64)
    ordered_by_doctor_id: str | None = Field(default=None, max_length=64)
    idempotency_key: str | None = Field(default=None, max_length=128)


class CleanClinicalExamInput(BaseModel):
    patient_uuid: UUID
    source_encounter_id: UUID
    event_kind: str = Field(default="SIGNED_NOTE", max_length=40)
    clinical_text: str = Field(..., min_length=1, max_length=4000)
    doctor_id: str | None = Field(default=None, max_length=64)
    tooth_findings: list[dict[str, str]] = Field(default_factory=list, max_length=32)
    plan_items: list[dict[str, Any]] = Field(default_factory=list, max_length=20)
    idempotency_key: str | None = Field(default=None, max_length=128)


class SaveDentalSnapshotInput(BaseModel):
    patient_uuid: UUID
    scan_modality: Literal["INTRAORAL_3D", "CBCT_3D", "PANORAMIC_MAPPED", "CLINICAL_CHART"] = "INTRAORAL_3D"
    teeth_state: list[ToothAnnotationToolInput] = Field(default_factory=list, max_length=32)
    summary_note: str = Field(default="", max_length=1000)
    source_encounter_id: UUID | None = None
    source_order_id: UUID | None = None
    source_asset_ids: list[UUID] = Field(default_factory=list, max_length=20)
    auto_release_for_patient: bool = False
    doctor_review_note: str = Field(default="", max_length=1000)
    patient_friendly_summary: str = Field(default="", max_length=1000)
    staff_display_name: str | None = Field(default=None, max_length=64)


class ReleaseDentalSnapshotInput(BaseModel):
    patient_uuid: UUID
    snapshot_id: UUID
    teeth_state: list[ToothAnnotationToolInput] | None = Field(default=None, max_length=32)
    doctor_review_note: str = Field(default="", max_length=1000)
    patient_friendly_summary: str = Field(default="", max_length=1000)
    staff_display_name: str | None = Field(default=None, max_length=64)


class ReviewActionDraftInput(BaseModel):
    draft_id: UUID
    decision: Literal["APPROVED", "REJECTED"]
    review_note: str = Field(default="", max_length=500)


class RunClinicalAgentTurnInput(BaseModel):
    session_id: str | None = Field(default=None, max_length=64)
    role: Literal["DOCTOR", "FRONT_DESK"] = "FRONT_DESK"
    patient_uuid: str | None = Field(default=None, max_length=64)
    message: str = Field(..., min_length=1, max_length=2000)
    auto_feedback: bool = False
    max_tool_rounds: int = Field(default=5, ge=1, le=8)
    client_turn_id: str | None = Field(default=None, max_length=128)


class ResolvePatientDeliveryIdentityInput(BaseModel):
    patient_uuid: UUID | None = None
    patient_uuids: list[UUID] = Field(default_factory=list, max_length=120)
    purpose: str = Field(..., min_length=2, max_length=128, description="明文姓名触达用途声明（强制写入脱敏审计日志）")
    encounter_id: UUID | None = None

    @model_validator(mode="after")
    def _validate_target(self):
        if self.patient_uuid is None and not self.patient_uuids:
            raise ValueError("必须提供 patient_uuid 或非空 patient_uuids")
        return self

# --- Merged from clinical_labels.py ---
"""固定业务枚举加展示标签，不改动原始码、自由文本、审计内容与身份信息。"""
LABELS = {
    "BRANCH_DEMO_01":"总院示范门诊","PLAN_CLINICAL":"临床诊疗方案","ALLERGY_PENDING_VERIFY":"过敏史待核实",
    "HIGH":"高危","LOW":"低危","MEDIUM":"中危","PANORAMIC":"全景片","PRICE_MISMATCH":"价格核验拦截",
    "SOP_STRICT_REFUSAL":"缺少可靠知识依据","DOCTOR":"主治医生","ADMIN":"机构管理员","NURSE":"护理人员",
    "IMAGING":"影像人员","FRONT_DESK":"智能客服","PATIENT_REPORTED":"患者自述","TREATMENT_PLAN":"诊疗方案",
    "VERIFIED":"已核验","CONFLICT_PENDING":"冲突已隔离","SUPERSEDED":"已替代","EXTRACTED":"已提取",
    "PENDING_REVIEW":"待核实","RELEASED_TO_PATIENT":"已向患者发布","PATIENT":"患者","SYSTEM":"系统",
    "DIAGNOSIS":"诊断","PROCEDURE":"处置","EXAM":"检查","PRESCRIPTION":"处方",
}
for code,zh in {"CARIES":"龋坏","MISSING":"缺牙","IMPACTED":"阻生齿","HEALTHY":"健康","CROWN":"牙冠",
                "ROOT_CANAL":"根管治疗","IMPLANT":"种植体","FILLED":"已充填","FILLING":"充填"}.items():
    LABELS["XRAY3D_"+code]="影像 · "+zh
    LABELS["DX_"+code]=zh

def labels(data):
    if isinstance(data,list):
        return [labels(row) for row in data]
    if not isinstance(data,dict):
        return data
    result=dict(data)
    for k,v in data.items():
        if k in ("items","alerts","allergies","clinical_alerts","events","conflicting_history","timeline","identity"):
            result[k]=labels(v)
        if k=="guardrail_flags" and isinstance(v,list):
            result["guardrail_flags_label"]=[LABELS.get(code,code) for code in v]
        elif k in ("branch_id","code","standard_code","event_type","severity","modality","verification_status",
                   "operator_role","primary_role","status","source_system","last_audit_rule") and isinstance(v,str) and v in LABELS:
            result.setdefault(k+"_label",LABELS[v])
    return result

