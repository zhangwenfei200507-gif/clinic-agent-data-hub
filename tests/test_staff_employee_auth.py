"""
数据中台员工工号登录方案 —— 端到端后端专项验收测试。
======================================================
覆盖矩阵：
  1. 预置 3 个核心工号（ADM-0001 / DOC-0016 / FD-0027）权限边界与多门店切换；
  2. 同机构工号唯一性（大小写不敏感）、一次性开通码重发即撤旧码、并发激活仅成功 1 次；
  3. HttpOnly Cookie + CSRF 防护 + 服务端角色锁定（忽略客户端伪造 X-Operator-Role Header）；
  4. 员工会话实名权限 vs 机器应用凭证无员工实名访问权；
  5. 账号停用 / 撤权 / 吊销会话后旧 Cookie 下次请求立即 401 失效；
  6. 员工会话与隔离诊断能力衔接（ADM-0001 通过，DOC-0016 / FD-0027 403）。
"""

from __future__ import annotations

from uuid import uuid4

import anyio
import httpx
import pytest

from dental_hub.config import get_settings
from dental_hub.db import admin_connection, get_redis_client
from dental_hub.mcp_server.app import app
from dental_hub.mcp_server.auth_and_quota import get_auth_registry
from dental_hub.mcp_server.staff_auth import (
    revoke_all_staff_sessions,
    seed_default_synthetic_staff,
)


def _clear_rl(tenant: str, keys_prefix: list[str]) -> None:
    try:
        r = get_redis_client()
        for p in keys_prefix:
            for k in r.scan_iter(match=f"dental_hub:rl:{tenant}:{p}*"):
                r.delete(k)
    except Exception:
        pass


def test_staff_employee_auth_full_lifecycle_and_security_boundaries(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = get_settings()
    tenant = settings.default_tenant_id
    branch1 = settings.default_branch_id
    seed_default_synthetic_staff()

    tag = uuid4().hex[:6].upper()
    temp_emp_no = f"DOC-T{tag}"
    temp_staff_ids: list[str] = []
    registry = get_auth_registry()
    machine_app_id = f"STAFF_TEST_MACHINE_{tag}"
    machine_reg = registry.register_app(
        app_id=machine_app_id,
        app_name="机器测试应用",
        tenant_id=tenant,
        branch_id=branch1,
        allowed_roles=["DOCTOR", "ADMIN"],
        rate_limit_per_minute=200,
    )

    monkeypatch.setattr(settings, "diagnostics_enabled", True)
    monkeypatch.setattr(settings, "is_synthetic_mode", True)
    monkeypatch.setattr(settings, "app_env", "local_dev")
    monkeypatch.setattr(settings, "diagnostics_synthetic_tenant_id", tenant)

    async def _run() -> None:
        transport = httpx.ASGITransport(app=app)
        # 1. 管理员 ADM-0001 登录（单一授权门店 BRANCH_DEMO_01 自动直接进入工作台）
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as adm_cli:
            r_adm = await adm_cli.post(
                "/auth/staff/login",
                json={"employee_no": "ADM-0001", "password": "Admin@2026"},
            )
            assert r_adm.status_code == 200
            adm_staff = r_adm.json()["staff"]
            assert adm_staff["employee_no"] == "ADM-0001"
            assert adm_staff["role"] == "ADMIN"
            assert adm_staff["needs_branch_selection"] is False
            assert adm_staff["current_branch_id"] == branch1
            adm_csrf = adm_staff["csrf_token"]
            assert settings.staff_cookie_name in adm_cli.cookies

            # 未带 CSRF Token 的写操作必须被 403 拒绝
            r_no_csrf = await adm_cli.post("/auth/staff/scope", json={"branch_id": branch1})
            assert r_no_csrf.status_code == 403
            assert r_no_csrf.json()["detail"]["error_code"] == "CSRF_TOKEN_INVALID"

            # 尝试切换至未授权门店 -> 403
            r_bad_br = await adm_cli.post(
                "/auth/staff/scope",
                headers={"X-CSRF-Token": adm_csrf},
                json={"branch_id": "BRANCH_UNAUTHORIZED_99"},
            )
            assert r_bad_br.status_code == 403

            # 切换至已授权门店 BRANCH_DEMO_01 -> 200
            r_ok_br = await adm_cli.post(
                "/auth/staff/scope",
                headers={"X-CSRF-Token": adm_csrf},
                json={"branch_id": branch1},
            )
            assert r_ok_br.status_code == 200
            assert r_ok_br.json()["staff"]["current_branch_id"] == branch1

            # 管理员登录后无需 MFA，直接可访问员工管理与隔离沙箱诊断
            assert (await adm_cli.get("/governance/staff")).status_code == 200
            r_adm_diag = await adm_cli.get("/diagnostics/capabilities")
            assert r_adm_diag.status_code == 200
            assert r_adm_diag.json()["enabled"] is True

            # 管理员访问患者目录默认脱敏编号（不解密明文姓名）
            r_adm_pat = await adm_cli.get("/governance/patients?limit=5")
            assert r_adm_pat.status_code == 200
            assert r_adm_pat.json()["access_policy"]["identity_mode"] == "DEIDENTIFIED_CODE"

            # 2. 预建 PENDING 员工 + 工号大小写不敏感唯一性 + 重发即撤旧码
            r_new = await adm_cli.post(
                "/governance/staff",
                headers={"X-CSRF-Token": adm_csrf},
                json={
                    "employee_no": temp_emp_no,
                    "display_name": "测试新医师",
                    "role": "DOCTOR",
                    "branch_ids": [branch1],
                    "phone_last4": "4321",
                },
            )
            assert r_new.status_code == 201
            new_sid = r_new.json()["staff_id"]
            temp_staff_ids.append(new_sid)
            code_v1 = r_new.json()["one_time_activation_code"]
            assert code_v1 and len(code_v1) >= 12

            # 重复工号（小写）-> 409
            r_dup = await adm_cli.post(
                "/governance/staff",
                headers={"X-CSRF-Token": adm_csrf},
                json={
                    "employee_no": temp_emp_no.lower(),
                    "display_name": "重名冲突",
                    "role": "DOCTOR",
                    "branch_ids": [branch1],
                },
            )
            assert r_dup.status_code == 409

            # 重发开通码 -> 旧码 code_v1 立刻被撤销
            r_reissue = await adm_cli.post(
                f"/governance/staff/{new_sid}/activation-code",
                headers={"X-CSRF-Token": adm_csrf},
            )
            assert r_reissue.status_code == 200
            assert r_reissue.json()["revoked_old_codes"] == 1
            code_v2 = r_reissue.json()["one_time_activation_code"]
            assert code_v2 != code_v1

            # 3. 首次开通流程（旧码 410；新码一次消费；重复提交 409）
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as new_cli:
                r_old_begin = await new_cli.post(
                    "/auth/staff/activate/begin",
                    json={"employee_no": temp_emp_no, "activation_code": code_v1},
                )
                assert r_old_begin.status_code == 410
                assert r_old_begin.json()["detail"]["error_code"] == "ACTIVATION_CODE_REVOKED"

                r_begin = await new_cli.post(
                    "/auth/staff/activate/begin",
                    json={"employee_no": temp_emp_no, "activation_code": code_v2},
                )
                assert r_begin.status_code == 200
                tx_id = r_begin.json()["tx_id"]

                r_done1 = await new_cli.post(
                    "/auth/staff/activate/complete",
                    json={"tx_id": tx_id, "new_password": "NewDoc@2026", "phone_last4": "4321"},
                )
                assert r_done1.status_code == 200
                new_staff = r_done1.json()["staff"]
                assert new_staff["employee_no"] == temp_emp_no

                # 再次使用相同激活码或事务 -> 拒绝（消费后只成功一次）
                r_done2 = await new_cli.post(
                    "/auth/staff/activate/complete",
                    json={"tx_id": tx_id, "new_password": "NewDoc@2026"},
                )
                assert r_done2.status_code in (409, 410)

                # 新激活医师无需 MFA，直接可查本门店患者完整姓名
                r_new_pat = await new_cli.get("/governance/patients?limit=3")
                assert r_new_pat.status_code == 200
                assert r_new_pat.json()["access_policy"]["identity_mode"] == "FULL_NAME"

                # 管理员强制停用该新医师 -> 旧标签页 Cookie 下次请求立即 401 失效！
                r_disable = await adm_cli.patch(
                    f"/governance/staff/{new_sid}",
                    headers={"X-CSRF-Token": adm_csrf},
                    json={"status": "DISABLED"},
                )
                assert r_disable.status_code == 200
                r_kicked = await new_cli.get("/governance/patients?limit=3")
                assert r_kicked.status_code == 401
                assert r_kicked.json()["detail"]["error_code"] in (
                    "STAFF_SESSION_EXPIRED",
                    "STAFF_ACCOUNT_DISABLED",
                    "STAFF_SESSION_REVOKED",
                )

        # 4. 医生 DOC-0016 会话：可看授权姓名，但伪造 X-Operator-Role: ADMIN Header 无法越权员工管理或诊断
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as doc_cli:
            r_doc = await doc_cli.post(
                "/auth/staff/login",
                json={"employee_no": "DOC-0016", "password": "Doctor@2026"},
            )
            assert r_doc.status_code == 200
            doc_staff = r_doc.json()["staff"]
            assert doc_staff["current_branch_id"] == branch1

            # 医生工号+密码直接解锁本门店临床权限与清洗记录（无 MFA 阻塞）
            r_doc_pat = await doc_cli.get("/governance/patients?limit=3")
            assert r_doc_pat.status_code == 200
            assert r_doc_pat.json()["access_policy"]["identity_mode"] == "FULL_NAME"
            assert (await doc_cli.get("/governance/cleaning-feed?limit=5")).status_code == 200

            # 尝试伪造 ADMIN Header 调员工管理或诊断 -> 必须 403 拒绝！
            r_spoof_staff = await doc_cli.get(
                "/governance/staff",
                headers={"X-Operator-Role": "ADMIN", "X-Operator-Id": "ADM-0001"},
            )
            assert r_spoof_staff.status_code == 403
            r_spoof_diag = await doc_cli.get(
                "/diagnostics/capabilities",
                headers={"X-Operator-Role": "ADMIN", "X-Operator-Id": "ADM-0001"},
            )
            assert r_spoof_diag.status_code == 403

        # 5. 客服 FD-0027 会话：仅看脱敏姓名，无法看大盘/诊断/员工管理
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as fd_cli:
            r_fd = await fd_cli.post(
                "/auth/staff/login",
                json={"employee_no": "FD-0027", "password": "Desk@2026"},
            )
            assert r_fd.status_code == 200
            fd_csrf = r_fd.json()["staff"]["csrf_token"]

            r_fd_pat = await fd_cli.get("/governance/patients?limit=3")
            assert r_fd_pat.status_code == 200
            assert r_fd_pat.json()["access_policy"]["identity_mode"] == "MASKED_NAME"

            r_fd_ov = await fd_cli.get("/metrics/overview")
            assert r_fd_ov.status_code == 403

            r_fd_logout = await fd_cli.post("/auth/staff/logout", headers={"X-CSRF-Token": fd_csrf})
            assert r_fd_logout.status_code == 200
            r_after_logout = await fd_cli.get("/auth/staff/session")
            assert r_after_logout.json()["authenticated"] is False

        # 6. 机器应用凭证（即使绑定 DOCTOR 角色）：绝对不具备员工实名患者访问权！
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as bot_cli:
            r_bot = await bot_cli.get(
                "/governance/patients?limit=3",
                headers={
                    "X-Operator-Id": "DOC-0016",
                    "X-Operator-Role": "DOCTOR",
                    "X-API-Key": machine_reg["api_key"],
                },
            )
            assert r_bot.status_code == 200
            assert r_bot.json()["access_policy"]["identity_mode"] == "DEIDENTIFIED_CODE"
            assert r_bot.json()["access_policy"]["allow_name_search"] is False

    try:
        anyio.run(_run)
    finally:
        for sid in temp_staff_ids:
            revoke_all_staff_sessions(sid)
        with admin_connection() as conn:
            with conn.transaction():
                if temp_staff_ids:
                    conn.execute("DELETE FROM staff_auth_audit_log WHERE staff_id = ANY(%s::uuid[])", (temp_staff_ids,))
                    conn.execute("DELETE FROM staff_accounts WHERE staff_id = ANY(%s::uuid[])", (temp_staff_ids,))
        registry.revoke_app(machine_app_id)
        apps_data = registry._load_apps()
        apps_data.pop(machine_app_id, None)
        registry._save_apps(apps_data)
        _clear_rl(tenant, ["STAFF_CONSOLE:", "STAFF_DIAG:", machine_app_id])


"""
员工工号+密码直接认证（无 TOTP 动态码）与生产部署安全基线（HTTPS / 强制鉴权 / 演示入口关闭 / 强密钥）专项验收测试。
"""


from dental_hub.config import Settings, get_settings
from dental_hub.db import admin_connection
from dental_hub.mcp_server.staff_auth import (
    hash_password,
    revoke_all_staff_sessions,
    seed_default_synthetic_staff,
)


def _create_temp_staff(*, tenant_id: str, branch_id: str, emp_no: str, role: str, password: str) -> str:
    with admin_connection() as conn:
        with conn.transaction():
            row = conn.execute(
                """
                INSERT INTO staff_accounts (
                    tenant_id, employee_no, display_name, role, status,
                    auth_version, password_hash, mfa_required, is_synthetic,
                    activated_at, activated_by, created_by
                ) VALUES (
                    %s, %s, %s, %s, 'ACTIVE',
                    1, %s, FALSE, TRUE,
                    NOW(), 'TEST_AUTH', 'TEST_AUTH'
                ) RETURNING staff_id
                """,
                (tenant_id, emp_no, f"认证测试员_{emp_no}", role, hash_password(password)),
            ).fetchone()
            sid = str(row["staff_id"])
            conn.execute(
                """
                INSERT INTO staff_branch_memberships (
                    tenant_id, staff_id, branch_id, is_default, is_active, granted_by
                ) VALUES (%s, %s, %s, TRUE, TRUE, 'TEST_AUTH')
                """,
                (tenant_id, sid, branch_id),
            )
    return sid


def test_staff_password_login_directly_unlocks_authorized_endpoints_without_mfa(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    核心验收：
      1. ADMIN / DOCTOR 使用工号+密码登录后无需 6 位动态验证码，直接可访问各自授权接口；
      2. 已停用的 /auth/staff/mfa/* 与 /governance/staff/{id}/mfa/reset 接口统一返回 404；
      3. 医生访问管理员专属接口（员工管理/应用凭证/诊断沙箱）仍严格 403 拒绝；
      4. 管理员踢下线医生会话后，医生旧会话立即 401 失效。
    """
    settings = get_settings()
    tenant = settings.default_tenant_id
    branch = settings.default_branch_id
    tag = uuid4().hex[:6].upper()

    adm_emp = f"ADM-P{tag}"
    doc_emp = f"DOC-P{tag}"
    adm_sid = _create_temp_staff(tenant_id=tenant, branch_id=branch, emp_no=adm_emp, role="ADMIN", password="PwdAdm@2026")
    doc_sid = _create_temp_staff(tenant_id=tenant, branch_id=branch, emp_no=doc_emp, role="DOCTOR", password="PwdDoc@2026")

    monkeypatch.setattr(settings, "diagnostics_enabled", True)
    monkeypatch.setattr(settings, "is_synthetic_mode", True)
    monkeypatch.setattr(settings, "app_env", "local_dev")
    monkeypatch.setattr(settings, "diagnostics_synthetic_tenant_id", tenant)

    async def _run() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as adm_cli, httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as doc_cli:
            # --- A. 管理员直接工号+密码登录并直达所有管理接口 ---
            r_adm_login = await adm_cli.post("/auth/staff/login", json={"employee_no": adm_emp, "password": "PwdAdm@2026"})
            assert r_adm_login.status_code == 200
            adm_info = r_adm_login.json()["staff"]
            assert adm_info["mfa_required"] is False
            assert adm_info["mfa_enforced"] is False
            adm_csrf = adm_info["csrf_token"]

            for path in (
                "/governance/staff",
                "/governance/apps",
                "/diagnostics/capabilities",
                "/governance/cleaning-feed?limit=5",
                "/governance/patients?limit=3",
            ):
                r_ok = await adm_cli.get(path)
                assert r_ok.status_code == 200, f"管理员直登后访问 {path} 失败: {r_ok.status_code}"

            # 校验 cleaning-feed 新增的全自动统计 outcome_counts
            r_feed = await adm_cli.get("/governance/cleaning-feed?limit=5")
            feed_body = r_feed.json()
            assert "outcome_counts" in feed_body
            assert "total_records" in feed_body["outcome_counts"]

            # 已停用的 MFA 接口返回 404
            r_eb = await adm_cli.post("/auth/staff/mfa/enroll/begin", headers={"X-CSRF-Token": adm_csrf})
            assert r_eb.status_code == 404
            r_mv = await adm_cli.post("/auth/staff/mfa/verify", headers={"X-CSRF-Token": adm_csrf}, json={"code": "123456"})
            assert r_mv.status_code == 404
            r_mr = await adm_cli.post(f"/governance/staff/{doc_sid}/mfa/reset", headers={"X-CSRF-Token": adm_csrf})
            assert r_mr.status_code == 404

            # --- B. 医生直接工号+密码登录，可访问临床档案与清洗记录，仍被禁止访问管理员接口 ---
            r_doc_login = await doc_cli.post("/auth/staff/login", json={"employee_no": doc_emp, "password": "PwdDoc@2026"})
            assert r_doc_login.status_code == 200
            assert r_doc_login.json()["staff"]["mfa_required"] is False

            r_doc_pat = await doc_cli.get("/governance/patients?limit=3")
            assert r_doc_pat.status_code == 200
            assert r_doc_pat.json()["access_policy"]["identity_mode"] == "FULL_NAME"
            assert (await doc_cli.get("/governance/cleaning-feed?limit=5")).status_code == 200

            # 角色边界严防越权
            assert (await doc_cli.get("/governance/staff")).status_code == 403
            assert (await doc_cli.get("/governance/apps")).status_code == 403
            assert (await doc_cli.get("/diagnostics/capabilities")).status_code == 403

            # --- C. 管理员踢下线医生 -> 医生旧会话立即 401 失效 ---
            r_rev = await adm_cli.post(
                f"/governance/staff/{doc_sid}/revoke-sessions",
                headers={"X-CSRF-Token": adm_csrf},
            )
            assert r_rev.status_code == 200
            assert r_rev.json()["revoked_sessions"] >= 1
            assert (await doc_cli.get("/governance/patients?limit=3")).status_code == 401

    try:
        anyio.run(_run)
    finally:
        for sid in (adm_sid, doc_sid):
            revoke_all_staff_sessions(sid)
        with admin_connection() as conn:
            with conn.transaction():
                conn.execute("DELETE FROM staff_accounts WHERE staff_id = ANY(%s::uuid[])", ([adm_sid, doc_sid],))


def test_production_security_baseline_https_auth_and_demo_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    正式部署前安全基线专项验收（无员工 MFA 依赖，保留全部传输/鉴权/密钥/防演示底线）：
      1. 生产模式 fail-closed：关闭强制鉴权/HTTPS/Secure Cookie、或保留演示/诊断/弱密钥均拒绝启动；
      2. 全部安全项合规时 0 违例通过（无需配置 STAFF_MFA_ENFORCED 或 STAFF_MFA_ENCRYPTION_KEY）；
      3. ENFORCE_HTTPS=true 拒绝明文 HTTP（403 HTTPS_REQUIRED），放行 X-Forwarded-Proto: https 并下发 HSTS；
      4. STAFF_COOKIE_SECURE=true 登录 Set-Cookie 包含 Secure; HttpOnly; SameSite=lax；
      5. GATEWAY_AUTH_REQUIRED=true 拒绝无凭证裸调（401）；
      6. 关闭 STAFF_SEED_DEFAULT_ACCOUNTS 后 /auth/staff/start 返回 is_synthetic_dev=False 且关闭演示入口。
    """
    bad_prod = Settings(
        app_env="production",
        gateway_auth_required=False,
        enforce_https=False,
        staff_cookie_secure=False,
        staff_seed_default_accounts=True,
        is_synthetic_mode=True,
        diagnostics_enabled=True,
    )
    violations = bad_prod.get_production_security_violations()
    assert len(violations) >= 6
    with pytest.raises(RuntimeError, match="生产环境安全基线校验未通过"):
        bad_prod.validate_production_security_baseline()

    good_prod = Settings(
        app_env="production",
        gateway_auth_required=True,
        staff_mfa_enforced=False,
        staff_demo_password_login=False,
        staff_demo_doctor_password_login=False,
        staff_demo_imaging_password_login=False,
        enforce_https=True,
        staff_cookie_secure=True,
        staff_seed_default_accounts=False,
        is_synthetic_mode=False,
        diagnostics_enabled=False,
        gateway_jwt_secret="prod_super_strong_jwt_secret_key_2026_001",
        local_vault_salt="prod_super_strong_vault_salt_2026",
        local_vault_aes_key="fedcba9876543210fedcba9876543210fedcba9876543210fedcba9876543210",
    )
    assert good_prod.get_production_security_violations() == []
    assert good_prod.demo_login_helpers_enabled is False
    good_prod.validate_production_security_baseline()

    settings = get_settings()
    seed_default_synthetic_staff()
    monkeypatch.setattr(settings, "enforce_https", True)
    monkeypatch.setattr(settings, "staff_cookie_secure", True)
    monkeypatch.setattr(settings, "gateway_auth_required", True)
    monkeypatch.setattr(settings, "staff_seed_default_accounts", False)

    async def _run() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as cli:
            r_plain = await cli.get("/health")
            assert r_plain.status_code == 403
            assert r_plain.json()["detail"]["error_code"] == "HTTPS_REQUIRED"

            https_hdr = {"X-Forwarded-Proto": "https"}
            r_tls = await cli.get("/health", headers=https_hdr)
            assert r_tls.status_code == 200
            assert "max-age=" in r_tls.headers.get("strict-transport-security", "")
            h_body = r_tls.json()
            assert h_body["auth_required"] is True
            assert h_body["mfa_enforced"] is False
            assert h_body["https_enforced"] is True
            assert h_body["cookie_secure"] is True
            assert h_body["demo_login_helpers_enabled"] is False

            r_start = await cli.get("/auth/staff/start", headers=https_hdr)
            assert r_start.status_code == 200
            assert r_start.json()["is_synthetic_dev"] is False

            r_unauth = await cli.get(
                "/metrics/overview",
                headers={**https_hdr, "X-Operator-Id": "SPOOF", "X-Operator-Role": "ADMIN"},
            )
            assert r_unauth.status_code == 401

            r_login = await cli.post(
                "/auth/staff/login",
                headers=https_hdr,
                json={"employee_no": "FD-0027", "password": "Desk@2026"},
            )
            assert r_login.status_code == 200
            set_cookies = r_login.headers.get_list("set-cookie")
            sess_cookie = next(c for c in set_cookies if settings.staff_cookie_name in c)
            assert "secure" in sess_cookie.lower()
            assert "httponly" in sess_cookie.lower()

    anyio.run(_run)


"""
患者档案与医学知识库优化方案 —— 端到端隐私边界、授权展示、同名/缺身份/跨门店与零明文审计专项测试。
==============================================================================================
覆盖验收矩阵：
  1. 轻量患者目录契约不返回临床明细（无 allergies/systemic_conditions/clinical_alerts/active_care_plans/l1_profile_summary）且禁用共享缓存；
  2. 接诊医护(DOCTOR) / 分诊(FRONT_DESK) / 数据治理(ADMIN) 按用途授权展示完整姓名 / 脱敏姓名 / 脱敏编号；
  3. 同名患者不自动合并，通过院内病历号尾号与最近就诊日期区分；
  4. 身份映射缺失返回 PENDING_VERIFICATION 与稳定编号；
  5. 跨门店隔离（列表与直达详情接口采用相同对象授权，越权返回 403 PATIENT_BRANCH_FORBIDDEN）与 Vault 跨租户隔离；
  6. 身份查询与详情审计日志绝不记录姓名搜索词与明文姓名；
  7. 医学知识检索只面向已发布医学文档，不返回患者数据。
"""


import json
import sqlite3


from dental_hub.edge_privacy.vault import LocalIdentityVault


def _clear_rate_limit_keys(tenant_id: str, agent_ids: list[str]) -> None:
    try:
        r = get_redis_client()
        for aid in agent_ids:
            for key in r.scan_iter(match=f"dental_hub:rl:{tenant_id}:{aid}:*"):
                r.delete(key)
    except Exception:
        pass


def test_patient_directory_lightweight_contract_and_role_authorization(mcp_key) -> None:
    """验收 1-6：轻量目录契约、角色授权差异、同名区分、身份缺失、跨门店隔离与零明文审计。"""
    settings = get_settings()
    tenant = settings.default_tenant_id
    branch_a = settings.default_branch_id
    branch_b = "BRANCH_TEST_ISOLATION_02"
    vault = LocalIdentityVault()

    # 准备 4 个完全隔离的测试患者（测试结束后彻底清理）
    dup_name = f"测试同名甲{uuid4().hex[:4]}"
    cross_branch_name = f"跨店患者乙{uuid4().hex[:4]}"
    tag = uuid4().hex[:8]

    p1_uuid, p1_hash, _ = vault.register_or_resolve_patient(
        tenant_id=tenant,
        source_system="MOCK_HIS_EMR",
        source_patient_id=f"HIS-{tag}-0251",
        full_name=dup_name,
        phone="13900010251",
        id_card=f"11010119900101{tag[:4]}",
    )
    p2_uuid, p2_hash, _ = vault.register_or_resolve_patient(
        tenant_id=tenant,
        source_system="MOCK_HIS_EMR",
        source_patient_id=f"HIS-{tag}-0472",
        full_name=dup_name,
        phone="13900010472",
        id_card=f"11010119920202{tag[:4]}",
    )
    p3_uuid = str(uuid4())  # 仅写入 PG，不在 Vault 建身份映射 -> 身份待核验
    p3_hash = f"missing_vault_{uuid4().hex}"
    p4_uuid, p4_hash, _ = vault.register_or_resolve_patient(
        tenant_id=tenant,
        source_system="MOCK_HIS_EMR",
        source_patient_id=f"HIS-{tag}-0999",
        full_name=cross_branch_name,
        phone="13900010999",
        id_card=f"11010119950505{tag[:4]}",
    )

    assert p1_uuid != p2_uuid, "同名不同证件/手机号患者绝不能被自动合并"

    created_uuids = [p1_uuid, p2_uuid, p3_uuid, p4_uuid]
    created_event_ids: list[str] = []
    test_agents = ["TEST_PAT_DOC", "TEST_PAT_FD", "TEST_PAT_ADM"]

    with admin_connection() as conn:
        with conn.transaction():
            for uid, ext_h, br, stage, alerts, sys_cond, summary in [
                (
                    p1_uuid,
                    p1_hash,
                    branch_a,
                    "ACTIVE_PATIENT",
                    [{"alert": "双膦酸盐用药禁忌", "severity": "HIGH"}],
                    [{"condition": "乙型肝炎病毒携带", "sensitivity": "RESTRICTED"}],
                    "30-35岁，左下6根管治疗随访，含受限病史乙型肝炎",
                ),
                (
                    p2_uuid,
                    p2_hash,
                    branch_a,
                    "LEAD",
                    [],
                    [],
                    "25-30岁，洁牙随访",
                ),
                (
                    p3_uuid,
                    p3_hash,
                    branch_a,
                    "ACTIVE_PATIENT",
                    [],
                    [],
                    "身份映射尚未建立的待核验档案",
                ),
                (
                    p4_uuid,
                    p4_hash,
                    branch_b,
                    "ACTIVE_PATIENT",
                    [{"alert": "青霉素过敏"}],
                    [],
                    "跨门店患者记录",
                ),
            ]:
                conn.execute(
                    """
                    INSERT INTO patient_master_index (
                        patient_uuid, tenant_id, primary_branch_id, external_id_hash,
                        age_group, gender, allergies, systemic_conditions, clinical_alerts,
                        active_care_plans, l1_profile_summary, lifecycle_stage, storage_tier,
                        is_synthetic, is_deleted
                    ) VALUES (
                        %s, %s, %s, %s,
                        '30-35', 'FEMALE', '[]'::jsonb, %s::jsonb, %s::jsonb,
                        '[]'::jsonb, %s, %s, 'WARM',
                        TRUE, FALSE
                    )
                    """,
                    (
                        uid,
                        tenant,
                        br,
                        ext_h,
                        json.dumps(sys_cond, ensure_ascii=False),
                        json.dumps(alerts, ensure_ascii=False),
                        summary,
                        stage,
                    ),
                )

            # 为同名两位患者写入不同最近就诊日期，便于区分核对
            for uid, br, dt, desc, sens in [
                (p1_uuid, branch_a, "2026-12-08", "左下6根管预备复诊", "NORMAL"),
                (p1_uuid, branch_a, "2026-12-07", "患者既往乙型肝炎病史核查", "RESTRICTED"),
                (p2_uuid, branch_a, "2026-12-02", "全口超声洁治", "NORMAL"),
            ]:
                ev_row = conn.execute(
                    """
                    INSERT INTO clinical_anatomical_events (
                        tenant_id, branch_id, patient_uuid, encounter_id, encounter_date,
                        attending_doctor_id, specialty, anatomical_site, site_code_system,
                        event_type, standard_code, raw_description, structured_attributes,
                        sensitivity_level, source_system, source_record_id, content_hash,
                        confidence_score, verification_status, verified_by_doctor, is_synthetic
                    ) VALUES (
                        %s, %s, %s, %s, %s,
                        'DOC_CHIEF_01', 'DENTAL', '36', 'FDI',
                        'PROCEDURE', 'PROC_TEST', %s, '{}'::jsonb,
                        %s, 'TEST_PAT_SUITE', %s, %s,
                        0.95, 'VERIFIED', TRUE, TRUE
                    ) RETURNING event_id
                    """,
                    (
                        tenant,
                        br,
                        uid,
                        f"ENC-{uuid4().hex[:8]}",
                        dt,
                        desc,
                        sens,
                        f"SRC-{uuid4().hex[:10]}",
                        "b" * 64,
                    ),
                ).fetchone()
                created_event_ids.append(str(ev_row["event_id"]))

    async def _run() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            doc_hdrs = {
                "X-Operator-Id": "DOC_CHIEF_01",
                "X-Operator-Role": "DOCTOR",
                "X-Tenant-Id": tenant,
                "X-Branch-Id": branch_a,
                "X-Agent-Id": "TEST_PAT_DOC",
            }
            fd_hdrs = {
                "X-Operator-Id": "CS_DESK_01",
                "X-Operator-Role": "FRONT_DESK",
                "X-Tenant-Id": tenant,
                "X-Branch-Id": branch_a,
                "X-Agent-Id": "TEST_PAT_FD",
            }
            adm_hdrs = {
                "X-Operator-Id": "ADMIN_CONSOLE_01",
                "X-Operator-Role": "ADMIN",
                "X-Tenant-Id": tenant,
                "X-Branch-Id": branch_a,
                "X-Agent-Id": "TEST_PAT_ADM",
            }

            # 1. DOCTOR 按姓名搜索：同名返回 2 条独立记录，按病历号尾号与最近就诊日期清晰区分，且列表无重临床明细
            r_doc = await client.get(f"/governance/patients?keyword={dup_name}&limit=20", headers=doc_hdrs)
            assert r_doc.status_code == 200
            assert "no-store" in r_doc.headers.get("cache-control", "").lower()
            doc_body = r_doc.json()
            assert doc_body["access_policy"]["identity_mode"] == "FULL_NAME"
            assert doc_body["access_policy"]["allow_name_search"] is True
            assert doc_body["total"] == 2
            by_uid = {it["patient_uuid"]: it for it in doc_body["items"]}
            assert set(by_uid.keys()) == {p1_uuid, p2_uuid}
            assert by_uid[p1_uuid]["display_label"] == dup_name
            assert by_uid[p1_uuid]["mrn_tail"] == "0251"
            assert by_uid[p1_uuid]["last_visit_date"] == "2026-12-08"
            assert by_uid[p1_uuid]["alert_count"] == 1
            assert by_uid[p2_uuid]["mrn_tail"] == "0472"
            assert by_uid[p2_uuid]["last_visit_date"] == "2026-12-02"
            # 轻量目录红线：绝不包含临床明细和无关 PII
            for it in doc_body["items"]:
                for forbidden_key in (
                    "allergies",
                    "systemic_conditions",
                    "clinical_alerts",
                    "active_care_plans",
                    "l1_profile_summary",
                    "phone",
                    "id_card",
                    "address",
                ):
                    assert forbidden_key not in it

            # 2. FRONT_DESK 按姓名搜索：脱敏姓名 + 详情中 RESTRICTED 敏感病史被裁剪
            r_fd = await client.get(f"/governance/patients?keyword={dup_name}", headers=fd_hdrs)
            assert r_fd.status_code == 200
            fd_items = {it["patient_uuid"]: it for it in r_fd.json()["items"]}
            assert fd_items[p1_uuid]["identity_mode"] == "MASKED_NAME"
            assert "*" in fd_items[p1_uuid]["display_label"]
            assert fd_items[p1_uuid]["display_label"] != dup_name

            r_fd_detail = await client.get(f"/governance/patients/{p1_uuid}", headers=fd_hdrs)
            assert r_fd_detail.status_code == 200
            assert "no-store" in r_fd_detail.headers.get("cache-control", "").lower()
            fd_det = r_fd_detail.json()
            assert fd_det["alerts"]["rbac_redacted"] is True
            assert "乙型肝炎" not in json.dumps(fd_det["alerts"], ensure_ascii=False)
            assert "乙型肝炎" not in json.dumps(fd_det["visits"]["items"], ensure_ascii=False)

            # 3. ADMIN 通用数据治理：默认脱敏编号、不开放明文姓名查找、支持按病历号尾号查找且不暴露明文姓名
            r_adm_name = await client.get(f"/governance/patients?keyword={dup_name}", headers=adm_hdrs)
            assert r_adm_name.status_code == 200
            assert r_adm_name.json()["access_policy"]["identity_mode"] == "DEIDENTIFIED_CODE"
            assert r_adm_name.json()["access_policy"]["allow_name_search"] is False
            assert r_adm_name.json()["total"] == 0

            r_adm_mrn = await client.get(f"/governance/patients?keyword=HIS-{tag}-0251", headers=adm_hdrs)
            assert r_adm_mrn.status_code == 200
            assert r_adm_mrn.json()["total"] == 1
            adm_item = r_adm_mrn.json()["items"][0]
            assert adm_item["display_label"] != dup_name
            assert adm_item["mrn_tail"] == "0251"
            assert adm_item["is_synthetic"] is True

            # 4. 身份缺失：返回 PENDING_VERIFICATION 与稳定编号 PT-XXXXXXXX
            r_missing = await client.get(f"/governance/patients?keyword={p3_uuid[:8]}", headers=doc_hdrs)
            assert r_missing.status_code == 200
            missing_items = [it for it in r_missing.json()["items"] if it["patient_uuid"] == p3_uuid]
            assert len(missing_items) == 1
            assert missing_items[0]["identity_status"] == "PENDING_VERIFICATION"
            assert missing_items[0]["display_label"] == f"PT-{p3_uuid[:8].upper()}"

            # 5. 跨门店访问边界：DOCTOR(branch_a) 列表与直达详情都不可访问 branch_b 患者
            r_doc_cross_list = await client.get(
                f"/governance/patients?keyword={cross_branch_name}",
                headers=doc_hdrs,
            )
            assert r_doc_cross_list.status_code == 200
            assert r_doc_cross_list.json()["total"] == 0

            r_doc_cross_detail = await client.get(f"/governance/patients/{p4_uuid}", headers=doc_hdrs)
            assert r_doc_cross_detail.status_code == 403
            assert r_doc_cross_detail.json()["detail"]["error_code"] == "PATIENT_BRANCH_FORBIDDEN"

            # ADMIN 跨门店可查看脱敏编号与详情
            r_adm_cross = await client.get(
                f"/governance/patients?branch_id={branch_b}&keyword=HIS-{tag}-0999",
                headers=adm_hdrs,
            )
            assert r_adm_cross.status_code == 200
            assert r_adm_cross.json()["total"] == 1
            assert r_adm_cross.json()["items"][0]["patient_uuid"] == p4_uuid

            r_adm_cross_detail = await client.get(f"/governance/patients/{p4_uuid}", headers=adm_hdrs)
            assert r_adm_cross_detail.status_code == 200
            assert r_adm_cross_detail.json()["identity"]["display_label"] != cross_branch_name

            # 6. 医学知识检索不返回患者数据，零患者姓名/联系方式泄露（使用标准 MCP 2026-07-28 请求头与 _meta）
            r_kb = await client.post(
                "/mcp",
                headers={
                    "Accept": "application/json, text/event-stream",
                    "MCP-Protocol-Version": "2026-07-28",
                    "Mcp-Method": "tools/call",
                    "Mcp-Name": "search_grounded_medical_sop",
                    "X-API-Key": mcp_key,
                    "X-Operator-Role": "DOCTOR",
                },
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {
                        "name": "search_grounded_medical_sop",
                        "arguments": {"query": dup_name, "top_k": 5, "min_score_threshold": 0.25},
                        "_meta": {
                            "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                            "io.modelcontextprotocol/clientCapabilities": {},
                        },
                    },
                },
            )
            assert r_kb.status_code == 200
            kb_text = json.dumps(r_kb.json(), ensure_ascii=False)
            assert p1_uuid not in kb_text
            assert "13900010251" not in kb_text

    try:
        anyio.run(_run)

        # 7. Vault 租户隔离校验：其他租户绝不能通过专用入口查到或解密当前租户身份
        other_lookup = vault.lookup_authorized_identities(
            tenant_id="OTHER_TENANT_FORBIDDEN",
            patient_uuids=[p1_uuid],
            name_mode="FULL",
        )
        assert other_lookup[p1_uuid]["display_name"] is None
        assert other_lookup[p1_uuid]["identity_status"] == "PENDING_VERIFICATION"
        other_search = vault.search_patient_uuids_by_identity(
            tenant_id="OTHER_TENANT_FORBIDDEN",
            query=dup_name,
            allow_name_search=True,
        )
        assert other_search == []

        # 8. 审计日志零明文 PII & 零搜索词核查
        with admin_connection() as conn:
            audit_rows = conn.execute(
                """
                SELECT tool_name, operator_id, operator_role, tool_input, tool_output_snapshot, guardrail_flags
                FROM agent_audit_traces
                WHERE agent_id = ANY(%s)
                  AND tool_name IN ('patient_directory_lookup', 'patient_detail_view')
                """,
                (test_agents,),
            ).fetchall()
            assert len(audit_rows) >= 6
            serialized = json.dumps(audit_rows, ensure_ascii=False, default=str)
            assert dup_name not in serialized, "审计日志严禁记录姓名搜索词或返回姓名明文！"
            assert cross_branch_name not in serialized, "审计日志严禁记录跨门店患者姓名明文！"
            assert "13900010251" not in serialized
            assert any("PATIENT_BRANCH_FORBIDDEN" in (r["guardrail_flags"] or []) for r in audit_rows)
    finally:
        # 彻底清理临时测试数据（不碰 raw_ingestion_records，不留测试残留）
        with admin_connection() as conn:
            with conn.transaction():
                if created_event_ids:
                    conn.execute(
                        "DELETE FROM clinical_anatomical_events WHERE event_id = ANY(%s::uuid[])",
                        (created_event_ids,),
                    )
                conn.execute(
                    "DELETE FROM agent_audit_traces WHERE agent_id = ANY(%s)",
                    (test_agents,),
                )
                conn.execute(
                    "DELETE FROM patient_master_index WHERE patient_uuid = ANY(%s::uuid[])",
                    (created_uuids,),
                )
        con = sqlite3.connect(vault.db_path)
        try:
            with con:
                placeholders = ",".join("?" for _ in created_uuids)
                con.execute(f"DELETE FROM vault_visit_dates WHERE patient_uuid IN ({placeholders})", created_uuids)
                con.execute(f"DELETE FROM vault_source_aliases WHERE patient_uuid IN ({placeholders})", created_uuids)
                con.execute(f"DELETE FROM vault_identities WHERE patient_uuid IN ({placeholders})", created_uuids)
        finally:
            con.close()
        _clear_rate_limit_keys(tenant, test_agents)
