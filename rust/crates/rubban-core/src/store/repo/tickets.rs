//! 011 tickets, 013 outcomes, auto-close and empty tickets, and agent requests (repo.py
//! "tickets" to "agent requests").

use rusqlite::{Connection, Row, params, params_from_iter, types::Value as Sql};
use serde::Serialize;
use serde_json::{Value, json};

use super::{
    Conversation, checkpoint_if_idle, conversation_row, exists, first_column, json_col, marks,
    page_cursor, parse_page_cursor, query_all, query_opt, transaction,
};
use crate::store::db::{Result, StoreError, keep_scalars, new_id, now, py};

/// 013: never the note
pub const TICKET_EVENT_DETAIL_KEYS: &[&str] = &[
    "from_ticket", "reply_n", "choice", "request", "conversation", "outcome", "outcome_ref",
    "days", "suggested", "reason",
];
pub const REQUEST_EXPIRY: chrono::TimeDelta = chrono::TimeDelta::minutes(30);

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Ticket {
    pub id: String,
    pub workspace: String,
    pub number: i64,
    pub title: String,
    /// "first_message" | "session" | "user" | "migrated"
    pub title_source: String,
    pub title_settled: bool,
    pub title_replies: i64,
    /// "open" | "closed" | "archived"
    pub state: String,
    /// "" for the lead
    pub started_agent: String,
    /// None: the project's setting
    pub lead_may_add: Option<bool>,
    pub bootstrap: bool,
    pub created_at: String,
    pub last_activity_at: String,
    pub closed_at: Option<String>,
    /// 013: one of OUTCOMES while closed or archived
    pub outcome: Option<String>,
    pub outcome_note: Option<String>,
    /// the replacing ticket; None once it is gone
    pub outcome_ticket: Option<String>,
    /// the auto-close period (`inactive` only)
    pub outcome_days: Option<i64>,
    /// "board" | "cli" | "rubban" | "migrated"
    pub outcome_source: Option<String>,
    /// the user confirmed a Lead suggestion
    pub outcome_suggested: bool,
    pub outcome_at: Option<String>,
    /// the Lead's current suggestion while open: one of USER_OUTCOMES
    pub suggested_outcome: Option<String>,
    pub suggested_note: Option<String>,
    pub suggested_ticket: Option<String>,
    pub suggested_at: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct RosterEntry {
    /// "" for the lead
    pub agent: String,
    pub added_at: String,
    /// "start" | "user" | "lead"
    pub added_by: String,
    /// "started" | "mention" | "choice" | "lead_request" | "migrated"
    pub added_how: String,
    pub user_id: Option<String>,
    pub removed_at: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct AgentRequest {
    pub id: String,
    pub ticket_id: String,
    pub agent: String,
    pub launch_id: String,
    /// "pending" | "approved" | "declined" | "expired"
    pub state: String,
    pub choice: Option<String>,
    pub requested_at: String,
    pub decided_at: Option<String>,
    pub decided_by: Option<String>,
}

/// One `ticket_event` row (Python returns the raw sqlite3.Row).
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct TicketEvent {
    pub id: String,
    pub ticket_id: String,
    pub at: String,
    pub kind: String,
    pub agent: Option<String>,
    pub user_id: Option<String>,
    pub source: String,
    pub detail: Value,
}

pub(crate) fn ticket_row(r: &Row) -> rusqlite::Result<Ticket> {
    let lead_may_add: Option<i64> = r.get("lead_may_add")?;
    Ok(Ticket {
        id: r.get("id")?,
        workspace: r.get("workspace")?,
        number: r.get("number")?,
        title: r.get("title")?,
        title_source: r.get("title_source")?,
        title_settled: r.get::<_, i64>("title_settled")? != 0,
        title_replies: r.get("title_replies")?,
        state: r.get("state")?,
        started_agent: r.get("started_agent")?,
        lead_may_add: lead_may_add.map(|v| v != 0),
        bootstrap: r.get::<_, i64>("bootstrap")? != 0,
        created_at: r.get("created_at")?,
        last_activity_at: r.get("last_activity_at")?,
        closed_at: r.get("closed_at")?,
        outcome: r.get("outcome")?,
        outcome_note: r.get("outcome_note")?,
        outcome_ticket: r.get("outcome_ticket")?,
        outcome_days: r.get("outcome_days")?,
        outcome_source: r.get("outcome_source")?,
        outcome_suggested: r.get::<_, i64>("outcome_suggested")? != 0,
        outcome_at: r.get("outcome_at")?,
        suggested_outcome: r.get("suggested_outcome")?,
        suggested_note: r.get("suggested_note")?,
        suggested_ticket: r.get("suggested_ticket")?,
        suggested_at: r.get("suggested_at")?,
    })
}

/// A new ticket with the project's next number, its first roster row and its `created` event.
/// Call it inside `transaction` with the conversation it starts. `prefix_taken` when another
/// project has ever numbered tickets under `prefix` (FR-003).
pub fn create_ticket(
    conn: &Connection,
    workspace: &str,
    prefix: &str,
    started_agent: &str,
    user_id: Option<&str>,
    source: &str,
    bootstrap: bool,
    at: Option<&str>,
) -> Result<Ticket> {
    let at = at.map(str::to_owned).unwrap_or_else(now);
    conn.execute(
        "INSERT OR IGNORE INTO ticket_prefix (prefix, workspace, first_used_at) VALUES (?, ?, ?)",
        params![prefix, workspace, at],
    )?;
    let owner: String =
        conn.query_row("SELECT workspace FROM ticket_prefix WHERE prefix = ?", [prefix], |r| r.get(0))?;
    if owner != workspace {
        return Err(StoreError::conversation("prefix_taken", None));
    }
    conn.execute("INSERT OR IGNORE INTO ticket_counter (workspace, next_number) VALUES (?, 1)", [workspace])?;
    let number: i64 = conn.query_row(
        "UPDATE ticket_counter SET next_number = next_number + 1 WHERE workspace = ? \
         RETURNING next_number - 1",
        [workspace],
        |r| r.get(0),
    )?;
    let tid = new_id();
    conn.execute(
        "INSERT INTO ticket (id, workspace, number, started_agent, bootstrap, created_at, \
         last_activity_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        params![tid, workspace, number, started_agent, bootstrap as i64, at, at],
    )?;
    conn.execute(
        "INSERT INTO ticket_agent (ticket_id, agent, added_at, added_by, added_how, user_id) \
         VALUES (?, ?, ?, 'start', 'started', ?)",
        params![tid, started_agent, at, user_id],
    )?;
    add_ticket_event(conn, &tid, "created", source, Some(started_agent), user_id, None, Some(&at))?;
    get_ticket(conn, &tid)?.ok_or(StoreError::Sqlite(rusqlite::Error::QueryReturnedNoRows))
}

pub fn get_ticket(conn: &Connection, ticket_id: &str) -> Result<Option<Ticket>> {
    query_opt(conn, "SELECT * FROM ticket WHERE id = ?", [ticket_id], ticket_row)
}

pub fn require_ticket(conn: &Connection, ticket_id: &str) -> Result<Ticket> {
    get_ticket(conn, ticket_id)?.ok_or_else(|| StoreError::conversation("not_found", Some(ticket_id)))
}

pub fn ticket_by_number(conn: &Connection, workspace: &str, number: i64) -> Result<Option<Ticket>> {
    query_opt(
        conn,
        "SELECT * FROM ticket WHERE workspace = ? AND number = ?",
        params![workspace, number],
        ticket_row,
    )
}

/// The project that has numbered tickets under `prefix`, now or before (FR-003).
pub fn prefix_owner(conn: &Connection, prefix: &str) -> Result<Option<String>> {
    query_opt(conn, "SELECT workspace FROM ticket_prefix WHERE prefix = ?", [prefix.to_uppercase()], |r| r.get(0))
}

/// Record a project's (new) prefix for good; `prefix_taken` when another project has it.
pub fn reserve_prefix(conn: &Connection, workspace: &str, prefix: &str) -> Result<()> {
    conn.execute(
        "INSERT OR IGNORE INTO ticket_prefix (prefix, workspace, first_used_at) VALUES (?, ?, ?)",
        params![prefix, workspace, now()],
    )?;
    if prefix_owner(conn, prefix)?.as_deref() != Some(workspace) {
        return Err(StoreError::conversation("prefix_taken", None));
    }
    Ok(())
}

/// Nothing was ever written in it, by the user, a session or in the terminal.
const UNUSED: &str = "t.title_source != 'user' AND NOT EXISTS (SELECT 1 FROM conversation c \
     WHERE c.ticket_id = t.id AND (c.pruned_at IS NOT NULL OR EXISTS (SELECT 1 FROM \
     room_message m WHERE m.conversation_id = c.id) OR EXISTS (SELECT 1 FROM usage_sample u \
     WHERE u.conversation_id = c.id AND u.cost_usd > 0) OR EXISTS (SELECT 1 FROM \
     launch_conversation lc JOIN observation o ON o.launch_id = lc.launch_id \
     WHERE lc.conversation_id = c.id \
     AND o.source IN ('hook:UserPromptSubmit', 'hook:Stop')))) AND NOT EXISTS (SELECT 1 FROM \
     ticket_event e WHERE e.ticket_id = t.id AND e.kind NOT IN ('created'))";

fn unused_bootstrap_sql() -> String {
    format!("t.bootstrap = 1 AND {UNUSED}")
}

/// The ticket `rub up` started for the lead, never used: not listed (`list_tickets`).
pub fn unused_bootstrap(conn: &Connection, ticket_id: &str) -> Result<bool> {
    exists(conn, &format!("SELECT 1 FROM ticket t WHERE t.id = ? AND {}", unused_bootstrap_sql()), [ticket_id])
}

/// Newest activity first; an unused bootstrap ticket is not listed. `before` is a
/// `ticket_cursor` (Value(`bad_cursor`) otherwise). 013: `outcome` keeps the closed and
/// archived ones that ended so. Python defaults: states `["open"]`, limit 50.
pub fn list_tickets(
    conn: &Connection,
    workspace: &str,
    states: &[&str],
    limit: i64,
    before: Option<&str>,
    outcome: Option<&str>,
) -> Result<Vec<Ticket>> {
    let mut states: Vec<&str> = states.to_vec();
    if outcome.is_some() {
        states.retain(|s| *s != "open");
        if states.is_empty() {
            states = vec!["closed", "archived"];
        }
    }
    let mut args: Vec<Sql> = vec![Sql::Text(workspace.into())];
    args.extend(states.iter().map(|s| Sql::Text((*s).into())));
    let mut page = String::new();
    if let Some(o) = outcome {
        page.push_str(" AND t.outcome = ?");
        args.push(Sql::Text(o.into()));
    }
    if let Some(b) = before {
        let (at, number) = parse_page_cursor(b)?;
        if number.is_empty() || !number.chars().all(|c| c.is_ascii_digit()) {
            return Err(StoreError::Value("bad_cursor".into()));
        }
        page.push_str(" AND (t.last_activity_at, t.number) < (?, ?)");
        args.push(Sql::Text(at));
        args.push(Sql::Integer(number.parse().map_err(|_| StoreError::Value("bad_cursor".into()))?));
    }
    args.push(Sql::Integer(limit));
    let sql = format!(
        "SELECT t.* FROM ticket t WHERE t.workspace = ? AND t.state IN ({}){page} \
         AND NOT ({}) ORDER BY t.last_activity_at DESC, t.number DESC LIMIT ?",
        marks(states.len()).replace(',', ", "),
        unused_bootstrap_sql()
    );
    query_all(conn, &sql, params_from_iter(args.iter()), ticket_row)
}

/// Where the next page of `list_tickets` starts: after this ticket.
pub fn ticket_cursor(t: &Ticket) -> String {
    page_cursor(&t.last_activity_at, &t.number.to_string())
}

pub fn touch_ticket(conn: &Connection, ticket_id: &str, at: Option<&str>) -> Result<()> {
    conn.execute(
        "UPDATE ticket SET last_activity_at = MAX(last_activity_at, ?) WHERE id = ?",
        params![at.map(str::to_owned).unwrap_or_else(now), ticket_id],
    )?;
    Ok(())
}

/// What happened to a ticket and who asked; `detail` keeps only allow-listed scalars, never
/// text from a conversation (Constitution VI).
pub fn add_ticket_event(
    conn: &Connection,
    ticket_id: &str,
    kind: &str,
    source: &str,
    agent: Option<&str>,
    user_id: Option<&str>,
    detail: Option<&Value>,
    at: Option<&str>,
) -> Result<String> {
    let empty = serde_json::Map::new();
    let kept = keep_scalars(detail.and_then(Value::as_object).unwrap_or(&empty), TICKET_EVENT_DETAIL_KEYS);
    let eid = new_id();
    conn.execute(
        "INSERT INTO ticket_event (id, ticket_id, at, kind, agent, user_id, source, detail) \
         VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        params![eid, ticket_id, at.map(str::to_owned).unwrap_or_else(now), kind, agent, user_id, source, kept],
    )?;
    Ok(eid)
}

pub fn ticket_events(conn: &Connection, ticket_id: &str) -> Result<Vec<TicketEvent>> {
    query_all(conn, "SELECT * FROM ticket_event WHERE ticket_id = ? ORDER BY at, rowid", [ticket_id], |r| {
        Ok(TicketEvent {
            id: r.get("id")?,
            ticket_id: r.get("ticket_id")?,
            at: r.get("at")?,
            kind: r.get("kind")?,
            agent: r.get("agent")?,
            user_id: r.get("user_id")?,
            source: r.get("source")?,
            detail: json_col(r, "detail")?,
        })
    })
}

/// The agents taking part, in the order they joined (the agent it started on first).
pub fn roster(conn: &Connection, ticket_id: &str, with_removed: bool) -> Result<Vec<RosterEntry>> {
    let removed = if with_removed { "" } else { " AND removed_at IS NULL" };
    query_all(
        conn,
        &format!(
            "SELECT * FROM ticket_agent WHERE ticket_id = ?{removed} \
             ORDER BY added_by != 'start', added_at, agent"
        ),
        [ticket_id],
        |r| {
            Ok(RosterEntry {
                agent: r.get("agent")?,
                added_at: r.get("added_at")?,
                added_by: r.get("added_by")?,
                added_how: r.get("added_how")?,
                user_id: r.get("user_id")?,
                removed_at: r.get("removed_at")?,
            })
        },
    )
}

pub fn in_roster(conn: &Connection, ticket_id: &str, agent: &str) -> Result<bool> {
    exists(
        conn,
        "SELECT 1 FROM ticket_agent WHERE ticket_id = ? AND agent = ? AND removed_at IS NULL",
        params![ticket_id, agent],
    )
}

/// Add an agent (or bring a removed one back). False when it was already there.
pub fn add_to_roster(
    conn: &Connection,
    ticket_id: &str,
    agent: &str,
    added_by: &str,
    added_how: &str,
    source: &str,
    user_id: Option<&str>,
) -> Result<bool> {
    if in_roster(conn, ticket_id, agent)? {
        return Ok(false);
    }
    let at = now();
    conn.execute(
        "INSERT INTO ticket_agent (ticket_id, agent, added_at, added_by, added_how, user_id) \
         VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (ticket_id, agent) DO UPDATE SET \
         added_at = excluded.added_at, added_by = excluded.added_by, \
         added_how = excluded.added_how, user_id = excluded.user_id, removed_at = NULL",
        params![ticket_id, agent, at, added_by, added_how, user_id],
    )?;
    add_ticket_event(conn, ticket_id, "agent_added", source, Some(agent), user_id, None, Some(&at))?;
    touch_ticket(conn, ticket_id, Some(&at))?;
    Ok(true)
}

/// Take an agent out (its threads' records stay). The agent the ticket started on stays.
pub fn remove_from_roster(
    conn: &Connection,
    ticket_id: &str,
    agent: &str,
    source: &str,
    user_id: Option<&str>,
) -> Result<bool> {
    let t = require_ticket(conn, ticket_id)?;
    if agent == t.started_agent {
        return Err(StoreError::conversation("starting_agent", Some(ticket_id)));
    }
    let n = conn.execute(
        "UPDATE ticket_agent SET removed_at = ? WHERE ticket_id = ? AND agent = ? AND removed_at IS NULL",
        params![now(), ticket_id, agent],
    )?;
    if n > 0 {
        add_ticket_event(conn, ticket_id, "agent_removed", source, Some(agent), user_id, None, None)?;
    }
    Ok(n == 1)
}

/// Every thread of a ticket, oldest first.
pub fn ticket_conversations(conn: &Connection, ticket_id: &str) -> Result<Vec<Conversation>> {
    query_all(conn, "SELECT * FROM conversation WHERE ticket_id = ? ORDER BY created_at, id", [ticket_id], conversation_row)
}

/// An agent's newest thread in a ticket (the one its roster row shows).
pub fn latest_thread(conn: &Connection, ticket_id: &str, agent: &str) -> Result<Option<Conversation>> {
    query_opt(
        conn,
        "SELECT * FROM conversation WHERE ticket_id = ? AND member IS ? \
         ORDER BY created_at DESC, id DESC LIMIT 1",
        params![ticket_id, (!agent.is_empty()).then_some(agent)],
        conversation_row,
    )
}

pub fn thread_by_ref(conn: &Connection, ticket_id: &str, thread_ref: &str) -> Result<Option<Conversation>> {
    query_opt(
        conn,
        "SELECT * FROM conversation WHERE ticket_id = ? AND thread_ref = ?",
        params![ticket_id, thread_ref],
        conversation_row,
    )
}

pub fn thread_refs(conn: &Connection, ticket_id: &str) -> Result<Vec<String>> {
    first_column(conn, "SELECT thread_ref FROM conversation WHERE ticket_id = ?", [ticket_id])
}

/// An agent's running conversations across every ticket of the project (busy elsewhere).
pub fn running_threads(conn: &Connection, workspace: &str, member: Option<&str>) -> Result<Vec<Conversation>> {
    query_all(
        conn,
        "SELECT c.* FROM conversation c JOIN folder_claim f ON f.conversation_id = c.id \
         WHERE c.workspace = ? AND c.member IS ? ORDER BY f.claimed_at",
        params![workspace, member],
        conversation_row,
    )
}

/// One title for the ticket and every thread of it, changed together (FR-034). A user's title
/// settles it (FR-033). Python defaults: user_id None, event_source "board".
pub fn set_ticket_title(
    conn: &Connection,
    ticket_id: &str,
    title: &str,
    source: &str,
    user_id: Option<&str>,
    event_source: &str,
) -> Result<()> {
    let settled: Option<i64> = matches!(source, "user" | "migrated").then_some(1);
    conn.execute(
        "UPDATE ticket SET title = ?, title_source = ?, title_settled = COALESCE(?, title_settled) WHERE id = ?",
        params![title, source, settled, ticket_id],
    )?;
    conn.execute(
        "UPDATE conversation SET title = ?, title_source = ? WHERE ticket_id = ?",
        params![title, if source == "user" { "user" } else { "first_message" }, ticket_id],
    )?;
    if source == "user" {
        add_ticket_event(conn, ticket_id, "renamed", event_source, None, user_id, None, None)?;
    }
    Ok(())
}

/// One recorded reply of the ticket's starting thread (FR-031 to FR-033): a proposal is taken
/// after replies 1 to 3; the title then settles. True when the title changed.
pub fn record_title_reply(conn: &Connection, ticket_id: &str, proposal: Option<&str>) -> Result<bool> {
    let t = require_ticket(conn, ticket_id)?;
    if t.title_settled || t.title_source == "user" || t.title_replies >= 3 {
        return Ok(false);
    }
    let n = t.title_replies + 1;
    conn.execute("UPDATE ticket SET title_replies = ? WHERE id = ?", params![n, ticket_id])?;
    let changed = proposal.is_some_and(|p| p != t.title);
    if let Some(p) = proposal {
        add_ticket_event(conn, ticket_id, "title_proposed", "hook:Stop", None, None, Some(&json!({"reply_n": n})), None)?;
        if changed {
            set_ticket_title(conn, ticket_id, p, "session", None, "board")?;
        }
    }
    if n >= 3 {
        conn.execute("UPDATE ticket SET title_settled = 1 WHERE id = ?", [ticket_id])?;
        add_ticket_event(conn, ticket_id, "title_settled", "hook:Stop", None, None, Some(&json!({"reply_n": n})), None)?;
    }
    Ok(changed)
}

/// open / closed / archived. False when it already was. 013: leaving `open` gives a ticket
/// with no outcome `not_recorded` unless the caller sets one in the same transaction
/// (`outcome_follows`), and ends any current suggestion; reopening clears the outcome.
pub fn set_ticket_state(
    conn: &Connection,
    ticket_id: &str,
    state: &str,
    source: &str,
    user_id: Option<&str>,
    outcome_follows: bool,
    suggestion_taken: bool,
) -> Result<bool> {
    let t = require_ticket(conn, ticket_id)?;
    if t.state == state {
        return Ok(false);
    }
    let allowed = [("open", "closed"), ("closed", "open"), ("closed", "archived"),
                   ("archived", "closed"), ("open", "archived"), ("archived", "open")];
    if !allowed.contains(&(t.state.as_str(), state)) {
        return Err(StoreError::conversation("bad_state", Some(ticket_id)));
    }
    let at = now();
    transaction(conn, || {
        conn.execute(
            "UPDATE ticket SET state = ?, closed_at = CASE WHEN ? = 'open' THEN NULL \
             ELSE COALESCE(closed_at, ?) END WHERE id = ?",
            params![state, state, at, ticket_id],
        )?;
        let kind = match state {
            "open" if t.state == "closed" => "reopened",
            "open" => "unarchived",
            "closed" => "closed",
            _ => "archived",
        };
        add_ticket_event(conn, ticket_id, kind, source, None, user_id, None, Some(&at))?;
        if t.state == "open" {
            dismiss_suggestion(conn, ticket_id, if suggestion_taken { "taken" } else { "closed" }, source, user_id)?;
            end_agent_requests(conn, ticket_id, &at, source, user_id)?; // nothing can join it now
            if t.outcome.is_none() && !outcome_follows {
                conn.execute(
                    "UPDATE ticket SET outcome = 'not_recorded', outcome_source = ?, outcome_at = ? WHERE id = ?",
                    params![outcome_source(source), at, ticket_id],
                )?;
                add_ticket_event(conn, ticket_id, "outcome_set", source, None, user_id,
                                 Some(&json!({"outcome": "not_recorded"})), Some(&at))?;
            }
        } else if state == "open" {
            conn.execute(&format!("UPDATE ticket SET {NO_OUTCOME} WHERE id = ?"), [ticket_id])?;
            add_ticket_event(conn, ticket_id, "outcome_cleared", source, None, user_id,
                             Some(&json!({"outcome": t.outcome})), Some(&at))?;
        }
        Ok(())
    })?;
    Ok(true)
}

// --- 013: how a conversation ended (plan.md "Data") -------------------------------------------

pub const OUTCOMES: &[&str] = &["done", "dropped", "replaced", "inactive", "not_recorded"];
/// what a person (or the Lead) may choose
pub const USER_OUTCOMES: &[&str] = &["done", "dropped", "replaced"];
/// who sets one now ("migrated": before 013)
pub const OUTCOME_SOURCES: &[&str] = &["board", "cli", "rubban"];
pub const OUTCOME_NOTE_MAX: usize = 500;
const NO_OUTCOME: &str = "outcome = NULL, outcome_note = NULL, outcome_ticket = NULL, outcome_days = NULL, \
     outcome_source = NULL, outcome_suggested = 0, outcome_at = NULL";
const NO_SUGGESTION: &str =
    "suggested_outcome = NULL, suggested_note = NULL, suggested_ticket = NULL, suggested_at = NULL";

/// An outcome's source for an event's: the board, Rubban, else the CLI.
fn outcome_source(source: &str) -> &str {
    if OUTCOME_SOURCES.contains(&source) { source } else { "cli" }
}

/// The rules every outcome (set or suggested) meets: `bad_outcome`, `note_too_long`,
/// `replaced_by_invalid`.
pub fn check_outcome(
    conn: &Connection,
    t: &Ticket,
    outcome: &str,
    note: Option<&str>,
    replaced_by: Option<&str>,
    source: &str,
) -> Result<()> {
    let allowed: &[&str] = if source == "rubban" { &["inactive"] } else { USER_OUTCOMES };
    if !allowed.contains(&outcome) {
        return Err(StoreError::conversation("bad_outcome", Some(&t.id)));
    }
    if note.is_some_and(|n| n.chars().count() > OUTCOME_NOTE_MAX) {
        return Err(StoreError::conversation("note_too_long", Some(&t.id)));
    }
    if outcome != "replaced" {
        if replaced_by.is_some() {
            return Err(StoreError::conversation("replaced_by_invalid", Some(&t.id)));
        }
        return Ok(());
    }
    let other = match replaced_by.filter(|r| !r.is_empty()) {
        Some(r) => get_ticket(conn, r)?,
        None => None,
    };
    match other {
        Some(o) if o.id != t.id && o.workspace == t.workspace => Ok(()),
        _ => Err(StoreError::conversation("replaced_by_invalid", Some(&t.id))),
    }
}

/// Set or change how a closed or archived ticket ended (`not_closed` while open). Every change
/// is an `outcome_set` event; the note stays on the row only. An empty note is no note.
#[allow(clippy::too_many_arguments)]
pub fn set_outcome(
    conn: &Connection,
    ticket_id: &str,
    outcome: &str,
    note: Option<&str>,
    replaced_by: Option<&str>,
    days: Option<i64>,
    source: &str,
    user_id: Option<&str>,
    suggested: bool,
) -> Result<()> {
    let t = require_ticket(conn, ticket_id)?;
    if t.state == "open" {
        return Err(StoreError::conversation("not_closed", Some(ticket_id)));
    }
    let note = note.filter(|n| !n.is_empty());
    check_outcome(conn, &t, outcome, note, replaced_by, source)?;
    let days = if outcome == "inactive" { days } else { None };
    let at = now();
    transaction(conn, || {
        conn.execute(
            "UPDATE ticket SET outcome = ?, outcome_note = ?, outcome_ticket = ?, \
             outcome_days = ?, outcome_source = ?, outcome_suggested = ?, outcome_at = ? WHERE id = ?",
            params![outcome, note, replaced_by, days, outcome_source(source), suggested as i64, at, ticket_id],
        )?;
        add_ticket_event(conn, ticket_id, "outcome_set", source, None, user_id,
                         Some(&json!({"outcome": outcome, "outcome_ref": replaced_by, "days": days,
                                      "suggested": suggested})), Some(&at))?;
        Ok(())
    })
}

/// The Lead suggests closing an open ticket (`not_open` otherwise) with an outcome; it replaces
/// any current suggestion and changes nothing else. The event keeps the outcome, never the note.
pub fn suggest_close(
    conn: &Connection,
    ticket_id: &str,
    outcome: &str,
    note: Option<&str>,
    replaced_by: Option<&str>,
) -> Result<()> {
    let t = require_ticket(conn, ticket_id)?;
    if t.state != "open" {
        return Err(StoreError::conversation("not_open", Some(ticket_id)));
    }
    let note = note.filter(|n| !n.is_empty());
    check_outcome(conn, &t, outcome, note, replaced_by, "lead")?;
    let at = now();
    transaction(conn, || {
        dismiss_suggestion(conn, ticket_id, "replaced", "lead", None)?;
        conn.execute(
            "UPDATE ticket SET suggested_outcome = ?, suggested_note = ?, suggested_ticket = ?, \
             suggested_at = ? WHERE id = ?",
            params![outcome, note, replaced_by, at, ticket_id],
        )?;
        add_ticket_event(conn, ticket_id, "close_suggested", "lead", Some(""), None,
                         Some(&json!({"outcome": outcome, "outcome_ref": replaced_by})), Some(&at))?;
        Ok(())
    })
}

/// End the current suggestion, kept in history (`dismissed`, `user_wrote`, `replaced`, `taken`,
/// `closed`). False when there was none.
pub fn dismiss_suggestion(
    conn: &Connection,
    ticket_id: &str,
    reason: &str,
    source: &str,
    user_id: Option<&str>,
) -> Result<bool> {
    let t = require_ticket(conn, ticket_id)?;
    let Some(suggested) = t.suggested_outcome else { return Ok(false) };
    transaction(conn, || {
        conn.execute(&format!("UPDATE ticket SET {NO_SUGGESTION} WHERE id = ?"), [ticket_id])?;
        add_ticket_event(conn, ticket_id, "suggestion_dismissed", source, None, user_id,
                         Some(&json!({"reason": reason, "outcome": suggested})), None)?;
        Ok(())
    })?;
    Ok(true)
}

/// How a ticket ended (None while open) and its auto-close period.
pub fn ticket_outcome(conn: &Connection, ticket_id: &str) -> Result<(Option<String>, Option<i64>)> {
    Ok(query_opt(conn, "SELECT outcome, outcome_days FROM ticket WHERE id = ?", [ticket_id], |r| {
        Ok((r.get(0)?, r.get(1)?))
    })?
    .unwrap_or((None, None)))
}

/// The tickets whose outcome is `replaced` by this one, oldest number first.
pub fn replacing(conn: &Connection, ticket_id: &str) -> Result<Vec<Ticket>> {
    query_all(
        conn,
        "SELECT * FROM ticket WHERE outcome = 'replaced' AND outcome_ticket = ? ORDER BY number",
        [ticket_id],
        ticket_row,
    )
}

/// Clearing a ticket's records (011 FR-041) clears its outcome note and suggested note too.
pub fn clear_ticket_notes(conn: &Connection, ticket_id: &str) -> Result<()> {
    conn.execute("UPDATE ticket SET outcome_note = NULL, suggested_note = NULL WHERE id = ?", [ticket_id])?;
    Ok(())
}

fn auto_close_sql() -> String {
    format!(
        "
SELECT t.id FROM ticket t
WHERE t.workspace = ? AND t.state = 'open'
AND (t.suggested_outcome IS NULL
     OR (t.suggested_outcome = 'replaced' AND t.suggested_ticket IS NULL))
AND julianday(MAX(t.last_activity_at, COALESCE((SELECT MAX(e.at) FROM ticket_event e
    WHERE e.ticket_id = t.id AND e.kind IN ('reopened', 'unarchived')), ''))) < julianday(?)
AND NOT ({UNUSED})
AND NOT EXISTS (SELECT 1 FROM agent_request r WHERE r.ticket_id = t.id AND r.state = 'pending')
AND NOT EXISTS (SELECT 1 FROM conversation c WHERE c.ticket_id = t.id AND (
    c.state = 'running'
    OR EXISTS (SELECT 1 FROM folder_claim fc WHERE fc.conversation_id = c.id)
    OR EXISTS (SELECT 1 FROM launch_conversation lc JOIN launch_record l ON l.id = lc.launch_id
               WHERE lc.conversation_id = c.id AND lc.to_at IS NULL AND l.ended_at IS NULL)))
ORDER BY t.number
"
    )
}

/// The project's open tickets auto-close may close now (013 FR-021): idle for `days` with
/// nothing running, unknown, stale or waiting in them.
pub fn auto_close_candidates(conn: &Connection, workspace: &str, days: i64, at: Option<&str>) -> Result<Vec<String>> {
    let base = at.map(str::to_owned).unwrap_or_else(now);
    let cut = py::minus(&base, chrono::TimeDelta::days(days));
    first_column(conn, &auto_close_sql(), params![workspace, cut])
}

/// a ticket this new may still be starting: never dropped as empty
pub const EMPTY_GRACE_SECONDS: i64 = 60;

fn empty_tickets_sql() -> String {
    format!(
        "
SELECT t.id, t.number FROM ticket t
WHERE t.workspace = ? AND t.last_activity_at < ? AND {UNUSED}
AND NOT EXISTS (SELECT 1 FROM conversation c WHERE c.ticket_id = t.id AND (
    c.state = 'running'
    OR EXISTS (SELECT 1 FROM pin p WHERE p.conversation_id = c.id)
    OR EXISTS (SELECT 1 FROM plan_version v WHERE v.conversation_id = c.id)
    OR EXISTS (SELECT 1 FROM file_version f WHERE f.conversation_id = c.id)
    OR EXISTS (SELECT 1 FROM attachment a WHERE a.conversation_id = c.id)
    OR EXISTS (SELECT 1 FROM folder_claim fc WHERE fc.conversation_id = c.id)
    OR EXISTS (SELECT 1 FROM launch_conversation lc JOIN launch_record l ON l.id = lc.launch_id
               WHERE lc.conversation_id = c.id AND lc.to_at IS NULL AND l.ended_at IS NULL)))
ORDER BY t.number DESC
"
    )
}

/// What a dropped launch leaves behind, child tables first (foreign keys).
pub(crate) const LAUNCH_ROWS: &[&str] = &[
    "observation", "card_view", "composer_entry", "permission_answer", "pending_dialog",
    "agent_request", "usage_sample", "usage_daily", "launch_activation", "launch_conversation",
];
pub(crate) const CONVERSATION_ROWS: &[&str] = &[
    "room_message", "lifecycle_event", "search_doc", "session_lock", "plan_review",
    "usage_sample", "usage_daily", "launch_activation", "launch_conversation",
];

fn texts(v: &[String]) -> Vec<Sql> {
    v.iter().map(|s| Sql::Text(s.clone())).collect()
}

/// Drop every ticket nothing was ever written in, with nothing pinned, attached or captured and
/// no session working in it; its conversations and launches go with it, and when it held the
/// newest number the counter steps back. Returns how many went (Python default grace:
/// EMPTY_GRACE_SECONDS; 0 inside a start's transaction).
pub fn drop_empty_tickets(conn: &Connection, workspace: &str, grace_seconds: i64) -> Result<usize> {
    let cut = super::cutoff(chrono::TimeDelta::seconds(grace_seconds));
    let dropped = transaction(conn, || {
        let dropped: Vec<(String, i64)> =
            query_all(conn, &empty_tickets_sql(), params![workspace, cut], |r| Ok((r.get(0)?, r.get(1)?)))?;
        for (tid, number) in &dropped {
            let convs = first_column(conn, "SELECT id FROM conversation WHERE ticket_id = ?", [tid])?;
            let m = marks(convs.len());
            let mut both = texts(&convs);
            both.extend(texts(&convs));
            let launches = first_column(
                conn,
                &format!(
                    "SELECT DISTINCT launch_id FROM launch_conversation WHERE conversation_id IN ({m}) \
                     AND launch_id NOT IN (SELECT launch_id FROM launch_conversation \
                     WHERE conversation_id NOT IN ({m}))"
                ),
                params_from_iter(both.iter()),
            )?;
            let lm = marks(launches.len());
            let cargs = texts(&convs);
            let largs = texts(&launches);
            conn.execute(
                &format!("UPDATE conversation SET origin_id = NULL WHERE origin_id IN ({m})"),
                params_from_iter(cargs.iter()),
            )?;
            for table in CONVERSATION_ROWS {
                conn.execute(
                    &format!("DELETE FROM {table} WHERE conversation_id IN ({m})"),
                    params_from_iter(cargs.iter()),
                )?;
            }
            // The account's plan reading outlives the launch that last reported it (SET NULL).
            conn.execute(
                &format!("UPDATE plan_usage SET launch_id = NULL WHERE launch_id IN ({lm})"),
                params_from_iter(largs.iter()),
            )?;
            for table in LAUNCH_ROWS {
                conn.execute(
                    &format!("DELETE FROM {table} WHERE launch_id IN ({lm})"),
                    params_from_iter(largs.iter()),
                )?;
            }
            conn.execute(&format!("DELETE FROM launch_record WHERE id IN ({lm})"), params_from_iter(largs.iter()))?;
            conn.execute("DELETE FROM agent_request WHERE ticket_id = ?", [tid])?;
            conn.execute(&format!("DELETE FROM conversation WHERE id IN ({m})"), params_from_iter(cargs.iter()))?;
            conn.execute("DELETE FROM ticket WHERE id = ?", [tid])?; // its roster and events
            conn.execute(
                "UPDATE ticket_counter SET next_number = ? WHERE workspace = ? AND next_number = ?",
                params![number, workspace, number + 1],
            )?;
        }
        Ok(dropped.len())
    })?;
    if dropped > 0 {
        checkpoint_if_idle(conn); // inside a start, its commit's checkpoint does it
    }
    Ok(dropped)
}

pub fn set_lead_may_add(conn: &Connection, ticket_id: &str, value: Option<bool>) -> Result<()> {
    conn.execute("UPDATE ticket SET lead_may_add = ? WHERE id = ?", params![value.map(i64::from), ticket_id])?;
    Ok(())
}

// --- agent requests (011 FR-014): the lead asks, the user decides -----------------------------

fn request_row(r: &Row) -> rusqlite::Result<AgentRequest> {
    Ok(AgentRequest {
        id: r.get("id")?,
        ticket_id: r.get("ticket_id")?,
        agent: r.get("agent")?,
        launch_id: r.get("launch_id")?,
        state: r.get("state")?,
        choice: r.get("choice")?,
        requested_at: r.get("requested_at")?,
        decided_at: r.get("decided_at")?,
        decided_by: r.get("decided_by")?,
    })
}

/// A pending request, or the one already pending for this agent (asking twice is one ask).
pub fn create_agent_request(conn: &Connection, ticket_id: &str, agent: &str, launch_id: &str) -> Result<AgentRequest> {
    if let Some(existing) = query_opt(
        conn,
        "SELECT * FROM agent_request WHERE ticket_id = ? AND agent = ? AND state = 'pending'",
        params![ticket_id, agent],
        request_row,
    )? {
        return Ok(existing);
    }
    let (rid, at) = (new_id(), now());
    conn.execute(
        "INSERT INTO agent_request (id, ticket_id, agent, launch_id, requested_at) VALUES (?, ?, ?, ?, ?)",
        params![rid, ticket_id, agent, launch_id, at],
    )?;
    add_ticket_event(conn, ticket_id, "agent_requested", "lead", Some(agent), None, Some(&json!({"request": rid})), Some(&at))?;
    touch_ticket(conn, ticket_id, Some(&at))?;
    get_agent_request(conn, &rid)?.ok_or(StoreError::Sqlite(rusqlite::Error::QueryReturnedNoRows))
}

pub fn get_agent_request(conn: &Connection, request_id: &str) -> Result<Option<AgentRequest>> {
    query_opt(conn, "SELECT * FROM agent_request WHERE id = ?", [request_id], request_row)
}

/// Approve (with how it starts) or decline a pending request; `request_not_pending` otherwise.
pub fn decide_agent_request(
    conn: &Connection,
    request_id: &str,
    approve: bool,
    choice: Option<&str>,
    user_id: Option<&str>,
    source: &str,
) -> Result<AgentRequest> {
    let at = now();
    let n = conn.execute(
        "UPDATE agent_request SET state = ?, choice = ?, decided_at = ?, decided_by = ? \
         WHERE id = ? AND state = 'pending'",
        params![if approve { "approved" } else { "declined" }, if approve { choice } else { None },
                at, user_id, request_id],
    )?;
    let req = get_agent_request(conn, request_id)?;
    let Some(req) = req.filter(|_| n == 1) else {
        return Err(StoreError::conversation("request_not_pending", Some(request_id)));
    };
    add_ticket_event(conn, &req.ticket_id, if approve { "request_approved" } else { "request_declined" },
                     source, Some(&req.agent), user_id,
                     Some(&json!({"request": request_id, "choice": choice})), Some(&at))?;
    Ok(req)
}

pub fn pending_agent_requests(conn: &Connection, workspace: &str) -> Result<Vec<AgentRequest>> {
    query_all(
        conn,
        "SELECT r.* FROM agent_request r JOIN ticket t ON t.id = r.ticket_id \
         WHERE t.workspace = ? AND r.state = 'pending' ORDER BY r.requested_at",
        [workspace],
        request_row,
    )
}

/// A ticket leaving `open` ends its pending requests: approving one could start nothing.
fn end_agent_requests(conn: &Connection, ticket_id: &str, at: &str, source: &str, user_id: Option<&str>) -> Result<()> {
    let rows: Vec<(String, String)> = query_all(
        conn,
        "UPDATE agent_request SET state = 'expired', decided_at = ? WHERE ticket_id = ? \
         AND state = 'pending' RETURNING id, agent",
        params![at, ticket_id],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?;
    for (id, agent) in rows {
        add_ticket_event(conn, ticket_id, "request_expired", source, Some(&agent), user_id,
                         Some(&json!({"request": id, "reason": "closed"})), Some(at))?;
    }
    Ok(())
}

/// Pending requests older than REQUEST_EXPIRY expire (the lead is told when it asks again).
pub fn expire_agent_requests(conn: &Connection, at: Option<&str>) -> Result<usize> {
    let at = at.map(str::to_owned).unwrap_or_else(now);
    let cut = py::minus(&at, REQUEST_EXPIRY);
    let rows: Vec<(String, String, String)> = query_all(
        conn,
        "UPDATE agent_request SET state = 'expired', decided_at = ? WHERE state = 'pending' \
         AND julianday(requested_at) < julianday(?) RETURNING id, ticket_id, agent",
        params![at, cut],
        |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
    )?;
    for (id, tid, agent) in &rows {
        add_ticket_event(conn, tid, "request_expired", "lead", Some(agent), None, Some(&json!({"request": id})), None)?;
    }
    Ok(rows.len())
}
