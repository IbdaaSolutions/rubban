//! owner: service-core agent
//!
//! The board service (port of service/app.py): HTTP + WebSocket API, the built board, the public
//! catalogue. Every route except sign-in, the setup link's, the public catalogue and static
//! assets requires a signed-in session, and every authenticated route authorises exactly once.
//!
//! # Contract for the other service porters
//!
//! * State: handlers take `State(board): State<AppState>` (`AppState = Arc<Board>`).
//!   `board.db()` locks the one SQLite connection (a `std::sync::MutexGuard`: never hold it
//!   across `.await`; wrap long work in `tokio::task::spawn_blocking` with `board.clone()`).
//!   `board.service()` reads the service config, `board.set_service(new)` replaces it.
//! * Your own per-service state (Python Board fields `terminal`, `console`, `composer`,
//!   `uploads`, `prs`, `partner_locks`) lives in the board's type map:
//!   `board.ext::<T>()` (get or create a `T: Default`), `board.ext_get::<T>()`,
//!   `board.ext_set(Arc<T>)`. Define the type in your own module.
//! * Requests: take `req: Req` (an extractor: headers, peer, query, cookies) and call
//!   `let s = req.guard(&board, Some(Action::X), write, target)?;` — sign-in, CSRF for writes,
//!   authorise, reset barrier, exactly as Python's `guard`. `None` action + later `allowed(&s, ..)`.
//!   Bodies: take `body: Bytes` and `json_object(&body)`, or `body: Body` and
//!   `capped_json(body, limit).await` (Err(BodyTooLarge) past the limit).
//! * Errors: return `ApiResult` (= `Result<Response, ApiError>`); `error(404, "not_found",
//!   json!({}))` or `err(404, "not_found")` gives FastAPI's `{"error": {"code", "params"}}`.
//!   `?` on rusqlite / StoreError / anyhow gives a 500 `internal`.
//! * Routes: each of `routes_conversation`, `routes_projects`, `ticket_routes` must export
//!   `pub fn routes() -> Router<AppState>`; `create_app` merges them, plus `terminal::routes()`
//!   when a `Terminals` is in the type map and `console::routes()` when a `ConsoleManager` is
//!   (else the console's "off" answers). `runner` attaches those at start (`deps::attach_services`).
//! * Live pushes: `crate::live::{broadcast, push_conversation, broadcast_summaries, ...}`.

use std::any::{Any, TypeId};
use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, RwLock, RwLockReadGuard};
use std::time::Instant;

use axum::Router;
use axum::body::{Body, Bytes};
use axum::extract::{FromRequestParts, Path as AxPath, State};
use axum::http::request::Parts;
use axum::http::{HeaderMap, HeaderName, HeaderValue, Method, StatusCode, header};
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use chrono::TimeDelta;
use futures::StreamExt;
use rubban_core::config::models::{self as cfg, Service, Workspace};
use rubban_core::paths::Locations;
use rubban_core::store::{db, repo, reset};
use rubban_core::{launch::lock, messages, versioncheck};
use rusqlite::Connection;
use serde_json::{Map, Value, json};

use crate::access::{self, Access};
use crate::auth::{self, Session, User};
use crate::authz::{Action, authorize};
use crate::live::{self, Live};
use crate::proxyheaders::{self, Origin};
use crate::remote::RemoteControl;

pub mod deps;
mod more;

pub const COOKIE: &str = "rubban_session";
pub const CSRF_HEADER: &str = "x-rubban-csrf";
pub const WS_CLOSE_FORBIDDEN: u16 = 4403;
/// Overview shows the newest few replies across the projects it names.
pub const REPLIES_SHOWN: usize = 5;
pub const REPLY_PROJECTS_MAX: usize = 200;
pub const REPLY_CHARS: usize = 200;
/// The word the danger zone asks the owner to type, per locale (the board's catalogue).
pub const DANGER_CONFIRM_KEY: &str = "board:danger.confirm_word";
/// The lead's mention for every member.
pub const ROOM_EVERYONE: &str = "all";
/// PUT …/brief body cap.
pub const BRIEF_BODY_MAX: usize = 64 * 1024;
pub const PROMPT_BODY_MAX: usize = 64 * 1024;
/// GET /api/v1/attachments/{id}: shown as an image, never run, guessed or kept.
pub const ATTACHMENT_HEADERS: &[(&str, &str)] = &[
    ("X-Content-Type-Options", "nosniff"),
    ("Content-Disposition", "inline"),
    ("Cache-Control", "private, no-store"),
    ("Content-Security-Policy", "default-src 'none'; img-src 'self'; sandbox"),
];

/// Where the built board is served from: `RUBBAN_STATIC_DIR`, else (debug builds only) the
/// Python package's `src/rubban/service/static` in the source tree, else `static` next to the
/// executable. A release binary carries no path from the machine that built it.
pub fn static_dir() -> PathBuf {
    if let Some(d) = std::env::var_os("RUBBAN_STATIC_DIR").filter(|v| !v.is_empty()) {
        return PathBuf::from(d);
    }
    #[cfg(debug_assertions)]
    {
        let src = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../../src/rubban/service/static");
        if src.is_dir() {
            return src;
        }
    }
    #[cfg(target_os = "macos")]
    if let Some(bundled) = bundle_static() {
        return bundled;
    }
    std::env::current_exe().ok().and_then(|e| e.parent().map(|p| p.join("static"))).unwrap_or_else(|| PathBuf::from("static"))
}

/// Inside a macOS app bundle (the real program sits in `…/Contents/MacOS`, whatever link
/// started it) the board lives in `Contents/Resources/static`. Nowhere else is looked at.
#[cfg(target_os = "macos")]
fn bundle_static() -> Option<PathBuf> {
    let exe = std::env::current_exe().ok()?.canonicalize().ok()?;
    let programs = exe.parent()?;
    let contents = programs.parent()?;
    if programs.file_name()? != "MacOS" || contents.file_name()? != "Contents" {
        return None;
    }
    let board = contents.join("Resources").join("static");
    board.is_dir().then_some(board)
}

// --- Board ---------------------------------------------------------------------------------

type Ext = Arc<dyn Any + Send + Sync>;

/// The service's state (Python `Board` dataclass).
pub struct Board {
    conn: parking_lot::ReentrantMutex<Connection>,
    pub locs: Locations,
    service: RwLock<Service>,
    /// Remote Control per launch, from its hooks, shared with the ingest.
    pub remote: RemoteControl,
    /// The open live WebSockets (Python `live`, `owners`, `room_seen`, `views`, `ticket_views`).
    pub live: Live,
    /// The access gate's state (peer record, open WebSockets).
    pub access: Access,
    /// A reset found cut short at start ("interrupted" / "finished").
    pub reset_note: Mutex<Option<String>>,
    /// Set by "Restart server now": the serve loop stops and the process restarts in place.
    pub restart: Mutex<Option<Box<dyn Fn() + Send + Sync>>>,
    /// The settings file's mtime as the serve loop last applied it; None = reload next tick.
    pub settings_seen: Mutex<Option<f64>>,
    claude: Mutex<(Option<Instant>, Option<Vec<u32>>)>,
    claude_refreshing: AtomicBool,
    ext: Mutex<HashMap<TypeId, Ext>>,
    me: std::sync::Weak<Board>,
}

/// A held database connection (see [`Board::db`]).
pub type DbGuard<'a> = parking_lot::ReentrantMutexGuard<'a, Connection>;

pub type AppState = Arc<Board>;

/// What a connection says about itself: the peer and the local address it reached (Python
/// `request.client` and `scope["server"]`). Serve with
/// `into_make_service_with_connect_info::<Conn>()`.
#[derive(Debug, Clone, Copy)]
pub struct Conn {
    pub remote: std::net::SocketAddr,
    pub local: Option<std::net::SocketAddr>,
}

impl axum::extract::connect_info::Connected<axum::serve::IncomingStream<'_, tokio::net::TcpListener>> for Conn {
    fn connect_info(stream: axum::serve::IncomingStream<'_, tokio::net::TcpListener>) -> Self {
        Conn { remote: *stream.remote_addr(), local: stream.io().local_addr().ok() }
    }
}

/// The TCP peer and local address of a request (from `Conn`, or a plain `SocketAddr`).
pub fn conn_of(ext: &axum::http::Extensions) -> (String, Option<std::net::SocketAddr>) {
    if let Some(c) = ext.get::<axum::extract::ConnectInfo<Conn>>() {
        return (c.0.remote.ip().to_string(), c.0.local);
    }
    let peer = ext.get::<axum::extract::ConnectInfo<std::net::SocketAddr>>().map(|c| c.0.ip().to_string()).unwrap_or_default();
    (peer, None)
}

impl Board {
    pub fn new(conn: Connection, locs: Locations, service: Service) -> Arc<Board> {
        Arc::new_cyclic(|weak: &std::sync::Weak<Board>| {
            let w = weak.clone();
            let remote = RemoteControl::new(Box::new(move || {
                w.upgrade().is_some_and(|b| versioncheck::supports("bridge_env", b.claude_version().as_deref()))
            }));
            Board {
                conn: parking_lot::ReentrantMutex::new(conn),
                locs,
                service: RwLock::new(service),
                remote,
                live: Live::default(),
                access: Access::default(),
                reset_note: Mutex::new(None),
                restart: Mutex::new(None),
                settings_seen: Mutex::new(None),
                claude: Mutex::new((None, None)),
                claude_refreshing: AtomicBool::new(false),
                ext: Mutex::new(HashMap::new()),
                me: weak.clone(),
            }
        })
    }

    /// The one SQLite connection. Never hold the guard across an `.await`.
    /// The one SQLite connection. Re-entrant on the same thread, as Python's single shared
    /// connection was: a guard held by a caller (e.g. in a `match`/`if let` scrutinee, which Rust
    /// keeps alive for the whole block) never deadlocks a nested `db()` call.
    pub fn db(&self) -> DbGuard<'_> {
        self.conn.lock()
    }

    pub fn service(&self) -> RwLockReadGuard<'_, Service> {
        self.service.read().unwrap_or_else(|p| p.into_inner())
    }

    pub fn set_service(&self, service: Service) {
        *self.service.write().unwrap_or_else(|p| p.into_inner()) = service;
    }

    pub fn trusted(&self) -> Vec<cfg::Network> {
        proxyheaders::networks(&self.service().trusted_proxies)
    }

    /// Per-porter state: get or create a `T`.
    pub fn ext<T: Any + Send + Sync + Default>(&self) -> Arc<T> {
        let mut m = self.ext.lock().unwrap_or_else(|p| p.into_inner());
        let e = m.entry(TypeId::of::<T>()).or_insert_with(|| Arc::new(T::default()) as Ext).clone();
        e.downcast::<T>().expect("ext type")
    }

    pub fn ext_get<T: Any + Send + Sync>(&self) -> Option<Arc<T>> {
        self.ext.lock().unwrap_or_else(|p| p.into_inner()).get(&TypeId::of::<T>()).cloned().map(|e| e.downcast::<T>().expect("ext type"))
    }

    pub fn ext_set<T: Any + Send + Sync>(&self, value: Arc<T>) {
        self.ext.lock().unwrap_or_else(|p| p.into_inner()).insert(TypeId::of::<T>(), value as Ext);
    }

    /// The installed Claude Code's version: read once, then refreshed every minute in the
    /// background so a slow `claude --version` never stalls a request.
    pub fn claude_version(&self) -> Option<Vec<u32>> {
        let (at, found) = self.claude.lock().unwrap_or_else(|p| p.into_inner()).clone();
        let Some(at) = at else {
            self.refresh_claude();
            return self.claude.lock().unwrap_or_else(|p| p.into_inner()).1.clone();
        };
        if at.elapsed().as_secs() > 60
            && !self.claude_refreshing.swap(true, Ordering::SeqCst)
            && let Some(b) = self.me.upgrade()
        {
            std::thread::spawn(move || b.refresh_claude());
        }
        found
    }

    fn refresh_claude(&self) {
        // Cleared on the way out whatever happens, so a failed refresh is tried again.
        struct Done<'a>(&'a AtomicBool);
        impl Drop for Done<'_> {
            fn drop(&mut self) {
                self.0.store(false, Ordering::SeqCst);
            }
        }
        let _done = Done(&self.claude_refreshing);
        let found = versioncheck::check_tool("claude").found;
        *self.claude.lock().unwrap_or_else(|p| p.into_inner()) = (Some(Instant::now()), found);
    }

    /// `project`'s definition; without one, the oldest running project (the default view).
    pub fn workspace(&self, project: Option<&str>) -> Option<Workspace> {
        let name = match project.filter(|p| !p.is_empty()) {
            Some(p) => p.to_string(),
            None => lock::holder(&self.locs)?,
        };
        if !cfg::slug_re().is_match(&name) {
            return None;
        }
        cfg::load_workspace(&self.locs.workspaces().join(format!("{name}.toml")), Some(&self.locs)).ok()
    }

    /// Every configured project, sorted.
    pub fn projects(&self) -> Vec<String> {
        let Ok(rd) = std::fs::read_dir(self.locs.workspaces()) else { return vec![] };
        let mut out: Vec<String> = rd
            .flatten()
            .filter_map(|e| {
                let p = e.path();
                (p.extension().is_some_and(|x| x == "toml")).then(|| p.file_stem()?.to_str().map(str::to_string)).flatten()
            })
            .filter(|n| cfg::slug_re().is_match(n))
            .collect();
        out.sort();
        out
    }

    /// The projects Home lists: archived ones left out; with `archived`, only those.
    pub fn active_projects(&self, archived: bool) -> Vec<String> {
        let active: std::collections::HashSet<String> = cfg::list_workspaces(&self.locs, false).into_iter().collect();
        self.projects().into_iter().filter(|n| active.contains(n) != archived).collect()
    }
}

// --- errors --------------------------------------------------------------------------------

/// A JSON error response: `{"error": {"code": ..., "params": {...}}}` with extra headers.
#[derive(Debug)]
pub struct ApiError {
    pub status: StatusCode,
    pub code: String,
    pub params: Value,
    pub headers: Vec<(HeaderName, HeaderValue)>,
}

impl ApiError {
    pub fn header(mut self, name: &str, value: &str) -> Self {
        if let (Ok(n), Ok(v)) = (HeaderName::try_from(name), HeaderValue::try_from(value)) {
            self.headers.push((n, v));
        }
        self
    }
}

impl IntoResponse for ApiError {
    fn into_response(self) -> Response {
        let params = if self.params.is_object() { self.params } else { json!({}) };
        let mut resp = (self.status, axum::Json(json!({"error": {"code": self.code, "params": params}}))).into_response();
        for (n, v) in self.headers {
            resp.headers_mut().insert(n, v);
        }
        resp
    }
}

/// Errors carry stable codes; the board turns them into catalogue text.
pub fn error(status: u16, code: &str, params: Value) -> ApiError {
    ApiError { status: StatusCode::from_u16(status).unwrap_or(StatusCode::INTERNAL_SERVER_ERROR), code: code.into(), params, headers: vec![] }
}

pub fn err(status: u16, code: &str) -> ApiError {
    error(status, code, json!({}))
}

pub type ApiResult<T = Response> = Result<T, ApiError>;

fn internal(e: impl std::fmt::Display) -> ApiError {
    tracing::error!("internal error: {e}");
    err(500, "internal")
}

impl From<rusqlite::Error> for ApiError {
    fn from(e: rusqlite::Error) -> Self {
        internal(e)
    }
}
impl From<db::StoreError> for ApiError {
    fn from(e: db::StoreError) -> Self {
        internal(e)
    }
}
impl From<anyhow::Error> for ApiError {
    fn from(e: anyhow::Error) -> Self {
        internal(e)
    }
}
impl From<tokio::task::JoinError> for ApiError {
    fn from(e: tokio::task::JoinError) -> Self {
        internal(e)
    }
}

/// `JSONResponse(value)` with status 200.
pub fn ok_json(value: Value) -> Response {
    axum::Json(value).into_response()
}

pub fn json_status(status: u16, value: Value) -> Response {
    (StatusCode::from_u16(status).unwrap_or(StatusCode::OK), axum::Json(value)).into_response()
}

// --- bodies --------------------------------------------------------------------------------

/// The body as a JSON object, or None when it is not valid JSON or not an object.
pub fn json_object(body: &[u8]) -> Option<Map<String, Value>> {
    match serde_json::from_slice::<Value>(body) {
        Ok(Value::Object(m)) => Some(m),
        _ => None,
    }
}

#[derive(Debug, thiserror::Error)]
#[error("body too large")]
pub struct BodyTooLarge;

/// The body, read in chunks and refused past `limit` bytes whatever the headers claim.
pub async fn capped_body(body: Body, limit: usize) -> Result<Vec<u8>, BodyTooLarge> {
    let mut data = Vec::new();
    let mut stream = body.into_data_stream();
    while let Some(chunk) = stream.next().await {
        // A body cut short is refused, never handled as if it were the whole body.
        let Ok(chunk) = chunk else { return Err(BodyTooLarge) };
        data.extend_from_slice(&chunk);
        if data.len() > limit {
            return Err(BodyTooLarge);
        }
    }
    Ok(data)
}

/// `json_object` with `capped_body` in front.
pub async fn capped_json(body: Body, limit: usize) -> Result<Option<Map<String, Value>>, BodyTooLarge> {
    Ok(json_object(&capped_body(body, limit).await?))
}

// --- requests ------------------------------------------------------------------------------

/// What a route needs of its request besides the body (an extractor).
#[derive(Clone)]
pub struct Req {
    pub method: Method,
    pub headers: HeaderMap,
    /// The TCP peer's address ("" when unknown).
    pub peer: String,
    /// The local address the connection reached.
    pub local: Option<std::net::SocketAddr>,
    pub path: String,
    pub query: HashMap<String, String>,
    /// The access gate's handle for a WebSocket upgrade.
    pub ws_gate: Option<Arc<access::WsGate>>,
}

impl<S: Send + Sync> FromRequestParts<S> for Req {
    type Rejection = std::convert::Infallible;

    async fn from_request_parts(parts: &mut Parts, _state: &S) -> Result<Self, Self::Rejection> {
        let (peer, local) = conn_of(&parts.extensions);
        let query = parts
            .uri
            .query()
            .map(|q| form_pairs(q).into_iter().fold(HashMap::new(), |mut m, (k, v)| {
                m.entry(k).or_insert(v);
                m
            }))
            .unwrap_or_default();
        Ok(Req {
            method: parts.method.clone(),
            headers: parts.headers.clone(),
            peer,
            local,
            path: parts.uri.path().to_string(),
            query,
            ws_gate: parts.extensions.get::<Arc<access::WsGate>>().cloned(),
        })
    }
}

/// application/x-www-form-urlencoded pairs (query strings).
pub fn form_pairs(q: &str) -> Vec<(String, String)> {
    fn dec(s: &str) -> String {
        let s = s.replace('+', " ");
        let b = s.as_bytes();
        let mut out = Vec::with_capacity(b.len());
        let mut i = 0;
        while i < b.len() {
            if b[i] == b'%'
                && i + 2 < b.len() + 0
                && let Ok(v) = u8::from_str_radix(std::str::from_utf8(&b[i + 1..i + 3]).unwrap_or("zz"), 16)
            {
                out.push(v);
                i += 3;
                continue;
            }
            out.push(b[i]);
            i += 1;
        }
        String::from_utf8_lossy(&out).into_owned()
    }
    q.split('&').filter(|p| !p.is_empty()).map(|p| {
        let (k, v) = p.split_once('=').unwrap_or((p, ""));
        (dec(k), dec(v))
    }).collect()
}

impl Req {
    pub fn header(&self, name: &str) -> Option<&str> {
        self.headers.get(name).and_then(|v| v.to_str().ok())
    }

    pub fn query_param(&self, name: &str) -> Option<&str> {
        self.query.get(name).map(String::as_str)
    }

    /// The cookie `name`; sent twice, the last one counts (as Starlette's parser).
    pub fn cookie(&self, name: &str) -> Option<String> {
        let mut found = None;
        for v in self.headers.get_all(header::COOKIE) {
            let Ok(v) = v.to_str() else { continue };
            for part in v.split(';') {
                if let Some((k, val)) = part.trim().split_once('=')
                    && k.trim() == name
                {
                    found = Some(val.trim().trim_matches('"').to_string());
                }
            }
        }
        found
    }

    /// Lower-cased headers, repeats joined (the access gate's form).
    pub fn header_map(&self) -> HashMap<String, String> {
        access::header_map(&self.headers)
    }

    /// What the original request looked like (trusted proxies' forwarded headers applied).
    pub fn origin(&self, board: &Board) -> Origin {
        let host = self.header("host").unwrap_or("");
        proxyheaders::resolve(&self.peer, "http", host, &self.header_map(), &board.trusted())
    }

    pub fn session(&self, board: &Board) -> Option<Session> {
        auth::session_for(&board.db(), self.cookie(COOKIE).as_deref()).ok().flatten()
    }

    /// Signed in (and the CSRF header for a change), then `action` authorised on `target`.
    /// `None` only for a route that authorises itself later with `allowed`.
    pub fn guard(&self, board: &Board, action: Option<Action>, write: bool, target: Option<&str>) -> ApiResult<Session> {
        let Some(session) = self.session(board) else { return Err(err(401, "signed_out")) };
        if write && !auth::csrf_ok(&session, self.header(CSRF_HEADER)) {
            return Err(err(403, "csrf"));
        }
        if let Some(a) = action
            && !authorize(&session.user, a, target)
        {
            return Err(err(403, "forbidden"));
        }
        if write && reset::in_progress(&board.locs) {
            return Err(err(503, "resetting"));
        }
        Ok(session)
    }

    /// The project a board request is about: `?project=`, else the default view.
    pub fn viewed(&self, board: &Board) -> Option<Workspace> {
        board.workspace(self.query_param("project"))
    }

    /// Whether this viewer may "Open on this computer": the owner's setting and a raw loopback
    /// peer that is no trusted proxy.
    pub fn opens_locally(&self, board: &Board) -> bool {
        if !board.service().board.open_locally {
            return false;
        }
        let Some(ip) = cfg::canonical_ip(&self.peer) else { return false };
        ip.is_loopback() && !proxyheaders::trusted_peer(&self.peer, &board.trusted())
    }
}

/// The one `authorize` of a route that first had to look up its target.
pub fn allowed(s: &Session, action: Action, target: Option<&str>) -> ApiResult<()> {
    if authorize(&s.user, action, target) { Ok(()) } else { Err(err(403, "forbidden")) }
}

/// A launch's one-off Remote Control choice (D-27).
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum RemoteControlChoice {
    /// left out: follow the settings
    Follow,
    /// true or false
    Switch(bool),
    /// on, with this title (trimmed)
    Named(String),
}

/// `remote_control` (true, false or left out) and `remote_control_name` (titles the session and
/// turns it on); a refusal is the error to send.
pub fn launch_remote_control(body: &Map<String, Value>) -> ApiResult<RemoteControlChoice> {
    let on = body.get("remote_control").filter(|v| !v.is_null());
    let name = body.get("remote_control_name").filter(|v| !v.is_null());
    if on.is_some_and(|v| !v.is_boolean()) || name.is_some_and(|v| !v.is_string()) {
        return Err(err(400, "bad_request"));
    }
    let Some(name) = name.and_then(Value::as_str) else {
        return Ok(on.and_then(Value::as_bool).map(RemoteControlChoice::Switch).unwrap_or(RemoteControlChoice::Follow));
    };
    if on == Some(&Value::Bool(false)) {
        return Err(err(400, "rc_name_without_remote_control"));
    }
    rc_name(name).map(RemoteControlChoice::Named)
}

/// A Remote Control title, trimmed, or the refusal to send.
pub fn rc_name(name: &str) -> ApiResult<String> {
    if let Some(problem) = rubban_launch::argv::remote_control_name_problem(name) {
        return Err(error(400, problem, json!({"max": rubban_launch::argv::REMOTE_CONTROL_NAME_MAX})));
    }
    Ok(name.trim().to_string())
}

/// The one guard of every 007 route: is the project's tool on? Off answers 404.
pub fn tool_on(ws: Option<&Workspace>, name: &str) -> bool {
    ws.is_some_and(|w| w.board.tools.on(name))
}

/// `tools` in a settings change: known names only, each a real boolean.
pub fn tool_switches(tools: &Value) -> bool {
    let Some(m) = tools.as_object() else { return false };
    m.iter().all(|(k, v)| cfg::TOOL_NAMES.contains(&k.as_str()) && v.is_boolean())
}

/// A board edit of `[tickets]`: only the switch, the limit and the auto-close days.
pub fn ticket_settings(value: &Value) -> bool {
    let Some(v) = value.as_object().filter(|v| !v.is_empty()) else { return false };
    if v.keys().any(|k| !["lead_may_add_agents", "folder_limit", "auto_close_days"].contains(&k.as_str())) {
        return false;
    }
    // null: as the server says
    let switch_ok = v.get("lead_may_add_agents").is_none_or(|s| s.is_null() || s.is_boolean());
    let limit_ok = v.get("folder_limit").is_none_or(|l| l.is_i64() || l.is_u64());
    let days_ok = v.get("auto_close_days").is_none_or(|d| d.is_null() || d.is_i64() || d.is_u64());
    switch_ok && days_ok && limit_ok
}

/// A removed project whose records are kept (`GET /removed-projects`).
pub fn removed_project_json(r: &repo::RemovedProject) -> Value {
    let expires = r.history_max_age_days.and_then(|days| {
        db::py::fromisoformat(&r.removed_at).map(|at| db::py::isoformat(&(at + TimeDelta::days(days))))
    });
    json!({"name": r.name, "prefix": r.prefix, "removed_at": r.removed_at, "expires_at": expires})
}

/// The active locales with their direction and native name (`GET /api/v1/locales`).
pub fn active_locales() -> Vec<Value> {
    messages::active_locales()
        .into_iter()
        .filter_map(|code| {
            let meta = messages::meta(&code)?;
            let s = |k: &str, d: &str| meta.get(k).and_then(Value::as_str).unwrap_or(d).to_string();
            Some(json!({"code": code, "dir": s("dir", "ltr"), "native_name": s("native_name", &code)}))
        })
        .collect()
}

fn locale_codes() -> Vec<String> {
    active_locales().iter().filter_map(|l| l["code"].as_str().map(str::to_string)).collect()
}

// --- the app -------------------------------------------------------------------------------

/// Startup chores Python's `create_app` does before serving (sweeps, interrupted resets).
pub fn prepare(board: &Board) {
    let conn = board.db();
    if let Err(e) = crate::attachments::sweep_unsent(&conn, &board.locs, None, true) {
        tracing::warn!("unsent uploads were not swept: {e}");
    }
    let _ = repo::release_sending_file_notes(&conn);
    match reset::finish_interrupted(&conn, &board.locs) {
        Ok(note) => *board.reset_note.lock().unwrap_or_else(|p| p.into_inner()) = note.map(str::to_string),
        Err(e) => {
            tracing::warn!("an interrupted reset was not finished: {e}");
            *board.reset_note.lock().unwrap_or_else(|p| p.into_inner()) = Some("interrupted".into());
        }
    }
    if let Some(n) = board.reset_note.lock().unwrap_or_else(|p| p.into_inner()).as_deref() {
        tracing::warn!("reset: an interrupted reset was {n}");
    }
    drop(conn);
    // A rename an interruption left is finished before anything reads names (never fatal).
    let _ = crate::manage::finish_interrupted_renames(&board.locs, None);
}

async fn security_headers(req: axum::extract::Request, next: axum::middleware::Next) -> Response {
    let mut resp = next.run(req).await;
    let h = resp.headers_mut();
    for (k, v) in [("x-content-type-options", "nosniff"), ("referrer-policy", "no-referrer"), ("x-frame-options", "SAMEORIGIN")] {
        if !h.contains_key(k) {
            h.insert(HeaderName::from_static(k), HeaderValue::from_static(v));
        }
    }
    resp
}

pub fn create_app(board: AppState) -> Router {
    prepare(&board);
    let routes: Router<AppState> = Router::new()
        .route("/api/v1/auth/methods", get(methods))
        .route("/api/v1/auth/login", post(login))
        .route("/api/v1/setup/owner", post(setup_owner))
        .route(crate::setup::PATH, get(setup_page))
        .route("/api/v1/locales", get(locales))
        .route("/i18n/{locale}/{file}", get(catalogue))
        .route("/api/v1/auth/logout", post(logout))
        .route("/api/v1/me", get(me).patch(update_me))
        .route("/api/v1/about", get(about))
        .route("/api/v1/workspace", get(workspace))
        .route("/api/v1/cards", get(cards))
        .route("/api/v1/cards/{card_id}/opened", post(opened))
        .merge(crate::server_routes::routes())
        .merge(crate::updates_routes::routes())
        .merge(more::routes())
        .merge(if board.ext_get::<crate::console::ConsoleManager>().is_some() { crate::console::routes() } else { more::console_off_routes() })
        .merge(if deps::terminal_on(&board) { crate::terminal::routes() } else { Router::new() })
        .merge(crate::routes_conversation::routes())
        .merge(crate::routes_projects::routes())
        .merge(crate::ticket_routes::routes())
        .fallback(more::static_files);
    routes
        .layer(axum::middleware::from_fn(security_headers))
        .layer(axum::middleware::from_fn_with_state(board.clone(), access::gate))
        .with_state(board)
}

fn throttled(wait: i64) -> ApiError {
    error(429, "throttled", json!({"seconds": wait})).header("retry-after", &wait.to_string())
}

async fn methods() -> Response {
    ok_json(json!({"methods": auth::METHODS}))
}

fn str_field(body: &Map<String, Value>, key: &str) -> String {
    match body.get(key) {
        None => String::new(),
        Some(Value::String(s)) => s.clone(),
        Some(v) => v.to_string(),
    }
}

async fn login(State(board): State<AppState>, req: Req, body: Bytes) -> ApiResult {
    let origin = req.origin(&board);
    let body = json_object(&body).ok_or_else(|| err(400, "bad_request"))?;
    let username = str_field(&body, "username");
    let password = str_field(&body, "password");
    let keys = vec![format!("user:{}", auth::normalise(&username)), format!("addr:{}", origin.client)];
    let wait = auth::throttled_for(&board.db(), &keys)?;
    if wait > 0 {
        return Err(throttled(wait));
    }
    // Argon2 is deliberately slow: off the async workers.
    let b = board.clone();
    let user = tokio::task::spawn_blocking(move || auth::authenticate_with(|| b.db(), &username, &password)).await??;
    let Some(user) = user else {
        let (max, backoff) = { let s = board.service(); (s.auth.max_failures, s.auth.backoff_seconds) };
        auth::record_failure(&board.db(), &keys, max, backoff)?;
        return Err(err(401, "bad_credentials"));
    };
    auth::clear_failures(&board.db(), &keys)?;
    signed_in(&board, &user, &origin, Map::new(), 200)
}

/// A new sign-in session for `user`: its cookie, and its CSRF token in the body.
pub fn signed_in(board: &Board, user: &User, origin: &Origin, mut body: Map<String, Value>, status: u16) -> ApiResult {
    let hours = board.service().session.lifetime_hours;
    let lifetime = TimeDelta::hours(hours);
    let (token, session) = auth::start_session(&board.db(), user, lifetime, &origin.client)?;
    body.insert("csrf".into(), Value::String(session.csrf_token));
    let mut resp = json_status(status, Value::Object(body));
    let secure = if origin.scheme == "https" { "; Secure" } else { "" };
    let cookie = format!("{COOKIE}={token}; HttpOnly; Max-Age={}; Path=/; SameSite=strict{secure}", lifetime.num_seconds());
    resp.headers_mut().append(header::SET_COOKIE, HeaderValue::from_str(&cookie).expect("cookie"));
    Ok(resp)
}

async fn setup_owner(State(board): State<AppState>, req: Req, body: Bytes) -> ApiResult {
    let origin = req.origin(&board);
    let body = json_object(&body).ok_or_else(|| err(400, "bad_request"))?;
    let keys = vec![format!("addr:{}", origin.client)];
    let wait = auth::throttled_for(&board.db(), &keys)?;
    if wait > 0 {
        return Err(throttled(wait));
    }
    let secret = body.get("secret").cloned().unwrap_or(Value::Null);
    if !crate::setup::valid(&board.db(), &secret)? {
        let (max, backoff) = { let s = board.service(); (s.auth.max_failures, s.auth.backoff_seconds) };
        auth::record_failure(&board.db(), &keys, max, backoff)?;
        return Err(err(403, "setup_invalid"));
    }
    if crate::setup::owner_exists(&board.db())? {
        return Err(err(409, "owner_exists"));
    }
    let (Some(Value::String(username)), Some(Value::String(password))) = (body.get("username"), body.get("password")) else {
        return Err(err(400, "bad_request"));
    };
    if auth::normalise(username).is_empty() {
        return Err(err(400, "username_required"));
    }
    if password.chars().count() < auth::MIN_PASSWORD {
        return Err(error(400, "password_too_short", json!({"min": auth::MIN_PASSWORD})));
    }
    let pw = password.clone();
    let hashed = tokio::task::spawn_blocking(move || auth::hash_password(&pw)).await?;
    let user = match crate::setup::create_owner(&board.db(), &secret, username, &hashed) {
        Ok(u) => u,
        Err(crate::setup::SetupError::Invalid) => return Err(err(403, "setup_invalid")),
        Err(crate::setup::SetupError::OwnerExists) => return Err(err(409, "owner_exists")),
        Err(crate::setup::SetupError::UserExists) => return Err(err(409, "user_exists")),
        Err(crate::setup::SetupError::Sqlite(e)) => return Err(e.into()),
        Err(crate::setup::SetupError::Store(e)) => return Err(e.into()),
    };
    auth::clear_failures(&board.db(), &keys)?;
    let mut out = Map::new();
    out.insert(
        "user".into(),
        json!({"id": user.id, "username": user.username, "display_name": user.display_name, "is_owner": user.is_owner}),
    );
    signed_in(&board, &user, &origin, out, 201)
}

async fn setup_page() -> Response {
    board_index(&[("referrer-policy", "no-referrer"), ("cache-control", "no-store")]).await
}

/// The built board's index.html (503 `board_not_built` when missing).
pub async fn board_index(headers: &[(&'static str, &'static str)]) -> Response {
    let index = static_dir().join("index.html");
    let mut resp = match tokio::fs::read(&index).await {
        Ok(bytes) => ([(header::CONTENT_TYPE, "text/html; charset=utf-8")], bytes).into_response(),
        Err(_) => err(503, "board_not_built").into_response(),
    };
    for (k, v) in headers {
        resp.headers_mut().insert(HeaderName::from_static(k), HeaderValue::from_static(v));
    }
    resp
}

async fn locales() -> Response {
    ok_json(json!({"locales": active_locales(), "source": messages::SOURCE_LOCALE}))
}

async fn catalogue(AxPath((locale, file)): AxPath<(String, String)>) -> ApiResult {
    let Some(namespace) = file.strip_suffix(".json") else { return Err(err(404, "not_found")) };
    let alnum = |s: &str| !s.is_empty() && s.chars().all(char::is_alphanumeric);
    if !alnum(&locale.replace('-', "")) || !alnum(namespace) || namespace.starts_with('_') {
        return Err(err(404, "not_found"));
    }
    if !locale_codes().contains(&locale) {
        return Err(err(404, "not_found"));
    }
    let text = messages::catalogue_text(&locale, namespace).ok_or_else(|| err(404, "not_found"))?;
    Ok(([(header::CONTENT_TYPE, "application/json"), (header::CACHE_CONTROL, "no-cache")], text).into_response())
}

async fn logout(State(board): State<AppState>, req: Req) -> ApiResult {
    let s = req.guard(&board, Some(Action::SessionEnd), true, None)?;
    auth::end_session(&board.db(), &s.id)?;
    live::close_sessions(&board, &[s.id.clone()]).await;
    let mut resp = ok_json(json!({"ok": true}));
    resp.headers_mut().append(
        header::SET_COOKIE,
        HeaderValue::from_static("rubban_session=\"\"; expires=Thu, 01 Jan 1970 00:00:00 GMT; Max-Age=0; Path=/; SameSite=lax"),
    );
    Ok(resp)
}

/// The rub console's switch for the owner: "on", "off" or "unavailable". The console porter
/// registers a `ConsoleSwitch` in the board's type map; without one the console is off.
pub struct ConsoleSwitch(pub Box<dyn Fn() -> &'static str + Send + Sync>);

async fn me(State(board): State<AppState>, req: Req) -> ApiResult {
    let s = req.guard(&board, Some(Action::MeRead), false, None)?;
    let u = &s.user;
    let mut out = json!({
        "id": u.id, "username": u.username, "display_name": u.display_name, "locale": u.locale,
        "theme": u.theme, "palette": u.palette, "comic": u.comic, "halo": u.halo,
        "is_owner": u.is_owner, "csrf": s.csrf_token, "local": req.opens_locally(&board),
    });
    if u.is_owner {
        let switch = board.ext_get::<ConsoleSwitch>().map(|c| (c.0)()).unwrap_or("off");
        out["console"] = json!(switch);
    }
    Ok(ok_json(out))
}

async fn about(State(board): State<AppState>, req: Req) -> ApiResult {
    req.guard(&board, Some(Action::BoardRead), false, None)?;
    let b = board.clone();
    let found = tokio::task::spawn_blocking(move || b.claude_version()).await?;
    let minimum = versioncheck::minimum("claude").unwrap_or(&[]);
    let dotted = |v: &[u32]| v.iter().map(u32::to_string).collect::<Vec<_>>().join(".");
    Ok(ok_json(json!({
        "rubban": env!("CARGO_PKG_VERSION"),
        "claude": {
            "version": found.as_deref().map(dotted),
            "minimum": dotted(minimum),
            "meets": found.as_deref().map(|f| versioncheck::meets(f, minimum)),
        },
    })))
}

async fn update_me(State(board): State<AppState>, req: Req, body: Bytes) -> ApiResult {
    let s = req.guard(&board, Some(Action::MeUpdate), true, None)?;
    let body = json_object(&body).ok_or_else(|| err(400, "bad_request"))?;
    let opt_str = |k: &str| match body.get(k) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(v)) => Ok(Some(v.as_str())),
        _ => Err(err(400, "bad_request")),
    };
    let opt_bool = |k: &str| match body.get(k) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::Bool(v)) => Ok(Some(*v)),
        _ => Err(err(400, "bad_request")),
    };
    let (locale, theme, palette) = (opt_str("locale")?, opt_str("theme")?, opt_str("palette")?);
    let (comic, halo) = (opt_bool("comic")?, opt_bool("halo")?);
    if let Some(l) = locale
        && !locale_codes().iter().any(|c| c == l)
    {
        return Err(err(400, "unknown_locale"));
    }
    if theme.is_some_and(|t| !["system", "light", "dark"].contains(&t)) {
        return Err(err(400, "unknown_theme"));
    }
    if palette.is_some_and(|p| !["ember", "slate", "tide", "candy", "pop", "matrix"].contains(&p)) {
        return Err(err(400, "unknown_palette"));
    }
    auth::update_preferences(&board.db(), &s.user.id, auth::Preferences { locale, theme, palette, comic, halo })?;
    Ok(ok_json(json!({"ok": true})))
}

async fn workspace(State(board): State<AppState>, req: Req) -> ApiResult {
    req.guard(&board, Some(Action::BoardRead), false, None)?;
    let ws = req.viewed(&board);
    Ok(ok_json(live::workspace_json(&board, ws.as_ref())))
}

async fn cards(State(board): State<AppState>, req: Req) -> ApiResult {
    let s = req.guard(&board, Some(Action::BoardRead), false, None)?;
    let ws = req.viewed(&board);
    Ok(ok_json(json!({"cards": live::cards_for(&board, &s.user, ws.as_ref())})))
}

async fn opened(State(board): State<AppState>, req: Req, AxPath(card_id): AxPath<String>) -> ApiResult {
    let s = req.guard(&board, Some(Action::CardOpen), true, None)?;
    {
        let conn = board.db();
        if repo::get_launch(&conn, &card_id)?.is_none() {
            return Err(err(404, "not_found"));
        }
        repo::mark_opened(&conn, &s.user.id, &card_id)?;
    }
    live::broadcast(&board).await;
    Ok(ok_json(json!({"ok": true})))
}
