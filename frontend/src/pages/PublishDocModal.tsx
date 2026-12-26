import { CalendarClock, X } from 'lucide-react'
import { Drawer } from 'vaul'
import { useI18n } from '../../../shared/i18n'
import { cn } from '../lib/utils'
import type { useKnowledgeAssetsPage } from './useKnowledgeAssetsPage'

export function PublishDocModal({ state }: { state: ReturnType<typeof useKnowledgeAssetsPage> }) {
  const { isEn, bi } = useI18n()
  const {
    isFuturePreview, estimatedChunks, handleIngestDoc, ingestOpen, ingestDocCode,
    ingestDocType, ingestTitle, ingestVersion, ingestEffectiveDate, ingestPublisher,
    ingestReviewer, ingestContent, ingestingDoc, setIngestOpen, setIngestDocCode,
    setIngestDocType, setIngestTitle, setIngestVersion, setIngestEffectiveDate, setIngestPublisher,
    setIngestReviewer, setIngestContent
  } = state
  return <>
      <Drawer.Root open={ingestOpen} onOpenChange={setIngestOpen} direction="right">
        <Drawer.Portal>
          <Drawer.Overlay className="fixed inset-0 z-50 bg-slate-900/30 backdrop-blur-[2px]" />
          <Drawer.Content className="fixed right-0 top-0 bottom-0 z-50 w-full max-w-[540px] bg-white shadow-2xl border-l border-slate-200 flex flex-col focus:outline-none">
            <div className="flex items-center justify-between border-b border-slate-200 px-6 py-4">
              <div>
                <Drawer.Title className="text-[16px] font-bold text-slate-900">
                  {bi('在线发布 / 定时生效权威知识文档', 'Publish / Schedule Authoritative Knowledge Document')}
                </Drawer.Title>
                <Drawer.Description className="text-[13px] text-slate-600 mt-0.5">
                  {bi(
                    '立即生效版替换同文号现行版；未来日期定时生效版到期前保留当前现行版继续服务',
                    'Immediate releases replace the active version of the same code; future-dated schedules keep the current version active until effective.',
                  )}
                </Drawer.Description>
              </div>
              <button
                type="button"
                onClick={() => setIngestOpen(false)}
                className="rounded-lg p-2 text-slate-500 hover:bg-slate-100 cursor-pointer"
                aria-label={bi('关闭发布抽屉', 'Close publish drawer')}
              >
                <X className="h-5 w-5" />
              </button>
            </div>

            <form onSubmit={handleIngestDoc} className="flex-1 overflow-y-auto px-6 py-5 space-y-4">
              <div className="grid grid-cols-2 gap-3">
                <label className="block">
                  <span className="text-[13px] font-semibold text-slate-800">{bi('文档编号', 'Document Code')}</span>
                  <input
                    type="text"
                    required
                    placeholder={bi('如 SOP-IMPLANT-POSTOP', 'e.g., SOP-IMPLANT-POSTOP')}
                    value={ingestDocCode}
                    onChange={(e) => setIngestDocCode(e.target.value)}
                    className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-[14px] font-mono text-slate-900"
                  />
                </label>
                <label className="block">
                  <span className="text-[13px] font-semibold text-slate-800">{bi('版本号', 'Version')}</span>
                  <input
                    type="text"
                    required
                    placeholder={bi('如 v2.1', 'e.g., v2.1')}
                    value={ingestVersion}
                    onChange={(e) => setIngestVersion(e.target.value)}
                    className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-[14px] font-mono text-slate-900"
                  />
                </label>
              </div>

              <div className="grid grid-cols-2 gap-3">
                <label className="block">
                  <span className="text-[13px] font-semibold text-slate-800">{bi('文档类型', 'Document Type')}</span>
                  <select
                    value={ingestDocType}
                    onChange={(e) =>
                      setIngestDocType(
                        e.target.value as
                          | 'SOP'
                          | 'GUIDELINE'
                          | 'PRICE_POLICY'
                          | 'CONTRAINDICATION'
                          | 'FDA_DRUG_LABEL'
                          | 'FDA_DEVICE_RECALL',
                      )
                    }
                    className="mt-1 w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-[14px] text-slate-900"
                  >
                    <option value="GUIDELINE">{bi('临床权威指南', 'Clinical Guideline')}</option>
                    <option value="SOP">{bi('院内标准流程', 'Clinic Standard SOP')}</option>
                    <option value="CONTRAINDICATION">{bi('临床禁忌红线', 'Contraindication Guardrail')}</option>
                    <option value="PRICE_POLICY">{bi('价目与质保政策', 'Pricing & Warranty Policy')}</option>
                    <option value="FDA_DRUG_LABEL">{bi('处方药说明书', 'FDA Drug Label')}</option>
                  </select>
                </label>
                <label className="block">
                  <span className="text-[13px] font-semibold text-slate-800">{bi('生效日期', 'Effective Date')}</span>
                  <input
                    type="date"
                    required
                    value={ingestEffectiveDate}
                    onChange={(e) => setIngestEffectiveDate(e.target.value)}
                    className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-[14px] font-mono text-slate-900"
                  />
                </label>
              </div>

              <div className="grid grid-cols-2 gap-3">
                <label className="block">
                  <span className="text-[13px] font-semibold text-slate-800">{bi('维护登记人', 'Reviewed By')}</span>
                  <input
                    type="text"
                    required
                    value={ingestReviewer}
                    onChange={(e) => setIngestReviewer(e.target.value)}
                    className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-[14px] font-mono text-slate-900"
                  />
                </label>
                <label className="block">
                  <span className="text-[13px] font-semibold text-slate-800">{bi('发布机构 / 权威来源', 'Publisher / Source')}</span>
                  <input
                    type="text"
                    required
                    value={ingestPublisher}
                    onChange={(e) => setIngestPublisher(e.target.value)}
                    className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-[14px] text-slate-900"
                  />
                </label>
              </div>

              <label className="block">
                <span className="text-[13px] font-semibold text-slate-800">{bi('文档标题', 'Document Title')}</span>
                <input
                  type="text"
                  required
                  placeholder={bi(
                    '如 口腔种植术后24小时冰敷与复诊管理规范',
                    'e.g., Post-Implant 24-Hour Cold Compress & Follow-Up Protocol',
                  )}
                  value={ingestTitle}
                  onChange={(e) => setIngestTitle(e.target.value)}
                  className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-[14px] text-slate-900"
                />
              </label>

              <label className="block">
                <span className="text-[13px] font-semibold text-slate-800">
                  {bi(
                    '正文内容（支持 Markdown 二级标题自动切片，系统将自动归类到对应临床专科）',
                    'Document Body (Markdown H2 headings auto-chunk and auto-classify by clinical specialty)',
                  )}
                </span>
                <textarea
                  rows={7}
                  required
                  placeholder={bi(
                    '## 一、术后24小时注意事项\n种植术后24小时内严禁刷牙漱口，可间断冷敷面部术区……',
                    '## 1. First 24 Hours Post-Op\nAvoid brushing or rinsing for 24 hours after implant surgery; apply intermittent cold compress…',
                  )}
                  value={ingestContent}
                  onChange={(e) => setIngestContent(e.target.value)}
                  className="mt-1 w-full rounded-xl border border-slate-300 p-3 text-[14px] text-slate-900 leading-relaxed"
                />
              </label>

              <div
                className={cn(
                  'rounded-xl border p-3.5 text-[13px] flex items-start gap-2.5',
                  isFuturePreview
                    ? 'border-[#F59E0B] bg-[#FFFBEB] text-[#92400E]'
                    : 'border-[#BAE6FD] bg-[#F0F9FF] text-[#075985]',
                )}
              >
                <CalendarClock className="h-4.5 w-4.5 shrink-0 mt-0.5" />
                <div>
                  <div className="font-bold">
                    {isEn
                      ? `Publish Preview: ~${estimatedChunks} chunk(s) · ${isFuturePreview ? `Scheduled (${ingestEffectiveDate})` : 'Immediate Activation & Hot Swap'}`
                      : `发布预览：预计生成 ${estimatedChunks} 条切片 · ${isFuturePreview ? `定时生效（${ingestEffectiveDate}）` : '立即生效并热替换'}`}
                  </div>
                  <p className="mt-0.5 opacity-90">
                    {isFuturePreview
                      ? bi(
                          '到期日前检索将继续命中当前现行版，不会提前中断服务；到达生效日后自动启用新版。',
                          'Queries continue serving the active version until the effective date, then automatically switch to the new version.',
                        )
                      : bi(
                          '发布后将软下线同文号历史现行版，确保 0% 旧规召回，后续可随时在详情右侧回滚。',
                          'Publishing soft-retires the previous active version for 0% stale recall; you can roll back anytime in the detail panel.',
                        )}
                  </p>
                </div>
              </div>

              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setIngestOpen(false)}
                  className="rounded-xl border border-slate-300 px-4 py-2 text-[14px] font-semibold text-slate-700 hover:bg-slate-50 cursor-pointer"
                >
                  {bi('取消', 'Cancel')}
                </button>
                <button
                  type="submit"
                  disabled={ingestingDoc}
                  className="rounded-xl bg-[#0D9488] px-4 py-2 text-[14px] font-semibold text-white hover:bg-[#0F766E] disabled:opacity-50 cursor-pointer"
                >
                  {ingestingDoc
                    ? bi('切片与1024维嵌入中…', 'Chunking & 1024-dim Embedding…')
                    : isFuturePreview
                      ? bi('预约定时发布', 'Schedule Publication')
                      : bi('发布并立即生效', 'Publish Now')}
                </button>
              </div>
            </form>
          </Drawer.Content>
        </Drawer.Portal>
      </Drawer.Root>
  </>
}
