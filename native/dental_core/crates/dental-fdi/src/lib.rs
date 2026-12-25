//! 口腔确定性 FDI 牙位词法分析、语义断言层（Schema v1）、分句状态绑定、44 条牙面/体征提取与 UTF-16 精确高亮引擎。

pub mod assertion;
pub use assertion::{
    resolve_fact_condition_from_text, AssertionIntent, AssertionPolarity, AssertionSubject,
    AssertionTemporality, ClinicalAssertion, ASSERTION_SCHEMA_VERSION,
};

use aho_corasick::{AhoCorasick, AhoCorasickBuilder, MatchKind};
use regex::{Regex, RegexSet};
use serde::{Deserialize, Serialize};
use std::collections::{HashMap, HashSet};
use std::fs;
use std::path::Path;
use std::sync::OnceLock;
use std::time::Instant;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum ToothCondition {
    Healthy,
    Caries,
    Missing,
    Impacted,
    Perio,
    Filling,
    RootCanal,
    Crown,
    Implant,
    Suspected,
}

impl ToothCondition {
    pub fn as_str(&self) -> &'static str {
        match self {
            Self::Healthy => "HEALTHY",
            Self::Caries => "CARIES",
            Self::Missing => "MISSING",
            Self::Impacted => "IMPACTED",
            Self::Perio => "PERIO",
            Self::Filling => "FILLING",
            Self::RootCanal => "ROOT_CANAL",
            Self::Crown => "CROWN",
            Self::Implant => "IMPLANT",
            Self::Suspected => "SUSPECTED",
        }
    }

    pub fn from_str_opt(raw: &str) -> Option<Self> {
        match raw.trim().to_ascii_uppercase().as_str() {
            "HEALTHY" => Some(Self::Healthy),
            "CARIES" => Some(Self::Caries),
            "MISSING" | "ABSENT" => Some(Self::Missing),
            "IMPACTED" => Some(Self::Impacted),
            "PERIO" => Some(Self::Perio),
            "FILLING" => Some(Self::Filling),
            "ROOT_CANAL" => Some(Self::RootCanal),
            "CROWN" => Some(Self::Crown),
            "IMPLANT" => Some(Self::Implant),
            "SUSPECTED" => Some(Self::Suspected),
            _ => None,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct ToothFinding {
    pub fdi_code: String,
    pub condition: ToothCondition,
    pub is_plan_only: bool,
    pub is_negated: bool,
    pub clause_excerpt: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct HighlightSpan {
    pub fdi_code: String,
    pub raw_token: String,
    pub byte_start: usize,
    pub byte_end: usize,
    pub utf16_start: usize,
    pub utf16_end: usize,
    pub condition: Option<ToothCondition>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct EvidenceHighlightSpan {
    pub start: usize,
    pub end: usize,
    pub kind: String,
    pub fdi_code: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ClinicalParseOutput {
    pub assertion_schema_version: u32,
    pub fdi_codes: Vec<String>,
    pub assertions: Vec<ClinicalAssertion>,
    pub findings: Vec<ToothFinding>,
    pub surfaces: Vec<String>,
    pub clinical_signs: Vec<String>,
    pub spans: Vec<HighlightSpan>,
    pub evidence_spans: Vec<EvidenceHighlightSpan>,
    pub elapsed_us: u64,
}

#[derive(Debug, Deserialize)]
struct FdiJsonRoot {
    codes: Vec<FdiEntry>,
}

#[derive(Debug, Deserialize)]
struct FdiEntry {
    code_value: String,
    #[serde(default)]
    dentition: String,
    display_name_zh: String,
    #[serde(default)]
    aliases: Vec<String>,
}

#[derive(Debug, Deserialize)]
struct SurfaceSignsRoot {
    #[serde(default)]
    tooth_surfaces: Vec<SurfaceEntry>,
    #[serde(default)]
    clinical_signs: Vec<SignEntry>,
}

#[derive(Debug, Deserialize)]
struct SurfaceEntry {
    code_value: String,
    abbr: String,
    #[serde(default)]
    aliases: Vec<String>,
}

#[derive(Debug, Deserialize)]
struct SignEntry {
    code_value: String,
    #[serde(default)]
    aliases: Vec<String>,
}

struct NoisePatterns {
    combined_noise: Regex,
    risk_evidence: Regex,
    action_evidence: Regex,
}

fn noise_patterns() -> &'static NoisePatterns {
    static PATS: OnceLock<NoisePatterns> = OnceLock::new();
    PATS.get_or_init(|| {
        // 合并全部 15 类噪声模式为单一编译正则，实现单遍线性 O(n) 扫描
        let combined = [
            r"(?:患者已完成线上预约|已收到您的预约申请|预约医生|预约时段)[^。！？!\n]*",
            r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
            r"[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx]",
            r"(?:(?:\+?86)[\s-]*)?1[3-9](?:[\s-]*\d){9}",
            r"20\d{2}[-/.年]\d{1,2}[-/.月]\d{1,2}[日号]?",
            r"\d{1,2}月\d{1,2}[日号]",
            r"(?-u:\b)\d{1,2}:\d{2}(?::\d{2})?(?-u:\b)",
            r"[¥￥]\s*\d[\d,]*(?:\.\d+)?",
            r"(?i)(?-u:\b)(?:RMB|CNY)\s*\d[\d,]*(?:\.\d+)?",
            r"\d[\d,]*(?:\.\d+)?\s*(?:元/颗|元/次|元/项|元|块钱|/次|/颗|万)",
            r"(?i)PD\s*\d+(?:\s*[-~～]\s*\d+)?\s*mm",
            r"(?:血压|收缩压|舒张压)?\s*\d{2,3}/\d{2,3}(?:\s*mmHg)?",
            r"(?i)\d+(?:\.\d+)?\s*(?:℃|°C|%|％|mmHg|mmol/L|ml/min|mg/kg|ml|mg|g|mm|cm|周|岁|个月|月龄|天|小时|分钟|h(?-u:\b)|min(?-u:\b)|次|颗|kVp|mA|Gy)",
            r"第\s*\d+\s*阶段",
            r"(?i)(?-u:\b)(?:DOC|IMG|ADM|PT|VP|OPG|PA|ENC|ORD)[-_]?\d+(?-u:\b)",
            r"(?:样本|编号|序号|单号|记录|方案号|病历号|病例号|流水号|工单号|订单号)\s*[#＃]?\d+",
        ]
        .join("|");
        NoisePatterns {
            combined_noise: Regex::new(&combined).unwrap(),
            risk_evidence: Regex::new(r"华法林|阿司匹林|利伐沙班|青霉素|双膦酸盐|地舒单抗|头孢|怀孕|孕\d+周").unwrap(),
            action_evidence: Regex::new(
                r"树脂补牙|根管治疗|已拔除|拔智齿|拔牙|种植体|全瓷冠|洁牙|龈下刮治|酸软不适|冷热敏感|咬合痛",
            )
            .unwrap(),
        }
    })
}

struct ConditionRegexes {
    cond_set: RegexSet,
    pd_deep: Regex,
    pd_moderate: Regex,
    glickman: Regex,
}

const IDX_EXPLICIT_HEALTHY: usize = 0;
const IDX_NORMAL_NEGATIVE: usize = 1;
const IDX_IMPLANT_DONE: usize = 2;
const IDX_IMPLANT_NEGATED: usize = 3;
const IDX_IMPLANT_PLAN: usize = 4;
const IDX_MISSING: usize = 5;
const IDX_PLANNED_EXTRACT: usize = 6;
const IDX_DONE_EXTRACT: usize = 7;
const IDX_ROOT_CANAL: usize = 8;
const IDX_CROWN: usize = 9;
const IDX_FILLING: usize = 10;
const IDX_IMPACTED: usize = 11;
const IDX_CARIES: usize = 12;
const IDX_PERIO: usize = 13;

fn cond_regexes() -> &'static ConditionRegexes {
    static RE: OnceLock<ConditionRegexes> = OnceLock::new();
    RE.get_or_init(|| ConditionRegexes {
        cond_set: RegexSet::new([
            r"完好|健康|无蛀牙|无龋|未见(?:明显)?(?:异常|龋坏|病变|缺损|阻生)|无(?:龋坏|明显异常|病变|缺失|松动|缺牙)|排除(?:[1-4][1-8](?:号牙|牙)?)?(?:龋坏|蛀牙|阻生|病变)|正常牙",
            r"无明显|无异常|未见异常|位置正常|形态完整|叩\s*\(-\)|松\s*\(-\)|未见松动|对颌.*正常|邻牙.*无明显|无红肿|保护邻牙|排除.*吸收",
            r"(?i)已植入|完成.{0,5}种植|种植体(?:已)?在位|种植术后|已种植|已行种植|种植体修复完成|种植体",
            r"未植入|尚未|否认|未完成|未行种植|无种植|拟种植|评估种植|咨询种植",
            r"种植一期|种植二期|种植手术|即刻种植|种植",
            r"(?i)拔除|已拔|拔牙|拔智齿|缺牙|缺失|失牙|游离端缺|MISSING|EXTRACTION|K08\.1",
            r"想拔|咨询拔|拟拔|计划.{0,6}拔|拟行.{0,6}拔|择期.{0,6}拔|准备.{0,6}拔|申请.*拔|暂缓拔|建议.*拔|待拔",
            r"已拔|拔除完成|术后|缺牙|缺失",
            r"(?i)根管|牙髓治疗|抽神经|RCT|ROOT_CANAL|PROC_ROOT_CANAL",
            r"(?i)全瓷冠|牙冠|戴冠|烤瓷|贴面|嵌体|桥体|CROWN|PROC_CROWN|RESTORATION",
            r"(?i)补牙|树脂|充填|垫底|FILLING|PROC_FILLING|COMPOSITE",
            r"(?i)阻生|水平阻生|低位阻生|萌出不全|智齿冠周|智齿.{0,8}(?:肿|痛|发炎|疼|冠周)|IMPACTED",
            r"(?i)龋|蛀牙|虫牙|深龋|中龋|浅龋|牙髓炎|根尖周炎|冷热敏感|咬合痛|牙痛|CARIES|K02|K04",
            r"(?i)牙周炎|牙周病|牙周袋|牙周萎缩|牙周支持骨|龈下刮治|牙槽骨(?:水平|垂直)?吸收|松动|牙龈退缩|牙龈萎缩|PERIO|SRP|K05",
        ])
        .unwrap(),
        pd_deep: Regex::new(r"(?i)PD\s*[4-9]\s*[-~～]\s*[6-9]\s*mm|PD\s*[6-9]\s*mm").unwrap(),
        pd_moderate: Regex::new(r"(?i)PD\s*[45]\s*mm").unwrap(),
        glickman: Regex::new(r"(?i)Glickman\s*(IV|III|II|I)\s*度").unwrap(),
    })
}

/// 判断两位数字是否是合法恒牙或乳牙 FDI 编码（排除 00-08/10/20/30/40 区域码，防裸数字误报）
#[inline]
pub fn is_tooth_fdi_code(code: &str) -> bool {
    let bytes = code.as_bytes();
    if bytes.len() != 2 {
        return false;
    }
    let q = bytes[0];
    let p = bytes[1];
    ((b'1'..=b'4').contains(&q) && (b'1'..=b'8').contains(&p))
        || ((b'5'..=b'8').contains(&q) && (b'1'..=b'5').contains(&p))
}

#[inline]
pub fn is_permanent_fdi_code(code: &str) -> bool {
    let bytes = code.as_bytes();
    bytes.len() == 2 && (b'1'..=b'4').contains(&bytes[0]) && (b'1'..=b'8').contains(&bytes[1])
}

/// 预编译好的 FDI + 牙面 + 临床体征解析器（线程安全、只读、零锁）
pub struct FdiParser {
    valid_codes: HashSet<String>,
    tooth_only_codes: HashSet<String>,
    alias_to_fdi: HashMap<String, String>,
    alias_ac: AhoCorasick,
    alias_meta: Vec<(String, bool, bool)>, // (fdi_code, is_ascii, ends_with_digit)
    surface_ac: AhoCorasick,
    surface_meta: Vec<(String, bool)>, // (surf_code, is_ascii_abbr)
    sign_ac: AhoCorasick,
    sign_codes: Vec<String>,
}

impl FdiParser {
    pub fn from_files(
        fdi_json_path: &Path,
        surfaces_signs_path: Option<&Path>,
    ) -> Result<Self, String> {
        let fdi_str = fs::read_to_string(fdi_json_path)
            .map_err(|e| format!("读取 FDI 字典失败 ({}): {e}", fdi_json_path.display()))?;
        let ss_str = match surfaces_signs_path {
            Some(p) if p.exists() => Some(
                fs::read_to_string(p)
                    .map_err(|e| format!("读取牙面/体征字典失败 ({}): {e}", p.display()))?,
            ),
            _ => None,
        };
        Self::from_json_strs(&fdi_str, ss_str.as_deref())
    }

    pub fn from_json_strs(fdi_json: &str, surfaces_signs_json: Option<&str>) -> Result<Self, String> {
        let root: FdiJsonRoot =
            serde_json::from_str(fdi_json).map_err(|e| format!("解析 FDI JSON 失败: {e}"))?;

        let mut valid_codes = HashSet::new();
        let mut tooth_only_codes = HashSet::new();
        let mut alias_to_fdi = HashMap::new();
        let mut pattern_map: HashMap<String, String> = HashMap::new();

        for entry in root.codes {
            let code = entry.code_value.trim().to_string();
            if code.is_empty() {
                continue;
            }
            valid_codes.insert(code.clone());
            if entry.dentition != "AREA" && is_tooth_fdi_code(&code) {
                tooth_only_codes.insert(code.clone());
            }
            alias_to_fdi.insert(code.to_uppercase(), code.clone());
            alias_to_fdi.insert(entry.display_name_zh.to_uppercase(), code.clone());
            for alias in &entry.aliases {
                let a = alias.trim();
                if !a.is_empty() {
                    alias_to_fdi.insert(a.to_uppercase(), code.clone());
                }
            }

            // 仅把非纯数字且长度>=2的别名编入词法自动机（优先牙位；区域码亦支持但需注意边界）
            let mut register = |tok: &str| {
                let trimmed = tok.trim();
                if trimmed.chars().count() < 2 || trimmed.chars().all(|c| c.is_ascii_digit()) {
                    return;
                }
                let key = trimmed.to_lowercase();
                pattern_map.entry(key).or_insert_with(|| code.clone());
            };
            register(&entry.display_name_zh);
            for alias in &entry.aliases {
                register(alias);
            }
        }

        // 补充常见临床中文口语象限表达（如“左下大牙”、“右下智齿”、“左上中切牙”、“左下六龄齿”）
        let quadrants = [("右上", '1'), ("左上", '2'), ("左下", '3'), ("右下", '4')];
        let pos_tokens = [
            ("1", '1'), ("一", '1'), ("中切牙", '1'), ("门牙", '1'),
            ("2", '2'), ("二", '2'), ("侧切牙", '2'),
            ("3", '3'), ("三", '3'), ("尖牙", '3'), ("虎牙", '3'),
            ("4", '4'), ("四", '4'), ("第一前磨牙", '4'),
            ("5", '5'), ("五", '5'), ("第二前磨牙", '5'),
            ("6", '6'), ("六", '6'), ("第一磨牙", '6'), ("大牙", '6'), ("六龄齿", '6'),
            ("7", '7'), ("七", '7'), ("第二磨牙", '7'),
            ("8", '8'), ("八", '8'), ("第三磨牙", '8'), ("智齿", '8'), ("尽头牙", '8'),
        ];
        for (q_str, q_ch) in quadrants {
            for (p_str, p_ch) in pos_tokens {
                let code = format!("{q_ch}{p_ch}");
                if valid_codes.contains(&code) {
                    let expr = format!("{q_str}{p_str}");
                    alias_to_fdi.entry(expr.to_uppercase()).or_insert_with(|| code.clone());
                    pattern_map.entry(expr.to_lowercase()).or_insert_with(|| code.clone());
                }
            }
        }

        // 按长度降序排序并构建 LeftmostLongest AhoCorasick
        let mut pat_pairs: Vec<(String, String)> = pattern_map.into_iter().collect();
        pat_pairs.sort_by(|a, b| b.0.len().cmp(&a.0.len()).then_with(|| a.0.cmp(&b.0)));

        let mut patterns = Vec::with_capacity(pat_pairs.len());
        let mut alias_meta = Vec::with_capacity(pat_pairs.len());
        for (pat, code) in pat_pairs {
            let is_ascii = pat.is_ascii();
            let ends_digit = pat.as_bytes().last().is_some_and(|b| b.is_ascii_digit());
            patterns.push(pat);
            alias_meta.push((code, is_ascii, ends_digit));
        }
        let alias_ac = AhoCorasickBuilder::new()
            .match_kind(MatchKind::LeftmostLongest)
            .ascii_case_insensitive(true)
            .build(&patterns)
            .map_err(|e| format!("构建 FDI 别名自动机失败: {e}"))?;

        // 加载 44 条标准牙面与临床体征
        let mut surf_pats: Vec<String> = Vec::new();
        let mut surface_meta: Vec<(String, bool)> = Vec::new();
        let mut sign_pats: Vec<String> = Vec::new();
        let mut sign_codes: Vec<String> = Vec::new();

        if let Some(ss_raw) = surfaces_signs_json {
            let ss: SurfaceSignsRoot = serde_json::from_str(ss_raw)
                .map_err(|e| format!("解析牙面/体征 JSON 失败: {e}"))?;

            let mut surfs = ss.tooth_surfaces;
            surfs.sort_by(|a, b| b.abbr.len().cmp(&a.abbr.len()));
            for s in surfs {
                if s.abbr.len() >= 2 {
                    surf_pats.push(s.abbr.clone());
                    surface_meta.push((s.code_value.clone(), true));
                }
                for za in s.aliases {
                    if za.chars().count() >= 2 {
                        surf_pats.push(za);
                        surface_meta.push((s.code_value.clone(), false));
                    }
                }
            }

            for sg in ss.clinical_signs {
                let mut toks: Vec<String> = sg
                    .aliases
                    .into_iter()
                    .filter(|a| a.chars().count() >= 2)
                    .collect();
                toks.sort_by(|a, b| b.len().cmp(&a.len()));
                for t in toks {
                    sign_pats.push(t);
                    sign_codes.push(sg.code_value.clone());
                }
            }
        }

        let surface_ac = AhoCorasickBuilder::new()
            .match_kind(MatchKind::LeftmostLongest)
            .ascii_case_insensitive(true)
            .build(&surf_pats)
            .map_err(|e| format!("构建牙面自动机失败: {e}"))?;

        let sign_ac = AhoCorasickBuilder::new()
            .match_kind(MatchKind::LeftmostLongest)
            .ascii_case_insensitive(true)
            .build(&sign_pats)
            .map_err(|e| format!("构建体征自动机失败: {e}"))?;

        Ok(Self {
            valid_codes,
            tooth_only_codes,
            alias_to_fdi,
            alias_ac,
            alias_meta,
            surface_ac,
            surface_meta,
            sign_ac,
            sign_codes,
        })
    }

    pub fn is_valid_fdi(&self, code: &str) -> bool {
        self.valid_codes.contains(&code.trim().to_uppercase())
    }

    pub fn normalize_token(&self, token: &str) -> Option<String> {
        let cleaned = token
            .trim()
            .to_uppercase()
            .replace("号牙", "")
            .replace("牙位", "");
        self.alias_to_fdi.get(&cleaned).cloned()
    }

    /// Pass 1：构建保留原文索引的噪声掩码 `masked: Vec<bool>`（单遍 DFA 线性扫描）
    fn build_noise_mask(text: &str) -> Vec<bool> {
        let mut masked = vec![false; text.len()];
        if !text.as_bytes().iter().any(|b| b.is_ascii_digit()) {
            return masked;
        }
        let np = noise_patterns();
        for m in np.combined_noise.find_iter(text) {
            masked[m.start()..m.end()].fill(true);
        }
        masked
    }

    /// 预计算原文所有字符边界对应的 UTF-16 码元偏移
    fn build_utf16_map(text: &str) -> Vec<usize> {
        let mut map = vec![0usize; text.len() + 1];
        let mut u16_pos = 0usize;
        for (byte_idx, ch) in text.char_indices() {
            map[byte_idx] = u16_pos;
            u16_pos += ch.len_utf16();
        }
        map[text.len()] = u16_pos;
        map
    }

    /// 提取牙面与临床体征（44 条字典 + PD 范围 + Glickman 分级）
    pub fn extract_surfaces_and_signs(&self, text: &str) -> (Vec<String>, Vec<String>) {
        let mut surfaces: Vec<String> = Vec::new();
        let mut signs: Vec<String> = Vec::new();
        if text.is_empty() {
            return (surfaces, signs);
        }
        let bytes = text.as_bytes();

        for m in self.surface_ac.find_iter(text) {
            let (code, is_ascii_abbr) = &self.surface_meta[m.pattern().as_usize()];
            if *is_ascii_abbr {
                let left_alpha = m.start() > 0 && bytes[m.start() - 1].is_ascii_alphabetic();
                let right_alpha = m.end() < bytes.len() && bytes[m.end()].is_ascii_alphabetic();
                if left_alpha || right_alpha {
                    continue;
                }
            }
            if !surfaces.contains(code) {
                surfaces.push(code.clone());
            }
        }

        for m in self.sign_ac.find_iter(text) {
            let code = &self.sign_codes[m.pattern().as_usize()];
            if !signs.contains(code) {
                signs.push(code.clone());
            }
        }

        let cr = cond_regexes();
        if cr.pd_deep.is_match(text) {
            if !signs.iter().any(|s| s == "PROBE_DEEP") {
                signs.push("PROBE_DEEP".to_string());
            }
        } else if cr.pd_moderate.is_match(text) && !signs.iter().any(|s| s == "PROBE_MODERATE") {
            signs.push("PROBE_MODERATE".to_string());
        }

        if let Some(caps) = cr.glickman.captures(text) {
            if let Some(g) = caps.get(1) {
                let fc = match g.as_str().to_ascii_uppercase().as_str() {
                    "I" => Some("FURC_1"),
                    "II" => Some("FURC_2"),
                    "III" => Some("FURC_3"),
                    "IV" => Some("FURC_4"),
                    _ => None,
                };
                if let Some(code) = fc {
                    if !signs.iter().any(|s| s == code) {
                        signs.push(code.to_string());
                    }
                }
            }
        }

        (surfaces, signs)
    }

    /// 推演单段临床文本对应的牙位形态及是否属于否定/健康陈述
    pub fn infer_condition_and_negation(
        text: &str,
        standard_code: Option<&str>,
        event_type: Option<&str>,
        is_treatment_plan: bool,
    ) -> (ToothCondition, bool) {
        let code_up = standard_code.unwrap_or("").trim().to_ascii_uppercase();
        let et_up = event_type.unwrap_or("").trim().to_ascii_uppercase();
        let cr = cond_regexes();

        if !is_treatment_plan && (code_up.starts_with("PLAN_") || et_up == "TREATMENT_PLAN") {
            return (ToothCondition::Healthy, false);
        }

        for prefix in ["XRAY3D_", "DX_", "RESTORED_"] {
            if let Some(rest) = code_up.strip_prefix(prefix) {
                if let Some(cond) = ToothCondition::from_str_opt(rest) {
                    return (cond, cond == ToothCondition::Healthy);
                }
            }
        }

        if matches!(
            code_up.as_str(),
            "IMPLANT" | "PROC_IMPLANT" | "PROC_IMPLANT_PLACEMENT" | "PROC_IMPLANT_STAGE1"
        ) {
            return (ToothCondition::Implant, false);
        }

        let matches = cr.cond_set.matches(text);
        if matches.matched(IDX_EXPLICIT_HEALTHY) || matches.matched(IDX_NORMAL_NEGATIVE) {
            return (ToothCondition::Healthy, true);
        }

        if is_treatment_plan {
            // 治疗方案上下文允许识别计划动作意图（但下游绝不修改现症，因 is_plan_only=true）
            if matches.matched(IDX_IMPLANT_PLAN) {
                return (ToothCondition::Implant, false);
            }
            if matches.matched(IDX_MISSING) {
                return (ToothCondition::Missing, false);
            }
        } else if matches.matched(IDX_IMPLANT_DONE) && !matches.matched(IDX_IMPLANT_NEGATED) {
            return (ToothCondition::Implant, false);
        }

        if matches.matched(IDX_MISSING) {
            if !is_treatment_plan
                && matches.matched(IDX_PLANNED_EXTRACT)
                && !matches.matched(IDX_DONE_EXTRACT)
            {
                let c = if matches.matched(IDX_IMPACTED) {
                    ToothCondition::Impacted
                } else {
                    ToothCondition::Caries
                };
                return (c, false);
            }
            return (ToothCondition::Missing, false);
        }
        if matches.matched(IDX_ROOT_CANAL) {
            return (ToothCondition::RootCanal, false);
        }
        if matches.matched(IDX_CROWN) {
            return (ToothCondition::Crown, false);
        }
        if matches.matched(IDX_FILLING) {
            return (ToothCondition::Filling, false);
        }
        if matches.matched(IDX_IMPACTED) {
            return (ToothCondition::Impacted, false);
        }
        if matches.matched(IDX_CARIES) {
            return (ToothCondition::Caries, false);
        }
        if matches.matched(IDX_PERIO) {
            return (ToothCondition::Perio, false);
        }
        (ToothCondition::Healthy, false)
    }

    /// Pass 2：提取文本中的全部牙位原始命中（防噪声、防数字截断）
    fn find_tooth_mentions(
        &self,
        text: &str,
        masked: &[bool],
        include_area_codes: bool,
    ) -> Vec<(usize, usize, String)> {
        let bytes = text.as_bytes();
        let mut consumed = vec![false; text.len()];
        let mut hits: Vec<(usize, usize, String)> = Vec::new();

        // 2a. AhoCorasick LeftmostLongest 匹配文本/口语/美式别名
        for m in self.alias_ac.find_iter(text) {
            let start = m.start();
            let end = m.end();
            if masked[start..end].iter().any(|&x| x) {
                continue;
            }
            let (code, is_ascii, ends_digit) = &self.alias_meta[m.pattern().as_usize()];
            if !include_area_codes && !self.tooth_only_codes.contains(code) {
                continue;
            }
            // 防截断铁律：别名末尾是数字且原文紧跟 ASCII 数字（如“左上2”命中了“左上26”前部）-> 跳过！
            if *ends_digit && end < bytes.len() && bytes[end].is_ascii_digit() {
                continue;
            }
            // ASCII 别名需校验单词边界（避免 ALL 命中 ALLERGY，或 #1 误命中 #12）
            if *is_ascii {
                let starts_alnum = bytes[start].is_ascii_alphanumeric();
                if starts_alnum && start > 0 && bytes[start - 1].is_ascii_alphanumeric() {
                    continue;
                }
                let ends_alnum = bytes[end - 1].is_ascii_alphanumeric();
                if ends_alnum && end < bytes.len() && bytes[end].is_ascii_alphanumeric() {
                    continue;
                }
            }
            // 避免把“左下36号牙”中“左下”忽略后再漏抓，或把“左上26”的“左上2”吃掉后留个孤立“6”
            for b in &mut consumed[start..end] {
                *b = true;
            }
            hits.push((start, end, code.clone()));
        }

        // 2b. 扫描未消费且未掩码区的两位标准 FDI 码（恒牙 11-48 / 乳牙 51-85）
        let mut i = 0usize;
        while i + 2 <= bytes.len() {
            if !bytes[i].is_ascii_digit() || !bytes[i + 1].is_ascii_digit() {
                i += 1;
                continue;
            }
            // 确认正好是 2 位数字（左右均非数字）
            let left_digit = i > 0 && bytes[i - 1].is_ascii_digit();
            let right_digit = i + 2 < bytes.len() && bytes[i + 2].is_ascii_digit();
            if left_digit || right_digit {
                // 跳过整段连续数字
                while i < bytes.len() && bytes[i].is_ascii_digit() {
                    i += 1;
                }
                continue;
            }
            if masked[i] || masked[i + 1] || consumed[i] || consumed[i + 1] {
                i += 2;
                continue;
            }

            let cand = &text[i..i + 2];
            if !is_tooth_fdi_code(cand) || !self.tooth_only_codes.contains(cand) {
                i += 2;
                continue;
            }

            // 左侧字符边界守卫
            let left_str = &text[..i];
            let left_trimmed = left_str.trim_end();
            let left_char = left_str.chars().next_back();
            let right_str = &text[i + 2..];
            let right_char = right_str.chars().next();

            // 排除小数、编码前缀、ASCII字母连写、货币符号、日期分隔符、美式 # 编号
            let bad_left = match left_char {
                Some(c) if c.is_ascii_alphabetic() || c == '.' || c == '#' || c == '_' => true,
                Some('¥' | '￥') => true,
                _ => false,
            };
            let bad_left_trimmed = left_trimmed.ends_with(['¥', '￥', '月'])
                || (left_trimmed.ends_with(['-', '/'])
                    && left_trimmed[..left_trimmed.len() - 1]
                        .chars()
                        .next_back()
                        .is_some_and(|c| c.is_ascii_digit()));

            // 右侧字符边界守卫：防小数 (36.8)、防字母连写、防未带空格单位
            let bad_right = match right_char {
                Some(c) if c.is_ascii_alphabetic() => true,
                Some('.') => right_str[1..].as_bytes().first().is_some_and(|b| b.is_ascii_digit()),
                Some(c) if "元岁年月日天周时分点度%％℃°".contains(c) => true,
                _ => false,
            };

            // 乳牙 51-85 仅在有明确口腔语境前缀/后缀时才当牙位，防普通数字（如年龄55、序号62）误报
            let is_deciduous = (b'5'..=b'8').contains(&bytes[i]);
            let deciduous_ok = if is_deciduous {
                let left_ctx = ["牙位", "FDI", "牙号", "乳牙", "拔除", "拔", "补", "滞留"]
                    .iter()
                    .any(|p| left_trimmed.ends_with(p));
                let right_trimmed = right_str.trim_start();
                let right_ctx = ["牙", "号", "乳", "龋", "缺", "滞留", "松动", "补牙", "拔"]
                    .iter()
                    .any(|s| right_trimmed.starts_with(s));
                left_ctx || right_ctx
            } else {
                true
            };

            if !bad_left && !bad_left_trimmed && !bad_right && deciduous_ok {
                hits.push((i, i + 2, cand.to_string()));
                consumed[i] = true;
                consumed[i + 1] = true;
            }
            i += 2;
        }

        hits.sort_by_key(|&(s, e, _)| (s, e));
        hits
    }

    /// 完整三遍确定性解析入口
    pub fn parse_clinical_text(
        &self,
        text: &str,
        is_treatment_plan: bool,
    ) -> ClinicalParseOutput {
        let t0 = Instant::now();
        if text.is_empty() {
            return ClinicalParseOutput {
                assertion_schema_version: ASSERTION_SCHEMA_VERSION,
                fdi_codes: Vec::new(),
                assertions: Vec::new(),
                findings: Vec::new(),
                surfaces: Vec::new(),
                clinical_signs: Vec::new(),
                spans: Vec::new(),
                evidence_spans: Vec::new(),
                elapsed_us: t0.elapsed().as_micros() as u64,
            };
        }

        let masked = Self::build_noise_mask(text);
        let utf16_map = Self::build_utf16_map(text);
        let raw_hits = self.find_tooth_mentions(text, &masked, false);
        let (surfaces, clinical_signs) = self.extract_surfaces_and_signs(text);

        // Pass 3：语义断言层（先判主语/极性/时态/意图，再绑定牙位与状态）
        let (assertions, hit_conditions) =
            assertion::extract_clinical_assertions(text, &raw_hits, is_treatment_plan);

        // 由统一 assertions 确定性派生兼容 findings（保持旧调用方与 24k 模板兼容，绝不泄露他人/问价/冲突/未来计划）
        let findings = Self::derive_legacy_findings(&assertions);

        let mut fdi_codes: Vec<String> = Vec::new();
        let mut spans: Vec<HighlightSpan> = Vec::with_capacity(raw_hits.len());
        let mut evidence_spans: Vec<EvidenceHighlightSpan> = Vec::new();

        for (idx, (bs, be, code)) in raw_hits.iter().enumerate() {
            if !fdi_codes.contains(code) {
                fdi_codes.push(code.clone());
            }
            let u16s = utf16_map[*bs];
            let u16e = utf16_map[*be];
            spans.push(HighlightSpan {
                fdi_code: code.clone(),
                raw_token: text[*bs..*be].to_string(),
                byte_start: *bs,
                byte_end: *be,
                utf16_start: u16s,
                utf16_end: u16e,
                condition: hit_conditions[idx],
            });
            evidence_spans.push(EvidenceHighlightSpan {
                start: u16s,
                end: u16e,
                kind: "tooth".to_string(),
                fdi_code: Some(code.clone()),
            });
        }

        // 附加风险与处置语义高亮 Span（统一供 CleaningReviewPage.tsx 零正则渲染）
        let np = noise_patterns();
        for m in np.risk_evidence.find_iter(text) {
            evidence_spans.push(EvidenceHighlightSpan {
                start: utf16_map[m.start()],
                end: utf16_map[m.end()],
                kind: "risk".to_string(),
                fdi_code: None,
            });
        }
        for m in np.action_evidence.find_iter(text) {
            evidence_spans.push(EvidenceHighlightSpan {
                start: utf16_map[m.start()],
                end: utf16_map[m.end()],
                kind: "action".to_string(),
                fdi_code: None,
            });
        }
        evidence_spans.sort_by_key(|s| (s.start, s.end));

        ClinicalParseOutput {
            assertion_schema_version: ASSERTION_SCHEMA_VERSION,
            fdi_codes,
            assertions,
            findings,
            surfaces,
            clinical_signs,
            spans,
            evidence_spans,
            elapsed_us: t0.elapsed().as_micros() as u64,
        }
    }

    /// 从统一语义断言派生兼容旧版 `findings` 列表：
    /// - 过滤他人表述（OTHER）、纯咨询（QUESTION）、不确定（UNCERTAIN）与同牙冲突项；
    /// - 优先级：已完成/现症肯定 > 计划 > 整牙明确健康 > 局部否定；
    /// - 对局部否定龋坏保留 `condition=Healthy, is_negated=true` 兼容旧测试，对其余局部否定保留原否定条件并标 `is_negated=true`（不推整牙健康）。
    fn derive_legacy_findings(assertions: &[ClinicalAssertion]) -> Vec<ToothFinding> {
        let mut order: Vec<String> = Vec::new();
        let mut by_fdi: HashMap<String, Vec<&ClinicalAssertion>> = HashMap::new();
        for a in assertions {
            if a.subject != AssertionSubject::Patient {
                continue;
            }
            let Some(fdi) = &a.fdi_code else {
                continue;
            };
            if !by_fdi.contains_key(fdi) {
                order.push(fdi.clone());
            }
            by_fdi.entry(fdi.clone()).or_default().push(a);
        }

        let mut out = Vec::new();
        for fdi in order {
            let list = &by_fdi[&fdi];
            // 若同牙存在未解决的现症冲突，不输出误导性单一现症
            if list.iter().any(|a| a.conflict_reason.is_some()) {
                continue;
            }
            // 1. 优先取患者肯定的当前/已完成临床状态（非整牙健康）
            let active: Vec<&ClinicalAssertion> = list
                .iter()
                .copied()
                .filter(|a| {
                    a.polarity == AssertionPolarity::Affirmed
                        && matches!(a.temporality, AssertionTemporality::Current | AssertionTemporality::Completed)
                        && matches!(a.intent, AssertionIntent::Finding | AssertionIntent::Procedure)
                        && a.condition.is_some_and(|c| c != ToothCondition::Healthy)
                })
                .collect();
            if !active.is_empty() {
                let chosen = active
                    .iter()
                    .rev()
                    .find(|a| a.temporality == AssertionTemporality::Completed)
                    .copied()
                    .unwrap_or(*active.last().unwrap());
                out.push(ToothFinding {
                    fdi_code: fdi,
                    condition: chosen.condition.unwrap(),
                    is_plan_only: false,
                    is_negated: false,
                    clause_excerpt: chosen.clause_excerpt.clone(),
                });
                continue;
            }

            // 2. 计划项（is_plan_only = true）
            if let Some(plan) = list
                .iter()
                .copied()
                .find(|a| a.polarity == AssertionPolarity::Affirmed && a.temporality == AssertionTemporality::Planned)
            {
                if let Some(cond) = plan.condition {
                    out.push(ToothFinding {
                        fdi_code: fdi,
                        condition: cond,
                        is_plan_only: true,
                        is_negated: false,
                        clause_excerpt: plan.clause_excerpt.clone(),
                    });
                    continue;
                }
            }

            // 3. 明确整牙健康
            if let Some(hl) = list
                .iter()
                .copied()
                .find(|a| a.polarity == AssertionPolarity::Affirmed && a.intent == AssertionIntent::ExplicitHealthy)
            {
                out.push(ToothFinding {
                    fdi_code: fdi,
                    condition: ToothCondition::Healthy,
                    is_plan_only: false,
                    is_negated: true,
                    clause_excerpt: hl.clause_excerpt.clone(),
                });
                continue;
            }

            // 4. 局部否定（仅当不存在现症与计划时派生 is_negated=true 兼容记录）
            if let Some(neg) = list
                .iter()
                .copied()
                .find(|a| a.polarity == AssertionPolarity::Negated)
            {
                if let Some(cond) = neg.condition {
                    let legacy_cond = if cond == ToothCondition::Caries {
                        ToothCondition::Healthy
                    } else {
                        cond
                    };
                    out.push(ToothFinding {
                        fdi_code: fdi,
                        condition: legacy_cond,
                        is_plan_only: false,
                        is_negated: true,
                        clause_excerpt: neg.clause_excerpt.clone(),
                    });
                }
            }
        }
        out
    }

    /// 供旧 `extract_fdi_codes_from_text` 兼容使用（包含区域码如“全口/上颌/下颌”）
    pub fn extract_fdi_codes_with_areas(&self, text: &str) -> Vec<String> {
        if text.is_empty() {
            return Vec::new();
        }
        let masked = Self::build_noise_mask(text);
        let hits = self.find_tooth_mentions(text, &masked, true);
        let mut codes = Vec::new();
        for (_, _, code) in hits {
            if !codes.contains(&code) {
                codes.push(code);
            }
        }
        codes
    }

    /// 按牙位截取局部描述（替代 `evidence.py:local_description`，绝不把全口文本复制给每颗牙）
    pub fn local_description_for_site(&self, text: &str, site: &str) -> String {
        let parsed = self.parse_clinical_text(text, false);
        let unique_codes: HashSet<&str> = parsed.spans.iter().map(|s| s.fdi_code.as_str()).collect();
        if unique_codes.len() < 2 {
            return text.to_string();
        }
        let parts: Vec<String> = parsed
            .findings
            .into_iter()
            .filter(|f| f.fdi_code == site && !f.clause_excerpt.is_empty())
            .map(|f| f.clause_excerpt)
            .collect();
        if parts.is_empty() {
            site.to_string()
        } else {
            parts.join("；")
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::PathBuf;

    fn load_real_parser() -> FdiParser {
        let root = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .parent()
            .unwrap()
            .parent()
            .unwrap()
            .parent()
            .unwrap()
            .parent()
            .unwrap()
            .join("trusted_sources")
            .join("dicts");
        FdiParser::from_files(
            &root.join("fdi_tooth_codes.json"),
            Some(&root.join("tooth_surfaces_and_signs.json")),
        )
        .expect("load dicts")
    }

    #[test]
    fn noise_filtering_and_no_truncation() {
        let p = load_real_parser();
        let text = "患者32岁，2026-12-18 18:30复诊，体温36.8℃，血压128/82mmHg，报价¥120，RMB 38，38/次，12月18日，15%，24h，手机13800001234。检查：左上26号牙蛀牙，左下36号牙缺牙，右下48号智齿反复肿痛，47号牙完好无蛀牙。";
        let out = p.parse_clinical_text(text, false);
        assert_eq!(out.fdi_codes, vec!["26", "36", "48", "47"]);
        let by_fdi: HashMap<_, _> = out.findings.iter().map(|f| (f.fdi_code.as_str(), f)).collect();
        assert_eq!(by_fdi["26"].condition, ToothCondition::Caries);
        assert_eq!(by_fdi["36"].condition, ToothCondition::Missing);
        assert_eq!(by_fdi["48"].condition, ToothCondition::Impacted);
        assert_eq!(by_fdi["47"].condition, ToothCondition::Healthy);
        assert!(by_fdi["47"].is_negated);
    }

    #[test]
    fn treatment_plan_protection_and_utf16_emoji() {
        let p = load_real_parser();
        let plan_text = "治疗方案：26充填 / 48拔除 / 36种植一期";
        let plan_out = p.parse_clinical_text(plan_text, true);
        assert_eq!(plan_out.fdi_codes, vec!["26", "48", "36"]);
        assert!(plan_out.findings.iter().all(|f| f.is_plan_only));

        let emoji_text = "🦷36缺牙，26补牙，16全瓷冠，36、48，牙位 36，36 种植体";
        let out = p.parse_clinical_text(emoji_text, false);
        assert_eq!(out.spans[0].utf16_start, 2);
        assert_eq!(out.spans[0].utf16_end, 4);
        assert_eq!(out.spans[0].fdi_code, "36");
        let codes: Vec<_> = out.spans.iter().map(|s| s.fdi_code.as_str()).collect();
        assert_eq!(codes, vec!["36", "26", "16", "36", "48", "36", "36"]);
    }

    #[test]
    fn surfaces_and_clinical_signs() {
        let p = load_real_parser();
        let out = p.parse_clinical_text("36 MOD深龋，PD 4-6mm，Glickman II度，叩(++)，BOP(+)", false);
        assert!(out.surfaces.contains(&"SURF_MOD".to_string()));
        assert!(out.clinical_signs.contains(&"PROBE_DEEP".to_string()));
        assert!(out.clinical_signs.contains(&"FURC_2".to_string()));
        assert!(out.clinical_signs.contains(&"PERC_2".to_string()));
        assert!(out.clinical_signs.contains(&"BOP_POS".to_string()));
    }

    #[test]
    fn fuzz_2000_numeric_noise_samples_zero_false_positive() {
        let p = load_real_parser();
        let permanent: Vec<String> = (1..=4)
            .flat_map(|q| (1..=8).map(move |pos| format!("{q}{pos}")))
            .collect();
        for i in 0..2048usize {
            let s1 = &permanent[i % permanent.len()];
            let s2 = &permanent[(i * 7 + 3) % permanent.len()];
            let price = 10 + (i % 88);
            let temp = 36 + (i % 3);
            let month = 1 + (i % 12);
            let day = 11 + (i % 18);
            let text = format!(
                "患者{age}岁，2026-{month:02}-{day:02} 18:30复诊，体温{temp}.8℃，报价¥{price}，RMB {price}，{price}/次，{month}月{day}日，15%，24h后复查，手机1380000{i:04}。检查：{s1}补牙，{s2} 种植体。",
                age = 11 + (i % 65)
            );
            let out = p.parse_clinical_text(&text, false);
            let expected = if s1 == s2 {
                vec![s1.clone()]
            } else {
                vec![s1.clone(), s2.clone()]
            };
            assert_eq!(out.fdi_codes, expected, "样本 {i} 误标/漏标: {text}");
        }
    }

    #[test]
    fn inline_plan_clause_and_r0_r2_regression() {
        let p = load_real_parser();
        assert!(p.parse_clinical_text("报价38元要补牙", false).fdi_codes.is_empty());
        assert!(p.parse_clinical_text("12月18日补牙", false).fdi_codes.is_empty());

        let plan_single = p.parse_clinical_text("计划48拔除", false);
        assert_eq!(plan_single.fdi_codes, vec!["48"]);
        assert!(plan_single.findings[0].is_plan_only);

        let r2 = p.parse_clinical_text("26已充填，48计划拔除，36缺牙，47未见龋坏", false);
        let by_fdi: HashMap<_, _> = r2.findings.iter().map(|f| (f.fdi_code.as_str(), f)).collect();
        assert_eq!(by_fdi["26"].condition, ToothCondition::Filling);
        assert!(!by_fdi["26"].is_plan_only);
        assert!(by_fdi["48"].is_plan_only);
        assert_eq!(by_fdi["36"].condition, ToothCondition::Missing);
        assert!(!by_fdi["36"].is_plan_only);
        assert_eq!(by_fdi["47"].condition, ToothCondition::Healthy);
        assert!(by_fdi["47"].is_negated);
    }

    #[test]
    fn completed_action_and_consultation_are_distinct() {
        let parser = load_real_parser();
        for action in ["拔除", "充填", "做根管治疗", "种植", "戴冠"] {
            for prefix in ["已", "已经"] {
                let text = format!("36号牙{prefix}{action}");
                let parsed = parser.parse_clinical_text(&text, false);
                assert!(parsed.assertions.iter().any(|a|
                    a.temporality == AssertionTemporality::Completed
                    && a.polarity == AssertionPolarity::Affirmed
                    && a.end_byte == text.len()), "{text}");
            }
        }
        let ask = parser.parse_clinical_text("我想了解根管治疗", false);
        assert!(ask.assertions.iter().any(|a| a.intent == AssertionIntent::Question));
    }

    #[test]
    fn assertion_subject_polarity_temporality_and_conflict() {
        let p = load_real_parser();

        // 1. 局部否定不推断整牙健康，不清除同牙已有充填
        let mixed = p.parse_clinical_text("36号牙未见龋坏，36号牙已充填", false);
        assert_eq!(mixed.assertion_schema_version, ASSERTION_SCHEMA_VERSION);
        assert!(mixed.assertions.iter().any(|a| {
            a.fdi_code.as_deref() == Some("36")
                && a.condition == Some(ToothCondition::Caries)
                && a.polarity == AssertionPolarity::Negated
        }));
        assert!(mixed.assertions.iter().any(|a| {
            a.fdi_code.as_deref() == Some("36")
                && a.condition == Some(ToothCondition::Filling)
                && a.polarity == AssertionPolarity::Affirmed
                && a.temporality == AssertionTemporality::Completed
        }));
        assert_eq!(mixed.findings.len(), 1);
        assert_eq!(mixed.findings[0].condition, ToothCondition::Filling);
        assert!(!mixed.findings[0].is_negated);

        // 2. 家属他人表述与本人分离
        let other = p.parse_clinical_text("我妈妈36号牙缺失，我自己没有缺牙", false);
        assert!(other.findings.is_empty());
        assert!(other.assertions.iter().any(|a| {
            a.fdi_code.as_deref() == Some("36") && a.subject == AssertionSubject::Other
        }));

        // 3. 尚未拔除、只咨询、未来计划与同牙冲突
        let not_ext = p.parse_clinical_text("36号牙尚未拔除", false);
        assert!(not_ext.assertions.iter().any(|a| {
            a.fdi_code.as_deref() == Some("36")
                && a.condition == Some(ToothCondition::Missing)
                && a.polarity == AssertionPolarity::Negated
                && a.intent == AssertionIntent::Procedure
        }));
        let q = p.parse_clinical_text("36号牙只咨询种植费用", false);
        assert!(q.findings.is_empty());
        assert!(q.assertions.iter().any(|a| {
            a.fdi_code.as_deref() == Some("36")
                && a.condition.is_none()
                && a.intent == AssertionIntent::Question
        }));
        let conflict = p.parse_clinical_text("36号牙缺牙，36号牙深龋", false);
        assert!(conflict.findings.is_empty());
        assert!(conflict.assertions.iter().all(|a| a.conflict_reason.is_some()));
    }
}
