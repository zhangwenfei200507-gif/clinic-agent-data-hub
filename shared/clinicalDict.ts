import { getLocale, type Locale } from './i18n'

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

export const STANDARD_CODE_LABELS_EN: Record<string, string> = {
  DX_IMPACTED: 'Impacted Tooth',
  DX_MISSING: 'Missing Tooth',
  DX_CARIES: 'Dental Caries',
  DX_PERIO: 'Periodontal Lesion',
  DX_PULPITIS: 'Pulpitis',
  DX_APICAL: 'Apical Periodontitis',
  DX_CROWN: 'Crown Restoration',
  DX_IMPLANT: 'Implant Restoration',
  DX_RCT: 'Root Canal Therapy',
  DX_FILLING: 'Composite Filling',
  DX_RESIDUAL_ROOT: 'Residual Root',
  DX_FRACTURE: 'Tooth Fracture',
  DX_ORTHO: 'Orthodontics',
  PLAN_CLINICAL: 'Clinical Treatment Plan',
  EXAM_CLINICAL: 'Clinical Oral Exam',
  XRAY3D_MISSING: '3D Imaging · Missing Tooth',
  XRAY3D_IMPACTED: '3D Imaging · Impacted Tooth',
  XRAY3D_CARIES: '3D Imaging · Caries',
  XRAY3D_PERIO: '3D Imaging · Periodontal Alert',
  XRAY3D_CROWN: '3D Imaging · Crown Restoration',
  XRAY3D_IMPLANT: '3D Imaging · Dental Implant',
  XRAY3D_RCT: '3D Imaging · Root Canal',
  XRAY3D_FILLING: '3D Imaging · Composite Filling',
  XRAY3D_RESIDUAL_ROOT: '3D Imaging · Residual Root',
  XRAY3D_HEALTHY: '3D Imaging · Healthy Tooth',
  PROC_IMPLANT_PLACE: 'Dental Implant Placement',
  PROC_EXTRACT_IMPACTED: 'Impacted Wisdom Tooth Extraction',
  PROC_RCT_MOLAR: 'Molar Root Canal Therapy',
  PROC_SCALING_FULL: 'Full-Mouth Ultrasonic Scaling',
}

export const ROLE_LABELS: Record<string, string> = {
  ADMIN: '机构管理员',
  DOCTOR: '主治医生',
  NURSE: '护理人员',
  IMAGING: '影像人员',
  SYSTEM: '系统引擎',
  FRONT_DESK: '智能客服',
  CONSULTANT: '口腔咨询',
}

export const ROLE_LABELS_EN: Record<string, string> = {
  ADMIN: 'Institution Admin',
  DOCTOR: 'Attending Dentist',
  NURSE: 'Dental Nurse',
  IMAGING: 'Imaging Specialist',
  SYSTEM: 'System Engine',
  FRONT_DESK: 'AI Concierge',
  CONSULTANT: 'Dental Consultant',
}

export const CLINIC_ROLES: Record<string, string> = {
  ...ROLE_LABELS,
  ADMIN: ROLE_LABELS.ADMIN + ' · 发放库存与收退款',
  DOCTOR: ROLE_LABELS.DOCTOR + ' · 门诊接诊、AI 影像与 3D 牙位',
}

export const CLINIC_ROLES_EN: Record<string, string> = {
  ...ROLE_LABELS_EN,
  ADMIN: ROLE_LABELS_EN.ADMIN + ' · Inventory & Billing Control',
  DOCTOR: ROLE_LABELS_EN.DOCTOR + ' · Encounters, AI Imaging & 3D Twin',
}

export function getRoleLabel(role?: string | null, locale: Locale = getLocale()): string {
  if (!role) return locale === 'en' ? 'Unknown Role' : '未知角色'
  const key = role.toUpperCase()
  return locale === 'en' ? ROLE_LABELS_EN[key] || role : ROLE_LABELS[key] || role
}

export function getClinicRoleLabel(role?: string | null, locale: Locale = getLocale()): string {
  if (!role) return ''
  const key = role.toUpperCase()
  return locale === 'en' ? CLINIC_ROLES_EN[key] || ROLE_LABELS_EN[key] || role : CLINIC_ROLES[key] || ROLE_LABELS[key] || role
}

const labelsZh: Record<string, string> = {
  ...STANDARD_CODE_LABELS,
  BRANCH_DEMO_01: '总院示范门诊',
  ALL: '全口',
  ALLERGY_PENDING_VERIFY: '过敏史待核实',
  HIGH: '高危',
  MEDIUM: '中危',
  LOW: '低危',
  CRITICAL: '极高危',
  PANORAMIC: '全景片',
  CLINICAL_EXAM_CLEANER_v2: '临床检查清洗引擎',
  BASELINE_VERIFIED_v2: '基线核验引擎',
  AGENT_CLEANER_V2: '智能语义仲裁引擎',
  XRAY_2D_TO_3D_CLEANER_v2: '影像 2D→3D 清洗引擎',
  INTAKE_DEID_v1: '初诊脱敏清洗引擎',
  AGENT_CLEANER_v2: '智能清洗引擎',
  EXAM_TOOTH_CHART: '牙位检查',
  EXAM_SIGNED_NOTE: '已签署病历',
  PRICE_MISMATCH: '价格核验拦截',
  STRICT_REFUSAL_VIOLATION: '拒答规则拦截',
  SOP_STRICT_REFUSAL: '缺少可靠知识依据',
  XRAY3D_CARIES: '影像 · 龋齿',
  XRAY3D_MISSING: '影像 · 缺牙',
  XRAY3D_IMPACTED: '影像 · 阻生',
  DX_CARIES: '龋齿',
  DX_MISSING: '缺牙',
  DX_IMPACTED: '阻生齿',
  PATIENT_REPORTED: '患者自述',
  PLAN_CLINICAL: '临床诊疗方案',
  FRONT_DESK_INTAKE: '诊所前台导诊对话',
  TREATMENT_PLAN: '诊疗方案',
  DIAGNOSIS: '诊断',
  PROCEDURE: '处置项目',
  EXAMINATION: '专科检查',
  CLINIC_AI_FRONT_DESK: '前台咨询',
  CLINIC_DOCTOR_VISIT: '医生接诊',
  AGENT_PATIENT_FOLLOWUP: '患者随访',
  AGENT_CLEANING_LOG: '清洗日志',
  EMR: '电子病历',
  IMAGING: '影像检查',
  CLINICAL_NOTE: '病历记录',
  DENTAL_PROCEDURE: '口腔处置',
  MEDICATION: '用药记录',
  FOLLOW_UP: '随访',
  BILLING: '收费记录',
}

const labelsEn: Record<string, string> = {
  ...STANDARD_CODE_LABELS_EN,
  BRANCH_DEMO_01: 'Main Flagship Clinic',
  ALL: 'Full Mouth',
  ALLERGY_PENDING_VERIFY: 'Allergy Pending Verification',
  HIGH: 'High Risk',
  MEDIUM: 'Moderate Risk',
  LOW: 'Low Risk',
  CRITICAL: 'Critical Risk',
  PANORAMIC: 'Panoramic X-Ray',
  CLINICAL_EXAM_CLEANER_v2: 'Clinical Exam Cleaner v2',
  BASELINE_VERIFIED_v2: 'Baseline Verification Engine',
  AGENT_CLEANER_V2: 'Semantic Arbitration Engine',
  XRAY_2D_TO_3D_CLEANER_v2: '2D-to-3D Imaging Cleaner',
  INTAKE_DEID_v1: 'Intake De-ID Cleaner',
  AGENT_CLEANER_v2: 'Autonomous Cleaner Engine',
  EXAM_TOOTH_CHART: 'Tooth Chart Exam',
  EXAM_SIGNED_NOTE: 'Signed Clinical Note',
  PRICE_MISMATCH: 'Price Verification Block',
  STRICT_REFUSAL_VIOLATION: 'Strict Refusal Block',
  SOP_STRICT_REFUSAL: 'Insufficient Grounded Evidence',
  XRAY3D_CARIES: 'Imaging · Caries',
  XRAY3D_MISSING: 'Imaging · Missing',
  XRAY3D_IMPACTED: 'Imaging · Impacted',
  DX_CARIES: 'Dental Caries',
  DX_MISSING: 'Missing Tooth',
  DX_IMPACTED: 'Impacted Tooth',
  PATIENT_REPORTED: 'Patient Reported',
  PLAN_CLINICAL: 'Clinical Treatment Plan',
  FRONT_DESK_INTAKE: 'Clinic AI Intake Dialog',
  TREATMENT_PLAN: 'Treatment Plan',
  DIAGNOSIS: 'Diagnosis',
  PROCEDURE: 'Procedure',
  EXAMINATION: 'Clinical Exam',
  CLINIC_AI_FRONT_DESK: 'AI Concierge Chat',
  CLINIC_DOCTOR_VISIT: 'Doctor Encounter',
  AGENT_PATIENT_FOLLOWUP: 'Patient Follow-Up',
  AGENT_CLEANING_LOG: 'Cleaning Audit Log',
  EMR: 'Electronic Medical Record',
  IMAGING: 'Dental Imaging',
  CLINICAL_NOTE: 'Clinical Note',
  DENTAL_PROCEDURE: 'Dental Procedure',
  MEDICATION: 'Medication',
  FOLLOW_UP: 'Follow-Up',
  BILLING: 'Billing Record',
}

export function clinicalText(text?: string | null, locale: Locale = getLocale()) {
  const dict = locale === 'en' ? labelsEn : labelsZh
  return text?.replace(/\b[A-Z][A-Z0-9_]+\b/g, (code) => dict[code] ?? code)
}

export function clinicalLabel(code?: string | null, locale: Locale = getLocale()) {
  const dict = locale === 'en' ? labelsEn : labelsZh
  if (!code) return locale === 'en' ? 'Clinic Feedback' : '诊所回流'
  return dict[code] || (/^[A-Z]+(_[A-Za-z0-9]+)+$/.test(code) ? (locale === 'en' ? 'Clinical Record' : '临床记录') : code)
}
