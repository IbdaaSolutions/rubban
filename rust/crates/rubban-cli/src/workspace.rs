//! `rub workspace show|list` and `rub config export` (cli/member.py, cli/init.py).

use std::collections::HashSet;
use std::path::{Path, PathBuf};

use rubban_core::config::models as cfg;
use rubban_core::discovery::inheritance as inh;

use crate::common::{Exit, confirm, dumps_indent, echo, expand, fail_text, load_workspace, locations, resolve, workspace_file};
use crate::tree::*;
use crate::{fail, m, say, warn};

pub fn run(cmd: WorkspaceCmd) {
    match cmd {
        WorkspaceCmd::Show(a) => show(a.workspace.as_deref(), a.as_json),
        WorkspaceCmd::List(a) => {
            let names = cfg::list_workspaces(&locations(&[]), true); // archived ones too
            if a.as_json {
                echo(&crate::common::dumps(&serde_json::json!(names)));
                return;
            }
            for n in names {
                echo(&n);
            }
        }
    }
}

fn show(workspace: Option<&str>, as_json: bool) {
    let ws = load_workspace(&locations(&[]), workspace);
    if as_json {
        echo(&dumps_indent(&serde_json::to_value(&ws).unwrap_or_default(), false));
        return;
    }
    say!("cli:workspace.header", name = &ws.name, root = ws.root.as_path());
    let lead = m!(if ws.lead.enabled { "cli:workspace.lead_on" } else { "cli:workspace.lead_off" });
    say!("cli:workspace.lead", state = lead);
    for mem in &ws.members {
        let role = if mem.role.is_empty() { "-" } else { mem.role.as_str() };
        say!("cli:workspace.member", name = &mem.name, path = mem.path.as_path(), role = role);
        for c in &mem.start_commands {
            say!("cli:workspace.command", name = &c.name, command = &c.command);
        }
        let kept: HashSet<&PathBuf> = mem.inherit.iter().collect();
        for s in inh::scan(&mem.path, None, None).iter().filter(|s| s.excludable()) {
            let key = if kept.contains(&s.path) { "cli:workspace.inherit_kept" } else { "cli:workspace.inherit_excluded" };
            say!(key, path = s.path.as_path());
        }
    }
}

/// Opt-in copy of the workspace TOML (FR-006). Never edits ignore files.
pub fn export_config(name: Option<&str>, to: Option<&Path>, yes: bool) {
    let locs = locations(&[]);
    let ws = load_workspace(&locs, name);
    let target = resolve(&expand(&to.map(Path::to_path_buf).unwrap_or_else(|| ws.root.join("rubban.workspace.toml"))));
    say!("cli:export.target", path = target.as_path());
    if !yes && !confirm(&m!("cli:export.confirm"), false) {
        fail!(Exit::Usage, "cli:export.cancelled");
    }
    if target.exists() && !yes && !confirm(&m!("cli:export.overwrite"), false) {
        fail!(Exit::Usage, "cli:export.cancelled");
    }
    if target.is_symlink() {
        fail!(Exit::Precondition, "cli:export.symlink", path = target.as_path());
    }
    if let Err(e) = std::fs::copy(workspace_file(&locs, &ws.name), &target) {
        fail_text(Exit::Failure, &e.to_string());
    }
    say!("cli:export.done", path = target.as_path());
    warn!("cli:export.keep_out_of_vcs");
}
