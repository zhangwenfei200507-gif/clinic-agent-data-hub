import { useEffect, useRef, useState } from 'react'
import { CheckCircle2, ChevronDown, Copy, Info, Play, Plug, Terminal, Wrench, XCircle } from 'lucide-react'
import { toast } from 'sonner'
import { formatLocalizedDateTime, useI18n } from '../../../../shared/i18n'
import { localizeClinicalText, localizeToolLabel } from '../../../../shared/i18nData'
import { api, classifyApiError, isAbortError, type RequestErrorInfo } from '../../lib/api'
import { cn } from '../../lib/utils'
import type { DiagnosticMcpConfigResponse, DiagnosticMcpProbeResponse, OperatorRole, OperatorSession } from '../../types/api'
import { ServiceStateBanner, StatusBadge } from '../StatusBadge'

interface McpConnectionPanelProps {
  session: OperatorSession
}

function sanitizeJsonValueForEn(value: unknown): unknown {
  if (typeof value === 'string') {
    return /[\u4e00-\u9fff]/.test(value) ? localizeClinicalText(value, 'en') : value
  }
  if (Array.isArray(value)) {
    return value.map(sanitizeJsonValueForEn)
  }
  if (value && typeof value === 'object') {
    const out: Record<string, unknown> = {}
    for (const [k, v] of Object.entries(value as Record<string, unknown>)) {
      out[k] = sanitizeJsonValueForEn(v)
    }
    return out
  }
  return value
}

export function McpConnectionPanel({ session }: McpConnectionPanelProps) {
  const { locale, isEn, bi } = useI18n()
  const sessionKey = `${session.tenantId}|${session.branchId}|${session.operatorId}|${session.operatorRole}|${session.apiKey}|${session.bearerToken}`

  const [probeRole, setProbeRole] = useState<OperatorRole>(session.operatorRole)
  const [config, setConfig] = useState<DiagnosticMcpConfigResponse | null>(null)
  const [configError, setConfigError] = useState<RequestErrorInfo | null>(null)
  const [templateMode, setTemplateMode] = useState<'http' | 'stdio'>('http')

  const [probing, setProbing] = useState(false)
  const [probeError, setProbeError] = useState<RequestErrorInfo | null>(null)
  const [probeResult, setProbeResult] = useState<DiagnosticMcpProbeResponse | null>(null)
  const [expandedTools, setExpandedTools] = useState<Record<string, boolean>>({})

  const probeSeqRef = useRef(0)
  const probeAbortRef = useRef<AbortController | null>(null)

  // 加载脱敏接入配置模板
  useEffect(() => {
    const controller = new AbortController()
    setConfigError(null)
    setConfig(null)
    void api
      .getDiagnosticsMcpConfig(session, controller.signal)
      .then((res) => {
        if (!controller.signal.aborted) {
          setConfig(res)
          setProbeRole(res.probe_roles?.[0] ?? session.operatorRole)
        }
      })
      .catch((err) => {
        if (!isAbortError(err)) {
          setConfig(null)
          setConfigError(classifyApiError(err, bi('加载 MCP 接入配置模板失败', 'Failed to load MCP connection templates')))
        }
      })
    return () => controller.abort()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sessionKey])

  // 角色或凭证变化时清除旧检测结果并中止在途检测
  useEffect(() => {
    probeSeqRef.current += 1
    probeAbortRef.current?.abort()
    setProbing(false)
    setProbeResult(null)
    setProbeError(null)
    setExpandedTools({})
  }, [sessionKey, probeRole])

  useEffect(() => {
    return () => {
      probeAbortRef.current?.abort()
    }
  }, [])

  const handleProbe = async () => {
    if (probing) return
    probeAbortRef.current?.abort()
    const controller = new AbortController()
    probeAbortRef.current = controller
    const seq = ++probeSeqRef.current

    setProbing(true)
    setProbeError(null)
    try {
      const res = await api.probeDiagnosticsMcp(session, { target_role: probeRole }, controller.signal)
      if (controller.signal.aborted || seq !== probeSeqRef.current) return
      setProbeResult(res)
    } catch (err) {
      if (!isAbortError(err) && seq === probeSeqRef.current) {
        setProbeResult(null)
        setProbeError(classifyApiError(err, bi('MCP 连接检测请求失败', 'MCP connection probe failed')))
      }
    } finally {
      if (seq === probeSeqRef.current) setProbing(false)
    }
  }

  const formatTemplateJson = () => {
    if (!config) return ''
    const raw = templateMode === 'http' ? config.streamable_http : config.stdio_template.mcp_json
    const payload = isEn ? sanitizeJsonValueForEn(raw) : raw
    return JSON.stringify(payload, null, 2)
  }

  const handleCopyTemplate = async () => {
    if (!config) return
    const payload = formatTemplateJson()
    try {
      await navigator.clipboard.writeText(payload)
      toast.success(
        isEn
          ? `Copied sanitized ${templateMode === 'http' ? 'HTTP' : 'stdio'} config template`
          : `已复制 ${templateMode === 'http' ? 'HTTP' : 'stdio'} 脱敏配置模板`,
      )
    } catch {
      toast.error(
        bi(
          '剪贴板写入失败，请手动选中代码框复制',
          'Clipboard write failed; please select and copy from the code block manually',
        ),
      )
    }
  }

  const toggleTool = (name: string) => {
    setExpandedTools((prev) => ({ ...prev, [name]: !prev[name] }))
  }

  const localizedProbeError =
    probeError && isEn ? { ...probeError, message: localizeClinicalText(probeError.message, 'en') } : probeError
  const localizedConfigError =
    configError && isEn ? { ...configError, message: localizeClinicalText(configError.message, 'en') } : configError

  const rawFailureDetail =
    probeResult?.discover.error_message ||
    probeResult?.tools_list.error_message ||
    probeResult?.resource_read?.error_message ||
    ''

  return (
    <div id="diag-panel-mcp" role="tabpanel" aria-labelledby="diag-tab-mcp" className="space-y-4 min-w-0">
      {/* 1. 连接检测卡 */}
      <section className="diag-panel p-5 space-y-4 min-w-0" aria-live="polite">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 pb-3 border-b border-[#D9E3EC]">
          <div className="flex items-center gap-2">
            <Plug className="h-4.5 w-4.5 text-[#0F766E]" />
            <h2 className="text-[16px] leading-6 font-bold text-[#17253A]">
              {bi('连接检测（HTTP MCP）', 'Connection Probe (HTTP MCP)')}
            </h2>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <label className="inline-flex items-center gap-1.5 text-[13px] text-[#475569]">
              <span className="whitespace-nowrap">{bi('检测角色', 'Probe Role')}</span>
              <select
                aria-label={bi('MCP 检测角色', 'MCP Probe Role')}
                value={probeRole}
                disabled={probing || (config?.probe_roles?.length ?? 0) < 2}
                onChange={(e) => setProbeRole(e.target.value as OperatorRole)}
                className="min-h-[44px] rounded-xl border border-[#D9E3EC] bg-white px-3 py-1.5 text-[13px] font-mono text-[#17253A]"
              >
                {(config?.probe_roles ?? [session.operatorRole]).map((role) => (
                  <option key={role} value={role}>
                    {role}
                  </option>
                ))}
              </select>
            </label>

            <button
              type="button"
              disabled={probing || !config}
              onClick={() => void handleProbe()}
              className="min-h-[44px] inline-flex items-center justify-center gap-2 rounded-xl bg-[#0F766E] px-4 py-2 text-[14px] font-semibold text-white hover:bg-[#115E59] disabled:opacity-50 cursor-pointer whitespace-nowrap"
            >
              <Play className="h-4 w-4" />
              <span>{probing ? bi('检测中…', 'Probing…') : bi('检测连接', 'Run Probe')}</span>
            </button>
          </div>
        </div>

        {localizedProbeError ? (
          <ServiceStateBanner
            error={localizedProbeError}
            title={bi('MCP 探测接口异常', 'MCP Probe Endpoint Error')}
            onRetry={() => void handleProbe()}
            retrying={probing}
          />
        ) : !probeResult ? (
          <div className="rounded-xl border border-dashed border-[#D9E3EC] bg-[#F2F6F8]/60 px-4 py-6 text-center text-[13px] text-[#475569]">
            {bi(
              '点击「检测连接」按标准 MCP (2026-07-28) 依次执行服务发现（server/discover）、工具列表读取（tools/list）与授权只读资源验证（resources/read）。',
              'Click "Run Probe" to execute standard MCP (2026-07-28) server discovery (server/discover), tool listing (tools/list), and authorized read-only resource check (resources/read).',
            )}
          </div>
        ) : (
          <div className="space-y-3">
            <div className="rounded-xl border border-[#D9E3EC] divide-y divide-[#D9E3EC]/70 text-[14px]">
              <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-3">
                <span className="text-[#475569] font-medium">
                  {bi('服务发现 (server/discover)', 'Server Discovery (server/discover)')}
                </span>
                <div className="flex items-center gap-2">
                  {probeResult.discover.status === 'passed' ? (
                    <>
                      <CheckCircle2 className="h-4 w-4 text-[#047857]" />
                      <span className="font-semibold text-[#047857]">
                        {bi('已通过', 'Passed')} · {probeResult.discover.protocol_version}
                      </span>
                    </>
                  ) : (
                    <>
                      <XCircle className="h-4 w-4 text-[#DC2626]" />
                      <span className="font-semibold text-[#DC2626]">{bi('未通过', 'Failed')}</span>
                    </>
                  )}
                </div>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-3">
                <span className="text-[#475569] font-medium">
                  {bi('可见工具 (tools/list)', 'Visible Tools (tools/list)')}
                </span>
                {probeResult.tools_list.status === 'passed' ? (
                  <span className="font-mono font-bold text-[#17253A] tabular-nums">
                    {isEn
                      ? `${probeResult.tools_list.count ?? probeResult.tools.length} tools (Role ${probeResult.effective_role})`
                      : `${probeResult.tools_list.count ?? probeResult.tools.length} 个（角色 ${probeResult.effective_role}）`}
                  </span>
                ) : probeResult.tools_list.status === 'skipped' ? (
                  <StatusBadge
                    tone="neutral"
                    label={bi('已跳过（发现阶段失败已停止）', 'Skipped (stopped after discovery failure)')}
                    compact
                  />
                ) : (
                  <StatusBadge tone="conflict" label={bi('列表读取失败', 'Failed to list tools')} compact />
                )}
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-3">
                <span className="text-[#475569] font-medium">
                  {bi('授权只读资源 (resources/read)', 'Authorized Resource (resources/read)')}
                </span>
                {probeResult.resource_read?.status === 'passed' ? (
                  <span className="font-mono text-[12px] font-semibold text-[#047857] truncate max-w-[360px]">
                    {bi('已通过', 'Passed')} · {probeResult.resource_read.uri}
                  </span>
                ) : probeResult.resource_read?.status === 'skipped' ? (
                  <StatusBadge tone="neutral" label={bi('已跳过', 'Skipped')} compact />
                ) : (
                  <StatusBadge tone="conflict" label={bi('资源校验失败', 'Resource check failed')} compact />
                )}
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-2.5 text-[12px] text-[#475569] font-mono">
                <span className="truncate">
                  {bi('探测地址：', 'Probe URL: ')}
                  {probeResult.probe_url}
                </span>
                <span className="tabular-nums">
                  {bi('耗时 ', 'Latency ')}
                  {probeResult.latency_ms} ms · {formatLocalizedDateTime(probeResult.checked_at, locale)}
                </span>
              </div>
            </div>

            {rawFailureDetail && (
              <div
                role="alert"
                className="rounded-xl border border-[#FCA5A5] bg-[#FEF2F2] px-4 py-3 text-[13px] text-[#991B1B]"
              >
                <strong>{bi('检测失败详情：', 'Probe Failure Details: ')}</strong>
                {isEn ? localizeClinicalText(rawFailureDetail, 'en') : rawFailureDetail}
              </div>
            )}
          </div>
        )}
      </section>

      {/* 2. 接入配置卡（HTTP / stdio 脱敏模板） */}
      <section className="diag-panel p-5 space-y-4 min-w-0">
        <div className="flex flex-wrap items-center justify-between gap-3 pb-3 border-b border-[#D9E3EC]">
          <div className="flex items-center gap-2">
            <Terminal className="h-4.5 w-4.5 text-[#0F766E]" />
            <h2 className="text-[16px] leading-6 font-bold text-[#17253A]">
              {bi('接入配置（脱敏模板）', 'Connection Config (Sanitized Template)')}
            </h2>
          </div>

          <div className="flex items-center gap-2">
            <div
              className="inline-flex rounded-xl border border-[#D9E3EC] bg-[#F2F6F8] p-1"
              role="group"
              aria-label={bi('接入方式切换', 'Switch Transport Mode')}
            >
              <button
                type="button"
                onClick={() => setTemplateMode('http')}
                className={cn(
                  'min-h-[36px] rounded-lg px-3.5 text-[13px] font-semibold cursor-pointer transition-colors',
                  templateMode === 'http' ? 'bg-[#0F766E] text-white' : 'text-[#475569] hover:text-[#17253A]',
                )}
              >
                HTTP
              </button>
              <button
                type="button"
                onClick={() => setTemplateMode('stdio')}
                className={cn(
                  'min-h-[36px] rounded-lg px-3.5 text-[13px] font-semibold cursor-pointer transition-colors',
                  templateMode === 'stdio' ? 'bg-[#0F766E] text-white' : 'text-[#475569] hover:text-[#17253A]',
                )}
              >
                stdio
              </button>
            </div>

            <button
              type="button"
              disabled={!config}
              onClick={() => void handleCopyTemplate()}
              className="min-h-[44px] inline-flex items-center gap-1.5 rounded-xl border border-[#D9E3EC] bg-white px-3.5 py-2 text-[13px] font-semibold text-[#17253A] hover:border-[#0F766E] disabled:opacity-50 cursor-pointer"
            >
              <Copy className="h-4 w-4 text-[#0F766E]" />
              <span>{bi('复制模板', 'Copy Template')}</span>
            </button>
          </div>
        </div>

        {localizedConfigError ? (
          <ServiceStateBanner error={localizedConfigError} compact />
        ) : !config ? (
          <p className="text-[13px] text-[#475569]">{bi('正在加载接入模板…', 'Loading connection templates…')}</p>
        ) : (
          <div className="space-y-3">
            <div className="rounded-lg border border-[#D9E3EC] bg-[#F2F6F8]/70 px-3.5 py-2 text-[12px] text-[#475569] flex items-start gap-2">
              <Info className="h-4 w-4 text-[#0F766E] shrink-0 mt-0.5" />
              <span>
                {templateMode === 'http'
                  ? isEn
                    ? 'Sanitized HTTP MCP (2026-07-28) template with credential placeholders. Obtain active app credentials from Workbench -> Credentials before connecting external MCP clients.'
                    : config.probe_scope_note
                  : isEn
                    ? `Run in target MCP client working directory ${config.stdio_template.working_directory}: ${config.stdio_template.command} ${config.stdio_template.args.join(' ')} (the probe above covers HTTP endpoints only).`
                    : `请在目标 MCP 客户端本机工作目录 ${config.stdio_template.working_directory} 下运行：${config.stdio_template.command} ${config.stdio_template.args.join(' ')}（上方检测仅覆盖 HTTP 端点）。`}
              </span>
            </div>

            <pre className="overflow-x-auto rounded-xl bg-slate-900 p-4 text-[12px] leading-relaxed text-slate-100 font-mono">
              {formatTemplateJson()}
            </pre>
          </div>
        )}
      </section>

      {/* 3. 当前角色可见工具列表 */}
      <section className="diag-panel p-5 space-y-3 min-w-0">
        <div className="flex flex-wrap items-center justify-between gap-2 pb-2 border-b border-[#D9E3EC]">
          <div className="flex items-center gap-2">
            <Wrench className="h-4.5 w-4.5 text-[#0F766E]" />
            <h2 className="text-[16px] leading-6 font-bold text-[#17253A]">
              {bi('当前角色可见工具', 'Visible Tools for Active Role')}
            </h2>
          </div>
          {probeResult && probeResult.tools_list.status === 'passed' && (
            <span className="font-mono text-[12px] text-[#475569] tabular-nums">
              {isEn
                ? `${probeResult.effective_role} · ${probeResult.tools.length} tools`
                : `${probeResult.effective_role} · 共 ${probeResult.tools.length} 个`}
            </span>
          )}
        </div>

        {!probeResult ? (
          <p className="text-[13px] text-[#475569] py-4 text-center">
            {bi(
              '尚未执行检测，请点击上方「检测连接」拉取当前身份实际可见工具列表。',
              'No probe executed yet. Click "Run Probe" above to enumerate tools visible to this role.',
            )}
          </p>
        ) : probeResult.tools_list.status !== 'passed' ? (
          <p className="text-[13px] text-[#991B1B] py-4 text-center">
            {isEn
              ? `Failed to retrieve tool list (Status: ${probeResult.tools_list.status === 'skipped' ? 'Skipped after initialization failure' : 'Request failed'}).`
              : `工具列表未获取成功（状态：${probeResult.tools_list.status === 'skipped' ? '初始化失败已跳过' : '请求失败'}）。`}
          </p>
        ) : probeResult.tools.length === 0 ? (
          <p className="text-[13px] text-[#475569] py-4 text-center">
            {bi(
              '当前检测角色下可见工具列表为空（0 个可用工具）。',
              'No tools visible for the selected role (0 available tools).',
            )}
          </p>
        ) : (
          <div className="divide-y divide-[#D9E3EC]/70 rounded-xl border border-[#D9E3EC] overflow-hidden">
            {probeResult.tools.map((tool) => {
              const open = Boolean(expandedTools[tool.name])
              const toolDesc = tool.description
                ? isEn
                  ? localizeClinicalText(tool.description, 'en')
                  : tool.description
                : ''
              const toolDisplayLabel = isEn ? localizeToolLabel(tool.name, undefined, 'en') : ''
              const schemaPayload = isEn ? sanitizeJsonValueForEn(tool.inputSchema || {}) : tool.inputSchema || {}
              return (
                <div key={tool.name} className="bg-white">
                  <button
                    type="button"
                    aria-expanded={open}
                    onClick={() => toggleTool(tool.name)}
                    className="w-full min-h-[44px] px-4 py-3 flex items-center justify-between gap-3 text-left hover:bg-[#F2F6F8]/60 cursor-pointer"
                  >
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-mono text-[13px] font-bold text-[#17253A] break-all">{tool.name}</span>
                        {isEn && toolDisplayLabel && (
                          <span className="text-[12px] font-medium text-[#0F766E]">{toolDisplayLabel}</span>
                        )}
                      </div>
                      {toolDesc && <div className="mt-0.5 text-[12px] text-[#475569] line-clamp-1">{toolDesc}</div>}
                    </div>
                    <ChevronDown
                      className={cn('h-4 w-4 text-[#475569] shrink-0 transition-transform', open && 'rotate-180')}
                    />
                  </button>
                  {open && (
                    <div className="border-t border-[#D9E3EC]/70 bg-[#F2F6F8]/50 px-4 py-3 space-y-2">
                      {toolDesc && <p className="text-[13px] text-[#17253A] leading-relaxed">{toolDesc}</p>}
                      <div>
                        <div className="text-[11px] font-semibold text-[#475569] mb-1">
                          {bi('输入结构 (inputSchema)', 'Input Schema (inputSchema)')}
                        </div>
                        <pre className="overflow-x-auto rounded-lg bg-slate-900 p-3 text-[11px] text-slate-100 font-mono leading-relaxed">
                          {JSON.stringify(schemaPayload, null, 2)}
                        </pre>
                      </div>
                    </div>
                  )}
                </div>
              )
            })}
          </div>
        )}
      </section>
    </div>
  )
}
