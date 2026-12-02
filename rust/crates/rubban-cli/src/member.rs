//! `rub member …` (cli/member.py, FR-005). Changes go through `service.manage`, which reads the
//! project afresh under its locks, so a change made meanwhile (the board) is never lost.

use std::collections::HashSet;
use std::path::Path;

use rubban_core::config::models::Workspace;
use rubban_core::discovery::candidates as disc;
use rubban_core::launch::resumable::WORKTREES;
use rubban_core::paths::Locations;
use rubban_service::manage::{self, Done};
use serde_json::{Map, Value, json};

use crate::common::{Exit, absolute, confirm, expand, load_workspace, locations, prompt, ready, refused, resolve, resolve_workspace_name, with_overlaps};
use crate::init::{ask_commands, ask_member, ask_role, inheritance_checklist};
use crate::tree::*;
use crate::{fail, m, say};

/// The prepared locations (checked against the project first) and the project's name.
fn target(workspace: Option<&str>) -> (Locations, String) {
    let locs = locations(&[]);
    let locs = ready(&locs, &load_workspace(&locs, workspace));
    let name = resolve_workspace_name(&locs, workspace);
    (locs, name)
}

fn done(r: Result<Done, manage::ManageError>) -> Done {
    r.unwrap_or_else(|e| refused(&e))
}

fn fields(pairs: Vec<(&str, Value)>) -> Map<String, Value> {
    pairs.into_iter().map(|(k, v)| (k.to_string(), v)).collect()
}

pub fn run(cmd: MemberCmd) {
    match cmd {
        MemberCmd::Add(a) => add(&a.path, a.workspace.as_deref()),
        MemberCmd::Edit(a) => edit(&a.name, a.workspace.as_deref()),
        MemberCmd::Rm(a) => {
            let (locs, project) = target(a.workspace.as_deref());
            done(manage::remove_member(&locs, &project, &a.name, "cli", None, None, a.clear_records));
            say!("cli:member.removed", name = &a.name);
            say!("cli:member.records_kept", name = &a.name);
        }
        MemberCmd::Rename(a) => {
            let (locs, project) = target(a.workspace.as_deref());
            done(manage::rename_member(&locs, &project, &a.old, &a.new, "cli", None, None));
            say!("cli:member.renamed", old = &a.old, new = &a.new);
        }
        MemberCmd::Archive(a) => {
            let (locs, project) = target(a.workspace.as_deref());
            done(manage::archive_member(&locs, &project, &a.name, "cli", None, None));
            say!("cli:member.archived", name = &a.name);
        }
        MemberCmd::Restore(a) => {
            let (locs, project) = target(a.workspace.as_deref());
            with_overlaps(|c| manage::restore_member(&locs, &project, &a.name, "cli", None, None, c), a.yes);
            say!("cli:member.restored", name = &a.name);
        }
        MemberCmd::Relocate(a) => {
            let (locs, project) = target(a.workspace.as_deref());
            let to = absolute(&expand(&a.path));
            let d = with_overlaps(|c| manage::relocate_member(&locs, &project, &a.name, &to, "cli", None, None, false, c), a.yes);
            say!("cli:member.relocated", name = &a.name, path = resolve(&to).as_path());
            for p in &d.undecided {
                say!("cli:member.relocate_undecided", path = p);
            }
            if !d.undecided.is_empty() {
                say!("cli:member.relocate_rescan", name = &a.name);
            }
        }
        MemberCmd::Refresh(a) => {
            let (locs, project) = target(a.workspace.as_deref());
            done(manage::refresh_member(&locs, &project, &a.name, "cli", None, None));
            say!("cli:member.refreshed", name = &a.name);
        }
        MemberCmd::Set(a) => set(a),
        MemberCmd::Rescan(a) => rescan(a.name.as_deref(), a.workspace.as_deref()),
    }
}

fn add(path: &Path, workspace: Option<&str>) {
    let locs = locations(&[]);
    let ws = load_workspace(&locs, workspace);
    let path = resolve(&expand(path));
    if !path.is_dir() {
        fail!(Exit::Precondition, "cli:errors.path_missing", path = path.as_path());
    }
    if ws.members.iter().any(|x| x.path == path) {
        fail!(Exit::Usage, "cli:member.path_taken", path = path.as_path());
    }
    let taken: HashSet<String> = ws.members.iter().map(|x| x.name.clone()).collect();
    let base = path.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
    let suggested = disc::unique_names(&[disc::slugify(&base)], &taken).remove(0);
    let member = ask_member(&path, &suggested, &taken);
    // The prompts may take minutes: `manage` reads the project afresh under its locks.
    let (locs, name) = target(workspace);
    let data = match serde_json::to_value(&member) {
        Ok(Value::Object(m)) => m,
        _ => Map::new(),
    };
    done(manage::add_member(&locs, &name, &data, "cli", None, None, false, &[]));
    say!("cli:member.added", name = &member.name);
}

fn edit(name: &str, workspace: Option<&str>) {
    let locs = locations(&[]);
    let ws = load_workspace(&locs, workspace);
    let Some(mem) = ws.member(name).cloned() else { fail!(Exit::Usage, "cli:errors.unknown_member", name = name) };
    let role = ask_role(&mem.role);
    let model = prompt(&m!("cli:init.member.model"), Some(mem.model.as_deref().unwrap_or("")), false);
    let mut commands = mem.start_commands.clone();
    if confirm(&m!("cli:member.redo_commands"), false) {
        commands = ask_commands();
    }
    let (locs, project) = target(workspace);
    let change = fields(vec![
        ("role", json!(role)),
        ("model", if model.is_empty() { Value::Null } else { json!(model) }),
        ("start_commands", serde_json::to_value(&commands).unwrap_or_default()),
    ]);
    done(manage::edit_member(&locs, &project, name, change, "cli", None, None));
    say!("cli:member.updated", name = name);
}

fn on_off(v: &str) -> bool {
    v == "on"
}

/// One member's per-member choices, each an explicit on/off; `--worktrees on` is the recorded
/// opt-in of Constitution II v1.5.0, and what it allows is printed with it.
fn set(a: MemberSet) {
    let wanted: Vec<(&str, &String)> =
        [("brief", &a.brief), ("worktrees", &a.worktrees)].into_iter().filter_map(|(k, v)| v.as_ref().map(|v| (k, v))).collect();
    if wanted.is_empty() && a.remote_control.is_none() {
        fail!(Exit::Usage, "cli:member.set_nothing");
    }
    for (_, v) in &wanted {
        if *v != "on" && *v != "off" {
            fail!(Exit::Usage, "cli:project.bad_on_off", value = *v);
        }
    }
    if let Some(v) = &a.remote_control {
        if !["on", "off", "project"].contains(&v.as_str()) {
            fail!(Exit::Usage, "cli:project.bad_on_off_project", value = v);
        }
    }
    let mut update: Map<String, Value> = wanted.iter().map(|(k, v)| (k.to_string(), json!(on_off(v)))).collect();
    if let Some(v) = &a.remote_control {
        update.insert("remote_control".into(), if v == "project" { Value::Null } else { json!(on_off(v)) });
    }
    let (locs, project) = target(a.workspace.as_deref());
    let new: Workspace = done(manage::edit_member(&locs, &project, &a.name, update, "cli", None, None))
        .workspace
        .expect("a change returns the project");
    let updated = new.member(&a.name).expect("the member just changed").clone();
    if a.brief.is_some() {
        say!(if updated.brief { "cli:member.brief_on" } else { "cli:member.brief_off" }, name = &a.name);
    }
    if a.worktrees.is_some() {
        if updated.worktrees {
            say!("cli:member.worktrees_on", name = &a.name, path = updated.path.join(WORKTREES).as_path());
        } else {
            say!("cli:member.worktrees_off", name = &a.name);
        }
    }
    if a.remote_control.is_some() {
        let (on, source) = new.remote_control_for(Some(&a.name));
        say!(format!("cli:remote_control.{}_{source}", if on { "on" } else { "off" }), name = &a.name);
        say!("cli:remote_control.new_sessions_only");
    }
}

fn rescan(name: Option<&str>, workspace: Option<&str>) {
    let locs = locations(&[]);
    let ws = load_workspace(&locs, workspace);
    let targets: Vec<_> = match name {
        Some(n) => match ws.member(n) {
            Some(x) => vec![x.clone()],
            None => fail!(Exit::Usage, "cli:errors.unknown_member", name = n),
        },
        None => ws.members.clone(),
    };
    let mut found = Vec::new();
    for t in &targets {
        let inherit = inheritance_checklist(&t.path);
        let detected = disc::signals_for(&t.path, None);
        found.push((t.name.clone(), fields(vec![("inherit", json!(inherit)), ("detected", json!(detected))])));
    }
    let (locs, project) = target(workspace);
    // A member removed meanwhile has nothing to rescan.
    done(manage::edit_members(&locs, &project, &found, "cli", None, None, true));
    say!("cli:member.rescanned");
}
