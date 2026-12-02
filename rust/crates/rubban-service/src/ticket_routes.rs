//! owner: service-projects agent
//!
//! Port of service/ticket_routes.py: the board's ticket routes (011 contracts/api.md): list and
//! open tickets, resolve a typed reference, rename, the per-ticket "Lead may add agents"
//! switch, add or remove an agent; 013: close with an outcome, change it, dismiss the Lead's
//! close suggestion. Every route is signed in, CSRF-checked for a change and authorised once
//! (Principle VIII). Starting an agent goes through the same launch code as the CLI.

use std::collections::HashMap;

use axum::Router;
use axum::body::Bytes;
use axum::extract::{Path as AxPath, State};
use axum::response::Response;
use axum::routing::{delete, get, post, put};
use rusqlite::Connection;
use serde_json::{Map, Value, json};

use rubban_core::config::models::Workspace;
use rubban_core::store::db::{self, StoreError};
use rubban_core::store::{repo, tickets};
use rubban_launch::conversation::{self, LaunchError, LaunchRefusedError};

use crate::app::{AppState, ApiError, ApiResult, Board, Req, allowed, err, error, json_object, json_status, ok_json};
use crate::authz::Action;
use crate::live;
use crate::routes_conversation::detached;

pub const CHOICES: &[&str] = &["start", "switch", "alongside"];
/// a list page (repo.list_tickets' default limit)
const PAGE: i64 = 50;

fn states(name: &str) -> Option<&'static [&'static str]> {
    Some(match name {
        "open" => &["open"],
        "closed" => &["closed"],
        "archived" => &["archived"],
        "all" => &["open", "closed", "archived"],
        _ => return None,
    })
}

pub fn routes() -> Router<AppState> {
    Router::new()
        .route("/api/v1/projects/{project}/tickets", get(tickets_list))
        .route("/api/v1/tickets/{ticket_id}", get(ticket_get).patch(ticket_patch))
        .route("/api/v1/projects/{project}/refs/{ref}", get(ref_resolve))
        .route("/api/v1/tickets/{ticket_id}/agents", post(ticket_add_agent))
        .route("/api/v1/agent-requests/{request_id}", post(agent_request_decide))
        .route("/api/v1/tickets/{ticket_id}/close", post(ticket_close))
        .route("/api/v1/tickets/{ticket_id}/outcome", put(ticket_outcome))
        .route("/api/v1/tickets/{ticket_id}/suggestion", delete(ticket_dismiss_suggestion))
        .route("/api/v1/tickets/{ticket_id}/reopen", post(ticket_reopen))
        .route("/api/v1/tickets/{ticket_id}/archive", post(ticket_archive))
        .route("/api/v1/tickets/{ticket_id}/record", delete(ticket_clear))
        .route("/api/v1/tickets/{ticket_id}/agents/{agent}", delete(ticket_remove_agent))
}

fn found(board: &Board, ticket_id: &str) -> ApiResult<Option<(repo::Ticket, Workspace)>> {
    let t = repo::get_ticket(&board.db(), ticket_id)?;
    Ok(t.and_then(|t| live::project_config(board, &t.workspace).map(|ws| (t, ws))))
}

fn hit(board: &Board, ticket_id: &str) -> ApiResult<(repo::Ticket, Workspace)> {
    found(board, ticket_id)?.ok_or_else(|| err(404, "not_found"))
}

fn fresh_json(board: &Board, ticket_id: &str, ws: &Workspace) -> ApiResult<Value> {
    let fresh = repo::require_ticket(&board.db(), ticket_id)?;
    Ok(live::ticket_json(board, &fresh, ws, true))
}

/// One conversation holding a folder or an agent (011): its thread reference and title.
pub(crate) fn holder_json(board: &Board, cid: &str) -> Value {
    let conn = board.db();
    let c = repo::get_conversation(&conn, cid).ok().flatten();
    let t = c.as_ref().and_then(|c| c.ticket_id.as_ref()).and_then(|tid| repo::get_ticket(&conn, tid).ok().flatten());
    drop(conn);
    let ws = c.as_ref().and_then(|c| live::project_config(board, &c.workspace));
    let r = match (&c, &t, &ws) {
        (Some(c), Some(t), Some(ws)) => Some(tickets::thread_id(&ws.ticket_prefix(), t.number, &c.thread_ref)),
        _ => None,
    };
    json!({"conversation": cid, "ref": r, "title": c.as_ref().map(|c| c.title.clone()),
           "project": c.as_ref().map(|c| c.workspace.clone())})
}

/// A launch refusal as ticket routes answer it (holders named, never a folder path).
fn refused(board: &Board, exc: &LaunchRefusedError) -> ApiError {
    let mut params: Map<String, Value> = exc.params.iter().filter(|(k, _)| *k != "folder").map(|(k, v)| (k.clone(), v.clone())).collect();
    if let Some(Value::Array(holders)) = exc.params.get("holders") {
        let named: Vec<Value> = holders
            .iter()
            .map(|h| holder_json(board, h.as_str().map(str::to_string).unwrap_or_else(|| h.to_string()).as_str()))
            .collect();
        params.insert("holders".into(), Value::Array(named));
    }
    let status = match exc.code.as_str() {
        "not_found" | "unknown_member" => 404,
        "board_start_disabled" => 403,
        _ => 409,
    };
    error(status, &exc.code, Value::Object(params))
}

/// 013: a malformed outcome or note is the request's fault (400); a replacing ticket outside the
/// project, or a ticket in the wrong state, a conflict (409).
fn outcome_error(code: &str) -> ApiError {
    if code == "note_too_long" {
        return error(400, code, json!({"max": repo::OUTCOME_NOTE_MAX}));
    }
    err(if code == "bad_outcome" { 400 } else { 409 }, code)
}

/// A launch failure from a worker thread as the route answers it (others are a 500).
fn launch_failure(board: &Board, e: LaunchError) -> ApiError {
    match e {
        LaunchError::Refused(r) => refused(board, &r),
        LaunchError::Store(s) if s.is_conversation_error() => outcome_error(s.code().unwrap_or("conflict")),
        other => ApiError::from(anyhow::Error::from(other)),
    }
}

/// Work on a worker thread with its own connection: tmux and launch locks never block the loop.
async fn blocking<T: Send + 'static>(
    board: &AppState,
    f: impl FnOnce(&Board, &Connection) -> Result<T, LaunchError> + Send + 'static,
) -> ApiResult<Result<T, LaunchError>> {
    let b = board.clone();
    Ok(tokio::task::spawn_blocking(move || {
        let conn = db::connect(&b.locs.database()).map_err(LaunchError::Store)?;
        f(&b, &conn)
    })
    .await?)
}

async fn tickets_list(State(board): State<AppState>, req: Req, AxPath(project): AxPath<String>) -> ApiResult {
    req.guard(&board, Some(Action::BoardRead), false, None)?;
    let ws = live::project_config(&board, &project).ok_or_else(|| err(404, "not_found"))?;
    let st = states(req.query_param("state").unwrap_or("open")).ok_or_else(|| err(400, "bad_request"))?;
    let items = match repo::list_tickets(&board.db(), &ws.name, st, PAGE, req.query_param("before"), None) {
        Ok(items) => items,
        Err(StoreError::Value(_)) | Err(StoreError::BadCursor) => return Err(err(400, "bad_cursor")),
        Err(e) => return Err(e.into()),
    };
    let next = if items.len() as i64 == PAGE { items.last().map(repo::ticket_cursor) } else { None };
    let shown: Vec<Value> = items.iter().map(|t| live::ticket_json(&board, t, &ws, false)).collect();
    Ok(ok_json(json!({"items": shown, "next": next})))
}

async fn ticket_get(State(board): State<AppState>, req: Req, AxPath(ticket_id): AxPath<String>) -> ApiResult {
    req.guard(&board, Some(Action::BoardRead), false, None)?;
    let (t, ws) = hit(&board, &ticket_id)?;
    Ok(ok_json(live::ticket_json(&board, &t, &ws, true)))
}

/// A typed reference (`1083`, `RB-1083`, `RB-1083-backend-2`, an old prefix's) to its ticket
/// and, for a thread reference, that exact conversation (research R12).
async fn ref_resolve(State(board): State<AppState>, req: Req, AxPath((project, r)): AxPath<(String, String)>) -> ApiResult {
    req.guard(&board, Some(Action::BoardRead), false, None)?;
    let ws = live::project_config(&board, &project);
    let q = tickets::parse_ref(&r);
    let (Some(ws), Some(q)) = (ws, q) else { return Err(err(404, "not_found")) };
    let conn = board.db();
    let prefix = ws.ticket_prefix();
    if let Some(p) = q.prefix.as_deref()
        && p != prefix
        && repo::prefix_owner(&conn, p)?.as_deref() != Some(ws.name.as_str())
    {
        return Err(err(404, "not_found"));
    }
    let t = repo::ticket_by_number(&conn, &ws.name, q.number)?.ok_or_else(|| err(404, "not_found"))?;
    let mut c = None;
    if let Some(thread) = q.thread.as_deref() {
        c = repo::thread_by_ref(&conn, &t.id, thread)?;
        if c.is_none() {
            // an old link: a renamed agent's former name
            let ids: HashMap<String, String> = ws.members.iter().filter_map(|m| m.id.clone().map(|id| (id, m.name.clone()))).collect();
            if let Some(now_ref) = repo::alias_thread_ref(&conn, &ws.name, thread, &ids)? {
                c = repo::thread_by_ref(&conn, &t.id, &now_ref)?;
            }
        }
        if c.is_none() {
            return Err(err(404, "not_found"));
        }
    }
    Ok(ok_json(json!({
        "ticket": t.id, "ref": tickets::format_ref(&prefix, t.number),
        "conversation": c.as_ref().map(|c| c.id.clone()),
        "agent": c.as_ref().map(|c| c.member.clone().unwrap_or_default()),
    })))
}

async fn ticket_patch(State(board): State<AppState>, req: Req, AxPath(ticket_id): AxPath<String>, body: Bytes) -> ApiResult {
    let s = req.guard(&board, None, true, None)?;
    let body = json_object(&body);
    // The switch decides who may start sessions: the owner's. Asked once, before the body is
    // judged, so a refusal says nothing about it.
    let wants_switch = body.as_ref().is_some_and(|b| b.contains_key("lead_may_add"));
    allowed(&s, if wants_switch { Action::ProjectSettings } else { Action::ConversationRename }, None)?;
    let Some(body) = body.filter(|b| !b.is_empty() && b.keys().all(|k| k == "title" || k == "lead_may_add")) else {
        return Err(err(400, "bad_request"));
    };
    let (t, ws) = hit(&board, &ticket_id)?;
    let title = body.get("title");
    if body.contains_key("title") {
        let good = title.and_then(Value::as_str).is_some_and(|s| !s.trim().is_empty() && s.chars().count() <= repo::TITLE_MAX);
        if !good {
            return Err(err(400, "bad_title"));
        }
    }
    let switch = body.get("lead_may_add");
    if body.contains_key("lead_may_add") && !matches!(switch, Some(Value::Bool(_)) | Some(Value::Null)) {
        return Err(err(400, "bad_request"));
    }
    {
        let conn = board.db();
        repo::transaction(&conn, || {
            if let Some(Value::String(title)) = title {
                repo::set_ticket_title(&conn, &t.id, title.trim(), "user", Some(&s.user.id), "board")?;
            }
            if body.contains_key("lead_may_add") {
                repo::set_lead_may_add(&conn, &t.id, switch.and_then(Value::as_bool))?;
            }
            Ok(())
        })?;
    }
    live::broadcast(&board).await;
    Ok(ok_json(fresh_json(&board, &t.id, &ws)?))
}

fn choice_of(body: &Option<Map<String, Value>>) -> Option<String> {
    match body.as_ref().and_then(|b| b.get("choice")) {
        None => Some("start".into()),
        Some(Value::String(c)) if CHOICES.contains(&c.as_str()) => Some(c.clone()),
        _ => None,
    }
}

/// Add a member and start (or resume) its thread (FR-012, FR-013). A member running for other
/// tickets needs the user's `choice`: `switch` stops those first, `alongside` runs beside them.
async fn ticket_add_agent(State(board): State<AppState>, req: Req, AxPath(ticket_id): AxPath<String>, body: Bytes) -> ApiResult {
    // Stops, their records and the start run to their end even if the request goes away.
    detached(add_agent(board, req, ticket_id, body)).await
}

async fn add_agent(board: AppState, req: Req, ticket_id: String, body: Bytes) -> ApiResult {
    let s = req.guard(&board, Some(Action::ConversationStart), true, None)?;
    let body = json_object(&body);
    let agent = body.as_ref().and_then(|b| b.get("agent")).and_then(Value::as_str).filter(|a| !a.is_empty()).map(str::to_string);
    let (Some(agent), Some(choice)) = (agent, choice_of(&body)) else { return Err(err(400, "bad_request")) };
    let (t, ws) = hit(&board, &ticket_id)?;
    let Some(m) = ws.member(&agent) else { return Err(error(404, "unknown_member", json!({"member": agent}))) };
    if m.archived_at.is_some() {
        return Err(error(409, "agent_archived", json!({"member": agent}))); // FR-015
    }
    let user = s.user.id.clone();
    if choice == "switch" {
        allowed(&s, Action::ConversationStop, None)?; // it stops the other threads too
        let others = repo::running_threads(&board.db(), &ws.name, Some(&agent))?;
        for c in others.into_iter().filter(|c| c.ticket_id.as_deref() != Some(t.id.as_str()) && c.worktree.is_none()) {
            stop(&board, &ws, &c.id, &user).await?;
            let detail = json!({"from_ticket": c.ticket_id});
            repo::add_ticket_event(&board.db(), &t.id, "switched", "board", Some(&agent), Some(&user), Some(&detail), None)?;
        }
    }
    let alongside = choice == "alongside";
    let (w, tid, a, u) = (ws.clone(), t.id.clone(), agent.clone(), user.clone());
    let started = blocking(&board, move |b, conn| {
        conversation::join(&b.locs, conn, &w, &tid, &a, "board", Some(&u), alongside, "choice")
    })
    .await?
    .map_err(|e| launch_failure(&board, e))?;
    if alongside {
        repo::add_ticket_event(&board.db(), &t.id, "alongside", "board", Some(&agent), Some(&user), None, None)?;
    }
    live::broadcast(&board).await;
    Ok(json_status(202, json!({"conversation": started.conversation_id, "ticket": fresh_json(&board, &t.id, &ws)?})))
}

async fn stop(board: &AppState, ws: &Workspace, conversation_id: &str, user_id: &str) -> ApiResult<bool> {
    let (w, cid, u) = (ws.clone(), conversation_id.to_string(), user_id.to_string());
    blocking(board, move |b, conn| conversation::stop(conn, &w, &cid, "board", Some(&u), Some(&b.locs)))
        .await?
        .map_err(|e| launch_failure(board, e))
}

/// The user's answer to a lead's request (FR-014): approve with how it starts, or decline.
async fn agent_request_decide(State(board): State<AppState>, req: Req, AxPath(request_id): AxPath<String>, body: Bytes) -> ApiResult {
    let s = req.guard(&board, Some(Action::ConversationStart), true, None)?;
    let body = json_object(&body);
    let decision = body.as_ref().and_then(|b| b.get("decision")).and_then(Value::as_str).map(str::to_string);
    let decision = decision.filter(|d| d == "approve" || d == "decline");
    let (Some(decision), Some(choice)) = (decision, choice_of(&body)) else { return Err(err(400, "bad_request")) };
    if decision == "approve" && choice == "switch" {
        allowed(&s, Action::ConversationStop, None)?; // it stops other threads too
    }
    let r = repo::get_agent_request(&board.db(), &request_id)?;
    let t = match &r {
        Some(r) => repo::get_ticket(&board.db(), &r.ticket_id)?,
        None => None,
    };
    let ws = t.as_ref().and_then(|t| live::project_config(&board, &t.workspace));
    let Some(ws) = ws.filter(|_| r.is_some()) else { return Err(err(404, "not_found")) };
    let (rid, user, approve) = (request_id.clone(), s.user.id.clone(), decision == "approve");
    let done = blocking(&board, move |b, conn| {
        conversation::decide_request(&b.locs, conn, &ws, &rid, approve, &choice, "board", Some(&user))
    })
    .await?;
    match done {
        Ok(_) => {}
        Err(LaunchError::Refused(r)) => return Err(refused(&board, &r)),
        Err(LaunchError::Store(e)) if e.is_conversation_error() => return Err(err(409, e.code().unwrap_or("conflict"))),
        Err(e) => return Err(anyhow::Error::from(e).into()),
    }
    live::broadcast(&board).await;
    Ok(json_status(202, json!({"request": request_id, "decision": decision})))
}

type Work = Box<dyn FnOnce(&Board, &Connection, &Workspace, &repo::Ticket, &str, &Map<String, Value>) -> Result<Value, LaunchError> + Send>;

/// One ticket lifecycle action (011 FR-040, FR-041) on a worker thread with its own connection.
async fn lifecycle(board: AppState, req: Req, ticket_id: String, action: Action, body: Bytes, work: Work) -> ApiResult {
    let s = req.guard(&board, Some(action), true, None)?;
    let (t, ws) = hit(&board, &ticket_id)?;
    let body = if body.is_empty() { Map::new() } else { json_object(&body).unwrap_or_default() };
    let (w, tk, user) = (ws.clone(), t.clone(), s.user.id.clone());
    let result = blocking(&board, move |b, conn| work(b, conn, &w, &tk, &user, &body))
        .await?
        .map_err(|e| launch_failure(&board, e))?;
    live::broadcast(&board).await;
    Ok(json_status(202, json!({"ticket": fresh_json(&board, &t.id, &ws)?, "result": result})))
}

type Given = (Option<String>, Option<String>, Option<String>);

/// `outcome`, `note` and `replaced_by` (an id or a reference, resolved in the project) of a
/// close or outcome body; None when one has the wrong type. A null or empty note is no note.
fn outcome_body(body: &Map<String, Value>, conn: &Connection, ws: &Workspace) -> Result<Option<Given>, LaunchError> {
    let get = |k: &str| body.get(k).filter(|v| !v.is_null());
    if ["outcome", "note", "replaced_by"].iter().any(|k| get(k).is_some_and(|v| !v.is_string())) {
        return Ok(None);
    }
    let s = |k: &str| get(k).and_then(Value::as_str).map(str::to_string);
    let by = match s("replaced_by").filter(|b| !b.is_empty()) {
        Some(b) => Some(conversation::resolve_ticket(conn, ws, &b)?),
        None => None,
    };
    Ok(Some((s("outcome"), s("note").filter(|n| !n.is_empty()), by)))
}

fn bad_outcome(ticket_id: &str) -> LaunchError {
    LaunchError::Store(StoreError::Conversation { code: "bad_outcome".into(), conversation_id: Some(ticket_id.into()) })
}

/// Close (FR-040); 013: with how it ended, all optional (`not_recorded` without).
async fn ticket_close(State(board): State<AppState>, req: Req, AxPath(ticket_id): AxPath<String>, body: Bytes) -> ApiResult {
    let work: Work = Box::new(|b, conn, ws, t, user, body| {
        let given = outcome_body(body, conn, ws)?;
        let suggested = body.get("suggested").unwrap_or(&Value::Bool(false));
        let (Some((outcome, note, by)), Some(suggested)) = (given, suggested.as_bool()) else { return Err(bad_outcome(&t.id)) };
        let stopped = conversation::close_ticket(
            &b.locs, conn, ws, &t.id, "board", Some(user), outcome.as_deref(), note.as_deref(), by.as_deref(), suggested,
        )?;
        Ok(json!({"stopped": stopped}))
    });
    lifecycle(board, req, ticket_id, Action::ConversationStop, body, work).await
}

/// 013 FR-005: change how a closed or archived ticket ended; the same action as closing it.
async fn ticket_outcome(State(board): State<AppState>, req: Req, AxPath(ticket_id): AxPath<String>, body: Bytes) -> ApiResult {
    let s = req.guard(&board, Some(Action::ConversationStop), true, None)?;
    let body = json_object(&body);
    let (t, ws) = hit(&board, &ticket_id)?;
    let given = match &body {
        Some(b) => outcome_body(b, &board.db(), &ws).map_err(|e| launch_failure(&board, e))?,
        None => None,
    };
    let body_ok = body.as_ref().is_some_and(|b| b.keys().all(|k| ["outcome", "replaced_by", "note"].contains(&k.as_str())));
    let Some((outcome, note, by)) = given.filter(|_| body_ok) else { return Err(err(400, "bad_request")) };
    let Some(outcome) = outcome else { return Err(err(400, "bad_outcome")) };
    let changed = repo::set_outcome(&board.db(), &t.id, &outcome, note.as_deref(), by.as_deref(), None, "board", Some(&s.user.id), false);
    match changed {
        Ok(()) => {}
        Err(e) if e.is_conversation_error() => return Err(outcome_error(e.code().unwrap_or("conflict"))),
        Err(e) => return Err(e.into()),
    }
    live::broadcast(&board).await;
    Ok(ok_json(fresh_json(&board, &t.id, &ws)?))
}

/// 013 FR-012: the user dismisses the Lead's close suggestion; nothing else changes.
async fn ticket_dismiss_suggestion(State(board): State<AppState>, req: Req, AxPath(ticket_id): AxPath<String>) -> ApiResult {
    let s = req.guard(&board, Some(Action::ConversationStop), true, None)?;
    let (t, ws) = hit(&board, &ticket_id)?;
    let dismissed = repo::dismiss_suggestion(&board.db(), &t.id, "dismissed", "board", Some(&s.user.id))?;
    if dismissed {
        live::broadcast(&board).await;
    }
    Ok(ok_json(fresh_json(&board, &t.id, &ws)?))
}

async fn ticket_reopen(State(board): State<AppState>, req: Req, AxPath(ticket_id): AxPath<String>, body: Bytes) -> ApiResult {
    let work: Work = Box::new(|b, conn, ws, t, user, body| {
        let resume = body.get("resume") == Some(&Value::Bool(true));
        let outcomes = conversation::reopen_ticket(&b.locs, conn, ws, &t.id, resume, "board", Some(user))?;
        let threads: Vec<Value> =
            outcomes.iter().map(|o| json!({"agent": o.agent, "conversation": o.conversation, "outcome": o.outcome})).collect();
        Ok(json!({"threads": threads}))
    });
    lifecycle(board, req, ticket_id, Action::ConversationResume, body, work).await
}

async fn ticket_archive(State(board): State<AppState>, req: Req, AxPath(ticket_id): AxPath<String>, body: Bytes) -> ApiResult {
    let work: Work = Box::new(|_b, conn, ws, t, user, _body| {
        conversation::archive_ticket(conn, ws, &t.id, "board", Some(user))?;
        Ok(Value::Null)
    });
    lifecycle(board, req, ticket_id, Action::ConversationArchive, body, work).await
}

/// Every thread's record goes (FR-041); the ticket, its roster and events stay.
async fn ticket_clear(State(board): State<AppState>, req: Req, AxPath(ticket_id): AxPath<String>, body: Bytes) -> ApiResult {
    let work: Work = Box::new(|_b, conn, _ws, t, _user, _body| {
        let mut removed = 0;
        for c in repo::ticket_conversations(conn, &t.id)? {
            removed += repo::clear_conversation(conn, &c.id)?;
        }
        repo::clear_ticket_notes(conn, &t.id)?; // 013: the outcome stays, its note goes
        Ok(json!({"removed": removed}))
    });
    lifecycle(board, req, ticket_id, Action::ConversationClear, body, work).await
}

/// Take an agent out of a ticket: its running thread stops, its records stay (FR-012).
async fn ticket_remove_agent(
    State(board): State<AppState>,
    req: Req,
    AxPath((ticket_id, agent)): AxPath<(String, String)>,
) -> ApiResult<Response> {
    // The stop and the roster change go together even if the request goes away.
    detached(remove_agent(board, req, ticket_id, agent)).await
}

async fn remove_agent(board: AppState, req: Req, ticket_id: String, agent: String) -> ApiResult<Response> {
    let s = req.guard(&board, Some(Action::ConversationStop), true, None)?;
    let (t, ws) = hit(&board, &ticket_id)?;
    if !repo::in_roster(&board.db(), &t.id, &agent)? {
        return Err(err(404, "not_found"));
    }
    if agent == t.started_agent {
        return Err(err(409, "starting_agent"));
    }
    let latest = repo::latest_thread(&board.db(), &t.id, &agent)?;
    if let Some(c) = latest
        && repo::is_live(&board.db(), &c.id)?
    {
        stop(&board, &ws, &c.id, &s.user.id).await?;
    }
    repo::remove_from_roster(&board.db(), &t.id, &agent, "board", Some(&s.user.id))?;
    live::broadcast(&board).await;
    Ok(ok_json(fresh_json(&board, &t.id, &ws)?))
}

#[cfg(test)]
mod tests {
    use super::*;
    use axum::http::{HeaderMap, HeaderValue, Method};
    use rubban_core::config::models::Service;
    use rubban_core::paths::Locations;

    fn req(token: &str, csrf: Option<&str>, method: Method) -> Req {
        let mut headers = HeaderMap::new();
        headers.insert("cookie", HeaderValue::from_str(&format!("{}={token}", crate::app::COOKIE)).unwrap());
        if let Some(c) = csrf {
            headers.insert(crate::app::CSRF_HEADER, HeaderValue::from_str(c).unwrap());
        }
        Req { method, headers, peer: "127.0.0.1".into(), path: String::new(), query: Default::default(), ws_gate: None, local: None }
    }

    #[tokio::test]
    async fn rename_a_ticket_signed_in_with_csrf() {
        let tmp = tempfile::tempdir().unwrap();
        let base = tmp.path().canonicalize().unwrap();
        let locs = Locations { config: base.join("config"), state: base.join("state"), runtime: base.join("run") };
        let member = base.join("code").join("api");
        std::fs::create_dir_all(&member).unwrap();
        let data = json!({"name": "demo", "root": base.join("code"), "members": [{"name": "api", "path": member}]});
        crate::manage::create_project(&locs, data.as_object().unwrap(), "cli", None, false, &[]).unwrap();
        let conn = db::connect(&locs.database()).unwrap();
        let t = repo::create_ticket(&conn, "demo", "DEMO", "api", None, "cli", false, None).unwrap();
        let user = crate::auth::create_user(&conn, "owner", "a long enough password", None).unwrap();
        let (token, session) = crate::auth::start_session(&conn, &user, chrono::TimeDelta::hours(1), "test").unwrap();
        let board = Board::new(conn, locs, Service::default());

        let body = Bytes::from_static(br#"{"title": "  Fix the login page  "}"#);
        let refused = ticket_patch(State(board.clone()), req(&token, None, Method::PATCH), AxPath(t.id.clone()), body.clone()).await;
        assert_eq!(refused.unwrap_err().status, 403, "a change needs the CSRF header");

        let done = ticket_patch(State(board.clone()), req(&token, Some(&session.csrf_token), Method::PATCH), AxPath(t.id.clone()), body).await;
        assert_eq!(done.unwrap().status(), 200);
        let renamed = repo::get_ticket(&board.db(), &t.id).unwrap().unwrap();
        assert_eq!((renamed.title.as_str(), renamed.title_source.as_str()), ("Fix the login page", "user"));

        let shown = ticket_get(State(board.clone()), req(&token, None, Method::GET), AxPath(t.id.clone())).await;
        assert_eq!(shown.unwrap().status(), 200);
        let missing = ticket_get(State(board), req(&token, None, Method::GET), AxPath("nope".into())).await;
        assert_eq!(missing.unwrap_err().status, 404);
    }
}
