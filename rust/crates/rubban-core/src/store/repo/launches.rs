//! Launches, observations, pending permission dialogs and card views (repo.py lines 1-510).

use chrono::{DateTime, FixedOffset};
use rusqlite::{Connection, OptionalExtension, Row, params};
use serde::Serialize;
use serde_json::Value;

use super::{exists, json_col, parse_dt, query_all, query_opt, wipe};
use super::{close_launch_sessions, release_claim};
use crate::state::{Obs, moves_past};
use crate::store::db::{Result, clean_detail, new_id, now, py};

/// Launches that are not sessions: a member's start-command window and (007) its partner shell.
pub const SIDE_KINDS: &[&str] = &["aux_window", "partner_shell"];

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Launch {
    pub id: String,
    pub workspace: String,
    pub member: Option<String>,
    pub kind: String,
    pub tmux_session: String,
    pub tmux_window: String,
    pub started_at: DateTime<FixedOffset>,
    pub ended_at: Option<DateTime<FixedOffset>>,
    pub claude_session_id: Option<String>,
    pub argv: Vec<String>,
    pub settings_path: Option<String>,
    pub cwd: Option<String>,
    pub hook_token_hash: Option<String>,
    pub bound_at: Option<String>,
    /// "new" | "resume" | "branch"; None before 002
    pub launch_mode: Option<String>,
    pub permission_mode: Option<String>,
    pub permission_mode_at: Option<String>,
    /// the hook event that reported it (v17)
    pub permission_mode_event: Option<String>,
    pub brief_revision: Option<i64>,
    pub board_origin: bool,
    /// 008: installed, too_old, owner_off, owner_unsupported, managed; None before v14
    pub statusline: Option<String>,
    /// 011: the --name it was given (its address)
    pub session_name: Option<String>,
    /// 012: a lead's roster at launch (FR-036)
    pub roster_hash: Option<String>,
}

impl Launch {
    pub fn name(&self) -> &str {
        self.member.as_deref().unwrap_or("lead")
    }

    /// Not a session: a start-command window or a partner shell.
    pub fn side(&self) -> bool {
        SIDE_KINDS.contains(&self.kind.as_str())
    }

    /// Started with Claude Code's Remote Control (D-27), read from its own command line.
    pub fn remote_control(&self) -> bool {
        self.argv.iter().any(|a| a == "--remote-control" || a.starts_with("--remote-control="))
    }

    /// The model it was started with (`--model=<name>`).
    pub fn model(&self) -> Option<&str> {
        self.argv
            .iter()
            .find_map(|a| a.strip_prefix("--model="))
            .filter(|m| !m.is_empty())
    }

    /// The Remote Control session title it was started with (`--remote-control=<name>`).
    pub fn remote_control_name(&self) -> Option<&str> {
        self.argv
            .iter()
            .find_map(|a| a.strip_prefix("--remote-control="))
            .filter(|m| !m.is_empty())
    }
}

fn opt_dt(v: Option<String>) -> rusqlite::Result<Option<DateTime<FixedOffset>>> {
    v.filter(|s| !s.is_empty()).map(|s| parse_dt(&s)).transpose()
}

pub(crate) fn launch_row(r: &Row) -> rusqlite::Result<Launch> {
    let argv: String = r.get("argv")?;
    Ok(Launch {
        id: r.get("id")?,
        workspace: r.get("workspace")?,
        member: r.get("member")?,
        kind: r.get("kind")?,
        tmux_session: r.get("tmux_session")?,
        tmux_window: r.get("tmux_window")?,
        started_at: parse_dt(&r.get::<_, String>("started_at")?)?,
        ended_at: opt_dt(r.get("ended_at")?)?,
        claude_session_id: r.get("claude_session_id")?,
        argv: serde_json::from_str(&argv).unwrap_or_default(),
        settings_path: r.get("settings_path")?,
        cwd: r.get("cwd")?,
        hook_token_hash: r.get("hook_token_hash")?,
        bound_at: r.get("bound_at")?,
        launch_mode: r.get("launch_mode")?,
        permission_mode: r.get("permission_mode")?,
        permission_mode_at: r.get("permission_mode_at")?,
        permission_mode_event: r.get("permission_mode_event")?,
        brief_revision: r.get("brief_revision")?,
        board_origin: r.get::<_, i64>("board_origin")? != 0,
        statusline: r.get("statusline")?,
        session_name: r.get("session_name")?,
        roster_hash: r.get("roster_hash")?,
    })
}

/// What `record_launch` writes (Python keyword arguments).
#[derive(Debug, Clone, Default)]
pub struct NewLaunch<'a> {
    pub workspace: &'a str,
    pub member: Option<&'a str>,
    pub kind: &'a str,
    pub tmux_session: &'a str,
    pub tmux_window: &'a str,
    pub argv: &'a [String],
    pub settings_path: Option<&'a str>,
    pub cwd: Option<&'a str>,
    pub hook_token_hash: Option<&'a str>,
    pub launch_mode: Option<&'a str>,
    pub brief_revision: Option<i64>,
    pub board_origin: bool,
    pub session_name: Option<&'a str>,
    /// the roster a lead was given at launch (012 FR-036); None for every other launch
    pub roster_hash: Option<&'a str>,
}

pub fn record_launch(conn: &Connection, l: &NewLaunch) -> Result<String> {
    let lid = new_id();
    conn.execute(
        "INSERT INTO launch_record (id, workspace, member, kind, tmux_session, tmux_window, argv, \
         settings_path, started_at, cwd, hook_token_hash, launch_mode, brief_revision, \
         board_origin, session_name, roster_hash) \
         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        params![
            lid, l.workspace, l.member, l.kind, l.tmux_session, l.tmux_window,
            py::dumps_strs(l.argv), l.settings_path, now(), l.cwd, l.hook_token_hash,
            l.launch_mode, l.brief_revision, l.board_origin as i64, l.session_name, l.roster_hash
        ],
    )?;
    Ok(lid)
}

/// The permission mode a hook last reported for this launch (FR-040), and which hook event.
pub fn set_permission_mode(
    conn: &Connection,
    launch_id: &str,
    mode: Option<&str>,
    at: Option<&str>,
    event: Option<&str>,
) -> Result<()> {
    conn.execute(
        "UPDATE launch_record SET permission_mode = ?, permission_mode_at = ?, \
         permission_mode_event = ? WHERE id = ?",
        params![mode, at.map(str::to_owned).unwrap_or_else(now), event, launch_id],
    )?;
    Ok(())
}

pub fn active_launches(conn: &Connection, workspace: &str) -> Result<Vec<Launch>> {
    query_all(
        conn,
        "SELECT * FROM launch_record WHERE workspace = ? AND ended_at IS NULL ORDER BY started_at",
        [workspace],
        launch_row,
    )
}

/// Every launch, in any project, that has not ended.
pub fn live_launch_ids(conn: &Connection) -> Result<std::collections::HashSet<String>> {
    Ok(super::first_column(conn, "SELECT id FROM launch_record WHERE ended_at IS NULL", [])?
        .into_iter()
        .collect())
}

pub fn get_launch(conn: &Connection, launch_id: &str) -> Result<Option<Launch>> {
    query_opt(conn, "SELECT * FROM launch_record WHERE id = ?", [launch_id], launch_row)
}

pub fn find_session_launch(
    conn: &Connection,
    workspace: &str,
    member: Option<&str>,
    kind: &str,
) -> Result<Option<Launch>> {
    match member {
        None => query_opt(
            conn,
            "SELECT * FROM launch_record WHERE workspace = ? AND kind = ? AND ended_at IS NULL \
             AND member IS NULL ORDER BY started_at DESC LIMIT 1",
            params![workspace, kind],
            launch_row,
        ),
        Some(m) => query_opt(
            conn,
            "SELECT * FROM launch_record WHERE workspace = ? AND kind = ? AND ended_at IS NULL \
             AND member = ? ORDER BY started_at DESC LIMIT 1",
            params![workspace, kind, m],
            launch_row,
        ),
    }
}

/// End a launch. `ended_by` only from a Rubban stop action (`rub down`, the board's stop): it is
/// what makes the session read "Stopped" (005 data-model). Any other end leaves it NULL.
pub fn end_launch(conn: &Connection, launch_id: &str, ended_by: Option<&str>) -> Result<()> {
    forget_all_dialogs(conn, launch_id)?; // an ended session keeps no pending command
    let at = now();
    conn.execute(
        "UPDATE launch_record SET ended_at = ?, ended_by = ? WHERE id = ? AND ended_at IS NULL",
        params![at, ended_by, launch_id],
    )?;
    close_launch_sessions(conn, launch_id, Some(&at))?;
    release_claim(conn, launch_id) // its folder is free again (R4)
}

/// What `ended_by` a stop action from `origin` records: only a rub command or a board action.
pub fn stop_source(origin: &str) -> Option<&'static str> {
    match origin {
        "cli" => Some("cli"),
        "board" => Some("board"),
        _ => None,
    }
}

/// `(source, at)` when Rubban stopped this session and it has not run since. Never inferred
/// from `ended_at` alone (Constitution V).
pub fn last_stop(
    conn: &Connection,
    workspace: &str,
    name: &str,
    kind: &str,
) -> Result<Option<(String, String)>> {
    let member = if kind == "lead_session" { None } else { Some(name) };
    let r: Option<(Option<String>, Option<String>)> = query_opt(
        conn,
        "SELECT ended_at, ended_by FROM launch_record WHERE workspace = ? AND kind = ? \
         AND member IS ? ORDER BY started_at DESC, id DESC LIMIT 1",
        params![workspace, kind, member],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?;
    let Some((Some(ended_at), Some(ended_by))) = r else { return Ok(None) };
    let active = exists(
        conn,
        "SELECT 1 FROM launch_record WHERE workspace = ? AND kind = ? AND member IS ? \
         AND ended_at IS NULL LIMIT 1",
        params![workspace, kind, member],
    )?;
    Ok(if active { None } else { Some((ended_by, ended_at)) })
}

/// The session's process was seen gone (its pane dead). Not `ended_at`: the launch keeps its
/// Offline card; this only lets its leftovers be cleaned.
pub fn mark_exited(conn: &Connection, launch_id: &str) -> Result<()> {
    conn.execute(
        "UPDATE launch_record SET exited_at = ? WHERE id = ? AND exited_at IS NULL",
        params![now(), launch_id],
    )?;
    Ok(())
}

pub fn exited(conn: &Connection, launch_id: &str) -> Result<bool> {
    let r: Option<Option<String>> =
        query_opt(conn, "SELECT exited_at FROM launch_record WHERE id = ?", [launch_id], |r| r.get(0))?;
    Ok(matches!(r, Some(Some(_))))
}

pub fn bind_claude_session(
    conn: &Connection,
    launch_id: &str,
    session_id: &str,
    at: Option<&str>,
) -> Result<()> {
    conn.execute(
        "UPDATE launch_record SET claude_session_id = ?, bound_at = ? WHERE id = ?",
        params![session_id, at.map(str::to_owned).unwrap_or_else(now), launch_id],
    )?;
    Ok(())
}

/// What `add_observation` records (Python keyword arguments).
#[derive(Debug, Clone, Default)]
pub struct NewObservation<'a> {
    pub launch_id: Option<&'a str>,
    pub source: &'a str,
    pub kind: &'a str,
    pub received_at: Option<&'a str>,
    pub prompt_id: Option<&'a str>,
    pub origin: Option<&'a str>,
    /// allow-listed by `clean_detail`: anything else is dropped
    pub detail: Option<&'a serde_json::Map<String, Value>>,
    pub event_id: Option<&'a str>,
    pub claude_session_id: Option<&'a str>,
}

/// Record an observation and return its id; None when an event with this id was already
/// recorded (a replayed spool).
pub fn add_observation(conn: &Connection, o: &NewObservation) -> Result<Option<String>> {
    let oid = new_id();
    let empty = serde_json::Map::new();
    let n = conn.execute(
        "INSERT OR IGNORE INTO observation (id, launch_id, source, kind, received_at, prompt_id, \
         origin, detail, event_id, claude_session_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        params![
            oid, o.launch_id, o.source, o.kind,
            o.received_at.map(str::to_owned).unwrap_or_else(now), o.prompt_id, o.origin,
            clean_detail(o.detail.unwrap_or(&empty)), o.event_id, o.claude_session_id
        ],
    )?;
    Ok((n == 1).then_some(oid))
}

fn truthy(v: &Value) -> bool {
    match v {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::Number(n) => n.as_f64().is_some_and(|f| f != 0.0),
        Value::String(s) => !s.is_empty(),
        Value::Array(a) => !a.is_empty(),
        Value::Object(o) => !o.is_empty(),
    }
}

/// Python `str(value)` for the scalar details kept.
fn py_str(v: &Value) -> String {
    match v {
        Value::String(s) => s.clone(),
        Value::Bool(true) => "True".into(),
        Value::Bool(false) => "False".into(),
        other => other.to_string(),
    }
}

fn obs_row(r: &rusqlite::Row) -> rusqlite::Result<Obs> {
    let detail = json_col(r, "detail")?;
    let summary = ["notification_type", "reason", "error", "status"]
        .iter()
        .find_map(|k| detail.get(*k).filter(|v| truthy(v)).map(py_str));
    Ok(Obs {
        kind: r.get("kind")?,
        source: r.get("source")?,
        at: parse_dt(&r.get::<_, String>("received_at")?)?,
        prompt_id: r.get("prompt_id")?,
        origin: r.get("origin")?,
        detail: summary,
        tool: detail.get("tool_name").and_then(Value::as_str).map(str::to_owned),
    })
}

pub fn observations(conn: &Connection, launch_id: &str) -> Result<Vec<Obs>> {
    query_all(
        conn,
        "SELECT kind, source, received_at, prompt_id, origin, detail FROM observation \
         WHERE launch_id = ? ORDER BY received_at, id",
        [launch_id],
        obs_row,
    )
}

/// How many observations a launch has and the newest rowid among them: an observation is never
/// changed or removed one by one, so while the count still matches, rows after that rowid are
/// all that is new.
pub fn observation_mark(conn: &Connection, launch_id: &str) -> Result<(i64, i64)> {
    Ok(conn.query_row(
        "SELECT COUNT(*), COALESCE(MAX(rowid), 0) FROM observation WHERE launch_id = ?",
        [launch_id],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?)
}

/// A launch's observations after `after_rowid`, each with its sort key (received_at, id).
pub fn observations_after(conn: &Connection, launch_id: &str, after_rowid: i64) -> Result<Vec<((String, String), Obs)>> {
    query_all(
        conn,
        "SELECT id, kind, source, received_at, prompt_id, origin, detail FROM observation \
         WHERE launch_id = ? AND rowid > ?",
        rusqlite::params![launch_id, after_rowid],
        |r| Ok(((r.get::<_, String>("received_at")?, r.get::<_, String>("id")?), obs_row(r)?)),
    )
}

/// Anything after a permission request that means it is no longer the thing being asked.
const SUPERSEDES: &[&str] = &[
    "prompt_submitted", "tool_started", "tool_completed", "turn_ended", "turn_failed",
    "session_started", "session_ended", "permission_denied", "notified:elicitation_dialog",
    "notified:agent_needs_input", "notified:idle_prompt", "permission_answered",
    "permission_denied_by_board", "turn_interrupted_by_board",
];

fn detail_tool(detail: Option<&str>) -> Option<String> {
    let v: Value = serde_json::from_str(detail.filter(|d| !d.is_empty()).unwrap_or("{}")).ok()?;
    v.get("tool_name").and_then(Value::as_str).filter(|t| !t.is_empty()).map(str::to_owned)
}

fn later_events(
    conn: &Connection,
    launch_id: &str,
    received_at: &str,
    id: &str,
) -> Result<Vec<(String, Option<String>)>> {
    query_all(
        conn,
        "SELECT kind, detail FROM observation WHERE launch_id = ? \
         AND (received_at > ? OR (received_at = ? AND id > ?)) \
         AND kind IN (SELECT value FROM json_each(?))",
        params![launch_id, received_at, received_at, id, py::dumps_strs(SUPERSEDES)],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )
}

/// The permission request a session is waiting on NOW: (observation id, tool name if reported).
/// None when nothing is pending, when anything has happened since the latest request, or when
/// two requests are open at once (which one the dialog shows is not known).
pub fn pending_request(conn: &Connection, launch_id: &str) -> Result<Option<(String, Option<String>)>> {
    type Req = (String, Option<String>, String);
    let latest: Option<Req> = query_opt(
        conn,
        "SELECT id, detail, received_at FROM observation WHERE launch_id = ? \
         AND kind = 'permission_requested' ORDER BY received_at DESC, id DESC LIMIT 1",
        [launch_id],
        |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
    )?;
    let Some((rid, rdetail, rat)) = latest else { return Ok(None) };
    let request_tool = detail_tool(rdetail.as_deref());
    let later = later_events(conn, launch_id, &rat, &rid)?;
    if later
        .iter()
        .any(|(k, d)| moves_past(k, detail_tool(d.as_deref()).as_deref(), request_tool.as_deref()))
    {
        return Ok(None);
    }
    let others: Vec<Req> = query_all(
        conn,
        "SELECT id, detail, received_at FROM observation WHERE launch_id = ? \
         AND kind = 'permission_requested' AND id != ?",
        params![launch_id, rid],
        |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
    )?;
    for (oid, odetail, oat) in others {
        let after = later_events(conn, launch_id, &oat, &oid)?;
        let other_tool = detail_tool(odetail.as_deref());
        if !after
            .iter()
            .any(|(k, d)| moves_past(k, detail_tool(d.as_deref()).as_deref(), other_tool.as_deref()))
        {
            return Ok(None);
        }
    }
    Ok(Some((rid, request_tool)))
}

pub fn answered(conn: &Connection, request_id: &str) -> Result<bool> {
    exists(conn, "SELECT 1 FROM permission_answer WHERE request_id = ?", [request_id])
}

fn one_text(conn: &Connection, sql: &str, arg: &str) -> Result<Option<String>> {
    Ok(conn.query_row(sql, [arg], |r| r.get::<_, Option<String>>(0)).optional()?.flatten())
}

/// The prompt id of a launch's latest submitted prompt (its open turn, while it works).
pub fn latest_prompt(conn: &Connection, launch_id: &str) -> Result<Option<String>> {
    one_text(
        conn,
        "SELECT prompt_id FROM observation WHERE launch_id = ? AND kind = 'prompt_submitted' \
         ORDER BY received_at DESC, id DESC LIMIT 1",
        launch_id,
    )
}

pub fn request_prompt(conn: &Connection, request_id: &str) -> Result<Option<String>> {
    one_text(conn, "SELECT prompt_id FROM observation WHERE id = ?", request_id)
}

pub fn dialog_fingerprint(conn: &Connection, request_id: &str) -> Result<Option<String>> {
    one_text(conn, "SELECT fingerprint FROM pending_dialog WHERE request_id = ?", request_id)
}

/// The command a permission request asks to run, from Claude Code's own hook (Bash only), kept
/// only while that request is pending (Constitution VI v1.4.0).
pub fn remember_command(conn: &Connection, launch_id: &str, request_id: &str, command: &str) -> Result<()> {
    conn.execute(
        "INSERT OR IGNORE INTO pending_dialog (request_id, launch_id, command, seen_at) \
         VALUES (?, ?, ?, ?)",
        params![request_id, launch_id, command, now()],
    )?;
    Ok(())
}

/// Bind the request to the dialog that showed its command (set once, never replaced).
pub fn remember_dialog(conn: &Connection, request_id: &str, fingerprint: &str) -> Result<()> {
    conn.execute(
        "UPDATE pending_dialog SET fingerprint = ? WHERE request_id = ? AND fingerprint IS NULL",
        params![fingerprint, request_id],
    )?;
    Ok(())
}

pub fn dialog_command(conn: &Connection, request_id: &str) -> Result<Option<String>> {
    one_text(conn, "SELECT command FROM pending_dialog WHERE request_id = ?", request_id)
}

pub fn forget_all_dialogs(conn: &Connection, launch_id: &str) -> Result<()> {
    let n = conn.execute("DELETE FROM pending_dialog WHERE launch_id = ?", [launch_id])?;
    wipe(conn, n);
    Ok(())
}

/// No command outlives its session, however the session ended (Constitution VI v1.4.0).
pub fn forget_ended_dialogs(conn: &Connection) -> Result<()> {
    let n = conn.execute(
        "DELETE FROM pending_dialog WHERE launch_id NOT IN \
         (SELECT id FROM launch_record WHERE ended_at IS NULL)",
        [],
    )?;
    wipe(conn, n);
    Ok(())
}

/// A request no longer pending keeps nothing: its command is never kept in history.
pub fn forget_dialogs(conn: &Connection, launch_id: &str, keep: Option<&str>) -> Result<()> {
    let n = conn.execute(
        "DELETE FROM pending_dialog WHERE launch_id = ? AND request_id IS NOT ?",
        params![launch_id, keep],
    )?;
    wipe(conn, n);
    Ok(())
}

pub fn last_liveness(conn: &Connection, launch_id: &str) -> Result<Option<String>> {
    one_text(
        conn,
        "SELECT kind FROM observation WHERE launch_id = ? AND source = 'tmux' \
         ORDER BY received_at DESC LIMIT 1",
        launch_id,
    )
}

pub fn last_opened(conn: &Connection, user_id: &str, launch_id: &str) -> Result<Option<DateTime<FixedOffset>>> {
    let r: Option<String> = query_opt(
        conn,
        "SELECT last_opened_at FROM card_view WHERE user_id = ? AND launch_id = ?",
        params![user_id, launch_id],
        |r| r.get(0),
    )?;
    Ok(opt_dt(r)?)
}

pub fn mark_opened(conn: &Connection, user_id: &str, launch_id: &str) -> Result<()> {
    conn.execute(
        "INSERT INTO card_view (user_id, launch_id, last_opened_at) VALUES (?, ?, ?) \
         ON CONFLICT (user_id, launch_id) DO UPDATE SET last_opened_at = excluded.last_opened_at",
        params![user_id, launch_id, now()],
    )?;
    Ok(())
}

/// Latest tmux liveness observation and its detail (used for side windows).
pub fn liveness(conn: &Connection, launch_id: &str) -> Result<Option<(String, Value)>> {
    query_opt(
        conn,
        "SELECT kind, detail FROM observation WHERE launch_id = ? AND source = 'tmux' \
         ORDER BY received_at DESC LIMIT 1",
        [launch_id],
        |r| Ok((r.get(0)?, json_col(r, "detail")?)),
    )
}
