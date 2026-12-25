# 诊所平台容器部署

## 本地入口

诊所开发前端使用 `http://127.0.0.1:5174`，BFF 默认使用 `8091`，中台网关使用 `8090`。如需在本机切换 BFF，可在 `clinic_frontend/.env.development.local` 设置 `CLINIC_DEV_BFF_URL`。`/api/clinic`、`/api/doctor`、`/api/desk`、`/api/pilot` 和 `/api/imaging` 会统一代理到该地址。BFF 的 `CLINIC_ORIGIN` 应为用户访问的前端地址。

诊所统一登录页为 `/clinic/login`。患者在患者标签页登录，员工在员工标签页使用中台工号，医生通过验证后进入接诊台。前台 Agent 自动转接、排序并在患者会话写入回执。`/desk` 用于测试观察和档案核验兜底，转接流程独立运行。

本机开发时可从仓库根目录运行下列命令。Vite 默认直连 `8091`，开发 BFF 会随源码修改重载。若此前设置过 `CLINIC_DEV_BFF_URL`，恢复默认端口时应移除本地覆盖并重启 Vite。

```powershell
$env:PYTHONPATH='clinic_backend/src'
$env:CLINIC_ORIGIN='http://127.0.0.1:5174'
.venv/Scripts/python -m uvicorn clinic_bff.main:app --host 127.0.0.1 --port 8091 --reload --reload-dir clinic_backend/src
```

已有本地诊所库升级前，先从仓库根目录运行 `.venv/Scripts/python scripts/apply_schema_migrations.py`。诊所 BFF 和中台需要连接同一 PostgreSQL 数据库。用另一个终端启动回流工作进程，默认处理中台配置的机构和门店。

```powershell
$env:PYTHONPATH='src'
.venv/Scripts/python -m dental_hub.pipelines.clinic_feedback_worker
```

回流工作进程由生产 Compose 的 `clinic-feedback-worker` 服务管理。`clinic_feedback_jobs` 存放消息引用、任务状态和重投时间。`PENDING` 等待临床写入，`CACHE_PENDING` 表示临床和画像已提交且待清除旧缓存，`SYNCED` 表示完成。异常退出时数据库释放任务锁，继续运行的实例或重启后的实例会接手。反复失败的任务会按退避间隔重试，在审计中可以按任务编号关联故障记录。

本机合成环境可用 `CLINIC_PATIENT_DEMO_LOGIN=true` 开启患者直接体验。执行 `python scripts/prepare_clinic_demo_patient.py` 可准备已关联的合成患者记录，无档案入口会新建未关联的体验账号。关闭这个配置并重启诊所 BFF 可回到诊所配置的登录方式。

本机合成环境可用 `STAFF_DEMO_DOCTOR_PASSWORD_LOGIN=true` 让演示工号 `DOC-0016` 通过密码进入接诊工作区。生产编排强制关闭这一选项。

本机合成环境可在中台设置 `STAFF_DEMO_IMAGING_PASSWORD_LOGIN=true`，让 `IMG-0001` 从诊所统一登录页选择「员工」，用工号和密码直达影像工作台。此功能要求账号、门店和请求均符合本机合成环境条件，生产编排强制关闭。

## 容器启动

1. 在部署主机配置诊所和中台各自的 DNS 域名，按入口要求开放 80、443。外网入口将 `EDGE_BIND` 配置为预定监听地址。
2. 复制 `.env.prod.example` 到 `.env.prod`，为数据库、Redis、JWT、Vault 和诊所手机号摘要分别配置强随机密钥。保留此前已投产的 Vault 密钥用于解密存量数据。为模型配置受控服务账号和模型名称。
3. 在 `HIS_SOURCE_DIR` 指向的目录放置可选的本地只读 `schedule.db`。开启单店只读排班对账时，为 BFF 配置 `CLINIC_PILOT_HIS_DB_PATH=/his/schedule.db`，门店、机构和快照更新时间须与本地配置一致。两个服务会以只读方式挂载该目录。系统不依赖任何外部第三方 HIS 或 PACS 厂商接口，全部预约与影像工作流均在本地自闭环运行。
4. 在仓库根目录执行以下命令。初始化容器通过 `scripts/apply_schema_migrations.py` 应用全部已登记 SQL 迁移（含 `01`–`19`），设置独立数据库角色，签发最小权限客服应用凭证并生成内部 TLS 证书。
   - **PostgreSQL 19 卷挂载注意**：`pgvector/pgvector:0.8.7-pg19` 默认 `PGDATA=/var/lib/postgresql/19/docker`（挂载根为 `/var/lib/postgresql`），严禁将旧 PostgreSQL 16 数据目录直接挂入 PG 19 容器启动；跨大版本升级须使用 `pg_dumpall --roles-only` + `pg_dump -Fc` 逻辑导出并在独立新卷恢复后复测。
   - **Redis 8.12.2 卷注意**：使用独立新卷与 `--appendonly yes`，旧锁不跨版本复制，切换前确认幂等记录位于 PostgreSQL。
   - **冻结构建与同源原生内核**：`deploy/Dockerfile.hub` 与 `deploy/Dockerfile.clinic-bff` 均使用 `rust:1.100.1-slim-bookworm` 编译同源 `dental_core`（`edition = 2024`），并按 `deploy/constraints.hub.txt`、`deploy/constraints.clinic-bff.txt` 冻结安装依赖；构建期自动执行 6 项真实样本（数字噪声、否定、计划、脱敏）fail-fast 校验。
   - **严格单协议控制面**：中台网关主入口 `POST /mcp` 与 `mcp_stdio` 仅接受 `MCP 2026-07-28`，已移除 `2025-03-26`、`initialize` 握手、数组批处理与 `-32029`。

```powershell
docker compose --env-file deploy/.env.prod -f deploy/docker-compose.prod.yml up -d --build --wait
docker compose --env-file deploy/.env.prod -f deploy/docker-compose.prod.yml ps -a
```

Windows 本地 Docker Desktop 若因项目路径含中文而报告 BuildKit gRPC ASCII 头错误，可映射或复制代码到英文构建目录后运行。复制范围使用根目录的 `.dockerignore` 对照检查，环境文件与数据卷单独保管。

## 单店数据与影像试点

- 隔离库可用 `python scripts/prepare_clinic_pilot_snapshot.py --help` 查看合成快照参数。实际快照还需包含 `pilot_snapshot`、`pilot_appointment_links`、`pilot_patient_links` 与 `pilot_arrivals`。导出程序应在临时位置完成整份快照写入并关闭文件后，再发布到只读挂载目录。`CLINIC_PILOT_MAX_FRESH_MINUTES` 默认 120 分钟。
- 医生和客服访问 `/operations` 核对当前门店的数据状态、漏斗及使用率。院内预约号、患者映射、替补预约及到诊回执缺失时，先处理相应对账异常。患者预约记录保留院内状态与快照同步提示。
- 为实际影像人员通过员工管理开通 `IMAGING` 岗位并分配试点门店。影像人员在 `/imaging` 处理已归属就诊的图片，接诊医生可编辑发布文字或驳回，并记录原因。审核通过后才可发布。影像表随 PostgreSQL 加密备份和恢复验收，门户接收 PNG/JPEG，真实影像技术描述默认在本地生成。
- 影像质量待核对时，由影像人员在对应记录下补传设备导出的原片。接诊医生打开原片确认后，可通过复核、驳回或记录重拍决定。重拍决定在影像工作台内部跟进。

## 生产验收

- 访问 `https://诊所域名/api/clinic/health`，确认诊所数据库、Redis 和中台连通三项均为 `true`。
- 访问 `https://中台域名/api/health`，确认强制鉴权、安全 Cookie、HTTPS 均启用，合成模式与演示登录均关闭。
- 从诊所域名发起一次患者登录和一次员工登录，检查响应证书、HSTS、`Secure` Cookie、医生工号登录及客服岗位授权。使用 `curl --cacert` 时应提供环境对应的 CA 链。
- 中台固定 `APP_ENV=production`、`GATEWAY_AUTH_REQUIRED=true`、`STAFF_MFA_ENFORCED=false`、`STAFF_DEMO_DOCTOR_PASSWORD_LOGIN=false`、`DEMO_LOGIN_HELPERS_ENABLED=false` 与 `IS_SYNTHETIC_MODE=false`。诊所固定 `APP_ENV=production`、`ENFORCE_HTTPS=true`、`CLINIC_COOKIE_SECURE=true`、`CLINIC_PATIENT_DEMO_LOGIN=false` 与 `CLINIC_SMS_TEST_MODE=false`，配置至少 32 字符的随机 `CLINIC_PHONE_SECRET`。
- Caddy 通过专用 `clinic-edge` 内网转发诊所请求。BFF 仅从配置的 Caddy 地址和本机健康检查接受单个 `X-Forwarded-Proto: https`，生产 BFF 端口仅在容器网络可用。若默认子网冲突，设置 `CLINIC_EDGE_SUBNET` 和位于该子网的 `CLINIC_EDGE_PROXY_IP`。
- 阿里云短信使用本机构获批的签名、模板与访问凭证。微信与支付宝分别配置 Casdoor 患者组织中的独立应用，启用前按渠道实测一次授权、解绑和回调。回调地址为 `https://诊所域名/api/clinic/auth/callback`。本地隔离验证码仅用于开发验收。
- 可选 `identity` profile 使用机构准备的 Casdoor 配置，生产发行时固定机构验收的镜像版本并按现有身份服务运维流程管理。

## 备份与回滚

上线前保存 PostgreSQL 逻辑备份、Redis AOF、加密 Vault、应用凭证注册表、内部证书与 Caddy 数据卷的对应快照，并记录镜像摘要和部署配置版本。对涉及诊疗数据与会话的卷使用受控、加密的备份存储。保留备份的密钥版本和恢复记录。

回滚到已审核的镜像与配置版本。可加迁移通常允许保留已建立的 06 表。需要恢复数据时，在独立容器项目和新卷恢复备份，先通过健康检查、数据完整性和角色登录验证，再切换入口。
