import { ChevronRight, Search } from 'lucide-react'
import { useI18n } from '../../../shared/i18n'
import {
  localizeDictionaryItem,
  localizeDictSystemLabel,
  localizeDictSystemSource,
} from '../../../shared/i18nData'
import { Pagination } from '../components/Pagination'
import { ServiceStateBanner } from '../components/StatusBadge'
import { cn } from '../lib/utils'
import {
  ensurePureEn,
  extractClinicalDetail,
  extractDictDomain,
  getDictSystemBadgeClass,
  getDictSystemLabel,
  getDisplayAliases,
} from './KnowledgeAssetsFormat'
import type { useKnowledgeAssetsPage } from './useKnowledgeAssetsPage'

export function GoldenDictionaryTab({ state }: { state: ReturnType<typeof useKnowledgeAssetsPage> }) {
  const { locale, isEn, bi } = useI18n()
  const {
    dictSystem, dictKeyword, dictPage, dictPageSize, dictFilteredTotal,
    dictTotalPages, dictSystemOptions, dictTotal, dictItems, loadingDict,
    dictError, setDictSystem, setDictKeyword, setDictPage, setDictPageSize,
    setSelectedDictItem, setDictReloadKey, activeTab
  } = state

  const localizedDictError = dictError && isEn ? { ...dictError, message: ensurePureEn(dictError.message) } : dictError

  return <>
      {activeTab === 'dictionaries' && (
        <section className="mac-card p-5 space-y-4 min-w-0">
          <div className="flex flex-col md:flex-row md:items-center gap-3 justify-between">
            <div className="relative flex-1 max-w-[520px]">
              <Search className="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 h-4 w-4 text-slate-500" />
              <input
                type="text"
                value={dictKeyword}
                onChange={(e) => {
                  setDictKeyword(e.target.value)
                  setDictPage(1)
                }}
                aria-label={bi('检索黄金医学词典', 'Search Golden Medical Dictionary')}
                placeholder={bi('检索术语、症状或别名…', 'Search terms, symptoms, or aliases…')}
                className="w-full rounded-xl border border-slate-300 bg-white pl-10 pr-4 py-2.5 text-[14px] text-slate-900"
              />
            </div>
            <span className="text-[13px] font-medium text-slate-600 tabular-nums">
              {isEn ? (
                <>
                  <strong>{dictTotal}</strong> active terms · <strong>{dictFilteredTotal}</strong> matched
                </>
              ) : (
                <>
                  全库激活 <strong>{dictTotal}</strong> 条 · 当前筛选匹配 <strong>{dictFilteredTotal}</strong> 条
                </>
              )}
            </span>
          </div>

          {/* 14 大词典体系筛选标签 */}
          <div className="flex flex-wrap gap-2" role="group" aria-label={bi('黄金医学词典分类筛选', 'Filter by Golden Dictionary System')}>
            <button
              type="button"
              onClick={() => {
                setDictSystem('ALL')
                setDictPage(1)
              }}
              className={cn(
                'inline-flex items-center gap-1.5 rounded-full px-3.5 py-1.5 text-[13px] font-semibold border transition-colors cursor-pointer',
                dictSystem === 'ALL'
                  ? 'bg-[#0D9488] text-white border-[#0D9488] shadow-sm'
                  : 'bg-white text-slate-700 border-slate-200 hover:border-slate-300 hover:bg-slate-50',
              )}
            >
              <span>{bi('全部词典', 'All Dictionaries')}</span>
              <span
                className={cn(
                  'rounded-full px-1.5 text-[11px] font-bold tabular-nums',
                  dictSystem === 'ALL' ? 'bg-white/20 text-white' : 'bg-slate-100 text-slate-600',
                )}
              >
                {dictTotal}
              </span>
            </button>

            {dictSystemOptions.map((opt) => {
              const active = dictSystem === opt.code
              const label = localizeDictSystemLabel(opt.code, opt.label || getDictSystemLabel(opt.code, 'zh'), locale)
              return (
                <button
                  key={opt.code}
                  type="button"
                  onClick={() => {
                    setDictSystem(opt.code)
                    setDictPage(1)
                  }}
                  className={cn(
                    'inline-flex items-center gap-1.5 rounded-full px-3.5 py-1.5 text-[13px] font-semibold border transition-colors cursor-pointer',
                    active
                      ? 'bg-[#0D9488] text-white border-[#0D9488] shadow-sm'
                      : 'bg-white text-slate-700 border-slate-200 hover:border-slate-300 hover:bg-slate-50',
                  )}
                >
                  <span>{isEn ? ensurePureEn(label) : label}</span>
                  <span
                    className={cn(
                      'rounded-full px-1.5 text-[11px] font-bold tabular-nums',
                      active ? 'bg-white/20 text-white' : 'bg-slate-100 text-slate-600',
                    )}
                  >
                    {opt.count}
                  </span>
                </button>
              )
            })}
          </div>

          {localizedDictError ? (
            <ServiceStateBanner
              error={localizedDictError}
              title={bi('黄金医学词典加载失败', 'Failed to Load Golden Medical Dictionary')}
              onRetry={() => setDictReloadKey((k) => k + 1)}
              retrying={loadingDict}
            />
          ) : (
            <>
              <div className="overflow-x-auto rounded-xl border border-slate-200">
                <table className="w-full text-left border-collapse">
                  <thead>
                    <tr className="bg-slate-50 border-b border-slate-200 text-[13px] font-semibold text-slate-700">
                      <th className="py-3 px-4 whitespace-nowrap">{bi('所属词典', 'Dictionary System')}</th>
                      <th className="py-3 px-4">{bi('标准中文名称', 'Standard Term')}</th>
                      <th className="py-3 px-4">{bi('临床口语别名', 'Clinical Aliases')}</th>
                      <th className="py-3 px-4">{bi('权威出处与临床说明', 'Authoritative Source & Clinical Notes')}</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-200 text-[14px]">
                    {loadingDict ? (
                      <tr>
                        <td colSpan={4} className="py-8 text-center text-slate-600">
                          {bi('正在检索黄金医学词典…', 'Searching golden medical dictionary…')}
                        </td>
                      </tr>
                    ) : dictItems.length === 0 ? (
                      <tr>
                        <td colSpan={4} className="py-8 text-center text-slate-600">
                          {bi('未找到匹配词条', 'No matching dictionary entries found')}
                        </td>
                      </tr>
                    ) : (
                      dictItems.map((row) => {
                        const localized = localizeDictionaryItem(row, locale)
                        const sysLabel = localizeDictSystemLabel(
                          row.code_system,
                          row.code_system_label || getDictSystemLabel(row, 'zh'),
                          locale,
                        )
                        const badgeClass = getDictSystemBadgeClass(row.code_system)
                        const displayName = isEn ? ensurePureEn(localized.name) : row.display_name_zh
                        const displayAliases = isEn
                          ? localized.aliases.map((a) => ensurePureEn(a)).filter(Boolean)
                          : getDisplayAliases(row.aliases || [], 'zh')
                        const domain = extractDictDomain(row, locale)
                        const detail = extractClinicalDetail(row, locale)
                        const rawAuthority =
                          localizeDictSystemSource(row.code_system, row.authority_source, locale) ||
                          bi('口腔临床标准词典', 'Standard Dental Dictionary')
                        const authority = isEn ? ensurePureEn(rawAuthority) : rawAuthority
                        return (
                          <tr
                            key={`${row.code_system}-${row.code_value}`}
                            onClick={() => setSelectedDictItem(row)}
                            className="dictionary-line cursor-pointer group"
                          >
                            <td className="py-3.5 px-4 whitespace-nowrap align-top">
                              <span
                                className={cn(
                                  'inline-flex items-center rounded-full border px-2.5 py-0.5 text-[12px] font-bold',
                                  badgeClass,
                                  'dictionary-badge',
                                )}
                              >
                                {isEn ? ensurePureEn(sysLabel) : sysLabel}
                              </span>
                            </td>
                            <td className="py-3.5 px-4 align-top min-w-[210px]">
                              <div className="dictionary-name font-semibold">
                                {displayName}
                              </div>
                              {domain && (
                                <div className="mt-0.5 text-[12px] text-slate-500">
                                  {bi('临床子域：', 'Subdomain: ')}
                                  {domain}
                                </div>
                              )}
                            </td>
                            <td className="py-3.5 px-4 align-top">
                              <div className="flex flex-wrap gap-1.5">
                                {displayAliases.length > 0 ? (
                                  <>
                                    {displayAliases.slice(0, 5).map((al) => (
                                      <span
                                        key={al}
                                        className="rounded-md bg-[#F0F9FF] border border-[#BAE6FD] px-2 py-0.5 text-[12px] text-[#0369A1]"
                                      >
                                        {al}
                                      </span>
                                    ))}
                                    {displayAliases.length > 5 && (
                                      <span className="text-[12px] text-slate-500 self-center">
                                        +{displayAliases.length - 5}
                                      </span>
                                    )}
                                  </>
                                ) : (
                                  <span className="text-[12px] text-slate-400">
                                    {bi('标准单一术语', 'Canonical single term')}
                                  </span>
                                )}
                              </div>
                            </td>
                            <td className="py-3.5 px-4 align-top max-w-[340px]">
                              <div className="flex items-start justify-between gap-2">
                                <div className="min-w-0">
                                  <div className="text-[12px] font-medium text-slate-700 truncate" title={authority}>
                                    {authority}
                                  </div>
                                  {detail && (
                                    <p className="mt-1 text-[12px] text-slate-600 line-clamp-2 leading-relaxed">
                                      {detail}
                                    </p>
                                  )}
                                </div>
                                <ChevronRight className="h-4 w-4 text-slate-400 group-hover:text-[#0D9488] shrink-0 mt-0.5" />
                              </div>
                            </td>
                          </tr>
                        )
                      })
                    )}
                  </tbody>
                </table>
              </div>

              <Pagination
                page={dictPage}
                pageSize={dictPageSize}
                total={dictFilteredTotal}
                totalPages={dictTotalPages}
                pageSizeOptions={[20, 50, 100]}
                onPageChange={setDictPage}
                onPageSizeChange={(s) => {
                  setDictPageSize(s)
                  setDictPage(1)
                }}
              />
            </>
          )}
        </section>
      )}
  </>
}
