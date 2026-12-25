import { KeyRound,Plus,Search,Trash2 } from 'lucide-react'
import { FloatingModal } from '../components/FloatingModal'
import { Pagination } from '../components/Pagination'
import { ServiceStateBanner,StatusBadge } from '../components/StatusBadge'
import { cn } from '../lib/utils'
import type { useWorkbenchPage } from './useWorkbenchPage'


export function AgentCatalogSection({state}: {state: ReturnType<typeof useWorkbenchPage>}) {
  const {
    allAgents, filteredAgents, agentTotalPages, pagedAgents, handleIssueJwt,
    handleRevokeApp, renderAgentRow, agentsModalOpen, agentSearch, agentRoleFilter,
    agentPage, agentPageSize, setAgentsModalOpen, setAgentSearch, setAgentRoleFilter,
    setAgentPage, setAgentPageSize, setCreateOpen, session, agentCalls,
    apps, appsError, onRefreshAll
  } = state
  return <>
      <FloatingModal
        open={agentsModalOpen}
        onClose={() => setAgentsModalOpen(false)}
        title={`全部接入 Agent 调用画像与凭证管理（共 ${allAgents.length} 个活跃 Agent）`}
        subtitle={
          agentCalls?.hidden_test_agents
            ? `已自动过滤 ${agentCalls.hidden_test_agents} 个自动化测试脚本临时调用；支持按 agent_id 搜索、角色筛选与分页浏览`
            : '支持按 agent_id 搜索、按角色筛选及分页浏览；ADMIN 可直接签发 JWT 或吊销已注册应用凭证'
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
                placeholder="搜索 agent_id 关键词…"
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
                  {r === 'ALL' ? '全部角色' : r}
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
            <p className="py-8 text-center text-[14px] text-slate-600">未匹配到符合条件的 Agent</p>
          ) : (
            <div className="space-y-2.5">{pagedAgents.map(renderAgentRow)}</div>
          )}

          {session.operatorRole === 'ADMIN' && (
            <div className="pt-4 border-t border-slate-200 space-y-2.5">
              <div className="flex items-center justify-between">
                <h3 className="text-[14px] font-bold text-slate-900">已注册 API Key / JWT 应用凭证（{apps.length}）</h3>
                <button
                  type="button"
                  onClick={() => {
                    setAgentsModalOpen(false)
                    setCreateOpen(true)
                  }}
                  className="inline-flex items-center gap-1 rounded-lg bg-[#0D9488] px-3 py-1.5 text-[12px] font-semibold text-white hover:bg-[#0F766E] cursor-pointer"
                >
                  <Plus className="h-3.5 w-3.5" />
                  <span>注册新应用</span>
                </button>
              </div>
              {appsError ? (
                <ServiceStateBanner error={appsError} onRetry={onRefreshAll} compact />
              ) : apps.length === 0 ? (
                <p className="text-[13px] text-slate-600 rounded-xl bg-slate-50 border border-slate-200 p-3">
                  当前尚未注册外部应用凭证，点击「注册新应用」即可签发专属 API Key 与 HS256 JWT。
                </p>
              ) : (
                apps.map((app) => (
                  <div
                    key={app.app_id}
                    className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white p-3.5"
                  >
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-[14px] font-semibold text-slate-900">{app.app_name}</span>
                        <code className="rounded bg-slate-100 px-1.5 py-0.5 text-[12px] text-slate-700">
                          {app.app_id}
                        </code>
                        <StatusBadge
                          tone={app.is_active ? 'verified' : 'conflict'}
                          label={app.is_active ? '生效中' : '已吊销'}
                          compact
                        />
                      </div>
                      <div className="mt-1 text-[13px] text-slate-600 tabular-nums">
                        角色白名单：{app.allowed_roles.join(' / ')} · 限流：{app.rate_limit_per_minute} 次/分钟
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
                          <span>签发 JWT</span>
                        </button>
                        <button
                          type="button"
                          onClick={() => handleRevokeApp(app.app_id)}
                          className="inline-flex items-center gap-1 rounded-lg border border-[#FCA5A5] bg-[#FEF2F2] px-2.5 py-1.5 text-[13px] font-medium text-[#DC2626] hover:bg-[#FEE2E2] cursor-pointer"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                          <span>吊销</span>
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
}
