import { useState, type ReactNode } from 'react'
import { LogOut } from 'lucide-react'
import { useI18n, useLocale, getLocale, type Locale } from '../../../shared/i18n'
import { localizeClinicalText, localizePersonName } from '../../../shared/i18nData'
import { LanguageSwitch } from '../../../shared/LanguageSwitch'
import { api } from '../lib/api'

// --- Merged from StaffHeader.tsx ---
export function StaffHeader({ name, title, links = [] }: { name: string; title: string; links?: { href: string; title: string }[] }) {
  const { locale, bi } = useI18n()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const displayName = name ? localizePersonName(name, locale) : ''

  async function logout() {
    setError('')
    setBusy(true)
    try {
      await api('doctor/auth/logout', 'POST')
      location.replace('/staff/login')
    } catch (reason) {
      setError((reason as Error).message)
      setBusy(false)
    }
  }

  return <header className="staff-masthead">
    <div className="staff-brand">
      <span className="staff-brand-mark"><ToothMark size={28}/></span>
      <div><span>{bi('诊所服务平台', 'Dental Clinic Platform')}</span><h1>{title}</h1></div>
    </div>
    <div className="staff-account">
      {name && links.map(link => <a key={link.href} className="button staff-logout" href={link.href}>{link.title}</a>)}
      <LanguageSwitch variant="staff-header" />
      {name && <>
        <span className="staff-avatar" aria-hidden="true">{Array.from(displayName)[0]}</span>
        <span className="staff-name" title={displayName}>{displayName}</span>
        <button className="staff-logout" disabled={busy} onClick={() => void logout()}>
          <LogOut size={16} aria-hidden="true"/>{busy ? bi('正在退出', 'Signing out') : bi('退出', 'Sign out')}
        </button>
      </>}
    </div>
    {error && <p className="staff-header-error" role="alert">{localizeClinicalText(error, locale)}</p>}
  </header>
}

export function WorkEmpty({ icon, title, children }: {
  icon: ReactNode; title: string; children?: ReactNode
}) {
  return <div className="work-empty">
    <span className="work-empty-icon" aria-hidden="true">{icon}</span>
    <strong>{title}</strong>
    {children && <p>{children}</p>}
  </div>
}

const workClockZh = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit',
})

const workClockEn = new Intl.DateTimeFormat('en-US', {
  timeZone: 'Asia/Shanghai', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false,
})

export function WorkTime({ value }: { value: string }) {
  const locale = useLocale()
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return null
  return <time dateTime={date.toISOString()}>{(locale === 'en' ? workClockEn : workClockZh).format(date)}</time>
}


export function ToothMark({size=34}:{size?:number}){
 return <svg width={size} height={size} viewBox="0 0 48 48" fill="none" aria-hidden="true"><path d="M24 9C17 7 14 3 8 7C2 12 6 24 9 32C12 43 15 46 18 37C22 25 26 25 30 37C33 46 36 42 39 31C42 21 46 10 39 6C32 2 29 9 24 9Z" stroke="currentColor" strokeWidth="3.6" strokeLinejoin="round"/><path d="M17 40C20 27 28 24 41 22" stroke="#30bbac" strokeWidth="3.4" strokeLinecap="round"/></svg>
}

// --- Merged from ReadableText.tsx ---
export function ReadableText({ text, repeatedHeading }: { text: string; repeatedHeading?: string }) {
  const locale = useLocale()
  return <div className="readable-text">
    {readableBlocks(text, repeatedHeading, locale).map((line, index) => <p key={index}>{line}</p>)}
  </div>
}


export function readableBlocks(text: string, repeatedHeading?: string, locale: Locale = getLocale()): string[] {
  const redacted = locale === 'en' ? '(PII Redacted)' : '（隐私信息已隐藏）'
  const heading = repeatedHeading && locale === 'en' ? localizeClinicalText(repeatedHeading, 'en') : repeatedHeading
  const cleaned = text
    .replace(/\[(?:PHONE|ID_CARD|IDCARD|NAME|PER|ADDRESS|ADDR|EMAIL|BANK_CARD|BANKCARD)_\d+\]/gi, redacted)
    .replace(/\r\n?/g, '\n')
    .replace(/[,，；;][ \t]*(?=\*{1,2}(?:严禁|禁止|切勿|务必))/g, '。\n')
    .replace(/\*+/g, '')
    .replace(/^[ \t]*#{1,6}[ \t]+/gm, '')
    .replace(/^[ \t]*[-+•][ \t]+/gm, '')
    .replace(/(?<=[。！？])(?=[^\s”’」』])/gu, '\n')
    .split('\n')
    .map(line => line.trim())
    .filter(line => line && line !== repeatedHeading)

  if (locale !== 'en') return cleaned
  return cleaned
    .map(line => localizeClinicalText(line, 'en'))
    .filter(line => line && line !== heading)
}
