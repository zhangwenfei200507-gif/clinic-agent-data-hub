import { useState } from 'react'
import { StaffHeader } from '../../components/StaffHeader'
import { Feedback, currency, form, useChange, useLoad, type Event, type PlanItem } from './workflow'

type BillVisit = { encounter_id: string; patient_ref: string; updated_at:string; due:number; events: Event[] }

type Product = {sku:string; name:string; unit:string; remaining:number; expires?:string; unit_cents:number}

function Supplies(){
  const stock=useLoad<Product[]>('desk/stock',15000)
  const action=useChange(stock.refresh)
  return <details className="surface outpatient-panel supplies">
    <summary>患者领取物品 · 库存与补货 {stock.data ? '（'+stock.data.length+' 种）' : ''}</summary>
    <Feedback value={stock.error || action.error}/>
    <p>仅统计可交付给患者的物品，过期批次已排除。确认发放后扣库，退费不会自动回库。</p>
    <div className="stock-grid">{stock.data?.map(p=><article key={p.sku}>
      <strong>{p.name}</strong><b>{p.remaining} {p.unit}</b>
      <small>{currency(p.unit_cents)} / {p.unit} · {p.expires?'最近效期 '+p.expires:'暂无可发库存'}</small>
    </article>)}</div>
    <form className="op-fields" onSubmit={event=>{
      const values=form(event)
      void action.post('desk/stock',{sku:values.get('sku'),lot:values.get('lot'),quantity:Number(values.get('quantity')),
        expires:values.get('expires'),request_id:crypto.randomUUID()})
    }}>
      <label>补货物品<select name="sku" required>{stock.data?.map(p=><option key={p.sku} value={p.sku}>{p.name}（{p.unit}）</option>)}</select></label>
      <label>批号<input name="lot" required pattern="[A-Za-z0-9_\\-]+" maxLength={40} placeholder="例如 DEMO-02"/></label>
      <label>有效期至<input type="date" name="expires" required/></label>
      <label>入库数量<input type="number" min={1} max={10000} name="quantity" required/></label>
      <button className="primary" disabled={action.busy || !stock.data?.length}>确认补货</button>
    </form>
  </details>
}

export function SettlementPage() {
  const [page,setPage]=useState(1)
  const queue=useLoad<{name:string;visits:BillVisit[];has_more:boolean;page:number}>(`desk/settlement?page=${page}`,9000)
  const action=useChange(queue.refresh)
  return <main className="workspace outpatient-staff"><StaffHeader name={queue.data?.name||''} title="收费与库存" links={[]}/>
    <Supplies/>
    <div className="op-buttons"><strong>待付优先 · 第 {page} 页</strong>
      <button disabled={page===1||action.busy} onClick={()=>setPage(page-1)}>上一页</button>
      <button disabled={!queue.data?.has_more||queue.data.page!==page||action.busy} onClick={()=>setPage(page+1)}>下一页</button>
    </div>
    <Feedback value={queue.error || action.error}/>
    {!queue.data?.visits.length && <section className="surface outpatient-panel"><p>{queue.data?'暂无已执行的收费项目':'正在读取收费项目'}</p></section>}
    {queue.data?.page===page && queue.data.visits.map(visit=><section className="surface outpatient-panel" key={visit.encounter_id}><h2>{visit.patient_ref} · {visit.due?'待收 '+currency(visit.due):'已结清'}</h2>
      <small>最近更新 {new Date(visit.updated_at).toLocaleString('zh-CN')}</small>
      {visit.events.filter(row=>row.kind==='PROCEDURE_DONE').map(execution=>{
        const item=execution.payload.procedure as PlanItem
        const fee=item.fee_cents-visit.events.filter(row=>row.kind==='REBATE'&&row.payload.procedure_id===execution.event_id)
          .reduce((sum,row)=>sum+Number(row.payload.amount_cents),0)
        const paid=visit.events.filter(row=>row.kind==='PAYMENT'&&row.payload.procedure_id===execution.event_id)
        const net=paid.reduce((sum,row)=>sum+Number(row.payload.amount_cents)-visit.events.filter(refund=>refund.kind==='REFUND'&&refund.payload.payment_id===row.event_id).reduce((refunds,refund)=>refunds+Number(refund.payload.amount_cents),0),0)
        return <div className="op-form op-detail" key={execution.event_id}><strong>{item.name} · 应收 {currency(fee)} · 净收 {currency(net)}</strong>
          {fee>net && <form className="op-fields" onSubmit={event=>{const values=form(event);void action.record(`desk/settlement/${visit.encounter_id}`,'PAYMENT',{
            procedure_id:execution.event_id,receipt_no:values.get('receipt'),amount_cents:Math.round(Number(values.get('amount'))*100),
          })}}><label>收款凭据号<input name="receipt" required maxLength={100}/></label><label>实收金额（元）<input name="amount" type="number" step="0.01" min="0.01" max={(fee-net)/100} required/></label>
          <button className="primary" disabled={action.busy}>登记实收</button></form>}
          {paid.map(payment=>{
            const refunded=visit.events.filter(row=>row.kind==='REFUND'&&row.payload.payment_id===payment.event_id)
              .reduce((sum,row)=>sum+Number(row.payload.amount_cents),0)
            const available=Number(payment.payload.amount_cents)-refunded
            return <details key={payment.event_id}><summary>凭据 {String(payment.payload.receipt_no)} · 可退 {currency(available)}</summary>
            <p>原收 {currency(Number(payment.payload.amount_cents))} · 已退 {currency(refunded)}</p>
            {available>0 && <>
            <p>普通退款会恢复该笔待付金额。选择退差价则同步减免应收。</p>
            <form className="op-fields" onSubmit={event=>{const values=form(event);void action.record(`desk/settlement/${visit.encounter_id}`,'REFUND',{
              payment_id:payment.event_id,receipt_no:values.get('receipt'),amount_cents:Math.round(Number(values.get('amount'))*100),reason:values.get('reason'),reduce_charge:values.has('reduce'),
            })}}><label>退款凭据号<input name="receipt" required maxLength={100}/></label><label>退款金额（元）<input name="amount" type="number" step="0.01" min="0.01" max={available/100} required/></label>
              <label><input type="checkbox" name="reduce"/>退差价并减免应收</label>
              <label>原因<input name="reason" required maxLength={400}/></label><button disabled={action.busy}>登记退款</button></form>
            </>}
          </details>})}
        </div>
      })}
    </section>)}
  </main>
}


import { WorkTime } from '../../components/StaffHeader'
import { stateLabel, type Visit } from './workflow'

export function NursingPage() {
  const queue = useLoad<{name:string;visits:Visit[]}>('doctor/nursing',6000)
  const action = useChange(queue.refresh)
  return <main className="workspace outpatient-staff"><StaffHeader name={queue.data?.name || ''} title="诊前与治疗协作"/>
    <Feedback value={queue.error || action.error}/>
    {!queue.data?.visits.length && <section className="surface outpatient-panel"><p>{queue.data?'当前没有需要准备的就诊':'正在读取就诊队列'}</p></section>}
    {queue.data?.visits.map(visit=><section className="surface outpatient-panel" key={visit.encounter_id}>
      <div className="op-section-title"><h2>{visit.patient_ref}</h2><span className="op-state">{stateLabel[visit.status]}</span></div>
      <WorkTime value={visit.created_at}/>
      <form className="op-form" onSubmit={event=>{const values=form(event);void action.record(`doctor/nursing/${visit.encounter_id}`,'PREPARATION',{
        room:values.get('room'), allergies_reported:values.get('allergy'), medications_reported:values.get('medications'),handoff:values.get('handoff'),
      })}}><div className="op-fields"><label>诊室或牙椅<input name="room" maxLength={40} required/></label>
        <label>患者自述过敏<input name="allergy" maxLength={700}/></label><label>患者自述用药<input name="medications" maxLength={700}/></label></div>
        <label>诊前交接事项<textarea name="handoff" maxLength={700}/></label><button className="primary" disabled={action.busy}>提交医生工作台</button>
      </form>
    </section>)}
  </main>
}
