//! 006: saved prompts (006 data-model.md, schema v13).

use rusqlite::{Connection, Row, params};
use serde::Serialize;

use super::{query_all, query_opt, transaction};
use crate::store::db::{Result, StoreError, new_id, now};

/// per (project, scope, member)
pub const PROMPT_LIMIT: i64 = 50;

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct SavedPrompt {
    pub id: String,
    pub workspace: String,
    /// "project" | "member" | "lead"
    pub scope: String,
    /// set only for scope "member"
    pub member: Option<String>,
    pub label: String,
    pub text: String,
    pub created_by: String,
    pub created_at: String,
    pub updated_by: Option<String>,
    pub updated_at: Option<String>,
}

fn prompt_row(r: &Row) -> rusqlite::Result<SavedPrompt> {
    Ok(SavedPrompt {
        id: r.get("id")?,
        workspace: r.get("workspace")?,
        scope: r.get("scope")?,
        member: r.get("member")?,
        label: r.get("label")?,
        text: r.get("text")?,
        created_by: r.get("created_by")?,
        created_at: r.get("created_at")?,
        updated_by: r.get("updated_by")?,
        updated_at: r.get("updated_at")?,
    })
}

/// Every saved prompt of a project, by label.
pub fn list_prompts(conn: &Connection, workspace: &str) -> Result<Vec<SavedPrompt>> {
    query_all(conn, "SELECT * FROM saved_prompt WHERE workspace = ? ORDER BY label, id", [workspace], prompt_row)
}

/// One of the project's saved prompts; another project's id is not found.
pub fn get_prompt(conn: &Connection, workspace: &str, prompt_id: &str) -> Result<Option<SavedPrompt>> {
    query_opt(
        conn,
        "SELECT * FROM saved_prompt WHERE id = ? AND workspace = ?",
        params![prompt_id, workspace],
        prompt_row,
    )
}

/// Save a prompt (already validated by the service). Prompt("prompt_limit") when its
/// (project, scope, member) holds PROMPT_LIMIT already, counted in the insert's transaction.
#[allow(clippy::too_many_arguments)]
pub fn add_prompt(
    conn: &Connection,
    workspace: &str,
    scope: &str,
    member: Option<&str>,
    label: &str,
    text: &str,
    user_id: &str,
    at: Option<&str>,
) -> Result<SavedPrompt> {
    let pid = new_id();
    transaction(conn, || {
        let n: i64 = conn.query_row(
            "SELECT COUNT(*) FROM saved_prompt WHERE workspace = ? AND scope = ? AND member IS ?",
            params![workspace, scope, member],
            |r| r.get(0),
        )?;
        if n >= PROMPT_LIMIT {
            return Err(StoreError::Prompt("prompt_limit".into()));
        }
        conn.execute(
            "INSERT INTO saved_prompt (id, workspace, scope, member, label, text, created_by, \
             created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            params![pid, workspace, scope, member, label, text, user_id, at.map(str::to_owned).unwrap_or_else(now)],
        )?;
        Ok(())
    })?;
    get_prompt(conn, workspace, &pid)?.ok_or(StoreError::Sqlite(rusqlite::Error::QueryReturnedNoRows))
}

/// Change a prompt's label and/or text (its scope is fixed at creation); None if not found.
pub fn update_prompt(
    conn: &Connection,
    workspace: &str,
    prompt_id: &str,
    user_id: &str,
    label: Option<&str>,
    text: Option<&str>,
    at: Option<&str>,
) -> Result<Option<SavedPrompt>> {
    let n = conn.execute(
        "UPDATE saved_prompt SET label = COALESCE(?, label), text = COALESCE(?, text), \
         updated_by = ?, updated_at = ? WHERE id = ? AND workspace = ?",
        params![label, text, user_id, at.map(str::to_owned).unwrap_or_else(now), prompt_id, workspace],
    )?;
    if n == 0 { Ok(None) } else { get_prompt(conn, workspace, prompt_id) }
}

pub fn delete_prompt(conn: &Connection, workspace: &str, prompt_id: &str) -> Result<bool> {
    Ok(conn.execute("DELETE FROM saved_prompt WHERE id = ? AND workspace = ?", params![prompt_id, workspace])? == 1)
}
