import { useCallback, useEffect, useRef, useState } from 'react'
import { ArrowLeft, Bot, FileSearch2, KeyRound, Lock, Plug, ShieldOff } from 'lucide-react'
import { useI18n } from '../../../shared/i18n'
import { localizeClinicalText } from '../../../shared/i18nData'
import { api, ApiError, classifyApiError, isAbortError, type RequestErrorInfo } from '../lib/api'
import { cn } from '../lib/utils'
import type { DiagnosticsCapabilities, DiagnosticsTab, DiagnosticSyntheticPatient, OperatorSession } from '../types/api'
import { ServiceStateBanner } from '../components/StatusBadge'

import { AgentDiagnosticPanel } from '../components/diagnostics/AgentDiagnosticPanel'
import { CleaningPreviewPanel } from '../components/diagnostics/CleaningPreviewPanel'
import { McpConnectionPanel } from '../components/diagnostics/McpConnectionPanel'

interface DiagnosticsPageProps {
  session: OperatorSession
  activeTab: DiagnosticsTab
  onTabChange: (tab: DiagnosticsTab) => void
  onBackToWorkbench: () => void
  onOpenSettings: () => void
  onInspectTrace: (traceId: string) => void
  initialPatientId?: string | null
  onClearInitialPatientId?: () => void
  onCapabilitiesResolved?: (caps: DiagnosticsCapabilities | null) => void
}

function localizeEnvLabel(label: string | null | undefined, isEn: boolean): string {
  if (!label) return isEn ? 'Synthetic Data Sandbox' : '合成数据沙箱'
  if (!isEn) return label
  if (label.trim() === '合成数据沙箱') return 'Synthetic Data Sandbox'
  return localizeClinicalText(label, 'en')
}

export function DiagnosticsPage({
  session,
  activeTab,
  onTabChange,
  onBackToWorkbench,
  onOpenSettings,
  onInspectTrace,
  initialPatientId,
  onClearInitialPatientId,
  onCapabilitiesResolved,
}: DiagnosticsPageProps) {
  const { isEn, bi } = useI18n()
  const sessionKey = `${session.tenantId}|${session.branchId}|${session.operatorId}|${session.operatorRole}|${session.apiKey}|${session.bearerToken}`

  const [capabilities, setCapabilities] = useState<DiagnosticsCapabilities | null>(null)
  const [loadingCap, setLoadingCap] = useState(true)
  const [capError, setCapError] = useState<RequestErrorInfo | null>(null)
  const [capStatus, setCapStatus] = useState<number | null>(null)
  const [capErrorCode, setCapErrorCode] = useState<string | null>(null)
  const [reloadKey, setReloadKey] = useState(0)

  // 合成患者目录（仅在确认具备诊断权限后加载，失去权限时立即清空）
  const [patients, setPatients] = useState<DiagnosticSyntheticPatient[]>([])
  const [patientsError, setPatientsError] = useState<RequestErrorInfo | null>(null)
  const [invalidPatientNotice, setInvalidPatientNotice] = useState(false)

  const capSeqRef = useRef(0)
  const patSeqRef = useRef(0)
  const capCbRef = useRef(onCapabilitiesResolved)
  capCbRef.current = onCapabilitiesResolved

  // 切换身份/凭证时立刻清空旧实验数据并重新校验诊断能力
  useEffect(() => {
    const controller = new AbortController()
    const seq = ++capSeqRef.current
    setLoadingCap(true)
    setCapabilities(null)
    setPatients([])
    setPatientsError(null)
    setInvalidPatientNotice(false)
    setCapError(null)
    setCapStatus(null)
    setCapErrorCode(null)

    const run = async () => {
      try {
        const res = await api.getDiagnosticsCapabilities(session, controller.signal)
        if (controller.signal.aborted || seq !== capSeqRef.current) return
        setCapabilities(res)
        capCbRef.current?.(res)
      } catch (err) {
        if (isAbortError(err) || seq !== capSeqRef.current) return
        setCapabilities(null)
        setPatients([])
        capCbRef.current?.(null)
        if (err instanceof ApiError) {
          setCapStatus(err.status)
          setCapErrorCode(err.errorCode)
        }
        setCapError(classifyApiError(err, bi('无法获取测试与诊断能力', 'Failed to retrieve diagnostics capabilities')))
      } finally {
        if (seq === capSeqRef.current) setLoadingCap(false)
      }
    }
    void run()
    return () => controller.abort()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sessionKey, reloadKey])

  // 取得能力后拉取隔离合成患者目录，并核验来自旧链接的 initialPatientId 是否有效
  useEffect(() => {
    if (!capabilities?.enabled) {
      setPatients([])
      return
    }
    const controller = new AbortController()
    const seq = ++patSeqRef.current
    setPatientsError(null)

    const run = async () => {
      try {
        const res = await api.listDiagnosticsPatients(session, { page: 1, limit: 120 }, controller.signal)
        if (controller.signal.aborted || seq !== patSeqRef.current) return
        setPatients(res.items)
        if (initialPatientId) {
          const valid = res.items.some((p) => p.patient_uuid === initialPatientId)
          setInvalidPatientNotice(!valid)
        }
      } catch (err) {
        if (!isAbortError(err) && seq === patSeqRef.current) {
          setPatients([])
          setPatientsError(classifyApiError(err, bi('加载合成虚拟患者目录失败', 'Failed to load synthetic patient directory')))
        }
      }
    }
    void run()
    return () => controller.abort()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [capabilities?.enabled, sessionKey, initialPatientId])

  const handleDismissInvalidPatient = useCallback(() => {
    setInvalidPatientNotice(false)
    onClearInitialPatientId?.()
  }, [onClearInitialPatientId])

  const localizedCapError = capError && isEn ? { ...capError, message: localizeClinicalText(capError.message, 'en') } : capError
  const localizedPatientsError =
    patientsError && isEn ? { ...patientsError, message: localizeClinicalText(patientsError.message, 'en') } : patientsError

  return (
    <div className="space-y-4 min-w-0 max-w-[1440px] mx-auto">
      {/* 页头：标题 + 合成数据沙箱徽标 + 返回工作台链接 */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3 min-w-0">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2.5">
            <h1 className="text-[24px] leading-8 font-bold tracking-tight text-[#17253A]">
              {bi('测试与诊断', 'Testing & Diagnostics')}
            </h1>
            {capabilities?.enabled && (
              <span className="inline-flex items-center rounded-full border border-[#0F766E]/40 bg-[#ECFDF5] px-2.5 py-0.5 text-[12px] font-semibold text-[#0F766E]">
                {localizeEnvLabel(capabilities.environment_label, isEn)}
              </span>
            )}
          </div>
          <p className="text-[14px] leading-[22px] text-[#475569] mt-0.5">
            {bi(
              '验证对话供数、清洗预演与 MCP 接入（仅限授权管理员在隔离合成环境使用）',
              'Verify dialog data supply, isolated cleaning dry-runs, and MCP connectivity (authorized admins in isolated sandbox only)',
            )}
          </p>
        </div>

        <button
          type="button"
          onClick={onBackToWorkbench}
          className="self-start sm:self-auto min-h-[44px] inline-flex items-center gap-1.5 rounded-xl border border-[#D9E3EC] bg-white px-3.5 py-2 text-[14px] font-semibold text-[#17253A] hover:border-[#0F766E] hover:text-[#0F766E] cursor-pointer shrink-0"
        >
          <ArrowLeft className="h-4 w-4" />
          <span>{bi('返回工作台', 'Back to Workbench')}</span>
        </button>
      </div>

      {/* 权限与能力状态门控 */}
      {loadingCap ? (
        <div className="diag-panel p-10 text-center text-[14px] text-[#475569]">
          {bi('正在核验当前身份的隔离诊断权限…', 'Verifying isolated diagnostics authorization for current session…')}
        </div>
      ) : !capabilities?.enabled ? (
        <section className="diag-panel p-8 space-y-4" role="alert">
          {capStatus === 401 ? (
            <div className="space-y-3">
              <div className="flex items-center gap-2.5 text-[#17253A]">
                <KeyRound className="h-6 w-6 text-[#0F766E]" />
                <h2 className="text-[18px] font-bold">
                  {bi('需要已核验的隔离管理员凭证（HTTP 401）', 'Verified Isolated Admin Credentials Required (HTTP 401)')}
                </h2>
              </div>
              <p className="text-[14px] leading-[22px] text-[#475569] max-w-[640px]">
                {bi(
                  '「测试与诊断」强制校验已注册的隔离管理员 API Key 或 Bearer JWT，不会仅凭可编辑的界面角色切换放行。请打开身份与凭证抽屉填入管理员凭证后重试。',
                  'Diagnostics enforces a registered isolated Admin API Key or Bearer JWT and never trusts UI role switches alone. Open Credentials to provide an admin credential and retry.',
                )}
              </p>
              <div className="flex flex-wrap items-center gap-2.5 pt-1">
                <button
                  type="button"
                  onClick={onOpenSettings}
                  className="min-h-[44px] inline-flex items-center gap-2 rounded-xl bg-[#0F766E] px-4 py-2 text-[14px] font-semibold text-white hover:bg-[#115E59] cursor-pointer"
                >
                  <KeyRound className="h-4 w-4" />
                  <span>{bi('更新登录凭证', 'Update Credentials')}</span>
                </button>
                <button
                  type="button"
                  onClick={() => setReloadKey((k) => k + 1)}
                  className="min-h-[44px] inline-flex items-center rounded-xl border border-[#D9E3EC] bg-white px-4 py-2 text-[14px] font-semibold text-[#17253A] hover:border-[#0F766E] cursor-pointer"
                >
                  {bi('重新检查权限', 'Re-check Access')}
                </button>
              </div>
            </div>
          ) : capStatus === 403 ? (
            <div className="space-y-3">
              <div className="flex items-center gap-2.5 text-[#DC2626]">
                <Lock className="h-6 w-6" />
                <h2 className="text-[18px] font-bold">
                  {bi('当前身份无诊断权限（HTTP 403）', 'Diagnostics Access Denied (HTTP 403)')}
                </h2>
              </div>
              <p className="text-[14px] leading-[22px] text-[#475569] max-w-[640px]">
                {localizedCapError?.message ||
                  bi(
                    '当前账号角色或凭证范围不允许访问「测试与诊断」，请切换至具备隔离管理员权限的凭证。',
                    'Your current role or credential scope is not authorized for Diagnostics. Switch to an isolated Admin credential.',
                  )}
              </p>
              <div className="flex flex-wrap items-center gap-2.5 pt-1">
                <button
                  type="button"
                  onClick={onOpenSettings}
                  className="min-h-[44px] inline-flex items-center gap-2 rounded-xl border border-[#D9E3EC] bg-white px-4 py-2 text-[14px] font-semibold text-[#17253A] hover:border-[#0F766E] cursor-pointer"
                >
                  {bi('切换身份 / 凭证', 'Switch Identity / Credentials')}
                </button>
                <button
                  type="button"
                  onClick={onBackToWorkbench}
                  className="min-h-[44px] inline-flex items-center rounded-xl bg-[#0F766E] px-4 py-2 text-[14px] font-semibold text-white hover:bg-[#115E59] cursor-pointer"
                >
                  {bi('返回工作台', 'Back to Workbench')}
                </button>
              </div>
            </div>
          ) : capStatus === 404 || capErrorCode === 'DIAGNOSTICS_DISABLED' ? (
            <div className="space-y-3">
              <div className="flex items-center gap-2.5 text-[#475569]">
                <ShieldOff className="h-6 w-6" />
                <h2 className="text-[18px] font-bold text-[#17253A]">
                  {bi('当前实例未开启测试与诊断', 'Diagnostics Disabled on This Instance')}
                </h2>
              </div>
              <p className="text-[14px] leading-[22px] text-[#475569] max-w-[640px]">
                {bi(
                  '为防止实验流量影响生产数据，「测试与诊断」在生产实例默认关闭。仅可在独立配置的合成沙箱实例中开启后访问。',
                  'To protect production data from experimental traffic, Diagnostics is disabled by default in production and only available in dedicated synthetic sandbox instances.',
                )}
              </p>
              <button
                type="button"
                onClick={onBackToWorkbench}
                className="min-h-[44px] inline-flex items-center rounded-xl bg-[#0F766E] px-4 py-2 text-[14px] font-semibold text-white hover:bg-[#115E59] cursor-pointer"
              >
                {bi('返回工作台', 'Back to Workbench')}
              </button>
            </div>
          ) : (
            <ServiceStateBanner
              error={
                localizedCapError || {
                  phase: 'error',
                  httpStatus: 503,
                  errorCode: 'DIAGNOSTICS_UNAVAILABLE',
                  message: bi('暂时无法验证测试与诊断权限，请稍后重试', 'Unable to verify diagnostics access right now. Please try again later.'),
                  retryAfter: null,
                  occurredAt: new Date().toISOString(),
                }
              }
              title={bi('测试与诊断能力检测失败', 'Diagnostics Capability Check Failed')}
              onRetry={() => setReloadKey((k) => k + 1)}
              retrying={loadingCap}
            />
          )}
        </section>
      ) : (
        <>
          {/* 全宽页签栏（键盘左右切换） */}
          <DiagnosticsTabs
            activeTab={activeTab}
            availableTabs={capabilities.tabs}
            onChange={onTabChange}
          />

          {activeTab === 'agent' && (
            <AgentDiagnosticPanel
              session={session}
              capabilities={capabilities}
              patients={patients}
              patientsError={localizedPatientsError}
              initialPatientId={initialPatientId}
              invalidInitialPatientNotice={invalidPatientNotice}
              onDismissInvalidPatient={handleDismissInvalidPatient}
              onInspectTrace={onInspectTrace}
            />
          )}

          {activeTab === 'cleaning' && (
            <CleaningPreviewPanel
              session={session}
              patients={patients}
              patientsError={localizedPatientsError}
            />
          )}

          {activeTab === 'mcp' && <McpConnectionPanel session={session} />}
        </>
      )}
    </div>
  )
}

interface DiagnosticsTabsProps {
  activeTab: DiagnosticsTab
  availableTabs?: DiagnosticsTab[]
  onChange: (tab: DiagnosticsTab) => void
}

export function DiagnosticsTabs({ activeTab, availableTabs, onChange }: DiagnosticsTabsProps) {
  const { bi } = useI18n()
  const buttonRefs = useRef<(HTMLButtonElement | null)[]>([])

  const tabItems: { id: DiagnosticsTab; label: string; icon: typeof Bot }[] = [
    { id: 'agent', label: bi('Agent 诊断', 'Agent Diagnostics'), icon: Bot },
    { id: 'cleaning', label: bi('清洗预演', 'Cleaning Dry-Run'), icon: FileSearch2 },
    { id: 'mcp', label: bi('MCP 接入', 'MCP Connectivity'), icon: Plug },
  ]

  const visibleTabs = availableTabs?.length
    ? tabItems.filter((item) => availableTabs.includes(item.id))
    : tabItems

  const handleKeyDown = (e: React.KeyboardEvent<HTMLButtonElement>, idx: number) => {
    if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft' && e.key !== 'Home' && e.key !== 'End') return
    e.preventDefault()
    let nextIdx = idx
    if (e.key === 'ArrowRight') nextIdx = (idx + 1) % visibleTabs.length
    if (e.key === 'ArrowLeft') nextIdx = (idx - 1 + visibleTabs.length) % visibleTabs.length
    if (e.key === 'Home') nextIdx = 0
    if (e.key === 'End') nextIdx = visibleTabs.length - 1
    const nextTab = visibleTabs[nextIdx]
    if (nextTab) {
      onChange(nextTab.id)
      buttonRefs.current[nextIdx]?.focus()
    }
  }

  return (
    <div
      role="tablist"
      aria-label={bi('测试与诊断页签', 'Diagnostics Tabs')}
      className="flex items-center gap-1 border-b border-[#D9E3EC] overflow-x-auto"
    >
      {visibleTabs.map((item, idx) => {
        const Icon = item.icon
        const active = activeTab === item.id
        return (
          <button
            key={item.id}
            ref={(el) => {
              buttonRefs.current[idx] = el
            }}
            id={`diag-tab-${item.id}`}
            role="tab"
            type="button"
            aria-selected={active}
            aria-controls={`diag-panel-${item.id}`}
            tabIndex={active ? 0 : -1}
            onClick={() => onChange(item.id)}
            onKeyDown={(e) => handleKeyDown(e, idx)}
            className={cn(
              'relative inline-flex items-center gap-2 px-4 min-h-[44px] text-[14px] font-semibold whitespace-nowrap shrink-0 transition-colors cursor-pointer rounded-t-lg',
              active
                ? 'text-[#0F766E]'
                : 'text-[#475569] hover:text-[#17253A] hover:bg-white/60',
            )}
          >
            <Icon className="h-4 w-4 shrink-0" />
            <span>{item.label}</span>
            {active && (
              <span
                aria-hidden="true"
                className="absolute bottom-0 left-2 right-2 h-[2.5px] rounded-full bg-[#0F766E]"
              />
            )}
          </button>
        )
      })}
    </div>
  )
}
