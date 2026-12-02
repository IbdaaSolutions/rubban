//! service-core: the rest of app.py's routes owned by service-core (room read and clear,
//! readiness, danger zone, users, the live feed, the console's "off" answers) and the static
//! catch-all serving the built board.

use std::sync::Arc;

use axum::Router;
use axum::body::Bytes;
use axum::extract::ws::{CloseFrame, Message, WebSocket, WebSocketUpgrade};
use axum::extract::{Path as AxPath, State};
use axum::http::{Method, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::routing::{delete, get, post};
use chrono::Utc;
use futures::{SinkExt, StreamExt};
use rubban_core::launch::{lock, tmux};
use rubban_core::paths::Locations;
use rubban_core::store::{db, repo, reset};
use rubban_core::messages;
use rusqlite::Connection;
use serde_json::{Map, Value, json};
use tower::ServiceExt;
use unicode_normalization::UnicodeNormalization;

use super::{AppState, Board, DANGER_CONFIRM_KEY, Req, active_locales, err, error, json_object, json_status, ok_json, static_dir};
use crate::auth::{self, Session};
use crate::authz::{Action, authorize};
use crate::live::{self, Outgoing, WS_CLOSE_SIGNED_OUT};
use crate::proxyheaders;

/// Live frames at most this large (Python `ws_max_size`).
pub const WS_MAX_SIZE: usize = 1024 * 1024;

pub fn routes() -> Router<AppState> {
    Router::new()
        .route("/api/v1/room", get(room).delete(room_clear))
        .route("/api/v1/readiness", get(readiness_check))
        .route("/api/v1/danger/purge-removed", post(danger_purge_removed))
        .route("/api/v1/danger/reset", post(danger_reset))
        .route("/api/v1/users", get(users).post(add_user))
        .route("/api/v1/users/{user_id}", delete(delete_user))
        .route("/api/v1/users/{user_id}/revoke", post(revoke))
        .route("/api/v1/live", get(live_ws))
}

/// The console's addresses when it is off: signed out 401, otherwise 404 (never 405), so
/// nobody learns its switch; the socket refuses the same way.
pub fn console_off_routes() -> Router<AppState> {
    Router::new().route("/api/v1/console", get(console_off).post(console_off).delete(console_off)).route("/console/ws", get(console_off_ws))
}

// --- room ------------------------------------------------------------------------------------

async fn room(State(board): State<AppState>, req: Req) -> super::ApiResult {
    let s = req.guard(&board, Some(Action::BoardRead), false, None)?;
    let messages = match req.viewed(&board) {
        Some(ws) => live::room_json(&board, &ws.name, &s.user, repo::ROOM, None, false).await,
        None => vec![],
    };
    Ok(ok_json(json!({"messages": messages})))
}

async fn room_clear(State(board): State<AppState>, req: Req) -> super::ApiResult {
    let s = req.guard(&board, Some(Action::RoomClear), true, None)?;
    let cid = match req.viewed(&board) {
        Some(ws) => live::thread_conversation(&board.db(), &ws.name, repo::ROOM)?,
        None => None,
    };
    if let Some(cid) = cid {
        super::deps::clear_record(&board, &cid).await;
        repo::add_lifecycle_event(&board.db(), &cid, "cleared", "board", Some(&s.user.id), None, None)?;
    }
    live::broadcast(&board).await;
    Ok(ok_json(json!({"ok": true})))
}

// --- readiness and danger zone ---------------------------------------------------------------

fn setup_user(board: &Board, req: &Req) -> super::ApiResult<Session> {
    req.guard(board, Some(Action::Setup), req.method != Method::GET, None)
}

async fn readiness_check(State(board): State<AppState>, req: Req) -> super::ApiResult {
    setup_user(&board, &req)?;
    let wanted = req.query_param("project").filter(|p| !p.is_empty()).map(str::to_string);
    let all = board.projects();
    if let Some(w) = &wanted
        && !all.contains(w)
    {
        return Err(err(404, "not_found"));
    }
    let names = wanted.map(|w| vec![w]).unwrap_or(all);
    let projects: Vec<_> = names.iter().filter_map(|n| board.workspace(Some(n))).collect();
    let (locs, service) = (board.locs.clone(), board.service().clone());
    let report = tokio::task::spawn_blocking(move || crate::readiness::readiness(&locs, &service, &projects, None, None)).await?;
    Ok(ok_json(report))
}

/// Owner, the owner's password again (throttled as sign-in) and the typed word of the page's
/// locale. A wrong one deletes nothing.
async fn danger_checked(board: &AppState, req: &Req, body: &[u8]) -> super::ApiResult<Session> {
    let s = setup_user(board, req)?;
    let body = json_object(body).ok_or_else(|| err(400, "bad_request"))?;
    let (Some(Value::String(password)), Some(Value::String(confirm))) = (body.get("password").cloned(), body.get("confirm").cloned()) else {
        return Err(err(400, "bad_request"));
    };
    let locale = match body.get("locale") {
        None | Some(Value::Null) => None,
        Some(Value::String(l)) => Some(l.clone()),
        _ => return Err(err(400, "bad_request")),
    };
    let keys = vec![format!("user:{}", auth::normalise(&s.user.username))];
    let wait = auth::throttled_for(&board.db(), &keys)?;
    if wait > 0 {
        return Err(error(429, "throttled", json!({"seconds": wait})).header("retry-after", &wait.to_string()));
    }
    let (b, name) = (board.clone(), s.user.username.clone());
    let user = tokio::task::spawn_blocking(move || auth::authenticate_with(|| b.db(), &name, &password)).await??;
    if user.as_ref().is_none_or(|u| u.id != s.user.id) {
        let (max, backoff) = {
            let svc = board.service();
            (svc.auth.max_failures, svc.auth.backoff_seconds)
        };
        auth::record_failure(&board.db(), &keys, max, backoff)?;
        return Err(err(403, "bad_password"));
    }
    auth::clear_failures(&board.db(), &keys)?;
    let codes: Vec<String> = active_locales().iter().filter_map(|l| l["code"].as_str().map(str::to_string)).collect();
    let chosen = locale
        .filter(|l| codes.contains(l))
        .or_else(|| s.user.locale.clone().filter(|l| codes.contains(l)))
        .unwrap_or_else(|| messages::SOURCE_LOCALE.to_string());
    let word = messages::value_in(&chosen, DANGER_CONFIRM_KEY).unwrap_or_default();
    let typed: String = confirm.nfc().collect::<String>().trim().to_string();
    if word.is_empty() || typed != word.nfc().collect::<String>().trim() {
        return Err(err(400, "bad_confirm"));
    }
    Ok(s)
}

async fn danger_purge_removed(State(board): State<AppState>, req: Req, body: Bytes) -> super::ApiResult {
    danger_checked(&board, &req, &body).await?;
    let locs = board.locs.clone();
    let deleted = tokio::task::spawn_blocking(move || -> Result<Value, super::ApiError> {
        let _barrier = crate::manage::barrier(&locs).map_err(|e| error(e.status(), e.code(), Value::Object(e.params())))?;
        let conn = db::connect(&locs.database())?;
        reset::purge(&conn, &locs, None, None, None).map(|p| p.counts()).map_err(|e| super::ApiError::from(anyhow::anyhow!(e.to_string())))
    })
    .await??;
    live::broadcast(&board).await;
    Ok(ok_json(json!({"deleted": deleted})))
}

/// Every project stopped, as `rub down --all` does, by name; then every rub console. Failures
/// are left to the verification that follows (the reset's stop hook).
pub fn stop_everything(conn: &Connection, locs: &Locations, origin: &str) {
    let names = reset::stop_names(conn, locs).unwrap_or_default();
    for name in names {
        if let Ok(hold) = lock::hold(locs, &name, true, false) {
            if let Err(e) = rubban_launch::project::stop_project(conn, &name, origin, Some(locs)) {
                tracing::warn!("reset: a project did not stop: {e}");
            }
            let _ = hold.finish();
        }
    }
    crate::console::kill_leftovers();
    let _ = tmux::kill_orphan_viewers();
}

async fn danger_reset(State(board): State<AppState>, req: Req, body: Bytes) -> super::ApiResult {
    let s = danger_checked(&board, &req, &body).await?;
    let (tx, mut rx) = tokio::sync::mpsc::unbounded_channel::<String>();
    let (locs, by) = (board.locs.clone(), s.user.id.clone());
    let mut task = tokio::task::spawn_blocking(move || -> Result<(), reset::ResetError> {
        let conn = db::connect(&locs.database())?;
        let mut on_phase = |phase: &str| {
            let _ = tx.send(phase.to_string());
        };
        let mut stop = || stop_everything(&conn, &locs, "board");
        let hooks = reset::ResetHooks { on_phase: Some(&mut on_phase), stop: &mut stop, alive: None, drain_timeout: reset::DRAIN_TIMEOUT };
        let conn2 = db::connect(&locs.database())?;
        reset::run(&conn2, &locs, Some(&by), hooks).map(|_| ())
    });
    let mut finished = None;
    loop {
        tokio::select! {
            phase = rx.recv() => match phase {
                Some(p) => {
                    live::broadcast_summaries(&board).await;
                    if p == "deleting" {
                        break;
                    }
                }
                None => {
                    finished = Some((&mut task).await);
                    break;
                }
            },
            done = &mut task => {
                finished = Some(done);
                break;
            }
        }
    }
    // A handle that already answered is never awaited again (that panics).
    let pending = finished.is_none().then_some(task);
    if let Some(done) = finished {
        live::broadcast_summaries(&board).await;
        match done? {
            Err(reset::ResetError::Blocked { sessions, unknown }) => {
                return Err(error(409, "reset_blocked", json!({"sessions": sessions, "unknown": unknown})));
            }
            Err(reset::ResetError::Busy(_)) => return Err(err(503, "resetting")),
            Err(e) => return Err(anyhow::anyhow!(e.to_string()).into()),
            Ok(()) => {}
        }
    }
    let b = board.clone();
    tokio::spawn(async move {
        while rx.recv().await.is_some() {
            live::broadcast_summaries(&b).await;
        }
        if let Some(task) = pending {
            let _ = task.await;
        }
        *b.reset_note.lock().unwrap_or_else(|p| p.into_inner()) = None;
        // Every device is signed out. The sign-in rows are gone by now, so the ids come from
        // the open feeds, as Python's `set(board.live)`.
        let all = b.live.session_ids();
        live::close_sessions(&b, &all).await;
        live::broadcast_summaries(&b).await;
    });
    Ok(json_status(202, json!({"phase": "deleting", "kept": reset::KEPT})))
}

// --- users (owner) ---------------------------------------------------------------------------

async fn users(State(board): State<AppState>, req: Req) -> super::ApiResult {
    req.guard(&board, Some(Action::UsersManage), false, None)?;
    let list: Vec<Value> = auth::list_users(&board.db())?
        .iter()
        .map(|u| json!({"id": u.id, "username": u.username, "display_name": u.display_name, "is_owner": u.is_owner}))
        .collect();
    Ok(ok_json(json!({"users": list})))
}

fn str_field(body: &Map<String, Value>, key: &str) -> String {
    match body.get(key) {
        None => String::new(),
        Some(Value::String(s)) => s.clone(),
        Some(v) => v.to_string(),
    }
}

async fn add_user(State(board): State<AppState>, req: Req, body: Bytes) -> super::ApiResult {
    req.guard(&board, Some(Action::UsersManage), true, None)?;
    let body = json_object(&body).ok_or_else(|| err(400, "bad_request"))?;
    let (username, password) = (str_field(&body, "username"), str_field(&body, "password"));
    if password.chars().count() < auth::MIN_PASSWORD {
        return Err(error(400, "password_too_short", json!({"min": auth::MIN_PASSWORD})));
    }
    let hashed = tokio::task::spawn_blocking(move || auth::hash_password(&password)).await?;
    match auth::create_user_hashed(&board.db(), &username, &hashed, None) {
        Ok(u) => Ok(ok_json(json!({"id": u.id}))),
        Err(auth::CreateUserError::Exists(_)) => Err(err(409, "user_exists")),
        Err(auth::CreateUserError::Sqlite(e)) => Err(e.into()),
    }
}

async fn delete_user(State(board): State<AppState>, req: Req, AxPath(user_id): AxPath<String>) -> super::ApiResult {
    req.guard(&board, Some(Action::UsersManage), true, None)?;
    let sids = live::user_session_ids(&board, &user_id);
    if !auth::remove_user(&board.db(), &user_id)? {
        return Err(err(400, "cannot_remove"));
    }
    live::close_sessions(&board, &sids).await;
    Ok(ok_json(json!({"ok": true})))
}

async fn revoke(State(board): State<AppState>, req: Req, AxPath(user_id): AxPath<String>) -> super::ApiResult {
    req.guard(&board, Some(Action::UsersManage), true, None)?;
    let sids = live::user_session_ids(&board, &user_id);
    auth::revoke_user_sessions(&board.db(), &user_id)?;
    live::close_sessions(&board, &sids).await;
    Ok(ok_json(json!({"ok": true})))
}

// --- the live feed ---------------------------------------------------------------------------

/// The Origin check of every WebSocket upgrade: ours, or an allowed origin.
pub fn origin_ok(board: &Board, req: &Req) -> bool {
    let origin = req.origin(board);
    proxyheaders::origin_allowed(req.header("origin"), &origin, &board.service().accepted_origins())
}

async fn live_ws(State(board): State<AppState>, req: Req, ws: Result<WebSocketUpgrade, axum::extract::ws::rejection::WebSocketUpgradeRejection>) -> Response {
    // Refused before the upgrade is accepted (Starlette answers such a close with a 403).
    if !origin_ok(&board, &req) {
        return StatusCode::FORBIDDEN.into_response();
    }
    let Some(session) = req.session(&board) else { return StatusCode::FORBIDDEN.into_response() };
    if !authorize(&session.user, Action::BoardRead, None) {
        return StatusCode::FORBIDDEN.into_response();
    }
    let ws = match ws {
        Ok(ws) => ws,
        Err(rejection) => return rejection.into_response(),
    };
    let gate = req.ws_gate.clone();
    ws.max_message_size(WS_MAX_SIZE).on_upgrade(move |socket| run_live(board, session, gate, socket)).into_response()
}

/// Keepalive on the live feed: a ping this often, and this long for any frame to come back.
const LIVE_PING: std::time::Duration = std::time::Duration::from_secs(20);

async fn run_live(board: AppState, session: Session, gate: Option<Arc<crate::access::WsGate>>, socket: WebSocket) {
    let (mut sink, mut stream) = socket.split();
    let (id, mut rx, dropped) = board.live.add(session.clone());
    // Any frame from the browser (a pong included) marks it alive; the writer pings it.
    let alive = Arc::new(std::sync::atomic::AtomicBool::new(true));
    let heard = alive.clone();
    let mut writer = tokio::spawn(async move {
        let drain = async {
            let mut ping = tokio::time::interval_at(tokio::time::Instant::now() + LIVE_PING, LIVE_PING);
            loop {
                let m = tokio::select! {
                    m = rx.recv() => m,
                    _ = ping.tick() => {
                        // A browser that vanished without closing (uvicorn pings every socket):
                        // no frame since the last ping ends the feed.
                        if !alive.swap(false, std::sync::atomic::Ordering::Relaxed) {
                            break;
                        }
                        if !matches!(tokio::time::timeout(LIVE_PING, sink.send(Message::Ping(Vec::new().into()))).await, Ok(Ok(()))) {
                            break;
                        }
                        continue;
                    }
                };
                match m {
                    Some(Outgoing::Json(v)) => {
                        if sink.send(Message::Text(v.to_string().into())).await.is_err() {
                            break;
                        }
                    }
                    Some(Outgoing::Close(code)) => {
                        let _ = sink.send(Message::Close(Some(CloseFrame { code, reason: "".into() }))).await;
                        break;
                    }
                    None => break,
                }
            }
        };
        // A viewer dropped for not reading is blocked in a send: end without waiting for it.
        tokio::select! {
            _ = drain => {}
            _ = dropped.notified() => {}
        }
    });
    let mut writer_done = false;
    let send = |v: Value| board.live.send_json(id, v);
    // features: what this service offers beyond the contract the Python one shares; the board
    // offers a pane's own shell only where "shells" is named.
    send(json!({"type": "hello", "server_time": db::py::isoformat(&Utc::now().fixed_offset()), "features": ["shells"]}));
    live::send_snapshot(&board, id, &session.user).await;
    let killed = async {
        match &gate {
            Some(g) => g.killed().await,
            None => std::future::pending().await,
        }
    };
    tokio::pin!(killed);
    let mut code: u16 = 1000;
    loop {
        let msg = tokio::select! {
            m = stream.next() => m,
            _ = &mut killed => {
                code = crate::access::WS_POLICY_CLOSE;
                break;
            }
            // The writer ended (the feed was closed or dropped): nothing more to serve.
            _ = &mut writer => {
                writer_done = true;
                break;
            }
        };
        if matches!(msg, Some(Ok(_))) {
            heard.store(true, std::sync::atomic::Ordering::Relaxed);
        }
        let text = match msg {
            None | Some(Err(_)) | Some(Ok(Message::Close(_))) => break,
            Some(Ok(Message::Text(t))) => t.to_string(),
            Some(Ok(Message::Binary(_))) => {
                code = 1003;
                break;
            }
            Some(Ok(_)) => continue,
        };
        let Ok(msg) = serde_json::from_str::<Value>(&text) else {
            code = 1003;
            break;
        };
        if !auth::session_alive(&board.db(), &session.id).unwrap_or(false) {
            break;
        }
        match msg.get("type").and_then(Value::as_str) {
            Some("ping") => {
                send(json!({"type": "pong"}));
            }
            Some("view") => {
                let pick = |k: &str| msg.get(k).and_then(Value::as_str).filter(|v| !v.is_empty()).map(str::to_string);
                board.live.set_view(id, pick("project"), pick("ticket"));
                live::send_snapshot(&board, id, &session.user).await;
            }
            _ => {}
        }
    }
    if !auth::session_alive(&board.db(), &session.id).unwrap_or(false) {
        code = WS_CLOSE_SIGNED_OUT;
    }
    live::close_socket(&board, id, code);
    if !writer_done && tokio::time::timeout(std::time::Duration::from_secs(2), &mut writer).await.is_err() {
        writer.abort();
    }
}

// --- the console when it is off --------------------------------------------------------------

async fn console_off(State(board): State<AppState>, req: Req) -> super::ApiResult {
    let s = req.guard(&board, None, req.method != Method::GET, None)?;
    let _ = authorize(&s.user, Action::Console, None); // asked once, as when on
    Err(err(404, "not_found"))
}

async fn console_off_ws(State(board): State<AppState>, req: Req) -> Response {
    let _ = req.session(&board);
    StatusCode::FORBIDDEN.into_response()
}

// --- the board itself ------------------------------------------------------------------------

/// GET of any other path: a file of the built board, else its index (the board routes itself).
pub async fn static_files(req: axum::extract::Request) -> Response {
    if req.method() != Method::GET && req.method() != Method::HEAD {
        return (StatusCode::METHOD_NOT_ALLOWED, axum::Json(json!({"detail": "Method Not Allowed"}))).into_response();
    }
    let path = req.uri().path().trim_start_matches('/').to_string();
    if path.starts_with("api/") || path.starts_with("term/") || path.starts_with("i18n/") || path == "console" || path.starts_with("console/") {
        return err(404, "not_found").into_response();
    }
    let root = static_dir();
    if !path.is_empty() && !path.split('/').any(|p| p == ".." || p.starts_with('.')) {
        let target = root.join(&path);
        let (real, base) = (rubban_core::paths::resolve_path(&target), rubban_core::paths::resolve_path(&root));
        if real.is_file() && real.starts_with(&base) {
            return match tower_http::services::ServeFile::new(real).oneshot(req).await {
                Ok(r) => r.into_response(),
                Err(_) => err(404, "not_found").into_response(),
            };
        }
    }
    super::board_index(&[("cache-control", "no-cache")]).await
}

#[cfg(test)]
mod tests {
    use super::super::*;
    use super::origin_ok;
    use axum::body::Body;
    use tower::ServiceExt;
    use axum::http::Request;

    fn board() -> (tempfile::TempDir, AppState) {
        let dir = tempfile::tempdir().unwrap();
        let locs = Locations { config: dir.path().join("c"), state: dir.path().join("s"), runtime: dir.path().join("r") };
        let conn = db::connect(&locs.database()).unwrap();
        (dir, Board::new(conn, locs, rubban_core::config::models::Service::default()))
    }

    async fn call(app: &Router, req: Request<Body>) -> (StatusCode, Value, axum::http::HeaderMap) {
        let resp = app.clone().oneshot(req).await.unwrap();
        let (status, headers) = (resp.status(), resp.headers().clone());
        let bytes = axum::body::to_bytes(resp.into_body(), usize::MAX).await.unwrap();
        (status, serde_json::from_slice(&bytes).unwrap_or(Value::Null), headers)
    }

    #[tokio::test]
    async fn login_then_csrf_is_required_for_a_change() {
        let (_d, board) = board();
        auth::create_user(&board.db(), "owner", "a-long-password-1", None).unwrap();
        let app = create_app(board.clone());
        let login = Request::post("/api/v1/auth/login").body(Body::from(r#"{"username":"Owner","password":"a-long-password-1"}"#)).unwrap();
        let (status, body, headers) = call(&app, login).await;
        assert_eq!(status, StatusCode::OK);
        let csrf = body["csrf"].as_str().unwrap().to_string();
        let cookie = headers.get("set-cookie").unwrap().to_str().unwrap().split(';').next().unwrap().to_string();
        let without = Request::post("/api/v1/auth/logout").header("cookie", &cookie).body(Body::empty()).unwrap();
        let (status, body, _) = call(&app, without).await;
        assert_eq!((status, body["error"]["code"].as_str()), (StatusCode::FORBIDDEN, Some("csrf")));
        let with = Request::post("/api/v1/auth/logout").header("cookie", &cookie).header(CSRF_HEADER, &csrf).body(Body::empty()).unwrap();
        assert_eq!(call(&app, with).await.0, StatusCode::OK);
        let bad = Request::post("/api/v1/auth/login").body(Body::from(r#"{"username":"owner","password":"wrong-password-xx"}"#)).unwrap();
        let (status, body, _) = call(&app, bad).await;
        assert_eq!((status, body["error"]["code"].as_str()), (StatusCode::UNAUTHORIZED, Some("bad_credentials")));
    }

    #[tokio::test]
    async fn live_upgrade_from_a_foreign_origin_is_refused() {
        let (_d, board) = board();
        let user = auth::create_user(&board.db(), "owner", "a-long-password-1", None).unwrap();
        let (token, _) = auth::start_session(&board.db(), &user, chrono::TimeDelta::hours(1), "127.0.0.1").unwrap();
        let app = create_app(board.clone());
        let upgrade = |origin: &str| {
            Request::get("/api/v1/live")
                .header("host", "127.0.0.1:8420")
                .header("origin", origin)
                .header("cookie", format!("{COOKIE}={token}"))
                .header("connection", "upgrade")
                .header("upgrade", "websocket")
                .header("sec-websocket-version", "13")
                .header("sec-websocket-key", "dGhlIHNhbXBsZSBub25jZQ==") // RFC 6455 sample nonce gitleaks:allow
                .body(Body::empty())
                .unwrap()
        };
        assert_eq!(call(&app, upgrade("http://evil.example")).await.0, StatusCode::FORBIDDEN);
        assert!(origin_ok(&board, &Req {
            method: Method::GET,
            headers: upgrade("http://127.0.0.1:8420").headers().clone(),
            peer: "127.0.0.1".into(),
            local: None,
            path: "/api/v1/live".into(),
            query: Default::default(),
            ws_gate: None,
        }));
    }
}
