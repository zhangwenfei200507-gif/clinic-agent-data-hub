import { useSyncExternalStore } from 'react'

export type Locale = 'zh' | 'en'

const STORAGE_KEY = 'dental_platform_lang_v1'
const listeners = new Set<() => void>()

function readInitialLocale(): Locale {
  if (typeof window === 'undefined') return 'zh'
  try {
    const params = new URLSearchParams(window.location.search)
    const fromUrl = params.get('lang')?.trim().toLowerCase()
    if (fromUrl === 'en' || fromUrl === 'zh') {
      try {
        window.localStorage.setItem(STORAGE_KEY, fromUrl)
      } catch {
        // ignore storage errors
      }
      return fromUrl
    }
    const saved = window.localStorage.getItem(STORAGE_KEY)?.trim().toLowerCase()
    if (saved === 'en' || saved === 'zh') return saved
  } catch {
    // ignore browser restriction
  }
  return 'zh'
}

let currentLocale: Locale = readInitialLocale()

function syncDocumentLang(locale: Locale) {
  if (typeof document !== 'undefined') {
    document.documentElement.lang = locale === 'en' ? 'en' : 'zh-CN'
    document.documentElement.setAttribute('data-locale', locale)
  }
}

syncDocumentLang(currentLocale)

if (typeof window !== 'undefined') {
  window.addEventListener('storage', (e) => {
    if (e.key === STORAGE_KEY && (e.newValue === 'en' || e.newValue === 'zh') && e.newValue !== currentLocale) {
      currentLocale = e.newValue
      syncDocumentLang(currentLocale)
      listeners.forEach((fn) => fn())
    }
  })
}

export function getLocale(): Locale {
  return currentLocale
}

export function setLocale(next: Locale): void {
  if (next !== 'zh' && next !== 'en') return
  if (next === currentLocale) {
    syncDocumentLang(next)
    return
  }
  currentLocale = next
  syncDocumentLang(next)
  try {
    window.localStorage.setItem(STORAGE_KEY, next)
    const url = new URL(window.location.href)
    if (url.searchParams.has('lang')) {
      url.searchParams.set('lang', next)
      window.history.replaceState(window.history.state, '', url.toString())
    }
  } catch {
    // ignore storage/history restrictions
  }
  listeners.forEach((fn) => fn())
}

export function toggleLocale(): void {
  setLocale(currentLocale === 'zh' ? 'en' : 'zh')
}

export function subscribeLocale(listener: () => void): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

export function useLocale(): Locale {
  return useSyncExternalStore(subscribeLocale, getLocale, () => 'zh')
}

export function useI18n() {
  const locale = useLocale()
  const isEn = locale === 'en'
  const bi = (zh: string, en: string) => (isEn ? en : zh)
  return { locale, isEn, setLocale, toggleLocale, bi }
}

export function bi(zh: string, en: string, locale: Locale = currentLocale): string {
  return locale === 'en' ? en : zh
}

export function formatLocalizedDateTime(iso: string | null | undefined, locale: Locale = currentLocale): string {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleString(locale === 'en' ? 'en-US' : 'zh-CN', {
    month: locale === 'en' ? 'short' : '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  })
}

export function formatLocalizedTimeAgo(iso: string | null | undefined, locale: Locale = currentLocale): string {
  if (!iso) return locale === 'en' ? 'Unknown' : '未知'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  const diffSec = Math.max(0, Math.floor((Date.now() - d.getTime()) / 1000))
  if (locale === 'en') {
    if (diffSec < 60) return `${diffSec}s ago`
    if (diffSec < 3600) return `${Math.floor(diffSec / 60)}m ago`
    if (diffSec < 86400) return `${Math.floor(diffSec / 3600)}h ago`
    return `${Math.floor(diffSec / 86400)}d ago`
  }
  if (diffSec < 60) return `${diffSec} 秒前`
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)} 分钟前`
  if (diffSec < 86400) return `${Math.floor(diffSec / 3600)} 小时前`
  return `${Math.floor(diffSec / 86400)} 天前`
}
