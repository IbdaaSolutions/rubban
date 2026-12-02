//! 012: scan folders, agent names across renames and removals, removed projects and folder
//! observations (data-model.md; R1, R7, R9).

use std::collections::HashMap;
use std::sync::LazyLock;

use regex::Regex;
use rusqlite::{Connection, Row, params};
use serde::Serialize;
use serde_json::Value;

use super::{ROOM, SETTING_SOURCES, canonical_folder, exists, query_all, query_opt, transaction};
use crate::store::db::{Result, StoreError, now, py};

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct ScanFolder {
    /// resolved, absolute
    pub path: String,
    /// board_user.id; None from the CLI
    pub added_by: Option<String>,
    /// "board" | "cli"
    pub source: String,
    pub added_at: String,
}

/// Allow scans in a folder, kept as the folder it resolves to (research R7). Returns that path;
/// adding it again changes nothing. Value(`not_absolute`), Value(`bad_source`).
pub fn add_scan_folder(conn: &Connection, path: &str, source: &str, added_by: Option<&str>) -> Result<String> {
    if !path.starts_with('/') {
        return Err(StoreError::Value("not_absolute".into()));
    }
    if !SETTING_SOURCES.contains(&source) {
        return Err(StoreError::Value("bad_source".into()));
    }
    let resolved = canonical_folder(path);
    conn.execute(
        "INSERT INTO scan_folder (path, added_by, source, added_at) VALUES (?, ?, ?, ?) \
         ON CONFLICT (path) DO NOTHING",
        params![resolved, added_by, source, now()],
    )?;
    Ok(resolved)
}

/// Stop allowing scans in a folder, given as stored or by any path resolving to it.
pub fn remove_scan_folder(conn: &Connection, path: &str) -> Result<bool> {
    let other = if path.starts_with('/') { canonical_folder(path) } else { path.to_owned() };
    Ok(conn.execute("DELETE FROM scan_folder WHERE path IN (?, ?)", params![path, other])? > 0)
}

pub fn scan_folders(conn: &Connection) -> Result<Vec<ScanFolder>> {
    query_all(conn, "SELECT * FROM scan_folder ORDER BY added_at, path", [], |r| {
        Ok(ScanFolder {
            path: r.get("path")?,
            added_by: r.get("added_by")?,
            source: r.get("source")?,
            added_at: r.get("added_at")?,
        })
    })
}

/// The allowed scan folder `path` resolves into (itself or a parent), or None.
pub fn inside_scan_folder(conn: &Connection, path: &str) -> Result<Option<String>> {
    if !path.starts_with('/') {
        return Ok(None);
    }
    let resolved = canonical_folder(path);
    for f in scan_folders(conn)? {
        if resolved == f.path || resolved.starts_with(&format!("{}/", f.path.trim_end_matches('/'))) {
            return Ok(Some(f.path));
        }
    }
    Ok(None)
}

/// Names no member can have: the lead's roster name and the lead's thread.
const NOT_MEMBER_NAMES: &[&str] = &["", ROOM];
static REF_HEAD: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"^([A-Za-z]{1,6}-[0-9]{1,9}-)(.+)$").expect("re"));

/// `value` with the agent part renamed: the name itself, a thread suffix (`old-2`), a session
/// address or window (`RB-12-old`, `RB-12-old-copy`, `old-copy`). Anything else as it was.
fn swap_agent(value: Option<&str>, old: &str, new: &str) -> Option<String> {
    let value = value?;
    let (head, rest) = match REF_HEAD.captures(value) {
        Some(m) => (m.get(1).map_or("", |x| x.as_str()), m.get(2).map_or("", |x| x.as_str())),
        None => ("", value),
    };
    if rest == old || rest.starts_with(&format!("{old}-")) {
        return Some(format!("{head}{new}{}", &rest[old.len()..]));
    }
    Some(value.to_owned())
}

/// A settings value naming the member: the name itself, or `{"member": name, ...}`.
fn swap_json(value: &Value, old: &str, new: &str) -> Value {
    match value {
        Value::Object(fields) => {
            if fields.get("member").and_then(Value::as_str) == Some(old) {
                let mut f = fields.clone();
                f.insert("member".into(), Value::String(new.into()));
                Value::Object(f)
            } else {
                value.clone()
            }
        }
        Value::String(s) if s == old => Value::String(new.into()),
        other => other.clone(),
    }
}

/// Records under the name in the project (FR-031: a purged `removed = 1` roster row and a
/// ticket's `started_agent` alone do not count).
fn has_records(conn: &Connection, workspace: &str, name: &str) -> Result<bool> {
    exists(
        conn,
        "SELECT 1 FROM conversation WHERE workspace = ?1 AND member = ?2 \
         UNION ALL SELECT 1 FROM launch_record WHERE workspace = ?1 AND member = ?2 \
         UNION ALL SELECT 1 FROM room_message WHERE workspace = ?1 AND thread = ?2 \
         UNION ALL SELECT 1 FROM ticket_agent a JOIN ticket t ON t.id = a.ticket_id \
         WHERE t.workspace = ?1 AND a.agent = ?2 AND a.removed = 0 LIMIT 1",
        params![workspace, name],
    )
}

fn alias(conn: &Connection, workspace: &str, name: &str) -> Result<Option<String>> {
    query_opt(
        conn,
        "SELECT agent_id FROM agent_alias WHERE workspace = ? AND old_name = ?",
        params![workspace, name],
        |r| r.get(0),
    )
}

/// Why `name` cannot be given to another agent of the project: `alias`, `removed`, `records`;
/// None when it is free and would start with no history.
pub fn name_held(conn: &Connection, workspace: &str, name: &str) -> Result<Option<&'static str>> {
    if alias(conn, workspace, name)?.is_some() {
        return Ok(Some("alias"));
    }
    if !has_records(conn, workspace, name)? {
        return Ok(None);
    }
    let removed = exists(
        conn,
        "SELECT 1 FROM removed_agent WHERE workspace = ? AND name = ?",
        params![workspace, name],
    )?;
    Ok(Some(if removed { "removed" } else { "records" }))
}

/// The current name for `name` (an old link, an old thread ref): through its alias to the
/// agent's id, then `members` (member id -> current name). No alias: `name` as it is.
pub fn resolve_agent_name(
    conn: &Connection,
    workspace: &str,
    name: &str,
    members: &HashMap<String, String>,
) -> Result<Option<String>> {
    Ok(match alias(conn, workspace, name)? {
        None => Some(name.to_owned()),
        Some(id) => members.get(&id).cloned(),
    })
}

/// Move every record of the project's agent `old` to `new` and keep `old` as an alias of
/// `agent_id` (research R1), in one transaction; idempotent once committed. AgentName
/// `name_held` / `bad_name`. Text kept as typed is never changed.
pub fn rename_agent(conn: &Connection, workspace: &str, old: &str, new: &str, agent_id: &str) -> Result<()> {
    for name in [old, new] {
        if NOT_MEMBER_NAMES.contains(&name) {
            return Err(StoreError::AgentName { code: "bad_name".into(), name: name.into() });
        }
    }
    if old == new {
        return Ok(());
    }
    let held = |name: &str| StoreError::AgentName { code: "name_held".into(), name: name.into() };
    transaction(conn, || {
        let done = alias(conn, workspace, old)?;
        if done.as_deref().is_some_and(|d| d != agent_id) {
            return Err(held(old));
        }
        let holder = alias(conn, workspace, new)?;
        if holder.as_deref().is_some_and(|h| h != agent_id) {
            return Err(held(new));
        }
        if done.is_none() && holder.is_none() && has_records(conn, workspace, new)? {
            return Err(held(new)); // a removed agent's, or another's history
        }
        if shares_a_roster(conn, workspace, old, new)? {
            return Err(held(new));
        }
        conn.execute(
            "DELETE FROM agent_alias WHERE workspace = ? AND old_name = ? AND agent_id = ?",
            params![workspace, new, agent_id],
        )?;
        rename_rows(conn, workspace, old, new)?;
        conn.execute(
            "INSERT INTO agent_alias (workspace, old_name, agent_id, renamed_at) \
             VALUES (?, ?, ?, ?) ON CONFLICT (workspace, old_name) DO NOTHING",
            params![workspace, old, agent_id, now()],
        )?;
        Ok(())
    })
}

/// Whether a ticket of the project has roster rows for both `old` and `new`.
fn shares_a_roster(conn: &Connection, workspace: &str, old: &str, new: &str) -> Result<bool> {
    exists(
        conn,
        "SELECT 1 FROM ticket_agent a JOIN ticket_agent b ON b.ticket_id = a.ticket_id \
         JOIN ticket t ON t.id = a.ticket_id WHERE t.workspace = ? AND a.agent = ? AND b.agent = ? LIMIT 1",
        params![workspace, old, new],
    )
}

fn rename_rows(conn: &Connection, workspace: &str, old: &str, new: &str) -> Result<()> {
    let session = format!("rub_{workspace}_{old}"); // launch.tmux.session_name; slugs hold no "_"
    type L = (String, String, String, Option<String>, String);
    let launches: Vec<L> = query_all(
        conn,
        "SELECT id, tmux_session, tmux_window, session_name, argv FROM launch_record \
         WHERE workspace = ? AND member = ?",
        params![workspace, old],
        |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?)),
    )?;
    for (id, mut tmux_session, tmux_window, session_name, argv) in launches {
        if tmux_session == session || tmux_session.starts_with(&format!("{session}_")) {
            tmux_session = format!("rub_{workspace}_{new}{}", &tmux_session[session.len()..]);
        }
        let address = swap_agent(session_name.as_deref(), old, new);
        // A row that does not parse fails the rename (as Python): never written back as `[]`.
        let argv: Vec<String> =
            serde_json::from_str(&argv).map_err(|e| StoreError::Value(format!("bad_argv: {e}")))?;
        let argv: Vec<String> = argv
            .into_iter()
            .map(|a| if Some(&a) == session_name.as_ref() { address.clone().unwrap_or_default() } else { a })
            .collect();
        conn.execute(
            "UPDATE launch_record SET member = ?, tmux_session = ?, tmux_window = ?, \
             session_name = ?, argv = ? WHERE id = ?",
            params![new, tmux_session, swap_agent(Some(&tmux_window), old, new), address,
                    py::dumps_strs(&argv), id],
        )?;
    }
    type C = (String, String, String, String);
    let convs: Vec<C> = query_all(
        conn,
        "SELECT id, thread_ref, title, title_source FROM conversation WHERE workspace = ? AND member = ?",
        params![workspace, old],
        |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)),
    )?;
    for (id, thread_ref, title, title_source) in convs {
        let migrated = title_source == "migrated" && title == old;
        conn.execute(
            "UPDATE conversation SET member = ?, thread_ref = ?, title = ? WHERE id = ?",
            params![new, swap_agent(Some(&thread_ref), old, new), if migrated { new } else { title.as_str() }, id],
        )?;
    }
    conn.execute(
        "UPDATE room_message SET thread = ? WHERE workspace = ? AND thread = ?",
        params![new, workspace, old],
    )?;
    let quoted = py::dumps(&Value::String(old.into()));
    let like = format!("%{}%", &quoted[1..quoted.len() - 1]);
    let mentions: Vec<(String, String)> = query_all(
        conn,
        "SELECT id, mentions FROM room_message WHERE workspace = ? AND mentions LIKE ?",
        params![workspace, like],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?;
    for (id, raw) in mentions {
        let list: Vec<String> = serde_json::from_str(&raw).unwrap_or_default();
        if list.iter().any(|m| m == old) {
            let swapped: Vec<String> =
                list.into_iter().map(|m| if m == old { new.to_owned() } else { m }).collect();
            conn.execute("UPDATE room_message SET mentions = ? WHERE id = ?", params![py::dumps_strs(&swapped), id])?;
        }
    }
    for table in ["search_doc", "saved_prompt", "usage_daily"] {
        conn.execute(
            &format!("UPDATE {table} SET member = ? WHERE workspace = ? AND member = ?"),
            params![new, workspace, old],
        )?;
    }
    conn.execute(
        "UPDATE ticket SET started_agent = ? WHERE workspace = ? AND started_agent = ?",
        params![new, workspace, old],
    )?;
    conn.execute(
        "UPDATE ticket SET title = ? WHERE workspace = ? AND title = ? AND title_source = 'migrated'",
        params![new, workspace, old],
    )?;
    for table in ["ticket_agent", "ticket_event", "agent_request"] {
        conn.execute(
            &format!(
                "UPDATE {table} SET agent = ? WHERE agent = ? \
                 AND ticket_id IN (SELECT id FROM ticket WHERE workspace = ?)"
            ),
            params![new, old, workspace],
        )?;
    }
    conn.execute(
        "UPDATE OR REPLACE folder_observation SET agent = ? WHERE workspace = ? AND agent = ?",
        params![new, workspace, old],
    )?;
    let settings: Vec<(String, String)> = query_all(
        conn,
        "SELECT id, value FROM settings_change WHERE workspace = ? AND key != 'member.rename' AND value LIKE ?",
        params![workspace, like],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?;
    for (id, raw) in settings {
        let Ok(value) = serde_json::from_str::<Value>(&raw) else { continue };
        let swapped = swap_json(&value, old, new);
        if swapped != value {
            conn.execute("UPDATE settings_change SET value = ? WHERE id = ?", params![py::dumps(&swapped), id])?;
        }
    }
    Ok(())
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct RemovedAgent {
    pub workspace: String,
    pub name: String,
    pub agent_id: String,
    pub removed_at: String,
    pub removed_by: Option<String>,
}

pub(crate) fn removed_agent_row(r: &Row) -> rusqlite::Result<RemovedAgent> {
    Ok(RemovedAgent {
        workspace: r.get("workspace")?,
        name: r.get("name")?,
        agent_id: r.get("agent_id")?,
        removed_at: r.get("removed_at")?,
        removed_by: r.get("removed_by")?,
    })
}

/// Label a removed agent's kept records (R9); the first removal's row stays. Its folder
/// observation goes.
pub fn mark_removed_agent(
    conn: &Connection,
    workspace: &str,
    name: &str,
    agent_id: &str,
    removed_by: Option<&str>,
) -> Result<()> {
    transaction(conn, || {
        conn.execute(
            "INSERT INTO removed_agent (workspace, name, agent_id, removed_at, removed_by) \
             VALUES (?, ?, ?, ?, ?) ON CONFLICT (workspace, agent_id) DO NOTHING",
            params![workspace, name, agent_id, now(), removed_by],
        )?;
        conn.execute("DELETE FROM folder_observation WHERE workspace = ? AND agent = ?", params![workspace, name])?;
        Ok(())
    })
}

pub fn removed_agents(conn: &Connection, workspace: &str) -> Result<Vec<RemovedAgent>> {
    query_all(
        conn,
        "SELECT * FROM removed_agent WHERE workspace = ? ORDER BY removed_at, name",
        [workspace],
        removed_agent_row,
    )
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct RemovedProject {
    pub name: String,
    pub prefix: String,
    /// its retention when removed: its records age with it
    pub history_max_age_days: Option<i64>,
    pub history_max_messages: Option<i64>,
    pub removed_at: String,
    pub removed_by: Option<String>,
}

fn removed_project_row(r: &Row) -> rusqlite::Result<RemovedProject> {
    Ok(RemovedProject {
        name: r.get("name")?,
        prefix: r.get("prefix")?,
        history_max_age_days: r.get("history_max_age_days")?,
        history_max_messages: r.get("history_max_messages")?,
        removed_at: r.get("removed_at")?,
        removed_by: r.get("removed_by")?,
    })
}

/// Record a removed project with the retention it had (R9); the first removal's row stays. Its
/// folder observations go.
pub fn mark_removed_project(
    conn: &Connection,
    name: &str,
    prefix: &str,
    history_max_age_days: Option<i64>,
    history_max_messages: Option<i64>,
    removed_by: Option<&str>,
) -> Result<()> {
    transaction(conn, || {
        conn.execute(
            "INSERT INTO removed_project (name, prefix, history_max_age_days, \
             history_max_messages, removed_at, removed_by) VALUES (?, ?, ?, ?, ?, ?) \
             ON CONFLICT (name) DO NOTHING",
            params![name, prefix.to_uppercase(), history_max_age_days, history_max_messages, now(), removed_by],
        )?;
        conn.execute("DELETE FROM folder_observation WHERE workspace = ?", [name])?;
        Ok(())
    })
}

pub fn removed_project(conn: &Connection, name: &str) -> Result<Option<RemovedProject>> {
    query_opt(conn, "SELECT * FROM removed_project WHERE name = ?", [name], removed_project_row)
}

pub fn removed_projects(conn: &Connection) -> Result<Vec<RemovedProject>> {
    query_all(conn, "SELECT * FROM removed_project ORDER BY removed_at, name", [], removed_project_row)
}

/// The removed project still holding `name` or `prefix` (FR-024), or None.
pub fn removed_project_holding(conn: &Connection, name: &str, prefix: &str) -> Result<Option<RemovedProject>> {
    query_opt(
        conn,
        "SELECT * FROM removed_project WHERE name = ? OR prefix = ? ORDER BY removed_at LIMIT 1",
        params![name, prefix.to_uppercase()],
        removed_project_row,
    )
}

// --- folder observations (012 FR-018, data-model.md `folder_observation`) ---------------------

/// What an agent's (`agent` "" for the lead) folder looked like when last observed. Never the
/// accepted baseline: that is the project file's.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct FolderObservation {
    pub workspace: String,
    pub agent: String,
    pub state: String,
    pub signals: Vec<String>,
    /// `{path, decided, excludable}` each
    pub inherited: Vec<Value>,
    pub seen_before: String,
    pub observed_at: String,
}

#[allow(clippy::too_many_arguments)]
pub fn put_folder_observation(
    conn: &Connection,
    workspace: &str,
    agent: &str,
    state: &str,
    signals: &[String],
    inherited: &[Value],
    seen_before: &str,
    observed_at: Option<&str>,
) -> Result<FolderObservation> {
    let at = observed_at.map(str::to_owned).unwrap_or_else(now);
    transaction(conn, || {
        conn.execute(
            "INSERT INTO folder_observation (workspace, agent, state, signals, inherited, \
             seen_before, observed_at) VALUES (?, ?, ?, ?, ?, ?, ?) \
             ON CONFLICT (workspace, agent) DO UPDATE SET state = excluded.state, \
             signals = excluded.signals, inherited = excluded.inherited, \
             seen_before = excluded.seen_before, observed_at = excluded.observed_at",
            params![workspace, agent, state, py::dumps_strs(signals),
                    py::dumps(&Value::Array(inherited.to_vec())), seen_before, at],
        )?;
        Ok(())
    })?;
    Ok(FolderObservation {
        workspace: workspace.into(),
        agent: agent.into(),
        state: state.into(),
        signals: signals.to_vec(),
        inherited: inherited.to_vec(),
        seen_before: seen_before.into(),
        observed_at: at,
    })
}

pub fn folder_observation(conn: &Connection, workspace: &str, agent: &str) -> Result<Option<FolderObservation>> {
    query_opt(
        conn,
        "SELECT * FROM folder_observation WHERE workspace = ? AND agent = ?",
        params![workspace, agent],
        |r| {
            let signals: String = r.get("signals")?;
            let inherited: String = r.get("inherited")?;
            Ok(FolderObservation {
                workspace: r.get("workspace")?,
                agent: r.get("agent")?,
                state: r.get("state")?,
                signals: serde_json::from_str(&signals).unwrap_or_default(),
                inherited: serde_json::from_str(&inherited).unwrap_or_default(),
                seen_before: r.get("seen_before")?,
                observed_at: r.get("observed_at")?,
            })
        },
    )
}

/// A thread suffix typed with an agent's former name (`old`, `old-2`) as it reads now (research
/// R1, FR-017). None when no alias of the project matches.
pub fn alias_thread_ref(
    conn: &Connection,
    workspace: &str,
    thread: &str,
    members: &HashMap<String, String>,
) -> Result<Option<String>> {
    let rows: Vec<(String, String)> = query_all(
        conn,
        "SELECT old_name, agent_id FROM agent_alias WHERE workspace = ? ORDER BY length(old_name) DESC",
        [workspace],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?;
    for (old, agent_id) in rows {
        if thread == old || thread.starts_with(&format!("{old}-")) {
            return Ok(members.get(&agent_id).map(|cur| format!("{cur}{}", &thread[old.len()..])));
        }
    }
    Ok(None)
}
