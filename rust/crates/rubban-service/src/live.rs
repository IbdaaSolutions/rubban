//! owner: service-core agent
//!
//! The board's live feed (`/api/v1/live`) and the views it sends (port of service/live.py).
//! Every message names the `project` it belongs to. Message shapes are Python's.
//!
//! Locking: functions taking `&Board` lock the connection themselves — never call them while
//! holding `board.db()`. Functions taking `conn: &Connection` are for callers holding it.

use std::collections::{BTreeMap, HashMap, HashSet};
use std::path::PathBuf;
use std::sync::Mutex;
use std::sync::atomic::{AtomicU64, Ordering};

use chrono::{DateTime, FixedOffset, Utc};
use rubban_core::config::models::{self as cfg, Workspace};
use rubban_core::config::spaces;
use rubban_core::launch::resumable;
use rubban_core::state::{Card, Lane, Obs, TURN_END, derive};
use rubban_core::store::db::{Result, py};
use rubban_core::store::{repo, reset, tickets};
use rubban_core::versioncheck;
use rusqlite::{Connection, OptionalExtension};
use serde_json::{Map, Value, json};
use tokio::sync::mpsc;

use crate::app::{Board, deps};
use crate::auth::{self, Session, User};
use crate::composer;
use crate::summary::{self, Names, card_permission_mode, launch_permission_mode, public_origin, unknown_mode};

pub const WS_CLOSE_SIGNED_OUT: u16 = 4401;
pub const TOOL_KINDS: &[&str] = &["tool_started", "tool_completed"];
/// Claude Code's tools that change files.
pub const WRITE_TOOLS: &[&str] = &["Edit", "Write", "MultiEdit", "NotebookEdit"];
pub const AGENT_AUTHORS: &[&str] = &["agent", "lead"];

fn iso(at: &DateTime<FixedOffset>) -> String {
    py::isoformat(at)
}

fn obj(v: Value) -> Map<String, Value> {
    match v {
        Value::Object(m) => m,
        _ => Map::new(),
    }
}

tokio::task_local! {
    /// Set when a query failed while a feed's messages were being built (see `checked`).
    static FAILED: std::cell::Cell<bool>;
}

fn logged<T: Default>(what: &str, r: Result<T>) -> T {
    r.unwrap_or_else(|e| {
        tracing::error!("live: {what} failed: {e}");
        let _ = FAILED.try_with(|f| f.set(true));
        T::default()
    })
}

/// A live feed never gets the empty stand-in of a failed query as if it were true (Principle
/// V): None when anything failed while `build` ran, and the caller closes the feed (1011) so
/// the board shows offline and reconnects, as Python's failed `send_json` did.
async fn checked<T>(build: impl Future<Output = T>) -> Option<T> {
    FAILED
        .scope(std::cell::Cell::new(false), async {
            let out = build.await;
            (!FAILED.with(std::cell::Cell::get)).then_some(out)
        })
        .await
}

// --- the registry of open feeds --------------------------------------------------------------

/// What the feed's socket task is told to do.
#[derive(Debug, Clone)]
pub enum Outgoing {
    Json(Value),
    Close(u16),
}

/// Messages a feed may have waiting. A viewer that stopped reading is dropped past this,
/// instead of every broadcast queueing in memory for as long as its connection lasts.
pub const FEED_QUEUE: usize = 256;

struct Client {
    session: Session,
    tx: mpsc::Sender<Outgoing>,
    /// told when the feed is dropped for not reading: its socket task ends at once
    dropped: std::sync::Arc<tokio::sync::Notify>,
    /// counts "view" changes: a snapshot begun before one does not write its memory back
    epoch: u64,
    /// the project this viewer looks at (None follows the default)
    view: Option<String>,
    /// the ticket this viewer has open in that project
    ticket: Option<String>,
    /// thread name -> version sent; `_sent`, `_plan`, `_frames`, `_workspace`
    seen: HashMap<String, String>,
    /// thread name -> (message id, content hash) of what that viewer now holds
    sent: Sent,
}

/// Per thread, the messages a viewer holds: their ids and a hash of each one's JSON.
pub type Sent = HashMap<String, Vec<(String, u64)>>;

/// The open live WebSockets (Python `live`, `owners`, `room_seen`, `views`, `ticket_views`).
#[derive(Default)]
pub struct Live {
    clients: Mutex<HashMap<u64, Client>>,
    next: AtomicU64,
    /// Snapshots are computed one at a time, as on Python's single event loop.
    turn: tokio::sync::Mutex<()>,
}

impl Live {
    /// Register a feed; its socket task drains `rx` and ends when `dropped` is notified.
    pub fn add(&self, session: Session) -> (u64, mpsc::Receiver<Outgoing>, std::sync::Arc<tokio::sync::Notify>) {
        let (tx, rx) = mpsc::channel(FEED_QUEUE);
        let dropped = std::sync::Arc::new(tokio::sync::Notify::new());
        let id = self.next.fetch_add(1, Ordering::SeqCst) + 1;
        let client = Client { session, tx, dropped: dropped.clone(), epoch: 0, view: None, ticket: None, seen: HashMap::new(), sent: HashMap::new() };
        self.clients.lock().unwrap_or_else(|p| p.into_inner()).insert(id, client);
        (id, rx, dropped)
    }

    /// The viewer chose a project (and ticket): its thread memory starts again.
    pub fn set_view(&self, id: u64, project: Option<String>, ticket: Option<String>) {
        if let Some(c) = self.clients.lock().unwrap_or_else(|p| p.into_inner()).get_mut(&id) {
            c.view = project;
            c.ticket = ticket;
            c.seen.clear();
            c.sent.clear();
            c.epoch += 1;
        }
    }

    pub fn remove(&self, id: u64) {
        self.clients.lock().unwrap_or_else(|p| p.into_inner()).remove(&id);
    }

    /// The sign-in sessions with an open feed.
    pub fn session_ids(&self) -> Vec<String> {
        let mut ids: Vec<String> = self.clients.lock().unwrap_or_else(|p| p.into_inner()).values().map(|c| c.session.id.clone()).collect();
        ids.sort();
        ids.dedup();
        ids
    }

    fn ids(&self) -> Vec<(u64, Session)> {
        self.clients.lock().unwrap_or_else(|p| p.into_inner()).iter().map(|(id, c)| (*id, c.session.clone())).collect()
    }

    /// Queue one JSON message for a feed; false when it is gone.
    pub fn send_json(&self, id: u64, v: Value) -> bool {
        self.send(id, Outgoing::Json(v))
    }

    fn send(&self, id: u64, msg: Outgoing) -> bool {
        let mut clients = self.clients.lock().unwrap_or_else(|p| p.into_inner());
        let Some(c) = clients.get(&id) else { return false };
        match c.tx.try_send(msg) {
            Ok(()) => true,
            Err(mpsc::error::TrySendError::Closed(_)) => false,
            Err(mpsc::error::TrySendError::Full(_)) => {
                // Not reading: nothing more can reach it, a close frame included.
                tracing::warn!("a live feed stopped reading; dropping it");
                c.dropped.notify_one();
                clients.remove(&id);
                false
            }
        }
    }

    fn state(&self, id: u64) -> Option<(Option<String>, Option<String>, HashMap<String, String>, Sent, u64)> {
        self.clients
            .lock()
            .unwrap_or_else(|p| p.into_inner())
            .get(&id)
            .map(|c| (c.view.clone(), c.ticket.clone(), c.seen.clone(), c.sent.clone(), c.epoch))
    }

    /// Keep a snapshot's thread memory, unless the viewer changed its view meanwhile.
    fn put_seen(&self, id: u64, seen: HashMap<String, String>, sent: Sent, epoch: u64) {
        if let Some(c) = self.clients.lock().unwrap_or_else(|p| p.into_inner()).get_mut(&id)
            && c.epoch == epoch
        {
            c.seen = seen;
            c.sent = sent;
        }
    }
}

/// Close one feed (4401 by default: its sign-in ended) and forget it.
pub fn close_socket(board: &Board, id: u64, code: u16) {
    board.live.send(id, Outgoing::Close(code));
    board.live.remove(id);
}

/// Close every feed and terminal of the given sign-in sessions.
pub async fn close_sessions(board: &Board, session_ids: &[String]) {
    for (id, s) in board.live.ids() {
        if session_ids.contains(&s.id) {
            close_socket(board, id, WS_CLOSE_SIGNED_OUT);
        }
    }
    deps::terminal_close_sessions(board, session_ids).await;
}

pub fn user_session_ids(board: &Board, user_id: &str) -> Vec<String> {
    let conn = board.db();
    let Ok(mut st) = conn.prepare("SELECT id FROM auth_session WHERE user_id = ?") else { return vec![] };
    st.query_map([user_id], |r| r.get(0)).map(|rows| rows.flatten().collect()).unwrap_or_default()
}

fn alive(board: &Board, session_id: &str) -> bool {
    auth::session_alive(&board.db(), session_id).unwrap_or(false)
}

// --- card view -------------------------------------------------------------------------------

/// When the open turn was asked: its last `prompt_submitted`, while the turn is open.
pub fn turn_started_at(card: &Card, obs: &[Obs]) -> Option<String> {
    if !matches!(card.lane, Lane::Working | Lane::WaitingOnMe) && card.reason.as_deref() != Some("stale") {
        return None;
    }
    let asked = obs.iter().filter(|o| o.kind == "prompt_submitted").max_by_key(|o| o.at)?;
    let ends: Vec<&Obs> = obs.iter().filter(|o| TURN_END.contains(&o.kind.as_str())).collect();
    let over = match asked.prompt_id.as_deref().filter(|p| !p.is_empty()) {
        Some(pid) => ends.iter().any(|o| o.prompt_id.as_deref() == Some(pid)),
        None => ends.iter().any(|o| o.at > asked.at),
    };
    (!over).then(|| iso(&asked.at))
}

/// What the open turn has done so far: the last tool, how many it started, when it was asked.
pub fn progress(card: &Card, obs: &[Obs], now: DateTime<FixedOffset>) -> Value {
    if turn_started_at(card, obs).is_none() {
        return Value::Null;
    }
    let begun = obs.iter().filter(|o| o.kind == "session_started").map(|o| o.at).max();
    let current: Vec<&Obs> = obs.iter().filter(|o| begun.is_none_or(|b| o.at >= b) && o.at <= now).collect();
    let Some(asked) = current.iter().filter(|o| o.kind == "prompt_submitted").max_by_key(|o| o.at) else { return Value::Null };
    let this_turn = |o: &Obs| match asked.prompt_id.as_deref().filter(|p| !p.is_empty()) {
        Some(pid) => o.prompt_id.as_deref() == Some(pid),
        None => o.at >= asked.at,
    };
    let mut tools: Vec<&&Obs> = current.iter().filter(|o| TOOL_KINDS.contains(&o.kind.as_str()) && this_turn(o)).collect();
    tools.sort_by_key(|o| o.at);
    let tool = tools.iter().rev().find_map(|o| o.tool.clone());
    let count = tools.iter().filter(|o| o.kind == "tool_started").count();
    let count = count.max(usize::from(tool.is_some()));
    json!({"tool": tool, "count": count, "since": iso(&asked.at)})
}

/// The folder the session was really started in.
pub fn launch_path(board: &Board, conn: &Connection, launch: &repo::Launch, ws: Option<&Workspace>) -> Result<Option<String>> {
    let c = match repo::current_session(conn, &launch.id)? {
        Some((cid, _)) => repo::get_conversation(conn, &cid)?,
        None => None,
    };
    if let Some(c) = &c
        && let (Some(w), Some(f)) = (c.worktree.as_deref(), c.folder.as_deref())
    {
        return Ok(Some(resumable::copy_folder(std::path::Path::new(f), w).to_string_lossy().into_owned()));
    }
    if let Some(cwd) = &launch.cwd {
        return Ok(Some(cwd.clone()));
    }
    if launch.kind == "lead_session" {
        return Ok(Some(board.locs.lead_dir(&launch.workspace).to_string_lossy().into_owned()));
    }
    Ok(ws.zip(launch.member.as_deref()).and_then(|(w, m)| w.member(m)).map(|m| m.path.to_string_lossy().into_owned()))
}

/// The session control a surface offers: the web terminal's state and the Remote Control link.
pub fn session_control(board: &Board, launch: &repo::Launch, card: &Card) -> (String, Option<String>) {
    let terminal = if deps::terminal_on(board) { "ready" } else { "off" };
    let rc = board.remote.state(&launch.id);
    let on = card.lane != Lane::Offline && rc.state == "on" && rc.url.is_some();
    (terminal.into(), if on { rc.url } else { None })
}

pub fn session_lock_json(conn: &Connection, conversation_id: Option<&str>, names: Option<&Names>) -> Result<Value> {
    summary::lock_json(conn, conversation_id, names)
}

/// Restart is refused while a request is pending, without a conversation, or when it cannot
/// be resumed.
pub fn restart_block(board: &Board, conn: &Connection, conversation_id: Option<&str>, waiting: bool) -> Result<Option<&'static str>> {
    if waiting {
        return Ok(Some("waiting_on_me"));
    }
    let Some(c) = (match conversation_id {
        Some(cid) => repo::get_conversation(conn, cid)?,
        None => None,
    }) else {
        return Ok(Some("no_conversation"));
    };
    let res = resumable::check(&c, board.claude_version().as_deref());
    Ok((res.value == "no").then_some("not_resumable"))
}

pub fn roster_changed(launch: &repo::Launch, ws: Option<&Workspace>) -> Value {
    match (launch.kind.as_str(), &launch.roster_hash, ws) {
        ("lead_session", Some(h), Some(ws)) => json!(*h != rubban_launch::lead::roster_hash(ws)),
        _ => Value::Null,
    }
}

/// Where a lead conversation's lead runs: `rubban` or `chosen`; null for an agent's.
pub fn lead_folder_kind(c: &repo::Conversation, ws: Option<&Workspace>) -> Value {
    match (c.member.as_ref(), ws) {
        (None, Some(ws)) => json!(if ws.lead.folder.is_some() { "chosen" } else { "rubban" }),
        _ => Value::Null,
    }
}

pub fn card_json(board: &Board, conn: &Connection, launch: &repo::Launch, card: &Card, obs: &[Obs], now: DateTime<FixedOffset>, ws: Option<&Workspace>) -> Result<Value> {
    let (mut rc, mut asked) = (board.remote.state(&launch.id), board.remote.requested(&launch.id));
    if card.lane == Lane::Offline {
        rc = crate::remote::RcState { state: "unknown", url: None, observed_at: None, source: None };
        asked = None;
    }
    let rc_on = rc.state == "on" && rc.url.is_some();
    let (enabled, answer_permissions) = {
        let s = board.service();
        (s.composer.enabled, s.composer.answer_permissions)
    };
    let waiting = card.lane == Lane::WaitingOnMe;
    let pending = if waiting { repo::pending_request(conn, &launch.id)? } else { None };
    let command = match &pending {
        Some((rid, _)) => repo::dialog_command(conn, rid)?,
        None => None,
    };
    let conversation_id = repo::launch_conversation_of(conn, &launch.id)?;
    let lock = session_lock_json(conn, conversation_id.as_deref(), None)?;
    let locked = !lock.is_null();
    let blocked = composer::block_reason(enabled, card.acting_lane(), locked);
    let asking = pending.is_some() || (!waiting && repo::pending_request(conn, &launch.id)?.is_some());
    let version = board.claude_version();
    let terminal_ok = deps::terminal_on(board);
    let requested_at = if asked.is_some() { board.remote.requested_at(&launch.id).map(|a| iso(&a)) } else { None };
    let can_answer = answer_permissions
        && launch.hook_token_hash.is_some()
        && command.as_deref().is_some_and(composer::answerable)
        && match &pending {
            Some((rid, _)) => repo::dialog_fingerprint(conn, rid)?.is_some(),
            None => false,
        };
    let permission = match &pending {
        Some((rid, tool)) => json!({
            "request": rid, "tool": tool, "command": command,
            "digest": command.as_deref().map(composer::command_digest),
        }),
        None => Value::Null,
    };
    let rc_view = if rc_on { json!({"url": rc.url, "kind": "session"}) } else { Value::Null };
    let mut out = json!({
        "id": launch.id, "name": launch.name(), "kind": launch.kind,
        "lane": card.lane.as_str(), "reason": card.reason, "error": card.error,
        "origin": public_origin(card.origin.as_deref()),
        "turn_from": summary::turn_from(conn, launch, card, obs)?,
        "model": launch.model(),
        "turn_started_at": turn_started_at(card, obs),
        "progress": progress(card, obs, now),
        "session": launch.tmux_session,
        "path": launch_path(board, conn, launch, ws)?,
        "roster_changed": roster_changed(launch, ws),
        "source": card.source,
        "observed_at": card.observed_at.map(|a| iso(&a)),
        "age_seconds": card.age_seconds(now),
        "remote_control": rc_view,
        "remote_control_state": rc.state,
        "permission_mode": card_permission_mode(launch, card, now),
        "remote_control_name": if rc_on { board.remote.title(&launch.id) } else { None },
        "remote_control_source": rc.source,
        "remote_control_observed_at": rc.observed_at.map(|a| iso(&a)),
        "remote_control_requested": asked,
        "remote_control_requested_at": requested_at,
        "terminal_available": terminal_ok,
        "terminal_state": if terminal_ok { "ready" } else { "off" },
    });
    let more = json!({
        "composer_available": blocked.is_none(),
        "composer_block_reason": blocked,
        "interrupt_block_reason": composer::interrupt_block(enabled, card.acting_lane(), locked),
        "remote_control_on_block_reason": composer::remote_control_block(enabled, card.lane, rc.state, pending.is_some(), true, asked.is_some(), launch.remote_control(), locked),
        "remote_control_off_block_reason": composer::remote_control_block(enabled, card.lane, rc.state, pending.is_some(), false, asked.is_some(), false, locked),
        "session_lock": lock,
        "retry_block_reason": composer::retry_block(enabled, card.lane, locked, asking, card.error && card.reason.as_deref() == Some("rate_limit")),
        "compact_block_reason": composer::compact_block(enabled, card.lane, locked, asking, versioncheck::supports("typed_compact", version.as_deref())),
        "attach_block_reason": composer::attach_block(enabled, locked, versioncheck::supports("image_path_read", version.as_deref()), conversation_id.is_some()),
        "restart_block_reason": restart_block(board, conn, conversation_id.as_deref(), asking)?,
        "message_policy": "unknown",
        "tool": pending.as_ref().and_then(|p| p.1.clone()),
        "permission": permission,
        "can_answer": can_answer,
        "tools": ws.map(|w| json!(w.board.tools.enabled())).unwrap_or_else(|| json!([])),
    });
    if let (Some(m), Value::Object(more)) = (out.as_object_mut(), more) {
        m.extend(more);
    }
    let fields = deps::usage_card_fields(conn, launch, card, obs, now, ws.is_some_and(|w| w.show_cost));
    if let Some(m) = out.as_object_mut() {
        m.extend(fields);
    }
    Ok(out)
}

/// Rubban stopped this session and it has not run since: by whom and when.
pub fn stop_json(conn: &Connection, workspace: &str, name: &str, kind: &str) -> Result<Value> {
    Ok(repo::last_stop(conn, workspace, name, kind)?.map(|(s, a)| json!({"source": s, "at": a})).unwrap_or(Value::Null))
}

fn workspace_json_in(board: &Board, conn: &Connection, ws: Option<&Workspace>) -> Result<Value> {
    let Some(ws) = ws else { return Ok(json!({"workspace": null})) };
    let lead_running = repo::active_launches(conn, &ws.name)?.iter().any(|l| l.kind == "lead_session");
    let mut members = vec![];
    for m in &ws.members {
        members.push(json!({
            "name": m.name, "role": m.role, "path": m.path.to_string_lossy(),
            "archived_at": m.archived_at.map(|a| iso(&a)),
            "stopped": stop_json(conn, &ws.name, &m.name, "member_session")?,
        }));
    }
    Ok(json!({
        "workspace": ws.name,
        "members": members,
        "lead": {
            "enabled": ws.lead.enabled, "running": lead_running,
            "stopped": stop_json(conn, &ws.name, "lead", "lead_session")?,
            "path": board.locs.lead_dir(&ws.name).to_string_lossy(),
        },
    }))
}

pub fn workspace_json(board: &Board, ws: Option<&Workspace>) -> Value {
    let conn = board.db();
    logged("workspace", workspace_json_in(board, &conn, ws))
}

/// The project's retention for the store's prune paths; unreadable config prunes nothing.
#[derive(Debug, Clone, Copy, Default)]
pub struct Limits {
    pub max_age_days: Option<i64>,
    pub max_messages: Option<i64>,
}

pub fn history(board: &Board, workspace: &str) -> Limits {
    match project_config(board, workspace) {
        Some(ws) => Limits { max_age_days: Some(ws.history.max_age_days), max_messages: Some(ws.history.max_messages) },
        None => Limits::default(),
    }
}

pub fn project_config(board: &Board, project: &str) -> Option<Workspace> {
    rubban_core::config::models::load_workspace(&board.locs.workspaces().join(format!("{project}.toml")), Some(&board.locs)).ok()
}

pub fn live_launch(conn: &Connection, conversation_id: &str) -> Result<Option<repo::Launch>> {
    rubban_launch::conversation::live_launch(conn, conversation_id).map_err(|e| rubban_core::store::db::StoreError::Value(e.to_string()))
}

/// One conversation as a list item.
pub fn conversation_json(board: &Board, conn: &Connection, c: &repo::Conversation, pins: &HashSet<String>, ws: Option<&Workspace>, names: Option<&Names>) -> Result<Value> {
    let members: HashSet<&str> = ws.map(|w| w.members.iter().map(|m| m.name.as_str()).collect()).unwrap_or_default();
    let last = repo::last_lifecycle(conn, &c.id)?;
    let live = repo::is_live(conn, &c.id)?;
    let running = live && observed_alive(conn, &c.id)?;
    let res = if live { None } else { Some(resumable::check(c, board.claude_version().as_deref())) };
    let current_brief = repo::current_brief_revision(conn, &c.workspace)?;
    let (outcome, days) = match c.ticket_id.as_deref() {
        Some(t) => repo::ticket_outcome(conn, t)?,
        None => (None, None),
    };
    Ok(json!({
        "id": c.id, "project": c.workspace, "member": c.member,
        "ticket": c.ticket_id, "thread_ref": if c.ticket_id.is_some() { Some(&c.thread_ref) } else { None },
        "ref": conversation_ref(conn, c, ws)?,
        "lead_folder_kind": lead_folder_kind(c, ws),
        "former_member": c.member.as_deref().is_some_and(|m| !members.contains(m)),
        "title": c.title, "title_source": c.title_source, "state": c.state,
        "start_mode": c.start_mode, "origin": c.origin, "origin_id": c.origin_id,
        "worktree": c.worktree,
        "copy_path": match (c.worktree.as_deref(), c.folder.as_deref()) {
            (Some(w), Some(f)) => Some(resumable::copy_folder(std::path::Path::new(f), w).to_string_lossy().into_owned()),
            _ => None,
        },
        "created_at": c.created_at,
        "last_activity_at": c.last_activity_at, "pinned": pins.contains(&c.id),
        "pruned": c.pruned_at.is_some(), "running": running, "starting": live && !running,
        "pruned_at": c.pruned_at,
        "resume_failed": c.resume_failed,
        "resumable": res.map(|r| json!({"value": r.value, "reason": r.reason})),
        "state_source": last.as_ref().map(|l| &l.0), "state_at": last.as_ref().map(|l| &l.1),
        "permission_mode": if live { permission_mode(conn, &c.id)? } else { unknown_mode() },
        "brief_revision_started": c.brief_revision_started,
        "brief_revision_current": current_brief,
        "brief_outdated": c.brief_revision_started.is_some() && current_brief.is_some() && current_brief != c.brief_revision_started,
        "session_lock": session_lock_json(conn, Some(&c.id), names)?,
        "ticket_outcome": outcome,
        "ticket_outcome_days": days,
    }))
}

/// The mode the running session itself last reported, with when.
pub fn permission_mode(conn: &Connection, conversation_id: &str) -> Result<Value> {
    Ok(match live_launch(conn, conversation_id)? {
        Some(l) => launch_permission_mode(&l, Utc::now().fixed_offset()),
        None => unknown_mode(),
    })
}

pub fn observed_alive(conn: &Connection, conversation_id: &str) -> Result<bool> {
    let Some(launch) = live_launch(conn, conversation_id)? else { return Ok(false) };
    if repo::last_liveness(conn, &launch.id)?.as_deref() == Some("pane_alive") {
        return Ok(true);
    }
    Ok(repo::observations(conn, &launch.id)?.iter().any(|o| o.kind == "session_started"))
}

/// One record row; an agent's reply also lists the files it names.
pub fn message_json(m: &repo::RoomMessage, viewer: &User, names: &Names, attached: &[repo::Attachment], found: &[deps::FileRef]) -> Value {
    let (name, removed) = m.user_id.as_ref().and_then(|u| names.get(u)).map(|(n, r)| (Some(n.clone()), *r)).unwrap_or((None, false));
    let mut out = json!({
        "id": m.id, "author": m.author, "user": name, "user_removed": removed,
        "mine": m.user_id.as_deref() == Some(viewer.id.as_str()),
        "mentions": m.mentions, "text": m.text, "truncated": m.truncated,
        "missed": m.missed, "origin": public_origin(m.origin.as_deref()), "created_at": m.created_at,
        "attachments": attached.iter().map(|a| json!({"id": a.id, "name": a.name, "size": a.size, "media_type": a.media_type})).collect::<Vec<_>>(),
        "kind": m.kind,
    });
    if AGENT_AUTHORS.contains(&m.author.as_str()) {
        out["files"] = json!(found.iter().map(|f| json!({"path": f.path, "rel": f.rel, "size": f.size, "kind": f.kind})).collect::<Vec<_>>());
    }
    out
}

/// `file_refs` on a blocking thread: walking a folder never holds up the service.
pub async fn found_files(messages: &[repo::RoomMessage], root: Option<PathBuf>) -> HashMap<String, Vec<deps::FileRef>> {
    let Some(root) = root else { return HashMap::new() };
    if !messages.iter().any(|m| AGENT_AUTHORS.contains(&m.author.as_str()) && !m.text.is_empty()) {
        return HashMap::new();
    }
    let msgs = messages.to_vec();
    tokio::task::spawn_blocking(move || deps::file_refs(&msgs, &root)).await.unwrap_or_default()
}

/// A page of record rows, with their attachments read in one query.
pub fn messages_json(conn: &Connection, messages: &[repo::RoomMessage], viewer: &User, names: &Names, found: &HashMap<String, Vec<deps::FileRef>>) -> Result<Vec<Value>> {
    let ids: Vec<&str> = messages.iter().map(|m| m.id.as_str()).collect();
    let attached = repo::attachments_for_messages(conn, &ids)?;
    Ok(messages
        .iter()
        .map(|m| message_json(m, viewer, names, attached.get(&m.id).map(Vec::as_slice).unwrap_or(&[]), found.get(&m.id).map(Vec::as_slice).unwrap_or(&[])))
        .collect())
}

pub fn review_json(r: &repo::Review, viewer: &User, names: &Names) -> Value {
    let (name, removed) = names.get(&r.user_id).map(|(n, r)| (Some(n.clone()), *r)).unwrap_or((None, false));
    json!({"target_kind": r.target_kind, "target_ref": r.target_ref, "user": name, "user_removed": removed, "mine": r.user_id == viewer.id, "at": r.reviewed_at})
}

/// How a review names one plan document version.
pub fn plan_ref(v: &repo::PlanVersion) -> String {
    format!("{}@{}", v.name, v.sha256)
}

/// The latest kept plan document of a conversation with its "Reviewed" mark; null when none.
pub fn plan_json(board: &Board, conn: &Connection, conversation_id: &str, names: &Names) -> Result<Value> {
    let Some(c) = repo::get_conversation(conn, conversation_id)? else { return Ok(Value::Null) };
    let Some((v, text)) = deps::plans_latest(conn, &board.locs, conversation_id, history(board, &c.workspace).max_age_days) else { return Ok(Value::Null) };
    let mark = repo::reviews(conn, conversation_id)?.into_iter().find(|r| r.target_kind == "plan_file" && r.target_ref == plan_ref(&v));
    let reviewed = mark.map(|m| json!({"user": names.get(&m.user_id).map(|n| n.0.clone()), "at": m.reviewed_at}));
    Ok(json!({
        "name": v.name, "sha256": v.sha256, "ref": plan_ref(&v), "created_at": v.captured_at,
        "text": text, "truncated": v.truncated, "size": v.size, "reviewed": reviewed,
    }))
}

/// Capture what the conversation's running session last wrote, on a blocking thread with its
/// own connection.
pub async fn refresh_plan(board: &Board, conversation_id: &str) {
    let c = logged("conversation", repo::get_conversation(&board.db(), conversation_id));
    let Some(c) = c.filter(|c| c.member.is_none()) else { return };
    let age = history(board, &c.workspace).max_age_days;
    let (locs, cid) = (board.locs.clone(), conversation_id.to_string());
    let _ = tokio::task::spawn_blocking(move || {
        if let Ok(conn) = rubban_core::store::db::connect(&locs.database()) {
            deps::plans_capture_open(&conn, &locs, &cid, age);
        }
    })
    .await;
}

/// The text of the most recently reviewed plan still kept.
pub fn reviewed_plan_text(board: &Board, conn: &Connection, conversation_id: &str) -> Result<Option<String>> {
    let kept: HashMap<String, repo::PlanVersion> = repo::plan_versions(conn, conversation_id)?.into_iter().map(|v| (plan_ref(&v), v)).collect();
    for r in repo::reviews(conn, conversation_id)? {
        let text = if r.target_kind == "plan_file" && kept.contains_key(&r.target_ref) {
            deps::plans_read_text(&board.locs, &kept[&r.target_ref])
        } else if r.target_kind == "reply" {
            repo::conversation_message(conn, conversation_id, &r.target_ref)?.map(|m| m.text)
        } else {
            None
        };
        if let Some(t) = text.filter(|t| !t.is_empty()) {
            return Ok(Some(t));
        }
    }
    Ok(None)
}

/// The conversation a member's (or the lead's) live thread shows.
pub fn thread_conversation(conn: &Connection, workspace: &str, thread: &str) -> Result<Option<String>> {
    let member = if thread == repo::ROOM { None } else { Some(thread) };
    let kind = if member.is_none() { "lead_session" } else { "member_session" };
    if let Some(launch) = repo::find_session_launch(conn, workspace, member, kind)?
        && let Some((cid, _)) = repo::current_session(conn, &launch.id)?
    {
        return Ok(Some(cid));
    }
    repo::latest_conversation(conn, workspace, member)
}

/// `chosen`: `cid` is the thread's conversation (the ticket's), even when None.
pub fn thread_meta(conn: &Connection, workspace: &str, thread: &str, cid: Option<&str>, chosen: bool) -> Result<Value> {
    let cid = if chosen { cid.map(str::to_string) } else { thread_conversation(conn, workspace, thread)? };
    let c = match &cid {
        Some(c) => repo::get_conversation(conn, c)?,
        None => None,
    };
    Ok(json!({
        "conversation": cid,
        "pruned": c.as_ref().is_some_and(|c| c.pruned_at.is_some()),
        "started_at": c.map(|c| c.created_at),
    }))
}

/// A thread as `viewer` sees it.
pub async fn room_json(board: &Board, workspace: &str, viewer: &User, thread: &str, cid: Option<&str>, chosen: bool) -> Vec<Value> {
    let lim = history(board, workspace);
    let prepared = {
        let conn = board.db();
        (|| -> Result<Option<(String, String, Names, Vec<repo::RoomMessage>, Option<PathBuf>)>> {
            let cid = if chosen { cid.map(str::to_string) } else { thread_conversation(&conn, workspace, thread)? };
            let Some(cid) = cid else { return Ok(None) };
            let names = auth::display_names(&conn).map_err(rubban_core::store::db::StoreError::from)?;
            let version = repo::conversation_version(&conn, &cid)?;
            let page = repo::conversation_messages(&conn, &cid, None, 200, lim.max_age_days, lim.max_messages)?;
            let root = deps::conversation_root(repo::get_conversation(&conn, &cid)?.as_ref());
            Ok(Some((cid, version, names, page.messages, root)))
        })()
    };
    let Some((cid, version, names, messages, root)) = logged("room", prepared) else { return vec![] };
    // Files the replies name are looked up once per version of the record, whoever views it:
    // every viewer and every broadcast used to walk the folder for all 200 replies again.
    let cache = board.ext::<FoundCache>();
    let hit = cache.0.lock().unwrap_or_else(|p| p.into_inner()).get(&cid).filter(|(v, _)| *v == version).map(|(_, f)| f.clone());
    let found = match hit {
        Some(found) => found,
        None => {
            let found = found_files(&messages, root).await;
            deps::record_found(&board.db(), &cid, &found);
            let mut map = cache.0.lock().unwrap_or_else(|p| p.into_inner());
            if map.len() >= FOUND_CACHE_MAX {
                map.clear();
            }
            map.insert(cid.clone(), (version, found.clone()));
            found
        }
    };
    let conn = board.db();
    logged("room messages", messages_json(&conn, &messages, viewer, &names, &found))
}

/// Conversation id -> (record version, files its replies name), shared by every viewer.
#[derive(Default)]
struct FoundCache(Mutex<HashMap<String, (String, HashMap<String, Vec<deps::FileRef>>)>>);
const FOUND_CACHE_MAX: usize = 64;

/// A hash of a JSON value with every `age_seconds` left out: what changes only because time
/// passed is not a change (the board adds the time since it received the frame).
fn timeless_hash(v: &Value) -> u64 {
    use std::hash::{Hash, Hasher};
    fn walk(v: &Value, h: &mut std::collections::hash_map::DefaultHasher) {
        match v {
            Value::Object(m) => {
                for (k, x) in m {
                    if k != "age_seconds" {
                        k.hash(h);
                        walk(x, h);
                    }
                }
            }
            Value::Array(a) => {
                a.len().hash(h);
                a.iter().for_each(|x| walk(x, h));
            }
            other => other.to_string().hash(h),
        }
    }
    let mut h = std::collections::hash_map::DefaultHasher::new();
    walk(v, &mut h);
    h.finish()
}

fn message_hash(v: &Value) -> u64 {
    use std::hash::{Hash, Hasher};
    let mut h = std::collections::hash_map::DefaultHasher::new();
    v.to_string().hash(&mut h);
    h.finish()
}

/// How a viewer that holds `held` gets to `now`: `Some((from, append))` when it can keep its own
/// messages from `from` on (older ones fall out of the window) and add `append`; None when the
/// whole thread must be sent. `Some((_, []))` with the same first id means nothing changed.
fn thread_delta<'a>(held: &[(String, u64)], now: &'a [(String, u64)]) -> Option<(usize, &'a [(String, u64)])> {
    let first = now.first()?;
    let k = held.iter().position(|(id, _)| *id == first.0)?;
    let kept = &held[k..];
    if kept.len() > now.len() || kept != &now[..kept.len()] {
        return None;
    }
    Some((k, &now[kept.len()..]))
}

/// Each roster agent's thread in the ticket (`room` for the lead), its newest one.
pub fn ticket_threads(conn: &Connection, t: &repo::Ticket) -> Result<BTreeMap<String, Option<String>>> {
    let mut out = BTreeMap::new();
    for e in repo::roster(conn, &t.id, false)? {
        let latest = repo::latest_thread(conn, &t.id, &e.agent)?;
        out.insert(if e.agent.is_empty() { repo::ROOM.to_string() } else { e.agent.clone() }, latest.map(|l| l.id));
    }
    Ok(out)
}

/// One roster agent's state in a ticket, from what Rubban observed.
pub fn agent_state(conn: &Connection, t: &repo::Ticket, agent: &str, latest: Option<&repo::Conversation>) -> Result<&'static str> {
    if let Some(l) = latest {
        if repo::is_live(conn, &l.id)? {
            return Ok(if observed_alive(conn, &l.id)? { "running" } else { "starting" });
        }
        return Ok("stopped");
    }
    let running = if agent.is_empty() { vec![] } else { repo::running_threads(conn, &t.workspace, Some(agent))? };
    let elsewhere = running.iter().any(|c| c.ticket_id.as_deref() != Some(t.id.as_str()) && c.worktree.is_none());
    Ok(if elsewhere { "busy_elsewhere" } else { "not_started" })
}

/// A conversation's thread id (`RB-1083-backend`), null before tickets.
pub fn conversation_ref(conn: &Connection, c: &repo::Conversation, ws: Option<&Workspace>) -> Result<Option<String>> {
    let (Some(tid), Some(ws)) = (c.ticket_id.as_deref(), ws) else { return Ok(None) };
    Ok(repo::get_ticket(conn, tid)?.map(|t| tickets::thread_id(&ws.ticket_prefix(), t.number, &c.thread_ref)))
}

/// The conversations a member runs in outside this ticket.
pub fn busy_in(conn: &Connection, t: &repo::Ticket, agent: &str, ws: &Workspace) -> Result<Vec<Value>> {
    let mut out = vec![];
    if agent.is_empty() {
        return Ok(out);
    }
    for c in repo::running_threads(conn, &t.workspace, Some(agent))? {
        if c.ticket_id.as_deref() != Some(t.id.as_str()) && c.worktree.is_none() {
            out.push(json!({"conversation": c.id, "ref": conversation_ref(conn, &c, Some(ws))?, "title": c.title}));
        }
    }
    Ok(out)
}

/// Whether a running thread may change files in its folder, and since when.
pub fn write_state(conn: &Connection, conversation_id: &str, now: DateTime<FixedOffset>) -> Result<(&'static str, Option<String>)> {
    let launch = live_launch(conn, conversation_id)?;
    let c = repo::get_conversation(conn, conversation_id)?;
    let (Some(launch), Some(c)) = (launch, c) else { return Ok(("unknown", None)) };
    if launch.permission_mode.as_deref() == Some("plan") || (launch.permission_mode.is_none() && c.start_mode == "plan") {
        return Ok(("read_only", launch.permission_mode_at.clone()));
    }
    let obs = repo::observations(conn, &launch.id)?;
    let card = derive(&obs, launch.started_at, launch.ended_at, None, now);
    let turn = progress(&card, &obs, now);
    if let Some(tool) = turn.get("tool").and_then(Value::as_str)
        && WRITE_TOOLS.contains(&tool)
    {
        return Ok(("changing_now", turn["since"].as_str().map(str::to_string)));
    }
    if matches!(card.lane, Lane::Unknown | Lane::Offline) {
        return Ok(("unknown", None));
    }
    Ok(("may_change", None))
}

fn unused_bootstrap_thread(conn: &Connection, conversation_id: &str) -> Result<bool> {
    match repo::get_conversation(conn, conversation_id)?.and_then(|c| c.ticket_id) {
        Some(t) => repo::unused_bootstrap(conn, &t),
        None => Ok(false),
    }
}

/// The other running threads in this thread's folder; `caution` when two or more may write.
pub fn shared_folder(board: &Board, conn: &Connection, conversation_id: &str, ws: &Workspace) -> Result<Value> {
    let folder: Option<String> = conn.query_row("SELECT folder FROM folder_claim WHERE conversation_id = ?", [conversation_id], |r| r.get(0)).optional()?;
    let Some(folder) = folder else { return Ok(Value::Null) };
    if folder == repo::canonical_folder(&board.locs.lead_dir(&ws.name).to_string_lossy()) {
        return Ok(Value::Null);
    }
    let mut holders = vec![];
    for cid in repo::folder_holders(conn, &folder)? {
        if cid == conversation_id || !unused_bootstrap_thread(conn, &cid)? {
            holders.push(cid);
        }
    }
    if holders.len() < 2 {
        return Ok(Value::Null);
    }
    let now = Utc::now().fixed_offset();
    let mut states = HashMap::new();
    for cid in &holders {
        states.insert(cid.clone(), write_state(conn, cid, now)?);
    }
    let mut others = vec![];
    for cid in &holders {
        if cid == conversation_id {
            continue;
        }
        let c = repo::get_conversation(conn, cid)?;
        let t = match c.as_ref().and_then(|c| c.ticket_id.clone()) {
            Some(t) => repo::get_ticket(conn, &t)?,
            None => None,
        };
        let (w, since) = &states[cid];
        others.push(json!({
            "conversation": cid,
            "agent": c.as_ref().map(|c| c.member.clone().unwrap_or_default()),
            "ref": match (&c, &t) { (Some(c), Some(t)) => Some(tickets::thread_id(&ws.ticket_prefix(), t.number, &c.thread_ref)), _ => None },
            "title": c.as_ref().map(|c| c.title.clone()),
            "write_state": w, "since": since,
        }));
    }
    let writers = states.values().filter(|(w, _)| *w != "read_only").count();
    Ok(json!({"level": if writers >= 2 { "caution" } else { "info" }, "others": others}))
}

/// Where a roster agent's state comes from, and when.
pub fn state_origin(conn: &Connection, e: &repo::RosterEntry, latest: Option<&repo::Conversation>) -> Result<(Value, Value)> {
    if let Some(r) = &e.removed_at {
        return Ok((json!("roster"), json!(r)));
    }
    if let Some(l) = latest
        && let Some((s, a)) = repo::last_lifecycle(conn, &l.id)?
    {
        return Ok((json!(s), json!(a)));
    }
    Ok((json!("roster"), json!(e.added_at)))
}

fn ticket_json_in(board: &Board, conn: &Connection, t: &repo::Ticket, ws: &Workspace, detail: bool) -> Result<Value> {
    let prefix = ws.ticket_prefix();
    let members: HashSet<&str> = ws.members.iter().map(|m| m.name.as_str()).collect();
    let archived: HashSet<&str> = ws.members.iter().filter(|m| m.archived_at.is_some()).map(|m| m.name.as_str()).collect();
    let mut roster = vec![];
    for e in repo::roster(conn, &t.id, detail)? {
        let latest = repo::latest_thread(conn, &t.id, &e.agent)?;
        let launch = match &latest {
            Some(l) => live_launch(conn, &l.id)?,
            None => None,
        };
        let first = e.agent == t.started_agent;
        let address = match launch.as_ref().and_then(|l| l.session_name.clone()).filter(|n| !n.is_empty()) {
            Some(n) => n,
            None => tickets::address(&prefix, t.number, &e.agent, first, None),
        };
        let (state_source, state_at) = state_origin(conn, &e, latest.as_ref())?;
        roster.push(json!({
            "agent": e.agent, "former_member": !e.agent.is_empty() && !members.contains(e.agent.as_str()),
            "archived": archived.contains(e.agent.as_str()),
            "address": address,
            "thread_ref": latest.as_ref().map(|l| &l.thread_ref),
            "thread_id": latest.as_ref().map(|l| tickets::thread_id(&prefix, t.number, &l.thread_ref)),
            "conversation": latest.as_ref().map(|l| &l.id),
            "card": launch.as_ref().map(|l| &l.id),
            "state": if e.removed_at.is_some() { "removed" } else { agent_state(conn, t, &e.agent, latest.as_ref())? },
            "added_by": e.added_by, "added_how": e.added_how, "added_at": e.added_at,
            "removed_at": e.removed_at,
            "shared_folder": match (&latest, &launch) { (Some(l), Some(_)) => shared_folder(board, conn, &l.id, ws)?, _ => Value::Null },
            "busy_in": if launch.is_none() { busy_in(conn, t, &e.agent, ws)? } else { vec![] },
            "state_source": state_source, "state_at": state_at,
        }));
    }
    let mut out = json!({
        "id": t.id, "project": t.workspace, "number": t.number,
        "ref": tickets::format_ref(&prefix, t.number), "title": t.title,
        "title_source": t.title_source, "title_settled": t.title_settled, "state": t.state,
        "started_agent": t.started_agent, "roster": roster,
        "created_at": t.created_at, "last_activity_at": t.last_activity_at,
    });
    let outcome = rubban_launch::conversation::outcome_view(conn, t, &prefix).map_err(|e| rubban_core::store::db::StoreError::Value(e.to_string()))?;
    if let (Some(m), Value::Object(o)) = (out.as_object_mut(), outcome) {
        m.extend(o);
    }
    if detail {
        let server = board.service().tickets.lead_may_add_agents;
        let (effective, source) = cfg::lead_may_add(server, ws.tickets.lead_may_add_agents, t.lead_may_add);
        let threads: Vec<Value> = repo::ticket_conversations(conn, &t.id)?
            .iter()
            .map(|c| json!({
                "conversation": c.id, "agent": c.member.clone().unwrap_or_default(), "thread_ref": c.thread_ref,
                "thread_id": tickets::thread_id(&prefix, t.number, &c.thread_ref), "state": c.state, "created_at": c.created_at,
            }))
            .collect();
        out["lead_may_add"] = json!(t.lead_may_add);
        out["lead_may_add_effective"] = json!(effective);
        out["lead_may_add_source"] = json!(source);
        out["threads"] = json!(threads);
    }
    Ok(out)
}

/// One ticket (`TicketItem`; `detail` adds `TicketDetail`).
pub fn ticket_json(board: &Board, t: &repo::Ticket, ws: &Workspace, detail: bool) -> Value {
    let conn = board.db();
    logged("ticket", ticket_json_in(board, &conn, t, ws, detail))
}

/// The lead's room first, then one thread per member in workspace order.
pub fn thread_names(ws: &Workspace) -> Vec<String> {
    std::iter::once(repo::ROOM.to_string()).chain(ws.members.iter().map(|m| m.name.clone())).collect()
}

/// While a reset runs `{phase}`; after a start that found one cut short, its note; else null.
pub fn reset_json(board: &Board) -> Value {
    if let Some(found) = reset::status(&board.locs) {
        return json!({"phase": found.get("phase")});
    }
    board.reset_note.lock().unwrap_or_else(|p| p.into_inner()).as_ref().map(|n| json!({"phase": n})).unwrap_or(Value::Null)
}

/// The live `summary`: every project as this viewer sees it.
pub fn summary_message(board: &Board, user: &User) -> Value {
    json!({
        "type": "summary",
        "projects": project_summaries(board, user, None, false),
        "spaces_revision": spaces::revision(&board.locs),
        "setup": {"owner_exists": crate::setup::owner_exists(&board.db()).unwrap_or(false)},
        "reset": reset_json(board),
    })
}

/// The spaces, or none when `spaces.toml` cannot be used.
pub fn board_spaces(board: &Board) -> Vec<spaces::Space> {
    spaces::load(&board.locs).unwrap_or_else(|_| {
        tracing::warn!("spaces.toml cannot be used; projects are shown without spaces");
        vec![]
    })
}

/// One project on Home, as this viewer sees it, with the space it is in.
pub fn project_summary(board: &Board, user: &User, name: &str, space_list: Option<&[spaces::Space]>) -> Value {
    let owned;
    let found = match space_list {
        Some(s) => s,
        None => {
            owned = board_spaces(board);
            &owned
        }
    };
    let ws = board.workspace(Some(name));
    let control = |l: &repo::Launch, c: &Card| session_control(board, l, c);
    let enabled = board.service().composer.enabled;
    let conn = board.db();
    logged(
        "project summary",
        summary::project_summary(&conn, name, ws.as_ref(), Some(&user.id), spaces::space_of(found, name).as_deref(), Some(&control), enabled),
    )
}

/// Every project grouped by space order, unassigned last; only `space`'s when given.
pub fn project_summaries(board: &Board, user: &User, space: Option<&str>, archived: bool) -> Vec<Value> {
    let found = board_spaces(board);
    let names = spaces::ordered(&found, &board.active_projects(archived));
    names
        .iter()
        .map(|n| project_summary(board, user, n, Some(&found)))
        .filter(|r| space.is_none_or(|s| r["space"].as_str() == Some(s)))
        .collect()
}

/// Launch id -> (count, newest rowid, observations in (received_at, id) order) as last read.
#[derive(Default)]
struct ObsCache(Mutex<HashMap<String, ObsEntry>>);
type ObsEntry = (i64, i64, Vec<((String, String), Obs)>);
const OBS_CACHE_MAX: usize = 128;

/// A launch's observations, the same as `repo::observations`, reading only rows added since the
/// last call: a long session has thousands, and every card on every broadcast parsed them all.
fn cached_observations(board: &Board, conn: &Connection, launch_id: &str) -> Result<Vec<Obs>> {
    let (count, max) = repo::observation_mark(conn, launch_id)?;
    let cache = board.ext::<ObsCache>();
    let mut map = cache.0.lock().unwrap_or_else(|p| p.into_inner());
    let held = map.remove(launch_id).filter(|(_, m, _)| *m <= max);
    let (mut rows, after) = match held {
        Some((_, m, rows)) => (rows, m),
        None => (vec![], 0),
    };
    if after < max {
        let new = repo::observations_after(conn, launch_id, after)?;
        let sorted = rows.last().is_none_or(|last| new.iter().all(|(k, _)| *k >= last.0));
        rows.extend(new);
        if !sorted {
            rows.sort_by(|a, b| a.0.cmp(&b.0));
        }
    }
    if rows.len() as i64 != count {
        // Rows went or came back some other way (a reset, a rebuilt table): read them all again.
        rows = repo::observations_after(conn, launch_id, 0)?;
        rows.sort_by(|a, b| a.0.cmp(&b.0));
    }
    let out = rows.iter().map(|(_, o)| o.clone()).collect();
    if map.len() >= OBS_CACHE_MAX {
        map.clear();
    }
    map.insert(launch_id.to_string(), (count, max, rows));
    Ok(out)
}

pub fn cards_for(board: &Board, user: &User, ws: Option<&Workspace>) -> Vec<Value> {
    let Some(ws) = ws else { return vec![] };
    let now = Utc::now().fixed_offset();
    let conn = board.db();
    logged("cards", (|| {
        let mut out = vec![];
        for launch in repo::active_launches(&conn, &ws.name)? {
            if launch.side() {
                continue;
            }
            let obs = cached_observations(board, &conn, &launch.id)?;
            let opened = repo::last_opened(&conn, &user.id, &launch.id)?;
            let card = derive(&obs, launch.started_at, launch.ended_at, opened, now);
            out.push(card_json(board, &conn, &launch, &card, &obs, now, Some(ws))?);
        }
        Ok(out)
    })())
}

/// The account's plan windows to this connection when they change.
fn plan_message(board: &Board, seen: &mut HashMap<String, String>) -> Option<Value> {
    let plan = deps::usage_plan_json(&board.db());
    let signature = deps::usage_plan_signature(plan.as_ref());
    let before = seen.insert("_plan".into(), signature.clone());
    if before.as_deref() == Some(signature.as_str()) || (before.is_none() && plan.is_none()) {
        return None;
    }
    Some(json!({"type": "plan_usage", "plan": plan}))
}

/// What a live connection receives on connect and on every broadcast.
/// `idle`: the runner's timer, nothing reported changed; views keep what they loaded.
async fn snapshot(board: &Board, user: &User, view: Option<&str>, ticket_id: Option<&str>, seen: &mut HashMap<String, String>, sent: &mut Sent, idle: bool) -> Vec<Value> {
    let workspace = board.workspace(view);
    let project = workspace.as_ref().map(|w| w.name.clone());
    let mut ws_msg = obj(json!({"type": "workspace", "project": project}));
    ws_msg.extend(obj(workspace_json(board, workspace.as_ref())));
    let ws_msg = Value::Object(ws_msg);
    let summary = summary_message(board, user);
    let cards = json!({"type": "cards", "project": project, "cards": cards_for(board, user, workspace.as_ref())});
    let mut out = vec![];
    // Unchanged frames are not sent again. Summary and cards go together: the board ages both
    // from when the cards arrived, so one is never newer than the other.
    let frames = format!("{:x}{:x}", timeless_hash(&summary), timeless_hash(&cards));
    if seen.insert("_frames".into(), frames.clone()).as_deref() != Some(frames.as_str()) {
        out.push(summary);
    } else {
        // Nothing to draw, but the counts were checked now (Home says how old they are). After a
        // change cards do not show (a ticket renamed), views that load their own data read again.
        out.push(json!({"type": "unchanged", "project": project, "refresh": !idle}));
    }
    let ws_sig = format!("{:x}", message_hash(&ws_msg));
    if seen.insert("_workspace".into(), ws_sig.clone()).as_deref() != Some(ws_sig.as_str()) {
        out.push(ws_msg);
    }
    if out[0]["type"] == "summary" {
        out.push(cards);
    }
    let ticket = match (ticket_id, &workspace) {
        (Some(tid), Some(w)) => logged("ticket", repo::get_ticket(&board.db(), tid)).filter(|t| t.workspace == w.name),
        _ => None,
    };
    if let (Some(t), Some(w)) = (&ticket, &workspace) {
        out.push(json!({"type": "ticket", "project": project, "ticket": ticket_json(board, t, w, true)}));
    }
    if let Some(w) = &workspace {
        let threads: BTreeMap<String, Option<String>> = {
            let conn = board.db();
            match &ticket {
                Some(t) => logged("threads", ticket_threads(&conn, t)),
                None => thread_names(w).into_iter().map(|n| {
                    let cid = logged("thread", thread_conversation(&conn, &w.name, &n));
                    (n, cid)
                }).collect(),
            }
        };
        // keep the order of thread_names for the room-first layout (a map in JSON either way)
        // Retention is applied when a message is added and by the reconciler's 10-minute sweep,
        // not here: this ran four DELETEs per thread for every viewer on every broadcast.
        let mut changed = Map::new();
        let mut append = Map::new();
        let mut meta = Map::new();
        let mut moved: Vec<String> = vec![]; // version changed: its meta goes, even with no message
        for (name, cid) in &threads {
            let version = match cid {
                Some(c) => format!("{c}:{}", logged("version", repo::conversation_version(&board.db(), c))),
                None => String::new(),
            };
            if seen.get(name) == Some(&version) {
                continue;
            }
            seen.insert(name.clone(), version);
            moved.push(name.clone());
            let messages = room_json(board, &w.name, user, name, cid.as_deref(), true).await;
            let now: Vec<(String, u64)> =
                messages.iter().map(|m| (m["id"].as_str().unwrap_or_default().to_string(), message_hash(m))).collect();
            let held = sent.get(name).map(Vec::as_slice).unwrap_or_default();
            match thread_delta(held, &now) {
                // What the viewer holds is still right: only the new messages go.
                Some((k, new)) => {
                    if k > 0 || !new.is_empty() {
                        let tail: Vec<&Value> = messages[messages.len() - new.len()..].iter().collect();
                        append.insert(name.clone(), json!({"from": now.first().map(|m| &m.0), "messages": tail}));
                    }
                }
                None => {
                    changed.insert(name.clone(), json!(messages));
                }
            }
            sent.insert(name.clone(), now);
        }
        if !moved.is_empty() || !seen.contains_key("_sent") {
            seen.insert("_sent".into(), "1".into());
            let conn = board.db();
            for name in &moved {
                meta.insert(name.clone(), logged("meta", thread_meta(&conn, &w.name, name, threads[name].as_deref(), true)));
            }
            let mut m = json!({"type": "threads", "project": project, "threads": changed, "meta": meta});
            if !append.is_empty() {
                m["append"] = Value::Object(append);
            }
            out.push(m);
        }
    }
    if let Some(p) = plan_message(board, seen) {
        out.push(p);
    }
    out
}

/// The snapshot for one registered feed, its thread memory updated.
pub async fn live_snapshot(board: &Board, id: u64, user: &User, idle: bool) -> Vec<Value> {
    let Some((view, ticket, mut seen, mut sent, epoch)) = board.live.state(id) else { return vec![] };
    let out = snapshot(board, user, view.as_deref(), ticket.as_deref(), &mut seen, &mut sent, idle).await;
    board.live.put_seen(id, seen, sent, epoch);
    out
}

/// Run a snapshot with its worker thread handed over to blocking work. Building one takes the
/// database lock and runs many queries synchronously; on a plain worker that held up every
/// other task scheduled there (terminal sockets among them) until it finished.
async fn off_runtime<F: std::future::Future>(f: F) -> F::Output {
    use tokio::runtime::{Handle, RuntimeFlavor};
    match Handle::try_current() {
        Ok(h) if h.runtime_flavor() == RuntimeFlavor::MultiThread => tokio::task::block_in_place(|| h.block_on(f)),
        _ => f.await,
    }
}

/// A feed whose update could not be built is closed, not sent a partial one.
fn close_failed(board: &Board, id: u64, what: &str) {
    tracing::error!("{what} failed; closing the viewer's feed");
    close_socket(board, id, 1011);
}

/// Send a fresh snapshot to one feed (a connect, or a "view").
pub async fn send_snapshot(board: &Board, id: u64, user: &User) {
    let _turn = board.live.turn.lock().await;
    let Some(messages) = checked(off_runtime(live_snapshot(board, id, user, false))).await else { return close_failed(board, id, "live snapshot") };
    for m in messages {
        if !board.live.send(id, Outgoing::Json(m)) {
            break;
        }
    }
}

/// A conversation's list fields changed: every open board gets it as its own viewer sees it.
pub async fn push_conversation(board: &Board, conversation_id: &str) {
    let Some(c) = logged("conversation", repo::get_conversation(&board.db(), conversation_id)) else { return };
    let ws_cfg = project_config(board, &c.workspace);
    for (id, session) in board.live.ids() {
        if !alive(board, &session.id) {
            close_socket(board, id, WS_CLOSE_SIGNED_OUT);
            continue;
        }
        let conn = board.db();
        let item = (|| -> Result<Value> {
            let pins = repo::pinned_conversations(&conn, &session.user.id)?;
            conversation_json(board, &conn, &c, &pins, ws_cfg.as_ref(), None)
        })();
        if let Ok(item) = item {
            board.live.send(id, Outgoing::Json(json!({"type": "conversation", "project": c.workspace, "conversation": item})));
        }
    }
}

/// Spaces changed: every open board gets the project summaries again, with its cards. The board
/// ages both from when the cards arrived, so a summary never goes without them.
pub async fn broadcast_summaries(board: &Board) {
    broadcast(board).await;
}

/// Push fresh cards to every open live connection, each as its own user sees them; feeds of
/// ended sign-ins are closed (4401).
pub async fn broadcast(board: &Board) {
    broadcast_as(board, false).await;
}

/// Whether another connection committed to the database since the last call (SQLite's
/// `data_version`; this connection's own writes do not move it). True on the first call.
pub fn written_elsewhere(conn: &Connection, last: &mut Option<i64>) -> bool {
    let now: Option<i64> = conn.query_row("PRAGMA data_version", [], |r| r.get(0)).ok();
    now.is_none() || std::mem::replace(last, now) != now
}

/// The runner's periodic broadcast when nothing reported a change.
pub async fn broadcast_idle(board: &Board) {
    broadcast_as(board, true).await;
}

async fn broadcast_as(board: &Board, idle: bool) {
    let _turn = board.live.turn.lock().await;
    for (id, session) in board.live.ids() {
        if !alive(board, &session.id) {
            close_socket(board, id, WS_CLOSE_SIGNED_OUT);
            continue;
        }
        let Some(messages) = checked(off_runtime(live_snapshot(board, id, &session.user, idle))).await else {
            close_failed(board, id, "live update");
            continue;
        };
        for m in messages {
            if !board.live.send(id, Outgoing::Json(m)) {
                close_failed(board, id, "live update");
                break;
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use rubban_core::config::models::Service;
    use rubban_core::paths::Locations;
    use rubban_core::store::db;
    use std::sync::Arc;

    /// A project "demo" with one member, its board, and a signed-up viewer.
    fn demo() -> (tempfile::TempDir, Arc<Board>, User) {
        let tmp = tempfile::tempdir().unwrap();
        let base = tmp.path().canonicalize().unwrap();
        let locs = Locations { config: base.join("config"), state: base.join("state"), runtime: base.join("run") };
        let member = base.join("code").join("api");
        std::fs::create_dir_all(&member).unwrap();
        let data = json!({"name": "demo", "root": base.join("code"), "members": [{"name": "api", "path": member}]});
        crate::manage::create_project(&locs, data.as_object().unwrap(), "cli", None, false, &[]).unwrap();
        let conn = db::connect(&locs.database()).unwrap();
        let user = auth::create_user(&conn, "owner", "a long enough password", None).unwrap();
        (tmp, Board::new(conn, locs, Service::default()), user)
    }

    fn lead_conversation(board: &Board) -> String {
        let c = repo::CreateConversation { workspace: "demo", origin: "new", title: "t", title_source: "user", state: "stopped", ..Default::default() };
        repo::create_conversation(&board.db(), &c).unwrap()
    }

    fn say(board: &Board, cid: &str, text: &str, at: Option<&str>) {
        let m = repo::NewMessage {
            conversation_id: cid, author: "lead", text, max_age_days: None, max_messages: None, launch_id: None, user_id: None,
            mentions: &[], truncated: false, missed: false, origin: None, created_at: at, kind: None,
        };
        repo::add_conversation_message(&board.db(), &m).unwrap();
    }

    fn of_type<'a>(out: &'a [Value], kind: &str) -> Option<&'a Value> {
        out.iter().find(|m| m["type"] == kind)
    }

    #[tokio::test]
    async fn a_viewer_is_sent_the_thread_once_then_only_what_is_new() {
        let (_tmp, board, user) = demo();
        let cid = lead_conversation(&board);
        say(&board, &cid, "first", None);
        let (mut seen, mut sent) = (HashMap::new(), Sent::new());

        let out = snapshot(&board, &user, Some("demo"), None, &mut seen, &mut sent, false).await;
        let room = &of_type(&out, "threads").unwrap()["threads"][repo::ROOM];
        assert_eq!(room.as_array().unwrap().len(), 1, "the whole thread on the first snapshot");
        assert!(of_type(&out, "summary").is_some() && of_type(&out, "cards").is_some() && of_type(&out, "workspace").is_some());

        // Nothing changed: no frames to draw, only the note that the counts are current. On the
        // idle timer it asks for no reload; after a reported change (a rename cards do not show) it does.
        let out = snapshot(&board, &user, Some("demo"), None, &mut seen, &mut sent, true).await;
        let kinds: Vec<&str> = out.iter().filter_map(|m| m["type"].as_str()).collect();
        assert_eq!((kinds, &out[0]["refresh"]), (vec!["unchanged"], &json!(false)));
        let out = snapshot(&board, &user, Some("demo"), None, &mut seen, &mut sent, false).await;
        assert_eq!(out[0]["refresh"], json!(true));

        // A new reply: only it goes, as an append onto what the viewer holds.
        say(&board, &cid, "second", None);
        let out = snapshot(&board, &user, Some("demo"), None, &mut seen, &mut sent, false).await;
        let threads = of_type(&out, "threads").unwrap();
        assert!(threads["threads"].as_object().unwrap().is_empty());
        let add = &threads["append"][repo::ROOM];
        assert_eq!(add["messages"].as_array().unwrap().iter().map(|m| m["text"].as_str().unwrap()).collect::<Vec<_>>(), ["second"]);
        assert!(add["from"].is_string() && threads["meta"][repo::ROOM].is_object());

        // The record cleared: what the viewer holds is wrong, so the whole (empty) thread goes.
        repo::clear_conversation(&board.db(), &cid).unwrap();
        let out = snapshot(&board, &user, Some("demo"), None, &mut seen, &mut sent, false).await;
        assert_eq!(of_type(&out, "threads").unwrap()["threads"][repo::ROOM], json!([]));
    }

    #[tokio::test]
    async fn a_thread_whose_record_moved_out_of_view_still_gets_its_meta() {
        let (_tmp, board, user) = demo();
        let cid = lead_conversation(&board);
        for i in 0..201 {
            say(&board, &cid, &format!("m{i}"), Some(&format!("2026-11-15T10:{:02}:{:02}.000+00:00", i / 60, i % 60)));
        }
        let (mut seen, mut sent) = (HashMap::new(), Sent::new());
        snapshot(&board, &user, Some("demo"), None, &mut seen, &mut sent, false).await;
        // The oldest row, outside the 200 shown, goes: the record's version moves, no shown message does.
        board.db().execute("DELETE FROM room_message WHERE text = 'm0'", []).unwrap();
        let out = snapshot(&board, &user, Some("demo"), None, &mut seen, &mut sent, false).await;
        let threads = of_type(&out, "threads").unwrap();
        assert!(threads["threads"].as_object().unwrap().is_empty() && threads.get("append").is_none());
        assert!(threads["meta"][repo::ROOM].is_object());
    }

    #[test]
    fn a_write_by_another_connection_counts_as_a_change() {
        let (_tmp, board, _user) = demo();
        let mut last = None;
        assert!(written_elsewhere(&board.db(), &mut last));
        lead_conversation(&board); // the service's own write: signalled by its route, not here
        assert!(!written_elsewhere(&board.db(), &mut last));
        let cli = db::connect(&board.locs.database()).unwrap(); // e.g. `rub ticket rename`
        cli.execute("UPDATE conversation SET title = 'renamed'", []).unwrap();
        assert!(written_elsewhere(&board.db(), &mut last));
        assert!(!written_elsewhere(&board.db(), &mut last));
    }

    #[test]
    fn cached_observations_read_the_same_as_a_full_read() {
        let (_tmp, board, _user) = demo();
        let argv: Vec<String> = vec![];
        let launch = repo::record_launch(&board.db(), &repo::NewLaunch {
            workspace: "demo", member: None, kind: "lead_session", tmux_session: "s", tmux_window: "w", argv: &argv,
            settings_path: None, cwd: None, hook_token_hash: None, launch_mode: None, brief_revision: None,
            board_origin: false, session_name: None, roster_hash: None,
        }).unwrap();
        let observe = |kind: &str, at: &str| {
            let o = repo::NewObservation { launch_id: Some(&launch), source: "hook", kind, received_at: Some(at), ..Default::default() };
            repo::add_observation(&board.db(), &o).unwrap();
        };
        let same = || {
            let conn = board.db();
            assert_eq!(cached_observations(&board, &conn, &launch).unwrap(), repo::observations(&conn, &launch).unwrap());
        };
        observe("session_started", "2026-11-15T10:00:00.000+00:00");
        observe("prompt_submitted", "2026-11-15T10:00:01.000+00:00");
        same();
        observe("tool_started", "2026-11-15T10:00:02.000+00:00");
        same(); // only the new row read, appended
        observe("tool_completed", "2026-11-15T10:00:00.500+00:00");
        same(); // a row that sorts earlier than what is held
    }

    fn ids(v: &[(&str, u64)]) -> Vec<(String, u64)> {
        v.iter().map(|(i, h)| (i.to_string(), *h)).collect()
    }

    #[test]
    fn a_viewer_gets_only_new_messages_unless_what_it_holds_changed() {
        let held = ids(&[("a", 1), ("b", 2), ("c", 3)]);
        // a new reply, the oldest falling out of the window
        let now = ids(&[("b", 2), ("c", 3), ("d", 4)]);
        assert_eq!(thread_delta(&held, &now), Some((1, &now[2..])));
        // a held message changed (files found, a clear): the whole thread goes
        assert_eq!(thread_delta(&held, &ids(&[("a", 1), ("b", 9), ("c", 3), ("d", 4)])), None);
        assert_eq!(thread_delta(&held, &ids(&[("x", 1)])), None);
    }
}
