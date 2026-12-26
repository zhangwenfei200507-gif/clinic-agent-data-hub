import { useEffect, useState } from 'react'
import { ReceiptText, PackageCheck, ArrowRight } from 'lucide-react'
import { useI18n, type Locale } from '../../../../shared/i18n'
import { localizeClinicalText, localizePersonName } from '../../../../shared/i18nData'
import { api, type Account } from '../../lib/api'

type Line = { name: string; fee_cents: number; sku?: string; quantity?: number; unit?: string; rebate?: number }
type Bill = { id: string; at: string; due: number; paid: number; plan_id: string; offer: Line[]; lines: Line[]; receipts: { no: string; kind: string; amount: number; at: string }[] }
type Statement = { in_progress: boolean; balance: number; bills: Bill[]; cases: { id: string; name: string; price: number; product: Line }[] }
const money = (v: number) => '¥' + (v / 100).toFixed(2)
const formatBillDate = (s: string, locale: Locale) =>
  new Date(s).toLocaleString(locale === 'en' ? 'en-US' : 'zh-CN', { hour12: false, timeZone: 'Asia/Shanghai' })
const cleanItemName = (s: string, locale: Locale) => {
  const cleaned = s.replace(/[（(]演示[）)]/g, '').trim()
  return locale === 'en' ? localizeClinicalText(cleaned, 'en') : cleaned
}
const localizeUnit = (unit: string | undefined, locale: Locale) => {
  if (!unit) return ''
  if (locale !== 'en') return unit
  const map: Record<string, string> = {
    盒: 'box',
    支: 'tube',
    瓶: 'bottle',
    套: 'set',
    袋: 'pack',
    片: 'tablet',
    粒: 'capsule',
    颗: 'unit',
    次: 'session',
    把: 'pc',
    卷: 'roll',
    副: 'pair',
  }
  return map[unit.trim()] || localizeClinicalText(unit, 'en')
}

export function ClinicBillsPage({ account }: { account: Account }) {
  const { bi } = useI18n()
  const profile = account.profiles.find((p) => p.relation_type === 'SELF')
  if (!profile) {
    return (
      <section className="panel">
        <h1>{bi('我的账单', 'My Bills')}</h1>
        {bi('请先绑定本人档案。', 'Please link your personal patient profile first. ')}
        <a href="/clinic/me">{bi('查看我的档案', 'View My Profile')}</a>
      </section>
    )
  }
  return <Bills key={profile.patient_uuid} id={profile.patient_uuid} name={profile.patient_name || account.display_name || ''} />
}

function Bills({ id, name }: { id: string; name: string }) {
  const { locale, bi } = useI18n()
  const [data, setData] = useState<Statement>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [selected, choose] = useState<number[]>([])
  const [amounts, setAmounts] = useState<Record<string, string>>({})
  const [notice, setNotice] = useState('')
  const url = 'clinic/bills'
  const load = () => api<Statement>(url + '?patient_uuid=' + encodeURIComponent(id))
  useEffect(() => {
    let current = true
    load().then((x) => { if (current) setData(x) }).catch((e) => { if (current) setError(e.message) })
    return () => { current = false }
  }, [id])
  async function post(path: string, body: object, success: string) {
    if (busy) return
    setBusy(true); setError(''); setNotice('')
    try {
      await api(url + path, 'POST', { ...body, request_id: crypto.randomUUID() })
      setData(await load()); choose([]); setAmounts({}); setNotice(success)
    } catch (e) { setError((e as Error).message) }
    finally { setBusy(false) }
  }
  const offer = data?.bills.find((b) => b.offer.length)
  const history = data?.bills.filter((b) => b.lines.length).sort((a, b) => Number(b.due > 0) - Number(a.due > 0)) || []
  const total = history.reduce((n, b) => n + b.due, 0)
  const paidTotal = history.reduce((n, b) => n + b.paid, 0)
  const displayName = name ? localizePersonName(name, locale) : bi('本人', 'Self')

  return (
    <div className="patient-bills" aria-busy={busy}>
      <header>
        <div>
          <small>{displayName}</small>
          <h1>{bi('我的账单', 'My Bills')}</h1>
        </div>
        <a href="/clinic/encounters">
          {bi('就诊记录', 'Visit History')} <ArrowRight size={16} />
        </a>
      </header>
      {error && (
        <div role="alert">
          {localizeClinicalText(error, locale)} <a href="/clinic/bills">{bi('刷新账单', 'Refresh Bills')}</a>
        </div>
      )}
      {notice && <div role="status">{localizeClinicalText(notice, locale)}</div>}
      {!data && !error && <p>{bi('正在读取账单…', 'Loading bills…')}</p>}
      {data && (
        <>
          <section className="bill-total">
            <div>
              {bi('待支付', 'Balance Due')}
              <strong>{money(total)}</strong>
            </div>
            <div>
              {bi('已结金额', 'Total Paid')}
              <strong>{money(paidTotal)}</strong>
            </div>
          </section>
          <div className="bill-columns">
            <div>
              {history.length === 0 && (
                <section className="bill-paper">
                  <ReceiptText size={26} />
                  <h2>{bi('暂无收费记录', 'No Billing Records')}</h2>
                  <p>
                    {bi(
                      '主治医生完成项目或发放物品后，费用会显示在这里。',
                      'Charges will appear here once your attending dentist completes procedures or dispenses supplies.',
                    )}
                  </p>
                </section>
              )}
              {history.map((b) => {
                const amount = amounts[b.id] ?? (b.due / 100).toFixed(2)
                const cents = Math.round(Number(amount) * 100)
                return (
                  <section key={b.id} className="bill-paper">
                    <header>
                      <h2>{formatBillDate(b.at, locale)}</h2>
                      <b>{b.due ? bi('待支付', 'Unpaid') : bi('已结清', 'Settled')}</b>
                    </header>
                    {b.lines.map((l, i) => (
                      <div className="bill-row" key={i}>
                        <span>
                          {cleanItemName(l.name, locale)}
                          {l.sku && (
                            <small>
                              {bi('已领取', 'Dispensed')} · {l.quantity} {localizeUnit(l.unit, locale)}
                            </small>
                          )}
                        </span>
                        <span>
                          {money(l.fee_cents)}
                          {!!l.rebate && <small>{bi(`减免 ${money(l.rebate)}`, `Discount ${money(l.rebate)}`)}</small>}
                        </span>
                      </div>
                    ))}
                    <div className="bill-row">
                      <span>{bi(`净收 ${money(b.paid)}`, `Net Paid ${money(b.paid)}`)}</span>
                      <b>{bi(`待付 ${money(b.due)}`, `Due ${money(b.due)}`)}</b>
                    </div>
                    {b.due > 0 && (
                      <form
                        onSubmit={(e) => {
                          e.preventDefault()
                          void post(
                            '/' + b.id + '/pay',
                            { amount_cents: cents, expected_due: b.due },
                            bi('支付完成，收据已更新。', 'Payment completed and receipt updated.'),
                          )
                        }}
                      >
                        <label>
                          {bi('本次支付（元）', 'Payment Amount (CNY)')}
                          <input
                            type="number"
                            required
                            step="0.01"
                            min="0.01"
                            max={b.due / 100}
                            value={amount}
                            onChange={(e) => setAmounts({ ...amounts, [b.id]: e.target.value })}
                          />
                        </label>
                        <button className="primary" disabled={busy || !cents || cents > b.due || cents < 0}>
                          {bi('确认支付', 'Confirm Payment')} {money(cents || 0)}
                        </button>
                      </form>
                    )}
                    {b.receipts.length > 0 && (
                      <details>
                        <summary>
                          {bi('收款与退款凭据', 'Payment & Refund Receipts')} · {b.receipts.length}
                        </summary>
                        {b.receipts.map((r) => (
                          <p key={r.no}>
                            {r.kind === 'PAYMENT' ? bi('收款', 'Payment') : bi('退款', 'Refund')} {money(r.amount)} ·{' '}
                            {formatBillDate(r.at, locale)}
                            <small>{r.no}</small>
                          </p>
                        ))}
                      </details>
                    )}
                  </section>
                )
              })}
            </div>
            <aside className="bill-paper">
              <PackageCheck size={24} />
              <h2>
                {offer
                  ? bi('核对项目与领取物品', 'Review Items & Supplies')
                  : data.in_progress
                    ? bi('当前就诊', 'Active Visit')
                    : bi('就诊与费用指引', 'Visit & Billing Guide')}
              </h2>
              {!offer && !data.in_progress && (
                <>
                  <p>
                    {bi(
                      '预约或发起门诊就诊后，主治医师开具的治疗项目与物品费用将自动同步至本页结算。',
                      'After starting a clinic visit, treatment items and dispensed supplies from your attending dentist will sync here for settlement.',
                    )}
                  </p>
                  <div className="flex flex-col gap-2.5 mt-3">
                    <a className="button primary" href="/clinic/encounters">
                      {bi('前往发起门诊就诊', 'Start Outpatient Visit')}
                    </a>
                    <a className="button" href="/clinic/chat">
                      {bi('咨询诊所项目价目', 'Ask About Pricing')}
                    </a>
                  </div>
                </>
              )}
              {!offer && data.in_progress && (
                <>
                  <p>
                    {bi(
                      '您有正在进行的门诊就诊，可随时查看主治医师出具的诊疗方案与费用明细。',
                      'You have an active clinic visit. Review your treatment plan and itemized fees anytime.',
                    )}
                  </p>
                  <a className="button primary mt-2" href="/clinic/encounters">
                    {bi('查看当前就诊方案', 'View Current Treatment Plan')}
                  </a>
                </>
              )}
              {offer && (
                <>
                  {offer.offer.map((l, i) => (
                    <label className="bill-row" key={i}>
                      <input
                        type="checkbox"
                        checked={selected.includes(i)}
                        onChange={(e) => choose(e.target.checked ? [...selected, i] : selected.filter((x) => x !== i))}
                      />
                      <span>
                        {cleanItemName(l.name, locale)}
                        {l.sku && (
                          <small>
                            {bi('领取', 'Dispense')} {l.quantity} {localizeUnit(l.unit, locale)}
                          </small>
                        )}
                      </span>
                      <b>{money(l.fee_cents)}</b>
                    </label>
                  ))}
                  <button
                    className="primary"
                    disabled={busy || !selected.length}
                    onClick={() =>
                      void post(
                        '/' + offer.id + '/deliver',
                        { items: selected, plan_id: offer.plan_id },
                        bi('已完成所选项目，费用已入账。', 'Selected items confirmed and added to your bill.'),
                      )
                    }
                  >
                    {bi('确认执行并生成账单', 'Confirm & Generate Bill')}{' '}
                    {money(selected.reduce((n, i) => n + offer.offer[i].fee_cents, 0))}
                  </button>
                  <button
                    disabled={busy}
                    onClick={() =>
                      void post(
                        '/' + offer.id + '/cancel',
                        { plan_id: offer.plan_id },
                        bi('已取消本次报价，未产生费用。', 'Quote cancelled. No charges were incurred.'),
                      )
                    }
                  >
                    {bi('取消本次报价', 'Cancel Quote')}
                  </button>
                </>
              )}
            </aside>
          </div>
        </>
      )}
    </div>
  )
}
