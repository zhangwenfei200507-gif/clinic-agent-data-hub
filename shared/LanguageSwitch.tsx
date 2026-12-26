import { Globe } from 'lucide-react'
import { toggleLocale, useLocale } from './i18n'

interface LanguageSwitchProps {
  variant?: 'hub' | 'hub-login' | 'clinic-header' | 'clinic-login' | 'staff-header'
  className?: string
}

/**
 * 纯净单语切换按钮：
 * - 中文模式下仅显示「中文」（无英文字符），点击切换至英文
 * - 英文模式下仅显示「EN」（无汉字），点击切换至中文
 */
export function LanguageSwitch({ variant = 'hub', className = '' }: LanguageSwitchProps) {
  const locale = useLocale()
  const isEn = locale === 'en'

  const label = isEn ? 'EN' : '中文'
  const ariaLabel = isEn ? 'Current language: English. Click to switch to Chinese.' : '当前语言：简体中文，点击切换为英文'
  const title = isEn ? 'Switch to Chinese' : '切换为英文'

  const baseClass =
    variant === 'clinic-header'
      ? 'inline-flex items-center gap-1.5 rounded-full border border-slate-200/90 bg-white/95 px-2.5 py-1 text-[12.5px] font-bold text-slate-700 hover:border-teal-400 hover:text-teal-800 transition-colors cursor-pointer shrink-0'
      : variant === 'clinic-login'
        ? 'inline-flex items-center gap-1.5 rounded-full border border-teal-200 bg-white/90 px-3 py-1.5 text-[12.5px] font-bold text-teal-900 shadow-sm hover:border-teal-400 hover:bg-teal-50 transition-colors cursor-pointer shrink-0'
        : variant === 'staff-header'
          ? 'button staff-logout inline-flex items-center gap-1.5 cursor-pointer shrink-0'
          : variant === 'hub-login'
            ? 'inline-flex items-center gap-1.5 rounded-full border border-[var(--hub-border)] bg-[var(--hub-surface-2)] px-3 py-1.5 text-[12px] font-semibold text-[var(--hub-text-2)] hover:border-teal-500/45 hover:text-[var(--hub-text-1)] transition-all cursor-pointer shrink-0'
            : 'inline-flex items-center gap-1.5 rounded-full border border-[var(--hub-border)] bg-[var(--hub-surface-2)] px-2.5 py-1.5 text-[12px] font-semibold text-[var(--hub-text-2)] hover:border-teal-500/45 hover:text-[var(--hub-text-1)] transition-all cursor-pointer shrink-0'

  return (
    <button
      type="button"
      onClick={toggleLocale}
      aria-label={ariaLabel}
      aria-pressed={isEn}
      title={title}
      data-testid="language-switch"
      className={`${baseClass} ${className}`.trim()}
    >
      <Globe className="h-3.5 w-3.5 shrink-0 opacity-80" aria-hidden="true" />
      <span>{label}</span>
    </button>
  )
}
