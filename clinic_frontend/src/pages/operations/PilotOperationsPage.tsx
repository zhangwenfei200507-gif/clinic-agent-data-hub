import { useEffect, useState } from 'react'
import { CalendarRange, ClipboardCheck, GitCompareArrows, RefreshCw } from 'lucide-react'
import { useI18n, type Locale } from '../../../../shared/i18n'
import { localizeClinicalText, localizePersonName } from '../../../../shared/i18nData'
import { StaffHeader, WorkTime } from '../../components/StaffHeader'
import { ApiError, api } from '../../lib/api'

interface PilotOverview {
  source: { status: 'FRESH' | 'STALE' | 'UNAVAILABLE'; exported_at: string | null; reason: string | null; max_fresh_minutes?: number }
  local_mode?: boolean
  local_schedule?: { shifts: number; available: number }
  viewer?: { role: string; display_name: string }
  funnel: { consultations: number; drafts: number; confirmed: number | null; arrived: number | null }
  utilization: { eligible: number; used: number | null; rate: number | null }
  reconciliation: {
    total: number; draft: number; approved: number; confirmed: number | null; rescheduled: number | null;
    cancelled: number | null; arrived: number | null; unmatched_external: number | null; conflicts: number | null;
    rejected?: number; external_pending?: number; no_show?: number; unattributed?: number; reasons?: Record<string,number>
  }
  schedule: { shifts: number | null; available: number | null }
  window_days: number
  outpatient?: { checked_in:number; seen:number; treated:number; closed:number; return_visits:number; imaging_orders:number;
    awaiting_read:number; needs_original:number; retake_authorizations:number; imaging_return_minutes:number|null;
    eligible_results:number; referenced_results:number }
}
interface PilotShift { shift_id: string; doctor_name: string; shift_date: string; start_time:string; end_time:string; is_available:number }
interface PilotSchedule { source: PilotOverview['source']; local_mode?: boolean; items: PilotShift[]; window_days?:number }

const formatZh = new Intl.NumberFormat('zh-CN')
const formatEn = new Intl.NumberFormat('en-US')
const formatCount = (value: number | null | undefined, locale: Locale) =>
  value == null ? '—' : (locale === 'en' ? formatEn : formatZh).format(value)

const sourceLabelsZh: Record<PilotOverview['source']['status'], string> = {
  FRESH: '院内快照有效', STALE: '院内快照已过期', UNAVAILABLE: '院内数据暂不可用',
}
const sourceLabelsEn: Record<PilotOverview['source']['status'], string> = {
  FRESH: 'Clinic Snapshot Fresh', STALE: 'Clinic Snapshot Stale', UNAVAILABLE: 'Clinic Data Unavailable',
}
function getSourceLabel(status: PilotOverview['source']['status'], locale: Locale): string {
  return locale === 'en' ? sourceLabelsEn[status] : sourceLabelsZh[status]
}

const reasonsZh: Record<string, string> = {
  NO_EXTERNAL_LINK: '等待院内关联编号', AMBIGUOUS_APPOINTMENT_LINK: '存在多条关联', INVALID_APPOINTMENT_LINK: '关联预约不存在或替换关系有误',
  IDENTITY_MISMATCH: '患者映射不匹配', CONFLICTING_ARRIVAL: '签到记录与预约状态冲突',
  MISSING_REPLACEMENT_APPOINTMENT: '缺少有效替补预约',
  MISSING_ARRIVAL_RECEIPT: '缺少到诊凭据', INVALID_SLOT: '时段格式无效', UNKNOWN_STATUS: '院内状态待映射',
  SOURCE_UNAVAILABLE: '院内数据不可用',
}
const reasonsEn: Record<string, string> = {
  NO_EXTERNAL_LINK: 'Awaiting external clinic link ID', AMBIGUOUS_APPOINTMENT_LINK: 'Multiple matching appointment links', INVALID_APPOINTMENT_LINK: 'Linked appointment missing or invalid replacement',
  IDENTITY_MISMATCH: 'Patient identity mapping mismatch', CONFLICTING_ARRIVAL: 'Check-in conflicts with appointment status',
  MISSING_REPLACEMENT_APPOINTMENT: 'Missing valid replacement appointment',
  MISSING_ARRIVAL_RECEIPT: 'Missing arrival receipt', INVALID_SLOT: 'Invalid slot format', UNKNOWN_STATUS: 'Unmapped clinic status',
  SOURCE_UNAVAILABLE: 'Clinic data source unavailable',
}

export function PilotOperationsPage() {
  const { locale, isEn, bi } = useI18n()
  const [windowDays, setWindowDays] = useState(30)
  const [data, setData] = useState<PilotOverview>()
  const [error, setError] = useState('')
  const [pending, setPending] = useState(true)
  const [refresh, setRefresh] = useState(0)
  const [schedule, setSchedule] = useState<PilotSchedule>()
  const [scheduleError, setScheduleError] = useState('')
  const [scheduleBusy, setScheduleBusy] = useState(false)

  useEffect(() => {
    let active = true
    api<PilotOverview>(`pilot/overview?days=${windowDays}`).then(result => {
      if (active) setData(result)
    }).catch((reason: Error) => {
      if (!active) return
      if (reason instanceof ApiError && reason.status === 401) {
        location.replace('/staff/login')
        return
      }
      setData(undefined)
      setError(reason.message)
    }).finally(() => { if (active) setPending(false) })
    return () => { active = false }
  }, [windowDays, refresh])

  function request(days: number) {
    setError('')
    setPending(true)
    setData(undefined)
    if (days === windowDays) setRefresh(previous => previous + 1)
    else setWindowDays(days)
  }

  async function readSchedule() {
    setScheduleError('')
    setScheduleBusy(true)
    try { setSchedule(await api<PilotSchedule>('pilot/shifts')) }
    catch (reason) { setSchedule(undefined); setScheduleError((reason as Error).message) }
    finally { setScheduleBusy(false) }
  }

  const count = (v: number | null | undefined) => formatCount(v, locale)
  const localMode = Boolean(data?.local_mode || (data?.source.status === 'UNAVAILABLE' && data?.source.reason === 'SOURCE_NOT_CONFIGURED'))
  const stages = data ? (localMode ? [
    {label: bi('门诊登记', 'Checked In'), value: data.outpatient?.checked_in ?? 0},
    {label: bi('医生接诊', 'Seen by Dentist'), value: data.outpatient?.seen ?? 0},
    {label: bi('门诊结案', 'Closed Visits'), value: data.outpatient?.closed ?? 0},
  ] : [
    {label: bi('AI 咨询会话', 'AI Consultations'), value: data.funnel.consultations},
    {label: bi('提交预约申请', 'Booking Drafts'), value: data.funnel.drafts},
    {label: bi('院内确认', 'Clinic Confirmed'), value: data.funnel.confirmed},
    {label: bi('已到诊', 'Arrived'), value: data.funnel.arrived},
  ]) : []
  const reconciliation = data ? (localMode ? [
    [bi('AI 咨询会话', 'AI Consultations'), data.funnel.consultations],
    [bi('门诊登记', 'Checked In'), data.outpatient?.checked_in ?? 0],
    [bi('完成治疗', 'Treated'), data.outpatient?.treated ?? 0],
  ] as const : [
    [bi('预约草稿', 'Booking Drafts'), data.reconciliation.draft], [bi('审批通过，待确认', 'Approved · Pending'), data.reconciliation.approved],
    [bi('已确认', 'Confirmed'), data.reconciliation.confirmed], [bi('已改约', 'Rescheduled'), data.reconciliation.rescheduled],
    [bi('已取消', 'Cancelled'), data.reconciliation.cancelled], [bi('已到诊', 'Arrived'), data.reconciliation.arrived],
    [bi('待确认', 'External Pending'), data.reconciliation.external_pending], [bi('未到诊', 'No-Show'), data.reconciliation.no_show],
    [bi('已驳回', 'Rejected'), data.reconciliation.rejected], [bi('未关联记录', 'Unmatched External'), data.reconciliation.unmatched_external],
    [bi('草稿未归属咨询', 'Unattributed Drafts'), data.reconciliation.unattributed], [bi('待复核差异', 'Conflicts to Review'), data.reconciliation.conflicts],
  ] as const) : []
  const max = Math.max(1, ...stages.map(stage => stage.value ?? 0))
  const used = localMode ? data?.funnel.drafts : data?.utilization.used
  const eligible = data?.utilization.eligible ?? 0
  const utilization = used != null && eligible > 0 ? `${(used / eligible * 100).toFixed(1)}%` : '—'
  const shiftTotal = localMode ? data?.local_schedule?.shifts : data?.schedule.shifts
  const shiftAvailable = localMode ? data?.local_schedule?.available : data?.schedule.available
  const activeReasons = isEn ? reasonsEn : reasonsZh

  return <main className="staff-workspace clinic-pilot">
    <StaffHeader name={data ? data.viewer?.display_name || bi('诊所员工', 'Clinic Staff') : ''} title={bi('单店经营看板', 'Clinic Operations Dashboard')}
      links={data?.viewer?.role === 'ADMIN' ? [{href:'/settlement', title:bi('收费与库存', 'Billing & Stock')}] : data?.viewer ? [
        { href: '/doctor/encounters', title: bi('主治医生工作台', 'Dentist Workspace') },
      ] : []}/>
    <section className="work-panel pilot-source" aria-label={bi('运行数据源状态', 'Data Source Status')}>
      <div><span className={`pilot-source-state ${localMode ? 'FRESH' : (data?.source.status ?? '')}`}>
        {data ? (localMode ? bi('本地独立闭环模式 · 实时汇总', 'Standalone Clinic Mode · Live Summary') : getSourceLabel(data.source.status, locale)) : bi('正在读取经营数据', 'Loading operations metrics…')}
      </span>
        {data?.source.exported_at && <span> · {bi('快照时间', 'Snapshot Time')} <WorkTime value={data.source.exported_at}/></span>}
        {data && localMode && <p>{bi('本地直诊模式，咨询会话与门诊记录分别统计。', 'Standalone outpatient mode: online consultations and walk-in encounters are counted independently.')}</p>}
        {data && !localMode && data.source.status !== 'FRESH' && <p>{data.source.status === 'STALE' ? bi('已超过时效阈值，仅供历史核对。', 'Snapshot exceeded freshness threshold; historical audit only.') : bi('请检查数据源配置。', 'Please verify data source configuration.')}</p>}
      </div>
      <div className="pilot-actions"><label>{bi('统计窗口', 'Time Window')} <select value={windowDays} onChange={event => request(Number(event.target.value))}>
        <option value={7}>{bi('近 7 天', 'Last 7 Days')}</option><option value={30}>{bi('近 30 天', 'Last 30 Days')}</option><option value={90}>{bi('近 90 天', 'Last 90 Days')}</option>
      </select></label><button type="button" disabled={pending} onClick={() => request(windowDays)}><RefreshCw size={16} aria-hidden="true"/> {bi('刷新', 'Refresh')}</button></div>
    </section>
    {pending && <p role="status">{bi('正在读取经营数据', 'Loading operations metrics…')}</p>}
    {!!error && <p className="work-feedback error" role="alert">{isEn ? localizeClinicalText(error, 'en') : error}</p>}
    {data && <div className="pilot-grid">
      {data.outpatient && <section className="work-panel pilot-card"><h2><ClipboardCheck size={20} aria-hidden="true"/>{bi('门诊执行与影像使用', 'Outpatient Execution & Imaging Utilization')}</h2>
        <dl className="pilot-counts pilot-counts-5">{[
          [bi('门诊登记', 'Checked In'),data.outpatient.checked_in],[bi('接诊', 'Seen'),data.outpatient.seen],[bi('已治疗', 'Treated'),data.outpatient.treated],[bi('已结案', 'Closed'),data.outpatient.closed],
          [bi('复诊记录', 'Return Visits'),data.outpatient.return_visits],[bi('影像开单', 'Imaging Orders'),data.outpatient.imaging_orders],[bi('待医生阅片', 'Awaiting Read'),data.outpatient.awaiting_read],
          [bi('待补原片', 'Needs Original'),data.outpatient.needs_original],[bi('医生确认重采', 'Retakes Authorized'),data.outpatient.retake_authorizations],
          [bi('平均回传分钟', 'Avg Turnaround (min)'),data.outpatient.imaging_return_minutes],
        ].map(([title,value])=><div key={String(title)}><dt>{title}</dt><dd>{count(value as number|null)}</dd></div>)}</dl>
        <p>{bi(
          `回传满 24 小时的检查中，已被签署病历引用 ${data.outpatient.referenced_results} / ${data.outpatient.eligible_results} 单。`,
          `Of studies returned >24h ago, ${data.outpatient.referenced_results} / ${data.outpatient.eligible_results} have been cited in signed EMRs.`,
        )}</p>
      </section>}
      <section className={`work-panel pilot-card ${localMode && !data.outpatient ? 'span-full' : ''}`}><h2><CalendarRange size={20} aria-hidden="true"/>{localMode ? bi('门诊进度', 'Outpatient Funnel') : bi('咨询到门诊转化', 'Consultation-to-Visit Funnel')}</h2>
        <p className="work-muted">{localMode
          ? bi(`近 ${data.window_days} 天的门诊记录，含直接就诊。`, `Outpatient visits over the last ${data.window_days} days, including direct walk-ins.`)
          : bi(`近 ${data.window_days} 天的咨询及后续就诊状态，按会话去重。`, `Consultations and downstream visits over the last ${data.window_days} days, deduplicated by thread.`)}</p>
        <ol className="pilot-funnel">{stages.map(stage => <li key={stage.label}>
          <span>{stage.label}</span><div aria-hidden="true"><i style={{ width: `${(stage.value ?? 0) / max * 100}%` }}/></div><strong>{count(stage.value)}</strong>
        </li>)}</ol>
      </section>
      {!localMode && <section className={`work-panel pilot-card ${data.outpatient ? 'span-full' : ''}`}><h2><ClipboardCheck size={20} aria-hidden="true"/>{bi('排班数据利用率', 'Schedule Utilization Rate')}</h2>
        <strong className="pilot-rate">{utilization}</strong>
        <p>{bi(`符合口径 ${count(eligible)} 个咨询 · 已转化为预约 ${count(used)} 个`, `${count(eligible)} eligible consultations · ${count(used)} converted to bookings`)}</p>
        <p className="work-muted">{bi('同一咨询中查询并选用可约排班提交预约，计为一次有效排班利用。', 'Counts when a patient queries live schedule availability and books within the same thread.')}</p>
        <dl className="pilot-counts"><div><dt>{bi('近 14 天排班', '14-Day Shifts')}</dt><dd>{count(shiftTotal)}</dd></div><div><dt>{bi('可用班次', 'Available Slots')}</dt><dd>{count(shiftAvailable)}</dd></div></dl>
      </section>}
      <section className="work-panel pilot-card pilot-reconciliation"><h2><GitCompareArrows size={20} aria-hidden="true"/>{localMode ? bi('咨询与门诊统计', 'Consultations & Outpatient Summary') : bi('预约状态对账', 'Appointment Reconciliation')}</h2>
        <p className="work-muted">{localMode ? bi('咨询与就诊独立计数，直接就诊无需先发起咨询。', 'Consultations and visits are counted separately; walk-in visits require no prior chat.') : bi('草稿审批与履约状态分别统计。', 'Draft approvals and appointment fulfillment are tracked separately.')}</p>
        <dl className="pilot-counts">{reconciliation.map(([label,value]) => <div key={label}><dt>{label}</dt><dd>{count(value)}</dd></div>)}</dl>
        {!localMode && !!Object.keys(data.reconciliation.reasons ?? {}).length && <details className="pilot-reasons"><summary>{bi('查看对账差异原因', 'View Reconciliation Discrepancies')}</summary><ul>
          {Object.entries(data.reconciliation.reasons ?? {}).map(([reason,quantity]) => <li key={reason}>{activeReasons[reason] ?? bi('其他待复核原因', 'Other discrepancy pending review')} · {count(quantity)}</li>)}
        </ul></details>}
      </section>
      <section className="work-panel pilot-card pilot-reconciliation"><h2><CalendarRange size={20} aria-hidden="true"/>{bi('本地排班明细', 'Clinic Shift Schedule')}</h2>
        <button type="button" onClick={() => void readSchedule()} disabled={scheduleBusy}>{scheduleBusy ? bi('正在读取', 'Loading…') : schedule ? bi('刷新班次', 'Refresh Shifts') : bi('查看近 14 天班次', 'View 14-Day Shifts')}</button>
        {scheduleError && <p role="alert">{isEn ? localizeClinicalText(scheduleError, 'en') : scheduleError}</p>}
        {schedule && <><p className="work-muted">{schedule.local_mode ? bi('本地排班库', 'Local Schedule Registry') : getSourceLabel(schedule.source.status, locale)} · {bi(`${count(schedule.items.length)} 个已返回班次`, `${count(schedule.items.length)} shifts returned`)}</p>
          {!!schedule.items.length && <ul className="pilot-shift-list">{schedule.items.map(shift => <li key={shift.shift_id}>
            <strong>{localizePersonName(shift.doctor_name, locale)}</strong><span>{shift.shift_date} · {shift.start_time}–{shift.end_time}</span><span>{shift.is_available ? bi('班次可用', 'Available') : bi('班次停用', 'Unavailable')}</span>
          </li>)}</ul>}</>}
      </section>
    </div>}
  </main>
}
