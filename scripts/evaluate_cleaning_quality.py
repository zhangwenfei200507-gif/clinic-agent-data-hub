
"""对固定合成文本进行独立模型实测，不写患者数据。"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from time import monotonic
from dental_hub.pipelines.agentic_cleaner import AgenticCleaningEngine
from dental_hub.pipelines.cleaning_decisions import grounded_alert

OLD = 'bbbbbbbb-aaaa-4444-8888-000000000001'
DAY = '2026-12-18'


def evaluate(case):
    engine = AgenticCleaningEngine()
    count = 0
    original = engine.client.chat_completions
    def counted(**kwargs):
        nonlocal count
        count += 1
        return original(**kwargs)
    engine.client.chat_completions = counted
    role = case.get('role','PATIENT')
    clinical = role == 'DOCTOR'
    history = []
    if 'history' in case:
        history.append(dict(event_id=OLD, encounter_date='2026-10-05' if clinical else DAY,
            anatomical_site=case['site'],event_type='PROCEDURE' if clinical else 'PATIENT_REPORTED',
            standard_code='PROC_EXTRACTION' if clinical else None, raw_description=case['history'],
            verification_status='VERIFIED' if clinical else 'PENDING_REVIEW'))
    start = monotonic()
    row = dict(category=case['category'],text=case['text'],expected=case['expected'],ok=False)
    try:
        out = engine.clean_record(clean_text=case['text'],speaker_role=role,interaction_date=DAY,
            source_channel='CLEANING_QA',patient_history=history)
        quote = out.extraction.evidence_quote
        exact = bool(quote and case['text'][out.char_start:out.char_end] == quote)
        flags = [a.code for a in out.active_alerts if grounded_alert(case['text'],a.evidence_quote)]
        row.update(verdict=out.effective_decision,sites=out.extraction.anatomical_sites,
                   alerts=flags,quote=quote,model=out.extractor_model,judge=out.judge_model)
        if case['category']=='否定主体':
            row['ok'] = not flags
        elif case['category']=='时间部位':
            row['ok'] = (row['verdict']=='ACCEPT_NEW' and row['sites']==[case['site']]
                         and exact and case['time'] in quote)
        else:
            row['ok'] = row['verdict']==case['expected'] and (exact or row['verdict']=='NOOP')
            if case['category']=='更正':
                row['ok'] = bool(row['ok'] and out.judgement.superseded_event_ids==[OLD])
        if out.evidence_invalid:
            row['ok'] = False
            row['error'] = '证据校验未通过'
    except Exception as exc:
        row['error'] = type(exc).__name__
    row.update(seconds=round(monotonic()-start,2),calls=count)
    return row


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--split',choices=['调试','留验'],default='调试')
    parser.add_argument('--runs',type=int,default=1)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    cases=json.loads((Path(__file__).resolve().parents[1]/'tests/fixtures/cleaning_cases.json').read_text(encoding='utf8'))
    with args.output.open('w',encoding='utf8') as f, ThreadPoolExecutor(max_workers=4) as pool:
        for i in range(args.runs):
            start=monotonic()
            rows=[]
            for row in pool.map(evaluate,[c for c in cases if c['split']==args.split]):
                rows.append(row)
                print(json.dumps(dict(row,run=i+1,split=args.split),ensure_ascii=False),file=f,flush=True)
            print(i+1,sum(r['ok'] for r in rows),len(rows),sum(r['calls'] for r in rows),
                  round(monotonic()-start,1),Counter(r['category'] for r in rows if not r['ok']),flush=True)
