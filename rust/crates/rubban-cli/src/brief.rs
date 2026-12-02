//! `rub brief show|edit|add-doc|rm-doc` (cli/brief.py, 002 FR-050). The brief is edited in
//! Rubban's own config; `edit` opens `$VISUAL`/`$EDITOR` on a private working copy in Rubban's
//! state, and saves only if nobody saved the brief meanwhile.

use std::io::Read;
use std::path::{Path, PathBuf};

use rubban_core::config::brief::{self, BriefError, Error};
use rubban_core::messages::Arg;
use rubban_core::paths::{self, Locations};
use rubban_core::store::db;
use rusqlite::Connection;
use serde_json::json;

use crate::common::{Exit, dumps_indent, echo, expand, fail_text, load_workspace, locations, m_with, ready};
use crate::tree::*;
use crate::{fail, m, say};

fn open(workspace: Option<&str>) -> (Locations, Connection, String) {
    let locs = locations(&[]);
    let ws = load_workspace(&locs, workspace);
    let locs = ready(&locs, &ws);
    let conn = db::connect(&locs.database()).unwrap_or_else(|e| fail_text(Exit::Failure, &e.to_string()));
    (locs, conn, ws.name)
}

fn refused(e: Error) -> ! {
    match e {
        Error::Brief(b) => refused_brief(&b),
        other => fail_text(Exit::Failure, &other.to_string()),
    }
}

fn refused_brief(b: &BriefError) -> ! {
    let code = match b.code.as_str() {
        "stale_revision" | "too_many_docs" => Exit::Conflict,
        "symlink" => Exit::Precondition,
        _ => Exit::Usage,
    };
    let defaults = vec![("name", Arg::from("")), ("max", Arg::from(brief::MAX_INSTRUCTIONS)), ("revision", Arg::from(""))];
    fail_text(code, &m_with(&format!("cli:brief.error.{}", b.code), defaults, &b.params))
}

fn change(workspace: Option<&str>, run: impl FnOnce(&Locations, &Connection, &str) -> Result<i64, Error>) {
    let (locs, conn, name) = open(workspace);
    let revision = run(&locs, &conn, &name).unwrap_or_else(|e| refused(e));
    say!("cli:brief.saved", name = &name, revision = revision);
}

pub fn run(cmd: BriefCmd) {
    match cmd {
        BriefCmd::Show(a) => show(a.workspace.as_deref(), a.as_json),
        BriefCmd::Edit(a) => edit(a.workspace.as_deref(), a.source.as_deref()),
        BriefCmd::AddDoc(a) => {
            let source = expand(&a.path);
            if !source.is_file() {
                fail!(Exit::Usage, "cli:brief.unreadable", path = a.path.as_path());
            }
            if source.metadata().map(|md| md.len() as usize).unwrap_or(0) > brief::MAX_DOCS_BYTES {
                refused_brief(&BriefError { code: "docs_too_large".into(), params: vec![] });
            }
            let data = std::fs::read(&source).unwrap_or_else(|e| fail_text(Exit::Failure, &e.to_string()));
            let target = a.name.clone().unwrap_or_else(|| file_name(&source));
            change(a.workspace.as_deref(), |l, c, ws| brief::add_doc(l, c, ws, &target, &data, None));
        }
        BriefCmd::RmDoc(a) => change(a.workspace.as_deref(), |l, c, ws| brief::remove_doc(l, c, ws, &a.name, None)),
    }
}

fn file_name(p: &Path) -> String {
    p.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default()
}

fn show(workspace: Option<&str>, as_json: bool) {
    let (locs, conn, name) = open(workspace);
    let b = brief::read_brief(&locs, &conn, &name).unwrap_or_else(|e| refused(e));
    if as_json {
        let out = json!({
            "project": name, "revision": b.revision, "instructions": b.instructions,
            "docs": b.docs.iter().map(|d| json!({"name": d.name, "size": d.size})).collect::<Vec<_>>(),
            "updated_at": b.updated_at,
        });
        echo(&dumps_indent(&out, false));
        return;
    }
    let Some(revision) = b.revision else {
        say!("cli:brief.none", name = &name);
        return;
    };
    say!("cli:brief.header", name = &name, revision = revision, at = b.updated_at.as_deref().unwrap_or("-"));
    echo(&if b.instructions.is_empty() { m!("cli:brief.no_instructions") } else { b.instructions.clone() });
    say!("cli:brief.docs_header", count = b.docs.len());
    for d in &b.docs {
        say!("cli:brief.doc", name = &d.name, size = d.size);
    }
}

fn edit(workspace: Option<&str>, source: Option<&str>) {
    let (locs, conn, name) = open(workspace);
    let current = brief::read_brief(&locs, &conn, &name).unwrap_or_else(|e| refused(e));
    let text = match source {
        Some("-") => {
            // a read or decode error saves nothing (never an empty brief in its place)
            let mut s = String::new();
            if std::io::stdin().read_to_string(&mut s).is_err() {
                fail!(Exit::Usage, "cli:brief.unreadable", path = "-");
            }
            s
        }
        Some(path) => match std::fs::read(paths::expand_user(path)).ok().and_then(|b| String::from_utf8(b).ok()) {
            Some(t) => t,
            None => fail!(Exit::Usage, "cli:brief.unreadable", path = path),
        },
        None => edit_in_editor(&locs, &current.instructions),
    };
    if text == current.instructions {
        say!("cli:brief.unchanged");
        return;
    }
    let revision =
        brief::save_instructions(&locs, &conn, &name, &text, current.revision, None).unwrap_or_else(|e| refused(e));
    say!("cli:brief.saved", name = &name, revision = revision);
}

fn editor() -> Vec<String> {
    let command = std::env::var("VISUAL").ok().filter(|v| !v.is_empty()).or_else(|| std::env::var("EDITOR").ok().filter(|v| !v.is_empty()));
    match command.and_then(|c| rubban_core::autostart::shlex_split(&c)) {
        Some(argv) if !argv.is_empty() => argv,
        _ => fail!(Exit::Precondition, "cli:brief.no_editor"),
    }
}

/// A private working copy in Rubban's state, removed afterwards.
fn edit_in_editor(locs: &Locations, text: &str) -> String {
    // before the working copy exists: `fail!` exits without running destructors
    let argv = editor();
    let folder = paths::ensure_private_dir(&locs.state.join("tmp")).unwrap_or_else(|e| fail_text(Exit::Failure, &e.to_string()));
    let tmp: PathBuf = folder.join(format!("brief-{}.md", uuid::Uuid::new_v4().simple()));
    struct Gone(PathBuf);
    impl Drop for Gone {
        fn drop(&mut self) {
            let _ = std::fs::remove_file(&self.0);
        }
    }
    if let Err(e) = paths::write_private_file(&tmp, text.as_bytes()) {
        fail_text(Exit::Failure, &e.to_string());
    }
    let guard = Gone(tmp.clone());
    let status = std::process::Command::new(&argv[0]).args(&argv[1..]).arg(&tmp).status();
    let result = match status {
        Err(_) => Err((Exit::Precondition, m!("cli:brief.no_editor"))),
        Ok(s) if !s.success() => Err((Exit::Failure, m!("cli:brief.editor_failed", code = s.code().unwrap_or(1)))),
        Ok(_) => std::fs::read(&tmp)
            .ok()
            .and_then(|b| String::from_utf8(b).ok())
            .ok_or_else(|| (Exit::Usage, m!("cli:brief.unreadable", path = tmp.as_path()))),
    };
    drop(guard);
    result.unwrap_or_else(|(code, msg)| fail_text(code, &msg))
}
