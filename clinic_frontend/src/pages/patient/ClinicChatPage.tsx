import { useCallback, useEffect, useLayoutEffect, useState, useRef } from 'react'
import { Bot, CalendarDays, CheckCircle2, ChevronDown, Send, ShieldCheck, Sparkles, Stethoscope } from 'lucide-react'
import { api, headers, type Account } from '../../lib/api'
import { normalizeSmsPhone, isSmsPhone } from '../../lib/api'
import { ReadableText } from '../../components/ReadableText'

interface Card {
  kind: string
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
  content: string
  structured_cards: Card[]
}

export const names: Record<string, string> = {
  PATIENT: '我',
  REAL_DOCTOR: '执业医师',
  AI_CUSTOMER_SERVICE: 'AI 智能客服',
  SYSTEM: '诊所进度通知',
}

const systemNames: Record<string, string> = {
  CLINIC_FRONT_DESK_AGENT: 'AI 分诊与派单助手',
}

export const states: Record<string, string> = {
  AI_ACTIVE: 'AI 智能客服在线',
  HANDOFF_REQUESTED: '已同步档案给执业医师 · 候诊中',
  DOCTOR_ACTIVE: '执业医师正在接诊',
  RESOLVED: '本次咨询已结案',
}

export function Transcript({
  messages,
  viewerRole = 'PATIENT',
}: {
  messages: Msg[]
  consultThreadId?: string
  viewerRole?: 'PATIENT' | 'DOCTOR'
}) {
  return (
    <div className="transcript" aria-live="polite">
      {messages.map((m) => {
        const senderLabel =
          m.sender_type === 'SYSTEM'
            ? systemNames[m.sender_id ?? ''] ?? names.SYSTEM
            : viewerRole === 'DOCTOR'
              ? m.sender_type === 'PATIENT'
                ? '患者'
                : m.sender_type === 'REAL_DOCTOR'
                  ? '执业医师（我）'
                  : names[m.sender_type] || m.sender_type
              : names[m.sender_type] || m.sender_type
        return (
          <article className={'message ' + m.sender_type} key={m.message_id}>
            <strong>
              {m.sender_type === 'AI_CUSTOMER_SERVICE' && <Bot size={14} aria-hidden="true" />}
              {m.sender_type === 'REAL_DOCTOR' && <Stethoscope size={14} aria-hidden="true" />}
              {senderLabel}
            </strong>

          {m.sender_type === 'AI_CUSTOMER_SERVICE' ? (
            <ReadableText text={m.content} />
          ) : (
            <p className="m-0">{m.content}</p>
          )}

          {m.structured_cards.map((c, i) => (
            <div className="quote" key={i}>
              {c.kind === 'pricing' ? (
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <div className="font-bold text-[14px] text-slate-900">{c.item_name}</div>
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
                    {c.available_stock == null ? '以就诊报价为准' : `门店实时余量 ${c.available_stock}`}
                  </span>
                </div>
              ) : (
                <div className="space-y-2">
                  {c.reasons?.map((x) => (
                    <p key={x.message} className="m-0 text-[13px] text-amber-800">
                      {x.message}
                    </p>
                  ))}
                </div>
              )}
            </div>
          ))}

          {m.sender_type === 'AI_CUSTOMER_SERVICE' && (
            <small>
              <ShieldCheck size={12} className="inline mr-1 -mt-0.5 text-teal-600" />
              AI 客服协助查询，费用以已执行项目和账单为准。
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
  const [id, setId] = useState('')
  const [status, setStatus] = useState('')
  const [msgs, setMsgs] = useState<Msg[]>([])
  const [threads, setThreads] = useState<ConsultThread[]>([])
  const [message, setMessage] = useState(initialMessage)
  const [hint, setHint] = useState('')
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState<FailedMessage>()
  const pending = useRef(initialMessage)
  const currentThread = useRef('')
  const actionPending = useRef(false)
  const historyRequest = useRef(0)
  const appliedHistory = useRef(0)
  const chatScroll = useRef<HTMLDivElement>(null)
  const newConsultDialog = useRef<HTMLDialogElement>(null)
  const [dialogOpen,setDialogOpen] = useState(false)
  useEffect(()=>{ if(dialogOpen) newConsultDialog.current?.showModal() },[dialogOpen])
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
        const history = await api<{ status: string; messages: Msg[] }>('clinic/threads/' + threadId + '/messages')
        if (currentThread.current !== threadId || request < appliedHistory.current) return
        appliedHistory.current = request
        applyStatus(threadId, history.status)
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
      setHint('AI 客服正在结合您的档案核验诊所数据…')
      let reader: ReadableStreamDefaultReader<string> | undefined
      const controller = new AbortController()
      // 30 秒 SSE 心跳看门狗：服务端每 5 秒推送 notifications/progress 心跳，收到任意帧即重置计时器，彻底避免固定硬超时杀断长回复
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
        if (!response.ok || !response.body) throw Error('暂时无法收到回复，请重新发送。')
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
          if (event === 'error') throw Error(data.message || '暂时无法收到回复，请重新发送。')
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
            // EOF flush：处理流末尾可能残留的完整块，避免提前误判连接断开
            if (buffer.trim()) {
              processBlock(buffer)
              buffer = ''
            }
            if (finished) return
            throw Error('连接已断开，请重新发送。')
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
        setHint('')
        setFailure({
          ...outgoing,
          problem: controller.signal.aborted ? '等待回复超时，请重试。' : error instanceof TypeError ? '网络连接中断，请重新发送。' : (error as Error).message,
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
      setHint('请输入就诊人姓名')
      return
    }
    if (!isSmsPhone(phone)) {
      setHint('请输入有效的 11 位手机号')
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
      setHint('新客档案已建立并同步至 AI 智能客服')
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
            <h1>{status === 'DOCTOR_ACTIVE' ? '执业医师在线接诊' : 'AI 口腔智能客服'}</h1>
            <span className="consult-state">
              <Sparkles size={11} />
              {states[status] || '正在连接'}
            </span>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {status === 'AI_ACTIVE' && !failure && (
            <button type="button" disabled={busy || intakeBusy} onClick={() => void requestHandoff()}>
              转接执业医师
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
              新建咨询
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
              已关联个人就诊档案 · AI 客服实时协同
            </span>
          )}
          {threads.length > 1 && (
            <select
              aria-label="切换咨询"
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
                  咨询 {threads.length - index} · {states[thread.status]}
                </option>
              ))}
            </select>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {status === 'AI_ACTIVE' && id && <button type="button" disabled={busy || intakeBusy}
            className="!min-h-[36px] !py-1 !px-3 !text-[12px] !rounded-full"
            onClick={() => {followLatest.current = true; void send(id, {clientId: crypto.randomUUID(), text: '查诊所价目'})}}>查诊所价目</button>}
          {hasProfile && (
            <a
              className="button !min-h-[32px] !py-1 !px-3 !text-[12px] !rounded-full"
              href="/clinic/bills"
            >
              <CalendarDays size={13} />
              就诊与账单
            </a>
          )}
          {hasProfile && id && (
            <a
              className="button !min-h-[32px] !py-1 !px-3 !text-[12px] !rounded-full"
              href={'/clinic/records'}
            >
              查看我的档案与 3D 牙位
            </a>
          )}
        </div>
      </div>

      {dialogOpen && <dialog onClose={()=>setDialogOpen(false)} ref={newConsultDialog} aria-labelledby="new-consult-title">
        <h2 id="new-consult-title">开启新的咨询？</h2>
        <p>当前医师转接会继续保留在医生接诊队列中。你可以通过上方「切换咨询」随时返回查看进度。</p>
        <div className="consult-dialog-actions">
          <button type="button" onClick={() => newConsultDialog.current?.close()}>
            取消
          </button>
          <button
            type="button"
            className="primary !w-auto !mt-0"
            onClick={() => {
              newConsultDialog.current?.close()
              void create()
            }}
          >
            开启新咨询
          </button>
        </div>
      </dialog>}

      {/* 对话消息流 */}
      <div
        ref={chatScroll}
        className="consult-scroll"
        tabIndex={0}
        aria-label="咨询记录"
        onScroll={(event) => {
          const view = event.currentTarget
          followLatest.current = view.scrollHeight - view.clientHeight - view.scrollTop < 48
        }}
      >
        <Transcript messages={msgs} consultThreadId={id} />
        {!msgs.length && status === 'AI_ACTIVE' && (
          <div className="consult-empty space-y-2">
            <p className="m-0 font-semibold text-slate-800">你好，我是诊所全自动 AI 口腔客服</p>
            <p className="m-0 text-[13px]">
              可以描述口腔问题、查询项目价格，或直接询问待付账单。
            </p>
          </div>
        )}
        {failure && (
          <div className="quote" role="alert">
            <strong>本条消息未收到完整回复</strong>
            <p>{failure.problem}</p>
            {!msgs.some((item) => item.sender_type === 'PATIENT' && item.content === failure.text) && <p>{failure.text}</p>}
            <div className="flex flex-wrap gap-2 mt-2">
              {status !== 'RESOLVED' && status !== 'HANDOFF_REQUESTED' && (
                <button type="button" disabled={busy || intakeBusy} onClick={() => void send(id, failure)}>
                  重新发送
                </button>
              )}
              {status === 'AI_ACTIVE' && (
                <button type="button" disabled={busy || intakeBusy} onClick={() => void requestHandoff()}>
                  转执业医师
                </button>
              )}
            </div>
          </div>
        )}

        {!hasProfile && id && status !== 'RESOLVED' && (account.demo_new || account.phone_masked) && (
          <details className="intake-card" onToggle={(e) => setIntake(e.currentTarget.open)}>
            <summary>
              首次就诊，补充新客建档 <ChevronDown size={16} aria-hidden="true" />
            </summary>
            {intake && (
              <form
                onSubmit={(e) => {
                  e.preventDefault()
                  void confirmIntake()
                }}
              >
                <label>
                  就诊人姓名
                  <input required maxLength={64} autoComplete="name" value={fullName} onChange={(e) => setFullName(e.target.value)} />
                </label>
                <label>
                  {account.demo_new ? '联系手机号（待核实）' : '本人已验证的手机号'}
                  <input
                    required
                    type="tel"
                    autoComplete="tel-national"
                    value={phone}
                    onChange={(e) => setPhone(normalizeSmsPhone(e.target.value))}
                  />
                </label>
                <label>
                  就诊诉求
                  <input required maxLength={500} value={chief} onChange={(e) => setChief(e.target.value)} />
                </label>
                <button className="primary !w-auto" disabled={busy || intakeBusy}>
                  {intakeBusy ? '正在建档' : '确认建档'}
                </button>
              </form>
            )}
          </details>
        )}
      </div>

      {hint && (
        <p className="consult-hint" role="status">
          {hint}
        </p>
      )}

      {/* 底部现代圆润悬浮输入框 */}
      {status === 'HANDOFF_REQUESTED' && (
        <div
          role="status"
          className="rounded-xl border border-amber-200 bg-amber-50/90 px-4 py-3 text-[13px] font-medium text-amber-900 flex items-center gap-2"
        >
          <Stethoscope size={16} className="text-amber-700 shrink-0" />
          <span>已转接主治医师，AI 自动回复已暂停；医师接诊后即可继续沟通，或点击右上角「新建咨询」另开会话。</span>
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
            aria-label="咨询内容"
            placeholder="输入口腔问题、价格或账单…"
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
            发送
          </button>
        </form>
      )}
    </section>
  )
}
