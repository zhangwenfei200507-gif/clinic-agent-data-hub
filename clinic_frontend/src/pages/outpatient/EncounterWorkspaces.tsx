import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { ArrowRight, Bot, CalendarCheck2, CheckCircle2, ClipboardPlus, Maximize2, Minus, Plus, ScanLine, Sparkles, Wand2, X } from 'lucide-react'
import { getLocale, useI18n, type Locale } from '../../../../shared/i18n'
import { localizeClinicalText, localizePersonName } from '../../../../shared/i18nData'
import { WorkTime } from '../../components/StaffHeader'
import { DentalTwinStudio } from '@dental/DentalTwinStudio'
import type { DentalTwinData } from '@dental/types'
import type { Account } from '../../lib/api'
import { api } from '../../lib/api'
import { CareActions, EventList, PlanConsent } from './careViews'
import { Feedback, form, currency, getModalityEntries, getModalityLabel, getStateLabel, localizeUnit, type Statement, postImage, useChange, useLoad, type ClinicalBrief, type Order, type OrderImage, type Visit } from './workflow'

export function PatientEncounterPage({ account }: { account: Account }) {
  const { locale, isEn, bi } = useI18n()
  const visits = useLoad<Visit[]>('clinic/encounters', 6000)
  const action = useChange(visits.refresh)
  const current = visits.data?.find(item => !['CANCELLED','CLOSED'].includes(item.status))
  const rawName = account.display_name || account.profiles[0]?.patient_name || ''
  const displayName = rawName ? localizePersonName(rawName, locale) : ''
  const locText = (raw?: string | null) => (raw ? (isEn ? localizeClinicalText(raw, 'en') : raw) : '')

  return <div className="pass-clinic">
    <section className="outpatient-intro"><span className="op-icon"><CalendarCheck2 aria-hidden="true"/></span><div><h1>{displayName ? `${displayName} · ${bi('本次就诊', 'Current Visit')}` : bi('本次就诊', 'Current Visit')}</h1><p>{bi('实时查看您的门诊接诊、AI 影像检查、治疗方案与复诊安排。', 'Track your outpatient encounter, AI imaging, treatment plan, and follow-ups in real time.')}</p></div></section>
    <Feedback value={action.error || visits.error}/>
    {visits.data && !current && <section className="surface outpatient-panel space-y-3">
      <h2 className="!m-0">{bi('暂无进行中的门诊就诊', 'No Active Outpatient Visit')}</h2>
      <p className="!m-0 text-slate-600 text-[14px]">{bi('提交后即可进入主治医生的接诊队列。医生开单后，在这里核对项目和领取物品。', 'Submit your visit request to enter the attending dentist queue. Review treatment items and supplies here once ordered.')}</p>
      <div className="flex flex-wrap items-center gap-2 pt-1">
        {account.profiles.some(p=>p.relation_type==='SELF') && <form className="op-form w-full" onSubmit={event=>{
          const values=form(event)
          void action.post('clinic/bills/check-in',{request_id:crypto.randomUUID(),
            patient_uuid:account.profiles.find(p=>p.relation_type==='SELF')?.patient_uuid,intake:values.get('intake')})
        }}>
          <label>{bi('本次就诊需求', 'Reason for Visit')}<input name="intake" required maxLength={200} placeholder={bi('请简述希望主治医生了解的情况', 'Briefly describe what you would like your dentist to address')}/></label>
          <button className="primary" disabled={action.busy}>{bi('提交给主治医生', 'Submit to Attending Dentist')}</button>
        </form>}
        <a className="button" href="/clinic/bills">{bi('查看我的账单', 'View My Bills')}</a>
        <a className="button" href="/clinic/chat">{bi('咨询 AI 智能客服', 'Ask AI Concierge')}</a>
        <a className="button" href="/clinic/records">{bi('查看我的 3D 口腔档案', 'View My 3D Dental Chart')}</a>
      </div>
    </section>}
    {visits.data?.map(visit => <section className="surface outpatient-panel" key={visit.encounter_id}>
      <div className="op-section-title"><h2>{current?.encounter_id === visit.encounter_id ? bi('正在办理', 'Active Visit') : bi('就诊记录', 'Visit Record')}</h2><span className="op-state">{getStateLabel(visit.status, locale)}</span></div>
      <p>{locText(visit.intake)} · <WorkTime value={visit.created_at}/></p>
      {!!visit.orders?.length && <div className="op-detail"><h3>{bi('检查安排', 'Imaging Orders')}</h3>{visit.orders.map(order => <div className="op-order" key={order.order_id}>
        <div><strong>{getModalityLabel(order.modality, locale)} · {locText(order.region)}</strong><p>{bi('检查号', 'Order #')} {order.order_id.slice(-8)}</p></div>
        <span className="op-state">{getStateLabel(order.status === 'ISSUED' ? order.task_status : order.status, locale)}</span>
        {order.status === 'ISSUED' && <p className="op-next">{bi('医生已开具检查单，等待生成图像。', 'Imaging order issued by dentist; waiting for capture.')}</p>}
        {order.published && <a href="/clinic/imaging">{bi('查看已发布影像', 'View Released Imaging')}</a>}
        {order.status==='COMPLETED' && !order.published && <p className="op-next">{bi('检查图像已生成，医生发送后，可在此处打开影像。', 'Radiograph generated. It will appear here once released by your dentist.')}</p>}
      </div>)}</div>}
      {visit.events?.some(row=>row.kind==='PROCEDURE_DONE') && <a className="button" href="/clinic/bills">{bi('查看账单与支付', 'View Bill & Pay')}</a>}
      {visit.status === 'ACTIVE' && <PlanConsent visit={visit} action={action}/>}
      {['WAITING','ACTIVE'].includes(visit.status) && <details open={new URLSearchParams(location.search).has('upload') || undefined} className="op-detail"><summary>{bi('补充外院影像', 'Upload External Imaging')}</summary>
        <form className="op-form" onSubmit={event=>{const values=form(event),element=event.currentTarget;const file=values.get('file');
          if(file instanceof File && file.size) void action.run(async()=>{
            await postImage(`/api/clinic/encounters/${visit.encounter_id}/external-images?modality=${values.get('modality')}`,file);element.reset()
          })}}><label>{bi('资料分类', 'Imaging Type')}<select name="modality">{getModalityEntries(locale).filter(([id])=>id==='PANORAMIC' || id==='PERIAPICAL').map(([id,label])=><option key={id} value={id}>{label}</option>)}</select></label>
          <label>{bi('已有检查文件', 'Radiograph File')}<input name="file" type="file" accept="image/jpeg,image/png" required/></label>
          <div className="op-buttons"><button disabled={action.busy}>{bi('提交给接诊医生', 'Submit to Dentist')}</button><a href="/clinic/imaging">{bi('查看已提交资料', 'View Uploaded Files')}</a></div>
        </form>
      </details>}
      <EventList visit={visit} patientView action={action}/>
    </section>)}
    {!visits.data && !visits.error && <p role="status">{bi('正在读取就诊进度', 'Loading visit progress…')}</p>}
  </div>
}

export function PatientProgressLink() {
  const { locale, bi } = useI18n()
  const visits = useLoad<Visit[]>('clinic/encounters', 12000)
  const current = visits.data?.find(row => !['CLOSED','CANCELLED'].includes(row.status))
  return <a className="op-progress-link" href="/clinic/encounters"><CalendarCheck2 aria-hidden="true" size={22}/><span><strong>{bi('本次就诊', 'Current Visit')}</strong><small>{current ? getStateLabel(current.status, locale) : bi('查看门诊与影像检查进度', 'Track clinic visits & imaging progress')}</small></span><span aria-hidden="true">→</span></a>
}

interface ImagingPreset {
  id: string
  label: string
  modality: string
  region: string
  priority: string
  question: string
}

const IMAGING_ORDER_PRESETS_ZH: readonly ImagingPreset[] = [
  {
    id: 'implant_panoramic',
    label: '缺牙种植评估 · 全景片',
    modality: 'PANORAMIC',
    region: '全口上下颌（重点 36 缺牙区）',
    priority: 'NORMAL',
    question: '评估36缺牙区牙槽嵴骨高度、骨密度及下牙槽神经管解剖位置，排查余留牙牙周与根尖周病变。',
  },
  {
    id: 'caries_periapical',
    label: '龋坏/敏感排查 · 根尖片',
    modality: 'PERIAPICAL',
    region: '左下 36 根尖区',
    priority: 'NORMAL',
    question: '明确患牙邻面及合面龋坏深度与髓腔距离，评估根尖周有无低密度阴影，辅助制定树脂充填或根管治疗方案。',
  },
  {
    id: 'wisdom_panoramic',
    label: '阻生智齿术前 · 全景片',
    modality: 'PANORAMIC',
    region: '下颌 38 / 48 阻生智齿区',
    priority: 'URGENT',
    question: '明确下颌阻生智齿阻生角度、牙根形态及与下牙槽神经管的解剖毗邻关系，排除含牙囊肿及邻牙远中吸收，评估微创拔除风险。',
  },
]

const IMAGING_ORDER_PRESETS_EN: readonly ImagingPreset[] = [
  {
    id: 'implant_panoramic',
    label: 'Implant Eval · Panoramic',
    modality: 'PANORAMIC',
    region: 'Full Mouth (Focus on Edentulous #36)',
    priority: 'NORMAL',
    question: 'Evaluate alveolar ridge height, bone density, and inferior alveolar nerve canal proximity at #36; screen remaining dentition for periodontal or periapical pathology.',
  },
  {
    id: 'caries_periapical',
    label: 'Caries / Sensitivity · Periapical',
    modality: 'PERIAPICAL',
    region: 'Lower-Left #36 Periapical Region',
    priority: 'NORMAL',
    question: 'Assess proximal/occlusal caries depth relative to pulp chamber and check for periapical radiolucency to guide resin restoration vs. endodontic therapy.',
  },
  {
    id: 'wisdom_panoramic',
    label: 'Impacted Wisdom · Panoramic',
    modality: 'PANORAMIC',
    region: 'Mandibular #38 / #48 Impacted Region',
    priority: 'URGENT',
    question: 'Determine impaction angle, root morphology, and proximity to inferior alveolar canal; rule out dentigerous cyst or adjacent distal resorption prior to minimally invasive extraction.',
  },
]

function getImagingOrderPresets(locale: Locale): readonly ImagingPreset[] {
  return locale === 'en' ? IMAGING_ORDER_PRESETS_EN : IMAGING_ORDER_PRESETS_ZH
}

interface AutoImagingResponse {
  order_id: string
  task_id: string
  status: string
  xray_asset?: {
    asset_id: string
    modality: string
    region: string
    description: string
    file_url: string
  }
  auto_cleaned_3d?: {
    ok: boolean
    error?: string | null
    snapshot?: {
      snapshot_id: string
      annotated_teeth_count: number
    }
    cleaning_report?: {
      summary: string
      latency_ms?: number
      reconstructed_teeth?: { fdi: string; condition: string; note?: string }[]
    }
  }
}

function conditionTagLabel(condition: string, locale: Locale): string {
  if (locale === 'en') {
    const map: Record<string, string> = {
      MISSING: 'Missing',
      IMPACTED: 'Impacted',
      CARIES: 'Caries',
      IMPLANT: 'Implant',
      ROOT_CANAL: 'Root Canal',
      FILLING: 'Filling',
      CROWN: 'Crown',
      PERIO: 'Periodontal',
    }
    return map[condition] || 'Marked'
  }
  const mapZh: Record<string, string> = {
    MISSING: '缺牙标记',
    IMPACTED: '阻生智齿',
    CARIES: '龋坏',
    IMPLANT: '种植体',
    ROOT_CANAL: '根管',
    FILLING: '充填',
    CROWN: '修复冠',
    PERIO: '牙周标记',
  }
  return mapZh[condition] || '档案标记'
}

export function DoctorEncounter({ visit, refresh, tab, setTab }: { visit: Visit; refresh: () => void; tab:string; setTab:(value:string)=>void }) {
  const { locale, isEn, bi } = useI18n()
  const ready = ['ACTIVE','CLOSED'].includes(visit.status)
  const base = `doctor/encounters/${visit.encounter_id}`
  const details = useLoad<Visit>(ready ? base : '', 6000)
  const briefResp = useLoad<ClinicalBrief>(ready ? base + '/clinical-brief' : '')
  const twinResp = useLoad<{dental_twin: DentalTwinData}>(ready ? base + '/dental-twin' : '', 6000)
  const action = useChange(() => { details.refresh(); briefResp.refresh(); twinResp.refresh(); refresh() })
  const orderKey = useRef(crypto.randomUUID())
  const [twinNotice, setTwinNotice] = useState('')
  const [imagingResult, setImagingResult] = useState<AutoImagingResponse | null>(null)
  const [previewXray, setPreviewXray] = useState<OrderImage | null>(null)
  const [cancel, setCancel] = useState('')
  const [orderModality, setOrderModality] = useState('PANORAMIC')
  const [orderRegion, setOrderRegion] = useState('')
  const [orderPriority, setOrderPriority] = useState('NORMAL')
  const [orderQuestion, setOrderQuestion] = useState('')
  const data = details.data?.encounter_id === visit.encounter_id ? details.data : undefined
  const brief =
    briefResp.data && (!briefResp.data.encounter_id || briefResp.data.encounter_id === visit.encounter_id)
      ? briefResp.data
      : undefined
  const orderSeqRef = useRef(0)

  const locText = (raw?: string | null) => (raw ? (isEn ? localizeClinicalText(raw, 'en') : raw) : '')

  // 切换就诊患者时重置检查单局部状态并递增请求序号，防止上一患者迟到响应串改当前表单；同患者轮询绝不重置草稿
  useEffect(() => {
    orderSeqRef.current += 1
    orderKey.current = crypto.randomUUID()
    setImagingResult(null)
    setPreviewXray(null)
    setTwinNotice('')
    setCancel('')
    setOrderModality('PANORAMIC')
    setOrderRegion('')
    setOrderPriority('NORMAL')
    setOrderQuestion('')
  }, [visit.encounter_id])

  function applyPatientSmartOrder() {
    if (!brief) return
    setOrderModality(brief.suggested_order.modality)
    setOrderRegion(locText(brief.suggested_order.region))
    setOrderPriority(brief.suggested_order.priority)
    setOrderQuestion(locText(brief.suggested_order.clinical_question))
  }

  function applyOrderPreset(preset: ImagingPreset) {
    setOrderModality(preset.modality)
    setOrderRegion(preset.region)
    setOrderPriority(preset.priority)
    setOrderQuestion(preset.question)
  }

  const orderImages = data?.order_images ?? []
  const imageByOrder = new Map<string, OrderImage>()
  for (const img of orderImages) {
    if (img.order_id && !imageByOrder.has(img.order_id)) {
      imageByOrder.set(img.order_id, img)
    }
  }
  const imagingPresets = getImagingOrderPresets(locale)

  return <section className="outpatient-panel dw-visit">
    {tab==='病历' && <div className="dw-intake">
      <div className="dw-intake-main">
        <span className="dw-intake-status">{getStateLabel(visit.status, locale)}</span>
        <p className="dw-intake-text">{visit.intake ? locText(visit.intake) : bi('门诊接诊记录', 'Outpatient Encounter Record')}</p>
      </div>
      {ready && <div className="dw-intake-shortcuts" aria-label={bi('诊疗快捷入口', 'Clinical Shortcuts')}>
        <button type="button" className="dw-shortcut-btn" onClick={() => setTab('检查')}>{bi('影像检查', 'Imaging')}</button>
        <button type="button" className="dw-shortcut-btn" onClick={() => setTab('3D 牙位')}>{bi('3D 牙位', '3D Chart')}</button>
        <button type="button" className="dw-shortcut-btn" onClick={() => setTab('治疗方案')}>{bi('治疗方案', 'Plan')}</button>
        <button type="button" className="dw-shortcut-btn" onClick={() => setTab('收费')}>{bi('费用结算', 'Billing')}</button>
      </div>}
    </div>}<Feedback value={action.error || details.error}/>
    {!ready ? <div className="op-form">
      <p className="text-[13px] text-slate-600 m-0">{bi('该患者已同步进入接诊队列，点击下方按钮即可直接开始门诊接诊并调取患者档案与 3D 牙位。', 'This patient is in your queue. Click below to start the encounter and load their clinical profile & 3D dental chart.')}</p>
      <button className="primary" disabled={action.busy}
        onClick={()=>void action.post(base+'/start',{identity_confirmed:true})}>{bi('开始接诊', 'Start Encounter')}</button>
    </div> : <>
      {/* 3D 牙位页签 */}
      {tab === '3D 牙位' && <div className="op-detail space-y-3">
        <div className="op-section-title">
          <h3 className="inline-flex items-center gap-1.5 m-0"><Sparkles aria-hidden="true" size={18}/> {bi('三维牙位图 · 档案标记对照', '3D Dental Chart · Record Comparison')}</h3>
          <button type="button" onClick={() => twinResp.refresh()}>{bi('刷新中台 3D 档案', 'Refresh 3D Chart')}</button>
        </div>

        {/* 若本次就诊已有影像 AI Agent 生成的二维 X 光片，展示一键对照条 */}
        {orderImages.length > 0 && (
          <div className="rounded-xl border border-slate-200 bg-slate-50/90 px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-2.5 min-w-0 max-w-full overflow-hidden">
            <div className="flex items-center gap-2.5 min-w-0 flex-1">
              <img
                src={imageUrl(orderImages[0])}
                alt={bi('关联二维图像缩略图', 'Linked 2D radiograph thumbnail')}
                className="h-11 w-20 rounded-lg object-cover border border-slate-700 bg-slate-950 shrink-0 cursor-pointer"
                onClick={() => setPreviewXray(orderImages[0])}
              />
              <div className="min-w-0 flex-1 text-[12px]">
                <div className="font-bold text-slate-800 flex items-center gap-1.5">
                  <Bot size={14} className="text-teal-600 shrink-0" />
                  <span>{bi('关联检查', 'Linked Study')} · {getModalityLabel(orderImages[0].modality, locale) || bi('X 光片', 'X-Ray')}</span>
                </div>
                <p className="m-0 text-slate-500 break-words line-clamp-2">{descriptionOf(orderImages[0], locale)}</p>
              </div>
            </div>
            <button
              type="button"
              onClick={() => setPreviewXray(orderImages[0])}
              className="dental-3d-btn inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-[12px] font-semibold text-slate-700 !min-h-0 hover:border-teal-500 hover:text-teal-700 cursor-pointer shrink-0"
            >
              <Maximize2 size={13} />
              <span>{bi('查看二维图像', 'View 2D X-Ray')}</span>
            </button>
          </div>
        )}

        {twinNotice && <p className="work-feedback" role="status">{locText(twinNotice)}</p>}
        {twinResp.data?.dental_twin ? (
          <DentalTwinStudio
            mode="doctor_review"
            theme="light"
            layout="stacked"
            twinData={twinResp.data.dental_twin}
            submitting={action.busy}
            onGoToImagingOrder={() => setTab('检查')}
            onReleaseToPatient={async (payload) => {
              setTwinNotice('')
              await action.run(async () => {
                await api(base + '/dental-twin/release', 'POST', {
                  snapshot_id: payload.snapshot_id,
                  scan_modality: payload.scan_modality,
                  teeth_state: payload.teeth_state,
                  doctor_review_note: payload.doctor_review_note,
                  patient_friendly_summary: payload.patient_friendly_summary,
                })
                setTwinNotice(
                  bi(
                    '已核验并成功发送 3D 32 颗口腔牙位图给患者！患者现可在「我的就诊档案」页旋转查看。',
                    'Verified and released the 3D 32-tooth chart to the patient! They can now inspect it interactively in My Records.',
                  ),
                )
              })
            }}
          />
        ) : (
          <p role="status">{twinResp.error ? locText(twinResp.error) : bi('正在从数据中台调取患者 3D 牙位数字孪生…', 'Loading 3D dental twin from Data Hub…')}</p>
        )}
      </div>}

      {/* 检查页签 */}
      {tab === '检查' && <div className="op-detail space-y-4">
        <div className="op-section-title">
          <h3 className="inline-flex items-center gap-1.5 m-0"><ScanLine aria-hidden="true" size={18}/> {bi('影像检查与二维牙位图', 'Imaging Orders & 2D Radiographs')}</h3>
          <span className="inline-flex items-center gap-1 rounded-full border border-teal-200 bg-teal-50 px-2.5 py-0.5 text-[11px] font-semibold text-teal-800">
            <Bot size={12} /> {bi('影像 AI Agent', 'Imaging AI Agent')}
          </span>
        </div>

        {/* 刚完成出片与中台自动清洗的成果横幅 */}
        {imagingResult?.xray_asset && (
          <div
            className={`rounded-2xl border p-4 space-y-3 ${
              imagingResult.auto_cleaned_3d?.ok
                ? 'border-teal-300 bg-gradient-to-br from-teal-50/90 via-white to-emerald-50/60'
                : 'border-amber-300 bg-amber-50/80'
            }`}
          >
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div className="flex items-start gap-2.5">
                <CheckCircle2
                  className={`h-5 w-5 shrink-0 mt-0.5 ${
                    imagingResult.auto_cleaned_3d?.ok ? 'text-teal-600' : 'text-amber-600'
                  }`}
                />
                <div className="space-y-1">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="inline-flex items-center rounded-md border border-emerald-300 bg-emerald-50 px-2 py-0.5 text-[11px] font-bold text-emerald-800">
                      {bi('已出片', 'X-Ray Ready')}
                    </span>
                    <span
                      className={`inline-flex items-center rounded-md border px-2 py-0.5 text-[11px] font-bold ${
                        imagingResult.auto_cleaned_3d?.ok
                          ? 'border-teal-300 bg-teal-50 text-teal-800'
                          : 'border-amber-300 bg-amber-100 text-amber-900'
                      }`}
                    >
                      {imagingResult.auto_cleaned_3d?.ok ? bi('中台同步已完成', 'Data Hub Synced') : bi('中台同步待完成', 'Data Hub Sync Pending')}
                    </span>
                  </div>
                  <h4 className="m-0 text-[14px] font-bold text-slate-900">
                    {imagingResult.auto_cleaned_3d?.ok
                      ? bi('二维口腔影像已生成 · 中台已同步 3D 牙位快照', '2D Dental X-Ray Generated · 3D Snapshot Synced to Data Hub')
                      : bi(
                          `二维口腔影像已出片 · 中台同步待完成（${imagingResult.auto_cleaned_3d?.error || '请稍后重试'}）`,
                          `2D X-Ray Ready · Data Hub Sync Pending (${locText(imagingResult.auto_cleaned_3d?.error) || 'Please retry shortly'})`,
                        )}
                  </h4>
                  <p className="m-0 text-[12.5px] text-slate-600 leading-relaxed">
                    {locText(imagingResult.auto_cleaned_3d?.cleaning_report?.summary || imagingResult.xray_asset.description)}
                  </p>
                </div>
              </div>
              {imagingResult.auto_cleaned_3d?.ok && (
                <button
                  type="button"
                  onClick={() => { twinResp.refresh(); setTab('3D 牙位') }}
                  className="dental-3d-btn inline-flex items-center gap-1.5 rounded-xl bg-[#0D9488] px-3.5 py-2 text-[12.5px] font-bold text-white !min-h-0 hover:bg-[#0F766E] transition-colors cursor-pointer shrink-0"
                >
                  <Sparkles size={14} />
                  <span>{bi('立即查看 3D 32 牙位图', 'Open 3D 32-Tooth Chart')}</span>
                  <ArrowRight size={14} />
                </button>
              )}
            </div>
            {imagingResult.auto_cleaned_3d?.cleaning_report?.reconstructed_teeth &&
              imagingResult.auto_cleaned_3d.cleaning_report.reconstructed_teeth.length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5 pt-1">
                <span className="text-[11.5px] font-semibold text-slate-500">{bi('已同步档案标记', 'Synced Tooth Markers')}</span>
                {imagingResult.auto_cleaned_3d.cleaning_report.reconstructed_teeth.map((t) => (
                  <span
                    key={t.fdi}
                    className="inline-flex items-center rounded-md border border-teal-200 bg-white px-2 py-0.5 text-[11.5px] font-semibold text-teal-800"
                  >
                    #{t.fdi} · {conditionTagLabel(t.condition, locale)}
                  </span>
                ))}
              </div>
            )}
          </div>
        )}

        {/* 患者补充的外院影像 */}
        {data?.external_images?.map(image=><div className="op-order op-form" key={image.asset_id}>
          <strong>{bi('患者补充的外院影像', 'Patient-Uploaded External Image')} · {getStateLabel(image.status, locale)}</strong><a href={`/api/imaging/items/${image.asset_id}/file`} target="_blank" rel="noreferrer">{bi('查看资料', 'Open File')}</a>
          <small>{image.asset_id}</small>
          {visit.status==='ACTIVE' && image.status==='PENDING_REVIEW' && <form className="op-form" onSubmit={event=>{const values=form(event);
            void action.post(`imaging/items/${image.asset_id}/review`,{note:bi('接诊医生核对外院资料', 'Attending dentist verified external image'),description:values.get('description')})
          }}><label>{bi('医生核对说明', 'Dentist Verification Note')}<textarea name="description" maxLength={1200} required/></label><button disabled={action.busy}>{bi('确认可引用', 'Approve for Reference')}</button></form>}
        </div>)}

        {/* 已签发的检查单 + 二维数字 X 光片预览 */}
        {data?.orders && data.orders.length > 0 && (
          <div className="space-y-3">
            {data.orders.map(order => {
              const xray = imageByOrder.get(order.order_id)
              return (
                <div key={order.order_id} className="rounded-2xl border border-slate-200 bg-white p-4 space-y-3 shadow-[0_1px_2px_rgba(15,37,55,0.03)]">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <strong className="text-[14px] text-slate-900">{getModalityLabel(order.modality, locale)} · {locText(order.region)}</strong>
                      {order.clinical_question && (
                        <p className="m-0 mt-1 text-[12.5px] text-slate-600 leading-relaxed">{locText(order.clinical_question)}</p>
                      )}
                    </div>
                    <div className="flex items-center gap-2 shrink-0">
                      <span className="op-state">{getStateLabel(order.status==='ISSUED'?order.task_status:order.status, locale)}</span>
                      {visit.status==='ACTIVE' && order.status==='ISSUED' && <button type="button" onClick={()=>setCancel(order.order_id)}>{bi('取消检查', 'Cancel Order')}</button>}
                    </div>
                  </div>

                  {xray && (
                    <figure className="projection-card">
                      <div className="projection-bar">
                        <strong>{xray.simulated ? bi('二维口腔影像图', '2D Dental Radiograph') : bi('检查影像', 'Diagnostic Image')}</strong>
                        <button type="button" onClick={() => setPreviewXray(xray)}>
                          <Maximize2 size={16}/>{bi('全屏查看', 'Fullscreen')}
                        </button>
                      </div>
                      <button type="button" className="projection-thumb" onClick={() => setPreviewXray(xray)}
                        aria-label={bi('放大查看检查图像', 'Expand radiograph view')}>
                        <img src={imageUrl(xray)} alt={getModalityLabel(order.modality, locale)}/>
                      </button>
                      <figcaption>
                        <span>{descriptionOf(xray, locale)}</span>
                        {xray.status==='RELEASED' ? <strong>{bi('已发送给患者', 'Released to Patient')}</strong> :
                          xray.simulated && xray.status==='REVIEWED' && (xray.width===2560 || xray.width===1200) &&
                          <button type="button" disabled={action.busy} onClick={()=>void action.post('imaging/items/'+xray.asset_id+'/release-simulation')}>{bi('确认并发送影像', 'Confirm & Release Image')}</button>}
                        <button type="button" onClick={() => { twinResp.refresh(); setTab('3D 牙位') }}>
                          {bi('对照 3D 牙位图', 'Compare 3D Chart')}<ArrowRight size={15}/>
                        </button>
                      </figcaption>
                    </figure>
                  )}

                  {cancel===order.order_id && <form className="op-form" onSubmit={event=>{const values=form(event);void action.run(async()=>{
                    await api(`${base}/imaging-orders/${order.order_id}/cancel`,'POST',{reason:values.get('reason')});setCancel('')
                  })}}><label>{bi('取消原因', 'Cancellation Reason')}<input name="reason" required maxLength={300}/></label><button disabled={action.busy}>{bi('确认取消', 'Confirm Cancel')}</button></form>}
                </div>
              )
            })}
          </div>
        )}

        {/* 开具新影像检查申请单 */}
        {visit.status==='ACTIVE' && <div className="space-y-3">
          <div className="rounded-xl border border-teal-200/80 bg-[#f4fbf9] p-3.5 space-y-2.5">
            {brief && (
              <div className="rounded-xl border border-teal-300/80 bg-white p-3 space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5 text-[13px] font-bold text-slate-900">
                    <Sparkles size={15} className="text-teal-600" aria-hidden="true" />
                    <span>
                      {bi(
                        `根据「${brief.patient_name}」真实主诉与病历定制检查要求`,
                        `Tailored Imaging Order from ${localizePersonName(brief.patient_name, 'en')}'s Profile`,
                      )}
                    </span>
                  </div>
                  <button
                    type="button"
                    onClick={applyPatientSmartOrder}
                    className="dental-3d-btn inline-flex items-center gap-1.5 rounded-lg bg-[#0D9488] px-3 py-1.5 text-[12px] font-bold text-white !min-h-0 hover:bg-[#0F766E] transition-colors cursor-pointer"
                  >
                    <Sparkles size={13} aria-hidden="true" />
                    <span>{bi('按当前患者描述一键生成详细 X 光检查单', 'Auto-Fill Detailed X-Ray Order')}</span>
                  </button>
                </div>
                <p className="text-[12px] text-slate-600 m-0 leading-relaxed break-words">{locText(brief.complaints_summary)}</p>
                {brief.detected_findings.length > 0 ? (
                  <div className="flex flex-wrap gap-1.5">
                    {brief.detected_findings.map((f) => {
                      const confirmed =
                        f.source_badge === '已确认' ||
                        f.source === 'HUB_CONFIRMED' ||
                        f.source === 'DOCTOR_NOTE' ||
                        f.source === 'TOOTH_CHART'
                      const badge = confirmed ? bi('已确认', 'Verified') : bi('患者自述', 'Patient Reported')
                      const badgeStyle = confirmed
                        ? 'border-teal-300 bg-teal-50 text-teal-900'
                        : 'border-amber-300 bg-amber-50 text-amber-900'
                      return (
                        <span
                          key={f.fdi}
                          className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[11px] font-semibold ${badgeStyle}`}
                        >
                          <span>#{f.fdi} {locText(f.condition_label)}</span>
                          <span className="opacity-80">· {badge}</span>
                        </span>
                      )
                    })}
                  </div>
                ) : (
                  <p className="m-0 text-[12px] font-medium text-slate-500">
                    {brief.no_tooth_notice ? locText(brief.no_tooth_notice) : bi('暂未识别到明确牙位', 'No specific tooth number detected')}
                    {bi('（请医生结合口内检查手填关注牙位）', ' (please specify target teeth after exam)')}
                  </p>
                )}
                {brief.plan_items && brief.plan_items.length > 0 && (
                  <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
                    <span className="text-[11px] font-semibold text-indigo-700">{bi('治疗计划（非现症）：', 'Planned Procedures (Not Current Finding): ')}</span>
                    {brief.plan_items.map((p, idx) => (
                      <span
                        key={`${p.fdi}-${idx}`}
                        className="inline-flex items-center gap-1 rounded-md border border-indigo-200 bg-indigo-50 px-2 py-0.5 text-[11px] font-semibold text-indigo-800"
                      >
                        #{p.fdi} {locText(p.note || p.condition_label)} · {bi('治疗计划', 'Planned')}
                      </span>
                    ))}
                  </div>
                )}
              </div>
            )}
            <div className="flex items-center gap-1.5 text-[12px] font-semibold text-teal-900">
              <Wand2 size={14} className="text-teal-600" aria-hidden="true" />
              <span>{bi('通用检查单快捷模板（可选备用）', 'Quick Imaging Order Templates (Optional)')}</span>
            </div>
            <div className="flex flex-wrap gap-2">
              {imagingPresets.map((preset) => (
                <button
                  key={preset.id}
                  type="button"
                  onClick={() => applyOrderPreset(preset)}
                  className="dental-3d-btn rounded-lg border border-teal-300/80 bg-white px-2.5 py-1.5 text-[12px] font-semibold text-teal-800 !min-h-0 hover:bg-teal-600 hover:text-white transition-colors cursor-pointer"
                >
                  {preset.label}
                </button>
              ))}
            </div>
          </div>

          <form className="op-form" onSubmit={event=>{event.preventDefault();const reqEncounterId=visit.encounter_id;const reqSeq=++orderSeqRef.current;void action.run(async()=>{
            const res = await api<AutoImagingResponse>(base+'/imaging-orders','POST',{
              modality:orderModality,
              region:orderRegion,
              clinical_question:orderQuestion,
              priority:orderPriority,
              idempotency_key:orderKey.current,
              auto_imaging_agent:true,
            })
            if (reqSeq !== orderSeqRef.current || reqEncounterId !== visit.encounter_id) return
            setImagingResult(res)
            orderKey.current=crypto.randomUUID()
            setOrderRegion('')
            setOrderQuestion('')
          })}}><div className="op-fields"><label>{bi('检查项目', 'Modality')}<select name="modality" value={orderModality} onChange={e=>setOrderModality(e.target.value)}>{getModalityEntries(locale).filter(([id])=>id==='PANORAMIC' || id==='PERIAPICAL').map(([id,label])=><option key={id} value={id}>{label}</option>)}</select></label>
            <label>{orderModality==='PERIAPICAL' ? bi('目标牙位（单颗，如 36）', 'Target Tooth (single, e.g., 36)') : bi('牙位或部位', 'Region / Teeth')}<input required name="region" maxLength={80} value={orderRegion} onChange={e=>setOrderRegion(e.target.value)} placeholder={orderModality==='PERIAPICAL' ? '36' : bi('全口上下颌，重点 36、48', 'Full mouth, focus on #36, #48')}/></label><label>{bi('优先级', 'Priority')}<select name="priority" value={orderPriority} onChange={e=>setOrderPriority(e.target.value)}><option value="NORMAL">{bi('常规', 'Routine')}</option><option value="URGENT">{bi('优先', 'Urgent')}</option></select></label></div>
            <label>{bi('详细检查要求与临床目的', 'Clinical Question & Order Details')}<textarea required name="question" maxLength={500} rows={3} value={orderQuestion} onChange={e=>setOrderQuestion(e.target.value)} placeholder={bi('请填写临床检查目的与关注牙位，供影像分析与 3D 牙位建档参考。', 'Specify clinical objective and target teeth for imaging analysis and 3D dental charting.')}/></label>
            <button className="primary" disabled={action.busy}>
              <ClipboardPlus size={17} aria-hidden="true"/>
              {action.busy ? bi('正在生成口腔影像并同步中台…', 'Generating X-ray & syncing Data Hub…') : bi('签发检查单并生成影像', 'Issue Order & Generate X-Ray')}
            </button>
          </form>
        </div>}
      </div>}

      {data && <>
        <div hidden={!['病历','治疗方案','随访与协作'].includes(tab)}>
          <CareActions visit={data} tab={tab} base={base} action={action} brief={brief}/>
        </div>
        {tab==='收费' && data.statement && <BillPanel bill={data.statement} refresh={details.refresh}/>}
        {tab!=='咨询' && <details className="dw-events"><summary>{bi('本次就诊记录', 'Encounter Timeline')} · {data.events?.length || 0}</summary>
          <EventList visit={data} action={action}/></details>}
      </>}
      {visit.status === 'ACTIVE' && (tab==='病历'||tab==='收费') &&
        <button className="dw-outline dw-finish" disabled={action.busy} onClick={()=>void action.post(base+'/close')}>{bi('结束门诊', 'Close Encounter')}</button>}
    </>}

    {previewXray && <ProjectionViewer image={previewXray} onClose={()=>setPreviewXray(null)}/>}
  </section>
}

export function orderText(order: Order, locale: Locale = getLocale()) {
  const region = locale === 'en' ? localizeClinicalText(order.region, 'en') : order.region
  return `${getModalityLabel(order.modality, locale)} · ${region}`
}

function BillPanel({bill,refresh}:{bill:Statement;refresh:()=>void}){
  const { locale, isEn, bi } = useI18n()
  const locText = (raw: string) => (isEn ? localizeClinicalText(raw, 'en') : raw)
  return <section className="dw-bill">
    <div className="dw-heading"><h3>{bi('本次门诊费用', 'Encounter Billing')}</h3><button className="dw-outline" onClick={refresh}>{bi('刷新账单', 'Refresh Bill')}</button></div>
    <div className="dw-totals">
      <span>{bi('应收', 'Total')}<strong>{currency(bill.paid+bill.due)}</strong></span>
      <span>{bi('已收', 'Paid')}<strong>{currency(bill.paid)}</strong></span>
      <span>{bi('待付', 'Due')}<strong>{currency(bill.due)}</strong></span>
    </div>
    {!bill.lines.length && <p>{bi('暂无应收项目。完成治疗或确认发药后，费用会显示在这里。', 'No billable items yet. Charges appear here once procedures are completed or supplies dispensed.')}</p>}
    {bill.lines.map(line=><div key={line.id} className="dw-line">
      <div><strong>{locText(line.name.replace(/[（(]演示[）)]/g,'').trim())}</strong><small>{line.sku ? bi(`已发放 ${line.quantity}${line.unit}`, `Dispensed ${line.quantity} ${localizeUnit(line.unit, locale)}`) : `${locText(line.region)} · ${bi('已执行', 'Completed')}`}</small></div>
      <div><strong>{currency(line.fee_cents-line.rebate)}</strong><small>{line.due ? `${bi('待付', 'Due')} ${currency(line.due)}` : bi('已结清', 'Settled')}</small></div>
    </div>)}
    {bill.due>0 && <p>{bi('等待患者在「账单」中完成支付，到账后自动更新。', 'Awaiting patient payment in Bills; updates automatically once settled.')}</p>}
    {bill.receipts.length>0 && <h3>{bi('分项收款记录', 'Payment Receipts')}</h3>}
    {bill.receipts.map(r=><div className="dw-line" key={r.no}>
      <div>{r.kind==='PAYMENT' ? bi('收款', 'Payment') : bi('退款', 'Refund')} · <WorkTime value={r.at}/><small title={r.no}>{bi('收据尾号', 'Receipt #')} {r.no.slice(-8)}</small></div>
      <strong>{currency(r.amount)}</strong></div>)}
  </section>
}

export function isLegacy(image: OrderImage) {
  return image.simulated && image.width === 1280 && ['PERIAPICAL', 'PANORAMIC'].includes(image.modality)
}

export function imageUrl(image: OrderImage, archived = false) {
  return '/api/imaging/items/' + image.asset_id + '/file' + (!archived && isLegacy(image) ? '?projection=true' : '')
}

export function descriptionOf(image: OrderImage, locale: Locale = getLocale()) {
  if (!isLegacy(image)) {
    const cleaned = (image.description || '').replace(/模拟示意图/g, '口腔影像图').replace(/模拟示意/g, '口腔影像')
    return locale === 'en' ? localizeClinicalText(cleaned, 'en') : cleaned
  }
  return locale === 'en'
    ? 'Clear projection reconstructed from archived tooth markers; original imaging file preserved intact.'
    : '已依据存档牙位标记重建清晰投影，原始影像文件完整保留。'
}

export function ProjectionViewer({ image, onClose }: { image: OrderImage; onClose: () => void }) {
  const { locale, bi } = useI18n()
  const modal = useRef<HTMLDialogElement>(null)
  const plane = useRef<HTMLDivElement>(null)
  const drag = useRef<{x: number; y: number} | null>(null)
  const [zoom, setZoom] = useState(1)
  const [archived, setArchived] = useState(false)
  const previous = useRef(1)
  useEffect(() => {
    const dialog = modal.current!
    dialog.showModal()
    return () => dialog.close()
  }, [])
  useLayoutEffect(() => {
    const el = plane.current!
    const ratio = zoom / previous.current
    el.scrollLeft = (el.scrollLeft + el.clientWidth / 2) * ratio - el.clientWidth / 2
    el.scrollTop = (el.scrollTop + el.clientHeight / 2) * ratio - el.clientHeight / 2
    previous.current = zoom
  }, [zoom])
  return <dialog className="projection-viewer" ref={modal} aria-label={bi('二维影像查看器', '2D Radiograph Viewer')} onCancel={onClose}>
    <header className="projection-bar">
      <strong>{getModalityLabel(image.modality, locale)}</strong>
      {isLegacy(image) && <button type="button" onClick={() => { setArchived(!archived); setZoom(1) }}>
        {archived ? bi('查看新版', 'View Enhanced') : bi('查看旧版', 'View Archived')}
      </button>}
      <button type="button" onClick={onClose} aria-label={bi('关闭查看器', 'Close viewer')}><X size={20}/></button>
    </header>
    <div ref={plane} className="projection-plane" style={{cursor: zoom > 1 ? 'grab' : 'default'}}
      onPointerDown={e=>{
        if (e.pointerType !== 'mouse' || zoom === 1) return
        const el = e.currentTarget
        el.setPointerCapture(e.pointerId)
        drag.current = {x: e.clientX + el.scrollLeft, y: e.clientY + el.scrollTop}
      }}
      onPointerMove={e=>{
        if (!drag.current || !e.currentTarget.hasPointerCapture(e.pointerId)) return
        e.currentTarget.scrollTo(drag.current.x - e.clientX, drag.current.y - e.clientY)
      }}
      onLostPointerCapture={()=>{drag.current=null}}>
      <img src={imageUrl(image, archived)} alt={descriptionOf(image, locale)} draggable={false}
        style={{width: zoom*100+'%', height: zoom*100+'%'}}/>
    </div>
    <footer className="projection-bar">
      <button type="button" aria-label={bi('缩小', 'Zoom out')} disabled={zoom<=1} onClick={()=>setZoom(zoom-.5)}><Minus size={17}/></button>
      <output aria-live="polite">{zoom*100}%</output>
      <button type="button" aria-label={bi('放大', 'Zoom in')} disabled={zoom>=4} onClick={()=>setZoom(zoom+.5)}><Plus size={17}/></button>
      <button type="button" onClick={()=>setZoom(1)}>{bi('适合窗口', 'Fit to Window')}</button>
    </footer>
  </dialog>
}
