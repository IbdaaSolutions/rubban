//! `rub doctor`, `rub purge-removed` and `rub reset` (cli/doctor.py, 012 FR-025, FR-031 to
//! FR-034). `doctor` reports and never gates (exit 0). The other two ask for the typed word only:
//! running as the host user is the authority. Neither touches an agent's or a lead's folder.

use rubban_core::config::models::{self as cfg, Workspace};
use rubban_core::launch::lock;
use rubban_core::paths::Locations;
use rubban_core::store::{db, reset as reset_mod};
use rubban_launch::project as project_mod;
use rubban_service::{console as console_mod, manage, readiness, runner};
use serde_json::Value;
use unicode_normalization::UnicodeNormalization;

use crate::common::{
    Exit, config_failed, dumps, echo, list_sep, locations, prompt, ready_all, refuse_while_resetting, refused,
    resolve_workspace_name, workspace_file,
};
use crate::conversation::ok;
use crate::{fail, m, say};

fn projects(locs: &Locations, workspace: Option<&str>) -> Vec<Workspace> {
    let names = match workspace.filter(|w| !w.is_empty()) {
        Some(w) => vec![resolve_workspace_name(locs, Some(w))],
        None => cfg::list_workspaces(locs, false),
    };
    let mut out = Vec::new();
    for name in names {
        match cfg::load_workspace(&workspace_file(locs, &name), None) {
            Ok(ws) => out.push(ws),
            Err(e) if workspace.is_some() => config_failed(Exit::Precondition, &e),
            Err(_) => {}
        }
    }
    out
}

fn s(v: &Value, k: &str) -> String {
    match &v[k] {
        Value::String(x) => x.clone(),
        Value::Null => String::new(),
        other => other.to_string(),
    }
}

fn check_line(c: &Value) -> String {
    if c["id"] == "listen" {
        return m!(
            "cli:doctor.listen",
            address = s(c, "address"),
            mode = m!(format!("cli:doctor.mode.{}", s(c, "mode"))),
            source = m!(format!("cli:doctor.source.{}", s(c, "source"))),
            at = s(c, "checked_at"),
        );
    }
    m!(
        format!("cli:doctor.tool.{}", s(c, "result")),
        tool = s(c, "id"),
        found = s(c, "found"),
        needed = s(c, "needed"),
        source = s(c, "source"),
        at = s(c, "checked_at"),
    )
}

fn folder_line(f: &Value) -> String {
    let who = if f["kind"] == "lead" { m!("cli:conv.lead") } else { s(f, "agent") };
    let seen = s(f, "seen_before");
    m!(
        "cli:doctor.folder",
        project = s(f, "project"),
        agent = who,
        state = m!(format!("cli:doctor.state.{}", s(f, "state"))),
        seen = m!(format!("cli:doctor.seen.{seen}")),
        source = m!(format!("cli:doctor.source.{}", s(f, "source"))),
        at = s(f, "checked_at"),
    )
}

pub fn doctor(workspace: Option<&str>, as_json: bool) {
    let (locs, _n) = ready_all(&locations(&[]), true, false, false);
    let svc = cfg::load_service(&locs.service_config()).unwrap_or_else(|e| config_failed(Exit::Precondition, &e));
    let report = readiness::readiness(&locs, &svc, &projects(&locs, workspace), None, None);
    if as_json {
        echo(&dumps(&report));
        return;
    }
    say!("cli:doctor.checked_at", at = s(&report, "checked_at"));
    for group in report["groups"].as_array().into_iter().flatten() {
        say!(format!("cli:doctor.group.{}", s(group, "group")));
        for check in group["checks"].as_array().into_iter().flatten() {
            echo(&check_line(check));
        }
    }
    say!("cli:doctor.group.folders");
    let folders = report["folders"].as_array().cloned().unwrap_or_default();
    if folders.is_empty() {
        say!("cli:doctor.no_folders");
    }
    for f in &folders {
        echo(&folder_line(f));
    }
}

/// What will and will not be deleted, then the word typed exactly; anything else: exit 4.
fn confirmed(explain: &str) {
    let word = m!("cli:danger.confirm_word");
    say!(explain);
    let typed = prompt(&m!("cli:danger.type_word", word = &word), Some(""), false);
    if typed.nfc().collect::<String>().trim() != word.nfc().collect::<String>() {
        fail!(Exit::Conflict, "cli:danger.not_confirmed");
    }
}

pub fn purge_removed() {
    let (locs, _n) = ready_all(&locations(&[]), true, true, true);
    refuse_while_resetting(&locs);
    confirmed("cli:danger.purge_explain");
    let barrier = manage::barrier(&locs).unwrap_or_else(|e| refused(&e));
    let conn = ok(db::connect(&locs.database()));
    let deleted = ok(reset_mod::purge(&conn, &locs, None, None, None)).counts();
    drop(conn);
    drop(barrier);
    let n = |k: &str| deleted[k].as_i64().unwrap_or(0);
    say!(
        "cli:danger.purged",
        agents = n("agents"),
        projects = n("projects"),
        threads = n("threads"),
        tickets = n("tickets"),
        attachments = n("attachments")
    );
}

/// R11 on the host: the board stops first and stays stopped; then the same reset the board runs.
pub fn reset() {
    let (locs, _n) = ready_all(&locations(&[]), true, true, true);
    refuse_while_resetting(&locs);
    confirmed("cli:danger.reset_explain");
    // The service lock is held from the stop to the end of the reset.
    let _service = ok(lock::service(&locs));
    runner::stop(&locs, rubban_core::autostart::STOP_WAIT);
    if runner::running_pid(&locs).is_some() {
        fail!(Exit::Partial, "cli:down.service_still_running");
    }
    let conn = ok(db::connect(&locs.database()));
    // Python's stop_everything: every project stopped by name, then every rub console.
    let mut stop = || {
        for name in reset_mod::stop_names(&conn, &locs).unwrap_or_default() {
            if let Ok(hold) = lock::hold(&locs, &name, true, false) {
                if project_mod::stop_project(&conn, &name, "cli", Some(&locs)).is_ok() {
                    let _ = hold.finish();
                }
            }
        }
        console_mod::kill_leftovers();
    };
    let hooks = reset_mod::ResetHooks { on_phase: None, stop: &mut stop, alive: None, drain_timeout: reset_mod::DRAIN_TIMEOUT };
    match reset_mod::run(&conn, &locs, None, hooks) {
        Ok(_) => {}
        Err(reset_mod::ResetError::Blocked { unknown: true, .. }) => fail!(Exit::Conflict, "cli:danger.reset_unknown"),
        Err(reset_mod::ResetError::Blocked { sessions, .. }) => {
            fail!(Exit::Conflict, "cli:danger.reset_blocked", sessions = sessions.join(&list_sep()))
        }
        Err(reset_mod::ResetError::Busy(_)) => fail!(Exit::Precondition, "cli:manage.resetting"),
        Err(e) => crate::conversation::store_failed(e),
    }
    say!("cli:danger.reset_done", kept = reset_mod::KEPT.join(&list_sep()));
}
