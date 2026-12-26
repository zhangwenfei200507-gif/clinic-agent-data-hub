import { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Toaster, toast } from 'sonner'
import { bi, useI18n } from '../../shared/i18n'
import { FloatingShell } from './components/FloatingShell'
import { SessionSettingsDrawer } from './components/SessionSettingsDrawer'
import { SpotlightCommand, type KnowledgeTab, type NavPage, type ReviewTab } from './components/FloatingShell'
import { api, ApiError, DEFAULT_SESSION, isAbortError, subscribeStaffUnauthorized } from './lib/api'
import { classifyApiError, type RequestErrorInfo } from './lib/api'
import { useHubTheme } from './lib/utils'
import type { AgentCallsResponse, CleaningFeedResponse, HealthResponse, MetricsOverview, OperatorSession, RegisteredApp } from './types/api'
import type { DiagnosticsCapabilities, DiagnosticsTab } from './types/api'
import type { StaffSessionUser } from './types/api'
import type { PatientDetailTab } from './pages/PatientsPage'
import { BranchSelectPage } from './pages/StaffLoginPage'
import { StaffActivatePage } from './pages/StaffLoginPage'
import { StaffLoginPage } from './pages/StaffLoginPage'

// 路由级懒加载核心业务视图、管理员诊断页与员工管理页（未登录前绝不加载业务包）
const WorkbenchPage = lazy(() => import('./pages/WorkbenchPage').then((m) => ({ default: m.WorkbenchPage })))
const PatientsPage = lazy(() => import('./pages/PatientsPage').then((m) => ({ default: m.PatientsPage })))
const KnowledgeAssetsPage = lazy(() =>
  import('./pages/KnowledgeAssetsPage').then((m) => ({ default: m.KnowledgeAssetsPage })),
)
const CleaningReviewPage = lazy(() => import('./pages/CleaningReviewPage'))
const DiagnosticsPage = lazy(() => import('./pages/DiagnosticsPage').then((m) => ({ default: m.DiagnosticsPage })))
const StaffManagementPage = lazy(() =>
  import('./pages/StaffManagementPage').then((m) => ({ default: m.StaffManagementPage })),
)

interface UrlRouteState {
  page: NavPage
  knowledgeTab: KnowledgeTab
  reviewTab: ReviewTab
  diagnosticsTab: DiagnosticsTab
  eventId: string | null
  traceId: string | null
  patientId: string | null
  patientTab: PatientDetailTab
  patientBranch: string
  patientStage: string
  patientQuery: string
  diagnosticsPatientId: string | null
}

const VALID_PAGES = new Set<NavPage>(['workbench', 'patients', 'knowledge', 'review', 'diagnostics', 'staff'])
const VALID_KB_TABS = new Set<KnowledgeTab>(['search', 'dictionaries'])
const VALID_REVIEW_TABS = new Set<ReviewTab>(['conflicts', 'drafts'])
const VALID_PATIENT_TABS = new Set<PatientDetailTab>(['dental3d', 'overview', 'visits', 'alerts'])
const VALID_DIAG_TABS = new Set<DiagnosticsTab>(['agent', 'cleaning', 'mcp'])

function isAuthPathname(pathname: string): boolean {
  return pathname === '/staff/login' || pathname === '/staff/activate'
}

function parseRouteFromSearch(search: string, defaultPage: NavPage = 'workbench'): {
  state: UrlRouteState
  redirectedFromLegacy: boolean
  explicitPage: boolean
} {
  const params = new URLSearchParams(search)
  const rawPage = params.get('page')
  const rawTab = params.get('tab')

  const legacyPatients = rawPage === 'knowledge' && rawTab === 'patients'
  const legacyAgent = rawPage === 'agent'
  const legacySandbox = rawPage === 'review' && rawTab === 'sandbox'
  const aliasCleaning = rawPage === 'cleaning'
  const redirectedFromLegacy = legacyPatients || legacyAgent || legacySandbox
  const explicitPage = Boolean(rawPage)

  let page: NavPage
  if (legacyPatients) {
    page = 'patients'
  } else if (legacyAgent || legacySandbox) {
    page = 'diagnostics'
  } else if (aliasCleaning) {
    page = 'review'
  } else if (rawPage && VALID_PAGES.has(rawPage as NavPage)) {
    page = rawPage as NavPage
  } else {
    page = defaultPage
  }

  const knowledgeTab: KnowledgeTab =
    page === 'knowledge' && rawTab && VALID_KB_TABS.has(rawTab as KnowledgeTab)
      ? (rawTab as KnowledgeTab)
      : 'search'
  const reviewTab: ReviewTab =
    page === 'review' && rawTab && VALID_REVIEW_TABS.has(rawTab as ReviewTab)
      ? (rawTab as ReviewTab)
      : 'conflicts'
  const patientTab: PatientDetailTab =
    page === 'patients' && rawTab && VALID_PATIENT_TABS.has(rawTab as PatientDetailTab)
      ? (rawTab as PatientDetailTab)
      : 'dental3d'
  const diagnosticsTab: DiagnosticsTab = legacySandbox
    ? 'cleaning'
    : legacyAgent
      ? 'agent'
      : page === 'diagnostics' && rawTab && VALID_DIAG_TABS.has(rawTab as DiagnosticsTab)
        ? (rawTab as DiagnosticsTab)
        : 'agent'

  const eventId = page === 'review' && reviewTab === 'conflicts' ? params.get('event_id') || null : null
  const traceId = page === 'workbench' ? params.get('trace_id') || null : null
  const patientId = page === 'patients' ? params.get('patient_id') || null : null
  const patientBranch = page === 'patients' ? params.get('branch') || 'ALL' : 'ALL'
  const patientStage = page === 'patients' ? params.get('stage') || 'ALL' : 'ALL'
  const patientQuery = page === 'patients' ? params.get('q') || '' : ''
  const diagnosticsPatientId = page === 'diagnostics' ? params.get('patient_id') || null : null

  return {
    state: {
      page,
      knowledgeTab,
      reviewTab,
      diagnosticsTab,
      eventId,
      traceId,
      patientId,
      patientTab,
      patientBranch,
      patientStage,
      patientQuery,
      diagnosticsPatientId,
    },
    redirectedFromLegacy,
    explicitPage,
  }
}

function writeRouteToUrl(next: UrlRouteState, mode: 'push' | 'replace' = 'push') {
  const params = new URLSearchParams()
  params.set('page', next.page)
  if (next.page === 'patients') {
    if (next.patientBranch && next.patientBranch !== 'ALL') params.set('branch', next.patientBranch)
    if (next.patientStage && next.patientStage !== 'ALL') params.set('stage', next.patientStage)
    if (next.patientQuery) params.set('q', next.patientQuery)
    if (next.patientId) {
      params.set('patient_id', next.patientId)
      params.set('tab', next.patientTab)
    }
  } else if (next.page === 'knowledge') {
    params.set('tab', next.knowledgeTab)
  } else if (next.page === 'review') {
    params.set('tab', next.reviewTab)
    if (next.reviewTab === 'conflicts' && next.eventId) {
      params.set('event_id', next.eventId)
    }
  } else if (next.page === 'diagnostics') {
    params.set('tab', next.diagnosticsTab)
    if (next.diagnosticsTab === 'agent' && next.diagnosticsPatientId) {
      params.set('patient_id', next.diagnosticsPatientId)
    }
  } else if (next.page === 'workbench' && next.traceId) {
    params.set('trace_id', next.traceId)
  }
  const newUrl = `/?${params.toString()}`
  if (newUrl === `${window.location.pathname}${window.location.search}`) return
  if (mode === 'push') {
    window.history.pushState(null, '', newUrl)
  } else {
    window.history.replaceState(null, '', newUrl)
  }
}

function deriveOperatorSession(staff: StaffSessionUser | null): OperatorSession {
  if (!staff || staff.role === 'IMAGING') return DEFAULT_SESSION
  return {
    operatorId: staff.employee_no,
    operatorRole: staff.role,
    tenantId: staff.tenant_id,
    branchId: staff.current_branch_id || staff.authorized_branches[0] || DEFAULT_SESSION.branchId,
    agentId: `STAFF_CONSOLE:${staff.employee_no}`,
    apiKey: '',
    bearerToken: '',
  }
}

export default function App() {
  const [hubTheme] = useHubTheme()
  const { locale } = useI18n()
  useEffect(() => {
    document.title = locale === 'en' ? 'Clinic Agent Data Hub' : '口腔医疗 Agent 数据中台'
  }, [locale])
  // === 员工身份认证门禁 ===
  const [authPhase, setAuthPhase] = useState<'checking' | 'unauthenticated' | 'authenticated'>('checking')
  const [staffUser, setStaffUser] = useState<StaffSessionUser | null>(null)
  const [authView, setAuthView] = useState<'login' | 'activate'>(() =>
    window.location.pathname === '/staff/activate' ? 'activate' : 'login',
  )
  const [activatePrefillEmp, setActivatePrefillEmp] = useState<string | undefined>(undefined)
  const [loginNotice, setLoginNotice] = useState<string | null>(null)

  // 保留未登录前用户原本想访问的业务深链接（如 ?page=review&tab=conflicts&event_id=...）
  const postLoginSearchRef = useRef<string>(
    !isAuthPathname(window.location.pathname) && window.location.search ? window.location.search : '',
  )

  const initialParsedRef = useRef(parseRouteFromSearch(window.location.search))
  const [route, setRoute] = useState<UrlRouteState>(() => initialParsedRef.current.state)
  const [pendingKnowledgeQuery, setPendingKnowledgeQuery] = useState<string | undefined>(undefined)

  // 服务端驱动的诊断能力状态
  const [diagnosticsCapabilities, setDiagnosticsCapabilities] = useState<DiagnosticsCapabilities | null>(null)
  const diagnosticsEnabled = Boolean(diagnosticsCapabilities?.enabled)

  // 全局核心观测状态
  const [health, setHealth] = useState<HealthResponse | null>(null)
  const [healthError, setHealthError] = useState<RequestErrorInfo | null>(null)
  const [overview, setOverview] = useState<MetricsOverview | null>(null)
  const [overviewError, setOverviewError] = useState<RequestErrorInfo | null>(null)
  const [overviewUpdatedAt, setOverviewUpdatedAt] = useState<string | null>(null)
  const [agentCalls, setAgentCalls] = useState<AgentCallsResponse | null>(null)
  const [agentCallsError, setAgentCallsError] = useState<RequestErrorInfo | null>(null)
  const [cleaningFeed, setCleaningFeed] = useState<CleaningFeedResponse | null>(null)
  const [cleaningFeedError, setCleaningFeedError] = useState<RequestErrorInfo | null>(null)
  const [apps, setApps] = useState<RegisteredApp[]>([])
  const [appsError, setAppsError] = useState<RequestErrorInfo | null>(null)

  const [initialLoaded, setInitialLoaded] = useState(false)
  const [refreshing, setRefreshing] = useState(false)
  const [syncing, setSyncing] = useState(false)
  const [spotlightOpen, setSpotlightOpen] = useState(false)
  const [settingsOpen, setSettingsOpen] = useState(false)

  const coreAbortRef = useRef<AbortController | null>(null)
  const coreReqSeqRef = useRef(0)

  const session = useMemo(() => deriveOperatorSession(staffUser), [staffUser])
  const needsBranchSelection = Boolean(
    staffUser && (staffUser.needs_branch_selection || staffUser.authorized_branches.length === 0),
  )

  const clearAllBusinessMemory = useCallback(() => {
    coreAbortRef.current?.abort()
    coreReqSeqRef.current += 1
    setHealth(null)
    setHealthError(null)
    setOverview(null)
    setOverviewError(null)
    setOverviewUpdatedAt(null)
    setAgentCalls(null)
    setAgentCallsError(null)
    setCleaningFeed(null)
    setCleaningFeedError(null)
    setApps([])
    setAppsError(null)
    setDiagnosticsCapabilities(null)
    setInitialLoaded(false)
    setRefreshing(false)
    setSpotlightOpen(false)
    setSettingsOpen(false)
  }, [])

  const transitionToLogin = useCallback(
    (notice?: string | null, view: 'login' | 'activate' = 'login') => {
      clearAllBusinessMemory()
      setStaffUser(null)
      setAuthPhase('unauthenticated')
      setAuthView(view)
      setLoginNotice(notice ?? null)
      const targetPath = view === 'activate' ? '/staff/activate' : '/staff/login'
      if (window.location.pathname !== targetPath) {
        window.history.replaceState(null, '', targetPath)
      }
    },
    [clearAllBusinessMemory],
  )

  const applyAuthenticatedStaff = useCallback((staff: StaffSessionUser) => {
    setStaffUser(staff)
    setAuthPhase('authenticated')
    setLoginNotice(null)

    const defaultPage: NavPage = staff.role === 'FRONT_DESK' ? 'patients' : 'workbench'
    const savedSearch = postLoginSearchRef.current
    postLoginSearchRef.current = ''

    const sourceSearch = savedSearch || (!isAuthPathname(window.location.pathname) ? window.location.search : '')
    const parsed = parseRouteFromSearch(sourceSearch, defaultPage)
    let nextState = parsed.state
    if (!parsed.explicitPage && staff.role === 'FRONT_DESK') {
      nextState = { ...nextState, page: 'patients' }
    }
    if (nextState.page === 'staff' && staff.role !== 'ADMIN') {
      nextState = { ...nextState, page: defaultPage }
    }
    setRoute(nextState)
    if (!staff.needs_branch_selection && staff.authorized_branches.length > 0) {
      writeRouteToUrl(nextState, 'replace')
    }
  }, [])

  // 启动时校验当前 HttpOnly 会话（未登录前绝不发起任何业务数据请求）
  useEffect(() => {
    const controller = new AbortController()
    void api
      .getStaffSession(controller.signal)
      .then((res) => {
        if (controller.signal.aborted) return
        if (res.authenticated && res.staff) {
          applyAuthenticatedStaff(res.staff)
        } else {
          const initialView = window.location.pathname === '/staff/activate' ? 'activate' : 'login'
          const reasonHint =
            res.reason_code && res.reason_code !== 'NO_SESSION_COOKIE' ? res.message || bi('登录会话已失效，请重新登录', 'Your session has expired. Please sign in again.') : null
          transitionToLogin(reasonHint, initialView)
        }
      })
      .catch(() => {
        if (!controller.signal.aborted) {
          transitionToLogin(bi('暂时无法校验登录会话，请确认中台网关已启动后重新登录', 'Unable to verify session. Please ensure the Data Hub gateway is running and sign in again.'), 'login')
        }
      })
    return () => controller.abort()
  }, [applyAuthenticatedStaff, transitionToLogin])

  // 全局 401 会话被踢出/停用/过期监听
  useEffect(() => {
    return subscribeStaffUnauthorized((info) => {
      if (authPhase !== 'authenticated') return
      if (!isAuthPathname(window.location.pathname) && window.location.search) {
        postLoginSearchRef.current = window.location.search
      }
      toast.error(info.message || bi('当前登录会话已失效，请重新登录', 'Your session has expired. Please sign in again.'))
      transitionToLogin(info.message || bi('当前登录会话已失效，请重新登录', 'Your session has expired. Please sign in again.'), 'login')
    })
  }, [authPhase, transitionToLogin])

  // 监听浏览器前进/后退
  useEffect(() => {
    const onPopState = () => {
      if (authPhase !== 'authenticated') {
        setAuthView(window.location.pathname === '/staff/activate' ? 'activate' : 'login')
        return
      }
      const defaultPage: NavPage = staffUser?.role === 'FRONT_DESK' ? 'patients' : 'workbench'
      const parsed = parseRouteFromSearch(window.location.search, defaultPage)
      setRoute(parsed.state)
      if (parsed.redirectedFromLegacy) {
        writeRouteToUrl(parsed.state, 'replace')
      }
    }
    window.addEventListener('popstate', onPopState)
    return () => window.removeEventListener('popstate', onPopState)
  }, [authPhase, staffUser?.role])

  const updateRoute = useCallback(
    (updater: (prev: UrlRouteState) => UrlRouteState, historyMode: 'push' | 'replace' = 'push') => {
      setRoute((prev) => {
        const next = updater(prev)
        writeRouteToUrl(next, historyMode)
        return next
      })
    },
    [],
  )

  const loadCoreData = useCallback(async () => {
    if (authPhase !== 'authenticated' || !staffUser || staffUser.role === 'IMAGING' || needsBranchSelection) return
    coreAbortRef.current?.abort()
    const controller = new AbortController()
    coreAbortRef.current = controller
    const reqSeq = ++coreReqSeqRef.current
    setRefreshing(true)

    try {
      // FRONT_DESK 仅拉取健康状态（避免在首页产生 403 噪音；访问工作台时再由后端明确返回权限受限）
      const canQueryMetrics = staffUser.role === 'ADMIN' || staffUser.role === 'DOCTOR'
      const [hRes, ovRes, callsRes, feedRes] = await Promise.allSettled([
        api.getHealth(session, controller.signal),
        canQueryMetrics ? api.getOverview(session, controller.signal) : Promise.resolve(null),
        canQueryMetrics ? api.getAgentCalls(session, { page: 1, limit: 15 }, controller.signal) : Promise.resolve(null),
        canQueryMetrics ? api.getCleaningFeed(session, { page: 1, limit: 6 }, controller.signal) : Promise.resolve(null),
      ])

      if (controller.signal.aborted || reqSeq !== coreReqSeqRef.current) return

      if (hRes.status === 'fulfilled') {
        setHealth(hRes.value)
        setHealthError(null)
      } else if (!isAbortError(hRes.reason)) {
        setHealth(null)
        setHealthError(classifyApiError(hRes.reason, bi('健康探测接口不可用', 'Health check endpoint unavailable')))
      }

      if (canQueryMetrics) {
        if (ovRes.status === 'fulfilled' && ovRes.value) {
          setOverview(ovRes.value)
          setOverviewError(null)
          setOverviewUpdatedAt(new Date().toISOString())
        } else if (ovRes.status === 'rejected' && !isAbortError(ovRes.reason)) {
          const errInfo = classifyApiError(ovRes.reason, bi('获取中台概览指标失败', 'Failed to fetch Data Hub overview metrics'))
          setOverviewError(errInfo)
          if (errInfo.phase === 'forbidden') {
            setOverview(null)
            setOverviewUpdatedAt(null)
          }
        }

        if (callsRes.status === 'fulfilled' && callsRes.value) {
          setAgentCalls(callsRes.value)
          setAgentCallsError(null)
        } else if (callsRes.status === 'rejected' && !isAbortError(callsRes.reason)) {
          const errInfo = classifyApiError(callsRes.reason, bi('获取 Agent 调用聚合失败', 'Failed to fetch Agent invocation summary'))
          setAgentCallsError(errInfo)
          if (errInfo.phase === 'forbidden') setAgentCalls(null)
        }

        if (feedRes.status === 'fulfilled' && feedRes.value) {
          setCleaningFeed(feedRes.value)
          setCleaningFeedError(null)
        } else if (feedRes.status === 'rejected' && !isAbortError(feedRes.reason)) {
          const errInfo = classifyApiError(feedRes.reason, bi('获取清洗状态变更流失败', 'Failed to fetch auto-cleaning stream'))
          setCleaningFeedError(errInfo)
          if (errInfo.phase === 'forbidden') setCleaningFeed(null)
        }
      } else {
        setOverview(null)
        setOverviewError({
          phase: 'forbidden',
          httpStatus: 403,
          errorCode: 'GOVERNANCE_ROLE_DENIED',
          message: bi(
            '当前分诊客服角色仅授权访问「患者档案」与「知识与字典」，全院运行观测面板仅面向管理员与医生开放。',
            'Your Front Desk role is scoped to Patient Directory and Knowledge Base; clinic-wide observability requires Admin or Attending Dentist access.',
          ),
          retryAfter: null,
          occurredAt: new Date().toISOString(),
        })
        setAgentCalls(null)
        setAgentCallsError(null)
        setCleaningFeed(null)
        setCleaningFeedError(null)
      }

      if (staffUser.role === 'ADMIN') {
        try {
          const appRes = await api.getApps(session, controller.signal)
          if (!controller.signal.aborted && reqSeq === coreReqSeqRef.current) {
            setApps(appRes.apps)
            setAppsError(null)
          }
        } catch (err) {
          if (!isAbortError(err) && reqSeq === coreReqSeqRef.current) {
            setAppsError(classifyApiError(err, bi('获取已注册应用凭证失败', 'Failed to fetch registered app credentials')))
          }
        }
      } else {
        setApps([])
        setAppsError(null)
      }
    } finally {
      if (reqSeq === coreReqSeqRef.current) {
        setRefreshing(false)
        setInitialLoaded(true)
      }
    }
  }, [authPhase, staffUser, needsBranchSelection, session])

  // 员工登录态或授权门店切换后刷新数据，并按服务端能力自动探测管理员诊断沙箱
  const staffScopeKey = staffUser
    ? `${staffUser.staff_id}|${staffUser.role}|${staffUser.current_branch_id || ''}|${staffUser.auth_version}`
    : 'ANON'

  useEffect(() => {
    if (authPhase !== 'authenticated' || !staffUser || needsBranchSelection) return
    setOverview(null)
    setOverviewUpdatedAt(null)
    setAgentCalls(null)
    setCleaningFeed(null)
    setApps([])
    setDiagnosticsCapabilities(null)
    setInitialLoaded(false)
    void loadCoreData()

    const diagCtrl = new AbortController()
    if (staffUser.role === 'ADMIN' && staffUser.diagnostics_allowed) {
      void api
        .getDiagnosticsCapabilities(session, diagCtrl.signal)
        .then((caps) => {
          if (!diagCtrl.signal.aborted) setDiagnosticsCapabilities(caps)
        })
        .catch(() => {
          if (!diagCtrl.signal.aborted) setDiagnosticsCapabilities(null)
        })
    }

    return () => {
      coreAbortRef.current?.abort()
      diagCtrl.abort()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [authPhase, staffScopeKey, needsBranchSelection])

  // 全局数字快捷键：仅登录主界面生效（1–4）
  useEffect(() => {
    if (authPhase !== 'authenticated' || needsBranchSelection) return
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null
      if (
        target &&
        (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.tagName === 'SELECT' || target.isContentEditable)
      ) {
        return
      }
      if (spotlightOpen || settingsOpen || e.metaKey || e.ctrlKey || e.altKey) return
      if (document.querySelector('[role="dialog"]')) return
      if (e.key === '1') updateRoute((p) => ({ ...p, page: 'workbench' }))
      if (e.key === '2') updateRoute((p) => ({ ...p, page: 'patients' }))
      if (e.key === '3') updateRoute((p) => ({ ...p, page: 'knowledge' }))
      if (e.key === '4') updateRoute((p) => ({ ...p, page: 'review' }))
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [authPhase, needsBranchSelection, spotlightOpen, settingsOpen, updateRoute])

  const handleSelectPage = useCallback(
    (page: NavPage) => {
      updateRoute((prev) => ({
        ...prev,
        page,
        eventId: page === 'review' ? prev.eventId : null,
        traceId: page === 'workbench' ? prev.traceId : null,
      }))
    },
    [updateRoute],
  )

  const handleNavigate = useCallback(
    (
      page: NavPage,
      subTab?: KnowledgeTab | ReviewTab | DiagnosticsTab,
      payload?: { query?: string; traceId?: string; eventId?: string; patientId?: string },
    ) => {
      if (payload?.query) setPendingKnowledgeQuery(payload.query)
      updateRoute((prev) => ({
        ...prev,
        page,
        knowledgeTab: page === 'knowledge' && subTab ? (subTab as KnowledgeTab) : prev.knowledgeTab,
        reviewTab: page === 'review' && subTab ? (subTab as ReviewTab) : prev.reviewTab,
        diagnosticsTab: page === 'diagnostics' && subTab ? (subTab as DiagnosticsTab) : prev.diagnosticsTab,
        eventId: page === 'review' ? (payload?.eventId ?? prev.eventId) : null,
        traceId: page === 'workbench' ? (payload?.traceId ?? null) : null,
        patientId: page === 'patients' ? (payload?.patientId ?? prev.patientId) : prev.patientId,
        patientTab: page === 'patients' && payload?.patientId ? 'dental3d' : prev.patientTab,
        diagnosticsPatientId:
          page === 'diagnostics' ? (payload?.patientId ?? prev.diagnosticsPatientId) : prev.diagnosticsPatientId,
      }))
    },
    [updateRoute],
  )

  const handleKnowledgeTabChange = useCallback(
    (tab: KnowledgeTab) => {
      updateRoute((prev) => ({ ...prev, page: 'knowledge', knowledgeTab: tab }), 'push')
    },
    [updateRoute],
  )

  const handleDiagnosticsTabChange = useCallback(
    (tab: DiagnosticsTab) => {
      updateRoute((prev) => ({ ...prev, page: 'diagnostics', diagnosticsTab: tab }), 'push')
    },
    [updateRoute],
  )

  const handleSelectConflictEventId = useCallback(
    (eventId: string | null, historyMode: 'push' | 'replace' = 'replace') => {
      updateRoute(
        (prev) => ({
          ...prev,
          page: 'review',
          reviewTab: 'conflicts',
          eventId,
        }),
        historyMode,
      )
    },
    [updateRoute],
  )

  const handlePatientFiltersChange = useCallback(
    (patch: { branch?: string; stage?: string; q?: string }) => {
      updateRoute(
        (prev) => ({
          ...prev,
          page: 'patients',
          patientBranch: patch.branch !== undefined ? patch.branch : prev.patientBranch,
          patientStage: patch.stage !== undefined ? patch.stage : prev.patientStage,
          patientQuery: patch.q !== undefined ? patch.q : prev.patientQuery,
        }),
        'replace',
      )
    },
    [updateRoute],
  )

  const handleOpenPatient = useCallback(
    (patientId: string | null, tab: PatientDetailTab = 'dental3d', historyMode: 'push' | 'replace' = 'push') => {
      updateRoute(
        (prev) => ({
          ...prev,
          page: 'patients',
          patientId,
          patientTab: patientId ? tab : 'dental3d',
        }),
        historyMode,
      )
    },
    [updateRoute],
  )

  const handleOpenDiagnostics = useCallback(
    (patientId?: string) => {
      updateRoute(
        (prev) => ({
          ...prev,
          page: 'diagnostics',
          diagnosticsTab: 'agent',
          diagnosticsPatientId: patientId || null,
        }),
        'push',
      )
    },
    [updateRoute],
  )

  const handleOpenStaffManagement = useCallback(() => {
    updateRoute((prev) => ({ ...prev, page: 'staff' }), 'push')
  }, [updateRoute])

  const handleClearDiagnosticsPatient = useCallback(() => {
    updateRoute((prev) => ({ ...prev, diagnosticsPatientId: null }), 'replace')
  }, [updateRoute])

  const handleClearTraceFilter = useCallback(() => {
    updateRoute((prev) => ({ ...prev, traceId: null }), 'replace')
  }, [updateRoute])

  const handleConsumeInitialQuery = useCallback(() => {
    setPendingKnowledgeQuery(undefined)
  }, [])

  const handleInspectTrace = useCallback(
    (tid: string) => {
      handleNavigate('workbench', undefined, { traceId: tid })
    },
    [handleNavigate],
  )

  const handleTriggerSync = useCallback(async () => {
    setSyncing(true)
    try {
      await api.triggerIncrementalSync(session)
      toast.success(bi('已完成一轮增量水位线同步，正在刷新看板', 'Incremental watermark sync completed; refreshing dashboard'))
      await loadCoreData()
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : bi('触发增量同步失败', 'Failed to trigger incremental sync'))
    } finally {
      setSyncing(false)
    }
  }, [session, loadCoreData])

  const handleLogout = useCallback(async () => {
    try {
      await api.staffLogout()
    } catch {
      // 忽略网络错误，始终清理本地状态
    }
    toast.success(bi('已安全退出当前员工会话', 'Signed out safely'))
    transitionToLogin(null, 'login')
  }, [transitionToLogin])

  const handleBranchUpdated = useCallback(
    (updated: StaffSessionUser) => {
      clearAllBusinessMemory()
      applyAuthenticatedStaff(updated)
    },
    [clearAllBusinessMemory, applyAuthenticatedStaff],
  )

  const toasterCloseLabel = bi('关闭提示', 'Close notification', locale)
  const toasterContainerLabel = bi('操作提示', 'Notifications', locale)

  // === 阶段 1：启动鉴权校验占位 ===
  if (authPhase === 'checking') {
    return (
      <>
        <Toaster theme={hubTheme} position="bottom-center" richColors closeButton toastOptions={{closeButtonAriaLabel:toasterCloseLabel}} containerAriaLabel={toasterContainerLabel} expand={false} />
        <div className="min-h-screen bg-[#F2F6F8] flex items-center justify-center px-4">
          <div className="diag-panel px-8 py-6 text-center space-y-2">
            <p className="text-[15px] font-semibold text-[#17253A]">{bi('正在校验机构员工会话…', 'Verifying staff session…', locale)}</p>
            <p className="text-[13px] text-[#475569]">{bi('口腔医疗数据中台 · 受控访问门禁', 'Clinic Agent Data Hub · Controlled Access Gate', locale)}</p>
          </div>
        </div>
      </>
    )
  }

  // === 阶段 2：未登录（登录页 / 首次开通页） ===
  if (authPhase === 'unauthenticated' || !staffUser) {
    return (
      <>
        <Toaster theme={hubTheme} position="bottom-center" richColors closeButton toastOptions={{closeButtonAriaLabel:toasterCloseLabel}} containerAriaLabel={toasterContainerLabel} expand={false} />
        {authView === 'activate' ? (
          <StaffActivatePage
            initialEmployeeNo={activatePrefillEmp}
            onActivated={applyAuthenticatedStaff}
            onBackToLogin={() => {
              setAuthView('login')
              setLoginNotice(null)
              window.history.pushState(null, '', '/staff/login')
            }}
          />
        ) : (
          <StaffLoginPage
            noticeMessage={loginNotice}
            onLoginSuccess={applyAuthenticatedStaff}
            onGoActivate={(prefill) => {
              setActivatePrefillEmp(prefill)
              setAuthView('activate')
              window.history.pushState(null, '', '/staff/activate')
            }}
          />
        )}
      </>
    )
  }

  if (staffUser.role === 'IMAGING') {
    return (
      <main className="min-h-screen bg-[#F2F6F8] flex items-center justify-center px-4">
        <section className="diag-panel max-w-md px-8 py-7 space-y-3">
          <h1 className="text-[18px] font-semibold text-[#17253A]">{bi('使用诊所影像工作台', 'Use Clinic Imaging Workspace', locale)}</h1>
          <p className="text-[14px] text-slate-600">{bi('请从本门店的诊所入口登录，处理已授权的影像任务。', 'Please sign in via the Clinic Platform portal to manage authorized imaging tasks.', locale)}</p>
          <button type="button" className="pill-btn" onClick={() => void handleLogout()}>{bi('退出中台', 'Sign Out', locale)}</button>
        </section>
      </main>
    )
  }

  // === 阶段 3：多门店或未分配门店选择页（单门店沙箱自动跳过） ===
  if (needsBranchSelection) {
    return (
      <>
        <Toaster theme={hubTheme} position="bottom-center" richColors closeButton toastOptions={{closeButtonAriaLabel:toasterCloseLabel}} containerAriaLabel={toasterContainerLabel} expand={false} />
        <BranchSelectPage
          staff={staffUser}
          onBranchSelected={handleBranchUpdated}
          onLogout={() => void handleLogout()}
        />
      </>
    )
  }

  // === 阶段 4：已登录主控制台 ===
  const serviceDegraded = Boolean(
    healthError ||
      (overviewError && overviewError.phase !== 'forbidden') ||
      (agentCallsError && agentCallsError.phase !== 'forbidden') ||
      (cleaningFeedError && cleaningFeedError.phase !== 'forbidden'),
  )

  const pageFallback = (
    <div className="mac-card p-10 text-center text-[14px] text-slate-600">{bi('正在加载页面…', 'Loading view…', locale)}</div>
  )

  return (
    <>
      <Toaster theme={hubTheme} position="bottom-center" richColors closeButton toastOptions={{closeButtonAriaLabel:toasterCloseLabel}} containerAriaLabel={toasterContainerLabel} expand={false} />

      <FloatingShell
        activePage={route.page}
        onSelectPage={handleSelectPage}
        health={health}
        serviceDegraded={serviceDegraded}
        session={session}
        staffUser={staffUser}
        diagnosticsEnabled={diagnosticsEnabled}
        syncing={syncing}
        refreshing={refreshing}
        onOpenSpotlight={() => setSpotlightOpen(true)}
        onOpenDiagnostics={() => handleOpenDiagnostics()}
        onTriggerSync={handleTriggerSync}
        onRefresh={() => void loadCoreData()}
        onOpenSettings={() => setSettingsOpen(true)}
      >
        <Suspense fallback={pageFallback}>
          {route.page === 'workbench' && (
            <WorkbenchPage
              session={session}
              diagnosticsEnabled={diagnosticsEnabled}
              loading={!initialLoaded && refreshing}
              refreshing={refreshing}
              health={health}
              healthError={healthError}
              overview={overview}
              overviewError={overviewError}
              overviewUpdatedAt={overviewUpdatedAt}
              agentCalls={agentCalls}
              agentCallsError={agentCallsError}
              cleaningFeed={cleaningFeed}
              cleaningFeedError={cleaningFeedError}
              apps={apps}
              appsError={appsError}
              initialTraceFilter={route.traceId || undefined}
              onClearTraceFilter={handleClearTraceFilter}
              onNavigate={handleNavigate}
              onRefreshAll={() => void loadCoreData()}
            />
          )}

          {route.page === 'patients' && (
            <PatientsPage
              session={session}
              diagnosticsEnabled={diagnosticsEnabled}
              selectedPatientId={route.patientId}
              detailTab={route.patientTab}
              branchFilter={route.patientBranch}
              stageFilter={route.patientStage}
              searchQuery={route.patientQuery}
              onFiltersChange={handlePatientFiltersChange}
              onOpenPatient={handleOpenPatient}
              onDebugInDiagnostics={(pid) => handleOpenDiagnostics(pid)}
            />
          )}

          {route.page === 'knowledge' && (
            <KnowledgeAssetsPage
              session={session}
              activeTab={route.knowledgeTab}
              onTabChange={handleKnowledgeTabChange}
              initialQuery={pendingKnowledgeQuery}
              onConsumeInitialQuery={handleConsumeInitialQuery}
            />
          )}

          {route.page === 'review' && (
            <CleaningReviewPage
              session={session}
              urlEventId={route.eventId}
              onSelectEventId={handleSelectConflictEventId}
              onOpenPatient={(pid) => handleOpenPatient(pid, 'dental3d', 'push')}
            />
          )}

          {route.page === 'diagnostics' && (
            <DiagnosticsPage
              session={session}
              activeTab={route.diagnosticsTab}
              onTabChange={handleDiagnosticsTabChange}
              onBackToWorkbench={() => handleSelectPage('workbench')}
              onOpenSettings={() => setSettingsOpen(true)}
              onInspectTrace={handleInspectTrace}
              initialPatientId={route.diagnosticsPatientId}
              onClearInitialPatientId={handleClearDiagnosticsPatient}
              onCapabilitiesResolved={setDiagnosticsCapabilities}
            />
          )}

          {route.page === 'staff' &&
            (staffUser.role === 'ADMIN' ? (
              <StaffManagementPage
                currentStaff={staffUser}
                onBackToWorkbench={() => handleSelectPage('workbench')}
              />
            ) : (
              <div className="mac-card p-10 text-center space-y-3">
                <p className="text-[16px] font-semibold text-slate-900">{bi('无权访问员工管理', 'Access Restricted: Staff Management', locale)}</p>
                <p className="text-[14px] text-slate-600">{bi('仅机构管理员 (ADMIN) 可查看与管理员工工号及授权状态。', 'Only Institution Administrators (ADMIN) can manage staff accounts and branch permissions.', locale)}</p>
                <button
                  type="button"
                  onClick={() => handleSelectPage(staffUser.role === 'FRONT_DESK' ? 'patients' : 'workbench')}
                  className="rounded-xl bg-[#0D9488] px-4 py-2 text-[14px] font-semibold text-white hover:bg-[#0F766E] cursor-pointer"
                >
                  {bi('返回业务工作区', 'Return to Workspace', locale)}
                </button>
              </div>
            ))}
        </Suspense>
      </FloatingShell>

      <SpotlightCommand
        open={spotlightOpen}
        onOpenChange={setSpotlightOpen}
        session={session}
        diagnosticsEnabled={diagnosticsEnabled}
        onNavigate={handleNavigate}
        onTriggerSync={handleTriggerSync}
        onOpenSettings={() => setSettingsOpen(true)}
      />

      <SessionSettingsDrawer
        open={settingsOpen}
        onOpenChange={setSettingsOpen}
        staff={staffUser}
        health={health}
        diagnosticsEnabled={diagnosticsEnabled}
        onBranchChanged={handleBranchUpdated}
        onOpenStaffManagement={staffUser.role === 'ADMIN' ? handleOpenStaffManagement : undefined}
        onOpenDiagnostics={
          staffUser.role === 'ADMIN' && (diagnosticsEnabled || staffUser.diagnostics_allowed)
            ? () => handleOpenDiagnostics()
            : undefined
        }
        onLogout={handleLogout}
      />
    </>
  )
}
