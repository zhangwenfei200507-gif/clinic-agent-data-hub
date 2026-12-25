"""
本地隐私身份映射库（Local Identity Vault）与跨源 EMPI 患者归并引擎。
===================================================================
安全边界：
- 所有患者真实 PII（姓名/手机号/身份证/住址/微信号）仅以 AES-256-GCM 加密保存在本地 SQLite Vault；
- 进入云端/PostgreSQL 数据中台的仅有全局不可逆 HMAC-SHA256 哈希 (external_id_hash) 与 patient_uuid；
- 支持确定性匹配（身份证一致 / 姓名+手机号一致）及 PACS 概率归并（姓名+同日就诊日期，专克陷阱 T-02）；
- 仅在人工审批通过后的最终触达环节支持受控身份还原。
"""

from __future__ import annotations

import base64
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import sqlite3
import threading
from typing import Any, Iterator, Literal
from uuid import uuid5, NAMESPACE_DNS

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from dental_hub.config import PROJECT_ROOT, get_settings

_VAULT_WRITE_LOCK = threading.RLock()


class LocalIdentityVault:
    """诊所边缘节点本地加密身份映射库 + EMPI 主索引归并器。"""

    def __init__(self, db_path: Path | None = None) -> None:
        settings = get_settings()
        if db_path is not None:
            self.db_path = db_path if db_path.is_absolute() else (PROJECT_ROOT / db_path)
        else:
            self.db_path = settings.resolved_vault_db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.salt = settings.local_vault_salt.encode("utf-8")
        # 256-bit AES-GCM 密钥
        key_bytes = bytes.fromhex(settings.local_vault_aes_key)
        if len(key_bytes) != 32:
            key_bytes = hashlib.sha256(settings.local_vault_aes_key.encode("utf-8")).digest()
        self._aesgcm = AESGCM(key_bytes)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS vault_identities (
                    patient_uuid TEXT PRIMARY KEY,
                    tenant_id TEXT NOT NULL,
                    external_id_hash TEXT NOT NULL UNIQUE,
                    id_card_hash TEXT,
                    name_phone_hash TEXT,
                    name_norm_hash TEXT,
                    encrypted_pii_blob TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS vault_source_aliases (
                    tenant_id TEXT NOT NULL,
                    source_system TEXT NOT NULL,
                    source_patient_id TEXT NOT NULL,
                    patient_uuid TEXT NOT NULL,
                    match_method TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, source_system, source_patient_id)
                );
                CREATE TABLE IF NOT EXISTS vault_visit_dates (
                    patient_uuid TEXT NOT NULL,
                    visit_date TEXT NOT NULL,
                    PRIMARY KEY (patient_uuid, visit_date)
                );
                """
            )

    def _hmac_hex(self, value: str) -> str:
        return hmac.new(self.salt, value.strip().encode("utf-8"), hashlib.sha256).hexdigest()

    def _encrypt_pii(self, pii: dict[str, Any]) -> str:
        nonce = os.urandom(12)
        plaintext = json.dumps(pii, ensure_ascii=False).encode("utf-8")
        ciphertext = self._aesgcm.encrypt(nonce, plaintext, None)
        return base64.b64encode(nonce + ciphertext).decode("ascii")

    def _decrypt_pii(self, blob: str) -> dict[str, Any]:
        raw = base64.b64decode(blob.encode("ascii"))
        nonce, ciphertext = raw[:12], raw[12:]
        plaintext = self._aesgcm.decrypt(nonce, ciphertext, None)
        return json.loads(plaintext.decode("utf-8"))

    def register_or_resolve_patient(
        self,
        *,
        tenant_id: str,
        source_system: str,
        source_patient_id: str,
        full_name: str,
        phone: str = "",
        id_card: str = "",
        address: str = "",
        wechat_mock_id: str = "",
        unverified_phone: str = "",
    ) -> tuple[str, str, str]:
        """
        确定性 EMPI 注册/归并：
        1) 优先按 (source_system, source_patient_id) 命中；
        2) 次按 id_card_hash 确定性合号；
        3) 再按 (full_name + phone) 确定性合号；
        4) 否则创建新 patient_uuid 并将 PII AES-256-GCM 加密写入本地 Vault。
        返回: (patient_uuid, external_id_hash, match_method)
        """
        now_iso = datetime.now(timezone.utc).isoformat()
        id_card_h = self._hmac_hex(f"IDCARD:{id_card}") if id_card else None
        name_phone_h = self._hmac_hex(f"NP:{full_name}|{phone}") if (full_name and phone) else None
        name_h = self._hmac_hex(f"NAME:{full_name}") if full_name else None

        with _VAULT_WRITE_LOCK, self._connect() as conn:
            # 1. 源别名命中
            alias = conn.execute(
                """
                SELECT a.patient_uuid, v.external_id_hash
                FROM vault_source_aliases a
                JOIN vault_identities v ON v.patient_uuid = a.patient_uuid
                WHERE a.tenant_id = ? AND a.source_system = ? AND a.source_patient_id = ?
                """,
                (tenant_id, source_system, source_patient_id),
            ).fetchone()
            if alias:
                return alias["patient_uuid"], alias["external_id_hash"], "EXACT_SOURCE_ALIAS"

            # 2. 确定性身份证匹配
            existing = None
            match_method = "NEW_IDENTITY"
            if id_card_h:
                existing = conn.execute(
                    "SELECT patient_uuid, external_id_hash FROM vault_identities WHERE tenant_id = ? AND id_card_hash = ?",
                    (tenant_id, id_card_h),
                ).fetchone()
                if existing:
                    match_method = "DETERMINISTIC_ID_CARD"

            # 3. 确定性姓名+手机号匹配
            if not existing and name_phone_h:
                existing = conn.execute(
                    "SELECT patient_uuid, external_id_hash FROM vault_identities WHERE tenant_id = ? AND name_phone_hash = ?",
                    (tenant_id, name_phone_h),
                ).fetchone()
                if existing:
                    match_method = "DETERMINISTIC_NAME_PHONE"

            if existing:
                p_uuid = existing["patient_uuid"]
                ext_hash = existing["external_id_hash"]
            else:
                canonical_key = f"{tenant_id}:{id_card or source_patient_id}:{full_name}"
                ext_hash = self._hmac_hex(canonical_key)
                p_uuid = str(uuid5(NAMESPACE_DNS, f"dental-hub:{tenant_id}:{ext_hash}"))
                blob = self._encrypt_pii(
                    {
                        "full_name": full_name,
                        "phone": phone,
                        "id_card": id_card,
                        "address": address,
                        "wechat_mock_id": wechat_mock_id,
                        "phone_history": [phone] if phone else [],
                        **({"unverified_phone": unverified_phone} if unverified_phone else {}),
                    }
                )
                conn.execute(
                    """
                    INSERT OR IGNORE INTO vault_identities (
                        patient_uuid, tenant_id, external_id_hash, id_card_hash,
                        name_phone_hash, name_norm_hash, encrypted_pii_blob, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (p_uuid, tenant_id, ext_hash, id_card_h, name_phone_h, name_h, blob, now_iso, now_iso),
                )
                persisted = conn.execute(
                    "SELECT patient_uuid, external_id_hash FROM vault_identities WHERE tenant_id = ? AND external_id_hash = ?",
                    (tenant_id, ext_hash),
                ).fetchone()
                if persisted:
                    p_uuid = persisted["patient_uuid"]
                    ext_hash = persisted["external_id_hash"]

            conn.execute(
                """
                INSERT OR REPLACE INTO vault_source_aliases (
                    tenant_id, source_system, source_patient_id, patient_uuid, match_method
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (tenant_id, source_system, source_patient_id, p_uuid, match_method),
            )
            return p_uuid, ext_hash, match_method

    def record_visit_date(self, patient_uuid: str, visit_date: str) -> None:
        """记录就诊日期用于 PACS 影像跨源 EMPI 匹配（仅存日期与匿名 UUID）。"""
        with self._connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO vault_visit_dates (patient_uuid, visit_date) VALUES (?, ?)",
                (patient_uuid, visit_date),
            )

    def resolve_pacs_patient(
        self,
        *,
        tenant_id: str,
        pacs_patient_id: str,
        patient_name: str,
        study_date: str,
    ) -> tuple[str | None, str]:
        """
        PACS 影像跨源 EMPI 匹配（专克陷阱 T-02）：
        1) 优先直接匹配 HIS 的 source_patient_id；
        2) 若 PACS PatientID 不一致，则按 (姓名哈希 + 同日就诊日期) 精确归并（仅当唯一命中时自动合并，重名多命中绝不盲绑）。
        """
        with self._connect() as conn:
            direct = conn.execute(
                """
                SELECT patient_uuid FROM vault_source_aliases
                WHERE tenant_id = ? AND source_patient_id = ?
                LIMIT 1
                """,
                (tenant_id, pacs_patient_id),
            ).fetchone()
            if direct:
                return direct["patient_uuid"], "EXACT_HIS_ID"

            name_h = self._hmac_hex(f"NAME:{patient_name}")
            candidates = conn.execute(
                """
                SELECT DISTINCT v.patient_uuid
                FROM vault_identities v
                JOIN vault_visit_dates d ON d.patient_uuid = v.patient_uuid
                WHERE v.tenant_id = ? AND v.name_norm_hash = ? AND d.visit_date = ?
                """,
                (tenant_id, name_h, study_date),
            ).fetchall()

            if len(candidates) == 1:
                p_uuid = candidates[0]["patient_uuid"]
                conn.execute(
                    """
                    INSERT OR REPLACE INTO vault_source_aliases (
                        tenant_id, source_system, source_patient_id, patient_uuid, match_method
                    ) VALUES (?, 'MOCK_PACS', ?, ?, 'EMPI_NAME_AND_VISIT_DATE')
                    """,
                    (tenant_id, pacs_patient_id, p_uuid),
                )
                return p_uuid, "EMPI_NAME_AND_VISIT_DATE"

            return None, ("AMBIGUOUS_DUPLICATE_NAME" if len(candidates) > 1 else "UNMATCHED_MEDIA")

    def update_contact_phone(self, patient_uuid: str, new_phone: str) -> bool:
        """患者在随访/预约聊天中披露新手机号时，仅在本地加密 Vault 更新，绝不泄漏到云端/中台。"""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT encrypted_pii_blob FROM vault_identities WHERE patient_uuid = ?",
                (patient_uuid,),
            ).fetchone()
            if not row:
                return False
            pii = self._decrypt_pii(row["encrypted_pii_blob"])
            pii["phone"] = new_phone
            hist = pii.get("phone_history", [])
            if new_phone not in hist:
                hist.append(new_phone)
            pii["phone_history"] = hist
            new_np_h = self._hmac_hex(f"NP:{pii.get('full_name', '')}|{new_phone}")
            conn.execute(
                """
                UPDATE vault_identities
                SET encrypted_pii_blob = ?, name_phone_hash = ?, updated_at = ?
                WHERE patient_uuid = ?
                """,
                (self._encrypt_pii(pii), new_np_h, datetime.now(timezone.utc).isoformat(), patient_uuid),
            )
            return True

    def restore_pii_for_delivery(self, patient_uuid: str) -> dict[str, Any] | None:
        """受控身份还原（仅限人工审批通过后的本地边缘消息投递或测试校验使用）。"""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT encrypted_pii_blob FROM vault_identities WHERE patient_uuid = ?",
                (patient_uuid,),
            ).fetchone()
            return self._decrypt_pii(row["encrypted_pii_blob"]) if row else None

    @staticmethod
    def _extract_mrn_tail(source_patient_id: str | None) -> str | None:
        """从来源病历号提取用于同名核对的尾号（优先末 4 位连续数字，避免暴露完整证件号）。"""
        if not source_patient_id:
            return None
        cleaned = source_patient_id.strip()
        if not cleaned:
            return None
        digit_groups = re.findall(r"\d+", cleaned)
        if digit_groups:
            last_digits = digit_groups[-1]
            return last_digits[-4:] if len(last_digits) > 4 else last_digits
        return cleaned[-4:] if len(cleaned) > 4 else cleaned

    @staticmethod
    def _mask_person_name(full_name: str | None) -> str | None:
        """按分诊/预约最小化展示策略对姓名做脱敏（如 张伟 -> 张*，王小明 -> 王*明）。"""
        if not full_name:
            return None
        s = full_name.strip()
        if not s:
            return None
        if len(s) == 1:
            return "*"
        if len(s) == 2:
            return f"{s[0]}*"
        return f"{s[0]}{'*' * (len(s) - 2)}{s[-1]}"

    @staticmethod
    def _pick_primary_alias(aliases: list[tuple[str, str]]) -> tuple[str | None, str | None]:
        """按来源优先级（HIS/EMR 优先）确定性选择主病历号与来源系统。"""
        if not aliases:
            return None, None

        def _rank(item: tuple[str, str]) -> tuple[int, str, str]:
            src_sys, src_id = item
            upper_sys = (src_sys or "").upper()
            if "HIS" in upper_sys or "EMR" in upper_sys:
                priority = 0
            elif "INTAKE" in upper_sys or "CRM" in upper_sys:
                priority = 1
            elif "PACS" in upper_sys:
                priority = 2
            else:
                priority = 3
            return (priority, src_sys or "", src_id or "")

        best_sys, best_id = min(aliases, key=_rank)
        return best_id, best_sys

    def lookup_authorized_identities(
        self,
        *,
        tenant_id: str,
        patient_uuids: list[str],
        name_mode: Literal["FULL", "MASKED", "NONE"] = "NONE",
    ) -> dict[str, dict[str, Any]]:
        """
        仅供员工会话展示链路使用的受控身份查询（强制租户约束，严格最小字段，绝不返回手机号/身份证/住址）。
        - name_mode='FULL'：接诊医护可看完整姓名；
        - name_mode='MASKED'：分诊/预约按策略看脱敏姓名；
        - name_mode='NONE'：运维/数据治理/Agent 实测零解密，仅返回来源编号与核验状态。
        """
        clean_tenant = tenant_id.strip()
        clean_uuids = [u.strip() for u in patient_uuids if u and u.strip()]
        if not clean_tenant or not clean_uuids:
            return {}

        placeholders = ",".join("?" for _ in clean_uuids)
        with self._connect() as conn:
            id_rows = conn.execute(
                f"""
                SELECT patient_uuid, name_norm_hash, encrypted_pii_blob
                FROM vault_identities
                WHERE tenant_id = ? AND patient_uuid IN ({placeholders})
                """,
                [clean_tenant, *clean_uuids],
            ).fetchall()

            alias_rows = conn.execute(
                f"""
                SELECT patient_uuid, source_system, source_patient_id
                FROM vault_source_aliases
                WHERE tenant_id = ? AND patient_uuid IN ({placeholders})
                ORDER BY source_system ASC, source_patient_id ASC
                """,
                [clean_tenant, *clean_uuids],
            ).fetchall()

        id_map = {r["patient_uuid"]: r for r in id_rows}
        alias_map: dict[str, list[tuple[str, str]]] = {}
        for ar in alias_rows:
            alias_map.setdefault(ar["patient_uuid"], []).append((ar["source_system"], ar["source_patient_id"]))

        result: dict[str, dict[str, Any]] = {}
        for uid in clean_uuids:
            id_row = id_map.get(uid)
            aliases = alias_map.get(uid, [])
            primary_id, primary_sys = self._pick_primary_alias(aliases)
            alias_codes = sorted({src_id for _, src_id in aliases if src_id})
            is_virtual_code = bool(primary_id and primary_id.upper().startswith("VP-"))

            display_name: str | None = None
            has_name_in_vault = bool(id_row and id_row["name_norm_hash"])

            if id_row and name_mode in ("FULL", "MASKED"):
                try:
                    pii = self._decrypt_pii(id_row["encrypted_pii_blob"])
                    raw_name = str(pii.get("full_name") or "").strip()
                except Exception:
                    raw_name = ""
                if raw_name:
                    has_name_in_vault = True
                    display_name = raw_name if name_mode == "FULL" else self._mask_person_name(raw_name)
                else:
                    has_name_in_vault = False

            identity_status = "VERIFIED" if (id_row is not None and has_name_in_vault) else "PENDING_VERIFICATION"
            result[uid] = {
                "identity_status": identity_status,
                "display_name": display_name,
                "source_patient_id": primary_id,
                "mrn_tail": self._extract_mrn_tail(primary_id),
                "source_system": primary_sys,
                "alias_codes": alias_codes,
                "is_virtual_code": is_virtual_code,
            }
        return result

    def search_patient_uuids_by_identity(
        self,
        *,
        tenant_id: str,
        query: str,
        allow_name_search: bool = False,
        limit: int = 500,
    ) -> list[str]:
        """
        按租户约束反查候选 patient_uuid 列表（绝不自动合并同名患者）：
        1) 始终支持按来源病历号 / 尾号 / 虚拟编号（vault_source_aliases.source_patient_id）子串匹配；
        2) 仅当 allow_name_search=True 时，按本租户内姓名精确哈希与受控子串匹配返回全部同名候选 UUID。
        """
        clean_tenant = tenant_id.strip()
        q = query.strip()
        if not clean_tenant or not q:
            return []

        q_lower = q.lower()
        matched: list[str] = []
        seen: set[str] = set()

        def _add(uid: str) -> None:
            if uid and uid not in seen and len(matched) < limit:
                seen.add(uid)
                matched.append(uid)

        with self._connect() as conn:
            # 1. 来源病历号 / 尾号 / VP-xxx 编号匹配
            alias_rows = conn.execute(
                """
                SELECT DISTINCT patient_uuid
                FROM vault_source_aliases
                WHERE tenant_id = ? AND LOWER(source_patient_id) LIKE ?
                ORDER BY patient_uuid ASC
                LIMIT ?
                """,
                (clean_tenant, f"%{q_lower}%", limit),
            ).fetchall()
            for r in alias_rows:
                _add(r["patient_uuid"])

            # 2. 仅授权员工角色启用姓名查找（先精确哈希命中，再同租户内受控前缀/子串比对）
            if allow_name_search and len(matched) < limit:
                exact_hash = self._hmac_hex(f"NAME:{q}")
                exact_rows = conn.execute(
                    """
                    SELECT patient_uuid
                    FROM vault_identities
                    WHERE tenant_id = ? AND name_norm_hash = ?
                    ORDER BY patient_uuid ASC
                    """,
                    (clean_tenant, exact_hash),
                ).fetchall()
                for r in exact_rows:
                    _add(r["patient_uuid"])

                if len(matched) < limit:
                    all_rows = conn.execute(
                        """
                        SELECT patient_uuid, encrypted_pii_blob
                        FROM vault_identities
                        WHERE tenant_id = ? AND name_norm_hash IS NOT NULL
                        ORDER BY patient_uuid ASC
                        """,
                        (clean_tenant,),
                    ).fetchall()
                    for r in all_rows:
                        uid = r["patient_uuid"]
                        if uid in seen:
                            continue
                        try:
                            pii = self._decrypt_pii(r["encrypted_pii_blob"])
                            fn = str(pii.get("full_name") or "").strip()
                        except Exception:
                            continue
                        if fn and q_lower in fn.lower():
                            _add(uid)
                            if len(matched) >= limit:
                                break
        return matched

    def crypto_shred_identity(self, patient_uuid: str) -> dict[str, Any]:
        """
        第 5 层防膨胀与合规被遗忘权 —— 加密碎纸机（Crypto-Shredding）：
        物理销毁本地加密 Vault 中该患者的身份密文、源别名与就诊日期映射并 VACUUM 擦除空闲页，
        使中台内已脱敏存证永久失去可还原性，同时不破坏不可变存证链。
        """
        with self._connect() as conn:
            del_vis = conn.execute("DELETE FROM vault_visit_dates WHERE patient_uuid = ?", (patient_uuid,)).rowcount
            del_alias = conn.execute("DELETE FROM vault_source_aliases WHERE patient_uuid = ?", (patient_uuid,)).rowcount
            del_id = conn.execute("DELETE FROM vault_identities WHERE patient_uuid = ?", (patient_uuid,)).rowcount
        # 执行 VACUUM 物理回收并覆盖已删除密文页，杜绝磁盘文件二进制残留
        conn_vac = sqlite3.connect(self.db_path)
        try:
            conn_vac.execute("VACUUM")
        finally:
            conn_vac.close()
        return {
            "patient_uuid": patient_uuid,
            "shredded_identity_rows": del_id,
            "shredded_alias_rows": del_alias,
            "shredded_visit_date_rows": del_vis,
        }
