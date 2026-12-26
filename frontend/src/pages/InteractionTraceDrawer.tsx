import { Bot, ChevronDown, ChevronUp, Code2, Copy, Search, ShieldAlert, ShieldCheck, Sparkles, X } from 'lucide-react'
import { Drawer } from 'vaul'
import { bi as biStatic, getLocale, useI18n, type Locale } from '../../../shared/i18n'
import {
  localizeAgentName,
  localizeClinicalText,
  localizeGuardrailFlag,
  localizePersonName,
  localizeToolLabel,
  localizeTransportLabel,
} from '../../../shared/i18nData'
import { Pagination } from '../components/Pagination'
import { ServiceStateBanner, StatusBadge } from '../components/StatusBadge'
import { cn, formatDateTime, formatShortId } from '../lib/utils'
import type { AgentInteractionStep } from '../types/api'
import type { useWorkbenchPage } from './useWorkbenchPage'

function formatNativeDuration(us?: number | null, invoked?: boolean | null, locale: Locale = getLocale()): string {
  if (invoked === false) return biStatic('未调用', 'Not Invoked', locale)
  if (us == null) return biStatic('未采集', 'N/A', locale)
  return us < 1000 ? `${us} μs` : `${(us / 1000).toFixed(2)} ms`
}

function engineLabel(engine?: string | null, locale: Locale = getLocale()): string {
  if (engine === 'rust_core' || engine === 'rust') return 'Rust'
  if (engine === 'python_fallback' || engine === 'python') return 'Python'
  return engine === 'not_invoked' ? biStatic('未调用', 'Not Invoked', locale) : biStatic('未采集', 'N/A', locale)
}

function formatPatientLabel(raw: string, locale: Locale): string {
  if (locale !== 'en') return raw
  const trimmed = raw.trim()
  if (!trimmed) return 'Unlinked Patient'
  if (/未关联|无患者/.test(trimmed)) return 'Unlinked Patient'
  if (/^[\u4e00-\u9fff]\*+[\u4e00-\u9fff]?$/.test(trimmed) || /^[\u4e00-\u9fff]{2,4}$/.test(trimmed)) {
    return localizePersonName(trimmed, 'en')
  }
  return localizeClinicalText(trimmed, 'en')
}

function formatIoLabel(label: string, locale: Locale): string {
  if (locale !== 'en') return label
  const map: Record<string, string> = {
    患者提问: 'Patient Inquiry',
    医生提问: 'Doctor Inquiry',
    用户提问: 'User Inquiry',
    拍片医嘱: 'Imaging Order',
    医嘱指令: 'Clinical Order',
    清洗输入: 'Cleaning Input',
    原始临床文本: 'Raw Clinical Input',
    'AI 回复': 'AI Reply',
    脱敏回复: 'De-Identified Reply',
    护栏拦截回复: 'Guardrail-Blocked Reply',
    影像生成结果: 'Imaging Result',
    清洗结论: 'Cleaning Outcome',
    智能体回复: 'Agent Reply',
  }
  const trimmed = label.trim()
  return map[trimmed] || localizeClinicalText(trimmed, 'en')
}

function localizeJsonForDisplay(value: unknown, isEn: boolean): unknown {
  if (!isEn) return value
  if (typeof value === 'string') {
    return /[\u4e00-\u9fff]/.test(value) ? localizeClinicalText(value, 'en') : value
  }
  if (Array.isArray(value)) {
    return value.map((item) => localizeJsonForDisplay(item, isEn))
  }
  if (value && typeof value === 'object') {
    const out: Record<string, unknown> = {}
    for (const [k, v] of Object.entries(value as Record<string, unknown>)) {
      out[k] = localizeJsonForDisplay(v, isEn)
    }
    return out
  }
  return value
}

function StepLatencyWaterfall({ step }: { step: AgentInteractionStep }) {
  const { locale, bi } = useI18n()
  const business = step.native_business_us
  const db = step.db_duration_ms
  const llm = step.llm_duration_ms
  const total = step.latency_ms
  const metric = ['search_grounded_medical_sop', 'query_verified_pricing_and_inventory'].includes(step.tool_name)
    ? bi('词典查询', 'Dict Lookup')
    : ['verify_agent_response', 'create_emr_draft', 'create_followup_draft'].includes(step.tool_name)
      ? bi('禁忌检查', 'Contra Check')
      : bi('业务计算', 'Core Compute')
  const engine = step.native_business_engine ? `${engineLabel(step.native_business_engine, locale)} · ` : ''
  const parts = [
    {
      label: `${engine}${metric} ${formatNativeDuration(business, step.native_business_invoked, locale)}`,
      ms: business == null ? null : business / 1000,
      color: 'bg-[#0D9488]',
    },
    {
      label: `${bi('数据库', 'DB')} ${db == null ? bi('未采集', 'N/A') : `${db} ms`}`,
      ms: db,
      color: 'bg-[#0284C7]',
    },
    {
      label: `${bi('模型', 'LLM')} ${llm == null ? bi('未采集', 'N/A') : `${llm.toLocaleString()} ms`}`,
      ms: llm,
      color: 'bg-slate-600',
    },
  ]
  // 调用结束后单独计量审计脱敏。分项有重叠或计时精度不足时，仅显示读数。
  const measured = parts.reduce((sum, part) => sum + (part.ms ?? 0), 0)
  return (
    <div className="pl-7 space-y-1.5" aria-label={bi('调用分项耗时', 'Step latency breakdown')}>
      {measured > 0 && measured <= total && (
        <div
          className="flex h-2 w-full overflow-hidden rounded-full bg-slate-100"
          title={bi('灰色为未分项计时的部分', 'Gray represents unattributed overhead')}
        >
          {parts.map(
            (part) =>
              part.ms != null &&
              part.ms > 0 && (
                <div key={part.label} style={{ width: `${(part.ms / total) * 100}%` }} className={part.color} title={part.label} />
              ),
          )}
        </div>
      )}
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] font-mono text-slate-600 tabular-nums">
        {parts.map((part) => (
          <span key={part.label} className="inline-flex items-center gap-1">
            <span className={`h-2 w-2 rounded-full ${part.color}`} />
            {part.label}
          </span>
        ))}
        <span>
          {bi('审计脱敏', 'Audit Scrub')} {formatNativeDuration(step.native_audit_scrub_us, step.native_audit_scrub_invoked, locale)}
          {bi('（另计）', ' (separate)')}
        </span>
      </div>
    </div>
  )
}

export function InteractionTraceDrawer({ state }: { state: ReturnType<typeof useWorkbenchPage> }) {
  const { locale, isEn, bi } = useI18n()
  const {
    handleCopy, selectedAgentKey, interactionKeyword, guardrailOnly, traceDrawerOpen,
    interactionPage, interactionPageSize, interactionTotal, interactionTotalPages, interactionCountsByAgent,
    interactions, expandedInteractionId, showRawStepKey, loadingTraces, traceError,
    setSelectedAgentKey, setInteractionKeyword, setGuardrailOnly, setTraceDrawerOpen, setInteractionPage,
    setInteractionPageSize, setExpandedInteractionId, setShowRawStepKey, setTraceReloadKey, onClearTraceFilter,
  } = state

  const agentTabs = [
    { key: 'ALL', label: bi('全部智能体', 'All Agents') },
    { key: 'CLINIC_CS_AGENT', label: localizeAgentName('CLINIC_CS_AGENT', '诊所 AI 智能客服', locale) },
    { key: 'IMAGING_AI_AGENT', label: localizeAgentName('IMAGING_AI_AGENT', '影像 AI 拍片 Agent', locale) },
    { key: 'AUTO_CLEANING_AGENT', label: localizeAgentName('AUTO_CLEANING_AGENT', '中台自动清洗 Agent', locale) },
  ]

  return (
    <Drawer.Root
      open={traceDrawerOpen}
      onOpenChange={(open) => {
        setTraceDrawerOpen(open)
        if (!open && onClearTraceFilter) onClearTraceFilter()
      }}
      direction="right"
    >
      <Drawer.Portal>
        <Drawer.Overlay className="fixed inset-0 z-50 bg-slate-900/30 backdrop-blur-[2px]" />
        <Drawer.Content className="fixed right-0 top-0 bottom-0 z-50 w-full max-w-[760px] bg-white shadow-2xl border-l border-slate-200 flex flex-col focus:outline-none">
          <div className="flex items-center justify-between border-b border-slate-200 px-6 py-4">
            <div className="min-w-0">
              <Drawer.Title className="text-[17px] font-bold text-slate-900 truncate flex items-center gap-2">
                <Sparkles className="h-4.5 w-4.5 text-[#0D9488] shrink-0" />
                <span>{bi('Agent 对话回复与 MCP 链路透视', 'Agent Conversations & MCP Trace Inspector')}</span>
              </Drawer.Title>
              <Drawer.Description className="text-[13px] text-slate-600 mt-0.5">
                {bi(
                  '展开查看调用树、分项耗时和根据脱敏审计快照重建的 JSON-RPC。',
                  'Expand to inspect call trees, latency breakdown, and JSON-RPC reconstructed from de-identified audit snapshots.',
                )}
              </Drawer.Description>
            </div>
            <button
              type="button"
              onClick={() => setTraceDrawerOpen(false)}
              className="rounded-lg p-2 text-slate-500 hover:bg-slate-100 hover:text-slate-900 cursor-pointer shrink-0"
              aria-label={bi('关闭对话透视抽屉', 'Close trace inspector drawer')}
            >
              <X className="h-5 w-5" />
            </button>
          </div>

          {/* 顶部智能体切换标签与搜索过滤 */}
          <div className="border-b border-slate-200 px-6 py-3 bg-slate-50/80 space-y-2.5">
            <div className="flex flex-wrap items-center gap-1.5">
              {agentTabs.map((tab) => {
                const active = selectedAgentKey === tab.key
                const cnt = tab.key === 'ALL' ? undefined : interactionCountsByAgent[tab.key]
                return (
                  <button
                    key={tab.key}
                    type="button"
                    onClick={() => {
                      setSelectedAgentKey(tab.key)
                      setInteractionPage(1)
                    }}
                    className={cn(
                      'rounded-full px-3 py-1 text-[12px] font-semibold border transition-colors cursor-pointer',
                      active
                        ? 'bg-[#0D9488] text-white border-[#0D9488]'
                        : 'bg-white text-slate-700 border-slate-200 hover:border-slate-300',
                    )}
                  >
                    {tab.label}
                    {cnt != null ? ` (${cnt})` : ''}
                  </button>
                )
              })}

              <button
                type="button"
                onClick={() => {
                  setGuardrailOnly((prev) => !prev)
                  setInteractionPage(1)
                }}
                className={cn(
                  'ml-auto inline-flex items-center gap-1 rounded-full px-3 py-1 text-[12px] font-semibold border transition-colors cursor-pointer',
                  guardrailOnly
                    ? 'bg-rose-600 text-white border-rose-600'
                    : 'bg-white text-rose-700 border-rose-200 hover:bg-rose-50',
                )}
              >
                <ShieldAlert className="h-3.5 w-3.5" />
                <span>{bi('仅看护栏拦截', 'Guardrail Blocks Only')}</span>
              </button>
            </div>

            <div className="relative">
              <Search className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-slate-400" />
              <input
                type="text"
                value={interactionKeyword}
                onChange={(e) => {
                  setInteractionKeyword(e.target.value)
                  setInteractionPage(1)
                }}
                placeholder={bi(
                  '搜索提问内容、AI 回复关键词、链路编号或脱敏患者编号…',
                  'Search prompts, AI replies, trace IDs, or de-identified patient codes…',
                )}
                className="w-full rounded-xl border border-slate-300 bg-white pl-9 pr-3 py-2 text-[13px] text-slate-900"
              />
            </div>
          </div>

          {/* 对话交互卡片列表 */}
          <div data-vaul-no-drag className="flex-1 min-h-0 overflow-y-auto overscroll-contain px-3 sm:px-6 py-4 space-y-3.5">
            {traceError ? (
              <ServiceStateBanner
                error={traceError}
                onRetry={() => setTraceReloadKey((k) => k + 1)}
                retrying={loadingTraces}
              />
            ) : loadingTraces ? (
              <p className="text-[14px] text-slate-600 py-10 text-center">
                {bi('正在加载 Agent 对话与 MCP 审计链路…', 'Loading Agent conversations and MCP audit traces…')}
              </p>
            ) : interactions.length === 0 ? (
              <div className="rounded-2xl border border-dashed border-slate-300 bg-slate-50/70 p-8 text-center space-y-1.5">
                <p className="text-[14px] font-semibold text-slate-800">
                  {bi('暂无匹配的交互记录', 'No matching interaction records')}
                </p>
                <p className="text-[13px] text-slate-500">
                  {bi(
                    '可切换其他智能体分类或取消「仅看护栏拦截」筛选。',
                    'Try switching Agent categories or clearing the "Guardrail Blocks Only" filter.',
                  )}
                </p>
              </div>
            ) : (
              interactions.map((item) => {
                const isExpanded = expandedInteractionId === item.interaction_id
                const isBlocked = item.guardrail_status === 'BLOCKED'
                const isWarning = item.guardrail_status === 'WARNING'
                return (
                  <div
                    key={item.interaction_id}
                    className={cn(
                      'rounded-2xl border transition-all overflow-hidden',
                      isBlocked
                        ? 'border-rose-300 bg-rose-50/25'
                        : isExpanded
                          ? 'border-[#0D9488] shadow-sm bg-white'
                          : 'border-slate-200 bg-white hover:border-slate-300',
                    )}
                  >
                    {/* 第一层：默认可见的直观对话卡片 */}
                    <button
                      type="button"
                      onClick={() =>
                        setExpandedInteractionId((cur) => (cur === item.interaction_id ? null : item.interaction_id))
                      }
                      className="w-full text-left p-4 space-y-3 cursor-pointer"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="inline-flex items-center gap-1.5 rounded-full bg-teal-50 border border-teal-200 px-2.5 py-0.5 text-[12px] font-bold text-[#0F766E]">
                            <Bot className="h-3.5 w-3.5" />
                            {localizeAgentName(item.agent_key, item.agent_name_zh, locale)}
                          </span>
                          <span className="rounded-md bg-slate-100 px-2 py-0.5 text-[12px] font-medium text-slate-700">
                            {formatPatientLabel(item.patient_label, locale)}
                          </span>
                          <StatusBadge
                            tone={isBlocked ? 'conflict' : isWarning ? 'pending' : 'verified'}
                            label={
                              isBlocked
                                ? bi('护栏已拦截', 'Blocked')
                                : isWarning
                                  ? bi('临床提醒', 'Clinical Alert')
                                  : bi('安全放行', 'Passed')
                            }
                            compact
                          />
                        </div>
                        <span className="text-[12px] text-slate-500 tabular-nums shrink-0">
                          {formatDateTime(item.created_at, locale)}
                          {item.total_latency_ms > 0 ? ` · ${item.total_latency_ms} ms` : ''}
                        </span>
                      </div>

                      <div className="rounded-xl bg-slate-50 border border-slate-200/80 px-3.5 py-2.5">
                        <div className="text-[11px] font-semibold text-slate-500 mb-1">
                          {formatIoLabel(item.input_label, locale)}
                        </div>
                        <p className="text-[13px] text-slate-800 leading-relaxed whitespace-pre-wrap break-words line-clamp-3">
                          {isEn ? localizeClinicalText(item.input_text, 'en') : item.input_text}
                        </p>
                      </div>

                      <div
                        className={cn(
                          'rounded-xl border px-3.5 py-2.5',
                          isBlocked ? 'bg-rose-50/70 border-rose-200' : 'bg-teal-50/45 border-teal-200/70',
                        )}
                      >
                        <div className="flex items-center justify-between gap-2 mb-1">
                          <span className={cn('text-[11px] font-bold', isBlocked ? 'text-rose-700' : 'text-[#0F766E]')}>
                            {formatIoLabel(item.output_label, locale)}
                          </span>
                          <span className="text-[11px] text-slate-500">
                            {isEn ? localizeClinicalText(item.guardrail_summary, 'en') : item.guardrail_summary}
                          </span>
                        </div>
                        <p
                          className={cn(
                            'text-[14px] text-slate-900 leading-relaxed whitespace-pre-wrap break-words',
                            !isExpanded && 'line-clamp-4',
                          )}
                        >
                          {isEn ? localizeClinicalText(item.output_text, 'en') : item.output_text}
                        </p>
                      </div>

                      <div className="flex flex-wrap items-center justify-between gap-2 pt-0.5">
                        <div className="flex flex-wrap items-center gap-1.5">
                          {item.capability_tags.map((tag) => (
                            <span
                              key={tag}
                              className="rounded-md bg-slate-100 border border-slate-200/80 px-2 py-0.5 text-[11px] font-medium text-slate-700"
                            >
                              {isEn ? localizeClinicalText(tag, 'en') : tag}
                            </span>
                          ))}
                        </div>
                        <span className="inline-flex items-center gap-1 text-[12px] font-semibold text-[#0F766E] shrink-0">
                          <span>
                            {isExpanded
                              ? bi('收起 MCP 调用树', 'Collapse MCP Call Tree')
                              : item.steps.length > 0
                                ? bi(`点击查看 ${item.steps.length} 步 MCP 调用明细`, `Inspect ${item.steps.length} MCP step(s)`)
                                : bi('查看追踪编号', 'View Trace ID')}
                          </span>
                          {isExpanded ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
                        </span>
                      </div>
                    </button>

                    {/* 第二层：调用树、分项耗时及审计重建 */}
                    {isExpanded && (
                      <div className="border-t border-slate-200 bg-slate-50/70 px-4 py-4 space-y-3">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="inline-flex items-center gap-1.5 text-[13px] font-bold text-slate-900">
                            <ShieldCheck className="h-4 w-4 text-[#0D9488]" />
                            <span>
                              {bi(
                                `MCP 底层调用树（共 ${item.steps.length} 个实测节点）`,
                                `MCP Call Tree (${item.steps.length} Measured Span(s))`,
                              )}
                            </span>
                          </div>
                          <button
                            type="button"
                            onClick={() => void handleCopy(item.trace_id, bi('链路编号', 'Trace ID'))}
                            className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2 py-0.5 text-[11px] font-mono text-slate-600 hover:border-[#0D9488] cursor-pointer"
                          >
                            <span>Trace {formatShortId(item.trace_id, 10)}</span>
                            <Copy className="h-3 w-3" />
                          </button>
                        </div>

                        {item.steps.length === 0 ? (
                          <div className="rounded-xl border border-dashed border-slate-300 bg-white p-4 text-[12px] text-slate-500">
                            {bi('暂无可关联的工具调用明细。', 'No linked tool call details available.')}
                          </div>
                        ) : (
                          <ol className="space-y-2.5">
                            {item.steps.map((step) => {
                              const rawKey = `${item.interaction_id}-${step.span_id || step.seq_no}`
                              const rawOpen = Boolean(showRawStepKey[rawKey])
                              const kindBadge = step.primitive_kind || 'Tool'
                              const transportBadge =
                                step.transport || step.transport_label_zh
                                  ? localizeTransportLabel(step.transport, step.transport_label_zh, locale)
                                  : bi('通道未采集', 'Transport N/A')
                              const version = step.negotiated_protocol_version || step.mcp_protocol_version
                              const protoBadge = !version
                                ? bi('协议未采集', 'Protocol N/A')
                                : step.version_source === 'internal_contract'
                                  ? bi(`内部约定 ${version}`, `Internal ${version}`)
                                  : `MCP ${version}`
                              const displayFlags = isEn
                                ? (step.guardrail_flags.length > 0 ? step.guardrail_flags : step.guardrail_flags_zh).map((f) =>
                                    localizeGuardrailFlag(f, 'en'),
                                  )
                                : step.guardrail_flags_zh
                              return (
                                <li
                                  key={rawKey}
                                  className={cn(
                                    'rounded-xl border border-slate-200 bg-white p-3 space-y-2',
                                    step.is_child && 'ml-5 border-l-4 border-l-[#0D9488]/60',
                                  )}
                                >
                                  <div className="flex flex-wrap items-center justify-between gap-2">
                                    <div className="flex flex-wrap items-center gap-1.5 min-w-0">
                                      <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-[#0D9488]/12 text-[11px] font-bold text-[#0F766E]">
                                        {step.seq_no}
                                      </span>
                                      <span
                                        className={cn(
                                          'rounded px-1.5 py-0.5 font-mono text-[10px] font-bold',
                                          kindBadge === 'Resource'
                                            ? 'bg-sky-50 text-sky-700 border border-sky-200'
                                            : kindBadge === 'Prompt'
                                              ? 'bg-violet-50 text-violet-700 border border-violet-200'
                                              : 'bg-teal-50 text-teal-800 border border-teal-200',
                                        )}
                                      >
                                        {kindBadge}
                                      </span>
                                      <span className="rounded bg-slate-100 border border-slate-200 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-slate-700">
                                        {transportBadge}
                                      </span>
                                      <span className="rounded bg-slate-50 border border-slate-200 px-1.5 py-0.5 font-mono text-[10px] text-slate-600">
                                        {protoBadge}
                                      </span>
                                      <span className="text-[13px] font-bold text-slate-900">
                                        {localizeToolLabel(step.tool_name, step.tool_label_zh, locale)}
                                      </span>
                                    </div>
                                    <div className="flex items-center gap-2 shrink-0">
                                      <span className="font-mono text-[11px] font-semibold text-slate-600 tabular-nums">
                                        {step.latency_ms} ms
                                      </span>
                                      <button
                                        type="button"
                                        aria-expanded={rawOpen}
                                        onClick={() =>
                                          setShowRawStepKey((prev) => ({ ...prev, [rawKey]: !prev[rawKey] }))
                                        }
                                        className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-slate-50 px-2 py-0.5 text-[11px] font-medium text-slate-600 hover:border-[#0D9488] hover:text-[#0F766E] cursor-pointer"
                                      >
                                        <Code2 className="h-3 w-3" />
                                        <span>
                                          {rawOpen
                                            ? bi('隐藏 JSON-RPC', 'Hide JSON-RPC')
                                            : bi('查看重建 JSON-RPC', 'Inspect JSON-RPC')}
                                        </span>
                                      </button>
                                    </div>
                                  </div>

                                  {step.resource_uri && (
                                    <div className="pl-7 font-mono text-[11px] text-sky-700 break-all">
                                      URI: {step.resource_uri}
                                    </div>
                                  )}

                                  <p className="text-[13px] text-slate-700 leading-relaxed pl-7">
                                    {isEn ? localizeClinicalText(step.summary_zh, 'en') : step.summary_zh}
                                  </p>

                                  {/* 分项计时 */}
                                  <StepLatencyWaterfall step={step} />

                                  {displayFlags.length > 0 && (
                                    <div className="flex flex-wrap gap-1.5 pl-7">
                                      {displayFlags.map((gz) => (
                                        <span
                                          key={gz}
                                          className="rounded-md bg-rose-50 border border-rose-200 px-2 py-0.5 text-[11px] font-semibold text-rose-700"
                                        >
                                          {gz}
                                        </span>
                                      ))}
                                    </div>
                                  )}

                                  {rawOpen && (
                                    <div className="mt-2 sm:ml-7 space-y-2 break-words">
                                      <div className="flex flex-wrap items-center gap-2 text-[11px] font-mono text-slate-500">
                                        <p className="w-full">
                                          {bi(
                                            '按脱敏审计快照重建 JSON-RPC，ID 取自 span_id 或 trace_id。此视图不代表原始 HTTP 报文。',
                                            'JSON-RPC reconstructed from de-identified audit snapshot (ID from span_id or trace_id). Not raw HTTP wire payload.',
                                          )}
                                        </p>
                                        {step.trace_id && (
                                          <p className="w-full break-all">
                                            {bi('本步调用', 'Step Trace')} {step.trace_id}
                                          </p>
                                        )}
                                        {step.parent_trace_id && (
                                          <p className="w-full break-all">
                                            {bi('关联上级', 'Parent Trace')} {step.parent_trace_id}
                                          </p>
                                        )}
                                        <span>{protoBadge}</span>
                                        <span>·</span>
                                        <span>
                                          {bi('方法：', 'Method: ')}
                                          {step.mcp_method || bi('未采集', 'N/A')}
                                        </span>
                                        <span>·</span>
                                        <span>
                                          {bi('引擎：', 'Engine: ')}
                                          {engineLabel(step.actual_native_engine || step.native_engine, locale)}
                                        </span>
                                      </div>
                                      <pre
                                        tabIndex={0}
                                        aria-label={bi('脱敏重建报文', 'De-identified reconstructed payload')}
                                        className="overflow-auto whitespace-pre-wrap break-all rounded-lg bg-slate-900 p-3 text-[11px] text-slate-100 font-mono leading-relaxed max-h-[240px]"
                                      >
                                        {JSON.stringify(
                                          localizeJsonForDisplay(
                                            {
                                              request: step.jsonrpc_request ?? step.raw_input,
                                              response: step.jsonrpc_response ?? step.raw_output,
                                            },
                                            isEn,
                                          ),
                                          null,
                                          2,
                                        )}
                                      </pre>
                                    </div>
                                  )}
                                </li>
                              )
                            })}
                          </ol>
                        )}
                      </div>
                    )}
                  </div>
                )
              })
            )}
          </div>

          <div className="border-t border-slate-200 bg-slate-50 px-5 py-3">
            <Pagination
              page={interactionPage}
              pageSize={interactionPageSize}
              total={interactionTotal}
              totalPages={interactionTotalPages}
              pageSizeOptions={[10, 15, 30]}
              onPageChange={setInteractionPage}
              onPageSizeChange={(s) => {
                setInteractionPageSize(s)
                setInteractionPage(1)
              }}
              compact
              className="border-0 bg-transparent p-0"
            />
          </div>
        </Drawer.Content>
      </Drawer.Portal>
    </Drawer.Root>
  )
}
