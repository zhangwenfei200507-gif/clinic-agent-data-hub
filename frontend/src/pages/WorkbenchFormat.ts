import { STANDARD_CODE_LABELS } from '../../../shared/clinicalDict'
import type { KnowledgeTab,NavPage,ReviewTab } from '../components/FloatingShell'
import { type RequestErrorInfo } from '../lib/api'
import { formatDateTime } from '../lib/utils'
import type { AgentCallsResponse,CleaningFeedResponse,DiagnosticsTab,HealthResponse,MetricsOverview,OperatorSession,RegisteredApp } from '../types/api'



export interface WorkbenchPageProps {
  session: OperatorSession
  diagnosticsEnabled?: boolean
  loading: boolean
  refreshing: boolean
  health: HealthResponse | null
  healthError: RequestErrorInfo | null
  overview: MetricsOverview | null
  overviewError: RequestErrorInfo | null
  overviewUpdatedAt: string | null
  agentCalls: AgentCallsResponse | null
  agentCallsError: RequestErrorInfo | null
  cleaningFeed: CleaningFeedResponse | null
  cleaningFeedError: RequestErrorInfo | null
  apps: RegisteredApp[]
  appsError: RequestErrorInfo | null
  initialTraceFilter?: string
  onClearTraceFilter?: () => void
  onNavigate: (page: NavPage, subTab?: KnowledgeTab | ReviewTab | DiagnosticsTab, payload?: { eventId?: string }) => void
  onRefreshAll: () => void
}

export const PREVIEW_AGENT_LIMIT = 4
export const PREVIEW_FEED_LIMIT = 5

export const WATERMARK_LABELS: Record<string, string> = {
  knowledge_embedding_sync_at: '知识库向量增量同步',
  raw_records_ingested_at: '原始病历入湖水位线',
  raw_records_consumed_ids: '清洗队列已消费指针',
  patient_l1_sync_at: '患者热记忆快照同步',
  patient_l1_rebuilt_at: '患者热记忆重建同步',
  lifecycle_tiered_at: '冷热分层归档水位线',
}





export function formatWatermarkLabel(key: string): string {
  return WATERMARK_LABELS[key] || key
}

export function formatClinicalCodeLabel(code: string): string {
  if (STANDARD_CODE_LABELS[code]) return STANDARD_CODE_LABELS[code]
  if (code.startsWith('XRAY3D_')) return '3D影像解析'
  if (code.startsWith('PLAN_')) return '诊疗方案'
  if (code.startsWith('EXAM_')) return '临床检查'
  return code
}

/** 解析水位线值：将 ISO 时间或内嵌时间与长原值分离，杜绝长字符串撑爆 1440px 网格宽度 */
export function parseWatermarkDisplay(raw: string | null): { summary: string; isLongRaw: boolean } {
  if (!raw) return { summary: '未记录', isLongRaw: false }
  const trimmed = raw.trim()
  // 匹配 ISO 时间戳（纯时间直接格式化）
  if (/^\d{4}-\d{2}-\d{2}[T\s]\d{2}:\d{2}/.test(trimmed) && trimmed.length <= 40) {
    return { summary: formatDateTime(trimmed), isLongRaw: false }
  }
  // 尝试从 JSON / 复合值中提取时间戳
  const isoMatch = trimmed.match(/\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?/)
  if (isoMatch) {
    return { summary: formatDateTime(isoMatch[0]), isLongRaw: trimmed.length > 36 }
  }
  if (trimmed.length > 26) {
    return { summary: `${trimmed.slice(0, 22)}…`, isLongRaw: true }
  }
  return { summary: trimmed, isLongRaw: false }
}

