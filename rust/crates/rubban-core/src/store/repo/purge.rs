//! Deleting removed records (012 FR-031, research R10).

use rusqlite::{Connection, params, params_from_iter, types::Value as Sql};
use serde::Serialize;

use super::{
    CONVERSATION_ROWS, LAUNCH_ROWS, RemovedAgent, RemovedProject, checkpoint_if_idle, exists,
    first_column, marks, query_all, removed_agent_row, removed_agents, removed_project,
    removed_projects, transaction,
};
use crate::store::db::Result;

/// What a purge deleted (contracts/api.md `deleted`), and what is left to remove on disk once
/// the transaction committed: conversations whose plan copies and attachments folders go, and
/// projects whose state folders go.
#[derive(Debug, Clone, Default, PartialEq, Serialize)]
pub struct Purged {
    pub agents: i64,
    pub projects: i64,
    pub threads: i64,
    pub tickets: i64,
    pub attachments: i64,
    pub conversations: Option<Vec<String>>,
    pub workspaces: Option<Vec<String>>,
}

impl Purged {
    pub fn counts(&self) -> serde_json::Value {
        serde_json::json!({"agents": self.agents, "projects": self.projects, "threads": self.threads,
                           "tickets": self.tickets, "attachments": self.attachments})
    }
}

/// A conversation's own rows, child tables first: the 011 list plus pins, plan copies, the
/// Files tool's rows, images and claims.
fn purged_conversation_rows() -> Vec<&'static str> {
    let mut v = CONVERSATION_ROWS.to_vec();
    v.extend(["pin", "plan_version", "file_note", "file_mark", "file_version", "attachment", "folder_claim"]);
    v
}

/// Rows that carry the project's name, deleted with a removed project.
const PROJECT_ROWS: &[&str] = &[
    "room_message", "search_doc", "saved_prompt", "usage_daily", "settings_change",
    "brief_revision", "folder_observation", "agent_alias", "removed_agent", "ticket_counter",
    "ticket_prefix", "console_line",
];

fn texts(v: &[String]) -> Vec<Sql> {
    v.iter().map(|s| Sql::Text(s.clone())).collect()
}

fn purge_conversations(conn: &Connection, convs: &[String], purged: &mut Purged) -> Result<()> {
    if convs.is_empty() {
        return Ok(());
    }
    let m = marks(convs.len());
    let args = texts(convs);
    let n: i64 = conn.query_row(
        &format!("SELECT count(*) FROM attachment WHERE conversation_id IN ({m})"),
        params_from_iter(args.iter()),
        |r| r.get(0),
    )?;
    purged.attachments += n;
    conn.execute(&format!("UPDATE conversation SET origin_id = NULL WHERE origin_id IN ({m})"), params_from_iter(args.iter()))?;
    for table in purged_conversation_rows() {
        conn.execute(&format!("DELETE FROM {table} WHERE conversation_id IN ({m})"), params_from_iter(args.iter()))?;
    }
    purged.threads +=
        conn.execute(&format!("DELETE FROM conversation WHERE id IN ({m})"), params_from_iter(args.iter()))? as i64;
    purged.conversations.get_or_insert_with(Vec::new).extend(convs.iter().cloned());
    Ok(())
}

fn purge_launches(conn: &Connection, launches: &[String]) -> Result<()> {
    if launches.is_empty() {
        return Ok(());
    }
    let m = marks(launches.len());
    let args = texts(launches);
    // The account's plan reading outlives the launch that last reported it (SET NULL).
    conn.execute(&format!("UPDATE plan_usage SET launch_id = NULL WHERE launch_id IN ({m})"), params_from_iter(args.iter()))?;
    for table in LAUNCH_ROWS.iter().copied().chain(["folder_claim", "pending_dialog"]) {
        conn.execute(&format!("DELETE FROM {table} WHERE launch_id IN ({m})"), params_from_iter(args.iter()))?;
    }
    conn.execute(&format!("DELETE FROM launch_record WHERE id IN ({m})"), params_from_iter(args.iter()))?;
    Ok(())
}

fn purge_tickets(conn: &Connection, tickets: &[String], purged: &mut Purged) -> Result<()> {
    if tickets.is_empty() {
        return Ok(());
    }
    let m = marks(tickets.len());
    let args = texts(tickets);
    for table in ["agent_request", "ticket_event", "ticket_agent"] {
        conn.execute(&format!("DELETE FROM {table} WHERE ticket_id IN ({m})"), params_from_iter(args.iter()))?;
    }
    purged.tickets += conn.execute(&format!("DELETE FROM ticket WHERE id IN ({m})"), params_from_iter(args.iter()))? as i64;
    Ok(())
}

/// Records made under the name after the removal are another agent's, never purged with it.
fn reused(conn: &Connection, workspace: &str, name: &str, removed_at: &str) -> Result<bool> {
    exists(
        conn,
        "SELECT 1 FROM conversation WHERE workspace = ?1 AND member = ?2 AND created_at > ?3 \
         UNION ALL SELECT 1 FROM launch_record WHERE workspace = ?1 AND member = ?2 \
         AND started_at > ?3 LIMIT 1",
        params![workspace, name, removed_at],
    )
}

fn purge_agent(conn: &Connection, ra: &RemovedAgent, purged: &mut Purged) -> Result<()> {
    let (ws, name) = (ra.workspace.as_str(), ra.name.as_str());
    if !reused(conn, ws, name, &ra.removed_at)? {
        let convs = first_column(conn, "SELECT id FROM conversation WHERE workspace = ? AND member = ?", params![ws, name])?;
        let touched = first_column(
            conn,
            "SELECT a.ticket_id FROM ticket_agent a JOIN ticket t ON t.id = a.ticket_id \
             WHERE t.workspace = ?1 AND a.agent = ?2 \
             UNION SELECT ticket_id FROM conversation \
             WHERE workspace = ?1 AND member = ?2 AND ticket_id IS NOT NULL",
            params![ws, name],
        )?;
        // A ticket in which it was the only agent goes whole (FR-031); a shared one stays.
        let mut args = texts(&touched);
        args.extend([Sql::Text(name.into()), Sql::Text(name.into())]);
        let sole = first_column(
            conn,
            &format!(
                "SELECT id FROM ticket t WHERE id IN ({}) \
                 AND NOT EXISTS (SELECT 1 FROM ticket_agent a WHERE a.ticket_id = t.id \
                 AND a.agent != ?) \
                 AND NOT EXISTS (SELECT 1 FROM conversation c WHERE c.ticket_id = t.id \
                 AND (c.member IS NULL OR c.member != ?))",
                marks(touched.len())
            ),
            params_from_iter(args.iter()),
        )?;
        let shared: Vec<String> = touched.iter().filter(|t| !sole.contains(t)).cloned().collect();
        let mut launches =
            first_column(conn, "SELECT id FROM launch_record WHERE workspace = ? AND member = ?", params![ws, name])?;
        if !convs.is_empty() {
            let cm = marks(convs.len());
            let mut both = texts(&convs);
            both.extend(texts(&convs));
            for lid in first_column(
                conn,
                &format!(
                    "SELECT DISTINCT launch_id FROM launch_conversation WHERE conversation_id IN ({cm}) \
                     AND launch_id NOT IN (SELECT launch_id FROM launch_conversation \
                     WHERE conversation_id NOT IN ({cm}))"
                ),
                params_from_iter(both.iter()),
            )? {
                if !launches.contains(&lid) {
                    launches.push(lid);
                }
            }
        }
        purge_conversations(conn, &convs, purged)?;
        purge_launches(conn, &launches)?;
        for (table, column) in [("room_message", "thread"), ("search_doc", "member"), ("usage_daily", "member"),
                                ("saved_prompt", "member"), ("folder_observation", "agent")] {
            conn.execute(&format!("DELETE FROM {table} WHERE workspace = ? AND {column} = ?"), params![ws, name])?;
        }
        purge_tickets(conn, &sole, purged)?;
        if !shared.is_empty() {
            let sm = marks(shared.len());
            let mut args = vec![Sql::Text(name.into())];
            args.extend(texts(&shared));
            conn.execute(
                &format!("UPDATE ticket_agent SET removed = 1 WHERE agent = ? AND ticket_id IN ({sm})"),
                params_from_iter(args.iter()),
            )?;
            conn.execute(
                &format!("DELETE FROM agent_request WHERE agent = ? AND ticket_id IN ({sm})"),
                params_from_iter(args.iter()),
            )?;
        }
    }
    // Its old names and its removal label go too, so no name of it stays held (FR-017).
    conn.execute("DELETE FROM agent_alias WHERE workspace = ? AND agent_id = ?", params![ws, ra.agent_id])?;
    conn.execute("DELETE FROM removed_agent WHERE workspace = ? AND agent_id = ?", params![ws, ra.agent_id])?;
    purged.agents += 1;
    Ok(())
}

fn purge_project(conn: &Connection, name: &str, purged: &mut Purged) -> Result<()> {
    let convs = first_column(conn, "SELECT id FROM conversation WHERE workspace = ?", [name])?;
    purge_conversations(conn, &convs, purged)?;
    let launches = first_column(conn, "SELECT id FROM launch_record WHERE workspace = ?", [name])?;
    purge_launches(conn, &launches)?;
    let tickets = first_column(conn, "SELECT id FROM ticket WHERE workspace = ?", [name])?;
    purge_tickets(conn, &tickets, purged)?;
    for table in PROJECT_ROWS {
        conn.execute(&format!("DELETE FROM {table} WHERE workspace = ?"), [name])?;
    }
    conn.execute("DELETE FROM removed_project WHERE name = ?", [name])?;
    purged.projects += 1;
    purged.workspaces.get_or_insert_with(Vec::new).push(name.to_owned());
    Ok(())
}

/// Delete the kept records of removed agents and projects (FR-031, research R10), in one
/// transaction: every one with no argument; only `agent` of `workspace`, or only the removed
/// `project`, when named. Files are the caller's, after commit (`reset::purge_files`).
pub fn purge_removed(
    conn: &Connection,
    workspace: Option<&str>,
    agent: Option<&str>,
    project: Option<&str>,
) -> Result<Purged> {
    let mut purged = Purged::default();
    transaction(conn, || {
        let projects: Vec<String> = match (project, workspace) {
            (Some(p), _) => removed_project(conn, p)?.map(|r| vec![r.name]).unwrap_or_default(),
            (None, None) => removed_projects(conn)?.into_iter().map(|p: RemovedProject| p.name).collect(),
            (None, Some(_)) => vec![],
        };
        for name in &projects {
            purge_project(conn, name, &mut purged)?;
        }
        if project.is_none() {
            let agents: Vec<RemovedAgent> = match workspace {
                Some(ws) => removed_agents(conn, ws)?
                    .into_iter()
                    .filter(|a| agent.is_none_or(|n| a.name == n))
                    .collect(),
                None => query_all(conn, "SELECT * FROM removed_agent ORDER BY removed_at", [], removed_agent_row)?,
            };
            for ra in &agents {
                purge_agent(conn, ra, &mut purged)?;
            }
        }
        Ok(())
    })?;
    if purged.threads > 0 || purged.projects > 0 {
        checkpoint_if_idle(conn); // gone from every file (see wipe)
    }
    Ok(purged)
}

/// The newest activity of a removed agent's kept records (its removal when it has none).
pub fn removed_agent_last_activity(conn: &Connection, ra: &RemovedAgent) -> Result<String> {
    Ok(conn.query_row(
        "SELECT max(at) FROM (SELECT ?3 AS at UNION ALL SELECT last_activity_at FROM conversation \
         WHERE workspace = ?1 AND member = ?2 UNION ALL SELECT started_at FROM launch_record \
         WHERE workspace = ?1 AND member = ?2)",
        params![ra.workspace, ra.name, ra.removed_at],
        |r| r.get(0),
    )?)
}

pub fn project_last_activity(conn: &Connection, project: &RemovedProject) -> Result<String> {
    Ok(conn.query_row(
        "SELECT max(at) FROM (SELECT ?2 AS at UNION ALL SELECT last_activity_at FROM conversation \
         WHERE workspace = ?1 UNION ALL SELECT started_at FROM launch_record WHERE workspace = ?1 \
         UNION ALL SELECT last_activity_at FROM ticket WHERE workspace = ?1)",
        params![project.name, project.removed_at],
        |r| r.get(0),
    )?)
}
