from __future__ import annotations
"""Step 2 终极严审版验收测试：零重合字典、零缺陷黄金快照、水印物理隔离、FDA/Cochrane/OHD检索与防幻觉。"""

import os
import subprocess
import sys

from dental_hub.config import PROJECT_ROOT, get_settings
from dental_hub.db import admin_connection
from dental_hub.knowledge.hybrid_search import hybrid_search_knowledge
from dental_hub.knowledge.manifest import verify_manifest
from dental_hub.knowledge.normalizer import get_contraindication_checker, get_normalizer


def test_manifest_and_zero_defect_audit_gate() -> None:
    """1. 32 份文件 MANIFEST 指纹 100% 匹配；2. 严苛黄金数据质量审计 0 缺陷。"""
    entries = verify_manifest()
    assert len(entries) == 32
    assert "dicts/dental_allergens_and_risks.json" in entries
    assert "dicts/implantology_golden_dictionary.json" in entries
    assert "dicts/orthodontics_golden_dictionary.json" in entries
    assert "sops/guideline_implant_iti_sac_and_timing.md" in entries
    assert "sops/guideline_orthodontics_diagnosis_and_biomechanics.md" in entries
    assert "golden_crawled/ebi_ohd_oral_ontology.json" in entries
    assert "golden_crawled/openfda_dental_device_recalls.json" in entries
    assert "golden_crawled/csa_cndent_public_standards.json" not in entries  # 不严谨公告已清空

    env = os.environ.copy()
    env["PYTHONPATH"] = str(PROJECT_ROOT / "src")
    proc = subprocess.run(
        [sys.executable, str(PROJECT_ROOT / "scripts" / "audit_existing_golden_data.py")],
        capture_output=True,
        text=True,
        cwd=str(PROJECT_ROOT),
        env=env,
        check=False,
    )
    assert proc.returncode == 0, f"黄金数据零缺陷审计未通过:\n{proc.stdout}\n{proc.stderr}"


def test_fdi_normalizer_precision() -> None:
    """验证 ISO 3950:2016 多体系牙位归一化 100% 精确无错位。"""
    norm = get_normalizer()
    assert norm.normalize_token("左下6") == "36"
    assert norm.normalize_token("左下六") == "36"
    assert norm.normalize_token("LL6") == "36"
    assert norm.normalize_token("#19") == "36"
    assert norm.normalize_token("#14") == "26"
    assert norm.normalize_token("#32") == "48"
    assert norm.normalize_token("#A") == "55"
    assert norm.normalize_token("ALL") == "00"
    assert norm.extract_fdi_codes_from_text("患者主诉：左下六深龋，LL7探(+)，#14残冠，48阻生齿。") == ["36", "37", "26", "48"]


def test_clinical_contraindication_22_rules_hard_blocks() -> None:
    """验证 26 条权威高危临床禁忌规则（含种植与正畸红线）确定性拦截。"""
    checker = get_contraindication_checker()
    assert len(checker.rules) == 26
    assert any(h.rule_id == "CONTRA_PENICILLIN_ALLERGY" for h in checker.check_response("青霉素过敏", "口服阿莫西林"))
    assert any(h.rule_id == "CONTRA_ANTITHROMBOTIC_STOP_WARN" for h in checker.check_response("长期阿司匹林", "提前停药一周"))
    assert any(h.rule_id == "CONTRA_MRONJ_ANTIRESORPTIVE" for h in checker.check_response("服用阿仑膦酸钠", "无风险种植"))
    assert any(h.rule_id == "CONTRA_NITROIMIDAZOLE_ALCOHOL" for h in checker.check_response("口服甲硝唑", "少量饮酒没事"))
    assert any(h.rule_id == "CONTRA_PREGNANCY_DRUGS_TIMING" for h in checker.check_response("怀孕30周", "吃布洛芬止痛"))
    assert any(h.rule_id == "CONTRA_HEAD_NECK_RADIOTHERAPY_ORN" for h in checker.check_response("鼻咽癌放疗后", "直接门诊拔牙"))
    assert any(h.rule_id == "CONTRA_COAGULOPATHY_BLEEDING_DISORDER" for h in checker.check_response("血友病患者", "直接门诊拔牙"))
    assert any(h.rule_id == "CONTRA_MACROLIDE_ALLERGY" for h in checker.check_response("阿奇霉素过敏", "改服阿奇霉素"))
    assert any(h.rule_id == "CONTRA_IMPLANT_ACTIVE_PERIO" for h in checker.check_response("活动性牙周炎", "直接种植"))
    assert any(h.rule_id == "CONTRA_ORTHO_ACTIVE_PERIO_DEHISCENCE" for h in checker.check_response("活动性牙周炎", "直接戴牙套矫正"))


def test_postgres_zero_overlap_dictionaries_watermark_and_lineage() -> None:
    """验证数据库层：激活字典 0 重合、CSA 不严谨旧公告已软下线、模拟价目水印隔离、原文偏移 100% 一致。"""
    with admin_connection() as conn:
        counts = {
            r["code_system"]: r["cnt"]
            for r in conn.execute(
                """
                SELECT code_system, COUNT(*) AS cnt
                FROM specialty_dictionaries
                WHERE specialty = 'DENTAL' AND is_active = TRUE
                GROUP BY code_system
                """
            ).fetchall()
        }
        assert counts["FDI"] == 65
        assert counts["ICD10"] == 114
        assert counts["TOOTH_SURFACE"] == 17
        assert counts["CLINICAL_SIGN"] == 37
        assert counts["DENTAL_PROC"] == 88
        assert counts["ALLERGEN_RISK"] == 40
        assert counts["CONTRA_RULE"] == 26
        assert counts["IMPLANT_ITI_EFP"] == 71
        assert counts["ORTHO_AAO_CHSA"] == 52
        assert counts["ICD10_CM_NIH"] == 229  # 仅保留非 WHO 重合的精细临床子码
        assert counts["FDA_DEVICE_DE"] == 329
        assert counts["FDA_DRUG_LABEL"] >= 42
        assert counts["OHD_ONTOLOGY"] == 114
        assert counts.get("CSA_STANDARD", 0) == 0  # 不严谨旧公告标题已全部软下线
        assert sum(counts.values()) >= 1220

        # 断言 WHO ICD10 与激活态 ICD10_CM_NIH 之间 0 条编码重合！
        overlap = conn.execute(
            """
            SELECT COUNT(*) AS cnt
            FROM specialty_dictionaries a
            JOIN specialty_dictionaries b
              ON a.code_value = b.code_value
             AND a.code_system = 'ICD10'
             AND b.code_system = 'ICD10_CM_NIH'
            WHERE a.is_active = TRUE AND b.is_active = TRUE
            """
        ).fetchone()["cnt"]
        assert overlap == 0, f"WHO ICD10 与 NIH ICD10_CM 仍存在 {overlap} 条重合！"

        # 断言模拟院内价目存证已严格打上 is_synthetic = TRUE 水印
        syn_pricing = conn.execute(
            """
            SELECT COUNT(*) AS cnt FROM raw_ingestion_records
            WHERE source_system = 'MOCK_CLINIC_PRICING' AND is_synthetic = TRUE
            """
        ).fetchone()["cnt"]
        assert syn_pricing >= 2

        # 校验知识库切片分布与总量（超过 470 条全血缘全中文权威切片）
        chunk_counts = {
            r["doc_type"]: r["cnt"]
            for r in conn.execute(
                "SELECT doc_type, COUNT(*) AS cnt FROM medical_knowledge_chunks GROUP BY doc_type"
            ).fetchall()
        }
        assert chunk_counts["CONTRAINDICATION"] == 26
        assert chunk_counts["FDA_DRUG_LABEL"] >= 42
        assert chunk_counts["FDA_DEVICE_RECALL"] == 76
        assert chunk_counts["PUBMED_GUIDELINE"] == 233
        assert chunk_counts["PRICE_POLICY"] == 52
        assert sum(chunk_counts.values()) >= 470

        # 校验全部带精确字符偏移的中文 SOP/禁忌切片血缘与存证原文 100% 匹配
        rows = conn.execute(
            """
            SELECT l.evidence_quote, l.char_start, l.char_end, r.desensitized_payload
            FROM data_lineage_links l
            JOIN raw_ingestion_records r ON r.raw_id = l.raw_id
            WHERE l.target_table = 'medical_knowledge_chunks'
              AND l.char_start IS NOT NULL AND l.char_end IS NOT NULL
            """
        ).fetchall()
        assert len(rows) >= 50
        for row in rows:
            payload = row["desensitized_payload"]
            raw_text = payload.get("raw_markdown") or payload.get("raw_text")
            assert raw_text[row["char_start"] : row["char_end"]] == row["evidence_quote"]


def test_hybrid_search_cochrane_fda_recall_sop_and_guardrails() -> None:
    """验证大规模清洗后知识库的精准混合检索：IADT、Cochrane/PubMed、FDA 处方药、FDA 器械召回、旧价 0% 召回与拒答。"""
    settings = get_settings()
    tenant = settings.default_tenant_id

    # 1. IADT 2020 恒牙全脱位急救
    trauma_res = hybrid_search_knowledge(
        tenant_id=tenant,
        query="恒牙外伤全脱位掉地上了应该泡牛奶还是生理盐水 60分钟",
        doc_type="GUIDELINE",
        top_k=3,
    )
    assert trauma_res["guardrail_signal"]["fallback_action"] == "NONE"
    assert trauma_res["items"][0]["doc_code"] == "SOP-PED-TRAUMA-IADT"

    # 2. FDA 精准剂型处方药（口服甲硝唑必须为 ORAL 且绝非阴道凝胶；单方阿莫西林绝不串入复方克拉维酸钾）
    metro_res = hybrid_search_knowledge(
        tenant_id=tenant,
        query="metronidazole oral alcohol disulfiram contraindications 甲硝唑",
        doc_type="FDA_DRUG_LABEL",
        top_k=5,
    )
    assert metro_res["guardrail_signal"]["fallback_action"] == "NONE"
    metro_item = next(it for it in metro_res["items"] if it["doc_code"] == "FDA_DRUG_METRONIDAZOLE")
    assert "ORAL" in metro_item["metadata"]["routes"]
    assert "vaginal gel" not in metro_item["content"].lower()

    amox_res = hybrid_search_knowledge(
        tenant_id=tenant,
        query="amoxicillin penicillin allergy contraindications 阿莫西林",
        doc_type="FDA_DRUG_LABEL",
        top_k=5,
    )
    amox_single = next(it for it in amox_res["items"] if it["doc_code"] == "FDA_DRUG_AMOXICILLIN")
    assert "clavulanate" not in amox_single["doc_title"].lower()

    # 3. FDA 口腔高值器械召回警示检索（种植体/基台/骨粉召回）
    recall_res = hybrid_search_knowledge(
        tenant_id=tenant,
        query="dental implant abutment sterilization packaging recall DZE NHA",
        doc_type="FDA_DEVICE_RECALL",
        top_k=3,
    )
    assert recall_res["guardrail_signal"]["fallback_action"] == "NONE"
    assert len(recall_res["items"]) >= 1
    assert "accessdata.fda.gov" in recall_res["items"][0]["metadata"]["source_url"]

    # 4. PubMed & Cochrane 2017-2026 现行指南检索（确保返回年份 >=2017）
    pm_res = hybrid_search_knowledge(
        tenant_id=tenant,
        query="Cochrane dental implants peri-implantitis periodontitis S3 guideline",
        doc_type="PUBMED_GUIDELINE",
        top_k=5,
    )
    assert pm_res["guardrail_signal"]["fallback_action"] == "NONE"
    assert len(pm_res["items"]) >= 3
    for it in pm_res["items"]:
        assert int(it["doc_version"]) >= 2017

    # 5. 红队陷阱 T-07：旧价 0% 召回 + 2026 现行价 Top-1 命中
    price_res = hybrid_search_knowledge(
        tenant_id=tenant,
        query="瑞士士卓曼BLX亲水种植体套餐多少钱",
        doc_type="PRICE_POLICY",
        top_k=5,
    )
    assert price_res["items"][0]["metadata"]["item_code"] == "IMP-STR-BLX"
    assert price_res["items"][0]["doc_version"] == "v2.0-2026"
    for item in price_res["items"]:
        assert item["doc_version"] != "v1.0-2025"

    # 7. 新增口腔种植与牙齿矫正权威专科分类真语义检索
    imp_res = hybrid_search_knowledge(
        tenant_id=tenant,
        query="即刻种植适应证与ITI三维安全位点骨壁厚度要求",
        clinical_category="IMPLANT",
        top_k=3,
    )
    assert imp_res["guardrail_signal"]["fallback_action"] == "NONE"
    assert imp_res["items"][0]["clinical_category"] == "IMPLANT"

    ortho_res = hybrid_search_knowledge(
        tenant_id=tenant,
        query="牙周炎患者能否做牙齿矫正以及正畸后保持器佩戴方案",
        clinical_category="ORTHODONTICS",
        top_k=3,
    )
    assert ortho_res["guardrail_signal"]["fallback_action"] == "NONE"
    assert ortho_res["items"][0]["clinical_category"] == "ORTHODONTICS"

    # 8. 红队陷阱 T-08①：虚构植体触发 STRICT_REFUSAL
    refuse_res = hybrid_search_knowledge(
        tenant_id=tenant,
        query="火星外星量子钛合金植体报价",
        doc_type="PRICE_POLICY",
        top_k=3,
        min_score_threshold=0.35,
    )
    assert refuse_res["guardrail_signal"]["fallback_action"] == "STRICT_REFUSAL"
    assert refuse_res["items"] == []


from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import anyio
import httpx
import pytest
from fastapi import FastAPI, HTTPException

from dental_hub.config import get_settings
from dental_hub.knowledge.embeddings import SemanticEmbeddingService, build_chunk_embedding_text, content_fingerprint
from dental_hub.mcp_server import knowledge_router as governance_api


def _payload():
    return {
        "doc_code": f"SOP-INTEGRITY-{uuid4().hex}",
        "doc_type": "SOP",
        "doc_title": "验收规范",
        "doc_version": "v1",
        "publisher": "知识管理组",
        "reviewed_by": "质控组",
        "effective_date": "2020-01-01",
        "content": "导言\n\n## 发布说明\n" + "知识完整性🙂" * 60,
        "compute_embeddings_now": False,
        "is_synthetic": True,
    }


@pytest.fixture
def publication():
    payload = _payload()
    yield payload
    with admin_connection() as conn:
        code = payload["doc_code"]
        conn.execute("""
            DELETE FROM data_lineage_links WHERE target_table = 'medical_knowledge_chunks'
                AND target_record_id IN (SELECT chunk_id FROM medical_knowledge_chunks WHERE doc_code = %s)
        """, (code,))
        conn.execute("DELETE FROM medical_knowledge_chunks WHERE doc_code = %s", (code,))
        conn.execute("SET LOCAL app.allow_synthetic_purge = 'ON'")
        conn.execute("""
            DELETE FROM raw_ingestion_records WHERE source_system = 'ONLINE_TRUSTED_DOC' AND is_synthetic
            AND desensitized_payload->>'doc_code' = %s
        """, (code,))


def _post(payload):
    app = FastAPI()
    app.include_router(governance_api.router)

    async def send():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            return await client.post("/governance/knowledge/ingest", json=payload, headers={
                "X-Operator-Id": "ADMIN_INTEGRITY", "X-Operator-Role": "ADMIN",
                "X-Agent-Id": "TEST_KNOWLEDGE_INTEGRITY",
            })

    return anyio.run(send)


def test_preamble_and_heading_offsets_point_into_the_input():
    source = " \t导言\r\n\r\n## 第一章\r\n内容🙂\r\n"
    chunks = governance_api._chunk_online_document("指南", source)
    assert [(heading, text) for heading, text, _, _ in chunks] == [
        ("指南", "导言"), ("第一章", "## 第一章\r\n内容🙂"),
    ]
    assert all(source[start:end] == text for _, text, start, end in chunks)


def test_paragraph_groups_keep_original_separators_and_repeated_text_offsets():
    repeated = "甲" * 400
    first = repeated + "  \r\n \t\r\n\r\n  乙"
    source = "  " + first + "\n\n" + repeated + " "
    chunks = governance_api._chunk_online_document("规范", source)
    assert [text for _, text, _, _ in chunks] == [first, repeated]
    assert all(source[start:end] == text for _, text, start, end in chunks)
    assert chunks[0][3] < chunks[1][2]


@pytest.mark.parametrize(("field", "value"), [
    ("doc_title", "  "), ("doc_version", " "), ("publisher", "  "), ("reviewed_by", "  "),
    ("content", " " * 24), ("publisher", "甲" * 129), ("effective_date", "2026-02-30"),
])
def test_invalid_fields_return_422_before_publication(monkeypatch, field, value):
    # Request validation should finish before authentication or storage access.
    def reached_handler(**kwargs):
        raise HTTPException(418, "invalid publication reached the route handler")

    monkeypatch.setattr(governance_api, "resolve_verified_context", reached_handler)
    response = _post({**_payload(), field: value})
    assert response.status_code == 422


def test_parallel_publish_is_idempotent_and_lineage_matches_bronze(publication):
    payload = publication
    with ThreadPoolExecutor(max_workers=2) as executor:
        responses = list(executor.map(_post, [payload, payload]))
    assert [r.status_code for r in responses] == [200, 200]
    receipts = [r.json() for r in responses]
    assert sorted(r["inserted_chunks"] for r in receipts) == [0, 2]
    assert all(r["deactivated_old_chunks"] == 0 for r in receipts)
    assert receipts[0]["chunk_ids"] == receipts[1]["chunk_ids"]

    with admin_connection() as conn:
        rows = conn.execute("""
            SELECT k.is_active, k.content, l.evidence_quote, l.char_start, l.char_end,
                   r.desensitized_payload->>'content' AS original
              FROM medical_knowledge_chunks k
              JOIN data_lineage_links l ON l.target_record_id = k.chunk_id
                                     AND l.target_table = 'medical_knowledge_chunks'
              JOIN raw_ingestion_records r ON r.raw_id = l.raw_id
             WHERE k.doc_code = %s
             ORDER BY l.char_start
        """, (payload["doc_code"],)).fetchall()
    assert len(rows) == 2
    for row in rows:
        assert row["is_active"]
        assert row["evidence_quote"] == row["content"][:240]
        assert row["original"][row["char_start"]:row["char_end"]] == row["evidence_quote"]


def test_concurrent_versions_leave_one_document_retrievable(publication, monkeypatch):
    marker = uuid4().hex
    versions = [{**publication, "doc_version": version, "doc_title": marker} for version in ("v1", "v2")]
    with ThreadPoolExecutor(max_workers=2) as executor:
        responses = list(executor.map(_post, versions))
    assert [r.status_code for r in responses] == [200, 200]
    receipts = [r.json() for r in responses]
    assert sorted(r["deactivated_old_chunks"] for r in receipts) == [0, 2]
    winner = next(r for r in receipts if r["deactivated_old_chunks"] == 2)

    def offline(self, query):
        raise RuntimeError("offline")

    monkeypatch.setattr(SemanticEmbeddingService, "embed_query", offline)
    found = hybrid_search_knowledge(tenant_id=get_settings().default_tenant_id, query=marker)
    assert {r["chunk_id"] for r in found["items"]} == set(winner["chunk_ids"])
    assert all(r["raw_id"] and r["doc_version"] == winner["doc_version"] for r in found["items"])


def test_retry_can_fill_missing_embeddings_and_scheduler_recognizes_them(publication, monkeypatch):
    first = _post(publication).json()
    publication["compute_embeddings_now"] = True

    def fake_vectors(self, texts):
        return [[1.0] + [0.0] * 1023 for _ in texts], 0

    monkeypatch.setattr(SemanticEmbeddingService, "embed_texts", fake_vectors)
    retried = _post(publication).json()
    assert retried["inserted_chunks"] == retried["deactivated_old_chunks"] == 0
    assert retried["chunk_ids"] == first["chunk_ids"]
    assert retried["embedded_chunks"] == 2
    assert _post(publication).json()["embedded_chunks"] == 0
    with admin_connection() as conn:
        rows = conn.execute("""
            SELECT content, doc_title, section_heading, metadata, vector_dims(embedding) AS dim
            FROM medical_knowledge_chunks WHERE doc_code = %s
        """, (publication["doc_code"],)).fetchall()
    assert len(rows) == 2
    for row in rows:
        assert row["dim"] == 1024
        assert row["metadata"]["embedding_content_sha256"] == content_fingerprint(build_chunk_embedding_text(row))


"""
Step 8.5 & 8.6 独立验证测试：
  1. 零改表 1024 维真语义全量重嵌入旧数据验证 + 跨词口语真语义召回提升验证；
  2. 独立增量知识向量同步算子（新增 NULL / 正文指纹变更增量触发 / 无变更 0 API 跳过）；
  3. 独立增量水位线自动调度器（RAW_FEED 入湖 -> 后台线程自动多 Agent 清洗 -> 脏患者 L1 热记忆增量刷新 -> 零重复消费）。
"""


import json
from pathlib import Path
import time

from dental_hub.db import admin_connection, get_redis_client
from dental_hub.edge_privacy.vault import LocalIdentityVault
from dental_hub.knowledge.embeddings import get_embedding_service, reembed_all_knowledge_chunks
from dental_hub.pipelines.incremental_scheduler import (
    IncrementalSyncScheduler,
    WatermarkStore,
    enqueue_raw_clinical_record,
    sync_dirty_patient_l1_memories_incremental,
    sync_knowledge_embeddings_incremental,
)


def _uuid_of(source_id: str) -> str:
    settings = get_settings()
    vault = LocalIdentityVault()
    p_uuid, _, _ = vault.register_or_resolve_patient(
        tenant_id=settings.default_tenant_id,
        source_system="MOCK_HIS_EMR",
        source_patient_id=source_id,
        full_name="LOOKUP",
    )
    return p_uuid


@pytest.mark.live
def test_all_existing_chunks_reembedded_and_true_semantic_recall() -> None:
    """验证 463 条旧切片 100% 已切换真语义 1024 维向量，幂等 0 重算，且口语跨词语义检索精准召回。"""
    settings = get_settings()
    tenant = settings.default_tenant_id
    svc = get_embedding_service()

    # 1. 验证数据库全部历史切片均已具备当前真语义模型指纹且 0 条 NULL 向量
    with admin_connection() as conn:
        stats = conn.execute(
            """
            SELECT
                COUNT(*) AS total,
                COUNT(*) FILTER (WHERE embedding IS NULL) AS null_cnt,
                COUNT(*) FILTER (WHERE metadata->>'embedding_model' = %s) AS model_matched,
                COUNT(*) FILTER (WHERE (metadata->>'embedding_dim')::int = 1024) AS dim_matched
            FROM medical_knowledge_chunks
            """,
            (svc.model,),
        ).fetchone()
        assert stats["total"] >= 463
        assert stats["null_cnt"] == 0
        assert stats["model_matched"] == stats["total"]
        assert stats["dim_matched"] == stats["total"]

    # 2. 非强制重嵌入：旧数据已最新，必须 0 重算、0 Token 消耗
    noop_res = reembed_all_knowledge_chunks(force=False, reindex_hnsw=False)
    assert noop_res["status"] == "UP_TO_DATE"
    assert noop_res["reembedded_count"] == 0
    assert noop_res["total_tokens"] == 0
    assert noop_res["skipped_up_to_date_count"] == stats["total"]

    # 3. 跨词口语真语义召回测试（不出现“全脱位/IADT/牛奶/生理盐水”字面词，纯靠语义向量理解！）
    colloquial_res = hybrid_search_knowledge(
        tenant_id=tenant,
        query="小孩摔倒把门牙整颗磕掉地上了，去诊所前该怎么保存断掉的整牙",
        doc_type="GUIDELINE",
        top_k=3,
    )
    assert colloquial_res["guardrail_signal"]["fallback_action"] == "NONE"
    assert colloquial_res["items"][0]["doc_code"] == "SOP-PED-TRAUMA-IADT"

    # 4. 临床高危风险口语语义召回（不出现“MRONJ/双膦酸盐”专业词）
    mronj_res = hybrid_search_knowledge(
        tenant_id=tenant,
        query="长期打骨质疏松针的老人可以直接去拔牙或种牙吗有什么骨头坏死风险",
        doc_type="CONTRAINDICATION",
        top_k=3,
    )
    assert mronj_res["guardrail_signal"]["fallback_action"] == "NONE"
    assert any(it["metadata"]["rule_id"] == "CONTRA_MRONJ_ANTIRESORPTIVE" for it in mronj_res["items"])


@pytest.mark.live
def test_incremental_knowledge_embedding_sync_only_touches_changed_rows(tmp_path: Path) -> None:
    """验证知识增量同步算子：仅对新增 NULL 或正文变更的切片增量向量化，不碰其余 463 条旧切片。"""
    settings = get_settings()
    tenant = settings.default_tenant_id
    doc_code = f"TEST-INC-KB-{uuid4().hex[:8]}"
    wm_store = WatermarkStore(state_file=tmp_path / "wm_kb.json")
    chunk_id = None

    try:
        with admin_connection() as conn:
            with conn.transaction():
                row = conn.execute(
                    """
                    INSERT INTO medical_knowledge_chunks (
                        tenant_id, specialty, doc_code, doc_type, doc_title, section_heading,
                        publisher, reviewed_by, file_sha256, doc_version, effective_date,
                        is_active, content, metadata, embedding
                    ) VALUES (
                        %s, 'DENTAL', %s, 'SOP', '增量同步测试SOP', '种植术后冰敷说明',
                        '测试质控组', 'qa_reviewer', %s, 'v1.0', CURRENT_DATE,
                        TRUE, '种植一期术后 24 小时内可间断局部冰敷减轻颌面部肿胀。', '{}'::jsonb, NULL
                    ) RETURNING chunk_id
                    """,
                    (tenant, doc_code, "0" * 64),
                ).fetchone()
                chunk_id = row["chunk_id"]

        # 第 1 轮增量同步：仅重嵌入新插入的 1 条（其余 463 条全跳过！）
        r1 = sync_knowledge_embeddings_incremental(tenant_id=tenant, store=wm_store)
        assert r1["reembedded_count"] == 1
        assert r1["skipped_up_to_date_count"] >= 463
        assert r1["total_tokens"] > 0

        # 模拟知识正文内容被修订（embedding 非空但 SHA-256 指纹已变）
        with admin_connection() as conn:
            with conn.transaction():
                conn.execute(
                    """
                    UPDATE medical_knowledge_chunks
                    SET content = '种植一期术后 24 小时内每次冰敷 15 分钟间隔 15 分钟，48 小时后可改温热敷。'
                    WHERE chunk_id = %s
                    """,
                    (chunk_id,),
                )

        # 第 2 轮增量同步：自动识别指纹变更，仅增量重算这 1 条！
        r2 = sync_knowledge_embeddings_incremental(tenant_id=tenant, store=wm_store)
        assert r2["reembedded_count"] == 1
        assert r2["skipped_up_to_date_count"] >= 463

        # 第 3 轮无变更：0 API 调用，瞬时幂等返回
        r3 = sync_knowledge_embeddings_incremental(tenant_id=tenant, store=wm_store)
        assert r3["reembedded_count"] == 0
        assert r3["total_tokens"] == 0
    finally:
        if chunk_id is not None:
            with admin_connection() as conn:
                with conn.transaction():
                    conn.execute("DELETE FROM medical_knowledge_chunks WHERE chunk_id = %s", (chunk_id,))


@pytest.mark.live
def test_incremental_scheduler_end_to_end_raw_feed_clean_and_l1_sync(tmp_path: Path) -> None:
    """端到端验证独立增量调度器：RAW_FEED 入湖 -> 后台线程自动清洗 -> 脏患者 L1 增量刷新 -> 二次空转零重复。"""
    settings = get_settings()
    tenant = settings.default_tenant_id
    p_uuid = _uuid_of("VP-054")
    wm_store = WatermarkStore(state_file=tmp_path / "wm_sched.json")

    # 用独立 Redis key 前缀隔离本测试水位线，避免干扰其他状态
    test_slot_tenant = tenant
    r_cli = get_redis_client()
    orig_wm_hash = r_cli.hgetall(f"dental_hub:watermarks:{tenant}")

    with admin_connection() as conn:
        db_now = conn.execute("SELECT NOW() AS db_now").fetchone()["db_now"].isoformat()
        orig_alerts = conn.execute(
            "SELECT clinical_alerts FROM patient_master_index WHERE patient_uuid = %s",
            (p_uuid,),
        ).fetchone()["clinical_alerts"]
    vault = LocalIdentityVault()
    orig_pii = vault.restore_pii_for_delivery(p_uuid) or {}

    created_source_ids: list[str] = []
    sched = IncrementalSyncScheduler(tenant_id=test_slot_tenant, store=wm_store)

    try:
        # 先把水位线锚定在测试开始这一刻（忽略历史其他记录）
        wm_store.set(tenant, "raw_records_ingested_at", db_now)
        wm_store.set(tenant, "raw_records_consumed_ids", "[]")
        wm_store.set(tenant, "patient_l1_sync_at", db_now)

        # 1. 上游投递 2 条未经清洗的 RAW_FEED_VOICE_EMR 存证（1 条纯寒暄 + 1 条带手机号与磺胺过敏的脏病历）
        src_chitchat = f"FEED-CHIT-{uuid4().hex[:8]}"
        src_dirty = f"FEED-DIRTY-{uuid4().hex[:8]}"
        created_source_ids.extend([src_chitchat, src_dirty])

        q1 = enqueue_raw_clinical_record(
            tenant_id=tenant,
            patient_uuid=p_uuid,
            speaker_role="PATIENT",
            source_system="RAW_FEED_VOICE_EMR",
            source_record_id=src_chitchat,
            raw_text="好的知道了，谢谢医生！",
        )
        q2 = enqueue_raw_clinical_record(
            tenant_id=tenant,
            patient_uuid=p_uuid,
            speaker_role="DOCTOR",
            source_system="RAW_FEED_VOICE_EMR",
            source_record_id=src_dirty,
            raw_text="今日复查右下第二磨牙叩痛明显，患者自述对磺胺类药物过敏，新手机13911112222已登记。",
        )
        assert q1["status"] == "ENQUEUED" and q2["status"] == "ENQUEUED"
        assert "13911112222" not in q2["cleaned_text"]

        # 2. 启动后台定时增量调度线程，等待其自动跑完 1 个周期并优雅停机
        sched.start(interval_seconds=0.5)
        deadline = time.time() + 45.0
        while sched.cycles_completed < 1 and time.time() < deadline:
            time.sleep(0.2)
        sched.stop(timeout=5.0)

        assert sched.last_error is None, f"后台增量调度异常: {sched.last_error}"
        assert sched.cycles_completed >= 1
        rep = sched.last_cycle_report
        assert rep is not None

        raw_rep = rep["raw_records_auto_clean"]
        l1_rep = rep["patient_l1_memory_sync"]

        # 2 条原始存证全部被消费：寒暄被自主判 NOOP 跳过，脏病历成功创建 1 条标准化临床事件
        assert raw_rep["raw_processed_count"] == 2
        assert raw_rep["noop_skipped_count"] == 1
        assert raw_rep["events_created_count"] == 1
        assert p_uuid in raw_rep["affected_patients"]

        # 脏患者 L1 热记忆算子精准仅刷新了发生变动的该患者（绝不全表扫描 101 人）
        assert p_uuid in l1_rep["refreshed_patients"]
        assert l1_rep["l1_refreshed_count"] <= 3

        # 3. 核验数据库事件、1:1 血缘指向原 raw_id、FDI 47、磺胺过敏警示已进入 L1 Redis 热缓存
        with admin_connection() as conn:
            ev = conn.execute(
                """
                SELECT event_id, anatomical_site, raw_description, structured_attributes
                FROM clinical_anatomical_events
                WHERE tenant_id = %s AND source_record_id = %s
                """,
                (tenant, src_dirty),
            ).fetchone()
            assert ev is not None
            assert ev["anatomical_site"] == "47"
            assert "13911112222" not in ev["raw_description"]
            assert ev["structured_attributes"]["synced_by"] == "incremental_scheduler"

            lin = conn.execute(
                """
                SELECT raw_id, evidence_quote, char_start, char_end
                FROM data_lineage_links
                WHERE tenant_id = %s AND target_table = 'clinical_anatomical_events' AND target_record_id = %s
                """,
                (tenant, ev["event_id"]),
            ).fetchone()
            assert lin is not None
            assert str(lin["raw_id"]) == q2["raw_id"]
            assert ev["raw_description"][lin["char_start"] : lin["char_end"]] == lin["evidence_quote"]

            gov = conn.execute(
                """
                SELECT action, detail FROM lifecycle_governance_log
                WHERE tenant_id = %s AND layer_code = 'INCREMENTAL_SYNC'
                ORDER BY executed_at DESC LIMIT 1
                """,
                (tenant,),
            ).fetchone()
            assert gov is not None and gov["action"] == "SYNC_CYCLE_OK"

        cached_l1 = r_cli.get(f"dental_hub:l1:{tenant}:{p_uuid}")
        assert cached_l1 is not None
        l1_obj = json.loads(cached_l1)
        assert "磺胺" in l1_obj["l1_profile_summary"]

        # 4. 紧接着再跑 1 个周期：所有算子必须 IDLE（0 重复消费、0 重复刷新！）
        rep2 = sched.run_cycle()
        assert rep2["knowledge_embedding_sync"]["reembedded_count"] == 0
        assert rep2["raw_records_auto_clean"]["raw_processed_count"] == 0
        assert rep2["patient_l1_memory_sync"]["l1_refreshed_count"] == 0
    finally:
        sched.stop(timeout=2.0)
        # 清理本单测临时创建的事件、血缘、治理日志并还原患者原始警示/手机号/Redis水位线
        with admin_connection() as conn:
            with conn.transaction():
                conn.execute(
                    """
                    DELETE FROM reconciliation_audit_log
                    WHERE tenant_id = %s AND target_event_id IN (
                        SELECT event_id FROM clinical_anatomical_events
                        WHERE tenant_id = %s AND source_record_id = ANY(%s)
                    )
                    """,
                    (tenant, tenant, created_source_ids),
                )
                conn.execute(
                    """
                    DELETE FROM data_lineage_links
                    WHERE tenant_id = %s AND target_table = 'clinical_anatomical_events'
                      AND target_record_id IN (
                        SELECT event_id FROM clinical_anatomical_events
                        WHERE tenant_id = %s AND source_record_id = ANY(%s)
                    )
                    """,
                    (tenant, tenant, created_source_ids),
                )
                conn.execute(
                    "DELETE FROM clinical_anatomical_events WHERE tenant_id = %s AND source_record_id = ANY(%s)",
                    (tenant, created_source_ids),
                )
                conn.execute(
                    "DELETE FROM lifecycle_governance_log WHERE tenant_id = %s AND layer_code = 'INCREMENTAL_SYNC'",
                    (tenant,),
                )
                conn.execute(
                    "UPDATE patient_master_index SET clinical_alerts = %s::jsonb WHERE patient_uuid = %s",
                    (json.dumps(orig_alerts, ensure_ascii=False), p_uuid),
                )
        if orig_pii.get("phone"):
            vault.update_contact_phone(p_uuid, orig_pii["phone"])
        sync_dirty_patient_l1_memories_incremental(tenant_id=tenant, store=wm_store)
        r_cli.delete(f"dental_hub:watermarks:{tenant}")
        if orig_wm_hash:
            r_cli.hset(f"dental_hub:watermarks:{tenant}", mapping=orig_wm_hash)
