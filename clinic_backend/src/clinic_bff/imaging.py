from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from psycopg.types.json import Jsonb
from starlette.concurrency import run_in_threadpool

from .auth.doctor_bridge import actor
from .auth.patient_session import patient
from .config import settings
from .config import transaction
from .imaging_media import BLOCKED_IMAGE_QUALITY, VisionAssessment, prepare_image, receive_image, synthetic_appearance, vision_enabled


router = APIRouter()
Modality = Literal['PHOTO', 'PANORAMIC', 'PERIAPICAL', 'OTHER']
OWN_PROFILE = """EXISTS (SELECT 1 FROM clinic_patient_profile_links l
    WHERE l.tenant_id=t.tenant_id AND l.branch_id=t.branch_id AND l.patient_uuid=t.patient_uuid
      AND l.account_id=t.account_id AND l.relation_type='SELF' AND l.link_status='VERIFIED'
      AND (l.expires_at IS NULL OR l.expires_at>now()))"""
AVAILABLE_ENCOUNTER = f"""t.patient_uuid IS NOT NULL AND {OWN_PROFILE}
    AND clinic_image_patient_is_synthetic(t.patient_uuid) IS NOT NULL"""
ITEM_COLUMNS = """a.asset_id,a.thread_id,'档案 '||right(a.patient_uuid::text,8) AS patient_ref,
    a.modality,a.mime_type,a.width,a.height,a.byte_size,COALESCE(a.approved_description,a.description) AS description,
    a.description_mode,a.quality_status,a.uploader_role,
    a.status,a.review_note,a.created_at,a.reviewed_at,a.released_at,a.order_id,a.encounter_id"""
ITEM_FROM = """FROM clinic_image_assets a LEFT JOIN clinic_consult_threads t
    ON t.tenant_id=a.tenant_id AND t.thread_id=a.thread_id AND t.branch_id=a.branch_id AND t.patient_uuid=a.patient_uuid
    LEFT JOIN clinic_encounters e ON e.tenant_id=a.tenant_id AND e.encounter_id=a.encounter_id
    AND e.branch_id=a.branch_id AND e.patient_uuid=a.patient_uuid
    LEFT JOIN clinic_imaging_orders io ON io.tenant_id=a.tenant_id AND io.order_id=a.order_id"""
ITEM_ACCOUNT = 'COALESCE(e.account_id,t.account_id)'
ITEM_DOCTOR = 'COALESCE(e.assigned_doctor_id,t.assigned_doctor_id)'
ITEM_ACCESS = f"""clinic_image_patient_is_synthetic(a.patient_uuid) IS NOT NULL AND EXISTS (
    SELECT 1 FROM clinic_patient_profile_links l WHERE l.tenant_id=a.tenant_id AND l.branch_id=a.branch_id
    AND l.patient_uuid=a.patient_uuid AND l.account_id={ITEM_ACCOUNT} AND l.relation_type='SELF'
    AND l.link_status='VERIFIED' AND (l.expires_at IS NULL OR l.expires_at>now()))"""
STAFF_ITEM_FIELDS = ',a.description AS draft_description,a.original_for_asset_id'
WAITING_FOR_ORIGINAL = {'PENDING_REVIEW', 'REJECTED'}


def imaging_actor(request: Request):
    return actor(request, {'IMAGING', 'DOCTOR'})


def require_role(principal, role):
    if principal['role'] != role:
        raise HTTPException(403, '当前岗位无权执行此影像操作')


def encounter(conn, thread_id, *, patient_account=None, doctor_id=None):
    query = f"""SELECT t.*,clinic_image_patient_is_synthetic(t.patient_uuid) AS is_synthetic
        FROM clinic_consult_threads t WHERE t.thread_id=%s AND t.branch_id=%s
          AND t.assigned_doctor_id IS NOT NULL AND {AVAILABLE_ENCOUNTER}"""
    args = [thread_id, settings().clinic_branch_id]
    if patient_account is not None:
        query += " AND t.account_id=%s AND t.status='DOCTOR_ACTIVE'"
        args.append(patient_account)
    else:
        query += " AND t.status IN ('DOCTOR_ACTIVE','RESOLVED')"
        if doctor_id is not None:
            query += ' AND t.assigned_doctor_id=%s'
            args.append(doctor_id)
    row = conn.execute(query, args).fetchone()
    if row is None:
        raise HTTPException(404, '未找到可办理影像的就诊会话')
    return row


def encounters(*, patient_account=None, doctor_id=None):
    query = f"""SELECT t.thread_id,'档案 '||right(t.patient_uuid::text,8) AS patient_ref,
        t.status,t.last_message_at AS updated_at FROM clinic_consult_threads t
        WHERE t.branch_id=%s AND {AVAILABLE_ENCOUNTER} AND t.assigned_doctor_id IS NOT NULL"""
    args = [settings().clinic_branch_id]
    if patient_account is not None:
        query += " AND t.account_id=%s AND t.status='DOCTOR_ACTIVE'"
        args.append(patient_account)
    else:
        query += " AND t.status IN ('DOCTOR_ACTIVE','RESOLVED')"
        if doctor_id is not None:
            query += ' AND t.assigned_doctor_id=%s'
            args.append(doctor_id)
    with transaction() as conn:
        return conn.execute(query + ' ORDER BY t.last_message_at DESC LIMIT 100', args).fetchall()


def audit(conn, asset, actor_role, actor_id, action, details=None):
    tenant_id = settings().clinic_tenant_id
    actor_type = 'SYSTEM' if actor_role == 'IMAGING' else actor_role
    conn.execute("""INSERT INTO clinic_platform_audit_log
        (tenant_id,actor_type,actor_id,action,target_ref,decision,detail)
        VALUES(%s,%s,%s,%s,%s,'ALLOW',%s)""",
        (tenant_id, actor_type, str(actor_id), action, str(asset['asset_id']),
         Jsonb({'role':actor_role,'thread_id':str(asset['thread_id']) if asset['thread_id'] else None,
                'order_id':str(asset['order_id']) if asset['order_id'] else None,**(details or {})})))


def fetch_asset(conn, asset_id, *, patient_account=None, doctor_id=None, file=False, lock=False):
    columns = ITEM_COLUMNS + (',a.image_data' if file else '')
    if patient_account is None and not file:
        columns += STAFF_ITEM_FIELDS
    query = f'SELECT {columns} {ITEM_FROM} WHERE a.asset_id=%s AND a.branch_id=%s AND {ITEM_ACCESS}'
    args = [asset_id, settings().clinic_branch_id]
    if patient_account is not None:
        query += f""" AND {ITEM_ACCOUNT}=%s AND (a.order_id IS NULL OR io.status='COMPLETED') AND (a.status='RELEASED' OR
            (a.uploader_role='PATIENT' AND a.uploader_id={ITEM_ACCOUNT}::text AND a.status<>'REVOKED'))"""
        args.append(patient_account)
    if doctor_id is not None:
        query += f' AND {ITEM_DOCTOR}=%s'
        args.append(doctor_id)
    row = conn.execute(query + (' FOR UPDATE OF a' if lock else ''), args).fetchone()
    if not row:
        raise HTTPException(404, '未找到可访问的影像')
    if patient_account is not None and row['status'] != 'RELEASED':
        row['review_note'] = None
    return row


def matching_asset(conn, thread_id, modality, kind, digest):
    return conn.execute(f"""SELECT {ITEM_COLUMNS} FROM clinic_image_assets a
        WHERE a.branch_id=%s AND a.thread_id=%s AND a.modality=%s AND a.uploader_role=%s AND a.digest=%s
          AND a.original_for_asset_id IS NULL""",
        (settings().clinic_branch_id,thread_id,modality,kind,digest)).fetchone()


def original_upload_existing(conn, requested, thread_id, modality, digest, *, lock=False):
    parent = fetch_asset(conn, requested, lock=lock)
    if (parent['thread_id'] != thread_id or parent['modality'] != modality or parent['uploader_role'] != 'IMAGING'
        or parent['original_for_asset_id'] is not None or parent['quality_status'] not in BLOCKED_IMAGE_QUALITY):
        raise HTTPException(409, '当前记录无法补传原片')
    previous = conn.execute('SELECT asset_id,digest FROM clinic_image_assets WHERE original_for_asset_id=%s',
                            (requested,)).fetchone()
    if previous:
        if previous['digest'] != digest:
            raise HTTPException(409, '该记录已补传原片，请核对现有原片')
        return previous
    if parent['status'] not in WAITING_FOR_ORIGINAL:
        raise HTTPException(409, '当前记录已离开待补传状态')
    return None


def save_image(raw, mime_type, thread_id, modality, kind, actor_id, use_vision=False, original_for=None):
    patient_account = actor_id if kind == 'PATIENT' else None
    media = prepare_image(raw, mime_type)
    with transaction() as conn:
        thread = encounter(conn, thread_id, patient_account=patient_account, doctor_id=actor_id if kind=="DOCTOR" else None)
        if use_vision and (kind != 'IMAGING' or not thread['is_synthetic'] or not vision_enabled()):
            raise HTTPException(403, '图像模型仅在已开启的本地合成数据验收中可用')
        existing = (original_upload_existing(conn,original_for,thread_id,modality,media.digest) if original_for else
                    matching_asset(conn,thread_id,modality,kind,media.digest))
        if existing:
            return fetch_asset(conn, existing['asset_id'], patient_account=patient_account)
    assessment = synthetic_appearance(media, modality) if use_vision else VisionAssessment()
    description_mode = 'SYNTHETIC_VISION' if assessment.description and assessment.quality != 'UNDETERMINED' else 'TECHNICAL'
    description = ' '.join(filter(None, (media.description, assessment.description)))
    with transaction() as conn:
        thread = encounter(conn, thread_id, patient_account=patient_account, doctor_id=actor_id if kind=="DOCTOR" else None)
        if original_for:
            replay = original_upload_existing(conn,original_for,thread_id,modality,media.digest,lock=True)
            if replay:
                return fetch_asset(conn,replay['asset_id'])
        inserted = conn.execute("""INSERT INTO clinic_image_assets
            (tenant_id,branch_id,thread_id,patient_uuid,uploader_role,uploader_id,modality,mime_type,
             width,height,byte_size,digest,source_digest,image_data,description,description_mode,quality_status,original_for_asset_id)
            VALUES(%s,%s,%s,%s,%s,%s,%s,'image/png',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT DO NOTHING RETURNING asset_id""",
            (thread['tenant_id'],thread['branch_id'],thread_id,thread['patient_uuid'],kind,str(actor_id),modality,
             media.width,media.height,len(media.data),media.digest,media.source_digest,media.data,description,description_mode,
             assessment.quality,original_for)).fetchone()
        if not inserted:
            inserted = matching_asset(conn,thread_id,modality,kind,media.digest)
            return fetch_asset(conn, inserted['asset_id'], patient_account=patient_account)
        item = fetch_asset(conn, inserted['asset_id'], patient_account=patient_account)
        details = {'saved_by':'clinic_bff','description_mode':description_mode}
        if use_vision:
            details['vision_model'] = settings().clinic_image_vision_model
        if original_for:
            conn.execute("UPDATE clinic_image_assets SET status='ORIGINAL_UPLOADED' WHERE asset_id=%s",(original_for,))
            details['original_for_asset_id'] = str(original_for)
        audit(conn,item,kind,actor_id,'IMAGE_ORIGINAL_UPLOADED' if original_for else 'IMAGE_UPLOADED',details)
        return item


@router.get('/api/imaging/session')
def session(principal=Depends(imaging_actor)):
    return {'display_name':principal['display_name'], 'role':principal['role'], 'vision_enabled':vision_enabled(),
            'manual_upload_enabled':True}


@router.get('/api/imaging/encounters')
def staff_encounters(principal=Depends(imaging_actor)):
    return encounters(doctor_id=principal['staff_id'] if principal['role']=='DOCTOR' else None)


@router.get('/api/imaging/items')
def staff_items(thread_id: UUID, principal=Depends(imaging_actor)):
    with transaction() as conn:
        encounter(conn, thread_id, doctor_id=principal['staff_id'] if principal['role']=='DOCTOR' else None)
        return conn.execute(f"""SELECT {ITEM_COLUMNS}{STAFF_ITEM_FIELDS} FROM clinic_image_assets a
            WHERE a.branch_id=%s AND a.thread_id=%s ORDER BY a.created_at DESC LIMIT 100""",
            (settings().clinic_branch_id,thread_id)).fetchall()


@router.post('/api/imaging/items', status_code=201)
async def staff_upload(request: Request, thread_id: UUID, modality: Modality='PHOTO', use_vision: bool=False,
                       principal=Depends(imaging_actor)):
    return await run_in_threadpool(save_image, await receive_image(request), request.headers.get('content-type',''),
                                   thread_id, modality, principal['role'], principal['staff_id'], use_vision)


def save_original(raw, mime_type, asset_id, staff_id, use_vision):
    with transaction() as conn:
        parent = fetch_asset(conn,asset_id)
    return save_image(raw,mime_type,parent['thread_id'],parent['modality'],'IMAGING',staff_id,use_vision,asset_id)


@router.post('/api/imaging/items/{asset_id}/original', status_code=201)
async def staff_original(request: Request, asset_id: UUID, use_vision: bool=False, principal=Depends(imaging_actor)):
    require_role(principal,'IMAGING')
    return await run_in_threadpool(save_original,await receive_image(request),request.headers.get('content-type',''),
                                   asset_id,principal['staff_id'],use_vision)


def image_response(item):
    return Response(bytes(item['image_data']), media_type=item['mime_type'], headers={
        'Cache-Control':'no-store', 'X-Content-Type-Options':'nosniff',
        'Content-Disposition':f'inline; filename="clinic-image-{item["asset_id"]}.png"',
    })


@router.get('/api/imaging/items/{asset_id}/file')
def staff_file(asset_id: UUID, principal=Depends(imaging_actor), projection: bool=False):
    with transaction() as conn:
        item = fetch_asset(conn, asset_id, doctor_id=principal['staff_id'] if principal['role']=='DOCTOR' else None, file=True)
        legacy = None
        if projection and item['width']==1280 and item['description_mode']=='SYNTHETIC_VISION':
            legacy = conn.execute("""SELECT o.region FROM clinic_image_assets a JOIN clinic_imaging_orders o
                USING(tenant_id,branch_id,order_id) WHERE a.asset_id=%s AND a.uploader_id='IMAGING_AI_AGENT'
                AND a.modality IN ('PANORAMIC','PERIAPICAL')""",(asset_id,)).fetchone()
        audit(conn, item, principal['role'], principal['staff_id'], 'IMAGE_FILE_READ')
    if legacy:
        from .encounters.projection import legacy_preview
        item['image_data']=legacy_preview(item['modality'],legacy['region'],item['description'])
    return image_response(item)


class ReviewNote(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    note: str=Field(min_length=1,max_length=600)
    confirmed_original: bool=False


class Review(ReviewNote):
    description: str | None=Field(default=None,min_length=1,max_length=1200)


def change_status(asset_id, principal, from_status, to_status, audit_action, *, note=None, description=None, confirmed_original=False):
    role, staff_id = principal['role'], principal['staff_id']
    visit_review = None
    with transaction() as conn:
        scoped = fetch_asset(conn, asset_id, doctor_id=staff_id if role=='DOCTOR' else None)
        if scoped['order_id']:
            conn.execute('SELECT 1 FROM clinic_imaging_orders WHERE order_id=%s FOR UPDATE',(scoped['order_id'],))
        current = fetch_asset(conn, asset_id, doctor_id=staff_id if role=='DOCTOR' else None, lock=True)
        if role == 'DOCTOR' and to_status == 'RELEASED' and not current['order_id']:
            raise HTTPException(403, '仅可发送本次门诊生成的模拟图')
        if current['order_id']:
            from .encounters import imaging_orders
            imaging_orders.validate_review(conn,current,principal,to_status,description)
            visit_review = imaging_orders.record_review
        if current['status'] == to_status:
            return current
        if current['status'] != from_status:
            raise HTTPException(409, '当前影像状态无法执行该操作')
        original = current['original_for_asset_id'] is not None
        blocked = current['quality_status'] in BLOCKED_IMAGE_QUALITY
        if not original and (to_status == 'RETAKE_REQUIRED' or (blocked and to_status in {'REVIEWED','REJECTED','RELEASED'})):
            raise HTTPException(409, '请由影像人员先补传原片')
        if original and to_status in {'REVIEWED','REJECTED','RETAKE_REQUIRED'}:
            opened = conn.execute("""SELECT 1 FROM clinic_platform_audit_log
                WHERE tenant_id=%s AND target_ref=%s AND actor_type='DOCTOR' AND actor_id=%s
                  AND action='IMAGE_FILE_READ' AND decision='ALLOW' LIMIT 1""",
                (settings().clinic_tenant_id,str(asset_id),str(staff_id))).fetchone()
            if not confirmed_original or not opened:
                raise HTTPException(409, '请打开原片并确认已查看后提交')
            if blocked and to_status == 'REVIEWED' and (not description or description == current['description']):
                raise HTTPException(409, '请填写医生核对后的影像描述')
        if to_status in {'REVIEWED','REJECTED','RETAKE_REQUIRED'}:
            approved_description = (description or current['description']) if to_status == 'REVIEWED' else None
            conn.execute("""UPDATE clinic_image_assets SET status=%s,review_note=%s,reviewed_by=%s,
                reviewed_at=clock_timestamp(),approved_description=%s WHERE asset_id=%s""",
                (to_status,note,staff_id,approved_description,asset_id))
        elif to_status == 'RELEASED':
            conn.execute("""UPDATE clinic_image_assets SET status='RELEASED',released_by=%s,
                released_at=clock_timestamp() WHERE asset_id=%s""", (staff_id,asset_id))
        else:
            conn.execute("""UPDATE clinic_image_assets SET status='REVOKED',revoked_by=%s,
                revoked_at=clock_timestamp() WHERE asset_id=%s""", (staff_id,asset_id))
        audit(conn, current, role, staff_id, audit_action)
        if visit_review:
            visit_review(conn,current,principal,to_status)
        return fetch_asset(conn, asset_id)


@router.post('/api/imaging/items/{asset_id}/review')
def review(asset_id: UUID, body: Review, principal=Depends(imaging_actor)):
    require_role(principal, 'DOCTOR')
    return change_status(asset_id, principal, 'PENDING_REVIEW', 'REVIEWED', 'IMAGE_REVIEWED',
                         note=body.note, description=body.description, confirmed_original=body.confirmed_original)


@router.post('/api/imaging/items/{asset_id}/reject')
def reject(asset_id: UUID, body: ReviewNote, principal=Depends(imaging_actor)):
    require_role(principal, 'DOCTOR')
    return change_status(asset_id, principal, 'PENDING_REVIEW', 'REJECTED', 'IMAGE_REJECTED',
                         note=body.note, confirmed_original=body.confirmed_original)


@router.post('/api/imaging/items/{asset_id}/retake')
def retake(asset_id: UUID, body: ReviewNote, principal=Depends(imaging_actor)):
    require_role(principal,'DOCTOR')
    return change_status(asset_id,principal,'PENDING_REVIEW','RETAKE_REQUIRED','IMAGE_RETAKE_REQUIRED',
                         note=body.note,confirmed_original=body.confirmed_original)


@router.post('/api/imaging/items/{asset_id}/release-simulation')
def release_simulation(asset_id: UUID, request: Request, principal=Depends(imaging_actor)):
    from .auth.patient_session import local_patient_demo
    require_role(principal, 'DOCTOR')
    if not local_patient_demo(request):
        raise HTTPException(404, '仅限本地演示')
    return change_status(asset_id, principal, 'REVIEWED', 'RELEASED', 'IMAGE_RELEASED')


@router.post('/api/imaging/items/{asset_id}/release')
def release(asset_id: UUID, principal=Depends(imaging_actor)):
    require_role(principal, 'IMAGING')
    with transaction() as conn:
        item = fetch_asset(conn,asset_id)
        if item['encounter_id'] and not item['order_id']:
            raise HTTPException(409,'外院资料保留患者上传来源，无需影像室发送')
    return change_status(asset_id, principal, 'REVIEWED', 'RELEASED', 'IMAGE_RELEASED')


@router.post('/api/imaging/items/{asset_id}/revoke')
def revoke(asset_id: UUID, principal=Depends(imaging_actor)):
    require_role(principal, 'IMAGING')
    return change_status(asset_id, principal, 'RELEASED', 'REVOKED', 'IMAGE_REVOKED')


@router.get('/api/clinic/imaging/encounters')
def patient_encounters(row=Depends(patient)):
    return encounters(patient_account=row['account_id'])


@router.get('/api/clinic/imaging')
def patient_items(row=Depends(patient)):
    with transaction() as conn:
        items = conn.execute(f"""SELECT {ITEM_COLUMNS},
            (a.uploader_id='IMAGING_AI_AGENT' AND a.description_mode='SYNTHETIC_VISION') AS simulated
            {ITEM_FROM} WHERE a.branch_id=%s AND {ITEM_ACCOUNT}=%s
            AND {ITEM_ACCESS} AND (a.order_id IS NULL OR io.status='COMPLETED') AND (a.status='RELEASED' OR (a.uploader_role='PATIENT' AND
            a.uploader_id={ITEM_ACCOUNT}::text AND a.status<>'REVOKED')) ORDER BY a.created_at DESC LIMIT 100""",
            (settings().clinic_branch_id,row['account_id'])).fetchall()
    for item in items:
        if item['status'] != 'RELEASED':
            item['review_note'] = None
    return items


@router.post('/api/clinic/imaging', status_code=201)
async def patient_upload(request: Request, thread_id: UUID, modality: Modality='PHOTO', row=Depends(patient)):
    return await run_in_threadpool(save_image, await receive_image(request), request.headers.get('content-type',''),
                                   thread_id, modality, 'PATIENT', row['account_id'])


@router.get('/api/clinic/imaging/{asset_id}/file')
def patient_file(asset_id: UUID, row=Depends(patient)):
    with transaction() as conn:
        item = fetch_asset(conn, asset_id, patient_account=row['account_id'], file=True)
        audit(conn, item, 'PATIENT', row['account_id'], 'IMAGE_FILE_READ')
    return image_response(item)
