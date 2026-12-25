import { Bot, ChevronDown, ChevronUp, Code2, Copy, Search, ShieldAlert, ShieldCheck, Sparkles, X } from 'lucide-react'
import { Drawer } from 'vaul'
import { Pagination } from '../components/Pagination'
import { ServiceStateBanner, StatusBadge } from '../components/StatusBadge'
import { cn, formatDateTime, formatShortId } from '../lib/utils'
import type { AgentInteractionStep } from '../types/api'
import type { useWorkbenchPage } from './useWorkbenchPage'

function formatNativeDuration(us?: number | null, invoked?: boolean | null): string {
  if (invoked === false) return '未调用'
  if (us == null) return '未采集'
  return us < 1000 ? `${us} μs` : `${(us / 1000).toFixed(2)} ms`
}

function engineLabel(engine?: string | null): string {
  if (engine === 'rust_core' || engine === 'rust') return 'Rust'
  if (engine === 'python_fallback' || engine === 'python') return 'Python'
  return engine === 'not_invoked' ? '未调用' : '未采集'
}

function StepLatencyWaterfall({ step }: { step: AgentInteractionStep }) {
  const business = step.native_business_us
  const db = step.db_duration_ms
  const llm = step.llm_duration_ms
  const total = step.latency_ms
  const metric = ['search_grounded_medical_sop', 'query_verified_pricing_and_inventory'].includes(step.tool_name)
    ? '词典查询'
    : ['verify_agent_response', 'create_emr_draft', 'create_followup_draft'].includes(step.tool_name)
      ? '禁忌检查'
      : '业务计算'
  const engine = step.native_business_engine ? `${engineLabel(step.native_business_engine)} · ` : ''
  const parts = [
    { label: `${engine}${metric} ${formatNativeDuration(business, step.native_business_invoked)}`, ms: business == null ? null : business / 1000, color: 'bg-[#0D9488]' },
    { label: `数据库 ${db == null ? '未采集' : db + ' ms'}`, ms: db, color: 'bg-[#0284C7]' },
    { label: `模型 ${llm == null ? '未采集' : llm.toLocaleString() + ' ms'}`, ms: llm, color: 'bg-slate-600' },
  ]
  // 调用结束后单独计量审计脱敏。分项有重叠或计时精度不足时，仅显示读数。
  const measured = parts.reduce((sum, part) => sum + (part.ms ?? 0), 0)
  return (
    <div className="pl-7 space-y-1.5" aria-label="调用分项耗时">
      {measured > 0 && measured <= total && (
        <div className="flex h-2 w-full overflow-hidden rounded-full bg-slate-100" title="灰色为未分项计时的部分">
          {parts.map(part => part.ms != null && part.ms > 0 && (
            <div key={part.label} style={{ width: `${part.ms / total * 100}%` }} className={part.color} title={part.label} />
          ))}
        </div>
      )}
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] font-mono text-slate-600 tabular-nums">
        {parts.map(part => (
          <span key={part.label} className="inline-flex items-center gap-1">
            <span className={`h-2 w-2 rounded-full ${part.color}`} />
            {part.label}
          </span>
        ))}
        <span>审计脱敏 {formatNativeDuration(step.native_audit_scrub_us, step.native_audit_scrub_invoked)}（另计）</span>
      </div>
    </div>
  )
}

export function InteractionTraceDrawer({ state }: { state: ReturnType<typeof useWorkbenchPage> }) {
  const {
    handleCopy, selectedAgentKey, interactionKeyword, guardrailOnly, traceDrawerOpen,
    interactionPage, interactionPageSize, interactionTotal, interactionTotalPages, interactionCountsByAgent,
    interactions, expandedInteractionId, showRawStepKey, loadingTraces, traceError,
    setSelectedAgentKey, setInteractionKeyword, setGuardrailOnly, setTraceDrawerOpen, setInteractionPage,
    setInteractionPageSize, setExpandedInteractionId, setShowRawStepKey, setTraceReloadKey, onClearTraceFilter,
  } = state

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
                <span>Agent 对话回复与 MCP 链路透视</span>
              </Drawer.Title>
              <Drawer.Description className="text-[13px] text-slate-600 mt-0.5">
                展开查看调用树、分项耗时和根据脱敏审计快照重建的 JSON-RPC。
              </Drawer.Description>
            </div>
            <button
              type="button"
              onClick={() => setTraceDrawerOpen(false)}
              className="rounded-lg p-2 text-slate-500 hover:bg-slate-100 hover:text-slate-900 cursor-pointer shrink-0"
              aria-label="关闭对话透视抽屉"
            >
              <X className="h-5 w-5" />
            </button>
          </div>

          {/* 顶部智能体切换标签与搜索过滤 */}
          <div className="border-b border-slate-200 px-6 py-3 bg-slate-50/80 space-y-2.5">
            <div className="flex flex-wrap items-center gap-1.5">
              {[
                { key: 'ALL', label: '全部智能体' },
                { key: 'CLINIC_CS_AGENT', label: '诊所 AI 智能客服' },
                { key: 'IMAGING_AI_AGENT', label: '影像 AI 拍片 Agent' },
                { key: 'AUTO_CLEANING_AGENT', label: '中台自动清洗 Agent' },
              ].map((tab) => {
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
                <span>仅看护栏拦截</span>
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
                placeholder="搜索提问内容、AI 回复关键词、链路编号或脱敏患者编号…"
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
              <p className="text-[14px] text-slate-600 py-10 text-center">正在加载 Agent 对话与 MCP 审计链路…</p>
            ) : interactions.length === 0 ? (
              <div className="rounded-2xl border border-dashed border-slate-300 bg-slate-50/70 p-8 text-center space-y-1.5">
                <p className="text-[14px] font-semibold text-slate-800">暂无匹配的交互记录</p>
                <p className="text-[13px] text-slate-500">可切换其他智能体分类或取消「仅看护栏拦截」筛选。</p>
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
                    {/* 第一层：默认可见的直观中文对话卡片 */}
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
                            {item.agent_name_zh}
                          </span>
                          <span className="rounded-md bg-slate-100 px-2 py-0.5 text-[12px] font-medium text-slate-700">
                            {item.patient_label}
                          </span>
                          <StatusBadge
                            tone={isBlocked ? 'conflict' : isWarning ? 'pending' : 'verified'}
                            label={isBlocked ? '护栏已拦截' : isWarning ? '临床提醒' : '安全放行'}
                            compact
                          />
                        </div>
                        <span className="text-[12px] text-slate-500 tabular-nums shrink-0">
                          {formatDateTime(item.created_at)}
                          {item.total_latency_ms > 0 ? ` · ${item.total_latency_ms} ms` : ''}
                        </span>
                      </div>

                      <div className="rounded-xl bg-slate-50 border border-slate-200/80 px-3.5 py-2.5">
                        <div className="text-[11px] font-semibold text-slate-500 mb-1">{item.input_label}</div>
                        <p className="text-[13px] text-slate-800 leading-relaxed whitespace-pre-wrap break-words line-clamp-3">
                          {item.input_text}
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
                            {item.output_label}
                          </span>
                          <span className="text-[11px] text-slate-500">{item.guardrail_summary}</span>
                        </div>
                        <p
                          className={cn(
                            'text-[14px] text-slate-900 leading-relaxed whitespace-pre-wrap break-words',
                            !isExpanded && 'line-clamp-4',
                          )}
                        >
                          {item.output_text}
                        </p>
                      </div>

                      <div className="flex flex-wrap items-center justify-between gap-2 pt-0.5">
                        <div className="flex flex-wrap items-center gap-1.5">
                          {item.capability_tags.map((tag) => (
                            <span
                              key={tag}
                              className="rounded-md bg-slate-100 border border-slate-200/80 px-2 py-0.5 text-[11px] font-medium text-slate-700"
                            >
                              {tag}
                            </span>
                          ))}
                        </div>
                        <span className="inline-flex items-center gap-1 text-[12px] font-semibold text-[#0F766E] shrink-0">
                          <span>
                            {isExpanded
                              ? '收起 MCP 调用树'
                              : item.steps.length > 0
                                ? `点击查看 ${item.steps.length} 步 MCP 调用明细`
                                : '查看追踪编号'}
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
                            <span>MCP 底层调用树（共 {item.steps.length} 个实测节点）</span>
                          </div>
                          <button
                            type="button"
                            onClick={() => void handleCopy(item.trace_id, '链路编号')}
                            className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2 py-0.5 text-[11px] font-mono text-slate-600 hover:border-[#0D9488] cursor-pointer"
                          >
                            <span>Trace {formatShortId(item.trace_id, 10)}</span>
                            <Copy className="h-3 w-3" />
                          </button>
                        </div>

                        {item.steps.length === 0 ? (
                          <div className="rounded-xl border border-dashed border-slate-300 bg-white p-4 text-[12px] text-slate-500">
                            暂无可关联的工具调用明细。
                          </div>
                        ) : (
                          <ol className="space-y-2.5">
                            {item.steps.map((step) => {
                              const rawKey = `${item.interaction_id}-${step.span_id || step.seq_no}`
                              const rawOpen = Boolean(showRawStepKey[rawKey])
                              const kindBadge = step.primitive_kind || 'Tool'
                              const transportBadge = step.transport_label_zh || step.transport || '通道未采集'
                              const version = step.negotiated_protocol_version || step.mcp_protocol_version
                              const protoBadge = !version ? '协议未采集' : step.version_source === 'internal_contract' ? `内部约定 ${version}` : `MCP ${version}`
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
                                        {step.tool_label_zh}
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
                                        <span>{rawOpen ? '隐藏 JSON-RPC' : '查看重建 JSON-RPC'}</span>
                                      </button>
                                    </div>
                                  </div>

                                  {step.resource_uri && (
                                    <div className="pl-7 font-mono text-[11px] text-sky-700 break-all">
                                      URI: {step.resource_uri}
                                    </div>
                                  )}

                                  <p className="text-[13px] text-slate-700 leading-relaxed pl-7">
                                    {step.summary_zh}
                                  </p>

                                  {/* 分项计时 */}
                                  <StepLatencyWaterfall step={step} />

                                  {step.guardrail_flags_zh.length > 0 && (
                                    <div className="flex flex-wrap gap-1.5 pl-7">
                                      {step.guardrail_flags_zh.map((gz) => (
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
                                        <p className="w-full">按脱敏审计快照重建 JSON-RPC，ID 取自 span_id 或 trace_id。此视图不代表原始 HTTP 报文。</p>
                                        {step.trace_id && <p className="w-full break-all">本步调用 {step.trace_id}</p>}
                                        {step.parent_trace_id && <p className="w-full break-all">关联上级 {step.parent_trace_id}</p>}
                                        <span>{protoBadge}</span>
                                        <span>·</span>
                                        <span>方法：{step.mcp_method || '未采集'}</span>
                                        <span>·</span>
                                        <span>引擎：{engineLabel(step.actual_native_engine || step.native_engine)}</span>
                                      </div>
                                      <pre tabIndex={0} aria-label="脱敏重建报文" className="overflow-auto whitespace-pre-wrap break-all rounded-lg bg-slate-900 p-3 text-[11px] text-slate-100 font-mono leading-relaxed max-h-[240px]">
                                        {JSON.stringify(
                                          {
                                            request: step.jsonrpc_request ?? step.raw_input,
                                            response: step.jsonrpc_response ?? step.raw_output,
                                          },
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
