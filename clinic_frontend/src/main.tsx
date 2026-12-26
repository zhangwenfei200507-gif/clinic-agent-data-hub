/// <reference types="vite/client" />
import { createRoot } from 'react-dom/client'
import { useEffect, useState } from 'react'
import { ArrowRight, ClipboardList, Home, Send, Tag, CalendarCheck2, ReceiptText, Files, MessageCircle, UserRound } from 'lucide-react'
import { useI18n } from '../../shared/i18n'
import { localizeClinicalText, localizePersonName } from '../../shared/i18nData'
import { LanguageSwitch } from '../../shared/LanguageSwitch'
import { api, type Account } from './lib/api'
import { ClinicLoginPage } from './pages/patient/ClinicLoginPage'
import { ClinicAccountPage } from './pages/patient/ClinicAccountPage'
import { ClinicChatPage } from './pages/patient/ClinicChatPage'
import { ClinicBillsPage } from './pages/patient/ClinicBillsPage'
import { ClinicRecordsPage } from './pages/patient/ClinicRecordsPage'
import { ToothMark } from './components/StaffHeader'
import { DoctorWorkspace } from './pages/doctor/DoctorWorkspace'
import { PilotOperationsPage } from './pages/operations/PilotOperationsPage'
import { ImagingPage } from './pages/imaging/ImagingPage'
import { PatientEncounterPage, PatientProgressLink } from './pages/outpatient/EncounterWorkspaces'
import { ImagingQueuePage } from './pages/imaging/ImagingPage'
import { SettlementPage } from './pages/outpatient/SettlementPage'
import { NursingPage } from './pages/outpatient/SettlementPage'
import './style.css'

const navigation = [
  ['/clinic/chat','咨询','Consult',MessageCircle], ['/clinic/bills','账单','Bills',ReceiptText],
  ['/clinic/encounters','就诊','Visits',CalendarCheck2],
  ['/clinic/records','档案','Records',Files], ['/clinic/me','我的','Account',UserRound],
] as const

type Employee = { role: string; default_route: string }
function StaffRoleGuard({route}:{route:string}){
  const { locale, bi } = useI18n()
  const [employee,setEmployee]=useState<Employee>()
  const [error,setError]=useState('')
  useEffect(()=>{
    let active=true
    api<Employee>('staff/session').then(data=>{if(active)setEmployee(data)}).catch(e=>{if(active)setError(e.message)})
    return ()=>{ active=false }
  },[])
  const allowed = route==='/settlement'?['ADMIN']:route==='/operations'?['ADMIN','DOCTOR']:
    route==='/doctor/nursing'?['NURSE']:route.startsWith('/imaging')?['DOCTOR','IMAGING']:['DOCTOR']
  const redirect = employee && !allowed.includes(employee.role) ? employee.default_route : ''
  useEffect(()=>{if(redirect)location.replace(redirect)},[redirect])
  if(!employee || redirect)return <main role="status">{error ? localizeClinicalText(error, locale) : bi('正在确认员工工作区…', 'Verifying staff workspace…')}</main>
  if(route==='/doctor/inbox'||route==='/doctor/encounters')return <DoctorWorkspace/>
  if(route==='/doctor/nursing')return <NursingPage/>
  if(route==='/settlement')return <SettlementPage/>
  if(route==='/operations')return <PilotOperationsPage/>
  if(route==='/imaging/attachments' || route==='/imaging' && new URLSearchParams(location.search).has('thread_id'))return <ImagingPage/>
  if(route==='/imaging')return <ImagingQueuePage/>
  return <a href={employee.default_route}>{bi('返回工作区', 'Return to Workspace')}</a>
}

function ClinicApp() {
  const { locale, bi } = useI18n()
  const [account,setAccount]=useState<Account>()
  const [route,setRoute]=useState(location.pathname)
  const [question,setQuestion]=useState('')
  useEffect(()=>{
    document.title = bi('诊所服务平台', 'Dental Clinic Platform')
  },[locale])
  useEffect(()=>{const back=()=>{setQuestion('');setRoute(location.pathname)};window.addEventListener('popstate',back);return()=>window.removeEventListener('popstate',back)},[])
  const [errorMessage,setErrorMessage]=useState('')
  useEffect(()=>{if(location.pathname==='/clinic/appointments'){location.replace('/clinic/bills');return}
    if(location.pathname==='/doctor/login'){location.replace('/staff/login');return}
    if(!['/clinic/login','/staff/login','/settlement','/operations','/imaging','/imaging/attachments'].includes(location.pathname) && !location.pathname.startsWith('/doctor/')) api<Account>('clinic/me').then(setAccount).catch(e=>{
    if(e.status===401)location.replace('/clinic/login')
    else setErrorMessage(e.message)
  })},[])
  if(route==='/clinic/login' || route==='/staff/login')return <ClinicLoginPage/>
  if(route.startsWith('/doctor/') || route.startsWith('/imaging') || ['/settlement','/operations'].includes(route))return <StaffRoleGuard route={route}/>
  function consult(q:string){setQuestion(q);history.pushState(null,'','/clinic/chat');setRoute('/clinic/chat')}
  const patientDisplayName = account?.display_name ? localizePersonName(account.display_name, locale) : ''
  return <main className="workspace"><header className="masthead"><a className="wordmark" href="/"><ToothMark/>{bi('诊所服务平台', 'Dental Clinic')}</a><div className="flex flex-wrap lg:flex-nowrap items-center gap-2 shrink-0"><nav aria-label={bi('主要功能', 'Primary Navigation')}><a className="nav-home" href="/" aria-current={route==='/'?'page':undefined} aria-label={bi('返回首页', 'Home')} title={bi('返回首页', 'Home')}><Home size={19} aria-hidden="true"/></a>{navigation.map(([url,zhTitle,enTitle,Icon])=><a key={url} aria-current={route===url?'page':undefined} href={url}><Icon size={19} aria-hidden="true"/>{bi(zhTitle, enTitle)}</a>)}</nav><LanguageSwitch variant="clinic-header" />{patientDisplayName && <a href="/clinic/me" className="inline-flex items-center gap-1.5 rounded-full border border-teal-200 bg-teal-50/90 px-3 py-1 text-[13px] font-bold text-teal-900 no-underline hover:bg-teal-100 whitespace-nowrap shrink-0" title={bi('当前登录患者', 'Signed-in Patient')}><UserRound size={14} aria-hidden="true"/>{patientDisplayName}</a>}</div></header>
    {account?(route==='/'?<><PatientProgressLink/><ClinicHomePage account={account} onConsult={consult}/></>:route==='/clinic/chat'?<ClinicChatPage account={account} initialMessage={question}/>:
      route==='/clinic/encounters'?<PatientEncounterPage account={account}/>: 
      route==='/clinic/records'?<ClinicRecordsPage account={account}/>:route==='/clinic/bills'?<ClinicBillsPage account={account}/>:route==='/clinic/imaging'?<ImagingPage patientView/>:<ClinicAccountPage account={account}/>):<p role="status">{errorMessage ? localizeClinicalText(errorMessage, locale) : bi('正在加载', 'Loading…')}</p>}</main>
}
const root = import.meta.hot?.data.root ?? createRoot(document.getElementById('root')!)
if (import.meta.hot) import.meta.hot.data.root = root
root.render(<ClinicApp/>)


export function ClinicHomePage({account,onConsult}:{account:Account;onConsult:(q:string)=>void}){
 const { locale, isEn, bi } = useI18n()
 const [question,setQuestion]=useState('')
 const displayName = account.display_name ? localizePersonName(account.display_name, locale) : ''
 const greeting = isEn
   ? (displayName ? `Hi ${displayName},` : 'Hello,')
   : (displayName ? `${displayName}，今天` : '今天，')
 return <><section className="concierge"><div className="concierge-copy"><div className="agent-label"><ToothMark size={23}/>{bi('AI 口腔客服', 'AI Dental Concierge')}</div>
 <h1>{greeting}<br/>{bi('想咨询什么？', 'How can we help today?')}</h1>
 <form className="hero-input" onSubmit={e=>{e.preventDefault();if(question.trim())onConsult(question.trim())}}>
 <input maxLength={2000} required aria-label={bi('咨询内容', 'Consultation question')} value={question} onChange={e=>setQuestion(e.target.value)} placeholder={bi('输入你的问题…', 'Ask about symptoms, pricing, or visits…')}/>
 <button type="submit" aria-label={bi('发送咨询', 'Send message')}><Send size={18}/>{bi('发送', 'Send')}</button></form>
 <div className="suggestions"><button onClick={()=>onConsult(isEn ? "I would like to check the clinic's active pricing." : '我想查询诊所的现行价目。')}><Tag size={16}/>{bi('查诊所价目', 'Check Pricing')}</button>
 <a href="/clinic/bills"><ReceiptText size={16}/>{bi('查看账单', 'View Bills')}</a></div></div></section>
 <section className="service-links"><a href="/clinic/bills"><ReceiptText/><div><h2>{bi('直接就诊与账单', 'Visits & Billing')}</h2><p>{bi('核对诊疗项目、领取物品与费用', 'Review treatment items, supplies, and payments')}</p></div><ArrowRight/></a>
 <a href="/clinic/records"><ClipboardList/><div><h2>{bi('就诊档案与 3D 牙位', 'Records & 3D Dental Chart')}</h2><p>{bi('查看就诊记录、术后指引与 3D 口腔牙位', 'View clinical history, post-op care, and your 3D chart')}</p></div><ArrowRight/></a></section></>
}
