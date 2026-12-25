import type { KnowledgeTab } from '../components/FloatingShell'
import type { DictionaryItem,OperatorSession } from '../types/api'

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

/** 黄金词典全中文体系名称与配色（严禁在主界面直接裸露英文编码体系名） */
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

export function getDictSystemLabel(rowOrCode: string | DictionaryItem): string {
  if (typeof rowOrCode === 'string') {
    return DICT_SYSTEM_META[rowOrCode]?.label || rowOrCode
  }
  return rowOrCode.code_system_label || DICT_SYSTEM_META[rowOrCode.code_system]?.label || rowOrCode.code_system
}

export function getDictSystemBadgeClass(codeSystem: string): string {
  return DICT_SYSTEM_META[codeSystem]?.badgeClass || 'bg-slate-100 text-slate-700 border-slate-200'
}

/** 优先展示对临床阅读友好的中文别名，避免把纯系统编号塞满主表格 */
export function getDisplayAliases(aliases: string[]): string[] {
  const cleaned = aliases.map((a) => a.trim()).filter(Boolean)
  const zhFirst = cleaned.filter((a) => /[\u4e00-\u9fff]/.test(a))
  if (zhFirst.length > 0) return zhFirst
  return cleaned.filter((a) => !/^[A-Z0-9_.:-]+$/.test(a)).slice(0, 4)
}

export function extractClinicalDetail(item: DictionaryItem): string {
  const s = item.attribute_schema || {}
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

export function extractDictDomain(item: DictionaryItem): string {
  const s = item.attribute_schema || {}
  const d = s.domain || s.specialty_zh || s.category_zh || s.dental_drug_class_zh || s.group
  return typeof d === 'string' ? d.trim() : ''
}

export function extractDictUrl(item: DictionaryItem): string | null {
  const s = item.attribute_schema || {}
  const u = s.citation_url || s.source_url
  return typeof u === 'string' && u.startsWith('http') ? u : null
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

