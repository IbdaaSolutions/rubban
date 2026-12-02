//! 001 threads, kept working over conversations (Constitution VI v1.2.0, the conversation
//! exception; repo.py "threads").

use rusqlite::{Connection, Row, params};
use serde::Serialize;

use super::{
    current_session, get_conversation, prune_conversation, query_all, query_opt, str_list, wipe,
    CreateConversation, create_conversation,
};
use crate::store::db::{Result, new_id, now, py};

/// the lead's thread; every member's thread is named after the member
pub const ROOM: &str = "room";
/// Default retention per conversation (D-23); a project's own `[history]` limits are passed in.
pub const ROOM_KEEP_MAX: i64 = 2000;
pub const ROOM_KEEP_DAYS: i64 = 365;

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct RoomMessage {
    pub id: String,
    /// "user" | "lead" | "agent"
    pub author: String,
    pub user_id: Option<String>,
    pub mentions: Vec<String>,
    pub text: String,
    pub truncated: bool,
    pub created_at: String,
    pub missed: bool,
    /// for a reply: where its turn came from (e.g. "message:<sender>")
    pub origin: Option<String>,
    /// "retry" for the "continue" a Retry press sent (006), else None
    pub kind: Option<String>,
}

pub(crate) fn room_message_row(r: &Row) -> rusqlite::Result<RoomMessage> {
    Ok(RoomMessage {
        id: r.get("id")?,
        author: r.get("author")?,
        user_id: r.get("user_id")?,
        mentions: str_list(r, "mentions")?,
        text: r.get("text")?,
        truncated: r.get::<_, i64>("truncated")? != 0,
        created_at: r.get("created_at")?,
        missed: r.get::<_, i64>("missed")? != 0,
        origin: r.get("origin")?,
        kind: r.get("kind")?,
    })
}

/// What `add_room_message` writes (Python keyword arguments; `thread` defaults to ROOM).
#[derive(Debug, Clone, Default)]
pub struct NewRoomMessage<'a> {
    pub workspace: &'a str,
    pub launch_id: Option<&'a str>,
    pub author: &'a str,
    pub text: &'a str,
    /// None: ROOM
    pub thread: Option<&'a str>,
    pub user_id: Option<&'a str>,
    pub mentions: &'a [String],
    pub truncated: bool,
    pub missed: bool,
    pub origin: Option<&'a str>,
    pub created_at: Option<&'a str>,
    pub max_age_days: Option<i64>,
    pub max_messages: Option<i64>,
    pub kind: Option<&'a str>,
}

/// 001 thread writer, kept for callers not yet moved to add_conversation_message: the row still
/// gets a conversation (thread_conversation). Returns the new row's id.
pub fn add_room_message(conn: &Connection, m: &NewRoomMessage) -> Result<String> {
    let mid = new_id();
    let thread = m.thread.unwrap_or(ROOM);
    let conversation = thread_conversation(conn, m.workspace, thread, m.launch_id)?;
    conn.execute(
        "INSERT INTO room_message (id, workspace, thread, launch_id, author, user_id, mentions, \
         text, truncated, missed, origin, created_at, conversation_id, kind) \
         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        params![
            mid, m.workspace, thread, m.launch_id, m.author, m.user_id, py::dumps_strs(m.mentions),
            m.text, m.truncated as i64, m.missed as i64, m.origin,
            m.created_at.map(str::to_owned).unwrap_or_else(now), conversation, m.kind
        ],
    )?;
    prune_room(conn, m.workspace, thread, m.max_age_days, m.max_messages)?;
    Ok(mid)
}

/// Retention for a 001 thread view, applied per conversation of that member (or the lead) with
/// the project's limits. Without limits nothing is removed.
pub fn prune_room(
    conn: &Connection,
    workspace: &str,
    thread: &str,
    max_age_days: Option<i64>,
    max_messages: Option<i64>,
) -> Result<()> {
    let (Some(days), Some(max)) = (max_age_days, max_messages) else { return Ok(()) };
    let member = (thread != ROOM).then_some(thread);
    let ids = super::first_column(
        conn,
        "SELECT id FROM conversation WHERE workspace = ? AND member IS ?",
        params![workspace, member],
    )?;
    for id in ids {
        prune_conversation(conn, &id, days, max)?;
    }
    Ok(())
}

pub fn room_messages(
    conn: &Connection,
    workspace: &str,
    thread: &str,
    limit: i64,
    max_age_days: Option<i64>,
    max_messages: Option<i64>,
) -> Result<Vec<RoomMessage>> {
    // Expiry also applies to a thread nobody writes to.
    prune_room(conn, workspace, thread, max_age_days, max_messages)?;
    query_all(
        conn,
        "SELECT * FROM (SELECT * FROM room_message WHERE workspace = ? AND thread = ? \
         ORDER BY created_at DESC, id DESC LIMIT ?) ORDER BY created_at, id",
        params![workspace, thread, limit],
        room_message_row,
    )
}

/// Changes whenever a thread's messages change (added, pruned or cleared).
pub fn room_version(
    conn: &Connection,
    workspace: &str,
    thread: &str,
    max_age_days: Option<i64>,
    max_messages: Option<i64>,
) -> Result<String> {
    prune_room(conn, workspace, thread, max_age_days, max_messages)?;
    let (n, last): (i64, Option<String>) = conn.query_row(
        "SELECT COUNT(*) AS n, MAX(id) AS last FROM room_message WHERE workspace = ? AND thread = ?",
        params![workspace, thread],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?;
    Ok(format!("{n}:{}", last.unwrap_or_else(|| "None".into())))
}

/// Changes whenever a conversation's record changes (added, pruned or cleared).
pub fn conversation_version(conn: &Connection, conversation_id: &str) -> Result<String> {
    let (n, last): (i64, Option<String>) = conn.query_row(
        "SELECT COUNT(*) AS n, MAX(id) AS last FROM room_message WHERE conversation_id = ?",
        [conversation_id],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?;
    Ok(format!("{conversation_id}:{n}:{}", last.unwrap_or_default()))
}

/// The member's (or lead's) most recently active conversation that is not archived.
pub fn latest_conversation(conn: &Connection, workspace: &str, member: Option<&str>) -> Result<Option<String>> {
    query_opt(
        conn,
        "SELECT id FROM conversation WHERE workspace = ? AND member IS ? AND state != 'archived' \
         ORDER BY last_activity_at DESC, id DESC LIMIT 1",
        params![workspace, member],
        |r| r.get(0),
    )
}

/// Every conversation id of the given projects, sorted (the CLI's short-id resolution).
pub fn conversation_ids<S: AsRef<str>>(conn: &Connection, workspaces: &[S]) -> Result<Vec<String>> {
    super::first_column(
        conn,
        "SELECT id FROM conversation WHERE workspace IN (SELECT value FROM json_each(?)) ORDER BY id",
        [py::dumps_strs(workspaces)],
    )
}

/// Lifecycle kinds that establish a conversation's state (running / stopped / archived).
pub const STATE_EVENTS: &[&str] = &[
    "started", "resumed", "branched", "stopped", "ended", "archived", "unarchived",
    "resume_failed", "start_refused",
];

/// (source, at) of the newest state-establishing event: where the state came from.
pub fn last_lifecycle(conn: &Connection, conversation_id: &str) -> Result<Option<(String, String)>> {
    query_opt(
        conn,
        "SELECT source, at FROM lifecycle_event WHERE conversation_id = ? \
         AND kind IN (SELECT value FROM json_each(?)) ORDER BY at DESC, id DESC LIMIT 1",
        params![conversation_id, py::dumps_strs(STATE_EVENTS)],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )
}

pub fn clear_room(conn: &Connection, workspace: &str, thread: &str) -> Result<()> {
    let n = conn.execute(
        "DELETE FROM room_message WHERE workspace = ? AND thread = ?",
        params![workspace, thread],
    )?;
    wipe(conn, n);
    Ok(())
}

/// The conversation a 001-style thread write belongs to: the launch's current one, else the
/// member's (or lead's) most recently active one that is not archived, else a new `migrated` one.
pub fn thread_conversation(
    conn: &Connection,
    workspace: &str,
    thread: &str,
    launch_id: Option<&str>,
) -> Result<String> {
    let member = (thread != ROOM).then_some(thread);
    if let Some(lid) = launch_id {
        if let Some((cid, _)) = current_session(conn, lid)? {
            if let Some(c) = get_conversation(conn, &cid)? {
                if c.workspace == workspace && c.member.as_deref() == member {
                    return Ok(c.id);
                }
            }
        }
    }
    if let Some(id) = latest_conversation(conn, workspace, member)? {
        return Ok(id);
    }
    create_conversation(
        conn,
        &CreateConversation {
            workspace,
            member,
            origin: "migrated",
            title: member.unwrap_or(""),
            title_source: "migrated",
            state: "stopped",
            ..CreateConversation::default()
        },
    )
}
