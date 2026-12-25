import { type ReactNode } from 'react'
import { Activity, BookOpen, Command as CommandIcon, FlaskConical, Moon, RefreshCw, RotateCw, ShieldCheck, Sparkles, Sun, UserCircle2, Users, Wifi, WifiOff } from 'lucide-react'
import { useHubTheme } from '../lib/utils'
import { cn } from '../lib/utils'
import type { HealthResponse, OperatorSession } from '../types/api'
import type { StaffSessionUser } from '../types/api'

const STAFF_ROLE_ZH: Record<string, string> = {
  ADMIN: '管理员',
  DOCTOR: '执业医师',
  NURSE: '护师',
  CONSULTANT: '口腔咨询',
  FRONT_DESK: '前台',
  IMAGING: '影像岗',
  SYSTEM: '系统',
}

interface FloatingShellProps {
  activePage: NavPage
  onSelectPage: (page: NavPage) => void
  health: HealthResponse | null
  serviceDegraded: boolean
  session: OperatorSession
  staffUser?: StaffSessionUser | null
  diagnosticsEnabled?: boolean
  syncing: boolean
  refreshing: boolean
  onOpenSpotlight: () => void
  onOpenDiagnostics?: () => void
  onTriggerSync: () => void
  onRefresh: () => void
  onOpenSettings: () => void
  children: ReactNode
}

const NAV_ITEMS: { id: Exclude<NavPage, 'diagnostics' | 'staff'>; label: string; shortLabel: string; icon: typeof Activity }[] = [
  { id: 'workbench', label: '主控工作台', shortLabel: '工作台', icon: Activity },
  { id: 'patients', label: '患者档案', shortLabel: '患者', icon: Users },
  { id: 'knowledge', label: '知识与字典', shortLabel: '知识库', icon: BookOpen },
  { id: 'review', label: '清洗记录', shortLabel: '清洗', icon: ShieldCheck },
]

export function FloatingShell({
  activePage,
  onSelectPage,
  health,
  serviceDegraded,
  session,
  staffUser,
  diagnosticsEnabled = false,
  syncing,
  refreshing,
  onOpenSpotlight,
  onOpenDiagnostics,
  onTriggerSync,
  onRefresh,
  onOpenSettings,
  children,
}: FloatingShellProps) {
  const [theme, setTheme] = useHubTheme()

  const isOnline = health?.status === 'ok' && !serviceDegraded

  return (
    <div className="min-h-screen flex flex-col overflow-x-clip">
      {/* 顶部浮动玻璃指令栏（macOS 顶栏风格） */}
      <header className="sticky top-0 z-30 px-3 sm:px-6 pt-3">
        <div className="mac-glass mx-auto max-w-[1460px] rounded-2xl px-3 sm:px-4 py-2.5 flex items-center justify-between gap-2 sm:gap-3 min-w-0">
          {/* 左侧：品牌标识与实时服务健康（精简清爽，移除冗余技术参数小字） */}
          <div className="flex items-center gap-2.5 sm:gap-3 min-w-0 md:shrink-0">
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-gradient-to-br from-[#0D9488] to-[#0F766E] text-white shadow-sm">
              <Sparkles className="h-5 w-5" />
            </div>
            <div className="flex items-center gap-2 min-w-0">
              <span className="text-[15px] font-bold tracking-tight text-slate-900 truncate md:whitespace-nowrap">
                口腔医疗 Agent 数据中台
              </span>
              <span
                className={cn(
                  'hidden sm:inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-[12px] font-semibold border whitespace-nowrap shrink-0',
                  isOnline
                    ? 'bg-[#ECFDF5] text-[#047857] border-[#A7F3D0]'
                    : 'bg-[#FEF2F2] text-[#DC2626] border-[#FCA5A5]',
                )}
              >
                {isOnline ? <Wifi className="h-3.5 w-3.5" /> : <WifiOff className="h-3.5 w-3.5" />}
                <span>{!health && !serviceDegraded ? '连接中' : isOnline ? '网关在线' : serviceDegraded && health?.status === 'ok' ? '部分异常' : '连接异常'}</span>
              </span>
            </div>
          </div>

          {/* 中间：全局搜索触发条 */}
          <button
            type="button"
            onClick={onOpenSpotlight}
            className="hidden lg:flex flex-1 min-w-0 max-w-[400px] items-center justify-between gap-3 rounded-xl border border-slate-200/90 bg-slate-50/90 px-3.5 py-2 text-[14px] text-slate-600 hover:bg-white hover:border-[#0D9488]/50 hover:text-slate-900 transition-colors cursor-pointer"
          >
            <span className="flex items-center gap-2 truncate">
              <CommandIcon className="h-4 w-4 text-[#0D9488] shrink-0" />
              <span className="truncate">搜索患者、临床指南、词典…</span>
            </span>
            <span className="inline-flex items-center gap-1 shrink-0">
              <span className="kbd-key">⌘</span>
              <span className="kbd-key">K</span>
            </span>
          </button>

          {/* 右侧：全部 100% 真实操作按钮 */}
          <div className="flex items-center gap-1.5 sm:gap-2 shrink-0">
            {/* 暗夜中控 / 医疗亮白 双主题一键切换器 */}
            <div
              role="group"
              aria-label="界面主题切换"
              className="hidden sm:inline-flex items-center rounded-xl border border-slate-200 bg-slate-50/90 p-0.5 shrink-0"
            >
              <button
                type="button"
                aria-pressed={theme === 'dark'}
                onClick={() => setTheme('dark')}
                className={cn(
                  'inline-flex items-center gap-1 rounded-lg px-2 py-1 text-[12px] font-semibold transition-colors cursor-pointer',
                  theme === 'dark'
                    ? 'bg-[#0D9488] text-white shadow-xs'
                    : 'text-slate-600 hover:text-slate-900',
                )}
                title="切换暗夜中控模式"
              >
                <Moon className="h-3.5 w-3.5" />
                <span className="hidden xl:inline">暗夜中控</span>
              </button>
              <button
                type="button"
                aria-pressed={theme === 'light'}
                onClick={() => setTheme('light')}
                className={cn(
                  'inline-flex items-center gap-1 rounded-lg px-2 py-1 text-[12px] font-semibold transition-colors cursor-pointer',
                  theme === 'light'
                    ? 'bg-[#0D9488] text-white shadow-xs'
                    : 'text-slate-600 hover:text-slate-900',
                )}
                title="切换医疗亮白模式"
              >
                <Sun className="h-3.5 w-3.5" />
                <span className="hidden xl:inline">医疗亮白</span>
              </button>
            </div>

            <button
              type="button"
              onClick={onOpenSpotlight}
              className="lg:hidden mac-spring-btn inline-flex h-9 w-9 items-center justify-center rounded-xl border border-slate-200 bg-white text-slate-700 cursor-pointer shrink-0"
              aria-label="打开全局搜索"
            >
              <CommandIcon className="h-4 w-4" />
            </button>

            <button
              type="button"
              onClick={onTriggerSync}
              disabled={syncing || session.operatorRole !== 'ADMIN'}
              title={session.operatorRole !== 'ADMIN' ? '仅 ADMIN 角色可触发增量水位线同步' : '手动执行增量同步周期'}
              className={cn(
                'mac-spring-btn inline-flex items-center gap-1.5 rounded-xl px-2.5 sm:px-3 py-2 text-[13px] font-semibold border whitespace-nowrap shrink-0 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed',
                'bg-white border-slate-200 text-slate-800 hover:border-[#0D9488] hover:text-[#0F766E]',
              )}
            >
              <RefreshCw className={cn('h-4 w-4 text-[#0D9488] shrink-0', syncing && 'animate-spin')} />
              <span className="hidden sm:inline">{syncing ? '同步中…' : '增量同步'}</span>
            </button>

            <button
              type="button"
              onClick={onRefresh}
              disabled={refreshing}
              className="mac-spring-btn inline-flex h-9 w-9 items-center justify-center rounded-xl border border-slate-200 bg-white text-slate-700 hover:border-slate-300 hover:text-slate-900 cursor-pointer shrink-0"
              aria-label="刷新实时数据"
              title="刷新实时数据"
            >
              <RotateCw className={cn('h-4 w-4', refreshing && 'animate-spin')} />
            </button>

            {diagnosticsEnabled && onOpenDiagnostics && activePage !== 'diagnostics' && (
              <button
                type="button"
                onClick={onOpenDiagnostics}
                className="mac-spring-btn hidden md:inline-flex items-center gap-1.5 rounded-xl border border-[#0F766E]/35 bg-[#ECFDF5] px-3 py-2 text-[13px] font-semibold text-[#0F766E] hover:bg-[#D1FAE5] whitespace-nowrap shrink-0 cursor-pointer"
                title="进入管理员隔离测试与诊断工作台"
              >
                <FlaskConical className="h-4 w-4 shrink-0" />
                <span>测试与诊断</span>
              </button>
            )}

            <button
              type="button"
              onClick={onOpenSettings}
              className="mac-spring-btn inline-flex items-center gap-1.5 sm:gap-2 rounded-xl border border-slate-200 bg-white px-2.5 sm:px-3 py-2 text-[13px] font-semibold text-slate-800 hover:border-[#0D9488] whitespace-nowrap shrink-0 cursor-pointer"
              title="我的账号与安全设置"
            >
              <UserCircle2 className="h-4 w-4 text-[#0D9488] shrink-0" />
              <span className="hidden sm:inline-block max-w-[20vw] truncate text-[13px]">
                {staffUser
                  ? `${staffUser.display_name?.split('（')[0] || staffUser.employee_no} · ${STAFF_ROLE_ZH[staffUser.role] || staffUser.role}`
                  : STAFF_ROLE_ZH[session.operatorRole] || session.operatorRole}
              </span>
            </button>
          </div>
        </div>
      </header>

      {/* 主区域：左侧 macOS 浮动细导航轨 + 右侧主内容 */}
      <div className="mx-auto flex w-full max-w-[1460px] flex-1 gap-5 px-3 sm:px-6 pt-5 pb-24 md:pb-8 min-w-0">
        {/* 桌面左侧浮动细导航轨 */}
        <aside className="hidden md:flex flex-col shrink-0">
          <nav
            aria-label="主导航"
            className="mac-glass sticky top-[86px] flex flex-col items-center gap-2 rounded-2xl p-2.5 w-[72px]"
          >
            {NAV_ITEMS.map((item) => {
              const Icon = item.icon
              const active = activePage === item.id
              return (
                <button
                  key={item.id}
                  type="button"
                  title={item.label} onClick={() => onSelectPage(item.id)}
                  aria-current={active ? 'page' : undefined}
                  className={cn(
                    'group relative mac-spring-btn flex flex-col items-center justify-center w-14 h-14 rounded-xl cursor-pointer',
                    active
                      ? 'bg-[#0D9488] text-white shadow-md shadow-[#0D9488]/25'
                      : 'text-slate-600 hover:bg-slate-100/90 hover:text-slate-900',
                  )}
                >
                  <Icon className="h-5 w-5" />
                  <span className="mt-1 text-[11px] font-semibold leading-none">{item.shortLabel}</span>
                </button>
              )
            })}
          </nav>
        </aside>

        {/* 主视图内容区 */}
        <main className="flex-1 min-w-0">{children}</main>
      </div>

      {/* 移动端 (<768px) macOS 底部浮动 Dock（4 项业务主导航等分，390px 零越界） */}
      <nav
        aria-label="移动端底部导航"
        className="md:hidden fixed bottom-3 left-2 right-2 z-40 mx-auto max-w-[420px] mac-glass-floating rounded-2xl p-1.5 grid grid-cols-4 gap-1"
      >
        {NAV_ITEMS.map((item) => {
          const Icon = item.icon
          const active = activePage === item.id
          return (
            <button
              key={item.id}
              type="button"
              title={item.label} onClick={() => onSelectPage(item.id)}
              aria-current={active ? 'page' : undefined}
              className={cn(
                'relative mac-spring-btn flex flex-col items-center justify-center gap-0.5 rounded-xl px-1.5 py-2 min-h-[48px] text-[12px] font-semibold whitespace-nowrap cursor-pointer min-w-0',
                active ? 'bg-[#0F766E] text-white shadow-sm' : 'text-slate-700 hover:bg-slate-100',
              )}
            >
              <Icon className="h-4 w-4 shrink-0" />
              <span className="truncate">{item.shortLabel}</span>
            </button>
          )
        })}
      </nav>
    </div>
  )
}


import { useEffect, useState } from 'react'
import { Command } from 'cmdk'
import { Search, ShieldAlert, UserCheck, X } from 'lucide-react'
import { api } from '../lib/api'
import type { DictionaryItem, PatientDirectoryItem } from '../types/api'
import type { DiagnosticsTab } from '../types/api'

export type NavPage = 'workbench' | 'patients' | 'knowledge' | 'review' | 'diagnostics' | 'staff'
export type KnowledgeTab = 'search' | 'dictionaries'
export type ReviewTab = 'conflicts' | 'drafts'

interface SpotlightCommandProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  session: OperatorSession
  diagnosticsEnabled: boolean
  onNavigate: (
    page: NavPage,
    subTab?: KnowledgeTab | ReviewTab | DiagnosticsTab,
    payload?: { query?: string; traceId?: string; patientId?: string },
  ) => void
  onTriggerSync: () => void
  onOpenSettings: () => void
}

export function SpotlightCommand({
  open,
  onOpenChange,
  session,
  diagnosticsEnabled,
  onNavigate,
  onTriggerSync,
  onOpenSettings,
}: SpotlightCommandProps) {
  const [search, setSearch] = useState('')
  const [patients, setPatients] = useState<PatientDirectoryItem[]>([])
  const [dictMatches, setDictMatches] = useState<DictionaryItem[]>([])
  const [searchResult,setSearchResult]=useState<Awaited<ReturnType<typeof api.search>>>()
  const [searchingDict, setSearchingDict] = useState(false)

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        onOpenChange(!open)
      } else if (e.key === 'Escape' && open) {
        onOpenChange(false)
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [open, onOpenChange])

  useEffect(() => {
    setPatients([])
    setSearchResult(undefined)
    setDictMatches([])
    setSearchingDict(false)
    if (!open) {
      setSearch('')
      setDictMatches([])
      return
    }
    const kw = search.trim()
    if (kw.length < 2) {
      setDictMatches([])
      return
    }
    let cancelled = false
    const timer = window.setTimeout(async () => {
      setSearchingDict(true)
      try {
        const result = await api.search(session,kw)
        if(!cancelled){
          setDictMatches(result.dictionary)
          setPatients(result.patients)
          setSearchResult(result)
        }
      } catch {
        if (!cancelled) setDictMatches([])
      } finally {
        if (!cancelled) setSearchingDict(false)
      }
    }, 220)
    return () => {
      cancelled = true
      window.clearTimeout(timer)
    }
  }, [open, search, session])

  if (!open) return null

  const closeAnd = (fn: () => void) => {
    onOpenChange(false)
    fn()
  }

  const trimmed = search.trim()
  const looksLikeTrace = /^[0-9a-f-]{6,}$/i.test(trimmed)

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center bg-slate-900/35 backdrop-blur-xs pt-[12vh] px-4"
      role="dialog"
      aria-modal="true"
      aria-label="Spotlight 全局指令面板"
      onClick={() => onOpenChange(false)}
    >
      <div
        className="mac-glass-floating w-full max-w-[640px] rounded-2xl overflow-hidden animate-in fade-in zoom-in-95 duration-150"
        onClick={(e) => e.stopPropagation()}
      >
        <Command label="Spotlight 全局搜索" shouldFilter={false}>
          <div className="flex items-center gap-3 border-b border-slate-200/90 px-4 py-3.5 bg-white/80">
            <Search className="h-5 w-5 text-[#0D9488] shrink-0" />
            <Command.Input
              value={search}
              onValueChange={setSearch}
              placeholder="搜索患者编号、姓名、口腔术语或快捷指令…"
              className="w-full bg-transparent text-[15px] text-slate-900 placeholder:text-slate-500 focus:outline-none"
              autoFocus
            />
            <button
              type="button"
              onClick={() => onOpenChange(false)}
              className="rounded-lg p-1.5 text-slate-500 hover:bg-slate-100 hover:text-slate-900 cursor-pointer"
              aria-label="关闭全局搜索"
            >
              <X className="h-4 w-4" />
            </button>
          </div>

          <Command.List className="max-h-[420px] overflow-y-auto p-2.5 space-y-2 bg-white/95">
            {searchResult?.hint && <p className="px-3 py-2 text-sm text-slate-600">{searchResult.hint}</p>}
            {searchResult?.knowledge.map((doc,i)=><Command.Item key={i} value={'doc-'+i} className="cursor-pointer px-3 py-2 text-sm aria-selected:bg-teal-50" onSelect={()=>closeAnd(()=>onNavigate('knowledge','search',{query:trimmed}))}>知识 · {doc.doc_title}</Command.Item>)}
            {searchResult?.cleaning.map(item=><Command.Item key={item.event_id} value={item.event_id} className="cursor-pointer px-3 py-2 text-sm aria-selected:bg-teal-50" onSelect={()=>closeAnd(()=>location.assign('/?page=review&event_id='+item.event_id))}>清洗记录 · {item.encounter_date} · {item.event_id.slice(0,8)}</Command.Item>)}
            {trimmed.length >= 2 && (
              <Command.Group heading="即时真检索（直连中台网关）" className="text-[12px] font-semibold text-slate-500 px-2 py-1">
                <Command.Item
                  value={`semantic-${trimmed}`}
                  onSelect={() => closeAnd(() => onNavigate('knowledge', 'search', { query: trimmed }))}
                  className="mt-1 flex items-center justify-between gap-3 rounded-xl px-3 py-2.5 text-[14px] text-slate-900 cursor-pointer aria-selected:bg-[#0D9488]/10 aria-selected:text-[#0F766E]"
                >
                  <span className="flex items-center gap-2.5">
                    <Sparkles className="h-4 w-4 text-[#0D9488]" />
                    <span>
                      真语义检索知识库：<strong className="font-semibold">“{trimmed}”</strong>
                    </span>
                  </span>
                  <span className="text-[12px] text-slate-500">语义检索</span>
                </Command.Item>

                {patients.map(p => <Command.Item key={p.patient_uuid} value={'patient-' + p.patient_uuid}
                  className="flex cursor-pointer gap-3 rounded-xl px-3 py-3 text-sm aria-selected:bg-teal-500/15"
                  onSelect={() => closeAnd(() => onNavigate('patients', undefined, {patientId:p.patient_uuid}))}>
                  <UserCheck size={17}/>患者 · {p.display_label} {p.stable_code !== p.display_label && p.stable_code}
                </Command.Item>)}
                {looksLikeTrace && (
                  <Command.Item
                    value={`trace-${trimmed}`}
                    onSelect={() => closeAnd(() => onNavigate('workbench', undefined, { traceId: trimmed }))}
                    className="flex items-center justify-between gap-3 rounded-xl px-3 py-2.5 text-[14px] text-slate-900 cursor-pointer aria-selected:bg-[#0D9488]/10 aria-selected:text-[#0F766E]"
                  >
                    <span className="flex items-center gap-2.5">
                      <Activity className="h-4 w-4 text-[#0369A1]" />
                      <span>
                        按 trace_id 过滤调用轨迹：<code className="font-mono text-[13px]">{trimmed}</code>
                      </span>
                    </span>
                    <span className="text-[12px] text-slate-500">主控工作台</span>
                  </Command.Item>
                )}

                {searchingDict && (
                  <div className="px-3 py-2 text-[13px] text-slate-500">正在检索黄金医学词典…</div>
                )}
                {dictMatches.map((item) => (
                  <Command.Item
                    key={`${item.code_system}-${item.code_value}`}
                    value={`dict-${item.code_system}-${item.code_value}`}
                    onSelect={() => closeAnd(() => onNavigate('knowledge', 'dictionaries', { query: item.display_name_zh }))}
                    className="flex items-center justify-between gap-3 rounded-xl px-3 py-2 text-[14px] text-slate-900 cursor-pointer aria-selected:bg-[#0D9488]/10"
                  >
                    <span className="flex items-center gap-2.5 min-w-0">
                      <BookOpen className="h-4 w-4 text-[#0D9488] shrink-0" />
                      <span className="truncate font-medium">{item.display_name_zh}</span>
                    </span>
                    <span className="text-[12px] text-slate-500 shrink-0">
                      {item.code_system_label || item.code_system}
                    </span>
                  </Command.Item>
                ))}
              </Command.Group>
            )}

            <Command.Group heading="视图快速切换" className="text-[12px] font-semibold text-slate-500 px-2 py-1">
              <Command.Item
                value="nav-workbench"
                onSelect={() => closeAnd(() => onNavigate('workbench'))}
                className="mt-1 flex items-center justify-between rounded-xl px-3 py-2.5 text-[14px] text-slate-900 cursor-pointer aria-selected:bg-[#0D9488]/10"
              >
                <span className="flex items-center gap-2.5">
                  <Activity className="h-4 w-4 text-[#0D9488]" />
                  <span>主控工作台 · Agent 调用监控与凭证</span>
                </span>
                <span className="kbd-key">1</span>
              </Command.Item>
              <Command.Item
                value="nav-patients"
                onSelect={() => closeAnd(() => onNavigate('patients'))}
                className="flex items-center justify-between rounded-xl px-3 py-2.5 text-[14px] text-slate-900 cursor-pointer aria-selected:bg-[#0D9488]/10"
              >
                <span className="flex items-center gap-2.5">
                  <Users className="h-4 w-4 text-[#0D9488]" />
                  <span>患者档案 · 授权身份查找与临床详情</span>
                </span>
                <span className="kbd-key">2</span>
              </Command.Item>
              <Command.Item
                value="nav-knowledge"
                onSelect={() => closeAnd(() => onNavigate('knowledge', 'search'))}
                className="flex items-center justify-between rounded-xl px-3 py-2.5 text-[14px] text-slate-900 cursor-pointer aria-selected:bg-[#0D9488]/10"
              >
                <span className="flex items-center gap-2.5">
                  <BookOpen className="h-4 w-4 text-[#0369A1]" />
                  <span>知识与字典 · 真语义检索 / 文档版本 / 黄金词典</span>
                </span>
                <span className="kbd-key">3</span>
              </Command.Item>
              <Command.Item
                value="nav-review"
                onSelect={() => closeAnd(() => onNavigate('review'))}
                className="flex items-center justify-between rounded-xl px-3 py-2.5 text-[14px] text-slate-900 cursor-pointer aria-selected:bg-[#0D9488]/10"
              >
                <span className="flex items-center gap-2.5">
                  <Sparkles className="h-4 w-4 text-[#0D9488]" />
                  <span>Agent 自动清洗记录 · 入库 / 自述 / 隔离 / 去重证据</span>
                </span>
                <span className="kbd-key">4</span>
              </Command.Item>
              {session.operatorRole === 'ADMIN' && (
                <Command.Item
                  value="nav-staff"
                  onSelect={() => closeAnd(() => onNavigate('staff'))}
                  className="flex items-center justify-between rounded-xl px-3 py-2.5 text-[14px] text-slate-900 cursor-pointer aria-selected:bg-[#0D9488]/10"
                >
                  <span className="flex items-center gap-2.5">
                    <UserCheck className="h-4 w-4 text-[#0D9488]" />
                    <span>员工管理 · 工号预建 / 一次性开通码 / 停用与会话吊销</span>
                  </span>
                  <span className="text-[12px] text-[#0F766E] font-medium">ADMIN</span>
                </Command.Item>
              )}
              {diagnosticsEnabled && (
                <Command.Item
                  value="nav-diagnostics"
                  onSelect={() => closeAnd(() => onNavigate('diagnostics', 'agent'))}
                  className="flex items-center justify-between rounded-xl px-3 py-2.5 text-[14px] text-slate-900 cursor-pointer aria-selected:bg-[#0D9488]/10"
                >
                  <span className="flex items-center gap-2.5">
                    <FlaskConical className="h-4 w-4 text-[#0F766E]" />
                    <span>测试与诊断 · Agent 诊断 / 清洗预演 / MCP 接入</span>
                  </span>
                  <span className="text-[12px] text-[#0F766E] font-medium">管理员沙箱</span>
                </Command.Item>
              )}
            </Command.Group>

            <Command.Group heading="中台快捷操作" className="text-[12px] font-semibold text-slate-500 px-2 py-1">
              <Command.Item
                value="act-sync"
                onSelect={() => closeAnd(onTriggerSync)}
                className="mt-1 flex items-center justify-between rounded-xl px-3 py-2.5 text-[14px] text-slate-900 cursor-pointer aria-selected:bg-[#0D9488]/10"
              >
                <span className="flex items-center gap-2.5">
                  <RefreshCw className="h-4 w-4 text-[#0D9488]" />
                  <span>立即执行一轮增量水位线同步</span>
                </span>
                <span className="text-[12px] text-slate-500">ADMIN</span>
              </Command.Item>
              <Command.Item
                value="act-refusal-test"
                onSelect={() => closeAnd(() => onNavigate('knowledge', 'search', { query: '潘多拉星球量子磁悬浮生物芯片协议' }))}
                className="flex items-center justify-between rounded-xl px-3 py-2.5 text-[14px] text-slate-900 cursor-pointer aria-selected:bg-[#0D9488]/10"
              >
                <span className="flex items-center gap-2.5">
                  <ShieldAlert className="h-4 w-4 text-[#DC2626]" />
                  <span>一键试测虚构医学名词拒答防幻觉（STRICT_REFUSAL）</span>
                </span>
              </Command.Item>
              <Command.Item
                value="act-session"
                onSelect={() => closeAnd(onOpenSettings)}
                className="flex items-center justify-between rounded-xl px-3 py-2.5 text-[14px] text-slate-900 cursor-pointer aria-selected:bg-[#0D9488]/10"
              >
                <span className="flex items-center gap-2.5">
                  <UserCheck className="h-4 w-4 text-slate-700" />
                  <span>我的账号与安全设置（查看工号 / 修改密码 / 退出登录）</span>
                </span>
              </Command.Item>
            </Command.Group>
          </Command.List>

          <div className="flex items-center justify-between border-t border-slate-200/80 bg-slate-50/90 px-4 py-2 text-[12px] text-slate-600">
            <div className="flex items-center gap-3">
              <span className="inline-flex items-center gap-1">
                <span className="kbd-key">↑</span>
                <span className="kbd-key">↓</span> 选择
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="kbd-key">↵</span> 执行
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="kbd-key">Esc</span> 关闭
              </span>
            </div>
            <span>口腔医疗 Agent 数据中台</span>
          </div>
        </Command>
      </div>
    </div>
  )
}
