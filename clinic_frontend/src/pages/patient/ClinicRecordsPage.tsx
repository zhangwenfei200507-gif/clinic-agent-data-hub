import { useEffect, useState } from 'react'
import { AlertTriangle, BookOpen, CalendarClock, FileHeart, Image as ImageIcon, MessageCircle, ShieldCheck, Sparkles } from 'lucide-react'
import { api, type Account } from '../../lib/api'
import { ReadableText } from '../../components/ReadableText'
import { DentalTwinStudio } from '@dental/DentalTwinStudio'
import type { PatientReleasedDentalTwin } from '@dental/types'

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

function parseStructuredSummary(summary: string): { items: { key: string; value: string; alert: boolean }[]; rest: string[] } {
  const items: { key: string; value: string; alert: boolean }[] = []
  const rest: string[] = []
  const lines = summary
    .split(/\r?\n|[；;]/)
    .map((s) => s.trim())
    .filter(Boolean)
  for (const line of lines) {
    const m = line.match(/^([^：:]{2,10})[：:]\s*(.+)$/)
    if (m) {
      const key = m[1].trim()
      const value = m[2].trim()
      const alert = /过敏|禁忌|警示|高危|抗凝|双膦酸/.test(key) || /过敏|禁忌|青霉素|利多卡因|华法林|阿伦膦酸/.test(value)
      items.push({ key, value, alert })
    } else {
      rest.push(line)
    }
  }
  return { items, rest }
}

export function ClinicRecordsPage({ account }: { account: Account }) {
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
        <h1 className="!m-0">我的口腔健康档案</h1>
        <p className="!m-0 text-slate-600">当前会话暂未绑定中台患者档案，请返回患者登录页直接选择已有档案姓名或填写新客建档。</p>
        <div className="flex flex-wrap gap-2 pt-1">
          <a className="button primary" href="/clinic/login">前往选择患者档案 / 新客建档</a>
          <a className="button" href="/clinic/chat">先咨询 AI 智能客服</a>
        </div>
      </section>
    )
  }

  const currentProfile = account.profiles.find((p) => p.patient_uuid === who) || account.profiles[0]
  const displayName = currentProfile?.patient_name || account.display_name || '就诊患者'

  return (
    <div className="space-y-5">
      {/* 顶部现代医疗档案头卡 */}
      <section className="rounded-3xl bg-gradient-to-br from-[#0c2538] via-[#10384b] to-[#0f5b5a] text-white p-6 shadow-xl">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="space-y-1.5">
            <span className="inline-flex items-center gap-1.5 rounded-full bg-white/15 border border-white/25 px-3 py-0.5 text-[12px] font-semibold text-teal-100">
              <ShieldCheck size={13} />
              已同步数据中台加密脱敏档案
            </span>
            <h1 className="!text-white !m-0 text-[24px] font-extrabold tracking-tight">
              {displayName} · 口腔健康档案与 3D 牙位
            </h1>
            <p className="m-0 text-[13px] text-teal-100/90">
              实时呈现您的已核验就诊记录、注意事项、术后指引与医生发送的交互式 3D 32 颗牙位图
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {account.profiles.length > 1 && (
              <select
                aria-label="选择就诊人"
                value={who}
                onChange={(e) => setWho(e.target.value)}
                className="!bg-white/12 !text-white !border-white/30 !min-h-[40px] !py-1.5 !px-3 text-[13px] font-semibold"
              >
                {account.profiles.map((p) => (
                  <option key={p.link_id} value={p.patient_uuid} className="text-slate-900">
                    {p.patient_name || (p.relation_type === 'SELF' ? '本人档案' : '受托家人')}
                  </option>
                ))}
              </select>
            )}
            <a className="button !bg-white !text-teal-900 !border-0 !min-h-[40px]" href="/clinic/chat">
              <MessageCircle size={15} />
              AI 客服咨询
            </a>
            {account.profiles.some((profile) => profile.relation_type === 'SELF') && (
              <a className="button !bg-white/15 !text-white !border-white/30 !min-h-[40px]" href="/clinic/imaging">
                <ImageIcon size={15} />
                口腔影像
              </a>
            )}
          </div>
        </div>

        {data && (
          <div className="mt-4 pt-4 border-t border-white/15 grid grid-cols-3 gap-2.5 sm:max-w-lg">
            <div className="rounded-xl bg-white/10 px-3 py-2">
              <div className="text-[11px] text-teal-100/85">已核验记录</div>
              <div className="text-[18px] font-extrabold tabular-nums">{data.events.length}</div>
            </div>
            <div className="rounded-xl bg-white/10 px-3 py-2">
              <div className="text-[11px] text-teal-100/85">健康提醒</div>
              <div className="text-[18px] font-extrabold tabular-nums">{data.summary_alerts?.length || 0}</div>
            </div>
            <div className="rounded-xl bg-white/10 px-3 py-2">
              <div className="text-[11px] text-teal-100/85">术后护理指引</div>
              <div className="text-[18px] font-extrabold tabular-nums">{data.care.length}</div>
            </div>
          </div>
        )}
      </section>

      {/* 医生已核验发送给患者的 3D 32 颗口腔牙位图 */}
      {twin?.released ? (
        <section
          aria-label="我的 3D 口腔牙位档案"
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
              <h2 className="!m-0 text-[15px] font-bold text-slate-900">3D 32 颗口腔牙位图待发布</h2>
              <p className="m-0 mt-0.5 text-[13px] text-slate-600">
                在诊所影像室完成 3D 扫描并经执业医师核验发送后，您的交互式 3D 全口牙位档案将在此自动呈现。
              </p>
            </div>
          </div>
          <a className="button !min-h-[36px] !text-[13px]" href="/clinic/bills">
            直接就诊 →
          </a>
        </section>
      )}

      {data ? (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
          {/* 左侧主栏：核心摘要 + 就诊时间轴 */}
          <div className="lg:col-span-7 space-y-5">
            {data.summary && (() => {
              const parsed = parseStructuredSummary(data.summary)
              return (
                <section className="panel !p-5 space-y-3">
                  <h2 className="!mt-0 flex items-center gap-2 text-[16px]">
                    <FileHeart size={18} className="text-teal-600" />
                    <span>核心健康摘要</span>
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
                  <span>已核验就诊时间轴</span>
                </h2>
                <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-[12px] font-semibold text-slate-600">
                  共 {data.events.length} 条
                </span>
              </div>

              {!data.events.length ? (
                <p className="text-[13px] text-slate-500 py-4 text-center bg-slate-50 rounded-xl">
                  暂无已核验的就诊记录
                </p>
              ) : (
                <ol className="relative border-l-2 border-teal-200 ml-2.5 pl-5 space-y-4 list-none">
                  {data.events.map((x, i) => (
                    <li key={i} className="relative">
                      <span className="absolute -left-[27px] top-1.5 h-3 w-3 rounded-full bg-teal-600 ring-4 ring-teal-50" />
                      <div className="rounded-xl border border-slate-200/90 bg-white p-3.5 shadow-xs">
                        <div className="flex items-center justify-between gap-2 mb-1">
                          <span className="font-mono text-[12px] font-bold text-teal-700">
                            {x.encounter_date || '近期记录'}
                          </span>
                          <span className="rounded-full bg-emerald-50 border border-emerald-200 px-2 py-0.5 text-[11px] font-semibold text-emerald-700">
                            医师已核验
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
                  <span>需重点关注的健康提醒</span>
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
                  <h2 className="!m-0 text-[15px]">我的建档与自述记录</h2>
                  <span className="record-badge">已同步供接诊医师参考</span>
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
                <span>个体化术后与口腔护理指引</span>
              </h2>
              {data.care.length ? (
                data.care.map((x, i) => (
                  <details className="care-card" key={x.chunk_id || i}>
                    <summary>{x.section_heading || x.doc_title || '护理指引'}</summary>
                    <ReadableText text={x.content || ''} repeatedHeading={x.section_heading} />
                  </details>
                ))
              ) : (
                <p className="text-[13px] text-slate-500">
                  暂无与已核验处置关联的护理指引。有口腔护理疑问时可随时<a className="text-teal-700 font-semibold" href="/clinic/chat">咨询 AI 客服</a>。
                </p>
              )}
            </section>
          </div>
        </div>
      ) : (
        <section className="panel text-center py-8">
          <p role="status" className="text-slate-600 m-0">
            {hint || '正在从数据中台同步您的完整档案…'}
          </p>
        </section>
      )}
    </div>
  )
}
