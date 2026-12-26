import { useEffect, useMemo, useRef, useState } from 'react'
import { AlertOctagon, ChevronDown, FileText, Info, MessageSquare, Play, ShieldCheck, Sparkles } from 'lucide-react'
import { formatLocalizedDateTime, useI18n, type Locale } from '../../../../shared/i18n'
import { localizeClinicalText, localizeOutcomeLabel, localizeToothName } from '../../../../shared/i18nData'
import { api, classifyApiError, isAbortError, type RequestErrorInfo } from '../../lib/api'
import { factLabels, getFactLabel } from '../../lib/cleaningLabels'
import { cn } from '../../lib/utils'
import type { DiagnosticCleaningPreviewResponse, DiagnosticSyntheticPatient, OperatorSession } from '../../types/api'
import { ServiceStateBanner, StatusBadge } from '../StatusBadge'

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
