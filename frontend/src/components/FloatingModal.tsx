import { useEffect, useRef, type ReactNode } from 'react'
import { X } from 'lucide-react'
import { useI18n } from '../../../shared/i18n'
import { cn } from '../lib/utils'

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
