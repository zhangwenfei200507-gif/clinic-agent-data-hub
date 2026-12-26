import { getLocale, type Locale } from '../../../shared/i18n'
import {
  localizeCategoryLabel,
  localizeClinicalText,
  localizeDictionaryItem,
  localizeDictSystemLabel,
} from '../../../shared/i18nData'
import type { KnowledgeTab } from '../components/FloatingShell'
import type { DictionaryItem, OperatorSession } from '../types/api'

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
