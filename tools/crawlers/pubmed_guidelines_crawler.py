"""黄金采集器 3（严审升级版）：NCBI PubMed 2017-2026 现行口腔权威指南 + Cochrane Oral Health 1A 级系统综述。"""

from __future__ import annotations

from pathlib import Path
import re
import xml.etree.ElementTree as ET
from typing import Any

from tools.crawlers.base import PoliteHttpClient, save_golden_snapshot

ESEARCH_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
EFETCH_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"

# 全局硬过滤器：仅限 2017-2026 现行文献、有完整摘要、坚决排除病例报告/来信/评论/勘误/撤稿/纯动物研究
STRICT_PUBMED_FILTER = (
    'AND ("2017/01/01"[PDAT] : "2026/12/31"[PDAT]) '
    'AND hasabstract[text] '
    'NOT (case reports[pt] OR letter[pt] OR comment[pt] OR editorial[pt] '
    'OR published erratum[pt] OR retracted publication[pt] OR news[pt] '
    'OR (animals[mh] NOT humans[mh]))'
)

PUBMED_GUIDELINE_QUERIES = [
    # 1. Cochrane 口腔循证医学最高等级 (Level 1A Systematic Reviews)
    ("COCHRANE_CARIES_PREVENTION", '"Cochrane Database Syst Rev"[Journal] AND (caries[Title] OR fluoride[Title] OR sealant[Title] OR toothbrushing[Title])', 28),
    ("COCHRANE_IMPLANT_SURGERY", '"Cochrane Database Syst Rev"[Journal] AND ("dental implant"[Title] OR "dental implants"[Title] OR "wisdom teeth"[Title] OR "third molar"[Title] OR "tooth extraction"[Title])', 28),
    ("COCHRANE_PERIO_ENDO", '"Cochrane Database Syst Rev"[Journal] AND (periodontitis[Title] OR gingivitis[Title] OR "root canal"[Title] OR pulp[Title] OR endodontic[Title])', 28),
    ("COCHRANE_ORTHO_TRAUMA", '"Cochrane Database Syst Rev"[Journal] AND (orthodontic[Title] OR malocclusion[Title] OR "dental trauma"[Title] OR avulsed[Title] OR denture[Title])', 24),

    # 2. 国际权威学会现行临床指南与共识 (2017-2026)
    ("MRONJ_AAOMS_CONSENSUS", '("Medication-Related Osteonecrosis of the Jaw"[Title] OR "MRONJ"[Title]) AND ("position paper"[Title] OR "guideline"[Title] OR "consensus"[Title])', 22),
    ("DENTAL_TRAUMA_IADT", '("International Association of Dental Traumatology"[Title/Abstract] OR "IADT"[Title]) AND ("guidelines"[Title] OR "avulsion"[Title] OR "luxation"[Title] OR "fractures"[Title])', 20),
    ("ENDODONTICS_GUIDELINES", '("root canal"[Title] OR "endodontic"[Title] OR "vital pulp"[Title] OR "apical periodontitis"[Title]) AND ("clinical practice guideline"[Title] OR "position statement"[Title] OR "expert consensus"[Title] OR "S3-level"[Title])', 25),
    ("IMPLANT_EFP_ITI_CONSENSUS", '("dental implant"[Title] OR "peri-implantitis"[Title] OR "peri-implant"[Title]) AND ("S3 level"[Title] OR "clinical practice guideline"[Title] OR "ITI Consensus"[Title] OR "consensus report"[Title])', 25),
    ("PERIODONTITIS_EFP_S3", '("periodontitis"[Title] OR "periodontal"[Title]) AND ("S3 level"[Title] OR "clinical practice guideline"[Title] OR "World Workshop"[Title])', 25),
    ("ANTITHROMBOTIC_ORAL_SURGERY", '("anticoagulant"[Title] OR "antiplatelet"[Title] OR "antithrombotic"[Title]) AND ("dental"[Title] OR "tooth extraction"[Title] OR "oral surgery"[Title]) AND ("guideline"[Title] OR "consensus"[Title] OR "systematic review"[Title])', 22),
    ("ANTIBIOTIC_ADA_AHA", '("antibiotic"[Title] OR "infective endocarditis"[Title]) AND ("dental"[Title] OR "endodontic"[Title]) AND ("clinical practice guideline"[Title] OR "American Dental Association"[Title/Abstract] OR "American Heart Association"[Title/Abstract])', 22),
    ("ORTHODONTICS_CLEAR_ALIGNER", '("clear aligner"[Title] OR "orthodontic"[Title]) AND ("clinical practice guideline"[Title] OR "expert consensus"[Title] OR "consensus statement"[Title])', 22),
    ("CARIES_RESTORATION_ADA", '("dental caries"[Title] OR "restorative"[Title] OR "pit-and-fissure"[Title] OR "nonrestorative"[Title]) AND ("clinical practice guideline"[Title] OR "American Dental Association"[Title/Abstract])', 22),
    ("PROSTHODONTICS_CROWN_DENTURE", '("zirconia"[Title] OR "ceramic veneer"[Title] OR "complete denture"[Title] OR "fixed dental prostheses"[Title]) AND ("consensus"[Title] OR "guideline"[Title] OR "systematic review"[Title])', 22),
    ("SPECIAL_PATIENTS_ORN_PREGNANCY", '("osteoradionecrosis"[Title] OR "pregnancy"[Title] OR "diabetes"[Title] OR "hypertension"[Title]) AND ("dental"[Title] OR "oral surgery"[Title] OR "dental implant"[Title]) AND ("guideline"[Title] OR "consensus"[Title])', 22),
    ("PEDIATRIC_DENTISTRY_AAPD_EAPD", '("pediatric dentistry"[Title/Abstract] OR "primary teeth"[Title] OR "young permanent"[Title]) AND ("clinical practice guideline"[Title] OR "AAPD"[Title/Abstract] OR "EAPD"[Title/Abstract])', 22),
]

BANNED_PUBLICATION_TYPES = {
    "case reports",
    "letter",
    "comment",
    "editorial",
    "published erratum",
    "news",
    "retracted publication",
    "retraction of publication",
    "biography",
    "interview",
}

BANNED_TITLE_SUBSTRINGS = (
    "protocol",
    "in vitro",
    "animal",
    "rat ",
    "rats ",
    "mice",
    "murine",
    "canine",
    "dog ",
    "rabbit",
    "case report",
    "case study",
    "case series",
    "erratum",
    "corrigendum",
    "retract",
    "comment on",
    "reply to",
    "letter to",
)

DENTAL_CORE_KEYWORDS = (
    "dent",
    "tooth",
    "teeth",
    "oral",
    "periodont",
    "endodont",
    "implant",
    "orthodont",
    "jaw",
    "maxill",
    "mandib",
    "pulp",
    "caries",
    "gingiv",
    "mronj",
    "osteoradionecrosis",
    "avuls",
    "molar",
    "prosthodont",
    "malocclusion",
    "aligner",
    "fluoride",
    "sealant",
)


def _normalize_title_key(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", title.lower())


def _parse_and_filter_pubmed_xml(xml_text: str, topic_tag: str, stats: dict[str, int]) -> list[dict[str, Any]]:
    root = ET.fromstring(xml_text)
    articles: list[dict[str, Any]] = []

    for art in root.findall(".//PubmedArticle"):
        pmid = art.findtext(".//MedlineCitation/PMID", default="").strip()
        title_el = art.find(".//ArticleTitle")
        title = "".join(title_el.itertext()).strip() if title_el is not None else ""
        journal = art.findtext(".//Journal/Title", default="").strip()
        pub_year = (
            art.findtext(".//JournalIssue/PubDate/Year")
            or art.findtext(".//JournalIssue/PubDate/MedlineDate", default="")[:4]
        ).strip()

        abstract_parts: list[str] = []
        for ab in art.findall(".//Abstract/AbstractText"):
            label = ab.attrib.get("Label", "").strip()
            txt = "".join(ab.itertext()).strip()
            if txt:
                abstract_parts.append(f"{label}: {txt}" if label else txt)
        abstract = "\n".join(abstract_parts).strip()

        if not pmid or not title or len(abstract) < 180:
            stats["dropped_short_or_empty"] += 1
            continue

        # 严格年份闸门：2017-2026（杜绝被推翻的老旧指南）
        if not pub_year.isdigit() or int(pub_year) < 2017:
            stats["dropped_outdated_year"] += 1
            continue

        pub_types = [pt.text.strip() for pt in art.findall(".//PublicationTypeList/PublicationType") if pt.text]
        pub_types_lower = {p.lower() for p in pub_types}
        if pub_types_lower.intersection(BANNED_PUBLICATION_TYPES):
            stats["dropped_banned_pub_type"] += 1
            continue

        title_l = title.lower()
        if any(bad in title_l for bad in BANNED_TITLE_SUBSTRINGS):
            stats["dropped_banned_title_kw"] += 1
            continue

        if not any(kw in title_l or kw in abstract.lower()[:500] for kw in DENTAL_CORE_KEYWORDS):
            stats["dropped_off_topic"] += 1
            continue

        doi = ""
        for aid in art.findall(".//ArticleIdList/ArticleId"):
            if aid.attrib.get("IdType") == "doi" and aid.text:
                doi = aid.text.strip()
                break

        mesh_terms = [mh.text.strip() for mh in art.findall(".//MeshHeadingList/MeshHeading/DescriptorName") if mh.text][:10]
        evidence_level = (
            "LEVEL_1A_COCHRANE"
            if "cochrane database" in journal.lower()
            else ("CLINICAL_GUIDELINE" if any("guideline" in p for p in pub_types_lower) else "EXPERT_CONSENSUS_OR_SR")
        )

        articles.append(
            {
                "pmid": pmid,
                "doi": doi,
                "topic_domain": topic_tag,
                "evidence_level": evidence_level,
                "title": title,
                "journal": journal,
                "pub_year": pub_year,
                "publication_types": pub_types,
                "mesh_terms": mesh_terms,
                "abstract": abstract,
                "source_url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
                "source_standard": "NCBI PubMed Peer-Reviewed Current Guideline / Cochrane Level 1A",
            }
        )
    return articles


def crawl_pubmed_dental_guidelines() -> tuple[Path, int, dict[str, int]]:
    """严格采集 2017-2026 现行高纯度口腔权威指南与 Cochrane 1A 系统综述（自动去重防双刊联发）。"""
    dedup_by_pmid: dict[str, dict[str, Any]] = {}
    seen_title_keys: dict[str, str] = {}
    stats = {
        "dropped_short_or_empty": 0,
        "dropped_outdated_year": 0,
        "dropped_banned_pub_type": 0,
        "dropped_banned_title_kw": 0,
        "dropped_off_topic": 0,
        "dropped_duplicate_title": 0,
    }

    with PoliteHttpClient(min_interval_sec=0.42, timeout_sec=30.0) as client:
        for topic_tag, query, retmax in PUBMED_GUIDELINE_QUERIES:
            try:
                search_res = client.get_json(
                    ESEARCH_URL,
                    params={
                        "db": "pubmed",
                        "term": f"({query}) {STRICT_PUBMED_FILTER}",
                        "retmax": retmax,
                        "sort": "relevance",
                        "retmode": "json",
                    },
                )
                pmids = search_res.get("esearchresult", {}).get("idlist", [])
                new_pmids = [p for p in pmids if p not in dedup_by_pmid]
                if not new_pmids:
                    continue

                xml_text = client.get_text(
                    EFETCH_URL,
                    params={"db": "pubmed", "id": ",".join(new_pmids), "retmode": "xml"},
                )
                for rec in _parse_and_filter_pubmed_xml(xml_text, topic_tag, stats):
                    t_key = _normalize_title_key(rec["title"])
                    if t_key in seen_title_keys:
                        stats["dropped_duplicate_title"] += 1
                        continue
                    seen_title_keys[t_key] = rec["pmid"]
                    dedup_by_pmid[rec["pmid"]] = rec
            except Exception as exc:
                print(f"[WARN] PubMed 主题 {topic_tag} 异常: {exc}")
                continue

    records = sorted(
        dedup_by_pmid.values(),
        key=lambda x: (x["evidence_level"], x["pub_year"], x["topic_domain"], x["pmid"]),
        reverse=True,
    )
    out_path = save_golden_snapshot(
        "pubmed_dental_guidelines_corpus.json",
        source_name="NCBI PubMed Audited Current Dental Guidelines & Cochrane Level 1A Reviews (2017-2026)",
        publisher="National Center for Biotechnology Information (NCBI / NLM PubMed & Cochrane Oral Health)",
        authority_url="https://eutils.ncbi.nlm.nih.gov/entrez/eutils/",
        license_note="Public Metadata & Abstracts via Official NCBI E-utilities API",
        records=records,
        extra_meta={"strict_audit_stats": stats, "min_year": 2017},
    )
    return out_path, len(records), stats


if __name__ == "__main__":
    p, c, st = crawl_pubmed_dental_guidelines()
    print(f"[PubMed & Cochrane] 高纯度采集完成: {c} 篇 | 严审拦截统计: {st}")
