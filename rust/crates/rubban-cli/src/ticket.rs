//! `rub ticket …` (cli/ticket.py, 011 contracts/cli.md): conversations as tickets. A ticket is
//! named by its reference (`RB-1083`), its number alone, a thread reference, or a unique prefix
//! of its id. Every start goes through the shared launch module with `origin="cli"`.

use std::time::{Duration, Instant};

use rubban_core::config::models::{self as cfg, Workspace};
use rubban_core::store::db::StoreError;
use rubban_core::store::{db, repo, tickets};
use rubban_launch::conversation::{self as conv, LaunchError, Started};
use rubban_launch::settings as settings_mod;
use rusqlite::Connection;
use serde_json::{Map, Value, json};

use crate::common::{Exit, config_failed, confirm, dumps_indent, echo, load_workspace, locations, ready};
use crate::conversation::{MIN_PREFIX, launch, launch_try, ok, store_failed};
use crate::out::{self, Text};
use crate::tree::*;
use crate::{fail, m, say};

fn states(name: &str) -> Option<Vec<&'static str>> {
    Some(match name {
        "open" => vec!["open"],
        "closed" => vec!["closed"],
        "archived" => vec!["archived"],
        "all" => vec!["open", "closed", "archived"],
        _ => return None,
    })
}

fn ticket_tone(state: &str) -> &'static str {
    if state == "open" { "active" } else { "off" }
}

fn open_ws(workspace: Option<&str>) -> (Workspace, Connection) {
    let locs = locations(&[]);
    let ws = load_workspace(&locs, workspace);
    let locs = ready(&locs, &ws);
    let conn = ok(db::connect(&locs.database()));
    (ws, conn)
}

fn fmt_ref(ws: &Workspace, t: &repo::Ticket) -> String {
    tickets::format_ref(&ws.ticket_prefix(), t.number)
}

/// The project's ticket a reference names (`not_found` otherwise, never another project's).
pub fn find(conn: &Connection, ws: &Workspace, r: &str) -> repo::Ticket {
    if let Some(q) = tickets::parse_ref(r) {
        let mine = q.prefix.is_none() || q.prefix.as_deref() == Some(ws.ticket_prefix().as_str());
        if mine || ok(repo::prefix_owner(conn, q.prefix.as_deref().unwrap_or(""))).as_deref() == Some(ws.name.as_str()) {
            if let Some(t) = ok(repo::ticket_by_number(conn, &ws.name, q.number)) {
                return t;
            }
        }
    }
    let wanted = r.trim().to_lowercase();
    if wanted.chars().count() >= MIN_PREFIX {
        let ids: Vec<String> = {
            let mut st = ok(conn.prepare("SELECT id FROM ticket WHERE workspace = ? AND id LIKE ? || '%'"));
            ok(st.query_map([&ws.name, &wanted], |row| row.get::<_, String>(0)).and_then(|rows| rows.collect()))
        };
        if ids.len() == 1 {
            return ok(repo::require_ticket(conn, &ids[0]));
        }
    }
    fail!(Exit::Usage, "cli:ticket.not_found", ref = r, name = &ws.name)
}

fn agent_name(agent: &str) -> String {
    if agent.is_empty() { m!("cli:conv.lead") } else { agent.to_string() }
}

fn ticket_json(conn: &Connection, ws: &Workspace, t: &repo::Ticket) -> Value {
    let prefix = ws.ticket_prefix();
    let mut roster = Vec::new();
    for e in ok(repo::roster(conn, &t.id, true)) {
        let latest = ok(repo::latest_thread(conn, &t.id, &e.agent));
        let live = latest.as_ref().is_some_and(|l| ok(repo::is_live(conn, &l.id)));
        roster.push(json!({
            "agent": e.agent, "added_by": e.added_by, "added_how": e.added_how,
            "added_at": e.added_at, "removed_at": e.removed_at,
            "thread": latest.as_ref().map(|l| tickets::thread_id(&prefix, t.number, &l.thread_ref)),
            "conversation": latest.as_ref().map(|l| l.id.clone()),
            "running": live,
        }));
    }
    let mut out = json!({
        "id": t.id, "ref": tickets::format_ref(&prefix, t.number), "title": t.title,
        "title_source": t.title_source, "title_settled": t.title_settled, "state": t.state,
        "started_agent": t.started_agent, "roster": roster, "created_at": t.created_at,
        "last_activity_at": t.last_activity_at,
    });
    if let (Some(o), Value::Object(extra)) = (out.as_object_mut(), ok(conv::outcome_view(conn, t, &prefix))) {
        o.extend(extra);
    }
    out
}

// --- 013: how a conversation ended ----------------------------------------------------------------

fn outcome_words(conn: &Connection, ws: &Workspace, value: &str, ticket_id: Option<&str>, days: Option<i64>) -> String {
    if value == "replaced" {
        let other = match ticket_id {
            Some(id) => ok(repo::get_ticket(conn, id)),
            None => None,
        };
        return match other {
            None => m!("cli:ticket.outcome.replaced_removed"),
            Some(o) => m!("cli:ticket.outcome.replaced", ref = fmt_ref(ws, &o)),
        };
    }
    if value == "inactive" {
        return m!("cli:ticket.outcome.inactive", count = days.unwrap_or(0));
    }
    m!(format!("cli:ticket.outcome.{value}"))
}

fn state_words(conn: &Connection, ws: &Workspace, t: &repo::Ticket) -> String {
    let state = m!(format!("cli:ticket.state.{}", t.state));
    match &t.outcome {
        None => state,
        Some(o) => {
            let words = outcome_words(conn, ws, o, t.outcome_ticket.as_deref(), t.outcome_days);
            m!("cli:ticket.state_outcome", state = state, outcome = words)
        }
    }
}

fn resolve_ticket(conn: &Connection, ws: &Workspace, by: Option<&str>) -> Option<String> {
    let by = by.filter(|b| !b.is_empty())?;
    Some(ok(conv::resolve_ticket(conn, ws, by)))
}

fn outcome_store_refused(e: &StoreError, ws: &Workspace, t: Option<&repo::Ticket>) -> ! {
    let code = e.code().unwrap_or("internal");
    let exit = if code == "not_closed" || code == "replaced_by_invalid" { Exit::Conflict } else { Exit::Usage };
    let r = t.map(|t| fmt_ref(ws, t)).unwrap_or_default();
    fail!(exit, format!("cli:ticket.{code}"), ref = r, max = repo::OUTCOME_NOTE_MAX)
}

/// Check a chosen outcome before anything changes; the replacing ticket's id.
fn outcome_options(conn: &Connection, ws: &Workspace, t: &repo::Ticket, outcome: &str, by: Option<&str>, note: Option<&str>) -> Option<String> {
    let replaced_by = resolve_ticket(conn, ws, by);
    if let Err(e) = repo::check_outcome(conn, t, outcome, note.filter(|n| !n.is_empty()), replaced_by.as_deref(), "cli") {
        if e.is_conversation_error() {
            outcome_store_refused(&e, ws, Some(t));
        }
        store_failed(e);
    }
    replaced_by
}

pub fn run(cmd: TicketCmd) {
    match cmd {
        TicketCmd::List(a) => list(a),
        TicketCmd::Show(a) => show(a),
        TicketCmd::New(a) => new(a),
        TicketCmd::Remove(a) => remove(a),
        TicketCmd::Rename(a) => {
            let (ws, conn) = open_ws(a.workspace.as_deref());
            let t = find(&conn, &ws, &a.ref_);
            if a.title.trim().is_empty() || a.title.chars().count() > repo::TITLE_MAX {
                fail!(Exit::Usage, "cli:conv.bad_title", max = repo::TITLE_MAX);
            }
            ok(repo::set_ticket_title(&conn, &t.id, a.title.trim(), "user", None, "cli"));
            say!("cli:ticket.renamed", ref = fmt_ref(&ws, &t));
        }
        TicketCmd::Add(a) => add(a),
        TicketCmd::RequestAgent(a) => request_agent(a),
        TicketCmd::Roster(_) => roster_cmd(),
        TicketCmd::SuggestClose(a) => suggest_close(a),
        TicketCmd::Requests(a) => requests(a.workspace.as_deref(), a.as_json),
        TicketCmd::Approve(a) => approve(a),
        TicketCmd::Decline(a) => {
            let locs = locations(&[]);
            let (ws, conn) = open_ws(a.workspace.as_deref());
            match conv::decide_request(&locs, &conn, &ws, &a.request, false, "start", "cli", None) {
                Ok(_) => say!("cli:ticket.declined"),
                Err(LaunchError::Store(e)) if e.is_conversation_error() => {
                    fail!(Exit::Conflict, format!("cli:ticket.{}", e.code().unwrap_or("internal")))
                }
                Err(LaunchError::Refused(r)) => crate::conversation::refused(&r, &Default::default()),
                Err(e) => store_failed(e),
            }
        }
        TicketCmd::Set(a) => {
            let value = match a.lead_may_add_agents.as_str() {
                "on" => Some(true),
                "off" => Some(false),
                "project" => None,
                other => fail!(Exit::Usage, "cli:project.bad_on_off_project", value = other),
            };
            let (ws, conn) = open_ws(a.workspace.as_deref());
            let t = find(&conn, &ws, &a.ref_);
            ok(repo::set_lead_may_add(&conn, &t.id, value));
            say!("cli:ticket.set", ref = fmt_ref(&ws, &t));
        }
        TicketCmd::Close(a) => close(a),
        TicketCmd::Outcome(a) => {
            let (ws, conn) = open_ws(a.workspace.as_deref());
            let t = find(&conn, &ws, &a.ref_);
            let replaced_by = resolve_ticket(&conn, &ws, a.by.as_deref());
            if let Err(e) = repo::set_outcome(&conn, &t.id, &a.outcome, a.note.as_deref(), replaced_by.as_deref(), None, "cli", None, false) {
                if e.is_conversation_error() {
                    outcome_store_refused(&e, &ws, Some(&t));
                }
                store_failed(e);
            }
            let words = outcome_words(&conn, &ws, &a.outcome, replaced_by.as_deref(), None);
            say!("cli:ticket.outcome_set", ref = fmt_ref(&ws, &t), outcome = words);
        }
        TicketCmd::Reopen(a) => {
            let locs = locations(&[]);
            let (ws, conn) = open_ws(a.workspace.as_deref());
            let t = find(&conn, &ws, &a.ref_);
            let r = fmt_ref(&ws, &t);
            let outcomes = match conv::reopen_ticket(&locs, &conn, &ws, &t.id, a.resume, "cli", None) {
                Ok(o) => o,
                Err(LaunchError::Refused(e)) => crate::conversation::refused(&e, &Default::default()),
                Err(e) => store_failed(e),
            };
            say!("cli:ticket.reopened", ref = &r);
            let mut worst = Exit::Ok;
            for o in &outcomes {
                say!("cli:ticket.thread_outcome", agent = agent_name(&o.agent), outcome = &o.outcome);
                if o.outcome != "resumed" && o.outcome != "running" {
                    worst = Exit::Partial;
                }
            }
            if worst != Exit::Ok {
                worst.exit();
            }
        }
        TicketCmd::Archive(a) => {
            let (ws, conn) = open_ws(a.workspace.as_deref());
            let t = find(&conn, &ws, &a.ref_);
            let r = fmt_ref(&ws, &t);
            if ok(repo::ticket_conversations(&conn, &t.id)).iter().any(|c| ok(repo::is_live(&conn, &c.id))) {
                fail!(Exit::Conflict, "cli:ticket.archive_running", ref = &r);
            }
            ok(conv::archive_ticket(&conn, &ws, &t.id, "cli", None));
            say!("cli:ticket.archived", ref = &r);
        }
        TicketCmd::Unarchive(a) => {
            let (ws, conn) = open_ws(a.workspace.as_deref());
            let t = find(&conn, &ws, &a.ref_);
            for c in ok(repo::ticket_conversations(&conn, &t.id)) {
                ok(repo::unarchive_conversation(&conn, &c.id));
            }
            if t.state == "archived" {
                ok(repo::set_ticket_state(&conn, &t.id, "closed", "cli", None, false, false));
            }
            say!("cli:ticket.unarchived", ref = fmt_ref(&ws, &t));
        }
        TicketCmd::Clear(a) => {
            let (ws, conn) = open_ws(a.workspace.as_deref());
            let t = find(&conn, &ws, &a.ref_);
            let r = fmt_ref(&ws, &t);
            if !a.yes && !confirm(&m!("cli:ticket.confirm_clear", ref = &r), false) {
                Exit::Failure.exit();
            }
            let removed: usize =
                ok(repo::ticket_conversations(&conn, &t.id)).iter().map(|c| ok(repo::clear_conversation(&conn, &c.id))).sum();
            ok(repo::clear_ticket_notes(&conn, &t.id)); // 013: the outcome stays, its note goes
            say!("cli:ticket.cleared", ref = &r, count = removed);
        }
    }
}

fn list(a: TicketList) {
    let Some(st) = states(&a.state) else {
        fail!(Exit::Usage, "cli:conv.bad_state", state = &a.state, states = "open|closed|archived|all")
    };
    if let Some(o) = &a.outcome {
        if !repo::OUTCOMES.contains(&o.as_str()) {
            fail!(Exit::Usage, "cli:ticket.bad_outcome_filter", outcome = o, outcomes = repo::OUTCOMES.join("|"));
        }
    }
    let (ws, conn) = open_ws(a.workspace.as_deref());
    let mut items: Vec<repo::Ticket> = Vec::new();
    let mut before: Option<String> = None;
    loop {
        let page = ok(repo::list_tickets(&conn, &ws.name, &st, 200, before.as_deref(), a.outcome.as_deref()));
        if page.is_empty() {
            break;
        }
        before = page.last().map(repo::ticket_cursor);
        let n = page.len();
        items.extend(page);
        if n < 200 {
            break;
        }
    }
    if a.as_json {
        let rows: Vec<Value> = items.iter().map(|t| ticket_json(&conn, &ws, t)).collect();
        echo(&dumps_indent(&json!({"project": ws.name, "tickets": rows}), false));
        return;
    }
    if items.is_empty() {
        say!("cli:ticket.none", name = &ws.name);
        return;
    }
    let members: Vec<String> = ws.members.iter().map(|x| x.name.clone()).collect();
    let mut table = out::table(&["ref", "state", "title", "agents", "last_activity"], true);
    for t in &items {
        let agents: Vec<String> = ok(repo::roster(&conn, &t.id, false)).into_iter().map(|e| e.agent).collect();
        let closed = t.state != "open";
        let title = if t.title.is_empty() { m!("cli:conv.untitled") } else { t.title.clone() };
        table.add_row(vec![
            out::styled(fmt_ref(&ws, t), "bold"),
            out::styled(state_words(&conn, &ws, t), ticket_tone(&t.state)),
            out::styled(title, if closed { "dim" } else { "bold" }),
            out::agents(agents.iter().map(String::as_str), &members, &agent_name("")),
            out::dim(out::ago_iso(Some(&t.last_activity_at))),
        ]);
    }
    out::show_panel(Text::new(m!("cli:out.tickets_title", name = &ws.name), "1"), vec![table.into()]);
}

fn show(a: TicketShow) {
    let (ws, conn) = open_ws(a.workspace.as_deref());
    let t = find(&conn, &ws, &a.ref_);
    let data = ticket_json(&conn, &ws, &t);
    if a.as_json {
        echo(&dumps_indent(&data, false));
        return;
    }
    let title = out::styled(if t.title.is_empty() { m!("cli:conv.untitled") } else { t.title.clone() }, "bold");
    let meta = m!(
        "cli:out.ticket_meta",
        source = m!(format!("cli:ticket.title_source.{}", t.title_source)),
        last = out::ago_iso(Some(&t.last_activity_at))
    );
    let state = out::styled(state_words(&conn, &ws, &t), ticket_tone(&t.state));
    let head = out::heading(vec![Text::plain(data["ref"].as_str().unwrap_or_default()), Text::plain(" · "), title]);
    let mut lines: Vec<out::Item> = vec![out::heading(vec![state, out::dim(format!("  {meta}"))]).into()];
    if let (Some(_), Some(note)) = (&t.outcome, t.outcome_note.as_deref().filter(|n| !n.is_empty())) {
        lines.push(Text::plain(m!("cli:ticket.outcome_note", note = note)).into());
    }
    let replaced = ok(repo::replacing(&conn, &t.id));
    if !replaced.is_empty() {
        let refs: Vec<String> = replaced.iter().map(|r| fmt_ref(&ws, r)).collect();
        lines.push(Text::plain(m!("cli:ticket.replaces", refs = refs.join(", "))).into());
    }
    // A suggestion naming a replacing ticket that is gone is none, as on the board.
    let gone = t.suggested_outcome.as_deref() == Some("replaced") && t.suggested_ticket.is_none();
    if let (Some(so), false) = (&t.suggested_outcome, gone) {
        let words = outcome_words(&conn, &ws, so, t.suggested_ticket.as_deref(), None);
        lines.push(Text::plain(m!("cli:ticket.suggestion", outcome = words, at = out::local_time(t.suggested_at.as_deref()))).into());
        if let Some(n) = t.suggested_note.as_deref().filter(|n| !n.is_empty()) {
            lines.push(Text::plain(m!("cli:ticket.outcome_note", note = n)).into());
        }
    }
    let members: Vec<String> = ws.members.iter().map(|x| x.name.clone()).collect();
    let mut table = out::table(&["agent", "thread", "state", "added_by", "added"], true);
    for e in ok(repo::roster(&conn, &t.id, true)) {
        let latest = ok(repo::latest_thread(&conn, &t.id, &e.agent));
        let key = if e.removed_at.is_some() {
            "removed"
        } else {
            match &latest {
                None => "not_started",
                Some(l) if ok(repo::is_live(&conn, &l.id)) => "running",
                Some(_) => "stopped",
            }
        };
        let thread = latest.as_ref().map(|l| tickets::thread_id(&ws.ticket_prefix(), t.number, &l.thread_ref)).unwrap_or_else(|| "-".into());
        let who = out::agent(&e.agent, &members, Some(&agent_name(&e.agent)));
        let agent_tone = if key == "running" { "active" } else { "off" };
        table.add_row(vec![
            if key == "removed" { out::dim(who.raw()) } else { who },
            out::dim(thread),
            out::styled(m!(format!("cli:ticket.agent_state.{key}")), agent_tone),
            out::dim(m!(format!("cli:ticket.added_by.{}", e.added_by))),
            out::dim(out::local_time(Some(&e.added_at))),
        ]);
    }
    lines.push(Text::plain("").into());
    lines.push(table.into());
    out::show_panel(head, lines);
}

/// A new ticket on the lead (the default) or a member; `--with` adds members and starts each.
fn new(a: TicketNew) {
    if a.member.is_some() && a.lead {
        fail!(Exit::Usage, "cli:conv.member_or_lead");
    }
    let locs = locations(&[]);
    let (ws, conn) = open_ws(a.workspace.as_deref());
    if let Some(mm) = &a.member {
        if ws.member(mm).is_none() {
            fail!(Exit::Usage, "cli:errors.unknown_member", name = mm);
        }
    }
    for name in &a.with {
        if ws.member(name).is_none() || Some(name) == a.member.as_ref() {
            fail!(Exit::Usage, "cli:errors.unknown_member", name = name);
        }
    }
    let opts = conv::StartOpts { member: a.member.clone(), origin: "cli".into(), alongside: a.alongside, ..Default::default() };
    let (started, _s) = launch(&locs, &conn, &ws, || conv::start(&locs, &conn, &ws, &opts));
    let c = ok(repo::get_conversation(&conn, &started.conversation_id));
    let t = ok(repo::require_ticket(&conn, c.as_ref().and_then(|c| c.ticket_id.as_deref()).unwrap_or("")));
    let r = fmt_ref(&ws, &t);
    say!("cli:ticket.started", ref = &r, who = agent_name(a.member.as_deref().unwrap_or("")));
    let mut worst = Exit::Ok;
    for name in &a.with {
        let o = conv::StartOpts {
            member: Some(name.clone()),
            origin: "cli".into(),
            ticket: Some(t.id.clone()),
            added_how: "choice".into(),
            alongside: a.alongside,
            ..Default::default()
        };
        match conv::start(&locs, &conn, &ws, &o) {
            Ok(_) => say!("cli:ticket.joined", ref = &r, who = name),
            Err(LaunchError::Refused(exc)) => {
                say!("cli:ticket.join_failed", ref = &r, who = name, code = &exc.code);
                worst = Exit::Conflict;
            }
            Err(e) => store_failed(e),
        }
    }
    if worst != Exit::Ok {
        worst.exit();
    }
}

fn remove(a: TicketRemove) {
    let (ws, conn) = open_ws(a.workspace.as_deref());
    let t = find(&conn, &ws, &a.ref_);
    let r = fmt_ref(&ws, &t);
    if a.member == t.started_agent {
        fail!(Exit::Usage, "cli:ticket.starting_agent", ref = &r, who = agent_name(&a.member));
    }
    if !ok(repo::in_roster(&conn, &t.id, &a.member)) {
        fail!(Exit::Usage, "cli:ticket.not_in", ref = &r, who = &a.member);
    }
    let latest = ok(repo::latest_thread(&conn, &t.id, &a.member));
    let running = latest.as_ref().is_some_and(|l| ok(repo::is_live(&conn, &l.id)));
    if running && !a.yes && !confirm(&m!("cli:ticket.confirm_remove", who = &a.member, ref = &r), false) {
        Exit::Failure.exit();
    }
    if let (true, Some(l)) = (running, &latest) {
        ok(conv::stop(&conn, &ws, &l.id, "cli", None, Some(&locations(&[]))));
    }
    ok(repo::remove_from_roster(&conn, &t.id, &a.member, "cli", None));
    say!("cli:ticket.removed", ref = &r, who = &a.member);
}

/// Bring a member into a conversation (FR-012); a busy member needs `--switch` or `--alongside`.
fn add(a: TicketAdd) {
    if a.switch && a.alongside {
        fail!(Exit::Usage, "cli:ticket.switch_or_alongside");
    }
    let locs = locations(&[]);
    let (ws, conn) = open_ws(a.workspace.as_deref());
    if ws.member(&a.member).is_none() {
        fail!(Exit::Usage, "cli:errors.unknown_member", name = &a.member);
    }
    let t = find(&conn, &ws, &a.ref_);
    let r = fmt_ref(&ws, &t);
    if a.switch {
        let others: Vec<repo::Conversation> = ok(repo::running_threads(&conn, &ws.name, Some(&a.member)))
            .into_iter()
            .filter(|c| c.ticket_id.as_deref() != Some(t.id.as_str()) && c.worktree.is_none())
            .collect();
        if !others.is_empty() && !a.yes && !confirm(&m!("cli:ticket.confirm_switch", who = &a.member, count = others.len(), ref = &r), false) {
            Exit::Failure.exit();
        }
        for c in &others {
            ok(conv::stop(&conn, &ws, &c.id, "cli", None, Some(&locs)));
            let detail = json!({"from_ticket": c.ticket_id});
            ok(repo::add_ticket_event(&conn, &t.id, "switched", "cli", Some(&a.member), None, Some(&detail), None));
        }
    }
    launch(&locs, &conn, &ws, || conv::join(&locs, &conn, &ws, &t.id, &a.member, "cli", None, a.alongside, "choice"));
    if a.alongside {
        ok(repo::add_ticket_event(&conn, &t.id, "alongside", "cli", Some(&a.member), None, None, None));
    }
    say!("cli:ticket.joined", ref = &r, who = &a.member);
}

// --- the lead's side (011 R6): one machine-stable line each, a protocol (never translated) ----

/// The running lead session that runs this `rub`, proven by the launch id and secret Rubban
/// gave only that session's processes. Anything else: `refused not_a_lead_session` (exit 3).
fn caller(conn: &Connection) -> (repo::Launch, repo::Ticket) {
    let lid = std::env::var(conv::LAUNCH_ENV).ok().filter(|v| !v.is_empty());
    let token = std::env::var(conv::TOKEN_ENV).ok();
    let launch = lid.and_then(|l| ok(repo::get_launch(conn, &l)));
    let good = match (&launch, &token) {
        (Some(l), Some(tok)) => {
            l.ended_at.is_none()
                && l.kind == "lead_session"
                && l.hook_token_hash.as_deref().is_some_and(|h| constant_eq(settings_mod::token_hash(tok).as_bytes(), h.as_bytes()))
        }
        _ => false,
    };
    let t = if good {
        let l = launch.as_ref().expect("checked above");
        ok(repo::current_session(conn, &l.id))
            .and_then(|(cid, _)| ok(repo::get_conversation(conn, &cid)))
            .and_then(|c| c.ticket_id)
            .and_then(|tid| ok(repo::get_ticket(conn, &tid)))
    } else {
        None
    };
    match (launch, t) {
        (Some(l), Some(t)) if good => (l, t),
        _ => refuse("not_a_lead_session", Exit::Precondition),
    }
}

fn constant_eq(a: &[u8], b: &[u8]) -> bool {
    a.len() == b.len() && a.iter().zip(b).fold(0u8, |acc, (x, y)| acc | (x ^ y)) == 0
}

fn line(words: &[&str]) {
    echo(&words.join(" "));
}

fn refuse(reason: &str, code: Exit) -> ! {
    line(&["refused", reason]);
    code.exit()
}

fn address_of(conn: &Connection, t: &repo::Ticket, member: &str) -> Option<String> {
    let latest = ok(repo::latest_thread(conn, &t.id, member))?;
    ok(conv::live_launch(conn, &latest.id))?.session_name
}

/// For the lead session only (FR-014): ask for `member` in its conversation.
fn request_agent(a: TicketRequestAgent) {
    let locs = locations(&[]);
    let conn = ok(db::connect(&locs.database()));
    let (launch_rec, t) = caller(&conn);
    let ws = load_workspace(&locs, Some(&t.workspace));
    if let Some(status) = &a.status {
        match ok(repo::get_agent_request(&conn, status)) {
            Some(req) if req.ticket_id == t.id => report(&conn, &t, &req),
            _ => refuse("unknown_request", Exit::Usage),
        }
        return;
    }
    let member = match &a.member {
        Some(mm) if ws.member(mm).is_some() => mm.clone(),
        _ => refuse("unknown_member", Exit::Usage),
    };
    if t.state != "open" {
        refuse("ticket_closed", Exit::Conflict);
    }
    if let Some(address) = address_of(&conn, &t, &member) {
        line(&["joined", &address]);
        return;
    }
    let server = cfg::load_service(&locs.service_config()).unwrap_or_else(|e| config_failed(Exit::Precondition, &e));
    let (may, _source) = cfg::lead_may_add(server.tickets.lead_may_add_agents, ws.tickets.lead_may_add_agents, t.lead_may_add);
    let busy = ok(repo::running_threads(&conn, &ws.name, Some(&member)))
        .into_iter()
        .any(|c| c.ticket_id.as_deref() != Some(t.id.as_str()) && c.worktree.is_none());
    if may && !busy {
        match conv::join(&locs, &conn, &ws, &t.id, &member, "cli", None, false, "lead_request") {
            Ok(_) => {}
            Err(LaunchError::Refused(exc)) => refuse(&exc.code, Exit::Conflict),
            Err(e) => store_failed(e),
        }
        line(&["joined", &address_of(&conn, &t, &member).unwrap_or_else(|| "-".into())]);
        return;
    }
    let mut req = ok(repo::create_agent_request(&conn, &t.id, &member, &launch_rec.id));
    let end = Instant::now() + Duration::from_secs(a.wait.max(0) as u64);
    while Instant::now() < end {
        if let Some(fresh) = ok(repo::get_agent_request(&conn, &req.id)) {
            if fresh.state != "pending" {
                req = fresh;
                break;
            }
        }
        std::thread::sleep(Duration::from_secs(1));
    }
    let latest = ok(repo::get_agent_request(&conn, &req.id)).unwrap_or(req);
    report(&conn, &t, &latest);
}

fn report(conn: &Connection, t: &repo::Ticket, req: &repo::AgentRequest) {
    match req.state.as_str() {
        "pending" => line(&["pending", &req.id]),
        "declined" => line(&["declined"]),
        "expired" => line(&["refused", "expired"]),
        _ => match address_of(conn, t, &req.agent) {
            None => refuse("not_running", Exit::Conflict),
            Some(addr) => line(&["joined", &addr]),
        },
    }
}

/// For the lead session: its conversation's roster, `address<TAB>agent<TAB>state`.
fn roster_cmd() {
    let locs = locations(&[]);
    let conn = ok(db::connect(&locs.database()));
    let (_l, t) = caller(&conn);
    let ws = load_workspace(&locs, Some(&t.workspace));
    for e in ok(repo::roster(&conn, &t.id, false)) {
        let live = address_of(&conn, &t, &e.agent);
        let address = live.clone().unwrap_or_else(|| {
            tickets::address(&ws.ticket_prefix(), t.number, &e.agent, e.agent == t.started_agent, None)
        });
        let state = if live.is_some() { "running" } else { "not_running" };
        let agent = if e.agent.is_empty() { tickets::LEAD_THREAD.to_string() } else { e.agent.clone() };
        echo(&[address, agent, state.to_string()].join("\t"));
    }
}

/// For the lead session (013 FR-010): suggest closing its conversation; the user decides.
fn suggest_close(a: TicketSuggestClose) {
    let locs = locations(&[]);
    let conn = ok(db::connect(&locs.database()));
    let (_l, t) = caller(&conn);
    let ws = load_workspace(&locs, Some(&t.workspace));
    let replaced_by = resolve_ticket(&conn, &ws, a.by.as_deref());
    if let Err(e) = repo::suggest_close(&conn, &t.id, &a.outcome, a.note.as_deref(), replaced_by.as_deref()) {
        if e.is_conversation_error() {
            let code = e.code().unwrap_or("internal");
            refuse(code, if code == "bad_outcome" || code == "note_too_long" { Exit::Usage } else { Exit::Conflict });
        }
        store_failed(e);
    }
    line(&["suggested"]);
}

// --- deciding the lead's requests from the CLI (FR-014) ------------------------------------------

fn requests(workspace: Option<&str>, as_json: bool) {
    let (ws, conn) = open_ws(workspace);
    let mut rows: Vec<Map<String, Value>> = Vec::new();
    for r in ok(repo::pending_agent_requests(&conn, &ws.name)) {
        let t = ok(repo::require_ticket(&conn, &r.ticket_id));
        let mut row = Map::new();
        row.insert("id".into(), json!(r.id));
        row.insert("ref".into(), json!(fmt_ref(&ws, &t)));
        row.insert("agent".into(), json!(r.agent));
        row.insert("requested_at".into(), json!(r.requested_at));
        rows.push(row);
    }
    if as_json {
        echo(&rubban_core::store::db::py::dumps_unicode(&json!({"project": ws.name, "requests": rows})));
        return;
    }
    if rows.is_empty() {
        say!("cli:ticket.no_requests", name = &ws.name);
        return;
    }
    let mut table = out::table(&["id", "ref", "agent", "requested"], true);
    let s = |row: &Map<String, Value>, k: &str| row[k].as_str().unwrap_or_default().to_string();
    for row in &rows {
        table.add_row(vec![
            out::styled(s(row, "id"), "bold"),
            Text::plain(s(row, "ref")),
            Text::plain(s(row, "agent")),
            out::dim(out::ago_iso(Some(&s(row, "requested_at")))),
        ]);
    }
    out::show(&[table.into()]);
}

fn approve(a: TicketApprove) {
    if a.switch && a.alongside {
        fail!(Exit::Usage, "cli:ticket.switch_or_alongside");
    }
    let locs = locations(&[]);
    let (ws, conn) = open_ws(a.workspace.as_deref());
    let choice = if a.switch { "switch" } else if a.alongside { "alongside" } else { "start" };
    let run = || -> conv::Result<Started> {
        let req = conv::decide_request(&locs, &conn, &ws, &a.request, true, choice, "cli", None)?;
        let t = repo::require_ticket(&conn, &req.ticket_id)?;
        let latest = repo::latest_thread(&conn, &t.id, &req.agent)?;
        let live = match &latest {
            Some(l) => conv::live_launch(&conn, &l.id)?,
            None => None,
        };
        Ok(Started {
            conversation_id: latest.map(|l| l.id).unwrap_or_default(),
            launch_id: live.map(|l| l.id).unwrap_or_default(),
            outcome: "started".into(),
        })
    };
    match launch_try(&locs, &conn, &ws, run) {
        Ok(_) => say!("cli:ticket.approved"),
        Err(LaunchError::Store(e)) if e.is_conversation_error() => {
            fail!(Exit::Conflict, format!("cli:ticket.{}", e.code().unwrap_or("internal")))
        }
        Err(e) => store_failed(e),
    }
}

/// 013 FR-007: how it ended is optional; checked before any thread stops.
fn close(a: TicketClose) {
    let locs = locations(&[]);
    let (ws, conn) = open_ws(a.workspace.as_deref());
    let t = find(&conn, &ws, &a.ref_);
    let r = fmt_ref(&ws, &t);
    if a.outcome.is_none() && (a.by.is_some() || a.note.is_some()) {
        fail!(Exit::Usage, "cli:ticket.bad_outcome");
    }
    let replaced_by = match a.outcome.as_deref().filter(|o| !o.is_empty()) {
        Some(o) => outcome_options(&conn, &ws, &t, o, a.by.as_deref(), a.note.as_deref()),
        None => None,
    };
    let running: Vec<repo::Conversation> =
        ok(repo::ticket_conversations(&conn, &t.id)).into_iter().filter(|c| ok(repo::is_live(&conn, &c.id))).collect();
    if !running.is_empty() && !a.yes {
        let names: Vec<String> = running.iter().map(|c| agent_name(c.member.as_deref().unwrap_or(""))).collect();
        if !confirm(&m!("cli:ticket.confirm_close", ref = &r, names = names.join(", ")), false) {
            Exit::Failure.exit();
        }
    }
    match conv::close_ticket(&locs, &conn, &ws, &t.id, "cli", None, a.outcome.as_deref(), a.note.as_deref(), replaced_by.as_deref(), false) {
        Ok(_) => {}
        Err(LaunchError::Store(e)) if e.is_conversation_error() => outcome_store_refused(&e, &ws, Some(&t)),
        Err(LaunchError::Refused(e)) => crate::conversation::refused(&e, &Default::default()),
        Err(e) => store_failed(e),
    }
    say!("cli:ticket.closed", ref = &r, count = running.len());
    if let Some(o) = &a.outcome {
        let words = outcome_words(&conn, &ws, o, replaced_by.as_deref(), None);
        say!("cli:ticket.outcome_set", ref = &r, outcome = words);
    }
}
