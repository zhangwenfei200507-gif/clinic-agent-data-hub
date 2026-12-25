import { useEffect, useState } from 'react'
import { ChevronLeft, ChevronRight, ChevronsLeft, ChevronsRight } from 'lucide-react'
import { cn } from '../lib/utils'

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
      {/* 左侧：条数范围与总计 */}
      <div className="flex flex-wrap items-center gap-3 tabular-nums">
        <span>
          共 <strong className="text-slate-900">{total}</strong> 条
          {total > 0 && (
            <span className="text-slate-600 ml-1.5">
              （第 {startItem}–{endItem} 条）
            </span>
          )}
        </span>
        {onPageSizeChange && !compact && (
          <label className="inline-flex items-center gap-1.5 text-slate-600">
            <span>每页</span>
            <select
              value={pageSize}
              onChange={(e) => onPageSizeChange(Number(e.target.value))}
              aria-label="每页显示条数"
              className="rounded-lg border border-slate-300 bg-white px-2 py-1 text-[13px] font-medium text-slate-900 cursor-pointer"
            >
              {pageSizeOptions.map((opt) => (
                <option key={opt} value={opt}>
                  {opt} 条
                </option>
              ))}
            </select>
          </label>
        )}
      </div>

      {/* 右侧：翻页按钮 + 跳页 */}
      <div className="flex flex-wrap items-center gap-1.5">
        <button
          type="button"
          disabled={page <= 1}
          onClick={() => goTo(1)}
          aria-label="首页"
          title="首页"
          className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-slate-200 bg-white text-slate-700 hover:border-[#0D9488] hover:text-[#0F766E] disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
        >
          <ChevronsLeft className="h-4 w-4" />
        </button>
        <button
          type="button"
          disabled={page <= 1}
          onClick={() => goTo(page - 1)}
          aria-label="上一页"
          title="上一页"
          className="inline-flex h-8 items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 font-medium text-slate-700 hover:border-[#0D9488] hover:text-[#0F766E] disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer whitespace-nowrap"
        >
          <ChevronLeft className="h-4 w-4" />
          <span className="hidden sm:inline">上一页</span>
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
          aria-label="下一页"
          title="下一页"
          className="inline-flex h-8 items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 font-medium text-slate-700 hover:border-[#0D9488] hover:text-[#0F766E] disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer whitespace-nowrap"
        >
          <span className="hidden sm:inline">下一页</span>
          <ChevronRight className="h-4 w-4" />
        </button>
        <button
          type="button"
          disabled={page >= safeTotalPages}
          onClick={() => goTo(safeTotalPages)}
          aria-label="末页"
          title="末页"
          className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-slate-200 bg-white text-slate-700 hover:border-[#0D9488] hover:text-[#0F766E] disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
        >
          <ChevronsRight className="h-4 w-4" />
        </button>

        {!compact && safeTotalPages > 1 && (
          <form onSubmit={handleJumpSubmit} className="ml-1.5 inline-flex items-center gap-1.5 text-slate-600">
            <span>跳至</span>
            <input
              type="number"
              min={1}
              max={safeTotalPages}
              value={jumpInput}
              onChange={(e) => setJumpInput(e.target.value)}
              aria-label="跳转页码"
              className="h-8 w-14 rounded-lg border border-slate-300 bg-white px-2 text-center font-mono text-[13px] tabular-nums text-slate-900"
            />
            <span>/ {safeTotalPages} 页</span>
          </form>
        )}
      </div>
    </div>
  )
}
