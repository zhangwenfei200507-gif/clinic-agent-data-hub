import { useEffect, useState } from 'react'
import { ReceiptText, PackageCheck, ArrowRight } from 'lucide-react'
import { api, type Account } from '../../lib/api'

type Line = {name:string;fee_cents:number; sku?:string; quantity?:number; unit?:string; rebate?:number}
type Bill = {id:string;at:string;due:number;paid:number;plan_id:string;offer:Line[];lines:Line[];receipts:{no:string;kind:string;amount:number;at:string}[]}
type Statement = {in_progress:boolean;balance:number;bills:Bill[];cases:{id:string;name:string;price:number;product:Line}[]}
const money=(v:number)=>'¥'+(v/100).toFixed(2)
const date=(s:string)=>new Date(s).toLocaleString('zh-CN',{hour12:false,timeZone:'Asia/Shanghai'})
const cleanItemName=(s:string)=>s.replace(/[（(]演示[）)]/g,'').trim()

export function ClinicBillsPage({account}:{account:Account}){
  const profile=account.profiles.find(p=>p.relation_type==='SELF')
  if(!profile)return <section className="panel"><h1>我的账单</h1>请先绑定本人档案。<a href="/clinic/me">查看我的档案</a></section>
  return <Bills key={profile.patient_uuid} id={profile.patient_uuid} name={profile.patient_name||account.display_name||'本人'}/>
}

function Bills({id,name}:{id:string;name:string}){
  const [data,setData]=useState<Statement>()
  const [error,setError]=useState('')
  const [busy,setBusy]=useState(false)
  const [selected,choose]=useState<number[]>([])
  const [amounts,setAmounts]=useState<Record<string,string>>({})
  const [notice,setNotice]=useState('')
  const url='clinic/bills'
  const load=()=>api<Statement>(url+'?patient_uuid='+encodeURIComponent(id))
  useEffect(()=>{
    let current=true
    load().then(x=>{if(current)setData(x)}).catch(e=>{if(current)setError(e.message)})
    return ()=>{current=false}
  },[id])
  async function post(path:string,body:object,success:string){
    if(busy)return
    setBusy(true);setError('');setNotice('')
    try{
      await api(url+path,'POST',{...body,request_id:crypto.randomUUID()})
      setData(await load());choose([]);setAmounts({});setNotice(success)
    }catch(e){setError((e as Error).message)}
    finally{setBusy(false)}
  }
  const offer=data?.bills.find(b=>b.offer.length)
  const history=data?.bills.filter(b=>b.lines.length).sort((a,b)=>Number(b.due>0)-Number(a.due>0))||[]
  const total=history.reduce((n,b)=>n+b.due,0)
  const paidTotal=history.reduce((n,b)=>n+b.paid,0)
  return <div className="patient-bills" aria-busy={busy}>
    <header><div><small>{name}</small><h1>我的账单</h1></div>
      <a href="/clinic/encounters">就诊记录 <ArrowRight size={16}/></a></header>
    {error && <div role="alert">{error} <a href="/clinic/bills">刷新账单</a></div>}
    {notice && <div role="status">{notice}</div>}
    {!data&&!error && <p>正在读取账单…</p>}
    {data && <>
      <section className="bill-total"><div>待支付<strong>{money(total)}</strong></div>
        <div>已结金额<strong>{money(paidTotal)}</strong></div></section>
      <div className="bill-columns">
        <div>{history.length===0 && <section className="bill-paper"><ReceiptText size={26}/><h2>暂无收费记录</h2>
          <p>主治医生完成项目或发放物品后，费用会显示在这里。</p></section>}
          {history.map(b=>{
            const amount=amounts[b.id]??(b.due/100).toFixed(2)
            const cents=Math.round(Number(amount)*100)
            return <section key={b.id} className="bill-paper">
              <header><h2>{date(b.at)}</h2><b>{b.due?'待支付':'已结清'}</b></header>
              {b.lines.map((l,i)=><div className="bill-row" key={i}>
                <span>{cleanItemName(l.name)}{l.sku && <small>已领取 · {l.quantity} {l.unit}</small>}</span>
                <span>{money(l.fee_cents)}{!!l.rebate && <small>减免 {money(l.rebate)}</small>}</span>
              </div>)}
              <div className="bill-row"><span>净收 {money(b.paid)}</span><b>待付 {money(b.due)}</b></div>
              {b.due>0 && <form onSubmit={e=>{e.preventDefault();void post('/'+b.id+'/pay',{amount_cents:cents,expected_due:b.due},'支付完成，收据已更新。')}}>
                <label>本次支付（元）<input type="number" required step="0.01" min="0.01" max={b.due/100}
                  value={amount} onChange={e=>setAmounts({...amounts,[b.id]:e.target.value})}/></label>
                <button className="primary" disabled={busy||!cents||cents>b.due||cents<0}>确认支付 {money(cents||0)}</button>
              </form>}
              {b.receipts.length>0 && <details><summary>收款与退款凭据 · {b.receipts.length}</summary>
                {b.receipts.map(r=><p key={r.no}>{r.kind==='PAYMENT'?'收款':'退款'} {money(r.amount)} · {date(r.at)}<small>{r.no}</small></p>)}</details>}
            </section>
          })}
        </div>
        <aside className="bill-paper"><PackageCheck size={24}/><h2>{offer?'核对项目与领取物品':data.in_progress?'当前就诊':'就诊与费用指引'}</h2>
          {!offer && !data.in_progress && <>
            <p>预约或发起门诊就诊后，主治医师开具的治疗项目与物品费用将自动同步至本页结算。</p>
            <div className="flex flex-col gap-2.5 mt-3">
              <a className="button primary" href="/clinic/encounters">前往发起门诊就诊</a>
              <a className="button" href="/clinic/chat">咨询诊所项目价目</a>
            </div>
          </>}
          {!offer && data.in_progress && <>
            <p>您有正在进行的门诊就诊，可随时查看主治医师出具的诊疗方案与费用明细。</p>
            <a className="button primary mt-2" href="/clinic/encounters">查看当前就诊方案</a>
          </>}
          {offer && <>
            {offer.offer.map((l,i)=><label className="bill-row" key={i}><input type="checkbox" checked={selected.includes(i)}
              onChange={e=>choose(e.target.checked?[...selected,i]:selected.filter(x=>x!==i))}/>
              <span>{cleanItemName(l.name)}{l.sku && <small>领取 {l.quantity} {l.unit}</small>}</span><b>{money(l.fee_cents)}</b></label>)}
            <button className="primary" disabled={busy||!selected.length}
              onClick={()=>void post('/'+offer.id+'/deliver',{items:selected,plan_id:offer.plan_id},'已完成所选项目，费用已入账。')}>
              确认执行并生成账单 {money(selected.reduce((n,i)=>n+offer.offer[i].fee_cents,0))}</button>
            <button disabled={busy} onClick={()=>void post('/'+offer.id+'/cancel',{plan_id:offer.plan_id},'已取消本次报价，未产生费用。')}>取消本次报价</button>
          </>}
        </aside>
      </div>
    </>}
  </div>
}
