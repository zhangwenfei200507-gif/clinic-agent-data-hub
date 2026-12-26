import { ArrowRight, Bot, MessageSquareText } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { toast } from 'sonner'
import { useI18n } from '../../../shared/i18n'
import {
  localizeAgentName,
  localizeAgentRole,
  localizeClinicalText,
  localizeOutcomeLabel,
  localizeToolLabel,
} from '../../../shared/i18nData'
import { StatusBadge, getVerificationBadgeProps } from '../components/StatusBadge'
import { ApiError, api, classifyApiError, isAbortError, type RequestErrorInfo } from '../lib/api'
import { cn, formatShortId, formatTimeAgo } from '../lib/utils'
import type { AgentCallsResponse, AgentInteractionItem, CleaningFeedItem, OperatorRole } from '../types/api'
import { PREVIEW_AGENT_LIMIT, PREVIEW_FEED_LIMIT, formatClinicalCodeLabel, type WorkbenchPageProps } from './WorkbenchFormat'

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
