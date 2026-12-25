import { factLabels } from '../../lib/cleaningLabels'
import { useEffect, useRef, useState } from 'react'
import { AlertOctagon, ChevronDown, FileText, Info, MessageSquare, Play, ShieldCheck, Sparkles } from 'lucide-react'
import { api, isAbortError } from '../../lib/api'
import { classifyApiError, type RequestErrorInfo } from '../../lib/api'
import { cn, formatDateTime } from '../../lib/utils'
import type { OperatorSession } from '../../types/api'
import type { DiagnosticCleaningPreviewResponse, DiagnosticSyntheticPatient } from '../../types/api'
import { ServiceStateBanner } from '../StatusBadge'
import { StatusBadge } from '../StatusBadge'

interface CleaningPreviewPanelProps {
  session: OperatorSession
  patients: DiagnosticSyntheticPatient[]
  patientsError: RequestErrorInfo | null
}

const SYNTHETIC_EXAMPLES: {
  label: string
  speaker: 'PATIENT' | 'DOCTOR' | 'CLINIC_STAFF'
  text: string
}[] = [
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

const SPEAKER_LABELS: Record<'DOCTOR' | 'PATIENT' | 'CLINIC_STAFF', string> = {
  PATIENT: '患者自述',
  DOCTOR: '医生记录',
  CLINIC_STAFF: '护士 / 客服记录',
}

export function CleaningPreviewPanel({ session, patients, patientsError }: CleaningPreviewPanelProps) {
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
    const ex = SYNTHETIC_EXAMPLES[exampleIdx % SYNTHETIC_EXAMPLES.length]
    setSpeakerRole(ex.speaker)
    setRawText(ex.text)
    setExampleIdx((i) => (i + 1) % SYNTHETIC_EXAMPLES.length)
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
        setError(classifyApiError(err, '清洗预演执行失败，您的输入已保留'))
      }
    } finally {
      if (seq === reqSeqRef.current) setRunning(false)
    }
  }

  return (
    <div id="diag-panel-cleaning" role="tabpanel" aria-labelledby="diag-tab-cleaning" className="space-y-4 min-w-0">
      {patientsError && <ServiceStateBanner error={patientsError} compact />}

      <div className="grid grid-cols-1 xl:grid-cols-12 gap-4 items-start min-w-0">
        {/* 左 6 栏：预演输入表单（仅只读预演，无写库入口） */}
        <section className="xl:col-span-6 diag-panel p-5 space-y-4 min-w-0">
          <div className="flex flex-wrap items-center justify-between gap-2 pb-3 border-b border-[#D9E3EC]">
            <h2 className="text-[16px] leading-6 font-bold text-[#17253A]">待清洗文本</h2>
            <button
              type="button"
              disabled={running}
              onClick={handleLoadExample}
              className="min-h-[38px] inline-flex items-center gap-1.5 rounded-xl border border-[#D9E3EC] bg-white px-3 py-1.5 text-[13px] font-semibold text-[#17253A] hover:border-[#0F766E] hover:text-[#0F766E] disabled:opacity-50 cursor-pointer"
            >
              <FileText className="h-4 w-4 text-[#0F766E]" />
              <span>加载示例</span>
            </button>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <label className="block min-w-0">
              <span className="block text-[12px] leading-[18px] font-semibold text-[#475569] mb-1">虚拟患者</span>
              <select
                aria-label="虚拟患者"
                value={patientUuid}
                disabled={running}
                onChange={(e) => setPatientUuid(e.target.value)}
                className="w-full min-h-[44px] rounded-xl border border-[#D9E3EC] bg-white px-3 py-2 text-[14px] font-mono text-[#17253A] disabled:bg-slate-100"
              >
                <option value="">请选择虚拟患者</option>
                {patients.map((p) => (
                  <option key={p.patient_uuid} value={p.patient_uuid}>
                    {p.patient_code}（模拟 · 警示 {p.alert_count}）
                  </option>
                ))}
              </select>
            </label>

            <label className="block min-w-0">
              <span className="block text-[12px] leading-[18px] font-semibold text-[#475569] mb-1">发言来源</span>
              <select
                aria-label="发言来源"
                value={speakerRole}
                disabled={running}
                onChange={(e) => setSpeakerRole(e.target.value as 'DOCTOR' | 'PATIENT' | 'CLINIC_STAFF')}
                className="w-full min-h-[44px] rounded-xl border border-[#D9E3EC] bg-white px-3 py-2 text-[14px] text-[#17253A] disabled:bg-slate-100"
              >
                <option value="PATIENT">患者自述（单独留存）</option>
                <option value="DOCTOR">医生记录</option>
                <option value="CLINIC_STAFF">护士 / 客服记录</option>
              </select>
            </label>
          </div>

          <label className="block">
            <span className="block text-[12px] leading-[18px] font-semibold text-[#475569] mb-1">待清洗文本</span>
            <textarea
              aria-label="待清洗文本"
              rows={5}
              value={rawText}
              disabled={running}
              onChange={(e) => setRawText(e.target.value)}
              placeholder="输入合成病历或对话文本，或点击右上角「加载示例」…"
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
                清空输入
              </button>
            ) : (
              <span className="text-[12px] text-[#475569]">仅开放只读预演，绝不写入任何患者档案</span>
            )}

            <button
              type="button"
              disabled={running || !patientUuid || !rawText.trim()}
              onClick={() => void handleRunPreview()}
              className="min-h-[44px] inline-flex items-center justify-center gap-2 rounded-xl bg-[#0F766E] px-5 py-2 text-[14px] font-semibold text-white hover:bg-[#115E59] disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer"
            >
              <Play className="h-4 w-4" />
              <span>{running ? '正在执行预演…' : '运行预演'}</span>
            </button>
          </div>
        </section>

        {/* 右 6 栏：清洗结果摘要 + 折叠预演依据 */}
        <section className="xl:col-span-6 diag-panel p-5 space-y-4 min-w-0" aria-live="polite">
          <div className="flex flex-wrap items-center justify-between gap-2 pb-3 border-b border-[#D9E3EC]">
            <h2 className="text-[16px] leading-6 font-bold text-[#17253A]">清洗结果</h2>
            {result ? (
              <StatusBadge tone="verified" label="预演完成" compact />
            ) : (
              <StatusBadge tone="neutral" label="未运行" compact />
            )}
          </div>

          {error ? (
            <ServiceStateBanner
              error={error}
              title="清洗预演失败"
              onRetry={() => void handleRunPreview()}
              retrying={running}
            />
          ) : running ? (
            <div className="py-12 text-center text-[14px] text-[#475569]">
              正在调用脱敏门控、口腔本体对齐与双时态仲裁引擎…
            </div>
          ) : !result ? (
            <div className="rounded-xl border border-dashed border-[#D9E3EC] bg-[#F2F6F8]/60 px-5 py-10 text-center space-y-1.5">
              <Sparkles className="h-7 w-7 text-[#0F766E] mx-auto" />
              <p className="text-[14px] font-semibold text-[#17253A]">选择虚拟患者并输入文本后运行预演</p>
              <p className="text-[12px] text-[#475569]">
                预演将完整展示标准牙位、发言来源、否定语境识别、高危提醒与自动处置结果。
              </p>
            </div>
          ) : (
            <div className="space-y-3.5">
              {/* 关键结构化指标表（对齐辅助设计图） */}
              <div className="rounded-xl border border-[#D9E3EC] divide-y divide-[#D9E3EC]/70 text-[14px]">
                <div className="flex items-center justify-between px-4 py-2.5">
                  <span className="inline-flex items-center gap-2 text-[#475569]">
                    <MessageSquare className="h-4 w-4" />
                    <span>发言来源</span>
                  </span>
                  <span className="font-semibold text-[#17253A]">{SPEAKER_LABELS[result.speaker_role]}</span>
                </div>
                <div className="flex items-center justify-between px-4 py-2.5">
                  <span className="text-[#475569]">标准牙位</span>
                  <span className="font-mono font-bold text-[#0F766E]">
                    {result.anatomical_sites.length > 0 ? result.anatomical_sites.join(', ') : '无特定牙位'}
                  </span>
                </div>
                <div className="flex items-center justify-between px-4 py-2.5">
                  <span className="text-[#475569]">主要处理结果</span>
                  <StatusBadge
                    tone={
                      result.effective_verdict === 'CONFLICT_PENDING'
                        ? 'conflict'
                        : result.effective_verdict === 'NOOP'
                          ? 'neutral'
                          : 'verified'
                    }
                    label={factLabels[result.cleaning_outcome ?? ''] ?? '见处理明细'}
                    compact
                  />
                </div>
                <div className="flex items-center justify-between px-4 py-2.5">
                  <span className="inline-flex items-center gap-2 text-[#475569]">
                    <ShieldCheck className="h-4 w-4" />
                    <span>自动清洗结果</span>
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
                    label={result.review_status_label}
                    compact
                  />
                </div>
              </div>

              {!!result.fact_decisions?.length && (
                <section className="space-y-2 text-sm">
                  <h3 className="font-semibold">逐项预演 · 未写入档案</h3>
                  {result.fact_decisions.map(f => (
                    <div key={f.char_start} className="rounded-lg bg-slate-50 p-3 break-words">
                      <p className="flex flex-wrap justify-between gap-2 font-semibold">
                        <span>{factLabels[f.kind] ?? '陈述'} {f.sites?.join('、')}</span>
                        <span>{factLabels[f.outcome] ?? '待核对'}</span>
                      </p>
                      <p className="my-1">{f.evidence_quote}</p>
                      <p className="text-xs text-slate-600">{f.reason}</p>
                    </div>
                  ))}
                </section>
              )}
              {result.clinical_summary && (
                <div className="rounded-xl border border-[#D9E3EC] bg-[#F2F6F8]/60 p-3.5 space-y-1">
                  <div className="text-[12px] font-semibold text-[#475569]">实际清洗结论</div>
                  <p className="text-[14px] text-[#17253A] leading-relaxed break-words">{result.clinical_summary}</p>
                </div>
              )}

              {result.negated_alerts.length > 0 && (
                <div className="rounded-xl border border-[#A7F3D0] bg-[#ECFDF5] px-3.5 py-2.5 text-[13px] text-[#047857]">
                  <strong>否定语境已识别（未误报）：</strong>
                  {result.negated_alerts.map((a) => String(a.label || a.code || '')).join('、')}
                </div>
              )}

              {result.active_alerts.length > 0 && (
                <div className="rounded-xl border border-[#FCA5A5] bg-[#FEF2F2] px-3.5 py-2.5 text-[13px] text-[#991B1B] flex items-start gap-2">
                  <AlertOctagon className="h-4 w-4 text-[#DC2626] shrink-0 mt-0.5" />
                  <div>
                    <strong>高危提醒：</strong>
                    {result.active_alerts.map((a) => String(a.label || a.code || '')).join('、')}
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
                  <span>预演依据（脱敏证据、字符区间、标准码与耗时）</span>
                  <ChevronDown className={cn('h-4 w-4 text-[#475569] transition-transform', showBasis && 'rotate-180')} />
                </button>
                {showBasis && (
                  <div className="border-t border-[#D9E3EC] px-4 py-3 space-y-2 text-[12px] text-[#475569]">
                    <div>
                      <span className="font-semibold text-[#17253A]">脱敏后文本（擦除 PII {result.redacted_pii_count} 处）：</span>
                      <p className="mt-1 rounded-lg bg-[#F2F6F8] p-2.5 text-[#17253A] break-words">{result.cleaned_text}</p>
                    </div>
                    {result.evidence_quote && (
                      <div>
                        <span className="font-semibold text-[#17253A]">证据片段：</span>
                        <span className="font-mono">{result.evidence_quote}</span>
                      </div>
                    )}
                    <div className="flex flex-wrap justify-between gap-2 font-mono">
                      <span>
                        字符区间：{result.char_start != null && result.char_end != null ? `[${result.char_start}, ${result.char_end})` : '—'}
                      </span>
                      <span>
                        标准码：{[...result.diagnosis_codes, ...result.procedure_codes].join(', ') || '—'}
                      </span>
                    </div>
                    <div className="flex flex-wrap justify-between gap-2 font-mono tabular-nums">
                      <span>模型：{result.extractor_model || '模型信息不可用'}</span>
                      <span>
                        耗时 {result.total_latency_ms} ms · {result.total_tokens} tok · {formatDateTime(result.checked_at)}
                      </span>
                    </div>
                  </div>
                )}
              </div>

              <div className="flex items-center gap-1.5 text-[12px] text-[#475569] pt-1">
                <Info className="h-3.5 w-3.5 text-[#0F766E] shrink-0" />
                <span>本次预演未写入档案</span>
              </div>
            </div>
          )}
        </section>
      </div>
    </div>
  )
}
