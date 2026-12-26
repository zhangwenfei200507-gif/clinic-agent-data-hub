import { useI18n } from '../../../shared/i18n'
import { StatusBadge } from '../components/StatusBadge'
import type { useWorkbenchPage } from './useWorkbenchPage'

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
