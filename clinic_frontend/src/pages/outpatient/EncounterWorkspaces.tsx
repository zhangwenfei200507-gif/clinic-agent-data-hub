import { useRef, useState } from 'react'
import { ArrowRight, Bot, CalendarCheck2, CheckCircle2, ClipboardPlus, Maximize2, ScanLine, Sparkles, Wand2 } from 'lucide-react'
import { WorkTime } from '../../components/StaffHeader'
import { DentalTwinStudio } from '@dental/DentalTwinStudio'
import type { DentalTwinData } from '@dental/types'
import type { Account } from '../../lib/api'
import { api } from '../../lib/api'
import { CareActions, EventList, PlanConsent } from './careViews'
import { Feedback, form, modalities, currency, type Statement, postImage, stateLabel, useChange, useLoad, type ClinicalBrief, type Order, type OrderImage, type Visit } from './workflow'

export function PatientEncounterPage({ account }: { account: Account }) {
  const visits = useLoad<Visit[]>('clinic/encounters', 6000)
  const action = useChange(visits.refresh)
  const current = visits.data?.find(item => !['CANCELLED','CLOSED'].includes(item.status))
  const displayName = account.display_name || account.profiles[0]?.patient_name || ''
  return <div className="pass-clinic">
    <section className="outpatient-intro"><span className="op-icon"><CalendarCheck2 aria-hidden="true"/></span><div><h1>{displayName ? `${displayName} · 本次就诊` : '本次就诊'}</h1><p>实时查看您的门诊接诊、AI 影像检查、治疗方案与复诊安排。</p></div></section>
    <Feedback value={action.error || visits.error}/>
    {visits.data && !current && <section className="surface outpatient-panel space-y-3">
      <h2 className="!m-0">暂无进行中的门诊就诊</h2>
      <p className="!m-0 text-slate-600 text-[14px]">提交后即可进入主治医生的接诊队列。医生开单后，在这里核对项目和领取物品。</p>
      <div className="flex flex-wrap items-center gap-2 pt-1">
        {account.profiles.some(p=>p.relation_type==='SELF') && <form className="op-form w-full" onSubmit={event=>{
          const values=form(event)
          void action.post('clinic/bills/check-in',{request_id:crypto.randomUUID(),
            patient_uuid:account.profiles.find(p=>p.relation_type==='SELF')?.patient_uuid,intake:values.get('intake')})
        }}>
          <label>本次就诊需求<input name="intake" required maxLength={200} placeholder="请简述希望主治医生了解的情况"/></label>
          <button className="primary" disabled={action.busy}>提交给主治医生</button>
        </form>}
        <a className="button" href="/clinic/bills">查看我的账单</a>
        <a className="button" href="/clinic/chat">咨询 AI 智能客服</a>
        <a className="button" href="/clinic/records">查看我的 3D 口腔档案</a>
      </div>
    </section>}
    {visits.data?.map(visit => <section className="surface outpatient-panel" key={visit.encounter_id}>
      <div className="op-section-title"><h2>{current?.encounter_id === visit.encounter_id ? '正在办理' : '就诊记录'}</h2><span className="op-state">{stateLabel[visit.status]}</span></div>
      <p>{visit.intake} · <WorkTime value={visit.created_at}/></p>
      {!!visit.orders?.length && <div className="op-detail"><h3>检查安排</h3>{visit.orders.map(order => <div className="op-order" key={order.order_id}>
        <div><strong>{modalities[order.modality]} · {order.region}</strong><p>检查号 {order.order_id.slice(-8)}</p></div>
        <span className="op-state">{stateLabel[order.status === 'ISSUED' ? order.task_status : order.status]}</span>
        {order.status === 'ISSUED' && <p className="op-next">医生已开具检查单，等待生成图像。</p>}
        {order.published && <a href="/clinic/imaging">查看已发布影像</a>}
        {order.status==='COMPLETED' && !order.published && <p className="op-next">检查图像已生成，医生发送后，可在此处打开影像。</p>}
      </div>)}</div>}
      {visit.events?.some(row=>row.kind==='PROCEDURE_DONE') && <a className="button" href="/clinic/bills">查看账单与支付</a>}
      {visit.status === 'ACTIVE' && <PlanConsent visit={visit} action={action}/>}
      {['WAITING','ACTIVE'].includes(visit.status) && <details open={new URLSearchParams(location.search).has("upload") || undefined} className="op-detail"><summary>补充外院影像</summary>
        <form className="op-form" onSubmit={event=>{const values=form(event),element=event.currentTarget;const file=values.get('file');
          if(file instanceof File && file.size) void action.run(async()=>{
            await postImage(`/api/clinic/encounters/${visit.encounter_id}/external-images?modality=${values.get('modality')}`,file);element.reset()
          })}}><label>资料分类<select name="modality">{Object.entries(modalities).filter(([id])=>id==="PANORAMIC" || id==="PERIAPICAL").map(([id,label])=><option key={id} value={id}>{label}</option>)}</select></label>
          <label>已有检查文件<input name="file" type="file" accept="image/jpeg,image/png" required/></label>
          <div className="op-buttons"><button disabled={action.busy}>提交给接诊医生</button><a href="/clinic/imaging">查看已提交资料</a></div>
        </form>
      </details>}
      <EventList visit={visit} patientView action={action}/>
    </section>)}
    {!visits.data && !visits.error && <p role="status">正在读取就诊进度</p>}
  </div>
}

export function PatientProgressLink() {
  const visits = useLoad<Visit[]>('clinic/encounters', 12000)
  const current = visits.data?.find(row => !['CLOSED','CANCELLED'].includes(row.status))
  return <a className="op-progress-link" href="/clinic/encounters"><CalendarCheck2 aria-hidden="true" size={22}/><span><strong>本次就诊</strong><small>{current ? stateLabel[current.status] : '查看门诊与影像检查进度'}</small></span><span aria-hidden="true">→</span></a>
}

const IMAGING_ORDER_PRESETS = [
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
] as const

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

export function DoctorEncounter({ visit, refresh, tab, setTab }: { visit: Visit; refresh: () => void; tab:string; setTab:(value:string)=>void }) {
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
    setOrderRegion(brief.suggested_order.region)
    setOrderPriority(brief.suggested_order.priority)
    setOrderQuestion(brief.suggested_order.clinical_question)
  }

  function applyOrderPreset(preset: (typeof IMAGING_ORDER_PRESETS)[number]) {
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

  return <section className="outpatient-panel dw-visit">
    {tab==='病历' && <div className="dw-intake">
      <div className="dw-intake-main">
        <span className="dw-intake-status">{stateLabel[visit.status]}</span>
        <p className="dw-intake-text">{visit.intake || '门诊接诊记录'}</p>
      </div>
      {ready && <div className="dw-intake-shortcuts" aria-label="诊疗快捷入口">
        <button type="button" className="dw-shortcut-btn" onClick={() => setTab('检查')}>影像检查</button>
        <button type="button" className="dw-shortcut-btn" onClick={() => setTab('3D 牙位')}>3D 牙位</button>
        <button type="button" className="dw-shortcut-btn" onClick={() => setTab('治疗方案')}>治疗方案</button>
        <button type="button" className="dw-shortcut-btn" onClick={() => setTab('收费')}>费用结算</button>
      </div>}
    </div>}<Feedback value={action.error || details.error}/>
    {!ready ? <div className="op-form">
      <p className="text-[13px] text-slate-600 m-0">该患者已同步进入接诊队列，点击下方按钮即可直接开始门诊接诊并调取患者档案与 3D 牙位。</p>
      <button className="primary" disabled={action.busy}
        onClick={()=>void action.post(base+'/start',{identity_confirmed:true})}>开始接诊</button>
    </div> : <>
      {/* 3D 牙位页签 */}
      {tab === '3D 牙位' && <div className="op-detail space-y-3">
        <div className="op-section-title">
          <h3 className="inline-flex items-center gap-1.5 m-0"><Sparkles aria-hidden="true" size={18}/> 三维牙位图 · 档案标记对照</h3>
          <button type="button" onClick={() => twinResp.refresh()}>刷新中台 3D 档案</button>
        </div>

        {/* 若本次就诊已有影像 AI Agent 生成的二维 X 光片，展示一键对照条 */}
        {orderImages.length > 0 && (
          <div className="rounded-xl border border-slate-200 bg-slate-50/90 px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-2.5 min-w-0 max-w-full overflow-hidden">
            <div className="flex items-center gap-2.5 min-w-0 flex-1">
              <img
                src={imageUrl(orderImages[0])}
                alt="关联二维图像缩略图"
                className="h-11 w-20 rounded-lg object-cover border border-slate-700 bg-slate-950 shrink-0 cursor-pointer"
                onClick={() => setPreviewXray(orderImages[0])}
              />
              <div className="min-w-0 flex-1 text-[12px]">
                <div className="font-bold text-slate-800 flex items-center gap-1.5">
                  <Bot size={14} className="text-teal-600 shrink-0" />
                  <span>关联检查 · {modalities[orderImages[0].modality] || 'X 光片'}</span>
                </div>
                <p className="m-0 text-slate-500 break-words line-clamp-2">{descriptionOf(orderImages[0])}</p>
              </div>
            </div>
            <button
              type="button"
              onClick={() => setPreviewXray(orderImages[0])}
              className="dental-3d-btn inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-[12px] font-semibold text-slate-700 !min-h-0 hover:border-teal-500 hover:text-teal-700 cursor-pointer shrink-0"
            >
              <Maximize2 size={13} />
              <span>查看二维图像</span>
            </button>
          </div>
        )}

        {twinNotice && <p className="work-feedback" role="status">{twinNotice}</p>}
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
                setTwinNotice('已核验并成功发送 3D 32 颗口腔牙位图给患者！患者现可在「我的就诊档案」页旋转查看。')
              })
            }}
          />
        ) : (
          <p role="status">{twinResp.error || '正在从数据中台调取患者 3D 牙位数字孪生…'}</p>
        )}
      </div>}

      {/* 检查页签：主治医师开单 -> 影像 AI Agent 即时生成二维 X 光片 -> 中台自动清洗为 3D 32 牙位图 */}
      {tab === '检查' && <div className="op-detail space-y-4">
        <div className="op-section-title">
          <h3 className="inline-flex items-center gap-1.5 m-0"><ScanLine aria-hidden="true" size={18}/> 影像检查与二维牙位图</h3>
          <span className="inline-flex items-center gap-1 rounded-full border border-teal-200 bg-teal-50 px-2.5 py-0.5 text-[11px] font-semibold text-teal-800">
            <Bot size={12} /> 影像 AI Agent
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
                      已出片
                    </span>
                    <span
                      className={`inline-flex items-center rounded-md border px-2 py-0.5 text-[11px] font-bold ${
                        imagingResult.auto_cleaned_3d?.ok
                          ? 'border-teal-300 bg-teal-50 text-teal-800'
                          : 'border-amber-300 bg-amber-100 text-amber-900'
                      }`}
                    >
                      {imagingResult.auto_cleaned_3d?.ok ? '中台同步已完成' : '中台同步待完成'}
                    </span>
                  </div>
                  <h4 className="m-0 text-[14px] font-bold text-slate-900">
                    {imagingResult.auto_cleaned_3d?.ok
                      ? '二维口腔影像已生成 · 中台已同步 3D 牙位快照'
                      : `二维口腔影像已出片 · 中台同步待完成（${imagingResult.auto_cleaned_3d?.error || '请稍后重试'}）`}
                  </h4>
                  <p className="m-0 text-[12.5px] text-slate-600 leading-relaxed">
                    {imagingResult.auto_cleaned_3d?.cleaning_report?.summary || imagingResult.xray_asset.description}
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
                  <span>立即查看 3D 32 牙位图</span>
                  <ArrowRight size={14} />
                </button>
              )}
            </div>
            {imagingResult.auto_cleaned_3d?.cleaning_report?.reconstructed_teeth &&
              imagingResult.auto_cleaned_3d.cleaning_report.reconstructed_teeth.length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5 pt-1">
                <span className="text-[11.5px] font-semibold text-slate-500">已同步档案标记</span>
                {imagingResult.auto_cleaned_3d.cleaning_report.reconstructed_teeth.map((t) => (
                  <span
                    key={t.fdi}
                    className="inline-flex items-center rounded-md border border-teal-200 bg-white px-2 py-0.5 text-[11.5px] font-semibold text-teal-800"
                  >
                    #{t.fdi} · {t.condition === 'MISSING' ? '缺牙标记' : t.condition === 'IMPACTED' ? '阻生智齿' : t.condition === 'CARIES' ? '龋坏' : t.condition === 'IMPLANT' ? '种植体' : t.condition === 'ROOT_CANAL' ? '根管' : t.condition === 'FILLING' ? '充填' : t.condition === 'CROWN' ? '修复冠' : t.condition === 'PERIO' ? '牙周标记' : '档案标记'}
                  </span>
                ))}
              </div>
            )}
          </div>
        )}

        {/* 患者补充的外院影像 */}
        {data?.external_images?.map(image=><div className="op-order op-form" key={image.asset_id}>
          <strong>患者补充的外院影像 · {stateLabel[image.status]}</strong><a href={`/api/imaging/items/${image.asset_id}/file`} target="_blank" rel="noreferrer">查看资料</a>
          <small>{image.asset_id}</small>
          {visit.status==='ACTIVE' && image.status==='PENDING_REVIEW' && <form className="op-form" onSubmit={event=>{const values=form(event);
            void action.post(`imaging/items/${image.asset_id}/review`,{note:'接诊医生核对外院资料',description:values.get('description')})
          }}><label>医生核对说明<textarea name="description" maxLength={1200} required/></label><button disabled={action.busy}>确认可引用</button></form>}
        </div>)}

        {/* 已签发的检查单 + 影像 AI Agent 直出的二维数字 X 光片原地高清预览 */}
        {data?.orders && data.orders.length > 0 && (
          <div className="space-y-3">
            {data.orders.map(order => {
              const xray = imageByOrder.get(order.order_id)
              return (
                <div key={order.order_id} className="rounded-2xl border border-slate-200 bg-white p-4 space-y-3 shadow-[0_1px_2px_rgba(15,37,55,0.03)]">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <strong className="text-[14px] text-slate-900">{modalities[order.modality]} · {order.region}</strong>
                      {order.clinical_question && (
                        <p className="m-0 mt-1 text-[12.5px] text-slate-600 leading-relaxed">{order.clinical_question}</p>
                      )}
                    </div>
                    <div className="flex items-center gap-2 shrink-0">
                      <span className="op-state">{stateLabel[order.status==='ISSUED'?order.task_status:order.status]}</span>
                      {visit.status==='ACTIVE' && order.status==='ISSUED' && <button type="button" onClick={()=>setCancel(order.order_id)}>取消检查</button>}
                    </div>
                  </div>

                  {xray && (
                    <figure className="projection-card">
                      <div className="projection-bar">
                        <strong>{xray.simulated ? '二维口腔影像图' : '检查影像'}</strong>
                        <button type="button" onClick={() => setPreviewXray(xray)}>
                          <Maximize2 size={16}/>全屏查看
                        </button>
                      </div>
                      <button type="button" className="projection-thumb" onClick={() => setPreviewXray(xray)}
                        aria-label="放大查看检查图像">
                        <img src={imageUrl(xray)} alt={modalities[order.modality]}/>
                      </button>
                      <figcaption>
                        <span>{descriptionOf(xray)}</span>
                        {xray.status==='RELEASED' ? <strong>已发送给患者</strong> :
                          xray.simulated && xray.status==='REVIEWED' && (xray.width===2560 || xray.width===1200) &&
                          <button type="button" disabled={action.busy} onClick={()=>void action.post('imaging/items/'+xray.asset_id+'/release-simulation')}>确认并发送影像</button>}
                        <button type="button" onClick={() => { twinResp.refresh(); setTab('3D 牙位') }}>
                          对照 3D 牙位图<ArrowRight size={15}/>
                        </button>
                      </figcaption>
                    </figure>
                  )}

                  {cancel===order.order_id && <form className="op-form" onSubmit={event=>{const values=form(event);void action.run(async()=>{
                    await api(`${base}/imaging-orders/${order.order_id}/cancel`,'POST',{reason:values.get('reason')});setCancel('')
                  })}}><label>取消原因<input name="reason" required maxLength={300}/></label><button disabled={action.busy}>确认取消</button></form>}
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
                    <span>根据「{brief.patient_name}」真实主诉与病历定制检查要求</span>
                  </div>
                  <button
                    type="button"
                    onClick={applyPatientSmartOrder}
                    className="dental-3d-btn inline-flex items-center gap-1.5 rounded-lg bg-[#0D9488] px-3 py-1.5 text-[12px] font-bold text-white !min-h-0 hover:bg-[#0F766E] transition-colors cursor-pointer"
                  >
                    <Sparkles size={13} aria-hidden="true" />
                    <span>按当前患者描述一键生成详细 X 光检查单</span>
                  </button>
                </div>
                <p className="text-[12px] text-slate-600 m-0 leading-relaxed break-words">{brief.complaints_summary}</p>
                {brief.detected_findings.length > 0 ? (
                  <div className="flex flex-wrap gap-1.5">
                    {brief.detected_findings.map((f) => {
                      const badge = f.source_badge || (f.source === 'HUB_CONFIRMED' || f.source === 'DOCTOR_NOTE' || f.source === 'TOOTH_CHART' ? '已确认' : '患者自述')
                      const badgeStyle =
                        badge === '已确认'
                          ? 'border-teal-300 bg-teal-50 text-teal-900'
                          : 'border-amber-300 bg-amber-50 text-amber-900'
                      return (
                        <span
                          key={f.fdi}
                          className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[11px] font-semibold ${badgeStyle}`}
                        >
                          <span>#{f.fdi} {f.condition_label}</span>
                          <span className="opacity-80">· {badge}</span>
                        </span>
                      )
                    })}
                  </div>
                ) : (
                  <p className="m-0 text-[12px] font-medium text-slate-500">
                    {brief.no_tooth_notice || '暂未识别到明确牙位'}（请医生结合口内检查手填关注牙位）
                  </p>
                )}
                {brief.plan_items && brief.plan_items.length > 0 && (
                  <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
                    <span className="text-[11px] font-semibold text-indigo-700">治疗计划（非现症）：</span>
                    {brief.plan_items.map((p, idx) => (
                      <span
                        key={`${p.fdi}-${idx}`}
                        className="inline-flex items-center gap-1 rounded-md border border-indigo-200 bg-indigo-50 px-2 py-0.5 text-[11px] font-semibold text-indigo-800"
                      >
                        #{p.fdi} {p.note || p.condition_label} · 治疗计划
                      </span>
                    ))}
                  </div>
                )}
              </div>
            )}
            <div className="flex items-center gap-1.5 text-[12px] font-semibold text-teal-900">
              <Wand2 size={14} className="text-teal-600" aria-hidden="true" />
              <span>通用检查单快捷模板（可选备用）</span>
            </div>
            <div className="flex flex-wrap gap-2">
              {IMAGING_ORDER_PRESETS.map((preset) => (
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
          })}}><div className="op-fields"><label>检查项目<select name="modality" value={orderModality} onChange={e=>setOrderModality(e.target.value)}>{Object.entries(modalities).filter(([id])=>id==="PANORAMIC" || id==="PERIAPICAL").map(([id,label])=><option key={id} value={id}>{label}</option>)}</select></label>
            <label>{orderModality==="PERIAPICAL" ? "目标牙位（单颗，如 36）" : "牙位或部位"}<input required name="region" maxLength={80} value={orderRegion} onChange={e=>setOrderRegion(e.target.value)} placeholder={orderModality==="PERIAPICAL" ? "36" : "全口上下颌，重点 36、48"}/></label><label>优先级<select name="priority" value={orderPriority} onChange={e=>setOrderPriority(e.target.value)}><option value="NORMAL">常规</option><option value="URGENT">优先</option></select></label></div>
            <label>详细检查要求与临床目的<textarea required name="question" maxLength={500} rows={3} value={orderQuestion} onChange={e=>setOrderQuestion(e.target.value)} placeholder="请填写临床检查目的与关注牙位，供影像分析与 3D 牙位建档参考。"/></label>
            <button className="primary" disabled={action.busy}>
              <ClipboardPlus size={17} aria-hidden="true"/>
              {action.busy ? '正在生成口腔影像并同步中台…' : '签发检查单并生成影像'}
            </button>
          </form>
        </div>}
      </div>}

      {data && <>
        <div hidden={!['病历','治疗方案','随访与协作'].includes(tab)}>
          <CareActions visit={data} tab={tab} base={base} action={action} brief={brief}/>
        </div>
        {tab==='收费' && data.statement && <BillPanel bill={data.statement} refresh={details.refresh}/>}
        {tab!=='咨询' && <details className="dw-events"><summary>本次就诊记录 · {data.events?.length || 0}</summary>
          <EventList visit={data} action={action}/></details>}
      </>}
      {visit.status === 'ACTIVE' && (tab==='病历'||tab==='收费') &&
        <button className="dw-outline dw-finish" disabled={action.busy} onClick={()=>void action.post(base+'/close')}>结束门诊</button>}
    </>}

    {previewXray && <ProjectionViewer image={previewXray} onClose={()=>setPreviewXray(null)}/>}
  </section>
}

export function orderText(order: Order) { return `${modalities[order.modality]} · ${order.region}` }

function BillPanel({bill,refresh}:{bill:Statement;refresh:()=>void}){
  return <section className="dw-bill">
    <div className="dw-heading"><h3>本次门诊费用</h3><button className="dw-outline" onClick={refresh}>刷新账单</button></div>
    <div className="dw-totals">
      <span>应收<strong>{currency(bill.paid+bill.due)}</strong></span>
      <span>已收<strong>{currency(bill.paid)}</strong></span>
      <span>待付<strong>{currency(bill.due)}</strong></span>
    </div>
    {!bill.lines.length && <p>暂无应收项目。完成治疗或确认发药后，费用会显示在这里。</p>}
    {bill.lines.map(line=><div key={line.id} className="dw-line">
      <div><strong>{line.name.replace(/[（(]演示[）)]/g,'').trim()}</strong><small>{line.sku ? '已发放 '+line.quantity+line.unit : line.region+' · 已执行'}</small></div>
      <div><strong>{currency(line.fee_cents-line.rebate)}</strong><small>{line.due?'待付 '+currency(line.due):'已结清'}</small></div>
    </div>)}
    {bill.due>0 && <p>等待患者在「账单」中完成支付，到账后自动更新。</p>}
    {bill.receipts.length>0 && <h3>分项收款记录</h3>}
    {bill.receipts.map(r=><div className="dw-line" key={r.no}>
      <div>{r.kind==='PAYMENT'?'收款':'退款'} · <WorkTime value={r.at}/><small title={r.no}>收据尾号 {r.no.slice(-8)}</small></div>
      <strong>{currency(r.amount)}</strong></div>)}
  </section>
}


import { useEffect, useLayoutEffect } from 'react'
import { Minus, Plus, X } from 'lucide-react'

export function isLegacy(image: OrderImage) {
  return image.simulated && image.width === 1280 && ['PERIAPICAL', 'PANORAMIC'].includes(image.modality)
}

export function imageUrl(image: OrderImage, archived = false) {
  return '/api/imaging/items/' + image.asset_id + '/file' + (!archived && isLegacy(image) ? '?projection=true' : '')
}

export function descriptionOf(image: OrderImage) {
  if (!isLegacy(image)) return (image.description || '').replace(/模拟示意图/g, '口腔影像图').replace(/模拟示意/g, '口腔影像')
  return '已依据存档牙位标记重建清晰投影，原始影像文件完整保留。'
}

export function ProjectionViewer({ image, onClose }: { image: OrderImage; onClose: () => void }) {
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
  return <dialog className="projection-viewer" ref={modal} aria-label="二维影像查看器" onCancel={onClose}>
    <header className="projection-bar">
      <strong>{modalities[image.modality]}</strong>
      {isLegacy(image) && <button type="button" onClick={() => { setArchived(!archived); setZoom(1) }}>
        {archived ? '查看新版' : '查看旧版'}
      </button>}
      <button type="button" onClick={onClose} aria-label="关闭查看器"><X size={20}/></button>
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
      <img src={imageUrl(image, archived)} alt={descriptionOf(image)} draggable={false}
        style={{width: zoom*100+'%', height: zoom*100+'%'}}/>
    </div>
    <footer className="projection-bar">
      <button type="button" aria-label="缩小" disabled={zoom<=1} onClick={()=>setZoom(zoom-.5)}><Minus size={17}/></button>
      <output aria-live="polite">{zoom*100}%</output>
      <button type="button" aria-label="放大" disabled={zoom>=4} onClick={()=>setZoom(zoom+.5)}><Plus size={17}/></button>
      <button type="button" onClick={()=>setZoom(1)}>适合窗口</button>
    </footer>
  </dialog>
}
