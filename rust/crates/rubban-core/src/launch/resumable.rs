//! Port of src/rubban/launch/resumable.py: can a stopped conversation be resumed? A labelled
//! candidate signal (research R6, F13, S6).
//!
//! Claude Code keeps each conversation at
//! `<config>/projects/<real path of its folder, every non-alphanumeric as "-">/<session id>.jsonl`.
//! Rubban only `stat`s that path and checks it is readable; it never opens or reads a transcript
//! (Constitution I, VII). "available" is not a promise.

use std::ffi::CString;
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::FileTypeExt;
use std::path::{Path, PathBuf};

use crate::store::repo::Conversation;
use crate::versioncheck;

/// launch.argv.WORKTREES: where Claude Code makes its copies inside a member (research F9).
pub const WORKTREES: &str = ".claude/worktrees";

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Resumable {
    /// "available" | "no" | "unknown"
    pub value: &'static str,
    /// for "no": never_bound | expired | version | failed
    pub reason: Option<&'static str>,
}

impl Resumable {
    fn of(value: &'static str, reason: Option<&'static str>) -> Self {
        Resumable { value, reason }
    }
}

/// launch.argv.copy_folder: where Claude Code creates (or reuses) the copy `slug` inside a member.
pub fn copy_folder(member_folder: &Path, slug: &str) -> PathBuf {
    member_folder.join(WORKTREES).join(slug)
}

pub fn claude_home() -> PathBuf {
    match std::env::var_os("CLAUDE_CONFIG_DIR").filter(|v| !v.is_empty()) {
        Some(d) => PathBuf::from(d),
        None => crate::paths::home_dir().unwrap_or_default().join(".claude"),
    }
}

/// `os.path.realpath`: links resolved, a missing tail kept as written.
fn realpath(p: &Path) -> PathBuf {
    crate::paths::resolve_path(p)
}

/// The name Claude Code keeps a folder's conversations and auto-memory under: its real path
/// with every non-alphanumeric character as "-" (measured S6; 007 research W5).
pub fn encoded(folder: &Path) -> String {
    realpath(folder).to_string_lossy().chars().map(|c| if c.is_ascii_alphanumeric() { c } else { '-' }).collect()
}

pub fn transcript_path(folder: &Path, session_id: &str, home: Option<&Path>) -> PathBuf {
    let home = home.map(Path::to_path_buf).unwrap_or_else(claude_home);
    home.join("projects").join(encoded(folder)).join(format!("{session_id}.jsonl"))
}

fn access(p: &Path, mode: libc::c_int) -> bool {
    let Ok(c) = CString::new(p.as_os_str().as_bytes()) else { return false };
    // SAFETY: valid C string.
    unsafe { libc::access(c.as_ptr(), mode) == 0 }
}

pub fn check(c: &Conversation, claude_version: Option<&[u32]>) -> Resumable {
    let Some(session_id) = &c.claude_session_id else { return Resumable::of("no", Some("never_bound")) };
    if !versioncheck::supports("resume", claude_version) {
        return Resumable::of("no", Some("version"));
    }
    if c.resume_failed.as_deref().is_some_and(|s| !s.is_empty()) {
        return Resumable::of("no", Some("failed"));
    }
    let Some(folder) = c.folder.as_deref().filter(|f| !f.is_empty()) else {
        return Resumable::of("unknown", None);
    };
    let home = claude_home();
    let projects = home.join("projects");
    if !projects.is_dir() || !access(&projects, libc::R_OK | libc::X_OK) {
        return Resumable::of("unknown", None); // cannot look: never claim either way
    }
    let mut folder = PathBuf::from(folder);
    if let Some(wt) = c.worktree.as_deref().filter(|w| !w.is_empty()) {
        folder = copy_folder(&folder, wt); // a copy's conversation lives under the copy's path (S5)
    }
    let path = transcript_path(&folder, session_id, Some(&home));
    let md = match std::fs::metadata(&path) {
        Ok(m) => m,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Resumable::of("no", Some("expired")),
        Err(_) => return Resumable::of("unknown", None),
    };
    let ft = md.file_type();
    if !ft.is_file() || ft.is_fifo() || md.len() == 0 || !access(&path, libc::R_OK) {
        return Resumable::of("no", Some("expired"));
    }
    Resumable::of("available", None)
}
