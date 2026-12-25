"""黄金采集器 2（严审升级版）：OpenFDA 精准剂型口腔药典 + NIH RxNorm 编码 + 口腔器械分类 + 高风险器械召回。"""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any

from tools.crawlers.base import PoliteHttpClient, save_golden_snapshot

OPENFDA_DRUG_LABEL_API = "https://api.fda.gov/drug/label.json"
OPENFDA_DEVICE_CLASS_API = "https://api.fda.gov/device/classification.json"
OPENFDA_DEVICE_RECALL_API = "https://api.fda.gov/device/recall.json"
NIH_RXNORM_API = "https://rxnav.nlm.nih.gov/REST/rxcui.json"

# (英文通用名, 中文名, 口腔药物分类, 允许的FDA标准给药途径列表, 是否要求处方级SPL)
DENTAL_CORE_DRUGS: list[tuple[str, str, str, list[str], bool]] = [
    # 口腔抗菌药（口服/全身）
    ("amoxicillin", "阿莫西林", "ANTIBIOTIC_PENICILLIN", ["ORAL"], True),
    ("amoxicillin and clavulanate potassium", "阿莫西林克拉维酸钾", "ANTIBIOTIC_PENICILLIN", ["ORAL"], True),
    ("penicillin v potassium", "青霉素V钾", "ANTIBIOTIC_PENICILLIN", ["ORAL"], True),
    ("azithromycin", "阿奇霉素", "ANTIBIOTIC_MACROLIDE", ["ORAL"], True),
    ("clarithromycin", "克拉霉素", "ANTIBIOTIC_MACROLIDE", ["ORAL"], True),
    ("erythromycin", "红霉素", "ANTIBIOTIC_MACROLIDE", ["ORAL"], True),
    ("doxycycline", "多西环素", "ANTIBIOTIC_TETRACYCLINE", ["ORAL"], True),
    ("minocycline hydrochloride", "盐酸米诺环素", "ANTIBIOTIC_TETRACYCLINE", ["ORAL", "DENTAL"], True),
    ("metronidazole", "甲硝唑（口服抗厌氧菌）", "ANTIBIOTIC_NITROIMIDAZOLE", ["ORAL"], True),
    ("tinidazole", "替硝唑（口服抗厌氧菌）", "ANTIBIOTIC_NITROIMIDAZOLE", ["ORAL"], True),
    ("cephalexin", "头孢氨苄", "ANTIBIOTIC_CEPHALOSPORIN", ["ORAL"], True),
    ("cefuroxime axetil", "头孢呋辛酯", "ANTIBIOTIC_CEPHALOSPORIN", ["ORAL"], True),
    ("cefdinir", "头孢地尼", "ANTIBIOTIC_CEPHALOSPORIN", ["ORAL"], True),
    ("clindamycin hydrochloride", "盐酸克林霉素（注意CDI风险警戒）", "ANTIBIOTIC_LINCOSAMIDE", ["ORAL"], True),
    # 口腔黏膜/抗真菌/抗病毒/含漱液
    ("chlorhexidine gluconate", "葡萄糖酸氯己定（0.12%口腔含漱液）", "ANTISEPTIC_RINSE", ["ORAL", "DENTAL", "MUCOSAL"], True),
    ("nystatin", "制霉菌素（口腔混悬液）", "ANTIFUNGAL", ["ORAL"], True),
    ("fluconazole", "氟康唑（口腔念珠菌）", "ANTIFUNGAL", ["ORAL"], True),
    ("acyclovir", "阿昔洛韦（口服抗疱疹）", "ANTIVIRAL", ["ORAL"], True),
    ("valacyclovir hydrochloride", "盐酸伐昔洛韦", "ANTIVIRAL", ["ORAL"], True),
    ("triamcinolone acetonide", "曲安奈德口腔糊剂", "TOPICAL_STEROID_DENTAL", ["DENTAL", "ORAL"], True),
    # 口腔镇痛与糖皮质激素（严格选用处方级完整 SPL，避开简陋 OTC 标签）
    ("ibuprofen", "布洛芬（处方级完整说明书）", "ANALGESIC_NSAID", ["ORAL"], True),
    ("naproxen", "萘普生", "ANALGESIC_NSAID", ["ORAL"], True),
    ("celecoxib", "塞来昔布", "ANALGESIC_NSAID", ["ORAL"], True),
    ("meloxicam", "美洛昔康", "ANALGESIC_NSAID", ["ORAL"], True),
    ("diclofenac sodium", "双氯芬酸钠（口服）", "ANALGESIC_NSAID", ["ORAL"], True),
    ("acetaminophen", "对乙酰氨基酚（注射/处方级完整标签）", "ANALGESIC_NON_NSAID", ["INTRAVENOUS", "ORAL"], True),
    ("dexamethasone", "地塞米松（围手术期消肿）", "CORTICOSTEROID", ["ORAL"], True),
    ("prednisone", "泼尼松", "CORTICOSTEROID", ["ORAL"], True),
    # 口腔注射局麻药（严格排除外用贴片/眼科/皮肤凝胶/复方Kit）
    ("articaine hydrochloride", "盐酸阿替卡因（口腔注射局麻）", "LOCAL_ANESTHETIC", ["DENTAL", "INFILTRATION", "SUBMUCOSAL", "PARENTERAL"], True),
    ("lidocaine hydrochloride", "盐酸利多卡因（注射用局麻）", "LOCAL_ANESTHETIC", ["INFILTRATION", "PARENTERAL", "INTRAVENOUS", "PERINEURAL"], True),
    ("mepivacaine hydrochloride", "盐酸甲哌卡因（无肾上腺素口腔局麻）", "LOCAL_ANESTHETIC", ["DENTAL", "INFILTRATION", "PERINEURAL"], True),
    ("bupivacaine hydrochloride", "盐酸布比卡因（长效注射局麻）", "LOCAL_ANESTHETIC", ["INFILTRATION", "PERINEURAL", "EPIDURAL"], True),
    ("prilocaine hydrochloride", "盐酸丙胺卡因（口腔局麻）", "LOCAL_ANESTHETIC", ["DENTAL", "INFILTRATION"], True),
    # 抗骨吸收药（MRONJ 高危警戒）
    ("alendronate sodium", "阿仑膦酸钠（口服双膦酸盐）", "MRONJ_BISPHOSPHONATE", ["ORAL"], True),
    ("zoledronic acid", "唑来膦酸（静脉双膦酸盐）", "MRONJ_BISPHOSPHONATE", ["INTRAVENOUS"], True),
    ("risedronate sodium", "利塞膦酸钠（口服双膦酸盐）", "MRONJ_BISPHOSPHONATE", ["ORAL"], True),
    ("ibandronate sodium", "伊班膦酸钠（双膦酸盐）", "MRONJ_BISPHOSPHONATE", ["ORAL", "INTRAVENOUS"], True),
    ("denosumab", "地舒单抗（RANKL抑制剂）", "MRONJ_DENOSUMAB", ["SUBCUTANEOUS"], True),
    # 口服抗栓/抗凝药（围手术期出血与禁擅自停药）
    ("clopidogrel bisulfate", "硫酸氢氯吡格雷", "ANTITHROMBOTIC_ANTIPLATELET", ["ORAL"], True),
    ("ticagrelor", "替格瑞洛", "ANTITHROMBOTIC_ANTIPLATELET", ["ORAL"], True),
    ("warfarin sodium", "华法林钠", "ANTITHROMBOTIC_VKA", ["ORAL"], True),
    ("rivaroxaban", "利伐沙班", "ANTITHROMBOTIC_DOAC", ["ORAL"], True),
    ("apixaban", "阿哌沙班", "ANTITHROMBOTIC_DOAC", ["ORAL"], True),
    ("dabigatran etexilate mesylate", "甲磺酸达比加群酯", "ANTITHROMBOTIC_DOAC", ["ORAL"], True),
    # 口腔止血与特殊用药（氨甲环酸含漱止血）
    ("tranexamic acid", "氨甲环酸（抗凝患者口腔局部止血）", "HEMOSTATIC", ["ORAL", "INTRAVENOUS"], True),
]

FORBIDDEN_ROUTES = {"VAGINAL", "OPHTHALMIC", "RECTAL", "OTIC", "TOPICAL", "TRANSDERMAL", "CUTANEOUS", "URETHRAL", "NASAL"}
FORBIDDEN_TEXT_MARKERS = (
    "vaginal gel",
    "vaginal cream",
    "vaginal suppository",
    "for intravaginal use",
    "ophthalmic solution",
    "eye drops",
    "rectal suppository",
    "shampoo",
    "dyural",
    "convenience kit",
)


def _clean_text(blocks: list[str] | None, max_chars: int = 1800) -> str:
    if not blocks:
        return ""
    joined = " ".join(re.sub(r"\s+", " ", b).strip() for b in blocks if b)
    return (joined[:max_chars].rstrip() + "...") if len(joined) > max_chars else joined


def _lookup_rxcui(client: PoliteHttpClient, drug_name: str) -> str | None:
    try:
        res = client.get_json(NIH_RXNORM_API, params={"name": drug_name, "search": 1}, retries=2)
        ids = res.get("idGroup", {}).get("rxnormId", [])
        return str(ids[0]) if ids else None
    except Exception:
        return None


def _is_valid_dental_label(
    hit: dict[str, Any],
    generic_en: str,
    drug_class: str,
    allowed_routes: list[str],
    require_rx: bool,
) -> bool:
    openfda = hit.get("openfda", {})
    routes = {r.upper() for r in openfda.get("route", [])}
    prod_types = {p.upper() for p in openfda.get("product_type", [])}
    brands = " ".join(openfda.get("brand_name", [])).lower()
    generics = " ".join(openfda.get("generic_name", [])).lower()

    if require_rx and prod_types and "HUMAN PRESCRIPTION DRUG" not in prod_types:
        return False
    if routes and routes.intersection(FORBIDDEN_ROUTES):
        return False
    if routes and not routes.intersection({r.upper() for r in allowed_routes}):
        return False

    # 单方/复方防串药校验：单方通用名严禁匹配复方制剂（局麻药允许复合肾上腺素）
    if " and " not in generic_en.lower() and drug_class != "LOCAL_ANESTHETIC":
        if " and " in generics or "clavulanate" in generics or "clavulanate" in brands or "/" in generics:
            return False

    # 精确排除外用/非口腔剂型
    check_blob = " ".join(
        [brands, generics, _clean_text(hit.get("dosage_and_administration"), 500)]
    ).lower()
    if any(m in check_blob for m in FORBIDDEN_TEXT_MARKERS):
        return False

    has_contra = bool(hit.get("contraindications"))
    has_warn = bool(hit.get("warnings_and_cautions") or hit.get("warnings") or hit.get("boxed_warning"))
    return has_contra and has_warn


def crawl_openfda_dental_drugs() -> tuple[Path, int, list[str]]:
    """精准给药途径抓取口腔处方级 FDA 官方 SPL 说明书 + NIH RxNorm 权威编码。"""
    records: list[dict[str, Any]] = []
    skipped: list[str] = []

    with PoliteHttpClient(min_interval_sec=0.32) as client:
        for generic_en, name_zh, drug_class, allowed_routes, require_rx in DENTAL_CORE_DRUGS:
            route_clause = " OR ".join(f'openfda.route:"{r}"' for r in allowed_routes)
            queries = [
                f'openfda.generic_name:"{generic_en}" AND ({route_clause}) AND _exists_:contraindications',
                f'openfda.substance_name:"{generic_en.upper()}" AND ({route_clause}) AND _exists_:contraindications',
                f'openfda.generic_name:"{generic_en}" AND _exists_:contraindications',
            ]
            chosen: dict[str, Any] | None = None
            for q in queries:
                try:
                    data = client.get_json(OPENFDA_DRUG_LABEL_API, params={"search": q, "limit": 10}, retries=2)
                    candidates = [
                        r
                        for r in data.get("results", [])
                        if _is_valid_dental_label(r, generic_en, drug_class, allowed_routes, require_rx)
                    ]
                    if candidates:
                        candidates.sort(
                            key=lambda r: (
                                int(bool(r.get("boxed_warning"))) * 4
                                + int(bool(r.get("contraindications"))) * 3
                                + int(bool(r.get("drug_interactions"))) * 2
                                + int(bool(r.get("pregnancy") or r.get("pregnancy_or_breast_feeding")))
                                + int(len(r.get("openfda", {}).get("generic_name", [])) == 1) * 2
                            ),
                            reverse=True,
                        )
                        chosen = candidates[0]
                        break
                except Exception:
                    continue

            if not chosen:
                skipped.append(f"{generic_en} ({name_zh})")
                continue

            openfda = chosen.get("openfda", {})
            spl_set_id = (openfda.get("spl_set_id") or [chosen.get("set_id", "")])[0]
            if not spl_set_id:
                skipped.append(f"{generic_en} (缺失spl_set_id)")
                continue

            rxcui_official = _lookup_rxcui(client, generic_en)
            rxcuis = list(dict.fromkeys(([rxcui_official] if rxcui_official else []) + openfda.get("rxcui", [])[:4]))

            records.append(
                {
                    "drug_code": f"FDA_DRUG_{re.sub(r'[^A-Z0-9]+', '_', generic_en.upper()).strip('_')}",
                    "generic_name_en": generic_en,
                    "display_name_zh": name_zh,
                    "dental_drug_class": drug_class,
                    "routes": openfda.get("route", allowed_routes),
                    "product_type": (openfda.get("product_type") or ["HUMAN PRESCRIPTION DRUG"])[0],
                    "brand_names": openfda.get("brand_name", [])[:5],
                    "rxcui": rxcuis,
                    "spl_set_id": spl_set_id,
                    "effective_time": chosen.get("effective_time", ""),
                    "boxed_warning": _clean_text(chosen.get("boxed_warning"), 1400),
                    "contraindications": _clean_text(chosen.get("contraindications"), 1800),
                    "warnings_and_precautions": _clean_text(
                        chosen.get("warnings_and_cautions") or chosen.get("warnings"), 1800
                    ),
                    "drug_interactions": _clean_text(chosen.get("drug_interactions"), 1400),
                    "pregnancy_and_lactation": _clean_text(
                        chosen.get("pregnancy") or chosen.get("pregnancy_or_breast_feeding"), 1200
                    ),
                    "dosage_and_administration": _clean_text(chosen.get("dosage_and_administration"), 1200),
                    "source_url": f"https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid={spl_set_id}",
                    "source_standard": "U.S. FDA Official Prescription SPL + NIH RxNorm",
                }
            )

    out_path = save_golden_snapshot(
        "openfda_dental_drug_labels.json",
        source_name="U.S. FDA Route-Verified Dental Prescription Drug Safety Labels + NIH RxNorm",
        publisher="U.S. Food and Drug Administration (OpenFDA / DailyMed SPL) & NIH RxNorm",
        authority_url=OPENFDA_DRUG_LABEL_API,
        license_note="Public Domain — U.S. FDA OpenFDA & NIH RxNorm Official APIs",
        records=records,
        extra_meta={"skipped_strict_filter": skipped},
    )
    return out_path, len(records), skipped


def crawl_openfda_dental_devices() -> tuple[Path, int]:
    """全量抓取 FDA 口腔专科（21 CFR Part 872, Specialty DE）医疗器械分类。"""
    records: list[dict[str, Any]] = []
    skip = 0
    limit = 100

    with PoliteHttpClient(min_interval_sec=0.32) as client:
        while True:
            data = client.get_json(
                OPENFDA_DEVICE_CLASS_API,
                params={"search": 'medical_specialty:"DE"', "limit": limit, "skip": skip},
            )
            results = data.get("results", [])
            if not results:
                break

            for item in results:
                prod_code = item.get("product_code", "").strip()
                reg_num = item.get("regulation_number", "").strip()
                dev_name = item.get("device_name", "").strip()
                if not prod_code or not dev_name or not reg_num:
                    continue
                records.append(
                    {
                        "code_value": f"FDA_DE_{prod_code}",
                        "product_code": prod_code,
                        "device_name": dev_name,
                        "device_class": item.get("device_class", "").strip(),
                        "regulation_number": f"21 CFR {reg_num}",
                        "definition": (item.get("definition") or f"FDA 21 CFR {reg_num} regulated dental device: {dev_name}").strip(),
                        "implant_flag": item.get("implant_flag", "N"),
                        "submission_type_id": item.get("submission_type_id", ""),
                        "source_url": f"https://www.accessdata.fda.gov/scripts/cdrh/cfdocs/cfPCD/classification.cfm?ID={prod_code}",
                        "source_standard": "U.S. FDA 21 CFR Part 872 Dental Devices Classification",
                    }
                )

            total = int(data.get("meta", {}).get("results", {}).get("total", 0))
            skip += len(results)
            if skip >= total or len(results) < limit:
                break

    dedup = {r["product_code"]: r for r in records}
    ordered = [dedup[k] for k in sorted(dedup.keys())]

    out_path = save_golden_snapshot(
        "openfda_dental_devices_21cfr872.json",
        source_name="U.S. FDA Dental Devices Official Classification (21 CFR Part 872)",
        publisher="U.S. Food and Drug Administration (CDRH / OpenFDA)",
        authority_url=OPENFDA_DEVICE_CLASS_API,
        license_note="Public Domain — U.S. FDA OpenFDA API (CC0 1.0)",
        records=ordered,
    )
    return out_path, len(ordered)


def crawl_openfda_dental_device_recalls(dental_product_codes: list[str] | None = None) -> tuple[Path, int]:
    """抓取 FDA 官方口腔高值医疗器械召回警示（种植体/基台/骨粉/正畸/根管器械，2018-2026）。"""
    # 聚焦口腔高风险植入与关键器械 FDA Product Codes:
    # DZE(牙科种植体), NHA(种植基台), LYC(骨移植材料), EJF/DYW(正畸), EKX(根管器械), EBF(牙科树脂), EIH(口腔X线/CBCT)
    focus_codes = dental_product_codes or ["DZE", "NHA", "LYC", "DZJ", "EJF", "DYW", "EKX", "EBF", "EIH", "EJA"]
    code_clause = " OR ".join(f'product_code:"{c}"' for c in focus_codes)
    records: list[dict[str, Any]] = []

    with PoliteHttpClient(min_interval_sec=0.35) as client:
        for skip in (0, 100):
            try:
                data = client.get_json(
                    OPENFDA_DEVICE_RECALL_API,
                    params={
                        "search": f"({code_clause}) AND event_date_initiated:[2018-01-01 TO 2026-12-31]",
                        "limit": 100,
                        "skip": skip,
                    },
                    retries=2,
                )
            except Exception:
                break

            results = data.get("results", [])
            if not results:
                break
            for item in results:
                rec_num = item.get("res_event_number") or item.get("cfres_id") or ""
                prod_desc = (item.get("product_description") or "").strip()
                reason = (item.get("reason_for_recall") or "").strip()
                if not rec_num or not prod_desc or not reason:
                    continue
                records.append(
                    {
                        "recall_id": f"FDA_RECALL_{rec_num}_{item.get('product_code', '')}",
                        "res_event_number": str(rec_num),
                        "product_code": item.get("product_code", ""),
                        "recalling_firm": (item.get("recalling_firm") or "").strip(),
                        "event_date_initiated": item.get("event_date_initiated", ""),
                        "recall_status": item.get("recall_status", ""),
                        "root_cause_description": (item.get("root_cause_description") or "").strip(),
                        "product_description": prod_desc[:600],
                        "reason_for_recall": reason[:1000],
                        "source_url": f"https://www.accessdata.fda.gov/scripts/cdrh/cfdocs/cfRES/res.cfm?id={item.get('cfres_id', rec_num)}",
                        "source_standard": "U.S. FDA Official Medical Device Recall Database (Dental)",
                    }
                )
            if len(results) < 100:
                break

    dedup = {r["recall_id"]: r for r in records}
    ordered = sorted(dedup.values(), key=lambda x: x["event_date_initiated"], reverse=True)
    out_path = save_golden_snapshot(
        "openfda_dental_device_recalls.json",
        source_name="U.S. FDA Dental High-Value Medical Device Recalls (2018-2026)",
        publisher="U.S. Food and Drug Administration (CDRH Recall Database)",
        authority_url=OPENFDA_DEVICE_RECALL_API,
        license_note="Public Domain — U.S. FDA OpenFDA API (CC0 1.0)",
        records=ordered,
        extra_meta={"focus_product_codes": focus_codes},
    )
    return out_path, len(ordered)


if __name__ == "__main__":
    p1, c1, sk = crawl_openfda_dental_drugs()
    print(f"[OpenFDA Drugs] 严审抓取: {c1} 种精准剂型药物 | 过滤跳过: {len(sk)} -> {sk}")
    p2, c2 = crawl_openfda_dental_devices()
    print(f"[OpenFDA Devices] 抓取: {c2} 条")
    p3, c3 = crawl_openfda_dental_device_recalls()
    print(f"[OpenFDA Dental Recalls] 抓取: {c3} 条口腔器械召回警示")
