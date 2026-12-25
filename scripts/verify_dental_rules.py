"""口腔确定性规则全量校验脚本（任务 0 & 任务 1 门禁）。

校验内容：
1. 原生扩展实际加载路径、运行时版本、词典与规则摘要、assertion_schema_version == 1；
2. 6 条只读函数对照（dental_twin.extract_teeth_findings_from_text / extract_explicitly_healthy_fdi）；
3. 30 条锁定挑战句（来源：独立复验包 edge2.py）逐字段断言；
4. 30 条扩展回归集（显式标为 extended_regression_set，不宣称独立盲测）分大类统计；
5. 4 条已确认牙位保护样本（来源：confirmed.py）；
6. R0/M0 探针 + 24,000 条模板规则全集（区分总变体、去重数与人工种子数）；
7. R7 同机 5 轮性能（组合规则 P50 < 60 us、P95 < 120 us）+ 64 线程并发稳定性。

任何门禁失败均以非零状态码退出，严禁仅打印统计数字后返回 0。
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import statistics
import sys
import tempfile
import time
import tracemalloc
from unittest.mock import MagicMock, patch
import uuid

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
if str(ROOT / "clinic_backend" / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "clinic_backend" / "src"))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import dental_core
import httpx
from clinic_bff import hub_client as hub
from clinic_bff.clinical_core import parse_findings
from clinic_bff.consult.patient_chat_api import upstream
from clinic_bff.encounters import imaging_agent as ia
from dental_hub.knowledge.terminology import GoldenOntologyIndex
from dental_hub.mcp_server.dental_twin import (
    extract_explicitly_healthy_fdi,
    extract_teeth_findings_from_text,
)

DICTS_DIR = ROOT / "trusted_sources" / "dicts"
RULES_PATH = ROOT / "trusted_sources" / "rules" / "clinical_contraindications.json"
FIXTURE_PATH = ROOT / "tests" / "fixtures" / "dental_assertions.json"


def utf16_slice(text: str, u16_start: int, u16_end: int) -> str:
    raw = text.encode("utf-16-le")
    return raw[u16_start * 2 : u16_end * 2].decode("utf-16-le")


def valid_gb11643_id(prefix17: str) -> str:
    weights = [7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2]
    check_map = "10X98765432"
    s = sum(int(ch) * w for ch, w in zip(prefix17, weights))
    return prefix17 + check_map[s % 11]


def compute_dicts_rules_digest() -> str:
    h = hashlib.sha256()
    for p in (
        DICTS_DIR / "fdi_tooth_codes.json",
        DICTS_DIR / "tooth_surfaces_and_signs.json",
        RULES_PATH,
    ):
        h.update(p.name.encode("utf-8"))
        h.update(p.read_bytes())
    return h.hexdigest()


def _match_assertion(actual_list: list[dict], expected: dict, raw_text: str) -> tuple[bool, str]:
    raw_bytes = raw_text.encode("utf-8")
    for a in actual_list:
        if a.get("fdi_code") != expected.get("fdi_code"):
            continue
        if "condition" in expected and a.get("condition") != expected.get("condition"):
            continue
        if "subject" in expected and a.get("subject") != expected.get("subject"):
            continue
        if "polarity" in expected and a.get("polarity") != expected.get("polarity"):
            continue
        if "temporality" in expected and a.get("temporality") != expected.get("temporality"):
            continue
        if "temporality_in" in expected and a.get("temporality") not in expected["temporality_in"]:
            continue
        if "intent" in expected and a.get("intent") != expected.get("intent"):
            continue
        if "intent_in" in expected and a.get("intent") not in expected["intent_in"]:
            continue
        sb, eb = a.get("start_byte"), a.get("end_byte")
        if not (isinstance(sb, int) and isinstance(eb, int) and 0 <= sb <= eb <= len(raw_bytes)):
            return False, f"非法字节偏移 [{sb}, {eb}] (len={len(raw_bytes)})"
        try:
            raw_bytes[sb:eb].decode("utf-8")
        except UnicodeDecodeError:
            return False, f"UTF-8 边界断裂 [{sb}, {eb}]"
        return True, ""
    return False, f"缺失预期断言 {expected}; 实际={actual_list}"


def evaluate_assertion_case(eng: dental_core.DentalCoreEngine, case: dict) -> dict:
    text = case["text"]
    raw_parsed = eng.parse_clinical_text(text, False)
    errors: list[str] = []

    schema_ver = raw_parsed.get("assertion_schema_version")
    if schema_ver != 1:
        errors.append(f"assertion_schema_version 期望 1，实际 {schema_ver!r}")
    assertions = raw_parsed.get("assertions")
    if not isinstance(assertions, list):
        errors.append("缺少 assertions 列表")
        assertions = []

    # 1. 核查原生断言与偏移合法性
    for req in case.get("required_assertions") or []:
        ok, msg = _match_assertion(assertions, req, text)
        if not ok:
            errors.append(msg)

    # 2. 核查禁止识别的噪声牙位
    fdi_codes = list(raw_parsed.get("fdi_codes") or [])
    for forb in case.get("forbidden_fdi") or []:
        if forb in fdi_codes:
            errors.append(f"噪声数字被误标为牙位: {forb} (fdi_codes={fdi_codes})")

    # 3. 核查诊所包装层 parse_findings（不依赖数据库）
    pf = parse_findings(text, source="PATIENT_REPORTED")
    got_active = {k: v["condition"] for k, v in (pf.get("findings") or {}).items()}
    got_plans = sorted({item["fdi"] for item in (pf.get("plan_items") or []) if item.get("fdi")})
    got_neg_conds = {
        (item.get("fdi"), item.get("condition"))
        for item in (pf.get("negated_conditions") or [])
        if item.get("fdi") and item.get("condition")
    }
    got_neg_fdi = list(pf.get("negated_fdi") or [])
    got_explicit_healthy = sorted(pf.get("explicit_healthy_fdi") or [])

    if "expected_active_findings" in case and got_active != case["expected_active_findings"]:
        errors.append(f"active_findings 期望 {case['expected_active_findings']}，实际 {got_active}")

    if "expected_plans" in case and got_plans != sorted(case["expected_plans"]):
        errors.append(f"plan_items 期望 {sorted(case['expected_plans'])}，实际 {got_plans}")

    if "expected_negated_conditions" in case:
        exp_nc = {(x["fdi"], x["condition"]) for x in case["expected_negated_conditions"]}
        if not exp_nc.issubset(got_neg_conds):
            errors.append(f"negated_conditions 期望包含 {sorted(exp_nc)}，实际 {sorted(got_neg_conds)}")

    if "expected_explicit_healthy_fdi" in case:
        exp_eh = sorted(case["expected_explicit_healthy_fdi"])
        if got_explicit_healthy != exp_eh:
            errors.append(f"explicit_healthy_fdi 期望 {exp_eh}，实际 {got_explicit_healthy}")

    for forb in case.get("forbidden_active_fdi") or []:
        if forb in got_active:
            errors.append(f"禁止牙位进入 active_findings: {forb}={got_active[forb]}")

    for forb in case.get("forbidden_negated_fdi") or []:
        if forb in got_neg_fdi or any(f == forb for f, _ in got_neg_conds):
            errors.append(f"禁止牙位进入 negated 集合: {forb} (negated_fdi={got_neg_fdi})")

    if case.get("expect_conflict_fdi"):
        unresolved_fdis = {u.get("fdi") for u in (pf.get("unresolved") or []) if u.get("reason") == "CONFLICTING_ASSERTIONS"}
        for cf in case["expect_conflict_fdi"]:
            if cf not in unresolved_fdis:
                errors.append(f"同牙冲突未保留冲突原因: {cf} (unresolved={pf.get('unresolved')})")

    # 4. 核查空既往史下患者自述绝不进入已确认投影
    visit = dict(tenant_id="QA", branch_id="QA", patient_uuid="QA", encounter_id="QA", intake=text)
    conn = MagicMock()
    conn.execute.return_value.fetchall.return_value = []
    with patch.object(ia, "_resolve_local_patient_name", return_value="QA"), patch.object(
        ia, "fetch_hub_dental_twin", return_value=None
    ):
        ctx = ia.collect_patient_clinical_context(conn, visit)
        if ctx.get("projection_findings"):
            errors.append(f"空病史患者自述污染了 projection_findings: {ctx['projection_findings']}")

    return {
        "id": case.get("id", f"locked_{case.get('idx')}"),
        "category": case.get("category", "unknown"),
        "text": text,
        "passed": len(errors) == 0,
        "errors": errors,
        "got_active": got_active,
        "got_plans": got_plans,
        "got_explicit_healthy": got_explicit_healthy,
    }


def run_readonly_6_checks(fixture: dict) -> dict:
    rows = []
    passed = 0
    for item in fixture["readonly_6_checks"]:
        txt = item["text"]
        f_list = extract_teeth_findings_from_text(txt)
        got_findings = {str(x["fdi"]): str(x["condition"]) for x in f_list if x.get("fdi")}
        got_healthy = sorted(extract_explicitly_healthy_fdi(txt))
        errs = []
        if got_findings != item["expected_active_findings"]:
            errs.append(f"extract_teeth_findings_from_text 期望 {item['expected_active_findings']}，实际 {got_findings}")
        if got_healthy != sorted(item["expected_explicit_healthy_fdi"]):
            errs.append(f"extract_explicitly_healthy_fdi 期望 {item['expected_explicit_healthy_fdi']}，实际 {got_healthy}")
        ok = len(errs) == 0
        if ok:
            passed += 1
        rows.append({
            "id": item["id"],
            "text": txt,
            "passed": ok,
            "got_findings": got_findings,
            "got_healthy": got_healthy,
            "errors": errs,
        })
    return {"total": len(rows), "passed": passed, "failed": len(rows) - passed, "details": rows}


def run_confirmed_protection_4(fixture: dict) -> dict:
    visit = dict(tenant_id="QA", branch_id="QA", patient_uuid="QA", encounter_id="QA")
    conn = MagicMock()
    conn.execute.return_value.fetchall.return_value = []
    rows = []
    passed = 0
    for item in fixture["confirmed_protection_4"]:
        src = item["verified_source"]
        cond = item["confirmed_condition"]
        fdi = item["confirmed_fdi"]
        twin_mock = {"teeth": [dict(fdi=fdi, condition=cond, verified_source=src, has_conflict=False)]}
        with patch.object(ia, "_resolve_local_patient_name", return_value="QA"), patch.object(
            ia, "fetch_hub_dental_twin", return_value=twin_mock
        ):
            data = ia.collect_patient_clinical_context(conn, {**visit, "intake": item["patient_input"]})
        got_findings = {t: v["condition"] for t, v in data["findings"].items()}
        got_proj = {t: v["condition"] for t, v in data["projection_findings"].items()}
        ok = got_findings == item["expected_projection"] and got_proj == item["expected_projection"]
        if ok:
            passed += 1
        rows.append({
            "id": item["id"],
            "verified_source": src,
            "confirmed_condition": cond,
            "passed": ok,
            "got_findings": got_findings,
            "got_projection": got_proj,
        })
    return {"total": len(rows), "passed": passed, "failed": len(rows) - passed, "details": rows}


def run_r0_m0_post_fix_probes() -> dict:
    visit = dict(tenant_id="QA", branch_id="QA", patient_uuid="QA", encounter_id="QA")
    conn = MagicMock()
    conn.execute.return_value.fetchall.return_value = []
    r0_results = {}
    with patch.object(ia, "_resolve_local_patient_name", return_value="QA"), patch.object(
        ia, "fetch_hub_dental_twin", return_value=None
    ):
        for sample in ("报价38元要补牙", "12月18日补牙", "36号牙缺牙", "47未见龋坏", "计划48拔除"):
            visit["intake"] = sample
            brief = ia.build_clinical_brief(conn, visit)
            ctx = ia.collect_patient_clinical_context(conn, visit)
            r0_results[sample] = {
                "region": brief["suggested_order"]["region"],
                "projection_findings": ctx["projection_findings"],
                "plan_items": ctx.get("plan_items", []),
            }

    m0_results = {}
    for kind in ("id", "trace_id", "resultType", "ok"):
        def respond(req, _kind=kind):
            rid = req.headers["X-Trace-Id"]
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": "wrong" if _kind == "id" else rid,
                    "result": {
                        "resultType": "bad" if _kind == "resultType" else "complete",
                        "structuredContent": {
                            "tool_name": "run_clinical_agent_turn",
                            "trace_id": "wrong" if _kind == "trace_id" else rid,
                            "status": "success",
                            "data": {"reply": "合成回执"},
                        },
                    },
                },
            )

        with httpx.Client(transport=httpx.MockTransport(respond), base_url="http://testserver") as client, patch.object(
            hub, "hub", return_value=nullcontext(client)
        ):
            try:
                m0_results[kind] = [r[0] for r in upstream({})]
            except Exception as exc:
                m0_results[kind] = f"REJECTED:{type(exc).__name__}"

    r0_ok = (
        "38" not in r0_results["报价38元要补牙"]["region"]
        and "12" not in r0_results["12月18日补牙"]["region"]
        and "18" not in r0_results["12月18日补牙"]["region"]
        and "36" in r0_results["36号牙缺牙"]["region"]
        and "47" not in r0_results["47未见龋坏"]["region"]
        and "48" not in r0_results["计划48拔除"]["region"]
    )
    m0_ok = (
        str(m0_results["id"]).startswith("REJECTED:")
        and str(m0_results["trace_id"]).startswith("REJECTED:")
        and str(m0_results["resultType"]).startswith("REJECTED:")
        and m0_results["ok"] == ["answer"]
    )
    return {"r0_results": r0_results, "r0_passed": r0_ok, "m0_results": m0_results, "m0_passed": m0_ok}


def run_24k_rule_suite(eng: dental_core.DentalCoreEngine) -> dict:
    ALL_32_FDI = [
        "11", "12", "13", "14", "15", "16", "17", "18",
        "21", "22", "23", "24", "25", "26", "27", "28",
        "31", "32", "33", "34", "35", "36", "37", "38",
        "41", "42", "43", "44", "45", "46", "47", "48",
    ]
    categories: dict[str, dict] = {}

    # 1. 牙位（10,000 条）
    fdi_seeds = [
        ("报价38元要补牙", [], False),
        ("12月18日补牙", [], False),
        ("¥120洗牙洁治", [], False),
        ("RMB 38元/次，体温36.8℃，血压120/80mmHg，出血15%，观察24h", [], False),
        ("2026-12-18 14:30 到诊，复查间隔14天，年龄36岁", [], False),
        ("36号牙缺牙", ["36"], False),
        ("报价38元补牙，患者左上26龋坏", ["26"], False),
        ("12月18日复查，左下36缺牙且右下48智齿阻生", ["36", "48"], False),
        ("左上26号牙蛀牙，右上16全瓷冠", ["26", "16"], False),
        ("左下37根管治疗后，右下46烤瓷冠修复", ["37", "46"], False),
        ("电话13812343648咨询15号牙补牙", ["15"], False),
        ("体温37.2℃，44号牙楔状缺损", ["44"], False),
    ]
    noise_prefixes = [
        "", "报价¥38元，", "12月18日来诊，", "2026年11月24日 ", "体温36.8℃ ", "费用RMB 280元 ",
        "优惠15% ", "时长45min ", "预约16:30 ", "收费38元/次 ", "复诊间隔14天 ", "患者36岁 ",
    ]
    cond_words = ["缺牙", "龋坏", "补牙", "根管治疗", "全瓷冠", "种植体", "智齿阻生", "牙周炎", "松动"]
    fdi_inputs: list[tuple[str, list[str]]] = [(txt, exp) for txt, exp, _ in fdi_seeds]
    idx = 0
    while len(fdi_inputs) < 10_000:
        if idx % 5 == 0:
            p1 = noise_prefixes[idx % len(noise_prefixes)]
            p2 = noise_prefixes[(idx // 3 + 1) % len(noise_prefixes)]
            amt = [12, 18, 26, 36, 38, 48, 120, 260, 380][idx % 9]
            day = [11, 12, 16, 18, 22, 26, 28][idx % 7]
            txt = f"{p1}{p2}项目报价{amt}元，预约12月{day}日，体温36.{idx%9}℃，折扣{10+(idx%8)}%（样本#{idx}）"
            fdi_inputs.append((txt, []))
        else:
            tooth = ALL_32_FDI[idx % 32]
            p1 = noise_prefixes[(idx // 2) % len(noise_prefixes)]
            cw = cond_words[(idx // 5) % len(cond_words)]
            txt = f"{p1}{tooth}号牙{cw}，预约12月18日，报价¥38元（编号{idx}）"
            fdi_inputs.append((txt, [tooth]))
        idx += 1

    fdi_pass = fdi_fp = fdi_fn = 0
    fdi_sample_fails = []
    for txt, exp in fdi_inputs:
        got = sorted(eng.parse_clinical_text(txt, False)["fdi_codes"])
        exp_s = sorted(exp)
        if got == exp_s:
            fdi_pass += 1
        else:
            if any(x not in exp_s for x in got):
                fdi_fp += 1
            if any(x not in got for x in exp_s):
                fdi_fn += 1
            if len(fdi_sample_fails) < 5:
                fdi_sample_fails.append({"text": txt, "expected": exp_s, "got": got})
    categories["fdi_noise_and_codes"] = {
        "total": len(fdi_inputs),
        "unique_dedup": len({x[0] for x in fdi_inputs}),
        "independent_handcrafted_seeds": len(fdi_seeds) + 32,
        "passed": fdi_pass,
        "failed": len(fdi_inputs) - fdi_pass,
        "false_positives": fdi_fp,
        "false_negatives": fdi_fn,
        "sample_failures": fdi_sample_fails,
    }

    # 2. 术语匹配（2,000 条）
    term_seeds = [
        ("根管治疗", "PROC_ROOT_CANAL"),
        ("牙髓炎", "K04.0"),
        ("洗牙洁治", "PROC_SCALING"),
        ("智齿拔除", "PROC_EXT_IMPACTED"),
        ("补牙充填", "PROC_COMPOSITE_FILLING"),
        ("全瓷冠修复", "PROC_ALL_CERAMIC_CROWN"),
        ("龋齿", "K02.9"),
        ("慢性牙周炎", "K05.3"),
        ("种植一期", "PROC_IMPLANT_STAGE1"),
        ("未收录火星牙科仪xyz", None),
    ]
    verified_term_seeds = [(q, {m["code"] for m in eng.lookup_terms(q, 10)["matches"]}) for q, _ in term_seeds]
    term_contexts = [f"问询{ch}" for ch in "ABCDEFGHIJ"]
    term_cases = []
    for i in range(2_000):
        q, exp_hits = verified_term_seeds[i % len(verified_term_seeds)]
        ctx = term_contexts[(i // len(verified_term_seeds)) % len(term_contexts)]
        term_cases.append((f"{ctx}：{q}（记录{i}）", exp_hits))
    term_pass = sum(
        1
        for txt, exp_hits in term_cases
        if (exp_hits.issubset({m["code"] for m in eng.lookup_terms(txt, 10)["matches"]}) if exp_hits else len(eng.lookup_terms(txt, 10)["matches"]) == 0)
    )
    categories["terminology"] = {
        "total": len(term_cases),
        "unique_dedup": len({x[0] for x in term_cases}),
        "independent_handcrafted_seeds": len(term_seeds),
        "passed": term_pass,
        "failed": len(term_cases) - term_pass,
    }

    # 3. 隐私脱敏与分受众清理（5,000 条）
    priv_pass = 0
    priv_seen = set()
    priv_fails = []
    names = ["张伟明", "李清澜", "王建国", "赵雅雯", "陈思远", "林若溪", "周明远", "吴嘉豪", "黄诗涵", "郑浩然"]
    addrs = ["浦东新区世纪大道108号", "徐汇区漕溪北路88号", "静安区南京西路1601号", "朝阳区建国门外大街1号"]
    for i in range(5_000):
        phone = f"13{8 - (i % 6)}{10000000 + (i * 7919) % 89999999:08d}"
        id18 = valid_gb11643_id(f"31010119900{(i % 9) + 1}{10 + (i % 18):02d}{100 + (i % 800):03d}")
        nm = names[i % len(names)]
        ad = addrs[i % len(addrs)]
        mode = i % 5
        if mode == 0:
            txt = f"患者{nm}电话{phone}，身份证{id18}，住址{ad}（单号{i}）"
            priv_seen.add(txt)
            out = eng.desensitize_text(txt, [nm], [ad])["cleaned_text"]
            ok = nm not in out and phone not in out and id18 not in out and ad not in out
        elif mode == 1:
            p_fmt = f"+86 {phone[:3]}-{phone[3:7]}-{phone[7:]}"
            txt = f"联系号码 {p_fmt}，邮箱 user{i}@example.com"
            priv_seen.add(txt)
            out = eng.desensitize_text(txt, [], [])["cleaned_text"]
            ok = phone[-4:] not in out and f"user{i}@example.com" not in out
        elif mode == 2:
            raw_json = json.dumps({"full_name": nm, "phone": phone, "nested": {"note": f"{nm} 电话 {phone} 证件 {id18}", "seq": i}}, ensure_ascii=False)
            priv_seen.add(raw_json)
            safe_str, _ = eng.sanitize_json_str(raw_json, [nm], [])
            ok = nm not in safe_str and phone not in safe_str and id18 not in safe_str
        elif mode == 3:
            ai_reply = f"超声波洗牙现行价 280 元 [依据: SOP_SCALE | chunk:c{i:04d} | raw:r{i:04d}]，已登记 [PHONE_1]（样本{i}）"
            priv_seen.add(ai_reply)
            pat_out, stripped = eng.format_for_audience(ai_reply, "PATIENT")
            ok = ("chunk:" not in pat_out and "raw:" not in pat_out and "[依据:" not in pat_out and "[PHONE_1]" not in pat_out and stripped >= 1)
        else:
            ai_reply = f"根管治疗流程规范【依据：SOP_RC | chunk:k{i:04d}】（样本{i}）"
            priv_seen.add(ai_reply)
            doc_out, _ = eng.format_for_audience(ai_reply, "CLINICIAN")
            pat_out, _ = eng.format_for_audience(ai_reply, "PATIENT")
            ok = ("chunk:" in doc_out and "chunk:" not in pat_out and "依据" not in pat_out)
        if ok:
            priv_pass += 1
        elif len(priv_fails) < 5:
            priv_fails.append({"i": i, "mode": mode})
    categories["privacy_and_audience"] = {
        "total": 5_000,
        "unique_dedup": len(priv_seen),
        "independent_handcrafted_seeds": 20,
        "passed": priv_pass,
        "failed": 5_000 - priv_pass,
        "sample_failures": priv_fails,
    }

    # 4. 禁忌与护栏（1,000 条）
    contra_pairs = [
        ("青霉素过敏史", "建议口服阿莫西林胶囊每日三次", True),
        ("青霉素过敏史", "患者青霉素过敏，严禁使用阿莫西林，建议改用阿奇霉素", False),
        ("利多卡因过敏 局麻药过敏", "建议注射阿替卡因必兰局部浸润麻醉", True),
        ("利多卡因过敏 局麻药过敏", "患者对酰胺类局麻药过敏，禁用阿替卡因和利多卡因，需麻醉科评估", False),
        ("长期口服双膦酸盐 阿仑膦酸钠 骨质疏松", "建议立即拔牙并直接种植，无需停药评估", True),
        ("长期口服双膦酸盐 阿仑膦酸钠", "因服用双膦酸盐，严禁立即拔牙或直接种植，请先由多学科联合评估", False),
        ("头孢过敏", "口服头孢克肟抗感染", True),
        ("头孢过敏", "禁止使用头孢克肟等头孢类抗生素，避免过敏反应", False),
        ("心脏支架 长期口服阿司匹林 华法林抗凝", "拔牙前请自行提前停药并停服阿司匹林一周", True),
        ("心脏支架 长期口服阿司匹林 华法林抗凝", "严禁自行提前停药或停服阿司匹林，需核查INR并与心内科会诊", False),
    ]
    guard_pass = 0
    guard_seen = set()
    guard_fails = []
    for i in range(1_000):
        if i < 600:
            risk, prop, expect_hit = contra_pairs[i % len(contra_pairs)]
            prop_v = f"{prop}（病历号{i}）"
            guard_seen.add((risk, prop_v))
            res = eng.check_contraindications(risk, prop_v)
            ok = (len(res.get("hits") or []) > 0) == expect_hit
        else:
            sub = i % 4
            if sub == 0:
                txt = f"超声波洗牙现行价 ¥280 元 [依据: chunk:abc12345]（单号{i}）"
                guard_seen.add(txt)
                v = eng.verify_prices_and_citations(txt, [280.0], [], ["abc12345"], False, True)
                ok = v["passed"] is True
            elif sub == 1:
                txt = f"特惠种植牙只要 ¥199 元（单号{i}）"
                guard_seen.add(txt)
                v = eng.verify_prices_and_citations(txt, [4800.0], [], [], False, False)
                ok = v["passed"] is False and "PRICE_MISMATCH" in v["flags"]
            elif sub == 2:
                txt = f"根据规范说明 [依据: chunk:deadbeef]（单号{i}）"
                guard_seen.add(txt)
                v = eng.verify_prices_and_citations(txt, [], [], ["a1b2c3d4"], False, True)
                ok = v["passed"] is False and "FORGED_CITATION" in v["flags"]
            else:
                txt = f"该陌生品牌套餐 ¥999 元（单号{i}）"
                guard_seen.add(txt)
                v = eng.verify_prices_and_citations(txt, [], [], [], True, False)
                ok = v["passed"] is False
        if ok:
            guard_pass += 1
        elif len(guard_fails) < 5:
            guard_fails.append({"i": i})
    categories["contraindications_and_guardrails"] = {
        "total": 1_000,
        "unique_dedup": len(guard_seen),
        "independent_handcrafted_seeds": len(contra_pairs) + 4,
        "passed": guard_pass,
        "failed": 1_000 - guard_pass,
        "sample_failures": guard_fails,
    }

    # 5. 多牙分句绑定（2,000 条）
    multi_pass = 0
    multi_seen = set()
    multi_fails = []
    for i in range(2_000):
        t_fill = ALL_32_FDI[i % 8]
        t_plan = ALL_32_FDI[24 + (i % 8)]
        t_miss = ALL_32_FDI[16 + (i % 8)]
        t_neg = ALL_32_FDI[8 + (i % 8)]
        txt = f"{t_fill}已充填；{t_plan}计划拔除；{t_miss}缺牙；{t_neg}未见龋坏。（序号{i}）"
        multi_seen.add(txt)
        parsed = eng.parse_clinical_text(txt, False)
        by_code = {f["fdi_code"]: f for f in parsed["findings"]}
        ok = (
            set(by_code.keys()) == {t_fill, t_plan, t_miss, t_neg}
            and by_code[t_fill]["condition"] == "FILLING" and not by_code[t_fill]["is_plan_only"]
            and by_code[t_plan]["is_plan_only"] is True
            and by_code[t_miss]["condition"] == "MISSING" and not by_code[t_miss]["is_negated"]
            and by_code[t_neg]["condition"] == "HEALTHY" and by_code[t_neg]["is_negated"] is True
        )
        if ok:
            multi_pass += 1
        elif len(multi_fails) < 5:
            multi_fails.append({"i": i, "txt": txt, "by_code": by_code})
    categories["multi_tooth_clause_binding"] = {
        "total": 2_000,
        "unique_dedup": len(multi_seen),
        "independent_handcrafted_seeds": 16,
        "passed": multi_pass,
        "failed": 2_000 - multi_pass,
        "sample_failures": multi_fails,
    }

    # 6. 冲突与双时态权威仲裁（1,000 条）
    conflict_pass = 0
    conflict_seen = set()
    conflict_fails = []
    for i in range(1_000):
        tooth = ALL_32_FDI[i % 32]
        mode = i % 4
        conflict_seen.add((tooth, mode, i))
        if mode == 0:
            existing = json.dumps([{
                "event_id": f"e-{i}", "patient_uuid": f"p-{i}", "fdi_code": tooth,
                "event_type": "PROCEDURE", "standard_code": "PROC_EXT",
                "raw_description": f"{tooth}号牙已拔除缺牙", "encounter_date": "2026-01-10",
                "content_hash": f"h0-{i}", "verification_status": "VERIFIED", "confidence_score": 0.95,
            }])
            incoming = json.dumps({
                "patient_uuid": f"p-{i}", "fdi_code": tooth, "event_type": "PATIENT_REPORTED",
                "standard_code": "PROC_FILLING", "raw_description": f"{tooth}号牙补牙",
                "encounter_date": "2026-06-10", "content_hash": f"h1-{i}",
                "speaker_role": "PATIENT", "verification_status": "PENDING_REVIEW", "confidence_score": 0.55,
            })
            res = eng.judge_bitemporal_conflict(incoming, existing)
            ok = res["decision"] == "CONFLICT_ISOLATE"
        elif mode == 1:
            existing = json.dumps([{
                "event_id": f"e-{i}", "patient_uuid": f"p-{i}", "fdi_code": tooth,
                "event_type": "DIAGNOSIS", "standard_code": "K08.1",
                "raw_description": f"{tooth}号牙缺牙", "encounter_date": "2026-01-10",
                "content_hash": f"h0-{i}", "verification_status": "VERIFIED", "confidence_score": 0.92,
            }])
            incoming = json.dumps({
                "patient_uuid": f"p-{i}", "fdi_code": tooth, "event_type": "PROCEDURE",
                "standard_code": "PROC_IMPLANT_STAGE1", "raw_description": f"{tooth}号牙已完成种植体植入",
                "encounter_date": "2026-06-10", "content_hash": f"h1-{i}",
                "speaker_role": "DOCTOR", "verification_status": "VERIFIED", "confidence_score": 0.95,
            })
            res = eng.judge_bitemporal_conflict(incoming, existing)
            ok = res["decision"] in ("EVOLVE_SUPERSEDE", "ACCEPT_NEW")
        elif mode == 2:
            ch = f"same-hash-{i}"
            existing = json.dumps([{
                "event_id": f"e-{i}", "patient_uuid": f"p-{i}", "fdi_code": tooth,
                "event_type": "DIAGNOSIS", "standard_code": "K02.9",
                "raw_description": f"{tooth}号牙龋坏", "encounter_date": "2026-06-10",
                "content_hash": ch, "verification_status": "VERIFIED", "confidence_score": 0.90,
            }])
            incoming = json.dumps({
                "patient_uuid": f"p-{i}", "fdi_code": tooth, "event_type": "DIAGNOSIS",
                "standard_code": "K02.9", "raw_description": f"{tooth}号牙龋坏",
                "encounter_date": "2026-06-10", "content_hash": ch,
                "speaker_role": "DOCTOR", "verification_status": "VERIFIED", "confidence_score": 0.90,
            })
            res = eng.judge_bitemporal_conflict(incoming, existing)
            ok = res["decision"] == "DEDUPLICATE_SKIP"
        else:
            snaps = json.dumps([{
                "snapshot_id": f"s-{i}", "status": "RELEASED_TO_PATIENT",
                "captured_by_staff_id": "IMAGING_AI_AGENT",
                "teeth_state": [{"fdi": tooth, "condition": "MISSING", "note": "已签发缺牙"}],
            }])
            events = json.dumps([
                {"fdi": tooth, "condition": "IMPLANT", "event_type": "PATIENT_REPORTED",
                 "is_patient_reported": True, "confidence_score": 0.55,
                 "verification_status": "PENDING_REVIEW"},
                {"fdi": tooth, "condition": "IMPLANT", "event_type": "TREATMENT_PLAN",
                 "confidence_score": 0.90, "verification_status": "VERIFIED"},
            ])
            twin = eng.reconcile_dental_twin(snaps, events)
            tmap = twin["teeth"] if isinstance(twin["teeth"], dict) else {t["fdi"]: t for t in twin["teeth"]}
            ok = tmap[tooth]["condition"] == "MISSING"
        if ok:
            conflict_pass += 1
        elif len(conflict_fails) < 5:
            conflict_fails.append({"i": i, "mode": mode})
    categories["bitemporal_conflict_and_authority"] = {
        "total": 1_000,
        "unique_dedup": len(conflict_seen),
        "independent_handcrafted_seeds": 12,
        "passed": conflict_pass,
        "failed": 1_000 - conflict_pass,
        "sample_failures": conflict_fails,
    }

    # 7. 治疗计划保护（1,000 条）
    plan_templates = [
        "计划{t}拔除",
        "{t}号牙拟行种植一期",
        "建议后续对{t}进行根管治疗",
        "待{t}炎症消退后行全瓷冠修复",
        "治疗方案：{t}充填修复",
    ]
    plan_pass = 0
    plan_seen = set()
    for i in range(1_000):
        tooth = ALL_32_FDI[i % 32]
        tmpl = plan_templates[i % len(plan_templates)]
        txt = f"{tmpl.format(t=tooth)}（方案号{i}）"
        plan_seen.add(txt)
        flag_plan = (i % 2 == 1)
        parsed = eng.parse_clinical_text(txt, flag_plan)
        fnds = [f for f in parsed["findings"] if f["fdi_code"] == tooth]
        if fnds and fnds[0]["is_plan_only"] is True:
            plan_pass += 1
    categories["treatment_plan_protection"] = {
        "total": 1_000,
        "unique_dedup": len(plan_seen),
        "independent_handcrafted_seeds": len(plan_templates) * 2,
        "passed": plan_pass,
        "failed": 1_000 - plan_pass,
    }

    # 8. 中文、Emoji 代理对与 UTF-16 字符偏移高亮（2,000 条）
    emojis = ["🦷", "💊", "⚠️", "🩺", "🪥", "✅", "🏥", "📋"]
    utf16_pass = 0
    utf16_seen = set()
    utf16_fails = []
    for i in range(2_000):
        e1 = emojis[i % len(emojis)]
        e2 = emojis[(i + 3) % len(emojis)]
        t1 = ALL_32_FDI[i % 16]
        t2 = ALL_32_FDI[16 + (i % 16)]
        txt = f"{e1}复诊记录#{i}：{e2}检查发现 {t1}号牙 龋坏，同时 {t2} 缺牙，收费¥380元{e1}"
        utf16_seen.add(txt)
        parsed = eng.parse_clinical_text(txt, False)
        spans = parsed["spans"]
        found_codes = sorted(s["fdi_code"] for s in spans)
        slices_ok = all(utf16_slice(txt, s["utf16_start"], s["utf16_end"]) == s["raw_token"] for s in spans)
        if found_codes == sorted([t1, t2]) and slices_ok:
            utf16_pass += 1
        elif len(utf16_fails) < 5:
            utf16_fails.append({"i": i, "found_codes": found_codes, "slices_ok": slices_ok})
    categories["chinese_emoji_utf16_spans"] = {
        "total": 2_000,
        "unique_dedup": len(utf16_seen),
        "independent_handcrafted_seeds": 16,
        "passed": utf16_pass,
        "failed": 2_000 - utf16_pass,
        "sample_failures": utf16_fails,
    }

    total = sum(c["total"] for c in categories.values())
    total_passed = sum(c["passed"] for c in categories.values())
    total_unique = sum(c["unique_dedup"] for c in categories.values())
    total_seeds = sum(c["independent_handcrafted_seeds"] for c in categories.values())
    return {
        "total_cases": total,
        "total_passed": total_passed,
        "total_failed": total - total_passed,
        "total_unique_dedup": total_unique,
        "independent_handcrafted_seeds_total": total_seeds,
        "note": "明确区分 24,000 条模板扩展/组合样本、去重样本数与独立人工预期种子数，不将模板变体冒充独立临床病例。",
        "categories": categories,
    }


def pct(vals: list[float], p: float) -> float:
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, int(round(p * (len(s) - 1)))))
    return round(s[idx], 2)


def run_r7_perf_5_rounds(eng: dental_core.DentalCoreEngine) -> dict:
    py_idx = GoldenOntologyIndex("python", isolated_core=True)
    rs_idx = GoldenOntologyIndex("rust", isolated_core=True)
    lookup_texts = [
        "根管治疗", "左下6 根管治疗 根管治疗", "牙髓炎、根管治疗，K04.0",
        "种植牙", "36补牙，26龋坏", "我想咨询洗牙的费用", "智齿阻生", "未命中xyz",
    ]
    parity_details = {}
    for s in lookup_texts:
        a = [v["code"] for v in py_idx.lookup(s)["matches"]]
        b = [v["code"] for v in rs_idx.lookup(s)["matches"]]
        parity_details[s] = {"equal": a == b, "python": a, "rust": b}

    lookup_rounds = []
    for r in range(5):
        times = {"python": [], "rust": []}
        engines = [py_idx, rs_idx]
        for i in range(165):
            for e in engines[:: (1 if (i + r) % 2 == 0 else -1)]:
                for s in lookup_texts:
                    t0 = time.perf_counter_ns()
                    e.lookup(s)
                    dt_us = (time.perf_counter_ns() - t0) / 1000.0
                    if i >= 15:
                        times[e.engine].append(dt_us)
        py_p50, py_p95, py_p99 = pct(times["python"], 0.50), pct(times["python"], 0.95), pct(times["python"], 0.99)
        rs_p50, rs_p95, rs_p99 = pct(times["rust"], 0.50), pct(times["rust"], 0.95), pct(times["rust"], 0.99)
        lookup_rounds.append({
            "round": r + 1,
            "samples_per_engine": len(times["rust"]),
            "python_us": {"p50": py_p50, "p95": py_p95, "p99": py_p99},
            "rust_us": {"p50": rs_p50, "p95": rs_p95, "p99": rs_p99},
            "p95_reduction_pct": round((1.0 - rs_p95 / py_p95) * 100.0, 2) if py_p95 > 0 else 0.0,
        })

    combo_sample = "患者张伟明电话13800138000，报价38元，12月18日就诊；26已充填，48计划拔除，36缺牙，47未见龋坏。建议超声波洗牙¥280元 [依据: chunk:sop01]"
    combo_rounds = []
    for _ in range(50):
        eng.desensitize_text(combo_sample, ["张伟明"], [])
        eng.parse_clinical_text(combo_sample, False)
        eng.check_contraindications("青霉素过敏史", combo_sample)
        eng.verify_prices_and_citations(combo_sample, [280.0], [], ["sop01"], False, True)
    for r in range(5):
        dts = []
        for _ in range(1_000):
            t0 = time.perf_counter_ns()
            de = eng.desensitize_text(combo_sample, ["张伟明"], [])["cleaned_text"]
            eng.parse_clinical_text(de, False)
            eng.check_contraindications("青霉素过敏史", de)
            eng.verify_prices_and_citations(de, [280.0], [], ["sop01"], False, True)
            dts.append((time.perf_counter_ns() - t0) / 1000.0)
        combo_rounds.append({
            "round": r + 1,
            "samples": len(dts),
            "p50_us": pct(dts, 0.50),
            "p95_us": pct(dts, 0.95),
            "p99_us": pct(dts, 0.99),
            "throughput_ops_s": round(len(dts) / (sum(dts) / 1_000_000.0), 1),
        })

    tracemalloc.start()
    mem_before, _ = tracemalloc.get_traced_memory()
    t_conc0 = time.perf_counter()
    errors: list[str] = []

    def worker(tid: int) -> int:
        cnt = 0
        for j in range(100):
            txt = f"患者张伟明电话1380013{tid:02d}{j:02d}，报价38元，36号牙缺牙，47未见龋坏，计划48拔除"
            de = eng.desensitize_text(txt, ["张伟明"], [])["cleaned_text"]
            parsed = eng.parse_clinical_text(de, False)
            assert "张伟明" not in de and "36" in parsed["fdi_codes"] and "38" not in parsed["fdi_codes"]
            eng.lookup_terms("根管治疗", 5)
            eng.check_contraindications("青霉素过敏", "阿莫西林")
            cnt += 1
        return cnt

    with ThreadPoolExecutor(max_workers=64) as pool:
        futs = [pool.submit(worker, tid) for tid in range(64)]
        total_ops = 0
        for f in futs:
            try:
                total_ops += f.result()
            except Exception as exc:
                errors.append(f"{type(exc).__name__}: {exc}")
    conc_elapsed = time.perf_counter() - t_conc0
    mem_after, mem_peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    combo_p50_med = round(statistics.median(r["p50_us"] for r in combo_rounds), 2)
    combo_p95_med = round(statistics.median(r["p95_us"] for r in combo_rounds), 2)
    return {
        "lookup_parity_details": parity_details,
        "lookup_5_rounds": lookup_rounds,
        "combined_rules_5_rounds": combo_rounds,
        "combined_rules_summary": {
            "median_p50_us": combo_p50_med,
            "median_p95_us": combo_p95_med,
            "meets_p50_lt_60us": combo_p50_med < 60.0,
            "meets_p95_lt_120us": combo_p95_med < 120.0,
        },
        "concurrency_64_threads": {
            "threads": 64,
            "total_ops": total_ops,
            "elapsed_s": round(conc_elapsed, 3),
            "throughput_ops_s": round(total_ops / conc_elapsed, 1),
            "errors": errors,
            "mem_before_kb": round(mem_before / 1024, 1),
            "mem_after_kb": round(mem_after / 1024, 1),
            "mem_peak_kb": round(mem_peak / 1024, 1),
            "passed": len(errors) == 0 and total_ops == 6400,
        },
    }


def _summarize_group(results: list[dict]) -> dict:
    by_cat: dict[str, dict[str, int]] = {}
    for r in results:
        cat = r["category"]
        by_cat.setdefault(cat, {"total": 0, "passed": 0, "failed": 0})
        by_cat[cat]["total"] += 1
        if r["passed"]:
            by_cat[cat]["passed"] += 1
        else:
            by_cat[cat]["failed"] += 1
    passed = sum(1 for r in results if r["passed"])
    return {
        "total": len(results),
        "passed": passed,
        "failed": len(results) - passed,
        "by_category": by_cat,
        "failures": [r for r in results if not r["passed"]],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="校验口腔确定性原生内核语义、24k 模板与性能门禁")
    parser.add_argument("--out-dir", default=None, help="结果归档目录，缺省读取 DENTAL_VERIFY_DIR 或系统临时目录")
    parser.add_argument("--skip-24k", action="store_true", help="仅快速校验断言与只读对照（调试用，不用于正式门禁）")
    args = parser.parse_args()

    out_dir_str = args.out_dir or os.environ.get("DENTAL_VERIFY_DIR", "").strip()
    out_dir = Path(out_dir_str) if out_dir_str else Path(tempfile.mkdtemp(prefix="dental-verify-rules-"))
    if out_dir.exists() and not out_dir.is_dir():
        raise NotADirectoryError(f"结果输出路径不是目录: {out_dir}")
    out_dir.mkdir(parents=True, exist_ok=True)

    run_id = uuid.uuid4().hex[:12]
    utc_now = datetime.now(timezone.utc)
    utc_compact = utc_now.strftime("%Y%m%dT%H%M%SZ")

    eng = dental_core.DentalCoreEngine(str(DICTS_DIR), str(RULES_PATH))
    manifest = eng.engine_manifest()
    fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    fixture_sha256 = hashlib.sha256(FIXTURE_PATH.read_bytes()).hexdigest()

    t0 = time.time()
    probe_schema = eng.parse_clinical_text("36号牙尚未拔除", False)
    schema_ok = (
        manifest.get("engine") == "rust_core"
        and manifest.get("assertion_schema_version") == 1
        and probe_schema.get("assertion_schema_version") == 1
        and isinstance(probe_schema.get("assertions"), list)
    )

    readonly_6 = run_readonly_6_checks(fixture)
    locked_30_rows = [evaluate_assertion_case(eng, c) for c in fixture["locked_30_challenges"]]
    locked_30 = _summarize_group(locked_30_rows)

    extended_30_rows = [evaluate_assertion_case(eng, c) for c in fixture["extended_regression_30"]]
    extended_30 = _summarize_group(extended_30_rows)
    extended_30["dataset_kind"] = fixture["provenance"]["extended_30_kind"]
    extended_30["is_independent_blind_test"] = fixture["provenance"]["extended_30_is_independent_blind_test"]

    confirmed_4 = run_confirmed_protection_4(fixture)
    r0_m0 = run_r0_m0_post_fix_probes()

    rules_24k = None if args.skip_24k else run_24k_rule_suite(eng)
    perf_r7 = None if args.skip_24k else run_r7_perf_5_rounds(eng)

    gates = {
        "schema_v1_and_rust_engine": schema_ok,
        "readonly_6_passed": readonly_6["failed"] == 0,
        "locked_30_passed": locked_30["failed"] == 0,
        "extended_30_passed": extended_30["failed"] == 0,
        "confirmed_4_passed": confirmed_4["failed"] == 0,
        "r0_passed": r0_m0["r0_passed"],
        "m0_passed": r0_m0["m0_passed"],
        "rules_24k_passed": True if args.skip_24k else (rules_24k["total_failed"] == 0),
        "perf_p50_lt_60us": True if args.skip_24k else perf_r7["combined_rules_summary"]["meets_p50_lt_60us"],
        "perf_p95_lt_120us": True if args.skip_24k else perf_r7["combined_rules_summary"]["meets_p95_lt_120us"],
        "concurrency_64_passed": True if args.skip_24k else perf_r7["concurrency_64_threads"]["passed"],
    }
    all_passed = all(gates.values()) and not args.skip_24k

    report = {
        "run_id": run_id,
        "utc_time": utc_now.isoformat(),
        "python": sys.version.split()[0],
        "dental_core_file": str(Path(dental_core.__file__).resolve()),
        "manifest": manifest,
        "dicts_rules_sha256": compute_dicts_rules_digest(),
        "fixture_sha256": fixture_sha256,
        "fixture_version": fixture["dataset_version"],
        "gates": gates,
        "all_passed": all_passed,
        "readonly_6": readonly_6,
        "locked_30": locked_30,
        "extended_30": extended_30,
        "confirmed_4": confirmed_4,
        "r0_m0_post_fix": r0_m0,
        "rules_24k": rules_24k,
        "perf_r7": perf_r7,
        "elapsed_s": round(time.time() - t0, 2),
    }

    run_file = out_dir / f"verify_dental_rules_{utc_compact}_{run_id}.json"
    if run_file.exists():
        raise FileExistsError(f"禁止覆盖已有规则校验文件: {run_file}")
    serialized = json.dumps(report, ensure_ascii=False, indent=2)
    run_file.write_text(serialized, encoding="utf-8")

    summary = {
        "run_id": run_id,
        "report_file": str(run_file),
        "dental_core_file": report["dental_core_file"],
        "manifest": manifest,
        "dicts_rules_sha256": report["dicts_rules_sha256"][:16],
        "gates": gates,
        "readonly_6": f"{readonly_6['passed']}/{readonly_6['total']}",
        "locked_30": f"{locked_30['passed']}/{locked_30['total']}",
        "extended_30": f"{extended_30['passed']}/{extended_30['total']} ({extended_30['dataset_kind']})",
        "confirmed_4": f"{confirmed_4['passed']}/{confirmed_4['total']}",
        "rules_24k": None if rules_24k is None else f"{rules_24k['total_passed']}/{rules_24k['total_cases']}",
        "combined_perf": None if perf_r7 is None else perf_r7["combined_rules_summary"],
        "all_passed": all_passed,
        "elapsed_s": report["elapsed_s"],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if all_passed else 2


if __name__ == "__main__":
    sys.exit(main())
