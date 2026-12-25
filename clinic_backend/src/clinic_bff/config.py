from functools import lru_cache
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

from psycopg.conninfo import conninfo_to_dict
from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def is_local_host(host: str | None) -> bool:
    if host == "localhost":
        return True
    try:
        return ip_address(host or "").is_loopback
    except ValueError:
        return False


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=Path(__file__).resolve().parents[3] / ".env",
                                      env_file_encoding="utf8", extra="ignore")
    app_env: str = "local_dev"
    clinic_db_dsn: SecretStr
    clinic_redis_url: SecretStr
    clinic_hub_api_key: SecretStr = SecretStr("")
    clinic_hub_key_file: Path | None = None
    clinic_hub_ca_file: str | None = None
    clinic_hub_url: str = "http://127.0.0.1:8090"
    clinic_tenant_id: str = "LOCAL_TEST_TENANT"
    clinic_branch_id: str = "BRANCH_DEMO_01"
    clinic_pilot_his_db_path: Path | None = None
    clinic_pilot_max_fresh_minutes: int = Field(120, ge=1, le=1440)
    clinic_name: str = "口腔诊所"
    clinic_origin: str = "http://127.0.0.1:5174"
    clinic_phone_secret: SecretStr
    clinic_cookie_secure: bool = False
    clinic_sms_test_mode: bool = False
    clinic_patient_demo_login: bool = False
    clinic_linked_demo_account_id: UUID | None = None
    enforce_https: bool = False
    clinic_trust_proxy_headers: bool = False
    clinic_trusted_proxy_ips: str = '127.0.0.1,::1'
    clinic_sms_provider: str = ""
    clinic_sms_access_key: SecretStr = SecretStr("")
    clinic_sms_secret: SecretStr = SecretStr("")
    clinic_sms_sign: str = ""
    clinic_sms_template: str = ""
    clinic_oidc_issuer: str = ""
    clinic_oidc_public_key: str = ""
    clinic_wechat_enabled: bool = False
    clinic_alipay_enabled: bool = False
    clinic_wechat_client_id: str = ""
    clinic_wechat_client_secret: SecretStr = SecretStr("")
    clinic_alipay_client_id: str = ""
    clinic_alipay_client_secret: SecretStr = SecretStr("")
    clinic_image_vision_enabled: bool = False
    clinic_image_vision_base_url: str = "https://api.openai.com/v1"
    clinic_image_vision_api_key: SecretStr = SecretStr("")
    clinic_image_vision_model: str = ""

    @model_validator(mode="after")
    def production(self):
        if self.clinic_trust_proxy_headers:
            for source in self.clinic_trusted_proxy_ips.split(','):
                ip_address(source.strip())
        if self.clinic_hub_key_file:
            self.clinic_hub_api_key=SecretStr(self.clinic_hub_key_file.read_text(encoding="utf8").strip())
        if not self.clinic_hub_api_key.get_secret_value():
            raise ValueError("必须配置中台签发的应用凭证")
        if self.clinic_patient_demo_login:
            origin_host = urlsplit(self.clinic_origin).hostname
            hub_host = urlsplit(self.clinic_hub_url).hostname
            redis_host = urlsplit(self.clinic_redis_url.get_secret_value()).hostname
            database_host = conninfo_to_dict(self.clinic_db_dsn.get_secret_value()).get("host")
            if self.app_env.strip().lower() != "local_dev" or not all(
                is_local_host(host) for host in (origin_host, hub_host, redis_host, database_host)
            ):
                raise ValueError("免验证码体验仅允许使用本机开发服务与本机数据源")
        if self.app_env.strip().lower() in {"production","prod"}:
            if (self.clinic_sms_test_mode or not self.enforce_https or not self.clinic_cookie_secure
                    or not self.clinic_origin.startswith("https://") or not self.clinic_hub_url.startswith("https://")
                    or len(self.clinic_phone_secret.get_secret_value())<32):
                raise ValueError("生产环境须启用双端 HTTPS、安全 Cookie、强密钥并关闭测试短信")
        return self


@lru_cache
def settings() -> Settings:
    return Settings()


from contextlib import contextmanager

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from redis import Redis


@lru_cache
def pool():
    return ConnectionPool(settings().clinic_db_dsn.get_secret_value(), min_size=1, max_size=8, open=True,
                          kwargs={"row_factory": dict_row}, check=ConnectionPool.check_connection)


@lru_cache
def cache():
    return Redis.from_url(settings().clinic_redis_url.get_secret_value(), decode_responses=True,
                          socket_connect_timeout=3, socket_timeout=5)


@contextmanager
def transaction():
    with pool().connection(timeout=4) as conn, conn.transaction():
        conn.execute("SELECT set_config('app.current_tenant_id',%s,true)", (settings().clinic_tenant_id,))
        yield conn
