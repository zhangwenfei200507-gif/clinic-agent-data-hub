"""在独立部署卷初始化内部 TLS、中台应用凭证和受限数据库角色。"""
from datetime import datetime,timezone,timedelta
import os
from pathlib import Path
import sys
sys.path.insert(0,"/app")
from cryptography import x509
from cryptography.hazmat.primitives import hashes,serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
import psycopg
from psycopg import sql
from dental_hub.config import get_settings
from dental_hub.mcp_server.auth_and_quota import get_auth_registry
from scripts.bootstrap_clinic_hub_app import TOOLS


def strong(name):
    value=os.environ[name]
    if len(value)<32 or any(s in value.lower() for s in ("replace","example","<","dental_admin_local","dental_app_local")):
        raise RuntimeError(name+" 需要独立强密钥")
    return value


def write(path,data,private=False):
    f=path.with_suffix(".new")
    f.write_bytes(data)
    os.chown(f,10001,10001)
    f.chmod(0o400 if private else 0o444)
    f.replace(path)


def bootstrap():
    cfg=get_settings()
    cfg.validate_production_security_baseline()
    for name in ("POSTGRES_SUPERPASSWORD","POSTGRES_APP_PASSWORD","CLINIC_DB_PASSWORD","REDIS_PASSWORD"):
        strong(name)
    with psycopg.connect(cfg.admin_dsn,autocommit=True) as conn:
        conn.execute("SELECT pg_advisory_lock(hashtext('clinic_deploy_schema'))")
        from scripts.apply_schema_migrations import migrate
        migrate(conn, Path("/app/sql"))
        for role,env in (("agent_app_role","POSTGRES_APP_PASSWORD"),("clinic_bff_login","CLINIC_DB_PASSWORD")):
            if not conn.execute("SELECT 1 FROM pg_roles WHERE rolname=%s",(role,)).fetchone():
                conn.execute(sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOBYPASSRLS").format(sql.Identifier(role)))
            conn.execute(sql.SQL("ALTER ROLE {} PASSWORD {}").format(sql.Identifier(role),sql.Literal(strong(env))))
        conn.execute("GRANT clinic_service_role TO clinic_bff_login")
        reg=get_auth_registry()
        app_id="CLINIC_FRONT_DESK_APP"
        path=Path("/credential/hub-key")
        if any(a["app_id"]==app_id for a in reg.list_apps()):
            principal=reg.authenticate_api_key(path.read_text().strip())
            if principal.allowed_roles!={"FRONT_DESK"} or principal.allowed_tools!=set(TOOLS):
                raise RuntimeError("中台诊所应用权限与配置不符")
        else:
            rec=reg.register_app(app_id=app_id,app_name="诊所客服",tenant_id=cfg.default_tenant_id,
              branch_id=cfg.default_branch_id,allowed_roles=["FRONT_DESK"],allowed_tools=list(TOOLS))
            write(path,rec["api_key"].encode(),True)
        store=reg.store_path
        os.chown(store,10001,10001)
        os.chown(store.parent,10001,10001)
        keyfile,certfile=Path("/private/hub.key"),Path("/trust/hub.pem")
        if not (keyfile.exists() and certfile.exists()):
            key=rsa.generate_private_key(public_exponent=65537,key_size=3072)
            name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,"dental-hub")])
            now=datetime.now(timezone.utc)
            cert=(x509.CertificateBuilder().issuer_name(name).subject_name(name).public_key(key.public_key())
                  .serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(minutes=5))
                  .not_valid_after(now+timedelta(days=365)).add_extension(x509.SubjectAlternativeName(
                  [x509.DNSName("dental-hub"),x509.DNSName("localhost")]),critical=False)
                  .add_extension(x509.BasicConstraints(ca=True,path_length=0),critical=True).sign(key,hashes.SHA256()))
            write(keyfile,key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,
                  serialization.NoEncryption()),True)
            write(certfile,cert.public_bytes(serialization.Encoding.PEM))
    print("诊所数据库、应用凭证与内部 TLS 已就绪")


if __name__=="__main__":
    bootstrap()
