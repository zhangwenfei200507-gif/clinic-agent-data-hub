export const STANDARD_CODE_LABELS: Record<string, string> = {
  DX_IMPACTED: '阻生齿',
  DX_MISSING: '缺牙',
  DX_CARIES: '龋齿',
  DX_PERIO: '牙周病损',
  DX_PULPITIS: '牙髓炎',
  DX_APICAL: '根尖周炎',
  DX_CROWN: '全冠修复',
  DX_IMPLANT: '种植修复',
  DX_RCT: '根管治疗',
  DX_FILLING: '补牙充填',
  DX_RESIDUAL_ROOT: '残根残冠',
  DX_FRACTURE: '牙体折裂',
  DX_ORTHO: '牙齿矫正',
  PLAN_CLINICAL: '临床诊疗方案',
  EXAM_CLINICAL: '临床口腔检查',
  XRAY3D_MISSING: '3D影像·真实缺牙',
  XRAY3D_IMPACTED: '3D影像·阻生齿',
  XRAY3D_CARIES: '3D影像·龋齿',
  XRAY3D_PERIO: '3D影像·牙周异常',
  XRAY3D_CROWN: '3D影像·牙冠修复',
  XRAY3D_IMPLANT: '3D影像·种植体',
  XRAY3D_RCT: '3D影像·根管治疗',
  XRAY3D_FILLING: '3D影像·补牙充填',
  XRAY3D_RESIDUAL_ROOT: '3D影像·残根残冠',
  XRAY3D_HEALTHY: '3D影像·正常牙位',
  PROC_IMPLANT_PLACE: '种植体植入',
  PROC_EXTRACT_IMPACTED: '阻生智齿拔除',
  PROC_RCT_MOLAR: '磨牙根管治疗',
  PROC_SCALING_FULL: '全口牙周洁治',
}
export const ROLE_LABELS: Record<string,string> = {
  ADMIN:'机构管理员',DOCTOR:'主治医生',NURSE:'护理人员',IMAGING:'影像人员',SYSTEM:'系统引擎',
  FRONT_DESK:'智能客服',CONSULTANT:'口腔咨询'
}
export const CLINIC_ROLES: Record<string,string> = {
  ...ROLE_LABELS,ADMIN:ROLE_LABELS.ADMIN+' · 发放库存与收退款',DOCTOR:ROLE_LABELS.DOCTOR+' · 门诊接诊、AI 影像与 3D 牙位'
}
const labels:Record<string,string> = {
  ...STANDARD_CODE_LABELS,
  BRANCH_DEMO_01:'总院示范门诊', ALL:'全口', ALLERGY_PENDING_VERIFY:'过敏史待核实', HIGH:'高危', MEDIUM:'中危', LOW:'低危', CRITICAL:'极高危', PANORAMIC:'全景片',
  CLINICAL_EXAM_CLEANER_v2:'临床检查清洗引擎', BASELINE_VERIFIED_v2:'基线核验引擎', AGENT_CLEANER_V2:'智能语义仲裁引擎',
  XRAY_2D_TO_3D_CLEANER_v2:'影像 2D→3D 清洗引擎', INTAKE_DEID_v1:'初诊脱敏清洗引擎', AGENT_CLEANER_v2:'智能清洗引擎',
  EXAM_TOOTH_CHART:'牙位检查',EXAM_SIGNED_NOTE:'已签署病历',PRICE_MISMATCH:'价格核验拦截',
  STRICT_REFUSAL_VIOLATION:'拒答规则拦截',SOP_STRICT_REFUSAL:'缺少可靠知识依据',
  XRAY3D_CARIES:'影像 · 龋齿',XRAY3D_MISSING:'影像 · 缺牙',XRAY3D_IMPACTED:'影像 · 阻生',
  DX_CARIES:'龋齿',DX_MISSING:'缺牙',DX_IMPACTED:'阻生齿',
  PATIENT_REPORTED:'患者自述',PLAN_CLINICAL:'临床诊疗方案',FRONT_DESK_INTAKE:'诊所前台导诊对话',
  TREATMENT_PLAN:'诊疗方案',DIAGNOSIS:'诊断',PROCEDURE:'处置项目',EXAMINATION:'专科检查',
  CLINIC_AI_FRONT_DESK:'前台咨询',CLINIC_DOCTOR_VISIT:'医生接诊',AGENT_PATIENT_FOLLOWUP:'患者随访',
  AGENT_CLEANING_LOG:'清洗日志',EMR:'电子病历',IMAGING:'影像检查',CLINICAL_NOTE:'病历记录',
  DENTAL_PROCEDURE:'口腔处置',MEDICATION:'用药记录',FOLLOW_UP:'随访',BILLING:'收费记录'
}
export function clinicalText(text?:string|null) {
  return text?.replace(/\b[A-Z][A-Z0-9_]+\b/g,code=>labels[code]??code)
}
export function clinicalLabel(code?:string|null) {
  return code ? labels[code] || (/^[A-Z]+(_[A-Za-z0-9]+)+$/.test(code)?'临床记录':code) : '诊所回流'
}
