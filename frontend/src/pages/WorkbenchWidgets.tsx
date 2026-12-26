import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { useI18n, bi as biStatic, getLocale, type Locale } from '../../../shared/i18n'
import type { HourlyCallPoint, AgentCallsResponse, CleaningFeedResponse, MetricsOverview, OperatorRole, AgentInteractionStep } from '../types/api'
import { AlertTriangle, Bot, Cpu, Database, ShieldCheck, Copy, Search, ShieldAlert, KeyRound, Plus, Trash2, ChevronDown, ChevronUp, Code2, Sparkles, X } from 'lucide-react'
import { FloatingModal } from '../components/UiPrimitives'
import type { useWorkbenchPage } from './WorkbenchPage'
import { Pagination } from '../components/UiPrimitives'
import { ServiceStateBanner, StatusBadge } from '../components/UiPrimitives'
import { cn, formatDateTime, formatShortId } from '../lib/utils'
import { getRoleLabel } from '../../../shared/i18nData'
import { localizeClinicalText, localizeAgentName, localizeGuardrailFlag, localizePersonName, localizeToolLabel, localizeTransportLabel } from '../../../shared/i18nData'
import { Drawer } from 'vaul'

// --- Merged from CallsTrendChart.tsx ---
interface CallsTrendChartProps {
  data: HourlyCallPoint[]
}

export default function CallsTrendChart({ data }: CallsTrendChartProps) {
  const { isEn } = useI18n()
  return (
    <div className="h-[220px] w-full min-w-0">
      <ResponsiveContainer width="100%" height="100%">
        <AreaChart data={data} margin={{ top: 8, right: 12, left: -12, bottom: 0 }}>
          <defs>
            <linearGradient id="callsGrad" x1="0" y1="0" x2="0" y2="1">
              <stop offset="5%" stopColor="#0D9488" stopOpacity={0.28} />
              <stop offset="95%" stopColor="#0D9488" stopOpacity={0.02} />
            </linearGradient>
            <linearGradient id="blockedGrad" x1="0" y1="0" x2="0" y2="1">
              <stop offset="5%" stopColor="#DC2626" stopOpacity={0.25} />
              <stop offset="95%" stopColor="#DC2626" stopOpacity={0.02} />
            </linearGradient>
          </defs>
          <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" vertical={false} />
          <XAxis dataKey="hour" tick={{ fill: '#475569', fontSize: 12 }} axisLine={false} tickLine={false} />
          <YAxis allowDecimals={false} tick={{ fill: '#475569', fontSize: 12 }} axisLine={false} tickLine={false} />
          <Tooltip
            contentStyle={{
              backgroundColor: 'rgba(255,255,255,0.96)',
              borderRadius: '12px',
              border: '1px solid #CBD5E1',
              boxShadow: '0 10px 25px -5px rgba(15,23,42,0.12)',
              fontSize: '13px',
              color: '#0F172A',
            }}
            formatter={(val, name) => [
              isEn
                ? `${Array.isArray(val) ? val.join(' / ') : (val ?? 0)} calls`
                : `${Array.isArray(val) ? val.join(' / ') : (val ?? 0)} 次`,
              name === 'total_calls'
                ? isEn
                  ? 'Total Calls'
                  : '总调用'
                : isEn
                  ? 'Guardrail Blocks'
                  : '护栏拦截',
            ]}
            labelFormatter={(label) => (isEn ? `Hour ${label} (CST)` : `时段 ${label}（北京时间）`)}
          />
          <Area type="monotone" dataKey="total_calls" stroke="#0D9488" strokeWidth={2.2} fill="url(#callsGrad)" />
          <Area type="monotone" dataKey="blocked_calls" stroke="#DC2626" strokeWidth={2} fill="url(#blockedGrad)" />
        </AreaChart>
      </ResponsiveContainer>
    </div>
  )
}

// --- Merged from LiveNeuralPipeline.tsx ---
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

// --- Merged from WatermarkModal.tsx ---
export function WatermarkModal({ state }: { state: ReturnType<typeof useWorkbenchPage> }) {
  const { bi } = useI18n()
  const { handleCopy, watermarkDetail, setWatermarkDetail } = state
  return (
    <>
      <FloatingModal
        open={Boolean(watermarkDetail)}
        onClose={() => setWatermarkDetail(null)}
        title={bi(`水位线原值详情 · ${watermarkDetail?.key || ''}`, `Watermark Raw Value · ${watermarkDetail?.key || ''}`)}
        maxWidthClass="max-w-[600px]"
        footer={
          <div className="flex justify-end gap-2">
            {watermarkDetail && (
              <button
                type="button"
                onClick={() => void handleCopy(watermarkDetail.raw, bi('水位线原值', 'Watermark Raw Value'))}
                className="inline-flex items-center gap-1.5 rounded-xl bg-[#0D9488] px-4 py-2 text-[13px] font-semibold text-white hover:bg-[#0F766E] cursor-pointer"
              >
                <Copy className="h-4 w-4" />
                <span>{bi('复制原值', 'Copy Raw Value')}</span>
              </button>
            )}
            <button
              type="button"
              onClick={() => setWatermarkDetail(null)}
              className="rounded-xl border border-slate-300 bg-white px-4 py-2 text-[13px] font-semibold text-slate-700 cursor-pointer"
            >
              {bi('关闭', 'Close')}
            </button>
          </div>
        }
      >
        <pre className="overflow-x-auto rounded-xl bg-slate-900 p-4 text-[12px] text-slate-100 font-mono whitespace-pre-wrap break-all leading-relaxed">
          {watermarkDetail?.raw}
        </pre>
      </FloatingModal>
    </>
  )
}

// --- Merged from CleaningFeedModal.tsx ---
export function CleaningFeedModal({ state }: { state: ReturnType<typeof useWorkbenchPage> }) {
  const { bi } = useI18n()
  const {
    renderFeedRow, feedModalOpen, feedStatusFilter, feedKeyword, feedPage,
    feedPageSize, feedModalItems, feedModalTotal, feedModalTotalPages, loadingFeedModal,
    feedModalError, setFeedModalOpen, setFeedStatusFilter, setFeedKeyword, setFeedPage,
    setFeedPageSize, setFeedModalReloadKey,
  } = state

  const statusTabs = [
    { key: 'ALL', label: bi('全部', 'All') },
    { key: 'VERIFIED', label: bi('自动核验入库', 'Verified') },
    { key: 'PATIENT_REPORTED', label: bi('患者自述归档', 'Patient Reported') },
    { key: 'CONFLICT_ISOLATED', label: bi('冲突自动隔离', 'Conflict Isolated') },
    { key: 'EVIDENCE_ISOLATED', label: bi('证据不足隔离', 'Evidence Isolated') },
    { key: 'DEDUPLICATED', label: bi('自动去重', 'Deduplicated') },
    { key: 'IGNORED', label: bi('自动过滤', 'Filtered') },
    { key: 'SUPERSEDED', label: bi('历史替代', 'Superseded') },
  ]

  return (
    <>
      <FloatingModal
        open={feedModalOpen}
        onClose={() => setFeedModalOpen(false)}
        title={bi(`全量 Agent 自动清洗记录（共 ${feedModalTotal} 条）`, `All Autonomous Cleaning Records (${feedModalTotal} Total)`)}
        subtitle={bi(
          '支持按 Agent 自动处理结果筛选、按牙位/患者UUID/原文关键词搜索与真实后端分页浏览',
          'Filter by autonomous outcome, search by tooth, patient UUID, or excerpt with server-side pagination',
        )}
        toolbar={
          <div className="flex flex-wrap items-center justify-between gap-2.5">
            <div className="relative flex-1 min-w-[200px]">
              <Search className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-slate-500" />
              <input
                type="text"
                value={feedKeyword}
                onChange={(e) => {
                  setFeedKeyword(e.target.value)
                  setFeedPage(1)
                }}
                placeholder={bi('搜索牙位、标准编码、原文摘要或患者 UUID…', 'Search tooth, standard code, excerpt, or patient UUID…')}
                className="w-full rounded-xl border border-slate-300 bg-white pl-9 pr-3 py-2 text-[14px] text-slate-900"
              />
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
              {statusTabs.map((st) => (
                <button
                  key={st.key}
                  type="button"
                  onClick={() => {
                    setFeedStatusFilter(st.key)
                    setFeedPage(1)
                  }}
                  className={cn(
                    'rounded-full px-3 py-1 text-[13px] font-medium border cursor-pointer',
                    feedStatusFilter === st.key
                      ? 'bg-[#0D9488] text-white border-[#0D9488]'
                      : 'bg-white text-slate-700 border-slate-200',
                  )}
                >
                  {st.label}
                </button>
              ))}
            </div>
          </div>
        }
        footer={
          <Pagination
            page={feedPage}
            pageSize={feedPageSize}
            total={feedModalTotal}
            totalPages={feedModalTotalPages}
            pageSizeOptions={[10, 15, 30, 50]}
            onPageChange={setFeedPage}
            onPageSizeChange={(s) => {
              setFeedPageSize(s)
              setFeedPage(1)
            }}
            className="border-0 bg-transparent p-0"
          />
        }
      >
        {feedModalError ? (
          <ServiceStateBanner
            error={feedModalError}
            onRetry={() => setFeedModalReloadKey((k) => k + 1)}
            retrying={loadingFeedModal}
          />
        ) : loadingFeedModal ? (
          <p className="py-10 text-center text-[14px] text-slate-600">
            {bi(`正在加载第 ${feedPage} 页清洗变更记录…`, `Loading page ${feedPage} of cleaning records…`)}
          </p>
        ) : feedModalItems.length === 0 ? (
          <p className="py-10 text-center text-[14px] text-slate-600">
            {bi('未匹配到符合条件的清洗记录', 'No matching cleaning records found')}
          </p>
        ) : (
          <div className="space-y-2.5">{feedModalItems.map((item) => renderFeedRow(item, true))}</div>
        )}
      </FloatingModal>
    </>
  )
}

// --- Merged from AppCredentialsModal.tsx ---
export function AppCredentialsModal({ state }: { state: ReturnType<typeof useWorkbenchPage> }) {
  const { locale, bi } = useI18n()
  const {
    handleCopy, handleCreateApp, toggleRole, createOpen, newAppId,
    newAppName, newAppRpm, newAppRoles, creatingApp, secretModal,
    setCreateOpen, setNewAppId, setNewAppName, setNewAppRpm, setSecretModal,
  } = state

  return (
    <>
      <FloatingModal
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        title={bi('接入新的 Agent 应用', 'Register New Agent Application')}
        subtitle={bi(
          '注册外部客服或医生端应用并签发带 Redis 限流的专属 API Key',
          'Register an external concierge or clinician app and issue a Redis rate-limited API Key',
        )}
        maxWidthClass="max-w-[500px]"
      >
        <form onSubmit={handleCreateApp} className="space-y-4">
          <label className="block">
            <span className="text-[14px] font-medium text-slate-800">
              {bi('应用唯一标识 (app_id)', 'Application ID (app_id)')}
            </span>
            <input
              type="text"
              required
              placeholder={bi('如 DENTAL_CS_AGENT_01', 'e.g., DENTAL_CS_AGENT_01')}
              value={newAppId}
              onChange={(e) => setNewAppId(e.target.value)}
              className="mt-1.5 w-full rounded-xl border border-slate-300 px-3.5 py-2.5 text-[14px] font-mono text-slate-900"
            />
          </label>

          <label className="block">
            <span className="text-[14px] font-medium text-slate-800">{bi('应用名称', 'Application Name')}</span>
            <input
              type="text"
              required
              placeholder={bi('如 口腔平台患者客服 Agent', 'e.g., Dental Patient Concierge Agent')}
              value={newAppName}
              onChange={(e) => setNewAppName(e.target.value)}
              className="mt-1.5 w-full rounded-xl border border-slate-300 px-3.5 py-2.5 text-[14px] text-slate-900"
            />
          </label>

          <div>
            <span className="text-[14px] font-medium text-slate-800">
              {bi('允许使用的最小权限角色（防提权锁定）', 'Allowed Least-Privilege Roles (Privilege Lock)')}
            </span>
            <div className="mt-2 flex flex-wrap gap-2">
              {(['FRONT_DESK', 'CONSULTANT', 'NURSE', 'DOCTOR', 'ADMIN'] as OperatorRole[]).map((role) => {
                const selected = newAppRoles.includes(role)
                return (
                  <button
                    key={role}
                    type="button"
                    onClick={() => toggleRole(role)}
                    className={cn(
                      'rounded-xl border px-3 py-1.5 text-[13px] font-semibold cursor-pointer transition-colors',
                      selected
                        ? 'border-[#0D9488] bg-[#0D9488]/10 text-[#0F766E]'
                        : 'border-slate-300 bg-white text-slate-700 hover:bg-slate-50',
                    )}
                  >
                    {getRoleLabel(role, locale)}
                  </button>
                )
              })}
            </div>
          </div>

          <label className="block">
            <span className="text-[14px] font-medium text-slate-800">
              {bi('Redis 每分钟限流配额（次/分钟）', 'Redis Rate Limit Quota (req/min)')}
            </span>
            <input
              type="number"
              min={1}
              max={10000}
              value={newAppRpm}
              onChange={(e) => setNewAppRpm(Number(e.target.value))}
              className="mt-1.5 w-full rounded-xl border border-slate-300 px-3.5 py-2.5 text-[14px] font-mono tabular-nums text-slate-900"
            />
          </label>

          <div className="flex justify-end gap-2.5 pt-2">
            <button
              type="button"
              onClick={() => setCreateOpen(false)}
              className="rounded-xl border border-slate-300 px-4 py-2 text-[14px] font-semibold text-slate-700 hover:bg-slate-50 cursor-pointer"
            >
              {bi('取消', 'Cancel')}
            </button>
            <button
              type="submit"
              disabled={creatingApp}
              className="rounded-xl bg-[#0D9488] px-4 py-2 text-[14px] font-semibold text-white hover:bg-[#0F766E] disabled:opacity-50 cursor-pointer"
            >
              {creatingApp ? bi('签发中…', 'Issuing…') : bi('创建并签发 API Key', 'Create & Issue API Key')}
            </button>
          </div>
        </form>
      </FloatingModal>

      {/* 一次性密钥/JWT 展示框（复用 Focus Trap） */}
      <FloatingModal
        open={Boolean(secretModal)}
        onClose={() => setSecretModal(null)}
        title={secretModal?.title || ''}
        subtitle={secretModal?.subtitle}
        maxWidthClass="max-w-[540px]"
        footer={
          <div className="flex justify-end gap-2">
            {secretModal && (
              <button
                type="button"
                onClick={() => void handleCopy(secretModal.secret, bi('凭证', 'Credential'))}
                className="inline-flex items-center gap-1.5 rounded-xl bg-[#0D9488] px-4 py-2 text-[14px] font-semibold text-white hover:bg-[#0F766E] cursor-pointer"
              >
                <Copy className="h-4 w-4" />
                <span>{bi('一键复制', 'Copy Secret')}</span>
              </button>
            )}
            <button
              type="button"
              onClick={() => setSecretModal(null)}
              className="rounded-xl border border-slate-300 bg-white px-4 py-2 text-[14px] font-semibold text-slate-700 hover:bg-slate-50 cursor-pointer"
            >
              {bi('我已保存', 'I Have Saved It')}
            </button>
          </div>
        }
      >
        <div className="flex items-start gap-2.5 mb-3 text-[13px] text-[#B45309] bg-[#FFFBEB] border border-[#F59E0B] rounded-xl p-3">
          <ShieldAlert className="h-4.5 w-4.5 shrink-0 mt-0.5" />
          <span>
            {bi(
              '请妥善保管该凭证，关闭窗口后明文将不再显示。',
              'Store this credential securely. Plaintext will not be displayed again after closing.',
            )}
          </span>
        </div>
        <div className="rounded-xl bg-slate-900 p-4 font-mono text-[13px] text-emerald-300 break-all select-all">
          {secretModal?.secret}
        </div>
      </FloatingModal>
    </>
  )
}

// --- Merged from OverviewKpiGrid.tsx ---
export function OverviewKpiGrid({ state }: { state: ReturnType<typeof useWorkbenchPage> }) {
  const { bi } = useI18n()
  const {
    allAgents, hasValidOverview, calls24h, blocked24h, p95Ms,
    avgMs, autoSummary, kb, openInteractionsDrawer, overviewError,
    cleaningFeedError, onNavigate,
  } = state

  return (
    <>
      <section aria-label={bi('核心运行指标', 'Key operational metrics')} className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4 min-w-0">
        <button
          type="button"
          onClick={() => openInteractionsDrawer({ agentKey: 'ALL' })}
          className="mac-card p-5 text-left hover:border-[#0D9488]/60 transition-colors cursor-pointer min-w-0"
        >
          <div className="flex items-center justify-between gap-2">
            <span className="text-[14px] font-semibold text-slate-700">{bi('AI 智能体总调用', 'AI Agent Total Calls')}</span>
            {hasValidOverview ? (
              <StatusBadge
                tone={(blocked24h || 0) > 0 ? 'pending' : 'info'}
                label={(blocked24h || 0) > 0 ? bi(`护栏拦截 ${blocked24h}`, `${blocked24h} Blocked`) : bi('运行平稳', 'Healthy')}
                compact
              />
            ) : (
              <StatusBadge
                tone={overviewError ? 'conflict' : 'neutral'}
                label={overviewError ? bi('数据异常', 'Data Error') : bi('加载中', 'Loading')}
                compact
              />
            )}
          </div>
          <div className="mt-3 flex items-baseline gap-2">
            <span className="text-[30px] font-bold tracking-tight text-slate-900 tabular-nums">
              {hasValidOverview ? allAgents.reduce((s, a) => s + a.calls_24h, 0) || calls24h || 0 : '—'}
            </span>
            <span className="text-[14px] font-medium text-slate-600">{bi('次协同任务', 'tasks')}</span>
          </div>
          <p className="mt-2 text-[13px] text-slate-600 tabular-nums">
            {hasValidOverview
              ? bi(
                  `覆盖 ${allAgents.length} 个在线 AI Agent · 点击查看对话回复`,
                  `${allAgents.length} active AI Agent(s) · Click to inspect traces`,
                )
              : bi('正在获取运行统计', 'Fetching runtime metrics')}
          </p>
        </button>

        <div className="mac-card p-5 min-w-0">
          <div className="flex items-center justify-between gap-2">
            <span className="text-[14px] font-semibold text-slate-700">{bi('网关响应延迟', 'Gateway Latency')}</span>
            {hasValidOverview && !overviewError ? (
              <StatusBadge
                tone={(p95Ms || 0) > 200 ? 'pending' : 'verified'}
                label={(p95Ms || 0) > 200 ? bi('高于 200ms', 'Above 200ms') : bi('极速达标', 'SLA Met')}
                compact
              />
            ) : (
              <StatusBadge
                tone={overviewError ? 'conflict' : 'neutral'}
                label={overviewError ? bi('状态未知', 'Unknown') : bi('加载中', 'Loading')}
                compact
              />
            )}
          </div>
          <div className="mt-3 flex items-baseline gap-2">
            <span className="text-[30px] font-bold tracking-tight text-slate-900 tabular-nums">
              {hasValidOverview && p95Ms != null ? Math.round(p95Ms) : '—'}
            </span>
            <span className="text-[14px] font-medium text-slate-600">{bi('毫秒 (P95)', 'ms (P95)')}</span>
          </div>
          <p className="mt-2 text-[13px] text-slate-600 tabular-nums">
            {hasValidOverview && avgMs != null
              ? bi(`平均响应 ${avgMs.toFixed(1)} 毫秒`, `Avg latency ${avgMs.toFixed(1)} ms`)
              : bi('尚未取得延迟指标', 'Latency metrics unavailable')}
          </p>
        </div>

        <button
          type="button"
          onClick={() => onNavigate('review', 'conflicts')}
          className="mac-card p-5 text-left hover:border-[#0D9488]/60 transition-colors cursor-pointer min-w-0"
        >
          <div className="flex items-center justify-between gap-2">
            <span className="text-[14px] font-semibold text-slate-700">{bi('全自动清洗闭环率', 'Autonomous Cleaning Rate')}</span>
            <StatusBadge
              tone={cleaningFeedError ? 'conflict' : 'verified'}
              label={cleaningFeedError ? bi('数据异常', 'Data Error') : bi('零人工审核', 'Zero Manual Review')}
              compact
            />
          </div>
          <div className="mt-3 flex items-baseline gap-2">
            <span className="text-[30px] font-bold tracking-tight text-slate-900 tabular-nums">
              {autoSummary ? `${autoSummary.auto_closed_ratio_pct}%` : '—'}
            </span>
            <span className="text-[14px] font-medium text-slate-600">{bi('自动入库', 'auto-archived')}</span>
          </div>
          <p className="mt-2 text-[13px] text-slate-600 tabular-nums">
            {autoSummary
              ? bi(
                  `已自动闭环 ${autoSummary.auto_closed_events} / ${autoSummary.total_events} 条临床事件`,
                  `Auto-closed ${autoSummary.auto_closed_events} / ${autoSummary.total_events} clinical events`,
                )
              : bi('尚未取得清洗统计', 'Cleaning stats unavailable')}
          </p>
        </button>

        <button
          type="button"
          onClick={() => onNavigate('knowledge', 'search')}
          className="mac-card p-5 text-left hover:border-[#0D9488]/60 transition-colors cursor-pointer min-w-0"
        >
          <div className="flex items-center justify-between gap-2">
            <span className="text-[14px] font-semibold text-slate-700">{bi('权威知识库与词典', 'Clinical KB & Dictionaries')}</span>
            {kb && !overviewError ? (
              <StatusBadge
                tone={kb.semantic_coverage_pct >= 99.9 ? 'verified' : 'pending'}
                label={bi('全中文已索引', 'Fully Indexed')}
                compact
              />
            ) : (
              <StatusBadge
                tone={overviewError ? 'conflict' : 'neutral'}
                label={overviewError ? bi('数据异常', 'Data Error') : bi('加载中', 'Loading')}
                compact
              />
            )}
          </div>
          <div className="mt-3 flex items-baseline gap-2">
            <span className="text-[30px] font-bold tracking-tight text-slate-900 tabular-nums">
              {kb ? kb.active_knowledge_chunks : '—'}
            </span>
            <span className="text-[14px] font-medium text-slate-600">{bi('篇现行权威指南', 'active guidelines')}</span>
          </div>
          <p className="mt-2 text-[13px] text-slate-600 tabular-nums">
            {kb
              ? bi(
                  `配套 ${kb.active_golden_dictionaries} 条黄金医学词典`,
                  `Backed by ${kb.active_golden_dictionaries} golden medical terms`,
                )
              : bi('尚未取得知识库统计', 'Knowledge stats unavailable')}
          </p>
        </button>
      </section>
    </>
  )
}

// --- Merged from AgentCatalogSection.tsx ---
export function AgentCatalogSection({ state }: { state: ReturnType<typeof useWorkbenchPage> }) {
  const { locale, bi } = useI18n()
  const {
    allAgents, filteredAgents, agentTotalPages, pagedAgents, handleIssueJwt,
    handleRevokeApp, renderAgentRow, agentsModalOpen, agentSearch, agentRoleFilter,
    agentPage, agentPageSize, setAgentsModalOpen, setAgentSearch, setAgentRoleFilter,
    setAgentPage, setAgentPageSize, setCreateOpen, session, agentCalls,
    apps, appsError, onRefreshAll,
  } = state

  return (
    <>
      <FloatingModal
        open={agentsModalOpen}
        onClose={() => setAgentsModalOpen(false)}
        title={bi(
          `全部接入 Agent 调用画像与凭证管理（共 ${allAgents.length} 个活跃 Agent）`,
          `All Connected Agents & Credential Governance (${allAgents.length} Active)`,
        )}
        subtitle={
          agentCalls?.hidden_test_agents
            ? bi(
                `已自动过滤 ${agentCalls.hidden_test_agents} 个自动化测试脚本临时调用；支持按 agent_id 搜索、角色筛选与分页浏览`,
                `Filtered ${agentCalls.hidden_test_agents} automated test script call(s). Search by agent_id, filter by role, and paginate.`,
              )
            : bi(
                '支持按 agent_id 搜索、按角色筛选及分页浏览；管理员可直接签发 JWT 或吊销已注册应用凭证',
                'Search by agent_id, filter by role, and paginate. Admins can issue JWTs or revoke registered app credentials.',
              )
        }
        toolbar={
          <div className="flex flex-wrap items-center justify-between gap-2.5">
            <div className="relative flex-1 min-w-[200px]">
              <Search className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-slate-500" />
              <input
                type="text"
                value={agentSearch}
                onChange={(e) => {
                  setAgentSearch(e.target.value)
                  setAgentPage(1)
                }}
                placeholder={bi('搜索 agent_id 关键词…', 'Search agent_id keyword…')}
                className="w-full rounded-xl border border-slate-300 bg-white pl-9 pr-3 py-2 text-[14px] text-slate-900"
              />
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
              {['ALL', 'ADMIN', 'DOCTOR', 'FRONT_DESK'].map((r) => (
                <button
                  key={r}
                  type="button"
                  onClick={() => {
                    setAgentRoleFilter(r)
                    setAgentPage(1)
                  }}
                  className={cn(
                    'rounded-full px-3 py-1 text-[13px] font-medium border cursor-pointer',
                    agentRoleFilter === r
                      ? 'bg-[#0D9488] text-white border-[#0D9488]'
                      : 'bg-white text-slate-700 border-slate-200',
                  )}
                >
                  {r === 'ALL' ? bi('全部角色', 'All Roles') : getRoleLabel(r, locale)}
                </button>
              ))}
            </div>
          </div>
        }
        footer={
          <Pagination
            page={agentPage}
            pageSize={agentPageSize}
            total={filteredAgents.length}
            totalPages={agentTotalPages}
            pageSizeOptions={[6, 8, 15, 30]}
            onPageChange={setAgentPage}
            onPageSizeChange={(s) => {
              setAgentPageSize(s)
              setAgentPage(1)
            }}
            className="border-0 bg-transparent p-0"
          />
        }
      >
        <div className="space-y-4">
          {pagedAgents.length === 0 ? (
            <p className="py-8 text-center text-[14px] text-slate-600">
              {bi('未匹配到符合条件的 Agent', 'No matching Agents found')}
            </p>
          ) : (
            <div className="space-y-2.5">{pagedAgents.map(renderAgentRow)}</div>
          )}

          {session.operatorRole === 'ADMIN' && (
            <div className="pt-4 border-t border-slate-200 space-y-2.5">
              <div className="flex items-center justify-between">
                <h3 className="text-[14px] font-bold text-slate-900">
                  {bi(`已注册 API Key / JWT 应用凭证（${apps.length}）`, `Registered API Key / JWT Credentials (${apps.length})`)}
                </h3>
                <button
                  type="button"
                  onClick={() => {
                    setAgentsModalOpen(false)
                    setCreateOpen(true)
                  }}
                  className="inline-flex items-center gap-1 rounded-lg bg-[#0D9488] px-3 py-1.5 text-[12px] font-semibold text-white hover:bg-[#0F766E] cursor-pointer"
                >
                  <Plus className="h-3.5 w-3.5" />
                  <span>{bi('注册新应用', 'Register App')}</span>
                </button>
              </div>
              {appsError ? (
                <ServiceStateBanner error={appsError} onRetry={onRefreshAll} compact />
              ) : apps.length === 0 ? (
                <p className="text-[13px] text-slate-600 rounded-xl bg-slate-50 border border-slate-200 p-3">
                  {bi(
                    '当前尚未注册外部应用凭证，点击「注册新应用」即可签发专属 API Key 与 HS256 JWT。',
                    'No external app credentials registered yet. Click "Register App" to issue a dedicated API Key and HS256 JWT.',
                  )}
                </p>
              ) : (
                apps.map((app) => (
                  <div
                    key={app.app_id}
                    className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white p-3.5"
                  >
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-[14px] font-semibold text-slate-900">
                          {localizeClinicalText(app.app_name, locale)}
                        </span>
                        <code className="rounded bg-slate-100 px-1.5 py-0.5 text-[12px] text-slate-700">{app.app_id}</code>
                        <StatusBadge
                          tone={app.is_active ? 'verified' : 'conflict'}
                          label={app.is_active ? bi('生效中', 'Active') : bi('已吊销', 'Revoked')}
                          compact
                        />
                      </div>
                      <div className="mt-1 text-[13px] text-slate-600 tabular-nums">
                        {bi('角色白名单：', 'Allowed Roles: ')}
                        {app.allowed_roles.map((r) => getRoleLabel(r, locale)).join(' / ')} ·{' '}
                        {bi(`限流：${app.rate_limit_per_minute} 次/分钟`, `Rate Limit: ${app.rate_limit_per_minute} req/min`)}
                      </div>
                    </div>
                    {app.is_active && (
                      <div className="flex items-center gap-2">
                        <button
                          type="button"
                          onClick={() => handleIssueJwt(app.app_id)}
                          className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-[13px] font-medium text-slate-800 hover:border-[#0D9488] hover:text-[#0F766E] cursor-pointer"
                        >
                          <KeyRound className="h-3.5 w-3.5" />
                          <span>{bi('签发 JWT', 'Issue JWT')}</span>
                        </button>
                        <button
                          type="button"
                          onClick={() => handleRevokeApp(app.app_id)}
                          className="inline-flex items-center gap-1 rounded-lg border border-[#FCA5A5] bg-[#FEF2F2] px-2.5 py-1.5 text-[13px] font-medium text-[#DC2626] hover:bg-[#FEE2E2] cursor-pointer"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                          <span>{bi('吊销', 'Revoke')}</span>
                        </button>
                      </div>
                    )}
                  </div>
                ))
              )}
            </div>
          )}
        </div>
      </FloatingModal>
    </>
  )
}

// --- Merged from InteractionTraceDrawer.tsx ---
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
