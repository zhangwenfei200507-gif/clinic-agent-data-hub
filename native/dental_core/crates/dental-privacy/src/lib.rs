//! 单遍分层 PII 脱敏引擎（含 GB 11643-1999 身份证校验码）、JSON 审计树原地脱敏与分受众引用清理。

use aho_corasick::{AhoCorasickBuilder, MatchKind};
use regex::Regex;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::{HashMap, HashSet};
use std::sync::OnceLock;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum Audience {
    Patient,
    Clinician,
    HubAdmin,
}

impl Audience {
    pub fn from_str_lossy(s: &str) -> Self {
        match s.trim().to_ascii_uppercase().as_str() {
            "PATIENT" => Self::Patient,
            "HUB_ADMIN" | "ADMIN" => Self::HubAdmin,
            _ => Self::Clinician,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct DesensitizeResult {
    pub cleaned_text: String,
    pub extracted_phones: Vec<String>,
    pub extracted_id_cards: Vec<String>,
    pub redacted_count: usize,
}

struct PrivacyRegexes {
    id_card_cand: Regex,
    phone_cand: Regex,
    email: Regex,
    address: Regex,
    named_patient: Regex,
    citation_block: Regex,
    orphan_ref: Regex,
    privacy_token: Regex,
    multi_space: Regex,
}

fn privacy_regexes() -> &'static PrivacyRegexes {
    static RE: OnceLock<PrivacyRegexes> = OnceLock::new();
    RE.get_or_init(|| PrivacyRegexes {
        id_card_cand: Regex::new(
            r"(?i)([1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx])",
        )
        .unwrap(),
        phone_cand: Regex::new(r"(?:(?:\+?86)[\s-]*)?(1[3-9](?:[\s-]*\d){9})").unwrap(),
        email: Regex::new(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}").unwrap(),
        address: Regex::new(
            r"(?:家住|地址[:：]?|住)\s*([\p{Han}]{2,12}(?:区|县|路|街|巷|胡同|花园|小区|广场|大厦|公寓)[\p{Han}0-9A-Za-z\-]{1,18}(?:栋|号楼|单元|室|号院|号)?)",
        )
        .unwrap(),
        named_patient: Regex::new(r"(虚拟患者|患者|病人)(\s*)([\p{Han}]{2,4})").unwrap(),
        // 支持半角/全角方括号与跨行内部引用标签
        citation_block: Regex::new(
            r"(?is)\s*[\[［【]\s*(?:依据|来源|chunk|raw)\s*[:：][^\]］】]*[\]］】]",
        )
        .unwrap(),
        orphan_ref: Regex::new(r"(?i)\s*[|｜]?\s*(?-u:\b)(?:chunk|raw)\s*[:：]\s*[a-zA-Z0-9._:-]+")
            .unwrap(),
        privacy_token: Regex::new(
            r"(?i)\[(?:PHONE|ID_CARD|IDCARD|NAME|PER|ADDRESS|ADDR|EMAIL|BANK_CARD|BANKCARD)(?:_\d+|_REDACTED)?\]",
        )
        .unwrap(),
        multi_space: Regex::new(r"[ \t]{2,}").unwrap(),
    })
}

/// 临床高频非人名排除表（严防把“患者建档”“患者自述”“患者档案”误脱敏成 [PER_1]）
fn clinical_non_person_words() -> &'static HashSet<&'static str> {
    static SET: OnceLock<HashSet<&'static str>> = OnceLock::new();
    SET.get_or_init(|| {
        [
            "建档", "档案", "自述", "主诉", "信息", "隐私", "本人", "家属", "知情", "同意",
            "检查", "病史", "情况", "症状", "需求", "反馈", "记录", "编号", "资料", "安全",
            "权利", "就诊", "复诊", "预约", "治疗", "口腔", "健康", "满意", "配合", "情绪",
            "过敏", "用药", "血压", "血糖", "影像", "拍片", "方案", "费用", "账单", "付款",
            "签字", "确认", "评估", "随访", "咨询", "投诉", "转诊", "身份", "状态", "数据",
            "画像", "端", "列表", "管理", "服务", "中心", "入口", "登记", "建档表", "知情书",
            "满意度", "配合度", "同意书", "基本", "基础", "既往", "个人", "现病", "描述",
            "提问", "留言", "回复", "发送", "申请", "预约单", "挂号", "签到", "离院", "候诊",
        ]
        .into_iter()
        .collect()
    })
}

/// 验证中国大陆 18 位公民身份号码 GB 11643-1999 校验码与公历日期合法性
pub fn is_valid_gb11643_id_card(raw: &str) -> bool {
    let b = raw.as_bytes();
    if b.len() != 18 {
        return false;
    }
    if !b[..17].iter().all(|c| c.is_ascii_digit()) {
        return false;
    }
    let last = b[17].to_ascii_uppercase();
    if !(last.is_ascii_digit() || last == b'X') {
        return false;
    }
    // 校验合法省级行政区首位（11-65, 71, 81, 82）
    let prov: u8 = (b[0] - b'0') * 10 + (b[1] - b'0');
    let valid_prov = matches!(
        prov,
        11..=15
            | 21..=23
            | 31..=37
            | 41..=46
            | 50..=54
            | 61..=65
            | 71
            | 81
            | 82
    );
    if !valid_prov {
        return false;
    }
    // 校验公历年月日
    let year: u32 = raw[6..10].parse().unwrap_or(0);
    let month: u32 = raw[10..12].parse().unwrap_or(0);
    let day: u32 = raw[12..14].parse().unwrap_or(0);
    if !(1900..=2099).contains(&year) || !(1..=12).contains(&month) {
        return false;
    }
    let leap = (year % 4 == 0 && year % 100 != 0) || (year % 400 == 0);
    let max_day = match month {
        1 | 3 | 5 | 7 | 8 | 10 | 12 => 31,
        4 | 6 | 9 | 11 => 30,
        2 => {
            if leap {
                29
            } else {
                28
            }
        }
        _ => return false,
    };
    if day < 1 || day > max_day {
        return false;
    }
    // GB 11643-1999 加权求和校验码
    const WEIGHTS: [u32; 17] = [7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2];
    const CHECK_MAP: [u8; 11] = *b"10X98765432";
    let mut sum = 0u32;
    for i in 0..17 {
        sum += u32::from(b[i] - b'0') * WEIGHTS[i];
    }
    CHECK_MAP[(sum % 11) as usize] == last
}

/// 判断 18 位号码前是否存在显式“身份证/证件号”语境（兼顾合成测试身份证号零漏脱）
fn has_explicit_id_context(text: &str, start: usize) -> bool {
    let prefix_slice = &text[..start];
    let tail: String = prefix_slice.chars().rev().take(8).collect::<Vec<_>>().into_iter().rev().collect();
    let trimmed = tail.trim_end_matches(|c: char| c.is_whitespace() || matches!(c, ':' | '：' | '号' | '#'));
    ["身份证", "证件", "身份证明", "ID卡", "IDCARD"]
        .iter()
        .any(|k| trimmed.ends_with(k) || tail.contains("身份证"))
}

/// 单遍分层 PII 脱敏（身份证 -> 手机号 -> 已知姓名/住址 AhoCorasick -> 上下文患者名 -> 门牌住址 -> 邮箱）
pub fn desensitize_text(
    text: &str,
    known_names: &[String],
    known_addresses: &[String],
) -> DesensitizeResult {
    if text.is_empty() {
        return DesensitizeResult {
            cleaned_text: String::new(),
            extracted_phones: Vec::new(),
            extracted_id_cards: Vec::new(),
            redacted_count: 0,
        };
    }

    let re = privacy_regexes();
    let mut redacted_count = 0usize;
    let mut found_ids: Vec<String> = Vec::new();
    let mut found_phones: Vec<String> = Vec::new();

    let has_digit = text.as_bytes().iter().any(|b| b.is_ascii_digit());

    // 1. 18 位身份证号（无数字直接快速短路跳过）
    let step1 = if has_digit {
        let mut out = String::with_capacity(text.len());
        let mut last = 0usize;
        let bytes = text.as_bytes();
        for m in re.id_card_cand.find_iter(text) {
            let s = m.start();
            let e = m.end();
            let left_digit = s > 0 && bytes[s - 1].is_ascii_digit();
            let right_alnum = e < bytes.len() && bytes[e].is_ascii_alphanumeric();
            if left_digit || right_alnum {
                continue;
            }
            let cand = m.as_str();
            if is_valid_gb11643_id_card(cand) || has_explicit_id_context(text, s) {
                out.push_str(&text[last..s]);
                found_ids.push(cand.to_string());
                redacted_count += 1;
                out.push_str(&format!("[IDCARD_{}]", found_ids.len()));
                last = e;
            }
        }
        out.push_str(&text[last..]);
        out
    } else {
        text.to_string()
    };

    // 2. 中国大陆手机号（支持 +86、连字符与空格分隔）
    let step2 = if has_digit {
        let mut out = String::with_capacity(step1.len());
        let mut last = 0usize;
        let b1 = step1.as_bytes();
        for caps in re.phone_cand.captures_iter(&step1) {
            let full = caps.get(0).unwrap();
            let core = caps.get(1).unwrap();
            let s = full.start();
            let e = full.end();
            let left_digit = s > 0 && b1[s - 1].is_ascii_digit();
            let right_digit = e < b1.len() && b1[e].is_ascii_digit();
            if left_digit || right_digit {
                continue;
            }
            let digits: String = core.as_str().chars().filter(|c| c.is_ascii_digit()).collect();
            if digits.len() != 11 {
                continue;
            }
            out.push_str(&step1[last..s]);
            found_phones.push(digits);
            redacted_count += 1;
            out.push_str(&format!("[PHONE_{}]", found_phones.len()));
            last = e;
        }
        out.push_str(&step1[last..]);
        out
    } else {
        step1
    };

    // 3. 已知姓名 & 已知住址：少量目标零分配直替，多目标 AhoCorasick LeftmostLongest 单遍替换
    let mut per_idx = 0usize;
    let mut addr_idx = 0usize;
    let mut known_patterns: Vec<String> = Vec::new();
    let mut known_tags: Vec<(bool, String)> = Vec::new(); // (is_name, pattern)
    let mut seen_known: HashSet<String> = HashSet::new();

    let mut clean_names: Vec<&str> = known_names
        .iter()
        .map(|s| s.trim())
        .filter(|s| s.chars().count() >= 2 && !s.starts_with('['))
        .collect();
    clean_names.sort_by(|a, b| b.len().cmp(&a.len()).then_with(|| a.cmp(b)));
    for nm in clean_names {
        if seen_known.insert(nm.to_string()) {
            known_patterns.push(nm.to_string());
            known_tags.push((true, nm.to_string()));
        }
    }

    let mut clean_addrs: Vec<&str> = known_addresses
        .iter()
        .map(|s| s.trim())
        .filter(|s| s.chars().count() >= 4 && !s.starts_with('['))
        .collect();
    clean_addrs.sort_by(|a, b| b.len().cmp(&a.len()).then_with(|| a.cmp(b)));
    for ad in clean_addrs {
        if seen_known.insert(ad.to_string()) {
            known_patterns.push(ad.to_string());
            known_tags.push((false, ad.to_string()));
        }
    }

    let step3 = if known_patterns.is_empty() {
        step2
    } else if known_patterns.len() <= 4 {
        let mut cur = step2;
        for (is_name, pat) in &known_tags {
            if cur.contains(pat.as_str()) {
                let cnt = cur.matches(pat.as_str()).count();
                redacted_count += cnt;
                let tag = if *is_name {
                    per_idx += 1;
                    format!("[PER_{per_idx}]")
                } else {
                    addr_idx += 1;
                    format!("[ADDR_{addr_idx}]")
                };
                cur = cur.replace(pat.as_str(), &tag);
            }
        }
        cur
    } else {
        let ac = AhoCorasickBuilder::new()
            .match_kind(MatchKind::LeftmostLongest)
            .build(&known_patterns)
            .unwrap();
        let mut out = String::with_capacity(step2.len());
        let mut last = 0usize;
        let mut assigned_per: HashMap<usize, usize> = HashMap::new();
        let mut assigned_addr: HashMap<usize, usize> = HashMap::new();
        for m in ac.find_iter(&step2) {
            let pid = m.pattern().as_usize();
            let (is_name, _) = &known_tags[pid];
            out.push_str(&step2[last..m.start()]);
            redacted_count += 1;
            if *is_name {
                let id = *assigned_per.entry(pid).or_insert_with(|| {
                    per_idx += 1;
                    per_idx
                });
                out.push_str(&format!("[PER_{id}]"));
            } else {
                let id = *assigned_addr.entry(pid).or_insert_with(|| {
                    addr_idx += 1;
                    addr_idx
                });
                out.push_str(&format!("[ADDR_{id}]"));
            }
            last = m.end();
        }
        out.push_str(&step2[last..]);
        out
    };

    // 4. 上下文规则捕获“患者XXX / 虚拟患者XXX / 病人XXX”（无关键词快速跳过）
    let step4 = if step3.contains("患者") || step3.contains("病人") {
        let mut out = String::with_capacity(step3.len());
        let mut last = 0usize;
        let non_person = clinical_non_person_words();
        for caps in re.named_patient.captures_iter(&step3) {
            let full = caps.get(0).unwrap();
            let prefix = caps.get(1).unwrap().as_str();
            let ws = caps.get(2).unwrap().as_str();
            let name_tok = caps.get(3).unwrap().as_str();
            let end = full.end();
            let after_ok = match step3[end..].chars().next() {
                None => true,
                Some(c) if matches!(c, '，' | ',' | '。' | '（' | '(' | '：' | ':' | '；' | ';') || c.is_whitespace() => true,
                _ => false,
            };
            if !after_ok || non_person.contains(name_tok) || non_person.iter().any(|w| name_tok.starts_with(w)) {
                continue;
            }
            out.push_str(&step3[last..full.start()]);
            per_idx += 1;
            redacted_count += 1;
            out.push_str(prefix);
            out.push_str(ws);
            out.push_str(&format!("[PER_{per_idx}]"));
            last = end;
        }
        out.push_str(&step3[last..]);
        out
    } else {
        step3
    };

    // 5. 中文门牌住址模式擦除（无“住/地址”快速跳过）
    let step5 = if step4.contains('住') || step4.contains("地址") {
        let mut out = String::with_capacity(step4.len());
        let mut last = 0usize;
        for caps in re.address.captures_iter(&step4) {
            let full = caps.get(0).unwrap();
            let addr = caps.get(1).unwrap();
            out.push_str(&step4[last..full.start()]);
            let prefix = &step4[full.start()..addr.start()];
            addr_idx += 1;
            redacted_count += 1;
            out.push_str(prefix);
            out.push_str(&format!("[ADDR_{addr_idx}]"));
            last = full.end();
        }
        out.push_str(&step4[last..]);
        out
    } else {
        step4
    };

    // 6. 电子邮箱擦除（无 '@' 快速跳过）
    let step6 = if step5.as_bytes().contains(&b'@') {
        let mut out = String::with_capacity(step5.len());
        let mut last = 0usize;
        for m in re.email.find_iter(&step5) {
            out.push_str(&step5[last..m.start()]);
            out.push_str("[EMAIL_REDACTED]");
            redacted_count += 1;
            last = m.end();
        }
        out.push_str(&step5[last..]);
        out
    } else {
        step5
    };

    DesensitizeResult {
        cleaned_text: step6,
        extracted_phones: found_phones,
        extracted_id_cards: found_ids,
        redacted_count,
    }
}

/// 递归原地脱敏 serde_json::Value 审计树
fn sanitize_json_value(
    val: &mut Value,
    known_names: &[String],
    known_addresses: &[String],
    total_redacted: &mut usize,
) {
    match val {
        Value::String(s) => {
            if !s.is_empty() {
                let res = desensitize_text(s, known_names, known_addresses);
                if res.redacted_count > 0 {
                    *total_redacted += res.redacted_count;
                    *s = res.cleaned_text;
                }
            }
        }
        Value::Array(arr) => {
            for item in arr.iter_mut() {
                sanitize_json_value(item, known_names, known_addresses, total_redacted);
            }
        }
        Value::Object(map) => {
            for (k, v) in map.iter_mut() {
                match k.as_str() {
                    "full_name" => {
                        if !v.is_null() {
                            *v = Value::String("[VAULT_ENCRYPTED_FULL_NAME]".to_string());
                            *total_redacted += 1;
                        }
                    }
                    "phone" => {
                        if !v.is_null() {
                            *v = Value::String("[VAULT_ENCRYPTED_PHONE]".to_string());
                            *total_redacted += 1;
                        }
                    }
                    "id_card" => {
                        if !v.is_null() {
                            *v = Value::String("[VAULT_ENCRYPTED_ID_CARD]".to_string());
                            *total_redacted += 1;
                        }
                    }
                    "birth_date" => {
                        if let Value::String(bs) = v {
                            if !bs.is_empty() {
                                *v = Value::String("[GENERALIZED]".to_string());
                                *total_redacted += 1;
                            }
                        }
                    }
                    _ => sanitize_json_value(v, known_names, known_addresses, total_redacted),
                }
            }
        }
        _ => {}
    }
}

/// 整棵 JSON 审计树脱敏入口（直接返回安全 JSON 字符串与总擦除次数）
pub fn sanitize_json_str(
    raw_json: &str,
    known_names: &[String],
    known_addresses: &[String],
) -> Result<(String, usize), String> {
    let mut val: Value =
        serde_json::from_str(raw_json).map_err(|e| format!("审计 JSON 解析失败: {e}"))?;
    let mut total_redacted = 0usize;
    sanitize_json_value(&mut val, known_names, known_addresses, &mut total_redacted);
    let out = serde_json::to_string(&val).map_err(|e| format!("审计 JSON 序列化失败: {e}"))?;
    Ok((out, total_redacted))
}

/// 分受众输出整形：
/// - `Audience::Patient`: 彻底剥离全部半角/全角内部引用标签及孤立 `chunk:`/`raw:` 短码，并将 `[PHONE_1]` 等占位符友好化；
/// - `Audience::Clinician` / `Audience::HubAdmin`: 保留完整可验证 `[依据: ...]` 溯源标签。
pub fn format_for_audience(text: &str, audience: Audience) -> (String, usize) {
    if text.is_empty() {
        return (String::new(), 0);
    }
    match audience {
        Audience::Clinician | Audience::HubAdmin => (text.to_string(), 0),
        Audience::Patient => {
            let re = privacy_regexes();
            let mut stripped = 0usize;

            let mut s = String::with_capacity(text.len());
            let mut last = 0usize;
            for m in re.citation_block.find_iter(text) {
                s.push_str(&text[last..m.start()]);
                stripped += 1;
                last = m.end();
            }
            s.push_str(&text[last..]);

            let mut s2 = String::with_capacity(s.len());
            let mut last = 0usize;
            for m in re.orphan_ref.find_iter(&s) {
                s2.push_str(&s[last..m.start()]);
                stripped += 1;
                last = m.end();
            }
            s2.push_str(&s[last..]);

            let mut s3 = String::with_capacity(s2.len());
            let mut last = 0usize;
            for m in re.privacy_token.find_iter(&s2) {
                s3.push_str(&s2[last..m.start()]);
                s3.push_str("（隐私信息已隐藏）");
                stripped += 1;
                last = m.end();
            }
            s3.push_str(&s2[last..]);

            // 清理因剥离标签留下的多余行内空格（保留换行结构）
            let cleaned = s3
                .lines()
                .map(|line| re.multi_space.replace_all(line, " ").trim_end().to_string())
                .collect::<Vec<_>>()
                .join("\n")
                .trim()
                .to_string();

            (cleaned, stripped)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn gb11643_validation_and_serial_number_protection() {
        // 合法校验码：11010519491231002X (GB 标准公开测试样例)
        assert!(is_valid_gb11643_id_card("11010519491231002X"));
        // 非法校验码：110105194912310021
        assert!(!is_valid_gb11643_id_card("110105194912310021"));

        // 裸 18 位非法校验码流水号绝不误杀
        let serial = "设备编码 110105199001011234 运行正常";
        let r1 = desensitize_text(serial, &[], &[]);
        assert_eq!(r1.cleaned_text, serial);
        assert_eq!(r1.redacted_count, 0);

        // 真实合法校验码身份证即使裸出现也必须脱敏
        let real_id = "就诊人 11010519491231002X 复诊";
        let r2 = desensitize_text(real_id, &[], &[]);
        assert!(r2.cleaned_text.contains("[IDCARD_1]"));
        assert!(!r2.cleaned_text.contains("11010519491231002X"));

        // 显式“身份证”语境下合成号同样擦除
        let syn_id = "虚拟患者林小测试，手机号+86 139-0000-9191，身份证110101199105129191，住朝阳区虚拟花园3栋";
        let r3 = desensitize_text(syn_id, &["林小测试".to_string()], &[]);
        assert!(r3.cleaned_text.contains("[IDCARD_1]"));
        assert!(r3.cleaned_text.contains("[PHONE_1]"));
        assert!(r3.cleaned_text.contains("[PER_1]"));
        assert!(r3.cleaned_text.contains("[ADDR_1]"));
        assert_eq!(r3.extracted_phones, vec!["13900009191"]);
    }

    #[test]
    fn clinical_words_never_false_redacted() {
        let s = "新患者建档，患者自述36号牙冷热敏感，患者档案已同步。";
        let res = desensitize_text(s, &[], &[]);
        assert_eq!(res.cleaned_text, s);
        assert_eq!(res.redacted_count, 0);
    }

    #[test]
    fn json_tree_and_audience_formatting() {
        let raw = r#"{"full_name":"张三","phone":"13800138000","birth_date":"1990-01-01","note":"张三电话138-0013-8000"}"#;
        let (safe, cnt) = sanitize_json_str(raw, &["张三".to_string()], &[]).unwrap();
        assert!(cnt >= 4);
        assert!(!safe.contains("张三"));
        assert!(!safe.contains("13800138000"));
        assert!(safe.contains("[VAULT_ENCRYPTED_FULL_NAME]"));
        assert!(safe.contains("[GENERALIZED]"));

        let reply = "现行价为 3980 元【依据：SOP-A v2.0 | chunk:abcd1234 | raw:ef567890】，您的手机号[PHONE_1]已登记。";
        let (pat_out, stripped) = format_for_audience(reply, Audience::Patient);
        assert!(stripped >= 2);
        assert!(!pat_out.contains("依据"));
        assert!(!pat_out.contains("chunk:"));
        assert!(!pat_out.contains("[PHONE_1]"));
        assert!(pat_out.contains("（隐私信息已隐藏）"));

        let (doc_out, doc_stripped) = format_for_audience(reply, Audience::Clinician);
        assert_eq!(doc_stripped, 0);
        assert_eq!(doc_out, reply);
    }
}
