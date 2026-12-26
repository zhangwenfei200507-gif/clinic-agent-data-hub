# 系统架构与核心技术设计

本文档面向工程研发与架构评审人员，说明 **口腔医疗 Agent 数据中台 & 智慧诊所双端平台** 的系统分层、Rust 确定性内核、MCP `2026-07-28` 控制面、双时态 3D 牙位仲裁及隐私安全边界。

---

## 1. 分层职责与服务边界

| 层次 | 模块路径 | 核心职责 | 严禁越界红线 |
| :--- | :--- | :--- | :--- |
| **数据中台前端** | `frontend/` (`:5173`) | 主控拓扑、患者脱敏 3D 档案、中文知识库与黄金词典、全自动清洗三栏解剖台、员工与诊断管理 | 不执行前端正则猜牙位（直接消费 Rust UTF-16 `evidence_spans`）；无人工审核队列 |
| **诊所服务前端** | `clinic_frontend/` (`:5174`) | 患者端（AI 客服、健康档案、3D 牙位、账单）+ 主治医师端（接诊、AI 影像、3D 签发、方案与收费） | 共享 `frontend/src/components/dental3d/` 与 `.glb` 单源模型，不复制粘贴 |
| **诊所平台 BFF** | `clinic_backend/src/clinic_bff/` (`:8091`) | 患者会话与员工鉴权、门诊/影像/账单事务、持久化连接池（`hub_client.py` `HubPool`）与 MCP 客户端传输校验 | 严禁跨包 `import dental_hub` 或直读中台 Vault；临床读写全部经 `POST /mcp` |
| **数据中台网关** | `src/dental_hub/` (`:8090`) | MCP `2026-07-28` 统一协议分派、RBAC/配额/护栏、混合知识检索与证据重排、全自动清洗与可观测聚合 | 仅接受 `2026-07-28` 单一协议；所有跨服务工具/资源/提示词必经 `McpDispatcher` 写审计 |
| **Rust 确定性内核** | `native/dental_core/` | 牙位语义断言、防噪声词法、单遍 PII 脱敏、全量本体与禁忌否定窗、双时态 3D 仲裁、RRF 融合 | 纯内存、确定性、零 I/O、释放 Python GIL；生产强制 `DENTAL_TERM_ENGINE=rust` |

---

## 2. Rust 五 Crate 确定性临床内核（`native/dental_core`）

```text
native/dental_core/
├── Cargo.toml                  # Workspace (edition = "2024", resolver = "3")
├── Cargo.lock                  # 唯一依赖锁文件（供多阶段 Docker 缓存层复用）
└── crates/
    ├── dental-fdi/             # Pass1 噪声掩码 → Pass2 AhoCorasick防截断 → Pass3 语义断言 Schema v1 + UTF-16 Span
    ├── dental-privacy/         # 单遍分层 PII 脱敏（含 GB 11643 身份证校验码）、JSON 树递归擦除、分受众短码剥离
    ├── dental-terms/           # 6 大本体 + PG 动态词典 ArcSwap 无锁热重载 + 26 条禁忌否定/转折窗 + RRF 融合
    ├── dental-guard/           # 权威报价与引用核验 + 21 类高敏病史 RBAC 裁剪 + 双时态 3D 冲突仲裁状态机
    └── dental-core-py/         # PyO3 0.30.1 (abi3-py311) 统一绑定层，产出单扩展 dental_core
```

### 临床语义断言模型（`assertion_schema_version = 1`）
- **主语（`subject`）**：区分 `PATIENT`（患者本人）、`OTHER_PERSON`（如“我妈妈左下 6 缺牙”）、`UNKNOWN`，家属描述绝不写入本人牙位现状。
- **极性（`polarity`）**：区分 `PRESENT`（肯定存在）、`NEGATED`（如“36 号牙尚未拔除”“36 号牙未见龋坏”）、`UNCERTAIN`；局部否定绝不自动回填为“全牙健康”。
- **时态（`temporality`）**：区分 `CURRENT` / `HISTORICAL` / `COMPLETED`（如“36 号牙已充填”）与 `PLANNED`（如“计划 48 拔除”），计划项只进入 `plan_items`，不改写现症。
- **意图（`intent`）**：区分 `FINDING`、`PROCEDURE`、`PLAN`、`QUESTION`（如“36 号牙只咨询种植费用”）与 `NOISE`（如“报价 38 元”“12 月 18 日”“36.8℃”）。

### 双时态 3D 牙位仲裁四条铁律（`dental-guard`）
1. **权威分层**：`DoctorReleasedTwin (40) > DoctorClinicalNote (30) > ImagingAiDraft (20) > PatientReported (10)`；已签发（`RELEASED_TO_PATIENT`）快照恒享最高权威，彻底消除中台、医生端与患者端三方 3D 视图分裂。
2. **计划保护**：`TREATMENT_PLAN` 恒返回 `PlanOnlyNoMutate`，绝不覆写牙位现症。
3. **合法单向演进**：仅在 `new.rank >= old.rank` 且符合临床演进（如 `Missing -> Implant`、`Caries -> Filling/RootCanal/Crown`）时返回 `EvolveSupersede`；低权威挑战高权威或不可逆矛盾（如 `Missing -> Healthy`）一律自动隔离为 `ConflictIsolate`。
4. **回流幂等**：同 `(patient_uuid, fdi_code, condition, event_date, content_hash)` 自动返回 `DeduplicateSkip`。

---

## 3. MCP `2026-07-28` 统一控制面

- **唯一契约源**：[`shared/mcp-contract.json`](../shared/mcp-contract.json) 定义协议版本、请求头、6 个可缓存完成方法（`server/discover`、`tools/list`、`resources/list`、`resources/templates/list`、`resources/read`、`prompts/list`，均统一经 `finalize_result` 返回顶层 `ttlMs: 0, cacheScope: "private"`）及错误码；通过 `scripts/sync_mcp_contract.py --check` 防止三端漂移。
- **双通道统一分派**：HTTP（`POST /mcp`，支持 Streamable SSE 5 秒进度心跳）、stdio（`mcp_stdio.py`，强制 API Key 鉴权与配额）、进程内内置 Agent（`internal_mcp`）与后台回流 Worker（`worker_mcp`）全部收敛至 `McpDispatcher`，逐条校验 RBAC、执行 Redis Lua 限流并将真实微秒级 Rust 耗时与数据库/模型耗时写入分区表 `agent_audit_traces`。
- **高并发传输与进程架构**：
  - 网关内按 `(tenant_id, branch_id, app_id, role)` 合并并发查价读取（[`db.py`](../src/dental_hub/db.py)），鉴权、配额与审计仍严格逐条落盘；
  - Windows 本地四进程采用单一入口接收连接再分发至独立工作进程（[`local_workers.py`](../src/dental_hub/mcp_server/local_workers.py)），Linux 生产环境采用 `uvicorn --workers 4`；诊所端患者路由（[`hub_client.py`](../clinic_backend/src/clinic_bff/hub_client.py)）与员工/医师路由（[`doctor_bridge.py`](../clinic_backend/src/clinic_bff/auth/doctor_bridge.py)）均统一接入持久化 HTTP 连接池（`HubPool`），复用底层 TCP/TLS 连接同时逐请求隔离 Cookie 与 CSRF 令牌。

---

## 4. 混合知识检索与防幻觉拒答机制

1. **术语扩展与多路召回**（`hybrid_search.py`）：Rust `dental-terms` 提取标准医学编码与口语同义词 → PostgreSQL `content_tsv` GIN 全文索引 + 可选 `pgvector(1024)` 向量召回 → RRF 融合。
2. **证据级重排与文档级边际衰减多样性**（`hybrid_search.py`）：避免长篇指南总标题命中导致无关小节挤占前五，优先保障直接匹配的药品说明书、禁忌红线与具体临床小节进入 Top 5；在未指定单一 `doc_type` 时锁定首位临床证据不动，并对已入选同文档后续切片施加温和边际折扣（`-0.14` / `-0.36 * cnt`），避免单文档多切片扎堆挤占跨文档独立证据。
3. **严格拒答护栏**：对知识库无权威依据的虚构概念或越界询问，工具层明确返回 `STRICT_REFUSAL` 且 `items=[]`，杜绝大模型自由发挥编造诊疗或报价结论。

---

## 5. 隐私脱敏与多租户安全设计

- **物理隔离的边缘 Vault**：真实姓名、手机号、证件号仅以 AES-256 加密保存在本地 SQLite Vault（`volumes/vault/local_vault.db`），主数据库 `patient_master_index` 与所有事件/审计表仅存不可逆 UUID 与脱敏文本。
- **PostgreSQL 强制 RLS**：应用账号 `agent_app_role` 不具备 `BYPASSRLS`，每次连接在事务内设置 `app.current_tenant_id` 与 `app.current_branch_id`，跨租户与跨门店读取在数据库引擎层直接拦截。
- **分受众响应整形**：面向 `PATIENT` 的 AI 回复强制经 Rust `format_for_audience` 剥离全部半角/全角 `[依据: ... | chunk:... | raw:...]` 内部溯源标签并将占位符转为友好提示；面向 `DOCTOR` / `ADMIN` 保留可点击验证的完整溯源引用。

---

## 6. 核心业务术语

- **患者档案**：脱敏主索引（UUID）与边缘加密 Vault 映射构成的长期口腔临床档案，关联历次就诊、3D 牙位快照与警示。
- **门诊就诊与签署病历**：主治医师接诊后形成的诊疗记录范围，支持病历签署、补记、AI 影像检查单、治疗方案确认与费用结算。
- **AI 影像与 3D 牙位签发**：主治医师下达影像检查单后，由影像 AI Agent 生成二维口腔 X 光片并同步中台清洗出 3D 牙位草案；经医师核验签发（`RELEASED_TO_PATIENT`）后向患者端只读发布。
