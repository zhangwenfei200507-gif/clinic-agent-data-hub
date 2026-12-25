import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { AlertTriangle, Bot, Info, Play, RotateCcw, Send, Square, User } from 'lucide-react'
import { toast } from 'sonner'
import { api, isAbortError } from '../../lib/api'
import { classifyApiError, type RequestErrorInfo } from '../../lib/api'
import { cn } from '../../lib/utils'
import type { OperatorSession } from '../../types/api'
import type { DiagnosticAssertion, DiagnosticCaseInfo, DiagnosticEvidenceItem, DiagnosticRunResult, DiagnosticsCapabilities, DiagnosticSyntheticPatient, DiagnosticTurnRecord, DiagnosticVerdict } from '../../types/api'
import { ServiceStateBanner } from '../StatusBadge'
import { StatusBadge } from '../StatusBadge'

interface AgentDiagnosticPanelProps {
  session: OperatorSession
  capabilities: DiagnosticsCapabilities
  patients: DiagnosticSyntheticPatient[]
  patientsError: RequestErrorInfo | null
  initialPatientId?: string | null
  invalidInitialPatientNotice?: boolean
  onDismissInvalidPatient?: () => void
  onInspectTrace: (traceId: string) => void
}

interface FreeChatMessage {
  id: string
  sender: 'user' | 'agent'
  text: string
  isError?: boolean
}

function outcomeBadge(outcome: DiagnosticAssertion['outcome']) {
  if (outcome === 'passed') return { tone: 'verified' as const, label: '通过' }
  if (outcome === 'failed') return { tone: 'conflict' as const, label: '未通过' }
  if (outcome === 'skipped') return { tone: 'neutral' as const, label: '跳过' }
  return { tone: 'neutral' as const, label: '未验收' }
}

export function AgentDiagnosticPanel({
  session,
  capabilities,
  patients,
  patientsError,
  initialPatientId,
  invalidInitialPatientNotice,
  onDismissInvalidPatient,
  onInspectTrace,
}: AgentDiagnosticPanelProps) {
  const sessionKey = `${session.tenantId}|${session.branchId}|${session.operatorId}|${session.operatorRole}|${session.apiKey}|${session.bearerToken}`

  // 运行控制条状态
  const [role, setRole] = useState<'FRONT_DESK' | 'DOCTOR'>('FRONT_DESK')
  const [selectedPatientUuid, setSelectedPatientUuid] = useState<string>('')
  const [cases, setCases] = useState<DiagnosticCaseInfo[]>([])
  const [casesError, setCasesError] = useState<RequestErrorInfo | null>(null)
  const [selectedCaseId, setSelectedCaseId] = useState<string>('')

  // 模式视图：场景运行与自由对话严格分离会话范围
  const [activeView, setActiveView] = useState<'idle' | 'scenario' | 'free'>('idle')

  // 场景运行状态
  const [scenarioRun, setScenarioRun] = useState<DiagnosticRunResult | null>(null)
  const [scenarioRunning, setScenarioRunning] = useState(false)
  const [scenarioError, setScenarioError] = useState<RequestErrorInfo | null>(null)
  const [cancellingRun, setCancellingRun] = useState(false)

  // 自由对话状态（独立会话范围）
  const [freeSessionId, setFreeSessionId] = useState<string | null>(null)
  const [freeMessages, setFreeMessages] = useState<FreeChatMessage[]>([])
  const [freeInput, setFreeInput] = useState('')
  const [freeSending, setFreeSending] = useState(false)
  const [freeClearing, setFreeClearing] = useState(false)
  const [freeError, setFreeError] = useState<RequestErrorInfo | null>(null)
  const [clearError, setClearError] = useState<RequestErrorInfo | null>(null)
  const [freeEvidence, setFreeEvidence] = useState<DiagnosticEvidenceItem[]>([])
  const [freeMeta, setFreeMeta] = useState<{
    model: string | null
    guardrailPassed: boolean | null
    totalLatencyMs: number | null
    memoryLatencyMs: number | null
    totalTokens: number | null
    traceId: string | null
    checkedAt: string | null
  } | null>(null)

  const reqGenRef = useRef(0)
  const pollTimerRef = useRef<number | null>(null)
  const abortRef = useRef<AbortController | null>(null)
  const chatScrollRef = useRef<HTMLDivElement | null>(null)

  const stopPollingAndAbort = useCallback(() => {
    if (pollTimerRef.current !== null) {
      window.clearTimeout(pollTimerRef.current)
      pollTimerRef.current = null
    }
    abortRef.current?.abort()
    abortRef.current = null
  }, [])

  // 仅在取得合成患者目录后尝试预选来自旧链接的患者
  useEffect(() => {
    if (!initialPatientId) return
    if (patients.some((p) => p.patient_uuid === initialPatientId)) {
      setSelectedPatientUuid(initialPatientId)
    }
  }, [initialPatientId, patients])

  // 加载服务端维护的场景目录
  useEffect(() => {
    const controller = new AbortController()
    setCasesError(null)
    void api
      .listDiagnosticsCases(session, controller.signal)
      .then((res) => {
        if (controller.signal.aborted) return
        setCases(res.items)
        setSelectedCaseId((prev) => {
          if (prev && res.items.some((c) => c.case_id === prev)) return prev
          const stock = res.items.find((c) => c.case_id === 'DIAG-STOCK-FRESHNESS')
          return stock?.case_id || res.items[0]?.case_id || ''
        })
      })
      .catch((err) => {
        if (!isAbortError(err)) {
          setCases([])
          setCasesError(classifyApiError(err, '加载诊断场景目录失败'))
        }
      })
    return () => controller.abort()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sessionKey])

  // 切换角色、患者、租户或凭证时：立即作废在途请求并重建自由会话与证据状态
  const scopeKey = `${sessionKey}|${role}|${selectedPatientUuid}`
  const prevScopeRef = useRef(scopeKey)
  useEffect(() => {
    if (prevScopeRef.current === scopeKey) return
    prevScopeRef.current = scopeKey
    reqGenRef.current += 1
    stopPollingAndAbort()
    setScenarioRunning(false)
    setFreeSending(false)
    setFreeSessionId(null)
    setFreeMessages([])
    setFreeEvidence([])
    setFreeMeta(null)
    setFreeError(null)
    setClearError(null)
    setScenarioError(null)
    if (activeView === 'free') {
      setActiveView('idle')
    }
  }, [scopeKey, stopPollingAndAbort, activeView])

  // 页签卸载时停止一切轮询和在途请求
  useEffect(() => {
    return () => {
      reqGenRef.current += 1
      stopPollingAndAbort()
    }
  }, [stopPollingAndAbort])

  const selectedCase = useMemo(
    () => cases.find((c) => c.case_id === selectedCaseId) || null,
    [cases, selectedCaseId],
  )

  const scrollChatBottom = () => {
    window.requestAnimationFrame(() => {
      const box = chatScrollRef.current
      if (box) box.scrollTop = box.scrollHeight
    })
  }

  const isBusy = scenarioRunning || freeSending || freeClearing

  // 运行服务端固定场景（与自由发送严格互斥）
  const handleRunScenario = async () => {
    if (!selectedCase || isBusy) return
    reqGenRef.current += 1
    const myGen = reqGenRef.current
    stopPollingAndAbort()
    const controller = new AbortController()
    abortRef.current = controller

    setActiveView('scenario')
    setScenarioRunning(true)
    setScenarioError(null)
    setScenarioRun(null)

    const clientReqId = `ui_${selectedCase.case_id}_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`
    try {
      const initial = await api.createDiagnosticsRun(
        session,
        {
          case_id: selectedCase.case_id,
          client_request_id: clientReqId,
          patient_uuid: selectedCase.fixed_patient ? undefined : selectedPatientUuid || undefined,
        },
        controller.signal,
      )
      if (controller.signal.aborted || myGen !== reqGenRef.current) return
      setScenarioRun(initial)
      scrollChatBottom()

      // 轮询运行终态（离开页签、切换身份或终态立即停止）
      const poll = async (runId: string) => {
        if (myGen !== reqGenRef.current) return
        const pollCtrl = new AbortController()
        abortRef.current = pollCtrl
        try {
          const cur = await api.getDiagnosticsRun(session, runId, pollCtrl.signal)
          if (pollCtrl.signal.aborted || myGen !== reqGenRef.current) return
          setScenarioRun(cur)
          scrollChatBottom()
          if (cur.status === 'completed' || cur.status === 'failed' || cur.status === 'cancelled') {
            setScenarioRunning(false)
            setCancellingRun(false)
            return
          }
          pollTimerRef.current = window.setTimeout(() => void poll(runId), 900)
        } catch (err) {
          if (isAbortError(err) || myGen !== reqGenRef.current) return
          setScenarioError(classifyApiError(err, '轮询诊断场景状态失败'))
          setScenarioRunning(false)
          setCancellingRun(false)
        }
      }

      if (initial.status === 'queued' || initial.status === 'running') {
        pollTimerRef.current = window.setTimeout(() => void poll(initial.run_id), 650)
      } else {
        setScenarioRunning(false)
      }
    } catch (err) {
      if (isAbortError(err) || myGen !== reqGenRef.current) return
      setScenarioError(classifyApiError(err, '启动诊断场景失败'))
      setScenarioRunning(false)
    }
  }

  // 取消正在运行的场景（仅后端确认取消后才显示「已取消」）
  const handleCancelScenario = async () => {
    if (!scenarioRun || !scenarioRunning || cancellingRun) return
    setCancellingRun(true)
    try {
      const updated = await api.cancelDiagnosticsRun(session, scenarioRun.run_id)
      setScenarioRun(updated)
      if (updated.status === 'cancelled') {
        stopPollingAndAbort()
        setScenarioRunning(false)
        setCancellingRun(false)
      }
    } catch (err) {
      toast.error(classifyApiError(err, '取消场景请求失败').message)
      setCancellingRun(false)
    }
  }

  // 自由测试对话（独立会话，与场景运行互斥，固定 auto_feedback=false）
  const handleSendFreeMessage = async (e?: React.FormEvent) => {
    e?.preventDefault()
    const text = freeInput.trim()
    if (!text || isBusy) return

    reqGenRef.current += 1
    const myGen = reqGenRef.current
    stopPollingAndAbort()
    const controller = new AbortController()
    abortRef.current = controller

    setActiveView('free')
    setFreeSending(true)
    setFreeError(null)
    setClearError(null)
    setFreeInput('')
    setFreeMessages((prev) => [...prev, { id: `u_${Date.now()}`, sender: 'user', text }])
    scrollChatBottom()

    try {
      const res = await api.diagnosticsChat(
        session,
        {
          role,
          patient_uuid: selectedPatientUuid || '',
          session_id: freeSessionId,
          message: text,
        },
        controller.signal,
      )
      if (controller.signal.aborted || myGen !== reqGenRef.current) return
      setFreeSessionId(res.session_id)
      setFreeMessages((prev) => [...prev, { id: `a_${Date.now()}`, sender: 'agent', text: res.reply }])
      setFreeEvidence(res.evidence || [])
      setFreeMeta({
        model: res.model || null,
        guardrailPassed: res.guardrail_passed,
        totalLatencyMs: res.total_latency_ms,
        memoryLatencyMs: res.memory_latency_ms,
        totalTokens: res.token_usage?.total_tokens ?? null,
        traceId: res.trace_id || null,
        checkedAt: res.checked_at || null,
      })
      scrollChatBottom()
    } catch (err) {
      if (isAbortError(err) || myGen !== reqGenRef.current) return
      const errInfo = classifyApiError(err, '自由诊断对话请求失败')
      setFreeError(errInfo)
      setFreeMessages((prev) => [
        ...prev,
        { id: `e_${Date.now()}`, sender: 'agent', text: errInfo.message, isError: true },
      ])
    } finally {
      if (myGen === reqGenRef.current) {
        setFreeSending(false)
      }
    }
  }

  // 清空自由会话（必须等后端 API 确认成功后再清空）
  const handleClearFreeSession = async () => {
    if (isBusy) return
    setClearError(null)
    if (!freeSessionId) {
      setFreeMessages([])
      setFreeEvidence([])
      setFreeMeta(null)
      setFreeError(null)
      if (activeView === 'free') setActiveView('idle')
      toast.success('已清空本地测试对话')
      return
    }
    setFreeClearing(true)
    try {
      await api.clearDiagnosticsSession(session, freeSessionId)
      setFreeSessionId(null)
      setFreeMessages([])
      setFreeEvidence([])
      setFreeMeta(null)
      setFreeError(null)
      if (activeView === 'free') setActiveView('idle')
      toast.success('服务端已确认清空当前诊断会话')
    } catch (err) {
      const errInfo = classifyApiError(err, '清空诊断会话失败，原会话状态已保留')
      setClearError(errInfo)
      toast.error(errInfo.message)
    } finally {
      setFreeClearing(false)
    }
  }

  // 计算当前右栏展示数据（严格以当前激活视图的真实响应为准）
  const isScenarioView = activeView === 'scenario'
  const lastScenarioTurn: DiagnosticTurnRecord | null =
    isScenarioView && scenarioRun && scenarioRun.turns.length > 0
      ? scenarioRun.turns[scenarioRun.turns.length - 1]
      : null

  const rightHasRun = isScenarioView
    ? Boolean(scenarioRun && (scenarioRun.turns.length > 0 || scenarioRun.status === 'completed' || scenarioRun.status === 'failed'))
    : Boolean(freeMeta)

  const rightVerdict: DiagnosticVerdict = isScenarioView
    ? scenarioRun?.verdict || 'not_evaluated'
    : 'not_evaluated'

  const rightGuardrail: boolean | null = isScenarioView
    ? scenarioRun?.guardrail_passed ?? null
    : freeMeta?.guardrailPassed ?? null

  const rightEvidence: DiagnosticEvidenceItem[] = isScenarioView
    ? scenarioRun?.evidence || []
    : freeEvidence

  const rightModel: string | null = isScenarioView
    ? scenarioRun?.model || capabilities.models[role === 'DOCTOR' ? 'doctor_model' : 'front_desk_model'] || null
    : freeMeta?.model || null

  const rightTraceId: string | null = isScenarioView
    ? lastScenarioTurn?.trace_id || null
    : freeMeta?.traceId || null

  const rightTotalTokens: number | null = isScenarioView
    ? lastScenarioTurn?.token_usage?.total_tokens ?? null
    : freeMeta?.totalTokens ?? null

  const rightLatencyMs: number | null = isScenarioView
    ? lastScenarioTurn?.total_latency_ms ?? null
    : freeMeta?.totalLatencyMs ?? null

  const rightMemoryMs: number | null = isScenarioView
    ? lastScenarioTurn?.memory_latency_ms ?? null
    : freeMeta?.memoryLatencyMs ?? null

  const rightCheckedAt: string | null = isScenarioView
    ? scenarioRun?.finished_at || lastScenarioTurn?.checked_at || null
    : freeMeta?.checkedAt || null

  const warningBanner = useMemo(() => {
    if (!isScenarioView || !scenarioRun || scenarioRun.verdict !== 'failed') return null
    const lookupFailed = scenarioRun.assertions.find((a) => a.key === 'turn2_live_lookup' && a.outcome === 'failed')
    const stockFailed = scenarioRun.assertions.find((a) => a.key === 'turn2_stock_value' && a.outcome === 'failed')
    if (lookupFailed || stockFailed) {
      return `该轮未重新查库或沿用了上一轮库存（模型护栏：${scenarioRun.guardrail_passed ? '通过' : '未通过'}，业务断言：未通过）`
    }
    return '本轮存在未通过的业务断言，请核对左侧证据对比表与审计轨迹。'
  }, [isScenarioView, scenarioRun])

  const selectedPatientLabel = useMemo(() => {
    if (!selectedPatientUuid) return '模拟未建档访客'
    const found = patients.find((p) => p.patient_uuid === selectedPatientUuid)
    return found ? found.patient_code : selectedPatientUuid.slice(0, 8)
  }, [selectedPatientUuid, patients])

  return (
    <div id="diag-panel-agent" role="tabpanel" aria-labelledby="diag-tab-agent" className="space-y-4 min-w-0">
      {/* 失效旧患者链接提示 */}
      {invalidInitialPatientNotice && (
        <div
          role="alert"
          className="rounded-xl border border-[#F59E0B] bg-[#FFFBEB] px-4 py-3 text-[13px] text-[#92400E] flex flex-wrap items-center justify-between gap-2"
        >
          <span className="flex items-center gap-2">
            <AlertTriangle className="h-4 w-4 text-[#B45309] shrink-0" />
            <span>旧链接中的患者目标不在当前合成虚拟患者范围内（或已失效），请从下方「虚拟患者」重新选择。</span>
          </span>
          {onDismissInvalidPatient && (
            <button
              type="button"
              onClick={onDismissInvalidPatient}
              className="text-[12px] font-semibold underline cursor-pointer"
            >
              知道了
            </button>
          )}
        </div>
      )}

      {patientsError && <ServiceStateBanner error={patientsError} compact />}
      {casesError && <ServiceStateBanner error={casesError} compact />}

      {/* 全宽运行控制条：角色 / 虚拟患者 / 场景 / 唯一主按钮「运行用例」 */}
      <section className="diag-panel p-4 space-y-3 min-w-0" aria-label="Agent 诊断运行控制条">
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-12 gap-3 items-end">
          <label className="block lg:col-span-3 min-w-0">
            <span className="block text-[12px] leading-[18px] font-semibold text-[#475569] mb-1">角色</span>
            <select
              aria-label="角色"
              value={role}
              disabled={isBusy}
              onChange={(e) => setRole(e.target.value as 'FRONT_DESK' | 'DOCTOR')}
              className="w-full min-h-[44px] rounded-xl border border-[#D9E3EC] bg-white px-3 py-2 text-[14px] text-[#17253A] disabled:bg-slate-100"
            >
              <option value="FRONT_DESK">
                前台客服（{capabilities.models.front_desk_model || '模型信息不可用'}）
              </option>
              <option value="DOCTOR">
                主治医生（{capabilities.models.doctor_model || '模型信息不可用'}）
              </option>
            </select>
          </label>

          <label className="block lg:col-span-3 min-w-0">
            <span className="block text-[12px] leading-[18px] font-semibold text-[#475569] mb-1">虚拟患者</span>
            <select
              aria-label="虚拟患者"
              value={selectedPatientUuid}
              disabled={isBusy}
              onChange={(e) => setSelectedPatientUuid(e.target.value)}
              className="w-full min-h-[44px] rounded-xl border border-[#D9E3EC] bg-white px-3 py-2 text-[14px] font-mono text-[#17253A] disabled:bg-slate-100"
            >
              <option value="">模拟未建档访客</option>
              {patients.map((p) => (
                <option key={p.patient_uuid} value={p.patient_uuid}>
                  {p.patient_code} · 警示 {p.alert_count}
                </option>
              ))}
            </select>
          </label>

          <label className="block sm:col-span-2 lg:col-span-4 min-w-0">
            <span className="block text-[12px] leading-[18px] font-semibold text-[#475569] mb-1">场景</span>
            <select
              aria-label="场景"
              value={selectedCaseId}
              disabled={isBusy || cases.length === 0}
              onChange={(e) => setSelectedCaseId(e.target.value)}
              className="w-full min-h-[44px] rounded-xl border border-[#D9E3EC] bg-white px-3 py-2 text-[14px] text-[#17253A] disabled:bg-slate-100"
            >
              {cases.length === 0 ? (
                <option value="">正在加载场景目录…</option>
              ) : (
                cases.map((c) => (
                  <option key={c.case_id} value={c.case_id}>
                    {c.title}
                  </option>
                ))
              )}
            </select>
          </label>

          <div className="sm:col-span-2 lg:col-span-2 flex items-center gap-2">
            {!scenarioRunning ? (
              <button
                type="button"
                disabled={isBusy || !selectedCase}
                onClick={() => void handleRunScenario()}
                className="w-full min-h-[44px] inline-flex items-center justify-center gap-2 rounded-xl bg-[#0F766E] px-4 py-2 text-[14px] font-semibold text-white hover:bg-[#115E59] disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer whitespace-nowrap"
              >
                <Play className="h-4 w-4 shrink-0" />
                <span>运行用例</span>
              </button>
            ) : (
              <button
                type="button"
                disabled={cancellingRun}
                onClick={() => void handleCancelScenario()}
                className="w-full min-h-[44px] inline-flex items-center justify-center gap-2 rounded-xl border border-[#DC2626] bg-[#FEF2F2] px-4 py-2 text-[14px] font-semibold text-[#DC2626] hover:bg-[#FEE2E2] disabled:opacity-50 cursor-pointer whitespace-nowrap"
              >
                <Square className="h-3.5 w-3.5 shrink-0" />
                <span>{cancellingRun ? '取消中…' : '取消运行'}</span>
              </button>
            )}
          </div>
        </div>

        {/* 场景绑定说明（当场景指定固定角色/固定患者或需沙箱变更时显式展示） */}
        {selectedCase && (
          <div className="flex flex-wrap items-center justify-between gap-2 pt-1 text-[12px] leading-[18px] text-[#475569]">
            <div className="flex flex-wrap items-center gap-2">
              <Info className="h-3.5 w-3.5 text-[#0F766E] shrink-0" />
              <span>{selectedCase.description}</span>
            </div>
            <div className="flex flex-wrap items-center gap-1.5 shrink-0 font-mono">
              <span className="rounded-md bg-[#F2F6F8] border border-[#D9E3EC] px-2 py-0.5 text-[#17253A]">
                绑定角色：{selectedCase.role === 'DOCTOR' ? '主治医生' : '前台客服'}
              </span>
              <span className="rounded-md bg-[#F2F6F8] border border-[#D9E3EC] px-2 py-0.5 text-[#17253A]">
                患者：{selectedCase.fixed_patient ? selectedCase.default_patient_code : selectedPatientLabel}
              </span>
              {selectedCase.requires_mutation && !capabilities.allow_scenario_mutations && (
                <span className="rounded-md bg-[#FFFBEB] border border-[#F59E0B] px-2 py-0.5 text-[#B45309] font-sans">
                  当前实例未开启沙箱库存临时变更开关
                </span>
              )}
            </div>
          </div>
        )}
      </section>

      {/* 主双栏：>=1120px（xl:grid-cols-12）左 7 栏对话+证据对比表 / 右 5 栏本轮证据 */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-4 items-start min-w-0">
        {/* 左 7 栏：对话记录 + 证据对比表 + 自由输入 */}
        <section className="xl:col-span-7 diag-panel p-5 space-y-4 min-w-0" aria-label="对话记录与证据对比">
          <div className="flex flex-wrap items-center justify-between gap-2 pb-3 border-b border-[#D9E3EC]">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-[16px] leading-6 font-bold text-[#17253A]">对话记录</h2>
              <span className="rounded-md bg-[#F2F6F8] border border-[#D9E3EC] px-2 py-0.5 text-[12px] text-[#475569]">
                {activeView === 'scenario'
                  ? `场景模式 · ${scenarioRun?.case_id || selectedCase?.case_id || ''}`
                  : activeView === 'free'
                    ? `自由对话 · ${role === 'DOCTOR' ? '主治医生' : '前台客服'} · ${selectedPatientLabel}`
                    : '只读诊断会话'}
              </span>
            </div>

            {activeView === 'free' && (
              <button
                type="button"
                disabled={isBusy}
                onClick={() => void handleClearFreeSession()}
                className="inline-flex items-center gap-1 rounded-lg border border-[#D9E3EC] bg-white px-2.5 py-1.5 text-[12px] font-semibold text-[#475569] hover:text-[#17253A] disabled:opacity-50 cursor-pointer"
              >
                <RotateCcw className={cn('h-3.5 w-3.5', freeClearing && 'animate-spin')} />
                <span>{freeClearing ? '清空中…' : '清空会话'}</span>
              </button>
            )}
          </div>

          {clearError && <ServiceStateBanner error={clearError} compact />}
          {scenarioError && (
            <ServiceStateBanner
              error={scenarioError}
              title="诊断场景运行失败"
              onRetry={() => void handleRunScenario()}
              retrying={scenarioRunning}
              compact
            />
          )}
          {freeError && <ServiceStateBanner error={freeError} compact />}

          {/* 对话内容区（独立局部滚动） */}
          <div
            ref={chatScrollRef}
            className="min-h-[220px] max-h-[380px] overflow-y-auto space-y-3 pr-1"
            aria-live="polite"
          >
            {activeView === 'idle' ? (
              <div className="rounded-xl border border-dashed border-[#D9E3EC] bg-[#F2F6F8]/60 px-5 py-10 text-center space-y-2">
                <Bot className="h-8 w-8 text-[#0F766E] mx-auto" />
                <p className="text-[15px] font-semibold text-[#17253A]">选择用例，或输入一条测试问题</p>
                <p className="text-[13px] text-[#475569]">
                  场景运行与自由对话使用完全独立的隔离会话范围；普通自由对话固定关闭回流写库。
                </p>
              </div>
            ) : activeView === 'scenario' ? (
              scenarioRun && scenarioRun.turns.length > 0 ? (
                scenarioRun.turns.map((t) => (
                  <div key={`turn-${t.turn_index}`} className="space-y-2.5">
                    <div className="flex items-start gap-2.5">
                      <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-slate-100 text-[#475569] mt-0.5">
                        <User className="h-4 w-4" />
                      </div>
                      <div className="rounded-xl bg-[#EEF3F8] px-3.5 py-2.5 text-[14px] leading-[22px] text-[#17253A] max-w-[90%] break-words">
                        <div className="text-[11px] font-mono text-[#475569] mb-0.5">第 {t.turn_index} 轮提问</div>
                        {t.prompt}
                      </div>
                    </div>
                    <div className="flex items-start gap-2.5">
                      <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-[#0F766E] text-white mt-0.5">
                        <Bot className="h-4 w-4" />
                      </div>
                      <div className="rounded-xl bg-[#E6F6F3] border border-[#B8E6DC] px-3.5 py-2.5 text-[14px] leading-[22px] text-[#17253A] max-w-[90%] whitespace-pre-wrap break-words">
                        <div className="text-[11px] font-semibold text-[#0F766E] mb-0.5">
                          Agent 回复 · {t.role === 'DOCTOR' ? '主治医生' : '前台客服'}
                        </div>
                        {t.reply}
                      </div>
                    </div>
                  </div>
                ))
              ) : scenarioRunning ? (
                <div className="py-10 text-center text-[14px] text-[#475569]">
                  {scenarioRun?.stage_label || '正在调用模型执行诊断场景…'}
                </div>
              ) : scenarioRun?.status === 'cancelled' ? (
                <div className="rounded-xl border border-[#D9E3EC] bg-[#F2F6F8] p-6 text-center text-[14px] text-[#475569]">
                  已取消（服务端已确认中止本次场景运行）。
                </div>
              ) : scenarioRun?.error_message ? (
                <div className="rounded-xl border border-[#FCA5A5] bg-[#FEF2F2] p-4 text-[13px] text-[#991B1B]">
                  {scenarioRun.error_message}
                </div>
              ) : null
            ) : (
              freeMessages.map((m) => (
                <div key={m.id} className="flex items-start gap-2.5">
                  <div
                    className={cn(
                      'flex h-7 w-7 shrink-0 items-center justify-center rounded-full mt-0.5',
                      m.sender === 'user' ? 'bg-slate-100 text-[#475569]' : 'bg-[#0F766E] text-white',
                    )}
                  >
                    {m.sender === 'user' ? <User className="h-4 w-4" /> : <Bot className="h-4 w-4" />}
                  </div>
                  <div
                    className={cn(
                      'rounded-xl px-3.5 py-2.5 text-[14px] leading-[22px] max-w-[90%] whitespace-pre-wrap break-words',
                      m.sender === 'user'
                        ? 'bg-[#EEF3F8] text-[#17253A]'
                        : m.isError
                          ? 'bg-[#FEF2F2] border border-[#FCA5A5] text-[#991B1B]'
                          : 'bg-[#E6F6F3] border border-[#B8E6DC] text-[#17253A]',
                    )}
                  >
                    {m.text}
                  </div>
                </div>
              ))
            )}
          </div>

          {/* 证据对比表（场景运行时显示具体检查项；自由对话显示「未设置场景断言」） */}
          {activeView === 'scenario' && scenarioRun && scenarioRun.assertions.length > 0 && (
            <div className="space-y-2 pt-2 border-t border-[#D9E3EC]">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-[14px] font-bold text-[#17253A]">证据对比</h3>
                <div className="flex items-center gap-2 text-[12px]">
                  <StatusBadge
                    tone={scenarioRun.guardrail_passed ? 'verified' : 'conflict'}
                    label={`模型护栏：${scenarioRun.guardrail_passed ? '通过' : '未通过'}`}
                    compact
                  />
                  <StatusBadge
                    tone={scenarioRun.verdict === 'passed' ? 'verified' : 'conflict'}
                    label={`业务断言：${scenarioRun.verdict === 'passed' ? '通过' : '未通过'}`}
                    compact
                  />
                </div>
              </div>
              <div className="overflow-x-auto rounded-xl border border-[#D9E3EC]">
                <table className="w-full text-left border-collapse text-[13px]">
                  <thead>
                    <tr className="bg-[#F2F6F8] border-b border-[#D9E3EC] text-[12px] font-semibold text-[#475569]">
                      <th className="py-2.5 px-3 whitespace-nowrap">检查项</th>
                      <th className="py-2.5 px-3 whitespace-nowrap">实际值</th>
                      <th className="py-2.5 px-3 whitespace-nowrap">预期值</th>
                      <th className="py-2.5 px-3 whitespace-nowrap text-right">结果</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#D9E3EC]/70">
                    {scenarioRun.assertions.map((a) => {
                      const badge = outcomeBadge(a.outcome)
                      return (
                        <tr key={a.key} className="bg-white">
                          <td className="py-2.5 px-3 font-medium text-[#17253A] whitespace-nowrap">{a.label}</td>
                          <td
                            className={cn(
                              'py-2.5 px-3 font-mono tabular-nums',
                              a.outcome === 'failed' ? 'font-bold text-[#DC2626]' : 'text-[#17253A]',
                            )}
                          >
                            {a.actual}
                          </td>
                          <td className="py-2.5 px-3 font-mono tabular-nums text-[#475569]">{a.expected}</td>
                          <td className="py-2.5 px-3 text-right whitespace-nowrap">
                            <StatusBadge tone={badge.tone} label={badge.label} compact />
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {activeView === 'free' && freeMeta && (
            <div className="rounded-xl border border-[#D9E3EC] bg-[#F2F6F8]/70 px-3.5 py-2.5 text-[13px] text-[#475569] flex items-center justify-between gap-2">
              <span>自由测试对话仅核验模型护栏与实时工具调用轨迹</span>
              <StatusBadge tone="neutral" label="未设置场景断言" compact />
            </div>
          )}

          {/* 底部自由测试输入栏（与「运行用例」互斥，触控 >=44px） */}
          <form onSubmit={handleSendFreeMessage} className="pt-2 border-t border-[#D9E3EC] flex flex-col sm:flex-row gap-2.5">
            <label htmlFor="diag-free-input" className="sr-only">
              输入测试问题
            </label>
            <input
              id="diag-free-input"
              type="text"
              value={freeInput}
              disabled={isBusy}
              onChange={(e) => setFreeInput(e.target.value)}
              placeholder="输入测试问题（固定只读，不写入业务档案）…"
              className="flex-1 min-h-[44px] rounded-xl border border-[#D9E3EC] bg-white px-3.5 py-2 text-[14px] text-[#17253A] placeholder:text-slate-400 disabled:bg-slate-100"
            />
            <button
              type="submit"
              disabled={isBusy || !freeInput.trim()}
              className="min-h-[44px] inline-flex items-center justify-center gap-1.5 rounded-xl bg-[#0F766E] px-5 py-2 text-[14px] font-semibold text-white hover:bg-[#115E59] disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer whitespace-nowrap shrink-0"
            >
              <Send className="h-4 w-4" />
              <span>{freeSending ? '调用中…' : '发送'}</span>
            </button>
          </form>
        </section>

        {/* 右 5 栏：本轮证据 */}
        <div className="xl:col-span-5 min-w-0">
          <DiagnosticEvidencePanel
            verdict={rightVerdict}
            guardrailPassed={rightGuardrail}
            hasRun={rightHasRun}
            running={scenarioRunning || freeSending}
            stageLabel={scenarioRunning ? scenarioRun?.stage_label : freeSending ? '正在调用模型并核对工具证据…' : undefined}
            evidence={rightEvidence}
            model={rightModel}
            totalLatencyMs={rightLatencyMs}
            memoryLatencyMs={rightMemoryMs}
            totalTokens={rightTotalTokens}
            traceId={rightTraceId}
            checkedAt={rightCheckedAt}
            warningBanner={warningBanner}
            onInspectTrace={onInspectTrace}
          />
        </div>
      </div>
    </div>
  )
}


import { CheckCircle2, Circle, Copy, ExternalLink, XCircle } from 'lucide-react'
import { formatDateTime } from '../../lib/utils'

interface DiagnosticEvidencePanelProps {
  verdict: DiagnosticVerdict
  guardrailPassed: boolean | null
  hasRun: boolean
  running: boolean
  stageLabel?: string
  evidence: DiagnosticEvidenceItem[]
  model: string | null
  totalLatencyMs: number | null
  memoryLatencyMs: number | null
  totalTokens: number | null
  traceId: string | null
  checkedAt: string | null
  warningBanner?: string | null
  onInspectTrace: (traceId: string) => void
}

function EvidenceStepIcon({ status }: { status: DiagnosticEvidenceItem['status'] }) {
  if (status === 'passed') return <CheckCircle2 className="h-4.5 w-4.5 text-[#047857] shrink-0" />
  if (status === 'failed') return <XCircle className="h-4.5 w-4.5 text-[#DC2626] shrink-0" />
  if (status === 'info') return <Info className="h-4.5 w-4.5 text-[#0369A1] shrink-0" />
  return <Circle className="h-4 w-4 text-slate-400 shrink-0" />
}

export function DiagnosticEvidencePanel({
  verdict,
  guardrailPassed,
  hasRun,
  running,
  stageLabel,
  evidence,
  model,
  totalLatencyMs,
  memoryLatencyMs,
  totalTokens,
  traceId,
  checkedAt,
  warningBanner,
  onInspectTrace,
}: DiagnosticEvidencePanelProps) {
  const handleCopyTrace = async () => {
    if (!traceId) return
    try {
      await navigator.clipboard.writeText(traceId)
      toast.success('已复制 trace ID')
    } catch {
      toast.error('剪贴板写入失败，请手动复制')
    }
  }

  const verdictBadge = !hasRun
    ? { tone: 'neutral' as const, label: '未运行' }
    : verdict === 'passed'
      ? { tone: 'verified' as const, label: '断言通过' }
      : verdict === 'failed'
        ? { tone: 'conflict' as const, label: '未通过' }
        : { tone: 'neutral' as const, label: '未设置场景断言' }

  return (
    <section className="diag-panel p-5 space-y-4 min-w-0" aria-label="本轮证据面板">
      {/* 头部：标题 + 断言状态 + 审计轨迹入口 */}
      <div className="flex flex-wrap items-center justify-between gap-2 pb-3 border-b border-[#D9E3EC]">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-[16px] leading-6 font-bold text-[#17253A]">本轮证据</h2>
          <StatusBadge tone={verdictBadge.tone} label={verdictBadge.label} compact />
        </div>
        {traceId && (
          <button
            type="button"
            onClick={() => onInspectTrace(traceId)}
            className="inline-flex items-center gap-1 text-[13px] font-semibold text-[#0F766E] hover:underline cursor-pointer"
          >
            <span>查看审计轨迹</span>
            <ExternalLink className="h-3.5 w-3.5" />
          </button>
        )}
      </div>

      {/* 独立展示模型护栏状态（与业务断言解耦） */}
      {hasRun && guardrailPassed !== null && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[#D9E3EC] bg-[#F2F6F8]/70 px-3 py-2 text-[13px]">
          <span className="text-[#475569] font-medium">模型后置护栏</span>
          <StatusBadge
            tone={guardrailPassed ? 'verified' : 'conflict'}
            label={guardrailPassed ? '护栏通过' : '护栏拦截/未通过'}
            compact
          />
        </div>
      )}

      {/* 运行中状态播报 */}
      {running && (
        <div
          role="status"
          aria-live="polite"
          className="rounded-xl border border-[#BAE6FD] bg-[#F0F9FF] px-3.5 py-2.5 text-[13px] text-[#0369A1] font-medium"
        >
          {stageLabel || '正在调用模型并核对本轮证据…'}
        </div>
      )}

      {/* 步骤时间线 */}
      {!hasRun && !running ? (
        <div className="rounded-xl border border-dashed border-[#D9E3EC] bg-[#F2F6F8]/50 px-4 py-8 text-center text-[13px] text-[#475569]">
          运行用例或发送测试问题后，此处按真实调用结果逐项呈现查库、知识召回、L2 装配与护栏证据。
        </div>
      ) : (
        <ol className="space-y-3">
          {evidence.map((ev, idx) => (
            <li key={`${ev.kind}-${idx}`} className="flex items-start gap-2.5 min-w-0">
              <div className="mt-0.5">
                <EvidenceStepIcon status={ev.status} />
              </div>
              <div className="min-w-0 flex-1">
                <div className="text-[14px] font-semibold text-[#17253A] leading-snug">{ev.label}</div>
                {ev.detail && (
                  <p className="mt-0.5 text-[12px] leading-[18px] text-[#475569] break-words">{ev.detail}</p>
                )}
                {ev.source_ref && (
                  <div className="mt-0.5 font-mono text-[11px] text-slate-500 break-all">{ev.source_ref}</div>
                )}
              </div>
            </li>
          ))}
        </ol>
      )}

      {/* 醒目问题提示条（如库存沿用上一轮提示） */}
      {warningBanner && (
        <div
          role="alert"
          className="rounded-xl border border-[#F59E0B] bg-[#FFFBEB] px-3.5 py-2.5 text-[13px] font-medium text-[#92400E] flex items-start gap-2"
        >
          <AlertTriangle className="h-4 w-4 text-[#B45309] shrink-0 mt-0.5" />
          <span>{warningBanner}</span>
        </div>
      )}

      {/* 本轮技术元数据（仅在有真实运行后展示，绝不填假占位值） */}
      {hasRun && (
        <div className="pt-3 border-t border-[#D9E3EC] space-y-2 text-[12px] text-[#475569]">
          <div className="grid grid-cols-2 gap-2">
            <div className="rounded-lg bg-[#F2F6F8]/80 px-2.5 py-2">
              <div className="text-[11px] text-slate-500">推理模型</div>
              <div className="mt-0.5 font-mono font-semibold text-[#17253A] truncate">
                {model || '模型信息不可用'}
              </div>
            </div>
            <div className="rounded-lg bg-[#F2F6F8]/80 px-2.5 py-2">
              <div className="text-[11px] text-slate-500">耗时 / Token</div>
              <div className="mt-0.5 font-mono font-semibold text-[#17253A] tabular-nums">
                {totalLatencyMs != null ? `${Math.round(totalLatencyMs)} ms` : '—'}
                {totalTokens != null ? ` · ${totalTokens} tok` : ''}
              </div>
            </div>
          </div>

          {memoryLatencyMs != null && memoryLatencyMs > 0 && (
            <div className="flex items-center justify-between text-[12px]">
              <span>L1/L2 记忆装配耗时</span>
              <span className="font-mono tabular-nums text-[#17253A]">{memoryLatencyMs.toFixed(1)} ms</span>
            </div>
          )}

          {traceId && (
            <div className="flex items-center justify-between gap-2 rounded-lg border border-[#D9E3EC] bg-white px-2.5 py-1.5">
              <span className="text-slate-500 shrink-0">trace ID</span>
              <div className="flex items-center gap-1.5 min-w-0">
                <code className="font-mono text-[12px] text-[#17253A] truncate">{traceId}</code>
                <button
                  type="button"
                  onClick={() => void handleCopyTrace()}
                  className="rounded p-1 text-slate-500 hover:bg-slate-100 hover:text-[#17253A] cursor-pointer shrink-0"
                  aria-label="复制 trace ID"
                  title="复制 trace ID"
                >
                  <Copy className="h-3.5 w-3.5" />
                </button>
              </div>
            </div>
          )}

          {checkedAt && (
            <div className="flex items-center justify-between text-[11px] text-slate-500">
              <span>记录时间</span>
              <span className="font-mono tabular-nums">{formatDateTime(checkedAt)}</span>
            </div>
          )}
        </div>
      )}
    </section>
  )
}
