//! 007: the settings record, file versions, notes and marks (data-model.md; research W1, W9.6).

use std::collections::HashMap;

use rusqlite::{Connection, Row, params, types::Value as Sql};
use serde::Serialize;
use serde_json::Value;

use super::{exists, ids_json, json_col, query_all, query_opt, transaction, wipe};
use crate::store::db::{Result, StoreError, new_id, now, py};

/// per (conversation, rel); only versions with no notes or mark are evicted
pub const MAX_VERSIONS: i64 = 20;
/// unsent notes per (conversation, rel)
pub const MAX_UNSENT: i64 = 20;

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct SettingsChange {
    pub workspace: String,
    pub key: String,
    /// decoded JSON
    pub value: Value,
    pub user_id: Option<String>,
    pub at: String,
    /// "board" | "cli"; None: recorded before v21, not known
    pub source: Option<String>,
}

/// 012 (FR-028): what managing projects and agents records.
pub const LIFECYCLE_SETTINGS: &[&str] = &[
    "member.add", "member.rename", "member.archive", "member.restore", "member.remove",
    "member.relocate", "member.edit", "lead.folder", "lead.inherit", "lead.enabled",
    "lead.model", "lead.remote_control", "lead.detected", "tickets.prefix", "project.create",
    "project.archive", "project.restore", "project.remove", "scan_folder.add", "scan_folder.rm",
];
const LIFECYCLE_GROUPS: &[&str] = &["member.", "lead.", "project.", "scan_folder."];
pub const SETTING_SOURCES: &[&str] = &["board", "cli"];

/// Record one change with who, when and where from. Value(`unknown_setting`) for a lifecycle
/// key not in LIFECYCLE_SETTINGS; Value(`bad_source`).
pub fn add_settings_change(
    conn: &Connection,
    workspace: &str,
    key: &str,
    value: &Value,
    user_id: Option<&str>,
    at: Option<&str>,
    source: &str,
) -> Result<()> {
    if LIFECYCLE_GROUPS.iter().any(|g| key.starts_with(g)) && !LIFECYCLE_SETTINGS.contains(&key) {
        return Err(StoreError::Value("unknown_setting".into()));
    }
    if !SETTING_SOURCES.contains(&source) {
        return Err(StoreError::Value("bad_source".into()));
    }
    conn.execute(
        "INSERT INTO settings_change (id, workspace, key, value, user_id, at, source) \
         VALUES (?, ?, ?, ?, ?, ?, ?)",
        params![new_id(), workspace, key, py::dumps(value), user_id, at.map(str::to_owned).unwrap_or_else(now), source],
    )?;
    Ok(())
}

/// The project's newest settings changes first (Python default limit 20).
pub fn settings_changes(conn: &Connection, workspace: &str, limit: i64) -> Result<Vec<SettingsChange>> {
    query_all(
        conn,
        "SELECT * FROM settings_change WHERE workspace = ? ORDER BY at DESC, id DESC LIMIT ?",
        params![workspace, limit],
        |r| {
            Ok(SettingsChange {
                workspace: r.get("workspace")?,
                key: r.get("key")?,
                value: json_col(r, "value")?,
                user_id: r.get("user_id")?,
                at: r.get("at")?,
                source: r.get("source")?,
            })
        },
    )
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct FileVersion {
    pub id: String,
    pub conversation_id: String,
    pub rel: String,
    pub mtime_ns: i64,
    pub size: i64,
    pub first_seen_at: String,
    pub message_id: Option<String>,
}

fn file_version_row(r: &Row) -> rusqlite::Result<FileVersion> {
    Ok(FileVersion {
        id: r.get("id")?,
        conversation_id: r.get("conversation_id")?,
        rel: r.get("rel")?,
        mtime_ns: r.get("mtime_ns")?,
        size: r.get("size")?,
        first_seen_at: r.get("first_seen_at")?,
        message_id: r.get("message_id")?,
    })
}

pub(crate) const ANNOTATED: &str = "EXISTS (SELECT 1 FROM file_note n WHERE n.version_id = v.id) \
     OR EXISTS (SELECT 1 FROM file_mark m WHERE m.version_id = v.id)";

/// The version a reply's named file had when seen (W9.7): the existing row for this (mtime,
/// size), else a new one, then the oldest unannotated versions beyond MAX_VERSIONS go. None
/// when the conversation is gone.
pub fn record_file_version(
    conn: &Connection,
    conversation_id: &str,
    rel: &str,
    mtime_ns: i64,
    size: i64,
    message_id: Option<&str>,
    at: Option<&str>,
) -> Result<Option<String>> {
    transaction(conn, || {
        let inserted = conn.execute(
            "INSERT OR IGNORE INTO file_version (id, conversation_id, rel, mtime_ns, size, \
             first_seen_at, message_id) SELECT ?, ?, ?, ?, ?, ?, ? \
             WHERE EXISTS (SELECT 1 FROM conversation WHERE id = ?)",
            params![new_id(), conversation_id, rel, mtime_ns, size,
                    at.map(str::to_owned).unwrap_or_else(now), message_id, conversation_id],
        )?;
        let Some(id): Option<String> = query_opt(
            conn,
            "SELECT id FROM file_version WHERE conversation_id = ? AND rel = ? AND mtime_ns = ? AND size = ?",
            params![conversation_id, rel, mtime_ns, size],
            |r| r.get(0),
        )?
        else {
            return Ok(None);
        };
        if inserted > 0 {
            evict_versions(conn, conversation_id, rel, &id)?;
        } else if let Some(mid) = message_id {
            renamed_by(conn, &id, mid)?;
        }
        Ok(Some(id))
    })
}

/// A version seen again in a newer reply is that reply's now.
fn renamed_by(conn: &Connection, version_id: &str, message_id: &str) -> Result<()> {
    conn.execute(
        "UPDATE file_version SET message_id = ? WHERE id = ? AND ( \
         message_id IS NULL \
         OR NOT EXISTS (SELECT 1 FROM room_message r WHERE r.id = file_version.message_id) \
         OR (SELECT created_at FROM room_message WHERE id = file_version.message_id) \
         < (SELECT created_at FROM room_message WHERE id = ?))",
        params![message_id, version_id, message_id],
    )?;
    Ok(())
}

/// The message is still in that conversation's record (a Clear or retention takes it).
pub fn conversation_has_message(conn: &Connection, conversation_id: &str, message_id: &str) -> Result<bool> {
    exists(
        conn,
        "SELECT 1 FROM room_message WHERE id = ? AND conversation_id = ?",
        params![message_id, conversation_id],
    )
}

fn evict_versions(conn: &Connection, conversation_id: &str, rel: &str, keep: &str) -> Result<()> {
    let total: i64 = conn.query_row(
        "SELECT COUNT(*) FROM file_version WHERE conversation_id = ? AND rel = ?",
        params![conversation_id, rel],
        |r| r.get(0),
    )?;
    let over = total - MAX_VERSIONS;
    if over <= 0 {
        return Ok(());
    }
    conn.execute(
        &format!(
            "DELETE FROM file_version WHERE id IN (SELECT v.id FROM file_version v \
             WHERE v.conversation_id = ? AND v.rel = ? AND v.id != ? AND NOT ({ANNOTATED}) \
             ORDER BY v.first_seen_at, v.id LIMIT ?)"
        ),
        params![conversation_id, rel, keep, over],
    )?;
    Ok(())
}

/// A conversation's recorded versions (of one path), oldest first within each path.
pub fn file_versions(conn: &Connection, conversation_id: &str, rel: Option<&str>) -> Result<Vec<FileVersion>> {
    let mut q = "SELECT * FROM file_version WHERE conversation_id = ?".to_owned();
    let mut args = vec![Sql::Text(conversation_id.into())];
    if let Some(r) = rel {
        q.push_str(" AND rel = ?");
        args.push(Sql::Text(r.into()));
    }
    q.push_str(" ORDER BY rel, first_seen_at, id");
    query_all(conn, &q, rusqlite::params_from_iter(args.iter()), file_version_row)
}

pub fn get_file_version(conn: &Connection, version_id: &str) -> Result<Option<FileVersion>> {
    query_opt(conn, "SELECT * FROM file_version WHERE id = ?", [version_id], file_version_row)
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct FileNote {
    pub id: String,
    pub conversation_id: String,
    pub rel: String,
    pub version_id: String,
    /// unsent | sending | sent
    pub state: String,
    pub kind: String,
    pub x_pct: f64,
    pub y_pct: f64,
    pub t_ms: Option<i64>,
    pub page: Option<i64>,
    pub text: String,
    pub author: String,
    pub created_at: String,
    pub sent_at: Option<String>,
}

fn file_note_row(r: &Row) -> rusqlite::Result<FileNote> {
    Ok(FileNote {
        id: r.get("id")?,
        conversation_id: r.get("conversation_id")?,
        rel: r.get("rel")?,
        version_id: r.get("version_id")?,
        state: r.get("state")?,
        kind: r.get("kind")?,
        x_pct: r.get("x_pct")?,
        y_pct: r.get("y_pct")?,
        t_ms: r.get("t_ms")?,
        page: r.get("page")?,
        text: r.get("text")?,
        author: r.get("author")?,
        created_at: r.get("created_at")?,
        sent_at: r.get("sent_at")?,
    })
}

/// What `add_file_note` records (Python keyword arguments).
#[derive(Debug, Clone, Default)]
pub struct NewFileNote<'a> {
    pub version_id: &'a str,
    pub kind: &'a str,
    pub x_pct: f64,
    pub y_pct: f64,
    pub t_ms: Option<i64>,
    pub page: Option<i64>,
    pub text: &'a str,
    pub author: &'a str,
    pub at: Option<&'a str>,
}

/// A note on one recorded version. Note(`too_many_notes`) once the path holds MAX_UNSENT
/// unsent notes; Note(`not_found`) without the version.
pub fn add_file_note(conn: &Connection, n: &NewFileNote) -> Result<FileNote> {
    let nid = new_id();
    transaction(conn, || {
        let v = get_file_version(conn, n.version_id)?.ok_or_else(|| StoreError::Note("not_found".into()))?;
        let unsent: i64 = conn.query_row(
            "SELECT COUNT(*) FROM file_note WHERE conversation_id = ? AND rel = ? AND state = 'unsent'",
            params![v.conversation_id, v.rel],
            |r| r.get(0),
        )?;
        if unsent >= MAX_UNSENT {
            return Err(StoreError::Note("too_many_notes".into()));
        }
        conn.execute(
            "INSERT INTO file_note (id, conversation_id, rel, version_id, kind, x_pct, y_pct, \
             t_ms, page, text, author, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            params![nid, v.conversation_id, v.rel, v.id, n.kind, n.x_pct, n.y_pct, n.t_ms, n.page,
                    n.text, n.author, n.at.map(str::to_owned).unwrap_or_else(now)],
        )?;
        Ok(())
    })?;
    get_file_note(conn, &nid)?.ok_or(StoreError::Sqlite(rusqlite::Error::QueryReturnedNoRows))
}

pub fn get_file_note(conn: &Connection, note_id: &str) -> Result<Option<FileNote>> {
    query_opt(conn, "SELECT * FROM file_note WHERE id = ?", [note_id], file_note_row)
}

/// A conversation's notes (on one path, or one version), in the order they were placed.
pub fn file_notes(
    conn: &Connection,
    conversation_id: &str,
    rel: Option<&str>,
    version_id: Option<&str>,
) -> Result<Vec<FileNote>> {
    let mut q = "SELECT * FROM file_note WHERE conversation_id = ?".to_owned();
    let mut args = vec![Sql::Text(conversation_id.into())];
    if let Some(r) = rel {
        q.push_str(" AND rel = ?");
        args.push(Sql::Text(r.into()));
    }
    if let Some(v) = version_id {
        q.push_str(" AND version_id = ?");
        args.push(Sql::Text(v.into()));
    }
    q.push_str(" ORDER BY created_at, id");
    query_all(conn, &q, rusqlite::params_from_iter(args.iter()), file_note_row)
}

/// The fields `update_file_note` may change; None leaves one as it is.
#[derive(Debug, Clone, Default)]
pub struct NoteFields<'a> {
    pub text: Option<&'a str>,
    pub x_pct: Option<f64>,
    pub y_pct: Option<f64>,
    /// Some(None) sets NULL
    pub t_ms: Option<Option<i64>>,
    pub page: Option<Option<i64>>,
}

/// Change an unsent note. Note(`not_found`), or Note(`note_sent`) once a Send took it.
pub fn update_file_note(conn: &Connection, note_id: &str, fields: &NoteFields) -> Result<FileNote> {
    let mut sets = Vec::new();
    let mut args: Vec<Sql> = Vec::new();
    let opt_int = |v: Option<i64>| v.map(Sql::Integer).unwrap_or(Sql::Null);
    if let Some(t) = fields.text {
        sets.push("text = ?");
        args.push(Sql::Text(t.into()));
    }
    if let Some(x) = fields.x_pct {
        sets.push("x_pct = ?");
        args.push(Sql::Real(x));
    }
    if let Some(y) = fields.y_pct {
        sets.push("y_pct = ?");
        args.push(Sql::Real(y));
    }
    if let Some(t) = fields.t_ms {
        sets.push("t_ms = ?");
        args.push(opt_int(t));
    }
    if let Some(p) = fields.page {
        sets.push("page = ?");
        args.push(opt_int(p));
    }
    assert!(!sets.is_empty(), "update_file_note needs a field");
    args.push(Sql::Text(note_id.into()));
    transaction(conn, || {
        let n = conn.execute(
            &format!("UPDATE file_note SET {} WHERE id = ? AND state = 'unsent'", sets.join(", ")),
            rusqlite::params_from_iter(args.iter()),
        )?;
        if n == 0 {
            let code = if get_file_note(conn, note_id)?.is_some() { "note_sent" } else { "not_found" };
            return Err(StoreError::Note(code.into()));
        }
        Ok(())
    })?;
    get_file_note(conn, note_id)?.ok_or(StoreError::Sqlite(rusqlite::Error::QueryReturnedNoRows))
}

/// Remove an unsent note, its text gone from every file. Note errors as `update_file_note`.
pub fn delete_file_note(conn: &Connection, note_id: &str) -> Result<()> {
    let n = conn.execute("DELETE FROM file_note WHERE id = ? AND state = 'unsent'", [note_id])?;
    if n == 0 {
        let code = if get_file_note(conn, note_id)?.is_some() { "note_sent" } else { "not_found" };
        return Err(StoreError::Note(code.into()));
    }
    wipe(conn, n);
    Ok(())
}

/// Take every unsent note of one version for one Send, in one statement (W9.9).
pub fn reserve_file_notes(conn: &Connection, conversation_id: &str, version_id: &str) -> Result<Vec<FileNote>> {
    let mut notes = query_all(
        conn,
        "UPDATE file_note SET state = 'sending' WHERE conversation_id = ? AND version_id = ? \
         AND state = 'unsent' RETURNING *",
        params![conversation_id, version_id],
        file_note_row,
    )?;
    notes.sort_by(|a, b| (&a.created_at, &a.id).cmp(&(&b.created_at, &b.id)));
    Ok(notes)
}

/// A refused or failed Send gives its notes back; a sent note never goes back.
pub fn release_file_notes<S: AsRef<str>>(conn: &Connection, ids: &[S]) -> Result<usize> {
    Ok(conn.execute(
        "UPDATE file_note SET state = 'unsent' WHERE id IN (SELECT value FROM json_each(?)) \
         AND state = 'sending'",
        [ids_json(ids)],
    )?)
}

pub fn mark_file_notes_sent<S: AsRef<str>>(conn: &Connection, ids: &[S], at: Option<&str>) -> Result<usize> {
    Ok(conn.execute(
        "UPDATE file_note SET state = 'sent', sent_at = ? WHERE id IN \
         (SELECT value FROM json_each(?)) AND state = 'sending'",
        params![at.map(str::to_owned).unwrap_or_else(now), ids_json(ids)],
    )?)
}

/// At service start: a Send the stopped service left half done gives its notes back.
pub fn release_sending_file_notes(conn: &Connection) -> Result<usize> {
    Ok(conn.execute("UPDATE file_note SET state = 'unsent' WHERE state = 'sending'", [])?)
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct FileMark {
    pub version_id: String,
    pub rel: String,
    /// approved | changes
    pub mark: String,
    pub user_id: String,
    pub at: String,
}

/// Approved or Needs changes on one version (None removes it). Note(`not_found`) unless the
/// version is this conversation's.
pub fn set_mark(
    conn: &Connection,
    conversation_id: &str,
    version_id: &str,
    mark: Option<&str>,
    user_id: &str,
) -> Result<Option<FileMark>> {
    transaction(conn, || {
        let v = get_file_version(conn, version_id)?
            .filter(|v| v.conversation_id == conversation_id)
            .ok_or_else(|| StoreError::Note("not_found".into()))?;
        let Some(mark) = mark else {
            conn.execute(
                "DELETE FROM file_mark WHERE conversation_id = ? AND version_id = ?",
                params![conversation_id, version_id],
            )?;
            return Ok(None);
        };
        let at = now();
        conn.execute(
            "INSERT INTO file_mark (conversation_id, rel, version_id, mark, user_id, at) \
             VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (conversation_id, version_id) DO UPDATE \
             SET mark = excluded.mark, user_id = excluded.user_id, at = excluded.at",
            params![conversation_id, v.rel, version_id, mark, user_id, at],
        )?;
        Ok(Some(FileMark { version_id: version_id.into(), rel: v.rel, mark: mark.into(), user_id: user_id.into(), at }))
    })
}

pub fn file_marks(conn: &Connection, conversation_id: &str) -> Result<HashMap<String, FileMark>> {
    let marks = query_all(conn, "SELECT * FROM file_mark WHERE conversation_id = ?", [conversation_id], |r| {
        Ok(FileMark {
            version_id: r.get("version_id")?,
            rel: r.get("rel")?,
            mark: r.get("mark")?,
            user_id: r.get("user_id")?,
            at: r.get("at")?,
        })
    })?;
    Ok(marks.into_iter().map(|m| (m.version_id.clone(), m)).collect())
}

/// Clear (FR-035) takes a conversation's notes, marks and versions with its record.
pub fn clear_workbench(conn: &Connection, conversation_id: &str) -> Result<usize> {
    let removed = transaction(conn, || {
        let n = conn.execute("DELETE FROM file_note WHERE conversation_id = ?", [conversation_id])?;
        conn.execute("DELETE FROM file_mark WHERE conversation_id = ?", [conversation_id])?;
        conn.execute("DELETE FROM file_version WHERE conversation_id = ?", [conversation_id])?;
        Ok(n)
    })?;
    wipe(conn, removed);
    Ok(removed)
}

/// Every recorded separate copy, as (member folder, slug) (007 W9.1).
pub fn copy_folders(conn: &Connection) -> Result<Vec<(String, String)>> {
    query_all(
        conn,
        "SELECT DISTINCT folder, worktree FROM conversation WHERE folder IS NOT NULL AND worktree IS NOT NULL",
        [],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )
}
