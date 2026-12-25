"""黄金来源采集公共基类：礼貌限速、重试、源 URL 溯源与原始快照 SHA-256 存证。"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import time
from typing import Any

import httpx

from dental_hub.db import canonical_sha256
from dental_hub.knowledge.manifest import TRUSTED_ROOT

GOLDEN_CRAWLED_DIR = TRUSTED_ROOT / "golden_crawled"
USER_AGENT = "DentalAgentDataHub-GoldenCrawler/1.0 (Local Medical Research; respectful rate-limited)"


class PoliteHttpClient:
    """带速率限制与指数退避重试的官方 API 客户端。"""

    def __init__(self, min_interval_sec: float = 0.35, timeout_sec: float = 25.0) -> None:
        self.min_interval_sec = min_interval_sec
        self._last_req_ts = 0.0
        self._client = httpx.Client(
            timeout=timeout_sec,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json, text/html;q=0.9"},
            follow_redirects=True,
        )

    def _throttle(self) -> None:
        elapsed = time.monotonic() - self._last_req_ts
        if elapsed < self.min_interval_sec:
            time.sleep(self.min_interval_sec - elapsed)
        self._last_req_ts = time.monotonic()

    def get_json(self, url: str, params: dict[str, Any] | None = None, retries: int = 3) -> dict[str, Any] | list[Any]:
        last_exc: Exception | None = None
        for attempt in range(retries):
            self._throttle()
            try:
                resp = self._client.get(url, params=params)
                if resp.status_code == 429:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                resp.raise_for_status()
                return resp.json()
            except Exception as exc:
                last_exc = exc
                time.sleep(0.8 * (attempt + 1))
        raise RuntimeError(f"GET JSON 失败 ({url}): {last_exc}") from last_exc

    def get_text(self, url: str, params: dict[str, Any] | None = None, retries: int = 2) -> str:
        last_exc: Exception | None = None
        for attempt in range(retries):
            self._throttle()
            try:
                resp = self._client.get(url, params=params)
                resp.raise_for_status()
                return resp.text
            except Exception as exc:
                last_exc = exc
                time.sleep(0.8 * (attempt + 1))
        raise RuntimeError(f"GET TEXT 失败 ({url}): {last_exc}") from last_exc

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> PoliteHttpClient:
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()


def save_golden_snapshot(
    filename: str,
    *,
    source_name: str,
    publisher: str,
    authority_url: str,
    license_note: str,
    records: list[dict[str, Any]],
    extra_meta: dict[str, Any] | None = None,
) -> Path:
    """将采集结果按统一可审计信封写入 trusted_sources/golden_crawled/，附带 SHA-256 指纹。"""
    GOLDEN_CRAWLED_DIR.mkdir(parents=True, exist_ok=True)
    out_path = GOLDEN_CRAWLED_DIR / filename
    envelope = {
        "metadata": {
            "source_name": source_name,
            "publisher": publisher,
            "authority_tier": 1,
            "authority_url": authority_url,
            "license_note": license_note,
            "crawled_at_utc": datetime.now(timezone.utc).isoformat(),
            "record_count": len(records),
            "records_sha256": canonical_sha256(records),
            "reviewed_by": "golden_api_verified",
            **(extra_meta or {}),
        },
        "records": records,
    }
    out_path.write_text(json.dumps(envelope, ensure_ascii=False, indent=2), encoding="utf-8")
    return out_path


"""黄金采集器 5（严审升级版）：中华口腔医学会（cndent.com）深度解析公告正文中的原子 T/CHSA 标准编号与名称。"""


import re
from urllib.parse import urljoin


CSA_LIST_URLS = [
    "https://www.cndent.com/archives/category/bz",
    "https://www.cndent.com/?s=T%2FCHSA",
]

# 精确匹配正文中的 "T/CHSA 081-2024" 与相邻书名号 《...》
STD_LINE_PATTERNS = [
    re.compile(r"(T/CHSA\s*\d{3}-\d{4})\s*[《「]([^》」]{4,60})[》」]", flags=re.IGNORECASE),
    re.compile(r"[《「]([^》」]{4,60})[》」][^。；\n]{0,25}?(T/CHSA\s*\d{3}-\d{4})", flags=re.IGNORECASE),
]


def crawl_csa_public_standards() -> tuple[Path | None, int, str]:
    """
    深入中华口腔医学会公开公告正文，仅抽取带明确标准编号 (T/CHSA XXX-YYYY) 与《标准名称》的原子标准。
    严禁把无编号的汇总新闻标题写入字典（宁缺毋滥）。
    """
    notice_urls: list[str] = []
    atomic_standards: dict[str, dict[str, Any]] = {}

    with PoliteHttpClient(min_interval_sec=0.8, timeout_sec=15.0) as client:
        for base_url in CSA_LIST_URLS:
            for page in range(1, 5):
                url = base_url if page == 1 else (f"{base_url}/page/{page}" if "?" not in base_url else f"{base_url}&paged={page}")
                try:
                    html = client.get_text(url, retries=1)
                except Exception:
                    break
                for m in re.finditer(r'<a[^>]+href=["\'](https?://www\.cndent\.com/archives/\d+)["\'][^>]*>(.*?)</a>', html, flags=re.IGNORECASE | re.DOTALL):
                    href = m.group(1)
                    title = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", m.group(2))).strip()
                    if any(k in title for k in ("团体标准", "T/CHSA", "标准公告", "专家共识", "指南")):
                        if href not in notice_urls:
                            notice_urls.append(href)

        # 逐篇礼貌进入公告详情页抽取精确原子标准号
        for detail_url in notice_urls[:20]:
            try:
                detail_html = client.get_text(detail_url, retries=1)
            except Exception:
                continue
            plain = re.sub(r"<[^>]+>", "\n", detail_html)
            plain = re.sub(r"&nbsp;|&#160;", " ", plain)
            for pat_idx, pat in enumerate(STD_LINE_PATTERNS):
                for m in pat.finditer(plain):
                    if pat_idx == 0:
                        raw_code, name = m.group(1), m.group(2)
                    else:
                        name, raw_code = m.group(1), m.group(2)
                    code = re.sub(r"\s+", " ", raw_code.upper()).strip()
                    clean_name = re.sub(r"\s+", "", name).strip()
                    if len(clean_name) < 4:
                        continue
                    atomic_standards[code] = {
                        "standard_code": code,
                        "title_zh": f"《{clean_name}》",
                        "source_url": detail_url,
                        "source_standard": "中华口腔医学会 (CSA) 官网团体标准正文核验",
                    }

    # 若未能抽到原子 T/CHSA 编号，则清理旧的不严谨公告快照文件，坚持宁缺毋滥
    out_file = GOLDEN_CRAWLED_DIR / "csa_cndent_public_standards.json"
    if not atomic_standards:
        if out_file.exists():
            out_file.unlink()
        return None, 0, "未在公开详情页抽取到精确原子 T/CHSA 编号，遵循宁缺毋滥原则已清理旧公告标题"

    records = sorted(atomic_standards.values(), key=lambda x: x["standard_code"])
    out_path = save_golden_snapshot(
        "csa_cndent_public_standards.json",
        source_name="中华口腔医学会（CSA）官网原子团体标准清单 (T/CHSA)",
        publisher="中华口腔医学会（Chinese Stomatological Association, cndent.com）",
        authority_url="https://www.cndent.com/",
        license_note="公开标准编号与名称元数据索引，版权归中华口腔医学会所有",
        records=records,
        extra_meta={"parsed_notice_pages": len(notice_urls[:20])},
    )
    return out_path, len(records), "OK"


"""黄金采集器 4（新增）：欧洲生物信息研究所 EBI OLS4 官方 API 抓取 OHD（口腔健康与疾病国际标准本体）。"""


OLS4_OHD_TERMS_API = "https://www.ebi.ac.uk/ols4/api/ontologies/ohd/terms"


def crawl_ebi_ohd_ontology(max_pages: int = 12, page_size: int = 100) -> tuple[Path, int, dict[str, int]]:
    """
    从 EBI Ontology Lookup Service v4 官方接口抓取 OHD (Oral Health and Disease Ontology)。
    严苛准入：仅保留非废弃 (is_obsolete=false)、带精确官方英文定义 (description 非空) 且属于 OHD/口腔相关的标准术语。
    """
    records: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    stats = {"dropped_obsolete": 0, "dropped_no_definition": 0, "dropped_non_ohd_generic": 0}

    with PoliteHttpClient(min_interval_sec=0.30, timeout_sec=25.0) as client:
        for page in range(max_pages):
            try:
                data = client.get_json(
                    OLS4_OHD_TERMS_API,
                    params={"size": page_size, "page": page},
                    retries=2,
                )
            except Exception as exc:
                print(f"[WARN] OLS4 OHD 第 {page} 页抓取中止: {exc}")
                break

            terms = data.get("_embedded", {}).get("terms", [])
            if not terms:
                break

            for t in terms:
                if t.get("is_obsolete"):
                    stats["dropped_obsolete"] += 1
                    continue

                obo_id = (t.get("obo_id") or t.get("short_form") or "").strip()
                label = (t.get("label") or "").strip()
                descs = t.get("description") or []
                definition = " ".join(d.strip() for d in descs if isinstance(d, str) and d.strip())

                # 严格过滤：仅保留 OHD 本身定义及带实质医学定义的口腔术语，剔除 BFO/IAO/OBI 等纯哲学顶层抽象类
                if not obo_id.startswith("OHD:"):
                    stats["dropped_non_ohd_generic"] += 1
                    continue
                if not label or len(definition) < 20:
                    stats["dropped_no_definition"] += 1
                    continue
                if obo_id in seen_ids:
                    continue

                seen_ids.add(obo_id)
                synonyms = [s.strip() for s in (t.get("synonyms") or []) if isinstance(s, str) and s.strip()][:8]
                records.append(
                    {
                        "code_value": obo_id.replace(":", "_"),
                        "obo_id": obo_id,
                        "label_en": label,
                        "definition_en": definition[:1000],
                        "synonyms": synonyms,
                        "iri": t.get("iri", ""),
                        "source_url": f"https://www.ebi.ac.uk/ols4/ontologies/ohd/classes?iri={t.get('iri', '')}",
                        "source_standard": "OBO Foundry / EBI OLS4 Oral Health and Disease Ontology (OHD)",
                    }
                )

            total_pages = int(data.get("page", {}).get("totalPages", 0))
            if page + 1 >= total_pages:
                break

    records.sort(key=lambda x: x["code_value"])
    out_path = save_golden_snapshot(
        "ebi_ohd_oral_ontology.json",
        source_name="OBO Foundry Oral Health and Disease Ontology (OHD) via EBI OLS4",
        publisher="European Bioinformatics Institute (EMBL-EBI OLS4) / OBO Foundry OHD",
        authority_url=OLS4_OHD_TERMS_API,
        license_note="CC-BY 4.0 — OBO Foundry Open Biomedical Ontology",
        records=records,
        extra_meta={"audit_filter_stats": stats},
    )
    return out_path, len(records), stats


"""黄金采集器 1（严审升级版）：NIH/NLM 官方 API 抓取口腔颌面 ICD-10-CM（剔除美式 7 位计费后缀，精准映射 WHO 主码）。"""


import csv


NIH_ICD10_API = "https://clinicaltables.nlm.nih.gov/api/icd10cm/v3/search"

DENTAL_ICD10_PREFIXES = [
    ("K00", "牙齿发育和萌出障碍"),
    ("K01", "埋伏牙和阻生牙"),
    ("K02", "龋齿"),
    ("K03", "牙硬组织其他疾病"),
    ("K04", "牙髓和根尖周组织疾病"),
    ("K05", "龈炎和牙周疾病"),
    ("K06", "龈和无牙牙槽嵴的其他疾患"),
    ("K08", "牙齿和支持结构的其他疾患"),
    ("K09", "口腔区囊肿"),
    ("K11", "涎腺疾病"),
    ("K12", "口炎和有关病变"),
    ("K13", "唇和口腔黏膜的其他疾病"),
    ("K14", "舌疾病"),
    ("M26", "牙颌面异常[包括错颌]与颞下颌关节病 (ICD-10-CM 精细分类)"),
    ("M27", "颌骨疾病 (含干槽症/颌骨坏死 MRONJ/ORN/颌骨炎)"),
    ("S02.5", "外伤性牙折断"),
    ("S03.2", "外伤性牙脱位"),
    ("Z96.5", "牙根及下颌骨种植体在位状态"),
    ("Z98.81", "牙科手术操作后状态"),
]

# 剔除纯美式医疗账单就诊次序 7 位后缀 (A初诊/D复诊/G延迟愈合/K骨不连/P畸形愈合/S后遗症)
US_BILLING_ENCOUNTER_RE = re.compile(r"^S\d{2}\.\d+XX[ADGKPS]$")


def _load_who_base_codes() -> set[str]:
    who_path = TRUSTED_ROOT / "dicts" / "icd10_dental_subset.csv"
    codes: set[str] = set()
    for row in csv.DictReader(who_path.read_text(encoding="utf-8").splitlines()):
        codes.add(row["code_value"].strip())
    return codes


def crawl_nih_dental_icd10() -> tuple[Path, int, dict[str, int]]:
    """抓取全量 NIH ICD-10-CM 口腔编码，剔除纯美式计费后缀，并精确区分重合主码与精细扩展子码。"""
    who_codes = _load_who_base_codes()
    dedup: dict[str, dict[str, Any]] = {}
    dropped_us_billing = 0

    with PoliteHttpClient(min_interval_sec=0.25) as client:
        for prefix, group_zh in DENTAL_ICD10_PREFIXES:
            offset = 0
            page_size = 500
            while True:
                data = client.get_json(
                    NIH_ICD10_API,
                    params={"sf": "code", "terms": prefix, "maxList": page_size, "offset": offset},
                )
                total = int(data[0])
                pairs = data[3] if len(data) > 3 else []
                if not pairs:
                    break

                for code, name in pairs:
                    if not code.startswith(prefix):
                        continue
                    if US_BILLING_ENCOUNTER_RE.match(code):
                        dropped_us_billing += 1
                        continue

                    parent_who = code[:5] if code[:5] in who_codes else (code[:3] if code[:3] in who_codes else None)
                    dedup[code] = {
                        "code_value": code,
                        "category_prefix": prefix,
                        "category_zh": group_zh,
                        "display_name_en": name,
                        "overlaps_who_base": code in who_codes,
                        "parent_who_code": parent_who,
                        "source_url": f"{NIH_ICD10_API}?sf=code&terms={code}",
                        "source_standard": "NIH/NLM Official ICD-10-CM",
                    }

                offset += len(pairs)
                if offset >= total or len(pairs) < page_size:
                    break

    records = [dedup[k] for k in sorted(dedup.keys())]
    overlap_cnt = sum(1 for r in records if r["overlaps_who_base"])
    extension_cnt = len(records) - overlap_cnt
    stats = {
        "total_clean": len(records),
        "who_base_enrichments": overlap_cnt,
        "unique_cm_extensions": extension_cnt,
        "dropped_us_7th_billing_suffix": dropped_us_billing,
    }
    out_path = save_golden_snapshot(
        "nih_icd10cm_dental_full.json",
        source_name="NIH/NLM ICD-10-CM Dental & Maxillofacial Cleaned Codebook",
        publisher="U.S. National Library of Medicine (NIH/NLM Clinical Tables)",
        authority_url=NIH_ICD10_API,
        license_note="Public Domain — U.S. National Library of Medicine Open API",
        records=records,
        extra_meta={"audit_filter_stats": stats},
    )
    return out_path, len(records), stats
