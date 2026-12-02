//! owner: service-projects agent
//!
//! Port of service/manage.py: the one writer for project files (012 plan design note 1), shared
//! by the board and the CLI. Every change runs under research R9's lock order (reset barrier
//! shared → `lock.config` → `lock.launching` per agent, sorted, one attempt each), loads the
//! project file inside the locks, checks the revision (`stale`), validates, checks the
//! lifecycle (`agent_live` / `project_live`), writes, and records one `settings_change` row per
//! change. A rename journals `<state>/rename-<ws>.json` → database → file → journal gone.
//! Refusals carry a language-neutral `code` and JSON `params` (Constitution XI).

use std::cell::RefCell;
use std::collections::{BTreeSet, HashMap, HashSet};
use std::path::{Path, PathBuf};
use std::time::Duration;

use chrono::Utc;
use rusqlite::Connection;
use serde_json::{Map, Value, json};
use sha2::{Digest, Sha256};

use rubban_core::config::models::{self as cfg, ConfigError, LocPart, Member, Workspace};
use rubban_core::discovery::{candidates as disc, inheritance as inh, observe as obs_mod, overlaps};
use rubban_core::launch::{lock, tmux};
use rubban_core::paths::{self, LocationError, Locations};
use rubban_core::store::db::{self, StoreError};
use rubban_core::store::{repo, reset};

/// `launch.argv.LEAD_NAME`.
pub const LEAD: &str = "lead";
/// `launch.partner.SUFFIX`: the partner shell's session and lock.
pub const PARTNER_SUFFIX: &str = "_partner";
/// What `edit_member` may change (a name by `rename_member`, a folder by `relocate_member`).
pub const EDITABLE: [&str; 9] = [
    "role", "model", "start_commands", "inherit", "detected", "brief", "worktrees",
    "remote_control", "bypass_permissions",
];
pub const LEAD_EDITABLE: [&str; 4] = ["enabled", "model", "folder", "inherit"];
/// `settings_change.workspace` of a host-wide change (a scan folder).
pub const HOST_WIDE: &str = "";

// contracts/cli.md exit codes.
const USAGE: i32 = 2;
const PRECONDITION: i32 = 3;
const CONFLICT: i32 = 4;

/// code -> (HTTP status, CLI exit code); anything else is a validation code: 400 / 2.
fn code_status(code: &str) -> Option<(u16, i32)> {
    Some(match code {
        "not_found" | "unknown_member" | "scan_folder_unknown" => (404, USAGE),
        "bad_field" | "needs_files" => (400, USAGE),
        "path_missing" | "lead_folder_missing" | "lead_folder_rubban" | "not_a_folder"
        | "rubban_folder" => (400, PRECONDITION),
        "path_taken" => (409, USAGE),
        "path_changed" | "unsafe_location" | "no_agents" | "refused_by_system"
        | "folder_unreadable" => (409, PRECONDITION),
        "outside_scan_folders" => (403, PRECONDITION),
        "stale" | "name_taken" | "prefix_taken" | "name_held" | "agent_live" | "project_live"
        | "liveness_unknown" | "rename_unfinished" | "overlap_unconfirmed" => (409, CONFLICT),
        "resetting" => (503, PRECONDITION),
        _ => return None,
    })
}

/// A refused change: `code` (catalogue key suffix), JSON-safe `params`, and for `stale` the
/// project as it is now (FR-016). `Other` is an unexpected failure (a 500).
#[derive(Debug, thiserror::Error)]
pub enum ManageError {
    #[error("{code}")]
    Refused { code: String, params: Map<String, Value>, current: Option<Box<Workspace>> },
    #[error(transparent)]
    Other(#[from] anyhow::Error),
}

impl ManageError {
    pub fn new(code: &str) -> Self {
        ManageError::Refused { code: code.into(), params: Map::new(), current: None }
    }
    pub fn with(code: &str, params: Value) -> Self {
        let params = match params {
            Value::Object(m) => m,
            _ => Map::new(),
        };
        ManageError::Refused { code: code.into(), params, current: None }
    }
    pub fn code(&self) -> &str {
        match self {
            ManageError::Refused { code, .. } => code,
            ManageError::Other(_) => "internal",
        }
    }
    pub fn params(&self) -> Map<String, Value> {
        match self {
            ManageError::Refused { params, .. } => params.clone(),
            ManageError::Other(_) => Map::new(),
        }
    }
    pub fn current(&self) -> Option<&Workspace> {
        match self {
            ManageError::Refused { current, .. } => current.as_deref(),
            ManageError::Other(_) => None,
        }
    }
    pub fn status(&self) -> u16 {
        match self {
            ManageError::Refused { code, .. } => code_status(code).map_or(400, |c| c.0),
            ManageError::Other(_) => 500,
        }
    }
    /// A rule of the models refused it (FR-012).
    pub fn validation(&self) -> bool {
        matches!(self, ManageError::Refused { code, .. } if code_status(code).is_none())
    }
    pub fn exit_code(&self) -> i32 {
        match self {
            ManageError::Refused { code, .. } => code_status(code).map_or(USAGE, |c| c.1),
            ManageError::Other(_) => 1,
        }
    }
    fn param(mut self, key: &str, value: impl Into<Value>) -> Self {
        if let ManageError::Refused { params, .. } = &mut self {
            params.insert(key.into(), value.into());
        }
        self
    }
}

impl From<StoreError> for ManageError {
    fn from(e: StoreError) -> Self {
        ManageError::Other(e.into())
    }
}
impl From<std::io::Error> for ManageError {
    fn from(e: std::io::Error) -> Self {
        ManageError::Other(e.into())
    }
}

pub type R<T> = Result<T, ManageError>;

/// What a change left (Python `Done`).
#[derive(Debug, Clone, Default)]
pub struct Done {
    pub workspace: Option<Workspace>,
    pub revision: Option<String>,
    /// the member's running threads that keep their earlier settings (FR-014)
    pub live: Vec<Value>,
    /// after a relocation: inherited files to decide again
    pub undecided: Vec<String>,
    /// a new project's overlaps between agents, only told (FR-018a)
    pub overlaps: Vec<Value>,
    /// `clear_records`: what the purge deleted (R10)
    pub deleted: Option<Value>,
}

impl Done {
    fn of(ws: Workspace, rev: String) -> Self {
        Done { workspace: Some(ws), revision: Some(rev), ..Default::default() }
    }
}

/// One overlap the owner confirmed (contracts/api.md `POST /projects`).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Confirmed {
    pub subject: String,
    pub subject_path: String,
    pub project: String,
    pub agent: String,
    pub path: String,
}

fn file(locs: &Locations, project: &str) -> PathBuf {
    locs.workspaces().join(format!("{project}.toml"))
}

fn sha256_hex(data: &[u8]) -> String {
    hex::encode(Sha256::digest(data))
}

/// The project file's revision (FR-016): SHA-256 of its bytes; None when there is no file.
pub fn revision_of(locs: &Locations, project: &str) -> Option<String> {
    std::fs::read(file(locs, project)).ok().map(|d| sha256_hex(&d))
}

fn other(e: impl Into<anyhow::Error>) -> ManageError {
    ManageError::Other(e.into())
}

fn location_error(e: LocationError) -> ManageError {
    match e {
        LocationError::Unsafe(u) => ManageError::with(
            "unsafe_location",
            json!({"reason": u.code, "path": u.path.to_string_lossy()}),
        ),
        LocationError::Io(e) => other(e),
    }
}

// --- locks and loading ---------------------------------------------------------------------------

fn slug(project: &str) -> R<()> {
    if !cfg::slug_re().is_match(project) {
        return Err(ManageError::new("not_found")); // never a path: "../x" names no project
    }
    Ok(())
}

/// Rubban's folders checked against the project's roots before any lock file exists
/// (Constitution II).
fn prepare(locs: &Locations, roots: &[PathBuf]) -> R<()> {
    paths::prepare(locs, roots).map(|_| ()).map_err(location_error)
}

fn roots(locs: &Locations, project: &str) -> Vec<PathBuf> {
    cfg::load_workspace(&file(locs, project), None).map(|w| w.protected_roots()).unwrap_or_default()
}

/// The held locks (dropped together) and the launch locks another start holds now.
struct Locked {
    _guards: Vec<lock::Flock>,
    busy: Vec<String>,
}

fn barrier_error(e: lock::LockError) -> ManageError {
    match e {
        lock::LockError::Resetting(_) => ManageError::new("resetting"),
        e => other(e),
    }
}

/// R9's order: barrier (shared) → `lock.config` → `lock.launching` (sorted, one attempt each).
fn locked(locs: &Locations, project: &str, agents: &[String]) -> R<Locked> {
    let mut guards = vec![lock::reset_barrier(locs, lock::BarrierMode::Shared, false).map_err(barrier_error)?];
    guards.push(lock::config(locs, project).map_err(other)?);
    let names: BTreeSet<&String> = agents.iter().collect();
    let mut busy = vec![];
    for name in names {
        match lock::launching(locs, project, name, Duration::ZERO) {
            Ok(g) => guards.push(g),
            Err(lock::LockError::WorkspaceLocked(_)) => busy.push(name.clone()),
            Err(e) => return Err(other(e)),
        }
    }
    Ok(Locked { _guards: guards, busy })
}

/// The project file as it is now (inside the locks) and its revision, loaded without Rubban's
/// locations so a lead folder that became Rubban's can still be repaired.
fn load(locs: &Locations, project: &str) -> R<(Workspace, String)> {
    let path = file(locs, project);
    let data = match std::fs::read(&path) {
        Ok(d) => d,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Err(ManageError::new("not_found")),
        Err(e) => return Err(other(e)),
    };
    let ws = cfg::load_workspace(&path, None).map_err(config_refusal)?;
    Ok((ws, sha256_hex(&data)))
}

fn config_refusal(e: ConfigError) -> ManageError {
    ManageError::with(&e.code, json!({"detail": e.detail}))
}

fn check_revision(ws: &Workspace, current: &str, expected: Option<&str>) -> R<()> {
    if let Some(exp) = expected
        && exp != current
    {
        return Err(stale(ws, current));
    }
    Ok(())
}

fn stale(ws: &Workspace, rev: &str) -> ManageError {
    let mut params = Map::new();
    params.insert("revision".into(), rev.into());
    ManageError::Refused { code: "stale".into(), params, current: Some(Box::new(ws.clone())) }
}

fn dump(ws: &Workspace) -> Map<String, Value> {
    match serde_json::to_value(ws) {
        Ok(Value::Object(m)) => m,
        _ => Map::new(),
    }
}

fn dump_member(m: &Member) -> Map<String, Value> {
    match serde_json::to_value(m) {
        Ok(Value::Object(m)) => m,
        _ => Map::new(),
    }
}

fn validate(locs: &Locations, data: &Map<String, Value>) -> R<Workspace> {
    let value = Value::Object(data.clone());
    cfg::validate_workspace(&value, Some(locs)).map_err(|e| {
        let mut refused = config_refusal(e.clone());
        for (k, v) in where_(e.loc.as_deref(), data) {
            refused = refused.param(&k, v);
        }
        refused
    })
}

/// Where a validation problem is: `loc` (dotted) and, under `members`, that agent's name as sent.
fn where_(loc: Option<&[LocPart]>, data: &Map<String, Value>) -> Vec<(String, String)> {
    let Some(loc) = loc else { return vec![] };
    let mut out = vec![("loc".to_string(), cfg::loc_str(loc))];
    if let (Some(LocPart::Key(k)), Some(LocPart::Idx(i))) = (loc.first(), loc.get(1))
        && k == "members"
        && let Some(Value::Array(listed)) = data.get("members")
        && let Some(Value::String(name)) = listed.get(*i).and_then(|e| e.get("name"))
    {
        out.push(("member".into(), name.clone()));
    }
    out
}

/// Save (every member given an id first, so the copy returned is the one on disk).
fn write(locs: &Locations, ws: &Workspace) -> R<(Workspace, String)> {
    let ws = cfg::with_ids(ws);
    match cfg::save_workspace(locs, &ws) {
        Ok(_) => {}
        Err(cfg::SaveError::Location(e)) => return Err(location_error(e)),
        Err(cfg::SaveError::Config(e)) => return Err(config_refusal(e)),
    }
    let rev = revision_of(locs, &ws.name).ok_or_else(|| other(anyhow::anyhow!("written file vanished")))?;
    Ok((ws, rev))
}

fn record(conn: &Connection, project: &str, changes: &[(String, Value)], source: &str, user_id: Option<&str>) -> R<()> {
    repo::transaction(conn, || {
        for (key, value) in changes {
            repo::add_settings_change(conn, project, key, value, user_id, None, source)?;
        }
        Ok(())
    })?;
    Ok(())
}

fn open_db(locs: &Locations) -> R<Connection> {
    Ok(db::connect(&locs.database())?)
}

/// A `repo::transaction` whose body refuses with a ManageError.
fn in_tx<T>(conn: &Connection, f: impl FnOnce() -> R<T>) -> R<T> {
    let refused: RefCell<Option<ManageError>> = RefCell::new(None);
    let out = repo::transaction(conn, || match f() {
        Ok(v) => Ok(Some(v)),
        Err(e) => {
            *refused.borrow_mut() = Some(e);
            Err(StoreError::Value("__manage_refused".into()))
        }
    });
    if let Some(e) = refused.into_inner() {
        return Err(e);
    }
    Ok(out?.expect("value on success"))
}

fn member<'a>(ws: &'a Workspace, name: &str) -> R<&'a Member> {
    ws.member(name).ok_or_else(|| ManageError::with("unknown_member", json!({"name": name})))
}

fn with_members(locs: &Locations, ws: &Workspace, members: Vec<Member>) -> R<Workspace> {
    let mut data = dump(ws);
    data.insert("members".into(), Value::Array(members.iter().map(|m| Value::Object(dump_member(m))).collect()));
    validate(locs, &data)
}

fn replace(locs: &Locations, ws: &Workspace, m: Member, name: &str) -> R<Workspace> {
    let members = ws.members.iter().map(|x| if x.name == name { m.clone() } else { x.clone() }).collect();
    with_members(locs, ws, members)
}

fn member_from(data: &Map<String, Value>) -> R<Member> {
    Member::validate(&Value::Object(data.clone()), &[]).map_err(|e| ManageError::new(&e.code))
}

/// FR-012: a project keeps an active agent or the lead.
fn no_agents(ws: &Workspace) -> R<()> {
    if !ws.lead.enabled && !ws.members.iter().any(|m| m.archived_at.is_none()) {
        return Err(ManageError::new("no_agents"));
    }
    Ok(())
}

/// The launch locks of these agents: each one's session and, for a member, its partner shell's.
fn launch_names<S: AsRef<str>>(names: &[S]) -> Vec<String> {
    let mut out = vec![];
    for n in names {
        let n = n.as_ref();
        out.push(n.to_string());
        if n != LEAD {
            out.push(format!("{n}{PARTNER_SUFFIX}"));
        }
    }
    out
}

// --- lifecycle (FR-014, FR-022) ------------------------------------------------------------------

/// What keeps an agent (or a project) from being archived, removed, renamed or moved.
#[derive(Debug, Clone, Default)]
pub struct Activity {
    pub threads: Vec<Value>,
    pub side_windows: Vec<String>,
    pub requests: Vec<String>,
    pub starting: bool,
}

impl Activity {
    pub fn idle(&self) -> bool {
        self.threads.is_empty() && self.side_windows.is_empty() && self.requests.is_empty() && !self.starting
    }
    pub fn params(&self) -> Value {
        json!({"threads": self.threads, "side_windows": self.side_windows,
               "requests": self.requests, "starting": self.starting})
    }
}

/// The agent's live tmux windows; none when tmux is not installed. Any other failure is not
/// "idle" (Principle V).
fn tmux_windows(project: &str, name: &str) -> R<Vec<tmux::Window>> {
    match tmux::windows(&tmux::session_name(project, name)) {
        Ok(ws) => Ok(ws.into_iter().filter(|w| !w.dead).collect()),
        Err(e) if e.code == "tmux_missing" => Ok(vec![]),
        Err(_) => Err(ManageError::with("liveness_unknown", json!({"name": name}))),
    }
}

fn partner_alive(project: &str, name: &str) -> R<bool> {
    let _server = tmux::partner_server();
    match tmux::find(&format!("{}{PARTNER_SUFFIX}", tmux::session_name(project, name))) {
        Ok(found) => Ok(found.is_some()),
        Err(e) if e.code == "tmux_missing" => Ok(false),
        Err(_) => Err(ManageError::with("liveness_unknown", json!({"name": name}))),
    }
}

/// One agent's (`LEAD` for the lead) live or starting work, from the database (unended
/// launches, running threads, pending requests) and tmux (live windows).
pub fn activity(conn: &Connection, project: &str, name: &str, starting: bool) -> R<Activity> {
    let member = if name == LEAD { None } else { Some(name) };
    let mut act = Activity { starting, ..Default::default() };
    let mut seen: HashSet<String> = HashSet::new();
    let thread = |act: &mut Activity, seen: &mut HashSet<String>, conversation: Option<String>, window: Option<String>| -> R<()> {
        let mut r: Option<String> = None;
        if let Some(c) = &conversation {
            if seen.contains(c) {
                return Ok(());
            }
            seen.insert(c.clone());
            r = repo::get_conversation(conn, c)?.map(|c| c.thread_ref);
        }
        act.threads.push(json!({"conversation": conversation, "ref": r, "window": window}));
        Ok(())
    };
    let partner = PARTNER_SUFFIX.trim_start_matches('_');
    let mut windows_with_thread: HashSet<String> = HashSet::new();
    for launch in repo::active_launches(conn, project)? {
        if launch.name() != name {
            continue;
        }
        if launch.side() {
            let shown = if launch.kind == "partner_shell" { partner.to_string() } else { launch.tmux_window.clone() };
            act.side_windows.push(shown);
        } else {
            let c = repo::launch_conversation_of(conn, &launch.id)?;
            thread(&mut act, &mut seen, c, None)?;
            windows_with_thread.insert(launch.tmux_window.clone());
        }
    }
    for c in repo::running_threads(conn, project, member)? {
        thread(&mut act, &mut seen, Some(c.id), None)?;
    }
    for w in tmux_windows(project, name)? {
        if windows_with_thread.contains(&w.name) || act.side_windows.contains(&w.name) {
            continue;
        }
        if w.name == tmux::CLAUDE_WINDOW || w.name.starts_with(cfg::COPY_WINDOW_PREFIX) {
            thread(&mut act, &mut seen, None, Some(w.name.clone()))?; // a live session no record names
        } else {
            act.side_windows.push(w.name.clone());
        }
    }
    if let Some(m) = member {
        if !act.side_windows.iter().any(|w| w == partner) && partner_alive(project, m)? {
            act.side_windows.push(partner.to_string());
        }
        act.requests = repo::pending_agent_requests(conn, project)?
            .into_iter()
            .filter(|r| r.agent == m)
            .map(|r| r.id)
            .collect();
    }
    Ok(act)
}

fn is_starting(busy: &[String], name: &str) -> bool {
    let partner = format!("{name}{PARTNER_SUFFIX}");
    busy.iter().any(|b| b == name || *b == partner)
}

fn refuse_live(conn: &Connection, project: &str, name: &str, busy: &[String]) -> R<()> {
    let act = activity(conn, project, name, is_starting(busy, name))?;
    if !act.idle() {
        let mut err = ManageError::with("agent_live", json!({"name": name}));
        if let Value::Object(p) = act.params() {
            for (k, v) in p {
                err = err.param(&k, v);
            }
        }
        return Err(err);
    }
    Ok(())
}

fn refuse_project_live(conn: &Connection, ws: &Workspace, busy: &[String]) -> R<()> {
    let mut names: BTreeSet<String> = ws.members.iter().map(|m| m.name.clone()).collect();
    names.insert(LEAD.into());
    for l in repo::active_launches(conn, &ws.name)? {
        names.insert(l.name().to_string());
    }
    let mut sessions = vec![];
    for name in names {
        if !activity(conn, &ws.name, &name, is_starting(busy, &name))?.idle() {
            sessions.push(name);
        }
    }
    if !sessions.is_empty() {
        return Err(ManageError::with("project_live", json!({"sessions": sessions})));
    }
    Ok(())
}

/// What runs is only reported here; the change itself is already written.
fn live_threads(conn: &Connection, project: &str, name: &str) -> Vec<Value> {
    activity(conn, project, name, false).map(|a| a.threads).unwrap_or_default()
}

// --- rename journal (research R1, SC-009) --------------------------------------------------------

fn journal(locs: &Locations, project: &str) -> PathBuf {
    locs.state.join(format!("rename-{project}.json"))
}

const DRY_RUN: &str = "__rename_dry_run";

fn sqlite_kind(e: &StoreError) -> &'static str {
    match e {
        StoreError::Sqlite(rusqlite::Error::SqliteFailure(f, _)) if f.code == rusqlite::ErrorCode::ConstraintViolation => "IntegrityError",
        _ => "OperationalError",
    }
}

/// The rename's database step, in one transaction; `dry_run` tries it and rolls back, so a
/// rename that cannot succeed is refused before its journal exists (012 review ERROR-2).
fn rename_db(conn: &Connection, project: &str, entry: &Map<String, Value>, dry_run: bool) -> R<()> {
    let s = |k: &str| entry.get(k).and_then(Value::as_str).unwrap_or_default().to_string();
    let (old, new, agent_id) = (s("old"), s("new"), s("agent_id"));
    let value = json!({"old": old, "new": new});
    let source = if entry.get("source").and_then(Value::as_str) == Some("cli") { "cli" } else { "board" };
    let user_id = entry.get("user_id").and_then(Value::as_str);
    let at = entry.get("at").and_then(Value::as_str).unwrap_or_default().to_string();
    let result = repo::transaction(conn, || {
        repo::rename_agent(conn, project, &old, &new, &agent_id)?;
        let recorded: Option<i64> = conn
            .query_row(
                "SELECT 1 FROM settings_change WHERE workspace = ? AND key = 'member.rename' AND value = ? AND at >= ?",
                rusqlite::params![project, db::py::dumps(&value), at],
                |r| r.get(0),
            )
            .map(Some)
            .or_else(|e| if matches!(e, rusqlite::Error::QueryReturnedNoRows) { Ok(None) } else { Err(e) })?;
        if recorded.is_none() {
            repo::add_settings_change(conn, project, "member.rename", &value, user_id, None, source)?;
        }
        if dry_run {
            return Err(StoreError::Value(DRY_RUN.into()));
        }
        Ok(())
    });
    match result {
        Ok(()) => Ok(()),
        Err(StoreError::Value(v)) if v == DRY_RUN => Ok(()),
        Err(StoreError::AgentName { code, name }) => Err(ManageError::with(&code, json!({"name": name}))),
        Err(e @ StoreError::Sqlite(_)) => Err(ManageError::with(
            "rename_unfinished",
            json!({"project": project, "reason": sqlite_kind(&e)}),
        )),
        Err(e) => Err(e.into()),
    }
}

fn rename_file(locs: &Locations, project: &str, entry: &Map<String, Value>) -> R<()> {
    let (ws, _rev) = load(locs, project)?;
    let s = |k: &str| entry.get(k).and_then(Value::as_str).unwrap_or_default().to_string();
    let (old, new, agent_id) = (s("old"), s("new"), s("agent_id"));
    let Some(current) = ws.members.iter().find(|m| m.id.as_deref() == Some(agent_id.as_str())) else {
        return Ok(()); // the member is gone: nothing left for the file
    };
    if current.name != old {
        return Ok(()); // already renamed
    }
    let mut renamed = current.clone();
    renamed.name = new;
    write(locs, &replace(locs, &ws, renamed, &old)?)?;
    Ok(())
}

/// Finish the project's interrupted rename, if any (the caller holds its config lock).
fn finish(locs: &Locations, conn: &Connection, project: &str) -> R<bool> {
    let path = journal(locs, project);
    let raw = match std::fs::read(&path) {
        Ok(r) => r,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(false),
        Err(e) => return Err(other(e)),
    };
    let entry = match serde_json::from_slice::<Value>(&raw) {
        Ok(Value::Object(m)) if ["old", "new", "agent_id"].iter().all(|k| m.get(*k).is_some_and(Value::is_string)) => m,
        _ => return Err(ManageError::with("rename_unfinished", json!({"project": project}))),
    };
    if let Err(e) = rename_db(conn, project, &entry, false) {
        // e.g. the name taken meanwhile: the journal stays
        return Err(ManageError::with("rename_unfinished", json!({"project": project, "reason": e.code()})));
    }
    rename_file(locs, project, &entry)?;
    let _ = std::fs::remove_file(&path);
    Ok(true)
}

/// Finish every rename an interruption left (research R1). Never fails: a project that cannot
/// be finished keeps its journal, is logged and left out (012 review ERROR-2).
pub fn finish_interrupted_renames(locs: &Locations, project: Option<&str>) -> Vec<String> {
    if !locs.state.is_dir() {
        return vec![];
    }
    let names: Vec<String> = match project {
        Some(p) if !p.is_empty() => vec![p.to_string()],
        _ => match std::fs::read_dir(&locs.state) {
            Ok(rd) => {
                let mut n: Vec<String> = rd
                    .flatten()
                    .filter_map(|e| {
                        let name = e.file_name().to_string_lossy().into_owned();
                        name.strip_prefix("rename-").and_then(|s| s.strip_suffix(".json")).map(str::to_string)
                    })
                    .collect();
                n.sort();
                n
            }
            Err(e) => {
                tracing::warn!("interrupted renames could not be listed: {e}");
                return vec![];
            }
        },
    };
    let mut done = vec![];
    for name in names {
        if !cfg::slug_re().is_match(&name) {
            continue;
        }
        let attempt = (|| -> R<bool> {
            let _l = locked(locs, &name, &[])?;
            let conn = open_db(locs)?;
            finish(locs, &conn, &name)
        })();
        match attempt {
            Ok(true) => done.push(name),
            Ok(false) => {}
            Err(e) => tracing::warn!("the interrupted rename of {name} is not finished: {e}"),
        }
    }
    done
}

// --- the generic change --------------------------------------------------------------------------

/// A project definition's owner settings, flat (`history.max_age_days`, `tools.files`…).
pub fn settings_values(data: &Map<String, Value>) -> Vec<(String, Value)> {
    let mut out: Vec<(String, Value)> = vec![];
    for section in ["history", "board"] {
        let Some(Value::Object(part)) = data.get(section) else { continue };
        for (key, value) in part {
            if key == "tools"
                && let Value::Object(tools) = value
            {
                for (name, on) in tools {
                    out.push((format!("tools.{name}"), on.clone()));
                }
            } else {
                let k = if section == "history" { format!("history.{key}") } else { key.clone() };
                out.push((k, value.clone()));
            }
        }
    }
    for key in ["remote_control", "show_cost"] {
        out.push((key.into(), data.get(key).cloned().unwrap_or(Value::Null)));
    }
    if let Some(Value::Object(t)) = data.get("tickets") {
        for key in ["prefix", "lead_may_add_agents", "folder_limit", "auto_close_days"] {
            out.push((format!("tickets.{key}"), t.get(key).cloned().unwrap_or(Value::Null)));
        }
    }
    if let Some(Value::Object(l)) = data.get("lead") {
        out.push(("lead.remote_control".into(), l.get("remote_control").cloned().unwrap_or(Value::Null)));
    }
    out
}

pub fn settings_diff(old: &Workspace, new: &Workspace) -> Vec<(String, Value)> {
    let before: HashMap<String, Value> = settings_values(&dump(old)).into_iter().collect();
    settings_values(&dump(new))
        .into_iter()
        .filter(|(k, v)| before.get(k).unwrap_or(&Value::Null) != v)
        .collect()
}

/// `prefix_taken`: another project (archived too) uses it, a removed project holds it, or
/// another project numbered conversations under it. Call inside `write_reserving`'s transaction.
fn check_prefix(locs: &Locations, conn: &Connection, ws: &Workspace) -> R<()> {
    let mut all: Vec<Workspace> = vec![];
    for n in cfg::list_workspaces(locs, true) {
        if n == ws.name {
            continue;
        }
        if let Ok(w) = cfg::load_workspace(&file(locs, &n), None) {
            all.push(w);
        }
    }
    all.push(ws.clone());
    let prefix = ws.ticket_prefix();
    let taken = || ManageError::with("prefix_taken", json!({"prefix": prefix}));
    if !cfg::prefix_clashes(&all).is_empty() {
        return Err(taken());
    }
    if let Some(held) = repo::removed_project_holding(conn, "\0", &prefix)?
        && held.name != ws.name
    {
        return Err(taken());
    }
    match repo::transaction(conn, || repo::reserve_prefix(conn, &ws.name, &prefix)) {
        Ok(()) => Ok(()),
        Err(e) if e.is_conversation_error() => Err(taken()),
        Err(e) => Err(e.into()),
    }
}

/// Reserve `ws`'s ticket prefix and write its file, all or nothing.
fn write_reserving(locs: &Locations, conn: &Connection, ws: &Workspace) -> R<(Workspace, String)> {
    in_tx(conn, || {
        check_prefix(locs, conn, ws)?;
        write(locs, ws)
    })
}

/// A `record` for `change_project` that records nothing.
pub fn record_nothing(_old: &Workspace, _new: &Workspace) -> Vec<(String, Value)> {
    vec![]
}

/// Owner settings and presets: `change` edits the definition as plain data (it may refuse);
/// the result goes through every validator. `record_with` lists the rows (None: `settings_diff`).
#[allow(clippy::too_many_arguments)]
pub fn change_project(
    locs: &Locations,
    project: &str,
    change: impl FnOnce(&mut Map<String, Value>) -> R<()>,
    source: &str,
    user_id: Option<&str>,
    revision: Option<&str>,
    record_with: Option<fn(&Workspace, &Workspace) -> Vec<(String, Value)>>,
) -> R<Done> {
    slug(project)?;
    prepare(locs, &roots(locs, project))?;
    let _l = locked(locs, project, &[])?;
    let conn = open_db(locs)?;
    finish(locs, &conn, project)?;
    let (ws, rev) = load(locs, project)?;
    check_revision(&ws, &rev, revision)?;
    let mut data = dump(&ws);
    change(&mut data)?;
    let new = validate(locs, &data)?;
    let (new, rev) = if new.ticket_prefix() != ws.ticket_prefix() { write_reserving(locs, &conn, &new)? } else { write(locs, &new)? };
    let rows = match record_with {
        Some(f) => f(&ws, &new),
        None => settings_diff(&ws, &new),
    };
    record(&conn, project, &rows, source, user_id)?;
    Ok(Done::of(new, rev))
}

// --- members -------------------------------------------------------------------------------------

/// `name_taken` (a current member) or `name_held` (an alias or kept records). `own`: the
/// renamed member's id, whose own former names are free.
fn name_free(conn: &Connection, ws: &Workspace, name: &str, own: Option<&str>) -> R<()> {
    if ws.member(name).is_some() {
        return Err(ManageError::with("name_taken", json!({"name": name})));
    }
    let Some(held) = repo::name_held(conn, &ws.name, name)? else { return Ok(()) };
    if let Some(own) = own
        && held == "alias"
    {
        let ids = HashMap::from([(own.to_string(), "\0".to_string())]);
        if repo::resolve_agent_name(conn, &ws.name, name, &ids)?.as_deref() == Some("\0") {
            return Ok(()); // its own former name: renaming back
        }
    }
    Err(ManageError::with("name_held", json!({"name": name, "reason": held})))
}

/// A member's folder as stored: absolute, links resolved; never inside Rubban's own folders.
fn folder(locs: &Locations, path: &Path) -> R<PathBuf> {
    let path = paths::expand_user(&path.to_string_lossy());
    if !path.is_absolute() {
        return Err(ManageError::with("path_not_absolute", json!({"path": path.to_string_lossy()})));
    }
    let resolved = paths::resolve_path(&path);
    if !resolved.is_dir() {
        return Err(ManageError::with("path_missing", json!({"path": resolved.to_string_lossy()})));
    }
    not_rubbans(locs, &resolved)?;
    Ok(resolved)
}

fn not_rubbans(locs: &Locations, path: &Path) -> R<()> {
    if cfg::lead_folder_is_rubbans(locs, path) {
        return Err(ManageError::with(
            "unsafe_location",
            json!({"reason": "location_inside_protected_tree", "path": path.to_string_lossy()}),
        ));
    }
    Ok(())
}

fn real(path: &Path) -> String {
    repo::canonical_folder(&path.to_string_lossy())
}

fn path_taken(ws: &Workspace, path: &Path, other_than: Option<&str>) -> R<()> {
    let target = real(path);
    if ws.members.iter().any(|x| real(&x.path) == target && Some(x.name.as_str()) != other_than) {
        return Err(ManageError::with("path_taken", json!({"path": path.to_string_lossy()})));
    }
    Ok(())
}

/// Add an agent (FR-011): a new id, a free name, a folder no other member's (from the board,
/// inside a scan folder); an overlap with a lead confirmed.
#[allow(clippy::too_many_arguments)]
pub fn add_member(
    locs: &Locations,
    project: &str,
    data: &Map<String, Value>,
    source: &str,
    user_id: Option<&str>,
    revision: Option<&str>,
    require_scan_folder: bool,
    confirmed: &[Confirmed],
) -> R<Done> {
    slug(project)?;
    let mut m = member_from(data)?;
    let path = folder(locs, &m.path)?;
    let mut r = roots(locs, project);
    r.push(path.clone());
    prepare(locs, &r)?;
    let _l = locked(locs, project, &[])?;
    let conn = open_db(locs)?;
    finish(locs, &conn, project)?;
    if require_scan_folder && not_allowed(&conn, &path, None)? {
        return Err(ManageError::with("outside_scan_folders", json!({"path": m.path.to_string_lossy()})));
    }
    let (ws, rev) = load(locs, project)?;
    check_revision(&ws, &rev, revision)?;
    path_taken(&ws, &path, None)?;
    name_free(&conn, &ws, &m.name, None)?;
    m.path = path.clone();
    m.id = Some(cfg::new_member_id(&ws.members.iter().map(|x| x.id.clone()).collect::<Vec<_>>()));
    m.archived_at = None;
    let mut members = ws.members.clone();
    members.push(m.clone());
    let added = overlaps_of(locs, &with_members(locs, &ws, members)?, &m.name, confirmed)?;
    let (new, rev) = write(locs, &added)?;
    let change = json!({"member": m.name, "path": path.to_string_lossy()});
    record(&conn, project, &[("member.add".into(), change)], source, user_id)?;
    Ok(Done::of(new, rev))
}

/// Change members' settings (`EDITABLE` only, else `bad_field`) in one write. `skip_missing`:
/// a member removed meanwhile is left out. Running threads keep their settings (`Done.live`).
pub fn edit_members(
    locs: &Locations,
    project: &str,
    changes: &[(String, Map<String, Value>)],
    source: &str,
    user_id: Option<&str>,
    revision: Option<&str>,
    skip_missing: bool,
) -> R<Done> {
    slug(project)?;
    for (_, fields) in changes {
        let mut unknown: Vec<&String> = fields.keys().filter(|k| !EDITABLE.contains(&k.as_str())).collect();
        if !unknown.is_empty() {
            unknown.sort();
            return Err(ManageError::with("bad_field", json!({"fields": unknown})));
        }
    }
    prepare(locs, &roots(locs, project))?;
    let _l = locked(locs, project, &[])?;
    let conn = open_db(locs)?;
    finish(locs, &conn, project)?;
    let (ws, rev) = load(locs, project)?;
    check_revision(&ws, &rev, revision)?;
    let mut records: Vec<(String, Value)> = vec![];
    let mut new = ws;
    for (name, fields) in changes {
        let Some(current) = new.member(name) else {
            if skip_missing {
                continue;
            }
            return Err(ManageError::with("unknown_member", json!({"name": name})));
        };
        let before = dump_member(current);
        let mut data = before.clone();
        for (k, v) in fields {
            data.insert(k.clone(), v.clone());
        }
        let updated = member_from(&data)?;
        new = replace(locs, &new, updated, name)?;
        let after = dump_member(member(&new, name)?);
        let diff: Map<String, Value> =
            after.into_iter().filter(|(k, v)| before.get(k) != Some(v)).collect();
        if !diff.is_empty() {
            records.push(("member.edit".into(), json!({"member": name, "changes": diff})));
        }
    }
    let (new, rev) = write(locs, &new)?;
    record(&conn, project, &records, source, user_id)?;
    let mut live = vec![];
    for (name, _) in changes {
        for mut t in live_threads(&conn, project, name) {
            t["member"] = Value::String(name.clone());
            live.push(t);
        }
    }
    Ok(Done { live, ..Done::of(new, rev) })
}

/// One member's settings (`edit_members` for one).
pub fn edit_member(
    locs: &Locations,
    project: &str,
    name: &str,
    changes: Map<String, Value>,
    source: &str,
    user_id: Option<&str>,
    revision: Option<&str>,
) -> R<Done> {
    edit_members(locs, project, &[(name.to_string(), changes)], source, user_id, revision, false)
}

/// Rename an agent, keeping its history (FR-017, R1): refused while live and into a name taken
/// or held. Journal → database → file → journal gone.
pub fn rename_member(
    locs: &Locations,
    project: &str,
    old: &str,
    new: &str,
    source: &str,
    user_id: Option<&str>,
    revision: Option<&str>,
) -> R<Done> {
    slug(project)?;
    prepare(locs, &roots(locs, project))?;
    let names = launch_names(&[old, new]);
    let l = locked(locs, project, &names)?;
    let conn = open_db(locs)?;
    finish(locs, &conn, project)?;
    let (mut ws, rev) = load(locs, project)?;
    check_revision(&ws, &rev, revision)?;
    let mut m = member(&ws, old)?.clone();
    if new == old {
        return Ok(Done::of(ws, rev));
    }
    name_free(&conn, &ws, new, m.id.as_deref())?;
    let renamed_of = |ws: &Workspace, m: &Member| -> R<Workspace> {
        let mut x = m.clone();
        x.name = new.to_string();
        replace(locs, ws, x, old) // the name rules
    };
    let mut renamed = renamed_of(&ws, &m)?;
    refuse_live(&conn, project, old, &l.busy)?;
    if m.id.is_none() {
        // a member from before 012: its id is written first
        ws = write(locs, &ws)?.0;
        m = member(&ws, old)?.clone();
        renamed = renamed_of(&ws, &m)?;
    }
    let agent_id = m.id.clone().unwrap_or_default();
    let entry = json!({"old": old, "new": new, "agent_id": agent_id, "source": source,
                       "user_id": user_id, "at": db::now()});
    let entry = entry.as_object().cloned().unwrap_or_default();
    rename_db(&conn, project, &entry, true)?; // refused here leaves no journal
    paths::write_private_file(&journal(locs, project), &serde_json::to_vec(&entry).map_err(other)?).map_err(location_error)?;
    rename_db(&conn, project, &entry, false)?;
    let (written, rev) = write(locs, &renamed)?;
    let _ = std::fs::remove_file(journal(locs, project));
    Ok(Done::of(written, rev))
}

#[allow(clippy::too_many_arguments)]
fn set_archived(
    locs: &Locations,
    project: &str,
    name: &str,
    archived: bool,
    source: &str,
    user_id: Option<&str>,
    revision: Option<&str>,
    confirmed: &[Confirmed],
) -> R<Done> {
    slug(project)?;
    prepare(locs, &roots(locs, project))?;
    let agents = if archived { launch_names(&[name]) } else { vec![] };
    let l = locked(locs, project, &agents)?;
    let conn = open_db(locs)?;
    finish(locs, &conn, project)?;
    let (ws, rev) = load(locs, project)?;
    check_revision(&ws, &rev, revision)?;
    let m = member(&ws, name)?.clone();
    if m.archived_at.is_some() == archived {
        return Ok(Done::of(ws, rev)); // already so
    }
    let mut changed = m.clone();
    let new = if archived {
        changed.archived_at = Some(Utc::now().fixed_offset());
        let new = replace(locs, &ws, changed, name)?;
        no_agents(&new)?;
        refuse_live(&conn, project, name, &l.busy)?;
        new
    } else {
        changed.archived_at = None;
        let new = replace(locs, &ws, changed, name)?;
        overlaps_of(locs, &new, name, confirmed)? // back among the folders (FR-018a)
    };
    let (new, rev) = write(locs, &new)?;
    let key = if archived { "member.archive" } else { "member.restore" };
    record(&conn, project, &[(key.into(), json!({"member": name}))], source, user_id)?;
    Ok(Done::of(new, rev))
}

/// FR-015: kept with its settings and records, never started; refused while live or when it
/// would leave no agent and no lead.
pub fn archive_member(locs: &Locations, project: &str, name: &str, source: &str, user_id: Option<&str>, revision: Option<&str>) -> R<Done> {
    set_archived(locs, project, name, true, source, user_id, revision, &[])
}

/// Back as it was; an overlap with a lead it brings back needs `confirmed`.
pub fn restore_member(
    locs: &Locations,
    project: &str,
    name: &str,
    source: &str,
    user_id: Option<&str>,
    revision: Option<&str>,
    confirmed: &[Confirmed],
) -> R<Done> {
    set_archived(locs, project, name, false, source, user_id, revision, confirmed)
}

/// Move an agent to another folder (FR-018). Refused while live. Inherited-file decisions carry
/// over only for the same file path; the rest come back in `undecided`.
#[allow(clippy::too_many_arguments)]
pub fn relocate_member(
    locs: &Locations,
    project: &str,
    name: &str,
    path: &Path,
    source: &str,
    user_id: Option<&str>,
    revision: Option<&str>,
    require_scan_folder: bool,
    confirmed: &[Confirmed],
) -> R<Done> {
    slug(project)?;
    let target = folder(locs, path)?;
    let mut r = roots(locs, project);
    r.push(target.clone());
    prepare(locs, &r)?;
    let agents = launch_names(&[name]);
    let l = locked(locs, project, &agents)?;
    let conn = open_db(locs)?;
    finish(locs, &conn, project)?;
    if require_scan_folder && not_allowed(&conn, &target, None)? {
        return Err(ManageError::with("outside_scan_folders", json!({"path": path.to_string_lossy()})));
    }
    let (ws, rev) = load(locs, project)?;
    check_revision(&ws, &rev, revision)?;
    let m = member(&ws, name)?.clone();
    path_taken(&ws, &target, Some(name))?;
    refuse_live(&conn, project, name, &l.busy)?;
    let sources: Vec<inh::Source> = inh::scan(&target, None, None).into_iter().filter(|s| s.excludable()).collect();
    let kept: Vec<PathBuf> = m.inherit.iter().filter(|p| sources.iter().any(|s| &s.path == *p)).cloned().collect();
    let undecided: Vec<String> =
        sources.iter().filter(|s| !kept.contains(&s.path)).map(|s| s.path.to_string_lossy().into_owned()).collect();
    let mut moved = m.clone();
    moved.path = target.clone();
    moved.inherit = kept.clone();
    moved.detected = disc::signals_for(&target, None).into_iter().map(String::from).collect();
    let new = overlaps_of(locs, &replace(locs, &ws, moved, name)?, name, confirmed)?;
    let (new, rev) = write(locs, &new)?;
    let change = json!({"member": name, "path": target.to_string_lossy()});
    record(&conn, project, &[("member.relocate".into(), change)], source, user_id)?;
    let inherited: Vec<Value> = obs_mod::all_decided(&target)
        .into_iter()
        .map(|i| {
            let decided = !i.excludable || kept.iter().any(|k| k.to_string_lossy() == i.path);
            json!({"path": i.path, "decided": decided, "excludable": i.excludable})
        })
        .collect();
    let decided = obs_mod::decisions(&inherited);
    store_observation(&conn, project, name, &target, &kept, Some(&decided))?;
    not_resumable_elsewhere(&conn, project, name, &target)?;
    Ok(Done { undecided, ..Done::of(new, rev) })
}

/// FR-018: after a move, an earlier conversation whose recorded folder is gone cannot be
/// resumed (Claude Code resumes by folder): marked `folder_moved`.
fn not_resumable_elsewhere(conn: &Connection, project: &str, name: &str, target: &Path) -> R<()> {
    repo::transaction(conn, || {
        let mut stmt = conn.prepare(
            "SELECT id, folder FROM conversation WHERE workspace = ? AND member = ? \
             AND state != 'running' AND folder IS NOT NULL AND resume_failed IS NULL",
        )?;
        let rows: Vec<(String, String)> = stmt
            .query_map(rusqlite::params![project, name], |r| Ok((r.get(0)?, r.get(1)?)))?
            .collect::<Result<_, _>>()?;
        for (id, f) in rows {
            let f = PathBuf::from(f);
            if real(&f) != real(target) && !f.is_dir() {
                repo::set_resume_failed(conn, &id, Some("folder_moved"))?;
            }
        }
        Ok(())
    })?;
    Ok(())
}

/// Take an agent out (FR-024): refused while live or when it would leave no agent and no lead.
/// Its records stay labelled removed; `clear_records` deletes them now (R10).
pub fn remove_member(
    locs: &Locations,
    project: &str,
    name: &str,
    source: &str,
    user_id: Option<&str>,
    revision: Option<&str>,
    clear_records: bool,
) -> R<Done> {
    slug(project)?;
    prepare(locs, &roots(locs, project))?;
    let agents = launch_names(&[name]);
    let l = locked(locs, project, &agents)?;
    let conn = open_db(locs)?;
    finish(locs, &conn, project)?;
    let (ws, rev) = load(locs, project)?;
    check_revision(&ws, &rev, revision)?;
    let m = member(&ws, name)?.clone();
    let new = with_members(locs, &ws, ws.members.iter().filter(|x| x.name != name).cloned().collect())?;
    no_agents(&new)?;
    refuse_live(&conn, project, name, &l.busy)?;
    let agent_id = m.id.clone().unwrap_or_else(|| cfg::new_member_id(&ws.members.iter().map(|x| x.id.clone()).collect::<Vec<_>>()));
    let (new, rev) = write(locs, &new)?;
    repo::mark_removed_agent(&conn, project, name, &agent_id, user_id)?;
    record(&conn, project, &[("member.remove".into(), json!({"member": name}))], source, user_id)?;
    let deleted = if clear_records {
        Some(reset::purge(&conn, locs, Some(project), Some(name), None).map_err(other)?.counts())
    } else {
        None
    };
    Ok(Done { deleted, ..Done::of(new, rev) })
}

// --- the lead ------------------------------------------------------------------------------------

/// `set_lead`'s arguments; None = not given. `folder: Some(None)` is Rubban's own folder.
#[derive(Debug, Clone, Default)]
pub struct LeadChange {
    pub enabled: Option<bool>,
    pub model: Option<Option<String>>,
    pub folder: Option<Option<PathBuf>>,
    pub inherit: Option<Vec<PathBuf>>,
}

fn can_enter(path: &Path) -> bool {
    use nix::unistd::{AccessFlags, access};
    access(path, AccessFlags::R_OK | AccessFlags::X_OK).is_ok()
}

/// The lead's settings (FR-019, FR-035). A chosen folder must exist and never be Rubban's; a
/// folder change is refused while the lead runs; an overlap with an agent needs `confirmed`.
#[allow(clippy::too_many_arguments)]
pub fn set_lead(
    locs: &Locations,
    project: &str,
    change: &LeadChange,
    source: &str,
    user_id: Option<&str>,
    revision: Option<&str>,
    require_scan_folder: bool,
    confirmed: &[Confirmed],
) -> R<Done> {
    slug(project)?;
    let mut chosen: Option<PathBuf> = None;
    if let Some(Some(f)) = &change.folder {
        let expanded = paths::expand_user(&f.to_string_lossy());
        if !expanded.is_absolute() {
            return Err(ManageError::with("path_not_absolute", json!({"path": f.to_string_lossy()})));
        }
        let c = paths::resolve_path(&expanded);
        if !c.is_dir() || !can_enter(&c) {
            return Err(ManageError::with("lead_folder_missing", json!({"path": c.to_string_lossy()})));
        }
        if cfg::lead_folder_is_rubbans(locs, &c) {
            return Err(ManageError::new("lead_folder_rubban"));
        }
        if require_scan_folder {
            let conn = open_db(locs)?;
            if not_allowed(&conn, &c, None)? {
                return Err(ManageError::with("outside_scan_folders", json!({"path": f.to_string_lossy()})));
            }
        }
        chosen = Some(c);
    }
    let mut r = roots(locs, project);
    r.extend(chosen.clone());
    prepare(locs, &r)?;
    let moving = change.folder.is_some();
    let agents: Vec<String> = if moving { vec![LEAD.into()] } else { vec![] };
    let l = locked(locs, project, &agents)?;
    let conn = open_db(locs)?;
    finish(locs, &conn, project)?;
    let (ws, rev) = load(locs, project)?;
    check_revision(&ws, &rev, revision)?;
    let mut lead_data = match serde_json::to_value(&ws.lead) {
        Ok(Value::Object(m)) => m,
        _ => Map::new(),
    };
    if let Some(e) = change.enabled {
        lead_data.insert("enabled".into(), e.into());
    }
    if let Some(model) = &change.model {
        lead_data.insert("model".into(), model.clone().filter(|m| !m.is_empty()).map_or(Value::Null, Value::String));
    }
    if moving {
        lead_data.insert("folder".into(), chosen.as_ref().map_or(Value::Null, |c| c.to_string_lossy().into()));
        if chosen.is_none() {
            lead_data.insert("inherit".into(), json!([])); // only meaningful with a chosen folder
        }
    }
    if let Some(inherit) = &change.inherit {
        lead_data.insert("inherit".into(), inherit.iter().map(|p| Value::from(p.to_string_lossy())).collect());
    }
    let mut data = dump(&ws);
    data.insert("lead".into(), Value::Object(lead_data));
    let mut new = validate(locs, &data)?;
    no_agents(&new)?;
    let mut records: Vec<(String, Value)> = vec![];
    if new.lead.enabled != ws.lead.enabled {
        records.push(("lead.enabled".into(), json!({"enabled": new.lead.enabled})));
    }
    if new.lead.model != ws.lead.model {
        records.push(("lead.model".into(), json!({"model": new.lead.model})));
    }
    if new.lead.folder != ws.lead.folder {
        refuse_live(&conn, project, LEAD, &l.busy)?;
        let value = new.lead.folder.as_ref().map(|f| f.to_string_lossy().into_owned());
        records.push(("lead.folder".into(), json!({"folder": value})));
        if new.lead.folder.is_some() {
            new = overlaps_of(locs, &new, LEAD, confirmed)?;
        }
    }
    if new.lead.inherit != ws.lead.inherit {
        let inherit: Vec<String> = new.lead.inherit.iter().map(|p| p.to_string_lossy().into_owned()).collect();
        records.push(("lead.inherit".into(), json!({"inherit": inherit})));
    }
    let (new, rev) = write(locs, &new)?;
    record(&conn, project, &records, source, user_id)?;
    Ok(Done::of(new, rev))
}

// --- projects ------------------------------------------------------------------------------------

type Side = (String, String, String);

fn side(project: &str, name: &str, path: &str) -> Side {
    (project.into(), name.into(), overlaps::key(Path::new(path)))
}

fn overlap_sides(o: &overlaps::Overlap) -> BTreeSet<Side> {
    let (s, x) = (&o.subject, &o.other);
    BTreeSet::from([side(&s.project, &s.name, &s.path), side(&x.project, &x.name, &x.path)])
}

/// An overlap of a new project as `409 overlap_unconfirmed` lists it.
pub fn overlap_view(o: &overlaps::Overlap) -> Value {
    let mut v = o.view();
    v["subject"] = Value::String(o.subject.name.clone());
    v["subject_path"] = Value::String(o.subject.path.clone());
    v
}

/// FR-018a, FR-037, FR-038: the project's overlaps across every project; one with a lead needs
/// the owner's confirmation, recorded as `[lead] overlap_confirmed`. Returns the project and the
/// overlaps only told. `participants`: only those a change touches.
fn confirm_overlaps_inner(
    locs: &Locations,
    ws: &Workspace,
    confirmed: &[Confirmed],
    participants: Option<&[String]>,
) -> R<(Workspace, Vec<overlaps::Overlap>)> {
    let found = overlaps::Folders::load(locs, false, Some(ws)).check(&ws.name, participants);
    let pending = overlaps::unconfirmed(&found);
    let given: Vec<BTreeSet<Side>> = confirmed
        .iter()
        .map(|c| BTreeSet::from([side(&ws.name, &c.subject, &c.subject_path), side(&c.project, &c.agent, &c.path)]))
        .collect();
    let missing: Vec<&overlaps::Overlap> = pending.iter().filter(|o| !given.contains(&overlap_sides(o))).collect();
    if !missing.is_empty() {
        let views: Vec<Value> = missing.iter().map(|o| overlap_view(o)).collect();
        return Err(ManageError::with("overlap_unconfirmed", json!({"overlaps": views})));
    }
    let mut entries: Vec<cfg::OverlapConfirmation> = vec![];
    for o in pending.iter().filter(|o| !o.subject.participant.is_empty() && !o.other.participant.is_empty()) {
        for e in overlaps::confirmation_entries(o) {
            if !entries.contains(&e) {
                entries.push(e);
            }
        }
    }
    let told: Vec<overlaps::Overlap> = found.into_iter().filter(|o| !o.needs_confirmation).collect();
    entries.retain(|e| !ws.lead.overlap_confirmed.contains(e));
    if entries.is_empty() {
        return Ok((ws.clone(), told));
    }
    let mut copy = ws.clone();
    copy.lead.overlap_confirmed.extend(entries);
    Ok((validate(locs, &dump(&copy))?, told))
}

/// A new project's overlaps with a lead (`rub init`): returns the project to save.
pub fn confirm_overlaps(locs: &Locations, ws: &Workspace, confirmed: &[Confirmed]) -> R<Workspace> {
    Ok(confirm_overlaps_inner(locs, &cfg::with_ids(ws), confirmed, None)?.0)
}

/// An existing project's change that gives `name` (a member, or `LEAD`) a folder: its overlaps
/// with a lead need `confirmed`. Returns the project to write, with ids.
fn overlaps_of(locs: &Locations, ws: &Workspace, name: &str, confirmed: &[Confirmed]) -> R<Workspace> {
    let ws = cfg::with_ids(ws);
    let participant = if name == LEAD {
        cfg::LEAD_PARTICIPANT.to_string()
    } else {
        member(&ws, name)?.id.clone().unwrap_or_default()
    };
    Ok(confirm_overlaps_inner(locs, &ws, confirmed, Some(&[participant]))?.0)
}

/// The root, member folders and lead folder with links resolved, validated again, ids minted.
fn resolved(locs: &Locations, ws: &Workspace) -> R<Workspace> {
    let mut data = dump(ws);
    data.insert("root".into(), paths::resolve_path(&ws.root).to_string_lossy().into());
    let members: Vec<Value> = ws
        .members
        .iter()
        .map(|m| {
            let mut d = dump_member(m);
            d.insert("path".into(), paths::resolve_path(&m.path).to_string_lossy().into());
            Value::Object(d)
        })
        .collect();
    data.insert("members".into(), Value::Array(members));
    if let Some(f) = &ws.lead.folder
        && let Some(Value::Object(lead)) = data.get_mut("lead")
    {
        lead.insert("folder".into(), paths::resolve_path(f).to_string_lossy().into());
    }
    Ok(cfg::with_ids(&validate(locs, &data)?))
}

/// FR-005, FR-005a: `path` is skipped or resolves outside every scan folder.
fn not_allowed(conn: &Connection, path: &Path, skip: Option<&disc::SkipSet>) -> R<bool> {
    Ok(disc::is_skipped(path, skip) || repo::inside_scan_folder(conn, &path.to_string_lossy())?.is_none())
}

/// The root, each member's folder and the lead's folder as the request spelled them, each with
/// the member's name (None for the root and the lead).
fn as_sent(raw: &Map<String, Value>, ws: &Workspace) -> Vec<(String, Option<String>)> {
    let spelled = |v: Option<&Value>, fallback: &Path| match v {
        Some(Value::String(s)) => s.clone(),
        _ => fallback.to_string_lossy().into_owned(),
    };
    let entries: Vec<Value> = match raw.get("members") {
        Some(Value::Array(a)) => a.clone(),
        _ => vec![],
    };
    let mut out = vec![(spelled(raw.get("root"), &ws.root), None)];
    for (i, m) in ws.members.iter().enumerate() {
        let given = entries.get(i).and_then(|e| e.get("path"));
        out.push((spelled(given, &m.path), Some(m.name.clone())));
    }
    if let Some(f) = &ws.lead.folder {
        let given = raw.get("lead").and_then(|l| l.get("folder"));
        out.push((spelled(given, f), None));
    }
    out
}

fn named(code: &str, spelled: &str, member: Option<&str>) -> ManageError {
    let err = ManageError::with(code, json!({"path": spelled}));
    match member {
        Some(m) => err.param("member", m),
        None => err,
    }
}

/// A new project file (FR-009, FR-012): every validation; `name_taken` / `prefix_taken`
/// against every project (archived and removed too); `path_changed` for a folder gone; from the
/// board every folder inside a scan folder. Writes only the project file; ids are minted here.
pub fn create_project(
    locs: &Locations,
    data: &Map<String, Value>,
    source: &str,
    user_id: Option<&str>,
    require_scan_folder: bool,
    confirmed: &[Confirmed],
) -> R<Done> {
    let mut raw = data.clone();
    if let Some(Value::Array(members)) = raw.get_mut("members") {
        for m in members.iter_mut() {
            if let Value::Object(o) = m {
                o.remove("id");
            }
        }
    }
    let ws = validate(locs, &raw)?;
    let folders_of = |ws: &Workspace| -> Vec<PathBuf> {
        let mut f: Vec<PathBuf> = vec![ws.root.clone()];
        f.extend(ws.members.iter().map(|m| m.path.clone()));
        f.extend(ws.lead.folder.clone());
        f
    };
    let sent = as_sent(&raw, &ws);
    if require_scan_folder {
        // before any folder is looked at, links included (Principle I)
        let skip = disc::SkipSet::default_for(Some(locs));
        let conn = open_db(locs)?;
        for (i, (p, (spelled, m))) in folders_of(&ws).iter().zip(&sent).enumerate() {
            let refused = if i == 0 { disc::is_skipped(p, Some(&skip)) } else { not_allowed(&conn, p, Some(&skip))? };
            if refused {
                return Err(named("outside_scan_folders", spelled, m.as_deref()));
            }
        }
    }
    let ws = resolved(locs, &ws)?;
    for (p, (spelled, m)) in folders_of(&ws).iter().zip(&sent) {
        if !p.is_dir() {
            return Err(named("path_changed", spelled, m.as_deref()));
        }
    }
    for m in &ws.members {
        not_rubbans(locs, &m.path)?;
    }
    let mut all_roots: Vec<PathBuf> = vec![];
    for n in cfg::list_workspaces(locs, true) {
        all_roots.extend(roots(locs, &n));
    }
    all_roots.extend(ws.protected_roots());
    prepare(locs, &all_roots)?;
    let _l = locked(locs, &ws.name, &[])?;
    let conn = open_db(locs)?;
    if file(locs, &ws.name).exists() {
        return Err(ManageError::with("name_taken", json!({"name": ws.name})));
    }
    if let Some(held) = repo::removed_project_holding(&conn, &ws.name, &ws.ticket_prefix())?
        && held.name == ws.name
    {
        return Err(ManageError::with("name_taken", json!({"name": ws.name})));
    }
    let (ws, told) = confirm_overlaps_inner(locs, &ws, confirmed, None)?;
    let (new, rev) = write_reserving(locs, &conn, &ws)?;
    record(&conn, &ws.name, &[("project.create".into(), json!({"project": ws.name}))], source, user_id)?;
    Ok(Done { overlaps: told.iter().map(overlap_view).collect(), ..Done::of(new, rev) })
}

fn project_names(ws: &Workspace) -> Vec<String> {
    let mut names: Vec<&str> = ws.members.iter().map(|m| m.name.as_str()).collect();
    names.push(LEAD);
    launch_names(&names)
}

fn names_on_disk(locs: &Locations, project: &str) -> Vec<String> {
    cfg::load_workspace(&file(locs, project), None).map(|w| project_names(&w)).unwrap_or_default()
}

fn set_project_archived(locs: &Locations, project: &str, archived: bool, source: &str, user_id: Option<&str>) -> R<Done> {
    slug(project)?;
    prepare(locs, &roots(locs, project))?;
    let names = if archived { names_on_disk(locs, project) } else { vec![] };
    let l = locked(locs, project, &names)?;
    let conn = open_db(locs)?;
    finish(locs, &conn, project)?;
    let (ws, rev) = load(locs, project)?;
    if ws.archived_at.is_some() == archived {
        return Ok(Done::of(ws, rev));
    }
    if archived {
        if project_names(&ws).iter().any(|n| !names.contains(n)) {
            return Err(stale(&ws, &rev)); // agents added meanwhile
        }
        refuse_project_live(&conn, &ws, &l.busy)?;
    }
    let mut copy = ws.clone();
    copy.archived_at = if archived { Some(Utc::now().fixed_offset()) } else { None };
    let new = validate(locs, &dump(&copy))?;
    let (new, rev) = write(locs, &new)?;
    if archived {
        not_running(locs, project)?;
    }
    let key = if archived { "project.archive" } else { "project.restore" };
    record(&conn, project, &[(key.into(), json!({"project": project}))], source, user_id)?;
    Ok(Done::of(new, rev))
}

/// Nothing of the project is live: its `<state>/running` marker goes (review W4); a start or
/// stop holding its lock right now keeps it.
fn not_running(locs: &Locations, project: &str) -> R<()> {
    match lock::release(locs, project) {
        Ok(()) | Err(lock::LockError::WorkspaceLocked(_)) => Ok(()),
        Err(e) => Err(other(e)),
    }
}

/// FR-021, FR-022: not listed and never started until restored; refused while live.
pub fn archive_project(locs: &Locations, project: &str, source: &str, user_id: Option<&str>) -> R<Done> {
    set_project_archived(locs, project, true, source, user_id)
}

pub fn restore_project(locs: &Locations, project: &str, source: &str, user_id: Option<&str>) -> R<Done> {
    set_project_archived(locs, project, false, source, user_id)
}

/// FR-024: the project file goes; its records stay under a `removed_project` row that keeps its
/// name and prefix reserved. `clear_records` deletes them now (R10).
pub fn remove_project(locs: &Locations, project: &str, source: &str, user_id: Option<&str>, clear_records: bool) -> R<Done> {
    slug(project)?;
    prepare(locs, &roots(locs, project))?;
    let names = names_on_disk(locs, project);
    let l = locked(locs, project, &names)?;
    let conn = open_db(locs)?;
    finish(locs, &conn, project)?;
    let (ws, rev) = load(locs, project)?;
    if project_names(&ws).iter().any(|n| !names.contains(n)) {
        return Err(stale(&ws, &rev));
    }
    refuse_project_live(&conn, &ws, &l.busy)?;
    repo::mark_removed_project(&conn, project, &ws.ticket_prefix(), Some(ws.history.max_age_days), Some(ws.history.max_messages), user_id)?;
    std::fs::remove_file(file(locs, project))?;
    not_running(locs, project)?;
    record(&conn, project, &[("project.remove".into(), json!({"project": project}))], source, user_id)?;
    let deleted = if clear_records {
        Some(reset::purge(&conn, locs, None, None, Some(project)).map_err(other)?.counts())
    } else {
        None
    };
    Ok(Done { workspace: None, revision: None, deleted, ..Default::default() })
}

// --- scan folders, browsing and scans (FR-004 to FR-006, research R7) ----------------------------

/// Research R11: work that must not overlap a reset holds the barrier shared.
pub fn barrier(locs: &Locations) -> R<lock::Flock> {
    lock::reset_barrier(locs, lock::BarrierMode::Shared, false).map_err(barrier_error)
}

/// The app macOS privacy asks about for Rubban's process (an identifier, never prose).
pub fn responsible_app() -> Option<String> {
    ["TERM_PROGRAM", "__CFBundleIdentifier"]
        .iter()
        .find_map(|k| std::env::var(k).ok().filter(|v| !v.is_empty()))
}

fn check_scan_folder(path: &Path) -> R<()> {
    use crate::readiness::{FolderState, folder_state};
    let p = path.to_string_lossy();
    match folder_state(path) {
        FolderState::Missing => Err(ManageError::with("not_a_folder", json!({"path": p}))),
        FolderState::Unreadable => Err(ManageError::with("folder_unreadable", json!({"path": p}))),
        FolderState::Refused => Err(ManageError::with("refused_by_system", json!({"path": p, "hint_app": responsible_app()}))),
        FolderState::Present => Ok(()),
    }
}

/// Allow scans in `path` (FR-004): absolute, never a skipped folder (decided before the folder
/// is looked at), listable. Stored resolved; returns the stored path.
pub fn add_scan_folder(locs: &Locations, path: &Path, source: &str, user_id: Option<&str>) -> R<String> {
    if !path.is_absolute() {
        return Err(ManageError::with("path_not_absolute", json!({"path": path.to_string_lossy()})));
    }
    let skip = disc::SkipSet::default_for(Some(locs));
    let _b = barrier(locs)?;
    let spelled = path.to_string_lossy().into_owned();
    if disc::is_skipped(path, Some(&skip)) {
        return Err(ManageError::with("rubban_folder", json!({"path": spelled})));
    }
    check_scan_folder(path)?;
    let conn = open_db(locs)?;
    in_tx(&conn, || {
        let resolved = repo::canonical_folder(&spelled);
        if disc::is_skipped(Path::new(&resolved), Some(&skip)) {
            return Err(ManageError::with("rubban_folder", json!({"path": spelled}))); // a link swapped
        }
        let known = repo::scan_folders(&conn)?.iter().any(|f| f.path == resolved);
        repo::add_scan_folder(&conn, &resolved, source, user_id)?;
        if !known {
            repo::add_settings_change(&conn, HOST_WIDE, "scan_folder.add", &json!({"path": resolved}), user_id, None, source)?;
        }
        Ok(resolved)
    })
}

/// Stop allowing scans in a folder named as stored or by any path resolving to it. A skipped
/// path is matched as spelled only (never canonicalised, Principle I).
pub fn remove_scan_folder(locs: &Locations, path: &str, source: &str, user_id: Option<&str>) -> R<String> {
    let skip = disc::SkipSet::default_for(Some(locs));
    let _b = barrier(locs)?;
    let conn = open_db(locs)?;
    in_tx(&conn, || {
        let resolvable = Path::new(path).is_absolute() && !disc::is_skipped(Path::new(path), Some(&skip));
        let mut spellings = vec![path.to_string()];
        if resolvable {
            spellings.push(repo::canonical_folder(path));
        }
        let stored = repo::scan_folders(&conn)?.into_iter().map(|f| f.path).find(|p| spellings.contains(p));
        let Some(stored) = stored else {
            return Err(ManageError::with("scan_folder_unknown", json!({"path": path})));
        };
        repo::remove_scan_folder(&conn, &stored)?;
        repo::add_settings_change(&conn, HOST_WIDE, "scan_folder.rm", &json!({"path": stored}), user_id, None, source)?;
        Ok(stored)
    })
}

pub fn scan_folders(locs: &Locations) -> R<Vec<repo::ScanFolder>> {
    Ok(repo::scan_folders(&open_db(locs)?)?)
}

/// `outside_scan_folders` unless `path` resolves inside a scan folder; names `raw`.
fn inside(locs: &Locations, path: &Path, skip: &disc::SkipSet, raw: &str) -> R<()> {
    let conn = open_db(locs)?;
    if not_allowed(&conn, path, Some(skip))? {
        return Err(ManageError::with("outside_scan_folders", json!({"path": raw})));
    }
    Ok(())
}

fn absolute_path(raw: &str) -> R<PathBuf> {
    let p = PathBuf::from(raw);
    if !p.is_absolute() {
        return Err(ManageError::with("path_not_absolute", json!({"path": raw})));
    }
    Ok(p)
}

/// `GET /folders/browse`: the folders directly inside `raw` (inside a scan folder, checked again
/// on the path as read).
pub fn browse(locs: &Locations, raw: &str) -> R<Value> {
    let path = absolute_path(raw)?;
    let skip = disc::SkipSet::default_for(Some(locs));
    let _b = barrier(locs)?;
    inside(locs, &path, &skip, raw)?;
    let found = disc::browse(&path, Some(&skip), disc::MAX_BROWSE);
    if found.state == "skipped" {
        return Err(ManageError::with("outside_scan_folders", json!({"path": raw})));
    }
    inside(locs, &found.path, &skip, raw)?; // a link swapped after the check is not followed
    let entries: Vec<Value> = found
        .entries
        .iter()
        .map(|e| json!({"name": e.name, "path": e.path.to_string_lossy(), "state": e.state, "signals": e.signals}))
        .collect();
    Ok(json!({"path": found.path.to_string_lossy(), "state": found.state, "entries": entries}))
}

/// `POST /scan` (FR-006, FR-018a): bounded discovery of a folder inside a scan folder.
pub fn scan(locs: &Locations, raw: &str, show_folded: bool) -> R<Value> {
    let path = absolute_path(raw)?;
    let skip = disc::SkipSet::default_for(Some(locs));
    let _b = barrier(locs)?;
    inside(locs, &path, &skip, raw)?;
    let result = disc::scan(&path, disc::ScanOptions { skip: Some(&skip), ..Default::default() });
    inside(locs, &result.folder, &skip, raw)?;
    let known = overlaps::Folders::load(locs, false, None);
    Ok(disc::scan_view(&result, show_folded, &|p| known.already_in(p), None))
}

/// `path` is an agent's or a chosen lead folder of a project (FR-005: always allowed).
fn project_folder(locs: &Locations, path: &Path) -> bool {
    let target = overlaps::key(path);
    overlaps::Folders::load(locs, true, None).participants.iter().any(|p| p.path == target)
}

/// `GET /inherited` (FR-013): what a session in `raw` would inherit.
pub fn inherited(locs: &Locations, raw: &str) -> R<Vec<Value>> {
    let path = absolute_path(raw)?;
    let skip = disc::SkipSet::default_for(Some(locs));
    if disc::is_skipped(&path, Some(&skip)) {
        return Err(ManageError::with("outside_scan_folders", json!({"path": raw})));
    }
    let allowed = repo::inside_scan_folder(&open_db(locs)?, &path.to_string_lossy())?.is_some();
    if !allowed && !project_folder(locs, &path) {
        return Err(ManageError::with("outside_scan_folders", json!({"path": raw})));
    }
    if !path.is_dir() {
        return Err(ManageError::with("path_changed", json!({"path": path.to_string_lossy()})));
    }
    Ok(inh::view(&inh::scan(&path, None, None)))
}

// --- the Agents page (FR-013, FR-018) ------------------------------------------------------------

/// The agent a route's `{id}` names: its id, or its name; `LEAD` for `lead`.
pub fn member_name(ws: &Workspace, r: &str) -> R<String> {
    if r == cfg::LEAD_PARTICIPANT {
        return Ok(LEAD.into());
    }
    if let Some(m) = ws.members.iter().find(|m| m.id.as_deref() == Some(r)) {
        return Ok(m.name.clone());
    }
    if ws.member(r).is_some() {
        return Ok(r.into());
    }
    Err(ManageError::with("unknown_member", json!({"name": r})))
}

fn store_observation(
    conn: &Connection,
    project: &str,
    name: &str,
    path: &Path,
    kept: &[PathBuf],
    decided: Option<&HashMap<String, bool>>,
) -> R<(obs_mod::Observation, String)> {
    let state = crate::readiness::folder_state(path);
    let seen = obs_mod::observe(path, state.as_str(), kept, decided, None);
    let inherited: Vec<Value> = seen.inherited.iter().map(|i| serde_json::to_value(i).unwrap_or(Value::Null)).collect();
    let agent = if name == LEAD { "" } else { name };
    let row = repo::put_folder_observation(conn, project, agent, &seen.state, &seen.signals, &inherited, seen.seen_before, None)?;
    Ok((seen, row.observed_at))
}

/// Observe one agent's folder now (a chosen lead folder; None for Rubban's own), store it and
/// return its view. The baseline is never changed here (FR-018).
pub fn observe_agent(conn: &Connection, ws: &Workspace, name: &str) -> R<Option<Value>> {
    let (path, kept, detected) = if name == LEAD {
        let Some(f) = &ws.lead.folder else { return Ok(None) };
        (f.clone(), ws.lead.inherit.clone(), ws.lead.detected.clone())
    } else {
        let m = member(ws, name)?;
        (m.path.clone(), m.inherit.clone(), m.detected.clone())
    };
    let agent = if name == LEAD { "" } else { name };
    let before = repo::folder_observation(conn, &ws.name, agent)?;
    let decided = before.map(|b| obs_mod::decisions(&b.inherited));
    let (seen, at) = store_observation(conn, &ws.name, name, &path, &kept, decided.as_ref())?;
    Ok(Some(obs_mod::view(&seen, &detected, &at)))
}

/// FR-018: the folder's current signals become the agent's accepted baseline, and every
/// inherited file there counts as decided.
pub fn refresh_member(locs: &Locations, project: &str, r: &str, source: &str, user_id: Option<&str>, revision: Option<&str>) -> R<Done> {
    slug(project)?;
    prepare(locs, &roots(locs, project))?;
    let _l = locked(locs, project, &[])?;
    let conn = open_db(locs)?;
    finish(locs, &conn, project)?;
    let (ws, rev) = load(locs, project)?;
    check_revision(&ws, &rev, revision)?;
    let name = member_name(&ws, r)?;
    let signals = |p: &Path| -> Vec<String> { disc::signals_for(p, None).into_iter().map(String::from).collect() };
    let (path, kept, new) = if name == LEAD {
        let Some(f) = ws.lead.folder.clone() else {
            return Err(ManageError::with("unknown_member", json!({"name": r})));
        };
        let mut copy = ws.clone();
        copy.lead.detected = signals(&f);
        let new = validate(locs, &dump(&copy))?;
        (f, ws.lead.inherit.clone(), new)
    } else {
        let m = member(&ws, &name)?;
        let mut changed = m.clone();
        changed.detected = signals(&m.path);
        (m.path.clone(), m.inherit.clone(), replace(locs, &ws, changed, &name)?)
    };
    let (new, rev) = write(locs, &new)?;
    let all: Vec<Value> = obs_mod::all_decided(&path).into_iter().map(|i| serde_json::to_value(i).unwrap_or(Value::Null)).collect();
    store_observation(&conn, project, &name, &path, &kept, Some(&obs_mod::decisions(&all)))?;
    let sig = signals(&path);
    if name == LEAD {
        record(&conn, project, &[("lead.detected".into(), json!({"detected": sig}))], source, user_id)?;
    } else {
        let change = json!({"member": name, "changes": {"detected": sig}});
        record(&conn, project, &[("member.edit".into(), change)], source, user_id)?;
    }
    Ok(Done::of(new, rev))
}

/// One agent's settings as the Agents page shows and edits them.
pub fn member_settings(m: &Member) -> Value {
    let data = dump_member(m);
    let keys = [
        "id", "name", "path", "role", "model", "start_commands", "inherit", "brief", "worktrees",
        "remote_control", "bypass_permissions", "archived_at",
    ];
    Value::Object(keys.iter().map(|k| (k.to_string(), data.get(*k).cloned().unwrap_or(Value::Null))).collect())
}

fn lead_settings(ws: &Workspace) -> Map<String, Value> {
    let lead = match serde_json::to_value(&ws.lead) {
        Ok(Value::Object(m)) => m,
        _ => Map::new(),
    };
    let mut out: Map<String, Value> = ["enabled", "model", "folder", "inherit", "remote_control"]
        .iter()
        .map(|k| (k.to_string(), lead.get(*k).cloned().unwrap_or(Value::Null)))
        .collect();
    out.insert("folder_kind".into(), (if ws.lead.folder.is_none() { "rubban" } else { "chosen" }).into());
    out
}

/// The project's lead and agents settings as they are (`stale` carries it, FR-016).
pub fn settings_view(ws: &Workspace) -> Map<String, Value> {
    let mut out = Map::new();
    out.insert("lead".into(), Value::Object(lead_settings(ws)));
    out.insert("agents".into(), ws.members.iter().map(member_settings).collect());
    out
}

fn thread_view(t: &Value) -> Value {
    json!({"conversation": t.get("conversation").cloned().unwrap_or(Value::Null),
           "ref": t.get("ref").cloned().unwrap_or(Value::Null)})
}

/// `GET /projects/{p}/agents`: revision, the lead and agents with settings, running threads and
/// a fresh, stored folder observation each, and the removed agents whose records are kept.
pub fn agents_view(locs: &Locations, project: &str) -> R<Value> {
    slug(project)?;
    let conn = open_db(locs)?;
    let (ws, rev) = load(locs, project)?;
    let mut lead = lead_settings(&ws);
    lead.insert("observation".into(), observe_agent(&conn, &ws, LEAD)?.unwrap_or(Value::Null));
    lead.insert("live".into(), live_threads(&conn, project, LEAD).iter().map(thread_view).collect());
    let mut agents = vec![];
    for m in &ws.members {
        let mut a = match member_settings(m) {
            Value::Object(o) => o,
            _ => Map::new(),
        };
        a.insert("live".into(), live_threads(&conn, project, &m.name).iter().map(thread_view).collect());
        a.insert("observation".into(), observe_agent(&conn, &ws, &m.name)?.unwrap_or(Value::Null));
        agents.push(Value::Object(a));
    }
    let removed: Vec<Value> = repo::removed_agents(&conn, project)?
        .into_iter()
        .map(|r| json!({"name": r.name, "id": r.agent_id, "removed_at": r.removed_at}))
        .collect();
    Ok(json!({"revision": rev, "lead": lead, "agents": agents, "removed": removed}))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::SystemTime;

    /// Every entry under `dir` with its size and modification time.
    fn snapshot(dir: &Path) -> Vec<(PathBuf, u64, SystemTime)> {
        let mut out = vec![];
        for e in std::fs::read_dir(dir).unwrap().flatten() {
            let m = std::fs::symlink_metadata(e.path()).unwrap();
            out.push((e.path(), m.len(), m.modified().unwrap()));
            if m.is_dir() {
                out.extend(snapshot(&e.path()));
            }
        }
        out.sort();
        out
    }

    #[test]
    fn create_then_settings_keeps_the_file_and_never_writes_the_member() {
        let tmp = tempfile::tempdir().unwrap();
        let base = tmp.path().canonicalize().unwrap();
        let locs = Locations { config: base.join("config"), state: base.join("state"), runtime: base.join("run") };
        let root = base.join("code");
        let member = root.join("api");
        std::fs::create_dir_all(&member).unwrap();
        std::fs::write(member.join("CLAUDE.md"), "# api\n").unwrap();
        let before = snapshot(&root);

        let data = json!({"name": "demo", "root": root, "lead": {"enabled": true},
                          "members": [{"name": "api", "path": member, "id": "chosenbyuser"}]});
        let done = create_project(&locs, data.as_object().unwrap(), "cli", None, false, &[]).unwrap();
        let ws = done.workspace.unwrap();
        assert_ne!(ws.members[0].id.as_deref(), Some("chosenbyuser"), "ids are minted, never chosen");
        let file = locs.workspaces().join("demo.toml");
        let text = std::fs::read_to_string(&file).unwrap();
        assert_eq!(text, cfg::dump_workspace(&cfg::load_workspace(&file, None).unwrap()), "written as rub init writes it");

        let rev = done.revision.unwrap();
        let set = |d: &mut Map<String, Value>| {
            d.insert("show_cost".into(), json!(true));
            Ok(())
        };
        let changed = change_project(&locs, "demo", set, "board", Some("u1"), Some(&rev), None).unwrap();
        let reloaded = cfg::load_workspace(&file, None).unwrap();
        assert!(reloaded.show_cost);
        assert_eq!(reloaded.members, ws.members, "members and their ids kept");
        assert_eq!(changed.revision, revision_of(&locs, "demo"));
        let stale = change_project(&locs, "demo", |_| Ok(()), "board", None, Some(&rev), None).unwrap_err();
        assert_eq!(stale.code(), "stale");
        assert!(stale.current().is_some_and(|c| c.show_cost));

        let conn = db::connect(&locs.database()).unwrap();
        let keys: Vec<String> = repo::settings_changes(&conn, "demo", 20).unwrap().into_iter().map(|c| c.key).collect();
        assert!(keys.contains(&"show_cost".to_string()) && keys.contains(&"project.create".to_string()));
        assert_eq!(snapshot(&root), before, "nothing under the member folder was written (Principle II)");
    }
}
