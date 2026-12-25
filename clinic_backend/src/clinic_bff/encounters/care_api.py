from datetime import date
from typing import Annotated, Literal
from uuid import UUID
from zoneinfo import ZoneInfo
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request, Query
from psycopg.errors import UniqueViolation
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from ..auth.patient_auth_api import _resolve_local_patient_name
from ..auth.patient_session import patient
from ..auth import doctor_bridge
from ..config import settings
from ..config import transaction
from .encounter_api import (add_event, billing_staff, clinician, find_events, owned_visit, require_doctor, visit_row)

router = APIRouter()


class Fields(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra='forbid')


class MedicalNote(Fields):
    text: str = Field(min_length=1,max_length=5000)
    patient_summary: str = Field(default='',max_length=2000)
    image_asset_ids: list[UUID] = Field(default_factory=list,max_length=30)


class Addendum(MedicalNote):
    previous_note_id: UUID
    reason: str = Field(min_length=1,max_length=400)


class Preparation(Fields):
    room: str = Field(min_length=1,max_length=40)
    allergies_reported: str = Field(default='',max_length=700)
    medications_reported: str = Field(default='',max_length=700)
    handoff: str = Field(default='',max_length=700)


class ToothFinding(Fields):
    tooth: str = Field(pattern=r'^(?:[1-4][1-8]|[5-8][1-5])$')
    finding: str = Field(min_length=1,max_length=400)


class Chart(Fields):
    findings: list[ToothFinding] = Field(min_length=1,max_length=52)
    periodontal_note: str = Field(default='',max_length=1000)


class PlanItem(Fields):
    sku: str | None = None
    quantity: int = Field(default=1, ge=1, le=10)
    name: str = Field(min_length=1,max_length=100)
    region: str = Field(min_length=1,max_length=80)
    fee_cents: int = Field(ge=0,le=10000000,strict=True)
    stage: int = Field(default=1,ge=1,le=30)


class Plan(Fields):
    items: list[PlanItem] = Field(min_length=1,max_length=20)
    discussion: str = Field(default='',max_length=1800)
    valid_until: date | None = None


class Decision(Fields):
    plan_id: UUID
    accepted_items: list[Annotated[int,Field(ge=0,le=19,strict=True)]] = Field(max_length=20)


class Procedure(Fields):
    consent_id: UUID
    item: int = Field(ge=0,le=19,strict=True)
    record: str = Field(default='',max_length=1800)
    material_lot: str = Field(default='',max_length=120)
    patient_instructions: str = Field(default='',max_length=1500)


class Payment(Fields):
    procedure_id: UUID
    receipt_no: str = Field(min_length=1,max_length=100)
    amount_cents: int = Field(gt=0,le=10000000,strict=True)


class Refund(Fields):
    reduce_charge: bool = False
    payment_id: UUID
    receipt_no: str = Field(min_length=1,max_length=100)
    amount_cents: int = Field(gt=0,le=10000000,strict=True)
    reason: str = Field(min_length=1,max_length=400)


class FollowUp(Fields):
    date: date
    instructions: str = Field(min_length=1,max_length=1500)


class FollowUpReply(Fields):
    follow_up_id: UUID
    feedback: str = Field(min_length=1,max_length=1000)


class FollowUpReview(Fields):
    reply_id: UUID
    note: str = Field(min_length=1,max_length=1200)


class Referral(Fields):
    destination: str = Field(min_length=1,max_length=150)
    instructions: str = Field(min_length=1,max_length=1200)


class Cooperation(Fields):
    category: Literal['STERILIZATION','LAB','MATERIAL','REFERRAL_RESULT']
    reference: str = Field(min_length=1,max_length=100)
    state: Literal['REQUESTED','COMPLETED','RETURNED']
    detail: str = Field(min_length=1,max_length=1200)


class Action(Fields):
    kind: Literal['PREPARATION','TOOTH_CHART','NOTE_DRAFT','SIGNED_NOTE','NOTE_ADDENDUM','TREATMENT_PLAN',
                  'PLAN_DECISION','PROCEDURE_DONE','PAYMENT','REFUND','FOLLOW_UP','FOLLOW_UP_REPLY','FOLLOW_UP_REVIEW','REFERRAL','COOPERATION']
    request_id: UUID
    data: dict


TYPES = {'PREPARATION':Preparation,'TOOTH_CHART':Chart,'NOTE_DRAFT':MedicalNote,'SIGNED_NOTE':MedicalNote,
         'NOTE_ADDENDUM':Addendum,'TREATMENT_PLAN':Plan,'PLAN_DECISION':Decision,'PROCEDURE_DONE':Procedure,
         'PAYMENT':Payment,'REFUND':Refund,'FOLLOW_UP':FollowUp,'FOLLOW_UP_REPLY':FollowUpReply,
         'FOLLOW_UP_REVIEW':FollowUpReview,'REFERRAL':Referral,'COOPERATION':Cooperation}
ROLE_ACTIONS = {
    'PATIENT':frozenset({'PLAN_DECISION','FOLLOW_UP_REPLY'}),
    'ADMIN':frozenset({'PAYMENT','REFUND'}),
    'DOCTOR':frozenset(TYPES)-{'PLAN_DECISION','FOLLOW_UP_REPLY','PAYMENT','REFUND'},
    'SYSTEM':frozenset({'PROCEDURE_DONE'}),
    'NURSE':frozenset({'PREPARATION','COOPERATION'}),
}


def field_data(body):
    try:
        return TypeAdapter(TYPES[body.kind]).validate_python(body.data).model_dump(mode='json')
    except ValidationError as exc:
        raise HTTPException(422,'请核对必填信息、金额、日期或牙位格式') from exc


def referenced(events, event_id, kinds):
    match = next((item for item in events if str(item['event_id']) == event_id and item['kind'] in kinds),None)
    if match is None:
        raise HTTPException(409,'找不到与本次就诊关联的有效记录')
    return match


def validate_note(conn, visit, data, events, kind):
    if kind == 'SIGNED_NOTE' and any(row['kind']=='SIGNED_NOTE' for row in events):
        raise HTTPException(409,'病历已签署，请新增补记并保留原版本')
    if kind == 'NOTE_ADDENDUM':
        referenced(events,data['previous_note_id'],{'SIGNED_NOTE','NOTE_ADDENDUM'})
    from .encounter_api import summary_conflicts
    if summary_conflicts(data["text"],data.get("patient_summary","")):
        raise HTTPException(422,"患者摘要牙位或检查结论与签署正文不一致，请核对")
    ids = data['image_asset_ids']
    if ids:
        matched = conn.execute('''SELECT count(*) AS n FROM clinic_image_assets WHERE encounter_id=%s
            AND asset_id=ANY(%s::uuid[]) AND status IN ('REVIEWED','RELEASED')''',(visit['encounter_id'],ids)).fetchone()
        if matched['n'] != len(ids):
            raise HTTPException(409,'病历只能引用本次就诊已复核的影像版本')


def visit_course(conn, visit):
    return conn.execute('''WITH RECURSIVE course AS (
        SELECT encounter_id,previous_encounter_id FROM clinic_encounters WHERE encounter_id=%s
        UNION ALL SELECT p.encounter_id,p.previous_encounter_id FROM clinic_encounters p
        JOIN course c ON p.encounter_id=c.previous_encounter_id
    ) SELECT ev.event_id,ev.kind,ev.payload,ev.created_at FROM clinic_encounter_events ev
      JOIN course USING(encounter_id) ORDER BY ev.created_at,ev.event_id''',(visit['encounter_id'],)).fetchall()


def procedure_details(conn, visit, data):
    course = visit_course(conn,visit)
    decision = referenced(course,data['consent_id'],{'PLAN_DECISION'})['payload']
    plan = referenced(course,decision['plan_id'],{'TREATMENT_PLAN'})
    latest = next(row for row in reversed(course) if row['kind']=='TREATMENT_PLAN')
    latest_decision = next(row for row in reversed(course) if row['kind']=='PLAN_DECISION'
                           and row['payload']['plan_id']==decision['plan_id'])
    if (latest['event_id']!=plan['event_id'] or str(latest_decision['event_id'])!=data['consent_id']
            or data['item'] not in decision['accepted_items']):
        raise HTTPException(409,'该治疗项目需要当前版本的有效同意')
    valid_until = plan['payload'].get('valid_until')
    if valid_until and valid_until < datetime.now(ZoneInfo('Asia/Shanghai')).date().isoformat():
        raise HTTPException(409,'费用方案已过期，请更新方案并重新确认')
    return {**data,'plan_id':decision['plan_id'],'procedure':plan['payload']['items'][data['item']]}


def apply_action(conn, visit, body, role, actor_id):
    if body.kind not in ROLE_ACTIONS[role]:
        raise HTTPException(403,'当前岗位无权记录该操作')
    data = field_data(body)
    if body.kind == 'TREATMENT_PLAN':
        from .patient_billing import catalog_line
        data['items'] = [catalog_line(i['sku'],i['quantity']) if i['sku'] else
                         {k:v for k,v in i.items() if k not in ('sku','quantity')} for i in data['items']]
    prior = conn.execute('''SELECT event_id,kind,payload,actor_id,actor_role,created_at FROM clinic_encounter_events
        WHERE encounter_id=%s AND request_id=%s''',(visit['encounter_id'],body.request_id)).fetchone()
    if prior:
        if (prior['kind']!=body.kind or prior['actor_role']!=role or prior['actor_id']!=str(actor_id)
                or any(prior['payload'].get(key)!=value for key,value in data.items())):
            raise HTTPException(409,'该请求编号已用于其他操作')
        return prior
    kind = body.kind
    signed_states = ('ACTIVE','CLOSED') if kind in ('PAYMENT','REFUND','NOTE_ADDENDUM','FOLLOW_UP_REPLY','FOLLOW_UP_REVIEW') else ('ACTIVE',)
    if role=='NURSE' and kind=='PREPARATION':
        signed_states = ('WAITING','ACTIVE')
    if visit['status'] not in signed_states:
        raise HTTPException(409,'当前就诊状态无法记录该操作')
    events = find_events(conn,visit)
    if kind in ('SIGNED_NOTE','NOTE_ADDENDUM'):
        validate_note(conn,visit,data,events,kind)
    elif kind == 'PLAN_DECISION':
        plan = referenced(events,data['plan_id'],{'TREATMENT_PLAN'})
        if plan['event_id'] != next(row['event_id'] for row in reversed(events) if row['kind']=='TREATMENT_PLAN'):
            raise HTTPException(409,'请查看最新治疗方案')
        if (plan['payload']['valid_until'] and plan['payload']['valid_until'] < datetime.now(ZoneInfo('Asia/Shanghai')).date().isoformat()):
            raise HTTPException(409,'费用方案已过期，请医生更新后确认')
        if any(index>=len(plan['payload']['items']) for index in data['accepted_items']):
            raise HTTPException(422,'治疗项目与方案不匹配')
        data['accepted_items'] = sorted(set(data['accepted_items']))
    elif kind == 'PROCEDURE_DONE':
        data = procedure_details(conn,visit,data)
    elif kind == 'PAYMENT':
        item = referenced(events,data['procedure_id'],{'PROCEDURE_DONE'})['payload']
        payments = [row for row in events if row['kind']=='PAYMENT' and row['payload']['procedure_id']==data['procedure_id']]
        paid_ids = {str(row['event_id']) for row in payments}
        refunded = sum(row['payload']['amount_cents'] for row in events
                       if row['kind']=='REFUND' and row['payload']['payment_id'] in paid_ids)
        rebates = sum(row['payload']['amount_cents'] for row in events
                      if row['kind']=='REBATE' and row['payload']['procedure_id']==data['procedure_id'])
        if data['amount_cents'] + rebates + sum(row['payload']['amount_cents'] for row in payments) - refunded > item['procedure']['fee_cents']:
            raise HTTPException(409,'实收金额超过该已执行项目的剩余应收')
    elif kind == 'REFUND':
        payment = referenced(events,data['payment_id'],{'PAYMENT'})['payload']
        if payment.get('channel') == 'DEMO':
            data['channel']='DEMO'
        refunds = sum(row['payload']['amount_cents'] for row in events
                      if row['kind']=='REFUND' and row['payload']['payment_id']==data['payment_id'])
        if data['amount_cents']+refunds > payment['amount_cents']:
            raise HTTPException(409,'退款金额超过原支付的剩余可退额')
    elif kind == 'FOLLOW_UP_REPLY':
        referenced(events,data['follow_up_id'],{'FOLLOW_UP'})
        data['review_state'] = 'DOCTOR_PENDING'
    elif kind == 'FOLLOW_UP_REVIEW':
        referenced(events,data['reply_id'],{'FOLLOW_UP_REPLY'})
        if any(row['kind']=='FOLLOW_UP_REVIEW' and row['payload']['reply_id']==data['reply_id'] for row in events):
            raise HTTPException(409,'该反馈已处理')
    try:
        event = add_event(conn,visit,kind,role,actor_id,data,body.request_id)
        if kind == 'PROCEDURE_DONE':
            from .patient_billing import issue
            issue(conn,visit,event)
        if kind == 'REFUND' and data['reduce_charge']:
            add_event(conn,visit,'REBATE',role,actor_id,dict(
                procedure_id=payment['procedure_id'],amount_cents=data['amount_cents'],
                refund_id=str(event['event_id']),reason=data['reason']))
        return event
    except UniqueViolation as exc:
        raise HTTPException(409,'凭据已登记或治疗项目已执行') from exc


@router.post('/api/doctor/encounters/{encounter_id}/actions', status_code=201)
def doctor_action(encounter_id: UUID, body: Action, request: Request, actor=Depends(clinician)):
    from .imaging_agent import sync_doctor_exam_to_hub
    try:
        staff_state = doctor_bridge.bridge_state(request)
    except HTTPException:
        staff_state = None

    visit_snapshot = None
    with transaction() as conn:
        visit = visit_row(conn,encounter_id,lock=True)
        require_doctor(visit,actor)
        result = apply_action(conn,visit,body,'DOCTOR',actor['staff_id'])
        visit_snapshot = dict(visit)

    if visit_snapshot and body.kind in ('PREPARATION', 'TOOTH_CHART', 'SIGNED_NOTE', 'NOTE_ADDENDUM', 'TREATMENT_PLAN'):
        sync_doctor_exam_to_hub(
            visit=visit_snapshot,
            event_kind=body.kind,
            event_data=result['payload'] if isinstance(result, dict) and 'payload' in result else body.data,
            doctor_id=str(actor['staff_id']),
            staff_state=staff_state,
        )
    return result


@router.post('/api/clinic/encounters/{encounter_id}/actions', status_code=201)
def patient_action(encounter_id: UUID, body: Action, account=Depends(patient)):
    with transaction() as conn:
        return apply_action(conn,owned_visit(conn,encounter_id,account,lock=True),body,'PATIENT',account['account_id'])


@router.get('/api/desk/settlement')
def settlement_queue(actor=Depends(billing_staff), page: int = Query(1,ge=1)):
    with transaction() as conn:
        visits = conn.execute('''SELECT e.encounter_id,e.status,'档案 '||right(e.patient_uuid::text,8) AS patient_ref,
                   b.updated_at,b.due
            FROM clinic_encounters e JOIN patient_bill_summary b USING(tenant_id,branch_id,encounter_id,patient_uuid)
            WHERE e.branch_id=%s ORDER BY (b.due>0) DESC,b.updated_at DESC,e.encounter_id
            LIMIT 21 OFFSET %s''', (settings().clinic_branch_id, (page-1)*20)).fetchall()
        has_more = len(visits)>20
        visits = visits[:20]
        for visit in visits:
            events = find_events(conn,{**visit,'branch_id':settings().clinic_branch_id})
            visit['events'] = [{key:row[key] for key in ('event_id','kind','created_at','payload')}
                               for row in events if row['kind'] in ('PROCEDURE_DONE','PAYMENT','REFUND','REBATE')]
            for row in visit['events']:
                if row['kind'] == 'PROCEDURE_DONE':
                    row['payload'] = {'procedure':row['payload']['procedure']}
        return {'name':actor['display_name'],'visits':visits,'has_more':has_more,'page':page}


@router.post('/api/desk/settlement/{encounter_id}/actions', status_code=201)
def billing_action(encounter_id: UUID, body: Action, actor=Depends(billing_staff)):
    with transaction() as conn:
        return apply_action(conn,visit_row(conn,encounter_id,lock=True),body,'ADMIN',actor['staff_id'])


def nursing_staff(request: Request):
    return doctor_bridge.actor(request,{'NURSE'})


@router.get('/api/doctor/nursing')
def nursing_queue(actor=Depends(nursing_staff)):
    with transaction() as conn:
        rows = conn.execute('''SELECT encounter_id,patient_uuid,status,'档案 '||right(patient_uuid::text,8) AS patient_ref,created_at
            FROM clinic_encounters WHERE branch_id=%s AND status IN ('WAITING','ACTIVE') ORDER BY arrived_at LIMIT 100''',
            (settings().clinic_branch_id,)).fetchall()
    visits = []
    for row in rows:
        item = dict(row)
        real_name = _resolve_local_patient_name(str(row['patient_uuid']))
        if real_name:
            item['patient_ref'] = f"{real_name}（{str(row['patient_uuid'])[-4:]}）"
        item.pop('patient_uuid', None)
        visits.append(item)
    return {'name':actor['display_name'],'visits':visits}


@router.post('/api/doctor/nursing/{encounter_id}/actions',status_code=201)
def nursing_action(encounter_id: UUID,body: Action,actor=Depends(nursing_staff)):
    with transaction() as conn:
        return apply_action(conn,visit_row(conn,encounter_id,lock=True),body,'NURSE',actor['staff_id'])
