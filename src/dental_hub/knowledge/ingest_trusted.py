"""可信医学字典、权威 SOP、双版本模拟价目与严审黄金爬取数据全量入库流水线（v3.0 零重合严审版）。"""

from __future__ import annotations

import csv
from dataclasses import dataclass
import json
import re
from typing import Any
from uuid import UUID, uuid4

import yaml

from dental_hub.config import get_settings
from dental_hub.db import admin_connection, canonical_sha256
from dental_hub.knowledge.embeddings import reembed_all_knowledge_chunks
from dental_hub.knowledge.manifest import TRUSTED_ROOT, file_sha256, verify_manifest
from dental_hub.knowledge.manifest import (
    CLINICAL_CATEGORY_LABELS,
    CONTRA_RULE_TITLES_ZH,
    SEVERITY_LABELS_ZH,
    normalize_publisher_zh,
    normalize_reviewer_zh,
    resolve_clinical_category,
)

PIPELINE_VERSION = "trusted_ingest_v4.0_zh"


@dataclass
class IngestSummary:
    batch_id: str
    verified_files: int
    raw_records_inserted_or_reused: int
    dictionaries_upserted: int
    dictionary_breakdown: dict[str, int]
    who_icd10_enriched_from_nih: int
    knowledge_chunks_upserted: int
    chunk_breakdown: dict[str, int]
    lineage_links_created: int
    pricing_rows_upserted: int


def _upsert_raw_bronze(
    conn,
    *,
    batch_id: UUID,
    tenant_id: str,
    source_record_id: str,
    payload: dict[str, Any],
    source_system: str = "TRUSTED_DOC",
    is_synthetic: bool = False,
) -> tuple[UUID, str]:
    """幂等写入不可变表 raw_ingestion_records（Tier 1, SYSTEM），严格区分真实黄金源与虚拟模拟源。"""
    sha = canonical_sha256(payload)
    row = conn.execute(
        """
        SELECT raw_id FROM raw_ingestion_records
        WHERE tenant_id = %s AND source_system = %s
          AND source_record_id = %s AND payload_sha256 = %s
        """,
        (tenant_id, source_system, source_record_id, sha),
    ).fetchone()
    if row:
        return row["raw_id"], sha

    inserted = conn.execute(
        """
        INSERT INTO raw_ingestion_records (
            batch_id, tenant_id, source_system, authority_tier, speaker_role,
            source_record_id, desensitized_payload, payload_sha256, is_synthetic
        ) VALUES (%s, %s, %s, 1, 'SYSTEM', %s, %s::jsonb, %s, %s)
        RETURNING raw_id
        """,
        (batch_id, tenant_id, source_system, source_record_id, json.dumps(payload, ensure_ascii=False), sha, is_synthetic),
    ).fetchone()
    return inserted["raw_id"], sha


def _split_markdown_sections(full_markdown: str) -> tuple[dict[str, Any], list[tuple[str, str, int, int]]]:
    fm_match = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n", full_markdown, flags=re.DOTALL)
    if not fm_match:
        raise ValueError("SOP 文档缺少强制 YAML Frontmatter（防无出处自举污染）")

    meta = yaml.safe_load(fm_match.group(1))
    for req_field in ("doc_code", "doc_type", "doc_title", "publisher", "doc_version", "effective_date", "reviewed_by"):
        if not meta.get(req_field):
            raise ValueError(f"SOP 缺少必填权威元数据字段: {req_field}")

    body_offset = fm_match.end()
    body = full_markdown[body_offset:]
    headings = list(re.finditer(r"^##\s+(.+)$", body, flags=re.MULTILINE))

    sections: list[tuple[str, str, int, int]] = []
    if not headings:
        stripped = body.strip()
        start = full_markdown.find(stripped, body_offset)
        sections.append((meta["doc_title"], stripped, start, start + len(stripped)))
        return meta, sections

    for i, m in enumerate(headings):
        heading = m.group(1).strip()
        sec_start_rel = m.start()
        sec_end_rel = headings[i + 1].start() if i + 1 < len(headings) else len(body)
        chunk_text = body[sec_start_rel:sec_end_rel].strip()
        abs_start = full_markdown.find(chunk_text, body_offset + sec_start_rel)
        abs_end = abs_start + len(chunk_text)
        assert full_markdown[abs_start:abs_end] == chunk_text
        sections.append((heading, chunk_text, abs_start, abs_end))

    return meta, sections


def _upsert_dictionary_row(
    conn,
    *,
    code_system: str,
    code_value: str,
    display_name_zh: str,
    aliases: list[str],
    attribute_schema: dict[str, Any],
) -> None:
    conn.execute(
        """
        INSERT INTO specialty_dictionaries (
            specialty, code_system, code_value, display_name_zh, aliases, attribute_schema, is_active
        ) VALUES ('DENTAL', %s, %s, %s, %s::jsonb, %s::jsonb, TRUE)
        ON CONFLICT (specialty, code_system, code_value)
        DO UPDATE SET
            display_name_zh = EXCLUDED.display_name_zh,
            aliases = EXCLUDED.aliases,
            attribute_schema = EXCLUDED.attribute_schema,
            is_active = TRUE
        """,
        (
            code_system,
            code_value[:64],
            display_name_zh[:128],
            json.dumps(aliases, ensure_ascii=False),
            json.dumps(attribute_schema, ensure_ascii=False),
        ),
    )


def _delete_chunks_with_lineage(conn, where_clause: str, params: tuple[Any, ...]) -> None:
    """删除待重建的知识切片前，先级联清理其对应 data_lineage_links，杜绝孤儿血缘行。"""
    conn.execute(
        f"""
        DELETE FROM data_lineage_links
        WHERE target_table = 'medical_knowledge_chunks'
          AND target_record_id IN (
              SELECT chunk_id FROM medical_knowledge_chunks WHERE {where_clause}
          )
        """,
        params,
    )
    conn.execute(f"DELETE FROM medical_knowledge_chunks WHERE {where_clause}", params)


def _deactivate_retired_codes(conn, code_system: str, active_codes: list[str]) -> None:
    """将指定体系中不再属于最新黄金版本的旧码统一软下线（is_active=FALSE），杜绝幽灵旧码残留。"""
    if not active_codes:
        conn.execute(
            "UPDATE specialty_dictionaries SET is_active = FALSE WHERE specialty = 'DENTAL' AND code_system = %s",
            (code_system,),
        )
    else:
        conn.execute(
            """
            UPDATE specialty_dictionaries
            SET is_active = FALSE
            WHERE specialty = 'DENTAL' AND code_system = %s
              AND NOT (code_value = ANY(%s::text[]))
            """,
            (code_system, [c[:64] for c in active_codes]),
        )


def _write_sop(conn, batch_id, sop_path):
    rel_key = sop_path.relative_to(TRUSTED_ROOT).as_posix()
    md_text = sop_path.read_text(encoding="utf-8")
    md_sha_file = file_sha256(sop_path)
    meta, sections = _split_markdown_sections(md_text)
    sop_raw_id, sop_raw_sha = _upsert_raw_bronze(
        conn,
        batch_id=batch_id,
        tenant_id="GLOBAL",
        source_record_id=rel_key,
        payload={"file_sha256": md_sha_file, "raw_markdown": md_text},
    )
    _delete_chunks_with_lineage(
        conn,
        "tenant_id = 'GLOBAL' AND doc_code = %s AND doc_version = %s",
        (meta["doc_code"], meta["doc_version"]),
    )
    sop_cat = resolve_clinical_category(
        doc_code=meta["doc_code"],
        doc_type=meta["doc_type"],
        doc_title=meta["doc_title"],
    )
    for heading, sec_text, abs_start, abs_end in sections:
        inserted_chunk = conn.execute(
            """
            INSERT INTO medical_knowledge_chunks (
                tenant_id, specialty, doc_code, doc_type, doc_title, section_heading,
                publisher, reviewed_by, file_sha256, doc_version, effective_date,
                is_active, content, metadata, embedding
            ) VALUES (
                'GLOBAL', %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s, %s, %s, %s::jsonb, NULL
            ) RETURNING chunk_id
            """,
            (
                meta.get("specialty", "DENTAL"),
                meta["doc_code"],
                meta["doc_type"],
                meta["doc_title"],
                heading,
                normalize_publisher_zh(meta["publisher"]),
                normalize_reviewer_zh(meta["reviewed_by"]),
                md_sha_file,
                meta["doc_version"],
                str(meta["effective_date"]),
                bool(meta.get("is_active", True)),
                sec_text,
                json.dumps(
                    {
                        "source_tier_type": "COMPILED_CLINICAL_SOP",
                        "clinical_category": sop_cat,
                        "clinical_category_label": CLINICAL_CATEGORY_LABELS[sop_cat],
                        "standard_reference": meta.get("standard_reference", ""),
                        "source_file": rel_key,
                        **({"source_url": meta["source_url"]} if meta.get("source_url") else {}),
                    },
                    ensure_ascii=False,
                ),
            ),
        ).fetchone()
        conn.execute(
            """
            INSERT INTO data_lineage_links (
                tenant_id, target_table, target_record_id, raw_id, raw_payload_sha256,
                evidence_quote, char_start, char_end, extractor_model, pipeline_version
            ) VALUES ('GLOBAL', 'medical_knowledge_chunks', %s, %s, %s, %s, %s, %s, 'MARKDOWN_SECTION_SPLITTER_v3', %s)
            """,
            (inserted_chunk["chunk_id"], sop_raw_id, sop_raw_sha, sec_text, abs_start, abs_end, PIPELINE_VERSION),
        )
    return meta['doc_type'], len(sections)


def sync_wisdom_teeth(*, embed=True):
    """仅追加已登记的智齿专题，重复部署保留原片段 ID，不重写其他知识或价目。"""
    verify_manifest()
    batch_id = uuid4()
    codes = []
    added = 0
    paths = sorted((TRUSTED_ROOT / "sops").glob("wisdom_*.md"))
    if not paths:
        raise ValueError("缺少智齿专题文件")
    with admin_connection() as conn, conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('knowledge:wisdom_teeth'))")
        for path in paths:
            meta, parts = _split_markdown_sections(path.read_text(encoding="utf-8"))
            code = meta["doc_code"]
            if not code.startswith("WISDOM-") or code in codes:
                raise ValueError(f"专题编码重复或越界 {code}")
            codes.append(code)
            existing = conn.execute(
                """SELECT file_sha256, section_heading, content, is_active
                   FROM medical_knowledge_chunks WHERE tenant_id='GLOBAL' AND doc_code=%s""",
                (code,),
            ).fetchall()
            if existing:
                expected = {(heading, text) for heading, text, _, _ in parts}
                digest = file_sha256(path)
                if (len(existing) != len(parts)
                        or any(r["file_sha256"] != digest or not r["is_active"] for r in existing)
                        or {(r["section_heading"], r["content"]) for r in existing} != expected):
                    raise ValueError(f"{code} 已有其他版本或不完整，请通过知识版本管理更新")
                continue
            _, n = _write_sop(conn, batch_id, path)
            added += n
    result = {"added": added, "codes": codes}
    if embed:
        result["vectors"] = reembed_all_knowledge_chunks(doc_codes=codes, reindex_hnsw=False)
    return result


def ingest_all_trusted_sources() -> IngestSummary:
    """执行全量 MANIFEST 校验 + 零重合严审入库 + Bronze 存证 + 字段级血缘。"""
    settings = get_settings()
    manifest_map = verify_manifest()
    batch_id = uuid4()

    raw_count = 0
    dict_breakdown: dict[str, int] = {}
    chunk_breakdown: dict[str, int] = {}
    who_enriched_count = 0
    lineage_count = 0
    pricing_count = 0

    def inc_dict(k: str) -> None:
        dict_breakdown[k] = dict_breakdown.get(k, 0) + 1

    def inc_chunk(k: str) -> None:
        chunk_breakdown[k] = chunk_breakdown.get(k, 0) + 1

    with admin_connection() as conn:
        with conn.transaction():
            # 0. 先清零历史上可能残留的孤儿知识血缘行，确保血缘表与有效切片精确 1:1
            conn.execute(
                """
                DELETE FROM data_lineage_links
                WHERE target_table = 'medical_knowledge_chunks'
                  AND target_record_id NOT IN (SELECT chunk_id FROM medical_knowledge_chunks)
                """
            )
            # ---------------------------------------------------------
            # 1. ISO 3950:2016 FDI 牙位字典 (65 条)
            # ---------------------------------------------------------
            fdi_path = TRUSTED_ROOT / "dicts" / "fdi_tooth_codes.json"
            fdi_data = json.loads(fdi_path.read_text(encoding="utf-8"))
            _upsert_raw_bronze(
                conn,
                batch_id=batch_id,
                tenant_id="GLOBAL",
                source_record_id="dicts/fdi_tooth_codes.json",
                payload={"file_sha256": file_sha256(fdi_path), "content": fdi_data},
            )
            raw_count += 1
            _deactivate_retired_codes(conn, "FDI", [i["code_value"] for i in fdi_data["codes"]])
            for item in fdi_data["codes"]:
                _upsert_dictionary_row(
                    conn,
                    code_system="FDI",
                    code_value=item["code_value"],
                    display_name_zh=item["display_name_zh"],
                    aliases=item["aliases"],
                    attribute_schema={
                        "dentition": item["dentition"],
                        "quadrant": item["quadrant"],
                        "display_name_en": item["display_name_en"],
                        "universal_code": item["universal_code"],
                        "palmer_code": item["palmer_code"],
                        "iso_standard": item["iso_standard"],
                    },
                )
                inc_dict("FDI")

            # ---------------------------------------------------------
            # 2. WHO ICD-10 口腔全集 (114 条) —— 预加载 NIH 重合项做无重复合并增强
            # ---------------------------------------------------------
            golden_dir = TRUSTED_ROOT / "golden_crawled"
            nih_path = golden_dir / "nih_icd10cm_dental_full.json"
            nih_env = json.loads(nih_path.read_text(encoding="utf-8")) if nih_path.exists() else None
            nih_overlap_map: dict[str, dict] = {}
            if nih_env:
                for nr in nih_env["records"]:
                    if nr.get("overlaps_who_base"):
                        nih_overlap_map[nr["code_value"]] = nr

            icd_path = TRUSTED_ROOT / "dicts" / "icd10_dental_subset.csv"
            icd_text = icd_path.read_text(encoding="utf-8")
            _upsert_raw_bronze(
                conn,
                batch_id=batch_id,
                tenant_id="GLOBAL",
                source_record_id="dicts/icd10_dental_subset.csv",
                payload={"file_sha256": file_sha256(icd_path), "csv_text": icd_text},
            )
            raw_count += 1
            icd_rows = list(csv.DictReader(icd_text.splitlines()))
            _deactivate_retired_codes(conn, "ICD10", [r["code_value"].strip() for r in icd_rows])
            for row in icd_rows:
                code_val = row["code_value"].strip()
                aliases = [a.strip() for a in row["aliases"].split("|") if a.strip()]
                attr = {
                    "category_code": row["category_code"].strip(),
                    "display_name_en": row["display_name_en"].strip(),
                    "applicable_scope": row["applicable_scope"].strip(),
                    "source_standard": row["source_standard"].strip(),
                }
                if code_val in nih_overlap_map:
                    attr["nih_icd10cm_enrichment"] = {
                        "official_en": nih_overlap_map[code_val]["display_name_en"],
                        "source_url": nih_overlap_map[code_val]["source_url"],
                    }
                    who_enriched_count += 1
                _upsert_dictionary_row(
                    conn,
                    code_system="ICD10",
                    code_value=code_val,
                    display_name_zh=row["display_name_zh"].strip(),
                    aliases=aliases,
                    attribute_schema=attr,
                )
                inc_dict("ICD10")

            # ---------------------------------------------------------
            # 3. 牙面编码与临床体征分级字典 (44 条)
            # ---------------------------------------------------------
            surf_path = TRUSTED_ROOT / "dicts" / "tooth_surfaces_and_signs.json"
            if surf_path.exists():
                surf_data = json.loads(surf_path.read_text(encoding="utf-8"))
                _upsert_raw_bronze(
                    conn,
                    batch_id=batch_id,
                    tenant_id="GLOBAL",
                    source_record_id="dicts/tooth_surfaces_and_signs.json",
                    payload={"file_sha256": file_sha256(surf_path), "content": surf_data},
                )
                raw_count += 1
                surfaces = surf_data.get("tooth_surfaces", [])
                signs = surf_data.get("clinical_signs", [])
                _deactivate_retired_codes(conn, "TOOTH_SURFACE", [s["code_value"] for s in surfaces])
                _deactivate_retired_codes(conn, "CLINICAL_SIGN", [sg["code_value"] for sg in signs])
                for s in surfaces:
                    _upsert_dictionary_row(
                        conn,
                        code_system="TOOTH_SURFACE",
                        code_value=s["code_value"],
                        display_name_zh=s["display_name_zh"],
                        aliases=[s["abbr"], *s.get("aliases", [])],
                        attribute_schema={"abbr": s["abbr"], "display_name_en": s["display_name_en"]},
                    )
                    inc_dict("TOOTH_SURFACE")
                for sg in signs:
                    _upsert_dictionary_row(
                        conn,
                        code_system="CLINICAL_SIGN",
                        code_value=sg["code_value"],
                        display_name_zh=sg["display_name_zh"],
                        aliases=sg.get("aliases", []),
                        attribute_schema={"group": sg["group"], "criteria": sg["criteria"]},
                    )
                    inc_dict("CLINICAL_SIGN")

            # ---------------------------------------------------------
            # 4. 口腔 8 大亚专科临床操作字典 (68 条)
            # ---------------------------------------------------------
            proc_path = TRUSTED_ROOT / "dicts" / "dental_procedures.json"
            proc_data = json.loads(proc_path.read_text(encoding="utf-8"))
            _upsert_raw_bronze(
                conn,
                batch_id=batch_id,
                tenant_id="GLOBAL",
                source_record_id="dicts/dental_procedures.json",
                payload={"file_sha256": file_sha256(proc_path), "content": proc_data},
            )
            raw_count += 1
            _deactivate_retired_codes(conn, "DENTAL_PROC", [p["code_value"] for p in proc_data["procedures"]])
            for proc in proc_data["procedures"]:
                _upsert_dictionary_row(
                    conn,
                    code_system="DENTAL_PROC",
                    code_value=proc["code_value"],
                    display_name_zh=proc["display_name_zh"],
                    aliases=proc["aliases"],
                    attribute_schema={
                        "category": proc["category"],
                        "requires_billing_match": proc.get("requires_billing_match", False),
                        "requires_material_batch": proc.get("requires_material_batch", False),
                        "is_irreversible": proc.get("is_irreversible", False),
                        "forbids_subsequent_codes": proc.get("forbids_subsequent_codes", []),
                    },
                )
                inc_dict("DENTAL_PROC")

            # ---------------------------------------------------------
            # 4.5 口腔高危过敏原/全身慢病/高危用药本体字典 (40 条)
            # ---------------------------------------------------------
            risk_path = TRUSTED_ROOT / "dicts" / "dental_allergens_and_risks.json"
            if risk_path.exists():
                risk_data = json.loads(risk_path.read_text(encoding="utf-8"))
                _upsert_raw_bronze(
                    conn,
                    batch_id=batch_id,
                    tenant_id="GLOBAL",
                    source_record_id="dicts/dental_allergens_and_risks.json",
                    payload={"file_sha256": file_sha256(risk_path), "content": risk_data},
                )
                raw_count += 1
                risk_entities = risk_data.get("risk_entities", [])
                _deactivate_retired_codes(conn, "ALLERGEN_RISK", [r["code_value"] for r in risk_entities])
                for r in risk_entities:
                    _upsert_dictionary_row(
                        conn,
                        code_system="ALLERGEN_RISK",
                        code_value=r["code_value"],
                        display_name_zh=r["display_name_zh"],
                        aliases=r.get("aliases", []),
                        attribute_schema={
                            "risk_category": r["risk_category"],
                            "severity": r["severity"],
                            "alert_code": r["alert_code"],
                            "clinical_note": r["clinical_note"],
                        },
                    )
                    inc_dict("ALLERGEN_RISK")

            # ---------------------------------------------------------
            # 4.6 口腔种植学国际/国内黄金权威词典（ITI / EFP S3 / EAO / T/CHSA，71 条）
            # ---------------------------------------------------------
            implant_dict_path = TRUSTED_ROOT / "dicts" / "implantology_golden_dictionary.json"
            if implant_dict_path.exists():
                imp_data = json.loads(implant_dict_path.read_text(encoding="utf-8"))
                _upsert_raw_bronze(
                    conn,
                    batch_id=batch_id,
                    tenant_id="GLOBAL",
                    source_record_id="dicts/implantology_golden_dictionary.json",
                    payload={"file_sha256": file_sha256(implant_dict_path), "content": imp_data},
                )
                raw_count += 1
                imp_entries = imp_data.get("entries", [])
                _deactivate_retired_codes(conn, "IMPLANT_ITI_EFP", [e["code_value"] for e in imp_entries])
                for e in imp_entries:
                    _upsert_dictionary_row(
                        conn,
                        code_system="IMPLANT_ITI_EFP",
                        code_value=e["code_value"],
                        display_name_zh=e["display_name_zh"],
                        aliases=e.get("aliases", []),
                        attribute_schema={
                            "domain": e.get("domain", "口腔种植"),
                            "display_name_en": e.get("display_name_en", ""),
                            "clinical_criteria": e.get("clinical_criteria", ""),
                            "authority_source": e.get("authority_source", ""),
                            "citation_url": e.get("citation_url", ""),
                        },
                    )
                    inc_dict("IMPLANT_ITI_EFP")

            # ---------------------------------------------------------
            # 4.7 口腔正畸学（牙齿矫正）国际/国内黄金权威词典（AAO / Cochrane / T/CHSA，52 条）
            # ---------------------------------------------------------
            ortho_dict_path = TRUSTED_ROOT / "dicts" / "orthodontics_golden_dictionary.json"
            if ortho_dict_path.exists():
                ortho_data = json.loads(ortho_dict_path.read_text(encoding="utf-8"))
                _upsert_raw_bronze(
                    conn,
                    batch_id=batch_id,
                    tenant_id="GLOBAL",
                    source_record_id="dicts/orthodontics_golden_dictionary.json",
                    payload={"file_sha256": file_sha256(ortho_dict_path), "content": ortho_data},
                )
                raw_count += 1
                ortho_entries = ortho_data.get("entries", [])
                _deactivate_retired_codes(conn, "ORTHO_AAO_CHSA", [e["code_value"] for e in ortho_entries])
                for e in ortho_entries:
                    _upsert_dictionary_row(
                        conn,
                        code_system="ORTHO_AAO_CHSA",
                        code_value=e["code_value"],
                        display_name_zh=e["display_name_zh"],
                        aliases=e.get("aliases", []),
                        attribute_schema={
                            "domain": e.get("domain", "牙齿矫正"),
                            "display_name_en": e.get("display_name_en", ""),
                            "clinical_criteria": e.get("clinical_criteria", ""),
                            "authority_source": e.get("authority_source", ""),
                            "citation_url": e.get("citation_url", ""),
                        },
                    )
                    inc_dict("ORTHO_AAO_CHSA")

            # ---------------------------------------------------------
            # 5. 权威高危临床禁忌规则库 (26 条)
            # ---------------------------------------------------------
            contra_path = TRUSTED_ROOT / "rules" / "clinical_contraindications.json"
            contra_text = contra_path.read_text(encoding="utf-8")
            contra_data = json.loads(contra_text)
            contra_sha_file = file_sha256(contra_path)
            contra_raw_id, contra_raw_sha = _upsert_raw_bronze(
                conn,
                batch_id=batch_id,
                tenant_id="GLOBAL",
                source_record_id="rules/clinical_contraindications.json",
                payload={"file_sha256": contra_sha_file, "raw_text": contra_text},
            )
            raw_count += 1
            c_meta = contra_data["metadata"]
            _deactivate_retired_codes(conn, "CONTRA_RULE", [r["rule_id"] for r in contra_data["rules"]])
            _delete_chunks_with_lineage(conn, "tenant_id = 'GLOBAL' AND doc_type = 'CONTRAINDICATION'", ())

            for rule in contra_data["rules"]:
                sev_zh = SEVERITY_LABELS_ZH.get(rule["severity"], "临床警示")
                rule_title_zh = CONTRA_RULE_TITLES_ZH.get(rule["rule_id"]) or rule["citation"]
                _upsert_dictionary_row(
                    conn,
                    code_system="CONTRA_RULE",
                    code_value=rule["rule_id"],
                    display_name_zh=f"【{sev_zh}】{rule_title_zh}"[:128],
                    aliases=rule["trigger_patient_keywords"],
                    attribute_schema={
                        **rule,
                        "severity_zh": sev_zh,
                        "title_zh": rule_title_zh,
                        "authority_source": rule["citation"],
                    },
                )
                inc_dict("CONTRA_RULE")

                guidance = rule["clinical_guidance"]
                start_pos = contra_text.find(guidance)
                end_pos = start_pos + len(guidance) if start_pos >= 0 else None
                chunk_content = (
                    f"【{sev_zh}】{rule_title_zh}\n"
                    f"触发患者高危特征：{'、'.join(rule['trigger_patient_keywords'])}\n"
                    f"拦截禁用建议词：{'、'.join(rule['blocked_recommendation_keywords'])}\n"
                    f"权威临床处置指引：{guidance}\n"
                    f"权威依据：{rule['citation']}"
                )
                inserted_chunk = conn.execute(
                    """
                    INSERT INTO medical_knowledge_chunks (
                        tenant_id, specialty, doc_code, doc_type, doc_title, section_heading,
                        publisher, reviewed_by, file_sha256, doc_version, effective_date,
                        is_active, content, metadata, embedding
                    ) VALUES (
                        'GLOBAL', 'DENTAL', %s, 'CONTRAINDICATION', '口腔高危药物过敏、种植正畸与全身疾病临床禁忌红线库', %s,
                        %s, %s, %s, %s, %s, TRUE, %s, %s::jsonb, NULL
                    ) RETURNING chunk_id
                    """,
                    (
                        c_meta["document_code"],
                        rule_title_zh[:255],
                        normalize_publisher_zh(c_meta["publisher"]),
                        normalize_reviewer_zh(c_meta["reviewed_by"]),
                        contra_sha_file,
                        c_meta["version"],
                        c_meta["effective_date"],
                        chunk_content,
                        json.dumps(
                            {
                                "source_tier_type": "COMPILED_CLINICAL_RULE",
                                "clinical_category": "CONTRAINDICATION",
                                "clinical_category_label": CLINICAL_CATEGORY_LABELS["CONTRAINDICATION"],
                                "rule_id": rule["rule_id"],
                                "severity": rule["severity"],
                                "severity_zh": sev_zh,
                                "citation": rule["citation"],
                            },
                            ensure_ascii=False,
                        ),
                    ),
                ).fetchone()
                inc_chunk("CONTRAINDICATION")
                conn.execute(
                    """
                    INSERT INTO data_lineage_links (
                        tenant_id, target_table, target_record_id, raw_id, raw_payload_sha256,
                        evidence_quote, char_start, char_end, extractor_model, pipeline_version
                    ) VALUES ('GLOBAL', 'medical_knowledge_chunks', %s, %s, %s, %s, %s, %s, 'RULE_ENGINE_v3', %s)
                    """,
                    (inserted_chunk["chunk_id"], contra_raw_id, contra_raw_sha, guidance, start_pos if start_pos >= 0 else None, end_pos, PIPELINE_VERSION),
                )
                lineage_count += 1

            # ---------------------------------------------------------
            # 6. 16 篇中文权威临床 SOP / 种植正畸深度指南（明确标注临床专科分类）
            # ---------------------------------------------------------
            for sop_path in sorted((TRUSTED_ROOT / "sops").glob("*.md")):
                doc_type, count = _write_sop(conn, batch_id, sop_path)
                raw_count += 1
                chunk_breakdown[doc_type] = chunk_breakdown.get(doc_type, 0) + count
                lineage_count += count

            # ---------------------------------------------------------
            # 7. 官方黄金爬虫严审数据入库（全中文化展示 + 零重合 + 退役软下线）
            # ---------------------------------------------------------
            # 7.1 NIH ICD-10-CM（仅入库非 WHO 重合的精细临床扩展子码，0 重合！）
            if nih_env:
                nih_sha = file_sha256(nih_path)
                _upsert_raw_bronze(
                    conn,
                    batch_id=batch_id,
                    tenant_id="GLOBAL",
                    source_record_id="golden_crawled/nih_icd10cm_dental_full.json",
                    payload={"file_sha256": nih_sha, "metadata": nih_env["metadata"], "record_count": len(nih_env["records"])},
                    source_system="GOLDEN_API_NIH",
                )
                raw_count += 1
                unique_cm = [r for r in nih_env["records"] if not r.get("overlaps_who_base")]
                _deactivate_retired_codes(conn, "ICD10_CM_NIH", [r["code_value"] for r in unique_cm])
                for r in unique_cm:
                    zh_name = (r.get("display_name_zh") or r["display_name_en"]).strip()
                    _upsert_dictionary_row(
                        conn,
                        code_system="ICD10_CM_NIH",
                        code_value=r["code_value"],
                        display_name_zh=zh_name[:128],
                        aliases=[r["category_zh"], r["category_prefix"], r["display_name_en"]],
                        attribute_schema={
                            **r,
                            "authority_source": "美国国立卫生研究院 NIH ICD-10-CM 口腔疾病细目",
                        },
                    )
                    inc_dict("ICD10_CM_NIH")

            # 7.2 FDA 21 CFR Part 872 口腔器械分类（全中文器械标准名）
            dev_path = golden_dir / "openfda_dental_devices_21cfr872.json"
            if dev_path.exists():
                dev_env = json.loads(dev_path.read_text(encoding="utf-8"))
                dev_sha = file_sha256(dev_path)
                _upsert_raw_bronze(
                    conn,
                    batch_id=batch_id,
                    tenant_id="GLOBAL",
                    source_record_id="golden_crawled/openfda_dental_devices_21cfr872.json",
                    payload={"file_sha256": dev_sha, "metadata": dev_env["metadata"], "record_count": len(dev_env["records"])},
                    source_system="GOLDEN_API_FDA",
                )
                raw_count += 1
                _deactivate_retired_codes(conn, "FDA_DEVICE_DE", [r["code_value"] for r in dev_env["records"]])
                dev_class_zh_map = {"1": "Ⅰ类器械", "2": "Ⅱ类器械", "3": "Ⅲ类高风险器械", "N": "豁免类器械", "U": "未分级器械"}
                for r in dev_env["records"]:
                    cls_zh = dev_class_zh_map.get(str(r.get("device_class", "")).strip().upper(), "口腔器械")
                    dev_zh = (r.get("device_name_zh") or r["device_name"]).strip()
                    spec_zh = (r.get("specialty_zh") or "通用口腔器械").strip()
                    _upsert_dictionary_row(
                        conn,
                        code_system="FDA_DEVICE_DE",
                        code_value=r["code_value"],
                        display_name_zh=f"{dev_zh}（{cls_zh}）"[:128],
                        aliases=[spec_zh, cls_zh, r["product_code"], r["regulation_number"]],
                        attribute_schema={
                            **r,
                            "device_class_zh": cls_zh,
                            "authority_source": f"美国食药监局 FDA 口腔器械分类 ({r['regulation_number']})",
                        },
                    )
                    inc_dict("FDA_DEVICE_DE")

            # 7.3 FDA 精准给药途径口腔处方药物 SPL + NIH RxNorm（全中文临床说明书）
            drug_path = golden_dir / "openfda_dental_drug_labels.json"
            if drug_path.exists():
                drug_env = json.loads(drug_path.read_text(encoding="utf-8"))
                drug_sha = file_sha256(drug_path)
                d_raw_id, d_raw_sha = _upsert_raw_bronze(
                    conn,
                    batch_id=batch_id,
                    tenant_id="GLOBAL",
                    source_record_id="golden_crawled/openfda_dental_drug_labels.json",
                    payload={"file_sha256": drug_sha, "metadata": drug_env["metadata"], "record_count": len(drug_env["records"])},
                    source_system="GOLDEN_API_FDA",
                )
                raw_count += 1
                _deactivate_retired_codes(conn, "FDA_DRUG_LABEL", [r["drug_code"] for r in drug_env["records"]])
                _delete_chunks_with_lineage(conn, "tenant_id = 'GLOBAL' AND doc_type = 'FDA_DRUG_LABEL'", ())

                for r in drug_env["records"]:
                    drug_class_zh = r.get("dental_drug_class_zh") or "口腔临床常用处方药"
                    routes_zh = "、".join(r.get("routes_zh") or r.get("routes") or ["口服"])
                    _upsert_dictionary_row(
                        conn,
                        code_system="FDA_DRUG_LABEL",
                        code_value=r["drug_code"],
                        display_name_zh=r["display_name_zh"][:128],
                        aliases=[drug_class_zh, routes_zh, r["generic_name_en"], *r.get("brand_names", [])[:3]],
                        attribute_schema={
                            "dental_drug_class": r["dental_drug_class"],
                            "dental_drug_class_zh": drug_class_zh,
                            "generic_name_en": r["generic_name_en"],
                            "routes": r.get("routes", []),
                            "routes_zh": r.get("routes_zh", []),
                            "product_type": r.get("product_type", ""),
                            "rxcui": r["rxcui"],
                            "spl_set_id": r["spl_set_id"],
                            "source_url": r["source_url"],
                            "clinical_criteria": (r.get("contraindications_zh") or "")[:360],
                            "authority_source": "美国食药监局（FDA 处方说明书）与 NIH RxNorm",
                        },
                    )
                    inc_dict("FDA_DRUG_LABEL")

                    parts = [
                        f"药品名称：{r['display_name_zh']} | 给药途径：{routes_zh} | 药理分类：{drug_class_zh}",
                    ]
                    if r.get("boxed_warning_zh"):
                        parts.append(f"【黑框安全警告】{r['boxed_warning_zh']}")
                    if r.get("contraindications_zh"):
                        parts.append(f"【临床禁忌症】{r['contraindications_zh']}")
                    elif r.get("contraindications"):
                        parts.append(f"【临床禁忌症】{r['contraindications']}")
                    if r.get("warnings_zh"):
                        parts.append(f"【警告与注意事项】{r['warnings_zh']}")
                    elif r.get("warnings_and_precautions"):
                        parts.append(f"【警告与注意事项】{r['warnings_and_precautions']}")
                    if r.get("interactions_zh"):
                        parts.append(f"【药物相互作用】{r['interactions_zh']}")
                    if r.get("pregnancy_zh"):
                        parts.append(f"【妊娠与哺乳期】{r['pregnancy_zh']}")
                    if r.get("dosage_zh"):
                        parts.append(f"【用法用量参考】{r['dosage_zh']}")
                    content = "\n".join(parts)
                    inserted_d = conn.execute(
                        """
                        INSERT INTO medical_knowledge_chunks (
                            tenant_id, specialty, doc_code, doc_type, doc_title, section_heading,
                            publisher, reviewed_by, file_sha256, doc_version, effective_date,
                            is_active, content, metadata, embedding
                        ) VALUES (
                            'GLOBAL', 'DENTAL', %s, 'FDA_DRUG_LABEL', %s, %s,
                            %s, %s, %s, %s, CURRENT_DATE,
                            TRUE, %s, %s::jsonb, NULL
                        ) RETURNING chunk_id
                        """,
                        (
                            r["drug_code"],
                            f"口腔处方药说明书：{r['display_name_zh']}",
                            drug_class_zh,
                            normalize_publisher_zh(drug_env["metadata"]["publisher"]),
                            normalize_reviewer_zh("golden_api_verified"),
                            drug_sha,
                            r.get("effective_time") or "FDA-SPL-LATEST",
                            content,
                            json.dumps(
                                {
                                    "source_tier_type": "PRIMARY_GOLDEN_API",
                                    "clinical_category": "ANESTHESIA_MED",
                                    "clinical_category_label": CLINICAL_CATEGORY_LABELS["ANESTHESIA_MED"],
                                    "generic_name_en": r["generic_name_en"],
                                    "dental_drug_class_zh": drug_class_zh,
                                    "routes": r.get("routes", []),
                                    "routes_zh": r.get("routes_zh", []),
                                    "spl_set_id": r["spl_set_id"],
                                    "source_url": r["source_url"],
                                    "rxcui": r["rxcui"],
                                },
                                ensure_ascii=False,
                            ),
                        ),
                    ).fetchone()
                    inc_chunk("FDA_DRUG_LABEL")
                    conn.execute(
                        """
                        INSERT INTO data_lineage_links (
                            tenant_id, target_table, target_record_id, raw_id, raw_payload_sha256,
                            evidence_quote, char_start, char_end, extractor_model, pipeline_version
                        ) VALUES ('GLOBAL', 'medical_knowledge_chunks', %s, %s, %s, %s, NULL, NULL, 'OPENFDA_RXNORM_v2', %s)
                        """,
                        (inserted_d["chunk_id"], d_raw_id, d_raw_sha, f"SPL:{r['spl_set_id']} | {r['source_url']}", PIPELINE_VERSION),
                    )
                    lineage_count += 1

            # 7.4 FDA 口腔高值器械官方召回警示 (2018-2026，全中文安全通告)
            rec_path = golden_dir / "openfda_dental_device_recalls.json"
            if rec_path.exists():
                rec_env = json.loads(rec_path.read_text(encoding="utf-8"))
                rec_sha = file_sha256(rec_path)
                r_raw_id, r_raw_sha = _upsert_raw_bronze(
                    conn,
                    batch_id=batch_id,
                    tenant_id="GLOBAL",
                    source_record_id="golden_crawled/openfda_dental_device_recalls.json",
                    payload={"file_sha256": rec_sha, "metadata": rec_env["metadata"], "record_count": len(rec_env["records"])},
                    source_system="GOLDEN_API_FDA",
                )
                raw_count += 1
                _delete_chunks_with_lineage(conn, "tenant_id = 'GLOBAL' AND doc_type = 'FDA_DEVICE_RECALL'", ())
                for r in rec_env["records"]:
                    firm_zh = (r.get("recalling_firm_zh") or r["recalling_firm"]).strip()
                    root_zh = (r.get("root_cause_zh") or "工艺与质量控制").strip()
                    prod_zh = (r.get("product_description_zh") or r["product_description"]).strip()
                    reason_zh = (r.get("reason_for_recall_zh") or r["reason_for_recall"]).strip()
                    title_zh = (r.get("title_zh") or f"{firm_zh} 口腔器械召回预警").strip()
                    rec_cat = resolve_clinical_category(
                        doc_type="FDA_DEVICE_RECALL",
                        doc_title=title_zh,
                        content=f"{prod_zh} {reason_zh}",
                        metadata={"clinical_category": r.get("clinical_category"), "product_code": r["product_code"]},
                    )
                    content = (
                        f"召回事件编号：#{r['res_event_number']} | 监管产品码：{r['product_code']} | 发起日期：{r['event_date_initiated']}\n"
                        f"生产企业：{firm_zh} | 根因分类：{root_zh}\n"
                        f"【涉事产品】{prod_zh}\n"
                        f"【召回原因与临床排查提示】{reason_zh}"
                    )
                    inserted_rec = conn.execute(
                        """
                        INSERT INTO medical_knowledge_chunks (
                            tenant_id, specialty, doc_code, doc_type, doc_title, section_heading,
                            publisher, reviewed_by, file_sha256, doc_version, effective_date,
                            is_active, content, metadata, embedding
                        ) VALUES (
                            'GLOBAL', 'DENTAL', %s, 'FDA_DEVICE_RECALL', %s, %s,
                            %s, %s, %s, %s, CURRENT_DATE,
                            TRUE, %s, %s::jsonb, NULL
                        ) RETURNING chunk_id
                        """,
                        (
                            r["recall_id"][:64],
                            f"器械召回预警：{title_zh}"[:255],
                            f"{root_zh} · 监管码 {r['product_code']}"[:255],
                            normalize_publisher_zh(rec_env["metadata"]["publisher"]),
                            normalize_reviewer_zh("golden_api_verified"),
                            rec_sha,
                            r["event_date_initiated"] or "FDA-RECALL",
                            content,
                            json.dumps(
                                {
                                    "source_tier_type": "PRIMARY_GOLDEN_API",
                                    "clinical_category": rec_cat,
                                    "clinical_category_label": CLINICAL_CATEGORY_LABELS[rec_cat],
                                    "product_code": r["product_code"],
                                    "recalling_firm_zh": firm_zh,
                                    "source_url": r["source_url"],
                                },
                                ensure_ascii=False,
                            ),
                        ),
                    ).fetchone()
                    inc_chunk("FDA_DEVICE_RECALL")
                    conn.execute(
                        """
                        INSERT INTO data_lineage_links (
                            tenant_id, target_table, target_record_id, raw_id, raw_payload_sha256,
                            evidence_quote, char_start, char_end, extractor_model, pipeline_version
                        ) VALUES ('GLOBAL', 'medical_knowledge_chunks', %s, %s, %s, %s, NULL, NULL, 'OPENFDA_RECALL_v1', %s)
                        """,
                        (inserted_rec["chunk_id"], r_raw_id, r_raw_sha, f"RES:{r['res_event_number']} | {r['source_url']}", PIPELINE_VERSION),
                    )
                    lineage_count += 1

            # 7.5 NCBI PubMed (2017-2026) 现行权威指南 + Cochrane Level 1A 综述（全中文编译）
            pm_path = golden_dir / "pubmed_dental_guidelines_corpus.json"
            if pm_path.exists():
                pm_env = json.loads(pm_path.read_text(encoding="utf-8"))
                pm_sha = file_sha256(pm_path)
                pm_raw_id, pm_raw_sha = _upsert_raw_bronze(
                    conn,
                    batch_id=batch_id,
                    tenant_id="GLOBAL",
                    source_record_id="golden_crawled/pubmed_dental_guidelines_corpus.json",
                    payload={"file_sha256": pm_sha, "metadata": pm_env["metadata"], "record_count": len(pm_env["records"])},
                    source_system="GOLDEN_API_PUBMED",
                )
                raw_count += 1
                _delete_chunks_with_lineage(conn, "tenant_id = 'GLOBAL' AND doc_type = 'PUBMED_GUIDELINE'", ())
                for r in pm_env["records"]:
                    title_zh = (r.get("title_zh") or r["title"]).strip()
                    abs_zh = (r.get("abstract_zh") or r["abstract"]).strip()
                    ev_zh = r.get("evidence_level_zh") or (
                        "Cochrane 1A 级系统综述" if r.get("evidence_level") == "LEVEL_1A_COCHRANE" else "国际同行评审临床指南"
                    )
                    dom_zh = r.get("topic_domain_zh") or "口腔循证医学指南"
                    pm_cat = resolve_clinical_category(
                        doc_type="PUBMED_GUIDELINE",
                        doc_title=title_zh,
                        content=abs_zh,
                        metadata={"clinical_category": r.get("clinical_category"), "topic_domain": r["topic_domain"]},
                    )
                    content = (
                        f"临床文献：{title_zh}\n"
                        f"证据等级：{ev_zh} | 专科方向：{dom_zh} | 发表年份：{r['pub_year']} 年\n"
                        f"权威溯源：PMID {r['pmid']}{(' | DOI ' + r['doi']) if r.get('doi') else ''}\n"
                        f"【中文循证摘要与临床结论】\n{abs_zh}"
                    )
                    inserted_pm = conn.execute(
                        """
                        INSERT INTO medical_knowledge_chunks (
                            tenant_id, specialty, doc_code, doc_type, doc_title, section_heading,
                            publisher, reviewed_by, file_sha256, doc_version, effective_date,
                            is_active, content, metadata, embedding
                        ) VALUES (
                            'GLOBAL', 'DENTAL', %s, 'PUBMED_GUIDELINE', %s, %s,
                            %s, %s, %s, %s, CURRENT_DATE,
                            TRUE, %s, %s::jsonb, NULL
                        ) RETURNING chunk_id
                        """,
                        (
                            f"PMID-{r['pmid']}",
                            title_zh[:255],
                            f"{ev_zh} · {dom_zh}"[:255],
                            normalize_publisher_zh(f"NCBI PubMed / {r['journal']}")[:128],
                            normalize_reviewer_zh("golden_api_verified"),
                            pm_sha,
                            r["pub_year"] or "PUBMED",
                            content,
                            json.dumps(
                                {
                                    "source_tier_type": "PRIMARY_GOLDEN_API",
                                    "clinical_category": pm_cat,
                                    "clinical_category_label": CLINICAL_CATEGORY_LABELS[pm_cat],
                                    "evidence_level": r.get("evidence_level"),
                                    "evidence_level_zh": ev_zh,
                                    "topic_domain": r["topic_domain"],
                                    "topic_domain_zh": dom_zh,
                                    "title_en": r["title"],
                                    "journal": r["journal"],
                                    "pmid": r["pmid"],
                                    "doi": r["doi"],
                                    "source_url": r["source_url"],
                                },
                                ensure_ascii=False,
                            ),
                        ),
                    ).fetchone()
                    inc_chunk("PUBMED_GUIDELINE")
                    conn.execute(
                        """
                        INSERT INTO data_lineage_links (
                            tenant_id, target_table, target_record_id, raw_id, raw_payload_sha256,
                            evidence_quote, char_start, char_end, extractor_model, pipeline_version
                        ) VALUES ('GLOBAL', 'medical_knowledge_chunks', %s, %s, %s, %s, NULL, NULL, 'PUBMED_COCHRANE_v2', %s)
                        """,
                        (inserted_pm["chunk_id"], pm_raw_id, pm_raw_sha, f"PMID:{r['pmid']} | {r['source_url']}", PIPELINE_VERSION),
                    )
                    lineage_count += 1

            # 7.6 EMBL-EBI OLS4 OHD 口腔健康与疾病标准本体（全中文标准术语）
            ohd_path = golden_dir / "ebi_ohd_oral_ontology.json"
            if ohd_path.exists():
                ohd_env = json.loads(ohd_path.read_text(encoding="utf-8"))
                ohd_sha = file_sha256(ohd_path)
                _upsert_raw_bronze(
                    conn,
                    batch_id=batch_id,
                    tenant_id="GLOBAL",
                    source_record_id="golden_crawled/ebi_ohd_oral_ontology.json",
                    payload={"file_sha256": ohd_sha, "metadata": ohd_env["metadata"], "record_count": len(ohd_env["records"])},
                    source_system="GOLDEN_API_EBI_OHD",
                )
                raw_count += 1
                _deactivate_retired_codes(conn, "OHD_ONTOLOGY", [r["code_value"] for r in ohd_env["records"]])
                for r in ohd_env["records"]:
                    label_zh = (r.get("label_zh") or r["label_en"]).strip()
                    def_zh = (r.get("definition_zh") or r.get("definition_en") or "").strip()
                    _upsert_dictionary_row(
                        conn,
                        code_system="OHD_ONTOLOGY",
                        code_value=r["code_value"],
                        display_name_zh=label_zh[:128],
                        aliases=[r["label_en"], *r.get("synonyms", [])[:4]],
                        attribute_schema={
                            **r,
                            "clinical_criteria": def_zh,
                            "authority_source": "欧洲生物信息研究所 EBI 口腔健康与疾病本体（OHD）",
                        },
                    )
                    inc_dict("OHD_ONTOLOGY")

            # 7.7 中华口腔医学会原子标准（仅当存在严格原子标准文件时激活，否则软下线旧公告标题）
            csa_path = golden_dir / "csa_cndent_public_standards.json"
            if csa_path.exists():
                csa_env = json.loads(csa_path.read_text(encoding="utf-8"))
                csa_sha = file_sha256(csa_path)
                _upsert_raw_bronze(
                    conn,
                    batch_id=batch_id,
                    tenant_id="GLOBAL",
                    source_record_id="golden_crawled/csa_cndent_public_standards.json",
                    payload={"file_sha256": csa_sha, "metadata": csa_env["metadata"], "record_count": len(csa_env["records"])},
                    source_system="GOLDEN_WEB_CSA",
                )
                raw_count += 1
                _deactivate_retired_codes(conn, "CSA_STANDARD", [r["standard_code"] for r in csa_env["records"]])
                for r in csa_env["records"]:
                    _upsert_dictionary_row(
                        conn,
                        code_system="CSA_STANDARD",
                        code_value=r["standard_code"],
                        display_name_zh=r["title_zh"][:128],
                        aliases=[r["standard_code"]],
                        attribute_schema=r,
                    )
                    inc_dict("CSA_STANDARD")
            else:
                _deactivate_retired_codes(conn, "CSA_STANDARD", [])

            # ---------------------------------------------------------
            # 8. 双版本院内模拟测试价目表（强制 is_synthetic=TRUE 与真实黄金源物理隔离！）
            # ---------------------------------------------------------
            tenant_id = settings.default_tenant_id
            for price_path in sorted((TRUSTED_ROOT / "pricing").glob("*.csv")):
                rel_key = price_path.relative_to(TRUSTED_ROOT).as_posix()
                csv_text = price_path.read_text(encoding="utf-8")
                price_sha_file = file_sha256(price_path)
                p_raw_id, p_raw_sha = _upsert_raw_bronze(
                    conn,
                    batch_id=batch_id,
                    tenant_id=tenant_id,
                    source_record_id=rel_key,
                    payload={"file_sha256": price_sha_file, "csv_text": csv_text},
                    source_system="MOCK_CLINIC_PRICING",
                    is_synthetic=True,
                )
                raw_count += 1

                for row in csv.DictReader(csv_text.splitlines()):
                    is_active = row["is_active"].strip().lower() == "true"
                    stock_val = int(row["available_stock"]) if row["available_stock"].strip() else None
                    promo_val = float(row["promo_price"]) if row["promo_price"].strip() else None
                    promo_until = row["promo_valid_until"].strip() or None

                    inserted_price = conn.execute(
                        """
                        INSERT INTO branch_pricing_and_inventory (
                            tenant_id, branch_id, specialty, category, item_code, item_name,
                            brand, spec_model, standard_price, promo_price, promo_valid_until,
                            available_stock, safety_stock_threshold, price_version, effective_date, is_active
                        ) VALUES (
                            %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s
                        )
                        ON CONFLICT (tenant_id, branch_id, item_code, price_version)
                        DO UPDATE SET
                            item_name = EXCLUDED.item_name,
                            standard_price = EXCLUDED.standard_price,
                            promo_price = EXCLUDED.promo_price,
                            available_stock = EXCLUDED.available_stock,
                            is_active = EXCLUDED.is_active,
                            synced_at = NOW()
                        RETURNING record_id
                        """,
                        (
                            tenant_id,
                            row["branch_id"].strip(),
                            row["specialty"].strip(),
                            row["category"].strip(),
                            row["item_code"].strip(),
                            row["item_name"].strip(),
                            row["brand"].strip() or None,
                            row["spec_model"].strip() or None,
                            float(row["standard_price"]),
                            promo_val,
                            promo_until,
                            stock_val,
                            int(row["safety_stock_threshold"]),
                            row["price_version"].strip(),
                            row["effective_date"].strip(),
                            is_active,
                        ),
                    ).fetchone()
                    pricing_count += 1

                    doc_code = f"PRICE-{row['branch_id'].strip()}-{row['item_code'].strip()}"
                    _delete_chunks_with_lineage(
                        conn,
                        "tenant_id = %s AND doc_code = %s AND doc_version = %s",
                        (tenant_id, doc_code, row["price_version"].strip()),
                    )
                    price_chunk_text = (
                        f"项目: {row['item_name']} | 品牌: {row['brand']} | 规格: {row['spec_model']} | "
                        f"标准价: {row['standard_price']}元 | 当前活动价: {row['promo_price']}元 | "
                        f"版本: {row['price_version']} | 状态: {'生效中' if is_active else '已作废过期'}"
                    )
                    inserted_pchunk = conn.execute(
                        """
                        INSERT INTO medical_knowledge_chunks (
                            tenant_id, specialty, doc_code, doc_type, doc_title, section_heading,
                            publisher, reviewed_by, file_sha256, doc_version, effective_date,
                            is_active, content, metadata, embedding
                        ) VALUES (
                            %s, %s, %s, 'PRICE_POLICY', %s, %s,
                            '院务医疗定价委员会', '院内医疗质控审定', %s, %s, %s,
                            %s, %s, %s::jsonb, NULL
                        ) RETURNING chunk_id
                        """,
                        (
                            tenant_id,
                            row["specialty"].strip(),
                            doc_code,
                            f"{row['branch_id'].strip()} 院内公示价目表",
                            row["item_name"].strip(),
                            price_sha_file,
                            row["price_version"].strip(),
                            row["effective_date"].strip(),
                            is_active,
                            price_chunk_text,
                            json.dumps(
                                {
                                    "source_tier_type": "SYNTHETIC_CLINIC_PRICING",
                                    "clinical_category": "PRICING_POLICY",
                                    "clinical_category_label": CLINICAL_CATEGORY_LABELS["PRICING_POLICY"],
                                    "is_synthetic": True,
                                    "branch_id": row["branch_id"].strip(),
                                    "item_code": row["item_code"].strip(),
                                    "standard_price": float(row["standard_price"]),
                                    "promo_price": promo_val,
                                    "available_stock": stock_val,
                                    "pricing_record_id": str(inserted_price["record_id"]),
                                },
                                ensure_ascii=False,
                            ),
                        ),
                    ).fetchone()
                    inc_chunk("PRICE_POLICY")
                    conn.execute(
                        """
                        INSERT INTO data_lineage_links (
                            tenant_id, target_table, target_record_id, raw_id, raw_payload_sha256,
                            evidence_quote, char_start, char_end, extractor_model, pipeline_version
                        ) VALUES (%s, 'medical_knowledge_chunks', %s, %s, %s, %s, NULL, NULL, 'CSV_PRICE_INGEST_v3', %s)
                        """,
                        (tenant_id, inserted_pchunk["chunk_id"], p_raw_id, p_raw_sha, f"{row['item_code']},{row['item_name']},{row['promo_price']},{row['price_version']}", PIPELINE_VERSION),
                    )
                    lineage_count += 1

    # 事务外统一批量生成 1024 维真语义向量并重建 HNSW 索引（零长事务锁、零旧哈希代码）
    reembed_all_knowledge_chunks(force=False, reindex_hnsw=True)

    return IngestSummary(
        batch_id=str(batch_id),
        verified_files=len(manifest_map),
        raw_records_inserted_or_reused=raw_count,
        dictionaries_upserted=sum(dict_breakdown.values()),
        dictionary_breakdown=dict_breakdown,
        who_icd10_enriched_from_nih=who_enriched_count,
        knowledge_chunks_upserted=sum(chunk_breakdown.values()),
        chunk_breakdown=chunk_breakdown,
        lineage_links_created=lineage_count,
        pricing_rows_upserted=pricing_count,
    )


if __name__ == "__main__":
    summary = ingest_all_trusted_sources()
    print("============================================================")
    print("零重合严审版全量黄金字典、FDA说明书/召回、PubMed/Cochrane、OHD本体入库完成")
    print("============================================================")
    print(json.dumps(summary.__dict__, ensure_ascii=False, indent=2))
