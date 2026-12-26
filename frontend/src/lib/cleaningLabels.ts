import { getLocale, type Locale } from '../../../shared/i18n'

export const factLabels: Record<string, string> = {
  GREETING: '问候',
  PAYMENT: '付款自述',
  SYMPTOM: '症状',
  HISTORY: '病史',
  NEGATION: '否定陈述',
  QUESTION: '咨询',
  PLAN: '计划',
  REPORT: '陈述',
  PATIENT_REPORTED: '保留自述',
  CONFLICT_ISOLATED: '冲突隔离',
  DEDUPLICATED: '重复信息',
  IGNORED: '不写入病历',
  EVIDENCE_ISOLATED: '证据隔离',
  VERIFIED: '已核验',
}

export const factLabelsEn: Record<string, string> = {
  GREETING: 'Greeting',
  PAYMENT: 'Payment Note',
  SYMPTOM: 'Symptom',
  HISTORY: 'History',
  NEGATION: 'Negation',
  QUESTION: 'Inquiry',
  PLAN: 'Plan',
  REPORT: 'Report',
  PATIENT_REPORTED: 'Patient Reported',
  CONFLICT_ISOLATED: 'Conflict Isolated',
  DEDUPLICATED: 'Deduplicated',
  IGNORED: 'Filtered',
  EVIDENCE_ISOLATED: 'Evidence Isolated',
  VERIFIED: 'Verified',
}

export function getFactLabel(code: string, locale: Locale = getLocale()): string {
  return locale === 'en' ? factLabelsEn[code] || code : factLabels[code] || code
}
