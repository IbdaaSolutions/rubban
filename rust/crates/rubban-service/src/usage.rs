//! owner: service-projects agent
//!
//! Port of service/usage.py: usage figures from Claude Code's status line (008): card fields,
//! the plan windows and the usage page's sums (research U4-U6, U8a). Every figure is Claude
//! Code's own; a figure it did not report is null, never 0, and each names its source and age
//! (Constitution V). Nothing here reads a transcript, runs git or reaches the network.

use std::collections::{HashMap, HashSet};
use std::hash::Hash;

use chrono::{DateTime, Duration, FixedOffset, Local, NaiveDate, TimeZone, Utc};
use rusqlite::Connection;
use serde_json::{Value, json};

use rubban_core::state::{Card, Lane, Obs};
use rubban_core::store::db::{Result, py};
use rubban_core::store::repo;

pub const SOURCE: &str = "statusline";
/// turns are the Stop observations Rubban saw (spec US5)
pub const TURNS_SOURCE: &str = "rubban";
const PLAN_MAX_AGE_H: i64 = 6;
const STALE_BEHIND_S: i64 = 60;
const STALE_WORKING_M: i64 = 30;
/// a plan window at this used percentage is what rate-limits (U6)
pub const FULL: i64 = 100;
/// the headline compares the last 7 days with the 7 before
pub const HEADLINE_DAYS: i64 = 14;

/// `launch_record.statusline` -> the card's `usage_missing` when there is no sample (U6).
pub fn missing(statusline: Option<&str>) -> &'static str {
    match statusline {
        None => "started_before",
        Some("too_old") => "too_old",
        Some("owner_off") => "owner_off",
        Some("owner_unsupported") => "owner_unsupported",
        Some("managed") => "managed",
        Some(_) => "not_reported",
    }
}

/// `RANGES`: the page's ranges and their days (None: all).
pub fn range_days(range: &str) -> Option<Option<i64>> {
    match range {
        "7d" => Some(Some(7)),
        "30d" => Some(Some(30)),
        "all" => Some(None),
        _ => None,
    }
}

fn at(value: &str) -> Option<DateTime<FixedOffset>> {
    py::fromisoformat(value)
}

fn age(at: DateTime<FixedOffset>, now: DateTime<FixedOffset>) -> i64 {
    (now - at).num_seconds().max(0)
}

fn iso_epoch(sec: Option<i64>) -> Option<String> {
    sec.and_then(|s| Utc.timestamp_opt(s, 0).single()).map(|d| py::isoformat(&d.fixed_offset()))
}

// --- the card ------------------------------------------------------------------------------------

/// The newest reading of the card's current Claude session; before that session is known, the
/// launch's newest reading.
pub fn card_sample(conn: &Connection, launch: &repo::Launch) -> Result<Option<repo::UsageSample>> {
    if let Some((_, Some(session))) = repo::current_session(conn, &launch.id)?
        && !session.is_empty()
    {
        return repo::usage_for_session(conn, &session);
    }
    let row: Option<String> = conn
        .query_row(
            "SELECT session_id FROM usage_sample WHERE launch_id = ? ORDER BY at DESC LIMIT 1",
            [&launch.id],
            |r| r.get(0),
        )
        .map(Some)
        .or_else(|e| if matches!(e, rusqlite::Error::QueryReturnedNoRows) { Ok(None) } else { Err(e) })?;
    match row {
        Some(s) => repo::usage_for_session(conn, &s),
        None => Ok(None),
    }
}

/// U8a: a hook newer than the sample by over a minute means the line stopped reporting; a
/// Working session's sample over 30 minutes old is not believed current.
pub fn stale(sample_at: DateTime<FixedOffset>, card: &Card, obs: &[Obs], now: DateTime<FixedOffset>) -> bool {
    if let Some(latest) = obs.iter().filter(|o| o.source.starts_with("hook:")).map(|o| o.at).max()
        && latest - sample_at > Duration::seconds(STALE_BEHIND_S)
    {
        return true;
    }
    card.lane == Lane::Working && now - sample_at > Duration::minutes(STALE_WORKING_M)
}

fn full_reset(windows: &[(Option<i64>, Option<i64>)], now: DateTime<FixedOffset>) -> Option<String> {
    let ahead = windows
        .iter()
        .filter_map(|(pct, r)| match (pct, r) {
            (Some(p), Some(r)) if *p >= FULL && *r > now.timestamp() => Some(*r),
            _ => None,
        })
        .max();
    ahead.and_then(|r| iso_epoch(Some(r)))
}

/// When a Rate-limited session can go on (FR-006, U6): its own reading's plan windows, else the
/// account's newest reading when at most 6 h old; only a full window still ahead.
pub fn rate_limit_reset(
    sample: Option<&repo::UsageSample>,
    plan: Option<&repo::PlanUsage>,
    now: DateTime<FixedOffset>,
) -> Option<String> {
    let windows = match (sample, plan) {
        (Some(s), _) if s.five_pct.is_some() || s.week_pct.is_some() => {
            vec![(s.five_pct, s.five_resets_at), (s.week_pct, s.week_resets_at)]
        }
        (_, Some(p)) if at(&p.at).is_some_and(|a| now - a <= Duration::hours(PLAN_MAX_AGE_H)) => {
            vec![(p.five_pct, p.five_resets_at), (p.week_pct, p.week_resets_at)]
        }
        _ => return None,
    };
    full_reset(&windows, now)
}

/// The Rate-limited signal (005 R4): a turn that failed with `rate_limit`.
pub fn rate_limited(card: &Card) -> bool {
    card.error && card.reason.as_deref() == Some("rate_limit")
}

/// The card's 008 fields. `usage` is null with the reason in `usage_missing`; `cost_usd` is
/// null unless the project shows cost.
pub fn card_fields(
    conn: &Connection,
    launch: &repo::Launch,
    card: &Card,
    obs: &[Obs],
    now: DateTime<FixedOffset>,
    show_cost: bool,
) -> Result<Value> {
    let sample = card_sample(conn, launch)?;
    let usage = sample.as_ref().and_then(|s| {
        let a = at(&s.at)?;
        Some(json!({
            "at": s.at, "age_seconds": age(a, now), "stale": stale(a, card, obs, now),
            "source": SOURCE, "model": s.model, "effort": s.effort,
            "context_pct": s.context_pct, "context_tokens": s.context_tokens,
            "context_size": s.context_size, "lines_added": s.lines_added,
            "lines_removed": s.lines_removed,
            "cost_usd": if show_cost { json!(s.cost_usd) } else { Value::Null },
        }))
    });
    let reset = if rate_limited(card) { rate_limit_reset(sample.as_ref(), repo::plan_usage(conn)?.as_ref(), now) } else { None };
    let missing_why = if usage.is_some() { Value::Null } else { json!(missing(launch.statusline.as_deref())) };
    Ok(json!({
        "usage": usage,
        "usage_missing": missing_why,
        "rate_limit_resets_at": reset,
        "effort": sample.as_ref().and_then(|s| s.effort.clone()),
        "cost_shown": show_cost,
    }))
}

/// `rate_limit_resets_at` alone, for summaries (as on the card).
pub fn session_reset(conn: &Connection, launch: &repo::Launch, card: &Card) -> Result<Option<String>> {
    if !rate_limited(card) {
        return Ok(None);
    }
    let now = Utc::now().fixed_offset();
    Ok(rate_limit_reset(card_sample(conn, launch)?.as_ref(), repo::plan_usage(conn)?.as_ref(), now))
}

// --- the plan windows ----------------------------------------------------------------------------

/// The account's plan windows from the newest reading (US4), or null when none is newer than 6 h.
pub fn plan_json(conn: &Connection, now: Option<DateTime<FixedOffset>>) -> Result<Value> {
    let now = now.unwrap_or_else(|| Utc::now().fixed_offset());
    let Some(plan) = repo::plan_usage(conn)? else { return Ok(Value::Null) };
    let Some(plan_at) = at(&plan.at) else { return Ok(Value::Null) };
    if now - plan_at > Duration::hours(PLAN_MAX_AGE_H) {
        return Ok(Value::Null);
    }
    let window = |pct: Option<i64>, resets: Option<i64>| match pct {
        None => Value::Null,
        Some(p) => json!({"pct": p, "resets_at": iso_epoch(resets), "source": SOURCE}),
    };
    Ok(json!({
        "five": window(plan.five_pct, plan.five_resets_at),
        "week": window(plan.week_pct, plan.week_resets_at),
        "at": plan.at,
        "age_seconds": age(plan_at, now),
    }))
}

/// What makes a plan message new (its age alone does not).
pub fn plan_signature(plan: &Value) -> String {
    if plan.is_null() {
        return "null".into();
    }
    json!([plan["five"], plan["week"], plan["at"]]).to_string()
}

// --- the usage page (U5) -------------------------------------------------------------------------

fn plus_i(total: Option<i64>, value: Option<i64>) -> Option<i64> {
    match (total, value) {
        (t, None) => t,
        (None, v) => v,
        (Some(t), Some(v)) => Some(t + v),
    }
}

fn plus_f(total: Option<f64>, value: Option<f64>) -> Option<f64> {
    match (total, value) {
        (t, None) => t,
        (None, v) => v,
        (Some(t), Some(v)) => Some(t + v),
    }
}

/// A sum that stays null until some reading reported a value (never $0 or 0 lines for none).
#[derive(Debug, Default, Clone)]
struct Sum {
    cost: Option<f64>,
    lines_added: Option<i64>,
    lines_removed: Option<i64>,
    active_ms: Option<i64>,
    conversations: HashSet<String>,
}

impl Sum {
    fn add(&mut self, r: &repo::UsageDailyRow, cost: Option<f64>) {
        self.cost = plus_f(self.cost, cost);
        self.lines_added = plus_i(self.lines_added, r.lines_added);
        self.lines_removed = plus_i(self.lines_removed, r.lines_removed);
        self.active_ms = plus_i(self.active_ms, r.duration_ms);
        if let Some(c) = &r.conversation_id
            && !c.is_empty()
        {
            self.conversations.insert(c.clone());
        }
    }
    fn lines(&self) -> Option<i64> {
        plus_i(self.lines_added, self.lines_removed)
    }
}

/// Sums by key in first-seen order (Python's defaultdict).
struct Sums<K> {
    order: Vec<K>,
    sums: HashMap<K, Sum>,
}

impl<K: Hash + Eq + Clone> Sums<K> {
    fn new() -> Self {
        Sums { order: vec![], sums: HashMap::new() }
    }
    fn get(&mut self, k: &K) -> &mut Sum {
        if !self.sums.contains_key(k) {
            self.order.push(k.clone());
        }
        self.sums.entry(k.clone()).or_default()
    }
    fn items(&self) -> Vec<(K, &Sum)> {
        self.order.iter().map(|k| (k.clone(), &self.sums[k])).collect()
    }
}

fn round_to(v: f64, places: i32) -> f64 {
    let m = 10f64.powi(places);
    (v * m).round_ties_even() / m
}

fn money(value: Option<f64>, shown: bool) -> Option<f64> {
    if shown { value.map(|v| round_to(v, 6)) } else { None }
}

/// The change against the week before, in whole percent; null when that week was zero or either
/// has nothing reported.
fn change(now: Option<f64>, before: Option<f64>) -> Option<i64> {
    match (now, before) {
        (Some(n), Some(b)) if b != 0.0 => Some(((n - b) / b * 100.0).round_ties_even() as i64),
        _ => None,
    }
}

/// What the page asks for: readable projects (filtered by space and project), which show cost,
/// and the optional member, model and title filters.
#[derive(Debug, Clone, Default)]
pub struct Scope {
    pub projects: Vec<String>,
    pub show_cost: HashMap<String, bool>,
    pub member: Option<String>,
    pub model: Option<String>,
    pub q: Option<String>,
}

/// The instant the host's local `day` began.
fn local_start(day: NaiveDate) -> Option<DateTime<FixedOffset>> {
    let midnight = day.and_hms_opt(0, 0, 0)?;
    // Where the clocks skip midnight (a DST gap), the day begins at the first instant after it.
    (0..=24 * 4)
        .find_map(|quarter| Local.from_local_datetime(&(midnight + chrono::Duration::minutes(15 * quarter))).earliest())
        .map(|d| d.fixed_offset())
}

fn day_of(r: &repo::UsageDailyRow) -> Option<NaiveDate> {
    NaiveDate::parse_from_str(&r.day, "%Y-%m-%d").ok()
}

/// GET /api/v1/usage: sums of the daily amounts (U5, U9). Days are sample-attributed. No token
/// totals (U1). A cost Claude Code did not report is null. `today`: the host's local date.
pub fn report(conn: &Connection, scope: &Scope, range: &str, today: Option<NaiveDate>) -> Result<Value> {
    let today = today.unwrap_or_else(|| Local::now().date_naive());
    let days_back = range_days(range).flatten();
    let mut start = days_back.map(|d| today - Duration::days(d - 1));
    let last7_from = today - Duration::days(6);
    let prev7_from = today - Duration::days(HEADLINE_DAYS - 1);
    let floor = start.map(|s| s.min(prev7_from));
    let rows = repo::usage_daily_rows(conn, &scope.projects, floor, scope.member.as_deref())?;
    let needle = scope.q.as_ref().map(|q| q.to_lowercase());
    let wanted = |r: &repo::UsageDailyRow, with_model: bool| -> bool {
        if with_model && scope.model.as_ref().is_some_and(|m| *m != r.model) {
            return false;
        }
        match &needle {
            None => true,
            Some(n) => r.title.as_ref().is_some_and(|t| t.to_lowercase().contains(n.as_str())),
        }
    };
    let picked: Vec<&repo::UsageDailyRow> = rows.iter().filter(|r| wanted(r, true)).collect();
    if start.is_none() {
        start = picked.iter().filter_map(|r| day_of(r)).min();
    }
    let in_range: Vec<&repo::UsageDailyRow> =
        picked.iter().copied().filter(|r| start.is_some_and(|s| day_of(r).is_some_and(|d| d >= s))).collect();
    // A conversation with readings in range has usage, whatever the model filter (review).
    let has_usage: HashSet<String> = rows
        .iter()
        .filter(|r| {
            r.conversation_id.as_ref().is_some_and(|c| !c.is_empty())
                && wanted(r, false)
                && (days_back.is_none() || start.is_some_and(|s| day_of(r).is_some_and(|d| d >= s)))
        })
        .filter_map(|r| r.conversation_id.clone())
        .collect();
    let shown: HashSet<&String> = scope.projects.iter().filter(|p| scope.show_cost.get(*p).copied().unwrap_or(false)).collect();
    let cost_shown = !shown.is_empty();
    let costed = |r: &repo::UsageDailyRow| if shown.contains(&r.workspace) { r.cost_usd } else { None };

    let (mut last_cost, mut prev_cost): (Option<f64>, Option<f64>) = (None, None);
    let (mut last_lines, mut prev_lines): (Option<i64>, Option<i64>) = (None, None);
    for r in &picked {
        let Some(d) = day_of(r) else { continue };
        let lines = |t: Option<i64>| plus_i(plus_i(t, r.lines_added), r.lines_removed);
        if last7_from <= d && d <= today {
            last_cost = plus_f(last_cost, costed(r));
            last_lines = lines(last_lines);
        } else if prev7_from <= d && d < last7_from {
            prev_cost = plus_f(prev_cost, costed(r));
            prev_lines = lines(prev_lines);
        }
    }

    let mut by_day: Sums<String> = Sums::new();
    let mut by_model: Sums<String> = Sums::new();
    let mut by_project: Sums<String> = Sums::new();
    let mut by_member: Sums<(String, Option<String>)> = Sums::new();
    let mut by_conv: Sums<String> = Sums::new();
    let mut total = Sum::default();
    let mut last_day: HashMap<String, String> = HashMap::new();
    let mut conv_rows: HashMap<String, &repo::UsageDailyRow> = HashMap::new();
    for r in &in_range {
        let cost = costed(r);
        by_day.get(&r.day).add(r, cost);
        by_model.get(&r.model).add(r, cost);
        by_project.get(&r.workspace).add(r, cost);
        by_member.get(&(r.workspace.clone(), r.member.clone())).add(r, cost);
        total.add(r, cost);
        if let Some(cid) = &r.conversation_id {
            by_conv.get(cid).add(r, cost);
            let d = last_day.entry(cid.clone()).or_default();
            if r.day > *d {
                *d = r.day.clone();
            }
            conv_rows.insert(cid.clone(), r);
        }
    }

    // The latest calls of the filtered model only: none kept for it is null (review).
    let latest: HashMap<String, repo::UsageSample> =
        repo::latest_conversation_samples(conn, &scope.projects, scope.member.as_deref(), scope.model.as_deref())?
            .into_iter()
            .filter(|(cid, _)| by_conv.sums.contains_key(cid))
            .collect();
    let reads: i64 = latest.values().map(|s| s.cur_cache_read.unwrap_or(0)).sum();
    let calls: i64 = latest
        .values()
        .map(|s| s.cur_input.unwrap_or(0) + s.cur_cache_read.unwrap_or(0) + s.cur_cache_write.unwrap_or(0))
        .sum();
    // "all" has no lower bound: its start is only the earliest reading's day.
    let since = if days_back.is_some() { start.and_then(local_start) } else { None };
    let turns = repo::stop_counts(conn, &scope.projects, scope.member.as_deref(), since)?;
    let mut conversations: Vec<Value> = vec![];
    for (cid, total_c) in by_conv.items() {
        let r = conv_rows[&cid];
        let s = latest.get(&cid);
        let model = match s {
            Some(s) => s.model.clone(),
            None if scope.model.is_none() => Some(r.model.clone()).filter(|m| !m.is_empty()),
            None => None,
        };
        conversations.push(json!({
            "id": cid, "title": r.title.clone().unwrap_or_default(), "project": r.workspace,
            "member": r.member, "model": model,
            "cost": money(total_c.cost, shown.contains(&r.workspace)),
            "lines_added": total_c.lines_added, "lines_removed": total_c.lines_removed,
            "context_tokens": s.and_then(|s| s.context_tokens),
            "turns": turns.get(&cid).copied().unwrap_or(0), "last_day": last_day[&cid],
        }));
    }
    let key = |c: &Value| (c["last_day"].as_str().unwrap_or_default().to_string(), c["cost"].as_f64().unwrap_or(0.0));
    conversations.sort_by(|a, b| {
        let (ka, kb) = (key(a), key(b));
        kb.0.cmp(&ka.0).then(kb.1.partial_cmp(&ka.1).unwrap_or(std::cmp::Ordering::Equal))
    });

    let mut days: Vec<(String, &Sum)> = by_day.items();
    days.sort_by(|a, b| a.0.cmp(&b.0));
    let mut models: Vec<(String, &Sum)> = by_model.items();
    models.sort_by_key(|(_, s)| -(s.active_ms.unwrap_or(0)));
    let mut projects: Vec<(String, &Sum)> = by_project.items();
    projects.sort_by(|a, b| a.0.cmp(&b.0));
    let mut members: Vec<((String, Option<String>), &Sum)> = by_member.items();
    members.sort_by(|a, b| (&a.0.0, a.0.1.as_deref().unwrap_or("")).cmp(&(&b.0.0, b.0.1.as_deref().unwrap_or(""))));

    let without = without_usage(conn, scope, since, &has_usage, needle.as_deref())?;
    Ok(json!({
        "range": range,
        "from": start.map(|s| s.format("%Y-%m-%d").to_string()),
        "to": today.format("%Y-%m-%d").to_string(),
        "cost_shown": cost_shown,
        "source": SOURCE,
        "turns_source": TURNS_SOURCE,
        "headline": {
            "cost": money(total.cost, cost_shown),
            "last7": money(last_cost, cost_shown),
            "prev7": money(prev_cost, cost_shown),
            "change_pct": if cost_shown { change(last_cost, prev_cost) } else { None },
            "lines": total.lines(),
            "lines_last7": last_lines,
            "lines_prev7": prev_lines,
            "lines_change_pct": change(last_lines.map(|v| v as f64), prev_lines.map(|v| v as f64)),
            "cache_ratio": if calls != 0 { Some(round_to(reads as f64 / calls as f64, 4)) } else { None },
        },
        "days": days.iter().map(|(d, s)| json!({
            "day": d, "cost": money(s.cost, cost_shown), "lines_added": s.lines_added,
            "lines_removed": s.lines_removed, "active_ms": s.active_ms,
        })).collect::<Vec<_>>(),
        "models": models.iter().map(|(m, s)| json!({
            "model": m, "cost": money(s.cost, cost_shown), "active_ms": s.active_ms,
            "conversations": s.conversations.len(),
        })).collect::<Vec<_>>(),
        "projects": projects.iter().map(|(p, s)| json!({
            "project": p, "cost": money(s.cost, shown.contains(p)), "lines_added": s.lines_added,
            "conversations": s.conversations.len(),
        })).collect::<Vec<_>>(),
        "members": members.iter().map(|((p, m), s)| json!({
            "project": p, "member": m, "cost": money(s.cost, shown.contains(p)),
            "lines_added": s.lines_added, "conversations": s.conversations.len(),
        })).collect::<Vec<_>>(),
        "conversations": conversations,
        "without_usage": without,
    }))
}

/// Conversations active in range with no reading in range (the model filter does not apply).
fn without_usage(
    conn: &Connection,
    scope: &Scope,
    since: Option<DateTime<FixedOffset>>,
    has_usage: &HashSet<String>,
    needle: Option<&str>,
) -> Result<usize> {
    let active = repo::active_conversations(conn, &scope.projects, scope.member.as_deref(), since)?;
    Ok(active
        .iter()
        .filter(|(cid, title)| {
            !has_usage.contains(cid)
                && needle.is_none_or(|n| title.as_deref().unwrap_or("").to_lowercase().contains(n))
        })
        .count())
}
