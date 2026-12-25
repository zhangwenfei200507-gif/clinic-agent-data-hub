import { BookOpen,Database } from 'lucide-react'
import { GoldenDictionaryTab } from './GoldenDictionaryTab'
import { type KnowledgeAssetsPageProps } from './KnowledgeAssetsFormat'
import { KnowledgeDocDrawer } from './KnowledgeDocDrawer'
import { KnowledgeSearchPane } from './KnowledgeSearchPane'
import { PublishDocModal } from './PublishDocModal'
import { useKnowledgeAssetsPage } from './useKnowledgeAssetsPage'

export function KnowledgeAssetsPage(props:KnowledgeAssetsPageProps) {
  const state=useKnowledgeAssetsPage(props)
  const {
    totalActiveChunks, dictTotal, activeTab, onTabChange
  }=state
  return (
    <div className="space-y-5 min-w-0">
      {/* 顶部标题与 macOS 分段控制器 */}
      <div className="flex flex-col xl:flex-row xl:items-center xl:justify-between gap-3 min-w-0">
        <div className="min-w-0">
          <h1 className="text-[20px] font-bold tracking-tight text-slate-900">权威医学知识库与黄金词典</h1>
          <p className="text-[14px] text-slate-600 mt-0.5">
            全中文口腔临床权威指南、种植与正畸国际共识、处方药说明书及{dictTotal > 0 ? ' ' + dictTotal.toLocaleString() + ' 条' : ''}标准黄金医学词典
          </p>
        </div>

        <div className="mac-segmented self-start" role="tablist" aria-label="知识与字典子视图">
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'search'}
            data-active={activeTab === 'search'}
            onClick={() => onTabChange('search')}
            className="mac-segmented-item"
          >
            <BookOpen className="h-4 w-4" />
            <span>临床知识库{totalActiveChunks > 0 ? ` (${totalActiveChunks})` : ''}</span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'dictionaries'}
            data-active={activeTab === 'dictionaries'}
            onClick={() => onTabChange('dictionaries')}
            className="mac-segmented-item"
          >
            <Database className="h-4 w-4" />
            <span>黄金医学词典{dictTotal > 0 ? ` (${dictTotal})` : ''}</span>
          </button>
        </div>
      </div>

      {/* ===================== 分段 1：临床知识库（全中文 + 清晰临床专科标签） ===================== */}
      <KnowledgeSearchPane state={state}/>

      {/* ===================== 分段 2：黄金医学词典（全中文体系名与中文词条） ===================== */}
      <GoldenDictionaryTab state={state}/>

      {/* 右侧抽屉：黄金词条权威依据与临床判读详情 */}
      <KnowledgeDocDrawer state={state}/>

      {/* 右侧 vaul 抽屉：在线发布/热更新权威知识文档 */}
      <PublishDocModal state={state}/>
    </div>
  )
}
