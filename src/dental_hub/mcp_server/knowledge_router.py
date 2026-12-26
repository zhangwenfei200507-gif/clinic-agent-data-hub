from __future__ import annotations

from datetime import date
import json
from typing import Any, Literal
from uuid import uuid4

from fastapi import APIRouter, Header, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from dental_hub.config import business_today, business_today_iso
from dental_hub.db import admin_connection, canonical_sha256, tenant_connection
from dental_hub.knowledge.embeddings import (
    build_chunk_embedding_text,
    content_fingerprint,
    get_embedding_service,
    vector_literal,
)
from dental_hub.knowledge.manifest import (
    CLINICAL_CATEGORY_LABELS,
    CLINICAL_CATEGORY_ORDER,
    DICTIONARY_SYSTEM_LABELS,
    DICTIONARY_SYSTEM_ORDER,
    DICTIONARY_SYSTEM_SOURCES,
    normalize_publisher_zh,
    normalize_reviewer_zh,
    resolve_clinical_category,
)
from dental_hub.knowledge.terminology import publish_term_snapshot_reload
from dental_hub.mcp_server.schemas import OperatorRole

from .auth_and_quota import resolve_verified_context
router=APIRouter()


class KnowledgeRollbackRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    doc_code: str = Field(..., min_length=2, max_length=64, pattern=r"^[A-Za-z0-9_\-\.]+$")
    target_version: str = Field(..., min_length=1, max_length=32)
    reason: str = Field(..., min_length=2, max_length=300)


class KnowledgeIngestRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    doc_code: str = Field(..., min_length=2, max_length=64, pattern=r"^[A-Za-z0-9_\-\.]+$")
    doc_type: Literal["SOP", "GUIDELINE", "PRICE_POLICY", "CONTRAINDICATION", "FDA_DRUG_LABEL", "FDA_DEVICE_RECALL"] = "SOP"
    doc_title: str = Field(..., min_length=2, max_length=200)
    doc_version: str = Field(..., min_length=1, max_length=32)
    publisher: str = Field(..., min_length=2, max_length=128)
    reviewed_by: str = Field(..., min_length=2, max_length=64)
    effective_date: str = Field(default_factory=business_today_iso, pattern=r"^\d{4}-\d{2}-\d{2}$")
    content: str = Field(..., min_length=20, max_length=40000)
    compute_embeddings_now: bool = Field(default=True, description="是否立即生成 1024 维真语义向量（超时自动退化待后台增量补齐）")
    is_synthetic: bool = Field(default=False, description="仅自动化测试置 True，生产文档默认 False 受不可变存证保护")

    @field_validator("effective_date")
    @classmethod
    def validate_effective_date(cls, value: str) -> str:
        return date.fromisoformat(value).isoformat()


@router.get("/governance/knowledge", tags=["知识与黄金资产"])
def list_knowledge_chunks(
    response: Response,
    category: str | None = Query(default=None, max_length=32),
    doc_type: str | None = Query(default=None, max_length=32),
    keyword: str | None = Query(default=None, max_length=100),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=20, ge=1, le=100),
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: OperatorRole | None = Header(default=None, alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_agent_id: str = Header(default="HTTP_OPS_CLIENT", alias="X-Agent-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    """分页浏览现行生效知识库切片及完整权威溯源元数据（支持临床专科分类筛选与全中文展示）。"""
    ctx, principal = resolve_verified_context(
        response=response,
        x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,
        x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,
        x_agent_id=x_agent_id,
        x_api_key=x_api_key,
        authorization=authorization,
        allowed_roles=frozenset({"ADMIN", "DOCTOR", "FRONT_DESK", "SYSTEM"}),
    )
    return _query_list_knowledge_chunks(ctx,principal,response,keyword,page,limit,category,doc_type)


def _query_list_knowledge_chunks(ctx,principal,response,keyword,page,limit,category,doc_type):
    offset = (page - 1) * limit
    with tenant_connection(ctx.tenant_id) as conn:
        type_rows = conn.execute(
            """
            SELECT doc_type, COUNT(*) AS cnt
            FROM medical_knowledge_chunks
            WHERE is_active = TRUE
            GROUP BY doc_type
            ORDER BY cnt DESC
            """
        ).fetchall()

        cat_rows = conn.execute(
            """
            SELECT COALESCE(NULLIF(metadata->>'clinical_category', ''), 'ENDO_PROSTHO') AS cat, COUNT(*) AS cnt
            FROM medical_knowledge_chunks
            WHERE is_active = TRUE
            GROUP BY 1
            """
        ).fetchall()
        raw_cat_map = {str(r["cat"]).upper(): int(r["cnt"]) for r in cat_rows}
        ordered_category_counts: dict[str, int] = {}
        category_options: list[dict[str, Any]] = []
        for cat_code, cat_label in CLINICAL_CATEGORY_ORDER:
            cnt = raw_cat_map.get(cat_code, 0)
            if cnt > 0:
                ordered_category_counts[cat_code] = cnt
                category_options.append({"code": cat_code, "label": cat_label, "count": cnt})

        where_parts = ["k.is_active = TRUE"]
        filter_params: list[Any] = []
        if category and category.strip().upper() != "ALL":
            where_parts.append("COALESCE(NULLIF(k.metadata->>'clinical_category', ''), 'ENDO_PROSTHO') = %s")
            filter_params.append(category.strip().upper())
        if doc_type and doc_type.strip().upper() != "ALL":
            where_parts.append("k.doc_type = %s")
            filter_params.append(doc_type.strip().upper())
        if keyword and keyword.strip():
            pat = f"%{keyword.strip()}%"
            where_parts.append("(k.doc_title ILIKE %s OR k.section_heading ILIKE %s OR k.doc_code ILIKE %s OR k.content ILIKE %s)")
            filter_params.extend([pat, pat, pat, pat])
        where_sql = " AND ".join(where_parts)

        filtered_total = int(
            conn.execute(
                f"SELECT COUNT(*) AS cnt FROM medical_knowledge_chunks k WHERE {where_sql}",
                tuple(filter_params),
            ).fetchone()["cnt"]
            or 0
        )

        rows = conn.execute(
            f"""
            SELECT k.chunk_id, k.doc_code, k.doc_type, k.doc_title, k.section_heading,
                   k.publisher, k.reviewed_by, k.file_sha256, k.doc_version, k.effective_date,
                   k.is_active, k.content, k.metadata,
                   l.raw_id, l.evidence_quote, l.char_start, l.char_end
            FROM medical_knowledge_chunks k
            LEFT JOIN LATERAL (
                SELECT raw_id, evidence_quote, char_start, char_end
                FROM data_lineage_links
                WHERE target_table = 'medical_knowledge_chunks' AND target_record_id = k.chunk_id
                LIMIT 1
            ) l ON TRUE
            WHERE {where_sql}
            ORDER BY
                CASE k.doc_type
                    WHEN 'GUIDELINE' THEN 1
                    WHEN 'SOP' THEN 2
                    WHEN 'CONTRAINDICATION' THEN 3
                    WHEN 'PUBMED_GUIDELINE' THEN 4
                    WHEN 'FDA_DRUG_LABEL' THEN 5
                    WHEN 'FDA_DEVICE_RECALL' THEN 6
                    WHEN 'PRICE_POLICY' THEN 7
                    ELSE 8
                END ASC,
                CASE COALESCE(k.metadata->>'clinical_category', '')
                    WHEN 'IMPLANT' THEN 1
                    WHEN 'ORTHODONTICS' THEN 2
                    WHEN 'ANESTHESIA_MED' THEN 3
                    ELSE 4
                END ASC,
                k.effective_date DESC,
                k.doc_code ASC,
                k.chunk_id ASC
            LIMIT %s OFFSET %s
            """,
            tuple(filter_params + [limit, offset]),
        ).fetchall()

    total_pages = max(1, (filtered_total + limit - 1) // limit)
    items: list[dict[str, Any]] = []
    for r in rows:
        meta = r["metadata"] or {}
        cat_code = resolve_clinical_category(
            doc_code=r["doc_code"],
            doc_type=r["doc_type"],
            doc_title=r["doc_title"],
            section_heading=r["section_heading"] or "",
            content=r["content"] or "",
            metadata=meta,
        )
        items.append(
            {
                "chunk_id": str(r["chunk_id"]),
                "raw_id": str(r["raw_id"]) if r["raw_id"] else None,
                "doc_code": r["doc_code"],
                "doc_type": r["doc_type"],
                "clinical_category": cat_code,
                "clinical_category_label": CLINICAL_CATEGORY_LABELS.get(cat_code, "口腔综合"),
                "doc_title": r["doc_title"],
                "section_heading": r["section_heading"],
                "publisher": normalize_publisher_zh(r["publisher"]),
                "reviewed_by": normalize_reviewer_zh(r["reviewed_by"]),
                "file_sha256": r["file_sha256"],
                "doc_version": r["doc_version"],
                "effective_date": str(r["effective_date"]),
                "is_active": bool(r["is_active"]),
                "content": r["content"],
                "metadata": meta,
                "evidence_quote": r["evidence_quote"],
                "char_start": r["char_start"],
                "char_end": r["char_end"],
                "citation": f"[依据: {r['doc_code']} {r['doc_version']} | chunk:{str(r['chunk_id'])[:8]} | raw:{str(r['raw_id'])[:8] if r['raw_id'] else 'unknown'}]",
            }
        )
    return {
        "status": "success",
        "category_counts": ordered_category_counts,
        "category_options": category_options,
        "doc_type_counts": {r["doc_type"]: int(r["cnt"]) for r in type_rows},
        "total_active": sum(int(r["cnt"]) for r in type_rows),
        "filtered_total": filtered_total,
        "page": page,
        "page_size": limit,
        "total_pages": total_pages,
        "items": items,
    }


@router.get("/governance/dictionaries", tags=["知识与黄金资产"])
def list_golden_dictionaries(
    response: Response,
    code_system: str | None = Query(default=None, max_length=32),
    keyword: str | None = Query(default=None, max_length=100),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=50, ge=1, le=200),
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: OperatorRole | None = Header(default=None, alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_agent_id: str = Header(default="HTTP_OPS_CLIENT", alias="X-Agent-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    """分页查询激活黄金医学词典（含口腔种植、牙齿矫正、临床操作、国际牙位等全中文体系名）。"""
    ctx, principal = resolve_verified_context(
        response=response,
        x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,
        x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,
        x_agent_id=x_agent_id,
        x_api_key=x_api_key,
        authorization=authorization,
        allowed_roles=frozenset({"ADMIN", "DOCTOR", "FRONT_DESK", "SYSTEM"}),
    )
    return _query_list_golden_dictionaries(ctx,principal,response,keyword,page,limit,code_system)


def _query_list_golden_dictionaries(ctx,principal,response,keyword,page,limit,code_system):
    offset = (page - 1) * limit
    with tenant_connection(ctx.tenant_id) as conn:
        sys_rows = conn.execute(
            """
            SELECT code_system, COUNT(*) AS cnt
            FROM specialty_dictionaries
            WHERE specialty = 'DENTAL' AND is_active = TRUE
            GROUP BY code_system
            """
        ).fetchall()
        raw_sys_map = {str(r["code_system"]): int(r["cnt"]) for r in sys_rows}
        ordered_sys_counts: dict[str, int] = {}
        system_options: list[dict[str, Any]] = []
        for sys_code, sys_label, sys_src in DICTIONARY_SYSTEM_ORDER:
            cnt = raw_sys_map.get(sys_code, 0)
            if cnt > 0:
                ordered_sys_counts[sys_code] = cnt
                system_options.append({"code": sys_code, "label": sys_label, "source": sys_src, "count": cnt})
        for sys_code, cnt in raw_sys_map.items():
            if sys_code not in ordered_sys_counts and cnt > 0:
                ordered_sys_counts[sys_code] = cnt
                system_options.append({"code": sys_code, "label": DICTIONARY_SYSTEM_LABELS.get(sys_code, sys_code), "source": "", "count": cnt})

        where_parts = ["specialty = 'DENTAL'", "is_active = TRUE"]
        filter_params: list[Any] = []
        if code_system and code_system.upper() != "ALL":
            where_parts.append("code_system = %s")
            filter_params.append(code_system.strip().upper())
        if keyword and keyword.strip():
            pat = f"%{keyword.strip()}%"
            where_parts.append("(code_value ILIKE %s OR display_name_zh ILIKE %s OR aliases::text ILIKE %s OR attribute_schema::text ILIKE %s)")
            filter_params.extend([pat, pat, pat, pat])
        where_sql = " AND ".join(where_parts)

        filtered_total = int(
            conn.execute(
                f"SELECT COUNT(*) AS cnt FROM specialty_dictionaries WHERE {where_sql}",
                tuple(filter_params),
            ).fetchone()["cnt"]
            or 0
        )

        rows = conn.execute(
            f"""
            SELECT code_system, code_value, display_name_zh, aliases, attribute_schema
            FROM specialty_dictionaries
            WHERE {where_sql}
            ORDER BY
                CASE code_system
                    WHEN 'IMPLANT_ITI_EFP' THEN 1
                    WHEN 'ORTHO_AAO_CHSA' THEN 2
                    WHEN 'DENTAL_PROC' THEN 3
                    WHEN 'FDI' THEN 4
                    WHEN 'ICD10' THEN 5
                    WHEN 'ALLERGEN_RISK' THEN 6
                    WHEN 'CONTRA_RULE' THEN 7
                    WHEN 'CLINICAL_SIGN' THEN 8
                    WHEN 'TOOTH_SURFACE' THEN 9
                    WHEN 'FDA_DRUG_LABEL' THEN 10
                    WHEN 'ICD10_CM_NIH' THEN 11
                    WHEN 'FDA_DEVICE_DE' THEN 12
                    WHEN 'OHD_ONTOLOGY' THEN 13
                    ELSE 99
                END ASC,
                code_value ASC
            LIMIT %s OFFSET %s
            """,
            tuple(filter_params + [limit, offset]),
        ).fetchall()

    total_pages = max(1, (filtered_total + limit - 1) // limit)
    return {
        "status": "success",
        "system_counts": ordered_sys_counts,
        "system_options": system_options,
        "total_active": sum(int(r["cnt"]) for r in sys_rows),
        "filtered_total": filtered_total,
        "page": page,
        "page_size": limit,
        "total_pages": total_pages,
        "items": [
            {
                "code_system": r["code_system"],
                "code_system_label": DICTIONARY_SYSTEM_LABELS.get(r["code_system"], r["code_system"]),
                "authority_source": (r["attribute_schema"] or {}).get("authority_source")
                or (r["attribute_schema"] or {}).get("citation")
                or (r["attribute_schema"] or {}).get("source_standard")
                or DICTIONARY_SYSTEM_SOURCES.get(r["code_system"], "口腔临床标准词典"),
                "code_value": r["code_value"],
                "display_name_zh": r["display_name_zh"],
                "aliases": list(r["aliases"] or []),
                "attribute_schema": r["attribute_schema"] or {},
            }
            for r in rows
        ],
    }


def _chunk_online_document(doc_title: str, content: str) -> list[tuple[str, str, int, int]]:
    """按二级标题 `## ` 或自然段落切分在线上传知识文档，保留精确字符偏移量。"""
    import re

    # 只从源文本上截取连续区间，使血缘保留 CRLF、段间缩进以及重复段落的位置。
    chunks: list[tuple[str, str, int, int]] = []

    def append_chunk(title: str, start: int, end: int) -> None:
        segment = content[start:end]
        text = segment.strip()
        if text:
            start += len(segment) - len(segment.lstrip())
            chunks.append((title, text, start, start + len(text)))

    headings = list(re.finditer(r"^##[^\S\r\n]+(\S[^\r\n]*)", content, re.MULTILINE))
    if headings:
        append_chunk(doc_title, 0, headings[0].start())
        for idx, heading in enumerate(headings):
            end = headings[idx + 1].start() if idx + 1 < len(headings) else len(content)
            append_chunk(heading[1].strip(), heading.start(), end)
        return chunks

    # 同一组中的空行保留原样，超过目标长度时只在完整自然段之间断开。
    breaks = list(re.finditer(r"\r?\n(?:[^\S\r\n]*\r?\n)+", content))
    group_start = 0
    for idx, separator in enumerate(breaks):
        next_end = breaks[idx + 1].start() if idx + 1 < len(breaks) else len(content)
        if next_end - group_start > 700:
            append_chunk(f"{doc_title} · 第 {len(chunks) + 1} 节", group_start, separator.start())
            group_start = separator.end()
    title = f"{doc_title} · 第 {len(chunks) + 1} 节" if chunks else doc_title
    append_chunk(title, group_start, len(content))
    return chunks


_ONLINE_INGEST_VERSION = "online_ingest_v1.1"


@router.post("/governance/knowledge/ingest", tags=["知识与黄金资产"])
def ingest_knowledge_document_online(
    body: KnowledgeIngestRequest,
    response: Response,
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: OperatorRole | None = Header(default=None, alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_agent_id: str = Header(default="HTTP_ADMIN_CLIENT", alias="X-Agent-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    """在线发布或热更新权威 SOP/指南文档：SHA-256 存证 -> 软下线同 doc_code 旧版 -> 自动切片建血缘 -> 1024 维增量向量化。"""
    ctx, _ = resolve_verified_context(
        response=response,
        x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,
        x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,
        x_agent_id=x_agent_id,
        x_api_key=x_api_key,
        authorization=authorization,
        allowed_roles=frozenset({"ADMIN"}),
        require_mfa=True,
        mfa_operation="knowledge:ingest",
    )
    sections = _chunk_online_document(body.doc_title, body.content)
    doc_payload = {
        "doc_code": body.doc_code,
        "doc_type": body.doc_type,
        "doc_title": body.doc_title,
        "doc_version": body.doc_version,
        "publisher": body.publisher,
        "reviewed_by": body.reviewed_by,
        "effective_date": body.effective_date,
        "uploaded_by": ctx.operator_id,
        "content": body.content,
    }
    file_sha = canonical_sha256(doc_payload)

    vectors: list[str | None] = [None] * len(sections)
    embedding_meta = [{"embedding_model": "pending_incremental_sync", "embedding_dim": 0} for _ in sections]
    today_date = business_today()
    eff_date_obj = date.fromisoformat(body.effective_date)
    is_future_effective = eff_date_obj > today_date
    receipt: dict[str, Any] = {
        "status": "success",
        "doc_code": body.doc_code,
        "doc_version": body.doc_version,
        "effective_date": body.effective_date,
        "effective_status": "SCHEDULED_FUTURE" if is_future_effective else "ACTIVE_NOW",
        "file_sha256": file_sha,
        "deactivated_old_chunks": 0,
        "inserted_chunks": 0,
        "embedded_chunks": 0,
        "embedding_degraded": False,
        "chunk_ids": [],
    }
    inserted_chunk_ids: list[str] = []
    with admin_connection() as conn:
        with conn.transaction():
            # 首次发布尚无行可锁；事务级锁同时覆盖同一租户、同一文号的首发与换版。
            conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s), hashtext(%s))", (ctx.tenant_id, body.doc_code))
            # 区分「现行生效区 (<=today)」与「未来预发区 (>today)」，避免未来生效版提前下线现行可用版。
            if is_future_effective:
                active = conn.execute("""
                    SELECT chunk_id, file_sha256, metadata->>'ingest_version' AS ingest_version,
                           metadata->'chunk_index' AS chunk_index, embedding IS NOT NULL AS has_embedding
                    FROM medical_knowledge_chunks
                    WHERE tenant_id = %s AND specialty = 'DENTAL' AND doc_code = %s
                      AND is_active AND effective_date > %s
                    ORDER BY metadata->'chunk_index'
                """, (ctx.tenant_id, body.doc_code, today_date)).fetchall()
            else:
                active = conn.execute("""
                    SELECT chunk_id, file_sha256, metadata->>'ingest_version' AS ingest_version,
                           metadata->'chunk_index' AS chunk_index, embedding IS NOT NULL AS has_embedding
                    FROM medical_knowledge_chunks
                    WHERE tenant_id = %s AND specialty = 'DENTAL' AND doc_code = %s
                      AND is_active AND effective_date <= %s
                    ORDER BY metadata->'chunk_index'
                """, (ctx.tenant_id, body.doc_code, today_date)).fetchall()
            replay = len(active) == len(sections) and all(
                row["file_sha256"] == file_sha and row["ingest_version"] == _ONLINE_INGEST_VERSION
                and row["chunk_index"] == idx for idx, row in enumerate(active)
            )
            missing = [i for i in range(len(sections)) if not replay or not active[i]["has_embedding"]]
            if body.compute_embeddings_now and missing:
                try:
                    emb_svc = get_embedding_service()
                    texts = [
                        build_chunk_embedding_text({
                            "doc_title": body.doc_title, "section_heading": sections[i][0][:200], "content": sections[i][1],
                        })
                        for i in missing
                    ]
                    vecs, _ = emb_svc.embed_texts(texts)
                    literals = [vector_literal(v) for v in vecs]
                    for idx, text, literal in zip(missing, texts, literals, strict=True):
                        vectors[idx] = literal
                        embedding_meta[idx] = {
                            "embedding_model": emb_svc.model, "embedding_dim": 1024,
                            "embedding_content_sha256": content_fingerprint(text),
                        }
                    receipt["embedded_chunks"] = len(vecs)
                except Exception:
                    vectors = [None] * len(sections)
                    receipt["embedding_degraded"] = True
            if replay:
                for idx in missing:
                    if vectors[idx] is not None:
                        conn.execute("""
                            UPDATE medical_knowledge_chunks SET embedding = %s::vector, metadata = metadata || %s::jsonb
                            WHERE chunk_id = %s AND embedding IS NULL
                        """, (vectors[idx], json.dumps(embedding_meta[idx]), active[idx]["chunk_id"]))
                receipt["chunk_ids"] = [str(row["chunk_id"]) for row in active]
                return receipt

            raw_row = conn.execute(
                """
                INSERT INTO raw_ingestion_records (
                    batch_id, tenant_id, source_system, authority_tier, speaker_role,
                    source_record_id, desensitized_payload, payload_sha256, is_synthetic
                ) VALUES (%s, %s, 'ONLINE_TRUSTED_DOC', 1, 'SYSTEM', %s, %s::jsonb, %s, %s)
                ON CONFLICT (tenant_id, source_system, source_record_id, payload_sha256)
                DO NOTHING
                RETURNING raw_id
                """,
                (
                    uuid4(),
                    ctx.tenant_id,
                    f"{body.doc_code}@{body.doc_version}",
                    json.dumps(doc_payload, ensure_ascii=False),
                    file_sha,
                    body.is_synthetic,
                ),
            ).fetchone()
            if not raw_row:
                raw_row = conn.execute(
                    """
                    SELECT raw_id FROM raw_ingestion_records
                    WHERE tenant_id = %s AND source_system = 'ONLINE_TRUSTED_DOC'
                      AND source_record_id = %s AND payload_sha256 = %s
                    """,
                    (ctx.tenant_id, f"{body.doc_code}@{body.doc_version}", file_sha),
                ).fetchone()
            raw_id = raw_row["raw_id"]

            # 按生效分区软下线旧版：
            # - 立即生效版：仅下线旧现行版（effective_date <= today），维持单份现行激活版；
            # - 未来定时生效版：保留当前现行版继续服务，仅替换同文号既有未到期预发版（effective_date > today）。
            if is_future_effective:
                deact_res = conn.execute(
                    """
                    UPDATE medical_knowledge_chunks
                    SET is_active = FALSE
                    WHERE tenant_id = %s AND specialty = 'DENTAL' AND doc_code = %s
                      AND is_active = TRUE AND effective_date > %s
                    """,
                    (ctx.tenant_id, body.doc_code, today_date),
                )
            else:
                deact_res = conn.execute(
                    """
                    UPDATE medical_knowledge_chunks
                    SET is_active = FALSE
                    WHERE tenant_id = %s AND specialty = 'DENTAL' AND doc_code = %s
                      AND is_active = TRUE AND effective_date <= %s
                    """,
                    (ctx.tenant_id, body.doc_code, today_date),
                )
            receipt["deactivated_old_chunks"] = deact_res.rowcount

            for idx, (sec_heading, sec_text, c_start, c_end) in enumerate(sections):
                c_hash = canonical_sha256({"doc_code": body.doc_code, "version": body.doc_version, "idx": idx, "text": sec_text})
                inferred_cat = resolve_clinical_category(
                    doc_code=body.doc_code,
                    doc_type=body.doc_type,
                    doc_title=body.doc_title,
                    section_heading=sec_heading,
                    content=sec_text,
                )
                meta = {
                    "chunk_index": idx,
                    "source": "online_governance_ingest",
                    "ingest_version": _ONLINE_INGEST_VERSION,
                    "clinical_category": inferred_cat,
                    "clinical_category_label": CLINICAL_CATEGORY_LABELS.get(inferred_cat, "口腔综合"),
                    "uploaded_by": ctx.operator_id,
                    **embedding_meta[idx],
                    "content_sha256": c_hash,
                }
                ck_row = conn.execute(
                    """
                    INSERT INTO medical_knowledge_chunks (
                        tenant_id, specialty, doc_code, doc_type, doc_title, section_heading,
                        publisher, reviewed_by, file_sha256, doc_version, effective_date,
                        is_active, content, embedding, metadata
                    ) VALUES (
                        %s, 'DENTAL', %s, %s, %s, %s, %s, %s, %s, %s, %s,
                        TRUE, %s, %s::vector, %s::jsonb
                    ) RETURNING chunk_id
                    """,
                    (ctx.tenant_id, body.doc_code, body.doc_type, body.doc_title, sec_heading[:200],
                     body.publisher, body.reviewed_by, file_sha, body.doc_version, body.effective_date,
                     sec_text, vectors[idx], json.dumps(meta, ensure_ascii=False)),
                ).fetchone()

                cid = ck_row["chunk_id"]
                inserted_chunk_ids.append(str(cid))
                conn.execute(
                    """
                    INSERT INTO data_lineage_links (
                        tenant_id, target_table, target_record_id, raw_id, raw_payload_sha256,
                        evidence_quote, char_start, char_end, extractor_model, pipeline_version
                    ) VALUES (%s, 'medical_knowledge_chunks', %s, %s, %s, %s, %s, %s, 'ONLINE_DOC_INGEST', %s)
                    """,
                    (ctx.tenant_id, cid, raw_id, file_sha, sec_text[:240], c_start,
                     min(c_end, c_start + 240), _ONLINE_INGEST_VERSION),
                )

    receipt["inserted_chunks"] = len(inserted_chunk_ids)
    receipt["chunk_ids"] = inserted_chunk_ids
    return receipt


@router.get("/governance/knowledge/versions/{doc_code}", tags=["知识与黄金资产"])
def list_knowledge_doc_versions(
    doc_code: str,
    response: Response,
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: OperatorRole | None = Header(default=None, alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_agent_id: str = Header(default="HTTP_OPS_CLIENT", alias="X-Agent-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    """查看指定 doc_code 的全部现行/预发/历史版本，支撑版本演进审计与明确回滚。"""
    ctx, _ = resolve_verified_context(
        response=response,
        x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,
        x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,
        x_agent_id=x_agent_id,
        x_api_key=x_api_key,
        authorization=authorization,
        allowed_roles=frozenset({"ADMIN", "DOCTOR", "FRONT_DESK", "SYSTEM"}),
    )
    today_date = business_today()
    with tenant_connection(ctx.tenant_id) as conn:
        rows = conn.execute(
            """
            SELECT
                doc_version,
                MAX(doc_title) AS doc_title,
                MAX(doc_type) AS doc_type,
                MAX(publisher) AS publisher,
                MAX(reviewed_by) AS reviewed_by,
                MAX(file_sha256) AS file_sha256,
                MAX(effective_date) AS effective_date,
                BOOL_OR(is_active) AS is_active,
                COUNT(*) AS chunk_count,
                COUNT(*) FILTER (WHERE embedding IS NOT NULL) AS embedded_count,
                MAX(created_at) AS latest_created_at
            FROM medical_knowledge_chunks
            WHERE specialty = 'DENTAL' AND doc_code = %s
            GROUP BY doc_version
            ORDER BY BOOL_OR(is_active) DESC, MAX(effective_date) DESC, MAX(created_at) DESC
            """,
            (doc_code.strip(),),
        ).fetchall()

    versions = []
    for r in rows:
        eff_dt = r["effective_date"]
        is_act = bool(r["is_active"])
        if not is_act:
            lifecycle_state = "RETIRED"
        elif eff_dt and eff_dt > today_date:
            lifecycle_state = "SCHEDULED_FUTURE"
        else:
            lifecycle_state = "ACTIVE_NOW"
        versions.append(
            {
                "doc_version": r["doc_version"],
                "doc_title": r["doc_title"],
                "doc_type": r["doc_type"],
                "publisher": r["publisher"],
                "reviewed_by": r["reviewed_by"],
                "file_sha256": r["file_sha256"],
                "effective_date": str(eff_dt) if eff_dt else None,
                "is_active": is_act,
                "lifecycle_state": lifecycle_state,
                "chunk_count": int(r["chunk_count"] or 0),
                "embedded_count": int(r["embedded_count"] or 0),
                "latest_created_at": r["latest_created_at"].isoformat() if r["latest_created_at"] else None,
            }
        )
    return {"status": "success", "doc_code": doc_code.strip(), "versions": versions}


class DictionaryUpsertRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    code_system: str = Field(..., min_length=2, max_length=64, pattern=r"^[A-Za-z0-9_\-]+$")
    code_value: str = Field(..., min_length=1, max_length=64)
    display_name_zh: str = Field(..., min_length=1, max_length=200)
    aliases: list[str] = Field(default_factory=list, max_length=32)
    attribute_schema: dict[str, Any] = Field(default_factory=dict)
    is_active: bool = True


@router.post("/governance/dictionaries/upsert", tags=["知识与黄金资产"])
def upsert_golden_dictionary_term(
    body: DictionaryUpsertRequest,
    response: Response,
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: OperatorRole | None = Header(default=None, alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_agent_id: str = Header(default="HTTP_ADMIN_CLIENT", alias="X-Agent-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    """新增、更新或停用黄金医学词典词条，并在提交后广播 Redis 热重载至全部 Worker 的 Rust ArcSwap 快照。"""
    ctx, _ = resolve_verified_context(
        response=response,
        x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,
        x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,
        x_agent_id=x_agent_id,
        x_api_key=x_api_key,
        authorization=authorization,
        allowed_roles=frozenset({"ADMIN"}),
        require_mfa=True,
        mfa_operation="dictionaries:upsert",
    )
    sys_upper = body.code_system.strip().upper()
    code_val = body.code_value.strip()
    aliases_clean = [a.strip() for a in body.aliases if a and a.strip()]
    with admin_connection() as conn:
        with conn.transaction():
            conn.execute(
                """
                INSERT INTO specialty_dictionaries (
                    specialty, code_system, code_value, display_name_zh, aliases, attribute_schema, is_active
                ) VALUES ('DENTAL', %s, %s, %s, %s::jsonb, %s::jsonb, %s)
                ON CONFLICT (specialty, code_system, code_value)
                DO UPDATE SET
                    display_name_zh = EXCLUDED.display_name_zh,
                    aliases = EXCLUDED.aliases,
                    attribute_schema = EXCLUDED.attribute_schema,
                    is_active = EXCLUDED.is_active
                """,
                (
                    sys_upper,
                    code_val,
                    body.display_name_zh,
                    json.dumps(aliases_clean, ensure_ascii=False),
                    json.dumps(body.attribute_schema or {}, ensure_ascii=False),
                    bool(body.is_active),
                ),
            )
    reload_info = publish_term_snapshot_reload(
        tenant_id=ctx.tenant_id,
        reason=f"upsert:{sys_upper}:{code_val}",
    )
    return {
        "status": "success",
        "code_system": sys_upper,
        "code_value": code_val,
        "display_name_zh": body.display_name_zh,
        "is_active": bool(body.is_active),
        "hot_reload": reload_info,
    }


@router.post("/governance/dictionaries/reload", tags=["知识与黄金资产"])
def trigger_dictionary_hot_reload(
    response: Response,
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: OperatorRole | None = Header(default=None, alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_agent_id: str = Header(default="HTTP_ADMIN_CLIENT", alias="X-Agent-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    """手动触发全集群 Rust 词典内核无锁热重载。"""
    ctx, _ = resolve_verified_context(
        response=response,
        x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,
        x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,
        x_agent_id=x_agent_id,
        x_api_key=x_api_key,
        authorization=authorization,
        allowed_roles=frozenset({"ADMIN", "SYSTEM"}),
        require_mfa=True,
        mfa_operation="dictionaries:reload",
    )
    reload_info = publish_term_snapshot_reload(tenant_id=ctx.tenant_id, reason="manual_reload")
    return {"status": "success", "hot_reload": reload_info}


@router.post("/governance/knowledge/rollback", tags=["知识与黄金资产"])
def rollback_knowledge_version(
    body: KnowledgeRollbackRequest,
    response: Response,
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    x_operator_role: OperatorRole | None = Header(default=None, alias="X-Operator-Role"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_branch_id: str | None = Header(default=None, alias="X-Branch-Id"),
    x_agent_id: str = Header(default="HTTP_ADMIN_CLIENT", alias="X-Agent-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    """将指定 doc_code 显式回滚到目标历史版本（事务锁保护，自动停用其它版本并写治理日志）。"""
    ctx, _ = resolve_verified_context(
        response=response,
        x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,
        x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,
        x_agent_id=x_agent_id,
        x_api_key=x_api_key,
        authorization=authorization,
        allowed_roles=frozenset({"ADMIN"}),
        require_mfa=True,
        mfa_operation="knowledge:rollback",
    )
    today_date = business_today()
    with admin_connection() as conn:
        with conn.transaction():
            conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s), hashtext(%s))", (ctx.tenant_id, body.doc_code))
            target_rows = conn.execute(
                """
                SELECT chunk_id, effective_date
                FROM medical_knowledge_chunks
                WHERE tenant_id = %s AND specialty = 'DENTAL'
                  AND doc_code = %s AND doc_version = %s
                """,
                (ctx.tenant_id, body.doc_code, body.target_version),
            ).fetchall()
            if not target_rows:
                raise HTTPException(
                    status_code=404,
                    detail={
                        "error_code": "TARGET_VERSION_NOT_FOUND",
                        "message": f"未找到文档 {body.doc_code} 的版本 {body.target_version}",
                    },
                )
            deact_res = conn.execute(
                """
                UPDATE medical_knowledge_chunks
                SET is_active = FALSE
                WHERE tenant_id = %s AND specialty = 'DENTAL'
                  AND doc_code = %s AND doc_version <> %s AND is_active = TRUE
                """,
                (ctx.tenant_id, body.doc_code, body.target_version),
            )
            act_res = conn.execute(
                """
                UPDATE medical_knowledge_chunks
                SET is_active = TRUE,
                    effective_date = LEAST(effective_date, %s)
                WHERE tenant_id = %s AND specialty = 'DENTAL'
                  AND doc_code = %s AND doc_version = %s
                """,
                (today_date, ctx.tenant_id, body.doc_code, body.target_version),
            )
            conn.execute(
                """
                INSERT INTO lifecycle_governance_log (
                    tenant_id, layer_code, target_ref, action, detail, as_of_time
                ) VALUES (%s, 'KNOWLEDGE_ROLLBACK', %s, 'ROLLBACK_OK', %s::jsonb, NOW())
                """,
                (
                    ctx.tenant_id,
                    f"{body.doc_code}@{body.target_version}",
                    json.dumps(
                        {
                            "operator_id": ctx.operator_id,
                            "target_version": body.target_version,
                            "reason": body.reason,
                            "deactivated_chunks": int(deact_res.rowcount or 0),
                            "activated_chunks": int(act_res.rowcount or 0),
                        },
                        ensure_ascii=False,
                    ),
                ),
            )
    return {
        "status": "success",
        "doc_code": body.doc_code,
        "active_version": body.target_version,
        "deactivated_chunks": int(deact_res.rowcount or 0),
        "activated_chunks": int(act_res.rowcount or 0),
    }
