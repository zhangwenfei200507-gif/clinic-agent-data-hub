import { useState } from 'react'
import { useI18n } from '../../../../shared/i18n'
import { localizeClinicalText, localizePersonName } from '../../../../shared/i18nData'
import { StaffHeader, WorkTime } from '../../components/StaffHeader'
import { Feedback, currency, form, getStateLabel, localizeUnit, useChange, useLoad, type Event, type PlanItem, type Visit } from './workflow'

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

export function NursingPage() {
  const { locale, bi } = useI18n()
  const queue = useLoad<{name:string;visits:Visit[]}>('doctor/nursing',6000)
  const action = useChange(queue.refresh)
  return <main className="workspace outpatient-staff"><StaffHeader name={queue.data?.name || ''} title={bi('诊前与治疗协作', 'Pre-Visit & Nursing Coordination')}/>
    <Feedback value={queue.error || action.error}/>
    {!queue.data?.visits.length && <section className="surface outpatient-panel"><p>{queue.data ? bi('当前没有需要准备的就诊', 'No visits currently awaiting pre-visit prep.') : bi('正在读取就诊队列', 'Loading nursing queue…')}</p></section>}
    {queue.data?.visits.map(visit=><section className="surface outpatient-panel" key={visit.encounter_id}>
      <div className="op-section-title"><h2>{localizePersonName(visit.patient_ref, locale)}</h2><span className="op-state">{getStateLabel(visit.status, locale)}</span></div>
      <WorkTime value={visit.created_at}/>
      <form className="op-form" onSubmit={event=>{const values=form(event);void action.record(`doctor/nursing/${visit.encounter_id}`,'PREPARATION',{
        room:values.get('room'), allergies_reported:values.get('allergy'), medications_reported:values.get('medications'),handoff:values.get('handoff'),
      })}}><div className="op-fields"><label>{bi('诊室或牙椅', 'Room / Chair')}<input name="room" maxLength={40} required/></label>
        <label>{bi('患者自述过敏', 'Reported Allergies')}<input name="allergy" maxLength={700}/></label><label>{bi('患者自述用药', 'Reported Medications')}<input name="medications" maxLength={700}/></label></div>
        <label>{bi('诊前交接事项', 'Pre-Visit Handoff Notes')}<textarea name="handoff" maxLength={700}/></label><button className="primary" disabled={action.busy}>{bi('提交医生工作台', 'Send to Dentist Workspace')}</button>
      </form>
    </section>)}
  </main>
}
