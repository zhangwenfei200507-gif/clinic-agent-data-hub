import type { DentalTwinData, ToothCondition } from '../components/dental3d/types'
import { bi } from '../../../shared/i18n'
import { MCP_HEADERS, MCP_META_PREFIX, MCP_PROTOCOL_VERSION } from '../../../shared/mcpContract'
import type { AgentCallsResponse, AgentInteractionsResponse, CleaningFeedResponse, ConflictItem, DictionaryItem, DictionarySystemOption, HealthResponse, KnowledgeCategoryOption, KnowledgeChunkItem, KnowledgeIngestResponse, KnowledgeVersionSummary, MetricsOverview, OperatorSession, PatientDetailResponse, PatientDirectoryResponse, RateLimitInfo, RegisteredApp } from '../types/api'
import type { DiagnosticCaseInfo, DiagnosticChatResponse, DiagnosticCleaningPreviewResponse, DiagnosticMcpConfigResponse, DiagnosticMcpProbeResponse, DiagnosticRunResult, DiagnosticsCapabilities, DiagnosticSyntheticPatient } from '../types/api'
import type { StaffAccountItem, StaffActivateBeginResponse, StaffAuditItem, StaffAuthStartResponse, StaffSessionResponse, StaffSessionUser } from '../types/api'

const API_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined) || '/api'

type SearchTerm = {code: string; label: string; system: string}
export type SearchTerminology = {
  engine: 'rust' | 'python'
  matches: SearchTerm[]
  anatomy?: SearchTerm[]
  vector_candidates?: number
  keyword_candidates?: number
}

export class ApiError extends Error {
  status: number
  errorCode: string
  detail: unknown
  retryAfter: number | null

  constructor(
    status: number,
    message: string,
    errorCode = 'REQUEST_FAILED',
    detail?: unknown,
    retryAfter: number | null = null,
  ) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.errorCode = errorCode
    this.detail = detail
    this.retryAfter = retryAfter
  }
}

export function isAbortError(err: unknown): boolean {
  return err instanceof DOMException && err.name === 'AbortError'
}

export const DEFAULT_SESSION: OperatorSession = {
  operatorId: 'ADMIN_CONSOLE_01',
  operatorRole: 'ADMIN',
  tenantId: 'LOCAL_TEST_TENANT',
  branchId: 'BRANCH_DEMO_01',
  agentId: 'HUB_WEB_CONSOLE',
  apiKey: '',
  bearerToken: '',
}

// 独立的配额发布/订阅总线：避免每次响应更新配额头导致根 App 重渲染、引发业务查询重复触发
let latestRateLimit: RateLimitInfo = { limit: null, remaining: null, retryAfter: null }
const rateLimitSubscribers = new Set<(info: RateLimitInfo) => void>()

export function getLatestRateLimit(): RateLimitInfo {
  return latestRateLimit
}

export function subscribeRateLimit(cb: (info: RateLimitInfo) => void): () => void {
  rateLimitSubscribers.add(cb)
  cb(latestRateLimit)
  return () => {
    rateLimitSubscribers.delete(cb)
  }
}

function publishRateLimit(next: RateLimitInfo) {
  if (
    next.limit === latestRateLimit.limit &&
    next.remaining === latestRateLimit.remaining &&
    next.retryAfter === latestRateLimit.retryAfter
  ) {
    return
  }
  latestRateLimit = next
  rateLimitSubscribers.forEach((cb) => cb(next))
}

// 员工会话 CSRF Token 缓存 + 全局 401 会话失效通知总线
let cachedCsrfToken: string | null = null
const unauthorizedSubscribers = new Set<(info: { errorCode: string; message: string }) => void>()

export function setActiveCsrfToken(token: string | null) {
  cachedCsrfToken = token ? token.trim() : null
}

function readCsrfCookie(): string | null {
  if (typeof document === 'undefined' || !document.cookie) return null
  const parts = document.cookie.split(';')
  for (const part of parts) {
    const idx = part.indexOf('=')
    if (idx === -1) continue
    const k = part.slice(0, idx).trim()
    if (k === 'dental_hub_staff_csrf') {
      return decodeURIComponent(part.slice(idx + 1).trim())
    }
  }
  return null
}

export function subscribeStaffUnauthorized(
  cb: (info: { errorCode: string; message: string }) => void,
): () => void {
  unauthorizedSubscribers.add(cb)
  return () => {
    unauthorizedSubscribers.delete(cb)
  }
}

function publishStaffUnauthorized(errorCode: string, message: string) {
  unauthorizedSubscribers.forEach((cb) => cb({ errorCode, message }))
}

function buildHeaders(session: OperatorSession, method: string, hasJsonBody: boolean): HeadersInit {
  const headers: Record<string, string> = {}
  const upperMethod = method.toUpperCase()
  if (hasJsonBody) {
    headers['Content-Type'] = 'application/json'
  }
  const hasMachineCred = Boolean(session.apiKey.trim() || session.bearerToken.trim())
  if (hasMachineCred) {
    headers['X-Operator-Id'] = session.operatorId
    headers['X-Operator-Role'] = session.operatorRole
    headers['X-Tenant-Id'] = session.tenantId
    headers['X-Branch-Id'] = session.branchId
    headers['X-Agent-Id'] = session.agentId
    if (session.apiKey.trim()) {
      headers['X-API-Key'] = session.apiKey.trim()
    }
    if (session.bearerToken.trim()) {
      headers['Authorization'] = session.bearerToken.trim().startsWith('Bearer ')
        ? session.bearerToken.trim()
        : `Bearer ${session.bearerToken.trim()}`
    }
  }
  if (!['GET', 'HEAD', 'OPTIONS'].includes(upperMethod)) {
    const csrf = cachedCsrfToken || readCsrfCookie()
    if (csrf) {
      headers['X-CSRF-Token'] = csrf
    }
  }
  return headers
}

async function request<T>(
  path: string,
  session: OperatorSession,
  options: { method?: string; body?: unknown; skipHeaders?: boolean; signal?: AbortSignal; suppressUnauthorizedEvent?: boolean; mcpHeaders?: Record<string, string> } = {},
): Promise<T> {
  const method = options.method || 'GET'
  const hasBody = options.body !== undefined
  const headers = options.skipHeaders
    ? hasBody
      ? ({ 'Content-Type': 'application/json' } as HeadersInit)
      : undefined
    : buildHeaders(session, method, hasBody)
  let res: Response
  try {
    res = await fetch(`${API_BASE}${path}`, {
      method,
      credentials: 'same-origin',
      headers: options.mcpHeaders ? { ...headers, ...options.mcpHeaders } : headers,
      body: hasBody ? JSON.stringify(options.body) : undefined,
      signal: options.signal,
    })
  } catch (err) {
    if (isAbortError(err)) throw err
    throw new ApiError(0, bi('无法连接到数据中台网关，请确认本地后端服务已启动或网络畅通', 'Unable to connect to the Data Hub gateway. Please verify the local backend service is running.'), 'NETWORK_ERROR')
  }

  const rlLimit = res.headers.get('X-RateLimit-Limit')
  const rlRemaining = res.headers.get('X-RateLimit-Remaining')
  const retryAfterHeader = res.headers.get('Retry-After')
  const parsedRetryAfter = retryAfterHeader ? Number(retryAfterHeader) : null
  if (rlLimit || rlRemaining || retryAfterHeader) {
    publishRateLimit({
      limit: rlLimit ? Number(rlLimit) : latestRateLimit.limit,
      remaining: rlRemaining ? Number(rlRemaining) : latestRateLimit.remaining,
      retryAfter: Number.isFinite(parsedRetryAfter) ? parsedRetryAfter : null,
    })
  }

  let data: unknown = null
  const text = await res.text()
  const ctype = (res.headers.get('content-type') || '').toLowerCase()
  if (text && ctype.includes('text/event-stream')) {
    let finalFrame: unknown = null
    for (const rawLine of text.split(/\r?\n/)) {
      if (!rawLine.startsWith('data:')) continue
      const body = rawLine.slice(5).trim()
      if (!body) continue
      try {
        const frame = JSON.parse(body) as Record<string, unknown>
        if (frame && typeof frame === 'object' && ('result' in frame || 'error' in frame)) {
          finalFrame = frame
        }
      } catch {
        throw new ApiError(502, bi('SSE 响应帧解析失败', 'Failed to parse SSE response frame'), 'INVALID_SSE_FRAME')
      }
    }
    data = finalFrame
  } else if (text) {
    try {
      data = JSON.parse(text)
    } catch {
      data = text
    }
  }

  if (!res.ok) {
    const detail = (data && typeof data === 'object' && 'detail' in data ? (data as { detail: unknown }).detail : data) as
      | Record<string, unknown>
      | string
      | undefined
    const msg =
      typeof detail === 'string'
        ? detail
        : detail && typeof detail === 'object' && typeof detail.message === 'string'
          ? detail.message
          : res.status === 503
            ? bi('服务暂时不可用 (HTTP 503)，请稍后重试', 'Service temporarily unavailable (HTTP 503). Please try again later.')
            : res.status === 429
              ? bi(
                  `请求触发限流 (HTTP 429)${parsedRetryAfter ? `，请在 ${parsedRetryAfter} 秒后重试` : ''}`,
                  `Rate limit exceeded (HTTP 429)${parsedRetryAfter ? `. Retry after ${parsedRetryAfter}s` : ''}`,
                )
              : bi(`请求失败 (HTTP ${res.status})`, `Request failed (HTTP ${res.status})`)
    const code =
      detail && typeof detail === 'object' && typeof detail.error_code === 'string'
        ? detail.error_code
        : `HTTP_${res.status}`
    if (
      res.status === 401 &&
      !options.suppressUnauthorizedEvent &&
      !path.startsWith('/auth/staff/') &&
      (code.startsWith('STAFF_') || code === 'HTTP_401')
    ) {
      publishStaffUnauthorized(code, msg)
    }
    throw new ApiError(res.status, msg, code, detail, Number.isFinite(parsedRetryAfter) ? parsedRetryAfter : null)
  }

  return data as T
}

export function encodeMcpNameHeader(value: string): string {
  if (/^[\x20-\x7e]*$/.test(value)) {
    return value
  }
  const bytes = new TextEncoder().encode(value)
  let binary = ''
  for (const b of bytes) binary += String.fromCharCode(b)
  return `=?base64?${btoa(binary)}?=`
}

export interface ExpectedMcpReply {
  requestId: string | number
  method: 'tools/call' | 'resources/read' | 'prompts/get' | 'server/discover' | 'tools/list'
  target?: string
  traceId?: string
  requireProjectTrace?: boolean
}

export function decodeMcpReply<T = Record<string, unknown>>(body: unknown, expected: ExpectedMcpReply): {
  result: Record<string, unknown>
  structuredContent?: T
  isError?: boolean
  resultType: 'complete'
} {
  if (!body || typeof body !== 'object' || Array.isArray(body)) {
    throw new ApiError(502, bi('MCP 回执信封结构非法', 'Invalid MCP response envelope'), 'INVALID_MCP_RESULT')
  }
  const obj = body as Record<string, unknown>
  if (obj.jsonrpc !== '2.0') {
    throw new ApiError(502, bi('MCP 回执缺少 JSON-RPC 2.0 声明', 'MCP response missing JSON-RPC 2.0 declaration'), 'INVALID_MCP_RESULT')
  }
  const hasResult = Object.prototype.hasOwnProperty.call(obj, 'result') && obj.result !== undefined
  const hasError = Object.prototype.hasOwnProperty.call(obj, 'error') && obj.error !== undefined
  if (hasResult === hasError) {
    throw new ApiError(502, bi('MCP 回执必须且仅能包含 result 或 error 之一', 'MCP response must contain exactly one of result or error'), 'INVALID_MCP_RESULT')
  }
  if (typeof obj.id === 'boolean' || obj.id !== expected.requestId) {
    throw new ApiError(502, bi('MCP 回执编号与请求不匹配', 'MCP response ID mismatch'), 'INVALID_MCP_RESULT')
  }
  if (hasError) {
    const err = obj.error as Record<string, unknown>
    const msg = typeof err?.message === 'string' ? err.message : bi('MCP 请求被服务端拒绝', 'MCP request rejected by server')
    throw new ApiError(502, msg, 'MCP_RPC_ERROR', err)
  }
  const result = obj.result as Record<string, unknown>
  if (!result || typeof result !== 'object' || Array.isArray(result)) {
    throw new ApiError(502, bi('MCP result 必须为对象', 'MCP result must be an object'), 'INVALID_MCP_RESULT')
  }
  const rawRt = result.resultType
  if (rawRt === 'input_required') {
    throw new ApiError(409, bi('MCP 请求尚需补充信息（input_required）', 'MCP request requires additional input (input_required)'), 'MCP_INPUT_REQUIRED', result)
  }
  if (rawRt !== undefined && rawRt !== null && rawRt !== 'complete') {
    throw new ApiError(502, bi(`不支持的 MCP resultType: ${String(rawRt)}`, `Unsupported MCP resultType: ${String(rawRt)}`), 'INVALID_MCP_RESULT')
  }

  if (expected.method === 'tools/call') {
    if (result.isError !== undefined && typeof result.isError !== 'boolean') {
      throw new ApiError(502, bi('MCP isError 字段类型非法', 'Invalid MCP isError field type'), 'INVALID_MCP_RESULT')
    }
    const sc = result.structuredContent as Record<string, unknown> | undefined
    if (expected.requireProjectTrace !== false) {
      if (!sc || typeof sc !== 'object' || Array.isArray(sc)) {
        throw new ApiError(502, bi('MCP 工具缺少 structuredContent 载荷', 'MCP tool missing structuredContent payload'), 'INVALID_MCP_RESULT')
      }
      if (expected.target && sc.tool_name !== expected.target) {
        throw new ApiError(502, bi('MCP 工具名回执不一致', 'MCP tool name mismatch'), 'INVALID_MCP_RESULT')
      }
      if (expected.traceId && sc.trace_id !== expected.traceId) {
        throw new ApiError(502, bi('MCP 追踪编号不一致', 'MCP trace ID mismatch'), 'INVALID_MCP_RESULT')
      }
    }
    return {
      result,
      structuredContent: sc as T | undefined,
      isError: Boolean(result.isError),
      resultType: 'complete',
    }
  }

  if (expected.method === 'resources/read') {
    const contents = result.contents
    if (!Array.isArray(contents) || contents.length === 0) {
      throw new ApiError(502, bi('MCP 资源回执为空', 'MCP resource response is empty'), 'INVALID_MCP_RESULT')
    }
    for (const item of contents) {
      const rec = item as Record<string, unknown>
      if (!rec || typeof rec !== 'object' || typeof rec.uri !== 'string' || (expected.target && rec.uri !== expected.target)) {
        throw new ApiError(502, bi('MCP 资源 URI 回执不匹配', 'MCP resource URI mismatch'), 'INVALID_MCP_RESULT')
      }
    }
  }

  return { result, resultType: 'complete' }
}

export const api = {
  search(session: OperatorSession, q:string){
    return request<{patients: PatientDirectoryResponse['items'];dictionary: DictionaryItem[];knowledge:{doc_title:string}[];cleaning:{event_id:string;encounter_date:string}[];hint:string}>(`/governance/search?q=${encodeURIComponent(q)}`,session)
  },
  getHealth(session: OperatorSession, signal?: AbortSignal) {
    return request<HealthResponse>('/health', session, { skipHeaders: true, signal })
  },

  getOverview(session: OperatorSession, signal?: AbortSignal) {
    return request<MetricsOverview>('/metrics/overview', session, { signal })
  },

  getOutpatientMetrics(session: OperatorSession, signal?: AbortSignal) {
    return request<{status: string; metrics: Record<string,number|null|string> | null}>(
      '/governance/outpatient-metrics',session,{signal,suppressUnauthorizedEvent:true},
    )
  },

  getAgentCalls(
    session: OperatorSession,
    params?: { agentId?: string; traceId?: string; page?: number; limit?: number },
    signal?: AbortSignal,
  ) {
    const qs = new URLSearchParams()
    if (params?.agentId) qs.set('agent_id', params.agentId)
    if (params?.traceId) qs.set('trace_id', params.traceId)
    if (params?.page) qs.set('page', String(params.page))
    if (params?.limit) qs.set('limit', String(params.limit))
    const suffix = qs.toString() ? `?${qs.toString()}` : ''
    return request<AgentCallsResponse>(`/metrics/agent-calls${suffix}`, session, { signal })
  },

  listAgentInteractions(
    session: OperatorSession,
    params?: { agentKey?: string; guardrailOnly?: boolean; keyword?: string; page?: number; limit?: number },
    signal?: AbortSignal,
  ) {
    const qs = new URLSearchParams()
    if (params?.agentKey && params.agentKey !== 'ALL') qs.set('agent_key', params.agentKey)
    if (params?.guardrailOnly) qs.set('guardrail_only', 'true')
    if (params?.keyword) qs.set('keyword', params.keyword)
    if (params?.page) qs.set('page', String(params.page))
    if (params?.limit) qs.set('limit', String(params.limit))
    const suffix = qs.toString() ? `?${qs.toString()}` : ''
    return request<AgentInteractionsResponse>(`/governance/agent-interactions${suffix}`, session, { signal })
  },

  getCleaningFeed(
    session: OperatorSession,
    params?: { statusFilter?: string; keyword?: string; page?: number; limit?: number },
    signal?: AbortSignal,
  ) {
    const qs = new URLSearchParams()
    if (params?.statusFilter && params.statusFilter !== 'ALL') qs.set('status_filter', params.statusFilter)
    if (params?.keyword) qs.set('keyword', params.keyword)
    if (params?.page) qs.set('page', String(params.page))
    if (params?.limit) qs.set('limit', String(params.limit))
    const suffix = qs.toString() ? `?${qs.toString()}` : ''
    return request<CleaningFeedResponse>(`/governance/cleaning-feed${suffix}`, session, { signal })
  },

  getCleaningDetail(session: OperatorSession, eventId: string, signal?: AbortSignal) {
    return request<{ status: string; item: ConflictItem }>(
      `/governance/cleaning-feed/${encodeURIComponent(eventId)}`, session, { signal },
    )
  },

  triggerIncrementalSync(session: OperatorSession) {
    return request<{ status: string; report: Record<string, unknown> }>(
      '/governance/incremental-sync/trigger',
      session,
      { method: 'POST' },
    )
  },

  getApps(session: OperatorSession, signal?: AbortSignal) {
    return request<{ status: string; count: number; apps: RegisteredApp[] }>('/governance/apps', session, { signal })
  },

  registerApp(
    session: OperatorSession,
    payload: {
      app_id: string
      app_name: string
      allowed_roles: string[]
      allowed_tools?: string[] | null
      rate_limit_per_minute: number
    },
  ) {
    return request<{ status: string; app: RegisteredApp }>('/governance/apps', session, {
      method: 'POST',
      body: payload,
    })
  },

  issueAppToken(session: OperatorSession, appId: string, expiresInSeconds = 3600) {
    return request<{ status: string; app_id: string; token_type: string; access_token: string; expires_in: number }>(
      `/governance/apps/${encodeURIComponent(appId)}/token`,
      session,
      { method: 'POST', body: { expires_in_seconds: expiresInSeconds } },
    )
  },

  revokeApp(session: OperatorSession, appId: string) {
    return request<{ status: string; app_id: string; revoked: boolean }>(
      `/governance/apps/${encodeURIComponent(appId)}`,
      session,
      { method: 'DELETE' },
    )
  },

  listKnowledge(
    session: OperatorSession,
    params?: { category?: string; docType?: string; keyword?: string; page?: number; limit?: number },
    signal?: AbortSignal,
  ) {
    const qs = new URLSearchParams()
    if (params?.category && params.category !== 'ALL') qs.set('category', params.category)
    if (params?.docType && params.docType !== 'ALL') qs.set('doc_type', params.docType)
    if (params?.keyword) qs.set('keyword', params.keyword)
    if (params?.page) qs.set('page', String(params.page))
    if (params?.limit) qs.set('limit', String(params.limit))
    const suffix = qs.toString() ? `?${qs.toString()}` : ''
    return request<{
      status: string
      category_counts?: Record<string, number>
      category_options?: KnowledgeCategoryOption[]
      doc_type_counts: Record<string, number>
      total_active: number
      filtered_total: number
      page: number
      page_size: number
      total_pages: number
      items: KnowledgeChunkItem[]
    }>(`/governance/knowledge${suffix}`, session, { signal })
  },

  listKnowledgeVersions(session: OperatorSession, docCode: string, signal?: AbortSignal) {
    return request<{ status: string; doc_code: string; versions: KnowledgeVersionSummary[] }>(
      `/governance/knowledge/versions/${encodeURIComponent(docCode)}`,
      session,
      { signal },
    )
  },

  rollbackKnowledgeVersion(
    session: OperatorSession,
    payload: { doc_code: string; target_version: string; reason: string },
  ) {
    return request<{
      status: string
      doc_code: string
      active_version: string
      deactivated_chunks: number
      activated_chunks: number
    }>('/governance/knowledge/rollback', session, { method: 'POST', body: payload })
  },

  async searchKnowledgeSemantic(
    session: OperatorSession,
    params: { query: string; doc_type?: string | null; clinical_category?: string | null; top_k?: number; min_score_threshold?: number },
    signal?: AbortSignal,
  ) {
    type SearchResult = {
      trace_id: string
      tool_name: string
      status: string
      latency_ms: number
      guardrail_signal: {
        fallback_action: string
        max_relevance_score: number
        flags: string[]
      }
      data: {
        query: string
        items: KnowledgeChunkItem[]
        terminology: SearchTerminology
      }
    }
    const id = crypto.randomUUID()
    const name = 'search_grounded_medical_sop'
    const version = MCP_PROTOCOL_VERSION
    const reply = await request<{jsonrpc: string; id: string; error?: unknown; result?: {
      resultType?: string; isError?: boolean; structuredContent?: SearchResult
    }}>('/mcp', session, {
      method: 'POST',
      mcpHeaders: {
        Accept: MCP_HEADERS.accept,
        [MCP_HEADERS.protocol_version]: version,
        [MCP_HEADERS.method]: 'tools/call',
        [MCP_HEADERS.name]: encodeMcpNameHeader(name),
        [MCP_HEADERS.trace_id]: id,
      },
      body: {
        jsonrpc: '2.0', id, method: 'tools/call',
        params: {
          name,
          _meta: {
            [`${MCP_META_PREFIX}protocolVersion`]: version,
            [`${MCP_META_PREFIX}clientInfo`]: {name: 'hub-console', version: '2.2.0'},
            [`${MCP_META_PREFIX}clientCapabilities`]: {},
            traceId: id,
          },
          arguments: {
            include_terms: true,
            query: params.query,
            doc_type: params.doc_type && params.doc_type !== 'ALL' ? params.doc_type : null,
            clinical_category: params.clinical_category && params.clinical_category !== 'ALL' ? params.clinical_category : null,
            top_k: params.top_k ?? 6,
            min_score_threshold: params.min_score_threshold ?? 0.28,
          },
        },
      },
      signal,
    })
    const decoded = decodeMcpReply<SearchResult>(reply, {
      requestId: id,
      method: 'tools/call',
      target: name,
      traceId: id,
      requireProjectTrace: true,
    })
    const result = decoded.structuredContent
    if (decoded.isError || !result || result.status !== 'success') {
      throw new ApiError(502, bi('检索回执校验失败，请稍后重试', 'Search response validation failed. Please retry.'), 'INVALID_MCP_RESULT')
    }
    return result
  },

  listDictionaries(
    session: OperatorSession,
    params?: { codeSystem?: string; keyword?: string; page?: number; limit?: number },
    signal?: AbortSignal,
  ) {
    const qs = new URLSearchParams()
    if (params?.codeSystem && params.codeSystem !== 'ALL') qs.set('code_system', params.codeSystem)
    if (params?.keyword) qs.set('keyword', params.keyword)
    if (params?.page) qs.set('page', String(params.page))
    if (params?.limit) qs.set('limit', String(params.limit))
    const suffix = qs.toString() ? `?${qs.toString()}` : ''
    return request<{
      status: string
      system_counts: Record<string, number>
      system_options?: DictionarySystemOption[]
      total_active: number
      filtered_total: number
      page: number
      page_size: number
      total_pages: number
      items: DictionaryItem[]
    }>(`/governance/dictionaries${suffix}`, session, { signal })
  },

  listPatients(
    session: OperatorSession,
    params?: { branchId?: string; lifecycleStage?: string; keyword?: string; page?: number; limit?: number },
    signal?: AbortSignal,
  ) {
    const qs = new URLSearchParams()
    if (params?.branchId && params.branchId !== 'ALL') qs.set('branch_id', params.branchId)
    if (params?.lifecycleStage && params.lifecycleStage !== 'ALL') qs.set('lifecycle_stage', params.lifecycleStage)
    if (params?.keyword) qs.set('keyword', params.keyword)
    if (params?.page) qs.set('page', String(params.page))
    if (params?.limit) qs.set('limit', String(params.limit))
    const suffix = qs.toString() ? `?${qs.toString()}` : ''
    return request<PatientDirectoryResponse>(`/governance/patients${suffix}`, session, { signal })
  },

  getPatientDetail(session: OperatorSession, patientUuid: string, signal?: AbortSignal) {
    return request<PatientDetailResponse>(`/governance/patients/${encodeURIComponent(patientUuid)}`, session, { signal })
  },

  getPatientDentalTwin(session: OperatorSession, patientUuid: string, signal?: AbortSignal) {
    return request<{ status: string; dental_twin: DentalTwinData }>(
      `/governance/patients/${encodeURIComponent(patientUuid)}/dental-twin`,
      session,
      { signal },
    )
  },

  savePatientDentalSnapshot(
    session: OperatorSession,
    patientUuid: string,
    payload: {
      scan_modality: 'INTRAORAL_3D' | 'CBCT_3D' | 'PANORAMIC_MAPPED' | 'CLINICAL_CHART'
      teeth_state: Array<{ fdi: string; condition: ToothCondition; note?: string; patient_note?: string }>
      summary_note: string
      auto_release_for_patient?: boolean
      doctor_review_note?: string
      patient_friendly_summary?: string
    },
  ) {
    return request<{ status: string; snapshot: Record<string, unknown>; dental_twin: DentalTwinData }>(
      `/governance/patients/${encodeURIComponent(patientUuid)}/dental-twin/snapshots`,
      session,
      { method: 'POST', body: payload },
    )
  },

  ingestKnowledgeOnline(
    session: OperatorSession,
    payload: {
      doc_code: string
      doc_type: 'SOP' | 'GUIDELINE' | 'PRICE_POLICY' | 'CONTRAINDICATION' | 'FDA_DRUG_LABEL' | 'FDA_DEVICE_RECALL'
      doc_title: string
      doc_version: string
      publisher: string
      reviewed_by: string
      effective_date: string
      content: string
      compute_embeddings_now?: boolean
    },
  ) {
    return request<KnowledgeIngestResponse>('/governance/knowledge/ingest', session, {
      method: 'POST',
      body: payload,
    })
  },

  // === 独立「测试与诊断」受控沙箱接口（全部支持 AbortSignal） ===

  getDiagnosticsCapabilities(session: OperatorSession, signal?: AbortSignal) {
    return request<DiagnosticsCapabilities>('/diagnostics/capabilities', session, { signal })
  },

  listDiagnosticsPatients(
    session: OperatorSession,
    params?: { keyword?: string; page?: number; limit?: number },
    signal?: AbortSignal,
  ) {
    const qs = new URLSearchParams()
    if (params?.keyword) qs.set('keyword', params.keyword)
    if (params?.page) qs.set('page', String(params.page))
    if (params?.limit) qs.set('limit', String(params.limit))
    const suffix = qs.toString() ? `?${qs.toString()}` : ''
    return request<{
      status: string
      count: number
      total: number
      page: number
      page_size: number
      total_pages: number
      items: DiagnosticSyntheticPatient[]
    }>(`/diagnostics/patients${suffix}`, session, { signal })
  },

  diagnosticsChat(
    session: OperatorSession,
    payload: {
      role: 'FRONT_DESK' | 'DOCTOR'
      patient_uuid?: string | null
      session_id?: string | null
      message: string
    },
    signal?: AbortSignal,
  ) {
    return request<DiagnosticChatResponse>('/diagnostics/chat', session, {
      method: 'POST',
      body: payload,
      signal,
    })
  },

  clearDiagnosticsSession(session: OperatorSession, sessionId: string, signal?: AbortSignal) {
    return request<{ status: string; session_id: string; cleared: boolean }>(
      `/diagnostics/sessions/${encodeURIComponent(sessionId)}`,
      session,
      { method: 'DELETE', signal },
    )
  },

  diagnosticsCleaningPreview(
    session: OperatorSession,
    payload: {
      patient_uuid: string
      raw_text: string
      speaker_role: 'DOCTOR' | 'PATIENT' | 'CLINIC_STAFF'
      interaction_date: string
      force_judge?: boolean
    },
    signal?: AbortSignal,
  ) {
    return request<DiagnosticCleaningPreviewResponse>('/diagnostics/cleaning/preview', session, {
      method: 'POST',
      body: payload,
      signal,
    })
  },

  getDiagnosticsMcpConfig(session: OperatorSession, signal?: AbortSignal) {
    return request<DiagnosticMcpConfigResponse>('/diagnostics/mcp/config', session, { signal })
  },

  probeDiagnosticsMcp(
    session: OperatorSession,
    payload: { target_role: OperatorSession['operatorRole'] },
    signal?: AbortSignal,
  ) {
    return request<DiagnosticMcpProbeResponse>('/diagnostics/mcp/probe', session, {
      method: 'POST',
      body: payload,
      signal,
    })
  },

  listDiagnosticsCases(session: OperatorSession, signal?: AbortSignal) {
    return request<{
      status: string
      allow_scenario_mutations: boolean
      historical_report: Record<string, unknown> | null
      items: DiagnosticCaseInfo[]
    }>('/diagnostics/cases', session, { signal })
  },

  createDiagnosticsRun(
    session: OperatorSession,
    payload: { case_id: string; client_request_id?: string; patient_uuid?: string | null },
    signal?: AbortSignal,
  ) {
    return request<DiagnosticRunResult>('/diagnostics/runs', session, {
      method: 'POST',
      body: payload,
      signal,
    })
  },

  getDiagnosticsRun(session: OperatorSession, runId: string, signal?: AbortSignal) {
    return request<DiagnosticRunResult>(`/diagnostics/runs/${encodeURIComponent(runId)}`, session, { signal })
  },

  cancelDiagnosticsRun(session: OperatorSession, runId: string, signal?: AbortSignal) {
    return request<DiagnosticRunResult>(`/diagnostics/runs/${encodeURIComponent(runId)}/cancel`, session, {
      method: 'POST',
      signal,
    })
  },

  // === 机构员工工号认证与账号管理接口（HttpOnly Cookie + CSRF） ===

  getStaffAuthStart(mode: 'login' | 'activate' = 'login', nextPath?: string, signal?: AbortSignal) {
    const qs = new URLSearchParams({ mode })
    if (nextPath) qs.set('next', nextPath)
    return request<StaffAuthStartResponse>(`/auth/staff/start?${qs.toString()}`, DEFAULT_SESSION, {
      skipHeaders: true,
      suppressUnauthorizedEvent: true,
      signal,
    })
  },

  listDemoStaffAccounts(signal?: AbortSignal) {
    return request<{
      status: string
      items: Array<{
        staff_id: string
        employee_no: string
        display_name: string
        role: 'ADMIN' | 'DOCTOR' | 'IMAGING' | 'NURSE' | 'FRONT_DESK'
        branches: string[]
      }>
    }>('/auth/staff/demo-accounts?scope=hub', DEFAULT_SESSION, {
      skipHeaders: true,
      suppressUnauthorizedEvent: true,
      signal,
    })
  },

  async staffLogin(payload: { employee_no: string; password?: string; tenant_id?: string }) {
    const res = await request<{ status: string; staff: StaffSessionUser }>('/auth/staff/login', DEFAULT_SESSION, {
      method: 'POST',
      body: payload,
      skipHeaders: true,
      suppressUnauthorizedEvent: true,
    })
    setActiveCsrfToken(res.staff.csrf_token)
    return res
  },

  staffActivateBegin(payload: { employee_no: string; activation_code: string; tenant_id?: string }) {
    return request<StaffActivateBeginResponse>('/auth/staff/activate/begin', DEFAULT_SESSION, {
      method: 'POST',
      body: payload,
      skipHeaders: true,
      suppressUnauthorizedEvent: true,
    })
  },

  async staffActivateComplete(payload: { tx_id: string; new_password: string; phone_last4?: string }) {
    const res = await request<{ status: string; staff: StaffSessionUser }>('/auth/staff/activate/complete', DEFAULT_SESSION, {
      method: 'POST',
      body: payload,
      skipHeaders: true,
      suppressUnauthorizedEvent: true,
    })
    setActiveCsrfToken(res.staff.csrf_token)
    return res
  },

  async getStaffSession(signal?: AbortSignal) {
    const res = await request<StaffSessionResponse>('/auth/staff/session', DEFAULT_SESSION, {
      skipHeaders: true,
      suppressUnauthorizedEvent: true,
      signal,
    })
    setActiveCsrfToken(res.authenticated && res.staff ? res.staff.csrf_token : null)
    return res
  },

  async switchStaffBranch(branchId: string) {
    const res = await request<{ status: string; staff: StaffSessionUser }>('/auth/staff/scope', DEFAULT_SESSION, {
      method: 'POST',
      body: { branch_id: branchId },
    })
    setActiveCsrfToken(res.staff.csrf_token)
    return res
  },

  changeOwnStaffPassword(payload: { current_password: string; new_password: string }) {
    return request<{ status: string; message: string }>('/auth/staff/password', DEFAULT_SESSION, {
      method: 'POST',
      body: payload,
    })
  },

  async staffLogout() {
    try {
      return await request<{ status: string; message: string }>('/auth/staff/logout', DEFAULT_SESSION, {
        method: 'POST',
        suppressUnauthorizedEvent: true,
      })
    } finally {
      setActiveCsrfToken(null)
    }
  },

  listStaffAccounts(
    params?: { role?: string; statusFilter?: string; keyword?: string; page?: number; limit?: number },
    signal?: AbortSignal,
  ) {
    const qs = new URLSearchParams()
    if (params?.role) qs.set('role', params.role)
    if (params?.statusFilter) qs.set('status_filter', params.statusFilter)
    if (params?.keyword) qs.set('keyword', params.keyword)
    if (params?.page) qs.set('page', String(params.page))
    if (params?.limit) qs.set('limit', String(params.limit))
    const suffix = qs.toString() ? `?${qs.toString()}` : ''
    return request<{
      status: string
      count: number
      total: number
      page: number
      page_size: number
      total_pages: number
      items: StaffAccountItem[]
    }>(`/governance/staff${suffix}`, DEFAULT_SESSION, { signal })
  },

  createStaffAccount(payload: {
    employee_no: string
    display_name: string
    role: string
    branch_ids: string[]
    phone_last4?: string
    issue_activation_code?: boolean
  }) {
    return request<{
      status: string
      staff_id: string
      employee_no: string
      display_name: string
      role: string
      account_status: string
      authorized_branches: string[]
      one_time_activation_code: string | null
      activation_expires_at: string | null
    }>('/governance/staff', DEFAULT_SESSION, {
      method: 'POST',
      body: payload,
    })
  },

  updateStaffAccount(
    staffId: string,
    payload: {
      display_name?: string
      role?: string
      status?: 'PENDING' | 'ACTIVE' | 'DISABLED'
      branch_ids?: string[]
      phone_last4?: string
    },
  ) {
    return request<{
      status: string
      staff_id: string
      employee_no: string
      account_status: string
      role: string
      auth_version: number
      authorized_branches: string[]
      revoked_sessions: number
    }>(`/governance/staff/${encodeURIComponent(staffId)}`, DEFAULT_SESSION, {
      method: 'PATCH',
      body: payload,
    })
  },

  reissueStaffActivationCode(staffId: string) {
    return request<{
      status: string
      staff_id: string
      employee_no: string
      one_time_activation_code: string
      activation_expires_at: string
    }>(`/governance/staff/${encodeURIComponent(staffId)}/activation-code`, DEFAULT_SESSION, {
      method: 'POST',
    })
  },

  revokeStaffActivationCode(staffId: string) {
    return request<{ status: string; staff_id: string; revoked_codes: number }>(
      `/governance/staff/${encodeURIComponent(staffId)}/activation-code`,
      DEFAULT_SESSION,
      { method: 'DELETE' },
    )
  },

  revokeStaffSessions(staffId: string) {
    return request<{ status: string; staff_id: string; revoked_sessions: number; auth_version: number }>(
      `/governance/staff/${encodeURIComponent(staffId)}/revoke-sessions`,
      DEFAULT_SESSION,
      { method: 'POST' },
    )
  },

  listStaffAudit(params?: { page?: number; limit?: number; employeeNo?: string }, signal?: AbortSignal) {
    const qs = new URLSearchParams()
    if (params?.page) qs.set('page', String(params.page))
    if (params?.limit) qs.set('limit', String(params.limit))
    if (params?.employeeNo) qs.set('employee_no', params.employeeNo)
    const suffix = qs.toString() ? `?${qs.toString()}` : ''
    return request<{
      status: string
      count: number
      total: number
      page: number
      page_size: number
      total_pages: number
      items: StaffAuditItem[]
    }>(`/governance/staff/audit${suffix}`, DEFAULT_SESSION, { signal })
  },
}


export type RequestPhase = 'idle' | 'loading' | 'success' | 'error' | 'forbidden' | 'rate_limited'

export interface RequestErrorInfo {
  phase: 'error' | 'forbidden' | 'rate_limited'
  httpStatus: number
  errorCode: string
  message: string
  retryAfter: number | null
  occurredAt: string
}

export function classifyApiError(err: unknown, fallbackMessage?: string): RequestErrorInfo {
  const defaultFallback = fallbackMessage || bi('请求失败，请稍后重试', 'Request failed. Please try again later.')
  const occurredAt = new Date().toISOString()
  if (err instanceof ApiError) {
    if (err.status === 403) {
      return {
        phase: 'forbidden',
        httpStatus: 403,
        errorCode: err.errorCode,
        message: err.message || bi('当前操作角色无权访问该资源（RBAC 受限）', 'Your role is not authorized to access this resource (RBAC restricted).'),
        retryAfter: null,
        occurredAt,
      }
    }
    if (err.status === 429) {
      return {
        phase: 'rate_limited',
        httpStatus: 429,
        errorCode: err.errorCode,
        message: err.message || bi('请求过于频繁，已触发配额限流', 'Too many requests; rate limit exceeded.'),
        retryAfter: err.retryAfter,
        occurredAt,
      }
    }
    return {
      phase: 'error',
      httpStatus: err.status,
      errorCode: err.errorCode,
      message: err.message || defaultFallback,
      retryAfter: err.retryAfter,
      occurredAt,
    }
  }
  return {
    phase: 'error',
    httpStatus: 0,
    errorCode: 'UNKNOWN_ERROR',
    message: err instanceof Error ? err.message : defaultFallback,
    retryAfter: null,
    occurredAt,
  }
}
