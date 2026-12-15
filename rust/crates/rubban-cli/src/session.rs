//! `rub up`, `status`, `attach`, `down`, `serve`, `lead …` and `user …` (cli/session.py).

use std::collections::{BTreeMap, HashSet};
use std::path::PathBuf;

use chrono::{DateTime, FixedOffset};
use rubban_core::config::models::{self as cfg, Workspace};
use rubban_core::discovery::inheritance as inh;
use rubban_core::launch::{lock, tmux};
use rubban_core::paths::Locations;
use rubban_core::state::{self, Card, Lane};
use rubban_core::store::{db, repo, tickets};
use rubban_core::versioncheck::{self, SignIn, Status};
use rubban_launch::conversation::{self as conv, LaunchError};
use rubban_launch::{lead as lead_mod, project as project_mod, settings as settings_mod};
use rubban_service::reconcile::Reconciler;
use rubban_service::{auth, runner, setup};
use rusqlite::Connection;
use serde_json::{Map, Value, json};

use crate::common::{
    Exit, dumps, dumps_indent, echo, fail_text, list_sep, load_workspace, locations, prompt_hidden_confirmed, ready,
    ready_all, refuse_while_resetting, resolve_workspace_name, try_m, workspace_file,
};
use crate::conversation::{exec_view, now, ok, short_ids, short_of, store_failed};
use crate::init::opened_before;
use crate::out::{self, Text};
use crate::project::{open_db, owner_id, show_projects};
use crate::tree::*;
use crate::{fail, m, say, warn};

/// `rub rubban.service [--workspace NAME]` (service/__main__.py): the detached service, one per
/// host. The workspace is accepted as Python's entry does; the service serves every project.
pub fn service_entry(_workspace: Option<&str>) {
    std::process::exit(runner::main_entry());
}

/// Fresh liveness for a read (a crash never reads "working"); a read never sweeps retention.
pub fn reconcile_once(conn: &Connection, workspace: &str, locs: &Locations) {
    let mut r = Reconciler::new(workspace, Some(locs.clone()));
    r.sweep = false;
    let _ = r.tick(conn);
}

fn check_tools() {
    for tool in ["claude", "tmux"] {
        let c = versioncheck::check_tool(tool);
        if c.status != Status::Ok {
            let join = |v: &[u32]| v.iter().map(u32::to_string).collect::<Vec<_>>().join(".");
            let found = c.found.as_deref().map(join).filter(|s| !s.is_empty()).unwrap_or_else(|| "-".into());
            fail!(Exit::Precondition, format!("cli:up.tool_{}", c.status.as_str()), tool = tool, found = found, required = join(&c.required));
        }
    }
    match versioncheck::check_sign_in() {
        SignIn::SignedOut => fail!(Exit::Precondition, "cli:up.signed_out"),
        SignIn::Unknown => warn!("cli:up.sign_in_unknown"),
        _ => {}
    }
}

/// Side windows send no hooks: running / exited (with code) / unknown.
fn aux_state(conn: &Connection, launch: &repo::Launch) -> (&'static str, Option<i64>) {
    match ok(repo::liveness(conn, &launch.id)) {
        None => ("unknown", None),
        Some((kind, _)) if kind == "pane_alive" => ("running", None),
        Some((_, detail)) => ("exited", detail.get("exit_code").and_then(Value::as_i64)),
    }
}

fn held_lock(e: lock::LockError) -> ! {
    match e {
        lock::LockError::WorkspaceLocked(holder) => fail!(Exit::Conflict, "cli:up.locked", name = holder),
        other => store_failed(other),
    }
}

/// 011 FR-015: the lead (and the service); a member starts when a conversation calls it, unless
/// named with `--only` or all with `--all-members`. With no project named, the board alone.
fn up(a: Up) {
    refuse_while_resetting(&locations(&[]));
    let Some(workspace) = a.workspace.as_deref().filter(|w| !w.is_empty()) else {
        if a.no_lead || !a.only.is_empty() || a.resume_last || a.all_members {
            fail!(Exit::Usage, "cli:up.needs_workspace");
        }
        board_only(true);
        return;
    };
    let locs = locations(&[]);
    let ws = load_workspace(&locs, Some(workspace));
    if ws.archived_at.is_some() {
        fail!(Exit::Precondition, "cli:conv.refused.project_archived");
    }
    let locs = ready(&locs, &ws);
    check_tools();
    let unknown: Vec<&str> = a.only.iter().filter(|n| ws.member(n).is_none()).map(String::as_str).collect();
    if !unknown.is_empty() {
        fail!(Exit::Usage, "cli:errors.unknown_member", name = unknown.join(", "));
    }
    let every = a.all_members || !ws.lead.enabled;
    let members: Vec<cfg::Member> = ws
        .members
        .iter()
        .filter(|mm| (!a.only.is_empty() && a.only.contains(&mm.name)) || (every && mm.archived_at.is_none()))
        .cloned()
        .collect();
    if members.is_empty() {
        say!("cli:up.members_on_demand");
    }
    let mut worst = Exit::Ok;
    let mut board_up;
    {
        let hold = lock::hold(&locs, &ws.name, false, true).unwrap_or_else(|e| held_lock(e));
        let conn = open_db(&locs);
        let version = if a.resume_last { conv::claude_version() } else { None };
        for mm in &members {
            let cid = if a.resume_last { ok(project_mod::last_resumable(&conn, &ws, Some(&mm.name), version.as_deref())) } else { None };
            let mut detail = Map::new();
            let outcome = match project_mod::start_member(&locs, &conn, &ws, mm, "cli", cid.as_deref()) {
                Ok(started) => {
                    detail = started.detail.clone();
                    project_mod::resume_outcome(&started.outcome, a.resume_last, cid.as_deref())
                }
                Err(LaunchError::Refused(r)) if r.code == "claude_missing" => {
                    fail!(Exit::Precondition, "cli:up.tool_missing", tool = "claude", found = "-", required = "-")
                }
                Err(LaunchError::Tmux(e)) => if e.code == "name_clash" { "clash" } else { "tmux_failed" }.to_string(),
                Err(e) => store_failed(e),
            };
            let holder = detail.get("conversation").and_then(Value::as_str);
            if let (true, Some(h)) = (outcome == "folder_held", holder) {
                let shorts = short_ids(&ok(repo::conversation_ids(&conn, &cfg::list_workspaces(&locs, true))));
                say!("cli:up.member.folder_held_by", name = &mm.name, conversation = short_of(&shorts, h), project = detail_text(&detail, "project"));
            } else if let Some(code) = outcome.strip_prefix(&format!("{}:", project_mod::FAILED)) {
                say!("cli:up.member.failed", name = &mm.name, code = code);
            } else {
                say!(format!("cli:up.member.{outcome}"), name = &mm.name, path = mm.path.as_path());
            }
            worst = worse(worst, &outcome);
        }
        if ws.lead.enabled && !a.no_lead && a.only.is_empty() {
            let cid = if a.resume_last { ok(project_mod::last_resumable(&conn, &ws, None, version.as_deref())) } else { None };
            let lead = ok(lead_mod::start(&locs, &conn, &ws, "cli", cid.as_deref(), true));
            let outcome = project_mod::resume_outcome(&lead.outcome, a.resume_last, cid.as_deref());
            say_lead(&locs, &conn, &outcome, &lead.detail);
            worst = worse(worst, &outcome);
            if ["started", "resumed", "started_new", "running"].contains(&outcome.as_str()) && !opened_before(&lead_mod::lead_dir(&locs, &ws.name)) {
                warn!("cli:up.lead_trust", name = &ws.name);
            }
        } else {
            say!("cli:up.lead.skipped");
        }
        drop(conn);
        // Still under the lock: no race with `down`.
        let _s = ok(lock::service(&locs));
        board_up = runner::running_pid(&locs).is_some();
        if board_up {
            say!("cli:up.service_running");
        } else if start_service(&locs) {
            board_up = true;
        } else if worst == Exit::Ok {
            worst = Exit::Conflict;
        }
        drop(hold);
    }
    if board_up {
        say_owner_setup(&locs, runner::service_url(&locs).as_deref());
    }
    say!("cli:up.attach_hint", name = &ws.name);
    if worst != Exit::Ok {
        worst.exit();
    }
}

fn detail_text(detail: &Map<String, Value>, key: &str) -> String {
    match detail.get(key) {
        Some(Value::String(s)) => s.clone(),
        Some(Value::Null) | None => "None".into(),
        Some(other) => other.to_string(),
    }
}

/// The files a launch's settings exclude; a settings file gone or damaged reads as none.
fn excluded_paths(settings_path: Option<&str>) -> Vec<String> {
    let data: Value = settings_path
        .and_then(|p| std::fs::read_to_string(p).ok())
        .and_then(|t| serde_json::from_str(&t).ok())
        .unwrap_or(Value::Null);
    match data.get("claudeMdExcludes") {
        Some(Value::Array(items)) => items.iter().map(|v| v.as_str().map(str::to_string).unwrap_or_else(|| v.to_string())).collect(),
        _ => vec![],
    }
}

fn cards(conn: &Connection, workspace: &str, user_id: Option<&str>) -> Vec<(repo::Launch, Card)> {
    let n = now();
    ok(repo::active_launches(conn, workspace))
        .into_iter()
        .map(|launch| {
            let opened = user_id.and_then(|u| ok(repo::last_opened(conn, u, &launch.id)));
            let card = state::derive(&ok(repo::observations(conn, &launch.id)), launch.started_at, launch.ended_at, opened, n);
            (launch, card)
        })
        .collect()
}

/// Catalogue text for known reasons; an unknown code is shown as the code itself.
fn reason_text(code: Option<&str>) -> String {
    match code.filter(|c| !c.is_empty()) {
        None => String::new(),
        Some(c) => try_m(&format!("cli:reasons.{c}"), &[]).unwrap_or_else(|| c.to_string()),
    }
}

fn iso(at: Option<DateTime<FixedOffset>>) -> Value {
    at.map(|a| json!(db::py::isoformat(&a))).unwrap_or(Value::Null)
}

fn status(a: Status_) {
    if a.all_projects {
        if a.workspace.is_some() {
            fail!(Exit::Usage, "cli:status.all_or_workspace");
        }
        show_projects(a.as_json, true);
        return;
    }
    let locs = locations(&[]);
    let ws = load_workspace(&locs, a.workspace.as_deref());
    let locs = ready(&locs, &ws);
    let conn = open_db(&locs);
    reconcile_once(&conn, &ws.name, &locs);
    let service = if runner::running_pid(&locs).is_some() { "running" } else { "stopped" };
    let rows = cards(&conn, &ws.name, owner_id(&conn).as_deref());
    let n = now();
    let sessions: Vec<&(repo::Launch, Card)> = rows.iter().filter(|(l, _)| !l.side()).collect();
    let lead_row = sessions.iter().find(|(l, _)| l.kind == "lead_session");
    if a.as_json {
        let mut list = Vec::new();
        for (lch, c) in sessions.iter().filter(|(l, _)| l.kind == "member_session").map(|r| (&r.0, &r.1)) {
            let windows: Vec<Value> = rows
                .iter()
                .filter(|(x, _)| x.kind == "aux_window" && x.tmux_session == lch.tmux_session)
                .map(|(x, _)| {
                    let (st, code) = aux_state(&conn, x);
                    json!({"name": x.tmux_window, "state": st, "exit_code": code})
                })
                .collect();
            let mut o = json!({
                "name": lch.name(), "kind": lch.kind, "lane": c.lane.as_str(), "reason": c.reason,
                "source": c.source, "observed_at": iso(c.observed_at), "age_seconds": c.age_seconds(n),
                "tmux": lch.tmux_session, "address": lch.session_name,
                // Claude Code exposes no signal for a session's inbound-message policy (E25).
                "message_policy": "unknown", "windows": windows,
            });
            if a.show_config {
                merge(&mut o, config_json(&ws, lch));
            }
            list.push(o);
        }
        let mut lead = match lead_row {
            Some((l, c)) => {
                let mut v = json!({"state": "running", "lane": c.lane.as_str(), "address": l.session_name});
                if a.show_config {
                    merge(&mut v, config_json(&ws, l));
                }
                v
            }
            None => json!({"state": "not_running", "lane": null}),
        };
        if a.show_config {
            merge(&mut lead, lead_folder_json(&ws));
        }
        echo(&dumps_indent(&json!({"workspace": ws.name, "service": service, "sessions": list, "lead": lead}), false));
        return;
    }
    let (hidden, shown): (Vec<&(repo::Launch, Card)>, Vec<&(repo::Launch, Card)>) =
        sessions.iter().partition(|(_, c)| !a.show_ended && ended(c));
    let mut body = status_view(&conn, &ws, &rows, &shown, n);
    if !hidden.is_empty() {
        body.push(out::dim(m!("cli:out.ended_hidden", count = hidden.len())).into());
    }
    if body.is_empty() {
        body.push(out::dim(m!("cli:out.no_sessions")).into());
    }
    let title = m!("cli:out.status_title", name = &ws.name, service = m!(format!("cli:status.service_{service}")));
    out::show_panel(Text::new(title, "1"), body);
    if a.show_config {
        for (lch, _c) in ordered(&shown) {
            out::show(&[out::heading(vec![Text::plain(lch.name()), Text::plain("  "), out::dim(lch.session_name.clone().unwrap_or_default())]).into()]);
            say!("cli:status.argv", argv = lch.argv.join(" "));
            let (rc_on, rc_source) = ws.remote_control_for(lch.member.as_deref());
            say!(
                format!("cli:status.remote_control.{rc_source}"),
                state = rc_text(lch),
                next = m!(if rc_on { "cli:status.on" } else { "cli:status.off" })
            );
            if lch.ended_at.is_none() {
                say!("cli:status.rc_live");
            }
            for p in excluded_paths(lch.settings_path.as_deref()) {
                say!("cli:status.excluded", path = p);
            }
            let member = lch.member.as_deref().and_then(|mm| ws.member(mm));
            for p in member.map(|mm| mm.inherit.clone()).unwrap_or_default() {
                say!("cli:status.included", path = p.as_path());
            }
            if let Some(mm) = member {
                let st = m!(if mm.brief { "cli:status.on" } else { "cli:status.off" });
                let given = lch.brief_revision.map(|r| r.to_string()).unwrap_or_else(|| "-".into());
                say!("cli:status.brief", state = st, revision = given);
                let copies = m!(if mm.worktrees { "cli:status.on" } else { "cli:status.off" });
                say!("cli:status.worktrees", state = copies);
            }
            echo(&status_line_text(lch));
        }
    }
    if !sessions.iter().any(|(l, c)| l.kind == "lead_session" && c.lane != Lane::Offline) {
        say!("cli:status.no_lead");
    }
    if a.show_config {
        match &ws.lead.folder {
            None => say!("cli:status.lead_folder_rubban"),
            Some(f) => {
                say!("cli:status.lead_folder_chosen", path = f.as_path());
                for p in &ws.lead.inherit {
                    say!("cli:status.included", path = p.as_path());
                }
                let ticked: HashSet<PathBuf> = ws.lead.inherit.iter().cloned().collect();
                for p in inh::excludes_for(&inh::scan(f, None, None), &ticked) {
                    say!("cli:status.excluded", path = p.as_path());
                }
            }
        }
    }
}

fn merge(target: &mut Value, extra: Value) {
    if let (Some(t), Value::Object(e)) = (target.as_object_mut(), extra) {
        t.extend(e);
    }
}

/// The lead before members, then by name and start.
fn ordered<'a>(sessions: &[&'a (repo::Launch, Card)]) -> Vec<&'a (repo::Launch, Card)> {
    let mut v: Vec<&(repo::Launch, Card)> = sessions.to_vec();
    v.sort_by(|x, y| (x.0.kind != "lead_session", x.0.name(), x.0.started_at).cmp(&(y.0.kind != "lead_session", y.0.name(), y.0.started_at)));
    v
}

/// A session tmux saw exit; anything else, unknown and stale included, is always listed.
fn ended(card: &Card) -> bool {
    card.lane == Lane::Offline && card.reason.as_deref() == Some("pane_not_running")
}

fn session_rows(conn: &Connection, ws: &Workspace, rows: &[(repo::Launch, Card)], lch: &repo::Launch, c: &Card, n: DateTime<FixedOffset>) -> Vec<[Text; 3]> {
    let members: Vec<String> = ws.members.iter().map(|x| x.name.clone()).collect();
    let mut st = out::styled(m!(format!("cli:lanes.{}", c.lane.as_str())), out::lane_tone(c.lane.as_str()));
    if c.reason.as_deref().is_some_and(|r| !r.is_empty()) {
        st.append(format!(" · {}", reason_text(c.reason.as_deref())), "2");
    }
    let when = match c.age_seconds(n) {
        Some(age) => out::ago(Some(age as f64)),
        None => m!("cli:status.age_unknown"),
    };
    let since = out::dim(match c.source.as_deref().filter(|s| !s.is_empty()) {
        Some(src) => format!("{when} · {src}"),
        None => when,
    });
    let mut outv = vec![[out::agent(lch.member.as_deref().unwrap_or(""), &members, Some(lch.name())), st, since]];
    for (x, _) in rows.iter().filter(|(x, _)| x.kind == "aux_window" && x.tmux_session == lch.tmux_session) {
        let (st, code) = aux_state(conn, x);
        let tone = match st {
            "running" => "active",
            "exited" => "off",
            _ => "unknown",
        };
        let code = code.map(|c| c.to_string()).unwrap_or_else(|| "?".into());
        let words = m!(format!("cli:out.window_state.{st}"), code = code);
        outv.push([out::dim(format!("  {}", m!("cli:out.window", name = &x.tmux_window))), out::styled(words, tone), Text::plain("")]);
    }
    outv
}

/// `rub status` for a person: a box titled with the project, one group per conversation.
fn status_view(conn: &Connection, ws: &Workspace, rows: &[(repo::Launch, Card)], sessions: &[&(repo::Launch, Card)], n: DateTime<FixedOffset>) -> Vec<out::Item> {
    let mut groups: Vec<(Option<String>, Vec<[Text; 3]>)> = Vec::new();
    for (lch, c) in ordered(sessions).into_iter().map(|r| (&r.0, &r.1)) {
        let key = ok(repo::launch_ticket(conn, &lch.id));
        let rws = session_rows(conn, ws, rows, lch, c, n);
        match groups.iter_mut().find(|(k, _)| *k == key) {
            Some(g) => g.1.extend(rws),
            None => groups.push((key, rws)),
        }
    }
    let found: BTreeMap<String, Option<repo::Ticket>> =
        groups.iter().filter_map(|(k, _)| k.clone()).map(|k| (k.clone(), ok(repo::get_ticket(conn, &k)))).collect();
    let ticket_of = |k: &Option<String>| k.as_ref().and_then(|k| found.get(k).cloned().flatten());
    groups.sort_by_key(|(k, _)| {
        let t = ticket_of(k);
        (t.is_none(), -t.map(|t| t.number).unwrap_or(0))
    });
    let mut widths = [0usize; 3];
    for (_, g) in &groups {
        for r in g {
            for (i, cell) in r.iter().enumerate() {
                widths[i] = widths[i].max(cell.width());
            }
        }
    }
    // On a narrow terminal only the agent column is held, so the state wraps instead.
    if widths.iter().sum::<usize>() + 10 > out::width() {
        widths = [widths[0], 12, 0];
    }
    let mut body = Vec::new();
    for (k, g) in groups {
        let head = match ticket_of(&k) {
            None => out::dim(m!("cli:out.no_conversation")),
            Some(t) => out::heading(vec![
                Text::plain(tickets::format_ref(&ws.ticket_prefix(), t.number)),
                Text::plain(" · "),
                Text::plain(if t.title.is_empty() { m!("cli:conv.untitled") } else { t.title.clone() }),
            ]),
        };
        let mut table = out::table(&["agent", "state", "since"], false);
        table.min_widths = widths.to_vec();
        for r in g {
            table.add_row(r.to_vec());
        }
        body.push(head.into());
        body.push(out::indent(table, 2));
    }
    body
}

/// `--show-config`'s lead folder: Rubban's own or the chosen one, and what it keeps/excludes.
fn lead_folder_json(ws: &Workspace) -> Value {
    let chosen = &ws.lead.folder;
    let excluded: Vec<String> = match chosen {
        None => vec![],
        Some(f) => {
            let ticked: HashSet<PathBuf> = ws.lead.inherit.iter().cloned().collect();
            inh::excludes_for(&inh::scan(f, None, None), &ticked).iter().map(|p| p.to_string_lossy().into_owned()).collect()
        }
    };
    json!({
        "folder": chosen.as_ref().map(|f| f.to_string_lossy().into_owned()),
        "folder_kind": if chosen.is_some() { "chosen" } else { "rubban" },
        "inherit": ws.lead.inherit.iter().map(|p| p.to_string_lossy().into_owned()).collect::<Vec<_>>(),
        "excluded": excluded,
    })
}

const PARTIAL_OUTCOMES: [&str; 3] = ["missing_path", "tmux_failed", "brief_invalid"];

/// `rub up`'s exit code after one more outcome: a held folder or a name clash is a conflict;
/// any other failure a partial start.
fn worse(worst: Exit, outcome: &str) -> Exit {
    if outcome == "clash" || outcome == "folder_held" {
        return Exit::Conflict;
    }
    let failed = PARTIAL_OUTCOMES.contains(&outcome) || outcome.starts_with(&format!("{}:", project_mod::FAILED));
    if failed && worst == Exit::Ok { Exit::Partial } else { worst }
}

fn say_lead(locs: &Locations, conn: &Connection, outcome: &str, detail: &Map<String, Value>) {
    let holder = detail.get("conversation").and_then(Value::as_str);
    if let (true, Some(h)) = (outcome == "folder_held", holder) {
        let shorts = short_ids(&ok(repo::conversation_ids(conn, &cfg::list_workspaces(locs, true))));
        say!("cli:up.lead.folder_held_by", conversation = short_of(&shorts, h), project = detail_text(detail, "project"));
    } else if let Some(code) = outcome.strip_prefix(&format!("{}:", project_mod::FAILED)) {
        say!("cli:up.lead.failed", code = code);
    } else {
        say!(format!("cli:up.lead.{outcome}"));
    }
}

/// What the session's command line started it with (D-27): never a claim about now.
fn rc_text(lch: &repo::Launch) -> String {
    match (lch.remote_control(), lch.remote_control_name()) {
        (true, Some(name)) => m!("cli:status.rc_started_on_named", name = name),
        (true, None) => m!("cli:status.rc_started_on"),
        _ => m!("cli:status.rc_started_off"),
    }
}

const STATUS_LINE_LAYERS: [&str; 3] = ["local", "project", "user"];

/// `--show-config`'s status line row (008): what was decided and the layer, in words; never
/// the owner's command.
fn status_line_text(lch: &repo::Launch) -> String {
    let shown = settings_mod::shown_status_line(lch.statusline.as_deref(), lch.settings_path.as_deref());
    let layer = shown.layer.as_deref().unwrap_or("");
    let named = STATUS_LINE_LAYERS.contains(&layer);
    if ["command", "off", "unsupported"].contains(&shown.outcome.as_str()) && !named {
        return m!("cli:status.status_line.unknown");
    }
    let words = if named { m!(format!("cli:status.status_line_layer.{layer}")) } else { String::new() };
    let minimum = versioncheck::capability("statusline_usage").unwrap_or_default().iter().map(u32::to_string).collect::<Vec<_>>().join(".");
    m!(format!("cli:status.status_line.{}", shown.outcome), layer = words, version = minimum)
}

/// What a session was configured with (`--show-config`).
fn config_json(ws: &Workspace, lch: &repo::Launch) -> Value {
    let mm = lch.member.as_deref().and_then(|x| ws.member(x));
    let (rc_next, rc_source) = ws.remote_control_for(lch.member.as_deref());
    let shown = settings_mod::shown_status_line(lch.statusline.as_deref(), lch.settings_path.as_deref());
    json!({
        "argv": lch.argv,
        "settings": lch.settings_path,
        "brief": mm.map(|x| x.brief),
        "brief_revision": lch.brief_revision,
        "worktrees": mm.map(|x| x.worktrees),
        "remote_control": lch.remote_control(),
        "remote_control_name": if lch.remote_control() { lch.remote_control_name() } else { None },
        "remote_control_reading": "argv",
        "remote_control_next": rc_next,
        "remote_control_source": rc_source,
        "status_line": {"outcome": shown.outcome, "layer": shown.layer},
    })
}

fn attach(name: &str, workspace: Option<&str>) {
    let locs = locations(&[]);
    let ws = load_workspace(&locs, workspace);
    if name != "lead" && ws.member(name).is_none() {
        fail!(Exit::Usage, "cli:errors.unknown_member", name = name);
    }
    let session = tmux::session_name(&ws.name, name);
    match tmux::find(&session) {
        Ok(Some(found)) if found.owned() => {}
        _ => fail!(Exit::Precondition, "cli:attach.not_running", name = name),
    }
    exec_view(&session, &thread_window(&ws, name, &session));
}

/// The window `rub attach` opens on: the newest conversation in the agent's own folder.
fn thread_window(ws: &Workspace, name: &str, session: &str) -> String {
    let side: HashSet<String> = ws.member(name).map(|x| x.start_commands.iter().map(|c| c.name.clone()).collect()).unwrap_or_default();
    let names: Vec<String> = tmux::windows(session).unwrap_or_default().into_iter().map(|w| w.name).collect();
    let threads: Vec<&String> = names.iter().filter(|n| !side.contains(*n) && !n.starts_with(cfg::COPY_WINDOW_PREFIX)).collect();
    threads.last().map(|s| s.to_string()).or_else(|| names.last().cloned()).unwrap_or_else(|| tmux::CLAUDE_WINDOW.into())
}

enum StopFailed {
    Locked(String),
    Tmux,
}

/// Stop one project by name under its lock.
fn stop_one(locs: &Locations, name: &str) -> Result<project_mod::ProjectStop, StopFailed> {
    let hold = match lock::hold(locs, name, true, false) {
        Ok(h) => h,
        Err(lock::LockError::WorkspaceLocked(holder)) => return Err(StopFailed::Locked(holder)),
        Err(e) => store_failed(e),
    };
    let conn = open_db(locs);
    match project_mod::stop_project(&conn, name, "cli", Some(locs)) {
        Ok(s) => {
            let _ = hold.finish();
            Ok(s)
        }
        Err(LaunchError::Tmux(_)) => Err(StopFailed::Tmux),
        Err(LaunchError::Lock(lock::LockError::WorkspaceLocked(holder))) => Err(StopFailed::Locked(holder)),
        Err(e) => store_failed(e),
    }
}

fn readable(locs: &Locations, name: &str) -> bool {
    cfg::load_workspace(&workspace_file(locs, name), None).is_ok()
}

/// 012 FR-003: the board stops only when asked.
fn down(a: Down) {
    let workspace = a.workspace.as_deref().filter(|w| !w.is_empty());
    if a.all_projects && workspace.is_some() {
        fail!(Exit::Usage, "cli:down.all_or_workspace");
    }
    if a.board && (a.all_projects || workspace.is_some() || a.keep_service) {
        fail!(Exit::Usage, "cli:down.board_alone");
    }
    if a.keep_service && !a.all_projects {
        fail!(Exit::Usage, "cli:down.keep_service_needs_all");
    }
    if a.board {
        down_board();
    } else if a.all_projects {
        down_all(a.keep_service);
    } else if let Some(w) = workspace {
        down_project(w);
    } else {
        down_list();
    }
}

fn say_stopped(killed: &[String], copies: &[Value]) {
    for name in killed {
        say!("cli:down.stopped", name = name);
    }
    for c in copies {
        say!("cli:conv.copy_is_yours", path = detail_text(c.as_object().unwrap_or(&Map::new()), "copy_path"));
    }
}

/// No project named and no flag: what is running, and how to stop it. Stops and creates nothing.
fn down_list() {
    let (locs, _n) = ready_all(&locations(&[]), true, false, false);
    let running = lock::running(&locs);
    if running.is_empty() {
        say!("cli:down.nothing_running");
    } else {
        say!("cli:down.running", names = running.join(&list_sep()));
    }
    if runner::running_pid(&locs).is_none() {
        say!("cli:down.board_not_running");
    } else {
        say!("cli:down.board_running", url = runner::service_url(&locs).unwrap_or_else(|| "-".into()));
    }
    say!("cli:down.nothing_stopped");
}

/// One project; the board keeps running, also when it was the last one.
fn down_project(workspace: &str) {
    let locs = locations(&[]);
    let name = resolve_workspace_name(&locs, Some(workspace));
    let locs = if !readable(&locs, &name) && lock::running(&locs).contains(&name) {
        warn!("cli:down.definition_missing", name = &name);
        ready_all(&locs, true, false, true).0
    } else {
        ready(&locs, &load_workspace(&locs, Some(workspace)))
    };
    let stopped = match stop_one(&locs, &name) {
        Ok(s) => s,
        Err(StopFailed::Locked(h)) => fail!(Exit::Conflict, "cli:up.locked", name = h),
        Err(StopFailed::Tmux) => fail!(Exit::Partial, "cli:down.tmux_failed"),
    };
    say_stopped(&stopped.killed, &stopped.copies);
    if runner::running_pid(&locs).is_some() {
        say!("cli:down.board_kept");
    }
}

/// Every running project, then the board unless `--keep-service`.
fn down_all(keep_service: bool) {
    let (locs, _n) = ready_all(&locations(&[]), true, false, true);
    let mut worst = Exit::Ok;
    let mut killed = Vec::new();
    let mut copies = Vec::new();
    let running = lock::running(&locs);
    if running.is_empty() {
        say!("cli:down.nothing_running");
    }
    for name in &running {
        if !readable(&locs, name) {
            warn!("cli:down.definition_missing", name = name);
        }
        match stop_one(&locs, name) {
            Ok(s) => {
                killed.extend(s.killed);
                copies.extend(s.copies);
            }
            Err(StopFailed::Locked(h)) => {
                warn!("cli:up.locked", name = h);
                worst = Exit::Conflict;
            }
            Err(StopFailed::Tmux) => {
                warn!("cli:down.tmux_failed_project", name = name);
                if worst == Exit::Ok {
                    worst = Exit::Partial;
                }
            }
        }
    }
    let mut service_stopped = false;
    // Projects still running when the board would stop, read under its lock.
    let mut left: Vec<String> = Vec::new();
    if !keep_service {
        let _s = ok(lock::service(&locs));
        left = lock::running(&locs);
        if left.is_empty() {
            service_stopped = runner::stop(&locs, rubban_core::autostart::STOP_WAIT);
        }
    }
    say_stopped(&killed, &copies);
    if service_stopped {
        say!("cli:down.service_stopped");
    } else if !keep_service && runner::running_pid(&locs).is_some() {
        // The board was not asked to stop while a project still runs: no timeout to report. The
        // projects are named, since one may have been started meanwhile rather than failed to stop.
        if !left.is_empty() {
            warn!("cli:down.board_kept_for_projects", names = left.join(&list_sep()));
        } else {
            warn!("cli:down.service_still_running");
        }
    }
    if worst != Exit::Ok {
        worst.exit();
    }
}

/// The board alone; agents keep running and keep their records (Principle VI).
fn down_board() {
    let (locs, _n) = ready_all(&locations(&[]), true, false, false);
    if !locs.state.is_dir() {
        say!("cli:down.board_not_running");
        return;
    }
    let (was_running, stopped) = {
        let _s = ok(lock::service(&locs));
        let was = runner::running_pid(&locs).is_some();
        (was, runner::stop(&locs, rubban_core::autostart::STOP_WAIT))
    };
    if !stopped && !was_running {
        say!("cli:down.board_not_running");
        return;
    }
    if !stopped {
        fail!(Exit::Partial, "cli:down.service_still_running");
    }
    say!("cli:down.service_stopped");
    if !lock::running(&locs).is_empty() {
        say!("cli:down.agents_kept");
    }
}

fn serve(workspace: Option<&str>, detach: bool) {
    refuse_while_resetting(&locations(&[]));
    let Some(w) = workspace.filter(|w| !w.is_empty()) else {
        board_only(detach);
        return;
    };
    let locs = locations(&[]);
    let ws = load_workspace(&locs, Some(w));
    let locs = ready(&locs, &ws);
    if runner::running_pid(&locs).is_some() {
        say!("cli:serve.already_running");
        return;
    }
    if detach {
        if !start_service(&locs) {
            Exit::Conflict.exit();
        }
        return;
    }
    serve_foreground(&locs, &|| {});
}

/// `rub up` / `rub serve` with no project: Rubban's folders, then the service if it is not
/// running, then the board's address. No project, lead or agent started.
fn board_only(detach: bool) {
    let (locs, _n) = ready_all(&locations(&[]), true, false, true);
    if !detach {
        if runner::running_pid(&locs).is_some() {
            say!("cli:serve.already_running");
            say_board_at(&locs);
            return;
        }
        let l = locs.clone();
        serve_foreground(&locs, &move || say_started_board(&l));
        return;
    }
    {
        let _s = ok(lock::service(&locs));
        if runner::running_pid(&locs).is_some() {
            say!("cli:up.service_running");
        } else if !start_service(&locs) {
            Exit::Conflict.exit();
        }
    }
    say_started_board(&locs);
}

/// `rub serve` in this process: a catalogue line and exit 4 / 3, never a traceback.
fn serve_foreground(locs: &Locations, on_listening: &dyn Fn()) {
    match runner::run_foreground(locs, Some(on_listening)) {
        Ok(()) => {}
        Err(runner::RunError::AlreadyRunning) => fail!(Exit::Conflict, "cli:serve.already_running"),
        Err(runner::RunError::Config(detail)) => {
            let (code, detail) = detail.split_once(' ').unwrap_or((&detail, ""));
            fail!(Exit::Precondition, "cli:errors.config_invalid", code = code, detail = detail)
        }
        Err(runner::RunError::Io(_)) => {
            let port = cfg::load_service(&locs.service_config()).map(|s| s.listen.port).unwrap_or(0);
            fail!(Exit::Conflict, "cli:serve.cannot_listen", port = port, config = locs.service_config().as_path())
        }
        Err(e) => fail_text(Exit::Failure, &e.to_string()),
    }
}

fn say_board_at(locs: &Locations) -> Option<String> {
    let url = runner::service_url(locs);
    if let Some(u) = &url {
        say!("cli:up.board_at", url = u);
    }
    url
}

/// After the board alone started (or was found running): its address, how to create the
/// owner while there is none, and that no project started.
fn say_started_board(locs: &Locations) {
    let url = say_board_at(locs);
    say_owner_setup(locs, url.as_deref());
    say!("cli:up.no_project_started");
}

/// While there is no owner: a new setup link, printed to this terminal only (never a log);
/// with no address, only `rub user add`.
fn say_owner_setup(locs: &Locations, url: Option<&str>) {
    let conn = open_db(locs);
    let no_owner = !ok(setup::owner_exists(&conn));
    let secret = if no_owner && url.is_some() { Some(ok(setup::issue(&conn))) } else { None };
    drop(conn);
    match (secret, url) {
        (Some(s), Some(u)) => say!("cli:up.setup_link", link = setup::link(u, &s)),
        _ if no_owner => say!("cli:up.no_account"),
        _ => {}
    }
}

/// Start the service and say only what is true.
fn start_service(locs: &Locations) -> bool {
    if runner::start_detached(locs).is_none() {
        warn!("cli:up.service_failed", log = locs.state.join("service.log").as_path());
        return false;
    }
    say!("cli:up.service_started");
    true
}

fn lead_start(workspace: Option<&str>) {
    let locs = locations(&[]);
    let ws = load_workspace(&locs, workspace);
    let locs = ready(&locs, &ws);
    check_tools();
    let hold = lock::hold(&locs, &ws.name, false, true).unwrap_or_else(|e| held_lock(e));
    let conn = open_db(&locs);
    let lead = ok(lead_mod::start(&locs, &conn, &ws, "cli", None, false));
    say_lead(&locs, &conn, &lead.outcome, &lead.detail);
    drop(conn);
    let mut started = true;
    if lead.outcome == "started" || lead.outcome == "running" {
        let _s = ok(lock::service(&locs));
        if runner::running_pid(&locs).is_none() {
            started = start_service(&locs);
        }
    }
    drop(hold);
    if !started {
        Exit::Conflict.exit();
    }
    let code = worse(Exit::Ok, &lead.outcome);
    if code != Exit::Ok {
        code.exit();
    }
}

fn lead_stop(workspace: Option<&str>) {
    let locs = locations(&[]);
    let ws = load_workspace(&locs, workspace);
    let locs = ready(&locs, &ws);
    let hold = lock::hold(&locs, &ws.name, false, true).unwrap_or_else(|e| held_lock(e));
    let conn = open_db(&locs);
    let stopped = ok(lead_mod::stop(&conn, &ws, Some(&locs), "cli"));
    drop(conn);
    drop(hold);
    say!(if stopped { "cli:lead.stopped" } else { "cli:lead.not_running" });
}

pub fn run_top(cmd: RubCmd) {
    match cmd {
        RubCmd::Up(a) => up(a),
        RubCmd::Status(a) => status(a),
        RubCmd::Attach(a) => attach(&a.name, a.workspace.as_deref()),
        RubCmd::Down(a) => down(a),
        RubCmd::Serve(a) => serve(a.workspace.as_deref(), a.detach),
        RubCmd::Lead(a) => match a.cmd {
            LeadCmd::Start(x) => lead_start(x.workspace.as_deref()),
            LeadCmd::Stop(x) => lead_stop(x.workspace.as_deref()),
            LeadCmd::Folder(f) => crate::project::lead_folder(f.workspace.as_deref(), f.path.as_deref(), f.rubban, f.yes),
        },
        _ => unreachable!("dispatched in main"),
    }
}

// --- board users (FR-063, FR-066) ----------------------------------------------------------------

/// Users are host-wide: the state folder is checked against every workspace's roots first.
fn users_db() -> Connection {
    let (locs, _names) = ready_all(&locations(&[]), false, false, true);
    db::connect(&locs.database()).unwrap_or_else(|e| fail_text(Exit::Failure, &e.to_string()))
}

fn ask_password() -> String {
    loop {
        let pw = prompt_hidden_confirmed(&m!("cli:user.password"));
        if pw.chars().count() >= auth::MIN_PASSWORD {
            return pw;
        }
        warn!("cli:user.password_too_short", min = auth::MIN_PASSWORD);
    }
}

fn find(conn: &Connection, username: &str) -> auth::User {
    match auth::find_user(conn, username) {
        Ok(Some(u)) => u,
        Ok(None) => fail!(Exit::Usage, "cli:user.unknown", name = username),
        Err(e) => fail_text(Exit::Failure, &e.to_string()),
    }
}

pub fn run_user(cmd: UserCmd) {
    match cmd {
        UserCmd::Add(a) => {
            // The no-owner check and the insert share one write transaction with the setup
            // link's, so exactly one owner wins a race; the slow hash comes first.
            let conn = users_db();
            let hashed = auth::hash_password(&ask_password());
            let made = repo::transaction(&conn, || {
                Ok(auth::create_user_hashed(&conn, &a.username, &hashed, None))
            });
            match made {
                Ok(Ok(u)) => say!(if u.is_owner { "cli:user.added_owner" } else { "cli:user.added" }, name = &u.username),
                Ok(Err(auth::CreateUserError::Exists(_))) => fail!(Exit::Conflict, "cli:user.exists", name = &a.username),
                Ok(Err(e)) => fail_text(Exit::Failure, &e.to_string()),
                Err(e) => fail_text(Exit::Failure, &e.to_string()),
            }
        }
        UserCmd::Passwd(a) => {
            let conn = users_db();
            let u = find(&conn, &a.username);
            if let Err(e) = auth::set_password(&conn, &u.id, &ask_password()) {
                fail_text(Exit::Failure, &e.to_string());
            }
            say!("cli:user.password_changed", name = &u.username);
        }
        UserCmd::Rm(a) => {
            let conn = users_db();
            let u = find(&conn, &a.username);
            if u.is_owner || !auth::remove_user(&conn, &u.id).unwrap_or(false) {
                fail!(Exit::Usage, "cli:user.cannot_remove_owner");
            }
            say!("cli:user.removed", name = &u.username);
        }
        UserCmd::Revoke(a) => {
            let conn = users_db();
            let u = find(&conn, &a.username);
            if let Err(e) = auth::revoke_user_sessions(&conn, &u.id) {
                fail_text(Exit::Failure, &e.to_string());
            }
            say!("cli:user.revoked", name = &u.username);
        }
        UserCmd::List(a) => {
            let users = auth::list_users(&users_db()).unwrap_or_else(|e| fail_text(Exit::Failure, &e.to_string()));
            if a.as_json {
                let rows: Vec<_> = users.iter().map(|u| json!({"username": u.username, "owner": u.is_owner})).collect();
                echo(&dumps(&json!(rows)));
                return;
            }
            for u in &users {
                say!(if u.is_owner { "cli:user.row_owner" } else { "cli:user.row" }, name = &u.username);
            }
        }
    }
}
