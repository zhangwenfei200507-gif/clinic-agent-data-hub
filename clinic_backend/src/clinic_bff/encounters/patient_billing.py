"""同一就诊事件流生成报价、交付、应收与收据。金额全程使用整数分。"""
from datetime import date
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from psycopg.types.json import Jsonb
from pydantic import Field

from ..auth.patient_session import patient, local_patient_demo
from ..config import settings
from ..config import transaction
from .encounter_api import Action, Fields, apply_action

from .encounter_api import billing_staff, add_event, find_events, owned_visit, clinician

router = APIRouter()
CASES = {
    'surgery': ('口腔手术', 30000, 'RX-DEMO'),
    'exam': ('口腔检查', 12000, 'RX-RINSE'),
    'ortho': ('正畸复诊', 15000, 'ELASTIC'),
}


class Visit(Fields):
    request_id: UUID
    patient_uuid: UUID
    case: Literal['surgery','exam','ortho']


class Delivery(Fields):
    request_id: UUID
    plan_id: UUID
    items: list[int] = Field(min_length=1, max_length=20)


class Payment(Fields):
    request_id: UUID
    amount_cents: int = Field(strict=True,gt=0)
    expected_due: int = Field(strict=True,gt=0)


def demo_account(request: Request, account=Depends(patient)):
    if not local_patient_demo(request):
        raise HTTPException(404,'仅限本地演示')
    return account


def authorize(conn, account, pid):
    row=conn.execute("""SELECT 1 FROM clinic_patient_profile_links l JOIN clinic_demo_patients p USING(patient_uuid)
        WHERE l.account_id=%s AND l.patient_uuid=%s AND l.branch_id=%s
        AND l.link_status='VERIFIED' AND l.relation_type='SELF'
        AND (l.expires_at IS NULL OR l.expires_at>now())""",
        (account['account_id'],pid,settings().clinic_branch_id)).fetchone()
    if not row:
        raise HTTPException(403,'请先选择本人已绑定的演示档案')


def balance(conn, pid):
    row=conn.execute("""SELECT coalesce(sum(CASE kind WHEN 'PAYMENT' THEN 1 ELSE -1 END *
        (payload->>'amount_cents')::bigint),0) AS used FROM clinic_encounter_events
        WHERE patient_uuid=%s AND branch_id=%s AND kind IN ('PAYMENT','REFUND')
        AND payload->>'channel'='DEMO'""",(pid,settings().clinic_branch_id)).fetchone()
    return 100000-int(row['used'])


def statement(conn, visit):
    events=find_events(conn,visit)
    plan=next((x for x in reversed(events) if x['kind']=='TREATMENT_PLAN'),None)
    lines=[]
    receipts=[]
    for event in events:
        data=event['payload']
        if event['kind']=='PROCEDURE_DONE':
            eid=str(event['event_id'])
            payments={str(e['event_id']):e['payload']['amount_cents'] for e in events
                      if e['kind']=='PAYMENT' and e['payload']['procedure_id']==eid}
            paid=sum(payments.values())-sum(e['payload']['amount_cents'] for e in events
                if e['kind']=='REFUND' and e['payload']['payment_id'] in payments)
            rebate=sum(e['payload']['amount_cents'] for e in events
                if e['kind']=='REBATE' and e['payload']['procedure_id']==eid)
            line=data['procedure']
            lines.append(dict(line,id=eid,paid=paid,rebate=rebate,due=line['fee_cents']-paid-rebate))
        if event['kind'] in ('PAYMENT','REFUND'):
            receipts.append(dict(kind=event['kind'],amount=data['amount_cents'],
                                 no=data['receipt_no'],at=event['created_at']))
    offer=[]
    if plan and visit['status']=='ACTIVE' and plan['payload'].get('demo_case'):
        offer=plan['payload']['items']
    return dict(id=visit['encounter_id'],at=visit['created_at'],lines=lines,
                plan_id=plan['event_id'] if plan else None,offer=offer,receipts=receipts,
                due=sum(i['due'] for i in lines), paid=sum(i['paid'] for i in lines))


def replay(conn,account,op,body):
    # 串行化同账号确认动作，避免一个钱包跨就诊重复支出。
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,1))",(str(account['account_id']),))
    prev=conn.execute("""SELECT * FROM clinic_bill_requests WHERE account_id=%s AND branch_id=%s
        AND request_id=%s""",(account['account_id'],settings().clinic_branch_id,body.request_id)).fetchone()
    if prev and (prev['operation']!=op or prev['payload']!=body.model_dump(mode='json')):
        raise HTTPException(409,'该请求号已用于其他操作')
    return prev


def finish(conn,v,op,body):
    conn.execute("""INSERT INTO clinic_bill_requests
        (tenant_id,branch_id,account_id,request_id,encounter_id,operation,payload)
        VALUES(%s,%s,%s,%s,%s,%s,%s)""",(v['tenant_id'],v['branch_id'],v['account_id'],
        body.request_id,v['encounter_id'],op,Jsonb(body.model_dump(mode='json'))))
    return statement(conn,v)


@router.get('/api/clinic/bills')
def bills(patient_uuid:UUID,account=Depends(demo_account)):
    with transaction() as conn:
        authorize(conn,account,patient_uuid)
        visits=conn.execute("""SELECT * FROM clinic_encounters WHERE branch_id=%s AND account_id=%s
            AND patient_uuid=%s ORDER BY created_at DESC""",
            (settings().clinic_branch_id,account['account_id'],patient_uuid)).fetchall()
        items=[statement(conn,v) for v in visits]
        return dict(in_progress=any(v['status'] in ('WAITING_VERIFICATION','WAITING','ACTIVE') for v in visits),
                    balance=balance(conn,patient_uuid),bills=[i for i in items if i['lines'] or i['offer']],
                    cases=[dict(id=k,name=v[0],price=v[1],product=catalog_line(v[2],1)) for k,v in CASES.items()])


@router.post('/api/clinic/bills/visit')
def visit(body:Visit,account=Depends(demo_account)):
    with transaction() as conn:
        prev=replay(conn,account,'visit',body)
        authorize(conn,account,body.patient_uuid)
        if prev:
            return statement(conn,owned_visit(conn,prev['encounter_id'],account))
        seed(conn)
        branch=settings().clinic_branch_id
        v=conn.execute("""SELECT * FROM clinic_encounters WHERE branch_id=%s AND patient_uuid=%s
            AND status IN ('WAITING_VERIFICATION','WAITING','ACTIVE') FOR UPDATE""",
            (branch,body.patient_uuid)).fetchone()
        if v:
            owned_visit(conn,v['encounter_id'],account)
            if statement(conn,v)['offer']:
                return finish(conn,v,'visit',body)
            raise HTTPException(409,'已有进行中的就诊，请先在「就诊」查看当前方案。')
        name,price,sku=CASES[body.case]
        v=conn.execute("""INSERT INTO clinic_encounters(tenant_id,branch_id,patient_uuid,account_id,status,intake)
            VALUES(%s,%s,%s,%s,'ACTIVE',%s) RETURNING *""",
            (account['tenant_id'],branch,body.patient_uuid,account['account_id'],'直接就诊 · '+name)).fetchone()
        add_event(conn,v,'TREATMENT_PLAN','SYSTEM','DEMO_CASE',{
            'demo_case':body.case,'valid_until':None,'discussion':'门诊标准收费项目，物品可按需勾选。',
            'items':[dict(name=name,fee_cents=price,region='门诊项目',stage=1),catalog_line(sku,1)]})
        return finish(conn,v,'visit',body)


@router.post('/api/clinic/bills/{vid}/deliver')
def deliver(vid:UUID,body:Delivery,account=Depends(demo_account)):
    op='deliver:'+str(vid)
    with transaction() as conn:
        prior=replay(conn,account,op,body)
        v=owned_visit(conn,vid,account,lock=True)
        authorize(conn,account,v['patient_uuid'])
        bill=statement(conn,v)
        if prior:
            return bill
        if not bill['offer'] or bill['plan_id']!=body.plan_id:
            raise HTTPException(409,'当前项目已处理或报价已更新')
        ids=sorted(set(body.items))
        if ids[0]<0 or ids[-1]>=len(bill['offer']):
            raise HTTPException(422,'请核对项目')
        consent=apply_action(conn,v,Action(kind='PLAN_DECISION',request_id=uuid4(),
            data=dict(plan_id=str(body.plan_id),accepted_items=ids)),'PATIENT',account['account_id'])
        for i in ids:
            apply_action(conn,v,Action(kind='PROCEDURE_DONE',request_id=uuid4(),
                data=dict(consent_id=str(consent['event_id']),item=i,record='本地体验完成')),
                'SYSTEM','DEMO_CASE')
        conn.execute("UPDATE clinic_encounters SET status='CLOSED',closed_at=now() WHERE encounter_id=%s",(vid,))
        return finish(conn,dict(v,status='CLOSED'),op,body)


@router.post('/api/clinic/bills/{vid}/pay')
def pay(vid:UUID,body:Payment,account=Depends(demo_account)):
    op='pay:'+str(vid)
    with transaction() as conn:
        prior=replay(conn,account,op,body)
        v=owned_visit(conn,vid,account,lock=True)
        authorize(conn,account,v['patient_uuid'])
        bill=statement(conn,v)
        if prior:
            return bill
        remaining=body.amount_cents
        if body.expected_due!=bill['due'] or remaining>bill['due']:
            raise HTTPException(409,'应付金额已变更，请刷新账单')
        if balance(conn,v['patient_uuid'])<remaining:
            raise HTTPException(409,'演示余额不足')
        for line in bill['lines']:
            amount=min(remaining,line['due'])
            if amount>0:
                add_event(conn,v,'PAYMENT','PATIENT',account['account_id'],dict(
                    procedure_id=line['id'],amount_cents=amount,receipt_no='DEMO-'+uuid4().hex,
                    group_id=str(body.request_id),channel='DEMO'))
                remaining-=amount
        return finish(conn,v,op,body)


@router.get('/api/doctor/delivery-items')
def options(actor=Depends(clinician)):
    if not enabled():
        return []
    with transaction() as conn:
        return inventory(conn)


class Supply(Fields):
    request_id: UUID
    sku: str
    quantity: int = Field(strict=True, gt=0, le=10000)
    lot: str = Field(pattern=r'^[a-zA-Z0-9_-]{1,40}$')
    expires: date


@router.get('/api/desk/stock')
def stock(actor=Depends(billing_staff)):
    if not enabled():
        raise HTTPException(404, '仅限本地演示')
    with transaction() as conn:
        return inventory(conn)


@router.post('/api/desk/stock')
def replenish(body: Supply, actor=Depends(billing_staff)):
    if not enabled():
        raise HTTPException(404, '仅限本地演示')
    cfg = settings()
    scope = (cfg.clinic_tenant_id, cfg.clinic_branch_id)
    with transaction() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,2))", (str(body.request_id),))
        prior = conn.execute("""SELECT sku,lot,quantity,expires FROM clinic_delivery_moves
            JOIN clinic_delivery_lots USING(tenant_id,branch_id,sku,lot)
            WHERE tenant_id=%s AND branch_id=%s AND source_id=%s""", (*scope,body.request_id)).fetchone()
        if prior:
            if prior != body.model_dump(exclude={'request_id'}):
                raise HTTPException(409,'该请求号已用于其他入库操作')
            return {'recorded': True}
        if body.sku not in CATALOG or body.expires < conn.execute('SELECT CURRENT_DATE AS today').fetchone()['today']:
            raise HTTPException(422,'请选择可发放的物品和有效日期')
        lot = conn.execute("""INSERT INTO clinic_delivery_lots(tenant_id,branch_id,sku,lot,expires,remaining)
            VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT(tenant_id,branch_id,sku,lot)
            DO UPDATE SET remaining=clinic_delivery_lots.remaining+excluded.remaining
            WHERE clinic_delivery_lots.expires=excluded.expires RETURNING lot""",
            (*scope,body.sku,body.lot,body.expires,body.quantity)).fetchone()
        if not lot:
            raise HTTPException(409,'同一批号已有不同的有效期')
        conn.execute("""INSERT INTO clinic_delivery_moves(tenant_id,branch_id,sku,lot,source_id,quantity)
            VALUES (%s,%s,%s,%s,%s,%s)""",(*scope,body.sku,body.lot,body.request_id,body.quantity))
        return {'recorded': True}


class CancelQuote(Fields):
    request_id: UUID
    plan_id: UUID


@router.post('/api/clinic/bills/{vid}/cancel')
def cancel_quote(vid: UUID, body: CancelQuote, account=Depends(demo_account)):
    op='cancel:'+str(vid)
    with transaction() as conn:
        prior=replay(conn,account,op,body)
        v=owned_visit(conn,vid,account,lock=True)
        authorize(conn,account,v['patient_uuid'])
        bill=statement(conn,v)
        if prior:
            return bill
        if bill['plan_id'] != body.plan_id or not bill['offer'] or bill['lines']:
            raise HTTPException(409,'仅能取消尚未执行的演示报价')
        add_event(conn,v,'QUOTE_CANCELLED','PATIENT',account['account_id'],dict(plan_id=str(body.plan_id)))
        conn.execute("UPDATE clinic_encounters SET status='CANCELLED' WHERE encounter_id=%s",(vid,))
        return finish(conn,dict(v,status='CANCELLED'),op,body)


class CheckIn(Fields):
    patient_uuid: UUID
    request_id: UUID
    intake: str = Field(min_length=1,max_length=200)


@router.post('/api/clinic/bills/check-in')
def direct_check_in(body: CheckIn, account=Depends(demo_account)):
    if not body.intake.strip():
        raise HTTPException(422,'请填写本次就诊需求')
    with transaction() as conn:
        prev=replay(conn,account,'check-in',body)
        authorize(conn,account,body.patient_uuid)
        if prev:
            return statement(conn,owned_visit(conn,prev['encounter_id'],account))
        v=conn.execute("""INSERT INTO clinic_encounters(tenant_id,branch_id,patient_uuid,account_id,status,intake)
            VALUES(%s,%s,%s,%s,'WAITING',%s)
            ON CONFLICT (tenant_id,branch_id,patient_uuid) WHERE status IN ('WAITING_VERIFICATION','WAITING','ACTIVE')
            DO NOTHING RETURNING *""",(account['tenant_id'],settings().clinic_branch_id,body.patient_uuid,
                                         account['account_id'],body.intake.strip())).fetchone()
        if not v:
            raise HTTPException(409,'当前已有待接诊或进行中的就诊，请刷新后查看')
        add_event(conn,v,'CHECK_IN_REQUEST','PATIENT',account['account_id'],{})
        return finish(conn,v,'check-in',body)


"""仅限本地合成患者。只有交付到患者手里的物品进入领用账。"""


# 单价单位为分，示例药品没有真实处方或用药含义。
CATALOG = {
    'RX-DEMO': ('口服抗菌药 A', '盒', 2000, 30),
    'RX-RINSE': ('复方含漱液 B', '瓶', 1800, 24),
    'RX-GEL': ('口腔修复凝胶 C', '支', 2600, 12),
    'ELASTIC': ('正畸牵引圈', '包', 1200, 60),
    'WAX': ('正畸保护蜡', '盒', 1500, 20),
    'BRUSH': ('牙间隙刷', '盒', 2200, 18),
    'FLOSS': ('牙线', '盒', 1600, 40),
    'RETAINER': ('保持器收纳盒', '个', 1000, 16),
    'CLEAN': ('保持器清洁片', '盒', 3000, 15),
    'KIT': ('术后护理包', '套', 2500, 12),
}


def enabled():
    cfg = settings()
    return cfg.app_env == 'local_dev' and cfg.clinic_patient_demo_login


def catalog_line(sku, quantity):
    if not enabled() or sku not in CATALOG or not 1 <= quantity <= 10:
        raise HTTPException(422, '请核对交付物品与数量')
    name, unit, price, _ = CATALOG[sku]
    return dict(sku=sku, name=name, unit=unit, quantity=quantity, unit_cents=price,
                region='患者领取', stage=1, fee_cents=price*quantity)


def seed(conn):
    cfg=settings()
    for sku, (_, _, _, count) in CATALOG.items():
        conn.execute("""WITH added AS (
            INSERT INTO clinic_delivery_lots(tenant_id,branch_id,sku,lot,expires,remaining)
            VALUES(%s,%s,%s,'DEMO-01',CURRENT_DATE+365,%s) ON CONFLICT DO NOTHING RETURNING *)
            INSERT INTO clinic_delivery_moves(tenant_id,branch_id,sku,lot,source_id,quantity)
            SELECT tenant_id,branch_id,sku,lot,%s,remaining FROM added""",
            (cfg.clinic_tenant_id,cfg.clinic_branch_id,sku,count,uuid4()))


def inventory(conn):
    seed(conn)
    rows=conn.execute("""SELECT sku,sum(remaining) AS n, min(expires) FILTER (WHERE remaining>0) AS next_expiry
          FROM clinic_delivery_lots WHERE branch_id=%s AND expires>=CURRENT_DATE GROUP BY sku""",
          (settings().clinic_branch_id,)).fetchall()
    counts={r['sku']:r for r in rows}
    return [dict(catalog_line(sku,1), remaining=counts.get(sku,{}).get('n',0),
                 expires=counts.get(sku,{}).get('next_expiry')) for sku in CATALOG]


def issue(conn, visit, execution):
    line=execution['payload']['procedure']
    sku=line.get('sku')
    if not sku:
        return
    if not enabled() or not conn.execute('SELECT 1 FROM clinic_demo_patients WHERE patient_uuid=%s',
                                         (visit['patient_uuid'],)).fetchone():
        raise HTTPException(403,'仅支持合成患者演示领用')
    needed=line['quantity']
    seed(conn)
    key=(visit['tenant_id'],visit['branch_id'],sku)
    lots=conn.execute("""SELECT lot,remaining FROM clinic_delivery_lots
        WHERE tenant_id=%s AND branch_id=%s AND sku=%s AND expires>=CURRENT_DATE AND remaining>0
        ORDER BY expires,lot FOR UPDATE""",key).fetchall()
    for row in lots:
        n=min(needed,row['remaining'])
        conn.execute("""UPDATE clinic_delivery_lots SET remaining=remaining-%s
            WHERE tenant_id=%s AND branch_id=%s AND sku=%s AND lot=%s""",(n,*key,row['lot']))
        conn.execute("""INSERT INTO clinic_delivery_moves(tenant_id,branch_id,sku,lot,source_id,quantity)
            VALUES(%s,%s,%s,%s,%s,%s)""",(*key,row['lot'],execution['event_id'],-n))
        needed-=n
        if not needed:
            return
    raise HTTPException(409, line['name']+'可发数量不足，本次没有扣库或新增收费')
