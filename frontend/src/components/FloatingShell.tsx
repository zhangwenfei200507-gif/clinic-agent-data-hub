import { type ReactNode, useEffect, useState } from 'react'
import { Command } from 'cmdk'
import { Activity, BookOpen, Command as CommandIcon, FlaskConical, Moon, RefreshCw, RotateCw, Search, ShieldAlert, ShieldCheck, Sparkles, Sun, UserCheck, UserCircle2, Users, Wifi, WifiOff, X, Building2, KeyRound, LogOut, UserCog } from 'lucide-react'
import { useI18n } from '../../../shared/i18n'
import { localizeClinicalText, localizeDictionaryItem, localizeKnowledgeMeta, localizePersonName, localizeBranchName } from '../../../shared/i18nData'
import { LanguageSwitch } from '../../../shared/LanguageSwitch'
import { api, ApiError, getLatestRateLimit, subscribeRateLimit } from '../lib/api'
import { cn, useHubTheme } from '../lib/utils'
import type { DiagnosticsTab, DictionaryItem, HealthResponse, OperatorSession, PatientDirectoryItem, StaffSessionUser, RateLimitInfo } from '../types/api'
import { Drawer } from 'vaul'
import { toast } from 'sonner'
import { getRoleLabel } from '../../../shared/i18nData'

// --- Merged from FloatingShell.tsx ---
const STAFF_ROLE_ZH: Record<string, string> = {
  ADMIN: '管理员',
  DOCTOR: '执业医师',
  NURSE: '护师',
  CONSULTANT: '口腔咨询',
  FRONT_DESK: '前台',
  IMAGING: '影像岗',
  SYSTEM: '系统',
}

const STAFF_ROLE_EN: Record<string, string> = {
  ADMIN: 'Admin',
  DOCTOR: 'Dentist',
  NURSE: 'Nurse',
  CONSULTANT: 'Consultant',
  FRONT_DESK: 'Front Desk',
  IMAGING: 'Imaging',
  SYSTEM: 'System',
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
  const { locale, bi } = useI18n()

  const navItems: { id: Exclude<NavPage, 'diagnostics' | 'staff'>; label: string; shortLabel: string; icon: typeof Activity }[] = [
    { id: 'workbench', label: bi('主控工作台', 'Workbench'), shortLabel: bi('工作台', 'Hub'), icon: Activity },
    { id: 'patients', label: bi('患者档案', 'Patients'), shortLabel: bi('患者', 'Patients'), icon: Users },
    { id: 'knowledge', label: bi('知识与字典', 'Knowledge & Dict'), shortLabel: bi('知识库', 'KB'), icon: BookOpen },
    { id: 'review', label: bi('清洗记录', 'Auto-Cleaning'), shortLabel: bi('清洗', 'Cleaning'), icon: ShieldCheck },
  ]

  const roleLabels = locale === 'en' ? STAFF_ROLE_EN : STAFF_ROLE_ZH
  const isOnline = health?.status === 'ok' && !serviceDegraded

  return (
    <div className="min-h-screen flex flex-col overflow-x-clip">
      {/* 顶部浮动玻璃指令栏（macOS 顶栏风格） */}
      <header className="sticky top-0 z-30 px-3 sm:px-6 pt-3">
        <div className="mac-glass mx-auto max-w-[1460px] rounded-2xl px-3 sm:px-4 py-2.5 flex items-center justify-between gap-2 sm:gap-3 min-w-0">
          {/* 左侧：品牌标识与实时服务健康 */}
          <div className="flex items-center gap-2.5 sm:gap-3 min-w-0 md:shrink-0">
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-gradient-to-br from-[#0D9488] to-[#0F766E] text-white shadow-sm">
              <Sparkles className="h-5 w-5" />
            </div>
            <div className="flex items-center gap-2 min-w-0">
              <span className="text-[15px] font-bold tracking-tight text-slate-900 truncate md:whitespace-nowrap">
                {bi('口腔医疗 Agent 数据中台', 'Clinic Agent Data Hub')}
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
                <span>
                  {!health && !serviceDegraded
                    ? bi('连接中', 'Connecting')
                    : isOnline
                      ? bi('网关在线', 'Online')
                      : serviceDegraded && health?.status === 'ok'
                        ? bi('部分异常', 'Degraded')
                        : bi('连接异常', 'Offline')}
                </span>
              </span>
            </div>
          </div>

          {/* 中间：全局搜索触发条 */}
          <button
            type="button"
            onClick={onOpenSpotlight}
            className="hidden lg:flex flex-1 min-w-0 max-w-[360px] items-center justify-between gap-3 rounded-xl border border-slate-200/90 bg-slate-50/90 px-3.5 py-2 text-[14px] text-slate-600 hover:bg-white hover:border-[#0D9488]/50 hover:text-slate-900 transition-colors cursor-pointer"
          >
            <span className="flex items-center gap-2 truncate">
              <CommandIcon className="h-4 w-4 text-[#0D9488] shrink-0" />
              <span className="truncate">{bi('搜索患者、临床指南、词典…', 'Search patients, guidelines, terms…')}</span>
            </span>
            <span className="inline-flex items-center gap-1 shrink-0">
              <span className="kbd-key">⌘</span>
              <span className="kbd-key">K</span>
            </span>
          </button>

          {/* 右侧：语言切换 + 主题切换 + 操作按钮 */}
          <div className="flex items-center gap-1.5 sm:gap-2 shrink-0">
            <LanguageSwitch variant="hub" />

            {/* 暗夜中控 / 医疗亮白 双主题一键切换器 */}
            <div
              role="group"
              aria-label={bi('界面主题切换', 'Color Theme Switch')}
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
                title={bi('切换暗夜中控模式', 'Switch to Dark Mode')}
              >
                <Moon className="h-3.5 w-3.5" />
                <span className="hidden xl:inline">{bi('暗夜中控', 'Dark')}</span>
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
                title={bi('切换医疗亮白模式', 'Switch to Clinical Light Mode')}
              >
                <Sun className="h-3.5 w-3.5" />
                <span className="hidden xl:inline">{bi('医疗亮白', 'Light')}</span>
              </button>
            </div>

            <button
              type="button"
              onClick={onOpenSpotlight}
              className="lg:hidden mac-spring-btn inline-flex h-9 w-9 items-center justify-center rounded-xl border border-slate-200 bg-white text-slate-700 cursor-pointer shrink-0"
              aria-label={bi('打开全局搜索', 'Open Global Search')}
            >
              <CommandIcon className="h-4 w-4" />
            </button>

            <button
              type="button"
              onClick={onTriggerSync}
              disabled={syncing || session.operatorRole !== 'ADMIN'}
              title={
                session.operatorRole !== 'ADMIN'
                  ? bi('仅 ADMIN 角色可触发增量水位线同步', 'Admin role required to trigger incremental sync')
                  : bi('手动执行增量同步周期', 'Run incremental watermark sync cycle')
              }
              className={cn(
                'mac-spring-btn inline-flex items-center gap-1.5 rounded-xl px-2.5 sm:px-3 py-2 text-[13px] font-semibold border whitespace-nowrap shrink-0 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed',
                'bg-white border-slate-200 text-slate-800 hover:border-[#0D9488] hover:text-[#0F766E]',
              )}
            >
              <RefreshCw className={cn('h-4 w-4 text-[#0D9488] shrink-0', syncing && 'animate-spin')} />
              <span className="hidden sm:inline">{syncing ? bi('同步中…', 'Syncing…') : bi('增量同步', 'Sync')}</span>
            </button>

            <button
              type="button"
              onClick={onRefresh}
              disabled={refreshing}
              className="mac-spring-btn inline-flex h-9 w-9 items-center justify-center rounded-xl border border-slate-200 bg-white text-slate-700 hover:border-slate-300 hover:text-slate-900 cursor-pointer shrink-0"
              aria-label={bi('刷新实时数据', 'Refresh Live Data')}
              title={bi('刷新实时数据', 'Refresh Live Data')}
            >
              <RotateCw className={cn('h-4 w-4', refreshing && 'animate-spin')} />
            </button>

            {diagnosticsEnabled && onOpenDiagnostics && activePage !== 'diagnostics' && (
              <button
                type="button"
                onClick={onOpenDiagnostics}
                className="mac-spring-btn hidden md:inline-flex items-center gap-1.5 rounded-xl border border-[#0F766E]/35 bg-[#ECFDF5] px-3 py-2 text-[13px] font-semibold text-[#0F766E] hover:bg-[#D1FAE5] whitespace-nowrap shrink-0 cursor-pointer"
                title={bi('进入管理员隔离测试与诊断工作台', 'Open Isolated Diagnostics Sandbox')}
              >
                <FlaskConical className="h-4 w-4 shrink-0" />
                <span>{bi('测试与诊断', 'Diagnostics')}</span>
              </button>
            )}

            <button
              type="button"
              onClick={onOpenSettings}
              className="mac-spring-btn inline-flex items-center gap-1.5 sm:gap-2 rounded-xl border border-slate-200 bg-white px-2.5 sm:px-3 py-2 text-[13px] font-semibold text-slate-800 hover:border-[#0D9488] whitespace-nowrap shrink-0 cursor-pointer"
              title={bi('我的账号与安全设置', 'Account & Security Settings')}
            >
              <UserCircle2 className="h-4 w-4 text-[#0D9488] shrink-0" />
              <span className="hidden sm:inline-block max-w-[20vw] truncate text-[13px]">
                {staffUser
                  ? `${localizePersonName(staffUser.display_name?.split('（')[0] || staffUser.employee_no, locale)} · ${roleLabels[staffUser.role] || staffUser.role}`
                  : roleLabels[session.operatorRole] || session.operatorRole}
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
            aria-label={bi('主导航', 'Primary Navigation')}
            className="mac-glass sticky top-[86px] flex flex-col items-center gap-2 rounded-2xl p-2.5 w-[76px]"
          >
            {navItems.map((item) => {
              const Icon = item.icon
              const active = activePage === item.id
              return (
                <button
                  key={item.id}
                  type="button"
                  title={item.label}
                  onClick={() => onSelectPage(item.id)}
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

      {/* 移动端 (<768px) macOS 底部浮动 Dock */}
      <nav
        aria-label={bi('移动端底部导航', 'Mobile Navigation')}
        className="md:hidden fixed bottom-3 left-2 right-2 z-40 mx-auto max-w-[420px] mac-glass-floating rounded-2xl p-1.5 grid grid-cols-4 gap-1"
      >
        {navItems.map((item) => {
          const Icon = item.icon
          const active = activePage === item.id
          return (
            <button
              key={item.id}
              type="button"
              title={item.label}
              onClick={() => onSelectPage(item.id)}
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
  const { locale, bi } = useI18n()
  const [search, setSearch] = useState('')
  const [patients, setPatients] = useState<PatientDirectoryItem[]>([])
  const [dictMatches, setDictMatches] = useState<DictionaryItem[]>([])
  const [searchResult, setSearchResult] = useState<Awaited<ReturnType<typeof api.search>>>()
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
        const result = await api.search(session, kw)
        if (!cancelled) {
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
      aria-label={bi('Spotlight 全局指令面板', 'Spotlight Command Palette')}
      onClick={() => onOpenChange(false)}
    >
      <div
        className="mac-glass-floating w-full max-w-[640px] rounded-2xl overflow-hidden animate-in fade-in zoom-in-95 duration-150"
        onClick={(e) => e.stopPropagation()}
      >
        <Command label={bi('Spotlight 全局搜索', 'Spotlight Global Search')} shouldFilter={false}>
          <div className="flex items-center gap-3 border-b border-slate-200/90 px-4 py-3.5 bg-white/80">
            <Search className="h-5 w-5 text-[#0D9488] shrink-0" />
            <Command.Input
              value={search}
              onValueChange={setSearch}
              placeholder={bi('搜索患者编号、姓名、口腔术语或快捷指令…', 'Search patient code, name, dental term, or quick command…')}
              className="w-full bg-transparent text-[15px] text-slate-900 placeholder:text-slate-500 focus:outline-none"
              autoFocus
            />
            <button
              type="button"
              onClick={() => onOpenChange(false)}
              className="rounded-lg p-1.5 text-slate-500 hover:bg-slate-100 hover:text-slate-900 cursor-pointer"
              aria-label={bi('关闭全局搜索', 'Close Global Search')}
            >
              <X className="h-4 w-4" />
            </button>
          </div>

          <Command.List className="max-h-[420px] overflow-y-auto p-2.5 space-y-2 bg-white/95">
            {searchResult?.hint && <p className="px-3 py-2 text-sm text-slate-600">{localizeClinicalText(searchResult.hint, locale)}</p>}
            {searchResult?.knowledge.map((doc, i) => {
              const km = localizeKnowledgeMeta(doc, locale)
              return (
                <Command.Item
                  key={i}
                  value={'doc-' + i}
                  className="cursor-pointer px-3 py-2 text-sm aria-selected:bg-teal-50"
                  onSelect={() => closeAnd(() => onNavigate('knowledge', 'search', { query: trimmed }))}
                >
                  {bi('知识 · ', 'Guideline · ')}
                  {km.title}
                </Command.Item>
              )
            })}
            {searchResult?.cleaning.map((item) => (
              <Command.Item
                key={item.event_id}
                value={item.event_id}
                className="cursor-pointer px-3 py-2 text-sm aria-selected:bg-teal-50"
                onSelect={() => closeAnd(() => location.assign('/?page=review&event_id=' + item.event_id))}
              >
                {bi('清洗记录 · ', 'Cleaning Log · ')}
                {item.encounter_date} · {item.event_id.slice(0, 8)}
              </Command.Item>
            ))}
            {trimmed.length >= 2 && (
              <Command.Group heading={bi('即时真检索（直连中台网关）', 'Live Gateway Search')} className="text-[12px] font-semibold text-slate-500 px-2 py-1">
                <Command.Item
                  value={`semantic-${trimmed}`}
                  onSelect={() => closeAnd(() => onNavigate('knowledge', 'search', { query: trimmed }))}
                  className="mt-1 flex items-center justify-between gap-3 rounded-xl px-3 py-2.5 text-[14px] text-slate-900 cursor-pointer aria-selected:bg-[#0D9488]/10 aria-selected:text-[#0F766E]"
                >
                  <span className="flex items-center gap-2.5">
                    <Sparkles className="h-4 w-4 text-[#0D9488]" />
                    <span>
                      {bi('真语义检索知识库：', 'Semantic Knowledge Search: ')}
                      <strong className="font-semibold">“{trimmed}”</strong>
                    </span>
                  </span>
                  <span className="text-[12px] text-slate-500">{bi('语义检索', 'Semantic')}</span>
                </Command.Item>

                {patients.map((p) => (
                  <Command.Item
                    key={p.patient_uuid}
                    value={'patient-' + p.patient_uuid}
                    className="flex cursor-pointer gap-3 rounded-xl px-3 py-3 text-sm aria-selected:bg-teal-500/15"
                    onSelect={() => closeAnd(() => onNavigate('patients', undefined, { patientId: p.patient_uuid }))}
                  >
                    <UserCheck size={17} />
                    {bi('患者 · ', 'Patient · ')}
                    {localizePersonName(p.display_label, locale)} {p.stable_code !== p.display_label && p.stable_code}
                  </Command.Item>
                ))}
                {looksLikeTrace && (
                  <Command.Item
                    value={`trace-${trimmed}`}
                    onSelect={() => closeAnd(() => onNavigate('workbench', undefined, { traceId: trimmed }))}
                    className="flex items-center justify-between gap-3 rounded-xl px-3 py-2.5 text-[14px] text-slate-900 cursor-pointer aria-selected:bg-[#0D9488]/10 aria-selected:text-[#0F766E]"
                  >
                    <span className="flex items-center gap-2.5">
                      <Activity className="h-4 w-4 text-[#0369A1]" />
                      <span>
                        {bi('按 trace_id 过滤调用轨迹：', 'Filter invocation trace by ID: ')}
                        <code className="font-mono text-[13px]">{trimmed}</code>
                      </span>
                    </span>
                    <span className="text-[12px] text-slate-500">{bi('主控工作台', 'Workbench')}</span>
                  </Command.Item>
                )}

                {searchingDict && (
                  <div className="px-3 py-2 text-[13px] text-slate-500">{bi('正在检索黄金医学词典…', 'Searching Golden Medical Dictionary…')}</div>
                )}
                {dictMatches.map((item) => {
                  const di = localizeDictionaryItem(item, locale)
                  return (
                    <Command.Item
                      key={`${item.code_system}-${item.code_value}`}
                      value={`dict-${item.code_system}-${item.code_value}`}
                      onSelect={() => closeAnd(() => onNavigate('knowledge', 'dictionaries', { query: item.display_name_zh }))}
                      className="flex items-center justify-between gap-3 rounded-xl px-3 py-2 text-[14px] text-slate-900 cursor-pointer aria-selected:bg-[#0D9488]/10"
                    >
                      <span className="flex items-center gap-2.5 min-w-0">
                        <BookOpen className="h-4 w-4 text-[#0D9488] shrink-0" />
                        <span className="truncate font-medium">{di.name}</span>
                      </span>
                      <span className="text-[12px] text-slate-500 shrink-0">{di.systemLabel}</span>
                    </Command.Item>
                  )
                })}
              </Command.Group>
            )}

            <Command.Group heading={bi('视图快速切换', 'Quick Navigation')} className="text-[12px] font-semibold text-slate-500 px-2 py-1">
              <Command.Item
                value="nav-workbench"
                onSelect={() => closeAnd(() => onNavigate('workbench'))}
                className="mt-1 flex items-center justify-between rounded-xl px-3 py-2.5 text-[14px] text-slate-900 cursor-pointer aria-selected:bg-[#0D9488]/10"
              >
                <span className="flex items-center gap-2.5">
                  <Activity className="h-4 w-4 text-[#0D9488]" />
                  <span>{bi('主控工作台 · Agent 调用监控与凭证', 'Workbench · Multi-Agent Monitoring & Credentials')}</span>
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
                  <span>{bi('患者档案 · 授权身份查找与临床详情', 'Patients · De-Identified Profiles & 3D Dental Twin')}</span>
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
                  <span>{bi('知识与字典 · 真语义检索 / 文档版本 / 黄金词典', 'Knowledge & Dict · Hybrid Semantic Search & Golden Ontology')}</span>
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
                  <span>{bi('Agent 自动清洗记录 · 入库 / 自述 / 隔离 / 去重证据', 'Auto-Cleaning Audit · Verified / Reported / Isolated Evidence')}</span>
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
                    <span>{bi('员工管理 · 工号预建 / 一次性开通码 / 停用与会话吊销', 'Staff Management · Accounts / Activation Codes / Session Revocation')}</span>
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
                    <span>{bi('测试与诊断 · Agent 诊断 / 清洗预演 / MCP 接入', 'Diagnostics · Agent Lab / Cleaning Preview / MCP Integration')}</span>
                  </span>
                  <span className="text-[12px] text-[#0F766E] font-medium">{bi('管理员沙箱', 'Admin Sandbox')}</span>
                </Command.Item>
              )}
            </Command.Group>

            <Command.Group heading={bi('中台快捷操作', 'Quick Actions')} className="text-[12px] font-semibold text-slate-500 px-2 py-1">
              <Command.Item
                value="act-sync"
                onSelect={() => closeAnd(onTriggerSync)}
                className="mt-1 flex items-center justify-between rounded-xl px-3 py-2.5 text-[14px] text-slate-900 cursor-pointer aria-selected:bg-[#0D9488]/10"
              >
                <span className="flex items-center gap-2.5">
                  <RefreshCw className="h-4 w-4 text-[#0D9488]" />
                  <span>{bi('立即执行一轮增量水位线同步', 'Run Incremental Watermark Sync Now')}</span>
                </span>
                <span className="text-[12px] text-slate-500">ADMIN</span>
              </Command.Item>
              <Command.Item
                value="act-refusal-test"
                onSelect={() =>
                  closeAnd(() =>
                    onNavigate('knowledge', 'search', {
                      query: bi('潘多拉星球量子磁悬浮生物芯片协议', 'Pandora Quantum Maglev Dental Biochip Protocol'),
                    }),
                  )
                }
                className="flex items-center justify-between rounded-xl px-3 py-2.5 text-[14px] text-slate-900 cursor-pointer aria-selected:bg-[#0D9488]/10"
              >
                <span className="flex items-center gap-2.5">
                  <ShieldAlert className="h-4 w-4 text-[#DC2626]" />
                  <span>{bi('一键试测虚构医学名词拒答防幻觉（STRICT_REFUSAL）', 'Test Fictional Term Strict Refusal Guardrail (STRICT_REFUSAL)')}</span>
                </span>
              </Command.Item>
              <Command.Item
                value="act-session"
                onSelect={() => closeAnd(onOpenSettings)}
                className="flex items-center justify-between rounded-xl px-3 py-2.5 text-[14px] text-slate-900 cursor-pointer aria-selected:bg-[#0D9488]/10"
              >
                <span className="flex items-center gap-2.5">
                  <UserCheck className="h-4 w-4 text-slate-700" />
                  <span>{bi('我的账号与安全设置（查看工号 / 修改密码 / 退出登录）', 'Account & Security Settings (Profile / Password / Sign Out)')}</span>
                </span>
              </Command.Item>
            </Command.Group>
          </Command.List>

          <div className="flex items-center justify-between border-t border-slate-200/80 bg-slate-50/90 px-4 py-2 text-[12px] text-slate-600">
            <div className="flex items-center gap-3">
              <span className="inline-flex items-center gap-1">
                <span className="kbd-key">↑</span>
                <span className="kbd-key">↓</span> {bi('选择', 'Navigate')}
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="kbd-key">↵</span> {bi('执行', 'Run')}
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="kbd-key">Esc</span> {bi('关闭', 'Close')}
              </span>
            </div>
            <span>{bi('口腔医疗 Agent 数据中台', 'Clinic Agent Data Hub')}</span>
          </div>
        </Command>
      </div>
    </div>
  )
}

// --- Merged from SessionSettingsDrawer.tsx ---
interface SessionSettingsDrawerProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  staff: StaffSessionUser
  health: HealthResponse | null
  diagnosticsEnabled?: boolean
  onBranchChanged: (updated: StaffSessionUser) => void
  onOpenStaffManagement?: () => void
  onOpenDiagnostics?: () => void
  onLogout: () => Promise<void> | void
}

export function SessionSettingsDrawer({
  open,
  onOpenChange,
  staff,
  health,
  diagnosticsEnabled = false,
  onBranchChanged,
  onOpenStaffManagement,
  onOpenDiagnostics,
  onLogout,
}: SessionSettingsDrawerProps) {
  const { locale, bi } = useI18n()
  const [rateLimit, setRateLimit] = useState<RateLimitInfo>(() => getLatestRateLimit())
  const [switchingBranch, setSwitchingBranch] = useState(false)
  const [showPwdForm, setShowPwdForm] = useState(false)
  const [currentPassword, setCurrentPassword] = useState('')
  const [newPassword, setNewPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [changingPwd, setChangingPwd] = useState(false)
  const [loggingOut, setLoggingOut] = useState(false)

  useEffect(() => subscribeRateLimit(setRateLimit), [])

  const roleDesc: Record<string, string> = {
    ADMIN: bi(
      '全院运维与治理权限：员工账号管理、应用凭证治理、增量同步与隔离诊断沙箱；患者档案默认脱敏编码展示',
      'Institution-wide governance: staff accounts, app credentials, incremental sync, and isolated diagnostics; patient profiles default to de-identified codes.',
    ),
    DOCTOR: bi(
      '授权门店接诊权限：可按姓名或病历号查找授权患者并查看完整临床详情，查看门店清洗证据',
      'Authorized clinic clinical access: search authorized patients, inspect full clinical records and branch auto-cleaning evidence.',
    ),
    FRONT_DESK: bi(
      '分诊客服最小权限：授权门店内按脱敏姓名与病历号尾号核对分诊，高权限运维与敏感病史自动拦截',
      'Least-privilege triage access: verify patients by masked name and MRN tail within authorized branch; privileged actions and sensitive histories are redacted.',
    ),
    IMAGING: bi(
      '通过诊所影像工作台使用授权门店的影像收发与整理功能',
      'Access authorized branch imaging workflows via the Clinic Imaging Workspace.',
    ),
  }

  const handleSwitchBranch = async (nextBranch: string) => {
    if (!nextBranch || nextBranch === staff.current_branch_id) return
    setSwitchingBranch(true)
    try {
      const res = await api.switchStaffBranch(nextBranch)
      toast.success(bi(`已切换当前工作门店至 ${nextBranch}`, `Switched active clinic to ${localizeBranchName(nextBranch, locale)}`))
      onBranchChanged(res.staff)
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : bi('切换工作门店失败', 'Failed to switch active clinic'))
    } finally {
      setSwitchingBranch(false)
    }
  }

  const handleChangePassword = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!currentPassword || newPassword.length < 8) {
      toast.error(bi('请填写当前密码，且新密码至少 8 位并包含字母和数字', 'Enter current password and a new password (8+ chars with letters & digits)'))
      return
    }
    if (newPassword !== confirmPassword) {
      toast.error(bi('两次输入的新密码不一致', 'New passwords do not match'))
      return
    }
    setChangingPwd(true)
    try {
      await api.changeOwnStaffPassword({
        current_password: currentPassword,
        new_password: newPassword,
      })
      toast.success(bi('密码修改成功，下次登录请使用新密码', 'Password updated successfully'))
      setCurrentPassword('')
      setNewPassword('')
      setConfirmPassword('')
      setShowPwdForm(false)
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : bi('修改密码失败', 'Failed to update password'))
    } finally {
      setChangingPwd(false)
    }
  }

  const handleLogoutClick = async () => {
    setLoggingOut(true)
    try {
      await onLogout()
      onOpenChange(false)
    } finally {
      setLoggingOut(false)
    }
  }

  return (
    <Drawer.Root open={open} onOpenChange={onOpenChange} direction="right">
      <Drawer.Portal>
        <Drawer.Overlay className="fixed inset-0 z-50 bg-slate-900/30 backdrop-blur-[2px]" />
        <Drawer.Content className="fixed right-0 top-0 bottom-0 z-50 w-full max-w-[440px] bg-white shadow-2xl border-l border-slate-200 flex flex-col focus:outline-none">
          <div className="flex items-center justify-between border-b border-slate-200 px-6 py-4">
            <div className="flex items-center gap-2.5">
              <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-[#0D9488]/10 text-[#0D9488]">
                <UserCog className="h-5 w-5" />
              </div>
              <div>
                <Drawer.Title className="text-[16px] font-semibold text-slate-900">
                  {bi('我的账号与权限范围', 'Account & Access Scope')}
                </Drawer.Title>
                <Drawer.Description className="text-[13px] text-slate-600">
                  {bi('由服务端 HttpOnly 会话强校验，所有操作均关联个人工号审计', 'Enforced by server-side HttpOnly session; every action is audited by staff ID')}
                </Drawer.Description>
              </div>
            </div>
            <button
              type="button"
              onClick={() => onOpenChange(false)}
              className="rounded-lg p-2 text-slate-500 hover:bg-slate-100 hover:text-slate-900 cursor-pointer"
              aria-label={bi('关闭我的账号抽屉', 'Close account drawer')}
            >
              <X className="h-5 w-5" />
            </button>
          </div>

          <div className="flex-1 overflow-y-auto px-6 py-5 space-y-5">
            <div className="rounded-xl border border-[#0D9488]/30 bg-[#ECFDF5]/50 p-4 space-y-2.5">
              <div className="flex items-center justify-between gap-2">
                <div>
                  <div className="text-[16px] font-bold text-slate-900">{localizePersonName(staff.display_name, locale)}</div>
                  <div className="font-mono text-[13px] text-[#0F766E] font-semibold">{staff.employee_no}</div>
                </div>
                <span className="rounded-full bg-white border border-[#0D9488]/40 px-2.5 py-1 text-[12px] font-semibold text-[#0F766E]">
                  {getRoleLabel(staff.role, locale)}
                </span>
              </div>
              <p className="text-[12px] text-slate-600 leading-relaxed">
                {roleDesc[staff.role] || bi('已由机构管理员授权访问本数据中台受控功能。', 'Authorized by institution administrator for controlled Data Hub operations.')}
              </p>
              <div className="pt-2 border-t border-[#0D9488]/15 grid grid-cols-2 gap-2 text-[12px] text-slate-700">
                <div>
                  <span className="text-slate-500">{bi('所属机构：', 'Tenant: ')}</span>
                  <span className="font-mono font-medium">{staff.tenant_id}</span>
                </div>
                <div>
                  <span className="text-slate-500">{bi('活跃会话：', 'Sessions: ')}</span>
                  <span className="font-mono font-medium tabular-nums">
                    {bi(`${staff.active_sessions_count} 台设备`, `${staff.active_sessions_count} device(s)`)}
                  </span>
                </div>
              </div>
            </div>

            <div className="rounded-xl border border-slate-200 bg-white p-4 space-y-2">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2 text-[14px] font-semibold text-slate-900">
                  <ShieldCheck className="h-4 w-4 text-[#0D9488]" />
                  <span>{bi('会话与访问安全', 'Session & Access Security')}</span>
                </div>
                <span className="rounded-full bg-[#ECFDF5] px-2.5 py-0.5 text-[12px] font-semibold text-[#047857]">
                  {bi('工号口令已认证', 'Authenticated')}
                </span>
              </div>
              <p className="text-[12px] text-slate-600 leading-relaxed">
                {bi(
                  '当前会话受 HttpOnly Cookie、CSRF 防护、岗位 RBAC 与门店范围隔离保护，已停用员工动态验证码。',
                  'Protected by HttpOnly cookies, CSRF validation, role-based access control (RBAC), and branch-level isolation.',
                )}
              </p>
            </div>

            <div className="rounded-xl border border-slate-200 bg-white p-4 space-y-2.5">
              <div className="flex items-center gap-2 text-[14px] font-semibold text-slate-900">
                <Building2 className="h-4 w-4 text-[#0D9488]" />
                <span>{bi('授权工作门店', 'Authorized Clinic Branch')}</span>
              </div>
              {staff.authorized_branches.length > 1 ? (
                <div className="space-y-1.5">
                  <label className="text-[12px] text-slate-600 block">
                    {bi(
                      '您被授权管理多个门店，切换后将清空页面内存并重新加载对应门店数据：',
                      'You have multi-branch access. Switching clears in-memory state and reloads data for the selected clinic:',
                    )}
                  </label>
                  <select
                    value={staff.current_branch_id || ''}
                    disabled={switchingBranch}
                    onChange={(e) => void handleSwitchBranch(e.target.value)}
                    className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-[14px] font-mono text-slate-900"
                  >
                    {staff.authorized_branches.map((br) => (
                      <option key={br} value={br}>
                        {localizeBranchName(br, locale)} ({br})
                      </option>
                    ))}
                  </select>
                </div>
              ) : (
                <div className="flex items-center justify-between rounded-lg bg-slate-50 border border-slate-200 px-3 py-2 text-[13px]">
                  <span className="font-mono font-semibold text-slate-900">
                    {localizeBranchName(staff.current_branch_id || staff.authorized_branches[0], locale)}
                  </span>
                  <span className="text-[12px] text-slate-500">{bi('单门店授权', 'Single Branch')}</span>
                </div>
              )}
            </div>

            {staff.role === 'ADMIN' && (
              <div className="space-y-3">
                {onOpenStaffManagement && (
                  <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-4 space-y-2.5">
                    <div className="flex items-center gap-2 text-[14px] font-semibold text-slate-900">
                      <Users className="h-4 w-4 text-[#0D9488]" />
                      <span>{bi('机构员工账号管理', 'Staff Account Management')}</span>
                    </div>
                    <p className="text-[12px] text-slate-600 leading-relaxed">
                      {bi(
                        '预建员工工号、签发 24 小时一次性开通码、调整岗位角色与门店范围、一键停用或强制吊销全部会话。',
                        'Provision staff IDs, issue 24-hour activation codes, manage roles & clinic scope, or revoke active sessions.',
                      )}
                    </p>
                    <button
                      type="button"
                      onClick={() => {
                        onOpenChange(false)
                        onOpenStaffManagement()
                      }}
                      className="w-full min-h-[42px] inline-flex items-center justify-center gap-2 rounded-xl border border-[#0D9488] bg-white px-4 py-2 text-[14px] font-semibold text-[#0F766E] hover:bg-[#ECFDF5] cursor-pointer"
                    >
                      <Users className="h-4 w-4" />
                      <span>{bi('打开员工管理', 'Open Staff Management')}</span>
                    </button>
                  </div>
                )}

                {diagnosticsEnabled && onOpenDiagnostics && (
                  <div className="rounded-xl border border-[#0F766E]/35 bg-[#ECFDF5]/80 p-4 space-y-2.5">
                    <div className="flex items-center gap-2 text-[14px] font-semibold text-[#0F766E]">
                      <FlaskConical className="h-4 w-4" />
                      <span>{bi('管理员隔离工具：测试与诊断', 'Admin Isolated Tooling: Diagnostics')}</span>
                    </div>
                    <p className="text-[12px] text-[#475569] leading-relaxed">
                      {bi(
                        '服务端已确认当前管理员会话具备隔离沙箱诊断权限，可直接开展 Agent 诊断、清洗预演与 MCP 检测。',
                        'Your admin session is authorized for the isolated diagnostic sandbox covering Agent testing, cleaning previews, and MCP probes.',
                      )}
                    </p>
                    <button
                      type="button"
                      onClick={() => {
                        onOpenChange(false)
                        onOpenDiagnostics()
                      }}
                      className="w-full min-h-[42px] inline-flex items-center justify-center gap-2 rounded-xl bg-[#0F766E] px-4 py-2 text-[14px] font-semibold text-white hover:bg-[#115E59] cursor-pointer"
                    >
                      <FlaskConical className="h-4 w-4" />
                      <span>{bi('打开测试与诊断', 'Open Diagnostics')}</span>
                    </button>
                  </div>
                )}
              </div>
            )}

            <div className="rounded-xl border border-slate-200 bg-white p-4 space-y-3">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2 text-[14px] font-semibold text-slate-900">
                  <KeyRound className="h-4 w-4 text-[#0D9488]" />
                  <span>{bi('账号密码安全', 'Password Security')}</span>
                </div>
                <button
                  type="button"
                  onClick={() => setShowPwdForm((v) => !v)}
                  className="text-[13px] font-medium text-[#0F766E] hover:underline cursor-pointer"
                >
                  {showPwdForm ? bi('收起', 'Collapse') : bi('修改密码', 'Change Password')}
                </button>
              </div>
              {showPwdForm && (
                <form onSubmit={handleChangePassword} className="space-y-2.5 pt-1">
                  <input
                    type="password"
                    autoComplete="current-password"
                    value={currentPassword}
                    onChange={(e) => setCurrentPassword(e.target.value)}
                    placeholder={bi('当前密码', 'Current password')}
                    className="w-full rounded-lg border border-slate-300 px-3 py-2 text-[13px] text-slate-900"
                  />
                  <input
                    type="password"
                    autoComplete="new-password"
                    value={newPassword}
                    onChange={(e) => setNewPassword(e.target.value)}
                    placeholder={bi('新密码（至少 8 位，含字母与数字）', 'New password (8+ chars, letters & numbers)')}
                    className="w-full rounded-lg border border-slate-300 px-3 py-2 text-[13px] text-slate-900"
                  />
                  <input
                    type="password"
                    autoComplete="new-password"
                    value={confirmPassword}
                    onChange={(e) => setConfirmPassword(e.target.value)}
                    placeholder={bi('再次确认新密码', 'Confirm new password')}
                    className="w-full rounded-lg border border-slate-300 px-3 py-2 text-[13px] text-slate-900"
                  />
                  <button
                    type="submit"
                    disabled={changingPwd}
                    className="w-full rounded-lg bg-[#0D9488] px-3 py-2 text-[13px] font-semibold text-white hover:bg-[#0F766E] disabled:opacity-60 cursor-pointer"
                  >
                    {changingPwd ? bi('正在更新密码…', 'Updating…') : bi('保存新密码', 'Save New Password')}
                  </button>
                </form>
              )}
            </div>

            <div className="rounded-xl border border-slate-200 p-4 space-y-2 text-[13px]">
              <div className="flex items-center gap-2 font-semibold text-slate-900">
                <ShieldCheck className="h-4 w-4 text-[#047857]" />
                <span>{bi('网关实时状态与会话配额', 'Gateway Health & Rate Quota')}</span>
              </div>
              <div className="flex justify-between text-slate-700">
                <span>{bi('服务版本 / 工具数', 'Version / MCP Tools')}</span>
                <span className="font-mono">
                  {health ? bi(`v${health.version} · ${health.tools_count} 工具`, `v${health.version} · ${health.tools_count} tools`) : bi('未连接', 'Disconnected')}
                </span>
              </div>
              <div className="flex justify-between text-slate-700">
                <span>{bi('认证通道', 'Auth Channel')}</span>
                <span className="font-mono">{staff.auth_source} · v{staff.auth_version}</span>
              </div>
              <div className="flex justify-between text-slate-700">
                <span>{bi('本分钟配额余量', 'Minute Rate Quota')}</span>
                <span className="font-mono tabular-nums">
                  {rateLimit.limit != null
                    ? bi(`${rateLimit.remaining ?? '—'} / ${rateLimit.limit} 次/分`, `${rateLimit.remaining ?? '—'} / ${rateLimit.limit} req/min`)
                    : bi('等待首次请求', 'Awaiting first request')}
                </span>
              </div>
            </div>
          </div>

          <div className="border-t border-slate-200 px-6 py-3.5 bg-slate-50 flex items-center justify-between gap-3">
            <button
              type="button"
              disabled={loggingOut}
              onClick={() => void handleLogoutClick()}
              className="inline-flex items-center gap-1.5 rounded-xl border border-[#FCA5A5] bg-[#FEF2F2] px-4 py-2 text-[14px] font-semibold text-[#DC2626] hover:bg-[#FEE2E2] disabled:opacity-60 cursor-pointer"
            >
              <LogOut className="h-4 w-4" />
              <span>{loggingOut ? bi('正在退出…', 'Signing out…') : bi('退出登录', 'Sign Out')}</span>
            </button>
            <button
              type="button"
              onClick={() => onOpenChange(false)}
              className="rounded-xl bg-[#0D9488] px-4 py-2 text-[14px] font-semibold text-white hover:bg-[#0F766E] cursor-pointer"
            >
              {bi('完成', 'Done')}
            </button>
          </div>
        </Drawer.Content>
      </Drawer.Portal>
    </Drawer.Root>
  )
}
