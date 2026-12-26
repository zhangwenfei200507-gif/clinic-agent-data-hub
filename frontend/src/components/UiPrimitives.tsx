import { useEffect, useRef, type ReactNode, useState } from 'react'
import { X, AlertOctagon, AlertTriangle, CheckCircle2, Clock, Info, Lock, RefreshCw, ShieldAlert, Sparkles, WifiOff, XCircle, ChevronLeft, ChevronRight, ChevronsLeft, ChevronsRight } from 'lucide-react'
import { useI18n, getLocale, type Locale } from '../../../shared/i18n'
import { cn, formatDateTime } from '../lib/utils'
import { localizeClinicalText, localizeGuardrailFlag } from '../../../shared/i18nData'
import type { RequestErrorInfo } from '../lib/api'

// --- Merged from FloatingModal.tsx ---
interface FloatingModalProps {
  open: boolean
  onClose: () => void
  title: string
  subtitle?: string
  toolbar?: ReactNode
  footer?: ReactNode
  maxWidthClass?: string
  children: ReactNode
}

const FOCUSABLE_SELECTOR =
  'a[href], button:not([disabled]), textarea:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])'

/**
 * macOS 磨砂居中浮动窗口：
 * 完整支持 Focus Trap（Tab/Shift+Tab 焦点循环不逃逸到背景）、Esc 关闭、
 * 背景滚动锁定与关闭后自动恢复原焦点。
 */
export function FloatingModal({
  open,
  onClose,
  title,
  subtitle,
  toolbar,
  footer,
  maxWidthClass = 'max-w-[920px]',
  children,
}: FloatingModalProps) {
  const { bi } = useI18n()
  const dialogRef = useRef<HTMLDivElement | null>(null)
  const previousFocusRef = useRef<HTMLElement | null>(null)

  useEffect(() => {
    if (!open) return

    previousFocusRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null
    const prevOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'

    // 焦点移入浮层首个可聚焦控件
    const frame = window.requestAnimationFrame(() => {
      const container = dialogRef.current
      if (!container) return
      const focusables = container.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)
      if (focusables.length > 0) {
        focusables[0].focus()
      } else {
        container.focus()
      }
    })

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault()
        e.stopPropagation()
        onClose()
        return
      }
      if (e.key === 'Tab') {
        const container = dialogRef.current
        if (!container) return
        const focusables = Array.from(container.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)).filter(
          (el) => el.offsetParent !== null,
        )
        if (focusables.length === 0) {
          e.preventDefault()
          container.focus()
          return
        }
        const first = focusables[0]
        const last = focusables[focusables.length - 1]
        const active = document.activeElement
        if (e.shiftKey) {
          if (active === first || !container.contains(active)) {
            e.preventDefault()
            last.focus()
          }
        } else if (active === last || !container.contains(active)) {
          e.preventDefault()
          first.focus()
        }
      }
    }

    window.addEventListener('keydown', onKeyDown, true)
    return () => {
      window.cancelAnimationFrame(frame)
      window.removeEventListener('keydown', onKeyDown, true)
      document.body.style.overflow = prevOverflow
      if (previousFocusRef.current && previousFocusRef.current.isConnected) {
        previousFocusRef.current.focus()
      }
    }
  }, [open, onClose])

  if (!open) return null

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/35 backdrop-blur-xs p-3 sm:p-6"
      role="dialog"
      aria-modal="true"
      aria-label={title}
      onClick={onClose}
    >
      <div
        ref={dialogRef}
        tabIndex={-1}
        onClick={(e) => e.stopPropagation()}
        className={cn(
          'mac-glass-floating w-full rounded-2xl bg-white flex flex-col max-h-[86vh] overflow-hidden focus:outline-none',
          maxWidthClass,
        )}
      >
        {/* 顶栏 */}
        <div className="flex items-center justify-between gap-3 border-b border-slate-200 px-5 py-4 bg-white/95 shrink-0">
          <div className="min-w-0">
            <h2 className="text-[17px] font-bold text-slate-900 truncate">{title}</h2>
            {subtitle && <p className="mt-0.5 text-[13px] text-slate-600 truncate">{subtitle}</p>}
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label={bi('关闭浮动窗口', 'Close dialog')}
            className="rounded-xl p-2 text-slate-500 hover:bg-slate-100 hover:text-slate-900 cursor-pointer shrink-0"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        {/* 可选搜索/筛选工具栏 */}
        {toolbar && <div className="border-b border-slate-200 bg-slate-50/80 px-5 py-3 shrink-0">{toolbar}</div>}

        {/* 独立滚动内容区（锁定横向溢出，防止卡片左侧或按钮被裁切） */}
        <div className="flex-1 overflow-y-auto overflow-x-hidden min-w-0 px-5 py-4 bg-white">{children}</div>

        {/* 固定底栏 */}
        {footer && <div className="border-t border-slate-200 bg-slate-50/90 px-5 py-3 shrink-0">{footer}</div>}
      </div>
    </div>
  )
}

// --- Merged from StatusBadge.tsx ---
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

// --- Merged from Pagination.tsx ---
interface PaginationProps {
  page: number
  pageSize: number
  total: number
  totalPages: number
  pageSizeOptions?: number[]
  onPageChange: (nextPage: number) => void
  onPageSizeChange?: (nextSize: number) => void
  className?: string
  compact?: boolean
}

function buildPageList(current: number, totalPages: number): (number | 'ellipsis')[] {
  if (totalPages <= 7) {
    return Array.from({ length: totalPages }, (_, i) => i + 1)
  }
  const pages: (number | 'ellipsis')[] = [1]
  const start = Math.max(2, current - 1)
  const end = Math.min(totalPages - 1, current + 1)

  if (start > 2) pages.push('ellipsis')
  for (let p = start; p <= end; p++) pages.push(p)
  if (end < totalPages - 1) pages.push('ellipsis')
  pages.push(totalPages)
  return pages
}

export function Pagination({
  page,
  pageSize,
  total,
  totalPages,
  pageSizeOptions = [10, 20, 50],
  onPageChange,
  onPageSizeChange,
  className,
  compact = false,
}: PaginationProps) {
  const { isEn, bi } = useI18n()
  const [jumpInput, setJumpInput] = useState(String(page))
  const safeTotalPages = Math.max(1, totalPages)

  useEffect(() => {
    setJumpInput(String(page))
  }, [page])

  const goTo = (target: number) => {
    const clamped = Math.min(safeTotalPages, Math.max(1, target))
    if (clamped !== page) onPageChange(clamped)
  }

  const handleJumpSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    const num = Number.parseInt(jumpInput, 10)
    if (!Number.isNaN(num)) goTo(num)
  }

  const pageList = buildPageList(page, safeTotalPages)
  const startItem = total === 0 ? 0 : (page - 1) * pageSize + 1
  const endItem = Math.min(total, page * pageSize)

  return (
    <div
      className={cn(
        'flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200/90 bg-slate-50/80 px-3.5 py-2.5 text-[13px] text-slate-700',
        className,
      )}
    >
      <div className="flex flex-wrap items-center gap-3 tabular-nums">
        {isEn ? (
          <span>
            <strong className="text-slate-900">{total}</strong> total
            {total > 0 && (
              <span className="text-slate-600 ml-1.5">
                ({startItem}–{endItem})
              </span>
            )}
          </span>
        ) : (
          <span>
            共 <strong className="text-slate-900">{total}</strong> 条
            {total > 0 && (
              <span className="text-slate-600 ml-1.5">
                （第 {startItem}–{endItem} 条）
              </span>
            )}
          </span>
        )}
        {onPageSizeChange && !compact && (
          <label className="inline-flex items-center gap-1.5 text-slate-600">
            <span>{bi('每页', 'Per page')}</span>
            <select
              value={pageSize}
              onChange={(e) => onPageSizeChange(Number(e.target.value))}
              aria-label={bi('每页显示条数', 'Items per page')}
              className="rounded-lg border border-slate-300 bg-white px-2 py-1 text-[13px] font-medium text-slate-900 cursor-pointer"
            >
              {pageSizeOptions.map((opt) => (
                <option key={opt} value={opt}>
                  {isEn ? `${opt}` : `${opt} 条`}
                </option>
              ))}
            </select>
          </label>
        )}
      </div>

      <div className="flex flex-wrap items-center gap-1.5">
        <button
          type="button"
          disabled={page <= 1}
          onClick={() => goTo(1)}
          aria-label={bi('首页', 'First Page')}
          title={bi('首页', 'First Page')}
          className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-slate-200 bg-white text-slate-700 hover:border-[#0D9488] hover:text-[#0F766E] disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
        >
          <ChevronsLeft className="h-4 w-4" />
        </button>
        <button
          type="button"
          disabled={page <= 1}
          onClick={() => goTo(page - 1)}
          aria-label={bi('上一页', 'Previous Page')}
          title={bi('上一页', 'Previous Page')}
          className="inline-flex h-8 items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 font-medium text-slate-700 hover:border-[#0D9488] hover:text-[#0F766E] disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer whitespace-nowrap"
        >
          <ChevronLeft className="h-4 w-4" />
          <span className="hidden sm:inline">{bi('上一页', 'Prev')}</span>
        </button>

        <div className="flex items-center gap-1">
          {pageList.map((item, idx) =>
            item === 'ellipsis' ? (
              <span key={`e-${idx}`} className="px-1.5 text-slate-500 select-none">
                …
              </span>
            ) : (
              <button
                key={item}
                type="button"
                onClick={() => goTo(item)}
                aria-current={item === page ? 'page' : undefined}
                className={cn(
                  'inline-flex h-8 min-w-8 items-center justify-center rounded-lg px-2 font-mono text-[13px] font-semibold tabular-nums transition-colors cursor-pointer',
                  item === page
                    ? 'bg-[#0D9488] text-white shadow-xs'
                    : 'border border-slate-200 bg-white text-slate-700 hover:border-[#0D9488] hover:text-[#0F766E]',
                )}
              >
                {item}
              </button>
            ),
          )}
        </div>

        <button
          type="button"
          disabled={page >= safeTotalPages}
          onClick={() => goTo(page + 1)}
          aria-label={bi('下一页', 'Next Page')}
          title={bi('下一页', 'Next Page')}
          className="inline-flex h-8 items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 font-medium text-slate-700 hover:border-[#0D9488] hover:text-[#0F766E] disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer whitespace-nowrap"
        >
          <span className="hidden sm:inline">{bi('下一页', 'Next')}</span>
          <ChevronRight className="h-4 w-4" />
        </button>
        <button
          type="button"
          disabled={page >= safeTotalPages}
          onClick={() => goTo(safeTotalPages)}
          aria-label={bi('末页', 'Last Page')}
          title={bi('末页', 'Last Page')}
          className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-slate-200 bg-white text-slate-700 hover:border-[#0D9488] hover:text-[#0F766E] disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
        >
          <ChevronsRight className="h-4 w-4" />
        </button>

        {!compact && safeTotalPages > 1 && (
          <form onSubmit={handleJumpSubmit} className="ml-1.5 inline-flex items-center gap-1.5 text-slate-600">
            <span>{bi('跳至', 'Page')}</span>
            <input
              type="number"
              min={1}
              max={safeTotalPages}
              value={jumpInput}
              onChange={(e) => setJumpInput(e.target.value)}
              aria-label={bi('跳转页码', 'Jump to page')}
              className="h-8 w-14 rounded-lg border border-slate-300 bg-white px-2 text-center font-mono text-[13px] tabular-nums text-slate-900"
            />
            <span>{isEn ? `/ ${safeTotalPages}` : `/ ${safeTotalPages} 页`}</span>
          </form>
        )}
      </div>
    </div>
  )
}
