import { useEffect, useState, useRef } from 'react'
import { AlertTriangle, BookOpen, CalendarClock, FileHeart, Image as ImageIcon, MessageCircle, ShieldCheck, Sparkles, LogOut, UserRound } from 'lucide-react'
import { useI18n, type Locale } from '../../../../shared/i18n'
import { localizeClinicalText, localizeKnowledgeMeta, localizePersonName } from '../../../../shared/i18nData'
import { api, type Account, ApiError, headers } from '../../lib/api'
import { ReadableText } from '../../components/StaffHeader'
import { DentalTwinStudio } from '@dental/DentalTwinStudio'
import type { PatientReleasedDentalTwin } from '@dental/types'

// --- Merged from ClinicRecordsPage.tsx ---
interface Entry {
  raw_description?: string
  event_type?: string
  description?: string
  encounter_date?: string
}

interface Records {
  summary: string
  summary_alerts: string[]
  events: Entry[]
  reported: Entry[]
  care: {
    doc_title?: string
    section_heading?: string
    content?: string
    citation?: string
    chunk_id?: string
  }[]
}

function parseStructuredSummary(summary: string, locale: Locale): { items: { key: string; value: string; alert: boolean }[]; rest: string[] } {
  const items: { key: string; value: string; alert: boolean }[] = []
  const rest: string[] = []
  const lines = summary
    .split(/\r?\n|[；;]/)
    .map((s) => s.trim())
    .filter(Boolean)
  for (const line of lines) {
    const m = line.match(/^([^：:]{2,18})[：:]\s*(.+)$/)
    if (m) {
      const rawKey = m[1].trim()
      const rawValue = m[2].trim()
      const alert =
        /过敏|禁忌|警示|高危|抗凝|双膦酸|allerg|contra|alert|risk|warfarin|anticoag/i.test(rawKey) ||
        /过敏|禁忌|青霉素|利多卡因|华法林|阿伦膦酸|penicillin|lidocaine|warfarin|allerg|contra/i.test(rawValue)
      items.push({
        key: locale === 'en' ? localizeClinicalText(rawKey, 'en') : rawKey,
        value: locale === 'en' ? localizeClinicalText(rawValue, 'en') : rawValue,
        alert,
      })
    } else {
      rest.push(line)
    }
  }
  return { items, rest }
}

export function ClinicRecordsPage({ account }: { account: Account }) {
  const { locale, bi } = useI18n()
  const [who, setWho] = useState(account.profiles[0]?.patient_uuid || '')
  const [data, setData] = useState<Records>()
  const [twin, setTwin] = useState<PatientReleasedDentalTwin | null>(null)
  const [hint, setHint] = useState('')

  useEffect(() => {
    let active = true
    setData(undefined)
    setTwin(null)
    setHint('')
    if (who) {
      api<Records>('clinic/records?patient_uuid=' + who)
        .then((x) => {
          if (active) setData(x)
        })
        .catch((e) => {
          if (active) setHint(e.message)
        })
      api<PatientReleasedDentalTwin>('clinic/dental-twin?patient_uuid=' + who)
        .then((res) => {
          if (active) setTwin(res)
        })
        .catch(() => {
          if (active) setTwin(null)
        })
    }
    return () => {
      active = false
    }
  }, [who])

  if (!who) {
    return (
      <section className="panel space-y-3">
        <h1 className="!m-0">{bi('我的口腔健康档案', 'My Dental Health Records')}</h1>
        <p className="!m-0 text-slate-600">
          {bi(
            '当前会话暂未绑定中台患者档案，请返回患者登录页直接选择已有档案姓名或填写新客建档。',
            'No Data Hub patient profile is linked to this session yet. Return to sign in to select an existing profile or register.',
          )}
        </p>
        <div className="flex flex-wrap gap-2 pt-1">
          <a className="button primary" href="/clinic/login">
            {bi('前往选择患者档案 / 新客建档', 'Select Profile / New Patient Intake')}
          </a>
          <a className="button" href="/clinic/chat">
            {bi('先咨询 AI 智能客服', 'Ask AI Concierge')}
          </a>
        </div>
      </section>
    )
  }

  const currentProfile = account.profiles.find((p) => p.patient_uuid === who) || account.profiles[0]
  const rawName = currentProfile?.patient_name || account.display_name || ''
  const displayName = rawName ? localizePersonName(rawName, locale) : bi('就诊患者', 'Patient')

  return (
    <div className="space-y-5">
      {/* 顶部现代医疗档案头卡 */}
      <section className="rounded-3xl bg-gradient-to-br from-[#0c2538] via-[#10384b] to-[#0f5b5a] text-white p-6 shadow-xl">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="space-y-1.5">
            <span className="inline-flex items-center gap-1.5 rounded-full bg-white/15 border border-white/25 px-3 py-0.5 text-[12px] font-semibold text-teal-100">
              <ShieldCheck size={13} />
              {bi('已同步数据中台加密脱敏档案', 'Synced with De-Identified Data Hub Profile')}
            </span>
            <h1 className="!text-white !m-0 text-[24px] font-extrabold tracking-tight">
              {displayName} · {bi('口腔健康档案与 3D 牙位', 'Dental Records & 3D Chart')}
            </h1>
            <p className="m-0 text-[13px] text-teal-100/90">
              {bi(
                '实时呈现您的已核验就诊记录、注意事项、术后指引与医生发送的交互式 3D 32 颗牙位图',
                'Live view of your verified visits, clinical alerts, post-op care guides, and dentist-released 3D 32-tooth chart.',
              )}
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {account.profiles.length > 1 && (
              <select
                aria-label={bi('选择就诊人', 'Select patient profile')}
                value={who}
                onChange={(e) => setWho(e.target.value)}
                className="!bg-white/12 !text-white !border-white/30 !min-h-[40px] !py-1.5 !px-3 text-[13px] font-semibold"
              >
                {account.profiles.map((p) => (
                  <option key={p.link_id} value={p.patient_uuid} className="text-slate-900">
                    {p.patient_name
                      ? localizePersonName(p.patient_name, locale)
                      : p.relation_type === 'SELF'
                        ? bi('本人档案', 'My Profile')
                        : bi('受托家人', 'Family Member')}
                  </option>
                ))}
              </select>
            )}
            <a className="button !bg-white !text-teal-900 !border-0 !min-h-[40px]" href="/clinic/chat">
              <MessageCircle size={15} />
              {bi('AI 客服咨询', 'AI Concierge')}
            </a>
            {account.profiles.some((profile) => profile.relation_type === 'SELF') && (
              <a className="button !bg-white/15 !text-white !border-white/30 !min-h-[40px]" href="/clinic/imaging">
                <ImageIcon size={15} />
                {bi('口腔影像', 'Imaging')}
              </a>
            )}
          </div>
        </div>

        {data && (
          <div className="mt-4 pt-4 border-t border-white/15 grid grid-cols-3 gap-2.5 sm:max-w-lg">
            <div className="rounded-xl bg-white/10 px-3 py-2">
              <div className="text-[11px] text-teal-100/85">{bi('已核验记录', 'Verified Visits')}</div>
              <div className="text-[18px] font-extrabold tabular-nums">{data.events.length}</div>
            </div>
            <div className="rounded-xl bg-white/10 px-3 py-2">
              <div className="text-[11px] text-teal-100/85">{bi('健康提醒', 'Clinical Alerts')}</div>
              <div className="text-[18px] font-extrabold tabular-nums">{data.summary_alerts?.length || 0}</div>
            </div>
            <div className="rounded-xl bg-white/10 px-3 py-2">
              <div className="text-[11px] text-teal-100/85">{bi('术后护理指引', 'Care Guides')}</div>
              <div className="text-[18px] font-extrabold tabular-nums">{data.care.length}</div>
            </div>
          </div>
        )}
      </section>

      {/* 医生已核验发送给患者的 3D 32 颗口腔牙位图 */}
      {twin?.released ? (
        <section
          aria-label={bi('我的 3D 口腔牙位档案', 'My 3D Dental Chart')}
          className="panel !border-teal-200/90 bg-gradient-to-b from-[#f3fbf9] to-white space-y-3"
        >
          <DentalTwinStudio mode="patient_view" theme="light" patientViewData={twin} />
        </section>
      ) : (
        <section className="rounded-2xl border border-dashed border-teal-300/80 bg-teal-50/40 px-5 py-4 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-start gap-3">
            <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-teal-600/15 text-teal-700">
              <Sparkles size={18} />
            </span>
            <div>
              <h2 className="!m-0 text-[15px] font-bold text-slate-900">
                {bi('3D 32 颗口腔牙位图待发布', '3D 32-Tooth Chart Pending Release')}
              </h2>
              <p className="m-0 mt-0.5 text-[13px] text-slate-600">
                {bi(
                  '在诊所影像室完成 3D 扫描并经执业医师核验发送后，您的交互式 3D 全口牙位档案将在此自动呈现。',
                  'Once imaging is captured and verified by your attending dentist, your interactive 3D dental chart will appear here.',
                )}
              </p>
            </div>
          </div>
          <a className="button !min-h-[36px] !text-[13px]" href="/clinic/bills">
            {bi('直接就诊 →', 'Start Visit →')}
          </a>
        </section>
      )}

      {data ? (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
          {/* 左侧主栏：核心摘要 + 就诊时间轴 */}
          <div className="lg:col-span-7 space-y-5">
            {data.summary &&
              (() => {
                const parsed = parseStructuredSummary(data.summary, locale)
                return (
                  <section className="panel !p-5 space-y-3">
                    <h2 className="!mt-0 flex items-center gap-2 text-[16px]">
                      <FileHeart size={18} className="text-teal-600" />
                      <span>{bi('核心健康摘要', 'Clinical Health Summary')}</span>
                    </h2>
                    {parsed.items.length > 0 && (
                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                        {parsed.items.map((item, idx) => (
                          <div
                            key={`${item.key}-${idx}`}
                            className={
                              item.alert
                                ? 'rounded-xl border border-amber-300/90 bg-amber-50/90 px-3.5 py-2.5 text-amber-950'
                                : 'rounded-xl border border-teal-200/80 bg-[#f4faf9] px-3.5 py-2.5 text-slate-800'
                            }
                          >
                            <div className="flex items-center gap-1.5 text-[12px] font-semibold opacity-80">
                              {item.alert && <AlertTriangle size={13} className="text-amber-700 shrink-0" aria-hidden="true" />}
                              <span>{item.key}</span>
                            </div>
                            <div className="mt-0.5 text-[14px] font-bold break-words">{item.value}</div>
                          </div>
                        ))}
                      </div>
                    )}
                    {(parsed.rest.length > 0 || parsed.items.length === 0) && (
                      <div className="rounded-xl bg-[#f4faf9] border border-teal-100 p-4 text-[14px] text-slate-800">
                        <ReadableText text={parsed.items.length > 0 ? parsed.rest.join('\n') : data.summary} />
                      </div>
                    )}
                  </section>
                )
              })()}

            <section className="panel !p-5 space-y-3">
              <div className="flex items-center justify-between">
                <h2 className="!m-0 flex items-center gap-2 text-[16px]">
                  <CalendarClock size={18} className="text-teal-600" />
                  <span>{bi('已核验就诊时间轴', 'Verified Clinical Timeline')}</span>
                </h2>
                <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-[12px] font-semibold text-slate-600">
                  {bi(`共 ${data.events.length} 条`, `${data.events.length} record(s)`)}
                </span>
              </div>

              {!data.events.length ? (
                <p className="text-[13px] text-slate-500 py-4 text-center bg-slate-50 rounded-xl">
                  {bi('暂无已核验的就诊记录', 'No verified clinical visits yet.')}
                </p>
              ) : (
                <ol className="relative border-l-2 border-teal-200 ml-2.5 pl-5 space-y-4 list-none">
                  {data.events.map((x, i) => (
                    <li key={i} className="relative">
                      <span className="absolute -left-[27px] top-1.5 h-3 w-3 rounded-full bg-teal-600 ring-4 ring-teal-50" />
                      <div className="rounded-xl border border-slate-200/90 bg-white p-3.5 shadow-xs">
                        <div className="flex items-center justify-between gap-2 mb-1">
                          <span className="font-mono text-[12px] font-bold text-teal-700">
                            {x.encounter_date || bi('近期记录', 'Recent Record')}
                          </span>
                          <span className="rounded-full bg-emerald-50 border border-emerald-200 px-2 py-0.5 text-[11px] font-semibold text-emerald-700">
                            {bi('医师已核验', 'Verified by Dentist')}
                          </span>
                        </div>
                        <ReadableText text={x.raw_description || x.description || ''} />
                      </div>
                    </li>
                  ))}
                </ol>
              )}
            </section>
          </div>

          {/* 右侧辅栏：重点警示 + 患者自述 + 术后护理指引 */}
          <div className="lg:col-span-5 space-y-5">
            {!!data.summary_alerts?.length && (
              <section className="record-alert !m-0 space-y-2">
                <h2 className="!m-0 flex items-center gap-2 text-[15px] text-amber-900">
                  <AlertTriangle size={17} className="text-amber-600" />
                  <span>{bi('需重点关注的健康提醒', 'Important Clinical Alerts')}</span>
                </h2>
                <div className="space-y-1.5 text-[13px]">
                  {data.summary_alerts.map((alert, index) => (
                    <div key={index} className="rounded-lg bg-white/80 border border-amber-200/80 px-3 py-2">
                      <ReadableText text={alert} />
                    </div>
                  ))}
                </div>
              </section>
            )}

            {!!data.reported.length && (
              <section className="panel !p-5 space-y-2.5 border-amber-200/80 bg-amber-50/30">
                <div className="flex items-center justify-between gap-2">
                  <h2 className="!m-0 text-[15px]">{bi('我的建档与自述记录', 'My Intake & Self-Reported Notes')}</h2>
                  <span className="record-badge">{bi('已同步供接诊医师参考', 'Synced for Dentist Review')}</span>
                </div>
                <div className="space-y-2 text-[13px]">
                  {data.reported.map((x, i) => (
                    <div key={i} className="rounded-xl border border-amber-200/70 bg-white p-3">
                      <ReadableText text={x.raw_description || x.description || ''} />
                    </div>
                  ))}
                </div>
              </section>
            )}

            <section className="panel !p-5 space-y-2.5">
              <h2 className="!m-0 flex items-center gap-2 text-[15px]">
                <BookOpen size={17} className="text-teal-600" />
                <span>{bi('个体化术后与口腔护理指引', 'Personalized Post-Op & Oral Care Guides')}</span>
              </h2>
              {data.care.length ? (
                data.care.map((x, i) => {
                  const meta = localizeKnowledgeMeta(x, locale)
                  return (
                    <details className="care-card" key={x.chunk_id || i}>
                      <summary>{meta.section || meta.title || bi('护理指引', 'Care Guide')}</summary>
                      <ReadableText text={meta.content || ''} repeatedHeading={meta.section || undefined} />
                    </details>
                  )
                })
              ) : (
                <p className="text-[13px] text-slate-500">
                  {bi(
                    '暂无与已核验处置关联的护理指引。有口腔护理疑问时可随时',
                    'No care guides linked to verified procedures yet. For any oral care questions, ',
                  )}
                  <a className="text-teal-700 font-semibold" href="/clinic/chat">
                    {bi('咨询 AI 客服', 'ask our AI Concierge')}
                  </a>
                  {bi('。', '.')}
                </p>
              )}
            </section>
          </div>
        </div>
      ) : (
        <section className="panel text-center py-8">
          <p role="status" className="text-slate-600 m-0">
            {hint ? localizeClinicalText(hint, locale) : bi('正在从数据中台同步您的完整档案…', 'Syncing your complete dental records from Data Hub…')}
          </p>
        </section>
      )}
    </div>
  )
}

// --- Merged from ClinicAccountPage.tsx ---
export function ClinicAccountPage({ account }: { account: Account }) {
  const { locale, bi } = useI18n()
  const [hint, setHint] = useState('')
  const [devices, setDevices] = useState<{ current: boolean; issued: number }[]>([])
  const [deviceBusy, setDeviceBusy] = useState(false)

  useEffect(() => {
    api<typeof devices>('clinic/auth/devices')
      .then(setDevices)
      .catch((e) => setHint(e.message))
  }, [])

  async function revokeDevices() {
    setDeviceBusy(true)
    setHint('')
    try {
      const result = await api<{ message: string }>('clinic/auth/devices/revoke-others', 'POST')
      setDevices(await api<typeof devices>('clinic/auth/devices'))
      setHint(result.message)
    } catch (error) {
      setHint((error as Error).message)
    } finally {
      setDeviceBusy(false)
    }
  }

  const primaryProfile = account.profiles.find((p) => p.relation_type === 'SELF') || account.profiles[0]
  const rawName = account.display_name || primaryProfile?.patient_name || ''
  const displayName = rawName ? localizePersonName(rawName, locale) : bi('就诊患者', 'Patient')

  return (
    <section className="panel space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-4 border-b border-slate-200 pb-4">
        <div className="flex items-center gap-3.5">
          <span className="flex h-12 w-12 items-center justify-center rounded-2xl bg-gradient-to-br from-teal-600 to-teal-700 text-white shadow-md">
            <UserRound size={24} aria-hidden="true" />
          </span>
          <div>
            <h1 className="!m-0 text-[22px] font-extrabold text-slate-900">{displayName}</h1>
            <p className="!m-0 mt-1 text-[13px] text-slate-500 flex flex-wrap items-center gap-2">
              {account.phone_masked && (
                <span>
                  {bi('手机号：', 'Mobile: ')}
                  {account.phone_masked}
                </span>
              )}
              <span className="inline-flex items-center gap-1 rounded-full bg-teal-50 border border-teal-200 px-2.5 py-0.5 text-[12px] font-semibold text-teal-800">
                <ShieldCheck size={13} aria-hidden="true" />
                {primaryProfile
                  ? bi('已同步数据中台个人档案', 'Synced with Data Hub Profile')
                  : bi('暂未绑定中台档案', 'No Linked Data Hub Profile')}
              </span>
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <a className="button" href="/clinic/records">
            <FileHeart size={15} aria-hidden="true" />
            {bi('查看我的 3D 口腔档案', 'My 3D Dental Records')}
          </a>
          <a className="button" href="/clinic/chat">
            <MessageCircle size={15} aria-hidden="true" />
            {bi('AI 智能客服', 'AI Concierge')}
          </a>
          <button
            type="button"
            className="primary"
            onClick={() =>
              api('clinic/auth/logout', 'POST')
                .then(() => location.assign('/clinic/login'))
                .catch((e) => setHint(e.message))
            }
          >
            <LogOut size={15} aria-hidden="true" />
            {bi('切换患者 / 退出登录', 'Switch Patient / Sign Out')}
          </button>
        </div>
      </div>

      {devices.length > 0 && (
        <div className="rounded-2xl border border-slate-200 bg-slate-50/70 p-4 space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="!m-0 text-[15px] font-bold text-slate-800">{bi('当前活跃登录', 'Active Sessions')}</h2>
            {devices.some((device) => !device.current) && (
              <button type="button" disabled={deviceBusy} onClick={() => void revokeDevices()}>
                {deviceBusy ? bi('正在下线…', 'Signing out…') : bi('下线其他设备', 'Sign Out Other Devices')}
              </button>
            )}
          </div>
          <div className="space-y-1 text-[13px] text-slate-600">
            {devices.map((d, i) => (
              <p key={i} className="!m-0">
                {d.current ? bi('当前设备', 'This Device') : bi('其他设备', 'Other Device')} ·{' '}
                {bi('登录于 ', 'Signed in ')}
                {new Date(d.issued * 1000).toLocaleString(locale === 'en' ? 'en-US' : 'zh-CN', { hour12: false })}
              </p>
            ))}
          </div>
        </div>
      )}

      {hint && (
        <p role="status" className="!m-0 text-[13px] text-teal-800 bg-teal-50 border border-teal-200 rounded-xl px-3.5 py-2">
          {localizeClinicalText(hint, locale)}
        </p>
      )}
    </section>
  )
}

// --- Merged from ImagingPage.tsx ---
interface ImagingEncounter {
  thread_id: string
  patient_ref: string
  status: string
  updated_at: string
}

interface PatientImageAsset {
  simulated?: boolean
  asset_id: string
  thread_id: string
  patient_ref: string
  modality: string
  width: number
  height: number
  byte_size: number
  description: string
  status: 'PENDING_REVIEW' | 'REVIEWED' | 'REJECTED' | 'RELEASED' | 'REVOKED' | 'ORIGINAL_UPLOADED' | 'RETAKE_REQUIRED'
  review_note?: string | null
  uploader_role: 'PATIENT' | 'IMAGING' | 'DOCTOR'
  created_at: string
}

const IMG_STATUS_ZH: Record<PatientImageAsset['status'], string> = {
  PENDING_REVIEW: '待医生复核', REVIEWED: '已复核', REJECTED: '已退回', RELEASED: '已发送给患者',
  REVOKED: '已撤回', ORIGINAL_UPLOADED: '已补传原片', RETAKE_REQUIRED: '需重拍',
}
const IMG_STATUS_EN: Record<PatientImageAsset['status'], string> = {
  PENDING_REVIEW: 'Pending Review', REVIEWED: 'Reviewed', REJECTED: 'Returned', RELEASED: 'Released to Patient',
  REVOKED: 'Revoked', ORIGINAL_UPLOADED: 'Original Uploaded', RETAKE_REQUIRED: 'Retake Required',
}
const IMG_MODES_ZH: Record<string, string> = { PHOTO: '口腔照片', PANORAMIC: '全景片', PERIAPICAL: '根尖片', OTHER: '其他图像' }
const IMG_MODES_EN: Record<string, string> = { PHOTO: 'Oral Photo', PANORAMIC: 'Panoramic X-Ray', PERIAPICAL: 'Periapical X-Ray', OTHER: 'Other Image' }

export function ImagingPage({ patientView: _patientView = true }: { patientView?: boolean }) {
  const { locale, isEn, bi } = useI18n()
  const [encounters, setEncounters] = useState<ImagingEncounter[]>([])
  const [selected, setSelected] = useState('')
  const [items, setItems] = useState<PatientImageAsset[]>([])
  const [file, setFile] = useState<File>()
  const [modality, setModality] = useState('PHOTO')
  const [busy, setBusy] = useState(false)
  const [loading, setLoading] = useState(true)
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  const fileInput = useRef<HTMLInputElement>(null)
  const locText = (raw?: string | null) => (raw ? (isEn ? localizeClinicalText(raw, 'en') : raw) : '')
  const modeLabel = (m: string) => (isEn ? IMG_MODES_EN[m] : IMG_MODES_ZH[m]) || m

  useEffect(() => {
    let active = true
    Promise.all([api<ImagingEncounter[]>('clinic/imaging/encounters'), api<PatientImageAsset[]>('clinic/imaging')])
      .then(([rows, list]) => {
        if (!active) return
        setEncounters(rows)
        setSelected(rows[0]?.thread_id ?? '')
        setItems(list)
      })
      .catch((reason: Error) => {
        if (!active) return
        if (reason instanceof ApiError && reason.status === 401) { location.replace('/clinic/login'); return }
        setError(reason.message)
      })
      .finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [])

  return (
    <section className="image-workspace image-patient">
      <section className="work-panel image-controls">
        <div>
          <h1>{bi('我的影像', 'My Dental Imaging')}</h1>
          <p>{bi('查看诊所发送的影像，或向接诊医生上传照片。', 'View clinic-released radiographs or upload photos for your attending dentist.')}</p>
        </div>
        {!selected && <a className="button" href="/clinic/encounters?upload=1">{bi('前往就诊上传外院影像', 'Go to Visits to Upload External Imaging')}</a>}
        {!!encounters.length && (
          <label>
            {bi('关联就诊', 'Linked Encounter')}
            <select disabled={busy} value={selected} onChange={(e) => setSelected(e.target.value)}>
              {encounters.map((row) => (
                <option key={row.thread_id} value={row.thread_id}>{localizePersonName(row.patient_ref, locale)}</option>
              ))}
            </select>
          </label>
        )}
        {!!selected && (
          <form className="image-upload" onSubmit={async (event) => {
            event.preventDefault()
            if (!file || !selected) return
            const formEl = event.currentTarget
            setError(''); setNotice(''); setBusy(true)
            try {
              const q = new URLSearchParams({ thread_id: selected, modality })
              const res = await fetch(`/api/clinic/imaging?${q}`, {
                method: 'POST', credentials: 'same-origin', body: file,
                headers: { ...headers(false), 'Content-Type': file.type },
              })
              if (!res.ok) {
                const body = await res.json().catch(() => ({}))
                throw new ApiError(res.status, typeof body.detail === 'string' ? body.detail : bi('图片上传失败，请重试。', 'Image upload failed.'))
              }
              const item = (await res.json()) as PatientImageAsset
              setItems((rows) => [item, ...rows.filter((r) => r.asset_id !== item.asset_id)])
              setFile(undefined); formEl.reset()
              setNotice(bi('图片已接收，文字说明已保存。', 'Image received and description saved.'))
            } catch (reason) { setError((reason as Error).message) }
            finally { setBusy(false) }
          }}>
            <label>
              {bi('图片类型', 'Image Type')}
              <select value={modality} onChange={(e) => setModality(e.target.value)}>
                {Object.entries(isEn ? IMG_MODES_EN : IMG_MODES_ZH).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
              </select>
            </label>
            <div className="image-file">
              <span>{bi('图片文件', 'Image File')}</span>
              <div>
                <button type="button" disabled={busy} onClick={() => fileInput.current?.click()}>{bi('选择图片', 'Choose File')}</button>
                <span title={file?.name}>{file?.name ?? bi('未选择', 'No file chosen')}</span>
              </div>
              <input ref={fileInput} type="file" accept="image/jpeg,image/png" onChange={(e) => setFile(e.target.files?.[0])} hidden />
            </div>
            <button className="primary" disabled={busy || !file}>{busy ? bi('正在处理', 'Processing…') : bi('上传并整理', 'Upload & Process')}</button>
          </form>
        )}
      </section>
      {error && <p className="work-feedback error" role="alert">{locText(error)}</p>}
      {notice && <p className="work-feedback" role="status">{locText(notice)}</p>}
      {loading && !error && <p role="status">{bi('正在读取影像', 'Loading imaging records…')}</p>}
      {!items.length && !error && !loading && (
        <section className="panel"><p>{bi('暂无关联影像。您可在进行中的就诊中补充外院片。', 'No linked images yet. You can upload external radiographs during an active visit.')}</p></section>
      )}
      <div className="image-list">
        {items.map((image) => {
          const fileUrl = `/api/clinic/imaging/${image.asset_id}/file`
          const title = modeLabel(image.modality)
          return (
            <article className="image-entry" key={image.asset_id}>
              <div className="image-media">
                {image.status !== 'REVOKED' && <img src={fileUrl} alt={`${title} preview`} loading="lazy" />}
              </div>
              <div className="image-detail">
                <div className="image-line">
                  <strong>{title}</strong>
                  <span className={`image-chip ${image.status}`}>{isEn ? IMG_STATUS_EN[image.status] : IMG_STATUS_ZH[image.status]}</span>
                </div>
                <p className="image-meta">{image.simulated ? bi('影像 AI Agent', 'Imaging AI Agent') : image.uploader_role === 'PATIENT' ? bi('患者上传', 'Uploaded by Patient') : bi('诊所影像', 'Clinic Imaging')} · {image.width}×{image.height}</p>
                <p className="image-description">{locText(image.description)}</p>
                {!image.simulated && image.review_note && <p className="image-review-note">{bi('医生复核', 'Dentist Review')} · {locText(image.review_note)}</p>}
                {image.status !== 'REVOKED' && <div className="image-actions"><a href={fileUrl} download className="button">{bi('下载图片', 'Download')}</a></div>}
              </div>
            </article>
          )
        })}
      </div>
    </section>
  )
}
