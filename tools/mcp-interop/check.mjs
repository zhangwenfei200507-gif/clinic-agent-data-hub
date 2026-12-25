import { Client, StreamableHTTPClientTransport } from '@modelcontextprotocol/client';
import { StdioClientTransport } from '@modelcontextprotocol/client/stdio';

const env = process.env;
const EXPECTED_VERSION = '2026-07-28';
const EXPECTED_TOOLS = ['query_verified_pricing_and_inventory', 'search_grounded_medical_sop'];
const EXPECTED_BRANCH = env.MCP_TEST_BRANCH_ID || 'BRANCH_DEMO_01';
const EXPECTED_SCALING_PRICE = env.MCP_EXPECTED_SCALING_PRICE ? Number(env.MCP_EXPECTED_SCALING_PRICE) : null;
const TARGET_URL = env.MCP_PROBE_URL || `${env.CLINIC_HUB_URL}/mcp`;
const MODES = env.MCP_MODES ? env.MCP_MODES.split(',').filter(Boolean) : ['http', 'stdio'];

const redact = (msg) => {
  let out = String(msg ?? '');
  if (env.MCP_API_KEY) {
    out = out.replaceAll(env.MCP_API_KEY, '[redacted]');
  }
  return out;
};

const isClientParseError = (err) => {
  const m = String(err?.message || err || '');
  return (
    m.includes('Invalid result for') ||
    m.includes('invalid_type') ||
    m.includes('invalid_value') ||
    m.includes('ZodError') ||
    m.includes('Unexpected token') ||
    m.includes('JSON')
  );
};

async function probeRawHttpDiscover() {
  const res = await fetch(TARGET_URL, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Accept: 'application/json, text/event-stream',
      'X-API-Key': env.MCP_API_KEY || '',
      'X-Operator-Role': 'FRONT_DESK',
      'X-Operator-Id': 'QA_SDK',
      'X-Agent-Id': 'QA_SDK',
      'MCP-Protocol-Version': EXPECTED_VERSION,
      'Mcp-Method': 'server/discover',
    },
    body: JSON.stringify({
      jsonrpc: '2.0',
      id: 'raw-discover-probe',
      method: 'server/discover',
      params: {
        _meta: {
          'io.modelcontextprotocol/protocolVersion': EXPECTED_VERSION,
          'io.modelcontextprotocol/clientCapabilities': {},
          clientInfo: { name: 'clinic-qa-raw-discover', version: '1.0.0' },
        },
      },
    }),
  });
  const body = await res.json();
  const r = body?.result || {};
  const ok =
    res.status === 200 &&
    r.resultType === 'complete' &&
    r.protocolVersion === EXPECTED_VERSION &&
    typeof r.ttlMs === 'number' &&
    Number.isInteger(r.ttlMs) &&
    r.ttlMs >= 0 &&
    (r.cacheScope === 'private' || r.cacheScope === 'public');
  return {
    ok,
    http_status: res.status,
    resultType: r.resultType ?? null,
    protocolVersion: r.protocolVersion ?? null,
    ttlMs: r.ttlMs ?? null,
    cacheScope: r.cacheScope ?? null,
  };
}

async function runMode(mode) {
  const client = new Client(
    { name: 'clinic-qa', version: '1.0.0' },
    { versionNegotiation: { mode: { pin: EXPECTED_VERSION }, probe: { timeoutMs: 15000 } } }
  );

  const transport =
    mode === 'http'
      ? new StreamableHTTPClientTransport(new URL(TARGET_URL), {
          requestInit: {
            headers: {
              'X-API-Key': env.MCP_API_KEY,
              'X-Operator-Role': 'FRONT_DESK',
              'X-Operator-Id': 'QA_SDK',
              'X-Agent-Id': 'QA_SDK',
            },
          },
        })
      : new StdioClientTransport({
          command: env.TEST_PYTHON,
          args: ['-m', 'dental_hub.mcp_server.mcp_stdio', '--role', 'FRONT_DESK'],
          env: { ...env },
          stderr: 'ignore',
        });

  const actions = {};
  try {
    await client.connect(transport, { timeout: 20000 });
    const negotiated = client.getNegotiatedProtocolVersion();
    const discoverOk = negotiated === EXPECTED_VERSION;
    actions.discover = {
      ok: discoverOk,
      client_parse_failed: false,
      detail: { protocolVersion: negotiated },
      error: discoverOk ? null : `协议版本不匹配: ${negotiated}`,
    };

    const ops = {
      tools: async () => {
        const resp = await client.listTools();
        const names = (resp.tools || []).map((x) => x.name).sort();
        const exact =
          names.length === EXPECTED_TOOLS.length &&
          names.every((n, i) => n === EXPECTED_TOOLS[i]);
        if (!exact) {
          throw new Error(`工具列表与授权集合不符: actual=${JSON.stringify(names)} expected=${JSON.stringify(EXPECTED_TOOLS)}`);
        }
        return { tools: names, ttlMs: resp.ttlMs, cacheScope: resp.cacheScope };
      },
      templates: async () => {
        const resp = await client.listResourceTemplates();
        const list = resp.resourceTemplates || [];
        if (!Array.isArray(list) || list.length < 5) {
          throw new Error(`资源模板数量不足: ${list.length}`);
        }
        return { count: list.length, ttlMs: resp.ttlMs, cacheScope: resp.cacheScope };
      },
      resources: async () => {
        const resp = await client.listResources();
        if (!Array.isArray(resp.resources)) {
          throw new Error('resources 字段非数组');
        }
        return { count: resp.resources.length, ttlMs: resp.ttlMs, cacheScope: resp.cacheScope };
      },
      pricingResource: async () => {
        const uri = `dental-hub://pricing/${EXPECTED_BRANCH}/active`;
        const resp = await client.readResource({ uri });
        const contents = resp.contents || [];
        if (contents.length < 1 || !contents[0]?.text) {
          throw new Error('价目资源返回内容为空');
        }
        const parsed = JSON.parse(contents[0].text);
        if (parsed.branch_id !== EXPECTED_BRANCH) {
          throw new Error(`价目门店不符: ${parsed.branch_id} != ${EXPECTED_BRANCH}`);
        }
        if (!parsed.version_hash) {
          throw new Error('价目资源缺少 version_hash');
        }
        const items = parsed.items || [];
        const scaling = items.find((it) => String(it.item_name || '').includes('洗牙') || String(it.item_name || '').includes('洁治'));
        if (!scaling) {
          throw new Error('价目资源中未找到洗牙/洁治项目');
        }
        const gotPrice = Number(scaling.effective_price ?? scaling.standard_price ?? NaN);
        if (EXPECTED_SCALING_PRICE !== null && Math.abs(gotPrice - EXPECTED_SCALING_PRICE) > 0.01) {
          throw new Error(`价目资源金额与隔离库不一致: got=${gotPrice} expected=${EXPECTED_SCALING_PRICE}`);
        }
        return {
          contents_count: contents.length,
          branch_id: parsed.branch_id,
          version_hash: parsed.version_hash,
          scaling_price: gotPrice,
          ttlMs: resp.ttlMs,
          cacheScope: resp.cacheScope,
        };
      },
      prompts: async () => {
        const resp = await client.listPrompts();
        const names = (resp.prompts || []).map((p) => p.name);
        if (!names.includes('clinic_patient_triage')) {
          throw new Error(`提示词列表缺少 clinic_patient_triage: ${JSON.stringify(names)}`);
        }
        return { count: names.length, names, ttlMs: resp.ttlMs, cacheScope: resp.cacheScope };
      },
      prompt: async () => {
        const resp = await client.getPrompt({
          name: 'clinic_patient_triage',
          arguments: { patient_portal: 'true' },
        });
        const msgs = resp.messages || [];
        if (msgs.length < 1) {
          throw new Error('prompts/get 返回空消息列表');
        }
        const roles = msgs.map((m) => m.role);
        if (!roles.every((r) => r === 'user' || r === 'assistant')) {
          throw new Error(`存在非法公开角色: ${JSON.stringify(roles)}`);
        }
        const combinedText = msgs.map((m) => m.content?.text || '').join('\n');
        const forbidden = ['严禁内部短码泄漏', 'chunk:', 'raw:', '[依据:', 'SYSTEM_ONLY', '内部风控指令'];
        for (const token of forbidden) {
          if (combinedText.includes(token)) {
            throw new Error(`公开提示词泄漏内部标识: ${token}`);
          }
        }
        return { messages_count: msgs.length, roles, text_len: combinedText.length };
      },
      price: async () => {
        const resp = await client.callTool({
          name: 'query_verified_pricing_and_inventory',
          arguments: { keyword: '洗牙' },
        });
        const sc = resp.structuredContent || {};
        if (sc.status !== 'success') {
          throw new Error(`查价工具状态异常: ${sc.status}`);
        }
        const items = sc.data?.items || [];
        if (items.length < 1) {
          throw new Error('查价工具未返回洗牙条目');
        }
        const gotPrice = Number(items[0].effective_price ?? items[0].standard_price ?? NaN);
        if (EXPECTED_SCALING_PRICE !== null && Math.abs(gotPrice - EXPECTED_SCALING_PRICE) > 0.01) {
          throw new Error(`查价工具金额与隔离库不一致: got=${gotPrice} expected=${EXPECTED_SCALING_PRICE}`);
        }
        return { status: sc.status, item_count: items.length, unit_price: gotPrice };
      },
      search: async () => {
        const resp = await client.callTool({
          name: 'search_grounded_medical_sop',
          arguments: { query: '根管治疗', include_terms: true },
        });
        const sc = resp.structuredContent || {};
        const engine = sc.data?.terminology?.engine;
        const hasProc = JSON.stringify(sc.data || {}).includes('PROC_ROOT_CANAL');
        const items = sc.data?.items || [];
        const traceable = items.length > 0 && items.every((it) => Boolean(it.chunk_id && it.doc_code));
        if (sc.status !== 'success' || engine !== 'rust' || !hasProc || !traceable) {
          throw new Error(
            `检索断言失败: status=${sc.status} engine=${engine} hasProc=${hasProc} items=${items.length} traceable=${traceable}`
          );
        }
        return {
          status: sc.status,
          engine,
          has_proc_root_canal: hasProc,
          items_count: items.length,
          traceable_all: traceable,
          first_chunk_id: items[0]?.chunk_id || null,
        };
      },
    };

    for (const [name, op] of Object.entries(ops)) {
      try {
        const detail = await op();
        actions[name] = { ok: true, client_parse_failed: false, detail, error: null };
      } catch (err) {
        actions[name] = {
          ok: false,
          client_parse_failed: isClientParseError(err),
          detail: null,
          error: redact(err?.message || err).slice(0, 600),
        };
      }
    }
  } catch (err) {
    actions.discover = {
      ok: false,
      client_parse_failed: isClientParseError(err),
      detail: null,
      error: redact(err?.message || err).slice(0, 600),
    };
  } finally {
    try {
      await client.close();
    } catch {
      // ignore close errors
    }
  }

  const passed = Object.values(actions).filter((a) => a.ok).length;
  const total = 9;
  return { mode, passed, total, actions };
}

async function main() {
  const report = {
    sdk_package: '@modelcontextprotocol/client@2.6.0',
    expected_protocol_version: EXPECTED_VERSION,
    raw_http_discover: null,
    transports: {},
    total_passed: 0,
    total_actions: MODES.length * 9,
  };

  if (MODES.includes('http')) {
    try {
      report.raw_http_discover = await probeRawHttpDiscover();
    } catch (err) {
      report.raw_http_discover = { ok: false, error: redact(err?.message || err).slice(0, 400) };
    }
  }

  for (const mode of MODES) {
    const res = await runMode(mode);
    report.transports[mode] = res;
    report.total_passed += res.passed;
  }

  process.stdout.write(JSON.stringify(report, null, 2) + '\n');
}

main().catch((err) => {
  process.stderr.write(redact(err?.stack || err) + '\n');
  process.exit(1);
});
