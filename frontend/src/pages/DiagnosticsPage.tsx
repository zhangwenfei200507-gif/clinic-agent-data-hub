import { useEffect, useMemo, useRef, useState, useCallback } from 'react'
import { AlertOctagon, ChevronDown, FileText, Info, MessageSquare, Play, ShieldCheck, Sparkles, CheckCircle2, Copy, Plug, Terminal, Wrench, XCircle, ArrowLeft, Bot, FileSearch2, KeyRound, Lock, ShieldOff } from 'lucide-react'
import { formatLocalizedDateTime, useI18n, type Locale } from '../../../shared/i18n'
import { localizeClinicalText, localizeOutcomeLabel, localizeToothName, localizeToolLabel } from '../../../shared/i18nData'
import { api, classifyApiError, isAbortError, type RequestErrorInfo, ApiError } from '../lib/api'
import { factLabels, getFactLabel } from '../lib/utils'
import { cn } from '../lib/utils'
import type { DiagnosticCleaningPreviewResponse, DiagnosticSyntheticPatient, OperatorSession, DiagnosticMcpConfigResponse, DiagnosticMcpProbeResponse, OperatorRole, DiagnosticsCapabilities, DiagnosticsTab } from '../types/api'
import { ServiceStateBanner, StatusBadge } from '../components/UiPrimitives'
import { toast } from 'sonner'
import { AgentDiagnosticPanel } from '../components/diagnostics/AgentDiagnosticPanel'

// --- Merged from CleaningPreviewPanel.tsx ---
interface CleaningPreviewPanelProps {
  session: OperatorSession
  patients: DiagnosticSyntheticPatient[]
  patientsError: RequestErrorInfo | null
}

function getSyntheticExamples(locale: Locale): {
  label: string
  speaker: 'PATIENT' | 'DOCTOR' | 'CLINIC_STAFF'
  text: string
}[] {
  if (locale === 'en') {
    return [
      {
        label: 'Patient Report (Tooth #26 Occlusal Pain)',
        speaker: 'PATIENT',
        text: 'Since last night, tooth #26 hurts when biting, and I have recently been taking aspirin.',
      },
      {
        label: 'Physician Note (PII Redaction + #36)',
        speaker: 'DOCTOR',
        text: 'Patient Alex Zhang (phone 13812345678, 88 Jianguo Rd) returned today; tooth #36 distal deep caries near pulp, root canal preparation and calcium hydroxide dressing completed.',
      },
      {
        label: 'Negation Context (Denies Allergies)',
        speaker: 'DOCTOR',
        text: 'Pre-op history: patient explicitly denies penicillin and lidocaine allergies, no history of hypertension or diabetes; scheduled for minimally invasive extraction of impacted tooth #18 today.',
      },
    ]
  }
  return [
    {
      label: '患者自述（26 咬合痛）',
      speaker: 'PATIENT',
      text: '昨晚开始，26号牙咬合时疼痛，而且我最近在吃阿司匹林。',
    },
    {
      label: '医生记录（PII 脱敏 + 左下6）',
      speaker: 'DOCTOR',
      text: '患者张三（手机13812345678，住朝阳区建国路88号）今日复诊，左下6远中邻面深龋近髓，已行根管预备及氢氧化钙封药。',
    },
    {
      label: '否定语境（否认过敏）',
      speaker: 'DOCTOR',
      text: '术前询问病史：患者明确否认青霉素及利多卡因过敏史，无高血压及糖尿病史，今日拟行右上8阻生智齿微创拔除术。',
    },
  ]
}

function getSpeakerLabel(role: 'DOCTOR' | 'PATIENT' | 'CLINIC_STAFF', locale: Locale): string {
  if (locale === 'en') {
    if (role === 'PATIENT') return 'Patient Reported'
    if (role === 'DOCTOR') return 'Physician Note'
    return 'Nurse / Concierge Note'
  }
  if (role === 'PATIENT') return '患者自述'
  if (role === 'DOCTOR') return '医生记录'
  return '护士 / 客服记录'
}

function formatSiteToken(site: string, locale: Locale): string {
  if (locale !== 'en') return site
  if (site === 'ALL') return 'Full Mouth'
  if (/^[1-8][1-8]$|^00$/.test(site.trim())) {
    return `#${site.trim()} (${localizeToothName(site, site, 'en')})`
  }
  return localizeClinicalText(site, 'en')
}

export function CleaningPreviewPanel({ session, patients, patientsError }: CleaningPreviewPanelProps) {
  const { locale, isEn, bi } = useI18n()
  const sessionKey = `${session.tenantId}|${session.branchId}|${session.operatorId}|${session.operatorRole}|${session.apiKey}|${session.bearerToken}`

  // 首次进入输入为空、患者未选
  const [patientUuid, setPatientUuid] = useState('')
  const [speakerRole, setSpeakerRole] = useState<'DOCTOR' | 'PATIENT' | 'CLINIC_STAFF'>('PATIENT')
  const [rawText, setRawText] = useState('')
  const [exampleIdx, setExampleIdx] = useState(0)

  const [running, setRunning] = useState(false)
  const [error, setError] = useState<RequestErrorInfo | null>(null)
  const [result, setResult] = useState<DiagnosticCleaningPreviewResponse | null>(null)
  const [showBasis, setShowBasis] = useState(false)

  const reqSeqRef = useRef(0)
  const abortRef = useRef<AbortController | null>(null)
  const syntheticExamples = useMemo(() => getSyntheticExamples(locale), [locale])

  // 身份或凭证变化时中止请求并清理结果（保留合规边界）
  useEffect(() => {
    reqSeqRef.current += 1
    abortRef.current?.abort()
    setRunning(false)
    setResult(null)
    setError(null)
    setPatientUuid('')
  }, [sessionKey])

  useEffect(() => {
    return () => {
      abortRef.current?.abort()
    }
  }, [])

  const handleLoadExample = () => {
    const ex = syntheticExamples[exampleIdx % syntheticExamples.length]
    setSpeakerRole(ex.speaker)
    setRawText(ex.text)
    setExampleIdx((i) => (i + 1) % syntheticExamples.length)
  }

  const handleRunPreview = async () => {
    if (!patientUuid || !rawText.trim() || running) return
    abortRef.current?.abort()
    const controller = new AbortController()
    abortRef.current = controller
    const seq = ++reqSeqRef.current

    setRunning(true)
    setError(null)

    try {
      const res = await api.diagnosticsCleaningPreview(
        session,
        {
          patient_uuid: patientUuid,
          raw_text: rawText.trim(),
          speaker_role: speakerRole,
          interaction_date: new Date().toISOString().slice(0, 10),
          force_judge: true,
        },
        controller.signal,
      )
      if (controller.signal.aborted || seq !== reqSeqRef.current) return
      setResult(res)
    } catch (err) {
      if (!isAbortError(err) && seq === reqSeqRef.current) {
        // 失败时保留表单输入并就地提供重试
        setError(
          classifyApiError(
            err,
            bi('清洗预演执行失败，您的输入已保留', 'Cleaning dry-run failed; your input has been preserved'),
          ),
        )
      }
    } finally {
      if (seq === reqSeqRef.current) setRunning(false)
    }
  }

  const localizedPatientsError =
    patientsError && isEn ? { ...patientsError, message: localizeClinicalText(patientsError.message, 'en') } : patientsError
  const localizedError = error && isEn ? { ...error, message: localizeClinicalText(error.message, 'en') } : error

  return (
    <div id="diag-panel-cleaning" role="tabpanel" aria-labelledby="diag-tab-cleaning" className="space-y-4 min-w-0">
      {localizedPatientsError && <ServiceStateBanner error={localizedPatientsError} compact />}

      <div className="grid grid-cols-1 xl:grid-cols-12 gap-4 items-start min-w-0">
        {/* 左 6 栏：预演输入表单（仅只读预演，无写库入口） */}
        <section className="xl:col-span-6 diag-panel p-5 space-y-4 min-w-0">
          <div className="flex flex-wrap items-center justify-between gap-2 pb-3 border-b border-[#D9E3EC]">
            <h2 className="text-[16px] leading-6 font-bold text-[#17253A]">
              {bi('待清洗文本', 'Source Text for Dry-Run')}
            </h2>
            <button
              type="button"
              disabled={running}
              onClick={handleLoadExample}
              className="min-h-[38px] inline-flex items-center gap-1.5 rounded-xl border border-[#D9E3EC] bg-white px-3 py-1.5 text-[13px] font-semibold text-[#17253A] hover:border-[#0F766E] hover:text-[#0F766E] disabled:opacity-50 cursor-pointer"
            >
              <FileText className="h-4 w-4 text-[#0F766E]" />
              <span>{bi('加载示例', 'Load Example')}</span>
            </button>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <label className="block min-w-0">
              <span className="block text-[12px] leading-[18px] font-semibold text-[#475569] mb-1">
                {bi('虚拟患者', 'Synthetic Patient')}
              </span>
              <select
                aria-label={bi('虚拟患者', 'Synthetic Patient')}
                value={patientUuid}
                disabled={running}
                onChange={(e) => setPatientUuid(e.target.value)}
                className="w-full min-h-[44px] rounded-xl border border-[#D9E3EC] bg-white px-3 py-2 text-[14px] font-mono text-[#17253A] disabled:bg-slate-100"
              >
                <option value="">{bi('请选择虚拟患者', 'Select a synthetic patient')}</option>
                {patients.map((p) => (
                  <option key={p.patient_uuid} value={p.patient_uuid}>
                    {isEn
                      ? `${p.patient_code} (Sandbox · Alerts ${p.alert_count})`
                      : `${p.patient_code}（模拟 · 警示 ${p.alert_count}）`}
                  </option>
                ))}
              </select>
            </label>

            <label className="block min-w-0">
              <span className="block text-[12px] leading-[18px] font-semibold text-[#475569] mb-1">
                {bi('发言来源', 'Speaker Source')}
              </span>
              <select
                aria-label={bi('发言来源', 'Speaker Source')}
                value={speakerRole}
                disabled={running}
                onChange={(e) => setSpeakerRole(e.target.value as 'DOCTOR' | 'PATIENT' | 'CLINIC_STAFF')}
                className="w-full min-h-[44px] rounded-xl border border-[#D9E3EC] bg-white px-3 py-2 text-[14px] text-[#17253A] disabled:bg-slate-100"
              >
                <option value="PATIENT">{bi('患者自述（单独留存）', 'Patient Reported (Stratified Tier)')}</option>
                <option value="DOCTOR">{bi('医生记录', 'Physician Note')}</option>
                <option value="CLINIC_STAFF">{bi('护士 / 客服记录', 'Nurse / Concierge Note')}</option>
              </select>
            </label>
          </div>

          <label className="block">
            <span className="block text-[12px] leading-[18px] font-semibold text-[#475569] mb-1">
              {bi('待清洗文本', 'Clinical Text')}
            </span>
            <textarea
              aria-label={bi('待清洗文本', 'Clinical Text')}
              rows={5}
              value={rawText}
              disabled={running}
              onChange={(e) => setRawText(e.target.value)}
              placeholder={bi(
                '输入合成病历或对话文本，或点击右上角「加载示例」…',
                'Enter synthetic clinical notes or dialog text, or click "Load Example" above…',
              )}
              className="w-full rounded-xl border border-[#D9E3EC] bg-white p-3.5 text-[14px] leading-[22px] text-[#17253A] placeholder:text-slate-400 disabled:bg-slate-100"
            />
          </label>

          <div className="flex flex-wrap items-center justify-between gap-3">
            {rawText ? (
              <button
                type="button"
                disabled={running}
                onClick={() => setRawText('')}
                className="text-[13px] font-medium text-[#475569] underline underline-offset-2 hover:text-[#17253A] cursor-pointer"
              >
                {bi('清空输入', 'Clear Input')}
              </button>
            ) : (
              <span className="text-[12px] text-[#475569]">
                {bi('仅开放只读预演，绝不写入任何患者档案', 'Read-only dry-run only; never writes to any patient chart')}
              </span>
            )}

            <button
              type="button"
              disabled={running || !patientUuid || !rawText.trim()}
              onClick={() => void handleRunPreview()}
              className="min-h-[44px] inline-flex items-center justify-center gap-2 rounded-xl bg-[#0F766E] px-5 py-2 text-[14px] font-semibold text-white hover:bg-[#115E59] disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer"
            >
              <Play className="h-4 w-4" />
              <span>{running ? bi('正在执行预演…', 'Running Dry-Run…') : bi('运行预演', 'Run Dry-Run')}</span>
            </button>
          </div>
        </section>

        {/* 右 6 栏：清洗结果摘要 + 折叠预演依据 */}
        <section className="xl:col-span-6 diag-panel p-5 space-y-4 min-w-0" aria-live="polite">
          <div className="flex flex-wrap items-center justify-between gap-2 pb-3 border-b border-[#D9E3EC]">
            <h2 className="text-[16px] leading-6 font-bold text-[#17253A]">{bi('清洗结果', 'Cleaning Result')}</h2>
            {result ? (
              <StatusBadge tone="verified" label={bi('预演完成', 'Completed')} compact />
            ) : (
              <StatusBadge tone="neutral" label={bi('未运行', 'Not Run')} compact />
            )}
          </div>

          {localizedError ? (
            <ServiceStateBanner
              error={localizedError}
              title={bi('清洗预演失败', 'Cleaning Dry-Run Failed')}
              onRetry={() => void handleRunPreview()}
              retrying={running}
            />
          ) : running ? (
            <div className="py-12 text-center text-[14px] text-[#475569]">
              {bi(
                '正在调用脱敏门控、口腔本体对齐与双时态仲裁引擎…',
                'Running de-identification gate, dental ontology alignment, and bi-temporal arbitration engine…',
              )}
            </div>
          ) : !result ? (
            <div className="rounded-xl border border-dashed border-[#D9E3EC] bg-[#F2F6F8]/60 px-5 py-10 text-center space-y-1.5">
              <Sparkles className="h-7 w-7 text-[#0F766E] mx-auto" />
              <p className="text-[14px] font-semibold text-[#17253A]">
                {bi('选择虚拟患者并输入文本后运行预演', 'Select a synthetic patient and enter text to run a dry-run')}
              </p>
              <p className="text-[12px] text-[#475569]">
                {bi(
                  '预演将完整展示标准牙位、发言来源、否定语境识别、高危提醒与自动处置结果。',
                  'Preview displays canonical FDI tooth mapping, speaker tier, negation detection, clinical alerts, and autonomous disposition.',
                )}
              </p>
            </div>
          ) : (
            <div className="space-y-3.5">
              {/* 关键结构化指标表 */}
              <div className="rounded-xl border border-[#D9E3EC] divide-y divide-[#D9E3EC]/70 text-[14px]">
                <div className="flex items-center justify-between px-4 py-2.5">
                  <span className="inline-flex items-center gap-2 text-[#475569]">
                    <MessageSquare className="h-4 w-4" />
                    <span>{bi('发言来源', 'Speaker Source')}</span>
                  </span>
                  <span className="font-semibold text-[#17253A]">{getSpeakerLabel(result.speaker_role, locale)}</span>
                </div>
                <div className="flex items-center justify-between px-4 py-2.5">
                  <span className="text-[#475569]">{bi('标准牙位', 'Standard Tooth Sites')}</span>
                  <span className="font-mono font-bold text-[#0F766E]">
                    {result.anatomical_sites.length > 0
                      ? result.anatomical_sites.map((s) => formatSiteToken(s, locale)).join(', ')
                      : bi('无特定牙位', 'No Specific Tooth')}
                  </span>
                </div>
                <div className="flex items-center justify-between px-4 py-2.5">
                  <span className="text-[#475569]">{bi('主要处理结果', 'Primary Outcome')}</span>
                  <StatusBadge
                    tone={
                      result.effective_verdict === 'CONFLICT_PENDING'
                        ? 'conflict'
                        : result.effective_verdict === 'NOOP'
                          ? 'neutral'
                          : 'verified'
                    }
                    label={
                      result.cleaning_outcome
                        ? isEn
                          ? localizeOutcomeLabel(result.cleaning_outcome, 'en')
                          : factLabels[result.cleaning_outcome] ?? '见处理明细'
                        : bi('见处理明细', 'See Breakdown')
                    }
                    compact
                  />
                </div>
                <div className="flex items-center justify-between px-4 py-2.5">
                  <span className="inline-flex items-center gap-2 text-[#475569]">
                    <ShieldCheck className="h-4 w-4" />
                    <span>{bi('自动清洗结果', 'Auto-Cleaning Status')}</span>
                  </span>
                  <StatusBadge
                    tone={
                      result.effective_verdict === 'CONFLICT_PENDING'
                        ? 'conflict'
                        : result.effective_verdict === 'NOOP'
                          ? 'neutral'
                          : result.speaker_role === 'PATIENT'
                            ? 'info'
                            : 'verified'
                    }
                    label={isEn ? localizeClinicalText(result.review_status_label, 'en') : result.review_status_label}
                    compact
                  />
                </div>
              </div>

              {!!result.fact_decisions?.length && (
                <section className="space-y-2 text-sm">
                  <h3 className="font-semibold">{bi('逐项预演 · 未写入档案', 'Per-Fact Preview · Not Archived')}</h3>
                  {result.fact_decisions.map((f) => (
                    <div key={f.char_start} className="rounded-lg bg-slate-50 p-3 break-words">
                      <p className="flex flex-wrap justify-between gap-2 font-semibold">
                        <span>
                          {getFactLabel(f.kind, locale) || bi('陈述', 'Report')}{' '}
                          {f.sites
                            ?.map((s) => formatSiteToken(s, locale))
                            .join(isEn ? ', ' : '、')}
                        </span>
                        <span>
                          {isEn
                            ? localizeOutcomeLabel(f.outcome, 'en') || getFactLabel(f.outcome, 'en') || 'Pending'
                            : getFactLabel(f.outcome, 'zh') || '待核对'}
                        </span>
                      </p>
                      <p className="my-1">{isEn ? localizeClinicalText(f.evidence_quote, 'en') : f.evidence_quote}</p>
                      {f.reason && (
                        <p className="text-xs text-slate-600">
                          {isEn ? localizeClinicalText(f.reason, 'en') : f.reason}
                        </p>
                      )}
                    </div>
                  ))}
                </section>
              )}

              {result.clinical_summary && (
                <div className="rounded-xl border border-[#D9E3EC] bg-[#F2F6F8]/60 p-3.5 space-y-1">
                  <div className="text-[12px] font-semibold text-[#475569]">{bi('实际清洗结论', 'Cleaning Summary')}</div>
                  <p className="text-[14px] text-[#17253A] leading-relaxed break-words">
                    {isEn ? localizeClinicalText(result.clinical_summary, 'en') : result.clinical_summary}
                  </p>
                </div>
              )}

              {result.negated_alerts.length > 0 && (
                <div className="rounded-xl border border-[#A7F3D0] bg-[#ECFDF5] px-3.5 py-2.5 text-[13px] text-[#047857]">
                  <strong>{bi('否定语境已识别（未误报）：', 'Negated Context Detected (No False Alert): ')}</strong>
                  {result.negated_alerts
                    .map((a) => {
                      const raw = String(a.label || a.code || '')
                      return isEn ? localizeClinicalText(raw, 'en') : raw
                    })
                    .join(isEn ? ', ' : '、')}
                </div>
              )}

              {result.active_alerts.length > 0 && (
                <div className="rounded-xl border border-[#FCA5A5] bg-[#FEF2F2] px-3.5 py-2.5 text-[13px] text-[#991B1B] flex items-start gap-2">
                  <AlertOctagon className="h-4 w-4 text-[#DC2626] shrink-0 mt-0.5" />
                  <div>
                    <strong>{bi('高危提醒：', 'High-Risk Alerts: ')}</strong>
                    {result.active_alerts
                      .map((a) => {
                        const raw = String(a.label || a.code || '')
                        return isEn ? localizeClinicalText(raw, 'en') : raw
                      })
                      .join(isEn ? ', ' : '、')}
                  </div>
                </div>
              )}

              {/* 展开查看预演依据 */}
              <div className="rounded-xl border border-[#D9E3EC] bg-white">
                <button
                  type="button"
                  aria-expanded={showBasis}
                  onClick={() => setShowBasis((v) => !v)}
                  className="w-full px-4 py-3 flex items-center justify-between text-[13px] font-semibold text-[#17253A] cursor-pointer"
                >
                  <span>
                    {bi(
                      '预演依据（脱敏证据、字符区间、标准码与耗时）',
                      'Dry-Run Provenance (De-ID Text, Offsets, Codes & Latency)',
                    )}
                  </span>
                  <ChevronDown className={cn('h-4 w-4 text-[#475569] transition-transform', showBasis && 'rotate-180')} />
                </button>
                {showBasis && (
                  <div className="border-t border-[#D9E3EC] px-4 py-3 space-y-2 text-[12px] text-[#475569]">
                    <div>
                      <span className="font-semibold text-[#17253A]">
                        {isEn
                          ? `De-Identified Text (${result.redacted_pii_count} PII item(s) redacted):`
                          : `脱敏后文本（擦除 PII ${result.redacted_pii_count} 处）：`}
                      </span>
                      <p className="mt-1 rounded-lg bg-[#F2F6F8] p-2.5 text-[#17253A] break-words">
                        {isEn ? localizeClinicalText(result.cleaned_text, 'en') : result.cleaned_text}
                      </p>
                    </div>
                    {result.evidence_quote && (
                      <div>
                        <span className="font-semibold text-[#17253A]">{bi('证据片段：', 'Evidence Span: ')}</span>
                        <span className="font-mono">
                          {isEn ? localizeClinicalText(result.evidence_quote, 'en') : result.evidence_quote}
                        </span>
                      </div>
                    )}
                    <div className="flex flex-wrap justify-between gap-2 font-mono">
                      <span>
                        {bi('字符区间：', 'Char Offsets: ')}
                        {result.char_start != null && result.char_end != null ? `[${result.char_start}, ${result.char_end})` : '—'}
                      </span>
                      <span>
                        {bi('标准码：', 'Standard Codes: ')}
                        {[...result.diagnosis_codes, ...result.procedure_codes].join(', ') || '—'}
                      </span>
                    </div>
                    <div className="flex flex-wrap justify-between gap-2 font-mono tabular-nums">
                      <span>
                        {bi('模型：', 'Model: ')}
                        {result.extractor_model || bi('模型信息不可用', 'Model N/A')}
                      </span>
                      <span>
                        {bi('耗时 ', 'Latency ')}
                        {result.total_latency_ms} ms · {result.total_tokens} tok · {formatLocalizedDateTime(result.checked_at, locale)}
                      </span>
                    </div>
                  </div>
                )}
              </div>

              <div className="flex items-center gap-1.5 text-[12px] text-[#475569] pt-1">
                <Info className="h-3.5 w-3.5 text-[#0F766E] shrink-0" />
                <span>{bi('本次预演未写入档案', 'This dry-run was not written to any clinical archive')}</span>
              </div>
            </div>
          )}
        </section>
      </div>
    </div>
  )
}

// --- Merged from McpConnectionPanel.tsx ---
interface McpConnectionPanelProps {
  session: OperatorSession
}

function sanitizeJsonValueForEn(value: unknown): unknown {
  if (typeof value === 'string') {
    return /[\u4e00-\u9fff]/.test(value) ? localizeClinicalText(value, 'en') : value
  }
  if (Array.isArray(value)) {
    return value.map(sanitizeJsonValueForEn)
  }
  if (value && typeof value === 'object') {
    const out: Record<string, unknown> = {}
    for (const [k, v] of Object.entries(value as Record<string, unknown>)) {
      out[k] = sanitizeJsonValueForEn(v)
    }
    return out
  }
  return value
}

export function McpConnectionPanel({ session }: McpConnectionPanelProps) {
  const { locale, isEn, bi } = useI18n()
  const sessionKey = `${session.tenantId}|${session.branchId}|${session.operatorId}|${session.operatorRole}|${session.apiKey}|${session.bearerToken}`

  const [probeRole, setProbeRole] = useState<OperatorRole>(session.operatorRole)
  const [config, setConfig] = useState<DiagnosticMcpConfigResponse | null>(null)
  const [configError, setConfigError] = useState<RequestErrorInfo | null>(null)
  const [templateMode, setTemplateMode] = useState<'http' | 'stdio'>('http')

  const [probing, setProbing] = useState(false)
  const [probeError, setProbeError] = useState<RequestErrorInfo | null>(null)
  const [probeResult, setProbeResult] = useState<DiagnosticMcpProbeResponse | null>(null)
  const [expandedTools, setExpandedTools] = useState<Record<string, boolean>>({})

  const probeSeqRef = useRef(0)
  const probeAbortRef = useRef<AbortController | null>(null)

  // 加载脱敏接入配置模板
  useEffect(() => {
    const controller = new AbortController()
    setConfigError(null)
    setConfig(null)
    void api
      .getDiagnosticsMcpConfig(session, controller.signal)
      .then((res) => {
        if (!controller.signal.aborted) {
          setConfig(res)
          setProbeRole(res.probe_roles?.[0] ?? session.operatorRole)
        }
      })
      .catch((err) => {
        if (!isAbortError(err)) {
          setConfig(null)
          setConfigError(classifyApiError(err, bi('加载 MCP 接入配置模板失败', 'Failed to load MCP connection templates')))
        }
      })
    return () => controller.abort()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sessionKey])

  // 角色或凭证变化时清除旧检测结果并中止在途检测
  useEffect(() => {
    probeSeqRef.current += 1
    probeAbortRef.current?.abort()
    setProbing(false)
    setProbeResult(null)
    setProbeError(null)
    setExpandedTools({})
  }, [sessionKey, probeRole])

  useEffect(() => {
    return () => {
      probeAbortRef.current?.abort()
    }
  }, [])

  const handleProbe = async () => {
    if (probing) return
    probeAbortRef.current?.abort()
    const controller = new AbortController()
    probeAbortRef.current = controller
    const seq = ++probeSeqRef.current

    setProbing(true)
    setProbeError(null)
    try {
      const res = await api.probeDiagnosticsMcp(session, { target_role: probeRole }, controller.signal)
      if (controller.signal.aborted || seq !== probeSeqRef.current) return
      setProbeResult(res)
    } catch (err) {
      if (!isAbortError(err) && seq === probeSeqRef.current) {
        setProbeResult(null)
        setProbeError(classifyApiError(err, bi('MCP 连接检测请求失败', 'MCP connection probe failed')))
      }
    } finally {
      if (seq === probeSeqRef.current) setProbing(false)
    }
  }

  const formatTemplateJson = () => {
    if (!config) return ''
    const raw = templateMode === 'http' ? config.streamable_http : config.stdio_template.mcp_json
    const payload = isEn ? sanitizeJsonValueForEn(raw) : raw
    return JSON.stringify(payload, null, 2)
  }

  const handleCopyTemplate = async () => {
    if (!config) return
    const payload = formatTemplateJson()
    try {
      await navigator.clipboard.writeText(payload)
      toast.success(
        isEn
          ? `Copied sanitized ${templateMode === 'http' ? 'HTTP' : 'stdio'} config template`
          : `已复制 ${templateMode === 'http' ? 'HTTP' : 'stdio'} 脱敏配置模板`,
      )
    } catch {
      toast.error(
        bi(
          '剪贴板写入失败，请手动选中代码框复制',
          'Clipboard write failed; please select and copy from the code block manually',
        ),
      )
    }
  }

  const toggleTool = (name: string) => {
    setExpandedTools((prev) => ({ ...prev, [name]: !prev[name] }))
  }

  const localizedProbeError =
    probeError && isEn ? { ...probeError, message: localizeClinicalText(probeError.message, 'en') } : probeError
  const localizedConfigError =
    configError && isEn ? { ...configError, message: localizeClinicalText(configError.message, 'en') } : configError

  const rawFailureDetail =
    probeResult?.discover.error_message ||
    probeResult?.tools_list.error_message ||
    probeResult?.resource_read?.error_message ||
    ''

  return (
    <div id="diag-panel-mcp" role="tabpanel" aria-labelledby="diag-tab-mcp" className="space-y-4 min-w-0">
      {/* 1. 连接检测卡 */}
      <section className="diag-panel p-5 space-y-4 min-w-0" aria-live="polite">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 pb-3 border-b border-[#D9E3EC]">
          <div className="flex items-center gap-2">
            <Plug className="h-4.5 w-4.5 text-[#0F766E]" />
            <h2 className="text-[16px] leading-6 font-bold text-[#17253A]">
              {bi('连接检测（HTTP MCP）', 'Connection Probe (HTTP MCP)')}
            </h2>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <label className="inline-flex items-center gap-1.5 text-[13px] text-[#475569]">
              <span className="whitespace-nowrap">{bi('检测角色', 'Probe Role')}</span>
              <select
                aria-label={bi('MCP 检测角色', 'MCP Probe Role')}
                value={probeRole}
                disabled={probing || (config?.probe_roles?.length ?? 0) < 2}
                onChange={(e) => setProbeRole(e.target.value as OperatorRole)}
                className="min-h-[44px] rounded-xl border border-[#D9E3EC] bg-white px-3 py-1.5 text-[13px] font-mono text-[#17253A]"
              >
                {(config?.probe_roles ?? [session.operatorRole]).map((role) => (
                  <option key={role} value={role}>
                    {role}
                  </option>
                ))}
              </select>
            </label>

            <button
              type="button"
              disabled={probing || !config}
              onClick={() => void handleProbe()}
              className="min-h-[44px] inline-flex items-center justify-center gap-2 rounded-xl bg-[#0F766E] px-4 py-2 text-[14px] font-semibold text-white hover:bg-[#115E59] disabled:opacity-50 cursor-pointer whitespace-nowrap"
            >
              <Play className="h-4 w-4" />
              <span>{probing ? bi('检测中…', 'Probing…') : bi('检测连接', 'Run Probe')}</span>
            </button>
          </div>
        </div>

        {localizedProbeError ? (
          <ServiceStateBanner
            error={localizedProbeError}
            title={bi('MCP 探测接口异常', 'MCP Probe Endpoint Error')}
            onRetry={() => void handleProbe()}
            retrying={probing}
          />
        ) : !probeResult ? (
          <div className="rounded-xl border border-dashed border-[#D9E3EC] bg-[#F2F6F8]/60 px-4 py-6 text-center text-[13px] text-[#475569]">
            {bi(
              '点击「检测连接」按标准 MCP (2026-07-28) 依次执行服务发现（server/discover）、工具列表读取（tools/list）与授权只读资源验证（resources/read）。',
              'Click "Run Probe" to execute standard MCP (2026-07-28) server discovery (server/discover), tool listing (tools/list), and authorized read-only resource check (resources/read).',
            )}
          </div>
        ) : (
          <div className="space-y-3">
            <div className="rounded-xl border border-[#D9E3EC] divide-y divide-[#D9E3EC]/70 text-[14px]">
              <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-3">
                <span className="text-[#475569] font-medium">
                  {bi('服务发现 (server/discover)', 'Server Discovery (server/discover)')}
                </span>
                <div className="flex items-center gap-2">
                  {probeResult.discover.status === 'passed' ? (
                    <>
                      <CheckCircle2 className="h-4 w-4 text-[#047857]" />
                      <span className="font-semibold text-[#047857]">
                        {bi('已通过', 'Passed')} · {probeResult.discover.protocol_version}
                      </span>
                    </>
                  ) : (
                    <>
                      <XCircle className="h-4 w-4 text-[#DC2626]" />
                      <span className="font-semibold text-[#DC2626]">{bi('未通过', 'Failed')}</span>
                    </>
                  )}
                </div>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-3">
                <span className="text-[#475569] font-medium">
                  {bi('可见工具 (tools/list)', 'Visible Tools (tools/list)')}
                </span>
                {probeResult.tools_list.status === 'passed' ? (
                  <span className="font-mono font-bold text-[#17253A] tabular-nums">
                    {isEn
                      ? `${probeResult.tools_list.count ?? probeResult.tools.length} tools (Role ${probeResult.effective_role})`
                      : `${probeResult.tools_list.count ?? probeResult.tools.length} 个（角色 ${probeResult.effective_role}）`}
                  </span>
                ) : probeResult.tools_list.status === 'skipped' ? (
                  <StatusBadge
                    tone="neutral"
                    label={bi('已跳过（发现阶段失败已停止）', 'Skipped (stopped after discovery failure)')}
                    compact
                  />
                ) : (
                  <StatusBadge tone="conflict" label={bi('列表读取失败', 'Failed to list tools')} compact />
                )}
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-3">
                <span className="text-[#475569] font-medium">
                  {bi('授权只读资源 (resources/read)', 'Authorized Resource (resources/read)')}
                </span>
                {probeResult.resource_read?.status === 'passed' ? (
                  <span className="font-mono text-[12px] font-semibold text-[#047857] truncate max-w-[360px]">
                    {bi('已通过', 'Passed')} · {probeResult.resource_read.uri}
                  </span>
                ) : probeResult.resource_read?.status === 'skipped' ? (
                  <StatusBadge tone="neutral" label={bi('已跳过', 'Skipped')} compact />
                ) : (
                  <StatusBadge tone="conflict" label={bi('资源校验失败', 'Resource check failed')} compact />
                )}
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-2.5 text-[12px] text-[#475569] font-mono">
                <span className="truncate">
                  {bi('探测地址：', 'Probe URL: ')}
                  {probeResult.probe_url}
                </span>
                <span className="tabular-nums">
                  {bi('耗时 ', 'Latency ')}
                  {probeResult.latency_ms} ms · {formatLocalizedDateTime(probeResult.checked_at, locale)}
                </span>
              </div>
            </div>

            {rawFailureDetail && (
              <div
                role="alert"
                className="rounded-xl border border-[#FCA5A5] bg-[#FEF2F2] px-4 py-3 text-[13px] text-[#991B1B]"
              >
                <strong>{bi('检测失败详情：', 'Probe Failure Details: ')}</strong>
                {isEn ? localizeClinicalText(rawFailureDetail, 'en') : rawFailureDetail}
              </div>
            )}
          </div>
        )}
      </section>

      {/* 2. 接入配置卡（HTTP / stdio 脱敏模板） */}
      <section className="diag-panel p-5 space-y-4 min-w-0">
        <div className="flex flex-wrap items-center justify-between gap-3 pb-3 border-b border-[#D9E3EC]">
          <div className="flex items-center gap-2">
            <Terminal className="h-4.5 w-4.5 text-[#0F766E]" />
            <h2 className="text-[16px] leading-6 font-bold text-[#17253A]">
              {bi('接入配置（脱敏模板）', 'Connection Config (Sanitized Template)')}
            </h2>
          </div>

          <div className="flex items-center gap-2">
            <div
              className="inline-flex rounded-xl border border-[#D9E3EC] bg-[#F2F6F8] p-1"
              role="group"
              aria-label={bi('接入方式切换', 'Switch Transport Mode')}
            >
              <button
                type="button"
                onClick={() => setTemplateMode('http')}
                className={cn(
                  'min-h-[36px] rounded-lg px-3.5 text-[13px] font-semibold cursor-pointer transition-colors',
                  templateMode === 'http' ? 'bg-[#0F766E] text-white' : 'text-[#475569] hover:text-[#17253A]',
                )}
              >
                HTTP
              </button>
              <button
                type="button"
                onClick={() => setTemplateMode('stdio')}
                className={cn(
                  'min-h-[36px] rounded-lg px-3.5 text-[13px] font-semibold cursor-pointer transition-colors',
                  templateMode === 'stdio' ? 'bg-[#0F766E] text-white' : 'text-[#475569] hover:text-[#17253A]',
                )}
              >
                stdio
              </button>
            </div>

            <button
              type="button"
              disabled={!config}
              onClick={() => void handleCopyTemplate()}
              className="min-h-[44px] inline-flex items-center gap-1.5 rounded-xl border border-[#D9E3EC] bg-white px-3.5 py-2 text-[13px] font-semibold text-[#17253A] hover:border-[#0F766E] disabled:opacity-50 cursor-pointer"
            >
              <Copy className="h-4 w-4 text-[#0F766E]" />
              <span>{bi('复制模板', 'Copy Template')}</span>
            </button>
          </div>
        </div>

        {localizedConfigError ? (
          <ServiceStateBanner error={localizedConfigError} compact />
        ) : !config ? (
          <p className="text-[13px] text-[#475569]">{bi('正在加载接入模板…', 'Loading connection templates…')}</p>
        ) : (
          <div className="space-y-3">
            <div className="rounded-lg border border-[#D9E3EC] bg-[#F2F6F8]/70 px-3.5 py-2 text-[12px] text-[#475569] flex items-start gap-2">
              <Info className="h-4 w-4 text-[#0F766E] shrink-0 mt-0.5" />
              <span>
                {templateMode === 'http'
                  ? isEn
                    ? 'Sanitized HTTP MCP (2026-07-28) template with credential placeholders. Obtain active app credentials from Workbench -> Credentials before connecting external MCP clients.'
                    : config.probe_scope_note
                  : isEn
                    ? `Run in target MCP client working directory ${config.stdio_template.working_directory}: ${config.stdio_template.command} ${config.stdio_template.args.join(' ')} (the probe above covers HTTP endpoints only).`
                    : `请在目标 MCP 客户端本机工作目录 ${config.stdio_template.working_directory} 下运行：${config.stdio_template.command} ${config.stdio_template.args.join(' ')}（上方检测仅覆盖 HTTP 端点）。`}
              </span>
            </div>

            <pre className="overflow-x-auto rounded-xl bg-slate-900 p-4 text-[12px] leading-relaxed text-slate-100 font-mono">
              {formatTemplateJson()}
            </pre>
          </div>
        )}
      </section>

      {/* 3. 当前角色可见工具列表 */}
      <section className="diag-panel p-5 space-y-3 min-w-0">
        <div className="flex flex-wrap items-center justify-between gap-2 pb-2 border-b border-[#D9E3EC]">
          <div className="flex items-center gap-2">
            <Wrench className="h-4.5 w-4.5 text-[#0F766E]" />
            <h2 className="text-[16px] leading-6 font-bold text-[#17253A]">
              {bi('当前角色可见工具', 'Visible Tools for Active Role')}
            </h2>
          </div>
          {probeResult && probeResult.tools_list.status === 'passed' && (
            <span className="font-mono text-[12px] text-[#475569] tabular-nums">
              {isEn
                ? `${probeResult.effective_role} · ${probeResult.tools.length} tools`
                : `${probeResult.effective_role} · 共 ${probeResult.tools.length} 个`}
            </span>
          )}
        </div>

        {!probeResult ? (
          <p className="text-[13px] text-[#475569] py-4 text-center">
            {bi(
              '尚未执行检测，请点击上方「检测连接」拉取当前身份实际可见工具列表。',
              'No probe executed yet. Click "Run Probe" above to enumerate tools visible to this role.',
            )}
          </p>
        ) : probeResult.tools_list.status !== 'passed' ? (
          <p className="text-[13px] text-[#991B1B] py-4 text-center">
            {isEn
              ? `Failed to retrieve tool list (Status: ${probeResult.tools_list.status === 'skipped' ? 'Skipped after initialization failure' : 'Request failed'}).`
              : `工具列表未获取成功（状态：${probeResult.tools_list.status === 'skipped' ? '初始化失败已跳过' : '请求失败'}）。`}
          </p>
        ) : probeResult.tools.length === 0 ? (
          <p className="text-[13px] text-[#475569] py-4 text-center">
            {bi(
              '当前检测角色下可见工具列表为空（0 个可用工具）。',
              'No tools visible for the selected role (0 available tools).',
            )}
          </p>
        ) : (
          <div className="divide-y divide-[#D9E3EC]/70 rounded-xl border border-[#D9E3EC] overflow-hidden">
            {probeResult.tools.map((tool) => {
              const open = Boolean(expandedTools[tool.name])
              const toolDesc = tool.description
                ? isEn
                  ? localizeClinicalText(tool.description, 'en')
                  : tool.description
                : ''
              const toolDisplayLabel = isEn ? localizeToolLabel(tool.name, undefined, 'en') : ''
              const schemaPayload = isEn ? sanitizeJsonValueForEn(tool.inputSchema || {}) : tool.inputSchema || {}
              return (
                <div key={tool.name} className="bg-white">
                  <button
                    type="button"
                    aria-expanded={open}
                    onClick={() => toggleTool(tool.name)}
                    className="w-full min-h-[44px] px-4 py-3 flex items-center justify-between gap-3 text-left hover:bg-[#F2F6F8]/60 cursor-pointer"
                  >
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-mono text-[13px] font-bold text-[#17253A] break-all">{tool.name}</span>
                        {isEn && toolDisplayLabel && (
                          <span className="text-[12px] font-medium text-[#0F766E]">{toolDisplayLabel}</span>
                        )}
                      </div>
                      {toolDesc && <div className="mt-0.5 text-[12px] text-[#475569] line-clamp-1">{toolDesc}</div>}
                    </div>
                    <ChevronDown
                      className={cn('h-4 w-4 text-[#475569] shrink-0 transition-transform', open && 'rotate-180')}
                    />
                  </button>
                  {open && (
                    <div className="border-t border-[#D9E3EC]/70 bg-[#F2F6F8]/50 px-4 py-3 space-y-2">
                      {toolDesc && <p className="text-[13px] text-[#17253A] leading-relaxed">{toolDesc}</p>}
                      <div>
                        <div className="text-[11px] font-semibold text-[#475569] mb-1">
                          {bi('输入结构 (inputSchema)', 'Input Schema (inputSchema)')}
                        </div>
                        <pre className="overflow-x-auto rounded-lg bg-slate-900 p-3 text-[11px] text-slate-100 font-mono leading-relaxed">
                          {JSON.stringify(schemaPayload, null, 2)}
                        </pre>
                      </div>
                    </div>
                  )}
                </div>
              )
            })}
          </div>
        )}
      </section>
    </div>
  )
}

// --- Merged from DiagnosticsPage.tsx ---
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
