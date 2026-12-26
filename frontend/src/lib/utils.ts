import { clsx, type ClassValue } from 'clsx'
import { twMerge } from 'tailwind-merge'
import { formatLocalizedDateTime, formatLocalizedTimeAgo, getLocale, type Locale } from '../../../shared/i18n'
import { useEffect, useState } from 'react'

// --- Merged from utils.ts ---
export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}

export function formatShortId(id: string | null | undefined, len = 8): string {
  if (!id) return '—'
  return id.length > len ? id.slice(0, len) : id
}

export function formatDateTime(iso: string | null | undefined, locale: Locale = getLocale()): string {
  return formatLocalizedDateTime(iso, locale)
}

export function formatTimeAgo(iso: string | null | undefined, locale: Locale = getLocale()): string {
  return formatLocalizedTimeAgo(iso, locale)
}



export type HubTheme = 'dark' | 'light'

const STORAGE_KEY = 'dental_hub_ui_theme_v1'
const listeners = new Set<(theme: HubTheme) => void>()

export function getInitialHubTheme(): HubTheme {
  if (typeof window === 'undefined') return 'dark'
  try {
    const saved = window.localStorage.getItem(STORAGE_KEY)
    if (saved === 'light' || saved === 'dark') return saved
  } catch {
    // 忽略受限存储环境
  }
  // 默认暗夜中控模式，呈现最具前沿科技感的第一眼视觉
  return 'dark'
}

export function applyHubTheme(theme: HubTheme): void {
  if (typeof document !== 'undefined') {
    const el = document.documentElement
    el.classList.add('theme-switching')
    el.setAttribute('data-theme', theme)
    requestAnimationFrame(() => requestAnimationFrame(() => el.classList.remove('theme-switching')))
  }
  try {
    window.localStorage.setItem(STORAGE_KEY, theme)
  } catch {
    // ignore
  }
  listeners.forEach((fn) => fn(theme))
}

export function useHubTheme(): [HubTheme, (next: HubTheme) => void] {
  const [theme, setTheme] = useState<HubTheme>(() => getInitialHubTheme())

  useEffect(() => {
    applyHubTheme(theme)
    const onChange = (next: HubTheme) => setTheme(next)
    listeners.add(onChange)
    return () => {
      listeners.delete(onChange)
    }
  }, [])

  const update = (next: HubTheme) => {
    setTheme(next)
    applyHubTheme(next)
  }

  return [theme, update]
}


export { clinicalText, clinicalLabel } from '../../../shared/i18nData'

// --- Merged from cleaningLabels.ts ---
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
