//! owner: service-conversation agent
//!
//! The rub console in the service (009 US1, US3; contracts/console-api.md). Port of
//! `service/console.py`.
//!
//! One console per board sign-in: a `rub console` program in a session on the consoles' own tmux
//! server (Rubban's configuration, no key that reaches a shell), viewed through the terminal's
//! bridge behind the board's sign-in, owner only; the bridge's fixed commands send only hex
//! bytes to this console's pane. `routes()` is merged only while `[console] enabled` and
//! `[terminal] enabled`; otherwise every console address is unknown (app's `console_off`).
//!
//! A console ends when its program exits, when it has been idle for the terminal's idle limit,
//! when its sign-in ends, and when the service stops or starts. Ending stops its whole process
//! group (research C15).

use std::collections::{BTreeMap, HashMap, HashSet};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use axum::Router;
use axum::body::Bytes;
use axum::extract::State;
use axum::extract::ws::{WebSocket, WebSocketUpgrade};
use axum::http::StatusCode;
use axum::response::{IntoResponse, Response};
use axum::routing::get;
use futures::StreamExt;
use rubban_core::config::models as cfg;
use rubban_core::hostos;
use rubban_core::launch::tmux::{self, Server, TmuxError};
use serde_json::{Value, json};

use crate::app::{self, ApiResult, AppState, Board, CSRF_HEADER, Req, err, error, ok_json};
use crate::auth::{self, Session};
use crate::authz::{Action, authorize};
use crate::termbridge::{self, Target, TmuxViewer, WsSink};
use crate::terminal::{Terminals, close_all, close_ws, origin_ok, with_gate};

pub const PREFIX: &str = "/console";
pub const API: &str = "/api/v1/console";
pub const STOP_WAIT: Duration = Duration::from_secs(2);
pub const WS_CLOSE_NONE: u16 = 4404;
pub const WS_CLOSE_SIGNED_OUT: u16 = 4401;

fn lk<T>(m: &Mutex<T>) -> MutexGuard<'_, T> {
    m.lock().unwrap_or_else(|p| p.into_inner())
}

fn epoch() -> f64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs_f64()).unwrap_or(0.0)
}

pub struct Console {
    pub token: String,
    pub user_id: String,
    /// the project it opened with; `use` changes the program's own
    pub project: Option<String>,
    pub address: String,
    /// wall clock, as tmux activity (C16)
    last_key: Mutex<f64>,
}

impl Console {
    pub fn name(&self) -> String {
        format!("rubcon_{}", self.token)
    }
}

/// Why no console can start here, or None.
pub fn unavailable() -> Option<&'static str> {
    hostos::which("tmux").is_none().then_some("tmux_missing")
}

/// The owner's console switch for /me: "on", "off" or "unavailable".
pub fn switch(board: &Board) -> &'static str {
    if board.ext_get::<ConsoleManager>().is_none() {
        return "off";
    }
    if unavailable().is_some() { "unavailable" } else { "on" }
}

/// End a console: SIGTERM to its process group, SIGKILL to what is left after STOP_WAIT, then
/// the tmux session. False when tmux could not be reached (the caller tries again). Blocking.
pub fn stop_program(name: &str) -> bool {
    let pane = match tmux::console_pane(name) {
        Ok(p) => p,
        Err(_) => None, // unreadable: still try to end the session below
    };
    if let Some((group, _)) = pane {
        let group = group as libc::pid_t;
        // SAFETY: signalling a process group we started; errors are read from errno.
        if unsafe { libc::killpg(group, libc::SIGTERM) } == 0 {
            let end = Instant::now() + STOP_WAIT;
            let mut gone = false;
            while Instant::now() < end {
                // SAFETY: signal 0 only checks the group exists.
                if unsafe { libc::killpg(group, 0) } != 0 {
                    gone = true; // the group is empty
                    break;
                }
                std::thread::sleep(Duration::from_millis(50));
            }
            if !gone {
                // SAFETY: as above.
                unsafe { libc::killpg(group, libc::SIGKILL) };
            }
        }
    }
    tmux::kill_console(name).is_ok()
}

/// Every console the consoles' server still has ends: at every service start (C16).
pub fn kill_leftovers() {
    if let Ok(names) = tmux::console_sessions() {
        for name in names {
            stop_program(&name);
        }
    }
}

/// `rub` beside this executable, else on PATH, else this executable.
fn rub_program() -> String {
    let exe = std::env::current_exe().ok();
    if let Some(beside) = exe.as_ref().and_then(|e| e.parent()).map(|d| d.join("rub"))
        && beside.is_file()
    {
        return beside.to_string_lossy().into_owned();
    }
    if let Some(found) = hostos::which("rub") {
        return found.to_string_lossy().into_owned();
    }
    exe.map(|e| e.to_string_lossy().into_owned()).unwrap_or_else(|| "rub".into())
}

/// The consoles open now, per sign-in, set in the board's type map while the console is on.
pub struct ConsoleManager {
    pub idle_minutes: i64,
    pub terminal: Arc<Terminals>,
    consoles: Mutex<HashMap<String, Arc<Console>>>,
    locks: Mutex<HashMap<String, Arc<tokio::sync::Mutex<()>>>>,
    sockets: Mutex<HashMap<String, Vec<(u64, WsSink)>>>,
    /// Ended consoles whose program tmux could not be reached to stop: tried again every tick.
    stopping: Mutex<HashSet<String>>,
    next: AtomicU64,
}

async fn blocking<T: Send + 'static>(f: impl FnOnce() -> T + Send + 'static) -> T {
    crate::composer::blocking(f).await
}

impl ConsoleManager {
    pub fn new(idle_minutes: i64, terminal: Arc<Terminals>) -> Self {
        ConsoleManager {
            idle_minutes,
            terminal,
            consoles: Mutex::default(),
            locks: Mutex::default(),
            sockets: Mutex::default(),
            stopping: Mutex::default(),
            next: AtomicU64::new(0),
        }
    }

    fn lock_of(&self, sid: &str) -> Arc<tokio::sync::Mutex<()>> {
        lk(&self.locks).entry(sid.to_string()).or_default().clone()
    }

    pub fn get(&self, session_id: &str) -> Option<Arc<Console>> {
        lk(&self.consoles).get(session_id).cloned()
    }

    /// This sign-in's console, started when it has none; the sign-in is checked again under the
    /// lock, so an ended sign-in never gets a console.
    pub async fn open(&self, board: &Board, session: &Session, project: Option<&str>, address: &str) -> Result<Option<Arc<Console>>, TmuxError> {
        let sid = session.id.clone();
        let lock = self.lock_of(&sid);
        let _held = lock.lock().await;
        if let Some(c) = self.get(&sid) {
            let name = c.name();
            if blocking(move || tmux::console_pane(&name)).await?.is_some() {
                return Ok(Some(c));
            }
            self.end_held(&sid, &c, 1000).await; // its program exited
        }
        if !auth::session_alive(&board.db(), &sid).unwrap_or(false) {
            return Ok(None);
        }
        let c = Arc::new(Console {
            token: hex::encode(rand::random::<[u8; 6]>()),
            user_id: session.user.id.clone(),
            project: project.map(String::from),
            address: address.to_string(),
            last_key: Mutex::new(epoch()),
        });
        let mut argv = vec![rub_program(), "console".to_string()];
        if let Some(p) = project {
            argv.extend(["--project".to_string(), p.to_string()]);
        }
        argv.extend(["--user-id".to_string(), c.user_id.clone(), "--address".to_string(), address.to_string()]);
        // The line editor's own files are never read (research C13).
        let env: BTreeMap<String, String> =
            [("EDITRC", "/dev/null"), ("INPUTRC", "/dev/null")].into_iter().map(|(k, v)| (k.into(), v.into())).collect();
        let (name, home) = (c.name(), rubban_core::paths::home_dir().unwrap_or_default());
        blocking(move || tmux::create_console(&name, &home, &argv, &env)).await?;
        lk(&self.consoles).insert(sid, c.clone());
        Ok(Some(c))
    }

    /// End this sign-in's console. With `only`, just that one.
    pub async fn end(&self, session_id: &str, code: u16) {
        self.end_only(session_id, code, None).await
    }

    async fn end_only(&self, session_id: &str, code: u16, only: Option<&Arc<Console>>) {
        let lock = self.lock_of(session_id);
        let _held = lock.lock().await;
        if let Some(c) = self.get(session_id)
            && only.is_none_or(|o| Arc::ptr_eq(o, &c))
        {
            self.end_held(session_id, &c, code).await;
        }
    }

    async fn close_sockets(&self, session_id: &str, code: u16) {
        let sinks: Vec<WsSink> = lk(&self.sockets).get(session_id).map(|v| v.iter().map(|s| s.1.clone()).collect()).unwrap_or_default();
        close_all(&sinks, code).await;
    }

    async fn end_held(&self, session_id: &str, c: &Console, code: u16) {
        lk(&self.consoles).remove(session_id);
        self.close_sockets(session_id, code).await;
        lk(&self.sockets).remove(session_id);
        let name = c.name();
        let n = name.clone();
        if !blocking(move || stop_program(&n)).await {
            lk(&self.stopping).insert(name);
        }
    }

    /// Forget consoles whose program exited; end idle ones and those of ended sign-ins.
    pub async fn tick(&self, board: &Board) {
        let limit = (self.idle_minutes * 60) as f64;
        let stopping: Vec<String> = lk(&self.stopping).iter().cloned().collect();
        for name in stopping {
            let n = name.clone();
            if blocking(move || stop_program(&n)).await {
                lk(&self.stopping).remove(&name);
            }
        }
        // Ended sign-ins first, every socket closed before any program is stopped (SC-006).
        let sids: Vec<String> = lk(&self.consoles).keys().cloned().collect();
        let dead: Vec<String> = {
            let conn = board.db();
            sids.iter().filter(|sid| !auth::session_alive(&conn, sid).unwrap_or(false)).cloned().collect()
        };
        for sid in &dead {
            self.close_sockets(sid, WS_CLOSE_SIGNED_OUT).await;
        }
        for sid in &dead {
            self.end(sid, WS_CLOSE_SIGNED_OUT).await;
        }
        let sids: Vec<String> = lk(&self.consoles).keys().cloned().collect();
        for sid in sids {
            let Some(c) = self.get(&sid) else { continue };
            let name = c.name();
            let pane = match blocking(move || tmux::console_pane(&name)).await {
                Ok(p) => p,
                Err(_) => continue, // unreadable now: decide next time, never end on a guess
            };
            let last_key = *lk(&c.last_key);
            if pane.is_none_or(|p| epoch() - last_key.max(p.1) > limit) {
                self.end_only(&sid, 1000, Some(&c)).await;
            }
        }
    }

    pub async fn end_all(&self) {
        let sids: Vec<String> = lk(&self.consoles).keys().cloned().collect();
        for sid in sids {
            self.end(&sid, 1000).await;
        }
        blocking(kill_leftovers).await;
    }

    fn add_socket(&self, sid: &str, sink: &WsSink) -> u64 {
        let id = self.next.fetch_add(1, Ordering::Relaxed);
        lk(&self.sockets).entry(sid.to_string()).or_default().push((id, sink.clone()));
        id
    }

    fn discard_socket(&self, sid: &str, id: u64) {
        if let Some(v) = lk(&self.sockets).get_mut(sid) {
            v.retain(|s| s.0 != id);
        }
    }
}

pub fn routes() -> Router<AppState> {
    Router::new().route(API, get(console_state).post(console_open).delete(console_end)).route("/console/ws", get(console_ws))
}

fn manager(board: &Board) -> ApiResult<Arc<ConsoleManager>> {
    board.ext_get::<ConsoleManager>().ok_or_else(|| err(404, "not_found"))
}

/// The board's order: signed in (401), the CSRF header for a change (403), then the one
/// authorisation (404 if refused: a non-owner learns nothing about a console).
fn allowed(board: &Board, req: &Req, write: bool) -> ApiResult<Session> {
    let s = req.session(board).ok_or_else(|| err(401, "signed_out"))?;
    if write && !auth::csrf_ok(&s, req.header(CSRF_HEADER)) {
        return Err(err(403, "csrf"));
    }
    if !authorize(&s.user, Action::Console, None) {
        return Err(err(404, "not_found"));
    }
    Ok(s)
}

fn state(m: &ConsoleManager, s: &Session) -> Response {
    // A running console is running, whatever the host lacks now (Principle V).
    let c = m.get(&s.id);
    let why = if c.is_some() { None } else { unavailable() };
    let st = if c.is_some() { "running" } else if why.is_some() { "unavailable" } else { "none" };
    ok_json(json!({"state": st, "reason": why, "project": c.and_then(|c| c.project.clone())}))
}

async fn console_state(State(board): State<AppState>, req: Req) -> ApiResult {
    let s = allowed(&board, &req, false)?;
    let m = manager(&board)?;
    if let Some(c) = m.get(&s.id) {
        let name = c.name();
        // unreadable now: not "ended" (V)
        let gone = matches!(blocking(move || tmux::console_pane(&name)).await, Ok(None));
        if gone {
            m.end_only(&s.id, 1000, Some(&c)).await; // its program exited: say so now
        }
    }
    Ok(state(&m, &s))
}

async fn console_open(State(board): State<AppState>, req: Req, body: Bytes) -> ApiResult {
    let s = allowed(&board, &req, true)?;
    let m = manager(&board)?;
    let body = app::json_object(&body).ok_or_else(|| err(400, "bad_request"))?;
    let project = match body.get("project") {
        None | Some(Value::Null) => None,
        Some(Value::String(p)) if cfg::slug_re().is_match(p) && board.projects().contains(p) => Some(p.clone()),
        Some(_) => return Err(err(404, "unknown_project")),
    };
    if let Some(why) = unavailable()
        && m.get(&s.id).is_none()
    {
        return Err(error(503, "console_unavailable", json!({"reason": why}))); // FR-012: and why
    }
    // Only an address reaches the record and tmux's argv; else the peer's own.
    let client = req.origin(&board).client;
    let address = match client.parse::<std::net::IpAddr>() {
        Ok(ip) => ip.to_string(),
        Err(_) => if req.peer.is_empty() { "unknown".to_string() } else { req.peer.clone() },
    };
    if m.open(&board, &s, project.as_deref(), &address).await.is_err() {
        return Err(err(503, "terminal_unavailable"));
    }
    Ok(state(&m, &s))
}

async fn console_end(State(board): State<AppState>, req: Req) -> ApiResult {
    let s = allowed(&board, &req, true)?;
    manager(&board)?.end(&s.id, 1000).await;
    Ok(ok_json(json!({"ok": true})))
}

async fn console_ws(State(board): State<AppState>, req: Req, ws: WebSocketUpgrade) -> Response {
    if !origin_ok(&board, &req) {
        return StatusCode::FORBIDDEN.into_response();
    }
    ws.max_message_size(termbridge::WS_MAX_SIZE).on_upgrade(move |socket| serve(board, req, socket)).into_response()
}

async fn serve(board: AppState, req: Req, socket: WebSocket) {
    let (tx, rx) = socket.split();
    let sink: WsSink = termbridge::ws_sink(tx);
    let Some(s) = req.session(&board) else { return close_ws(&sink, 4401).await };
    if !authorize(&s.user, Action::Console, None) {
        return close_ws(&sink, 4403).await;
    }
    let Some(m) = board.ext_get::<ConsoleManager>() else { return close_ws(&sink, WS_CLOSE_NONE).await };
    let Some(c) = m.get(&s.id) else { return close_ws(&sink, WS_CLOSE_NONE).await };
    let target = Target { server: Server::Console, session: c.name(), window: tmux::CONSOLE_WINDOW.to_string() };
    let size = termbridge::size_from_query(req.query_param("cols"), req.query_param("rows"));
    let viewer = TmuxViewer::new(target, m.terminal.sizes.clone(), size);
    let mut registered = None;
    let code = match viewer.start().await {
        Err(termbridge::StartError::Gone) => WS_CLOSE_NONE,
        Err(e) => termbridge::close_code_for(&e),
        Ok(()) if !m.get(&s.id).is_some_and(|now| Arc::ptr_eq(&now, &c)) => WS_CLOSE_NONE, // ended meanwhile
        Ok(()) => {
            registered = Some(m.add_socket(&s.id, &sink));
            let (b, sid, mm, cc) = (board.clone(), s.id.clone(), m.clone(), c.clone());
            let ended = move || -> Option<u16> {
                if !auth::session_alive(&b.db(), &sid).unwrap_or(false) {
                    return Some(WS_CLOSE_SIGNED_OUT);
                }
                if mm.get(&sid).is_some_and(|now| Arc::ptr_eq(&now, &cc)) { None } else { Some(WS_CLOSE_NONE) }
            };
            // FR-010: typing counts as activity; a resize, focus or mouse report does not.
            let ck = c.clone();
            let key_pressed = move || *lk(&ck.last_key) = epoch();
            with_gate(&req, termbridge::bridge(rx, &sink, &viewer, &ended, Some(&key_pressed))).await
        }
    };
    if let Some(id) = registered {
        m.discard_socket(&s.id, id);
    }
    let code = if auth::session_alive(&board.db(), &s.id).unwrap_or(false) { code } else { WS_CLOSE_SIGNED_OUT };
    tokio::join!(close_ws(&sink, code), viewer.close());
}
