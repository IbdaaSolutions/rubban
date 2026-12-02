//! owner: service-conversation agent
//!
//! Web terminal: a session's real pane behind the board's sign-in (FR-050, FR-067, FR-068; 016).
//! Port of `service/terminal.py`.
//!
//! Off unless `terminal.enabled` (create_app merges `routes()` only then). Each socket is one
//! viewer: after the Origin check, sign-in and authorisation it gets its own tmux control client
//! (`termbridge`), which ends with the socket. Sockets close when their sign-in ends.

use std::collections::HashMap;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex, MutexGuard};

use axum::Router;
use axum::extract::ws::{WebSocket, WebSocketUpgrade};
use axum::extract::{Path as AxPath, State};
use axum::http::StatusCode;
use axum::response::{IntoResponse, Response};
use axum::routing::get;
use futures::StreamExt;
use rubban_core::launch::tmux::{self, Server};
use rubban_core::store::repo::{self, Launch};
use rubban_launch::partner;

use crate::app::{AppState, Board, COOKIE, Req, WS_CLOSE_FORBIDDEN, tool_on};
use crate::auth::{self, Session};
use crate::authz::{Action, authorize};
use crate::proxyheaders;
use crate::termbridge::{self, SizeRegistry, Target, TmuxViewer, WsSink};

pub const PREFIX: &str = "/term";

fn lk<T>(m: &Mutex<T>) -> MutexGuard<'_, T> {
    m.lock().unwrap_or_else(|p| p.into_inner())
}

/// Close an accepted socket with `code` (errors ignored: it may have gone already). Bounded: a
/// browser that stopped reading costs `termbridge::CLOSE_WAIT`, and its handler ends anyway.
pub async fn close_ws(sink: &WsSink, code: u16) {
    sink.close(code).await;
}

/// Close several sockets at once, so the wait is one `CLOSE_WAIT` however many are stuck.
pub async fn close_all(sinks: &[WsSink], code: u16) {
    futures::future::join_all(sinks.iter().map(|s| s.close(code))).await;
}

struct Socket {
    id: u64,
    sink: WsSink,
    session: String,
}

/// The open terminal sockets and who sets each window's size. A viewer lives and dies with its
/// socket's own handler; `viewers` is only so a stopping service can close them.
#[derive(Default)]
pub struct Terminals {
    pub sizes: Arc<SizeRegistry>,
    sockets: Mutex<HashMap<String, Vec<Socket>>>,
    viewers: Mutex<Vec<Arc<TmuxViewer>>>,
    next: AtomicU64,
}

impl Terminals {
    fn sinks(&self, keep: impl Fn(&str, &Socket) -> bool) -> Vec<WsSink> {
        lk(&self.sockets).iter().flat_map(|(k, v)| v.iter().filter(|s| keep(k, s)).map(|s| s.sink.clone()).collect::<Vec<_>>()).collect()
    }

    /// The service is stopping: every terminal socket closes and its viewer ends.
    pub async fn stop_all(&self) {
        let viewers: Vec<Arc<TmuxViewer>> = lk(&self.viewers).clone();
        let sinks = self.sinks(|_, _| true);
        // The viewers end whether or not a close frame can still be delivered.
        tokio::join!(close_all(&sinks, 1001), futures::future::join_all(viewers.iter().map(|v| v.close())));
    }

    pub async fn close_sessions(&self, session_ids: &[String]) {
        close_all(&self.sinks(|_, s| session_ids.contains(&s.session)), termbridge::CLOSE_SIGNED_OUT).await;
    }

    pub async fn close_dead_sessions(&self, board: &Board) {
        let sessions: Vec<String> = lk(&self.sockets).values().flatten().map(|s| s.session.clone()).collect();
        let dead: Vec<String> = {
            let conn = board.db();
            sessions.into_iter().filter(|sid| !auth::session_alive(&conn, sid).unwrap_or(false)).collect()
        };
        self.close_sessions(&dead).await;
    }

    /// Close every terminal socket open on one launch with `code` (007 W9.3).
    pub async fn close_launch(&self, launch_id: &str, code: u16) {
        close_all(&self.sinks(|k, _| k == launch_id), code).await;
    }

    fn add(&self, card_id: &str, sink: &WsSink, session: &str) -> u64 {
        let id = self.next.fetch_add(1, Ordering::Relaxed);
        lk(&self.sockets).entry(card_id.to_string()).or_default().push(Socket { id, sink: sink.clone(), session: session.into() });
        id
    }

    fn discard(&self, card_id: &str, id: u64) {
        let mut s = lk(&self.sockets);
        if let Some(held) = s.get_mut(card_id) {
            held.retain(|x| x.id != id);
            if held.is_empty() {
                s.remove(card_id);
            }
        }
    }
}

/// Close every terminal socket open on one launch with `code`; nothing when the terminal is off
/// (Python `board.terminal.close_launch`).
pub async fn close_launch(board: &Board, launch_id: &str, code: u16) {
    if let Some(t) = board.ext_get::<Terminals>() {
        t.close_launch(launch_id, code).await;
    }
}

/// Per project, one of a partner open, a settings change (with the ending of partner shells it
/// may bring) and a partner terminal's registration at a time (Python `board.partner_locks`).
#[derive(Default)]
pub struct PartnerLocks(Mutex<HashMap<String, Arc<tokio::sync::Mutex<()>>>>);

impl PartnerLocks {
    pub fn get(&self, project: &str) -> Arc<tokio::sync::Mutex<()>> {
        lk(&self.0).entry(project.to_string()).or_default().clone()
    }
}

pub fn routes() -> Router<AppState> {
    Router::new().route("/term/{card_id}/ws", get(term_ws))
}

/// The sign-in and launch this socket may view, or the close code that refuses it.
fn session_launch(board: &Board, cookie: Option<&str>, card_id: &str) -> Result<(Session, Launch), u16> {
    let (session, launch) = {
        let conn = board.db();
        let session = auth::session_for(&conn, cookie).ok().flatten();
        let launch = repo::get_launch(&conn, card_id).ok().flatten();
        (session, launch)
    };
    let session = session.ok_or(termbridge::CLOSE_SIGNED_OUT)?;
    // A partner shell (007 W9.4) is the owner's: its action is asked instead, once.
    let is_partner = launch.as_ref().is_some_and(|l| l.kind == partner::KIND);
    let action = if is_partner { Action::PartnerShell } else { Action::SessionTerminal };
    if !authorize(&session.user, action, Some(card_id)) {
        return Err(termbridge::CLOSE_FORBIDDEN);
    }
    let launch = launch.filter(|l| l.ended_at.is_none() && l.kind != "aux_window").ok_or(termbridge::CLOSE_ENDED)?;
    if is_partner && !tool_on(board.workspace(Some(&launch.workspace)).as_ref(), "partner") {
        return Err(termbridge::CLOSE_FORBIDDEN); // only while the partner tool is on (W9.3)
    }
    Ok((session, launch))
}

/// The Origin check before any socket: a foreign page never gets one at all.
pub fn origin_ok(board: &Board, req: &Req) -> bool {
    let origin = req.origin(board);
    proxyheaders::origin_allowed(req.header("origin"), &origin, &board.service().accepted_origins())
}

async fn term_ws(State(board): State<AppState>, AxPath(card_id): AxPath<String>, req: Req, ws: WebSocketUpgrade) -> Response {
    if !origin_ok(&board, &req) {
        return StatusCode::FORBIDDEN.into_response();
    }
    // Accepted first: a browser reads a close code only on an accepted socket.
    ws.max_message_size(termbridge::WS_MAX_SIZE).on_upgrade(move |socket| serve(board, card_id, req, socket)).into_response()
}

async fn serve(board: AppState, card_id: String, req: Req, socket: WebSocket) {
    let (tx, rx) = socket.split();
    let sink: WsSink = termbridge::ws_sink(tx);
    let cookie = req.cookie(COOKIE);
    let (session, launch) = match session_launch(&board, cookie.as_deref(), &card_id) {
        Ok(found) => found,
        Err(code) => return close_ws(&sink, code).await,
    };
    let terminals = board.ext::<Terminals>();
    let server = if launch.kind == partner::KIND { Server::Partner } else { Server::Main };
    let window = if launch.tmux_window.is_empty() { tmux::CLAUDE_WINDOW.to_string() } else { launch.tmux_window.clone() };
    let target = Target { server, session: launch.tmux_session.clone(), window };
    let size = termbridge::size_from_query(req.query_param("cols"), req.query_param("rows"));
    let viewer = TmuxViewer::new(target, terminals.sizes.clone(), size);
    lk(&terminals.viewers).push(viewer.clone());
    let mut registered: Option<u64> = None;
    let mut code = termbridge::CLOSE_FAILED;
    match viewer.start().await {
        Err(e) => code = termbridge::close_code_for(&e),
        Ok(()) => {
            let mut refused = false;
            if launch.kind == partner::KIND {
                // Registered under the project's partner lock, then checked again (007 review
                // P2): a change that turned partner off meanwhile closes this one too.
                let lock = board.ext::<PartnerLocks>().get(&launch.workspace);
                let _held = lock.lock().await;
                registered = Some(terminals.add(&card_id, &sink, &session.id));
                if session_launch(&board, cookie.as_deref(), &card_id).is_err() {
                    terminals.close_launch(&card_id, WS_CLOSE_FORBIDDEN).await;
                    refused = true;
                }
            } else {
                registered = Some(terminals.add(&card_id, &sink, &session.id));
            }
            if !refused {
                let (b, sid, cid) = (board.clone(), session.id.clone(), card_id.clone());
                let ended = move || -> Option<u16> {
                    let conn = b.db();
                    if !auth::session_alive(&conn, &sid).unwrap_or(false) {
                        return Some(termbridge::CLOSE_SIGNED_OUT);
                    }
                    match repo::get_launch(&conn, &cid) {
                        Ok(Some(l)) if l.ended_at.is_none() => None,
                        Ok(_) => Some(termbridge::CLOSE_ENDED),
                        Err(_) => None,
                    }
                };
                code = with_gate(&req, termbridge::bridge(rx, &sink, &viewer, &ended, None)).await;
            }
        }
    }
    if let Some(id) = registered {
        terminals.discard(&card_id, id);
    }
    // A sign-in that ended closes with 4401, like the live feed.
    if !auth::session_alive(&board.db(), &session.id).unwrap_or(false) {
        code = termbridge::CLOSE_SIGNED_OUT;
    }
    // The viewer (its tmux client and size claim) ends even if the close frame cannot go.
    tokio::join!(close_ws(&sink, code), viewer.close());
    lk(&terminals.viewers).retain(|v| !Arc::ptr_eq(v, &viewer));
}

/// The access gate re-checks open sockets when the settings change: closed with 1008 then.
pub async fn with_gate(req: &Req, bridge: impl std::future::Future<Output = u16>) -> u16 {
    match &req.ws_gate {
        Some(gate) => tokio::select! {
            c = bridge => c,
            _ = gate.killed() => 1008,
        },
        None => bridge.await,
    }
}
