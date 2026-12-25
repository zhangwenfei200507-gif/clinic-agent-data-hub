import { useEffect, useState } from 'react'
import {api} from "../../lib/api"
import { Sparkles, Wand2 } from 'lucide-react'
import { WorkTime } from '../../components/StaffHeader'
import { currency, eventLabel, form, type ClinicalBrief, type Event, type PlanItem, type Visit, type useChange } from './workflow'

const CLINICAL_NOTE_PRESETS = [
  {
    id: 'implant_eval',
    label: '缺牙种植初诊评估模板',
    room: '1号种植外科诊室（牙椅01）',
    allergies: '已核对数据中台过敏史记录（以档案为准，术前再次复核）',
    medications: '已核对近期系统用药史（特别关注抗凝药及降压药）',
    handoff: '患者主诉后牙缺牙拟咨询种植修复，已完成初诊血压测量及术前风险宣教，建议签发全景片及 3D 口扫建档。',
    tooth: '36',
    finding: '36号牙位缺失，缺牙区牙槽嵴形态尚可，黏膜愈合良好无红肿，邻牙35、37无明显倾斜，对颌26无明显伸长，合龈距充足。',
    periodontal: '全口牙龈轻度充血，下前牙舌侧可见少许龈上结石，建议种植一期前行全口洁治。',
    noteText:
      '【主诉】左下后牙缺失要求种植修复评估。\n' +
      '【现病史】患者自述左下后牙既往拔除后缺牙，咀嚼效率下降，今来诊咨询种植修复及排班，否认自发痛及颌面部肿胀。\n' +
      '【既往史】全身系统史、过敏史及用药史已结合数据中台脱敏档案核验。\n' +
      '【专科检查】口外颌面部左右对称，开口度及开口型正常，双侧颞下颌关节无弹响及压痛。口内36牙位缺失，牙槽嵴顶角化龈宽度尚可，无红肿瘘管；邻牙35、37叩(-)、松(-)，对颌26位置正常，合龈距约7mm。\n' +
      '【初步诊断】36牙列缺损；慢性龈炎。\n' +
      '【处理与建议】1. 签发全口曲面断层片及影像室 3D 口扫建模，评估36区骨高度、骨宽度及与下牙槽神经管关系；2. 影像回报后拟定种植一期及全瓷冠修复方案；3. 建议术前先行全口洁牙控制牙周炎症。',
    patientSummary:
      '本次初诊检查确认您的左下36号缺牙区牙龈愈合良好、邻牙位置稳定。下一步请先前往影像室拍摄全口牙片并建立 3D 牙位模型，待医生结合骨量数据为您定制种植修复方案并发送 3D 牙位图。',
  },
  {
    id: 'caries_sensitive',
    label: '龋坏 / 冷热敏感检查模板',
    room: '3号牙体牙髓诊室（牙椅05）',
    allergies: '否认局麻药及树脂材料过敏史',
    medications: '无特殊长期用药',
    handoff: '患者主诉后牙冷热刺激敏感，已备牙髓活力测试及根尖片检查单。',
    tooth: '46',
    finding: '46号牙合面远中可见墨浸状龋损，探诊质软略敏感，冷测呈一过性敏感、刺激去除后疼痛迅速消失，叩(-)，松(-)。',
    periodontal: '全口牙龈色粉质韧，局部轻度菌斑堆积，探诊深度≤3mm。',
    noteText:
      '【主诉】右下后牙遇冷热酸甜敏感一周。\n' +
      '【现病史】近一周进食冷饮时右下后牙出现短暂酸痛，无夜间自发痛及咬合痛，今来院检查。\n' +
      '【专科检查】口内46合面远中边缘嵴可见暗褐色改变，探诊可探及龋洞、质软、探痛(+)，冷诊一过性敏感，不延续，叩诊(-)，无松动，牙龈无红肿及窦道。\n' +
      '【初步诊断】46中至深龋（待排可复性牙髓炎）。\n' +
      '【处理与建议】1. 签发46根尖片明确龋坏距髓腔距离及根尖周情况；2. 若未穿髓建议去腐后行垫底复合树脂美学充填；3. 嘱近期避免用患侧咬硬物及过冷过热刺激。',
    patientSummary:
      '检查发现您右下46号大牙存在蛀牙（龋坏），目前牙神经反应尚属早期敏感。建议先拍一张小牙片确认蛀牙深度，若未波及牙神经可直接补牙修复。平时注意饭后漱口、坚持使用牙线。',
  },
  {
    id: 'wisdom_tooth',
    label: '阻生智齿术前评估模板',
    room: '2号口腔颌面外科诊室（牙椅02）',
    allergies: '已核对青霉素/头孢及局麻药过敏史',
    medications: '否认近期抗凝药物服用史',
    handoff: '智齿冠周反复肿痛初诊，已嘱术前拍摄全景片评估神经管毗邻关系。',
    tooth: '48',
    finding: '48号牙近中低位阻生，仅近中牙尖部分萌出，远中龈瓣覆盖并形成盲袋，轻度充血水肿，探及少许炎性分泌物，叩(±)。',
    periodontal: '47远中颈部易嵌塞食物，牙龈轻度红肿，建议拔除48以保护47远中骨质。',
    noteText:
      '【主诉】右下后牙区智齿反复肿痛半月余。\n' +
      '【现病史】患者近半月右下最后磨牙区反复胀痛伴轻微咀嚼不适，口服消炎药后略有缓解，今要求评估拔除。\n' +
      '【专科检查】口外颌面部无明显肿胀，开口度正常约三横指。口内48近中低位阻生，部分牙冠萌出，周围龈瓣轻度红肿，盲袋溢液少许，47远中邻面探及食物嵌塞。\n' +
      '【初步诊断】48近中阻生智齿；48慢性智齿冠周炎。\n' +
      '【处理与建议】1. 签发全口曲面断层片明确48牙根形态及与下牙槽神经管关系；2. 生理盐水及过氧化氢交替局部冲洗上药消炎；3. 待急性炎症完全消退后择期行微创阻生齿拔除术。',
    patientSummary:
      '您右下48号智齿属于斜向阻生，容易藏污纳垢引起反复发炎并顶伤前面的大牙。本次已为您安排拍片评估牙根和神经位置，建议炎症消退后择期微创拔除。近期请清淡饮食、保持局部清洁。',
  },
] as const

const itemsOf = (event?: Event) => (event?.payload.items ?? []) as PlanItem[]
const label = (value: unknown) => typeof value === 'string' ? value : ''
const latest = (events: Event[], predicate: (event: Event) => boolean) => events.slice().reverse().find(predicate)
type Change = ReturnType<typeof useChange>

export function PlanConsent({ visit, action }: { visit: Visit; action: Change }) {
  const plan = latest(visit.events ?? [], row => row.kind === 'TREATMENT_PLAN')
  const decision = latest(visit.events ?? [], row => row.kind === 'PLAN_DECISION' && row.payload.plan_id === plan?.event_id)
  if (!plan) return null
  if (plan.payload.demo_case) return <a className="button" href="/clinic/bills">前往账单核对项目</a>
  return <div className="op-detail"><h3>确认治疗方案</h3>
    {label(plan.payload.discussion) && <p>{label(plan.payload.discussion)}</p>}
    <form key={decision?.event_id || plan.event_id} className="op-form" onSubmit={event=>{
      const values=form(event)
      void action.record(`clinic/encounters/${visit.encounter_id}`,'PLAN_DECISION',{
        plan_id:plan.event_id,accepted_items:values.getAll('items').map(Number),
      })
    }}>{itemsOf(plan).map((item,index)=><label className="op-check" key={index}><input type="checkbox" name="items" value={index}
      defaultChecked={(decision?.payload.accepted_items as number[] | undefined)?.includes(index)}/>
      {item.name} {item.sku && ('× '+item.quantity+item.unit)} · {item.region} · 第 {item.stage} 阶段 · {currency(item.fee_cents)}</label>)}
      <button className="primary" disabled={action.busy}>{decision?'更新所选项目':'保存所选项目'}</button><p>{decision?'已提交选择，请等待主治医生执行。':'可以只选择部分项目，也可以暂不接受。'}</p>
    </form>
  </div>
}

export function EventList({ visit, patientView, action }: { visit: Visit; patientView?: boolean; action?: Change }) {
  const rows = visit.events ?? []
  if (!rows.length) return null
  return <details className="op-detail" open={patientView || undefined}><summary>就诊时间线</summary>
    <ol className="op-timeline">{rows.slice().reverse().map(row=>{
      const p=row.payload
      const procedure=p.procedure as PlanItem | undefined
      return <li key={row.event_id}><div className="op-section-title"><strong>{eventLabel[row.kind] || row.kind}</strong><WorkTime value={row.created_at}/></div>
        {label(p.patient_summary) && <p>{label(p.patient_summary)}</p>}
        {!patientView && label(p.text) && <p>{label(p.text)}</p>}
        {Boolean(p.date) && <p>{label(p.date)} · {label(p.instructions)}</p>}
        {Boolean(p.instructions) && !p.date && <p>{label(p.instructions)}</p>}
        {Boolean(p.destination) && <p>{label(p.destination)}</p>}
        {procedure && <p>{procedure.name} · {procedure.region}</p>}
        {label(p.patient_instructions) && <p>{label(p.patient_instructions)}</p>}
        {typeof p.amount_cents === 'number' && <p>{currency(p.amount_cents)} · {label(p.receipt_no)}</p>}
        {label(p.feedback) && <p>{label(p.feedback)}</p>}
        {row.kind==='FOLLOW_UP_REPLY' && !patientView && action && !rows.some(item=>item.kind==='FOLLOW_UP_REVIEW' && item.payload.reply_id===row.event_id) &&
          <form className="op-form" onSubmit={event=>{const values=form(event);void action.record(`doctor/encounters/${visit.encounter_id}`,
            'FOLLOW_UP_REVIEW',{reply_id:row.event_id,note:values.get('note')})}}>
            <label>处理记录<textarea name="note" required maxLength={1200}/></label><button disabled={action.busy}>记录医生处理结果</button>
          </form>}
        {patientView && row.kind==='FOLLOW_UP' && action && <div className="op-form">
          <form className="op-form" onSubmit={event=>{const values=form(event);void action.record(`clinic/encounters/${visit.encounter_id}`,
            'FOLLOW_UP_REPLY',{follow_up_id:row.event_id,feedback:values.get('feedback')})}}>
            <label>发给接诊医生的反馈<textarea name="feedback" required maxLength={1000}/></label><button disabled={action.busy}>提交随访反馈</button>
          </form><a href="/clinic/bills">查看就诊账单</a>
        </div>}
      </li>
    })}</ol>
  </details>
}

export function CareActions({ visit, base, tab, action, brief }: {visit: Visit; base: string; tab: string; action: Change; brief?: ClinicalBrief}) {
  const events=visit.events ?? []
  const active=visit.status==='ACTIVE'
  const signed=latest(events,row=>['SIGNED_NOTE','NOTE_ADDENDUM'].includes(row.kind))
  const treatment=visit.course_events?.length ? visit.course_events : events
  const plan=latest(treatment,row=>row.kind==='TREATMENT_PLAN')
  const decision=latest(treatment,row=>row.kind==='PLAN_DECISION' && row.payload.plan_id===plan?.event_id)
  const [editing,setEditing]=useState(false)
  useEffect(()=>{setEditing(false);setPicks({})},[plan?.event_id])
  const [planCount,setPlanCount]=useState(1)
  const [planError,setPlanError]=useState('')
  const [supplies,setSupplies]=useState<{sku:string;name:string;unit:string;unit_cents:number;remaining:number}[]>([])
  const [picks,setPicks]=useState<Record<string,number>>({})
  useEffect(()=>{
    setPlanError('')
    if(active && tab==='治疗方案') api<typeof supplies>('doctor/delivery-items').then(setSupplies).catch(()=>setPlanError('发放库存读取失败，请刷新后重试。'))
  },[visit.encounter_id,active,tab,events.length])
  const [prepOpen,setPrepOpen]=useState(false)
  const [room,setRoom]=useState('')
  const [allergies,setAllergies]=useState('')
  const [medications,setMedications]=useState('')
  const [handoff,setHandoff]=useState('')
  const [toothCode,setToothCode]=useState('')
  const [toothFinding,setToothFinding]=useState('')
  const [periodontal,setPeriodontal]=useState('')
  const draftText = signed ? '' : label(latest(events,row=>row.kind==='NOTE_DRAFT')?.payload.text)
  const [noteText,setNoteText]=useState(draftText)
  const [patientSummary,setPatientSummary]=useState('')
  const [addendumReason,setAddendumReason]=useState('')
  const [imageIds,setImageIds]=useState('')
  const [presetHint,setPresetHint]=useState('')

  useEffect(() => {
    setNoteText(signed ? '' : label(latest(visit.events ?? [], row => row.kind === 'NOTE_DRAFT')?.payload.text))
    setPatientSummary('')
    setAddendumReason('')
    setPresetHint('')
  }, [visit.encounter_id, signed?.event_id])

  function applyPatientSmartBrief() {
    if (!brief) return
    const n = brief.suggested_note
    setPrepOpen(true)
    setRoom(n.room)
    setAllergies(n.allergies)
    setMedications(n.medications)
    setHandoff(n.handoff)
    setToothCode(n.tooth)
    setToothFinding(n.finding)
    setPeriodontal(n.periodontal)
    setNoteText(n.note_text)
    setPatientSummary(n.patient_summary)
    setPresetHint(
      `已结合「${brief.patient_name}」真实主诉与档案生成专属初诊病历，签署后将自动同步数据中台清洗归档。`,
    )
  }

  function applyNotePreset(preset: (typeof CLINICAL_NOTE_PRESETS)[number]) {
    setPrepOpen(true)
    setRoom(preset.room)
    setAllergies(preset.allergies)
    setMedications(preset.medications)
    setHandoff(preset.handoff)
    setToothCode(preset.tooth)
    setToothFinding(preset.finding)
    setPeriodontal(preset.periodontal)
    setNoteText(preset.noteText)
    setPatientSummary(preset.patientSummary)
    setPresetHint(`已一键填入「${preset.label}」（含诊前准备、牙位检查、规范门诊病历与患者小结），核对后即可保存或签署。`)
  }

  return <div className="op-detail">
    <div hidden={tab!=='病历'}><div className="op-detail">
      {active && !signed && (
        <div className="rounded-xl border border-teal-200/80 bg-[#f4fbf9] p-3.5 space-y-2.5">
          {brief && (
            <div className="rounded-xl border border-teal-300/80 bg-white p-3 space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-1.5 text-[13px] font-bold text-slate-900">
                  <Sparkles size={15} className="text-teal-600" aria-hidden="true" />
                  <span>患者真实主诉已同步（{brief.patient_name}）</span>
                </div>
                <button
                  type="button"
                  onClick={applyPatientSmartBrief}
                  className="dental-3d-btn inline-flex items-center gap-1.5 rounded-lg bg-[#0D9488] px-3 py-1.5 text-[12px] font-bold text-white !min-h-0 hover:bg-[#0F766E] transition-colors cursor-pointer"
                >
                  <Sparkles size={13} aria-hidden="true" />
                  <span>按当前患者描述一键生成规范病历</span>
                </button>
              </div>
              <p className="text-[12px] text-slate-600 m-0 leading-relaxed break-words">
                {brief.complaints_summary}
              </p>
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
            <span>常用专科病历模板（可选备用）</span>
          </div>
          <div className="flex flex-wrap gap-2">
            {CLINICAL_NOTE_PRESETS.map((preset) => (
              <button
                key={preset.id}
                type="button"
                onClick={() => applyNotePreset(preset)}
                className="dental-3d-btn rounded-lg border border-teal-300/80 bg-white px-2.5 py-1.5 text-[12px] font-semibold text-teal-800 !min-h-0 hover:bg-teal-600 hover:text-white transition-colors cursor-pointer"
              >
                {preset.label}
              </button>
            ))}
          </div>
          {presetHint && <p className="text-[12px] text-teal-800 m-0">{presetHint}</p>}
        </div>
      )}
      {active && <details open={prepOpen} onToggle={e=>setPrepOpen(e.currentTarget.open)}><summary>诊前准备与牙位记录</summary>
        <form className="op-form" onSubmit={event=>{event.preventDefault();void action.record(base,'PREPARATION',{
          room,allergies_reported:allergies,medications_reported:medications,handoff,
        })}}><div className="op-fields"><label>诊室或牙椅<input name="room" required maxLength={40} value={room} onChange={e=>setRoom(e.target.value)}/></label><label>患者自述过敏<input name="allergies" maxLength={700} value={allergies} onChange={e=>setAllergies(e.target.value)}/></label>
          <label>患者自述用药<input name="medications" maxLength={700} value={medications} onChange={e=>setMedications(e.target.value)}/></label></div><label>交接备注<input name="handoff" maxLength={700} value={handoff} onChange={e=>setHandoff(e.target.value)}/></label>
          <button disabled={action.busy}>保存准备记录</button></form>
        <form className="op-form" onSubmit={event=>{event.preventDefault();void action.record(base,'TOOTH_CHART',{
          findings:[{tooth:toothCode,finding:toothFinding}],periodontal_note:periodontal,
        })}}><div className="op-fields"><label>FDI 牙位<input name="tooth" pattern="(?:[1-4][1-8]|[5-8][1-5])" required value={toothCode} onChange={e=>setToothCode(e.target.value)} placeholder="如 36"/></label>
          <label>检查发现<input name="finding" required maxLength={400} value={toothFinding} onChange={e=>setToothFinding(e.target.value)}/></label></div><label>牙周记录<input name="periodontal" maxLength={1000} value={periodontal} onChange={e=>setPeriodontal(e.target.value)}/></label>
          <button disabled={action.busy}>保存牙位检查</button></form>
      </details>}
      {signed && <section className="dw-signed"><h3>已签署病历</h3><p>{label(signed.payload.text)}</p></section>}
      {(active || signed) && <details className="dw-notes" open={!signed}><summary>{signed?'新增病历补记':'书写门诊病历'}</summary><form className="op-form" key={signed?.event_id || 'draft'} onSubmit={event=>{
        event.preventDefault()
        const submitter=(event.nativeEvent as SubmitEvent).submitter as HTMLButtonElement
        const note={text:noteText,patient_summary:patientSummary,image_asset_ids:imageIds.split(/\s+/).filter(Boolean)}
        void action.record(base,signed?'NOTE_ADDENDUM':submitter.value,signed?{...note,previous_note_id:signed.event_id,reason:addendumReason}:note)
      }}><button type="button" onClick={()=>setNoteText(old=>[old.trim(),'主诉：','现病史：','专科检查：','牙位：','诊断与建议：'].filter(Boolean).join('\n'))}>一键填入规范病历模板</button><label>{signed?'病历补记':'门诊病历'}<textarea name="text" required maxLength={5000} rows={7} value={noteText} onChange={e=>setNoteText(e.target.value)} placeholder="填写主诉、专科检查、诊断与建议…"/></label>
        {signed && <label>补记原因<input name="reason" required maxLength={400} value={addendumReason} onChange={e=>setAddendumReason(e.target.value)}/></label>}
        <label>给患者的就诊小结<textarea name="patient" maxLength={2000} rows={3} value={patientSummary} onChange={e=>setPatientSummary(e.target.value)} placeholder="签署后将同步展示在患者的就诊记录时间线中…"/></label>
        <label>引用已阅片影像编号<input name="images" value={imageIds} onChange={e=>setImageIds(e.target.value)} placeholder="从检查结果复制编号，多个用空格分隔"/></label>
        <div className="op-buttons">{!signed && <button value="NOTE_DRAFT" disabled={action.busy}>保存草稿</button>}
          <button className="primary" value="SIGNED_NOTE" disabled={action.busy}>{signed?'签署补记':'签署病历'}</button></div>
      </form></details>}
    </div></div>
    <div hidden={tab!=='治疗方案'}><div className="op-detail">
      {!active && !plan && <p>本次门诊未发布治疗方案。</p>}
      {plan && <section className="dw-plan">
        <div className="dw-heading"><h3>当前治疗方案</h3><span className="op-state">{decision?'患者已回复':'等待患者确认'}</span></div>
        {itemsOf(plan).map((i,n)=>{
          const done=treatment.some(r=>r.kind==='PROCEDURE_DONE' && r.payload.plan_id===plan.event_id && r.payload.item===n)
          const accepted=(decision?.payload.accepted_items as number[]|undefined)?.includes(n)
          return <div className="dw-line" key={n}><div><strong>{i.name}</strong><small>{i.sku?i.quantity+String(i.unit):i.region}</small></div>
            <div>{currency(i.fee_cents)}<small>{done?(i.sku?'已发放并扣库':'已执行'):!decision?'待确认':!accepted?'未选择':!active?'未执行':i.sku?'待发放':'待执行'}</small></div></div>
        })}
        {active && <button className="dw-outline" type="button" onClick={()=>setEditing(v=>!v)}>{editing?'返回当前方案':'另拟方案'}</button>}
      </section>}
      {active && (!plan||editing) && <form className="op-form" onInvalid={()=>setPlanError('请完整填写项目、部位和估价，再发布方案。')} onSubmit={event=>{
        const values=form(event)
        const extras=supplies.filter(s=>picks[s.sku]>0)
        if(planCount+extras.length>20 || !planCount && !extras.length){setPlanError('请选择 1 至 20 项服务或物品。');return}
        setPlanError('')
        void action.record(base,'TREATMENT_PLAN',{
        items:[...Array.from({length:planCount},(_,index)=>({ name:values.get(`name-${index}`),region:values.get(`region-${index}`),
          stage:Number(values.get(`stage-${index}`)),fee_cents:Math.round(Number(values.get(`fee-${index}`))*100) })),...extras.map(s=>({sku:s.sku,name:s.name,quantity:picks[s.sku],region:'患者领取',fee_cents:s.unit_cents*picks[s.sku]}))],
        discussion:values.get('discussion'),valid_until:values.get('valid_until')||null,
      })}}><h3>治疗项目与估价</h3>
        {Array.from({length:planCount},(_,index)=><fieldset className="op-fields" key={index}><legend>项目 {index+1}</legend>
          <label>项目名称<input name={`name-${index}`} required maxLength={100}/></label><label>部位<input name={`region-${index}`} required maxLength={80}/></label>
          <label>阶段<input name={`stage-${index}`} type="number" defaultValue={1} min={1} max={30} required/></label>
          <label>估价（元）<input name={`fee-${index}`} type="number" min={0} max={100000} step="0.01" required/></label>
        </fieldset>)}
        {supplies.length>0 && <details><summary>开药与带回用品 · {Object.values(picks).filter(Boolean).length} 项</summary>
          <p>按实际发放量实时扣减库存，系统自动记录批次。</p>
          {supplies.map(s=><label className="delivery-pick" key={s.sku}>
            <span>{s.name.replace(/[（(]演示[）)]/g,'').trim()} · {currency(s.unit_cents)} / {s.unit}（余 {s.remaining}）</span>
            <input aria-label={s.name+'数量'} type="number" min="0" max={Math.min(10,s.remaining)} disabled={!s.remaining} value={picks[s.sku]||0}
              onChange={e=>setPicks({...picks,[s.sku]:Number(e.target.value)})}/></label>)}</details>}
        {planError && <p role="alert" className="text-red-700">{planError}</p>}
        <label>方案说明与讨论记录<textarea name="discussion" maxLength={1800}/></label><label>估价有效期<input name="valid_until" type="date"/></label>
        <div className="op-buttons"><button type="button" disabled={planCount>=20} onClick={()=>setPlanCount(count=>count+1)}>添加项目</button>
          {planCount>0 && <button type="button" onClick={()=>setPlanCount(count=>count-1)}>移除最后项目</button>}
          <button className="primary" disabled={action.busy}>发布待确认方案</button></div>
      </form>}
      {active && decision && (decision.payload.accepted_items as number[]).map(index=>{
        const item=itemsOf(plan)[index]
        if (!item || treatment.some(row=>row.kind==='PROCEDURE_DONE' && row.payload.plan_id===plan?.event_id && row.payload.item===index)) return null
        return <form className="op-form op-order" key={index} onSubmit={event=>{const values=form(event);void action.record(base,'PROCEDURE_DONE',{
          consent_id:decision.event_id,item:index,record:values.get('record'),material_lot:values.get('lot')||'',patient_instructions:values.get('care'),
        })}}><strong>{item.name} {item.sku && ('× '+item.quantity+item.unit)} · {item.region} · 患者已接受</strong><label>{item.sku?'发放记录':'治疗执行记录'}<textarea name="record" required maxLength={1800}/></label>
          {item.sku?<p>确认发放后按有效期先后扣库并计费，系统自动记录批号。</p>:<label>耗材或植入物批次<input name="lot" maxLength={120}/></label>}<label>发给患者的护理说明<textarea name="care" maxLength={1500}/></label>
          <button disabled={action.busy}>{item.sku?'确认发放并计费':'记录实际执行'}</button></form>
      })}
    </div></div>
    {!active && tab==='随访与协作' && <p>门诊已结束。随访和协作详情可在下方就诊记录中查看。</p>}
    {active && tab==='随访与协作' && <>
      <form className="op-form" onSubmit={event=>{const values=form(event);void action.record(base,'FOLLOW_UP',{date:values.get('date'),instructions:values.get('instructions')})}}>
        <label>随访或复诊日期<input name="date" type="date" required/></label><label>给患者的安排<textarea name="instructions" required maxLength={1500}/></label><button disabled={action.busy}>发布随访安排</button>
      </form>
      <form className="op-form" onSubmit={event=>{const values=form(event);void action.record(base,'REFERRAL',{destination:values.get('destination'),instructions:values.get('instructions')})}}>
        <label>转诊机构或科室<input name="destination" required maxLength={150}/></label><label>患者指引<textarea name="instructions" required maxLength={1200}/></label><button disabled={action.busy}>发布转诊安排</button>
      </form>
      <form className="op-form" onSubmit={event=>{const values=form(event);void action.record(base,'COOPERATION',{
        category:values.get('category'),reference:values.get('reference'),state:values.get('state'),detail:values.get('detail'),
      })}}><div className="op-fields"><label>协作事项<select name="category"><option value="LAB">技工</option><option value="STERILIZATION">器械消毒</option><option value="MATERIAL">物料</option><option value="REFERRAL_RESULT">转诊回传</option></select></label>
        <label>批次或任务号<input name="reference" required maxLength={100}/></label><label>进度<select name="state"><option value="REQUESTED">已申请</option><option value="COMPLETED">已完成</option><option value="RETURNED">退回处理</option></select></label></div>
        <label>交接记录<textarea required name="detail" maxLength={1200}/></label><button disabled={action.busy}>登记交接</button>
      </form>
    </>}
  </div>
}
