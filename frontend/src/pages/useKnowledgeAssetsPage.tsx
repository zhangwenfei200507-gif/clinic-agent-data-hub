import { useEffect, useMemo, useRef, useState } from 'react'
import { toast } from 'sonner'
import { useI18n } from '../../../shared/i18n'
import { localizeClinicalText } from '../../../shared/i18nData'
import { api, ApiError, classifyApiError, isAbortError, type RequestErrorInfo, type SearchTerminology } from '../lib/api'
import type { DictionaryItem, DictionarySystemOption, KnowledgeCategoryOption, KnowledgeChunkItem, KnowledgeVersionSummary } from '../types/api'
import { estimateOnlineChunks, getDictSystemLabel, type KnowledgeAssetsPageProps } from './KnowledgeAssetsFormat'

const DEFAULT_PUBLISHER_ZH = '院内口腔医疗质量控制委员会'
const DEFAULT_PUBLISHER_EN = 'Clinic Dental Quality Control Board'

export function useKnowledgeAssetsPage({
  session,
  activeTab,
  onTabChange,
  initialQuery,
  onConsumeInitialQuery,
}: KnowledgeAssetsPageProps) {
  const { locale, isEn, bi } = useI18n()
  const sessionKey = `${session.tenantId}|${session.branchId}|${session.operatorId}|${session.operatorRole}|${session.apiKey}|${session.bearerToken}`
  const todayIso = new Date().toISOString().slice(0, 10)

  // === 1. 知识检索与权威溯源 ===
  const [queryText, setQueryText] = useState('')
  const [categoryFilter, setCategoryFilter] = useState('ALL')
  const [categoryOptions, setCategoryOptions] = useState<KnowledgeCategoryOption[]>([])
  const [totalActiveChunks, setTotalActiveChunks] = useState(0)
  const [kbFilteredTotal, setKbFilteredTotal] = useState(0)
  const [kbPage, setKbPage] = useState(1)
  const [kbPageSize, setKbPageSize] = useState(12)
  const [kbTotalPages, setKbTotalPages] = useState(1)
  const [kbItems, setKbItems] = useState<KnowledgeChunkItem[]>([])
  const [selectedChunk, setSelectedChunk] = useState<KnowledgeChunkItem | null>(null)
  const [searchMode, setSearchMode] = useState<'browse' | 'semantic'>('browse')
  const [semanticMeta, setSemanticMeta] = useState<{
    query: string
    latencyMs: number
    fallbackAction: string
    traceId: string
    terms: SearchTerminology
    maxScore: number
    flags: string[]
  } | null>(null)
  const [loadingKb, setLoadingKb] = useState(false)
  const [kbError, setKbError] = useState<RequestErrorInfo | null>(null)
  const [kbReloadKey, setKbReloadKey] = useState(0)

  const kbAbortRef = useRef<AbortController | null>(null)
  const kbSeqRef = useRef(0)

  // 文档版本历史与显式回滚
  const [docVersions, setDocVersions] = useState<KnowledgeVersionSummary[]>([])
  const [loadingVersions, setLoadingVersions] = useState(false)
  const [rollbackReason, setRollbackReason] = useState('')
  const [rollingBackVer, setRollingBackVer] = useState<string | null>(null)
  const versionsSeqRef = useRef(0)

  // === 2. 黄金医学词典 ===
  const [dictSystem, setDictSystem] = useState('ALL')
  const [dictKeyword, setDictKeyword] = useState('')
  const [dictPage, setDictPage] = useState(1)
  const [dictPageSize, setDictPageSize] = useState(20)
  const [dictFilteredTotal, setDictFilteredTotal] = useState(0)
  const [dictTotalPages, setDictTotalPages] = useState(1)
  const [dictSystemOptions, setDictSystemOptions] = useState<DictionarySystemOption[]>([])
  const [dictTotal, setDictTotal] = useState(0)
  const [dictItems, setDictItems] = useState<DictionaryItem[]>([])
  const [selectedDictItem, setSelectedDictItem] = useState<DictionaryItem | null>(null)
  const [loadingDict, setLoadingDict] = useState(false)
  const [dictError, setDictError] = useState<RequestErrorInfo | null>(null)
  const [dictReloadKey, setDictReloadKey] = useState(0)
  const dictSeqRef = useRef(0)

  // === 3. 在线发布/热更新权威知识文档 ===
  const [ingestOpen, setIngestOpen] = useState(false)
  const [ingestDocCode, setIngestDocCode] = useState('')
  const [ingestDocType, setIngestDocType] = useState<
    'SOP' | 'GUIDELINE' | 'PRICE_POLICY' | 'CONTRAINDICATION' | 'FDA_DRUG_LABEL' | 'FDA_DEVICE_RECALL'
  >('GUIDELINE')
  const [ingestTitle, setIngestTitle] = useState('')
  const [ingestVersion, setIngestVersion] = useState('v1.0')
  const [ingestEffectiveDate, setIngestEffectiveDate] = useState(todayIso)
  const [ingestPublisher, setIngestPublisher] = useState(isEn ? DEFAULT_PUBLISHER_EN : DEFAULT_PUBLISHER_ZH)
  const [ingestReviewer, setIngestReviewer] = useState(session.operatorId)
  const [ingestContent, setIngestContent] = useState('')
  const [ingestingDoc, setIngestingDoc] = useState(false)

  useEffect(() => {
    setIngestPublisher((prev) => {
      if (prev === DEFAULT_PUBLISHER_ZH || prev === DEFAULT_PUBLISHER_EN) {
        return isEn ? DEFAULT_PUBLISHER_EN : DEFAULT_PUBLISHER_ZH
      }
      return prev
    })
  }, [isEn])

  const isFuturePreview = ingestEffectiveDate > todayIso
  const estimatedChunks = useMemo(() => estimateOnlineChunks(ingestContent), [ingestContent])

  const consumeQueryRef = useRef(onConsumeInitialQuery)
  consumeQueryRef.current = onConsumeInitialQuery

  const runBrowseKnowledge = async (category: string, page: number, pageSize: number) => {
    kbAbortRef.current?.abort()
    const controller = new AbortController()
    kbAbortRef.current = controller
    const seq = ++kbSeqRef.current
    setLoadingKb(true)
    setKbError(null)
    try {
      const res = await api.listKnowledge(session, { category, page, limit: pageSize }, controller.signal)
      if (controller.signal.aborted || seq !== kbSeqRef.current) return
      if (res.category_options && res.category_options.length > 0) {
        setCategoryOptions(res.category_options)
      }
      setTotalActiveChunks(res.total_active)
      setKbFilteredTotal(res.filtered_total)
      setKbPage(res.page)
      setKbTotalPages(res.total_pages)
      setKbItems(res.items)
      setSearchMode('browse')
      setSemanticMeta(null)
      setSelectedChunk(res.items[0] || null)
    } catch (err) {
      if (!isAbortError(err) && seq === kbSeqRef.current) {
        setKbError(classifyApiError(err, bi('加载知识库切片失败', 'Failed to load knowledge chunks')))
      }
    } finally {
      if (seq === kbSeqRef.current) setLoadingKb(false)
    }
  }

  const runSemanticSearch = async (q: string, category = categoryFilter) => {
    const cleaned = q.trim()
    if (!cleaned) {
      await runBrowseKnowledge(category, 1, kbPageSize)
      return
    }
    kbAbortRef.current?.abort()
    const controller = new AbortController()
    kbAbortRef.current = controller
    const seq = ++kbSeqRef.current
    setLoadingKb(true)
    setKbError(null)
    try {
      const res = await api.searchKnowledgeSemantic(
        session,
        {
          query: cleaned,
          clinical_category: category === 'ALL' ? null : category,
          top_k: 8,
          min_score_threshold: 0.28,
        },
        controller.signal,
      )
      if (controller.signal.aborted || seq !== kbSeqRef.current) return
      setSearchMode('semantic')
      setSemanticMeta({
        query: cleaned,
        latencyMs: res.latency_ms,
        fallbackAction: res.guardrail_signal.fallback_action,
        traceId: res.trace_id,
        terms: res.data.terminology,
        maxScore: res.guardrail_signal.max_relevance_score,
        flags: res.guardrail_signal.flags,
      })
      setKbItems(res.data.items)
      setSelectedChunk(res.data.items[0] || null)
      if (res.guardrail_signal.fallback_action === 'STRICT_REFUSAL') {
        toast.warning(
          bi(
            '已触发防幻觉熔断：知识库无匹配权威依据，禁止编造',
            'Anti-hallucination guardrail triggered: no verified clinical evidence found; fabrication blocked',
          ),
        )
      }
    } catch (err) {
      if (!isAbortError(err) && seq === kbSeqRef.current) {
        setKbError(classifyApiError(err, bi('真语义检索失败', 'Semantic search failed')))
      }
    } finally {
      if (seq === kbSeqRef.current) setLoadingKb(false)
    }
  }

  // 知识检索页生命周期
  useEffect(() => {
    if (activeTab !== 'search') return
    if (initialQuery) {
      setQueryText(initialQuery)
      consumeQueryRef.current?.()
      void runSemanticSearch(initialQuery, 'ALL')
      return
    }
    if (searchMode === 'browse') {
      void runBrowseKnowledge(categoryFilter, kbPage, kbPageSize)
    }
    return () => {
      kbAbortRef.current?.abort()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeTab, categoryFilter, kbPage, kbPageSize, sessionKey, kbReloadKey, initialQuery])

  // 加载选中文档版本历史
  const selectedDocCode = selectedChunk?.doc_code || null
  useEffect(() => {
    if (activeTab !== 'search' || !selectedDocCode) {
      setDocVersions([])
      return
    }
    const controller = new AbortController()
    const seq = ++versionsSeqRef.current
    setLoadingVersions(true)
    const run = async () => {
      try {
        const res = await api.listKnowledgeVersions(session, selectedDocCode, controller.signal)
        if (!controller.signal.aborted && seq === versionsSeqRef.current) {
          setDocVersions(res.versions)
        }
      } catch {
        if (!controller.signal.aborted && seq === versionsSeqRef.current) {
          setDocVersions([])
        }
      } finally {
        if (seq === versionsSeqRef.current) setLoadingVersions(false)
      }
    }
    void run()
    return () => controller.abort()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeTab, selectedDocCode, sessionKey, kbReloadKey])

  // 消费 Spotlight 传给词典的关键词
  useEffect(() => {
    if (activeTab === 'dictionaries' && initialQuery) {
      setDictKeyword(initialQuery)
      setDictPage(1)
      consumeQueryRef.current?.()
    }
  }, [activeTab, initialQuery])

  // 黄金词典加载
  useEffect(() => {
    if (activeTab !== 'dictionaries') return
    const controller = new AbortController()
    const seq = ++dictSeqRef.current
    const delayMs = dictKeyword.trim() ? 220 : 0

    const timer = window.setTimeout(async () => {
      setLoadingDict(true)
      setDictError(null)
      try {
        const res = await api.listDictionaries(
          session,
          {
            codeSystem: dictSystem,
            keyword: dictKeyword.trim() || undefined,
            page: dictPage,
            limit: dictPageSize,
          },
          controller.signal,
        )
        if (controller.signal.aborted || seq !== dictSeqRef.current) return
        if (res.system_options && res.system_options.length > 0) {
          setDictSystemOptions(res.system_options)
        } else {
          setDictSystemOptions(
            Object.entries(res.system_counts || {}).map(([code, count]) => ({
              code,
              label: getDictSystemLabel(code, locale),
              source: '',
              count,
            })),
          )
        }
        setDictTotal(res.total_active)
        setDictFilteredTotal(res.filtered_total)
        setDictTotalPages(res.total_pages)
        setDictItems(res.items)
      } catch (err) {
        if (!isAbortError(err) && seq === dictSeqRef.current) {
          setDictError(classifyApiError(err, bi('加载黄金医学词典失败', 'Failed to load golden medical dictionary')))
        }
      } finally {
        if (seq === dictSeqRef.current) setLoadingDict(false)
      }
    }, delayMs)

    return () => {
      controller.abort()
      window.clearTimeout(timer)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeTab, dictSystem, dictKeyword, dictPage, dictPageSize, sessionKey, dictReloadKey])

  const handleIngestDoc = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!ingestDocCode.trim() || !ingestTitle.trim() || ingestContent.trim().length < 20) {
      toast.error(
        bi(
          '请完整填写文档编号、标题与正文内容（至少 20 字）',
          'Please fill in document code, title, and body content (at least 20 characters)',
        ),
      )
      return
    }
    setIngestingDoc(true)
    try {
      const res = await api.ingestKnowledgeOnline(session, {
        doc_code: ingestDocCode.trim(),
        doc_type: ingestDocType,
        doc_title: ingestTitle.trim(),
        doc_version: ingestVersion.trim() || 'v1.0',
        publisher: ingestPublisher.trim() || bi('院内质控部', 'Clinic QA Dept.'),
        reviewed_by: ingestReviewer.trim() || session.operatorId,
        effective_date: ingestEffectiveDate || todayIso,
        content: ingestContent.trim(),
        compute_embeddings_now: true,
      })
      const statusLabel =
        res.effective_status === 'SCHEDULED_FUTURE'
          ? bi(
              `定时生效（${res.effective_date} 到期自动切换，期间保留现行版）`,
              `Scheduled (activates on ${res.effective_date}; current version remains active until then)`,
            )
          : bi(
              `立即生效（已下线旧现行版 ${res.deactivated_old_chunks} 条）`,
              `Active immediately (${res.deactivated_old_chunks} prior chunk(s) retired)`,
            )
      toast.success(
        bi(
          `发布成功：新增 ${res.inserted_chunks} 条切片（1024维向量 ${res.embedded_chunks} 条）· ${statusLabel}`,
          `Published: ${res.inserted_chunks} chunk(s) added (${res.embedded_chunks} 1024-dim embeddings) · ${statusLabel}`,
        ),
      )
      setIngestOpen(false)
      setIngestDocCode('')
      setIngestTitle('')
      setIngestContent('')
      setKbPage(1)
      setSearchMode('browse')
      setKbReloadKey((k) => k + 1)
    } catch (err) {
      toast.error(
        err instanceof ApiError
          ? isEn
            ? localizeClinicalText(err.message, 'en')
            : err.message
          : bi('在线发布知识文档失败', 'Failed to publish knowledge document'),
      )
    } finally {
      setIngestingDoc(false)
    }
  }

  const handleRollbackVersion = async (docCode: string, targetVersion: string) => {
    const reason =
      rollbackReason.trim() ||
      bi(
        `管理员 ${session.operatorId} 人工回滚至稳定版本 ${targetVersion}`,
        `Admin ${session.operatorId} manually rolled back to stable version ${targetVersion}`,
      )
    if (
      !window.confirm(
        bi(
          `确定将文档 "${docCode}" 回滚并激活为版本 "${targetVersion}"？其它版本将被停用。`,
          `Roll back and activate document "${docCode}" to version "${targetVersion}"? All other versions will be deactivated.`,
        ),
      )
    )
      return
    setRollingBackVer(targetVersion)
    try {
      const res = await api.rollbackKnowledgeVersion(session, {
        doc_code: docCode,
        target_version: targetVersion,
        reason,
      })
      toast.success(
        bi(
          `已成功回滚 ${res.doc_code} 至 ${res.active_version}（激活 ${res.activated_chunks} 条，停用 ${res.deactivated_chunks} 条）`,
          `Rolled back ${res.doc_code} to ${res.active_version} (${res.activated_chunks} chunk(s) activated, ${res.deactivated_chunks} deactivated)`,
        ),
      )
      setRollbackReason('')
      setKbReloadKey((k) => k + 1)
    } catch (err) {
      toast.error(
        err instanceof ApiError
          ? isEn
            ? localizeClinicalText(err.message, 'en')
            : err.message
          : bi('版本回滚失败', 'Version rollback failed'),
      )
    } finally {
      setRollingBackVer(null)
    }
  }

  const copyCitation = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text)
      toast.success(bi('已复制可验证引用短码', 'Verifiable citation code copied'))
    } catch {
      toast.error(bi('复制失败', 'Failed to copy'))
    }
  }

  return {
    todayIso, kbAbortRef, isFuturePreview, estimatedChunks, runSemanticSearch,
    handleIngestDoc, handleRollbackVersion, copyCitation, queryText, categoryFilter,
    categoryOptions, totalActiveChunks, kbFilteredTotal, kbPage, kbPageSize,
    kbTotalPages, kbItems, selectedChunk, searchMode, semanticMeta,
    loadingKb, kbError, docVersions, loadingVersions, rollbackReason,
    rollingBackVer, dictSystem, dictKeyword, dictPage, dictPageSize,
    dictFilteredTotal, dictTotalPages, dictSystemOptions, dictTotal, dictItems,
    selectedDictItem, loadingDict, dictError, ingestOpen, ingestDocCode,
    ingestDocType, ingestTitle, ingestVersion, ingestEffectiveDate, ingestPublisher,
    ingestReviewer, ingestContent, ingestingDoc, setQueryText, setCategoryFilter,
    setKbPage, setKbPageSize, setSelectedChunk, setSearchMode, setSemanticMeta,
    setKbReloadKey, setRollbackReason, setDictSystem, setDictKeyword, setDictPage,
    setDictPageSize, setSelectedDictItem, setDictReloadKey, setIngestOpen, setIngestDocCode,
    setIngestDocType, setIngestTitle, setIngestVersion, setIngestEffectiveDate, setIngestPublisher,
    setIngestReviewer, setIngestContent, session, activeTab, onTabChange
  }
}
