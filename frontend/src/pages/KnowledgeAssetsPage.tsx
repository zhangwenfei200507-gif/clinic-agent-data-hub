import { getLocale, type Locale, useI18n } from '../../../shared/i18n'
import { localizeCategoryLabel, localizeClinicalText, localizeDictionaryItem, localizeDictSystemLabel, localizeDictSystemSource, localizeKnowledgeMeta, localizeToothName } from '../../../shared/i18nData'
import type { KnowledgeTab } from '../components/FloatingShell'
import type { DictionaryItem, OperatorSession, DictionarySystemOption, KnowledgeCategoryOption, KnowledgeChunkItem, KnowledgeVersionSummary } from '../types/api'
import { useEffect, useMemo, useRef, useState } from 'react'
import { toast } from 'sonner'
import { api, ApiError, classifyApiError, isAbortError, type RequestErrorInfo, type SearchTerminology } from '../lib/api'
import { ExternalLink, X, CalendarClock, ChevronRight, Search, AlertOctagon, CheckCircle2, Copy, FileText, Fingerprint, History, Info, RotateCcw, ShieldAlert, Sparkles, Upload, BookOpen, Database } from 'lucide-react'
import { Drawer } from 'vaul'
import { cn } from '../lib/utils'
import { Pagination } from '../components/UiPrimitives'
import { ServiceStateBanner, GuardrailPill, StatusBadge } from '../components/UiPrimitives'
import Markdown from 'react-markdown'
import remarkGfm from 'remark-gfm'

// --- Merged from KnowledgeAssetsFormat.ts ---
export interface KnowledgeAssetsPageProps {
  session: OperatorSession
  activeTab: KnowledgeTab
  onTabChange: (tab: KnowledgeTab) => void
  initialQuery?: string
  onConsumeInitialQuery?: () => void
}

/** 清晰直观的临床专科分类定义（顺序固定，种植/矫正/麻醉优先置顶） */
export const CATEGORY_META: Record<
  string,
  { label: string; dotClass: string; badgeClass: string; activeClass: string }
> = {
  ALL: {
    label: '全部分类',
    dotClass: 'bg-slate-400',
    badgeClass: 'bg-slate-100 text-slate-700 border-slate-200',
    activeClass: 'bg-[#0D9488] text-white border-[#0D9488] shadow-sm',
  },
  IMPLANT: {
    label: '口腔种植',
    dotClass: 'bg-teal-500',
    badgeClass: 'bg-teal-50 text-[#0F766E] border-teal-200',
    activeClass: 'bg-[#0D9488] text-white border-[#0D9488] shadow-sm',
  },
  ORTHODONTICS: {
    label: '牙齿矫正',
    dotClass: 'bg-sky-500',
    badgeClass: 'bg-sky-50 text-[#0369A1] border-sky-200',
    activeClass: 'bg-[#0284C7] text-white border-[#0284C7] shadow-sm',
  },
  ANESTHESIA_MED: {
    label: '麻醉与用药',
    dotClass: 'bg-indigo-500',
    badgeClass: 'bg-indigo-50 text-indigo-700 border-indigo-200',
    activeClass: 'bg-indigo-600 text-white border-indigo-600 shadow-sm',
  },
  PERIO_SURGERY: {
    label: '牙周与外科',
    dotClass: 'bg-emerald-500',
    badgeClass: 'bg-emerald-50 text-emerald-700 border-emerald-200',
    activeClass: 'bg-emerald-600 text-white border-emerald-600 shadow-sm',
  },
  ENDO_PROSTHO: {
    label: '根管与修复',
    dotClass: 'bg-cyan-500',
    badgeClass: 'bg-cyan-50 text-cyan-800 border-cyan-200',
    activeClass: 'bg-cyan-600 text-white border-cyan-600 shadow-sm',
  },
  PEDIATRIC_EMERGENCY: {
    label: '儿童与急症',
    dotClass: 'bg-amber-500',
    badgeClass: 'bg-amber-50 text-amber-800 border-amber-200',
    activeClass: 'bg-amber-600 text-white border-amber-600 shadow-sm',
  },
  CONTRAINDICATION: {
    label: '禁忌红线',
    dotClass: 'bg-rose-500',
    badgeClass: 'bg-rose-50 text-rose-700 border-rose-200',
    activeClass: 'bg-rose-600 text-white border-rose-600 shadow-sm',
  },
  DEVICE_SAFETY: {
    label: '器械安全',
    dotClass: 'bg-orange-500',
    badgeClass: 'bg-orange-50 text-orange-700 border-orange-200',
    activeClass: 'bg-orange-600 text-white border-orange-600 shadow-sm',
  },
  PRICING_POLICY: {
    label: '价目与质保',
    dotClass: 'bg-slate-500',
    badgeClass: 'bg-slate-100 text-slate-700 border-slate-200',
    activeClass: 'bg-slate-800 text-white border-slate-800 shadow-sm',
  },
}

export const SOURCE_TYPE_ZH: Record<string, string> = {
  GUIDELINE: '临床权威指南',
  SOP: '院内标准流程',
  CONTRAINDICATION: '临床禁忌红线',
  PUBMED_GUIDELINE: '国际循证文献',
  FDA_DRUG_LABEL: '处方药说明书',
  FDA_DEVICE_RECALL: '器械安全预警',
  PRICE_POLICY: '院内公示价目',
}

export const SOURCE_TYPE_EN: Record<string, string> = {
  GUIDELINE: 'Clinical Guideline',
  SOP: 'Clinic Standard SOP',
  CONTRAINDICATION: 'Contraindication Guardrail',
  PUBMED_GUIDELINE: 'PubMed Evidence',
  FDA_DRUG_LABEL: 'FDA Drug Label',
  FDA_DEVICE_RECALL: 'FDA Device Safety Alert',
  PRICE_POLICY: 'Clinic Pricing Policy',
}

/** 确保英文文本绝对不含汉字 */
export function ensurePureEn(text: string | null | undefined): string {
  if (!text) return ''
  return /[\u4e00-\u9fff]/.test(text) ? localizeClinicalText(text, 'en') : text
}

export function getCategoryLabel(
  code: string,
  fallbackZh?: string | null,
  locale: Locale = getLocale(),
): string {
  if (locale === 'en') {
    const label = localizeCategoryLabel(code, fallbackZh || CATEGORY_META[code]?.label, 'en')
    return ensurePureEn(label)
  }
  return fallbackZh || CATEGORY_META[code]?.label || code
}

export function getSourceTypeLabel(
  docType: string,
  locale: Locale = getLocale(),
  fallbackZh = '临床知识',
  fallbackEn = 'Clinical Knowledge',
): string {
  if (locale === 'en') {
    return SOURCE_TYPE_EN[docType] || fallbackEn
  }
  return SOURCE_TYPE_ZH[docType] || fallbackZh
}

/** 黄金词典全中文体系名称与配色 */
export const DICT_SYSTEM_META: Record<string, { label: string; badgeClass: string }> = {
  IMPLANT_ITI_EFP: { label: '口腔种植词典', badgeClass: 'bg-teal-50 text-[#0F766E] border-teal-200' },
  ORTHO_AAO_CHSA: { label: '牙齿矫正词典', badgeClass: 'bg-sky-50 text-[#0369A1] border-sky-200' },
  DENTAL_PROC: { label: '诊疗操作项目', badgeClass: 'bg-cyan-50 text-cyan-800 border-cyan-200' },
  FDI: { label: '国际标准牙位', badgeClass: 'bg-emerald-50 text-emerald-700 border-emerald-200' },
  ICD10: { label: '口腔疾病分类', badgeClass: 'bg-indigo-50 text-indigo-700 border-indigo-200' },
  ICD10_CM_NIH: { label: '口腔疾病细目', badgeClass: 'bg-violet-50 text-violet-700 border-violet-200' },
  ALLERGEN_RISK: { label: '过敏与慢病风险', badgeClass: 'bg-amber-50 text-amber-800 border-amber-200' },
  CONTRA_RULE: { label: '临床禁忌红线', badgeClass: 'bg-rose-50 text-rose-700 border-rose-200' },
  CLINICAL_SIGN: { label: '检查体征分级', badgeClass: 'bg-slate-100 text-slate-700 border-slate-200' },
  TOOTH_SURFACE: { label: '牙面分区标准', badgeClass: 'bg-slate-100 text-slate-700 border-slate-200' },
  FDA_DRUG_LABEL: { label: '口腔处方用药', badgeClass: 'bg-blue-50 text-blue-700 border-blue-200' },
  FDA_DEVICE_DE: { label: '口腔医疗器械', badgeClass: 'bg-orange-50 text-orange-700 border-orange-200' },
  OHD_ONTOLOGY: { label: '口腔医学术语', badgeClass: 'bg-purple-50 text-purple-700 border-purple-200' },
  CSA_STANDARD: { label: '中华口腔团体标准', badgeClass: 'bg-teal-50 text-[#0F766E] border-teal-200' },
}

export function getDictSystemLabel(rowOrCode: string | DictionaryItem, locale: Locale = getLocale()): string {
  if (typeof rowOrCode === 'string') {
    if (locale === 'en') {
      return ensurePureEn(localizeDictSystemLabel(rowOrCode, DICT_SYSTEM_META[rowOrCode]?.label, 'en'))
    }
    return DICT_SYSTEM_META[rowOrCode]?.label || rowOrCode
  }
  if (locale === 'en') {
    return ensurePureEn(
      localizeDictSystemLabel(
        rowOrCode.code_system,
        rowOrCode.code_system_label || DICT_SYSTEM_META[rowOrCode.code_system]?.label,
        'en',
      ),
    )
  }
  return rowOrCode.code_system_label || DICT_SYSTEM_META[rowOrCode.code_system]?.label || rowOrCode.code_system
}

export function getDictSystemBadgeClass(codeSystem: string): string {
  return DICT_SYSTEM_META[codeSystem]?.badgeClass || 'bg-slate-100 text-slate-700 border-slate-200'
}

/** 优先展示对临床阅读友好的别名，英文模式自动切换英文别名 */
export function getDisplayAliases(aliases: string[], locale: Locale = getLocale()): string[] {
  const cleaned = aliases.map((a) => a.trim()).filter(Boolean)
  if (locale === 'en') {
    const out: string[] = []
    for (const a of cleaned) {
      if (/^[A-Z0-9_.:-]+$/.test(a)) continue
      const candidate = ensurePureEn(a)
      if (candidate && !/[\u4e00-\u9fff]/.test(candidate) && !out.includes(candidate)) {
        out.push(candidate)
      }
    }
    return out.slice(0, 6)
  }
  const zhFirst = cleaned.filter((a) => /[\u4e00-\u9fff]/.test(a))
  if (zhFirst.length > 0) return zhFirst
  return cleaned.filter((a) => !/^[A-Z0-9_.:-]+$/.test(a)).slice(0, 4)
}

export function extractClinicalDetail(item: DictionaryItem, locale: Locale = getLocale()): string {
  const s = item.attribute_schema || {}
  if (locale === 'en') {
    const enCandidates = [
      s.clinical_criteria_en,
      s.clinical_guidance_en,
      s.clinical_note_en,
      s.definition_en,
      s.definition,
      s.indications_en,
      s.contraindications_en,
    ]
    for (const c of enCandidates) {
      if (typeof c === 'string' && c.trim()) return ensurePureEn(c.trim())
    }
    const localized = localizeDictionaryItem(item, 'en')
    if (localized.definition) return ensurePureEn(localized.definition)
    const zhFallback = [
      s.clinical_criteria,
      s.clinical_guidance,
      s.clinical_note,
      s.criteria,
      s.definition_zh,
      s.contraindications_zh,
    ]
    for (const c of zhFallback) {
      if (typeof c === 'string' && c.trim()) return localizeClinicalText(c.trim(), 'en')
    }
    return ''
  }
  const candidates = [
    s.clinical_criteria,
    s.clinical_guidance,
    s.clinical_note,
    s.criteria,
    s.definition_zh,
    s.contraindications_zh,
  ]
  for (const c of candidates) {
    if (typeof c === 'string' && c.trim()) return c.trim()
  }
  return ''
}

export function extractDictDomain(item: DictionaryItem, locale: Locale = getLocale()): string {
  const s = item.attribute_schema || {}
  if (locale === 'en') {
    const enDomain =
      s.domain_en || s.specialty_en || s.category_en || s.dental_drug_class_en || s.domain || s.group
    if (typeof enDomain === 'string' && enDomain.trim()) {
      return ensurePureEn(enDomain.trim())
    }
    const zhDomain = s.specialty_zh || s.category_zh || s.dental_drug_class_zh
    return typeof zhDomain === 'string' && zhDomain.trim() ? localizeClinicalText(zhDomain.trim(), 'en') : ''
  }
  const d = s.domain || s.specialty_zh || s.category_zh || s.dental_drug_class_zh || s.group
  return typeof d === 'string' ? d.trim() : ''
}

export function extractDictUrl(item: DictionaryItem): string | null {
  const s = item.attribute_schema || {}
  const u = s.citation_url || s.source_url
  return typeof u === 'string' && u.startsWith('http') ? u : null
}

const SCHEMA_SKIP_KEYS = new Set([
  'clinical_criteria',
  'clinical_criteria_en',
  'clinical_guidance',
  'clinical_guidance_en',
  'clinical_note',
  'clinical_note_en',
  'criteria',
  'definition',
  'definition_en',
  'definition_zh',
  'contraindications_zh',
  'contraindications_en',
  'indications_en',
  'domain',
  'domain_en',
  'specialty_zh',
  'specialty_en',
  'category_zh',
  'category_en',
  'dental_drug_class_zh',
  'dental_drug_class_en',
  'group',
  'citation_url',
  'source_url',
  'authority_source',
  'display_name_en',
  'label_en',
  'device_name',
  'generic_name_en',
])

const SCHEMA_KEY_LABELS: Record<string, [string, string]> = {
  severity: ['严重度', 'Severity'],
  risk_level: ['风险等级', 'Risk Level'],
  max_dose: ['最大剂量', 'Max Dose'],
  dosage: ['用法用量', 'Dosage'],
  route: ['给药途径', 'Route'],
  fda_class: ['FDA 器械分级', 'FDA Device Class'],
  device_class: ['器械分级', 'Device Class'],
  regulation_number: ['法规号', 'Regulation No.'],
  product_code: ['产品代码', 'Product Code'],
  icd_block: ['ICD 分组', 'ICD Block'],
  quadrant: ['象限', 'Quadrant'],
  arch: ['牙弓', 'Arch'],
  dentition: ['牙列', 'Dentition'],
  tooth_type: ['牙型', 'Tooth Type'],
  surface_count: ['牙面数', 'Surface Count'],
  contraindication_type: ['禁忌类型', 'Contraindication Type'],
  action_required: ['要求处置', 'Required Action'],
  grade: ['分级', 'Grade'],
  unit: ['单位', 'Unit'],
}

export function extractSchemaAttributes(
  item: DictionaryItem,
  locale: Locale = getLocale(),
): Array<{ key: string; label: string; value: string }> {
  const schema = item.attribute_schema || {}
  const entries: Array<{ key: string; label: string; value: string }> = []
  for (const [rawKey, rawVal] of Object.entries(schema)) {
    if (SCHEMA_SKIP_KEYS.has(rawKey)) continue
    if (rawVal === null || rawVal === undefined || rawVal === '') continue
    if (locale === 'en' && rawKey.endsWith('_zh')) {
      const enTwin = `${rawKey.slice(0, -3)}_en`
      if (schema[enTwin]) continue
    }
    if (locale !== 'en' && rawKey.endsWith('_en')) {
      const zhTwin = `${rawKey.slice(0, -3)}_zh`
      if (schema[zhTwin]) continue
    }

    let formattedVal = ''
    if (typeof rawVal === 'string') {
      formattedVal = rawVal.trim()
    } else if (typeof rawVal === 'number') {
      formattedVal = String(rawVal)
    } else if (typeof rawVal === 'boolean') {
      formattedVal = locale === 'en' ? (rawVal ? 'Yes' : 'No') : rawVal ? '是' : '否'
    } else if (Array.isArray(rawVal)) {
      const items = rawVal
        .map((v) => (typeof v === 'string' || typeof v === 'number' ? String(v).trim() : ''))
        .filter(Boolean)
      if (items.length === 0) continue
      formattedVal = items.join(locale === 'en' ? ', ' : '、')
    } else {
      continue
    }
    if (!formattedVal || formattedVal.length > 220) continue

    const mapped = SCHEMA_KEY_LABELS[rawKey]
    const label = mapped
      ? locale === 'en'
        ? mapped[1]
        : mapped[0]
      : locale === 'en'
        ? ensurePureEn(
            rawKey
              .replace(/_zh$|_en$/, '')
              .replace(/_/g, ' ')
              .replace(/\b\w/g, (c) => c.toUpperCase()),
          )
        : rawKey.replace(/_zh$|_en$/, '')

    const value = locale === 'en' ? localizeClinicalText(formattedVal, 'en') : formattedVal
    if (value) {
      entries.push({ key: rawKey, label, value })
    }
    if (entries.length >= 8) break
  }
  return entries
}

export function estimateOnlineChunks(content: string): number {
  const trimmed = content.trim()
  if (!trimmed) return 0
  const headings = trimmed.match(/^##[^\S\r\n]+\S[^\r\n]*/gm)
  if (headings && headings.length > 0) {
    const firstHeadingIdx = trimmed.search(/^##[^\S\r\n]+\S/m)
    const hasLead = firstHeadingIdx > 0 && trimmed.slice(0, firstHeadingIdx).trim().length > 0
    return headings.length + (hasLead ? 1 : 0)
  }
  return Math.max(1, Math.ceil(trimmed.length / 700))
}

// --- Merged from useKnowledgeAssetsPage.tsx ---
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

// --- Merged from KnowledgeDocDrawer.tsx ---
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

// --- Merged from PublishDocModal.tsx ---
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

// --- Merged from GoldenDictionaryTab.tsx ---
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

// --- Merged from KnowledgeSearchPane.tsx ---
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

// --- Merged from KnowledgeAssetsPage.tsx ---
export function KnowledgeAssetsPage(props: KnowledgeAssetsPageProps) {
  const { bi, isEn } = useI18n()
  const state = useKnowledgeAssetsPage(props)
  const { totalActiveChunks, dictTotal, activeTab, onTabChange } = state
  return (
    <div className="space-y-5 min-w-0">
      {/* 顶部标题与 macOS 分段控制器 */}
      <div className="flex flex-col xl:flex-row xl:items-center xl:justify-between gap-3 min-w-0">
        <div className="min-w-0">
          <h1 className="text-[20px] font-bold tracking-tight text-slate-900">
            {bi('权威医学知识库与黄金词典', 'Authoritative Clinical Knowledge Base & Golden Dictionary')}
          </h1>
          <p className="text-[14px] text-slate-600 mt-0.5">
            {isEn
              ? `Authoritative dental clinical guidelines, international implantology & orthodontics consensuses, FDA drug labels, and${dictTotal > 0 ? ' ' + dictTotal.toLocaleString() : ''} standardized golden medical dictionary terms`
              : `全中文口腔临床权威指南、种植与正畸国际共识、处方药说明书及${dictTotal > 0 ? ' ' + dictTotal.toLocaleString() + ' 条' : ''}标准黄金医学词典`}
          </p>
        </div>

        <div className="mac-segmented self-start shrink-0" role="tablist" aria-label={bi('知识与字典子视图', 'Knowledge & Dictionary Subviews')}>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'search'}
            data-active={activeTab === 'search'}
            onClick={() => onTabChange('search')}
            className="mac-segmented-item whitespace-nowrap"
          >
            <BookOpen className="h-4 w-4 shrink-0" />
            <span>
              {bi('临床知识库', 'Knowledge Base')}
              {totalActiveChunks > 0 ? ` (${totalActiveChunks})` : ''}
            </span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'dictionaries'}
            data-active={activeTab === 'dictionaries'}
            onClick={() => onTabChange('dictionaries')}
            className="mac-segmented-item whitespace-nowrap"
          >
            <Database className="h-4 w-4 shrink-0" />
            <span>
              {bi('黄金医学词典', 'Golden Dictionary')}
              {dictTotal > 0 ? ` (${dictTotal})` : ''}
            </span>
          </button>
        </div>
      </div>

      {/* ===================== 分段 1：临床知识库 ===================== */}
      <KnowledgeSearchPane state={state} />

      {/* ===================== 分段 2：黄金医学词典 ===================== */}
      <GoldenDictionaryTab state={state} />

      {/* 右侧抽屉：黄金词条权威依据与临床判读详情 */}
      <KnowledgeDocDrawer state={state} />

      {/* 右侧 vaul 抽屉：在线发布/热更新权威知识文档 */}
      <PublishDocModal state={state} />
    </div>
  )
}
