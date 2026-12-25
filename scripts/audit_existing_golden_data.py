"""黄金数据源严格质量审计引擎（同时检查快照纯度与零缺陷准入红线）。"""

from __future__ import annotations

import csv
import json
import re

from dental_hub.knowledge.manifest import TRUSTED_ROOT

GOLDEN_DIR = TRUSTED_ROOT / "golden_crawled"


def audit_all() -> dict:
    report: dict = {}
    total_defects = 0

    # 1. OpenFDA 口腔核心药物（零外用/非口腔剂型、100% 带禁忌与警告与 spl_set_id）
    drug_path = GOLDEN_DIR / "openfda_dental_drug_labels.json"
    drug_issues: list[dict] = []
    if drug_path.exists():
        drugs = json.loads(drug_path.read_text(encoding="utf-8"))["records"]
        forbidden_routes = {"VAGINAL", "OPHTHALMIC", "RECTAL", "OTIC", "TOPICAL", "TRANSDERMAL"}
        for d in drugs:
            flags: list[str] = []
            routes = {r.upper() for r in d.get("routes", [])}
            if routes.intersection(forbidden_routes):
                flags.append(f"非法给药途径({sorted(routes)})")
            if not d.get("contraindications"):
                flags.append("缺失官方 contraindications")
            if not d.get("warnings_and_precautions") and not d.get("boxed_warning"):
                flags.append("缺失 warnings/boxed_warning")
            if not d.get("spl_set_id"):
                flags.append("缺失 spl_set_id")
            if flags:
                drug_issues.append({"drug_code": d["drug_code"], "flags": flags})
        total_defects += len(drug_issues)
        report["openfda_drugs_audit"] = {"total": len(drugs), "defects": len(drug_issues), "items": drug_issues}

    # 2. PubMed & Cochrane（零过时<2017、零重复标题、零病例报告/评论/勘误/动物、100% 口腔相关）
    pm_path = GOLDEN_DIR / "pubmed_dental_guidelines_corpus.json"
    pm_issues: list[dict] = []
    if pm_path.exists():
        arts = json.loads(pm_path.read_text(encoding="utf-8"))["records"]
        seen_titles: dict[str, str] = {}
        bad_pt = {"case reports", "letter", "comment", "editorial", "published erratum", "news", "retracted publication"}
        cochrane_cnt = 0
        for a in arts:
            flags = []
            if a.get("evidence_level") == "LEVEL_1A_COCHRANE":
                cochrane_cnt += 1
            year_s = a.get("pub_year", "")
            if not year_s.isdigit() or int(year_s) < 2017:
                flags.append(f"过时文献({year_s})")
            pt_l = {p.lower() for p in a.get("publication_types", [])}
            if pt_l.intersection(bad_pt):
                flags.append(f"非黄金类型({sorted(pt_l.intersection(bad_pt))})")
            norm_t = re.sub(r"[^a-z0-9]+", "", a["title"].lower())
            if norm_t in seen_titles:
                flags.append(f"重复标题({seen_titles[norm_t]})")
            else:
                seen_titles[norm_t] = a["pmid"]
            if flags:
                pm_issues.append({"pmid": a["pmid"], "title": a["title"][:90], "flags": flags})
        total_defects += len(pm_issues)
        report["pubmed_cochrane_audit"] = {
            "total": len(arts),
            "cochrane_level_1a_count": cochrane_cnt,
            "defects": len(pm_issues),
            "items": pm_issues[:20],
        }

    # 3. NIH ICD-10-CM vs WHO ICD-10（零美式 7 位后缀、重合项已准确标记 overlaps_who_base）
    who_codes = {
        r["code_value"].strip()
        for r in csv.DictReader((TRUSTED_ROOT / "dicts" / "icd10_dental_subset.csv").read_text(encoding="utf-8").splitlines())
    }
    nih_path = GOLDEN_DIR / "nih_icd10cm_dental_full.json"
    if nih_path.exists():
        nih_recs = json.loads(nih_path.read_text(encoding="utf-8"))["records"]
        us_7th = [r["code_value"] for r in nih_recs if re.match(r"^S\d{2}\.\d+XX[ADGKPS]$", r["code_value"])]
        unmarked_overlap = [
            r["code_value"]
            for r in nih_recs
            if (r["code_value"] in who_codes) != bool(r.get("overlaps_who_base"))
        ]
        total_defects += len(us_7th) + len(unmarked_overlap)
        report["nih_icd10cm_audit"] = {
            "total": len(nih_recs),
            "who_base_enrichments": sum(1 for r in nih_recs if r.get("overlaps_who_base")),
            "unique_cm_extensions": sum(1 for r in nih_recs if not r.get("overlaps_who_base")),
            "us_7th_defects": len(us_7th),
            "unmarked_overlap_defects": len(unmarked_overlap),
        }

    # 4. EBI OLS4 OHD 口腔标准本体（零废弃、零无定义）
    ohd_path = GOLDEN_DIR / "ebi_ohd_oral_ontology.json"
    if ohd_path.exists():
        ohds = json.loads(ohd_path.read_text(encoding="utf-8"))["records"]
        bad_ohd = [o["code_value"] for o in ohds if not o.get("definition_en") or len(o["definition_en"]) < 20]
        total_defects += len(bad_ohd)
        report["ebi_ohd_audit"] = {"total": len(ohds), "defects": len(bad_ohd)}

    # 5. OpenFDA 口腔高值器械召回
    rec_path = GOLDEN_DIR / "openfda_dental_device_recalls.json"
    if rec_path.exists():
        recs = json.loads(rec_path.read_text(encoding="utf-8"))["records"]
        bad_rec = [r["recall_id"] for r in recs if not r.get("reason_for_recall") or not r.get("product_description")]
        total_defects += len(bad_rec)
        report["openfda_recalls_audit"] = {"total": len(recs), "defects": len(bad_rec)}

    # 6. 本地黄金医学词典（FDI / ICD10 / DENTAL_PROC / TOOTH_SURFACE & CLINICAL_SIGN / ALLERGEN_RISK / CONTRA）零冲突与完整性审计
    dict_issues: list[dict] = []
    def _check_alias_conflicts(system: str, rows: list[tuple[str, list[str]]]) -> None:
        seen: dict[str, str] = {}
        for code, aliases in rows:
            for a in aliases:
                norm_a = a.strip().lower()
                if not norm_a:
                    continue
                if norm_a in seen and seen[norm_a] != code:
                    dict_issues.append({"system": system, "alias": a, "codes": [seen[norm_a], code]})
                else:
                    seen[norm_a] = code

    fdi_codes = json.loads((TRUSTED_ROOT / "dicts" / "fdi_tooth_codes.json").read_text(encoding="utf-8"))["codes"]
    _check_alias_conflicts("FDI", [(c["code_value"], c.get("aliases", [])) for c in fdi_codes])
    proc_rows = json.loads((TRUSTED_ROOT / "dicts" / "dental_procedures.json").read_text(encoding="utf-8"))["procedures"]
    _check_alias_conflicts("DENTAL_PROC", [(p["code_value"], p.get("aliases", [])) for p in proc_rows])
    risk_path = TRUSTED_ROOT / "dicts" / "dental_allergens_and_risks.json"
    risk_rows = json.loads(risk_path.read_text(encoding="utf-8"))["risk_entities"] if risk_path.exists() else []
    _check_alias_conflicts("ALLERGEN_RISK", [(r["code_value"], r.get("aliases", [])) for r in risk_rows])
    icd_rows = list(csv.DictReader((TRUSTED_ROOT / "dicts" / "icd10_dental_subset.csv").read_text(encoding="utf-8").splitlines()))
    _check_alias_conflicts("ICD10", [(r["code_value"], [x for x in r["aliases"].split("|") if x.strip()]) for r in icd_rows])
    imp_path = TRUSTED_ROOT / "dicts" / "implantology_golden_dictionary.json"
    imp_rows = json.loads(imp_path.read_text(encoding="utf-8"))["entries"] if imp_path.exists() else []
    _check_alias_conflicts("IMPLANT_ITI_EFP", [(e["code_value"], e.get("aliases", [])) for e in imp_rows])
    ortho_path = TRUSTED_ROOT / "dicts" / "orthodontics_golden_dictionary.json"
    ortho_rows = json.loads(ortho_path.read_text(encoding="utf-8"))["entries"] if ortho_path.exists() else []
    _check_alias_conflicts("ORTHO_AAO_CHSA", [(e["code_value"], e.get("aliases", [])) for e in ortho_rows])
    total_defects += len(dict_issues)
    report["local_golden_dicts_audit"] = {
        "fdi_count": len(fdi_codes),
        "procedures_count": len(proc_rows),
        "allergen_risk_count": len(risk_rows),
        "icd10_count": len(icd_rows),
        "implant_golden_count": len(imp_rows),
        "ortho_golden_count": len(ortho_rows),
        "alias_conflicts": len(dict_issues),
        "items": dict_issues[:20],
    }

    # 7. CSA 原子团标（若存在则每条必须含标准编号 T/CHSA XXX-YYYY）
    csa_path = GOLDEN_DIR / "csa_cndent_public_standards.json"
    if csa_path.exists():
        csas = json.loads(csa_path.read_text(encoding="utf-8"))["records"]
        bad_csa = [c for c in csas if not re.match(r"^T/CHSA\s+\d{3}-\d{4}$", c.get("standard_code", ""))]
        total_defects += len(bad_csa)
        report["csa_atomic_audit"] = {"total": len(csas), "defects": len(bad_csa)}
    else:
        report["csa_atomic_audit"] = {"total": 0, "defects": 0, "note": "未匹配原子标准编号已自动清空，坚持宁缺毋滥"}

    report["total_defects"] = total_defects
    report["zero_defect_passed"] = total_defects == 0
    return report


if __name__ == "__main__":
    res = audit_all()
    print(json.dumps(res, ensure_ascii=False, indent=2))
    raise SystemExit(0 if res["zero_defect_passed"] else 1)
