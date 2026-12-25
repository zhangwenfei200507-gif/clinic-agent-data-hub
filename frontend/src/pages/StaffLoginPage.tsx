import { useEffect, useMemo, useState } from 'react'
import { AlertCircle, ShieldCheck, Sparkles, Users } from 'lucide-react'
import { toast } from 'sonner'
import { api, ApiError } from '../lib/api'
import type { StaffSessionUser } from '../types/api'

interface StaffLoginPageProps {
  noticeMessage?: string | null
  onLoginSuccess: (staff: StaffSessionUser) => void
  onGoActivate?: (prefillEmpNo?: string) => void
}

interface DemoStaffAccount {
  staff_id: string
  employee_no: string
  display_name: string
  role: string
  branches: string[]
}

const ROLE_META: Record<string, { label: string; desc: string }> = {
  ADMIN: { label: '机构管理员', desc: '全权限 · 工作台监控 · 员工与凭证治理 · 诊断沙箱' },
  DOCTOR: { label: '执业医师', desc: '患者实名核对 · 3D 32 颗牙位档案 · 自动清洗留痕' },
}

export function StaffLoginPage({ noticeMessage, onLoginSuccess }: StaffLoginPageProps) {
  const [accounts, setAccounts] = useState<DemoStaffAccount[]>([])
  const [loadingList, setLoadingList] = useState(true)
  const [selectedEmpNo, setSelectedEmpNo] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)

  useEffect(() => {
    const controller = new AbortController()
    void api
      .listDemoStaffAccounts(controller.signal)
      .then((res) => {
        if (controller.signal.aborted) return
        const list = res.items.filter(item => item.role === 'ADMIN' || item.role === 'DOCTOR')
        setAccounts(list)
        setSelectedEmpNo(list[0]?.employee_no || '')
        if (!list.length) setErrorMsg('暂无可用员工账号，请核对中台配置。')
      })
      .catch(() => {
        if (controller.signal.aborted) return
        setErrorMsg('读取员工名单失败，请刷新重试。')
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoadingList(false)
      })
    return () => controller.abort()
  }, [])

  const selectedAccount = useMemo(
    () => accounts.find((a) => a.employee_no === selectedEmpNo) || accounts[0] || null,
    [accounts, selectedEmpNo],
  )

  const handleLogin = async (empNoOverride?: string) => {
    const targetEmp = (empNoOverride || selectedAccount?.employee_no || '').trim()
    if (!targetEmp) {
      setErrorMsg('请先选择一位机构员工身份')
      return
    }
    setSubmitting(true)
    setErrorMsg(null)
    try {
      const res = await api.staffLogin({ employee_no: targetEmp })
      toast.success(`欢迎回来，${res.staff.display_name}（${res.staff.employee_no}）`)
      onLoginSuccess(res.staff)
    } catch (err) {
      if (err instanceof ApiError) {
        setErrorMsg(err.message)
      } else {
        setErrorMsg('无法连接认证服务，请确认数据中台后端已启动')
      }
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="min-h-screen bg-[#F2F6F8] flex flex-col items-center justify-center px-4 py-10">
      <div className="w-full max-w-[480px] space-y-5">
        {/* 顶部品牌区 */}
        <div className="flex items-center justify-center gap-2.5">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-gradient-to-br from-[#0D9488] to-[#0F766E] text-white shadow-sm">
            <Sparkles className="h-5 w-5" />
          </div>
          <span className="text-[22px] font-bold tracking-tight text-[#17253A]">口腔医疗 Agent 数据中台</span>
        </div>

        {/* 主登录卡片：免密码选择员工直登 */}
        <main className="diag-panel p-6 sm:p-8 space-y-5">
          <div className="text-center space-y-1">
            <h1 className="text-[24px] leading-8 font-bold text-[#17253A]">员工登录</h1>
            <p className="text-[14px] text-[#475569]">请选择机构管理员或执业医师身份进入中控台。</p>
          </div>

          {noticeMessage && (
            <div
              role="status"
              className="rounded-xl border border-[#F59E0B] bg-[#FFFBEB] px-3.5 py-2.5 text-[13px] text-[#92400E] flex items-start gap-2"
            >
              <AlertCircle className="h-4 w-4 text-[#B45309] shrink-0 mt-0.5" />
              <span>{noticeMessage}</span>
            </div>
          )}

          {errorMsg && (
            <div
              role="alert"
              className="rounded-xl border border-[#FCA5A5] bg-[#FEF2F2] px-3.5 py-2.5 text-[13px] text-[#991B1B] flex items-start gap-2"
            >
              <AlertCircle className="h-4 w-4 text-[#DC2626] shrink-0 mt-0.5" />
              <span>{errorMsg}</span>
            </div>
          )}

          {loadingList ? (
            <p className="text-center text-[13px] text-[#475569] py-4" role="status">
              正在读取可用员工身份列表…
            </p>
          ) : (
            <div className="space-y-4">
              {/* 下拉直选框 */}
              <label className="block">
                <span className="flex items-center gap-1.5 text-[13px] font-semibold text-[#17253A] mb-1.5">
                  <Users className="h-4 w-4 text-[#0D9488]" />
                  <span>选择员工身份（共 {accounts.length} 位在岗员工）</span>
                </span>
                <select
                  aria-label="选择员工身份"
                  value={selectedAccount?.employee_no || ''}
                  disabled={submitting}
                  onChange={(e) => {
                    setSelectedEmpNo(e.target.value)
                    setErrorMsg(null)
                  }}
                  className="w-full min-h-[44px] rounded-xl border border-[#D9E3EC] bg-white px-3.5 py-2 text-[14px] font-medium text-[#17253A] focus:border-[#0F766E] focus:outline-none cursor-pointer"
                >
                  {accounts.map((acc) => {
                    
                    return (
                      <option key={acc.employee_no} value={acc.employee_no}>
                        {acc.display_name} · {acc.employee_no}
                      </option>
                    )
                  })}
                </select>
              </label>

              {selectedAccount && (
                <p className="flex items-start gap-2 rounded-xl bg-teal-50 px-4 py-3 text-[14px] text-teal-900">
                  <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0" />
                  {ROLE_META[selectedAccount.role].desc}
                </p>
              )}

              <button
                type="button"
                disabled={submitting || !selectedAccount}
                onClick={() => void handleLogin()}
                className="w-full min-h-[46px] inline-flex items-center justify-center gap-2 rounded-xl bg-gradient-to-r from-[#0D9488] to-[#0F766E] px-4 py-2.5 text-[15px] font-semibold text-white hover:from-[#0F766E] hover:to-[#115E59] disabled:opacity-50 disabled:cursor-not-allowed transition-all cursor-pointer shadow-sm"
              >
                <Sparkles className="h-4 w-4" />
                <span>
                  {submitting
                    ? '正在进入数据中台…'
                    : selectedAccount
                      ? `进入数据中台`
                      : '进入中台'}
                </span>
              </button>
            </div>
          )}
        </main>
      </div>
    </div>
  )
}


import { ArrowLeft, CheckCircle2, KeyRound, Lock, UserRound } from 'lucide-react'
import type { StaffActivateBeginResponse } from '../types/api'

interface StaffActivatePageProps {
  initialEmployeeNo?: string
  onActivated: (staff: StaffSessionUser) => void
  onBackToLogin: () => void
}

export function StaffActivatePage({ initialEmployeeNo, onActivated, onBackToLogin }: StaffActivatePageProps) {
  const [step, setStep] = useState<1 | 2>(1)
  const [employeeNo, setEmployeeNo] = useState(initialEmployeeNo || '')
  const [activationCode, setActivationCode] = useState('')
  const [txInfo, setTxInfo] = useState<StaffActivateBeginResponse | null>(null)

  const [newPassword, setNewPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [phoneLast4, setPhoneLast4] = useState('')

  const [submitting, setSubmitting] = useState(false)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)

  const handleBegin = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!employeeNo.trim() || !activationCode.trim()) {
      setErrorMsg('请填写机构工号与管理员发放的一次性开通码')
      return
    }
    setSubmitting(true)
    setErrorMsg(null)
    try {
      const res = await api.staffActivateBegin({
        employee_no: employeeNo.trim(),
        activation_code: activationCode.trim(),
      })
      setTxInfo(res)
      setStep(2)
      toast.success(`开通码核验通过，请为 ${res.display_name}（${res.employee_no}）设置初始登录密码`)
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : '开通码核验失败，请稍后重试')
    } finally {
      setSubmitting(false)
    }
  }

  const handleComplete = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!txInfo) return
    if (newPassword.length < 8) {
      setErrorMsg('密码长度至少 8 位，且需同时包含字母和数字')
      return
    }
    if (newPassword !== confirmPassword) {
      setErrorMsg('两次输入的密码不一致')
      return
    }
    setSubmitting(true)
    setErrorMsg(null)
    try {
      const res = await api.staffActivateComplete({
        tx_id: txInfo.tx_id,
        new_password: newPassword,
        phone_last4: phoneLast4.trim() || undefined,
      })
      toast.success(`账号 ${res.staff.employee_no} 已完成首次开通并自动登录`)
      onActivated(res.staff)
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : '完成开通失败，请联系机构管理员')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="min-h-screen bg-[#F2F6F8] flex flex-col items-center justify-center px-4 py-10">
      <div className="w-full max-w-[440px] space-y-5">
        <div className="flex items-center justify-center gap-2.5">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-gradient-to-br from-[#0D9488] to-[#0F766E] text-white shadow-sm">
            <Sparkles className="h-5 w-5" />
          </div>
          <span className="text-[22px] font-bold tracking-tight text-[#17253A]">口腔医疗数据中台</span>
        </div>

        <main className="diag-panel p-6 sm:p-8 space-y-5">
          <div className="flex items-center justify-between gap-2">
            <div>
              <h1 className="text-[22px] leading-7 font-bold text-[#17253A]">员工首次开通</h1>
              <p className="text-[13px] text-[#475569] mt-0.5">
                {step === 1 ? '验证工号与一次性开通码（24 小时有效）' : '核对授权信息并设置个人登录凭证'}
              </p>
            </div>
            <span className="rounded-full bg-[#ECFDF5] border border-[#0F766E]/30 px-2.5 py-0.5 text-[12px] font-semibold text-[#0F766E] shrink-0">
              步骤 {step} / 2
            </span>
          </div>

          {errorMsg && (
            <div
              role="alert"
              className="rounded-xl border border-[#FCA5A5] bg-[#FEF2F2] px-3.5 py-2.5 text-[13px] text-[#991B1B] space-y-1"
            >
              <div className="flex items-start gap-2">
                <AlertCircle className="h-4 w-4 text-[#DC2626] shrink-0 mt-0.5" />
                <span>{errorMsg}</span>
              </div>
              <p className="ml-6 text-[12px] text-[#7F1D1D]">
                如开通码已过期、已撤销或已被使用，请联系机构管理员重新发放一次性开通码。
              </p>
            </div>
          )}

          {step === 1 ? (
            <form onSubmit={handleBegin} className="space-y-4">
              <label className="block">
                <span className="block text-[14px] font-semibold text-[#17253A] mb-1.5">员工工号</span>
                <div className="relative">
                  <UserRound className="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 h-4 w-4 text-slate-400" />
                  <input
                    type="text"
                    value={employeeNo}
                    disabled={submitting}
                    onChange={(e) => setEmployeeNo(e.target.value)}
                    placeholder="请输入机构分配的工号（如 DOC-0018）"
                    className="w-full min-h-[44px] rounded-xl border border-[#D9E3EC] bg-white pl-10 pr-3.5 py-2.5 text-[14px] font-mono text-[#17253A] placeholder:font-sans placeholder:text-slate-400 focus:border-[#0F766E] focus:outline-none"
                  />
                </div>
              </label>

              <label className="block">
                <span className="block text-[14px] font-semibold text-[#17253A] mb-1.5">一次性开通码</span>
                <div className="relative">
                  <KeyRound className="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 h-4 w-4 text-slate-400" />
                  <input
                    type="text"
                    value={activationCode}
                    disabled={submitting}
                    onChange={(e) => setActivationCode(e.target.value)}
                    placeholder="请输入管理员发放的 12 位开通码"
                    className="w-full min-h-[44px] rounded-xl border border-[#D9E3EC] bg-white pl-10 pr-3.5 py-2.5 text-[14px] font-mono uppercase text-[#17253A] placeholder:font-sans placeholder:normal-case placeholder:text-slate-400 focus:border-[#0F766E] focus:outline-none"
                  />
                </div>
              </label>

              <button
                type="submit"
                disabled={submitting || !employeeNo.trim() || !activationCode.trim()}
                className="w-full min-h-[46px] rounded-xl bg-[#0F766E] px-4 py-2.5 text-[15px] font-semibold text-white hover:bg-[#115E59] disabled:opacity-50 cursor-pointer"
              >
                {submitting ? '正在核验开通码…' : '继续验证'}
              </button>
            </form>
          ) : (
            txInfo && (
              <form onSubmit={handleComplete} className="space-y-4">
                <div className="rounded-xl border border-[#A7F3D0] bg-[#ECFDF5]/70 p-3.5 space-y-1 text-[13px] text-[#065F46]">
                  <div className="flex items-center gap-1.5 font-semibold">
                    <CheckCircle2 className="h-4 w-4 text-[#047857]" />
                    <span>
                      已核验：{txInfo.display_name}（{txInfo.employee_no}）
                    </span>
                  </div>
                  <div>
                    岗位角色：<strong className="font-mono">{txInfo.role}</strong> · 授权门店：
                    <strong className="font-mono">{txInfo.authorized_branches.join(', ') || '待分配'}</strong>
                  </div>
                </div>

                {txInfo.phone_last4 && (
                  <label className="block">
                    <span className="block text-[14px] font-semibold text-[#17253A] mb-1.5">
                      机构预留手机号后 4 位（核对本人身份）
                    </span>
                    <input
                      type="text"
                      maxLength={4}
                      value={phoneLast4}
                      disabled={submitting}
                      onChange={(e) => setPhoneLast4(e.target.value)}
                      placeholder="请输入 4 位尾号"
                      className="w-full min-h-[44px] rounded-xl border border-[#D9E3EC] bg-white px-3.5 py-2.5 text-[14px] font-mono text-[#17253A] focus:border-[#0F766E] focus:outline-none"
                    />
                  </label>
                )}

                <label className="block">
                  <span className="block text-[14px] font-semibold text-[#17253A] mb-1.5">设置登录密码</span>
                  <div className="relative">
                    <Lock className="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 h-4 w-4 text-slate-400" />
                    <input
                      type="password"
                      autoComplete="new-password"
                      value={newPassword}
                      disabled={submitting}
                      onChange={(e) => setNewPassword(e.target.value)}
                      placeholder="至少 8 位，须同时包含字母与数字"
                      className="w-full min-h-[44px] rounded-xl border border-[#D9E3EC] bg-white pl-10 pr-3.5 py-2.5 text-[14px] text-[#17253A] focus:border-[#0F766E] focus:outline-none"
                    />
                  </div>
                </label>

                <label className="block">
                  <span className="block text-[14px] font-semibold text-[#17253A] mb-1.5">确认登录密码</span>
                  <div className="relative">
                    <ShieldCheck className="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 h-4 w-4 text-slate-400" />
                    <input
                      type="password"
                      autoComplete="new-password"
                      value={confirmPassword}
                      disabled={submitting}
                      onChange={(e) => setConfirmPassword(e.target.value)}
                      placeholder="请再次输入密码"
                      className="w-full min-h-[44px] rounded-xl border border-[#D9E3EC] bg-white pl-10 pr-3.5 py-2.5 text-[14px] text-[#17253A] focus:border-[#0F766E] focus:outline-none"
                    />
                  </div>
                </label>

                <button
                  type="submit"
                  disabled={submitting || !newPassword || !confirmPassword}
                  className="w-full min-h-[46px] rounded-xl bg-[#0F766E] px-4 py-2.5 text-[15px] font-semibold text-white hover:bg-[#115E59] disabled:opacity-50 cursor-pointer"
                >
                  {submitting ? '正在完成账号激活…' : '完成开通并登录'}
                </button>
              </form>
            )
          )}

          <div className="pt-2 border-t border-[#D9E3EC] flex items-center justify-between text-[13px]">
            <button
              type="button"
              onClick={onBackToLogin}
              className="inline-flex items-center gap-1 font-medium text-[#0F766E] hover:underline cursor-pointer"
            >
              <ArrowLeft className="h-3.5 w-3.5" />
              <span>返回员工登录</span>
            </button>
            {step === 2 && (
              <button
                type="button"
                onClick={() => {
                  setStep(1)
                  setErrorMsg(null)
                }}
                className="text-[#475569] hover:text-[#17253A] cursor-pointer"
              >
                重新填写工号
              </button>
            )}
          </div>
        </main>
      </div>
    </div>
  )
}


import { AlertTriangle, Building2, ChevronRight, LogOut } from 'lucide-react'

interface BranchSelectPageProps {
  staff: StaffSessionUser
  onBranchSelected: (updated: StaffSessionUser) => void
  onLogout: () => void
}

export function BranchSelectPage({ staff, onBranchSelected, onLogout }: BranchSelectPageProps) {
  const [selecting, setSelecting] = useState<string | null>(null)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)

  const handleSelectBranch = async (branchId: string) => {
    setSelecting(branchId)
    setErrorMsg(null)
    try {
      const res = await api.switchStaffBranch(branchId)
      toast.success(`已进入授权门店 ${branchId}`)
      onBranchSelected(res.staff)
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : '选择工作门店失败，请重试')
    } finally {
      setSelecting(null)
    }
  }

  return (
    <div className="min-h-screen bg-[#F2F6F8] flex flex-col items-center justify-center px-4 py-10">
      <div className="w-full max-w-[460px] space-y-5">
        <div className="flex items-center justify-center gap-2.5">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-gradient-to-br from-[#0D9488] to-[#0F766E] text-white shadow-sm">
            <Sparkles className="h-5 w-5" />
          </div>
          <span className="text-[22px] font-bold tracking-tight text-[#17253A]">口腔医疗数据中台</span>
        </div>

        <main className="diag-panel p-6 sm:p-8 space-y-5">
          <div className="space-y-1">
            <h1 className="text-[22px] leading-7 font-bold text-[#17253A]">选择工作门店</h1>
            <p className="text-[14px] text-[#475569]">
              当前账号：<strong className="font-mono text-[#17253A]">{staff.employee_no}</strong> · {staff.display_name}（
              {staff.role}）
            </p>
          </div>

          {errorMsg && (
            <div role="alert" className="rounded-xl border border-[#FCA5A5] bg-[#FEF2F2] px-3.5 py-2.5 text-[13px] text-[#991B1B]">
              {errorMsg}
            </div>
          )}

          {staff.authorized_branches.length === 0 ? (
            <div className="rounded-xl border border-[#F59E0B] bg-[#FFFBEB] p-5 text-center space-y-2">
              <AlertTriangle className="h-8 w-8 text-[#B45309] mx-auto" />
              <p className="text-[15px] font-semibold text-[#92400E]">尚未分配授权门店</p>
              <p className="text-[13px] text-[#92400E]">
                当前工号未绑定任何有效门店，请联系机构管理员在「员工管理」中为您配置门店授权。
              </p>
            </div>
          ) : (
            <div className="space-y-2.5">
              {staff.authorized_branches.map((br) => (
                <button
                  key={br}
                  type="button"
                  disabled={Boolean(selecting)}
                  onClick={() => void handleSelectBranch(br)}
                  className="w-full min-h-[56px] rounded-xl border border-[#D9E3EC] bg-white px-4 py-3 flex items-center justify-between gap-3 hover:border-[#0F766E] hover:bg-[#ECFDF5]/40 disabled:opacity-50 transition-colors cursor-pointer"
                >
                  <span className="flex items-center gap-3 min-w-0">
                    <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-[#ECFDF5] text-[#0F766E]">
                      <Building2 className="h-4.5 w-4.5" />
                    </span>
                    <span className="text-left min-w-0">
                      <span className="block font-mono text-[15px] font-bold text-[#17253A]">{br}</span>
                      <span className="block text-[12px] text-[#475569]">服务端已授权门店</span>
                    </span>
                  </span>
                  <span className="inline-flex items-center gap-1 text-[13px] font-semibold text-[#0F766E] shrink-0">
                    <span>{selecting === br ? '进入中…' : '进入'}</span>
                    <ChevronRight className="h-4 w-4" />
                  </span>
                </button>
              ))}
            </div>
          )}

          <div className="pt-2 border-t border-[#D9E3EC] flex justify-end">
            <button
              type="button"
              onClick={onLogout}
              className="inline-flex items-center gap-1.5 text-[13px] font-medium text-[#475569] hover:text-[#DC2626] cursor-pointer"
            >
              <LogOut className="h-4 w-4" />
              <span>退出登录</span>
            </button>
          </div>
        </main>
      </div>
    </div>
  )
}
