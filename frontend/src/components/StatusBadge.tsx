import { AlertOctagon, AlertTriangle, CheckCircle2, Clock, Info, Lock, RefreshCw, ShieldAlert, Sparkles, WifiOff, XCircle } from 'lucide-react'
import { getLocale, useI18n, type Locale } from '../../../shared/i18n'
import { localizeClinicalText, localizeGuardrailFlag } from '../../../shared/i18nData'
import type { RequestErrorInfo } from '../lib/api'
import { cn, formatDateTime } from '../lib/utils'

export type SemanticTone = 'verified' | 'pending' | 'proposal' | 'conflict' | 'info' | 'neutral'

interface StatusBadgeProps {
  tone: SemanticTone
  label: string
  className?: string
  compact?: boolean
}

const TONE_MAP: Record<SemanticTone, { wrap: string; Icon: typeof CheckCircle2 }> = {
  verified: {
    wrap: 'bg-[#ECFDF5] text-[#047857] border border-[#A7F3D0]',
    Icon: CheckCircle2,
  },
  pending: {
    wrap: 'bg-[#FFFBEB] text-[#B45309] border border-[#F59E0B]',
    Icon: Clock,
  },
  proposal: {
    wrap: 'bg-[#FFFBEB] text-[#B45309] border border-dashed border-[#D97706]',
    Icon: Sparkles,
  },
  conflict: {
    wrap: 'bg-[#FEF2F2] text-[#DC2626] border border-[#FCA5A5]',
    Icon: AlertOctagon,
  },
  info: {
    wrap: 'bg-[#F0F9FF] text-[#0369A1] border border-[#BAE6FD]',
    Icon: Info,
  },
  neutral: {
    wrap: 'bg-[#F1F5F9] text-[#334155] border border-[#CBD5E1]',
    Icon: AlertTriangle,
  },
}

export function StatusBadge({ tone, label, className, compact = false }: StatusBadgeProps) {
  const { wrap, Icon } = TONE_MAP[tone]
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1.5 rounded-full font-semibold whitespace-nowrap',
        compact ? 'px-2.5 py-0.5 text-[12px] leading-5' : 'px-3 py-1 text-[13px] leading-5',
        wrap,
        className,
      )}
    >
      <Icon className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
      <span>{label}</span>
    </span>
  )
}

export function getVerificationBadgeProps(status: string, locale: Locale = getLocale()): { tone: SemanticTone; label: string } {
  const isEn = locale === 'en'
  switch (status) {
    case 'VERIFIED':
      return { tone: 'verified', label: isEn ? 'Verified & Archived' : '自动核验入库' }
    case 'CONFLICT_PENDING':
    case 'CONFLICT_ISOLATED':
      return { tone: 'conflict', label: isEn ? 'Conflict Isolated' : '冲突自动隔离' }
    case 'PENDING_REVIEW':
    case 'EXTRACTED':
    case 'EVIDENCE_ISOLATED':
      return { tone: 'proposal', label: isEn ? 'Evidence Isolated' : '证据不足隔离' }
    case 'PATIENT_REPORTED':
      return { tone: 'info', label: isEn ? 'Patient Reported' : '患者自述归档' }
    case 'IGNORED':
      return { tone: 'neutral', label: isEn ? 'Auto-Filtered' : '自动过滤' }
    case 'DEDUPLICATED':
      return { tone: 'neutral', label: isEn ? 'Deduplicated' : '自动去重' }
    case 'RETRYING':
      return { tone: 'pending', label: isEn ? 'Retrying' : '等待自动重试' }
    case 'SUPERSEDED':
      return { tone: 'neutral', label: isEn ? 'Superseded' : '历史自动替代' }
    case 'APPROVED':
      return { tone: 'verified', label: isEn ? 'Approved' : '已确认' }
    case 'REJECTED':
      return { tone: 'conflict', label: isEn ? 'Rejected' : '已驳回' }
    case 'PENDING_APPROVAL':
      return { tone: 'pending', label: isEn ? 'Pending Confirmation' : '诊所预约待确认' }
    default:
      return { tone: 'info', label: status }
  }
}

export function GuardrailPill({ flag }: { flag: string }) {
  const { locale } = useI18n()
  const isHard =
    flag.includes('BLOCK') ||
    flag.includes('CONFLICT') ||
    flag.includes('CONTRAINDICATION') ||
    flag.includes('STRICT_REFUSAL') ||
    flag.includes('DENIED')
  const Icon = isHard ? ShieldAlert : XCircle
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-[12px] font-medium border',
        isHard
          ? 'bg-[#FEF2F2] text-[#DC2626] border-[#FCA5A5]'
          : 'bg-[#FFFBEB] text-[#B45309] border-[#FCD34D]',
      )}
    >
      <Icon className="h-3 w-3 shrink-0" aria-hidden="true" />
      <span className="font-mono">{localizeGuardrailFlag(flag, locale)}</span>
    </span>
  )
}

interface ServiceStateBannerProps {
  error: RequestErrorInfo
  title?: string
  staleTimestamp?: string | null
  onRetry?: () => void
  retrying?: boolean
  compact?: boolean
}

export function ServiceStateBanner({
  error,
  title,
  staleTimestamp,
  onRetry,
  retrying = false,
  compact = false,
}: ServiceStateBannerProps) {
  const { locale, bi } = useI18n()
  const isForbidden = error.phase === 'forbidden'
  const isRateLimited = error.phase === 'rate_limited'
  const isStale = Boolean(staleTimestamp) && !isForbidden

  const wrapClass = isForbidden
    ? 'border-[#BAE6FD] bg-[#F0F9FF] text-[#075985]'
    : isRateLimited || isStale
      ? 'border-[#F59E0B] bg-[#FFFBEB] text-[#92400E]'
      : 'border-[#FCA5A5] bg-[#FEF2F2] text-[#991B1B]'

  const Icon = isForbidden ? Lock : isRateLimited ? Clock : error.httpStatus === 0 ? WifiOff : AlertOctagon

  const heading =
    title ||
    (isForbidden
      ? bi('RBAC 权限受限 (HTTP 403)', 'RBAC Access Restricted (HTTP 403)')
      : isRateLimited
        ? bi(
            `触发接口配额限流 (HTTP 429)${error.retryAfter ? ` · 建议 ${error.retryAfter} 秒后重试` : ''}`,
            `Rate Limit Exceeded (HTTP 429)${error.retryAfter ? ` · Retry after ${error.retryAfter}s` : ''}`,
          )
        : isStale
          ? bi(
              `最新刷新失败（保留上次快照 · ${formatDateTime(staleTimestamp, locale)}）`,
              `Refresh failed (showing snapshot from ${formatDateTime(staleTimestamp, locale)})`,
            )
          : bi(
              `服务请求异常${error.httpStatus ? ` (HTTP ${error.httpStatus})` : ''}`,
              `Service Request Error${error.httpStatus ? ` (HTTP ${error.httpStatus})` : ''}`,
            ))

  return (
    <div
      role="alert"
      className={`rounded-2xl border ${wrapClass} ${compact ? 'px-4 py-3' : 'p-4 sm:p-5'} flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3`}
    >
      <div className="flex items-start gap-3 min-w-0">
        <Icon className="h-5 w-5 shrink-0 mt-0.5" aria-hidden="true" />
        <div className="min-w-0">
          <div className="text-[14px] font-bold leading-snug">{heading}</div>
          <p className="mt-1 text-[13px] opacity-90 leading-relaxed break-words">{localizeClinicalText(error.message, locale)}</p>
        </div>
      </div>

      {onRetry && !isForbidden && (
        <button
          type="button"
          disabled={retrying}
          onClick={onRetry}
          className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-current/25 bg-white/90 px-3.5 py-2 text-[13px] font-semibold text-slate-900 hover:bg-white disabled:opacity-50 whitespace-nowrap shrink-0 cursor-pointer"
        >
          <RefreshCw className={`h-4 w-4 ${retrying ? 'animate-spin' : ''}`} />
          <span>{retrying ? bi('重试中…', 'Retrying…') : bi('立即重试', 'Retry Now')}</span>
        </button>
      )}
    </div>
  )
}
