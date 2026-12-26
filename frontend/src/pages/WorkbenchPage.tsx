import { STANDARD_CODE_LABELS, STANDARD_CODE_LABELS_EN } from '../../../shared/i18nData'
import { getLocale, type Locale, useI18n } from '../../../shared/i18n'
import type { KnowledgeTab, NavPage, ReviewTab } from '../components/FloatingShell'
import { type RequestErrorInfo, ApiError, api, classifyApiError, isAbortError } from '../lib/api'
import { formatDateTime, cn, formatShortId, formatTimeAgo } from '../lib/utils'
import type { AgentCallsResponse, CleaningFeedResponse, DiagnosticsTab, HealthResponse, MetricsOverview, OperatorSession, RegisteredApp, AgentInteractionItem, CleaningFeedItem, OperatorRole } from '../types/api'
import { ArrowRight, Bot, MessageSquareText, CheckCircle2, Clock, Expand, Plus } from 'lucide-react'
import { useEffect, useMemo, useRef, useState, Suspense } from 'react'
import { toast } from 'sonner'
import { localizeAgentName, localizeAgentRole, localizeClinicalText, localizeOutcomeLabel, localizeToolLabel } from '../../../shared/i18nData'
import { StatusBadge, getVerificationBadgeProps, ServiceStateBanner } from '../components/UiPrimitives'
import CallsTrendChart, {
  AgentCatalogSection,
  AppCredentialsModal,
  CleaningFeedModal,
  InteractionTraceDrawer,
  LiveNeuralPipeline,
  OverviewKpiGrid,
  WatermarkModal,
} from './WorkbenchWidgets'

// --- Merged from WorkbenchFormat.ts ---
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

export const WATERMARK_LABELS_EN: Record<string, string> = {
  knowledge_embedding_sync_at: 'Knowledge Embedding Sync',
  raw_records_ingested_at: 'Raw EMR Ingestion Watermark',
  raw_records_consumed_ids: 'Cleaning Queue Cursor',
  patient_l1_sync_at: 'Patient L1 Snapshot Sync',
  patient_l1_rebuilt_at: 'Patient L1 Rebuild Sync',
  lifecycle_tiered_at: 'Hot/Cold Archival Watermark',
}

export function formatWatermarkLabel(key: string, locale: Locale = getLocale()): string {
  return (locale === 'en' ? WATERMARK_LABELS_EN[key] : WATERMARK_LABELS[key]) || key
}

export function formatClinicalCodeLabel(code: string, locale: Locale = getLocale()): string {
  if (locale === 'en') {
    if (STANDARD_CODE_LABELS_EN[code]) return STANDARD_CODE_LABELS_EN[code]
    if (code.startsWith('XRAY3D_')) return '3D Imaging Analysis'
    if (code.startsWith('PLAN_')) return 'Treatment Plan'
    if (code.startsWith('EXAM_')) return 'Clinical Exam'
    return code
  }
  if (STANDARD_CODE_LABELS[code]) return STANDARD_CODE_LABELS[code]
  if (code.startsWith('XRAY3D_')) return '3D影像解析'
  if (code.startsWith('PLAN_')) return '诊疗方案'
  if (code.startsWith('EXAM_')) return '临床检查'
  return code
}

/** 解析水位线值：将 ISO 时间或内嵌时间与长原值分离，杜绝长字符串撑爆 1440px 网格宽度 */
export function parseWatermarkDisplay(raw: string | null, locale: Locale = getLocale()): { summary: string; isLongRaw: boolean } {
  if (!raw) return { summary: locale === 'en' ? 'Not Recorded' : '未记录', isLongRaw: false }
  const trimmed = raw.trim()
  // 匹配 ISO 时间戳（纯时间直接格式化）
  if (/^\d{4}-\d{2}-\d{2}[T\s]\d{2}:\d{2}/.test(trimmed) && trimmed.length <= 40) {
    return { summary: formatDateTime(trimmed, locale), isLongRaw: false }
  }
  // 尝试从 JSON / 复合值中提取时间戳
  const isoMatch = trimmed.match(/\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?/)
  if (isoMatch) {
    return { summary: formatDateTime(isoMatch[0], locale), isLongRaw: trimmed.length > 36 }
  }
  if (trimmed.length > 26) {
    return { summary: `${trimmed.slice(0, 22)}…`, isLongRaw: true }
  }
  return { summary: trimmed, isLongRaw: false }
}

// --- Merged from useWorkbenchPage.tsx ---
export function useWorkbenchPage({
  session,
  diagnosticsEnabled = false,
  loading,
  refreshing,
  health,
  healthError,
  overview,
  overviewError,
  overviewUpdatedAt,
  agentCalls,
  agentCallsError,
  cleaningFeed,
  cleaningFeedError,
  apps,
  appsError,
  initialTraceFilter,
  onClearTraceFilter,
  onNavigate,
  onRefreshAll,
}: WorkbenchPageProps) {
  const { locale, isEn, bi } = useI18n()
  const [outpatient, setOutpatient] = useState<Record<string, number | null | string> | null>(null)
  useEffect(() => {
    if (session.operatorRole !== 'ADMIN' && session.operatorRole !== 'DOCTOR') return
    const controller = new AbortController()
    api
      .getOutpatientMetrics(session, controller.signal)
      .then((result) => setOutpatient(result.metrics))
      .catch(() => {
        if (!controller.signal.aborted) setOutpatient(null)
      })
    return () => {
      controller.abort()
      setOutpatient(null)
    }
  }, [session, overviewUpdatedAt])

  // === 1. 全量 Agent 调用画像浮动窗口 ===
  const [agentsModalOpen, setAgentsModalOpen] = useState(false)
  const [agentSearch, setAgentSearch] = useState('')
  const [agentRoleFilter, setAgentRoleFilter] = useState('ALL')
  const [agentPage, setAgentPage] = useState(1)
  const [agentPageSize, setAgentPageSize] = useState(8)

  // === 2. 全量清洗流浮动窗口（真实后端分页 + 错误态） ===
  const [feedModalOpen, setFeedModalOpen] = useState(false)
  const [feedStatusFilter, setFeedStatusFilter] = useState('ALL')
  const [feedKeyword, setFeedKeyword] = useState('')
  const [feedPage, setFeedPage] = useState(1)
  const [feedPageSize, setFeedPageSize] = useState(15)
  const [feedModalItems, setFeedModalItems] = useState<CleaningFeedItem[]>([])
  const [feedModalTotal, setFeedModalTotal] = useState(0)
  const [feedModalTotalPages, setFeedModalTotalPages] = useState(1)
  const [loadingFeedModal, setLoadingFeedModal] = useState(false)
  const [feedModalError, setFeedModalError] = useState<RequestErrorInfo | null>(null)
  const [feedModalReloadKey, setFeedModalReloadKey] = useState(0)

  // === 3. 双层渐进式 Agent 对话与链路透视右侧抽屉 ===
  const [selectedAgentKey, setSelectedAgentKey] = useState<string>('ALL')
  const [interactionKeyword, setInteractionKeyword] = useState(initialTraceFilter || '')
  const [guardrailOnly, setGuardrailOnly] = useState(false)
  const [traceDrawerOpen, setTraceDrawerOpen] = useState(Boolean(initialTraceFilter))
  const [interactionPage, setInteractionPage] = useState(1)
  const [interactionPageSize, setInteractionPageSize] = useState(10)
  const [interactionTotal, setInteractionTotal] = useState(0)
  const [interactionTotalPages, setInteractionTotalPages] = useState(1)
  const [interactionCountsByAgent, setInteractionCountsByAgent] = useState<Record<string, number>>({})
  const [interactions, setInteractions] = useState<AgentInteractionItem[]>([])
  const [expandedInteractionId, setExpandedInteractionId] = useState<string | null>(null)
  const [showRawStepKey, setShowRawStepKey] = useState<Record<string, boolean>>({})
  const [loadingTraces, setLoadingTraces] = useState(false)
  const [traceError, setTraceError] = useState<RequestErrorInfo | null>(null)
  const [traceReloadKey, setTraceReloadKey] = useState(0)

  // === 4. 水位线原值详情弹窗 ===
  const [watermarkDetail, setWatermarkDetail] = useState<{ key: string; raw: string } | null>(null)

  // === 5. 新增应用弹窗 & 一次性密钥弹窗 ===
  const [createOpen, setCreateOpen] = useState(false)
  const [newAppId, setNewAppId] = useState('')
  const [newAppName, setNewAppName] = useState('')
  const [newAppRpm, setNewAppRpm] = useState(120)
  const [newAppRoles, setNewAppRoles] = useState<OperatorRole[]>(['FRONT_DESK'])
  const [creatingApp, setCreatingApp] = useState(false)
  const [secretModal, setSecretModal] = useState<{ title: string; subtitle: string; secret: string } | null>(null)

  const traceSeqRef = useRef(0)
  const feedSeqRef = useRef(0)

  useEffect(() => {
    if (initialTraceFilter) {
      setInteractionKeyword(initialTraceFilter)
      setSelectedAgentKey('ALL')
      setGuardrailOnly(false)
      setInteractionPage(1)
      setTraceDrawerOpen(true)
    }
  }, [initialTraceFilter])

  // 加载双层渐进式 Agent 对话与执行链路（真后端分页 + 取消竞态 + 显式错误态）
  useEffect(() => {
    if (!traceDrawerOpen) return
    const controller = new AbortController()
    const seq = ++traceSeqRef.current
    const timer = window.setTimeout(async () => {
      setLoadingTraces(true)
      setTraceError(null)
      try {
        const res = await api.listAgentInteractions(
          session,
          {
            agentKey: selectedAgentKey,
            guardrailOnly,
            keyword: interactionKeyword.trim() || undefined,
            page: interactionPage,
            limit: interactionPageSize,
          },
          controller.signal,
        )
        if (!controller.signal.aborted && seq === traceSeqRef.current) {
          setInteractions(res.items)
          setInteractionTotal(res.total)
          setInteractionTotalPages(res.total_pages)
          setInteractionCountsByAgent(res.counts_by_agent || {})
        }
      } catch (err) {
        if (!isAbortError(err) && seq === traceSeqRef.current) {
          setTraceError(classifyApiError(err, bi('加载 Agent 对话与链路记录失败', 'Failed to load Agent interaction traces')))
        }
      } finally {
        if (seq === traceSeqRef.current) setLoadingTraces(false)
      }
    }, 150)
    return () => {
      controller.abort()
      window.clearTimeout(timer)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [traceDrawerOpen, selectedAgentKey, guardrailOnly, interactionKeyword, interactionPage, interactionPageSize, traceReloadKey, session])

  // 加载全量清洗流浮动窗口
  useEffect(() => {
    if (!feedModalOpen) return
    const controller = new AbortController()
    const seq = ++feedSeqRef.current
    const timer = window.setTimeout(async () => {
      setLoadingFeedModal(true)
      setFeedModalError(null)
      try {
        const res = await api.getCleaningFeed(
          session,
          {
            statusFilter: feedStatusFilter,
            keyword: feedKeyword.trim() || undefined,
            page: feedPage,
            limit: feedPageSize,
          },
          controller.signal,
        )
        if (!controller.signal.aborted && seq === feedSeqRef.current) {
          setFeedModalItems(res.items)
          setFeedModalTotal(res.total)
          setFeedModalTotalPages(res.total_pages)
        }
      } catch (err) {
        if (!isAbortError(err) && seq === feedSeqRef.current) {
          setFeedModalError(classifyApiError(err, bi('加载清洗变更流失败', 'Failed to load cleaning event feed')))
        }
      } finally {
        if (seq === feedSeqRef.current) setLoadingFeedModal(false)
      }
    }, 150)
    return () => {
      controller.abort()
      window.clearTimeout(timer)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [feedModalOpen, feedStatusFilter, feedKeyword, feedPage, feedPageSize, feedModalReloadKey, session])

  const allAgents = agentCalls?.agents || []
  const filteredAgents = useMemo(() => {
    const kw = agentSearch.trim().toLowerCase()
    return allAgents.filter((ag) => {
      if (agentRoleFilter !== 'ALL' && ag.primary_role !== agentRoleFilter) return false
      if (kw && !ag.agent_id.toLowerCase().includes(kw)) return false
      return true
    })
  }, [allAgents, agentSearch, agentRoleFilter])

  const agentTotalPages = Math.max(1, Math.ceil(filteredAgents.length / agentPageSize))
  const pagedAgents = filteredAgents.slice((agentPage - 1) * agentPageSize, agentPage * agentPageSize)

  const hasValidOverview = Boolean(overview)
  const hasPrimaryFault = Boolean(healthError || overviewError)
  const primaryError = overviewError || healthError
  const isHealthyAndClear =
    !loading &&
    !hasPrimaryFault &&
    health?.status === 'ok' &&
    Boolean(overview) &&
    (overview!.clinical_quality.events_by_status.CONFLICT_PENDING || 0) === 0

  const isolatedConflicts = overview?.clinical_quality.events_by_status.CONFLICT_PENDING || 0
  const hasIsolatedConflicts = hasValidOverview && isolatedConflicts > 0

  const calls24h = overview?.gateway_audit_24h.total_calls
  const blocked24h = overview?.gateway_audit_24h.guardrail_triggered_calls
  const p95Ms = overview?.gateway_audit_24h.p95_latency_ms
  const avgMs = overview?.gateway_audit_24h.avg_latency_ms
  const autoSummary = cleaningFeed?.auto_closed_summary
  const kb = overview?.knowledge_base

  const handleCopy = async (text: string, label: string) => {
    try {
      await navigator.clipboard.writeText(text)
      toast.success(bi(`已复制${label}`, `Copied ${label}`))
    } catch {
      toast.error(bi('剪贴板复制失败，请手动选中复制', 'Failed to copy to clipboard. Please copy manually.'))
    }
  }

  const handleCreateApp = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!newAppId.trim() || !newAppName.trim() || newAppRoles.length === 0) {
      toast.error(bi('请填写应用 ID、名称并至少选择一个允许角色', 'Please enter App ID, App Name, and at least one allowed role'))
      return
    }
    setCreatingApp(true)
    try {
      const res = await api.registerApp(session, {
        app_id: newAppId.trim(),
        app_name: newAppName.trim(),
        allowed_roles: newAppRoles,
        rate_limit_per_minute: Number(newAppRpm) || 120,
      })
      setCreateOpen(false)
      setNewAppId('')
      setNewAppName('')
      setNewAppRpm(120)
      toast.success(bi(`已成功接入应用 ${res.app.app_id}`, `Registered application ${res.app.app_id}`))
      if (res.app.api_key) {
        setSecretModal({
          title: bi(`应用 ${res.app.app_id} 一次性 API Key`, `One-Time API Key for ${res.app.app_id}`),
          subtitle: bi(
            '该明文密钥仅展示一次（后端仅保存 SHA-256 哈希），请立即复制保存。',
            'This plaintext secret is shown only once (only a SHA-256 hash is stored). Copy and save it now.',
          ),
          secret: res.app.api_key,
        })
      }
      onRefreshAll()
    } catch (err) {
      toast.error(
        err instanceof ApiError
          ? isEn
            ? localizeClinicalText(err.message, 'en')
            : err.message
          : bi('创建应用失败', 'Failed to register application'),
      )
    } finally {
      setCreatingApp(false)
    }
  }

  const handleIssueJwt = async (appId: string) => {
    try {
      const res = await api.issueAppToken(session, appId, 3600)
      const mins = Math.round(res.expires_in / 60)
      setSecretModal({
        title: bi(`应用 ${appId} 短期 HS256 JWT`, `Short-Lived HS256 JWT for ${appId}`),
        subtitle: bi(
          `有效期 ${mins} 分钟，可在请求头 Authorization: Bearer <token> 中使用。`,
          `Valid for ${mins} minutes. Pass via header Authorization: Bearer <token>.`,
        ),
        secret: res.access_token,
      })
    } catch (err) {
      toast.error(
        err instanceof ApiError
          ? isEn
            ? localizeClinicalText(err.message, 'en')
            : err.message
          : bi('签发 JWT 失败', 'Failed to issue JWT'),
      )
    }
  }

  const handleRevokeApp = async (appId: string) => {
    if (
      !window.confirm(
        bi(
          `确定立即吊销应用 "${appId}"？吊销后其 API Key 与已签发 JWT 将立即返回 401。`,
          `Revoke application "${appId}" immediately? Its API Key and issued JWTs will immediately return HTTP 401.`,
        ),
      )
    ) {
      return
    }
    try {
      await api.revokeApp(session, appId)
      toast.success(bi(`已即时吊销应用 ${appId}`, `Revoked application ${appId}`))
      onRefreshAll()
    } catch (err) {
      toast.error(
        err instanceof ApiError
          ? isEn
            ? localizeClinicalText(err.message, 'en')
            : err.message
          : bi('吊销应用失败', 'Failed to revoke application'),
      )
    }
  }

  const toggleRole = (role: OperatorRole) => {
    setNewAppRoles((prev) => (prev.includes(role) ? prev.filter((r) => r !== role) : [...prev, role]))
  }

  const openInteractionsDrawer = (opts?: { agentKey?: string | null; guardrailOnly?: boolean }) => {
    setAgentsModalOpen(false)
    setSelectedAgentKey(opts?.agentKey || 'ALL')
    setGuardrailOnly(Boolean(opts?.guardrailOnly))
    setInteractionKeyword('')
    setInteractionPage(1)
    setExpandedInteractionId(null)
    setTraceDrawerOpen(true)
  }

  const hourlySeries = agentCalls?.hourly_series || []
  const previewAgents = allAgents.slice(0, PREVIEW_AGENT_LIMIT)
  const previewFeed = (cleaningFeed?.items || []).slice(0, PREVIEW_FEED_LIMIT)
  const totalFeedCount = cleaningFeed?.total ?? autoSummary?.total_events ?? previewFeed.length

  const renderAgentRow = (ag: AgentCallsResponse['agents'][number]) => {
    const displayName = localizeAgentName(ag.agent_id, ag.agent_name_zh || ag.agent_id, locale)
    const roleLabel = ag.primary_role ? localizeAgentRole(ag.agent_id, ag.primary_role, locale) : bi('智能体', 'Agent')
    return (
      <div
        key={ag.agent_id}
        className="rounded-xl border border-slate-200 bg-slate-50/50 p-3.5 hover:border-[#0D9488]/60 hover:bg-white transition-colors min-w-0 max-w-full overflow-hidden"
      >
        <div className="flex flex-wrap items-center justify-between gap-2 min-w-0">
          <div className="flex items-center gap-2.5 min-w-0 flex-1">
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-[#0D9488]/10 text-[#0D9488]">
              <Bot className="h-4.5 w-4.5" />
            </div>
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-2 min-w-0">
                <span className="text-[15px] font-bold text-slate-900">{displayName}</span>
                <StatusBadge tone="info" label={roleLabel} compact />
              </div>
              <div className="mt-0.5 text-[13px] text-slate-600 tabular-nums">
                {isEn ? (
                  <>
                    <strong>{ag.calls_24h}</strong> runs · Guardrails{' '}
                    <strong className={ag.blocked_24h > 0 ? 'text-[#DC2626]' : 'text-slate-900'}>{ag.blocked_24h}</strong>
                    {ag.p95_ms > 0 ? (
                      <>
                        {' '}
                        · P95 <strong>{Math.round(ag.p95_ms)} ms</strong>
                      </>
                    ) : null}
                  </>
                ) : (
                  <>
                    累计执行 <strong>{ag.calls_24h}</strong> 次 · 护栏触发{' '}
                    <strong className={ag.blocked_24h > 0 ? 'text-[#DC2626]' : 'text-slate-900'}>{ag.blocked_24h}</strong> 次
                    {ag.p95_ms > 0 ? (
                      <>
                        {' '}
                        · 响应 <strong>{Math.round(ag.p95_ms)} ms</strong>
                      </>
                    ) : null}
                  </>
                )}
              </div>
            </div>
          </div>
          <button
            type="button"
            onClick={() => openInteractionsDrawer({ agentKey: ag.agent_id })}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-[13px] font-semibold text-slate-800 hover:border-[#0D9488] hover:text-[#0F766E] whitespace-nowrap shrink-0 cursor-pointer"
          >
            <MessageSquareText className="h-3.5 w-3.5 text-[#0D9488]" />
            <span>{bi('查看回复与记录', 'Inspect Replies & Trace')}</span>
          </button>
        </div>
        {ag.top_tools.length > 0 && (
          <div className="mt-2.5 flex flex-wrap gap-1.5 min-w-0">
            {ag.top_tools.map((t) => (
              <span
                key={`${ag.agent_id}-${t.tool_name}-${t.tool_label_zh || ''}`}
                className="max-w-full rounded-md bg-white border border-slate-200 px-2 py-0.5 text-[12px] font-medium text-slate-700"
              >
                {localizeToolLabel(t.tool_name, t.tool_label_zh, locale)} ({t.count})
              </span>
            ))}
          </div>
        )}
      </div>
    )
  }

  const renderFeedRow = (item: CleaningFeedItem, fromModal = false) => {
    const badge = getVerificationBadgeProps(item.cleaning_outcome)
    const badgeLabel =
      isEn && /[\u4e00-\u9fff]/.test(badge.label)
        ? localizeOutcomeLabel(item.cleaning_outcome, 'en') || localizeClinicalText(badge.label, 'en')
        : badge.label
    const hasEvidence = item.event_type !== 'CLEANING_NOOP'
    const siteLabel =
      item.anatomical_site === 'ALL'
        ? bi('牙位 全口', 'Full Mouth')
        : bi(`牙位 ${item.anatomical_site}`, `Tooth #${item.anatomical_site}`)
    return (
      <div
        key={item.event_id}
        className={cn(
          'rounded-xl border p-3.5 transition-colors min-w-0',
          item.cleaning_outcome === 'CONFLICT_ISOLATED'
            ? 'border-[#FCA5A5] bg-[#FEF2F2]/50'
            : item.cleaning_outcome === 'EVIDENCE_ISOLATED'
              ? 'border-[#F59E0B] bg-[#FFFBEB]/60'
              : 'border-slate-200 bg-white',
        )}
      >
        <div className="flex items-start justify-between gap-2">
          <StatusBadge tone={badge.tone} label={badgeLabel} compact />
          <span className="text-[12px] text-slate-600 tabular-nums shrink-0">{formatTimeAgo(item.updated_at, locale)}</span>
        </div>
        <p className="mt-2 text-[14px] font-medium text-slate-900 leading-snug line-clamp-2 break-words">
          {isEn ? localizeClinicalText(item.raw_description, 'en') : item.raw_description}
        </p>
        <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-[12px] text-slate-600">
          <div className="flex flex-wrap items-center gap-2 min-w-0">
            {item.anatomical_site && (
              <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-slate-800">{siteLabel}</span>
            )}
            {item.standard_code && (
              <span className="rounded bg-teal-50 border border-teal-200/80 px-1.5 py-0.5 font-medium text-[#0F766E]">
                {formatClinicalCodeLabel(item.standard_code, locale)}
              </span>
            )}
            <span className="font-mono">
              {bi('患者', 'Patient')} {formatShortId(item.patient_uuid, 8)}
            </span>
          </div>
          {hasEvidence && (
            <button
              type="button"
              onClick={() => {
                if (fromModal) setFeedModalOpen(false)
                onNavigate('review', 'conflicts', { eventId: item.event_id })
              }}
              className="inline-flex items-center gap-1 font-semibold text-[#0F766E] hover:underline cursor-pointer shrink-0"
            >
              <span>{bi('查看证据', 'View Evidence')}</span>
              <ArrowRight className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
      </div>
    )
  }

  return {
    allAgents, filteredAgents, agentTotalPages, pagedAgents, hasValidOverview,
    primaryError, isHealthyAndClear, isolatedConflicts, hasIsolatedConflicts, calls24h,
    blocked24h, p95Ms, avgMs, autoSummary, kb,
    handleCopy, handleCreateApp, handleIssueJwt, handleRevokeApp, toggleRole,
    openInteractionsDrawer, hourlySeries, previewAgents, previewFeed, totalFeedCount,
    renderAgentRow, renderFeedRow, outpatient, agentsModalOpen, agentSearch,
    agentRoleFilter, agentPage, agentPageSize, feedModalOpen, feedStatusFilter,
    feedKeyword, feedPage, feedPageSize, feedModalItems, feedModalTotal,
    feedModalTotalPages, loadingFeedModal, feedModalError, selectedAgentKey, interactionKeyword,
    guardrailOnly, traceDrawerOpen, interactionPage, interactionPageSize, interactionTotal,
    interactionTotalPages, interactionCountsByAgent, interactions, expandedInteractionId, showRawStepKey,
    loadingTraces, traceError, watermarkDetail, createOpen, newAppId,
    newAppName, newAppRpm, newAppRoles, creatingApp, secretModal,
    setAgentsModalOpen, setAgentSearch, setAgentRoleFilter, setAgentPage, setAgentPageSize,
    setFeedModalOpen, setFeedStatusFilter, setFeedKeyword, setFeedPage, setFeedPageSize,
    setFeedModalReloadKey, setSelectedAgentKey, setInteractionKeyword, setGuardrailOnly, setTraceDrawerOpen,
    setInteractionPage, setInteractionPageSize, setExpandedInteractionId, setShowRawStepKey, setTraceReloadKey,
    setWatermarkDetail, setCreateOpen, setNewAppId, setNewAppName, setNewAppRpm,
    setSecretModal, session, diagnosticsEnabled, loading, refreshing,
    overview, overviewError, overviewUpdatedAt, agentCalls, agentCallsError,
    cleaningFeed, cleaningFeedError, apps, appsError, onClearTraceFilter,
    onNavigate, onRefreshAll
  }
}

// --- Merged from WorkbenchPage.tsx ---
export function WorkbenchPage(props: WorkbenchPageProps) {
  const { locale, isEn, bi } = useI18n()
  const state = useWorkbenchPage(props)
  const {
    allAgents, primaryError, isHealthyAndClear, isolatedConflicts, hasIsolatedConflicts,
    handleCopy, openInteractionsDrawer, hourlySeries, previewAgents, previewFeed,
    totalFeedCount, renderAgentRow, renderFeedRow, outpatient, setAgentsModalOpen,
    setAgentPage, setFeedModalOpen, setFeedPage, setWatermarkDetail, setCreateOpen,
    session, diagnosticsEnabled, loading, refreshing, overview,
    overviewError, overviewUpdatedAt, agentCalls, agentCallsError, cleaningFeed,
    cleaningFeedError, onNavigate, onRefreshAll,
  } = state

  const outpatientMetricLabels: ReadonlyArray<readonly [string, string]> = [
    ['checked_in', bi('门诊建档', 'Checked In')],
    ['seen', bi('已接诊', 'Seen')],
    ['treated', bi('已完成治疗', 'Treated')],
    ['closed', bi('已结案归档', 'Closed')],
    ['return_visits', bi('复诊记录', 'Return Visits')],
    ['awaiting_read', bi('待阅片', 'Awaiting Read')],
    ['needs_original', bi('待补原片', 'Original Needed')],
    ['referenced_results', bi('影像已引用', 'Imaging Cited')],
  ]

  return (
    <div className="space-y-5 min-w-0">
      {/* 0. 多智能体实时协同拓扑 */}
      <h1 className="sr-only">{bi('数据中台工作台', 'Data Hub Workbench')}</h1>
      <LiveNeuralPipeline
        overview={overview}
        agentCalls={agentCalls}
        cleaningFeed={cleaningFeed}
        onJumpCleaning={() => onNavigate('review', 'conflicts')}
        onJumpKnowledge={() => onNavigate('knowledge', 'search')}
        onOpenInteractions={openInteractionsDrawer}
      />

      {/* 1. 顶部行动 / 故障状态条（严格遵循状态契约：故障态绝不渲染绿色“无阻断/正常运行”） */}
      {primaryError ? (
        <ServiceStateBanner
          error={primaryError}
          staleTimestamp={overview ? overviewUpdatedAt : null}
          onRetry={onRefreshAll}
          retrying={refreshing}
        />
      ) : loading ? (
        <section aria-label={bi('正在加载工作台', 'Loading workbench')} className="mac-card px-5 py-4 text-[14px] text-slate-600">
          {bi('正在连接中台网关并同步实时观测指标…', 'Connecting to Data Hub gateway and syncing live telemetry…')}
        </section>
      ) : hasIsolatedConflicts ? (
        <section
          aria-label={bi('Agent 自动清洗状态', 'Autonomous cleaning status')}
          className="mac-card border-l-4 border-l-[#0D9488] bg-gradient-to-r from-[#F0FDFA]/80 via-white to-white p-4 sm:px-5"
        >
          <div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4">
            <div className="flex items-start gap-3 min-w-0">
              <div className="mt-0.5 flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-[#ECFDF5] text-[#0F766E] border border-[#A7F3D0]">
                <Bot className="h-5 w-5" />
              </div>
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="text-[16px] font-bold text-slate-900">
                    {bi('Agent 全自动清洗在线', 'Autonomous Cleaning Online')}
                  </h2>
                  {isolatedConflicts > 0 && (
                    <StatusBadge
                      tone="info"
                      label={bi(`已自动隔离冲突 ${isolatedConflicts} 项`, `${isolatedConflicts} Conflict(s) Isolated`)}
                      compact
                    />
                  )}
                </div>
                <p className="mt-1 text-[14px] text-slate-700">
                  {bi(
                    '冲突记录已由 Agent 自动隔离归档并保留推理依据，不影响已核验的患者主档案供诊所业务读取。',
                    'Conflicting records are automatically isolated with audit reasoning without disrupting verified patient profiles for clinic workflows.',
                  )}
                </p>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2.5 shrink-0">
              <button
                type="button"
                onClick={() => onNavigate('review', 'conflicts')}
                className="mac-spring-btn inline-flex items-center gap-1.5 rounded-xl border border-[#0D9488]/40 bg-white px-4 py-2.5 text-[14px] font-semibold text-[#0F766E] hover:bg-[#F0FDFA] cursor-pointer"
              >
                <span>{bi('查看自动清洗记录', 'View Cleaning Audit')}</span>
                <ArrowRight className="h-4 w-4" />
              </button>
            </div>
          </div>
        </section>
      ) : isHealthyAndClear ? (
        <section
          aria-label={bi('运行状态正常', 'System healthy')}
          className="mac-card border-l-4 border-l-[#047857] bg-[#ECFDF5]/60 px-5 py-3.5 flex flex-wrap items-center justify-between gap-3"
        >
          <div className="flex items-center gap-3 min-w-0">
            <CheckCircle2 className="h-5 w-5 text-[#047857] shrink-0" />
            <p className="text-[14px] font-medium text-slate-900">
              {isEn ? (
                <>
                  <strong className="text-[#047857]">No Isolated Conflicts</strong> · Agent gateway and cleaning services are online.
                </>
              ) : (
                <>
                  <strong className="text-[#047857]">当前无冲突隔离记录</strong> · Agent 网关与清洗服务在线。
                </>
              )}
            </p>
          </div>
          {diagnosticsEnabled && (
            <button
              type="button"
              onClick={() => onNavigate('diagnostics', 'agent')}
              className="text-[13px] font-semibold text-[#0F766E] hover:underline inline-flex items-center gap-1 cursor-pointer shrink-0"
            >
              <span>{bi('打开测试与诊断', 'Open Diagnostics')}</span>
              <ArrowRight className="h-3.5 w-3.5" />
            </button>
          )}
        </section>
      ) : null}

      {/* 2. 四项高可读核心指标（简洁直观，移除冗余技术说明小字） */}
      <OverviewKpiGrid state={state} />

      {/* 3. 主双栏区（左右等高对齐 items-stretch，彻底消除底栏左侧大片留白） */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-stretch min-w-0">
        <div className="lg:col-span-7 flex flex-col gap-5 min-w-0">
          {/* 24小时趋势图 */}
          <section className="mac-card p-5 min-w-0">
            <div className="flex flex-wrap items-center justify-between gap-2 mb-4">
              <div className="min-w-0">
                <h2 className="text-[16px] font-bold text-slate-900">
                  {bi('AI 智能体 24 小时调用与护栏趋势', '24h AI Agent Calls & Guardrail Trend')}
                </h2>
              </div>
              <div className="flex items-center gap-4 text-[13px] font-medium text-slate-700 shrink-0">
                <span className="inline-flex items-center gap-1.5">
                  <span className="h-2.5 w-2.5 rounded-full bg-[#0D9488]" />
                  {bi('总调用', 'Total Calls')}
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="h-2.5 w-2.5 rounded-full bg-[#DC2626]" />
                  {bi('护栏拦截', 'Guardrail Blocks')}
                </span>
              </div>
            </div>

            {agentCallsError && !agentCalls ? (
              <ServiceStateBanner error={agentCallsError} onRetry={onRefreshAll} retrying={refreshing} compact />
            ) : loading ? (
              <div className="flex h-[200px] items-center justify-center text-[14px] text-slate-600">
                {bi('正在加载近 24 小时趋势曲线…', 'Loading 24h trend chart…')}
              </div>
            ) : hourlySeries.length > 0 ? (
              <Suspense
                fallback={
                  <div className="flex h-[220px] items-center justify-center text-[13px] text-slate-600">
                    {bi('正在渲染趋势图表…', 'Rendering trend chart…')}
                  </div>
                }
              >
                <CallsTrendChart data={hourlySeries} />
              </Suspense>
            ) : (
              <div className="flex h-[180px] flex-col items-center justify-center rounded-xl border border-dashed border-slate-300 bg-slate-50/70 text-center px-4">
                <p className="text-[14px] font-medium text-slate-700">
                  {bi('近 24 小时尚无工具调用记录', 'No tool calls recorded in the last 24 hours')}
                </p>
                <p className="mt-1 text-[13px] text-slate-600">
                  {bi(
                    '前往「实测台」或「知识库」执行一次查询后，此处将即时绘制真实轨迹。',
                    'Run a query in Diagnostics or Knowledge Base to plot live trajectories here.',
                  )}
                </p>
              </div>
            )}
          </section>

          {/* 在线 AI 智能体协同矩阵（仅展示真实 AI Agent，已剔除人类后台点击） */}
          <section className="mac-card p-5 min-w-0 flex-1 flex flex-col justify-between">
            <div>
              <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
                <div className="min-w-0">
                  <h2 className="text-[16px] font-bold text-slate-900">
                    {bi(`接入 AI 智能体（${allAgents.length}）`, `Connected AI Agents (${allAgents.length})`)}
                  </h2>
                </div>
                <div className="flex flex-wrap items-center gap-2 shrink-0">
                  <button
                    type="button"
                    onClick={() => openInteractionsDrawer({ agentKey: 'ALL' })}
                    className="mac-spring-btn inline-flex items-center gap-1.5 rounded-xl border border-[#0D9488]/40 bg-[#0D9488]/5 px-3 py-2 text-[13px] font-semibold text-[#0F766E] hover:bg-[#0D9488]/10 whitespace-nowrap cursor-pointer"
                  >
                    <MessageSquareText className="h-3.5 w-3.5" />
                    <span>{bi('对话与链路透视', 'Inspect Traces')}</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setAgentPage(1)
                      setAgentsModalOpen(true)
                    }}
                    className="mac-spring-btn rounded-xl border border-slate-200 bg-white px-3 py-2 text-[13px] font-semibold text-slate-800 hover:border-slate-300 whitespace-nowrap cursor-pointer"
                  >
                    {bi('凭证管理', 'Credentials')}
                    {session.operatorRole !== 'ADMIN' && bi('（只读）', ' (Read-Only)')}
                  </button>
                  <button
                    type="button"
                    disabled={session.operatorRole !== 'ADMIN'}
                    title={
                      session.operatorRole !== 'ADMIN'
                        ? bi('仅管理员角色可注册新应用', 'Only Admin role can register new applications')
                        : bi('注册新的外部 Agent 应用', 'Register a new external Agent application')
                    }
                    onClick={() => setCreateOpen(true)}
                    className="mac-spring-btn inline-flex items-center gap-1.5 rounded-xl bg-[#0D9488] px-3.5 py-2 text-[13px] font-semibold text-white hover:bg-[#0F766E] disabled:opacity-50 disabled:cursor-not-allowed whitespace-nowrap cursor-pointer"
                  >
                    <Plus className="h-4 w-4" />
                    <span>{bi('接入应用', 'Register App')}</span>
                  </button>
                </div>
              </div>

              {agentCallsError && !agentCalls ? (
                <ServiceStateBanner error={agentCallsError} onRetry={onRefreshAll} retrying={refreshing} compact />
              ) : loading ? (
                <p className="text-[13px] text-slate-600 py-6 text-center">
                  {bi('正在加载 Agent 调用画像…', 'Loading Agent activity profiles…')}
                </p>
              ) : previewAgents.length === 0 ? (
                <p className="text-[13px] text-slate-600 rounded-xl bg-slate-50 border border-slate-200 p-4">
                  {bi('近 24 小时暂无活跃 Agent 调用记录。', 'No active Agent calls in the last 24 hours.')}
                </p>
              ) : (
                <div className="space-y-2.5">{previewAgents.map(renderAgentRow)}</div>
              )}
            </div>

            {allAgents.length > PREVIEW_AGENT_LIMIT && (
              <button
                type="button"
                onClick={() => {
                  setAgentPage(1)
                  setAgentsModalOpen(true)
                }}
                className="mt-4 w-full rounded-xl border border-dashed border-slate-300 bg-slate-50/80 py-2.5 text-[13px] font-semibold text-[#0F766E] hover:border-[#0D9488] hover:bg-[#0D9488]/5 transition-colors cursor-pointer"
              >
                {bi(
                  `在浮动窗口中查看剩余 ${allAgents.length - PREVIEW_AGENT_LIMIT} 个 Agent 与凭证管理（支持搜索与分页） →`,
                  `View ${allAgents.length - PREVIEW_AGENT_LIMIT} more Agent(s) & credentials in modal (search & pagination) →`,
                )}
              </button>
            )}
          </section>
        </div>

        {/* 右侧 5 栏：最新 5 条清洗变更流（与左栏等高平齐，水位线已下沉至底部全宽对称区） */}
        <div className="lg:col-span-5 flex flex-col min-w-0">
          <section className="mac-card p-5 min-w-0 h-full flex flex-col justify-between">
            <div>
              <div className="flex flex-wrap items-center justify-between gap-2 mb-4">
                <div className="min-w-0">
                  <h2 className="text-[16px] font-bold text-slate-900">
                    {bi('自动清洗与状态变更流', 'Autonomous Cleaning & State Stream')}
                  </h2>
                  <p className="text-[13px] text-slate-600 mt-0.5">
                    {cleaningFeed
                      ? bi(
                          `仅展示最新 ${previewFeed.length} 条，共 ${totalFeedCount} 条`,
                          `Showing latest ${previewFeed.length} of ${totalFeedCount} events`,
                        )
                      : bi('自动清洗引擎实时事件流', 'Real-time autonomous cleaning event stream')}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => {
                    setFeedPage(1)
                    setFeedModalOpen(true)
                  }}
                  className="inline-flex items-center gap-1 rounded-lg border border-[#0D9488]/40 bg-[#0D9488]/5 px-2.5 py-1.5 text-[13px] font-semibold text-[#0F766E] hover:bg-[#0D9488]/10 whitespace-nowrap shrink-0 cursor-pointer"
                >
                  <Expand className="h-3.5 w-3.5" />
                  <span>{bi(`全部 (${totalFeedCount})`, `All (${totalFeedCount})`)}</span>
                </button>
              </div>

              {cleaningFeedError && !cleaningFeed ? (
                <ServiceStateBanner error={cleaningFeedError} onRetry={onRefreshAll} retrying={refreshing} compact />
              ) : loading ? (
                <p className="text-[13px] text-slate-600 py-6 text-center">
                  {bi('正在加载清洗变更流…', 'Loading cleaning stream…')}
                </p>
              ) : previewFeed.length === 0 ? (
                <p className="text-[13px] text-slate-600 rounded-xl bg-slate-50 border border-slate-200 p-4">
                  {bi('当前暂无临床清洗事件记录。', 'No clinical cleaning events recorded yet.')}
                </p>
              ) : (
                <div className="space-y-2.5">{previewFeed.map((item) => renderFeedRow(item, false))}</div>
              )}
            </div>

            {totalFeedCount > PREVIEW_FEED_LIMIT && (
              <button
                type="button"
                onClick={() => {
                  setFeedPage(1)
                  setFeedModalOpen(true)
                }}
                className="mt-4 w-full rounded-xl border border-dashed border-slate-300 bg-slate-50/80 py-2.5 text-[13px] font-semibold text-[#0F766E] hover:border-[#0D9488] hover:bg-[#0D9488]/5 transition-colors cursor-pointer"
              >
                {bi(
                  `打开浮动窗口分页查阅全部 ${totalFeedCount} 条清洗记录 →`,
                  `Browse all ${totalFeedCount} cleaning records in modal →`,
                )}
              </button>
            )}
          </section>
        </div>
      </div>

      {/* 4. 底部全宽对称治理带：诊所门诊联动 + 增量水位线同步状态 */}
      {outpatient ? (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-stretch min-w-0">
          <section
            className="mac-card p-5 lg:col-span-7 flex flex-col justify-between min-w-0"
            aria-label={bi('诊所门诊联动数据', 'Clinic outpatient sync metrics')}
          >
            <div>
              <div className="flex flex-wrap items-center justify-between gap-2 mb-3.5">
                <div>
                  <h2 className="text-[16px] font-bold text-slate-900">
                    {bi('诊所门诊联动概览', 'Clinic Outpatient Sync Overview')}
                  </h2>
                  <p className="text-[13px] text-slate-600 mt-0.5">
                    {bi('统计近 30 天门店接诊流转与影像 AI 协同引用情况', '30-day clinic encounter flow and Imaging AI reference telemetry')}
                  </p>
                </div>
                <span className="rounded-full bg-teal-50 border border-teal-200 px-2.5 py-1 text-[12px] font-semibold text-[#0F766E]">
                  {bi('近 30 天实时口径', 'Live 30-Day Window')}
                </span>
              </div>
              <dl className="grid grid-cols-2 sm:grid-cols-4 gap-3">
                {outpatientMetricLabels.map(([key, label]) => (
                  <div key={key} className="rounded-xl border border-slate-200/80 bg-slate-50/70 px-3.5 py-2.5">
                    <dt className="text-[12px] font-medium text-slate-600">{label}</dt>
                    <dd className="mt-1 text-[20px] font-bold text-slate-900 tabular-nums">{outpatient[key] ?? '—'}</dd>
                  </div>
                ))}
              </dl>
            </div>
            <p className="mt-3 text-[12px] text-slate-500">
              {bi(
                `影像引用统计口径为回传满 24 小时的 ${outpatient.eligible_results ?? '—'} 份影像检查单，确保诊所端与中台数据双端一致。`,
                `Imaging citation scope covers ${outpatient.eligible_results ?? '—'} radiology reports returned >24h ago, ensuring clinic-hub consistency.`,
              )}
            </p>
          </section>

          <section
            className="mac-card p-5 lg:col-span-5 flex flex-col justify-between min-w-0"
            aria-label={bi('增量水位线同步状态', 'Incremental watermark sync status')}
          >
            <div>
              <div className="flex items-center justify-between gap-2 mb-3.5">
                <div className="flex items-center gap-2">
                  <Clock className="h-4.5 w-4.5 text-[#0D9488] shrink-0" />
                  <h2 className="text-[16px] font-bold text-slate-900">
                    {bi('增量水位线同步状态', 'Incremental Watermark Sync')}
                  </h2>
                </div>
                <span className="text-[12px] text-slate-500">{bi('自动增量巡检', 'Auto Incremental Polling')}</span>
              </div>
              {overviewError && !overview ? (
                <ServiceStateBanner error={overviewError} onRetry={onRefreshAll} retrying={refreshing} compact />
              ) : (
                <div className="space-y-2.5 text-[13px] min-w-0">
                  {Object.entries(overview?.incremental_watermarks || {}).map(([key, val]) => {
                    const parsed = parseWatermarkDisplay(val, locale)
                    const labelText = formatWatermarkLabel(key, locale)
                    return (
                      <div
                        key={key}
                        className="flex items-center justify-between gap-2 rounded-xl bg-slate-50/80 border border-slate-200/80 px-3.5 py-2.5 min-w-0"
                      >
                        <span className="font-medium text-slate-800 truncate min-w-0 flex-1" title={`${labelText} (${key})`}>
                          {labelText}
                        </span>
                        <div className="flex items-center gap-1.5 shrink-0">
                          <span className="font-mono text-[12px] font-semibold text-slate-900 tabular-nums whitespace-nowrap">
                            {parsed.summary}
                          </span>
                          {val && (
                            <button
                              type="button"
                              onClick={() =>
                                parsed.isLongRaw
                                  ? setWatermarkDetail({ key: labelText, raw: val })
                                  : void handleCopy(val, bi(`水位线「${labelText}」`, `Watermark "${labelText}"`))
                              }
                              title={
                                parsed.isLongRaw
                                  ? bi('查看并复制完整同步指针', 'View and copy full sync cursor')
                                  : bi('复制同步时间', 'Copy sync timestamp')
                              }
                              className="rounded-md border border-slate-200 bg-white px-2 py-0.5 text-[12px] font-medium text-[#0369A1] hover:border-[#0D9488] cursor-pointer"
                            >
                              {parsed.isLongRaw ? bi('详情', 'Details') : bi('复制', 'Copy')}
                            </button>
                          )}
                        </div>
                      </div>
                    )
                  })}
                  {Object.keys(overview?.incremental_watermarks || {}).length === 0 && (
                    <p className="text-slate-600">
                      {bi(
                        '尚未记录水位线，可点击顶栏「增量同步」执行首轮同步。',
                        'No watermarks recorded yet. Click "Incremental Sync" in the header to run the initial sync.',
                      )}
                    </p>
                  )}
                </div>
              )}
            </div>
          </section>
        </div>
      ) : (
        <section
          className="mac-card p-5 min-w-0"
          aria-label={bi('增量水位线同步状态', 'Incremental watermark sync status')}
        >
          <div className="flex items-center justify-between gap-2 mb-3.5">
            <div className="flex items-center gap-2">
              <Clock className="h-4.5 w-4.5 text-[#0D9488] shrink-0" />
              <h2 className="text-[16px] font-bold text-slate-900">
                {bi('增量水位线同步状态', 'Incremental Watermark Sync')}
              </h2>
            </div>
            <span className="text-[12px] text-slate-500">{bi('中台增量调度实时游标', 'Live Hub Scheduler Cursors')}</span>
          </div>
          {overviewError && !overview ? (
            <ServiceStateBanner error={overviewError} onRetry={onRefreshAll} retrying={refreshing} compact />
          ) : (
            <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-3 text-[13px] min-w-0">
              {Object.entries(overview?.incremental_watermarks || {}).map(([key, val]) => {
                const parsed = parseWatermarkDisplay(val, locale)
                const labelText = formatWatermarkLabel(key, locale)
                return (
                  <div
                    key={key}
                    className="flex flex-col justify-between gap-2 rounded-xl bg-slate-50/80 border border-slate-200/80 px-3.5 py-3 min-w-0"
                  >
                    <span className="font-semibold text-slate-800 truncate" title={`${labelText} (${key})`}>
                      {labelText}
                    </span>
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono text-[12px] font-medium text-slate-700 tabular-nums truncate">
                        {parsed.summary}
                      </span>
                      {val && (
                        <button
                          type="button"
                          onClick={() =>
                            parsed.isLongRaw
                              ? setWatermarkDetail({ key: labelText, raw: val })
                              : void handleCopy(val, bi(`水位线「${labelText}」`, `Watermark "${labelText}"`))
                          }
                          className="rounded-md border border-slate-200 bg-white px-2 py-0.5 text-[12px] font-medium text-[#0369A1] hover:border-[#0D9488] shrink-0 cursor-pointer"
                        >
                          {parsed.isLongRaw ? bi('详情', 'Details') : bi('复制', 'Copy')}
                        </button>
                      )}
                    </div>
                  </div>
                )
              })}
              {Object.keys(overview?.incremental_watermarks || {}).length === 0 && (
                <p className="text-slate-600 col-span-full">
                  {bi(
                    '尚未记录水位线，可点击顶栏「增量同步」执行首轮同步。',
                    'No watermarks recorded yet. Click "Incremental Sync" in the header to run the initial sync.',
                  )}
                </p>
              )}
            </div>
          )}
        </section>
      )}

      {/* 浮动窗口：水位线原值详情 */}
      <WatermarkModal state={state} />

      {/* 浮动窗口 1：全部 Agent 调用画像与凭证治理 */}
      <AgentCatalogSection state={state} />

      {/* 浮动窗口 2：全量自动清洗记录流（真后端分页） */}
      <CleaningFeedModal state={state} />

      {/* 右侧 vaul 抽屉：双层渐进式 Agent 对话与执行链路透视 */}
      <InteractionTraceDrawer state={state} />

      {/* 新增 Agent 应用浮窗（复用统一 Focus Trap 浮动窗口） */}
      <AppCredentialsModal state={state} />
    </div>
  )
}
