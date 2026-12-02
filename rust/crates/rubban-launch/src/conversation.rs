//! Port of src/rubban/launch/conversation.py: start, resume, branch and stop conversations; one
//! module for the CLI and the board (002 R5).
//!
//! Every entry point goes through `launch_locked`: one policy check for board-originated
//! launches, one capability check against the installed Claude Code, the launch record, the
//! conversation link and the folder claim in one transaction (so two starts in the same folder
//! can never both win), and only then tmux; a lifecycle event records who did what.
//!
//! Rubban chooses the Claude session id of every new conversation (`--session-id`), resumes
//! with `--resume` and branches with `--resume … --fork-session --session-id`. It never answers
//! a prompt, never passes a mode other than plan, never writes into a member (II, IV).

use std::cell::{Cell, RefCell};
use std::collections::{BTreeMap, HashSet};
use std::path::{Path, PathBuf};
use std::sync::RwLock;

use rubban_core::config::brief::{self, Given};
use rubban_core::config::models::{self as cfg, Member, Workspace};
use rubban_core::discovery::inheritance as inh;
use rubban_core::launch::{lock, resumable, tmux};
use rubban_core::paths::{self, LocationError, Locations};
use rubban_core::store::db::py;
use rubban_core::store::repo::{self, AgentRequest, Conversation, Launch, StoreError, Ticket};
use rubban_core::store::tickets as tk;
use rubban_core::versioncheck::{self, Version};
use rusqlite::Connection;
use serde::Serialize;
use serde_json::{Map, Value, json};

use crate::argv::{self, Remote, SessionArgs};
use crate::lead as lead_mod;
use crate::settings;

pub const LEAD: &str = argv::LEAD_NAME;
/// A launched session's own launch id (011 R6).
pub const LAUNCH_ENV: &str = "RUBBAN_LAUNCH";
/// The variable's name; its value is the secret.
pub const TOKEN_ENV: &str = "RUBBAN_LAUNCH_TOKEN";

// --- errors ------------------------------------------------------------------------------------

/// A start that was refused before anything ran; `code` is a stable catalogue suffix and
/// `params` Python's keyword arguments (JSON values, in the order given).
#[derive(Debug, Clone, PartialEq, thiserror::Error)]
#[error("{code}")]
pub struct LaunchRefusedError {
    pub code: String,
    pub params: Map<String, Value>,
}

impl LaunchRefusedError {
    pub fn new(code: &str) -> Self {
        LaunchRefusedError { code: code.into(), params: Map::new() }
    }

    pub fn with<const N: usize>(code: &str, params: [(&str, Value); N]) -> Self {
        LaunchRefusedError { code: code.into(), params: params.into_iter().map(|(k, v)| (k.to_string(), v)).collect() }
    }
}

/// Everything a launch entry point can raise: a refusal (Python's `LaunchRefusedError`), or an
/// exception Python lets through (store, tmux, lock, location, brief).
#[derive(Debug, thiserror::Error)]
pub enum LaunchError {
    #[error(transparent)]
    Refused(#[from] LaunchRefusedError),
    /// Includes `repo.ConversationError` (e.g. `request_not_pending`, `bad_outcome`).
    #[error(transparent)]
    Store(#[from] StoreError),
    #[error(transparent)]
    Tmux(#[from] tmux::TmuxError),
    /// `lock::LockError::WorkspaceLocked` where Python lets `WorkspaceLockedError` through.
    #[error(transparent)]
    Lock(#[from] lock::LockError),
    #[error(transparent)]
    Location(#[from] LocationError),
    #[error(transparent)]
    Brief(#[from] brief::Error),
}

impl LaunchError {
    pub fn refused(&self) -> Option<&LaunchRefusedError> {
        match self {
            LaunchError::Refused(r) => Some(r),
            _ => None,
        }
    }

    /// The refusal's code, a tmux error's code, or a store error's code.
    pub fn code(&self) -> Option<&str> {
        match self {
            LaunchError::Refused(r) => Some(&r.code),
            LaunchError::Store(e) => e.code(),
            LaunchError::Tmux(e) => Some(&e.code),
            _ => None,
        }
    }

    pub fn is_workspace_locked(&self) -> bool {
        matches!(self, LaunchError::Lock(lock::LockError::WorkspaceLocked(_)))
    }
}

pub type Result<T> = std::result::Result<T, LaunchError>;

fn refuse<T>(code: &str) -> Result<T> {
    Err(LaunchRefusedError::new(code).into())
}

fn s(v: &str) -> Value {
    Value::String(v.to_string())
}

fn opt(v: Option<&str>) -> Value {
    v.map(s).unwrap_or(Value::Null)
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Started {
    pub conversation_id: String,
    pub launch_id: String,
    /// "started", or "running" when the conversation was already running
    pub outcome: String,
}

// --- one `claude --version` per operation (review W10) -----------------------------------------

type VersionReader = fn() -> Option<Version>;
static VERSION_READER: RwLock<Option<VersionReader>> = RwLock::new(None);

/// Overridable in tests; the real check runs `claude --version`.
pub fn set_claude_version_reader(reader: Option<VersionReader>) {
    *VERSION_READER.write().unwrap() = reader;
}

pub fn claude_version() -> Option<Version> {
    match *VERSION_READER.read().unwrap() {
        Some(f) => f(),
        None => versioncheck::check_tool("claude").found,
    }
}

thread_local! {
    static THIS_OPERATION: RefCell<Option<Option<Version>>> = const { RefCell::new(None) };
}

/// Held for one operation: the first one on this thread reads the version, nested ones reuse it.
struct OneVersionRead {
    outer: bool,
}

impl OneVersionRead {
    fn new() -> Self {
        let outer = THIS_OPERATION.with(|op| op.borrow().is_none());
        if outer {
            let v = claude_version();
            THIS_OPERATION.with(|op| *op.borrow_mut() = Some(v));
        }
        OneVersionRead { outer }
    }
}

impl Drop for OneVersionRead {
    fn drop(&mut self) {
        if self.outer {
            THIS_OPERATION.with(|op| *op.borrow_mut() = None);
        }
    }
}

fn version() -> Option<Version> {
    THIS_OPERATION.with(|op| op.borrow().clone()).unwrap_or_else(claude_version)
}

fn require(capabilities: &[&str]) -> Result<()> {
    let found = version();
    for cap in capabilities {
        if !versioncheck::supports(cap, found.as_deref()) {
            return Err(LaunchRefusedError::with("unsupported", [("capability", s(cap))]).into());
        }
    }
    Ok(())
}

// --- folders -----------------------------------------------------------------------------------

pub use crate::lead::lead_dir;

/// Where the session runs: the member's folder; for the lead, the folder the owner chose or
/// Rubban's own lead folder.
fn folder_of(locs: &Locations, ws: &Workspace, member: Option<&str>) -> Result<PathBuf> {
    match member {
        None => Ok(ws.lead.folder.clone().unwrap_or_else(|| lead_dir(locs, &ws.name))),
        Some(m) => Ok(member_of(ws, m)?.path.clone()),
    }
}

fn excludes(member: &Member) -> Vec<PathBuf> {
    let ticked: HashSet<PathBuf> = member.inherit.iter().cloned().collect();
    inh::excludes_for(&inh::scan(&member.path, None, None), &ticked)
}

/// The spelling folder claims use (G010-2).
fn real(folder: &Path) -> String {
    repo::canonical_folder(&folder.to_string_lossy())
}

fn own_lead_folder(locs: &Locations, ws: &Workspace, folder: &Path) -> bool {
    real(folder) == real(&lead_dir(locs, &ws.name))
}

/// A lead in a chosen folder inherits only the files the owner kept (FR-036a).
fn lead_excludes(ws: &Workspace, folder: &Path) -> Vec<PathBuf> {
    let ticked: HashSet<PathBuf> = ws.lead.inherit.iter().cloned().collect();
    inh::excludes_for(&inh::scan(folder, None, None), &ticked)
}

fn new_session_id() -> String {
    uuid::Uuid::now_v7().to_string()
}

pub use crate::argv::copy_folder;

pub fn copy_window(slug: &str) -> String {
    format!("{}{slug}", cfg::COPY_WINDOW_PREFIX)
}

// --- the launch guard (012 plan design note 3, research R9, FR-015) ----------------------------

/// What every launch holds, in R9's order: the reset barrier (shared), then the session's
/// `lock::launching`. Dropping it releases both.
#[derive(Debug)]
pub struct LaunchGuard {
    _launching: lock::Flock,
    _barrier: lock::Flock,
}

/// A reset under way refuses (`resetting`); another start of the same session past the wait is
/// `LaunchError::Lock(WorkspaceLocked)`. Inside it, call `fresh_workspace`.
pub fn launch_guard(locs: &Locations, project: &str, name: &str) -> Result<LaunchGuard> {
    let barrier = match lock::reset_barrier(locs, lock::BarrierMode::Shared, false) {
        Ok(b) => b,
        Err(lock::LockError::Resetting(_) | lock::LockError::BarrierBusy(_)) => return refuse("resetting"),
        Err(e) => return Err(e.into()),
    };
    let launching = match lock::launching(locs, project, name, lock::LAUNCH_WAIT) {
        Ok(l) => l,
        Err(lock::LockError::Resetting(_) | lock::LockError::BarrierBusy(_)) => return refuse("resetting"),
        Err(e) => return Err(e.into()),
    };
    Ok(LaunchGuard { _launching: launching, _barrier: barrier })
}

/// FR-015, FR-021: nothing starts in an archived project, nor for an archived agent or one no
/// longer in the project (`member` None: the lead).
pub fn require_active(ws: &Workspace, member: Option<&str>) -> Result<()> {
    if ws.archived_at.is_some() {
        return refuse("project_archived");
    }
    let Some(member) = member else { return Ok(()) };
    match ws.member(member) {
        None => Err(LaunchRefusedError::with("agent_removed", [("member", s(member))]).into()),
        Some(m) if m.archived_at.is_some() => Err(LaunchRefusedError::with("agent_archived", [("member", s(member))]).into()),
        Some(_) => Ok(()),
    }
}

/// The project file as it is now, read inside the launch guard, with `require_active` run on
/// it. Gone meanwhile: `not_found`; no longer loading: `config_invalid` with its code.
pub fn fresh_workspace(locs: &Locations, ws: &Workspace, member: Option<&str>) -> Result<Workspace> {
    let current = match cfg::load_workspace(&locs.workspaces().join(format!("{}.toml", ws.name)), Some(locs)) {
        Ok(c) => c,
        Err(e) if e.code == "config_not_found" => return refuse("not_found"),
        Err(e) => {
            return Err(LaunchRefusedError::with("config_invalid", [("reason", s(&e.code)), ("detail", s(&e.detail))]).into());
        }
    };
    require_active(&current, member)?;
    Ok(current)
}

/// Every folder a project's threads run in, resolved: its members' and its lead's.
fn folders_of(locs: &Locations, ws: &Workspace) -> HashSet<String> {
    let lead = ws.lead.folder.clone().unwrap_or_else(|| lead_dir(locs, &ws.name));
    ws.members.iter().map(|m| real(&m.path)).chain(std::iter::once(real(&lead))).collect()
}

/// FR-018a: the lowest `[tickets] folder_limit` among the projects using the resolved
/// `folder`, archived projects left out; `current` always counts. Unreadable projects are left
/// out.
pub fn effective_folder_limit(locs: &Locations, folder: &Path, current: &Workspace) -> i64 {
    let target = real(folder);
    let mut limit = current.tickets.folder_limit;
    for name in cfg::list_workspaces(locs, false) {
        if name == current.name {
            continue;
        }
        let Ok(other) = cfg::load_workspace(&locs.workspaces().join(format!("{name}.toml")), None) else { continue };
        if folders_of(locs, &other).contains(&target) {
            limit = limit.min(other.tickets.folder_limit);
        }
    }
    limit
}

/// `repo::transaction` with the closure's own error type (a refusal may be raised inside).
fn tx<T, E: From<StoreError>>(conn: &Connection, f: impl FnOnce() -> std::result::Result<T, E>) -> std::result::Result<T, E> {
    let sql = |q: &str| conn.execute_batch(q).map_err(|e| E::from(StoreError::from(e)));
    if !conn.is_autocommit() {
        let name = format!("sp_{}", repo::new_id().replace('-', ""));
        sql(&format!("SAVEPOINT {name}"))?;
        return match f() {
            Ok(v) => sql(&format!("RELEASE {name}")).map(|_| v),
            Err(e) => {
                let _ = conn.execute_batch(&format!("ROLLBACK TO {name}; RELEASE {name}"));
                Err(e)
            }
        };
    }
    sql("BEGIN IMMEDIATE")?;
    match f() {
        Ok(v) => sql("COMMIT").map(|_| v),
        Err(e) => {
            let _ = conn.execute_batch("ROLLBACK");
            Err(e)
        }
    }
}

// --- the launch itself -------------------------------------------------------------------------

/// The conversation a launch works in: an existing id, or a factory that creates it (from the
/// project as it is now) inside the launch's transaction.
pub enum ConversationSource<'a> {
    Id(String),
    Create(Box<dyn FnOnce(&Workspace) -> Result<String> + 'a>),
}

/// The brief a launch is given: decided already, or a function of the fresh project.
pub enum BriefFor<'a> {
    None,
    Given(Given),
    Decide(Box<dyn FnOnce(&Workspace) -> Result<Option<Given>> + 'a>),
}

/// `_launch_locked`'s keyword arguments.
pub struct LaunchArgs<'a> {
    pub conversation: ConversationSource<'a>,
    pub member: Option<String>,
    pub mode: String,
    pub origin: String,
    pub user_id: Option<String>,
    /// "new" | "resume" | "branch"
    pub launch_mode: String,
    pub session_args: SessionArgs,
    pub event: String,
    pub folder: Option<PathBuf>,
    pub model: Option<String>,
    pub side_windows: bool,
    pub plan_members: Vec<String>,
    pub brief_given: BriefFor<'a>,
    pub worktree: Option<String>,
    pub remote_control: Option<Remote>,
    pub restarting: bool,
}

/// One launch at a time per member session, under the launch guard.
fn launch(locs: &Locations, conn: &Connection, ws: &Workspace, args: LaunchArgs<'_>) -> Result<Started> {
    let name = args.member.clone().unwrap_or_else(|| LEAD.into());
    let r = launch_guard(locs, &ws.name, &name).and_then(|_g| launch_locked(locs, conn, ws, args));
    match r {
        Err(e) if e.is_workspace_locked() => refuse("launch_busy"),
        other => other,
    }
}

/// What went wrong after the launch was recorded, before anything ran (Python's except list).
enum Fail {
    Tmux(String),
    Brief(String),
    Unsafe,
    Os(&'static str),
    ClaudeMissing,
    Other(LaunchError),
}

fn os_name(e: &std::io::Error) -> &'static str {
    match e.kind() {
        std::io::ErrorKind::NotFound => "FileNotFoundError",
        std::io::ErrorKind::PermissionDenied => "PermissionError",
        std::io::ErrorKind::AlreadyExists => "FileExistsError",
        _ => "OSError",
    }
}

impl From<LocationError> for Fail {
    fn from(e: LocationError) -> Self {
        match e {
            LocationError::Unsafe(_) => Fail::Unsafe,
            LocationError::Io(e) => Fail::Os(os_name(&e)),
        }
    }
}

impl From<brief::Error> for Fail {
    fn from(e: brief::Error) -> Self {
        match e {
            brief::Error::Brief(b) => Fail::Brief(b.code),
            brief::Error::Location(l) => l.into(),
            brief::Error::Io(e) => Fail::Os(os_name(&e)),
            other => Fail::Other(other.into()),
        }
    }
}

impl From<tmux::TmuxError> for Fail {
    fn from(e: tmux::TmuxError) -> Self {
        Fail::Tmux(e.code)
    }
}

impl From<LaunchError> for Fail {
    fn from(e: LaunchError) -> Self {
        match e {
            LaunchError::Tmux(t) => t.into(),
            LaunchError::Location(l) => l.into(),
            LaunchError::Brief(b) => b.into(),
            other => Fail::Other(other),
        }
    }
}

impl From<StoreError> for Fail {
    fn from(e: StoreError) -> Self {
        Fail::Other(e.into())
    }
}

/// Called only under `launch_guard`. `folder` (resume, branch) is the conversation's recorded
/// folder, never re-derived (FR-014). Everything after `fresh_workspace` reads the project as
/// it is now (012 review ERROR-1). `restarting`: a Restart's relaunch, whose failure leaves the
/// conversation resumable (never marked "resume failed").
pub fn launch_locked(locs: &Locations, conn: &Connection, ws: &Workspace, args: LaunchArgs<'_>) -> Result<Started> {
    let member = args.member.as_deref();
    let name = member.unwrap_or(LEAD).to_string();
    let ws = fresh_workspace(locs, ws, member)?;
    policy(&ws, &args.origin)?;
    if let Some(wt) = &args.worktree {
        copy_allowed(&ws, member, wt)?; // the opt-in as recorded now
    }
    if argv::claude_executable().is_err() {
        return refuse("claude_missing"); // before anything is recorded
    }
    // Everything that can refuse is decided before anything is recorded (Codex final-1).
    let member_cfg = match member {
        Some(m) => Some(member_of(&ws, m)?.clone()),
        None => None,
    };
    let brief_given: Option<Given> = match args.brief_given {
        BriefFor::None => None,
        BriefFor::Given(g) => Some(g),
        BriefFor::Decide(f) => f(&ws)?,
    };
    let folder = match args.folder {
        Some(f) => f,
        None => folder_of(locs, &ws, member)?,
    };
    let own_lead = member.is_none() && own_lead_folder(locs, &ws, &folder);
    if own_lead {
        // Rubban's own lead folder must exist; stale files go only once this launch holds it.
        paths::ensure_private_dir(&lead_dir(locs, &ws.name))?;
    }
    if member.is_none() && !own_lead {
        // A chosen lead folder (FR-039): missing or unreadable refuses; Rubban never creates it.
        let readable = nix::unistd::access(&folder, nix::unistd::AccessFlags::R_OK | nix::unistd::AccessFlags::X_OK).is_ok();
        if !folder.is_dir() || !readable {
            return Err(LaunchRefusedError::with("lead_folder_missing", [("path", s(&folder.to_string_lossy()))]).into());
        }
    } else if !folder.is_dir() {
        return Err(LaunchRefusedError::with("missing_path", [("member", s(&name))]).into());
    }
    let session = tmux::session_name(&ws.name, &name);
    let existing = tmux::find(&session)?;
    if let Some(e) = &existing
        && !e.owned()
    {
        return Err(LaunchRefusedError::with("name_clash", [("session", s(&session))]).into());
    }
    let worktree = args.worktree.as_deref();
    let claim = match worktree {
        None => real(&folder),
        Some(wt) => copy_folder(Path::new(&real(&folder)), wt).to_string_lossy().into_owned(),
    };
    // 011: only a resume can find its window still there.
    if let ConversationSource::Id(cid) = &args.conversation {
        let window = window_of(conn, &ws, cid, worktree)?;
        clear_window(conn, &ws, &session, existing.as_ref(), &window, &claim, member)?;
    }
    let limit = if worktree.is_some() { 1 } else { effective_folder_limit(locs, Path::new(&claim), &ws) };
    let token = settings::new_token();
    // Plan documents only where Rubban owns the folder: the lead's own (F7, S3).
    let plans = own_lead && args.mode == "plan";
    let sid = args.session_args.session_id.clone().or_else(|| args.session_args.resume.clone());
    let recorded = tx(conn, || -> Result<(String, String, String, String)> {
        let conversation_id = match args.conversation {
            ConversationSource::Id(id) => id,
            ConversationSource::Create(f) => f(&ws)?,
        };
        let window = window_of(conn, &ws, &conversation_id, worktree)?;
        let address = address_of(conn, &ws, &conversation_id, &name, worktree)?;
        let token_hash = settings::token_hash(&token);
        let cwd = folder.to_string_lossy();
        let roster = if member.is_none() { Some(lead_mod::roster_hash(&ws)) } else { None };
        let lid = repo::record_launch(
            conn,
            &repo::NewLaunch {
                workspace: &ws.name,
                member,
                kind: if member.is_none() { "lead_session" } else { "member_session" },
                tmux_session: &session,
                tmux_window: &window,
                argv: &[],
                settings_path: None,
                cwd: Some(&cwd),
                hook_token_hash: Some(&token_hash),
                launch_mode: Some(&args.launch_mode),
                brief_revision: brief_given.as_ref().map(|g| g.revision),
                board_origin: args.origin == "board",
                session_name: Some(&address),
                roster_hash: roster.as_deref(),
            },
        )?;
        repo::link_launch(conn, &lid, &conversation_id, sid.as_deref(), None)?;
        repo::claim_folder(conn, &claim, &conversation_id, &lid, None, limit.max(0) as usize)?;
        repo::mark_running(conn, &conversation_id)?;
        Ok((lid, conversation_id, window, address))
    });
    let (lid, conversation_id, window, address) = match recorded {
        Ok(v) => v,
        Err(LaunchError::Store(StoreError::FolderHeld { folder: f, holder, holders })) => {
            return Err(LaunchRefusedError::with(
                "folder_held",
                [
                    ("conversation", s(&holder)),
                    ("folder", s(&f)),
                    ("holders", json!(holders)),
                    ("member", opt(member)), // whose start it was, so the board names it right
                ],
            )
            .into());
        }
        Err(LaunchError::Store(StoreError::AlreadyInTicket { holder })) => {
            return Err(LaunchRefusedError::with("already_in_ticket", [("conversation", s(&holder))]).into());
        }
        Err(LaunchError::Store(StoreError::Conversation { code, .. })) => return refuse(&code),
        Err(e) => return Err(e),
    };
    let mode = args.mode.clone();
    let run = || -> std::result::Result<bool, Fail> {
        let excl = match &member_cfg {
            Some(m) => excludes(m),
            None if own_lead => vec![],
            None => lead_excludes(&ws, &folder),
        };
        let rc: Remote = match &args.remote_control {
            None => ws.remote_control_for(member).0.into(),
            Some(r) => r.clone(),
        };
        let status_line = owner_status_line(&folder, worktree);
        let plans_dir = plans.then(|| settings::plans_directory(&lid));
        let settings_file = settings::write(
            locs,
            &ws.name,
            &name,
            &excl,
            &token,
            Some(&lid),
            plans_dir.as_deref(),
            rc.is_on(),
            status_line.as_ref(),
        )?;
        // This launch's own copy of the brief, from the verified bytes (Codex G008-5).
        let delivered = match &brief_given {
            Some(g) => Some(brief::deliver(locs, &ws.name, &lid, g)?),
            None => None,
        };
        if own_lead {
            lead_mod::clear_folder(locs, &ws);
        }
        let prompt = ticket_prompt(conn, &ws, &conversation_id, &address)?;
        let mut appended = match (&delivered, member) {
            (Some(d), Some(_)) => d.instructions.clone(),
            _ => None,
        };
        if member.is_none() {
            let lead_text = lead_mod::roster(&ws, &args.plan_members, delivered.as_ref());
            appended = Some(lead_mod::write_prompt(locs, &ws.name, &lid, prompt.as_ref(), None, Some(&lead_text))?);
        } else if prompt.is_some() {
            let member_brief = delivered.as_ref().map(|d| d.text.as_slice());
            appended = Some(lead_mod::write_prompt(locs, &ws.name, &lid, prompt.as_ref(), member_brief, None)?);
        }
        let model = args
            .model
            .clone()
            .filter(|m| !m.is_empty())
            .or_else(|| if member_cfg.is_none() { ws.lead.model.clone() } else { member_cfg.as_ref().and_then(|m| m.model.clone()) });
        let argv = argv::build(&argv::Build {
            name: &address, // its messaging address (011 research R4)
            settings_file: &settings_file,
            model: model.as_deref(),
            session: args.session_args.clone(),
            plan: mode == "plan" && args.launch_mode == "new",
            brief_file: appended.as_deref(),
            brief_docs: delivered.as_ref().and_then(|d| d.docs.as_deref()),
            worktree,
            remote_control: rc,
        })
        .map_err(|e| match e {
            argv::BuildError::ClaudeMissing => Fail::ClaudeMissing,
            other => Fail::Other(LaunchRefusedError::new(&other.to_string()).into()),
        })?;
        conn.execute(
            "UPDATE launch_record SET argv = ?, settings_path = ?, statusline = ? WHERE id = ?",
            rusqlite::params![
                py::dumps(&json!(argv)),
                settings_file.to_string_lossy(),
                settings::statusline_state(status_line.as_ref()),
                lid
            ],
        )
        .map_err(|e| Fail::Other(StoreError::from(e).into()))?;
        let created = tmux::find(&session)?.is_none();
        // 011 R6: only the lead gets its launch id and secret (least privilege).
        let mut env = BTreeMap::new();
        if member.is_none() {
            env.insert(LAUNCH_ENV.to_string(), lid.clone());
            env.insert(TOKEN_ENV.to_string(), token.clone());
        }
        if created {
            tmux::create_session(&session, &ws.name, &name, &folder, &window, &argv, &env)?;
        } else {
            tmux::add_window_argv(&session, &window, &folder, &argv, &env)?;
        }
        Ok(created)
    };
    let created = match run() {
        Ok(c) => c,
        Err(Fail::Other(e)) => return Err(e),
        Err(fail) => {
            // Nothing runs: the claim and the conversation's "running" are undone at once.
            let (code, brief_fail) = match &fail {
                Fail::Tmux(c) => (c.clone(), false),
                Fail::Brief(c) => (c.clone(), true),
                Fail::Unsafe => ("UnsafeLocationError".into(), true),
                Fail::Os(n) => (n.to_string(), false),
                Fail::ClaudeMissing => ("ClaudeMissingError".into(), false),
                Fail::Other(_) => unreachable!(),
            };
            let user = args.user_id.as_deref();
            repo::end_launch(conn, &lid, None)?;
            repo::mark_stopped(conn, &conversation_id)?;
            repo::add_lifecycle_event(conn, &conversation_id, "start_refused", &args.origin, user, Some(&json!({"code": code})), None)?;
            if args.launch_mode == "resume" && !args.restarting {
                repo::set_resume_failed(conn, &conversation_id, Some("launch_failed"))?;
                repo::add_lifecycle_event(
                    conn,
                    &conversation_id,
                    "resume_failed",
                    &args.origin,
                    user,
                    Some(&json!({"reason": "launch_failed"})),
                    None,
                )?;
            }
            if brief_fail {
                // The brief could not be delivered: refused, never started without it.
                return Err(LaunchRefusedError::with("brief_invalid", [("reason", s("delivery"))]).into());
            }
            return refuse("tmux_failed");
        }
    };
    lock::mark_running(locs, &ws.name)?;
    if created
        && let Some(m) = &member_cfg
        && args.side_windows
    {
        // Side windows are not the conversation: a failure never undoes it (G002-5).
        match add_side_windows(conn, &ws, m, &session) {
            Ok(()) => {}
            Err(LaunchError::Tmux(_)) => tracing::warn!("side windows of {session} could not all start"),
            Err(e) => return Err(e),
        }
    }
    repo::add_lifecycle_event(
        conn,
        &conversation_id,
        &args.event,
        &args.origin,
        args.user_id.as_deref(),
        Some(&json!({"mode": mode})),
        None,
    )?;
    Ok(Started { conversation_id, launch_id: lid, outcome: "started".into() })
}

fn thread(conn: &Connection, conversation_id: &str) -> Result<(Conversation, Option<Ticket>)> {
    let Some(c) = repo::get_conversation(conn, conversation_id)? else { return refuse("not_found") };
    let t = match &c.ticket_id {
        Some(tid) => repo::get_ticket(conn, tid)?,
        None => None,
    };
    Ok((c, t))
}

/// The tmux window a conversation runs in: its copy's, else its thread id (011), else (before
/// tickets) the member's one `claude` window.
fn window_of(conn: &Connection, ws: &Workspace, conversation_id: &str, worktree: Option<&str>) -> Result<String> {
    if let Some(wt) = worktree {
        return Ok(copy_window(wt));
    }
    let (c, t) = thread(conn, conversation_id)?;
    Ok(match t {
        None => tmux::CLAUDE_WINDOW.to_string(),
        Some(t) => tk::thread_id(&ws.ticket_prefix(), t.number, &c.thread_ref),
    })
}

/// The session's `--name`, its messaging address (011 research R4).
fn address_of(conn: &Connection, ws: &Workspace, conversation_id: &str, name: &str, worktree: Option<&str>) -> Result<String> {
    let (c, t) = thread(conn, conversation_id)?;
    let Some(t) = t else {
        return Ok(match worktree {
            None => name.to_string(),
            Some(wt) => format!("{name}-{wt}"),
        });
    };
    let agent = c.member.as_deref().unwrap_or(tk::LEAD_AGENT);
    Ok(tk::address(&ws.ticket_prefix(), t.number, agent, c.thread_ref.is_empty(), worktree))
}

/// What a ticketed launch is told about its conversation (011 R7); None before tickets.
fn ticket_prompt(conn: &Connection, ws: &Workspace, conversation_id: &str, address: &str) -> Result<Option<lead_mod::TicketPrompt>> {
    let (c, t) = thread(conn, conversation_id)?;
    let Some(t) = t else { return Ok(None) };
    let prefix = ws.ticket_prefix();
    let lead = c.member.is_none();
    let mut others = Vec::new();
    if lead {
        for e in repo::roster(conn, &t.id, false)? {
            if e.agent != tk::LEAD_AGENT {
                let first = e.agent == t.started_agent;
                others.push((tk::address(&prefix, t.number, &e.agent, first, None), e.agent));
            }
        }
    }
    Ok(Some(lead_mod::TicketPrompt {
        r#ref: tk::format_ref(&prefix, t.number),
        address: address.to_string(),
        starting: c.thread_ref.is_empty(),
        lead,
        roster: others,
        rub: if lead { lead_mod::rub_command() } else { String::new() },
    }))
}

/// Before a conversation starts again in its own window: refuse while a live claude still runs
/// there, else make room, closing any launch still recorded for the window.
fn clear_window(
    conn: &Connection,
    ws: &Workspace,
    session: &str,
    existing: Option<&tmux::Session>,
    window: &str,
    claim: &str,
    member: Option<&str>,
) -> Result<()> {
    if existing.is_some() && tmux::windows(session)?.iter().any(|w| w.name == window) {
        if !tmux::claude_dead(session, window)? {
            let holder = match repo::folder_holder(conn, claim)? {
                Some(h) => Some(h),
                None => running_in_window(conn, ws, member)?,
            };
            return Err(LaunchRefusedError::with("folder_held", [("conversation", opt(holder.as_deref())), ("folder", s(claim))]).into());
        }
        tmux::kill_window(session, window, &ws.name)?; // its claude exited: make room
    }
    for old in repo::active_launches(conn, &ws.name)? {
        if old.tmux_session == session && old.tmux_window == window && !old.side() {
            let current = repo::current_session(conn, &old.id)?;
            repo::end_launch(conn, &old.id, None)?;
            if let Some((cid, _)) = current
                && repo::mark_stopped(conn, &cid)?
            {
                repo::add_lifecycle_event(conn, &cid, "ended", "tmux", None, None, None)?;
            }
        }
    }
    Ok(())
}

/// The owner's status line for the folder this session really starts in (008 U2, C8). None:
/// the Claude Code in use is too old (or unknown) for Rubban's status line.
fn owner_status_line(folder: &Path, worktree: Option<&str>) -> Option<settings::OwnerStatusLine> {
    if !versioncheck::supports("statusline_usage", version().as_deref()) {
        return None;
    }
    let home = resumable::claude_home();
    let Some(wt) = worktree else { return Some(settings::owner_status_line(folder, &home, None, true)) };
    let member = PathBuf::from(real(folder));
    let copy = copy_folder(&member, wt);
    if copy.is_dir() {
        return Some(settings::owner_status_line(&copy, &home, None, true));
    }
    // Not created yet: its committed settings are the member's, not its local layer (U9).
    Some(settings::owner_status_line(&member, &home, None, false))
}

/// A copy only for a member whose opt-in is on, with a plain slug (US8, FR-070).
fn copy_allowed(ws: &Workspace, member: Option<&str>, slug: &str) -> Result<()> {
    let enabled = match member {
        Some(m) => member_of(ws, m)?.worktrees,
        None => false,
    };
    if !enabled {
        return Err(LaunchRefusedError::with("worktrees_not_enabled", [("member", s(member.unwrap_or(LEAD)))]).into());
    }
    if !cfg::slug_re().is_match(slug) {
        return Err(LaunchRefusedError::with("bad_worktree", [("worktree", s(slug))]).into());
    }
    require(&["worktree"])
}

fn member_of<'w>(ws: &'w Workspace, name: &str) -> Result<&'w Member> {
    ws.member(name).ok_or_else(|| LaunchRefusedError::with("unknown_member", [("member", s(name))]).into())
}

/// The member's start commands, each in its own window of `session`, unless already there.
pub fn add_side_windows(conn: &Connection, ws: &Workspace, member: &Member, session: &str) -> Result<()> {
    let present: HashSet<String> = tmux::windows(session)?.into_iter().map(|w| w.name).collect();
    for cmd in &member.start_commands {
        if !present.contains(&cmd.name) {
            tmux::add_window(session, &cmd.name, &member.path, &cmd.command)?;
            repo::record_launch(
                conn,
                &repo::NewLaunch {
                    workspace: &ws.name,
                    member: Some(&member.name),
                    kind: "aux_window",
                    tmux_session: session,
                    tmux_window: &cmd.name,
                    argv: std::slice::from_ref(&cmd.command),
                    settings_path: None,
                    cwd: None,
                    hook_token_hash: None,
                    launch_mode: None,
                    brief_revision: None,
                    board_origin: false,
                    session_name: None,
                    roster_hash: None,
                },
            )?;
        }
    }
    Ok(())
}

/// The brief this launch is given (FR-051): always for the lead; for a member when ticked, or
/// for a preset with `brief = true`. Unticked: nothing.
fn brief_of(locs: &Locations, conn: &Connection, ws: &Workspace, member: Option<&str>, preset_brief: bool) -> Result<Option<Given>> {
    if let Some(m) = member
        && !(member_of(ws, m)?.brief || preset_brief)
    {
        return Ok(None);
    }
    match brief::for_launch(locs, conn, &ws.name) {
        Ok(g) => Ok(g),
        Err(brief::Error::Brief(b)) => Err(LaunchRefusedError::with("brief_invalid", [("reason", s(&b.code))]).into()),
        Err(e) => Err(e.into()),
    }
}

/// A resume or branch gets the current brief when the member is ticked today, or when the
/// conversation itself started with one (maintainer decision W4). A removed member gets none.
fn resumed_brief(locs: &Locations, conn: &Connection, ws: &Workspace, c: &Conversation) -> Result<Option<Given>> {
    if let Some(m) = &c.member
        && ws.member(m).is_none()
    {
        return Ok(None);
    }
    brief_of(locs, conn, ws, c.member.as_deref(), c.brief_revision_started.is_some())
}

fn policy(ws: &Workspace, origin: &str) -> Result<()> {
    if origin == "board" && !ws.board.start_conversations {
        return refuse("board_start_disabled"); // FR-018, one check for every entry
    }
    Ok(())
}

// --- entry points ------------------------------------------------------------------------------

/// `start`'s keyword arguments (Python defaults via `Default`).
#[derive(Debug, Clone)]
pub struct StartOpts {
    pub member: Option<String>,
    pub mode: String,
    pub origin: String,
    pub user_id: Option<String>,
    pub related_to: Option<String>,
    pub preset: Option<String>,
    pub plan_of: Option<String>,
    pub plan_members: Vec<String>,
    /// the caller already holds this member's launch lock
    pub under_lock: bool,
    pub worktree: Option<String>,
    pub remote_control: Option<Remote>,
    pub ticket: Option<String>,
    pub added_how: String,
    pub bootstrap: bool,
    pub alongside: bool,
}

impl Default for StartOpts {
    fn default() -> Self {
        StartOpts {
            member: None,
            mode: "normal".into(),
            origin: "cli".into(),
            user_id: None,
            related_to: None,
            preset: None,
            plan_of: None,
            plan_members: vec![],
            under_lock: false,
            worktree: None,
            remote_control: None,
            ticket: None,
            added_how: "choice".into(),
            bootstrap: false,
            alongside: false,
        }
    }
}

/// The keyword arguments of `resume`, `branch`, `restart` and `related` (each reads its own).
#[derive(Debug, Clone)]
pub struct Opts {
    pub origin: String,
    pub user_id: Option<String>,
    pub allow_unknown: bool,
    pub remote_control: Option<Remote>,
    pub alongside: bool,
    /// `related` only
    pub mode: String,
}

impl Default for Opts {
    fn default() -> Self {
        Opts { origin: "cli".into(), user_id: None, allow_unknown: false, remote_control: None, alongside: false, mode: "normal".into() }
    }
}

/// A new conversation with `o.member` (None: the lead). A `preset` (FR-019) supplies the mode,
/// model and side windows; it never carries a permission setting. `plan_of` links a member plan
/// conversation to its lead plan conversation. 011: `ticket` is the ticket it joins as the
/// agent's next thread; without one (and without `plan_of`) it starts a new ticket in the same
/// transaction as the launch. `alongside`: run beside the member's other tickets (FR-020),
/// else `busy_elsewhere`.
pub fn start(locs: &Locations, conn: &Connection, ws: &Workspace, o: &StartOpts) -> Result<Started> {
    let _once = OneVersionRead::new();
    let member = o.member.as_deref();
    policy(ws, &o.origin)?;
    let chosen = match o.preset.as_deref().filter(|p| !p.is_empty()) {
        Some(p) => match ws.presets.iter().find(|x| x.name == p) {
            Some(c) => Some(c.clone()),
            None => return Err(LaunchRefusedError::with("unknown_preset", [("preset", s(p))]).into()),
        },
        None => None,
    };
    let mode = chosen.as_ref().map(|c| c.mode.clone()).unwrap_or_else(|| o.mode.clone());
    if mode == "plan" {
        require(&["plan_mode"])?;
    }
    if let Some(wt) = &o.worktree {
        copy_allowed(ws, member, wt)?;
    }
    folder_of(locs, ws, member)?; // an unknown member refuses before anything else is read
    let preset_brief = chosen.as_ref().is_some_and(|c| c.brief);
    let given: Cell<Option<i64>> = Cell::new(None);
    let given_ref = &given;
    let brief_for = move |now: &Workspace| -> Result<Option<Given>> {
        let g = brief_of(locs, conn, now, member, preset_brief)?;
        given_ref.set(g.as_ref().map(|g| g.revision)); // the conversation records its revision
        Ok(g)
    };
    // Rubban chooses the session id when the CLI can take it; an older one is bound from the
    // first verified SessionStart instead (001 behaviour, R1).
    let sid = versioncheck::supports("session_id_flag", version().as_deref()).then(new_session_id);
    let mut joins = o.ticket.clone();
    if joins.is_none()
        && let Some(plan_of) = &o.plan_of
    {
        joins = repo::get_conversation(conn, plan_of)?.and_then(|p| p.ticket_id);
    }
    if !o.alongside && o.worktree.is_none() {
        busy_check(conn, ws, member, joins.as_deref())?;
    }
    let sid_c = sid.clone();
    let create = move |now: &Workspace| -> Result<String> {
        // A new ticket: empty ones go first, so it takes the number they leave.
        if joins.is_none() && o.related_to.is_none() {
            repo::drop_empty_tickets(conn, &now.name, 0)?;
        }
        let (tid, r) = place(conn, now, member, joins.as_deref(), &o.origin, o.user_id.as_deref(), &o.added_how, o.bootstrap)?;
        let folder = real(&folder_of(locs, now, member)?);
        let origin = if o.plan_of.is_some() {
            "plan_member"
        } else if o.related_to.is_some() {
            "related"
        } else {
            "new"
        };
        Ok(repo::create_conversation(
            conn,
            &repo::CreateConversation {
                workspace: &now.name,
                member,
                folder: Some(&folder),
                origin,
                origin_id: o.plan_of.as_deref().or(o.related_to.as_deref()),
                start_mode: &mode,
                worktree: o.worktree.as_deref(),
                state: "stopped",
                claude_session_id: sid_c.as_deref(),
                bound_source: sid_c.as_ref().map(|_| "launch_flag"),
                brief_revision_started: given_ref.get(),
                ticket_id: Some(&tid),
                thread_ref: &r,
                ..Default::default()
            },
        )?)
    };
    let args = LaunchArgs {
        conversation: ConversationSource::Create(Box::new(create)),
        member: o.member.clone(),
        mode: chosen.as_ref().map(|c| c.mode.clone()).unwrap_or_else(|| o.mode.clone()),
        origin: o.origin.clone(),
        user_id: o.user_id.clone(),
        launch_mode: "new".into(),
        session_args: SessionArgs { session_id: sid, ..Default::default() },
        event: "started".into(),
        folder: None,
        model: chosen.as_ref().and_then(|c| c.model.clone()),
        side_windows: chosen.as_ref().is_none_or(|c| c.side_windows),
        plan_members: o.plan_members.clone(),
        brief_given: BriefFor::Decide(Box::new(brief_for)),
        worktree: o.worktree.clone(),
        remote_control: o.remote_control.clone(),
        restarting: false,
    };
    if o.under_lock { launch_locked(locs, conn, ws, args) } else { launch(locs, conn, ws, args) }
}

/// 011 FR-020: a member running for other tickets is not started for this one unless the user
/// chose to switch it or run it alongside. The lead is never "busy".
pub fn busy_check(conn: &Connection, ws: &Workspace, member: Option<&str>, ticket: Option<&str>) -> Result<()> {
    let Some(member) = member else { return Ok(()) };
    // A separate copy never makes the member busy in its own folder (FR-073).
    let others: Vec<String> = repo::running_threads(conn, &ws.name, Some(member))?
        .into_iter()
        .filter(|c| (ticket.is_none() || c.ticket_id.as_deref() != ticket) && c.worktree.is_none())
        .map(|c| c.id)
        .collect();
    if let Some(first) = others.first() {
        return Err(LaunchRefusedError::with(
            "busy_elsewhere",
            [("conversation", s(first)), ("holders", json!(others)), ("member", s(member))],
        )
        .into());
    }
    Ok(())
}

/// The user's "switch here" (011 FR-020): stop a member's running threads outside
/// `keep_ticket` (all of them for a new ticket). Separate copies stay. Returns those stopped.
pub fn switch_away(
    locs: &Locations,
    conn: &Connection,
    ws: &Workspace,
    member: Option<&str>,
    keep_ticket: Option<&str>,
    origin: &str,
    user_id: Option<&str>,
) -> Result<Vec<String>> {
    let Some(member) = member else { return Ok(vec![]) };
    let mut stopped = Vec::new();
    for c in repo::running_threads(conn, &ws.name, Some(member))? {
        let elsewhere = c.worktree.is_none() && (keep_ticket.is_none() || c.ticket_id.as_deref() != keep_ticket);
        if elsewhere && stop(conn, ws, &c.id, origin, user_id, Some(locs))? {
            stopped.push(c.id);
        }
    }
    Ok(stopped)
}

/// A ticket event's source for a launch's origin (the board, else the CLI).
pub fn event_source(origin: &str) -> &'static str {
    if origin == "board" { "board" } else { "cli" }
}

fn conversation_error(code: &str, id: &str) -> StoreError {
    StoreError::Conversation { code: code.into(), conversation_id: Some(id.into()) }
}

/// The ticket a new conversation belongs to and its thread suffix: a new ticket, or the
/// agent's next thread in `ticket`, whose roster it joins. Inside the launch transaction.
#[allow(clippy::too_many_arguments)]
fn place(
    conn: &Connection,
    ws: &Workspace,
    member: Option<&str>,
    ticket: Option<&str>,
    origin: &str,
    user_id: Option<&str>,
    added_how: &str,
    bootstrap: bool,
) -> Result<(String, String)> {
    let agent = member.unwrap_or(tk::LEAD_AGENT);
    let source = event_source(origin);
    let Some(ticket) = ticket else {
        let t = repo::create_ticket(conn, &ws.name, &ws.ticket_prefix(), agent, user_id, source, bootstrap, None)?;
        return Ok((t.id, String::new()));
    };
    let t = match repo::get_ticket(conn, ticket)? {
        Some(t) if t.workspace == ws.name => t,
        _ => return Err(conversation_error("not_found", ticket).into()),
    };
    if t.state != "open" {
        return Err(conversation_error("ticket_closed", ticket).into());
    }
    let r = tk::next_thread_ref(&repo::thread_refs(conn, &t.id)?, agent, &t.started_agent);
    let added_by = if added_how == "lead_request" { "lead" } else { "user" };
    repo::add_to_roster(conn, &t.id, agent, added_by, added_how, source, user_id)?;
    repo::touch_ticket(conn, &t.id, None)?;
    Ok((t.id, r))
}

/// Bring `member` into a ticket with its thread running (011 FR-012, FR-013): its newest
/// thread there resumes when it can, else a new thread starts.
#[allow(clippy::too_many_arguments)]
pub fn join(
    locs: &Locations,
    conn: &Connection,
    ws: &Workspace,
    ticket: &str,
    member: &str,
    origin: &str,
    user_id: Option<&str>,
    alongside: bool,
    added_how: &str,
) -> Result<Started> {
    let t = match repo::get_ticket(conn, ticket)? {
        Some(t) if t.workspace == ws.name => t,
        _ => return refuse("not_found"),
    };
    if t.state != "open" {
        return refuse("ticket_closed");
    }
    member_of(ws, member)?;
    let latest = repo::latest_thread(conn, &t.id, member)?;
    if let Some(l) = &latest
        && repo::is_live(conn, &l.id)?
    {
        return Err(LaunchRefusedError::with("running", [("conversation", s(&l.id))]).into());
    }
    if let Some(l) = latest.filter(|l| l.state != "archived") {
        let o = Opts { origin: origin.into(), user_id: user_id.map(String::from), alongside, ..Default::default() };
        match resume(locs, conn, ws, &l.id, &o) {
            Ok(started) => {
                let added_by = if added_how == "lead_request" { "lead" } else { "user" };
                repo::add_to_roster(conn, &t.id, member, added_by, added_how, event_source(origin), user_id)?;
                return Ok(started);
            }
            Err(LaunchError::Refused(r)) if r.code == "not_resumable" => {}
            Err(e) => return Err(e),
        }
    }
    start(
        locs,
        conn,
        ws,
        &StartOpts {
            member: Some(member.into()),
            origin: origin.into(),
            user_id: user_id.map(String::from),
            ticket: Some(t.id.clone()),
            added_how: added_how.into(),
            alongside,
            ..Default::default()
        },
    )
}

/// Approve a lead's pending request for a member (011 FR-014), starting it as `choice` says
/// (`start`; `switch`: its other threads stop first; `alongside`), or decline it. The member
/// starts before the request is marked approved.
#[allow(clippy::too_many_arguments)]
pub fn decide_request(
    locs: &Locations,
    conn: &Connection,
    ws: &Workspace,
    request_id: &str,
    approve: bool,
    choice: &str,
    origin: &str,
    user_id: Option<&str>,
) -> Result<AgentRequest> {
    let req = repo::get_agent_request(conn, request_id)?;
    let t = match &req {
        Some(r) => repo::get_ticket(conn, &r.ticket_id)?,
        None => None,
    };
    let (Some(req), Some(t)) = (req, t) else { return Err(conversation_error("request_not_pending", request_id).into()) };
    if req.state != "pending" || t.workspace != ws.name {
        return Err(conversation_error("request_not_pending", request_id).into());
    }
    if approve {
        if choice == "switch" {
            for cid in switch_away(locs, conn, ws, Some(&req.agent), Some(&req.ticket_id), origin, user_id)? {
                let came_from = repo::get_conversation(conn, &cid)?.and_then(|c| c.ticket_id);
                repo::add_ticket_event(
                    conn,
                    &t.id,
                    "switched",
                    event_source(origin),
                    Some(&req.agent),
                    user_id,
                    Some(&json!({"from_ticket": came_from})),
                    None,
                )?;
            }
        }
        join(locs, conn, ws, &req.ticket_id, &req.agent, origin, user_id, choice == "alongside", "lead_request")?;
    }
    Ok(repo::decide_agent_request(conn, request_id, approve, approve.then_some(choice), user_id, event_source(origin))?)
}

/// Close a ticket (011 FR-040): its running threads stop (records kept), then it is closed.
/// 013: with `outcome` (checked before any thread stops) it is recorded as how it ended.
/// `suggested`: the user confirmed the Lead's suggestion. Returns the conversations stopped.
#[allow(clippy::too_many_arguments)]
pub fn close_ticket(
    locs: &Locations,
    conn: &Connection,
    ws: &Workspace,
    ticket: &str,
    origin: &str,
    user_id: Option<&str>,
    outcome: Option<&str>,
    note: Option<&str>,
    replaced_by: Option<&str>,
    suggested: bool,
) -> Result<Vec<String>> {
    let t = match repo::get_ticket(conn, ticket)? {
        Some(t) if t.workspace == ws.name => t,
        _ => return refuse("not_found"),
    };
    let source = event_source(origin);
    if let Some(out) = outcome {
        repo::check_outcome(conn, &t, out, note.filter(|n| !n.is_empty()), replaced_by, source)?;
    } else if note.is_some() || replaced_by.is_some() {
        return Err(conversation_error("bad_outcome", &t.id).into());
    }
    // Only a suggestion that is current and says the same is recorded as confirmed.
    let nonempty = |v: Option<&str>| v.filter(|x| !x.is_empty()).map(String::from);
    let suggested = suggested
        && t.suggested_outcome.is_some()
        && t.suggested_outcome.as_deref() == outcome
        && nonempty(t.suggested_ticket.as_deref()) == nonempty(replaced_by);
    let mut stopped = Vec::new();
    for c in repo::ticket_conversations(conn, &t.id)? {
        if repo::is_live(conn, &c.id)? && stop(conn, ws, &c.id, origin, user_id, Some(locs))? {
            stopped.push(c.id);
        }
    }
    tx(conn, || -> Result<()> {
        if t.state == "open" {
            repo::set_ticket_state(conn, &t.id, "closed", source, user_id, outcome.is_some(), suggested)?;
        }
        if let Some(out) = outcome {
            repo::set_outcome(conn, &t.id, out, note, replaced_by, None, source, user_id, suggested)?;
        }
        Ok(())
    })?;
    Ok(stopped)
}

/// The project's ticket a typed id or reference names; the text itself when none does.
pub fn resolve_ticket(conn: &Connection, ws: &Workspace, text: &str) -> Result<String> {
    if let Some(t) = repo::get_ticket(conn, text)?
        && t.workspace == ws.name
    {
        return Ok(t.id);
    }
    let Some(q) = tk::parse_ref(text) else { return Ok(text.into()) };
    let old_prefix = q.prefix.as_deref().is_some_and(|p| p != ws.ticket_prefix());
    if old_prefix && repo::prefix_owner(conn, q.prefix.as_deref().unwrap_or(""))?.as_deref() != Some(ws.name.as_str()) {
        return Ok(text.into());
    }
    Ok(repo::ticket_by_number(conn, &ws.name, q.number)?.map(|t| t.id).unwrap_or_else(|| text.into()))
}

/// 013: how the ticket ended (None while open), the tickets it replaces, and the Lead's current
/// suggestion (the board's `TicketItem`, `rub ticket --json`).
pub fn outcome_view(conn: &Connection, t: &Ticket, prefix: &str) -> Result<Value> {
    let link = |id: Option<&str>| -> Result<Value> {
        let other = match id.filter(|i| !i.is_empty()) {
            Some(i) => repo::get_ticket(conn, i)?,
            None => None,
        };
        Ok(match other {
            None => Value::Null,
            Some(o) => json!({"id": o.id, "ref": tk::format_ref(prefix, o.number), "title": o.title}),
        })
    };
    let outcome = match &t.outcome {
        None => Value::Null,
        Some(v) => json!({
            "value": v, "note": t.outcome_note, "replaced_by": link(t.outcome_ticket.as_deref())?,
            "days": t.outcome_days, "source": t.outcome_source, "suggested": t.outcome_suggested,
            "at": t.outcome_at,
        }),
    };
    // A suggestion to mark it replaced by a ticket that is gone can't be taken (FR-013).
    let gone = t.suggested_outcome.as_deref() == Some("replaced") && t.suggested_ticket.is_none();
    let suggestion = match &t.suggested_outcome {
        Some(o) if !gone => json!({
            "outcome": o, "note": t.suggested_note,
            "replaced_by": link(t.suggested_ticket.as_deref())?, "at": t.suggested_at,
        }),
        _ => Value::Null,
    };
    let replaces = repo::replacing(conn, &t.id)?.iter().map(|r| link(Some(&r.id))).collect::<Result<Vec<_>>>()?;
    Ok(json!({"outcome": outcome, "replaces": replaces, "suggestion": suggestion}))
}

/// 013 FR-021: with `auto_close_days` set, close each open ticket idle that long with nothing
/// running in it, as `inactive`, source `rubban`. One transaction. Returns the ids.
pub fn auto_close(conn: &Connection, ws: &Workspace, at: Option<&str>) -> Result<Vec<String>> {
    let Some(days) = ws.tickets.auto_close_days else { return Ok(vec![]) };
    Ok(repo::transaction(conn, || {
        let closed = repo::auto_close_candidates(conn, &ws.name, days, at)?;
        for tid in &closed {
            repo::set_ticket_state(conn, tid, "closed", "rubban", None, true, false)?;
            repo::set_outcome(conn, tid, "inactive", None, None, Some(days), "rubban", None, false)?;
        }
        Ok(closed)
    })?)
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct ThreadOutcome {
    pub agent: String,
    pub conversation: Option<String>,
    /// "resumed" | "running" | "not_resumable" | a launch refusal code
    pub outcome: String,
    pub params: Map<String, Value>,
}

/// Reopen a closed (or archived) ticket; it starts nothing (FR-017). With `resume_threads`
/// each roster agent's newest thread is resumed, each with its own outcome.
pub fn reopen_ticket(
    locs: &Locations,
    conn: &Connection,
    ws: &Workspace,
    ticket: &str,
    resume_threads: bool,
    origin: &str,
    user_id: Option<&str>,
) -> Result<Vec<ThreadOutcome>> {
    let t = match repo::get_ticket(conn, ticket)? {
        Some(t) if t.workspace == ws.name => t,
        _ => return refuse("not_found"),
    };
    let source = event_source(origin);
    if t.state == "archived" {
        for c in repo::ticket_conversations(conn, &t.id)? {
            repo::unarchive_conversation(conn, &c.id)?;
        }
    }
    if t.state != "open" {
        repo::set_ticket_state(conn, &t.id, "open", source, user_id, false, false)?;
    }
    let mut out = Vec::new();
    if !resume_threads {
        return Ok(out);
    }
    for e in repo::roster(conn, &t.id, false)? {
        let Some(latest) = repo::latest_thread(conn, &t.id, &e.agent)? else { continue };
        let thread_outcome = |outcome: &str, params: Map<String, Value>| ThreadOutcome {
            agent: e.agent.clone(),
            conversation: Some(latest.id.clone()),
            outcome: outcome.into(),
            params,
        };
        if repo::is_live(conn, &latest.id)? {
            out.push(thread_outcome("running", Map::new()));
            continue;
        }
        let o = Opts { origin: origin.into(), user_id: user_id.map(String::from), ..Default::default() };
        match resume(locs, conn, ws, &latest.id, &o) {
            Ok(_) => out.push(thread_outcome("resumed", Map::new())),
            Err(LaunchError::Refused(r)) => out.push(thread_outcome(&r.code, r.params)),
            Err(e) => return Err(e),
        }
    }
    Ok(out)
}

/// A closed ticket, and each of its threads, archived. An open one is closed first; a running
/// thread refuses (`conversation_running`).
pub fn archive_ticket(conn: &Connection, ws: &Workspace, ticket: &str, origin: &str, user_id: Option<&str>) -> Result<()> {
    let t = match repo::get_ticket(conn, ticket)? {
        Some(t) if t.workspace == ws.name => t,
        _ => return refuse("not_found"),
    };
    let source = event_source(origin);
    repo::transaction(conn, || {
        for c in repo::ticket_conversations(conn, &t.id)? {
            repo::archive_conversation(conn, &c.id)?;
        }
        if t.state != "archived" {
            if t.state == "open" {
                repo::set_ticket_state(conn, &t.id, "closed", source, user_id, false, false)?;
            }
            repo::set_ticket_state(conn, &t.id, "archived", source, user_id, false, false)?;
        }
        Ok(())
    })?;
    Ok(())
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct MemberOutcome {
    pub member: String,
    /// "started" | "start_failed" | "stop_failed"
    pub outcome: String,
    pub conversation: Option<String>,
    pub code: Option<String>,
    pub params: Map<String, Value>,
}

impl MemberOutcome {
    fn new(member: &str, outcome: &str) -> Self {
        MemberOutcome { member: member.into(), outcome: outcome.into(), conversation: None, code: None, params: Map::new() }
    }

    fn failed(member: &str, outcome: &str, code: &str, params: Map<String, Value>) -> Self {
        MemberOutcome { code: Some(code.into()), params, ..Self::new(member, outcome) }
    }

    fn started(member: &str, conversation: String) -> Self {
        MemberOutcome { conversation: Some(conversation), ..Self::new(member, "started") }
    }
}

/// A lead plan conversation and, for each named member, a plan conversation linked to it
/// (FR-041). Every name is checked first; then each member reports its own outcome.
pub fn start_lead_plan(
    locs: &Locations,
    conn: &Connection,
    ws: &Workspace,
    members: &[String],
    origin: &str,
    user_id: Option<&str>,
) -> Result<(Started, Vec<MemberOutcome>)> {
    let _once = OneVersionRead::new();
    let mut names: Vec<String> = Vec::new();
    for m in members {
        if !names.contains(m) {
            names.push(m.clone());
        }
    }
    for name in &names {
        member_of(ws, name)?;
    }
    let base = StartOpts { mode: "plan".into(), origin: origin.into(), user_id: user_id.map(String::from), ..Default::default() };
    let lead = start(locs, conn, ws, &StartOpts { member: None, plan_members: names.clone(), ..base.clone() })?;
    let mut results = Vec::new();
    for name in &names {
        let o = StartOpts { member: Some(name.clone()), plan_of: Some(lead.conversation_id.clone()), ..base.clone() };
        match start(locs, conn, ws, &o) {
            Ok(s) => results.push(MemberOutcome::started(name, s.conversation_id)),
            Err(LaunchError::Refused(r)) => results.push(MemberOutcome::failed(name, "start_failed", &r.code, r.params)),
            Err(e) => return Err(e),
        }
    }
    Ok((lead, results))
}

/// The conversation holding a member's own folder now, if any (R4): the member's plan
/// conversation first, else the member's own oldest, else the folder's oldest.
pub fn holding(conn: &Connection, ws: &Workspace, member: &str) -> Result<Option<Conversation>> {
    let m = member_of(ws, member)?;
    let mut held = Vec::new();
    for cid in repo::folder_holders(conn, &real(&m.path))? {
        if let Some(c) = repo::get_conversation(conn, &cid)? {
            held.push(c);
        }
    }
    let mine: Vec<&Conversation> = held.iter().filter(|c| c.member.as_deref() == Some(member)).collect();
    let best = mine.iter().find(|c| c.start_mode == "plan").or(mine.first()).map(|c| (*c).clone());
    if best.is_some() || !held.is_empty() {
        return Ok(best.or_else(|| held.first().cloned()));
    }
    match running_in_window(conn, ws, Some(member))? {
        Some(cid) => Ok(repo::get_conversation(conn, &cid)?),
        None => Ok(None),
    }
}

/// From a reviewed plan to normal conversations (FR-044, research R19). `holders` maps each
/// chosen member to the conversation the user saw holding its folder (None: free); a holder
/// that changed is refused (`holder_changed`), before anything stops and again under each
/// member's launch lock. Each member reports its own outcome.
pub fn implement(
    locs: &Locations,
    conn: &Connection,
    ws: &Workspace,
    conversation_id: &str,
    holders: &[(String, Option<String>)],
    origin: &str,
    user_id: Option<&str>,
) -> Result<Vec<MemberOutcome>> {
    let _once = OneVersionRead::new();
    let plan = match repo::get_conversation(conn, conversation_id)? {
        Some(p) if p.workspace == ws.name => p,
        _ => return refuse("not_found"),
    };
    policy(ws, origin)?; // before anything is stopped
    for (name, _) in holders {
        member_of(ws, name)?;
    }
    for (name, expected) in holders {
        if holder_id(conn, ws, name)? != *expected {
            return Err(LaunchRefusedError::with("holder_changed", [("member", s(name))]).into());
        }
    }
    holders
        .iter()
        .map(|(name, expected)| implement_one(locs, conn, ws, &plan, name, expected.as_deref(), origin, user_id))
        .collect()
}

/// `ticket` when it is open; None (a new ticket) for none or one closed since.
fn open_ticket(conn: &Connection, ticket: Option<&str>) -> Result<Option<String>> {
    let t = match ticket.filter(|t| !t.is_empty()) {
        Some(id) => repo::get_ticket(conn, id)?,
        None => None,
    };
    Ok(t.filter(|t| t.state == "open").map(|t| t.id))
}

fn holder_id(conn: &Connection, ws: &Workspace, member: &str) -> Result<Option<String>> {
    Ok(holding(conn, ws, member)?.map(|c| c.id))
}

#[allow(clippy::too_many_arguments)]
fn implement_one(
    locs: &Locations,
    conn: &Connection,
    ws: &Workspace,
    plan: &Conversation,
    name: &str,
    expected: Option<&str>,
    origin: &str,
    user_id: Option<&str>,
) -> Result<MemberOutcome> {
    let held = match expected {
        Some(e) => repo::get_conversation(conn, e)?,
        None => None,
    };
    let stopping = held.as_ref().is_some_and(|h| h.start_mode == "plan");
    let inner = || -> Result<std::result::Result<Started, MemberOutcome>> {
        let _g = launch_guard(locs, &ws.name, name)?;
        // FR-015: an agent archived or removed since the review is refused before its folder's
        // holder is stopped.
        let fresh = fresh_workspace(locs, ws, Some(name))?;
        if holder_id(conn, &fresh, name)?.as_deref() != expected {
            return Ok(Err(MemberOutcome::failed(name, "start_failed", "holder_changed", Map::new())));
        }
        if let Some(h) = &held
            && stopping
        {
            match stop_now(conn, ws, &h.id, origin, user_id) {
                Ok(_) => {}
                Err(LaunchError::Tmux(t)) => return Ok(Err(MemberOutcome::failed(name, "stop_failed", &t.code, Map::new()))),
                Err(e) => return Err(e),
            }
        }
        // 011: the implementation is the same work, so it stays in the plan's ticket.
        let o = StartOpts {
            member: Some(name.into()),
            origin: origin.into(),
            user_id: user_id.map(String::from),
            under_lock: true,
            ticket: open_ticket(conn, plan.ticket_id.as_deref())?,
            ..Default::default()
        };
        match start(locs, conn, ws, &o) {
            Ok(s) => Ok(Ok(s)),
            Err(LaunchError::Refused(r)) => Ok(Err(MemberOutcome::failed(name, "start_failed", &r.code, r.params))),
            Err(e) => Err(e),
        }
    };
    let s = match inner() {
        Ok(Ok(s)) => s,
        Ok(Err(outcome)) => return Ok(outcome),
        Err(e) if e.is_workspace_locked() => {
            return Ok(MemberOutcome::failed(name, if stopping { "stop_failed" } else { "start_failed" }, "launch_busy", Map::new()));
        }
        // resetting, agent_archived, agent_removed, …
        Err(LaunchError::Refused(r)) => return Ok(MemberOutcome::failed(name, "start_failed", &r.code, r.params)),
        Err(e) => return Err(e),
    };
    repo::add_lifecycle_event(
        conn,
        &plan.id,
        "implementation_started",
        origin,
        user_id,
        Some(&json!({"conversation": s.conversation_id})),
        None,
    )?;
    Ok(MemberOutcome::started(name, s.conversation_id))
}

/// Every refusal of a resume known before anything runs, in one place: Resume and Restart
/// both ask it. `running_ok`: the conversation runs now (Restart stops it next).
#[allow(clippy::too_many_arguments)]
pub fn resume_preflight(
    _locs: &Locations,
    conn: &Connection,
    ws: &Workspace,
    conversation_id: &str,
    origin: &str,
    allow_unknown: bool,
    running_ok: bool,
) -> Result<Conversation> {
    policy(ws, origin)?;
    if argv::claude_executable().is_err() {
        return refuse("claude_missing"); // a Restart never stops what it then cannot start
    }
    let c = match repo::get_conversation(conn, conversation_id)? {
        Some(c) if c.workspace == ws.name => c, // never another project's conversation
        _ => return refuse("not_found"),
    };
    if !running_ok && repo::is_live(conn, conversation_id)? {
        return refuse("running");
    }
    if c.state == "archived" {
        return refuse("archived");
    }
    if let Some(tid) = &c.ticket_id
        && repo::get_ticket(conn, tid)?.is_some_and(|t| t.state != "open")
    {
        return refuse("ticket_closed"); // a closed conversation is reopened first
    }
    check_resumable(&c, allow_unknown)?;
    if let Some(m) = &c.member {
        let member = member_of(ws, m)?;
        let folder = recorded(&c).unwrap_or_else(|| member.path.clone());
        if !folder.is_dir() {
            return Err(LaunchRefusedError::with("missing_path", [("member", s(m))]).into());
        }
    }
    if c.start_mode == "plan" {
        require(&["plan_mode"])?;
    }
    if let Some(wt) = &c.worktree {
        copy_allowed(ws, c.member.as_deref(), wt)?; // never --worktree once the opt-in is off
    }
    Ok(c)
}

#[allow(clippy::too_many_arguments)]
fn resume_locked<'a>(
    locs: &Locations,
    conn: &Connection,
    ws: &Workspace,
    c: &Conversation,
    origin: &str,
    user_id: Option<&str>,
    remote_control: Option<Remote>,
    brief_given: BriefFor<'a>,
    under_lock: bool,
    model: Option<String>,
) -> Result<Started> {
    let plan_members: Vec<String> = if c.member.is_none() {
        repo::plan_member_conversations(conn, &c.id)?.into_iter().filter_map(|p| p.member).collect()
    } else {
        vec![]
    };
    let args = LaunchArgs {
        conversation: ConversationSource::Id(c.id.clone()),
        member: c.member.clone(),
        mode: c.start_mode.clone(),
        origin: origin.into(),
        user_id: user_id.map(String::from),
        launch_mode: "resume".into(),
        session_args: SessionArgs { resume: c.claude_session_id.clone(), ..Default::default() },
        event: "resumed".into(),
        folder: recorded(c),
        model,
        side_windows: true,
        plan_members,
        brief_given,
        worktree: c.worktree.clone(),
        remote_control,
        restarting: under_lock,
    };
    if under_lock { launch_locked(locs, conn, ws, args) } else { launch(locs, conn, ws, args) }
}

/// Resume a stopped conversation. `alongside`: as for `start` (011 FR-020).
pub fn resume(locs: &Locations, conn: &Connection, ws: &Workspace, conversation_id: &str, o: &Opts) -> Result<Started> {
    let _once = OneVersionRead::new();
    let c = resume_preflight(locs, conn, ws, conversation_id, &o.origin, o.allow_unknown, false)?;
    if !o.alongside && c.worktree.is_none() {
        busy_check(conn, ws, c.member.as_deref(), c.ticket_id.as_deref())?;
    }
    let cc = &c;
    let brief = BriefFor::Decide(Box::new(move |now: &Workspace| resumed_brief(locs, conn, now, cc)));
    // mark_running clears any earlier resume failure
    resume_locked(locs, conn, ws, &c, &o.origin, o.user_id.as_deref(), o.remote_control.clone(), brief, false, None)
}

/// The Remote Control choice a launch was started with (D-27): its title, else on or off.
fn remote_choice(launch: &Launch) -> Remote {
    match launch.remote_control_name() {
        Some(n) if !n.is_empty() => Remote::Title(n.to_string()),
        _ => launch.remote_control().into(),
    }
}

fn restart_failed(code: &str) -> LaunchError {
    LaunchRefusedError::with("restart_failed", [("code", s(code))]).into()
}

/// Stop a running conversation and resume it (006 R5), never one it cannot resume:
/// `waiting_on_me` while a request is pending, then every predictable resume refusal before
/// the stop; the launch lock is held throughout. The relaunch keeps the start mode and the
/// stopped launch's Remote Control choice and model; a failed stop or relaunch is
/// `restart_failed` with its `code` param, and the conversation stays resumable.
pub fn restart(locs: &Locations, conn: &Connection, ws: &Workspace, conversation_id: &str, o: &Opts) -> Result<Started> {
    let _once = OneVersionRead::new();
    let c = match repo::get_conversation(conn, conversation_id)? {
        Some(c) if c.workspace == ws.name => c,
        _ => return refuse("not_found"),
    };
    let inner = || -> Result<Started> {
        let _g = launch_guard(locs, &ws.name, c.member.as_deref().unwrap_or(LEAD))?;
        let ws = fresh_workspace(locs, ws, c.member.as_deref())?; // FR-015: before any stop
        let Some(current) = live_launch(conn, conversation_id)? else { return refuse("not_running") };
        if repo::pending_request(conn, &current.id)?.is_some() {
            return refuse("waiting_on_me");
        }
        let c = resume_preflight(locs, conn, &ws, conversation_id, &o.origin, o.allow_unknown, true)?;
        let given = resumed_brief(locs, conn, &ws, &c)?; // before the stop: it may refuse
        let remote = remote_choice(&current);
        if repo::pending_request(conn, &current.id)?.is_some() {
            return refuse("waiting_on_me"); // asked meanwhile
        }
        match stop_now(conn, &ws, conversation_id, &o.origin, o.user_id.as_deref()) {
            Ok(true) => {}
            Ok(false) => return refuse("not_running"),
            Err(LaunchError::Tmux(_)) => return Err(restart_failed("tmux_failed")),
            Err(e) => return Err(e),
        }
        let brief = match given {
            Some(g) => BriefFor::Given(g),
            None => BriefFor::None,
        };
        let model = current.model().map(String::from);
        match resume_locked(locs, conn, &ws, &c, &o.origin, o.user_id.as_deref(), Some(remote), brief, true, model) {
            Ok(s) => Ok(s),
            // The launch failed, not the conversation: Resume stays offered (R5).
            Err(LaunchError::Refused(r)) => Err(restart_failed(&r.code)),
            Err(e) => Err(e),
        }
    };
    match inner() {
        Err(e) if e.is_workspace_locked() => refuse("launch_busy"),
        other => other,
    }
}

/// A new conversation forked from `conversation_id` (FR-015), which is left as it is. A
/// running origin holds its folder, so its branch is refused `folder_held` by the claim.
pub fn branch(locs: &Locations, conn: &Connection, ws: &Workspace, conversation_id: &str, o: &Opts) -> Result<Started> {
    let _once = OneVersionRead::new();
    policy(ws, &o.origin)?;
    let c = match repo::get_conversation(conn, conversation_id)? {
        Some(c) if c.workspace == ws.name => c,
        _ => return refuse("not_found"),
    };
    check_resumable(&c, o.allow_unknown)?; // a fork needs the stored conversation too
    require(&["fork_session"])?;
    if !o.alongside && c.worktree.is_none() {
        busy_check(conn, ws, c.member.as_deref(), None)?; // a branch is a new ticket
    }
    if let Some(wt) = &c.worktree {
        copy_allowed(ws, c.member.as_deref(), wt)?; // a fork of a copy runs in that copy (S5)
    }
    let sid = new_session_id();
    let given: Cell<Option<i64>> = Cell::new(None);
    let given_ref = &given;
    let cc = &c;
    let brief_for = move |now: &Workspace| -> Result<Option<Given>> {
        let g = resumed_brief(locs, conn, now, cc)?;
        given_ref.set(g.as_ref().map(|g| g.revision));
        Ok(g)
    };
    let sid_c = sid.clone();
    let create = move |now: &Workspace| -> Result<String> {
        // 011: a branch is a new line of work, so a new ticket, linked through origin_id.
        let (tid, r) = place(conn, now, cc.member.as_deref(), None, &o.origin, o.user_id.as_deref(), "started", false)?;
        if !cc.title.is_empty() {
            let kept = if cc.title_source == "user" { "user" } else { "first_message" };
            repo::set_ticket_title(conn, &tid, &cc.title, kept, None, "board")?;
        }
        Ok(repo::create_conversation(
            conn,
            &repo::CreateConversation {
                workspace: &now.name,
                member: cc.member.as_deref(),
                folder: cc.folder.as_deref(),
                origin: "branch",
                origin_id: Some(&cc.id),
                start_mode: &cc.start_mode,
                title: &cc.title,
                title_source: &cc.title_source,
                state: "stopped",
                claude_session_id: Some(&sid_c),
                bound_source: Some("launch_flag"),
                brief_revision_started: given_ref.get(),
                worktree: cc.worktree.as_deref(),
                ticket_id: Some(&tid),
                thread_ref: &r,
                ..Default::default()
            },
        )?)
    };
    let args = LaunchArgs {
        conversation: ConversationSource::Create(Box::new(create)),
        member: c.member.clone(),
        mode: c.start_mode.clone(),
        origin: o.origin.clone(),
        user_id: o.user_id.clone(),
        launch_mode: "branch".into(),
        session_args: SessionArgs { resume: c.claude_session_id.clone(), fork: true, session_id: Some(sid) },
        event: "branched".into(),
        folder: recorded(&c),
        model: None,
        side_windows: true,
        plan_members: vec![],
        brief_given: BriefFor::Decide(Box::new(brief_for)),
        worktree: c.worktree.clone(),
        remote_control: o.remote_control.clone(),
        restarting: false,
    };
    launch(locs, conn, ws, args)
}

/// End the conversation's running session (its window only; side windows stay). With `locs`
/// the lookup and the kill happen under the session's launch lock (Codex G004-1).
pub fn stop(
    conn: &Connection,
    ws: &Workspace,
    conversation_id: &str,
    origin: &str,
    user_id: Option<&str>,
    locs: Option<&Locations>,
) -> Result<bool> {
    let Some(locs) = locs else { return stop_now(conn, ws, conversation_id, origin, user_id) };
    let c = repo::get_conversation(conn, conversation_id)?;
    let name = c.and_then(|c| c.member).unwrap_or_else(|| LEAD.into());
    let _g = match lock::launching(locs, &ws.name, &name, lock::LAUNCH_WAIT) {
        Ok(g) => g,
        Err(lock::LockError::WorkspaceLocked(_)) => return refuse("launch_busy"),
        Err(e) => return Err(e.into()),
    };
    stop_now(conn, ws, conversation_id, origin, user_id)
}

/// Python's `_stop`: the stop itself, for a caller that holds the launch lock.
pub fn stop_now(conn: &Connection, ws: &Workspace, conversation_id: &str, origin: &str, user_id: Option<&str>) -> Result<bool> {
    let Some(current) = live_launch(conn, conversation_id)? else { return Ok(false) };
    tmux::kill_window(&current.tmux_session, &current.tmux_window, &ws.name)?;
    repo::end_launch(conn, &current.id, repo::stop_source(origin))?;
    repo::mark_stopped(conn, conversation_id)?;
    repo::add_lifecycle_event(conn, conversation_id, "stopped", origin, user_id, None, None)?;
    Ok(true)
}

fn recorded(c: &Conversation) -> Option<PathBuf> {
    c.folder.as_deref().filter(|f| !f.is_empty()).map(PathBuf::from)
}

/// The same rule the board shows (R6): refuse with the reason; "unknown" only when the user
/// chose to try anyway.
fn check_resumable(c: &Conversation, allow_unknown: bool) -> Result<()> {
    let r = resumable::check(c, version().as_deref());
    if r.value == "no" {
        return Err(LaunchRefusedError::with("not_resumable", [("reason", opt(r.reason))]).into());
    }
    if r.value == "unknown" && !allow_unknown {
        return Err(LaunchRefusedError::with("not_resumable", [("reason", s("unknown"))]).into());
    }
    Ok(())
}

/// A new conversation with the same member, linked to one that cannot be resumed (FR-013a);
/// in the member's own folder, mode as asked (normal by default).
pub fn related(locs: &Locations, conn: &Connection, ws: &Workspace, conversation_id: &str, o: &Opts) -> Result<Started> {
    let _once = OneVersionRead::new();
    let c = match repo::get_conversation(conn, conversation_id)? {
        Some(c) if c.workspace == ws.name => c,
        _ => return refuse("not_found"),
    };
    start(
        locs,
        conn,
        ws,
        &StartOpts {
            member: c.member.clone(),
            mode: o.mode.clone(),
            origin: o.origin.clone(),
            user_id: o.user_id.clone(),
            related_to: Some(c.id.clone()),
            remote_control: o.remote_control.clone(),
            alongside: o.alongside,
            ..Default::default()
        },
    )
}

/// The launch a conversation is running in now, if any.
pub fn live_launch(conn: &Connection, conversation_id: &str) -> Result<Option<Launch>> {
    for lid in repo::conversation_launches(conn, conversation_id)?.iter().rev() {
        let Some(launch) = repo::get_launch(conn, lid)? else { continue };
        if launch.ended_at.is_none()
            && let Some((cid, _)) = repo::current_session(conn, lid)?
            && cid == conversation_id
        {
            return Ok(Some(launch));
        }
    }
    Ok(None)
}

/// The oldest conversation running in one of a member's (or the lead's) own-folder windows
/// (011: one per thread; a copy's `wt-` window is not the member's own folder).
pub fn running_in_window(conn: &Connection, ws: &Workspace, member: Option<&str>) -> Result<Option<String>> {
    let session = tmux::session_name(&ws.name, member.unwrap_or(LEAD));
    match tmux::find(&session)? {
        Some(f) if f.owned() => {}
        _ => return Ok(None),
    }
    for launch in repo::active_launches(conn, &ws.name)? {
        if launch.member.as_deref() == member
            && !launch.side()
            && !launch.tmux_window.starts_with(cfg::COPY_WINDOW_PREFIX)
            && !tmux::claude_dead(&session, &launch.tmux_window)?
            && let Some((cid, _)) = repo::current_session(conn, &launch.id)?
        {
            return Ok(Some(cid));
        }
    }
    Ok(None)
}
