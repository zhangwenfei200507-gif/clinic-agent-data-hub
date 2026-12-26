"""口腔医疗确定性内核（native/dental_core）单例运行时、黄金本体索引与 Redis Pub/Sub 无锁热更新。"""
from __future__ import annotations

import csv
import json
import logging
import os
import re
import threading
import time
from functools import lru_cache
from typing import Any

from dental_hub.knowledge.manifest import TRUSTED_ROOT
from dental_hub.knowledge.manifest import CONTRA_RULE_TITLES_ZH

logger = logging.getLogger(__name__)

TERM_RELOAD_CHANNEL = "dental_hub:term_snapshot_reload"

_core_lock = threading.Lock()
_core_singleton: Any | None = None
_reload_listener_lock = threading.Lock()
_reload_stop_event = threading.Event()
_reload_thread: threading.Thread | None = None


def _term_engine_mode(override: str | None = None) -> str:
    mode = (override or os.getenv("DENTAL_TERM_ENGINE", "auto")).strip().lower()
    if mode not in {"auto", "python", "rust"}:
        raise ValueError("DENTAL_TERM_ENGINE 仅支持 auto、python、rust")
    return mode


def _build_native_core(pg_dictionaries: list[dict[str, Any]] | None = None) -> Any:
    import dental_core

    dicts_dir = str(TRUSTED_ROOT / "dicts")
    rules_path = str(TRUSTED_ROOT / "rules" / "clinical_contraindications.json")
    return dental_core.DentalCoreEngine(dicts_dir, rules_path, pg_dictionaries)


def get_dental_core(*, require_rust: bool = False, mode: str | None = None) -> Any | None:
    """获取进程级共享的 Rust DentalCoreEngine 单例（内部持有 ArcSwap 无锁快照）。"""
    global _core_singleton
    eff_mode = _term_engine_mode(mode)
    if eff_mode == "python" and not require_rust:
        return None
    if _core_singleton is not None:
        return _core_singleton
    with _core_lock:
        if _core_singleton is not None:
            return _core_singleton
        try:
            _core_singleton = _build_native_core()
            return _core_singleton
        except Exception:
            if eff_mode == "rust" or require_rust:
                raise
            logger.warning("native dental_core 不可用，已回退 Python 实现")
            return None


def fetch_active_pg_dictionaries(tenant_id: str | None = None) -> list[dict[str, Any]]:
    """读取 PostgreSQL `specialty_dictionaries` 全部激活词条（1,224+ 条）供 Rust 热索引装载。"""
    from dental_hub.config import get_settings
    from dental_hub.db import admin_connection

    _ = tenant_id or get_settings().default_tenant_id
    with admin_connection() as conn:
        rows = conn.execute(
            """
            SELECT code_system, code_value, display_name_zh, aliases
            FROM specialty_dictionaries
            WHERE specialty = 'DENTAL' AND is_active = TRUE
            ORDER BY code_system ASC, code_value ASC
            """
        ).fetchall()
    return [
        {
            "code_system": str(r["code_system"]),
            "code_value": str(r["code_value"]),
            "display_name_zh": str(r["display_name_zh"] or ""),
            "aliases": list(r["aliases"] or []),
        }
        for r in rows
    ]


def sync_pg_dictionaries_to_core(
    *,
    tenant_id: str | None = None,
    version: int | None = None,
    rows: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """拉取 PG 全量激活词典并通过 Rust ArcSwap 原子切换快照（查询路径 0 锁 0 停顿）。"""
    core = get_dental_core()
    if core is None:
        return {"engine": "python_fallback", "reloaded": False, "snapshot_version": 0}
    pg_rows = rows if rows is not None else fetch_active_pg_dictionaries(tenant_id)
    new_ver = int(core.hot_reload_dictionaries(pg_rows, version))
    manifest = core.engine_manifest()
    return {
        "engine": manifest["engine"],
        "reloaded": True,
        "snapshot_version": new_ver,
        "total_terms": manifest["total_terms"],
        "pg_rows_loaded": len(pg_rows),
    }


def publish_term_snapshot_reload(
    *,
    tenant_id: str | None = None,
    reason: str = "dictionary_updated",
) -> dict[str, Any]:
    """本机立刻原子热重载并经 Redis Pub/Sub 广播所有 Worker 同步切换词典快照。"""
    res = sync_pg_dictionaries_to_core(tenant_id=tenant_id)
    payload = json.dumps(
        {
            "tenant_id": tenant_id,
            "version": res.get("snapshot_version") or 0,
            "reason": reason,
            "ts": time.time(),
        },
        ensure_ascii=False,
    )
    published = False
    try:
        from dental_hub.db import get_redis_client

        get_redis_client().publish(TERM_RELOAD_CHANNEL, payload)
        published = True
    except Exception as exc:
        logger.warning("广播词典热更新频道失败（本进程已生效）: %s", type(exc).__name__)
    res["broadcast_published"] = published
    return res


def start_term_reload_listener() -> None:
    """启动后台守护线程订阅 Redis `dental_hub:term_snapshot_reload` 频道，实现多 Worker 2 秒内原子热更新。"""
    global _reload_thread
    with _reload_reload_guard():
        if _reload_thread is not None and _reload_thread.is_alive():
            return
        _reload_stop_event.clear()

        def _worker() -> None:
            while not _reload_stop_event.is_set():
                pubsub = None
                try:
                    from dental_hub.db import get_redis_client

                    pubsub = get_redis_client().pubsub(ignore_subscribe_messages=True)
                    pubsub.subscribe(TERM_RELOAD_CHANNEL)
                    while not _reload_stop_event.is_set():
                        msg = pubsub.get_message(timeout=0.5)
                        if not msg or msg.get("type") != "message":
                            continue
                        raw = msg.get("data")
                        if isinstance(raw, bytes):
                            raw = raw.decode("utf-8", errors="ignore")
                        info = json.loads(raw) if isinstance(raw, str) and raw.startswith("{") else {}
                        target_ver = int(info.get("version") or 0) or None
                        core = get_dental_core()
                        if core is None:
                            continue
                        cur_ver = int(core.engine_manifest().get("snapshot_version") or 0)
                        if target_ver is not None and target_ver <= cur_ver:
                            continue
                        sync_pg_dictionaries_to_core(
                            tenant_id=info.get("tenant_id"),
                            version=target_ver,
                        )
                        logger.info("Rust 确定性词典内核已通过 Redis Pub/Sub 原子热重载至 v%s", target_ver or (cur_ver + 1))
                except Exception as exc:
                    if not _reload_stop_event.is_set():
                        logger.debug("词典热更新订阅连接重试中: %s", type(exc).__name__)
                        _reload_stop_event.wait(1.5)
                finally:
                    if pubsub is not None:
                        try:
                            pubsub.close()
                        except Exception:
                            pass

        _reload_thread = threading.Thread(target=_worker, name="dental-core-term-reload", daemon=True)
        _reload_thread.start()


def stop_term_reload_listener(timeout: float = 2.0) -> None:
    global _reload_thread
    with _reload_reload_guard():
        _reload_stop_event.set()
        if _reload_thread is not None and _reload_thread.is_alive():
            _reload_thread.join(timeout=timeout)
        _reload_thread = None


def _reload_reload_guard() -> threading.Lock:
    return _reload_listener_lock


class GoldenOntologyIndex:
    """口腔黄金本体统一门面：默认直驱 Rust `DentalCoreEngine`（ArcSwap 无锁快照），支持显式 Python 对照模式。"""

    def __init__(self, engine: str | None = None, *, isolated_core: bool = False) -> None:
        dicts_dir = TRUSTED_ROOT / "dicts"

        fdi_raw = json.loads((dicts_dir / "fdi_tooth_codes.json").read_text(encoding="utf-8"))
        self.fdi_codes: set[str] = {c["code_value"] for c in fdi_raw["codes"]}
        self.teeth = {c["code_value"]: c for c in fdi_raw["codes"] if c["dentition"] != "AREA"}

        proc_raw = json.loads((dicts_dir / "dental_procedures.json").read_text(encoding="utf-8"))
        self.procedures: dict[str, dict[str, Any]] = {p["code_value"]: p for p in proc_raw["procedures"]}

        ss_raw = json.loads((dicts_dir / "tooth_surfaces_and_signs.json").read_text(encoding="utf-8"))
        self.surfaces: dict[str, dict[str, Any]] = {s["code_value"]: s for s in ss_raw.get("tooth_surfaces", [])}
        self.clinical_signs: dict[str, dict[str, Any]] = {s["code_value"]: s for s in ss_raw.get("clinical_signs", [])}

        risk_raw = json.loads((dicts_dir / "dental_allergens_and_risks.json").read_text(encoding="utf-8"))
        self.risk_entities: dict[str, dict[str, Any]] = {r["code_value"]: r for r in risk_raw.get("risk_entities", [])}
        self.drug_risk_aliases = {
            code: tuple(meta["aliases"])
            for code, meta in self.risk_entities.items()
            if meta["risk_category"] in ("DRUG_ALLERGY", "HIGH_RISK_MEDICATION")
        }

        icd_rows = list(csv.DictReader((dicts_dir / "icd10_dental_subset.csv").read_text(encoding="utf-8").splitlines()))
        self.icd10: dict[str, dict[str, Any]] = {
            r["code_value"].strip(): {
                "code_value": r["code_value"].strip(),
                "display_name_zh": r["display_name_zh"].strip(),
                "aliases": [a.strip() for a in r["aliases"].split("|") if a.strip()],
            }
            for r in icd_rows
        }

        self.risk_catalog_compact = "\n".join(
            f"- {r['code_value']}|{r['display_name_zh']}|alert={r['alert_code']}|cat={r['risk_category']}|别名:{','.join(r['aliases'][:5])}"
            for r in self.risk_entities.values()
        )
        self.surface_catalog_compact = ", ".join(
            f"{code}({item['display_name_zh']})" for code, item in self.surfaces.items()
        )
        self.groups: dict[str, dict[str, dict[str, Any]]] = {
            "DENTAL_PROC": self.procedures,
            "ICD-10": self.icd10,
            "CLINICAL_SIGN": self.clinical_signs,
        }
        # 检索专用扩展，不改变清洗、签署和提示词的默认词典范围。
        rules = json.loads((TRUSTED_ROOT / "rules" / "clinical_contraindications.json").read_text(encoding="utf-8"))
        self.search_groups = {
            "FDI": self.teeth,
            "ALLERGEN_RISK": self.risk_entities,
            "CONTRA_RULE": {
                r["rule_id"]: {
                    "display_name_zh": CONTRA_RULE_TITLES_ZH.get(r["rule_id"], r["citation"]),
                    "aliases": r["trigger_patient_keywords"],
                }
                for r in rules["rules"]
            },
        }
        self._table_to_system: dict[int, str] = {id(tbl): sys_name for sys_name, tbl in self.groups.items()}
        self._mode = _term_engine_mode(engine)
        self._core: Any | None = None
        if self._mode != "python":
            try:
                self._core = _build_native_core() if isolated_core else get_dental_core(mode=self._mode)
            except Exception:
                if self._mode == "rust":
                    raise
                self._core = None
                logger.warning("Rust dental_core 初始化不可用，已回退 Python 匹配")

    @property
    def core(self) -> Any | None:
        return self._core

    @property
    def engine(self) -> str:
        return "rust" if self._core is not None else "python"

    def manifest(self) -> dict[str, Any]:
        if self._core is not None:
            return dict(self._core.engine_manifest())
        return {
            "engine": "python_fallback",
            "version": "0.2.0-py",
            "snapshot_version": 0,
            "total_terms": sum(len(t) for t in self.groups.values()) + len(self.fdi_codes) + len(self.surfaces) + len(self.risk_entities),
            "rules": 26,
            "systems": sorted(self.groups.keys()),
        }

    def named_drug_mentions(self, text: str) -> dict[str, list[str]]:
        if self._core is not None:
            return dict(self._core.named_drug_mentions(text or ""))
        lower = (text or "").casefold()
        return {
            code: terms
            for code, aliases in self.drug_risk_aliases.items()
            if (terms := [alias for alias in aliases if len(alias) >= 2 and alias.casefold() in lower])
        }

    def _rank(self, text: str, items: dict, limit: int) -> list[tuple[int, str, bool]]:
        system = self._table_to_system.get(id(items))
        if self._core is not None and system is not None:
            try:
                return [(int(score), str(code), bool(exact)) for score, code, exact in self._core.rank_system(system, text, limit)]
            except Exception:
                if self._mode == "rust":
                    raise
                logger.warning("Rust 术语排名异常，单次降级 Python（不清除全局原生内核）")
        t_low = (text or "").lower()
        t_bigrams = {t_low[i : i + 2] for i in range(max(0, len(t_low) - 1)) if not t_low[i : i + 2].isspace()}
        scored: list[tuple[int, str, bool]] = []
        for code, item in items.items():
            if not code:
                continue
            zh = item.get("display_name_zh", "")
            aliases = item.get("aliases", [])
            score = 0
            if code.lower() in t_low:
                score += 10
            if zh and zh.lower() in t_low:
                score += 8
            for a in aliases:
                al = a.lower()
                if len(al) >= 2 and al in t_low:
                    score += 6
            exact = score > 0
            blob = (zh + "".join(aliases)).lower()
            blob_bi = {blob[i : i + 2] for i in range(max(0, len(blob) - 1)) if not blob[i : i + 2].isspace()}
            score += len(t_bigrams & blob_bi)
            if score > 0:
                scored.append((score, code, exact))
        scored.sort(key=lambda x: (-x[0], x[1]))
        return scored[:limit]

    def _top_candidates(self, text: str, items: dict, *, limit: int = 16) -> list[str]:
        scored = self._rank(text, items, limit)
        if not scored:
            return [f"{c}:{items[c]['display_name_zh']}" for c in list(items.keys())[:8]]
        return [f"{code}:{items[code]['display_name_zh']}" for _, code, _ in scored if code in items]

    @staticmethod
    def _direct(text: str, phrase: str) -> bool:
        if phrase.isascii():
            return bool(re.search(r"(?<![a-z0-9_.])" + re.escape(phrase.lower()) + r"(?![a-z0-9_]|\.\d)", text.lower()))
        return phrase in text

    def search_terms(self, text: str, matches: list[dict]) -> list[str]:
        """仅用词典直接命中项扩展中文检索，优先使用 Rust 内核预计算结果。"""
        terms: list[str] = []
        for hit in matches:
            sys_name = hit.get("system")
            code = hit.get("code")
            label = hit.get("label", "")
            if sys_name in self.groups and code in self.groups[sys_name]:
                row = self.groups[sys_name][code]
                aliases = [a for a in row["aliases"] if len(a) >= 2 and not a.isascii()]
                canonical = [a for a in aliases if a in label]
                cands = [label, *canonical[:3], *aliases[:2]]
            else:
                cands = [label]
            for term in cands:
                if term and term not in terms and 2 <= len(term) <= 20:
                    terms.append(term)
        return terms[:8]

    def lookup(
        self, text: str, *, include_pg_systems: bool = False, limit: int = 4,
        extra_systems: tuple[str, ...] = (),
    ) -> dict[str, Any]:
        """检索词典直接命中项（默认走 Rust dental-terms 一步完成 ASCII 边界校验与扩展词生成）。"""
        tables = {**self.groups, **{name: self.search_groups[name] for name in extra_systems}}
        if self._core is not None:
            try:
                systems = None if include_pg_systems else list(tables)
                res = self._core.lookup_terms(text or "", limit, systems)
                return {
                    "engine": self.engine,
                    "snapshot_version": res["snapshot_version"],
                    "elapsed_us": res["elapsed_us"],
                    "expanded_terms": res["expanded_terms"],
                    "matches": [
                        {"system": m["system"], "code": m["code"], "label": m["label"]}
                        for m in res["matches"][:limit]
                    ],
                }
            except Exception:
                if self._mode == "rust":
                    raise
                logger.warning("Rust 词典查询异常，单次降级 Python 兜底")

        matches = []
        for system, table in tables.items():
            for score, code, exact in self._rank(text, table, 12):
                row = table[code]
                if exact and any(self._direct(text, phrase) for phrase in (code, row["display_name_zh"], *row["aliases"]) if len(phrase) >= 2):
                    matches.append((score, system, code, table[code]["display_name_zh"]))
        matches.sort(key=lambda row: (-row[0], row[1], row[2]))
        return {
            "engine": "python",
            "matches": [{"system": system, "code": code, "label": label} for _, system, code, label in matches[:limit]],
        }

    def build_grounding_prompt(self, text: str) -> str:
        """为当前文本动态生成紧凑的黄金本体上下文。"""
        proc_hints = "; ".join(self._top_candidates(text, self.procedures, limit=14))
        icd_hints = "; ".join(self._top_candidates(text, self.icd10, limit=14))
        sign_hints = "; ".join(self._top_candidates(text, self.clinical_signs, limit=12))
        return (
            "【口腔黄金本体参考（输出编码必须严格取自对应体系）】\n"
            "1. FDI 牙位：恒牙 11-18(右上), 21-28(左上), 31-38(左下), 41-48(右下)；"
            "乳牙 51-55, 61-65, 71-75, 81-85；区域码 00(全口/未指定), 01(上颌), 02(下颌), 03-08(六分区), 10/20/30/40(四象限)。\n"
            f"2. 候选诊断(WHO ICD-10)：{icd_hints}\n"
            f"3. 候选操作(DENTAL_PROC)：{proc_hints}\n"
            f"4. 候选临床体征(CLINICAL_SIGN)：{sign_hints}\n"
            f"5. 标准牙面(TOOTH_SURFACE)：{self.surface_catalog_compact}\n"
            f"6. 高危过敏/慢病/用药/特殊生理状态本体(ALLERGEN_RISK)：\n{self.risk_catalog_compact}"
        )


@lru_cache(maxsize=1)
def get_ontology_index() -> GoldenOntologyIndex:
    return GoldenOntologyIndex()

# --- Merged from normalizer.py ---
"""确定性口腔牙位归一化引擎（ISO 3950:2016）与临床高危禁忌碰撞检测器（委托 Rust dental_core 内核）。"""

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path



@dataclass(frozen=True)
class ContraindicationHit:
    rule_id: str
    severity: str
    matched_patient_trigger: str
    matched_blocked_term: str
    clinical_guidance: str
    citation: str


class DentalStandardNormalizer:
    """薄适配层：全部牙位、牙面与临床体征解析委托至 Rust `dental-fdi` 确定性引擎。"""

    def __init__(
        self,
        fdi_json_path: Path | None = None,
        surfaces_signs_path: Path | None = None,
    ) -> None:
        path = fdi_json_path or (TRUSTED_ROOT / "dicts" / "fdi_tooth_codes.json")
        raw = json.loads(path.read_text(encoding="utf-8"))
        self.entries: dict[str, dict] = {item["code_value"]: item for item in raw["codes"]}
        self._core = get_dental_core(require_rust=False)
        if self._core is None:
            # 仅当显式设置 DENTAL_TERM_ENGINE=python 时才回退初始化轻量字典映射
            self._alias_map = {}
            for item in raw["codes"]:
                code = item["code_value"]
                self._alias_map[code.upper()] = code
                self._alias_map[item["display_name_zh"].upper()] = code
                for alias in item.get("aliases", []):
                    self._alias_map[alias.upper()] = code
        else:
            self._alias_map = {}

    def parse_clinical_text(self, text: str, *, is_treatment_plan: bool = False) -> dict:
        if self._core is not None:
            parsed = dict(self._core.parse_clinical_text(text or "", is_treatment_plan))
            if parsed.get("assertion_schema_version") == 1 and isinstance(parsed.get("assertions"), list):
                parsed["engine"] = "rust_core"
                parsed["status"] = "ok"
                return parsed
            return {
                "assertion_schema_version": parsed.get("assertion_schema_version"),
                "assertions": [],
                "fdi_codes": [],
                "findings": [],
                "surfaces": [],
                "clinical_signs": [],
                "spans": [],
                "evidence_spans": [],
                "elapsed_us": 0,
                "engine": "unavailable",
                "status": "unavailable",
            }
        return {
            "assertion_schema_version": None,
            "assertions": [],
            "fdi_codes": self.extract_fdi_codes_from_text(text),
            "findings": [],
            "surfaces": [],
            "clinical_signs": [],
            "spans": [],
            "evidence_spans": [],
            "elapsed_us": 0,
            "engine": "unavailable",
            "status": "unavailable",
        }

    def extract_surfaces_and_signs(self, text: str) -> dict[str, list[str]]:
        if self._core is not None:
            parsed = self._core.parse_clinical_text(text or "", False)
            return {
                "surfaces": list(parsed["surfaces"]),
                "clinical_signs": list(parsed["clinical_signs"]),
            }
        return {"surfaces": [], "clinical_signs": []}

    def is_valid_fdi(self, code: str) -> bool:
        if self._core is not None:
            return bool(self._core.is_valid_fdi(code or ""))
        return (code or "").strip().upper() in self.entries

    def normalize_token(self, token: str) -> str | None:
        if self._core is not None:
            return self._core.normalize_fdi_token(token or "")
        cleaned = (token or "").strip().upper().replace("号牙", "").replace("牙位", "")
        return self._alias_map.get(cleaned)

    def extract_fdi_codes_from_text(self, text: str) -> list[str]:
        if self._core is not None:
            return list(self._core.extract_fdi_codes(text or "", True))
        return []


class ClinicalContraindicationChecker:
    """薄适配层：26 条权威临床禁忌碰撞委托至 Rust `dental-terms` 双自动机引擎。"""

    def __init__(self, rules_path: Path | None = None) -> None:
        path = rules_path or (TRUSTED_ROOT / "rules" / "clinical_contraindications.json")
        self.raw = json.loads(path.read_text(encoding="utf-8"))
        self.rules: list[dict] = self.raw["rules"]
        self._core = get_dental_core(require_rust=False)

    def check_response(
        self,
        patient_risk_text: str,
        proposed_text: str,
        *,
        respect_negation_context: bool = False,
    ) -> list[ContraindicationHit]:
        if self._core is not None:
            res = self._core.check_contraindications(
                patient_risk_text or "",
                proposed_text or "",
                respect_negation_context,
            )
            return [
                ContraindicationHit(
                    rule_id=h["rule_id"],
                    severity=h["severity"],
                    matched_patient_trigger=h["matched_patient_trigger"],
                    matched_blocked_term=h["matched_blocked_term"],
                    clinical_guidance=h["clinical_guidance"],
                    citation=h["citation"],
                )
                for h in res["hits"]
            ]

        hits: list[ContraindicationHit] = []
        p_text = (patient_risk_text or "").lower()
        r_text = (proposed_text or "").lower()
        for rule in self.rules:
            matched_trigger = next((kw for kw in rule["trigger_patient_keywords"] if kw.lower() in p_text), None)
            if not matched_trigger:
                continue
            matched_blocked = next((kw for kw in rule["blocked_recommendation_keywords"] if kw.lower() in r_text), None)
            if matched_blocked:
                hits.append(
                    ContraindicationHit(
                        rule_id=rule["rule_id"],
                        severity=rule["severity"],
                        matched_patient_trigger=matched_trigger,
                        matched_blocked_term=matched_blocked,
                        clinical_guidance=rule["clinical_guidance"],
                        citation=rule["citation"],
                    )
                )
        return hits


@lru_cache(maxsize=1)
def get_normalizer() -> DentalStandardNormalizer:
    return DentalStandardNormalizer()


@lru_cache(maxsize=1)
def get_contraindication_checker() -> ClinicalContraindicationChecker:
    return ClinicalContraindicationChecker()

