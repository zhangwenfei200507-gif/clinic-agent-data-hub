import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { ArrowRight, ChevronDown, CircleAlert, ClipboardList, FileHeart, ListFilter, MessageSquareText, Search, Send, Stethoscope, UsersRound, X, ScanLine, Activity, Check, ChevronLeft } from 'lucide-react'
import { useI18n, type Locale } from '../../../../shared/i18n'
import { localizeAge, localizeClinicalText, localizeGender, localizePersonName } from '../../../../shared/i18nData'
import { api } from '../../lib/api'
import { Transcript, type Msg } from '../patient/ClinicChatPage'
import { StaffHeader, WorkTime } from '../../components/StaffHeader'
import { DentalTwinStudio } from '@dental/DentalTwinStudio'
import type { DentalTwinData } from '@dental/types'
import { DoctorEncounter } from '../outpatient/EncounterWorkspaces'
import { Feedback, getStateLabel, useLoad, type Visit } from '../outpatient/workflow'
import '../../staff.css'

type Status = 'HANDOFF_REQUESTED' | 'DOCTOR_ACTIVE' | 'RESOLVED'
interface Job {
  thread_id: string
  patient_uuid?: string | null
  status: Status
  priority: string
  last_message_at: string
  handoff_reason: string
  patient_label: string
  last_message_preview: string
}

interface Detail {
  messages: Msg[]
  patient_uuid: string | null
  drafts: {
    draft_id: string
    title: string
    appointment_date?: string
    start_time?: string
    doctor_name?: string
    created_at?: string
  }[]
  status: Status
}

interface Clinical {
  identity: { display_label: string; gender?: string | null; age_group?: string | null; age_months?: number | null; age_display?: string | null }
  overview: { l1_profile_summary?: string }
  alerts: {
    allergies: { substance?: string; name?: string }[]
    clinical_alerts: { note?: string; alert?: string; message?: string }[]
  }
  visits: {
    items: {
      event_id: string
      anatomical_site?: string
      description?: string
      raw_description?: string
      encounter_date: string
      event_type: string
      verification_status?: string
    }[]
  }
}

function ClinicalContext({ chart }: { chart: Clinical }) {
  const { locale, isEn, bi } = useI18n()
  const locText = (raw?: string | null) => (raw ? (isEn ? localizeClinicalText(raw, 'en') : raw) : '')
  const warnings = chart.alerts.clinical_alerts
    .map((alert) => alert.note || alert.alert || alert.message || '')
    .filter(Boolean)
    .map((text) => locText(text))
  const allergies = chart.alerts.allergies
    .map((allergy) => allergy.substance || allergy.name || '')
    .filter(Boolean)
    .map((text) => locText(text))
  const ageText = chart.identity.age_display
    ? localizeAge(chart.identity.age_display, locale)
    : chart.identity.age_months != null
      ? bi(`${Math.floor(chart.identity.age_months / 12)} 岁`, `${Math.floor(chart.identity.age_months / 12)} yrs`)
      : chart.identity.age_group
        ? localizeAge(chart.identity.age_group, locale)
        : ''

  return (
    <div className="space-y-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="chart-patient !m-0">{localizePersonName(chart.identity.display_label, locale)}</h3>
        {(chart.identity.gender || ageText) && (
          <span className="work-chip">
            {[
              chart.identity.gender ? localizeGender(chart.identity.gender, locale) : '',
              ageText,
            ]
              .filter(Boolean)
              .join(' · ')}
          </span>
        )}
      </div>

      {!!warnings.length && (
        <div className="chart-alert">
          <h4>
            <CircleAlert size={17} aria-hidden="true" />
            {bi('高危临床警示', 'High-Risk Clinical Alerts')}
          </h4>
          <ul>
            {warnings.map((text, index) => (
              <li key={index}>{text}</li>
            ))}
          </ul>
        </div>
      )}

      {!!allergies.length && (
        <p className="rounded-xl bg-amber-50 border border-amber-200 px-3 py-2 text-[13px] text-amber-900 m-0">
          <strong>{bi('过敏史：', 'Allergies: ')}</strong>
          {allergies.join(bi('、', ', '))}
        </p>
      )}

      {chart.overview.l1_profile_summary && <p className="work-muted text-[13px]">{locText(chart.overview.l1_profile_summary)}</p>}

      <details className="chart-details" open>
        <summary>
          <ClipboardList size={18} aria-hidden="true" />
          {bi(`就诊与自述时间轴（${chart.visits.items.length}）`, `Clinical & Self-Reported Timeline (${chart.visits.items.length})`)}
          <ChevronDown size={16} aria-hidden="true" />
        </summary>
        <div className="chart-details-content">
          {chart.visits.items.length ? (
            <ol className="visit-timeline">
              {chart.visits.items.map((visit) => (
                <li key={visit.event_id}>
                  <time>{visit.encounter_date}</time>
                  {visit.anatomical_site && <span className="work-chip">{bi(`牙位 ${visit.anatomical_site}`, `Tooth #${visit.anatomical_site}`)}</span>}
                  {(visit.verification_status === 'PENDING_REVIEW' || visit.event_type === 'PATIENT_REPORTED') && (
                    <span className="work-chip pending">{bi('患者自述', 'Patient Reported')}</span>
                  )}
                  {visit.verification_status === 'VERIFIED' && visit.event_type !== 'PATIENT_REPORTED' && (
                    <span className="work-chip ok">{bi('已核验', 'Verified')}</span>
                  )}
                  <p>{locText(visit.description || visit.raw_description) || bi('暂无临床文字记录', 'No clinical text recorded.')}</p>
                </li>
              ))}
            </ol>
          ) : (
            <p>{bi('暂无就诊记录', 'No clinical visits yet.')}</p>
          )}
        </div>
      </details>
    </div>
  )
}

type Patient = { key:string; label:string; threads:Job[]; visits:Visit[] }
const pending = (j:Job) => j.status === 'HANDOFF_REQUESTED'
const waiting = (v:Visit) => ['WAITING','WAITING_VERIFICATION'].includes(v.status)
type SourceKind = 'BOTH' | 'ONLINE' | 'OUTPATIENT'
function describe(patient: Patient) {
  const jobs = patient.threads.slice().sort((a,b) =>
    Number(pending(b))-Number(pending(a)) ||
    Number(b.status==='DOCTOR_ACTIVE')-Number(a.status==='DOCTOR_ACTIVE') ||
    Number(b.priority==='HIGH_RISK')-Number(a.priority==='HIGH_RISK') ||
    Date.parse(b.last_message_at)-Date.parse(a.last_message_at))
  const job = jobs[0], visit = patient.visits[0]
  const online = job && job.status!=='RESOLVED'
  const urgent = online && job.priority==='HIGH_RISK'
  const active = visit && (waiting(visit) || visit.status==='ACTIVE')
  const status = (job && pending(job)) || (visit && waiting(visit)) ? '待接诊' : online || active ? '接诊中' : '已结束'
  const firstChat = online && (!active || pending(job))
  const at = firstChat || !visit ? job.last_message_at : visit.created_at
  const source: SourceKind = online && active ? 'BOTH' : firstChat || !visit ? 'ONLINE' : 'OUTPATIENT'
  return {...patient, jobs, firstChat, at, source, status, urgent, summary:
    firstChat || !visit ? job.last_message_preview || job.handoff_reason : visit.intake }
}
type Row = ReturnType<typeof describe>
const filters = ['全部','待接诊','接诊中','已结束'] as const

function filterLabel(key: string, locale: Locale): string {
  if (locale !== 'en') return key
  const map: Record<string, string> = {
    全部: 'All',
    待接诊: 'Waiting',
    接诊中: 'Active',
    已结束: 'Closed',
  }
  return map[key] || key
}

function sourceLabel(kind: SourceKind, locale: Locale): string {
  if (locale === 'en') {
    if (kind === 'BOTH') return 'Online · Clinic'
    if (kind === 'ONLINE') return 'Online Consult'
    return 'Outpatient'
  }
  if (kind === 'BOTH') return '线上 · 门诊'
  if (kind === 'ONLINE') return '线上咨询'
  return '门诊'
}

function stageLabel(tab: string, locale: Locale): string {
  if (locale !== 'en') return tab
  const map: Record<string, string> = {
    咨询: 'Consult',
    病历: 'EMR',
    检查: 'Imaging',
    '3D 牙位': '3D Chart',
    治疗方案: 'Plan',
    收费: 'Billing',
    随访与协作: 'Follow-Up',
  }
  return map[tab] || tab
}

export function DoctorWorkspace() {
  const { bi } = useI18n()
  const session = useLoad<{role:string; display_name:string}>('staff/session')
  useEffect(() => {
    if (session.data?.role === 'ADMIN') location.replace('/operations')
  }, [session.data?.role])
  if (session.data?.role !== 'DOCTOR') return <main><Feedback value={session.error}/>{!session.error && bi('正在核对岗位…', 'Verifying role access…')}</main>
  return <DoctorQueue name={session.data.display_name}/>
}

function DoctorQueue({name}: {name: string}) {
  const { locale, isEn, bi } = useI18n()
  const queue = useLoad<Patient[]>('doctor/workspace', 6000)
  const [filter,setFilter] = useState<string>('全部')
  const [query,setQuery] = useState('')
  const [selected,select] = useState('')
  const [live,setLive] = useState(false)
  const [mobile,setMobile] = useState(false)
  const refresh = useRef(queue.refresh)
  useEffect(()=>{
    if (location.pathname==='/doctor/inbox') history.replaceState(null,'','/doctor/encounters')
    const source = new EventSource('/api/doctor/events')
    source.onmessage = () => {setLive(true); refresh.current()}
    source.onerror = () => setLive(false)
    source.addEventListener('expired',()=>location.replace('/staff/login'))
    return ()=>source.close()
  },[])
  const rows = (queue.data || []).map(describe).sort((a,b)=>
    Number(b.urgent)-Number(a.urgent) || filters.indexOf(a.status as (typeof filters)[number])-filters.indexOf(b.status as (typeof filters)[number])
    || (Date.parse(a.at)-Date.parse(b.at))*(a.status==='待接诊'?1:-1))
  const kw = query.trim().toLowerCase()
  const visible = rows.filter(r => {
    if (filter !== '全部' && r.status !== filter) return false
    if (!kw) return true
    const haystack = [
      r.label,
      localizePersonName(r.label, locale),
      r.summary,
      isEn ? localizeClinicalText(r.summary, 'en') : '',
      sourceLabel(r.source, locale),
    ].join(' ').toLowerCase()
    return haystack.includes(kw)
  })
  const current = selected ? rows.find(r=>r.key===selected) : visible[0]
  const shown = current
  useEffect(()=>{if(current && !selected) select(current.key)},[current,selected])
  return <main className={'staff-workspace outpatient-staff dw'+(mobile ? ' dw-open':'')}>
    <StaffHeader title={bi('主治医生工作台', 'Attending Dentist Workspace')} name={name} links={[{href:'/operations',title:bi('经营看板', 'Operations')}]}/>
    <Feedback value={queue.error}/>
    <div className="dw-grid">
      <aside className="dw-list">
        <div className="dw-heading"><UsersRound size={19}/><h2>{bi('患者队列', 'Patient Queue')}</h2><small>{live && !queue.error ? bi('实时同步', 'Live Sync') : bi('定时更新', 'Auto Refresh')}</small></div>
        <label className="dw-search"><Search size={17}/><input type="search" aria-label={bi('搜索患者', 'Search patients')} placeholder={bi('搜索姓名、尾号或主诉', 'Search name, ID, or complaint')} value={query}
          onChange={e=>{setQuery(e.target.value);select('')}}/></label>
        <div className="dw-filters" role="group" aria-label={bi('接诊状态', 'Queue Filter')}>{filters.map(f=>
          <button key={f} aria-pressed={filter===f} onClick={()=>{setFilter(f);select('')}}>{filterLabel(f, locale)} <b>{f==='全部'?rows.length:rows.filter(r=>r.status===f).length}</b></button>)}</div>
        <div className="dw-rows">{visible.map(r=>
          <button key={r.key} className="dw-item" aria-pressed={r.key===current?.key} onClick={()=>{select(r.key);setMobile(true)}}>
            <span><strong>{localizePersonName(r.label, locale)}</strong><em data-state={r.status}>{r.urgent ? bi('优先 · ', 'Priority · ') : ''}{filterLabel(r.status, locale)}</em></span>
            <span className="dw-meta">{sourceLabel(r.source, locale)}<WorkTime value={r.at}/></span>
            <span className="dw-preview">{isEn ? localizeClinicalText(r.summary, 'en') : r.summary}</span>
          </button>)}
          {!visible.length && <p>{queue.data ? bi('暂无符合条件的患者', 'No matching patients.') : bi('正在读取队列…', 'Loading queue…')}</p>}
        </div>
      </aside>
      <div className="dw-main">
        <button className="dw-back" onClick={()=>setMobile(false)}><ChevronLeft size={17}/>{bi('患者队列', 'Patient Queue')}</button>
        {shown ? <PatientDesk key={shown.key} row={shown} refresh={queue.refresh}/> :
          <div className="dw-empty"><ListFilter/><h2>{selected ? bi('该条目已移出队列', 'Patient removed from queue') : bi('暂无选中患者', 'No Patient Selected')}</h2><p>{bi('从队列选择一位患者，查看咨询和就诊记录。', 'Select a patient from the queue to review consultations and clinical visits.')}</p></div>}
      </div>
    </div>
  </main>
}

function PatientDesk({row,refresh}:{row:Row;refresh:()=>void}){
  const { locale, isEn, bi } = useI18n()
  const [threadId,chooseJob] = useState('')
  const [visitId,chooseVisit] = useState('')
  const job = row.jobs.find(x=>x.thread_id===threadId) || row.jobs[0]
  const visit = row.visits.find(v=>v.encounter_id===visitId) || row.visits[0]
  const [section,change] = useState(row.firstChat || !visit?'咨询':'病历')
  const [transfer,setTransfer] = useState('')
  const ready = visit && ['ACTIVE','CLOSED'].includes(visit.status)
  const hasChart = ready || row.threads.some(j=>!!j.patient_uuid)
  const profile = useLoad<Clinical>(hasChart ? 'doctor/patients/'+row.key : '',30000)
  const chart = profile.data
  const active = row.visits.some(v=>v.status==='ACTIVE'||waiting(v))
  const linked = job && row.visits.find(v=>v.encounter_id===transfer)
  useEffect(()=>{
    if(linked){chooseVisit(linked.encounter_id);change('病历');setTransfer('')}
  },[linked])
  const dialog=useRef<HTMLDialogElement>(null)
  const stages = [...(job?['咨询']:[]),...(visit ? ready ? ['病历','检查','3D 牙位','治疗方案','收费','随访与协作'] : ['病历'] : [])]
  const tab = stages.includes(section) ? section : stages[0]
  const risks = chart
    ? [...chart.alerts.allergies.map(a=>a.substance||a.name),...chart.alerts.clinical_alerts.map(a=>a.note||a.alert||a.message)]
        .filter((v): v is string => Boolean(v))
        .map(v => isEn ? localizeClinicalText(v, 'en') : v)
    : []
  const displayName = localizePersonName(row.label, locale)
  const dateLocale = isEn ? 'en-US' : 'zh-CN'
  return <>
    <div className="dw-profile">
      <div className="dw-avatar">{Array.from(displayName)[0] || '?'}</div>
      <div className="dw-identity">
        <h2>{displayName}<em data-state={row.status}>{filterLabel(row.status, locale)}</em></h2>
        <p>{[
          chart?.identity.gender ? localizeGender(chart.identity.gender, locale) : '',
          chart?.identity.age_display || chart?.identity.age_group ? localizeAge(chart.identity.age_display || chart.identity.age_group, locale) : '',
          sourceLabel(row.source, locale),
          row.threads.length>1 ? bi(`${row.threads.length} 次咨询`, `${row.threads.length} consults`) : '',
          row.visits.length>1 ? bi(`${row.visits.length} 次门诊`, `${row.visits.length} visits`) : '',
        ].filter(Boolean).join(' · ')}</p>
      </div>
      <button className="dw-outline" onClick={()=>dialog.current?.showModal()}><FileHeart size={17}/>{bi('患者档案', 'Patient Profile')}</button>
      {risks.length>0 && <div className="dw-risk"><CircleAlert size={16}/>{risks.join(' · ')}</div>}
      {profile.error && <div className="dw-risk">{bi('档案读取失败，尚未核对风险提示', 'Failed to load profile — clinical alerts unverified')}</div>}
    </div>
    <dialog ref={dialog} className="dw-chart" aria-label={bi('患者档案', 'Patient Profile')}>
      <div className="dw-heading"><FileHeart size={19}/><h2>{bi('患者档案', 'Patient Profile')}</h2><button aria-label={bi('关闭档案', 'Close profile')} onClick={()=>dialog.current?.close()}><X size={20}/></button></div>
      {chart ? <ClinicalContext chart={chart}/> : <p>{profile.error ? (isEn ? localizeClinicalText(profile.error, 'en') : profile.error) : (hasChart ? bi('正在加载…', 'Loading…') : visit ? bi('接诊后可查看完整档案', 'Start encounter to view full profile') : bi('访客尚未建档', 'Guest patient not yet registered'))}</p>}
      {!ready && job?.patient_uuid && <OnlineTwin patient={row.key}/>}
    </dialog>
    <div className="dw-tabs" role="group" aria-label={bi('接诊工作区', 'Encounter Sections')}>
      {stages.map(t=><button key={t} aria-pressed={tab===t} onClick={()=>change(t)}>
        {t==='咨询' && <MessageSquareText size={16}/>}{t==='检查' && <ScanLine size={16}/>}{stageLabel(t, locale)}
        {t==='咨询' && row.jobs.some(pending) && <b aria-label={bi('有待接诊会话', 'Pending consultation handoff')}/>}
      </button>)}
    </div>
    {job && <div hidden={tab!=='咨询'}>
      {row.jobs.length>1 && <select className="dw-picker" aria-label={bi('选择咨询', 'Select consultation')} value={job.thread_id} onChange={e=>chooseJob(e.target.value)}>
        {row.jobs.map(j=><option key={j.thread_id} value={j.thread_id}>{new Date(j.last_message_at).toLocaleString(dateLocale, { hour12: false })} · {pending(j) ? bi('待接诊', 'Waiting') : j.status==='RESOLVED' ? bi('已结束', 'Closed') : bi('接诊中', 'Active')}</option>)}</select>}
      <Chat key={job.thread_id} job={job} refresh={refresh} active={active} onTransfer={id=>{setTransfer(id);refresh()}}/>
    </div>}
    {visit && <div hidden={tab==='咨询'}>
      {row.visits.length>1 && <select className="dw-picker" aria-label={bi('选择门诊', 'Select encounter')} value={visit.encounter_id} onChange={e=>{chooseVisit(e.target.value);change('病历')}}>
        {row.visits.map(v=><option key={v.encounter_id} value={v.encounter_id}>{new Date(v.created_at).toLocaleString(dateLocale, { hour12: false })} · {getStateLabel(v.status, locale)} · {(isEn ? localizeClinicalText(v.intake, 'en') : v.intake).slice(0,28)}</option>)}</select>}
      <DoctorEncounter key={visit.encounter_id} visit={visit} tab={tab} setTab={change} refresh={()=>{refresh();profile.refresh()}}/>
    </div>}
  </>
}

function OnlineTwin({patient}:{patient:string}){
  const { bi } = useI18n()
  const [open,setOpen]=useState(false)
  const twin=useLoad<DentalTwinData>(open?'doctor/patients/'+patient+'/dental-twin':'')
  return <details onToggle={e=>setOpen(e.currentTarget.open)}><summary>{bi('3D 牙位图', '3D Dental Chart')}</summary>
    {open && twin.data && <DentalTwinStudio mode="hub" theme="light" twinData={twin.data} canEditAnnotations={false}/>}
    <Feedback value={twin.error}/>
  </details>
}


function Chat({job,refresh,onTransfer,active}:{job:Job;refresh:()=>void;onTransfer:(id:string)=>void;active:boolean}){
  const { isEn, bi } = useI18n()
  const base = 'doctor/threads/'+job.thread_id
  const detail = useLoad<Detail>(pending(job)?'':base)
  const [message,write]=useState('')
  const [error,setError]=useState('')
  const [busy,setBusy]=useState('')
  const scroll=useRef<HTMLDivElement>(null)
  const follow=useRef(true)
  const last = detail.data?.messages.at(-1)?.message_id
  useEffect(()=>{ if(!pending(job)) detail.refresh() },[job.last_message_at])
  useLayoutEffect(()=>{
    if(scroll.current && follow.current) scroll.current.scrollTop=scroll.current.scrollHeight
  },[last])
  async function submit(kind:string){
    if (busy) return
    setError('');setBusy(kind)
    try{
      const result=await api<{encounter_id:string}>(base+'/'+kind,'POST',kind==='reply'?{message:message.trim()}:undefined)
      if(kind==='reply'){write('');follow.current=true}
      if(kind==='encounter') onTransfer(result.encounter_id)
      refresh()
      if(kind!=='claim') detail.refresh()
    }catch(e){setError((e as Error).message)}
    finally{setBusy('')}
  }
  const locText = (raw?: string | null) => (raw ? (isEn ? localizeClinicalText(raw, 'en') : raw) : '')
  return <section className="dw-chat">
    {pending(job) ? <div className="dw-handoff">
      <span><Stethoscope size={21}/>{bi('AI 客服转接', 'AI Concierge Handoff')}</span>
      <h3>{locText(job.handoff_reason) || bi('患者申请医生接诊', 'Patient requested dentist consultation')}</h3>
      <p>{locText(job.last_message_preview) || bi('接诊后查看完整咨询内容', 'Claim to view the full consultation transcript')}</p>
      <button className="dw-primary" disabled={!!busy} onClick={()=>void submit('claim')}>{bi('接诊并回复', 'Claim & Reply')}<ArrowRight size={17}/></button>
    </div>:<>
      <div className="dw-heading"><Activity size={18}/><strong>{bi('咨询记录', 'Consultation Transcript')}</strong>
        {job.status==='DOCTOR_ACTIVE' && (job.patient_uuid ?
          <button className="dw-primary" disabled={!!busy} onClick={()=>void submit('encounter')}>
            {active ? bi('进入当前门诊', 'Open Active Visit') : bi('转入门诊', 'Start Clinic Visit')}<ArrowRight size={16}/></button> : <small>{bi('请患者先完成建档', 'Patient must register profile first')}</small>)}
        {job.status==='RESOLVED' && <small><Check size={16}/>{bi('咨询已结束', 'Consultation Closed')}</small>}
      </div>
      <div className="visit-transcript" ref={scroll} tabIndex={0} aria-label={bi('咨询记录', 'Consultation transcript')}
        onScroll={e=>{const el=e.currentTarget;follow.current=el.scrollHeight-el.clientHeight-el.scrollTop<48}}>
        {detail.data?<Transcript messages={detail.data.messages} viewerRole="DOCTOR"/>:<p>{bi('正在读取会话…', 'Loading conversation…')}</p>}
      </div>
      {job.status==='DOCTOR_ACTIVE' && <form className="doctor-composer" onSubmit={e=>{e.preventDefault();if(message.trim())void submit('reply')}}>
        <textarea aria-label={bi('主治医生回复', 'Dentist reply')} disabled={!!busy} rows={2} maxLength={2000} value={message} onChange={e=>write(e.target.value)} placeholder={bi('回复患者…', 'Reply to patient…')}/>
        <div className="dw-heading">
          <button className="dw-outline" type="button" disabled={!!busy} onClick={()=>void submit('resolve')}>{bi('结束咨询', 'End Consult')}</button>
          <button className="dw-primary" disabled={!!busy||!message.trim()}><Send size={16}/>{bi('发送回复', 'Send Reply')}</button>
        </div>
      </form>}
    </>}
    <Feedback value={error||detail.error}/>
  </section>
}
