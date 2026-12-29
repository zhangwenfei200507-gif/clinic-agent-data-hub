from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from ..auth import doctor_bridge
from ..auth.patient_auth_api import _resolve_local_patient_name
from ..auth.patient_session import patient
from ..config import settings
from ..config import transaction

router = APIRouter()


def clinician(request: Request):
    return doctor_bridge.actor(request, {'DOCTOR'})


def billing_staff(request: Request):
    return doctor_bridge.actor(request, {'ADMIN'})


def visit_row(conn, encounter_id, *, lock=False):
    row = conn.execute('SELECT * FROM clinic_encounters WHERE branch_id=%s AND encounter_id=%s' +
                       (' FOR UPDATE' if lock else ''), (settings().clinic_branch_id, encounter_id)).fetchone()
    if not row:
        raise HTTPException(404, '没有找到本门店的就诊')
    return row


def require_doctor(visit, actor):
    if visit['assigned_doctor_id'] != str(actor['staff_id']):
        raise HTTPException(404, '该就诊未分配给当前医生')


def owned_visit(conn, encounter_id, account, *, lock=False):
    visit = visit_row(conn, encounter_id, lock=lock)
    if visit['account_id'] != account['account_id']:
        raise HTTPException(404, '没有找到自己的就诊')
    if not conn.execute('''SELECT 1 FROM clinic_patient_profile_links WHERE account_id=%s AND patient_uuid=%s
        AND branch_id=%s AND relation_type='SELF' AND link_status='VERIFIED'
        AND (expires_at IS NULL OR expires_at>now())''',
        (account['account_id'], visit['patient_uuid'], visit['branch_id'])).fetchone():
        raise HTTPException(403, '该就诊的档案授权已失效')
    return visit


def add_event(conn, visit, kind, role, actor_id, payload, request_id=None):
    return conn.execute('''INSERT INTO clinic_encounter_events
        (tenant_id,branch_id,patient_uuid,encounter_id,kind,actor_role,actor_id,request_id,payload)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING event_id,kind,payload,created_at''',
        (visit['tenant_id'], visit['branch_id'], visit['patient_uuid'], visit['encounter_id'], kind,
         role, str(actor_id), request_id, Jsonb(payload))).fetchone()


def find_events(conn, visit):
    return conn.execute('''SELECT event_id,kind,payload,created_at,actor_role,actor_id FROM clinic_encounter_events
        WHERE encounter_id=%s AND branch_id=%s ORDER BY created_at,event_id''',
        (visit['encounter_id'], visit['branch_id'])).fetchall()


def visit_orders(conn, encounter_id, patient_view=False):
    shared = '''o.order_id,o.encounter_id,o.modality,o.region,o.status,o.created_at,t.task_id,t.status AS task_status,
        (o.status='COMPLETED' AND EXISTS(SELECT 1 FROM clinic_image_assets a WHERE a.order_id=o.order_id
            AND a.status='RELEASED')) AS published'''
    fields = shared if patient_view else shared + ',o.priority,o.clinical_question,o.ordered_by,t.assigned_staff_id'
    return conn.execute(f'''SELECT {fields} FROM clinic_imaging_orders o JOIN clinic_imaging_tasks t USING(order_id)
        WHERE o.encounter_id=%s AND o.branch_id=%s ORDER BY o.created_at,o.order_id''',
        (encounter_id, settings().clinic_branch_id)).fetchall()


def patient_visit(visit):
    keys = ('encounter_id','status','intake','created_at','arrived_at','closed_at','previous_encounter_id')
    return {key: visit[key] for key in keys}


def patient_visible_visit(visit):
    return patient_visit(visit)


PATIENT_EVENTS = frozenset({'SIGNED_NOTE','NOTE_ADDENDUM','TREATMENT_PLAN','PLAN_DECISION','PROCEDURE_DONE',
                            'PAYMENT','REFUND','FOLLOW_UP','FOLLOW_UP_REPLY','REFERRAL','DENTAL_3D_RELEASED','CLOSED'})


import re

def _sites(text):
    result = {}
    for match in re.finditer(r'(?<![\d￥¥.])([1-4][1-8])(?!\d)(?=\s*(?:号?牙|[（(]|缺|龋|阻|完好|健康|无|已|未|种植|充填|拔|根管|补|松动|[、,，]))',text):
        fragment = re.split(r'[，。；,;\n、]|[1-4][1-8]',text[match.end():],1)[0]
        result.setdefault(match[1],set()).update(
            key for key,pattern in [('缺失',r'(?<!无)(?<!未)(?<!非)(?:缺牙|缺失|空槽)'),('龋坏',r'(?<!无)(?<!未)(?<!非)龋'),('阻生',r'阻生')]
            if re.search(pattern,fragment) and not re.search(r'未见|否认|排除',fragment))
    return result

def summary_conflicts(text, summary):
    sites = _sites(text)
    return any(site not in sites or not states.issubset(sites[site]) for site, states in _sites(summary).items())

def event_for_patient(event):
    data = {k:event[k] for k in ('event_id','kind','created_at')}
    fields = {
        'SIGNED_NOTE':{'patient_summary'}, 'NOTE_ADDENDUM':{'patient_summary'},
        'DENTAL_3D_RELEASED':{'patient_summary','snapshot_id'},
        'PROCEDURE_DONE':{'procedure','patient_instructions'}, 'REFUND':{'receipt_no','amount_cents'},
        'PAYMENT':{'receipt_no','amount_cents'}, 'FOLLOW_UP_REPLY':{'feedback','review_state'},
    }
    data['payload'] = {k:v for k,v in event['payload'].items() if k in fields.get(event['kind'],event['payload'])}
    if event['kind'] in ('SIGNED_NOTE','NOTE_ADDENDUM') and summary_conflicts(
            event['payload'].get('text',''), data['payload'].get('patient_summary') or ''):
        data['payload']['patient_summary'] = '主治医生已记录本次检查情况。具体牙位请查看医生发布的牙位档案和治疗方案。'
    return data


@router.get('/api/clinic/encounters')
def my_visits(account=Depends(patient)):
    with transaction() as conn:
        rows = conn.execute('''SELECT e.* FROM clinic_encounters e WHERE e.branch_id=%s AND e.account_id=%s
            AND EXISTS(SELECT 1 FROM clinic_patient_profile_links l WHERE l.account_id=e.account_id
                AND l.patient_uuid=e.patient_uuid AND l.branch_id=e.branch_id AND l.relation_type='SELF'
                AND l.link_status='VERIFIED' AND (l.expires_at IS NULL OR l.expires_at>now()))
            ORDER BY e.created_at DESC,e.encounter_id LIMIT 20''',
            (settings().clinic_branch_id, account['account_id'])).fetchall()
        return [dict(patient_visible_visit(visit), orders=visit_orders(conn,visit['encounter_id'],patient_view=True),
                     events=[event_for_patient(event) for event in find_events(conn,visit)
                             if event['kind'] in PATIENT_EVENTS]) for visit in rows]


@router.get('/api/doctor/encounters')
def doctor_queue(actor=Depends(clinician)):
    return visit_queue(actor)


def visit_queue(actor, *, workspace=False):
    with transaction() as conn:
        rows = conn.execute('''SELECT encounter_id,patient_uuid,status,intake,created_at,arrived_at,
            '档案 '||right(patient_uuid::text,8) AS patient_ref FROM clinic_encounters
            WHERE branch_id=%s
              AND (assigned_doctor_id=%s OR (assigned_doctor_id IS NULL AND status IN ('WAITING_VERIFICATION','WAITING')))
            ORDER BY CASE status WHEN 'WAITING' THEN 0 WHEN 'WAITING_VERIFICATION' THEN 1 WHEN 'ACTIVE' THEN 2 ELSE 3 END,
            CASE WHEN status='CLOSED' THEN -extract(epoch FROM created_at) ELSE extract(epoch FROM created_at) END LIMIT 80''',
            (settings().clinic_branch_id, str(actor['staff_id']))).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        real_name = _resolve_local_patient_name(str(row['patient_uuid']))
        if real_name:
            item['patient_ref'] = f"{real_name}（{str(row['patient_uuid'])[-4:]}）"
        if not workspace:
            item.pop('patient_uuid', None)
        result.append(item)
    return result


class VerifyIdentity(BaseModel):
    identity_confirmed: bool = True


@router.post('/api/doctor/encounters/{encounter_id}/start')
def start_visit(encounter_id: UUID, body: VerifyIdentity | None = None, actor=Depends(clinician)):
    with transaction() as conn:
        visit = visit_row(conn, encounter_id, lock=True)
        if visit['status'] == 'ACTIVE':
            require_doctor(visit, actor)
            return patient_visit(visit)
        if body and not body.identity_confirmed:
            raise HTTPException(409,'请先核对就诊人')
        if visit['status'] not in ('WAITING_VERIFICATION','WAITING'):
            raise HTTPException(409, '该就诊当前状态不支持开始接诊')
        if visit['assigned_doctor_id'] and visit['assigned_doctor_id'] != str(actor['staff_id']):
            raise HTTPException(403, '该预约门诊已分配给其他主治医师，当前账号无权接诊')
        visit = conn.execute('''UPDATE clinic_encounters SET status='ACTIVE',assigned_doctor_id=%s,
            arrived_at=COALESCE(arrived_at,now()),arrival_source=COALESCE(arrival_source,'ON_SITE')
            WHERE encounter_id=%s RETURNING *''', (str(actor['staff_id']), encounter_id)).fetchone()
        add_event(conn, visit, 'ENCOUNTER_STARTED', 'DOCTOR', actor['staff_id'], {'arrival_source':visit['arrival_source']})
    return patient_visit(visit)


@router.get('/api/doctor/encounters/{encounter_id}')
def doctor_visit(encounter_id: UUID, actor=Depends(clinician)):
    from ..imaging import ITEM_COLUMNS
    with transaction() as conn:
        visit = visit_row(conn, encounter_id)
        require_doctor(visit, actor)
        external = conn.execute(f'''SELECT {ITEM_COLUMNS} FROM clinic_image_assets a WHERE a.encounter_id=%s
            AND a.branch_id=%s AND a.order_id IS NULL ORDER BY a.created_at''',(encounter_id,visit['branch_id'])).fetchall()
        order_images = conn.execute(f'''SELECT {ITEM_COLUMNS},(a.uploader_id='IMAGING_AI_AGENT' AND a.description_mode='SYNTHETIC_VISION') AS simulated
            FROM clinic_image_assets a WHERE a.encounter_id=%s
            AND a.branch_id=%s AND a.order_id IS NOT NULL AND a.status<>'REVOKED'
            ORDER BY a.created_at DESC''',(encounter_id,visit['branch_id'])).fetchall()
        course = visit_course(conn,visit) if visit['previous_encounter_id'] else []
        from .patient_billing import statement
        return dict(patient_visit(visit), statement=statement(conn,visit), orders=visit_orders(conn, encounter_id), events=find_events(conn,visit),
                    course_events=[event for event in course if event['kind'] in ('TREATMENT_PLAN','PLAN_DECISION','PROCEDURE_DONE')],
                    external_images=external, order_images=order_images)


@router.get('/api/doctor/encounters/{encounter_id}/clinical-brief')
def doctor_clinical_brief(encounter_id: UUID, request: Request, actor=Depends(clinician)):
    from .imaging_agent import build_clinical_brief
    try:
        staff_state = doctor_bridge.bridge_state(request)
    except HTTPException:
        staff_state = None
    with transaction() as conn:
        visit = visit_row(conn, encounter_id)
        require_doctor(visit, actor)
        return build_clinical_brief(conn, visit, staff_state=staff_state)


class OrderInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra='forbid')
    modality: Literal['PANORAMIC','PERIAPICAL','PHOTO','OTHER']
    region: str = Field(min_length=1,max_length=80)
    clinical_question: str = Field(min_length=1,max_length=500)
    priority: Literal['NORMAL','URGENT'] = 'NORMAL'
    idempotency_key: UUID
    auto_imaging_agent: bool = False


@router.post('/api/doctor/encounters/{encounter_id}/imaging-orders', status_code=201)
def issue_order(encounter_id: UUID, body: OrderInput, request: Request, actor=Depends(clinician)):
    try:
        staff_state = doctor_bridge.bridge_state(request)
    except HTTPException:
        staff_state = None
    return create_imaging_order(encounter_id, body, actor, staff_state)


def create_imaging_order(encounter_id, body, actor, staff_state):
    from .imaging_agent import run_imaging_agent_and_hub_3d_clean
    if body.auto_imaging_agent:
        from .imaging_agent import layout
        try:
            layout(body.modality,body.region)
        except ValueError as exc:
            raise HTTPException(422,str(exc)) from exc
    created_visit = None
    created_order = None
    created_task = None
    with transaction() as conn:
        visit = visit_row(conn, encounter_id, lock=True)
        require_doctor(visit, actor)
        prior = conn.execute('''SELECT o.*,t.task_id FROM clinic_imaging_orders o JOIN clinic_imaging_tasks t USING(order_id)
            WHERE o.encounter_id=%s AND o.idempotency_key=%s''', (encounter_id,body.idempotency_key)).fetchone()
        if prior:
            if any(prior[key] != value for key,value in body.model_dump(exclude={'idempotency_key','auto_imaging_agent'}).items()):
                raise HTTPException(409, '同一请求编号已经签发其他内容')
            return {key:prior[key] for key in ('order_id','task_id','status')}
        if visit['status'] != 'ACTIVE':
            raise HTTPException(409, '开始接诊后才可签发检查')
        order = conn.execute('''INSERT INTO clinic_imaging_orders(tenant_id,branch_id,patient_uuid,encounter_id,
            idempotency_key,modality,region,clinical_question,priority,ordered_by)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING order_id,status''',
            (visit['tenant_id'],visit['branch_id'],visit['patient_uuid'],encounter_id,body.idempotency_key,
             body.modality,body.region,body.clinical_question,body.priority,str(actor['staff_id']))).fetchone()
        task = conn.execute('''INSERT INTO clinic_imaging_tasks(tenant_id,branch_id,order_id) VALUES(%s,%s,%s)
            RETURNING task_id''', (visit['tenant_id'],visit['branch_id'],order['order_id'])).fetchone()
        add_event(conn,visit,'IMAGING_ORDER_ISSUED','DOCTOR',actor['staff_id'],
                  {'order_id':str(order['order_id']),'task_id':str(task['task_id']),
                   'auto_imaging_agent': body.auto_imaging_agent})
        created_visit = dict(visit)
        created_order = dict(order)
        created_task = dict(task)

    if body.auto_imaging_agent and created_visit and created_order and created_task:
        return run_imaging_agent_and_hub_3d_clean(
            visit=created_visit,
            order_id=str(created_order['order_id']),
            task_id=str(created_task['task_id']),
            modality=body.modality,
            region=body.region,
            clinical_question=body.clinical_question,
            doctor_actor=actor,
            staff_state=staff_state,
        )
    return {**created_order, **created_task}


class Reason(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    reason: str = Field(min_length=1,max_length=300)


@router.post('/api/doctor/encounters/{encounter_id}/imaging-orders/{order_id}/cancel')
def cancel_order(encounter_id: UUID, order_id: UUID, body: Reason, actor=Depends(clinician)):
    with transaction() as conn:
        visit = visit_row(conn,encounter_id,lock=True)
        require_doctor(visit,actor)
        order = conn.execute('SELECT status FROM clinic_imaging_orders WHERE order_id=%s AND encounter_id=%s FOR UPDATE',
                             (order_id,encounter_id)).fetchone()
        if not order:
            raise HTTPException(404,'未找到该检查单')
        if order['status'] == 'COMPLETED':
            raise HTTPException(409,'检查已签署，请通过病历补记处理')
        if order['status'] == 'ISSUED':
            conn.execute("UPDATE clinic_imaging_orders SET status='CANCELLED' WHERE order_id=%s",(order_id,))
            conn.execute("UPDATE clinic_imaging_tasks SET status='CANCELLED',updated_at=now() WHERE order_id=%s",(order_id,))
            add_event(conn,visit,'IMAGING_ORDER_CANCELLED','DOCTOR',actor['staff_id'],{'order_id':str(order_id),'reason':body.reason})
        return {'status':'CANCELLED'}


@router.post('/api/doctor/encounters/{encounter_id}/close')
def close_visit(encounter_id: UUID, actor=Depends(clinician)):
    with transaction() as conn:
        visit = visit_row(conn,encounter_id,lock=True)
        require_doctor(visit,actor)
        if visit['status'] == 'CLOSED':
            return patient_visit(visit)
        if visit['status'] != 'ACTIVE' or not any(event['kind']=='SIGNED_NOTE' for event in find_events(conn,visit)):
            raise HTTPException(409,'请签署门诊病历后结案')
        if any(order['status']=='ISSUED' for order in visit_orders(conn,encounter_id)):
            raise HTTPException(409,'请处理尚未完成的检查单后结案')
        visit = conn.execute("UPDATE clinic_encounters SET status='CLOSED',closed_at=%s WHERE encounter_id=%s RETURNING *",
                             (datetime.now(timezone.utc),encounter_id)).fetchone()
        add_event(conn,visit,'CLOSED','DOCTOR',actor['staff_id'],{})
        return patient_visit(visit)




PROGRESS = re.compile(r'(?:(?:请问)?(?:查询|查看)?(?:我(?:的|现在)?)?(?:就诊|检查|拍片)(?:现在)?(?:进度|状态|到哪一步了)|'
                      r'我(?:现在|下一步)该去哪里|现在轮到我了吗|我的片子出来了吗|我的影像发布了吗)')


def clinic_progress(conn, thread, message):
    """前台 Agent 的进度查询使用实时就诊状态，回复仅包含患者端已可见的信息。"""
    if not PROGRESS.fullmatch(message.strip().rstrip('？?。！!')):
        return None
    if not thread['patient_uuid']:
        return '请先选择或新建本人患者档案，再查看诊所诊疗进度。'
    visit = conn.execute('''SELECT e.encounter_id,e.status FROM clinic_encounters e WHERE e.branch_id=%s
        AND e.patient_uuid=%s AND e.account_id=%s AND EXISTS(SELECT 1 FROM clinic_patient_profile_links l
            WHERE l.account_id=e.account_id AND l.patient_uuid=e.patient_uuid AND l.branch_id=e.branch_id
            AND l.relation_type='SELF' AND l.link_status='VERIFIED' AND (l.expires_at IS NULL OR l.expires_at>now()))
        ORDER BY e.created_at DESC LIMIT 1''',
        (settings().clinic_branch_id,thread['patient_uuid'],thread['account_id'])).fetchone()
    if not visit:
        return '目前还没有进行中的门诊就诊记录，您可以直接在线预约门诊或继续向我咨询。'
    status = visit['status']
    if status in ('WAITING_VERIFICATION', 'WAITING'):
        return '您的预约已同步至接诊医生队列，请等候医生接诊。'
    orders = visit_orders(conn,visit['encounter_id'],patient_view=True)
    pending = [order for order in orders if order['status']=='ISSUED']
    if any(order['task_status'] in ('QUEUED','CLAIMED') for order in pending):
        return '医生已签发影像检查，请在「本次就诊」查看检查号并到影像室核对。'
    if pending:
        return '影像检查仍在院内处理中，请在「本次就诊」关注下一步安排。'
    if any(order['published'] for order in orders):
        return '本次已有影像发布，可在「本次就诊」打开患者版影像。'
    if any(order['status']=='COMPLETED' for order in orders):
        return '医生已完成此次影像复核。诊所发布后，可在「本次就诊」打开患者版影像。'
    if status == 'ACTIVE':
        return '医生已接诊，请在「本次就诊」查看当前安排。'
    return '最近一次门诊已结束，请在「本次就诊」查看就诊小结和复诊安排。'

# --- Merged from care_api.py ---
from datetime import date
from typing import Annotated, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Request, Query
from psycopg.errors import UniqueViolation
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from ..auth.patient_session import patient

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



