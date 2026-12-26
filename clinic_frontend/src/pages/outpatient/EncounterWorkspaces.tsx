import { useEffect, useState, useLayoutEffect, useRef } from 'react'
import { Sparkles, Wand2, ArrowRight, Bot, CalendarCheck2, CheckCircle2, ClipboardPlus, Maximize2, Minus, Plus, ScanLine, X } from 'lucide-react'
import { useI18n, type Locale, getLocale } from '../../../../shared/i18n'
import { localizeClinicalText, localizePersonName } from '../../../../shared/i18nData'
import { api, type Account } from '../../lib/api'
import { WorkTime, StaffHeader } from '../../components/StaffHeader'
import { currency, form, getEventLabel, localizeUnit, type ClinicalBrief, type Event, type PlanItem, type Visit, useChange, Feedback, getModalityEntries, getModalityLabel, getStateLabel, type Statement, postImage, useLoad, type Order, type OrderImage } from './workflow'
import { DentalTwinStudio } from '@dental/DentalTwinStudio'
import type { DentalTwinData } from '@dental/types'

// --- Merged from careViews.tsx ---
interface NotePreset {
  id: string
  label: string
  room: string
  allergies: string
  medications: string
  handoff: string
  tooth: string
  finding: string
  periodontal: string
  noteText: string
  patientSummary: string
}

const CLINICAL_NOTE_PRESETS_ZH: readonly NotePreset[] = [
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
]

const CLINICAL_NOTE_PRESETS_EN: readonly NotePreset[] = [
  {
    id: 'implant_eval',
    label: 'Implant Evaluation Template',
    room: 'Implant Surgery Suite 1 (Chair 01)',
    allergies: 'Verified against Data Hub allergy profile (re-verify pre-op).',
    medications: 'Reviewed recent systemic medications (anticoagulants & antihypertensives).',
    handoff: 'Patient presenting for posterior missing tooth implant consult; baseline BP checked, panoramic X-ray and 3D chart recommended.',
    tooth: '36',
    finding: 'Tooth #36 missing; alveolar ridge contour adequate, mucosa well healed without erythema; adjacent #35/#37 upright, opposing #26 non-extruded with sufficient interocclusal space.',
    periodontal: 'Mild generalized gingival hyperemia with slight supragingival calculus on lower anterior lingual surfaces; ultrasonic scaling advised pre-implant.',
    noteText:
      '[Chief Complaint] Missing lower-left posterior tooth; requesting implant consultation.\n' +
      '[History of Present Illness] Prior extraction of lower-left molar with reduced chewing efficiency; no spontaneous pain or facial swelling.\n' +
      '[Medical History] Systemic conditions, allergies, and medications verified against de-identified Data Hub profile.\n' +
      '[Clinical Examination] Facial symmetry normal; mouth opening normal; TMJ asymptomatic. Intraorally, #36 edentulous with adequate keratinized mucosa and ~7mm interocclusal space; adjacent #35 and #37 percussion (-), mobility (-).\n' +
      '[Preliminary Diagnosis] Edentulous space #36; chronic gingivitis.\n' +
      '[Plan & Advice] 1. Order panoramic X-ray and 3D dental chart to evaluate ridge height, bone density, and IAN proximity; 2. Finalize implant & all-ceramic crown plan post-imaging; 3. Full-mouth ultrasonic scaling prior to Stage-1 surgery.',
    patientSummary:
      'Your exam confirms healthy gum healing at the missing lower-left tooth #36 site with stable neighboring teeth. Next, we will capture a panoramic radiograph and 3D dental chart to measure bone volume and tailor your implant plan.',
  },
  {
    id: 'caries_sensitive',
    label: 'Caries / Sensitivity Template',
    room: 'Endodontics Suite 3 (Chair 05)',
    allergies: 'No known local anesthetic or composite resin allergy',
    medications: 'No regular systemic medications',
    handoff: 'Patient reports thermal sensitivity on lower-right molar; vitality test and periapical X-ray ready.',
    tooth: '46',
    finding: 'Tooth #46 shows dark carious lesion on disto-occlusal surface; soft on probing, brief thermal sensitivity resolving immediately; percussion (-), mobility (-).',
    periodontal: 'Gingiva pink and firm with mild localized plaque; probing depth <=3mm.',
    noteText:
      '[Chief Complaint] Lower-right molar sensitive to cold/heat and sweets for 1 week.\n' +
      '[History of Present Illness] Transient sensitivity with cold drinks over the past week; no nocturnal spontaneous pain or biting pain.\n' +
      '[Clinical Examination] Dark discoloration at disto-occlusal marginal ridge of #46; carious cavity soft on exploration, brief cold response without lingering, percussion (-), no sinus tract.\n' +
      '[Preliminary Diagnosis] Moderate-to-deep caries #46 (rule out reversible pulpitis).\n' +
      '[Plan & Advice] 1. Capture #46 periapical X-ray to assess proximity to pulp chamber; 2. Composite resin restoration with liner if no pulp exposure; 3. Avoid hard foods and extreme temperatures on the right side.',
    patientSummary:
      'We identified decay on your lower-right molar (#46) with early thermal sensitivity. A quick periapical X-ray will confirm the depth; if the nerve is unaffected, a composite filling can restore the tooth directly.',
  },
  {
    id: 'wisdom_tooth',
    label: 'Impacted Wisdom Tooth Template',
    room: 'Oral Surgery Suite 2 (Chair 02)',
    allergies: 'Verified penicillin, cephalosporin, and local anesthetic allergy history',
    medications: 'No recent anticoagulant therapy reported',
    handoff: 'Recurrent pericoronitis around lower-right wisdom tooth; panoramic X-ray ordered to map inferior alveolar nerve.',
    tooth: '48',
    finding: 'Tooth #48 mesioangular low impaction; partial mesial cusp eruption with distal operculum pocket, mild erythema and exudate, percussion (+/-).',
    periodontal: 'Food impaction at #47 distal cervical area with mild gingival inflammation; extraction of #48 advised to protect #47 distal bone.',
    noteText:
      '[Chief Complaint] Recurrent swelling and soreness around lower-right wisdom tooth for 2 weeks.\n' +
      '[History of Present Illness] Intermittent soreness and chewing discomfort at posterior mandible; partially relieved by oral anti-inflammatories; requesting extraction evaluation.\n' +
      '[Clinical Examination] No extraoral swelling; normal mouth opening. Intraoral #48 mesioangular impaction with inflamed operculum, slight exudate, and food impaction distal to #47.\n' +
      '[Preliminary Diagnosis] Mesioangular impacted wisdom tooth #48; chronic pericoronitis.\n' +
      '[Plan & Advice] 1. Panoramic X-ray to evaluate root morphology and nerve canal proximity; 2. Local saline/peroxide irrigation; 3. Elective minimally invasive extraction once acute inflammation resolves.',
    patientSummary:
      'Your lower-right wisdom tooth (#48) is angled and impacted, trapping debris and irritating the gum and adjacent molar. We have ordered an X-ray to check nerve proximity and recommend minimally invasive removal after inflammation settles.',
  },
]

function getClinicalNotePresets(locale: Locale): readonly NotePreset[] {
  return locale === 'en' ? CLINICAL_NOTE_PRESETS_EN : CLINICAL_NOTE_PRESETS_ZH
}

const itemsOf = (event?: Event) => (event?.payload.items ?? []) as PlanItem[]
const label = (value: unknown) => typeof value === 'string' ? value : ''
const latest = (events: Event[], predicate: (event: Event) => boolean) => events.slice().reverse().find(predicate)
type Change = ReturnType<typeof useChange>

export function PlanConsent({ visit, action }: { visit: Visit; action: Change }) {
  const { locale, bi } = useI18n()
  const plan = latest(visit.events ?? [], row => row.kind === 'TREATMENT_PLAN')
  const decision = latest(visit.events ?? [], row => row.kind === 'PLAN_DECISION' && row.payload.plan_id === plan?.event_id)
  if (!plan) return null
  if (plan.payload.demo_case) return <a className="button" href="/clinic/bills">{bi('前往账单核对项目', 'Review Items in Bills')}</a>
  const discussion = label(plan.payload.discussion)
  return <div className="op-detail"><h3>{bi('确认治疗方案', 'Confirm Treatment Plan')}</h3>
    {discussion && <p>{locale === 'en' ? localizeClinicalText(discussion, 'en') : discussion}</p>}
    <form key={decision?.event_id || plan.event_id} className="op-form" onSubmit={event=>{
      const values=form(event)
      void action.record(`clinic/encounters/${visit.encounter_id}`,'PLAN_DECISION',{
        plan_id:plan.event_id,accepted_items:values.getAll('items').map(Number),
      })
    }}>{itemsOf(plan).map((item,index)=><label className="op-check" key={index}><input type="checkbox" name="items" value={index}
      defaultChecked={(decision?.payload.accepted_items as number[] | undefined)?.includes(index)}/>
      {locale === 'en' ? localizeClinicalText(item.name, 'en') : item.name}{' '}
      {item.sku && (locale === 'en' ? `× ${item.quantity} ${localizeUnit(item.unit, locale)}` : `× ${item.quantity}${item.unit}`)} ·{' '}
      {locale === 'en' ? localizeClinicalText(item.region, 'en') : item.region} ·{' '}
      {bi(`第 ${item.stage} 阶段`, `Stage ${item.stage}`)} · {currency(item.fee_cents)}</label>)}
      <button className="primary" disabled={action.busy}>{decision ? bi('更新所选项目', 'Update Selection') : bi('保存所选项目', 'Save Selection')}</button>
      <p>{decision ? bi('已提交选择，请等待主治医生执行。', 'Selection submitted. Awaiting dentist execution.') : bi('可以只选择部分项目，也可以暂不接受。', 'You may select individual items or decline for now.')}</p>
    </form>
  </div>
}

export function EventList({ visit, patientView, action }: { visit: Visit; patientView?: boolean; action?: Change }) {
  const { locale, isEn, bi } = useI18n()
  const rows = visit.events ?? []
  if (!rows.length) return null
  const locText = (raw: string) => (isEn ? localizeClinicalText(raw, 'en') : raw)
  return <details className="op-detail" open={patientView || undefined}><summary>{bi('就诊时间线', 'Visit Timeline')}</summary>
    <ol className="op-timeline">{rows.slice().reverse().map(row=>{
      const p=row.payload
      const procedure=p.procedure as PlanItem | undefined
      return <li key={row.event_id}><div className="op-section-title"><strong>{getEventLabel(row.kind, locale)}</strong><WorkTime value={row.created_at}/></div>
        {label(p.patient_summary) && <p>{locText(label(p.patient_summary))}</p>}
        {!patientView && label(p.text) && <p>{locText(label(p.text))}</p>}
        {Boolean(p.date) && <p>{label(p.date)} · {locText(label(p.instructions))}</p>}
        {Boolean(p.instructions) && !p.date && <p>{locText(label(p.instructions))}</p>}
        {Boolean(p.destination) && <p>{locText(label(p.destination))}</p>}
        {procedure && <p>{locText(procedure.name)} · {locText(procedure.region)}</p>}
        {label(p.patient_instructions) && <p>{locText(label(p.patient_instructions))}</p>}
        {typeof p.amount_cents === 'number' && <p>{currency(p.amount_cents)} · {label(p.receipt_no)}</p>}
        {label(p.feedback) && <p>{locText(label(p.feedback))}</p>}
        {row.kind==='FOLLOW_UP_REPLY' && !patientView && action && !rows.some(item=>item.kind==='FOLLOW_UP_REVIEW' && item.payload.reply_id===row.event_id) &&
          <form className="op-form" onSubmit={event=>{const values=form(event);void action.record(`doctor/encounters/${visit.encounter_id}`,
            'FOLLOW_UP_REVIEW',{reply_id:row.event_id,note:values.get('note')})}}>
            <label>{bi('处理记录', 'Follow-Up Action Note')}<textarea name="note" required maxLength={1200}/></label><button disabled={action.busy}>{bi('记录医生处理结果', 'Save Dentist Review')}</button>
          </form>}
        {patientView && row.kind==='FOLLOW_UP' && action && <div className="op-form">
          <form className="op-form" onSubmit={event=>{const values=form(event);void action.record(`clinic/encounters/${visit.encounter_id}`,
            'FOLLOW_UP_REPLY',{follow_up_id:row.event_id,feedback:values.get('feedback')})}}>
            <label>{bi('发给接诊医生的反馈', 'Feedback to Attending Dentist')}<textarea name="feedback" required maxLength={1000}/></label><button disabled={action.busy}>{bi('提交随访反馈', 'Submit Feedback')}</button>
          </form><a href="/clinic/bills">{bi('查看就诊账单', 'View Visit Bills')}</a>
        </div>}
      </li>
    })}</ol>
  </details>
}

export function CareActions({ visit, base, tab, action, brief }: {visit: Visit; base: string; tab: string; action: Change; brief?: ClinicalBrief}) {
  const { locale, isEn, bi } = useI18n()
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
    if(active && tab==='治疗方案') {
      api<typeof supplies>('doctor/delivery-items')
        .then(setSupplies)
        .catch(()=>setPlanError(bi('发放库存读取失败，请刷新后重试。', 'Failed to load supply inventory. Please refresh and try again.')))
    }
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

  const locText = (raw: string) => (isEn ? localizeClinicalText(raw, 'en') : raw)
  const notePresets = getClinicalNotePresets(locale)

  function applyPatientSmartBrief() {
    if (!brief) return
    const n = brief.suggested_note
    setPrepOpen(true)
    setRoom(locText(n.room))
    setAllergies(locText(n.allergies))
    setMedications(locText(n.medications))
    setHandoff(locText(n.handoff))
    setToothCode(n.tooth)
    setToothFinding(locText(n.finding))
    setPeriodontal(locText(n.periodontal))
    setNoteText(isEn ? n.note_text.split('\n').map(l => localizeClinicalText(l, 'en')).join('\n') : n.note_text)
    setPatientSummary(locText(n.patient_summary))
    const pName = localizePersonName(brief.patient_name, locale)
    setPresetHint(
      bi(
        `已结合「${brief.patient_name}」真实主诉与档案生成专属初诊病历，签署后将自动同步数据中台清洗归档。`,
        `Generated tailored initial EMR from ${pName}'s chief complaint and profile. Signing will sync and archive to the Data Hub.`,
      ),
    )
  }

  function applyNotePreset(preset: NotePreset) {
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
    setPresetHint(
      bi(
        `已一键填入「${preset.label}」（含诊前准备、牙位检查、规范门诊病历与患者小结），核对后即可保存或签署。`,
        `Filled "${preset.label}" (preparation, tooth chart, clinical EMR, and patient summary). Review before saving or signing.`,
      ),
    )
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
                  <span>
                    {bi(
                      `患者真实主诉已同步（${brief.patient_name}）`,
                      `Patient Chief Complaint Synced (${localizePersonName(brief.patient_name, 'en')})`,
                    )}
                  </span>
                </div>
                <button
                  type="button"
                  onClick={applyPatientSmartBrief}
                  className="dental-3d-btn inline-flex items-center gap-1.5 rounded-lg bg-[#0D9488] px-3 py-1.5 text-[12px] font-bold text-white !min-h-0 hover:bg-[#0F766E] transition-colors cursor-pointer"
                >
                  <Sparkles size={13} aria-hidden="true" />
                  <span>{bi('按当前患者描述一键生成规范病历', 'Generate Structured EMR from Patient Brief')}</span>
                </button>
              </div>
              <p className="text-[12px] text-slate-600 m-0 leading-relaxed break-words">
                {locText(brief.complaints_summary)}
              </p>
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
                  {bi('（请医生结合口内检查手填关注牙位）', ' (please enter target teeth after intraoral exam)')}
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
            <span>{bi('常用专科病历模板（可选备用）', 'Specialty EMR Templates (Optional)')}</span>
          </div>
          <div className="flex flex-wrap gap-2">
            {notePresets.map((preset) => (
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
          {presetHint && <p className="text-[12px] text-teal-800 m-0">{locText(presetHint)}</p>}
        </div>
      )}
      {active && <details open={prepOpen} onToggle={e=>setPrepOpen(e.currentTarget.open)}><summary>{bi('诊前准备与牙位记录', 'Pre-Visit Prep & Tooth Chart')}</summary>
        <form className="op-form" onSubmit={event=>{event.preventDefault();void action.record(base,'PREPARATION',{
          room,allergies_reported:allergies,medications_reported:medications,handoff,
        })}}><div className="op-fields"><label>{bi('诊室或牙椅', 'Room / Chair')}<input name="room" required maxLength={40} value={room} onChange={e=>setRoom(e.target.value)}/></label><label>{bi('患者自述过敏', 'Reported Allergies')}<input name="allergies" maxLength={700} value={allergies} onChange={e=>setAllergies(e.target.value)}/></label>
          <label>{bi('患者自述用药', 'Reported Medications')}<input name="medications" maxLength={700} value={medications} onChange={e=>setMedications(e.target.value)}/></label></div><label>{bi('交接备注', 'Handoff Notes')}<input name="handoff" maxLength={700} value={handoff} onChange={e=>setHandoff(e.target.value)}/></label>
          <button disabled={action.busy}>{bi('保存准备记录', 'Save Preparation')}</button></form>
        <form className="op-form" onSubmit={event=>{event.preventDefault();void action.record(base,'TOOTH_CHART',{
          findings:[{tooth:toothCode,finding:toothFinding}],periodontal_note:periodontal,
        })}}><div className="op-fields"><label>{bi('FDI 牙位', 'FDI Tooth #')}<input name="tooth" pattern="(?:[1-4][1-8]|[5-8][1-5])" required value={toothCode} onChange={e=>setToothCode(e.target.value)} placeholder={bi('如 36', 'e.g., 36')}/></label>
          <label>{bi('检查发现', 'Clinical Finding')}<input name="finding" required maxLength={400} value={toothFinding} onChange={e=>setToothFinding(e.target.value)}/></label></div><label>{bi('牙周记录', 'Periodontal Note')}<input name="periodontal" maxLength={1000} value={periodontal} onChange={e=>setPeriodontal(e.target.value)}/></label>
          <button disabled={action.busy}>{bi('保存牙位检查', 'Save Tooth Exam')}</button></form>
      </details>}
      {signed && <section className="dw-signed"><h3>{bi('已签署病历', 'Signed Clinical Note')}</h3><p>{isEn ? label(signed.payload.text).split('\n').map(l => localizeClinicalText(l, 'en')).join('\n') : label(signed.payload.text)}</p></section>}
      {(active || signed) && <details className="dw-notes" open={!signed}><summary>{signed ? bi('新增病历补记', 'Add EMR Addendum') : bi('书写门诊病历', 'Write Clinical EMR')}</summary><form className="op-form" key={signed?.event_id || 'draft'} onSubmit={event=>{
        event.preventDefault()
        const submitter=(event.nativeEvent as SubmitEvent).submitter as HTMLButtonElement
        const note={text:noteText,patient_summary:patientSummary,image_asset_ids:imageIds.split(/\s+/).filter(Boolean)}
        void action.record(base,signed?'NOTE_ADDENDUM':submitter.value,signed?{...note,previous_note_id:signed.event_id,reason:addendumReason}:note)
      }}><button type="button" onClick={()=>setNoteText(old=>[old.trim(), ...(isEn ? ['Chief Complaint:','History of Present Illness:','Oral Examination:','Tooth Findings:','Diagnosis & Plan:'] : ['主诉：','现病史：','专科检查：','牙位：','诊断与建议：'])].filter(Boolean).join('\n'))}>{bi('一键填入规范病历模板', 'Insert Structured EMR Outline')}</button><label>{signed ? bi('病历补记', 'EMR Addendum') : bi('门诊病历', 'Clinical EMR')}<textarea name="text" required maxLength={5000} rows={7} value={noteText} onChange={e=>setNoteText(e.target.value)} placeholder={bi('填写主诉、专科检查、诊断与建议…', 'Enter chief complaint, oral exam, diagnosis, and plan…')}/></label>
        {signed && <label>{bi('补记原因', 'Addendum Reason')}<input name="reason" required maxLength={400} value={addendumReason} onChange={e=>setAddendumReason(e.target.value)}/></label>}
        <label>{bi('给患者的就诊小结', 'Patient-Friendly Summary')}<textarea name="patient" maxLength={2000} rows={3} value={patientSummary} onChange={e=>setPatientSummary(e.target.value)} placeholder={bi('签署后将同步展示在患者的就诊记录时间线中…', 'Displayed in the patient timeline once signed…')}/></label>
        <label>{bi('引用已阅片影像编号', 'Referenced Image Asset IDs')}<input name="images" value={imageIds} onChange={e=>setImageIds(e.target.value)} placeholder={bi('从检查结果复制编号，多个用空格分隔', 'Copy IDs from imaging results, separated by spaces')}/></label>
        <div className="op-buttons">{!signed && <button value="NOTE_DRAFT" disabled={action.busy}>{bi('保存草稿', 'Save Draft')}</button>}
          <button className="primary" value="SIGNED_NOTE" disabled={action.busy}>{signed ? bi('签署补记', 'Sign Addendum') : bi('签署病历', 'Sign EMR')}</button></div>
      </form></details>}
    </div></div>
    <div hidden={tab!=='治疗方案'}><div className="op-detail">
      {!active && !plan && <p>{bi('本次门诊未发布治疗方案。', 'No treatment plan was published for this visit.')}</p>}
      {plan && <section className="dw-plan">
        <div className="dw-heading"><h3>{bi('当前治疗方案', 'Current Treatment Plan')}</h3><span className="op-state">{decision ? bi('患者已回复', 'Patient Responded') : bi('等待患者确认', 'Awaiting Confirmation')}</span></div>
        {itemsOf(plan).map((i,n)=>{
          const done=treatment.some(r=>r.kind==='PROCEDURE_DONE' && r.payload.plan_id===plan.event_id && r.payload.item===n)
          const accepted=(decision?.payload.accepted_items as number[]|undefined)?.includes(n)
          const itemStatus = done
            ? (i.sku ? bi('已发放并扣库', 'Dispensed & Deducted') : bi('已执行', 'Completed'))
            : !decision
              ? bi('待确认', 'Pending Consent')
              : !accepted
                ? bi('未选择', 'Declined')
                : !active
                  ? bi('未执行', 'Not Performed')
                  : i.sku
                    ? bi('待发放', 'Ready to Dispense')
                    : bi('待执行', 'Ready to Perform')
          return <div className="dw-line" key={n}><div><strong>{locText(i.name)}</strong><small>{i.sku ? (isEn ? `${i.quantity} ${localizeUnit(i.unit, locale)}` : `${i.quantity}${String(i.unit)}`) : locText(i.region)}</small></div>
            <div>{currency(i.fee_cents)}<small>{itemStatus}</small></div></div>
        })}
        {active && <button className="dw-outline" type="button" onClick={()=>setEditing(v=>!v)}>{editing ? bi('返回当前方案', 'Back to Current Plan') : bi('另拟方案', 'Revise Plan')}</button>}
      </section>}
      {active && (!plan||editing) && <form className="op-form" onInvalid={()=>setPlanError(bi('请完整填写项目、部位和估价，再发布方案。', 'Complete item name, site, and estimated fee before publishing.'))} onSubmit={event=>{
        const values=form(event)
        const extras=supplies.filter(s=>picks[s.sku]>0)
        if(planCount+extras.length>20 || !planCount && !extras.length){setPlanError(bi('请选择 1 至 20 项服务或物品。', 'Select between 1 and 20 services or supplies.'));return}
        setPlanError('')
        void action.record(base,'TREATMENT_PLAN',{
        items:[...Array.from({length:planCount},(_,index)=>({ name:values.get(`name-${index}`),region:values.get(`region-${index}`),
          stage:Number(values.get(`stage-${index}`)),fee_cents:Math.round(Number(values.get(`fee-${index}`))*100) })),...extras.map(s=>({sku:s.sku,name:s.name,quantity:picks[s.sku],region:bi('患者领取', 'Patient Pickup'),fee_cents:s.unit_cents*picks[s.sku]}))],
        discussion:values.get('discussion'),valid_until:values.get('valid_until')||null,
      })}}><h3>{bi('治疗项目与估价', 'Procedures & Estimates')}</h3>
        {Array.from({length:planCount},(_,index)=><fieldset className="op-fields" key={index}><legend>{bi(`项目 ${index+1}`, `Item ${index+1}`)}</legend>
          <label>{bi('项目名称', 'Procedure Name')}<input name={`name-${index}`} required maxLength={100}/></label><label>{bi('部位', 'Site / Tooth')}<input name={`region-${index}`} required maxLength={80}/></label>
          <label>{bi('阶段', 'Stage')}<input name={`stage-${index}`} type="number" defaultValue={1} min={1} max={30} required/></label>
          <label>{bi('估价（元）', 'Estimate (CNY)')}<input name={`fee-${index}`} type="number" min={0} max={100000} step="0.01" required/></label>
        </fieldset>)}
        {supplies.length>0 && <details><summary>{bi('开药与带回用品', 'Medications & Take-Home Supplies')} · {bi(`${Object.values(picks).filter(Boolean).length} 项`, `${Object.values(picks).filter(Boolean).length} selected`)}</summary>
          <p>{bi('按实际发放量实时扣减库存，系统自动记录批次。', 'Inventory is deducted in real time upon dispensing with automatic lot tracking.')}</p>
          {supplies.map(s=>{
            const cleanName = locText(s.name.replace(/[（(]演示[）)]/g,'').trim())
            const unitLabel = localizeUnit(s.unit, locale)
            return <label className="delivery-pick" key={s.sku}>
              <span>{cleanName} · {currency(s.unit_cents)} / {unitLabel}{isEn ? ` (${s.remaining} left)` : `（余 ${s.remaining}）`}</span>
              <input aria-label={isEn ? `${cleanName} quantity` : `${s.name}数量`} type="number" min="0" max={Math.min(10,s.remaining)} disabled={!s.remaining} value={picks[s.sku]||0}
                onChange={e=>setPicks({...picks,[s.sku]:Number(e.target.value)})}/></label>
          })}</details>}
        {planError && <p role="alert" className="text-red-700">{locText(planError)}</p>}
        <label>{bi('方案说明与讨论记录', 'Plan Notes & Discussion')}<textarea name="discussion" maxLength={1800}/></label><label>{bi('估价有效期', 'Quote Valid Until')}<input name="valid_until" type="date"/></label>
        <div className="op-buttons"><button type="button" disabled={planCount>=20} onClick={()=>setPlanCount(count=>count+1)}>{bi('添加项目', 'Add Item')}</button>
          {planCount>0 && <button type="button" onClick={()=>setPlanCount(count=>count-1)}>{bi('移除最后项目', 'Remove Last')}</button>}
          <button className="primary" disabled={action.busy}>{bi('发布待确认方案', 'Publish Plan for Consent')}</button></div>
      </form>}
      {active && decision && (decision.payload.accepted_items as number[]).map(index=>{
        const item=itemsOf(plan)[index]
        if (!item || treatment.some(row=>row.kind==='PROCEDURE_DONE' && row.payload.plan_id===plan?.event_id && row.payload.item===index)) return null
        return <form className="op-form op-order" key={index} onSubmit={event=>{const values=form(event);void action.record(base,'PROCEDURE_DONE',{
          consent_id:decision.event_id,item:index,record:values.get('record'),material_lot:values.get('lot')||'',patient_instructions:values.get('care'),
        })}}><strong>{locText(item.name)} {item.sku && (isEn ? `× ${item.quantity} ${localizeUnit(item.unit, locale)}` : `× ${item.quantity}${item.unit}`)} · {locText(item.region)} · {bi('患者已接受', 'Accepted by Patient')}</strong><label>{item.sku ? bi('发放记录', 'Dispensing Record') : bi('治疗执行记录', 'Procedure Execution Note')}<textarea name="record" required maxLength={1800}/></label>
          {item.sku ? <p>{bi('确认发放后按有效期先后扣库并计费，系统自动记录批号。', 'Inventory is deducted FEFO by expiry upon dispensing and billed automatically.')}</p> : <label>{bi('耗材或植入物批次', 'Material / Implant Lot #')}<input name="lot" maxLength={120}/></label>}<label>{bi('发给患者的护理说明', 'Post-Procedure Care Instructions')}<textarea name="care" maxLength={1500}/></label>
          <button disabled={action.busy}>{item.sku ? bi('确认发放并计费', 'Confirm Dispense & Bill') : bi('记录实际执行', 'Record Completion')}</button></form>
      })}
    </div></div>
    {!active && tab==='随访与协作' && <p>{bi('门诊已结束。随访和协作详情可在下方就诊记录中查看。', 'Encounter closed. Review follow-up and coordination history in the timeline below.')}</p>}
    {active && tab==='随访与协作' && <>
      <form className="op-form" onSubmit={event=>{const values=form(event);void action.record(base,'FOLLOW_UP',{date:values.get('date'),instructions:values.get('instructions')})}}>
        <label>{bi('随访或复诊日期', 'Follow-Up Date')}<input name="date" type="date" required/></label><label>{bi('给患者的安排', 'Patient Instructions')}<textarea name="instructions" required maxLength={1500}/></label><button disabled={action.busy}>{bi('发布随访安排', 'Schedule Follow-Up')}</button>
      </form>
      <form className="op-form" onSubmit={event=>{const values=form(event);void action.record(base,'REFERRAL',{destination:values.get('destination'),instructions:values.get('instructions')})}}>
        <label>{bi('转诊机构或科室', 'Referral Facility / Department')}<input name="destination" required maxLength={150}/></label><label>{bi('患者指引', 'Patient Guidance')}<textarea name="instructions" required maxLength={1200}/></label><button disabled={action.busy}>{bi('发布转诊安排', 'Issue Referral')}</button>
      </form>
      <form className="op-form" onSubmit={event=>{const values=form(event);void action.record(base,'COOPERATION',{
        category:values.get('category'),reference:values.get('reference'),state:values.get('state'),detail:values.get('detail'),
      })}}><div className="op-fields"><label>{bi('协作事项', 'Coordination Type')}<select name="category"><option value="LAB">{bi('技工', 'Dental Lab')}</option><option value="STERILIZATION">{bi('器械消毒', 'Sterilization')}</option><option value="MATERIAL">{bi('物料', 'Materials')}</option><option value="REFERRAL_RESULT">{bi('转诊回传', 'Referral Return')}</option></select></label>
        <label>{bi('批次或任务号', 'Batch / Task ID')}<input name="reference" required maxLength={100}/></label><label>{bi('进度', 'Status')}<select name="state"><option value="REQUESTED">{bi('已申请', 'Requested')}</option><option value="COMPLETED">{bi('已完成', 'Completed')}</option><option value="RETURNED">{bi('退回处理', 'Returned')}</option></select></label></div>
        <label>{bi('交接记录', 'Handoff Details')}<textarea required name="detail" maxLength={1200}/></label><button disabled={action.busy}>{bi('登记交接', 'Log Coordination')}</button>
      </form>
    </>}
  </div>
}

// --- Merged from EncounterWorkspaces.tsx ---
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

// --- Merged from SettlementPage.tsx ---
type BillVisit = { encounter_id: string; patient_ref: string; updated_at:string; due:number; events: Event[] }

type Product = {sku:string; name:string; unit:string; remaining:number; expires?:string; unit_cents:number}

function Supplies(){
  const { locale, isEn, bi } = useI18n()
  const stock=useLoad<Product[]>('desk/stock',15000)
  const action=useChange(stock.refresh)
  const locItem = (name: string) => {
    const cleaned = name.replace(/[（(]演示[）)]/g,'').trim()
    return isEn ? localizeClinicalText(cleaned, 'en') : cleaned
  }
  return <details className="surface outpatient-panel supplies">
    <summary>{bi('患者领取物品 · 库存与补货', 'Patient Supplies · Inventory & Restock')} {stock.data ? bi(`（${stock.data.length} 种）`, `(${stock.data.length} SKUs)`) : ''}</summary>
    <Feedback value={stock.error || action.error}/>
    <p>{bi('仅统计可交付给患者的物品，过期批次已排除。确认发放后扣库，退费不会自动回库。', 'Counts only active, non-expired patient-dispensable stock. Inventory is deducted on dispense; refunds do not auto-restock.')}</p>
    <div className="stock-grid">{stock.data?.map(p=>{
      const u = localizeUnit(p.unit, locale)
      return <article key={p.sku}>
        <strong>{locItem(p.name)}</strong><b>{p.remaining} {u}</b>
        <small>{currency(p.unit_cents)} / {u} · {p.expires ? bi(`最近效期 ${p.expires}`, `Earliest expiry ${p.expires}`) : bi('暂无可发库存', 'Out of stock')}</small>
      </article>
    })}</div>
    <form className="op-fields" onSubmit={event=>{
      const values=form(event)
      void action.post('desk/stock',{sku:values.get('sku'),lot:values.get('lot'),quantity:Number(values.get('quantity')),
        expires:values.get('expires'),request_id:crypto.randomUUID()})
    }}>
      <label>{bi('补货物品', 'Item to Restock')}<select name="sku" required>{stock.data?.map(p=><option key={p.sku} value={p.sku}>{locItem(p.name)}{isEn ? ` (${localizeUnit(p.unit, locale)})` : `（${p.unit}）`}</option>)}</select></label>
      <label>{bi('批号', 'Lot Number')}<input name="lot" required pattern="[A-Za-z0-9_\-]+" maxLength={40} placeholder={bi('例如 LOT-02', 'e.g., LOT-2026-02')}/></label>
      <label>{bi('有效期至', 'Expiry Date')}<input type="date" name="expires" required/></label>
      <label>{bi('入库数量', 'Quantity')}<input type="number" min={1} max={10000} name="quantity" required/></label>
      <button className="primary" disabled={action.busy || !stock.data?.length}>{bi('确认补货', 'Confirm Restock')}</button>
    </form>
  </details>
}

export function SettlementPage() {
  const { locale, isEn, bi } = useI18n()
  const [page,setPage]=useState(1)
  const queue=useLoad<{name:string;visits:BillVisit[];has_more:boolean;page:number}>(`desk/settlement?page=${page}`,9000)
  const action=useChange(queue.refresh)
  const locItem = (name: string) => {
    const cleaned = name.replace(/[（(]演示[）)]/g,'').trim()
    return isEn ? localizeClinicalText(cleaned, 'en') : cleaned
  }
  return <main className="workspace outpatient-staff"><StaffHeader name={queue.data?.name||''} title={bi('收费与库存', 'Billing & Inventory')} links={[]}/>
    <Supplies/>
    <div className="op-buttons"><strong>{bi(`待付优先 · 第 ${page} 页`, `Unpaid First · Page ${page}`)}</strong>
      <button disabled={page===1||action.busy} onClick={()=>setPage(page-1)}>{bi('上一页', 'Previous')}</button>
      <button disabled={!queue.data?.has_more||queue.data.page!==page||action.busy} onClick={()=>setPage(page+1)}>{bi('下一页', 'Next')}</button>
    </div>
    <Feedback value={queue.error || action.error}/>
    {!queue.data?.visits.length && <section className="surface outpatient-panel"><p>{queue.data ? bi('暂无已执行的收费项目', 'No completed billable items yet.') : bi('正在读取收费项目', 'Loading billing queue…')}</p></section>}
    {queue.data?.page===page && queue.data.visits.map(visit=><section className="surface outpatient-panel" key={visit.encounter_id}><h2>{localizePersonName(visit.patient_ref, locale)} · {visit.due ? `${bi('待收', 'Due')} ${currency(visit.due)}` : bi('已结清', 'Settled')}</h2>
      <small>{bi('最近更新', 'Updated')} {new Date(visit.updated_at).toLocaleString(isEn ? 'en-US' : 'zh-CN', { hour12: false })}</small>
      {visit.events.filter(row=>row.kind==='PROCEDURE_DONE').map(execution=>{
        const item=execution.payload.procedure as PlanItem
        const fee=item.fee_cents-visit.events.filter(row=>row.kind==='REBATE'&&row.payload.procedure_id===execution.event_id)
          .reduce((sum,row)=>sum+Number(row.payload.amount_cents),0)
        const paid=visit.events.filter(row=>row.kind==='PAYMENT'&&row.payload.procedure_id===execution.event_id)
        const net=paid.reduce((sum,row)=>sum+Number(row.payload.amount_cents)-visit.events.filter(refund=>refund.kind==='REFUND'&&refund.payload.payment_id===row.event_id).reduce((refunds,refund)=>refunds+Number(refund.payload.amount_cents),0),0)
        return <div className="op-form op-detail" key={execution.event_id}><strong>{locItem(item.name)} · {bi('应收', 'Billed')} {currency(fee)} · {bi('净收', 'Net Paid')} {currency(net)}</strong>
          {fee>net && <form className="op-fields" onSubmit={event=>{const values=form(event);void action.record(`desk/settlement/${visit.encounter_id}`,'PAYMENT',{
            procedure_id:execution.event_id,receipt_no:values.get('receipt'),amount_cents:Math.round(Number(values.get('amount'))*100),
          })}}><label>{bi('收款凭据号', 'Receipt #')}<input name="receipt" required maxLength={100}/></label><label>{bi('实收金额（元）', 'Amount Collected (CNY)')}<input name="amount" type="number" step="0.01" min="0.01" max={(fee-net)/100} required/></label>
          <button className="primary" disabled={action.busy}>{bi('登记实收', 'Record Payment')}</button></form>}
          {paid.map(payment=>{
            const refunded=visit.events.filter(row=>row.kind==='REFUND'&&row.payload.payment_id===payment.event_id)
              .reduce((sum,row)=>sum+Number(row.payload.amount_cents),0)
            const available=Number(payment.payload.amount_cents)-refunded
            return <details key={payment.event_id}><summary>{bi('凭据', 'Receipt')} {String(payment.payload.receipt_no)} · {bi('可退', 'Refundable')} {currency(available)}</summary>
            <p>{bi('原收', 'Original')} {currency(Number(payment.payload.amount_cents))} · {bi('已退', 'Refunded')} {currency(refunded)}</p>
            {available>0 && <>
            <p>{bi('普通退款会恢复该笔待付金额。选择退差价则同步减免应收。', 'Standard refunds restore balance due. Check "Price Adjustment" to also reduce total billed.')}</p>
            <form className="op-fields" onSubmit={event=>{const values=form(event);void action.record(`desk/settlement/${visit.encounter_id}`,'REFUND',{
              payment_id:payment.event_id,receipt_no:values.get('receipt'),amount_cents:Math.round(Number(values.get('amount'))*100),reason:values.get('reason'),reduce_charge:values.has('reduce'),
            })}}><label>{bi('退款凭据号', 'Refund Receipt #')}<input name="receipt" required maxLength={100}/></label><label>{bi('退款金额（元）', 'Refund Amount (CNY)')}<input name="amount" type="number" step="0.01" min="0.01" max={available/100} required/></label>
              <label><input type="checkbox" name="reduce"/>{bi('退差价并减免应收', 'Price Adjustment (Reduce Charge)')}</label>
              <label>{bi('原因', 'Reason')}<input name="reason" required maxLength={400}/></label><button disabled={action.busy}>{bi('登记退款', 'Record Refund')}</button></form>
            </>}
          </details>})}
        </div>
      })}
    </section>)}
  </main>
}
