//! Port of src/rubban/versioncheck.py: tool presence, version gates and the sign-in check
//! (research R11, E14; Constitution I, VII).
//!
//! Minimums are the versions every Rubban behaviour was measured on. The sign-in check reads
//! exactly one field, `loggedIn`, from `claude auth status`; nothing else is kept or logged.

use std::sync::OnceLock;
use std::time::Duration;

use regex::Regex;
use serde::Serialize;

use crate::hostos;

pub type Version = Vec<u32>;

pub fn minimum(tool: &str) -> Option<&'static [u32]> {
    match tool {
        "claude" => Some(&[2, 1, 303]),
        "tmux" => Some(&[3, 6]), // 015: re-measured on Ubuntu 26.04 (tmux 3.6)
        _ => None,
    }
}

/// Claude Code capabilities, each with the version it was measured on (research "Spike
/// outcomes"). An action needing one refuses on an older CLI (FR-083).
pub const CAPABILITIES: [(&str, &[u32]); 11] = [
    ("session_id_flag", &[2, 1, 304]),
    ("resume", &[2, 1, 304]),
    ("fork_session", &[2, 1, 304]),
    ("plan_mode", &[2, 1, 304]),
    ("append_prompt_file", &[2, 1, 304]),
    ("worktree", &[2, 1, 304]),
    ("agents_json", &[2, 1, 304]),
    ("bridge_env", &[2, 1, 304]),
    ("image_path_read", &[2, 1, 306]),
    ("typed_compact", &[2, 1, 306]),
    ("statusline_usage", &[2, 1, 306]),
];

pub fn capability(name: &str) -> Option<&'static [u32]> {
    CAPABILITIES.iter().find(|(n, _)| *n == name).map(|(_, v)| *v)
}

const TIMEOUT: Duration = Duration::from_secs(15);

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Status {
    Ok,
    Missing,
    TooOld,
    Unparseable,
}

impl Status {
    pub fn as_str(self) -> &'static str {
        match self {
            Status::Ok => "ok",
            Status::Missing => "missing",
            Status::TooOld => "too_old",
            Status::Unparseable => "unparseable",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ToolCheck {
    pub tool: String,
    pub status: Status,
    pub found: Option<Version>,
    pub required: Version,
}

pub fn parse_version(text: &str) -> Option<Version> {
    static RE: OnceLock<Regex> = OnceLock::new();
    let re = RE.get_or_init(|| Regex::new(r"(\d+)\.(\d+)(?:\.(\d+))?").unwrap());
    let c = re.captures(text)?;
    // All digits, so the only parse failure is overflow: keep the part, as large as it gets.
    Some(c.iter().skip(1).flatten().map(|m| m.as_str().parse().unwrap_or(u32::MAX)).collect())
}

/// Whether `found` is at least `required`; a shorter version counts missing parts as zero.
pub fn meets(found: &[u32], required: &[u32]) -> bool {
    let mut f = found.to_vec();
    while f.len() < required.len() {
        f.push(0);
    }
    f.as_slice() >= required
}

pub fn evaluate(tool: &str, version_output: Option<&str>) -> ToolCheck {
    let required = minimum(tool).unwrap_or(&[]).to_vec();
    let (status, found) = match version_output {
        None => (Status::Missing, None),
        Some(out) => match parse_version(out) {
            None => (Status::Unparseable, None),
            Some(v) => (if meets(&v, &required) { Status::Ok } else { Status::TooOld }, Some(v)),
        },
    };
    ToolCheck { tool: tool.into(), status, found, required }
}

/// The argv each tool prints its version with (no shell; also used by service/readiness).
pub fn version_args(tool: &str) -> &'static [&'static str] {
    match tool {
        "claude" => &["--version"],
        "tmux" => &["-V"],
        _ => &[],
    }
}

fn version_output(tool: &str) -> Option<String> {
    let exe = hostos::which(tool)?;
    let mut argv = vec![exe.to_string_lossy().into_owned()];
    argv.extend(version_args(tool).iter().map(|s| s.to_string()));
    match hostos::run_capture(&argv, None, TIMEOUT) {
        Ok(r) if !r.timed_out => {
            let out = if r.stdout.is_empty() { r.stderr } else { r.stdout };
            Some(out.trim().to_string())
        }
        _ => Some(String::new()), // present but unusable -> Unparseable, never a pass
    }
}

pub fn check_tool(tool: &str) -> ToolCheck {
    evaluate(tool, version_output(tool).as_deref())
}

/// True only when the installed Claude Code is known and at least the measured minimum.
pub fn supports(cap: &str, claude_version: Option<&[u32]>) -> bool {
    match (claude_version, capability(cap)) {
        (Some(v), Some(req)) => meets(v, req),
        _ => false,
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum SignIn {
    SignedIn,
    SignedOut,
    Unknown,
}

impl SignIn {
    pub fn as_str(self) -> &'static str {
        match self {
            SignIn::SignedIn => "signed_in",
            SignIn::SignedOut => "signed_out",
            SignIn::Unknown => "unknown",
        }
    }
}

/// Read only `loggedIn`; everything else in the output is ignored and discarded.
pub fn parse_auth_status(output: &str) -> SignIn {
    match serde_json::from_str::<serde_json::Value>(output) {
        Ok(serde_json::Value::Object(m)) => match m.get("loggedIn") {
            Some(serde_json::Value::Bool(true)) => SignIn::SignedIn,
            Some(serde_json::Value::Bool(false)) => SignIn::SignedOut,
            _ => SignIn::Unknown,
        },
        _ => SignIn::Unknown,
    }
}

pub fn check_sign_in() -> SignIn {
    let Some(exe) = hostos::which("claude") else { return SignIn::Unknown };
    let argv = [exe.to_string_lossy().into_owned(), "auth".into(), "status".into(), "--json".into()];
    match hostos::run_capture(&argv, None, TIMEOUT) {
        Ok(r) if !r.timed_out => parse_auth_status(&r.stdout), // r dropped here: account details go
        _ => SignIn::Unknown,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn gates() {
        assert_eq!(parse_version("tmux 3.6a"), Some(vec![3, 6]));
        assert!(meets(&[2, 1], &[2, 1, 0]) && !meets(&[2, 1, 303], &[2, 1, 304]));
        assert_eq!(evaluate("claude", Some("2.1.302 (Claude Code)")).status, Status::TooOld);
        assert!(!supports("resume", None) && supports("resume", Some(&[2, 1, 310])));
        assert_eq!(parse_auth_status(r#"{"loggedIn": true, "email": "x"}"#), SignIn::SignedIn);
    }
}
