"""任务 5：MCP 高并发接入成本独立评估器（只读测试结果 JSON，零错误与性能预算分开判定，缺项即失败）。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import statistics
from typing import Any

REQUIRED_CONCURRENCIES = ("1", "8", "32")
REQUIRED_ROUNDS = 5
DEFAULT_BUDGET_MS = 10.0


def evaluate_cost_report(data: Any, *, budget_ms: float = DEFAULT_BUDGET_MS) -> dict[str, Any]:
    """严格校验 M8 结果 JSON，分别判定完整性、零错误、业务等价与每档五轮 P95 差额中位数 < budget_ms。"""
    errors: list[str] = []
    if not isinstance(data, dict):
        return {
            "schema_valid": False,
            "zero_errors_passed": False,
            "equivalence_passed": False,
            "budget_passed": False,
            "overall_passed": False,
            "budget_ms": budget_ms,
            "schema_errors": ["输入根对象必须为 JSON 字典"],
            "tiers": {},
        }

    m8 = data.get("m8_access_cost")
    if not isinstance(m8, dict):
        return {
            "schema_valid": False,
            "zero_errors_passed": False,
            "equivalence_passed": False,
            "budget_passed": False,
            "overall_passed": False,
            "budget_ms": budget_ms,
            "schema_errors": ["缺少 m8_access_cost 字段"],
            "tiers": {},
        }

    by_conc = m8.get("by_concurrency")
    if not isinstance(by_conc, dict):
        errors.append("m8_access_cost 缺少 by_concurrency 字典")
        by_conc = {}

    tiers: dict[str, Any] = {}
    all_zero_errors = True
    all_equiv = True
    all_budget_ok = True

    for conc in REQUIRED_CONCURRENCIES:
        tier = by_conc.get(conc)
        if not isinstance(tier, dict):
            errors.append(f"缺少并发档位 {conc}")
            all_zero_errors = False
            all_equiv = False
            all_budget_ok = False
            continue

        rounds = tier.get("rounds")
        if not isinstance(rounds, list) or len(rounds) < REQUIRED_ROUNDS:
            errors.append(f"并发档位 {conc} 轮次不足（需 {REQUIRED_ROUNDS} 轮，实际 {len(rounds) if isinstance(rounds, list) else 0}）")
            all_zero_errors = False
            all_equiv = False
            all_budget_ok = False
            continue

        orders: set[str] = set()
        raw_diffs: list[float] = []
        raw_in_p95: list[float] = []
        raw_ht_p95: list[float] = []
        tier_inproc_errors = 0
        tier_http_errors = 0
        tier_equiv_ok = True
        tier_valid = True

        for r_idx, rd in enumerate(rounds, start=1):
            if not isinstance(rd, dict):
                errors.append(f"并发 {conc} 第 {r_idx} 轮非对象")
                tier_valid = False
                continue
            order = rd.get("order")
            if isinstance(order, str) and order.strip():
                orders.add(order.strip())
            else:
                errors.append(f"并发 {conc} 第 {r_idx} 轮缺少 order（交替顺序标识）")
                tier_valid = False

            in_blk = rd.get("inprocess_ms")
            ht_blk = rd.get("mcp_http_ms")
            if not isinstance(in_blk, dict) or not isinstance(ht_blk, dict):
                errors.append(f"并发 {conc} 第 {r_idx} 轮缺少 inprocess_ms 或 mcp_http_ms")
                tier_valid = False
                continue

            for blk_name, blk in (("inprocess_ms", in_blk), ("mcp_http_ms", ht_blk)):
                for key in ("p50", "p95", "p99", "errors"):
                    if key not in blk or isinstance(blk[key], bool) or not isinstance(blk[key], (int, float)):
                        errors.append(f"并发 {conc} 第 {r_idx} 轮 {blk_name} 缺少合法数值字段 {key}")
                        tier_valid = False

            if "equivalence_ok" not in rd or not isinstance(rd["equivalence_ok"], bool):
                errors.append(f"并发 {conc} 第 {r_idx} 轮缺少布尔字段 equivalence_ok")
                tier_valid = False
                tier_equiv_ok = False
            elif not rd["equivalence_ok"]:
                tier_equiv_ok = False

            if tier_valid:
                in_p95 = float(in_blk["p95"])
                ht_p95 = float(ht_blk["p95"])
                diff = round(ht_p95 - in_p95, 3)
                raw_in_p95.append(in_p95)
                raw_ht_p95.append(ht_p95)
                raw_diffs.append(diff)
                tier_inproc_errors += int(in_blk["errors"])
                tier_http_errors += int(ht_blk["errors"])

        if len(orders) < 2:
            errors.append(f"并发 {conc} 未体现交替执行顺序（实际顺序集合: {sorted(orders)}）")
            tier_valid = False

        if not tier_valid or not raw_diffs:
            all_zero_errors = False
            all_equiv = False
            all_budget_ok = False
            tiers[conc] = {"valid": False}
            continue

        median_diff = round(float(statistics.median(raw_diffs)), 3)
        max_diff = round(max(raw_diffs), 3)
        min_diff = round(min(raw_diffs), 3)
        spread = round(max_diff - min_diff, 3)
        stdev = round(float(statistics.stdev(raw_diffs)), 3) if len(raw_diffs) >= 2 else 0.0
        tier_zero_err = (tier_inproc_errors == 0 and tier_http_errors == 0)
        tier_budget_ok = median_diff < budget_ms

        if not tier_zero_err:
            all_zero_errors = False
        if not tier_equiv_ok:
            all_equiv = False
        if not tier_budget_ok:
            all_budget_ok = False

        tiers[conc] = {
            "valid": True,
            "rounds_count": len(rounds),
            "orders_observed": sorted(orders),
            "raw_inprocess_p95_ms": raw_in_p95,
            "raw_mcp_http_p95_ms": raw_ht_p95,
            "raw_extra_p95_ms": raw_diffs,
            "median_extra_p95_ms": median_diff,
            "max_extra_p95_ms": max_diff,
            "min_extra_p95_ms": min_diff,
            "spread_ms": spread,
            "stdev_ms": stdev,
            "inprocess_errors": tier_inproc_errors,
            "http_errors": tier_http_errors,
            "zero_errors_passed": tier_zero_err,
            "equivalence_passed": tier_equiv_ok,
            "budget_passed": tier_budget_ok,
            "verdict": "达标" if (tier_zero_err and tier_equiv_ok and tier_budget_ok) else ("超标" if not tier_budget_ok else "失败"),
        }

    schema_valid = len(errors) == 0 and len(tiers) == len(REQUIRED_CONCURRENCIES)
    overall = schema_valid and all_zero_errors and all_equiv and all_budget_ok
    return {
        "schema_valid": schema_valid,
        "schema_errors": errors,
        "budget_ms": budget_ms,
        "zero_errors_passed": schema_valid and all_zero_errors,
        "equivalence_passed": schema_valid and all_equiv,
        "budget_passed": schema_valid and all_budget_ok,
        "overall_passed": overall,
        "tiers": tiers,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="独立评估 M8 高并发 MCP 接入成本结果（只读 JSON）")
    parser.add_argument("--input", required=True, help="task8_isolated_r5_r6_m6_m8.json 路径")
    parser.add_argument("--budget-ms", type=float, default=DEFAULT_BUDGET_MS, help="P95 差额中位数预算上限（默认 10.0 ms）")
    parser.add_argument("--out", default="", help="可选：独立写入评估汇总 JSON 路径")
    args = parser.parse_args(argv)

    in_path = Path(args.input)
    if not in_path.exists():
        print(json.dumps({"error": f"结果文件不存在: {in_path}", "overall_passed": False}, ensure_ascii=False))
        return 2

    raw = json.loads(in_path.read_text(encoding="utf-8"))
    report = evaluate_cost_report(raw, budget_ms=args.budget_ms)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    print(text)
    if args.out:
        out_p = Path(args.out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(text, encoding="utf-8")
    return 0 if report["overall_passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
