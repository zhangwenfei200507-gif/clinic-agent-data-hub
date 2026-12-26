import { BookOpen, Database } from 'lucide-react'
import { useI18n } from '../../../shared/i18n'
import { GoldenDictionaryTab } from './GoldenDictionaryTab'
import { type KnowledgeAssetsPageProps } from './KnowledgeAssetsFormat'
import { KnowledgeDocDrawer } from './KnowledgeDocDrawer'
import { KnowledgeSearchPane } from './KnowledgeSearchPane'
import { PublishDocModal } from './PublishDocModal'
import { useKnowledgeAssetsPage } from './useKnowledgeAssetsPage'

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
