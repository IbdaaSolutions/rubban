//! owner: service-conversation agent
//!
//! The conversation routes of `service/app.py` (lines 740-1619 and 3232-4003): compose,
//! interrupt, retry, compact, the session lock, Remote Control, permission answers,
//! attachments, files named in replies, the Files tool's notes and marks, and the
//! conversation lifecycle (list, open, start, resume, branch, related, stop, restart, review,
//! implement, rename, archive, pin, clear, threads). Same paths, methods, status codes, JSON
//! bodies and error codes as FastAPI, and the same one `authorize` per route.

use std::collections::{HashMap, HashSet};

use axum::Router;
use axum::body::{Body, Bytes};
use axum::extract::{Path as AxPath, RawQuery, State};
use axum::http::{HeaderName, HeaderValue, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::routing::{delete, get, patch, post, put};
use chrono::Utc;
use rubban_core::config::models::{self as cfg, Workspace};
use rubban_core::paths::{self, Locations};
use rubban_core::store::db::{self, StoreError};
use rubban_core::store::repo::{self, Conversation, Launch};
use rubban_core::store::tickets as tickets_mod;
use rubban_core::versioncheck;
use rubban_launch::argv::Remote;
use rubban_launch::conversation::{self, LaunchError, LaunchRefusedError, MemberOutcome, Opts, StartOpts, Started};
use rubban_launch::agents_probe;
use rusqlite::Connection;
use serde_json::{Map, Value, json};

use crate::app::{self, ATTACHMENT_HEADERS, RemoteControlChoice, ApiError, ApiResult, AppState, Board, Req, allowed, err, error, json_object, json_status, ok_json, tool_on};
use crate::attachments::{self, UploadSlots};
use crate::auth::{self, Session};
use crate::authz::{Action, authorize};
use crate::composer::{self, COMPACT_TEXT, MAX_CHARS, Outcome, RETRY_TEXT, UnsettledError, text_problem};
use crate::files;
use crate::live;
use crate::plans;
use crate::workbench_files as wb;

pub fn routes() -> Router<AppState> {
    Router::new()
        .route("/api/v1/cards/{card_id}/compose", post(compose))
        .route("/api/v1/cards/{card_id}/interrupt", post(interrupt))
        .route("/api/v1/cards/{card_id}/retry", post(retry))
        .route("/api/v1/cards/{card_id}/compact", post(compact))
        .route("/api/v1/cards/{card_id}/lock", post(card_lock))
        .route("/api/v1/cards/{card_id}/unlock", post(card_unlock))
        .route("/api/v1/conversations/{conversation_id}/lock", post(conversation_lock))
        .route("/api/v1/conversations/{conversation_id}/unlock", post(conversation_unlock))
        .route("/api/v1/cards/{card_id}/remote-control", post(remote_control_on))
        .route("/api/v1/cards/{card_id}/remote-control/off", post(remote_control_off))
        .route("/api/v1/cards/{card_id}/permission", post(permission))
        .route("/api/v1/cards/{card_id}/attachments", post(attachment_upload))
        .route("/api/v1/conversations/{conversation_id}/attachments", post(conversation_attachment_upload))
        .route("/api/v1/attachments/{attachment_id}", get(attachment_get).delete(attachment_delete))
        .route("/api/v1/files", get(file_get))
        .route("/api/v1/files/open", post(file_open))
        .route("/api/v1/conversations/{conversation_id}/files", get(workbench_files_list))
        .route("/api/v1/conversations/{conversation_id}/notes", get(workbench_notes_list).post(workbench_note_add))
        .route("/api/v1/notes/{note_id}", patch(workbench_note_edit).delete(workbench_note_delete))
        .route("/api/v1/conversations/{conversation_id}/notes/send", post(workbench_notes_send))
        .route("/api/v1/conversations/{conversation_id}/marks", put(workbench_mark))
        .route("/api/v1/conversations/{conversation_id}", get(conversation_get).patch(conversation_patch))
        .route("/api/v1/conversations/{conversation_id}/pin", put(conversation_pin).delete(conversation_unpin))
        .route("/api/v1/conversations/{conversation_id}/record", delete(conversation_clear))
        .route("/api/v1/conversations/{conversation_id}/timeline", get(conversation_timeline))
        .route("/api/v1/projects/{project}/conversations", get(conversations_list).post(conversation_start))
        .route("/api/v1/replies", get(recent_replies))
        .route("/api/v1/conversations/{conversation_id}/resume", post(conversation_resume))
        .route("/api/v1/conversations/{conversation_id}/branch", post(conversation_branch))
        .route("/api/v1/conversations/{conversation_id}/related", post(conversation_related))
        .route("/api/v1/conversations/{conversation_id}/stop", post(conversation_stop))
        .route("/api/v1/conversations/{conversation_id}/restart", post(conversation_restart))
        .route("/api/v1/cards/{card_id}/restart", post(card_restart))
        .route("/api/v1/conversations/{conversation_id}/reviews", post(conversation_review))
        .route("/api/v1/conversations/{conversation_id}/implement", post(conversation_implement))
        .route("/api/v1/conversations/{conversation_id}/compose", post(conversation_compose))
        .route("/api/v1/conversations/{conversation_id}/interrupt", post(conversation_interrupt))
        .route("/api/v1/conversations/{conversation_id}/retry", post(conversation_retry))
        .route("/api/v1/conversations/{conversation_id}/compact", post(conversation_compact))
        .route("/api/v1/conversations/{conversation_id}/remote-control", post(conversation_remote_control))
        .route("/api/v1/conversations/{conversation_id}/remote-control/off", post(conversation_remote_control_off))
        .route("/api/v1/threads/{thread}", get(thread_get).delete(thread_clear))
        .route("/api/v1/room", post(room_send))
}

// --- shared helpers (Python closures in create_app) -------------------------------------------

fn not_found() -> ApiError {
    err(404, "not_found")
}

fn json_202(value: Value) -> ApiResult {
    Ok(json_status(202, value))
}

fn names(board: &Board) -> ApiResult<live_names::Names> {
    Ok(auth::display_names(&board.db())?)
}

mod live_names {
    pub type Names = crate::summary::Names;
}

/// A running session's launch a card action may type into, or None (404): nothing is typed
/// into a start-command window or a partner shell.
fn live_launch(board: &Board, card_id: &str) -> ApiResult<Option<Launch>> {
    let launch = repo::get_launch(&board.db(), card_id)?;
    Ok(launch.filter(|l| l.ended_at.is_none() && !l.side()))
}

/// The conversation a card's launch works in now; ended since (a Restart), the one it worked in
/// last, when that is still the one asked for.
fn card_conversation(board: &Board, launch_id: &str, asked: &str) -> Option<String> {
    let conn = board.db();
    let now_in = repo::launch_conversation_of(&conn, launch_id).ok().flatten();
    let launch = repo::get_launch(&conn, launch_id).ok().flatten();
    if now_in.is_none() && launch.is_some_and(|l| l.ended_at.is_some()) {
        let past = repo::launch_sessions(&conn, launch_id).unwrap_or_default();
        return past.last().filter(|p| p.0 == asked).map(|_| asked.to_string());
    }
    now_in
}

/// For `Composer::holding`: the conversation, with the launch running in it now.
fn running_in(board: &AppState, conversation_id: &str) -> impl Fn() -> (Option<String>, Option<String>) + use<> {
    let (b, cid) = (board.clone(), conversation_id.to_string());
    move || {
        let live = conversation::live_launch(&b.db(), &cid).ok().flatten();
        (live.map(|l| l.id), Some(cid.clone()))
    }
}

/// The live launch an action addressed by conversation goes to, or the refusal.
fn conversation_launch(board: &Board, conversation_id: &str) -> ApiResult<String> {
    let conn = board.db();
    if repo::get_conversation(&conn, conversation_id)?.is_none() {
        return Err(not_found());
    }
    match conversation::live_launch(&conn, conversation_id).ok().flatten() {
        Some(l) => Ok(l.id),
        None => Err(err(409, "not_running")),
    }
}

/// A launch's one-off Remote Control choice (D-27) as the launch takes it; None follows the
/// settings.
fn launch_remote_control(body: &Map<String, Value>) -> ApiResult<Option<Remote>> {
    Ok(match app::launch_remote_control(body)? {
        RemoteControlChoice::Follow => None,
        RemoteControlChoice::Switch(on) => Some(Remote::from(on)),
        RemoteControlChoice::Named(title) => Some(Remote::Title(title)),
    })
}

/// A body that may be empty: `{}` when it is, None when it is not a JSON object.
fn optional_body(body: &[u8]) -> Option<Map<String, Value>> {
    if body.is_empty() { Some(Map::new()) } else { json_object(body) }
}

async fn broadcast(board: &Board) {
    live::broadcast(board).await;
}

/// Run a typing or launching action in a task of its own and wait for it: a request that goes
/// away never stops one half-way (a paste without its Enter, a key pressed with no record, a
/// lock given up while a relaunch still runs). Python's server runs a handler to its end.
pub(crate) async fn detached<T: Send + 'static>(action: impl Future<Output = ApiResult<T>> + Send + 'static) -> ApiResult<T> {
    match tokio::spawn(action).await {
        Ok(answer) => answer,
        Err(e) => {
            tracing::error!("an action's task failed: {e}");
            Err(err(500, "internal"))
        }
    }
}

fn item(board: &Board, s: &Session, cid: &str) -> ApiResult<Value> {
    let conn = board.db();
    let Some(c) = repo::get_conversation(&conn, cid)? else { return Ok(Value::Null) };
    let pins = repo::pinned_conversations(&conn, &s.user.id)?;
    drop(conn);
    let ws = live::project_config(board, &c.workspace);
    Ok(live::conversation_json(board, &board.db(), &c, &pins, ws.as_ref(), None)?)
}

// --- compose (001, 006) -----------------------------------------------------------------------

type Record = Box<dyn FnOnce(&Connection) -> Result<Option<String>, StoreError> + Send>;

async fn compose(State(board): State<AppState>, AxPath(card_id): AxPath<String>, req: Req, body: Bytes) -> ApiResult {
    detached(async move {
        let s = req.guard(&board, Some(Action::SessionType), true, None)?;
        compose_as(&board, &s, &card_id, &body).await
    })
    .await
}

/// Compose for a request authorized once already (FR-064): both routes end here.
async fn compose_as(board: &AppState, s: &Session, card_id: &str, body: &[u8]) -> ApiResult {
    let launch = live_launch(board, card_id)?.ok_or_else(not_found)?;
    let body = json_object(body).ok_or_else(|| err(400, "bad_request"))?;
    let ids = attachment_ids(&body)?;
    let text = message_text(body.get("text"), &ids)?;
    if compact_command(&text, &ids, false)? {
        return compact_as(board, s, &launch).await;
    }
    let record = sent_record(board, s, &launch, &text, &ids);
    send_message(board.clone(), s.clone(), launch, text, ids, record, None).await
}

/// How a delivered board message is kept: the agent's thread holds what you sent it (FR-090);
/// a message with images is kept in the lead's record too.
fn sent_record(board: &Board, s: &Session, launch: &Launch, text: &str, ids: &[String]) -> Record {
    let thread = launch.member.clone().or_else(|| (!ids.is_empty()).then(|| repo::ROOM.to_string()));
    let limits = live::history(board, &launch.workspace);
    let (ws, lid, uid, text) = (launch.workspace.clone(), launch.id.clone(), s.user.id.clone(), text.to_string());
    Box::new(move |conn: &Connection| {
        let Some(thread) = thread else { return Ok(None) };
        let mid = repo::add_room_message(
            conn,
            &repo::NewRoomMessage {
                workspace: &ws,
                thread: Some(&thread),
                launch_id: Some(&lid),
                author: "user",
                user_id: Some(&uid),
                text: &text,
                max_age_days: limits.max_age_days,
                max_messages: limits.max_messages,
                ..Default::default()
            },
        )?;
        let cid = repo::thread_conversation(conn, &ws, &thread, Some(&lid))?;
        repo::title_from_first_message(conn, &cid, &text)?; // FR-032: titled by what was first sent
        Ok(Some(mid))
    })
}

/// A compose's `attachments`: 0-5 upload ids (006 contracts "Compose").
fn attachment_ids(body: &Map<String, Value>) -> ApiResult<Vec<String>> {
    let raw = body.get("attachments").cloned().unwrap_or(Value::Array(vec![]));
    let Value::Array(items) = raw else { return Err(err(400, "bad_request")) };
    let ids: Option<Vec<String>> = items.iter().map(|v| v.as_str().map(String::from)).collect();
    let ids = ids.ok_or_else(|| err(400, "bad_request"))?;
    if ids.len() > attachments::MAX_PER_MESSAGE {
        return Err(error(400, "too_many_attachments", json!({"max": attachments::MAX_PER_MESSAGE})));
    }
    Ok(ids)
}

/// The owner's text, checked; it may be empty when the message carries images.
fn message_text(text: Option<&Value>, ids: &[String]) -> ApiResult<String> {
    let text = match text {
        Some(Value::String(t)) => t.clone(),
        None | Some(Value::Null) if !ids.is_empty() => String::new(),
        _ => return Err(err(400, "empty_text")),
    };
    if !ids.is_empty() && text.trim().is_empty() {
        return Ok(String::new());
    }
    match text_problem(&text) {
        None => Ok(text),
        Some(p) => Err(error(400, p, json!({"max": MAX_CHARS}))),
    }
}

/// 006 R7: exactly `/compact` (trimmed) with nothing else goes through Compact (true);
/// `/compact` with anything else is refused; any other text is the owner's own (false).
fn compact_command(text: &str, ids: &[String], more: bool) -> ApiResult<bool> {
    let words: Vec<&str> = text.split_whitespace().collect();
    if words.first() != Some(&COMPACT_TEXT) {
        return Ok(false);
    }
    if words.len() == 1 && ids.is_empty() && !more {
        return Ok(true);
    }
    Err(err(400, "slash_not_allowed"))
}

/// Reserved uploads given back on any way out that did not deliver (a refusal, a failure, or
/// the request going away mid-way).
struct Reserved {
    board: AppState,
    ids: Vec<String>,
    armed: bool,
}

impl Drop for Reserved {
    fn drop(&mut self) {
        if self.armed && !self.ids.is_empty() {
            let _ = attachments::release(&self.board.db(), &self.ids);
        }
    }
}

/// Deliver `message` and its images to `launch` (006 R6): the uploads reserved first (all or
/// none), named by absolute path after the text, given back on any refusal or failure, and
/// marked sent in the transaction that records the message.
async fn send_message(
    board: AppState,
    s: Session,
    launch: Launch,
    message: String,
    ids: Vec<String>,
    record: Record,
    conversation: Option<String>,
) -> ApiResult {
    let cid = match conversation {
        Some(c) => Some(c),
        None => repo::launch_conversation_of(&board.db(), &launch.id)?,
    };
    let found = {
        let conn = board.db();
        if !ids.is_empty() && cid.is_none() {
            Err(StoreError::Attachment("bad_attachment".into()))
        } else {
            attachments::resolve_for_send(&conn, &board.locs, &ids, cid.as_deref().unwrap_or(""), &s.user.id)
        }
    };
    let files = match found {
        Ok(f) => f,
        Err(StoreError::Attachment(code)) => return Err(err(400, &code)),
        Err(e) => return Err(e.into()),
    };
    let mut reserved = Reserved { board: board.clone(), ids: ids.clone(), armed: true };
    let wire = attachments::delivered_text(&message, &files);
    if wire.chars().count() > MAX_CHARS {
        return Err(error(400, "text_too_long", json!({"max": MAX_CHARS}))); // the paths count
    }
    let result = composer::composer(&board).deliver(&s.user.id, &launch, &wire, cid.as_deref()).await?;
    if result.outcome != composer::outcome::DELIVERED {
        drop(reserved);
        broadcast(&board).await;
        return Err(err(409, &result.code));
    }
    reserved.armed = false;
    delivered(&board, &launch, &ids, record);
    broadcast(&board).await;
    json_202(json!({"outcome": "delivered"}))
}

/// Record a message the session got, its reserved images marked sent with it. If that fails the
/// session has the text all the same: the images go back to `uploaded` and it is logged.
fn delivered(board: &Board, launch: &Launch, ids: &[String], record: Record) {
    let done = {
        let conn = board.db();
        repo::transaction(&conn, || {
            let mid = record(&conn)?;
            if let Some(mid) = mid
                && !ids.is_empty()
            {
                // Cleared while it was being typed: the message stays, its images are gone.
                match repo::mark_sent(&conn, ids, &mid) {
                    Ok(()) | Err(StoreError::Attachment(_)) => {}
                    Err(e) => return Err(e),
                }
            }
            Ok(())
        })
    };
    if let Err(e) = done {
        tracing::error!("delivered to launch {} but not recorded: {e}", launch.id);
        let _ = attachments::release(&board.db(), ids);
        return;
    }
    if !ids.is_empty() {
        let _ = attachments::sweep(&board.db(), &board.locs); // retention may have pruned images
    }
}

/// `plans::clear_record`, its images' folder removed off the event loop.
async fn clear_record(board: &AppState, conversation_id: &str) -> ApiResult<usize> {
    let removed = plans::clear_record(&board.db(), &board.locs, conversation_id, false)?;
    let (locs, cid) = (board.locs.clone(), conversation_id.to_string());
    tokio::task::spawn_blocking(move || attachments::remove_folder(&locs, &cid)).await?;
    Ok(removed)
}

async fn interrupt(State(board): State<AppState>, AxPath(card_id): AxPath<String>, req: Req) -> ApiResult {
    detached(async move {
        let s = req.guard(&board, Some(Action::SessionType), true, None)?;
        interrupt_as(&board, &s, &card_id).await
    })
    .await
}

async fn interrupt_as(board: &AppState, s: &Session, card_id: &str) -> ApiResult {
    let launch = live_launch(board, card_id)?.ok_or_else(not_found)?;
    let result = composer::composer(board).interrupt(&launch).await?;
    tracing::info!("interrupt: user {}, launch {}: {}", s.user.id, launch.id, result.code);
    broadcast(board).await;
    if result.outcome == "interrupted" || result.outcome == "uncertain" {
        return json_202(json!({"outcome": result.code})); // one Escape was sent
    }
    Err(err(409, &result.code))
}

async fn retry(State(board): State<AppState>, AxPath(card_id): AxPath<String>, req: Req) -> ApiResult {
    detached(async move {
        let s = req.guard(&board, Some(Action::SessionType), true, None)?;
        retry_as(&board, &s, &card_id).await
    })
    .await
}

/// The record keeps a Retry like any message the user sent, marked `kind = 'retry'`.
async fn retry_as(board: &AppState, s: &Session, card_id: &str) -> ApiResult {
    let launch = live_launch(board, card_id)?.ok_or_else(not_found)?;
    let result = composer::composer(board).retry(&s.user.id, &launch).await?;
    tracing::info!("retry: user {}, launch {}: {}", s.user.id, launch.id, result.code);
    if result.outcome != composer::outcome::DELIVERED {
        broadcast(board).await;
        return Err(err(409, &result.code));
    }
    let limits = live::history(board, &launch.workspace);
    let (ws, lid, uid, thread) = (launch.workspace.clone(), launch.id.clone(), s.user.id.clone(), launch.member.clone().unwrap_or_else(|| repo::ROOM.into()));
    let record: Record = Box::new(move |conn: &Connection| {
        Ok(Some(repo::add_room_message(
            conn,
            &repo::NewRoomMessage {
                workspace: &ws,
                thread: Some(&thread),
                launch_id: Some(&lid),
                author: "user",
                user_id: Some(&uid),
                text: RETRY_TEXT,
                kind: Some("retry"),
                max_age_days: limits.max_age_days,
                max_messages: limits.max_messages,
                ..Default::default()
            },
        )?))
    });
    delivered(board, &launch, &[], record);
    broadcast(board).await;
    json_202(json!({"outcome": "delivered"}))
}

async fn compact(State(board): State<AppState>, AxPath(card_id): AxPath<String>, req: Req) -> ApiResult {
    detached(async move {
        let s = req.guard(&board, Some(Action::SessionType), true, None)?;
        let launch = live_launch(&board, &card_id)?.ok_or_else(not_found)?;
        compact_as(&board, &s, &launch).await
    })
    .await
}

/// Nothing is kept in the thread: it is a command, and "sent" never claims it finished (V).
async fn compact_as(board: &AppState, s: &Session, launch: &Launch) -> ApiResult {
    let capable = versioncheck::supports("typed_compact", board.claude_version().as_deref());
    let result = composer::composer(board).compact(&s.user.id, launch, capable).await?;
    tracing::info!("compact: user {}, launch {}: {}", s.user.id, launch.id, result.code);
    broadcast(board).await;
    if result.outcome == "sent" {
        return json_202(json!({"outcome": "sent"}));
    }
    Err(err(409, &result.code))
}

// --- 006 US5: the session lock ----------------------------------------------------------------

async fn card_lock(State(board): State<AppState>, AxPath(card_id): AxPath<String>, req: Req) -> ApiResult {
    detached(async move {
        session_lock_route(&board, &req, true, Some(&card_id), None).await
    })
    .await
}
async fn card_unlock(State(board): State<AppState>, AxPath(card_id): AxPath<String>, req: Req) -> ApiResult {
    detached(async move {
        session_lock_route(&board, &req, false, Some(&card_id), None).await
    })
    .await
}
async fn conversation_lock(State(board): State<AppState>, AxPath(cid): AxPath<String>, req: Req) -> ApiResult {
    detached(async move {
        session_lock_route(&board, &req, true, None, Some(&cid)).await
    })
    .await
}
async fn conversation_unlock(State(board): State<AppState>, AxPath(cid): AxPath<String>, req: Req) -> ApiResult {
    detached(async move {
        session_lock_route(&board, &req, false, None, Some(&cid)).await
    })
    .await
}

/// Lock a conversation against typing from the board, or unlock it, under the composer's
/// mutexes of the launch and the conversation (`Composer::holding`).
async fn session_lock_route(board: &AppState, req: &Req, lock: bool, card_id: Option<&str>, conversation_id: Option<&str>) -> ApiResult {
    let s = req.guard(board, None, true, None)?;
    let held = if let Some(card_id) = card_id {
        let bound = live_launch(board, card_id)?;
        allowed(&s, Action::SessionLock, bound.as_ref().map(|b| b.workspace.as_str()))?;
        let bound = bound.ok_or_else(not_found)?;
        let asked = repo::launch_conversation_of(&board.db(), &bound.id)?.ok_or_else(|| err(409, "no_conversation"))?;
        let (b, lid) = (board.clone(), bound.id.clone());
        composer::composer(board).holding(move || (Some(lid.clone()), card_conversation(&b, &lid, &asked))).await
    } else {
        let c = repo::get_conversation(&board.db(), conversation_id.unwrap_or(""))?;
        allowed(&s, Action::SessionLock, c.as_ref().map(|c| c.workspace.as_str()))?;
        let c = c.ok_or_else(not_found)?;
        composer::composer(board).holding(running_in(board, &c.id)).await
    };
    let held = held.map_err(|_: UnsettledError| err(409, "launch_busy"))?; // it kept moving
    let Some(cid) = held.cid.clone() else { return Err(err(409, "not_running")) };
    let changed = {
        let conn = board.db();
        if lock { repo::lock_conversation(&conn, &cid, &s.user.id, None) } else { repo::unlock_conversation(&conn, &cid, &s.user.id, None) }
    };
    drop(held);
    if let Err(e) = changed {
        if e.is_conversation_error() {
            let code = e.code().unwrap_or("not_found").to_string();
            return Err(err(if code == "not_found" { 404 } else { 409 }, &code));
        }
        return Err(e.into());
    }
    tracing::info!("session {}: user {}, conversation {}", if lock { "lock" } else { "unlock" }, s.user.id, cid);
    live::push_conversation(board, &cid).await;
    broadcast(board).await;
    let lock_json = live::session_lock_json(&board.db(), Some(&cid), None)?;
    Ok(ok_json(json!({"session_lock": lock_json})))
}

// --- Remote Control and permission answers ----------------------------------------------------

async fn remote_control_on(State(board): State<AppState>, AxPath(card_id): AxPath<String>, req: Req, body: Bytes) -> ApiResult {
    detached(async move {
        let s = req.guard(&board, Some(Action::SessionType), true, None)?;
        remote_control_as(&board, &s, &card_id, &body, true).await
    })
    .await
}

async fn remote_control_off(State(board): State<AppState>, AxPath(card_id): AxPath<String>, req: Req, body: Bytes) -> ApiResult {
    detached(async move {
        let s = req.guard(&board, Some(Action::SessionType), true, None)?;
        remote_control_as(&board, &s, &card_id, &body, false).await
    })
    .await
}

/// Remote Control on or off for a request authorized once already (FR-064).
async fn remote_control_as(board: &AppState, s: &Session, card_id: &str, body: &[u8], turn_on: bool) -> ApiResult {
    let launch = live_launch(board, card_id)?.ok_or_else(not_found)?;
    let mut name = launch.name().to_string();
    let c = composer::composer(board);
    let result = if turn_on {
        let body = optional_body(body).ok_or_else(|| err(400, "bad_request"))?;
        match body.get("name") {
            None | Some(Value::Null) => {}
            Some(Value::String(given)) => name = app::rc_name(given)?,
            Some(_) => return Err(err(400, "bad_request")),
        }
        c.remote_control_on(&launch, &board.remote, &name).await?
    } else {
        c.remote_control_off(&launch, &board.remote).await?
    };
    tracing::info!("remote control {}: user {}, launch {}: {}", if turn_on { "on" } else { "off" }, s.user.id, launch.id, result.code);
    broadcast(board).await;
    if result.outcome == "requested" || result.outcome == "confirm" {
        return json_202(json!({"outcome": result.code}));
    }
    Err(err(409, &result.code))
}

/// Constitution IV, the explicit-answer exception (FR-100 to FR-102).
async fn permission(State(board): State<AppState>, AxPath(card_id): AxPath<String>, req: Req, body: Bytes) -> ApiResult {
    detached(async move {
        let s = req.guard(&board, Some(Action::SessionAnswer), true, None)?;
        let launch = live_launch(&board, &card_id)?.ok_or_else(not_found)?;
        let body = json_object(&body).unwrap_or_default();
        let field = |k: &str| body.get(k).and_then(Value::as_str).map(String::from);
        let (Some(request), Some(decision), Some(digest)) = (field("request"), field("decision"), field("digest")) else {
            return Err(err(400, "bad_request"));
        };
        let enabled = board.service().composer.answer_permissions;
        let result: Outcome = composer::composer(&board).answer(&s.user.id, &launch, &request, &decision, &digest, enabled).await?;
        broadcast(&board).await;
        if result.outcome == "answered" || result.outcome == "uncertain" {
            return json_202(json!({"outcome": result.outcome}));
        }
        Err(err(if result.code == "bad_request" { 400 } else { 409 }, &result.code))
    })
    .await
}

// --- attachments (006 US2) --------------------------------------------------------------------

/// One image as the raw body (no multipart). Its type is read from its first bytes, never from
/// Content-Type; `?name=` is display text only.
async fn attachment_upload(State(board): State<AppState>, AxPath(card_id): AxPath<String>, req: Req, body: Body) -> ApiResult {
    let s = req.guard(&board, None, true, None)?;
    let launch = live_launch(&board, &card_id)?;
    allowed(&s, Action::SessionType, launch.as_ref().map(|l| l.workspace.as_str()))?;
    let launch = launch.ok_or_else(not_found)?;
    upload_as(&board, &s, &launch, &req, body).await
}

/// An upload addressed by conversation: it is kept for that conversation's live launch.
async fn conversation_attachment_upload(State(board): State<AppState>, AxPath(cid): AxPath<String>, req: Req, body: Body) -> ApiResult {
    let s = req.guard(&board, None, true, None)?;
    let c = repo::get_conversation(&board.db(), &cid)?;
    allowed(&s, Action::SessionType, c.as_ref().map(|c| c.workspace.as_str()))?;
    let live = conversation_launch(&board, &cid)?;
    let launch = live_launch(&board, &live)?.ok_or_else(|| err(409, "not_running"))?;
    upload_as(&board, &s, &launch, &req, body).await
}

/// Refused as the card's Attach is (`attach_block`), before a byte is read; then streamed to
/// disk, capped, and recorded with the quota (409 `upload_quota`).
async fn upload_as(board: &AppState, s: &Session, launch: &Launch, req: &Req, body: Body) -> ApiResult {
    let cid = repo::launch_conversation_of(&board.db(), &launch.id)?;
    let locked = match &cid {
        Some(c) => repo::open_lock(&board.db(), c)?.is_some(),
        None => false,
    };
    let capable = versioncheck::supports("image_path_read", board.claude_version().as_deref());
    let blocked = composer::attach_block(board.service().composer.enabled, locked, capable, cid.is_some());
    let (None, Some(cid)) = (blocked, cid) else {
        return Err(err(409, blocked.unwrap_or("no_conversation")));
    };
    let declared = req.header("content-length").unwrap_or("");
    let size = if !declared.is_empty() && declared.bytes().all(|b| b.is_ascii_digit()) {
        declared.parse::<i64>().unwrap_or(i64::MAX)
    } else {
        attachments::MAX_BYTES
    };
    if size > attachments::MAX_BYTES {
        // said to be too large: not one byte is read
        return Err(error(413, "attachment_too_large", json!({"max": attachments::MAX_BYTES})));
    }
    // Day-old uploads never sent; strays wait for the reconciler (it lists every folder).
    let _ = attachments::sweep_unsent(&board.db(), &board.locs, None, false);
    let slots = board.ext::<UploadSlots>();
    let stored = async {
        // A slot first, then the body, capped at the size it said it had.
        let _slot = slots.hold(&board.db(), &s.user.id, size)?;
        let db: composer::Db = board.clone();
        attachments::store(&db, &board.locs, Box::pin(body.into_data_stream()), &cid, &launch.id, &s.user.id, req.query_param("name"), size).await
    }
    .await;
    let a = match stored {
        Ok(a) => a,
        Err(StoreError::Attachment(code)) => {
            if code == "attachment_too_large" {
                return Err(error(413, &code, json!({"max": attachments::MAX_BYTES})));
            }
            return Err(err(if code == "not_an_image" { 415 } else { 409 }, &code));
        }
        Err(e) => return Err(e.into()),
    };
    tracing::info!("attachment: user {}, launch {}: {} bytes", s.user.id, launch.id, a.size);
    Ok(json_status(201, json!({"id": a.id, "name": a.name, "size": a.size, "media_type": a.media_type})))
}

/// An attachment and its project (the authorisation target), while its conversation exists.
fn attachment_target(board: &Board, attachment_id: &str) -> ApiResult<(Option<repo::Attachment>, Option<String>)> {
    let conn = board.db();
    let a = repo::get_attachment(&conn, attachment_id)?;
    let c = match &a {
        Some(a) => repo::get_conversation(&conn, &a.conversation_id)?,
        None => None,
    };
    Ok(match (a, c) {
        (Some(a), Some(c)) => (Some(a), Some(c.workspace)),
        _ => (None, None),
    })
}

fn with_headers(mut resp: Response, headers: &[(&str, &str)]) -> Response {
    for (k, v) in headers {
        if let (Ok(n), Ok(v)) = (HeaderName::try_from(*k), HeaderValue::try_from(*v)) {
            resp.headers_mut().insert(n, v);
        }
    }
    resp
}

/// A sent image, to every user who may read its project, while its message is kept; an unsent
/// one only to its uploader. Served so a browser never runs or guesses it.
async fn attachment_get(State(board): State<AppState>, AxPath(attachment_id): AxPath<String>, req: Req) -> ApiResult {
    let s = req.guard(&board, None, false, None)?;
    let (a, project) = attachment_target(&board, &attachment_id)?;
    allowed(&s, Action::BoardRead, project.as_deref())?;
    let a = a.ok_or_else(not_found)?;
    let visible = match &a.message_id {
        Some(mid) => repo::message_exists(&board.db(), mid)?,
        None => a.uploaded_by == s.user.id,
    };
    if !visible {
        return Err(not_found());
    }
    let (locs, a2) = (board.locs.clone(), a.clone());
    let data = tokio::task::spawn_blocking(move || attachments::read(&locs, &a2)).await?.ok_or_else(not_found)?;
    let resp = ([(axum::http::header::CONTENT_TYPE, a.media_type.clone())], data).into_response();
    Ok(with_headers(resp, ATTACHMENT_HEADERS))
}

/// Its uploader removes an upload not sent yet; anything else is not found.
async fn attachment_delete(State(board): State<AppState>, AxPath(attachment_id): AxPath<String>, req: Req) -> ApiResult {
    let s = req.guard(&board, None, true, None)?;
    let (a, project) = attachment_target(&board, &attachment_id)?;
    allowed(&s, Action::SessionType, project.as_deref())?;
    let a = a.ok_or_else(not_found)?;
    if !attachments::delete_upload(&board.db(), &board.locs, &a, &s.user.id)? {
        return Err(not_found());
    }
    Ok(StatusCode::NO_CONTENT.into_response())
}

// --- files named in agent replies (004 US4) ---------------------------------------------------

/// Every answer of the files route carries `files::HEADERS`, errors and partials too.
fn file_answer(r: ApiResult) -> Response {
    let resp = match r {
        Ok(resp) => resp,
        Err(e) => e.into_response(),
    };
    with_headers(resp, files::HEADERS)
}

fn file_target(board: &Board, cid: Option<&str>) -> ApiResult<(Option<Conversation>, Option<String>)> {
    let c = match cid.filter(|c| !c.is_empty()) {
        Some(cid) => repo::get_conversation(&board.db(), cid)?,
        None => None,
    };
    let ws = c.as_ref().map(|c| c.workspace.clone());
    Ok((c, ws))
}

async fn open_named(c: Option<&Conversation>, path: Option<&str>) -> Option<files::Opened> {
    let root = files::conversation_root(c)?;
    let path = path.filter(|p| !p.is_empty())?.to_string();
    tokio::task::spawn_blocking(move || files::open_file(&root, &path, files::PREVIEW_MAX).ok()).await.ok().flatten()
}

/// A file an agent named, inside its conversation's own folder, re-checked on every request:
/// inline only for magic-byte media and plain text, else a download; one Range; a text preview
/// as JSON. Every refusal is the same 404, which never echoes the path.
async fn file_get(State(board): State<AppState>, req: Req) -> Response {
    file_answer(file_get_inner(&board, &req).await)
}

async fn file_get_inner(board: &AppState, req: &Req) -> ApiResult {
    let s = req.guard(board, None, false, None)?;
    let (c, project) = file_target(board, req.query_param("conversation"))?;
    allowed(&s, Action::BoardRead, project.as_deref())?;
    let (want_preview, download) = (req.query_param("preview") == Some("1"), req.query_param("download") == Some("1"));
    let has_v = req.query.contains_key("v");
    let version = req.query_param("v").and_then(wb::parse_token);
    if (want_preview && download) || (has_v && version.is_none()) {
        return Err(err(400, "bad_request"));
    }
    let opened = open_named(c.as_ref(), req.query_param("path")).await.ok_or_else(not_found)?;
    // 007 W9.8: the version the board shows, checked on the very descriptor served.
    if let Some(v) = version
        && !wb::matches(&opened.fd, v)
    {
        return Err(err(409, "stale_version"));
    }
    if want_preview {
        if opened.kind != "text" {
            return Err(err(409, "not_previewable"));
        }
        let shown = tokio::task::spawn_blocking(move || files::preview(opened)).await?;
        return match shown {
            Err(_) => Err(not_found()), // looks like credentials: the one refusal (SC-003)
            Ok(None) => Err(err(409, "not_previewable")),
            Ok(Some(v)) => Ok(ok_json(v)),
        };
    }
    let size = opened.size;
    let span = match files::byte_range(req.header("range"), size) {
        Ok(span) => span,
        Err(_) => return Err(err(416, "range_not_satisfiable").header("Content-Range", &format!("bytes */{size}"))),
    };
    let inline = opened.media.is_some() && files::INLINE.contains(&opened.kind);
    let (start, end) = span.unwrap_or((0, size - 1));
    let length = (end - start + 1).max(0);
    let media = if inline { opened.media.unwrap_or("application/octet-stream") } else { "application/octet-stream" };
    let disposition = files::disposition(inline && !download, opened.name());
    let mut resp = Body::from_stream(files::chunks(opened.fd, start.max(0) as u64, length as u64)).into_response();
    *resp.status_mut() = if span.is_some() { StatusCode::PARTIAL_CONTENT } else { StatusCode::OK };
    let mut headers: Vec<(&str, String)> = vec![
        ("Content-Type", media.to_string()),
        ("Content-Disposition", disposition),
        ("Accept-Ranges", "bytes".into()),
        ("Content-Length", length.to_string()),
    ];
    if span.is_some() {
        headers.push(("Content-Range", format!("bytes {start}-{end}/{size}")));
    }
    let pairs: Vec<(&str, &str)> = headers.iter().map(|(k, v)| (*k, v.as_str())).collect();
    Ok(with_headers(resp, &pairs))
}

/// Open on this computer (P5.2, P5.3): only when the owner turned it on and the raw peer is
/// loopback and no trusted proxy; only inline-safe kinds; a fixed argv, no shell.
async fn file_open(State(board): State<AppState>, req: Req, body: Bytes) -> ApiResult {
    let s = req.guard(&board, None, true, None)?;
    let body = json_object(&body);
    let cid = body.as_ref().and_then(|b| b.get("conversation")).and_then(Value::as_str);
    let (c, project) = file_target(&board, cid)?;
    allowed(&s, Action::SessionType, project.as_deref())?;
    if !req.opens_locally(&board) {
        return Err(err(403, "not_local"));
    }
    let body = body.ok_or_else(|| err(400, "bad_request"))?;
    let version = body.get("v").and_then(Value::as_str).and_then(wb::parse_token);
    if body.contains_key("v") && version.is_none() {
        return Err(err(400, "bad_request"));
    }
    let opened = open_named(c.as_ref(), body.get("path").and_then(Value::as_str)).await.ok_or_else(not_found)?;
    if let Some(v) = version
        && !wb::matches(&opened.fd, v)
    {
        return Err(err(409, "stale_version")); // changed since it was shown: not opened
    }
    if !files::openable(&opened) {
        return Err(err(409, "not_openable")); // an inline kind under a name of that kind (P5.3)
    }
    let real = files::real_path(&opened);
    drop(opened);
    let real = real.ok_or_else(not_found)?;
    let launched = tokio::task::spawn_blocking(move || files::launch(&real)).await?;
    if launched.is_err() {
        return Err(err(502, "open_failed"));
    }
    json_202(json!({"outcome": "opened"}))
}

// --- 007 US1: Files and notes -----------------------------------------------------------------

/// A workbench route's conversation, once `action` is authorised on its project and its `tool`
/// is on there; 404 before anything else when the tool is off (SC-002).
fn workbench(board: &Board, s: &Session, conversation_id: &str, action: Action, tool: &str) -> ApiResult<Conversation> {
    let c = repo::get_conversation(&board.db(), conversation_id)?;
    allowed(s, action, c.as_ref().map(|c| c.workspace.as_str()))?;
    match c {
        Some(c) if tool_on(board.workspace(Some(&c.workspace)).as_ref(), tool) => Ok(c),
        _ => Err(not_found()),
    }
}

fn note_target(board: &Board, s: &Session, note_id: &str) -> ApiResult<repo::FileNote> {
    let note = repo::get_file_note(&board.db(), note_id)?;
    workbench(board, s, note.as_ref().map_or("", |n| n.conversation_id.as_str()), Action::FileNote, "notes")?;
    note.ok_or_else(not_found)
}

fn own_version(board: &Board, c: &Conversation, version_id: Option<&Value>) -> ApiResult<Option<repo::FileVersion>> {
    let Some(vid) = version_id.and_then(Value::as_str) else { return Ok(None) };
    Ok(repo::get_file_version(&board.db(), vid)?.filter(|v| v.conversation_id == c.id))
}

async fn note_body(body: Body) -> ApiResult<Map<String, Value>> {
    match app::capped_json(body, wb::NOTE_BODY_MAX).await {
        Err(_) => Err(error(413, "note_too_long", json!({"max": wb::NOTE_MAX}))),
        Ok(None) => Err(err(400, "bad_request")),
        Ok(Some(b)) => Ok(b),
    }
}

async fn still_present(c: &Conversation, v: &repo::FileVersion) -> ApiResult<bool> {
    let (root, rel) = (files::conversation_root(Some(c)), v.rel.clone());
    let seen = tokio::task::spawn_blocking(move || wb::stat_files(root.as_deref(), &[rel])).await?;
    Ok(seen.get(&v.rel).copied().flatten().is_some_and(|n| (n.mtime_ns, n.size) == (v.mtime_ns, v.size)))
}

/// Every file the conversation's replies named, by path, with the versions seen, newest first;
/// only the one the file matches now is `present` (W2, W9.7).
async fn workbench_files_list(State(board): State<AppState>, AxPath(cid): AxPath<String>, req: Req) -> ApiResult {
    let s = req.guard(&board, None, false, None)?;
    let c = workbench(&board, &s, &cid, Action::BoardRead, "files")?;
    let groups = wb::grouped(&repo::file_versions(&board.db(), &c.id, None)?);
    let listed: Vec<Vec<repo::FileVersion>> = groups.iter().take(wb::MAX_LISTED).cloned().collect();
    let rels: Vec<String> = listed.iter().map(|g| g[0].rel.clone()).collect();
    let root = files::conversation_root(Some(&c));
    let seen = tokio::task::spawn_blocking(move || wb::stat_files(root.as_deref(), &rels)).await?;
    let marks = repo::file_marks(&board.db(), &c.id)?;
    let out = wb::files_json(&listed, &seen, &marks, &s.user.id, &names(&board)?);
    // `at`: the service's time of this look, so the board says when it checked.
    let at = Utc::now().format("%Y-%m-%dT%H:%M:%S+00:00").to_string();
    Ok(ok_json(json!({"files": out, "more": groups.len() > listed.len(), "at": at})))
}

async fn workbench_notes_list(State(board): State<AppState>, AxPath(cid): AxPath<String>, req: Req) -> ApiResult {
    let s = req.guard(&board, None, false, None)?;
    let c = workbench(&board, &s, &cid, Action::BoardRead, "notes")?;
    let rel = req.query_param("rel").filter(|v| !v.is_empty());
    let version = req.query_param("version").filter(|v| !v.is_empty());
    let notes = repo::file_notes(&board.db(), &c.id, rel, version)?;
    let n = names(&board)?;
    Ok(ok_json(json!({"notes": notes.iter().map(|x| wb::note_json(x, &s.user.id, &n)).collect::<Vec<_>>()})))
}

/// Pin a note on a version the file still matches (W9.8): kept as typed, never sent until Send.
async fn workbench_note_add(State(board): State<AppState>, AxPath(cid): AxPath<String>, req: Req, body: Body) -> ApiResult {
    let s = req.guard(&board, None, true, None)?;
    let c = workbench(&board, &s, &cid, Action::FileNote, "notes")?;
    let body = note_body(body).await?;
    let where_ = wb::position(&body, false);
    let kind = body.get("kind").and_then(Value::as_str).filter(|k| wb::NOTE_KINDS.contains(k));
    let vid = body.get("version_id").filter(|v| v.is_string());
    let (Some(place), Some(kind), Some(_)) = (where_, kind, vid) else { return Err(err(400, "bad_request")) };
    if let Some(problem) = wb::note_problem(body.get("text")) {
        return Err(error(400, problem, json!({"max": wb::NOTE_MAX})));
    }
    let text = body.get("text").and_then(Value::as_str).unwrap_or("");
    let v = own_version(&board, &c, vid)?.ok_or_else(not_found)?;
    if !still_present(&c, &v).await? {
        return Err(err(409, "stale_version"));
    }
    let added = repo::add_file_note(
        &board.db(),
        &repo::NewFileNote {
            version_id: &v.id,
            kind,
            x_pct: place["x_pct"].as_f64().unwrap_or(0.0),
            y_pct: place["y_pct"].as_f64().unwrap_or(0.0),
            t_ms: place["t_ms"].as_i64(),
            page: place["page"].as_i64(),
            text,
            author: &s.user.id,
            at: None,
        },
    );
    let note = match added {
        Ok(n) => n,
        Err(StoreError::Note(code)) if code == "not_found" => return Err(err(404, &code)),
        Err(StoreError::Note(code)) => return Err(error(409, &code, json!({"max": repo::MAX_UNSENT}))),
        Err(e) => return Err(e.into()),
    };
    Ok(json_status(201, json!({"note": wb::note_json(&note, &s.user.id, &names(&board)?)})))
}

/// Change an unsent note's text or place (its version stays).
async fn workbench_note_edit(State(board): State<AppState>, AxPath(note_id): AxPath<String>, req: Req, body: Body) -> ApiResult {
    let s = req.guard(&board, None, true, None)?;
    let note = note_target(&board, &s, &note_id)?;
    let body = note_body(body).await?;
    let where_ = wb::position(&body, true);
    let mut change = where_.clone().unwrap_or_default();
    if body.contains_key("text") {
        if let Some(problem) = wb::note_problem(body.get("text")) {
            return Err(error(400, problem, json!({"max": wb::NOTE_MAX})));
        }
        change.insert("text".into(), body["text"].clone());
    }
    if where_.is_none() || change.is_empty() || !body.keys().all(|k| change.contains_key(k) || k == "text") {
        return Err(err(400, "bad_request"));
    }
    let opt_int = |k: &str| change.contains_key(k).then(|| change[k].as_i64());
    let fields = repo::NoteFields {
        text: change.get("text").and_then(Value::as_str),
        x_pct: change.get("x_pct").and_then(Value::as_f64),
        y_pct: change.get("y_pct").and_then(Value::as_f64),
        t_ms: opt_int("t_ms"),
        page: opt_int("page"),
    };
    let updated = repo::update_file_note(&board.db(), &note.id, &fields);
    let note = match updated {
        Ok(n) => n,
        Err(StoreError::Note(code)) => return Err(err(if code == "not_found" { 404 } else { 409 }, &code)),
        Err(e) => return Err(e.into()),
    };
    Ok(ok_json(json!({"note": wb::note_json(&note, &s.user.id, &names(&board)?)})))
}

async fn workbench_note_delete(State(board): State<AppState>, AxPath(note_id): AxPath<String>, req: Req) -> ApiResult {
    let s = req.guard(&board, None, true, None)?;
    let note = note_target(&board, &s, &note_id)?;
    match repo::delete_file_note(&board.db(), &note.id) {
        Ok(()) => Ok(StatusCode::NO_CONTENT.into_response()),
        Err(StoreError::Note(code)) => Err(err(if code == "not_found" { 404 } else { 409 }, &code)),
        Err(e) => Err(e.into()),
    }
}

/// Send a version's unsent notes as one message (W3, W9.9, W9.10), through the compose path.
/// The notes are reserved first, given back on any refusal or failure, sent on delivery.
async fn workbench_notes_send(State(board): State<AppState>, AxPath(cid): AxPath<String>, req: Req, body: Body) -> ApiResult {
    let s = req.guard(&board, None, true, None)?;
    let c = workbench(&board, &s, &cid, Action::SessionType, "notes")?;
    let body = note_body(body).await?;
    if !body.get("version_id").is_some_and(Value::is_string) {
        return Err(err(400, "bad_request"));
    }
    let v = own_version(&board, &c, body.get("version_id"))?.ok_or_else(not_found)?;
    let live = conversation_launch(&board, &c.id)?;
    let launch = live_launch(&board, &live)?.ok_or_else(|| err(409, "not_running"))?;
    let notes = repo::reserve_file_notes(&board.db(), &c.id, &v.id)?;
    if notes.is_empty() {
        return Err(err(409, "no_notes"));
    }
    let ids: Vec<String> = notes.iter().map(|n| n.id.clone()).collect();
    let release = |board: &Board, ids: &[String]| {
        let _ = repo::release_file_notes(&board.db(), ids);
    };
    let prepared = (|| -> ApiResult<String> {
        let versions = repo::file_versions(&board.db(), &c.id, Some(&v.rel))?;
        let (n, _of) = wb::numbered(&versions).get(&v.id).copied().unwrap_or((1, 1));
        let text = wb::wire(&v.rel, n, v.mtime_ns, &notes);
        if text.chars().count() > MAX_CHARS {
            let fit = wb::fitting(&v.rel, n, v.mtime_ns, &notes, MAX_CHARS);
            return Err(error(400, "notes_too_long", json!({"fit": fit, "max": MAX_CHARS})));
        }
        Ok(text)
    })();
    let text = match prepared {
        Ok(t) => t,
        Err(e) => {
            release(&board, &ids);
            return Err(e);
        }
    };
    let kept = sent_record(&board, &s, &launch, &text, &[]);
    let sent_ids = ids.clone();
    let record: Record = Box::new(move |conn: &Connection| {
        let mid = kept(conn)?;
        repo::mark_file_notes_sent(conn, &sent_ids, None)?; // with the message, all or nothing
        Ok(mid)
    });
    // 007 review P2: a request that goes away never cancels a delivery under way: typing and
    // recording finish in a task of their own; the route waits for it.
    let (b, cid2) = (board.clone(), c.id.clone());
    let task = tokio::spawn(async move {
        let answer = send_message(b.clone(), s.clone(), launch, text, vec![], record, Some(cid2.clone())).await;
        match answer {
            Err(e) => {
                release(&b, &ids); // not delivered: confirmed, so given back
                Err(e)
            }
            Ok(_) => {
                // The session has the text even if keeping it failed (`delivered` logs that).
                let _ = repo::mark_file_notes_sent(&b.db(), &ids, None);
                tracing::info!("notes sent: user {}, conversation {}: {}", s.user.id, cid2, ids.len());
                json_202(json!({"outcome": "delivered", "sent": ids.len()}))
            }
        }
    });
    match task.await {
        Ok(r) => r,
        Err(e) => {
            tracing::error!("notes send failed: {e}");
            Err(err(500, "internal"))
        }
    }
}

/// Approved, Needs changes, or none, on one version: recorded and shown, never sent.
async fn workbench_mark(State(board): State<AppState>, AxPath(cid): AxPath<String>, req: Req, body: Body) -> ApiResult {
    let s = req.guard(&board, None, true, None)?;
    let c = workbench(&board, &s, &cid, Action::FileNote, "notes")?;
    let body = note_body(body).await?;
    let vid = body.get("version_id").and_then(Value::as_str);
    let mark = match body.get("mark") {
        Some(Value::Null) => Some(None),
        Some(Value::String(m)) if wb::MARKS.contains(&m.as_str()) => Some(Some(m.as_str())),
        _ => None,
    };
    let (Some(vid), Some(mark)) = (vid, mark) else { return Err(err(400, "bad_request")) };
    let done = match repo::set_mark(&board.db(), &c.id, vid, mark, &s.user.id) {
        Ok(d) => d,
        Err(StoreError::Note(_)) => return Err(not_found()),
        Err(e) => return Err(e.into()),
    };
    Ok(ok_json(json!({"mark": wb::mark_json(done.as_ref(), &s.user.id, &names(&board)?)})))
}

// --- conversations: rename, archive, pin, clear, timeline -------------------------------------

async fn conversation_patch(State(board): State<AppState>, AxPath(cid): AxPath<String>, req: Req, body: Bytes) -> ApiResult {
    // Signed in, with the CSRF header, before the body is read; then every change asked for is
    // authorised (akhiq review W6).
    let s = req.guard(&board, None, true, None)?;
    let body = json_object(&body);
    let mut wanted: Vec<Action> = Vec::new();
    if let Some(b) = &body {
        if b.contains_key("title") {
            wanted.push(Action::ConversationRename);
        }
        if b.contains_key("archived") {
            wanted.push(Action::ConversationArchive);
        }
    }
    if wanted.is_empty() {
        wanted.push(Action::ConversationRename);
    }
    if !wanted.iter().all(|a| authorize(&s.user, *a, None)) {
        return Err(err(403, "forbidden"));
    }
    let body = body.filter(|b| b.contains_key("title") || b.contains_key("archived")).ok_or_else(|| err(400, "bad_request"))?;
    if repo::get_conversation(&board.db(), &cid)?.is_none() {
        return Err(not_found());
    }
    // Validate everything first, then apply it all or nothing (Codex G006-7).
    let title = body.get("title");
    if title.is_some() && title.and_then(Value::as_str).is_none_or(|t| text_problem(t).is_some()) {
        return Err(err(400, "bad_title"));
    }
    let archived = match body.get("archived") {
        None | Some(Value::Null) => None,
        Some(Value::Bool(b)) => Some(*b),
        Some(_) => return Err(err(400, "bad_request")),
    };
    let applied = {
        let conn = board.db();
        repo::transaction(&conn, || {
            if let Some(t) = title.and_then(Value::as_str) {
                repo::rename_conversation(&conn, &cid, t)?;
                let detail = json!({"title_length": t.trim().chars().count()});
                repo::add_lifecycle_event(&conn, &cid, "renamed", "board", Some(&s.user.id), Some(&detail), None)?;
            }
            if let Some(a) = archived {
                if a { repo::archive_conversation(&conn, &cid)? } else { repo::unarchive_conversation(&conn, &cid)? }
                repo::add_lifecycle_event(&conn, &cid, if a { "archived" } else { "unarchived" }, "board", Some(&s.user.id), None, None)?;
            }
            Ok(())
        })
    };
    if let Err(e) = applied {
        if e.is_conversation_error() {
            let code = e.code().unwrap_or("").to_string();
            let code = if code == "conversation_running" { "running".to_string() } else { code };
            return Err(err(if code == "running" { 409 } else { 400 }, &code));
        }
        return Err(e.into());
    }
    live::push_conversation(&board, &cid).await;
    Ok(ok_json(json!({"conversation": item(&board, &s, &cid)?})))
}

async fn pin_route(board: &AppState, req: &Req, cid: &str, pin: bool) -> ApiResult {
    let s = req.guard(board, Some(Action::ConversationPin), true, None)?;
    {
        let conn = board.db();
        if repo::get_conversation(&conn, cid)?.is_none() {
            return Err(not_found());
        }
        if pin { repo::pin_conversation(&conn, &s.user.id, cid)? } else { repo::unpin_conversation(&conn, &s.user.id, cid)? }
    }
    live::push_conversation(board, cid).await;
    Ok(ok_json(json!({"conversation": item(board, &s, cid)?})))
}

async fn conversation_pin(State(board): State<AppState>, AxPath(cid): AxPath<String>, req: Req) -> ApiResult {
    pin_route(&board, &req, &cid, true).await
}
async fn conversation_unpin(State(board): State<AppState>, AxPath(cid): AxPath<String>, req: Req) -> ApiResult {
    pin_route(&board, &req, &cid, false).await
}

async fn conversation_clear(State(board): State<AppState>, AxPath(cid): AxPath<String>, req: Req) -> ApiResult {
    let s = req.guard(&board, Some(Action::ConversationClear), true, None)?;
    if repo::get_conversation(&board.db(), &cid)?.is_none() {
        return Err(not_found());
    }
    let removed = clear_record(&board, &cid).await?;
    repo::add_lifecycle_event(&board.db(), &cid, "cleared", "board", Some(&s.user.id), None, None)?;
    live::push_conversation(&board, &cid).await;
    broadcast(&board).await;
    Ok(ok_json(json!({"removed": removed, "conversation": item(&board, &s, &cid)?})))
}

async fn conversation_timeline(State(board): State<AppState>, AxPath(cid): AxPath<String>, req: Req) -> ApiResult {
    req.guard(&board, Some(Action::BoardRead), false, None)?;
    let conn = board.db();
    if repo::get_conversation(&conn, &cid)?.is_none() {
        return Err(not_found());
    }
    let mut events = repo::conversation_timeline(&conn, &cid)?;
    let names = auth::display_names(&conn)?;
    for ev in &mut events {
        if let Some(obj) = ev.as_object_mut()
            && let Some(uid) = obj.remove("user_id")
        {
            // 006: who locked or unlocked it, by display name
            let key = match &uid {
                Value::String(s) => s.clone(),
                other => other.to_string(),
            };
            let (name, removed) = names.get(&key).map_or((Value::Null, false), |(n, r)| (json!(n), *r));
            obj.insert("user".into(), name);
            obj.insert("user_removed".into(), json!(removed));
        }
    }
    Ok(ok_json(json!({"events": events})))
}

// --- conversations (002 US1) ------------------------------------------------------------------

async fn conversations_list(State(board): State<AppState>, AxPath(project): AxPath<String>, req: Req) -> ApiResult {
    let s = req.guard(&board, Some(Action::BoardRead), false, None)?;
    let ws = live::project_config(&board, &project);
    let truthy = |k: &str| matches!(req.query_param(k), Some("1") | Some("true"));
    let removed = truthy("removed") && cfg::slug_re().is_match(&project) && repo::removed_project(&board.db(), &project)?.is_some();
    if ws.is_none() && !removed {
        return Err(not_found()); // 012 FR-024: a removed project's records stay readable
    }
    let limit = match req.query_param("limit") {
        None => repo::LIST_PAGE,
        Some(l) => l.trim().parse::<i64>().map_err(|_| err(400, "bad_request"))?.clamp(1, repo::LIST_PAGE),
    };
    let states: Vec<String> = req.query_param("state").unwrap_or("").split(',').filter(|x| !x.is_empty()).map(String::from).collect();
    let outcome = req.query_param("outcome").filter(|o| !o.is_empty());
    if outcome.is_some_and(|o| !repo::OUTCOMES.contains(&o)) {
        return Err(err(400, "bad_request"));
    }
    let q = repo::ConversationQuery {
        member: req.query_param("member").filter(|m| !m.is_empty()),
        lead_only: truthy("lead"),
        states: (!states.is_empty()).then_some(states.as_slice()),
        include_archived: truthy("archived") || states.iter().any(|s| s == "archived"),
        cursor: req.query_param("cursor").filter(|c| !c.is_empty()),
        limit: Some(limit),
        viewer_id: Some(&s.user.id),
        outcome,
    };
    let page = match repo::list_conversations(&board.db(), &[project.as_str()], &q) {
        Ok(p) => p,
        Err(StoreError::Value(_)) | Err(StoreError::BadCursor) => return Err(err(400, "bad_cursor")),
        Err(e) => return Err(e.into()),
    };
    let (pins, names) = {
        let conn = board.db();
        (repo::pinned_conversations(&conn, &s.user.id)?, auth::display_names(&conn)?)
    };
    let conn = board.db();
    let items = page.items.iter().map(|c| live::conversation_json(&board, &conn, c, &pins, ws.as_ref(), Some(&names))).collect::<Result<Vec<_>, _>>()?;
    Ok(ok_json(json!({"items": items, "next_cursor": page.next_cursor})))
}

/// Overview's latest replies across the projects named by `project`: the newest REPLIES_SHOWN,
/// each with its conversation, cut to a line's worth.
async fn recent_replies(State(board): State<AppState>, req: Req, RawQuery(raw): RawQuery) -> ApiResult {
    let s = req.guard(&board, Some(Action::BoardRead), false, None)?;
    let mut projects: Vec<String> = Vec::new();
    for (k, v) in app::form_pairs(raw.as_deref().unwrap_or("")) {
        if k == "project" && !projects.contains(&v) {
            projects.push(v);
        }
    }
    let mut found: Vec<(String, repo::RoomMessage, Workspace)> = Vec::new();
    for project in projects.into_iter().take(app::REPLY_PROJECTS_MAX) {
        // From a query a name could hold a "/": only a project's name becomes a file name.
        let ws = if cfg::slug_re().is_match(&project) { live::project_config(&board, &project) } else { None };
        if let Some(ws) = ws {
            let max_age = live::history(&board, &project).max_age_days;
            for (cid, m) in repo::recent_replies(&board.db(), &project, app::REPLIES_SHOWN as i64, max_age)? {
                found.push((cid, m, ws.clone()));
            }
        }
    }
    found.sort_by(|a, b| b.1.created_at.cmp(&a.1.created_at));
    let conn = board.db();
    let pins = repo::pinned_conversations(&conn, &s.user.id)?;
    let names = auth::display_names(&conn)?;
    let mut items = Vec::new();
    for (cid, m, ws) in found.into_iter().take(app::REPLIES_SHOWN) {
        if let Some(c) = repo::get_conversation(&conn, &cid)? {
            let mut shown = live::conversation_json(&board, &conn, &c, &pins, Some(&ws), Some(&names))?;
            let text: String = tickets_mod::without_title_line(&m.text).chars().take(app::REPLY_CHARS).collect();
            if let Some(obj) = shown.as_object_mut() {
                obj.insert("reply".into(), json!({"text": text, "at": m.created_at}));
            }
            items.push(shown);
        }
    }
    Ok(ok_json(json!({"items": items})))
}

async fn conversation_get(State(board): State<AppState>, AxPath(cid): AxPath<String>, req: Req) -> ApiResult {
    let s = req.guard(&board, Some(Action::BoardRead), false, None)?;
    let c = repo::get_conversation(&board.db(), &cid)?.ok_or_else(not_found)?;
    let limits = live::history(&board, &c.workspace);
    let before = req.query_param("before").filter(|b| !b.is_empty());
    let page = match repo::conversation_messages(&board.db(), &c.id, before, 200, limits.max_age_days, limits.max_messages) {
        Ok(p) => p,
        Err(StoreError::Value(_)) | Err(StoreError::BadCursor) => return Err(err(400, "bad_cursor")),
        Err(e) => return Err(e.into()),
    };
    let c = repo::get_conversation(&board.db(), &c.id)?.unwrap_or(c); // retention may have just marked it
    live::refresh_plan(&board, &c.id).await;
    let found = live::found_files(&page.messages, files::conversation_root(Some(&c))).await;
    wb::record_found(&board.db(), &c.id, found.iter().map(|(k, v)| (k.as_str(), v.as_slice())))?; // 007 W9.7: served, so seen
    let conn = board.db();
    let pins = repo::pinned_conversations(&conn, &s.user.id)?;
    let names = auth::display_names(&conn)?;
    let ws = live::project_config(&board, &c.workspace);
    let reviews: Vec<Value> = repo::reviews(&conn, &c.id)?.iter().map(|r| live::review_json(r, &s.user, &names)).collect();
    Ok(ok_json(json!({
        "conversation": live::conversation_json(&board, &conn, &c, &pins, ws.as_ref(), Some(&names))?,
        "record": {
            "messages": live::messages_json(&conn, &page.messages, &s.user, &names, &found)?,
            "before": page.before,
        },
        "plan": live::plan_json(&board, &conn, &c.id, &names)?,
        "reviews": reviews,
    })))
}

// --- launches (run on a worker with their own connection) -------------------------------------

/// Python `_REFUSAL_STATUS`: a launch refusal's HTTP status (409 when unlisted).
pub fn refusal_status(code: &str) -> u16 {
    match code {
        "board_start_disabled" => 403,
        "not_found" | "unknown_member" => 404,
        "bad_worktree" => 400,
        "holder_changed" => 409,
        "tmux_failed" | "claude_missing" | "resetting" => 503,
        _ => 409,
    }
}

pub fn refusal_params(board: &Board, code: &str, raw: &Map<String, Value>) -> Map<String, Value> {
    let mut params = raw.clone();
    if code == "folder_held"
        && let Some(cid) = raw.get("conversation").and_then(Value::as_str)
    {
        let holder = repo::get_conversation(&board.db(), cid).ok().flatten();
        // Its title too, so the board can say which conversation holds the folder.
        params = Map::new();
        params.insert("conversation".into(), json!(cid));
        params.insert("project".into(), json!(holder.as_ref().map(|h| h.workspace.clone())));
        params.insert("title".into(), json!(holder.as_ref().map(|h| h.title.clone())));
    }
    params.remove("folder"); // a path is not needed to explain the refusal
    if (code == "folder_held" || code == "busy_elsewhere")
        && let Some(Value::Array(holders)) = raw.get("holders")
    {
        let shown: Vec<Value> = holders.iter().map(|h| holder_json(board, &h.as_str().map_or_else(|| h.to_string(), String::from))).collect();
        params.insert("holders".into(), Value::Array(shown));
    }
    params
}

/// One conversation holding a folder or an agent (011): its ticket reference and title.
fn holder_json(board: &Board, cid: &str) -> Value {
    let c = repo::get_conversation(&board.db(), cid).ok().flatten();
    let t = c.as_ref().and_then(|c| c.ticket_id.as_deref()).and_then(|tid| repo::get_ticket(&board.db(), tid).ok().flatten());
    let ws = c.as_ref().and_then(|c| live::project_config(board, &c.workspace));
    let r#ref = match (&c, &t, &ws) {
        (Some(c), Some(t), Some(ws)) => Some(tickets_mod::thread_id(&ws.ticket_prefix(), t.number, &c.thread_ref)),
        _ => None,
    };
    json!({"conversation": cid, "ref": r#ref, "title": c.as_ref().map(|c| c.title.clone()), "project": c.as_ref().map(|c| c.workspace.clone())})
}

/// A launch refusal as the board reads it (shared with the project start/stop routes).
pub fn refused(board: &Board, exc: &LaunchRefusedError) -> ApiError {
    error(refusal_status(&exc.code), &exc.code, Value::Object(refusal_params(board, &exc.code, &exc.params)))
}

/// A launch entry point on a worker thread with its own connection: tmux and the per-member
/// launch lock never block the service (002 research R5). A refusal comes back as `Err`.
async fn launch_action<T: Send + 'static>(
    board: &AppState,
    f: impl FnOnce(&Locations, &Connection) -> conversation::Result<T> + Send + 'static,
) -> ApiResult<Result<T, LaunchRefusedError>> {
    let locs = board.locs.clone();
    let done = tokio::task::spawn_blocking(move || -> conversation::Result<T> {
        let conn = db::connect(&locs.database())?;
        f(&locs, &conn)
    })
    .await?;
    match done {
        Ok(t) => Ok(Ok(t)),
        Err(LaunchError::Refused(r)) => Ok(Err(r)),
        Err(e) => {
            tracing::error!("launch failed: {e}");
            Err(err(500, "internal"))
        }
    }
}

fn board_opts(user_id: &str) -> Opts {
    Opts { origin: "board".into(), user_id: Some(user_id.to_string()), ..Default::default() }
}

async fn switch_member(board: &AppState, ws: &Workspace, member: &str, keep_ticket: Option<String>, user_id: &str) -> ApiResult<Result<(), LaunchRefusedError>> {
    let (ws, member, uid) = (ws.clone(), member.to_string(), user_id.to_string());
    launch_action(board, move |locs, conn| {
        conversation::switch_away(locs, conn, &ws, Some(&member), keep_ticket.as_deref(), "board", Some(&uid)).map(|_| ())
    })
    .await
}

fn outcome_json(board: &Board, o: &MemberOutcome) -> Value {
    let mut out = json!({"member": o.member, "outcome": o.outcome});
    if let Some(c) = &o.conversation {
        out["conversation"] = json!(c);
    }
    if let Some(code) = &o.code {
        out["code"] = json!(code);
        out["params"] = Value::Object(refusal_params(board, code, &o.params));
    }
    out
}

async fn conversation_start(State(board): State<AppState>, AxPath(project): AxPath<String>, req: Req, body: Bytes) -> ApiResult {
    detached(async move {
        let s = req.guard(&board, Some(Action::ConversationStart), true, None)?;
        let ws = live::project_config(&board, &project).ok_or_else(not_found)?;
        let body = json_object(&body).ok_or_else(|| err(400, "bad_request"))?;
        let member = body.get("member").and_then(Value::as_str).map(String::from);
        let lead = body.get("lead") == Some(&Value::Bool(true));
        let mode = body.get("mode").cloned().unwrap_or(json!("normal"));
        let mode = mode.as_str().filter(|m| *m == "normal" || *m == "plan").ok_or_else(|| err(400, "bad_request"))?.to_string();
        if lead == member.is_some() {
            return Err(err(400, "bad_request")); // exactly one of member / lead; no other mode (IV)
        }
        let named: Vec<String> = match body.get("with") {
            None => vec![],
            Some(Value::Array(items)) => items.iter().map(|v| v.as_str().map(String::from)).collect::<Option<_>>().ok_or_else(|| err(400, "bad_request"))?,
            Some(_) => return Err(err(400, "bad_request")),
        };
        if !named.is_empty() && !(lead && mode == "plan") {
            return Err(err(400, "with_needs_lead_plan")); // FR-041: members join a lead plan only
        }
        let preset = match body.get("preset") {
            None | Some(Value::Null) => None,
            Some(Value::String(p)) if !body.contains_key("mode") && named.is_empty() => Some(p.clone()),
            Some(_) => return Err(err(400, "bad_request")), // a preset brings its own mode (W3)
        };
        let remote = launch_remote_control(&body)?; // this launch only; None follows the settings
        if remote.is_some() && !named.is_empty() {
            return Err(err(400, "bad_request"));
        }
        if !ws.board.start_conversations {
            return Err(err(403, "board_start_disabled")); // before any probe (FR-018)
        }
        let flag = |k: &str| match body.get(k) {
            None => Some(false),
            Some(Value::Bool(b)) => Some(*b),
            Some(_) => None,
        };
        let (Some(alongside), Some(switch)) = (flag("alongside"), flag("switch")) else { return Err(err(400, "bad_request")) };
        if alongside && switch {
            return Err(err(400, "bad_request"));
        }
        if switch
            && !lead
            && let Some(m) = &member
        {
            // Stop it where it runs (records kept), then start it here, all on the service.
            if !authorize(&s.user, Action::ConversationStop, Some(&ws.name)) {
                return Err(err(403, "forbidden"));
            }
            if let Err(r) = switch_member(&board, &ws, m, None, &s.user.id).await? {
                return Err(refused(&board, &r));
            }
        }
        let target = if lead { None } else { member.as_deref().and_then(|m| ws.member(m)).cloned() };
        let mut warning: Option<&str> = None;
        if let Some(t) = &target {
            // optional, never blocking (R15): a session we did not start?
            let q = repo::ConversationQuery { member: Some(&t.name), limit: Some(repo::LIST_PAGE), ..Default::default() };
            let known: HashSet<String> = repo::list_conversations(&board.db(), &[ws.name.as_str()], &q)?.items.into_iter().filter_map(|c| c.claude_session_id).collect();
            let (path, version) = (t.path.clone(), board.claude_version());
            let busy = tokio::task::spawn_blocking(move || agents_probe::others_working(&path, version.as_deref(), &known)).await?;
            warning = (busy == Some(true)).then_some("another_session_here");
        }
        let worktree = body.get("worktree").filter(|v| !v.is_null());
        let worktree = match worktree {
            None => None,
            Some(w) => {
                let Some(w) = w.as_str().filter(|_| !lead && named.is_empty()) else { return Err(err(400, "bad_request")) };
                let member_name = member.clone().unwrap_or_default();
                let t = target.as_ref().ok_or_else(|| error(404, "unknown_member", json!({"member": member_name})))?;
                if !t.worktrees {
                    return Err(error(409, "worktrees_not_enabled", json!({"member": member_name})));
                }
                if !cfg::slug_re().is_match(w) {
                    return Err(error(400, "bad_worktree", json!({"worktree": w})));
                }
                let copy = conversation::copy_folder(&paths::resolve_path(&t.path), w);
                if !copy.exists() && body.get("confirm") != Some(&Value::Bool(true)) {
                    // FR-071: before the first start, say where Claude Code will create the copy.
                    return Ok(json_status(409, json!({"notice": "worktree_created_inside_member", "path": copy.to_string_lossy()})));
                }
                Some(w.to_string())
            }
        };
        let uid = s.user.id.clone();
        let (started, outcomes) = if !named.is_empty() {
            let (ws2, named2) = (ws.clone(), named.clone());
            match launch_action(&board, move |locs, conn| conversation::start_lead_plan(locs, conn, &ws2, &named2, "board", Some(&uid))).await? {
                Ok(v) => v,
                Err(r) => return Err(refused(&board, &r)),
            }
        } else {
            let opts = StartOpts {
                member: if lead { None } else { member.clone() },
                mode: mode.clone(),
                origin: "board".into(),
                user_id: Some(uid),
                preset,
                worktree,
                remote_control: remote,
                alongside,
                ..Default::default()
            };
            let ws2 = ws.clone();
            match launch_action(&board, move |locs, conn| conversation::start(locs, conn, &ws2, &opts)).await? {
                Ok(st) => (st, vec![]),
                Err(r) => return Err(refused(&board, &r)),
            }
        };
        broadcast(&board).await;
        let mut out = json!({"conversation": item(&board, &s, &started.conversation_id)?, "warning": warning});
        if !named.is_empty() {
            out["members"] = Value::Array(outcomes.iter().map(|o| outcome_json(&board, o)).collect());
        }
        json_202(out)
    })
    .await
}

fn owned(board: &Board, cid: &str) -> ApiResult<Option<(Conversation, Workspace)>> {
    let Some(c) = repo::get_conversation(&board.db(), cid)? else { return Ok(None) };
    Ok(live::project_config(board, &c.workspace).map(|ws| (c, ws)))
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Act {
    Resume,
    Branch,
    Related,
}

async fn act(board: &AppState, req: &Req, cid: &str, action: Action, which: Act, body: &[u8]) -> ApiResult {
    let s = req.guard(board, Some(action), true, None)?;
    let (c, ws) = owned(board, cid)?.ok_or_else(not_found)?;
    let body = optional_body(body);
    let b = body.clone().unwrap_or_default();
    if b.get("worktree").is_some_and(|w| !w.is_null()) {
        // A branch runs where its origin ran (research F9, S5).
        return Err(err(400, "bad_request"));
    }
    let mut opts = board_opts(&s.user.id);
    opts.remote_control = launch_remote_control(&b)?; // a one-off choice for this launch (D-27)
    if matches!(which, Act::Resume | Act::Branch) && b.get("confirm_unknown") == Some(&Value::Bool(true)) {
        opts.allow_unknown = true; // the user chose to try although it is unknown
    }
    let flag = |k: &str| match b.get(k) {
        None => Some(false),
        Some(Value::Bool(v)) => Some(*v),
        Some(_) => None,
    };
    let (Some(alongside), Some(switch)) = (flag("alongside"), flag("switch")) else { return Err(err(400, "bad_request")) };
    if alongside && switch {
        return Err(err(400, "bad_request"));
    }
    opts.alongside = alongside;
    if switch && let Some(member) = &c.member {
        // Resume keeps its ticket; a branch or a related conversation is a new one.
        if !authorize(&s.user, Action::ConversationStop, Some(&ws.name)) {
            return Err(err(403, "forbidden"));
        }
        let keep = if which == Act::Resume { c.ticket_id.clone() } else { None };
        if let Err(r) = switch_member(board, &ws, member, keep, &s.user.id).await? {
            return Err(refused(board, &r));
        }
    }
    if which == Act::Related {
        // carries nothing but the link: the mode asked for (W2)
        let mode = b.get("mode").cloned().unwrap_or(json!("normal"));
        let mode = mode.as_str().filter(|m| *m == "normal" || *m == "plan").ok_or_else(|| err(400, "bad_request"))?;
        opts.mode = mode.to_string();
    }
    let (ws2, cid2) = (ws.clone(), cid.to_string());
    let started = launch_action(board, move |locs, conn| match which {
        Act::Resume => conversation::resume(locs, conn, &ws2, &cid2, &opts),
        Act::Branch => conversation::branch(locs, conn, &ws2, &cid2, &opts),
        Act::Related => conversation::related(locs, conn, &ws2, &cid2, &opts),
    })
    .await?;
    let started: Started = started.map_err(|r| refused(board, &r))?;
    broadcast(board).await;
    json_202(json!({"conversation": item(board, &s, &started.conversation_id)?}))
}

async fn conversation_resume(State(board): State<AppState>, AxPath(cid): AxPath<String>, req: Req, body: Bytes) -> ApiResult {
    detached(async move {
        act(&board, &req, &cid, Action::ConversationResume, Act::Resume, &body).await
    })
    .await
}
async fn conversation_branch(State(board): State<AppState>, AxPath(cid): AxPath<String>, req: Req, body: Bytes) -> ApiResult {
    detached(async move {
        act(&board, &req, &cid, Action::ConversationBranch, Act::Branch, &body).await
    })
    .await
}
async fn conversation_related(State(board): State<AppState>, AxPath(cid): AxPath<String>, req: Req, body: Bytes) -> ApiResult {
    detached(async move {
        act(&board, &req, &cid, Action::ConversationStart, Act::Related, &body).await
    })
    .await
}

async fn conversation_stop(State(board): State<AppState>, AxPath(cid): AxPath<String>, req: Req) -> ApiResult {
    detached(async move {
        let s = req.guard(&board, Some(Action::ConversationStop), true, None)?;
        let (_c, ws) = owned(&board, &cid)?.ok_or_else(not_found)?;
        let (cid2, uid) = (cid.clone(), s.user.id.clone());
        let stopped = launch_action(&board, move |locs, conn| conversation::stop(conn, &ws, &cid2, "board", Some(&uid), Some(locs))).await?;
        match stopped {
            Ok(true) => {}
            Ok(false) => return Err(err(409, "not_running")),
            Err(r) => return Err(refused(&board, &r)),
        }
        broadcast(&board).await;
        json_202(json!({"conversation": item(&board, &s, &cid)?}))
    })
    .await
}

// --- 006 US4: Restart -------------------------------------------------------------------------

async fn conversation_restart(State(board): State<AppState>, AxPath(cid): AxPath<String>, req: Req, body: Bytes) -> ApiResult {
    detached(async move {
        restart_route(&board, &req, Some(&cid), None, &body).await
    })
    .await
}

/// A card resolves to the conversation its launch works in now.
async fn card_restart(State(board): State<AppState>, AxPath(card_id): AxPath<String>, req: Req, body: Bytes) -> ApiResult {
    detached(async move {
        restart_route(&board, &req, None, Some(&card_id), &body).await
    })
    .await
}

/// Stop and resume, as one lifecycle action, authorised once on the conversation's project,
/// holding the composer's mutexes of the launch running in it and of the conversation from its
/// checks to the relaunch. Never presses a key in the session.
async fn restart_route(board: &AppState, req: &Req, conversation_id: Option<&str>, card_id: Option<&str>, body: &[u8]) -> ApiResult {
    let s = req.guard(board, None, true, None)?;
    let cid = match card_id {
        Some(card) => match live_launch(board, card)? {
            Some(l) => repo::launch_conversation_of(&board.db(), &l.id)?,
            None => None,
        },
        None => conversation_id.map(String::from),
    };
    let found = match &cid {
        Some(c) => owned(board, c)?,
        None => None,
    };
    allowed(&s, Action::ConversationRestart, found.as_ref().map(|f| f.1.name.as_str()))?;
    let (c, ws) = found.ok_or_else(not_found)?;
    let body = optional_body(body).ok_or_else(|| err(400, "bad_request"))?;
    let confirm = match body.get("confirm_unknown") {
        None => false,
        Some(Value::Bool(b)) => *b,
        Some(_) => return Err(err(400, "bad_request")),
    };
    let held = composer::composer(board).holding(running_in(board, &c.id)).await; // always this conversation
    let result = match held {
        Err(_) => Ok(Err(LaunchRefusedError::new("launch_busy"))), // it kept moving
        Ok(held) => {
            let (cid2, uid) = (c.id.clone(), s.user.id.clone());
            let mut opts = board_opts(&uid);
            opts.allow_unknown = confirm;
            let r = launch_action(board, move |locs, conn| conversation::restart(locs, conn, &ws, &cid2, &opts)).await;
            drop(held);
            r
        }
    }?;
    let started = match result {
        Ok(st) => st,
        Err(exc) => {
            broadcast(board).await;
            let status = if exc.code == "not_found" { 404 } else { 409 };
            let params = refusal_params(board, &exc.code, &exc.params); // restart_failed carries a `code`
            return Err(error(status, &exc.code, Value::Object(params)));
        }
    };
    tracing::info!("restart: user {}, conversation {}: launch {}", s.user.id, c.id, started.launch_id);
    broadcast(board).await;
    live::push_conversation(board, &c.id).await;
    json_202(json!({"outcome": "restarted", "card": started.launch_id}))
}

// --- plans (002 US5, FR-042, FR-044) ----------------------------------------------------------

/// Mark one exact final reply or plan document version "Reviewed plan" (FR-042); something no
/// longer kept, or changed since it was shown, is refused.
async fn conversation_review(State(board): State<AppState>, AxPath(cid): AxPath<String>, req: Req, body: Bytes) -> ApiResult {
    let s = req.guard(&board, Some(Action::PlanReview), true, None)?;
    let c = repo::get_conversation(&board.db(), &cid)?.ok_or_else(not_found)?;
    let body = json_object(&body).unwrap_or_default();
    let kind = body.get("target_kind").and_then(Value::as_str).filter(|k| *k == "reply" || *k == "plan_file");
    let r#ref = body.get("target_ref").and_then(Value::as_str).filter(|r| !r.is_empty());
    let (Some(kind), Some(r#ref)) = (kind, r#ref) else { return Err(err(400, "bad_request")) };
    if kind == "reply" {
        let m = repo::conversation_message(&board.db(), &c.id, r#ref)?;
        if m.is_none_or(|m| !(m.author == "lead" || m.author == "agent") || m.missed) {
            return Err(err(409, "stale_target")); // gone, or not a final reply
        }
    } else {
        live::refresh_plan(&board, &c.id).await; // a document changed on disk is no longer this one
        let max_age = live::history(&board, &c.workspace).max_age_days;
        let found = plans::latest(&board.db(), &board.locs, &c.id, max_age)?;
        if found.is_none_or(|f| live::plan_ref(&f.0) != r#ref) {
            return Err(err(409, "stale_target")); // the plan changed since it was shown
        }
    }
    {
        let conn = board.db();
        repo::transaction(&conn, || {
            if repo::mark_reviewed(&conn, &c.id, &s.user.id, kind, r#ref)? {
                let detail = json!({"target": kind});
                repo::add_lifecycle_event(&conn, &c.id, "plan_reviewed", "board", Some(&s.user.id), Some(&detail), None)?;
            }
            Ok(())
        })?;
    }
    live::push_conversation(&board, &c.id).await;
    let conn = board.db();
    let names = auth::display_names(&conn)?;
    let mine = repo::reviews(&conn, &c.id)?
        .into_iter()
        .find(|r| r.target_kind == kind && r.target_ref == r#ref && r.user_id == s.user.id)
        .ok_or_else(not_found)?;
    Ok(json_status(201, json!({"review": live::review_json(&mine, &s.user, &names)})))
}

/// From a reviewed plan to normal conversations, in two steps (FR-044, research R19): first
/// what holds each chosen member's folder, then, confirmed, stop and start.
async fn conversation_implement(State(board): State<AppState>, AxPath(cid): AxPath<String>, req: Req, body: Bytes) -> ApiResult {
    detached(async move {
        let s = req.guard(&board, Some(Action::ConversationImplement), true, None)?;
        let (_c, ws) = owned(&board, &cid)?.ok_or_else(not_found)?;
        let body = json_object(&body);
        let members = body.as_ref().and_then(|b| b.get("members")).and_then(Value::as_array);
        let members: Option<Vec<String>> = members.filter(|m| !m.is_empty()).and_then(|m| m.iter().map(|v| v.as_str().map(String::from)).collect());
        let members = members.ok_or_else(|| err(400, "bad_request"))?;
        let mut names: Vec<String> = Vec::new();
        for m in members {
            if !names.contains(&m) {
                names.push(m);
            }
        }
        for name in &names {
            if ws.member(name).is_none() {
                return Err(error(404, "unknown_member", json!({"member": name})));
            }
        }
        let draft = live::reviewed_plan_text(&board, &board.db(), &cid)?;
        let Some(draft) = draft else { return Err(err(409, "not_reviewed")) }; // only a reviewed plan
        let body = body.unwrap_or_default();
        if body.get("confirm") != Some(&Value::Bool(true)) {
            let (ws2, names2) = (ws.clone(), names.clone());
            let held = launch_action(&board, move |_locs, conn| {
                let mut out = Vec::new();
                for name in &names2 {
                    let held = conversation::holding(conn, &ws2, name)?;
                    let holding = held.map(|h| json!({"conversation": h.id, "start_mode": h.start_mode}));
                    out.push(json!({"member": name, "holding": holding}));
                }
                Ok(out)
            })
            .await?;
            let out = held.map_err(|r| refused(&board, &r))?;
            return Ok(ok_json(json!({"members": out})));
        }
        // Step 2 names, per member, the holder step 1 showed (null: free), so only what the user
        // confirmed is stopped (Codex G007-1).
        let Some(Value::Object(seen)) = body.get("holders") else { return Err(err(400, "bad_request")) };
        let same: HashSet<&String> = seen.keys().collect();
        if same != names.iter().collect::<HashSet<_>>() || !seen.values().all(|v| v.is_null() || v.is_string()) {
            return Err(err(400, "bad_request"));
        }
        let confirmed: Vec<(String, Option<String>)> = names.iter().map(|n| (n.clone(), seen[n].as_str().map(String::from))).collect();
        if !ws.board.start_conversations {
            return Err(err(403, "board_start_disabled")); // before anything is stopped (FR-018)
        }
        let (cid2, uid) = (cid.clone(), s.user.id.clone());
        let outcomes = launch_action(&board, move |locs, conn| conversation::implement(locs, conn, &ws, &cid2, &confirmed, "board", Some(&uid))).await?;
        let outcomes = outcomes.map_err(|r| refused(&board, &r))?;
        broadcast(&board).await;
        live::push_conversation(&board, &cid).await;
        json_202(json!({"results": outcomes.iter().map(|o| outcome_json(&board, o)).collect::<Vec<_>>(), "draft": draft}))
    })
    .await
}

// --- typing actions addressed by conversation ------------------------------------------------

async fn conversation_compose(State(board): State<AppState>, AxPath(cid): AxPath<String>, req: Req, body: Bytes) -> ApiResult {
    detached(async move {
        let s = req.guard(&board, Some(Action::SessionType), true, None)?;
        let live = conversation_launch(&board, &cid)?;
        compose_as(&board, &s, &live, &body).await
    })
    .await
}

async fn conversation_interrupt(State(board): State<AppState>, AxPath(cid): AxPath<String>, req: Req) -> ApiResult {
    detached(async move {
        let s = req.guard(&board, Some(Action::SessionType), true, None)?;
        let live = conversation_launch(&board, &cid)?;
        interrupt_as(&board, &s, &live).await
    })
    .await
}

async fn conversation_retry(State(board): State<AppState>, AxPath(cid): AxPath<String>, req: Req) -> ApiResult {
    detached(async move {
        let s = req.guard(&board, Some(Action::SessionType), true, None)?;
        let live = conversation_launch(&board, &cid)?;
        retry_as(&board, &s, &live).await
    })
    .await
}

async fn conversation_compact(State(board): State<AppState>, AxPath(cid): AxPath<String>, req: Req) -> ApiResult {
    detached(async move {
        let s = req.guard(&board, Some(Action::SessionType), true, None)?;
        let live = conversation_launch(&board, &cid)?;
        let launch = live_launch(&board, &live)?.ok_or_else(|| err(409, "not_running"))?;
        compact_as(&board, &s, &launch).await
    })
    .await
}

async fn conversation_remote_control(State(board): State<AppState>, AxPath(cid): AxPath<String>, req: Req, body: Bytes) -> ApiResult {
    detached(async move {
        let s = req.guard(&board, Some(Action::SessionType), true, None)?;
        let live = conversation_launch(&board, &cid)?;
        remote_control_as(&board, &s, &live, &body, true).await
    })
    .await
}

async fn conversation_remote_control_off(State(board): State<AppState>, AxPath(cid): AxPath<String>, req: Req, body: Bytes) -> ApiResult {
    detached(async move {
        let s = req.guard(&board, Some(Action::SessionType), true, None)?;
        let live = conversation_launch(&board, &cid)?;
        remote_control_as(&board, &s, &live, &body, false).await
    })
    .await
}

// --- threads ------------------------------------------------------------------------------------

async fn thread_get(State(board): State<AppState>, AxPath(thread): AxPath<String>, req: Req) -> ApiResult {
    let s = req.guard(&board, Some(Action::BoardRead), false, None)?;
    let ws = req.viewed(&board);
    let mut thread = thread;
    if let Some(ws) = &ws
        && !live::thread_names(ws).contains(&thread)
    {
        // an old link (012 FR-017)
        let ids: HashMap<String, String> = ws.members.iter().filter_map(|m| m.id.clone().map(|id| (id, m.name.clone()))).collect();
        if let Some(n) = repo::resolve_agent_name(&board.db(), &ws.name, &thread, &ids)? {
            thread = n;
        }
    }
    let ws = ws.filter(|ws| live::thread_names(ws).contains(&thread)).ok_or_else(not_found)?;
    let messages = live::room_json(&board, &ws.name, &s.user, &thread, None, false).await;
    let meta = live::thread_meta(&board.db(), &ws.name, &thread, None, false)?;
    let mut out = Map::new();
    out.insert("messages".into(), Value::Array(messages));
    if let Value::Object(m) = meta {
        out.extend(m);
    }
    Ok(ok_json(Value::Object(out)))
}

async fn thread_clear(State(board): State<AppState>, AxPath(thread): AxPath<String>, req: Req) -> ApiResult {
    let s = req.guard(&board, Some(Action::RoomClear), true, None)?;
    let ws = req.viewed(&board).filter(|ws| live::thread_names(ws).contains(&thread)).ok_or_else(not_found)?;
    let cid = live::thread_conversation(&board.db(), &ws.name, &thread)?;
    if let Some(cid) = cid {
        // FR-035: one conversation's record, never every past one
        clear_record(&board, &cid).await?;
        repo::add_lifecycle_event(&board.db(), &cid, "cleared", "board", Some(&s.user.id), None, None)?;
    }
    broadcast(&board).await;
    Ok(ok_json(json!({"ok": true})))
}

// --- the lead's room (001 compose to the lead, 011 mentions) ----------------------------------

/// A message to the lead: the open ticket's lead thread (011), else the viewed project's lead.
/// Mentions are prefixed, never mixed in, each with its address in the ticket for the lead.
async fn room_send(State(board): State<AppState>, req: Req, body: Bytes) -> ApiResult {
    detached(async move {
        let s = req.guard(&board, Some(Action::SessionType), true, None)?;
        let body = json_object(&body).ok_or_else(|| err(400, "bad_request"))?;
        let mut ticket: Option<repo::Ticket> = None;
        let (ws, lead) = match body.get("ticket").filter(|t| !t.is_null()) {
            Some(tid) => {
                let t = match tid.as_str() {
                    Some(tid) => repo::get_ticket(&board.db(), tid)?,
                    None => None,
                };
                let t = t.ok_or_else(not_found)?;
                let ws = live::project_config(&board, &t.workspace);
                let lead = {
                    let conn = board.db();
                    match repo::latest_thread(&conn, &t.id, "")? {
                        Some(th) => conversation::live_launch(&conn, &th.id).ok().flatten(),
                        None => None,
                    }
                };
                ticket = Some(t);
                (ws, lead)
            }
            None => {
                let ws = req.viewed(&board);
                let lead = match &ws {
                    Some(ws) => repo::active_launches(&board.db(), &ws.name)?.into_iter().find(|l| l.kind == "lead_session"),
                    None => None,
                };
                (ws, lead)
            }
        };
        let (Some(ws), Some(lead)) = (ws, lead) else { return Err(err(409, "no_lead")) };
        let ids = attachment_ids(&body)?;
        let text = message_text(body.get("text"), &ids)?;
        let Value::Array(raw) = body.get("mentions").cloned().unwrap_or(Value::Array(vec![])) else {
            return Err(err(400, "bad_request"));
        };
        let mut mentions: Vec<String> = Vec::new();
        for m in raw {
            let m = match m {
                Value::String(v) => v,
                other => other.to_string(),
            };
            if !mentions.contains(&m) {
                mentions.push(m);
            }
        }
        let ok = mentions.iter().all(|m| m == app::ROOM_EVERYONE || ws.members.iter().any(|x| &x.name == m));
        if !ok || (mentions.iter().any(|m| m == app::ROOM_EVERYONE) && mentions.len() > 1) {
            return Err(err(400, "bad_mention"));
        }
        if compact_command(&text, &ids, !mentions.is_empty())? {
            return compact_as(&board, &s, &lead).await;
        }
        let mut addresses: HashMap<String, String> = HashMap::new();
        if let Some(t) = &ticket {
            // 011 FR-013: each member mentioned is in the conversation, running, before the lead
            // reads the message; a member that cannot be is refused and nothing is sent.
            let named: Vec<String> = mentions.iter().filter(|m| *m != app::ROOM_EVERYONE).cloned().collect();
            addresses = bring_in(&board, &s, t, &ws, &named).await?;
        }
        // The text goes exactly as typed (FR-084).
        let prefix: String = mentions
            .iter()
            .map(|m| match addresses.get(m) {
                Some(a) => format!("@{m} ({a}) "),
                None => format!("@{m} "),
            })
            .collect();
        let message = format!("{prefix}{text}");
        if message.chars().count() > MAX_CHARS {
            return Err(error(400, "text_too_long", json!({"max": MAX_CHARS})));
        }
        let limits = live::history(&board, &ws.name);
        let (project, lid, uid, text2) = (ws.name.clone(), lead.id.clone(), s.user.id.clone(), text.clone());
        let record: Record = Box::new(move |conn: &Connection| {
            let mid = repo::add_room_message(
                conn,
                &repo::NewRoomMessage {
                    workspace: &project,
                    launch_id: Some(&lid),
                    author: "user",
                    user_id: Some(&uid),
                    mentions: &mentions,
                    text: &text2,
                    max_age_days: limits.max_age_days,
                    max_messages: limits.max_messages,
                    ..Default::default()
                },
            )?;
            let cid = repo::thread_conversation(conn, &project, repo::ROOM, Some(&lid))?;
            repo::title_from_first_message(conn, &cid, &text2)?; // FR-032 (mentions not in the title)
            Ok(Some(mid))
        });
        // Images go to the lead's current conversation, uploaded to the lead's card (006).
        send_message(board.clone(), s, lead, message, ids, record, None).await
    })
    .await
}

/// Each named member's address in ticket `t`, started (or resumed) there first when its thread
/// is not running (011 FR-013). A refusal is returned for the board's choice; nothing is sent.
async fn bring_in(board: &AppState, s: &Session, t: &repo::Ticket, ws: &Workspace, names: &[String]) -> ApiResult<HashMap<String, String>> {
    let mut out = HashMap::new();
    for name in names {
        let mut launch = {
            let conn = board.db();
            match repo::latest_thread(&conn, &t.id, name)? {
                Some(th) => conversation::live_launch(&conn, &th.id).ok().flatten(),
                None => None,
            }
        };
        if launch.is_none() {
            if !authorize(&s.user, Action::ConversationStart, Some(&ws.name)) {
                return Err(err(403, "forbidden"));
            }
            let (ws2, tid, member, uid) = (ws.clone(), t.id.clone(), name.clone(), s.user.id.clone());
            let started = launch_action(board, move |locs, conn| {
                conversation::join(locs, conn, &ws2, &tid, &member, "board", Some(&uid), false, "mention")
            })
            .await?
            .map_err(|r| refused(board, &r))?;
            launch = repo::get_launch(&board.db(), &started.launch_id)?;
            seen_starting(board, &started.conversation_id).await;
        }
        if let Some(sn) = launch.and_then(|l| l.session_name) {
            out.insert(name.clone(), sn);
        }
    }
    if !names.is_empty() {
        broadcast(board).await;
    }
    Ok(out)
}

/// Wait (bounded) until a just-started session has said it is up, so the lead's message to it
/// does not arrive before it can be received. It is sent anyway after the bound.
async fn seen_starting(board: &Board, conversation_id: &str) {
    let end = std::time::Instant::now() + std::time::Duration::from_secs(20);
    while std::time::Instant::now() < end && !live::observed_alive(&board.db(), conversation_id).unwrap_or(false) {
        tokio::time::sleep(std::time::Duration::from_millis(250)).await;
    }
}

#[cfg(test)]
mod tests {
    #[test]
    fn routes_build_without_conflicts() {
        // axum panics at construction on a path clash; merged as create_app merges them.
        let _ = super::routes().merge(crate::terminal::routes()).merge(crate::console::routes());
    }
}
