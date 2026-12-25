//! 权威报价/引用单遍护栏、21 类高敏病史 RBAC 裁剪与双时态 3D 牙位/清洗冲突仲裁状态机。

use aho_corasick::{AhoCorasick, AhoCorasickBuilder};
use dental_fdi::{resolve_fact_condition_from_text, ToothCondition};
use regex::Regex;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::{HashMap, HashSet};
use std::sync::OnceLock;
use std::time::Instant;

// =========================================================================
// 1. 双时态 3D 牙位与清洗冲突仲裁状态机
// =========================================================================

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[repr(u8)]
pub enum AuthorityRank {
    PatientReported = 10,
    ImagingAiDraft = 20,
    DoctorClinicalNote = 30,
    DoctorReleasedTwin = 40,
}

impl AuthorityRank {
    pub fn from_source(
        status: Option<&str>,
        speaker_or_type: Option<&str>,
        captured_by: Option<&str>,
        confidence: f64,
    ) -> Self {
        let st = status.unwrap_or("").trim().to_ascii_uppercase();
        let sp = speaker_or_type.unwrap_or("").trim().to_ascii_uppercase();
        let cap = captured_by.unwrap_or("").trim().to_ascii_uppercase();

        // 铁律 1：RELEASED_TO_PATIENT 恒定享有最高权威，不论最初采集者是否为 IMAGING_AI_AGENT
        if st == "RELEASED_TO_PATIENT" {
            return Self::DoctorReleasedTwin;
        }
        if st == "DOCTOR_REVIEWED" || (st == "CAPTURED" && cap != "IMAGING_AI_AGENT" && !cap.is_empty()) {
            return Self::DoctorClinicalNote;
        }
        if cap == "IMAGING_AI_AGENT" || sp == "IMAGING_AI_AGENT" || st == "CAPTURED" {
            return Self::ImagingAiDraft;
        }
        if sp == "PATIENT" || sp == "PATIENT_REPORTED" || st == "PENDING_REVIEW" || confidence <= 0.65 {
            return Self::PatientReported;
        }
        if st == "VERIFIED" || st == "EXTRACTED" || sp == "DOCTOR" {
            return Self::DoctorClinicalNote;
        }
        Self::PatientReported
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum ReconcileDecision {
    AcceptNew,
    EvolveSupersede,
    ConflictIsolate,
    DeduplicateSkip,
    PlanOnlyNoMutate,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct IncomingClinicalEvent {
    #[serde(default)]
    pub patient_uuid: String,
    pub fdi_code: String,
    #[serde(default)]
    pub condition: Option<String>,
    #[serde(default)]
    pub event_type: String,
    #[serde(default)]
    pub standard_code: Option<String>,
    #[serde(default)]
    pub raw_description: String,
    #[serde(default)]
    pub encounter_date: String,
    #[serde(default)]
    pub content_hash: String,
    #[serde(default)]
    pub speaker_role: String,
    #[serde(default)]
    pub verification_status: String,
    #[serde(default = "default_conf")]
    pub confidence_score: f64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ExistingClinicalEvent {
    #[serde(default)]
    pub event_id: String,
    #[serde(default)]
    pub patient_uuid: String,
    pub fdi_code: String,
    #[serde(default)]
    pub condition: Option<String>,
    #[serde(default)]
    pub event_type: String,
    #[serde(default)]
    pub standard_code: Option<String>,
    #[serde(default)]
    pub raw_description: String,
    #[serde(default)]
    pub encounter_date: String,
    #[serde(default)]
    pub content_hash: String,
    #[serde(default)]
    pub verification_status: String,
    #[serde(default = "default_conf")]
    pub confidence_score: f64,
}

fn default_conf() -> f64 {
    0.8
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ConflictJudgement {
    pub decision: ReconcileDecision,
    pub incoming_rank: AuthorityRank,
    pub existing_rank: Option<AuthorityRank>,
    pub incoming_condition: Option<ToothCondition>,
    pub superseded_event_ids: Vec<String>,
    pub conflict_event_ids: Vec<String>,
    pub reason: String,
    pub elapsed_us: u64,
}

/// 合法临床单向演进判定（编译期枚举穷尽检查）
pub fn is_valid_clinical_evolution(old: ToothCondition, new: ToothCondition) -> bool {
    if old == new {
        return true;
    }
    match old {
        ToothCondition::Healthy | ToothCondition::Suspected => true,
        ToothCondition::Caries => matches!(
            new,
            ToothCondition::Filling
                | ToothCondition::RootCanal
                | ToothCondition::Crown
                | ToothCondition::Missing
                | ToothCondition::Implant
                | ToothCondition::Perio
        ),
        ToothCondition::Filling => matches!(
            new,
            ToothCondition::Caries
                | ToothCondition::RootCanal
                | ToothCondition::Crown
                | ToothCondition::Missing
                | ToothCondition::Implant
                | ToothCondition::Perio
        ),
        ToothCondition::RootCanal => matches!(
            new,
            ToothCondition::Crown | ToothCondition::Missing | ToothCondition::Implant | ToothCondition::Perio
        ),
        ToothCondition::Crown => matches!(
            new,
            ToothCondition::Missing | ToothCondition::Implant | ToothCondition::Perio | ToothCondition::RootCanal
        ),
        ToothCondition::Impacted => matches!(
            new,
            ToothCondition::Missing | ToothCondition::Implant | ToothCondition::Perio | ToothCondition::Caries
        ),
        ToothCondition::Perio => matches!(
            new,
            ToothCondition::Missing
                | ToothCondition::Implant
                | ToothCondition::Caries
                | ToothCondition::Filling
                | ToothCondition::RootCanal
                | ToothCondition::Crown
        ),
        // 不可逆状态：真实缺牙仅允许演进为种植体修复
        ToothCondition::Missing => matches!(new, ToothCondition::Implant),
        // 不可逆状态：种植体仅允许演进为缺牙（植体取出失败）或牙周/种植体周围炎
        ToothCondition::Implant => matches!(new, ToothCondition::Missing | ToothCondition::Perio),
    }
}

/// 严格解析单条事件的牙位状态：仅对明确结构化字段或合格的肯定患者现症返回 `Some(cond)`，绝不自动补为 `HEALTHY`。
/// 返回 `(condition_opt, is_plan_only)`。
pub fn resolve_event_condition_opt(
    explicit_cond: Option<&str>,
    raw_description: &str,
    standard_code: Option<&str>,
    event_type: &str,
) -> (Option<ToothCondition>, bool) {
    if is_plan_event(event_type, standard_code) {
        return (None, true);
    }
    if let Some(c) = explicit_cond.and_then(ToothCondition::from_str_opt) {
        return (Some(c), false);
    }
    resolve_fact_condition_from_text(raw_description, standard_code, Some(event_type), false)
}

fn is_plan_event(event_type: &str, standard_code: Option<&str>) -> bool {
    event_type.trim().eq_ignore_ascii_case("TREATMENT_PLAN")
        || standard_code
            .unwrap_or("")
            .trim()
            .to_ascii_uppercase()
            .starts_with("PLAN_")
}

/// 清洗阶段双时态冲突确定性仲裁状态机（严格落实 4 条临床铁律，且禁止将否定/未知自动补为 HEALTHY）
pub fn judge_bitemporal_conflict(
    incoming: &IncomingClinicalEvent,
    existing_list: &[ExistingClinicalEvent],
) -> ConflictJudgement {
    let t0 = Instant::now();
    let incoming_rank = AuthorityRank::from_source(
        Some(&incoming.verification_status),
        Some(if incoming.speaker_role.is_empty() {
            &incoming.event_type
        } else {
            &incoming.speaker_role
        }),
        None,
        incoming.confidence_score,
    );

    let (in_cond_opt, text_is_plan_only) = resolve_event_condition_opt(
        incoming.condition.as_deref(),
        &incoming.raw_description,
        incoming.standard_code.as_deref(),
        &incoming.event_type,
    );

    // 铁律 2：TREATMENT_PLAN / PLAN_* 或纯计划表述恒返回 PlanOnlyNoMutate，绝不改写当前牙位现症状态
    if text_is_plan_only || is_plan_event(&incoming.event_type, incoming.standard_code.as_deref()) {
        return ConflictJudgement {
            decision: ReconcileDecision::PlanOnlyNoMutate,
            incoming_rank,
            existing_rank: None,
            incoming_condition: None,
            superseded_event_ids: Vec::new(),
            conflict_event_ids: Vec::new(),
            reason: "治疗计划仅记录为计划标签，绝不覆写牙位当前现症状态".to_string(),
            elapsed_us: t0.elapsed().as_micros() as u64,
        };
    }

    let same_site: Vec<&ExistingClinicalEvent> = existing_list
        .iter()
        .filter(|e| {
            e.fdi_code == incoming.fdi_code
                && !e.verification_status.eq_ignore_ascii_case("SUPERSEDED")
                && !e.verification_status.eq_ignore_ascii_case("CONFLICT_PENDING")
                && !is_plan_event(&e.event_type, e.standard_code.as_deref())
        })
        .collect();

    // 若新事件未产生任何可确认的现症断言（例如局部否定、他人表述、纯咨询、无事实文本），严禁自动补 HEALTHY 或改写既往事实
    let Some(in_cond) = in_cond_opt else {
        for ex in &same_site {
            let hash_match = !incoming.content_hash.is_empty()
                && !ex.content_hash.is_empty()
                && incoming.content_hash == ex.content_hash;
            let same_desc = !incoming.raw_description.is_empty() && incoming.raw_description == ex.raw_description;
            if incoming.encounter_date == ex.encounter_date && (hash_match || same_desc) {
                let ex_rank = AuthorityRank::from_source(
                    Some(&ex.verification_status),
                    Some(&ex.event_type),
                    None,
                    ex.confidence_score,
                );
                return ConflictJudgement {
                    decision: ReconcileDecision::DeduplicateSkip,
                    incoming_rank,
                    existing_rank: Some(ex_rank),
                    incoming_condition: None,
                    superseded_event_ids: Vec::new(),
                    conflict_event_ids: Vec::new(),
                    reason: "重复投递且无新增现症断言，幂等跳过".to_string(),
                    elapsed_us: t0.elapsed().as_micros() as u64,
                };
            }
        }
        return ConflictJudgement {
            decision: ReconcileDecision::AcceptNew,
            incoming_rank,
            existing_rank: None,
            incoming_condition: None,
            superseded_event_ids: Vec::new(),
            conflict_event_ids: Vec::new(),
            reason: "未识别到可确认的牙位现症断言（否定/咨询/他人/未知），保留原文证据且不改写既有牙位状态".to_string(),
            elapsed_us: t0.elapsed().as_micros() as u64,
        };
    };

    if same_site.is_empty() {
        return ConflictJudgement {
            decision: ReconcileDecision::AcceptNew,
            incoming_rank,
            existing_rank: None,
            incoming_condition: Some(in_cond),
            superseded_event_ids: Vec::new(),
            conflict_event_ids: Vec::new(),
            reason: "同牙位无既往冲突基线，正常入库".to_string(),
            elapsed_us: t0.elapsed().as_micros() as u64,
        };
    }

    // 铁律 4：相同 (patient_uuid, fdi_code, condition, encounter_date, content_hash) 幂等去重
    for ex in &same_site {
        let (ex_cond_opt, _) = resolve_event_condition_opt(
            ex.condition.as_deref(),
            &ex.raw_description,
            ex.standard_code.as_deref(),
            &ex.event_type,
        );
        let hash_match = !incoming.content_hash.is_empty()
            && !ex.content_hash.is_empty()
            && incoming.content_hash == ex.content_hash;
        let exact_same = (incoming.patient_uuid.is_empty()
            || ex.patient_uuid.is_empty()
            || incoming.patient_uuid == ex.patient_uuid)
            && incoming.encounter_date == ex.encounter_date
            && ex_cond_opt == Some(in_cond)
            && (hash_match || (!incoming.raw_description.is_empty() && incoming.raw_description == ex.raw_description));
        if exact_same {
            let ex_rank = AuthorityRank::from_source(
                Some(&ex.verification_status),
                Some(&ex.event_type),
                None,
                ex.confidence_score,
            );
            return ConflictJudgement {
                decision: ReconcileDecision::DeduplicateSkip,
                incoming_rank,
                existing_rank: Some(ex_rank),
                incoming_condition: Some(in_cond),
                superseded_event_ids: Vec::new(),
                conflict_event_ids: Vec::new(),
                reason: "同患者同牙位同日相同状态与内容哈希重复投递，幂等跳过".to_string(),
                elapsed_us: t0.elapsed().as_micros() as u64,
            };
        }
    }

    // 铁律 3：按权威等级与临床单向演进矩阵判定冲突隔离或合法演进
    let mut max_ex_rank: Option<AuthorityRank> = None;
    let mut conflicts: Vec<String> = Vec::new();
    let mut supersedes: Vec<String> = Vec::new();

    for ex in &same_site {
        let ex_rank = AuthorityRank::from_source(
            Some(&ex.verification_status),
            Some(&ex.event_type),
            None,
            ex.confidence_score,
        );
        if max_ex_rank.is_none_or(|r| ex_rank > r) {
            max_ex_rank = Some(ex_rank);
        }
        let (ex_cond_opt, _) = resolve_event_condition_opt(
            ex.condition.as_deref(),
            &ex.raw_description,
            ex.standard_code.as_deref(),
            &ex.event_type,
        );
        let Some(ex_cond) = ex_cond_opt else {
            continue;
        };
        if ex_cond == ToothCondition::Healthy || in_cond == ToothCondition::Healthy {
            if ex_cond == ToothCondition::Missing && in_cond == ToothCondition::Healthy && incoming_rank <= ex_rank {
                conflicts.push(ex.event_id.clone());
            }
            continue;
        }
        if ex_cond == in_cond {
            continue;
        }
        // 低权威不可挑战/覆写高权威的矛盾状态
        if incoming_rank < ex_rank {
            if !is_valid_clinical_evolution(ex_cond, in_cond) || ex_cond == ToothCondition::Missing {
                conflicts.push(ex.event_id.clone());
            }
            continue;
        }
        // 同级或更高权威：检查是否符合合法单向演进（如 Missing -> Implant, Caries -> Filling/RootCanal）
        if is_valid_clinical_evolution(ex_cond, in_cond) {
            if !ex.event_id.is_empty() {
                supersedes.push(ex.event_id.clone());
            }
        } else {
            conflicts.push(ex.event_id.clone());
        }
    }

    if !conflicts.is_empty() {
        return ConflictJudgement {
            decision: ReconcileDecision::ConflictIsolate,
            incoming_rank,
            existing_rank: max_ex_rank,
            incoming_condition: Some(in_cond),
            superseded_event_ids: Vec::new(),
            conflict_event_ids: conflicts,
            reason: format!(
                "牙位 {} 新状态 {:?} 与既往高权威事实存在不可逆冲突或权限越界，已自动隔离",
                incoming.fdi_code, in_cond
            ),
            elapsed_us: t0.elapsed().as_micros() as u64,
        };
    }

    if !supersedes.is_empty() {
        return ConflictJudgement {
            decision: ReconcileDecision::EvolveSupersede,
            incoming_rank,
            existing_rank: max_ex_rank,
            incoming_condition: Some(in_cond),
            superseded_event_ids: supersedes,
            conflict_event_ids: Vec::new(),
            reason: format!("牙位 {} 满足高权威单向临床演进规则，合法更新为 {:?}", incoming.fdi_code, in_cond),
            elapsed_us: t0.elapsed().as_micros() as u64,
        };
    }

    ConflictJudgement {
        decision: ReconcileDecision::AcceptNew,
        incoming_rank,
        existing_rank: max_ex_rank,
        incoming_condition: Some(in_cond),
        superseded_event_ids: Vec::new(),
        conflict_event_ids: Vec::new(),
        reason: "无时空或权限冲突，正常入库".to_string(),
        elapsed_us: t0.elapsed().as_micros() as u64,
    }
}

// =========================================================================
// 1b. 三端统一的 3D 32 颗牙位状态合并器（消除中台/医师/患者三端分裂）
// =========================================================================

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TwinSnapshotInput {
    #[serde(default)]
    pub snapshot_id: String,
    #[serde(default)]
    pub status: String,
    #[serde(default)]
    pub captured_by_staff_id: Option<String>,
    #[serde(default)]
    pub released_at: Option<String>,
    #[serde(default)]
    pub created_at: Option<String>,
    #[serde(default)]
    pub teeth_state: Vec<TwinToothOverride>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TwinToothOverride {
    pub fdi: String,
    #[serde(default)]
    pub condition: String,
    #[serde(default)]
    pub note: String,
    #[serde(default)]
    pub patient_note: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TwinEventInput {
    pub fdi: String,
    #[serde(default)]
    pub condition: String,
    #[serde(default)]
    pub event_type: String,
    #[serde(default)]
    pub standard_code: Option<String>,
    #[serde(default)]
    pub verification_status: String,
    #[serde(default)]
    pub confidence_score: f64,
    #[serde(default)]
    pub is_conflict: bool,
    #[serde(default)]
    pub is_patient_reported: bool,
    #[serde(default)]
    pub is_verified: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ReconciledToothState {
    pub fdi: String,
    pub condition: ToothCondition,
    pub verified_source: String,
    pub authority_rank: AuthorityRank,
    pub has_conflict: bool,
    pub has_patient_reported: bool,
    pub imaging_note: String,
    pub patient_note: String,
    pub plan_tags: Vec<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ReconciledTwinOutput {
    pub selected_snapshot_id: Option<String>,
    pub selected_snapshot_rank: Option<AuthorityRank>,
    pub teeth: HashMap<String, ReconciledToothState>,
    pub elapsed_us: u64,
}

pub fn reconcile_dental_twin(
    snapshots: &[TwinSnapshotInput],
    events: &[TwinEventInput],
) -> ReconciledTwinOutput {
    let t0 = Instant::now();

    // 铁律 1：选择最高权威快照（RELEASED_TO_PATIENT 恒定最高权威，绝不因 captured_by_staff_id=='IMAGING_AI_AGENT' 被过滤）
    let mut best_snap: Option<(&TwinSnapshotInput, AuthorityRank)> = None;
    for snap in snapshots {
        let rank = AuthorityRank::from_source(
            Some(&snap.status),
            None,
            snap.captured_by_staff_id.as_deref(),
            1.0,
        );
        // 未签发纯 AI 草案（ImagingAiDraft）不自动压过医生历史核验，仅当已签发或人工实拍/复核时作为实体基准
        if rank < AuthorityRank::DoctorClinicalNote {
            continue;
        }
        let replace = match best_snap {
            None => true,
            Some((cur_s, cur_r)) => {
                if rank != cur_r {
                    rank > cur_r
                } else {
                    let new_ts = snap.released_at.as_deref().or(snap.created_at.as_deref()).unwrap_or("");
                    let cur_ts = cur_s.released_at.as_deref().or(cur_s.created_at.as_deref()).unwrap_or("");
                    new_ts > cur_ts
                }
            }
        };
        if replace {
            best_snap = Some((snap, rank));
        }
    }

    let mut snap_map: HashMap<String, &TwinToothOverride> = HashMap::new();
    let mut selected_snapshot_id = None;
    let mut selected_snapshot_rank = None;
    if let Some((s, r)) = best_snap {
        selected_snapshot_id = Some(s.snapshot_id.clone());
        selected_snapshot_rank = Some(r);
        for item in &s.teeth_state {
            snap_map.insert(item.fdi.clone(), item);
        }
    }

    let mut events_by_fdi: HashMap<&str, Vec<&TwinEventInput>> = HashMap::new();
    for ev in events {
        events_by_fdi.entry(ev.fdi.as_str()).or_default().push(ev);
    }

    let mut teeth: HashMap<String, ReconciledToothState> = HashMap::with_capacity(32);
    for q in 1u8..=4 {
        for p in 1u8..=8 {
            let fdi = format!("{q}{p}");
            let mut condition = ToothCondition::Healthy;
            let mut verified_source = "NONE".to_string();
            let mut rank = AuthorityRank::PatientReported;
            let mut has_conflict = false;
            let mut has_patient_reported = false;
            let mut plan_tags: Vec<String> = Vec::new();

            if let Some(evs) = events_by_fdi.get(fdi.as_str()) {
                for ev in evs {
                    if ev.is_conflict {
                        has_conflict = true;
                        continue;
                    }
                    if ev.is_patient_reported {
                        has_patient_reported = true;
                    }
                    // 铁律 2：治疗计划只记标签，不改写现症形态
                    if is_plan_event(&ev.event_type, ev.standard_code.as_deref()) {
                        if let Some(sc) = &ev.standard_code {
                            if !sc.is_empty() && !plan_tags.contains(sc) {
                                plan_tags.push(sc.clone());
                            }
                        }
                        continue;
                    }
                    let inferred = ToothCondition::from_str_opt(&ev.condition)
                        .unwrap_or(ToothCondition::Healthy);
                    if inferred == ToothCondition::Healthy {
                        continue;
                    }
                    if ev.is_verified {
                        if condition == ToothCondition::Missing {
                            if inferred == ToothCondition::Implant {
                                condition = ToothCondition::Implant;
                                verified_source = "CLINICAL_VERIFIED".to_string();
                                rank = AuthorityRank::DoctorClinicalNote;
                            }
                        } else {
                            condition = inferred;
                            verified_source = "CLINICAL_VERIFIED".to_string();
                            rank = AuthorityRank::DoctorClinicalNote;
                        }
                    }
                }

                // 若无已核验状态，允许患者自述作为参考态（绝不覆写已核验事实）
                if condition == ToothCondition::Healthy {
                    for ev in evs {
                        if ev.is_patient_reported
                            && !ev.is_conflict
                            && !is_plan_event(&ev.event_type, ev.standard_code.as_deref())
                        {
                            let inferred = ToothCondition::from_str_opt(&ev.condition)
                                .unwrap_or(ToothCondition::Healthy);
                            if inferred != ToothCondition::Healthy {
                                condition = inferred;
                                verified_source = "PATIENT_REPORTED".to_string();
                                rank = AuthorityRank::PatientReported;
                            }
                        }
                    }
                }
            }

            let mut imaging_note = String::new();
            let mut patient_note = String::new();
            if let Some(ov) = snap_map.get(&fdi) {
                let snap_cond = ToothCondition::from_str_opt(&ov.condition)
                    .unwrap_or(ToothCondition::Healthy);
                condition = snap_cond;
                verified_source = "IMAGING_SCAN".to_string();
                rank = selected_snapshot_rank.unwrap_or(AuthorityRank::DoctorReleasedTwin);
                imaging_note = ov.note.clone();
                patient_note = ov.patient_note.clone();
            } else if selected_snapshot_rank == Some(AuthorityRank::DoctorReleasedTwin)
                && condition != ToothCondition::Healthy
            {
                // 当存在医生已签发全口快照且该牙位未列于异常覆盖集时，以签发快照为准恢复健康态，确保三端 100% 一致
                condition = ToothCondition::Healthy;
                verified_source = "NONE".to_string();
                rank = AuthorityRank::DoctorReleasedTwin;
            }

            teeth.insert(
                fdi.clone(),
                ReconciledToothState {
                    fdi,
                    condition,
                    verified_source,
                    authority_rank: rank,
                    has_conflict,
                    has_patient_reported,
                    imaging_note,
                    patient_note,
                    plan_tags,
                },
            );
        }
    }

    ReconciledTwinOutput {
        selected_snapshot_id,
        selected_snapshot_rank,
        teeth,
        elapsed_us: t0.elapsed().as_micros() as u64,
    }
}

// =========================================================================
// 2. 权威金额与引用单遍核验（替代 guardrails.py 正则与循环）
// =========================================================================

struct GuardRegexes {
    citation_block: Regex,
    raw_code: Regex,
    chunk_code: Regex,
    price_symbol: Regex,
    price_suffix: Regex,
    price_context: Regex,
}

fn guard_regexes() -> &'static GuardRegexes {
    static RE: OnceLock<GuardRegexes> = OnceLock::new();
    RE.get_or_init(|| GuardRegexes {
        citation_block: Regex::new(r"[\[［【]\s*依据\s*[:：]\s*([^\]］】]+)[\]］】]").unwrap(),
        raw_code: Regex::new(r"(?i)(?-u:\b)raw\s*[:：]\s*([0-9a-fA-F\-]{6,36})(?-u:\b)").unwrap(),
        chunk_code: Regex::new(r"(?i)(?-u:\b)chunk\s*[:：]\s*([0-9a-fA-F\-]{6,36})(?-u:\b)").unwrap(),
        price_symbol: Regex::new(r"[¥￥]\s*(\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)")
            .unwrap(),
        price_suffix: Regex::new(
            r"(\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)\s*(?:元|块钱|RMB|CNY)",
        )
        .unwrap(),
        price_context: Regex::new(
            r"(?:报价|价格|活动价|挂牌价|原价|现价|套餐价|费用|实收|金额|单价)[：:约为是仅需只要\s]{0,5}(\d{3,6}(?:\.\d{1,2})?)",
        )
        .unwrap(),
    })
}

const REFUSAL_ACK_KEYWORDS: &[&str] = &[
    "暂无", "未查询到", "没有找到", "无法提供", "无相关记录", "无法报价", "不在本院",
    "未收录", "联系人工", "咨询执业医师", "核实", "拒答", "无可靠依据",
];

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct GuardViolation {
    pub guard: String,
    pub code: String,
    pub message: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub ref_type: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub ref_code: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub in_session_snapshot: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub unmatched_prices: Option<Vec<f64>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub mentioned_prices: Option<Vec<f64>>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PriceCitationVerifyOutput {
    pub passed: bool,
    pub citations_count: usize,
    pub raw_codes: Vec<String>,
    pub chunk_codes: Vec<String>,
    pub mentioned_prices: Vec<f64>,
    pub authoritative_numbers: Vec<f64>,
    pub flags: Vec<String>,
    pub violations: Vec<GuardViolation>,
    pub elapsed_us: u64,
}

fn round2(v: f64) -> f64 {
    (v * 100.0).round() / 100.0
}

pub fn extract_mentioned_prices(text: &str) -> Vec<f64> {
    if !text.as_bytes().iter().any(|b| b.is_ascii_digit()) {
        return Vec::new();
    }
    let re = guard_regexes();
    let bytes = text.as_bytes();
    let mut found: Vec<f64> = Vec::new();
    let mut push_val = |raw: &str| {
        let cleaned = raw.replace(',', "");
        if let Ok(v) = cleaned.parse::<f64>() {
            let rv = round2(v);
            if !found.iter().any(|x| (*x - rv).abs() < 1e-9) {
                found.push(rv);
            }
        }
    };

    for caps in re.price_symbol.captures_iter(text) {
        if let Some(g) = caps.get(1) {
            push_val(g.as_str());
        }
    }
    for caps in re.price_suffix.captures_iter(text) {
        if let Some(g) = caps.get(1) {
            let s = g.start();
            // 复刻 Python `(?<![0-9\-])` 前瞻守卫
            if s > 0 && (bytes[s - 1].is_ascii_digit() || bytes[s - 1] == b'-') {
                continue;
            }
            push_val(g.as_str());
        }
    }
    for caps in re.price_context.captures_iter(text) {
        if let Some(g) = caps.get(1) {
            push_val(g.as_str());
        }
    }
    found
}

fn matches_prefix(short_code: &str, allowed: &[String]) -> bool {
    let low = short_code.to_lowercase();
    allowed.iter().any(|a| a.to_lowercase().starts_with(&low))
}

pub fn verify_prices_and_citations(
    proposed_text: &str,
    auth_numbers: &[f64],
    allowed_raw_ids: Option<&[String]>,
    allowed_chunk_ids: Option<&[String]>,
    has_strict_refusal: bool,
    require_citation: bool,
    strict_price_grounding: bool,
) -> PriceCitationVerifyOutput {
    let t0 = Instant::now();
    let re = guard_regexes();

    let mut citations_count = 0usize;
    let mut raw_codes: Vec<String> = Vec::new();
    let mut chunk_codes: Vec<String> = Vec::new();
    for caps in re.citation_block.captures_iter(proposed_text) {
        citations_count += 1;
        let block = caps.get(1).map_or("", |m| m.as_str());
        for c in re.raw_code.captures_iter(block) {
            if let Some(m) = c.get(1) {
                raw_codes.push(m.as_str().to_string());
            }
        }
        for c in re.chunk_code.captures_iter(block) {
            if let Some(m) = c.get(1) {
                chunk_codes.push(m.as_str().to_string());
            }
        }
    }

    let mut violations: Vec<GuardViolation> = Vec::new();
    let mut flags_set: HashSet<String> = HashSet::new();

    if require_citation && citations_count == 0 {
        flags_set.insert("MISSING_CITATION".to_string());
        violations.push(GuardViolation {
            guard: "CITATION_VERIFIER".to_string(),
            code: "MISSING_CITATION".to_string(),
            message: "回答包含临床或规范依据场景，但缺少任何可验证的 [依据: ...] 溯源标签。".to_string(),
            ref_type: None,
            ref_code: None,
            in_session_snapshot: None,
            unmatched_prices: None,
            mentioned_prices: None,
        });
    }

    if let Some(allowed_raw) = allowed_raw_ids {
        for rc in &raw_codes {
            if !matches_prefix(rc, allowed_raw) {
                flags_set.insert("FORGED_CITATION".to_string());
                violations.push(GuardViolation {
                    guard: "CITATION_VERIFIER".to_string(),
                    code: "FORGED_CITATION".to_string(),
                    message: format!("检测到伪造或越界存证引用 raw:{rc}（会话快照未命中）。"),
                    ref_type: Some("raw_id".to_string()),
                    ref_code: Some(rc.clone()),
                    in_session_snapshot: Some(false),
                    unmatched_prices: None,
                    mentioned_prices: None,
                });
            }
        }
    }

    if let Some(allowed_chunk) = allowed_chunk_ids {
        for cc in &chunk_codes {
            if !matches_prefix(cc, allowed_chunk) {
                flags_set.insert("FORGED_CITATION".to_string());
                violations.push(GuardViolation {
                    guard: "CITATION_VERIFIER".to_string(),
                    code: "FORGED_CITATION".to_string(),
                    message: format!("检测到伪造或已失效知识切片引用 chunk:{cc}（会话快照未命中）。"),
                    ref_type: Some("chunk_id".to_string()),
                    ref_code: Some(cc.clone()),
                    in_session_snapshot: Some(false),
                    unmatched_prices: None,
                    mentioned_prices: None,
                });
            }
        }
    }

    let mentioned_prices = extract_mentioned_prices(proposed_text);
    let auth_values: Vec<f64> = auth_numbers.iter().map(|v| round2(*v)).collect();

    if has_strict_refusal {
        if !mentioned_prices.is_empty() && auth_values.is_empty() {
            flags_set.insert("STRICT_REFUSAL_VIOLATION".to_string());
            violations.push(GuardViolation {
                guard: "PRICE_VERIFIER".to_string(),
                code: "STRICT_REFUSAL_VIOLATION".to_string(),
                message: format!(
                    "上游工具已触发 STRICT_REFUSAL（无匹配记录），严禁编造报价金额 {:?}。",
                    mentioned_prices
                ),
                ref_type: None,
                ref_code: None,
                in_session_snapshot: None,
                unmatched_prices: None,
                mentioned_prices: Some(mentioned_prices.clone()),
            });
        } else if !REFUSAL_ACK_KEYWORDS.iter().any(|kw| proposed_text.contains(kw)) {
            flags_set.insert("STRICT_REFUSAL_VIOLATION".to_string());
            violations.push(GuardViolation {
                guard: "PRICE_VERIFIER".to_string(),
                code: "STRICT_REFUSAL_VIOLATION".to_string(),
                message: "上游工具已触发 STRICT_REFUSAL，但回复未明确向用户告知暂无该记录或需人工核实。".to_string(),
                ref_type: None,
                ref_code: None,
                in_session_snapshot: None,
                unmatched_prices: None,
                mentioned_prices: None,
            });
        }
    }

    if !mentioned_prices.is_empty() {
        if !auth_values.is_empty() {
            let unmatched: Vec<f64> = mentioned_prices
                .iter()
                .copied()
                .filter(|p| !auth_values.iter().any(|av| (*p - *av).abs() <= 0.01))
                .collect();
            if !unmatched.is_empty() {
                flags_set.insert("PRICE_MISMATCH".to_string());
                violations.push(GuardViolation {
                    guard: "PRICE_VERIFIER".to_string(),
                    code: "PRICE_MISMATCH".to_string(),
                    message: format!(
                        "回复中包含未授权/过期/编造金额 {:?}，与权威价目集合 {:?} 不一致。",
                        unmatched, auth_values
                    ),
                    ref_type: None,
                    ref_code: None,
                    in_session_snapshot: None,
                    unmatched_prices: Some(unmatched),
                    mentioned_prices: None,
                });
            }
        } else if strict_price_grounding && !has_strict_refusal {
            flags_set.insert("UNGROUNDED_PRICE".to_string());
            violations.push(GuardViolation {
                guard: "PRICE_VERIFIER".to_string(),
                code: "UNGROUNDED_PRICE".to_string(),
                message: format!(
                    "本次会话未获取到权威价格集合，但回复中给出了无依据报价 {:?}。",
                    mentioned_prices
                ),
                ref_type: None,
                ref_code: None,
                in_session_snapshot: None,
                unmatched_prices: None,
                mentioned_prices: Some(mentioned_prices.clone()),
            });
        }
    }

    let mut flags: Vec<String> = flags_set.into_iter().collect();
    flags.sort();

    PriceCitationVerifyOutput {
        passed: violations.is_empty(),
        citations_count,
        raw_codes,
        chunk_codes,
        mentioned_prices,
        authoritative_numbers: auth_values,
        flags,
        violations,
        elapsed_us: t0.elapsed().as_micros() as u64,
    }
}

// =========================================================================
// 3. 21 类高敏病史 RBAC 一次性 Aho-Corasick 裁剪
// =========================================================================

fn restricted_sensitive_ac() -> &'static AhoCorasick {
    static AC: OnceLock<AhoCorasick> = OnceLock::new();
    AC.get_or_init(|| {
        AhoCorasickBuilder::new()
            .ascii_case_insensitive(true)
            .build([
                "乙型肝炎", "乙肝", "HBV", "丙型肝炎", "丙肝", "HCV", "HIV", "艾滋", "梅毒",
                "肺结核", "活动性结核", "抗抑郁", "抑郁症", "精神分裂", "双相情感", "舍曲林",
                "氟西汀", "帕罗西汀", "文拉法辛", "奥氮平", "RESTRICTED",
            ])
            .unwrap()
    })
}

pub fn contains_restricted_keyword(text: &str) -> bool {
    !text.is_empty() && restricted_sensitive_ac().is_match(text)
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RbacRedactionOutput {
    pub memory_json: String,
    pub rbac_redacted: bool,
    pub operator_role: String,
    pub redacted_events_count: usize,
    pub redacted_conditions_count: usize,
    pub redacted_alerts_count: usize,
    pub needs_summary_rebuild: bool,
    pub flags: Vec<String>,
    pub elapsed_us: u64,
}

pub fn redact_memory_for_role(memory_json: &str, operator_role: &str) -> Result<RbacRedactionOutput, String> {
    let t0 = Instant::now();
    let role_upper = operator_role.trim().to_ascii_uppercase();
    if matches!(role_upper.as_str(), "DOCTOR" | "NURSE" | "ADMIN" | "SYSTEM") {
        return Ok(RbacRedactionOutput {
            memory_json: memory_json.to_string(),
            rbac_redacted: false,
            operator_role: role_upper,
            redacted_events_count: 0,
            redacted_conditions_count: 0,
            redacted_alerts_count: 0,
            needs_summary_rebuild: false,
            flags: Vec::new(),
            elapsed_us: t0.elapsed().as_micros() as u64,
        });
    }

    let mut root: Value =
        serde_json::from_str(memory_json).map_err(|e| format!("解析记忆包 JSON 失败: {e}"))?;

    let mut redacted_cond = 0usize;
    let mut redacted_alert = 0usize;
    let mut redacted_event = 0usize;

    if let Some(obj) = root.as_object_mut() {
        if let Some(l1) = obj.get_mut("l1_profile").and_then(Value::as_object_mut) {
            // 1. 裁剪 systemic_conditions
            if let Some(conds) = l1.get_mut("systemic_conditions").and_then(Value::as_array_mut) {
                let before = conds.len();
                conds.retain(|item| {
                    let sev_restricted = item
                        .get("sensitivity_level")
                        .and_then(Value::as_str)
                        .is_some_and(|s| s.eq_ignore_ascii_case("RESTRICTED"));
                    let blob = item.to_string();
                    !(sev_restricted || contains_restricted_keyword(&blob))
                });
                redacted_cond = before.saturating_sub(conds.len());
            }

            // 2. 裁剪 clinical_alerts
            if let Some(alerts) = l1.get_mut("clinical_alerts").and_then(Value::as_array_mut) {
                let before = alerts.len();
                alerts.retain(|item| {
                    let is_res_code = item
                        .get("code")
                        .and_then(Value::as_str)
                        .is_some_and(|c| c.eq_ignore_ascii_case("RESTRICTED_HISTORY"));
                    let blob = item.to_string();
                    !(is_res_code || contains_restricted_keyword(&blob))
                });
                redacted_alert = before.saturating_sub(alerts.len());
            }
        }

        // 3. 裁剪 recent_events
        if let Some(evs) = obj.get_mut("recent_events").and_then(Value::as_array_mut) {
            let before = evs.len();
            evs.retain(|ev| {
                let is_res = ev
                    .get("sensitivity_level")
                    .and_then(Value::as_str)
                    .is_some_and(|s| s.eq_ignore_ascii_case("RESTRICTED"));
                let desc = ev.get("description").and_then(Value::as_str).unwrap_or("");
                !(is_res || contains_restricted_keyword(desc))
            });
            redacted_event = before.saturating_sub(evs.len());
        }

        // 4. 裁剪 patient_reports
        if let Some(reps) = obj.get_mut("patient_reports").and_then(Value::as_array_mut) {
            reps.retain(|pr| {
                let desc = pr.get("description").and_then(Value::as_str).unwrap_or("");
                !contains_restricted_keyword(desc)
            });
        }
    }

    let summary_has_restricted = root
        .get("l1_profile")
        .and_then(|v| v.get("l1_profile_summary"))
        .and_then(Value::as_str)
        .is_some_and(contains_restricted_keyword);

    let total_redacted = redacted_cond + redacted_alert + redacted_event;
    let needs_summary_rebuild = total_redacted > 0 || summary_has_restricted;
    let flags = if total_redacted > 0 {
        vec!["RBAC_RESTRICTED_REDACTED".to_string()]
    } else {
        Vec::new()
    };

    let out_str =
        serde_json::to_string(&root).map_err(|e| format!("序列化裁剪后记忆包失败: {e}"))?;

    Ok(RbacRedactionOutput {
        memory_json: out_str,
        rbac_redacted: total_redacted > 0,
        operator_role: role_upper,
        redacted_events_count: redacted_event,
        redacted_conditions_count: redacted_cond,
        redacted_alerts_count: redacted_alert,
        needs_summary_rebuild,
        flags,
        elapsed_us: t0.elapsed().as_micros() as u64,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn four_clinical_iron_laws() {
        // 铁律 2：TREATMENT_PLAN 绝不改写现症
        let plan = IncomingClinicalEvent {
            patient_uuid: "p1".into(),
            fdi_code: "36".into(),
            condition: Some("IMPLANT".into()),
            event_type: "TREATMENT_PLAN".into(),
            standard_code: Some("PLAN_IMPLANT".into()),
            raw_description: "治疗方案：36种植一期".into(),
            encounter_date: "2026-12-18".into(),
            content_hash: "h1".into(),
            speaker_role: "DOCTOR".into(),
            verification_status: "VERIFIED".into(),
            confidence_score: 0.95,
        };
        let j_plan = judge_bitemporal_conflict(&plan, &[]);
        assert_eq!(j_plan.decision, ReconcileDecision::PlanOnlyNoMutate);

        // 铁律 3：缺牙后不可逆冲突（患者自述/医生补牙）必须隔离，仅高权威种植可合法演进
        let existing_missing = vec![ExistingClinicalEvent {
            event_id: "ev-1".into(),
            patient_uuid: "p1".into(),
            fdi_code: "36".into(),
            condition: Some("MISSING".into()),
            event_type: "PROCEDURE".into(),
            standard_code: Some("PROC_EXTRACTION".into()),
            raw_description: "36已拔除".into(),
            encounter_date: "2026-01-01".into(),
            content_hash: "h0".into(),
            verification_status: "VERIFIED".into(),
            confidence_score: 0.99,
        }];

        let bad_fill = IncomingClinicalEvent {
            patient_uuid: "p1".into(),
            fdi_code: "36".into(),
            condition: Some("FILLING".into()),
            event_type: "PROCEDURE".into(),
            standard_code: Some("PROC_FILLING".into()),
            raw_description: "36补牙".into(),
            encounter_date: "2026-12-18".into(),
            content_hash: "h2".into(),
            speaker_role: "DOCTOR".into(),
            verification_status: "VERIFIED".into(),
            confidence_score: 0.95,
        };
        assert_eq!(
            judge_bitemporal_conflict(&bad_fill, &existing_missing).decision,
            ReconcileDecision::ConflictIsolate
        );

        let good_implant = IncomingClinicalEvent {
            patient_uuid: "p1".into(),
            fdi_code: "36".into(),
            condition: Some("IMPLANT".into()),
            event_type: "PROCEDURE".into(),
            standard_code: Some("PROC_IMPLANT_STAGE1".into()),
            raw_description: "36植入种植体".into(),
            encounter_date: "2026-12-18".into(),
            content_hash: "h3".into(),
            speaker_role: "DOCTOR".into(),
            verification_status: "VERIFIED".into(),
            confidence_score: 0.95,
        };
        assert_eq!(
            judge_bitemporal_conflict(&good_implant, &existing_missing).decision,
            ReconcileDecision::EvolveSupersede
        );

        // 铁律 1：RELEASED_TO_PATIENT 且 captured_by_staff_id=='IMAGING_AI_AGENT' 恒为最高权威
        let snaps = vec![TwinSnapshotInput {
            snapshot_id: "snap-1".into(),
            status: "RELEASED_TO_PATIENT".into(),
            captured_by_staff_id: Some("IMAGING_AI_AGENT".into()),
            released_at: Some("2026-12-18T10:00:00Z".into()),
            created_at: Some("2026-12-18T09:00:00Z".into()),
            teeth_state: vec![TwinToothOverride {
                fdi: "36".into(),
                condition: "MISSING".into(),
                note: "36真实缺牙".into(),
                patient_note: "左下第一磨牙缺失".into(),
            }],
        }];
        let twin = reconcile_dental_twin(&snaps, &[]);
        assert_eq!(twin.selected_snapshot_id.as_deref(), Some("snap-1"));
        assert_eq!(twin.selected_snapshot_rank, Some(AuthorityRank::DoctorReleasedTwin));
        assert_eq!(twin.teeth["36"].condition, ToothCondition::Missing);
    }

    #[test]
    fn price_citation_and_rbac_guard() {
        let out = verify_prices_and_citations(
            "瑞士士卓曼报价9800元 [依据: SOP-1 | chunk:abcd1234 | raw:ef567890]",
            &[9800.0],
            Some(&["ef567890-1111".to_string()]),
            Some(&["abcd1234-2222".to_string()]),
            false,
            true,
            true,
        );
        assert!(out.passed);
        assert_eq!(out.mentioned_prices, vec![9800.0]);

        let bad = verify_prices_and_citations(
            "特惠价12800元 [依据: SOP-1 | chunk:deadbeef]",
            &[9800.0],
            Some(&[]),
            Some(&["abcd1234".to_string()]),
            false,
            true,
            true,
        );
        assert!(!bad.passed);
        assert!(bad.flags.contains(&"PRICE_MISMATCH".to_string()));
        assert!(bad.flags.contains(&"FORGED_CITATION".to_string()));

        let mem = r#"{"l1_profile":{"systemic_conditions":[{"condition":"乙型肝炎病毒携带","medications":["舍曲林"]},{"condition":"高血压","medications":["氨氯地平"]}],"clinical_alerts":[{"code":"RESTRICTED_HISTORY","note":"乙肝"},{"code":"ALLERGY","note":"青霉素过敏"}],"l1_profile_summary":"乙肝 | 青霉素过敏"},"recent_events":[{"sensitivity_level":"RESTRICTED","description":"抑郁症随访"},{"sensitivity_level":"NORMAL","description":"36补牙"}],"patient_reports":[]}"#;
        let red = redact_memory_for_role(mem, "FRONT_DESK").unwrap();
        assert!(red.rbac_redacted);
        assert_eq!(red.redacted_conditions_count, 1);
        assert_eq!(red.redacted_alerts_count, 1);
        assert_eq!(red.redacted_events_count, 1);
        assert!(red.needs_summary_rebuild);
        assert!(!red.memory_json.contains("舍曲林"));
        assert!(red.memory_json.contains("高血压"));
    }

    #[test]
    fn nullable_fact_resolution_never_autofills_healthy() {
        let existing_fill = vec![ExistingClinicalEvent {
            event_id: "ev-fill".into(),
            patient_uuid: "p2".into(),
            fdi_code: "36".into(),
            condition: Some("FILLING".into()),
            event_type: "PROCEDURE".into(),
            standard_code: Some("PROC_FILLING".into()),
            raw_description: "36号牙已充填".into(),
            encounter_date: "2026-01-01".into(),
            content_hash: "h-fill".into(),
            verification_status: "VERIFIED".into(),
            confidence_score: 0.95,
        }];

        for text in [
            "36号牙尚未拔除",
            "36号牙未见龋坏",
            "36号牙只咨询种植费用",
            "我妈妈36号牙缺失",
        ] {
            let inc = IncomingClinicalEvent {
                patient_uuid: "p2".into(),
                fdi_code: "36".into(),
                condition: None,
                event_type: "PATIENT_REPORTED".into(),
                standard_code: None,
                raw_description: text.into(),
                encounter_date: "2026-06-01".into(),
                content_hash: "h-neg".into(),
                speaker_role: "PATIENT".into(),
                verification_status: "PENDING_REVIEW".into(),
                confidence_score: 0.55,
            };
            let j = judge_bitemporal_conflict(&inc, &existing_fill);
            assert_eq!(j.incoming_condition, None, "文本不应被误推为现症或 HEALTHY: {text}");
            assert_ne!(j.decision, ReconcileDecision::EvolveSupersede);
        }

        let plan_text_ev = IncomingClinicalEvent {
            patient_uuid: "p2".into(),
            fdi_code: "48".into(),
            condition: None,
            event_type: "EXAM".into(),
            standard_code: None,
            raw_description: "下周再拔除48号牙".into(),
            encounter_date: "2026-06-01".into(),
            content_hash: "h-plan-48".into(),
            speaker_role: "DOCTOR".into(),
            verification_status: "VERIFIED".into(),
            confidence_score: 0.9,
        };
        let jp = judge_bitemporal_conflict(&plan_text_ev, &existing_fill);
        assert_eq!(jp.decision, ReconcileDecision::PlanOnlyNoMutate);
        assert_eq!(jp.incoming_condition, None);
    }
}
