import { useEffect, useRef, useState } from 'react'
import {
  ArrowLeft,
  Copy,
  KeyRound,
  LogOut,
  Plus,
  Search,
  ShieldAlert,
  ShieldCheck,
  UserCheck,
  UserMinus,
  Users,
} from 'lucide-react'
import { toast } from 'sonner'
import { getRoleLabel } from '../../../shared/clinicalDict'
import { bi as biStatic, useI18n, type Locale } from '../../../shared/i18n'
import { localizeBranchName, localizeClinicalText, localizePersonName } from '../../../shared/i18nData'
import { api, ApiError, classifyApiError, isAbortError, type RequestErrorInfo } from '../lib/api'
import { cn, formatDateTime } from '../lib/utils'
import type { StaffAccountItem, StaffAuditItem, StaffRole, StaffSessionUser } from '../types/api'
import { FloatingModal } from '../components/FloatingModal'
import { Pagination } from '../components/Pagination'
import { ServiceStateBanner, StatusBadge } from '../components/StatusBadge'

interface StaffManagementPageProps {
  currentStaff: StaffSessionUser
  onBackToWorkbench: () => void
}

function getRoleOptions(locale: Locale): { value: StaffRole; label: string }[] {
  return [
    { value: 'ADMIN', label: biStatic('机构管理员', 'Institution Admin', locale) },
    { value: 'DOCTOR', label: biStatic('口腔医生', 'Attending Dentist', locale) },
    { value: 'NURSE', label: biStatic('口腔护士', 'Dental Nurse', locale) },
    { value: 'IMAGING', label: biStatic('影像人员', 'Imaging Specialist', locale) },
  ]
}

function statusBadge(st: StaffAccountItem['status'], locale: Locale) {
  if (st === 'ACTIVE') return { tone: 'verified' as const, label: biStatic('已激活', 'Active', locale) }
  if (st === 'PENDING') return { tone: 'pending' as const, label: biStatic('待开通', 'Pending', locale) }
  return { tone: 'conflict' as const, label: biStatic('已停用', 'Disabled', locale) }
}

function formatAuditDecision(decision: string, locale: Locale): string {
  const key = (decision || '').toUpperCase()
  if (key === 'ALLOW') return biStatic('允许', 'ALLOW', locale)
  if (key === 'SUCCESS') return biStatic('成功', 'SUCCESS', locale)
  if (key === 'DENY') return biStatic('拒绝', 'DENY', locale)
  if (key === 'FAILED') return biStatic('失败', 'FAILED', locale)
  return locale === 'en' ? localizeClinicalText(decision, 'en') : decision
}

export function StaffManagementPage({ currentStaff, onBackToWorkbench }: StaffManagementPageProps) {
  const { locale, isEn, bi } = useI18n()
  const roleOptions = getRoleOptions(locale)
  const [subTab, setSubTab] = useState<'accounts' | 'audit'>('accounts')

  // 员工列表状态
  const [roleFilter, setRoleFilter] = useState('ALL')
  const [statusFilter, setStatusFilter] = useState('ALL')
  const [keyword, setKeyword] = useState('')
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(20)
  const [total, setTotal] = useState(0)
  const [totalPages, setTotalPages] = useState(1)
  const [items, setItems] = useState<StaffAccountItem[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<RequestErrorInfo | null>(null)
  const [reloadKey, setReloadKey] = useState(0)
  const seqRef = useRef(0)

  // 审计列表状态
  const [auditPage, setAuditPage] = useState(1)
  const [auditTotal, setAuditTotal] = useState(0)
  const [auditTotalPages, setAuditTotalPages] = useState(1)
  const [audits, setAudits] = useState<StaffAuditItem[]>([])
  const [loadingAudit, setLoadingAudit] = useState(false)
  const [auditError, setAuditError] = useState<RequestErrorInfo | null>(null)

  // 新建员工弹窗
  const [createOpen, setCreateOpen] = useState(false)
  const [newEmpNo, setNewEmpNo] = useState('')
  const [newName, setNewName] = useState('')
  const [newRole, setNewRole] = useState<StaffRole>('DOCTOR')
  const [newBranchesText, setNewBranchesText] = useState(currentStaff.current_branch_id || 'BRANCH_DEMO_01')
  const [newPhone4, setNewPhone4] = useState('')
  const [creating, setCreating] = useState(false)

  // 编辑员工弹窗
  const [editingItem, setEditingItem] = useState<StaffAccountItem | null>(null)
  const [editRole, setEditRole] = useState<StaffRole>('DOCTOR')
  const [editBranchesText, setEditBranchesText] = useState('')
  const [savingEdit, setSavingEdit] = useState(false)

  // 一次性开通码展示弹窗（仅展示一次）
  const [codeModal, setCodeModal] = useState<{ employeeNo: string; code: string; expiresAt: string | null } | null>(null)

  useEffect(() => {
    if (subTab !== 'accounts') return
    const controller = new AbortController()
    const seq = ++seqRef.current
    const timer = window.setTimeout(
      async () => {
        setLoading(true)
        setError(null)
        try {
          const res = await api.listStaffAccounts(
            {
              role: roleFilter !== 'ALL' ? roleFilter : undefined,
              statusFilter: statusFilter !== 'ALL' ? statusFilter : undefined,
              keyword: keyword.trim() || undefined,
              page,
              limit: pageSize,
            },
            controller.signal,
          )
          if (controller.signal.aborted || seq !== seqRef.current) return
          setItems(res.items)
          setTotal(res.total)
          setTotalPages(res.total_pages)
        } catch (err) {
          if (!isAbortError(err) && seq === seqRef.current) {
            setError(classifyApiError(err, bi('加载员工账号列表失败', 'Failed to load staff accounts')))
          }
        } finally {
          if (seq === seqRef.current) setLoading(false)
        }
      },
      keyword.trim() ? 220 : 0,
    )
    return () => {
      controller.abort()
      window.clearTimeout(timer)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [subTab, roleFilter, statusFilter, keyword, page, pageSize, reloadKey])

  useEffect(() => {
    if (subTab !== 'audit') return
    const controller = new AbortController()
    setLoadingAudit(true)
    setAuditError(null)
    void api
      .listStaffAudit({ page: auditPage, limit: 20 }, controller.signal)
      .then((res) => {
        if (controller.signal.aborted) return
        setAudits(res.items)
        setAuditTotal(res.total)
        setAuditTotalPages(res.total_pages)
      })
      .catch((err) => {
        if (!isAbortError(err)) {
          setAuditError(classifyApiError(err, bi('加载员工认证审计失败', 'Failed to load staff authentication audit logs')))
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoadingAudit(false)
      })
    return () => controller.abort()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [subTab, auditPage, reloadKey])

  const handleCreateStaff = async (e: React.FormEvent) => {
    e.preventDefault()
    const branches = newBranchesText
      .split(/[,，\s]+/)
      .map((s) => s.trim())
      .filter(Boolean)
    if (!newEmpNo.trim() || !newName.trim() || branches.length === 0) {
      toast.error(
        bi('请完整填写工号、姓名与至少一个授权门店', 'Please enter Employee ID, Name, and at least one authorized branch'),
      )
      return
    }
    setCreating(true)
    try {
      const res = await api.createStaffAccount({
        employee_no: newEmpNo.trim(),
        display_name: newName.trim(),
        role: newRole,
        branch_ids: branches,
        phone_last4: newPhone4.trim() || undefined,
        issue_activation_code: true,
      })
      toast.success(bi(`已预建待开通工号 ${res.employee_no}`, `Pre-provisioned pending account ${res.employee_no}`))
      setCreateOpen(false)
      setNewEmpNo('')
      setNewName('')
      setNewPhone4('')
      if (res.one_time_activation_code) {
        setCodeModal({
          employeeNo: res.employee_no,
          code: res.one_time_activation_code,
          expiresAt: res.activation_expires_at,
        })
      }
      setReloadKey((k) => k + 1)
    } catch (err) {
      toast.error(
        err instanceof ApiError
          ? isEn
            ? localizeClinicalText(err.message, 'en')
            : err.message
          : bi('新建员工账号失败', 'Failed to create staff account'),
      )
    } finally {
      setCreating(false)
    }
  }

  const handleSaveEdit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!editingItem) return
    const branches = editBranchesText
      .split(/[,，\s]+/)
      .map((s) => s.trim())
      .filter(Boolean)
    if (branches.length === 0) {
      toast.error(bi('至少保留一个授权门店', 'At least one authorized clinic branch is required'))
      return
    }
    setSavingEdit(true)
    try {
      const res = await api.updateStaffAccount(editingItem.staff_id, {
        role: editRole,
        branch_ids: branches,
      })
      toast.success(
        bi(
          `已更新 ${res.employee_no} 权限${res.revoked_sessions > 0 ? `，并已自动吊销 ${res.revoked_sessions} 个旧会话` : ''}`,
          `Updated access for ${res.employee_no}${res.revoked_sessions > 0 ? ` and revoked ${res.revoked_sessions} active session(s)` : ''}`,
        ),
      )
      setEditingItem(null)
      setReloadKey((k) => k + 1)
    } catch (err) {
      toast.error(
        err instanceof ApiError
          ? isEn
            ? localizeClinicalText(err.message, 'en')
            : err.message
          : bi('更新员工授权失败', 'Failed to update staff permissions'),
      )
    } finally {
      setSavingEdit(false)
    }
  }

  const handleToggleStatus = async (item: StaffAccountItem) => {
    const nextStatus = item.status === 'DISABLED' ? 'ACTIVE' : 'DISABLED'
    const isDisabling = nextStatus === 'DISABLED'
    if (
      !window.confirm(
        bi(
          `确定${isDisabling ? '停用' : '恢复'}工号 ${item.employee_no}（${item.display_name}）？停用后其所有活跃会话将立即失效。`,
          `${isDisabling ? 'Disable' : 'Restore'} account ${item.employee_no} (${localizePersonName(item.display_name, 'en')})? Disabling immediately invalidates all active sessions.`,
        ),
      )
    ) {
      return
    }
    try {
      await api.updateStaffAccount(item.staff_id, { status: nextStatus })
      toast.success(
        bi(
          `已${isDisabling ? '停用' : '恢复'}工号 ${item.employee_no}`,
          `${isDisabling ? 'Disabled' : 'Restored'} account ${item.employee_no}`,
        ),
      )
      setReloadKey((k) => k + 1)
    } catch (err) {
      toast.error(
        err instanceof ApiError
          ? isEn
            ? localizeClinicalText(err.message, 'en')
            : err.message
          : isDisabling
            ? bi('停用账号失败', 'Failed to disable account')
            : bi('恢复账号失败', 'Failed to restore account'),
      )
    }
  }

  const handleReissueCode = async (item: StaffAccountItem) => {
    if (
      !window.confirm(
        bi(
          `确定为工号 ${item.employee_no} 签发新的一次性开通码？旧未消费开通码将立即撤销${item.status === 'ACTIVE' ? '，且该账号需重新激活并踢出旧会话' : ''}。`,
          `Issue a new one-time activation code for ${item.employee_no}? Unused codes will be revoked${item.status === 'ACTIVE' ? ', and this account will require reactivation with active sessions terminated' : ''}.`,
        ),
      )
    ) {
      return
    }
    try {
      const res = await api.reissueStaffActivationCode(item.staff_id)
      setCodeModal({
        employeeNo: res.employee_no,
        code: res.one_time_activation_code,
        expiresAt: res.activation_expires_at,
      })
      setReloadKey((k) => k + 1)
    } catch (err) {
      toast.error(
        err instanceof ApiError
          ? isEn
            ? localizeClinicalText(err.message, 'en')
            : err.message
          : bi('重发开通码失败', 'Failed to reissue activation code'),
      )
    }
  }

  const handleRevokeSessions = async (item: StaffAccountItem) => {
    if (
      !window.confirm(
        bi(
          `确定强制吊销工号 ${item.employee_no} 的全部活跃会话？`,
          `Force-revoke all active sessions for ${item.employee_no}?`,
        ),
      )
    ) {
      return
    }
    try {
      const res = await api.revokeStaffSessions(item.staff_id)
      toast.success(
        bi(
          `已吊销 ${res.revoked_sessions} 个活跃会话（新授权版本 v${res.auth_version}）`,
          `Revoked ${res.revoked_sessions} active session(s) (Auth v${res.auth_version})`,
        ),
      )
      setReloadKey((k) => k + 1)
    } catch (err) {
      toast.error(
        err instanceof ApiError
          ? isEn
            ? localizeClinicalText(err.message, 'en')
            : err.message
          : bi('吊销会话失败', 'Failed to revoke sessions'),
      )
    }
  }

  const copyActivationCode = async (code: string) => {
    try {
      await navigator.clipboard.writeText(code)
      toast.success(bi('已复制一次性开通码', 'Copied one-time activation code'))
    } catch {
      toast.error(bi('剪贴板复制失败，请手动复制', 'Failed to copy to clipboard. Please copy manually.'))
    }
  }

  if (currentStaff.role !== 'ADMIN') {
    return (
      <div className="diag-panel p-8 text-center space-y-3">
        <ShieldAlert className="h-9 w-9 text-[#DC2626] mx-auto" />
        <h1 className="text-[18px] font-bold text-[#17253A]">
          {bi('仅机构管理员可访问员工管理', 'Staff Management is restricted to Institution Admins')}
        </h1>
        <button
          type="button"
          onClick={onBackToWorkbench}
          className="min-h-[44px] rounded-xl bg-[#0F766E] px-4 py-2 text-[14px] font-semibold text-white cursor-pointer"
        >
          {bi('返回工作台', 'Back to Workbench')}
        </button>
      </div>
    )
  }

  return (
    <div className="space-y-5 min-w-0">
      {/* 顶栏 */}
      <div className="flex flex-col xl:flex-row xl:items-center xl:justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-2.5">
            <h1 className="text-[22px] font-bold tracking-tight text-[#17253A]">
              {bi('员工与权限管理', 'Staff & Access Management')}
            </h1>
            <StatusBadge tone="info" label={bi(`机构 ${currentStaff.tenant_id}`, `Tenant ${currentStaff.tenant_id}`)} compact />
          </div>
          <p className="text-[14px] text-[#475569] mt-0.5">
            {bi(
              '维护员工工号、岗位角色与门店授权，签发/撤销 24 小时一次性开通码、停用账号、强制吊销会话并审计追溯',
              'Manage staff IDs, roles, and clinic access; issue/revoke 24h activation codes, disable accounts, terminate sessions, and audit activity.',
            )}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5 shrink-0">
          <div className="mac-segmented" role="tablist">
            <button
              type="button"
              role="tab"
              data-active={subTab === 'accounts'}
              onClick={() => setSubTab('accounts')}
              className="mac-segmented-item"
            >
              <Users className="h-4 w-4" />
              <span>{bi(`员工账号 (${total})`, `Staff Accounts (${total})`)}</span>
            </button>
            <button
              type="button"
              role="tab"
              data-active={subTab === 'audit'}
              onClick={() => setSubTab('audit')}
              className="mac-segmented-item"
            >
              <ShieldCheck className="h-4 w-4" />
              <span>{bi('认证与授权审计', 'Auth & Access Audit')}</span>
            </button>
          </div>

          <button
            type="button"
            onClick={() => setCreateOpen(true)}
            className="min-h-[44px] inline-flex items-center gap-1.5 rounded-xl bg-[#0F766E] px-4 py-2 text-[14px] font-semibold text-white hover:bg-[#115E59] cursor-pointer"
          >
            <Plus className="h-4 w-4" />
            <span>{bi('新增员工并签发开通码', 'Add Staff & Issue Code')}</span>
          </button>

          <button
            type="button"
            onClick={onBackToWorkbench}
            className="min-h-[44px] inline-flex items-center gap-1.5 rounded-xl border border-[#D9E3EC] bg-white px-3.5 py-2 text-[14px] font-semibold text-[#17253A] hover:border-[#0F766E] cursor-pointer"
          >
            <ArrowLeft className="h-4 w-4" />
            <span>{bi('返回工作台', 'Back to Workbench')}</span>
          </button>
        </div>
      </div>

      {subTab === 'accounts' ? (
        <>
          {/* 筛选栏 */}
          <section className="diag-panel p-4 grid grid-cols-1 md:grid-cols-12 gap-3 items-center">
            <div className="relative md:col-span-6">
              <Search className="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 h-4 w-4 text-slate-400" />
              <input
                type="text"
                value={keyword}
                onChange={(e) => {
                  setKeyword(e.target.value)
                  setPage(1)
                }}
                placeholder={bi('按工号（如 DOC-0016）或姓名检索…', 'Search by Employee ID (e.g., DOC-0016) or name…')}
                className="w-full min-h-[44px] rounded-xl border border-[#D9E3EC] bg-white pl-10 pr-3.5 py-2 text-[14px] text-[#17253A]"
              />
            </div>
            <div className="md:col-span-3">
              <select
                aria-label={bi('筛选岗位角色', 'Filter by role')}
                value={roleFilter}
                onChange={(e) => {
                  setRoleFilter(e.target.value)
                  setPage(1)
                }}
                className="w-full min-h-[44px] rounded-xl border border-[#D9E3EC] bg-white px-3 py-2 text-[14px] text-[#17253A]"
              >
                <option value="ALL">{bi('全部岗位角色', 'All Roles')}</option>
                {roleOptions.map((r) => (
                  <option key={r.value} value={r.value}>
                    {r.label}
                  </option>
                ))}
              </select>
            </div>
            <div className="md:col-span-3">
              <select
                aria-label={bi('筛选账号状态', 'Filter by status')}
                value={statusFilter}
                onChange={(e) => {
                  setStatusFilter(e.target.value)
                  setPage(1)
                }}
                className="w-full min-h-[44px] rounded-xl border border-[#D9E3EC] bg-white px-3 py-2 text-[14px] text-[#17253A]"
              >
                <option value="ALL">{bi('全部账号状态', 'All Statuses')}</option>
                <option value="ACTIVE">{bi('已激活', 'Active')}</option>
                <option value="PENDING">{bi('待开通', 'Pending Activation')}</option>
                <option value="DISABLED">{bi('已停用', 'Disabled')}</option>
              </select>
            </div>
          </section>

          {error ? (
            <ServiceStateBanner error={error} onRetry={() => setReloadKey((k) => k + 1)} retrying={loading} />
          ) : loading ? (
            <div className="diag-panel p-10 text-center text-[14px] text-[#475569]">
              {bi('正在加载机构员工清单…', 'Loading staff directory…')}
            </div>
          ) : (
            <section className="diag-panel overflow-hidden">
              <div className="overflow-x-auto">
                <table className="w-full text-left border-collapse text-[14px]">
                  <thead>
                    <tr className="border-b border-[#D9E3EC] bg-[#F2F6F8] text-[12px] font-semibold text-[#475569]">
                      <th className="py-3 px-4">{bi('工号与姓名', 'Employee ID & Name')}</th>
                      <th className="py-3 px-4">{bi('岗位角色', 'Role')}</th>
                      <th className="py-3 px-4">{bi('授权门店', 'Authorized Clinics')}</th>
                      <th className="py-3 px-4">{bi('账号状态', 'Status')}</th>
                      <th className="py-3 px-4">{bi('活跃会话 / 版本', 'Sessions / Auth Ver.')}</th>
                      <th className="py-3 px-4 text-right">{bi('管理操作', 'Actions')}</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#D9E3EC]/70">
                    {items.map((item) => {
                      const sb = statusBadge(item.status, locale)
                      const isSelf = item.staff_id === currentStaff.staff_id
                      return (
                        <tr key={item.staff_id} className="hover:bg-[#F2F6F8]/50">
                          <td className="py-3 px-4">
                            <div className="flex items-center gap-2">
                              <span className="font-mono font-bold text-[#17253A]">{item.employee_no}</span>
                              {isSelf && <StatusBadge tone="info" label={bi('当前账号', 'Current')} compact />}
                            </div>
                            <div className="text-[13px] text-[#475569] mt-0.5">
                              {localizePersonName(item.display_name, locale)}
                            </div>
                          </td>
                          <td className="py-3 px-4 whitespace-nowrap text-[13px] font-semibold text-[#0F766E]">
                            {getRoleLabel(item.role, locale)}
                          </td>
                          <td className="py-3 px-4 text-[13px] text-[#17253A]">
                            {item.authorized_branches.map((b) => localizeBranchName(b, locale)).join(', ') ||
                              bi('未分配', 'Unassigned')}
                          </td>
                          <td className="py-3 px-4 whitespace-nowrap">
                            <StatusBadge tone={sb.tone} label={sb.label} compact />
                          </td>
                          <td className="py-3 px-4 whitespace-nowrap font-mono text-[13px] text-[#475569] tabular-nums">
                            {bi(
                              `${item.active_sessions_count} 会话 · v${item.auth_version}`,
                              `${item.active_sessions_count} session(s) · v${item.auth_version}`,
                            )}
                          </td>
                          <td className="py-3 px-4 text-right whitespace-nowrap">
                            <div className="inline-flex items-center gap-1.5">
                              <button
                                type="button"
                                onClick={() => {
                                  setEditingItem(item)
                                  setEditRole(item.role as typeof editRole)
                                  setEditBranchesText(item.authorized_branches.join(', '))
                                }}
                                className="rounded-lg border border-[#D9E3EC] bg-white px-2.5 py-1.5 text-[12px] font-semibold text-[#17253A] hover:border-[#0F766E] cursor-pointer"
                              >
                                {bi('调岗/门店', 'Edit Access')}
                              </button>
                              <button
                                type="button"
                                onClick={() => void handleReissueCode(item)}
                                disabled={item.status === 'DISABLED'}
                                className="rounded-lg border border-[#D9E3EC] bg-white px-2.5 py-1.5 text-[12px] font-semibold text-[#0F766E] hover:border-[#0F766E] disabled:opacity-40 cursor-pointer"
                              >
                                {bi('发开通码', 'Issue Code')}
                              </button>
                              <button
                                type="button"
                                onClick={() => void handleRevokeSessions(item)}
                                className="rounded-lg border border-[#D9E3EC] bg-white px-2.5 py-1.5 text-[12px] font-semibold text-[#B45309] hover:border-[#F59E0B] cursor-pointer"
                                title={bi('吊销全部会话', 'Revoke all active sessions')}
                              >
                                <LogOut className="h-3.5 w-3.5 inline mr-0.5" />
                                {bi('踢下线', 'Sign Out')}
                              </button>
                              {!isSelf && (
                                <button
                                  type="button"
                                  onClick={() => void handleToggleStatus(item)}
                                  className={cn(
                                    'rounded-lg border px-2.5 py-1.5 text-[12px] font-semibold cursor-pointer',
                                    item.status === 'DISABLED'
                                      ? 'border-[#A7F3D0] bg-[#ECFDF5] text-[#047857]'
                                      : 'border-[#FCA5A5] bg-[#FEF2F2] text-[#DC2626]',
                                  )}
                                >
                                  {item.status === 'DISABLED' ? (
                                    <>
                                      <UserCheck className="h-3.5 w-3.5 inline mr-0.5" />
                                      {bi('恢复', 'Restore')}
                                    </>
                                  ) : (
                                    <>
                                      <UserMinus className="h-3.5 w-3.5 inline mr-0.5" />
                                      {bi('停用', 'Disable')}
                                    </>
                                  )}
                                </button>
                              )}
                            </div>
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            </section>
          )}

          {total > 0 && (
            <Pagination
              page={page}
              pageSize={pageSize}
              total={total}
              totalPages={totalPages}
              pageSizeOptions={[10, 20, 50]}
              onPageChange={setPage}
              onPageSizeChange={(s) => {
                setPageSize(s)
                setPage(1)
              }}
            />
          )}
        </>
      ) : (
        <section className="diag-panel overflow-hidden">
          {auditError ? (
            <div className="p-4">
              <ServiceStateBanner error={auditError} onRetry={() => setReloadKey((k) => k + 1)} retrying={loadingAudit} />
            </div>
          ) : loadingAudit ? (
            <div className="p-10 text-center text-[14px] text-[#475569]">
              {bi('正在加载员工认证与授权审计日志…', 'Loading staff authentication & access audit logs…')}
            </div>
          ) : (
            <>
              <div className="overflow-x-auto">
                <table className="w-full text-left border-collapse text-[13px]">
                  <thead>
                    <tr className="border-b border-[#D9E3EC] bg-[#F2F6F8] text-[12px] font-semibold text-[#475569]">
                      <th className="py-3 px-4">{bi('时间', 'Time')}</th>
                      <th className="py-3 px-4">{bi('动作', 'Action')}</th>
                      <th className="py-3 px-4">{bi('目标工号', 'Target ID')}</th>
                      <th className="py-3 px-4">{bi('操作人', 'Actor')}</th>
                      <th className="py-3 px-4">{bi('门店', 'Clinic')}</th>
                      <th className="py-3 px-4">{bi('结果', 'Result')}</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#D9E3EC]/70">
                    {audits.map((a) => (
                      <tr key={a.audit_id}>
                        <td className="py-2.5 px-4 font-mono text-[12px] text-[#475569] whitespace-nowrap tabular-nums">
                          {a.created_at ? formatDateTime(a.created_at, locale) : '—'}
                        </td>
                        <td className="py-2.5 px-4 font-mono font-semibold text-[#17253A] whitespace-nowrap">{a.action}</td>
                        <td className="py-2.5 px-4 font-mono text-[#17253A]">{a.employee_no || a.target_ref || '—'}</td>
                        <td className="py-2.5 px-4 font-mono text-[#475569]">{a.actor_employee_no || '—'}</td>
                        <td className="py-2.5 px-4 text-[#475569]">
                          {a.branch_id ? localizeBranchName(a.branch_id, locale) : '—'}
                        </td>
                        <td className="py-2.5 px-4 whitespace-nowrap">
                          <StatusBadge
                            tone={a.decision === 'ALLOW' || a.decision === 'SUCCESS' ? 'verified' : 'conflict'}
                            label={formatAuditDecision(a.decision, locale)}
                            compact
                          />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {auditTotal > 0 && (
                <div className="p-3 border-t border-[#D9E3EC]">
                  <Pagination
                    page={auditPage}
                    pageSize={20}
                    total={auditTotal}
                    totalPages={auditTotalPages}
                    pageSizeOptions={[20]}
                    onPageChange={setAuditPage}
                    onPageSizeChange={() => {}}
                  />
                </div>
              )}
            </>
          )}
        </section>
      )}

      {/* 新建员工弹窗 */}
      <FloatingModal
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        title={bi('新增待开通员工并签发 24 小时开通码', 'Add Pending Staff & Issue 24h Activation Code')}
        subtitle={bi(
          '新账号初始为待开通状态，须由员工本人凭工号与一次性开通码完成激活',
          'New accounts start as Pending and must be activated by the staff member using their Employee ID and one-time code.',
        )}
        maxWidthClass="max-w-[520px]"
      >
        <form onSubmit={handleCreateStaff} className="space-y-4">
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <label className="block">
              <span className="text-[13px] font-semibold text-[#17253A]">
                {bi('员工工号（同机构唯一）', 'Employee ID (Unique per Tenant)')}
              </span>
              <input
                type="text"
                required
                value={newEmpNo}
                onChange={(e) => setNewEmpNo(e.target.value)}
                placeholder={bi('例：DOC-0029', 'e.g., DOC-0029')}
                className="mt-1 w-full min-h-[44px] rounded-xl border border-[#D9E3EC] px-3 py-2 font-mono text-[14px]"
              />
            </label>
            <label className="block">
              <span className="text-[13px] font-semibold text-[#17253A]">{bi('员工姓名', 'Staff Name')}</span>
              <input
                type="text"
                required
                value={newName}
                onChange={(e) => setNewName(e.target.value)}
                placeholder={bi('例：张敏', 'e.g., Min Zhang')}
                className="mt-1 w-full min-h-[44px] rounded-xl border border-[#D9E3EC] px-3 py-2 text-[14px]"
              />
            </label>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <label className="block">
              <span className="text-[13px] font-semibold text-[#17253A]">{bi('岗位角色', 'Role')}</span>
              <select
                value={newRole}
                onChange={(e) => setNewRole(e.target.value as typeof newRole)}
                className="mt-1 w-full min-h-[44px] rounded-xl border border-[#D9E3EC] bg-white px-3 py-2 text-[14px]"
              >
                {roleOptions.map((r) => (
                  <option key={r.value} value={r.value}>
                    {r.label}
                  </option>
                ))}
              </select>
            </label>
            <label className="block">
              <span className="text-[13px] font-semibold text-[#17253A]">
                {bi('预留手机后 4 位（选填）', 'Phone Last 4 Digits (Optional)')}
              </span>
              <input
                type="text"
                maxLength={4}
                value={newPhone4}
                onChange={(e) => setNewPhone4(e.target.value)}
                placeholder={bi('用于首次开通核对', 'Used for first-time activation check')}
                className="mt-1 w-full min-h-[44px] rounded-xl border border-[#D9E3EC] px-3 py-2 font-mono text-[14px]"
              />
            </label>
          </div>

          <label className="block">
            <span className="text-[13px] font-semibold text-[#17253A]">
              {bi('授权门店（多个用逗号分隔）', 'Authorized Clinics (comma-separated)')}
            </span>
            <input
              type="text"
              required
              value={newBranchesText}
              onChange={(e) => setNewBranchesText(e.target.value)}
              className="mt-1 w-full min-h-[44px] rounded-xl border border-[#D9E3EC] px-3 py-2 font-mono text-[14px]"
            />
          </label>

          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={() => setCreateOpen(false)}
              className="min-h-[44px] rounded-xl border border-[#D9E3EC] px-4 py-2 text-[14px] font-semibold text-[#475569] cursor-pointer"
            >
              {bi('取消', 'Cancel')}
            </button>
            <button
              type="submit"
              disabled={creating}
              className="min-h-[44px] rounded-xl bg-[#0F766E] px-5 py-2 text-[14px] font-semibold text-white hover:bg-[#115E59] disabled:opacity-50 cursor-pointer"
            >
              {creating ? bi('创建中…', 'Creating…') : bi('创建并签发开通码', 'Create & Issue Code')}
            </button>
          </div>
        </form>
      </FloatingModal>

      {/* 编辑角色与门店弹窗 */}
      <FloatingModal
        open={Boolean(editingItem)}
        onClose={() => setEditingItem(null)}
        title={bi(`调整员工权限 · ${editingItem?.employee_no || ''}`, `Edit Staff Access · ${editingItem?.employee_no || ''}`)}
        subtitle={bi(
          '角色或授权门店变更后，系统将自动递增授权版本并令该员工旧会话立即失效',
          'Changing role or clinic scope automatically increments auth version and invalidates existing sessions.',
        )}
        maxWidthClass="max-w-[480px]"
      >
        <form onSubmit={handleSaveEdit} className="space-y-4">
          <label className="block">
            <span className="text-[13px] font-semibold text-[#17253A]">{bi('岗位角色', 'Role')}</span>
            <select
              value={editRole}
              onChange={(e) => setEditRole(e.target.value as typeof editRole)}
              className="mt-1 w-full min-h-[44px] rounded-xl border border-[#D9E3EC] bg-white px-3 py-2 text-[14px]"
            >
              {roleOptions.map((r) => (
                <option key={r.value} value={r.value}>
                  {r.label}
                </option>
              ))}
            </select>
          </label>
          <label className="block">
            <span className="text-[13px] font-semibold text-[#17253A]">
              {bi('授权门店（多个用逗号分隔）', 'Authorized Clinics (comma-separated)')}
            </span>
            <input
              type="text"
              required
              value={editBranchesText}
              onChange={(e) => setEditBranchesText(e.target.value)}
              className="mt-1 w-full min-h-[44px] rounded-xl border border-[#D9E3EC] px-3 py-2 font-mono text-[14px]"
            />
          </label>
          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={() => setEditingItem(null)}
              className="min-h-[44px] rounded-xl border border-[#D9E3EC] px-4 py-2 text-[14px] font-semibold text-[#475569] cursor-pointer"
            >
              {bi('取消', 'Cancel')}
            </button>
            <button
              type="submit"
              disabled={savingEdit}
              className="min-h-[44px] rounded-xl bg-[#0F766E] px-5 py-2 text-[14px] font-semibold text-white hover:bg-[#115E59] disabled:opacity-50 cursor-pointer"
            >
              {savingEdit ? bi('保存中…', 'Saving…') : bi('保存并刷新授权', 'Save & Refresh Access')}
            </button>
          </div>
        </form>
      </FloatingModal>

      {/* 一次性开通码明文展示弹窗（关闭后服务端仅存 SHA-256 摘要，不可再查明文） */}
      <FloatingModal
        open={Boolean(codeModal)}
        onClose={() => setCodeModal(null)}
        title={bi(`一次性开通码 · ${codeModal?.employeeNo || ''}`, `One-Time Activation Code · ${codeModal?.employeeNo || ''}`)}
        subtitle={bi(
          '服务端仅保存摘要，明文开通码仅展示本次，请通过机构可信渠道交付员工本人',
          'Only a hash is stored server-side. Plaintext is shown once — deliver via a trusted internal channel.',
        )}
        maxWidthClass="max-w-[460px]"
      >
        {codeModal && (
          <div className="space-y-4">
            <div className="rounded-xl border border-[#0F766E]/40 bg-[#ECFDF5] p-4 flex items-center justify-between gap-3">
              <div className="flex items-center gap-2.5">
                <KeyRound className="h-5 w-5 text-[#0F766E] shrink-0" />
                <code className="font-mono text-[20px] font-bold tracking-wider text-[#17253A]">{codeModal.code}</code>
              </div>
              <button
                type="button"
                onClick={() => void copyActivationCode(codeModal.code)}
                className="inline-flex items-center gap-1 rounded-lg bg-[#0F766E] px-3 py-1.5 text-[13px] font-semibold text-white hover:bg-[#115E59] cursor-pointer"
              >
                <Copy className="h-3.5 w-3.5" />
                <span>{bi('复制', 'Copy')}</span>
              </button>
            </div>
            <p className="text-[13px] text-[#475569]">
              {isEn ? (
                <>
                  Valid until: {codeModal.expiresAt ? formatDateTime(codeModal.expiresAt, 'en') : 'within 24 hours'}. Invalidated
                  immediately after the staff member activates at{' '}
                  <code className="font-mono text-[#17253A]">/staff/activate</code>.
                </>
              ) : (
                <>
                  有效期至：{codeModal.expiresAt ? formatDateTime(codeModal.expiresAt, 'zh') : '24 小时内有效'}。员工访问{' '}
                  <code className="font-mono text-[#17253A]">/staff/activate</code> 凭工号与本开通码激活后立即失效。
                </>
              )}
            </p>
            <div className="flex justify-end">
              <button
                type="button"
                onClick={() => setCodeModal(null)}
                className="min-h-[44px] rounded-xl bg-[#0F766E] px-5 py-2 text-[14px] font-semibold text-white cursor-pointer"
              >
                {bi('我已记录，关闭', 'I Have Saved It, Close')}
              </button>
            </div>
          </div>
        )}
      </FloatingModal>
    </div>
  )
}
