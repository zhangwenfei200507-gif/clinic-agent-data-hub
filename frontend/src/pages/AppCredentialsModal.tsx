import { Copy,ShieldAlert } from 'lucide-react'
import { FloatingModal } from '../components/FloatingModal'
import { cn } from '../lib/utils'
import type { OperatorRole } from '../types/api'
import type { useWorkbenchPage } from './useWorkbenchPage'


export function AppCredentialsModal({state}: {state: ReturnType<typeof useWorkbenchPage>}) {
  const {
    handleCopy, handleCreateApp, toggleRole, createOpen, newAppId,
    newAppName, newAppRpm, newAppRoles, creatingApp, secretModal,
    setCreateOpen, setNewAppId, setNewAppName, setNewAppRpm, setSecretModal
  } = state
  return <>
      <FloatingModal
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        title="接入新的 Agent 应用"
        subtitle="注册外部客服或医生端应用并签发带 Redis 限流的专属 API Key"
        maxWidthClass="max-w-[500px]"
      >
        <form onSubmit={handleCreateApp} className="space-y-4">
          <label className="block">
            <span className="text-[14px] font-medium text-slate-800">应用唯一标识 (app_id)</span>
            <input
              type="text"
              required
              placeholder="如 DENTAL_CS_AGENT_01"
              value={newAppId}
              onChange={(e) => setNewAppId(e.target.value)}
              className="mt-1.5 w-full rounded-xl border border-slate-300 px-3.5 py-2.5 text-[14px] font-mono text-slate-900"
            />
          </label>

          <label className="block">
            <span className="text-[14px] font-medium text-slate-800">应用名称</span>
            <input
              type="text"
              required
              placeholder="如 口腔平台患者客服 Agent"
              value={newAppName}
              onChange={(e) => setNewAppName(e.target.value)}
              className="mt-1.5 w-full rounded-xl border border-slate-300 px-3.5 py-2.5 text-[14px] text-slate-900"
            />
          </label>

          <div>
            <span className="text-[14px] font-medium text-slate-800">允许使用的最小权限角色（防提权锁定）</span>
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
                    {role}
                  </button>
                )
              })}
            </div>
          </div>

          <label className="block">
            <span className="text-[14px] font-medium text-slate-800">Redis 每分钟限流配额（次/分钟）</span>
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
              取消
            </button>
            <button
              type="submit"
              disabled={creatingApp}
              className="rounded-xl bg-[#0D9488] px-4 py-2 text-[14px] font-semibold text-white hover:bg-[#0F766E] disabled:opacity-50 cursor-pointer"
            >
              {creatingApp ? '签发中…' : '创建并签发 API Key'}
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
                onClick={() => void handleCopy(secretModal.secret, '凭证')}
                className="inline-flex items-center gap-1.5 rounded-xl bg-[#0D9488] px-4 py-2 text-[14px] font-semibold text-white hover:bg-[#0F766E] cursor-pointer"
              >
                <Copy className="h-4 w-4" />
                <span>一键复制</span>
              </button>
            )}
            <button
              type="button"
              onClick={() => setSecretModal(null)}
              className="rounded-xl border border-slate-300 bg-white px-4 py-2 text-[14px] font-semibold text-slate-700 hover:bg-slate-50 cursor-pointer"
            >
              我已保存
            </button>
          </div>
        }
      >
        <div className="flex items-start gap-2.5 mb-3 text-[13px] text-[#B45309] bg-[#FFFBEB] border border-[#F59E0B] rounded-xl p-3">
          <ShieldAlert className="h-4.5 w-4.5 shrink-0 mt-0.5" />
          <span>请妥善保管该凭证，关闭窗口后明文将不再显示。</span>
        </div>
        <div className="rounded-xl bg-slate-900 p-4 font-mono text-[13px] text-emerald-300 break-all select-all">
          {secretModal?.secret}
        </div>
      </FloatingModal>
  </>
}
