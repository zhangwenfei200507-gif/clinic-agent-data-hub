"""输入粒度的决定。逐项证据由现有血缘表维护。"""
import re


def is_payment_only(text):
    return bool(re.fullmatch(r'(?:我|患者)?(?:今天|昨天|刚才|刚刚)?(?:已经|已|刚)?(?:付过钱|付了钱|付了|付款|支付|交费|缴费|结账)(?:[¥￥]?\s*\d+(?:\.\d{1,2})?\s*(?:元|块钱|块))?(?:了)?[。！! ]*', text.strip()))


def allow_master_alert(outcome, text, quote):
    return outcome == 'VERIFIED' and grounded_alert(text, quote)


def grounded_alert(text, quote):
    if not quote or quote not in text:
        return False
    prefix = re.split(r'[。；，,;\n]', text[:text.index(quote)])[-1]
    return not re.search(r'父亲|母亲|家属|家族史|爸爸|妈妈|孩子|儿子|女儿|姐姐|妹妹|哥哥|弟弟|丈夫|妻子|爱人|否认|没有|并无|并未|从未|无[^，。；,;]{0,16}过敏|无过敏|不过敏|没怀孕|未怀孕', prefix + quote)


def record_decision(conn, payload, key, outcome, version, raw_id=None):
    conn.execute("""INSERT INTO cleaning_decisions
        (tenant_id,branch_id,patient_uuid,source_key,source_channel,outcome,rule_version,raw_id)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
        (payload.tenant_id,payload.branch_id,payload.patient_uuid,key,payload.source_channel,outcome,version,raw_id))


def record_use(conn, tenant, branch, patient, event_id, action_id, purpose):
    """只有实际采用且逐字核对通过的同一患者记录可登记引用。"""
    if purpose not in ('患者档案摘要','患者会话回复') or not action_id:
        return False
    return bool(conn.execute("""
        INSERT INTO evidence_uses(tenant_id,branch_id,patient_uuid,event_id,purpose,action_id)
        SELECT e.tenant_id,e.branch_id,e.patient_uuid,e.event_id,%s,%s
        FROM clinical_anatomical_events e
        JOIN data_lineage_links l ON l.tenant_id=e.tenant_id AND l.target_record_id=e.event_id
          AND l.target_table='clinical_anatomical_events'
        JOIN raw_ingestion_records r ON r.tenant_id=e.tenant_id AND r.raw_id=l.raw_id
          AND r.source_system=e.source_system AND (r.source_record_id=e.source_record_id OR
              e.source_record_id=left(r.source_record_id,110)||':fact:'||(e.structured_attributes->>'fact_index'))
          AND r.payload_sha256=l.raw_payload_sha256
        JOIN cleaning_decisions d ON d.raw_id=r.raw_id AND d.patient_uuid=e.patient_uuid
          AND d.branch_id=e.branch_id AND d.tenant_id=e.tenant_id
        WHERE e.tenant_id=%s AND e.branch_id=%s AND e.patient_uuid=%s AND e.event_id=%s
          AND e.sensitivity_level='NORMAL' AND l.char_start>=0 AND l.char_end>l.char_start
          AND d.outcome='PATIENT_REPORTED' AND e.event_type='PATIENT_REPORTED'
          AND e.verification_status IN ('PENDING_REVIEW','EXTRACTED')
          AND substring(r.desensitized_payload->>'cleaned_text' FROM l.char_start+1 FOR l.char_end-l.char_start)=l.evidence_quote
        ON CONFLICT DO NOTHING RETURNING event_id""",
        (purpose,action_id,tenant,branch,patient,event_id)).fetchone())


def profile_excerpt(conn, tenant, branch, patient):
    """仅在实际组装最新患者自述摘要时登记一次使用。"""
    item = conn.execute("""
        SELECT e.event_id, e.encounter_date, l.evidence_quote
        FROM clinical_anatomical_events e
        JOIN data_lineage_links l ON l.tenant_id=e.tenant_id AND l.target_record_id=e.event_id
          AND l.target_table='clinical_anatomical_events'
        JOIN raw_ingestion_records r ON r.tenant_id=e.tenant_id AND r.raw_id=l.raw_id
          AND r.source_system=e.source_system AND (r.source_record_id=e.source_record_id OR
              e.source_record_id=left(r.source_record_id,110)||':fact:'||(e.structured_attributes->>'fact_index'))
          AND r.payload_sha256=l.raw_payload_sha256 AND l.char_start>=0 AND l.char_end>l.char_start
          AND substring(r.desensitized_payload->>'cleaned_text' FROM l.char_start+1 FOR l.char_end-l.char_start)=l.evidence_quote
        JOIN cleaning_decisions d ON d.raw_id=l.raw_id AND d.patient_uuid=e.patient_uuid
          AND d.tenant_id=e.tenant_id AND d.branch_id=e.branch_id
        WHERE e.tenant_id=%s AND e.branch_id=%s AND e.patient_uuid=%s
          AND d.outcome='PATIENT_REPORTED' AND e.event_type='PATIENT_REPORTED'
          AND e.verification_status IN ('PENDING_REVIEW','EXTRACTED') AND e.sensitivity_level='NORMAL'
          AND (substring(e.raw_description FROM l.char_start+1 FOR l.char_end-l.char_start)=l.evidence_quote
               OR (e.structured_attributes ? 'fact_index' AND position(l.evidence_quote in e.raw_description)>0))
        ORDER BY e.encounter_date DESC,e.created_at DESC,e.event_id LIMIT 1""",
        (tenant,branch,patient)).fetchone()
    if item:
        record_use(conn,tenant,branch,patient,item['event_id'],'latest_report','患者档案摘要')
    return item


def quality_summary(conn, tenant, branch):
    return conn.execute("""
        WITH d AS (
          SELECT * FROM cleaning_decisions WHERE tenant_id=%s AND branch_id=%s
          AND created_at >= now()-interval '7 days'
        ), pending AS (
          SELECT DISTINCT j.patient_uuid,mid FROM clinic_feedback_jobs j
          CROSS JOIN LATERAL unnest(j.message_ids) mid
          WHERE j.tenant_id=%s AND j.branch_id=%s AND j.state='PENDING'
          AND j.created_at >= now()-interval '7 days'
          AND NOT EXISTS (SELECT FROM d WHERE d.patient_uuid=j.patient_uuid AND d.source_key=mid::text)
        ), facts AS (
          SELECT DISTINCT e.event_id,
            l.raw_payload_sha256=r.payload_sha256 AND l.char_start>=0 AND l.char_end>l.char_start
            AND substring(r.desensitized_payload->>'cleaned_text' FROM l.char_start+1 FOR l.char_end-l.char_start)=l.evidence_quote AS covered
          FROM d JOIN raw_ingestion_records r ON r.raw_id=d.raw_id AND r.tenant_id=d.tenant_id
          JOIN clinical_anatomical_events e ON e.tenant_id=d.tenant_id AND e.branch_id=d.branch_id
            AND e.patient_uuid=d.patient_uuid AND e.source_system=r.source_system
            AND (e.source_record_id=r.source_record_id OR
                 e.source_record_id=left(r.source_record_id,110)||':fact:'||(e.structured_attributes->>'fact_index'))
          LEFT JOIN data_lineage_links l ON l.raw_id=d.raw_id AND l.target_record_id=e.event_id
            AND l.tenant_id=d.tenant_id AND l.target_table='clinical_anatomical_events'
        )
        SELECT count(*)+(SELECT count(*) FROM pending) AS inputs, count(*) AS completed,
          count(*) FILTER (WHERE outcome='DEDUPLICATED') AS duplicates,
          count(*) FILTER (WHERE outcome IN ('CONFLICT_ISOLATED','EVIDENCE_ISOLATED')) AS isolated,
          (SELECT count(DISTINCT event_id) FROM facts) AS facts,
          (SELECT count(DISTINCT event_id) FROM facts WHERE covered) AS covered,
          (SELECT count(*) FROM evidence_uses u WHERE u.tenant_id=%s AND u.branch_id=%s
            AND u.event_id IN (SELECT event_id FROM facts)) AS uses
        FROM d""", (tenant,branch,tenant,branch,tenant,branch)).fetchone()
