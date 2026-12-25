import { clsx, type ClassValue } from 'clsx'
import { twMerge } from 'tailwind-merge'

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}

export function formatShortId(id: string | null | undefined, len = 8): string {
  if (!id) return '—'
  return id.length > len ? id.slice(0, len) : id
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleString('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  })
}

export function formatTimeAgo(iso: string | null | undefined): string {
  if (!iso) return '未知'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  const diffSec = Math.max(0, Math.floor((Date.now() - d.getTime()) / 1000))
  if (diffSec < 60) return `${diffSec} 秒前`
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)} 分钟前`
  if (diffSec < 86400) return `${Math.floor(diffSec / 3600)} 小时前`
  return `${Math.floor(diffSec / 86400)} 天前`
}


import { useEffect, useState } from 'react'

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


export {clinicalText,clinicalLabel} from '../../../shared/clinicalDict'
