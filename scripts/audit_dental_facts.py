"""历史临床事实只读审计脚本（任务 2：严格只读，绝不自动篡改任何历史或已发布事实）。

说明：
- 仅在合成租户与门店范围内执行 `SET TRANSACTION READ ONLY` 查询；
- 依据现有 `data_lineage_links` 与 `raw_ingestion_records` 重放新版 Rust 断言解析器；
- 不将后续重新生成的模拟影像（`SIMULATED_DENTAL_PROJECTION` / `IMAGING_AI_AGENT`）作为独立临床证据；
- 输出每个事件的 `event_id`、`anatomical_site`、`old_code`、`new_candidate`、`reason`、`is_released`，
  并将缺少血缘或缺少原始文本的记录单列到 `incomplete_evidence`。
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import tempfile
import uuid

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from dental_hub.config import get_settings
from dental_hub.db import tenant_connection
from dental_hub.mcp_server.dental_twin import extract_clinical_semantic_bundle


def audit_historical_dental_facts(*, tenant_id: str, branch_id: str, limit: int = 1000) -> dict:
    run_id = uuid.uuid4().hex[:12]
    utc_now = datetime.now(timezone.utc)

    with tenant_connection(tenant_id) as conn:
        conn.execute("SET TRANSACTION READ ONLY")

        # 查出存在已发布 3D 快照的患者集合（用于标记 is_released）
        released_rows = conn.execute(
            """
            SELECT DISTINCT patient_uuid
            FROM patient_dental_3d_snapshots
            WHERE tenant_id = %s AND branch_id = %s AND status = 'RELEASED_TO_PATIENT'
            """,
            (tenant_id, branch_id),
        ).fetchall()
        released_patients = {str(r["patient_uuid"]) for r in released_rows}

        rows = conn.execute(
            """
            SELECT e.event_id,
                   e.patient_uuid,
                   e.anatomical_site,
                   e.event_type,
                   e.standard_code,
                   e.raw_description,
                   e.source_system,
                   e.verification_status,
                   e.structured_attributes,
                   l.raw_id,
                   l.evidence_quote,
                   l.char_start,
                   l.char_end,
                   r.source_system AS raw_source_system,
                   r.desensitized_payload
            FROM clinical_anatomical_events e
            LEFT JOIN LATERAL (
                SELECT raw_id, evidence_quote, char_start, char_end
                FROM data_lineage_links
                WHERE tenant_id = e.tenant_id
                  AND target_table = 'clinical_anatomical_events'
                  AND target_record_id = e.event_id
                ORDER BY created_at DESC
                LIMIT 1
            ) l ON TRUE
            LEFT JOIN raw_ingestion_records r
              ON r.tenant_id = e.tenant_id AND r.raw_id = l.raw_id
            WHERE e.tenant_id = %s
              AND e.branch_id = %s
              AND e.is_synthetic = TRUE
              AND e.verification_status IN ('VERIFIED', 'EXTRACTED', 'PENDING_REVIEW')
            ORDER BY e.created_at DESC
            LIMIT %s
            """,
            (tenant_id, branch_id, limit),
        ).fetchall()

    consistent: list[dict] = []
    divergent: list[dict] = []
    incomplete_evidence: list[dict] = []

    for row in rows:
        ev_id = str(row["event_id"])
        pid = str(row["patient_uuid"])
        site = str(row["anatomical_site"] or "")
        ev_type = str(row["event_type"] or "")
        old_code = str(row["standard_code"] or "")
        is_released = pid in released_patients
        payload = row["desensitized_payload"] or {}

        # 不把模拟影像重建当成独立临床证据
        if isinstance(payload, dict) and payload.get("pipeline") == "SIMULATED_DENTAL_PROJECTION":
            incomplete_evidence.append(
                {
                    "event_id": ev_id,
                    "anatomical_site": site,
                    "old_code": old_code,
                    "new_candidate": None,
                    "reason": "证据来源为模拟投影，不构成独立临床证据",
                    "is_released": is_released,
                }
            )
            continue

        raw_text = ""
        if isinstance(payload, dict):
            raw_text = str(payload.get("raw_text") or payload.get("evidence_text") or "").strip()
        quote = str(row["evidence_quote"] or "").strip()
        replay_text = quote or raw_text

        if not row["raw_id"] or not replay_text:
            incomplete_evidence.append(
                {
                    "event_id": ev_id,
                    "anatomical_site": site,
                    "old_code": old_code,
                    "new_candidate": None,
                    "reason": "缺少 data_lineage_links 或原始脱敏证据文本",
                    "is_released": is_released,
                }
            )
            continue

        if ev_type == "TREATMENT_PLAN" or old_code.startswith("PLAN_"):
            consistent.append(
                {
                    "event_id": ev_id,
                    "anatomical_site": site,
                    "old_code": old_code,
                    "new_candidate": old_code,
                    "reason": "治疗计划事件保持原样",
                    "is_released": is_released,
                }
            )
            continue

        bundle = extract_clinical_semantic_bundle(replay_text, is_treatment_plan=False)
        if bundle["status"] != "ok":
            incomplete_evidence.append(
                {
                    "event_id": ev_id,
                    "anatomical_site": site,
                    "old_code": old_code,
                    "new_candidate": None,
                    "reason": f"原生解析器不可用: {bundle.get('error')}",
                    "is_released": is_released,
                }
            )
            continue

        matched = [x for x in bundle["active_findings"] if x["fdi"] == site]
        new_cond = matched[0]["condition"] if matched else None

        old_cond = None
        for prefix in ("DX_", "XRAY3D_", "RESTORED_"):
            if old_code.upper().startswith(prefix):
                old_cond = old_code.upper().removeprefix(prefix)
                break

        if old_cond is not None:
            if new_cond == old_cond:
                consistent.append(
                    {
                        "event_id": ev_id,
                        "anatomical_site": site,
                        "old_code": old_code,
                        "new_candidate": new_cond,
                        "reason": "与新版断言一致",
                        "is_released": is_released,
                    }
                )
            else:
                reason = "重放未产出肯定现症断言"
                if any(p["fdi"] == site for p in bundle["plan_items"]):
                    reason = "重放识别为治疗计划而非现症"
                elif any(n["fdi"] == site for n in bundle["negated_conditions"]):
                    reason = "重放识别为局部否定而非现症"
                elif any(u.get("fdi") == site and u.get("reason") == "OTHER_SUBJECT" for u in bundle["unresolved"]):
                    reason = "重放识别为他人/家属表述"
                elif new_cond is not None:
                    reason = f"重放候选状态变更: {old_cond} -> {new_cond}"
                divergent.append(
                    {
                        "event_id": ev_id,
                        "anatomical_site": site,
                        "old_code": old_code,
                        "new_candidate": new_cond,
                        "reason": reason,
                        "is_released": is_released,
                    }
                )
        else:
            consistent.append(
                {
                    "event_id": ev_id,
                    "anatomical_site": site,
                    "old_code": old_code,
                    "new_candidate": new_cond,
                    "reason": "非牙位形态编码事件，保留只读审计记录",
                    "is_released": is_released,
                }
            )

    return {
        "run_id": run_id,
        "utc_time": utc_now.isoformat(),
        "read_only": True,
        "tenant_id": tenant_id,
        "branch_id": branch_id,
        "scanned_events": len(rows),
        "consistent_count": len(consistent),
        "divergent_count": len(divergent),
        "incomplete_evidence_count": len(incomplete_evidence),
        "divergent": divergent,
        "incomplete_evidence": incomplete_evidence,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="只读审计合成租户历史牙位临床事实（绝不修改任何数据）")
    parser.add_argument("--out-dir", default=None, help="审计报告输出目录，缺省读 DENTAL_VERIFY_DIR 或系统临时目录")
    parser.add_argument("--limit", type=int, default=1000)
    args = parser.parse_args()

    cfg = get_settings()
    report = audit_historical_dental_facts(
        tenant_id=cfg.default_tenant_id,
        branch_id=cfg.default_branch_id,
        limit=args.limit,
    )

    out_dir_str = args.out_dir or os.environ.get("DENTAL_VERIFY_DIR", "").strip()
    out_dir = Path(out_dir_str) if out_dir_str else Path(tempfile.mkdtemp(prefix="dental-audit-facts-"))
    out_dir.mkdir(parents=True, exist_ok=True)
    utc_compact = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_file = out_dir / f"audit_dental_facts_{utc_compact}_{report['run_id']}.json"
    out_file.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(
        json.dumps(
            {
                "report_file": str(out_file),
                "read_only": True,
                "scanned_events": report["scanned_events"],
                "consistent_count": report["consistent_count"],
                "divergent_count": report["divergent_count"],
                "incomplete_evidence_count": report["incomplete_evidence_count"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
