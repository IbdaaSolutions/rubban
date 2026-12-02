//! Pins, plan reviews, lifecycle events, brief revisions and the conversation timeline.

use std::collections::HashSet;

use rusqlite::{Connection, params};
use serde::Serialize;
use serde_json::{Value, json};

use super::{
    Conversation, LIFECYCLE_DETAIL_KEYS, LifecycleEvent, conversation_row, exists, first_column,
    json_col, query_all, query_opt, session_locks, transaction,
};
use crate::store::db::{Result, keep_scalars, new_id, now};

pub fn pin_conversation(conn: &Connection, user_id: &str, conversation_id: &str) -> Result<()> {
    conn.execute(
        "INSERT INTO pin (user_id, conversation_id, pinned_at) VALUES (?, ?, ?) \
         ON CONFLICT (user_id, conversation_id) DO NOTHING",
        params![user_id, conversation_id, now()],
    )?;
    Ok(())
}

pub fn unpin_conversation(conn: &Connection, user_id: &str, conversation_id: &str) -> Result<()> {
    conn.execute("DELETE FROM pin WHERE user_id = ? AND conversation_id = ?", params![user_id, conversation_id])?;
    Ok(())
}

pub fn pinned_conversations(conn: &Connection, user_id: &str) -> Result<HashSet<String>> {
    Ok(first_column(conn, "SELECT conversation_id FROM pin WHERE user_id = ?", [user_id])?
        .into_iter()
        .collect())
}

/// Mark one reply (`room_message.id`) or one plan file version (`<name>@<sha256>`) as reviewed.
/// False when this user had already marked it.
pub fn mark_reviewed(
    conn: &Connection,
    conversation_id: &str,
    user_id: &str,
    target_kind: &str,
    target_ref: &str,
) -> Result<bool> {
    Ok(conn.execute(
        "INSERT INTO plan_review (id, conversation_id, user_id, reviewed_at, target_kind, \
         target_ref) VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT \
         (conversation_id, target_kind, target_ref, user_id) DO NOTHING",
        params![new_id(), conversation_id, user_id, now(), target_kind, target_ref],
    )? == 1)
}

pub fn is_reviewed(conn: &Connection, conversation_id: &str, target_kind: &str, target_ref: &str) -> Result<bool> {
    exists(
        conn,
        "SELECT 1 FROM plan_review WHERE conversation_id = ? AND target_kind = ? AND target_ref = ?",
        params![conversation_id, target_kind, target_ref],
    )
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Review {
    pub conversation_id: String,
    pub user_id: String,
    pub reviewed_at: String,
    /// "reply" | "plan_file"
    pub target_kind: String,
    /// room_message.id, or "<file name>@<sha256>"
    pub target_ref: String,
}

/// Every "Reviewed plan" mark on a conversation, newest first.
pub fn reviews(conn: &Connection, conversation_id: &str) -> Result<Vec<Review>> {
    query_all(
        conn,
        "SELECT * FROM plan_review WHERE conversation_id = ? ORDER BY reviewed_at DESC, id DESC",
        [conversation_id],
        |r| {
            Ok(Review {
                conversation_id: r.get("conversation_id")?,
                user_id: r.get("user_id")?,
                reviewed_at: r.get("reviewed_at")?,
                target_kind: r.get("target_kind")?,
                target_ref: r.get("target_ref")?,
            })
        },
    )
}

/// Marks on a cleared record point at nothing; they go with it.
pub fn clear_reviews(conn: &Connection, conversation_id: &str) -> Result<()> {
    conn.execute("DELETE FROM plan_review WHERE conversation_id = ?", [conversation_id])?;
    Ok(())
}

/// The member plan conversations started with a lead plan conversation (FR-041).
pub fn plan_member_conversations(conn: &Connection, conversation_id: &str) -> Result<Vec<Conversation>> {
    query_all(
        conn,
        "SELECT * FROM conversation WHERE origin = 'plan_member' AND origin_id = ? ORDER BY created_at, id",
        [conversation_id],
        conversation_row,
    )
}

/// Append to a conversation's timeline (FR-017, FR-036). `source` is board, cli, tmux or
/// hook:<Event>; `detail` keeps only allow-listed scalar keys, never text.
pub fn add_lifecycle_event(
    conn: &Connection,
    conversation_id: &str,
    kind: &str,
    source: &str,
    user_id: Option<&str>,
    detail: Option<&Value>,
    at: Option<&str>,
) -> Result<String> {
    let empty = serde_json::Map::new();
    let kept = keep_scalars(detail.and_then(Value::as_object).unwrap_or(&empty), LIFECYCLE_DETAIL_KEYS);
    let eid = new_id();
    conn.execute(
        "INSERT INTO lifecycle_event (id, conversation_id, at, kind, user_id, source, detail) \
         VALUES (?, ?, ?, ?, ?, ?, ?)",
        params![eid, conversation_id, at.map(str::to_owned).unwrap_or_else(now), kind, user_id, source, kept],
    )?;
    Ok(eid)
}

pub fn lifecycle_events(conn: &Connection, conversation_id: &str) -> Result<Vec<LifecycleEvent>> {
    query_all(
        conn,
        "SELECT * FROM lifecycle_event WHERE conversation_id = ? ORDER BY at, id",
        [conversation_id],
        |r| {
            Ok(LifecycleEvent {
                id: r.get("id")?,
                conversation_id: r.get("conversation_id")?,
                at: r.get("at")?,
                kind: r.get("kind")?,
                user_id: r.get("user_id")?,
                source: r.get("source")?,
                detail: json_col(r, "detail")?,
            })
        },
    )
}

/// Record the next brief revision of a project and return its number (1, 2, ...).
pub fn add_brief_revision(
    conn: &Connection,
    workspace: &str,
    sha256: &str,
    user_id: Option<&str>,
    at: Option<&str>,
) -> Result<i64> {
    transaction(conn, || {
        let revision: i64 = conn.query_row(
            "SELECT COALESCE(MAX(revision), 0) + 1 FROM brief_revision WHERE workspace = ?",
            [workspace],
            |r| r.get(0),
        )?;
        conn.execute(
            "INSERT INTO brief_revision (workspace, revision, created_at, user_id, sha256) \
             VALUES (?, ?, ?, ?, ?)",
            params![workspace, revision, at.map(str::to_owned).unwrap_or_else(now), user_id, sha256],
        )?;
        Ok(revision)
    })
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct BriefRevision {
    pub workspace: String,
    pub revision: i64,
    pub created_at: String,
    pub user_id: Option<String>,
    /// of the revision's content manifest
    pub sha256: String,
}

pub fn latest_brief_revision(conn: &Connection, workspace: &str) -> Result<Option<BriefRevision>> {
    query_opt(
        conn,
        "SELECT * FROM brief_revision WHERE workspace = ? ORDER BY revision DESC LIMIT 1",
        [workspace],
        |r| {
            Ok(BriefRevision {
                workspace: r.get("workspace")?,
                revision: r.get("revision")?,
                created_at: r.get("created_at")?,
                user_id: r.get("user_id")?,
                sha256: r.get("sha256")?,
            })
        },
    )
}

/// Conversations of a project that started with a brief (a brief change can outdate them).
pub fn briefed_conversations(conn: &Connection, workspace: &str) -> Result<Vec<String>> {
    first_column(
        conn,
        "SELECT id FROM conversation WHERE workspace = ? AND brief_revision_started IS NOT NULL \
         AND state != 'archived'",
        [workspace],
    )
}

pub fn current_brief_revision(conn: &Connection, workspace: &str) -> Result<Option<i64>> {
    Ok(conn.query_row("SELECT MAX(revision) FROM brief_revision WHERE workspace = ?", [workspace], |r| r.get(0))?)
}

/// FR-036: a conversation's observed lifecycle, oldest first, never content: lifecycle events,
/// observations of its own Claude sessions, and its session locks (`locked`/`unlocked`).
pub fn conversation_timeline(conn: &Connection, conversation_id: &str) -> Result<Vec<Value>> {
    let mut events: Vec<Value> = lifecycle_events(conn, conversation_id)?
        .into_iter()
        .map(|e| json!({"at": e.at, "kind": e.kind, "source": e.source, "detail": e.detail}))
        .collect();
    events.extend(query_all(
        conn,
        "SELECT o.kind, o.source, o.received_at, o.detail FROM observation o \
         JOIN launch_conversation lc ON lc.launch_id = o.launch_id \
         WHERE lc.conversation_id = ? AND (o.claude_session_id = lc.claude_session_id \
         OR (o.claude_session_id IS NULL AND o.received_at >= lc.from_at \
         AND (lc.to_at IS NULL OR o.received_at <= lc.to_at))) \
         ORDER BY o.received_at, o.id",
        [conversation_id],
        |r| {
            Ok(json!({
                "at": r.get::<_, String>("received_at")?,
                "kind": r.get::<_, String>("kind")?,
                "source": r.get::<_, String>("source")?,
                "detail": json_col(r, "detail")?,
            }))
        },
    )?);
    for lk in session_locks(conn, conversation_id)? {
        events.push(json!({"at": lk.locked_at, "kind": "locked", "source": "board", "detail": {},
                           "user_id": lk.locked_by}));
        if let Some(at) = &lk.unlocked_at {
            events.push(json!({"at": at, "kind": "unlocked", "source": "board", "detail": {},
                               "user_id": lk.unlocked_by}));
        }
    }
    events.sort_by(|a, b| {
        let at = |v: &Value| v.get("at").and_then(Value::as_str).unwrap_or("").to_owned();
        at(a).cmp(&at(b))
    });
    Ok(events)
}
