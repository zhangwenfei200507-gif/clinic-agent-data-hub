import { useEffect, useState } from 'react'
import { Drawer } from 'vaul'
import { Building2, FlaskConical, KeyRound, LogOut, ShieldCheck, UserCog, Users, X } from 'lucide-react'
import { toast } from 'sonner'
import { getRoleLabel } from '../../../shared/clinicalDict'
import { useI18n } from '../../../shared/i18n'
import { localizeBranchName, localizePersonName } from '../../../shared/i18nData'
import { api, ApiError, getLatestRateLimit, subscribeRateLimit } from '../lib/api'
import type { HealthResponse, RateLimitInfo, StaffSessionUser } from '../types/api'

interface SessionSettingsDrawerProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  staff: StaffSessionUser
  health: HealthResponse | null
  diagnosticsEnabled?: boolean
  onBranchChanged: (updated: StaffSessionUser) => void
  onOpenStaffManagement?: () => void
  onOpenDiagnostics?: () => void
  onLogout: () => Promise<void> | void
}

export function SessionSettingsDrawer({
  open,
  onOpenChange,
  staff,
  health,
  diagnosticsEnabled = false,
  onBranchChanged,
  onOpenStaffManagement,
  onOpenDiagnostics,
  onLogout,
}: SessionSettingsDrawerProps) {
  const { locale, bi } = useI18n()
  const [rateLimit, setRateLimit] = useState<RateLimitInfo>(() => getLatestRateLimit())
  const [switchingBranch, setSwitchingBranch] = useState(false)
  const [showPwdForm, setShowPwdForm] = useState(false)
  const [currentPassword, setCurrentPassword] = useState('')
  const [newPassword, setNewPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [changingPwd, setChangingPwd] = useState(false)
  const [loggingOut, setLoggingOut] = useState(false)

  useEffect(() => subscribeRateLimit(setRateLimit), [])

  const roleDesc: Record<string, string> = {
    ADMIN: bi(
      '全院运维与治理权限：员工账号管理、应用凭证治理、增量同步与隔离诊断沙箱；患者档案默认脱敏编码展示',
      'Institution-wide governance: staff accounts, app credentials, incremental sync, and isolated diagnostics; patient profiles default to de-identified codes.',
    ),
    DOCTOR: bi(
      '授权门店接诊权限：可按姓名或病历号查找授权患者并查看完整临床详情，查看门店清洗证据',
      'Authorized clinic clinical access: search authorized patients, inspect full clinical records and branch auto-cleaning evidence.',
    ),
    FRONT_DESK: bi(
      '分诊客服最小权限：授权门店内按脱敏姓名与病历号尾号核对分诊，高权限运维与敏感病史自动拦截',
      'Least-privilege triage access: verify patients by masked name and MRN tail within authorized branch; privileged actions and sensitive histories are redacted.',
    ),
    IMAGING: bi(
      '通过诊所影像工作台使用授权门店的影像收发与整理功能',
      'Access authorized branch imaging workflows via the Clinic Imaging Workspace.',
    ),
  }

  const handleSwitchBranch = async (nextBranch: string) => {
    if (!nextBranch || nextBranch === staff.current_branch_id) return
    setSwitchingBranch(true)
    try {
      const res = await api.switchStaffBranch(nextBranch)
      toast.success(bi(`已切换当前工作门店至 ${nextBranch}`, `Switched active clinic to ${localizeBranchName(nextBranch, locale)}`))
      onBranchChanged(res.staff)
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : bi('切换工作门店失败', 'Failed to switch active clinic'))
    } finally {
      setSwitchingBranch(false)
    }
  }

  const handleChangePassword = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!currentPassword || newPassword.length < 8) {
      toast.error(bi('请填写当前密码，且新密码至少 8 位并包含字母和数字', 'Enter current password and a new password (8+ chars with letters & digits)'))
      return
    }
    if (newPassword !== confirmPassword) {
      toast.error(bi('两次输入的新密码不一致', 'New passwords do not match'))
      return
    }
    setChangingPwd(true)
    try {
      await api.changeOwnStaffPassword({
        current_password: currentPassword,
        new_password: newPassword,
      })
      toast.success(bi('密码修改成功，下次登录请使用新密码', 'Password updated successfully'))
      setCurrentPassword('')
      setNewPassword('')
      setConfirmPassword('')
      setShowPwdForm(false)
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : bi('修改密码失败', 'Failed to update password'))
    } finally {
      setChangingPwd(false)
    }
  }

  const handleLogoutClick = async () => {
    setLoggingOut(true)
    try {
      await onLogout()
      onOpenChange(false)
    } finally {
      setLoggingOut(false)
    }
  }

  return (
    <Drawer.Root open={open} onOpenChange={onOpenChange} direction="right">
      <Drawer.Portal>
        <Drawer.Overlay className="fixed inset-0 z-50 bg-slate-900/30 backdrop-blur-[2px]" />
        <Drawer.Content className="fixed right-0 top-0 bottom-0 z-50 w-full max-w-[440px] bg-white shadow-2xl border-l border-slate-200 flex flex-col focus:outline-none">
          <div className="flex items-center justify-between border-b border-slate-200 px-6 py-4">
            <div className="flex items-center gap-2.5">
              <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-[#0D9488]/10 text-[#0D9488]">
                <UserCog className="h-5 w-5" />
              </div>
              <div>
                <Drawer.Title className="text-[16px] font-semibold text-slate-900">
                  {bi('我的账号与权限范围', 'Account & Access Scope')}
                </Drawer.Title>
                <Drawer.Description className="text-[13px] text-slate-600">
                  {bi('由服务端 HttpOnly 会话强校验，所有操作均关联个人工号审计', 'Enforced by server-side HttpOnly session; every action is audited by staff ID')}
                </Drawer.Description>
              </div>
            </div>
            <button
              type="button"
              onClick={() => onOpenChange(false)}
              className="rounded-lg p-2 text-slate-500 hover:bg-slate-100 hover:text-slate-900 cursor-pointer"
              aria-label={bi('关闭我的账号抽屉', 'Close account drawer')}
            >
              <X className="h-5 w-5" />
            </button>
          </div>

          <div className="flex-1 overflow-y-auto px-6 py-5 space-y-5">
            <div className="rounded-xl border border-[#0D9488]/30 bg-[#ECFDF5]/50 p-4 space-y-2.5">
              <div className="flex items-center justify-between gap-2">
                <div>
                  <div className="text-[16px] font-bold text-slate-900">{localizePersonName(staff.display_name, locale)}</div>
                  <div className="font-mono text-[13px] text-[#0F766E] font-semibold">{staff.employee_no}</div>
                </div>
                <span className="rounded-full bg-white border border-[#0D9488]/40 px-2.5 py-1 text-[12px] font-semibold text-[#0F766E]">
                  {getRoleLabel(staff.role, locale)}
                </span>
              </div>
              <p className="text-[12px] text-slate-600 leading-relaxed">
                {roleDesc[staff.role] || bi('已由机构管理员授权访问本数据中台受控功能。', 'Authorized by institution administrator for controlled Data Hub operations.')}
              </p>
              <div className="pt-2 border-t border-[#0D9488]/15 grid grid-cols-2 gap-2 text-[12px] text-slate-700">
                <div>
                  <span className="text-slate-500">{bi('所属机构：', 'Tenant: ')}</span>
                  <span className="font-mono font-medium">{staff.tenant_id}</span>
                </div>
                <div>
                  <span className="text-slate-500">{bi('活跃会话：', 'Sessions: ')}</span>
                  <span className="font-mono font-medium tabular-nums">
                    {bi(`${staff.active_sessions_count} 台设备`, `${staff.active_sessions_count} device(s)`)}
                  </span>
                </div>
              </div>
            </div>

            <div className="rounded-xl border border-slate-200 bg-white p-4 space-y-2">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2 text-[14px] font-semibold text-slate-900">
                  <ShieldCheck className="h-4 w-4 text-[#0D9488]" />
                  <span>{bi('会话与访问安全', 'Session & Access Security')}</span>
                </div>
                <span className="rounded-full bg-[#ECFDF5] px-2.5 py-0.5 text-[12px] font-semibold text-[#047857]">
                  {bi('工号口令已认证', 'Authenticated')}
                </span>
              </div>
              <p className="text-[12px] text-slate-600 leading-relaxed">
                {bi(
                  '当前会话受 HttpOnly Cookie、CSRF 防护、岗位 RBAC 与门店范围隔离保护，已停用员工动态验证码。',
                  'Protected by HttpOnly cookies, CSRF validation, role-based access control (RBAC), and branch-level isolation.',
                )}
              </p>
            </div>

            <div className="rounded-xl border border-slate-200 bg-white p-4 space-y-2.5">
              <div className="flex items-center gap-2 text-[14px] font-semibold text-slate-900">
                <Building2 className="h-4 w-4 text-[#0D9488]" />
                <span>{bi('授权工作门店', 'Authorized Clinic Branch')}</span>
              </div>
              {staff.authorized_branches.length > 1 ? (
                <div className="space-y-1.5">
                  <label className="text-[12px] text-slate-600 block">
                    {bi(
                      '您被授权管理多个门店，切换后将清空页面内存并重新加载对应门店数据：',
                      'You have multi-branch access. Switching clears in-memory state and reloads data for the selected clinic:',
                    )}
                  </label>
                  <select
                    value={staff.current_branch_id || ''}
                    disabled={switchingBranch}
                    onChange={(e) => void handleSwitchBranch(e.target.value)}
                    className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-[14px] font-mono text-slate-900"
                  >
                    {staff.authorized_branches.map((br) => (
                      <option key={br} value={br}>
                        {localizeBranchName(br, locale)} ({br})
                      </option>
                    ))}
                  </select>
                </div>
              ) : (
                <div className="flex items-center justify-between rounded-lg bg-slate-50 border border-slate-200 px-3 py-2 text-[13px]">
                  <span className="font-mono font-semibold text-slate-900">
                    {localizeBranchName(staff.current_branch_id || staff.authorized_branches[0], locale)}
                  </span>
                  <span className="text-[12px] text-slate-500">{bi('单门店授权', 'Single Branch')}</span>
                </div>
              )}
            </div>

            {staff.role === 'ADMIN' && (
              <div className="space-y-3">
                {onOpenStaffManagement && (
                  <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-4 space-y-2.5">
                    <div className="flex items-center gap-2 text-[14px] font-semibold text-slate-900">
                      <Users className="h-4 w-4 text-[#0D9488]" />
                      <span>{bi('机构员工账号管理', 'Staff Account Management')}</span>
                    </div>
                    <p className="text-[12px] text-slate-600 leading-relaxed">
                      {bi(
                        '预建员工工号、签发 24 小时一次性开通码、调整岗位角色与门店范围、一键停用或强制吊销全部会话。',
                        'Provision staff IDs, issue 24-hour activation codes, manage roles & clinic scope, or revoke active sessions.',
                      )}
                    </p>
                    <button
                      type="button"
                      onClick={() => {
                        onOpenChange(false)
                        onOpenStaffManagement()
                      }}
                      className="w-full min-h-[42px] inline-flex items-center justify-center gap-2 rounded-xl border border-[#0D9488] bg-white px-4 py-2 text-[14px] font-semibold text-[#0F766E] hover:bg-[#ECFDF5] cursor-pointer"
                    >
                      <Users className="h-4 w-4" />
                      <span>{bi('打开员工管理', 'Open Staff Management')}</span>
                    </button>
                  </div>
                )}

                {diagnosticsEnabled && onOpenDiagnostics && (
                  <div className="rounded-xl border border-[#0F766E]/35 bg-[#ECFDF5]/80 p-4 space-y-2.5">
                    <div className="flex items-center gap-2 text-[14px] font-semibold text-[#0F766E]">
                      <FlaskConical className="h-4 w-4" />
                      <span>{bi('管理员隔离工具：测试与诊断', 'Admin Isolated Tooling: Diagnostics')}</span>
                    </div>
                    <p className="text-[12px] text-[#475569] leading-relaxed">
                      {bi(
                        '服务端已确认当前管理员会话具备隔离沙箱诊断权限，可直接开展 Agent 诊断、清洗预演与 MCP 检测。',
                        'Your admin session is authorized for the isolated diagnostic sandbox covering Agent testing, cleaning previews, and MCP probes.',
                      )}
                    </p>
                    <button
                      type="button"
                      onClick={() => {
                        onOpenChange(false)
                        onOpenDiagnostics()
                      }}
                      className="w-full min-h-[42px] inline-flex items-center justify-center gap-2 rounded-xl bg-[#0F766E] px-4 py-2 text-[14px] font-semibold text-white hover:bg-[#115E59] cursor-pointer"
                    >
                      <FlaskConical className="h-4 w-4" />
                      <span>{bi('打开测试与诊断', 'Open Diagnostics')}</span>
                    </button>
                  </div>
                )}
              </div>
            )}

            <div className="rounded-xl border border-slate-200 bg-white p-4 space-y-3">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2 text-[14px] font-semibold text-slate-900">
                  <KeyRound className="h-4 w-4 text-[#0D9488]" />
                  <span>{bi('账号密码安全', 'Password Security')}</span>
                </div>
                <button
                  type="button"
                  onClick={() => setShowPwdForm((v) => !v)}
                  className="text-[13px] font-medium text-[#0F766E] hover:underline cursor-pointer"
                >
                  {showPwdForm ? bi('收起', 'Collapse') : bi('修改密码', 'Change Password')}
                </button>
              </div>
              {showPwdForm && (
                <form onSubmit={handleChangePassword} className="space-y-2.5 pt-1">
                  <input
                    type="password"
                    autoComplete="current-password"
                    value={currentPassword}
                    onChange={(e) => setCurrentPassword(e.target.value)}
                    placeholder={bi('当前密码', 'Current password')}
                    className="w-full rounded-lg border border-slate-300 px-3 py-2 text-[13px] text-slate-900"
                  />
                  <input
                    type="password"
                    autoComplete="new-password"
                    value={newPassword}
                    onChange={(e) => setNewPassword(e.target.value)}
                    placeholder={bi('新密码（至少 8 位，含字母与数字）', 'New password (8+ chars, letters & numbers)')}
                    className="w-full rounded-lg border border-slate-300 px-3 py-2 text-[13px] text-slate-900"
                  />
                  <input
                    type="password"
                    autoComplete="new-password"
                    value={confirmPassword}
                    onChange={(e) => setConfirmPassword(e.target.value)}
                    placeholder={bi('再次确认新密码', 'Confirm new password')}
                    className="w-full rounded-lg border border-slate-300 px-3 py-2 text-[13px] text-slate-900"
                  />
                  <button
                    type="submit"
                    disabled={changingPwd}
                    className="w-full rounded-lg bg-[#0D9488] px-3 py-2 text-[13px] font-semibold text-white hover:bg-[#0F766E] disabled:opacity-60 cursor-pointer"
                  >
                    {changingPwd ? bi('正在更新密码…', 'Updating…') : bi('保存新密码', 'Save New Password')}
                  </button>
                </form>
              )}
            </div>

            <div className="rounded-xl border border-slate-200 p-4 space-y-2 text-[13px]">
              <div className="flex items-center gap-2 font-semibold text-slate-900">
                <ShieldCheck className="h-4 w-4 text-[#047857]" />
                <span>{bi('网关实时状态与会话配额', 'Gateway Health & Rate Quota')}</span>
              </div>
              <div className="flex justify-between text-slate-700">
                <span>{bi('服务版本 / 工具数', 'Version / MCP Tools')}</span>
                <span className="font-mono">
                  {health ? bi(`v${health.version} · ${health.tools_count} 工具`, `v${health.version} · ${health.tools_count} tools`) : bi('未连接', 'Disconnected')}
                </span>
              </div>
              <div className="flex justify-between text-slate-700">
                <span>{bi('认证通道', 'Auth Channel')}</span>
                <span className="font-mono">{staff.auth_source} · v{staff.auth_version}</span>
              </div>
              <div className="flex justify-between text-slate-700">
                <span>{bi('本分钟配额余量', 'Minute Rate Quota')}</span>
                <span className="font-mono tabular-nums">
                  {rateLimit.limit != null
                    ? bi(`${rateLimit.remaining ?? '—'} / ${rateLimit.limit} 次/分`, `${rateLimit.remaining ?? '—'} / ${rateLimit.limit} req/min`)
                    : bi('等待首次请求', 'Awaiting first request')}
                </span>
              </div>
            </div>
          </div>

          <div className="border-t border-slate-200 px-6 py-3.5 bg-slate-50 flex items-center justify-between gap-3">
            <button
              type="button"
              disabled={loggingOut}
              onClick={() => void handleLogoutClick()}
              className="inline-flex items-center gap-1.5 rounded-xl border border-[#FCA5A5] bg-[#FEF2F2] px-4 py-2 text-[14px] font-semibold text-[#DC2626] hover:bg-[#FEE2E2] disabled:opacity-60 cursor-pointer"
            >
              <LogOut className="h-4 w-4" />
              <span>{loggingOut ? bi('正在退出…', 'Signing out…') : bi('退出登录', 'Sign Out')}</span>
            </button>
            <button
              type="button"
              onClick={() => onOpenChange(false)}
              className="rounded-xl bg-[#0D9488] px-4 py-2 text-[14px] font-semibold text-white hover:bg-[#0F766E] cursor-pointer"
            >
              {bi('完成', 'Done')}
            </button>
          </div>
        </Drawer.Content>
      </Drawer.Portal>
    </Drawer.Root>
  )
}
