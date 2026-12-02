//! 008: usage readings from Claude Code's status line (data-model.md, research U4), and the
//! usage page's batched reads (research U5; never one query per conversation).

use std::collections::HashMap;

use chrono::{DateTime, FixedOffset, Local, NaiveDate, Offset};
use rusqlite::{Connection, Row, params, types::Value as Sql};
use serde::Serialize;
use serde_json::{Map, Value};

use super::{marks, query_all, query_opt, session_conversation, transaction};
use crate::store::db::{Result, StoreError, now, py};

/// usage key (research U3) -> column; the same names in usage_sample, usage_daily, plan_usage.
pub const USAGE_COLUMNS: &[(&str, &str)] = &[
    ("model", "model"), ("effort", "effort"), ("version", "version"), ("cost", "cost_usd"),
    ("lines_added", "lines_added"), ("lines_removed", "lines_removed"),
    ("duration_ms", "duration_ms"), ("context_size", "context_size"),
    ("context_tokens", "context_tokens"), ("context_pct", "context_pct"),
    ("cur_input", "cur_input"), ("cur_output", "cur_output"),
    ("cur_cache_write", "cur_cache_write"), ("cur_cache_read", "cur_cache_read"),
    ("five_pct", "five_pct"), ("five_resets_at", "five_resets_at"), ("week_pct", "week_pct"),
    ("week_resets_at", "week_resets_at"),
];
const CUMULATIVE: &[&str] = &["cost", "lines_added", "lines_removed", "duration_ms"];
const PLAN: &[&str] = &["five_pct", "five_resets_at", "week_pct", "week_resets_at"];

fn column(key: &str) -> &'static str {
    USAGE_COLUMNS.iter().find(|(k, _)| *k == key).map(|(_, c)| *c).unwrap_or("")
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct UsageSample {
    pub session_id: String,
    pub launch_id: String,
    pub conversation_id: Option<String>,
    pub at: String,
    pub model: Option<String>,
    pub effort: Option<String>,
    pub version: Option<String>,
    pub cost_usd: Option<f64>,
    pub lines_added: Option<i64>,
    pub lines_removed: Option<i64>,
    pub duration_ms: Option<i64>,
    pub context_size: Option<i64>,
    pub context_tokens: Option<i64>,
    pub context_pct: Option<i64>,
    pub cur_input: Option<i64>,
    pub cur_output: Option<i64>,
    pub cur_cache_write: Option<i64>,
    pub cur_cache_read: Option<i64>,
    pub five_pct: Option<i64>,
    pub five_resets_at: Option<i64>,
    pub week_pct: Option<i64>,
    pub week_resets_at: Option<i64>,
    pub baseline: bool,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct PlanUsage {
    pub at: String,
    pub launch_id: Option<String>,
    pub five_pct: Option<i64>,
    pub five_resets_at: Option<i64>,
    pub week_pct: Option<i64>,
    pub week_resets_at: Option<i64>,
}

/// A JSON reading value bound as SQLite would store the Python value.
fn sql_of(v: Option<&Value>) -> Sql {
    match v {
        None | Some(Value::Null) => Sql::Null,
        Some(Value::Bool(b)) => Sql::Integer(*b as i64),
        Some(Value::Number(n)) => match n.as_i64() {
            Some(i) => Sql::Integer(i),
            None => Sql::Real(n.as_f64().unwrap_or(0.0)),
        },
        Some(Value::String(s)) => Sql::Text(s.clone()),
        Some(other) => Sql::Text(other.to_string()),
    }
}

#[derive(Debug, Clone, Copy)]
enum Num {
    I(i64),
    F(f64),
}

impl Num {
    fn of_json(v: Option<&Value>) -> Option<Num> {
        let n = v?.as_number()?;
        Some(match n.as_i64() {
            Some(i) => Num::I(i),
            None => Num::F(n.as_f64()?),
        })
    }
    fn of_sql(v: &Sql) -> Option<Num> {
        match v {
            Sql::Integer(i) => Some(Num::I(*i)),
            Sql::Real(f) => Some(Num::F(*f)),
            _ => None,
        }
    }
    fn f(self) -> f64 {
        match self {
            Num::I(i) => i as f64,
            Num::F(f) => f,
        }
    }
    fn sql(self) -> Sql {
        match self {
            Num::I(i) => Sql::Integer(i),
            Num::F(f) => Sql::Real(f),
        }
    }
}

/// What one cumulative counter adds (U5): None when the reading lacks it; 0 for a branch's first
/// value (its baseline); the increase over the previous value; the value itself when it went
/// down (a reset) or when there is no previous value.
fn amount(cur: Option<Num>, prev: Option<Num>, first: bool, baseline: bool) -> Option<Num> {
    let cur = cur?;
    if first && baseline {
        return Some(Num::I(0));
    }
    let Some(prev) = prev.filter(|p| cur.f() >= p.f()) else { return Some(cur) };
    Some(match (cur, prev) {
        (Num::I(c), Num::I(p)) => Num::I(c - p),
        _ => Num::F(((cur.f() - prev.f()) * 1e9).round() / 1e9),
    })
}

/// One validated reading (research U3) of `session_id` on `launch_id`, received `at`, in one
/// transaction: the session's newest sample, the amounts it adds to its daily row (the host's
/// local day of `at`, by model) and the plan windows. `local` is the host's zone (None: the
/// system's). False when the launch is unknown (nothing is written).
pub fn record_usage(
    conn: &Connection,
    launch_id: &str,
    session_id: &str,
    usage: &Map<String, Value>,
    at: &str,
    branch_first: bool,
    local: Option<FixedOffset>,
) -> Result<bool> {
    let Some((workspace, member)): Option<(String, Option<String>)> = query_opt(
        conn,
        "SELECT workspace, member FROM launch_record WHERE id = ?",
        [launch_id],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?
    else {
        return Ok(false);
    };
    // A time ahead of the service's clock is taken as now (review).
    let received = now();
    let mut at = at.to_owned();
    // A time that does not parse is refused (Python's fromisoformat raises): never stored raw.
    let bad_time = || StoreError::Value("bad_time".into());
    let given = py::fromisoformat(&at).ok_or_else(bad_time)?;
    if py::fromisoformat(&received).is_some_and(|r| given > r) {
        at = received;
    }
    let at_dt = py::fromisoformat(&at).ok_or_else(bad_time)?;
    let conversation = session_conversation(conn, launch_id, session_id)?;
    let when = match local {
        Some(tz) => at_dt.with_timezone(&tz),
        None => {
            let l = at_dt.with_timezone(&Local);
            l.with_timezone(&l.offset().fix())
        }
    };
    let day = when.date_naive().format("%Y-%m-%d").to_string();
    let offset_min = i64::from(when.offset().local_minus_utc()).div_euclid(60);
    let values: Vec<Sql> = USAGE_COLUMNS.iter().map(|(k, _)| sql_of(usage.get(*k))).collect();
    let cols: Vec<&str> = USAGE_COLUMNS.iter().map(|(_, c)| *c).collect();
    let cumulative: Vec<&str> = CUMULATIVE.iter().map(|k| column(k)).collect();
    let updates: Vec<String> = cols
        .iter()
        .map(|c| {
            if cumulative.contains(c) {
                format!("{c} = COALESCE(excluded.{c}, usage_sample.{c})")
            } else {
                format!("{c} = excluded.{c}")
            }
        })
        .collect();
    // Column names are this module's own constants; every value is a parameter.
    let sample = format!(
        "INSERT INTO usage_sample (session_id, launch_id, conversation_id, at, baseline, {}) \
         VALUES (?, ?, ?, ?, ?, {}) ON CONFLICT (session_id) DO UPDATE SET \
         launch_id = excluded.launch_id, at = excluded.at, {}, \
         conversation_id = COALESCE(excluded.conversation_id, usage_sample.conversation_id)",
        cols.join(", "),
        marks(cols.len()).replace(',', ", "),
        updates.join(", ")
    );
    let has = |k: &str| usage.get(k).is_some_and(|v| !v.is_null());
    transaction(conn, || {
        let prev: Option<(String, i64, [Sql; 4])> = query_opt(
            conn,
            "SELECT at, baseline, cost_usd, lines_added, lines_removed, duration_ms \
             FROM usage_sample WHERE session_id = ?",
            [session_id],
            |r| Ok((r.get(0)?, r.get(1)?, [r.get(2)?, r.get(3)?, r.get(4)?, r.get(5)?])),
        )?;
        let late = prev.as_ref().is_some_and(|p| {
            matches!((py::fromisoformat(&p.0), py::fromisoformat(&at)), (Some(a), Some(b)) if a > b)
        });
        if !late {
            let mut args: Vec<Sql> = vec![
                Sql::Text(session_id.into()),
                Sql::Text(launch_id.into()),
                conversation.clone().map(Sql::Text).unwrap_or(Sql::Null),
                Sql::Text(at.clone()),
                Sql::Integer((branch_first && prev.is_none()) as i64),
            ];
            args.extend(values.iter().cloned());
            conn.execute(&sample, rusqlite::params_from_iter(args.iter()))?;
        }
        if !late && CUMULATIVE.iter().any(|k| has(k)) {
            // The baseline is per counter: a branch's first value of each counter.
            let branch = prev.as_ref().map(|p| p.1 != 0).unwrap_or(branch_first);
            let amounts: Vec<Option<Num>> = CUMULATIVE
                .iter()
                .enumerate()
                .map(|(i, k)| {
                    let before = prev.as_ref().and_then(|p| Num::of_sql(&p.2[i]));
                    amount(Num::of_json(usage.get(*k)), before, before.is_none(), branch)
                })
                .collect();
            let add: Vec<String> = cumulative
                .iter()
                .map(|c| {
                    format!(
                        "{c} = CASE WHEN excluded.{c} IS NULL THEN usage_daily.{c} \
                         ELSE COALESCE(usage_daily.{c}, 0) + excluded.{c} END"
                    )
                })
                .collect();
            let model = match usage.get("model") {
                Some(Value::String(s)) if !s.is_empty() => s.clone(),
                _ => String::new(),
            };
            let mut args: Vec<Sql> = vec![
                Sql::Text(session_id.into()),
                Sql::Text(day.clone()),
                Sql::Text(model),
                Sql::Integer(offset_min),
                conversation.clone().map(Sql::Text).unwrap_or(Sql::Null),
                Sql::Text(launch_id.into()),
                Sql::Text(workspace.clone()),
                member.clone().map(Sql::Text).unwrap_or(Sql::Null),
                Sql::Text(at.clone()),
            ];
            args.extend(amounts.iter().map(|a| a.map(Num::sql).unwrap_or(Sql::Null)));
            conn.execute(
                &format!(
                    "INSERT INTO usage_daily (session_id, day, model, utc_offset_min, conversation_id, \
                     launch_id, workspace, member, at, cost_usd, lines_added, lines_removed, \
                     duration_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) \
                     ON CONFLICT (session_id, day, model) DO UPDATE SET \
                     utc_offset_min = excluded.utc_offset_min, launch_id = excluded.launch_id, \
                     conversation_id = \
                     COALESCE(excluded.conversation_id, usage_daily.conversation_id), \
                     at = excluded.at, {}",
                    add.join(", ")
                ),
                rusqlite::params_from_iter(args.iter()),
            )?;
        }
        if PLAN.iter().any(|k| has(k)) {
            // A window Claude Code no longer reports has passed its reset (docs): it goes.
            let mut args: Vec<Sql> = vec![Sql::Text(at.clone()), Sql::Text(launch_id.into())];
            args.extend(PLAN.iter().map(|k| sql_of(usage.get(*k))));
            conn.execute(
                "INSERT INTO plan_usage (id, at, launch_id, five_pct, five_resets_at, week_pct, \
                 week_resets_at) VALUES (1, ?, ?, ?, ?, ?, ?) ON CONFLICT (id) DO UPDATE SET \
                 at = excluded.at, launch_id = excluded.launch_id, \
                 five_pct = excluded.five_pct, five_resets_at = excluded.five_resets_at, \
                 week_pct = excluded.week_pct, week_resets_at = excluded.week_resets_at \
                 WHERE excluded.at >= plan_usage.at",
                rusqlite::params_from_iter(args.iter()),
            )?;
        }
        Ok(())
    })?;
    Ok(true)
}

pub(crate) fn usage_sample_row(r: &Row) -> rusqlite::Result<UsageSample> {
    Ok(UsageSample {
        session_id: r.get("session_id")?,
        launch_id: r.get("launch_id")?,
        conversation_id: r.get("conversation_id")?,
        at: r.get("at")?,
        model: r.get("model")?,
        effort: r.get("effort")?,
        version: r.get("version")?,
        cost_usd: r.get("cost_usd")?,
        lines_added: r.get("lines_added")?,
        lines_removed: r.get("lines_removed")?,
        duration_ms: r.get("duration_ms")?,
        context_size: r.get("context_size")?,
        context_tokens: r.get("context_tokens")?,
        context_pct: r.get("context_pct")?,
        cur_input: r.get("cur_input")?,
        cur_output: r.get("cur_output")?,
        cur_cache_write: r.get("cur_cache_write")?,
        cur_cache_read: r.get("cur_cache_read")?,
        five_pct: r.get("five_pct")?,
        five_resets_at: r.get("five_resets_at")?,
        week_pct: r.get("week_pct")?,
        week_resets_at: r.get("week_resets_at")?,
        baseline: r.get::<_, i64>("baseline")? != 0,
    })
}

/// The newest reading of one Claude session, if any.
pub fn usage_for_session(conn: &Connection, session_id: &str) -> Result<Option<UsageSample>> {
    query_opt(conn, "SELECT * FROM usage_sample WHERE session_id = ?", [session_id], usage_sample_row)
}

/// The newest plan windows seen from any session (account-wide), if any.
pub fn plan_usage(conn: &Connection) -> Result<Option<PlanUsage>> {
    query_opt(conn, "SELECT * FROM plan_usage WHERE id = 1", [], |r| {
        Ok(PlanUsage {
            at: r.get("at")?,
            launch_id: r.get("launch_id")?,
            five_pct: r.get("five_pct")?,
            five_resets_at: r.get("five_resets_at")?,
            week_pct: r.get("week_pct")?,
            week_resets_at: r.get("week_resets_at")?,
        })
    })
}

const CONVERSATION_SESSIONS: &str = "SELECT claude_session_id FROM launch_conversation \
     WHERE conversation_id = ? AND claude_session_id != ''";

/// A conversation's usage rows go with its record (research U4, C5), also those of its sessions
/// recorded before they were bound. The plan windows stay; only their link to its launches goes.
pub fn clear_usage(conn: &Connection, conversation_id: &str) -> Result<usize> {
    transaction(conn, || {
        let mut removed = 0;
        for table in ["usage_sample", "usage_daily"] {
            removed += conn.execute(
                &format!(
                    "DELETE FROM {table} WHERE conversation_id = ? OR session_id IN ({CONVERSATION_SESSIONS})"
                ),
                params![conversation_id, conversation_id],
            )?;
        }
        conn.execute(
            "UPDATE plan_usage SET launch_id = NULL WHERE launch_id IN \
             (SELECT launch_id FROM launch_conversation WHERE conversation_id = ?)",
            [conversation_id],
        )?;
        Ok(removed)
    })
}

/// Retention for a conversation's daily amounts, by age only. Its samples stay (U9).
pub fn prune_usage(conn: &Connection, conversation_id: &str, max_age_days: i64) -> Result<usize> {
    let cut = super::cutoff(chrono::TimeDelta::days(max_age_days));
    Ok(conn.execute(
        "DELETE FROM usage_daily WHERE conversation_id = ? AND julianday(at) < julianday(?)",
        params![conversation_id, cut],
    )?)
}

/// The same age limit for a project's daily amounts no conversation was bound to.
pub fn prune_unbound_usage(conn: &Connection, workspace: &str, max_age_days: i64) -> Result<usize> {
    let cut = super::cutoff(chrono::TimeDelta::days(max_age_days));
    Ok(conn.execute(
        "DELETE FROM usage_daily WHERE conversation_id IS NULL AND workspace = ? \
         AND julianday(at) < julianday(?)",
        params![workspace, cut],
    )?)
}

/// Every project with usage rows.
pub fn usage_workspaces(conn: &Connection) -> Result<Vec<String>> {
    super::first_column(conn, "SELECT DISTINCT workspace FROM usage_daily", [])
}

/// One `usage_daily_rows` row: a day's amounts with its conversation's title.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct UsageDailyRow {
    pub day: String,
    pub model: String,
    pub workspace: String,
    pub member: Option<String>,
    pub conversation_id: Option<String>,
    pub cost_usd: Option<f64>,
    pub lines_added: Option<i64>,
    pub lines_removed: Option<i64>,
    pub duration_ms: Option<i64>,
    pub title: Option<String>,
}

fn text_params<S: AsRef<str>>(values: &[S]) -> Vec<Sql> {
    values.iter().map(|v| Sql::Text(v.as_ref().to_owned())).collect()
}

/// The daily amounts of these projects from `since` (None: all), of one member when given.
pub fn usage_daily_rows<S: AsRef<str>>(
    conn: &Connection,
    workspaces: &[S],
    since: Option<NaiveDate>,
    member: Option<&str>,
) -> Result<Vec<UsageDailyRow>> {
    if workspaces.is_empty() {
        return Ok(vec![]);
    }
    let mut wh = vec![format!("d.workspace IN ({})", marks(workspaces.len()))];
    let mut args = text_params(workspaces);
    if let Some(s) = since {
        wh.push("d.day >= ?".into());
        args.push(Sql::Text(s.format("%Y-%m-%d").to_string()));
    }
    if let Some(m) = member {
        wh.push("d.member = ?".into());
        args.push(Sql::Text(m.into()));
    }
    query_all(
        conn,
        &format!(
            "SELECT d.day, d.model, d.workspace, d.member, d.conversation_id, d.cost_usd, \
             d.lines_added, d.lines_removed, d.duration_ms, c.title FROM usage_daily d \
             LEFT JOIN conversation c ON c.id = d.conversation_id WHERE {}",
            wh.join(" AND ")
        ),
        rusqlite::params_from_iter(args.iter()),
        |r| {
            Ok(UsageDailyRow {
                day: r.get(0)?,
                model: r.get(1)?,
                workspace: r.get(2)?,
                member: r.get(3)?,
                conversation_id: r.get(4)?,
                cost_usd: r.get(5)?,
                lines_added: r.get(6)?,
                lines_removed: r.get(7)?,
                duration_ms: r.get(8)?,
                title: r.get(9)?,
            })
        },
    )
}

/// The newest kept reading of each conversation of these projects, of one model when given.
pub fn latest_conversation_samples<S: AsRef<str>>(
    conn: &Connection,
    workspaces: &[S],
    member: Option<&str>,
    model: Option<&str>,
) -> Result<HashMap<String, UsageSample>> {
    if workspaces.is_empty() {
        return Ok(HashMap::new());
    }
    let mut wh = vec![format!("c.workspace IN ({})", marks(workspaces.len()))];
    let mut args = text_params(workspaces);
    if let Some(m) = member {
        wh.push("c.member = ?".into());
        args.push(Sql::Text(m.into()));
    }
    if let Some(m) = model {
        wh.push("s.model = ?".into());
        args.push(Sql::Text(m.into()));
    }
    let rows = query_all(
        conn,
        &format!(
            "SELECT * FROM (SELECT s.*, ROW_NUMBER() OVER (PARTITION BY s.conversation_id \
             ORDER BY julianday(s.at) DESC, s.session_id) AS pick FROM usage_sample s \
             JOIN conversation c ON c.id = s.conversation_id WHERE {}) WHERE pick = 1",
            wh.join(" AND ")
        ),
        rusqlite::params_from_iter(args.iter()),
        usage_sample_row,
    )?;
    Ok(rows.into_iter().map(|s| (s.conversation_id.clone().unwrap_or_default(), s)).collect())
}

/// Turns Rubban saw per conversation of these projects: its Stop observations since `since`,
/// selected as its timeline selects them. Times are compared as instants.
pub fn stop_counts<S: AsRef<str>>(
    conn: &Connection,
    workspaces: &[S],
    member: Option<&str>,
    since: Option<DateTime<FixedOffset>>,
) -> Result<HashMap<String, i64>> {
    if workspaces.is_empty() {
        return Ok(HashMap::new());
    }
    let mut wh = vec![format!("c.workspace IN ({})", marks(workspaces.len()))];
    let mut args = text_params(workspaces);
    if let Some(m) = member {
        wh.push("c.member = ?".into());
        args.push(Sql::Text(m.into()));
    }
    if let Some(s) = since {
        wh.push("julianday(o.received_at) >= julianday(?)".into());
        args.push(Sql::Text(py::isoformat(&s)));
    }
    let rows = query_all(
        conn,
        &format!(
            "SELECT lc.conversation_id AS cid, COUNT(DISTINCT o.received_at) AS n \
             FROM conversation c JOIN launch_conversation lc ON lc.conversation_id = c.id \
             JOIN observation o ON o.launch_id = lc.launch_id AND o.source = 'hook:Stop' \
             AND (o.claude_session_id = lc.claude_session_id OR (o.claude_session_id IS NULL \
             AND o.received_at >= lc.from_at AND (lc.to_at IS NULL OR o.received_at <= lc.to_at))) \
             WHERE {} GROUP BY lc.conversation_id",
            wh.join(" AND ")
        ),
        rusqlite::params_from_iter(args.iter()),
        |r| Ok((r.get::<_, String>(0)?, r.get::<_, i64>(1)?)),
    )?;
    Ok(rows.into_iter().collect())
}

/// (id, title) of each conversation of these projects a launch worked in since `since`.
pub fn active_conversations<S: AsRef<str>>(
    conn: &Connection,
    workspaces: &[S],
    member: Option<&str>,
    since: Option<DateTime<FixedOffset>>,
) -> Result<Vec<(String, Option<String>)>> {
    if workspaces.is_empty() {
        return Ok(vec![]);
    }
    let mut wh = vec![format!("c.workspace IN ({})", marks(workspaces.len()))];
    let mut args = text_params(workspaces);
    if let Some(m) = member {
        wh.push("c.member = ?".into());
        args.push(Sql::Text(m.into()));
    }
    if let Some(s) = since {
        wh.push("(lc.to_at IS NULL OR julianday(lc.to_at) >= julianday(?))".into());
        args.push(Sql::Text(py::isoformat(&s)));
    }
    query_all(
        conn,
        &format!(
            "SELECT DISTINCT c.id, c.title FROM conversation c JOIN launch_conversation lc \
             ON lc.conversation_id = c.id WHERE {}",
            wh.join(" AND ")
        ),
        rusqlite::params_from_iter(args.iter()),
        |r| Ok((r.get(0)?, r.get(1)?)),
    )
}
