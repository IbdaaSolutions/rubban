//! owner: service-conversation agent
//!
//! The web terminal's bridge: one tmux control-mode client per viewer socket (016 plan.md).
//! Port of `service/termbridge.py`.
//!
//! tmux owns every session (Principle VI); a viewer is one more client of it. Lines to tmux are
//! fixed commands built from validated integers, the pane id tmux gave the service, and hex
//! bytes (`tmux::input_lines`). The browser never supplies a command, a target or a flag, and
//! terminal output is never logged or stored.
//!
//! MEASURED on tmux 3.7c (specs/016 research.md P1, P2, P3, P5): a line of several commands
//! answers one `%begin`/`%end` block per command, in order; a pane's bytes before the capture's
//! `%end` are already in the image; history stays readable behind the alternate screen.

use std::collections::{HashMap, VecDeque};
use std::sync::atomic::{AtomicBool, AtomicU16, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex, MutexGuard, OnceLock, Weak};
use std::time::{Duration, Instant};

use axum::extract::ws::{CloseFrame, Message, WebSocket};
use futures::future::BoxFuture;
use futures::stream::{SplitSink, SplitStream};
use futures::{SinkExt, StreamExt};
use regex::bytes::Regex as BRegex;
use rubban_core::launch::tmux::{self, Server, TmuxError};
use rubban_core::versioncheck::{self, Status};
use serde_json::json;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::sync::{Notify, mpsc};

pub const MAX_INPUT_FRAME: usize = 64 * 1024;
pub const MAX_QUEUE_BYTES: usize = 2 * 1024 * 1024;
pub const MAX_HISTORY_BYTES: usize = 8 * 1024 * 1024;
pub const MAX_LINE_BYTES: usize = 4 * 1024 * 1024;
pub const HISTORY_LINES: u32 = 5000;
pub const READ_CHUNK: usize = 64 * 1024;
pub const FRAME_BYTES: usize = 64 * 1024;
pub const RESYNC_MIN: Duration = Duration::from_secs(1);
pub const SESSION_CHECK: Duration = Duration::from_secs(2);
pub const STOP_WAIT: Duration = Duration::from_secs(1);
pub const CLOSE_SIGNED_OUT: u16 = 4401;
pub const CLOSE_FORBIDDEN: u16 = 4403;
pub const CLOSE_ENDED: u16 = 4404;
pub const CLOSE_TOO_BIG: u16 = 1009;
pub const CLOSE_FAILED: u16 = 1011;
pub const CLOSE_RETRY: u16 = 1013;
pub const CLOSE_TMUX_TOO_OLD: u16 = 4426;
pub const WRITE_BACKLOG_MAX: usize = 64 * 1024;
/// The most one message from a browser may hold (Python `runner.py` `ws_max_size`).
pub const WS_MAX_SIZE: usize = 1024 * 1024;
/// Keepalive, as uvicorn's defaults: a ping every interval, the peer gone after the timeout.
pub const PING_INTERVAL: Duration = Duration::from_secs(20);
pub const PING_TIMEOUT: Duration = Duration::from_secs(20);
/// How long a close frame may take: a browser that stopped reading never holds anyone up.
pub const CLOSE_WAIT: Duration = Duration::from_secs(1);
const SIZE_FRAME_MAX: usize = 256;
const COLS: std::ops::RangeInclusive<i64> = 2..=500;
const ROWS: std::ops::RangeInclusive<i64> = 2..=200;
const STATE_FIELDS: [&str; 24] = [
    "pane_width", "pane_height", "cursor_x", "cursor_y", "cursor_flag", "alternate_on", "alternate_saved_x",
    "alternate_saved_y", "history_size", "insert_flag", "keypad_cursor_flag", "keypad_flag", "wrap_flag",
    "origin_flag", "scroll_region_upper", "scroll_region_lower", "mouse_standard_flag", "mouse_button_flag",
    "mouse_all_flag", "mouse_sgr_flag", "mouse_utf8_flag", "bracket_paste_flag", "cursor_shape", "cursor_blinking",
];

fn state_format() -> String {
    STATE_FIELDS.iter().map(|n| format!("#{{{n}}}")).collect::<Vec<_>>().join(",")
}

macro_rules! bre {
    ($name:ident, $pat:expr) => {
        fn $name() -> &'static BRegex {
            static RE: OnceLock<BRegex> = OnceLock::new();
            RE.get_or_init(|| BRegex::new($pat).expect("valid regex"))
        }
    };
}

// What a terminal sends by itself: focus and mouse reports. They reach the program but are not
// typing, so a hover under a program that asks for all motion never moves the size.
bre!(not_typing_re, r"(?-u)^(?:\x1b\[[IO]|\x1b\[<[0-9]+;[0-9]+;[0-9]+[Mm]|\x1b\[M(?s:.){3})+$");
// Pointer movement alone (SGR, motion bit set).
bre!(motion_re, r"(?-u)^(?:\x1b\[<(?:3[2-9]|[45][0-9]|6[0-3]);[0-9]+;[0-9]+M)+$");
bre!(octal_re, r"(?-u)\\([0-7]{3})");

fn is_pane_id(s: &str) -> bool {
    s.len() > 1 && s.starts_with('%') && s[1..].bytes().all(|b| b.is_ascii_digit())
}

fn is_window_id(s: &str) -> bool {
    s.len() > 1 && s.starts_with('@') && s[1..].bytes().all(|b| b.is_ascii_digit())
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Target {
    pub server: Server,
    pub session: String,
    pub window: String,
}

/// What a viewer could not start with.
#[derive(Debug, thiserror::Error)]
pub enum StartError {
    /// The session or window to view does not exist (close 4404).
    #[error("target gone")]
    Gone,
    /// Closed while starting, because the service is stopping: the session itself is fine.
    #[error("viewer closed")]
    Closed,
    #[error(transparent)]
    Tmux(#[from] TmuxError),
    #[error(transparent)]
    Io(#[from] std::io::Error),
}

/// What a browser hears when tmux could not start this view.
pub fn close_code_for(error: &StartError) -> u16 {
    match error {
        StartError::Gone => CLOSE_ENDED,
        StartError::Closed => CLOSE_RETRY,
        StartError::Tmux(e) if e.code == "tmux_too_old" => CLOSE_TMUX_TOO_OLD,
        _ => CLOSE_FAILED,
    }
}

struct Found {
    pane: String,
    window_id: String,
    clients: usize,
}

/// The window's active pane, how many clients show it now, and the server's own version (an
/// older tmux server is refused). Blocking: call it on a worker.
fn probe(target: &Target) -> Result<Option<Found>, TmuxError> {
    let fields = "#{pane_id},#{window_id},#{window_active_clients},#{version},#{window_name}";
    let out = {
        let _g = tmux::on_server(target.server);
        tmux::read_format(&format!("={}:={}", target.session, target.window), fields)?
    };
    let Some(out) = out else { return Ok(None) };
    let mut f: Vec<&str> = out.trim_end_matches('\n').splitn(5, ',').collect();
    f.resize(5, "");
    let (pane, window_id, clients, version, name) = (f[0], f[1], f[2], f[3], f[4]);
    if !version.is_empty() && (pane.is_empty() || name != target.window) {
        return Ok(None);
    }
    if !is_pane_id(pane) || clients.is_empty() || !clients.bytes().all(|b| b.is_ascii_digit()) || !is_window_id(window_id) {
        return Err(TmuxError::new("tmux_failed", "unreadable pane"));
    }
    if versioncheck::evaluate("tmux", Some(&format!("tmux {version}"))).status == Status::TooOld {
        return Err(TmuxError::new("tmux_too_old", version));
    }
    Ok(Some(Found { pane: pane.into(), window_id: window_id.into(), clients: clients.parse().unwrap_or(usize::MAX) }))
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Part {
    State,
    History,
    Main,
    Screen,
    /// not part of a rebuild: the sessions that hold this window now
    Holders,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Mode {
    Live,
    Waiting,
    Seeding,
}

struct Block {
    part: Option<Part>,
    ours: bool,
    end: Vec<u8>,
    error: Vec<u8>,
    lines: VecDeque<Vec<u8>>,
    size: usize,
}

fn rows(lines: &VecDeque<Vec<u8>>) -> Vec<u8> {
    let mut out = Vec::new();
    for (n, row) in lines.iter().enumerate() {
        out.extend_from_slice(format!("\x1b[{};1H", n + 1).as_bytes());
        out.extend_from_slice(row);
    }
    out
}

fn num(state: &HashMap<&str, String>, key: &str) -> Result<i64, ()> {
    state.get(key).and_then(|v| v.parse().ok()).ok_or(())
}

fn digits(s: &str) -> bool {
    !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit())
}

/// Scroll region, cursor and modes from tmux's own formats, each restored explicitly.
fn modes(state: &HashMap<&str, String>) -> Result<Vec<u8>, ()> {
    let on = |name: &str| state.get(name).is_some_and(|v| v == "1");
    let mut out = Vec::new();
    let empty = String::new();
    let upper = state.get("scroll_region_upper").unwrap_or(&empty);
    let lower = state.get("scroll_region_lower").unwrap_or(&empty);
    if digits(upper) && digits(lower) {
        out.extend(format!("\x1b[{};{}r", upper.parse::<i64>().map_err(|_| ())? + 1, lower.parse::<i64>().map_err(|_| ())? + 1).bytes());
    }
    let private = [
        ("wrap_flag", 7, false),
        ("keypad_cursor_flag", 1, true),
        ("mouse_standard_flag", 1000, true),
        ("mouse_button_flag", 1002, true),
        ("mouse_all_flag", 1003, true),
        ("mouse_utf8_flag", 1005, true),
        ("mouse_sgr_flag", 1006, true),
        ("bracket_paste_flag", 2004, true),
    ];
    for (name, number, when_on) in private {
        if when_on && on(name) {
            out.extend(format!("\x1b[?{number}h").bytes());
        } else if !when_on && !on(name) {
            out.extend(format!("\x1b[?{number}l").bytes());
        }
    }
    if on("insert_flag") {
        out.extend_from_slice(b"\x1b[4h");
    }
    if on("keypad_flag") {
        out.extend_from_slice(b"\x1b=");
    }
    let (x, mut y) = (num(state, "cursor_x")?, num(state, "cursor_y")?);
    if on("origin_flag") {
        out.extend_from_slice(b"\x1b[?6h");
        y -= if digits(upper) { upper.parse::<i64>().map_err(|_| ())? } else { 0 };
    }
    out.extend(format!("\x1b[{};{}H", y + 1, x + 1).bytes());
    let style = match state.get("cursor_shape").map(String::as_str) {
        Some("block") => Some(2),
        Some("underline") => Some(4),
        Some("bar") => Some(6),
        _ => None,
    };
    if let Some(style) = style {
        out.extend(format!("\x1b[{} q", if on("cursor_blinking") { style - 1 } else { style }).bytes());
    }
    if !on("cursor_flag") {
        out.extend_from_slice(b"\x1b[?25l");
    }
    Ok(out)
}

/// The bytes that turn a reset terminal into this pane (P2): history pushed into the scrollback,
/// then the main screen, then the alternate screen when it is on, then the modes.
fn rebuild_image(
    state: &HashMap<&str, String>,
    history: &VecDeque<Vec<u8>>,
    main: &VecDeque<Vec<u8>>,
    screen: &VecDeque<Vec<u8>>,
) -> Result<Vec<u8>, ()> {
    let mut out = b"\x1b[0m".to_vec();
    if state.get("history_size").ok_or(())? != "0" {
        let joined: Vec<&[u8]> = history.iter().map(Vec::as_slice).collect();
        out.extend(joined.join(&b"\r\n"[..]));
        out.extend_from_slice(b"\x1b[0m");
        out.extend(b"\r\n".repeat(num(state, "pane_height")?.max(0) as usize));
    }
    if state.get("alternate_on").ok_or(())? == "1" {
        out.extend(rows(main));
        out.extend_from_slice(b"\x1b[0m");
        let (sx, sy) = (num(state, "alternate_saved_x")?, num(state, "alternate_saved_y")?);
        out.extend(format!("\x1b[{};{}H\x1b[?1049h\x1b[2J", sy + 1, sx + 1).bytes());
    }
    out.extend(rows(screen));
    out.extend_from_slice(b"\x1b[0m");
    out.extend(modes(state)?);
    Ok(out)
}

/// A size wish from a browser's text frame, or None for anything else (which is ignored).
pub fn parse_size(text: &str) -> Option<(i64, i64)> {
    if text.chars().count() > SIZE_FRAME_MAX {
        return None;
    }
    let v: serde_json::Value = serde_json::from_str(text).ok()?;
    let msg = v.as_object()?;
    if msg.get("t")?.as_str()? != "size" {
        return None;
    }
    // Integers only: a float or a bool is not a size.
    let int = |k: &str| msg.get(k).filter(|v| v.is_i64() || v.is_u64()).and_then(serde_json::Value::as_i64);
    let (cols, rows) = (int("cols")?, int("rows")?);
    (COLS.contains(&cols) && ROWS.contains(&rows)).then_some((cols, rows))
}

/// The size in a socket's query string, when both are plain integers in range.
pub fn size_from_query(cols: Option<&str>, rows: Option<&str>) -> Option<(i64, i64)> {
    let (c, r) = (cols?, rows?);
    let ok = |s: &str| !s.is_empty() && s.len() < 5 && s.bytes().all(|b| b.is_ascii_digit());
    if !(ok(c) && ok(r)) {
        return None;
    }
    let (c, r) = (c.parse().ok()?, r.parse().ok()?);
    (COLS.contains(&c) && ROWS.contains(&r)).then_some((c, r))
}

/// A frame that is only pointer movement: `watch` covers it, so no database read per frame.
pub fn is_motion(data: &[u8]) -> bool {
    motion_re().is_match(data)
}

/// A frame that a person typed, not one the terminal sent by itself.
pub fn is_typing(data: &[u8]) -> bool {
    !data.is_empty() && !not_typing_re().is_match(data)
}

type Key = (&'static str, String, String);

#[derive(Default)]
struct Sized {
    viewers: Vec<Arc<TmuxViewer>>,
    holder: Option<Arc<TmuxViewer>>,
}

/// Who sets each window's size (FR-010, P5): the viewer that typed last. The others' clients
/// carry `ignore-size`. Never calls a viewer while its own lock is held.
#[derive(Default)]
pub struct SizeRegistry {
    windows: Mutex<HashMap<Key, Sized>>,
    /// Clients told to go that tmux may still count, by window.
    closing: Mutex<HashMap<Key, i64>>,
}

fn lk<T>(m: &Mutex<T>) -> MutexGuard<'_, T> {
    m.lock().unwrap_or_else(|p| p.into_inner())
}

impl SizeRegistry {
    /// A new viewer. It sets the size only when nobody else shows this window.
    fn join(&self, viewer: &Arc<TmuxViewer>, clients_before: usize) {
        let closing = lk(&self.closing).get(&viewer.key).copied().unwrap_or(0);
        enum Then {
            KeepLatest(Arc<TmuxViewer>),
            Claim,
            Nothing,
        }
        let then = {
            let mut w = lk(&self.windows);
            let window = w.entry(viewer.key.clone()).or_default();
            let known = window.viewers.len();
            window.viewers.push(viewer.clone());
            if let Some(h) = &window.holder {
                Then::KeepLatest(h.clone()) // this viewer's attach made it tmux's latest
            } else if clients_before as i64 <= known as i64 + closing {
                window.holder = Some(viewer.clone());
                Then::Claim
            } else {
                Then::Nothing
            }
        };
        match then {
            Then::KeepLatest(h) => h.keep_latest(),
            Then::Claim => viewer.claim_size(false),
            Then::Nothing => {}
        }
    }

    fn typed(&self, viewer: &Arc<TmuxViewer>) {
        if !lk(&self.windows).contains_key(&viewer.key) {
            return;
        }
        if self.holds(viewer) && viewer.size_is_mine() {
            return;
        }
        let previous = {
            let mut w = lk(&self.windows);
            let Some(window) = w.get_mut(&viewer.key) else { return };
            window.holder.replace(viewer.clone())
        };
        viewer.claim_size(true);
        if let Some(p) = previous
            && !Arc::ptr_eq(&p, viewer)
        {
            p.release_size();
        }
    }

    fn holds_ptr(&self, key: &Key, ptr: *const TmuxViewer) -> bool {
        lk(&self.windows).get(key).and_then(|w| w.holder.as_ref()).is_some_and(|h| Arc::as_ptr(h) == ptr)
    }

    fn holds(&self, viewer: &Arc<TmuxViewer>) -> bool {
        self.holds_ptr(&viewer.key, Arc::as_ptr(viewer))
    }

    fn leave(&self, viewer: &TmuxViewer) {
        let ptr = viewer as *const TmuxViewer;
        let next = {
            let mut w = lk(&self.windows);
            let Some(window) = w.get_mut(&viewer.key) else { return };
            let Some(i) = window.viewers.iter().position(|v| Arc::as_ptr(v) == ptr) else { return };
            window.viewers.remove(i);
            let mut next = None;
            if window.holder.as_ref().is_some_and(|h| Arc::as_ptr(h) == ptr) {
                // The newest viewer left takes over, not as tmux's latest.
                window.holder = window.viewers.last().cloned();
                next = window.holder.clone();
            }
            if window.viewers.is_empty() {
                w.remove(&viewer.key);
            }
            next
        };
        if let Some(n) = next {
            n.claim_size(false);
        }
    }

    fn closing_add(&self, key: &Key, n: i64) {
        let mut c = lk(&self.closing);
        let v = c.entry(key.clone()).or_insert(0);
        *v += n;
        if *v <= 0 {
            c.remove(key);
        }
    }
}

/// The browser's side of a viewer: an accepted socket's sending half.
pub type WsSink = Arc<WsSocket>;

/// The sending half, plus what lets another task end the socket without waiting for a writer
/// that is stuck on a browser that stopped reading.
pub struct WsSocket {
    tx: tokio::sync::Mutex<SplitSink<WebSocket, Message>>,
    /// The close code another task asked for (0: none); `bridge` ends on it.
    kill_code: AtomicU16,
    killed: Notify,
    /// Any frame arrived since the last ping.
    alive: AtomicBool,
}

pub fn ws_sink(tx: SplitSink<WebSocket, Message>) -> WsSink {
    Arc::new(WsSocket { tx: tokio::sync::Mutex::new(tx), kill_code: AtomicU16::new(0), killed: Notify::new(), alive: AtomicBool::new(true) })
}

impl WsSocket {
    async fn send(&self, message: Message) -> Result<(), ()> {
        self.tx.lock().await.send(message).await.map_err(|_| ())
    }

    /// Close with `code`, waiting at most `CLOSE_WAIT` for the frame; the socket's own handler
    /// is told either way, so it ends (and its viewer with it) even when the frame cannot go.
    pub async fn close(&self, code: u16) {
        let frame = Message::Close(Some(CloseFrame { code, reason: "".into() }));
        let _ = tokio::time::timeout(CLOSE_WAIT, self.send(frame)).await;
        let _ = self.kill_code.compare_exchange(0, code, Ordering::Relaxed, Ordering::Relaxed);
        self.killed.notify_one();
    }

    async fn killed(&self) -> u16 {
        loop {
            let code = self.kill_code.load(Ordering::Relaxed);
            if code != 0 {
                return code;
            }
            self.killed.notified().await;
        }
    }

    /// Ping until the peer stops answering (or the ping cannot be sent in time).
    async fn keepalive(&self) {
        loop {
            tokio::time::sleep(PING_INTERVAL).await;
            self.alive.store(false, Ordering::Relaxed);
            if !matches!(tokio::time::timeout(PING_TIMEOUT, self.send(Message::Ping(Vec::new().into()))).await, Ok(Ok(()))) {
                return;
            }
            let end = Instant::now() + PING_TIMEOUT;
            while !self.alive.load(Ordering::Relaxed) {
                if Instant::now() >= end {
                    return;
                }
                tokio::time::sleep(Duration::from_millis(250)).await;
            }
        }
    }
}

/// Where a viewer's frames go (the socket in the service; a buffer in tests).
pub trait Peer: Send + Sync {
    fn send_text(&self, text: String) -> BoxFuture<'_, Result<(), ()>>;
    fn send_bytes(&self, data: Vec<u8>) -> BoxFuture<'_, Result<(), ()>>;
}

impl Peer for WsSink {
    fn send_text(&self, text: String) -> BoxFuture<'_, Result<(), ()>> {
        Box::pin(async move { self.send(Message::Text(text.into())).await })
    }
    fn send_bytes(&self, data: Vec<u8>) -> BoxFuture<'_, Result<(), ()>> {
        Box::pin(async move { self.send(Message::Binary(data.into())).await })
    }
}

enum Item {
    Text(String),
    Bytes(Vec<u8>),
    End,
}

/// Everything a viewer changes while it runs, behind one lock (Python's single-threaded loop).
struct State {
    me: Weak<TmuxViewer>,
    pane: String,
    window_id: String,
    output_prefixes: (Vec<u8>, Vec<u8>),
    wish: Option<(i64, i64)>,
    real: Option<(i64, i64)>,
    reported: Option<(i64, i64, bool)>,
    stdin: Option<mpsc::UnboundedSender<Vec<u8>>>,
    expected: VecDeque<Option<Part>>,
    block: Option<Block>,
    partial: Vec<u8>,
    parts: HashMap<PartKey, VecDeque<Vec<u8>>>,
    mode: Mode,
    rebuild_again: bool,
    paused: bool,
    last_seed: Option<Instant>,
    timer: Option<tokio::task::JoinHandle<()>>,
    queue: VecDeque<Item>,
    stream_bytes: usize,
    queued_bytes: usize,
    peak_queued_bytes: usize,
    resyncs: usize,
    ended_by_tmux: bool,
    failed: bool,
    closed: bool,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
enum PartKey {
    State,
    History,
    Main,
    Screen,
}

fn part_key(p: Part) -> Option<PartKey> {
    match p {
        Part::State => Some(PartKey::State),
        Part::History => Some(PartKey::History),
        Part::Main => Some(PartKey::Main),
        Part::Screen => Some(PartKey::Screen),
        Part::Holders => None,
    }
}

/// One browser socket's view of one pane. `start`, then `run` until it ends, then `close` on
/// every path. Bytes queue here, bounded (`MAX_QUEUE_BYTES`), so a slow browser costs only
/// itself: it is told, and rebuilt from tmux (FR-009).
pub struct TmuxViewer {
    pub target: Target,
    key: Key,
    sizes: Arc<SizeRegistry>,
    viewer: String,
    state: Mutex<State>,
    wake: Notify,
    backlog: Arc<AtomicUsize>,
    child: Mutex<Option<tokio::process::Child>>,
    stdout: Mutex<Option<tokio::process::ChildStdout>>,
    clients_before: Mutex<usize>,
}

impl TmuxViewer {
    pub fn new(target: Target, sizes: Arc<SizeRegistry>, wish: Option<(i64, i64)>) -> Arc<Self> {
        let key = (target.server.as_str(), target.session.clone(), target.window.clone());
        Arc::new_cyclic(|me| TmuxViewer {
            target,
            key,
            sizes,
            viewer: tmux::viewer_name(),
            state: Mutex::new(State {
                me: me.clone(),
                pane: String::new(),
                window_id: String::new(),
                output_prefixes: (Vec::new(), Vec::new()),
                wish,
                real: None,
                reported: None,
                stdin: None,
                expected: VecDeque::new(),
                block: None,
                partial: Vec::new(),
                parts: HashMap::new(),
                mode: Mode::Waiting,
                rebuild_again: false,
                paused: false,
                last_seed: None,
                timer: None,
                queue: VecDeque::new(),
                stream_bytes: 0,
                queued_bytes: 0,
                peak_queued_bytes: 0,
                resyncs: 0,
                ended_by_tmux: false,
                failed: false,
                closed: false,
            }),
            wake: Notify::new(),
            backlog: Arc::new(AtomicUsize::new(0)),
            child: Mutex::new(None),
            stdout: Mutex::new(None),
            clients_before: Mutex::new(0),
        })
    }

    fn st(&self) -> MutexGuard<'_, State> {
        lk(&self.state)
    }

    /// The most bytes this viewer ever held, and how often it was rebuilt (FR-009).
    pub fn stats(&self) -> (usize, usize) {
        let s = self.st();
        (s.peak_queued_bytes, s.resyncs)
    }

    /// Find the pane and attach. Nothing reaches the browser until `run`.
    pub async fn start(self: &Arc<Self>) -> Result<(), StartError> {
        let target = self.target.clone();
        let found = tokio::task::spawn_blocking(move || probe(&target))
            .await
            .map_err(|e| StartError::Io(std::io::Error::other(e.to_string())))??;
        if self.st().closed {
            return Err(StartError::Closed);
        }
        let found = found.ok_or(StartError::Gone)?;
        let argv = {
            let _g = tmux::on_server(self.target.server);
            tmux::control_argv(&self.target.session, &self.target.window, &self.viewer)?
        };
        *lk(&self.clients_before) = found.clients;
        {
            let mut s = self.st();
            s.pane = found.pane;
            s.window_id = found.window_id;
            s.set_output_prefixes();
        }
        let mut child = tokio::process::Command::new(&argv[0])
            .args(&argv[1..])
            .stdin(std::process::Stdio::piped())
            .stdout(std::process::Stdio::piped())
            .stderr(std::process::Stdio::null())
            .spawn()?;
        let mut stdin = child.stdin.take().ok_or_else(|| std::io::Error::other("no stdin"))?;
        *lk(&self.stdout) = child.stdout.take();
        let (tx, mut rx) = mpsc::unbounded_channel::<Vec<u8>>();
        let backlog = self.backlog.clone();
        tokio::spawn(async move {
            // Lines to tmux, in order; closing the channel closes tmux's input.
            while let Some(line) = rx.recv().await {
                let n = line.len();
                let ok = stdin.write_all(&line).await.is_ok();
                backlog.fetch_sub(n, Ordering::Relaxed);
                if !ok {
                    break;
                }
            }
            // tmux stopped reading: what is still queued never goes, so it is not backlog
            rx.close();
            while let Ok(line) = rx.try_recv() {
                backlog.fetch_sub(line.len(), Ordering::Relaxed);
            }
        });
        self.st().stdin = Some(tx);
        *lk(&self.child) = Some(child);
        if self.st().closed {
            self.close().await;
            return Err(StartError::Closed);
        }
        Ok(())
    }

    /// Pump until tmux or the browser ends this view; the close code to use.
    pub async fn run(self: &Arc<Self>, peer: &dyn Peer) -> u16 {
        let stdout = lk(&self.stdout).take();
        let me = self.clone();
        let reader = tokio::spawn(async move {
            let Some(mut out) = stdout else { return };
            let mut buf = vec![0u8; READ_CHUNK];
            loop {
                let n = match out.read(&mut buf).await {
                    Ok(0) | Err(_) => return,
                    Ok(n) => n,
                };
                if !me.st().feed(&buf[..n], &me.sizes) {
                    return;
                }
                me.wake.notify_one();
                tokio::task::yield_now().await; // the service also ingests hooks
            }
        });
        struct Abort(tokio::task::JoinHandle<()>);
        impl Drop for Abort {
            fn drop(&mut self) {
                self.0.abort();
            }
        }
        let mut reader = Abort(reader);
        let clients = *lk(&self.clients_before);
        self.sizes.join(self, clients);
        self.st().write_seed();
        self.wake.notify_one();
        let writer = self.write_to(peer);
        tokio::pin!(writer);
        let reader_done = tokio::select! {
            _ = &mut writer => false,
            res = &mut reader.0 => {
                if res.is_err_and(|e| e.is_panic()) {
                    self.st().failed = true; // a bug here shows as a failure, never a quiet terminal
                }
                true
            }
        };
        if self.st().failed {
            return CLOSE_FAILED;
        }
        if reader_done {
            self.enqueue(Item::End); // flush what tmux already sent, then stop
            let _ = tokio::time::timeout(STOP_WAIT, &mut writer).await;
        }
        drop(reader);
        self.end_code().await
    }

    async fn write_to(&self, peer: &dyn Peer) -> Result<(), ()> {
        loop {
            let next = {
                let mut s = self.st();
                match s.queue.pop_front() {
                    None => None,
                    Some(Item::End) => return Ok(()),
                    Some(Item::Text(t)) => Some(Item::Text(t)),
                    Some(Item::Bytes(b)) => {
                        let mut frame = b;
                        let n = frame.len();
                        s.account(n);
                        while let Some(Item::Bytes(head)) = s.queue.front() {
                            if frame.len() + head.len() > FRAME_BYTES {
                                break;
                            }
                            let Some(Item::Bytes(head)) = s.queue.pop_front() else { break };
                            s.account(head.len());
                            frame.extend(head);
                        }
                        Some(Item::Bytes(frame))
                    }
                }
            };
            match next {
                None => self.wake.notified().await,
                Some(Item::Text(t)) => peer.send_text(t).await?,
                Some(Item::Bytes(b)) => peer.send_bytes(b).await?,
                Some(Item::End) => return Ok(()),
            }
        }
    }

    async fn end_code(&self) -> u16 {
        if self.st().failed {
            return CLOSE_FAILED;
        }
        let target = self.target.clone();
        match tokio::task::spawn_blocking(move || probe(&target)).await {
            Ok(Ok(None)) => CLOSE_ENDED,
            // unreadable: never call a session ended on a guess (Principle V); or the client
            // went (detached, or killed) and the session is still there
            _ => CLOSE_RETRY,
        }
    }

    /// Every exit path. Closing its input ends the client; only then does its own session go.
    pub async fn close(&self) {
        let child = lk(&self.child).take();
        {
            let mut s = self.st();
            s.closed = true;
            if !s.pane.is_empty() {
                // Its pane paused first, which drops what is still queued for this client: a
                // control client that leaves with output queued kills the server (MEASURED, tmux
                // 3.6 on Linux: "fatal: not enough data"; tmux issue 5905, fixed after 3.8).
                // Pause, never "off": up to 3.8 "off" keeps the queue, which is that same crash.
                let line = format!("refresh-client -A '{}:pause'", s.pane);
                s.write_line(&line, 1, &[]);
            }
            s.stdin = None; // tmux's input closes once the writer drains
            if let Some(t) = s.timer.take() {
                t.abort();
            }
        }
        self.sizes.leave(self);
        let Some(mut child) = child else { return };
        self.sizes.closing_add(&self.key, 1);
        for step in 0..3 {
            match step {
                1 => {
                    if let Some(pid) = child.id() {
                        // SAFETY: signalling our own child process.
                        unsafe { libc::kill(pid as libc::pid_t, libc::SIGTERM) };
                    }
                }
                2 => {
                    let _ = child.start_kill();
                }
                _ => {}
            }
            if tokio::time::timeout(STOP_WAIT, child.wait()).await.is_ok() {
                break;
            }
        }
        self.sizes.closing_add(&self.key, -1);
        let (server, viewer) = (self.target.server, self.viewer.clone());
        let _ = tokio::task::spawn_blocking(move || {
            let _g = tmux::on_server(server);
            tmux::kill_viewer(&viewer)
        })
        .await;
    }

    /// A signed-in person's bytes, for this viewer's pane (Principle IV). Typing also takes the
    /// session's size (FR-010); a terminal's own focus and mouse reports do not. False when the
    /// bytes could not be made into lines for this pane (the socket then closes as failed).
    pub async fn type_bytes(self: &Arc<Self>, data: &[u8]) -> bool {
        if data.is_empty() {
            return true;
        }
        if is_typing(data) {
            self.sizes.typed(self);
        }
        {
            let mut s = self.st();
            let Ok(lines) = tmux::input_lines(&s.pane, data) else { return false };
            for line in lines {
                s.write_line(&line, 1, &[]);
            }
        }
        // as Python's drain: wait while tmux is not reading its input
        while self.backlog.load(Ordering::Relaxed) > WRITE_BACKLOG_MAX && !self.st().closed {
            tokio::time::sleep(Duration::from_millis(5)).await;
        }
        true
    }

    /// A browser's size. Only the holder's reaches tmux; `%layout-change` then reports it.
    pub fn wish_size(self: &Arc<Self>, cols: i64, rows: i64) {
        let holds = self.sizes.holds(self);
        let stalled = self.backlog.load(Ordering::Relaxed) > WRITE_BACKLOG_MAX;
        let mut s = self.st();
        s.wish = Some((cols, rows));
        if holds && !stalled {
            s.write_line(&format!("refresh-client -C {cols}x{rows}"), 1, &[]);
        }
    }

    fn size_is_mine(&self) -> bool {
        self.st().size_is_mine()
    }

    fn claim_size(&self, latest: bool) {
        let mut s = self.st();
        let mut commands = vec!["refresh-client -f !ignore-size".to_string()];
        if let Some((c, r)) = s.wish {
            commands.push(format!("refresh-client -C {c}x{r}"));
        }
        if latest {
            commands.push(s.select_window());
        }
        s.write_line(&commands.join(" ; "), commands.len(), &[]);
        s.report_size(&self.sizes);
        drop(s);
        self.wake.notify_one();
    }

    fn release_size(&self) {
        let mut s = self.st();
        s.write_line("refresh-client -f ignore-size", 1, &[]);
        s.report_size(&self.sizes);
        drop(s);
        self.wake.notify_one();
    }

    /// Another viewer attached, and tmux made it the latest: the holder takes that back, but
    /// only if it really sets the size now.
    fn keep_latest(&self) {
        let mut s = self.st();
        if s.real.is_some() && s.size_is_mine() {
            let line = s.select_window();
            s.write_line(&line, 1, &[]);
        }
    }

    fn enqueue(&self, item: Item) {
        self.st().enqueue(item);
        self.wake.notify_one();
    }
}

impl State {
    fn set_output_prefixes(&mut self) {
        let pane = self.pane.as_bytes();
        self.output_prefixes = ([b"%output ", pane, b" "].concat(), [b"%extended-output ", pane, b" "].concat());
    }

    fn size_is_mine(&self) -> bool {
        self.wish.is_none() || self.real == self.wish
    }

    fn select_window(&self) -> String {
        format!("select-window -t {}", self.window_id)
    }

    fn holds(&self, sizes: &SizeRegistry) -> bool {
        let Some(me) = self.me.upgrade() else { return false };
        sizes.holds_ptr(&me.key, Arc::as_ptr(&me))
    }

    fn report_size(&mut self, sizes: &SizeRegistry) {
        // Before the image (or while one is rebuilt) the image's own size frame, sent after its
        // reset, carries the latest size: a frame now would reach the viewer ahead of that reset.
        if self.mode != Mode::Live {
            return;
        }
        let Some(real) = self.real else { return };
        let mine = self.holds(sizes) && self.size_is_mine();
        let frame = (real.0, real.1, mine);
        if self.reported != Some(frame) {
            self.reported = Some(frame);
            self.enqueue(Item::Text(size_frame(frame)));
        }
    }

    /// One line of `commands` commands, the last `parts.len()` of them a rebuild's.
    fn write_line(&mut self, line: &str, commands: usize, parts: &[Part]) {
        let Some(tx) = &self.stdin else { return };
        if tx.is_closed() {
            return;
        }
        let mut bytes = line.as_bytes().to_vec();
        bytes.push(b'\n');
        let me = self.me.upgrade();
        let n = bytes.len();
        if let Some(me) = &me {
            me.backlog.fetch_add(n, Ordering::Relaxed);
        }
        if tx.send(bytes).is_err() {
            if let Some(me) = &me {
                me.backlog.fetch_sub(n, Ordering::Relaxed);
            }
            return;
        }
        for _ in 0..commands.saturating_sub(parts.len()) {
            self.expected.push_back(None);
        }
        self.expected.extend(parts.iter().map(|p| Some(*p)));
    }

    /// The rebuild: one line, so its commands run in one server step (P1).
    fn write_seed(&mut self) {
        self.timer = None;
        if self.closed {
            return;
        }
        self.mode = Mode::Seeding;
        self.last_seed = Some(Instant::now());
        let pane = self.pane.clone();
        let mut commands: Vec<String> = Vec::new();
        if self.paused {
            self.paused = false;
            commands.push(format!("refresh-client -A '{pane}:continue'"));
        }
        let parts = [Part::State, Part::History, Part::Main, Part::Screen];
        commands.push(format!("display-message -p -t {pane} '{}'", state_format()));
        commands.push(format!("capture-pane -p -e -J -S -{HISTORY_LINES} -E -1 -t {pane}"));
        commands.push(format!("capture-pane -p -e -N -a -q -t {pane}"));
        commands.push(format!("capture-pane -p -e -N -t {pane}"));
        self.write_line(&commands.join(" ; "), commands.len(), &parts);
    }

    /// Rebuild from tmux, at most once per RESYNC_MIN. Told, what waits is dropped.
    fn ask_rebuild(&mut self, tell: bool) {
        if tell || self.queued_bytes > MAX_QUEUE_BYTES {
            self.resyncs += 1;
            self.queue.clear();
            self.stream_bytes = 0;
            self.queued_bytes = 0;
            self.reported = None;
            self.enqueue(Item::Text(json!({"t": "resync"}).to_string()));
        }
        match self.mode {
            Mode::Seeding => {
                self.rebuild_again = true; // that image may already be too old
                return;
            }
            Mode::Waiting => return,
            Mode::Live => {}
        }
        self.mode = Mode::Waiting;
        let wait = self.last_seed.map_or(Duration::ZERO, |at| RESYNC_MIN.saturating_sub(at.elapsed()));
        let me = self.me.clone();
        if let Ok(rt) = tokio::runtime::Handle::try_current() {
            self.timer = Some(rt.spawn(async move {
                tokio::time::sleep(wait).await;
                if let Some(v) = me.upgrade() {
                    v.st().write_seed();
                    v.wake.notify_one();
                }
            }));
        }
    }

    fn feed(&mut self, chunk: &[u8], sizes: &SizeRegistry) -> bool {
        let mut data = std::mem::take(&mut self.partial);
        data.extend_from_slice(chunk);
        let mut lines: Vec<&[u8]> = data.split(|b| *b == b'\n').collect();
        let partial = lines.pop().unwrap_or(&[]).to_vec();
        if partial.len() > MAX_LINE_BYTES {
            self.failed = true;
            return false;
        }
        for line in lines {
            self.line(line, sizes);
        }
        self.partial = partial;
        !self.ended_by_tmux && !self.failed
    }

    fn line(&mut self, line: &[u8], sizes: &SizeRegistry) {
        if let Some(block) = &mut self.block {
            // Only this block's own number and time end it: a screen holding "%end" is text.
            if line == block.end.as_slice() || line == block.error.as_slice() {
                let failed = line == block.error.as_slice();
                let block = self.block.take().expect("block");
                self.block_done(block, failed, sizes);
            } else if block.part.is_some() {
                block.lines.push_back(line.to_vec());
                block.size += line.len();
                if block.part == Some(Part::History) {
                    while block.size > MAX_HISTORY_BYTES {
                        block.size -= block.lines.pop_front().map_or(0, |l| l.len());
                    }
                }
            } else if block.ours && line.starts_with(b"parse error") {
                self.failed = true; // one error for the whole line: the replies no longer match
            }
            return;
        }
        let (plain, extended) = self.output_prefixes.clone();
        if line.starts_with(&plain) {
            self.output(&line[plain.len()..]);
        } else if line.starts_with(&extended) {
            let from = extended.len() - 1;
            if let Some(i) = find(&line[from..], b" : ") {
                self.output(&line[from + i + 3..]);
            }
        } else if line.starts_with(b"%begin ") {
            self.begin(line);
        } else if line.starts_with(b"%layout-change ") {
            self.layout(line, sizes);
        } else if line.starts_with(b"%pause ") {
            if line == [b"%pause ", self.pane.as_bytes()].concat().as_slice() {
                self.paused = true;
                self.ask_rebuild(true);
            }
        } else if line.starts_with(b"%window-close ") || line.starts_with(b"%unlinked-window-close ") {
            if line.split(|b| *b == b' ').nth(1) == Some(self.window_id.as_bytes()) {
                self.ask_holders();
            }
        } else if line.starts_with(b"%window-pane-changed ") {
            self.pane_changed(line);
        } else if line == b"%exit" || line.starts_with(b"%exit ") {
            self.ended_by_tmux = true;
        }
    }

    /// Told this window closed: true only if the viewed session no longer holds it.
    fn ask_holders(&mut self) {
        let only_this = format!("#{{==:#{{window_id}},{}}}", self.window_id);
        let command = format!("list-windows -a -f '{only_this}' -F '#{{session_name}}'");
        self.write_line(&command, 1, &[Part::Holders]);
    }

    fn begin(&mut self, line: &[u8]) {
        let fields: Vec<&[u8]> = line.split(|b| *b == b' ').collect();
        if fields.len() != 4 {
            return;
        }
        let flags = std::str::from_utf8(fields[3]).ok().filter(|f| digits(f)).and_then(|f| f.parse::<u128>().ok());
        let ours = flags.is_some_and(|f| f & 1 == 1);
        let part = if ours { self.expected.pop_front().flatten() } else { None };
        let stamp = fields[1..].join(&b' ');
        self.block = Some(Block {
            part,
            ours,
            end: [b"%end ".as_slice(), &stamp].concat(),
            error: [b"%error ".as_slice(), &stamp].concat(),
            lines: VecDeque::new(),
            size: 0,
        });
    }

    fn block_done(&mut self, block: Block, failed: bool, sizes: &SizeRegistry) {
        if failed && !block.ours {
            self.failed = true; // the client's own start commands failed
            return;
        }
        let Some(part) = block.part else { return };
        if failed {
            self.ended_by_tmux = true; // the pane went: run's end code asks tmux what is left
            return;
        }
        if part == Part::Holders {
            let session = self.me.upgrade().map(|m| m.target.session.clone()).unwrap_or_default();
            self.ended_by_tmux = !block.lines.iter().any(|l| l.as_slice() == session.as_bytes());
            return;
        }
        if let Some(k) = part_key(part) {
            self.parts.insert(k, block.lines);
        }
        if part == Part::Screen {
            self.seed_done(sizes);
        }
    }

    fn seed_done(&mut self, sizes: &SizeRegistry) {
        let raw: Vec<u8> = self.parts.get(&PartKey::State).map(|l| l.iter().flatten().copied().collect()).unwrap_or_default();
        let text = String::from_utf8_lossy(&raw).into_owned();
        let values: Vec<&str> = text.split(',').collect();
        if values.len() != STATE_FIELDS.len() {
            self.failed = true;
            return;
        }
        let state: HashMap<&str, String> = STATE_FIELDS.iter().copied().zip(values.iter().map(|v| v.to_string())).collect();
        let empty = VecDeque::new();
        let get = |k: PartKey| self.parts.get(&k).unwrap_or(&empty);
        let image = rebuild_image(&state, get(PartKey::History), get(PartKey::Main), get(PartKey::Screen));
        let real = (num(&state, "pane_width"), num(&state, "pane_height"));
        let (Ok(image), (Ok(w), Ok(h))) = (image, real) else {
            self.failed = true;
            return;
        };
        self.real = Some((w, h));
        self.parts.clear();
        self.enqueue(Item::Text(json!({"t": "reset"}).to_string()));
        let mine = self.holds(sizes) && self.size_is_mine();
        self.reported = Some((w, h, mine));
        self.enqueue(Item::Text(size_frame((w, h, mine))));
        for frame in image.chunks(FRAME_BYTES) {
            self.enqueue(Item::Bytes(frame.to_vec()));
        }
        self.enqueue(Item::Text(json!({"t": "live"}).to_string()));
        self.mode = Mode::Live;
        if self.rebuild_again {
            self.rebuild_again = false;
            self.ask_rebuild(false);
        }
    }

    fn output(&mut self, value: &[u8]) {
        if self.mode != Mode::Live {
            return; // the image being built already holds it, or will
        }
        let value: Vec<u8> = if value.contains(&b'\\') {
            octal_re()
                .replace_all(value, |c: &regex::bytes::Captures| {
                    let s = std::str::from_utf8(&c[1]).unwrap_or("0");
                    vec![u8::from_str_radix(s, 8).unwrap_or(0)]
                })
                .into_owned()
        } else {
            value.to_vec()
        };
        if self.stream_bytes + value.len() > MAX_QUEUE_BYTES {
            self.ask_rebuild(true);
            return;
        }
        self.stream_bytes += value.len();
        self.enqueue(Item::Bytes(value));
    }

    fn layout(&mut self, line: &[u8], sizes: &SizeRegistry) {
        let fields: Vec<&[u8]> = line.split(|b| *b == b' ').collect();
        if fields.len() < 3 || fields[1] != self.window_id.as_bytes() {
            return;
        }
        let pane = &self.pane[1..];
        let Ok(re) = BRegex::new(&format!(r"(?-u)([0-9]+)x([0-9]+),[0-9]+,[0-9]+,{}", regex::escape(pane))) else { return };
        let layout = fields[2];
        for c in re.captures_iter(layout) {
            let end = c.get(0).map_or(0, |m| m.end());
            if layout.get(end).is_some_and(u8::is_ascii_digit) {
                continue; // (?![0-9])
            }
            let parse = |i: usize| std::str::from_utf8(&c[i]).ok().and_then(|s| s.parse::<i64>().ok());
            if let (Some(w), Some(h)) = (parse(1), parse(2)) {
                self.real = Some((w, h));
                self.report_size(sizes);
            }
            return;
        }
    }

    /// Someone at a native client chose another pane in this window: the view follows it.
    fn pane_changed(&mut self, line: &[u8]) {
        let text = String::from_utf8_lossy(line);
        let fields: Vec<&str> = text.split(' ').collect();
        if fields.len() != 3 || fields[1] != self.window_id || fields[2] == self.pane {
            return;
        }
        if !is_pane_id(fields[2]) {
            return;
        }
        self.pane = fields[2].to_string();
        self.set_output_prefixes();
        self.ask_rebuild(false);
    }

    fn enqueue(&mut self, item: Item) {
        if let Item::Bytes(b) = &item {
            self.queued_bytes += b.len();
            self.peak_queued_bytes = self.peak_queued_bytes.max(self.queued_bytes);
        }
        self.queue.push_back(item);
    }

    fn account(&mut self, size: usize) {
        self.queued_bytes = self.queued_bytes.saturating_sub(size);
        self.stream_bytes = self.stream_bytes.saturating_sub(size);
    }
}

fn find(hay: &[u8], needle: &[u8]) -> Option<usize> {
    hay.windows(needle.len()).position(|w| w == needle)
}

fn size_frame(frame: (i64, i64, bool)) -> String {
    json!({"t": "size", "cols": frame.0, "rows": frame.1, "mine": frame.2}).to_string()
}

/// Run one accepted socket against its viewer until something ends it; the close code to use.
/// `ended` answers the route's own rules (a close code, or None while allowed): asked on every
/// frame but pointer movement and every SESSION_CHECK, so output stops when a sign-in ends.
pub async fn bridge(
    mut rx: SplitStream<WebSocket>,
    sink: &WsSink,
    viewer: &Arc<TmuxViewer>,
    ended: &(dyn Fn() -> Option<u16> + Send + Sync),
    on_key: Option<&(dyn Fn() + Send + Sync)>,
) -> u16 {
    let from_browser = async {
        loop {
            let got = rx.next().await;
            sink.alive.store(true, Ordering::Relaxed);
            let data = match got {
                None | Some(Ok(Message::Close(_))) => return 1000,
                Some(Err(_)) => return CLOSE_RETRY, // the socket went
                Some(Ok(Message::Binary(b))) => Ok(b.to_vec()),
                Some(Ok(Message::Text(t))) => Err(t.to_string()),
                Some(Ok(_)) => continue, // ping and pong
            };
            let motion = matches!(&data, Ok(b) if is_motion(b));
            if !motion && let Some(code) = ended() {
                return code;
            }
            match data {
                Ok(bytes) => {
                    if bytes.len() > MAX_INPUT_FRAME {
                        return CLOSE_TOO_BIG;
                    }
                    if let Some(k) = on_key
                        && is_typing(&bytes)
                    {
                        k();
                    }
                    if !viewer.type_bytes(&bytes).await {
                        return CLOSE_FAILED;
                    }
                }
                Err(text) => {
                    if let Some((c, r)) = parse_size(&text) {
                        viewer.wish_size(c, r);
                    }
                }
            }
        }
    };
    let watch = async {
        loop {
            if let Some(code) = ended() {
                return code;
            }
            tokio::time::sleep(SESSION_CHECK).await;
        }
    };
    tokio::select! {
        c = from_browser => c,
        c = viewer.run(sink) => c,
        c = watch => c,
        c = sink.killed() => c,
        _ = sink.keepalive() => CLOSE_RETRY, // the browser went without a word
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn viewer() -> (Arc<TmuxViewer>, mpsc::UnboundedReceiver<Vec<u8>>) {
        let t = Target { server: Server::Main, session: "s".into(), window: "claude".into() };
        let v = TmuxViewer::new(t, Arc::new(SizeRegistry::default()), None);
        let (tx, rx) = mpsc::unbounded_channel();
        {
            let mut s = v.st();
            s.pane = "%3".into();
            s.window_id = "@1".into();
            s.set_output_prefixes();
            s.stdin = Some(tx);
        }
        (v, rx)
    }

    fn sent(rx: &mut mpsc::UnboundedReceiver<Vec<u8>>) -> Vec<String> {
        let mut out = Vec::new();
        while let Ok(l) = rx.try_recv() {
            out.push(String::from_utf8(l).unwrap());
        }
        out
    }

    #[tokio::test]
    async fn only_validated_input_reaches_tmux() {
        // Browser bytes become hex for the viewer's own pane, never a command or a flag.
        let (v, mut rx) = viewer();
        v.type_bytes(b"; kill-server\n").await;
        let lines = sent(&mut rx);
        assert_eq!(lines, vec!["send-keys -t %3 -H 3b 20 6b 69 6c 6c 2d 73 65 72 76 65 72 0a\n"]);
        // Sizes: integers in range only; anything else is ignored.
        assert_eq!(parse_size(r#"{"t":"size","cols":80,"rows":24}"#), Some((80, 24)));
        assert_eq!(parse_size(r#"{"t":"size","cols":"80;kill-server","rows":24}"#), None);
        assert_eq!(parse_size(r#"{"t":"size","cols":80.5,"rows":24}"#), None);
        assert_eq!(parse_size(r#"{"t":"size","cols":9999,"rows":24}"#), None);
        assert_eq!(size_from_query(Some("80"), Some("24")), Some((80, 24)));
        assert_eq!(size_from_query(Some("+80"), Some("24")), None);
        // A pane id tmux reports is used only when it is %digits.
        v.st().pane_changed(b"%window-pane-changed @1 %4;kill-server");
        assert_eq!(v.st().pane, "%3");
        v.st().pane_changed(b"%window-pane-changed @1 %7");
        assert_eq!(v.st().pane, "%7");
        // Mouse motion and focus reports are not typing.
        assert!(is_motion(b"\x1b[<35;10;5M"));
        assert!(!is_typing(b"\x1b[I"));
        assert!(is_typing(b"a"));
    }
}
