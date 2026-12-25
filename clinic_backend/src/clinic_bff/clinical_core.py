"""诊所 BFF 统一临床确定性内核封装（直连独立原生包 dental_core.DentalCoreEngine，严禁跨包导入 dental_hub）。

职责（任务 2）：
- 严格校验原生扩展的 `assertion_schema_version == 1` 与 `assertions` 列表；
- 将原生语义断言确定性分流至：
  * `findings`（仅限患者本人、肯定、当前/已完成、无冲突的临床发现/已执行修复）；
  * `plan_items`（未来/治疗计划项，绝不混入现症）；
  * `negated_conditions`（局部否定，含牙号与被否定状态，禁止用局部否定清空同牙其他有效状态）；
  * `explicit_healthy_fdi`（明确整牙健康集合，绝不由局部否定填充）；
  * `negated_fdi`（仅用于展示兼容，排除已有有效现症的牙位，且不包含纯咨询/未知）；
  * `unresolved`（纯咨询、不确定、他人表述、同牙冲突、无可靠语义的留证条目）；
- 原生内核不可用或缺失新字段版本时立即停止新语义推断并返回 `status='unavailable'`，绝不回退宽泛正则。
"""

from __future__ import annotations

import hashlib
import logging
import os
from pathlib import Path
import threading
from typing import Any

logger = logging.getLogger(__name__)

EXPECTED_ASSERTION_SCHEMA_VERSION = 1

_ENGINE_LOCK = threading.Lock()
_ENGINE_INSTANCE: Any = None
_ENGINE_ASSETS_DIGEST: str | None = None
_STARTUP_REPORT: dict[str, Any] | None = None


def resolve_clinical_assets() -> tuple[Path, Path]:
    """定位与中台、Worker 同源的黄金词典与禁忌规则目录（不导入 dental_hub）。"""
    env_dicts = os.environ.get("DENTAL_CORE_DICTS_DIR", "").strip()
    env_rules = os.environ.get("DENTAL_CORE_RULES_PATH", "").strip()
    if env_dicts and env_rules:
        d_path, r_path = Path(env_dicts), Path(env_rules)
        if d_path.is_dir() and r_path.is_file():
            return d_path, r_path

    candidates = [
        Path("/app/trusted_sources"),
        Path(__file__).resolve().parents[3] / "trusted_sources",
        Path.cwd() / "trusted_sources",
    ]
    for base in candidates:
        d_path = base / "dicts"
        r_path = base / "rules" / "clinical_contraindications.json"
        if d_path.is_dir() and r_path.is_file():
            return d_path, r_path

    raise FileNotFoundError(
        "未找到同源口腔规则与词典目录 trusted_sources/{dicts,rules/clinical_contraindications.json}，"
        "请确认镜像已打包或设置 DENTAL_CORE_DICTS_DIR / DENTAL_CORE_RULES_PATH"
    )


def compute_assets_digest(dicts_dir: Path, rules_path: Path) -> str:
    """计算 FDI 词典与禁忌规则的联合 SHA-256 摘要，用于核对中台/Worker/BFF 三进程规则同源。"""
    h = hashlib.sha256()
    for path in (
        dicts_dir / "fdi_tooth_codes.json",
        dicts_dir / "tooth_surfaces_and_signs.json",
        rules_path,
    ):
        if path.is_file():
            h.update(path.name.encode("utf-8"))
            h.update(path.read_bytes())
    return h.hexdigest()[:16]


def get_clinical_core():
    """进程内单例初始化 DentalCoreEngine，避免重复加载词典与正则自动机。"""
    global _ENGINE_INSTANCE, _ENGINE_ASSETS_DIGEST
    if _ENGINE_INSTANCE is not None:
        return _ENGINE_INSTANCE
    with _ENGINE_LOCK:
        if _ENGINE_INSTANCE is not None:
            return _ENGINE_INSTANCE
        import dental_core

        dicts_dir, rules_path = resolve_clinical_assets()
        _ENGINE_INSTANCE = dental_core.DentalCoreEngine(str(dicts_dir), str(rules_path))
        _ENGINE_ASSETS_DIGEST = compute_assets_digest(dicts_dir, rules_path)
        return _ENGINE_INSTANCE


def get_assets_digest() -> str | None:
    if _ENGINE_ASSETS_DIGEST is not None:
        return _ENGINE_ASSETS_DIGEST
    try:
        d, r = resolve_clinical_assets()
        return compute_assets_digest(d, r)
    except Exception:
        return None


def _empty_result(*, status: str, engine: str, error: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "assertion_schema_version": EXPECTED_ASSERTION_SCHEMA_VERSION if status == "ok" else None,
        "assertions": [],
        "findings": {},
        "plan_items": [],
        "negated_conditions": [],
        "explicit_healthy_fdi": [],
        "negated_fdi": [],
        "unresolved": [],
        "fdi_codes": [],
        "engine": engine,
        "version": None,
        "assets_digest": get_assets_digest(),
        "status": status,
        "elapsed_us": 0,
    }
    if error is not None:
        out["error"] = error
    return out


def parse_findings(
    text: str,
    *,
    is_treatment_plan: bool = False,
    source: str = "PATIENT_REPORTED",
) -> dict[str, Any]:
    """
    通过 DentalCoreEngine 语义断言层（Schema v1）确定性解析并分流临床文本：
    - 严禁把他人表述、局部否定、未来计划、不确定猜测或纯咨询转为现症 findings；
    - 局部否定仅进入 negated_conditions（不清空同牙已有充填/修复，不推断整牙健康）；
    - 原生内核不可用或缺少新断言字段版本时直接返回 status='unavailable' 与空建议，绝不回退正则。
    """
    if not text or not text.strip():
        return _empty_result(status="ok", engine="rust_core")

    try:
        engine = get_clinical_core()
        manifest = engine.engine_manifest() if hasattr(engine, "engine_manifest") else {}
        signed_exam = source in {"DOCTOR_NOTE", "TOOTH_CHART"} and not is_treatment_plan
        source_text = engine.signed_exam_text(text) if signed_exam else text
        parsed = engine.parse_clinical_text(source_text, bool(is_treatment_plan))
    except Exception as exc:
        logger.error(
            "诊所临床原生解析引擎不可用，已停止生成自动牙位建议（保留原文证据与手动录入）error=%s",
            f"{type(exc).__name__}: {exc}",
        )
        return _empty_result(
            status="unavailable",
            engine="unavailable",
            error=f"{type(exc).__name__}: {exc}",
        )

    schema_ver = parsed.get("assertion_schema_version")
    raw_assertions = parsed.get("assertions")
    if schema_ver != EXPECTED_ASSERTION_SCHEMA_VERSION or not isinstance(raw_assertions, list):
        err = f"原生断言字段版本缺失或不匹配: schema_version={schema_ver!r}"
        logger.error("诊所临床原生解析契约缺失，已停止新语义推断：%s", err)
        return _empty_result(status="unavailable", engine="unavailable", error=err)

    active_candidates: dict[str, list[dict[str, Any]]] = {}
    conflicted_fdis: set[str] = set()
    plan_items: list[dict[str, Any]] = []
    negated_conditions: list[dict[str, Any]] = []
    explicit_healthy_set: set[str] = set()
    unresolved: list[dict[str, Any]] = []

    for item in raw_assertions:
        fdi = str(item.get("fdi_code") or "").strip() or None
        cond = item.get("condition")
        subject = str(item.get("subject") or "UNKNOWN")
        polarity = str(item.get("polarity") or "UNCERTAIN")
        temporality = str(item.get("temporality") or "UNKNOWN")
        intent = str(item.get("intent") or "UNKNOWN")
        excerpt = str(item.get("clause_excerpt") or "").strip()
        start_byte = int(item.get("start_byte") or 0)
        end_byte = int(item.get("end_byte") or 0)
        conflict_reason = item.get("conflict_reason")

        if conflict_reason:
            if fdi:
                conflicted_fdis.add(fdi)
            unresolved.append(
                {
                    "fdi": fdi,
                    "condition": cond,
                    "subject": subject,
                    "polarity": polarity,
                    "temporality": temporality,
                    "intent": intent,
                    "reason": "CONFLICTING_ASSERTIONS",
                    "detail": str(conflict_reason),
                    "clause_excerpt": excerpt[:160],
                    "start_byte": start_byte,
                    "end_byte": end_byte,
                }
            )
            continue

        # 1. 他人/家属表述：仅留证归入 unresolved，绝不进入患者现症、计划或健康集
        if subject != "PATIENT":
            unresolved.append(
                {
                    "fdi": fdi,
                    "condition": cond,
                    "subject": subject,
                    "polarity": polarity,
                    "temporality": temporality,
                    "intent": intent,
                    "reason": "OTHER_SUBJECT",
                    "clause_excerpt": excerpt[:160],
                    "start_byte": start_byte,
                    "end_byte": end_byte,
                }
            )
            continue

        # 2. 纯咨询/问价
        if intent == "QUESTION":
            unresolved.append(
                {
                    "fdi": fdi,
                    "condition": None,
                    "subject": subject,
                    "polarity": polarity,
                    "temporality": temporality,
                    "intent": intent,
                    "reason": "QUESTION",
                    "clause_excerpt": excerpt[:160],
                    "start_byte": start_byte,
                    "end_byte": end_byte,
                }
            )
            continue

        # 3. 明确整牙健康（仅 EXPLICIT_HEALTHY）
        if polarity == "AFFIRMED" and intent == "EXPLICIT_HEALTHY" and fdi:
            if temporality in ("CURRENT", "COMPLETED"):
                explicit_healthy_set.add(fdi)
            continue

        # 4. 局部否定（仅记录被否定条件，绝不推断整牙健康，绝不清空同牙已有修复）
        if polarity == "NEGATED":
            if fdi and cond and cond != "HEALTHY":
                neg_entry = {
                    "fdi": fdi,
                    "condition": str(cond),
                    "temporality": temporality,
                    "intent": intent,
                    "clause_excerpt": excerpt[:160],
                    "start_byte": start_byte,
                    "end_byte": end_byte,
                    "source": source,
                }
                if not any(n["fdi"] == fdi and n["condition"] == str(cond) for n in negated_conditions):
                    negated_conditions.append(neg_entry)
            else:
                unresolved.append(
                    {
                        "fdi": fdi,
                        "condition": cond,
                        "subject": subject,
                        "polarity": polarity,
                        "temporality": temporality,
                        "intent": intent,
                        "reason": "NEGATED_UNSPECIFIED",
                        "clause_excerpt": excerpt[:160],
                        "start_byte": start_byte,
                        "end_byte": end_byte,
                    }
                )
            continue

        # 5. 不确定表述（可能/疑似）
        if polarity == "UNCERTAIN":
            unresolved.append(
                {
                    "fdi": fdi,
                    "condition": cond,
                    "subject": subject,
                    "polarity": polarity,
                    "temporality": temporality,
                    "intent": intent,
                    "reason": "UNCERTAIN",
                    "clause_excerpt": excerpt[:160],
                    "start_byte": start_byte,
                    "end_byte": end_byte,
                }
            )
            continue

        # 6. 未来治疗计划（严禁混入现症 findings）
        if temporality == "PLANNED" or is_treatment_plan:
            if fdi:
                plan_items.append(
                    {
                        "fdi": fdi,
                        "condition": str(cond) if cond else "PLAN",
                        "note": excerpt[:120],
                        "clause_excerpt": excerpt[:160],
                        "source": source,
                        "is_plan_only": True,
                        "start_byte": start_byte,
                        "end_byte": end_byte,
                    }
                )
            continue

        # 7. 既往历史孤立症状（如“上次是36号牙疼”）不直接作为当前确诊现症
        if temporality == "HISTORICAL":
            unresolved.append(
                {
                    "fdi": fdi,
                    "condition": cond,
                    "subject": subject,
                    "polarity": polarity,
                    "temporality": temporality,
                    "intent": intent,
                    "reason": "HISTORICAL_ONLY",
                    "clause_excerpt": excerpt[:160],
                    "start_byte": start_byte,
                    "end_byte": end_byte,
                }
            )
            continue

        # 8. 与中台保持相同的确诊门槛，不能凭一个项目名判定已完成操作。
        if signed_exam and (cond == "SUSPECTED" or (intent == "PROCEDURE" and temporality != "COMPLETED")):
            continue
        if (
            fdi
            and cond
            and cond != "HEALTHY"
            and polarity == "AFFIRMED"
            and temporality in ("CURRENT", "COMPLETED")
            and intent in ("FINDING", "PROCEDURE")
        ):
            active_candidates.setdefault(fdi, []).append(
                {
                    "fdi": fdi,
                    "condition": str(cond),
                    "note": excerpt[:120],
                    "clause_excerpt": excerpt[:160],
                    "source": source,
                    "temporality": temporality,
                    "intent": intent,
                    "is_plan_only": False,
                    "is_negated": False,
                    "start_byte": start_byte,
                    "end_byte": end_byte,
                }
            )

    # 聚合无冲突现症：同牙有已完成态优先于先前的未治病灶
    findings: dict[str, dict[str, Any]] = {}
    for fdi, cand_list in active_candidates.items():
        if fdi in conflicted_fdis:
            continue
        completed = [c for c in cand_list if c["temporality"] == "COMPLETED"]
        findings[fdi] = completed[-1] if completed else cand_list[-1]

    # 冲突牙位亦不进入 explicit_healthy_fdi
    explicit_healthy_fdi = sorted(explicit_healthy_set - conflicted_fdis - set(findings.keys()))

    # 兼容展示用 negated_fdi：包含 explicit_healthy_fdi 及无有效现症的局部否定牙位（不含纯咨询与已有充填的牙位）
    negated_fdi_set = set(explicit_healthy_fdi)
    for nc in negated_conditions:
        if nc["fdi"] not in findings and nc["fdi"] not in conflicted_fdis:
            negated_fdi_set.add(nc["fdi"])
    negated_fdi = sorted(negated_fdi_set)

    return {
        "assertion_schema_version": schema_ver,
        "assertions": raw_assertions,
        "findings": findings,
        "plan_items": plan_items,
        "negated_conditions": negated_conditions,
        "explicit_healthy_fdi": explicit_healthy_fdi,
        "negated_fdi": negated_fdi,
        "unresolved": unresolved,
        "fdi_codes": list(parsed.get("fdi_codes") or []),
        "engine": str(manifest.get("engine") or "rust_core"),
        "version": str(manifest.get("version") or "0.2.0"),
        "rules_count": int(manifest.get("rules") or 0),
        "assets_digest": get_assets_digest(),
        "status": "ok",
        "elapsed_us": int(parsed.get("elapsed_us") or 0),
    }


def desensitize_text_strict(
    text: str,
    *,
    known_names: list[str] | None = None,
    known_addrs: list[str] | None = None,
) -> dict[str, Any]:
    """严格模式隐私脱敏：原生校验失败时直接抛出异常，严禁向外部模型发送未脱敏原文。"""
    engine = get_clinical_core()
    return engine.desensitize_text(text, known_names or [], known_addrs or [])


def verify_clinical_core_startup(*, raise_on_failure: bool = True) -> dict[str, Any]:
    """启动期真实样本自检：验证 Schema v1、防噪、缺牙、局部否定、混合充填、家属隔离、计划隔离与隐私脱敏。"""
    global _STARTUP_REPORT
    checks: dict[str, bool] = {}
    error_detail: str | None = None
    manifest: dict[str, Any] = {}

    try:
        engine = get_clinical_core()
        manifest = engine.engine_manifest()

        checks["assertion_schema_v1"] = manifest.get("assertion_schema_version") == EXPECTED_ASSERTION_SCHEMA_VERSION

        c_price = parse_findings("报价38元要补牙", source="STARTUP_CHECK")
        checks["noise_price_zero_fdi"] = c_price["status"] == "ok" and c_price["findings"] == {} and c_price["fdi_codes"] == []

        c_date = parse_findings("12月18日补牙", source="STARTUP_CHECK")
        checks["noise_date_zero_fdi"] = c_date["status"] == "ok" and c_date["findings"] == {} and c_date["fdi_codes"] == []

        c_missing = parse_findings("36号牙缺牙", source="STARTUP_CHECK")
        checks["missing_tooth_36"] = (
            c_missing["status"] == "ok"
            and "36" in c_missing["findings"]
            and c_missing["findings"]["36"]["condition"] == "MISSING"
        )

        c_neg = parse_findings("47未见龋坏", source="STARTUP_CHECK")
        checks["negated_47_healthy"] = (
            c_neg["status"] == "ok"
            and "47" not in c_neg["findings"]
            and "47" in c_neg["negated_fdi"]
            and c_neg["explicit_healthy_fdi"] == []
        )

        c_not_ext = parse_findings("36号牙尚未拔除", source="STARTUP_CHECK")
        checks["not_extracted_36_no_missing"] = (
            c_not_ext["status"] == "ok"
            and c_not_ext["findings"] == {}
            and c_not_ext["explicit_healthy_fdi"] == []
            and any(n["fdi"] == "36" and n["condition"] == "MISSING" for n in c_not_ext["negated_conditions"])
        )

        c_mixed = parse_findings("36号牙未见龋坏，36号牙已充填", source="STARTUP_CHECK")
        checks["mixed_negation_preserves_filling"] = (
            c_mixed["status"] == "ok"
            and c_mixed["findings"].get("36", {}).get("condition") == "FILLING"
            and c_mixed["explicit_healthy_fdi"] == []
        )

        c_plan = parse_findings("计划48拔除", source="STARTUP_CHECK")
        checks["plan_48_not_missing"] = (
            c_plan["status"] == "ok"
            and "48" not in c_plan["findings"]
            and any(item["fdi"] == "48" and item["is_plan_only"] for item in c_plan["plan_items"])
        )

        c_family = parse_findings("我妈妈36号牙缺失，我自己没有缺牙", source="STARTUP_CHECK")
        checks["family_other_subject_isolated"] = (
            c_family["status"] == "ok" and c_family["findings"] == {}
        )

        priv = desensitize_text_strict("患者张某联系手机13800138000", known_names=["张某"])
        cleaned = str(priv.get("cleaned_text") or "")
        checks["privacy_phone_redacted"] = "13800138000" not in cleaned and "张某" not in cleaned
    except Exception as exc:
        error_detail = f"{type(exc).__name__}: {exc}"

    ok = bool(checks) and all(checks.values()) and error_detail is None
    report = {
        "ok": ok,
        "engine": str(manifest.get("engine") or "unavailable"),
        "version": manifest.get("version"),
        "assertion_schema_version": manifest.get("assertion_schema_version"),
        "rules_count": manifest.get("rules"),
        "assets_digest": get_assets_digest(),
        "checks": checks,
        "error": error_detail,
    }
    _STARTUP_REPORT = report
    if not ok and raise_on_failure:
        raise RuntimeError(f"诊所临床原生内核启动自检失败: {report}")
    return report


def last_startup_report() -> dict[str, Any] | None:
    return _STARTUP_REPORT
