"""固定业务枚举加展示标签，不改动原始码、自由文本、审计内容与身份信息。"""
LABELS = {
    "BRANCH_DEMO_01":"总院示范门诊","PLAN_CLINICAL":"临床诊疗方案","ALLERGY_PENDING_VERIFY":"过敏史待核实",
    "HIGH":"高危","LOW":"低危","MEDIUM":"中危","PANORAMIC":"全景片","PRICE_MISMATCH":"价格核验拦截",
    "SOP_STRICT_REFUSAL":"缺少可靠知识依据","DOCTOR":"主治医生","ADMIN":"机构管理员","NURSE":"护理人员",
    "IMAGING":"影像人员","FRONT_DESK":"智能客服","PATIENT_REPORTED":"患者自述","TREATMENT_PLAN":"诊疗方案",
    "VERIFIED":"已核验","CONFLICT_PENDING":"冲突已隔离","SUPERSEDED":"已替代","EXTRACTED":"已提取",
    "PENDING_REVIEW":"待核实","RELEASED_TO_PATIENT":"已向患者发布","PATIENT":"患者","SYSTEM":"系统",
    "DIAGNOSIS":"诊断","PROCEDURE":"处置","EXAM":"检查","PRESCRIPTION":"处方",
}
for code,zh in {"CARIES":"龋坏","MISSING":"缺牙","IMPACTED":"阻生齿","HEALTHY":"健康","CROWN":"牙冠",
                "ROOT_CANAL":"根管治疗","IMPLANT":"种植体","FILLED":"已充填","FILLING":"充填"}.items():
    LABELS["XRAY3D_"+code]="影像 · "+zh
    LABELS["DX_"+code]=zh

def labels(data):
    if isinstance(data,list):
        return [labels(row) for row in data]
    if not isinstance(data,dict):
        return data
    result=dict(data)
    for k,v in data.items():
        if k in ("items","alerts","allergies","clinical_alerts","events","conflicting_history","timeline","identity"):
            result[k]=labels(v)
        if k=="guardrail_flags" and isinstance(v,list):
            result["guardrail_flags_label"]=[LABELS.get(code,code) for code in v]
        elif k in ("branch_id","code","standard_code","event_type","severity","modality","verification_status",
                   "operator_role","primary_role","status","source_system","last_audit_rule") and isinstance(v,str) and v in LABELS:
            result.setdefault(k+"_label",LABELS[v])
    return result
