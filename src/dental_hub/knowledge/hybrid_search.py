"""PostgreSQL 16/19 受控混合检索（Metadata Pre-Filter + pgvector + content_tsv GIN/pg_trgm + Rust RRF 融合 + 无依据明确拒答）。"""

from __future__ import annotations

import re
from typing import Any

from dental_hub.config import business_today
from dental_hub.db import tenant_connection
from dental_hub.knowledge.embeddings import get_embedding_service, vector_literal
from dental_hub.knowledge.evidence_ranking import EvidenceFocus
from dental_hub.knowledge.taxonomy import (
    CLINICAL_CATEGORY_LABELS,
    normalize_publisher_zh,
    normalize_reviewer_zh,
    resolve_clinical_category,
)
from dental_hub.knowledge.terminology import (
    GoldenOntologyIndex,
    get_dental_core,
    get_ontology_index,
)

# 通用中文停用疑问词与泛文档意图词（切分查询时剥离，防止垃圾 2-gram 挤掉核心医学词）
_QUERY_STOP_PHRASES = (
    "什么时候必须",
    "什么时候",
    "为什么建议",
    "为什么",
    "怎么回事",
    "怎么处理",
    "怎么矫治",
    "怎么保牙",
    "怎么修补",
    "怎么补",
    "怎么办",
    "一般需要几次",
    "一般多久",
    "需要多久",
    "多长时间",
    "每天戴多少小时",
    "多少小时",
    "有什么区别",
    "注意事项",
    "临床指南",
    "安全距离",
    "安全范围",
    "控制标准",
    "价格表",
    "多少钱",
    "说明书",
    "适应症",
    "适应证",
    "优缺点",
    "正常吗",
    "可以做",
    "先后要经历",
    "总共分几步",
    "完整流程",
    "几个阶段",
    "哪几期",
    "可以",
    "需要",
    "多少",
    "多久",
    "一般",
    "什么",
    "时候",
    "怎么",
    "如何",
    "是否",
    "哪些",
    "请问",
    "我想",
    "应该",
    "这个",
    "情况",
    "一下",
    "总共",
    "几步",
    "几天",
    "区别",
    "作用",
    "特点",
    "优势",
    "流程",
    "步骤",
    "规范",
    "分类",
    "原则",
    "原因",
    "方法",
    "标准",
    "意义",
    "影响",
    "控制",
    "套餐",
    "报价",
    "价格",
    "指南",
    "手术",
    "治疗",
    "预防",
    "管理",
    "处理",
    "评估",
    "选择",
    "比较",
    "患者",
    "医生",
    "口腔",
    "牙齿",
    "必须",
    "还是",
    "或者",
    "以及",
    "以后",
    "之后",
    "期间",
    "以后",
    "如果",
    "的话",
    "一颗",
    "一次",
    "一个",
    "长期",
    "老人",
    "直接",
    "风险",
    "一天",
    "分钟",
    "小时",
    "掉地上",
    "掉了",
    "地上",
    "上了",
    "几个",
    "多少",
    "哪",
    "吗",
    "呢",
    "的",
    "了",
    "和",
    "与",
    "或",
    "对",
    "在",
    "于",
    "能",
    "会",
    "要",
    "把",
    "被",
    "让",
    "给",
    "从",
    "到",
    "做",
    "是",
    "有",
    "个",
    "后",
)

# 口腔临床核心标准词表（按长度降序，优先完整切出避免误拆）
_CORE_DENTAL_LEXICON: tuple[str, ...] = tuple(
    sorted(
        {
            "种植体周围炎", "种植体周围", "种植一期", "种植二期", "即刻种植", "种植体", "种植牙", "种植", "植体", "种牙", "植入术", "植入",
            "上颌窦提升", "上颌窦", "穿孔", "骨增量", "引导骨再生", "愈合基台", "骨结合", "基台", "全口无牙颌", "无牙颌",
            "下牙槽神经管", "神经管", "夜磨牙", "咬合调整", "咬合垫", "咬合痛", "咬合", "士卓曼", "登腾", "诺贝尔", "奥齿泰",
            "隐形矫正", "隐形矫治", "隐形", "自锁托槽", "托槽脱落", "附件脱落", "陶瓷半隐形", "金属自锁", "托槽", "正畸", "矫正", "矫治",
            "保持器", "邻面去釉", "去釉", "片切", "支抗钉", "微种植钉", "骨性反颌", "地包天", "反颌", "深覆颌", "深覆合", "深覆盖",
            "替牙期", "早期干预", "早期矫治", "白垩斑", "脱矿", "颞下颌关节", "关节紊乱", "牙龈炎", "牙龈出血", "牙龈萎缩", "牙龈",
            "根管再治疗", "显微根管", "根管治疗", "根管", "急性牙髓炎", "牙髓炎", "牙髓", "慢性根尖周炎", "根尖周炎", "根尖", "瘘管",
            "全瓷冠", "烤瓷冠", "金属瓷冠", "氧化锆", "牙冠", "戴冠", "取模", "高嵌体", "嵌体", "瓷贴面", "树脂充填", "补牙", "充填",
            "深龋", "龋齿", "龋坏", "蛀牙", "虫牙", "防龋", "窝沟封闭", "乳牙", "磨牙", "后槽牙", "恒牙", "牙隐裂", "楔状缺损", "楔缺",
            "冷热敏感", "冷热酸痛", "牙本质敏感", "敏感", "冷光美白", "美白", "夜间痛",
            "阻生智齿", "水平阻生", "智齿冠周炎", "冠周炎", "阻生", "智齿", "干槽症", "拔智齿", "拔牙", "拔除", "拆线", "棉球", "纱布",
            "止血", "刷牙", "漱口", "超声骨刀", "微创", "残根", "残冠", "镶牙", "冲洗", "消炎", "急性感染", "感染", "脓肿", "肿胀", "出血",
            "超声波洗牙", "超声波洁治", "超声波", "洗牙", "洁治", "洁牙", "龈下刮治", "刮治", "牙周翻瓣", "翻瓣", "喷砂", "抛光",
            "牙周炎", "牙周病", "牙周袋", "牙周", "探诊深度", "探诊", "牙结石", "牙石", "菌斑", "松动", "牙根暴露", "根面暴露", "牙缝",
            "妊娠期龈炎", "妊娠期", "妊娠", "孕妇", "怀孕", "高血压", "血压", "糖尿病", "血糖", "心脏起搏器", "起搏器", "吸烟",
            "阿替卡因", "利多卡因", "甲哌卡因", "肾上腺素", "局部麻醉", "局麻", "麻醉", "最大安全剂量", "剂量",
            "青霉素", "阿莫西林", "头孢", "甲硝唑", "替硝唑", "双硫仑", "喝酒", "饮酒", "酒精", "克林霉素", "假膜性肠炎", "艰难梭菌",
            "双膦酸盐", "阿仑膦酸钠", "利塞膦酸钠", "唑来膦酸", "地舒单抗", "颌骨坏死", "骨质疏松", "布洛芬", "消化道出血", "肾功能",
            "氯己定", "漱口水", "含漱液", "利伐沙班", "华法林", "阿司匹林", "氯吡格雷", "抗凝", "抗栓", "停药", "阿昔洛韦", "疱疹",
            "过敏", "替代", "抗生素", "抗菌药", "禁忌", "复查", "随访", "维护", "质保", "儿童", "口腔溃疡", "溃疡", "磨嘴", "发炎", "肿痛",
            "全脱位", "半脱位", "脱位", "牙外伤", "外伤", "再植", "生理盐水", "牛奶", "急救",
        },
        key=len,
        reverse=True,
    )
)

# 通用口腔患者口语表达 -> 标准临床检索词扩展（不触碰限定 3 词典本体）
_COLLOQUIAL_EXPANSIONS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("尽头牙", ("智齿", "阻生智齿", "冠周炎")),
    ("立事牙", ("智齿", "阻生智齿", "冠周炎")),
    ("蛀了个洞", ("龋齿", "龋坏", "深龋", "树脂充填", "补牙")),
    ("虫牙", ("龋齿", "龋坏", "补牙", "树脂充填")),
    ("烂洞", ("龋齿", "龋坏", "补牙", "树脂充填")),
    ("窟窿", ("龋齿", "龋坏", "补牙", "树脂充填")),
    ("有洞", ("龋齿", "龋坏", "补牙", "树脂充填")),
    ("骨头坏死", ("颌骨坏死", "MRONJ", "双膦酸盐", "地舒单抗")),
    ("蛀", ("龋齿", "龋坏", "补牙")),
    ("后槽牙", ("磨牙", "后牙")),
    ("大牙", ("磨牙", "后牙")),
    ("种一颗牙", ("种植", "种植一期", "种植二期", "骨结合", "愈合基台", "牙冠")),
    ("种牙", ("种植", "种植体", "种植一期", "骨结合")),
    ("种植牙", ("种植", "种植体", "种植一期", "骨结合", "围手术期")),
    ("抽神经", ("根管治疗", "牙髓炎", "局麻")),
    ("杀神经", ("根管治疗", "牙髓炎")),
    ("钢牙套", ("托槽", "正畸", "矫正", "磨嘴", "口腔溃疡")),
    ("牙套", ("隐形矫治", "正畸", "托槽")),
    ("烂牙根", ("残根", "拔除", "拔牙")),
    ("断根", ("残根", "拔除", "拔牙")),
    ("牙缝变大", ("牙缝", "牙石", "洁牙", "牙周")),
    ("多久洗一次", ("6 个月", "牙周维护", "SPT", "复查")),
    ("烤瓷冠", ("金属瓷冠", "氧化锆瓷冠", "全瓷冠")),
    ("全瓷冠", ("氧化锆瓷冠", "全瓷冠")),
    ("肿了", ("肿胀", "急诊", "感染")),
    ("肿痛", ("肿胀", "冠周炎", "急诊")),
    ("疼不疼", ("术后反应", "局麻", "疼痛")),
    ("刷牙流血", ("牙龈出血", "牙周炎", "洁治")),
    ("镶牙", ("修复", "种植时机", "愈合")),
    ("拔牙后", ("拔牙术后", "拔牙")),
    ("白垩斑", ("脱矿白斑", "脱矿")),
    ("分几步", ("一期", "二期", "骨结合", "取模")),
    ("几期", ("一期", "二期", "骨结合", "种植时机")),
    ("怎么补", ("补牙", "树脂充填", "龋齿修复")),
)

# 合法临床英文缩写 / 标准编码白名单（不作为未知型号代码拒答）
_KNOWN_CLINICAL_ASCII_TOKENS = frozenset(
    {
        "GBR", "ITI", "SAC", "CBCT", "OPG", "MRONJ", "ORN", "RCT", "SRP", "SPT", "IPR",
        "TAD", "TMD", "PD", "SOP", "FDA", "EFP", "AAO", "ADA", "AHA", "IADT", "EAO",
        "INR", "HBA1C", "ALL-ON-4", "ALL-ON-6", "ALL-ON", "SLA", "SLACTIVE", "BLT", "BLX",
        "TYPE", "MPA", "MMHG", "NSAIDS", "CDI", "OHI", "MRC", "ETA", "BPS", "PMMA",
        "DAMON", "INVISALIGN", "STRAUMANN", "NOBEL", "OSSTEM", "DENTIUM", "HIOSSEN",
        "Z350", "P60", "LAVA", "E-MAX", "EMAX", "CAD", "CAM", "3M", "24H", "S3", "S2K",
        "ARTICAINE", "LIDOCAINE", "AMOXICILLIN", "METRONIDAZOLE", "CLINDAMYCIN",
        "ALENDRONATE", "IBUPROFEN", "CHLORHEXIDINE", "ACYCLOVIR", "IMPLANT", "SUPERLINE",
    }
)

_STOP_PHRASES_SORTED = tuple(sorted(_QUERY_STOP_PHRASES, key=len, reverse=True))
_STOP_SPLIT_RE = re.compile("|".join(re.escape(p) for p in _STOP_PHRASES_SORTED))
_CLINICAL_CODE_RE = re.compile(r"^(?:[KSLGB]\d{2}(?:\.\d)?|PROC_[A-Z0-9_]+|PMID-\d+|20\d{2}|[1-8][1-8])$", re.IGNORECASE)


def _segment_chinese_terms(text: str) -> tuple[list[str], list[str]]:
    """
    将中文查询切分为 (标准医学词元列表, 未被医学词表覆盖的未知中文实词残片列表)。
    采用“先剥离疑问停用短语 -> 再最长匹配口腔词表 -> 残余片段保留 2-4 字实词”策略，
    彻底消除滑动 2-gram 垃圾词挤出核心医学词的问题。
    """
    known: list[str] = []
    unknown: list[str] = []

    # 1. 优先从原文直接扫描完整口腔词表（保证像“拔牙后多久可以刷牙漱口”里的“拔牙/刷牙/漱口”全部命中）
    covered = [False] * len(text)
    for word in _CORE_DENTAL_LEXICON:
        start = 0
        while True:
            idx = text.find(word, start)
            if idx < 0:
                break
            if word not in known:
                known.append(word)
            for pos in range(idx, idx + len(word)):
                covered[pos] = True
            start = idx + len(word)

    # 2. 对未覆盖的中文片段，按疑问/停用短语切分，提取有效未知实词（既用于召回，也用于无答案未知实体判定）
    rem_chars = [ch if (not covered[i] and "\u4e00" <= ch <= "\u9fff") else " " for i, ch in enumerate(text)]
    rem_str = "".join(rem_chars)
    for raw_seg in rem_str.split():
        cleaned = _STOP_SPLIT_RE.sub(" ", raw_seg)
        for seg in cleaned.split():
            if len(seg) < 2:
                continue
            if len(seg) <= 4:
                if seg not in unknown:
                    unknown.append(seg)
            else:
                # 对长未知中文串按非重叠 2 字切块，避免把 8 字科幻词拼死也避免爆炸式滑窗
                for i in range(0, len(seg) - 1, 2):
                    piece = seg[i : i + 2]
                    if len(piece) == 2 and piece not in unknown:
                        unknown.append(piece)

    return known, unknown


def _extract_query_terms(query: str) -> list[str]:
    """提取去噪后的高质量检索词元（英文代码 + 口腔核心词 + 未知实词残片）。"""
    q = (query or "").strip()
    if not q:
        return []
    if re.fullmatch(r"(?i)[a-z]+(?:_[a-z0-9]+)+", q):
        return [q]

    terms: list[str] = []
    for ascii_tok in re.findall(r"[A-Za-z0-9]+(?:[\.\-\+][A-Za-z0-9]+)*", q):
        if len(ascii_tok) >= 2 and ascii_tok not in terms:
            terms.append(ascii_tok)

    known_zh, unknown_zh = _segment_chinese_terms(q)
    for t in (*known_zh, *unknown_zh):
        if t not in terms:
            terms.append(t)

    # 若以上全部为空（极短 2 字查询），回退保留原中文片段
    if not terms:
        for w in re.findall(r"[\u4e00-\u9fff]{2,}", q):
            if w not in terms:
                terms.append(w)
    return terms[:16]


def _extract_colloquial_expansions(query: str) -> list[str]:
    out: list[str] = []
    for cue, exps in _COLLOQUIAL_EXPANSIONS:
        if cue in query:
            for e in exps:
                if e not in out:
                    out.append(e)
    return out


def _build_or_tsquery(terms: list[str]) -> str:
    """将合法词元组装为安全 `to_tsquery('simple', ...)` OR 表达式以直接命中 PG `idx_kb_tsv` GIN 索引。"""
    cleaned: list[str] = []
    for t in terms:
        tok = re.sub(r"[^A-Za-z0-9_\u4e00-\u9fff]+", "", t).strip().lower()
        if len(tok) >= 2 and tok not in cleaned:
            cleaned.append(tok)
    return " | ".join(cleaned[:16])


def _is_specific_unknown_identifier(tok: str) -> bool:
    """判断英文/数字串是否属于非标准临床编码的特定型号、编号或品牌代码（如 XYZ987654、9999）。"""
    u = tok.upper()
    if u in _KNOWN_CLINICAL_ASCII_TOKENS or _CLINICAL_CODE_RE.match(u):
        return False
    has_digit = any(ch.isdigit() for ch in u)
    has_alpha = any(ch.isalpha() for ch in u)
    if has_alpha and has_digit and len(u) >= 4:
        return True
    return u.isdigit() and len(u) >= 4


def _assess_grounding_refusal(
    *,
    query: str,
    known_zh: list[str],
    unknown_zh: list[str],
    ontology_matches: list[dict[str, Any]],
    ranked_entries: list[dict[str, Any]],
    top_calibrated_vec: float,
) -> tuple[bool, str | None]:
    """
    通用无依据拒答评估器：
    1. 查询包含特定未知型号/品牌代码，且全部候选 0 命中 -> STRICT_REFUSAL；
    2. 查询包含 >=2 个未知实词组且候选文本对未知实词组 0 覆盖，同时未知实词占比过高且缺乏强语义证据 -> STRICT_REFUSAL。
    """
    if not ranked_entries:
        return True, "NO_CANDIDATE_FOUND"

    # 拼合前 5 条候选文本供核对
    top_blob = "\n".join(
        f"{e['row']['doc_code']} {e['row']['doc_title']} {e['row'].get('section_heading') or ''} {e['row']['content']}"
        for e in ranked_entries[:5]
    ).lower()

    # 1. 特定未知编号/型号必须被知识库命中，否则拒答（防止返回无关通用指南或错误品牌价目）
    ascii_tokens = re.findall(r"[A-Za-z0-9]+(?:[\.\-\+][A-Za-z0-9]+)*", query)
    for tok in ascii_tokens:
        if _is_specific_unknown_identifier(tok) and tok.lower() not in top_blob:
            return True, f"UNMATCHED_SPECIFIC_IDENTIFIER:{tok}"

    # 2. 检查未知中文实词残片：已被口语映射覆盖的词不算未知词
    unexplained_unknown = [
        u for u in unknown_zh
        if not any(cue in u or u in cue for cue, _ in _COLLOQUIAL_EXPANSIONS)
    ]
    if not unexplained_unknown:
        return False, None

    unmatched_unknown = [u for u in unexplained_unknown if u.lower() not in top_blob]
    if not unmatched_unknown:
        return False, None

    matched_known = [k for k in known_zh if k.lower() in top_blob]
    matched_known_chars = sum(len(k) for k in matched_known)
    # 若前排候选已同时命中 >=3 个独立口腔医学核心词（且总覆盖 >=6 汉字），说明临床主题有直接文档支撑，不因口语虚词误拒答
    if len(matched_known) >= 3 and matched_known_chars >= 6:
        return False, None

    # 按有效汉字数衡量未知核心修饰词占比（覆盖 4 字连写未知专名如“氪星超导”以及多段未知词）
    unmatched_chars = sum(len(u) for u in unmatched_unknown)
    known_chars = sum(len(k) for k in known_zh)
    total_chars = max(1, known_chars + sum(len(u) for u in unexplained_unknown))
    unmatched_char_ratio = unmatched_chars / total_chars

    if (
        (len(unmatched_unknown) >= 2 or unmatched_chars >= 4)
        and unmatched_char_ratio >= 0.36
        and top_calibrated_vec < 0.42
    ):
        return True, "INSUFFICIENT_GROUNDED_EVIDENCE"

    return False, None


def _search_intent(ontology: GoldenOntologyIndex, query: str, *, risk_filter: bool) -> tuple[dict, str]:
    """检索别名仅在此处归一化，保留原查询供向量检索和拒答校验。"""
    text = re.sub(r"([抽杀])牙神经", r"\1神经", query)
    systems = []
    if risk_filter or re.search(r"过敏|禁忌|禁用|慎用|忌用|能否用药|用药风险|相互作用", text):
        systems.extend(("ALLERGEN_RISK", "CONTRA_RULE"))

    # 先由牙位解析器排除年龄、时长等数字，再限制词典直检。混合问句保留治疗主题。
    codes = ontology.core.extract_fdi_codes(text, True) if ontology.core else ontology.teeth
    sites = set()
    topic = text
    for code in codes:
        row = ontology.teeth.get(code)
        if not row:
            continue
        names = sorted([row["display_name_zh"], *row["aliases"]], key=len, reverse=True)
        pattern = "|".join(
            rf"(?<![a-z0-9_.]){re.escape(name)}(?![a-z0-9_]|\.\d)" if name.isascii() else re.escape(name)
            for name in names if len(name) >= 2
        )
        number = rf"(?<![a-z0-9_.-]){code}(?![a-z0-9_.-]|岁|小时|分钟|天|年|月|元|颗)"
        topic, count = re.subn(rf"(?:{pattern}|{number})(?:号牙)?", " ", topic, flags=re.IGNORECASE)
        if count:
            sites.add(code)
    if sites:
        systems.append("FDI")
    result = ontology.lookup(text, extra_systems=tuple(systems), limit=8 if systems else 4)
    if sites:
        result["matches"] = [
            hit for hit in result["matches"] if hit["system"] != "FDI" or hit["code"] in sites
        ]
        location_only = not re.sub(
            r"请问|牙位|编号|牙号|第几|哪颗|什么|位置|哪里|几号|对应|哪个|多少|是|的|号|牙|在|[？?，,。\s]", "", topic
        )
        if location_only:
            result["anatomy"] = [hit for hit in result["matches"] if hit["system"] == "FDI"]
    if systems:
        # 不将药物同类别名、禁忌规则全文或牙位数字当成独立临床依据。
        clinical = [hit for hit in result["matches"] if hit["system"] in ontology.groups]
        result["expanded_terms"] = ontology.search_terms(topic, clinical)
    return result, topic.strip()


def hybrid_search_knowledge(
    *,
    tenant_id: str,
    query: str,
    specialty: str = "DENTAL",
    doc_type: str | None = None,
    clinical_category: str | None = None,
    top_k: int = 5,
    min_score_threshold: float = 0.08,
) -> dict[str, Any]:
    """
    通过受限角色 + RLS 执行混合检索，强制过滤 is_active=TRUE 且 effective_date<=CURRENT_DATE，
    关键词路优先激活 PG `content_tsv` GIN 索引并由 Rust `dental-terms::rrf_fuse` 执行多路倒数排名融合。
    """
    emb_svc = get_embedding_service()
    ontology = get_ontology_index()
    terminology, topic = _search_intent(
        ontology, query, risk_filter="CONTRAINDICATION" in (doc_type, clinical_category),
    )
    anatomy = terminology.get("anatomy") or []
    rule_ids = {hit["code"] for hit in terminology["matches"] if hit["system"] == "CONTRA_RULE"}
    if doc_type != "PRICE_POLICY":
        ont_aliases = terminology.get("expanded_terms")
        if ont_aliases is None:
            ont_aliases = ontology.search_terms(topic, terminology["matches"])
        colloquial_aliases = _extract_colloquial_expansions(topic)
        aliases = list(dict.fromkeys([*colloquial_aliases, *ont_aliases]))[:10]
    else:
        aliases = []

    raw_terms = [site["label"] for site in anatomy] if anatomy else _extract_query_terms(topic)
    known_zh, unknown_zh = _segment_chinese_terms(topic)
    # 对 raw_terms 去冗余包含子串（如已有“种植体”就不再把子串“种植”“植体”在原始词权重里重复计分）
    distinct_raw: list[str] = []
    for t in sorted(raw_terms, key=len, reverse=True):
        tl = t.lower()
        if not any(tl != x.lower() and tl in x.lower() for x in distinct_raw):
            distinct_raw.append(t)
    # 原始查询核心词置前，避免被别名截断挤出；随后补齐口语/本体扩展词
    evidence = EvidenceFocus(topic if not anatomy and not doc_type else "", distinct_raw)
    terms = list(dict.fromkeys([*raw_terms, *aliases, *evidence.related]))[:28]
    tsquery_expr = _build_or_tsquery(terms)
    like_patterns = [f"%{t.lower()}%" for t in terms]
    raw_like_patterns = [f"%{t.lower()}%" for t in distinct_raw] if distinct_raw else like_patterns

    is_price_query = bool(
        doc_type == "PRICE_POLICY"
        or re.search(r"价|费|钱|收费|预算|套餐|报价|士卓曼|登腾|诺贝尔|奥齿泰|百康特|皓圣|奥美科|时代天使|隐适美", query)
    )
    is_recall_query = bool(
        doc_type == "FDA_DEVICE_RECALL"
        or re.search(r"召回|批号|缺陷|不良事件|故障", query)
    )

    today_date = business_today()
    cat_filter = clinical_category.strip().upper() if (clinical_category and clinical_category.strip().upper() != "ALL") else None
    embedding_degraded = False
    q_vec: str | None = None
    try:
        q_vec = vector_literal(emb_svc.embed_query(query))
    except Exception:
        embedding_degraded = True

    with tenant_connection(tenant_id) as conn:
        # 1. 向量检索路 (Top-20，HNSW 索引)
        vec_rows = []
        if q_vec is not None:
            vec_sql = """
                SELECT
                    k.chunk_id, k.doc_code, k.doc_type, k.doc_title, k.section_heading,
                    k.doc_version, k.publisher, k.reviewed_by, k.file_sha256, k.effective_date,
                    k.is_active, k.content, k.metadata,
                    1 - (k.embedding <=> %s::vector) AS vec_score,
                    l.raw_id, l.char_start, l.char_end
                FROM medical_knowledge_chunks k
                LEFT JOIN LATERAL (
                    SELECT raw_id, char_start, char_end FROM data_lineage_links
                    WHERE target_table = 'medical_knowledge_chunks' AND target_record_id = k.chunk_id
                    LIMIT 1
                ) l ON TRUE
                WHERE k.specialty = %s
                  AND k.is_active = TRUE
                  AND k.effective_date <= %s
                  AND k.embedding IS NOT NULL
                  AND (%s::text IS NULL OR k.doc_type = %s)
                  AND (%s::text IS NULL OR k.metadata->>'clinical_category' = %s)
                ORDER BY k.embedding <=> %s::vector ASC
                LIMIT 20
            """
            vec_rows = conn.execute(vec_sql, (q_vec, specialty, today_date, doc_type, doc_type, cat_filter, cat_filter, q_vec)).fetchall()

        # 2. 全文 GIN (`idx_kb_tsv`) + pg_trgm/子串关键词路 (Top-25)
        kw_scores: dict[str, tuple[int, dict]] = {}
        if terms:
            # focus 包含原始核心词与扩展词，用于标题/章节强加权
            focus = list(dict.fromkeys([query.strip(), *raw_terms[:6], *aliases[:6]])) if query.strip() else []
            focus_likes = [f"%{f.lower()}%" for f in focus if f]
            kw_sql = """
                WITH candidates AS (
                    SELECT
                        k.chunk_id, k.doc_code, k.doc_type, k.doc_title, k.section_heading,
                        k.doc_version, k.publisher, k.reviewed_by, k.file_sha256, k.effective_date,
                        k.is_active, k.content, k.metadata,
                        CASE
                            WHEN %s <> '' THEN ts_rank_cd(k.content_tsv, to_tsquery('simple', %s))
                            ELSE 0.0
                        END AS tsv_rank,
                        (
                            SELECT COUNT(*) FROM unnest(%s::text[]) pat
                            WHERE lower(k.doc_title || ' ' || COALESCE(k.section_heading, '') || ' ' || k.content) LIKE pat
                        ) AS hit_count,
                        (
                            SELECT COUNT(*) FROM unnest(%s::text[]) rpat
                            WHERE lower(k.doc_title || ' ' || COALESCE(k.section_heading, '') || ' ' || k.content) LIKE rpat
                        ) AS raw_hit_count,
                        (
                            SELECT COUNT(*) FROM unnest(%s::text[]) fpat
                            WHERE lower(k.doc_title || ' ' || COALESCE(k.section_heading, '')) LIKE fpat
                        ) AS heading_hit_count,
                        CASE
                            WHEN k.doc_title LIKE '%%已撤稿%%' OR k.doc_title LIKE '%%撤回%%' THEN -4
                            WHEN k.doc_type IN ('GUIDELINE', 'SOP', 'CONTRAINDICATION') THEN 2
                            WHEN k.doc_type IN ('FDA_DRUG_LABEL', 'PUBMED_GUIDELINE') THEN 1
                            WHEN k.doc_type = 'PRICE_POLICY' THEN CASE WHEN %s THEN 2 ELSE -2 END
                            WHEN k.doc_type = 'FDA_DEVICE_RECALL' THEN CASE WHEN %s THEN 2 ELSE -2 END
                            ELSE 0
                        END AS doc_priority
                    FROM medical_knowledge_chunks k
                    WHERE k.specialty = %s
                      AND k.is_active = TRUE
                      AND k.effective_date <= %s
                      AND (%s::text IS NULL OR k.doc_type = %s)
                      AND (%s::text IS NULL OR k.metadata->>'clinical_category' = %s)
                      AND (
                          (%s <> '' AND k.content_tsv @@ to_tsquery('simple', %s))
                          OR lower(k.doc_title || ' ' || COALESCE(k.section_heading, '') || ' ' || k.content) LIKE ANY(%s::text[])
                      )
                )
                SELECT c.*, (c.heading_hit_count > 0) AS heading_hit, l.raw_id, l.char_start, l.char_end
                FROM candidates c
                LEFT JOIN LATERAL (
                    SELECT raw_id, char_start, char_end FROM data_lineage_links
                    WHERE target_table = 'medical_knowledge_chunks' AND target_record_id = c.chunk_id
                    LIMIT 1
                ) l ON TRUE
                ORDER BY (c.raw_hit_count * 4 + c.hit_count + LEAST(c.heading_hit_count, 3) * 2 + c.doc_priority) DESC,
                         c.raw_hit_count DESC, c.hit_count DESC, c.heading_hit_count DESC, c.tsv_rank DESC, c.effective_date DESC, c.doc_code, c.chunk_id
                LIMIT 72
            """
            kw_rows = conn.execute(
                kw_sql,
                (
                    tsquery_expr,
                    tsquery_expr,
                    like_patterns,
                    raw_like_patterns,
                    focus_likes,
                    is_price_query,
                    is_recall_query,
                    specialty,
                    today_date,
                    doc_type,
                    doc_type,
                    cat_filter,
                    cat_filter,
                    tsquery_expr,
                    tsquery_expr,
                    like_patterns,
                ),
            ).fetchall()
            for rank_idx, r in enumerate(kw_rows, start=1):
                if int(r["hit_count"] or 0) > 0 or float(r["tsv_rank"] or 0.0) > 0.0:
                    kw_scores[str(r["chunk_id"])] = (rank_idx, r)

    # 3. Rust RRF 倒数排名融合 + 临床聚焦加权
    combined: dict[str, dict[str, Any]] = {}
    vec_ranks: list[tuple[str, int]] = []
    fts_ranks: list[tuple[str, int]] = []

    for rank_idx, r in enumerate(vec_rows, start=1):
        cid = str(r["chunk_id"])
        vec_ranks.append((cid, rank_idx))
        combined[cid] = {
            "row": r,
            "vec_score": float(r["vec_score"] or 0.0),
            "kw_hits": 0,
            "raw_kw_hits": 0,
            "heading_hits": 0,
            "heading_hit": False,
        }

    for cid, (rank_idx, r) in kw_scores.items():
        fts_ranks.append((cid, rank_idx))
        if cid not in combined:
            combined[cid] = {
                "row": r,
                "vec_score": 0.0,
                "kw_hits": int(r["hit_count"] or 0),
                "raw_kw_hits": int(r.get("raw_hit_count") or 0),
                "heading_hits": int(r.get("heading_hit_count") or 0),
                "heading_hit": bool(r["heading_hit"]),
            }
        else:
            combined[cid]["kw_hits"] = int(r["hit_count"] or 0)
            combined[cid]["raw_kw_hits"] = int(r.get("raw_hit_count") or 0)
            combined[cid]["heading_hits"] = int(r.get("heading_hit_count") or 0)
            combined[cid]["heading_hit"] = bool(r["heading_hit"])

    if anatomy:
        # 必须出现完整牙名；向量相近或仅出现“磨牙”均不能证明具体牙位。
        combined = {
            cid: entry for cid, entry in combined.items()
            if any(label in (entry["row"][key] or "") for label in raw_terms
                   for key in ("doc_title", "section_heading", "content"))
        }
        vec_ranks = [(cid, rank) for cid, rank in vec_ranks if cid in combined]
        fts_ranks = [(cid, rank) for cid, rank in fts_ranks if cid in combined]

    term_boosts: dict[str, float] = {}
    for cid, entry in combined.items():
        dtype = entry["row"]["doc_type"]
        title_str = str(entry["row"].get("doc_title") or "")
        if "已撤稿" in title_str or "撤回" in title_str:
            type_boost = -0.50
        elif not is_price_query and dtype == "PRICE_POLICY":
            type_boost = -0.45
        elif not is_recall_query and dtype == "FDA_DEVICE_RECALL":
            type_boost = -0.35
        elif dtype == "CONTRAINDICATION" and (entry["row"]["metadata"] or {}).get("rule_id") in rule_ids:
            type_boost = 0.65
        elif dtype in ("GUIDELINE", "SOP", "CONTRAINDICATION"):
            type_boost = 0.08
        elif dtype == "FDA_DRUG_LABEL":
            type_boost = 0.05
        else:
            type_boost = 0.0

        if not is_price_query and not is_recall_query and type_boost > -0.50:
            type_boost += evidence.bonus(dtype, title_str, entry["row"].get("section_heading"))
        term_boosts[cid] = (
            type_boost
            + 0.06 * min(int(entry.get("heading_hits") or 0), 3)
            + 0.15 * entry["vec_score"]
            + 0.09 * min(int(entry.get("raw_kw_hits") or 0), 5)
            + 0.025 * min(entry["kw_hits"], 6)
        )

    core = get_dental_core()
    if core is not None and combined:
        fused = core.rrf_fuse(vec_ranks, fts_ranks, term_boosts, 60.0, len(combined))
        ranked = []
        for item in fused:
            entry = combined.get(item["doc_id"])
            if entry is not None:
                entry["fused_score"] = float(item.get("score") or 0.0)
                ranked.append(entry)
    else:
        rrf_k = 60.0
        rrf_scores: dict[str, float] = {}
        for cid, r_idx in vec_ranks:
            rrf_scores[cid] = rrf_scores.get(cid, 0.0) + 1.0 / (rrf_k + r_idx)
        for cid, r_idx in fts_ranks:
            rrf_scores[cid] = rrf_scores.get(cid, 0.0) + 1.0 / (rrf_k + r_idx)
        for cid, entry in combined.items():
            entry["fused_score"] = rrf_scores.get(cid, 0.0) + term_boosts.get(cid, 0.0)
        ranked = sorted(combined.values(), key=lambda e: e["fused_score"], reverse=True)

    if not is_price_query and not doc_type:
        # 价目只作为服务项目的补充，临床问题首条必须是临床来源。
        primary = next((e for e in ranked if e["row"]["doc_type"] != "PRICE_POLICY"), None)
        if primary is not None and ranked[0] is not primary:
            ranked.remove(primary)
            ranked.insert(0, primary)

    # 3b. 文档级边际衰减多样性重排（无 doc_type 限定且 top_k>=3 时生效）：
    #     保持首位核心证据不动（零损 MRR），后续槽位对已入选的同文档切片施加温和边际折扣，
    #     让同分数带的独立权威文档优先进入 Top-K，同时保留得分显著领先的同文档核心小节。
    if not doc_type and top_k >= 3 and len(ranked) > 2:
        picked: list[dict[str, Any]] = [ranked[0]]
        pool = ranked[1:]
        doc_counts: dict[str, int] = {str(ranked[0]["row"].get("doc_code") or ""): 1}
        target_diverse = min(top_k, len(ranked))
        while len(picked) < target_diverse and pool:
            best_idx = 0
            best_adj = float("-inf")
            for idx, entry in enumerate(pool):
                dc = str(entry["row"].get("doc_code") or "")
                cnt = doc_counts.get(dc, 0)
                penalty = 0.0 if cnt == 0 else (0.14 if cnt == 1 else 0.36 * cnt)
                adj = float(entry.get("fused_score") or 0.0) - penalty
                if adj > best_adj:
                    best_adj = adj
                    best_idx = idx
            chosen = pool.pop(best_idx)
            picked.append(chosen)
            dc = str(chosen["row"].get("doc_code") or "")
            doc_counts[dc] = doc_counts.get(dc, 0) + 1
        ranked = picked + pool

    # 4. 通用无依据拒答评估（防止虚构品牌/科幻伪词靠泛词混入低分结果）
    top_calibrated_vec = max(
        (max(0.0, (e["vec_score"] - 0.38) / 0.62) for e in ranked[:5]),
        default=0.0,
    )
    should_refuse, refusal_flag = _assess_grounding_refusal(
        query=(query or "").strip(),
        known_zh=known_zh,
        unknown_zh=unknown_zh,
        ontology_matches=list(terminology.get("matches") or []),
        ranked_entries=ranked,
        top_calibrated_vec=top_calibrated_vec,
    )

    items: list[dict[str, Any]] = []
    max_relevance = 0.0
    if not should_refuse:
        for entry in ranked:
            r = entry["row"]
            raw_cos = entry["vec_score"]
            calibrated_vec = max(0.0, (raw_cos - 0.38) / 0.62)
            # 按有效核心词规模计算覆盖率，避免扩展别名多时稀释分母
            eff_denom = max(1, min(len(terms), max(len(raw_terms), 4)))
            kw_ratio = min(1.0, entry["kw_hits"] / eff_denom) if terms else 0.0
            if r["doc_type"] == "PRICE_POLICY" and terms and kw_ratio < 0.25:
                rel_score = round(min(1.0, 0.55 * kw_ratio + 0.45 * calibrated_vec), 4)
            else:
                rel_score = round(min(1.0, max(calibrated_vec, 0.65 * kw_ratio + 0.35 * calibrated_vec)), 4)
            max_relevance = max(max_relevance, rel_score)
            if len(items) >= top_k or rel_score < min_score_threshold:
                continue
            cid_short = str(r["chunk_id"])[:8]
            raw_short = str(r["raw_id"])[:8] if r["raw_id"] else "unknown"
            meta = r["metadata"] or {}
            cat_code = resolve_clinical_category(
                doc_code=r["doc_code"],
                doc_type=r["doc_type"],
                doc_title=r["doc_title"],
                section_heading=r["section_heading"] or "",
                content=r["content"] or "",
                metadata=meta,
            )
            items.append(
                {
                    "chunk_id": str(r["chunk_id"]),
                    "raw_id": str(r["raw_id"]) if r["raw_id"] else None,
                    "doc_code": r["doc_code"],
                    "doc_type": r["doc_type"],
                    "clinical_category": cat_code,
                    "clinical_category_label": CLINICAL_CATEGORY_LABELS.get(cat_code, "口腔综合"),
                    "doc_title": r["doc_title"],
                    "section_heading": r["section_heading"],
                    "doc_version": r["doc_version"],
                    "publisher": normalize_publisher_zh(r["publisher"]),
                    "reviewed_by": normalize_reviewer_zh(r["reviewed_by"]),
                    "file_sha256": r["file_sha256"],
                    "effective_date": str(r["effective_date"]) if r["effective_date"] else None,
                    "is_active": bool(r["is_active"]),
                    "char_start": r["char_start"],
                    "char_end": r["char_end"],
                    "relevance_score": rel_score,
                    "content": r["content"],
                    "metadata": meta,
                    "citation": f"[依据: {r['doc_code']} {r['doc_version']} | chunk:{cid_short} | raw:{raw_short}]",
                }
            )

    fallback = "STRICT_REFUSAL" if not items else "NONE"
    signal_flags: list[str] = []
    if embedding_degraded:
        signal_flags.append("EMBEDDING_DEGRADED_KEYWORD_ONLY")
    if should_refuse and refusal_flag:
        signal_flags.append(refusal_flag)
    return {
        "status": "success",
        "guardrail_signal": {
            "fallback_action": fallback,
            "max_relevance_score": round(max_relevance, 4),
            "flags": signal_flags,
        },
        "items": items,
        "terminology": {
            **terminology,
            "matches": terminology["matches"] if items else [],
            "expanded_terms": terminology.get("expanded_terms", []) if items else [],
            "vector_candidates": len(vec_rows),
            "keyword_candidates": len(kw_scores),
        },
    }
