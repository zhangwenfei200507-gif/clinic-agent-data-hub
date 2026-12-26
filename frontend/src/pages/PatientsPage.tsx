import { useCallback, useEffect, useRef, useState } from 'react'
import { Drawer } from 'vaul'
import {
  AlertTriangle,
  Bot,
  ChevronDown,
  ChevronRight,
  Copy,
  FileClock,
  Fingerprint,
  Link2,
  MapPin,
  Search,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  UserCheck,
  Users,
  X,
} from 'lucide-react'
import { toast } from 'sonner'
import { clinicalLabel, clinicalText } from '../../../shared/clinicalDict'
import { bi as biStatic, useI18n, type Locale } from '../../../shared/i18n'
import {
  localizeAge,
  localizeBranchName,
  localizeClinicalText,
  localizeGender,
  localizeOutcomeLabel,
  localizePersonName,
} from '../../../shared/i18nData'
import { api, ApiError, classifyApiError, isAbortError, type RequestErrorInfo } from '../lib/api'
import { cn, formatDateTime, useHubTheme } from '../lib/utils'
import type {
  OperatorSession,
  PatientAccessPolicy,
  PatientDetailResponse,
  PatientDirectoryItem,
  PatientIdentityMode,
} from '../types/api'
import { DentalTwinStudio } from '../components/dental3d/DentalTwinStudio'
import type { DentalTwinData } from '../components/dental3d/types'
import { Pagination } from '../components/Pagination'
import { ServiceStateBanner, StatusBadge, getVerificationBadgeProps } from '../components/StatusBadge'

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

function getStageOptions(locale: Locale): { value: string; label: string }[] {
  return [
    { value: 'ALL', label: biStatic('全部就诊状态', 'All Care Stages', locale) },
    { value: 'ACTIVE_PATIENT', label: biStatic('在诊', 'Active Patient', locale) },
    { value: 'LEAD', label: biStatic('初诊/随访线索', 'Lead / Intake', locale) },
    { value: 'DORMANT', label: biStatic('休眠待唤醒', 'Dormant', locale) },
    { value: 'ARCHIVED', label: biStatic('已归档', 'Archived', locale) },
  ]
}

function formatLifecycleLabel(stage: string, locale: Locale): { label: string; tone: 'verified' | 'info' | 'pending' | 'neutral' } {
  const s = (stage || '').toUpperCase()
  if (s === 'ACTIVE_PATIENT' || s === 'ACTIVE') return { label: biStatic('在诊', 'Active', locale), tone: 'verified' }
  if (s === 'LEAD') return { label: biStatic('随访', 'Follow-Up', locale), tone: 'info' }
  if (s === 'DORMANT') return { label: biStatic('休眠', 'Dormant', locale), tone: 'pending' }
  if (s === 'ARCHIVED') return { label: biStatic('归档', 'Archived', locale), tone: 'neutral' }
  return {
    label: stage ? (locale === 'en' ? localizeClinicalText(stage, 'en') : stage) : biStatic('未知', 'Unknown', locale),
    tone: 'neutral',
  }
}

function formatVisitDate(dateStr: string | null, locale: Locale): string {
  if (!dateStr) return biStatic('暂无就诊', 'No Visits', locale)
  const parts = dateStr.split('-')
  if (parts.length === 3) {
    return `${parts[0]}-${parts[1]}-${parts[2]}`
  }
  return dateStr
}

function formatPatientGender(gender: string | null, locale: Locale): string {
  if (!gender) return biStatic('性别未知', 'Sex Unknown', locale)
  const g = gender.trim().toUpperCase()
  if (g === 'MALE' || g === 'M' || gender === '男') return biStatic('男', 'Male', locale)
  if (g === 'FEMALE' || g === 'F' || gender === '女') return biStatic('女', 'Female', locale)
  return localizeGender(gender, locale)
}

function formatPatientAge(
  ageDisplay: string | null | undefined,
  ageMonths: number | null,
  ageGroup: string | null,
  locale: Locale,
): string {
  if (ageDisplay) return localizeAge(ageDisplay, locale)
  if (ageMonths != null) {
    const yrs = Math.floor(ageMonths / 12)
    return locale === 'en' ? `${yrs} yrs` : `${yrs} 岁`
  }
  if (ageGroup) return localizeAge(ageGroup, locale)
  return '—'
}

function formatPatientDisplayLabel(displayLabel: string, identityMode: PatientIdentityMode, locale: Locale): string {
  if (locale !== 'en') return displayLabel
  if (identityMode === 'DEIDENTIFIED_CODE' && !/[\u4e00-\u9fff]/.test(displayLabel)) {
    return displayLabel
  }
  return localizePersonName(displayLabel, 'en')
}

function formatIdentityModeBadge(mode: PatientAccessPolicy['identity_mode'], locale: Locale) {
  if (mode === 'FULL_NAME') {
    return { label: biStatic('医护授权视图 · 完整姓名', 'Clinical View · Full Name', locale), tone: 'verified' as const }
  }
  if (mode === 'MASKED_NAME') {
    return { label: biStatic('分诊受限视图 · 脱敏姓名', 'Triage View · Masked Name', locale), tone: 'info' as const }
  }
  return { label: biStatic('治理脱敏视图 · 脱敏编号', 'Governance View · De-ID Code', locale), tone: 'neutral' as const }
}

function renderRecordLabel(item: unknown, locale: Locale): string {
  if (typeof item === 'string') {
    return locale === 'en' ? localizeClinicalText(item, 'en') : clinicalText(item, 'zh') || item
  }
  if (item && typeof item === 'object') {
    const obj = item as Record<string, unknown>
    if (typeof obj.summary === 'string' && obj.summary.trim()) {
      const s = obj.summary.trim()
      return locale === 'en' ? localizeClinicalText(s, 'en') : clinicalText(s, 'zh') || s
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
      if (locale === 'en') {
        const mapped = clinicalLabel(s, 'en')
        return localizeClinicalText(mapped, 'en')
      }
      return clinicalText(clinicalLabel(s, 'zh'), 'zh') || s
    }
    if (primary && detail) {
      return locale === 'en' ? `${fmt(primary)} (${fmt(detail)})` : `${fmt(primary)}（${fmt(detail)}）`
    }
    if (primary) return fmt(primary)
    const rawJson = JSON.stringify(obj)
    return locale === 'en' ? localizeClinicalText(rawJson, 'en') : rawJson
  }
  const s = String(item)
  return locale === 'en' ? localizeClinicalText(s, 'en') : s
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
  const { locale, isEn, bi } = useI18n()
  const stageOptions = getStageOptions(locale)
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
          setListError(classifyApiError(err, bi('加载患者档案目录失败', 'Failed to load patient directory')))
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
          setDetailError(classifyApiError(err, bi('加载患者档案详情失败', 'Failed to load patient profile')))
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

  const copyText = useCallback(
    async (text: string, label: string) => {
      try {
        await navigator.clipboard.writeText(text)
        toast.success(biStatic(`已复制${label}`, `Copied ${label}`, locale))
      } catch {
        toast.error(biStatic('复制失败，请手动复制', 'Copy failed. Please copy manually.', locale))
      }
    },
    [locale],
  )

  const allowNameSearch = accessPolicy
    ? accessPolicy.allow_name_search
    : session.operatorRole === 'DOCTOR' ||
      session.operatorRole === 'NURSE' ||
      session.operatorRole === 'FRONT_DESK' ||
      session.operatorRole === 'CONSULTANT'

  const branchLocked = accessPolicy?.branch_scope === 'BOUND'
  const effectiveBranches = availableBranches.length > 0 ? availableBranches : [session.branchId]
  const modeBadge = accessPolicy ? formatIdentityModeBadge(accessPolicy.identity_mode, locale) : null

  return (
    <div className="space-y-5 min-w-0">
      {/* 顶部标题与当前身份策略指示 */}
      <div className="flex flex-col xl:flex-row xl:items-center xl:justify-between gap-3 min-w-0">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2.5">
            <h1 className="text-[20px] font-bold tracking-tight text-slate-900">{bi('患者档案', 'Patient Records')}</h1>
            {modeBadge && <StatusBadge tone={modeBadge.tone} label={modeBadge.label} compact />}
          </div>
          <p className="text-[14px] text-slate-600 mt-1">
            {accessPolicy?.policy_note
              ? isEn
                ? localizeClinicalText(accessPolicy.policy_note, 'en')
                : accessPolicy.policy_note
              : bi(
                  '目录仅返回识别患者与分诊所需字段；临床概览、就诊记录与警示明细按对象和用途授权后加载',
                  'Directory returns only identification and triage fields; clinical overview, visits, and alerts load upon per-record authorization.',
                )}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2 text-[13px] text-slate-600 shrink-0">
          <span className="inline-flex items-center gap-1.5 rounded-full border border-slate-200 bg-white px-3 py-1">
            <MapPin className="h-3.5 w-3.5 text-[#0D9488]" />
            <span>
              {branchLocked
                ? bi(
                    `授权门店：${localizeBranchName(session.branchId, 'zh')}`,
                    `Authorized Clinic: ${localizeBranchName(session.branchId, 'en')}`,
                  )
                : bi('当前租户全门店可见', 'All Tenant Clinics Visible')}
            </span>
          </span>
          <span className="inline-flex items-center gap-1.5 rounded-full border border-slate-200 bg-white px-3 py-1 tabular-nums">
            <Users className="h-3.5 w-3.5 text-[#0369A1]" />
            <span>{bi(`共 ${total} 位患者`, `${total} Patients`)}</span>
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
              aria-label={allowNameSearch ? bi('搜索姓名或病历号', 'Search by name or MRN') : bi('搜索脱敏编号或病历号', 'Search by de-ID code or MRN')}
              placeholder={
                allowNameSearch
                  ? bi(
                      '搜索患者姓名、病历号或尾号（如 0251、VP-001）…',
                      'Search patient name, MRN, or last digits (e.g., 0251, VP-001)…',
                    )
                  : bi(
                      '数据治理视图：按脱敏编号、病历号或尾号查找（如 VP-001、PT-）…',
                      'Governance view: search by de-ID code, MRN, or suffix (e.g., VP-001, PT-)…',
                    )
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
                aria-label={bi('清空搜索词', 'Clear search')}
                className="absolute right-2.5 top-1/2 -translate-y-1/2 rounded-md p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700 cursor-pointer"
              >
                <X className="h-4 w-4" />
              </button>
            )}
          </div>

          <div className="md:col-span-3 min-w-0">
            <select
              aria-label={bi('筛选门店', 'Filter by clinic')}
              value={branchLocked ? session.branchId : branchFilter || 'ALL'}
              disabled={branchLocked}
              onChange={(e) => onFiltersChange({ branch: e.target.value })}
              className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2.5 text-[14px] text-slate-900 disabled:bg-slate-100 disabled:text-slate-600"
            >
              {!branchLocked && <option value="ALL">{bi('全部授权门店', 'All Authorized Clinics')}</option>}
              {effectiveBranches.map((br) => (
                <option key={br} value={br}>
                  {localizeBranchName(br, locale)}
                </option>
              ))}
            </select>
          </div>

          <div className="md:col-span-3 min-w-0">
            <select
              aria-label={bi('筛选就诊状态', 'Filter by care stage')}
              value={stageFilter || 'ALL'}
              onChange={(e) => onFiltersChange({ stage: e.target.value })}
              className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2.5 text-[14px] text-slate-900"
            >
              {stageOptions.map((opt) => (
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
              <span>{bi('当前筛选：', 'Active filters:')}</span>
              {searchQuery && (
                <span className="rounded-full bg-slate-100 px-2.5 py-0.5 font-medium text-slate-800">
                  {bi('检索词已应用', 'Keyword applied')}
                </span>
              )}
              {branchFilter !== 'ALL' && (
                <span className="rounded-full bg-slate-100 px-2.5 py-0.5 font-mono text-slate-800">
                  {localizeBranchName(branchFilter, locale)}
                </span>
              )}
              {stageFilter !== 'ALL' && (
                <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-slate-800">
                  {stageOptions.find((s) => s.value === stageFilter)?.label || stageFilter}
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
              {bi('重置筛选', 'Reset Filters')}
            </button>
          </div>
        )}
      </section>

      {/* 患者目录内容区：错误 / 加载 / 无匹配 / 桌面紧凑表格 + 移动两行列表 */}
      {listError ? (
        <ServiceStateBanner
          error={listError}
          title={bi('患者档案目录不可用', 'Patient Directory Unavailable')}
          onRetry={() => setListReloadKey((k) => k + 1)}
          retrying={loadingList}
        />
      ) : loadingList ? (
        <div className="mac-card p-10 text-center text-[14px] text-slate-600">
          {bi('正在按授权范围加载患者目录…', 'Loading authorized patient directory…')}
        </div>
      ) : items.length === 0 ? (
        <div className="mac-card p-10 text-center space-y-2">
          <Users className="h-9 w-9 text-slate-400 mx-auto" />
          <p className="text-[15px] font-semibold text-slate-900">
            {bi('未匹配到符合条件的患者记录', 'No matching patient records found')}
          </p>
          <p className="text-[13px] text-slate-600">
            {allowNameSearch
              ? bi(
                  '请核对姓名、院内病历号尾号或门店范围；跨门店患者仅在对应授权门店下可见。',
                  'Verify patient name, MRN suffix, or clinic scope; cross-clinic patients are only visible under authorized branches.',
                )
              : bi(
                  '当前为数据治理脱敏视图，不支持按姓名检索；请使用脱敏编号（如 VP-001）或病历号尾号查询。',
                  'Governance de-identified view does not support name search; query by de-ID code (e.g., VP-001) or MRN suffix.',
                )}
          </p>
        </div>
      ) : (
        <section className="mac-card overflow-hidden min-w-0">
          {/* 桌面紧凑表格（>=768px） */}
          <div className="hidden md:block overflow-x-auto">
            <table className="w-full text-left border-collapse">
              <thead>
                <tr className="border-b border-slate-200 bg-slate-50/90 text-[12px] font-semibold text-slate-600">
                  <th className="py-3 px-4">{bi('患者标识与病历号尾号', 'Patient & MRN Suffix')}</th>
                  <th className="py-3 px-4 whitespace-nowrap">{bi('最近就诊', 'Last Visit')}</th>
                  <th className="py-3 px-4 whitespace-nowrap">{bi('门店', 'Clinic')}</th>
                  <th className="py-3 px-4 whitespace-nowrap">{bi('就诊状态', 'Care Stage')}</th>
                  <th className="py-3 px-4 whitespace-nowrap">{bi('警示数', 'Alerts')}</th>
                  <th className="py-3 px-4 text-right whitespace-nowrap">{bi('操作', 'Action')}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 text-[14px]">
                {items.map((p) => {
                  const stageInfo = formatLifecycleLabel(p.lifecycle_stage, locale)
                  const isSelected = selectedPatientId === p.patient_uuid
                  return (
                    <tr
                      key={p.patient_uuid}
                      onClick={(e) => {
                        if (!(e.target as Element).closest('button,a')) onOpenPatient(p.patient_uuid, 'dental3d', 'push')
                      }}
                      className={cn('patient-line cursor-pointer', isSelected && 'bg-[#0D9488]/6')}
                    >
                      <td className="py-3 px-4">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-semibold text-slate-900">
                            {formatPatientDisplayLabel(p.display_label, p.identity_mode, locale)}
                          </span>
                          {p.mrn_tail && (
                            <span className="text-[13px] text-slate-600 font-mono">
                              {bi(
                                `· 病历号尾号 ${String(p.mrn_tail).padStart(3, '0')}`,
                                `· MRN …${String(p.mrn_tail).padStart(3, '0')}`,
                              )}
                            </span>
                          )}
                          {p.identity_status === 'PENDING_VERIFICATION' && (
                            <StatusBadge tone="pending" label={bi('身份待核验', 'ID Pending')} compact />
                          )}
                        </div>
                        <div className="mt-0.5 text-[12px] text-slate-500">
                          {formatPatientGender(p.gender, locale)} ·{' '}
                          {formatPatientAge(p.age_display, p.age_months, p.age_group, locale)}
                          {p.identity_mode !== 'DEIDENTIFIED_CODE' && p.stable_code && (
                            <span className="ml-2 font-mono text-slate-400">
                              {bi('编号', 'Code')} {p.stable_code}
                            </span>
                          )}
                        </div>
                      </td>
                      <td className="py-3 px-4 whitespace-nowrap font-mono text-[13px] text-slate-700 tabular-nums">
                        {formatVisitDate(p.last_visit_date, locale)}
                      </td>
                      <td className="py-3 px-4 whitespace-nowrap text-[13px] text-slate-700">
                        {localizeBranchName(p.branch_id, locale)}
                      </td>
                      <td className="py-3 px-4 whitespace-nowrap">
                        <StatusBadge tone={stageInfo.tone} label={stageInfo.label} compact />
                      </td>
                      <td className="py-3 px-4 whitespace-nowrap">
                        {p.alert_count > 0 ? (
                          <StatusBadge
                            tone="conflict"
                            label={bi(`警示 ${p.alert_count} 项`, `${p.alert_count} Alert(s)`)}
                            compact
                          />
                        ) : (
                          <span className="text-[13px] text-slate-500">{bi('无警示', 'None')}</span>
                        )}
                      </td>
                      <td className="py-3 px-4 text-right whitespace-nowrap">
                        <button
                          type="button"
                          onClick={() => onOpenPatient(p.patient_uuid, 'dental3d', 'push')}
                          className="mac-spring-btn inline-flex items-center gap-1 rounded-xl border border-slate-200 bg-white px-3 py-1.5 text-[13px] font-semibold text-[#0F766E] hover:border-[#0D9488] hover:bg-[#0D9488]/5 cursor-pointer"
                        >
                          <span>{bi('查看档案', 'View Profile')}</span>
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
              const stageInfo = formatLifecycleLabel(p.lifecycle_stage, locale)
              return (
                <div key={p.patient_uuid} className="p-3.5 space-y-2">
                  <div className="flex items-start justify-between gap-2 min-w-0">
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="text-[15px] font-semibold text-slate-900">
                          {formatPatientDisplayLabel(p.display_label, p.identity_mode, locale)}
                        </span>
                        {p.mrn_tail && (
                          <span className="text-[12px] font-mono text-slate-600">
                            {bi(`尾号 ${String(p.mrn_tail).padStart(3, '0')}`, `MRN …${String(p.mrn_tail).padStart(3, '0')}`)}
                          </span>
                        )}
                        {p.identity_status === 'PENDING_VERIFICATION' && (
                          <StatusBadge tone="pending" label={bi('身份待核验', 'ID Pending')} compact />
                        )}
                      </div>
                    </div>
                    <StatusBadge tone={stageInfo.tone} label={stageInfo.label} compact />
                  </div>

                  <div className="flex items-center justify-between gap-2 text-[12px] text-slate-600">
                    <div className="flex flex-wrap items-center gap-2 min-w-0">
                      <span className="font-mono tabular-nums">{formatVisitDate(p.last_visit_date, locale)}</span>
                      <span>·</span>
                      <span className="truncate">{localizeBranchName(p.branch_id, locale)}</span>
                      {p.alert_count > 0 && (
                        <span className="font-semibold text-[#DC2626]">
                          {bi(`· 警示 ${p.alert_count}`, `· ${p.alert_count} Alert(s)`)}
                        </span>
                      )}
                    </div>
                    <button
                      type="button"
                      onClick={() => onOpenPatient(p.patient_uuid, 'dental3d', 'push')}
                      className="shrink-0 inline-flex items-center gap-0.5 rounded-lg border border-[#0D9488]/40 bg-[#0D9488]/5 px-2.5 py-1 text-[12px] font-semibold text-[#0F766E] cursor-pointer"
                    >
                      <span>{bi('查看档案', 'View Profile')}</span>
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

      {/* 右侧独立对象详情抽屉：URL 驱动、保留背后筛选、四 Tab（3D 牙位 | 概览 | 就诊记录 | 临床警示）+ 折叠技术信息区 */}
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
                    {detail
                      ? formatPatientDisplayLabel(detail.identity.display_label, detail.identity.identity_mode, locale)
                      : bi('患者档案详情', 'Patient Profile Details')}
                  </Drawer.Title>
                  {detail?.identity.mrn_tail && (
                    <span className="font-mono text-[13px] text-slate-600">
                      {bi(
                        `· 病历号尾号 ${String(detail.identity.mrn_tail).padStart(3, '0')}`,
                        `· MRN …${String(detail.identity.mrn_tail).padStart(3, '0')}`,
                      )}
                    </span>
                  )}
                  {detail?.identity.identity_status === 'PENDING_VERIFICATION' && (
                    <StatusBadge tone="pending" label={bi('身份待核验', 'ID Pending')} compact />
                  )}
                </div>
                <Drawer.Description className="text-[13px] text-slate-600">
                  {detail
                    ? bi(
                        `${formatPatientGender(detail.identity.gender, 'zh')} · ${formatPatientAge(detail.identity.age_display, detail.identity.age_months, detail.identity.age_group, 'zh')} · 门店 ${localizeBranchName(detail.identity.branch_id, 'zh')} · 最近就诊 ${formatVisitDate(detail.identity.last_visit_date, 'zh')}`,
                        `${formatPatientGender(detail.identity.gender, 'en')} · ${formatPatientAge(detail.identity.age_display, detail.identity.age_months, detail.identity.age_group, 'en')} · Clinic ${localizeBranchName(detail.identity.branch_id, 'en')} · Last Visit ${formatVisitDate(detail.identity.last_visit_date, 'en')}`,
                      )
                    : bi('正在加载患者档案详情', 'Loading patient profile details')}
                </Drawer.Description>
              </div>

              <div className="flex items-center gap-1.5 shrink-0">
                {detail && (
                  <>
                    <button
                      type="button"
                      onClick={() => void copyText(window.location.href, bi('患者详情直达链接', 'Patient Profile Link'))}
                      title={bi('复制当前患者详情链接', 'Copy direct link to patient profile')}
                      aria-label={bi('复制当前患者详情链接', 'Copy direct link to patient profile')}
                      className="rounded-lg border border-slate-200 p-2 text-slate-600 hover:bg-slate-50 hover:text-slate-900 cursor-pointer"
                    >
                      <Link2 className="h-4 w-4" />
                    </button>
                    {diagnosticsEnabled && detail.identity.is_synthetic && onDebugInDiagnostics && (
                      <button
                        type="button"
                        onClick={() => onDebugInDiagnostics(detail.identity.patient_uuid)}
                        title={bi(
                          '在测试与诊断中以该合成患者运行对话诊断',
                          'Run diagnostic conversation for this patient in Diagnostics',
                        )}
                        className="hidden sm:inline-flex items-center gap-1.5 rounded-xl border border-[#0F766E]/40 bg-[#ECFDF5] px-3 py-1.5 text-[12px] font-semibold text-[#0F766E] hover:bg-[#D1FAE5] cursor-pointer"
                      >
                        <Bot className="h-3.5 w-3.5" />
                        <span>{bi('诊断测试', 'Diagnostics')}</span>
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
                  aria-label={bi('关闭患者档案详情', 'Close patient profile drawer')}
                  className="rounded-lg p-2 text-slate-500 hover:bg-slate-100 hover:text-slate-900 cursor-pointer"
                >
                  <X className="h-5 w-5" />
                </button>
              </div>
            </div>

            {detail?.overview.latest_report && (
              <p
                className="px-5 py-2 text-[13px] text-teal-800 bg-teal-50 break-words line-clamp-2"
                title={
                  isEn
                    ? localizeClinicalText(detail.overview.latest_report.evidence_quote, 'en')
                    : detail.overview.latest_report.evidence_quote
                }
              >
                {bi('最近自述', 'Latest Self-Report')} · {detail.overview.latest_report.encounter_date}
                {isEn ? ' · ' : '　'}
                {isEn
                  ? localizeClinicalText(detail.overview.latest_report.evidence_quote, 'en')
                  : detail.overview.latest_report.evidence_quote}
              </p>
            )}

            {/* 四分段切换：3D 牙位 | 概览 | 就诊记录 | 临床警示 */}
            <div className="border-b border-slate-200 bg-slate-50/70 px-5 sm:px-6 py-2.5 flex items-center justify-between gap-2">
              <div className="mac-segmented" role="tablist" aria-label={bi('患者详情分区', 'Patient profile sections')}>
                <button
                  type="button"
                  role="tab"
                  aria-selected={detailTab === 'dental3d'}
                  data-active={detailTab === 'dental3d'}
                  onClick={() => selectedPatientId && onOpenPatient(selectedPatientId, 'dental3d', 'replace')}
                  className="mac-segmented-item !min-h-[34px] !py-1.5 !px-3.5 !text-[13px]"
                >
                  <Sparkles className="h-3.5 w-3.5 text-[#0D9488]" />
                  <span>{bi('3D 牙位 (32)', '3D Teeth (32)')}</span>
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
                  <span>{bi('概览', 'Overview')}</span>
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
                  <span>
                    {bi('就诊记录', 'Visits')}
                    {detail ? ` (${detail.visits.total})` : ''}
                  </span>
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
                  <span>
                    {bi('临床警示', 'Alerts')}
                    {detail ? ` (${detail.alerts.alert_count})` : ''}
                  </span>
                </button>
              </div>

              {detail && (
                <StatusBadge
                  tone={formatLifecycleLabel(detail.identity.lifecycle_stage, locale).tone}
                  label={formatLifecycleLabel(detail.identity.lifecycle_stage, locale).label}
                  compact
                />
              )}
            </div>

            {/* 详情主体 */}
            <div className="flex-1 overflow-y-auto px-5 sm:px-6 py-5 space-y-5">
              {detailError ? (
                <ServiceStateBanner
                  error={detailError}
                  title={bi('无法打开该患者档案', 'Unable to Open Patient Profile')}
                  onRetry={() => setDetailReloadKey((k) => k + 1)}
                  retrying={loadingDetail}
                />
              ) : detailNotFound ? (
                <div className="rounded-2xl border border-slate-200 bg-slate-50 p-8 text-center space-y-2">
                  <AlertTriangle className="h-8 w-8 text-[#B45309] mx-auto" />
                  <p className="text-[15px] font-semibold text-slate-900">
                    {bi('未找到对应患者档案', 'Patient Profile Not Found')}
                  </p>
                  <p className="text-[13px] text-slate-600">
                    {bi(
                      '该链接指向的患者不存在或已合规注销，请返回目录重新查找。',
                      'The requested patient does not exist or has been archived. Return to the directory to search again.',
                    )}
                  </p>
                </div>
              ) : loadingDetail || !detail ? (
                <div className="py-12 text-center text-[14px] text-slate-600">
                  {bi('正在按对象授权加载患者档案详情…', 'Loading authorized patient profile…')}
                </div>
              ) : (
                <>
                  {/* 分区 0：3D 32 颗 FDI 牙位数字孪生（点进患者档案默认首屏呈现） */}
                  {detailTab === 'dental3d' && (
                    <div className="space-y-4">
                      {loadingTwin ? (
                        <div className="py-12 text-center text-[14px] text-slate-600">
                          {bi(
                            '正在融合影像室 3D 扫描与 PG16 临床时间轴生成 32 颗牙位数字孪生…',
                            'Fusing 3D imaging scans and PG16 clinical timeline into a 32-tooth digital twin…',
                          )}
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
                              toast.success(
                                bi(
                                  '已更新并持久化保存患者 3D 32 颗牙位档案至数据中台',
                                  'Saved updated 3D 32-tooth dental chart to Data Hub',
                                ),
                              )
                            } catch (err) {
                              toast.error(
                                err instanceof ApiError
                                  ? isEn
                                    ? localizeClinicalText(err.message, 'en')
                                    : err.message
                                  : bi('保存 3D 牙位档案失败', 'Failed to save 3D dental chart'),
                              )
                            } finally {
                              setSavingTwin(false)
                            }
                          }}
                        />
                      ) : (
                        <div className="rounded-2xl border border-slate-200 bg-slate-50 p-6 text-center text-[13px] text-slate-600">
                          {bi(
                            '暂未加载到该患者的 3D 牙位数字孪生数据，请稍后重试。',
                            '3D dental twin data is not available yet. Please try again shortly.',
                          )}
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
                            <span>
                              {bi(
                                `该患者存在 ${detail.alerts.alert_count} 项临床警示/过敏提醒，点击查看明细`,
                                `This patient has ${detail.alerts.alert_count} clinical alert/allergy warning(s) — click to inspect`,
                              )}
                            </span>
                          </div>
                          <ChevronRight className="h-4 w-4 text-[#DC2626] shrink-0" />
                        </button>
                      )}

                      <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-4 space-y-2">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <h3 className="text-[14px] font-bold text-slate-900">
                            {bi('L1 脱敏核心画像', 'L1 De-Identified Core Profile')}
                          </h3>
                          <div className="flex items-center gap-2 text-[12px] text-slate-600">
                            <StatusBadge
                              tone={detail.overview.l1_cache_hit ? 'verified' : 'info'}
                              label={
                                detail.overview.l1_cache_hit
                                  ? bi('Redis 热命中', 'Redis Hot Hit')
                                  : bi('PG 回源组装', 'PG Fallback Assembly')
                              }
                              compact
                            />
                            {detail.overview.assembly_latency_ms != null && (
                              <span className="font-mono tabular-nums">{detail.overview.assembly_latency_ms} ms</span>
                            )}
                          </div>
                        </div>
                        <p className="text-[14px] text-slate-800 leading-relaxed whitespace-pre-wrap break-words">
                          {detail.overview.l1_profile_summary
                            ? isEn
                              ? localizeClinicalText(detail.overview.l1_profile_summary, 'en')
                              : detail.overview.l1_profile_summary
                            : bi('暂无 L1 核心画像摘要。', 'No L1 core profile summary available.')}
                        </p>
                      </div>

                      <div className="rounded-xl border border-slate-200 bg-white p-4 space-y-2.5">
                        <h3 className="text-[14px] font-bold text-slate-900">{bi('在途照护计划', 'Active Care Plans')}</h3>
                        {detail.overview.active_care_plans.length === 0 ? (
                          <p className="text-[13px] text-slate-500">{bi('当前无在途照护计划。', 'No active care plans.')}</p>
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
                                    <span className="font-semibold text-slate-900">{renderRecordLabel(plan, locale)}</span>
                                    <div className="flex items-center gap-2 text-[12px]">
                                      {totalYuan !== null && (
                                        <span className="rounded-md bg-teal-50 border border-teal-200 px-2 py-0.5 font-mono font-semibold text-teal-800">
                                          {bi(
                                            `合计 ¥${totalYuan.toLocaleString('zh-CN')}`,
                                            `Total CNY ${totalYuan.toLocaleString('en-US')}`,
                                          )}
                                        </span>
                                      )}
                                      {updatedDate && <span className="text-slate-500 font-mono">{updatedDate}</span>}
                                    </div>
                                  </div>
                                  {planItems.length > 0 && (
                                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-1.5 pt-1 border-t border-slate-200/80">
                                      {planItems.map((pi, pIdx) => {
                                        const feeYuan = typeof pi.fee_cents === 'number' ? Math.round(pi.fee_cents / 100) : null
                                        const regionText = pi.region
                                          ? `${isEn ? localizeClinicalText(String(pi.region), 'en') : String(pi.region)} `
                                          : ''
                                        const nameText = isEn
                                          ? localizeClinicalText(String(pi.name || ''), 'en')
                                          : String(pi.name || '')
                                        return (
                                          <div
                                            key={pIdx}
                                            className="rounded-md bg-white border border-slate-200/80 px-2.5 py-1.5 text-[12px] flex items-center justify-between gap-2"
                                          >
                                            <span className="truncate text-slate-700">
                                              <span className="mr-1.5 inline-block rounded bg-slate-100 px-1.5 py-0.5 text-[11px] font-semibold text-slate-600">
                                                {bi(`第${String(pi.stage || 1)}阶段`, `Stage ${String(pi.stage || 1)}`)}
                                              </span>
                                              {regionText}
                                              <strong className="text-slate-900">{nameText}</strong>
                                            </span>
                                            {feeYuan !== null && (
                                              <span className="font-mono text-teal-700 font-semibold shrink-0">
                                                {isEn ? `CNY ${feeYuan}` : `¥${feeYuan}`}
                                              </span>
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

                      {detail.fees && (
                        <details className="rounded-xl border border-slate-200 bg-white p-4">
                          <summary className="cursor-pointer text-sm font-bold">
                            {bi(`费用与账单 · ${detail.fees.length} 笔`, `Billing & Charges · ${detail.fees.length} Record(s)`)}
                          </summary>
                          {detail.fees.length === 0 && (
                            <p className="text-sm mt-3">{bi('暂无已执行的收费项目', 'No executed billable items yet')}</p>
                          )}
                          {detail.fees.map((row) => (
                            <div key={row.encounter_id} className="flex flex-wrap gap-4 border-t mt-3 pt-3 text-sm tabular-nums">
                              <span>{formatDateTime(row.updated_at, locale)}</span>
                              <span>{bi(`应收 ¥${(row.total / 100).toFixed(2)}`, `Billed CNY ${(row.total / 100).toFixed(2)}`)}</span>
                              <span>{bi(`净收 ¥${(row.paid / 100).toFixed(2)}`, `Paid CNY ${(row.paid / 100).toFixed(2)}`)}</span>
                              <b>{bi(`待付 ¥${(row.due / 100).toFixed(2)}`, `Due CNY ${(row.due / 100).toFixed(2)}`)}</b>
                            </div>
                          ))}
                        </details>
                      )}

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
                            <span>
                              {bi(
                                '技术信息（内部患者标识 UUID、存储分层与来源映射）',
                                'Technical Metadata (Patient UUID, Storage Tier & Source Mapping)',
                              )}
                            </span>
                          </span>
                          <ChevronDown
                            className={cn('h-4 w-4 text-slate-500 transition-transform', showTechnical && 'rotate-180')}
                          />
                        </button>
                        {showTechnical && (
                          <div className="border-t border-slate-200 px-4 py-3 space-y-2 text-[12px]">
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <span className="text-slate-500">
                                {bi('内部患者标识 (patient_uuid)', 'Internal Patient ID (patient_uuid)')}
                              </span>
                              <div className="inline-flex items-center gap-1.5">
                                <code className="font-mono text-slate-800 break-all">{detail.technical.patient_uuid}</code>
                                <button
                                  type="button"
                                  onClick={() => void copyText(detail.technical.patient_uuid, bi('内部患者 UUID', 'Patient UUID'))}
                                  className="rounded p-1 text-slate-500 hover:bg-slate-200/70 cursor-pointer"
                                  aria-label={bi('复制患者 UUID', 'Copy Patient UUID')}
                                >
                                  <Copy className="h-3.5 w-3.5" />
                                </button>
                              </div>
                            </div>
                            <div className="flex justify-between gap-2">
                              <span className="text-slate-500">{bi('稳定脱敏编号', 'Stable De-ID Code')}</span>
                              <span className="font-mono text-slate-800">{detail.identity.stable_code}</span>
                            </div>
                            <div className="flex justify-between gap-2">
                              <span className="text-slate-500">{bi('来源系统 / 病历号', 'Source System / MRN')}</span>
                              <span className="font-mono text-slate-800">
                                {detail.technical.source_system} · {detail.technical.source_patient_id || bi('未建立映射', 'Not Mapped')}
                              </span>
                            </div>
                            <div className="flex justify-between gap-2">
                              <span className="text-slate-500">
                                {bi('存储温度分层 / 画像版本', 'Storage Tier / Profile Version')}
                              </span>
                              <span className="font-mono text-slate-800">
                                {detail.technical.storage_tier} · v{detail.technical.l1_summary_version}
                              </span>
                            </div>
                            <div className="flex justify-between gap-2">
                              <span className="text-slate-500">{bi('最近更新时间', 'Last Updated')}</span>
                              <span className="font-mono text-slate-800">
                                {detail.technical.updated_at ? formatDateTime(detail.technical.updated_at, locale) : '—'}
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
                          {bi(
                            `已按当前角色最小权限策略隐藏 ${detail.visits.redacted_count} 条受限隐私临床记录，仅接诊医护可见完整明细。`,
                            `${detail.visits.redacted_count} sensitive clinical record(s) redacted under least-privilege policy. Full details are visible only to treating clinicians.`,
                          )}
                        </div>
                      )}

                      {detail.visits.items.length === 0 ? (
                        <div className="rounded-xl border border-dashed border-slate-300 p-8 text-center text-[14px] text-slate-600">
                          {bi('当前授权视图下暂无就诊临床记录。', 'No clinical visit records available under current access scope.')}
                        </div>
                      ) : (
                        detail.visits.items.map((ev) => {
                          const rawBadge = getVerificationBadgeProps(ev.verification_status)
                          const badgeLabel =
                            isEn && /[\u4e00-\u9fff]/.test(rawBadge.label)
                              ? localizeOutcomeLabel(ev.verification_status, 'en') || localizeClinicalText(rawBadge.label, 'en')
                              : rawBadge.label
                          const eventTypeText = clinicalLabel(ev.event_type, locale)
                          const stdCodeText = ev.standard_code ? clinicalLabel(ev.standard_code, locale) : null
                          const citationDisplay = isEn ? ev.citation.replace(/\[依据:/g, '[Ref:') : ev.citation
                          return (
                            <div key={ev.event_id} className="rounded-xl border border-slate-200 bg-white p-4 space-y-2">
                              <div className="flex flex-wrap items-center justify-between gap-2">
                                <div className="flex flex-wrap items-center gap-2">
                                  <span className="font-mono text-[13px] font-semibold text-slate-900 tabular-nums">
                                    {formatVisitDate(ev.encounter_date, locale)}
                                  </span>
                                  <span className="rounded-md bg-[#F0F9FF] border border-[#BAE6FD] px-2 py-0.5 font-mono text-[12px] font-bold text-[#0369A1]">
                                    {ev.anatomical_site === 'ALL'
                                      ? bi('牙位 全口', 'Full Mouth')
                                      : bi(`牙位 ${ev.anatomical_site}`, `Tooth #${ev.anatomical_site}`)}
                                  </span>
                                  <span className="rounded-md bg-slate-100 px-2 py-0.5 font-mono text-[12px] text-slate-700">
                                    {isEn ? localizeClinicalText(eventTypeText, 'en') : eventTypeText}
                                  </span>
                                  <StatusBadge tone={rawBadge.tone} label={badgeLabel} compact />
                                </div>
                                {stdCodeText && (
                                  <span className="font-mono text-[12px] text-slate-600">
                                    {isEn ? localizeClinicalText(stdCodeText, 'en') : stdCodeText}
                                  </span>
                                )}
                              </div>

                              <p className="text-[14px] text-slate-800 leading-relaxed break-words">
                                {isEn ? localizeClinicalText(ev.description, 'en') : ev.description}
                              </p>

                              <div className="flex flex-wrap items-center justify-between gap-2 pt-1 text-[12px] text-slate-500 font-mono">
                                <span>
                                  {bi('门店', 'Clinic')} {localizeBranchName(ev.branch_id, locale)}
                                  {ev.attending_doctor_id ? bi(' · 主治医生', ' · Attending Dentist') : ''}
                                  {ev.verified_by_billing ? bi(' · 账单核实', ' · Billing Verified') : ''}
                                </span>
                                <button
                                  type="button"
                                  onClick={() => void copyText(ev.citation, bi('临床溯源引用', 'Clinical Citation'))}
                                  className="inline-flex items-center gap-1 text-[#0F766E] hover:underline cursor-pointer"
                                >
                                  <Copy className="h-3 w-3" />
                                  <span>{citationDisplay}</span>
                                </button>
                              </div>
                            </div>
                          )
                        })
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
                            {bi(
                              `已启用分诊最小权限裁剪：自动隐藏 ${detail.alerts.redacted_items_count} 项受限隐私病史，保留过敏与关键安全分诊提示。`,
                              `Least-privilege triage redaction active: ${detail.alerts.redacted_items_count} sensitive history item(s) hidden while preserving allergy and safety alerts.`,
                            )}
                          </span>
                        </div>
                      )}

                      <div className="rounded-xl border border-slate-200 bg-white p-4 space-y-2.5">
                        <h3 className="text-[14px] font-bold text-slate-900">{bi('高危临床警示', 'High-Risk Clinical Alerts')}</h3>
                        {detail.alerts.clinical_alerts.length === 0 ? (
                          <p className="text-[13px] text-slate-500">
                            {bi('当前无高危临床警示。', 'No high-risk clinical alerts.')}
                          </p>
                        ) : (
                          <ul className="space-y-2">
                            {detail.alerts.clinical_alerts.map((item, idx) => (
                              <li
                                key={idx}
                                className="rounded-lg border border-[#FCA5A5] bg-[#FEF2F2] px-3.5 py-2.5 text-[13px] font-medium text-[#991B1B]"
                              >
                                {renderRecordLabel(item, locale)}
                              </li>
                            ))}
                          </ul>
                        )}
                      </div>

                      <div className="rounded-xl border border-slate-200 bg-white p-4 space-y-2.5">
                        <h3 className="text-[14px] font-bold text-slate-900">{bi('过敏史记录', 'Allergy History')}</h3>
                        {detail.alerts.allergies.length === 0 ? (
                          <p className="text-[13px] text-slate-500">
                            {bi('未记录明确药物或材料过敏史。', 'No documented drug or material allergies.')}
                          </p>
                        ) : (
                          <ul className="space-y-2">
                            {detail.alerts.allergies.map((item, idx) => (
                              <li
                                key={idx}
                                className="rounded-lg border border-[#FCD34D] bg-[#FFFBEB] px-3.5 py-2.5 text-[13px] font-medium text-[#92400E]"
                              >
                                {renderRecordLabel(item, locale)}
                              </li>
                            ))}
                          </ul>
                        )}
                      </div>

                      <div className="rounded-xl border border-slate-200 bg-white p-4 space-y-2.5">
                        <h3 className="text-[14px] font-bold text-slate-900">{bi('全身基础病史', 'Systemic Conditions')}</h3>
                        {detail.alerts.systemic_conditions.length === 0 ? (
                          <p className="text-[13px] text-slate-500">
                            {bi('当前无已核实全身基础病史。', 'No verified systemic conditions.')}
                          </p>
                        ) : (
                          <ul className="space-y-2">
                            {detail.alerts.systemic_conditions.map((item, idx) => (
                              <li
                                key={idx}
                                className="rounded-lg border border-slate-200 bg-slate-50 px-3.5 py-2.5 text-[13px] text-slate-800"
                              >
                                {renderRecordLabel(item, locale)}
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
