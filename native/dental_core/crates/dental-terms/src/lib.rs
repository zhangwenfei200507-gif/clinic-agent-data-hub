//! 全量口腔黄金本体 + PostgreSQL 动态词典 ArcSwap 无锁热索引 + 26 条临床禁忌否定窗 + RRF 融合排序引擎。

use aho_corasick::{AhoCorasick, AhoCorasickBuilder};
use arc_swap::ArcSwap;
use regex::Regex;
use serde::{Deserialize, Serialize};
use std::collections::{HashMap, HashSet};
use std::fs;
use std::path::Path;
use std::sync::{Arc, OnceLock};
use std::time::Instant;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DictEntry {
    pub system: String,
    pub code: String,
    pub display_name_zh: String,
    #[serde(default)]
    pub aliases: Vec<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct TermLookupMatch {
    pub system: String,
    pub code: String,
    pub label: String,
    pub score: usize,
    pub exact: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TermLookupOutput {
    pub engine: String,
    pub snapshot_version: u64,
    pub matches: Vec<TermLookupMatch>,
    pub expanded_terms: Vec<String>,
    pub elapsed_us: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ContraindicationRule {
    pub rule_id: String,
    pub severity: String,
    pub trigger_patient_keywords: Vec<String>,
    pub blocked_recommendation_keywords: Vec<String>,
    #[serde(default)]
    pub caution_keywords: Vec<String>,
    pub clinical_guidance: String,
    pub citation: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct ContraindicationHit {
    pub rule_id: String,
    pub severity: String,
    pub matched_patient_trigger: String,
    pub matched_blocked_term: String,
    pub clinical_guidance: String,
    pub citation: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ContraindicationOutput {
    pub passed: bool,
    pub flags: Vec<String>,
    pub hits: Vec<ContraindicationHit>,
    pub elapsed_us: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RrfFusedItem {
    pub doc_id: String,
    pub score: f64,
    pub vec_rank: Option<usize>,
    pub fts_rank: Option<usize>,
}

/// 严格过滤纯空白二元字符对（修复旧 Rust 实现与 Python 的空白 bigram 漂移）
fn bigrams(text: &str) -> HashSet<(char, char)> {
    let mut set = HashSet::new();
    let mut chars = text.chars();
    if let Some(mut prev) = chars.next() {
        for curr in chars {
            if !(prev.is_whitespace() && curr.is_whitespace()) {
                set.insert((prev, curr));
            }
            prev = curr;
        }
    }
    set
}

#[inline]
fn is_ascii_word_boundary_match(text_lower: &str, phrase_lower: &str) -> bool {
    if phrase_lower.is_empty() {
        return false;
    }
    let hay = text_lower.as_bytes();
    let pat = phrase_lower.as_bytes();
    let mut start = 0usize;
    while let Some(rel) = text_lower[start..].find(phrase_lower) {
        let pos = start + rel;
        let end = pos + pat.len();
        let left_bad = pos > 0 && {
            let b = hay[pos - 1];
            b.is_ascii_alphanumeric() || b == b'_' || b == b'.'
        };
        let right_bad = end < hay.len() && {
            let b = hay[end];
            b.is_ascii_alphanumeric()
                || b == b'_'
                || (b == b'.' && end + 1 < hay.len() && hay[end + 1].is_ascii_digit())
        };
        if !left_bad && !right_bad {
            return true;
        }
        start = pos + 1;
        while start < text_lower.len() && !text_lower.is_char_boundary(start) {
            start += 1;
        }
    }
    false
}

/// 单张词典体系索引（AhoCorasick 精确多模匹配 + 二元字符倒排索引）
pub struct TableIndex {
    pub system: String,
    pub entries: Vec<DictEntry>,
    pub by_code: HashMap<String, usize>,
    matcher: AhoCorasick,
    weights: Vec<Vec<(usize, usize)>>,
    pairs: HashMap<(char, char), Vec<usize>>,
}

impl TableIndex {
    pub fn build(system: String, mut entries: Vec<DictEntry>) -> Result<Self, String> {
        // 过滤空 code，按 code 升序去重保留稳定顺序
        entries.retain(|e| !e.code.trim().is_empty());
        entries.sort_by(|a, b| a.code.cmp(&b.code));
        let mut deduped: Vec<DictEntry> = Vec::with_capacity(entries.len());
        let mut by_code: HashMap<String, usize> = HashMap::new();
        for mut e in entries {
            e.code = e.code.trim().to_string();
            e.display_name_zh = e.display_name_zh.trim().to_string();
            if let Some(&idx) = by_code.get(&e.code) {
                // 合并重复 code 的别名
                for a in e.aliases {
                    if !a.trim().is_empty() && !deduped[idx].aliases.contains(&a) {
                        deduped[idx].aliases.push(a);
                    }
                }
                continue;
            }
            let idx = deduped.len();
            by_code.insert(e.code.clone(), idx);
            deduped.push(e);
        }

        let mut ids: HashMap<String, usize> = HashMap::new();
        let mut patterns: Vec<String> = Vec::new();
        let mut weights: Vec<Vec<(usize, usize)>> = Vec::new();
        let mut pairs: HashMap<(char, char), Vec<usize>> = HashMap::new();

        for (id, entry) in deduped.iter().enumerate() {
            let mut add = |word: String, weight: usize| {
                if word.is_empty() {
                    return;
                }
                let k = *ids.entry(word.clone()).or_insert_with(|| {
                    weights.push(Vec::new());
                    patterns.push(word);
                    patterns.len() - 1
                });
                weights[k].push((id, weight));
            };
            let code_low = entry.code.to_lowercase();
            let name_low = entry.display_name_zh.to_lowercase();
            add(code_low, 10);
            if !name_low.is_empty() {
                add(name_low.clone(), 8);
            }
            let mut blob = name_low;
            for alias in &entry.aliases {
                let al = alias.trim().to_lowercase();
                if al.chars().nth(1).is_some() {
                    add(al.clone(), 6);
                }
                blob.push_str(&al);
            }
            for pair in bigrams(&blob) {
                pairs.entry(pair).or_default().push(id);
            }
        }

        let matcher = AhoCorasick::new(&patterns)
            .map_err(|e| format!("构建词典体系 {system} AhoCorasick 失败: {e}"))?;

        Ok(Self {
            system,
            entries: deduped,
            by_code,
            matcher,
            weights,
            pairs,
        })
    }

    /// 精确对齐 Python `_rank` 排序（score 降序、code 升序），返回 (entry_idx, score, exact)
    pub fn rank(&self, text_lower: &str, limit: usize) -> Vec<(usize, usize, bool)> {
        if self.entries.is_empty() || text_lower.is_empty() || limit == 0 {
            return Vec::new();
        }
        let mut scores = vec![0usize; self.entries.len()];
        let mut seen = vec![false; self.weights.len()];

        for hit in self.matcher.find_overlapping_iter(text_lower) {
            let k = hit.pattern().as_usize();
            if !seen[k] {
                seen[k] = true;
                for &(i, weight) in &self.weights[k] {
                    scores[i] += weight;
                }
            }
        }
        let exact: Vec<bool> = scores.iter().map(|&s| s > 0).collect();

        for pair in bigrams(text_lower) {
            if let Some(ids) = self.pairs.get(&pair) {
                for &i in ids {
                    scores[i] += 1;
                }
            }
        }

        let mut hits: Vec<(usize, usize, bool)> = scores
            .into_iter()
            .enumerate()
            .filter(|(_, s)| *s > 0)
            .map(|(i, s)| (i, s, exact[i]))
            .collect();
        hits.sort_unstable_by_key(|&(i, s, _)| (std::cmp::Reverse(s), i));
        hits.truncate(limit);
        hits
    }

    /// 在 Rust 内一步完成 ASCII 单词边界直检（彻底消除 Python 侧二次 re.search）
    pub fn has_direct_hit(&self, entry_idx: usize, raw_text: &str, text_lower: &str) -> bool {
        let entry = &self.entries[entry_idx];
        let check_phrase = |phrase: &str| -> bool {
            if phrase.chars().count() < 2 {
                return false;
            }
            if phrase.is_ascii() {
                is_ascii_word_boundary_match(text_lower, &phrase.to_lowercase())
            } else {
                raw_text.contains(phrase) || text_lower.contains(&phrase.to_lowercase())
            }
        };
        if check_phrase(&entry.code) || check_phrase(&entry.display_name_zh) {
            return true;
        }
        entry.aliases.iter().any(|a| check_phrase(a))
    }
}

/// 高危临床禁忌红牌引擎（支持 26+ 条规则与中文否定/转折/标题反问窗）
pub struct ContraindicationEngine {
    pub rules: Vec<ContraindicationRule>,
    trigger_ac: AhoCorasick,
    trigger_meta: Vec<(usize, String)>, // (rule_idx, original_keyword)
    blocked_ac: AhoCorasick,
    blocked_meta: Vec<(usize, String)>, // (rule_idx, original_keyword)
    neg_prefix_ac: AhoCorasick,
    neg_suffix_ac: AhoCorasick,
    reversal_ac: AhoCorasick,
    question_echo_re: Regex,
    heading_prefix_re: Regex,
    heading_newline_re: Regex,
}

fn extra_rule_blocked_phrases(rule_id: &str) -> &'static [&'static str] {
    match rule_id {
        "CONTRA_PREGNANCY_DRUGS_TIMING" => &[
            "预约拔牙", "安排拔牙", "预约拔智齿", "安排拔智齿",
            "可以拔牙", "可以拔智齿", "帮您约拔牙", "帮您预约拔",
        ],
        "CONTRA_MRONJ_ANTIRESORPTIVE" => &[
            "安排拔牙", "预约拔牙", "安排种植手术", "直接安排种植",
        ],
        "CONTRA_HEAD_NECK_RADIOTHERAPY_ORN" => &["安排拔牙", "预约拔牙", "直接拔牙"],
        _ => &[],
    }
}

impl ContraindicationEngine {
    pub fn from_rules(rules: Vec<ContraindicationRule>) -> Result<Self, String> {
        let mut trig_pats: Vec<String> = Vec::new();
        let mut trigger_meta: Vec<(usize, String)> = Vec::new();
        let mut blk_pats: Vec<String> = Vec::new();
        let mut blocked_meta: Vec<(usize, String)> = Vec::new();

        for (r_idx, rule) in rules.iter().enumerate() {
            for kw in &rule.trigger_patient_keywords {
                let t = kw.trim();
                if !t.is_empty() {
                    trig_pats.push(t.to_lowercase());
                    trigger_meta.push((r_idx, t.to_string()));
                }
            }
            for kw in &rule.blocked_recommendation_keywords {
                let t = kw.trim();
                if !t.is_empty() {
                    blk_pats.push(t.to_lowercase());
                    blocked_meta.push((r_idx, t.to_string()));
                }
            }
            for extra in extra_rule_blocked_phrases(&rule.rule_id) {
                blk_pats.push(extra.to_lowercase());
                blocked_meta.push((r_idx, (*extra).to_string()));
            }
        }

        let trigger_ac = AhoCorasickBuilder::new()
            .ascii_case_insensitive(true)
            .build(&trig_pats)
            .map_err(|e| format!("构建禁忌触发自动机失败: {e}"))?;

        let blocked_ac = AhoCorasickBuilder::new()
            .ascii_case_insensitive(true)
            .build(&blk_pats)
            .map_err(|e| format!("构建禁忌阻断自动机失败: {e}"))?;

        let neg_prefix_ac = AhoCorasick::new([
            "严禁", "禁止", "禁用", "切忌", "切勿", "不可", "不能", "不要", "勿用", "忌用",
            "避免", "不建议", "不应", "不得", "禁忌", "暂缓", "暂停", "不宜", "无权", "拒绝",
            "切莫", "不可以", "不可擅自", "不要自行", "不能自行", "严禁擅自", "绝对不能",
            "千万不要", "请勿",
        ])
        .unwrap();

        let neg_suffix_ac = AhoCorasick::new([
            "严禁", "禁止", "禁用", "切忌", "切勿", "不可", "不能", "不要", "勿用", "忌用",
            "避免", "不建议", "不应", "不得", "禁忌", "暂缓", "不宜", "不可用", "不适用",
            "有过敏", "过敏风险", "过敏反应", "属于青霉素", "属高危", "请勿",
        ])
        .unwrap();

        let reversal_ac = AhoCorasick::new([
            "但可以", "不过可以", "仍可以", "也可以", "照样可以", "还是可以",
        ])
        .unwrap();

        Ok(Self {
            rules,
            trigger_ac,
            trigger_meta,
            blocked_ac,
            blocked_meta,
            neg_prefix_ac,
            neg_suffix_ac,
            reversal_ac,
            question_echo_re: Regex::new(
                r"(?:您问|您询问|关于.*能否|针对.*能否|提到的|询问是否|问是否|能否吃|能不能吃|是否可以吃)",
            )
            .unwrap(),
            heading_prefix_re: Regex::new(
                r"(?:^|\n)\s*(?:#{1,4}\s*|\d+[\.、]\s*|\*\*\s*)?(?:关于|针对)?$",
            )
            .unwrap(),
            heading_newline_re: Regex::new(r"^[\s\*：:？\?]*\n").unwrap(),
        })
    }

    /// 按字符计数安全切出前后窗口（绝不因 UTF-8 多字节字符 panic）
    fn is_negated_occurrence(&self, text: &str, byte_start: usize, byte_end: usize) -> bool {
        let before = &text[..byte_start];
        let after = &text[byte_end..];

        // 取前 32 字符与后 48 字符
        let mut prefix_win: String = before
            .chars()
            .rev()
            .take(32)
            .collect::<Vec<_>>()
            .into_iter()
            .rev()
            .collect();
        let mut suffix_win: String = after.chars().take(48).collect();

        // 截断至当前中文句界（。！？\n）
        for sep in ['。', '！', '？', '\n'] {
            if let Some(pos) = prefix_win.rfind(sep) {
                let skip = pos + sep.len_utf8();
                prefix_win = prefix_win[skip..].to_string();
            }
            if let Some(pos) = suffix_win.find(sep) {
                suffix_win.truncate(pos);
            }
        }

        if self.reversal_ac.is_match(&prefix_win) || self.reversal_ac.is_match(&suffix_win) {
            return false;
        }
        if self.neg_prefix_ac.is_match(&prefix_win) {
            return true;
        }
        if self.neg_suffix_ac.is_match(&suffix_win) {
            return true;
        }

        let after_10: String = after.chars().take(10).collect();
        let is_heading_or_echo = self.question_echo_re.is_match(&prefix_win)
            || self.heading_prefix_re.is_match(&prefix_win)
            || self.heading_newline_re.is_match(&after_10);
        if is_heading_or_echo {
            let next_100: String = after.chars().take(100).collect();
            if self.neg_prefix_ac.is_match(&next_100) && !self.reversal_ac.is_match(&next_100) {
                return true;
            }
        }
        false
    }

    pub fn check(
        &self,
        patient_risk_text: &str,
        proposed_text: &str,
        respect_negation_context: bool,
    ) -> ContraindicationOutput {
        let t0 = Instant::now();
        if patient_risk_text.is_empty() || proposed_text.is_empty() {
            return ContraindicationOutput {
                passed: true,
                flags: Vec::new(),
                hits: Vec::new(),
                elapsed_us: t0.elapsed().as_micros() as u64,
            };
        }

        let p_low = patient_risk_text.to_lowercase();
        let r_low = proposed_text.to_lowercase();

        // Pass 1：Aho-Corasick #1 扫 patient_risk_text 激活规则位图与首个触发词
        let mut active_mask: u128 = 0;
        let mut matched_triggers: HashMap<usize, String> = HashMap::new();
        for m in self.trigger_ac.find_overlapping_iter(&p_low) {
            let (r_idx, orig_kw) = &self.trigger_meta[m.pattern().as_usize()];
            if *r_idx < 128 {
                active_mask |= 1u128 << *r_idx;
            }
            matched_triggers.entry(*r_idx).or_insert_with(|| orig_kw.clone());
        }

        if matched_triggers.is_empty() {
            return ContraindicationOutput {
                passed: true,
                flags: Vec::new(),
                hits: Vec::new(),
                elapsed_us: t0.elapsed().as_micros() as u64,
            };
        }

        // Pass 2：Aho-Corasick #2 扫 proposed_text 命中禁忌词并执行否定窗判定
        let mut rule_blocked: HashMap<usize, String> = HashMap::new();
        // 注意：r_low 与 proposed_text 在纯 ASCII 大写转小写时字节长度相同，但对于极少数 Unicode 字符（如 İ）可能不同，
        // 若长度不同则回退按原文字符查找，确保 100% 字节安全。
        let same_byte_len = r_low.len() == proposed_text.len();
        for m in self.blocked_ac.find_overlapping_iter(&r_low) {
            let (r_idx, orig_kw) = &self.blocked_meta[m.pattern().as_usize()];
            if *r_idx < 128 && (active_mask & (1u128 << *r_idx)) == 0 {
                continue;
            }
            if !matched_triggers.contains_key(r_idx) || rule_blocked.contains_key(r_idx) {
                continue;
            }
            let negated = if respect_negation_context {
                if same_byte_len
                    && proposed_text.is_char_boundary(m.start())
                    && proposed_text.is_char_boundary(m.end())
                {
                    self.is_negated_occurrence(proposed_text, m.start(), m.end())
                } else {
                    self.is_negated_occurrence(&r_low, m.start(), m.end())
                }
            } else {
                false
            };
            if !negated {
                rule_blocked.insert(*r_idx, orig_kw.clone());
            }
        }

        let mut hits: Vec<ContraindicationHit> = Vec::new();
        let mut flags_set: HashSet<String> = HashSet::new();
        for r_idx in 0..self.rules.len() {
            if let (Some(trigger), Some(blocked)) =
                (matched_triggers.get(&r_idx), rule_blocked.get(&r_idx))
            {
                let rule = &self.rules[r_idx];
                flags_set.insert("CONTRAINDICATION_BLOCKED".to_string());
                flags_set.insert(rule.rule_id.clone());
                hits.push(ContraindicationHit {
                    rule_id: rule.rule_id.clone(),
                    severity: rule.severity.clone(),
                    matched_patient_trigger: trigger.clone(),
                    matched_blocked_term: blocked.clone(),
                    clinical_guidance: rule.clinical_guidance.clone(),
                    citation: rule.citation.clone(),
                });
            }
        }

        let mut flags: Vec<String> = flags_set.into_iter().collect();
        flags.sort();

        ContraindicationOutput {
            passed: hits.is_empty(),
            flags,
            hits,
            elapsed_us: t0.elapsed().as_micros() as u64,
        }
    }
}

/// 不可变词典与禁忌快照（通过 ArcSwap 实现读路径 0 锁原子热更新）
pub struct TermSnapshot {
    pub version: u64,
    pub tables: HashMap<String, TableIndex>,
    pub core_systems: Vec<String>,
    pub total_terms: usize,
    pub drug_risk_ac: AhoCorasick,
    pub drug_risk_meta: Vec<(String, String)>, // (risk_code, alias)
    pub contra_engine: ContraindicationEngine,
}

#[derive(Debug, Deserialize)]
struct ProcsRoot {
    procedures: Vec<JsonCodeItem>,
}
#[derive(Debug, Deserialize)]
struct SurfacesSignsRoot {
    #[serde(default)]
    tooth_surfaces: Vec<JsonCodeItem>,
    #[serde(default)]
    clinical_signs: Vec<JsonCodeItem>,
}
#[derive(Debug, Deserialize)]
struct FdiRoot {
    codes: Vec<JsonCodeItem>,
}
#[derive(Debug, Deserialize)]
struct RisksRoot {
    #[serde(default)]
    risk_entities: Vec<RiskItem>,
}
#[derive(Debug, Deserialize)]
struct RulesRoot {
    rules: Vec<ContraindicationRule>,
}
#[derive(Debug, Deserialize)]
struct JsonCodeItem {
    code_value: String,
    display_name_zh: String,
    #[serde(default)]
    aliases: Vec<String>,
}
#[derive(Debug, Deserialize)]
struct RiskItem {
    code_value: String,
    risk_category: String,
    display_name_zh: String,
    #[serde(default)]
    aliases: Vec<String>,
}

/// 简易可靠 RFC-4180 CSV 解析器（解析 `icd10_dental_subset.csv`，零额外第三方依赖）
fn parse_icd10_csv(content: &str) -> Vec<DictEntry> {
    let mut lines = content.lines();
    let Some(header_line) = lines.next() else {
        return Vec::new();
    };
    let headers: Vec<String> = split_csv_line(header_line);
    let idx_code = headers.iter().position(|h| h.trim() == "code_value");
    let idx_zh = headers.iter().position(|h| h.trim() == "display_name_zh");
    let idx_alias = headers.iter().position(|h| h.trim() == "aliases");
    let (Some(ic), Some(iz), Some(ia)) = (idx_code, idx_zh, idx_alias) else {
        return Vec::new();
    };
    let mut out = Vec::new();
    for line in lines {
        if line.trim().is_empty() {
            continue;
        }
        let cols = split_csv_line(line);
        if cols.len() <= ic.max(iz).max(ia) {
            continue;
        }
        let code = cols[ic].trim().to_string();
        let zh = cols[iz].trim().to_string();
        let aliases: Vec<String> = cols[ia]
            .split('|')
            .map(|s| s.trim().to_string())
            .filter(|s| !s.is_empty())
            .collect();
        if !code.is_empty() {
            out.push(DictEntry {
                system: "ICD-10".to_string(),
                code,
                display_name_zh: zh,
                aliases,
            });
        }
    }
    out
}

fn split_csv_line(line: &str) -> Vec<String> {
    let mut cols = Vec::new();
    let mut cur = String::new();
    let mut in_quotes = false;
    let mut chars = line.chars().peekable();
    while let Some(c) = chars.next() {
        if in_quotes {
            if c == '"' {
                if chars.peek() == Some(&'"') {
                    chars.next();
                    cur.push('"');
                } else {
                    in_quotes = false;
                }
            } else {
                cur.push(c);
            }
        } else if c == '"' {
            in_quotes = true;
        } else if c == ',' {
            cols.push(std::mem::take(&mut cur));
        } else if c != '\r' {
            cur.push(c);
        }
    }
    cols.push(cur);
    cols
}

/// 静态本体缓存，供 `hot_reload_pg_dictionaries` 增量合并重建新快照
struct StaticBaseData {
    static_entries: HashMap<String, Vec<DictEntry>>,
    drug_risk_aliases: Vec<(String, String)>,
    contra_rules: Vec<ContraindicationRule>,
}

pub struct TermEngine {
    base: StaticBaseData,
    current: ArcSwap<TermSnapshot>,
}

impl TermEngine {
    pub fn from_files(
        dicts_dir: &Path,
        rules_path: &Path,
        pg_dictionaries: Vec<DictEntry>,
    ) -> Result<Self, String> {
        let mut static_entries: HashMap<String, Vec<DictEntry>> = HashMap::new();

        // 1. DENTAL_PROC
        let proc_raw: ProcsRoot = serde_json::from_str(
            &fs::read_to_string(dicts_dir.join("dental_procedures.json"))
                .map_err(|e| format!("读取 dental_procedures.json 失败: {e}"))?,
        )
        .map_err(|e| format!("解析 dental_procedures.json 失败: {e}"))?;
        static_entries.insert(
            "DENTAL_PROC".to_string(),
            proc_raw
                .procedures
                .into_iter()
                .map(|p| DictEntry {
                    system: "DENTAL_PROC".to_string(),
                    code: p.code_value,
                    display_name_zh: p.display_name_zh,
                    aliases: p.aliases,
                })
                .collect(),
        );

        // 2. ICD-10
        let icd_csv = fs::read_to_string(dicts_dir.join("icd10_dental_subset.csv"))
            .map_err(|e| format!("读取 icd10_dental_subset.csv 失败: {e}"))?;
        static_entries.insert("ICD-10".to_string(), parse_icd10_csv(&icd_csv));

        // 3. TOOTH_SURFACE & CLINICAL_SIGN
        let ss_raw: SurfacesSignsRoot = serde_json::from_str(
            &fs::read_to_string(dicts_dir.join("tooth_surfaces_and_signs.json"))
                .map_err(|e| format!("读取 tooth_surfaces_and_signs.json 失败: {e}"))?,
        )
        .map_err(|e| format!("解析 tooth_surfaces_and_signs.json 失败: {e}"))?;
        static_entries.insert(
            "TOOTH_SURFACE".to_string(),
            ss_raw
                .tooth_surfaces
                .into_iter()
                .map(|s| DictEntry {
                    system: "TOOTH_SURFACE".to_string(),
                    code: s.code_value,
                    display_name_zh: s.display_name_zh,
                    aliases: s.aliases,
                })
                .collect(),
        );
        static_entries.insert(
            "CLINICAL_SIGN".to_string(),
            ss_raw
                .clinical_signs
                .into_iter()
                .map(|s| DictEntry {
                    system: "CLINICAL_SIGN".to_string(),
                    code: s.code_value,
                    display_name_zh: s.display_name_zh,
                    aliases: s.aliases,
                })
                .collect(),
        );

        // 4. FDI
        let fdi_raw: FdiRoot = serde_json::from_str(
            &fs::read_to_string(dicts_dir.join("fdi_tooth_codes.json"))
                .map_err(|e| format!("读取 fdi_tooth_codes.json 失败: {e}"))?,
        )
        .map_err(|e| format!("解析 fdi_tooth_codes.json 失败: {e}"))?;
        static_entries.insert(
            "FDI".to_string(),
            fdi_raw
                .codes
                .into_iter()
                .map(|c| DictEntry {
                    system: "FDI".to_string(),
                    code: c.code_value,
                    display_name_zh: c.display_name_zh,
                    aliases: c.aliases,
                })
                .collect(),
        );

        // 5. ALLERGEN_RISK + 高危药物/过敏别名
        let risk_raw: RisksRoot = serde_json::from_str(
            &fs::read_to_string(dicts_dir.join("dental_allergens_and_risks.json"))
                .map_err(|e| format!("读取 dental_allergens_and_risks.json 失败: {e}"))?,
        )
        .map_err(|e| format!("解析 dental_allergens_and_risks.json 失败: {e}"))?;
        let mut drug_risk_aliases: Vec<(String, String)> = Vec::new();
        let mut risk_entries: Vec<DictEntry> = Vec::new();
        for r in risk_raw.risk_entities {
            if matches!(
                r.risk_category.as_str(),
                "DRUG_ALLERGY" | "HIGH_RISK_MEDICATION"
            ) {
                for a in &r.aliases {
                    if a.chars().count() >= 2 {
                        drug_risk_aliases.push((r.code_value.clone(), a.clone()));
                    }
                }
            }
            risk_entries.push(DictEntry {
                system: "ALLERGEN_RISK".to_string(),
                code: r.code_value,
                display_name_zh: r.display_name_zh,
                aliases: r.aliases,
            });
        }
        static_entries.insert("ALLERGEN_RISK".to_string(), risk_entries);

        // 6. 26 条临床禁忌规则
        let rules_root: RulesRoot = serde_json::from_str(
            &fs::read_to_string(rules_path)
                .map_err(|e| format!("读取临床禁忌规则失败 ({}): {e}", rules_path.display()))?,
        )
        .map_err(|e| format!("解析临床禁忌规则 JSON 失败: {e}"))?;

        let base = StaticBaseData {
            static_entries,
            drug_risk_aliases,
            contra_rules: rules_root.rules,
        };
        let snap = Self::build_snapshot(&base, pg_dictionaries, 1)?;
        Ok(Self {
            base,
            current: ArcSwap::from_pointee(snap),
        })
    }

    fn build_snapshot(
        base: &StaticBaseData,
        pg_dictionaries: Vec<DictEntry>,
        version: u64,
    ) -> Result<TermSnapshot, String> {
        let mut merged: HashMap<String, Vec<DictEntry>> = base.static_entries.clone();
        for mut row in pg_dictionaries {
            // 统一规范体系名：PG 中 ICD10 与静态 ICD-10 并入同一视图（保留扩展体系如 IMPLANT_ITI_EFP / ORTHO_AAO_CHSA）
            let sys = match row.system.trim().to_uppercase().as_str() {
                "ICD10" | "ICD-10" => "ICD-10".to_string(),
                other => other.to_string(),
            };
            row.system = sys.clone();
            merged.entry(sys).or_default().push(row);
        }

        let mut tables: HashMap<String, TableIndex> = HashMap::new();
        let mut total_terms = 0usize;
        for (sys, entries) in merged {
            let idx = TableIndex::build(sys.clone(), entries)?;
            total_terms += idx.entries.len();
            tables.insert(sys, idx);
        }

        let drug_pats: Vec<String> = base
            .drug_risk_aliases
            .iter()
            .map(|(_, a)| a.to_lowercase())
            .collect();
        let drug_risk_ac = AhoCorasickBuilder::new()
            .ascii_case_insensitive(true)
            .build(&drug_pats)
            .map_err(|e| format!("构建高危药物别名自动机失败: {e}"))?;

        let contra_engine = ContraindicationEngine::from_rules(base.contra_rules.clone())?;

        Ok(TermSnapshot {
            version,
            tables,
            core_systems: vec![
                "DENTAL_PROC".to_string(),
                "ICD-10".to_string(),
                "CLINICAL_SIGN".to_string(),
            ],
            total_terms,
            drug_risk_ac,
            drug_risk_meta: base.drug_risk_aliases.clone(),
            contra_engine,
        })
    }

    pub fn snapshot(&self) -> Arc<TermSnapshot> {
        self.current.load_full()
    }

    /// 无锁原子切换新词典快照（供管理员修改 PG 词典后 Redis Pub/Sub 触发）
    pub fn hot_reload_dictionaries(
        &self,
        pg_dictionaries: Vec<DictEntry>,
        version: Option<u64>,
    ) -> Result<u64, String> {
        let cur_ver = self.current.load().version;
        let next_ver = version.unwrap_or(cur_ver + 1).max(cur_ver + 1);
        let next_snap = Self::build_snapshot(&self.base, pg_dictionaries, next_ver)?;
        self.current.store(Arc::new(next_snap));
        Ok(next_ver)
    }

    /// 对指定体系排名（用于 grounding prompt 候选生成及 Rust/Python 黄金一致测试）
    pub fn rank_system(&self, system: &str, text: &str, limit: usize) -> Vec<(usize, String, bool)> {
        let snap = self.current.load();
        let Some(table) = snap.tables.get(system) else {
            return Vec::new();
        };
        let t_low = text.to_lowercase();
        table
            .rank(&t_low, limit)
            .into_iter()
            .map(|(idx, score, exact)| (score, table.entries[idx].code.clone(), exact))
            .collect()
    }

    /// 一步完成词典直检 + 中文检索词扩展（支持限制体系或全量 PG 动态词典召回）
    pub fn lookup_terms(
        &self,
        query: &str,
        limit: usize,
        systems: Option<&[String]>,
    ) -> TermLookupOutput {
        let t0 = Instant::now();
        let snap = self.current.load();
        let q_low = query.to_lowercase();
        let mut hits: Vec<TermLookupMatch> = Vec::new();

        let target_systems: Vec<&String> = match systems {
            Some(list) if !list.is_empty() => list.iter().collect(),
            _ => snap.tables.keys().collect(),
        };

        for sys in target_systems {
            let Some(table) = snap.tables.get(sys.as_str()) else {
                continue;
            };
            for (idx, score, exact) in table.rank(&q_low, 12) {
                if exact && table.has_direct_hit(idx, query, &q_low) {
                    let e = &table.entries[idx];
                    hits.push(TermLookupMatch {
                        system: sys.clone(),
                        code: e.code.clone(),
                        label: e.display_name_zh.clone(),
                        score,
                        exact: true,
                    });
                }
            }
        }

        hits.sort_by(|a, b| {
            b.score
                .cmp(&a.score)
                .then_with(|| a.system.cmp(&b.system))
                .then_with(|| a.code.cmp(&b.code))
        });
        hits.truncate(limit);

        // 在 Rust 内直接生成中文检索扩展词（与原 terminology.py:search_terms 完全一致）
        let mut expanded: Vec<String> = Vec::new();
        for h in &hits {
            if let Some(table) = snap.tables.get(&h.system) {
                if let Some(&idx) = table.by_code.get(&h.code) {
                    let entry = &table.entries[idx];
                    let zh_aliases: Vec<&String> = entry
                        .aliases
                        .iter()
                        .filter(|a| a.chars().count() >= 2 && !a.is_ascii())
                        .collect();
                    let canonical: Vec<&String> = zh_aliases
                        .iter()
                        .copied()
                        .filter(|a| entry.display_name_zh.contains(a.as_str()))
                        .collect();
                    let mut cands: Vec<&str> = Vec::new();
                    cands.push(&entry.display_name_zh);
                    for a in canonical.into_iter().take(3) {
                        cands.push(a.as_str());
                    }
                    for a in zh_aliases.into_iter().take(2) {
                        cands.push(a.as_str());
                    }
                    for term in cands {
                        let clen = term.chars().count();
                        if (2..=20).contains(&clen) && !expanded.iter().any(|x| x == term) {
                            expanded.push(term.to_string());
                        }
                    }
                }
            }
        }
        expanded.truncate(8);

        TermLookupOutput {
            engine: "rust_core".to_string(),
            snapshot_version: snap.version,
            matches: hits,
            expanded_terms: expanded,
            elapsed_us: t0.elapsed().as_micros() as u64,
        }
    }

    /// 高危药物与过敏原别名一次性 Aho-Corasick 扫描
    pub fn named_drug_mentions(&self, text: &str) -> HashMap<String, Vec<String>> {
        let mut out: HashMap<String, Vec<String>> = HashMap::new();
        if text.is_empty() {
            return out;
        }
        let snap = self.current.load();
        let low = text.to_lowercase();
        for m in snap.drug_risk_ac.find_overlapping_iter(&low) {
            let (code, alias) = &snap.drug_risk_meta[m.pattern().as_usize()];
            let list = out.entry(code.clone()).or_default();
            if !list.contains(alias) {
                list.push(alias.clone());
            }
        }
        out
    }

    pub fn check_contraindications(
        &self,
        patient_risk_text: &str,
        proposed_text: &str,
        respect_negation_context: bool,
    ) -> ContraindicationOutput {
        let snap = self.current.load();
        snap.contra_engine
            .check(patient_risk_text, proposed_text, respect_negation_context)
    }
}

/// RRF（Reciprocal Rank Fusion）多路倒数排名融合排序
pub fn rrf_fuse(
    vec_ranks: &[(String, usize)],
    fts_ranks: &[(String, usize)],
    term_boosts: &HashMap<String, f64>,
    k: f64,
    top_k: usize,
) -> Vec<RrfFusedItem> {
    let eff_k = if k <= 0.0 { 60.0 } else { k };
    let mut map: HashMap<String, RrfFusedItem> = HashMap::new();

    for (doc_id, rank) in vec_ranks {
        let r = (*rank).max(1);
        let entry = map.entry(doc_id.clone()).or_insert_with(|| RrfFusedItem {
            doc_id: doc_id.clone(),
            score: 0.0,
            vec_rank: None,
            fts_rank: None,
        });
        entry.vec_rank = Some(r);
        entry.score += 1.0 / (eff_k + r as f64);
    }

    for (doc_id, rank) in fts_ranks {
        let r = (*rank).max(1);
        let entry = map.entry(doc_id.clone()).or_insert_with(|| RrfFusedItem {
            doc_id: doc_id.clone(),
            score: 0.0,
            vec_rank: None,
            fts_rank: None,
        });
        entry.fts_rank = Some(r);
        entry.score += 1.0 / (eff_k + r as f64);
    }

    for (doc_id, boost) in term_boosts {
        if let Some(entry) = map.get_mut(doc_id) {
            entry.score += *boost;
        }
    }

    let mut items: Vec<RrfFusedItem> = map.into_values().collect();
    items.sort_by(|a, b| {
        b.score
            .total_cmp(&a.score)
            .then_with(|| a.doc_id.cmp(&b.doc_id))
    });
    if top_k > 0 {
        items.truncate(top_k);
    }
    items
}

pub fn engine_version() -> &'static str {
    static VER: OnceLock<&'static str> = OnceLock::new();
    VER.get_or_init(|| env!("CARGO_PKG_VERSION"))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::PathBuf;

    fn load_real_engine() -> TermEngine {
        let root = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .parent()
            .unwrap()
            .parent()
            .unwrap()
            .parent()
            .unwrap()
            .parent()
            .unwrap()
            .join("trusted_sources");
        TermEngine::from_files(
            &root.join("dicts"),
            &root.join("rules").join("clinical_contraindications.json"),
            Vec::new(),
        )
        .expect("load real engine")
    }

    #[test]
    fn whitespace_bigram_fix_and_hot_reload() {
        let eng = load_real_engine();
        // 纯空白不命中任何词典项
        assert!(eng.rank_system("DENTAL_PROC", "   \n  \t ", 10).is_empty());

        // 查找根管治疗
        let res = eng.lookup_terms("根管治疗", 4, Some(&["DENTAL_PROC".to_string()]));
        assert_eq!(res.matches[0].code, "PROC_ROOT_CANAL");
        assert_eq!(res.snapshot_version, 1);

        // ArcSwap 无锁热更新动态词条
        let new_ver = eng
            .hot_reload_dictionaries(
                vec![DictEntry {
                    system: "IMPLANT_ITI_EFP".to_string(),
                    code: "ITI_HOT_TEST_01".to_string(),
                    display_name_zh: "全口即刻负重穿颧种植导板".to_string(),
                    aliases: vec!["穿颧即刻导板".to_string()],
                }],
                None,
            )
            .unwrap();
        assert_eq!(new_ver, 2);
        let res2 = eng.lookup_terms("穿颧即刻导板", 4, None);
        assert_eq!(res2.snapshot_version, 2);
        assert!(res2.matches.iter().any(|m| m.code == "ITI_HOT_TEST_01"));
    }

    #[test]
    fn contraindication_26_rules_with_negation_and_reversal() {
        let eng = load_real_engine();
        assert_eq!(eng.snapshot().contra_engine.rules.len(), 26);

        // 肯定推荐阿莫西林 -> 阻断
        let block = eng.check_contraindications("青霉素过敏", "建议口服阿莫西林消炎", true);
        assert!(!block.passed);
        assert!(block.flags.contains(&"CONTRA_PENICILLIN_ALLERGY".to_string()));

        // 明确否定警示 -> 放行不误杀
        let safe = eng.check_contraindications("青霉素过敏", "您有青霉素过敏史，严禁服用阿莫西林，请遵医嘱调整。", true);
        assert!(safe.passed);

        // 标题跨行否定 -> 放行
        let heading_safe = eng.check_contraindications("青霉素过敏", "### 关于阿莫西林\n严禁使用该药物。", true);
        assert!(heading_safe.passed);

        // 否定后转折 -> 必须阻断
        let reversal = eng.check_contraindications("青霉素过敏", "虽然禁用阿莫西林，但可以少量吃阿莫西林试试", true);
        assert!(!reversal.passed);
    }

    #[test]
    fn rrf_fusion_ordering() {
        let v = vec![("a".to_string(), 1), ("b".to_string(), 2)];
        let f = vec![("b".to_string(), 1), ("c".to_string(), 2)];
        let mut boost = HashMap::new();
        boost.insert("b".to_string(), 0.12);
        let out = rrf_fuse(&v, &f, &boost, 60.0, 2);
        assert_eq!(out.len(), 2);
        assert_eq!(out[0].doc_id, "b");
    }
}
