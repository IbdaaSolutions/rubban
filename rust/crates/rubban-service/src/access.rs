//! owner: service-core agent
//!
//! Who may connect: the access gate in front of every route and the record of recent peers (015
//! US3). The gate decides from the TCP peer and `[access]` only; a refusal is a bare 403 (a
//! WebSocket upgrade is refused before it is accepted). Open WebSockets are re-checked when the
//! settings change: each WebSocket handler holds a `WsGate` (from the request extensions) and
//! closes with 1008 once `gate.killed()` resolves. The peer record lives in memory only.

use std::collections::{HashMap, HashSet, VecDeque};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, Weak};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use axum::body::Body;
use axum::extract::{Request, State};
use axum::http::{HeaderMap, StatusCode, header};
use axum::middleware::Next;
use axum::response::{IntoResponse, Response};
use rubban_core::config::models::{ACCESS_PROXY_ONLY, AccessCfg, Network, canonical_ip};
use rubban_core::hostos;
use serde_json::{Value, json};
use tokio::sync::Notify;

use crate::app::AppState;
use crate::proxyheaders;

pub const MAX_PEERS: usize = 100;
pub const OWN_ADDRESSES_EVERY: Duration = Duration::from_secs(60);
pub const WS_POLICY_CLOSE: u16 = 1008;
pub const SERVED: &str = "served";

#[derive(Debug, Clone)]
pub struct Peer {
    pub peer: String,
    pub requests: u64,
    pub refused: u64,
    pub first_seen: f64,
    pub last_seen: f64,
    pub forwarded: bool,
    pub claimed_host: Option<String>,
    pub claimed_proto: Option<String>,
    pub claimed_for: Option<String>,
    pub outcome: String,
}

/// What a request's forwarded headers say (only meaningful from a trusted proxy).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Claims {
    pub forwarded: bool,
    pub host: Option<String>,
    pub proto: Option<String>,
    pub client: Option<String>,
}

fn last(v: Option<&String>) -> Option<String> {
    let part = v.map(|v| v.rsplit(',').next().unwrap_or("").trim().to_string()).unwrap_or_default();
    (!part.is_empty()).then_some(part)
}

pub fn claims(headers: &HashMap<String, String>) -> Claims {
    let host = headers.get("host").filter(|h| !h.is_empty()).cloned();
    if ["x-forwarded-for", "x-forwarded-proto", "x-forwarded-host"].iter().any(|k| headers.contains_key(*k)) {
        return Claims {
            forwarded: true,
            host: last(headers.get("x-forwarded-host")).or(host),
            proto: last(headers.get("x-forwarded-proto")),
            client: last(headers.get("x-forwarded-for")),
        };
    }
    if let Some(f) = headers.get("forwarded") {
        let elements = proxyheaders::forwarded_elements(f);
        let el = elements.last().cloned().unwrap_or_default();
        let get = |k: &str| el.get(k).filter(|v| !v.is_empty()).cloned();
        return Claims { forwarded: true, host: get("host").or(host), proto: get("proto"), client: get("for") };
    }
    Claims { forwarded: false, host, proto: None, client: None }
}

fn same_host(claimed: &str, public: &str) -> bool {
    let norm = |h: &str| {
        let h = h.trim().to_lowercase();
        h.strip_suffix(":443").map(str::to_string).unwrap_or(h)
    };
    norm(claimed) == norm(public)
}

/// The headers in the form the gate decides on: lower-case names, repeats joined by ",".
pub fn header_map(headers: &HeaderMap) -> HashMap<String, String> {
    let mut out: HashMap<String, String> = HashMap::new();
    for (k, v) in headers {
        let value: String = v.as_bytes().iter().map(|&b| b as char).collect();
        out.entry(k.as_str().to_lowercase()).and_modify(|e| *e = format!("{e},{value}")).or_insert(value);
    }
    out
}

/// One open WebSocket's gate: the handler awaits `killed()` and closes with 1008.
pub struct WsGate {
    pub peer: String,
    pub claims: Claims,
    killed: AtomicBool,
    notify: Notify,
}

impl WsGate {
    pub fn is_killed(&self) -> bool {
        self.killed.load(Ordering::SeqCst)
    }
    pub async fn killed(&self) {
        loop {
            let n = self.notify.notified();
            if self.is_killed() {
                return;
            }
            n.await;
        }
    }
    fn kill(&self) {
        self.killed.store(true, Ordering::SeqCst);
        self.notify.notify_waiters();
    }
}

#[derive(Default)]
struct Own {
    at: Option<Instant>,
    addrs: HashSet<String>,
    primed: bool,
}

/// The gate's state for one service: the peer record, this computer's addresses and the open
/// WebSockets. Settings are read from the board on every decision.
#[derive(Default)]
pub struct Access {
    peers: Mutex<VecDeque<Peer>>,
    live: Mutex<Vec<Weak<WsGate>>>,
    own: Mutex<Own>,
}

fn epoch() -> f64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs_f64()).unwrap_or(0.0)
}

impl Access {
    pub fn own_addresses(&self) -> HashSet<String> {
        self.own.lock().unwrap_or_else(|p| p.into_inner()).addrs.clone()
    }

    /// List this computer's addresses off the runtime at most every `OWN_ADDRESSES_EVERY`.
    pub async fn refresh_own(&self) {
        {
            let mut o = self.own.lock().unwrap_or_else(|p| p.into_inner());
            if o.at.is_some_and(|a| a.elapsed() <= OWN_ADDRESSES_EVERY) {
                return;
            }
            if o.primed {
                o.at = Some(Instant::now());
            }
        }
        let listed = tokio::task::spawn_blocking(hostos::interface_addresses).await;
        let mut o = self.own.lock().unwrap_or_else(|p| p.into_inner());
        match listed {
            Ok(listed) => {
                o.addrs = listed.iter().filter_map(|(_, a)| canonical_ip(a)).map(|ip| ip.to_string()).collect();
                o.primed = true;
            }
            Err(_) => tracing::warn!("this computer's addresses were not listed"),
        }
        o.at = Some(Instant::now());
    }

    pub fn needs_own(&self, board: &crate::app::Board, peer: &str) -> bool {
        match canonical_ip(peer) {
            None => false,
            Some(ip) if ip.is_loopback() => false,
            Some(_) => {
                // The mode is copied out first: a read guard kept across `is_trusted`'s own read
                // deadlocks against a writer waiting in between.
                let proxy_only = board.service().access.mode == ACCESS_PROXY_ONLY;
                proxy_only || self.is_trusted(board, peer)
            }
        }
    }

    pub fn is_local(&self, peer: &str) -> bool {
        canonical_ip(peer).is_some_and(|ip| ip.is_loopback() || self.own.lock().unwrap_or_else(|p| p.into_inner()).addrs.contains(&ip.to_string()))
    }

    pub fn is_trusted(&self, board: &crate::app::Board, peer: &str) -> bool {
        proxyheaders::trusted_peer(peer, &board.trusted())
    }

    pub fn is_blocked(&self, board: &crate::app::Board, peer: &str) -> bool {
        canonical_ip(peer).is_some_and(|ip| board.service().access.blocked.contains(&ip.to_string()))
    }

    /// The refusal reason for a request from `peer`, or None.
    pub fn decide(&self, board: &crate::app::Board, peer: &str, headers: &HashMap<String, String>) -> Option<&'static str> {
        self.decide_with(board, peer, &claims(headers), None, None)
    }

    /// Whether a proposed, not yet saved policy would refuse this very request.
    pub fn would_refuse(
        &self,
        board: &crate::app::Board,
        peer: &str,
        headers: &HashMap<String, String>,
        access: Option<&AccessCfg>,
        trusted_proxies: Option<&[String]>,
    ) -> bool {
        let nets = trusted_proxies.map(proxyheaders::networks);
        self.decide_with(board, peer, &claims(headers), access, nets.as_deref()).is_some()
    }

    fn decide_with(
        &self,
        board: &crate::app::Board,
        peer: &str,
        c: &Claims,
        access: Option<&AccessCfg>,
        nets: Option<&[Network]>,
    ) -> Option<&'static str> {
        let current = board.service().access.clone();
        let access = access.unwrap_or(&current);
        if canonical_ip(peer).is_some_and(|ip| access.blocked.contains(&ip.to_string())) {
            return Some("blocked");
        }
        let own_nets;
        let nets = match nets {
            Some(n) => n,
            None => {
                own_nets = board.trusted();
                &own_nets
            }
        };
        let trusted = proxyheaders::trusted_peer(peer, nets);
        if access.mode == ACCESS_PROXY_ONLY && !trusted && !self.is_local(peer) {
            return Some("direct_refused");
        }
        if !trusted {
            return None;
        }
        if c.forwarded || !self.is_local(peer) {
            if access.require_https && c.proto.as_deref().unwrap_or("").to_lowercase() != "https" {
                return Some("not_https");
            }
            if let Some(public) = access.public_host()
                && !c.host.as_deref().is_some_and(|h| same_host(h, &public))
            {
                return Some("wrong_host");
            }
        }
        None
    }

    pub fn record(&self, peer: &str, headers: &HashMap<String, String>, reason: Option<&str>) {
        let key = canonical_ip(peer).map(|i| i.to_string()).unwrap_or_else(|| peer.to_string());
        let now = epoch();
        let mut peers = self.peers.lock().unwrap_or_else(|p| p.into_inner());
        let mut p = match peers.iter().position(|p| p.peer == key) {
            Some(i) => peers.remove(i).unwrap(),
            None => Peer {
                peer: key,
                requests: 0,
                refused: 0,
                first_seen: now,
                last_seen: 0.0,
                forwarded: false,
                claimed_host: None,
                claimed_proto: None,
                claimed_for: None,
                outcome: SERVED.into(),
            },
        };
        let c = claims(headers);
        p.requests += 1;
        p.refused += reason.is_some() as u64;
        p.last_seen = now;
        p.forwarded = c.forwarded;
        p.claimed_host = if c.forwarded { c.host } else { None };
        p.claimed_proto = c.proto;
        p.claimed_for = c.client;
        p.outcome = reason.unwrap_or(SERVED).to_string();
        peers.push_back(p);
        while peers.len() > MAX_PEERS {
            peers.pop_front();
        }
    }

    /// The record, most recent first, with trust, block and locality as they are now.
    pub fn view(&self, board: &crate::app::Board) -> Vec<Value> {
        let peers: Vec<Peer> = self.peers.lock().unwrap_or_else(|p| p.into_inner()).iter().rev().cloned().collect();
        peers
            .into_iter()
            .map(|p| {
                json!({
                    "peer": p.peer, "requests": p.requests, "refused": p.refused,
                    "first_seen": p.first_seen, "last_seen": p.last_seen, "forwarded": p.forwarded,
                    "claimed_host": p.claimed_host, "claimed_proto": p.claimed_proto,
                    "claimed_for": p.claimed_for, "outcome": p.outcome,
                    "trusted": self.is_trusted(board, &p.peer), "blocked": self.is_blocked(board, &p.peer),
                    "local": self.is_local(&p.peer),
                })
            })
            .collect()
    }

    /// After a settings change: close every open WebSocket the new settings refuse.
    pub fn recheck(&self, board: &crate::app::Board) -> usize {
        let gates: Vec<Arc<WsGate>> = {
            let mut live = self.live.lock().unwrap_or_else(|p| p.into_inner());
            live.retain(|w| w.strong_count() > 0);
            live.iter().filter_map(Weak::upgrade).collect()
        };
        let mut closed = 0;
        for g in gates {
            if !g.is_killed() && self.decide_with(board, &g.peer, &g.claims, None, None).is_some() {
                g.kill();
                closed += 1;
            }
        }
        closed
    }

    fn register(&self, peer: &str, headers: &HashMap<String, String>) -> Arc<WsGate> {
        let gate = Arc::new(WsGate { peer: peer.to_string(), claims: claims(headers), killed: AtomicBool::new(false), notify: Notify::new() });
        let mut live = self.live.lock().unwrap_or_else(|p| p.into_inner());
        live.retain(|w| w.strong_count() > 0);
        live.push(Arc::downgrade(&gate));
        gate
    }
}

/// The TCP peer of a request ("" when unknown, as in tests without connect info).
pub fn peer_of<B>(req: &axum::http::Request<B>) -> String {
    crate::app::conn_of(req.extensions()).0
}

/// Outermost middleware: refuses before routing, cookies and sign-in.
pub async fn gate(State(board): State<AppState>, mut req: Request, next: Next) -> Response {
    let peer = peer_of(&req);
    let headers = header_map(req.headers());
    let access = &board.access;
    if access.needs_own(&board, &peer) {
        access.refresh_own().await;
    }
    let reason = access.decide(&board, &peer, &headers);
    access.record(&peer, &headers, reason);
    if reason.is_some() {
        return (
            StatusCode::FORBIDDEN,
            [(header::CONTENT_TYPE, "text/plain; charset=utf-8"), (header::CACHE_CONTROL, "no-store")],
            Body::from("forbidden"),
        )
            .into_response();
    }
    let upgrade = req.headers().get(header::UPGRADE).and_then(|v| v.to_str().ok()).is_some_and(|v| v.eq_ignore_ascii_case("websocket"));
    if upgrade {
        let gate = access.register(&peer, &headers);
        req.extensions_mut().insert(gate);
    }
    next.run(req).await
}
