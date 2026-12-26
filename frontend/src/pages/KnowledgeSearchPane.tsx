import { AlertOctagon, CheckCircle2, Copy, ExternalLink, FileText, Fingerprint, History, Info, RotateCcw, Search, ShieldAlert, Sparkles, Upload } from 'lucide-react'
import Markdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { useI18n } from '../../../shared/i18n'
import { localizeClinicalText, localizeKnowledgeMeta, localizeToothName } from '../../../shared/i18nData'
import { Pagination } from '../components/Pagination'
import { GuardrailPill, ServiceStateBanner, StatusBadge } from '../components/StatusBadge'
import { cn } from '../lib/utils'
import { CATEGORY_META, ensurePureEn, getCategoryLabel, getSourceTypeLabel } from './KnowledgeAssetsFormat'
import type { useKnowledgeAssetsPage } from './useKnowledgeAssetsPage'

export function KnowledgeSearchPane({ state }: { state: ReturnType<typeof useKnowledgeAssetsPage> }) {
  const { locale, isEn, bi } = useI18n()
  const {
    todayIso, kbAbortRef, runSemanticSearch, handleRollbackVersion, copyCitation,
    queryText, categoryFilter, categoryOptions, totalActiveChunks, kbFilteredTotal,
    kbPage, kbPageSize, kbTotalPages, kbItems, selectedChunk,
    searchMode, semanticMeta, loadingKb, kbError, docVersions,
    loadingVersions, rollbackReason, rollingBackVer, setQueryText, setCategoryFilter,
    setKbPage, setKbPageSize, setSelectedChunk, setSearchMode, setSemanticMeta,
    setKbReloadKey, setRollbackReason, setIngestOpen, setIngestEffectiveDate, setIngestReviewer,
    session, activeTab
  } = state

  const selectedMeta = selectedChunk ? localizeKnowledgeMeta(selectedChunk, locale) : null
  const localizedKbError = kbError && isEn ? { ...kbError, message: ensurePureEn(kbError.message) } : kbError

  return <>
      {activeTab === 'search' && (
        <div className="space-y-4 min-w-0">
          <section className="mac-card p-4 space-y-3.5">
            <form
              onSubmit={(e) => {
                e.preventDefault()
                void runSemanticSearch(queryText)
              }}
              className="flex flex-col lg:flex-row lg:flex-wrap gap-2.5 min-w-0"
            >
              <div className="relative flex-1 min-w-[260px]">
                <Search className="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 h-4.5 w-4.5 text-slate-500" />
                <input
                  type="text"
                  value={queryText}
                  onChange={(e) => setQueryText(e.target.value)}
                  placeholder={bi(
                    '输入自然语言临床问题（如：即刻种植适应证、牙周炎能做牙齿矫正吗、阿替卡因最大局麻剂量）…',
                    'Ask a clinical question (e.g., immediate implant indications, orthodontics with periodontitis, articaine max dose)…',
                  )}
                  className="w-full rounded-xl border border-slate-300 bg-white pl-10 pr-4 py-2.5 text-[14px] text-slate-900 placeholder:text-slate-500"
                />
              </div>
              <div className="flex flex-wrap items-center gap-2 shrink-0">
                <button
                  type="submit"
                  disabled={loadingKb}
                  className="mac-spring-btn inline-flex items-center gap-1.5 rounded-xl bg-[#0D9488] px-4 py-2.5 text-[14px] font-semibold text-white hover:bg-[#0F766E] disabled:opacity-50 cursor-pointer"
                >
                  <Sparkles className="h-4 w-4" />
                  <span>{loadingKb ? bi('检索中…', 'Searching…') : bi('真语义检索', 'Semantic Search')}</span>
                </button>
                <button
                  type="button"
                  disabled={loadingKb}
                  onClick={() => {
                    const fake = bi(
                      '潘多拉星球量子磁悬浮生物芯片协议',
                      'Pandora Quantum Levitation Dental Biochip Protocol',
                    )
                    setQueryText(fake)
                    void runSemanticSearch(fake, 'ALL')
                  }}
                  className="mac-spring-btn inline-flex items-center gap-1.5 rounded-xl border border-[#FCA5A5] bg-[#FEF2F2] px-3.5 py-2.5 text-[14px] font-semibold text-[#DC2626] hover:bg-[#FEE2E2] cursor-pointer"
                >
                  <ShieldAlert className="h-4 w-4" />
                  <span>{bi('试测虚构词拒答', 'Test Refusal')}</span>
                </button>
                <button
                  type="button"
                  disabled={session.operatorRole !== 'ADMIN'}
                  title={
                    session.operatorRole !== 'ADMIN'
                      ? bi(
                          '仅管理员角色可在线发布或热替换知识文档',
                          'Only Admin role can publish or hot-swap knowledge documents',
                        )
                      : bi(
                          '在线发布新指南并支持未来定时生效',
                          'Publish new guidelines with immediate or scheduled activation',
                        )
                  }
                  onClick={() => {
                    setIngestReviewer(session.operatorId)
                    setIngestEffectiveDate(todayIso)
                    setIngestOpen(true)
                  }}
                  className="mac-spring-btn inline-flex items-center gap-1.5 rounded-xl border border-slate-300 bg-white px-3.5 py-2.5 text-[14px] font-semibold text-slate-800 hover:border-[#0D9488] hover:text-[#0F766E] disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer"
                >
                  <Upload className="h-4 w-4 text-[#0D9488]" />
                  <span>{bi('发布/更新文档', 'Publish / Update')}</span>
                </button>
                {searchMode === 'semantic' && (
                  <button
                    type="button"
                    onClick={() => {
                      setQueryText('')
                      setSearchMode('browse')
                      setKbPage(1)
                      setKbReloadKey((k) => k + 1)
                    }}
                    className="rounded-xl border border-slate-300 bg-white px-3.5 py-2.5 text-[14px] font-medium text-slate-700 hover:bg-slate-50 cursor-pointer"
                  >
                    {bi('重置全部', 'Reset All')}
                  </button>
                )}
              </div>
            </form>

            {/* 临床专科分类导航标签 */}
            <div
              className="flex flex-wrap items-center gap-2 pt-0.5"
              role="group"
              aria-label={bi('临床专科分类筛选', 'Filter by Clinical Specialty')}
            >
              {[
                { code: 'ALL', label: bi('全部分类', 'All Specialties'), count: totalActiveChunks },
                ...categoryOptions,
              ].map((cat) => {
                const active = categoryFilter === cat.code
                const meta = CATEGORY_META[cat.code] || CATEGORY_META.ALL
                const catLabel = getCategoryLabel(cat.code, cat.label, locale)
                return (
                  <button
                    key={cat.code}
                    type="button"
                    onClick={() => {
                      setCategoryFilter(cat.code)
                      if (cat.code === 'ALL') {
                        kbAbortRef.current?.abort()
                        setQueryText('')
                        setSearchMode('browse')
                        setSemanticMeta(null)
                        setKbPage(1)
                        setKbReloadKey((k) => k + 1)
                        return
                      }
                      if (searchMode === 'semantic' && queryText.trim()) {
                        void runSemanticSearch(queryText, cat.code)
                      } else {
                        setKbPage(1)
                      }
                    }}
                    className={cn(
                      'inline-flex items-center gap-2 rounded-full px-3.5 py-1.5 text-[13px] font-semibold border transition-all cursor-pointer',
                      active
                        ? meta.activeClass
                        : 'bg-white text-slate-700 border-slate-200 hover:border-slate-300 hover:bg-slate-50',
                    )}
                  >
                    <span
                      className={cn(
                        'h-2 w-2 rounded-full shrink-0',
                        active ? 'bg-white/90' : meta.dotClass,
                      )}
                    />
                    <span>{catLabel}</span>
                    {cat.count > 0 && (
                      <span
                        className={cn(
                          'rounded-full px-1.5 py-0.2 text-[11px] font-bold tabular-nums',
                          active ? 'bg-white/20 text-white' : 'bg-slate-100 text-slate-600',
                        )}
                      >
                        {cat.count}
                      </span>
                    )}
                  </button>
                )
              })}
            </div>
          </section>

          {localizedKbError && (
            <ServiceStateBanner
              error={localizedKbError}
              title={bi('知识检索服务异常', 'Knowledge Search Service Error')}
              onRetry={() =>
                searchMode === 'semantic' && queryText.trim()
                  ? void runSemanticSearch(queryText, categoryFilter)
                  : setKbReloadKey((k) => k + 1)
              }
              retrying={loadingKb}
            />
          )}

          {!loadingKb && !kbError && searchMode === 'semantic' && semanticMeta && (
            <div
              className={cn(
                'rounded-2xl border px-4 py-3 flex flex-wrap items-center justify-between gap-2 text-[14px]',
                semanticMeta.fallbackAction === 'STRICT_REFUSAL'
                  ? 'border-[#FCA5A5] bg-[#FEF2F2] text-[#991B1B]'
                  : 'border-[#BAE6FD] bg-[#F0F9FF] text-[#075985]',
              )}
            >
              <div className="flex items-center gap-2.5 min-w-0">
                {semanticMeta.fallbackAction === 'STRICT_REFUSAL' ? (
                  <AlertOctagon className="h-5 w-5 text-[#DC2626] shrink-0" />
                ) : (
                  <Info className="h-5 w-5 text-[#0369A1] shrink-0" />
                )}
                <span className="break-words">
                  {semanticMeta.fallbackAction === 'STRICT_REFUSAL' ? (
                    isEn ? (
                      <>
                        <strong>Insufficient clinical evidence — strict refusal triggered.</strong> No verified chunks matched "{ensurePureEn(semanticMeta.query)}".
                      </>
                    ) : (
                      <>
                        <strong>诊疗依据不足，已拒答。</strong> 未找到通过核验的“{semanticMeta.query}”相关切片。
                      </>
                    )
                  ) : (
                    <>
                      <strong>
                        {semanticMeta.flags.includes('EMBEDDING_DEGRADED_KEYWORD_ONLY')
                          ? bi('向量服务暂不可用，已按关键词检索', 'Embedding service unavailable — keyword fallback active')
                          : bi('语义与关键词混合检索', 'Hybrid Semantic & Keyword Search')}
                      </strong>
                      <span className="ml-2">
                        {isEn
                          ? `${semanticMeta.latencyMs} ms · Ranked by RRF & terminology weighting. Cosine relevance is scored separately.`
                          : `${semanticMeta.latencyMs} 毫秒 · 按检索排名与术语权重融合排序。文本相关度单独计算，可能与名次不同。`}
                      </span>
                    </>
                  )}
                </span>
              </div>
              <div className="flex flex-wrap items-center gap-1.5 min-w-0">
                {semanticMeta.flags.map((f) => (
                  <GuardrailPill key={f} flag={f} />
                ))}
              </div>
              {semanticMeta.terms?.anatomy?.map((site) => (
                <p key={site.code} className="w-full text-sm text-slate-800">
                  {isEn
                    ? `Tooth Dictionary · ${localizeToothName(site.code, site.label, 'en')} · FDI ${site.code} (Reference Only)`
                    : `牙位词典 · ${site.label} · FDI ${site.code}（仅供编号对照）`}
                </p>
              ))}
              {semanticMeta.terms?.matches.length > 0 && (
                <div className="flex w-full flex-wrap items-center gap-2 text-xs">
                  <span>{bi('命中词条', 'Matched Terms')}</span>
                  {semanticMeta.terms.matches.map((term) => (
                    <span key={term.system + term.code} className="rounded-lg bg-white/75 px-2 py-1 break-words">
                      {isEn ? localizeClinicalText(term.label, 'en') : term.label} · {term.system} / {term.code}
                    </span>
                  ))}
                </div>
              )}
              <details className="w-full text-xs">
                <summary className="cursor-pointer">{bi('检索链路', 'Retrieval Trace')}</summary>
                <p className="mt-2 break-all">
                  {isEn
                    ? `MCP · Dictionary Match ${semanticMeta.terms.engine === 'rust' ? 'Rust' : 'Python'} · Trace ID ${semanticMeta.traceId}`
                    : `MCP · 词典匹配 ${semanticMeta.terms.engine === 'rust' ? 'Rust' : 'Python'} · 追踪编号 ${semanticMeta.traceId}`}
                </p>
                {typeof semanticMeta.terms.vector_candidates === 'number' && (
                  <p className="mt-1">
                    {isEn
                      ? `Pre-fusion Candidates · Vector ${semanticMeta.terms.vector_candidates} · Keyword ${semanticMeta.terms.keyword_candidates}`
                      : `融合前候选 · 向量 ${semanticMeta.terms.vector_candidates} 条 · 关键词 ${semanticMeta.terms.keyword_candidates} 条`}
                  </p>
                )}
              </details>
            </div>
          )}

          {/* 主双栏 */}
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start min-w-0">
            <div className="lg:col-span-7 space-y-3 min-w-0">
              {kbError ? null : loadingKb ? (
                <div className="mac-card p-10 text-center text-[14px] text-slate-600">
                  {bi('正在执行检索与权威溯源查询…', 'Running retrieval and authoritative provenance lookup…')}
                </div>
              ) : kbItems.length === 0 ? (
                <div className="mac-card p-10 text-center space-y-2">
                  <ShieldAlert className="h-8 w-8 text-[#DC2626] mx-auto" />
                  <p className="text-[15px] font-semibold text-slate-900">
                    {bi('未召回任何权威知识切片', 'No Authoritative Knowledge Chunks Recalled')}
                  </p>
                  <p className="text-[14px] text-slate-600">
                    {bi(
                      '按照防幻觉红线，中台绝不向客服或医生智能体编造未经入库核验的医学结论。',
                      'Per anti-hallucination guardrails, the Data Hub never fabricates unverified clinical claims for concierge or physician agents.',
                    )}
                  </p>
                </div>
              ) : (
                kbItems.map((chunk, index) => {
                  const selected = selectedChunk?.chunk_id === chunk.chunk_id
                  const isFuture = Boolean(chunk.effective_date && chunk.effective_date > todayIso)
                  const catKey = chunk.clinical_category || 'ENDO_PROSTHO'
                  const catMeta = CATEGORY_META[catKey] || CATEGORY_META.ALL
                  const meta = localizeKnowledgeMeta(chunk, locale)
                  const catLabel = isEn
                    ? ensurePureEn(meta.categoryLabel || getCategoryLabel(catKey, catMeta.label, 'en'))
                    : chunk.clinical_category_label || catMeta.label
                  const sourceLabel = getSourceTypeLabel(chunk.doc_type, locale)
                  const titleText = isEn ? ensurePureEn(meta.title) : meta.title
                  const sectionText = isEn ? ensurePureEn(meta.section) : meta.section
                  const contentPreview = (isEn ? ensurePureEn(meta.content) : meta.content)
                    .replace(/[#*_~`>|]/g, '')
                    .replace(/\[([^\]]+)\]\([^)]+\)/g, '$1')
                    .replace(/\s+/g, ' ')
                  const publisherText = isEn
                    ? ensurePureEn(meta.publisher) || 'Authoritative Clinical Source'
                    : meta.publisher || '权威入库数据源'
                  return (
                    <button
                      key={chunk.chunk_id}
                      type="button"
                      onClick={() => setSelectedChunk(chunk)}
                      className={cn(
                        'w-full max-w-full overflow-hidden text-left mac-card p-4 transition-all cursor-pointer',
                        selected
                          ? 'border-[#0D9488] ring-2 ring-[#0D9488]/20 bg-white'
                          : 'hover:border-slate-300 bg-white/90',
                      )}
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-2">
                          <span
                            className={cn(
                              'inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[12px] font-bold',
                              catMeta.badgeClass,
                            )}
                          >
                            <span className={cn('h-1.5 w-1.5 rounded-full', catMeta.dotClass)} />
                            {catLabel}
                          </span>
                          <span className="rounded-md bg-slate-100 px-2 py-0.5 text-[12px] font-medium text-slate-600">
                            {sourceLabel}
                          </span>
                          <span className="text-[12px] text-slate-500">{chunk.doc_version}</span>
                        </div>
                        {typeof chunk.relevance_score === 'number' ? (
                          <span
                            className="inline-flex items-center gap-1 rounded-full bg-[#F0F9FF] border border-[#BAE6FD] px-2.5 py-0.5 text-[12px] font-semibold text-[#0369A1] tabular-nums"
                            title={bi(
                              '相关度仅衡量文本匹配程度，不能代表临床结论置信度',
                              'Relevance measures text similarity only and does not represent clinical confidence',
                            )}
                          >
                            {isEn
                              ? `${searchMode === 'semantic' ? `Rank #${index + 1} · ` : ''}Score ${chunk.relevance_score.toFixed(3)}`
                              : `${searchMode === 'semantic' ? `融合排名 ${index + 1} · ` : ''}相关度 ${chunk.relevance_score.toFixed(3)}`}
                          </span>
                        ) : isFuture ? (
                          <StatusBadge
                            tone="pending"
                            label={bi(`定时生效 ${chunk.effective_date}`, `Scheduled ${chunk.effective_date}`)}
                            compact
                          />
                        ) : (
                          <StatusBadge tone="verified" label={bi('现行生效', 'Active')} compact />
                        )}
                      </div>
                      <h3 className="mt-2.5 text-[15px] font-bold text-slate-900 leading-snug break-words">
                        {titleText}
                      </h3>
                      {sectionText && (
                        <p className="mt-1 text-[13px] font-semibold text-[#0F766E] break-words">
                          {sectionText}
                        </p>
                      )}
                      <p className="mt-2 text-[14px] text-slate-700 leading-relaxed line-clamp-3 break-words">
                        {contentPreview}
                      </p>
                      <div className="mt-2.5 flex flex-wrap items-center gap-x-4 gap-y-1 text-[12px] text-slate-600">
                        <span>
                          {bi('权威来源：', 'Source: ')}
                          {publisherText}
                        </span>
                        {chunk.effective_date && (
                          <span>
                            {bi('生效日期：', 'Effective: ')}
                            {chunk.effective_date}
                          </span>
                        )}
                      </div>
                    </button>
                  )
                })
              )}

              {!kbError && searchMode === 'browse' && kbFilteredTotal > 0 && (
                <Pagination
                  page={kbPage}
                  pageSize={kbPageSize}
                  total={kbFilteredTotal}
                  totalPages={kbTotalPages}
                  pageSizeOptions={[12, 20, 50]}
                  onPageChange={(nextPage) => {
                    setKbPage(nextPage)
                    window.scrollTo({ top: 0, behavior: 'smooth' })
                  }}
                  onPageSizeChange={(nextSize) => {
                    setKbPageSize(nextSize)
                    setKbPage(1)
                  }}
                />
              )}
            </div>

            {/* 右侧：权威溯源详情 + 版本生命周期与回滚 */}
            <aside className="lg:col-span-5 lg:sticky lg:top-[86px] min-w-0 max-w-full overflow-hidden">
              {selectedChunk && selectedMeta ? (
                <div className="mac-card p-5 space-y-4 min-w-0 overflow-hidden">
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      {(() => {
                        const cKey = selectedChunk.clinical_category || 'ENDO_PROSTHO'
                        const cMeta = CATEGORY_META[cKey] || CATEGORY_META.ALL
                        const badgeText = isEn
                          ? ensurePureEn(selectedMeta.categoryLabel || getCategoryLabel(cKey, cMeta.label, 'en'))
                          : selectedChunk.clinical_category_label || cMeta.label
                        return (
                          <span
                            className={cn(
                              'inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[12px] font-bold',
                              cMeta.badgeClass,
                            )}
                          >
                            <span className={cn('h-1.5 w-1.5 rounded-full', cMeta.dotClass)} />
                            {badgeText}
                          </span>
                        )
                      })()}
                      {selectedChunk.is_active === false ? (
                        <StatusBadge tone="conflict" label={bi('已废止版本', 'Retired Version')} compact />
                      ) : selectedChunk.effective_date && selectedChunk.effective_date > todayIso ? (
                        <StatusBadge tone="pending" label={bi('未来定时生效（未到期）', 'Scheduled (Pending)')} compact />
                      ) : (
                        <StatusBadge tone="verified" label={bi('现行生效版本', 'Active Version')} compact />
                      )}
                      <span className="font-mono text-[12px] font-semibold text-slate-600">
                        {selectedChunk.doc_version}
                      </span>
                    </div>
                    <h2 className="mt-2.5 text-[17px] font-bold text-slate-900 leading-snug break-words">
                      {isEn ? ensurePureEn(selectedMeta.title) : selectedMeta.title}
                    </h2>
                    {selectedMeta.section && (
                      <p className="mt-1 text-[14px] font-semibold text-[#0F766E] break-words">
                        {isEn ? ensurePureEn(selectedMeta.section) : selectedMeta.section}
                      </p>
                    )}
                  </div>

                  <dl className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 rounded-xl bg-slate-50 border border-slate-200/90 p-3.5 text-[13px]">
                    <div>
                      <dt className="text-slate-600">{bi('来源类型', 'Document Type')}</dt>
                      <dd className="mt-0.5 font-semibold text-slate-900">
                        {getSourceTypeLabel(selectedChunk.doc_type, locale, '权威医学文档', 'Authoritative Clinical Doc')}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-slate-600">{bi('生效日期', 'Effective Date')}</dt>
                      <dd className="mt-0.5 font-mono font-semibold text-slate-900">
                        {selectedChunk.effective_date || bi('现行有效', 'Currently Active')}
                      </dd>
                    </div>
                    <div className="sm:col-span-2">
                      <dt className="text-slate-600">{bi('发布机构 / 权威来源', 'Publisher / Source')}</dt>
                      <dd className="mt-0.5 font-medium text-slate-900 break-words">
                        {(isEn ? ensurePureEn(selectedMeta.publisher) : selectedMeta.publisher) || '—'}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-slate-600">{bi('审定与登记方', 'Reviewed / Registered By')}</dt>
                      <dd className="mt-0.5 font-medium text-slate-900">
                        {(isEn ? ensurePureEn(selectedMeta.reviewer) : selectedMeta.reviewer) ||
                          bi('中台入库登记', 'Hub Registry')}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-slate-600">{bi('溯源归档编号', 'Archive Document Code')}</dt>
                      <dd className="mt-0.5 font-mono text-[12px] font-semibold text-slate-700 break-all">
                        {selectedChunk.doc_code}
                      </dd>
                    </div>
                    <div className="sm:col-span-2">
                      <dt className="text-slate-600 flex items-center gap-1">
                        <Fingerprint className="h-3.5 w-3.5 text-[#0D9488]" />
                        <span>{bi('源文件完整性指纹（SHA-256）', 'Source File Integrity Hash (SHA-256)')}</span>
                      </dt>
                      <dd className="mt-0.5 font-mono text-[11px] text-slate-700 break-all">
                        {selectedChunk.file_sha256 || bi('已登记于 MANIFEST.sha256', 'Registered in MANIFEST.sha256')}
                      </dd>
                    </div>
                  </dl>

                  <div>
                    <div className="flex items-center justify-between gap-2 text-[13px] font-semibold text-slate-800 mb-2">
                      <span className="inline-flex items-center gap-1.5">
                        <FileText className="h-4 w-4 text-[#0D9488]" />
                        <span>{bi('入库权威中文全文', 'Verified Clinical Full Text')}</span>
                      </span>
                      {typeof selectedChunk.metadata?.source_url === 'string' &&
                        selectedChunk.metadata.source_url.startsWith('http') && (
                          <a
                            href={selectedChunk.metadata.source_url}
                            target="_blank"
                            rel="noreferrer"
                            className="inline-flex items-center gap-1 text-[12px] font-medium text-[#0369A1] hover:underline"
                          >
                            <span>{bi('原始权威出处', 'Original Source')}</span>
                            <ExternalLink className="h-3.5 w-3.5" />
                          </a>
                        )}
                    </div>
                    <div className="max-h-[280px] overflow-y-auto rounded-xl border border-slate-200 bg-white p-3.5 text-[14px] text-slate-900 leading-relaxed whitespace-pre-wrap break-words">
                      <div className="clinical-markdown">
                        <Markdown skipHtml remarkPlugins={[remarkGfm]} components={{ img: () => null }}>
                          {isEn ? ensurePureEn(selectedMeta.content) : selectedMeta.content}
                        </Markdown>
                      </div>
                    </div>
                  </div>

                  {/* 可验证引用短码 */}
                  <div className="rounded-xl border border-[#A7F3D0] bg-[#ECFDF5]/60 p-3.5 space-y-2">
                    <div className="flex items-center justify-between gap-2">
                      <span className="inline-flex items-center gap-1.5 text-[13px] font-semibold text-[#047857]">
                        <CheckCircle2 className="h-4 w-4" />
                        <span>{bi('可反查引用短码', 'Verifiable Citation Code')}</span>
                      </span>
                      <button
                        type="button"
                        onClick={() => copyCitation(isEn ? ensurePureEn(selectedMeta.citation) : selectedChunk.citation)}
                        className="inline-flex items-center gap-1 rounded-lg bg-white border border-[#A7F3D0] px-2.5 py-1 text-[12px] font-semibold text-[#047857] hover:bg-[#ECFDF5] cursor-pointer"
                      >
                        <Copy className="h-3.5 w-3.5" />
                        <span>{bi('复制引用', 'Copy Citation')}</span>
                      </button>
                    </div>
                    <code className="block font-mono text-[12px] text-slate-900 break-all bg-white/80 rounded-lg px-2.5 py-2 border border-[#A7F3D0]/70">
                      {isEn ? ensurePureEn(selectedMeta.citation) : selectedChunk.citation}
                    </code>
                  </div>

                  {/* 版本历史与显式回滚 */}
                  <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5 space-y-2.5">
                    <div className="flex items-center justify-between gap-2">
                      <span className="inline-flex items-center gap-1.5 text-[13px] font-bold text-slate-900">
                        <History className="h-4 w-4 text-[#0D9488]" />
                        <span>
                          {bi(`同文号版本生命周期（${docVersions.length}）`, `Version Lifecycle (${docVersions.length})`)}
                        </span>
                      </span>
                      {loadingVersions && <span className="text-[12px] text-slate-500">{bi('同步中…', 'Syncing…')}</span>}
                    </div>

                    {docVersions.length > 1 && session.operatorRole === 'ADMIN' && (
                      <input
                        type="text"
                        value={rollbackReason}
                        onChange={(e) => setRollbackReason(e.target.value)}
                        placeholder={bi('可选：填写版本回滚审计原因…', 'Optional: audit reason for version rollback…')}
                        className="w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-[12px] text-slate-900"
                      />
                    )}

                    <div className="space-y-1.5 max-h-[180px] overflow-y-auto">
                      {docVersions.map((ver) => (
                        <div
                          key={ver.doc_version}
                          className="flex items-center justify-between gap-2 rounded-lg border border-slate-200 bg-white px-3 py-2 text-[12px]"
                        >
                          <div className="min-w-0">
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span className="font-mono font-bold text-slate-900">{ver.doc_version}</span>
                              <StatusBadge
                                tone={
                                  ver.lifecycle_state === 'ACTIVE_NOW'
                                    ? 'verified'
                                    : ver.lifecycle_state === 'SCHEDULED_FUTURE'
                                      ? 'pending'
                                      : 'neutral'
                                }
                                label={
                                  ver.lifecycle_state === 'ACTIVE_NOW'
                                    ? bi('现行生效', 'Active')
                                    : ver.lifecycle_state === 'SCHEDULED_FUTURE'
                                      ? bi('定时生效', 'Scheduled')
                                      : bi('历史退役', 'Retired')
                                }
                                compact
                              />
                            </div>
                            <div className="mt-0.5 text-slate-600 tabular-nums">
                              {isEn
                                ? `Effective ${ver.effective_date || '—'} · ${ver.chunk_count} chunks (${ver.embedded_count} embedded)`
                                : `生效 ${ver.effective_date || '—'} · 切片 ${ver.chunk_count}（向量 ${ver.embedded_count}）`}
                            </div>
                          </div>

                          {session.operatorRole === 'ADMIN' && ver.lifecycle_state !== 'ACTIVE_NOW' && (
                            <button
                              type="button"
                              disabled={rollingBackVer === ver.doc_version}
                              onClick={() => void handleRollbackVersion(selectedChunk.doc_code, ver.doc_version)}
                              className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-slate-50 px-2.5 py-1 text-[12px] font-semibold text-slate-800 hover:border-[#0D9488] hover:text-[#0F766E] whitespace-nowrap shrink-0 cursor-pointer"
                            >
                              <RotateCcw className="h-3 w-3" />
                              <span>
                                {rollingBackVer === ver.doc_version ? bi('回滚中…', 'Rolling back…') : bi('回滚启用', 'Roll Back')}
                              </span>
                            </button>
                          )}
                        </div>
                      ))}
                    </div>
                  </div>
                </div>
              ) : (
                <div className="mac-card p-8 text-center text-[14px] text-slate-600">
                  {bi(
                    '点击左侧任意知识条目，查看完整中文临床内容、权威来源、版本生命周期与可验证引用短码。',
                    'Select any guideline on the left to inspect its clinical text, authoritative provenance, version lifecycle, and verifiable citation code.',
                  )}
                </div>
              )}
            </aside>
          </div>
        </div>
      )}
  </>
}
