import { ExternalLink, X } from 'lucide-react'
import { Drawer } from 'vaul'
import { useI18n } from '../../../shared/i18n'
import {
  localizeDictionaryItem,
  localizeDictSystemLabel,
  localizeDictSystemSource,
} from '../../../shared/i18nData'
import { cn } from '../lib/utils'
import {
  ensurePureEn,
  extractClinicalDetail,
  extractDictDomain,
  extractDictUrl,
  extractSchemaAttributes,
  getDictSystemBadgeClass,
  getDictSystemLabel,
} from './KnowledgeAssetsFormat'
import type { useKnowledgeAssetsPage } from './useKnowledgeAssetsPage'

export function KnowledgeDocDrawer({ state }: { state: ReturnType<typeof useKnowledgeAssetsPage> }) {
  const { locale, isEn, bi } = useI18n()
  const { selectedDictItem, setSelectedDictItem } = state

  const localized = selectedDictItem ? localizeDictionaryItem(selectedDictItem, locale) : null
  const sysLabel = selectedDictItem
    ? localizeDictSystemLabel(
        selectedDictItem.code_system,
        selectedDictItem.code_system_label || getDictSystemLabel(selectedDictItem, 'zh'),
        locale,
      )
    : ''
  const domain = selectedDictItem ? extractDictDomain(selectedDictItem, locale) : ''
  const detail = selectedDictItem ? extractClinicalDetail(selectedDictItem, locale) : ''
  const schemaAttributes = selectedDictItem ? extractSchemaAttributes(selectedDictItem, locale) : []
  const dictUrl = selectedDictItem ? extractDictUrl(selectedDictItem) : null
  const displayAliases = selectedDictItem
    ? isEn
      ? (localized?.aliases || []).map((a) => ensurePureEn(a)).filter(Boolean)
      : selectedDictItem.aliases || []
    : []
  const authorityText = selectedDictItem
    ? isEn
      ? ensurePureEn(
          localizeDictSystemSource(selectedDictItem.code_system, selectedDictItem.authority_source, 'en') ||
            'Authoritative Dental Golden Dictionary',
        )
      : selectedDictItem.authority_source || '权威口腔医学黄金词典'
    : ''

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
            {selectedDictItem && localized && (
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
                        {isEn ? ensurePureEn(sysLabel) : sysLabel}
                      </span>
                      {domain && (
                        <span className="text-[12px] font-medium text-slate-500">
                          {domain}
                        </span>
                      )}
                    </div>
                    <Drawer.Title className="mt-2 text-[17px] font-bold text-slate-900 leading-snug">
                      {isEn ? ensurePureEn(localized.name) : selectedDictItem.display_name_zh}
                    </Drawer.Title>
                    <Drawer.Description className="text-[13px] text-slate-600 mt-0.5">
                      {authorityText}
                    </Drawer.Description>
                  </div>
                  <button
                    type="button"
                    onClick={() => setSelectedDictItem(null)}
                    className="rounded-lg p-2 text-slate-500 hover:bg-slate-100 cursor-pointer shrink-0"
                    aria-label={bi('关闭词条详情', 'Close term details')}
                  >
                    <X className="h-5 w-5" />
                  </button>
                </div>

                <div className="flex-1 overflow-y-auto px-6 py-5 space-y-5">
                  {detail && (
                    <div className="rounded-xl border border-teal-200/80 bg-teal-50/40 p-4 space-y-1.5">
                      <div className="text-[13px] font-bold text-[#0F766E]">
                        {bi('临床定义、判读阈值与操作要点', 'Clinical Definition, Thresholds & Guidance')}
                      </div>
                      <p className="text-[14px] text-slate-800 leading-relaxed whitespace-pre-wrap">
                        {detail}
                      </p>
                    </div>
                  )}

                  <div className="space-y-2">
                    <div className="text-[13px] font-bold text-slate-800">
                      {bi('临床口语与同义检索词', 'Clinical Synonyms & Search Aliases')}
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      {displayAliases.length > 0 ? (
                        displayAliases.map((al) => (
                          <span
                            key={al}
                            className="rounded-md bg-[#F0F9FF] border border-[#BAE6FD] px-2.5 py-1 text-[13px] text-[#0369A1]"
                          >
                            {al}
                          </span>
                        ))
                      ) : (
                        <span className="text-[13px] text-slate-500">{bi('无额外别名', 'No additional aliases')}</span>
                      )}
                    </div>
                  </div>

                  {schemaAttributes.length > 0 && (
                    <div className="space-y-2">
                      <div className="text-[13px] font-bold text-slate-800">
                        {bi('结构化临床属性', 'Structured Clinical Attributes')}
                      </div>
                      <dl className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 rounded-xl border border-slate-200/80 bg-slate-50/70 p-3.5 text-[12px]">
                        {schemaAttributes.map((attr) => (
                          <div key={attr.key} className="min-w-0">
                            <dt className="text-slate-500 font-medium">{attr.label}</dt>
                            <dd className="mt-0.5 text-slate-800 font-semibold break-words">{attr.value}</dd>
                          </div>
                        ))}
                      </dl>
                    </div>
                  )}

                  {dictUrl && (
                    <div className="rounded-xl border border-slate-200 bg-slate-50 p-3.5 flex items-center justify-between gap-2">
                      <div className="min-w-0">
                        <div className="text-[12px] font-semibold text-slate-600">
                          {bi('权威文献 / 官方标准链接', 'Authoritative Reference / Official Standard')}
                        </div>
                        <div className="mt-0.5 text-[12px] text-[#0369A1] truncate">
                          {dictUrl}
                        </div>
                      </div>
                      <a
                        href={dictUrl}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center gap-1 rounded-lg bg-white border border-slate-200 px-3 py-1.5 text-[12px] font-semibold text-[#0F766E] hover:border-[#0D9488] shrink-0"
                      >
                        <span>{bi('打开来源', 'Open Source')}</span>
                        <ExternalLink className="h-3.5 w-3.5" />
                      </a>
                    </div>
                  )}

                  {/* 弱化折叠的技术映射编码（保留底层可审计性） */}
                  <div className="rounded-xl border border-slate-200/80 bg-slate-50/70 p-3.5 text-[12px] text-slate-600 space-y-1">
                    <div className="font-semibold text-slate-700">
                      {bi('底层标准映射信息（供系统与审计溯源）', 'Underlying Standard Mapping (System & Audit Provenance)')}
                    </div>
                    <div>
                      {bi('词典体系：', 'Dictionary System: ')}
                      {isEn ? ensurePureEn(sysLabel) : sysLabel}
                    </div>
                    <div className="font-mono text-slate-500">
                      {bi('内部映射码：', 'Canonical Code: ')}
                      {selectedDictItem.code_value}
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
