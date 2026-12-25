"""一键调度运行全部 6 大高纯度黄金医学数据源采集器（内置严苛准入过滤与去重）。"""

from __future__ import annotations

import json

from tools.crawlers.base import crawl_csa_public_standards
from tools.crawlers.base import crawl_ebi_ohd_ontology
from tools.crawlers.base import crawl_nih_dental_icd10
from tools.crawlers.openfda_dental_crawler import (
    crawl_openfda_dental_device_recalls,
    crawl_openfda_dental_devices,
    crawl_openfda_dental_drugs,
)
from tools.crawlers.pubmed_guidelines_crawler import crawl_pubmed_dental_guidelines


def run_all_golden_crawlers() -> dict:
    report: dict = {}

    print("[1/6] NIH/NLM 官方口腔颌面 ICD-10-CM（剔除美式 7 位账单后缀 + 标记 WHO 重合）...")
    p1, c1, st1 = crawl_nih_dental_icd10()
    report["nih_icd10cm_dental"] = {"count": c1, "file": p1.name, "stats": st1}
    print(f"      -> 完成: {c1} 条 ({st1})")

    print("[2/6] U.S. FDA OpenFDA 精准剂型口腔处方药物安全说明书 + NIH RxNorm...")
    p2, c2, sk2 = crawl_openfda_dental_drugs()
    report["openfda_dental_drugs"] = {"count": c2, "file": p2.name, "skipped_strict": len(sk2)}
    print(f"      -> 完成: {c2} 种精准剂型药物（严格过滤跳过 {len(sk2)} 种不达标项）")

    print("[3/6] U.S. FDA 21 CFR Part 872 全量口腔医疗器械分类...")
    p3, c3 = crawl_openfda_dental_devices()
    report["openfda_dental_devices"] = {"count": c3, "file": p3.name}
    print(f"      -> 完成: {c3} 条口腔器械标准")

    print("[4/6] U.S. FDA 口腔高值医疗器械官方召回警示 (2018-2026)...")
    p4, c4 = crawl_openfda_dental_device_recalls()
    report["openfda_dental_recalls"] = {"count": c4, "file": p4.name}
    print(f"      -> 完成: {c4} 条口腔高值器械召回记录")

    print("[5/6] NCBI PubMed 2017-2026 现行口腔权威指南 + Cochrane Level 1A 系统综述...")
    p5, c5, st5 = crawl_pubmed_dental_guidelines()
    report["pubmed_cochrane_guidelines"] = {"count": c5, "file": p5.name, "filter_stats": st5}
    print(f"      -> 完成: {c5} 篇高纯度文献（已拦截噪声: {st5}）")

    print("[6/6] EMBL-EBI OLS4 官方 OHD 国际口腔健康与疾病标准本体 + CSA 原子团标...")
    p6, c6, st6 = crawl_ebi_ohd_ontology()
    report["ebi_ohd_ontology"] = {"count": c6, "file": p6.name, "filter_stats": st6}
    print(f"      -> OHD 本体完成: {c6} 条 ({st6})")

    p7, c7, status7 = crawl_csa_public_standards()
    report["csa_atomic_standards"] = {"count": c7, "file": p7.name if p7 else None, "status": status7}
    print(f"      -> CSA 原子团标: {c7} 条 ({status7})")

    total = c1 + c2 + c3 + c4 + c5 + c6 + c7
    report["total_golden_records_crawled"] = total
    print("============================================================")
    print(f"高纯度黄金数据源采集全部完成，合计获取 {total} 条严格审核通过的一手官方记录！")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return report


if __name__ == "__main__":
    run_all_golden_crawlers()
