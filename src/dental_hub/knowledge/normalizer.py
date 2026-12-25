"""确定性口腔牙位归一化引擎（ISO 3950:2016）与临床高危禁忌碰撞检测器（委托 Rust dental_core 内核）。"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import json
from pathlib import Path

from dental_hub.knowledge.manifest import TRUSTED_ROOT
from dental_hub.knowledge.terminology import get_dental_core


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
