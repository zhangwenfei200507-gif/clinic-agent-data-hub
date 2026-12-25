import { ArrowRight,Bot,CheckCircle2,Clock,Expand,MessageSquareText,Plus } from 'lucide-react'
import { Suspense,lazy } from 'react'
import { LiveNeuralPipeline } from '../components/LiveNeuralPipeline'
import { ServiceStateBanner,StatusBadge } from '../components/StatusBadge'
import { AgentCatalogSection } from './AgentCatalogSection'
import { AppCredentialsModal } from './AppCredentialsModal'
import { CleaningFeedModal } from './CleaningFeedModal'
import { InteractionTraceDrawer } from './InteractionTraceDrawer'
import { OverviewKpiGrid } from './OverviewKpiGrid'
import { useWorkbenchPage } from './useWorkbenchPage'
import { WatermarkModal } from './WatermarkModal'
import { PREVIEW_AGENT_LIMIT,PREVIEW_FEED_LIMIT,formatWatermarkLabel,parseWatermarkDisplay,type WorkbenchPageProps } from './WorkbenchFormat'
const CallsTrendChart = lazy(() => import('../components/CallsTrendChart'))

export function WorkbenchPage(props:WorkbenchPageProps) {
  const state=useWorkbenchPage(props)
  const {
    allAgents, primaryError, isHealthyAndClear, isolatedConflicts, hasIsolatedConflicts,
    handleCopy, openInteractionsDrawer, hourlySeries, previewAgents, previewFeed,
    totalFeedCount, renderAgentRow, renderFeedRow, outpatient, setAgentsModalOpen,
    setAgentPage, setFeedModalOpen, setFeedPage, setWatermarkDetail, setCreateOpen,
    session, diagnosticsEnabled, loading, refreshing, overview,
    overviewError, overviewUpdatedAt, agentCalls, agentCallsError, cleaningFeed,
    cleaningFeedError, onNavigate, onRefreshAll
  }=state
  return (
    <div className="space-y-5 min-w-0">
      {/* 0. 多智能体实时协同拓扑 */}
      <h1 className="sr-only">数据中台工作台</h1>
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
        <section aria-label="正在加载工作台" className="mac-card px-5 py-4 text-[14px] text-slate-600">
          正在连接中台网关并同步实时观测指标…
        </section>
      ) : hasIsolatedConflicts ? (
        <section
          aria-label="Agent 自动清洗状态"
          className="mac-card border-l-4 border-l-[#0D9488] bg-gradient-to-r from-[#F0FDFA]/80 via-white to-white p-4 sm:px-5"
        >
          <div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4">
            <div className="flex items-start gap-3 min-w-0">
              <div className="mt-0.5 flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-[#ECFDF5] text-[#0F766E] border border-[#A7F3D0]">
                <Bot className="h-5 w-5" />
              </div>
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="text-[16px] font-bold text-slate-900">Agent 全自动清洗在线</h2>
                  {isolatedConflicts > 0 && <StatusBadge tone="info" label={`已自动隔离冲突 ${isolatedConflicts} 项`} compact />}
                </div>
                <p className="mt-1 text-[14px] text-slate-700">
                  冲突记录已由 Agent 自动隔离归档并保留推理依据，不影响已核验的患者主档案供诊所业务读取。
                </p>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2.5 shrink-0">
              <button
                type="button"
                onClick={() => onNavigate('review', 'conflicts')}
                className="mac-spring-btn inline-flex items-center gap-1.5 rounded-xl border border-[#0D9488]/40 bg-white px-4 py-2.5 text-[14px] font-semibold text-[#0F766E] hover:bg-[#F0FDFA] cursor-pointer"
              >
                <span>查看自动清洗记录</span>
                <ArrowRight className="h-4 w-4" />
              </button>
            </div>
          </div>
        </section>
      ) : isHealthyAndClear ? (
        <section
          aria-label="运行状态正常"
          className="mac-card border-l-4 border-l-[#047857] bg-[#ECFDF5]/60 px-5 py-3.5 flex flex-wrap items-center justify-between gap-3"
        >
          <div className="flex items-center gap-3 min-w-0">
            <CheckCircle2 className="h-5 w-5 text-[#047857] shrink-0" />
            <p className="text-[14px] font-medium text-slate-900">
              <strong className="text-[#047857]">当前无冲突隔离记录</strong> · Agent 网关与清洗服务在线。
            </p>
          </div>
          {diagnosticsEnabled && (
            <button
              type="button"
              onClick={() => onNavigate('diagnostics', 'agent')}
              className="text-[13px] font-semibold text-[#0F766E] hover:underline inline-flex items-center gap-1 cursor-pointer shrink-0"
            >
              <span>打开测试与诊断</span>
              <ArrowRight className="h-3.5 w-3.5" />
            </button>
          )}
        </section>
      ) : null}

      {/* 2. 四项高可读核心指标（简洁直观，移除冗余技术说明小字） */}
      <OverviewKpiGrid state={state}/>

      {/* 3. 主双栏区（左右等高对齐 items-stretch，彻底消除底栏左侧大片留白） */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-stretch min-w-0">
        <div className="lg:col-span-7 flex flex-col gap-5 min-w-0">
          {/* 24小时趋势图 */}
          <section className="mac-card p-5 min-w-0">
            <div className="flex flex-wrap items-center justify-between gap-2 mb-4">
              <div className="min-w-0">
                <h2 className="text-[16px] font-bold text-slate-900">AI 智能体 24 小时调用与护栏趋势</h2>
              </div>
              <div className="flex items-center gap-4 text-[13px] font-medium text-slate-700 shrink-0">
                <span className="inline-flex items-center gap-1.5">
                  <span className="h-2.5 w-2.5 rounded-full bg-[#0D9488]" />
                  总调用
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="h-2.5 w-2.5 rounded-full bg-[#DC2626]" />
                  护栏拦截
                </span>
              </div>
            </div>

            {agentCallsError && !agentCalls ? (
              <ServiceStateBanner error={agentCallsError} onRetry={onRefreshAll} retrying={refreshing} compact />
            ) : loading ? (
              <div className="flex h-[200px] items-center justify-center text-[14px] text-slate-600">
                正在加载近 24 小时趋势曲线…
              </div>
            ) : hourlySeries.length > 0 ? (
              <Suspense
                fallback={
                  <div className="flex h-[220px] items-center justify-center text-[13px] text-slate-600">
                    正在渲染趋势图表…
                  </div>
                }
              >
                <CallsTrendChart data={hourlySeries} />
              </Suspense>
            ) : (
              <div className="flex h-[180px] flex-col items-center justify-center rounded-xl border border-dashed border-slate-300 bg-slate-50/70 text-center px-4">
                <p className="text-[14px] font-medium text-slate-700">近 24 小时尚无工具调用记录</p>
                <p className="mt-1 text-[13px] text-slate-600">前往「实测台」或「知识库」执行一次查询后，此处将即时绘制真实轨迹。</p>
              </div>
            )}
          </section>

          {/* 在线 AI 智能体协同矩阵（仅展示真实 AI Agent，已剔除人类后台点击） */}
          <section className="mac-card p-5 min-w-0 flex-1 flex flex-col justify-between">
            <div>
              <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
                <div className="min-w-0">
                  <h2 className="text-[16px] font-bold text-slate-900">
                    接入 AI 智能体（{allAgents.length}）
                  </h2>
                </div>
                <div className="flex flex-wrap items-center gap-2 shrink-0">
                  <button
                    type="button"
                    onClick={() => openInteractionsDrawer({ agentKey: 'ALL' })}
                    className="mac-spring-btn inline-flex items-center gap-1.5 rounded-xl border border-[#0D9488]/40 bg-[#0D9488]/5 px-3 py-2 text-[13px] font-semibold text-[#0F766E] hover:bg-[#0D9488]/10 whitespace-nowrap cursor-pointer"
                  >
                    <MessageSquareText className="h-3.5 w-3.5" />
                    <span>对话与链路透视</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setAgentPage(1)
                      setAgentsModalOpen(true)
                    }}
                    className="mac-spring-btn rounded-xl border border-slate-200 bg-white px-3 py-2 text-[13px] font-semibold text-slate-800 hover:border-slate-300 whitespace-nowrap cursor-pointer"
                  >
                    凭证管理{session.operatorRole !== 'ADMIN' && '（只读）'}
                  </button>
                  <button
                    type="button"
                    disabled={session.operatorRole !== 'ADMIN'}
                    title={session.operatorRole !== 'ADMIN' ? '仅管理员角色可注册新应用' : '注册新的外部 Agent 应用'}
                    onClick={() => setCreateOpen(true)}
                    className="mac-spring-btn inline-flex items-center gap-1.5 rounded-xl bg-[#0D9488] px-3.5 py-2 text-[13px] font-semibold text-white hover:bg-[#0F766E] disabled:opacity-50 disabled:cursor-not-allowed whitespace-nowrap cursor-pointer"
                  >
                    <Plus className="h-4 w-4" />
                    <span>接入应用</span>
                  </button>
                </div>
              </div>

              {agentCallsError && !agentCalls ? (
                <ServiceStateBanner error={agentCallsError} onRetry={onRefreshAll} retrying={refreshing} compact />
              ) : loading ? (
                <p className="text-[13px] text-slate-600 py-6 text-center">正在加载 Agent 调用画像…</p>
              ) : previewAgents.length === 0 ? (
                <p className="text-[13px] text-slate-600 rounded-xl bg-slate-50 border border-slate-200 p-4">
                  近 24 小时暂无活跃 Agent 调用记录。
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
                在浮动窗口中查看剩余 {allAgents.length - PREVIEW_AGENT_LIMIT} 个 Agent 与凭证管理（支持搜索与分页） →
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
                  <h2 className="text-[16px] font-bold text-slate-900">自动清洗与状态变更流</h2>
                  <p className="text-[13px] text-slate-600 mt-0.5">
                    {cleaningFeed
                      ? `仅展示最新 ${previewFeed.length} 条，共 ${totalFeedCount} 条`
                      : '自动清洗引擎实时事件流'}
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
                  <span>全部 ({totalFeedCount})</span>
                </button>
              </div>

              {cleaningFeedError && !cleaningFeed ? (
                <ServiceStateBanner error={cleaningFeedError} onRetry={onRefreshAll} retrying={refreshing} compact />
              ) : loading ? (
                <p className="text-[13px] text-slate-600 py-6 text-center">正在加载清洗变更流…</p>
              ) : previewFeed.length === 0 ? (
                <p className="text-[13px] text-slate-600 rounded-xl bg-slate-50 border border-slate-200 p-4">
                  当前暂无临床清洗事件记录。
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
                打开浮动窗口分页查阅全部 {totalFeedCount} 条清洗记录 →
              </button>
            )}
          </section>
        </div>
      </div>

      {/* 4. 底部全宽对称治理带：诊所门诊联动 + 增量水位线同步状态（零空白断层、全中文标签） */}
      {outpatient ? (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-stretch min-w-0">
          <section className="mac-card p-5 lg:col-span-7 flex flex-col justify-between min-w-0" aria-label="诊所门诊联动数据">
            <div>
              <div className="flex flex-wrap items-center justify-between gap-2 mb-3.5">
                <div>
                  <h2 className="text-[16px] font-bold text-slate-900">诊所门诊联动概览</h2>
                  <p className="text-[13px] text-slate-600 mt-0.5">
                    统计近 30 天门店接诊流转与影像 AI 协同引用情况
                  </p>
                </div>
                <span className="rounded-full bg-teal-50 border border-teal-200 px-2.5 py-1 text-[12px] font-semibold text-[#0F766E]">
                  近 30 天实时口径
                </span>
              </div>
              <dl className="grid grid-cols-2 sm:grid-cols-4 gap-3">
                {Object.entries({
                  checked_in: '门诊建档',
                  seen: '已接诊',
                  treated: '已完成治疗',
                  closed: '已结案归档',
                  return_visits: '复诊记录',
                  awaiting_read: '待阅片',
                  needs_original: '待补原片',
                  referenced_results: '影像已引用',
                }).map(([key, label]) => (
                  <div
                    key={key}
                    className="rounded-xl border border-slate-200/80 bg-slate-50/70 px-3.5 py-2.5"
                  >
                    <dt className="text-[12px] font-medium text-slate-600">{label}</dt>
                    <dd className="mt-1 text-[20px] font-bold text-slate-900 tabular-nums">
                      {outpatient[key] ?? '—'}
                    </dd>
                  </div>
                ))}
              </dl>
            </div>
            <p className="mt-3 text-[12px] text-slate-500">
              影像引用统计口径为回传满 24 小时的 {outpatient.eligible_results ?? '—'} 份影像检查单，确保诊所端与中台数据双端一致。
            </p>
          </section>

          <section className="mac-card p-5 lg:col-span-5 flex flex-col justify-between min-w-0" aria-label="增量水位线同步状态">
            <div>
              <div className="flex items-center justify-between gap-2 mb-3.5">
                <div className="flex items-center gap-2">
                  <Clock className="h-4.5 w-4.5 text-[#0D9488] shrink-0" />
                  <h2 className="text-[16px] font-bold text-slate-900">增量水位线同步状态</h2>
                </div>
                <span className="text-[12px] text-slate-500">自动增量巡检</span>
              </div>
              {overviewError && !overview ? (
                <ServiceStateBanner error={overviewError} onRetry={onRefreshAll} retrying={refreshing} compact />
              ) : (
                <div className="space-y-2.5 text-[13px] min-w-0">
                  {Object.entries(overview?.incremental_watermarks || {}).map(([key, val]) => {
                    const parsed = parseWatermarkDisplay(val)
                    const labelZh = formatWatermarkLabel(key)
                    return (
                      <div
                        key={key}
                        className="flex items-center justify-between gap-2 rounded-xl bg-slate-50/80 border border-slate-200/80 px-3.5 py-2.5 min-w-0"
                      >
                        <span className="font-medium text-slate-800 truncate min-w-0 flex-1" title={`${labelZh} (${key})`}>
                          {labelZh}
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
                                  ? setWatermarkDetail({ key: labelZh, raw: val })
                                  : void handleCopy(val, `水位线「${labelZh}」`)
                              }
                              title={parsed.isLongRaw ? '查看并复制完整同步指针' : '复制同步时间'}
                              className="rounded-md border border-slate-200 bg-white px-2 py-0.5 text-[12px] font-medium text-[#0369A1] hover:border-[#0D9488] cursor-pointer"
                            >
                              {parsed.isLongRaw ? '详情' : '复制'}
                            </button>
                          )}
                        </div>
                      </div>
                    )
                  })}
                  {Object.keys(overview?.incremental_watermarks || {}).length === 0 && (
                    <p className="text-slate-600">尚未记录水位线，可点击顶栏「增量同步」执行首轮同步。</p>
                  )}
                </div>
              )}
            </div>
          </section>
        </div>
      ) : (
        <section className="mac-card p-5 min-w-0" aria-label="增量水位线同步状态">
          <div className="flex items-center justify-between gap-2 mb-3.5">
            <div className="flex items-center gap-2">
              <Clock className="h-4.5 w-4.5 text-[#0D9488] shrink-0" />
              <h2 className="text-[16px] font-bold text-slate-900">增量水位线同步状态</h2>
            </div>
            <span className="text-[12px] text-slate-500">中台增量调度实时游标</span>
          </div>
          {overviewError && !overview ? (
            <ServiceStateBanner error={overviewError} onRetry={onRefreshAll} retrying={refreshing} compact />
          ) : (
            <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-3 text-[13px] min-w-0">
              {Object.entries(overview?.incremental_watermarks || {}).map(([key, val]) => {
                const parsed = parseWatermarkDisplay(val)
                const labelZh = formatWatermarkLabel(key)
                return (
                  <div
                    key={key}
                    className="flex flex-col justify-between gap-2 rounded-xl bg-slate-50/80 border border-slate-200/80 px-3.5 py-3 min-w-0"
                  >
                    <span className="font-semibold text-slate-800 truncate" title={`${labelZh} (${key})`}>
                      {labelZh}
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
                              ? setWatermarkDetail({ key: labelZh, raw: val })
                              : void handleCopy(val, `水位线「${labelZh}」`)
                          }
                          className="rounded-md border border-slate-200 bg-white px-2 py-0.5 text-[12px] font-medium text-[#0369A1] hover:border-[#0D9488] shrink-0 cursor-pointer"
                        >
                          {parsed.isLongRaw ? '详情' : '复制'}
                        </button>
                      )}
                    </div>
                  </div>
                )
              })}
              {Object.keys(overview?.incremental_watermarks || {}).length === 0 && (
                <p className="text-slate-600 col-span-full">尚未记录水位线，可点击顶栏「增量同步」执行首轮同步。</p>
              )}
            </div>
          )}
        </section>
      )}

      {/* 浮动窗口：水位线原值详情 */}
      <WatermarkModal state={state}/>

      {/* 浮动窗口 1：全部 Agent 调用画像与凭证治理 */}
      <AgentCatalogSection state={state}/>

      {/* 浮动窗口 2：全量自动清洗记录流（真后端分页） */}
      <CleaningFeedModal state={state}/>

      {/* 右侧 vaul 抽屉：双层渐进式 Agent 对话与执行链路透视（先看中文问答回复，点击展开底层步骤与报文） */}
      <InteractionTraceDrawer state={state}/>

      {/* 新增 Agent 应用浮窗（复用统一 Focus Trap 浮动窗口） */}
      <AppCredentialsModal state={state}/>
    </div>
  )
}
