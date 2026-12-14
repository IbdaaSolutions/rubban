//! owner: service-core agent
//!
//! Server settings: listening, access and the record of recent peers (015 US3, US4). Owner
//! only (`Action::Setup`); every change needs the owner's password again. Changes are written
//! to `rubban.toml` (comments kept) and take effect at once, except listening, which applies
//! when the server restarts. Each change is logged (who and what, never the password).

use std::collections::BTreeSet;
use std::net::ToSocketAddrs;
use std::sync::LazyLock;
use std::time::{SystemTime, UNIX_EPOCH};

use axum::Router;
use axum::body::Bytes;
use axum::extract::State;
use axum::response::Response;
use axum::routing::{get, post, put};
use rubban_core::config::models::{self as cfg, ConfigError, Hosts, Listen, Service};
use rubban_core::config::service_file;
use rubban_core::hostos;
use rubban_core::store::reset;
use serde_json::{Map, Value, json};

use crate::access::MAX_PEERS;
use crate::app::{AppState, ApiError, ApiResult, Board, Req, err, error, json_object, json_status, ok_json};
use crate::auth::{self, Session};
use crate::authz::{Action, authorize};
use crate::runner;

pub const PEER_ACTIONS: &[&str] = &["trust", "untrust", "block", "unblock"];

/// When this process started: the board tells the new server from the old one by it.
pub static STARTED_AT: LazyLock<f64> =
    LazyLock::new(|| SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs_f64()).unwrap_or(0.0));

pub fn version() -> &'static str {
    env!("CARGO_PKG_VERSION")
}

/// What the running service listens on (`addresses`) or could not bind (`failed`).
pub fn bound(board: &Board, key: &str) -> Vec<(String, i64)> {
    let Ok(raw) = std::fs::read(runner::addresses_file(&board.locs)) else { return vec![] };
    let Ok(rec) = serde_json::from_slice::<Value>(&raw) else { return vec![] };
    rec.get(key)
        .and_then(Value::as_array)
        .map(|a| a.iter().filter_map(|p| Some((p.get(0)?.as_str()?.to_string(), p.get(1)?.as_i64()?))).collect())
        .unwrap_or_default()
}

/// One spelling per address: an IP canonical, a name as the address it resolves to first.
pub fn canonical_host(host: &str) -> String {
    if let Some(ip) = cfg::canonical_ip(host) {
        return ip.to_string();
    }
    match (host, 0u16).to_socket_addrs().ok().and_then(|mut a| a.next()) {
        Some(a) => cfg::canonical_ip(&a.ip().to_string()).map(|i| i.to_string()).unwrap_or_else(|| a.ip().to_string()),
        None => host.to_string(),
    }
}

fn hostport(host: &str, port: i64) -> String {
    if host.contains(':') { format!("[{host}]:{port}") } else { format!("{host}:{port}") }
}

/// The addresses a saved `listen` will bind ("private" expanded as at a start).
pub fn saved_hosts(listen: &Listen) -> Vec<String> {
    runner::listen_addresses(listen)
}

/// The TCP peer of this request, canonical.
pub fn requester(req: &Req) -> String {
    cfg::canonical_ip(&req.peer).map(|i| i.to_string()).unwrap_or_else(|| req.peer.clone())
}

fn live_view(board: &Board, req: &Req) -> (Vec<Value>, Value) {
    let you = json!({
        "peer": requester(req),
        "via_proxy": board.access.is_trusted(board, &req.peer),
        "local": board.access.is_local(&req.peer),
    });
    (board.access.view(board), you)
}

/// The GET body (blocking: reads files, may list interfaces).
pub fn state(board: &Board, peers: Vec<Value>, you: Value) -> Result<Value, ConfigError> {
    let svc = board.service().clone();
    let saved = cfg::load_service(&board.locs.service_config())?;
    let now = bound(board, "addresses");
    let failed = bound(board, "failed");
    let wanted: BTreeSet<(String, i64)> = saved_hosts(&saved.listen).iter().map(|h| (canonical_host(h), saved.listen.port)).collect();
    let tried: BTreeSet<(String, i64)> = now.iter().chain(&failed).map(|(h, p)| (canonical_host(h), *p)).collect();
    let candidates: Vec<Value> = hostos::interface_addresses()
        .into_iter()
        .filter(|(_, a)| cfg::private_address(a))
        .map(|(i, a)| json!({"interface": i, "address": a}))
        .collect();
    let saved_host = match &saved.listen.host {
        Hosts::One(h) => json!(h),
        Hosts::Many(v) => json!(v),
    };
    let mut missing: Vec<String> = failed.iter().map(|(h, p)| hostport(h, *p)).collect();
    missing.sort();
    Ok(json!({
        "version": version(),
        "started_at": *STARTED_AT,
        "peer_limit": MAX_PEERS,
        "listen": {
            "now": now.iter().map(|(h, p)| hostport(h, *p)).collect::<Vec<_>>(),
            "saved": {"host": saved_host, "port": saved.listen.port},
            "missing": missing,
            "restart_needed": !now.is_empty() && tried != wanted,
            "candidates": candidates,
        },
        "access": {"mode": svc.access.mode, "public_url": svc.access.public_url, "require_https": svc.access.require_https},
        "trusted_proxies": svc.trusted_proxies,
        "blocked": svc.access.blocked,
        "tickets": {"lead_may_add_agents": svc.tickets.lead_may_add_agents},
        "you": you,
        "peers": peers,
    }))
}

/// Saved settings take effect now: trust, origins, access and the projects' default for "Lead
/// may add agents" (never listening); then open WebSockets the new settings refuse are closed.
pub fn apply(board: &Board, service: Service) {
    let mut now = board.service().clone();
    now.trusted_proxies = service.trusted_proxies;
    now.allowed_origins = service.allowed_origins;
    now.access = service.access;
    now.tickets = service.tickets;
    board.set_service(now);
    board.access.recheck(board);
}

/// Would the requester's own way in stop working (the address its connection reached, or the
/// port, no longer bound)?
async fn would_lock_out(req: &Req, listen: &Listen) -> bool {
    let Some(server) = req.local else { return false };
    let ip = server.ip().to_string();
    let reached = cfg::canonical_ip(&ip).map(|i| i.to_string()).unwrap_or(ip);
    let l = listen.clone();
    let hosts: BTreeSet<String> =
        tokio::task::spawn_blocking(move || saved_hosts(&l).iter().map(|h| canonical_host(h)).collect()).await.unwrap_or_default();
    !hosts.contains(&reached) || server.port() as i64 != listen.port
}

pub(crate) fn owner(board: &Board, req: &Req, write: bool) -> ApiResult<Session> {
    let s = req.session(board).ok_or_else(|| err(401, "signed_out"))?;
    if write && !auth::csrf_ok(&s, req.header(crate::app::CSRF_HEADER)) {
        return Err(err(403, "csrf"));
    }
    if !authorize(&s.user, Action::Setup, None) {
        return Err(err(403, "forbidden"));
    }
    if write && reset::in_progress(&board.locs) {
        return Err(err(503, "resetting"));
    }
    Ok(s)
}

fn config_invalid(e: &ConfigError) -> ApiError {
    error(409, "config_invalid", json!({"code": e.code}))
}

async fn reply(board: &AppState, req: &Req) -> ApiResult {
    board.access.refresh_own().await;
    let (peers, you) = live_view(board, req);
    let b = board.clone();
    match tokio::task::spawn_blocking(move || state(&b, peers, you)).await? {
        Ok(v) => Ok(ok_json(v)),
        Err(e) => Err(config_invalid(&e)),
    }
}

/// Owner, CSRF, a JSON body, the owner's password (throttled as sign-in), a readable file.
async fn checked(board: &AppState, req: &Req, body: &[u8]) -> ApiResult<(Session, Map<String, Value>)> {
    let s = owner(board, req, true)?;
    let body = json_object(body).ok_or_else(|| err(400, "bad_request"))?;
    let Some(Value::String(password)) = body.get("password").cloned() else { return Err(err(400, "bad_request")) };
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
    let path = board.locs.service_config();
    if let Err(e) = tokio::task::spawn_blocking(move || cfg::load_service(&path)).await? {
        return Err(config_invalid(&e));
    }
    Ok((s, body))
}

/// Write and apply as one step: two saves never apply out of order.
static SAVING: tokio::sync::Mutex<()> = tokio::sync::Mutex::const_new(());

#[derive(Debug, thiserror::Error)]
#[error("would_lock_out")]
struct LockedOut;

type Change = Box<dyn FnOnce(&mut service_file::Document) -> anyhow::Result<()> + Send>;

/// Write and apply `change`. With `guard_req` and no `confirm`: refused 409 `would_lock_out`
/// when the settings it would leave would refuse that very request.
async fn save(board: &AppState, s: &Session, what: &str, change: Change, guard_req: Option<&Req>, confirm: bool) -> ApiResult<()> {
    board.access.refresh_own().await;
    let check = guard_req.filter(|_| !confirm).map(|r| (r.peer.clone(), r.header_map()));
    let _held = SAVING.lock().await;
    let b = board.clone();
    let path = board.locs.service_config();
    let res = tokio::task::spawn_blocking(move || {
        let accept = |new: &Service| -> anyhow::Result<()> {
            if let Some((peer, headers)) = &check
                && b.access.would_refuse(&b, peer, headers, Some(&new.access), Some(&new.trusted_proxies))
            {
                return Err(LockedOut.into());
            }
            Ok(())
        };
        service_file::update(&path, change, Some(&accept))
    })
    .await?;
    let service = match res {
        Ok(s) => s,
        Err(e) if e.is::<LockedOut>() => return Err(err(409, "would_lock_out")),
        Err(e) => match e.downcast_ref::<ConfigError>() {
            Some(c) => return Err(err(400, &c.code)),
            None => return Err(e.into()),
        },
    };
    apply(board, service);
    *board.settings_seen.lock().unwrap_or_else(|p| p.into_inner()) = None;
    tracing::info!("server settings: {what} by {}", s.user.username);
    Ok(())
}

async fn server_get(State(board): State<AppState>, req: Req) -> ApiResult {
    owner(&board, &req, false)?;
    reply(&board, &req).await
}

async fn server_access(State(board): State<AppState>, req: Req, body: Bytes) -> ApiResult {
    let (s, body) = checked(&board, &req, &body).await?;
    let mut values: Vec<(String, Value)> = vec![];
    for (key, is_bool) in [("mode", false), ("public_url", false), ("require_https", true)] {
        if let Some(v) = body.get(key) {
            if (is_bool && !v.is_boolean()) || (!is_bool && !v.is_string()) {
                return Err(err(400, "bad_request"));
            }
            values.push((key.into(), v.clone()));
        }
    }
    if let Some((_, m)) = values.iter().find(|(k, _)| k == "mode")
        && ![cfg::ACCESS_ANY, cfg::ACCESS_PROXY_ONLY].contains(&m.as_str().unwrap_or(""))
    {
        return Err(err(400, "bad_request"));
    }
    let mut sorted = values.clone();
    sorted.sort_by(|a, b| a.0.cmp(&b.0));
    let repr = |v: &Value| match v {
        Value::String(s) => format!("'{s}'"),
        Value::Bool(true) => "True".into(),
        Value::Bool(false) => "False".into(),
        other => other.to_string(),
    };
    let what = sorted.iter().map(|(k, v)| format!("{k}={}", repr(v))).collect::<Vec<_>>().join(" ");
    let change: Change = Box::new(move |doc| {
        let vals: Vec<(&str, toml_edit::Value)> = values
            .iter()
            .map(|(k, v)| {
                let tv: toml_edit::Value = match v {
                    Value::Bool(b) => (*b).into(),
                    other => other.as_str().unwrap_or("").into(),
                };
                (k.as_str(), tv)
            })
            .collect();
        service_file::set_access(doc, vals)?;
        Ok(())
    });
    save(&board, &s, &format!("access {what}"), change, Some(&req), body.get("confirm") == Some(&Value::Bool(true))).await?;
    reply(&board, &req).await
}

async fn server_peers(State(board): State<AppState>, req: Req, body: Bytes) -> ApiResult {
    let (s, body) = checked(&board, &req, &body).await?;
    let action = body.get("action").and_then(Value::as_str).unwrap_or("").to_string();
    let raw = body.get("peer").and_then(Value::as_str).map(str::to_string);
    let confirm = body.get("confirm") == Some(&Value::Bool(true));
    if (action == "untrust" || action == "unblock")
        && let Some(raw) = raw.clone()
    {
        let (key, section) = if action == "untrust" { ("trusted_proxies", None) } else { ("blocked", Some("access")) };
        let ranges = action == "untrust";
        let r = raw.clone();
        let change: Change = Box::new(move |doc| {
            let matches = service_file::removal_matches(&r, ranges);
            service_file::remove_matching(doc, key, matches, section, false)?;
            Ok(())
        });
        save(&board, &s, &format!("{action} {raw}"), change, Some(&req), confirm).await?;
        return reply(&board, &req).await;
    }
    let ip = raw.as_deref().and_then(cfg::canonical_ip);
    let (true, Some(ip)) = (PEER_ACTIONS.contains(&action.as_str()), ip) else { return Err(err(400, "bad_request")) };
    let peer = ip.to_string();
    let known = board.access.view(&board).iter().any(|p| p["peer"].as_str() == Some(peer.as_str()));
    if action == "trust" && !known && body.get("typed") != Some(&Value::Bool(true)) {
        return Err(err(400, "unknown_peer"));
    }
    if action == "block" && peer == requester(&req) {
        return Err(err(400, "cannot_block_self"));
    }
    let (key, section) = if action == "trust" || action == "untrust" { ("trusted_proxies", None) } else { ("blocked", Some("access")) };
    let add = action == "trust" || action == "block";
    let p = peer.clone();
    let change: Change = Box::new(move |doc| {
        service_file::edit_list(doc, key, &p, add, section)?;
        Ok(())
    });
    let guarded = (action == "trust").then_some(&req);
    save(&board, &s, &format!("{action} {peer}"), change, guarded, confirm).await?;
    reply(&board, &req).await
}

async fn server_listen(State(board): State<AppState>, req: Req, body: Bytes) -> ApiResult {
    let (s, body) = checked(&board, &req, &body).await?;
    let host = match body.get("host") {
        Some(Value::Array(a)) => Hosts::Many(a.iter().map(|h| h.as_str().map(str::to_string).unwrap_or_else(|| h.to_string())).collect()),
        Some(Value::String(h)) => Hosts::One(h.clone()),
        _ => return Err(err(400, "bad_request")),
    };
    let Some(port) = body.get("port").filter(|p| p.is_i64() || p.is_u64()).and_then(Value::as_i64) else {
        return Err(err(400, "bad_request"));
    };
    if !(1..=65535).contains(&port) {
        return Err(err(400, "bad_port"));
    }
    let host_json = match &host {
        Hosts::One(h) => json!(h),
        Hosts::Many(v) => json!(v),
    };
    let listen = match cfg::validate_service(&json!({"listen": {"host": host_json, "port": port}})) {
        Ok(svc) => svc.listen,
        Err(e) => return Err(err(400, &e.code)),
    };
    if body.get("confirm") != Some(&Value::Bool(true)) && would_lock_out(&req, &listen).await {
        return Err(err(409, "would_lock_out"));
    }
    let shown = match &host {
        Hosts::One(h) => h.clone(),
        Hosts::Many(v) => format!("{v:?}"),
    };
    let change: Change = Box::new(move |doc| {
        service_file::set_listen(doc, &host, port)?;
        Ok(())
    });
    save(&board, &s, &format!("listen {shown} port {port}"), change, None, false).await?;
    reply(&board, &req).await
}

/// The default for projects that do not set their own: whether the lead may bring agents in
/// without asking. Applies at once; it only starts agents.
async fn server_tickets(State(board): State<AppState>, req: Req, body: Bytes) -> ApiResult {
    let (s, body) = checked(&board, &req, &body).await?;
    let Some(value) = body.get("lead_may_add_agents").and_then(Value::as_bool) else {
        return Err(err(400, "bad_request"));
    };
    let change: Change = Box::new(move |doc| {
        service_file::set_tickets(doc, value)?;
        Ok(())
    });
    let what = format!("tickets lead_may_add_agents={}", if value { "True" } else { "False" });
    save(&board, &s, &what, change, None, false).await?;
    reply(&board, &req).await
}

async fn server_restart(State(board): State<AppState>, req: Req, body: Bytes) -> ApiResult<Response> {
    let (s, _) = checked(&board, &req, &body).await?;
    if board.restart.lock().unwrap_or_else(|p| p.into_inner()).is_none() {
        return Err(err(409, "cannot_restart"));
    }
    tracing::info!("server settings: restart by {}", s.user.username);
    let b = board.clone();
    tokio::spawn(async move {
        tokio::time::sleep(std::time::Duration::from_millis(200)).await;
        if let Some(f) = b.restart.lock().unwrap_or_else(|p| p.into_inner()).as_ref() {
            f();
        }
    });
    Ok(json_status(202, json!({"restarting": true})))
}

pub fn routes() -> Router<AppState> {
    Router::new()
        .route("/api/v1/server", get(server_get))
        .route("/api/v1/server/access", put(server_access))
        .route("/api/v1/server/peers", post(server_peers))
        .route("/api/v1/server/listen", put(server_listen))
        .route("/api/v1/server/tickets", put(server_tickets))
        .route("/api/v1/server/restart", post(server_restart))
}
