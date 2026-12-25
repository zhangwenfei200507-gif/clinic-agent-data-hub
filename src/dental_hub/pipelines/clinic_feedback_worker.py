"""处理诊所持久化回流。消费 Outbox 后统一经由 McpDispatcher 调用标准 MCP 工具 submit_interaction_feedback。"""

from __future__ import annotations

import logging
import os
import time

from psycopg.types.json import Jsonb

WORKER_MAX_ATTEMPTS = max(1, int(os.getenv("CLINIC_WORKER_MAX_ATTEMPTS", "8")))
WORKER_BRANCH_MAX_INFLIGHT = max(1, int(os.getenv("CLINIC_WORKER_BRANCH_MAX_INFLIGHT", "4")))

from dental_hub.config import get_settings
from dental_hub.db import get_redis_client, tenant_connection
from dental_hub.edge_privacy.deidentifier import desensitize_free_text
from dental_hub.knowledge.terminology import (
    get_ontology_index,
    start_term_reload_listener,
    sync_pg_dictionaries_to_core,
)
from dental_hub.mcp_server.dispatcher import McpDispatcher
from dental_hub.mcp_server.mcp_protocol import MCP_STATELESS_VERSION
from dental_hub.mcp_server.schemas import OperatorContext
from dental_hub.pipelines.feedback_cleaner import process_agent_feedback

logger = logging.getLogger(__name__)


def build_mcp_feedback_params(conn, job) -> tuple[OperatorContext, dict]:
    """根据 clinic_feedback_jobs 构建经标准 MCP 工具 submit_interaction_feedback 投递的上下文与脱敏入参。"""
    is_doctor = job["actor_type"] == "DOCTOR"
    messages = conn.execute(
        """SELECT m.message_id,m.sender_type,m.content,m.hub_trace_id,p.is_synthetic
        FROM clinic_consult_threads t
        JOIN patient_master_index p ON p.tenant_id=t.tenant_id AND p.patient_uuid=t.patient_uuid AND NOT p.is_deleted
        JOIN clinic_consult_messages m ON m.tenant_id=t.tenant_id AND m.thread_id=t.thread_id
        JOIN unnest(%s::uuid[]) WITH ORDINALITY selected(id, position) ON selected.id=m.message_id
        WHERE t.tenant_id=%s AND t.branch_id=%s AND t.thread_id=%s AND t.patient_uuid=%s
          AND (NOT %s OR (t.status='RESOLVED' AND t.assigned_doctor_id=%s))
          AND ((m.sender_type='PATIENT' AND m.sender_id=t.account_id::text)
               OR (%s AND m.sender_type='REAL_DOCTOR' AND m.sender_id=%s))
        ORDER BY selected.position""",
        (
            job["message_ids"],
            job["tenant_id"],
            job["branch_id"],
            job["thread_id"],
            job["patient_uuid"],
            is_doctor,
            job["actor_id"],
            is_doctor,
            job["actor_id"],
        ),
    ).fetchall()
    if len(messages) != len(job["message_ids"]):
        raise ValueError("回流消息与原会话不匹配")

    # 只有按消息预分配的轮次可作为父调用。医生批次、历史消息及本地回复不猜测来源。
    source_trace_id = None
    if not is_doctor and len(messages) == 1 and messages[0]["sender_type"] == "PATIENT":
        source_trace_id = messages[0]["hub_trace_id"]

    ctx = OperatorContext(
        tenant_id=job["tenant_id"],
        branch_id=job["branch_id"],
        operator_id=str(job["actor_id"] or "CLINIC_FEEDBACK_WORKER"),
        operator_role="DOCTOR" if is_doctor else "SYSTEM",
        agent_id="AUTO_CLEANING_WORKER",
        trace_id=str(job["job_id"]),
        parent_trace_id=source_trace_id,
        transport="worker_mcp",
        mcp_protocol_version=MCP_STATELESS_VERSION,
        version_source="internal_contract",
        validation_outcome="accepted",
    )
    params = {
        "patient_uuid": str(job["patient_uuid"]),
        "source_channel": "CLINIC_DOCTOR_VISIT" if is_doctor else "CLINIC_AI_FRONT_DESK",
        "interaction_date": job["interaction_date"].isoformat(),
        "doctor_id": job["actor_id"] if is_doctor else None,
        "is_synthetic": bool(messages[0]["is_synthetic"]),
        "job_id": str(job["job_id"]),
        "thread_id": str(job["thread_id"]),
        "source_trace_id": source_trace_id,
        "messages": [
            {
                "message_id": str(row["message_id"]),
                "source_trace_id": row["hub_trace_id"] if row["sender_type"] == "PATIENT" else None,
                "speaker": "DOCTOR" if row["sender_type"] == "REAL_DOCTOR" else "PATIENT",
                "text": desensitize_free_text(row["content"]).cleaned_text,
            }
            for row in messages
        ],
    }
    return ctx, params


def invalidate_l1(tenant_id, patient_uuid):
    get_redis_client().delete(f"dental_hub:l1:{tenant_id}:{patient_uuid}")


def audit(conn, job, action, failure=None):
    detail = {"job_id": str(job["job_id"]), "message_count": len(job["message_ids"])}
    if failure:
        detail.update(failure=failure, retry=True)
    conn.execute(
        """INSERT INTO clinic_platform_audit_log
        (tenant_id,actor_type,actor_id,action,target_ref,decision,detail) VALUES(%s,%s,%s,%s,%s,%s,%s)""",
        (
            job["tenant_id"],
            job["actor_type"],
            job["actor_id"],
            action,
            str(job["thread_id"]),
            "DENY" if failure else "ALLOW",
            Jsonb(detail),
        ),
    )


def run_once(tenant_id, branch_id, *, max_attempts: int = WORKER_MAX_ATTEMPTS):
    with tenant_connection(tenant_id) as conn:
        # 按门店施加并发槽位保护（通过 PostgreSQL 事务级咨询锁槽位控制单店最大并发）
        slot_acquired = False
        for slot in range(WORKER_BRANCH_MAX_INFLIGHT):
            slot_key = f"clinic-feedback-branch:{tenant_id}:{branch_id}:slot:{slot}"
            if conn.execute(
                "SELECT pg_try_advisory_xact_lock(hashtextextended(%s,0)) AS locked", (slot_key,)
            ).fetchone()["locked"]:
                slot_acquired = True
                break
        if not slot_acquired:
            return False

        job = conn.execute(
            """SELECT * FROM clinic_feedback_jobs
            WHERE tenant_id=%s AND branch_id=%s AND state<>'SYNCED'
              AND attempts<%s AND available_at<=clock_timestamp()
            ORDER BY available_at,created_at,job_id LIMIT 1 FOR UPDATE SKIP LOCKED""",
            (tenant_id, branch_id, max_attempts),
        ).fetchone()
        if not job:
            return False
        if job["state"] == "PENDING":
            lock_key = f"clinic-feedback:{tenant_id}:{job['patient_uuid']}"
            if not conn.execute(
                "SELECT pg_try_advisory_xact_lock(hashtextextended(%s,0)) AS locked", (lock_key,)
            ).fetchone()["locked"]:
                return False
        try:
            with conn.transaction():
                if job["state"] == "PENDING":
                    ctx, params = build_mcp_feedback_params(conn, job)
                    dispatcher = McpDispatcher(ctx, principal=None, rpm=240)
                    envelope = dispatcher.dispatch_internal(
                        "submit_interaction_feedback",
                        params,
                        parent_trace_id=ctx.parent_trace_id,
                        trace_id=str(job["job_id"]),
                        transport="worker_mcp",
                        db_connection=conn,
                        feedback_fn=process_agent_feedback,
                    )
                    if envelope.get("status") not in ("success", "blocked"):
                        raise RuntimeError(f"MCP submit_interaction_feedback 返回异常状态: {envelope.get('status')}")
                    conn.execute(
                        """UPDATE clinic_feedback_jobs SET state='CACHE_PENDING',
                        clinical_committed_at=clock_timestamp(),available_at=clock_timestamp(),last_error=NULL
                        WHERE job_id=%s""",
                        (job["job_id"],),
                    )
                else:
                    invalidate_l1(tenant_id, job["patient_uuid"])
                    conn.execute(
                        """UPDATE clinic_feedback_jobs SET state='SYNCED',synced_at=clock_timestamp(),last_error=NULL
                        WHERE job_id=%s""",
                        (job["job_id"],),
                    )
                    audit(conn, job, "FEEDBACK_SYNCED")
        except Exception as error:
            failure = type(error).__name__
            next_attempts = int(job["attempts"] or 0) + 1
            delay = min(300, 2 ** min(next_attempts, 9))
            conn.execute(
                """UPDATE clinic_feedback_jobs SET attempts=%s,last_error=%s,
                available_at=clock_timestamp()+make_interval(secs=>%s) WHERE job_id=%s""",
                (next_attempts, failure, delay, job["job_id"]),
            )
            audit(
                conn,
                job,
                "FEEDBACK_RETRY_EXHAUSTED" if next_attempts >= max_attempts else "FEEDBACK_FAILED",
                failure,
            )
            logger.warning("回流任务等待重试 job=%s attempts=%s/%s reason=%s", job["job_id"], next_attempts, max_attempts, failure)
    return True


def main():
    logging.basicConfig(level=logging.INFO)
    cfg = get_settings()
    try:
        sync_pg_dictionaries_to_core(tenant_id=cfg.default_tenant_id)
        start_term_reload_listener()
    except Exception as exc:
        logger.warning("初始化 Rust 词典热更新监听失败（继续使用静态本体）reason=%s", type(exc).__name__)
    logger.info("诊所回流工作进程已启动（worker_mcp 通道），术语匹配引擎 %s", get_ontology_index().engine)
    while True:
        try:
            if run_once(cfg.default_tenant_id, cfg.default_branch_id):
                continue
        except Exception as error:
            logger.warning("回流工作进程暂不可用 reason=%s", type(error).__name__)
        time.sleep(1)


if __name__ == "__main__":
    main()
