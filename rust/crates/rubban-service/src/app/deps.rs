//! service-core: the calls service-core's modules make into modules other porters own (usage,
//! files, plans, workbench_files, attachments, terminal, console, prs, composer), each as one
//! adapter so the call sites stay Python-shaped. Failures are logged and give the neutral
//! answer (no usage, no files, no plan), as the Python call sites suppress them.

use std::collections::{HashMap, HashSet};
use std::path::{Path, PathBuf};
use std::sync::Arc;

use chrono::{DateTime, FixedOffset};
use rubban_core::paths::Locations;
use rubban_core::state::{Card, Obs};
use rubban_core::store::repo::{Conversation, Launch, PlanVersion, RoomMessage};
use rusqlite::Connection;
use serde_json::{Map, Value};

use super::Board;
use crate::console::ConsoleManager;
use crate::terminal::Terminals;

pub use crate::files::FileRef;

fn warn<T, E: std::fmt::Display>(what: &str, r: Result<T, E>) -> Option<T> {
    r.map_err(|e| tracing::warn!("{what}: {e}")).ok()
}

// --- usage -----------------------------------------------------------------------------------

pub fn usage_card_fields(conn: &Connection, launch: &Launch, card: &Card, obs: &[Obs], now: DateTime<FixedOffset>, show_cost: bool) -> Map<String, Value> {
    match warn("usage", crate::usage::card_fields(conn, launch, card, obs, now, show_cost)) {
        Some(Value::Object(m)) => m,
        _ => Map::new(),
    }
}

pub fn usage_session_reset(conn: &Connection, launch: &Launch, card: &Card) -> Option<String> {
    warn("usage", crate::usage::session_reset(conn, launch, card)).flatten()
}

pub fn usage_plan_json(conn: &Connection) -> Option<Value> {
    warn("usage", crate::usage::plan_json(conn, None)).filter(|v| !v.is_null())
}

pub fn usage_plan_signature(plan: Option<&Value>) -> String {
    crate::usage::plan_signature(plan.unwrap_or(&Value::Null))
}

// --- files / workbench_files / plans / attachments -------------------------------------------

pub fn conversation_root(c: Option<&Conversation>) -> Option<PathBuf> {
    crate::files::conversation_root(c)
}

/// `live.file_refs`: the files a page's agent replies name in `root`, opened once, newest reply
/// first, within one walk budget (filesystem only).
pub fn file_refs(messages: &[RoomMessage], root: &Path) -> HashMap<String, Vec<FileRef>> {
    let mut found = HashMap::new();
    let Ok(top) = crate::files::open_root(root) else { return found };
    let mut budget = crate::files::Budget::default();
    for m in messages.iter().rev() {
        if crate::live::AGENT_AUTHORS.contains(&m.author.as_str()) && !m.text.is_empty() && budget.walks > 0 {
            found.insert(m.id.clone(), crate::files::references(&m.text, root, &top, &mut budget));
        }
    }
    found
}

pub fn record_found(conn: &Connection, conversation_id: &str, found: &HashMap<String, Vec<FileRef>>) {
    warn("file versions", crate::workbench_files::record_found(conn, conversation_id, found.iter().map(|(k, v)| (k.as_str(), v.as_slice()))));
}

pub fn reply_files(root: &Path, text: &str) -> Vec<FileRef> {
    crate::workbench_files::reply_files(Some(root), text)
}

pub fn plans_capture(conn: &Connection, locs: &Locations, launch_id: &str, conversation_id: &str, max_age_days: Option<i64>) -> bool {
    warn("a plan document could not be captured", crate::plans::capture(conn, locs, launch_id, conversation_id, max_age_days)).flatten().is_some()
}

pub fn plans_capture_open(conn: &Connection, locs: &Locations, conversation_id: &str, max_age_days: Option<i64>) {
    warn("a plan document could not be captured", crate::plans::capture_open(conn, locs, conversation_id, max_age_days));
}

pub fn plans_latest(conn: &Connection, locs: &Locations, conversation_id: &str, max_age_days: Option<i64>) -> Option<(PlanVersion, String)> {
    warn("plan", crate::plans::latest(conn, locs, conversation_id, max_age_days)).flatten()
}

pub fn plans_read_text(locs: &Locations, v: &PlanVersion) -> Option<String> {
    crate::plans::read_text(locs, v)
}

pub fn plans_expire(conn: &Connection, locs: &Locations, conversation_id: &str, max_age_days: i64) {
    warn("plan expiry", crate::plans::expire(conn, locs, conversation_id, max_age_days));
}

/// `plans.clear_record` (without the attachment folder), then the folder off the runtime.
pub async fn clear_record(board: &Board, conversation_id: &str) {
    warn("clear", crate::plans::clear_record(&board.db(), &board.locs, conversation_id, false));
    let (locs, cid) = (board.locs.clone(), conversation_id.to_string());
    let _ = tokio::task::spawn_blocking(move || crate::attachments::remove_folder(&locs, &cid)).await;
}

pub fn attachments_sweep(conn: &Connection, locs: &Locations) {
    warn("attachments sweep", crate::attachments::sweep(conn, locs));
    crate::attachments::sweep_strays(conn, locs, None);
}

// --- terminal / console / prs / composer -----------------------------------------------------

/// Whether the web terminal is attached (Python `board.terminal is not None`).
pub fn terminal_on(board: &Board) -> bool {
    board.ext_get::<Terminals>().is_some()
}

pub async fn terminal_close_sessions(board: &Board, ids: &[String]) {
    if let Some(t) = board.ext_get::<Terminals>() {
        t.close_sessions(ids).await;
    }
}

pub async fn terminal_close_dead_sessions(board: &Arc<Board>) {
    if let Some(t) = board.ext_get::<Terminals>() {
        t.close_dead_sessions(board).await;
    }
}

/// At service start: the terminal (`[terminal] enabled`), the console (`[console] enabled`
/// with the terminal) and the owner's own gh, found once.
pub fn attach_services(board: &Arc<Board>) {
    let (terminal, console, idle) = {
        let s = board.service();
        (s.terminal.enabled, s.console.enabled, s.terminal.idle_minutes)
    };
    board.ext_set(Arc::new(crate::prs::Prs::new(crate::prs::find_gh())));
    if terminal {
        let t = Arc::new(Terminals::default());
        board.ext_set(t.clone());
        if console {
            board.ext_set(Arc::new(ConsoleManager::new(idle, t)));
        }
    }
    let b = Arc::downgrade(board);
    board.ext_set(Arc::new(super::ConsoleSwitch(Box::new(move || b.upgrade().map(|b| crate::console::switch(&b)).unwrap_or("off")))));
}

pub fn console_kill_leftovers() {
    crate::console::kill_leftovers();
}

pub fn composer_keep_only(board: &Arc<Board>, live: &HashSet<String>) {
    warn("composer", crate::composer::composer(board).keep_only(live));
}

pub async fn console_tick(board: &Arc<Board>) {
    if let Some(m) = board.ext_get::<ConsoleManager>() {
        m.tick(board).await;
    }
}

pub async fn stop_services(board: &Arc<Board>) {
    match board.ext_get::<ConsoleManager>() {
        Some(m) => m.end_all().await,
        None => {
            let _ = tokio::task::spawn_blocking(console_kill_leftovers).await;
        }
    }
    if let Some(t) = board.ext_get::<Terminals>() {
        t.stop_all().await;
    }
}
