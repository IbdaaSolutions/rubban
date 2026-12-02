//! Port of src/rubban/store/repo.py: small typed helpers over the state database, split by
//! domain into submodules and re-exported here, so `repo::get_launch` reads as in Python.
//!
//! Every function takes `&rusqlite::Connection` (opened by `db::connect`, autocommit like the
//! Python one); where the Python uses `transaction(conn)` the Rust uses [`transaction`], which
//! nests as a savepoint the same way. Record types keep the Python field names.

use rusqlite::{Connection, Params, Row};

pub use super::db::{NO_SESSION, Result, StoreError, clean_detail, new_id, now};
use super::db::py;

mod agents;
mod attachments;
mod claims;
mod console;
mod conversations;
mod files;
mod launches;
mod locks;
mod prompts;
mod purge;
mod reviews;
mod threads;
mod tickets;
mod usage;

pub use agents::*;
pub use attachments::*;
pub use claims::*;
pub use console::*;
pub use conversations::*;
pub use files::*;
pub use launches::*;
pub use locks::*;
pub use prompts::*;
pub use purge::*;
pub use reviews::*;
pub use threads::*;
pub use tickets::*;
pub use usage::*;

/// All or nothing: BEGIN IMMEDIATE at the outermost level, a savepoint when nested (so a launch
/// record, its folder claim and its conversation link land together or not at all).
pub fn transaction<T>(conn: &Connection, f: impl FnOnce() -> Result<T>) -> Result<T> {
    /// Undoes the transaction unless disarmed: an error and a panic unwinding through `f` both
    /// roll back (Python rolls back on BaseException), so the shared connection is never left
    /// inside a transaction nobody will end.
    struct Undo<'a>(&'a Connection, Option<String>);
    impl Drop for Undo<'_> {
        fn drop(&mut self) {
            if let Some(sql) = self.1.take() {
                let _ = self.0.execute_batch(&sql);
            }
        }
    }
    let (begin, end, undo) = if conn.is_autocommit() {
        ("BEGIN IMMEDIATE".to_string(), "COMMIT".to_string(), "ROLLBACK".to_string())
    } else {
        let name = format!("sp_{}", new_id().replace('-', ""));
        (format!("SAVEPOINT {name}"), format!("RELEASE {name}"), format!("ROLLBACK TO {name}; RELEASE {name}"))
    };
    conn.execute_batch(&begin)?;
    let mut guard = Undo(conn, Some(undo));
    let v = f()?;
    // A failed COMMIT / RELEASE still rolls back through the guard.
    conn.execute_batch(&end)?;
    guard.1 = None;
    Ok(v)
}

/// After deleting kept text, also clear it out of the write-ahead log, where secure_delete does
/// not reach (Constitution VI). Only when something was deleted, outside a transaction, and best
/// effort.
pub(crate) fn wipe(conn: &Connection, deleted: usize) {
    if deleted > 0 && conn.is_autocommit() {
        let _ = conn.execute_batch("PRAGMA wal_checkpoint(TRUNCATE)");
    }
}

/// `PRAGMA wal_checkpoint(TRUNCATE)` when outside a transaction (purges, drops).
pub(crate) fn checkpoint_if_idle(conn: &Connection) {
    if conn.is_autocommit() {
        let _ = conn.execute_batch("PRAGMA wal_checkpoint(TRUNCATE)");
    }
}

/// `json.dumps(list(ids))`, for `json_each(?)`.
pub(crate) fn ids_json<S: AsRef<str>>(ids: &[S]) -> String {
    py::dumps_strs(ids)
}

/// Only "?" placeholders, one per value.
pub(crate) fn marks(n: usize) -> String {
    vec!["?"; n].join(",")
}

/// The first column of every row, as text.
pub(crate) fn first_column<P: Params>(conn: &Connection, sql: &str, params: P) -> Result<Vec<String>> {
    let mut stmt = conn.prepare(sql)?;
    let rows = stmt.query_map(params, |r| r.get::<_, String>(0))?;
    Ok(rows.collect::<rusqlite::Result<_>>()?)
}

/// Every row mapped by `f`.
pub(crate) fn query_all<T, P: Params>(
    conn: &Connection,
    sql: &str,
    params: P,
    f: impl FnMut(&Row) -> rusqlite::Result<T>,
) -> Result<Vec<T>> {
    let mut stmt = conn.prepare(sql)?;
    let rows = stmt.query_map(params, f)?;
    Ok(rows.collect::<rusqlite::Result<_>>()?)
}

/// The first row mapped by `f`, if any.
pub(crate) fn query_opt<T, P: Params>(
    conn: &Connection,
    sql: &str,
    params: P,
    f: impl FnOnce(&Row) -> rusqlite::Result<T>,
) -> Result<Option<T>> {
    let mut stmt = conn.prepare(sql)?;
    let mut rows = stmt.query(params)?;
    match rows.next()? {
        Some(r) => Ok(Some(f(r)?)),
        None => Ok(None),
    }
}

/// Whether any row matches.
pub(crate) fn exists<P: Params>(conn: &Connection, sql: &str, params: P) -> Result<bool> {
    let mut stmt = conn.prepare(sql)?;
    Ok(stmt.exists(params)?)
}

/// A constraint failure (Python `sqlite3.IntegrityError`).
pub(crate) fn is_constraint(e: &rusqlite::Error) -> bool {
    matches!(e, rusqlite::Error::SqliteFailure(f, _) if f.code == rusqlite::ErrorCode::ConstraintViolation)
}

/// A stored ISO timestamp as a datetime (Python `datetime.fromisoformat`).
pub(crate) fn parse_dt(s: &str) -> rusqlite::Result<chrono::DateTime<chrono::FixedOffset>> {
    py::fromisoformat(s).ok_or_else(|| {
        rusqlite::Error::FromSqlConversionFailure(
            0,
            rusqlite::types::Type::Text,
            format!("bad timestamp: {s}").into(),
        )
    })
}

/// A JSON column decoded (`json.loads`), `{}` when NULL.
pub(crate) fn json_col(r: &Row, col: &str) -> rusqlite::Result<serde_json::Value> {
    let raw: Option<String> = r.get(col)?;
    let raw = raw.filter(|s| !s.is_empty()).unwrap_or_else(|| "{}".into());
    serde_json::from_str(&raw).map_err(|e| {
        rusqlite::Error::FromSqlConversionFailure(0, rusqlite::types::Type::Text, Box::new(e))
    })
}

/// A JSON list of strings column decoded.
pub(crate) fn str_list(r: &Row, col: &str) -> rusqlite::Result<Vec<String>> {
    let raw: String = r.get(col)?;
    serde_json::from_str(&raw).map_err(|e| {
        rusqlite::Error::FromSqlConversionFailure(0, rusqlite::types::Type::Text, Box::new(e))
    })
}

/// `(datetime.fromisoformat(now()) - delta).isoformat()`.
pub(crate) fn cutoff(delta: chrono::TimeDelta) -> String {
    py::minus(&now(), delta)
}

#[cfg(test)]
mod tests;
