"""任务 5：MCP 高并发成本独立评估器单测（验证零错误下仍能准确判定性能超标及缺项失败）。"""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

from scripts.assess_mcp_cost import evaluate_cost_report


def _make_rounds(diff_ms: float, *, equiv: bool = True, errors: int = 0) -> list[dict]:
    orders = ["inproc_first", "http_first", "inproc_first", "http_first", "inproc_first"]
    out = []
    for idx, order in enumerate(orders, start=1):
        in_p95 = 2.5
        ht_p95 = round(in_p95 + diff_ms, 3)
        out.append(
            {
                "round": idx,
                "order": order,
                "ops_per_path": 1000,
                "inprocess_ms": {"p50": 1.2, "p95": in_p95, "p99": 3.5, "errors": 0},
                "mcp_http_ms": {"p50": round(1.2 + diff_ms * 0.5, 3), "p95": ht_p95, "p99": round(ht_p95 + 2.0, 3), "errors": errors},
                "extra_p95_ms": diff_ms,
                "equivalence_ok": equiv,
            }
        )
    return out


def test_cost_budget_can_fail_with_zero_errors(tmp_path: Path):
    """使用原始复验 P95 差额 5.091 / 49.410 / 179.841 ms，验证评估器分别返回达标、超标、超标，且零错误与性能分开判定。"""
    payload = {
        "m8_access_cost": {
            "by_concurrency": {
                "1": {"rounds": _make_rounds(5.091)},
                "8": {"rounds": _make_rounds(49.410)},
                "32": {"rounds": _make_rounds(179.841)},
            }
        }
    }
    report = evaluate_cost_report(payload, budget_ms=10.0)
    assert report["schema_valid"] is True
    assert report["zero_errors_passed"] is True
    assert report["equivalence_passed"] is True
    assert report["budget_passed"] is False
    assert report["overall_passed"] is False

    assert report["tiers"]["1"]["verdict"] == "达标"
    assert report["tiers"]["1"]["budget_passed"] is True
    assert report["tiers"]["8"]["verdict"] == "超标"
    assert report["tiers"]["8"]["budget_passed"] is False
    assert report["tiers"]["32"]["verdict"] == "超标"
    assert report["tiers"]["32"]["budget_passed"] is False

    # CLI 模式在零错误但性能超标时必须返回非零退出码
    in_file = tmp_path / "raw_m8.json"
    in_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, "scripts/assess_mcp_cost.py", "--input", str(in_file)],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert proc.returncode == 2
    cli_out = json.loads(proc.stdout)
    assert cli_out["zero_errors_passed"] is True
    assert cli_out["budget_passed"] is False


def test_assess_mcp_cost_rejects_missing_tier_rounds_or_equivalence():
    """缺并发档、缺轮次、缺等价断言、缺错误记录时必须判失败。"""
    # 缺 32 档
    r1 = evaluate_cost_report({"m8_access_cost": {"by_concurrency": {"1": {"rounds": _make_rounds(3.0)}, "8": {"rounds": _make_rounds(4.0)}}}})
    assert r1["schema_valid"] is False and r1["overall_passed"] is False

    # 轮次不足 5 轮
    r2 = evaluate_cost_report({"m8_access_cost": {"by_concurrency": {"1": {"rounds": _make_rounds(3.0)[:3]}, "8": {"rounds": _make_rounds(4.0)}, "32": {"rounds": _make_rounds(5.0)}}}})
    assert r2["schema_valid"] is False and r2["overall_passed"] is False

    # 缺 equivalence_ok
    bad_rounds = _make_rounds(3.0)
    del bad_rounds[0]["equivalence_ok"]
    r3 = evaluate_cost_report({"m8_access_cost": {"by_concurrency": {"1": {"rounds": bad_rounds}, "8": {"rounds": _make_rounds(4.0)}, "32": {"rounds": _make_rounds(5.0)}}}})
    assert r3["schema_valid"] is False and r3["overall_passed"] is False

    # 三档均 <10ms、零错误、等价 -> 全部通过
    r_ok = evaluate_cost_report({"m8_access_cost": {"by_concurrency": {"1": {"rounds": _make_rounds(2.1)}, "8": {"rounds": _make_rounds(5.4)}, "32": {"rounds": _make_rounds(8.9)}}}})
    assert r_ok["schema_valid"] is True and r_ok["overall_passed"] is True
