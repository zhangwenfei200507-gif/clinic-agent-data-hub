"""可信数据源 MANIFEST.sha256 生成与完整性校验器（防基准被意外篡改或漂移）。"""

from __future__ import annotations

import hashlib
from pathlib import Path

from dental_hub.config import PROJECT_ROOT

TRUSTED_ROOT = PROJECT_ROOT / "trusted_sources"
MANIFEST_PATH = TRUSTED_ROOT / "MANIFEST.sha256"
TRACKED_SUBDIRS = ("dicts", "rules", "sops", "pricing", "golden_crawled")


class ManifestVerificationError(RuntimeError):
    """基准文件缺失或 SHA-256 指纹不匹配异常。"""


def file_sha256(path: Path) -> str:
    """计算单个文件的 SHA-256 十六进制摘要（统一按原始字节计算）。"""
    hasher = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def list_tracked_files() -> list[Path]:
    """按确定性字典序返回 trusted_sources 下所有受监管基准文件。"""
    files: list[Path] = []
    for sub in TRACKED_SUBDIRS:
        sub_dir = TRUSTED_ROOT / sub
        if not sub_dir.exists():
            continue
        for p in sorted(sub_dir.rglob("*")):
            if p.is_file() and p.name != "README.md":
                files.append(p)
    return sorted(files, key=lambda p: p.relative_to(TRUSTED_ROOT).as_posix())


def generate_manifest() -> dict[str, str]:
    """生成并写入 trusted_sources/MANIFEST.sha256。"""
    entries: dict[str, str] = {}
    lines: list[str] = []
    for file_path in list_tracked_files():
        rel = file_path.relative_to(TRUSTED_ROOT).as_posix()
        digest = file_sha256(file_path)
        entries[rel] = digest
        lines.append(f"{digest}  {rel}")

    MANIFEST_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return entries


def verify_manifest() -> dict[str, str]:
    """逐文件核验 MANIFEST.sha256，任意文件缺失、新增未登记或哈希不符即抛异常。"""
    if not MANIFEST_PATH.exists():
        raise ManifestVerificationError(f"缺少校验清单文件: {MANIFEST_PATH}")

    expected: dict[str, str] = {}
    for raw_line in MANIFEST_PATH.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split("  ", maxsplit=1)
        if len(parts) != 2:
            raise ManifestVerificationError(f"MANIFEST 格式损坏: {line}")
        digest, rel_path = parts
        expected[rel_path] = digest

    actual_files = {p.relative_to(TRUSTED_ROOT).as_posix(): p for p in list_tracked_files()}

    missing = set(expected.keys()) - set(actual_files.keys())
    if missing:
        raise ManifestVerificationError(f"缺失受监管基准文件: {sorted(missing)}")

    unregistered = set(actual_files.keys()) - set(expected.keys())
    if unregistered:
        raise ManifestVerificationError(f"发现未登记至 MANIFEST 的未知文件: {sorted(unregistered)}")

    for rel_path, expected_hash in expected.items():
        actual_hash = file_sha256(actual_files[rel_path])
        if actual_hash != expected_hash:
            raise ManifestVerificationError(
                f"文件哈希不匹配（可能被篡改）: {rel_path} | 期望={expected_hash[:12]} 实际={actual_hash[:12]}"
            )

    return expected


if __name__ == "__main__":
    result = generate_manifest()
    print(f"已生成 MANIFEST.sha256，共锁定 {len(result)} 个权威基准文件。")

# --- Merged from taxonomy.py ---
"""知识库临床专科分类、黄金医学词典中文体系名称与权威出处本地化映射中心。"""

from typing import Any

# =========================================================================
# 1. 知识库清晰临床专科分类（顺序即前端标签展示顺序）
# =========================================================================

CLINICAL_CATEGORY_ORDER: list[tuple[str, str]] = [
    ("IMPLANT", "口腔种植"),
    ("ORTHODONTICS", "牙齿矫正"),
    ("ANESTHESIA_MED", "麻醉与用药"),
    ("PERIO_SURGERY", "牙周与外科"),
    ("ENDO_PROSTHO", "根管与修复"),
    ("PEDIATRIC_EMERGENCY", "儿童与急症"),
    ("CONTRAINDICATION", "禁忌红线"),
    ("DEVICE_SAFETY", "器械安全"),
    ("PRICING_POLICY", "价目与质保"),
]

CLINICAL_CATEGORY_LABELS: dict[str, str] = dict(CLINICAL_CATEGORY_ORDER)
VALID_CLINICAL_CATEGORIES: frozenset[str] = frozenset(CLINICAL_CATEGORY_LABELS.keys())

DOC_CODE_CATEGORY_MAP: dict[str, str] = {
    "GUIDELINE-IMPLANT-ITI-SAC-TIMING": "IMPLANT",
    "GUIDELINE-IMPLANT-AUG-EFP-S3": "IMPLANT",
    "SOP-IMPLANT-PERIOP": "IMPLANT",
    "GUIDELINE-ORTHO-DIAG-BIOMECH": "ORTHODONTICS",
    "GUIDELINE-ORTHO-EARLY-PERIO-RETENTION": "ORTHODONTICS",
    "SOP-ORTHO-ALIGNER": "ORTHODONTICS",
    "SOP-LOCAL-ANESTHESIA": "ANESTHESIA_MED",
    "SOP-DRUG-STEWARDSHIP": "ANESTHESIA_MED",
    "SOP-PERIO-SYSTEMATIC": "PERIO_SURGERY",
    "SOP-POST-EXT-CARE": "PERIO_SURGERY",
    "WISDOM-ASSESSMENT": "PERIO_SURGERY",
    "WISDOM-INFECTION": "PERIO_SURGERY",
    "WISDOM-SURGERY": "PERIO_SURGERY",
    "WISDOM-RECOVERY": "PERIO_SURGERY",
    "SOP-SPECIAL-SYSTEMIC": "PERIO_SURGERY",
    "SOP-RCT-CLINICAL": "ENDO_PROSTHO",
    "SOP-PROSTHO-CARE": "ENDO_PROSTHO",
    "SOP-PED-TRAUMA-IADT": "PEDIATRIC_EMERGENCY",
    "SOP-EMERGENCY-TRIAGE": "PEDIATRIC_EMERGENCY",
    "SOP-RADIOLOGY-SAFETY": "PEDIATRIC_EMERGENCY",
}

PUBMED_DOMAIN_TO_CATEGORY: dict[str, str] = {
    "IMPLANT_EFP_ITI_CONSENSUS": "IMPLANT",
    "COCHRANE_IMPLANT_SURGERY": "IMPLANT",
    "ORTHODONTICS_CLEAR_ALIGNER": "ORTHODONTICS",
    "COCHRANE_ORTHO_TRAUMA": "ORTHODONTICS",
    "ANTIBIOTIC_ADA_AHA": "ANESTHESIA_MED",
    "PERIODONTITIS_EFP_S3": "PERIO_SURGERY",
    "ANTITHROMBOTIC_ORAL_SURGERY": "PERIO_SURGERY",
    "MRONJ_AAOMS_CONSENSUS": "PERIO_SURGERY",
    "COCHRANE_PERIO_ENDO": "PERIO_SURGERY",
    "ENDODONTICS_GUIDELINES": "ENDO_PROSTHO",
    "PROSTHODONTICS_CROWN_DENTURE": "ENDO_PROSTHO",
    "CARIES_RESTORATION_ADA": "ENDO_PROSTHO",
    "COCHRANE_CARIES_PREVENTION": "ENDO_PROSTHO",
    "PEDIATRIC_DENTISTRY_AAPD_EAPD": "PEDIATRIC_EMERGENCY",
    "DENTAL_TRAUMA_IADT": "PEDIATRIC_EMERGENCY",
}


def resolve_clinical_category(
    *,
    doc_code: str = "",
    doc_type: str = "",
    doc_title: str = "",
    section_heading: str = "",
    content: str = "",
    metadata: dict[str, Any] | None = None,
) -> str:
    """为任意知识库切片确定直观、稳定的临床专科分类编码。"""
    meta = metadata or {}
    explicit = str(meta.get("clinical_category") or "").strip().upper()
    if explicit in VALID_CLINICAL_CATEGORIES:
        return explicit

    dc = (doc_code or "").strip().upper()
    dt = (doc_type or "").strip().upper()
    if dc in DOC_CODE_CATEGORY_MAP:
        return DOC_CODE_CATEGORY_MAP[dc]
    if dt == "CONTRAINDICATION":
        return "CONTRAINDICATION"
    if dt == "PRICE_POLICY":
        return "PRICING_POLICY"
    if dt == "FDA_DRUG_LABEL":
        return "ANESTHESIA_MED"
    if dt == "PUBMED_GUIDELINE":
        domain = str(meta.get("topic_domain") or "").strip().upper()
        if domain in PUBMED_DOMAIN_TO_CATEGORY:
            return PUBMED_DOMAIN_TO_CATEGORY[domain]
    if dt == "FDA_DEVICE_RECALL":
        pc = str(meta.get("product_code") or "").strip().upper()
        if pc in {"DZE", "NHA", "NDP", "NPM", "NPL"}:
            return "IMPLANT"
        if pc in {"DYH", "DYJ", "EJF", "NXC", "EBD"}:
            return "ORTHODONTICS"
        return "DEVICE_SAFETY"

    haystack = f"{doc_title} {section_heading} {content[:400]}".lower()
    if any(k in haystack for k in ("种植", "植体", "骨增量", "上颌窦", "implant", "peri-implant", "gbr", "iti")):
        return "IMPLANT"
    if any(k in haystack for k in ("矫正", "正畸", "隐形牙套", "托槽", "扩弓", "支抗钉", "保持器", "orthodont", "aligner")):
        return "ORTHODONTICS"
    if any(k in haystack for k in ("麻醉", "局麻", "阿替卡因", "利多卡因", "抗菌药", "抗生素", "镇痛", "止痛", "处方药", "anesthes")):
        return "ANESTHESIA_MED"
    if any(k in haystack for k in ("牙周", "洁治", "刮治", "拔牙", "智齿", "抗栓", "颌骨坏死", "mronj", "periodont")):
        return "PERIO_SURGERY"
    if any(k in haystack for k in ("根管", "牙髓", "全瓷冠", "贴面", "嵌体", "义齿", "补牙", "龋", "endodont", "prosthodont")):
        return "ENDO_PROSTHO"
    if any(k in haystack for k in ("儿童", "乳牙", "外伤", "全脱位", "急症", "分诊", "cbct", "辐射", "pediatric", "trauma")):
        return "PEDIATRIC_EMERGENCY"
    return "ENDO_PROSTHO"


# =========================================================================
# 2. 黄金医学词典中文体系名称与排序（杜绝英文体系编码裸露）
# =========================================================================

DICTIONARY_SYSTEM_ORDER: list[tuple[str, str, str]] = [
    ("IMPLANT_ITI_EFP", "口腔种植词典", "国际口腔种植学会 ITI / 欧洲牙周病学联合会 EFP / 中华口腔医学会"),
    ("ORTHO_AAO_CHSA", "牙齿矫正词典", "美国正畸医师协会 AAO / Cochrane / 中华口腔医学会"),
    ("DENTAL_PROC", "诊疗操作项目", "中华口腔医学会口腔临床操作规范"),
    ("FDI", "国际标准牙位", "ISO 3950:2016 世界牙科联盟国际牙位标准"),
    ("ICD10", "口腔疾病分类", "世界卫生组织 WHO 国际疾病分类（口腔全集）"),
    ("ICD10_CM_NIH", "口腔疾病细目", "美国国立卫生研究院 NIH 口腔疾病临床细目"),
    ("ALLERGEN_RISK", "过敏与慢病风险", "口腔高危过敏原、全身基础病与高危用药本体"),
    ("CONTRA_RULE", "临床禁忌红线", "国家药典 / ADA / AHA / AAOMS / 中华口腔医学会"),
    ("CLINICAL_SIGN", "检查体征分级", "口腔临床松动度、根分叉与阻生分级标准"),
    ("TOOTH_SURFACE", "牙面分区标准", "美国牙科协会 ADA 国际牙面分区标准"),
    ("FDA_DRUG_LABEL", "口腔处方用药", "美国食药监局 FDA 处方说明书与 NIH RxNorm"),
    ("FDA_DEVICE_DE", "口腔医疗器械", "美国食药监局 FDA 口腔医疗器械分类目录"),
    ("OHD_ONTOLOGY", "口腔医学术语", "欧洲生物信息研究所 EBI 口腔健康与疾病标准本体"),
    ("CSA_STANDARD", "中华口腔团体标准", "中华口腔医学会"),
]

DICTIONARY_SYSTEM_LABELS: dict[str, str] = {code: label for code, label, _ in DICTIONARY_SYSTEM_ORDER}
DICTIONARY_SYSTEM_SOURCES: dict[str, str] = {code: src for code, _, src in DICTIONARY_SYSTEM_ORDER}
DICTIONARY_SYSTEM_PRIORITY: dict[str, int] = {code: idx for idx, (code, _, _) in enumerate(DICTIONARY_SYSTEM_ORDER)}


def get_dictionary_system_label(code_system: str) -> str:
    return DICTIONARY_SYSTEM_LABELS.get(code_system, code_system)


# =========================================================================
# 3. 26 条高危临床禁忌规则中文标准名称
# =========================================================================

CONTRA_RULE_TITLES_ZH: dict[str, str] = {
    "CONTRA_PENICILLIN_ALLERGY": "青霉素类过敏禁用阿莫西林等青霉素制剂",
    "CONTRA_CEPHALOSPORIN_ALLERGY": "头孢菌素类过敏禁用头孢类抗菌药",
    "CONTRA_NITROIMIDAZOLE_ALCOHOL": "服用甲硝唑/替硝唑/奥硝唑期间及停药后严禁饮酒（双硫仑反应）",
    "CONTRA_NITROIMIDAZOLE_ALLERGY": "硝基咪唑类抗菌药过敏禁忌",
    "CONTRA_AMIDE_ANESTHETIC_ALLERGY": "酰胺类局麻药（利多卡因/阿替卡因）过敏禁忌",
    "CONTRA_NSAIDS_ALLERGY_ASTHMA": "非甾体抗炎药过敏及阿司匹林哮喘禁用布洛芬/双氯芬酸",
    "CONTRA_LATEX_ALLERGY": "乳胶过敏患者无乳胶手套与橡皮障隔离防护",
    "CONTRA_IODINE_ALLERGY": "碘及碘伏过敏禁用含碘消毒剂（改用氯己定）",
    "CONTRA_MRONJ_ANTIRESORPTIVE": "双膦酸盐/地舒单抗用药者拔牙及种植颌骨坏死（MRONJ）高危预警",
    "CONTRA_HEAD_NECK_RADIOTHERAPY_ORN": "头颈部放疗史拔牙/种植放射性颌骨坏死（ORN）硬拦截",
    "CONTRA_ANTITHROMBOTIC_STOP_WARN": "长期口服抗栓药严禁口腔科擅自嘱患者停药",
    "CONTRA_HYPERTENSION_SURGERY_THRESHOLD": "重度未控高血压（≥180/110 mmHg）择期拔牙/种植暂缓阈值",
    "CONTRA_DIABETES_HBA1C_THRESHOLD": "未控制糖尿病（糖化血红蛋白 ≥8%）择期种植与骨增量暂缓",
    "CONTRA_PREGNANCY_DRUGS_TIMING": "妊娠期口腔拍片、镇痛抗菌用药禁忌及孕中期安全窗口",
    "CONTRA_PACEMAKER_EMI": "心脏起搏器/植入式除颤器超声与高频电刀电磁干扰预警",
    "CONTRA_HYPERTHYROIDISM_EPINEPHRINE": "未控制甲状腺功能亢进禁用含肾上腺素局麻药",
    "CONTRA_INFECTIVE_ENDOCARDITIS_PROPHYLAXIS": "高危感染性心内膜炎有创操作前预防性抗菌用药指征",
    "CONTRA_CHILD_ARTICAINE_AGE": "4 岁以下儿童禁用 4% 盐酸阿替卡因注射液",
    "CONTRA_COAGULOPATHY_BLEEDING_DISORDER": "血友病/严重凝血功能障碍严禁门诊直接拔牙或手术",
    "CONTRA_MACROLIDE_ALLERGY": "大环内酯类（阿奇霉素/红霉素/克拉霉素）过敏禁忌",
    "CONTRA_SULFONAMIDE_ALLERGY": "磺胺类药物过敏用药警示",
    "CONTRA_SEVERE_RENAL_HEPATIC_DRUG": "重度肝肾功能不全口腔抗菌镇痛药物剂量与禁忌预警",
    "CONTRA_IMPLANT_ACTIVE_PERIO": "活动性未控牙周炎严禁直接行口腔种植手术",
    "CONTRA_IMPLANT_ACUTE_SINUSITIS": "急性上颌窦炎严禁同期行上颌窦底提升与后牙种植",
    "CONTRA_IMPLANT_HEAVY_SMOKING": "重度吸烟者（≥10 支/日）种植与骨增量失败高危警示",
    "CONTRA_ORTHO_ACTIVE_PERIO_DEHISCENCE": "活动性牙周炎及严重骨开裂严禁盲目启动牙齿矫正加力",
}

SEVERITY_LABELS_ZH: dict[str, str] = {
    "HARD_BLOCK": "高危硬拦截",
    "HIGH_ALERT": "重点临床警示",
}


# =========================================================================
# 4. 发布机构与登记人全中文化映射
# =========================================================================

REVIEWER_LABELS_ZH: dict[str, str] = {
    "golden_api_verified": "权威数据源自动核验",
    "qa_clinical_reviewer": "院内医疗质控审定",
    "chief_dental_officer": "口腔医疗质控委员会",
    "chief_implantology_board": "口腔种植专家委员会",
    "chief_orthodontics_board": "口腔正畸专家委员会",
}


def normalize_publisher_zh(publisher: str | None) -> str:
    """将英文发布机构名称转为规范、清晰的简体中文表达（保留国际缩写便于专业辨识）。"""
    if not publisher:
        return "权威入库数据源"
    p = publisher.strip()
    low = p.lower()
    if "openfda" in low and "rxnorm" in low:
        return "美国食药监局（FDA 处方说明书）与美国国立卫生研究院（RxNorm）"
    if "openfda" in low or "food and drug administration" in low:
        if "recall" in low:
            return "美国食药监局（FDA 医疗器械召回数据库）"
        return "美国食药监局（FDA 口腔器械监管数据库）"
    if low.startswith("ncbi pubmed / "):
        journal = p[len("NCBI PubMed / ") :].strip()
        if "cochrane" in journal.lower():
            return "Cochrane 循证医学系统综述库（PubMed 收录）"
        return f"国际权威口腔医学期刊（PubMed · {journal}）"
    if "ncbi pubmed" in low:
        return "国际权威口腔医学文献库（PubMed / Cochrane）"
    return p


def normalize_reviewer_zh(reviewed_by: str | None) -> str:
    if not reviewed_by:
        return "中台入库登记"
    return REVIEWER_LABELS_ZH.get(reviewed_by.strip(), reviewed_by.strip())

