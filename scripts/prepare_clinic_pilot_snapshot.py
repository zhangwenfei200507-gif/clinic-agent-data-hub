"""仅为本地隔离验收生成合成 HIS 只读适配器输入。"""

from argparse import ArgumentParser
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import sqlite3
from uuid import UUID


def parse_case(value):
    draft_id, patient_id, status = value.split(',')
    status = status.upper()
    if status not in {'PENDING','CONFIRMED','RESCHEDULED','CANCELLED','ARRIVED','NO_SHOW'}:
        raise ValueError('无效的合成预约状态')
    return str(UUID(draft_id)),str(UUID(patient_id)),status


def create(output, tenant, branch, cases, *, date_override=None):
    """生成新文件，拒绝覆盖原快照。每个病例只接收明确关联的中台草稿编号。"""
    day = date_override or date.today()
    stamp = datetime.now(timezone.utc).isoformat()
    with output.open('xb'):
        pass
    with closing(sqlite3.connect(output)) as db, db:
        db.executescript("""
            CREATE TABLE pilot_snapshot(tenant_id TEXT NOT NULL, branch_id TEXT PRIMARY KEY, exported_at TEXT NOT NULL);
            CREATE TABLE doctors(doctor_id TEXT PRIMARY KEY,doctor_name TEXT NOT NULL,title TEXT NOT NULL,
                specialty_tags_json TEXT NOT NULL,default_chair_no TEXT NOT NULL);
            CREATE TABLE doctor_shifts(shift_id TEXT PRIMARY KEY,branch_id TEXT NOT NULL,doctor_id TEXT NOT NULL,
                shift_date TEXT NOT NULL,start_time TEXT NOT NULL,end_time TEXT NOT NULL,is_available INTEGER NOT NULL);
            CREATE TABLE appointments(appointment_id TEXT PRIMARY KEY,branch_id TEXT NOT NULL,patient_source_id TEXT NOT NULL,
                doctor_id TEXT NOT NULL,chair_no TEXT NOT NULL,appointment_date TEXT NOT NULL,start_time TEXT NOT NULL,
                duration_minutes INTEGER NOT NULL,procedure_type TEXT NOT NULL,status TEXT NOT NULL,notes TEXT);
            CREATE TABLE pilot_appointment_links(branch_id TEXT NOT NULL,appointment_id TEXT NOT NULL,clinic_draft_id TEXT NOT NULL,
                replacement_appointment_id TEXT,PRIMARY KEY(branch_id,appointment_id),UNIQUE(branch_id,clinic_draft_id));
            CREATE TABLE pilot_patient_links(branch_id TEXT NOT NULL,patient_source_id TEXT NOT NULL,patient_uuid TEXT NOT NULL,
                PRIMARY KEY(branch_id,patient_source_id));
            CREATE TABLE pilot_arrivals(branch_id TEXT NOT NULL,appointment_id TEXT NOT NULL,arrived_at TEXT NOT NULL,
                PRIMARY KEY(branch_id,appointment_id));
            INSERT INTO doctors VALUES('DOC_PILOT_01','许医生（合成）','全科医生','["GENERAL","EXAM"]','CHAIR_PILOT_01');
        """)
        db.execute('INSERT INTO pilot_snapshot VALUES(?,?,?)', (tenant,branch,stamp))
        db.executemany('INSERT INTO doctor_shifts VALUES(?,?,?,?,?,?,?)', [
            (f'PILOT-SHIFT-{offset}',branch,'DOC_PILOT_01',(day+timedelta(days=offset)).isoformat(),'09:00','17:00',1)
            for offset in range(14)
        ])
        for index,(draft_id,patient_uuid,status) in enumerate(cases):
            source_id = f'PILOT-PATIENT-{patient_uuid}'
            appointment_id = f'PILOT-BOOKING-{draft_id}'
            replacement = f'{appointment_id}-REPLACEMENT' if status == 'RESCHEDULED' else None
            slot = f'{9+(index//2)%7:02}:{(index%2)*30:02}'
            db.execute('INSERT OR IGNORE INTO pilot_patient_links VALUES(?,?,?)', (branch,source_id,patient_uuid))
            attrs = (branch,source_id,'DOC_PILOT_01','CHAIR_PILOT_01',(day+timedelta(days=index//14)).isoformat())
            target_status = 'CONFIRMED' if status == 'ARRIVED' else status
            db.execute('INSERT INTO appointments VALUES(?,?,?,?,?,?,?,?,?,?,NULL)',
                       (appointment_id,*attrs,slot,30,'PROC_EXAM_COMPREHENSIVE',target_status))
            if replacement:
                db.execute('INSERT INTO appointments VALUES(?,?,?,?,?,?,?,?,?,?,NULL)',
                           (replacement,*attrs,'16:00',30,'PROC_EXAM_COMPREHENSIVE','CONFIRMED'))
            db.execute('INSERT INTO pilot_appointment_links VALUES(?,?,?,?)', (branch,appointment_id,draft_id,replacement))
            if status == 'ARRIVED':
                db.execute('INSERT INTO pilot_arrivals VALUES(?,?,?)', (branch,appointment_id,stamp))


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--output',required=True,type=Path)
    parser.add_argument('--tenant',required=True)
    parser.add_argument('--branch',required=True)
    parser.add_argument('--date',type=date.fromisoformat)
    parser.add_argument('--case',action='append',type=parse_case,default=[],metavar='DRAFT_UUID,PATIENT_UUID,STATUS')
    args = parser.parse_args()
    create(args.output,args.tenant,args.branch,args.case,date_override=args.date)
    print(f'已生成合成只读院内快照，共 {len(args.case)} 条关联预约')
