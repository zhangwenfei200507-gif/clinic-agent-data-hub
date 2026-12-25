import { useEffect, useMemo, useState, type FormEvent, type ReactNode } from 'react'
import { AlertTriangle, ArrowLeft, ArrowRight, Bot, CheckCircle2, Cpu, FileText, RefreshCw, Search, ShieldAlert, ShieldCheck, Sparkles } from 'lucide-react'
import { api } from '../lib/api'
import type { CleaningFeedResponse, ConflictItem, OperatorSession } from '../types/api'
import { StatusBadge, getVerificationBadgeProps } from '../components/StatusBadge'

import { clinicalLabel, clinicalText } from '../lib/utils'
const resultFilters = [
  ['ALL', '全部结果'],
  ['VERIFIED', '自动核验入库'],
  ['PATIENT_REPORTED', '患者自述归档'],
  ['CONFLICT_ISOLATED', '冲突自动隔离'],
  ['EVIDENCE_ISOLATED', '证据不足隔离'],
  ['DEDUPLICATED', '自动去重'],
  ['IGNORED', '自动过滤'],
  ['RETRYING', '等待自动重试'],
  ['SUPERSEDED', '历史自动替代'],
] as const

const OUTCOME_IMPACT_NOTE: Record<string, string> = {
  VERIFIED: 'Agent 已完成本体对齐与双时态核验并自动写入临床主库，无需人工审核。',
  PATIENT_REPORTED: 'Agent 已自动归档至患者自述层（置信度封顶 0.60），保留来源标记供接诊医生参考，不覆盖已核验临床事实。',
  CONFLICT_ISOLATED: 'Agent 识别到与既往核验事实存在不可逆冲突，已自动隔离归档并保留推理依据，不污染患者主档案。',
  EVIDENCE_ISOLATED: '原文临床证据不足或置信度未达自动入库阈值，Agent 已自动隔离留存，无需人工复核。',
  SUPERSEDED: '新进展已由 Agent 自动演进并替代该条历史状态，旧记录保留作时序审计溯源。',
  DEDUPLICATED: 'Agent 判定为同日语义重复记录并自动去重，未重复写入主库。',
  IGNORED: 'Agent 判定为寒暄/非临床低信号文本并自动过滤。',
  RETRYING: '诊所异步回流任务遇到临时异常，持久化工作进程将按退避策略自动重试。',
}

import { factLabels } from '../lib/cleaningLabels'

function renderHighlightedTranscript(text:string, spans:ConflictItem['evidence_spans'] = []): ReactNode {
  if (!text) return '无原文内容'
  const parts:ReactNode[]=[]
  let offset=0
  for(const {start,end,kind} of spans){
    if(start<offset || end<=start || end>text.length)continue
    parts.push(text.slice(offset,start))
    const color = kind==='tooth'?'bg-rose-100 text-rose-900':kind==='risk'?'bg-sky-100 text-sky-900':'bg-amber-100 text-amber-900'
    parts.push(<mark key={start} className={`rounded px-1 font-semibold ${color}`}>{text.slice(start,end)}</mark>)
    offset=end
  }
  return [...parts,text.slice(offset)]
}

type Props = {
  session: OperatorSession
  urlEventId: string | null
  onSelectEventId: (eventId: string | null, historyMode?: 'push' | 'replace') => void
  onOpenPatient: (id: string) => void
}

export default function CleaningReviewPage({ session, urlEventId, onSelectEventId, onOpenPatient }: Props) {
  const [filter, setFilter] = useState('ALL')
  const [input, setInput] = useState('')
  const [keyword, setKeyword] = useState('')
  const [page, setPage] = useState(1)
  const [refresh, setRefresh] = useState(0)
  const [data, setData] = useState<CleaningFeedResponse | null>(null)
  const [detail, setDetail] = useState<ConflictItem | null>(null)
  const [error, setError] = useState('')
  const [detailError, setDetailError] = useState('')

  useEffect(() => {
    const controller = new AbortController()
    setData(null)
    setError('')
    api
      .getCleaningFeed(session, { statusFilter: filter, keyword, page, limit: 10 }, controller.signal)
      .then((res) => {
        setData(res)
        // 页面首屏若未指定 event_id，自动预选第一条可解剖的重点记录（优先冲突隔离），让三栏解剖台开屏立现
        if (!urlEventId && res.items.length > 0) {
          const preferred =
            res.items.find((it) => it.event_type !== 'CLEANING_NOOP' && it.cleaning_outcome === 'CONFLICT_ISOLATED') ||
            res.items.find((it) => it.event_type !== 'CLEANING_NOOP')
          if (preferred) {
            onSelectEventId(preferred.event_id, 'replace')
          }
        }
      })
      .catch((reason) => {
        if (!controller.signal.aborted) setError(reason.message)
      })
    return () => controller.abort()
  }, [session, filter, keyword, page, refresh])

  useEffect(() => {
    setDetail(null)
    setDetailError('')
    if (!urlEventId) return
    const controller = new AbortController()
    api
      .getCleaningDetail(session, urlEventId, controller.signal)
      .then((response) => setDetail(response.item))
      .catch((reason) => {
        if (!controller.signal.aborted) setDetailError(reason.message)
      })
    return () => controller.abort()
  }, [session, urlEventId, refresh])

  function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setKeyword(input.trim())
    setPage(1)
  }

  function selectFilter(nextFilter: string) {
    setFilter(nextFilter)
    setPage(1)
  }

  const itemOutcome = useMemo(() => {
    if (!detail) return null
    return (
      data?.items.find((item) => item.event_id === detail.event_id)?.cleaning_outcome ||
      (detail.verification_status === 'CONFLICT_PENDING'
        ? 'CONFLICT_ISOLATED'
        : detail.verification_status === 'PENDING_REVIEW' && detail.event_type === 'PATIENT_REPORTED'
          ? 'PATIENT_REPORTED'
          : detail.verification_status === 'PENDING_REVIEW'
            ? 'EVIDENCE_ISOLATED'
            : detail.verification_status)
    )
  }, [data, detail])

  const counts = data?.outcome_counts
  const summaryCards = counts
    ? [
        { key: 'ALL', label: '清洗总记录', value: counts.total_records, dot: 'bg-slate-400', accent: 'text-slate-900' },
        { key: 'VERIFIED', label: '自动核验入库', value: counts.VERIFIED, dot: 'bg-emerald-500', accent: 'text-[#047857]' },
        { key: 'PATIENT_REPORTED', label: '患者自述归档', value: counts.PATIENT_REPORTED, dot: 'bg-amber-500', accent: 'text-[#B45309]' },
        { key: 'CONFLICT_ISOLATED', label: '冲突自动隔离', value: counts.CONFLICT_ISOLATED, dot: 'bg-rose-500', accent: 'text-[#DC2626]' },
        { key: 'EVIDENCE_ISOLATED', label: '证据不足隔离', value: counts.EVIDENCE_ISOLATED, dot: 'bg-sky-500', accent: 'text-[#0369A1]' },
        { key: 'DEDUPLICATED', label: '自动去重', value: counts.DEDUPLICATED, dot: 'bg-slate-400', accent: 'text-slate-700' },
        { key: 'IGNORED', label: '自动过滤', value: counts.IGNORED, dot: 'bg-slate-400', accent: 'text-slate-700' },
        { key: 'SUPERSEDED', label: '历史已替代', value: counts.SUPERSEDED, dot: 'bg-slate-400', accent: 'text-slate-700' },
        ...(counts.RETRYING ? [{ key: 'RETRYING', label: '自动重试中', value: counts.RETRYING, dot: 'bg-orange-400', accent: 'text-slate-700' }] : []),
      ]
    : []

  const isConflict = itemOutcome === 'CONFLICT_ISOLATED'

  return (
    <div className="space-y-5">
      {/* 顶部标题区 */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-2.5">
            <h1 className="text-[22px] font-bold text-slate-900">自动清洗记录</h1>
            <span className="inline-flex items-center gap-1.5 rounded-full bg-[#ECFDF5] border border-[#A7F3D0] px-3 py-0.5 text-[12px] font-semibold text-[#047857]">
              <Bot size={13} aria-hidden="true" />
              Agent 自动处理
            </span>
          </div>
          <p className="mt-1 text-[14px] text-slate-600">
            对照原文查看牙位、归档依据和隔离原因。下方分类统计所有历史记录。
          </p>
        </div>
        <button
          type="button"
          onClick={() => setRefresh((value) => value + 1)}
          className="mac-button mac-button-outline inline-flex items-center gap-2"
        >
          <RefreshCw size={15} aria-hidden="true" /> 刷新记录
        </button>
      </div>

      {data?.quality && <section className="mac-card text-slate-900 p-4 flex flex-wrap items-center gap-x-7 gap-y-2 text-sm" aria-label="近七天清洗质量">
        <b>本店近七天 · 新接入消息</b>
        <span>完成 {data.quality.inputs ? data.quality.completed+' / '+data.quality.inputs : '暂无样本'}</span>
        <span>证据覆盖 {data.quality.facts ? data.quality.covered+' / '+data.quality.facts : '暂无样本'}</span>
        <span>重复 {data.quality.duplicates}</span><span>隔离 {data.quality.isolated}</span>
        <span>摘要引用 {data.quality.uses}</span>
      </section>}
      {/* 可联动筛选的结果分类 */}
      {summaryCards.length > 0 && (
        <section aria-label="自动清洗结果概览" className="grid grid-cols-2 sm:grid-cols-4 xl:grid-cols-8 gap-2">
          {summaryCards.map((card) => {
            const selected = filter === card.key
            const isRedCard = card.key === 'CONFLICT_ISOLATED'
            return (
              <button
                key={card.key}
                type="button"
                aria-pressed={selected}
                onClick={() => selectFilter(card.key)}
                className={`mac-card p-3.5 text-left transition-all cursor-pointer ${
                  selected
                    ? isRedCard
                      ? 'border-[#DC2626] ring-1 ring-[#DC2626]/40 bg-[#FEF2F2]/50'
                      : 'border-[#0D9488] ring-1 ring-[#0D9488]/40 bg-[#F0FDFA]/50'
                    : 'hover:border-[#0D9488]/50'
                }`}
              >
                <div className="flex items-center gap-1.5 text-[12px] font-medium text-slate-600">
                  <span className={`h-2 w-2 rounded-full ${card.dot}`} />
                  <span>{card.label}</span>
                </div>
                <div className={`mt-2 text-[26px] font-bold tabular-nums leading-none ${card.accent}`}>
                  {card.value}
                </div>
              </button>
            )
          })}
        </section>
      )}

      {/* =====================================================================
          核心亮点：三栏解剖对照视图（复刻设计图 3：原文荧光高亮 -> 自主仲裁推理链 -> 隔离/入库结果）
         ===================================================================== */}
      {urlEventId && (
        <section aria-label="三栏解剖对照视图" className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-[16px] font-bold text-slate-900 inline-flex items-center gap-2">
              <Sparkles className="h-4.5 w-4.5 text-[#0D9488]" />
              <span>原文与处理结果</span>
            </h2>
            {detail && (
              <button
                type="button"
                onClick={() => onOpenPatient(detail.patient_uuid)}
                className="inline-flex items-center gap-1.5 rounded-xl bg-[#0D9488] px-3.5 py-1.5 text-[13px] font-semibold text-white hover:bg-[#0F766E] transition-colors cursor-pointer"
              >
                <span>在 3D 牙位数字孪生中查看该患者</span>
                <ArrowRight size={14} />
              </button>
            )}
          </div>

          {detailError ? (
            <div className="mac-card p-4 text-sm text-red-700" role="alert">
              {detailError}
            </div>
          ) : !detail || !itemOutcome ? (
            <div className="mac-card p-6 text-sm text-slate-600" role="status">
              正在读取证据…
            </div>
          ) : (
            <div className="relative grid grid-cols-1 lg:grid-cols-3 gap-4 lg:gap-7 items-stretch">
              {/* ① 左栏：原始对话与证据锚点 */}
              <article className="mac-card relative p-5 flex flex-col justify-between gap-4">
                <div className="space-y-3">
                  <div className="flex items-center justify-between gap-2">
                    <h3 className="text-[14px] font-bold text-slate-900 inline-flex items-center gap-2">
                      <FileText className="h-4 w-4 text-[#0D9488]" />
                      <span>① 原始对话与证据锚点</span>
                    </h3>
                    <span className="font-mono text-[11px] text-slate-500">{detail.encounter_date}</span>
                  </div>

                  <div className="rounded-xl border border-slate-200 bg-slate-50/80 p-4 text-[14px] leading-relaxed text-slate-800 whitespace-pre-wrap break-words">
                    {renderHighlightedTranscript(detail.raw_description, detail.evidence_spans)}
                  </div>

                  {detail.evidence_quote && (
                    <div className="rounded-xl border border-dashed border-slate-300 bg-slate-50/50 px-3 py-2 text-[12px] text-slate-600">
                      <span className="font-semibold text-slate-800">锚点摘录：</span>
                      <span>“{detail.evidence_quote}”</span>
                      {detail.char_start != null && detail.char_end != null && (
                        <span className="ml-2 font-mono text-[11px] text-slate-500">
                          [{detail.char_start}, {detail.char_end})
                        </span>
                      )}
                    </div>
                  )}
                  {!!detail.fact_decisions?.length && (
                    <section aria-label="本条消息的逐项处理结果" className="space-y-2">
                      <h4 className="text-sm font-semibold">同一消息的处理明细</h4>
                      {detail.fact_decisions.map(fact => (
                        <div key={fact.char_start} className="rounded-lg bg-slate-50 p-3 text-xs break-words">
                          <div className="flex flex-wrap justify-between gap-1 font-semibold">
                            <span>{factLabels[fact.kind] ?? '陈述'} {fact.sites?.join('、')}</span>
                            <span className="text-teal-800">{factLabels[fact.outcome] ?? '处置待核对'}</span>
                          </div>
                          <p className="my-1">{fact.evidence_quote} <span className="font-mono text-slate-500">[{fact.char_start}, {fact.char_end})</span></p>
                          {fact.reason && <p className="text-slate-600">{fact.reason}</p>}
                        </div>
                      ))}
                    </section>
                  )}
                </div>

                <footer className="flex flex-wrap items-center justify-between gap-2 pt-3 border-t border-slate-100 text-[12px] text-slate-500">
                  <span>来源：{clinicalLabel(detail.source_system)}</span>
                  <span className="font-mono">模型：{clinicalLabel(detail.extractor_model || 'AGENT_CLEANER_V2')}</span>
                </footer>

                {/* 桌面端流向右栏的弯曲矢量连接线 */}
                <div
                  aria-hidden="true"
                  className="hidden lg:flex items-center justify-center absolute -right-7 top-1/2 -translate-y-1/2 w-7 pointer-events-none z-10"
                >
                  <svg width="28" height="24" viewBox="0 0 28 24" fill="none">
                    <path
                      d="M0 12 C 10 12, 14 12, 24 12"
                      stroke="#14B8A6"
                      strokeWidth="2"
                      strokeDasharray="4 3"
                      className="neural-flow-dash"
                    />
                    <path d="M20 7L26 12L20 17" stroke="#14B8A6" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
                  </svg>
                </div>
              </article>

              {/* 摘要重解析与历史仲裁分开展示 */}
              <article className="mac-card relative p-5 flex flex-col gap-3.5">
                <div className="flex items-center justify-between gap-2">
                  <h3 className="text-[14px] font-bold text-slate-900 inline-flex items-center gap-2">
                    <Cpu className="h-4 w-4 text-[#0D9488]" />
                    <span>② 确定性内核与语义仲裁</span>
                  </h3>
                  <span className="rounded-full bg-slate-100 px-2 py-0.5 font-mono text-[11px] font-semibold text-slate-700">
                    置信度 {detail.confidence_score.toFixed(2)}
                  </span>
                </div>

                {/* 分栏 A：查看详情时重新解析 */}
                <div className="rounded-xl border border-teal-200 bg-teal-50/45 p-3.5 space-y-2">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-[12px] font-bold text-[#0F766E]">
                      A. 查看详情时重新解析记录摘要
                    </span>
                    <span className="rounded-full border border-teal-200 bg-white px-2 py-0.5 font-mono text-[11px] font-semibold text-[#0F766E] tabular-nums">
                      {detail.native_parse
                        ? `${detail.native_parse.engine === 'rust_core' ? 'Rust 内核' : detail.native_parse.engine === 'python_fallback' ? 'Python 降级' : '引擎未采集'} · ${detail.native_parse.elapsed_us == null ? '耗时未采集' : `${detail.native_parse.elapsed_us} μs`}`
                        : '未采集'}
                    </span>
                  </div>
                  <div className="text-[12px] text-slate-700 font-mono">
                    原记录牙位 {detail.anatomical_site === 'ALL' ? '全口' : (detail.anatomical_site || '未记录')} · {clinicalLabel(detail.standard_code || detail.event_type)}
                  </div>
                  <div className="flex flex-wrap gap-1.5 text-[11px]">
                    <span className="rounded bg-white border border-teal-200/80 px-2 py-0.5 text-slate-700">
                      耗时仅反映本次重解析，无法据此判断 Worker 当时的清洗耗时。
                    </span>
                    {detail.native_parse && detail.native_parse.fdi_codes.length > 0 && (
                      <span className="rounded bg-white border border-teal-200/80 px-2 py-0.5 font-mono text-teal-800">
                        检出牙位：{detail.native_parse.fdi_codes.join(', ')}
                      </span>
                    )}
                    {detail.native_parse?.findings?.some((f) => f.is_plan_only) && (
                      <span className="rounded bg-amber-50 border border-amber-200 px-2 py-0.5 font-semibold text-amber-800">
                        诊疗方案保护（不改写现症）
                      </span>
                    )}
                    {detail.native_parse?.findings?.some((f) => f.is_negated) && (
                      <span className="rounded bg-emerald-50 border border-emerald-200 px-2 py-0.5 font-semibold text-emerald-800">
                        否定健康语境识别
                      </span>
                    )}
                  </div>
                  {detail.native_parse && (detail.native_parse.surfaces.length > 0 || detail.native_parse.clinical_signs.length > 0) && (
                    <div className="flex flex-wrap gap-1 pt-0.5">
                      {[...detail.native_parse.surfaces, ...detail.native_parse.clinical_signs].slice(0, 6).map((tag) => (
                        <span key={tag} className="rounded bg-white border border-slate-200 px-1.5 py-0.5 font-mono text-[10px] text-slate-700">
                          {clinicalLabel(tag)}
                        </span>
                      ))}
                    </div>
                  )}
                </div>

                {/* 分栏 B：LLM 语义仲裁与最终自动处置 */}
                <div
                  className={`rounded-xl border p-3.5 space-y-2.5 ${
                    isConflict ? 'border-[#FCA5A5] bg-[#FEF2F2]/80' : 'border-slate-200 bg-slate-50/70'
                  }`}
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-[12px] font-bold text-slate-900 inline-flex items-center gap-1.5">
                      <span>B. LLM 语义仲裁与双时态比对</span>
                      {isConflict && <AlertTriangle className="h-3.5 w-3.5 text-[#DC2626] shrink-0" />}
                    </span>
                    <span className="font-mono text-[10px] text-slate-500">
                      {clinicalLabel(detail.judge_model || detail.extractor_model || 'AGENT_CLEANER_V2')}
                    </span>
                  </div>
                  <p className="text-[12px] text-slate-700 leading-relaxed whitespace-pre-wrap break-words">
                    {clinicalText(detail.judge_reasoning) ||
                      clinicalText(detail.last_audit_detail) ||
                      (detail.conflicting_history?.length
                        ? `检索到同牙位 ${detail.conflicting_history.length} 条既有核验事实并完成双时态一致性比对。`
                        : '已完成与患者既往已核验时间轴的一致性交叉核对。')}
                  </p>
                  <div className="flex items-center justify-between gap-2 pt-1.5 border-t border-slate-200/70">
                    <span className="text-[12px] font-semibold text-slate-700">最终自动处置</span>
                    <StatusBadge {...getVerificationBadgeProps(itemOutcome)} compact />
                  </div>
                </div>

                {/* 桌面端流向右栏的弯曲矢量连接线 */}
                <div
                  aria-hidden="true"
                  className="hidden lg:flex items-center justify-center absolute -right-7 top-1/2 -translate-y-1/2 w-7 pointer-events-none z-10"
                >
                  <svg width="28" height="24" viewBox="0 0 28 24" fill="none">
                    <path
                      d="M0 12 C 10 12, 14 12, 24 12"
                      stroke={isConflict ? '#EF4444' : '#14B8A6'}
                      strokeWidth="2"
                      strokeDasharray="4 3"
                      className="neural-flow-dash"
                    />
                    <path
                      d="M20 7L26 12L20 17"
                      stroke={isConflict ? '#EF4444' : '#14B8A6'}
                      strokeWidth="1.8"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    />
                  </svg>
                </div>
              </article>

              {/* ③ 右栏：最终入库与隔离结果 */}
              <article className="mac-card p-5 flex flex-col justify-between gap-4">
                <div className="space-y-3">
                  <div className="flex items-center justify-between gap-2">
                    <h3 className="text-[14px] font-bold text-slate-900 inline-flex items-center gap-2">
                      {isConflict ? (
                        <ShieldAlert className="h-4 w-4 text-[#DC2626]" />
                      ) : (
                        <ShieldCheck className="h-4 w-4 text-[#0D9488]" />
                      )}
                      <span>③ 最终入库与隔离结果</span>
                    </h3>
                  </div>

                  {/* 处置结果凭证卡 */}
                  <div
                    className={`rounded-xl border p-3.5 space-y-1.5 ${
                      isConflict
                        ? 'border-[#FCA5A5] bg-[#FEF2F2]'
                        : itemOutcome === 'PATIENT_REPORTED'
                          ? 'border-[#F59E0B]/50 bg-[#FFFBEB]'
                          : 'border-[#A7F3D0] bg-[#ECFDF5]'
                    }`}
                  >
                    <div
                      className={`text-[13px] font-bold flex items-center gap-1.5 ${
                        isConflict
                          ? 'text-[#991B1B]'
                          : itemOutcome === 'PATIENT_REPORTED'
                            ? 'text-[#92400E]'
                            : 'text-[#047857]'
                      }`}
                    >
                      {isConflict ? <AlertTriangle size={15} /> : <CheckCircle2 size={15} />}
                      <span>
                        {isConflict
                          ? '历史事实冲突 · Agent 已自动隔离归档'
                          : itemOutcome === 'PATIENT_REPORTED'
                            ? '患者自述层 · Agent 已自动分层留存'
                            : '临床事实核验通过 · 已自动写入主库'}
                      </span>
                    </div>
                    <p className="text-[12px] text-slate-700 leading-relaxed">
                      {OUTCOME_IMPACT_NOTE[itemOutcome] || 'Agent 已完成自动处置并保留完整溯源链。'}
                    </p>
                  </div>

                  {/* 同牙位已核验历史基准 */}
                  <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5 space-y-2">
                    <div className="text-[12px] font-bold text-slate-900 inline-flex items-center gap-1.5">
                      <CheckCircle2 className="h-3.5 w-3.5 text-[#047857]" />
                      <span>同牙位已核验历史基准</span>
                    </div>
                    {detail.conflicting_history && detail.conflicting_history.length > 0 ? (
                      <div className="space-y-2">
                        {detail.conflicting_history.map((hist) => (
                          <div
                            key={hist.event_id}
                            className="rounded-lg border border-slate-200 bg-white p-2.5 text-[12px] text-slate-700"
                          >
                            <div className="font-mono text-[11px] text-slate-500">
                              {hist.encounter_date} · 牙位 {hist.anatomical_site === 'ALL' ? '全口' : hist.anatomical_site} · {hist.standard_code ? clinicalLabel(hist.standard_code) : '已核验临床记录'}
                            </div>
                            <div className="mt-1 font-medium text-slate-900">{hist.raw_description}</div>
                          </div>
                        ))}
                      </div>
                    ) : (
                      <p className="text-[12px] text-slate-500">
                        该牙位未发现与之矛盾的历史核验基准记录，本次自动处置未触发历史覆盖冲突。
                      </p>
                    )}
                  </div>
                </div>

                <footer className="flex items-center justify-between gap-2 pt-3 border-t border-slate-100 text-[11px] font-mono text-slate-500">
                  <span className="truncate">ID: {detail.event_id.slice(0, 14)}…</span>
                  <button
                    type="button"
                    onClick={() => onSelectEventId(null, 'push')}
                    className="font-sans text-[12px] font-semibold text-teal-700 hover:underline cursor-pointer shrink-0"
                  >
                    收起详情
                  </button>
                </footer>
              </article>
            </div>
          )}
        </section>
      )}

      {/* 检索与全自动清洗流水列表 */}
      <form onSubmit={search} className="mac-card flex flex-wrap items-end gap-3 p-4">
        <label className="grid gap-1 text-sm font-medium text-slate-700">
          Agent 处理结果
          <select aria-label="清洗处理结果"
            className="rounded-lg border border-slate-200 bg-white px-3 py-2"
            value={filter}
            onChange={(event) => selectFilter(event.target.value)}
          >
            {resultFilters.map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label className="grid min-w-0 flex-1 gap-1 text-sm font-medium text-slate-700">
          搜索清洗记录
          <input aria-label="搜索清洗记录"
            className="rounded-lg border border-slate-200 px-3 py-2"
            value={input}
            maxLength={100}
            onChange={(event) => setInput(event.target.value)}
            placeholder="脱敏原文、牙位、编码或记录 ID"
          />
        </label>
        <button type="submit" className="mac-button mac-button-outline inline-flex items-center gap-2">
          <Search size={15} aria-hidden="true" /> 搜索
        </button>
      </form>

      <section className="mac-card min-w-0 p-4" aria-label="自动清洗记录列表">
        {error ? (
          <p role="alert" className="text-sm text-red-700">
            {error}
          </p>
        ) : !data ? (
          <p role="status" className="text-sm text-slate-600">
            正在读取 Agent 自动清洗记录…
          </p>
        ) : !data.items.length ? (
          <p className="py-6 text-center text-sm text-slate-600">当前筛选下暂无自动清洗记录。</p>
        ) : (
          <ul className="divide-y divide-slate-100">
            {data.items.map((item) => {
              const localOnly = item.event_type === 'CLEANING_NOOP'
              const selected = urlEventId === item.event_id
              return (
                <li
                  key={item.event_id}
                  className={`grid gap-2 py-3 px-2.5 rounded-xl transition-colors ${
                    selected ? 'bg-[#0D9488]/10' : ''
                  }`}
                >
                  <div className="flex flex-wrap items-center gap-2">
                    <StatusBadge {...getVerificationBadgeProps(item.cleaning_outcome)} compact />
                    <span className="text-xs text-slate-600 tabular-nums">
                      {item.updated_at ? new Date(item.updated_at).toLocaleString('zh-CN') : item.encounter_date}
                    </span>
                    {item.anatomical_site && (
                      <span className="text-xs font-mono font-semibold text-slate-700">牙位 {item.anatomical_site === 'ALL' ? '全口' : item.anatomical_site}</span>
                    )}
                    {item.standard_code && <span className="text-xs font-mono text-teal-700">{clinicalLabel(item.standard_code)}</span>}
                    {!localOnly && (
                      <span className="text-xs font-mono text-slate-500">置信度 {item.confidence_score.toFixed(2)}</span>
                    )}
                  </div>
                  <p className="line-clamp-2 break-words text-sm text-slate-800">{item.raw_description}</p>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="break-all text-xs text-slate-500">
                      {[clinicalLabel(item.source_system), item.extractor_model ? clinicalLabel(item.extractor_model) : '', ...(item.uses||[]).map(s=>'用于'+s)].filter(Boolean).join(' · ')}
                    </span>
                    {!localOnly && (
                      <button
                        type="button"
                        aria-pressed={selected}
                        className="text-sm font-semibold text-teal-700 hover:underline cursor-pointer"
                        onClick={() => onSelectEventId(item.event_id, 'push')}
                      >
                        {selected ? '当前记录' : '查看证据'}
                      </button>
                    )}
                  </div>
                </li>
              )
            })}
          </ul>
        )}
        {data && (
          <footer className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-slate-100 pt-3 text-sm text-slate-700">
            <span>
              共 {data.total} 条 · 第 {page} / {data.total_pages} 页
            </span>
            <div className="flex gap-2">
              <button
                type="button"
                className="mac-button mac-button-outline disabled:opacity-50"
                disabled={page <= 1}
                onClick={() => setPage(page - 1)}
                aria-label="上一页"
              >
                <ArrowLeft size={15} />
              </button>
              <button
                type="button"
                className="mac-button mac-button-outline disabled:opacity-50"
                disabled={page >= data.total_pages}
                onClick={() => setPage(page + 1)}
                aria-label="下一页"
              >
                <ArrowRight size={15} />
              </button>
            </div>
          </footer>
        )}
      </section>
    </div>
  )
}
