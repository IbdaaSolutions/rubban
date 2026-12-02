//! Conversations, the launch <-> conversation routing, transitions, titles and the record of a
//! conversation (repo.py "conversations" to "list_conversations").

use rusqlite::{Connection, Row, params, types::Value as Sql};
use serde::Serialize;
use serde_json::{Value, json};
use unicode_normalization::char::is_combining_mark;

use super::{
    ANNOTATED, ROOM, RoomMessage, is_constraint, open_lock, query_all, query_opt,
    room_message_row, set_ticket_title, wipe,
};
use crate::store::db::{NO_SESSION, Result, StoreError, new_id, now, py};

/// stored titles, including user renames
pub const TITLE_MAX: usize = 200;
/// titles taken from a first message (R17)
pub const TITLE_FROM_MESSAGE_MAX: usize = 80;
pub const LIST_PAGE: i64 = 50;
/// Keys allowed inside lifecycle_event.detail: codes and counts, never conversation text.
pub const LIFECYCLE_DETAIL_KEYS: &[&str] =
    &["code", "class", "reason", "title_length", "revision", "mode", "target", "conversation"];

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Conversation {
    pub id: String,
    pub workspace: String,
    /// None for the lead
    pub member: Option<String>,
    /// None only for a migrated conversation no launch recorded
    pub folder: Option<String>,
    pub worktree: Option<String>,
    /// "" until known; the lead's migrated one is titled on display
    pub title: String,
    /// "first_message" | "user" | "migrated"
    pub title_source: String,
    /// "running" | "stopped" | "archived"
    pub state: String,
    /// "normal" | "plan"
    pub start_mode: String,
    /// "new" | "branch" | "after_clear" | "plan_member" | "related" | "migrated"
    pub origin: String,
    pub origin_id: Option<String>,
    pub claude_session_id: Option<String>,
    pub bound_at: Option<String>,
    /// "launch_flag" | "hook"
    pub bound_source: Option<String>,
    pub brief_revision_started: Option<i64>,
    pub created_at: String,
    pub last_activity_at: String,
    pub pruned_at: Option<String>,
    pub resume_failed: Option<String>,
    /// 011: the ticket it belongs to (None only mid-migration)
    pub ticket_id: Option<String>,
    /// 011: its fixed thread suffix in the ticket ("" for the first)
    pub thread_ref: String,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct ConversationPage {
    pub items: Vec<Conversation>,
    pub next_cursor: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct MessagePage {
    /// oldest first
    pub messages: Vec<RoomMessage>,
    /// cursor for the next older page; None when there is none
    pub before: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct LifecycleEvent {
    pub id: String,
    pub conversation_id: String,
    pub at: String,
    pub kind: String,
    pub user_id: Option<String>,
    pub source: String,
    pub detail: Value,
}

pub(crate) fn conversation_row(r: &Row) -> rusqlite::Result<Conversation> {
    Ok(Conversation {
        id: r.get("id")?,
        workspace: r.get("workspace")?,
        member: r.get("member")?,
        folder: r.get("folder")?,
        worktree: r.get("worktree")?,
        title: r.get("title")?,
        title_source: r.get("title_source")?,
        state: r.get("state")?,
        start_mode: r.get("start_mode")?,
        origin: r.get("origin")?,
        origin_id: r.get("origin_id")?,
        claude_session_id: r.get("claude_session_id")?,
        bound_at: r.get("bound_at")?,
        bound_source: r.get("bound_source")?,
        brief_revision_started: r.get("brief_revision_started")?,
        created_at: r.get("created_at")?,
        last_activity_at: r.get("last_activity_at")?,
        pruned_at: r.get("pruned_at")?,
        resume_failed: r.get("resume_failed")?,
        ticket_id: r.get("ticket_id")?,
        thread_ref: r.get("thread_ref")?,
    })
}

/// What `create_conversation` writes; `Default` gives the Python defaults.
#[derive(Debug, Clone)]
pub struct CreateConversation<'a> {
    pub workspace: &'a str,
    pub member: Option<&'a str>,
    pub folder: Option<&'a str>,
    pub origin: &'a str,
    pub origin_id: Option<&'a str>,
    pub start_mode: &'a str,
    pub worktree: Option<&'a str>,
    pub title: &'a str,
    pub title_source: &'a str,
    pub state: &'a str,
    pub claude_session_id: Option<&'a str>,
    pub bound_source: Option<&'a str>,
    pub brief_revision_started: Option<i64>,
    pub at: Option<&'a str>,
    pub ticket_id: Option<&'a str>,
    pub thread_ref: &'a str,
}

impl Default for CreateConversation<'_> {
    fn default() -> Self {
        CreateConversation {
            workspace: "",
            member: None,
            folder: None,
            origin: "new",
            origin_id: None,
            start_mode: "normal",
            worktree: None,
            title: "",
            title_source: "first_message",
            state: "running",
            claude_session_id: None,
            bound_source: None,
            brief_revision_started: None,
            at: None,
            ticket_id: None,
            thread_ref: "",
        }
    }
}

/// A new conversation (running by default: it is created as it starts). Pass
/// `claude_session_id` with `bound_source="launch_flag"` when Rubban chose the id. With a
/// ticket, it takes the ticket's title (011: one title per ticket).
pub fn create_conversation(conn: &Connection, c: &CreateConversation) -> Result<String> {
    let cid = new_id();
    let at = c.at.map(str::to_owned).unwrap_or_else(now);
    let mut title = c.title.to_owned();
    if let Some(tid) = c.ticket_id {
        let t: Option<String> = query_opt(conn, "SELECT title FROM ticket WHERE id = ?", [tid], |r| r.get(0))?;
        if let Some(t) = t.filter(|t| !t.is_empty()) {
            title = t;
        }
    }
    let bound = c.claude_session_id.is_some_and(|s| !s.is_empty());
    conn.execute(
        "INSERT INTO conversation (id, workspace, member, folder, worktree, title, title_source, \
         state, start_mode, origin, origin_id, claude_session_id, bound_at, bound_source, \
         brief_revision_started, created_at, last_activity_at, ticket_id, thread_ref) \
         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        params![
            cid, c.workspace, c.member, c.folder, c.worktree, title, c.title_source, c.state,
            c.start_mode, c.origin, c.origin_id, c.claude_session_id,
            if bound { Some(at.as_str()) } else { None },
            if bound { c.bound_source } else { None },
            c.brief_revision_started, at, at, c.ticket_id, c.thread_ref
        ],
    )?;
    Ok(cid)
}

pub fn get_conversation(conn: &Connection, conversation_id: &str) -> Result<Option<Conversation>> {
    query_opt(conn, "SELECT * FROM conversation WHERE id = ?", [conversation_id], conversation_row)
}

/// `not_found` unless the conversation exists.
pub(crate) fn require(conn: &Connection, conversation_id: &str) -> Result<Conversation> {
    get_conversation(conn, conversation_id)?
        .ok_or_else(|| StoreError::conversation("not_found", Some(conversation_id)))
}

pub fn conversation_by_session(conn: &Connection, claude_session_id: &str) -> Result<Option<Conversation>> {
    query_opt(
        conn,
        "SELECT * FROM conversation WHERE claude_session_id = ?",
        [claude_session_id],
        conversation_row,
    )
}

/// Bind the Claude session a conversation continues (R1). Binds once: true when it is (now or
/// already) bound to this id; false when bound to another, or when this id is another's.
pub fn bind_conversation(
    conn: &Connection,
    conversation_id: &str,
    claude_session_id: &str,
    source: &str,
    at: Option<&str>,
) -> Result<bool> {
    let n = match conn.execute(
        "UPDATE conversation SET claude_session_id = ?, bound_at = ?, bound_source = ? \
         WHERE id = ? AND claude_session_id IS NULL",
        params![claude_session_id, at.map(str::to_owned).unwrap_or_else(now), source, conversation_id],
    ) {
        Ok(n) => n,
        Err(e) if is_constraint(&e) => return Ok(false),
        Err(e) => return Err(e.into()),
    };
    if n == 1 {
        return Ok(true);
    }
    Ok(get_conversation(conn, conversation_id)?
        .is_some_and(|c| c.claude_session_id.as_deref() == Some(claude_session_id)))
}

// --- launch <-> conversation (R2: route every event by its own session id) -------------------

/// Link a new launch to its conversation, with the session id when Rubban chose it, else a
/// placeholder that bind_launch_session fills from the first verified SessionStart.
pub fn link_launch(
    conn: &Connection,
    launch_id: &str,
    conversation_id: &str,
    claude_session_id: Option<&str>,
    at: Option<&str>,
) -> Result<()> {
    let session = claude_session_id.filter(|s| !s.is_empty());
    conn.execute(
        "INSERT INTO launch_conversation (launch_id, conversation_id, claude_session_id, from_at) \
         VALUES (?, ?, ?, ?)",
        params![launch_id, conversation_id, session.unwrap_or(NO_SESSION),
                at.map(str::to_owned).unwrap_or_else(now)],
    )?;
    if let Some(s) = session {
        adopt_usage(conn, launch_id, s, conversation_id)?;
    }
    Ok(())
}

/// Once a launch's session is bound to a conversation, its earlier unbound usage rows join it.
fn adopt_usage(conn: &Connection, launch_id: &str, session_id: &str, conversation_id: &str) -> Result<()> {
    for table in ["usage_sample", "usage_daily"] {
        conn.execute(
            &format!(
                "UPDATE {table} SET conversation_id = ? WHERE session_id = ? \
                 AND launch_id = ? AND conversation_id IS NULL"
            ),
            params![conversation_id, session_id, launch_id],
        )?;
    }
    Ok(())
}

/// (conversation id, its bound Claude session id) of the conversation a launch was started in.
pub fn first_launch_session(conn: &Connection, launch_id: &str) -> Result<Option<(String, Option<String>)>> {
    query_opt(
        conn,
        "SELECT c.id, c.claude_session_id FROM launch_conversation lc \
         JOIN conversation c ON c.id = lc.conversation_id WHERE lc.launch_id = ? \
         ORDER BY lc.rowid LIMIT 1",
        [launch_id],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )
}

/// The conversation an event of this launch and session belongs to; None: unknown session.
pub fn session_conversation(conn: &Connection, launch_id: &str, session_id: &str) -> Result<Option<String>> {
    if session_id.is_empty() {
        return Ok(None);
    }
    query_opt(
        conn,
        "SELECT conversation_id FROM launch_conversation WHERE launch_id = ? AND claude_session_id = ?",
        params![launch_id, session_id],
        |r| r.get(0),
    )
}

/// (conversation id, session id or None if not reported yet) of a launch now.
pub fn current_session(conn: &Connection, launch_id: &str) -> Result<Option<(String, Option<String>)>> {
    query_opt(
        conn,
        "SELECT conversation_id, claude_session_id FROM launch_conversation \
         WHERE launch_id = ? AND to_at IS NULL ORDER BY from_at DESC LIMIT 1",
        [launch_id],
        |r| {
            let s: String = r.get(1)?;
            Ok((r.get(0)?, (!s.is_empty()).then_some(s)))
        },
    )
}

/// Fill a launch's placeholder row with the session id it reported; returns that row's
/// conversation, or None when there is no open placeholder (or it already had this id).
pub fn bind_launch_session(
    conn: &Connection,
    launch_id: &str,
    session_id: &str,
    at: Option<&str>,
) -> Result<Option<String>> {
    if session_id.is_empty() || session_conversation(conn, launch_id, session_id)?.is_some() {
        return Ok(None);
    }
    let Some(cid): Option<String> = query_opt(
        conn,
        "SELECT conversation_id FROM launch_conversation \
         WHERE launch_id = ? AND claude_session_id = ? AND to_at IS NULL",
        params![launch_id, NO_SESSION],
        |r| r.get(0),
    )?
    else {
        return Ok(None);
    };
    conn.execute(
        "UPDATE launch_conversation SET claude_session_id = ?, from_at = ? \
         WHERE launch_id = ? AND claude_session_id = ?",
        params![session_id, at.map(str::to_owned).unwrap_or_else(now), launch_id, NO_SESSION],
    )?;
    adopt_usage(conn, launch_id, session_id, &cid)?;
    Ok(Some(cid))
}

/// A new session on a running launch (after /clear): the current row closes and a new one opens.
/// False, changing nothing, when the launch already had this session id. A lock carries over.
pub fn open_launch_session(
    conn: &Connection,
    launch_id: &str,
    conversation_id: &str,
    session_id: &str,
    at: Option<&str>,
) -> Result<bool> {
    if session_id.is_empty() || session_conversation(conn, launch_id, session_id)?.is_some() {
        return Ok(false);
    }
    let at = at.map(str::to_owned).unwrap_or_else(now);
    let before = current_session(conn, launch_id)?;
    close_launch_sessions(conn, launch_id, Some(&at))?;
    conn.execute(
        "INSERT INTO launch_conversation (launch_id, conversation_id, claude_session_id, from_at) \
         VALUES (?, ?, ?, ?)",
        params![launch_id, conversation_id, session_id, at],
    )?;
    adopt_usage(conn, launch_id, session_id, conversation_id)?;
    carry_lock(conn, before.map(|b| b.0).as_deref(), conversation_id, &at)?;
    Ok(true)
}

/// Make an earlier session of this launch current again (`/resume` back to it); returns its
/// conversation. The other rows close.
pub fn reopen_launch_session(
    conn: &Connection,
    launch_id: &str,
    session_id: &str,
    at: Option<&str>,
) -> Result<Option<String>> {
    let Some(conv) = session_conversation(conn, launch_id, session_id)? else { return Ok(None) };
    let at = at.map(str::to_owned).unwrap_or_else(now);
    let before = current_session(conn, launch_id)?;
    close_launch_sessions(conn, launch_id, Some(&at))?;
    conn.execute(
        "UPDATE launch_conversation SET to_at = NULL, from_at = ? \
         WHERE launch_id = ? AND claude_session_id = ?",
        params![at, launch_id, session_id],
    )?;
    carry_lock(conn, before.map(|b| b.0).as_deref(), &conv, &at)?;
    Ok(Some(conv))
}

/// 006 review: a `/clear` or `/resume` moving a locked launch to another conversation locks
/// that one too, by the same user, so a terminal command never silently unlocks the board.
fn carry_lock(conn: &Connection, old: Option<&str>, new: &str, at: &str) -> Result<()> {
    let Some(old) = old else { return Ok(()) };
    if old == new || open_lock(conn, new)?.is_some() {
        return Ok(());
    }
    if let Some(held) = open_lock(conn, old)? {
        conn.execute(
            "INSERT INTO session_lock (id, conversation_id, locked_by, locked_at) VALUES (?, ?, ?, ?)",
            params![new_id(), new, held.locked_by, at],
        )?;
    }
    Ok(())
}

/// Record that this launch carried `session_id` at `at` without making it current.
pub fn add_past_launch_session(
    conn: &Connection,
    launch_id: &str,
    conversation_id: &str,
    session_id: &str,
    at: &str,
) -> Result<()> {
    let added = conn.execute(
        "INSERT OR IGNORE INTO launch_conversation \
         (launch_id, conversation_id, claude_session_id, from_at, to_at) VALUES (?, ?, ?, ?, ?)",
        params![launch_id, conversation_id, session_id, at, at],
    )?;
    if added > 0 {
        adopt_usage(conn, launch_id, session_id, conversation_id)?;
    }
    Ok(())
}

/// Every (conversation id, from_at, to_at) a launch worked in, oldest first.
pub fn launch_sessions(conn: &Connection, launch_id: &str) -> Result<Vec<(String, String, Option<String>)>> {
    query_all(
        conn,
        "SELECT conversation_id, from_at, to_at FROM launch_activation WHERE launch_id = ? \
         ORDER BY from_at, rowid",
        [launch_id],
        |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
    )
}

/// The same content is current again (A -> B -> A): it becomes the latest version.
pub fn touch_plan_version(conn: &Connection, conversation_id: &str, sha256: &str, captured_at: &str) -> Result<()> {
    conn.execute(
        "UPDATE plan_version SET captured_at = ? WHERE conversation_id = ? AND sha256 = ?",
        params![captured_at, conversation_id, sha256],
    )?;
    Ok(())
}

pub fn current_session_since(conn: &Connection, launch_id: &str) -> Result<Option<String>> {
    query_opt(
        conn,
        "SELECT from_at FROM launch_conversation WHERE launch_id = ? AND to_at IS NULL \
         ORDER BY from_at DESC LIMIT 1",
        [launch_id],
        |r| r.get(0),
    )
}

pub fn close_launch_sessions(conn: &Connection, launch_id: &str, at: Option<&str>) -> Result<()> {
    conn.execute(
        "UPDATE launch_conversation SET to_at = ? WHERE launch_id = ? AND to_at IS NULL",
        params![at.map(str::to_owned).unwrap_or_else(now), launch_id],
    )?;
    Ok(())
}

/// Launch ids that worked in a conversation, oldest first.
pub fn conversation_launches(conn: &Connection, conversation_id: &str) -> Result<Vec<String>> {
    super::first_column(
        conn,
        "SELECT launch_id, MIN(from_at) AS first FROM launch_conversation \
         WHERE conversation_id = ? GROUP BY launch_id ORDER BY first, launch_id",
        [conversation_id],
    )
}

/// Claude session ids seen for a conversation, oldest first.
pub fn conversation_sessions(conn: &Connection, conversation_id: &str) -> Result<Vec<String>> {
    super::first_column(
        conn,
        "SELECT DISTINCT claude_session_id FROM launch_conversation \
         WHERE conversation_id = ? AND claude_session_id != ? ORDER BY from_at",
        params![conversation_id, NO_SESSION],
    )
}

/// A launch still works in this conversation: it holds a folder claim, or an unended launch has
/// it as its current session (the live re-check behind a stored `running`).
pub fn is_live(conn: &Connection, conversation_id: &str) -> Result<bool> {
    let v: i64 = conn.query_row(
        "SELECT EXISTS (SELECT 1 FROM folder_claim WHERE conversation_id = ?) \
         OR EXISTS (SELECT 1 FROM launch_conversation lc JOIN launch_record l \
         ON l.id = lc.launch_id WHERE lc.conversation_id = ? AND lc.to_at IS NULL \
         AND l.ended_at IS NULL)",
        params![conversation_id, conversation_id],
        |r| r.get(0),
    )?;
    Ok(v != 0)
}

// --- transitions (data-model "Transitions") ---------------------------------------------------

/// Start, resume or branch: an archived conversation is unarchived first (bad_transition).
pub fn mark_running(conn: &Connection, conversation_id: &str) -> Result<()> {
    if require(conn, conversation_id)?.state == "archived" {
        return Err(StoreError::conversation("bad_transition", Some(conversation_id)));
    }
    conn.execute(
        "UPDATE conversation SET state = 'running', resume_failed = NULL WHERE id = ?",
        [conversation_id],
    )?;
    Ok(())
}

/// Stop, pane dead, session ended or /clear: true when it was running.
pub fn mark_stopped(conn: &Connection, conversation_id: &str) -> Result<bool> {
    Ok(conn.execute(
        "UPDATE conversation SET state = 'stopped' WHERE id = ? AND state = 'running'",
        [conversation_id],
    )? == 1)
}

/// Archive a stopped conversation; `conversation_running` while it runs or a live launch works
/// in it (FR-034). Archiving an archived one changes nothing.
pub fn archive_conversation(conn: &Connection, conversation_id: &str) -> Result<()> {
    let c = require(conn, conversation_id)?;
    if c.state == "archived" {
        return Ok(());
    }
    if c.state == "running" || is_live(conn, conversation_id)? {
        return Err(StoreError::conversation("conversation_running", Some(conversation_id)));
    }
    conn.execute(
        "UPDATE conversation SET state = 'archived' WHERE id = ? AND state = 'stopped'",
        [conversation_id],
    )?;
    Ok(())
}

pub fn unarchive_conversation(conn: &Connection, conversation_id: &str) -> Result<()> {
    require(conn, conversation_id)?;
    conn.execute(
        "UPDATE conversation SET state = 'stopped' WHERE id = ? AND state = 'archived'",
        [conversation_id],
    )?;
    Ok(())
}

/// The last failed resume's reason code (cleared by a successful launch).
pub fn set_resume_failed(conn: &Connection, conversation_id: &str, reason: Option<&str>) -> Result<()> {
    conn.execute("UPDATE conversation SET resume_failed = ? WHERE id = ?", params![reason, conversation_id])?;
    Ok(())
}

/// A user's title (`bad_title` when empty or over TITLE_MAX characters).
pub fn rename_conversation(conn: &Connection, conversation_id: &str, title: &str) -> Result<()> {
    let title = title.trim();
    if title.is_empty() || title.chars().count() > TITLE_MAX {
        return Err(StoreError::conversation("bad_title", Some(conversation_id)));
    }
    let c = require(conn, conversation_id)?;
    if let Some(tid) = &c.ticket_id {
        // one title per ticket (011): the whole ticket is renamed
        return set_ticket_title(conn, tid, title, "user", None, "board");
    }
    conn.execute(
        "UPDATE conversation SET title = ?, title_source = 'user' WHERE id = ?",
        params![title, conversation_id],
    )?;
    Ok(())
}

/// Code points that continue the grapheme before them (an approximation of UAX #29).
fn extends(ch: char) -> bool {
    let o = ch as u32;
    is_combining_mark(ch)
        || o == 0x200C
        || o == 0x200D
        || (0xFE00..=0xFE0F).contains(&o)
        || (0xE0100..=0xE01EF).contains(&o)
        || (0x1F3FB..=0x1F3FF).contains(&o)
        || (0xE0020..=0xE007F).contains(&o)
}

fn regional(ch: char) -> bool {
    (0x1F1E6..=0x1F1FF).contains(&(ch as u32))
}

/// Whether a cut between text[i - 1] and text[i] keeps every grapheme whole.
fn boundary(text: &[char], i: usize) -> bool {
    if i == 0 || i >= text.len() {
        return true;
    }
    let (prev, ch) = (text[i - 1], text[i]);
    if extends(ch) || prev == '\u{200D}' {
        return false;
    }
    if regional(prev) && regional(ch) {
        let run = text[..i].iter().rev().take_while(|c| regional(**c)).count();
        return run % 2 == 0; // flags are pairs: never split one
    }
    true
}

/// First non-empty line, at most `limit` characters, cut on a grapheme boundary (R17).
pub fn title_from_text(text: &str, limit: usize) -> String {
    let line = py::splitlines(text).into_iter().map(str::trim).find(|l| !l.is_empty()).unwrap_or("");
    let chars: Vec<char> = line.chars().collect();
    if chars.len() <= limit {
        return line.to_owned();
    }
    let mut cut = limit;
    while cut > 0 && !boundary(&chars, cut) {
        cut -= 1;
    }
    let end = if cut == 0 { limit } else { cut };
    chars[..end].iter().collect::<String>().trim_end().to_owned()
}

/// Title an untitled conversation from its first user message; true when it did.
pub fn title_from_first_message(conn: &Connection, conversation_id: &str, text: &str) -> Result<bool> {
    let title = title_from_text(text, TITLE_FROM_MESSAGE_MAX);
    if title.is_empty() {
        return Ok(false);
    }
    let t: Option<String> = query_opt(
        conn,
        "SELECT t.id FROM ticket t JOIN conversation c ON c.ticket_id = t.id \
         WHERE c.id = ? AND t.title = '' AND t.title_source = 'first_message'",
        [conversation_id],
        |r| r.get(0),
    )?;
    if let Some(tid) = t {
        // 011 FR-030: the ticket's provisional title, on all its threads
        set_ticket_title(conn, &tid, &title, "first_message", None, "board")?;
        return Ok(true);
    }
    Ok(conn.execute(
        "UPDATE conversation SET title = ? WHERE id = ? AND title = '' \
         AND title_source = 'first_message'",
        params![title, conversation_id],
    )? == 1)
}

// --- the record of a conversation (Constitution VI, the conversation exception) --------------

/// What `add_conversation_message` writes (Python keyword arguments).
#[derive(Debug, Clone, Default)]
pub struct NewMessage<'a> {
    pub conversation_id: &'a str,
    pub author: &'a str,
    pub text: &'a str,
    pub max_age_days: Option<i64>,
    pub max_messages: Option<i64>,
    pub launch_id: Option<&'a str>,
    pub user_id: Option<&'a str>,
    pub mentions: &'a [String],
    pub truncated: bool,
    pub missed: bool,
    pub origin: Option<&'a str>,
    pub created_at: Option<&'a str>,
    /// "retry" only for the text a Retry press sent (006 R4)
    pub kind: Option<&'a str>,
}

/// Add a row to a conversation's record and apply the project's retention (R10).
pub fn add_conversation_message(conn: &Connection, m: &NewMessage) -> Result<String> {
    let c = require(conn, m.conversation_id)?;
    let mid = new_id();
    conn.execute(
        "INSERT INTO room_message (id, workspace, thread, launch_id, author, user_id, mentions, \
         text, truncated, missed, origin, created_at, conversation_id, kind) \
         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        params![
            mid, c.workspace, c.member.as_deref().unwrap_or(ROOM), m.launch_id, m.author, m.user_id,
            py::dumps_strs(m.mentions), m.text, m.truncated as i64, m.missed as i64, m.origin,
            m.created_at.map(str::to_owned).unwrap_or_else(now), m.conversation_id, m.kind
        ],
    )?;
    if let (Some(days), Some(max)) = (m.max_age_days, m.max_messages) {
        prune_conversation(conn, m.conversation_id, days, max)?; // unknown limits never delete
    }
    Ok(mid)
}

/// Retention per conversation: the newest `max_messages` rows, none older than `max_age_days`.
/// Marks the conversation pruned when anything went (FR-006). Returns how many rows went.
pub fn prune_conversation(conn: &Connection, conversation_id: &str, max_age_days: i64, max_messages: i64) -> Result<usize> {
    let cut = super::cutoff(chrono::TimeDelta::days(max_age_days));
    let removed = conn.execute(
        "DELETE FROM room_message WHERE conversation_id = ? AND (created_at < ? OR id NOT IN \
         (SELECT id FROM room_message WHERE conversation_id = ? \
         ORDER BY created_at DESC, id DESC LIMIT ?))",
        params![conversation_id, cut, conversation_id, max_messages],
    )?;
    if removed > 0 {
        conn.execute("UPDATE conversation SET pruned_at = ? WHERE id = ?", params![now(), conversation_id])?;
    }
    prune_workbench(conn, conversation_id, &cut)?;
    wipe(conn, removed);
    Ok(removed)
}

/// 007: the Files tool's rows follow the conversation's retention; a note being sent stays.
fn prune_workbench(conn: &Connection, conversation_id: &str, cutoff: &str) -> Result<()> {
    conn.execute(
        "DELETE FROM file_note WHERE conversation_id = ? AND created_at < ? AND state != 'sending'",
        params![conversation_id, cutoff],
    )?;
    conn.execute("DELETE FROM file_mark WHERE conversation_id = ? AND at < ?", params![conversation_id, cutoff])?;
    conn.execute(
        &format!(
            "DELETE FROM file_version WHERE id IN (SELECT v.id FROM file_version v \
             WHERE v.conversation_id = ? AND CASE WHEN v.message_id IS NULL \
             THEN v.first_seen_at < ? \
             ELSE NOT EXISTS (SELECT 1 FROM room_message r WHERE r.id = v.message_id) END \
             AND NOT ({ANNOTATED}))"
        ),
        params![conversation_id, cutoff],
    )?;
    Ok(())
}

/// A conversation's captured plan documents go with its record (FR-045).
pub fn clear_plan_versions(conn: &Connection, conversation_id: &str) -> Result<usize> {
    Ok(conn.execute("DELETE FROM plan_version WHERE conversation_id = ?", [conversation_id])?)
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct PlanVersion {
    pub conversation_id: String,
    pub sha256: String,
    pub name: String,
    pub captured_at: String,
    pub size: i64,
    pub truncated: bool,
}

/// Record one captured plan document; false when this conversation already has that hash.
pub fn add_plan_version(
    conn: &Connection,
    conversation_id: &str,
    sha256: &str,
    name: &str,
    size: i64,
    truncated: bool,
    captured_at: Option<&str>,
) -> Result<bool> {
    Ok(conn.execute(
        "INSERT OR IGNORE INTO plan_version (conversation_id, sha256, name, captured_at, size, \
         truncated) VALUES (?, ?, ?, ?, ?, ?)",
        params![conversation_id, sha256, name, captured_at.map(str::to_owned).unwrap_or_else(now),
                size, truncated as i64],
    )? == 1)
}

/// A conversation's plan documents, newest first.
pub fn plan_versions(conn: &Connection, conversation_id: &str) -> Result<Vec<PlanVersion>> {
    query_all(
        conn,
        "SELECT * FROM plan_version WHERE conversation_id = ? ORDER BY captured_at DESC, rowid DESC",
        [conversation_id],
        |r| {
            Ok(PlanVersion {
                conversation_id: r.get("conversation_id")?,
                sha256: r.get("sha256")?,
                name: r.get("name")?,
                captured_at: r.get("captured_at")?,
                size: r.get("size")?,
                truncated: r.get::<_, i64>("truncated")? != 0,
            })
        },
    )
}

pub fn delete_plan_version(conn: &Connection, conversation_id: &str, sha256: &str) -> Result<()> {
    conn.execute(
        "DELETE FROM plan_version WHERE conversation_id = ? AND sha256 = ?",
        params![conversation_id, sha256],
    )?;
    Ok(())
}

/// Delete a conversation's whole record (and its search rows); returns the count.
pub fn clear_conversation(conn: &Connection, conversation_id: &str) -> Result<usize> {
    let removed = conn.execute("DELETE FROM room_message WHERE conversation_id = ?", [conversation_id])?;
    wipe(conn, removed);
    Ok(removed)
}

pub(crate) fn page_cursor(at: &str, row_id: &str) -> String {
    py::dumps_compact(&json!([at, row_id]))
}

pub(crate) fn parse_page_cursor(cursor: &str) -> Result<(String, String)> {
    let bad = || StoreError::Value("bad_cursor".into());
    match serde_json::from_str::<Value>(cursor).map_err(|_| bad())? {
        Value::Array(a) if a.len() == 2 => match (&a[0], &a[1]) {
            (Value::String(at), Value::String(id)) => Ok((at.clone(), id.clone())),
            _ => Err(bad()),
        },
        _ => Err(bad()),
    }
}

/// One row of a conversation's record, if it is still kept.
pub fn conversation_message(conn: &Connection, conversation_id: &str, message_id: &str) -> Result<Option<RoomMessage>> {
    query_opt(
        conn,
        "SELECT * FROM room_message WHERE conversation_id = ? AND id = ?",
        params![conversation_id, message_id],
        room_message_row,
    )
}

/// One page of a conversation's record, oldest first, ending just before `before` (the newest
/// page when None). With the project's limits, retention applies on read too (R10).
/// Value("bad_cursor") for a cursor this function did not produce.
pub fn conversation_messages(
    conn: &Connection,
    conversation_id: &str,
    before: Option<&str>,
    limit: i64,
    max_age_days: Option<i64>,
    max_messages: Option<i64>,
) -> Result<MessagePage> {
    if let (Some(days), Some(max)) = (max_age_days, max_messages) {
        prune_conversation(conn, conversation_id, days, max)?;
    }
    let mut wh = "conversation_id = ?".to_owned();
    let mut args: Vec<Sql> = vec![Sql::Text(conversation_id.into())];
    if let Some(b) = before {
        let (at, row_id) = parse_page_cursor(b)?;
        wh.push_str(" AND (created_at < ? OR (created_at = ? AND id < ?))");
        args.extend([Sql::Text(at.clone()), Sql::Text(at), Sql::Text(row_id)]);
    }
    args.push(Sql::Integer(limit + 1));
    let mut rows = query_all(
        conn,
        &format!("SELECT * FROM room_message WHERE {wh} ORDER BY created_at DESC, id DESC LIMIT ?"),
        rusqlite::params_from_iter(args.iter()),
        room_message_row,
    )?;
    let more = rows.len() as i64 > limit;
    rows.truncate(limit.max(0) as usize);
    let before = match rows.last() {
        Some(oldest) if more => Some(page_cursor(&oldest.created_at, &oldest.id)),
        _ => None,
    };
    rows.reverse();
    Ok(MessagePage { messages: rows, before })
}

/// The newest reply of each of a project's most recently active conversations, newest first, as
/// (conversation id, reply). Archived ones and replies past retention are left out. Read only.
pub fn recent_replies(
    conn: &Connection,
    workspace: &str,
    limit: i64,
    max_age_days: Option<i64>,
) -> Result<Vec<(String, RoomMessage)>> {
    let cut = max_age_days.map(|d| super::cutoff(chrono::TimeDelta::days(d)));
    let ids = super::first_column(
        conn,
        "SELECT id FROM conversation WHERE workspace = ? AND state != 'archived' \
         ORDER BY last_activity_at DESC LIMIT ?",
        params![workspace, limit * 4],
    )?;
    let mut found = Vec::new();
    for id in ids {
        let row = query_opt(
            conn,
            "SELECT * FROM room_message WHERE conversation_id = ? AND author != 'user' \
             ORDER BY created_at DESC, id DESC LIMIT 1",
            [&id],
            room_message_row,
        )?;
        if let Some(m) = row.filter(|m| cut.as_ref().is_none_or(|c| m.created_at >= *c)) {
            found.push((id, m));
        }
    }
    found.sort_by(|a, b| b.1.created_at.cmp(&a.1.created_at)); // stable, as Python's
    found.truncate(limit.max(0) as usize);
    Ok(found)
}

/// Filters for [`list_conversations`]; `limit` None is LIST_PAGE.
#[derive(Debug, Clone, Default)]
pub struct ConversationQuery<'a> {
    pub member: Option<&'a str>,
    pub lead_only: bool,
    pub states: Option<&'a [String]>,
    pub include_archived: bool,
    pub cursor: Option<&'a str>,
    pub limit: Option<i64>,
    pub viewer_id: Option<&'a str>,
    pub outcome: Option<&'a str>,
}

/// Conversations of the given projects: running first, then the ones `viewer_id` pinned, then
/// most recently active (FR-004), across pages. Archived ones only with `include_archived`, or
/// with `outcome` (013). Value("bad_cursor") for a foreign cursor.
pub fn list_conversations<S: AsRef<str>>(
    conn: &Connection,
    workspaces: &[S],
    q: &ConversationQuery,
) -> Result<ConversationPage> {
    if workspaces.is_empty() {
        return Ok(ConversationPage { items: vec![], next_cursor: None });
    }
    let limit = q.limit.unwrap_or(LIST_PAGE);
    let mut wh = vec!["workspace IN (SELECT value FROM json_each(?))".to_owned()];
    let mut args: Vec<Sql> = vec![Sql::Text(q.viewer_id.unwrap_or("").into()), Sql::Text(py::dumps_strs(workspaces))];
    if q.lead_only {
        wh.push("member IS NULL".into());
    } else if let Some(m) = q.member {
        wh.push("member = ?".into());
        args.push(Sql::Text(m.into()));
    }
    if let Some(states) = q.states {
        wh.push("state IN (SELECT value FROM json_each(?))".into());
        args.push(Sql::Text(py::dumps_strs(states)));
    }
    if let Some(o) = q.outcome {
        wh.push("ticket_id IN (SELECT id FROM ticket WHERE outcome = ?)".into());
        args.push(Sql::Text(o.into()));
    } else if !q.include_archived {
        wh.push("state != 'archived'".into());
    }
    let rank = "(CASE WHEN state = 'running' THEN 2 ELSE 0 END + CASE WHEN EXISTS (SELECT 1 FROM pin \
                WHERE pin.conversation_id = conversation.id AND pin.user_id = ?) THEN 1 ELSE 0 END)";
    let mut after = String::new();
    if let Some(c) = q.cursor {
        let (r, at, row_id) = parse_rank_cursor(c)?;
        after = " WHERE (rank < ? OR (rank = ? AND (last_activity_at < ? \
                 OR (last_activity_at = ? AND id < ?))))"
            .into();
        args.extend([Sql::Integer(r), Sql::Integer(r), Sql::Text(at.clone()), Sql::Text(at), Sql::Text(row_id)]);
    }
    args.push(Sql::Integer(limit + 1));
    // Only the fixed fragments above are joined in; every value is a bound parameter.
    let sql = format!(
        "SELECT * FROM (SELECT *, {rank} AS rank FROM conversation WHERE {}){after} \
         ORDER BY rank DESC, last_activity_at DESC, id DESC LIMIT ?",
        wh.join(" AND ")
    );
    let mut rows = query_all(conn, &sql, rusqlite::params_from_iter(args.iter()), |r| {
        Ok((conversation_row(r)?, r.get::<_, i64>("rank")?))
    })?;
    let more = rows.len() as i64 > limit;
    rows.truncate(limit.max(0) as usize);
    let next_cursor = match rows.last() {
        Some((c, rank)) if more => Some(py::dumps_compact(&json!([rank, c.last_activity_at, c.id]))),
        _ => None,
    };
    Ok(ConversationPage { items: rows.into_iter().map(|(c, _)| c).collect(), next_cursor })
}

fn parse_rank_cursor(cursor: &str) -> Result<(i64, String, String)> {
    let bad = || StoreError::Value("bad_cursor".into());
    match serde_json::from_str::<Value>(cursor).map_err(|_| bad())? {
        Value::Array(a) if a.len() == 3 => match (&a[0], &a[1], &a[2]) {
            (Value::Number(r), Value::String(at), Value::String(id)) if r.is_i64() => {
                Ok((r.as_i64().unwrap_or(0), at.clone(), id.clone()))
            }
            _ => Err(bad()),
        },
        _ => Err(bad()),
    }
}
