//! Port of src/rubban/discovery/observe.py: folder observations (012 FR-013, FR-018).
//!
//! What an agent's (or a chosen lead folder's) folder looks like now: whether it is there, its
//! signals, the inherited instruction files with whether each was decided, and whether Claude
//! Code ran there before. An observation never changes the baseline (FR-018). Read-only.

use std::collections::{HashMap, HashSet};
use std::path::{Path, PathBuf};

use serde::Serialize;
use serde_json::{Value, json};

use super::candidates as disc;
use super::inheritance as inh;

/// One inherited file as observed: `{path, decided, excludable}`.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Inherited {
    pub path: String,
    pub decided: bool,
    pub excludable: bool,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Observation {
    pub state: String,
    pub signals: Vec<String>,
    pub inherited: Vec<Inherited>,
    /// yes | no | unknown
    pub seen_before: &'static str,
}

impl Observation {
    pub fn undecided(&self) -> Vec<String> {
        self.inherited.iter().filter(|i| i.excludable && !i.decided).map(|i| i.path.clone()).collect()
    }
}

/// `path` as it is now. `state` is the caller's (`readiness.folder_state`); `kept` the inherited
/// files the owner kept; `decided` the previous observation's decisions by path (None: every
/// file there now counts as decided). A kept file is always decided.
pub fn observe(
    path: &Path,
    state: &str,
    kept: &[PathBuf],
    decided: Option<&HashMap<String, bool>>,
    claude_dir: Option<&Path>,
) -> Observation {
    if state != "present" {
        return Observation { state: state.into(), signals: vec![], inherited: vec![], seen_before: disc::seen_state(path, claude_dir) };
    }
    let keep: HashSet<String> = kept.iter().map(|p| p.to_string_lossy().into_owned()).collect();
    let inherited = inh::scan(path, None, None)
        .into_iter()
        .map(|s| {
            let p = s.path.to_string_lossy().into_owned();
            let was = decided.map(|d| d.get(&p).copied().unwrap_or(false)).unwrap_or(true);
            Inherited { decided: was || keep.contains(&p) || !s.excludable(), excludable: s.excludable(), path: p }
        })
        .collect();
    let signals = disc::signals_for(path, None).into_iter().map(String::from).collect();
    Observation { state: state.into(), signals, inherited, seen_before: disc::seen_state(path, claude_dir) }
}

/// The inherited files of `path` as accepted now (an add, a refresh): every one decided.
pub fn all_decided(path: &Path) -> Vec<Inherited> {
    inh::scan(path, None, None)
        .into_iter()
        .map(|s| Inherited { path: s.path.to_string_lossy().into_owned(), decided: true, excludable: s.excludable() })
        .collect()
}

/// Decisions by path from stored inherited records (JSON objects with `path` and `decided`).
pub fn decisions(inherited: &[Value]) -> HashMap<String, bool> {
    inherited
        .iter()
        .map(|i| {
            let path = match i.get("path") {
                Some(Value::String(s)) => s.clone(),
                Some(v) => v.to_string(),
                None => "None".into(),
            };
            let decided = match i.get("decided") {
                Some(Value::Bool(b)) => *b,
                Some(Value::Null) | None => false,
                Some(Value::Number(n)) => n.as_f64() != Some(0.0),
                Some(Value::String(s)) => !s.is_empty(),
                Some(_) => true,
            };
            (path, decided)
        })
        .collect()
}

/// As `GET /projects/{p}/agents` shows it (contracts/api.md): codes, never prose.
pub fn view(obs: &Observation, detected: &[String], observed_at: &str) -> Value {
    let mut baseline = detected.to_vec();
    baseline.sort();
    let mut sig = obs.signals.clone();
    sig.sort();
    json!({
        "state": obs.state,
        "signals": obs.signals,
        "detected": baseline,
        "signals_changed": obs.state == "present" && sig != baseline,
        "undecided": obs.undecided(),
        "seen_before": obs.seen_before,
        "observed_at": observed_at,
        "source": "filesystem",
    })
}
