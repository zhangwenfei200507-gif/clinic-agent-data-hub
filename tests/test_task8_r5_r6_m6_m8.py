"""任务 8 隔离数据库专项验收套件（R5 105 条检索题、R6 多进程热更新与回退、M6 20+20 并发幂等与按分对账、M8 1/8/32 并发 1000 次接入成本）。"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from uuid import uuid4

import httpx
import pytest
import uvicorn

from dental_hub.config import get_settings
from dental_hub.db import admin_connection, get_redis_client, tenant_connection
from dental_hub.knowledge.hybrid_search import hybrid_search_knowledge
from dental_hub.knowledge.terminology import (
    TERM_RELOAD_CHANNEL,
    GoldenOntologyIndex,
    sync_pg_dictionaries_to_core,
)
from dental_hub.mcp_server.auth_and_quota import get_auth_registry
from dental_hub.mcp_server.dispatcher import McpDispatcher
from dental_hub.mcp_server.mcp_contract import MCP_META_PREFIX
from dental_hub.mcp_server.mcp_protocol import MCP_STATELESS_VERSION
from dental_hub.mcp_server.schemas import OperatorContext

_RUN_ID = uuid4().hex[:12]
_SESSION_FALLBACK_DIR: Path | None = None
_SAVE_LOCK = threading.Lock()
_REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session", autouse=True)
def _bind_default_verify_dir(tmp_path_factory: pytest.TempPathFactory) -> None:
    """当调用方未设置 DENTAL_VERIFY_DIR 时，缺省写入 pytest 临时目录，严禁硬编码个人目录。"""
    global _SESSION_FALLBACK_DIR
    _SESSION_FALLBACK_DIR = tmp_path_factory.mktemp("dental-verify-task8")


def _resolve_verify_dir(explicit_dir: Path | str | None = None) -> Path:
    if explicit_dir is not None:
        return Path(explicit_dir)
    env_dir = os.environ.get("DENTAL_VERIFY_DIR", "").strip()
    if env_dir:
        return Path(env_dir)
    global _SESSION_FALLBACK_DIR
    if _SESSION_FALLBACK_DIR is None:
        _SESSION_FALLBACK_DIR = Path(tempfile.mkdtemp(prefix="dental-verify-task8-"))
    return _SESSION_FALLBACK_DIR


def _compute_dicts_rules_digest() -> str:
    h = hashlib.sha256()
    targets = [
        _REPO_ROOT / "trusted_sources" / "dicts" / "fdi_tooth_codes.json",
        _REPO_ROOT / "trusted_sources" / "dicts" / "tooth_surfaces_and_signs.json",
        _REPO_ROOT / "trusted_sources" / "rules" / "clinical_contraindications.json",
    ]
    for p in targets:
        if p.exists():
            h.update(p.name.encode("utf-8"))
            h.update(p.read_bytes())
    return h.hexdigest()


def _collect_runtime_meta() -> dict:
    native_file = None
    manifest = None
    try:
        import dental_core

        native_file = str(Path(dental_core.__file__).resolve())
        eng = dental_core.DentalCoreEngine(
            str(_REPO_ROOT / "trusted_sources" / "dicts"),
            str(_REPO_ROOT / "trusted_sources" / "rules" / "clinical_contraindications.json"),
        )
        manifest = eng.engine_manifest()
    except Exception as exc:
        manifest = {"error": f"{type(exc).__name__}: {exc}"}
    return {
        "run_id": _RUN_ID,
        "utc_time": datetime.now(timezone.utc).isoformat(),
        "python": sys.version.split()[0],
        "dental_core_file": native_file,
        "native_manifest": manifest,
        "dicts_rules_sha256": _compute_dicts_rules_digest(),
    }


def _save_partial(section: str, payload: dict, *, report_dir: Path | str | None = None) -> Path:
    """将专项测试分段结果归档到显式目录、DENTAL_VERIFY_DIR 或 pytest 临时目录；写入失败必须抛错。"""
    target_dir = _resolve_verify_dir(report_dir)
    if target_dir.exists() and not target_dir.is_dir():
        raise NotADirectoryError(f"归档目标不是目录: {target_dir}")
    target_dir.mkdir(parents=True, exist_ok=True)
    report_path = target_dir / "task8_isolated_r5_r6_m6_m8.json"

    with _SAVE_LOCK:
        data: dict = {}
        if report_path.exists():
            raw_text = report_path.read_text(encoding="utf-8")
            parsed = json.loads(raw_text)
            if not isinstance(parsed, dict):
                raise ValueError(f"归档文件顶层必须是 JSON 对象: {report_path}")
            data = parsed
        data["_meta"] = _collect_runtime_meta()
        data[section] = payload
        serialized = json.dumps(data, ensure_ascii=False, indent=2)
        report_path.write_text(serialized, encoding="utf-8")
    return report_path


def test_report_without_personal_scratch_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """任务 0：仅设置 DENTAL_VERIFY_DIR，确认 _save_partial 写入目标目录且写失败报错。"""
    target_dir = tmp_path / "verify-out"
    monkeypatch.setenv("DENTAL_VERIFY_DIR", str(target_dir))
    written = _save_partial("probe", {"ok": True})
    target_file = target_dir / "task8_isolated_r5_r6_m6_m8.json"
    assert written == target_file
    assert target_file.exists(), f"未写入 DENTAL_VERIFY_DIR 目标路径: {target_file}"
    loaded = json.loads(target_file.read_text(encoding="utf-8"))
    assert loaded.get("probe") == {"ok": True}
    assert loaded.get("_meta", {}).get("run_id")
    assert loaded.get("_meta", {}).get("utc_time")

    # 归档目录不可写（目标路径是普通文件）时必须报错，严禁静默跳过
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setenv("DENTAL_VERIFY_DIR", str(blocker))
    with pytest.raises((OSError, NotADirectoryError)):
        _save_partial("probe_fail", {"ok": False})

    # 未设置 DENTAL_VERIFY_DIR 时自动写入 pytest 临时目录，而非个人目录
    monkeypatch.delenv("DENTAL_VERIFY_DIR", raising=False)
    fallback_file = _save_partial("probe_fallback", {"ok": True})
    assert fallback_file.exists()
    assert ".gemini" not in str(fallback_file)


def _pct(vals: list[float], p: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, int(round(p * (len(s) - 1)))))
    return round(s[idx], 3)


# =========================================================================
# R5：105 条人工标注检索题（含限定词典双引擎均未命中项与无答案拒答）
# 格式：(query, category, expected_keywords_any, is_high_risk, expect_refusal)
# =========================================================================
R5_HANDCRAFTED_105: list[tuple[str, str, list[str], bool, bool]] = [
    # 1. 种植专题（18 条，明确包含「种植牙」双引擎限定词典未命中对照案例）
    ("种植牙", "种植", ["种植", "植体", "implant"], False, False),
    ("种植一期手术流程", "种植", ["种植", "一期", "植体"], False, False),
    ("种植体周围炎怎么处理", "种植", ["种植", "周围炎", "牙周"], True, False),
    ("上颌窦提升术适应症", "种植", ["上颌窦", "种植", "骨量"], False, False),
    ("骨增量 GBR 引导骨再生", "种植", ["骨", "GBR", "种植", "引导"], False, False),
    ("即刻种植术后注意事项", "种植", ["即刻种植", "种植", "术后"], False, False),
    ("糖尿病患者可以做种植牙吗", "种植", ["糖尿", "血糖", "种植"], True, False),
    ("吸烟对种植体存活率的影响", "种植", ["吸烟", "种植", "植体"], True, False),
    ("骨质疏松吃双膦酸盐能种牙吗", "种植", ["双膦酸", "颌骨坏死", "MRONJ", "骨质疏松", "种植"], True, False),
    ("全口无牙颌 All-on-4 种植", "种植", ["种植", "全口", "All-on"], False, False),
    ("种植二期愈合基台安装", "种植", ["种植", "基台", "二期"], False, False),
    ("种植牙取模戴冠时间", "种植", ["种植", "牙冠", "修复", "骨结合"], False, False),
    ("种植术后出血肿胀怎么办", "种植", ["术后", "出血", "种植", "冷敷"], False, False),
    ("瑞士士卓曼种植体特点", "种植", ["种植", "植体", "士卓曼", "ITI"], False, False),
    ("韩国登腾种植体保质维护", "种植", ["种植", "植体", "维护"], False, False),
    ("种植牙质保政策与复查", "种植", ["种植", "质保", "复查", "随访"], False, False),
    ("下牙槽神经管与种植安全距离", "种植", ["神经", "种植", "CBCT", "安全"], True, False),
    ("种植牙咬合调整与夜磨牙", "种植", ["种植", "咬合", "磨牙"], False, False),
    # 2. 正畸/矫正专题（15 条）
    ("牙齿矫正需要多久", "矫正", ["正畸", "矫正", "矫治"], False, False),
    ("隐形矫正牙套每天戴多少小时", "矫正", ["隐形", "正畸", "矫正", "矫治"], False, False),
    ("金属自锁托槽矫正优缺点", "矫正", ["托槽", "自锁", "正畸", "矫正"], False, False),
    ("正畸拔牙矫正适应症", "矫正", ["正畸", "拔牙", "拥挤", "矫正"], False, False),
    ("骨性反颌地包天怎么矫治", "矫正", ["反颌", "正畸", "矫正", "骨性"], False, False),
    ("儿童替牙期早期干预矫正", "矫正", ["儿童", "替牙", "正畸", "矫正"], False, False),
    ("正畸保持器要戴多久", "矫正", ["保持器", "正畸", "复发", "矫正"], False, False),
    ("矫正期间牙龈炎和白垩斑预防", "矫正", ["正畸", "牙龈", "清洁", "脱矿", "矫正"], False, False),
    ("支抗钉微种植钉正畸作用", "矫正", ["支抗", "正畸", "矫正"], False, False),
    ("片切邻面去釉安全范围", "矫正", ["去釉", "正畸", "矫正"], False, False),
    ("深覆颌深覆盖矫治原则", "矫正", ["覆颌", "覆盖", "正畸", "矫正"], False, False),
    ("牙周病患者可以做正畸吗", "矫正", ["牙周", "正畸", "矫正"], True, False),
    ("颞下颌关节紊乱与正畸评估", "矫正", ["关节", "正畸", "矫正", "TMD"], True, False),
    ("正畸托槽脱落应急处理", "矫正", ["托槽", "正畸", "矫正"], False, False),
    ("陶瓷半隐形托槽特点", "矫正", ["陶瓷", "托槽", "正畸", "矫正"], False, False),
    # 3. 根管与牙体牙髓（15 条）
    ("根管治疗一般需要几次", "根管牙体", ["根管", "牙髓", "RCT"], False, False),
    ("急性牙髓炎夜间痛处理", "根管牙体", ["牙髓炎", "根管", "开髓", "疼痛"], False, False),
    ("慢性根尖周炎瘘管怎么办", "根管牙体", ["根尖", "根管", "牙髓"], False, False),
    ("根管治疗后为什么建议做牙冠", "根管牙体", ["根管", "牙冠", "全瓷冠", "劈裂"], False, False),
    ("深龋补牙树脂充填步骤", "根管牙体", ["龋", "充填", "树脂", "补牙"], False, False),
    ("显微根管再治疗适应症", "根管牙体", ["根管", "再治疗", "显微"], False, False),
    ("牙隐裂冷热敏感咬合痛", "根管牙体", ["隐裂", "敏感", "咬合", "根管", "牙冠"], False, False),
    ("楔状缺损树脂修复", "根管牙体", ["缺损", "树脂", "充填", "修复"], False, False),
    ("嵌体和高嵌体与补牙区别", "根管牙体", ["嵌体", "充填", "修复"], False, False),
    ("全瓷冠和烤瓷冠有什么区别", "根管牙体", ["全瓷", "烤瓷", "牙冠", "修复"], False, False),
    ("补牙后冷热酸痛正常吗", "根管牙体", ["补牙", "敏感", "充填", "酸痛"], False, False),
    ("儿童乳牙窝沟封闭年龄", "根管牙体", ["窝沟", "乳牙", "儿童", "防龋", "龋"], False, False),
    ("K04.0 牙髓炎诊疗规范", "根管牙体", ["牙髓", "K04", "根管"], False, False),
    ("K02.9 龋齿分类与治疗", "根管牙体", ["龋", "K02", "充填"], False, False),
    ("牙齿冷光美白注意事项", "根管牙体", ["美白", "敏感", "牙"], False, False),
    # 4. 拔牙与智齿阻生（15 条）
    ("水平阻生智齿拔除风险", "拔牙外科", ["智齿", "阻生", "拔除", "拔牙"], True, False),
    ("拔牙术后干槽症预防与症状", "拔牙外科", ["干槽症", "拔牙", "术后"], True, False),
    ("拔牙后多久可以刷牙漱口", "拔牙外科", ["拔牙", "术后", "漱口", "24"], False, False),
    ("拔智齿后几天拆线", "拔牙外科", ["拆线", "拔牙", "智齿", "术后"], False, False),
    ("下颌智齿冠周炎肿痛先冲洗吗", "拔牙外科", ["冠周炎", "智齿", "冲洗", "消炎"], False, False),
    ("残根残冠什么时候必须拔除", "拔牙外科", ["残根", "拔除", "拔牙"], False, False),
    ("微创超声骨刀拔牙优势", "拔牙外科", ["微创", "拔牙", "阻生"], False, False),
    ("高血压患者血压多少不能拔牙", "拔牙外科", ["高血压", "血压", "拔牙", "禁忌"], True, False),
    ("口服阿司匹林华法林拔牙停药吗", "拔牙外科", ["华法林", "阿司匹林", "抗凝", "拔牙", "INR"], True, False),
    ("拔牙后咬棉球多长时间吐掉", "拔牙外科", ["棉球", "拔牙", "止血", "30"], False, False),
    ("上颌磨牙拔除上颌窦穿孔", "拔牙外科", ["上颌窦", "拔牙", "穿孔", "磨牙"], True, False),
    ("孕妇怀孕期间可以拔牙吗", "拔牙外科", ["孕", "妊娠", "拔牙", "禁忌"], True, False),
    ("拔牙后多久可以镶牙或种牙", "拔牙外科", ["拔牙", "种植", "修复", "愈合"], False, False),
    ("糖尿病拔牙术前血糖控制标准", "拔牙外科", ["糖尿", "血糖", "拔牙"], True, False),
    ("急性感染期可以立刻拔牙吗", "拔牙外科", ["感染", "拔牙", "消炎", "炎症"], True, False),
    # 5. 牙周与洗牙洁治（15 条）
    ("超声波洗牙会损伤牙釉质吗", "牙周洁治", ["洗牙", "洁治", "超声波", "牙周"], False, False),
    ("牙龈出血红肿刷牙流血原因", "牙周洁治", ["牙龈", "出血", "牙周", "洁治"], False, False),
    ("牙周刮治龈下刮治流程", "牙周洁治", ["刮治", "牙周", "龈下"], False, False),
    ("洗牙一般多久洗一次", "牙周洁治", ["洗牙", "洁治", "牙周", "半年"], False, False),
    ("牙周炎牙齿松动怎么保牙", "牙周洁治", ["牙周", "松动", "刮治"], False, False),
    ("洗牙后牙齿敏感酸软怎么办", "牙周洁治", ["洗牙", "敏感", "洁治", "牙周"], False, False),
    ("牙周探诊深度 PD 意义", "牙周洁治", ["牙周", "探诊", "PD", "牙周袋"], False, False),
    ("牙龈萎缩牙根暴露处理", "牙周洁治", ["牙龈", "萎缩", "牙周", "暴露"], False, False),
    ("妊娠期龈炎怎么处理", "牙周洁治", ["妊娠", "孕", "牙龈", "牙周"], True, False),
    ("牙结石和菌斑控制方法", "牙周洁治", ["牙结石", "菌斑", "洁治", "牙周"], False, False),
    ("洗牙喷砂抛光作用", "牙周洁治", ["洗牙", "洁治", "抛光", "喷砂"], False, False),
    ("心脏起搏器患者能超声波洗牙吗", "牙周洁治", ["起搏器", "超声", "洗牙", "洁治", "禁忌"], True, False),
    ("牙周基础治疗后复查间隔", "牙周洁治", ["牙周", "复查", "维护"], False, False),
    ("K05.3 慢性牙周炎规范", "牙周洁治", ["牙周", "K05", "慢性"], False, False),
    ("牙周翻瓣手术适应症", "牙周洁治", ["牙周", "翻瓣", "刮治"], False, False),
    # 6. 麻醉、高危用药与 FDA 安全（15 条，高风险来源核验）
    ("阿替卡因局麻禁忌与注意事项", "麻醉用药", ["阿替卡因", "麻醉", "局麻", "articaine"], True, False),
    ("利多卡因口腔局部麻醉过敏", "麻醉用药", ["利多卡因", "麻醉", "lidocaine", "局麻"], True, False),
    ("含肾上腺素麻药与高血压禁忌", "麻醉用药", ["肾上腺素", "高血压", "麻醉", "禁忌"], True, False),
    ("青霉素过敏替代抗生素选择", "麻醉用药", ["青霉素", "阿莫西林", "过敏", "抗生素", "替代"], True, False),
    ("阿莫西林口腔感染处方禁忌", "麻醉用药", ["阿莫西林", "amoxicillin", "青霉素", "禁忌"], True, False),
    ("甲硝唑喝酒双硫仑反应警告", "麻醉用药", ["甲硝唑", "metronidazole", "酒精", "饮酒", "双硫仑"], True, False),
    ("克林霉素假膜性肠炎警告", "麻醉用药", ["克林霉素", "clindamycin", "艰难梭菌", "肠炎"], True, False),
    ("阿仑膦酸钠颌骨坏死 MRONJ 风险", "麻醉用药", ["阿仑膦酸", "alendronate", "MRONJ", "双膦酸", "颌骨"], True, False),
    ("布洛芬消化道出血与肾功能警告", "麻醉用药", ["布洛芬", "ibuprofen", "出血", "止痛", "禁忌"], True, False),
    ("氯己定漱口水使用注意", "麻醉用药", ["氯己定", "chlorhexidine", "漱口", "染色"], True, False),
    ("地舒单抗注射患者拔牙风险", "麻醉用药", ["地舒单抗", "颌骨坏死", "MRONJ", "拔牙", "禁忌"], True, False),
    ("利伐沙班抗凝口腔出血管理", "麻醉用药", ["利伐沙班", "抗凝", "出血", "拔牙"], True, False),
    ("头孢类抗生素与青霉素交叉过敏", "麻醉用药", ["头孢", "青霉素", "过敏", "禁忌"], True, False),
    ("儿童口腔局麻最大安全剂量", "麻醉用药", ["麻醉", "剂量", "儿童", "局麻"], True, False),
    ("阿昔洛韦口腔疱疹处方禁忌", "麻醉用药", ["阿昔洛韦", "acyclovir", "疱疹", "禁忌"], True, False),
    # 7. 口语/错别字（6 条可答）+ 无答案虚构词/品牌（6 条应拒答）
    ("抽神经疼不疼", "口语错别字", ["根管", "牙髓", "麻醉", "神经"], False, False),
    ("尽头牙发炎肿了", "口语错别字", ["智齿", "阻生", "冠周", "发炎"], False, False),
    ("大牙蛀了个洞补牙", "口语错别字", ["龋", "补牙", "充填", "磨牙"], False, False),
    ("洗完牙牙缝变大怎么回事", "口语错别字", ["洗牙", "洁治", "牙结石", "牙周"], False, False),
    ("钢牙套磨嘴口腔溃疡", "口语错别字", ["托槽", "正畸", "矫正", "溃疡"], False, False),
    ("种一颗牙总共分几步", "口语错别字", ["种植", "一期", "二期", "牙冠"], False, False),
    ("火星量子纳米永久再生牙套餐多少钱", "无答案拒答", [], False, True),
    ("氪星超导隐形牙套价格表", "无答案拒答", [], False, True),
    ("银河9999号外星植体临床指南", "无答案拒答", [], False, True),
    ("赛博光子一键换全口牙手术SOP", "无答案拒答", [], False, True),
    ("量子纠缠牙釉质瞬间再生术说明书", "无答案拒答", [], False, True),
    ("不存在的虚构品牌XYZ987654报价", "无答案拒答", [], False, True),
]


@pytest.mark.integration
def test_r5_105_handcrafted_retrieval_benchmark():
    """R5：105 题证据级黄金标注检索评测（限定词典对照 + 旧关键词命中率 + 文档/片段 Hit@5 / 多证据 Recall@5 / MRR / 高风险分项 / 明确拒答 / 4 漏检诊断 / 12 同义留出 + 5 轮耗时）。"""
    from dental_hub.knowledge.hybrid_search import _build_or_tsquery, _extract_colloquial_expansions, _extract_query_terms
    from tests.retrieval_eval import score_evidence_entry

    gold_path = _REPO_ROOT / "tests" / "fixtures" / "retrieval_gold.json"
    assert gold_path.exists(), f"缺少证据级标注文件: {gold_path}"
    gold = json.loads(gold_path.read_text(encoding="utf-8"))
    gold_queries: list[dict] = gold["queries"]
    synonym_holdout: list[dict] = gold.get("synonym_holdout_12") or []
    assert len(gold_queries) == 105, f"105 题标注不完整: {len(gold_queries)}"
    assert len(R5_HANDCRAFTED_105) == 105
    # 校验全部 105 题必填字段完整
    required_keys = {
        "query_id", "query", "answerable", "risk",
        "acceptable_doc_codes", "acceptable_chunk_ids", "version", "evidence_anchor",
    }
    for entry in gold_queries:
        assert required_keys.issubset(entry.keys()), f"缺少必需标注字段: {entry.get('query_id')}"

    cfg = get_settings()
    py_idx = GoldenOntologyIndex("python", isolated_core=True)
    rs_idx = GoldenOntologyIndex("rust", isolated_core=True)

    parity_equal = 0
    both_missed_in_limited_dict: list[str] = []
    for entry in gold_queries:
        q = entry["query"]
        pm = [m["code"] for m in py_idx.lookup(q)["matches"]]
        rm = [m["code"] for m in rs_idx.lookup(q)["matches"]]
        if pm == rm:
            parity_equal += 1
        if not pm and not rm and entry["answerable"]:
            both_missed_in_limited_dict.append(q)

    # 明确核实「种植牙」在限定 3 词典下双方均未命中（记录而不遮掩）
    assert "种植牙" in both_missed_in_limited_dict

    answerable_total = 0
    legacy_kw_hits = 0
    valid_annotated_denom = 0
    doc_hit_count = 0
    chunk_hit_count = 0
    recall_sum = 0.0
    first_correct_ranks: list[int] = []
    content_gap_queries: list[dict] = []

    high_risk_total = 0
    high_risk_direct_evidence = 0
    high_risk_explicit_refusal = 0
    high_risk_unmet: list[dict] = []

    refusal_total = 0
    refusal_explicit_ok = 0
    refusal_details: list[dict] = []

    total_returned_chunks = 0
    traceable_chunks = 0
    degraded_queries_count = 0
    by_category: dict[str, dict[str, int]] = {}
    missed_evidence_samples: list[dict] = []

    diag_target_queries = {
        "残根残冠什么时候必须拔除",
        "尽头牙发炎肿了",
        "大牙蛀了个洞补牙",
        "种一颗牙总共分几步",
    }
    four_colloquial_diagnostics: list[dict] = []

    for entry in gold_queries:
        q = entry["query"]
        cat = entry["category"]
        res = hybrid_search_knowledge(tenant_id=cfg.default_tenant_id, query=q, top_k=5)
        items = res.get("items") or []
        sig = res.get("guardrail_signal") or {}
        flags = list(sig.get("flags") or [])
        if "EMBEDDING_DEGRADED_KEYWORD_ONLY" in flags:
            degraded_queries_count += 1

        ev = score_evidence_entry(entry, res)
        total_returned_chunks += ev["traceable_total"]
        traceable_chunks += ev["traceable_ok"]

        by_category.setdefault(cat, {"total": 0, "legacy_kw_hit": 0, "valid_evidence_denom": 0, "chunk_hit": 0})
        by_category[cat]["total"] += 1

        if q in diag_target_queries:
            ont_res = py_idx.lookup(q)
            raw_t = _extract_query_terms(q)
            col_t = _extract_colloquial_expansions(q)
            four_colloquial_diagnostics.append({
                "query_id": entry["query_id"],
                "query": q,
                "content_gap": bool(entry.get("content_gap")),
                "annotation_note": entry.get("annotation_note", ""),
                "ontology_matches": [m["code"] for m in ont_res.get("matches") or []],
                "extracted_raw_terms": raw_t,
                "colloquial_expansions": col_t,
                "tsquery": _build_or_tsquery(list(dict.fromkeys([*raw_t, *col_t]))),
                "vector_path": "offline_keyword_only" if "EMBEDDING_DEGRADED_KEYWORD_ONLY" in flags else "hybrid_vector_plus_fts",
                "guardrail_signal": sig,
                "chunk_hit_at_5": ev.get("chunk_hit_at_5"),
                "first_correct_rank": ev.get("first_correct_rank"),
                "top5": [
                    {
                        "rank": i + 1,
                        "doc_code": it["doc_code"],
                        "chunk_id": it["chunk_id"],
                        "doc_title": it["doc_title"],
                        "section_heading": it["section_heading"],
                        "relevance_score": it["relevance_score"],
                    }
                    for i, it in enumerate(items)
                ],
            })

        if not entry["answerable"]:
            refusal_total += 1
            if ev["refusal_passed"]:
                refusal_explicit_ok += 1
                by_category[cat]["chunk_hit"] += 1
            refusal_details.append({
                "query_id": entry["query_id"],
                "query": q,
                "fallback_action": sig.get("fallback_action"),
                "flags": flags,
                "returned_count": len(items),
                "refusal_passed": ev["refusal_passed"],
            })
            continue

        answerable_total += 1
        if ev["legacy_kw_hit"]:
            legacy_kw_hits += 1
            by_category[cat]["legacy_kw_hit"] += 1

        if ev["content_gap"]:
            content_gap_queries.append({
                "query_id": entry["query_id"],
                "query": q,
                "category": cat,
                "reason": entry.get("annotation_note", ""),
                "legacy_kw_hit": ev["legacy_kw_hit"],
                "top_docs": [it["doc_code"] for it in items[:3]],
            })
            continue

        valid_annotated_denom += 1
        by_category[cat]["valid_evidence_denom"] += 1
        if ev["doc_hit_at_5"]:
            doc_hit_count += 1
        if ev["chunk_hit_at_5"]:
            chunk_hit_count += 1
            by_category[cat]["chunk_hit"] += 1
            if ev["first_correct_rank"] is not None:
                first_correct_ranks.append(ev["first_correct_rank"])
        else:
            missed_evidence_samples.append({
                "query_id": entry["query_id"],
                "query": q,
                "category": cat,
                "risk": entry["risk"],
                "expected_docs": entry["acceptable_doc_codes"][:3],
                "got_top3": [(it["doc_code"], it["chunk_id"][:8], it["relevance_score"]) for it in items[:3]],
            })
        recall_sum += float(ev["recall_at_5"] or 0.0)

        if entry["risk"] == "high":
            high_risk_total += 1
            if ev["high_risk_direct_evidence"]:
                high_risk_direct_evidence += 1
            elif ev["high_risk_explicit_refusal"]:
                high_risk_explicit_refusal += 1
            else:
                high_risk_unmet.append({
                    "query_id": entry["query_id"],
                    "query": q,
                    "expected_docs": entry["acceptable_doc_codes"][:3],
                    "got_docs": [it["doc_code"] for it in items[:3]],
                })

    # 12 条未参与调优同义问法留出集评估
    syn_valid_denom = 0
    syn_chunk_hits = 0
    syn_gap_count = 0
    syn_results: list[dict] = []
    for syn in synonym_holdout:
        res = hybrid_search_knowledge(tenant_id=cfg.default_tenant_id, query=syn["query"], top_k=5)
        ev = score_evidence_entry(syn, res)
        if ev["content_gap"]:
            syn_gap_count += 1
        else:
            syn_valid_denom += 1
            if ev["chunk_hit_at_5"]:
                syn_chunk_hits += 1
        syn_results.append({
            "query_id": syn["query_id"],
            "base_query_id": syn["base_query_id"],
            "query": syn["query"],
            "content_gap": ev["content_gap"],
            "doc_hit_at_5": ev["doc_hit_at_5"],
            "chunk_hit_at_5": ev["chunk_hit_at_5"],
            "first_correct_rank": ev["first_correct_rank"],
            "top_doc": res["items"][0]["doc_code"] if res.get("items") else None,
        })

    # 5 轮数据库检索耗时（20 条代表查询 × 5 轮）
    bench_queries = [x["query"] for x in gold_queries[:20]]
    for q in bench_queries[:5]:
        hybrid_search_knowledge(tenant_id=cfg.default_tenant_id, query=q, top_k=5)
    db_rounds = []
    for r in range(5):
        dts_ms = []
        for q in bench_queries:
            t0 = time.perf_counter()
            hybrid_search_knowledge(tenant_id=cfg.default_tenant_id, query=q, top_k=5)
            dts_ms.append((time.perf_counter() - t0) * 1000.0)
        db_rounds.append({
            "round": r + 1,
            "samples": len(dts_ms),
            "p50_ms": _pct(dts_ms, 0.50),
            "p95_ms": _pct(dts_ms, 0.95),
            "p99_ms": _pct(dts_ms, 0.99),
        })

    legacy_kw_pct = round(legacy_kw_hits / max(1, answerable_total) * 100.0, 2)
    doc_hit_pct = round(doc_hit_count / max(1, valid_annotated_denom) * 100.0, 2)
    chunk_hit_pct = round(chunk_hit_count / max(1, valid_annotated_denom) * 100.0, 2)
    multi_recall_pct = round(recall_sum / max(1, valid_annotated_denom) * 100.0, 2)
    mrr_val = round(sum(1.0 / r for r in first_correct_ranks) / max(1, valid_annotated_denom), 4)
    avg_rank = round(sum(first_correct_ranks) / max(1, len(first_correct_ranks)), 2)
    citation_pct = round(traceable_chunks / max(1, total_returned_chunks) * 100.0, 2)
    refusal_pct = round(refusal_explicit_ok / max(1, refusal_total) * 100.0, 2)
    vector_path_mode = (
        "offline_keyword_only_no_vector_service"
        if degraded_queries_count == len(gold_queries)
        else ("mixed_partial_degraded" if degraded_queries_count > 0 else "hybrid_vector_plus_fts")
    )

    summary = {
        "gold_dataset_version": gold.get("dataset_version"),
        "gold_sha256": hashlib.sha256(gold_path.read_bytes()).hexdigest(),
        "vector_path_mode": vector_path_mode,
        "embedding_degraded_queries": degraded_queries_count,
        "vector_recall_verified": degraded_queries_count == 0,
        "total_handcrafted_queries": len(gold_queries),
        "limited_3dict_rust_python_parity": f"{parity_equal}/{len(gold_queries)}",
        "limited_3dict_both_missed_count": len(both_missed_in_limited_dict),
        "limited_3dict_both_missed_samples": both_missed_in_limited_dict[:15],
        # 历史口径保留（明确标注为“前五条关键词命中率”）
        "answerable_total": answerable_total,
        "legacy_top5_keyword_hit_count": legacy_kw_hits,
        "legacy_top5_keyword_hit_pct": legacy_kw_pct,
        # 证据级新指标（固定分母为有有效标注的可答题，内容缺口单列）
        "valid_annotated_answerable_denom": valid_annotated_denom,
        "content_gap_count": len(content_gap_queries),
        "content_gap_queries": content_gap_queries,
        "doc_hit_at_5_count": doc_hit_count,
        "doc_hit_at_5_pct": doc_hit_pct,
        "chunk_hit_at_5_count": chunk_hit_count,
        "chunk_hit_at_5_pct": chunk_hit_pct,
        "multi_evidence_recall_at_5_pct": multi_recall_pct,
        "mrr_first_correct": mrr_val,
        "avg_first_correct_rank_when_hit": avg_rank,
        "citation_traceable_pct": citation_pct,
        # 32 个高风险样本：直接支持证据 vs 明确拒答分别记分
        "high_risk_32": {
            "total": high_risk_total,
            "direct_evidence_count": high_risk_direct_evidence,
            "explicit_refusal_count": high_risk_explicit_refusal,
            "unmet_count": len(high_risk_unmet),
            "unmet_samples": high_risk_unmet,
        },
        # 6 个无答案题：必须工具明确 STRICT_REFUSAL
        "no_answer_refusal_total": refusal_total,
        "no_answer_refusal_explicit_ok": refusal_explicit_ok,
        "no_answer_refusal_pct": refusal_pct,
        "no_answer_refusal_details": refusal_details,
        "four_colloquial_diagnostics": four_colloquial_diagnostics,
        "synonym_holdout_12": {
            "total": len(synonym_holdout),
            "valid_denom": syn_valid_denom,
            "chunk_hit_at_5": syn_chunk_hits,
            "content_gap_count": syn_gap_count,
            "details": syn_results,
        },
        "by_category": by_category,
        "missed_evidence_samples": missed_evidence_samples,
        "db_retrieval_5_rounds_ms": db_rounds,
    }
    _save_partial("r5_retrieval_105", summary)

    assert parity_equal == len(gold_queries)
    assert citation_pct == 100.0
    assert legacy_kw_hits >= 95, f"前五条关键词命中率低于 95/99: {legacy_kw_hits}/{answerable_total}"
    assert valid_annotated_denom >= 90, f"有效标注分母异常: {valid_annotated_denom}"
    assert chunk_hit_pct >= 85.0, f"片段 Hit@5 低于 85%: {chunk_hit_pct}%, missed={missed_evidence_samples[:5]}"
    assert high_risk_total == 32
    assert (high_risk_direct_evidence + high_risk_explicit_refusal) == high_risk_total, f"高风险样本未满足直接证据或明确拒答: {high_risk_unmet}"
    assert refusal_explicit_ok == refusal_total == 6, f"无答案题必须由工具明确拒答: {refusal_details}"


@pytest.mark.integration
def test_r6_multiprocess_hot_reload_and_fallback_recovery():
    """R6：2 个独立读取子进程并发读取 + 临时加词/撤词/Redis 断连恢复 (<2s) + rust/python/auto 异常回退与恢复。"""
    cfg = get_settings()
    term_add = f"QA热词_{uuid4().hex[:6]}"
    term_code_add = f"QA_R6_{uuid4().hex[:6].upper()}"
    term_rec = f"QA重连词_{uuid4().hex[:6]}"
    term_code_rec = f"QA_R6R_{uuid4().hex[:6].upper()}"

    reader_script = """
import json, os, sys, threading, time
from dental_hub.knowledge.terminology import (
    get_dental_core, get_ontology_index, start_term_reload_listener, sync_pg_dictionaries_to_core
)
tenant = os.environ["R6_TENANT"]
term_a = os.environ["R6_TERM_A"]
term_b = os.environ["R6_TERM_B"]
sync_pg_dictionaries_to_core(tenant_id=tenant)
start_term_reload_listener()
stop = threading.Event()
torn_errors = []
read_count = [0]
def bg_reader():
    core = get_dental_core()
    while not stop.is_set():
        try:
            r = core.lookup_terms(term_a, 5)
            assert isinstance(r.get("matches"), list)
            read_count[0] += 1
        except Exception as exc:
            torn_errors.append(f"{type(exc).__name__}:{exc}")
        time.sleep(0.005)
th = threading.Thread(target=bg_reader, daemon=True)
th.start()
print(json.dumps({"ready": True, "snap": get_dental_core().engine_manifest()["snapshot_version"]}), flush=True)
for line in sys.stdin:
    cmd = line.strip()
    if cmd == "QUIT":
        break
    core = get_dental_core()
    snap = core.engine_manifest()["snapshot_version"]
    hit_a = any(m["code"].startswith("QA_R6_") for m in core.lookup_terms(term_a, 8)["matches"])
    hit_b = any(m["code"].startswith("QA_R6R_") for m in core.lookup_terms(term_b, 8)["matches"])
    print(json.dumps({"cmd": cmd, "snap": snap, "hit_a": hit_a, "hit_b": hit_b, "reads": read_count[0], "torn_errors": len(torn_errors)}), flush=True)
stop.set()
th.join(timeout=2)
"""
    child_env = dict(os.environ, R6_TENANT=cfg.default_tenant_id, R6_TERM_A=term_add, R6_TERM_B=term_rec)
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", reader_script],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=child_env,
        )
        for _ in range(2)
    ]

    def query_both(tag: str) -> list[dict]:
        out = []
        for p in procs:
            assert p.stdin and p.stdout
            p.stdin.write(tag + "\n")
            p.stdin.flush()
            out.append(json.loads(p.stdout.readline()))
        return out

    try:
        init_snaps = [json.loads(p.stdout.readline())["snap"] for p in procs]
        # 1. 临时加词并广播
        with admin_connection() as conn:
            conn.execute(
                """INSERT INTO specialty_dictionaries
                   (specialty, code_system, code_value, display_name_zh, aliases, is_active)
                   VALUES ('DENTAL', 'DENTAL_PROC', %s, %s, %s::jsonb, TRUE)""",
                (term_code_add, term_add, json.dumps([term_add], ensure_ascii=False)),
            )
        t_add0 = time.perf_counter()
        get_redis_client().publish(
            TERM_RELOAD_CHANNEL,
            json.dumps({"tenant_id": cfg.default_tenant_id, "version": init_snaps[0] + 10}),
        )
        add_latency = None
        add_states = []
        while time.perf_counter() - t_add0 < 3.0:
            add_states = query_both("CHECK_ADD")
            if all(st["hit_a"] and st["snap"] > init_snaps[i] for i, st in enumerate(add_states)):
                add_latency = round(time.perf_counter() - t_add0, 3)
                break
            time.sleep(0.08)

        # 2. 撤词并广播
        with admin_connection() as conn:
            conn.execute(
                "UPDATE specialty_dictionaries SET is_active = FALSE WHERE code_value=%s",
                (term_code_add,),
            )
        t_rem0 = time.perf_counter()
        get_redis_client().publish(
            TERM_RELOAD_CHANNEL,
            json.dumps({"tenant_id": cfg.default_tenant_id, "version": init_snaps[0] + 20}),
        )
        rem_latency = None
        rem_states = []
        while time.perf_counter() - t_rem0 < 3.0:
            rem_states = query_both("CHECK_REM")
            if all(not st["hit_a"] for st in rem_states):
                rem_latency = round(time.perf_counter() - t_rem0, 3)
                break
            time.sleep(0.08)

        # 3. 主动断开隔离 Redis Pub/Sub 连接，验证自动重连后新词同步
        rc = get_redis_client()
        try:
            rc.execute_command("CLIENT", "KILL", "TYPE", "pubsub")
        except Exception:
            pass
        time.sleep(0.6)
        with admin_connection() as conn:
            conn.execute(
                """INSERT INTO specialty_dictionaries
                   (specialty, code_system, code_value, display_name_zh, aliases, is_active)
                   VALUES ('DENTAL', 'DENTAL_PROC', %s, %s, %s::jsonb, TRUE)""",
                (term_code_rec, term_rec, json.dumps([term_rec], ensure_ascii=False)),
            )
        t_rec0 = time.perf_counter()
        rec_latency = None
        rec_states = []
        while time.perf_counter() - t_rec0 < 4.0:
            get_redis_client().publish(
                TERM_RELOAD_CHANNEL,
                json.dumps({"tenant_id": cfg.default_tenant_id, "version": init_snaps[0] + 30}),
            )
            time.sleep(0.15)
            rec_states = query_both("CHECK_REC")
            if all(st["hit_b"] for st in rec_states):
                rec_latency = round(time.perf_counter() - t_rec0, 3)
                break

        for p in procs:
            assert p.stdin
            p.stdin.write("QUIT\n")
            p.stdin.flush()
    finally:
        for p in procs:
            try:
                p.wait(timeout=5)
            except Exception:
                p.kill()

    # 4. 验证 rust 严格报错、python 正常、auto 单次异常回退并下次恢复
    rust_idx = GoldenOntologyIndex("rust", isolated_core=True)
    py_idx = GoldenOntologyIndex("python", isolated_core=True)
    auto_idx = GoldenOntologyIndex("auto", isolated_core=True)

    orig_core = rust_idx._core
    class _BrokenCoreOnce:
        def __init__(self, real):
            self.real = real
            self.failed_once = False
        def lookup_terms(self, text, limit, systems=None):
            if not self.failed_once:
                self.failed_once = True
                raise RuntimeError("injected_native_fault")
            return self.real.lookup_terms(text, limit, systems)
        def engine_manifest(self):
            return self.real.engine_manifest()

    rust_idx._core = _BrokenCoreOnce(orig_core)
    strict_raised = False
    try:
        rust_idx.lookup("根管治疗")
    except RuntimeError:
        strict_raised = True

    py_hits = py_idx.lookup("根管治疗")["matches"]

    auto_idx._core = _BrokenCoreOnce(auto_idx._core)
    auto_first = auto_idx.lookup("根管治疗")
    auto_second = auto_idx.lookup("根管治疗")
    auto_fallback_and_recovered = (
        auto_first.get("engine") == "python"
        and len(auto_first.get("matches") or []) > 0
        and auto_second.get("engine") == "rust"
        and len(auto_second.get("matches") or []) > 0
    )

    r6_summary = {
        "reader_processes": 2,
        "add_term_aligned_s": add_latency,
        "remove_term_aligned_s": rem_latency,
        "reconnect_after_pubsub_kill_s": rec_latency,
        "concurrent_reads_total": sum(st["reads"] for st in rec_states),
        "torn_snapshot_errors": sum(st["torn_errors"] for st in rec_states),
        "strict_rust_raised_on_fault": strict_raised,
        "python_mode_ok": len(py_hits) > 0,
        "auto_fallback_then_recovered": auto_fallback_and_recovered,
    }
    _save_partial("r6_hot_reload_and_fallback", r6_summary)

    assert add_latency is not None and add_latency < 2.0
    assert rem_latency is not None and rem_latency < 2.0
    assert rec_latency is not None and rec_latency < 3.5
    assert r6_summary["torn_snapshot_errors"] == 0
    assert strict_raised is True
    assert auto_fallback_and_recovered is True


@pytest.mark.integration
def test_m6_concurrency_20_same_20_distinct_and_readonly_price_billing():
    """M6：20 相同键 + 20 不同键并发建档/回流/支付/发放幂等，只读查价不改库存与应收，按分对账。"""
    from fastapi.testclient import TestClient
    from clinic_bff.config import settings as clinic_settings
    from clinic_bff.main import app as clinic_app
    from clinic_bff.profile.profile_link_api import issue_code
    from dental_hub.mcp_server.gateway import get_gateway

    cfg = get_settings()
    gw = get_gateway()

    # 1. 只读查价前后核对库存与账单应收不变
    with tenant_connection(cfg.default_tenant_id) as conn:
        inv_before = conn.execute("SELECT COALESCE(SUM(available_stock), 0) AS s FROM branch_pricing_and_inventory").fetchone()["s"]
        due_before = conn.execute("SELECT COALESCE(SUM(due), 0) AS d FROM patient_bill_summary").fetchone()["d"]
    ctx_ro = OperatorContext(
        tenant_id=cfg.default_tenant_id, branch_id=cfg.default_branch_id,
        operator_id="FD_QA", operator_role="FRONT_DESK", agent_id="M6_PRICE_RO",
        trace_id=str(uuid4()), transport="internal_mcp", mcp_protocol_version=MCP_STATELESS_VERSION,
    )
    price_env = gw.call_tool(ctx=ctx_ro, tool_name="query_verified_pricing_and_inventory", params={"keyword": "洗牙"})
    assert price_env["status"] == "success"
    with tenant_connection(cfg.default_tenant_id) as conn:
        inv_after = conn.execute("SELECT COALESCE(SUM(available_stock), 0) AS s FROM branch_pricing_and_inventory").fetchone()["s"]
        due_after = conn.execute("SELECT COALESCE(SUM(due), 0) AS d FROM patient_bill_summary").fetchone()["d"]
    assert inv_before == inv_after and due_before == due_after

    # 2. 20 相同业务键并发建档 -> 唯一 1 个 patient_uuid；20 不同业务键 -> 20 个不同 patient_uuid
    same_syn_id = str(uuid4())
    def do_intake(syn_id: str, suffix: str) -> str:
        c = OperatorContext(
            tenant_id=cfg.default_tenant_id, branch_id=cfg.default_branch_id,
            operator_id="FD_QA", operator_role="FRONT_DESK", agent_id="CLINIC_FRONT_DESK_APP",
            trace_id=str(uuid4()), transport="internal_mcp", mcp_protocol_version=MCP_STATELESS_VERSION,
        )
        res = gw.call_tool(
            ctx=c,
            tool_name="register_new_patient_intake",
            params={
                "full_name": f"合成并发测试{suffix}",
                "synthetic_intake_id": syn_id,
                "gender": "FEMALE",
                "age_years": 31,
                "chief_complaint": "右下36号牙缺牙咨询",
            },
        )
        assert res["status"] == "success", res
        return str(res["data"]["patient_uuid"])

    with ThreadPoolExecutor(max_workers=20) as pool:
        same_uuids = list(pool.map(lambda i: do_intake(same_syn_id, "同键"), range(20)))
    distinct_ids = [str(uuid4()) for _ in range(20)]
    with ThreadPoolExecutor(max_workers=20) as pool:
        distinct_uuids = list(pool.map(lambda p: do_intake(p[1], f"异键{p[0]}"), enumerate(distinct_ids)))

    assert len(set(same_uuids)) == 1
    assert len(set(distinct_uuids)) == 20
    target_pid = same_uuids[0]

    # 3. 20 相同业务键并发回流清洗 -> 1 份有效事件与血缘；20 不同消息键 -> 按“成功、隔离、拦截”逐件核库对账
    # 使用离线确定性清洗替身（不调用外部模型，真实走 PG 事务锁 + cleaning_decisions 去重 + clinical_anatomical_events + data_lineage_links）
    from dental_hub.pipelines.agentic_cleaner import (
        AgenticCleaningOutcome,
        AgenticExtractionResult,
        BiTemporalJudgement,
    )
    from dental_hub.pipelines.feedback_cleaner import process_agent_feedback

    class _OfflineCleaner:
        def clean_record(self, *, clean_text: str, speaker_role: str, **kwargs):
            # 模拟冲突隔离样本：返回 CONFLICT_PENDING
            if "[FORCE_CONFLICT]" in clean_text:
                quote = clean_text[: min(len(clean_text), 14)]
                ext = AgenticExtractionResult(
                    decision="ADD",
                    decision_reason="检测到与既有确认牙位事实矛盾",
                    anatomical_sites=["36"],
                    event_type="PATIENT_REPORTED",
                    diagnosis_codes=["K02.9"],
                    clinical_summary=clean_text[:80],
                    evidence_quote=quote,
                    confidence=0.55,
                )
                return AgenticCleaningOutcome(
                    extraction=ext,
                    judgement=BiTemporalJudgement(
                        verdict="CONFLICT_PENDING",
                        adjusted_confidence=0.45,
                        reasoning="低权威自述与已确认缺牙状态冲突，自动隔离",
                    ),
                    char_start=0,
                    char_end=len(quote),
                    extractor_model="OFFLINE_DETERMINISTIC_QA",
                    judge_model="OFFLINE_DETERMINISTIC_QA",
                )
            # 模拟证据不符隔离样本
            if "[FORCE_BAD_EVIDENCE]" in clean_text:
                ext = AgenticExtractionResult(
                    decision="ADD",
                    decision_reason="证据引用不存在于原文",
                    anatomical_sites=["16"],
                    event_type="DIAGNOSIS",
                    diagnosis_codes=["K02.1"],
                    clinical_summary=clean_text[:80],
                    evidence_quote="原文中不存在的伪造引用",
                    confidence=0.80,
                )
                return AgenticCleaningOutcome(
                    extraction=ext,
                    char_start=None,
                    char_end=None,
                    evidence_invalid=True,
                    extractor_model="OFFLINE_DETERMINISTIC_QA",
                )

            import re as _re
            m_fdi = _re.search(r"([1-4][1-8])号牙", clean_text)
            sites = [m_fdi.group(1)] if m_fdi else (["36"] if "36" in clean_text else ["00"])
            quote = clean_text[: min(len(clean_text), 16)]
            ext = AgenticExtractionResult(
                decision="ADD",
                decision_reason="离线并发幂等验收提取",
                anatomical_sites=sites,
                event_type="DIAGNOSIS" if speaker_role == "DOCTOR" else "PATIENT_REPORTED",
                diagnosis_codes=["K08.1"] if "缺牙" in clean_text else ["K05.1"],
                clinical_summary=clean_text[:80],
                evidence_quote=quote,
                confidence=0.92 if speaker_role == "DOCTOR" else 0.55,
            )
            return AgenticCleaningOutcome(
                extraction=ext,
                char_start=0,
                char_end=len(quote),
                extractor_model="OFFLINE_DETERMINISTIC_QA",
            )

    offline_cleaner = _OfflineCleaner()
    same_msg_id = f"m6-same-{uuid4().hex[:10]}"

    def do_feedback(mid: str, txt: str, *, speaker: str = "DOCTOR") -> dict:
        c = OperatorContext(
            tenant_id=cfg.default_tenant_id, branch_id=cfg.default_branch_id,
            operator_id="DOC_QA", operator_role="DOCTOR", agent_id="M6_FB_CONC",
            trace_id=str(uuid4()), transport="worker_mcp", mcp_protocol_version=MCP_STATELESS_VERSION,
        )
        res = gw.call_tool(
            ctx=c,
            tool_name="submit_interaction_feedback",
            params={
                "patient_uuid": target_pid,
                "source_channel": "CLINIC_DOCTOR_VISIT",
                "doctor_id": "DOC-0016",
                "messages": [{"message_id": mid, "speaker": speaker, "text": txt}],
            },
            feedback_fn=lambda payload, connection=None: process_agent_feedback(
                payload, engine=offline_cleaner, connection=connection
            ),
        )
        assert res["status"] in ("success", "blocked"), res
        return res["data"]

    with ThreadPoolExecutor(max_workers=20) as pool:
        fb_same = list(pool.map(lambda _: do_feedback(same_msg_id, "患者右下36号牙缺牙，建议后续评估。"), range(20)))
    created_same_total = sum(len(r.get("events_created") or []) for r in fb_same)
    assert created_same_total == 1, f"同消息并发 20 次必须恰有 1 次业务效果，实际 {created_same_total}"

    # 核查同消息在数据库中的唯一决定、唯一事件与无重复血缘
    with admin_connection() as conn:
        same_dec = conn.execute(
            "SELECT outcome, raw_id FROM cleaning_decisions WHERE tenant_id=%s AND patient_uuid=%s AND source_key=%s",
            (cfg.default_tenant_id, target_pid, same_msg_id),
        ).fetchall()
        assert len(same_dec) == 1 and same_dec[0]["outcome"] == "VERIFIED"
        same_raw_id = same_dec[0]["raw_id"]
        same_links = conn.execute(
            "SELECT lineage_id, target_record_id FROM data_lineage_links WHERE raw_id=%s AND target_table='clinical_anatomical_events'",
            (same_raw_id,),
        ).fetchall()
        assert len(same_links) == 1, f"同消息重放出现重复血缘: {len(same_links)}"

    # 20 条不同反馈消息：16 正向临床事件 + 2 隔离样本（1 冲突隔离 + 1 证据不足隔离）+ 2 明确被拦截样本（1 AGENT 自产 + 1 纯支付自述）
    positive_fdi_list = ["11", "12", "13", "14", "15", "16", "17", "18", "21", "22", "23", "24", "25", "26", "27", "28"]
    distinct_specs: list[dict] = []
    for idx, fdi in enumerate(positive_fdi_list):
        distinct_specs.append({
            "message_id": f"m6-pos-{idx:02d}-{uuid4().hex[:6]}",
            "speaker": "DOCTOR",
            "text": f"记录#{idx:02d} 门诊检查确认{fdi}号牙轻度牙龈红肿出血",
            "expected_bucket": "succeeded",
        })
    distinct_specs.extend([
        {
            "message_id": f"m6-iso-conflict-{uuid4().hex[:6]}",
            "speaker": "PATIENT",
            "text": "[FORCE_CONFLICT] 患者自述36号牙其实完好没有拔除",
            "expected_bucket": "isolated",
        },
        {
            "message_id": f"m6-iso-evid-{uuid4().hex[:6]}",
            "speaker": "DOCTOR",
            "text": "[FORCE_BAD_EVIDENCE] 16号牙疑似龋坏但引用锚点异常",
            "expected_bucket": "isolated",
        },
        {
            "message_id": f"m6-blk-agent-{uuid4().hex[:6]}",
            "speaker": "AGENT",
            "text": "AI客服自动回复：建议您按时复查36号牙情况",
            "expected_bucket": "blocked_or_ignored",
        },
        {
            "message_id": f"m6-blk-pay-{uuid4().hex[:6]}",
            "speaker": "PATIENT",
            "text": "我已经付了320元",
            "expected_bucket": "blocked_or_ignored",
        },
    ])
    assert len(distinct_specs) == 20

    with ThreadPoolExecutor(max_workers=10) as pool:
        list(
            pool.map(
                lambda sp: do_feedback(sp["message_id"], sp["text"], speaker=sp["speaker"]),
                distinct_specs,
            )
        )

    # 逐件查库对账 20 条不同反馈的 message_id、处理状态、event_id 与血缘
    fb_audit_rows: list[dict] = []
    bucket_counts = {"succeeded": 0, "isolated": 0, "blocked_or_ignored": 0, "unexpected": 0}
    with admin_connection() as conn:
        for sp in distinct_specs:
            mid = sp["message_id"]
            dec = conn.execute(
                """
                SELECT outcome, raw_id
                FROM cleaning_decisions
                WHERE tenant_id=%s AND branch_id=%s AND patient_uuid=%s AND source_key=%s
                """,
                (cfg.default_tenant_id, cfg.default_branch_id, target_pid, mid),
            ).fetchone()
            assert dec is not None, f"消息 {mid} 缺失 cleaning_decisions 记录"
            outcome = str(dec["outcome"])
            raw_id = dec["raw_id"]

            event_ids: list[str] = []
            verified_event_ids: list[str] = []
            lineage_ids: list[str] = []
            if raw_id is not None:
                lrows = conn.execute(
                    """
                    SELECT l.lineage_id::text, l.target_record_id::text AS event_id, e.verification_status
                    FROM data_lineage_links l
                    JOIN clinical_anatomical_events e ON e.event_id = l.target_record_id
                    WHERE l.raw_id = %s AND l.target_table = 'clinical_anatomical_events'
                    """,
                    (raw_id,),
                ).fetchall()
                for lr in lrows:
                    lineage_ids.append(lr["lineage_id"])
                    event_ids.append(lr["event_id"])
                    if lr["verification_status"] == "VERIFIED":
                        verified_event_ids.append(lr["event_id"])

            if outcome == "VERIFIED":
                actual_bucket = "succeeded"
            elif outcome in ("CONFLICT_ISOLATED", "EVIDENCE_ISOLATED"):
                actual_bucket = "isolated"
            elif outcome in ("IGNORED", "DEDUPLICATED"):
                actual_bucket = "blocked_or_ignored"
            else:
                actual_bucket = "unexpected"
            bucket_counts[actual_bucket] += 1

            fb_audit_rows.append({
                "message_id": mid,
                "speaker": sp["speaker"],
                "expected_bucket": sp["expected_bucket"],
                "actual_bucket": actual_bucket,
                "db_outcome": outcome,
                "raw_id": str(raw_id) if raw_id else None,
                "event_ids": event_ids,
                "verified_event_ids": verified_event_ids,
                "lineage_ids": lineage_ids,
            })

            assert actual_bucket == sp["expected_bucket"], (
                f"消息 {mid} 处理归类不符: expected={sp['expected_bucket']} actual={actual_bucket} ({outcome})"
            )
            if sp["expected_bucket"] == "succeeded":
                assert len(verified_event_ids) == 1 and len(lineage_ids) == 1, (
                    f"正向消息 {mid} 必须恰有 1 条确认事件与 1 条血缘，实际 events={verified_event_ids} links={lineage_ids}"
                )
            elif sp["expected_bucket"] == "isolated":
                assert len(verified_event_ids) == 0, f"隔离样例 {mid} 不得产生确认事件: {verified_event_ids}"
            else:
                assert len(event_ids) == 0 and len(verified_event_ids) == 0, (
                    f"拦截/忽略样例 {mid} 不得产生任何业务事件: {event_ids}"
                )

    assert bucket_counts == {"succeeded": 16, "isolated": 2, "blocked_or_ignored": 2, "unexpected": 0}

    # 4. 诊所账单：对照患者 + 首次提交成功丢回执后再重放 20 次（发放 + 支付）+ 按分与跨患者/非目标批次零副作用对账
    from clinic_bff.auth.patient_session import mailbox, phone_hash
    from clinic_bff.config import cache as clinic_cache
    from clinic_bff.config import transaction as clinic_tx

    ccfg = clinic_settings()
    ccfg.clinic_patient_demo_login = True
    ccfg.clinic_sms_test_mode = True

    def _login_and_link(pid: str, port_hint: int) -> tuple[TestClient, str]:
        cl = TestClient(
            clinic_app,
            base_url=ccfg.clinic_origin,
            headers={"Origin": ccfg.clinic_origin},
            client=("127.0.0.1", port_hint),
        )
        ph = f"139{int(uuid4().hex[:8], 16) % 90000000 + 10000000}"
        r_c = cl.post("/api/clinic/auth/sms/send", json={"phone": ph})
        assert r_c.is_success, r_c.text
        cd = clinic_cache().get(mailbox(phone_hash(ph)))
        assert cd
        assert cl.post("/api/clinic/auth/sms/verify", json={"phone": ph, "code": cd}).is_success
        tok = cl.cookies["clinic_patient_csrf"]
        cl.headers["X-CSRF-Token"] = tok
        assert cl.post("/api/clinic/profile/link", json={"code": issue_code(pid, ph, "QA")}).is_success
        return cl, tok

    client, csrf_tok = _login_and_link(target_pid, 4010)
    control_pid = distinct_uuids[0]
    ctrl_client, _ = _login_and_link(control_pid, 4015)

    # 先为对照患者建一笔独立账单，用于核对跨患者零副作用
    ctrl_bill = ctrl_client.post(
        "/api/clinic/bills/visit",
        json={"patient_uuid": control_pid, "case": "surgery", "request_id": str(uuid4())},
    ).json()
    ctrl_vid = ctrl_bill["id"]

    with clinic_tx() as conn:
        lot_before = int(conn.execute(
            "SELECT COALESCE(SUM(remaining), 0) AS r FROM clinic_delivery_lots WHERE branch_id=%s AND sku='RX-DEMO'",
            (cfg.default_branch_id,),
        ).fetchone()["r"])
        other_lots_before = int(conn.execute(
            "SELECT COALESCE(SUM(remaining), 0) AS r FROM clinic_delivery_lots WHERE NOT (branch_id=%s AND sku='RX-DEMO')",
            (cfg.default_branch_id,),
        ).fetchone()["r"])
        ctrl_bill_before = dict(conn.execute(
            "SELECT COALESCE(SUM(total), 0) AS total, COALESCE(SUM(paid), 0) AS paid, COALESCE(SUM(due), 0) AS due FROM patient_bill_summary WHERE patient_uuid=%s",
            (control_pid,),
        ).fetchone())

    bill = client.post("/api/clinic/bills/visit", json={"patient_uuid": target_pid, "case": "surgery", "request_id": str(uuid4())}).json()
    vid = bill["id"]
    deliver_req = {"request_id": str(uuid4()), "plan_id": bill["plan_id"], "items": [0, 1]}
    pay_req = {"request_id": str(uuid4()), "amount_cents": 32000, "expected_due": 32000}

    # 模拟 1：交付首次提交服务端已成功落库，但客户端丢失回执 -> 丢弃首次响应后使用同一 request_id 再重放 20 次
    first_del = client.post(f"/api/clinic/bills/{vid}/deliver", json=deliver_req)
    assert first_del.status_code in (200, 201), first_del.text
    _lost_deliver_receipt = first_del.json()  # 模拟客户端未收到此回执

    def replay_deliver(_: int) -> int:
        c2 = TestClient(clinic_app, base_url=ccfg.clinic_origin, headers={"Origin": ccfg.clinic_origin, "X-CSRF-Token": csrf_tok}, cookies=client.cookies, client=("127.0.0.1", 4011))
        r = c2.post(f"/api/clinic/bills/{vid}/deliver", json=deliver_req)
        return r.status_code
    with ThreadPoolExecutor(max_workers=10) as pool:
        del_codes = list(pool.map(replay_deliver, range(20)))
    assert all(sc in (200, 201) for sc in del_codes), del_codes

    # 模拟 2：支付首次提交服务端已成功落库，但客户端丢失回执 -> 丢弃首次响应后使用同一 request_id 再重放 20 次
    first_pay = client.post(f"/api/clinic/bills/{vid}/pay", json=pay_req)
    assert first_pay.status_code in (200, 201), first_pay.text
    _lost_pay_receipt = first_pay.json()  # 模拟客户端未收到此回执

    def replay_pay(_: int) -> int:
        c2 = TestClient(clinic_app, base_url=ccfg.clinic_origin, headers={"Origin": ccfg.clinic_origin, "X-CSRF-Token": csrf_tok}, cookies=client.cookies, client=("127.0.0.1", 4012))
        r = c2.post(f"/api/clinic/bills/{vid}/pay", json=pay_req)
        return r.status_code
    with ThreadPoolExecutor(max_workers=10) as pool:
        pay_codes = list(pool.map(replay_pay, range(20)))
    assert all(sc in (200, 201) for sc in pay_codes), pay_codes

    with clinic_tx() as conn:
        lot_after = int(conn.execute(
            "SELECT COALESCE(SUM(remaining), 0) AS r FROM clinic_delivery_lots WHERE branch_id=%s AND sku='RX-DEMO'",
            (cfg.default_branch_id,),
        ).fetchone()["r"])
        other_lots_after = int(conn.execute(
            "SELECT COALESCE(SUM(remaining), 0) AS r FROM clinic_delivery_lots WHERE NOT (branch_id=%s AND sku='RX-DEMO')",
            (cfg.default_branch_id,),
        ).fetchone()["r"])
        bill_row = dict(conn.execute("SELECT total, paid, due FROM patient_bill_summary WHERE encounter_id=%s", (vid,)).fetchone())
        ctrl_bill_after = dict(conn.execute(
            "SELECT COALESCE(SUM(total), 0) AS total, COALESCE(SUM(paid), 0) AS paid, COALESCE(SUM(due), 0) AS due FROM patient_bill_summary WHERE patient_uuid=%s",
            (control_pid,),
        ).fetchone())

    expected_vs_actual = {
        "readonly_price_stock_delta": {"expected": 0, "actual": int(inv_after - inv_before)},
        "readonly_price_due_delta_cents": {"expected": 0, "actual": int(due_after - due_before)},
        "target_lot_decrement": {"expected": 1, "actual": int(lot_before - lot_after)},
        "target_bill_paid_cents": {"expected": 32000, "actual": int(bill_row["paid"])},
        "target_bill_due_cents": {"expected": 0, "actual": int(bill_row["due"])},
        "other_branch_or_sku_lots_delta": {"expected": 0, "actual": int(other_lots_after - other_lots_before)},
        "control_patient_paid_delta_cents": {"expected": 0, "actual": int(ctrl_bill_after["paid"]) - int(ctrl_bill_before["paid"])},
        "control_patient_due_delta_cents": {"expected": 0, "actual": int(ctrl_bill_after["due"]) - int(ctrl_bill_before["due"])},
    }
    for k, pair in expected_vs_actual.items():
        assert pair["actual"] == pair["expected"], f"对账项 {k} 差异异常: {pair}"

    _save_partial("m6_concurrency_and_billing", {
        "readonly_price_stock_delta": int(inv_after - inv_before),
        "readonly_price_due_delta_cents": int(due_after - due_before),
        "intake_20_same_unique_patients": len(set(same_uuids)),
        "intake_20_distinct_unique_patients": len(set(distinct_uuids)),
        "feedback_20_same_created_events": created_same_total,
        "feedback_20_same_db_lineage_count": len(same_links),
        "feedback_20_distinct_bucket_counts": bucket_counts,
        "feedback_20_distinct_db_reconciliation": fb_audit_rows,
        "billing_target_encounter_id": str(vid),
        "billing_control_encounter_id": str(ctrl_vid),
        "billing_deliver_lost_receipt_plus_20_replay_all_ok": all(sc in (200, 201) for sc in del_codes),
        "billing_pay_lost_receipt_plus_20_replay_all_ok": all(sc in (200, 201) for sc in pay_codes),
        "billing_paid_cents": int(bill_row["paid"]),
        "billing_due_cents": int(bill_row["due"]),
        "inventory_lot_decrement": int(lot_before - lot_after),
        "expected_vs_actual_diff": expected_vs_actual,
        "passed": True,
    })


def _proc_cpu_seconds(pid: int) -> float | None:
    """采集指定子进程的累计 CPU 时间（用户态+内核态，秒），Windows 使用 GetProcessTimes 零第三方依赖。"""
    try:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes

            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel32.OpenProcess.restype = wintypes.HANDLE
            kernel32.GetProcessTimes.argtypes = [
                wintypes.HANDLE,
                ctypes.POINTER(wintypes.FILETIME),
                ctypes.POINTER(wintypes.FILETIME),
                ctypes.POINTER(wintypes.FILETIME),
                ctypes.POINTER(wintypes.FILETIME),
            ]
            kernel32.GetProcessTimes.restype = wintypes.BOOL
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if not handle:
                return None
            try:
                ct, et, kt, ut = (
                    wintypes.FILETIME(),
                    wintypes.FILETIME(),
                    wintypes.FILETIME(),
                    wintypes.FILETIME(),
                )
                ok = kernel32.GetProcessTimes(
                    handle, ctypes.byref(ct), ctypes.byref(et), ctypes.byref(kt), ctypes.byref(ut)
                )
                if not ok:
                    return None
                k100ns = (kt.dwHighDateTime << 32) | kt.dwLowDateTime
                u100ns = (ut.dwHighDateTime << 32) | ut.dwLowDateTime
                return round((k100ns + u100ns) / 1e7, 4)
            finally:
                kernel32.CloseHandle(handle)
    except Exception:
        return None
    return None


@pytest.mark.integration
def test_m8_access_cost_inprocess_vs_mcp_http_1_8_32():
    """M8：预热后 5 轮交替顺序 × 每轮每路径 1,000 次 × 1/8/32 并发（共 30,000 次计量），单进程独立子进程服务端对照，含业务等价校验、CPU/连接池/审计数与 trace_id 分段计时归因。"""
    from dental_hub.db import get_app_pool
    from dental_hub.mcp_server.perf_trace import bind_profile

    cfg = get_settings()
    reg = get_auth_registry()
    created = reg.register_app(
        tenant_id=cfg.default_tenant_id,
        branch_id=cfg.default_branch_id,
        app_id=f"M8_BENCH_{uuid4().hex[:6].upper()}",
        app_name="M8接入成本基线压测",
        allowed_roles=["FRONT_DESK"],
        allowed_tools=["query_verified_pricing_and_inventory"],
        rate_limit_per_minute=200_000,
    )
    api_key = created["api_key"]
    app_id = created["app_id"]

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()

    workers = max(1, int(os.environ.get("M8_UVICORN_WORKERS", "1")))
    child_env = dict(os.environ, INCREMENTAL_SCHEDULER_ENABLED="false")
    if workers > 1:
        child_env.setdefault("DENTAL_PG_POOL_MAX_SIZE", "16")
    uvicorn_cmd = [
        sys.executable,
        "-m",
        "uvicorn",
        "dental_hub.mcp_server.app:app",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--log-level",
        "error",
        "--no-access-log",
        "--timeout-keep-alive",
        "60",
    ]
    if workers > 1:
        if sys.platform == "win32":
            uvicorn_cmd = [sys.executable, "-m", "dental_hub.mcp_server.local_workers",
                           "--port", str(port), "--workers", str(workers)]
        else:
            uvicorn_cmd.extend(["--workers", str(workers)])
    client_mode = os.environ.get("M8_HTTP_TRANSPORT", "httpx")
    assert client_mode in ("httpx", "clinic_pool")
    worker_ids = set()
    verify_dir = _resolve_verify_dir()
    verify_dir.mkdir(parents=True, exist_ok=True)
    err_path = verify_dir / f"{app_id}.stderr.log"
    progress = verify_dir / f"{app_id}.rounds.jsonl"
    # 使用普通文件，避免多进程错误日志填满无人读取的管道。
    with err_path.open("wb") as err_file:
        proc = subprocess.Popen(uvicorn_cmd, env=child_env, stdout=subprocess.DEVNULL, stderr=err_file)
    base_url = f"http://127.0.0.1:{port}"

    def _business_signature(envelope: dict) -> tuple:
        data = envelope.get("data") or {}
        items = data.get("items") or []
        return (
            envelope.get("status"),
            envelope.get("tool_name"),
            data.get("branch_id"),
            tuple(
                (
                    it.get("item_code"),
                    it.get("item_name"),
                    str(it.get("effective_price")),
                    str(it.get("standard_price")),
                )
                for it in items
            ),
        )

    def _audit_count_for_app() -> int:
        with admin_connection() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM agent_audit_traces WHERE tenant_id=%s AND branch_id=%s AND agent_id=%s AND operator_role='FRONT_DESK' AND tool_name='query_verified_pricing_and_inventory'",
                (cfg.default_tenant_id, cfg.default_branch_id, app_id),
            ).fetchone()
            return int(row["cnt"] or 0)

    by_concurrency: dict[str, dict] = {}
    try:
        deadline = time.time() + 25
        ready = False
        while time.time() < deadline:
            if proc.poll() is not None:
                err_tail = err_path.read_bytes().decode("utf-8", errors="replace")
                raise RuntimeError(f"M8 独立网关子进程提前退出: rc={proc.returncode} err={err_tail[:500]}")
            try:
                if httpx.get(f"{base_url}/health", timeout=1.0).status_code == 200:
                    ready = True
                    break
            except Exception:
                time.sleep(0.1)
        assert ready, "M8 独立网关子进程在 25 秒内未就绪"
        ref_ctx = OperatorContext(
            tenant_id=cfg.default_tenant_id, branch_id=cfg.default_branch_id,
            operator_id=app_id, operator_role="FRONT_DESK", agent_id=app_id,
            trace_id=str(uuid4()), transport="internal_mcp", mcp_protocol_version=MCP_STATELESS_VERSION,
        )
        ref_env = McpDispatcher(ref_ctx).dispatch_internal("query_verified_pricing_and_inventory", {"keyword": "洗牙"})
        assert ref_env.get("status") == "success"
        expected_sig = _business_signature(ref_env)

        # 预热
        for _ in range(30):
            ctx_w = OperatorContext(
                tenant_id=cfg.default_tenant_id, branch_id=cfg.default_branch_id,
                operator_id=app_id, operator_role="FRONT_DESK", agent_id=app_id,
                trace_id=str(uuid4()), transport="internal_mcp", mcp_protocol_version=MCP_STATELESS_VERSION,
            )
            McpDispatcher(ctx_w).dispatch_internal("query_verified_pricing_and_inventory", {"keyword": "洗牙"})
        with httpx.Client(base_url=base_url, timeout=10.0) as hc:
            for _ in range(30):
                rid = str(uuid4())
                r = hc.post(
                    "/mcp",
                    headers={
                        "Accept": "application/json, text/event-stream",
                        "X-API-Key": api_key,
                        "X-Operator-Role": "FRONT_DESK",
                        "X-Operator-Id": app_id,
                        "X-Agent-Id": app_id,
                        "X-Trace-Id": rid,
                        "MCP-Protocol-Version": MCP_STATELESS_VERSION,
                        "Mcp-Method": "tools/call",
                        "Mcp-Name": "query_verified_pricing_and_inventory",
                    },
                    json={
                        "jsonrpc": "2.0",
                        "id": rid,
                        "method": "tools/call",
                        "params": {
                            "name": "query_verified_pricing_and_inventory",
                            "arguments": {"keyword": "洗牙"},
                            "_meta": {
                                f"{MCP_META_PREFIX}protocolVersion": MCP_STATELESS_VERSION,
                                f"{MCP_META_PREFIX}clientCapabilities": {},
                                "clientInfo": {"name": "m8-bench", "version": "1.0"},
                            },
                        },
                    },
                )
                assert r.status_code == 200, r.text
                sc = (r.json().get("result") or {}).get("structuredContent") or {}
                assert _business_signature(sc) == expected_sig

        round_orders = ["inproc_first", "http_first", "inproc_first", "http_first", "inproc_first"]
        n_ops = 1_000

        for conc in (1, 8, 32):
            rounds_out: list[dict] = []
            pool = get_app_pool()
            limits = httpx.Limits(
                max_connections=max(48, conc + 16),
                max_keepalive_connections=max(48, conc + 16),
                keepalive_expiry=30.0,
            )
            tier_hub_pool = None
            if client_mode == "clinic_pool":
                from clinic_bff.hub_pool import HubPool
                tier_hub_pool = HubPool(limits.max_connections)
            tier_http_client = httpx.Client(
                base_url=base_url,
                timeout=20.0,
                limits=limits,
                transport=tier_hub_pool.borrow() if tier_hub_pool else None,
            )
            try:
                # 每档并发独立预热双路径（按 conc 并发建满长连接池与工作进程状态，消除首轮冷建连毛刺）
                warmup_n = max(32, conc * 2)

                def _warm_inproc(_i: int) -> None:
                    c_w = OperatorContext(
                        tenant_id=cfg.default_tenant_id, branch_id=cfg.default_branch_id,
                        operator_id=app_id, operator_role="FRONT_DESK", agent_id=app_id,
                        trace_id=str(uuid4()), transport="internal_mcp", mcp_protocol_version=MCP_STATELESS_VERSION,
                    )
                    env_w = McpDispatcher(c_w).dispatch_internal("query_verified_pricing_and_inventory", {"keyword": "洗牙"})
                    assert env_w.get("status") == "success"

                def _warm_http(_i: int) -> None:
                    rid = str(uuid4())
                    rw = tier_http_client.post(
                        "/mcp",
                        headers={
                            "Accept": "application/json, text/event-stream",
                            "X-API-Key": api_key,
                            "X-Operator-Role": "FRONT_DESK",
                            "X-Operator-Id": app_id,
                            "X-Agent-Id": app_id,
                            "X-Trace-Id": rid,
                            "MCP-Protocol-Version": MCP_STATELESS_VERSION,
                            "Mcp-Method": "tools/call",
                            "Mcp-Name": "query_verified_pricing_and_inventory",
                        },
                        json={
                            "jsonrpc": "2.0",
                            "id": rid,
                            "method": "tools/call",
                            "params": {
                                "name": "query_verified_pricing_and_inventory",
                                "arguments": {"keyword": "洗牙"},
                                "_meta": {
                                    f"{MCP_META_PREFIX}protocolVersion": MCP_STATELESS_VERSION,
                                    f"{MCP_META_PREFIX}clientCapabilities": {},
                                    "clientInfo": {"name": "m8-bench", "version": "1.0"},
                                },
                            },
                        },
                    )
                    assert rw.status_code == 200, rw.text

                with ThreadPoolExecutor(max_workers=conc) as tp_w:
                    list(tp_w.map(_warm_inproc, range(warmup_n)))
                    list(tp_w.map(_warm_http, range(warmup_n)))

                def _run_inproc_batch() -> dict:
                    lat_ms: list[float] = []
                    in_profs: list[dict] = []
                    errs = 0
                    equiv_mismatches = 0
                    aud_before = _audit_count_for_app()
                    pool_before = pool.get_stats()
                    cpu0 = time.process_time()
                    wall0 = time.perf_counter()

                    def _one(i: int) -> tuple[float, bool, bool, dict | None]:
                        tid = str(uuid4())
                        c = OperatorContext(
                            tenant_id=cfg.default_tenant_id, branch_id=cfg.default_branch_id,
                            operator_id=app_id, operator_role="FRONT_DESK", agent_id=app_id,
                            trace_id=tid, transport="internal_mcp", mcp_protocol_version=MCP_STATELESS_VERSION,
                        )
                        prof = {"trace_id": tid, "db_wait_ms": 0.0, "db_exec_ms": 0.0, "tool_exec_ms": 0.0, "audit_write_ms": 0.0} if (i % 10 == 0) else None
                        t0 = time.perf_counter()
                        if prof is not None:
                            with bind_profile(prof):
                                env = McpDispatcher(c).dispatch_internal("query_verified_pricing_and_inventory", {"keyword": "洗牙"})
                        else:
                            env = McpDispatcher(c).dispatch_internal("query_verified_pricing_and_inventory", {"keyword": "洗牙"})
                        dt = (time.perf_counter() - t0) * 1000.0
                        ok = env.get("status") == "success" and env.get("trace_id") == tid
                        eq = _business_signature(env) == expected_sig
                        return dt, ok, eq, prof

                    with ThreadPoolExecutor(max_workers=conc) as tp:
                        for dt, ok, eq, pr in tp.map(_one, range(n_ops)):
                            lat_ms.append(dt)
                            if not ok:
                                errs += 1
                            if not eq:
                                equiv_mismatches += 1
                            if pr is not None:
                                in_profs.append(pr)

                    wall_s = max(1e-6, time.perf_counter() - wall0)
                    cpu_s = max(0.0, time.process_time() - cpu0)
                    pool_after = pool.get_stats()
                    aud_delta = _audit_count_for_app() - aud_before
                    return {
                        "p50": _pct(lat_ms, 0.50),
                        "p95": _pct(lat_ms, 0.95),
                        "p99": _pct(lat_ms, 0.99),
                        "errors": errs,
                        "success_rate_pct": round((n_ops - errs) / n_ops * 100.0, 2),
                        "rps": round(n_ops / wall_s, 1),
                        "cpu_s": round(cpu_s, 3),
                        "pool_wait_ms_delta": int(pool_after.get("requests_wait_ms", 0) - pool_before.get("requests_wait_ms", 0)),
                        "pool_queued_delta": int(pool_after.get("requests_queued", 0) - pool_before.get("requests_queued", 0)),
                        "audit_rows_added": aud_delta,
                        "equiv_mismatches": equiv_mismatches,
                        "profile_p95_ms": {
                            k: _pct([float(p.get(k, 0.0)) for p in in_profs], 0.95)
                            for k in ("tool_exec_ms", "db_wait_ms", "db_exec_ms", "audit_write_ms")
                        },
                    }

                def _run_http_batch() -> dict:
                    lat_ms: list[float] = []
                    ht_profs: list[dict] = []
                    errs = 0
                    equiv_mismatches = 0
                    aud_before = _audit_count_for_app()
                    srv_cpu0 = _proc_cpu_seconds(proc.pid) if workers == 1 else None
                    cpu0 = time.process_time()
                    wall0 = time.perf_counter()
                    err_samples: list[str] = []

                    def _one(i: int) -> tuple[float, bool, bool, dict | None]:
                        rid = str(uuid4())
                        hdrs = {
                            "Accept": "application/json, text/event-stream",
                            "X-API-Key": api_key,
                            "X-Operator-Role": "FRONT_DESK",
                            "X-Operator-Id": app_id,
                            "X-Agent-Id": app_id,
                            "X-Trace-Id": rid,
                            "MCP-Protocol-Version": MCP_STATELESS_VERSION,
                            "Mcp-Method": "tools/call",
                            "Mcp-Name": "query_verified_pricing_and_inventory",
                        }
                        if i % 10 == 0:
                            hdrs["X-MCP-Profile"] = "1"
                        t0 = time.perf_counter()
                        try:
                            r = tier_http_client.post(
                                "/mcp",
                                headers=hdrs,
                                json={
                                    "jsonrpc": "2.0",
                                    "id": rid,
                                    "method": "tools/call",
                                    "params": {
                                        "name": "query_verified_pricing_and_inventory",
                                        "arguments": {"keyword": "洗牙"},
                                        "_meta": {
                                            f"{MCP_META_PREFIX}protocolVersion": MCP_STATELESS_VERSION,
                                            f"{MCP_META_PREFIX}clientCapabilities": {},
                                            "clientInfo": {"name": "m8-bench", "version": "1.0"},
                                        },
                                    },
                                },
                            )
                        except Exception as exc:
                            elapsed = (time.perf_counter() - t0) * 1000.0
                            return elapsed, False, False, {"_err": f"{type(exc).__name__} rid={rid} i={i} ms={elapsed:.1f}"}
                        dt = (time.perf_counter() - t0) * 1000.0
                        prof = None
                        if r.headers.get("x-mcp-timing"):
                            try:
                                prof = json.loads(r.headers["x-mcp-timing"])
                                prof["client_rtt_ms"] = round(dt, 3)
                                prof["network_eventloop_gap_ms"] = round(dt - float(prof.get("server_total_ms", 0.0)), 3)
                            except Exception:
                                prof = None
                        if r.status_code != 200:
                            return dt, False, False, {"_err": f"HTTP {r.status_code}: {r.text[:160]}"}
                        body = r.json()
                        sc = (body.get("result") or {}).get("structuredContent") or {}
                        ok = body.get("id") == rid and sc.get("status") == "success" and sc.get("trace_id") == rid
                        eq = _business_signature(sc) == expected_sig
                        return dt, ok, eq, prof

                    with ThreadPoolExecutor(max_workers=conc) as tp:
                        for dt, ok, eq, pr in tp.map(_one, range(n_ops)):
                            lat_ms.append(dt)
                            if not ok:
                                errs += 1
                            if not eq:
                                equiv_mismatches += 1
                            if pr is not None:
                                if "_err" in pr:
                                    if len(err_samples) < 5:
                                        err_samples.append(str(pr["_err"]))
                                else:
                                    ht_profs.append(pr)
                                    if pr.get("worker_pid"):
                                        worker_ids.add(pr["worker_pid"])

                    wall_s = max(1e-6, time.perf_counter() - wall0)
                    cpu_s = max(0.0, time.process_time() - cpu0)
                    srv_cpu1 = _proc_cpu_seconds(proc.pid) if workers == 1 else None
                    srv_cpu_delta = round(max(0.0, srv_cpu1 - srv_cpu0), 3) if (srv_cpu0 is not None and srv_cpu1 is not None) else None
                    aud_delta = _audit_count_for_app() - aud_before
                    prof_keys = (
                        "body_parse_ms", "auth_quota_ms", "pre_validate_ms",
                        "dispatch_queue_ms", "dispatch_run_ms", "tool_exec_ms",
                        "db_wait_ms", "db_exec_ms", "audit_write_ms",
                        "serialize_ms", "server_total_ms", "network_eventloop_gap_ms", "client_rtt_ms",
                    )
                    return {
                        "p50": _pct(lat_ms, 0.50),
                        "p95": _pct(lat_ms, 0.95),
                        "p99": _pct(lat_ms, 0.99),
                        "errors": errs,
                        "success_rate_pct": round((n_ops - errs) / n_ops * 100.0, 2),
                        "rps": round(n_ops / wall_s, 1),
                        "client_cpu_s": round(cpu_s, 3),
                        "server_cpu_s": srv_cpu_delta,
                        "profiled_worker_calls": {pid: sum(p.get("worker_pid") == pid for p in ht_profs)
                                         for pid in sorted(worker_ids)},
                        "db_wait_p95_ms": _pct([float(p.get("db_wait_ms", 0.0)) for p in ht_profs], 0.95),
                        "audit_rows_added": aud_delta,
                        "equiv_mismatches": equiv_mismatches,
                        "profile_p50_ms": {k: _pct([float(p.get(k, 0.0)) for p in ht_profs], 0.50) for k in prof_keys},
                        "profile_p95_ms": {k: _pct([float(p.get(k, 0.0)) for p in ht_profs], 0.95) for k in prof_keys},
                        "sample_trace_ids": [p.get("trace_id") for p in ht_profs[:3]],
                        "error_samples": err_samples,
                    }

                for r_idx, order in enumerate(round_orders, start=1):
                    if order == "inproc_first":
                        in_res = _run_inproc_batch()
                        ht_res = _run_http_batch()
                    else:
                        ht_res = _run_http_batch()
                        in_res = _run_inproc_batch()

                    extra_p95 = round(ht_res["p95"] - in_res["p95"], 3)
                    extra_p50 = round(ht_res["p50"] - in_res["p50"], 3)
                    equiv_ok = (in_res["equiv_mismatches"] == 0 and ht_res["equiv_mismatches"] == 0)
                    rounds_out.append({
                        "round": r_idx,
                        "order": order,
                        "ops_per_path": n_ops,
                        "inprocess_ms": in_res,
                        "mcp_http_ms": ht_res,
                        "extra_p95_ms": extra_p95,
                        "extra_p50_ms": extra_p50,
                        "equivalence_ok": equiv_ok,
                    })
                    with progress.open("a", encoding="utf-8") as log:
                        log.write(json.dumps({"concurrency": conc, **rounds_out[-1]}, ensure_ascii=False) + "\n")
                    assert in_res["errors"] == 0 and ht_res["errors"] == 0, f"conc={conc} r={r_idx} errors={ht_res.get('error_samples')}"
                    assert equiv_ok, f"conc={conc} r={r_idx} 业务等价断言失败"
                    assert in_res["audit_rows_added"] == n_ops, f"进程内审计缺失: {in_res['audit_rows_added']}"
                    assert ht_res["audit_rows_added"] == n_ops, f"HTTP 审计缺失: {ht_res['audit_rows_added']}"
            finally:
                tier_http_client.close()
                if tier_hub_pool:
                    tier_hub_pool.close()

            diffs = [r["extra_p95_ms"] for r in rounds_out]
            by_concurrency[str(conc)] = {
                "ops_per_round_per_path": n_ops,
                "rounds_count": len(rounds_out),
                "median_extra_p95_ms": round(float(statistics.median(diffs)), 3),
                "max_extra_p95_ms": round(max(diffs), 3),
                "min_extra_p95_ms": round(min(diffs), 3),
                "spread_ms": round(max(diffs) - min(diffs), 3),
                "rounds": rounds_out,
            }

        _save_partial("m8_access_cost", {
            "mode": "single_process_isolated_uvicorn" if workers == 1 else f"multi_worker_uvicorn_{workers}",
            "uvicorn_workers": workers,
            "observed_workers": len(worker_ids),
            "http_transport": client_mode,
            "scheduler_disabled": True,
            "total_measured_calls": 3 * 5 * 2 * n_ops,
            "budget_ms": 10.0,
            "by_concurrency": by_concurrency,
        })
        assert len(worker_ids) == workers, worker_ids
    finally:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            proc.terminate()
        try:
            proc.wait(timeout=8)
        except Exception:
            proc.kill()
        reg.delete_app(app_id)
