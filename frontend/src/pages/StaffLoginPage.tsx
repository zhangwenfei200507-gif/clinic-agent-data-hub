import { useEffect, useMemo, useState } from 'react'
import {
  AlertCircle,
  AlertTriangle,
  ArrowLeft,
  Building2,
  CheckCircle2,
  ChevronRight,
  KeyRound,
  Lock,
  LogOut,
  Moon,
  ShieldCheck,
  Sparkles,
  Sun,
  UserRound,
  Users,
} from 'lucide-react'
import { toast } from 'sonner'
import { getRoleLabel } from '../../../shared/clinicalDict'
import { bi as biStatic, useI18n, type Locale } from '../../../shared/i18n'
import { localizeBranchName, localizeClinicalText, localizePersonName } from '../../../shared/i18nData'
import { LanguageSwitch } from '../../../shared/LanguageSwitch'
import { api, ApiError } from '../lib/api'
import { useHubTheme } from '../lib/utils'
import type { StaffActivateBeginResponse, StaffSessionUser } from '../types/api'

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

type BiError = { zh: string; en: string } | { raw: string }

function resolveBiError(err: BiError | null, locale: Locale): string | null {
  if (!err) return null
  if ('raw' in err) return locale === 'en' ? localizeClinicalText(err.raw, 'en') : err.raw
  return locale === 'en' ? err.en : err.zh
}

function getRoleDesc(role: string, locale: Locale): string {
  if (role === 'ADMIN') {
    return biStatic(
      '全权限 · 工作台监控 · 员工与凭证治理 · 诊断沙箱',
      'Full Access · Hub Monitoring · Staff & Credential Governance · Diagnostics',
      locale,
    )
  }
  if (role === 'DOCTOR') {
    return biStatic(
      '患者实名核对 · 3D 32 颗牙位档案 · 自动清洗留痕',
      'Verified Patient Profiles · 3D 32-Tooth Dental Twin · Auto-Cleaning Audit',
      locale,
    )
  }
  return getRoleLabel(role, locale)
}

function LoginTopControls() {
  const { bi } = useI18n()
  const [hubTheme, setHubTheme] = useHubTheme()
  const isDark = hubTheme === 'dark'
  const themeLabel = isDark ? bi('切换为浅色主题', 'Switch to light theme') : bi('切换为暗夜主题', 'Switch to dark theme')

  return (
    <div className="fixed top-4 right-4 z-20 flex items-center gap-2">
      <button
        type="button"
        onClick={() => setHubTheme(isDark ? 'light' : 'dark')}
        aria-label={themeLabel}
        title={themeLabel}
        className="inline-flex h-8 w-8 items-center justify-center rounded-full border border-[#D9E3EC] bg-white text-[#475569] shadow-sm hover:border-[#0D9488] hover:text-[#17253A] transition-colors cursor-pointer"
      >
        {isDark ? <Sun className="h-3.5 w-3.5" aria-hidden="true" /> : <Moon className="h-3.5 w-3.5" aria-hidden="true" />}
      </button>
      <LanguageSwitch
        variant="hub-login"
        className="border-[#D9E3EC] bg-white text-[#475569] shadow-sm hover:text-[#17253A]"
      />
    </div>
  )
}

export function StaffLoginPage({ noticeMessage, onLoginSuccess }: StaffLoginPageProps) {
  const { locale, isEn, bi } = useI18n()
  const [accounts, setAccounts] = useState<DemoStaffAccount[]>([])
  const [loadingList, setLoadingList] = useState(true)
  const [selectedEmpNo, setSelectedEmpNo] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [errorState, setErrorState] = useState<BiError | null>(null)

  useEffect(() => {
    const controller = new AbortController()
    void api
      .listDemoStaffAccounts(controller.signal)
      .then((res) => {
        if (controller.signal.aborted) return
        const list = res.items.filter((item) => item.role === 'ADMIN' || item.role === 'DOCTOR')
        setAccounts(list)
        setSelectedEmpNo(list[0]?.employee_no || '')
        if (!list.length) {
          setErrorState({
            zh: '暂无可用员工账号，请核对中台配置。',
            en: 'No active staff accounts available. Please check Hub configuration.',
          })
        }
      })
      .catch(() => {
        if (controller.signal.aborted) return
        setErrorState({
          zh: '读取员工名单失败，请刷新重试。',
          en: 'Failed to load staff directory. Please refresh and try again.',
        })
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

  const errorMsg = resolveBiError(errorState, locale)
  const localizedNotice = noticeMessage ? (isEn ? localizeClinicalText(noticeMessage, 'en') : noticeMessage) : null

  const handleLogin = async (empNoOverride?: string) => {
    const targetEmp = (empNoOverride || selectedAccount?.employee_no || '').trim()
    if (!targetEmp) {
      setErrorState({
        zh: '请先选择一位机构员工身份',
        en: 'Please select a staff identity first',
      })
      return
    }
    setSubmitting(true)
    setErrorState(null)
    try {
      const res = await api.staffLogin({ employee_no: targetEmp })
      toast.success(
        bi(
          `欢迎回来，${res.staff.display_name}（${res.staff.employee_no}）`,
          `Welcome back, ${localizePersonName(res.staff.display_name, 'en')} (${res.staff.employee_no})`,
        ),
      )
      onLoginSuccess(res.staff)
    } catch (err) {
      if (err instanceof ApiError) {
        setErrorState({ raw: err.message })
      } else {
        setErrorState({
          zh: '无法连接认证服务，请确认数据中台后端已启动',
          en: 'Unable to reach the authentication service. Please verify the Data Hub backend is running.',
        })
      }
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="relative min-h-screen bg-[#F2F6F8] flex flex-col items-center justify-center px-4 py-10">
      <LoginTopControls />
      <div className="w-full max-w-[480px] space-y-5">
        {/* 顶部品牌区 */}
        <div className="flex items-center justify-center gap-2.5">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-gradient-to-br from-[#0D9488] to-[#0F766E] text-white shadow-sm">
            <Sparkles className="h-5 w-5" />
          </div>
          <span className="text-[22px] font-bold tracking-tight text-[#17253A]">
            {bi('口腔医疗 Agent 数据中台', 'Clinic Agent Data Hub')}
          </span>
        </div>

        {/* 主登录卡片：免密码选择员工直登 */}
        <main className="diag-panel p-6 sm:p-8 space-y-5">
          <div className="text-center space-y-1">
            <h1 className="text-[24px] leading-8 font-bold text-[#17253A]">{bi('员工登录', 'Staff Sign In')}</h1>
            <p className="text-[14px] text-[#475569]">
              {bi(
                '请选择机构管理员或执业医师身份进入中控台。',
                'Select an Institution Admin or Licensed Dentist profile to enter the Hub.',
              )}
            </p>
          </div>

          {localizedNotice && (
            <div
              role="status"
              className="rounded-xl border border-[#F59E0B] bg-[#FFFBEB] px-3.5 py-2.5 text-[13px] text-[#92400E] flex items-start gap-2"
            >
              <AlertCircle className="h-4 w-4 text-[#B45309] shrink-0 mt-0.5" />
              <span>{localizedNotice}</span>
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
              {bi('正在读取可用员工身份列表…', 'Loading available staff accounts…')}
            </p>
          ) : (
            <div className="space-y-4">
              {/* 下拉直选框 */}
              <label className="block">
                <span className="flex items-center gap-1.5 text-[13px] font-semibold text-[#17253A] mb-1.5">
                  <Users className="h-4 w-4 text-[#0D9488]" />
                  <span>
                    {bi(
                      `选择员工身份（共 ${accounts.length} 位在岗员工）`,
                      `Select Staff Identity (${accounts.length} Active Staff)`,
                    )}
                  </span>
                </span>
                <select
                  aria-label={bi('选择员工身份', 'Select staff identity')}
                  value={selectedAccount?.employee_no || ''}
                  disabled={submitting}
                  onChange={(e) => {
                    setSelectedEmpNo(e.target.value)
                    setErrorState(null)
                  }}
                  className="w-full min-h-[44px] rounded-xl border border-[#D9E3EC] bg-white px-3.5 py-2 text-[14px] font-medium text-[#17253A] focus:border-[#0F766E] focus:outline-none cursor-pointer"
                >
                  {accounts.map((acc) => {
                    return (
                      <option key={acc.employee_no} value={acc.employee_no}>
                        {localizePersonName(acc.display_name, locale)} · {acc.employee_no}
                      </option>
                    )
                  })}
                </select>
              </label>

              {selectedAccount && (
                <p className="flex items-start gap-2 rounded-xl bg-teal-50 px-4 py-3 text-[14px] text-teal-900">
                  <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0" />
                  <span>{getRoleDesc(selectedAccount.role, locale)}</span>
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
                    ? bi('正在进入数据中台…', 'Signing in to Data Hub…')
                    : selectedAccount
                      ? bi('进入数据中台', 'Enter Data Hub')
                      : bi('进入中台', 'Enter Hub')}
                </span>
              </button>
            </div>
          )}
        </main>
      </div>
    </div>
  )
}

interface StaffActivatePageProps {
  initialEmployeeNo?: string
  onActivated: (staff: StaffSessionUser) => void
  onBackToLogin: () => void
}

export function StaffActivatePage({ initialEmployeeNo, onActivated, onBackToLogin }: StaffActivatePageProps) {
  const { locale, bi } = useI18n()
  const [step, setStep] = useState<1 | 2>(1)
  const [employeeNo, setEmployeeNo] = useState(initialEmployeeNo || '')
  const [activationCode, setActivationCode] = useState('')
  const [txInfo, setTxInfo] = useState<StaffActivateBeginResponse | null>(null)

  const [newPassword, setNewPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [phoneLast4, setPhoneLast4] = useState('')

  const [submitting, setSubmitting] = useState(false)
  const [errorState, setErrorState] = useState<BiError | null>(null)

  const errorMsg = resolveBiError(errorState, locale)

  const handleBegin = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!employeeNo.trim() || !activationCode.trim()) {
      setErrorState({
        zh: '请填写机构工号与管理员发放的一次性开通码',
        en: 'Please enter your Employee ID and the one-time activation code issued by Admin',
      })
      return
    }
    setSubmitting(true)
    setErrorState(null)
    try {
      const res = await api.staffActivateBegin({
        employee_no: employeeNo.trim(),
        activation_code: activationCode.trim(),
      })
      setTxInfo(res)
      setStep(2)
      toast.success(
        bi(
          `开通码核验通过，请为 ${res.display_name}（${res.employee_no}）设置初始登录密码`,
          `Activation code verified. Please set an initial password for ${localizePersonName(res.display_name, 'en')} (${res.employee_no}).`,
        ),
      )
    } catch (err) {
      setErrorState(
        err instanceof ApiError
          ? { raw: err.message }
          : { zh: '开通码核验失败，请稍后重试', en: 'Activation code verification failed. Please try again.' },
      )
    } finally {
      setSubmitting(false)
    }
  }

  const handleComplete = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!txInfo) return
    if (newPassword.length < 8) {
      setErrorState({
        zh: '密码长度至少 8 位，且需同时包含字母和数字',
        en: 'Password must be at least 8 characters and include both letters and numbers',
      })
      return
    }
    if (newPassword !== confirmPassword) {
      setErrorState({
        zh: '两次输入的密码不一致',
        en: 'Passwords do not match',
      })
      return
    }
    setSubmitting(true)
    setErrorState(null)
    try {
      const res = await api.staffActivateComplete({
        tx_id: txInfo.tx_id,
        new_password: newPassword,
        phone_last4: phoneLast4.trim() || undefined,
      })
      toast.success(
        bi(
          `账号 ${res.staff.employee_no} 已完成首次开通并自动登录`,
          `Account ${res.staff.employee_no} activated and signed in automatically`,
        ),
      )
      onActivated(res.staff)
    } catch (err) {
      setErrorState(
        err instanceof ApiError
          ? { raw: err.message }
          : { zh: '完成开通失败，请联系机构管理员', en: 'Activation failed. Please contact your Institution Admin.' },
      )
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="relative min-h-screen bg-[#F2F6F8] flex flex-col items-center justify-center px-4 py-10">
      <LoginTopControls />
      <div className="w-full max-w-[440px] space-y-5">
        <div className="flex items-center justify-center gap-2.5">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-gradient-to-br from-[#0D9488] to-[#0F766E] text-white shadow-sm">
            <Sparkles className="h-5 w-5" />
          </div>
          <span className="text-[22px] font-bold tracking-tight text-[#17253A]">
            {bi('口腔医疗数据中台', 'Dental Data Hub')}
          </span>
        </div>

        <main className="diag-panel p-6 sm:p-8 space-y-5">
          <div className="flex items-center justify-between gap-2">
            <div>
              <h1 className="text-[22px] leading-7 font-bold text-[#17253A]">
                {bi('员工首次开通', 'First-Time Staff Activation')}
              </h1>
              <p className="text-[13px] text-[#475569] mt-0.5">
                {step === 1
                  ? bi('验证工号与一次性开通码（24 小时有效）', 'Verify Employee ID and one-time activation code (valid 24h)')
                  : bi('核对授权信息并设置个人登录凭证', 'Confirm access scope and set your personal password')}
              </p>
            </div>
            <span className="rounded-full bg-[#ECFDF5] border border-[#0F766E]/30 px-2.5 py-0.5 text-[12px] font-semibold text-[#0F766E] shrink-0">
              {bi(`步骤 ${step} / 2`, `Step ${step} / 2`)}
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
                {bi(
                  '如开通码已过期、已撤销或已被使用，请联系机构管理员重新发放一次性开通码。',
                  'If the activation code has expired, been revoked, or already been used, please ask your Institution Admin to issue a new one.',
                )}
              </p>
            </div>
          )}

          {step === 1 ? (
            <form onSubmit={handleBegin} className="space-y-4">
              <label className="block">
                <span className="block text-[14px] font-semibold text-[#17253A] mb-1.5">
                  {bi('员工工号', 'Employee ID')}
                </span>
                <div className="relative">
                  <UserRound className="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 h-4 w-4 text-slate-400" />
                  <input
                    type="text"
                    value={employeeNo}
                    disabled={submitting}
                    onChange={(e) => setEmployeeNo(e.target.value)}
                    placeholder={bi('请输入机构分配的工号（如 DOC-0018）', 'Enter your assigned Employee ID (e.g., DOC-0018)')}
                    className="w-full min-h-[44px] rounded-xl border border-[#D9E3EC] bg-white pl-10 pr-3.5 py-2.5 text-[14px] font-mono text-[#17253A] placeholder:font-sans placeholder:text-slate-400 focus:border-[#0F766E] focus:outline-none"
                  />
                </div>
              </label>

              <label className="block">
                <span className="block text-[14px] font-semibold text-[#17253A] mb-1.5">
                  {bi('一次性开通码', 'One-Time Activation Code')}
                </span>
                <div className="relative">
                  <KeyRound className="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 h-4 w-4 text-slate-400" />
                  <input
                    type="text"
                    value={activationCode}
                    disabled={submitting}
                    onChange={(e) => setActivationCode(e.target.value)}
                    placeholder={bi('请输入管理员发放的 12 位开通码', 'Enter the 12-character code issued by Admin')}
                    className="w-full min-h-[44px] rounded-xl border border-[#D9E3EC] bg-white pl-10 pr-3.5 py-2.5 text-[14px] font-mono uppercase text-[#17253A] placeholder:font-sans placeholder:normal-case placeholder:text-slate-400 focus:border-[#0F766E] focus:outline-none"
                  />
                </div>
              </label>

              <button
                type="submit"
                disabled={submitting || !employeeNo.trim() || !activationCode.trim()}
                className="w-full min-h-[46px] rounded-xl bg-[#0F766E] px-4 py-2.5 text-[15px] font-semibold text-white hover:bg-[#115E59] disabled:opacity-50 cursor-pointer"
              >
                {submitting ? bi('正在核验开通码…', 'Verifying activation code…') : bi('继续验证', 'Continue')}
              </button>
            </form>
          ) : (
            txInfo && (
              <form onSubmit={handleComplete} className="space-y-4">
                <div className="rounded-xl border border-[#A7F3D0] bg-[#ECFDF5]/70 p-3.5 space-y-1 text-[13px] text-[#065F46]">
                  <div className="flex items-center gap-1.5 font-semibold">
                    <CheckCircle2 className="h-4 w-4 text-[#047857]" />
                    <span>
                      {bi(
                        `已核验：${txInfo.display_name}（${txInfo.employee_no}）`,
                        `Verified: ${localizePersonName(txInfo.display_name, 'en')} (${txInfo.employee_no})`,
                      )}
                    </span>
                  </div>
                  <div>
                    {bi('岗位角色：', 'Role: ')}
                    <strong>{getRoleLabel(txInfo.role, locale)}</strong> · {bi('授权门店：', 'Authorized Clinics: ')}
                    <strong>
                      {txInfo.authorized_branches.map((b) => localizeBranchName(b, locale)).join(', ') ||
                        bi('待分配', 'Unassigned')}
                    </strong>
                  </div>
                </div>

                {txInfo.phone_last4 && (
                  <label className="block">
                    <span className="block text-[14px] font-semibold text-[#17253A] mb-1.5">
                      {bi('机构预留手机号后 4 位（核对本人身份）', 'Last 4 digits of registered phone (identity check)')}
                    </span>
                    <input
                      type="text"
                      maxLength={4}
                      value={phoneLast4}
                      disabled={submitting}
                      onChange={(e) => setPhoneLast4(e.target.value)}
                      placeholder={bi('请输入 4 位尾号', 'Enter last 4 digits')}
                      className="w-full min-h-[44px] rounded-xl border border-[#D9E3EC] bg-white px-3.5 py-2.5 text-[14px] font-mono text-[#17253A] focus:border-[#0F766E] focus:outline-none"
                    />
                  </label>
                )}

                <label className="block">
                  <span className="block text-[14px] font-semibold text-[#17253A] mb-1.5">
                    {bi('设置登录密码', 'Set Login Password')}
                  </span>
                  <div className="relative">
                    <Lock className="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 h-4 w-4 text-slate-400" />
                    <input
                      type="password"
                      autoComplete="new-password"
                      value={newPassword}
                      disabled={submitting}
                      onChange={(e) => setNewPassword(e.target.value)}
                      placeholder={bi('至少 8 位，须同时包含字母与数字', 'At least 8 characters with letters and numbers')}
                      className="w-full min-h-[44px] rounded-xl border border-[#D9E3EC] bg-white pl-10 pr-3.5 py-2.5 text-[14px] text-[#17253A] focus:border-[#0F766E] focus:outline-none"
                    />
                  </div>
                </label>

                <label className="block">
                  <span className="block text-[14px] font-semibold text-[#17253A] mb-1.5">
                    {bi('确认登录密码', 'Confirm Password')}
                  </span>
                  <div className="relative">
                    <ShieldCheck className="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 h-4 w-4 text-slate-400" />
                    <input
                      type="password"
                      autoComplete="new-password"
                      value={confirmPassword}
                      disabled={submitting}
                      onChange={(e) => setConfirmPassword(e.target.value)}
                      placeholder={bi('请再次输入密码', 'Re-enter your password')}
                      className="w-full min-h-[44px] rounded-xl border border-[#D9E3EC] bg-white pl-10 pr-3.5 py-2.5 text-[14px] text-[#17253A] focus:border-[#0F766E] focus:outline-none"
                    />
                  </div>
                </label>

                <button
                  type="submit"
                  disabled={submitting || !newPassword || !confirmPassword}
                  className="w-full min-h-[46px] rounded-xl bg-[#0F766E] px-4 py-2.5 text-[15px] font-semibold text-white hover:bg-[#115E59] disabled:opacity-50 cursor-pointer"
                >
                  {submitting ? bi('正在完成账号激活…', 'Activating account…') : bi('完成开通并登录', 'Activate & Sign In')}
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
              <span>{bi('返回员工登录', 'Back to Sign In')}</span>
            </button>
            {step === 2 && (
              <button
                type="button"
                onClick={() => {
                  setStep(1)
                  setErrorState(null)
                }}
                className="text-[#475569] hover:text-[#17253A] cursor-pointer"
              >
                {bi('重新填写工号', 'Change Employee ID')}
              </button>
            )}
          </div>
        </main>
      </div>
    </div>
  )
}

interface BranchSelectPageProps {
  staff: StaffSessionUser
  onBranchSelected: (updated: StaffSessionUser) => void
  onLogout: () => void
}

export function BranchSelectPage({ staff, onBranchSelected, onLogout }: BranchSelectPageProps) {
  const { locale, bi } = useI18n()
  const [selecting, setSelecting] = useState<string | null>(null)
  const [errorState, setErrorState] = useState<BiError | null>(null)

  const errorMsg = resolveBiError(errorState, locale)

  const handleSelectBranch = async (branchId: string) => {
    setSelecting(branchId)
    setErrorState(null)
    try {
      const res = await api.switchStaffBranch(branchId)
      toast.success(
        bi(
          `已进入授权门店 ${localizeBranchName(branchId, 'zh')}`,
          `Entered authorized clinic: ${localizeBranchName(branchId, 'en')}`,
        ),
      )
      onBranchSelected(res.staff)
    } catch (err) {
      setErrorState(
        err instanceof ApiError
          ? { raw: err.message }
          : { zh: '选择工作门店失败，请重试', en: 'Failed to select clinic branch. Please try again.' },
      )
    } finally {
      setSelecting(null)
    }
  }

  return (
    <div className="relative min-h-screen bg-[#F2F6F8] flex flex-col items-center justify-center px-4 py-10">
      <LoginTopControls />
      <div className="w-full max-w-[460px] space-y-5">
        <div className="flex items-center justify-center gap-2.5">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-gradient-to-br from-[#0D9488] to-[#0F766E] text-white shadow-sm">
            <Sparkles className="h-5 w-5" />
          </div>
          <span className="text-[22px] font-bold tracking-tight text-[#17253A]">
            {bi('口腔医疗数据中台', 'Dental Data Hub')}
          </span>
        </div>

        <main className="diag-panel p-6 sm:p-8 space-y-5">
          <div className="space-y-1">
            <h1 className="text-[22px] leading-7 font-bold text-[#17253A]">{bi('选择工作门店', 'Select Clinic Branch')}</h1>
            <p className="text-[14px] text-[#475569]">
              {bi('当前账号：', 'Current Account: ')}
              <strong className="font-mono text-[#17253A]">{staff.employee_no}</strong> ·{' '}
              {localizePersonName(staff.display_name, locale)}
              {bi(`（${getRoleLabel(staff.role, 'zh')}）`, ` (${getRoleLabel(staff.role, 'en')})`)}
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
              <p className="text-[15px] font-semibold text-[#92400E]">
                {bi('尚未分配授权门店', 'No Authorized Branches Assigned')}
              </p>
              <p className="text-[13px] text-[#92400E]">
                {bi(
                  '当前工号未绑定任何有效门店，请联系机构管理员在「员工管理」中为您配置门店授权。',
                  'No active clinic branches are bound to this account. Please contact your Institution Admin under Staff Management.',
                )}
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
                      <span className="block text-[15px] font-bold text-[#17253A] truncate">
                        {localizeBranchName(br, locale)}
                      </span>
                      <span className="block text-[12px] text-[#475569]">
                        {bi('服务端已授权门店', 'Authorized Clinic Branch')}
                      </span>
                    </span>
                  </span>
                  <span className="inline-flex items-center gap-1 text-[13px] font-semibold text-[#0F766E] shrink-0">
                    <span>{selecting === br ? bi('进入中…', 'Entering…') : bi('进入', 'Enter')}</span>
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
              <span>{bi('退出登录', 'Sign Out')}</span>
            </button>
          </div>
        </main>
      </div>
    </div>
  )
}
