export type OperatorRole = 'ADMIN' | 'DOCTOR' | 'NURSE' | 'CONSULTANT' | 'FRONT_DESK' | 'SYSTEM'

export interface OperatorSession {
  operatorId: string
  operatorRole: OperatorRole
  tenantId: string
  branchId: string
  agentId: string
  apiKey: string
  bearerToken: string
}

export interface RateLimitInfo {
  limit: number | null
  remaining: number | null
  retryAfter: number | null
}

export interface HealthResponse {
  status: string
  service: string
  version: string
  mcp_protocol_version?: string
  app_env: string
  is_synthetic_mode: boolean
  auth_required: boolean
  rate_limit_enabled: boolean
  scheduler_enabled?: boolean
  scheduler_running?: boolean
  tools_count: number
}

export interface McpControlPlaneMetrics {
  protocol_version: string
  total_calls_24h: number
  blocked_calls_24h: number
  by_transport: Record<string, number>
  by_method: Record<string, number>
  cleaning_calls_24h: number
  cleaning_avg_ms: number
}

export interface RustKernelMetrics {
  engine: string
  version: string
  snapshot_version: number
  total_terms: number
  rules_count: number
  samples_24h: number
  p50_us: number
  p95_us: number
  fallback_count_24h: number
}

export interface MetricsOverview {
  status: string
  tenant_id: string
  patients_lifecycle: Record<string, number>
  knowledge_base: {
    active_golden_dictionaries: number
    active_knowledge_chunks: number
    semantic_1024_chunks: number
    semantic_coverage_pct: number
  }
  clinical_quality: {
    events_by_status: Record<string, number>
    drafts_by_status: Record<string, number>
  }
  gateway_audit_24h: {
    total_calls: number
    guardrail_triggered_calls: number
    guardrail_rate_pct: number
    avg_latency_ms: number
    p95_latency_ms: number
  }
  mcp_control_plane?: McpControlPlaneMetrics
  rust_kernel?: RustKernelMetrics
  incremental_watermarks: Record<string, string | null>
}

export interface AgentCallSummary {
  agent_id: string
  agent_name_zh?: string
  primary_role: string
  description?: string
  calls_24h: number
  blocked_24h: number
  p95_ms: number
  top_tools: { tool_name: string; tool_label_zh?: string; count: number }[]
}

export interface AgentInteractionStep {
  trace_id?: string
  seq_no: number
  span_id?: string
  parent_trace_id?: string | null
  is_child?: boolean
  tool_name: string
  tool_label_zh: string
  summary_zh: string
  primitive_kind?: 'Tool' | 'Resource' | 'Prompt' | string
  mcp_method?: string | null
  mcp_protocol_version?: string | null
  requested_protocol_version?: string | null
  negotiated_protocol_version?: string | null
  version_source?: string | null
  validation_outcome?: string | null
  actual_native_engine?: string | null
  resource_uri?: string | null
  transport?: string | null
  transport_label_zh?: string
  native_engine?: string
  native_version?: string
  native_duration_us?: number | null
  native_business_engine?: string | null
  native_business_invoked?: boolean | null
  native_audit_scrub_invoked?: boolean | null
  native_business_us?: number | null
  native_audit_scrub_us?: number | null
  db_duration_ms?: number | null
  llm_duration_ms?: number | null
  latency_ms: number
  guardrail_flags: string[]
  guardrail_flags_zh: string[]
  raw_input: Record<string, unknown>
  raw_output: Record<string, unknown>
  jsonrpc_source?: 'audit_snapshot_reconstruction'
  jsonrpc_request?: Record<string, unknown>
  jsonrpc_response?: Record<string, unknown>
}

export interface AgentInteractionItem {
  interaction_id: string
  trace_id: string
  agent_key: string
  agent_name_zh: string
  agent_role_zh: string
  patient_uuid: string | null
  patient_label: string
  guardrail_status: 'PASSED' | 'BLOCKED' | 'WARNING'
  guardrail_summary: string
  guardrail_flags: string[]
  guardrail_flags_zh: string[]
  input_label: string
  input_text: string
  output_label: string
  output_text: string
  capability_tags: string[]
  total_latency_ms: number
  created_at: string
  steps: AgentInteractionStep[]
}

export interface AgentInteractionsResponse {
  status: string
  total: number
  page: number
  page_size: number
  total_pages: number
  counts_by_agent: Record<string, number>
  items: AgentInteractionItem[]
}

export interface HourlyCallPoint {
  hour: string
  total_calls: number
  blocked_calls: number
}

export interface AuditTraceItem {
  trace_id: string
  parent_trace_id?: string | null
  span_id?: string | null
  seq_no: number
  agent_id: string
  operator_id: string
  operator_role: string
  tool_name: string
  tool_input: Record<string, unknown>
  guardrail_flags: string[]
  latency_ms: number
  transport?: string
  mcp_protocol_version?: string
  mcp_method?: string
  resource_uri?: string | null
  native_engine?: string
  native_version?: string | null
  native_duration_us?: number | null
  db_duration_ms?: number | null
  llm_duration_ms?: number | null
  created_at: string
}

export interface AgentCallsResponse {
  status: string
  period: string
  timezone: string
  total_agents: number
  hidden_test_agents?: number
  include_test_agents?: boolean
  total_traces: number
  page: number
  page_size: number
  total_pages: number
  mcp_control_plane?: McpControlPlaneMetrics
  rust_kernel?: RustKernelMetrics
  agents: AgentCallSummary[]
  hourly_series: HourlyCallPoint[]
  recent_traces: AuditTraceItem[]
}

export interface RegisteredApp {
  app_id: string
  app_name: string
  tenant_id: string
  branch_id: string
  allowed_roles: OperatorRole[]
  allowed_tools: string[] | null
  rate_limit_per_minute: number
  is_active: boolean
  created_at?: string
  api_key?: string
}

export interface CleaningFeedItem {
  uses?:string[]
  event_id: string
  patient_uuid: string
  encounter_date: string
  anatomical_site: string
  event_type: string
  standard_code: string | null
  raw_description: string
  evidence_spans?: {start:number;end:number;kind:string}[]
  native_parse?: {
    engine: string
    elapsed_us: number
    fdi_codes: string[]
    findings: Array<{
      fdi_code: string
      condition: string
      is_plan_only: boolean
      is_negated: boolean
      clause_excerpt: string
    }>
    surfaces: string[]
    clinical_signs: string[]
  }
  confidence_score: number
  verification_status: string
  cleaning_outcome: string
  source_system: string
  extractor_model: string | null
  char_start: number | null
  char_end: number | null
  updated_at: string | null
}

export interface CleaningOutcomeCounts {
  total_records: number
  VERIFIED: number
  PATIENT_REPORTED: number
  CONFLICT_ISOLATED: number
  EVIDENCE_ISOLATED: number
  SUPERSEDED: number
  DEDUPLICATED: number
  IGNORED: number
  RETRYING: number
}

export interface CleaningFeedResponse {
  quality?: {inputs:number;completed:number;covered:number;facts:number;duplicates:number;isolated:number;uses:number}
  status: string
  total: number
  page: number
  page_size: number
  total_pages: number
  outcome_counts?: CleaningOutcomeCounts
  auto_closed_summary: {
    total_events: number
    auto_closed_events: number
    auto_closed_ratio_pct: number
  }
  items: CleaningFeedItem[]
}

export interface ConflictingHistoryEvent {
  event_id: string
  encounter_date: string
  anatomical_site: string
  standard_code: string | null
  raw_description: string
  evidence_spans?: {start:number;end:number;kind:string}[]
  native_parse?: {
    engine: string
    elapsed_us: number
    fdi_codes: string[]
    findings: Array<{
      fdi_code: string
      condition: string
      is_plan_only: boolean
      is_negated: boolean
      clause_excerpt: string
    }>
    surfaces: string[]
    clinical_signs: string[]
  }
  confidence_score: number
  verification_status: string
  verified_by_billing: boolean
}

export interface ConflictItem {
  fact_decisions?: Array<{
    kind: string
    outcome: string
    evidence_quote: string
    sites: string[]
    char_start: number
    char_end: number
    reason?: string
  }>
  event_id: string
  patient_uuid: string
  encounter_date: string
  anatomical_site: string
  event_type: string
  standard_code: string | null
  raw_description: string
  evidence_spans?: {start:number;end:number;kind:string}[]
  native_parse?: {
    engine: string
    elapsed_us: number
    fdi_codes: string[]
    findings: Array<{
      fdi_code: string
      condition: string
      is_plan_only: boolean
      is_negated: boolean
      clause_excerpt: string
    }>
    surfaces: string[]
    clinical_signs: string[]
  }
  confidence_score: number
  verification_status: string
  source_system: string
  created_at: string | null
  updated_at: string | null
  last_audit_rule: string | null
  last_audit_detail: string | null
  judge_reasoning: string | null
  extractor_model: string | null
  judge_model: string | null
  raw_id: string | null
  evidence_quote: string | null
  char_start: number | null
  char_end: number | null
  structured_attributes: Record<string, unknown>
  conflicting_history: ConflictingHistoryEvent[]
}

export interface ActionDraftItem {
  draft_id: string
  branch_id: string
  agent_id: string
  action_type: string
  target_patient_uuid: string
  payload: Record<string, unknown>
  citations: string[]
  status: string
  reviewer_id: string | null
  created_at: string
}

export interface KnowledgeCategoryOption {
  code: string
  label: string
  count: number
}

export interface KnowledgeChunkItem {
  chunk_id: string
  raw_id: string | null
  doc_code: string
  doc_type: string
  clinical_category?: string
  clinical_category_label?: string
  doc_title: string
  section_heading: string | null
  publisher: string | null
  reviewed_by?: string | null
  file_sha256?: string | null
  doc_version: string
  effective_date?: string | null
  is_active?: boolean
  content: string
  metadata: Record<string, unknown>
  evidence_quote?: string | null
  char_start?: number | null
  char_end?: number | null
  relevance_score?: number
  citation: string
}

export interface DictionarySystemOption {
  code: string
  label: string
  source: string
  count: number
}

export interface DictionaryItem {
  code_system: string
  code_system_label?: string
  authority_source?: string
  code_value: string
  display_name_zh: string
  aliases: string[]
  attribute_schema: Record<string, unknown>
}

export type PatientIdentityMode = 'FULL_NAME' | 'MASKED_NAME' | 'DEIDENTIFIED_CODE'
export type PatientIdentityStatus = 'VERIFIED' | 'PENDING_VERIFICATION'

export interface PatientAccessPolicy {
  identity_mode: PatientIdentityMode
  allow_name_search: boolean
  branch_scope: 'BOUND' | 'ALL_TENANT'
  authorized_branches?: string[]
  clinical_scope: 'FULL' | 'TRIAGE_REDACTED'
  policy_note: string
}

export interface PatientDirectoryItem {
  patient_uuid: string
  display_label: string
  stable_code: string
  mrn_tail: string | null
  source_patient_id: string | null
  identity_status: PatientIdentityStatus
  identity_mode: PatientIdentityMode
  is_synthetic: boolean
  branch_id: string
  age_group: string | null
  age_months: number | null
  age_years?: number | null
  age_display?: string | null
  gender: string | null
  lifecycle_stage: string
  storage_tier: string
  last_visit_date: string | null
  alert_count: number
  updated_at: string | null
}

export interface PatientDirectoryResponse {
  status: string
  count: number
  total: number
  page: number
  page_size: number
  total_pages: number
  access_policy: PatientAccessPolicy
  available_branches: string[]
  items: PatientDirectoryItem[]
}

export interface PatientVisitItem {
  event_id: string
  branch_id: string
  encounter_id: string
  encounter_date: string | null
  attending_doctor_id: string | null
  anatomical_site: string
  event_type: string
  standard_code: string | null
  description: string
  confidence_score: number
  verification_status: string
  verified_by_billing: boolean
  verified_by_doctor: boolean
  citation: string
}

export interface PatientDetailResponse {
  fees?:{encounter_id:string; updated_at:string; total:number;paid:number;due:number}[]
  status: string
  access_policy: PatientAccessPolicy
  identity: {
    patient_uuid: string
    display_label: string
    stable_code: string
    mrn_tail: string | null
    source_patient_id: string | null
    source_system: string | null
    alias_codes: string[]
    identity_status: PatientIdentityStatus
    identity_mode: PatientIdentityMode
    is_synthetic: boolean
    branch_id: string
    age_group: string | null
    age_months: number | null
    age_years?: number | null
    age_display?: string | null
    gender: string | null
    lifecycle_stage: string
    storage_tier: string
    last_visit_date: string | null
    updated_at: string | null
  }
  overview: {
    latest_report?: {encounter_date:string;evidence_quote:string} | null
    l1_profile_summary: string
    active_care_plans: unknown[]
    upcoming_appointments: Record<string, unknown>[]
    l1_cache_hit: boolean
    assembly_latency_ms: number | null
  }
  visits: {
    total: number
    redacted_count: number
    items: PatientVisitItem[]
  }
  alerts: {
    alert_count: number
    allergies: unknown[]
    systemic_conditions: unknown[]
    clinical_alerts: unknown[]
    rbac_redacted: boolean
    redacted_items_count: number
  }
  technical: {
    patient_uuid: string
    storage_tier: string
    l1_summary_version: number
    source_system: string
    source_patient_id: string | null
    is_synthetic: boolean
    updated_at: string | null
  }
}

export interface KnowledgeIngestResponse {
  status: string
  doc_code: string
  doc_version: string
  effective_date?: string
  effective_status?: 'ACTIVE_NOW' | 'SCHEDULED_FUTURE'
  file_sha256: string
  deactivated_old_chunks: number
  inserted_chunks: number
  embedded_chunks: number
  embedding_degraded: boolean
  chunk_ids: string[]
}

export interface KnowledgeVersionSummary {
  doc_version: string
  doc_title: string
  doc_type: string
  publisher: string | null
  reviewed_by: string | null
  file_sha256: string | null
  effective_date: string | null
  is_active: boolean
  lifecycle_state: 'ACTIVE_NOW' | 'SCHEDULED_FUTURE' | 'RETIRED'
  chunk_count: number
  embedded_count: number
  latest_created_at: string | null
}


export type StaffRole = Exclude<OperatorRole, 'SYSTEM'> | 'IMAGING'

export interface StaffSessionUser {
  staff_id: string
  tenant_id: string
  employee_no: string
  display_name: string
  role: StaffRole
  current_branch_id: string | null
  authorized_branches: string[]
  needs_branch_selection: boolean
  auth_version: number
  mfa_required: boolean
  mfa_enrolled?: boolean
  mfa_verified: boolean
  mfa_verified_until?: string | null
  mfa_enforced?: boolean
  auth_source: 'LOCAL_PASSWORD' | 'CASDOOR_OIDC' | string
  csrf_token: string
  active_sessions_count: number
  diagnostics_allowed: boolean
}

export interface StaffAuthStartResponse {
  status: string
  tenant_id: string
  oidc_enabled: boolean
  local_password_enabled: boolean
  is_synthetic_dev: boolean
  mfa_enforced?: boolean
  https_enforced?: boolean
  auth_required?: boolean
  authorize_url: string | null
}

export interface StaffMfaEnrollBeginResponse {
  status: string
  tx_id: string
  employee_no: string
  issuer: string
  manual_secret: string
  otpauth_uri: string
  expires_in_seconds: number
}

export interface StaffSessionResponse {
  status: string
  authenticated: boolean
  reason_code?: string
  message?: string
  staff: StaffSessionUser | null
}

export interface StaffActivateBeginResponse {
  status: string
  tx_id: string
  employee_no: string
  display_name: string
  role: StaffRole
  authorized_branches: string[]
  phone_last4: string | null
  mfa_required: boolean
  expires_in_seconds: number
}

export interface StaffAccountItem {
  staff_id: string
  employee_no: string
  display_name: string
  role: StaffRole
  status: 'PENDING' | 'ACTIVE' | 'DISABLED'
  auth_version: number
  mfa_required: boolean
  mfa_enrolled?: boolean
  mfa_enrolled_at?: string | null
  phone_last4: string | null
  is_synthetic: boolean
  authorized_branches: string[]
  active_sessions_count: number
  latest_activation_code: {
    code_id: string
    status: string
    issued_by: string
    issued_at: string | null
    expires_at: string | null
  } | null
  activated_at: string | null
  created_at: string | null
  updated_at: string | null
}

export interface StaffAuditItem {
  audit_id: string
  staff_id: string | null
  employee_no: string | null
  actor_employee_no: string | null
  branch_id: string | null
  action: string
  target_ref: string | null
  decision: string
  detail: Record<string, unknown>
  created_at: string | null
}


export type DiagnosticsTab = 'agent' | 'cleaning' | 'mcp'

export type DiagnosticRunStatus = 'queued' | 'running' | 'completed' | 'failed' | 'cancelled'
export type DiagnosticVerdict = 'passed' | 'failed' | 'not_evaluated'
export type AssertionOutcome = 'passed' | 'failed' | 'skipped' | 'not_evaluated'

export interface DiagnosticsCapabilities {
  status: string
  enabled: boolean
  environment: string
  environment_label: string
  app_env: string
  synthetic_tenant_id: string
  authorized_branch_id: string
  principal_app_id: string
  tabs: DiagnosticsTab[]
  roles: ('FRONT_DESK' | 'DOCTOR')[]
  can_run_scenarios: boolean
  allow_scenario_mutations: boolean
  models: {
    front_desk_model: string | null
    doctor_model: string | null
    cleaner_fast_model: string | null
    cleaner_judge_model: string | null
  }
}

export interface DiagnosticSyntheticPatient {
  patient_uuid: string
  patient_code: string
  branch_id: string
  age_group: string | null
  gender: string | null
  lifecycle_stage: string
  alert_count: number
  is_synthetic: boolean
}

export interface DiagnosticAssertion {
  key: string
  label: string
  expected: string
  actual: string
  outcome: AssertionOutcome
  evidence_ref: string | null
}

export interface DiagnosticEvidenceItem {
  kind:
    | 'session_history'
    | 'tool_call'
    | 'db_lookup'
    | 'knowledge_recall'
    | 'l2_memory'
    | 'guardrail'
    | 'feedback'
    | 'fixture_restore'
  trace_id: string | null
  checked_at: string
  label: string
  status: 'passed' | 'failed' | 'skipped' | 'info'
  detail: string | null
  source_ref: string | null
}

export interface DiagnosticTurnRecord {
  turn_index: number
  role: 'FRONT_DESK' | 'DOCTOR'
  prompt: string
  reply: string
  model: string | null
  trace_id: string | null
  session_id: string | null
  patient_uuid: string
  patient_code: string
  tool_calls: {
    tool_name: string
    arguments?: Record<string, unknown>
    status?: string
    fallback_action?: string
    flags?: string[]
    latency_ms?: number
  }[]
  guardrail_passed: boolean | null
  guardrail_action: string | null
  guardrail_flags: string[]
  token_usage: {
    prompt_tokens?: number
    completion_tokens?: number
    total_tokens?: number
  }
  memory_latency_ms: number | null
  total_latency_ms: number | null
  checked_at: string
}

export interface DiagnosticCaseInfo {
  case_id: string
  title: string
  category: string
  description: string
  role: 'FRONT_DESK' | 'DOCTOR'
  default_patient_code: string | null
  fixed_role: boolean
  fixed_patient: boolean
  requires_mutation: boolean
  multi_turn: boolean
  prompts: string[]
  tags: string[]
  historical_baseline: {
    source?: string
    note?: string
  } | null
}

export interface DiagnosticRunResult {
  run_id: string
  case_id: string
  case_title: string
  status: DiagnosticRunStatus
  stage_label: string
  verdict: DiagnosticVerdict
  http_success: boolean
  inference_success: boolean | null
  guardrail_passed: boolean | null
  started_at: string | null
  finished_at: string | null
  model: string | null
  role: 'FRONT_DESK' | 'DOCTOR'
  patient_uuid: string
  patient_code: string
  turns: DiagnosticTurnRecord[]
  evidence: DiagnosticEvidenceItem[]
  assertions: DiagnosticAssertion[]
  error_message: string | null
  historical_reference: Record<string, unknown> | null
}

export interface DiagnosticChatResponse {
  status: string
  session_id: string
  trace_id: string
  role: 'FRONT_DESK' | 'DOCTOR'
  model: string
  patient_uuid: string
  patient_label: string
  patient_code: string
  reply: string
  regenerated: boolean
  checked_at: string
  verdict: DiagnosticVerdict
  guardrail_passed: boolean
  tool_calls: DiagnosticTurnRecord['tool_calls']
  guardrail_verdict: {
    passed?: boolean
    action?: string
    guardrail_flags?: string[]
  }
  feedback_result: Record<string, unknown> | null
  token_usage: {
    prompt_tokens?: number
    completion_tokens?: number
    total_tokens?: number
  }
  memory_latency_ms: number
  total_latency_ms: number
  evidence: DiagnosticEvidenceItem[]
  assertions: DiagnosticAssertion[]
}

export interface DiagnosticCleaningPreviewResponse {
  fact_decisions?: ConflictItem['fact_decisions']
  cleaning_outcome?: string
  status: string
  dry_run: boolean
  written_to_archive: boolean
  checked_at: string
  patient_uuid: string
  patient_code: string
  speaker_role: 'DOCTOR' | 'PATIENT' | 'CLINIC_STAFF'
  cleaned_text: string
  redacted_pii_count: number
  gate_decision: string
  decision_reason: string
  effective_verdict: string
  needs_manual_review: boolean
  review_status_label: string
  anatomical_sites: string[]
  event_type: string | null
  diagnosis_codes: string[]
  procedure_codes: string[]
  surfaces: string[]
  clinical_signs: string[]
  clinical_summary: string
  evidence_quote: string | null
  char_start: number | null
  char_end: number | null
  active_alerts: Record<string, unknown>[]
  negated_alerts: Record<string, unknown>[]
  judgement: {
    verdict?: string
    reasoning?: string
    conflicting_event_ids?: string[]
  } | null
  extractor_model: string | null
  judge_model: string | null
  repair_attempts: number
  total_tokens: number
  total_latency_ms: number
}

export interface DiagnosticMcpConfigResponse {
  probe_roles: OperatorRole[]
  status: string
  server_name: string
  server_version: string
  protocol_version: string
  probe_scope_note: string
  streamable_http: {
    url: string
    method: string
    required_headers: Record<string, string>
    sample_discover: Record<string, unknown>
    sample_tools_list: Record<string, unknown>
  }
  stdio_template: {
    working_directory: string
    command: string
    args: string[]
    env: Record<string, string>
    mcp_json: Record<string, unknown>
  }
}

export interface DiagnosticMcpToolItem {
  name: string
  description?: string
  inputSchema?: Record<string, unknown>
  annotations?: Record<string, unknown>
}

export interface DiagnosticMcpProbeResponse {
  status: 'passed' | 'failed'
  checked_at: string
  probe_url: string
  effective_role: string
  latency_ms: number
  discover: {
    status: 'passed' | 'failed'
    http_status?: number
    protocol_version?: string
    supported_versions?: string[]
    capabilities?: string[]
    server_name?: string
    server_version?: string
    jsonrpc_error_code?: number | null
    error_message?: string
  }
  tools_list: {
    status: 'passed' | 'failed' | 'skipped'
    http_status?: number
    count?: number
    reason?: string
    jsonrpc_error_code?: number | null
    error_message?: string
  }
  resource_read: {
    status: 'passed' | 'failed' | 'skipped'
    uri?: string
    http_status?: number
    mime_type?: string
    reason?: string
    jsonrpc_error_code?: number | null
    error_message?: string
  }
  tools: DiagnosticMcpToolItem[]
}
