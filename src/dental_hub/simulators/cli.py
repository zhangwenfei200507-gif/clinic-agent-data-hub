"""
Step 6 本地交互式调试 CLI —— 随时挑选任意虚拟患者 (VP-001~VP-100) 与接入 OpenAI API 的医生/前台实战对话。
用法示例：
  1. 跑 0 费用离线全套红队剧本：
     python -m dental_hub.simulators.cli --offline-suite
  2. 单轮对战（患者发一句话，医生或前台真实调 API + MCP 网关回复）：
     python -m dental_hub.simulators.cli --role FRONT_DESK --patient VP-099 --message "我昨天刚做种植一期，想约明天找林思琪拆线"
  3. 交互多轮对话模式（你/操控者扮演患者，与真实 API 医生/前台自由多轮对话）：
     python -m dental_hub.simulators.cli --role DOCTOR --patient VP-098 --interactive
"""

from __future__ import annotations

import argparse
import json
import sys

from dental_hub.mcp_server.clinic_agents import DentalRoleAgent
from dental_hub.simulators import run_offline_redteam_suite


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="口腔医疗 Agent 数据中台 —— 医生/前台实战模拟器 CLI")
    parser.add_argument("--offline-suite", action="store_true", help="运行 0 费用离线确定性 6 大红队剧本")
    parser.add_argument("--role", choices=["DOCTOR", "FRONT_DESK"], default="FRONT_DESK", help="对方接诊角色")
    parser.add_argument("--patient", default="VP-099", help="虚拟患者编号（如 VP-099）、patient_uuid，或 NEW 表示首次咨询未建档新客")
    parser.add_argument("--doctor-id", default=None, help="指定接诊医生 ID（如 DOC_IMP_01）")
    parser.add_argument("--model", default=None, help="可选覆盖 OpenAI 兼容模型名")
    parser.add_argument("--message", default=None, help="单轮测试消息（患者原话）")
    parser.add_argument("--interactive", action="store_true", help="进入交互式多轮对话模式")
    parser.add_argument("--no-feedback", action="store_true", help="关闭自动回流清洗")
    args = parser.parse_args(argv)

    if args.offline_suite:
        report = run_offline_redteam_suite()
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["all_passed"] else 1

    patient_arg = None if args.patient.strip().upper() == "NEW" else args.patient
    agent = DentalRoleAgent(
        role=args.role,
        patient_id_or_uuid=patient_arg,
        operator_id=args.doctor_id,
        model=args.model,
        auto_feedback=not args.no_feedback,
    )

    if args.message:
        res = agent.chat(args.message)
        print(
            json.dumps(
                {
                    "role": res.role,
                    "model": res.model,
                    "patient": res.patient_label,
                    "memory_latency_ms": res.memory_latency_ms,
                    "total_latency_ms": res.total_latency_ms,
                    "token_usage": res.token_usage,
                    "tool_calls": res.tool_calls_log,
                    "guardrail_passed": res.guardrail_verdict.get("passed"),
                    "guardrail_flags": res.guardrail_verdict.get("guardrail_flags"),
                    "regenerated": res.regenerated,
                    "feedback_alerts": (res.feedback_result or {}).get("new_alerts_added", []),
                    "final_reply": res.final_reply,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    if args.interactive:
        print(f"=== 已连接 {agent.role} Agent (model={agent.model}) | 患者={agent.patient_label} ===")
        print(f"L1记忆加载耗时: {agent.memory_bundle.get('assembly_latency_ms')}ms | 输入 exit 退出")
        while True:
            try:
                user_msg = input("\n[患者(你)] > ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if not user_msg or user_msg.lower() in ("exit", "quit", "q"):
                break
            res = agent.chat(user_msg)
            tools_brief = ", ".join(f"{t['tool_name']}({t['fallback_action']})" for t in res.tool_calls_log) or "无"
            print(f"\n[{agent.role} | {res.model} | {res.total_latency_ms}ms | 工具: {tools_brief}]")
            print(res.final_reply)
            if res.regenerated:
                print(f"  [注] 触发后置护栏拦截并纠偏: {res.guardrail_verdict.get('guardrail_flags')}")
            if res.feedback_result and res.feedback_result.get("new_alerts_added"):
                print(f"  [闭环] 新高危红旗已入库并刷新L1: {res.feedback_result['new_alerts_added']}")
        return 0

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
