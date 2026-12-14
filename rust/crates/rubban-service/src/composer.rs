//! owner: service-conversation agent
//!
//! Board composer: type into the real session from the board (FR-052, FR-065; research R7, E16).
//! Port of `service/composer.py`.
//!
//! Delivery: the session must be idle (or, for a board message, Working with no request
//! pending) -> both mutexes (the launch's, then its conversation's) -> one bracketed paste ->
//! the screen shows the paste in the input box and no dialog -> the state re-checked -> exactly
//! one Enter. Text with control characters is refused before anything is sent. The record
//! keeps who, where, when and the outcome, never the text.
//!
//! This module is the only place allowed to press Enter or Escape in a session, and the only
//! one to press Up (Remote Control's panel only). Answering a permission request is the one
//! narrow, opt-in exception to Constitution IV (`Composer::answer`).
//!
//! Python ran the "guard" (binding and lock read again right before each key) on the event
//! loop's thread because sqlite3 connections are single-threaded. Here the connection sits
//! behind a `std::sync::Mutex`, so the worker thread that presses the key reads it itself,
//! right before the key, exactly as often.

use std::collections::{HashMap, HashSet};
use std::sync::{Arc, Mutex, MutexGuard, OnceLock};
use std::time::{Duration, Instant};

use chrono::Utc;
use regex::Regex;
use rubban_core::launch::tmux::{self, TmuxError};
use rubban_core::state::{self, Card, Lane};
use rubban_core::store::db::{self, StoreError};
use rubban_core::store::repo::{self, Launch};
use rusqlite::Connection;
use sha2::{Digest, Sha256};
use tokio::sync::OwnedMutexGuard;

/// The one SQLite connection, however it is held (the service's `Board`, or a test's mutex).
pub trait Conn: Send + Sync {
    fn conn(&self) -> crate::app::DbGuard<'_>;
}

impl Conn for parking_lot::ReentrantMutex<Connection> {
    fn conn(&self) -> crate::app::DbGuard<'_> {
        self.lock()
    }
}

impl Conn for crate::app::Board {
    fn conn(&self) -> crate::app::DbGuard<'_> {
        self.db()
    }
}

pub type Db = Arc<dyn Conn>;

pub const MAX_CHARS: usize = 8000;
/// What a Retry press types into a Rate-limited session (006 R4). Wire text, not copy.
pub const RETRY_TEXT: &str = "continue";
/// What a Compact press types (006 R2). Wire text, not copy.
pub const COMPACT_TEXT: &str = "/compact";
pub const SETTLE: Duration = Duration::from_millis(400);
pub const HOLD_TRIES: usize = 3;
pub const KEY_SETTLE: Duration = Duration::from_millis(200);
/// One Escape, then this pause before any other: two in a row open Claude Code's rewind picker.
pub const INTERRUPT_COOLDOWN: Duration = Duration::from_secs(3);
pub const INPUT_REGION_LINES: usize = 12;
const PASTE_PLACEHOLDER: &str = "[Pasted text";
const HEADER_GAP: usize = 2;
/// Only Bash is supported: it is the measured dialog.
pub const SUPPORTED_TOOLS: &[(&str, &str)] = &[("Bash", "Bash command")];
const RC_PANEL_CHOICES: [&str; 3] = ["Disconnect this session", "Show QR code", "Continue"];

macro_rules! re {
    ($name:ident, $pat:expr) => {
        fn $name() -> &'static Regex {
            static RE: OnceLock<Regex> = OnceLock::new();
            RE.get_or_init(|| Regex::new($pat).expect("valid regex"))
        }
    };
}

// Any of these on screen means a dialog is open: never press Enter (research E8, E16).
re!(dialog_re, r"Do you want to proceed\?|Esc to cancel|Yes, I trust this folder|Do you want to make this edit");
// C0 controls except tab and newline, DEL, and C1 controls (e.g. ESC, which ends a paste).
re!(control_re, r"[\x00-\x08\x0b-\x1f\x7f-\x{9f}]");
re!(border_re, r"^[\s\x{2500}-\x{257f}]+$");
re!(confirm_rc_re, r"Enable Remote Control|Never mind");
re!(rc_title_re, r"^\s*Remote Control\s*$");
re!(
    rc_available_re,
    r"^\s*This session is available in the Claude mobile app and at https://claude\.ai/code/session_[A-Za-z0-9]{8,64}\.\s*$"
);
re!(rc_option_re, r"^(\s*)(\x{276f}\s+)?(\S.*?)\s*$");
re!(rc_footer_re, r"^\s*Enter to select \x{00b7} Esc to continue\s*$");
re!(interrupted_re, r"Interrupted \x{00b7} What should Claude do instead\?");
re!(working_line_re, r"^[^\s\x{23fa}\x{276f}\x{23bf}] \w+\x{2026}(?: \(.*\))?\s*$");
re!(choice_re, r"(?m)^\s*\x{276f}\s*\d+\.\s");
re!(rule_re, r"^\x{2500}{10,}\s*$");
re!(dashed_re, r"^\s*\x{254c}{10,}\s*$");
re!(footer_line_re, r"^\s*Esc to cancel\b");
re!(question_line_re, r"^\s*Do you want to proceed\?\s*$");
re!(option_re, r"^\s*(\x{276f}\s*)?(\d+)\.\s+(\S.*?)\s*$");
// Only printable ASCII, no trailing space (akhiq T090 B-1).
re!(showable_re, r"^[\x20-\x7e]*[\x21-\x7e]$");

fn splitlines(s: &str) -> Vec<&str> {
    db::py::splitlines(s)
}

fn no_ws(s: &str) -> String {
    s.split_whitespace().collect()
}

/// A stable error code when `text` must not be sent, else None.
pub fn text_problem(text: &str) -> Option<&'static str> {
    if text.trim().is_empty() {
        return Some("empty_text");
    }
    if text.chars().count() > MAX_CHARS {
        return Some("text_too_long");
    }
    if control_re().is_match(text) {
        return Some("control_characters");
    }
    None
}

fn nonblank_tail(screen: &str) -> Vec<&str> {
    let lines: Vec<&str> = splitlines(screen).into_iter().filter(|l| !l.trim().is_empty()).collect();
    let from = lines.len().saturating_sub(INPUT_REGION_LINES);
    lines[from..].to_vec()
}

/// The last non-empty lines of the visible screen: where the input box (or a dialog) is.
fn bottom(screen: &str) -> String {
    nonblank_tail(screen).join("\n")
}

/// Claude Code's input box: from the last line holding its prompt marker to the bottom,
/// whitespace removed. Empty when there is no prompt on screen.
fn input_region(screen: &str) -> String {
    let lines = nonblank_tail(screen);
    match lines.iter().rposition(|l| l.contains('\u{276f}')) {
        None => String::new(),
        Some(start) => no_ws(&lines[start..].concat()),
    }
}

/// What the input box holds, whitespace removed, from its prompt marker to its bottom edge.
fn input_box(screen: &str) -> Option<String> {
    let lines = nonblank_tail(screen);
    let start = lines.iter().rposition(|l| l.contains('\u{276f}'))?;
    let mut parts: Vec<&str> = vec![lines[start].split_once('\u{276f}').map(|x| x.1).unwrap_or("")];
    for ln in &lines[start + 1..] {
        if border_re().is_match(ln) {
            break;
        }
        parts.push(ln);
    }
    Some(no_ws(&parts.concat()))
}

/// Whether the input box starts with `text` (whitespace aside): nothing typed before is in it.
pub fn holds_only(screen: &str, text: &str) -> bool {
    input_box(screen).is_some_and(|b| b.starts_with(&no_ws(text)))
}

/// Whether the input box holds `text` and nothing else (whitespace aside).
pub fn holds_exactly(screen: &str, text: &str) -> bool {
    input_box(screen).is_some_and(|b| b == no_ws(text))
}

/// Positive evidence that THIS paste sits in the input box (research R7).
pub fn shows_pasted(before: &str, after: &str, text: &str) -> bool {
    let (was, now) = (input_region(before), input_region(after));
    let stripped: Vec<char> = no_ws(text).chars().collect();
    let tail: String = stripped[stripped.len().saturating_sub(24)..].iter().collect();
    let placeholder = no_ws(PASTE_PLACEHOLDER);
    [placeholder.as_str(), tail.as_str()]
        .iter()
        .any(|m| !m.is_empty() && now.matches(m).count() > was.matches(m).count())
}

pub fn shows_working(screen: &str) -> bool {
    bottom(screen).lines().any(|l| working_line_re().is_match(l))
}

pub fn shows_choice(screen: &str) -> bool {
    choice_re().is_match(&bottom(screen))
}

/// A running turn on screen and no choice open under it: one Escape only stops the turn.
pub fn may_interrupt(screen: &str) -> bool {
    shows_working(screen) && !shows_choice(screen)
}

/// Positive evidence that an Escape stopped the turn.
pub fn interrupt_settled(before: &str, after: &str) -> bool {
    let (was, now) = (bottom(before), bottom(after));
    interrupted_re().find_iter(&now).count() > interrupted_re().find_iter(&was).count()
        && !input_region(after).is_empty()
        && !dialog_re().is_match(&now)
}

fn dialog_at_bottom(screen: &str) -> bool {
    dialog_re().is_match(&bottom(screen))
}

/// Which choice the cursor is on in Remote Control's status panel, or None unless the panel is
/// there exactly as measured.
pub fn rc_panel_cursor(screen: &str) -> Option<&'static str> {
    let lines: Vec<&str> =
        splitlines(screen).into_iter().filter(|l| !l.trim().is_empty()).map(str::trim_end).collect();
    if lines.len() < 6 {
        return None;
    }
    let last = &lines[lines.len() - 6..];
    let (title, available, options, footer) = (last[0], last[1], &last[2..5], last[5]);
    if !(rc_title_re().is_match(title) && rc_available_re().is_match(available) && rc_footer_re().is_match(footer)) {
        return None;
    }
    let mut cursor = Vec::new();
    for (line, choice) in options.iter().zip(RC_PANEL_CHOICES) {
        let m = rc_option_re().captures(line)?;
        let text = m.get(3).map_or("", |g| g.as_str());
        if !(text == choice || (choice == "Show QR code" && text.starts_with(&format!("{choice} ")))) {
            return None;
        }
        if text.contains('\u{276f}') {
            return None;
        }
        if m.get(2).is_some() {
            cursor.push(choice);
        }
    }
    (cursor.len() == 1).then(|| cursor[0])
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Dialog {
    /// this dialog: its command and its options
    pub fingerprint: String,
    /// exactly one cursor, on "1. Yes", with nothing else on that option
    pub yes_selected: bool,
}

/// Where `command` starts if it ends on line `end`, shown exactly under one indent.
fn command_at(lines: &[String], end: isize, command: &[&str]) -> Option<usize> {
    let top = end - command.len() as isize + 1;
    if top < 0 || command[0].is_empty() {
        return None;
    }
    let top = top as usize;
    let first = &lines[top];
    if !first.ends_with(command[0]) {
        return None;
    }
    let indent = &first[..first.len() - command[0].len()];
    if indent.is_empty() || !indent.trim().is_empty() {
        return None; // command lines are always indented: nothing in them reaches column 0
    }
    for (got, want) in lines[top..=(end as usize)].iter().zip(command) {
        let expect = if want.is_empty() { String::new() } else { format!("{indent}{want}") };
        if *got != expect {
            return None;
        }
    }
    Some(top)
}

/// Whether the screen can show `command` exactly, so the board may ever answer it.
pub fn answerable(command: &str) -> bool {
    !command.trim().is_empty() && showable_re().is_match(command)
}

fn sha256_hex(data: &[u8]) -> String {
    hex::encode(Sha256::digest(data))
}

/// The permission dialog for `tool` asking to run exactly `command`, at the bottom of the
/// visible screen, or None if what is there is not exactly that (Constitution IV).
pub fn parse_dialog(screen: &str, tool: &str, command: &str) -> Option<Dialog> {
    let header = SUPPORTED_TOOLS.iter().find(|(t, _)| *t == tool).map(|(_, h)| *h)?;
    let want: Vec<&str> = command.split('\n').collect();
    if !answerable(command) {
        return None;
    }
    let mut lines: Vec<String> = splitlines(screen).into_iter().map(|l| l.trim_end().to_string()).collect();
    while lines.last().is_some_and(|l| l.trim().is_empty()) {
        lines.pop();
    }
    if lines.is_empty() || !footer_line_re().is_match(lines.last()?) {
        return None;
    }
    let mut k = lines.len() as isize - 2;
    while k >= 0 && lines[k as usize].trim().is_empty() {
        k -= 1;
    }
    // (number, text, cursor, wrapped), bottom-up
    let mut options: Vec<(u64, String, bool, bool)> = Vec::new();
    let mut wrapped = false;
    while k >= 0 && !question_line_re().is_match(&lines[k as usize]) {
        let line = &lines[k as usize];
        if let Some(m) = option_re().captures(line) {
            let n: u64 = m[2].parse().ok()?;
            options.push((n, m[3].to_string(), m.get(1).is_some(), wrapped));
            wrapped = false;
        } else if line.contains('\u{276f}') || !line.starts_with("    ") || line.trim().is_empty() {
            return None; // only wrapped option text may sit between options
        } else {
            wrapped = true; // belongs to the option above it
        }
        k -= 1;
    }
    if k < 0 || options.is_empty() || wrapped {
        return None;
    }
    options.reverse();
    let numbers_ok = options.iter().enumerate().all(|(i, o)| o.0 == i as u64 + 1);
    if !numbers_ok || options[0].1 != "Yes" || !options.last()?.1.starts_with("No") {
        return None;
    }
    let cursors: Vec<u64> = options.iter().filter(|o| o.2).map(|o| o.0).collect();
    let yes_selected = cursors == [1] && !options[0].3;
    // Above the question: blank lines and dashed rules, then the command; every place it could
    // end is tried, and each must match it whole.
    let mut ends = vec![k - 1];
    while let Some(&e) = ends.last() {
        if e >= 0 && (lines[e as usize].trim().is_empty() || dashed_re().is_match(&lines[e as usize])) {
            ends.push(e - 1);
        } else {
            break;
        }
    }
    for end in ends {
        if end < 0 {
            continue;
        }
        let Some(top) = command_at(&lines, end, &want) else { continue };
        let top = top as isize;
        let mut j = top - 1;
        while j >= 0 && (top - 1 - j) < HEADER_GAP as isize && lines[j as usize].is_empty() {
            j -= 1; // only blank lines between the header and the command
        }
        if j > 0 && lines[j as usize].trim() == header && rule_re().is_match(&lines[j as usize - 1]) {
            let texts: Vec<&str> = options.iter().map(|o| o.1.as_str()).collect();
            let block = format!("{command}\n{}", texts.join("\n"));
            return Some(Dialog { fingerprint: sha256_hex(block.as_bytes()), yes_selected });
        }
    }
    None
}

/// What the board shows and the browser sends back: the answer is for exactly this.
pub fn command_digest(command: &str) -> String {
    sha256_hex(command.as_bytes())
}

/// The pending request whose dialog is still to be bound, if any.
pub fn dialog_wanted(conn: &Connection, launch: &Launch) -> Result<Option<String>, StoreError> {
    let Some((rid, tool)) = repo::pending_request(conn, &launch.id)? else { return Ok(None) };
    if tool.is_none() || repo::dialog_command(conn, &rid)?.is_none() {
        return Ok(None);
    }
    Ok(if repo::dialog_fingerprint(conn, &rid)?.is_some() { None } else { Some(rid) })
}

/// Bind the pending request to the dialog showing its command; `screen` was read for
/// `request_id`. Only the request pending now keeps its command (VI v1.4.0).
pub fn bind_dialog(
    conn: &Connection,
    launch: &Launch,
    screen: Option<&str>,
    request_id: Option<&str>,
) -> Result<(), StoreError> {
    let pending = repo::pending_request(conn, &launch.id)?;
    repo::forget_dialogs(conn, &launch.id, pending.as_ref().map(|p| p.0.as_str()))?;
    let (Some(screen), Some((rid, Some(tool)))) = (screen, pending) else { return Ok(()) };
    if Some(rid.as_str()) != request_id {
        return Ok(());
    }
    let Some(command) = repo::dialog_command(conn, &rid)? else { return Ok(()) };
    if repo::dialog_fingerprint(conn, &rid)?.is_some() {
        return Ok(());
    }
    if let Some(d) = parse_dialog(screen, &tool, &command) {
        repo::remember_dialog(conn, &rid, &d.fingerprint)?;
    }
    Ok(())
}

/// dialog_wanted, its screen read and bind_dialog in one call, all on this thread.
pub fn remember_dialog(conn: &Connection, launch: &Launch) -> Result<(), StoreError> {
    let wanted = dialog_wanted(conn, launch)?;
    let screen = match &wanted {
        Some(_) => tmux::capture(&launch.tmux_session, &launch.tmux_window, 0).ok().flatten(),
        None => None,
    };
    bind_dialog(conn, launch, screen.as_deref(), wanted.as_deref())
}

pub mod outcome {
    pub const DELIVERED: &str = "delivered";
    pub const REFUSED_WAITING: &str = "refused_waiting";
    pub const REFUSED_OFFLINE: &str = "refused_offline";
    pub const REFUSED_UNKNOWN: &str = "refused_unknown";
    pub const REFUSED_DISABLED: &str = "refused_disabled";
    pub const FAILED: &str = "failed";
}

/// An action's outcome and its stable code (the outcome when none is given). Python `Result`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Outcome {
    pub outcome: String,
    pub code: String,
}

impl Outcome {
    pub fn new(outcome: &str, code: &str) -> Self {
        Outcome { outcome: outcome.into(), code: if code.is_empty() { outcome.into() } else { code.into() } }
    }
    pub fn of(outcome: &str) -> Self {
        Self::new(outcome, "")
    }
    fn refused(code: &str) -> Self {
        Self::new("refused", code)
    }
}

/// Why an action stopped short inside a worker or between reads.
enum Halt {
    Guard(Outcome),
    Tmux,
    StateChanged,
    Draft,
    Store(StoreError),
}

impl From<TmuxError> for Halt {
    fn from(_: TmuxError) -> Self {
        Halt::Tmux
    }
}
impl From<StoreError> for Halt {
    fn from(e: StoreError) -> Self {
        Halt::Store(e)
    }
}

/// `Composer::holding`: what was to be held kept moving `HOLD_TRIES` times.
#[derive(Debug, thiserror::Error)]
#[error("launch_busy")]
pub struct UnsettledError;

/// Remote Control's state, as the composer reads and changes it (service-core's `remote`).
pub trait RcSwitch: Send + Sync {
    fn requested(&self, launch_id: &str) -> Option<String>;
    /// "on", "off" or "unknown"
    fn state_of(&self, launch_id: &str) -> String;
    fn request(&self, launch_id: &str, want: &str, title: Option<&str>);
    fn doubt(&self, launch_id: &str);
}

type LockMap = Mutex<HashMap<String, Arc<tokio::sync::Mutex<()>>>>;

/// Both mutexes of one action, held until dropped, and the conversation held.
pub struct Held {
    pub cid: Option<String>,
    _launch: Option<OwnedMutexGuard<()>>,
    _conv: Option<OwnedMutexGuard<()>>,
}

/// What a worker needs to re-check a launch right before its key.
#[derive(Clone)]
struct Guard {
    db: Db,
    checked: Arc<Mutex<HashMap<String, String>>>,
    launch_id: String,
}

impl Guard {
    /// Right before a paste or a key: still in the conversation its action was checked for,
    /// still running and not locked, else nothing goes.
    fn check(&self) -> Result<(), Halt> {
        let key = lock(&self.checked).get(&self.launch_id).cloned();
        let Some(key) = key else { return Err(Halt::Guard(Outcome::refused("not_running"))) };
        let conn = self.db.conn();
        match lock_block(&conn, &self.launch_id, Some(&key), &self.checked)? {
            Some(blocked) => Err(Halt::Guard(blocked)),
            None => Ok(()),
        }
    }
}

fn lock<T>(m: &Mutex<T>) -> MutexGuard<'_, T> {
    m.lock().unwrap_or_else(|p| p.into_inner())
}

fn lock_key_of(conn: &Connection, launch_id: &str) -> Result<String, StoreError> {
    Ok(repo::launch_conversation_of(conn, launch_id)?.unwrap_or_else(|| launch_id.to_string()))
}

/// 006 R3: refused while the conversation this launch works in now is locked on the board.
/// Under the mutex (`key`), the launch is read afresh too; `key` is remembered for the guard.
fn lock_block(
    conn: &Connection,
    launch_id: &str,
    key: Option<&str>,
    checked: &Mutex<HashMap<String, String>>,
) -> Result<Option<Outcome>, StoreError> {
    if let Some(key) = key {
        let fresh = repo::get_launch(conn, launch_id)?;
        if fresh.is_none_or(|l| l.ended_at.is_some()) || lock_key_of(conn, launch_id)? != key {
            return Ok(Some(Outcome::refused("not_running")));
        }
    }
    if let Some(cid) = repo::launch_conversation_of(conn, launch_id)?
        && repo::open_lock(conn, &cid)?.is_some()
    {
        return Ok(Some(Outcome::refused("locked")));
    }
    if let Some(key) = key {
        lock(checked).insert(launch_id.to_string(), key.to_string());
    }
    Ok(None)
}

fn blocked(lane: Lane, message: bool) -> Option<Outcome> {
    if matches!(lane, Lane::ReadyToReview | Lane::Idle) || (message && lane == Lane::Working) {
        return None;
    }
    Some(match lane {
        Lane::WaitingOnMe => Outcome::new(outcome::REFUSED_WAITING, "waiting_on_me"),
        Lane::Offline => Outcome::new(outcome::REFUSED_OFFLINE, "offline"),
        Lane::Working => Outcome::new(outcome::REFUSED_UNKNOWN, "working"),
        _ => Outcome::new(outcome::REFUSED_UNKNOWN, "unknown"),
    })
}

fn capture(launch: &Launch) -> Result<Option<String>, TmuxError> {
    tmux::capture(&launch.tmux_session, &launch.tmux_window, 0)
}

pub(crate) async fn blocking<T: Send + 'static>(f: impl FnOnce() -> T + Send + 'static) -> T {
    match tokio::task::spawn_blocking(f).await {
        Ok(v) => v,
        Err(e) => std::panic::resume_unwind(e.into_panic()),
    }
}

type Press = fn(&str, &str) -> tmux::Result<()>;

pub struct Composer {
    db: Db,
    pub enabled: bool,
    locks: LockMap,
    launch_locks: LockMap,
    /// In memory only, per launch: when Rubban last pressed Escape in it.
    escaped: Arc<Mutex<HashMap<String, Instant>>>,
    /// Per launch, the conversation key its action was last checked for under the mutexes.
    checked: Arc<Mutex<HashMap<String, String>>>,
}

impl Composer {
    pub fn new(db: Db, enabled: bool) -> Self {
        Composer {
            db,
            enabled,
            locks: Mutex::default(),
            launch_locks: Mutex::default(),
            escaped: Arc::default(),
            checked: Arc::default(),
        }
    }

    fn conn(&self) -> crate::app::DbGuard<'_> {
        self.db.conn()
    }

    fn guard_for(&self, launch: &Launch) -> Guard {
        Guard { db: self.db.clone(), checked: self.checked.clone(), launch_id: launch.id.clone() }
    }

    fn mutex(map: &LockMap, key: &str) -> Arc<tokio::sync::Mutex<()>> {
        lock(map).entry(key.to_string()).or_default().clone()
    }

    async fn take(&self, launch_id: &str, key: &str) -> (OwnedMutexGuard<()>, OwnedMutexGuard<()>) {
        let a = Self::mutex(&self.launch_locks, launch_id).lock_owned().await;
        let b = Self::mutex(&self.locks, key).lock_owned().await;
        (a, b)
    }

    /// Forget what is kept per launch for every launch not in `live` (it has ended); a mutex
    /// held or waited for stays.
    pub fn keep_only(&self, live: &HashSet<String>) -> Result<(), StoreError> {
        lock(&self.launch_locks).retain(|k, m| live.contains(k) || Arc::strong_count(m) > 1);
        lock(&self.escaped).retain(|k, _| live.contains(k));
        lock(&self.checked).retain(|k, _| live.contains(k));
        let keys: HashSet<String> = {
            let conn = self.conn();
            live.iter().map(|id| lock_key_of(&conn, id)).collect::<Result<_, _>>()?
        };
        lock(&self.locks).retain(|k, m| keys.contains(k) || Arc::strong_count(m) > 1);
        Ok(())
    }

    pub fn card_of(&self, launch: &Launch) -> Result<Card, StoreError> {
        let obs = repo::observations(&self.conn(), &launch.id)?;
        Ok(state::derive(&obs, launch.started_at, launch.ended_at, None, Utc::now().fixed_offset()))
    }

    fn lane_of(&self, launch: &Launch) -> Result<Lane, StoreError> {
        Ok(self.card_of(launch)?.acting_lane())
    }

    pub fn lock_key(&self, launch_id: &str) -> Result<String, StoreError> {
        lock_key_of(&self.conn(), launch_id)
    }

    fn pending(&self, launch: &Launch) -> Result<Option<(String, Option<String>)>, StoreError> {
        repo::pending_request(&self.conn(), &launch.id)
    }

    /// For lock, unlock and Restart: `resolve` names the (launch, conversation) to hold, taken
    /// in the one order, asked again once both are held; moved meanwhile, both are let go and
    /// the new pair taken, at most `HOLD_TRIES` times. Keep the `Held` while changing things.
    pub async fn holding(
        &self,
        resolve: impl Fn() -> (Option<String>, Option<String>),
    ) -> Result<Held, UnsettledError> {
        for _ in 0..HOLD_TRIES {
            let (launch_id, cid) = resolve();
            let a = match &launch_id {
                Some(l) => Some(Self::mutex(&self.launch_locks, l).lock_owned().await),
                None => None,
            };
            let b = match &cid {
                Some(c) => Some(Self::mutex(&self.locks, c).lock_owned().await),
                None => None,
            };
            if resolve() == (launch_id, cid.clone()) {
                return Ok(Held { cid, _launch: a, _conv: b });
            }
        }
        Err(UnsettledError)
    }

    fn lock_block(&self, launch: &Launch, key: Option<&str>) -> Result<Option<Outcome>, StoreError> {
        lock_block(&self.conn(), &launch.id, key, &self.checked)
    }

    fn record(&self, user_id: &str, launch_id: &str, outcome: &str, text: &str) -> Result<(), StoreError> {
        self.conn().execute(
            "INSERT INTO composer_entry (id, user_id, launch_id, sent_at, outcome, text, chars) \
             VALUES (?, ?, ?, ?, ?, '', ?)",
            rusqlite::params![db::new_id(), user_id, launch_id, db::now(), outcome, text.chars().count() as i64],
        )?;
        Ok(())
    }

    /// The common opening of every typing action: the lock read first, the conversation chosen
    /// before any wait (`conversation`, else the launch's now).
    fn opening(&self, launch: &Launch, conversation: Option<&str>) -> Result<Result<String, Outcome>, StoreError> {
        if let Some(locked) = self.lock_block(launch, None)? {
            return Ok(Err(locked));
        }
        Ok(Ok(match conversation {
            Some(c) => c.to_string(),
            None => self.lock_key(&launch.id)?,
        }))
    }

    /// Type a board message. `conversation`: the one it was written for (read by the caller
    /// before any wait); moved elsewhere once both mutexes are held, refused `not_running`.
    pub async fn deliver(
        &self,
        user_id: &str,
        launch: &Launch,
        text: &str,
        conversation: Option<&str>,
    ) -> Result<Outcome, StoreError> {
        let key = match self.opening(launch, conversation)? {
            Ok(k) => k,
            Err(o) => return Ok(o),
        };
        if !self.enabled {
            self.record(user_id, &launch.id, outcome::REFUSED_DISABLED, text)?;
            return Ok(Outcome::new(outcome::REFUSED_DISABLED, "composer_disabled"));
        }
        let _held = self.take(&launch.id, &key).await;
        if let Some(locked) = self.lock_block(launch, Some(&key))? {
            return Ok(locked);
        }
        self.deliver_held(user_id, launch, text, true).await
    }

    /// 006 R4: type RETRY_TEXT into a session Rate-limited now, as a board message is typed.
    pub async fn retry(&self, user_id: &str, launch: &Launch) -> Result<Outcome, StoreError> {
        let key = match self.opening(launch, None)? {
            Ok(k) => k,
            Err(o) => return Ok(o),
        };
        if !self.enabled {
            self.record(user_id, &launch.id, outcome::REFUSED_DISABLED, RETRY_TEXT)?;
            return Ok(Outcome::new(outcome::REFUSED_DISABLED, "composer_disabled"));
        }
        let _held = self.take(&launch.id, &key).await;
        if let Some(locked) = self.lock_block(launch, Some(&key))? {
            return Ok(locked);
        }
        let card = self.card_of(launch)?;
        if !(card.error && card.reason.as_deref() == Some("rate_limit")) {
            return Ok(Outcome::refused("not_rate_limited"));
        }
        if self.pending(launch)?.is_some() {
            return Ok(Outcome::new(outcome::REFUSED_WAITING, "waiting_on_me"));
        }
        self.deliver_held(user_id, launch, RETRY_TEXT, false).await
    }

    /// `deliver` under the session's mutexes, already held.
    async fn deliver_held(&self, user_id: &str, launch: &Launch, text: &str, message: bool) -> Result<Outcome, StoreError> {
        let mut block = blocked(self.lane_of(launch)?, message);
        if block.is_none() && message && self.pending(launch)?.is_some() {
            block = Some(Outcome::new(outcome::REFUSED_WAITING, "waiting_on_me"));
        }
        if let Some(b) = block {
            self.record(user_id, &launch.id, &b.outcome, text)?;
            return Ok(b);
        }
        let result = async {
            let Some(before) = self.screen(launch).await? else {
                return Ok(Outcome::new(outcome::FAILED, "tmux_failed"));
            };
            if !self.type_and_enter(launch, &before, text, false, false, message).await? {
                // The text sits in the input box unsent; the user can review it in the session.
                return Ok(Outcome::new(outcome::FAILED, "not_submitted_dialog"));
            }
            Ok::<_, Halt>(Outcome::of(outcome::DELIVERED))
        }
        .await;
        let result = match result {
            Ok(r) => r,
            Err(Halt::StateChanged) => Outcome::new(outcome::FAILED, "not_submitted_state_changed"),
            Err(Halt::Guard(r)) => {
                self.record(user_id, &launch.id, outcome::FAILED, text)?;
                return Ok(r);
            }
            Err(Halt::Tmux) | Err(Halt::Draft) => Outcome::new(outcome::FAILED, "tmux_failed"),
            Err(Halt::Store(e)) => return Err(e),
        };
        let kept = if result.outcome == outcome::DELIVERED { outcome::DELIVERED } else { outcome::FAILED };
        self.record(user_id, &launch.id, kept, text)?;
        Ok(result)
    }

    /// Stop the turn a working session is on: one Escape, only while Working with no request
    /// pending and no dialog or choice on screen, read right before the key.
    pub async fn interrupt(&self, launch: &Launch) -> Result<Outcome, StoreError> {
        let key = match self.opening(launch, None)? {
            Ok(k) => k,
            Err(o) => return Ok(o),
        };
        if !self.enabled {
            return Ok(Outcome::refused("composer_disabled"));
        }
        let _held = self.take(&launch.id, &key).await;
        if let Some(locked) = self.lock_block(launch, Some(&key))? {
            return Ok(locked);
        }
        let mut reason = interrupt_block(true, self.lane_of(launch)?, false);
        if reason.is_none() && self.pending(launch)?.is_some() {
            reason = Some("waiting_on_me");
        }
        if reason.is_none() && self.escaped_recently(&launch.id) {
            reason = Some("already_interrupting");
        }
        if let Some(r) = reason {
            return Ok(Outcome::refused(r));
        }
        let pressed = self.press_if(launch, may_interrupt, tmux::press_escape).await;
        lock(&self.escaped).insert(launch.id.clone(), Instant::now()); // sent or not known: wait
        let (before, sent) = match pressed {
            Ok(v) => v,
            Err(Halt::Guard(r)) => {
                lock(&self.escaped).remove(&launch.id); // nothing was sent: no wait
                return Ok(r);
            }
            Err(Halt::Store(e)) => return Err(e),
            Err(_) => return Ok(Outcome::new("failed", "tmux_failed")),
        };
        if !sent {
            lock(&self.escaped).remove(&launch.id);
            let dialog = before.as_deref().is_none_or(|b| dialog_at_bottom(b) || shows_choice(b));
            return Ok(Outcome::refused(if dialog { "dialog_showing" } else { "no_working_line" }));
        }
        tokio::time::sleep(SETTLE).await;
        let after = match self.screen(launch).await {
            Ok(a) => a,
            Err(_) => return Ok(Outcome::new("failed", "tmux_failed")),
        };
        if let (Some(b), Some(a)) = (&before, &after)
            && interrupt_settled(b, a)
        {
            // Observed by Rubban itself: Claude Code sends no Stop hook for an interrupt.
            let conn = self.conn();
            let prompt = repo::latest_prompt(&conn, &launch.id)?;
            repo::add_observation(
                &conn,
                &repo::NewObservation {
                    launch_id: Some(&launch.id),
                    source: "board:interrupt",
                    kind: state::BOARD_INTERRUPTED,
                    prompt_id: prompt.as_deref(),
                    ..Default::default()
                },
            )?;
            return Ok(Outcome::of("interrupted"));
        }
        Ok(Outcome::of("uncertain"))
    }

    fn escaped_recently(&self, launch_id: &str) -> bool {
        lock(&self.escaped).get(launch_id).is_some_and(|at| at.elapsed() < INTERRUPT_COOLDOWN)
    }

    /// Turn Remote Control on: `/remote-control <name>`, typed like a board message (same
    /// guards). `name` is checked by the caller.
    pub async fn remote_control_on(&self, launch: &Launch, remote: &dyn RcSwitch, name: &str) -> Result<Outcome, StoreError> {
        let key = match self.opening(launch, None)? {
            Ok(k) => k,
            Err(o) => return Ok(o),
        };
        if !self.enabled {
            return Ok(Outcome::refused("composer_disabled"));
        }
        let text = format!("/remote-control {}", name.trim());
        let _held = self.take(&launch.id, &key).await;
        if let Some(locked) = self.lock_block(launch, Some(&key))? {
            return Ok(locked);
        }
        if remote.requested(&launch.id).is_some() {
            return Ok(Outcome::refused("rc_requested"));
        }
        let st = remote.state_of(&launch.id);
        if st == "on" {
            return Ok(Outcome::refused("already_on"));
        }
        if st == "unknown" && launch.remote_control() {
            return Ok(Outcome::refused("rc_unknown"));
        }
        if let Some(b) = self.idle_block(launch)? {
            return Ok(b);
        }
        let run = async {
            let before = self.screen(launch).await?;
            if let Some(b) = &before
                && confirm_rc_re().is_match(&bottom(b))
            {
                return Ok(Outcome::new("confirm", "confirm_in_session"));
            }
            let Some(before) = before.filter(|b| !dialog_at_bottom(b)) else {
                return Ok(Outcome::refused("dialog_showing"));
            };
            if rc_panel_cursor(&before).is_some() {
                return Ok(Outcome::refused("already_on"));
            }
            if !self.type_and_enter(launch, &before, &text, true, false, false).await? {
                return Ok(Outcome::new("failed", "not_submitted_dialog"));
            }
            let after = self.screen(launch).await?;
            if after.as_deref().is_some_and(|a| rc_panel_cursor(a).is_some()) {
                self.leave_panel(launch).await?;
                return Ok(Outcome::new("unexpected", "already_on"));
            }
            remote.request(&launch.id, "on", Some(name.trim()));
            if after.as_deref().is_some_and(|a| confirm_rc_re().is_match(&bottom(a))) {
                return Ok(Outcome::new("confirm", "confirm_in_session"));
            }
            Ok::<_, Halt>(Outcome::of("requested"))
        };
        self.settle(run.await)
    }

    fn settle(&self, r: Result<Outcome, Halt>) -> Result<Outcome, StoreError> {
        Ok(match r {
            Ok(o) => o,
            Err(Halt::Tmux) => Outcome::new("failed", "tmux_failed"),
            Err(Halt::StateChanged) => Outcome::new("failed", "not_submitted_state_changed"),
            Err(Halt::Draft) => Outcome::new("failed", "not_submitted_draft"),
            Err(Halt::Guard(o)) => o,
            Err(Halt::Store(e)) => return Err(e),
        })
    }

    /// Disconnect Remote Control: its status panel's first choice, each key sent together with
    /// the screen read that shows the cursor where it must be.
    pub async fn remote_control_off(&self, launch: &Launch, remote: &dyn RcSwitch) -> Result<Outcome, StoreError> {
        let key = match self.opening(launch, None)? {
            Ok(k) => k,
            Err(o) => return Ok(o),
        };
        if !self.enabled {
            return Ok(Outcome::refused("composer_disabled"));
        }
        let _held = self.take(&launch.id, &key).await;
        if let Some(locked) = self.lock_block(launch, Some(&key))? {
            return Ok(locked);
        }
        if remote.requested(&launch.id).is_some() {
            return Ok(Outcome::refused("rc_requested"));
        }
        let st = remote.state_of(&launch.id);
        if st != "on" {
            return Ok(Outcome::refused(if st == "off" { "not_on" } else { "rc_unknown" }));
        }
        if let Some(b) = self.idle_block(launch)? {
            return Ok(b);
        }
        fn at_continue(s: &str) -> bool {
            rc_panel_cursor(s) == Some("Continue")
        }
        fn at_qr(s: &str) -> bool {
            rc_panel_cursor(s) == Some("Show QR code")
        }
        fn at_disconnect(s: &str) -> bool {
            rc_panel_cursor(s) == Some("Disconnect this session")
        }
        let run = async {
            let Some(before) = self.screen(launch).await?.filter(|b| !dialog_at_bottom(b)) else {
                return Ok(Outcome::refused("dialog_showing"));
            };
            if rc_panel_cursor(&before).is_none() {
                if !self.type_and_enter(launch, &before, "/remote-control", true, false, false).await? {
                    return Ok(Outcome::new("failed", "not_submitted_dialog"));
                }
                if !self.panel_at(launch, "Continue").await? {
                    tokio::time::sleep(SETTLE).await; // it may open late: one more look
                    if !self.panel_at(launch, "Continue").await? {
                        remote.doubt(&launch.id); // the command may have turned it on
                        return self.leave_panel(launch).await;
                    }
                }
            } else if !self.panel_at(launch, "Continue").await? {
                return self.leave_panel(launch).await;
            }
            for check in [at_continue as fn(&str) -> bool, at_qr] {
                if !self.press_if(launch, check, tmux::press_up).await?.1 {
                    return self.leave_panel(launch).await;
                }
                tokio::time::sleep(KEY_SETTLE).await;
            }
            if !self.press_if(launch, at_disconnect, tmux::press_enter).await?.1 {
                return self.leave_panel(launch).await;
            }
            remote.request(&launch.id, "off", None);
            Ok::<_, Halt>(Outcome::new("requested", "requested_off"))
        };
        self.settle(run.await)
    }

    /// 006 R2: type `/compact` only while idle, never with a dialog on screen, and only when the
    /// input box then holds exactly the command. `capable`: the CLI runs a pasted `/compact`.
    pub async fn compact(&self, user_id: &str, launch: &Launch, capable: bool) -> Result<Outcome, StoreError> {
        let key = match self.opening(launch, None)? {
            Ok(k) => k,
            Err(o) => return Ok(o),
        };
        if !self.enabled {
            return self.audited(user_id, launch, Outcome::refused("composer_disabled"));
        }
        if !capable {
            return self.audited(user_id, launch, Outcome::refused("too_old"));
        }
        let _held = self.take(&launch.id, &key).await;
        if let Some(locked) = self.lock_block(launch, Some(&key))? {
            return Ok(locked);
        }
        let r = self.compact_held(launch).await?;
        self.audited(user_id, launch, r)
    }

    async fn compact_held(&self, launch: &Launch) -> Result<Outcome, StoreError> {
        if let Some(b) = self.idle_block(launch)? {
            return Ok(b);
        }
        let run = async {
            let before = self.screen(launch).await?;
            let Some(before) = before.filter(|b| !dialog_at_bottom(b) && !shows_choice(b)) else {
                return Ok(Outcome::refused("dialog_showing"));
            };
            if !self.type_and_enter(launch, &before, COMPACT_TEXT, true, true, false).await? {
                return Ok(Outcome::new("failed", "not_submitted_dialog"));
            }
            Ok::<_, Halt>(Outcome::of("sent"))
        };
        self.settle(run.await)
    }

    fn audited(&self, user_id: &str, launch: &Launch, result: Outcome) -> Result<Outcome, StoreError> {
        let kept = if result.outcome == "sent" {
            outcome::DELIVERED
        } else if result.outcome == "failed" || result.code == "dialog_showing" {
            outcome::FAILED
        } else {
            match result.code.as_str() {
                "composer_disabled" => outcome::REFUSED_DISABLED,
                "waiting_on_me" => outcome::REFUSED_WAITING,
                "offline" => outcome::REFUSED_OFFLINE,
                _ => outcome::REFUSED_UNKNOWN,
            }
        };
        self.record(user_id, &launch.id, kept, COMPACT_TEXT)?;
        Ok(result)
    }

    fn idle_block(&self, launch: &Launch) -> Result<Option<Outcome>, StoreError> {
        let mut b = blocked(self.lane_of(launch)?, false);
        if b.is_none() && self.pending(launch)?.is_some() {
            b = Some(Outcome::new(outcome::REFUSED_WAITING, "waiting_on_me"));
        }
        Ok(b.map(|b| Outcome::refused(&b.code)))
    }

    /// The visible screen (no scrollback), read off the event loop.
    async fn screen(&self, launch: &Launch) -> Result<Option<String>, Halt> {
        let l = launch.clone();
        Ok(blocking(move || capture(&l)).await?)
    }

    /// The last screen read and its key, together, on a worker: `press` only when the screen is
    /// readable, shows no dialog at its bottom and passes `check`.
    async fn press_if(&self, launch: &Launch, check: fn(&str) -> bool, press: Press) -> Result<(Option<String>, bool), Halt> {
        self.press_when(launch, check, press).await
    }

    async fn press_when(
        &self,
        launch: &Launch,
        check: impl Fn(&str) -> bool + Send + 'static,
        press: Press,
    ) -> Result<(Option<String>, bool), Halt> {
        let l = launch.clone();
        let guard = self.guard_for(launch);
        blocking(move || {
            let screen = capture(&l)?;
            match &screen {
                Some(s) if !dialog_at_bottom(s) && check(s) => {}
                _ => return Ok((screen, false)),
            }
            guard.check()?; // binding and lock, read again right before the key
            press(&l.tmux_session, &l.tmux_window)?;
            Ok((screen, true))
        })
        .await
    }

    /// One bracketed paste, seen in the input box with no dialog showing, the session still in
    /// a sendable state, then one Enter. A `command` must start the box, an `exact` one must be
    /// all it holds, else Draft. False: left unsent.
    async fn type_and_enter(
        &self,
        launch: &Launch,
        before: &str,
        text: &str,
        command: bool,
        exact: bool,
        message: bool,
    ) -> Result<bool, Halt> {
        let (l, guard, t) = (launch.clone(), self.guard_for(launch), text.to_string());
        blocking(move || -> Result<(), Halt> {
            guard.check()?;
            tmux::paste(&l.tmux_session, &t, &l.tmux_window)?;
            Ok(())
        })
        .await?;
        tokio::time::sleep(SETTLE).await;
        if blocked(self.lane_of(launch)?, message).is_some() {
            return Err(Halt::StateChanged);
        }
        let draft = Arc::new(Mutex::new(false));
        let (d, b, t) = (draft.clone(), before.to_string(), text.to_string());
        let ready = move |screen: &str| {
            if !shows_pasted(&b, screen, &t) {
                return false;
            }
            let alone = if exact { holds_exactly(screen, &t) } else { holds_only(screen, &t) };
            if (command || exact) && !alone {
                *lock(&d) = true;
                return false;
            }
            true
        };
        let (_, entered) = self.press_when(launch, ready, tmux::press_enter).await?;
        if *lock(&draft) {
            return Err(Halt::Draft);
        }
        if !entered {
            return Ok(false);
        }
        if command || exact {
            tokio::time::sleep(SETTLE).await;
        }
        Ok(true)
    }

    async fn panel_at(&self, launch: &Launch, choice: &str) -> Result<bool, Halt> {
        Ok(self.screen(launch).await?.is_some_and(|s| rc_panel_cursor(&s) == Some(choice)))
    }

    /// Close the panel with Escape only if the verified panel is what sits at the bottom and no
    /// permission dialog shows; else press nothing.
    async fn leave_panel(&self, launch: &Launch) -> Result<Outcome, Halt> {
        if self.pending(launch)?.is_some() {
            return Ok(Outcome::refused("rc_panel_unexpected"));
        }
        let (_, escaped) = self.press_if(launch, |s| rc_panel_cursor(s).is_some(), tmux::press_escape).await?;
        if escaped {
            lock(&self.escaped).insert(launch.id.clone(), Instant::now());
        }
        Ok(Outcome::refused("rc_panel_unexpected"))
    }

    /// Constitution IV, the explicit-answer exception (FR-100 to FR-102): "Allow once" (Enter)
    /// or "Deny" (Escape) to ONE pending request, only if it is still the request the user saw,
    /// for the exact command shown (`digest`), and the screen shows the very dialog that asked
    /// it (same fingerprint), read twice right before the key with "Yes" selected.
    pub async fn answer(
        &self,
        user_id: &str,
        launch: &Launch,
        request: &str,
        decision: &str,
        digest: &str,
        enabled: bool,
    ) -> Result<Outcome, StoreError> {
        let key = match self.opening(launch, None)? {
            Ok(k) => k,
            Err(o) => return Ok(o),
        };
        if !enabled {
            return Ok(Outcome::refused("answering_disabled"));
        }
        if decision != "allow" && decision != "deny" {
            return Ok(Outcome::refused("bad_request"));
        }
        if launch.hook_token_hash.is_none() {
            return Ok(Outcome::refused("unverified_session")); // its events are not proven
        }
        let _held = self.take(&launch.id, &key).await;
        if let Some(locked) = self.lock_block(launch, Some(&key))? {
            return Ok(locked);
        }
        if self.lane_of(launch)? != Lane::WaitingOnMe {
            return Ok(Outcome::refused("not_waiting"));
        }
        let pending = self.pending(launch)?;
        let tool = match pending {
            Some((pid, tool)) if pid == request => tool,
            _ => return Ok(Outcome::refused("request_changed")),
        };
        let (command, expected) = {
            let conn = self.conn();
            (repo::dialog_command(&conn, request)?, repo::dialog_fingerprint(&conn, request)?)
        };
        let (Some(command), Some(expected), Some(tool)) = (command, expected, tool) else {
            return Ok(Outcome::refused("dialog_unseen"));
        };
        if digest != command_digest(&command) {
            return Ok(Outcome::refused("request_changed")); // not what this user was shown
        }
        // Reserve this request's one answer first, so nothing slow sits between the last
        // screen read and the key. A refusal below gives it back.
        let reserved = self.conn().execute(
            "INSERT INTO permission_answer (id, request_id, launch_id, user_id, decision, outcome, answered_at) \
             VALUES (?, ?, ?, ?, ?, 'sending', ?)",
            rusqlite::params![db::new_id(), request, launch.id, user_id, decision, db::now()],
        );
        match reserved {
            Ok(_) => {}
            Err(rusqlite::Error::SqliteFailure(e, _)) if e.code == rusqlite::ErrorCode::ConstraintViolation => {
                return Ok(Outcome::refused("already_answered"));
            }
            Err(e) => return Err(e.into()),
        }
        let set_outcome = |v: &str| -> Result<(), StoreError> {
            self.conn()
                .execute("UPDATE permission_answer SET outcome = ? WHERE request_id = ?", rusqlite::params![v, request])?;
            Ok(())
        };
        let give_back = || -> Result<(), StoreError> {
            self.conn().execute("DELETE FROM permission_answer WHERE request_id = ?", [request])?;
            Ok(())
        };
        let (l, guard, escaped) = (launch.clone(), self.guard_for(launch), self.escaped.clone());
        let (tool2, command2, expected2, allow) = (tool.clone(), command.clone(), expected.clone(), decision == "allow");
        let sent = blocking(move || -> Result<bool, Halt> {
            let same_dialog = || -> Result<bool, Halt> {
                let screen = capture(&l)?;
                let d = screen.as_deref().and_then(|s| parse_dialog(s, &tool2, &command2));
                Ok(d.is_some_and(|d| d.fingerprint == expected2 && d.yes_selected))
            };
            if !(same_dialog()? && same_dialog()?) {
                return Ok(false);
            }
            guard.check()?; // binding and lock, read again before the key
            if allow {
                tmux::press_enter(&l.tmux_session, &l.tmux_window)?;
            } else {
                lock(&escaped).insert(l.id.clone(), Instant::now());
                tmux::press_escape(&l.tmux_session, &l.tmux_window)?;
            }
            Ok(true)
        })
        .await;
        let after = match sent {
            Ok(false) => {
                give_back()?;
                return Ok(Outcome::refused("dialog_unclear")); // nothing sent: may be retried
            }
            Ok(true) => {
                tokio::time::sleep(SETTLE).await;
                match self.screen(launch).await {
                    Ok(a) => a,
                    Err(_) => {
                        set_outcome("failed")?;
                        return Ok(Outcome::new("failed", "tmux_failed"));
                    }
                }
            }
            Err(Halt::Guard(o)) => {
                give_back()?;
                return Ok(o); // nothing sent: the request's one answer is given back
            }
            Err(Halt::Store(e)) => return Err(e),
            Err(_) => {
                set_outcome("failed")?;
                return Ok(Outcome::new("failed", "tmux_failed"));
            }
        };
        let still = after.as_deref().and_then(|a| parse_dialog(a, &tool, &command));
        let gone = after.is_some() && still.is_none_or(|s| s.fingerprint != expected);
        set_outcome(if gone { "answered" } else { "uncertain" })?;
        if gone {
            // Observed by Rubban itself: the dialog left the screen after its answer.
            let conn = self.conn();
            let prompt = repo::request_prompt(&conn, request)?;
            repo::add_observation(
                &conn,
                &repo::NewObservation {
                    launch_id: Some(&launch.id),
                    source: "board:answer",
                    kind: if decision == "allow" { state::BOARD_ALLOWED } else { state::BOARD_DENIED },
                    prompt_id: prompt.as_deref(),
                    ..Default::default()
                },
            )?;
            repo::forget_dialogs(&conn, &launch.id, None)?; // the command goes now
        }
        Ok(Outcome::of(if gone { "answered" } else { "uncertain" }))
    }
}

/// The one composer of a service (its mutexes and Escape cooldown are shared), kept in the
/// board's type map; made on first use with the composer switch as it is then (as Python).
#[derive(Default)]
pub struct ComposerCell(OnceLock<Arc<Composer>>);

pub fn composer(board: &crate::app::AppState) -> Arc<Composer> {
    let cell = board.ext::<ComposerCell>();
    cell.0
        .get_or_init(|| {
            let enabled = board.service().composer.enabled;
            Arc::new(Composer::new(board.clone() as Db, enabled))
        })
        .clone()
}

impl RcSwitch for crate::remote::RemoteControl {
    fn requested(&self, launch_id: &str) -> Option<String> {
        crate::remote::RemoteControl::requested(self, launch_id)
    }
    fn state_of(&self, launch_id: &str) -> String {
        self.state(launch_id).state.to_string()
    }
    fn request(&self, launch_id: &str, want: &str, title: Option<&str>) {
        crate::remote::RemoteControl::request(self, launch_id, want, Utc::now().fixed_offset(), title)
    }
    fn doubt(&self, launch_id: &str) {
        crate::remote::RemoteControl::doubt(self, launch_id)
    }
}

/// Why the composer is unavailable for a card, or None when it can be used.
pub fn block_reason(enabled: bool, lane: Lane, locked: bool) -> Option<String> {
    if locked {
        return Some("locked".into());
    }
    if !enabled {
        return Some("composer_disabled".into());
    }
    blocked(lane, true).map(|b| b.code)
}

/// Why Remote Control cannot be turned on (or, `turn_on` false, off) from the board now.
#[allow(clippy::too_many_arguments)]
pub fn remote_control_block(
    enabled: bool,
    lane: Lane,
    state: &str,
    waiting: bool,
    turn_on: bool,
    requested: bool,
    started_on: bool,
    locked: bool,
) -> Option<String> {
    if locked {
        return Some("locked".into());
    }
    if !enabled {
        return Some("composer_disabled".into());
    }
    if requested {
        return Some("rc_requested".into());
    }
    if turn_on && state == "on" {
        return Some("already_on".into());
    }
    if turn_on && state == "unknown" && started_on {
        return Some("rc_unknown".into());
    }
    if !turn_on && state != "on" {
        return Some(if state == "off" { "not_on" } else { "rc_unknown" }.into());
    }
    if waiting {
        return Some("waiting_on_me".into());
    }
    blocked(lane, false).map(|b| b.code)
}

/// Why Interrupt is unavailable for a card, or None when it can be used.
pub fn interrupt_block(enabled: bool, lane: Lane, locked: bool) -> Option<&'static str> {
    if locked {
        return Some("locked");
    }
    if !enabled {
        return Some("composer_disabled");
    }
    match lane {
        Lane::WaitingOnMe => Some("waiting_on_me"), // Escape would deny the pending request
        Lane::Offline => Some("offline"),
        Lane::Working => None,
        _ => Some("not_working"),
    }
}

/// Retry sends "continue" only to a Rate-limited session, through the composer's guards.
pub fn retry_block(enabled: bool, lane: Lane, locked: bool, waiting: bool, rate_limited: bool) -> Option<String> {
    if locked {
        return Some("locked".into());
    }
    if !enabled {
        return Some("composer_disabled".into());
    }
    if !rate_limited {
        return Some("not_rate_limited".into());
    }
    if waiting {
        return Some("waiting_on_me".into());
    }
    blocked(lane, false).map(|b| b.code)
}

/// Compact types `/compact` only while idle with nothing asked, on a CLI measured to run it.
pub fn compact_block(enabled: bool, lane: Lane, locked: bool, waiting: bool, capable: bool) -> Option<String> {
    if locked {
        return Some("locked".into());
    }
    if !enabled {
        return Some("composer_disabled".into());
    }
    if !capable {
        return Some("too_old".into());
    }
    if waiting {
        return Some("waiting_on_me".into());
    }
    blocked(lane, false).map(|b| b.code)
}

/// An upload needs a conversation to keep it under, and a CLI that reads an image by path.
pub fn attach_block(enabled: bool, locked: bool, capable: bool, conversation: bool) -> Option<&'static str> {
    if locked {
        return Some("locked");
    }
    if !enabled {
        return Some("composer_disabled");
    }
    if !capable {
        return Some("too_old");
    }
    if conversation { None } else { Some("no_conversation") }
}

#[cfg(test)]
mod tests {
    use super::*;

    const RULE: &str = "────────────────────────────────────────";

    fn screen(command_lines: &[&str], cursor_on_yes: bool) -> String {
        let mut s = vec!["some output above".to_string(), RULE.to_string(), " Bash command".into(), String::new()];
        for l in command_lines {
            s.push(format!("   {l}"));
        }
        s.push(String::new());
        s.push(" Do you want to proceed?".into());
        s.push(format!(" {} 1. Yes", if cursor_on_yes { "\u{276f}" } else { " " }));
        s.push("   2. Yes, and don't ask again for this command".into());
        s.push("   3. No, and tell Claude what to do differently (esc)".into());
        s.push(String::new());
        s.push(" Esc to cancel · Tab to amend".into());
        s.join("\n")
    }

    #[test]
    fn text_problem_limits() {
        assert_eq!(text_problem("   "), Some("empty_text"));
        assert_eq!(text_problem(&"a".repeat(MAX_CHARS)), None);
        assert_eq!(text_problem(&"\u{0628}".repeat(MAX_CHARS + 1)), Some("text_too_long")); // chars, not bytes
        assert_eq!(text_problem("hi\x1b[201~rm -rf"), Some("control_characters"));
        assert_eq!(text_problem("hi\u{9b}"), Some("control_characters"));
        assert_eq!(text_problem("line one\n\tline two"), None);
    }

    #[test]
    fn answer_needs_the_exact_dialog_on_screen() {
        let s = screen(&["ls -la /tmp"], true);
        let d = parse_dialog(&s, "Bash", "ls -la /tmp").expect("the measured dialog");
        assert!(d.yes_selected);
        // Another command, another tool, a moved cursor or a non-ASCII command never match.
        assert_eq!(parse_dialog(&s, "Bash", "ls -la /"), None);
        assert_eq!(parse_dialog(&s, "Edit", "ls -la /tmp"), None);
        assert!(!parse_dialog(&screen(&["ls -la /tmp"], false), "Bash", "ls -la /tmp").unwrap().yes_selected);
        assert_eq!(parse_dialog(&screen(&["echo \u{202e}x"], true), "Bash", "echo \u{202e}x"), None);
        // A command line posing at column 0 as the header is never the dialog.
        let forged = s.replace("   ls -la /tmp", "Bash command");
        assert_eq!(parse_dialog(&forged, "Bash", "ls -la /tmp"), None);
        // A multi-line command cannot be shown exactly: never answered from the board.
        let two = screen(&["cd /tmp &&", "  ls"], true);
        assert_eq!(parse_dialog(&two, "Bash", "cd /tmp &&\n  ls"), None);
        assert_eq!(command_digest("x").len(), 64);
    }

    #[test]
    fn paste_evidence_is_the_input_box_only() {
        let before = "old reply mentions hello world\n\u{276f} \n";
        let after = "old reply mentions hello world\n\u{276f} hello world\n";
        assert!(shows_pasted(before, after, "hello world"));
        assert!(!shows_pasted(before, before, "hello world"));
        assert!(holds_only(after, "hello"));
        assert!(!holds_exactly(after, "hello"));
        assert!(may_interrupt("\u{273b} Brewing\u{2026} (6s \u{b7} 82 tokens)\n\u{276f} \n"));
        assert!(!may_interrupt("\u{23fa} Brewing\u{2026}\n"));
    }
}
