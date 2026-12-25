# Clinic Agent Data Hub — 口腔医疗 Agent 数据中台 & 智慧诊所双端平台

> 基于 **Rust 确定性临床内核（`dental_core`）**、**严格单一协议 MCP `2026-07-28` 控制面** 与 **交互式 3D 32 颗口腔牙位数字孪生** 的本地可信口腔医疗数据中台与诊所一体化开源参考工程。

[![Rust Core](https://img.shields.io/badge/Rust%20Core-dental__core%20v0.2.0-orange?logo=rust)](#rust-确定性临床内核)
[![MCP Protocol](https://img.shields.io/badge/MCP-2026--07--28%20Strict-0d9488)](#mcp-2026-07-28-统一控制面)
[![Python](https://img.shields.io/badge/Python-3.11+-3776ab?logo=python&logoColor=white)](#环境要求)
[![React 19 + Three.js](https://img.shields.io/badge/Frontend-React%2019%20%2B%20Three.js-61dafb?logo=react)](#双端界面预览)
[![PostgreSQL 19 + pgvector](https://img.shields.io/badge/Database-PG%2019%20%2B%20pgvector-336791?logo=postgresql&logoColor=white)](#架构总览)
[![Redis 8](https://img.shields.io/badge/Cache-Redis%208-dc382d?logo=redis&logoColor=white)](#架构总览)

---

## 核心理念：确定性临床护栏 × 智能体可观测协同

医疗场景不能把牙位判定、禁忌拦阻、隐私脱敏与病历冲突交给大模型“碰运气”。本工程将**确定性临床规则**下沉至零 Python GIL 阻塞的五 Crate Rust 原生内核，将**跨服务临床读写、知识检索、脱敏身份还原与 AI 对话**全部收口至标准 **MCP `2026-07-28`** 协议总线，实现：

- **0 明文 PII 入主库**：患者真实姓名、手机号、身份证号仅加密留存于边缘本地 Vault；PostgreSQL 强制开启非 `BYPASSRLS` 多租户行级安全策略（RLS）。
- **Rust 确定性语义断言（`assertion_schema_version = 1`）**：逐句区分主语（本人 vs 家属）、极性（肯定 vs 否定）、时态（现症/已完成 vs 诊疗计划）与意图（临床发现 vs 价格咨询），彻底杜绝把“36 号牙尚未拔除”“计划 48 拔除”“报价 38 元”“我妈妈左下 6 缺牙”误写入患者 3D 牙位现状。
- **全自动 Agent 清洗与双时态冲突隔离**：无人工审核队列；患者自述（低权威）、影像 AI 草案与主治医师已核验病历按权威等级严格仲裁，不可逆冲突自动隔离并保留 UTF-16 原文证据锚点。
- **双端一体化闭环**：诊所前端（患者咨询/档案/3D 牙位 + 主治医师接诊/AI 影像出片/签发）与数据中台控制台（暗夜/亮白双主题、多智能体神经拓扑、MCP 链路透视、全中文医学知识库与黄金词典）通过统一契约协同运行。

---

## 架构总览

```mermaid
flowchart TB
    subgraph FE["双端 Web 应用"]
        HUB_UI["数据中台控制台 :5173<br/>工作台拓扑 · 患者3D档案 · 知识与词典 · 自动清洗"]
        CLINIC_UI["诊所服务平台 :5174<br/>患者AI客服/3D档案 · 主治医师工作台/AI影像"]
    end

    subgraph SVC["业务服务与统一控制面"]
        BFF["诊所 BFF :8091 (FastAPI)<br/>会话隔离 · 门诊/影像/账单 · 持久化连接池"]
        GW["数据中台网关 :8090 (FastAPI + MCP 2026-07-28)<br/>18 Tools · 5 Resource Templates · Prompts · SSE 心跳"]
        WORKER["异步 Worker 与调度器<br/>clinic_feedback_worker · incremental_scheduler"]
    end

    subgraph RUST["native/dental_core (PyO3 abi3 · 零 GIL 阻塞)"]
        FDI["dental-fdi<br/>防噪声词法 · 断言Schema v1 · UTF-16 Span"]
        PRIV["dental-privacy<br/>单遍PII脱敏 · GB11643校验 · 分受众剥离短码"]
        TERMS["dental-terms<br/>ArcSwap无锁热重载词典 · 26禁忌否定窗 · RRF"]
        GUARD["dental-guard<br/>双时态3D仲裁 · 权威报价/引用核验 · RBAC裁剪"]
    end

    subgraph DATA["本地可信数据底座"]
        PG["PostgreSQL 19 + pgvector<br/>多租户 RLS · 临床时间轴 · 3D快照 · 审计链路"]
        REDIS["Redis 8<br/>L1 患者热缓存 · Lua 限流 · Pub/Sub 词典热更新"]
        VAULT["边缘本地隐私 Vault (SQLite + AES-256)<br/>仅存脱敏映射，禁止出网"]
    end

    HUB_UI --> GW
    CLINIC_UI --> BFF
    BFF -- "严格 MCP 2026-07-28 (HTTP)" --> GW
    WORKER -- "worker_mcp 幂等回流" --> GW
    GW --> RUST
    BFF --> RUST
    GW --> PG & REDIS & VAULT
    BFF --> PG & REDIS
```

详细模块划分、状态机铁律与协议契约请见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

---

## 双端界面预览

> 完整 15 张全链路高清截图（含暗夜/亮白双主题、3D 32 颗牙位数字孪生、AI 客服首页、黄金词典与 390px 移动端适配）请查看 **[`ui/` UI 界面截图集](ui/README.md)**。

### 数据中台控制台（`http://127.0.0.1:5173`）

| 主控工作台与多智能体拓扑（暗夜中控模式） | 全自动清洗三栏解剖台（Rust 内核 + 原文锚点） |
| :---: | :---: |
| ![数据中台主控工作台](ui/01_hub_workbench_dark.png) | ![自动清洗记录解剖台](ui/04_hub_cleaning_workbench_dark.png) |

| 暗夜全息 3D 32 颗 FDI 牙位数字孪生（真实缺牙空槽） | MCP 链路透视与双层 JSON-RPC 审计抽屉 |
| :---: | :---: |
| ![3D 32 颗牙位数字孪生](ui/06_hub_3d_dental_twin_dark.png) | ![MCP 链路透视抽屉](ui/02_hub_mcp_trace_drawer_1440.png) |

| 权威中文医学知识库、拒答护栏与黄金词典 | 清洗逐项预演与诊断测试沙箱 |
| :---: | :---: |
| ![权威医学知识库与检索](ui/08_hub_knowledge_search_dark.png) | ![中台清洗逐项预演](ui/05_hub_cleaning_preview_sandbox.png) |

### 智慧口腔诊所平台（`http://127.0.0.1:5174`）

| 患者与员工统一入口（免复杂验证码沙箱体验） | 患者端首页与 AI 口腔客服主视觉 |
| :---: | :---: |
| ![诊所患者与员工统一入口](ui/11_clinic_patient_login.png) | ![患者端首页 AI 口腔客服](ui/12_clinic_patient_home_ai_hero.png) |

| 患者口腔健康档案与已核验就诊时间轴 | 诊所端医生签发 3D 32 颗全口牙位图 |
| :---: | :---: |
| ![患者口腔健康档案](ui/13_clinic_patient_records.png) | ![诊所端 3D 牙位图](ui/15_clinic_doctor_3d_twin_light.png) |

---

## 核心技术特性

### 1. Rust 确定性临床内核（`native/dental_core`）
- **5 Crate Workspace**：`dental-fdi`、`dental-privacy`、`dental-terms`、`dental-guard`（零 Python 依赖，独立 `cargo test` 毫秒级运行）+ `dental-core-py`（PyO3 `0.30.1` `abi3-py311` 薄封装）。
- **语义断言 Schema v1**：输出完整 `assertions[]`（`subject` / `polarity` / `temporality` / `intent` / `start_byte` / `end_byte` / `utf16_start` / `utf16_end`），前端清洗界面零正则直接按 UTF-16 偏移高亮。
- **权威医学本体与无锁热重载**：内置 6 大本体（FDI 牙位、牙面与体征、诊疗项目、ICD-10、高危过敏药、26 条临床禁忌规则）+ PostgreSQL 1,224+ 条动态专科词典，通过 `ArcSwap` + Redis Pub/Sub 跨进程原子热切换（实测对齐 `0.083 s`、735 次并发读 `0` 撕裂）。
- **微秒级性能**：全套组合规则（脱敏 + 牙位断言 + 禁忌否定窗 + 报价引用护栏）5 轮实测中位数 **P50 `48.2–49.5 μs`、P95 `88.8–103.2 μs`**，64 线程并发 `0` 错误。

### 2. MCP `2026-07-28` 统一控制面
- **单一严格协议**：由唯一契约源 [`shared/mcp-contract.json`](shared/mcp-contract.json) 生成并校验中台 Python、诊所 Python 与前端 TypeScript 常量（`scripts/sync_mcp_contract.py --check`），彻底移除旧版协议与未鉴权端点。
- **三大原语全闭环**：18 个 RBAC 受控临床工具 + 5 组患者/知识/价目业务模板 Resources + 公开/内部隔离的版本化 Prompts，支持 Streamable HTTP 5 秒进度心跳防断流与异步独立落库。
- **原版官方 SDK 正式互通**：独立工程 [`tools/mcp-interop`](tools/mcp-interop/package.json) 使用原版 `@modelcontextprotocol/client@2.6.0` 通过 HTTP（9/9）与 stdio（9/9）共 **18/18** 全动作互通校验，并包含损坏响应负向解析拦截测试。

### 3. 3D 32 颗牙位数字孪生与 AI 影像链路
- 基于 Three.js 与单源共享解剖模型（[`frontend/public/models/dental_arch_core.glb`](frontend/public/models/dental_arch_core.glb)）呈现真实可交互 32 颗牙位（缺牙真实空槽、补牙/根管/牙冠/种植/阻生/龋坏状态着色与逐牙点击详情）。
- 完整本地闭环：主治医师开具影像检查单 → 影像 AI Agent 即时生成二维 X 光片 → 数据中台经 MCP 自动清洗为 3D 32 颗牙位快照 → 医师核验签发（`RELEASED_TO_PATIENT` 升格最高权威）→ 患者端只读旋转查看，跨患者访问严格返回 `HTTP 403`。

---

## 仓库目录结构

```text
.
├── native/dental_core/        # Rust 五 Crate 确定性临床内核 (Cargo Workspace + PyO3)
│   └── crates/                # dental-fdi / dental-privacy / dental-terms / dental-guard / dental-core-py
├── src/dental_hub/            # 数据中台后端 (FastAPI + MCP 2026-07-28 网关 + 清洗与检索)
│   ├── agent_core/            # 生产内置角色 Agent（统一经内部 MCP 通道调用）
│   ├── edge_privacy/          # 边缘本地脱敏 Vault 与文本/DICOM 脱敏封装
│   ├── knowledge/             # 混合检索、证据重排、本体索引与词典热重载
│   ├── mcp_server/            # MCP 协议、网关护栏、3D 孪生、并发分发与可观测接口
│   └── pipelines/             # 全自动清洗引擎、增量调度与诊所反馈回流 Worker
├── clinic_backend/src/clinic_bff/  # 诊所平台 BFF (患者咨询/档案/账单 + 医生接诊/AI 影像)
├── frontend/                  # 数据中台控制台前端 (React 19 + Vite 8 + Tailwind 4 + Three.js)
├── clinic_frontend/           # 智慧口腔诊所前端 (患者端 + 主治医师端，共享 @dental 3D 组件)
├── shared/                    # 跨前后端唯一协议契约 (mcp-contract.json) 与中文临床词典映射
├── sql/                       # 不可变顺序 PostgreSQL 19 迁移脚本 (01–19) 与安全核查 SQL
├── trusted_sources/           # 权威口腔词典、临床禁忌规则与中文化知识源
├── deploy/                    # 多阶段冻结 Dockerfile、生产 Compose、Caddyfile 与部署手册
├── scripts/                   # 迁移、规则门禁、隔离测试 runner、成本评估与本地启动脚本
├── tools/                     # 原版 MCP SDK 互通校验 (mcp-interop) 与权威数据源采集工具
├── tests/                     # 后端离线/集成/破坏性/在线评测套件及黄金标注数据集
├── docs/                      # 架构说明、辅助静态图与独立复验报告归档
└── ui/                        # 双端全链路 UI 界面高清截图集（15 张，附导览 README）
```

---

## 本地快速启动

### 环境要求
- **Python** `3.11+`（项目基线锁 `3.11.9`）
- **Rust / Cargo** `1.86+`（项目基线 `1.100.1`，用于编译 `native/dental_core`）
- **Node.js** `20.19+`（容器构建采用 `node:26.15.1-alpine`）
- **Docker Desktop**（启动 `pgvector/pgvector:0.8.7-pg19` 与 `redis:8.12.2-alpine`）

### 1. 准备配置与基础设施

```powershell
# 1. 复制本地环境模板并按需填写模型 API Key（真实 .env 已被 .gitignore 忽略）
Copy-Item .env.example .env

# 2. 启动 PostgreSQL 19 (5432) 与 Redis 8 (16379)
docker compose up -d --wait
```

### 2. 安装 Python 依赖与编译 Rust 临床内核

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e . -e .\clinic_backend maturin pytest ruff

# 验证 Rust 工作区并编译安装 dental_core 原生扩展
cargo test --locked --workspace --manifest-path native/dental_core/Cargo.toml
.\.venv\Scripts\maturin.exe develop --release --manifest-path native/dental_core/crates/dental-core-py/Cargo.toml

# 执行数据库迁移并自检运行环境
$env:PYTHONPATH = 'src;clinic_backend/src;.'
.\.venv\Scripts\python.exe scripts/apply_schema_migrations.py
.\.venv\Scripts\python.exe scripts/check_runtime_versions.py
```

### 3. 启动双端后端与前端（4 个独立终端）

```powershell
# 终端 1：数据中台 MCP 网关 (:8090)
# 日常开发单进程：
$env:PYTHONUTF8 = '1'; $env:PYTHONPATH = 'src'; $env:DENTAL_TERM_ENGINE = 'rust'
.\.venv\Scripts\python.exe -m uvicorn dental_hub.mcp_server.app:app --host 127.0.0.1 --port 8090
# 高并发压测/推荐多进程形态（Windows 使用 local_workers.py；Linux 使用 uvicorn --workers 4）：
# .\.venv\Scripts\python.exe -m dental_hub.mcp_server.local_workers --port 8090 --workers 4

# 终端 2：诊所平台 BFF (:8091)
$env:PYTHONUTF8 = '1'; $env:PYTHONPATH = 'clinic_backend/src'; $env:DENTAL_TERM_ENGINE = 'rust'
.\.venv\Scripts\python.exe -m uvicorn clinic_bff.main:app --host 127.0.0.1 --port 8091

# 终端 3：数据中台前端 (:5173)
npm --prefix frontend ci
npm --prefix frontend run dev

# 终端 4：诊所服务平台前端 (:5174)
npm --prefix clinic_frontend ci
npm --prefix clinic_frontend run dev
```

启动完成后即可访问：
- 数据中台控制台：`http://127.0.0.1:5173`（健康探针 `http://127.0.0.1:8090/health`）
- 诊所服务平台：`http://127.0.0.1:5174/clinic/login`（健康探针 `http://127.0.0.1:8091/api/clinic/health`）

> 生产容器化部署（含 Caddy TLS 终止、独立 `clinic-feedback-worker` 与 `dental-scheduler`、冻结约束构建）请完整参阅 [deploy/README.md](deploy/README.md)。

---

## 质量校验与验收基线

所有写入测试均通过 [`scripts/run_isolated_tests.py`](scripts/run_isolated_tests.py) 在独立临时数据库与独立 Redis 实例中运行，绝不污染业务库：

```powershell
$py = '.\.venv\Scripts\python.exe'
$env:PYTHONUTF8 = '1'; $env:PYTHONPATH = 'src;clinic_backend/src;.'; $env:DENTAL_TERM_ENGINE = 'rust'

# 1. 静态检查与 MCP 契约三端一致性
.\.venv\Scripts\ruff.exe check --select E9,F63,F7,F82 src clinic_backend/src scripts
& $py scripts/sync_mcp_contract.py --check

# 2. Rust 原生内核 + 24,000 条规则与语义断言门禁
cargo test --locked --workspace --manifest-path native/dental_core/Cargo.toml
& $py scripts/verify_dental_rules.py

# 3. 隔离库全量离线回归 + 原版 MCP SDK 18/18 互通
& $py scripts/run_isolated_tests.py -rs
npm --prefix tools/mcp-interop ci --ignore-scripts
& $py scripts/run_isolated_tests.py --no-seed tools/mcp-interop/test_sdk.py -rs

# 4. 双端前端构建与单元测试
npm --prefix frontend run build; npm --prefix frontend test
npm --prefix clinic_frontend run build; npm --prefix clinic_frontend test
```

### 已归档实测结果与持续优化状态

| 验收维度 | 归档基线实测结果 | 详细报告 |
| :--- | :--- | :--- |
| **Rust 确定性内核** | Cargo Workspace **16/16** 通过；锁定 30/30 + 扩展 30/30 + 只读 6/6 + 已确认 4/4 + 24,000 模板 0 误标；组合规则 P50 `48.2–49.5 μs` / P95 `88.8–103.2 μs` | [rust-mcp-remediation-results.md](docs/verification/rust-mcp-remediation-results.md) |
| **MCP `2026-07-28` 正式互通** | 原版 `@modelcontextprotocol/client@2.6.0` HTTP 9/9 + stdio 9/9 共 **18/18** 通过，损坏响应负向解析拦截全通过 | [remediation-2026-12-21](docs/verification/remediation-2026-12-21/03_final_mcp_sdk_18of18.json) |
| **端到端与双端浏览器 E2E** | 离线旅程 A–D、破坏性 6/6、真实外部模型（`gpt-4.1-mini` / `gpt-4.1`）9/9 live 与 A→B→C 全通；双端四档宽度（`1440/1280/1024/390`）axe-core + Playwright E2E **15/15** 全过 | [2026-12-23-rust-mcp/README.md](docs/verification/2026-12-23-rust-mcp/README.md) |
| **MCP 高并发成本与四进程稳定性** | 四进程（`local_workers.py --workers 4`）+ `HubPool` 持久连接池（患者端与员工端 `doctor_bridge.py` 全接入）通过 **30,000 次** M8 交替压测（`assess_mcp_cost.py --budget-ms 10.0` 返回 **`overall_passed: true`**）：1/8/32 并发额外 P95 中位数 **`1.318 / 3.765 / 6.435 ms`**，**全部 15/15 轮 `< 10.0 ms`**，峰值 **`806.2 RPS`**，连续 **66,000 次**四进程实测 **`0` 超时、`0` 错误**（单进程与裸 `httpx` 以及重全文检索工具 `search_grounded_medical_sop` 的 32 并发边界亦已如实记录） | [2026-12-25-concurrency-retrieval/README.md](docs/verification/2026-12-25-concurrency-retrieval/README.md) |
| **混合知识检索与多证据召回** | 引入文档级边际衰减多样性重排与口语/临床词表增强：真向量混合（0 降级）文档/片段 Hit@5 **`93/93 (100.0%)`**、多证据 Recall@5 **`87.95%`**（较基线 `+28.01 pct`）、MRR **`0.9489`**、高危 **`32/32`**、无答案拒答 **`6/6`**、12 题同义留出 **`9/9 (100.0%)`**；纯离线无向量模式亦达 **`93/93 (100.0%)`**、Recall@5 **`87.05%`**、留出 **`9/9 (100.0%)`** | [2026-12-25-concurrency-retrieval/README.md](docs/verification/2026-12-25-concurrency-retrieval/README.md) |

---

## 安全与隐私声明

- 本仓库仅包含**合成虚拟患者生成脚本**与公开权威口腔临床指南/本体词典，**不包含任何真实患者医疗数据、真实机构密钥或 `.env` 私密配置**。
- `.gitignore` 已强制排除 `.env`、`deploy/.env.prod`、`volumes/`、`*.db`、`*.sqlite*`、`*.pem`、`*.key`、`mock_sources/generated/` 等本地运行与隐私资产。
- 生产环境强制要求 `ENFORCE_HTTPS=true`、`GATEWAY_AUTH_REQUIRED=true`、`IS_SYNTHETIC_MODE=false` 及关闭所有演示免密入口。

---

## 文档导航

- [全链路双端 UI 界面截图集（ui/README.md）](ui/README.md)
- [系统架构与核心引擎说明（docs/ARCHITECTURE.md）](docs/ARCHITECTURE.md)
- [业务术语表（GLOSSARY.md）](GLOSSARY.md)
- [容器化与生产部署手册（deploy/README.md）](deploy/README.md)
- [Rust 与 MCP 融合整改总验收报告（2026-12-22）](docs/verification/rust-mcp-remediation-results.md)
- [MCP 高并发性能、四进程稳定性与多证据召回终验报告（2026-12-25）](docs/verification/2026-12-25-concurrency-retrieval/README.md)
- [Rust 与 MCP 七项复验及剩余风险记录（2026-12-23）](docs/verification/2026-12-23-rust-mcp/README.md)
- [Rust 与 MCP 技术链路及验收方案](docs/verification/Rust与MCP技术链路及验收方案.md)
