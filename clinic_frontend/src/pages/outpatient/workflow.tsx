import { useEffect, useState, type FormEvent } from 'react'
import { bi, getLocale, useLocale, type Locale } from '../../../../shared/i18n'
import { localizeClinicalText } from '../../../../shared/i18nData'
import { ApiError, api, headers } from '../../lib/api'

export type Event = { event_id: string; kind: string; payload: Record<string, unknown>; created_at: string }
export type OrderImage = {
  simulated?: boolean
  asset_id: string
  order_id?: string | null
  modality: string
  description: string
  status: string
  quality_status?: string
  width?: number
  height?: number
  created_at?: string
}
export type ClinicalBriefFinding = {
  fdi: string
  condition: string
  condition_label: string
  note: string
  source?: string
  source_label?: string
  source_badge?: string
}
export type ClinicalBriefPlanItem = {
  fdi: string
  condition: string
  condition_label: string
  note: string
  source?: string
  source_label?: string
  source_badge?: string
  is_plan_only?: boolean
}
export type ClinicalBrief = {
  encounter_id?: string
  patient_uuid?: string
  patient_name: string
  gender?: string | null
  age_group?: string | null
  allergies: string[]
  clinical_alerts: string[]
  complaints_summary: string
  detected_findings: ClinicalBriefFinding[]
  plan_items?: ClinicalBriefPlanItem[]
  no_tooth_notice?: string
  native_parser_status?: string
  has_existing_3d: boolean
  suggested_note: {
    room: string
    allergies: string
    medications: string
    handoff: string
    tooth: string
    finding: string
    periodontal: string
    note_text: string
    patient_summary: string
  }
  suggested_order: {
    modality: string
    region: string
    priority: string
    clinical_question: string
  }
}
export type Statement = { due:number; paid:number; lines:(PlanItem & {id:string;due:number;paid:number;rebate:number})[]
  receipts:{kind:string;amount:number;no:string;at:string}[] }
export type Visit = { statement?:Statement; encounter_id: string; status: string; intake: string; patient_ref?: string; verification_code?: string; created_at: string;
  orders?: Order[]; events?: Event[]; course_events?: Event[]; external_images?: Study[]; order_images?: OrderImage[] }
export type Order = { order_id: string; task_id: string; task_status: string; status: string; modality: string; region: string; clinical_question?: string; published?: boolean }
export type Task = Order & { patient_ref: string; assigned_staff_id: string | null; priority: string; status: string; order_status: string; created_at: string; local_eligible: boolean }
export type Study = { asset_id: string; description: string; draft_description?: string; status: string; original_for_asset_id?: string; quality_status?: string }
export type PlanItem = { sku?:string;quantity?:number;unit?:string; name: string; region: string; fee_cents: number; stage: number }

export const stateLabel: Record<string, string> = {
  WAITING_VERIFICATION: '待医生接诊', WAITING: '待医生接诊', ACTIVE: '接诊中', CLOSED: '已结案',
  CANCELLED: '已取消', ISSUED: '检查处理中', COMPLETED: '已完成', QUEUED: '待生成', CLAIMED: 'AI 采集中',
  RETURNED: 'AI 已出片', AWAITING_ORIGINAL: '待补原片', RETAKE_AUTHORIZED: '已重新采集',
  PENDING_REVIEW: '待核对', REVIEWED: '已入档 · 医生可查', RELEASED: '已发给患者', REVOKED: '已撤回',
  REJECTED: '需核对', ORIGINAL_UPLOADED: '已更新版本', RETAKE_REQUIRED: '需重新采集',
}

const stateLabelEn: Record<string, string> = {
  WAITING_VERIFICATION: 'Waiting for Dentist', WAITING: 'Waiting for Dentist', ACTIVE: 'In Consultation', CLOSED: 'Closed',
  CANCELLED: 'Cancelled', ISSUED: 'Processing', COMPLETED: 'Completed', QUEUED: 'Queued', CLAIMED: 'AI Capturing',
  RETURNED: 'AI Image Ready', AWAITING_ORIGINAL: 'Awaiting Original', RETAKE_AUTHORIZED: 'Retake Authorized',
  PENDING_REVIEW: 'Pending Review', REVIEWED: 'Archived · Ready for Dentist', RELEASED: 'Released to Patient', REVOKED: 'Revoked',
  REJECTED: 'Needs Review', ORIGINAL_UPLOADED: 'Original Updated', RETAKE_REQUIRED: 'Retake Required',
}

export function getStateLabel(code?: string | null, locale: Locale = getLocale()): string {
  if (!code) return ''
  return (locale === 'en' ? stateLabelEn[code] : stateLabel[code]) || code
}

export const modalities: Record<string, string> = { PERIAPICAL: '根尖片', PANORAMIC: '全景片', PHOTO: '口内照片', OTHER: '其他影像' }
const modalitiesEn: Record<string, string> = { PERIAPICAL: 'Periapical X-Ray', PANORAMIC: 'Panoramic X-Ray', PHOTO: 'Intraoral Photo', OTHER: 'Other Imaging' }

export function getModalityLabel(code?: string | null, locale: Locale = getLocale()): string {
  if (!code) return ''
  return (locale === 'en' ? modalitiesEn[code] : modalities[code]) || code
}

export function getModalityEntries(locale: Locale = getLocale()): [string, string][] {
  return Object.entries(locale === 'en' ? modalitiesEn : modalities)
}

export const eventLabel: Record<string, string> = {
  CHECK_IN_REQUEST: '门诊登记', HIS_ARRIVAL: '预约登记', ENCOUNTER_STARTED: '医生接诊',
  CONSULT_LINKED:'已关联线上咨询', IMAGING_ORDER_ISSUED: '主治医生签发 X 光检查单', IMAGING_CLAIMED: '影像 AI Agent 接单', IMAGING_ORDER_CANCELLED: '取消检查',
  IMAGING_STUDY_SAVED: '检查图像已保存', NOTE_DRAFT: '未签署病历', SIGNED_NOTE: '签署病历（已同步中台清洗）', NOTE_ADDENDUM: '病历补记',
  TREATMENT_PLAN: '治疗方案', PLAN_DECISION: '患者确认治疗项目', PROCEDURE_DONE: '已执行治疗',
  PAYMENT: '收款凭据', REFUND: '退款凭据', REBATE: '应收减免', QUOTE_CANCELLED: '已取消报价', FOLLOW_UP: '复诊或随访安排', FOLLOW_UP_REPLY: '随访反馈 · 待医生查看',
  REFERRAL: '转诊安排', CLOSED: '门诊结案', PREPARATION: '诊前准备', TOOTH_CHART: '牙位检查', COOPERATION: '院内协作',
  EXTERNAL_IMAGE_SAVED: '提交外院影像', IMAGING_PUBLISHED: '影像已发给患者', IMAGING_REVIEWED: '医生已阅片',
  IMAGING_REVOKED: '撤回影像', IMAGING_RETURNED_TO_TECH: '退回核对', IMAGING_RETAKE_AUTHORIZED: '授权重采',
  IMAGING_QUARANTINED: '待核对结果', FOLLOW_UP_REVIEW: '医生已核对随访反馈',
  DENTAL_3D_CAPTURED: '数据中台已由二维 X 光片自动清洗生成 3D 32 牙位图', DENTAL_3D_RELEASED: '医生已核验并发送 3D 口腔牙位图',
}

const eventLabelEn: Record<string, string> = {
  CHECK_IN_REQUEST: 'Outpatient Check-In', HIS_ARRIVAL: 'Appointment Arrival', ENCOUNTER_STARTED: 'Dentist Consultation Started',
  CONSULT_LINKED: 'Linked to Online Consultation', IMAGING_ORDER_ISSUED: 'X-Ray Order Issued by Dentist', IMAGING_CLAIMED: 'Claimed by Imaging AI Agent', IMAGING_ORDER_CANCELLED: 'Imaging Order Cancelled',
  IMAGING_STUDY_SAVED: 'Imaging Study Saved', NOTE_DRAFT: 'Unsigned EMR Draft', SIGNED_NOTE: 'EMR Signed (Synced to Data Hub)', NOTE_ADDENDUM: 'EMR Addendum',
  TREATMENT_PLAN: 'Treatment Plan', PLAN_DECISION: 'Patient Confirmed Treatment Items', PROCEDURE_DONE: 'Procedure Completed',
  PAYMENT: 'Payment Receipt', REFUND: 'Refund Receipt', REBATE: 'Fee Adjustment', QUOTE_CANCELLED: 'Quote Cancelled', FOLLOW_UP: 'Follow-Up Schedule', FOLLOW_UP_REPLY: 'Patient Follow-Up Feedback · Pending Review',
  REFERRAL: 'Referral Order', CLOSED: 'Encounter Closed', PREPARATION: 'Pre-Visit Preparation', TOOTH_CHART: 'Tooth Chart Exam', COOPERATION: 'Clinic Coordination',
  EXTERNAL_IMAGE_SAVED: 'External Image Uploaded', IMAGING_PUBLISHED: 'Image Released to Patient', IMAGING_REVIEWED: 'Image Reviewed by Dentist',
  IMAGING_REVOKED: 'Image Revoked', IMAGING_RETURNED_TO_TECH: 'Returned for Review', IMAGING_RETAKE_AUTHORIZED: 'Retake Authorized',
  IMAGING_QUARANTINED: 'Quarantined Result', FOLLOW_UP_REVIEW: 'Follow-Up Reviewed by Dentist',
  DENTAL_3D_CAPTURED: 'Data Hub Reconstructed 3D 32-Tooth Chart from 2D X-Ray', DENTAL_3D_RELEASED: 'Dentist Verified & Released 3D Dental Chart',
}

export function getEventLabel(code?: string | null, locale: Locale = getLocale()): string {
  if (!code) return ''
  return (locale === 'en' ? eventLabelEn[code] : eventLabel[code]) || code
}

export function localizeUnit(unit?: string | null, locale: Locale = getLocale()): string {
  if (!unit) return ''
  if (locale !== 'en') return unit
  const map: Record<string, string> = {
    盒: 'box', 支: 'tube', 瓶: 'bottle', 套: 'set', 袋: 'pack',
    片: 'tablet', 粒: 'capsule', 颗: 'unit', 次: 'session', 把: 'pc', 卷: 'roll', 副: 'pair',
  }
  return map[unit.trim()] || localizeClinicalText(unit, 'en')
}

export function useLoad<T>(path: string, interval = 0) {
  const [state, setState] = useState<{ path: string; data?: T }>({ path: '' })
  const [error, setError] = useState('')
  const [revision, setRevision] = useState(0)
  useEffect(() => {
    if (!path) {
      setState({ path: '' })
      setError('')
      return
    }
    let live = true
    let latest = 0
    let activeController: AbortController | null = null
    async function load() {
      const current = ++latest
      activeController?.abort()
      const controller = new AbortController()
      activeController = controller
      try {
        const updated = await api<T>(path, 'GET', undefined, controller.signal)
        if (live && current === latest && !controller.signal.aborted) {
          setState({ path, data: updated })
          setError('')
        }
      } catch (reason) {
        if (!live || current !== latest || controller.signal.aborted) return
        if (reason instanceof DOMException && reason.name === 'AbortError') return
        if (reason instanceof ApiError && reason.status === 401) {
          location.replace(path.startsWith('clinic/') ? '/clinic/login' : '/staff/login')
          return
        }
        setError((reason as Error).message)
      }
    }
    void load()
    const timer = interval ? window.setInterval(load, interval) : undefined
    return () => {
      live = false
      activeController?.abort()
      window.clearInterval(timer)
    }
  }, [path, interval, revision])
  const data = state.path === path ? state.data : undefined
  return { data, error, refresh: () => setRevision(value => value + 1) }
}

export function useChange(refresh: () => void) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function run(work: () => Promise<unknown>) {
    setBusy(true); setError('')
    try { await work(); refresh() }
    catch (reason) { setError((reason as Error).message) }
    finally { setBusy(false) }
  }
  function post(path: string, data?: unknown) { return run(() => api(path, 'POST', data)) }
  function record(path: string, kind: string, data: unknown) {
    return post(path + '/actions', { kind, request_id: crypto.randomUUID(), data })
  }
  return { busy, error, run, post, record }
}

export function form(event: FormEvent<HTMLFormElement>) {
  event.preventDefault()
  return new FormData(event.currentTarget)
}

export function Feedback({ value }: { value?: string }) {
  const locale = useLocale()
  return value ? <p className="work-feedback error" role="alert">{locale === 'en' ? localizeClinicalText(value, 'en') : value}</p> : null
}

export function currency(cents: number) { return `¥${(cents / 100).toFixed(2)}` }

export async function uploadStudy(task: string, source: string, file: File, useVision: boolean, modality: string, original?: string) {
  const params = new URLSearchParams({ source_result_id: source, use_vision: String(useVision), observed_modality: modality })
  if (original) params.set('original_for', original)
  await postImage(`/api/imaging/tasks/${task}/studies?${params}`,file,true)
}

export async function postImage(path: string, file: File, employee = false) {
  const response = await fetch(path, {
    method: 'POST', credentials: 'same-origin', headers: { ...headers(employee), 'Content-Type': file.type }, body: file,
  })
  if (!response.ok) {
    const body = await response.json().catch(() => ({}))
    const locale = getLocale()
    const detail = typeof body.detail === 'string' ? body.detail : ''
    throw new Error(
      detail
        ? (locale === 'en' ? localizeClinicalText(detail, 'en') : detail)
        : bi('影像保存失败，请核对文件和检查单', 'Failed to save radiograph. Please verify the file and order.', locale),
    )
  }
}
