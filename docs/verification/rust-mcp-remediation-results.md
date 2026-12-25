# Rust 内核与 MCP 2026-07-28 融合整改总验收报告

> **工程目录**：`D:\PersonalProject\数据中台`  
> **实施基准方案**：`2026-12-21-rust-mcp-integration-remediation.md`（任务 0 至任务 7）  
> **终验日期**：`2026-12-22`（UTC+8）  
> **架构与入口约束核查**：固定使用双端既有入口（数据中台 `5173 / 8090`、诊所平台 `5174 / 8091`），无新增页面、无人工审核队列、无预约入口、无模拟 HIS/PACS、无独立 Rust 常驻服务；MCP 仅保留 `2026-07-28` 协议，未放宽校验或使用临时适配；所有写入与重放均在隔离合成库（`auditqa_*`）及独立临时 Redis 中完成，原库 `dental_agent_hub` 既有病历保持只读未改。  
> **脱敏验证证据归档目录**：`docs/verification/remediation-2026-12-21/`（共 25 份结构化 JSON/日志，已校验 0 密钥泄漏）

---

## 一、分层终验签字总表

按整改方案要求，将**本地演示通过（P0 门禁）**、**完整技术验收（P1 + 端到端 + 在线模型）**与**版本升级完成（P2 单独发布）**分开签字，不以总通过数遮盖任何未达标项、内容缺口或外部依赖限制：

| 签字层级 | 范围 | 最终结论 | 核心实测结果与阻断/保留说明 |
| :--- | :--- | :---: | :--- |
| **第一层：本地演示通过（P0 门禁）** | 任务 0、1、2、3 + 全量离线基线保护 + 双端构建与 E2E | **✅ 通过** | 原有 283 项收集用例 **0 消失、0 弱化**，当前离线回归 **342/342 通过（15 skipped 为 live/destructive 分组）**；Rust 单测 **15/15**；前端单测 **4/4**；双端构建 0 错；浏览器 E2E **15/15**（原 11 项 + 新增 4 项）；任务 1 锁定 30/30 + 扩展 30/30 + 只读 6/6 + 已确认 4/4 + 24,000 模板全绿；原版 `@modelcontextprotocol/client@2.6.0` 原生服务 **18/18** 互通通过。 |
| **第二层：完整技术验收（P1 + 端到端 + 在线模型）** | 任务 4（检索标注与 M6 对账）、任务 5（M8 高并发成本）、任务 6（离线旅程 A–D、四档浏览器、9 项 live 与真实模型 A→B→C） | **⚠️ 部分达标（M8 高并发预算超标保留，其余全项通过）** | ① **检索与对账**：105 题全量人工独立标齐（有效标注 93 题，**6 题内容缺口单列**），片段 Hit@5 **92.47%**（≥85%），高风险 32/32，无答案拒答 **6/6**（单列离线无向量路径 `vector_recall_verified=false`）；R6 热更新 0 撕裂；M6 20 异/20 同消息及 320 元丢回执重放对账全零偏差。<br>② **M8 高并发附加 P95 `<10 ms` 预算**：**1 并发达标**（单进程中位 `3.479 ms`，4-Worker `5.045 ms`），**4-Worker 8 并发达标**（`8.199 ms`）；但**单进程 8 并发（`12.810 ms`）、单进程 32 并发（`49.253 ms`）与 4-Worker 32 并发（`58.523 ms`）仍超标**（较改前 `52.690 / 243.811 ms` 降幅 `-75.7% / -79.8%`，0 错且 100% 业务等价，**如实保留超标结论，未修改 10 ms 预算线**）。<br>③ **端到端与真实外部大模型**：离线旅程 A–D 全过；破坏性测试 **6/6**；真实外部模型（`gpt-4.1-mini` / `gpt-4.1`）**9/9 live 全过**，真实模型 **A→B→C 端到端链路全过**。 |
| **第三层：版本升级完成（P2 单独发布）** | 任务 7（四张版本清单、6 项升级候选双侧验证与新标签双容器核验） | **⏸️ 评估与双容器核验完成，6 项候选均暂缓切换默认版本** | ① 新标签构建 `dental-clinic-hub:remediation-v20261221` 与 `dental-clinic-bff:remediation-v20261221`，原 `:local` 镜像保留，双容器内 60/60 断言 + 6/6 只读 + 10/10 启动自检 + 3 份规则摘要 `b57d4fff675efcf2` 全绿。<br>② **未切换默认版本的实测阻断方**：`Python 3.15.3 / Node 26.15.1 / NumPy 2.5.5 / Vitest 5.1.2 / @axe-core/playwright 4.14.1` 受限于 Windows 宿主机现装运行时（仅 `Python 3.11.9` 与 `Node 20.19.0`）；`cryptography 51.0.1` 在宿主机 Py3.11 与 Linux Py3.15.3 容器中均受限于阿里云短信 SDK 传递依赖 **`alibabacloud-tea-openapi<=0.4.9`**（`cryptography<51.0.0,>=3.0.0`），严守不强装、不改元数据、不删短信功能原则，维持现行稳定锁文件。 |

### 显式单列的例外、缺口与告警清单（不隐藏）

1. **M8 高并发 `<10 ms` 预算未全达标**：单进程 8 并发中位差额 `12.810 ms`、单进程 32 并发 `49.253 ms`、4-Worker 32 并发 `58.523 ms`（已证明 Windows 本机 Uvicorn h11 纯空载 0 业务 5 行 ASGI + `httpx.Client` 在 32 并发下物理底噪即达 `59.384 ms`）。
2. **知识检索 6 题原文内容缺口与无向量路径声明**：`Q040`（牙隐裂）、`Q041`（楔状缺损树脂修复）、`Q044`（补牙后冷热酸痛）、`Q048`（牙齿冷光美白）、`Q054`（残根残冠拔除指征）、`Q064`（超声波洗牙是否伤牙釉质）经逐片核查确属知识库原文缺口；全量 R5 在未配置外部向量服务下运行，报告显式标记 `vector_recall_verified=false`，仅声明离线关键词/术语/RRF 路径，不宣称已验证向量召回。
3. **历史只读审计 2 条未发布分歧**：[02_readonly_audit_dental_facts.json](file:///D:/PersonalProject/数据中台/docs/verification/remediation-2026-12-21/02_readonly_audit_dental_facts.json) 扫描合成库 118 条事件，116 条一致，2 条未发布 `36` 历史事件（`446a671e-47da-4674-b273-9913a0833961` / `XRAY3D_MISSING` 与 `37b748d4-4c17-4be5-914b-3cabc2fbf440` / `DX_MISSING`）在重放时未再产出肯定现症断言（`is_released=false`），已只读记录未改原库。
4. **全量回归唯一上游告警**：`StarletteDeprecationWarning: Using 'httpx' with 'starlette.testclient' is deprecated; install 'httpx2' instead`（来自上游 Starlette `1.10.0` 与 `httpx 0.29.0` 组合，不影响断言与运行稳定性）。
5. **任务 7 依赖与宿主运行时阻断方**：`alibabacloud-tea-openapi`（`0.4.8` 及当日最新 `0.4.9`）硬锁 `cryptography<51.0.0`；宿主机现装 `Python 3.11.9` 无法安装 `numpy 2.5.5`（要求 `>=3.12`），现装 `Node 20.19.0 / npm 10.8.2` 无法满足 `vitest@5.1.2` 与 `@axe-core/playwright@4.14.1`（要求 `node >= 22.12.0`）。

---

## 二、任务 0 至任务 7 逐批次复核明细

### 任务 0｜固化基线与独立复验环境

- **运行环境**：Windows 10 (`10.0.26300`), Python `3.11.9` (`.venv`), Rust `1.100.1`, Node `v20.19.0`, PostgreSQL `pgvector/pgvector:0.8.7-pg19`, Redis `redis:8.12.2-alpine`。
- **执行命令**：
  ```powershell
  $py = (Resolve-Path .venv/Scripts/python.exe).Path
  & $py scripts/check_runtime_versions.py
  & $py scripts/verify_dental_rules.py
  & $py scripts/run_isolated_tests.py --fresh
  & $py scripts/run_isolated_tests.py --no-seed tools/mcp-interop/test_sdk.py -rs
  ```
- **改前失败基线（固化留存）**：
  1. 规则基线 [00_baseline_verify_dental_rules_before.json](file:///D:/PersonalProject/数据中台/docs/verification/remediation-2026-12-21/00_baseline_verify_dental_rules_before.json)：`schema_v1_and_rust_engine=false`（缺 `assertion_schema_version`），只读 6 项仅过 2/6（`计划48拔除` 误判 `48:MISSING`、`36号牙尚未拔除` 误判 `36:MISSING`、`36号牙未见龋坏` 误入 `explicit_healthy`），锁定 30 项 0/30、扩展 30 项 0/30。
  2. 原版 SDK 基线 [00_baseline_mcp_sdk_before.json](file:///D:/PersonalProject/数据中台/docs/verification/remediation-2026-12-21/00_baseline_mcp_sdk_before.json)：`@modelcontextprotocol/client@2.6.0` 原生请求仅过 **6/18**（HTTP 3/9 + stdio 3/9）；`tools/list`、`resources/list`、`resources/templates/list`、`resources/read`、`prompts/list` 均因缺少顶层 `ttlMs` 与 `cacheScope` 触发 Zod 解析失败，`prompts/get` 因 `messages[0].role = "system"` 不在 `user|assistant` 范围内被拒。
  3. 收集原测试清单共 **283 项**（作为全量回归 0 缺失比对基准）。
- **改动范围**：
  - 清除 [test_task8_r5_r6_m6_m8.py](file:///D:/PersonalProject/数据中台/tests/test_task8_r5_r6_m6_m8.py) 中个人 scratch 路径硬编码，新增 `test_report_without_personal_scratch_path`；
  - 升级 [run_isolated_tests.py](file:///D:/PersonalProject/数据中台/scripts/run_isolated_tests.py) 为按次写入 `run_<ts>_<id>.json`（含环境、依赖、源码哈希、Docker 镜像 ID、原生扩展路径、规则摘要、JUnit XML 与用例清单）；
  - 新增固定数据集 [dental_assertions.json](file:///D:/PersonalProject/数据中台/tests/fixtures/dental_assertions.json)、全量规则门禁 [verify_dental_rules.py](file:///D:/PersonalProject/数据中台/scripts/verify_dental_rules.py) 及独立 SDK 复验工程 [tools/mcp-interop](file:///D:/PersonalProject/数据中台/tools/mcp-interop/package.json)。
- **复核结论**：✅ **通过**（基线可独立复现，零个人目录依赖，迁移幂等 `--fresh` 首轮建库、次轮无新增）。

---

### 任务 1｜P0 · Rust 临床语义断言内核重构（`assertion_schema_version = 1`）

- **执行命令**：
  ```powershell
  cargo test --locked --workspace --manifest-path native/dental_core/Cargo.toml
  .venv/Scripts/maturin.exe build --release --locked --manifest-path native/dental_core/crates/dental-core-py/Cargo.toml --interpreter .venv/Scripts/python.exe --out "$env:DENTAL_VERIFY_DIR/wheels"
  & .venv/Scripts/python.exe -m pip install --force-reinstall --no-deps "$env:DENTAL_VERIFY_DIR/wheels/*.whl"
  & .venv/Scripts/python.exe scripts/verify_dental_rules.py
  ```
- **加载路径与摘要**：`D:\PersonalProject\数据中台\.venv\Lib\site-packages\dental_core\__init__.py`；`engine="rust_core"`、`version="0.2.0"`、`assertion_schema_version=1`、`total_terms=361`、`rules=26`；3 份核心规则文件联合 SHA-256 为 `b57d4fff675efcf2548017d26e93f97f0440dd749c1d38966f626083001bfef8`（短摘要 `b57d4fff675efcf2`）。
- **改动范围**：
  - 新增 [assertion.rs](file:///D:/PersonalProject/数据中台/native/dental_core/crates/dental-fdi/src/assertion.rs)，显式建模 `subject (PATIENT / OTHER_PERSON / UNKNOWN)`、`polarity (PRESENT / NEGATED / UNCERTAIN)`、`temporality (CURRENT / HISTORICAL / COMPLETED / PLANNED)`、`intent (FINDING / PROCEDURE / PLAN / QUESTION / NOISE)` 及 UTF-8/UTF-16 精确区间；
  - 更新 [dental-fdi/src/lib.rs](file:///D:/PersonalProject/数据中台/native/dental_core/crates/dental-fdi/src/lib.rs)、[dental-guard/src/lib.rs](file:///D:/PersonalProject/数据中台/native/dental_core/crates/dental-guard/src/lib.rs)、[dental-core-py/src/lib.rs](file:///D:/PersonalProject/数据中台/native/dental_core/crates/dental-core-py/src/lib.rs)，保留原 `findings` 兼容字段同时输出完整 `assertions` 并阻止把局部否定词（如 `未见龋坏`）自动补成全牙健康。
- **改后实测结果**（证据：[01_02_green_verify_dental_rules_after.json](file:///D:/PersonalProject/数据中台/docs/verification/remediation-2026-12-21/01_02_green_verify_dental_rules_after.json)）：
  - `cargo test --locked --workspace`：**15/15 通过**（含新增否定、计划、他人主语与冲突用例，保留原有 13 项）；
  - `scripts/verify_dental_rules.py`（exit 0，`all_passed=true`）：只读函数 **6/6**、锁定挑战句 **30/30**、扩展回归集 **30/30**（显式标 `is_independent_blind_test=false`）、已确认牙位保护 **4/4**、R0/M0 探针全过、24,000 条模板规则（去重 24,000、独立人工种子 142）**24,000/24,000（0 误标、0 漏标）**；
  - 性能（5 轮实测中位数）：Rust vs Python 单项 P95 降幅 **98.81%–98.86%**；全套组合规则 **P50 = 49.5 μs（< 60 μs）**、**P95 = 103.2 μs（< 120 μs）**；64 线程 6,400 次并发 **0 错误**（吞吐 `1,966.7 ops/s`，峰值内存增量 `1,093.4 KB`）。
- **复核结论**：✅ **通过**。

#### 五种重点复核输入对照表（改前 vs 改后）

| 重点复核输入 | 改前错误结果（基线留存） | 改后预期与实际结果（Rust + 中台 + 诊所一致） | 核验状态 |
| :--- | :--- | :--- | :---: |
| `计划48拔除` | `extract_teeth_findings_from_text` 误判 `48: MISSING` | `active_findings={}`、`plan_items=['48']`（`temporality=PLANNED, intent=PLAN`），影像建议不出现已拔牙 | ✅ |
| `36号牙尚未拔除` | `extract_teeth_findings_from_text` 误判 `36: MISSING`；中间态曾误入 `explicit_healthy` | `active_findings={}`、`negated_conditions=[('36','MISSING')]`、`explicit_healthy_fdi=[]`（不自动补全健康） | ✅ |
| `36号牙未见龋坏，36号牙已充填` | `extract_explicitly_healthy_fdi` 误输出 `['36']`，与 `FILLING` 冲突 | `active_findings={'36':'FILLING'}`、`negated_conditions=[('36','CARIES')]`、`explicit_healthy_fdi=[]`（保留已充填） | ✅ |
| `我妈妈左下6缺牙` | 无主语区分，易把家属病史写入本人现症 | `subject=OTHER_PERSON`，`active_findings={}`，不写入本人牙位现状与影像建议 | ✅ |
| `报价38元`（及 `报价38元要补牙`） | 历史版本存在噪声误标风险 | `fdi_codes=[]`、`active_findings={}`，噪声数字零误标 | ✅ |

---

### 任务 2｜P0 · 影像建议、检查写入、血缘定位与前端保护

- **执行命令**：
  ```powershell
  & .venv/Scripts/python.exe scripts/run_isolated_tests.py tests/test_dental_assertions.py tests/test_clinical_fact_roundtrip.py tests/test_dental_3d_twin.py clinic_backend/tests/test_imaging_native_contract.py -rs
  & .venv/Scripts/python.exe scripts/audit_dental_facts.py --read-only
  ```
- **改动范围**：
  - 后端收口 [clinical_core.py](file:///D:/PersonalProject/数据中台/clinic_backend/src/clinic_bff/clinical_core.py)、[imaging_agent.py](file:///D:/PersonalProject/数据中台/clinic_backend/src/clinic_bff/encounters/imaging_agent.py)、[encounter_api.py](file:///D:/PersonalProject/数据中台/clinic_backend/src/clinic_bff/encounters/encounter_api.py)、[normalizer.py](file:///D:/PersonalProject/数据中台/src/dental_hub/knowledge/normalizer.py)、[evidence.py](file:///D:/PersonalProject/数据中台/src/dental_hub/knowledge/evidence.py)、[dental_twin.py](file:///D:/PersonalProject/数据中台/src/dental_hub/mcp_server/dental_twin.py)、[dental_twin_api.py](file:///D:/PersonalProject/数据中台/clinic_backend/src/clinic_bff/dental_twin_api.py)、[app.py](file:///D:/PersonalProject/数据中台/src/dental_hub/mcp_server/app.py)：确认主语/否定/计划严格隔离、300 字后第二颗牙证据准确定位、禁止伪造 `X 光片已确认：` 前缀、确认 `TREATMENT_PLAN` 兼容 `region/name/discussion` 进入 `plan_items`；
  - 前端升级 [DoctorWorkspacePage.tsx](file:///D:/PersonalProject/数据中台/clinic_frontend/src/pages/DoctorWorkspacePage.tsx) 及相关组件：切换患者防旧建议异步回写串改表单、刷新草稿恢复、出片成功与中台同步待完成分离呈现；
  - 新增 [test_clinical_fact_roundtrip.py](file:///D:/PersonalProject/数据中台/tests/test_clinical_fact_roundtrip.py)、[clinical-facts.spec.ts](file:///D:/PersonalProject/数据中台/clinic_frontend/e2e/clinical-facts.spec.ts) 与只读审计脚本 [audit_dental_facts.py](file:///D:/PersonalProject/数据中台/scripts/audit_dental_facts.py)。
- **改后实测结果**：
  - 后端 4 组专项测试全绿（见任务 6 全量离线回归 342/342）；
  - 浏览器 E2E [clinical-facts.spec.ts](file:///D:/PersonalProject/数据中台/clinic_frontend/e2e/clinical-facts.spec.ts) **2/2 通过**（双患者切换防迟到建议串改、刷新恢复、出片与同步待完成分离、跨患者 `403` 越权拒绝）；
  - 只读历史库审计 [02_readonly_audit_dental_facts.json](file:///D:/PersonalProject/数据中台/docs/verification/remediation-2026-12-21/02_readonly_audit_dental_facts.json)：扫描 118 条合成库历史事件，116 条一致、**2 条未发布 `36` 历史事件分歧**（只读保留未篡改原库）、0 条证据不完整。
- **复核结论**：✅ **通过**。

---

### 任务 3｜P0 · 原版 `@modelcontextprotocol/client@2.6.0` MCP `2026-07-28` 正式互通（18/18）

- **执行命令**：
  ```powershell
  & .venv/Scripts/python.exe scripts/sync_mcp_contract.py --check
  npm --prefix tools/mcp-interop ci --ignore-scripts
  & .venv/Scripts/python.exe scripts/run_isolated_tests.py --no-seed tools/mcp-interop/test_sdk.py -rs
  & .venv/Scripts/python.exe scripts/run_isolated_tests.py --no-seed tests/test_mcp_strict_contract_04.py tests/test_mcp_control_plane_03.py tests/test_native_mcp.py clinic_backend/tests/test_mcp_transport.py -rs
  ```
- **改前 vs 改后**：改前原生 SDK 仅过 **6/18**（缺 `ttlMs`/`cacheScope`、公开 Prompt 含 `system` 角色）；改后：
  - [mcp-contract.json](file:///D:/PersonalProject/数据中台/shared/mcp-contract.json) 声明 6 个 `cacheable_complete_methods`，`sync_mcp_contract.py --check` 3/3 一致；
  - [mcp_protocol.py](file:///D:/PersonalProject/数据中台/src/dental_hub/mcp_server/mcp_protocol.py) 统一 `finalize_result` 对可缓存完成响应输出 `ttlMs: 0, cacheScope: "private"`，公开 `prompts/get` 经 `render_public_prompt` 输出合规 `user` 角色消息并与内部系统模板分离；
  - [mcp_transport.py](file:///D:/PersonalProject/数据中台/clinic_backend/src/clinic_bff/mcp_transport.py) `decode_reply` 强校验 `ttlMs`/`cacheScope` 合法性（新增 54 组参数化正负向单测）。
- **改后实测结果**（证据：[03_final_mcp_sdk_18of18.json](file:///D:/PersonalProject/数据中台/docs/verification/remediation-2026-12-21/03_final_mcp_sdk_18of18.json)、[03_final_mcp_sdk_corrupt_negative.json](file:///D:/PersonalProject/数据中台/docs/verification/remediation-2026-12-21/03_final_mcp_sdk_corrupt_negative.json)）：
  - 原版 `@modelcontextprotocol/client@2.6.0` 原生请求 **18/18 通过**（HTTP `9/9` + stdio `9/9`，覆盖 `server/discover`、`tools/list`、`resources/templates/list`、`resources/list`、`resources/read` 门店现行价 `198` 元、`prompts/list`、`prompts/get`、`tools/call` 查价与医学 SOP 检索）；
  - 服务端 `agent_audit_traces` 实测写入全部 8 条 `mcp_stdio / mcp_http` 审计记录，`native_engine="rust_core"`、`validation_outcome="accepted"`；
  - 损坏响应负向测试（缺 `ttlMs`/`cacheScope` 或非法 role/array）：原版 SDK 8/8 业务动作均返回 `client_parse_failed=true`（仅未篡改的 `discover` 通过），严密证明客户端无宽松容错。
- **复核结论**：✅ **通过**。

---

### 任务 4｜P1 · 知识检索证据级标注、热更新（R6）与 M6 逐事件核库对账

- **执行命令**：
  ```powershell
  & .venv/Scripts/python.exe scripts/run_isolated_tests.py tests/test_retrieval_and_clinic.py -k test_keyword_in_wrong_document_is_not_a_hit -rs
  & .venv/Scripts/python.exe scripts/run_isolated_tests.py tests/test_task8_r5_r6_m6_m8.py -k "r5 or r6 or m6" -rs
  ```
- **改动范围**：
  - 新增人工独立审定的 105 题证据级标注集 [retrieval_gold.json](file:///D:/PersonalProject/数据中台/tests/fixtures/retrieval_gold.json)（SHA-256 `ac9794a91717305ac4cafbd87bb804c37cd7109281ecfa1fcb59f742cc37473c`）及评估器 [retrieval_eval.py](file:///D:/PersonalProject/数据中台/tests/retrieval_eval.py)；
  - 新增负向单元测试 `test_keyword_in_wrong_document_is_not_a_hit` 确认旧关键词评分会误判无关文档、新证据级评分严格失败；
  - 优化 [hybrid_search.py](file:///D:/PersonalProject/数据中台/src/dental_hub/knowledge/hybrid_search.py) 口语别名/外伤急救/双膦酸盐 MRONJ 映射与拒答逻辑，复验 6/6 无答案题仍明确返回 `STRICT_REFUSAL`。
- **改后实测结果**（证据：[04_05_final_r5_r6_m6_m8.json](file:///D:/PersonalProject/数据中台/docs/verification/remediation-2026-12-21/04_05_final_r5_r6_m6_m8.json)）：
  - **R5 证据级检索（单列离线无向量路径 `vector_recall_verified=false`）**：
    - 105 题全部标注完成：可答题 99 题（有效标注固定分母 **93 题** + 真实内容缺口 **6 题**：`Q040/Q041/Q044/Q048/Q054/Q064`）+ 无答案拒答题 **6 题**；
    - 旧前五条关键词命中率：**98/99 (98.99% ≥ 95/99)**；
    - 新证据级指标（分母固定 93）：**文档 Hit@5 = 87/93 (93.55%)**、**片段 Hit@5 = 86/93 (92.47% ≥ 85%)**、**多证据 Recall@5 = 60.0%**、**MRR = 0.81**（命中时平均首条正确排名 `1.31`）、**引用可回查率 = 100.0%**；
    - 高风险 32 题：**32/32 直接命中权威证据（0 未达标）**；
    - 6 个无答案题（`Q100–Q105`）：**6/6 (100%) 明确返回 `STRICT_REFUSAL` 且 `returned_count=0`**；
    - 4 题口语诊断 + 12 题未调优同义留出集：`Q054`（含 `S01–S03`）确认属内容缺口、`Q095` 命中第 2 位（`SOP-EMERGENCY-TRIAGE`）、`Q099` 命中第 1 位（`SOP-IMPLANT-PERIOP`）、`Q096` 离线无向量未进前 5（留出集 `S09` 命中第 1 位），留出有效 9 题中片段命中 `5/9`；
    - 5 轮 DB 检索延迟 P50 `26.06–28.01 ms`、P95 `50.69–51.30 ms`。
  - **R6 多进程热更新与故障降级**：2 独立读进程，新增词条对齐 `0.083 s`、撤销词条对齐 `0.083 s`、Pub/Sub 断连后自动重连 `1.07 s`、735 次并发读 **0 撕裂**，`strict/rust` 故障必抛错、`python` 与 `auto` 降级恢复全过。
  - **M6 并发与财务库存逐事件对账**：
    - 20 条不同反馈消息逐件核库：`{succeeded: 16, isolated: 2, blocked_or_ignored: 2, unexpected: 0}`，全部核对 `raw_id / event_ids / lineage_ids`，被拦截样例 0 条确认事件；
    - 20 次相同反馈消息并发重放：唯一业务事件 `1`、血缘记录 `1`；
    - 20 次相同/不同建档幂等：唯一患者 `1` / `20`；
    - 查价只读前后库存差 `0`、应收差 `0`；320 元账单交付/支付丢回执后各重放 20 次：批次 `RX-DEMO` 库存仅减 `1`、实收 `32,000` 分、未付 `0` 分，跨患者与非目标批次差均为 `0`。
- **复核结论**：✅ **通过**（离线检索路径与 6 题内容缺口已按要求单列）。

---

### 任务 5｜P1 · MCP 高并发成本归因与独立评估（M8）

- **执行命令**：
  ```powershell
  & .venv/Scripts/python.exe -m pytest tests/test_assess_mcp_cost.py -rs
  & .venv/Scripts/python.exe scripts/run_isolated_tests.py tests/test_task8_r5_r6_m6_m8.py -k test_m8 -rs
  & .venv/Scripts/python.exe scripts/assess_mcp_cost.py --input docs/verification/remediation-2026-12-21/04_05_final_r5_r6_m6_m8.json
  ```
- **评估器独立单测**：[test_assess_mcp_cost.py](file:///D:/PersonalProject/数据中台/tests/test_assess_mcp_cost.py) **2/2 通过**（含 `test_cost_budget_can_fail_with_zero_errors`，输入原始差额 `5.091 / 49.410 / 179.841 ms` 分别判 `达标 / 超标 / 超标`，并将零错误与预算判定严格分离；缺档/缺轮/缺等价断言强制报错）。
- **单变量排查与保留的 6 项实测有效优化**（完整日志见 [05_m8_performance_summary.json](file:///D:/PersonalProject/数据中台/docs/verification/remediation-2026-12-21/05_m8_performance_summary.json)）：
  1. [app.py](file:///D:/PersonalProject/数据中台/src/dental_hub/mcp_server/app.py) / [dispatcher.py](file:///D:/PersonalProject/数据中台/src/dental_hub/mcp_server/dispatcher.py) / [mcp_protocol.py](file:///D:/PersonalProject/数据中台/src/dental_hub/mcp_server/mcp_protocol.py)：合并为单次 `run_in_threadpool` 并在**同一次 HTTP 请求内**透传 `prevalidated_ctx`（`pre_validate_ms` P95 从 `58.6 ms` 降至 `0.088 ms`；stdio 及独立入口仍各自完整校验，不全局复用授权）；
  2. [app.py](file:///D:/PersonalProject/数据中台/src/dental_hub/mcp_server/app.py)：纯 ASGI 中间件 `_HttpRequestContextMiddleware` 替代 `BaseHTTPMiddleware`（32 并发 `body_parse_ms` P95 从 `35.46 ms` 降至 `0.096 ms`）；
  3. [auth_and_quota.py](file:///D:/PersonalProject/数据中台/src/dental_hub/mcp_server/auth_and_quota.py)：应用凭证文件 `(st_mtime_ns, st_size)` 线程安全缓存（保留 `hmac.compare_digest`）+ Redis 单发 Lua 原子限流（32 并发 `auth_quota_ms` P95 从 `25.96 ms` 降至 `17.20 ms`）；
  4. [db.py](file:///D:/PersonalProject/数据中台/src/dental_hub/db.py)：PG 连接池默认上限调整为 `DENTAL_PG_POOL_MAX_SIZE=24`（多 Worker 用 `16`、`max_idle=60s`）+ 移除逐次同步探活 + Redis 64 连接（32 并发 `db_wait_ms` P50 从 `13.0 ms` 降至 `0.039 ms`）；
  5. [app.py](file:///D:/PersonalProject/数据中台/src/dental_hub/mcp_server/app.py)：`/mcp` 去除 8 个 FastAPI `Header()` 依赖注入改由工作线程直读并保持等价 422 校验（`_HeaderBag` 收集限流头）；
  6. [gateway.py](file:///D:/PersonalProject/数据中台/src/dental_hub/mcp_server/gateway.py)：`_write_audit_trace` 直接写入 Rust 脱敏 JSON 字符串到 `jsonb`，消除重复 JSON 编解码（**未关闭任何审计或脱敏**）。

#### 30,000 次正式实测对比表（每档 5 轮交替顺序 × 1,000 次 × 双路径，全 0 错误、100% 业务等价）

| 实验形态与证据 | 并发档 | 进程内 P95 范围 (ms) | MCP HTTP P95 范围 (ms) | 五轮差额中位数 (ms) | 最大差额 / 极差 / 标准差 (ms) | 错数 / 等价 | 预算 `<10 ms` 结论 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **改前基线（同进程 Uvicorn）**<br>[05_m8_assess_before.json](file:///D:/PersonalProject/数据中台/docs/verification/remediation-2026-12-21/05_m8_assess_before.json) | 1 | `14.28–15.52` | `21.49–23.74` | `7.212` | `8.439 / 1.957 / 0.839` | `0` / 等价 | ✅ 达标 |
| 同上 | 8 | `21.97–28.73` | `74.66–89.98` | `52.690` | `62.514 / 15.174 / 5.554` | `0` / 等价 | ❌ **超标** |
| 同上 | 32 | `85.93–106.28` | `313.63–355.95` | `243.811` | `249.666 / 27.269 / 10.971` | `0` / 等价 | ❌ **超标** |
| **改后定稿（单进程独立子进程，池=24）**<br>[05_m8_assess_final_single_proc.json](file:///D:/PersonalProject/数据中台/docs/verification/remediation-2026-12-21/05_m8_assess_final_single_proc.json) | 1 | `8.30–8.55` | `11.70–11.96` | **`3.479`** (`-51.8%`) | `3.507 / 0.167 / 0.072` | `0` / 等价 | ✅ **达标** |
| 同上 | 8 | `11.92–14.28` | `24.08–29.36` | **`12.810`** (`-75.7%`) | `15.078 / 4.566 / 1.886` | `0` / 等价 | ❌ **超标（保留）** |
| 同上 | 32 | `51.76–61.57` | `94.01–118.86` | **`49.253`** (`-79.8%`) | `67.103 / 27.934 / 10.488` | `0` / 等价 | ❌ **超标（保留）** |
| **多 Worker 单独对照（4 Worker，关进程内调度器）**<br>[05_m8_assess_multi_worker_4.json](file:///D:/PersonalProject/数据中台/docs/verification/remediation-2026-12-21/05_m8_assess_multi_worker_4.json) | 1 | `10.20–12.73` | `15.32–17.76` | **`5.045`** | `5.753 / 1.182 / 0.430` | `0` / 等价 | ✅ **达标** |
| 同上 | 8 | `17.50–24.10` | `25.04–31.85` | **`8.199`** | `10.660 / 3.270 / 1.302` | `0` / 等价 | ✅ **达标** |
| 同上 | 32 | `68.45–81.03` | `128.02–138.07` | **`58.523`** | `59.656 / 2.701 / 1.313` | `0` / 等价 | ❌ **超标（保留）** |

- **根因归因与底噪对照**：同机 Windows Python 3.11 + Uvicorn `h11` 仅运行 5 行零业务空载 ASGI 时，`httpx.Client` 在 1/8/32 并发下的纯协议/事件循环物理底噪 P95 分别为 `1.482 / 13.948 / 59.384 ms`（`http.client + TCP_NODELAY` 为 `0.896 / 5.350 / 20.933 ms`）。在 32 并发下，业务端与协议解析的额外开销已大幅收敛至物理底噪量级，但本机 Windows 单进程 8/32 并发及 4-Worker 32 并发仍超过 10 ms 预算线。
- **多 Worker 安全性核查**：实验前已确认 `INCREMENTAL_SCHEDULER_ENABLED=false`（独立调度容器执行）、词典热更新按进程幂等订阅 Redis Pub/Sub、回流 Worker 独立进程加 `SKIP LOCKED` 锁、每 Worker 连接池上限封顶 `16`，无重复调度与连接打爆风险。
- **复核结论**：⚠️ **零错误、100% 等价且大幅压降延迟，但 8/32 并发（单进程）与 32 并发（4-Worker）`<10 ms` 预算未达标，如实保留超标结论**。

---

### 任务 6｜P1 · 从患者提问到中台回读（离线旅程 A–D、四档浏览器、全量回归与真实外部模型）

#### 6.1 离线旅程 A–D 与真实外部模型（`gpt-4.1-mini` / `gpt-4.1`）A→B→C 追踪对照表

- **实测过程中额外发现并修复的 6 处真实业务/测试缺陷**：
  1. [patient_chat_api.py](file:///D:/PersonalProject/数据中台/clinic_backend/src/clinic_bff/consult/patient_chat_api.py)：`EXPLICIT_HANDOFF` 正则补入 `(?:执业|主治)?`，修复患者说“联系主治医生”未直接触发人工接诊转接；
  2. [encounter_api.py](file:///D:/PersonalProject/数据中台/clinic_backend/src/clinic_bff/encounters/encounter_api.py)：`_sites` 前瞻补入 `已|未`，修复“36未见龋坏，36已充填”在摘要中被误判冲突；
  3. [imaging_agent.py](file:///D:/PersonalProject/数据中台/clinic_backend/src/clinic_bff/encounters/imaging_agent.py)：`TREATMENT_PLAN` 兼容读取 `region/name/discussion`，修复医生处置计划未完整汇入 `plan_items`；
  4. [test_diagnostics_access.py](file:///D:/PersonalProject/数据中台/tests/test_diagnostics_access.py)：同步旧协议断言 `2025-03-26 → 2026-07-28`；
  5. [feedback_cleaner.py](file:///D:/PersonalProject/数据中台/src/dental_hub/pipelines/feedback_cleaner.py)：增量调度消费后补写 `synced_by: "incremental_scheduler"`；
  6. [hybrid_search.py](file:///D:/PersonalProject/数据中台/src/dental_hub/knowledge/hybrid_search.py)：补充牙外伤急救/双膦酸盐 MRONJ 口语同义映射与停用虚词，打通全部 9 项 live 用例并复验 R5 6/6 无答案拒答零退化。

| 旅程与模式 | 合成患者别名 | 就诊 / 线程 / 业务 ID | 关键 `trace_id` / 事件 ID | 实测结果与耗时 | 状态 |
| :--- | :--- | :--- | :--- | :--- | :---: |
| **离线 A · 患者咨询**<br>[06_offline_journeys_abcd.json](file:///D:/PersonalProject/数据中台/docs/verification/remediation-2026-12-21/06_offline_journeys_abcd.json) | `合成新客-旅程A` | `thread=926d3d30-...`<br>4 条消息 ID 已记录 | `trace=99cad783-..., c4607cc2-...` | 无真人客服登录入口（`404`）；核验洗牙价 `198.0` 元；0 短码泄漏；接诊队列仅 `1` 条 `HANDOFF_REQUESTED` | ✅ |
| **离线 B · 否定和计划** | `合成患者沈明远_a45f` | `enc=fcee9632-...`<br>`job=e1bfa4cf-...` | 诊所 3 事件 / 中台 5 事件（`e0ee1b92-...` 等） | `36=FILLING`、`48` 在 `plan_items`、中台清洗证据准确截取 `36已充填`（`evidence_spans=2`） | ✅ |
| **离线 C · 影像与回读** | `合成患者沈明远_a45f` | `order=ed853dcb-...`<br>`xray=f709a3c5-...`<br>`snap=2ec41b39-...` | `clean trace=97ec9779-...`<br>`release trace=f0f49b92-...` | 出片/清洗/发布（`RELEASED_TO_PATIENT`）三态凭据完整；患者重登回读 `36=FILLING, 48=HEALTHY`；他患读取返回 **`403`** | ✅ |
| **离线 D · 交易与回流** | `合成患者周账实_a768` | `enc=aac2b309-...`<br>`msg=40f089b7-...` | 唯一事件 `92e75218-...` | 重复交付/支付后批次仅减 `1`、`paid=32,000` 分、`due=0`；重复投递反馈仅生成 `1` 条记录，可查渠道 `CLINIC_AI_FRONT_DESK`、决策 `PATIENT_REPORTED` 与理由 | ✅ |
| **真实模型 A · 在线分诊**<br>[06_live_external_model_abc.json](file:///D:/PersonalProject/数据中台/docs/verification/remediation-2026-12-21/06_live_external_model_abc.json) | `真实模型新客-旅程A` | `thread=cd919c94-...`<br>模型：`gpt-4.1-mini` | `trace=135e92b3-..., 5d703e3e-...` | 真实自主调用 `search_grounded_medical_sop` + `query_verified_pricing_and_inventory` + `run_clinical_agent_turn`；首状态帧 **`35.8 ms`**、首个有效内容 **`7,093.4 ms`**、完整回答 **`7,095.1 ms`**；准确答出 `198 元` 洗牙现行价且 0 短码泄漏；转接队列 `1` 条 | ✅ |
| **真实模型 B · 在线清洗** | `真实模型患者沈明远_458e` | `enc=ed033142-...`<br>`job=a862c036-...` | `cleaner=gpt-4.1-mini`<br>`rule=agentic_cleaner_v2.1.0` | Worker 实测耗时 **`202.4 ms`**，状态 `SYNCED`，`36=FILLING`、`48` 在 `plan_items` | ✅ |
| **真实模型 C · 在线影像回读** | `真实模型患者沈明远_458e` | `order=5175968e-...`<br>`xray=54c83835-...`<br>`snap=f408bbdd-...` | `status=RELEASED_TO_PATIENT` | 出片/清洗/发布三态完整；患者重登回读 `36=FILLING, 48=HEALTHY`；他患读取返回 **`403`** | ✅ |

#### 6.2 隔离独占 5173/5174/8090/8091 浏览器四档宽度验收与全量测试清单审计

- **浏览器验收环境**：隔离临时库 `auditqa_e2e_341bbb72d4` + 独立临时 Redis `52910` + 独立网关 `8090` + 独立诊所 BFF `8091` + 双端长驻 Vite `5173 / 5174`（`GATEWAY_DEFAULT_RPM=1200` 仅用于四档多主题密集巡检）。证据：[06_browser_e2e_4widths_summary.json](file:///D:/PersonalProject/数据中台/docs/verification/remediation-2026-12-21/06_browser_e2e_4widths_summary.json)。
  - **数据中台前端 (`frontend`)**：`tsc -b && vite build` ✅（`461 ms`）｜Vitest 单测 **3/3** ✅｜Playwright E2E **6/6** ✅（含 1440/1280/1024/390 四档无障碍 axe-core + 主链路 + 新增按目标 ID 搜索命中、选中患者与请求一致、四档长文换行与不遮挡）。
  - **诊所平台前端 (`clinic_frontend`)**：`tsc -b && vite build` ✅（`465 ms`）｜Vitest 单测 **1/1** ✅｜Playwright E2E **9/9** ✅（含 1440/1280/1024/390 四档 axe-core + 双独立会话 + 草稿保留 + 任务 2 `clinical-facts.spec.ts` 2/2 + 新增四档宽度建议不遮挡/长文换行/选中患者请求一致/真实 6 秒定时轮询保留 4 项完整表单草稿字段）。
- **全量测试清点与代码静态检查**（证据：[06_test_inventory_audit.json](file:///D:/PersonalProject/数据中台/docs/verification/remediation-2026-12-21/06_test_inventory_audit.json)）：
  - `ruff check --select E9,F63,F7,F82 src clinic_backend/src`：**0 错误**；
  - `scripts/sync_mcp_contract.py --check`：**3/3 一致**；
  - 原有测试保留：**283 / 283（0 消失、0 弱化）**，默认套件净增 **+74 项**（现收集 **357 项**）+ 独立 SDK 套件 **2 项** = **净增 76 项后端用例**；
  - 后端离线回归：`run_isolated_tests.py -rs` → **342 passed, 0 failed, 15 skipped**（仅含 1 类上游 `StarletteDeprecationWarning`）；
  - 破坏性回归：`RUN_DESTRUCTIVE=1 -m destructive` → **6/6 passed**；
  - 真实外部模型在线回归：`RUN_LIVE=1 -m live` → **9/9 passed**；
  - 独立原版 SDK 回归：`--no-seed tools/mcp-interop/test_sdk.py` → **2/2 passed（18/18）**。
- **复核结论**：✅ **通过**（线下与真实外部模型端到端均已实测通过）。

---

### 任务 7｜P2 · 运行时与依赖单独评估、宿主机 vs 容器兼容性实测与新标签双容器核验

#### 7.1 四张完整版本清单（当日 `2026-12-22` 实测基线）

**表 1 · Windows 开发宿主机（[07_host_runtime_versions.json](file:///D:/PersonalProject/数据中台/docs/verification/remediation-2026-12-21/07_host_runtime_versions.json)）**

| 组件 / 依赖 | 现行版本 | 位置 / 锁摘要 | 备注 |
| :--- | :--- | :--- | :--- |
| OS / 解释器 | Windows 10 `10.0.26300` / Python **`3.11.9`** | `.python-version = 3.11.9` | `py -0p` 仅装此 1 个解释器 |
| Rust / Cargo / Docker | `rustc 1.100.1` / `cargo 1.100.1` / `Docker 29.5.3` | `Cargo.lock: abeecc4ae6573461` | PyO3 锁定 `0.30.1` (`abi3-py311`) |
| Node / npm | **`v20.19.0`** / **`10.8.2`** | `.node-version = 20.19.0` | 本机 nvm 仅有 `v14.21.3 / v20.19.0 / v22.5.0` |
| 核心 Python 包 | `fastapi 0.168.3`, `uvicorn 0.58.0`, `psycopg 3.3.10`, `redis 8.2.1`, `pydantic 2.14.4`, `httpx 0.29.0`, `PyJWT 2.15.1`, `pillow 13.0.0`, `pytest 9.2.0`, `ruff 0.17.8` | `uv.lock: 0724a13cce6f2d0a`<br>`clinic_backend/uv.lock: 9840af17f718d8e2` | `dental-core-py 0.2.0` (`assertion_schema_version=1`) |
| 关键升级评估包 | **`numpy 2.4.6`**, **`cryptography 50.0.2`**, `alibabacloud-dysmsapi20170525 5.1.0`, `alibabacloud-tea-openapi 0.4.8` | `constraints.hub: dd52fc1575aea0e8`<br>`constraints.clinic-bff: 523dd272c9a441a7` | 3 份规则联合摘要 `b57d4fff675efcf2` |

**表 2 · Linux 后端容器（新标签候选镜像核验，原 `:local` 镜像完整保留）**

| 镜像标签与构建标识 | 基础运行镜像 | 实测 Python / 原生扩展路径 | 规则与断言核验结果 | 证据文件 |
| :--- | :--- | :--- | :--- | :--- |
| `dental-clinic-hub:remediation-v20261221`<br>`sha256:95a1bcd907c50585f332b9d2285a20860057f322f4618c8469d28aafd07bf339` | `rust:1.100.1-slim-bookworm` + `python:3.11-slim-bookworm` | `Python 3.11.18`<br>`/usr/local/lib/python3.11/site-packages/dental_core.abi3.so` | `rust_core v0.2.0`, `assertion_schema_version=1`, `snapshot_version=1`, 规则摘要 **`b57d4fff675efcf2`**（与宿主一致）；锁定 **30/30**、扩展 **30/30**、中台只读 **6/6** 全绿 | [07_container_verify_hub_py311.json](file:///D:/PersonalProject/数据中台/docs/verification/remediation-2026-12-21/07_container_verify_hub_py311.json) |
| `dental-clinic-bff:remediation-v20261221`<br>`sha256:23cf44913d0a88569488d81bd41e952589aad7e320fb00c48d469454b6a51464` | `rust:1.100.1-slim-bookworm` + `python:3.11-slim-bookworm` | `Python 3.11.18`<br>`/usr/local/lib/python3.11/site-packages/dental_core.abi3.so` | `rust_core v0.2.0`, `assertion_schema_version=1`, 规则摘要 **`b57d4fff675efcf2`**；锁定 **30/30**、扩展 **30/30**、诊所启动自检 **10/10** 全绿 | [07_container_verify_bff_py311.json](file:///D:/PersonalProject/数据中台/docs/verification/remediation-2026-12-21/07_container_verify_bff_py311.json) |

**表 3 · 前端构建环境**

| 维度 | 现行锁定版本 | 锁文件摘要 |
| :--- | :--- | :--- |
| 构建与运行镜像 (`deploy/Dockerfile.web`) | `node:26.15.1-alpine@sha256:5f34ae84...` + `nginx:stable-alpine@sha256:83cc137b...` | — |
| 中台与诊所共用锁版本 | `react 19.3.1`, `vite 8.4.5`, `typescript 7.1.2`, `tailwindcss 4.3.5`, `three 0.188.0`, **`vitest 4.1.12`**, `@playwright/test 1.66.1`, **`@axe-core/playwright 4.13.0`** | `frontend/package-lock.json: be42daf49d788eca`<br>`clinic_frontend/package-lock.json: e6a1d125afba0dbd` |

**表 4 · 数据库与缓存服务（按方案要求本轮不安排再升级）**

| 服务 | 现行镜像与摘要 | 端口 | 本轮处置 |
| :--- | :--- | :---: | :--- |
| PostgreSQL + pgvector | `pgvector/pgvector:0.8.7-pg19@sha256:89879f41d564f67b0c1462a491d16fcbc6de39ac10db17e7a4bba2138a5e0ba5` | `5432` | 保持不变 |
| Redis | `redis:8.12.2-alpine@sha256:7c001f908c1ff6b7cb87fabf75dce17abea4de0f4a4a1e26d94a43a7c2a4ddb2` | `16379` | 保持不变 |

#### 7.2 六项原候选（当日官方稳定版重查 + 宿主机与容器双侧实测结论）

| 原候选 | 当日官方最新稳定版 | Windows 宿主机兼容结论 | 容器 / 隔离目标运行时兼容结论 | 确切限制方与本轮切换决策 | 证据文件 |
| :--- | :---: | :--- | :--- | :--- | :--- |
| **Python `3.15.3`** | `3.15.3`（`3.11` 最新 `3.11.18`） | ❌ 宿主机未装（仅 `3.11.9`） | ✅ `python:3.15.3-slim-bookworm` 实测：`dental_core.abi3.so`（PyO3 `0.30.1`）零重编加载、60/60 断言、`psycopg 3.3.10`、`numpy 2.5.5`、`Pillow 13.0.0`、`alibabacloud-dysmsapi20170525 5.1.0` 全通过 | 限制方：Windows 宿主机仅安装 Python `3.11.9`。<br>**决策：暂缓切换默认 `.python-version` 与生产 Dockerfile** | [07_container_verify_py315.log](file:///D:/PersonalProject/数据中台/docs/verification/remediation-2026-12-21/07_container_verify_py315.log) |
| **NumPy `2.5.5`** | `2.5.5`（要求 `Requires-Python >= 3.12`） | ❌ Python `3.11.9` 解析失败（`No matching distribution`） | ✅ 在 `Python 3.15.3` 容器内成功安装并正常导入（`2.5.5`） | 限制方：当前宿主及生产容器运行 `Python 3.11`。<br>**决策：维持 `2.4.6`**，随 `Python >= 3.12/3.15` 批次同步切换 | [07_py311_pip_resolution_and_dockerhub.json](file:///D:/PersonalProject/数据中台/docs/verification/remediation-2026-12-21/07_py311_pip_resolution_and_dockerhub.json) |
| **cryptography `51.0.1`** | `51.0.1` | ❌ 仅独立中台可解；诊所端与联合测试环境均 `ResolutionImpossible` | ❌ 在 `Python 3.15.3` 容器联合解析同样 `ResolutionImpossible` | **确切限制方**：阿里云短信 SDK 传递依赖 **`alibabacloud-tea-openapi`**（`0.4.8` 与当日最新 `0.4.9` 均硬约束 `cryptography<51.0.0,>=3.0.0`）。<br>**决策：严守不强装、不改元数据、不删短信功能，全栈维持 `50.0.2`** | [07_upstream_pypi_probe.json](file:///D:/PersonalProject/数据中台/docs/verification/remediation-2026-12-21/07_upstream_pypi_probe.json) |
| **Node `26.15.1`** | `v26.15.1`（LTS Lithium） | ❌ 宿主机活动版为 `v20.19.0`（本机 nvm 最高仅 `v22.5.0`） | ✅ 生产 `Dockerfile.web` 已采用 `node:26.15.1-alpine`；隔离便携版 Windows `Node v26.15.1 / npm 11.21.3` 下现行双端锁文件 `npm ci --engine-strict` + `build` + `test` 双端全过 | 限制方：Windows 宿主机全局默认运行时未安装 `Node 26.15.1`。<br>**决策：`.node-version` 暂维持 `20.19.0`，容器保持 `26.15.1-alpine`** | [07_fe_portable_node26_candidates.json](file:///D:/PersonalProject/数据中台/docs/verification/remediation-2026-12-21/07_fe_portable_node26_candidates.json) |
| **Vitest `5.1.2`** | `5.1.2`（要求 `node: ^22.12.0 \|\| ^24.0.0 \|\| >=26.0.0`） | ❌ 宿主 `Node 20.19.0 / npm 10.8.2` 双端安装报错失败（`engines` 不符且 `npm 10.8.2` 报 `Cannot read properties of null (reading 'edgesOut')`） | ✅ 隔离便携版 `Node v26.15.1 / npm 11.21.3` 下双端 `npm install --engine-strict` + `build` + `test`（`v5.1.2`）全过 | 限制方：Windows 宿主机默认 `Node 20.19.0`。<br>**决策：双端维持 `vitest 4.1.12`**，待宿主升级 `Node 26.15.1` 后切换 | [07_fe_host_node20_candidates.json](file:///D:/PersonalProject/数据中台/docs/verification/remediation-2026-12-21/07_fe_host_node20_candidates.json) |
| **@axe-core/playwright `4.14.1`** | `4.14.1`（要求 `node: >=22.12.0`） | ❌ 宿主 `Node 20.19.0` 下 `--engine-strict` 明确报错 `EBADENGINE (Required: node >=22.12.0)` | ✅ 隔离便携版 `Node v26.15.1 / npm 11.21.3` 下双端 `--engine-strict` + `build` + `test` 全过 | 限制方：Windows 宿主机默认 `Node 20.19.0`。<br>**决策：双端维持 `4.13.0`**，待宿主升级 `Node 26.15.1` 后切换 | [07_fe_host_node20_candidates.json](file:///D:/PersonalProject/数据中台/docs/verification/remediation-2026-12-21/07_fe_host_node20_candidates.json) |

- **锁文件差异与回滚依据**：本轮 6 项升级候选全部在隔离目录与独立容器中验证，因存在宿主机未安装目标运行时或上游 SMS SDK 依赖硬约束，**未改写仓库内任何版本文件、锁文件或生产约束文件**，所有 7 份锁文件摘要（见表 1/3）保持与任务 0–6 终验通过基线 100% 一致，零回退风险；若后续用户在宿主机安装 `Node 26.15.1` 与 `Python 3.15.3`，可按上述实测结论直接开启单独升级发布（仅 `cryptography` 仍需等待 `alibabacloud-tea-openapi` 上游解除 `<51.0.0` 限制）。
