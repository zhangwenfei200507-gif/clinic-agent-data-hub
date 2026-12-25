"""强类型配置中心（基于 Pydantic Settings，自动加载本地 .env）。"""

from functools import lru_cache
from pathlib import Path
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """本地数据中台全局配置。"""

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # 运行模式与默认测试租户
    app_env: str = Field(default="local_dev", description="运行环境标识")
    default_tenant_id: str = Field(default="LOCAL_TEST_TENANT", description="默认本地测试租户ID")
    default_branch_id: str = Field(default="BRANCH_DEMO_01", description="默认测试门店ID")
    is_synthetic_mode: bool = Field(default=True, description="虚拟患者测试水印开关")

    # PostgreSQL 16 连接配置
    postgres_host: str = Field(default="127.0.0.1")
    postgres_port: int = Field(default=5432)
    postgres_db: str = Field(default="dental_agent_hub")
    postgres_superuser: str = Field(default="postgres")
    postgres_superpassword: str = Field(default="dental_admin_local_2026")
    postgres_app_user: str = Field(default="agent_app_role")
    postgres_app_password: str = Field(default="dental_app_local_2026")

    # Redis 7 连接配置
    redis_host: str = Field(default="127.0.0.1")
    redis_port: int = Field(default=16379)
    redis_password: str = Field(default="dental_redis_local_2026")
    redis_db: int = Field(default=0)

    # 本地隐私 Vault 与对象归档目录
    local_vault_db_path: Path = Field(default=PROJECT_ROOT / "volumes/vault/local_vault.db")
    local_vault_salt: str = Field(default="local_dev_hmac_salt_replace_in_prod_2026")
    local_vault_aes_key: str = Field(
        default="0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
    )
    local_object_store_dir: Path = Field(default=PROJECT_ROOT / "volumes/object_store")

    # 本地推理服务（默认适配 8GB 显存）
    ollama_base_url: str = Field(default="http://127.0.0.1:11434")
    llm_extract_model: str = Field(default="qwen2.5:7b-instruct-q4_K_M")
    llm_agent_model: str = Field(default="qwen2.5:7b-instruct-q4_K_M")
    embedding_model_name: str = Field(default="BAAI/bge-m3")
    embedding_dim: int = Field(default=1024)
    rerank_model_name: str = Field(default="BAAI/bge-reranker-v2-m3")
    rerank_score_threshold: float = Field(default=0.65, ge=0.0, le=1.0)

    # FastMCP 网关与可信准入阈值
    mcp_host: str = Field(default="127.0.0.1")
    mcp_port: int = Field(default=8090)
    public_mcp_base_url: str = Field(default="", description="可选：对外公开的标准 MCP 端点地址（如生产 Caddy /api/mcp），留空按本机地址拼装")
    min_clinical_confidence: float = Field(default=0.70, ge=0.0, le=1.0)
    l1_cache_ttl_seconds: int = Field(default=86400, ge=60)

    # Step 9 Agent 平台化治理网关（多应用 API Key / HS256 JWT 鉴权与 Redis 配额限流）
    gateway_auth_required: bool = Field(default=False, description="生产模式置 True 强制全入口携带凭证；False 时若携带凭证仍严格核验")
    gateway_jwt_secret: str = Field(default="local_dev_jwt_secret_replace_in_prod_2026")
    gateway_rate_limit_enabled: bool = Field(default=True, description="是否开启 Redis 7 应用级配额限流")
    gateway_default_rpm: int = Field(default=120, ge=1, le=10000, description="默认单应用每分钟请求配额")

    # Step 11 生产时钟、自治增量巡检调度与 Agent 会话管理
    business_date_override: str = Field(default="", description="可选固定业务基准日 YYYY-MM-DD；为空时自动取系统真实今日")
    incremental_scheduler_enabled: bool = Field(default=False, description="是否随 FastAPI 启动后台周期增量水位线巡检")
    incremental_scheduler_interval_seconds: int = Field(default=300, ge=15, le=86400, description="后台增量巡检周期（秒）")
    agent_session_ttl_seconds: int = Field(default=3600, ge=300, le=86400, description="Redis 多轮 Agent 会话过期时长（秒）")

    # 独立「测试与诊断」沙箱能力开关（默认关闭；生产环境绝不启用）
    diagnostics_enabled: bool = Field(default=False, description="诊断能力总开关，默认关闭；仅隔离合成沙箱按需开启")
    diagnostics_environment: str = Field(default="synthetic_sandbox", description="诊断运行环境标识")
    diagnostics_synthetic_tenant_id: str = Field(default="LOCAL_TEST_TENANT", description="允许执行诊断的专用合成租户ID")
    diagnostics_allow_scenario_mutations: bool = Field(
        default=False,
        description="是否允许运行带临时库存/回流变更并自动还原的隔离诊断场景",
    )
    diagnostics_mcp_probe_url: str = Field(
        default="",
        description="可选：MCP 接入检测预配置探测地址；留空时使用本服务内建预配置地址",
    )

    # 数据中台员工工号登录、HttpOnly Cookie 会话、服务端强制 MFA 与生产安全基线配置
    staff_cookie_name: str = Field(default="dental_hub_staff_session")
    staff_csrf_cookie_name: str = Field(default="dental_hub_staff_csrf")
    staff_cookie_secure: bool = Field(default=False, description="生产 HTTPS 环境必须置 True")
    enforce_https: bool = Field(default=False, description="生产 HTTPS 环境必须置 True；开启后拒绝明文 HTTP 请求并下发 HSTS")
    staff_public_origin: str = ""
    his_schedule_db_path: Path | None = None
    clinic_pilot_max_fresh_minutes: int = Field(120, ge=1, le=1440)
    staff_mfa_enforced: bool = Field(default=False, description="员工 TOTP 动态码已停用，保留兼容配置项并默认关闭")
    staff_demo_password_login: bool = False
    staff_demo_doctor_password_login: bool = False
    staff_demo_imaging_password_login: bool = False
    staff_mfa_step_up_seconds: int = Field(default=1800, ge=300, le=28800, description="MFA 二次验证有效窗口（默认 30 分钟）")
    staff_mfa_issuer: str = Field(default="DentalAgentHub", description="TOTP 验证器展示的机构签发名")
    staff_mfa_encryption_key: str = Field(default="", description="TOTP 密钥 AES-256-GCM 加密口令；生产环境必须显式配置强密钥")
    staff_session_idle_seconds: int = Field(default=1800, ge=300, le=86400, description="员工会话空闲超时（默认 30 分钟）")
    staff_session_absolute_seconds: int = Field(default=28800, ge=600, le=604800, description="员工会话绝对期限（默认 8 小时）")
    staff_activation_ttl_hours: int = Field(default=24, ge=1, le=168, description="一次性开通码有效期（默认 24 小时）")
    staff_seed_default_accounts: bool = Field(default=True, description="仅非生产合成环境幂等初始化 3 个基础测试工号；生产必须为 False")
    staff_oidc_enabled: bool = Field(default=False, description="开启后使用自托管 Casdoor OIDC 授权码 + PKCE S256 认证")
    casdoor_issuer_url: str = Field(default="", description="Casdoor 服务端地址，如 https://auth.clinic.local")
    casdoor_client_id: str = Field(default="", description="Casdoor hub-staff OIDC Client ID")
    casdoor_client_secret: str = Field(default="", description="Casdoor hub-staff OIDC Client Secret")
    casdoor_redirect_uri: str = Field(default="http://127.0.0.1:5173/api/auth/staff/callback")
    casdoor_organization: str = Field(default="dental-hub-staff")

    # Step 6 医生与前台客服 Agent 外部 OpenAI 兼容 API 配置（未配置 key 时自动支持离线确定性剧本模式）
    sim_llm_base_url: str = Field(default="https://api.openai.com/v1")
    sim_llm_api_key: str = Field(default="")
    sim_llm_model: str = Field(default="gpt-4o-mini")
    sim_doctor_model: str = Field(default="")
    sim_front_desk_model: str = Field(default="")
    sim_llm_timeout_seconds: float = Field(default=45.0, ge=5.0, le=180.0)

    # Step 8 中台内置自主清洗引擎级联路由（默认复用 API 配置，改 .env 即可无缝切本地 Ollama /v1）
    cleaner_llm_enabled: bool = Field(default=True, description="是否启用中台内置自主清洗智能体")
    cleaner_llm_base_url: str = Field(default="")
    cleaner_llm_api_key: str = Field(default="")
    cleaner_fast_model: str = Field(default="", description="常规门控与抽取模型（默认复用前台轻量模型）")
    cleaner_judge_model: str = Field(default="", description="疑难脏病历与双时态冲突仲裁模型（默认复用医生强模型）")

    # Step 8.5 真语义 1024 维向量配置（零改表适配 pgvector(1024)；留空自动复用 OpenAI API，切 Ollama 改 BASE_URL 即可）
    embedding_base_url: str = Field(default="")
    embedding_api_key: str = Field(default="")
    embedding_api_model: str = Field(default="")

    @property
    def resolved_vault_db_path(self) -> Path:
        """统一解析本地加密 Vault SQLite 绝对路径，避免各模块重复拼接 PROJECT_ROOT。"""
        p = Path(self.local_vault_db_path)
        return p if p.is_absolute() else (PROJECT_ROOT / p)

    @property
    def resolved_object_store_dir(self) -> Path:
        """统一解析本地对象归档根目录绝对路径。"""
        p = Path(self.local_object_store_dir)
        return p if p.is_absolute() else (PROJECT_ROOT / p)

    @property
    def resolved_doctor_model(self) -> str:
        return self.sim_doctor_model.strip() or self.sim_llm_model

    @property
    def resolved_front_desk_model(self) -> str:
        return self.sim_front_desk_model.strip() or self.sim_llm_model

    @property
    def resolved_cleaner_base_url(self) -> str:
        return (self.cleaner_llm_base_url.strip() or self.sim_llm_base_url).rstrip("/")

    @property
    def resolved_cleaner_api_key(self) -> str:
        return (self.cleaner_llm_api_key.strip() or self.sim_llm_api_key).strip()

    @property
    def resolved_cleaner_fast_model(self) -> str:
        return self.cleaner_fast_model.strip() or self.resolved_front_desk_model

    @property
    def resolved_cleaner_judge_model(self) -> str:
        return self.cleaner_judge_model.strip() or self.resolved_doctor_model

    @property
    def resolved_embedding_base_url(self) -> str:
        return (self.embedding_base_url.strip() or self.sim_llm_base_url).rstrip("/")

    @property
    def resolved_embedding_api_key(self) -> str:
        return (self.embedding_api_key.strip() or self.sim_llm_api_key).strip()

    @property
    def resolved_embedding_model(self) -> str:
        if self.embedding_api_model.strip():
            return self.embedding_api_model.strip()
        if "api.openai.com" in self.resolved_embedding_base_url.lower():
            return "text-embedding-3-large"
        return self.embedding_model_name

    @property
    def admin_dsn(self) -> str:
        """超级用户 DSN，仅用于初始化建表与运维迁移。"""
        return (
            f"postgresql://{self.postgres_superuser}:{self.postgres_superpassword}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @property
    def app_dsn(self) -> str:
        """受限应用角色 DSN，业务与 MCP 网关强制使用（受 RLS 约束）。"""
        return (
            f"postgresql://{self.postgres_app_user}:{self.postgres_app_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @property
    def is_production_env(self) -> bool:
        return self.app_env.strip().lower() in ("prod", "production")

    @property
    def demo_login_helpers_enabled(self) -> bool:
        """演示工号折叠入口与自动播种开关：仅在非生产、合成模式且显式开启播种时允许。"""
        return (not self.is_production_env) and self.is_synthetic_mode and self.staff_seed_default_accounts

    def get_production_security_violations(self) -> list[str]:
        """检查生产模式安全基线，返回所有阻断上线的违例项（非生产返回空列表）。"""
        if not self.is_production_env:
            return []
        violations: list[str] = []
        if not self.gateway_auth_required:
            violations.append("GATEWAY_AUTH_REQUIRED 必须为 true（禁止无凭证访问）")
        if self.staff_demo_password_login:
            violations.append("STAFF_DEMO_PASSWORD_LOGIN 仅允许用于本地合成演示")
        if self.staff_demo_doctor_password_login:
            violations.append("STAFF_DEMO_DOCTOR_PASSWORD_LOGIN 仅允许用于本地合成演示")
        if self.staff_demo_imaging_password_login:
            violations.append("STAFF_DEMO_IMAGING_PASSWORD_LOGIN 仅允许用于本地合成演示")
        if not self.enforce_https:
            violations.append("ENFORCE_HTTPS 必须为 true（禁止明文 HTTP 访问）")
        if not self.staff_cookie_secure:
            violations.append("STAFF_COOKIE_SECURE 必须为 true（会话 Cookie 必须标记 Secure）")
        if self.staff_seed_default_accounts:
            violations.append("STAFF_SEED_DEFAULT_ACCOUNTS 必须为 false（禁止播种和展示演示账号）")
        if self.is_synthetic_mode:
            violations.append("IS_SYNTHETIC_MODE 必须为 false（生产环境禁止合成演示模式）")
        if self.diagnostics_enabled:
            violations.append("DIAGNOSTICS_ENABLED 必须为 false（生产环境禁止测试诊断沙箱）")
        if "replace_in_prod" in self.gateway_jwt_secret or len(self.gateway_jwt_secret.strip()) < 32:
            violations.append("GATEWAY_JWT_SECRET 不能使用默认占位值且长度须 >= 32")
        if "replace_in_prod" in self.local_vault_salt or len(self.local_vault_salt.strip()) < 24:
            violations.append("LOCAL_VAULT_SALT 不能使用默认占位值且长度须 >= 24")
        if self.local_vault_aes_key == "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef":
            violations.append("LOCAL_VAULT_AES_KEY 不能使用默认测试密钥")
        return violations

    def validate_production_security_baseline(self) -> None:
        """生产环境 fail-closed 启动校验：任意安全基线不满足立即拒绝启动。"""
        violations = self.get_production_security_violations()
        if violations:
            raise RuntimeError("生产环境安全基线校验未通过，已拒绝启动：\n- " + "\n- ".join(violations))

    @property
    def redis_url(self) -> str:
        """Redis 连接字符串。"""
        return f"redis://:{self.redis_password}@{self.redis_host}:{self.redis_port}/{self.redis_db}"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """获取单例配置对象。"""
    return Settings()


"""统一业务时钟工具（消除生产硬编码日期，同时支持测试环境按需注入固定基准日）。"""


from datetime import date, timedelta


_WEEKDAY_ZH = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")


def business_today() -> date:
    """返回当前业务日期：配置了 BUSINESS_DATE_OVERRIDE 时使用覆盖值，否则取真实系统今日。"""
    override = get_settings().business_date_override.strip()
    if override:
        try:
            return date.fromisoformat(override)
        except ValueError:
            pass
    return date.today()


def business_today_iso() -> str:
    """返回 ISO 格式业务日期（YYYY-MM-DD）。"""
    return business_today().isoformat()


def describe_business_calendar() -> str:
    """生成供 Agent 系统提示词使用的动态今日/明日/后日基准说明。"""
    d0 = business_today()
    d1 = d0 + timedelta(days=1)
    d2 = d0 + timedelta(days=2)
    return (
        f"当前日期基准为 {d0.isoformat()}（{_WEEKDAY_ZH[d0.weekday()]}），"
        f"明天为 {d1.isoformat()}（{_WEEKDAY_ZH[d1.weekday()]}），"
        f"后天为 {d2.isoformat()}（{_WEEKDAY_ZH[d2.weekday()]}）。"
    )
