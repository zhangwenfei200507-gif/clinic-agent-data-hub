from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from starlette.concurrency import run_in_threadpool

from ..config import settings
from ..config import transaction
from ..imaging import ITEM_COLUMNS, Modality, audit, fetch_asset, imaging_actor, require_role
from ..auth.patient_auth_api import _resolve_local_patient_name
from ..auth.patient_session import patient
from ..imaging_media import BLOCKED_IMAGE_QUALITY, VisionAssessment, prepare_image, receive_image, synthetic_appearance, vision_enabled
from .encounter_api import VerifyIdentity, add_event, owned_visit, visit_row

router = APIRouter(prefix='/api/imaging')
patient_router = APIRouter(prefix='/api/clinic')


def save_external(raw, mime, encounter_id, modality, account):
    media = prepare_image(raw,mime)
    with transaction() as conn:
        visit = owned_visit(conn,encounter_id,account,lock=True)
        if visit['status'] not in ('WAITING','ACTIVE'):
            raise HTTPException(409,'当前就诊状态不支持补充上传资料')
        existing = conn.execute('''SELECT asset_id FROM clinic_image_assets WHERE encounter_id=%s AND order_id IS NULL
            AND modality=%s AND digest=%s''',(encounter_id,modality,media.digest)).fetchone()
        if existing:
            return fetch_asset(conn,existing['asset_id'],patient_account=account['account_id'])
        result = conn.execute('''INSERT INTO clinic_image_assets(tenant_id,branch_id,encounter_id,patient_uuid,
            uploader_role,uploader_id,modality,mime_type,width,height,byte_size,digest,source_digest,image_data,
            description,description_mode) VALUES(%s,%s,%s,%s,'PATIENT',%s,%s,'image/png',%s,%s,%s,%s,%s,%s,%s,'TECHNICAL')
            RETURNING asset_id''',(visit['tenant_id'],visit['branch_id'],encounter_id,visit['patient_uuid'],
            str(account['account_id']),modality,media.width,media.height,len(media.data),media.digest,media.source_digest,
            media.data,'患者提供的外院资料。'+media.description)).fetchone()
        item = fetch_asset(conn,result['asset_id'],patient_account=account['account_id'])
        audit(conn,item,'PATIENT',account['account_id'],'EXTERNAL_IMAGE_SAVED',{'saved_by':'clinic_bff'})
        add_event(conn,visit,'EXTERNAL_IMAGE_SAVED','PATIENT',account['account_id'],{'asset_id':str(item['asset_id'])})
        return item


@patient_router.post('/encounters/{encounter_id}/external-images',status_code=201)
async def external_upload(encounter_id: UUID, request: Request, modality: Modality='OTHER', account=Depends(patient)):
    return await run_in_threadpool(save_external,await receive_image(request),request.headers.get('content-type',''),
                                   encounter_id,modality,account)


def task_row(conn, task_id):
    task = conn.execute('''SELECT t.task_id,t.status,t.assigned_staff_id,o.order_id,o.status AS order_status,
        o.tenant_id,o.branch_id,o.encounter_id,o.patient_uuid,o.modality,
        clinic_image_patient_is_synthetic(o.patient_uuid) AS is_synthetic
        FROM clinic_imaging_orders o JOIN clinic_imaging_tasks t USING(order_id)
        WHERE t.task_id=%s AND o.branch_id=%s FOR UPDATE OF o,t''',
        (task_id,settings().clinic_branch_id)).fetchone()
    if not task:
        raise HTTPException(404,'未找到本门店的影像任务')
    return task


def refresh_task(conn, order_id):
    rows = conn.execute('''SELECT status,quality_status,original_for_asset_id FROM clinic_image_assets
                           WHERE order_id=%s''',(order_id,)).fetchall()
    pending = [row for row in rows if row['status']=='PENDING_REVIEW']
    if (any(row['status']=='REJECTED' for row in rows) or any(
        not row['original_for_asset_id'] and row['quality_status'] in BLOCKED_IMAGE_QUALITY for row in pending
    )):
        status = 'AWAITING_ORIGINAL'
    elif any(row['status']=='RETAKE_REQUIRED' for row in rows):
        status = 'RETAKE_AUTHORIZED'
    else:
        status = 'RETURNED'
        if not pending and any(row['status'] in ('REVIEWED','RELEASED','REVOKED') for row in rows):
            conn.execute("UPDATE clinic_imaging_orders SET status='COMPLETED' WHERE order_id=%s AND status='ISSUED'",(order_id,))
    conn.execute('UPDATE clinic_imaging_tasks SET status=%s,updated_at=now() WHERE order_id=%s',(status,order_id))


@router.get('/tasks')
def worklist(principal=Depends(imaging_actor)):
    cfg=settings()
    with transaction() as conn:
        rows = conn.execute('''SELECT t.task_id,t.status,t.assigned_staff_id,o.order_id,o.encounter_id,o.patient_uuid,o.modality,
            o.region,o.clinical_question,o.priority,o.created_at,o.ordered_by,o.status AS order_status,
            '档案 '||right(o.patient_uuid::text,8) AS patient_ref,
            TRUE AS local_eligible
            FROM clinic_imaging_tasks t
            JOIN clinic_imaging_orders o USING(order_id) JOIN clinic_encounters e USING(encounter_id)
            WHERE o.branch_id=%s AND (e.assigned_doctor_id=%s OR %s='IMAGING')
            ORDER BY (o.status='ISSUED') DESC,(o.priority='URGENT') DESC,o.created_at DESC LIMIT 100''',
            (cfg.clinic_branch_id,str(principal['staff_id']),principal['role'])).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        real_name = _resolve_local_patient_name(str(row['patient_uuid']))
        if real_name:
            item['patient_ref'] = f"{real_name}（{str(row['patient_uuid'])[-4:]}）"
        item.pop('patient_uuid', None)
        result.append(item)
    return result


@router.post('/tasks/{task_id}/claim')
def claim(task_id: UUID, body: VerifyIdentity, principal=Depends(imaging_actor)):
    require_role(principal,'IMAGING')
    with transaction() as conn:
        task = task_row(conn,task_id)
        staff_id = str(principal['staff_id'])
        if not body.identity_confirmed or task['order_status'] != 'ISSUED':
            raise HTTPException(409,'请确认患者和检查单处于可执行状态')
        if task['assigned_staff_id'] == staff_id:
            return {'status':task['status']}
        if task['status'] != 'QUEUED':
            raise HTTPException(409,'任务已由其他影像人员接单')
        conn.execute("UPDATE clinic_imaging_tasks SET status='CLAIMED',assigned_staff_id=%s,updated_at=now() WHERE task_id=%s",
                     (staff_id,task_id))
        add_event(conn,visit_row(conn,task['encounter_id']),'IMAGING_CLAIMED','IMAGING',staff_id,{'order_id':str(task['order_id'])})
    return {'status':'CLAIMED'}


@router.get('/tasks/{task_id}/studies')
def studies(task_id: UUID, principal=Depends(imaging_actor)):
    with transaction() as conn:
        task = task_row(conn,task_id)
        visit = visit_row(conn,task['encounter_id'])
        if principal['role'] == 'DOCTOR' and visit['assigned_doctor_id'] != str(principal['staff_id']):
            raise HTTPException(404,'未找到该检查任务')
        return conn.execute(f'''SELECT {ITEM_COLUMNS},a.description AS draft_description,a.original_for_asset_id
            FROM clinic_image_assets a WHERE order_id=%s ORDER BY created_at,asset_id''',(task['order_id'],)).fetchall()


@router.get('/tasks/{task_id}/quarantine')
def quarantined_results(task_id: UUID, principal=Depends(imaging_actor)):
    with transaction() as conn:
        task = task_row(conn,task_id)
        visit = visit_row(conn,task['encounter_id'])
        if principal['role']=='DOCTOR' and visit['assigned_doctor_id']!=str(principal['staff_id']):
            raise HTTPException(404,'未找到该检查任务')
        return conn.execute('''SELECT quarantine_id,source_result_id,reason,received_by,created_at
            FROM clinic_imaging_quarantine WHERE order_id=%s ORDER BY created_at''',(task['order_id'],)).fetchall()


def quarantine_late_result(conn, task, staff_id, source_id, media, raw):
    prior = conn.execute('''SELECT quarantine_id,source_digest FROM clinic_imaging_quarantine
        WHERE order_id=%s AND source_result_id=%s''',(task['order_id'],source_id)).fetchone()
    if prior:
        if prior['source_digest'] != media.source_digest:
            raise HTTPException(409,'该待核对结果编号已有不同文件')
        return {'quarantine_id':prior['quarantine_id'],'status':'QUARANTINED'}
    data = conn.execute('''INSERT INTO clinic_imaging_quarantine(tenant_id,branch_id,order_id,source_result_id,
        source_digest,source_data,reason,received_by) VALUES(%s,%s,%s,%s,%s,%s,%s,%s) RETURNING quarantine_id''',
        (task['tenant_id'],task['branch_id'],task['order_id'],source_id,media.source_digest,raw,
         'CANCELLED_ORDER' if task['order_status']=='CANCELLED' else 'CLOSED_ORDER',staff_id)).fetchone()
    add_event(conn,visit_row(conn,task['encounter_id']),'IMAGING_QUARANTINED','IMAGING',staff_id,
              {'order_id':str(task['order_id']),'quarantine_id':str(data['quarantine_id'])})
    return {**data,'status':'QUARANTINED'}


def existing_result(conn, task, source_id, media, original_for):
    row = conn.execute('''SELECT asset_id,source_digest,original_for_asset_id FROM clinic_image_assets
                          WHERE order_id=%s AND source_result_id=%s''',(task['order_id'],source_id)).fetchone()
    if row and (row['source_digest']!=media.source_digest or row['original_for_asset_id']!=original_for):
        raise HTTPException(409,'该结果编号已绑定另一文件或原片，请核对设备回传')
    return fetch_asset(conn,row['asset_id']) if row else None


def validate_upload(task, staff_id, use_vision, observed_modality):
    if task['assigned_staff_id'] != staff_id:
        raise HTTPException(403,'请由接单的影像人员采集和补传')
    if observed_modality is not None and observed_modality != task['modality']:
        raise HTTPException(409,'确认的片型与检查单不一致，请核对来源')
    if use_vision and not vision_enabled():
        raise HTTPException(403,'视觉整理仅用于已启用的本地合成验收')


def save_study(raw, mime, task_id, staff_id, source_id, use_vision, original_for=None, observed_modality=None):
    media = prepare_image(raw,mime)
    with transaction() as conn:
        task = task_row(conn,task_id)
        validate_upload(task,staff_id,use_vision,observed_modality)
        replay = existing_result(conn,task,source_id,media,original_for)
        if replay:
            return replay
        if task['order_status'] != 'ISSUED':
            return quarantine_late_result(conn,task,staff_id,source_id,media,raw)
    assessment = synthetic_appearance(media,task['modality']) if use_vision else VisionAssessment()
    mode = 'SYNTHETIC_VISION' if assessment.description and assessment.quality != 'UNDETERMINED' else 'TECHNICAL'
    with transaction() as conn:
        task = task_row(conn,task_id)
        validate_upload(task,staff_id,use_vision,observed_modality)
        replay = existing_result(conn,task,source_id,media,original_for)
        if replay:
            return replay
        if task['order_status'] != 'ISSUED':
            return quarantine_late_result(conn,task,staff_id,source_id,media,raw)
        retake = False
        if original_for:
            parent = fetch_asset(conn,original_for,lock=True)
            retake = parent['status']=='RETAKE_REQUIRED'
            needs_replacement = retake or parent['status']=='REJECTED' or (
                parent['status']=='PENDING_REVIEW' and not parent['original_for_asset_id']
                and parent['quality_status'] in BLOCKED_IMAGE_QUALITY)
            if parent['order_id'] != task['order_id'] or not needs_replacement:
                raise HTTPException(409,'请选择同一检查单中待补传的影像')
        elif task['status'] not in ('CLAIMED','RETURNED'):
            raise HTTPException(409,'当前任务待补原片或尚未接单')
        result = conn.execute('''INSERT INTO clinic_image_assets(tenant_id,branch_id,encounter_id,order_id,patient_uuid,
            uploader_role,uploader_id,modality,mime_type,width,height,byte_size,digest,source_digest,image_data,
            description,description_mode,quality_status,original_for_asset_id,source_result_id,source_mime_type,source_data)
            VALUES(%s,%s,%s,%s,%s,'IMAGING',%s,%s,'image/png',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING asset_id''',
            (task['tenant_id'],task['branch_id'],task['encounter_id'],task['order_id'],task['patient_uuid'],staff_id,
             task['modality'],media.width,media.height,len(media.data),media.digest,media.source_digest,media.data,
             ' '.join(filter(None,(media.description,assessment.description))),mode,assessment.quality,original_for,source_id,
             mime.lower().split(';',1)[0].strip(),raw)).fetchone()
        if original_for:
            conn.execute("UPDATE clinic_image_assets SET status='ORIGINAL_UPLOADED' WHERE asset_id=%s",(original_for,))
        refresh_task(conn,task['order_id'])
        asset = fetch_asset(conn,result['asset_id'])
        details = {'saved_by':'clinic_bff','description_mode':mode,'source_result_id':source_id}
        if use_vision:
            details['vision_model'] = settings().clinic_image_vision_model
        action = 'IMAGE_RETAKE_UPLOADED' if retake else 'IMAGE_ORIGINAL_UPLOADED' if original_for else 'IMAGE_UPLOADED'
        audit(conn,asset,'IMAGING',staff_id,action,details)
        add_event(conn,visit_row(conn,task['encounter_id']),'IMAGING_STUDY_SAVED','IMAGING',staff_id,
                  {'order_id':str(task['order_id']),'asset_id':str(asset['asset_id']),'quality_status':assessment.quality})
        return asset


@router.post('/tasks/{task_id}/studies', status_code=201)
async def ingest_study(task_id: UUID, request: Request,
                       source_result_id: Annotated[str,Query(min_length=1,max_length=120,pattern=r'^[\w.:-]+$')],
                       use_vision: bool=False, original_for: UUID | None=None,
                       observed_modality: Modality | None=None, principal=Depends(imaging_actor)):
    require_role(principal,'IMAGING')
    return await run_in_threadpool(save_study,await receive_image(request),request.headers.get('content-type',''),
                                   task_id,str(principal['staff_id']),source_result_id,use_vision,original_for,observed_modality)


@router.get('/items/{asset_id}/source')
def source_file(asset_id: UUID, principal=Depends(imaging_actor)):
    with transaction() as conn:
        item = fetch_asset(conn,asset_id,doctor_id=principal['staff_id'] if principal['role']=='DOCTOR' else None)
        blob = conn.execute('SELECT source_data,source_mime_type FROM clinic_image_assets WHERE asset_id=%s',(asset_id,)).fetchone()
        if blob['source_data'] is None:
            raise HTTPException(404,'该记录未保留源文件')
        audit(conn,item,principal['role'],principal['staff_id'],'IMAGE_FILE_READ',{'file_variant':'SOURCE'})
    return Response(bytes(blob['source_data']),media_type=blob['source_mime_type'],
                    headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'})


def validate_review(conn, image, principal, new_status, description):
    order = conn.execute('SELECT status FROM clinic_imaging_orders WHERE order_id=%s FOR UPDATE',(image['order_id'],)).fetchone()
    if order['status']=='CANCELLED' and new_status!='REVOKED':
        raise HTTPException(409,'检查单已经取消')
    simulation = principal['role']=='DOCTOR' and new_status=='RELEASED'
    if simulation:
        # 仅允许本地主治医生发送当前受控生成器的无姓名示意图。人工片和旧版原件仍走原有权限。
        allowed = conn.execute("""SELECT 1 FROM clinic_image_assets a
            JOIN clinic_imaging_tasks t USING(tenant_id,branch_id,order_id)
            JOIN clinic_demo_patients p USING(patient_uuid)
            WHERE a.asset_id=%s AND a.uploader_id='IMAGING_AI_AGENT'
              AND a.description_mode='SYNTHETIC_VISION' AND a.quality_status='CLEAR'
              AND t.assigned_staff_id='IMAGING_AI_AGENT'
              AND ((a.width=2560 AND a.height=1160 AND a.modality='PANORAMIC')
                OR (a.width=1200 AND a.height=1500 AND a.modality='PERIAPICAL'))""",
            (image['asset_id'],)).fetchone()
        if not allowed:
            raise HTTPException(403, '仅可发送本次门诊生成的模拟图')
    if image['status'] == new_status:
        return
    if new_status=='RELEASED' and order['status']!='COMPLETED':
        raise HTTPException(409,'请完成该检查单的所有阅片及补片后再发送')
    staff_id = str(principal['staff_id'])
    if new_status in ('REVIEWED','RETAKE_REQUIRED'):
        viewed = conn.execute('''SELECT 1 FROM clinic_platform_audit_log
            WHERE target_ref=%s AND action='IMAGE_FILE_READ' AND actor_type='DOCTOR' AND actor_id=%s
            AND detail->>'file_variant'='SOURCE' ''',
            (str(image['asset_id']),staff_id)).fetchone()
        if not viewed or (new_status == 'REVIEWED' and not description):
            raise HTTPException(409,'请查看影像并填写医生核对后的结论')
    if new_status in ('RELEASED','REVOKED') and not simulation:
        owner = conn.execute('SELECT assigned_staff_id FROM clinic_imaging_tasks WHERE order_id=%s',(image['order_id'],)).fetchone()
        if owner['assigned_staff_id'] != staff_id:
            raise HTTPException(403,'请由接单的影像人员操作')


def record_review(conn, image, principal, new_status):
    if new_status in ('REVIEWED','REJECTED','RETAKE_REQUIRED'):
        refresh_task(conn,image['order_id'])
    event = {'REVIEWED':'IMAGING_REVIEWED','RELEASED':'IMAGING_PUBLISHED','REVOKED':'IMAGING_REVOKED',
             'REJECTED':'IMAGING_RETURNED_TO_TECH','RETAKE_REQUIRED':'IMAGING_RETAKE_AUTHORIZED'}.get(new_status)
    if event:
        add_event(conn,visit_row(conn,image['encounter_id']),event,principal['role'],principal['staff_id'],
                  {'order_id':str(image['order_id']),'asset_id':str(image['asset_id'])})
