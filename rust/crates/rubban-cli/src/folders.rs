//! `rub folders add|rm|list` (cli/folders.py): the folders Rubban may scan (012 FR-004), through
//! the same `service.manage` functions as the board; each change recorded as made from the CLI.

use std::path::Path;

use rubban_core::paths::{self, Locations};
use rubban_service::manage;
use serde_json::json;

use crate::common::{Exit, absolute, dumps, echo, expand, ready_all, refused};
use crate::tree::*;
use crate::{fail, say};

/// Scan folders are host-wide: Rubban's folders are checked against every project first.
fn locs() -> Locations {
    ready_all(&paths::resolve(), false, false, true).0
}

fn absolute_of(p: &Path) -> std::path::PathBuf {
    absolute(&expand(p))
}

pub fn run(cmd: FoldersCmd) {
    match cmd {
        FoldersCmd::Add(a) => match manage::add_scan_folder(&locs(), &absolute_of(&a.path), "cli", None) {
            Ok(stored) => say!("cli:folders.added", path = stored),
            Err(e) => {
                let params = e.params();
                let hint = params.get("hint_app").is_some_and(|v| !v.is_null() && v.as_str() != Some(""));
                if e.code() == "refused_by_system" && !hint {
                    let path = params.get("path").and_then(|v| v.as_str()).unwrap_or("None").to_string();
                    fail!(Exit::from_code(i64::from(e.exit_code())), "cli:folders.refused_no_app", path = path);
                }
                refused(&e)
            }
        },
        FoldersCmd::Rm(a) => {
            let path = absolute_of(&a.path).to_string_lossy().into_owned();
            match manage::remove_scan_folder(&locs(), &path, "cli", None) {
                Ok(stored) => say!("cli:folders.removed", path = stored),
                Err(e) => refused(&e),
            }
        }
        FoldersCmd::List(a) => {
            let found = manage::scan_folders(&locs()).unwrap_or_else(|e| refused(&e));
            if a.as_json {
                let rows: Vec<_> =
                    found.iter().map(|f| json!({"path": f.path, "added_at": f.added_at, "source": f.source})).collect();
                echo(&dumps(&json!({"folders": rows})));
                return;
            }
            if found.is_empty() {
                say!("cli:folders.none");
                return;
            }
            for f in &found {
                say!(format!("cli:folders.item_{}", f.source), path = &f.path, at = &f.added_at);
            }
        }
    }
}
