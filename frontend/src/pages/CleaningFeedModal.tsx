import { Search } from 'lucide-react'
import { useI18n } from '../../../shared/i18n'
import { FloatingModal } from '../components/FloatingModal'
import { Pagination } from '../components/Pagination'
import { ServiceStateBanner } from '../components/StatusBadge'
import { cn } from '../lib/utils'
import type { useWorkbenchPage } from './useWorkbenchPage'

export function CleaningFeedModal({ state }: { state: ReturnType<typeof useWorkbenchPage> }) {
  const { bi } = useI18n()
  const {
    renderFeedRow, feedModalOpen, feedStatusFilter, feedKeyword, feedPage,
    feedPageSize, feedModalItems, feedModalTotal, feedModalTotalPages, loadingFeedModal,
    feedModalError, setFeedModalOpen, setFeedStatusFilter, setFeedKeyword, setFeedPage,
    setFeedPageSize, setFeedModalReloadKey,
  } = state

  const statusTabs = [
    { key: 'ALL', label: bi('全部', 'All') },
    { key: 'VERIFIED', label: bi('自动核验入库', 'Verified') },
    { key: 'PATIENT_REPORTED', label: bi('患者自述归档', 'Patient Reported') },
    { key: 'CONFLICT_ISOLATED', label: bi('冲突自动隔离', 'Conflict Isolated') },
    { key: 'EVIDENCE_ISOLATED', label: bi('证据不足隔离', 'Evidence Isolated') },
    { key: 'DEDUPLICATED', label: bi('自动去重', 'Deduplicated') },
    { key: 'IGNORED', label: bi('自动过滤', 'Filtered') },
    { key: 'SUPERSEDED', label: bi('历史替代', 'Superseded') },
  ]

  return (
    <>
      <FloatingModal
        open={feedModalOpen}
        onClose={() => setFeedModalOpen(false)}
        title={bi(`全量 Agent 自动清洗记录（共 ${feedModalTotal} 条）`, `All Autonomous Cleaning Records (${feedModalTotal} Total)`)}
        subtitle={bi(
          '支持按 Agent 自动处理结果筛选、按牙位/患者UUID/原文关键词搜索与真实后端分页浏览',
          'Filter by autonomous outcome, search by tooth, patient UUID, or excerpt with server-side pagination',
        )}
        toolbar={
          <div className="flex flex-wrap items-center justify-between gap-2.5">
            <div className="relative flex-1 min-w-[200px]">
              <Search className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-slate-500" />
              <input
                type="text"
                value={feedKeyword}
                onChange={(e) => {
                  setFeedKeyword(e.target.value)
                  setFeedPage(1)
                }}
                placeholder={bi('搜索牙位、标准编码、原文摘要或患者 UUID…', 'Search tooth, standard code, excerpt, or patient UUID…')}
                className="w-full rounded-xl border border-slate-300 bg-white pl-9 pr-3 py-2 text-[14px] text-slate-900"
              />
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
              {statusTabs.map((st) => (
                <button
                  key={st.key}
                  type="button"
                  onClick={() => {
                    setFeedStatusFilter(st.key)
                    setFeedPage(1)
                  }}
                  className={cn(
                    'rounded-full px-3 py-1 text-[13px] font-medium border cursor-pointer',
                    feedStatusFilter === st.key
                      ? 'bg-[#0D9488] text-white border-[#0D9488]'
                      : 'bg-white text-slate-700 border-slate-200',
                  )}
                >
                  {st.label}
                </button>
              ))}
            </div>
          </div>
        }
        footer={
          <Pagination
            page={feedPage}
            pageSize={feedPageSize}
            total={feedModalTotal}
            totalPages={feedModalTotalPages}
            pageSizeOptions={[10, 15, 30, 50]}
            onPageChange={setFeedPage}
            onPageSizeChange={(s) => {
              setFeedPageSize(s)
              setFeedPage(1)
            }}
            className="border-0 bg-transparent p-0"
          />
        }
      >
        {feedModalError ? (
          <ServiceStateBanner
            error={feedModalError}
            onRetry={() => setFeedModalReloadKey((k) => k + 1)}
            retrying={loadingFeedModal}
          />
        ) : loadingFeedModal ? (
          <p className="py-10 text-center text-[14px] text-slate-600">
            {bi(`正在加载第 ${feedPage} 页清洗变更记录…`, `Loading page ${feedPage} of cleaning records…`)}
          </p>
        ) : feedModalItems.length === 0 ? (
          <p className="py-10 text-center text-[14px] text-slate-600">
            {bi('未匹配到符合条件的清洗记录', 'No matching cleaning records found')}
          </p>
        ) : (
          <div className="space-y-2.5">{feedModalItems.map((item) => renderFeedRow(item, true))}</div>
        )}
      </FloatingModal>
    </>
  )
}
