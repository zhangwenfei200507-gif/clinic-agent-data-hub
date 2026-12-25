//! 临床语句语义断言层（Schema v1）：先辨“谁（subject）、是否发生（polarity）、何时（temporality）、意图（intent）”，再绑定牙位与状态。
//!
//! 性能优化：全部中英文关键词判定采用编译期预构 `AhoCorasick` 单遍线性 DFA 扫描产出位图（纳秒级），
//! 仅对极少数动态模式（如 `拔\d{2}`、`建议...拔`）走轻量正则补充，确保组合规则 P50 稳定在 ~25–35 μs。

use crate::ToothCondition;
use aho_corasick::{AhoCorasick, AhoCorasickBuilder};
use regex::Regex;
use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::sync::OnceLock;

pub const ASSERTION_SCHEMA_VERSION: u32 = 1;

/// 仅用于医生签署的检查。用等长 ASCII 空白隔离主诉等章节，保留原文 UTF-8 字节坐标。
/// 患者咨询与治疗计划走各自的解析入口，不使用此过滤器。
pub fn signed_exam_text(text: &str) -> String {
    static SECTION: OnceLock<Regex> = OnceLock::new();
    let section = SECTION.get_or_init(|| {
        Regex::new(concat!(
            r"(?P<report>主诉|(?:患者)?自述|家族史|亲属病史|家属代诉|患者转述|治疗计划|治疗方案|拟行项目)",
            r"|(?:专科检查|口内检查|查体|临床检查|检查所见|检查|初步诊断|明确诊断|诊断|处置记录|治疗经过)\s*[：:】]"
        )).expect("valid signed exam section regex")
    });
    let mut out = text.as_bytes().to_vec();
    let mut hidden = None;
    for m in section.captures_iter(text) {
        let start = m.get(0).unwrap().start();
        if let Some(left) = hidden.take() {
            out[left..start].fill(b' ');
            out[left] = b'\n';
            out[start - 1] = b'\n';
        }
        if m.name("report").is_some() {
            hidden = Some(start);
        }
    }
    if let Some(left) = hidden {
        out[left..].fill(b' ');
        out[left] = b'\n';
    }
    String::from_utf8(out).expect("masked only complete UTF-8 sections")
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum AssertionSubject {
    Patient,
    Other,
    Unknown,
}

impl AssertionSubject {
    pub fn as_str(&self) -> &'static str {
        match self {
            Self::Patient => "PATIENT",
            Self::Other => "OTHER",
            Self::Unknown => "UNKNOWN",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum AssertionPolarity {
    Affirmed,
    Negated,
    Uncertain,
}

impl AssertionPolarity {
    pub fn as_str(&self) -> &'static str {
        match self {
            Self::Affirmed => "AFFIRMED",
            Self::Negated => "NEGATED",
            Self::Uncertain => "UNCERTAIN",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum AssertionTemporality {
    Current,
    Completed,
    Planned,
    Historical,
    Unknown,
}

impl AssertionTemporality {
    pub fn as_str(&self) -> &'static str {
        match self {
            Self::Current => "CURRENT",
            Self::Completed => "COMPLETED",
            Self::Planned => "PLANNED",
            Self::Historical => "HISTORICAL",
            Self::Unknown => "UNKNOWN",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum AssertionIntent {
    Finding,
    Procedure,
    Question,
    ExplicitHealthy,
    Unknown,
}

impl AssertionIntent {
    pub fn as_str(&self) -> &'static str {
        match self {
            Self::Finding => "FINDING",
            Self::Procedure => "PROCEDURE",
            Self::Question => "QUESTION",
            Self::ExplicitHealthy => "EXPLICIT_HEALTHY",
            Self::Unknown => "UNKNOWN",
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct ClinicalAssertion {
    pub fdi_code: Option<String>,
    pub condition: Option<ToothCondition>,
    pub subject: AssertionSubject,
    pub polarity: AssertionPolarity,
    pub temporality: AssertionTemporality,
    pub intent: AssertionIntent,
    pub start_byte: usize,
    pub end_byte: usize,
    pub clause_excerpt: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub conflict_reason: Option<String>,
}

const BIT_OTHER_SUBJECT: u32 = 1 << 0;
const BIT_SELF_SUBJECT: u32 = 1 << 1;
const BIT_QUESTION: u32 = 1 << 2;
const BIT_UNCERTAIN: u32 = 1 << 3;
const BIT_PLANNED: u32 = 1 << 4;
const BIT_NEGATION: u32 = 1 << 5;
const BIT_EXPLICIT_HEALTHY: u32 = 1 << 6;
const BIT_COMPLETED: u32 = 1 << 7;
const BIT_HISTORICAL: u32 = 1 << 8;
const BIT_CURRENT: u32 = 1 << 9;
const BIT_SYMPTOM_ONLY_NEG: u32 = 1 << 10;
const BIT_PLAN_SUGGEST_PREFIX: u32 = 1 << 11;
const BIT_PLAN_ACTION_WORD: u32 = 1 << 12;
const BIT_HYPOTHETICAL: u32 = 1 << 13;

const CBIT_IMPLANT_PROC: u32 = 1 << 0;
const CBIT_IMPLANT_STATE: u32 = 1 << 1;
const CBIT_EXTRACT_PROC: u32 = 1 << 2;
const CBIT_MISSING_STATE: u32 = 1 << 3;
const CBIT_ROOT_CANAL: u32 = 1 << 4;
const CBIT_CROWN: u32 = 1 << 5;
const CBIT_FILLING: u32 = 1 << 6;
const CBIT_IMPACTED: u32 = 1 << 7;
const CBIT_CARIES: u32 = 1 << 8;
const CBIT_PERIO: u32 = 1 << 9;
const CBIT_PAIN_SYMPTOM: u32 = 1 << 10;
const CBIT_WISDOM: u32 = 1 << 11;

struct AssertionMatchers {
    flag_ac: AhoCorasick,
    flag_bits: Vec<u32>,
    cond_ac: AhoCorasick,
    cond_bits: Vec<u32>,
    extract_digit_re: Regex,
}

fn matchers() -> &'static AssertionMatchers {
    static M: OnceLock<AssertionMatchers> = OnceLock::new();
    M.get_or_init(|| {
        let mut f_pats: Vec<&'static str> = Vec::new();
        let mut f_bits: Vec<u32> = Vec::new();
        let mut add_f = |toks: &[&'static str], bit: u32| {
            for &t in toks {
                f_pats.push(t);
                f_bits.push(bit);
            }
        };

        add_f(
            &[
                "我妈妈", "我妈", "母亲", "妈妈", "我爸爸", "我爸", "父亲", "爸爸", "我爱人", "爱人",
                "老公", "老婆", "丈夫", "妻子", "配偶", "我儿子", "儿子", "我女儿", "女儿", "孩子",
                "小孩", "家里老人", "老人", "爷爷", "奶奶", "外公", "外婆", "朋友", "同事", "邻居",
                "家人", "家属", "亲戚", "哥哥", "姐姐", "弟弟", "妹妹", "陪诊", "陪同",
                "舅舅", "舅妈", "姑姑", "姑妈", "叔叔", "伯父", "伯母", "阿姨", "姨妈",
                "表哥", "表姐", "堂哥", "堂姐", "孙子", "孙女", "侄子", "侄女", "外甥",
            ],
            BIT_OTHER_SUBJECT,
        );
        add_f(
            &[
                "我自己", "我本人", "本人", "患者本人", "我这次", "我今天", "我今年", "但是我", "但我",
                "不过我", "而我",
            ],
            BIT_SELF_SUBJECT,
        );
        add_f(
            &[
                "只咨询", "咨询", "问一下", "询问", "打听", "想了解", "了解一下", "多少钱", "怎么收费",
                "贵不贵", "什么价", "报价", "费用", "价格",
            ],
            BIT_QUESTION,
        );
        add_f(
            &[
                "可能", "疑似", "怀疑", "待排除", "待确认", "待拍片", "待查", "待评估", "不确定",
                "大概", "也许", "或许", "是否",
            ],
            BIT_UNCERTAIN,
        );
        add_f(
            &[
                "计划", "拟行", "拟于", "拟拔", "拟种", "拟补", "拟做", "拟戴", "拟治疗", "择期",
                "下周", "下个月", "明天", "后天", "近期", "准备做", "准备拔", "准备种", "准备补",
                "准备戴", "准备行", "准备处理", "打算", "安排", "待拔", "暂缓拔", "治疗方案",
                "要拔", "再拔", "将拔", "将种", "将补", "将做", "将行", "需要做", "需要拔",
                "需要种", "需要补", "需要戴", "需要行", "需要根管", "需要全瓷冠", "需要处理",
                "做冠", "后行",
            ],
            BIT_PLANNED,
        );
        add_f(&["下次", "下回", "届时", "下月", "改日", "将来", "日后", "后续拟", "拟在", "计划于"], BIT_PLANNED);
        add_f(&["如果", "假如", "假设", "要是", "倘若", "若", "能否", "可否", "会怎样", "会如何",
                "是不是", "能不能", "可不可以", "想知道", "吗", "么办"], BIT_HYPOTHETICAL);
        add_f(&["建议", "待"], BIT_PLAN_SUGGEST_PREFIX);
        add_f(
            &["拔除", "拔牙", "拔", "种植", "充填", "补牙", "根管", "戴冠", "全瓷冠", "修复", "处理"],
            BIT_PLAN_ACTION_WORD,
        );
        add_f(
            &[
                "没有", "并未", "尚未", "还没", "还未", "未见", "未发现", "未做过", "未做",
                "不需要拔", "不需要做", "不需拔", "无需再拔", "不再拔", "未予以",
                "未缺失", "未缺牙", "未患", "未发生", "未龋", "未脱落", "未松动", "未充填",
                "未补", "未种植", "未修复", "未根管", "无患龋", "没缺失", "没缺牙",
                "未行", "未曾", "未实施", "未进行", "未接受", "未予", "未完成", "未处理", "不曾",
                "不拔", "不做", "不行根管", "不用拔", "无需拔", "取消拔", "放弃拔", "暂不",
                "没做过", "没补过", "没拔过", "未拔", "没拔", "从未", "排除", "否认", "并非",
                "不是", "无龋", "无蛀牙", "无虫牙", "无缺牙", "无缺失", "无阻生", "无松动",
                "无种植", "无明显龋", "无明显缺失", "无明显异常", "无异常",
            ],
            BIT_NEGATION,
        );
        add_f(
            &[
                "完好", "健康", "正常牙", "形态完整", "位置正常", "号牙正常", "牙位正常", "牙正常",
                "未见异常", "未见明显异常", "无明显异常", "无异常",
            ],
            BIT_EXPLICIT_HEALTHY,
        );
        add_f(
            &[
                "已拔", "拔除完成", "已植入", "已种植", "已完成", "已充填", "已补", "已经补过",
                "补过", "已根管", "做过根管", "已戴", "已行", "术后", "修复完成", "在位",
                "已做根管", "根管治疗完成", "根管已完成", "充填完成", "充填完毕", "已做充填",
            ],
            BIT_COMPLETED,
        );
        add_f(
            &[
                "上次", "既往", "曾经", "以前", "之前", "去年", "前年", "早年", "没做过", "没补过",
                "没拔过", "没有做过", "没有补过", "没有拔过", "没有戴过", "没有种过", "未做过",
                "未补过", "未拔过", "从未",
            ],
            BIT_HISTORICAL,
        );
        add_f(&["这次", "本次", "目前", "今日", "今天"], BIT_CURRENT);
        add_f(
            &["无明显不适", "无不适", "不疼了", "不痛了", "症状缓解", "无明显症状"],
            BIT_SYMPTOM_ONLY_NEG,
        );

        let mut c_pats: Vec<&'static str> = Vec::new();
        let mut c_bits: Vec<u32> = Vec::new();
        let mut add_c = |toks: &[&'static str], bit: u32| {
            for &t in toks {
                c_pats.push(t);
                c_bits.push(bit);
            }
        };

        add_c(
            &[
                "种植一期", "种植二期", "种植手术", "即刻种植", "植入种植", "行种植", "种牙",
                "种植修复", "proc_implant",
            ],
            CBIT_IMPLANT_PROC,
        );
        add_c(&["种植体", "已植入", "已种植", "implant"], CBIT_IMPLANT_STATE);
        add_c(
            &[
                "拔除", "拔牙", "拔智齿", "拔过", "已拔", "未拔", "没拔", "再拔", "拟拔", "待拔",
                "要拔", "拔左上", "拔左下", "拔右上", "拔右下", "extraction", "proc_ext",
            ],
            CBIT_EXTRACT_PROC,
        );
        add_c(&["缺牙", "缺失", "失牙", "游离端缺", "missing", "k08.1"], CBIT_MISSING_STATE);
        add_c(
            &["根管", "牙髓治疗", "抽神经", "rct", "root_canal", "proc_root_canal"],
            CBIT_ROOT_CANAL,
        );
        add_c(
            &[
                "全瓷冠", "牙冠", "戴冠", "做冠", "烤瓷冠", "烤瓷", "贴面", "嵌体", "桥体",
                "crown", "proc_crown", "restoration",
            ],
            CBIT_CROWN,
        );
        add_c(
            &["补牙", "补过", "树脂", "充填", "垫底", "filling", "proc_filling", "composite"],
            CBIT_FILLING,
        );
        add_c(
            &["阻生", "水平阻生", "低位阻生", "萌出不全", "智齿冠周", "impacted"],
            CBIT_IMPACTED,
        );
        add_c(&["智齿"], CBIT_WISDOM);
        add_c(
            &[
                "龋", "蛀牙", "虫牙", "深龋", "中龋", "浅龋", "牙髓炎", "根尖周炎", "冷热敏感",
                "咬合痛", "牙痛", "caries", "k02", "k04",
            ],
            CBIT_CARIES,
        );
        add_c(
            &[
                "牙周炎", "牙周病", "牙周袋", "牙周萎缩", "牙周支持骨", "龈下刮治", "牙槽骨吸收",
                "牙槽骨水平吸收", "牙槽骨垂直吸收", "松动", "牙龈退缩", "牙龈萎缩", "perio", "srp",
                "k05",
            ],
            CBIT_PERIO,
        );
        add_c(&["牙疼", "疼", "肿", "痛", "发炎", "酸软", "不适"], CBIT_PAIN_SYMPTOM);

        AssertionMatchers {
            flag_ac: AhoCorasickBuilder::new()
                .ascii_case_insensitive(true)
                .build(&f_pats)
                .unwrap(),
            flag_bits: f_bits,
            cond_ac: AhoCorasickBuilder::new()
                .ascii_case_insensitive(true)
                .build(&c_pats)
                .unwrap(),
            cond_bits: c_bits,
            extract_digit_re: Regex::new(r"拔\d{2}").unwrap(),
        }
    })
}

// 仅在匹配视图归一化时态词，证据字节范围始终取自原文。
fn aspect_view(s: &str) -> std::borrow::Cow<'_, str> {
    if s.contains("已经") {
        std::borrow::Cow::Owned(s.replace("已经", "已"))
    } else {
        std::borrow::Cow::Borrowed(s)
    }
}

#[inline]
fn scan_flag_bits(m: &AssertionMatchers, s: &str) -> u32 {
    let view = aspect_view(s);
    let s = view.as_ref();
    let mut mask = 0u32;
    for hit in m.flag_ac.find_overlapping_iter(s) {
        mask |= m.flag_bits[hit.pattern().as_usize()];
    }
    if s.starts_with("他说")
        || s.starts_with("她说")
        || s.starts_with("他的")
        || s.starts_with("她的")
        || s.starts_with("他有")
        || s.starts_with("她有")
    {
        mask |= BIT_OTHER_SUBJECT;
    }
    mask
}

#[inline]
fn scan_cond_bits(m: &AssertionMatchers, s: &str) -> u32 {
    let view = aspect_view(s);
    let s = view.as_ref();
    let mut mask = 0u32;
    for hit in m.cond_ac.find_overlapping_iter(s) {
        mask |= m.cond_bits[hit.pattern().as_usize()];
    }
    if (mask & CBIT_EXTRACT_PROC) == 0 && s.contains('拔') && m.extract_digit_re.is_match(s) {
        mask |= CBIT_EXTRACT_PROC;
    }
    mask
}

#[inline]

fn find_non_conj_split(s: &str) -> Option<(usize, usize)> {
    for sep in ["但是", "同时", "不过", "且", "但"] {
        if let Some(pos) = s.find(sep) {
            return Some((pos, pos + sep.len()));
        }
    }
    None
}

fn trim_byte_span(text: &str, start: usize, end: usize) -> (usize, usize) {
    let slice = &text[start..end];
    let trim_chars = |c: char| {
        c.is_whitespace() || matches!(c, '，' | ',' | '、' | '/' | '|' | '：' | ':' | '。' | '！' | '？' | '；' | ';')
    };
    let trimmed_start = slice.trim_start_matches(trim_chars);
    let left_offset = slice.len() - trimmed_start.len();
    let trimmed_both = trimmed_start.trim_end_matches(trim_chars);
    let s = start + left_offset;
    let e = s + trimmed_both.len();
    (s, e)
}

fn classify_segment_semantics(
    seg: &str,
    fmask: u32,
    subject: AssertionSubject,
    is_treatment_plan: bool,
    inherited_temporality: Option<AssertionTemporality>,
) -> Vec<(Option<ToothCondition>, AssertionPolarity, AssertionTemporality, AssertionIntent)> {
    let m = matchers();
    let cmask = scan_cond_bits(m, seg);

    let has_question = (fmask & BIT_QUESTION) != 0;
    let has_uncertain = (fmask & BIT_UNCERTAIN) != 0;
    let has_planned = (fmask & BIT_PLANNED) != 0
        || ((fmask & BIT_PLAN_SUGGEST_PREFIX) != 0 && (fmask & BIT_PLAN_ACTION_WORD) != 0);
    let has_negation = (fmask & BIT_NEGATION) != 0;
    let has_explicit_healthy = (fmask & BIT_EXPLICIT_HEALTHY) != 0;
    let has_completed = (fmask & BIT_COMPLETED) != 0;
    let has_historical = (fmask & BIT_HISTORICAL) != 0;
    let has_current = (fmask & BIT_CURRENT) != 0;
    let is_symptom_only_neg = (fmask & BIT_SYMPTOM_ONLY_NEG) != 0;
    let is_crown_after_rct =
        (cmask & CBIT_ROOT_CANAL) != 0 && (cmask & CBIT_CROWN) != 0 && seg.contains("后");

    // 疑问、假设也可能包含“已拔除”等完成词，不能作为肯定事实。
    if (fmask & BIT_HYPOTHETICAL) != 0 || seg.ends_with(['?', '？']) {
        return vec![(None, AssertionPolarity::Uncertain, AssertionTemporality::Unknown, AssertionIntent::Question)];
    }

    // 1. 纯咨询/问价意图（未携带已完成状态且非明确整牙健康/治疗方案）
    if has_question && !has_completed && !is_treatment_plan && !has_explicit_healthy {
        let has_definite_finding =
            (cmask & (CBIT_CARIES | CBIT_IMPACTED | CBIT_PERIO | CBIT_MISSING_STATE)) != 0;
        if !has_definite_finding
            || seg.contains("咨询")
            || seg.contains("问一下")
            || seg.contains("多少钱")
        {
            return vec![(
                None,
                AssertionPolarity::Uncertain,
                AssertionTemporality::Unknown,
                AssertionIntent::Question,
            )];
        }
    }

    // 2. 提取具体条件候选（区分操作型 PROCEDURE 与 状态型 FINDING）
    let mut cond_intent: Option<(ToothCondition, AssertionIntent)> = None;
    if is_crown_after_rct {
        cond_intent = Some((ToothCondition::Crown, AssertionIntent::Procedure));
    } else if (cmask & CBIT_IMPLANT_STATE) != 0 {
        let intent = if has_completed && !seg.contains("在位") {
            AssertionIntent::Procedure
        } else {
            AssertionIntent::Finding
        };
        cond_intent = Some((ToothCondition::Implant, intent));
    } else if (cmask & CBIT_IMPLANT_PROC) != 0 {
        cond_intent = Some((ToothCondition::Implant, AssertionIntent::Procedure));
    } else if (cmask & CBIT_EXTRACT_PROC) != 0 {
        cond_intent = Some((ToothCondition::Missing, AssertionIntent::Procedure));
    } else if (cmask & CBIT_MISSING_STATE) != 0 {
        cond_intent = Some((ToothCondition::Missing, AssertionIntent::Finding));
    } else if (cmask & CBIT_ROOT_CANAL) != 0 {
        cond_intent = Some((ToothCondition::RootCanal, AssertionIntent::Procedure));
    } else if (cmask & CBIT_CROWN) != 0 {
        cond_intent = Some((ToothCondition::Crown, AssertionIntent::Procedure));
    } else if (cmask & CBIT_FILLING) != 0 {
        cond_intent = Some((ToothCondition::Filling, AssertionIntent::Procedure));
    } else if (cmask & CBIT_IMPACTED) != 0
        || ((cmask & CBIT_WISDOM) != 0 && (cmask & CBIT_PAIN_SYMPTOM) != 0)
    {
        cond_intent = Some((ToothCondition::Impacted, AssertionIntent::Finding));
    } else if (cmask & CBIT_CARIES) != 0 {
        cond_intent = Some((ToothCondition::Caries, AssertionIntent::Finding));
    } else if (cmask & CBIT_PERIO) != 0 {
        cond_intent = Some((ToothCondition::Perio, AssertionIntent::Finding));
    } else if (cmask & CBIT_PAIN_SYMPTOM) != 0 && !is_symptom_only_neg {
        cond_intent = Some((ToothCondition::Suspected, AssertionIntent::Finding));
    }

    // 3. 仅否定主观不适且无任何具体牙病/操作/整牙健康表述（如“现无明显不适”）-> 不输出误导性断言
    if is_symptom_only_neg && cond_intent.is_none() && !has_explicit_healthy {
        return Vec::new();
    }

    // 4. 整牙明确健康断言（可能同时携带具体病灶否定，如“47号牙完好无蛀牙”）
    let mut out = Vec::new();
    if has_explicit_healthy && !is_treatment_plan {
        let temp = if has_historical && !has_current {
            AssertionTemporality::Historical
        } else {
            AssertionTemporality::Current
        };
        out.push((
            Some(ToothCondition::Healthy),
            AssertionPolarity::Affirmed,
            temp,
            AssertionIntent::ExplicitHealthy,
        ));
        if has_negation {
            if let Some((c, intent)) = cond_intent {
                if c != ToothCondition::Healthy && c != ToothCondition::Suspected {
                    out.push((Some(c), AssertionPolarity::Negated, temp, intent));
                }
            }
        }
        return out;
    }

    // 5. 治疗计划与未来动作（优先级高于局部完成词；若同时带否定词则归否定而非计划）
    let effective_planned = is_treatment_plan || (has_planned && !has_negation);
    if effective_planned {
        let polarity = if has_uncertain {
            AssertionPolarity::Uncertain
        } else {
            AssertionPolarity::Affirmed
        };
        let (cond, intent) = match cond_intent {
            Some((c, _)) => (Some(c), AssertionIntent::Procedure),
            None => (None, AssertionIntent::Procedure),
        };
        if cond.is_some() || is_treatment_plan {
            out.push((cond, polarity, AssertionTemporality::Planned, intent));
        }
        return out;
    }

    // 6. 否定断言（局部否定目标条件/操作，绝不推断整牙健康）
    if has_negation {
        let temp = if has_historical && !has_current {
            AssertionTemporality::Historical
        } else if cond_intent.is_none() {
            inherited_temporality.unwrap_or(AssertionTemporality::Current)
        } else {
            AssertionTemporality::Current
        };
        match cond_intent {
            Some((c, intent)) => {
                out.push((Some(c), AssertionPolarity::Negated, temp, intent));
            }
            None => {
                if seg.contains("不是") || seg.contains("并非") || seg.contains("排除") {
                    out.push((None, AssertionPolarity::Negated, temp, AssertionIntent::Finding));
                }
            }
        }
        return out;
    }

    // 7. 不确定断言（疑似/可能）
    if has_uncertain {
        let temp = if has_planned {
            AssertionTemporality::Planned
        } else if has_historical && !has_current {
            AssertionTemporality::Historical
        } else {
            AssertionTemporality::Current
        };
        if let Some((c, intent)) = cond_intent {
            out.push((Some(c), AssertionPolarity::Uncertain, temp, intent));
        }
        return out;
    }

    // 8. 肯定事实/已完成操作
    if let Some((c, intent)) = cond_intent {
        let temp = if has_completed {
            AssertionTemporality::Completed
        } else if has_historical && !has_current {
            AssertionTemporality::Historical
        } else {
            AssertionTemporality::Current
        };
        let _ = subject;
        out.push((Some(c), AssertionPolarity::Affirmed, temp, intent));
    }

    out
}

fn is_intra_doc_legal_evolution(prev: &ClinicalAssertion, next: &ClinicalAssertion) -> bool {
    if prev.temporality == AssertionTemporality::Historical
        && matches!(next.temporality, AssertionTemporality::Current | AssertionTemporality::Completed)
    {
        return true;
    }
    let (Some(p_cond), Some(n_cond)) = (prev.condition, next.condition) else {
        return true;
    };
    if p_cond == n_cond {
        return true;
    }
    if next.temporality == AssertionTemporality::Completed {
        return matches!(
            (p_cond, n_cond),
            (ToothCondition::Caries, ToothCondition::Filling | ToothCondition::RootCanal | ToothCondition::Crown)
                | (ToothCondition::Filling, ToothCondition::RootCanal | ToothCondition::Crown)
                | (ToothCondition::RootCanal, ToothCondition::Crown)
                | (ToothCondition::Missing, ToothCondition::Implant)
                | (ToothCondition::Impacted, ToothCondition::Missing)
        );
    }
    false
}

/// 对整段文本执行四阶段断言提取（强分句 → 弱分句主语识别 → 牙位范围绑定 → 动作/极性/时态/冲突检测）
pub fn extract_clinical_assertions(
    text: &str,
    raw_hits: &[(usize, usize, String)],
    is_treatment_plan: bool,
) -> (Vec<ClinicalAssertion>, Vec<Option<ToothCondition>>) {
    let mut assertions: Vec<ClinicalAssertion> = Vec::new();
    let mut hit_conditions: Vec<Option<ToothCondition>> = vec![None; raw_hits.len()];
    if text.is_empty() {
        return (assertions, hit_conditions);
    }

    let m = matchers();

    // 1. 强分句
    let mut sentences: Vec<(usize, usize)> = Vec::new();
    let mut s_start = 0usize;
    for (idx, ch) in text.char_indices() {
        if matches!(ch, '。' | '！' | '？' | '；' | ';' | '\n' | '!' | '?') {
            if idx > s_start {
                sentences.push((s_start, idx));
            }
            s_start = idx + ch.len_utf8();
        }
    }
    if s_start < text.len() {
        sentences.push((s_start, text.len()));
    }

    for (sent_s, sent_e) in sentences {
        let mut sub_clauses: Vec<(usize, usize)> = Vec::new();
        let mut sub_s = sent_s;
        for (rel_idx, ch) in text[sent_s..sent_e].char_indices() {
            // 转折后的谓词单独判断极性，未重新指定牙位时沿用前一组。
            if ch == '但' && rel_idx > 0 && !text[sent_s..sent_s + rel_idx].ends_with('不') {
                let split = sent_s + rel_idx;
                if sub_s < split {
                    sub_clauses.push((sub_s, split));
                }
                sub_s = split;
            } else if matches!(ch, '，' | ',' | '/' | '|') {
                let abs_idx = sent_s + rel_idx;
                if abs_idx > sub_s {
                    sub_clauses.push((sub_s, abs_idx));
                }
                sub_s = abs_idx + ch.len_utf8();
            }
        }
        if sub_s < sent_e {
            sub_clauses.push((sub_s, sent_e));
        }

        let mut active_subject = AssertionSubject::Patient;
        let mut last_patient_fdi: Vec<String> = Vec::new();
        let mut last_temporality: Option<AssertionTemporality> = None;

        for (cl_s, cl_e) in sub_clauses {
            let (tr_s, tr_e) = trim_byte_span(text, cl_s, cl_e);
            if tr_s >= tr_e {
                continue;
            }
            let sub_text = &text[tr_s..tr_e];
            // 分句时已剥去标点，最后一个分句仍须知道是否为问句。
            let question = cl_e == sent_e && text[sent_e..].starts_with(['?', '？']);
            let sub_fmask = scan_flag_bits(m, sub_text)
                | if question { BIT_HYPOTHETICAL } else { 0 };

            // Stage B：先判主语与转折
            let explicit_self = sub_text.strip_prefix('我').is_some_and(|rest| {
                rest.starts_with("的") || rest.starts_with(|c: char| c.is_ascii_digit())
            });
            if (sub_fmask & BIT_OTHER_SUBJECT) != 0 {
                active_subject = AssertionSubject::Other;
                last_patient_fdi.clear();
                last_temporality = None;
            } else if explicit_self || (sub_fmask & BIT_SELF_SUBJECT) != 0 {
                active_subject = AssertionSubject::Patient;
            }

            // Stage C：收集本子句内牙位
            let clause_hit_indices: Vec<usize> = raw_hits
                .iter()
                .enumerate()
                .filter(|(_, (hs, he, _))| *hs >= cl_s && *he <= cl_e)
                .map(|(idx, _)| idx)
                .collect();

            if clause_hit_indices.is_empty() {
                let sem_list = classify_segment_semantics(
                    sub_text,
                    sub_fmask,
                    active_subject,
                    is_treatment_plan,
                    last_temporality,
                );
                for (cond, pol, temp, intent) in sem_list {
                    let attach_prev = active_subject == AssertionSubject::Patient
                        && !last_patient_fdi.is_empty()
                        && cond.is_some()
                        && !matches!(intent, AssertionIntent::Question);
                    if attach_prev {
                        for fdi in &last_patient_fdi {
                            assertions.push(ClinicalAssertion {
                                fdi_code: Some(fdi.clone()),
                                condition: cond,
                                subject: active_subject,
                                polarity: pol,
                                temporality: temp,
                                intent,
                                start_byte: tr_s,
                                end_byte: tr_e,
                                clause_excerpt: sub_text.to_string(),
                                conflict_reason: None,
                            });
                        }
                    } else if cond.is_some()
                        || matches!(pol, AssertionPolarity::Negated)
                        || (intent == AssertionIntent::Question && scan_cond_bits(m, sub_text) != 0)
                    {
                        assertions.push(ClinicalAssertion {
                            fdi_code: None,
                            condition: cond,
                            subject: active_subject,
                            polarity: pol,
                            temporality: temp,
                            intent,
                            start_byte: tr_s,
                            end_byte: tr_e,
                            clause_excerpt: sub_text.to_string(),
                            conflict_reason: None,
                        });
                    }
                    if temp != AssertionTemporality::Unknown {
                        last_temporality = Some(temp);
                    }
                }
                continue;
            }

            // 按并列谓语分组
            let mut groups: Vec<(Vec<usize>, usize, usize)> = Vec::new();
            let mut g_idx = 0usize;
            while g_idx < clause_hit_indices.len() {
                let first_h = clause_hit_indices[g_idx];
                let seg_start = if g_idx == 0 {
                    cl_s
                } else {
                    let prev_end = raw_hits[clause_hit_indices[g_idx - 1]].1;
                    let between = &text[prev_end..raw_hits[first_h].0];
                    if let Some((_, sep_e)) = find_non_conj_split(between) {
                        prev_end + sep_e
                    } else {
                        raw_hits[first_h].0
                    }
                };

                let mut member_indices = vec![first_h];
                let mut cur = g_idx;
                while cur + 1 < clause_hit_indices.len() {
                    let h_cur = clause_hit_indices[cur];
                    let h_next = clause_hit_indices[cur + 1];
                    let between = text[raw_hits[h_cur].1..raw_hits[h_next].0].trim();
                    let is_conj = between.is_empty()
                        || matches!(
                            between,
                            "、" | "和" | "与" | "及" | "以及" | "号牙、" | "号、" | "牙、" | "号牙和" | "号和"
                        );
                    if is_conj {
                        member_indices.push(h_next);
                        cur += 1;
                    } else {
                        break;
                    }
                }

                let seg_end = if cur + 1 < clause_hit_indices.len() {
                    let next_start = raw_hits[clause_hit_indices[cur + 1]].0;
                    let slice = &text[raw_hits[*member_indices.last().unwrap()].1..next_start];
                    let mut trim_end = next_start;
                    if let Some((sep_s, _)) = find_non_conj_split(slice) {
                        trim_end = raw_hits[*member_indices.last().unwrap()].1 + sep_s;
                    } else {
                        for prefix in ["左上", "左下", "右上", "右下", "邻牙", "对颌"] {
                            if let Some(rel) = slice.rfind(prefix) {
                                let abs = raw_hits[*member_indices.last().unwrap()].1 + rel;
                                let gap = text[abs + prefix.len()..next_start].trim();
                                if gap.is_empty() || gap == "牙位" || gap == "号" {
                                    trim_end = abs;
                                    break;
                                }
                            }
                        }
                    }
                    trim_end
                } else {
                    cl_e
                };

                groups.push((member_indices, seg_start, seg_end));
                g_idx = cur + 1;
            }

            let single_group = groups.len() == 1;
            for (members, seg_s, seg_e) in groups {
                let (s_byte, e_byte) = if single_group {
                    (tr_s, tr_e)
                } else {
                    trim_byte_span(text, seg_s, seg_e)
                };
                let seg_text = if s_byte < e_byte { &text[s_byte..e_byte] } else { "" };
                let seg_fmask = if single_group {
                    sub_fmask
                } else {
                    scan_flag_bits(m, seg_text) | if question { BIT_HYPOTHETICAL } else { 0 }
                };

                let seg_subject = if (seg_fmask & BIT_OTHER_SUBJECT) != 0 {
                    AssertionSubject::Other
                } else if (seg_fmask & BIT_SELF_SUBJECT) != 0 {
                    AssertionSubject::Patient
                } else {
                    active_subject
                };

                let sem_list = classify_segment_semantics(
                    seg_text,
                    seg_fmask,
                    seg_subject,
                    is_treatment_plan,
                    last_temporality,
                );

                let mut group_fdis: Vec<String> = Vec::new();
                for &h_idx in &members {
                    let fdi = raw_hits[h_idx].2.clone();
                    if !group_fdis.contains(&fdi) {
                        group_fdis.push(fdi);
                    }
                }

                if sem_list.is_empty() {
                    for &h_idx in &members {
                        let fdi = raw_hits[h_idx].2.clone();
                        assertions.push(ClinicalAssertion {
                            fdi_code: Some(fdi),
                            condition: None,
                            subject: seg_subject,
                            polarity: AssertionPolarity::Uncertain,
                            temporality: AssertionTemporality::Unknown,
                            intent: AssertionIntent::Unknown,
                            start_byte: s_byte,
                            end_byte: e_byte,
                            clause_excerpt: seg_text.to_string(),
                            conflict_reason: None,
                        });
                    }
                } else {
                    for &(cond, pol, temp, intent) in &sem_list {
                        for &h_idx in &members {
                            let fdi = raw_hits[h_idx].2.clone();
                            if hit_conditions[h_idx].is_none() && cond.is_some() {
                                hit_conditions[h_idx] = cond;
                            }
                            assertions.push(ClinicalAssertion {
                                fdi_code: Some(fdi),
                                condition: cond,
                                subject: seg_subject,
                                polarity: pol,
                                temporality: temp,
                                intent,
                                start_byte: s_byte,
                                end_byte: e_byte,
                                clause_excerpt: seg_text.to_string(),
                                conflict_reason: None,
                            });
                        }
                        if temp != AssertionTemporality::Unknown {
                            last_temporality = Some(temp);
                        }
                    }
                }

                if seg_subject == AssertionSubject::Patient {
                    last_patient_fdi = group_fdis;
                }
            }
        }
    }

    mark_same_tooth_conflicts(&mut assertions);

    (assertions, hit_conditions)
}

fn mark_same_tooth_conflicts(assertions: &mut [ClinicalAssertion]) {
    let mut active_indices_by_fdi: HashMap<String, Vec<usize>> = HashMap::new();
    for (idx, a) in assertions.iter().enumerate() {
        if a.subject != AssertionSubject::Patient || a.polarity != AssertionPolarity::Affirmed {
            continue;
        }
        if !matches!(a.temporality, AssertionTemporality::Current | AssertionTemporality::Completed) {
            continue;
        }
        if !matches!(a.intent, AssertionIntent::Finding | AssertionIntent::Procedure | AssertionIntent::ExplicitHealthy) {
            continue;
        }
        let Some(fdi) = &a.fdi_code else {
            continue;
        };
        if a.condition.is_none() {
            continue;
        }
        active_indices_by_fdi.entry(fdi.clone()).or_default().push(idx);
    }

    for (fdi, indices) in active_indices_by_fdi {
        if indices.len() < 2 {
            continue;
        }
        let mut conflict_msg: Option<String> = None;
        for w in indices.windows(2) {
            let prev = &assertions[w[0]];
            let next = &assertions[w[1]];
            if !is_intra_doc_legal_evolution(prev, next) {
                conflict_msg = Some(format!(
                    "牙位 {} 同文存在互斥现症描述（{:?} 与 {:?}）且无明确先后演进关系",
                    fdi, prev.condition, next.condition
                ));
                break;
            }
        }
        if let Some(msg) = conflict_msg {
            for idx in indices {
                assertions[idx].conflict_reason = Some(msg.clone());
            }
        }
    }
}

/// 供 `dental-guard` 调用的严格单句事实解析：仅在存在明确患者肯定现症/整牙健康时返回 `Some(cond)`，绝不自动补 `HEALTHY`。
pub fn resolve_fact_condition_from_text(
    text: &str,
    standard_code: Option<&str>,
    event_type: Option<&str>,
    is_treatment_plan: bool,
) -> (Option<ToothCondition>, bool) {
    let code_up = standard_code.unwrap_or("").trim().to_ascii_uppercase();
    let et_up = event_type.unwrap_or("").trim().to_ascii_uppercase();

    if is_treatment_plan || code_up.starts_with("PLAN_") || et_up == "TREATMENT_PLAN" {
        return (None, true);
    }

    for prefix in ["XRAY3D_", "DX_", "RESTORED_"] {
        if let Some(rest) = code_up.strip_prefix(prefix) {
            if let Some(cond) = ToothCondition::from_str_opt(rest) {
                return (Some(cond), false);
            }
        }
    }
    if matches!(
        code_up.as_str(),
        "IMPLANT" | "PROC_IMPLANT" | "PROC_IMPLANT_PLACEMENT" | "PROC_IMPLANT_STAGE1"
    ) {
        return (Some(ToothCondition::Implant), false);
    }
    if matches!(code_up.as_str(), "K08.1" | "PROC_EXT" | "PROC_EXT_IMPACTED" | "PROC_EXTRACTION") {
        return (Some(ToothCondition::Missing), false);
    }
    if matches!(code_up.as_str(), "PROC_FILLING" | "PROC_COMPOSITE_FILLING") {
        return (Some(ToothCondition::Filling), false);
    }
    if matches!(code_up.as_str(), "PROC_ROOT_CANAL") {
        return (Some(ToothCondition::RootCanal), false);
    }
    if matches!(code_up.as_str(), "PROC_CROWN" | "PROC_ALL_CERAMIC_CROWN") {
        return (Some(ToothCondition::Crown), false);
    }
    if code_up.starts_with("K02") || code_up.starts_with("K04") {
        return (Some(ToothCondition::Caries), false);
    }
    if code_up.starts_with("K05") {
        return (Some(ToothCondition::Perio), false);
    }

    if text.trim().is_empty() {
        return (None, false);
    }

    let (assertions, _) = extract_clinical_assertions(text, &[], false);
    if assertions.is_empty() {
        return (None, false);
    }

    let mut has_planned = false;
    let mut qualified: Vec<&ClinicalAssertion> = Vec::new();
    for a in &assertions {
        if a.subject != AssertionSubject::Patient || a.polarity != AssertionPolarity::Affirmed {
            continue;
        }
        if a.conflict_reason.is_some() {
            continue;
        }
        if a.temporality == AssertionTemporality::Planned {
            has_planned = true;
            continue;
        }
        if matches!(a.temporality, AssertionTemporality::Current | AssertionTemporality::Completed)
            && matches!(
                a.intent,
                AssertionIntent::Finding | AssertionIntent::Procedure | AssertionIntent::ExplicitHealthy
            )
            && a.condition.is_some()
        {
            qualified.push(a);
        }
    }

    if qualified.is_empty() {
        return (None, has_planned);
    }

    for w in qualified.windows(2) {
        if !is_intra_doc_legal_evolution(w[0], w[1]) {
            return (None, false);
        }
    }

    if let Some(comp) = qualified
        .iter()
        .rev()
        .find(|a| a.temporality == AssertionTemporality::Completed)
    {
        return (comp.condition, false);
    }
    (qualified.last().and_then(|a| a.condition), false)
}
