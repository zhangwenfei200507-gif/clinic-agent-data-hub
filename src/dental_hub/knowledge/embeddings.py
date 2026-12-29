"""
Step 8.5 真语义 1024 维向量引擎与全量/增量重嵌入工具（零改表适配 pgvector(1024)）。
===================================================================================
彻底替代早期确定性 n-gram 哈希占位向量，提供：
  1. OpenAI 兼容 `/v1/embeddings` 批量真语义向量化（默认 text-embedding-3-large dimensions=1024，
     改 .env EMBEDDING_BASE_URL=http://127.0.0.1:11434/v1 + EMBEDDING_API_MODEL=bge-m3 即可无缝切本地）；
  2. 查询热词 LRU 缓存与 L2 严格归一化 + 1024 维物理长度校验；
  3. 零改表全量重嵌入旧知识切片（`reembed_all_knowledge_chunks`），写入 metadata 向量指纹并重建 HNSW 索引。
"""

from __future__ import annotations

from datetime import datetime, timezone
from functools import lru_cache
import hashlib
import json
import math
import time
from typing import Any

from dental_hub.config import get_settings
from dental_hub.db import admin_connection
from dental_hub.llm_client import OpenAICompatibleClient


def vector_literal(vec: list[float]) -> str:
    """将浮点向量序列化为 pgvector 字面量字符串。"""
    return "[" + ",".join(f"{x:.6f}" for x in vec) + "]"


def content_fingerprint(text: str) -> str:
    """计算切片正文 SHA-256 指纹，用于零改表增量变更检测。"""
    return hashlib.sha256((text or "").strip().encode("utf-8")).hexdigest()


def _l2_normalize(vec: list[float], expected_dim: int) -> list[float]:
    if len(vec) != expected_dim:
        raise ValueError(f"向量维度不匹配：期望 {expected_dim} 维，实际返回 {len(vec)} 维。")
    norm = math.sqrt(sum(v * v for v in vec))
    if norm <= 0:
        return [0.0] * expected_dim
    return [v / norm for v in vec]


def _prepare_embedding_input(text: str, max_chars: int = 6000) -> str:
    cleaned = " ".join((text or "").split()).strip()
    if not cleaned:
        return "empty"
    return cleaned[:max_chars]


class SemanticEmbeddingService:
    """中台统一真语义 1024 维向量化服务（支持批量嵌入与高频查询 LRU 缓存）。"""

    def __init__(
        self,
        *,
        client: OpenAICompatibleClient | None = None,
        model: str | None = None,
        dim: int | None = None,
    ) -> None:
        settings = get_settings()
        self.dim = int(dim or settings.embedding_dim)
        self.model = (model or settings.resolved_embedding_model).strip()
        self.client = client or OpenAICompatibleClient(
            base_url=settings.resolved_embedding_base_url,
            api_key=settings.resolved_embedding_api_key,
            timeout_seconds=settings.sim_llm_timeout_seconds,
        )
        self._query_cache: dict[str, list[float]] = {}
        self._cache_limit = 512

    def embed_texts(self, texts: list[str], *, batch_size: int = 64) -> tuple[list[list[float]], int]:
        """批量生成 L2 归一化后的 1024 维真语义向量，返回 (vectors, total_tokens)。"""
        if not texts:
            return [], 0
        prepared = [_prepare_embedding_input(t) for t in texts]
        all_vectors: list[list[float]] = []
        total_tokens = 0

        for start in range(0, len(prepared), batch_size):
            batch = prepared[start : start + batch_size]
            vecs, toks = self.client.create_embeddings(
                model=self.model,
                inputs=batch,
                dimensions=self.dim,
            )
            if len(vecs) != len(batch):
                raise RuntimeError(f"Embedding 批量返回数量不匹配: 请求={len(batch)}, 返回={len(vecs)}")
            all_vectors.extend(_l2_normalize(v, self.dim) for v in vecs)
            total_tokens += toks

        return all_vectors, total_tokens

    def embed_query(self, query: str) -> list[float]:
        """单条查询真语义向量化（带内存 LRU 缓存，重复查询 0ms 命中）。"""
        key = f"{self.model}:{self.dim}:{_prepare_embedding_input(query)}"
        cached = self._query_cache.get(key)
        if cached is not None:
            return cached
        vecs, _ = self.embed_texts([query], batch_size=1)
        vec = vecs[0]
        if len(self._query_cache) >= self._cache_limit:
            self._query_cache.pop(next(iter(self._query_cache)))
        self._query_cache[key] = vec
        return vec


@lru_cache(maxsize=1)
def get_embedding_service() -> SemanticEmbeddingService:
    return SemanticEmbeddingService()


def build_chunk_embedding_text(row: dict[str, Any]) -> str:
    """统一构造知识切片的向量化文本（融合标题、章节与正文，供入库与全量/增量重嵌入复用）。"""
    title = (row.get("doc_title") or "").strip()
    heading = (row.get("section_heading") or "").strip()
    content = (row.get("content") or "").strip()
    prefix = " ".join(p for p in (title, heading) if p)
    return f"{prefix}\n{content}".strip() if prefix else content


def reembed_all_knowledge_chunks(
    *,
    force: bool = False,
    batch_size: int = 64,
    tenant_id: str | None = None,
    service: SemanticEmbeddingService | None = None,
    reindex_hnsw: bool = True,
    doc_codes: list[str] | None = None,
) -> dict[str, Any]:
    """
    零改表全量/按需重嵌入 `medical_knowledge_chunks` 旧数据，并重建 HNSW 向量索引。
    - force=True：强制重算全部旧切片（例如从旧哈希向量或旧模型整体迁移到新真语义模型）；
    - force=False：仅重算缺失向量、模型版本不一致或正文 SHA-256 已变更的切片（天然支持增量同步）。
    """
    t0 = time.perf_counter()
    svc = service or get_embedding_service()

    with admin_connection() as conn:
        if doc_codes is not None:
            rows = conn.execute(
                """SELECT chunk_id, doc_title, section_heading, content, metadata,
                          (embedding IS NULL) AS is_null_vec
                   FROM medical_knowledge_chunks
                   WHERE tenant_id='GLOBAL' AND doc_code = ANY(%s::text[]) AND is_active""",
                (doc_codes,),
            ).fetchall()
        elif tenant_id:
            rows = conn.execute(
                """
                SELECT chunk_id, doc_title, section_heading, content, metadata,
                       (embedding IS NULL) AS is_null_vec
                FROM medical_knowledge_chunks
                WHERE tenant_id IN ('GLOBAL', %s)
                ORDER BY created_at ASC, chunk_id ASC
                """,
                (tenant_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT chunk_id, doc_title, section_heading, content, metadata,
                       (embedding IS NULL) AS is_null_vec
                FROM medical_knowledge_chunks
                ORDER BY created_at ASC, chunk_id ASC
                """
            ).fetchall()

    to_update: list[tuple[Any, str, str]] = []
    skipped = 0
    for r in rows:
        meta = r["metadata"] or {}
        emb_text = build_chunk_embedding_text(r)
        fp = content_fingerprint(emb_text)
        already_fresh = (
            not force
            and not r["is_null_vec"]
            and meta.get("embedding_model") == svc.model
            and meta.get("embedding_dim") == svc.dim
            and meta.get("embedding_content_sha256") == fp
        )
        if already_fresh:
            skipped += 1
        else:
            to_update.append((r["chunk_id"], emb_text, fp))

    total_tokens = 0
    reembedded = 0
    now_iso = datetime.now(timezone.utc).isoformat()

    if to_update:
        vectors, total_tokens = svc.embed_texts([item[1] for item in to_update], batch_size=batch_size)
        with admin_connection() as conn:
            with conn.transaction():
                for (chunk_id, _emb_text, fp), vec in zip(to_update, vectors, strict=True):
                    meta_patch = json.dumps(
                        {
                            "embedding_model": svc.model,
                            "embedding_dim": svc.dim,
                            "embedding_content_sha256": fp,
                            "embedded_at": now_iso,
                        },
                        ensure_ascii=False,
                    )
                    conn.execute(
                        """
                        UPDATE medical_knowledge_chunks
                        SET embedding = %s::vector,
                            metadata = COALESCE(metadata, '{}'::jsonb) || %s::jsonb
                        WHERE chunk_id = %s
                        """,
                        (vector_literal(vec), meta_patch, chunk_id),
                    )
                    reembedded += 1

    hnsw_reindexed = False
    if reembedded > 0 and reindex_hnsw:
        with admin_connection() as conn:
            conn.autocommit = True
            conn.execute("REINDEX INDEX idx_kb_embedding_hnsw")
            conn.execute("ANALYZE medical_knowledge_chunks")
            hnsw_reindexed = True

    return {
        "status": "REEMBEDDED" if reembedded > 0 else "UP_TO_DATE",
        "embedding_model": svc.model,
        "embedding_dim": svc.dim,
        "total_scanned": len(rows),
        "reembedded_count": reembedded,
        "skipped_up_to_date_count": skipped,
        "total_tokens": total_tokens,
        "hnsw_reindexed": hnsw_reindexed,
        "elapsed_ms": int((time.perf_counter() - t0) * 1000),
    }


if __name__ == "__main__":
    import sys

    force_flag = "--force" in sys.argv
    res = reembed_all_knowledge_chunks(force=force_flag)
    print(json.dumps(res, ensure_ascii=False, indent=2))
