//! 006: image attachments to board messages (006 data-model.md, schema v13).

use std::collections::{HashMap, HashSet};

use rusqlite::{Connection, Row, params};
use serde::Serialize;

use super::{exists, ids_json, query_all, query_opt, transaction};
use crate::store::db::{Result, StoreError, new_id, now};

/// 10,485,760, as the table's CHECK
pub const MAX_ATTACHMENT_BYTES: i64 = 10 * 1024 * 1024;
/// uploads not yet sent, per user (Codex review: quota)
pub const UNSENT_PER_USER: i64 = 20;
/// and their size, all users together
pub const UNSENT_TOTAL_BYTES: i64 = 200 * 1024 * 1024;

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Attachment {
    pub id: String,
    pub conversation_id: String,
    pub launch_id: String,
    /// "uploaded" | "sending" | "sent"
    pub state: String,
    /// set once sent
    pub message_id: Option<String>,
    pub uploaded_by: String,
    pub uploaded_at: String,
    pub media_type: String,
    pub size: i64,
    /// display only, never part of a path
    pub name: String,
    pub reserved_at: Option<String>,
}

fn attachment_row(r: &Row) -> rusqlite::Result<Attachment> {
    Ok(Attachment {
        id: r.get("id")?,
        conversation_id: r.get("conversation_id")?,
        launch_id: r.get("launch_id")?,
        state: r.get("state")?,
        message_id: r.get("message_id")?,
        uploaded_by: r.get("uploaded_by")?,
        uploaded_at: r.get("uploaded_at")?,
        media_type: r.get("media_type")?,
        size: r.get("size")?,
        name: r.get("name")?,
        reserved_at: r.get("reserved_at")?,
    })
}

/// (this user's unsent uploads, the size of all unsent uploads): what the quota counts.
pub fn unsent_usage(conn: &Connection, user_id: &str) -> Result<(i64, i64)> {
    Ok(conn.query_row(
        "SELECT COALESCE(SUM(uploaded_by = ?), 0) AS mine, COALESCE(SUM(size), 0) AS total \
         FROM attachment WHERE state != 'sent'",
        [user_id],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?)
}

/// What `add_attachment` records (Python keyword arguments).
#[derive(Debug, Clone, Default)]
pub struct NewAttachment<'a> {
    pub conversation_id: &'a str,
    pub launch_id: &'a str,
    pub uploaded_by: &'a str,
    pub media_type: &'a str,
    pub size: i64,
    pub name: &'a str,
    pub attachment_id: Option<&'a str>,
    pub at: Option<&'a str>,
}

/// Record an upload whose file is already in place. Attachment("upload_quota") when the user
/// has UNSENT_PER_USER unsent uploads, or all unsent ones would pass UNSENT_TOTAL_BYTES.
pub fn add_attachment(conn: &Connection, a: &NewAttachment) -> Result<Attachment> {
    let aid = a.attachment_id.map(str::to_owned).unwrap_or_else(new_id);
    transaction(conn, || {
        let (mine, total) = unsent_usage(conn, a.uploaded_by)?;
        if mine >= UNSENT_PER_USER || total + a.size > UNSENT_TOTAL_BYTES {
            return Err(StoreError::Attachment("upload_quota".into()));
        }
        conn.execute(
            "INSERT INTO attachment (id, conversation_id, launch_id, state, uploaded_by, \
             uploaded_at, media_type, size, name) VALUES (?, ?, ?, 'uploaded', ?, ?, ?, ?, ?)",
            params![aid, a.conversation_id, a.launch_id, a.uploaded_by,
                    a.at.map(str::to_owned).unwrap_or_else(now), a.media_type, a.size, a.name],
        )?;
        Ok(())
    })?;
    get_attachment(conn, &aid)?.ok_or(StoreError::Sqlite(rusqlite::Error::QueryReturnedNoRows))
}

pub fn get_attachment(conn: &Connection, attachment_id: &str) -> Result<Option<Attachment>> {
    query_opt(conn, "SELECT * FROM attachment WHERE id = ?", [attachment_id], attachment_row)
}

fn has_duplicates<S: AsRef<str>>(ids: &[S]) -> bool {
    ids.iter().map(AsRef::as_ref).collect::<HashSet<_>>().len() != ids.len()
}

/// Take uploads for one compose, all or none: each must be this user's, in this conversation
/// and still `uploaded`, with no id twice; otherwise Attachment("bad_attachment").
pub fn reserve_attachments<S: AsRef<str>>(
    conn: &Connection,
    ids: &[S],
    conversation_id: &str,
    user_id: &str,
    at: Option<&str>,
) -> Result<()> {
    if ids.is_empty() {
        return Ok(());
    }
    if has_duplicates(ids) {
        return Err(StoreError::Attachment("bad_attachment".into()));
    }
    transaction(conn, || {
        let n = conn.execute(
            "UPDATE attachment SET state = 'sending', reserved_at = ? \
             WHERE id IN (SELECT value FROM json_each(?)) AND state = 'uploaded' \
             AND uploaded_by = ? AND conversation_id = ?",
            params![at.map(str::to_owned).unwrap_or_else(now), ids_json(ids), user_id, conversation_id],
        )?;
        if n != ids.len() {
            return Err(StoreError::Attachment("bad_attachment".into()));
        }
        Ok(())
    })
}

/// A refused or failed compose gives its reserved uploads back; a sent one never goes back.
pub fn release_attachments<S: AsRef<str>>(conn: &Connection, ids: &[S]) -> Result<usize> {
    Ok(conn.execute(
        "UPDATE attachment SET state = 'uploaded', reserved_at = NULL \
         WHERE id IN (SELECT value FROM json_each(?)) AND state = 'sending'",
        [ids_json(ids)],
    )?)
}

/// Reserved uploads become part of their message, in the message's own transaction:
/// Attachment("bad_attachment") unless every id was reserved.
pub fn mark_sent<S: AsRef<str>>(conn: &Connection, ids: &[S], message_id: &str) -> Result<()> {
    if ids.is_empty() {
        return Ok(());
    }
    if has_duplicates(ids) {
        return Err(StoreError::Attachment("bad_attachment".into()));
    }
    transaction(conn, || {
        let n = conn.execute(
            "UPDATE attachment SET state = 'sent', message_id = ?, reserved_at = NULL \
             WHERE id IN (SELECT value FROM json_each(?)) AND state = 'sending'",
            params![message_id, ids_json(ids)],
        )?;
        if n != ids.len() {
            return Err(StoreError::Attachment("bad_attachment".into()));
        }
        Ok(())
    })
}

/// Whether a record row is still kept (retention may have removed it).
pub fn message_exists(conn: &Connection, message_id: &str) -> Result<bool> {
    exists(conn, "SELECT 1 FROM room_message WHERE id = ?", [message_id])
}

/// The attachments of each message that has any, in upload order.
pub fn attachments_for_messages<S: AsRef<str>>(
    conn: &Connection,
    message_ids: &[S],
) -> Result<HashMap<String, Vec<Attachment>>> {
    let mut out: HashMap<String, Vec<Attachment>> = HashMap::new();
    if message_ids.is_empty() {
        return Ok(out);
    }
    for a in query_all(
        conn,
        "SELECT * FROM attachment WHERE message_id IN (SELECT value FROM json_each(?)) \
         ORDER BY uploaded_at, id",
        [ids_json(message_ids)],
        attachment_row,
    )? {
        out.entry(a.message_id.clone().unwrap_or_default()).or_default().push(a);
    }
    Ok(out)
}

/// What a sweep may remove: sent attachments whose message retention removed and, with
/// `unsent_before`, uploads never sent since then. Never a reserved (`sending`) one.
pub fn orphaned_attachments(conn: &Connection, unsent_before: Option<&str>) -> Result<Vec<Attachment>> {
    query_all(
        conn,
        "SELECT * FROM attachment a WHERE (a.state = 'sent' AND NOT EXISTS \
         (SELECT 1 FROM room_message m WHERE m.id = a.message_id)) \
         OR (? IS NOT NULL AND a.state = 'uploaded' AND a.uploaded_at < ?) \
         ORDER BY a.uploaded_at, a.id",
        params![unsent_before, unsent_before],
        attachment_row,
    )
}

/// Reservations a compose never finished (the service stopped mid-send) go back.
pub fn release_stale_reservations(conn: &Connection, reserved_before: &str) -> Result<usize> {
    Ok(conn.execute(
        "UPDATE attachment SET state = 'uploaded', reserved_at = NULL \
         WHERE state = 'sending' AND reserved_at < ?",
        [reserved_before],
    )?)
}

/// Delete attachment rows (their files are the caller's), only in `state` and only
/// `uploaded_by` when given; a reserved (`sending`) row is never deleted.
pub fn delete_attachment_rows<S: AsRef<str>>(
    conn: &Connection,
    ids: &[S],
    state: Option<&str>,
    uploaded_by: Option<&str>,
) -> Result<usize> {
    Ok(conn.execute(
        "DELETE FROM attachment WHERE id IN (SELECT value FROM json_each(?)) \
         AND state != 'sending' AND (? IS NULL OR state = ?) AND (? IS NULL OR uploaded_by = ?)",
        params![ids_json(ids), state, state, uploaded_by, uploaded_by],
    )?)
}

/// Clearing a conversation's record removes all of its attachments (the folder is the caller's).
pub fn delete_conversation_attachments(conn: &Connection, conversation_id: &str) -> Result<usize> {
    Ok(conn.execute("DELETE FROM attachment WHERE conversation_id = ?", [conversation_id])?)
}
