"""在本机终端读取诊所开发环境生成的测试验证码。"""
from getpass import getpass
from ipaddress import ip_address
from pathlib import Path
import sys
from urllib.parse import urlsplit

import httpx
from pydantic import ValidationError
from redis.exceptions import RedisError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "clinic_backend" / "src"))

from clinic_bff.auth.patient_auth_api import Phone
from clinic_bff.auth.patient_session import mailbox, phone_hash
from clinic_bff.config import settings
from clinic_bff.config import cache


def is_loopback(url):
    host = urlsplit(url).hostname
    if host == "localhost":
        return True
    try:
        return ip_address(host or "").is_loopback
    except ValueError:
        return False


def main():
    cfg = settings()
    if (
        cfg.app_env.strip().lower() in {"prod", "production"}
        or not is_loopback(cfg.clinic_origin)
        or not is_loopback(cfg.clinic_redis_url.get_secret_value())
    ):
        print("此命令仅用于本机诊所测试环境。", file=sys.stderr)
        return 1

    try:
        with httpx.Client(timeout=5, trust_env=False) as client:
            response = client.get(cfg.clinic_origin.rstrip("/") + "/api/clinic/auth/start")
            response.raise_for_status()
        capabilities = response.json()
    except (httpx.HTTPError, ValueError):
        print("无法读取诊所登录状态，请确认本机诊所页面已启动。", file=sys.stderr)
        return 1
    if not capabilities.get("sms_enabled") or not capabilities.get("sms_test_mode"):
        print("当前诊所未启用测试短信。", file=sys.stderr)
        return 1
    if capabilities.get("default_branch_id") != cfg.clinic_branch_id:
        print("诊所页面与终端的门店配置不一致。", file=sys.stderr)
        return 1

    try:
        phone = Phone(phone=getpass("输入刚刚在登录页申请验证码的手机号（输入时隐藏）：")).phone
    except ValidationError:
        print("请输入有效的 11 位手机号。", file=sys.stderr)
        return 1

    try:
        result = cache().get(mailbox(phone_hash(phone)))
    except RedisError:
        print("本地测试信箱暂不可用。", file=sys.stderr)
        return 1
    if not result:
        print("该号码没有待用验证码。请检查号码，或在登录页重新获取。")
        return 1

    print(f"本地测试验证码：{result}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
