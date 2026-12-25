import { AlertOctagon,CheckCircle2,Copy,ExternalLink,FileText,Fingerprint,History,Info,RotateCcw,Search,ShieldAlert,Sparkles,Upload } from 'lucide-react'
import Markdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { Pagination } from '../components/Pagination'
import { GuardrailPill,ServiceStateBanner,StatusBadge } from '../components/StatusBadge'
import { cn } from '../lib/utils'
import { CATEGORY_META,SOURCE_TYPE_ZH } from './KnowledgeAssetsFormat'
import type { useKnowledgeAssetsPage } from './useKnowledgeAssetsPage'

export function KnowledgeSearchPane({state}: {state: ReturnType<typeof useKnowledgeAssetsPage>}) {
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
                  placeholder="输入自然语言临床问题（如：即刻种植适应证、牙周炎能做牙齿矫正吗、阿替卡因最大局麻剂量）…"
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
                  <span>{loadingKb ? '检索中…' : '真语义检索'}</span>
                </button>
                <button
                  type="button"
                  disabled={loadingKb}
                  onClick={() => {
                    const fake = '潘多拉星球量子磁悬浮生物芯片协议'
                    setQueryText(fake)
                    void runSemanticSearch(fake, 'ALL')
                  }}
                  className="mac-spring-btn inline-flex items-center gap-1.5 rounded-xl border border-[#FCA5A5] bg-[#FEF2F2] px-3.5 py-2.5 text-[14px] font-semibold text-[#DC2626] hover:bg-[#FEE2E2] cursor-pointer"
                >
                  <ShieldAlert className="h-4 w-4" />
                  <span>试测虚构词拒答</span>
                </button>
                <button
                  type="button"
                  disabled={session.operatorRole !== 'ADMIN'}
                  title={session.operatorRole !== 'ADMIN' ? '仅管理员角色可在线发布或热替换知识文档' : '在线发布新指南并支持未来定时生效'}
                  onClick={() => {
                    setIngestReviewer(session.operatorId)
                    setIngestEffectiveDate(todayIso)
                    setIngestOpen(true)
                  }}
                  className="mac-spring-btn inline-flex items-center gap-1.5 rounded-xl border border-slate-300 bg-white px-3.5 py-2.5 text-[14px] font-semibold text-slate-800 hover:border-[#0D9488] hover:text-[#0F766E] disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer"
                >
                  <Upload className="h-4 w-4 text-[#0D9488]" />
                  <span>发布/更新文档</span>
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
                    重置全部
                  </button>
                )}
              </div>
            </form>

            {/* 清晰醒目的临床专科分类导航标签（口腔种植 / 牙齿矫正 / 麻醉与用药 / 牙周与外科 / 根管与修复 / 儿童与急症 / 禁忌红线 / 器械安全 / 价目与质保） */}
            <div className="flex flex-wrap items-center gap-2 pt-0.5" role="group" aria-label="临床专科分类筛选">
              {[
                { code: 'ALL', label: '全部分类', count: totalActiveChunks },
                ...categoryOptions,
              ].map((cat) => {
                const active = categoryFilter === cat.code
                const meta = CATEGORY_META[cat.code] || CATEGORY_META.ALL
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
                        setKbReloadKey(k=>k+1)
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
                    <span>{cat.label}</span>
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

          {kbError && (
            <ServiceStateBanner
              error={kbError}
              title="知识检索服务异常"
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
                    <>
                      <strong>诊疗依据不足，已拒答。</strong> 未找到通过核验的“{semanticMeta.query}”相关切片。
                    </>
                  ) : (
                    <>
                      <strong>{semanticMeta.flags.includes('EMBEDDING_DEGRADED_KEYWORD_ONLY') ? '向量服务暂不可用，已按关键词检索' : '语义与关键词混合检索'}</strong>
                      <span className="ml-2">{semanticMeta.latencyMs} 毫秒 · 按检索排名与术语权重融合排序。文本相关度单独计算，可能与名次不同。</span>
                    </>
                  )}
                </span>
              </div>
              <div className="flex flex-wrap items-center gap-1.5 min-w-0">
                {semanticMeta.flags.map((f) => (
                  <GuardrailPill key={f} flag={f} />
                ))}
              </div>
              {semanticMeta.terms?.anatomy?.map(site => (
                <p key={site.code} className="w-full text-sm text-slate-800">
                  牙位词典 · {site.label} · FDI {site.code}（仅供编号对照）
                </p>
              ))}
              {semanticMeta.terms?.matches.length > 0 && (
                <div className="flex w-full flex-wrap items-center gap-2 text-xs">
                  <span>命中词条</span>
                  {semanticMeta.terms.matches.map(term => (
                    <span key={term.system + term.code} className="rounded-lg bg-white/75 px-2 py-1 break-words">
                      {term.label} · {term.system} / {term.code}
                    </span>
                  ))}
                </div>
              )}
              <details className="w-full text-xs">
                <summary className="cursor-pointer">检索链路</summary>
                <p className="mt-2 break-all">MCP · 词典匹配 {semanticMeta.terms.engine === 'rust' ? 'Rust' : 'Python'} · 追踪编号 {semanticMeta.traceId}</p>
                {typeof semanticMeta.terms.vector_candidates === 'number' && (
                  <p className="mt-1">融合前候选 · 向量 {semanticMeta.terms.vector_candidates} 条 · 关键词 {semanticMeta.terms.keyword_candidates} 条</p>
                )}
              </details>
            </div>
          )}

          {/* 主双栏 */}
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start min-w-0">
            <div className="lg:col-span-7 space-y-3 min-w-0">
              {kbError ? null : loadingKb ? (
                <div className="mac-card p-10 text-center text-[14px] text-slate-600">正在执行检索与权威溯源查询…</div>
              ) : kbItems.length === 0 ? (
                <div className="mac-card p-10 text-center space-y-2">
                  <ShieldAlert className="h-8 w-8 text-[#DC2626] mx-auto" />
                  <p className="text-[15px] font-semibold text-slate-900">未召回任何权威知识切片</p>
                  <p className="text-[14px] text-slate-600">
                    按照防幻觉红线，中台绝不向客服或医生智能体编造未经入库核验的医学结论。
                  </p>
                </div>
              ) : (
                kbItems.map((chunk, index) => {
                  const selected = selectedChunk?.chunk_id === chunk.chunk_id
                  const isFuture = Boolean(chunk.effective_date && chunk.effective_date > todayIso)
                  const catKey = chunk.clinical_category || 'ENDO_PROSTHO'
                  const catMeta = CATEGORY_META[catKey] || CATEGORY_META.ALL
                  const catLabel = chunk.clinical_category_label || catMeta.label
                  const sourceLabel = SOURCE_TYPE_ZH[chunk.doc_type] || '临床知识'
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
                            title="相关度仅衡量文本匹配程度，不能代表临床结论置信度"
                          >
                            {searchMode === 'semantic' && `融合排名 ${index + 1} · `}相关度 {chunk.relevance_score.toFixed(3)}
                          </span>
                        ) : isFuture ? (
                          <StatusBadge tone="pending" label={`定时生效 ${chunk.effective_date}`} compact />
                        ) : (
                          <StatusBadge tone="verified" label="现行生效" compact />
                        )}
                      </div>
                      <h3 className="mt-2.5 text-[15px] font-bold text-slate-900 leading-snug break-words">
                        {chunk.doc_title}
                      </h3>
                      {chunk.section_heading && (
                        <p className="mt-1 text-[13px] font-semibold text-[#0F766E] break-words">
                          {chunk.section_heading}
                        </p>
                      )}
                      <p className="mt-2 text-[14px] text-slate-700 leading-relaxed line-clamp-3 break-words">
                        {chunk.content.replace(/[#*_~`>|]/g, '').replace(/\[([^\]]+)\]\([^)]+\)/g,'$1').replace(/\s+/g,' ')}
                      </p>
                      <div className="mt-2.5 flex flex-wrap items-center gap-x-4 gap-y-1 text-[12px] text-slate-600">
                        <span>权威来源：{chunk.publisher || '权威入库数据源'}</span>
                        {chunk.effective_date && <span>生效日期：{chunk.effective_date}</span>}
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

            {/* 右侧：全中文权威溯源详情 + 版本生命周期与回滚 */}
            <aside className="lg:col-span-5 lg:sticky lg:top-[86px] min-w-0 max-w-full overflow-hidden">
              {selectedChunk ? (
                <div className="mac-card p-5 space-y-4 min-w-0 overflow-hidden">
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      {(() => {
                        const cKey = selectedChunk.clinical_category || 'ENDO_PROSTHO'
                        const cMeta = CATEGORY_META[cKey] || CATEGORY_META.ALL
                        return (
                          <span
                            className={cn(
                              'inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[12px] font-bold',
                              cMeta.badgeClass,
                            )}
                          >
                            <span className={cn('h-1.5 w-1.5 rounded-full', cMeta.dotClass)} />
                            {selectedChunk.clinical_category_label || cMeta.label}
                          </span>
                        )
                      })()}
                      {selectedChunk.is_active === false ? (
                        <StatusBadge tone="conflict" label="已废止版本" compact />
                      ) : selectedChunk.effective_date && selectedChunk.effective_date > todayIso ? (
                        <StatusBadge tone="pending" label="未来定时生效（未到期）" compact />
                      ) : (
                        <StatusBadge tone="verified" label="现行生效版本" compact />
                      )}
                      <span className="font-mono text-[12px] font-semibold text-slate-600">
                        {selectedChunk.doc_version}
                      </span>
                    </div>
                    <h2 className="mt-2.5 text-[17px] font-bold text-slate-900 leading-snug break-words">
                      {selectedChunk.doc_title}
                    </h2>
                    {selectedChunk.section_heading && (
                      <p className="mt-1 text-[14px] font-semibold text-[#0F766E] break-words">
                        {selectedChunk.section_heading}
                      </p>
                    )}
                  </div>

                  <dl className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 rounded-xl bg-slate-50 border border-slate-200/90 p-3.5 text-[13px]">
                    <div>
                      <dt className="text-slate-600">来源类型</dt>
                      <dd className="mt-0.5 font-semibold text-slate-900">
                        {SOURCE_TYPE_ZH[selectedChunk.doc_type] || '权威医学文档'}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-slate-600">生效日期</dt>
                      <dd className="mt-0.5 font-mono font-semibold text-slate-900">
                        {selectedChunk.effective_date || '现行有效'}
                      </dd>
                    </div>
                    <div className="sm:col-span-2">
                      <dt className="text-slate-600">发布机构 / 权威来源</dt>
                      <dd className="mt-0.5 font-medium text-slate-900 break-words">{selectedChunk.publisher || '—'}</dd>
                    </div>
                    <div>
                      <dt className="text-slate-600">审定与登记方</dt>
                      <dd className="mt-0.5 font-medium text-slate-900">{selectedChunk.reviewed_by || '中台入库登记'}</dd>
                    </div>
                    <div>
                      <dt className="text-slate-600">溯源归档编号</dt>
                      <dd className="mt-0.5 font-mono text-[12px] font-semibold text-slate-700 break-all">
                        {selectedChunk.doc_code}
                      </dd>
                    </div>
                    <div className="sm:col-span-2">
                      <dt className="text-slate-600 flex items-center gap-1">
                        <Fingerprint className="h-3.5 w-3.5 text-[#0D9488]" />
                        <span>源文件完整性指纹（SHA-256）</span>
                      </dt>
                      <dd className="mt-0.5 font-mono text-[11px] text-slate-700 break-all">
                        {selectedChunk.file_sha256 || '已登记于 MANIFEST.sha256'}
                      </dd>
                    </div>
                  </dl>

                  <div>
                    <div className="flex items-center justify-between gap-2 text-[13px] font-semibold text-slate-800 mb-2">
                      <span className="inline-flex items-center gap-1.5">
                        <FileText className="h-4 w-4 text-[#0D9488]" />
                        <span>入库权威中文全文</span>
                      </span>
                      {typeof selectedChunk.metadata?.source_url === 'string' &&
                        selectedChunk.metadata.source_url.startsWith('http') && (
                          <a
                            href={selectedChunk.metadata.source_url}
                            target="_blank"
                            rel="noreferrer"
                            className="inline-flex items-center gap-1 text-[12px] font-medium text-[#0369A1] hover:underline"
                          >
                            <span>原始权威出处</span>
                            <ExternalLink className="h-3.5 w-3.5" />
                          </a>
                        )}
                    </div>
                    <div className="max-h-[280px] overflow-y-auto rounded-xl border border-slate-200 bg-white p-3.5 text-[14px] text-slate-900 leading-relaxed whitespace-pre-wrap break-words">
                      <div className="clinical-markdown"><Markdown skipHtml remarkPlugins={[remarkGfm]} components={{img:()=>null}}>{selectedChunk.content}</Markdown></div>
                    </div>
                  </div>

                  {/* 可验证引用短码 */}
                  <div className="rounded-xl border border-[#A7F3D0] bg-[#ECFDF5]/60 p-3.5 space-y-2">
                    <div className="flex items-center justify-between gap-2">
                      <span className="inline-flex items-center gap-1.5 text-[13px] font-semibold text-[#047857]">
                        <CheckCircle2 className="h-4 w-4" />
                        <span>可反查引用短码</span>
                      </span>
                      <button
                        type="button"
                        onClick={() => copyCitation(selectedChunk.citation)}
                        className="inline-flex items-center gap-1 rounded-lg bg-white border border-[#A7F3D0] px-2.5 py-1 text-[12px] font-semibold text-[#047857] hover:bg-[#ECFDF5] cursor-pointer"
                      >
                        <Copy className="h-3.5 w-3.5" />
                        <span>复制引用</span>
                      </button>
                    </div>
                    <code className="block font-mono text-[12px] text-slate-900 break-all bg-white/80 rounded-lg px-2.5 py-2 border border-[#A7F3D0]/70">
                      {selectedChunk.citation}
                    </code>
                  </div>

                  {/* 版本历史与显式回滚 */}
                  <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5 space-y-2.5">
                    <div className="flex items-center justify-between gap-2">
                      <span className="inline-flex items-center gap-1.5 text-[13px] font-bold text-slate-900">
                        <History className="h-4 w-4 text-[#0D9488]" />
                        <span>同文号版本生命周期（{docVersions.length}）</span>
                      </span>
                      {loadingVersions && <span className="text-[12px] text-slate-500">同步中…</span>}
                    </div>

                    {docVersions.length > 1 && session.operatorRole === 'ADMIN' && (
                      <input
                        type="text"
                        value={rollbackReason}
                        onChange={(e) => setRollbackReason(e.target.value)}
                        placeholder="可选：填写版本回滚审计原因…"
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
                                    ? '现行生效'
                                    : ver.lifecycle_state === 'SCHEDULED_FUTURE'
                                      ? '定时生效'
                                      : '历史退役'
                                }
                                compact
                              />
                            </div>
                            <div className="mt-0.5 text-slate-600 tabular-nums">
                              生效 {ver.effective_date || '—'} · 切片 {ver.chunk_count}（向量 {ver.embedded_count}）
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
                              <span>{rollingBackVer === ver.doc_version ? '回滚中…' : '回滚启用'}</span>
                            </button>
                          )}
                        </div>
                      ))}
                    </div>
                  </div>
                </div>
              ) : (
                <div className="mac-card p-8 text-center text-[14px] text-slate-600">
                  点击左侧任意知识条目，查看完整中文临床内容、权威来源、版本生命周期与可验证引用短码。
                </div>
              )}
            </aside>
          </div>
        </div>
      )}
  </>
}
