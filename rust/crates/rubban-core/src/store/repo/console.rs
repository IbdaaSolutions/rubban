//! 009: the rub console's record (FR-006): one line typed, never its output.

use rusqlite::{Connection, Row, params};
use serde::Serialize;

use super::query_all;
use crate::store::db::{Result, StoreError, new_id, now, py};

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct ConsoleLine {
    pub id: String,
    pub at: String,
    pub user_id: Option<String>,
    pub address: String,
    pub workspace: Option<String>,
    pub target: Option<String>,
    /// "ran" | "refused"
    pub outcome: String,
    pub argv: Option<Vec<String>>,
    pub exit_code: Option<i64>,
    pub reason: Option<String>,
    pub command: Option<String>,
}

/// One console line, never its output. With `argv` a run (written before the command starts),
/// otherwise a refusal with `reason`, which keeps no text of the line but the rub command word.
pub fn record_console_line(
    conn: &Connection,
    user_id: Option<&str>,
    address: &str,
    workspace: Option<&str>,
    target: Option<&str>,
    argv: Option<&[String]>,
    reason: Option<&str>,
    command: Option<&str>,
) -> Result<String> {
    if argv.is_none() == reason.is_none() {
        return Err(StoreError::Value("a console line is either run (argv) or refused (reason)".into()));
    }
    let lid = new_id();
    let argv_json = argv.map(|a| {
        py::dumps_unicode(&serde_json::Value::Array(a.iter().map(|s| s.clone().into()).collect()))
    });
    conn.execute(
        "INSERT INTO console_line (id, at, user_id, address, workspace, target, outcome, argv, \
         reason, command) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        params![lid, now(), user_id, address, workspace, target,
                if argv.is_some() { "ran" } else { "refused" }, argv_json, reason, command],
    )?;
    Ok(lid)
}

pub fn finish_console_line(conn: &Connection, line_id: &str, exit_code: i64) -> Result<()> {
    conn.execute(
        "UPDATE console_line SET exit_code = ? WHERE id = ? AND outcome = 'ran'",
        params![exit_code, line_id],
    )?;
    Ok(())
}

fn console_line_row(r: &Row) -> rusqlite::Result<ConsoleLine> {
    let argv: Option<String> = r.get("argv")?;
    Ok(ConsoleLine {
        id: r.get("id")?,
        at: r.get("at")?,
        user_id: r.get("user_id")?,
        address: r.get("address")?,
        workspace: r.get("workspace")?,
        target: r.get("target")?,
        outcome: r.get("outcome")?,
        argv: argv.and_then(|a| serde_json::from_str(&a).ok()),
        exit_code: r.get("exit_code")?,
        reason: r.get("reason")?,
        command: r.get("command")?,
    })
}

/// The record, newest first (Python default limit 50).
pub fn console_lines(conn: &Connection, limit: i64) -> Result<Vec<ConsoleLine>> {
    query_all(conn, "SELECT * FROM console_line ORDER BY at DESC, id DESC LIMIT ?", [limit], console_line_row)
}

/// Retention (`[console] keep_days`): lines older than that go. Returns how many.
pub fn prune_console_lines(conn: &Connection, keep_days: i64) -> Result<usize> {
    let cut = super::cutoff(chrono::TimeDelta::days(keep_days));
    Ok(conn.execute("DELETE FROM console_line WHERE julianday(at) < julianday(?)", [cut])?)
}
