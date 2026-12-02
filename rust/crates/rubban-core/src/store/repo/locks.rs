//! 006: session locks against typing from the board.

use rusqlite::{Connection, Row, params};
use serde::Serialize;

use super::{current_session, query_all, query_opt, require, transaction};
use crate::store::db::{Result, StoreError, new_id, now};

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct SessionLock {
    pub id: String,
    pub conversation_id: String,
    pub locked_by: String,
    pub locked_at: String,
    pub unlocked_by: Option<String>,
    pub unlocked_at: Option<String>,
}

fn session_lock_row(r: &Row) -> rusqlite::Result<SessionLock> {
    Ok(SessionLock {
        id: r.get("id")?,
        conversation_id: r.get("conversation_id")?,
        locked_by: r.get("locked_by")?,
        locked_at: r.get("locked_at")?,
        unlocked_by: r.get("unlocked_by")?,
        unlocked_at: r.get("unlocked_at")?,
    })
}

/// The ticket of the conversation a launch last worked in, ended or not (`rub status`).
pub fn launch_ticket(conn: &Connection, launch_id: &str) -> Result<Option<String>> {
    Ok(query_opt(
        conn,
        "SELECT c.ticket_id FROM launch_conversation lc JOIN conversation c \
         ON c.id = lc.conversation_id WHERE lc.launch_id = ? ORDER BY lc.from_at DESC LIMIT 1",
        [launch_id],
        |r| r.get::<_, Option<String>>(0),
    )?
    .flatten())
}

/// The conversation a launch works in now (its lock is that conversation's).
pub fn launch_conversation_of(conn: &Connection, launch_id: &str) -> Result<Option<String>> {
    Ok(current_session(conn, launch_id)?.map(|c| c.0))
}

/// The conversation's lock while it is locked, else None.
pub fn open_lock(conn: &Connection, conversation_id: &str) -> Result<Option<SessionLock>> {
    query_opt(
        conn,
        "SELECT * FROM session_lock WHERE conversation_id = ? AND unlocked_at IS NULL",
        [conversation_id],
        session_lock_row,
    )
}

/// Every lock of a conversation, oldest first.
pub fn session_locks(conn: &Connection, conversation_id: &str) -> Result<Vec<SessionLock>> {
    query_all(
        conn,
        "SELECT * FROM session_lock WHERE conversation_id = ? ORDER BY locked_at, id",
        [conversation_id],
        session_lock_row,
    )
}

/// Clear (FR-035): past locks go with the record; an open lock stays (clearing never unlocks).
pub fn clear_session_locks(conn: &Connection, conversation_id: &str) -> Result<usize> {
    Ok(conn.execute(
        "DELETE FROM session_lock WHERE conversation_id = ? AND unlocked_at IS NOT NULL",
        [conversation_id],
    )?)
}

/// Lock a conversation against typing from the board: `not_found`, or `already_locked` (the
/// unique open-lock index decides). A foreign-key failure means the conversation is gone.
pub fn lock_conversation(
    conn: &Connection,
    conversation_id: &str,
    user_id: &str,
    at: Option<&str>,
) -> Result<SessionLock> {
    let result = transaction(conn, || {
        require(conn, conversation_id)?;
        Ok(conn.query_row(
            "INSERT INTO session_lock (id, conversation_id, locked_by, locked_at) \
             VALUES (?, ?, ?, ?) RETURNING *",
            params![new_id(), conversation_id, user_id, at.map(str::to_owned).unwrap_or_else(now)],
            session_lock_row,
        )?)
    });
    match result {
        Err(StoreError::Sqlite(rusqlite::Error::SqliteFailure(f, _)))
            if f.code == rusqlite::ErrorCode::ConstraintViolation =>
        {
            let code = if f.extended_code == rusqlite::ffi::SQLITE_CONSTRAINT_UNIQUE {
                "already_locked"
            } else {
                "not_found"
            };
            Err(StoreError::conversation(code, Some(conversation_id)))
        }
        other => other,
    }
}

/// End the open lock; `not_found` or `not_locked`.
pub fn unlock_conversation(
    conn: &Connection,
    conversation_id: &str,
    user_id: &str,
    at: Option<&str>,
) -> Result<SessionLock> {
    require(conn, conversation_id)?;
    query_opt(
        conn,
        "UPDATE session_lock SET unlocked_by = ?, unlocked_at = ? \
         WHERE conversation_id = ? AND unlocked_at IS NULL RETURNING *",
        params![user_id, at.map(str::to_owned).unwrap_or_else(now), conversation_id],
        session_lock_row,
    )?
    .ok_or_else(|| StoreError::conversation("not_locked", Some(conversation_id)))
}
