//! `rub project …`, `rub status --all` and `rub lead folder` (cli/project.py). Each project's
//! state and needs-you count come from `service.summary`, as the board's Home, seen as the owner.

use std::path::Path;

use rubban_core::config::models as cfg;
use rubban_core::config::spaces;
use rubban_core::paths::Locations;
use rubban_core::store::db;
use rubban_service::manage::{self, LeadChange};
use rubban_service::{runner, summary};
use rusqlite::{Connection, OptionalExtension};
use serde_json::{Map, Value, json};

use crate::common::{
    Exit, absolute, dumps_indent, echo, expand, fail_text, load_workspace, locations, ready, ready_all, refused, resolve,
    resolve_workspace_name, with_overlaps, workspace_file,
};
use crate::out::{self, Text};
use crate::space::space_text;
use crate::tree::*;
use crate::{fail, m, say};

pub fn owner_id(conn: &Connection) -> Option<String> {
    conn.query_row("SELECT id FROM board_user WHERE is_owner = 1", [], |r| r.get::<_, String>(0)).optional().ok().flatten()
}

pub fn open_db(locs: &Locations) -> Connection {
    db::connect(&locs.database()).unwrap_or_else(|e| fail_text(Exit::Failure, &e.to_string()))
}

/// Every configured project: state, sessions running out of those expected, needs-you count
/// and last activity.
pub fn show_projects(as_json: bool, with_service: bool) {
    let (locs, names) = ready_all(&locations(&[]), false, false, true);
    let conn = open_db(&locs);
    // Fresh liveness (a crash never reads "running"); a read never sweeps retention (W5).
    crate::session::reconcile_once(&conn, "*", &locs);
    let owner = owner_id(&conn);
    let found = spaces::load(&locs).unwrap_or_else(|e| fail_text(Exit::Precondition, &space_text(&e)));
    let rows: Vec<Value> = spaces::ordered(&found, &names)
        .iter()
        .map(|n| {
            let ws = load_workspace(&locs, Some(n));
            let space = spaces::space_of(&found, n);
            summary::project_summary(&conn, n, Some(&ws), owner.as_deref(), space.as_deref(), None, false)
                .unwrap_or_else(|e| fail_text(Exit::Failure, &e.to_string()))
        })
        .collect();
    let service = if runner::running_pid(&locs).is_some() { "running" } else { "stopped" };
    drop(conn);
    if as_json {
        let mut outv = Map::new();
        if with_service {
            outv.insert("service".into(), json!(service));
        }
        outv.insert("projects".into(), json!(rows));
        echo(&dumps_indent(&Value::Object(outv), false));
        return;
    }
    if with_service {
        say!("cli:project.service", service = m!(format!("cli:status.service_{service}")));
    }
    if rows.is_empty() {
        say!("cli:project.none");
        return;
    }
    let mut table = out::table(&["project", "space", "state", "sessions", "needs_you", "last_activity"], true);
    for r in &rows {
        let s = |k: &str| r[k].as_str().unwrap_or_default().to_string();
        let state = s("state");
        let tone = match state.as_str() {
            "running" => "active",
            "partly" => "yellow",
            "stopped" => "off",
            _ => "",
        };
        let needs = r["needs_you"].as_i64().unwrap_or(0);
        let last = r["last_activity_at"].as_str();
        table.add_row(vec![
            out::styled(s("project"), "bold"),
            out::dim(r["space"].as_str().map(str::to_string).unwrap_or_else(|| m!("cli:project.no_space"))),
            out::styled(m!(format!("cli:project.state.{state}")), tone),
            Text::plain(format!("{}/{}", r["running_sessions"], r["expected_sessions"])),
            out::styled(needs, if needs != 0 { "needs" } else { "off" }),
            out::dim(match last {
                Some(l) => out::ago_iso(Some(l)),
                None => m!("cli:project.no_activity"),
            }),
        ]);
    }
    out::show(&[table.into()]);
}

pub fn run(cmd: ProjectCmd) {
    match cmd {
        ProjectCmd::List(a) => show_projects(a.as_json, false),
        ProjectCmd::Set(a) => set(a),
        ProjectCmd::Archive(a) => {
            manage::archive_project(&project(&a.name), &a.name, "cli", None).unwrap_or_else(|e| refused(&e));
            say!("cli:project.archived", name = &a.name);
        }
        ProjectCmd::Restore(a) => {
            manage::restore_project(&project(&a.name), &a.name, "cli", None).unwrap_or_else(|e| refused(&e));
            say!("cli:project.restored", name = &a.name);
        }
        ProjectCmd::Rm(a) => {
            manage::remove_project(&project(&a.name), &a.name, "cli", None, a.clear_records).unwrap_or_else(|e| refused(&e));
            say!("cli:project.removed", name = &a.name);
        }
    }
}

/// Rubban's folders checked against every project (an archived one's too) first.
fn project(name: &str) -> Locations {
    if !cfg::slug_re().is_match(name) || !workspace_file(&locations(&[]), name).exists() {
        fail!(Exit::Usage, "cli:manage.not_found");
    }
    ready_all(&locations(&[]), false, true, true).0
}

fn obj<'a>(data: &'a mut Map<String, Value>, key: &str) -> &'a mut Map<String, Value> {
    if !data.get(key).is_some_and(Value::is_object) {
        data.insert(key.into(), json!({}));
    }
    data.get_mut(key).and_then(Value::as_object_mut).expect("object just set")
}

/// Owner settings with the board's rules (PATCH /projects/{p}/settings).
fn set(a: ProjectSet) {
    let given = a.max_age_days.is_some()
        || a.max_messages.is_some()
        || a.board_start.is_some()
        || a.remote_control.is_some()
        || a.lead_remote_control.is_some()
        || a.ticket_prefix.is_some()
        || a.lead_may_add_agents.is_some()
        || a.folder_limit.is_some()
        || a.auto_close_days.is_some();
    if !given && !a.auto_close_off {
        fail!(Exit::Usage, "cli:project.set_nothing");
    }
    if a.auto_close_off && a.auto_close_days.is_some() {
        fail!(Exit::Usage, "cli:project.auto_close_both");
    }
    if a.auto_close_days.is_some_and(|d| !(1..=365).contains(&d)) {
        fail!(Exit::Usage, "cli:project.auto_close_range");
    }
    for v in [&a.board_start, &a.remote_control].into_iter().flatten() {
        if v != "on" && v != "off" {
            fail!(Exit::Usage, "cli:project.bad_on_off", value = v);
        }
    }
    if let Some(v) = &a.lead_may_add_agents {
        if !["on", "off", "server"].contains(&v.as_str()) {
            fail!(Exit::Usage, "cli:project.bad_on_off_server", value = v);
        }
    }
    if let Some(v) = &a.lead_remote_control {
        if !["on", "off", "project"].contains(&v.as_str()) {
            fail!(Exit::Usage, "cli:project.bad_on_off_project", value = v);
        }
    }
    let locs = locations(&[]);
    let locs = ready(&locs, &load_workspace(&locs, a.workspace.as_deref()));
    let name = resolve_workspace_name(&locs, a.workspace.as_deref());
    let change = |data: &mut Map<String, Value>| -> manage::R<()> {
        if let Some(v) = a.max_age_days {
            obj(data, "history").insert("max_age_days".into(), json!(v));
        }
        if let Some(v) = a.max_messages {
            obj(data, "history").insert("max_messages".into(), json!(v));
        }
        if let Some(v) = &a.board_start {
            obj(data, "board").insert("start_conversations".into(), json!(v == "on"));
        }
        if let Some(v) = &a.remote_control {
            data.insert("remote_control".into(), json!(v == "on"));
        }
        if let Some(v) = &a.lead_remote_control {
            let follow = match v.as_str() {
                "on" => json!(true),
                "off" => json!(false),
                _ => Value::Null,
            };
            obj(data, "lead").insert("remote_control".into(), follow);
        }
        let t = obj(data, "tickets");
        if let Some(v) = &a.ticket_prefix {
            t.insert("prefix".into(), json!(v));
        }
        if let Some(v) = &a.lead_may_add_agents {
            let follow = match v.as_str() {
                "on" => json!(true),
                "off" => json!(false),
                _ => Value::Null, // server: as the server says
            };
            t.insert("lead_may_add_agents".into(), follow);
        }
        if let Some(v) = a.folder_limit {
            t.insert("folder_limit".into(), json!(v));
        }
        if a.auto_close_days.is_some() || a.auto_close_off {
            t.insert("auto_close_days".into(), json!(a.auto_close_days));
        }
        Ok(())
    };
    let new = match manage::change_project(&locs, &name, change, "cli", None, None, None) {
        Ok(done) => done.workspace.expect("a change returns the project"),
        Err(e) if e.validation() => fail!(Exit::Usage, "cli:project.out_of_range"),
        Err(e) => refused(&e),
    };
    say!("cli:project.history", name = &new.name, days = new.history.max_age_days, messages = new.history.max_messages);
    say!(if new.board.start_conversations { "cli:project.board_start_on" } else { "cli:project.board_start_off" });
    say!(if new.remote_control { "cli:project.remote_control_on" } else { "cli:project.remote_control_off" });
    if a.lead_remote_control.is_some() {
        let (on, source) = new.remote_control_for(None);
        say!(format!("cli:remote_control.{}_{source}", if on { "on" } else { "off" }), name = m!("cli:conv.lead"));
    }
    if a.remote_control.is_some() || a.lead_remote_control.is_some() {
        say!("cli:remote_control.new_sessions_only");
    }
    if a.auto_close_days.is_some() || a.auto_close_off {
        let days = new.tickets.auto_close_days;
        let key = if days.is_none() { "cli:project.auto_close_off" } else { "cli:project.auto_close_on" };
        say!(key, name = &new.name, count = days.unwrap_or(0));
    }
}

/// `rub lead folder PATH | --rubban`: a folder the user chose (overlaps confirmed as the board
/// does; `--yes` for scripts), or Rubban's own folder again. Rubban never writes in it.
pub fn lead_folder(workspace: Option<&str>, path: Option<&Path>, rubban: bool, yes: bool) {
    if path.is_none() != rubban {
        fail!(Exit::Usage, "cli:lead.folder_usage");
    }
    let locs = locations(&[]);
    let locs = ready(&locs, &load_workspace(&locs, workspace));
    let name = resolve_workspace_name(&locs, workspace);
    let folder = if rubban { None } else { path.map(|p| absolute(&expand(p))) };
    let change = LeadChange { folder: Some(folder.clone()), ..Default::default() };
    with_overlaps(|c| manage::set_lead(&locs, &name, &change, "cli", None, None, false, c), yes);
    match folder {
        None => say!("cli:lead.folder_rubban_set"),
        Some(f) => {
            say!("cli:lead.folder_set", path = resolve(&f).as_path());
            say!("cli:lead.folder_next_start");
        }
    }
}
