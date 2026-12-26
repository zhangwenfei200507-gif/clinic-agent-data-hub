# 容器部署与本地运行手册

## 本地入口

- 诊所服务平台前端：`http://127.0.0.1:5174`（BFF 端口 `8091`，统一代理 `/api/clinic`、`/api/doctor`、`/api/desk`、`/api/imaging`）
- 数据中台控制台前端：`http://127.0.0.1:5173`（MCP 网关端口 `8090`）
- 诊所统一登录页为 `/clinic/login`：患者可从数据中台已有档案直选或走新客建档，执业医师在 `/staff/login` 登录后进入接诊工作台，机构管理员进入 `/settlement` 收费与库存页。系统纯本地自闭环运行，不依赖第三方 HIS/PACS、外部 OIDC 或短信网关。

```powershell
# 应用幂等数据库迁移（PostgreSQL 19，sql/01–19）
$env:PYTHONPATH = 'src;clinic_backend/src;.'
.\.venv\Scripts\python.exe scripts/apply_schema_migrations.py

# 启动诊所 BFF (:8091)
$env:PYTHONPATH = 'clinic_backend/src'
$env:CLINIC_ORIGIN = 'http://127.0.0.1:5174'
.\.venv\Scripts\python.exe -m uvicorn clinic_bff.main:app --host 127.0.0.1 --port 8091

# 启动自动清洗回流 Worker
$env:PYTHONPATH = 'src'
.\.venv\Scripts\python.exe -m dental_hub.pipelines.clinic_feedback_worker
```

回流任务状态存于 `clinic_feedback_jobs`（`PENDING` → `CACHE_PENDING` → `SYNCED`），支持异常恢复、退避重试与幂等去重。

## 生产容器启动

1. 复制 `deploy/.env.prod.example` 为 `deploy/.env.prod`，为 PostgreSQL 19、Redis 8、JWT、Vault 与诊所手机号摘要配置强随机密钥（保留存量 Vault 密钥用于解密历史密文）。
2. 初始化容器通过 `scripts/apply_schema_migrations.py` 自动执行全量迁移并签发最小权限应用凭证与内部 TLS 证书：
   - **PostgreSQL 19**：`pgvector/pgvector:0.8.7-pg19` 挂载根为 `/var/lib/postgresql`，不可直接挂载旧 PG 16 目录；
   - **冻结构建与同源 Rust 内核**：`Dockerfile.hub` 与 `Dockerfile.clinic-bff` 均使用 `rust:1.100.1-slim-bookworm` 编译 `dental_core`，构建期执行确定性语义与脱敏样本自检；
   - **严格单一 MCP 协议**：`POST /mcp` 与 `mcp_stdio` 仅接受 `MCP 2026-07-28`。

```powershell
docker compose --env-file deploy/.env.prod -f deploy/docker-compose.prod.yml up -d --build --wait
docker compose --env-file deploy/.env.prod -f deploy/docker-compose.prod.yml ps -a
```

## 生产验收与备份

- 健康检查：确认 `https://诊所域名/api/clinic/health`（`database`/`redis`/`hub_reachable`/`native_core.ok`）与 `https://中台域名/api/health` 均返回 `200`。
- 安全基线：中台强制 `APP_ENV=production`、`GATEWAY_AUTH_REQUIRED=true`、`IS_SYNTHETIC_MODE=false`、`DEMO_LOGIN_HELPERS_ENABLED=false`；诊所强制 `ENFORCE_HTTPS=true`、`CLINIC_COOKIE_SECURE=true`、`CLINIC_PATIENT_DEMO_LOGIN=false` 及 ≥32 字符随机 `CLINIC_PHONE_SECRET`。
- 备份回滚：上线前留存 PostgreSQL 逻辑备份、Redis AOF、加密 Vault、应用凭证与 Caddy 证书快照，并在独立新卷验证恢复后再切换流量。
