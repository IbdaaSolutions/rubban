//! owner: service-core agent
//!
//! Hook envelopes -> observations (contracts/hook-ingest.md). Listens on the owner-only Unix
//! socket (one JSON envelope per line, at most `MAX_LINE` bytes). Envelopes are validated,
//! mapped to an observation kind and bound to the launch Rubban started; on start, spooled
//! envelopes are replayed with their original receive time. Reply text is never taken from the
//! spool, nor a pending command or Remote Control id.
//!
//! `Ingest::handle` runs synchronously on a borrowed connection and returns the side work
//! (`Effect`s) for the caller to run off the lock: board refreshes, plan captures and the file
//! versions a reply names.

use std::collections::{HashMap, HashSet};
use std::path::{Path, PathBuf};
use std::sync::{Arc, LazyLock, Mutex};
use std::time::{Duration, Instant};

use chrono::{DateTime, FixedOffset, TimeDelta, Utc};
use regex::Regex;
use rubban_core::config::models::{self as cfg, History};
use rubban_core::launch::tmux;
use rubban_core::paths::{self, Locations};
use rubban_core::store::db::{self, Result, py};
use rubban_core::store::{repo, tickets};
use rusqlite::{Connection, OptionalExtension};
use serde_json::{Map, Value, json};
use sha2::{Digest, Sha256};

use crate::app::{Board, deps};
use crate::remote::RemoteControl;

pub const MAX_LINE: usize = 64 * 1024;
/// The wait after a failed `accept`.
const ACCEPT_PAUSE: std::time::Duration = std::time::Duration::from_millis(100);

/// The next line of a connection, read with the cap in force: never more than `MAX_LINE` bytes
/// (and the newline) are buffered. None at the end, on an error, and for a line over the cap,
/// which drops the connection as Python's `StreamReader(limit=MAX_LINE)` does.
async fn read_line<R: tokio::io::AsyncBufRead + Unpin>(reader: &mut R) -> Option<Vec<u8>> {
    use tokio::io::{AsyncBufReadExt, AsyncReadExt};
    let mut buf = Vec::new();
    match reader.take(MAX_LINE as u64 + 1).read_until(b'\n', &mut buf).await {
        Ok(0) | Err(_) => None,
        Ok(_) if buf.last() != Some(&b'\n') && buf.len() > MAX_LINE => {
            tracing::warn!("ingest: a line over {MAX_LINE} bytes; connection dropped");
            None
        }
        Ok(_) => Some(buf),
    }
}
/// hookfwd.COMMAND_MAX: a longer command is not offered for answering from the board.
pub const COMMAND_MAX: usize = 4_000;
/// hookfwd.REPLY_MAX: characters of a reply.
pub const REPLY_MAX: usize = 16_000;
pub const LEAD: &str = "lead";
/// statusfwd.KIND
pub const STATUSLINE_KIND: &str = "statusline";
pub const PID_RETRY: Duration = Duration::from_secs(5);
pub const USAGE_EVERY: Duration = Duration::from_secs(5);
pub const BOARD_PROMPT_WINDOW: TimeDelta = TimeDelta::seconds(120);
pub const BOARD_PROMPT_SLACK: TimeDelta = TimeDelta::seconds(10);

static SOCKET_PID: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^uds:\S*/(\d{1,10})\.sock$").unwrap());

pub fn observation_kind(env: &Map<String, Value>) -> String {
    let event = env.get("event").and_then(Value::as_str).unwrap_or("");
    if event == "Notification" {
        return match env.get("notification_type").and_then(Value::as_str) {
            Some(t) if !t.is_empty() => format!("notified:{t}"),
            _ => "notified:unknown".into(),
        };
    }
    match event {
        "SessionStart" => "session_started",
        "UserPromptSubmit" => "prompt_submitted",
        "PermissionRequest" => "permission_requested",
        "Stop" => "turn_ended",
        "StopFailure" => "turn_failed",
        "PreToolUse" => "tool_started",
        "PostToolUse" => "tool_completed",
        "PermissionDenied" => "permission_denied",
        "SubagentStart" => "subagent_started",
        "SubagentStop" => "subagent_stopped",
        "SessionEnd" => "session_ended",
        _ => "other",
    }
    .into()
}

fn version_of(env: &Map<String, Value>) -> Option<i64> {
    match env.get("v")? {
        Value::Number(n) => n.as_i64().or_else(|| n.as_f64().filter(|f| f.fract() == 0.0).map(|f| f as i64)),
        Value::Bool(true) => Some(1),
        _ => None,
    }
}

fn valid(raw: Option<Map<String, Value>>) -> Option<Map<String, Value>> {
    let env = raw?;
    let v = version_of(&env).filter(|v| *v == 1 || *v == 2)?;
    let mut keys = vec!["ws", "member", "event"];
    if v == 2 {
        keys.push("launch");
    }
    for k in keys {
        if !matches!(env.get(k), Some(Value::String(s)) if !s.is_empty()) {
            return None;
        }
    }
    Some(env)
}

fn s<'a>(env: &'a Map<String, Value>, key: &str) -> Option<&'a str> {
    env.get(key).and_then(Value::as_str)
}

/// ISO with milliseconds, the offset kept (Python `isoformat(timespec="milliseconds")`).
pub fn iso_ms(at: &DateTime<FixedOffset>) -> String {
    at.format("%Y-%m-%dT%H:%M:%S%.3f%:z").to_string()
}

/// The envelope's own receive time, only when it names an instant (with a zone).
fn received_at(env: &Map<String, Value>) -> Option<String> {
    let raw = s(env, "received_at")?;
    let has_zone = raw.ends_with('Z') || raw.rfind(['+', '-']).is_some_and(|i| i > 10);
    if !has_zone {
        return None;
    }
    py::fromisoformat(raw).map(|at| iso_ms(&at))
}

fn at(value: Option<&str>) -> Option<DateTime<FixedOffset>> {
    value.and_then(py::fromisoformat)
}

/// `settings.token_hash`.
fn token_hash(token: &str) -> String {
    hex::encode(Sha256::digest(token.as_bytes()))
}

fn same(a: &str, b: &str) -> bool {
    a.len() == b.len() && a.bytes().zip(b.bytes()).fold(0u8, |acc, (x, y)| acc | (x ^ y)) == 0
}

fn token_ok(env: &Map<String, Value>, hash: &str) -> bool {
    matches!(s(env, "token"), Some(t) if same(&token_hash(t), hash))
}

/// The reporting session's folder (when the hook says) is the conversation's own.
fn works_in(env: &Map<String, Value>, c: &repo::Conversation) -> bool {
    let (Some(cwd), Some(folder)) = (s(env, "cwd"), c.folder.as_deref().filter(|f| !f.is_empty())) else { return true };
    let where_ = deps::conversation_root(Some(c)).unwrap_or_else(|| PathBuf::from(folder));
    repo::canonical_folder(cwd) == repo::canonical_folder(&where_.to_string_lossy())
}

/// Whether the prompt received at `asked` is one a board message produced (akhiq review E2).
pub fn from_board(conn: &Connection, launch_id: &str, asked: DateTime<FixedOffset>) -> Result<bool> {
    let when = iso_ms(&asked);
    let prev: Option<String> = conn.query_row(
        "SELECT MAX(received_at) AS at FROM observation WHERE launch_id = ? AND kind = 'prompt_submitted' AND received_at < ?",
        [launch_id, &when],
        |r| r.get(0),
    )?;
    let end: Option<String> = conn.query_row(
        "SELECT MAX(received_at) AS at FROM observation WHERE launch_id = ? \
         AND kind IN ('turn_ended', 'turn_failed', 'turn_interrupted_by_board') AND received_at < ?",
        [launch_id, &when],
        |r| r.get(0),
    )?;
    let mut since = asked - BOARD_PROMPT_WINDOW;
    let (prev_at, end_at) = (at(prev.as_deref()), at(end.as_deref()));
    if let Some(e) = end_at
        && prev_at.is_none_or(|p| e > p)
    {
        since = since.max(e);
    } else if let Some(p) = prev_at {
        since = since.max(p + BOARD_PROMPT_SLACK);
    }
    let row: Option<String> = conn
        .query_row(
            "SELECT sent_at FROM composer_entry WHERE launch_id = ? AND outcome = 'delivered' AND sent_at > ? AND sent_at <= ? LIMIT 1",
            [launch_id, &iso_ms(&since), &iso_ms(&(asked + BOARD_PROMPT_SLACK))],
            |r| r.get(0),
        )
        .optional()?;
    Ok(row.is_some())
}

/// statusfwd.session_id: a UUID.
fn statusline_session(v: Option<&Value>) -> Option<String> {
    static UUID: LazyLock<Regex> =
        LazyLock::new(|| Regex::new(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$").unwrap());
    v.and_then(Value::as_str).filter(|s| UUID.is_match(s)).map(str::to_string)
}

/// statusfwd.clean: the allow-listed usage fields, each passing its own rule (U3).
pub fn clean_usage(usage: Option<&Value>, now: f64) -> Map<String, Value> {
    static MODEL: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^[A-Za-z0-9][A-Za-z0-9._:\[\]-]{0,79}$").unwrap());
    static VERSION: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^\d+\.\d+\.\d+$").unwrap());
    const INT_LIMIT: f64 = 1e15;
    const RESETS_WINDOW: f64 = 40.0 * 86_400.0;
    let mut out = Map::new();
    let Some(raw) = usage.and_then(Value::as_object) else { return out };
    let int = |v: &Value| v.as_i64().or_else(|| v.as_u64().and_then(|u| i64::try_from(u).ok()));
    let number = |v: &Value| -> Option<f64> {
        match v {
            Value::Number(n) if n.is_i64() || n.is_u64() => n.as_f64().filter(|f| f.abs() < INT_LIMIT),
            Value::Number(n) => n.as_f64().filter(|f| f.is_finite()),
            _ => None,
        }
    };
    let below = |limit: i64| move |v: &Value| int(v).filter(|i| (0..limit).contains(i)).map(Value::from);
    for (key, v) in raw {
        let value: Option<Value> = match key.as_str() {
            "model" => v.as_str().filter(|s| MODEL.is_match(s)).map(Value::from),
            "effort" => v.as_str().filter(|s| ["low", "medium", "high", "xhigh", "max"].contains(s)).map(Value::from),
            "version" => v.as_str().filter(|s| s.len() <= 40 && VERSION.is_match(s)).map(Value::from),
            "cost" => number(v).filter(|x| (0.0..1e6).contains(x)).map(Value::from),
            "lines_added" | "lines_removed" | "duration_ms" => below(1_000_000_000_000)(v),
            "context_size" | "context_tokens" | "cur_input" | "cur_output" | "cur_cache_write" | "cur_cache_read" => below(1_000_000_000)(v),
            "context_pct" => number(v).filter(|x| (0.0..=100.0).contains(x)).map(|x| Value::from(x.round_ties_even() as i64)),
            "five_pct" | "week_pct" => number(v).filter(|x| *x >= 0.0).map(|x| Value::from((x.round_ties_even() as i64).min(100))),
            "five_resets_at" | "week_resets_at" => match v {
                Value::Number(n) if n.is_i64() || n.is_u64() => int(v).filter(|i| (*i as f64).abs() < INT_LIMIT && ((*i as f64) - now).abs() <= RESETS_WINDOW).map(Value::from),
                _ => None,
            },
            _ => None,
        };
        if let Some(value) = value {
            out.insert(key.clone(), value);
        }
    }
    out
}

/// Work `handle` leaves to its caller, to run without the connection's lock.
#[derive(Debug, Clone, PartialEq)]
pub enum Effect {
    /// A launch's state changed: refresh the board.
    Changed(String),
    /// A verified Stop of a lead: capture the plan this turn wrote (own connection).
    CapturePlan { launch_id: String, conversation_id: String, max_age_days: Option<i64> },
    /// The versions of the files a recorded reply names.
    FileVersions { conversation_id: String, message_id: String, text: String, root: PathBuf },
}

#[derive(Default)]
struct Mem {
    pids: HashMap<String, i64>,
    pid_misses: HashMap<String, Instant>,
    usage_told: HashMap<String, Instant>,
    usage_held: HashSet<String>,
}

/// The ingest's in-memory state (pane ids, usage intervals); the connection is passed in.
pub struct Ingest {
    mem: Mutex<Mem>,
    pub locs: Option<Locations>,
    /// Each project's retention; None (unreadable) means nothing is pruned.
    pub history: Box<dyn Fn(&str) -> Option<History> + Send + Sync>,
    pub pane_pid: Box<dyn Fn(&repo::Launch) -> Option<i64> + Send + Sync>,
}

fn default_pane_pid(launch: &repo::Launch) -> Option<i64> {
    tmux::windows(&launch.tmux_session).ok()?.into_iter().find(|w| w.name == launch.tmux_window).and_then(|w| w.pane_pid)
}

/// Each project's retention from its file; None when it cannot be read.
pub fn project_history(locs: &Locations, name: &str) -> Option<History> {
    cfg::load_workspace(&locs.workspaces().join(format!("{name}.toml")), Some(locs)).ok().map(|w| w.history)
}

type Out = Vec<Effect>;

impl Ingest {
    pub fn new(locs: Option<Locations>) -> Self {
        let history: Box<dyn Fn(&str) -> Option<History> + Send + Sync> = match locs.clone() {
            Some(l) => Box::new(move |name| project_history(&l, name)),
            None => Box::new(|_| Some(History::default())),
        };
        Ingest { mem: Mutex::default(), locs, history, pane_pid: Box::new(default_pane_pid) }
    }

    fn senders(&self, conn: &Connection, workspace: &str, exclude: Option<&str>) -> Result<Vec<repo::Launch>> {
        Ok(repo::active_launches(conn, workspace)?
            .into_iter()
            .filter(|o| Some(o.id.as_str()) != exclude && (o.kind == "lead_session" || o.kind == "member_session"))
            .collect())
    }

    /// `message:<name>` when the sender's socket pid is a pane Rubban runs in the project.
    fn sender(&self, conn: &Connection, launch_id: Option<&str>, origin: &str) -> Result<String> {
        let socket = SOCKET_PID.captures(origin.strip_prefix("message:").unwrap_or(origin));
        let launch = match launch_id {
            Some(l) => repo::get_launch(conn, l)?,
            None => None,
        };
        let (Some(launch), Some(socket)) = (launch, socket) else { return Ok("message:".into()) };
        let pid: i64 = socket[1].parse().unwrap_or(-1);
        let mem = self.mem.lock().unwrap_or_else(|p| p.into_inner());
        for other in self.senders(conn, &launch.workspace, Some(&launch.id))? {
            if mem.pids.get(&other.id) == Some(&pid) {
                return Ok(format!("message:{}", other.member.as_deref().unwrap_or(LEAD)));
            }
        }
        Ok("message:".into())
    }

    fn receiver(&self, conn: &Connection, env: &Map<String, Value>) -> Result<Option<String>> {
        if version_of(env) == Some(2) {
            return Ok(s(env, "launch").map(str::to_string));
        }
        let lead = s(env, "member") == Some(LEAD);
        let member = if lead { None } else { s(env, "member") };
        Ok(repo::find_session_launch(conn, s(env, "ws").unwrap_or(""), member, if lead { "lead_session" } else { "member_session" })?.map(|l| l.id))
    }

    /// The launches whose pane ids a cross-session message's sender may have, not known yet.
    pub fn prefetch_wanted(&self, conn: &Connection, line: &[u8]) -> Vec<repo::Launch> {
        if !line.windows(13).any(|w| w == b"\"message:uds:") {
            return vec![];
        }
        let Some(env) = valid(serde_json::from_slice::<Value>(line).ok().and_then(|v| v.as_object().cloned())) else { return vec![] };
        let exclude = self.receiver(conn, &env).ok().flatten();
        let Ok(all) = self.senders(conn, s(&env, "ws").unwrap_or(""), exclude.as_deref()) else { return vec![] };
        let mem = self.mem.lock().unwrap_or_else(|p| p.into_inner());
        all.into_iter()
            .filter(|o| !mem.pids.contains_key(&o.id) && mem.pid_misses.get(&o.id).is_none_or(|t| t.elapsed() >= PID_RETRY))
            .collect()
    }

    /// Ask tmux for those pane ids (blocking: call off the async runtime).
    pub fn prefetch_resolve(&self, missing: &[repo::Launch]) {
        let found: Vec<(String, Option<i64>)> = missing.iter().map(|o| (o.id.clone(), (self.pane_pid)(o))).collect();
        let mut mem = self.mem.lock().unwrap_or_else(|p| p.into_inner());
        for (k, v) in found {
            match v {
                None => {
                    mem.pid_misses.insert(k, Instant::now());
                }
                Some(pid) => {
                    mem.pids.insert(k.clone(), pid);
                    mem.pid_misses.remove(&k);
                }
            }
        }
    }

    /// A v2 envelope -> (launch id, conversation id, refusal reason).
    fn route(&self, conn: &Connection, env: &Map<String, Value>) -> Result<(Option<String>, Option<String>, Option<&'static str>)> {
        let launch = repo::get_launch(conn, s(env, "launch").unwrap_or(""))?;
        let ok = launch.as_ref().is_some_and(|l| {
            l.hook_token_hash.as_deref().is_some_and(|h| token_ok(env, h))
                && Some(l.workspace.as_str()) == s(env, "ws")
                && Some(l.name()) == s(env, "member")
        });
        let (true, Some(launch)) = (ok, launch) else { return Ok((None, None, Some("launch_mismatch"))) };
        let (conversation, refusal) = self.route_session(conn, &launch, env)?;
        Ok((conversation.as_ref().map(|_| launch.id.clone()), conversation, refusal))
    }

    fn route_session(&self, conn: &Connection, launch: &repo::Launch, env: &Map<String, Value>) -> Result<(Option<String>, Option<&'static str>)> {
        let Some(session_id) = s(env, "session_id").filter(|v| !v.is_empty()) else { return Ok((None, Some("session_mismatch"))) };
        let known = repo::session_conversation(conn, &launch.id, session_id)?;
        let current = repo::current_session(conn, &launch.id)?;
        if let Some(known) = known {
            if s(env, "event") == Some("SessionStart")
                && s(env, "source") == Some("resume")
                && let Some((cur, _)) = &current
                && *cur != known
                && self.newer_than_current(conn, &launch.id, env)?
            {
                self.switch(conn, launch, cur, &known, session_id, env, true)?;
            }
            return Ok((Some(known), None));
        }
        if s(env, "event") != Some("SessionStart") {
            return Ok((None, Some("session_mismatch")));
        }
        let received = received_at(env);
        if let Some(placeholder) = repo::bind_launch_session(conn, &launch.id, session_id, None)? {
            repo::bind_conversation(conn, &placeholder, session_id, "hook", None)?;
            repo::bind_claude_session(conn, &launch.id, session_id, received.as_deref())?;
            return Ok((Some(placeholder), None));
        }
        let Some((cur, _)) = current else { return Ok((None, Some("session_mismatch"))) };
        let Some(old) = repo::get_conversation(conn, &cur)? else { return Ok((None, Some("session_mismatch"))) };
        let owner = repo::conversation_by_session(conn, session_id)?;
        if let Some(o) = &owner
            && (repo::is_live(conn, &o.id)?
                || (&o.workspace, &o.member, &o.folder, &o.worktree) != (&old.workspace, &old.member, &old.folder, &old.worktree)
                || !works_in(env, o))
        {
            return Ok((None, Some("session_mismatch")));
        }
        if !self.newer_than_current(conn, &launch.id, env)?
            && let Some(received) = &received
        {
            let target = repo::transaction(conn, || {
                let (ticket, rf) = self.next_thread(conn, &old)?;
                let target = match &owner {
                    Some(o) => o.id.clone(),
                    None => repo::create_conversation(
                        conn,
                        &repo::CreateConversation {
                            workspace: &launch.workspace,
                            member: launch.member.as_deref(),
                            folder: old.folder.as_deref(),
                            origin: "related",
                            origin_id: Some(&old.id),
                            start_mode: &old.start_mode,
                            worktree: old.worktree.as_deref(),
                            state: "stopped",
                            claude_session_id: Some(session_id),
                            bound_source: Some("hook"),
                            ticket_id: ticket.as_deref(),
                            thread_ref: &rf,
                            ..Default::default()
                        },
                    )?,
                };
                repo::add_past_launch_session(conn, &launch.id, &target, session_id, received)?;
                Ok(target)
            })?;
            return Ok((Some(target), None));
        }
        if let Some(o) = owner {
            self.switch(conn, launch, &old.id, &o.id, session_id, env, false)?;
            repo::bind_claude_session(conn, &launch.id, session_id, received.as_deref())?;
            return Ok((Some(o.id), None));
        }
        let new = repo::transaction(conn, || {
            let (ticket, rf) = self.next_thread(conn, &old)?;
            let origin = if s(env, "source") == Some("clear") { "after_clear" } else { "related" };
            let new = repo::create_conversation(
                conn,
                &repo::CreateConversation {
                    workspace: &launch.workspace,
                    member: launch.member.as_deref(),
                    folder: old.folder.as_deref(),
                    origin,
                    origin_id: Some(&old.id),
                    start_mode: &old.start_mode,
                    worktree: old.worktree.as_deref(),
                    claude_session_id: Some(session_id),
                    bound_source: Some("hook"),
                    ticket_id: ticket.as_deref(),
                    thread_ref: &rf,
                    ..Default::default()
                },
            )?;
            repo::open_launch_session(conn, &launch.id, &new, session_id, received.as_deref())?;
            repo::move_claim(conn, &launch.id, &new)?;
            repo::mark_stopped(conn, &old.id)?;
            repo::add_lifecycle_event(conn, &old.id, "ended", "hook:SessionStart", None, None, None)?;
            repo::add_lifecycle_event(conn, &new, "started", "hook:SessionStart", None, None, None)?;
            Ok(new)
        })?;
        repo::bind_claude_session(conn, &launch.id, session_id, received.as_deref())?;
        Ok((Some(new), None))
    }

    fn next_thread(&self, conn: &Connection, old: &repo::Conversation) -> Result<(Option<String>, String)> {
        let t = match old.ticket_id.as_deref() {
            Some(tid) => repo::get_ticket(conn, tid)?,
            None => None,
        };
        let Some(t) = t else { return Ok((None, String::new())) };
        let agent = old.member.as_deref().unwrap_or(tickets::LEAD_AGENT);
        let refs = repo::thread_refs(conn, &t.id)?;
        Ok((Some(t.id.clone()), tickets::next_thread_ref(&refs, agent, &t.started_agent)))
    }

    fn newer_than_current(&self, conn: &Connection, launch_id: &str, env: &Map<String, Value>) -> Result<bool> {
        let since = repo::current_session_since(conn, launch_id)?;
        let received = received_at(env);
        Ok(match since {
            None => true,
            Some(since) => match (at(received.as_deref()), at(Some(&since))) {
                (Some(r), Some(s)) => r >= s,
                (Some(_), None) => received.as_deref() >= Some(since.as_str()),
                _ => false,
            },
        })
    }

    #[allow(clippy::too_many_arguments)]
    fn switch(&self, conn: &Connection, launch: &repo::Launch, old: &str, new: &str, session_id: &str, env: &Map<String, Value>, reopen: bool) -> Result<()> {
        let at = received_at(env);
        repo::transaction(conn, || {
            if reopen {
                repo::reopen_launch_session(conn, &launch.id, session_id, at.as_deref())?;
            } else {
                repo::open_launch_session(conn, &launch.id, new, session_id, at.as_deref())?;
            }
            if let Some(c) = repo::get_conversation(conn, new)?
                && c.state == "archived"
            {
                repo::unarchive_conversation(conn, new)?;
                repo::add_lifecycle_event(conn, new, "unarchived", "hook:SessionStart", None, None, None)?;
            }
            repo::mark_running(conn, new)?;
            repo::move_claim(conn, &launch.id, new)?;
            repo::mark_stopped(conn, old)?;
            repo::add_lifecycle_event(conn, old, "ended", "hook:SessionStart", None, None, None)?;
            repo::add_lifecycle_event(conn, new, "resumed", "hook:SessionStart", None, None, None)?;
            self.note_cross_ticket(conn, old, new)
        })
    }

    /// A session resumed, in its own terminal, a conversation of another ticket: recorded on both.
    fn note_cross_ticket(&self, conn: &Connection, old_id: &str, new_id: &str) -> Result<()> {
        let (Some(old), Some(new)) = (repo::get_conversation(conn, old_id)?, repo::get_conversation(conn, new_id)?) else { return Ok(()) };
        if old.ticket_id == new.ticket_id {
            return Ok(());
        }
        for (c, other) in [(&old, &new), (&new, &old)] {
            if let Some(tid) = c.ticket_id.as_deref() {
                let detail = json!({"conversation": other.id, "from_ticket": other.ticket_id});
                repo::add_ticket_event(conn, tid, "resumed_in", "hook:SessionStart", Some(c.member.as_deref().unwrap_or(tickets::LEAD_AGENT)), None, Some(&detail), None)?;
            }
        }
        Ok(())
    }

    fn v1_conversation(&self, conn: &Connection, launch_id: Option<&str>, env: &Map<String, Value>) -> Result<Option<String>> {
        let Some(lid) = launch_id else { return Ok(None) };
        let Some(launch) = repo::get_launch(conn, lid)? else { return Ok(None) };
        if repo::current_session(conn, &launch.id)?.is_none() {
            return Ok(None);
        }
        Ok(self.route_session(conn, &launch, env)?.0)
    }

    fn bind(&self, conn: &Connection, env: &Map<String, Value>) -> Result<Option<String>> {
        let ws = s(env, "ws").unwrap_or("");
        let member = s(env, "member").unwrap_or("");
        let is_lead = member == "lead";
        let Some(launch) = repo::find_session_launch(conn, ws, if is_lead { None } else { Some(member) }, if is_lead { "lead_session" } else { "member_session" })? else {
            return Ok(None);
        };
        if let Some(h) = &launch.hook_token_hash
            && !token_ok(env, h)
        {
            return Ok(None);
        }
        let Some(session_id) = s(env, "session_id") else { return Ok(None) };
        if launch.claude_session_id.as_deref() == Some(session_id) {
            return Ok(Some(launch.id));
        }
        if launch.hook_token_hash.is_some() && repo::session_conversation(conn, &launch.id, session_id)?.is_some() {
            return Ok(Some(launch.id));
        }
        if launch.hook_token_hash.is_none() && launch.claude_session_id.is_some() {
            return Ok(None);
        }
        let received = received_at(env);
        let mut newest = launch.started_at;
        if let Some(b) = launch.bound_at.as_deref().and_then(py::fromisoformat) {
            newest = newest.max(b);
        }
        let fresh = at(received.as_deref()).is_some_and(|r| r >= newest);
        let announces = matches!(s(env, "event"), Some("SessionStart" | "UserPromptSubmit")) && s(env, "session_title") == Some(launch.name());
        let same_folder = match &launch.cwd {
            None => true,
            Some(lc) => s(env, "cwd").is_some_and(|c| paths::resolve_path(Path::new(c)) == paths::resolve_path(Path::new(lc))),
        };
        if fresh && announces && same_folder {
            repo::bind_claude_session(conn, &launch.id, session_id, received.as_deref())?;
            return Ok(Some(launch.id));
        }
        Ok(None)
    }

    fn reply_text(env: &Map<String, Value>) -> Option<(String, bool, bool)> {
        let missed = env.get("reply_missed") == Some(&Value::Bool(true));
        match s(env, "reply") {
            Some(r) if !r.trim().is_empty() => {
                let n = r.chars().count();
                Some((r.chars().take(REPLY_MAX).collect(), n > REPLY_MAX, missed))
            }
            _ if missed => Some((String::new(), false, missed)),
            _ => None,
        }
    }

    /// The final reply goes to the conversation of the Claude session that produced it.
    fn record_reply(&self, conn: &Connection, env: &Map<String, Value>, launch_id: &str, conversation_id: &str) -> Result<Option<(String, String)>> {
        let Some(launch) = repo::get_launch(conn, launch_id)? else { return Ok(None) };
        if launch.kind != "lead_session" && launch.kind != "member_session" {
            return Ok(None);
        }
        let Some((text, truncated, missed)) = Self::reply_text(env) else { return Ok(None) };
        let limits = (self.history)(&launch.workspace);
        let origin = self.turn_origin(conn, launch_id, env)?;
        let received = received_at(env);
        let mid = repo::add_conversation_message(
            conn,
            &repo::NewMessage {
                conversation_id,
                launch_id: Some(launch_id),
                author: if launch.kind == "lead_session" { "lead" } else { "agent" },
                text: &text,
                truncated: truncated || env.get("reply_truncated") == Some(&Value::Bool(true)),
                missed: missed && text.is_empty(),
                origin: origin.as_deref(),
                created_at: received.as_deref(),
                max_age_days: limits.as_ref().map(|l| l.max_age_days),
                max_messages: limits.as_ref().map(|l| l.max_messages),
                ..Default::default()
            },
        )?;
        if !text.is_empty() {
            if let Some(c) = repo::get_conversation(conn, conversation_id)?
                && let Some(tid) = c.ticket_id.as_deref()
                && c.thread_ref.is_empty()
            {
                repo::record_title_reply(conn, tid, tickets::title_marker(&text).as_deref())?;
            }
            return Ok(Some((mid, text)));
        }
        Ok(None)
    }

    fn room_reply(&self, conn: &Connection, env: &Map<String, Value>, launch_id: &str) -> Result<()> {
        let Some(launch) = repo::get_launch(conn, launch_id)? else { return Ok(()) };
        if launch.hook_token_hash.is_none() {
            return Ok(());
        }
        let (thread, author) = match (launch.kind.as_str(), launch.member.as_deref()) {
            ("lead_session", _) => (repo::ROOM.to_string(), "lead"),
            ("member_session", Some(m)) => (m.to_string(), "agent"),
            _ => return Ok(()),
        };
        let Some((text, truncated, missed)) = Self::reply_text(env) else { return Ok(()) };
        let limits = (self.history)(&launch.workspace);
        let origin = self.turn_origin(conn, launch_id, env)?;
        let received = received_at(env);
        repo::add_room_message(
            conn,
            &repo::NewRoomMessage {
                workspace: &launch.workspace,
                launch_id: Some(launch_id),
                author,
                text: &text,
                thread: Some(&thread),
                truncated: truncated || env.get("reply_truncated") == Some(&Value::Bool(true)),
                missed: missed && text.is_empty(),
                origin: origin.as_deref(),
                created_at: received.as_deref(),
                max_age_days: limits.as_ref().map(|l| l.max_age_days),
                max_messages: limits.as_ref().map(|l| l.max_messages),
                ..Default::default()
            },
        )?;
        Ok(())
    }

    fn turn_origin(&self, conn: &Connection, launch_id: &str, env: &Map<String, Value>) -> Result<Option<String>> {
        let Some(prompt_id) = s(env, "prompt_id") else { return Ok(None) };
        Ok(conn
            .query_row(
                "SELECT origin FROM observation WHERE launch_id = ? AND prompt_id = ? AND kind = 'prompt_submitted' ORDER BY received_at DESC LIMIT 1",
                [launch_id, prompt_id],
                |r| r.get::<_, Option<String>>(0),
            )
            .optional()?
            .flatten())
    }

    /// A status-line reading: proven like a v2 hook, recorded against its Claude session; never
    /// an observation and never taken from the spool.
    fn statusline(&self, conn: &Connection, env: &Map<String, Value>, spooled: bool, out: &mut Out) -> Result<bool> {
        if spooled {
            tracing::warn!("ingest: dropped a spooled status-line reading");
            return Ok(false);
        }
        let launch = match s(env, "launch") {
            Some(l) => repo::get_launch(conn, l)?,
            None => None,
        };
        let proven = version_of(env) == Some(2)
            && launch.as_ref().is_some_and(|l| {
                (l.kind == "lead_session" || l.kind == "member_session") && l.hook_token_hash.as_deref().is_some_and(|h| token_ok(env, h))
            });
        let (true, Some(launch)) = (proven, launch) else {
            tracing::warn!("ingest: dropped an unproven status-line reading");
            return Ok(false);
        };
        let Some(session_id) = statusline_session(env.get("session_id")) else {
            tracing::warn!("ingest: dropped a status-line reading without a session id");
            return Ok(false);
        };
        let at = match received_at(env).and_then(|r| py::fromisoformat(&r)) {
            Some(r) => iso_ms(&r.with_timezone(&Utc).fixed_offset()),
            None => db::now(),
        };
        let now = Utc::now().timestamp_millis() as f64 / 1000.0;
        let usage = clean_usage(env.get("usage"), now);
        let first = self.branch_session(conn, &launch, &session_id)?;
        repo::record_usage(conn, &launch.id, &session_id, &usage, &at, first, None)?;
        self.usage_changed(&launch.id, out);
        Ok(true)
    }

    fn branch_session(&self, conn: &Connection, launch: &repo::Launch, session_id: &str) -> Result<bool> {
        if launch.launch_mode.as_deref() == Some("branch") {
            return Ok(match repo::first_launch_session(conn, &launch.id)? {
                Some((_, Some(first))) => first == session_id,
                _ => launch.claude_session_id.as_deref().is_none_or(|c| c == session_id),
            });
        }
        let Some(cid) = repo::session_conversation(conn, &launch.id, session_id)? else { return Ok(false) };
        Ok(repo::get_conversation(conn, &cid)?.is_some_and(|c| c.origin == "branch" && c.claude_session_id.as_deref() == Some(session_id)))
    }

    /// Forget the in-memory state of every launch not in `live`.
    pub fn keep_only_usage(&self, live: &HashSet<String>) {
        let mut m = self.mem.lock().unwrap_or_else(|p| p.into_inner());
        m.usage_told.retain(|k, _| live.contains(k));
        m.usage_held.retain(|k| live.contains(k));
        m.pids.retain(|k, _| live.contains(k));
        m.pid_misses.retain(|k, _| live.contains(k));
    }

    /// Tell the board of a launch's new reading at most once per USAGE_EVERY; a reading in
    /// between is held and told by `flush_usage` once the interval has passed.
    fn usage_changed(&self, launch_id: &str, out: &mut Out) {
        let mut m = self.mem.lock().unwrap_or_else(|p| p.into_inner());
        let told = m.usage_told.get(launch_id).copied();
        if told.is_none_or(|t| t.elapsed() >= USAGE_EVERY) {
            m.usage_held.remove(launch_id);
            m.usage_told.insert(launch_id.to_string(), Instant::now());
            out.push(Effect::Changed(launch_id.to_string()));
            return;
        }
        m.usage_held.insert(launch_id.to_string());
    }

    /// Every held usage change whose interval has passed (call at least once a second or two).
    pub fn flush_usage(&self) -> Vec<Effect> {
        let mut m = self.mem.lock().unwrap_or_else(|p| p.into_inner());
        let mut held: Vec<String> = m.usage_held.iter().cloned().collect();
        held.sort();
        let mut out = vec![];
        for lid in held {
            if m.usage_told.get(&lid).is_none_or(|t| t.elapsed() >= USAGE_EVERY) {
                m.usage_held.remove(&lid);
                m.usage_told.insert(lid.clone(), Instant::now());
                out.push(Effect::Changed(lid));
            }
        }
        out
    }

    /// One line from the socket or the spool. Returns (counted, side work).
    pub fn handle(&self, conn: &Connection, remote: &RemoteControl, raw: &[u8], spooled: bool) -> Result<(bool, Vec<Effect>)> {
        let mut out = vec![];
        let obj = serde_json::from_slice::<Value>(raw).ok().and_then(|v| v.as_object().cloned());
        if let Some(o) = &obj
            && s(o, "kind") == Some(STATUSLINE_KIND)
        {
            let ok = self.statusline(conn, o, spooled, &mut out)?;
            return Ok((ok, out));
        }
        let Some(mut env) = valid(obj) else {
            tracing::warn!("ingest: dropped invalid envelope");
            return Ok((false, out));
        };
        if spooled {
            env.remove("pending_command");
            env.remove("rc_session");
            if env.contains_key("reply") {
                env.remove("reply");
                env.remove("reply_truncated");
                env.insert("reply_missed".into(), Value::Bool(true));
            }
        }
        let (launch_id, conversation_id, refusal) = if version_of(&env) == Some(2) {
            self.route(conn, &env)?
        } else {
            let lid = self.bind(conn, &env)?;
            let cid = self.v1_conversation(conn, lid.as_deref(), &env)?;
            (lid, cid, None)
        };
        let mut detail = Map::new();
        for k in ["notification_type", "tool_name", "reason", "error", "source"] {
            if let Some(v) = env.get(k).filter(|v| !v.is_null()) {
                detail.insert(k.into(), v.clone());
            }
        }
        if let Some(r) = refusal {
            detail.insert("refused".into(), Value::from(r));
        }
        let event = s(&env, "event").unwrap_or("").to_string();
        let received = received_at(&env);
        let mut origin = s(&env, "prompt_origin").map(str::to_string);
        if let Some(o) = origin.clone()
            && o.starts_with("message:")
        {
            let asked = at(received.as_deref()).unwrap_or_else(|| Utc::now().fixed_offset());
            let board = match &launch_id {
                Some(l) => from_board(conn, l, asked)?,
                None => false,
            };
            origin = Some(if board { "user".into() } else { self.sender(conn, launch_id.as_deref(), &o)? });
        }
        let kind = observation_kind(&env);
        let session_id = s(&env, "session_id");
        let recorded = repo::add_observation(
            conn,
            &repo::NewObservation {
                launch_id: launch_id.as_deref(),
                source: &format!("hook:{event}"),
                kind: &kind,
                received_at: received.as_deref(),
                prompt_id: s(&env, "prompt_id"),
                origin: if event == "UserPromptSubmit" { origin.as_deref() } else { None },
                detail: Some(&detail),
                event_id: s(&env, "eid").filter(|e| !e.is_empty()),
                claude_session_id: if launch_id.is_some() { session_id } else { None },
            },
        )?;
        let Some(recorded) = recorded else { return Ok((true, out)) }; // a replay already counted
        let Some(lid) = launch_id else { return Ok((true, out)) };
        if let Some(command) = s(&env, "pending_command")
            && kind == "permission_requested"
            && let Some(launch) = repo::get_launch(conn, &lid)?
            && launch.hook_token_hash.is_some()
            && command.chars().count() < COMMAND_MAX
        {
            repo::remember_command(conn, &lid, &recorded, command)?;
        }
        if let Some(mode) = s(&env, "permission_mode").filter(|m| !m.is_empty()) {
            repo::set_permission_mode(conn, &lid, Some(mode), received.as_deref(), Some(event.as_str()).filter(|e| !e.is_empty()))?;
        }
        if !spooled {
            self.remote_control(conn, remote, &env, &lid)?;
        }
        if origin.as_deref() == Some("user") && event == "UserPromptSubmit" {
            self.user_wrote(conn, &lid, conversation_id.as_deref(), received.as_deref())?;
        }
        if event == "Stop" {
            if let Some(cid) = &conversation_id {
                if let Some((mid, text)) = self.record_reply(conn, &env, &lid, cid)?
                    && let Some(root) = deps::conversation_root(repo::get_conversation(conn, cid)?.as_ref())
                {
                    out.push(Effect::FileVersions { conversation_id: cid.clone(), message_id: mid, text, root });
                }
                if self.locs.is_some()
                    && let Some(launch) = repo::get_launch(conn, &lid)?
                    && launch.kind == "lead_session"
                {
                    let age = (self.history)(&launch.workspace).map(|h| h.max_age_days);
                    out.push(Effect::CapturePlan { launch_id: lid.clone(), conversation_id: cid.clone(), max_age_days: age });
                }
            } else {
                self.room_reply(conn, &env, &lid)?;
            }
        }
        out.push(Effect::Changed(lid));
        Ok((true, out))
    }

    /// The user writing to a conversation again ends a close suggestion made before it.
    fn user_wrote(&self, conn: &Connection, launch_id: &str, conversation_id: Option<&str>, at_: Option<&str>) -> Result<()> {
        let cid = match conversation_id {
            Some(c) => Some(c.to_string()),
            None => repo::launch_conversation_of(conn, launch_id)?,
        };
        let Some(c) = (match cid {
            Some(c) => repo::get_conversation(conn, &c)?,
            None => None,
        }) else {
            return Ok(());
        };
        let Some(t) = (match c.ticket_id.as_deref() {
            Some(t) => repo::get_ticket(conn, t)?,
            None => None,
        }) else {
            return Ok(());
        };
        let Some(suggested) = t.suggested_at.as_deref() else { return Ok(()) };
        if let (Some(a), Some(sg)) = (at(at_), at(Some(suggested)))
            && a <= sg
        {
            return Ok(());
        }
        repo::dismiss_suggestion(conn, &t.id, "user_wrote", "hook:UserPromptSubmit", None)?;
        Ok(())
    }

    /// What a live, proven hook says about the launch's Remote Control connection.
    fn remote_control(&self, conn: &Connection, remote: &RemoteControl, env: &Map<String, Value>, launch_id: &str) -> Result<()> {
        let Some(launch) = repo::get_launch(conn, launch_id)? else { return Ok(()) };
        let Some(received) = received_at(env).and_then(|r| py::fromisoformat(&r)) else { return Ok(()) };
        if launch.hook_token_hash.is_none() || env.get("rc_unknown") == Some(&Value::Bool(true)) {
            return Ok(());
        }
        let rc = match env.get("rc_session") {
            None | Some(Value::Null) => None,
            Some(Value::String(v)) => Some(v.clone()),
            Some(_) => Some(String::new()), // not the documented form: says nothing
        };
        remote.observe(&launch, s(env, "event").unwrap_or(""), rc.as_deref(), received);
        Ok(())
    }

    /// Process spooled envelopes (moved aside first, so new hooks keep writing).
    pub fn replay_spool(&self, conn: &Connection, remote: &RemoteControl, spool_dir: &Path) -> (usize, Vec<Effect>) {
        let mut count = 0;
        let mut effects = vec![];
        if !spool_dir.is_dir() {
            return (0, effects);
        }
        let list = |ext: &str| -> Vec<PathBuf> {
            let mut v: Vec<PathBuf> = std::fs::read_dir(spool_dir)
                .map(|rd| rd.flatten().map(|e| e.path()).filter(|p| p.extension().is_some_and(|x| x == ext)).collect())
                .unwrap_or_default();
            v.sort();
            v
        };
        let mut run = |path: &Path| {
            if let Ok(data) = std::fs::read(path) {
                for line in data.split(|&b| b == b'\n') {
                    let line = line.strip_suffix(b"\r").unwrap_or(line);
                    if line.iter().all(u8::is_ascii_whitespace) {
                        continue;
                    }
                    match self.handle(conn, remote, &line[..line.len().min(MAX_LINE)], true) {
                        Ok((true, e)) => {
                            count += 1;
                            effects.extend(e);
                        }
                        Ok((false, _)) => {}
                        Err(e) => tracing::warn!("ingest: a spooled envelope failed: {e}"),
                    }
                }
            }
            let _ = std::fs::remove_file(path);
        };
        for leftover in list("replaying") {
            run(&leftover);
        }
        for f in list("jsonl") {
            let moving = f.with_extension("replaying");
            if std::fs::rename(&f, &moving).is_err() {
                continue;
            }
            run(&moving);
        }
        (count, effects)
    }
}

// --- in the service --------------------------------------------------------------------------

/// The service's ingest: the socket, the spool, and the side work, with a `changed` signal.
pub struct Service {
    pub ingest: Arc<Ingest>,
    pub board: Arc<Board>,
    pub changed: Arc<tokio::sync::Notify>,
}

impl Service {
    pub fn new(board: Arc<Board>, changed: Arc<tokio::sync::Notify>) -> Self {
        Service { ingest: Arc::new(Ingest::new(Some(board.locs.clone()))), board, changed }
    }

    /// Run side work: refreshes signal `changed`; captures and walks run on blocking threads.
    pub fn run_effects(&self, effects: Vec<Effect>) {
        for e in effects {
            match e {
                Effect::Changed(_) => self.changed.notify_one(),
                Effect::CapturePlan { launch_id, conversation_id, max_age_days } => {
                    let locs = self.board.locs.clone();
                    let changed = self.changed.clone();
                    tokio::task::spawn_blocking(move || {
                        let Ok(conn) = db::connect(&locs.database()) else { return };
                        if deps::plans_capture(&conn, &locs, &launch_id, &conversation_id, max_age_days) {
                            changed.notify_one();
                        }
                    });
                }
                Effect::FileVersions { conversation_id, message_id, text, root } => {
                    let board = self.board.clone();
                    tokio::task::spawn_blocking(move || {
                        let refs = deps::reply_files(&root, &text);
                        if !refs.is_empty() {
                            let found = HashMap::from([(message_id, refs)]);
                            deps::record_found(&board.db(), &conversation_id, &found);
                        }
                    });
                }
            }
        }
    }

    /// One envelope as the socket delivers it: senders' pane ids fetched off the runtime first.
    pub async fn receive(&self, line: Vec<u8>) {
        let wanted = self.ingest.prefetch_wanted(&self.board.db(), &line);
        if !wanted.is_empty() {
            let ingest = self.ingest.clone();
            let _ = tokio::task::spawn_blocking(move || ingest.prefetch_resolve(&wanted)).await;
        }
        let res = self.ingest.handle(&self.board.db(), &self.board.remote, &line, false);
        match res {
            Ok((_, effects)) => self.run_effects(effects),
            Err(e) => tracing::warn!("ingest: an envelope failed: {e}"),
        }
    }

    pub fn replay_spool(&self) -> usize {
        let (n, effects) = self.ingest.replay_spool(&self.board.db(), &self.board.remote, &self.board.locs.spool());
        self.run_effects(effects);
        n
    }

    pub fn flush_usage(&self) {
        let effects = self.ingest.flush_usage();
        self.run_effects(effects);
    }

    /// Listen on the owner-only Unix socket (0600 in a 0700 folder).
    pub async fn serve(self: Arc<Self>, socket_path: &Path) -> std::io::Result<tokio::task::JoinHandle<()>> {
        if let Some(parent) = socket_path.parent() {
            paths::ensure_private_dir(parent).map_err(|e| std::io::Error::other(e.to_string()))?;
        }
        let _ = std::fs::remove_file(socket_path);
        let listener = tokio::net::UnixListener::bind(socket_path)?;
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(socket_path, std::fs::Permissions::from_mode(paths::FILE_MODE))?;
        Ok(tokio::spawn(crate::runner::vital("ingest", async move {
            loop {
                let Ok((stream, _)) = listener.accept().await else {
                    // Out of descriptors, say: wait instead of spinning on the error.
                    tokio::time::sleep(ACCEPT_PAUSE).await;
                    continue;
                };
                let me = self.clone();
                tokio::spawn(async move {
                    let mut reader = tokio::io::BufReader::with_capacity(MAX_LINE, stream);
                    while let Some(line) = read_line(&mut reader).await {
                        me.receive(line).await;
                    }
                });
            }
        })))
    }
}


#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn a_line_over_the_cap_ends_the_connection_without_being_buffered() {
        let mut data = b"{\"a\":1}\n".to_vec();
        data.extend(std::iter::repeat_n(b'x', MAX_LINE * 3));
        data.extend_from_slice(b"\n{\"b\":2}\n");
        let mut reader = tokio::io::BufReader::new(&data[..]);
        assert_eq!(read_line(&mut reader).await.as_deref(), Some(&b"{\"a\":1}\n"[..]));
        assert_eq!(read_line(&mut reader).await, None);
    }

    #[test]
    fn spooled_envelope_drops_reply_command_and_remote_control() {
        let dir = tempfile::tempdir().unwrap();
        let conn = db::connect(&dir.path().join("state").join("db.sqlite")).unwrap();
        let ingest = Ingest::new(None);
        let remote = RemoteControl::default();
        let line = json!({
            "v": 1, "ws": "proj", "member": "lead", "event": "Stop", "session_id": "s1",
            "reply": "secret reply text", "pending_command": "rm -rf /", "rc_session": "session_abcdefgh12",
            "received_at": "2026-11-13T10:00:00.000+00:00",
        })
        .to_string();
        let (counted, _) = ingest.handle(&conn, &remote, line.as_bytes(), true).unwrap();
        assert!(counted);
        let stored: String = conn.query_row("SELECT COALESCE(detail, '') FROM observation", [], |r| r.get(0)).unwrap();
        assert!(!stored.contains("secret reply text") && !stored.contains("rm -rf"));
        let n: i64 = conn.query_row("SELECT COUNT(*) FROM room_message", [], |r| r.get(0)).unwrap();
        assert_eq!(n, 0);
        // An unknown field never reaches the observation's detail.
        let line = json!({"v": 1, "ws": "proj", "member": "lead", "event": "Notification",
                          "notification_type": "idle", "prompt": "do not keep"}).to_string();
        ingest.handle(&conn, &remote, line.as_bytes(), false).unwrap();
        let all: Vec<String> = conn.prepare("SELECT COALESCE(detail, '') FROM observation").unwrap()
            .query_map([], |r| r.get(0)).unwrap().map(|r| r.unwrap()).collect();
        assert!(all.iter().all(|d| !d.contains("do not keep")));
    }
}
