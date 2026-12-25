# Rust 与 MCP 在口腔诊所项目中的应用和验收方案

核对日期为 2026-12-21。适用范围为本机合成数据、数据中台 5173 / 8090、诊所 5174 / 8091。本次只核对代码、复测和编写文档。未修改业务代码、切换运行配置、调用外部模型或重启在线进程。

## 1. 结论与技术分工

建议保留两个技术选型。优先解决诊所影像端的 Rust 静默回退和 MCP 普通 JSON 回执校验问题。两条问题都能复现，当前不能签署全链路通过。

假设患者问「报价38元要补牙」。金额需要从门店价目中查询，38 也恰好是一个合法牙号。MCP 让客服在授权范围内查到门店价目，Rust 负责分辨金额、牙位和引用。医生签发才产生可向患者发布的检查结果。仅查到词条、生成检查建议或输出一句模型回复，都不能证明患者接受过治疗。

| 层次 | 旧版可核实基线 | 当前实现 | 验收依据 |
|---|---|---|---|
| 原生计算 | 仓库旧记录 [rust-mcp.md](rust-mcp.md) 描述 dental_terms，主要匹配术语 | dental_core 0.2.0 包含 4 个业务包和 1 个 PyO3 接口包，由 Python 进程内调用 | 用同一批带人工预期的样本核对结果、误报、耗时和实际调用函数 |
| 中台接入 | 旧记录有 11 个注册工具，聊天另走原有 SSE | 在线网关有 18 个注册工具，目录和档案走资源，咨询可走 MCP 进度流，角色提示词共用模板 | 核对实际授权列表、请求与回执、数据库变化、调用链。工具数量只表示覆盖面 |
| 后台与业务 | 旧版用词典为清洗提供候选 | Worker 在事务中调用 submit_interaction_feedback，Rust 冲突规则参与裁决，Python 负责持久化 | 同一条任务重复投递，只生成一份有效事实，能追溯到原始消息和说话人 |

### Rust 实际参与哪些计算

- [dental-fdi](../../native/dental_core/crates/dental-fdi/src/lib.rs) 解析牙号、否定、治疗计划和文本位置。[证据高亮](../../src/dental_hub/pipelines/evidence.py) 把字符位置交给前端。需要同时检查中文、Emoji 和 UTF-16 偏移。
- [dental-terms](../../native/dental_core/crates/dental-terms/src/lib.rs) 使用 Aho-Corasick、二元字符索引和 ArcSwap 更新词典。[混合检索](../../src/dental_hub/knowledge/hybrid_search.py) 把向量、全文和词条候选交给 RRF 合并排序。数据库承担召回，向量模型生成嵌入。术语命中不等于知识答案正确。
- [dental-privacy](../../native/dental_core/crates/dental-privacy/src/lib.rs) 处理标识信息、审计 JSON 与患者可见引用。[中台入口](../../src/dental_hub/edge_privacy/deidentifier.py) 和诊所入口需分别验证。
- [响应校验](../../src/dental_hub/mcp_server/guardrails.py) 使用内核检查报价、引用和禁忌规则。[回流清洗](../../src/dental_hub/pipelines/feedback_cleaner.py) 调用 judge_bitemporal_conflict，[牙位组装](../../src/dental_hub/mcp_server/dental_twin.py) 调用 reconcile_dental_twin。最终结果还取决于 Python 的来源、可信度、签发和事务逻辑。
- [dental-core-py](../../native/dental_core/crates/dental-core-py/src/lib.rs) 是 Python 与 Rust 的接口。Rust 处理这里的结构化文本和规则，影像示意图生成、网页 3D 渲染、模型推理各有独立实现。没有证据表明 Rust 对真实 X 光像素做了临床诊断。

### MCP 实际走哪条路径

MCP 是模型上下文协议。按[官方规范](https://modelcontextprotocol.io/specification/2026-07-28)区分工具、资源和提示词。本项目网关报告版本 2026-07-28，源码还保留 2025-03-26 握手兼容。以下是项目实现与测试范围，不代表获得全协议兼容认证。

| 业务动作 | 传输与落点 | 需要核对 |
|---|---|---|
| 诊所登录页列出患者 | 浏览器 GET /api/clinic/auth/demo-patients → 8091 [患者入口](../../clinic_backend/src/clinic_bff/auth/patient_auth_api.py) → POST /mcp → resources/read 读取 dental-hub://patients/directory，另按授权解析身份 | 目录数量、门店、重复和分页，不能只看 HTTP 200 |
| 新客建档、查收费、查知识 | tools/call 调用 register_new_patient_intake、query_verified_pricing_and_inventory、search_grounded_medical_sop | 新客幂等、价目来源、库存只读、许可范围、引用证据 |
| 客服对话 | [诊所会话](../../clinic_backend/src/clinic_bff/consult/patient_chat_api.py) → [tool_stream](../../clinic_backend/src/clinic_bff/hub_client.py) → run_clinical_agent_turn → [角色 Agent](../../src/dental_hub/agent_core/role_agent.py) 进程内调用工具、校验答案 | 流式心跳表示进度，最终回答和数据库消息要单独核对 |
| 医生看档案与签发 | 员工会话经 [doctor_bridge](../../clinic_backend/src/clinic_bff/auth/doctor_bridge.py) 读 memory?view=detail、dental-twin?view=clinical，写 save_dental_snapshot、release_dental_snapshot | 患者只能读取自己的已签发版本，测未签发、修改、签发三阶段 |
| 提示词 | [协议目录](../../src/dental_hub/mcp_server/mcp_protocol.py) 注册客服、医生、影像、清洗 4 套模板。角色 Agent 直接复用本地渲染函数 | 列出模板不能证明每轮都走 prompts/get。对比实际渲染文本、版本及受众 |
| 清洗回流 | [Worker](../../src/dental_hub/pipelines/clinic_feedback_worker.py) → [dispatch_internal](../../src/dental_hub/mcp_server/dispatcher.py) → submit_interaction_feedback → 清洗事务 | 同机函数调用复用工具网关，不需要额外 HTTP 往返 |
| 外部客户端 | HTTP 与 [stdio](../../src/dental_hub/mcp_server/mcp_stdio.py) 均有入口 | 验证两个通道的身份、工具可见范围和配额。内部调用单独核对策略 |

账单、退款、库存和事务锁继续由诊所业务层负责。界面访问也仍有普通 HTTP 接口。对金额和库存的最终判据是业务账实一致，模型文字和 MCP 成功回执都不能代替账本。

## 2. 这次重新核验的证据

| 检查 | 结果 | 边界 |
|---|---|---|
| 在线 8090 /health | rust_core 0.2.0，快照 2，1,224 个术语，26 条规则，18 个工具 | 证明网关加载了内核。各进程和每次调用仍须独立核验 |
| 5174 代理和 8091 直连患者目录 | 两处均为 HTTP 200，total 均为 52 | 新报告所述「0 人」在此次读取时没有复现。只取计数，未新建患者。后续数量随样本变化 |
| Rust 工作区 | 12 项通过。FDI 4、guard 2、privacy 3、terms 3 | PyO3 接口包本身的 Cargo 单测数为 0，需 Python 调用方测试 |
| Python 四套核心用例 | 26 项通过，1 条警告 | 独立 PostgreSQL 副本与 Redis，含内核、热更新、并发、协议、权限和鉴权配额。部分测试替换了身份或审计函数 |
| 诊所 MCP 传输与会话 | 18 项通过，1 条警告 | 包括 25 秒慢上游、断连后落库、回流与重启场景。使用固定或替代上游，真实本地 HTTP 与数据库；未做在线模型验收 |
| 本地 24 小时审计抽查 | 查到 mcp_http、internal_mcp、worker_mcp。worker_mcp 有 6 条回流记录，抽查时都无 parent_trace_id | 混有历史及测试流量。不能从总量推断新增患者数或完整因果关系。未观察到 stdio 实际运行记录 |

两组 Python 都是单独运行且退出码为 0，脚本隐藏了警告正文。以上 44 项不等于附件中的全部后端回归。本次没有做全站浏览器、生产容器部署、第三方客户端互通或真实模型评测。

### 同机微基准

在相同 Python 进程中分别创建独立的 GoldenOntologyIndex("python") 与 GoldenOntologyIndex("rust", isolated_core=True)，对三个共同词典系统的 lookup 交替计时。8 条合成文本，预热 15 轮，采样 150 轮，每条路径 1,200 次。P50 是中位数，P95 表示 95% 调用不超过该耗时。

| 实现 | P50 | P95 |
|---|---:|---:|
| Python 对照 | 1,447.9 微秒 | 1,574.4 微秒 |
| Rust，经 Python 调用 | 8.8 微秒 | 36.6 微秒 |

8 条的 matches 相同，其中「种植牙」在这个限制词典范围内两边都未命中。两边相同只说明一致性，召回质量还要由独立答案集判断。此处对照为现有 Python 实现，旧版也使用过 Rust，不能推算升级前后整站倍数。没有覆盖数据库、模型和网络，未测得 MCP 带来响应加速。

## 3. 两条必须先补齐的验收用例

### R0　诊所影像的实际解析器

[imaging_agent.py](../../clinic_backend/src/clinic_bff/encounters/imaging_agent.py) 的两个局部解析函数调用 dental_core.parse_clinical_text。当前安装包只在 DentalCoreEngine 实例上暴露这个方法。实际捕获了两次 AttributeError，随后进入宽泛正则匹配。中台进程正常加载 Rust 无法发现这个问题。

| 合成主诉 | 中台 Rust 解析得到的牙号 | 诊所 build_clinical_brief 的检查建议 | 应有结果 |
|---|---|---|---|
| 报价38元要补牙 | 无 | 重点关注 38，补牙充填 | 金额不产生牙位 |
| 12月18日补牙 | 无 | 重点关注 12、18，补牙充填 | 日期不产生牙位 |
| 36号牙缺牙 | 36 | 重点关注 36 | 保留 36 和自述来源 |

使用空历史和合成就诊对象，三条 projection_findings 均为空。错误已到达医生建议层，未证实写进签发快照、影像或患者档案。建议统一解析接口并记录实际分支。严格模式下缺失原生函数应明确失败，可回退模式需记录原因并通过相同反例。另查部署差异，[中台镜像](../../deploy/Dockerfile.hub) 显式安装扩展，[诊所镜像](../../deploy/Dockerfile.clinic-bff) 没有对应步骤，需分别在镜像内验证或让诊所统一经中台解析。

### M0　流式请求收到普通 JSON 时的回执绑定

[hub_client.tool_stream](../../clinic_backend/src/clinic_bff/hub_client.py) 收到 SSE 终帧时核对请求编号、工具名、追踪号和完成状态。收到普通 JSON 时校验较少。用 httpx.MockTransport 独立替换响应，保持工具名一致，每次只改变 id、trace_id 或 resultType 一项，三次均到达诊所 upstream 的 answer 分支。正确对照也返回 answer。

通过条件为四组中仅正确对照产生一次 answer。任何错配都应报错，不能产生患者答复、业务写入或自动重放。需补测 SSE 与 JSON 两条路径、普通 tool 调用、员工桥和资源读取，分别按各自契约校验。现有普通 tool 的绑定测试不能覆盖 tool_stream 的 JSON 分支。此次没有向在线服务发送错误回执。

## 4. 测试执行顺序与通过标准

以下是建议的新增验收要求。除第 2、3 节列明的实测结果，其余按待验证处理。

### A. 建立基线

1. 只用本地合成患者。准备同店 A、B，不同门店 C，无档案新客 D，未签发与已签发快照各一份。固定词典快照、价目版本、样本编排、服务版本与角色。全过程保留同一批输入。
2. 本机通过文末命令核对运行进程与接口，分别记录网关、诊所、Worker 和容器的模块版本、可用方法和实际引擎。源码、已安装扩展、运行进程三者可能不同。诊所启动入口按仓库为 clinic_bff.main:app。
3. 先运行离线与隔离套件。写入和故障测试一律只指向独立数据库、Redis、Vault、对象目录和测试凭证。每轮记录起止时间、用例号、匿名患者代号、会话、请求、追踪、任务与快照编号。留存脱敏摘要和结果差异，避免保存原始消息或凭证。

### B. Rust 业务正确性

| 编号 | 测试方法 | 通过标准 |
|---|---|---|
| R1 数字噪声 | 将 R0 两个反例和 32 个合法牙号与日期、报价、手机号、温度、百分比、表情符混排。分别调用原生、诊所建议、中台清洗、前端高亮 | 固定关键样本 0 误标、0 漏标，页面高亮切片与原文逐字一致。金额与病牙同句也要通过 |
| R2 多牙与时态 | 输入「26已充填，48计划拔除，36缺牙，47未见龋坏」。再加入患者自述与已签发记录冲突，交换到达顺序、重复提交 | 每个牙位只关联自己的证据。计划不变成既往治疗，否定不变成阳性，自述不能覆盖签发。未提及的牙位不能凭空获得新检查结论 |
| R3 隐私 | 合成电话、姓名和证件样例放入普通消息、嵌套 JSON、异常和模型重试。检查输入模型前、审计入库后、患者端输出 | 无未授权原文，患者看不到 raw、chunk、内部依据。授权医生可按引用定位来源 |
| R4 护栏 | 价目当前值、失效值、陌生品牌、无来源金额、伪引用、禁忌命中及同词否定各做一正一反 | 拒答或放行符合固定预期，有可查原因。无匹配不编造价格。测试仅验证已配置规则 |
| R5 术语与检索 | 人工标注至少 100 条高频口语、错别字、代码和未收录词。分别比对检索前五条、来源、重排前后变化，按类统计 | 正确结果进入前五的比例不低于旧基线，高风险样本来源全部正确。另列双方都未命中的问题，避免一致性掩盖低召回 |
| R6 热更新与回退 | 两个网关进程与一个 Worker 持续并发读取，临时加词、撤词、断开订阅后恢复。分别强制 rust、python、auto，注入单次内部异常 | 提议 2 秒内对齐版本，读不到半份快照。严格模式报错，自动回退可追踪且下次恢复。不能只验证发布词条的同一进程 |
| R7 性能 | 相同机器与数据，预热，交替顺序，至少重复 5 轮。分别测仅查词、规则组合、数据库检索、完整客服响应，记录 P50/P95/P99、吞吐和内存 | 仓库已有组合测试要求 P50 小于 60 微秒、P95 小于 120 微秒，适用于其指定样本。新增建议为热点 P95 至少下降 20%，同负载端到端 P95 不回退超过 5%，正确性优先 |

### C. MCP 业务契约

| 编号 | 测试方法 | 通过标准 |
|---|---|---|
| M1 发现与互通 | 用独立客户端分别走 HTTP 和 stdio，按项目支持版本执行发现、列工具、资源模板、提示词和旧握手。再送不支持的版本 | 可见集合逐项匹配角色和应用授权，未支持版本有明确信号。登记总数 18 不代表每个调用方都能看到 18 个 |
| M2 身份与门店 | 用测试应用和员工会话读取 A 的档案、临床视图和患者视图。切换 B、C、过期会话及无授权应用 | 合法请求有预期字段，其他请求拒绝或裁剪，无越权返回、写入或缓存串用。核对 JSON-RPC 业务错误与 HTTP 状态 |
| M3 请求关联 | 运行 M0，另加错工具名、空结果、流式终帧缺失、重复终帧与超时 | 唯一合法终帧被接受，错误响应 0 入库，写工具不会自行重复执行 |
| M4 配额 | 独立应用配额设为每分钟 2 条，在同一时间窗发 3 条批量请求，再分别验证 stdio 与 HTTP 的计数 | 按项目批量扩展第三条返回 -32029，超限操作无执行。另确认内部 Agent 和 Worker 的预算规则。dispatch_internal 没有直接调用 reserve，不可仅凭 rpm 参数断言四通道统一计费 |
| M5 慢响应 | 可控上游延迟 25 秒。分别保持连接、首个周期心跳后断开、同消息编号重新查询，再模拟上游超时 | 约每 5 秒有进度，完整回复最多一条，断连不丢已完成回复。超时显式可见。心跳不能算作答案或首个内容字 |
| M6 幂等与事务 | 同时发 20 个相同建档或反馈任务，另发 20 个不同请求。分别在提交前、提交后缓存刷新前停止隔离 Worker 再启动 | 重复业务键一份有效结果，不同请求不丢失。无重复临床事件或重复扣减。重复失败可观察，重启后最终状态可核对 |
| M7 可观测性 | 对比同一轮入口、内层工具、Worker 任务和结果记录。用 trace_id、parent_trace_id、消息和任务编号重建链路 | 所有预期操作可关联，异步任务允许用稳定映射关联。区分模型、数据库、原生计算与等待。网关 native_duration_us 含审计脱敏，不能单凭其大于 0 证明执行了牙位解析 |
| M8 接入成本 | 固定相同数据、身份、业务处理、审计与返回字段，比较进程内分派、本机 MCP HTTP 与已有等价调用。每档并发 1、8、32，预热后至少 1,000 次只读操作 | 权限和返回语义相同。分别记录序列化、网络和业务 P95。建议本机额外 P95 小于 10 毫秒，无错误率上升。若不达标先查重复拉档和网络往返 |

### D. 手动走一遍双端业务

仅在隔离演示副本执行写入步骤。前端连接该副本后，打开两个独立浏览器会话，避免复用登录状态。建议每步截图时遮蔽个人信息。

1. 在[中台知识检索](http://127.0.0.1:5173/?page=knowledge&tab=search)查「根管治疗」，展开检索链路。记录 PROC_ROOT_CANAL、引擎、来源及追踪编号。再查一个不存在的术语，两次不能展示相同的旧追踪结果。
2. 在[患者入口](http://127.0.0.1:5174/clinic/login)核对总数与分页。用患者 A 咨询「洗牙多少钱」，再问不存在的品牌。对照有效价目和拒答原因，确认未产生库存扣减。重开同一会话，核对消息顺序和条数。
3. 用合成新客 D 登记「12月18日补牙」，转接医生。在[员工入口](http://127.0.0.1:5174/staff/login)打开对应接诊，核对主诉、建议检查区域和拟写入的病历。没有明确牙位就不能标出 12、18。建议已错误时截取证据并停止该分支签发。
4. 换用干净样本，记录 R2 多牙文本，保存草稿。患者侧不能提前看到。签发后分别从医生、患者、中台读取同一版本，按 FDI 编号比较 32 个牙位的可见状态，分别核对临床备注与患者摘要。
5. 在[工作台](http://127.0.0.1:5173/)展开 Agent 调用明细，在[清洗记录](http://127.0.0.1:5173/?page=review)按来源核对高亮、说话人、事实状态和去重。用追踪号关联审计。患者说过的内容不能变成医生已核验结论，模型答复不能反向成为医疗事实。
6. 将收费查询与支付分开验收。只读查价前后库存与应收不变。另用隔离账单验证一次支付和同请求重放，按业务规定的发放时点只扣减一次，金额按分核对。MCP 不应成为第二套账本。

## 5. 本次可复现命令

从仓库根目录打开 PowerShell。本机已有 .venv、原生扩展、Cargo 缓存和 Docker。隔离脚本要求 dental_hub_pg16 中有本地演示库及现有测试样本，脚本会创建数据库副本、临时 Redis 和临时目录，再在退出时清理。请勿以生产数据作为来源。

```powershell
$h = Invoke-RestMethod http://127.0.0.1:8090/health
$h | Select-Object term_engine,mcp_protocol_version,tools_count
$h.rust_core_manifest
(Invoke-RestMethod http://127.0.0.1:5174/api/clinic/auth/demo-patients).total
(Invoke-RestMethod http://127.0.0.1:8091/api/clinic/auth/demo-patients).total

cargo test --locked --workspace --manifest-path native/dental_core/Cargo.toml --offline
if ($LASTEXITCODE -ne 0) { throw 'Rust 工作区测试失败' }
$env:PYTHONUTF8='1'
$env:DENTAL_TERM_ENGINE='rust'
$env:RUN_LIVE='0'
.venv/Scripts/python.exe scripts/run_isolated_tests.py --no-seed tests/test_dental_core_parity.py tests/test_mcp_control_plane_03.py tests/test_native_mcp.py tests/test_audit_01.py -rs
if ($LASTEXITCODE -ne 0) { throw '内核或控制面回归失败' }
.venv/Scripts/python.exe scripts/run_isolated_tests.py --no-seed clinic_backend/tests/test_mcp_transport.py clinic_backend/tests/test_ai_chat_and_handoff.py -rs
if ($LASTEXITCODE -ne 0) { throw '诊所通信回归失败' }
```

### R0 和 M0 复现探针

下列脚本在当前 Python 进程中替换网络和业务数据源。只打印合成结果，不连接患者库、不发真实模型请求。它用于观察差异，退出码 0 只表示探针完成。修复后前两条不应出现错误牙号，后四条只有 ok 能得到 answer。

```powershell
$env:PYTHONUTF8="1";$env:PYTHONPATH="src;clinic_backend/src;."; @'
from unittest.mock import MagicMock, patch
import httpx
from clinic_bff.encounters import imaging_agent as ia
from clinic_bff import hub_client as hub
from contextlib import nullcontext
from clinic_bff.consult.patient_chat_api import upstream
import dental_core
print("parse_clinical_text",hasattr(dental_core,"parse_clinical_text"),hasattr(dental_core.DentalCoreEngine,"parse_clinical_text"))
visit=dict(tenant_id="QA",branch_id="QA",patient_uuid="QA",encounter_id="QA")
conn=MagicMock()
conn.execute.return_value.fetchall.return_value=[]
with patch.object(ia,"_resolve_local_patient_name",return_value="QA"),patch.object(ia,"fetch_hub_dental_twin",return_value=None):
 for s in ("报价38元要补牙","12月18日补牙","36号牙缺牙"):
  visit["intake"]=s
  a=ia.build_clinical_brief(conn,visit)
  b=ia.collect_patient_clinical_context(conn,visit)
  print(s,a["suggested_order"]["region"],b["projection_findings"])
for kind in ("id","trace_id","resultType","ok"):
 def respond(req):
  rid=req.headers["X-Trace-Id"]
  return httpx.Response(200,json={"jsonrpc":"2.0","id":"wrong" if kind=="id" else rid,"result":{"resultType":"bad" if kind=="resultType" else "complete","structuredContent":{"tool_name":"run_clinical_agent_turn","trace_id":"wrong" if kind=="trace_id" else rid,"status":"success","data":{"reply":"合成回执"}}}})
 with httpx.Client(transport=httpx.MockTransport(respond),base_url="http://testserver") as client, patch.object(hub,"hub",return_value=nullcontext(client)):
  try: print(kind,[r[0] for r in upstream({})])
  except Exception as exc: print(kind,type(exc).__name__)
'@ | .venv/Scripts/python.exe -
```

### 本次查词微基准

```powershell
$env:PYTHONUTF8="1";$env:PYTHONPATH="src;clinic_backend/src;."; @'
from dental_hub.knowledge.terminology import GoldenOntologyIndex
from time import perf_counter_ns
from statistics import median
engines=[GoldenOntologyIndex(x,isolated_core=True) for x in ['python','rust']]
texts=['根管治疗','左下6 根管治疗 根管治疗','牙髓炎、根管治疗，K04.0','种植牙','36补牙，26龋坏','我想咨询洗牙的费用','智齿阻生','未命中xyz']
print('groups',list(engines[0].groups))
for s in texts:
 a,b=[e.lookup(s)['matches'] for e in engines]
 print(s,a==b,[v['code'] for v in a],[v['code'] for v in b])
times={'python':[],'rust':[]}
for i in range(165):
 for e in engines[::1 if i%2 else -1]:
  for s in texts:
   t=perf_counter_ns()
   e.lookup(s)
   dt=perf_counter_ns()-t
   if i>=15: times[e.engine].append(dt/1000)
for mode,row in times.items():
 print(mode,len(row),median(row), sorted(row)[int(.95*len(row))])
'@ | .venv/Scripts/python.exe -
```

## 6. 放行条件

- 两项已复现问题先写成会失败的自动断言，再修复并验证错误样本与正确对照。关键身份、串案、未授权原文、错误牙位、错误收费、重复写入任一项出现即不放行。
- 每个结果单独标注通过、失败、未执行或环境阻塞。记录样本版本、期望、实测、请求和追踪编号、写入前后差异、耗时分布。警告和被替换的依赖需单独说明。
- 技术选型按实际收益决定。Rust 优先保留规则稳定、复用高且对照有收益的计算。MCP 优先用于跨进程授权、资源共享与可追踪的工具操作。普通页面查询、库存账本、支付事务和纯展示无需为覆盖率增加远程调用。
