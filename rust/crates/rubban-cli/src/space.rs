//! `rub space list|add|rename|rm|move` (cli/space.py, 002 FR-060). Spaces only group projects
//! on the board; `rm` never deletes a project: its projects become unassigned.

use rubban_core::config::models as cfg;
use rubban_core::config::spaces::{self, SpacesError};
use rubban_core::messages::Arg;
use rubban_core::paths::Locations;

use crate::common::{Exit, dumps_indent, echo, fail_text, locations, m_with, ready_all};
use crate::tree::*;
use crate::{fail, m, say};

/// The message for a spaces refusal (project.py `space_params`).
pub fn space_text(e: &SpacesError) -> String {
    let defaults = vec![("name", Arg::from("")), ("project", Arg::from("")), ("max", Arg::from(spaces::TITLE_MAX))];
    m_with(&format!("cli:space.error.{}", e.code), defaults, &e.params)
}

fn refused(e: &SpacesError) -> ! {
    let code = match e.code.as_str() {
        "space_exists" | "project_in_two_spaces" => Exit::Conflict,
        "spaces_invalid" => Exit::Precondition,
        _ => Exit::Usage,
    };
    fail_text(code, &space_text(e))
}

fn run_change<T>(change: impl FnOnce(&Locations) -> Result<T, SpacesError>) -> (Locations, T) {
    let (locs, _names) = ready_all(&locations(&[]), false, false, true);
    match change(&locs) {
        Ok(v) => (locs, v),
        Err(e) => refused(&e),
    }
}

pub fn run(cmd: SpaceCmd) {
    match cmd {
        SpaceCmd::List(a) => list(a.as_json),
        SpaceCmd::Add(a) => {
            let (_l, made) = run_change(|l| spaces::add(l, &a.name, a.title.as_deref()));
            say!("cli:space.added", name = made.name, title = made.title);
        }
        SpaceCmd::Rename(a) => {
            let (_l, changed) = run_change(|l| spaces::update(l, &a.name, Some(&a.title), None));
            say!("cli:space.renamed", name = changed.name, title = changed.title);
        }
        SpaceCmd::Rm(a) => {
            run_change(|l| spaces::remove(l, &a.name));
            say!("cli:space.removed", name = &a.name);
        }
        SpaceCmd::Move(a) => {
            if a.space.is_none() == !a.none {
                fail!(Exit::Usage, "cli:space.choose_space");
            }
            run_change(|l| {
                // A removed project's name stays in its space (shown as missing); --none takes it out.
                let listed = a.space.is_none()
                    && spaces::space_of(&spaces::load(l)?, &a.project).is_some();
                if !listed && !cfg::list_workspaces(l, false).contains(&a.project) {
                    fail!(Exit::Usage, "cli:space.unknown_project", project = &a.project);
                }
                spaces::move_project(l, &a.project, a.space.as_deref())
            });
            match &a.space {
                None => say!("cli:space.moved_out", project = &a.project),
                Some(s) => say!("cli:space.moved", project = &a.project, name = s),
            }
        }
    }
}

fn list(as_json: bool) {
    let (locs, found) = run_change(spaces::load);
    let known = cfg::list_workspaces(&locs, false);
    if as_json {
        echo(&dumps_indent(&spaces::view(&found, &known), false));
        return;
    }
    if found.is_empty() {
        say!("cli:space.none");
    }
    for s in &found {
        let listed: Vec<&str> = s.projects.iter().filter(|p| known.contains(p)).map(String::as_str).collect();
        let missing: Vec<&str> = s.projects.iter().filter(|p| !known.contains(p)).map(String::as_str).collect();
        let projects = if listed.is_empty() { m!("cli:space.empty") } else { listed.join(", ") };
        say!("cli:space.row", name = &s.name, title = &s.title, projects = projects);
        if !missing.is_empty() {
            say!("cli:space.missing", projects = missing.join(", "));
        }
    }
    let unassigned: Vec<&str> =
        known.iter().filter(|p| !found.iter().any(|s| s.projects.contains(p))).map(String::as_str).collect();
    if !unassigned.is_empty() {
        say!("cli:space.unassigned", projects = unassigned.join(", "));
    }
}
