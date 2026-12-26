import { KeyRound, Plus, Search, Trash2 } from 'lucide-react'
import { getRoleLabel } from '../../../shared/clinicalDict'
import { useI18n } from '../../../shared/i18n'
import { localizeClinicalText } from '../../../shared/i18nData'
import { FloatingModal } from '../components/FloatingModal'
import { Pagination } from '../components/Pagination'
import { ServiceStateBanner, StatusBadge } from '../components/StatusBadge'
import { cn } from '../lib/utils'
import type { useWorkbenchPage } from './useWorkbenchPage'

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
