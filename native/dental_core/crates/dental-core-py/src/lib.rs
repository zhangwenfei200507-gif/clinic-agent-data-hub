//! `dental_core` PyO3 (`abi3-py311`) 统一原生扩展薄层。
//! 所有计算热点均通过 `py.detach(...)` 释放 GIL，确保多线程高并发 0 阻塞。

use dental_fdi::{ClinicalParseOutput, FdiParser, ASSERTION_SCHEMA_VERSION};
use dental_guard::{
    extract_mentioned_prices as guard_extract_prices,
    judge_bitemporal_conflict as guard_judge_conflict,
    reconcile_dental_twin as guard_reconcile_twin,
    redact_memory_for_role as guard_redact_memory,
    verify_prices_and_citations as guard_verify_prices_and_citations,
    ExistingClinicalEvent, IncomingClinicalEvent, PriceCitationVerifyOutput, TwinEventInput,
    TwinSnapshotInput,
};
use dental_privacy::{
    desensitize_text as priv_desensitize, format_for_audience as priv_format_audience,
    sanitize_json_str as priv_sanitize_json, Audience, DesensitizeResult,
};
use dental_terms::{
    engine_version, rrf_fuse as terms_rrf_fuse, ContraindicationOutput, DictEntry, TermEngine,
    TermLookupOutput,
};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyList};
use std::collections::HashMap;
use std::path::Path;

fn parse_pg_rows(py_rows: Option<&Bound<'_, PyAny>>) -> PyResult<Vec<DictEntry>> {
    let Some(obj) = py_rows else {
        return Ok(Vec::new());
    };
    if obj.is_none() {
        return Ok(Vec::new());
    }
    let mut entries = Vec::new();
    for item in obj.try_iter()? {
        let item = item?;
        let d = item.cast::<PyDict>().map_err(|_| {
            PyValueError::new_err("pg_dictionaries 元素必须为 dict（含 code_system/code_value/display_name_zh/aliases）")
        })?;
        let system: String = d
            .get_item("code_system")?
            .or(d.get_item("system")?)
            .map(|v| v.extract::<String>())
            .transpose()?
            .unwrap_or_default();
        let code: String = d
            .get_item("code_value")?
            .or(d.get_item("code")?)
            .map(|v| v.extract::<String>())
            .transpose()?
            .unwrap_or_default();
        let display_name_zh: String = d
            .get_item("display_name_zh")?
            .or(d.get_item("label")?)
            .map(|v| v.extract::<String>())
            .transpose()?
            .unwrap_or_default();
        let aliases: Vec<String> = match d.get_item("aliases")? {
            Some(a) if !a.is_none() => a.extract::<Vec<String>>().unwrap_or_default(),
            _ => Vec::new(),
        };
        if !system.is_empty() && !code.is_empty() {
            entries.push(DictEntry {
                system,
                code,
                display_name_zh,
                aliases,
            });
        }
    }
    Ok(entries)
}

fn serde_to_py_json_dict(py: Python<'_>, json_str: &str) -> PyResult<Py<PyAny>> {
    let json_mod = py.import("json")?;
    let loaded = json_mod.call_method1("loads", (json_str,))?;
    Ok(loaded.unbind())
}

// 仅驻留固定的字段名。临床文本、证据和输出值仍随本次调用释放。
fn parse_output_to_py(py: Python<'_>, out: &ClinicalParseOutput) -> PyResult<Py<PyAny>> {
    let d = PyDict::new(py);
    d.set_item(pyo3::intern!(py, "assertion_schema_version"), out.assertion_schema_version)?;
    d.set_item(pyo3::intern!(py, "fdi_codes"), &out.fdi_codes)?;
    d.set_item(pyo3::intern!(py, "surfaces"), &out.surfaces)?;
    d.set_item(pyo3::intern!(py, "clinical_signs"), &out.clinical_signs)?;
    d.set_item(pyo3::intern!(py, "elapsed_us"), out.elapsed_us)?;

    let assertions = PyList::empty(py);
    for a in &out.assertions {
        let ad = PyDict::new(py);
        ad.set_item(pyo3::intern!(py, "fdi_code"), a.fdi_code.as_deref())?;
        ad.set_item(pyo3::intern!(py, "condition"), a.condition.map(|c| c.as_str()))?;
        ad.set_item(pyo3::intern!(py, "subject"), a.subject.as_str())?;
        ad.set_item(pyo3::intern!(py, "polarity"), a.polarity.as_str())?;
        ad.set_item(pyo3::intern!(py, "temporality"), a.temporality.as_str())?;
        ad.set_item(pyo3::intern!(py, "intent"), a.intent.as_str())?;
        ad.set_item(pyo3::intern!(py, "start_byte"), a.start_byte)?;
        ad.set_item(pyo3::intern!(py, "end_byte"), a.end_byte)?;
        ad.set_item(pyo3::intern!(py, "clause_excerpt"), &a.clause_excerpt)?;
        ad.set_item(pyo3::intern!(py, "conflict_reason"), a.conflict_reason.as_deref())?;
        assertions.append(ad)?;
    }
    d.set_item(pyo3::intern!(py, "assertions"), assertions)?;

    let findings = PyList::empty(py);
    for f in &out.findings {
        let fd = PyDict::new(py);
        fd.set_item(pyo3::intern!(py, "fdi_code"), &f.fdi_code)?;
        fd.set_item(pyo3::intern!(py, "condition"), f.condition.as_str())?;
        fd.set_item(pyo3::intern!(py, "is_plan_only"), f.is_plan_only)?;
        fd.set_item(pyo3::intern!(py, "is_negated"), f.is_negated)?;
        fd.set_item(pyo3::intern!(py, "clause_excerpt"), &f.clause_excerpt)?;
        findings.append(fd)?;
    }
    d.set_item(pyo3::intern!(py, "findings"), findings)?;

    let spans = PyList::empty(py);
    for s in &out.spans {
        let sd = PyDict::new(py);
        sd.set_item(pyo3::intern!(py, "fdi_code"), &s.fdi_code)?;
        sd.set_item(pyo3::intern!(py, "raw_token"), &s.raw_token)?;
        sd.set_item(pyo3::intern!(py, "byte_start"), s.byte_start)?;
        sd.set_item(pyo3::intern!(py, "byte_end"), s.byte_end)?;
        sd.set_item("utf16_start", s.utf16_start)?;
        sd.set_item("utf16_end", s.utf16_end)?;
        sd.set_item(pyo3::intern!(py, "condition"), s.condition.map(|c| c.as_str()))?;
        spans.append(sd)?;
    }
    d.set_item(pyo3::intern!(py, "spans"), spans)?;

    let ev_spans = PyList::empty(py);
    for es in &out.evidence_spans {
        let ed = PyDict::new(py);
        ed.set_item(pyo3::intern!(py, "start"), es.start)?;
        ed.set_item(pyo3::intern!(py, "end"), es.end)?;
        ed.set_item(pyo3::intern!(py, "kind"), &es.kind)?;
        if let Some(code) = &es.fdi_code {
            ed.set_item(pyo3::intern!(py, "fdi_code"), code)?;
        }
        ev_spans.append(ed)?;
    }
    d.set_item(pyo3::intern!(py, "evidence_spans"), ev_spans)?;

    Ok(d.into_any().unbind())
}

fn desensitize_to_py(py: Python<'_>, res: &DesensitizeResult) -> PyResult<Py<PyAny>> {
    let d = PyDict::new(py);
    d.set_item(pyo3::intern!(py, "cleaned_text"), &res.cleaned_text)?;
    d.set_item(pyo3::intern!(py, "extracted_phones"), &res.extracted_phones)?;
    d.set_item(pyo3::intern!(py, "extracted_id_cards"), &res.extracted_id_cards)?;
    d.set_item(pyo3::intern!(py, "redacted_count"), res.redacted_count)?;
    Ok(d.into_any().unbind())
}

fn lookup_to_py(py: Python<'_>, out: &TermLookupOutput) -> PyResult<Py<PyAny>> {
    let d = PyDict::new(py);
    d.set_item(pyo3::intern!(py, "engine"), &out.engine)?;
    d.set_item(pyo3::intern!(py, "snapshot_version"), out.snapshot_version)?;
    d.set_item(pyo3::intern!(py, "expanded_terms"), &out.expanded_terms)?;
    d.set_item(pyo3::intern!(py, "elapsed_us"), out.elapsed_us)?;
    let list = PyList::empty(py);
    for m in &out.matches {
        let md = PyDict::new(py);
        md.set_item(pyo3::intern!(py, "system"), &m.system)?;
        md.set_item(pyo3::intern!(py, "code"), &m.code)?;
        md.set_item(pyo3::intern!(py, "label"), &m.label)?;
        md.set_item(pyo3::intern!(py, "score"), m.score)?;
        md.set_item(pyo3::intern!(py, "exact"), m.exact)?;
        list.append(md)?;
    }
    d.set_item(pyo3::intern!(py, "matches"), list)?;
    Ok(d.into_any().unbind())
}

fn contra_to_py(py: Python<'_>, out: &ContraindicationOutput) -> PyResult<Py<PyAny>> {
    let d = PyDict::new(py);
    d.set_item(pyo3::intern!(py, "passed"), out.passed)?;
    d.set_item(pyo3::intern!(py, "flags"), &out.flags)?;
    d.set_item(pyo3::intern!(py, "elapsed_us"), out.elapsed_us)?;
    let list = PyList::empty(py);
    for h in &out.hits {
        let hd = PyDict::new(py);
        hd.set_item(pyo3::intern!(py, "rule_id"), &h.rule_id)?;
        hd.set_item(pyo3::intern!(py, "severity"), &h.severity)?;
        hd.set_item(pyo3::intern!(py, "matched_patient_trigger"), &h.matched_patient_trigger)?;
        hd.set_item(pyo3::intern!(py, "matched_blocked_term"), &h.matched_blocked_term)?;
        hd.set_item(pyo3::intern!(py, "clinical_guidance"), &h.clinical_guidance)?;
        hd.set_item(pyo3::intern!(py, "citation"), &h.citation)?;
        list.append(hd)?;
    }
    d.set_item(pyo3::intern!(py, "hits"), list)?;
    Ok(d.into_any().unbind())
}

fn price_verify_to_py(py: Python<'_>, out: &PriceCitationVerifyOutput) -> PyResult<Py<PyAny>> {
    let d = PyDict::new(py);
    d.set_item(pyo3::intern!(py, "passed"), out.passed)?;
    d.set_item(pyo3::intern!(py, "citations_count"), out.citations_count)?;
    d.set_item(pyo3::intern!(py, "raw_codes"), &out.raw_codes)?;
    d.set_item(pyo3::intern!(py, "chunk_codes"), &out.chunk_codes)?;
    d.set_item(pyo3::intern!(py, "mentioned_prices"), &out.mentioned_prices)?;
    d.set_item(pyo3::intern!(py, "authoritative_numbers"), &out.authoritative_numbers)?;
    d.set_item(pyo3::intern!(py, "flags"), &out.flags)?;
    d.set_item(pyo3::intern!(py, "elapsed_us"), out.elapsed_us)?;
    let list = PyList::empty(py);
    for v in &out.violations {
        let vd = PyDict::new(py);
        vd.set_item(pyo3::intern!(py, "guard"), &v.guard)?;
        vd.set_item(pyo3::intern!(py, "code"), &v.code)?;
        vd.set_item(pyo3::intern!(py, "message"), &v.message)?;
        if let Some(rt) = &v.ref_type {
            vd.set_item(pyo3::intern!(py, "ref_type"), rt)?;
        }
        if let Some(rc) = &v.ref_code {
            vd.set_item(pyo3::intern!(py, "ref_code"), rc)?;
        }
        if let Some(iss) = v.in_session_snapshot {
            vd.set_item(pyo3::intern!(py, "in_session_snapshot"), iss)?;
        }
        if let Some(up) = &v.unmatched_prices {
            vd.set_item(pyo3::intern!(py, "unmatched_prices"), up)?;
        }
        if let Some(mp) = &v.mentioned_prices {
            vd.set_item(pyo3::intern!(py, "mentioned_prices"), mp)?;
        }
        list.append(vd)?;
    }
    d.set_item(pyo3::intern!(py, "violations"), list)?;
    Ok(d.into_any().unbind())
}

#[pyclass(frozen)]
pub struct DentalCoreEngine {
    fdi: FdiParser,
    terms: TermEngine,
}

#[pymethods]
impl DentalCoreEngine {
    #[new]
    #[pyo3(signature = (dicts_dir, rules_path, pg_dictionaries=None))]
    fn new(
        dicts_dir: String,
        rules_path: String,
        pg_dictionaries: Option<&Bound<'_, PyAny>>,
    ) -> PyResult<Self> {
        let pg_rows = parse_pg_rows(pg_dictionaries)?;
        let d_path = Path::new(&dicts_dir);
        let r_path = Path::new(&rules_path);
        let fdi = FdiParser::from_files(
            &d_path.join("fdi_tooth_codes.json"),
            Some(&d_path.join("tooth_surfaces_and_signs.json")),
        )
        .map_err(PyValueError::new_err)?;
        let terms =
            TermEngine::from_files(d_path, r_path, pg_rows).map_err(PyValueError::new_err)?;
        Ok(Self { fdi, terms })
    }

    fn engine_manifest(&self, py: Python<'_>) -> PyResult<Py<PyAny>> {
        let snap = self.terms.snapshot();
        let d = PyDict::new(py);
        d.set_item("engine", "rust_core")?;
        d.set_item("version", engine_version())?;
        d.set_item("assertion_schema_version", ASSERTION_SCHEMA_VERSION)?;
        d.set_item("snapshot_version", snap.version)?;
        d.set_item("total_terms", snap.total_terms)?;
        d.set_item("rules", snap.contra_engine.rules.len())?;
        let mut systems: Vec<String> = snap.tables.keys().cloned().collect();
        systems.sort();
        d.set_item("systems", systems)?;
        Ok(d.into_any().unbind())
    }

    fn signed_exam_text(&self, text: &str) -> String {
        dental_fdi::assertion::signed_exam_text(text)
    }

    #[pyo3(signature = (text, is_treatment_plan=false))]
    fn parse_clinical_text(
        &self,
        py: Python<'_>,
        text: String,
        is_treatment_plan: bool,
    ) -> PyResult<Py<PyAny>> {
        let out = py.detach(|| self.fdi.parse_clinical_text(&text, is_treatment_plan));
        parse_output_to_py(py, &out)
    }

    #[pyo3(signature = (text, include_areas=false))]
    fn extract_fdi_codes(
        &self,
        py: Python<'_>,
        text: String,
        include_areas: bool,
    ) -> Vec<String> {
        py.detach(|| {
            if include_areas {
                self.fdi.extract_fdi_codes_with_areas(&text)
            } else {
                self.fdi.parse_clinical_text(&text, false).fdi_codes
            }
        })
    }

    fn normalize_fdi_token(&self, py: Python<'_>, token: String) -> Option<String> {
        py.detach(|| self.fdi.normalize_token(&token))
    }

    fn is_valid_fdi(&self, py: Python<'_>, code: String) -> bool {
        py.detach(|| self.fdi.is_valid_fdi(&code))
    }

    fn local_description_for_site(&self, py: Python<'_>, text: String, site: String) -> String {
        py.detach(|| self.fdi.local_description_for_site(&text, &site))
    }

    #[pyo3(signature = (text, known_names=None, known_addrs=None))]
    fn desensitize_text(
        &self,
        py: Python<'_>,
        text: String,
        known_names: Option<Vec<String>>,
        known_addrs: Option<Vec<String>>,
    ) -> PyResult<Py<PyAny>> {
        let names = known_names.unwrap_or_default();
        let addrs = known_addrs.unwrap_or_default();
        let res = py.detach(|| priv_desensitize(&text, &names, &addrs));
        desensitize_to_py(py, &res)
    }

    #[pyo3(signature = (raw_json_str, known_names=None, known_addrs=None))]
    fn sanitize_json_str(
        &self,
        py: Python<'_>,
        raw_json_str: String,
        known_names: Option<Vec<String>>,
        known_addrs: Option<Vec<String>>,
    ) -> PyResult<(String, usize)> {
        let names = known_names.unwrap_or_default();
        let addrs = known_addrs.unwrap_or_default();
        py.detach(|| priv_sanitize_json(&raw_json_str, &names, &addrs))
            .map_err(PyValueError::new_err)
    }

    #[pyo3(signature = (text, audience="PATIENT"))]
    fn format_for_audience(
        &self,
        py: Python<'_>,
        text: String,
        audience: &str,
    ) -> (String, usize) {
        let aud = Audience::from_str_lossy(audience);
        py.detach(|| priv_format_audience(&text, aud))
    }

    #[pyo3(signature = (query, limit=12, systems=None))]
    fn lookup_terms(
        &self,
        py: Python<'_>,
        query: String,
        limit: usize,
        systems: Option<Vec<String>>,
    ) -> PyResult<Py<PyAny>> {
        let out = py.detach(|| self.terms.lookup_terms(&query, limit, systems.as_deref()));
        lookup_to_py(py, &out)
    }

    #[pyo3(signature = (system, text, limit=16))]
    fn rank_system(
        &self,
        py: Python<'_>,
        system: String,
        text: String,
        limit: usize,
    ) -> Vec<(usize, String, bool)> {
        py.detach(|| self.terms.rank_system(&system, &text, limit))
    }

    fn named_drug_mentions(&self, py: Python<'_>, text: String) -> HashMap<String, Vec<String>> {
        py.detach(|| self.terms.named_drug_mentions(&text))
    }

    #[pyo3(signature = (patient_risk_text, proposed_text, respect_negation_context=true))]
    fn check_contraindications(
        &self,
        py: Python<'_>,
        patient_risk_text: String,
        proposed_text: String,
        respect_negation_context: bool,
    ) -> PyResult<Py<PyAny>> {
        let out = py.detach(|| {
            self.terms
                .check_contraindications(&patient_risk_text, &proposed_text, respect_negation_context)
        });
        contra_to_py(py, &out)
    }

    #[pyo3(signature = (vec_ranks, fts_ranks, term_boosts=None, k=60.0, top_k=5))]
    fn rrf_fuse(
        &self,
        py: Python<'_>,
        vec_ranks: Vec<(String, usize)>,
        fts_ranks: Vec<(String, usize)>,
        term_boosts: Option<HashMap<String, f64>>,
        k: f64,
        top_k: usize,
    ) -> PyResult<Py<PyAny>> {
        let boosts = term_boosts.unwrap_or_default();
        let items = py.detach(|| terms_rrf_fuse(&vec_ranks, &fts_ranks, &boosts, k, top_k));
        let json_str = serde_json::to_string(&items).map_err(|e| PyValueError::new_err(e.to_string()))?;
        serde_to_py_json_dict(py, &json_str)
    }

    #[pyo3(signature = (new_pg_rows, version=None))]
    fn hot_reload_dictionaries(
        &self,
        py: Python<'_>,
        new_pg_rows: &Bound<'_, PyAny>,
        version: Option<u64>,
    ) -> PyResult<u64> {
        let rows = parse_pg_rows(Some(new_pg_rows))?;
        py.detach(|| self.terms.hot_reload_dictionaries(rows, version))
            .map_err(PyValueError::new_err)
    }

    #[pyo3(signature = (proposed_text, auth_numbers=None, allowed_raw_ids=None, allowed_chunk_ids=None, has_strict_refusal=false, require_citation=false, strict_price_grounding=true))]
    #[allow(clippy::too_many_arguments)]
    fn verify_prices_and_citations(
        &self,
        py: Python<'_>,
        proposed_text: String,
        auth_numbers: Option<Vec<f64>>,
        allowed_raw_ids: Option<Vec<String>>,
        allowed_chunk_ids: Option<Vec<String>>,
        has_strict_refusal: bool,
        require_citation: bool,
        strict_price_grounding: bool,
    ) -> PyResult<Py<PyAny>> {
        let nums = auth_numbers.unwrap_or_default();
        let out = py.detach(|| {
            guard_verify_prices_and_citations(
                &proposed_text,
                &nums,
                allowed_raw_ids.as_deref(),
                allowed_chunk_ids.as_deref(),
                has_strict_refusal,
                require_citation,
                strict_price_grounding,
            )
        });
        price_verify_to_py(py, &out)
    }

    fn extract_mentioned_prices(&self, py: Python<'_>, text: String) -> Vec<f64> {
        py.detach(|| guard_extract_prices(&text))
    }

    #[pyo3(signature = (mem_json, role="FRONT_DESK"))]
    fn redact_memory_for_role(
        &self,
        py: Python<'_>,
        mem_json: String,
        role: &str,
    ) -> PyResult<Py<PyAny>> {
        let role_owned = role.to_string();
        let out = py
            .detach(|| guard_redact_memory(&mem_json, &role_owned))
            .map_err(PyValueError::new_err)?;
        let json_str =
            serde_json::to_string(&out).map_err(|e| PyValueError::new_err(e.to_string()))?;
        serde_to_py_json_dict(py, &json_str)
    }

    fn reconcile_dental_twin(
        &self,
        py: Python<'_>,
        snapshots_json: String,
        events_json: String,
    ) -> PyResult<Py<PyAny>> {
        let out = py
            .detach(|| -> Result<String, String> {
                let snaps: Vec<TwinSnapshotInput> = serde_json::from_str(&snapshots_json)
                    .map_err(|e| format!("snapshots_json 解析失败: {e}"))?;
                let evs: Vec<TwinEventInput> = serde_json::from_str(&events_json)
                    .map_err(|e| format!("events_json 解析失败: {e}"))?;
                let res = guard_reconcile_twin(&snaps, &evs);
                serde_json::to_string(&res).map_err(|e| format!("3D 合并结果序列化失败: {e}"))
            })
            .map_err(PyValueError::new_err)?;
        serde_to_py_json_dict(py, &out)
    }

    fn judge_bitemporal_conflict(
        &self,
        py: Python<'_>,
        incoming_json: String,
        existing_json: String,
    ) -> PyResult<Py<PyAny>> {
        let out = py
            .detach(|| -> Result<String, String> {
                let incoming: IncomingClinicalEvent = serde_json::from_str(&incoming_json)
                    .map_err(|e| format!("incoming_json 解析失败: {e}"))?;
                let existing: Vec<ExistingClinicalEvent> = serde_json::from_str(&existing_json)
                    .map_err(|e| format!("existing_json 解析失败: {e}"))?;
                let res = guard_judge_conflict(&incoming, &existing);
                serde_json::to_string(&res).map_err(|e| format!("双时态仲裁序列化失败: {e}"))
            })
            .map_err(PyValueError::new_err)?;
        serde_to_py_json_dict(py, &out)
    }
}

/// 模块级元数据清单（供 Dockerfile 构建期 fail-fast 冒烟快速校验）
#[pyfunction]
fn engine_manifest(py: Python<'_>) -> PyResult<Py<PyAny>> {
    let d = PyDict::new(py);
    d.set_item("engine", "rust_core")?;
    d.set_item("version", engine_version())?;
    d.set_item("assertion_schema_version", ASSERTION_SCHEMA_VERSION)?;
    d.set_item(
        "crates",
        vec![
            "dental-fdi",
            "dental-privacy",
            "dental-terms",
            "dental-guard",
            "dental-core-py",
        ],
    )?;
    Ok(d.into_any().unbind())
}

#[pyfunction]
#[pyo3(signature = (text, known_names=None, known_addrs=None))]
fn desensitize_text(
    py: Python<'_>,
    text: String,
    known_names: Option<Vec<String>>,
    known_addrs: Option<Vec<String>>,
) -> PyResult<Py<PyAny>> {
    let names = known_names.unwrap_or_default();
    let addrs = known_addrs.unwrap_or_default();
    let res = py.detach(|| priv_desensitize(&text, &names, &addrs));
    desensitize_to_py(py, &res)
}

#[pyfunction]
#[pyo3(signature = (raw_json_str, known_names=None, known_addrs=None))]
fn sanitize_json_str(
    py: Python<'_>,
    raw_json_str: String,
    known_names: Option<Vec<String>>,
    known_addrs: Option<Vec<String>>,
) -> PyResult<(String, usize)> {
    let names = known_names.unwrap_or_default();
    let addrs = known_addrs.unwrap_or_default();
    py.detach(|| priv_sanitize_json(&raw_json_str, &names, &addrs))
        .map_err(PyValueError::new_err)
}

#[pyfunction]
#[pyo3(signature = (text, audience="PATIENT"))]
fn format_for_audience(py: Python<'_>, text: String, audience: &str) -> (String, usize) {
    let aud = Audience::from_str_lossy(audience);
    py.detach(|| priv_format_audience(&text, aud))
}

#[pyfunction]
fn extract_mentioned_prices(py: Python<'_>, text: String) -> Vec<f64> {
    py.detach(|| guard_extract_prices(&text))
}

#[pymodule]
fn dental_core(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_class::<DentalCoreEngine>()?;
    module.add_function(wrap_pyfunction!(engine_manifest, module)?)?;
    module.add_function(wrap_pyfunction!(desensitize_text, module)?)?;
    module.add_function(wrap_pyfunction!(sanitize_json_str, module)?)?;
    module.add_function(wrap_pyfunction!(format_for_audience, module)?)?;
    module.add_function(wrap_pyfunction!(extract_mentioned_prices, module)?)?;
    Ok(())
}
