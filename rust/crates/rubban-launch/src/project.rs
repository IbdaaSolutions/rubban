//! Port of src/rubban/launch/project.py: start and stop a whole project (workspace), every
//! member's conversation and the lead. Shared by `rub up`/`rub down` and the board's project
//! start/stop (002 US3, FR-024).

use std::collections::{BTreeMap, BTreeSet};
use std::path::Path;

use rubban_core::config::models::{Member, Workspace};
use rubban_core::launch::{lock, resumable, tmux};
use rubban_core::paths::Locations;
use rubban_core::store::repo;
use rusqlite::Connection;
use serde::Serialize;
use serde_json::{Map, Value, json};

use crate::conversation::{self as conv, LaunchError, LaunchRefusedError};
use crate::lead as lead_mod;

/// One member's outcome key (`cli:up.member.*`) and, for `folder_held`, the holding
/// conversation and its project.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct MemberStart {
    pub outcome: String,
    pub detail: Map<String, Value>,
}

impl MemberStart {
    fn of(outcome: &str) -> Self {
        MemberStart { outcome: outcome.into(), detail: Map::new() }
    }
}

fn holder(conn: &Connection, exc: &LaunchRefusedError) -> Result<Map<String, Value>, LaunchError> {
    let mut out = Map::new();
    if exc.code != "folder_held" {
        return Ok(out);
    }
    let Some(Value::String(h)) = exc.params.get("conversation") else { return Ok(out) };
    let project = repo::get_conversation(conn, h)?.map(|c| Value::String(c.workspace)).unwrap_or(Value::Null);
    out.insert("conversation".into(), Value::String(h.clone()));
    out.insert("project".into(), project);
    Ok(out)
}

/// Start (or keep) one member's conversation and its side windows. With `resume` (a
/// conversation id, see `last_resumable`) that conversation is resumed instead ("resumed").
pub fn start_member(
    locs: &Locations,
    conn: &Connection,
    ws: &Workspace,
    member: &Member,
    origin: &str,
    resume: Option<&str>,
) -> Result<MemberStart, LaunchError> {
    if !member.path.is_dir() {
        return Ok(MemberStart::of("missing_path"));
    }
    let outcome = if conv::running_in_window(conn, ws, Some(&member.name))?.is_some() {
        "running"
    } else {
        let r = match resume {
            Some(cid) => conv::resume(locs, conn, ws, cid, &conv::Opts { origin: origin.into(), ..Default::default() }),
            None => conv::start(
                locs,
                conn,
                ws,
                &conv::StartOpts { member: Some(member.name.clone()), origin: origin.into(), ..Default::default() },
            ),
        };
        match r {
            Ok(_) => {}
            Err(LaunchError::Refused(exc)) => {
                return Ok(MemberStart { outcome: refusal_outcome(&exc.code), detail: holder(conn, &exc)? });
            }
            Err(e) => return Err(e),
        }
        if resume.is_some() { "resumed" } else { "started" }
    };
    // Side windows are a launch too (012 FR-015): under the launch guard, for the member as the
    // project file says now.
    let side = || -> Result<(), LaunchError> {
        let _g = conv::launch_guard(locs, &ws.name, &member.name)?;
        let fresh = conv::fresh_workspace(locs, ws, Some(&member.name))?;
        let current = fresh.member(&member.name).expect("require_active found it");
        conv::add_side_windows(conn, &fresh, current, &tmux::session_name(&ws.name, &member.name))
    };
    match side() {
        Ok(()) => Ok(MemberStart::of(outcome)),
        Err(LaunchError::Refused(exc)) => Ok(MemberStart::of(&refusal_outcome(&exc.code))),
        Err(e) if e.is_workspace_locked() => Ok(MemberStart::of(&refusal_outcome("launch_busy"))),
        Err(e) => Err(e),
    }
}

/// Outcome "failed:<code>": the catalogue key is cli:up.member.failed.
pub const FAILED: &str = "failed";
/// Every outcome key a member start can report (the catalogue test reads this list).
pub const MEMBER_OUTCOMES: [&str; 10] =
    ["started", "running", "resumed", "started_new", "clash", "missing_path", "folder_held", "tmux_failed", "brief_invalid", FAILED];

/// Launch refusals with their own `rub up` outcome key; any other is "failed:<code>".
pub fn refusal_outcome(code: &str) -> String {
    match code {
        "missing_path" => "missing_path".into(),
        "name_clash" => "clash".into(),
        "folder_held" => "folder_held".into(),
        "tmux_failed" => "tmux_failed".into(),
        "brief_invalid" => "brief_invalid".into(),
        other => format!("{FAILED}:{other}"),
    }
}

#[derive(Debug, Clone, Default, PartialEq, Serialize)]
pub struct ProjectStart {
    /// name -> outcome key (in the project's member order)
    pub members: Vec<(String, String)>,
    /// outcome key, None when the lead was not asked for
    pub lead: Option<String>,
    /// name -> what a refusal names (folder_held: {"conversation", "project"})
    pub detail: BTreeMap<String, Map<String, Value>>,
}

/// `start_project`'s keyword arguments.
#[derive(Debug, Clone)]
pub struct ProjectStartOpts {
    pub origin: String,
    pub no_lead: bool,
    pub only: Option<Vec<String>>,
    pub resume_last: bool,
    pub all_members: bool,
}

impl Default for ProjectStartOpts {
    fn default() -> Self {
        ProjectStartOpts { origin: "cli".into(), no_lead: false, only: None, resume_last: false, all_members: false }
    }
}

/// Start (or keep) the lead, and the members named in `only` or, with `all_members`, every
/// member (011 FR-015); the caller holds the project's lock. With `resume_last` each resumes
/// its most recent resumable conversation, or starts a new one ("started_new").
pub fn start_project(locs: &Locations, conn: &Connection, ws: &Workspace, o: &ProjectStartOpts) -> Result<ProjectStart, LaunchError> {
    if o.origin == "board" && !ws.board.start_conversations {
        return Err(LaunchRefusedError::new("board_start_disabled").into());
    }
    conv::require_active(ws, None)?; // FR-021 (each launch checks the file again)
    let version = if o.resume_last { conv::claude_version() } else { None };
    let mut result = ProjectStart::default();
    // A project with no lead has nothing to call its members, so its start starts them.
    let all_members = o.all_members || !ws.lead.enabled;
    let named = |m: &str| o.only.as_ref().is_some_and(|only| only.iter().any(|n| n == m));
    for m in &ws.members {
        if !all_members && !named(&m.name) {
            continue;
        }
        if m.archived_at.is_some() && !named(&m.name) {
            continue; // FR-015: an archived agent is not started (named, it is refused)
        }
        let cid = if o.resume_last { last_resumable(conn, ws, Some(&m.name), version.as_deref())? } else { None };
        let started = match start_member(locs, conn, ws, m, &o.origin, cid.as_deref()) {
            Ok(s) => s,
            Err(LaunchError::Tmux(e)) => MemberStart::of(if e.code == "name_clash" { "clash" } else { "tmux_failed" }),
            Err(e) => return Err(e),
        };
        result.members.push((m.name.clone(), resume_outcome(&started.outcome, o.resume_last, cid.as_deref())));
        if !started.detail.is_empty() {
            result.detail.insert(m.name.clone(), started.detail);
        }
    }
    if ws.lead.enabled && !o.no_lead && o.only.as_ref().is_none_or(|v| v.is_empty()) {
        let cid = if o.resume_last { last_resumable(conn, ws, None, version.as_deref())? } else { None };
        let lead = lead_mod::start(locs, conn, ws, &o.origin, cid.as_deref(), true)?;
        result.lead = Some(resume_outcome(&lead.outcome, o.resume_last, cid.as_deref()));
        if !lead.detail.is_empty() {
            result.detail.insert(lead_mod::LEAD.into(), lead.detail);
        }
    }
    Ok(result)
}

/// A new conversation started because nothing could be resumed says so.
pub fn resume_outcome(outcome: &str, resume_last: bool, cid: Option<&str>) -> String {
    if resume_last && cid.is_none() && outcome == "started" { "started_new".into() } else { outcome.into() }
}

/// The member's (None: the lead's) most recently active stopped conversation in its own
/// folder, in an open ticket, that `resumable::check` reports available.
pub fn last_resumable(
    conn: &Connection,
    ws: &Workspace,
    member: Option<&str>,
    claude_version: Option<&[u32]>,
) -> Result<Option<String>, LaunchError> {
    let states = vec!["stopped".to_string()];
    let mut items = Vec::new();
    let mut cursor: Option<String> = None;
    loop {
        let q = repo::ConversationQuery {
            member,
            lead_only: member.is_none(),
            states: Some(&states),
            cursor: cursor.as_deref(),
            ..Default::default()
        };
        let page = repo::list_conversations(conn, &[ws.name.as_str()], &q)?;
        items.extend(page.items);
        match page.next_cursor {
            Some(c) => cursor = Some(c),
            None => break,
        }
    }
    items.sort_by(|a, b| (&b.last_activity_at, &b.id).cmp(&(&a.last_activity_at, &a.id)));
    for c in items {
        if let Some(tid) = &c.ticket_id
            && repo::get_ticket(conn, tid)?.is_some_and(|t| t.state != "open")
        {
            continue;
        }
        if c.worktree.is_none() && resumable::check(&c, claude_version).value == "available" {
            return Ok(Some(c.id));
        }
    }
    Ok(None)
}

#[derive(Debug, Clone, Default, PartialEq, Serialize)]
pub struct ProjectStop {
    /// tmux sessions ended
    pub killed: Vec<String>,
    /// FR-072: conversations in separate copies this stop ended; each copy stays, the user's.
    pub copies: Vec<Value>,
}

/// End one member's (or the lead's) sessions under its launch lock: the tmux session, its
/// launches and their conversations (stopped, with a lifecycle event).
pub fn stop_sessions(
    conn: &Connection,
    project: &str,
    name: &str,
    origin: &str,
    locs: Option<&Locations>,
    result: &mut ProjectStop,
) -> Result<(), LaunchError> {
    let _guard = match locs {
        Some(l) => Some(lock::launching(l, project, name, lock::LAUNCH_WAIT)?),
        None => None,
    };
    let session = tmux::session_name(project, name);
    if tmux::kill_session(&session, project)? {
        result.killed.push(session);
    }
    for launch in repo::active_launches(conn, project)? {
        if launch.name() != name {
            continue;
        }
        let current = repo::current_session(conn, &launch.id)?;
        repo::end_launch(conn, &launch.id, repo::stop_source(origin))?;
        if let Some((cid, _)) = current
            && repo::mark_stopped(conn, &cid)?
        {
            repo::add_lifecycle_event(conn, &cid, "stopped", origin, None, None, None)?;
            if let Some(c) = repo::get_conversation(conn, &cid)?
                && let (Some(wt), Some(folder)) = (c.worktree.as_deref(), c.folder.as_deref())
                && !wt.is_empty()
                && !folder.is_empty()
            {
                result.copies.push(json!({
                    "conversation": c.id, "member": c.member, "worktree": wt,
                    "copy_path": conv::copy_folder(Path::new(folder), wt).to_string_lossy(),
                }));
            }
        }
    }
    Ok(())
}

/// End every session Rubban started for `project`; conversations become stopped and their
/// records stay. Needs only the name (ownership tags and the database say what to stop). With
/// `locs`, each member's sessions end under that member's launch lock (Codex G005-1). The
/// caller holds the project lock.
pub fn stop_project(conn: &Connection, project: &str, origin: &str, locs: Option<&Locations>) -> Result<ProjectStop, LaunchError> {
    let mut result = ProjectStop::default();
    let mut names: BTreeSet<String> = tmux::owned_sessions(project)?.into_iter().map(|s| s.member.unwrap_or_default()).collect();
    names.extend(repo::active_launches(conn, project)?.iter().map(|l| l.name().to_string()));
    for name in &names {
        stop_sessions(conn, project, name, origin, locs, &mut result)?;
    }
    // Anything left with the project's tag is stopped the same way (Codex final-3).
    for s in tmux::owned_sessions(project)? {
        stop_sessions(conn, project, &s.member.unwrap_or_default(), origin, locs, &mut result)?;
    }
    result.killed.extend(tmux::kill_owned(project)?); // sessions without a member tag
    Ok(result)
}
