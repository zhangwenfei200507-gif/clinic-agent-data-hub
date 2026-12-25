import { StatusBadge } from '../components/StatusBadge'
import type { useWorkbenchPage } from './useWorkbenchPage'


export function OverviewKpiGrid({state}: {state: ReturnType<typeof useWorkbenchPage>}) {
  const {
    allAgents, hasValidOverview, calls24h, blocked24h, p95Ms,
    avgMs, autoSummary, kb, openInteractionsDrawer, overviewError,
    cleaningFeedError, onNavigate
  } = state
  return <>
      <section aria-label="核心运行指标" className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4 min-w-0">
        <button
          type="button"
          onClick={() => openInteractionsDrawer({ agentKey: 'ALL' })}
          className="mac-card p-5 text-left hover:border-[#0D9488]/60 transition-colors cursor-pointer min-w-0"
        >
          <div className="flex items-center justify-between gap-2">
            <span className="text-[14px] font-semibold text-slate-700">AI 智能体总调用</span>
            {hasValidOverview ? (
              <StatusBadge
                tone={(blocked24h || 0) > 0 ? 'pending' : 'info'}
                label={(blocked24h || 0) > 0 ? `护栏拦截 ${blocked24h}` : '运行平稳'}
                compact
              />
            ) : (
              <StatusBadge tone={overviewError ? 'conflict' : 'neutral'} label={overviewError ? '数据异常' : '加载中'} compact />
            )}
          </div>
          <div className="mt-3 flex items-baseline gap-2">
            <span className="text-[30px] font-bold tracking-tight text-slate-900 tabular-nums">
              {hasValidOverview
                ? (allAgents.reduce((s, a) => s + a.calls_24h, 0) || calls24h || 0)
                : '—'}
            </span>
            <span className="text-[14px] font-medium text-slate-600">次协同任务</span>
          </div>
          <p className="mt-2 text-[13px] text-slate-600 tabular-nums">
            {hasValidOverview ? `覆盖 ${allAgents.length} 个在线 AI Agent · 点击查看对话回复` : '正在获取运行统计'}
          </p>
        </button>

        <div className="mac-card p-5 min-w-0">
          <div className="flex items-center justify-between gap-2">
            <span className="text-[14px] font-semibold text-slate-700">网关响应延迟</span>
            {hasValidOverview && !overviewError ? (
              <StatusBadge
                tone={(p95Ms || 0) > 200 ? 'pending' : 'verified'}
                label={(p95Ms || 0) > 200 ? '高于 200ms' : '极速达标'}
                compact
              />
            ) : (
              <StatusBadge
                tone={overviewError ? 'conflict' : 'neutral'}
                label={overviewError ? '状态未知' : '加载中'}
                compact
              />
            )}
          </div>
          <div className="mt-3 flex items-baseline gap-2">
            <span className="text-[30px] font-bold tracking-tight text-slate-900 tabular-nums">
              {hasValidOverview && p95Ms != null ? Math.round(p95Ms) : '—'}
            </span>
            <span className="text-[14px] font-medium text-slate-600">毫秒 (P95)</span>
          </div>
          <p className="mt-2 text-[13px] text-slate-600 tabular-nums">
            {hasValidOverview && avgMs != null ? `平均响应 ${avgMs.toFixed(1)} 毫秒` : '尚未取得延迟指标'}
          </p>
        </div>

        <button
          type="button"
          onClick={() => onNavigate('review', 'conflicts')}
          className="mac-card p-5 text-left hover:border-[#0D9488]/60 transition-colors cursor-pointer min-w-0"
        >
          <div className="flex items-center justify-between gap-2">
            <span className="text-[14px] font-semibold text-slate-700">全自动清洗闭环率</span>
            <StatusBadge
              tone={cleaningFeedError ? 'conflict' : 'verified'}
              label={cleaningFeedError ? '数据异常' : '零人工审核'}
              compact
            />
          </div>
          <div className="mt-3 flex items-baseline gap-2">
            <span className="text-[30px] font-bold tracking-tight text-slate-900 tabular-nums">
              {autoSummary ? `${autoSummary.auto_closed_ratio_pct}%` : '—'}
            </span>
            <span className="text-[14px] font-medium text-slate-600">自动入库</span>
          </div>
          <p className="mt-2 text-[13px] text-slate-600 tabular-nums">
            {autoSummary ? `已自动闭环 ${autoSummary.auto_closed_events} / ${autoSummary.total_events} 条临床事件` : '尚未取得清洗统计'}
          </p>
        </button>

        <button
          type="button"
          onClick={() => onNavigate('knowledge', 'search')}
          className="mac-card p-5 text-left hover:border-[#0D9488]/60 transition-colors cursor-pointer min-w-0"
        >
          <div className="flex items-center justify-between gap-2">
            <span className="text-[14px] font-semibold text-slate-700">权威知识库与词典</span>
            {kb && !overviewError ? (
              <StatusBadge
                tone={kb.semantic_coverage_pct >= 99.9 ? 'verified' : 'pending'}
                label="全中文已索引"
                compact
              />
            ) : (
              <StatusBadge tone={overviewError ? 'conflict' : 'neutral'} label={overviewError ? '数据异常' : '加载中'} compact />
            )}
          </div>
          <div className="mt-3 flex items-baseline gap-2">
            <span className="text-[30px] font-bold tracking-tight text-slate-900 tabular-nums">
              {kb ? kb.active_knowledge_chunks : '—'}
            </span>
            <span className="text-[14px] font-medium text-slate-600">篇现行权威指南</span>
          </div>
          <p className="mt-2 text-[13px] text-slate-600 tabular-nums">
            {kb ? `配套 ${kb.active_golden_dictionaries} 条黄金医学词典` : '尚未取得知识库统计'}
          </p>
        </button>
      </section>
  </>
}
