import { getLocale, type Locale } from '../../../../shared/i18n'

export type ToothCondition =
  | 'HEALTHY'
  | 'MISSING'
  | 'IMPLANT'
  | 'ROOT_CANAL'
  | 'CROWN'
  | 'FILLING'
  | 'CARIES'
  | 'IMPACTED'
  | 'PERIO'

export type ToothType = 'INCISOR' | 'CANINE' | 'PREMOLAR' | 'MOLAR'

export interface ToothTimelineEvent {
  event_id: string
  encounter_date: string
  anatomical_site: string
  event_type: string
  standard_code: string
  description: string
  verification_status: string
  confidence_score: number
  attending_doctor_id?: string | null
  verified_by_billing?: boolean
  inferred_condition: ToothCondition
  is_conflict: boolean
  is_patient_reported: boolean
  is_verified: boolean
  created_at?: string | null
}

export interface LinkedDentalImage {
  asset_id: string
  encounter_id?: string | null
  order_id?: string | null
  modality: string
  description: string
  status?: string
  quality_status?: string | null
  uploader_role?: string
  created_at?: string | null
  released_at?: string | null
  file_url: string
}

export interface ToothRecord {
  fdi: string
  quadrant: number
  position: number
  arch: 'UPPER' | 'LOWER'
  side: 'RIGHT' | 'LEFT'
  tooth_type: ToothType
  name_zh: string
  condition: ToothCondition
  condition_label: string
  is_missing: boolean
  has_conflict: boolean
  has_patient_reported: boolean
  verified_source?: 'IMAGING_SCAN' | 'CLINICAL_VERIFIED' | 'PATIENT_REPORTED' | 'NONE'
  imaging_note?: string
  patient_note?: string
  clinical_summary: string
  event_count?: number
  timeline?: ToothTimelineEvent[]
  conflict_records?: ToothTimelineEvent[]
  patient_reported_records?: ToothTimelineEvent[]
  linked_images?: LinkedDentalImage[]
}

export interface DentalSnapshotSummary {
  snapshot_id: string
  branch_id?: string
  source_encounter_id?: string | null
  source_order_id?: string | null
  source_asset_ids?: string[]
  scan_modality: 'INTRAORAL_3D' | 'CBCT_3D' | 'PANORAMIC_MAPPED' | 'CLINICAL_CHART'
  scan_modality_label: string
  teeth_state?: Array<{ fdi: string; condition: ToothCondition; note?: string; patient_note?: string }>
  summary_note?: string
  captured_by_staff_id?: string
  captured_by_name?: string
  captured_by_role?: string
  status: 'CAPTURED' | 'DOCTOR_REVIEWED' | 'RELEASED_TO_PATIENT'
  status_label: string
  doctor_review_note?: string
  patient_friendly_summary?: string
  reviewed_by_staff_id?: string | null
  reviewed_by_name?: string | null
  reviewed_at?: string | null
  released_at?: string | null
  created_at?: string | null
  updated_at?: string | null
}

export interface DentalTwinData {
  patient_uuid: string
  tenant_id: string
  branch_id: string
  viewer_role: string
  patient_profile: {
    gender: string | null
    age_group: string | null
    age_months: number | null
    lifecycle_stage: string | null
    l1_profile_summary: string
  }
  risk_alerts: {
    clinical_alerts: unknown[]
    allergies: unknown[]
    systemic_conditions: unknown[]
  }
  stats: {
    total: number
    healthy: number
    missing: number
    restored: number
    attention: number
    conflict: number
    patient_reported: number
  }
  latest_snapshot: DentalSnapshotSummary | null
  snapshot_history: DentalSnapshotSummary[]
  linked_images: LinkedDentalImage[]
  global_events: ToothTimelineEvent[]
  teeth: ToothRecord[]
}

export interface PatientReleasedDentalTwin {
  released: boolean
  snapshot_id?: string
  scan_modality?: string
  scan_modality_label?: string
  doctor_summary?: string
  reviewed_by_name?: string
  released_at?: string | null
  captured_at?: string | null
  stats?: {
    total: number
    healthy: number
    missing: number
    restored: number
    attention: number
  }
  released_images?: LinkedDentalImage[]
  teeth: ToothRecord[]
}

export const TOOTH_CONDITION_META: Record<
  ToothCondition,
  {
    label: string
    shortLabel: string
    colorHex: string
    emissiveHex: string
    badgeBg: string
    badgeText: string
    badgeBorder: string
    description: string
  }
> = {
  HEALTHY: {
    label: '健康正常',
    shortLabel: '健康',
    colorHex: '#eef4f8',
    emissiveHex: '#1e3a4c',
    badgeBg: 'rgba(148, 163, 184, 0.14)',
    badgeText: '#475569',
    badgeBorder: 'rgba(148, 163, 184, 0.35)',
    description: '牙体形态完整，无已记录病灶或修复体。',
  },
  MISSING: {
    label: '缺牙（真实空槽）',
    shortLabel: '缺牙',
    colorHex: '#64748b',
    emissiveHex: '#38bdf8',
    badgeBg: 'rgba(100, 116, 139, 0.16)',
    badgeText: '#334155',
    badgeBorder: 'rgba(100, 116, 139, 0.45)',
    description: '3D 牙弓中已真实移除牙体，保留可点击牙槽空位与拔牙历史。',
  },
  IMPLANT: {
    label: '种植体修复',
    shortLabel: '种植',
    colorHex: '#14b8a6',
    emissiveHex: '#0d9488',
    badgeBg: 'rgba(13, 148, 136, 0.16)',
    badgeText: '#0f766e',
    badgeBorder: 'rgba(13, 148, 136, 0.45)',
    description: '骨内钛螺纹种植体 + 基台 + 翡翠青全瓷牙冠（X 光透视可见钛钉）。',
  },
  ROOT_CANAL: {
    label: '根管治疗',
    shortLabel: '根管',
    colorHex: '#38bdf8',
    emissiveHex: '#0284c7',
    badgeBg: 'rgba(2, 132, 199, 0.15)',
    badgeText: '#0369a1',
    badgeBorder: 'rgba(56, 189, 248, 0.45)',
    description: '牙髓腔与根管已完成充填（X 光透视可见发光根管充填芯）。',
  },
  CROWN: {
    label: '全瓷冠 / 修复体',
    shortLabel: '牙冠',
    colorHex: '#2dd4bf',
    emissiveHex: '#0d9488',
    badgeBg: 'rgba(20, 184, 166, 0.15)',
    badgeText: '#0f766e',
    badgeBorder: 'rgba(45, 212, 191, 0.45)',
    description: '高光泽全瓷牙冠包裹修复，颈缘带医疗青微光环。',
  },
  FILLING: {
    label: '补牙（树脂充填）',
    shortLabel: '补牙',
    colorHex: '#60a5fa',
    emissiveHex: '#2563eb',
    badgeBg: 'rgba(59, 130, 246, 0.14)',
    badgeText: '#1d4ed8',
    badgeBorder: 'rgba(96, 165, 250, 0.45)',
    description: '咬合面可见高光复合树脂充填嵌体补片。',
  },
  CARIES: {
    label: '龋齿 / 病灶待治',
    shortLabel: '龋齿',
    colorHex: '#f59e0b',
    emissiveHex: '#d97706',
    badgeBg: 'rgba(245, 158, 11, 0.16)',
    badgeText: '#b45309',
    badgeBorder: 'rgba(245, 158, 11, 0.5)',
    description: '牙冠咬合面呈现暗琥珀色龋坏病灶标识，需临床处理。',
  },
  IMPACTED: {
    label: '阻生齿',
    shortLabel: '阻生',
    colorHex: '#fb7185',
    emissiveHex: '#e11d48',
    badgeBg: 'rgba(244, 63, 94, 0.15)',
    badgeText: '#be123c',
    badgeBorder: 'rgba(251, 113, 133, 0.48)',
    description: '3D 呈现近中倾斜埋伏阻生姿态与红橙预警光晕。',
  },
  PERIO: {
    label: '牙周异常',
    shortLabel: '牙周',
    colorHex: '#fb923c',
    emissiveHex: '#ea580c',
    badgeBg: 'rgba(249, 115, 22, 0.15)',
    badgeText: '#c2410c',
    badgeBorder: 'rgba(251, 146, 60, 0.48)',
    description: '牙颈部牙龈缘浮现橙色牙周炎症监测环。',
  },
}

export const TOOTH_CONDITION_META_EN: Record<
  ToothCondition,
  {
    label: string
    shortLabel: string
    description: string
  }
> = {
  HEALTHY: {
    label: 'Healthy',
    shortLabel: 'OK',
    description: 'Intact tooth structure with no recorded lesions or restorations.',
  },
  MISSING: {
    label: 'Missing (True Socket)',
    shortLabel: 'Miss',
    description: 'Physically removed from the 3D arch, retaining a clickable extraction socket and history.',
  },
  IMPLANT: {
    label: 'Dental Implant',
    shortLabel: 'Impl',
    description: 'Intraosseous titanium implant + abutment + all-ceramic crown (fixture visible in X-Ray mode).',
  },
  ROOT_CANAL: {
    label: 'Root Canal Therapy',
    shortLabel: 'RCT',
    description: 'Pulp chamber and canals obturated (illuminated canal core visible in X-Ray mode).',
  },
  CROWN: {
    label: 'All-Ceramic Crown',
    shortLabel: 'Crwn',
    description: 'Full-coverage all-ceramic crown with cervical teal margin ring.',
  },
  FILLING: {
    label: 'Composite Filling',
    shortLabel: 'Fill',
    description: 'Occlusal composite resin restoration patch highlighted on crown.',
  },
  CARIES: {
    label: 'Caries / Lesion',
    shortLabel: 'Cary',
    description: 'Amber caries lesion marker on occlusal surface requiring clinical treatment.',
  },
  IMPACTED: {
    label: 'Impacted Tooth',
    shortLabel: 'Impc',
    description: 'Mesially inclined impacted orientation with rose warning halo in 3D view.',
  },
  PERIO: {
    label: 'Periodontal Alert',
    shortLabel: 'Perio',
    description: 'Cervical orange monitoring ring indicating periodontal inflammation.',
  },
}

export function getToothConditionMeta(cond: ToothCondition, locale: Locale = getLocale()) {
  const base = TOOTH_CONDITION_META[cond]
  if (locale !== 'en') return base
  const en = TOOTH_CONDITION_META_EN[cond]
  return { ...base, ...en }
}

export const CONDITION_ORDER: ToothCondition[] = [
  'HEALTHY',
  'MISSING',
  'FILLING',
  'CARIES',
  'ROOT_CANAL',
  'CROWN',
  'IMPLANT',
  'IMPACTED',
  'PERIO',
]

export const SCAN_MODALITY_OPTIONS: Array<{
  value: 'INTRAORAL_3D' | 'CBCT_3D' | 'PANORAMIC_MAPPED' | 'CLINICAL_CHART'
  label: string
}> = [
  { value: 'INTRAORAL_3D', label: '口内 3D 光学扫描' },
  { value: 'CBCT_3D', label: 'CBCT 锥形束三维重建' },
  { value: 'PANORAMIC_MAPPED', label: '全景片 3D 牙位映射' },
  { value: 'CLINICAL_CHART', label: '临床全口牙位建档' },
]

export function getScanModalityOptions(locale: Locale = getLocale()) {
  if (locale !== 'en') return SCAN_MODALITY_OPTIONS
  return [
    { value: 'INTRAORAL_3D' as const, label: 'Intraoral 3D Optical Scan' },
    { value: 'CBCT_3D' as const, label: 'CBCT 3D Volumetric Reconstruction' },
    { value: 'PANORAMIC_MAPPED' as const, label: 'Panoramic-to-3D Tooth Mapping' },
    { value: 'CLINICAL_CHART' as const, label: 'Clinical Full-Mouth Charting' },
  ]
}

export const UPPER_ARCH_FDI_ORDER = [
  '18', '17', '16', '15', '14', '13', '12', '11',
  '21', '22', '23', '24', '25', '26', '27', '28',
] as const

export const LOWER_ARCH_FDI_ORDER = [
  '48', '47', '46', '45', '44', '43', '42', '41',
  '31', '32', '33', '34', '35', '36', '37', '38',
] as const
