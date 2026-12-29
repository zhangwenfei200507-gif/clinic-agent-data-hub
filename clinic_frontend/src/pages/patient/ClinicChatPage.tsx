import { useCallback, useEffect, useLayoutEffect, useState, useRef } from 'react'
import { Bot, CalendarDays, CheckCircle2, ChevronDown, Send, ShieldCheck, Sparkles, Stethoscope } from 'lucide-react'
import { bi as biStatic, getLocale, useI18n, type Locale } from '../../../../shared/i18n'
import { localizeClinicalText } from '../../../../shared/i18nData'
import { api, headers, isSmsPhone, normalizeSmsPhone, type Account } from '../../lib/api'
import { ReadableText } from '../../components/StaffHeader'

interface Card {
  kind: string
  asset_id?: string
  item_name?: string
  effective_price?: number
  standard_price?: number
  available_stock?: number
  procedure_type?: string
  reasons?: { message: string }[]
  slots?: { date: string; doctor_name: string; start_time: string }[]
}

export interface Msg {
  message_id: string
  sender_type: string
  sender_id?: string
  automatic?: boolean
  content: string
  structured_cards: Card[]
}

export const names: Record<string, string> = {
  PATIENT: '我',
  REAL_DOCTOR: '主治医生',
  AI_CUSTOMER_SERVICE: 'AI 智能客服',
  SYSTEM: '诊所进度通知',
}

const namesEn: Record<string, string> = {
  PATIENT: 'Me',
  REAL_DOCTOR: 'Attending Dentist',
  AI_CUSTOMER_SERVICE: 'AI Dental Concierge',
  SYSTEM: 'Clinic Status Notice',
}

const systemNames: Record<string, string> = {
  CLINIC_FRONT_DESK_AGENT: 'AI 分诊与派单助手',
}

const systemNamesEn: Record<string, string> = {
  CLINIC_FRONT_DESK_AGENT: 'AI Triage & Dispatch Assistant',
}

export const states: Record<string, string> = {
  AI_ACTIVE: 'AI 智能客服在线',
  HANDOFF_REQUESTED: '已同步档案给执业医师 · 候诊中',
  DOCTOR_ACTIVE: '执业医师正在接诊',
  RESOLVED: '本次咨询已结案',
}

const statesEn: Record<string, string> = {
  AI_ACTIVE: 'AI Concierge Online',
  HANDOFF_REQUESTED: 'Synced to Dentist · Waiting',
  DOCTOR_ACTIVE: 'Attending Dentist Active',
  RESOLVED: 'Consultation Closed',
}

function getThreadStateLabel(status: string, locale: Locale): string {
  return (locale === 'en' ? statesEn[status] : states[status]) || biStatic('正在连接', 'Connecting…', locale)
}

export function Transcript({
  messages,
  viewerRole = 'PATIENT',
  doctorName,
}: {
  messages: Msg[]
  consultThreadId?: string
  viewerRole?: 'PATIENT' | 'DOCTOR'
  doctorName?: string
}) {
  const { locale, isEn, bi } = useI18n()
  const activeNames = isEn ? namesEn : names
  const activeSystemNames = isEn ? systemNamesEn : systemNames

  return (
    <div className="transcript" aria-live="polite">
      {messages.map((m) => {
        const senderLabel =
          m.sender_type === 'SYSTEM'
            ? activeSystemNames[m.sender_id ?? ''] ?? activeNames.SYSTEM
            : viewerRole === 'DOCTOR'
              ? m.sender_type === 'PATIENT'
                ? bi('患者', 'Patient')
                : m.sender_type === 'REAL_DOCTOR'
                  ? m.automatic ? bi('主治医生 · 自动回复', 'Dentist · Automated') : bi('主治医生（我）', 'Attending Dentist (Me)')
                  : activeNames[m.sender_type] || m.sender_type
              : activeNames[m.sender_type] || m.sender_type
        return (
          <article className={'message ' + m.sender_type} key={m.message_id}>
            <strong>
              {m.sender_type === 'AI_CUSTOMER_SERVICE' && <Bot size={14} aria-hidden="true" />}
              {m.sender_type === 'REAL_DOCTOR' && <Stethoscope size={14} aria-hidden="true" />}
              {m.sender_type === 'REAL_DOCTOR' && doctorName ? doctorName.split('（')[0] + bi('医生', '') : senderLabel}
              {viewerRole === 'PATIENT' && m.automatic && <small>{bi('自动回复', 'Automated')}</small>}
            </strong>

            {m.sender_type === 'AI_CUSTOMER_SERVICE' || (m.sender_type === 'REAL_DOCTOR' && !isEn) ? (
              <ReadableText text={m.content} />
            ) : (
              <p className="m-0">{isEn ? localizeClinicalText(m.content, 'en') : m.content}</p>
            )}

            {m.structured_cards.map((c, i) => (
              <div className="quote" key={i}>
                {c.kind === 'demo_image' && c.asset_id && /^[a-f0-9-]{36}$/i.test(c.asset_id) ? (
                  <a href={`/api/${viewerRole === 'PATIENT' ? 'clinic/imaging' : 'imaging/items'}/${c.asset_id}/file`}
                     target="_blank" rel="noreferrer" className="block">
                    <img className="w-full rounded-lg" alt={bi('全景示意图', 'Illustrative panorama')}
                         src={`/api/${viewerRole === 'PATIENT' ? 'clinic/imaging' : 'imaging/items'}/${c.asset_id}/file`} />
                    <small>{bi('查看全景示意图 · 非真实检查', 'View simulation · Not a diagnostic image')}</small>
                  </a>
                ) : c.kind === 'pricing' ? (
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <div className="font-bold text-[14px] text-slate-900">
                        {localizeClinicalText(c.item_name, locale)}
                      </div>
                      <div className="flex items-baseline gap-2 mt-1">
                        <span className="text-[17px] font-extrabold text-teal-700 tabular-nums">
                          ¥{c.effective_price}
                        </span>
                        {c.standard_price != null && c.standard_price !== c.effective_price && (
                          <span className="text-[12px] text-slate-600 line-through tabular-nums">
                            ¥{c.standard_price}
                          </span>
                        )}
                      </div>
                    </div>
                    <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-50 border border-emerald-200 px-2.5 py-1 text-[12px] font-semibold text-emerald-700">
                      <span className="h-2 w-2 rounded-full bg-emerald-500" />
                      {c.available_stock == null
                        ? bi('以就诊报价为准', 'Subject to in-clinic quote')
                        : bi(`门店实时余量 ${c.available_stock}`, `In stock: ${c.available_stock}`)}
                    </span>
                  </div>
                ) : (
                  <div className="space-y-2">
                    {c.reasons?.map((x) => (
                      <p key={x.message} className="m-0 text-[13px] text-amber-800">
                        {localizeClinicalText(x.message, locale)}
                      </p>
                    ))}
                  </div>
                )}
              </div>
            ))}

            {m.sender_type === 'AI_CUSTOMER_SERVICE' && (
              <small>
                <ShieldCheck size={12} className="inline mr-1 -mt-0.5 text-teal-600" />
                {bi(
                  'AI 客服协助查询，费用以已执行项目和账单为准。',
                  'AI concierge assists with inquiries; final charges follow completed procedures and billing.',
                )}
              </small>
            )}
          </article>
        )
      })}
    </div>
  )
}

interface ConsultThread {
  thread_id: string
  status: string
}
interface OutgoingMessage {
  clientId: string
  text: string
}
interface FailedMessage extends OutgoingMessage {
  problem: string
}

export function ClinicChatPage({ account, initialMessage = '' }: { account: Account; initialMessage?: string }) {
  const { locale, isEn, bi } = useI18n()
  const [id, setId] = useState('')
  const [status, setStatus] = useState('')
  const [msgs, setMsgs] = useState<Msg[]>([])
  const [threads, setThreads] = useState<ConsultThread[]>([])
  const [message, setMessage] = useState(initialMessage)
  const [hint, setHint] = useState('')
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState<FailedMessage>()
  const pending = useRef(initialMessage)
  const [attending, setAttending] = useState<{ name?: string; automatic?: boolean }>({})
  const currentThread = useRef('')
  const actionPending = useRef(false)
  const historyRequest = useRef(0)
  const appliedHistory = useRef(0)
  const chatScroll = useRef<HTMLDivElement>(null)
  const newConsultDialog = useRef<HTMLDialogElement>(null)
  const [dialogOpen, setDialogOpen] = useState(false)
  useEffect(() => { if (dialogOpen) newConsultDialog.current?.showModal() }, [dialogOpen])
  const followLatest = useRef(true)
  const lastMessage = msgs.at(-1)?.message_id
  const [intake, setIntake] = useState(false)
  const [fullName, setFullName] = useState('')
  const [phone, setPhone] = useState('')
  const [chief, setChief] = useState('')
  const [hasProfile, setHasProfile] = useState(account.profiles.some((profile) => profile.relation_type === 'SELF'))
  const [intakeBusy, setIntakeBusy] = useState(false)

  const activateThread = useCallback((thread: ConsultThread) => {
    followLatest.current = true
    currentThread.current = thread.thread_id
    setId(thread.thread_id)
    setStatus(thread.status)
    setAttending({})
    setMsgs([])
    setFailure(undefined)
    setHint('')
  }, [])

  useLayoutEffect(() => {
    const view = chatScroll.current
    if (view && followLatest.current) view.scrollTop = view.scrollHeight
  }, [lastMessage])

  const applyStatus = useCallback((threadId: string, nextStatus: string) => {
    if (currentThread.current !== threadId) return
    setStatus(nextStatus)
    setThreads((previous) =>
      previous.map((thread) =>
        thread.thread_id === threadId && thread.status !== nextStatus ? { ...thread, status: nextStatus } : thread,
      ),
    )
  }, [])

  const refresh = useCallback(
    async (threadId: string) => {
      const request = ++historyRequest.current
      try {
        const history = await api<{ status: string; messages: Msg[]; doctor_name?: string; automatic?: boolean }>('clinic/threads/' + threadId + '/messages')
        if (currentThread.current !== threadId || request < appliedHistory.current) return
        appliedHistory.current = request
        applyStatus(threadId, history.status)
        setAttending({ name: history.doctor_name, automatic: history.automatic })
        setMsgs(history.messages)
      } catch (error) {
        if (currentThread.current === threadId && request >= appliedHistory.current) setHint((error as Error).message)
      }
    },
    [applyStatus],
  )

  const send = useCallback(
    async (threadId: string, outgoing: OutgoingMessage) => {
      if (actionPending.current || currentThread.current !== threadId) return
      actionPending.current = true
      setFailure(undefined)
      setBusy(true)
      const loc = getLocale()
      setHint(biStatic('正在发送消息…', 'Sending message…', loc))
      let reader: ReadableStreamDefaultReader<string> | undefined
      const controller = new AbortController()
      const resetWatchdog = () => window.setTimeout(() => controller.abort(), 30000)
      let timer = resetWatchdog()
      try {
        const response = await fetch('/api/clinic/chat/stream', {
          method: 'POST',
          signal: controller.signal,
          headers: headers(),
          credentials: 'same-origin',
          body: JSON.stringify({ thread_id: threadId, message: outgoing.text, client_msg_id: outgoing.clientId }),
        })
        if (!response.ok || !response.body) {
          throw Error(biStatic('暂时无法收到回复，请重新发送。', 'Unable to receive a response right now. Please resend.', getLocale()))
        }
        reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
        let buffer = ''
        let finished = false
        const processBlock = (block: string) => {
          const trimmed = block.trim()
          if (!trimmed) return false
          const lines = trimmed.split(/\r?\n/)
          const event = lines.find((line) => line.startsWith('event:'))?.slice(6).trim()
          const dataLine = lines.find((line) => line.startsWith('data:'))?.slice(5)
          if (!dataLine) return false
          const data = JSON.parse(dataLine) as {
            message?: string
            status?: string
            reply?: string
            cards?: Card[]
            sender_type?: string
          }
          if (event === 'error') {
            throw Error(
              data.message ||
                biStatic('暂时无法收到回复，请重新发送。', 'Unable to receive a response right now. Please resend.', getLocale()),
            )
          }
          if (event === 'status' && data.message) setHint(data.message)
          if (event === 'answer' && data.reply) {
            const answerReply = data.reply
            const answerCards = data.cards || []
            setMsgs((prev) => [
              ...prev,
              {
                message_id: `live-${outgoing.clientId}`,
                sender_type: data.sender_type || 'AI_CUSTOMER_SERVICE',
                content: answerReply,
                structured_cards: answerCards,
              },
            ])
          }
          if (event === 'done') {
            appliedHistory.current = historyRequest.current + 1
            if (data.status) applyStatus(threadId, data.status)
            setHint('')
            finished = true
            return true
          }
          return false
        }
        for (;;) {
          const { value, done } = await reader.read()
          if (done) {
            if (buffer.trim()) {
              processBlock(buffer)
              buffer = ''
            }
            if (finished) return
            throw Error(biStatic('连接已断开，请重新发送。', 'Connection closed unexpectedly. Please resend.', getLocale()))
          }
          window.clearTimeout(timer)
          timer = resetWatchdog()
          buffer += value
          const blocks = buffer.split(/\r?\n\r?\n/)
          buffer = blocks.pop() || ''
          for (const block of blocks) {
            if (processBlock(block)) return
          }
        }
      } catch (error) {
        const curLoc = getLocale()
        setHint('')
        setFailure({
          ...outgoing,
          problem: controller.signal.aborted
            ? biStatic('等待回复超时，请重试。', 'Response timed out. Please try again.', curLoc)
            : error instanceof TypeError
              ? biStatic('网络连接中断，请重新发送。', 'Network connection interrupted. Please resend.', curLoc)
              : (error as Error).message,
        })
      } finally {
        window.clearTimeout(timer)
        if (reader) void reader.cancel().catch(() => {})
        actionPending.current = false
        setBusy(false)
        void refresh(threadId)
      }
    },
    [applyStatus, refresh],
  )

  useEffect(() => {
    let active = true
    async function load() {
      try {
        const known = await api<ConsultThread[]>('clinic/threads')
        if (!active) return
        const newest = known[0]
        if (newest && (!pending.current || newest.status === 'AI_ACTIVE')) {
          setThreads(known)
          activateThread(newest)
          return
        }
        const created = await api<ConsultThread>('clinic/threads', 'POST')
        if (!active) return
        setThreads([created, ...known])
        activateThread(created)
      } catch (error) {
        if (active) setHint((error as Error).message)
      }
    }
    void load()
    return () => {
      active = false
    }
  }, [activateThread])

  useEffect(() => {
    if (!id) return
    void refresh(id)
    const timer = window.setInterval(() => void refresh(id), 2400)
    return () => window.clearInterval(timer)
  }, [id, refresh])

  useEffect(() => {
    if (!id || !pending.current) return
    const text = pending.current
    pending.current = ''
    setMessage('')
    void send(id, { clientId: crypto.randomUUID(), text })
  }, [id, send])

  async function requestHandoff() {
    if (!id || actionPending.current) return
    actionPending.current = true
    setBusy(true)
    setHint('')
    try {
      const result = await api<{ status: string }>('clinic/threads/' + id + '/handoff', 'POST')
      appliedHistory.current = historyRequest.current + 1
      applyStatus(id, result.status)
      setFailure(undefined)
      void refresh(id)
    } catch (error) {
      setHint((error as Error).message)
    } finally {
      actionPending.current = false
      setBusy(false)
    }
  }

  async function create() {
    if (actionPending.current) return
    actionPending.current = true
    setBusy(true)
    setHint('')
    try {
      const created = await api<ConsultThread>('clinic/threads', 'POST')
      setThreads((previous) => [created, ...previous])
      setMessage('')
      activateThread(created)
    } catch (error) {
      setHint((error as Error).message)
    } finally {
      actionPending.current = false
      setBusy(false)
    }
  }

  async function confirmIntake() {
    if (!fullName.trim()) {
      setHint(bi('请输入就诊人姓名', 'Please enter patient full name.'))
      return
    }
    if (!isSmsPhone(phone)) {
      setHint(bi('请输入有效的 11 位手机号', 'Please enter a valid 11-digit mobile number.'))
      return
    }
    setIntakeBusy(true)
    setHint('')
    try {
      const details = { chief_complaint: chief, thread_id: id }
      await api(
        account.demo_new ? 'clinic/profile/demo-intake' : 'clinic/profile/intake',
        'POST',
        account.demo_new ? { ...details, full_name: fullName, contact_phone: phone } : { ...details, full_name: fullName, phone },
      )
      setHasProfile(true)
      setIntake(false)
      setPhone('')
      setChief('')
      setFullName('')
      setHint(bi('新客档案已建立并同步至 AI 智能客服', 'New patient profile created and synced to AI Concierge.'))
    } catch (error) {
      setHint((error as Error).message)
    } finally {
      setIntakeBusy(false)
    }
  }

  return (
    <section className="panel consult-panel">
      {/* 顶部深海墨蓝现代对话栏 */}
      <div className="bar">
        <div className="flex items-center gap-3">
          <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-teal-500/25 border border-teal-300/35 text-teal-200">
            {status === 'DOCTOR_ACTIVE' ? <Stethoscope size={20} /> : <Bot size={20} />}
          </span>
          <div>
            <h1>{attending.name ? bi('主治医生 · ', 'Dentist · ') + attending.name.split('（')[0]
                : status === 'HANDOFF_REQUESTED' ? bi('正在转接医生', 'Connecting to a dentist')
                : status === 'DOCTOR_ACTIVE' ? bi('主治医生接诊', 'Attending Dentist') : bi('AI 口腔智能客服', 'AI Dental Concierge')}</h1>
            <span className="consult-state">
              <Sparkles size={11} />
              {status === 'DOCTOR_ACTIVE' && !isEn && attending.name?.match(/（(.+?)）/)?.[1] || getThreadStateLabel(status, locale)}
              {attending.automatic && status === 'DOCTOR_ACTIVE' && bi(' · 演示自动回复', ' · Automated demo')}
            </span>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {status === 'AI_ACTIVE' && !failure && (
            <button type="button" disabled={busy || intakeBusy} onClick={() => void requestHandoff()}>
              {bi('转接主治医生', 'Transfer to Dentist')}
            </button>
          )}
          {status === 'HANDOFF_REQUESTED' && (
            <button type="button" disabled={busy} onClick={() => void requestHandoff()}>
              {bi('重试转接', 'Retry handoff')}
            </button>
          )}
          {(status === 'HANDOFF_REQUESTED' || status === 'RESOLVED') && (
            <button
              type="button"
              disabled={busy || intakeBusy}
              onClick={() => {
                if (status === 'HANDOFF_REQUESTED') setDialogOpen(true)
                else void create()
              }}
            >
              {bi('新建咨询', 'New Consult')}
            </button>
          )}
        </div>
      </div>

      {/* 档案已同步安心状态条 & 快捷功能胶囊 */}
      <div className="flex flex-wrap items-center justify-between gap-2 px-1 text-[12px]">
        <div className="flex flex-wrap items-center gap-2">
          {hasProfile && (
            <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-50 border border-emerald-200 px-3 py-1 font-semibold text-emerald-800">
              <CheckCircle2 size={13} className="text-emerald-600" />
              {bi('已关联个人就诊档案 · AI 客服实时协同', 'Patient Profile Linked · Live AI Sync')}
            </span>
          )}
          {threads.length > 1 && (
            <select
              aria-label={bi('切换咨询', 'Switch consultation')}
              className="!min-h-[40px] !py-0 !px-2.5 !text-[12px] !rounded-full"
              disabled={busy || intakeBusy}
              value={id}
              onChange={(event) => {
                const selected = threads.find((thread) => thread.thread_id === event.target.value)
                if (!selected) return
                setMessage('')
                activateThread(selected)
              }}
            >
              {threads.map((thread, index) => (
                <option key={thread.thread_id} value={thread.thread_id}>
                  {bi(`咨询 ${threads.length - index}`, `Consult #${threads.length - index}`)} · {getThreadStateLabel(thread.status, locale)}
                </option>
              ))}
            </select>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {status === 'AI_ACTIVE' && id && (
            <button
              type="button"
              disabled={busy || intakeBusy}
              className="!min-h-[36px] !py-1 !px-3 !text-[12px] !rounded-full"
              onClick={() => {
                followLatest.current = true
                void send(id, { clientId: crypto.randomUUID(), text: isEn ? 'Check clinic active pricing' : '查诊所价目' })
              }}
            >
              {bi('查诊所价目', 'Check Pricing')}
            </button>
          )}
          {hasProfile && (
            <a className="button !min-h-[32px] !py-1 !px-3 !text-[12px] !rounded-full" href="/clinic/bills">
              <CalendarDays size={13} />
              {bi('就诊与账单', 'Visits & Bills')}
            </a>
          )}
          {hasProfile && id && (
            <a className="button !min-h-[32px] !py-1 !px-3 !text-[12px] !rounded-full" href={'/clinic/records'}>
              {bi('查看我的档案与 3D 牙位', 'Records & 3D Chart')}
            </a>
          )}
        </div>
      </div>

      {dialogOpen && (
        <dialog onClose={() => setDialogOpen(false)} ref={newConsultDialog} aria-labelledby="new-consult-title">
          <h2 id="new-consult-title">{bi('开启新的咨询？', 'Start a New Consultation?')}</h2>
          <p>
            {bi(
              '当前医师转接会继续保留在医生接诊队列中。你可以通过上方「切换咨询」随时返回查看进度。',
              'Your current dentist handoff remains in the doctor queue. You can return anytime via the thread switcher above.',
            )}
          </p>
          <div className="consult-dialog-actions">
            <button type="button" onClick={() => newConsultDialog.current?.close()}>
              {bi('取消', 'Cancel')}
            </button>
            <button
              type="button"
              className="primary !w-auto !mt-0"
              onClick={() => {
                newConsultDialog.current?.close()
                void create()
              }}
            >
              {bi('开启新咨询', 'Start New')}
            </button>
          </div>
        </dialog>
      )}

      {/* 对话消息流 */}
      <div
        ref={chatScroll}
        className="consult-scroll"
        tabIndex={0}
        aria-label={bi('咨询记录', 'Consultation transcript')}
        onScroll={(event) => {
          const view = event.currentTarget
          followLatest.current = view.scrollHeight - view.clientHeight - view.scrollTop < 48
        }}
      >
        <Transcript messages={msgs} consultThreadId={id} doctorName={attending.name} />
        {!msgs.length && status === 'AI_ACTIVE' && (
          <div className="consult-empty space-y-2">
            <p className="m-0 font-semibold text-slate-800">
              {bi('你好，我是诊所全自动 AI 口腔客服', 'Hello, I am your Automated AI Dental Concierge')}
            </p>
            <p className="m-0 text-[13px]">
              {bi(
                '可以描述口腔问题、查询项目价格，或直接询问待付账单。',
                'Describe dental symptoms, check active clinic pricing, or ask about pending bills.',
              )}
            </p>
          </div>
        )}
        {failure && (
          <div className="quote" role="alert">
            <strong>{bi('本条消息未收到完整回复', 'Response incomplete for this message')}</strong>
            <p>{localizeClinicalText(failure.problem, locale)}</p>
            {!msgs.some((item) => item.sender_type === 'PATIENT' && item.content === failure.text) && (
              <p>{isEn ? localizeClinicalText(failure.text, 'en') : failure.text}</p>
            )}
            <div className="flex flex-wrap gap-2 mt-2">
              {status !== 'RESOLVED' && status !== 'HANDOFF_REQUESTED' && (
                <button type="button" disabled={busy || intakeBusy} onClick={() => void send(id, failure)}>
                  {bi('重新发送', 'Resend')}
                </button>
              )}
              {status === 'AI_ACTIVE' && (
                <button type="button" disabled={busy || intakeBusy} onClick={() => void requestHandoff()}>
                  {bi('转执业医师', 'Transfer to Dentist')}
                </button>
              )}
            </div>
          </div>
        )}

        {!hasProfile && id && status !== 'RESOLVED' && (account.demo_new || account.phone_masked) && (
          <details className="intake-card" onToggle={(e) => setIntake(e.currentTarget.open)}>
            <summary>
              {bi('首次就诊，补充新客建档', 'First visit — complete patient intake')} <ChevronDown size={16} aria-hidden="true" />
            </summary>
            {intake && (
              <form
                onSubmit={(e) => {
                  e.preventDefault()
                  void confirmIntake()
                }}
              >
                <label>
                  {bi('就诊人姓名', 'Patient Full Name')}
                  <input required maxLength={64} autoComplete="name" value={fullName} onChange={(e) => setFullName(e.target.value)} />
                </label>
                <label>
                  {account.demo_new
                    ? bi('联系手机号（待核实）', 'Mobile Phone (Pending Verification)')
                    : bi('本人已验证的手机号', 'Verified Mobile Phone')}
                  <input
                    required
                    type="tel"
                    autoComplete="tel-national"
                    value={phone}
                    onChange={(e) => setPhone(normalizeSmsPhone(e.target.value))}
                  />
                </label>
                <label>
                  {bi('就诊诉求', 'Chief Complaint')}
                  <input required maxLength={500} value={chief} onChange={(e) => setChief(e.target.value)} />
                </label>
                <button className="primary !w-auto" disabled={busy || intakeBusy}>
                  {intakeBusy ? bi('正在建档', 'Registering…') : bi('确认建档', 'Confirm Registration')}
                </button>
              </form>
            )}
          </details>
        )}
      </div>

      {hint && (
        <p className="consult-hint" role="status">
          {localizeClinicalText(hint, locale)}
        </p>
      )}

      {/* 底部现代圆润悬浮输入框 */}
      {status === 'HANDOFF_REQUESTED' && (
        <div
          role="status"
          className="rounded-xl border border-amber-200 bg-amber-50/90 px-4 py-3 text-[13px] font-medium text-amber-900 flex items-center gap-2"
        >
          <Stethoscope size={16} className="text-amber-700 shrink-0" />
          <span>
            {bi(
              '正在匹配本店医生，接诊后会在此显示姓名和科室。',
              'Matching a dentist. Their name and specialty will appear here.',
            )}
          </span>
        </div>
      )}
      {status !== 'RESOLVED' && status !== 'HANDOFF_REQUESTED' && (
        <form
          className="consult-composer"
          onSubmit={(event) => {
            event.preventDefault()
            const text = message.trim()
            if (!id || !text || actionPending.current || intakeBusy) return
            setMessage('')
            followLatest.current = true
            void send(id, { clientId: failure?.text === text ? failure.clientId : crypto.randomUUID(), text })
          }}
        >
          <textarea
            aria-label={bi('咨询内容', 'Consultation message')}
            placeholder={bi('输入口腔问题、价格或账单…', 'Ask about symptoms, pricing, or bills…')}
            rows={1}
            required
            maxLength={2000}
            value={message}
            onChange={(event) => setMessage(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
                event.preventDefault()
                event.currentTarget.form?.requestSubmit()
              }
            }}
          />
          <button className="primary !mt-0 !w-auto" disabled={busy || intakeBusy || !id || !message.trim()}>
            <Send size={16} aria-hidden="true" />
            {bi('发送', 'Send')}
          </button>
        </form>
      )}
    </section>
  )
}
