//! owner: service-core agent
//!
//! Readiness: what Rubban needs, checked now (012 R8), behind `rub doctor` and
//! `GET /api/v1/readiness`. Nothing under Claude Code's folder is opened or listed; whatever
//! cannot be checked is `unknown`, never a pass. Every value is a language-neutral code.

use std::path::{Path, PathBuf};
use std::time::Duration;

use chrono::{DateTime, SecondsFormat, Utc};
use rubban_core::config::models::{self as cfg, Hosts, Listen, Service, Workspace};
use rubban_core::discovery::candidates as disc;
use rubban_core::paths::Locations;
use rubban_core::{hostos, versioncheck as vc};
use serde_json::{Value, json};

use crate::runner;

pub const PROBE_TIMEOUT: Duration = Duration::from_secs(3);
pub const SOURCE_SETTINGS: &str = "settings";
pub const SOURCE_SERVICE: &str = "service";
pub const SOURCE_HISTORY: &str = "claude_project_history";
pub const SOURCE_FOLDER: &str = "filesystem";

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CheckResult {
    Found,
    TooOld,
    Missing,
    Unknown,
}

impl CheckResult {
    pub fn as_str(self) -> &'static str {
        match self {
            CheckResult::Found => "found",
            CheckResult::TooOld => "too_old",
            CheckResult::Missing => "missing",
            CheckResult::Unknown => "unknown",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum FolderState {
    Present,
    Missing,
    /// the folder's own permissions do not let Rubban in
    Unreadable,
    /// the permissions allow it but the system said no (macOS privacy)
    Refused,
}

impl FolderState {
    pub fn as_str(self) -> &'static str {
        match self {
            FolderState::Present => "present",
            FolderState::Missing => "missing",
            FolderState::Unreadable => "unreadable",
            FolderState::Refused => "refused",
        }
    }
}

#[derive(Debug, Clone)]
pub struct Folder {
    pub project: String,
    /// "" for the lead
    pub agent: String,
    pub path: PathBuf,
}

pub type Clock<'a> = &'a dyn Fn() -> DateTime<Utc>;

fn stamp(clock: Clock) -> String {
    clock().to_rfc3339_opts(SecondsFormat::Secs, false)
}

fn dotted(v: &[u32]) -> String {
    v.iter().map(u32::to_string).collect::<Vec<_>>().join(".")
}

/// `(missing, None)` off PATH, `(unknown, None)` when it did not answer; else the version text.
pub fn probe_version(tool: &str) -> (CheckResult, Option<String>) {
    let Some(exe) = hostos::which(tool) else { return (CheckResult::Missing, None) };
    let mut argv = vec![exe.to_string_lossy().into_owned()];
    argv.extend(vc::version_args(tool).iter().map(|s| s.to_string()));
    match hostos::run_capture(&argv, None, PROBE_TIMEOUT) {
        Ok(r) if !r.timed_out => {
            let text = if r.stdout.is_empty() { r.stderr } else { r.stdout };
            (CheckResult::Found, Some(text.trim().to_string()))
        }
        _ => (CheckResult::Unknown, None),
    }
}

pub fn tool_check(tool: &str, clock: Clock) -> Value {
    let (probed, output) = probe_version(tool);
    let needed = vc::minimum(tool).unwrap_or(&[]);
    let mut source = vec![tool.to_string()];
    source.extend(vc::version_args(tool).iter().map(|s| s.to_string()));
    let mut line = json!({"id": tool, "result": probed.as_str(), "needed": dotted(needed), "source": source.join(" ")});
    if probed == CheckResult::Found {
        let check = vc::evaluate(tool, output.as_deref());
        match check.found {
            None => line["result"] = json!(CheckResult::Unknown.as_str()),
            Some(f) => {
                line["found"] = json!(dotted(&f));
                line["result"] = json!(if check.status == vc::Status::Ok { "found" } else { "too_old" });
            }
        }
    }
    line["checked_at"] = json!(stamp(clock));
    line
}

fn is_loopback(host: &str) -> bool {
    host == "localhost" || cfg::canonical_ip(host.split('%').next().unwrap_or("")).is_some_and(|ip| ip.is_loopback())
}

/// `loopback`, `private` or `addresses`.
pub fn listening_mode(listen: &Listen) -> &'static str {
    let hosts: Vec<&str> = match &listen.host {
        Hosts::One(h) if h == cfg::PRIVATE => return "private",
        Hosts::One(h) => vec![h.as_str()],
        Hosts::Many(v) => v.iter().map(String::as_str).collect(),
    };
    if hosts.iter().all(|h| is_loopback(h)) { "loopback" } else { "addresses" }
}

pub fn board_check(locs: &Locations, service: &Service, clock: Clock) -> Value {
    let recorded = runner::listening_url(locs);
    json!({
        "id": "listen", "result": "found", "mode": listening_mode(&service.listen),
        "address": recorded.clone().unwrap_or_else(|| runner::board_url(&service.listen)),
        "source": if recorded.is_some() { SOURCE_SERVICE } else { SOURCE_SETTINGS },
        "checked_at": stamp(clock),
    })
}

/// Opens the folder (closing it at once) so a system refusal shows; reads nothing in it.
pub fn folder_state(path: &Path) -> FolderState {
    use std::io::ErrorKind;
    let meta = match std::fs::metadata(path) {
        Ok(m) => m,
        Err(e) if e.kind() == ErrorKind::NotFound || e.raw_os_error() == Some(libc::ENOTDIR) => return FolderState::Missing,
        Err(e) if e.kind() == ErrorKind::PermissionDenied => return FolderState::Refused,
        Err(_) => return FolderState::Unreadable,
    };
    if !meta.is_dir() {
        return FolderState::Missing;
    }
    let Ok(c) = std::ffi::CString::new(path.as_os_str().as_encoded_bytes()) else { return FolderState::Unreadable };
    // SAFETY: a valid NUL-terminated path.
    if unsafe { libc::access(c.as_ptr(), libc::R_OK | libc::X_OK) } != 0 {
        return FolderState::Unreadable;
    }
    match std::fs::read_dir(path) {
        Ok(_) => FolderState::Present,
        Err(e) if e.kind() == ErrorKind::PermissionDenied => FolderState::Refused,
        Err(e) if e.kind() == ErrorKind::NotFound => FolderState::Missing,
        Err(_) => FolderState::Unreadable,
    }
}

/// Every active agent's folder, then the lead's (its chosen folder, else Rubban's own).
pub fn project_folders(locs: &Locations, projects: &[Workspace]) -> Vec<Folder> {
    let mut out = vec![];
    for ws in projects {
        if ws.archived_at.is_some() {
            continue;
        }
        for m in ws.members.iter().filter(|m| m.archived_at.is_none()) {
            out.push(Folder { project: ws.name.clone(), agent: m.name.clone(), path: m.path.clone() });
        }
        if ws.lead.enabled {
            out.push(Folder { project: ws.name.clone(), agent: String::new(), path: ws.lead.folder.clone().unwrap_or_else(|| locs.lead_dir(&ws.name)) });
        }
    }
    out
}

pub fn folder_line(folder: &Folder, claude_dir: Option<&Path>, clock: Clock) -> Value {
    let state = folder_state(&folder.path);
    let seen = disc::seen_state(&folder.path, claude_dir);
    let at = stamp(clock);
    json!({
        "project": folder.project, "agent": folder.agent,
        "kind": if folder.agent.is_empty() { "lead" } else { "agent" },
        "state": state.as_str(), "state_source": SOURCE_FOLDER, "seen_before": seen,
        "source": SOURCE_HISTORY, "observed_at": at, "checked_at": at,
    })
}

/// The readiness report (`GET /readiness`); `projects` is every project to look at.
pub fn readiness(locs: &Locations, service: &Service, projects: &[Workspace], claude_dir: Option<&Path>, clock: Option<Clock>) -> Value {
    let now = || Utc::now();
    let clock: Clock = clock.unwrap_or(&now);
    let checked_at = stamp(clock);
    let groups = json!([
        {"group": "board", "checks": [board_check(locs, service, clock)]},
        {"group": "agents", "checks": [tool_check("claude", clock), tool_check("tmux", clock)]},
    ]);
    let folders: Vec<Value> = project_folders(locs, projects).iter().map(|f| folder_line(f, claude_dir, clock)).collect();
    json!({"checked_at": checked_at, "groups": groups, "folders": folders})
}
