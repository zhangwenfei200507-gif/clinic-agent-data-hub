import { AlertTriangle, Bot, Cpu, Database, ShieldCheck } from 'lucide-react'
import { useI18n } from '../../../shared/i18n'
import type { AgentCallsResponse, CleaningFeedResponse, MetricsOverview } from '../types/api'

interface LiveNeuralPipelineProps {
  overview: MetricsOverview | null
  agentCalls: AgentCallsResponse | null
  cleaningFeed: CleaningFeedResponse | null
  onJumpCleaning?: () => void
  onJumpKnowledge?: () => void
  onOpenInteractions?: (opts?: { agentKey?: string | null; guardrailOnly?: boolean }) => void
}

export function LiveNeuralPipeline({
  overview,
  agentCalls,
  cleaningFeed,
  onJumpCleaning,
  onJumpKnowledge,
  onOpenInteractions,
}: LiveNeuralPipelineProps) {
  const { bi } = useI18n()
  const mcp = overview?.mcp_control_plane ?? agentCalls?.mcp_control_plane
  const rust = overview?.rust_kernel ?? agentCalls?.rust_kernel

  const csAgent = agentCalls?.agents?.find((a) => a.agent_id === 'CLINIC_CS_AGENT')
  const callsCount = csAgent?.calls_24h ?? overview?.gateway_audit_24h?.total_calls ?? 0

  const mcpProto = mcp?.protocol_version || null
  const mcpProtoBadge = mcpProto ? `MCP ${mcpProto}` : bi('协议未采集', 'Protocol N/A')
  const mcpCalls24h = mcp?.total_calls_24h ?? overview?.gateway_audit_24h?.total_calls ?? 0
  const blockedCount =
    mcp?.blocked_calls_24h ??
    ((agentCalls?.agents || []).reduce((sum, a) => sum + (a.blocked_24h || 0), 0) ||
      overview?.gateway_audit_24h?.guardrail_triggered_calls ||
      0)

  const activeChunks = overview?.knowledge_base?.active_knowledge_chunks ?? 0
  const activeDicts = overview?.knowledge_base?.active_golden_dictionaries ?? 0
  const rustDegraded = Boolean(
    rust && (rust.engine !== 'rust_core' || (rust.fallback_count_24h ?? 0) > 0),
  )
  const rustSub = rust
    ? rustDegraded
      ? bi(`内核降级告警 · 24h 降级 ${rust.fallback_count_24h} 次`, `Kernel Fallback Alert · ${rust.fallback_count_24h} in 24h`)
      : rust.engine === 'rust_core'
        ? bi(
            `Rust 内核${rust.p95_us > 0 ? ` P95 ${Math.round(rust.p95_us)}μs` : ` v${rust.version}`} · 0 降级`,
            `Rust Kernel${rust.p95_us > 0 ? ` P95 ${Math.round(rust.p95_us)}μs` : ` v${rust.version}`} · 0 fallbacks`,
          )
        : bi(`内核状态：${rust.engine || '未采集'}`, `Kernel: ${rust.engine || 'N/A'}`)
    : bi('内核遥测未采集', 'Kernel telemetry pending')

  const totalCleaned = cleaningFeed?.outcome_counts?.total_records ?? cleaningFeed?.total ?? 0
  const isolatedCount =
    (cleaningFeed?.outcome_counts?.CONFLICT_ISOLATED ?? 0) +
    (cleaningFeed?.outcome_counts?.EVIDENCE_ISOLATED ?? 0)
  const cleaningMcp24h = mcp?.cleaning_calls_24h ?? 0
  const cleaningAvgMs = mcp?.cleaning_avg_ms ?? 0
  const cleanerSub =
    cleaningMcp24h > 0
      ? bi(
          `24h MCP 清洗 ${cleaningMcp24h} 次 · 均值 ${cleaningAvgMs} ms`,
          `24h MCP Cleaning: ${cleaningMcp24h} · Avg ${cleaningAvgMs} ms`,
        )
      : isolatedCount > 0
        ? bi(`自动隔离冲突 ${isolatedCount} 条`, `${isolatedCount} conflict(s) auto-isolated`)
        : bi('二维 X 光片自动生成 3D 牙位', 'Auto 2D X-Ray to 3D Dental Twin')

  const nodes = [
    {
      id: 'clinic-agent',
      title: bi('诊所 AI 智能客服', 'Clinic AI Concierge'),
      metric: bi(`累计服务 ${callsCount.toLocaleString()} 次`, `${callsCount.toLocaleString()} Invocations`),
      sub: bi('点击查看客服回复与对话明细', 'Click to inspect replies & traces'),
      icon: Bot,
      accent: 'teal' as const,
      onClick: () => onOpenInteractions?.({ agentKey: 'CLINIC_CS_AGENT', guardrailOnly: false }),
    },
    {
      id: 'guardrail',
      title: bi('安全护栏与网关', 'Guardrail & MCP Gateway'),
      metric: bi(`${mcpProtoBadge} · 24h 调用 ${mcpCalls24h} 次`, `${mcpProtoBadge} · ${mcpCalls24h} Calls (24h)`),
      sub:
        blockedCount > 0
          ? bi(`拦截与警示 ${blockedCount} 次 · 点击透视链路`, `${blockedCount} blocked/flagged · Inspect traces`)
          : bi('拦截 0 次 · 临床禁忌与价格红线实时守护', '0 blocks · Contraindication & price guardrails live'),
      icon: ShieldCheck,
      accent: (blockedCount > 0 ? 'rose' : 'teal') as 'rose' | 'teal',
      onClick: () => onOpenInteractions?.({ agentKey: 'ALL', guardrailOnly: blockedCount > 0 }),
    },
    {
      id: 'memory-rag',
      title: bi('权威知识库与词典', 'Clinical KB & Golden Dict'),
      metric: bi(`${activeChunks} 篇指南 · ${activeDicts} 条词典`, `${activeChunks} Guides · ${activeDicts} Terms`),
      sub: rustSub,
      icon: rustDegraded ? AlertTriangle : Database,
      accent: (rustDegraded ? 'amber' : 'sky') as 'amber' | 'sky',
      onClick: onJumpKnowledge,
    },
    {
      id: 'cleaner',
      title: bi('自动清洗与 3D 引擎', 'Auto-Cleaning & 3D Engine'),
      metric:
        totalCleaned > 0
          ? bi(`已自动处理 ${totalCleaned} 条`, `${totalCleaned} Records Cleaned`)
          : bi('全自动清洗在线', 'Auto-Cleaning Online'),
      sub: cleanerSub,
      icon: Cpu,
      accent: 'emerald' as const,
      onClick: onJumpCleaning,
    },
  ]

  return (
    <section
      aria-label={bi('多智能体实时协同拓扑', 'Multi-Agent Live Orchestration Topology')}
      className="mac-card neural-stage relative overflow-hidden p-4 sm:p-5"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 mb-4">
        <div className="flex flex-wrap items-center gap-2.5">
          <span className="relative flex h-2.5 w-2.5">
            <span
              className={`animate-ping absolute inline-flex h-full w-full rounded-full opacity-75 ${
                rustDegraded ? 'bg-amber-400' : 'bg-teal-400'
              }`}
            />
            <span
              className={`relative inline-flex rounded-full h-2.5 w-2.5 ${
                rustDegraded ? 'bg-amber-500' : 'bg-teal-500'
              }`}
            />
          </span>
          <h2 className="text-[16px] font-bold tracking-tight text-slate-900">
            {bi('多智能体实时协同拓扑', 'Multi-Agent Live Orchestration Topology')}
          </h2>
          <span className="rounded-full border border-teal-200 bg-teal-50 px-2.5 py-0.5 font-mono text-[11px] font-semibold text-[#0F766E]">
            {mcpProtoBadge}
          </span>
          {rust ? (
            <span
              className={`rounded-full border px-2.5 py-0.5 font-mono text-[11px] font-semibold ${
                rustDegraded
                  ? 'border-amber-300 bg-amber-50 text-amber-800'
                  : 'border-emerald-200 bg-emerald-50 text-emerald-800'
              }`}
            >
              {rustDegraded
                ? bi('内核降级告警', 'Kernel Fallback Alert')
                : rust.engine === 'rust_core'
                  ? `Rust v${rust.version} · #${rust.snapshot_version}`
                  : bi(`引擎：${rust.engine || '未采集'}`, `Engine: ${rust.engine || 'N/A'}`)}
            </span>
          ) : (
            <span className="rounded-full border border-slate-200 bg-slate-50 px-2.5 py-0.5 font-mono text-[11px] font-semibold text-slate-600">
              {bi('内核未采集', 'Kernel N/A')}
            </span>
          )}
        </div>
        <span className="text-[12px] text-slate-500">
          {bi('点击任意节点查看真实 MCP 调用树与微秒级耗时', 'Click any node to inspect live MCP call trees & microsecond telemetry')}
        </span>
      </div>

      <div className="relative grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-3.5 xl:gap-6 items-stretch">
        {nodes.map((node, index) => {
          const Icon = node.icon
          return (
            <div key={node.id} className="relative flex items-stretch">
              <button
                type="button"
                onClick={node.onClick}
                className={`neural-node group flex-1 text-left rounded-2xl border bg-white/85 p-3.5 transition-all hover:border-[#0D9488] hover:-translate-y-0.5 cursor-pointer flex items-start gap-3 ${
                  node.accent === 'amber' ? 'border-amber-300' : 'border-slate-200/90'
                }`}
              >
                <div
                  className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border ${
                    node.accent === 'rose'
                      ? 'bg-rose-500/12 border-rose-400/40 text-rose-500'
                      : node.accent === 'amber'
                        ? 'bg-amber-500/15 border-amber-400/50 text-amber-600'
                        : node.accent === 'sky'
                          ? 'bg-sky-500/12 border-sky-400/40 text-sky-500'
                          : 'bg-teal-500/12 border-teal-400/40 text-teal-500'
                  }`}
                >
                  <Icon className="h-5 w-5" />
                </div>
                <div className="min-w-0 flex-1">
                  <div className="text-[14px] font-bold text-slate-900 truncate group-hover:text-[#0D9488] transition-colors">
                    {node.title}
                  </div>
                  <div className="mt-1 text-[13px] font-semibold text-[#0F766E] tabular-nums truncate">
                    {node.metric}
                  </div>
                  <div
                    className={`mt-0.5 text-[12px] truncate ${
                      node.accent === 'amber' ? 'text-amber-700 font-semibold' : 'text-slate-500'
                    }`}
                  >
                    {node.sub}
                  </div>
                </div>
              </button>

              {index < nodes.length - 1 && (
                <div
                  aria-hidden="true"
                  className="hidden xl:flex items-center justify-center absolute -right-6 top-1/2 -translate-y-1/2 w-6 pointer-events-none z-10"
                >
                  <svg width="24" height="16" viewBox="0 0 24 16" fill="none">
                    <line
                      x1="0"
                      y1="8"
                      x2="20"
                      y2="8"
                      stroke="#14B8A6"
                      strokeWidth="2"
                      strokeDasharray="4 3"
                      className="neural-flow-dash"
                    />
                    <path d="M16 4L22 8L16 12" stroke="#2DD4BF" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
                  </svg>
                </div>
              )}
            </div>
          )
        })}
      </div>
    </section>
  )
}
