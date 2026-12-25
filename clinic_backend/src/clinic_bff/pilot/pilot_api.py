from collections import Counter
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import sqlite3

from fastapi import APIRouter, Depends, Query, Request

from ..auth.doctor_bridge import actor
from ..config import settings
from ..config import transaction


router = APIRouter(prefix='/api/pilot')
HIS_CONFIRMED = {'CONFIRMED','RESCHEDULED','ARRIVED'}
LOCAL_SCHEDULE_DB = Path(__file__).resolve().parents[4] / 'mock_sources' / 'generated' / 'mock_his_schedule.db'


def _load_local_shifts(branch: str) -> list[dict]:
    """纯本地独立模式下直接读取本地排班库近 14 天班次，供经营看板展示。"""
    if not LOCAL_SCHEDULE_DB.is_file():
        return []
    today = date.today()
    end = today + timedelta(days=13)
    try:
        with closing(sqlite3.connect(LOCAL_SCHEDULE_DB.resolve().as_uri() + '?mode=ro', uri=True, timeout=1)) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """SELECT s.shift_id, s.doctor_id, d.doctor_name, s.shift_date,
                          s.start_time, s.end_time, s.is_available
                   FROM doctor_shifts s
                   JOIN doctors d ON d.doctor_id = s.doctor_id
                   WHERE s.branch_id = ? AND s.shift_date BETWEEN ? AND ?
                   ORDER BY s.shift_date, s.start_time, s.shift_id""",
                (branch, today.isoformat(), end.isoformat()),
            ).fetchall()
            return [dict(r) for r in rows]
    except sqlite3.Error:
        return []


def pilot_staff(request: Request):
    return actor(request,{'ADMIN','DOCTOR'})


@router.get('/session')
def workspace_session(staff=Depends(pilot_staff)):
    return {key: staff[key] for key in ('role', 'display_name')}


def calculate_overview(source, consultations, drafts, days):
    usable = source.status == 'FRESH'
    cases_with_draft, confirmed, arrived, used = set(),set(),set(),set()
    eligible = {case for case, has_intent in consultations.items() if has_intent}
    reconciliation = dict(total=len(drafts),draft=0,approved=0,rejected=0,confirmed=0,rescheduled=0,
                          cancelled=0,arrived=0,no_show=0,external_pending=0,unmatched_external=None,
                          conflicts=0,unattributed=0,unlinked_drafts=0)
    reasons = Counter()
    matches = {draft['draft_id']:match_draft(source,draft['draft_id'],draft['booking'].get('patient_uuid')) for draft in drafts}
    for draft in drafts:
        case = draft['booking'].get('consult_thread_id')
        if case in consultations:
            cases_with_draft.add(case)
            eligible.add(case)
        else:
            reconciliation['unattributed'] += 1

        external, reason = matches[draft['draft_id']]
        if external:
            state = external['status']
            key = {'NO_SHOW':'no_show','PENDING':'external_pending'}.get(state,state.lower())
            reconciliation[key] += 1
            if case in consultations and usable:
                if state in HIS_CONFIRMED:
                    confirmed.add(case)
                if state == 'ARRIVED':
                    arrived.add(case)
                if state != 'PENDING' and draft['booking'].get('pilot_schedule_used') is True:
                    used.add(case)
        else:
            key = {'APPOINTMENT_APPROVED':'approved','APPOINTMENT_REJECTED':'rejected'}.get(draft['status'],'draft')
            reconciliation[key] += 1
            if reason:
                reasons[reason] += 1
            if reason == 'NO_EXTERNAL_LINK':
                reconciliation['unlinked_drafts'] += 1
            elif reason != 'SOURCE_UNAVAILABLE':
                reconciliation['conflicts'] += 1

    if source.status != 'UNAVAILABLE':
        referenced = {link[key] for group in source.links.values() for link in group
                      for key in ('appointment_id','replacement_appointment_id') if link[key]}
        reconciliation['unmatched_external'] = len(source.appointments.keys()-referenced)
    else:
        for key in ('confirmed','rescheduled','cancelled','arrived','no_show','external_pending','conflicts','unlinked_drafts'):
            reconciliation[key] = None

    return {'source':{'status':source.status,'exported_at':source.exported_at,'reason':source.reason},
            'funnel':{'consultations':len(consultations),'drafts':len(cases_with_draft),
                      'confirmed':len(confirmed) if usable else None,'arrived':len(arrived) if usable else None},
            'utilization':{'eligible':len(eligible),'used':len(used) if usable else None,
                           'rate':len(used)/len(eligible) if eligible and usable else None},
            'reconciliation':{**reconciliation,'reasons':dict(reasons)},
            'schedule':{'shifts':len(source.shifts) if source.status != 'UNAVAILABLE' else None,
                        'available':sum(s['is_available']==1 for s in source.shifts) if source.status != 'UNAVAILABLE' else None},
            'window_days':days}


@router.get('/overview')
def overview(days: int=Query(30,ge=1,le=90), _staff=Depends(pilot_staff)):
    branch = settings().clinic_branch_id
    cutoff = datetime.now(timezone.utc)-timedelta(days=days)
    with transaction() as conn:
        # 空会话不算咨询。以每个会话第一条患者消息确定队列归属。
        rows = conn.execute("""SELECT t.thread_id,
            (EXISTS(SELECT 1 FROM clinic_platform_audit_log a WHERE a.target_ref=t.thread_id::text AND a.action='PILOT_APPOINTMENT_INTENT')
             OR EXISTS(SELECT 1 FROM clinic_consult_messages m CROSS JOIN LATERAL jsonb_array_elements(m.structured_cards) card
                WHERE m.thread_id=t.thread_id AND m.sender_type='AI_CUSTOMER_SERVICE' AND card->>'kind'='schedule')) AS has_intent
            FROM clinic_consult_threads t JOIN LATERAL (
                SELECT min(created_at) AS started_at FROM clinic_consult_messages WHERE thread_id=t.thread_id AND sender_type='PATIENT'
            ) first ON first.started_at >= %s WHERE t.branch_id=%s""", (cutoff,branch)).fetchall()
        drafts = load_drafts(conn,branch,cutoff=cutoff)
        outpatient = conn.execute('SELECT clinic_outpatient_metrics(%s,%s) AS metrics',(branch,days)).fetchone()['metrics']
    source = get_snapshot()
    report = calculate_overview(source,{str(row['thread_id']):row['has_intent'] for row in rows},drafts,days)
    report['viewer'] = {key:_staff.get(key) for key in ('role','display_name')}
    report['source']['max_fresh_minutes'] = settings().clinic_pilot_max_fresh_minutes
    report['outpatient'] = outpatient
    if source.status == 'UNAVAILABLE' and source.reason == 'SOURCE_NOT_CONFIGURED':
        local_shifts = _load_local_shifts(branch)
        report['local_mode'] = True
        report['local_schedule'] = {
            'shifts': len(local_shifts),
            'available': sum(1 for item in local_shifts if int(item.get('is_available') or 0) == 1),
        }
    return report


@router.get('/shifts')
def shifts(_staff=Depends(pilot_staff)):
    source = get_snapshot()
    if source.status == 'UNAVAILABLE' and source.reason == 'SOURCE_NOT_CONFIGURED':
        local_shifts = _load_local_shifts(settings().clinic_branch_id)
        return {
            'source': {'status': source.status, 'exported_at': None, 'reason': source.reason},
            'local_mode': True,
            'items': local_shifts,
        }
    return {'source':{'status':source.status,'exported_at':source.exported_at,'reason':source.reason},'items':source.shifts}


"""单门店院内系统只读快照。只使用源端确认的编号与记录建立关联。"""

from dataclasses import dataclass, field
from datetime import time
from uuid import UUID


@dataclass
class Snapshot:
    status: str
    exported_at: str | None = None
    reason: str | None = None
    shifts: list[dict] = field(default_factory=list)
    appointments: dict[str, dict] = field(default_factory=dict)
    links: dict[str, list[dict]] = field(default_factory=dict)
    patients: dict[str, str] = field(default_factory=dict)
    arrivals: dict[str, str] = field(default_factory=dict)
    ambiguous_appointments: set[str] = field(default_factory=set)


def timestamp(value):
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise ValueError('snapshot timestamp needs timezone')
    return parsed.astimezone(timezone.utc)


def load_snapshot(path: Path | None, branch, max_fresh_minutes, *, tenant=None):
    if path is None or not path.is_file():
        return Snapshot('UNAVAILABLE', reason='SOURCE_NOT_CONFIGURED')
    try:
        with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True, timeout=1)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute('PRAGMA query_only = ON')
            conn.execute('BEGIN')
            metadata = conn.execute('SELECT * FROM pilot_snapshot WHERE branch_id=?', (branch,)).fetchone()
            if metadata is None or (tenant is not None and ('tenant_id' not in metadata.keys() or metadata['tenant_id'] != tenant)):
                return Snapshot('UNAVAILABLE', reason='SCOPE_MISMATCH')
            exported_at = timestamp(metadata['exported_at'])
            now = datetime.now(timezone.utc)
            if exported_at > now + timedelta(minutes=5):
                return Snapshot('UNAVAILABLE', reason='CLOCK_SKEW')
            stale = now - exported_at > timedelta(minutes=max_fresh_minutes)
            shifts = [dict(row) for row in conn.execute("""SELECT s.shift_id,s.doctor_id,d.doctor_name,s.shift_date,
                    s.start_time,s.end_time,s.is_available FROM doctor_shifts s JOIN doctors d ON d.doctor_id=s.doctor_id
                    WHERE s.branch_id=? AND s.shift_date BETWEEN ? AND ? ORDER BY s.shift_date,s.start_time,s.shift_id""",
                    (branch,date.today().isoformat(),(date.today()+timedelta(days=13)).isoformat()))]
            appointments = {row['appointment_id']:dict(row) for row in conn.execute("""SELECT a.appointment_id,
                    a.patient_source_id,a.doctor_id,d.doctor_name,a.appointment_date,a.start_time,a.status
                    FROM appointments a LEFT JOIN doctors d ON d.doctor_id=a.doctor_id WHERE a.branch_id=?""", (branch,))}
            links = {}
            link_references = Counter()
            for row in conn.execute("""SELECT appointment_id,clinic_draft_id,replacement_appointment_id
                    FROM pilot_appointment_links WHERE branch_id=?""", (branch,)):
                draft_id = str(UUID(row['clinic_draft_id']))
                links.setdefault(draft_id, []).append(dict(row))
                link_references.update({ref for ref in (row['appointment_id'],row['replacement_appointment_id']) if ref})
            patients = {row['patient_source_id']:str(UUID(row['patient_uuid'])) for row in conn.execute(
                'SELECT patient_source_id,patient_uuid FROM pilot_patient_links WHERE branch_id=?', (branch,))}
            arrivals = {row['appointment_id']:timestamp(row['arrived_at']).isoformat() for row in conn.execute(
                'SELECT appointment_id,arrived_at FROM pilot_arrivals WHERE branch_id=?', (branch,))}
    except (sqlite3.Error, ValueError, TypeError, KeyError, OSError):
        return Snapshot('UNAVAILABLE', reason='INVALID_SNAPSHOT')
    return Snapshot('STALE' if stale else 'FRESH',exported_at.isoformat(),'SNAPSHOT_EXPIRED' if stale else None,
                    shifts,appointments,links,patients,arrivals,{ref for ref,count in link_references.items() if count>1})


def match_draft(source, draft_id, patient_id):
    if source.status == 'UNAVAILABLE':
        return None, 'SOURCE_UNAVAILABLE'
    links = source.links.get(draft_id, [])
    if not links:
        return None, 'NO_EXTERNAL_LINK'
    if len(links) != 1:
        return None, 'AMBIGUOUS_APPOINTMENT_LINK'
    link = links[0]
    if any(link[key] in source.ambiguous_appointments for key in ('appointment_id','replacement_appointment_id')):
        return None, 'AMBIGUOUS_APPOINTMENT_LINK'
    original = source.appointments.get(link['appointment_id'])
    replacement = link['replacement_appointment_id']
    current = source.appointments.get(replacement) if replacement else original
    if not original or not current or (replacement and (original['status'] != 'RESCHEDULED' or replacement == original['appointment_id'])):
        return None, 'INVALID_APPOINTMENT_LINK'
    if not patient_id or any(source.patients.get(record['patient_source_id']) != patient_id for record in (original,current)):
        return None, 'IDENTITY_MISMATCH'
    if replacement and original['appointment_id'] in source.arrivals:
        return None, 'CONFLICTING_ARRIVAL'
    try:
        date.fromisoformat(current['appointment_date'])
        time.fromisoformat(current['start_time'])
    except (TypeError, ValueError):
        return None, 'INVALID_SLOT'
    status = current['status']
    if status == 'RESCHEDULED':
        return None, 'MISSING_REPLACEMENT_APPOINTMENT'
    rescheduled = bool(replacement)
    arrived_at = source.arrivals.get(current['appointment_id'])
    if status not in {'PENDING','CONFIRMED','CANCELLED','ARRIVED','COMPLETED','NO_SHOW'}:
        return None, 'UNKNOWN_STATUS'
    if arrived_at:
        if status in {'CANCELLED','NO_SHOW','PENDING'} or timestamp(arrived_at) > timestamp(source.exported_at):
            return None, 'CONFLICTING_ARRIVAL'
        status = 'ARRIVED'
    elif status in {'ARRIVED','COMPLETED'}:
        return None, 'MISSING_ARRIVAL_RECEIPT'
    elif rescheduled and status == 'CONFIRMED':
        status = 'RESCHEDULED'
    return {'status':status, 'appointment_id':current['appointment_id'], 'appointment_date':current['appointment_date'],
            'start_time':current['start_time'], 'doctor_name':current['doctor_name'] or current['doctor_id'],
            'arrived_at':arrived_at, 'rescheduled':rescheduled, 'stale':source.status == 'STALE'}, None


from fastapi import HTTPException
from psycopg.types.json import Jsonb


def get_snapshot():
    cfg = settings()
    return load_snapshot(cfg.clinic_pilot_his_db_path,cfg.clinic_branch_id,cfg.clinic_pilot_max_fresh_minutes,
                         tenant=cfg.clinic_tenant_id)


def load_drafts(conn, branch, *, patient_id=None, cutoff=None):
    clauses = ["p.action='APPOINTMENT_PENDING'", "p.detail->>'branch_id'=%s"]
    params = [branch]
    if patient_id is not None:
        clauses.append("p.detail->>'patient_uuid'=%s")
        params.append(patient_id)
    if cutoff is not None:
        clauses.append('p.created_at >= %s')
        params.append(cutoff)
    where = ' AND '.join(clauses)
    return conn.execute(f"""SELECT p.target_ref AS draft_id,p.created_at,
            p.detail || jsonb_build_object('doctor_name',coalesce(nullif(p.detail->>'doctor_name',''),p.detail->>'doctor_id')) AS booking,
            coalesce(r.action,'APPOINTMENT_PENDING') AS status FROM clinic_platform_audit_log p
            LEFT JOIN LATERAL (SELECT action FROM clinic_platform_audit_log WHERE target_ref=p.target_ref
                AND action IN ('APPOINTMENT_APPROVED','APPOINTMENT_REJECTED','APPOINTMENT_COMPLETED','APPOINTMENT_CANCELLED')
                ORDER BY created_at DESC,audit_id DESC LIMIT 1) r ON true
            WHERE {where} ORDER BY p.created_at DESC,p.audit_id DESC""", params).fetchall()


def check_consultation(conn, thread_id, account, patient_uuid, *, lock=False):
    branch = settings().clinic_branch_id
    keep_lock = ' FOR UPDATE' if lock else ''
    matched = conn.execute("""SELECT 1 FROM clinic_consult_threads
        WHERE thread_id=%s AND branch_id=%s AND account_id=%s AND patient_uuid=%s
          AND EXISTS (SELECT 1 FROM clinic_consult_messages m WHERE m.thread_id=clinic_consult_threads.thread_id
                      AND m.sender_type='PATIENT')"""+keep_lock, (thread_id,branch,account,patient_uuid)).fetchone()
    if not matched:
        raise HTTPException(404,'未找到当前就诊人可关联的咨询')


def store_pilot_observation(conn, row, thread_id, action, detail):
    conn.execute("""INSERT INTO clinic_platform_audit_log(tenant_id,actor_type,actor_id,action,target_ref,decision,detail)
        SELECT %s,'PATIENT',%s,%s,%s,'ALLOW',%s WHERE %s IS DISTINCT FROM
        (SELECT detail FROM clinic_platform_audit_log WHERE action=%s AND target_ref=%s
         AND (action='PILOT_APPOINTMENT_INTENT' OR created_at >= now() - interval '5 minutes')
         ORDER BY created_at DESC,audit_id DESC LIMIT 1)""",
        (row['tenant_id'],str(row['account_id']),action,str(thread_id),Jsonb(detail),Jsonb(detail),action,str(thread_id)))


def schedule_was_used(conn, thread_id, booking):
    evidence = conn.execute("""SELECT detail FROM clinic_platform_audit_log
        WHERE action='PILOT_SCHEDULE_EVIDENCE' AND target_ref=%s AND created_at >= now() - interval '10 minutes'
        ORDER BY created_at DESC,audit_id DESC LIMIT 1""", (str(thread_id),)).fetchone()
    if not evidence:
        return False
    # 一次动作只归因于当前会话最近一次从中台获取的排班证据。
    used = evidence['detail']
    slot = [booking['doctor_id'],booking['appointment_date'],booking['start_time']]
    return bool(used.get('procedure_type') == booking['procedure_type'] and slot in used.get('slots',[]))
