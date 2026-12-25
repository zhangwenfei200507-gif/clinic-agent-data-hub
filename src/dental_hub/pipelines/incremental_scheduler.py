"""
Step 8.6 增量水位线同步与自动清洗调度器（CocoIndex 范式，零改表实现）。
=======================================================================
独立于全量批处理，实现三大增量自治同步算子与后台定时调度：
  1. 知识切片增量向量同步 (`sync_knowledge_embeddings_incremental`)：
     仅对新增/正文指纹变更/向量缺失的知识切片计算 1024 维真语义向量，无变更 0 API 消耗；
  2. 原始存证增量自动清洗 (`sync_uncleaned_raw_records_incremental`)：
     按 `raw_ingestion_records.ingested_at` 水位线自动拉取待清洗 `RAW_FEED_*` 存证，
     驱动 Step 8 `AgenticCleaningEngine` 自主门控/本体对齐/双时态仲裁落盘，且绝不重复消费；
  3. 脏患者 L1 热记忆增量同步 (`sync_dirty_patient_l1_memories_incremental`)：
     按 `updated_at` 水位线仅刷新近期发生过事实或警示变动的患者 PG 画像与 Redis 7 热缓存。

水位线采用 Redis 7 Hash + 本地 JSON 原子快照双持久化，运行摘要复用 `lifecycle_governance_log`（0 表结构改动）。
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import threading
import time
from typing import Any
from uuid import uuid4

from dental_hub.config import business_today_iso
from dental_hub.config import get_settings
from dental_hub.db import admin_connection, canonical_sha256, get_redis_client
from dental_hub.edge_privacy.deidentifier import desensitize_free_text
from dental_hub.edge_privacy.vault import LocalIdentityVault
from dental_hub.knowledge.embeddings import SemanticEmbeddingService, reembed_all_knowledge_chunks
from dental_hub.memory import refresh_patient_l1_memory
from dental_hub.pipelines.agentic_cleaner import AgenticCleaningEngine, get_agentic_cleaning_engine
from dental_hub.pipelines.feedback_cleaner import CleaningService


# ---------------------------------------------------------------------------
# 1. 双持久化水位线账本（Redis 7 + 本地 JSON 文件，零改表）
# ---------------------------------------------------------------------------


class WatermarkStore:
    """增量同步高水位线持久化管理器（Redis 优先 + 本地 JSON 兜底）。"""

    def __init__(self, state_file: Path | None = None) -> None:
        settings = get_settings()
        self.state_file = state_file or (settings.resolved_object_store_dir / "watermarks_state.json")

    def _redis_key(self, tenant_id: str) -> str:
        return f"dental_hub:watermarks:{tenant_id}"

    def _load_file_state(self) -> dict[str, dict[str, str]]:
        if not self.state_file.exists():
            return {}
        try:
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _save_file_state(self, data: dict[str, dict[str, str]]) -> None:
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.state_file)

    def get(self, tenant_id: str, slot: str) -> str | None:
        try:
            val = get_redis_client().hget(self._redis_key(tenant_id), slot)
            if val:
                return val.decode("utf-8") if isinstance(val, bytes) else str(val)
        except Exception:
            pass
        return self._load_file_state().get(tenant_id, {}).get(slot)

    def set(self, tenant_id: str, slot: str, value: str) -> None:
        try:
            get_redis_client().hset(self._redis_key(tenant_id), slot, value)
        except Exception:
            pass
        state = self._load_file_state()
        state.setdefault(tenant_id, {})[slot] = value
        self._save_file_state(state)

    def get_all(self, tenant_id: str) -> dict[str, str]:
        merged = dict(self._load_file_state().get(tenant_id, {}))
        try:
            raw_map = get_redis_client().hgetall(self._redis_key(tenant_id)) or {}
            for k, v in raw_map.items():
                ks = k.decode("utf-8") if isinstance(k, bytes) else str(k)
                vs = v.decode("utf-8") if isinstance(v, bytes) else str(v)
                merged[ks] = vs
        except Exception:
            pass
        return merged


# ---------------------------------------------------------------------------
# 2. 上游原始记录入湖投递辅助（仅做宪法脱敏 + Bronze 存证，待增量调度器异步清洗）
# ---------------------------------------------------------------------------


def enqueue_raw_clinical_record(
    *,
    patient_uuid: str,
    raw_text: str,
    speaker_role: str = "DOCTOR",
    source_system: str = "RAW_FEED_VOICE_EMR",
    interaction_date: str | None = None,
    tenant_id: str | None = None,
    branch_id: str | None = None,
    doctor_id: str | None = None,
    source_record_id: str | None = None,
    is_synthetic: bool = True,
) -> dict[str, Any]:
    """将上游脏文本先执行脱敏并落盘不可变表 raw_ingestion_records，等待增量调度器自动清洗。"""
    settings = get_settings()
    t_id = tenant_id or settings.default_tenant_id
    b_id = branch_id or settings.default_branch_id
    role_upper = speaker_role.strip().upper()
    if role_upper not in ("DOCTOR", "PATIENT", "CLINIC_STAFF"):
        raise ValueError(f"防自举宪法禁止入湖非人类角色发言: {speaker_role}")
    if not source_system.startswith("RAW_FEED_"):
        raise ValueError("待增量自动清洗的原始入湖来源必须以 RAW_FEED_ 为前缀")

    vault = LocalIdentityVault()
    pii = vault.restore_pii_for_delivery(patient_uuid) or {}
    deid = desensitize_free_text(
        raw_text,
        known_names=[pii["full_name"]] if pii.get("full_name") else [],
        known_addresses=[pii["address"]] if pii.get("address") else [],
    )
    for phone in deid.extracted_phones:
        vault.update_contact_phone(patient_uuid, phone)

    rec_id = source_record_id or f"FEED-{uuid4().hex[:12]}"
    payload = {
        "patient_uuid": patient_uuid,
        "branch_id": b_id,
        "doctor_id": doctor_id,
        "speaker_role": role_upper,
        "source_channel": source_system,
        "interaction_date": interaction_date or business_today_iso(),
        "cleaned_text": deid.cleaned_text.strip(),
    }
    sha = canonical_sha256(payload)
    tier = 2 if role_upper == "DOCTOR" else 3

    with admin_connection() as conn:
        with conn.transaction():
            row = conn.execute(
                """
                INSERT INTO raw_ingestion_records (
                    batch_id, tenant_id, source_system, authority_tier, speaker_role,
                    source_record_id, desensitized_payload, payload_sha256, is_synthetic
                ) VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s)
                ON CONFLICT (tenant_id, source_system, source_record_id, payload_sha256)
                DO NOTHING
                RETURNING raw_id, ingested_at
                """,
                (
                    uuid4(),
                    t_id,
                    source_system,
                    tier,
                    role_upper,
                    rec_id,
                    json.dumps(payload, ensure_ascii=False),
                    sha,
                    is_synthetic,
                ),
            ).fetchone()

    return {
        "status": "ENQUEUED" if row else "ALREADY_EXISTS",
        "raw_id": str(row["raw_id"]) if row else None,
        "source_record_id": rec_id,
        "ingested_at": row["ingested_at"].isoformat() if row else None,
        "cleaned_text": payload["cleaned_text"],
    }


# ---------------------------------------------------------------------------
# 3. 三大独立增量同步算子
# ---------------------------------------------------------------------------


def sync_knowledge_embeddings_incremental(
    *,
    tenant_id: str | None = None,
    store: WatermarkStore | None = None,
    service: SemanticEmbeddingService | None = None,
) -> dict[str, Any]:
    """算子 1：按正文 SHA-256 指纹与模型版本，仅增量重嵌入新增或变更的知识切片。"""
    settings = get_settings()
    t_id = tenant_id or settings.default_tenant_id
    wm = store or WatermarkStore()
    res = reembed_all_knowledge_chunks(
        force=False,
        tenant_id=t_id,
        service=service,
        reindex_hnsw=True,
    )
    now_iso = datetime.now(timezone.utc).isoformat()
    wm.set(t_id, "knowledge_embedding_sync_at", now_iso)
    res["watermark_updated_to"] = now_iso
    return res


def sync_uncleaned_raw_records_incremental(
    *,
    tenant_id: str | None = None,
    batch_limit: int = 20,
    store: WatermarkStore | None = None,
    engine: AgenticCleaningEngine | None = None,
) -> dict[str, Any]:
    """算子 2：按高水位线增量拉取尚未消费的 RAW_FEED_* 原始存证，驱动 Step 8 多智能体自动清洗落盘。"""
    t0 = time.perf_counter()
    settings = get_settings()
    t_id = tenant_id or settings.default_tenant_id
    wm = store or WatermarkStore()
    cleaner = engine or get_agentic_cleaning_engine()

    prev_wm = wm.get(t_id, "raw_records_ingested_at") or "1970-01-01T00:00:00+00:00"
    seen_ids_raw = wm.get(t_id, "raw_records_consumed_ids") or "[]"
    try:
        consumed_ids: list[str] = list(json.loads(seen_ids_raw))
    except Exception:
        consumed_ids = []
    consumed_set = set(consumed_ids)

    with admin_connection() as conn:
        pending_rows = conn.execute(
            """
            SELECT r.raw_id, r.source_system, r.speaker_role, r.source_record_id,
                   r.desensitized_payload, r.payload_sha256, r.is_synthetic, r.ingested_at
            FROM raw_ingestion_records r
            LEFT JOIN data_lineage_links l
              ON l.raw_id = r.raw_id AND l.target_table = 'clinical_anatomical_events'
            WHERE r.tenant_id = %s
              AND r.source_system LIKE 'RAW_FEED_%%'
              AND r.speaker_role IN ('DOCTOR', 'PATIENT', 'CLINIC_STAFF')
              AND NOT EXISTS (SELECT 1 FROM cleaning_decisions d WHERE d.tenant_id=r.tenant_id
                                AND d.source_key=r.raw_id::text)
              AND l.lineage_id IS NULL
            ORDER BY r.ingested_at ASC, r.raw_id ASC
            LIMIT %s
            """,
            (t_id, batch_limit),
        ).fetchall()

    candidates = [r for r in pending_rows if str(r["raw_id"]) not in consumed_set]
    processed_count = 0
    events_created: list[str] = []
    noop_skipped = 0
    dedup_skipped = 0
    conflicts_flagged = 0
    dirty_patients: set[str] = set()
    latest_ts = prev_wm

    for raw in candidates:
        raw_id_str = str(raw["raw_id"])
        payload = raw["desensitized_payload"] or {}
        p_uuid = payload.get("patient_uuid")
        clean_text = (payload.get("cleaned_text") or "").strip()
        interaction_date = str(payload.get("interaction_date") or datetime.now(timezone.utc).date().isoformat())
        branch_id = str(payload.get("branch_id") or settings.default_branch_id)
        doctor_id = payload.get("doctor_id")
        ingested_iso = raw["ingested_at"].isoformat()
        if ingested_iso > latest_ts:
            latest_ts = ingested_iso

        if not p_uuid or not clean_text:
            consumed_ids.append(raw_id_str)
            consumed_set.add(raw_id_str)
            noop_skipped += 1
            processed_count += 1
            continue

        result = CleaningService.consume(raw,t_id,branch_id,p_uuid,interaction_date,doctor_id,clean_text,cleaner)
        events_created.extend(result["events_created"])
        noop_skipped += result["skipped_low_signal_messages_count"]
        dedup_skipped += result["deduplicated_events_count"]
        conflicts_flagged += result["conflicts_flagged_count"]
        if result["events_created"]:
            dirty_patients.add(p_uuid)

        consumed_ids.append(raw_id_str)
        consumed_set.add(raw_id_str)
        processed_count += 1

    # 推进高水位线（保留最近 200 个已消费 raw_id 游标防同时间戳边界重放）
    if processed_count > 0:
        wm.set(t_id, "raw_records_ingested_at", latest_ts)
        wm.set(t_id, "raw_records_consumed_ids", json.dumps(consumed_ids[-200:], ensure_ascii=False))

    return {
        "status": "CONSUMED" if processed_count > 0 else "IDLE",
        "previous_watermark": prev_wm,
        "new_watermark": latest_ts,
        "raw_processed_count": processed_count,
        "events_created_count": len(events_created),
        "events_created": events_created,
        "noop_skipped_count": noop_skipped,
        "dedup_skipped_count": dedup_skipped,
        "conflicts_flagged_count": conflicts_flagged,
        "affected_patients": sorted(dirty_patients),
        "elapsed_ms": int((time.perf_counter() - t0) * 1000),
    }


def sync_dirty_patient_l1_memories_incremental(
    *,
    tenant_id: str | None = None,
    store: WatermarkStore | None = None,
) -> dict[str, Any]:
    """算子 3：按 updated_at 水位线精准定位近期有临床事件或画像变更的脏患者，增量刷新 PG + Redis L1 热记忆。"""
    t0 = time.perf_counter()
    settings = get_settings()
    t_id = tenant_id or settings.default_tenant_id
    wm = store or WatermarkStore()

    prev_wm = wm.get(t_id, "patient_l1_sync_at")

    with admin_connection() as conn:
        db_now = conn.execute("SELECT NOW() AS db_now").fetchone()["db_now"].isoformat()
        # 首次冷启动建立基线水位线，避免误把历史全部老客当成增量变动
        if not prev_wm:
            wm.set(t_id, "patient_l1_sync_at", db_now)
            return {
                "status": "BASELINE_INITIALIZED",
                "previous_watermark": None,
                "new_watermark": db_now,
                "l1_refreshed_count": 0,
                "refreshed_patients": [],
                "elapsed_ms": int((time.perf_counter() - t0) * 1000),
            }

        rows = conn.execute(
            """
            SELECT DISTINCT p.patient_uuid
            FROM patient_master_index p
            LEFT JOIN clinical_anatomical_events e
              ON e.tenant_id = p.tenant_id AND e.patient_uuid = p.patient_uuid
            WHERE p.tenant_id = %s
              AND p.is_deleted = FALSE
              AND p.storage_tier <> 'COLD'
              AND (
                  p.updated_at > %s::timestamptz
                  OR e.updated_at > %s::timestamptz
              )
            """,
            (t_id, prev_wm, prev_wm),
        ).fetchall()

    refreshed: list[str] = []
    for r in rows:
        p_uuid = str(r["patient_uuid"])
        refresh_patient_l1_memory(t_id, p_uuid)
        refreshed.append(p_uuid)

    with admin_connection() as conn:
        new_wm = conn.execute("SELECT NOW() AS db_now").fetchone()["db_now"].isoformat()
    wm.set(t_id, "patient_l1_sync_at", new_wm)

    return {
        "status": "REFRESHED" if refreshed else "IDLE",
        "previous_watermark": prev_wm,
        "new_watermark": new_wm,
        "l1_refreshed_count": len(refreshed),
        "refreshed_patients": refreshed,
        "elapsed_ms": int((time.perf_counter() - t0) * 1000),
    }


# ---------------------------------------------------------------------------
# 4. 统一增量自治调度器（单次执行 + 零依赖后台定时循环）
# ---------------------------------------------------------------------------


class IncrementalSyncScheduler:
    """中台增量水位线自动调度器（支持单次触发与守护线程定时轮询）。"""

    def __init__(
        self,
        *,
        tenant_id: str | None = None,
        store: WatermarkStore | None = None,
        embedding_service: SemanticEmbeddingService | None = None,
        cleaning_engine: AgenticCleaningEngine | None = None,
    ) -> None:
        settings = get_settings()
        self.tenant_id = tenant_id or settings.default_tenant_id
        self.store = store or WatermarkStore()
        self.embedding_service = embedding_service
        self.cleaning_engine = cleaning_engine
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self.cycles_completed = 0
        self.last_cycle_report: dict[str, Any] | None = None
        self.last_error: str | None = None

    def run_cycle(self) -> dict[str, Any]:
        """执行一个完整增量同步周期（知识向量增量 -> 原始存证自动清洗 -> 脏患者 L1 热记忆刷新）。"""
        with self._lock:
            t0 = time.perf_counter()
            kb_res = sync_knowledge_embeddings_incremental(
                tenant_id=self.tenant_id,
                store=self.store,
                service=self.embedding_service,
            )
            raw_res = sync_uncleaned_raw_records_incremental(
                tenant_id=self.tenant_id,
                store=self.store,
                engine=self.cleaning_engine,
            )
            l1_res = sync_dirty_patient_l1_memories_incremental(
                tenant_id=self.tenant_id,
                store=self.store,
            )

            report = {
                "tenant_id": self.tenant_id,
                "executed_at": datetime.now(timezone.utc).isoformat(),
                "knowledge_embedding_sync": kb_res,
                "raw_records_auto_clean": raw_res,
                "patient_l1_memory_sync": l1_res,
                "total_elapsed_ms": int((time.perf_counter() - t0) * 1000),
            }

            has_work = (
                kb_res["reembedded_count"] > 0
                or raw_res["raw_processed_count"] > 0
                or l1_res["l1_refreshed_count"] > 0
            )
            if has_work:
                with admin_connection() as conn:
                    with conn.transaction():
                        conn.execute(
                            """
                            INSERT INTO lifecycle_governance_log (
                                tenant_id, layer_code, target_ref, action, detail, as_of_time
                            ) VALUES (%s, 'INCREMENTAL_SYNC', %s, 'SYNC_CYCLE_OK', %s::jsonb, NOW())
                            """,
                            (
                                self.tenant_id,
                                f"cycle-{self.cycles_completed + 1}",
                                json.dumps(
                                    {
                                        "reembedded_count": kb_res["reembedded_count"],
                                        "raw_processed_count": raw_res["raw_processed_count"],
                                        "events_created_count": raw_res["events_created_count"],
                                        "l1_refreshed_count": l1_res["l1_refreshed_count"],
                                    },
                                    ensure_ascii=False,
                                ),
                            ),
                        )

            self.cycles_completed += 1
            self.last_cycle_report = report
            return report

    def start(self, interval_seconds: float = 15.0) -> None:
        """启动后台定时增量同步守护线程。"""
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()

        def _loop() -> None:
            while not self._stop_event.is_set():
                try:
                    self.run_cycle()
                    self.last_error = None
                except Exception as exc:
                    self.last_error = str(exc)
                self._stop_event.wait(timeout=max(0.1, float(interval_seconds)))

        self._thread = threading.Thread(target=_loop, name="dental-hub-incremental-sync", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        """优雅停止后台增量调度线程。"""
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=timeout)


if __name__ == "__main__":
    import argparse
    import signal

    parser = argparse.ArgumentParser(description="数据中台增量水位线与自动清洗调度器")
    parser.add_argument("--daemon", action="store_true", help="作为独立单实例守护容器常驻运行")
    parser.add_argument("--interval", type=float, default=None, help="轮询间隔秒数（默认读取 INCREMENTAL_SCHEDULER_INTERVAL_SECONDS）")
    args = parser.parse_args()

    cfg = get_settings()
    sched = IncrementalSyncScheduler(tenant_id=cfg.default_tenant_id)
    if args.daemon:
        interval = args.interval or float(cfg.incremental_scheduler_interval_seconds)
        stop_flag = threading.Event()

        def _handle_sig(_signum, _frame):
            stop_flag.set()

        signal.signal(signal.SIGTERM, _handle_sig)
        signal.signal(signal.SIGINT, _handle_sig)
        sched.start(interval_seconds=interval)
        print(f"增量调度守护容器已启动（tenant={cfg.default_tenant_id} interval={interval}s）", flush=True)
        stop_flag.wait()
        sched.stop()
    else:
        print(json.dumps(sched.run_cycle(), ensure_ascii=False, indent=2))
