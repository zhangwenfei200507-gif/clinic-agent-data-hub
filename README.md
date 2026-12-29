# Clinic Agent Data Hub — 口腔医疗 Agent 数据中台 & 智慧诊所双端平台

> 基于 **Rust 确定性临床内核（`dental_core`）**、**严格单一协议 MCP `2026-07-28` 控制面** 与 **交互式 3D 32 颗口腔牙位数字孪生** 的本地可信口腔医疗数据中台与诊所一体化工程。

[![Live Hub](https://img.shields.io/badge/Live%20Demo-%E6%95%B0%E6%8D%AE%E4%B8%AD%E5%8F%B0-16a34a)](https://zwf-hub.duckdns.org)
[![Live Clinic](https://img.shields.io/badge/Live%20Demo-%E6%99%BA%E6%85%A7%E8%AF%8A%E6%89%80-0284c7)](https://zwf-clinic.duckdns.org)
[![Rust Core](https://img.shields.io/badge/Rust%20Core-dental__core%20v0.2.0-orange?logo=rust)](#1-rust-确定性临床内核nativedental_core)
[![MCP Protocol](https://img.shields.io/badge/MCP-2026--07--28%20Strict-0d9488)](#2-mcp-2026-07-28-统一控制面)
[![Python](https://img.shields.io/badge/Python-3.11+-3776ab?logo=python&logoColor=white)](#本地快速启动)
[![React 19 + Three.js](https://img.shields.io/badge/Frontend-React%2019%20%2B%20Three.js-61dafb?logo=react)](#双端界面预览医疗亮白主题)
[![PostgreSQL 19 + pgvector](https://img.shields.io/badge/Database-PG%2019%20%2B%20pgvector-336791?logo=postgresql&logoColor=white)](#架构总览)
[![Redis 8](https://img.shields.io/badge/Cache-Redis%208-dc382d?logo=redis&logoColor=white)](#架构总览)

## 在线访问（Live Demo）

| 端侧入口 | 在线网址 | 说明 |
| :--- | :--- | :--- |
| **数据中台控制台（Data Hub）** | https://zwf-hub.duckdns.org | 多智能体神经拓扑、MCP 链路透视、权威知识库与词典、自动清洗解剖台、3D 32 颗牙位档案 |
| **智慧口腔诊所平台（Clinic）** | https://zwf-clinic.duckdns.org | 患者 AI 咨询 / 健康档案 / 3D 牙位视图 + 主治医师接诊工作台与病历核验签发 |

> 在线演示环境每日 **08:00–18:00（UTC+8）** 自动开机运行（HTTPS 证书与动态域名开机自动同步）。

---

## 核心理念：确定性临床护栏 × 智能体可观测协同

医疗场景不能把牙位判定、禁忌拦阻、隐私脱敏与病历冲突交给大模型“碰运气”。本工程将**确定性临床规则**下沉至零 Python GIL 阻塞的五 Crate Rust 原生内核，将**跨服务临床读写、知识检索、脱敏身份还原与 AI 对话**全部收口至标准 **MCP `2026-07-28`** 协议总线，实现：

- **0 明文 PII 入主库**：患者真实姓名、手机号、身份证号仅加密留存于边缘本地 Vault；PostgreSQL 强制开启非 `BYPASSRLS` 多租户行级安全策略（RLS）。
- **Rust 确定性语义断言（`assertion_schema_version = 1`）**：逐句区分主语（本人 vs 家属）、极性（肯定 vs 否定）、时态（现症/已完成 vs 诊疗计划）与意图（临床发现 vs 价格咨询），彻底杜绝把“36 号牙尚未拔除”“计划 48 拔除”“报价 38 元”“我妈妈左下 6 缺牙”误写入患者 3D 牙位现状。
- **全自动 Agent 清洗与双时态冲突隔离**：无人工审核队列；患者自述（低权威）、影像 AI 草案与主治医师已核验病历按权威等级严格仲裁，不可逆冲突自动隔离并保留 UTF-16 原文证据锚点。
- **双端一体化闭环与全量中英双语切换**：数据中台控制台（医疗亮白 / 暗夜中控双主题、多智能体神经拓扑、MCP 链路透视、全中文/原版英文医学知识库与 1,224 条黄金词典、3D 牙位数字孪生）与智慧口腔诊所平台（患者 AI 客服/档案/3D 牙位 + 主治医师工作台/AI 影像）支持一键无刷新全量中英切换（中文全中、英文全英，零混杂）。

---

## 架构总览

```mermaid
flowchart TB
    subgraph FE["双端 Web 应用"]
        HUB_UI["数据中台控制台 :5173<br/>主控拓扑 · 患者3D档案 · 知识与词典 · 自动清洗 · 权限与诊断"]
        CLINIC_UI["诊所服务平台 :5174<br/>患者AI客服/3D档案/账单 · 主治医师工作台/AI影像"]
    end

    subgraph SVC["业务服务与统一控制面"]
        BFF["诊所 BFF :8091 (FastAPI)<br/>会话隔离 · 门诊/影像/账单 · 持久化连接池 HubPool"]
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

## 双端界面预览（医疗亮白主题 · 支持全中 / 全英一键切换）

> 本仓库提供**全中文（24 张）**与**全英文（24 张，0 汉字残留）**两套独立高清截图集（共 **48 张**）：
> - **[`ui/zh/` 全中文 24 张完整截图集](ui/zh/README.md)** · **[`ui/en/` Full English 24-Screen Gallery](ui/en/README.md)**

### 数据中台控制台（`http://127.0.0.1:5173`）

| 主控工作台与多智能体协同拓扑（中文） | Clinic Agent Data Hub Workbench (English) |
| :---: | :---: |
| ![数据中台主控工作台](ui/zh/02_hub_workbench_overview.png) | ![Clinic Agent Data Hub Workbench EN](ui/en/02_hub_workbench_overview.png) |

| Agent 对话回复与 MCP 底层调用链路透视 | 患者档案 · 3D 32 颗牙位数字孪生（真实缺牙空槽） |
| :---: | :---: |
| ![MCP 链路透视抽屉](ui/zh/04_hub_mcp_trace_drawer.png) | ![3D 32 颗牙位数字孪生](ui/zh/08_hub_patient_3d_dental_twin.png) |

| 中文口腔知识库（含智齿专题与 SHA-256 溯源） | Clinical Knowledge Base & Golden Dictionary (English) |
| :---: | :---: |
| ![权威医学知识库](ui/zh/12_hub_knowledge_search.png) | ![Authoritative Clinical KB EN](ui/en/12_hub_knowledge_search.png) |

| 自动清洗三栏解剖台（Rust 确定性内核 + 双时态仲裁） | 测试与诊断 · MCP `2026-07-28` 接入检测面板 |
| :---: | :---: |
| ![自动清洗三栏解剖台](ui/zh/15_hub_cleaning_workbench.png) | ![MCP 接入配置面板](ui/zh/18_hub_diagnostics_mcp_config.png) |

### 智慧口腔诊所平台（`http://127.0.0.1:5174`）

| 患者端首页与 AI 口腔客服主视觉（中文） | Patient Home & AI Dental Concierge (English) |
| :---: | :---: |
| ![患者端首页](ui/zh/20_clinic_patient_home.png) | ![Patient Home EN](ui/en/20_clinic_patient_home.png) |

| 患者已签发 3D 32 颗牙位档案（中文） | Dentist-Released 3D 32-Tooth Chart (English) |
| :---: | :---: |
| ![患者健康档案与 3D 牙位](ui/zh/21_clinic_patient_records.png) | ![Patient 3D Chart EN](ui/en/21_clinic_patient_records.png) |

| 主治医师接诊工作台（患者队列与 AI 转接） | 主治医师 3D 32 颗牙位与全景 X 光片对照核验 |
| :---: | :---: |
| ![主治医师接诊工作台](ui/zh/23_clinic_doctor_workspace.png) | ![主治医师 3D 牙位对照](ui/zh/24_clinic_doctor_3d_twin.png) |

---

## 核心技术特性

### 1. Rust 确定性临床内核（`native/dental_core`）
- **5 Crate Workspace**：`dental-fdi`、`dental-privacy`、`dental-terms`、`dental-guard`（零 Python 依赖）+ `dental-core-py`（PyO3 `0.30.1` `abi3-py311` 薄封装）。
- **语义断言 Schema v1**：输出完整 `assertions[]`（`subject` / `polarity` / `temporality` / `intent` / `utf16_start` / `utf16_end`），前端清洗界面零正则按 UTF-16 偏移高亮。
- **权威医学本体与无锁热重载**：内置 6 大本体（FDI 牙位、牙面与体征、诊疗项目、ICD-10、高危过敏药、26 条临床禁忌规则）+ PostgreSQL 1,224+ 条动态专科词典，通过 `ArcSwap` + Redis Pub/Sub 跨进程原子热切换。
- **微秒级性能**：全套组合规则（脱敏 + 牙位断言 + 禁忌否定窗 + 报价引用护栏）实测中位数 **P50 `48.2–49.5 μs`、P95 `88.8–103.2 μs`**，64 线程并发零阻塞。

### 2. MCP `2026-07-28` 统一控制面
- **单一严格协议**：由唯一契约源 [`shared/mcp-contract.json`](shared/mcp-contract.json) 统一约束中台 Python、诊所 Python 与前端 TypeScript 常量，移除旧版协议与未鉴权端点。
- **三大原语全闭环**：18 个 RBAC 受控临床工具 + 5 组患者/知识/价目业务模板 Resources + 公开/内部隔离的版本化 Prompts，支持 Streamable HTTP 5 秒进度心跳防断流与异步独立落库。
- **高并发传输与进程架构**：网关内并发查价合并（`db.py` `PriceGroups`）+ 四进程架构（Windows `local_workers.py` / Linux `uvicorn --workers 4`）+ 诊所患者端与员工端全接入 `HubPool` 持久连接池（30,000 次 1/8/32 并发交替压测全 15/15 轮额外 P95 `< 10.0 ms`，峰值 `806.2 RPS`，零超时零错误）。

### 3. 3D 32 颗牙位数字孪生与混合知识检索
- **3D 牙位闭环**：基于 Three.js 与单源解剖模型（[`frontend/public/models/dental_arch_core.glb`](frontend/public/models/dental_arch_core.glb)）实现真实缺牙空槽、补牙/根管/牙冠/种植/阻生/龋坏可视化，贯通主治医师开单 → AI 影像出片 → 中台清洗建 3D → 医师核验签发 → 患者只读查看。
- **多证据混合检索**：Rust `dental-terms` + PostgreSQL `content_tsv` GIN + `pgvector(1024)` + 文档级边际衰减多样性重排，真向量与离线双模式在 93 题有效标注集上均达 **Hit@5 `93/93 (100.0%)`**、**12 题同义留出 `9/9 (100.0%)`**、高危 `32/32`、无答案严格拒答 `6/6`（真向量多证据 Recall@5 **`87.95%`**，MRR **`0.9489`**）。

---

## 精简仓库目录结构

```text
.
├── src/dental_hub/            # 数据中台后端 (FastAPI + MCP 2026-07-28 网关 + 检索与自动清洗)
├── clinic_backend/            # 诊所平台 BFF (患者咨询/档案/账单 + 主治医师接诊/AI 影像)
├── frontend/                  # 数据中台控制台前端 (React 19 + Vite 8 + Tailwind 4 + Three.js)
├── clinic_frontend/           # 智慧口腔诊所前端 (患者端 + 主治医师端，共享 3D 牙位组件)
├── native/dental_core/        # Rust 五 Crate 确定性临床内核 (Cargo Workspace + PyO3)
├── trusted_sources/           # 口腔词典、临床禁忌规则与中文知识源
├── sql/                       # PostgreSQL 19 建表与 RLS 多租户安全迁移脚本 (01–19)
├── shared/                    # 跨前后端 MCP 协议契约、双端共享 i18n 双语引擎与原版英文医学目录
├── deploy/                    # 生产多阶段 Dockerfile、Compose 与 Caddy TLS 配置
├── scripts/                   # 核心运行与部署脚本（迁移、初始化、一键启动与健康探针）
├── docs/                      # 系统架构与核心设计说明 (ARCHITECTURE.md)
└── ui/                        # 双语全链路浅色高清 UI 截图集（ui/zh/ 全中 24 张 + ui/en/ 全英 24 张）
```

---

## 本地快速启动

### 环境要求
- **Python** `3.11+`（基线 `3.11.9`） · **Rust / Cargo** `1.86+` · **Node.js** `20.19+` · **Docker Desktop**（PG 19 + Redis 8）

### 1. 启动基础设施与初始化

```powershell
# 1. 复制本地配置模板（真实 .env 已被 .gitignore 忽略）
Copy-Item .env.example .env

# 2. 启动 PostgreSQL 19 (5432) 与 Redis 8 (16379) 并执行迁移自检
.\scripts\bootstrap_local.ps1
```

### 2. 安装 Python 依赖与编译 Rust 内核

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e . -e .\clinic_backend maturin

# 编译安装 dental_core 原生扩展
.\.venv\Scripts\maturin.exe develop --release --manifest-path native/dental_core/crates/dental-core-py/Cargo.toml

# 应用幂等数据库迁移
$env:PYTHONPATH = 'src;clinic_backend/src;.'
.\.venv\Scripts\python.exe scripts/apply_schema_migrations.py
```

### 3. 启动双端后端与前端（4 个独立终端）

```powershell
# 终端 1：数据中台 MCP 网关 (:8090)
$env:PYTHONUTF8 = '1'; $env:PYTHONPATH = 'src'; $env:DENTAL_TERM_ENGINE = 'rust'
.\.venv\Scripts\python.exe -m uvicorn dental_hub.mcp_server.app:app --host 127.0.0.1 --port 8090
# 高并发多进程模式（Windows 使用 local_workers.py；Linux 使用 uvicorn --workers 4）：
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

访问地址：
- 数据中台控制台：`http://127.0.0.1:5173`（健康探针 `http://127.0.0.1:8090/health`）
- 诊所服务平台：`http://127.0.0.1:5174/clinic/login`（健康探针 `http://127.0.0.1:8091/api/clinic/health`）

> 生产容器化部署请查阅 [deploy/README.md](deploy/README.md)。

---

### 本机演示智齿咨询与接诊

已有知识库的本机环境可在配置好向量服务后运行以下命令。它只同步智齿专题的 4 份资料、19 个片段，重复执行会跳过未变更的内容。资料依据公开来源编写，尚未经本院临床审定。

```powershell
$env:PYTHONPATH = 'src'
.\.venv\Scripts\python.exe -c "from dental_hub.knowledge.ingest_trusted import sync_wisdom_teeth; print(sync_wisdom_teeth())"
```

仅在本机合成数据环境使用演示登录。设置 `CLINIC_PATIENT_DEMO_LOGIN=true`、`CLINIC_DEMO_AUTO_DOCTOR=true` 和 `SIM_DOCTOR_MODEL=gpt-5.4-mini`，保留独立的清洗模型配置，重启两个后端。关闭自动接诊时将 `CLINIC_DEMO_AUTO_DOCTOR` 改为 `false`。

在患者端选择已建档的演示患者，咨询智齿问题后点击转接。优先沿用当前就诊的主治医生，否则按咨询内容匹配本店医生。页面会显示接诊姓名及自动回复状态。明确请求生成全景示意图后，在对话中查看图片。示意图仅展示档案标记，不是真实检查结果，不能用于诊断。医生工作台发送人工回复后，该会话停止自动回复。自动回复不会作为医生核实的病历回流。

## 安全与隐私声明

- 本仓库仅包含公开权威口腔临床指南/本体词典与核心工程代码，**不包含任何真实患者医疗数据、真实机构密钥或 `.env` 私密配置**。
- `.gitignore` 已排除 `.env`、`deploy/.env.prod`、`volumes/`、`*.db`、`*.sqlite*`、`*.pem`、`*.key` 等本地运行与隐私资产。
- 生产部署强制开启 `ENFORCE_HTTPS=true`、`GATEWAY_AUTH_REQUIRED=true`、`IS_SYNTHETIC_MODE=false` 及关闭演示免密与诊断沙箱开关。

---

## 文档导航

- [全中文 24 张完整 UI 截图集（ui/zh/）](ui/zh/README.md) · [Full English 24-Screen Gallery（ui/en/）](ui/en/README.md)
- [系统架构、核心引擎与业务术语（docs/ARCHITECTURE.md）](docs/ARCHITECTURE.md)
- [容器化与生产部署手册（deploy/README.md）](deploy/README.md)
