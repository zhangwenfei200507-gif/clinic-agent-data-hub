import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { ArrowRight, ChevronDown, CircleAlert, ClipboardList, FileHeart, ListFilter, MessageSquareText, Search, Send, Stethoscope, UsersRound, X, ScanLine, Activity, Check, ChevronLeft } from 'lucide-react'
import { api } from '../../lib/api'
import { Transcript, type Msg } from '../patient/ClinicChatPage'
import { StaffHeader, WorkTime } from '../../components/StaffHeader'
import { DentalTwinStudio } from '@dental/DentalTwinStudio'
import type { DentalTwinData } from '@dental/types'
import { DoctorEncounter } from '../outpatient/EncounterWorkspaces'
import { Feedback, useLoad, stateLabel, type Visit } from '../outpatient/workflow'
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
  const warnings = chart.alerts.clinical_alerts
    .map((alert) => alert.note || alert.alert || alert.message || '')
    .filter(Boolean)
  const allergies = chart.alerts.allergies.map((allergy) => allergy.substance || allergy.name || '').filter(Boolean)

  return (
    <div className="space-y-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="chart-patient !m-0">{chart.identity.display_label}</h3>
        {(chart.identity.gender || chart.identity.age_display || chart.identity.age_group) && (
          <span className="work-chip">
            {[
              chart.identity.gender === 'MALE' ? '男' : chart.identity.gender === 'FEMALE' ? '女' : '',
              chart.identity.age_display ||
                (chart.identity.age_months != null ? `${Math.floor(chart.identity.age_months / 12)} 岁` : chart.identity.age_group),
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
            高危临床警示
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
          <strong>过敏史：</strong>
          {allergies.join('、')}
        </p>
      )}

      {chart.overview.l1_profile_summary && <p className="work-muted text-[13px]">{chart.overview.l1_profile_summary}</p>}

      <details className="chart-details" open>
        <summary>
          <ClipboardList size={18} aria-hidden="true" />
          就诊与自述时间轴（{chart.visits.items.length}）
          <ChevronDown size={16} aria-hidden="true" />
        </summary>
        <div className="chart-details-content">
          {chart.visits.items.length ? (
            <ol className="visit-timeline">
              {chart.visits.items.map((visit) => (
                <li key={visit.event_id}>
                  <time>{visit.encounter_date}</time>
                  {visit.anatomical_site && <span className="work-chip">牙位 {visit.anatomical_site}</span>}
                  {(visit.verification_status === 'PENDING_REVIEW' || visit.event_type === 'PATIENT_REPORTED') && (
                    <span className="work-chip pending">患者自述</span>
                  )}
                  {visit.verification_status === 'VERIFIED' && visit.event_type !== 'PATIENT_REPORTED' && (
                    <span className="work-chip ok">已核验</span>
                  )}
                  <p>{visit.description || visit.raw_description || '暂无临床文字记录'}</p>
                </li>
              ))}
            </ol>
          ) : (
            <p>暂无就诊记录</p>
          )}
        </div>
      </details>
    </div>
  )
}

type Patient = { key:string; label:string; threads:Job[]; visits:Visit[] }
const pending = (j:Job) => j.status === 'HANDOFF_REQUESTED'
const waiting = (v:Visit) => ['WAITING','WAITING_VERIFICATION'].includes(v.status)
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
  const source = online && active ? '线上 · 门诊' : firstChat || !visit ? '线上咨询' : '门诊'
  return {...patient, jobs, firstChat, at, source, status, urgent, summary:
    firstChat || !visit ? job.last_message_preview || job.handoff_reason : visit.intake }
}
type Row = ReturnType<typeof describe>
const filters = ['全部','待接诊','接诊中','已结束']
export function DoctorWorkspace() {
  const session = useLoad<{role:string; display_name:string}>('staff/session')
  useEffect(() => {
    if (session.data?.role === 'ADMIN') location.replace('/operations')
  }, [session.data?.role])
  if (session.data?.role !== 'DOCTOR') return <main><Feedback value={session.error}/>{!session.error && '正在核对岗位…'}</main>
  return <DoctorQueue name={session.data.display_name}/>
}

function DoctorQueue({name}: {name: string}) {
  const queue = useLoad<Patient[]>('doctor/workspace', 6000)
  const [filter,setFilter] = useState('全部')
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
    Number(b.urgent)-Number(a.urgent) || filters.indexOf(a.status)-filters.indexOf(b.status)
    || (Date.parse(a.at)-Date.parse(b.at))*(a.status==='待接诊'?1:-1))
  const visible = rows.filter(r=>(filter==='全部'||r.status===filter) && [r.label,r.summary,r.source].join(' ').includes(query.trim()))
  const current = selected ? rows.find(r=>r.key===selected) : visible[0]
  const shown = current
  useEffect(()=>{if(current && !selected) select(current.key)},[current,selected])
  return <main className={'staff-workspace outpatient-staff dw'+(mobile ? ' dw-open':'')}>
    <StaffHeader title="主治医生工作台" name={name} links={[{href:'/operations',title:'经营看板'}]}/>
    <Feedback value={queue.error}/>
    <div className="dw-grid">
      <aside className="dw-list">
        <div className="dw-heading"><UsersRound size={19}/><h2>患者队列</h2><small>{live && !queue.error ? '实时同步' : '定时更新'}</small></div>
        <label className="dw-search"><Search size={17}/><input type="search" aria-label="搜索患者" placeholder="搜索姓名、尾号或主诉" value={query}
          onChange={e=>{setQuery(e.target.value);select('')}}/></label>
        <div className="dw-filters" role="group" aria-label="接诊状态">{filters.map(f=>
          <button key={f} aria-pressed={filter===f} onClick={()=>{setFilter(f);select('')}}>{f} <b>{f==='全部'?rows.length:rows.filter(r=>r.status===f).length}</b></button>)}</div>
        <div className="dw-rows">{visible.map(r=>
          <button key={r.key} className="dw-item" aria-pressed={r.key===current?.key} onClick={()=>{select(r.key);setMobile(true)}}>
            <span><strong>{r.label}</strong><em data-state={r.status}>{r.urgent?'优先 · ':''}{r.status}</em></span>
            <span className="dw-meta">{r.source}<WorkTime value={r.at}/></span>
            <span className="dw-preview">{r.summary}</span>
          </button>)}
          {!visible.length && <p>{queue.data?'暂无符合条件的患者':'正在读取队列…'}</p>}
        </div>
      </aside>
      <div className="dw-main">
        <button className="dw-back" onClick={()=>setMobile(false)}><ChevronLeft size={17}/>患者队列</button>
        {shown ? <PatientDesk key={shown.key} row={shown} refresh={queue.refresh}/> :
          <div className="dw-empty"><ListFilter/><h2>{selected?'该条目已移出队列':'暂无选中患者'}</h2><p>从队列选择一位患者，查看咨询和就诊记录。</p></div>}
      </div>
    </div>
  </main>
}

function PatientDesk({row,refresh}:{row:Row;refresh:()=>void}){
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
  const risks = chart ? [...chart.alerts.allergies.map(a=>a.substance||a.name),...chart.alerts.clinical_alerts.map(a=>a.note||a.alert||a.message)].filter(Boolean) : []
  return <>
    <div className="dw-profile">
      <div className="dw-avatar">{row.label.slice(0,1)}</div>
      <div className="dw-identity">
        <h2>{row.label}<em data-state={row.status}>{row.status}</em></h2>
        <p>{[chart?.identity.gender==='MALE'?'男':chart?.identity.gender==='FEMALE'?'女':'',chart?.identity.age_display||chart?.identity.age_group,
          row.source, row.threads.length>1?row.threads.length+' 次咨询':'',row.visits.length>1?row.visits.length+' 次门诊':''].filter(Boolean).join(' · ')}</p>
      </div>
      <button className="dw-outline" onClick={()=>dialog.current?.showModal()}><FileHeart size={17}/>患者档案</button>
      {risks.length>0 && <div className="dw-risk"><CircleAlert size={16}/>{risks.join(' · ')}</div>}
      {profile.error && <div className="dw-risk">档案读取失败，尚未核对风险提示</div>}
    </div>
    <dialog ref={dialog} className="dw-chart" aria-label="患者档案">
      <div className="dw-heading"><FileHeart size={19}/><h2>患者档案</h2><button aria-label="关闭档案" onClick={()=>dialog.current?.close()}><X size={20}/></button></div>
      {chart?<ClinicalContext chart={chart}/>:<p>{profile.error || (hasChart?'正在加载…':visit?'接诊后可查看完整档案':'访客尚未建档')}</p>}
      {!ready && job?.patient_uuid && <OnlineTwin patient={row.key}/>}
    </dialog>
    <div className="dw-tabs" role="group" aria-label="接诊工作区">
      {stages.map(t=><button key={t} aria-pressed={tab===t} onClick={()=>change(t)}>
        {t==='咨询' && <MessageSquareText size={16}/>}{t==='检查' && <ScanLine size={16}/>}{t}
        {t==='咨询' && row.jobs.some(pending) && <b aria-label="有待接诊会话"/>}
      </button>)}
    </div>
    {job && <div hidden={tab!=='咨询'}>
      {row.jobs.length>1 && <select className="dw-picker" aria-label="选择咨询" value={job.thread_id} onChange={e=>chooseJob(e.target.value)}>
        {row.jobs.map(j=><option key={j.thread_id} value={j.thread_id}>{new Date(j.last_message_at).toLocaleString('zh-CN')} · {pending(j)?'待接诊':j.status==='RESOLVED'?'已结束':'接诊中'}</option>)}</select>}
      <Chat key={job.thread_id} job={job} refresh={refresh} active={active} onTransfer={id=>{setTransfer(id);refresh()}}/>
    </div>}
    {visit && <div hidden={tab==='咨询'}>
      {row.visits.length>1 && <select className="dw-picker" aria-label="选择门诊" value={visit.encounter_id} onChange={e=>{chooseVisit(e.target.value);change('病历')}}>
        {row.visits.map(v=><option key={v.encounter_id} value={v.encounter_id}>{new Date(v.created_at).toLocaleString('zh-CN')} · {stateLabel[v.status]} · {v.intake.slice(0,28)}</option>)}</select>}
      <DoctorEncounter key={visit.encounter_id} visit={visit} tab={tab} setTab={change} refresh={()=>{refresh();profile.refresh()}}/>
    </div>}
  </>
}

function OnlineTwin({patient}:{patient:string}){
  const [open,setOpen]=useState(false)
  const twin=useLoad<DentalTwinData>(open?'doctor/patients/'+patient+'/dental-twin':'')
  return <details onToggle={e=>setOpen(e.currentTarget.open)}><summary>3D 牙位图</summary>
    {open && twin.data && <DentalTwinStudio mode="hub" theme="light" twinData={twin.data} canEditAnnotations={false}/>}
    <Feedback value={twin.error}/>
  </details>
}


function Chat({job,refresh,onTransfer,active}:{job:Job;refresh:()=>void;onTransfer:(id:string)=>void;active:boolean}){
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
  return <section className="dw-chat">
    {pending(job) ? <div className="dw-handoff">
      <span><Stethoscope size={21}/>AI 客服转接</span>
      <h3>{job.handoff_reason || '患者申请医生接诊'}</h3>
      <p>{job.last_message_preview || '接诊后查看完整咨询内容'}</p>
      <button className="dw-primary" disabled={!!busy} onClick={()=>void submit('claim')}>接诊并回复<ArrowRight size={17}/></button>
    </div>:<>
      <div className="dw-heading"><Activity size={18}/><strong>咨询记录</strong>
        {job.status==='DOCTOR_ACTIVE' && (job.patient_uuid ?
          <button className="dw-primary" disabled={!!busy} onClick={()=>void submit('encounter')}>
            {active?'进入当前门诊':'转入门诊'}<ArrowRight size={16}/></button>:<small>请患者先完成建档</small>)}
        {job.status==='RESOLVED' && <small><Check size={16}/>咨询已结束</small>}
      </div>
      <div className="visit-transcript" ref={scroll} tabIndex={0} aria-label="咨询记录"
        onScroll={e=>{const el=e.currentTarget;follow.current=el.scrollHeight-el.clientHeight-el.scrollTop<48}}>
        {detail.data?<Transcript messages={detail.data.messages} viewerRole="DOCTOR"/>:<p>正在读取会话…</p>}
      </div>
      {job.status==='DOCTOR_ACTIVE' && <form className="doctor-composer" onSubmit={e=>{e.preventDefault();if(message.trim())void submit('reply')}}>
        <textarea aria-label="主治医生回复" disabled={!!busy} rows={2} maxLength={2000} value={message} onChange={e=>write(e.target.value)} placeholder="回复患者…"/>
        <div className="dw-heading">
          <button className="dw-outline" type="button" disabled={!!busy} onClick={()=>void submit('resolve')}>结束咨询</button>
          <button className="dw-primary" disabled={!!busy||!message.trim()}><Send size={16}/>发送回复</button>
        </div>
      </form>}
    </>}
    <Feedback value={error||detail.error}/>
  </section>
}
