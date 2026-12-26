import { Copy, ShieldAlert } from 'lucide-react'
import { getRoleLabel } from '../../../shared/clinicalDict'
import { useI18n } from '../../../shared/i18n'
import { FloatingModal } from '../components/FloatingModal'
import { cn } from '../lib/utils'
import type { OperatorRole } from '../types/api'
import type { useWorkbenchPage } from './useWorkbenchPage'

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
