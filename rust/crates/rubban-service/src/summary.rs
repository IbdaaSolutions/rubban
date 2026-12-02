//! owner: service-core agent
//!
//! One project's summary (data-model "Project summary"), shared by the board's Home
//! (`live::project_summary`) and the CLI (`rub status --all`, `rub project list`).

use std::collections::{BTreeMap, HashMap};

use chrono::{DateTime, FixedOffset, Utc};
use rubban_core::config::models::{self as cfg, Workspace};
use rubban_core::state::{Card, Lane, Obs, derive};
use rubban_core::store::db::{Result, py};
use rubban_core::store::{repo, tickets};
use rusqlite::Connection;
use serde_json::{Map, Value, json};

use crate::app::deps;
use crate::auth;
use crate::composer::retry_block;
use crate::ingest::from_board;

pub const NEEDS_YOU: &[&str] = &["waiting_on_me", "ready_to_review"];

pub type Names = HashMap<String, (String, bool)>;

/// A turn's origin as the board sees it: `user`, `message:<name>` for a sender Rubban named,
/// else `message:`. A sender's socket path never leaves.
pub fn public_origin(origin: Option<&str>) -> Option<String> {
    let o = origin?;
    let Some(name) = o.strip_prefix("message:") else { return Some(o.to_string()) };
    Some(if name == "lead" || cfg::slug_re().is_match(name) { o.to_string() } else { "message:".into() })
}

/// Who the turn the session is on answers: board, session, lead, member (named) or other.
/// Null unless the card is Working or Waiting on me.
pub fn turn_from(conn: &Connection, launch: &repo::Launch, card: &Card, obs: &[Obs]) -> Result<Value> {
    if !matches!(card.lane, Lane::Working | Lane::WaitingOnMe) {
        return Ok(Value::Null);
    }
    let Some(origin) = public_origin(card.origin.as_deref()) else { return Ok(Value::Null) };
    let asked = obs.iter().filter(|o| o.kind == "prompt_submitted").map(|o| o.at).max();
    if let Some(asked) = asked
        && from_board(conn, &launch.id, asked)?
    {
        return Ok(json!({"kind": "board", "name": null}));
    }
    if let Some(name) = origin.strip_prefix("message:") {
        if name.is_empty() {
            return Ok(json!({"kind": "other", "name": null}));
        }
        return Ok(if name == "lead" { json!({"kind": "lead", "name": null}) } else { json!({"kind": "member", "name": name}) });
    }
    Ok(if asked.is_none() { Value::Null } else { json!({"kind": "session", "name": null}) })
}

/// The one "needs you" rule, the same as the board header's.
pub fn needs_you(card: &Card) -> bool {
    NEEDS_YOU.contains(&card.lane.as_str()) || card.error || (card.lane == Lane::Unknown && card.reason.as_deref() != Some("starting"))
}

/// The session control a surface offers: the web terminal's state and the Remote Control link.
pub type Control<'a> = &'a dyn Fn(&repo::Launch, &Card) -> (String, Option<String>);

/// Who locked the conversation against typing from the board, and when; null while unlocked.
pub fn lock_json(conn: &Connection, conversation_id: Option<&str>, names: Option<&Names>) -> Result<Value> {
    let Some(cid) = conversation_id else { return Ok(Value::Null) };
    let Some(lock) = repo::open_lock(conn, cid)? else { return Ok(Value::Null) };
    let owned;
    let names = match names {
        Some(n) => n,
        None => {
            owned = auth::display_names(conn)?;
            &owned
        }
    };
    let (name, removed) = names.get(&lock.locked_by).map(|(n, r)| (Some(n.clone()), *r)).unwrap_or((None, false));
    Ok(json!({"by": name, "by_removed": removed, "at": lock.locked_at}))
}

fn when(at: Option<DateTime<FixedOffset>>) -> Value {
    at.map(|a| Value::String(py::isoformat(&a))).unwrap_or(Value::Null)
}

pub fn unknown_mode() -> Value {
    json!({"value": null, "source": null, "at": null, "age_seconds": null})
}

/// A launch's mode as its own hooks last reported it, with when; unknown before one.
pub fn launch_permission_mode(launch: &repo::Launch, now: DateTime<FixedOffset>) -> Value {
    let (Some(mode), Some(at_s)) = (launch.permission_mode.as_deref().filter(|m| !m.is_empty()), launch.permission_mode_at.as_deref().filter(|m| !m.is_empty())) else {
        return unknown_mode();
    };
    let Some(at) = py::fromisoformat(at_s) else { return unknown_mode() };
    let age = (now - at).num_seconds().max(0);
    let source = match launch.permission_mode_event.as_deref() {
        Some(e) if !e.is_empty() => format!("hook:{e}"),
        _ => "hook".into(),
    };
    json!({"value": mode, "source": source, "at": at_s, "age_seconds": age})
}

/// As a card shows it: unknown once the session is not running.
pub fn card_permission_mode(launch: &repo::Launch, card: &Card, now: DateTime<FixedOffset>) -> Value {
    if card.lane == Lane::Offline { unknown_mode() } else { launch_permission_mode(launch, now) }
}

#[allow(clippy::too_many_arguments)]
fn state(conn: &Connection, launch: &repo::Launch, card: &Card, obs: &[Obs], now: DateTime<FixedOffset>, control: Option<Control>, composer_enabled: bool, names: &Names) -> Result<Map<String, Value>> {
    let (terminal, link) = match control {
        Some(c) => {
            let (t, l) = c(launch, card);
            (Value::String(t), l.map(Value::String).unwrap_or(Value::Null))
        }
        None => (Value::Null, Value::Null),
    };
    let request = repo::pending_request(conn, &launch.id)?;
    let pending = if card.lane == Lane::WaitingOnMe { request.clone() } else { None };
    let cid = repo::launch_conversation_of(conn, &launch.id)?;
    let lock = lock_json(conn, cid.as_deref(), Some(names))?;
    let retry = retry_block(composer_enabled, card.lane, !lock.is_null(), request.is_some(), card.error && card.reason.as_deref() == Some("rate_limit"));
    let v = json!({
        "name": launch.name(), "lane": card.lane.as_str(), "card": launch.id, "kind": launch.kind,
        "reason": card.reason, "error": card.error, "source": card.source,
        "observed_at": when(card.observed_at), "age_seconds": card.age_seconds(now),
        "tool": pending.and_then(|p| p.1), "turn_from": turn_from(conn, launch, card, obs)?,
        "terminal_state": terminal, "remote_control_url": link,
        "session_lock": lock, "retry_block_reason": retry,
        "rate_limit_resets_at": deps::usage_session_reset(conn, launch, card),
        "permission_mode": card_permission_mode(launch, card, now),
    });
    Ok(match v {
        Value::Object(m) => m,
        _ => unreachable!(),
    })
}

/// Waiting on me first, then oldest first; no observation last (compared as instants).
fn queue_order(item: &Map<String, Value>) -> (bool, bool, i64) {
    let when = item.get("observed_at").and_then(Value::as_str).and_then(py::fromisoformat);
    (
        item.get("lane").and_then(Value::as_str) != Some("waiting_on_me"),
        when.is_none(),
        when.map(|w| w.timestamp_micros()).unwrap_or(i64::MIN),
    )
}

/// Whether a project's sessions run, how many need `user_id`, and when anything last happened.
pub fn project_summary(
    conn: &Connection,
    name: &str,
    ws: Option<&Workspace>,
    user_id: Option<&str>,
    space: Option<&str>,
    control: Option<Control>,
    composer_enabled: bool,
) -> Result<Value> {
    let active: Vec<repo::Launch> = repo::active_launches(conn, name)?.into_iter().filter(|l| !l.side()).collect();
    let mut launches = vec![];
    for l in &active {
        if repo::last_liveness(conn, &l.id)?.as_deref() != Some("pane_dead") {
            launches.push(l.clone());
        }
    }
    let expected = ws.map(|w| w.members.len() + usize::from(w.lead.enabled)).unwrap_or(0);
    let running = launches.iter().map(|l| l.name().to_string()).collect::<std::collections::HashSet<_>>().len();
    let lead_down = ws.is_some_and(|w| w.lead.enabled && launches.iter().all(|l| l.kind != "lead_session"));
    let state_ = if running == 0 { "stopped" } else if lead_down { "partly" } else { "running" };
    let mut needs: Vec<Map<String, Value>> = vec![];
    let mut rows: BTreeMap<String, Vec<Value>> = BTreeMap::new();
    let mut order: Vec<String> = vec![];
    if let Some(ws) = ws {
        let now = Utc::now().fixed_offset();
        let names = auth::display_names(conn)?;
        let alive: std::collections::HashSet<&str> = launches.iter().map(|l| l.id.as_str()).collect();
        for launch in &active {
            let obs = repo::observations(conn, &launch.id)?;
            let opened = match user_id {
                Some(u) => repo::last_opened(conn, u, &launch.id)?,
                None => None,
            };
            let card = derive(&obs, launch.started_at, launch.ended_at, opened, now);
            let mut item = state(conn, launch, &card, &obs, now, control, composer_enabled, &names)?;
            item.insert("ref".into(), thread_ref(conn, ws, launch)?.map(Value::String).unwrap_or(Value::Null));
            let mut row = item.clone();
            row.remove("tool");
            row.remove("ref");
            row.insert("stopped".into(), Value::Null);
            row.insert("model".into(), launch.model().map(|m| Value::String(m.into())).unwrap_or(Value::Null));
            if alive.contains(launch.id.as_str()) && needs_you(&card) {
                needs.push(item);
            }
            let key = launch.name().to_string();
            if !rows.contains_key(&key) {
                order.push(key.clone());
            }
            rows.entry(key).or_default().push(Value::Object(row));
        }
        needs.sort_by_key(queue_order);
        for r in repo::pending_agent_requests(conn, name)? {
            needs.push(request_item(conn, ws, &r)?);
        }
    }
    let mut sessions: Vec<Value> = vec![];
    if let Some(ws) = ws {
        let mut configured: Vec<(String, &str)> = if ws.lead.enabled { vec![("lead".into(), "lead_session")] } else { vec![] };
        configured.extend(ws.members.iter().map(|m| (m.name.clone(), "member_session")));
        for (session, kind) in configured {
            if let Some(r) = rows.remove(&session) {
                sessions.extend(r);
            } else if let Some((source, at)) = repo::last_stop(conn, name, &session, kind)? {
                sessions.push(json!({
                    "name": session, "kind": kind, "card": null, "lane": null, "reason": null,
                    "error": false, "source": null, "observed_at": null, "age_seconds": null,
                    "turn_from": null, "stopped": {"source": source, "at": at},
                    "model": null, "terminal_state": null, "remote_control_url": null,
                    "session_lock": null, "retry_block_reason": "not_rate_limited",
                    "rate_limit_resets_at": null, "permission_mode": unknown_mode(),
                }));
            }
        }
        // removed, still running: sorted by name
        for (_, r) in std::mem::take(&mut rows) {
            sessions.extend(r);
        }
    }
    let last: Option<String> = conn.query_row("SELECT MAX(last_activity_at) AS at FROM conversation WHERE workspace = ?", [name], |r| r.get(0))?;
    Ok(json!({
        "project": name, "space": space, "state": state_, "configured": ws.is_some(),
        "needs_you": needs.len(), "needs_you_items": needs, "sessions": sessions,
        "running_sessions": running, "expected_sessions": expected, "last_activity_at": last,
    }))
}

/// The thread id of the conversation a launch works in now, None before tickets.
fn thread_ref(conn: &Connection, ws: &Workspace, launch: &repo::Launch) -> Result<Option<String>> {
    let Some((cid, _)) = repo::current_session(conn, &launch.id)? else { return Ok(None) };
    let Some(c) = repo::get_conversation(conn, &cid)? else { return Ok(None) };
    let Some(tid) = c.ticket_id.as_deref() else { return Ok(None) };
    Ok(repo::get_ticket(conn, tid)?.map(|t| tickets::thread_id(&ws.ticket_prefix(), t.number, &c.thread_ref)))
}

/// A lead's pending request for a member, as a Needs you item.
fn request_item(conn: &Connection, ws: &Workspace, r: &repo::AgentRequest) -> Result<Map<String, Value>> {
    let t = repo::require_ticket(conn, &r.ticket_id)?;
    let mut holders = vec![];
    for c in repo::running_threads(conn, &ws.name, Some(&r.agent))? {
        if c.ticket_id.as_deref() != Some(t.id.as_str()) && c.worktree.is_none() {
            let other = match c.ticket_id.as_deref() {
                Some(tid) => repo::get_ticket(conn, tid)?,
                None => None,
            };
            let rf = other.map(|o| tickets::thread_id(&ws.ticket_prefix(), o.number, &c.thread_ref));
            holders.push(json!({"conversation": c.id, "ref": rf, "title": c.title}));
        }
    }
    let full = match ws.member(&r.agent) {
        Some(m) => repo::folder_holders(conn, &m.path.to_string_lossy())?.len() as i64 >= ws.tickets.folder_limit,
        None => false,
    };
    let code = if full { Some("folder_held") } else if !holders.is_empty() { Some("busy_elsewhere") } else { None };
    let v = json!({
        "kind": "agent_request", "request": r.id, "ticket": t.id, "code": code,
        "ref": tickets::format_ref(&ws.ticket_prefix(), t.number), "title": t.title,
        "agent": r.agent, "requested_at": r.requested_at, "holders": holders,
    });
    Ok(match v {
        Value::Object(m) => m,
        _ => unreachable!(),
    })
}
