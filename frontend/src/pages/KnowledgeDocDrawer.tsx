import { ExternalLink,X } from 'lucide-react'
import { Drawer } from 'vaul'
import { cn } from '../lib/utils'
import { extractClinicalDetail,extractDictDomain,extractDictUrl,getDictSystemBadgeClass,getDictSystemLabel } from './KnowledgeAssetsFormat'
import type { useKnowledgeAssetsPage } from './useKnowledgeAssetsPage'

export function KnowledgeDocDrawer({state}: {state: ReturnType<typeof useKnowledgeAssetsPage>}) {
  const {
    selectedDictItem, setSelectedDictItem
  } = state
  return <>
      <Drawer.Root
        open={Boolean(selectedDictItem)}
        onOpenChange={(open) => {
          if (!open) setSelectedDictItem(null)
        }}
        direction="right"
      >
        <Drawer.Portal>
          <Drawer.Overlay className="fixed inset-0 z-50 bg-slate-900/30 backdrop-blur-[2px]" />
          <Drawer.Content className="fixed right-0 top-0 bottom-0 z-50 w-full max-w-[520px] bg-white shadow-2xl border-l border-slate-200 flex flex-col focus:outline-none">
            {selectedDictItem && (
              <>
                <div className="flex items-start justify-between border-b border-slate-200 px-6 py-4 gap-3">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <span
                        className={cn(
                          'inline-flex items-center rounded-full border px-2.5 py-0.5 text-[12px] font-bold',
                          getDictSystemBadgeClass(selectedDictItem.code_system),
                        )}
                      >
                        {getDictSystemLabel(selectedDictItem)}
                      </span>
                      {extractDictDomain(selectedDictItem) && (
                        <span className="text-[12px] font-medium text-slate-500">
                          {extractDictDomain(selectedDictItem)}
                        </span>
                      )}
                    </div>
                    <Drawer.Title className="mt-2 text-[17px] font-bold text-slate-900 leading-snug">
                      {selectedDictItem.display_name_zh}
                    </Drawer.Title>
                    <Drawer.Description className="text-[13px] text-slate-600 mt-0.5">
                      {selectedDictItem.authority_source || '权威口腔医学黄金词典'}
                    </Drawer.Description>
                  </div>
                  <button
                    type="button"
                    onClick={() => setSelectedDictItem(null)}
                    className="rounded-lg p-2 text-slate-500 hover:bg-slate-100 cursor-pointer shrink-0"
                    aria-label="关闭词条详情"
                  >
                    <X className="h-5 w-5" />
                  </button>
                </div>

                <div className="flex-1 overflow-y-auto px-6 py-5 space-y-5">
                  {extractClinicalDetail(selectedDictItem) && (
                    <div className="rounded-xl border border-teal-200/80 bg-teal-50/40 p-4 space-y-1.5">
                      <div className="text-[13px] font-bold text-[#0F766E]">临床定义、判读阈值与操作要点</div>
                      <p className="text-[14px] text-slate-800 leading-relaxed whitespace-pre-wrap">
                        {extractClinicalDetail(selectedDictItem)}
                      </p>
                    </div>
                  )}

                  <div className="space-y-2">
                    <div className="text-[13px] font-bold text-slate-800">临床口语与同义检索词</div>
                    <div className="flex flex-wrap gap-1.5">
                      {(selectedDictItem.aliases || []).length > 0 ? (
                        selectedDictItem.aliases.map((al) => (
                          <span
                            key={al}
                            className="rounded-md bg-[#F0F9FF] border border-[#BAE6FD] px-2.5 py-1 text-[13px] text-[#0369A1]"
                          >
                            {al}
                          </span>
                        ))
                      ) : (
                        <span className="text-[13px] text-slate-500">无额外别名</span>
                      )}
                    </div>
                  </div>

                  {extractDictUrl(selectedDictItem) && (
                    <div className="rounded-xl border border-slate-200 bg-slate-50 p-3.5 flex items-center justify-between gap-2">
                      <div className="min-w-0">
                        <div className="text-[12px] font-semibold text-slate-600">权威文献 / 官方标准链接</div>
                        <div className="mt-0.5 text-[12px] text-[#0369A1] truncate">
                          {extractDictUrl(selectedDictItem)}
                        </div>
                      </div>
                      <a
                        href={extractDictUrl(selectedDictItem)!}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center gap-1 rounded-lg bg-white border border-slate-200 px-3 py-1.5 text-[12px] font-semibold text-[#0F766E] hover:border-[#0D9488] shrink-0"
                      >
                        <span>打开来源</span>
                        <ExternalLink className="h-3.5 w-3.5" />
                      </a>
                    </div>
                  )}

                  {/* 弱化折叠的技术映射编码（保留底层可审计性，不干扰中文阅读） */}
                  <div className="rounded-xl border border-slate-200/80 bg-slate-50/70 p-3.5 text-[12px] text-slate-600 space-y-1">
                    <div className="font-semibold text-slate-700">底层标准映射信息（供系统与审计溯源）</div>
                    <div>词典体系：{getDictSystemLabel(selectedDictItem)}</div>
                    <div className="font-mono text-slate-500">
                      内部映射码：{selectedDictItem.code_value}
                    </div>
                  </div>
                </div>
              </>
            )}
          </Drawer.Content>
        </Drawer.Portal>
      </Drawer.Root>
  </>
}
