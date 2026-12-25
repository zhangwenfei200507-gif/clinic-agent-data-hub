import { useEffect, useState } from 'react'
import { CalendarRange, ClipboardCheck, GitCompareArrows, RefreshCw } from 'lucide-react'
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

const format = new Intl.NumberFormat('zh-CN')
const count = (value: number | null | undefined) => value == null ? '—' : format.format(value)

const sourceLabels: Record<PilotOverview['source']['status'], string> = {
  FRESH: '院内快照有效', STALE: '院内快照已过期', UNAVAILABLE: '院内数据暂不可用',
}
const reasons: Record<string,string> = {
  NO_EXTERNAL_LINK:'等待院内关联编号', AMBIGUOUS_APPOINTMENT_LINK:'存在多条关联', INVALID_APPOINTMENT_LINK:'关联预约不存在或替换关系有误',
  IDENTITY_MISMATCH:'患者映射不匹配', CONFLICTING_ARRIVAL:'签到记录与预约状态冲突',
  MISSING_REPLACEMENT_APPOINTMENT:'缺少有效替补预约',
  MISSING_ARRIVAL_RECEIPT:'缺少到诊凭据', INVALID_SLOT:'时段格式无效', UNKNOWN_STATUS:'院内状态待映射',
  SOURCE_UNAVAILABLE:'院内数据不可用',
}

export function PilotOperationsPage() {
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

  const localMode = Boolean(data?.local_mode || (data?.source.status === 'UNAVAILABLE' && data?.source.reason === 'SOURCE_NOT_CONFIGURED'))
  const stages = data ? (localMode ? [
    {label:'门诊登记', value:data.outpatient?.checked_in ?? 0},
    {label:'医生接诊', value:data.outpatient?.seen ?? 0},
    {label:'门诊结案', value:data.outpatient?.closed ?? 0},
  ] : [
    {label:'AI 咨询会话', value:data.funnel.consultations},
    {label:'提交预约申请', value:data.funnel.drafts},
    {label:'院内确认', value:data.funnel.confirmed},
    {label:'已到诊', value:data.funnel.arrived},
  ]) : []
  const reconciliation = data ? (localMode ? [
    ['AI 咨询会话', data.funnel.consultations],
    ['门诊登记', data.outpatient?.checked_in ?? 0],
    ['完成治疗', data.outpatient?.treated ?? 0],
  ] as const : [
    ['预约草稿', data.reconciliation.draft], ['审批通过，待确认', data.reconciliation.approved],
    ['已确认', data.reconciliation.confirmed], ['已改约', data.reconciliation.rescheduled],
    ['已取消', data.reconciliation.cancelled], ['已到诊', data.reconciliation.arrived],
    ['待确认', data.reconciliation.external_pending], ['未到诊', data.reconciliation.no_show],
    ['已驳回', data.reconciliation.rejected], ['未关联记录', data.reconciliation.unmatched_external],
    ['草稿未归属咨询', data.reconciliation.unattributed], ['待复核差异', data.reconciliation.conflicts],
  ] as const) : []
  const max = Math.max(1, ...stages.map(stage => stage.value ?? 0))
  const used = localMode ? data?.funnel.drafts : data?.utilization.used
  const eligible = data?.utilization.eligible ?? 0
  const utilization = used != null && eligible > 0 ? `${(used / eligible * 100).toFixed(1)}%` : '—'
  const shiftTotal = localMode ? data?.local_schedule?.shifts : data?.schedule.shifts
  const shiftAvailable = localMode ? data?.local_schedule?.available : data?.schedule.available

  return <main className="staff-workspace clinic-pilot">
    <StaffHeader name={data ? data.viewer?.display_name || '诊所员工' : ''} title="单店经营看板"
      links={data?.viewer?.role === "ADMIN" ? [{href:"/settlement", title:"收费与库存"}] : data?.viewer ? [
        { href: '/doctor/encounters', title: '主治医生工作台' },
      ] : []}/>
    <section className="work-panel pilot-source" aria-label="运行数据源状态">
      <div><span className={`pilot-source-state ${localMode ? 'FRESH' : (data?.source.status ?? '')}`}>
        {data ? (localMode ? '本地独立闭环模式 · 实时汇总' : sourceLabels[data.source.status]) : '正在读取经营数据'}
      </span>
        {data?.source.exported_at && <span> · 快照时间 <WorkTime value={data.source.exported_at}/></span>}
        {data && localMode && <p>本地直诊模式，咨询会话与门诊记录分别统计。</p>}
        {data && !localMode && data.source.status !== 'FRESH' && <p>{data.source.status === 'STALE' ? '已超过时效阈值，仅供历史核对。' : '请检查数据源配置。'}</p>}
      </div>
      <div className="pilot-actions"><label>统计窗口 <select value={windowDays} onChange={event => request(Number(event.target.value))}>
        <option value={7}>近 7 天</option><option value={30}>近 30 天</option><option value={90}>近 90 天</option>
      </select></label><button type="button" disabled={pending} onClick={() => request(windowDays)}><RefreshCw size={16} aria-hidden="true"/> 刷新</button></div>
    </section>
    {pending && <p role="status">正在读取经营数据</p>}
    {!!error && <p className="work-feedback error" role="alert">{error}</p>}
    {data && <div className="pilot-grid">
      {data.outpatient && <section className="work-panel pilot-card"><h2><ClipboardCheck size={20} aria-hidden="true"/>门诊执行与影像使用</h2>
        <dl className="pilot-counts pilot-counts-5">{[
          ['门诊登记',data.outpatient.checked_in],['接诊',data.outpatient.seen],['已治疗',data.outpatient.treated],['已结案',data.outpatient.closed],
          ['复诊记录',data.outpatient.return_visits],['影像开单',data.outpatient.imaging_orders],['待医生阅片',data.outpatient.awaiting_read],
          ['待补原片',data.outpatient.needs_original],['医生确认重采',data.outpatient.retake_authorizations],
          ['平均回传分钟',data.outpatient.imaging_return_minutes],
        ].map(([title,value])=><div key={title}><dt>{title}</dt><dd>{count(value as number|null)}</dd></div>)}</dl>
        <p>回传满 24 小时的检查中，已被签署病历引用 {data.outpatient.referenced_results} / {data.outpatient.eligible_results} 单。</p>
      </section>}
      <section className={`work-panel pilot-card ${localMode && !data.outpatient ? "span-full":""}`}><h2><CalendarRange size={20} aria-hidden="true"/>{localMode ? "门诊进度" : "咨询到门诊转化"}</h2>
        <p className="work-muted">近 {data.window_days} 天{localMode ? "的门诊记录，含直接就诊。" : "的咨询及后续就诊状态，按会话去重。"}</p>
        <ol className="pilot-funnel">{stages.map(stage => <li key={stage.label}>
          <span>{stage.label}</span><div aria-hidden="true"><i style={{ width: `${(stage.value ?? 0) / max * 100}%` }}/></div><strong>{count(stage.value)}</strong>
        </li>)}</ol>
      </section>
      {!localMode && <section className={`work-panel pilot-card ${data.outpatient ? "span-full":""}`}><h2><ClipboardCheck size={20} aria-hidden="true"/>排班数据利用率</h2>
        <strong className="pilot-rate">{utilization}</strong>
        <p>符合口径 {count(eligible)} 个咨询 · 已转化为预约 {count(used)} 个</p>
        <p className="work-muted">同一咨询中查询并选用可约排班提交预约，计为一次有效排班利用。</p>
        <dl className="pilot-counts"><div><dt>近 14 天排班</dt><dd>{count(shiftTotal)}</dd></div><div><dt>可用班次</dt><dd>{count(shiftAvailable)}</dd></div></dl>
      </section>}
      <section className="work-panel pilot-card pilot-reconciliation"><h2><GitCompareArrows size={20} aria-hidden="true"/>{localMode ? '咨询与门诊统计' : '预约状态对账'}</h2>
        <p className="work-muted">{localMode ? '咨询与就诊独立计数，直接就诊无需先发起咨询。' : '草稿审批与履约状态分别统计。'}</p>
        <dl className="pilot-counts">{reconciliation.map(([label,value]) => <div key={label}><dt>{label}</dt><dd>{count(value)}</dd></div>)}</dl>
        {!localMode && !!Object.keys(data.reconciliation.reasons ?? {}).length && <details className="pilot-reasons"><summary>查看对账差异原因</summary><ul>
          {Object.entries(data.reconciliation.reasons ?? {}).map(([reason,quantity]) => <li key={reason}>{reasons[reason] ?? '其他待复核原因'} · {count(quantity)}</li>)}
        </ul></details>}
      </section>
      <section className="work-panel pilot-card pilot-reconciliation"><h2><CalendarRange size={20} aria-hidden="true"/>本地排班明细</h2>
        <button type="button" onClick={() => void readSchedule()} disabled={scheduleBusy}>{scheduleBusy ? '正在读取' : schedule ? '刷新班次' : '查看近 14 天班次'}</button>
        {scheduleError && <p role="alert">{scheduleError}</p>}
        {schedule && <><p className="work-muted">{schedule.local_mode ? '本地排班库' : sourceLabels[schedule.source.status]} · {count(schedule.items.length)} 个已返回班次</p>
          {!!schedule.items.length && <ul className="pilot-shift-list">{schedule.items.map(shift => <li key={shift.shift_id}>
            <strong>{shift.doctor_name}</strong><span>{shift.shift_date} · {shift.start_time}–{shift.end_time}</span><span>{shift.is_available ? '班次可用' : '班次停用'}</span>
          </li>)}</ul>}</>}
      </section>
    </div>}
  </main>
}
