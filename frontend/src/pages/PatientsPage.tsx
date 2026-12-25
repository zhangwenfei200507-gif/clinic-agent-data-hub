import { useCallback, useEffect, useRef, useState } from 'react'
import { Drawer } from 'vaul'
import { AlertTriangle, Bot, ChevronDown, ChevronRight, Copy, FileClock, Fingerprint, Link2, MapPin, Search, ShieldAlert, ShieldCheck, Sparkles, UserCheck, Users, X } from 'lucide-react'
import { toast } from 'sonner'
import { api, ApiError, isAbortError } from '../lib/api'
import { useHubTheme } from '../lib/utils'
import { classifyApiError, type RequestErrorInfo } from '../lib/api'
import { cn, formatDateTime } from '../lib/utils'
import type { OperatorSession, PatientAccessPolicy, PatientDetailResponse, PatientDirectoryItem } from '../types/api'
import { DentalTwinStudio } from '../components/dental3d/DentalTwinStudio'
import type { DentalTwinData } from '../components/dental3d/types'
import { Pagination } from '../components/Pagination'
import { ServiceStateBanner } from '../components/StatusBadge'
import { StatusBadge, getVerificationBadgeProps } from '../components/StatusBadge'

import { clinicalLabel, clinicalText } from '../lib/utils'
export type PatientDetailTab = 'dental3d' | 'overview' | 'visits' | 'alerts'

interface PatientsPageProps {
  session: OperatorSession
  diagnosticsEnabled?: boolean
  selectedPatientId: string | null
  detailTab: PatientDetailTab
  branchFilter: string
  stageFilter: string
  searchQuery: string
  onFiltersChange: (patch: { branch?: string; stage?: string; q?: string }) => void
  onOpenPatient: (patientId: string | null, tab?: PatientDetailTab, historyMode?: 'push' | 'replace') => void
  onDebugInDiagnostics?: (patientId: string) => void
}

const STAGE_OPTIONS: { value: string; label: string }[] = [
  { value: 'ALL', label: '全部就诊状态' },
  { value: 'ACTIVE_PATIENT', label: '在诊' },
  { value: 'LEAD', label: '初诊/随访线索' },
  { value: 'DORMANT', label: '休眠待唤醒' },
  { value: 'ARCHIVED', label: '已归档' },
]

function formatLifecycleLabel(stage: string): { label: string; tone: 'verified' | 'info' | 'pending' | 'neutral' } {
  const s = (stage || '').toUpperCase()
  if (s === 'ACTIVE_PATIENT' || s === 'ACTIVE') return { label: '在诊', tone: 'verified' }
  if (s === 'LEAD') return { label: '随访', tone: 'info' }
  if (s === 'DORMANT') return { label: '休眠', tone: 'pending' }
  if (s === 'ARCHIVED') return { label: '归档', tone: 'neutral' }
  return { label: stage || '未知', tone: 'neutral' }
}

function formatVisitDate(dateStr: string | null): string {
  if (!dateStr) return '暂无就诊'
  const parts = dateStr.split('-')
  if (parts.length === 3) {
    return `${parts[0]}-${parts[1]}-${parts[2]}`
  }
  return dateStr
}

function formatGender(gender: string | null): string {
  if (gender === 'MALE') return '男'
  if (gender === 'FEMALE') return '女'
  return '性别未知'
}

function formatIdentityModeBadge(mode: PatientAccessPolicy['identity_mode']) {
  if (mode === 'FULL_NAME') {
    return { label: '医护授权视图 · 完整姓名', tone: 'verified' as const }
  }
  if (mode === 'MASKED_NAME') {
    return { label: '分诊受限视图 · 脱敏姓名', tone: 'info' as const }
  }
  return { label: '治理脱敏视图 · 脱敏编号', tone: 'neutral' as const }
}

function renderRecordLabel(item: unknown): string {
  if (typeof item === 'string') return clinicalText(item) || item
  if (item && typeof item === 'object') {
    const obj = item as Record<string, unknown>
    if (typeof obj.summary === 'string' && obj.summary.trim()) {
      return clinicalText(obj.summary.trim()) || obj.summary.trim()
    }
    const primary =
      obj.substance ||
      obj.name ||
      obj.condition ||
      obj.title ||
      obj.label ||
      obj.alert ||
      obj.message ||
      obj.plan ||
      obj.procedure ||
      obj.code
    const detail = obj.severity || obj.detail || obj.note || obj.status || obj.description
    const fmt = (v: unknown) => {
      const s = String(v).trim()
      return clinicalText(clinicalLabel(s)) || s
    }
    if (primary && detail) return `${fmt(primary)}（${fmt(detail)}）`
    if (primary) return fmt(primary)
    return JSON.stringify(obj)
  }
  return String(item)
}

export function PatientsPage({
  session,
  diagnosticsEnabled = false,
  selectedPatientId,
  detailTab,
  branchFilter,
  stageFilter,
  searchQuery,
  onFiltersChange,
  onOpenPatient,
  onDebugInDiagnostics,
}: PatientsPageProps) {
  const sessionKey = `${session.tenantId}|${session.branchId}|${session.operatorId}|${session.operatorRole}|${session.apiKey}|${session.bearerToken}`

  // 本地输入框与 URL q 保持同步（带防抖）
  const [inputKeyword, setInputKeyword] = useState(searchQuery)
  useEffect(() => {
    setInputKeyword(searchQuery)
  }, [searchQuery])

  useEffect(() => {
    const trimmed = inputKeyword.trim()
    if (trimmed === searchQuery) return
    const timer = window.setTimeout(() => {
      onFiltersChange({ q: trimmed })
    }, 260)
    return () => window.clearTimeout(timer)
  }, [inputKeyword, searchQuery, onFiltersChange])

  // 目录分页与结果状态
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(20)
  const [total, setTotal] = useState(0)
  const [totalPages, setTotalPages] = useState(1)
  const [items, setItems] = useState<PatientDirectoryItem[]>([])
  const [accessPolicy, setAccessPolicy] = useState<PatientAccessPolicy | null>(null)
  const [availableBranches, setAvailableBranches] = useState<string[]>([])
  const [loadingList, setLoadingList] = useState(false)
  const [listError, setListError] = useState<RequestErrorInfo | null>(null)
  const [listReloadKey, setListReloadKey] = useState(0)
  const listSeqRef = useRef(0)
  const listAbortRef = useRef<AbortController | null>(null)

  // 单患者详情状态
  const [detail, setDetail] = useState<PatientDetailResponse | null>(null)
  const [loadingDetail, setLoadingDetail] = useState(false)
  const [detailError, setDetailError] = useState<RequestErrorInfo | null>(null)
  const [detailNotFound, setDetailNotFound] = useState(false)
  const [detailReloadKey, setDetailReloadKey] = useState(0)
  const [showTechnical, setShowTechnical] = useState(false)
  const [dentalTwin, setDentalTwin] = useState<DentalTwinData | null>(null)
  const [loadingTwin, setLoadingTwin] = useState(false)
  const [savingTwin, setSavingTwin] = useState(false)
  const [hubTheme] = useHubTheme()
  const detailSeqRef = useRef(0)
  const detailAbortRef = useRef<AbortController | null>(null)

  // 切换登录身份/门店/租户：立即中止在途请求并清空旧查询结果与详情，杜绝迟到响应污染新身份页面
  useEffect(() => {
    listSeqRef.current += 1
    detailSeqRef.current += 1
    listAbortRef.current?.abort()
    detailAbortRef.current?.abort()
    setItems([])
    setTotal(0)
    setTotalPages(1)
    setAccessPolicy(null)
    setAvailableBranches([])
    setListError(null)
    setDetail(null)
    setDetailError(null)
    setDetailNotFound(false)
    setPage(1)
  }, [sessionKey])

  // 筛选条件改变时回到第 1 页
  useEffect(() => {
    setPage(1)
  }, [branchFilter, stageFilter, searchQuery])

  // 加载轻量患者目录
  useEffect(() => {
    listAbortRef.current?.abort()
    const controller = new AbortController()
    listAbortRef.current = controller
    const seq = ++listSeqRef.current
    setLoadingList(true)
    setListError(null)

    const run = async () => {
      try {
        const res = await api.listPatients(
          session,
          {
            branchId: branchFilter && branchFilter !== 'ALL' ? branchFilter : undefined,
            lifecycleStage: stageFilter && stageFilter !== 'ALL' ? stageFilter : undefined,
            keyword: searchQuery || undefined,
            page,
            limit: pageSize,
          },
          controller.signal,
        )
        if (controller.signal.aborted || seq !== listSeqRef.current) return
        setItems(res.items)
        setTotal(res.total)
        setTotalPages(res.total_pages)
        setAccessPolicy(res.access_policy)
        setAvailableBranches(res.available_branches || [])
      } catch (err) {
        if (!isAbortError(err) && seq === listSeqRef.current) {
          setItems([])
          setTotal(0)
          setListError(classifyApiError(err, '加载患者档案目录失败'))
        }
      } finally {
        if (seq === listSeqRef.current) setLoadingList(false)
      }
    }
    void run()
    return () => controller.abort()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sessionKey, branchFilter, stageFilter, searchQuery, page, pageSize, listReloadKey])

  // 按对象和用途授权加载单患者详情（URL 驱动，支持直接链接打开与刷新恢复）
  useEffect(() => {
    detailAbortRef.current?.abort()
    if (!selectedPatientId) {
      setDetail(null)
      setDentalTwin(null)
      setDetailError(null)
      setDetailNotFound(false)
      setLoadingDetail(false)
      setLoadingTwin(false)
      return
    }

    const controller = new AbortController()
    detailAbortRef.current = controller
    const seq = ++detailSeqRef.current
    setLoadingDetail(true)
    setLoadingTwin(true)
    setDetail(null)
    setDentalTwin(null)
    setDetailError(null)
    setDetailNotFound(false)

    const run = async () => {
      try {
        const [res, twinRes] = await Promise.all([
          api.getPatientDetail(session, selectedPatientId, controller.signal),
          api.getPatientDentalTwin(session, selectedPatientId, controller.signal).catch(() => null),
        ])
        if (controller.signal.aborted || seq !== detailSeqRef.current) return
        if (res.identity.patient_uuid !== selectedPatientId) return
        setDetail(res)
        setDentalTwin(twinRes?.dental_twin ?? null)
      } catch (err) {
        if (isAbortError(err) || seq !== detailSeqRef.current) return
        if (err instanceof ApiError && err.status === 404) {
          setDetailNotFound(true)
          setDetailError(null)
        } else {
          setDetailError(classifyApiError(err, '加载患者档案详情失败'))
        }
      } finally {
        if (seq === detailSeqRef.current) {
          setLoadingDetail(false)
          setLoadingTwin(false)
        }
      }
    }
    void run()
    return () => controller.abort()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sessionKey, selectedPatientId, detailReloadKey])

  const copyText = useCallback(async (text: string, label: string) => {
    try {
      await navigator.clipboard.writeText(text)
      toast.success(`已复制${label}`)
    } catch {
      toast.error('复制失败，请手动复制')
    }
  }, [])

  const allowNameSearch = accessPolicy
    ? accessPolicy.allow_name_search
    : session.operatorRole === 'DOCTOR' ||
      session.operatorRole === 'NURSE' ||
      session.operatorRole === 'FRONT_DESK' ||
      session.operatorRole === 'CONSULTANT'

  const branchLocked = accessPolicy?.branch_scope === 'BOUND'
  const effectiveBranches = availableBranches.length > 0 ? availableBranches : [session.branchId]
  const modeBadge = accessPolicy ? formatIdentityModeBadge(accessPolicy.identity_mode) : null

  return (
    <div className="space-y-5 min-w-0">
      {/* 顶部标题与当前身份策略指示 */}
      <div className="flex flex-col xl:flex-row xl:items-center xl:justify-between gap-3 min-w-0">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2.5">
            <h1 className="text-[20px] font-bold tracking-tight text-slate-900">患者档案</h1>
            {modeBadge && <StatusBadge tone={modeBadge.tone} label={modeBadge.label} compact />}
          </div>
          <p className="text-[14px] text-slate-600 mt-1">
            {accessPolicy?.policy_note ||
              '目录仅返回识别患者与分诊所需字段；临床概览、就诊记录与警示明细按对象和用途授权后加载'}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2 text-[13px] text-slate-600 shrink-0">
          <span className="inline-flex items-center gap-1.5 rounded-full border border-slate-200 bg-white px-3 py-1">
            <MapPin className="h-3.5 w-3.5 text-[#0D9488]" />
            <span>{branchLocked ? `授权门店：${clinicalLabel(session.branchId)}` : `当前租户全门店可见`}</span>
          </span>
          <span className="inline-flex items-center gap-1.5 rounded-full border border-slate-200 bg-white px-3 py-1 tabular-nums">
            <Users className="h-3.5 w-3.5 text-[#0369A1]" />
            <span>共 {total} 位患者</span>
          </span>
        </div>
      </div>

      {/* 顶部筛选栏：[搜索姓名或病历号] [门店] [就诊状态] */}
      <section className="mac-card p-4 space-y-3 min-w-0">
        <div className="grid grid-cols-1 md:grid-cols-12 gap-3 items-center">
          <div className="relative md:col-span-6 min-w-0">
            <Search className="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 h-4 w-4 text-slate-500" />
            <input
              type="text"
              value={inputKeyword}
              onChange={(e) => setInputKeyword(e.target.value)}
              aria-label={allowNameSearch ? '搜索姓名或病历号' : '搜索脱敏编号或病历号'}
              placeholder={
                allowNameSearch
                  ? '搜索患者姓名、病历号或尾号（如 0251、VP-001）…'
                  : '数据治理视图：按脱敏编号、病历号或尾号查找（如 VP-001、PT-）…'
              }
              className="w-full rounded-xl border border-slate-300 bg-white pl-10 pr-9 py-2.5 text-[14px] text-slate-900 placeholder:text-slate-500 focus:border-[#0D9488] focus:outline-none"
            />
            {inputKeyword && (
              <button
                type="button"
                onClick={() => {
                  setInputKeyword('')
                  onFiltersChange({ q: '' })
                }}
                aria-label="清空搜索词"
                className="absolute right-2.5 top-1/2 -translate-y-1/2 rounded-md p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700 cursor-pointer"
              >
                <X className="h-4 w-4" />
              </button>
            )}
          </div>

          <div className="md:col-span-3 min-w-0">
            <select
              aria-label="筛选门店"
              value={branchLocked ? session.branchId : branchFilter || 'ALL'}
              disabled={branchLocked}
              onChange={(e) => onFiltersChange({ branch: e.target.value })}
              className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2.5 text-[14px] text-slate-900 disabled:bg-slate-100 disabled:text-slate-600"
            >
              {!branchLocked && <option value="ALL">全部授权门店</option>}
              {effectiveBranches.map((br) => (
                <option key={br} value={br}>
                  {clinicalLabel(br)}
                </option>
              ))}
            </select>
          </div>

          <div className="md:col-span-3 min-w-0">
            <select
              aria-label="筛选就诊状态"
              value={stageFilter || 'ALL'}
              onChange={(e) => onFiltersChange({ stage: e.target.value })}
              className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2.5 text-[14px] text-slate-900"
            >
              {STAGE_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </div>
        </div>

        {(branchFilter !== 'ALL' || stageFilter !== 'ALL' || searchQuery) && (
          <div className="flex flex-wrap items-center justify-between gap-2 pt-1 text-[13px] text-slate-600">
            <div className="flex flex-wrap items-center gap-2">
              <span>当前筛选：</span>
              {searchQuery && (
                <span className="rounded-full bg-slate-100 px-2.5 py-0.5 font-medium text-slate-800">
                  检索词已应用
                </span>
              )}
              {branchFilter !== 'ALL' && (
                <span className="rounded-full bg-slate-100 px-2.5 py-0.5 font-mono text-slate-800">{clinicalLabel(branchFilter)}</span>
              )}
              {stageFilter !== 'ALL' && (
                <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-slate-800">
                  {STAGE_OPTIONS.find((s) => s.value === stageFilter)?.label || stageFilter}
                </span>
              )}
            </div>
            <button
              type="button"
              onClick={() => {
                setInputKeyword('')
                onFiltersChange({ branch: 'ALL', stage: 'ALL', q: '' })
              }}
              className="text-[13px] font-medium text-[#0F766E] hover:underline cursor-pointer"
            >
              重置筛选
            </button>
          </div>
        )}
      </section>

      {/* 患者目录内容区：错误 / 加载 / 无匹配 / 桌面紧凑表格 + 移动两行列表 */}
      {listError ? (
        <ServiceStateBanner
          error={listError}
          title="患者档案目录不可用"
          onRetry={() => setListReloadKey((k) => k + 1)}
          retrying={loadingList}
        />
      ) : loadingList ? (
        <div className="mac-card p-10 text-center text-[14px] text-slate-600">正在按授权范围加载患者目录…</div>
      ) : items.length === 0 ? (
        <div className="mac-card p-10 text-center space-y-2">
          <Users className="h-9 w-9 text-slate-400 mx-auto" />
          <p className="text-[15px] font-semibold text-slate-900">未匹配到符合条件的患者记录</p>
          <p className="text-[13px] text-slate-600">
            {allowNameSearch
              ? '请核对姓名、院内病历号尾号或门店范围；跨门店患者仅在对应授权门店下可见。'
              : '当前为数据治理脱敏视图，不支持按姓名检索；请使用脱敏编号（如 VP-001）或病历号尾号查询。'}
          </p>
        </div>
      ) : (
        <section className="mac-card overflow-hidden min-w-0">
          {/* 桌面紧凑表格（>=768px） */}
          <div className="hidden md:block overflow-x-auto">
            <table className="w-full text-left border-collapse">
              <thead>
                <tr className="border-b border-slate-200 bg-slate-50/90 text-[12px] font-semibold text-slate-600">
                  <th className="py-3 px-4">患者标识与病历号尾号</th>
                  <th className="py-3 px-4 whitespace-nowrap">最近就诊</th>
                  <th className="py-3 px-4 whitespace-nowrap">门店</th>
                  <th className="py-3 px-4 whitespace-nowrap">就诊状态</th>
                  <th className="py-3 px-4 whitespace-nowrap">警示数</th>
                  <th className="py-3 px-4 text-right whitespace-nowrap">操作</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 text-[14px]">
                {items.map((p) => {
                  const stageInfo = formatLifecycleLabel(p.lifecycle_stage)
                  const isSelected = selectedPatientId === p.patient_uuid
                  return (
                    <tr
                      key={p.patient_uuid}
                      onClick={e => {if (!(e.target as Element).closest('button,a')) onOpenPatient(p.patient_uuid, 'dental3d', 'push')}}
                      className={cn(
                        'patient-line cursor-pointer',
                        isSelected && 'bg-[#0D9488]/6',
                      )}
                    >
                      <td className="py-3 px-4">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-semibold text-slate-900">{p.display_label}</span>
                          {p.mrn_tail && (
                            <span className="text-[13px] text-slate-600 font-mono">
                              · 病历号尾号 {String(p.mrn_tail).padStart(3, '0')}
                            </span>
                          )}
                          {p.identity_status === 'PENDING_VERIFICATION' && (
                            <StatusBadge tone="pending" label="身份待核验" compact />
                          )}
                        </div>
                        <div className="mt-0.5 text-[12px] text-slate-500">
                          {formatGender(p.gender)} · {p.age_display || (p.age_months != null ? `${Math.floor(p.age_months / 12)} 岁` : p.age_group || '—')}
                          {p.identity_mode !== 'DEIDENTIFIED_CODE' && p.stable_code && (
                            <span className="ml-2 font-mono text-slate-400">编号 {p.stable_code}</span>
                          )}
                        </div>
                      </td>
                      <td className="py-3 px-4 whitespace-nowrap font-mono text-[13px] text-slate-700 tabular-nums">
                        {formatVisitDate(p.last_visit_date)}
                      </td>
                      <td className="py-3 px-4 whitespace-nowrap font-mono text-[13px] text-slate-700">
                        {clinicalLabel(p.branch_id)}
                      </td>
                      <td className="py-3 px-4 whitespace-nowrap">
                        <StatusBadge tone={stageInfo.tone} label={stageInfo.label} compact />
                      </td>
                      <td className="py-3 px-4 whitespace-nowrap">
                        {p.alert_count > 0 ? (
                          <StatusBadge tone="conflict" label={`警示 ${p.alert_count} 项`} compact />
                        ) : (
                          <span className="text-[13px] text-slate-500">无警示</span>
                        )}
                      </td>
                      <td className="py-3 px-4 text-right whitespace-nowrap">
                        <button
                          type="button"
                          onClick={() => onOpenPatient(p.patient_uuid, 'dental3d', 'push')}
                          className="mac-spring-btn inline-flex items-center gap-1 rounded-xl border border-slate-200 bg-white px-3 py-1.5 text-[13px] font-semibold text-[#0F766E] hover:border-[#0D9488] hover:bg-[#0D9488]/5 cursor-pointer"
                        >
                          <span>查看档案</span>
                          <ChevronRight className="h-3.5 w-3.5" />
                        </button>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>

          {/* 移动端两行列表（<768px，390px 零越界） */}
          <div className="md:hidden divide-y divide-slate-100">
            {items.map((p) => {
              const stageInfo = formatLifecycleLabel(p.lifecycle_stage)
              return (
                <div key={p.patient_uuid} className="p-3.5 space-y-2">
                  <div className="flex items-start justify-between gap-2 min-w-0">
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="text-[15px] font-semibold text-slate-900">{p.display_label}</span>
                        {p.mrn_tail && (
                          <span className="text-[12px] font-mono text-slate-600">尾号 {String(p.mrn_tail).padStart(3, '0')}</span>
                        )}
                        {p.identity_status === 'PENDING_VERIFICATION' && (
                          <StatusBadge tone="pending" label="身份待核验" compact />
                        )}
                      </div>
                    </div>
                    <StatusBadge tone={stageInfo.tone} label={stageInfo.label} compact />
                  </div>

                  <div className="flex items-center justify-between gap-2 text-[12px] text-slate-600">
                    <div className="flex flex-wrap items-center gap-2 min-w-0">
                      <span className="font-mono tabular-nums">{formatVisitDate(p.last_visit_date)}</span>
                      <span>·</span>
                      <span className="truncate font-mono">{clinicalLabel(p.branch_id)}</span>
                      {p.alert_count > 0 && (
                        <span className="font-semibold text-[#DC2626]">· 警示 {p.alert_count}</span>
                      )}
                    </div>
                    <button
                      type="button"
                      onClick={() => onOpenPatient(p.patient_uuid, 'dental3d', 'push')}
                      className="shrink-0 inline-flex items-center gap-0.5 rounded-lg border border-[#0D9488]/40 bg-[#0D9488]/5 px-2.5 py-1 text-[12px] font-semibold text-[#0F766E] cursor-pointer"
                    >
                      <span>查看档案</span>
                      <ChevronRight className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>
              )
            })}
          </div>
        </section>
      )}

      {!listError && total > 0 && (
        <Pagination
          page={page}
          pageSize={pageSize}
          total={total}
          totalPages={totalPages}
          pageSizeOptions={[12, 20, 40]}
          onPageChange={(nextPage) => {
            setPage(nextPage)
            window.scrollTo({ top: 0, behavior: 'smooth' })
          }}
          onPageSizeChange={(s) => {
            setPageSize(s)
            setPage(1)
          }}
        />
      )}

      {/* 右侧独立对象详情抽屉：URL 驱动、保留背后筛选、三 Tab（概览 | 就诊记录 | 临床警示）+ 折叠技术信息区 */}
      <Drawer.Root
        open={Boolean(selectedPatientId)}
        onOpenChange={(open) => {
          if (!open) {
            detailAbortRef.current?.abort()
            setShowTechnical(false)
            onOpenPatient(null, 'overview', 'push')
          }
        }}
        direction="right"
      >
        <Drawer.Portal>
          <Drawer.Overlay className="fixed inset-0 z-50 bg-slate-900/30 backdrop-blur-[2px]" />
          <Drawer.Content
            className={cn(
              'fixed right-0 top-0 bottom-0 z-50 w-full bg-white shadow-2xl border-l border-slate-200 flex flex-col focus:outline-none transition-[max-width] duration-200',
              'max-w-[min(1120px,calc(100vw-24px))]',
            )}
          >
            {/* 详情顶栏 */}
            <div className="border-b border-slate-200 px-5 sm:px-6 py-4 flex items-start justify-between gap-3">
              <div className="min-w-0 space-y-1">
                <div className="flex flex-wrap items-center gap-2">
                  <Drawer.Title className="text-[18px] font-bold text-slate-900">
                    {detail ? detail.identity.display_label : '患者档案详情'}
                  </Drawer.Title>
                  {detail?.identity.mrn_tail && (
                    <span className="font-mono text-[13px] text-slate-600">
                      · 病历号尾号 {String(detail.identity.mrn_tail).padStart(3, '0')}
                    </span>
                  )}
                  {detail?.identity.identity_status === 'PENDING_VERIFICATION' && (
                    <StatusBadge tone="pending" label="身份待核验" compact />
                  )}
                </div>
                <Drawer.Description className="text-[13px] text-slate-600">
                  {detail
                    ? `${formatGender(detail.identity.gender)} · ${detail.identity.age_display || (detail.identity.age_months != null ? `${Math.floor(detail.identity.age_months / 12)} 岁` : detail.identity.age_group || '—')} · 门店 ${clinicalLabel(detail.identity.branch_id)} · 最近就诊 ${formatVisitDate(detail.identity.last_visit_date)}`
                    : '正在加载患者档案详情'}
                </Drawer.Description>
              </div>

              <div className="flex items-center gap-1.5 shrink-0">
                {detail && (
                  <>
                    <button
                      type="button"
                      onClick={() => void copyText(window.location.href, '患者详情直达链接')}
                      title="复制当前患者详情链接"
                      aria-label="复制当前患者详情链接"
                      className="rounded-lg border border-slate-200 p-2 text-slate-600 hover:bg-slate-50 hover:text-slate-900 cursor-pointer"
                    >
                      <Link2 className="h-4 w-4" />
                    </button>
                    {diagnosticsEnabled && detail.identity.is_synthetic && onDebugInDiagnostics && (
                      <button
                        type="button"
                        onClick={() => onDebugInDiagnostics(detail.identity.patient_uuid)}
                        title="在测试与诊断中以该合成患者运行对话诊断"
                        className="hidden sm:inline-flex items-center gap-1.5 rounded-xl border border-[#0F766E]/40 bg-[#ECFDF5] px-3 py-1.5 text-[12px] font-semibold text-[#0F766E] hover:bg-[#D1FAE5] cursor-pointer"
                      >
                        <Bot className="h-3.5 w-3.5" />
                        <span>诊断测试</span>
                      </button>
                    )}
                  </>
                )}
                <button
                  type="button"
                  onClick={() => {
                    detailAbortRef.current?.abort()
                    setShowTechnical(false)
                    onOpenPatient(null, 'overview', 'push')
                  }}
                  aria-label="关闭患者档案详情"
                  className="rounded-lg p-2 text-slate-500 hover:bg-slate-100 hover:text-slate-900 cursor-pointer"
                >
                  <X className="h-5 w-5" />
                </button>
              </div>
            </div>

            {detail?.overview.latest_report && <p className="px-5 py-2 text-[13px] text-teal-800 bg-teal-50 break-words line-clamp-2" title={detail.overview.latest_report.evidence_quote}>
              最近自述 · {detail.overview.latest_report.encounter_date}　{detail.overview.latest_report.evidence_quote}
            </p>}
            {/* 四分段切换：3D 牙位 | 概览 | 就诊记录 | 临床警示 */}
            <div className="border-b border-slate-200 bg-slate-50/70 px-5 sm:px-6 py-2.5 flex items-center justify-between gap-2">
              <div className="mac-segmented" role="tablist" aria-label="患者详情分区">
                <button
                  type="button"
                  role="tab"
                  aria-selected={detailTab === 'dental3d'}
                  data-active={detailTab === 'dental3d'}
                  onClick={() => selectedPatientId && onOpenPatient(selectedPatientId, 'dental3d', 'replace')}
                  className="mac-segmented-item !min-h-[34px] !py-1.5 !px-3.5 !text-[13px]"
                >
                  <Sparkles className="h-3.5 w-3.5 text-[#0D9488]" />
                  <span>3D 牙位 (32)</span>
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={detailTab === 'overview'}
                  data-active={detailTab === 'overview'}
                  onClick={() => selectedPatientId && onOpenPatient(selectedPatientId, 'overview', 'replace')}
                  className="mac-segmented-item !min-h-[34px] !py-1.5 !px-3.5 !text-[13px]"
                >
                  <UserCheck className="h-3.5 w-3.5" />
                  <span>概览</span>
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={detailTab === 'visits'}
                  data-active={detailTab === 'visits'}
                  onClick={() => selectedPatientId && onOpenPatient(selectedPatientId, 'visits', 'replace')}
                  className="mac-segmented-item !min-h-[34px] !py-1.5 !px-3.5 !text-[13px]"
                >
                  <FileClock className="h-3.5 w-3.5" />
                  <span>就诊记录{detail ? ` (${detail.visits.total})` : ''}</span>
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={detailTab === 'alerts'}
                  data-active={detailTab === 'alerts'}
                  onClick={() => selectedPatientId && onOpenPatient(selectedPatientId, 'alerts', 'replace')}
                  className="mac-segmented-item !min-h-[34px] !py-1.5 !px-3.5 !text-[13px]"
                >
                  <ShieldAlert className="h-3.5 w-3.5" />
                  <span>临床警示{detail ? ` (${detail.alerts.alert_count})` : ''}</span>
                </button>
              </div>

              {detail && (
                <StatusBadge
                  tone={formatLifecycleLabel(detail.identity.lifecycle_stage).tone}
                  label={formatLifecycleLabel(detail.identity.lifecycle_stage).label}
                  compact
                />
              )}
            </div>

            {/* 详情主体 */}
            <div className="flex-1 overflow-y-auto px-5 sm:px-6 py-5 space-y-5">
              {detailError ? (
                <ServiceStateBanner
                  error={detailError}
                  title="无法打开该患者档案"
                  onRetry={() => setDetailReloadKey((k) => k + 1)}
                  retrying={loadingDetail}
                />
              ) : detailNotFound ? (
                <div className="rounded-2xl border border-slate-200 bg-slate-50 p-8 text-center space-y-2">
                  <AlertTriangle className="h-8 w-8 text-[#B45309] mx-auto" />
                  <p className="text-[15px] font-semibold text-slate-900">未找到对应患者档案</p>
                  <p className="text-[13px] text-slate-600">该链接指向的患者不存在或已合规注销，请返回目录重新查找。</p>
                </div>
              ) : loadingDetail || !detail ? (
                <div className="py-12 text-center text-[14px] text-slate-600">正在按对象授权加载患者档案详情…</div>
              ) : (
                <>
                  {/* 分区 0：3D 32 颗 FDI 牙位数字孪生（点进患者档案默认首屏呈现） */}
                  {detailTab === 'dental3d' && (
                    <div className="space-y-4">
                      {loadingTwin ? (
                        <div className="py-12 text-center text-[14px] text-slate-600">
                          正在融合影像室 3D 扫描与 PG16 临床时间轴生成 32 颗牙位数字孪生…
                        </div>
                      ) : dentalTwin ? (
                        <DentalTwinStudio
                          mode="hub"
                          theme={hubTheme}
                          twinData={dentalTwin}
                          canEditAnnotations={session.operatorRole === 'DOCTOR' || session.operatorRole === 'ADMIN'}
                          submitting={savingTwin}
                          onSaveToHub={async (payload) => {
                            if (!selectedPatientId) return
                            setSavingTwin(true)
                            try {
                              const saved = await api.savePatientDentalSnapshot(session, selectedPatientId, payload)
                              setDentalTwin(saved.dental_twin)
                              toast.success('已更新并持久化保存患者 3D 32 颗牙位档案至数据中台')
                            } catch (err) {
                              toast.error(err instanceof ApiError ? err.message : '保存 3D 牙位档案失败')
                            } finally {
                              setSavingTwin(false)
                            }
                          }}
                        />
                      ) : (
                        <div className="rounded-2xl border border-slate-200 bg-slate-50 p-6 text-center text-[13px] text-slate-600">
                          暂未加载到该患者的 3D 牙位数字孪生数据，请稍后重试。
                        </div>
                      )}
                    </div>
                  )}

                  {/* 分区 1：概览 */}
                  {detailTab === 'overview' && (
                    <div className="space-y-4">
                      {detail.alerts.alert_count > 0 && (
                        <button
                          type="button"
                          onClick={() => onOpenPatient(detail.identity.patient_uuid, 'alerts', 'replace')}
                          className="w-full text-left rounded-xl border border-[#FCA5A5] bg-[#FEF2F2] px-4 py-3 flex items-center justify-between gap-3 hover:bg-[#FEE2E2]/70 transition-colors cursor-pointer"
                        >
                          <div className="flex items-center gap-2.5 text-[14px] font-semibold text-[#991B1B]">
                            <ShieldAlert className="h-4.5 w-4.5 text-[#DC2626] shrink-0" />
                            <span>该患者存在 {detail.alerts.alert_count} 项临床警示/过敏提醒，点击查看明细</span>
                          </div>
                          <ChevronRight className="h-4 w-4 text-[#DC2626] shrink-0" />
                        </button>
                      )}

                      <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-4 space-y-2">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <h3 className="text-[14px] font-bold text-slate-900">L1 脱敏核心画像</h3>
                          <div className="flex items-center gap-2 text-[12px] text-slate-600">
                            <StatusBadge
                              tone={detail.overview.l1_cache_hit ? 'verified' : 'info'}
                              label={detail.overview.l1_cache_hit ? 'Redis 热命中' : 'PG 回源组装'}
                              compact
                            />
                            {detail.overview.assembly_latency_ms != null && (
                              <span className="font-mono tabular-nums">{detail.overview.assembly_latency_ms} ms</span>
                            )}
                          </div>
                        </div>
                        <p className="text-[14px] text-slate-800 leading-relaxed whitespace-pre-wrap break-words">
                          {detail.overview.l1_profile_summary || '暂无 L1 核心画像摘要。'}
                        </p>
                      </div>

                      <div className="rounded-xl border border-slate-200 bg-white p-4 space-y-2.5">
                        <h3 className="text-[14px] font-bold text-slate-900">在途照护计划</h3>
                        {detail.overview.active_care_plans.length === 0 ? (
                          <p className="text-[13px] text-slate-500">当前无在途照护计划。</p>
                        ) : (
                          <ul className="space-y-2">
                            {detail.overview.active_care_plans.map((plan, idx) => {
                              const obj = plan && typeof plan === 'object' ? (plan as Record<string, unknown>) : null
                              const planItems = Array.isArray(obj?.items) ? (obj.items as Record<string, unknown>[]) : []
                              const totalYuan = typeof obj?.total_yuan === 'number' ? obj.total_yuan : null
                              const updatedDate = typeof obj?.updated_date === 'string' ? obj.updated_date : null
                              return (
                                <li
                                  key={idx}
                                  className="rounded-lg border border-slate-200 bg-slate-50/70 px-3.5 py-2.5 text-[13px] text-slate-800 space-y-2"
                                >
                                  <div className="flex flex-wrap items-center justify-between gap-2">
                                    <span className="font-semibold text-slate-900">{renderRecordLabel(plan)}</span>
                                    <div className="flex items-center gap-2 text-[12px]">
                                      {totalYuan !== null && (
                                        <span className="rounded-md bg-teal-50 border border-teal-200 px-2 py-0.5 font-mono font-semibold text-teal-800">
                                          合计 ¥{totalYuan.toLocaleString('zh-CN')}
                                        </span>
                                      )}
                                      {updatedDate && <span className="text-slate-500 font-mono">{updatedDate}</span>}
                                    </div>
                                  </div>
                                  {planItems.length > 0 && (
                                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-1.5 pt-1 border-t border-slate-200/80">
                                      {planItems.map((pi, pIdx) => {
                                        const feeYuan = typeof pi.fee_cents === 'number' ? Math.round(pi.fee_cents / 100) : null
                                        return (
                                          <div
                                            key={pIdx}
                                            className="rounded-md bg-white border border-slate-200/80 px-2.5 py-1.5 text-[12px] flex items-center justify-between gap-2"
                                          >
                                            <span className="truncate text-slate-700">
                                              <span className="mr-1.5 inline-block rounded bg-slate-100 px-1.5 py-0.5 text-[11px] font-semibold text-slate-600">
                                                第{String(pi.stage || 1)}阶段
                                              </span>
                                              {pi.region ? `${String(pi.region)} ` : ''}
                                              <strong className="text-slate-900">{String(pi.name || '')}</strong>
                                            </span>
                                            {feeYuan !== null && (
                                              <span className="font-mono text-teal-700 font-semibold shrink-0">¥{feeYuan}</span>
                                            )}
                                          </div>
                                        )
                                      })}
                                    </div>
                                  )}
                                </li>
                              )
                            })}
                          </ul>
                        )}
                      </div>

                      {detail.fees && <details className="rounded-xl border border-slate-200 bg-white p-4">
                        <summary className="cursor-pointer text-sm font-bold">费用与账单 · {detail.fees.length} 笔</summary>
                        {detail.fees.length === 0 && <p className="text-sm mt-3">暂无已执行的收费项目</p>}
                        {detail.fees.map(row=><div key={row.encounter_id} className="flex flex-wrap gap-4 border-t mt-3 pt-3 text-sm tabular-nums">
                          <span>{formatDateTime(row.updated_at)}</span>
                          <span>应收 ¥{(row.total/100).toFixed(2)}</span>
                          <span>净收 ¥{(row.paid/100).toFixed(2)}</span>
                          <b>待付 ¥{(row.due/100).toFixed(2)}</b>
                        </div>)}
                      </details>}

                      {/* 折叠技术信息区（UUID、来源系统、存储分层集中收纳于此） */}
                      <div className="rounded-xl border border-slate-200 bg-slate-50/50">
                        <button
                          type="button"
                          onClick={() => setShowTechnical((v) => !v)}
                          aria-expanded={showTechnical}
                          className="w-full px-4 py-3 flex items-center justify-between text-[13px] font-semibold text-slate-700 hover:text-slate-900 cursor-pointer"
                        >
                          <span className="inline-flex items-center gap-2">
                            <Fingerprint className="h-4 w-4 text-slate-500" />
                            <span>技术信息（内部患者标识 UUID、存储分层与来源映射）</span>
                          </span>
                          <ChevronDown
                            className={cn('h-4 w-4 text-slate-500 transition-transform', showTechnical && 'rotate-180')}
                          />
                        </button>
                        {showTechnical && (
                          <div className="border-t border-slate-200 px-4 py-3 space-y-2 text-[12px]">
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <span className="text-slate-500">内部患者标识 (patient_uuid)</span>
                              <div className="inline-flex items-center gap-1.5">
                                <code className="font-mono text-slate-800 break-all">{detail.technical.patient_uuid}</code>
                                <button
                                  type="button"
                                  onClick={() => void copyText(detail.technical.patient_uuid, '内部患者 UUID')}
                                  className="rounded p-1 text-slate-500 hover:bg-slate-200/70 cursor-pointer"
                                  aria-label="复制患者 UUID"
                                >
                                  <Copy className="h-3.5 w-3.5" />
                                </button>
                              </div>
                            </div>
                            <div className="flex justify-between gap-2">
                              <span className="text-slate-500">稳定脱敏编号</span>
                              <span className="font-mono text-slate-800">{detail.identity.stable_code}</span>
                            </div>
                            <div className="flex justify-between gap-2">
                              <span className="text-slate-500">来源系统 / 病历号</span>
                              <span className="font-mono text-slate-800">
                                {detail.technical.source_system} · {detail.technical.source_patient_id || '未建立映射'}
                              </span>
                            </div>
                            <div className="flex justify-between gap-2">
                              <span className="text-slate-500">存储温度分层 / 画像版本</span>
                              <span className="font-mono text-slate-800">
                                {detail.technical.storage_tier} · v{detail.technical.l1_summary_version}
                              </span>
                            </div>
                            <div className="flex justify-between gap-2">
                              <span className="text-slate-500">最近更新时间</span>
                              <span className="font-mono text-slate-800">
                                {detail.technical.updated_at ? formatDateTime(detail.technical.updated_at) : '—'}
                              </span>
                            </div>
                          </div>
                        )}
                      </div>
                    </div>
                  )}

                  {/* 分区 2：就诊记录 */}
                  {detailTab === 'visits' && (
                    <div className="space-y-3">
                      {detail.visits.redacted_count > 0 && (
                        <div className="rounded-xl border border-[#BAE6FD] bg-[#F0F9FF] px-4 py-3 text-[13px] text-[#0369A1]">
                          已按当前角色最小权限策略隐藏 {detail.visits.redacted_count} 条受限隐私临床记录，仅接诊医护可见完整明细。
                        </div>
                      )}

                      {detail.visits.items.length === 0 ? (
                        <div className="rounded-xl border border-dashed border-slate-300 p-8 text-center text-[14px] text-slate-600">
                          当前授权视图下暂无就诊临床记录。
                        </div>
                      ) : (
                        detail.visits.items.map((ev) => (
                          <div key={ev.event_id} className="rounded-xl border border-slate-200 bg-white p-4 space-y-2">
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <div className="flex flex-wrap items-center gap-2">
                                <span className="font-mono text-[13px] font-semibold text-slate-900 tabular-nums">
                                  {formatVisitDate(ev.encounter_date)}
                                </span>
                                <span className="rounded-md bg-[#F0F9FF] border border-[#BAE6FD] px-2 py-0.5 font-mono text-[12px] font-bold text-[#0369A1]">
                                  牙位 {ev.anatomical_site}
                                </span>
                                <span className="rounded-md bg-slate-100 px-2 py-0.5 font-mono text-[12px] text-slate-700">
                                  {clinicalLabel(ev.event_type)}
                                </span>
                                <StatusBadge {...getVerificationBadgeProps(ev.verification_status)} compact />
                              </div>
                              {ev.standard_code && (
                                <span className="font-mono text-[12px] text-slate-600">{clinicalLabel(ev.standard_code)}</span>
                              )}
                            </div>

                            <p className="text-[14px] text-slate-800 leading-relaxed break-words">{ev.description}</p>

                            <div className="flex flex-wrap items-center justify-between gap-2 pt-1 text-[12px] text-slate-500 font-mono">
                              <span>
                                门店 {clinicalLabel(ev.branch_id)}
                                {ev.attending_doctor_id ? ' · 主治医生' : ''}
                                {ev.verified_by_billing ? ' · 账单核实' : ''}
                              </span>
                              <button
                                type="button"
                                onClick={() => void copyText(ev.citation, '临床溯源引用')}
                                className="inline-flex items-center gap-1 text-[#0F766E] hover:underline cursor-pointer"
                              >
                                <Copy className="h-3 w-3" />
                                <span>{ev.citation}</span>
                              </button>
                            </div>
                          </div>
                        ))
                      )}
                    </div>
                  )}

                  {/* 分区 3：临床警示 */}
                  {detailTab === 'alerts' && (
                    <div className="space-y-4">
                      {detail.alerts.rbac_redacted && (
                        <div className="rounded-xl border border-[#BAE6FD] bg-[#F0F9FF] px-4 py-3 text-[13px] text-[#0369A1] flex items-center gap-2">
                          <ShieldCheck className="h-4 w-4 shrink-0" />
                          <span>
                            已启用分诊最小权限裁剪：自动隐藏 {detail.alerts.redacted_items_count} 项受限隐私病史，保留过敏与关键安全分诊提示。
                          </span>
                        </div>
                      )}

                      <div className="rounded-xl border border-slate-200 bg-white p-4 space-y-2.5">
                        <h3 className="text-[14px] font-bold text-slate-900">高危临床警示</h3>
                        {detail.alerts.clinical_alerts.length === 0 ? (
                          <p className="text-[13px] text-slate-500">当前无高危临床警示。</p>
                        ) : (
                          <ul className="space-y-2">
                            {detail.alerts.clinical_alerts.map((item, idx) => (
                              <li
                                key={idx}
                                className="rounded-lg border border-[#FCA5A5] bg-[#FEF2F2] px-3.5 py-2.5 text-[13px] font-medium text-[#991B1B]"
                              >
                                {renderRecordLabel(item)}
                              </li>
                            ))}
                          </ul>
                        )}
                      </div>

                      <div className="rounded-xl border border-slate-200 bg-white p-4 space-y-2.5">
                        <h3 className="text-[14px] font-bold text-slate-900">过敏史记录</h3>
                        {detail.alerts.allergies.length === 0 ? (
                          <p className="text-[13px] text-slate-500">未记录明确药物或材料过敏史。</p>
                        ) : (
                          <ul className="space-y-2">
                            {detail.alerts.allergies.map((item, idx) => (
                              <li
                                key={idx}
                                className="rounded-lg border border-[#FCD34D] bg-[#FFFBEB] px-3.5 py-2.5 text-[13px] font-medium text-[#92400E]"
                              >
                                {renderRecordLabel(item)}
                              </li>
                            ))}
                          </ul>
                        )}
                      </div>

                      <div className="rounded-xl border border-slate-200 bg-white p-4 space-y-2.5">
                        <h3 className="text-[14px] font-bold text-slate-900">全身基础病史</h3>
                        {detail.alerts.systemic_conditions.length === 0 ? (
                          <p className="text-[13px] text-slate-500">当前无已核实全身基础病史。</p>
                        ) : (
                          <ul className="space-y-2">
                            {detail.alerts.systemic_conditions.map((item, idx) => (
                              <li
                                key={idx}
                                className="rounded-lg border border-slate-200 bg-slate-50 px-3.5 py-2.5 text-[13px] text-slate-800"
                              >
                                {renderRecordLabel(item)}
                              </li>
                            ))}
                          </ul>
                        )}
                      </div>
                    </div>
                  )}
                </>
              )}
            </div>
          </Drawer.Content>
        </Drawer.Portal>
      </Drawer.Root>
    </div>
  )
}
