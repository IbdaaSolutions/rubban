//! Port of src/rubban/store/reset.py: deleting removed records and resetting Rubban (012
//! FR-031 to FR-034, research R10, R11).
//!
//! Both delete only inside Rubban's own folders, through descriptors of them (`paths::dir_at`,
//! a descriptor-relative tree removal: never through a link). No member folder and no chosen
//! lead folder is ever opened (Principle II); no Claude Code file is read (Principle I).
//!
//! Reset (R11): the `reset.json` marker first (new work is refused by the barrier), the barrier
//! taken exclusively, every project stopped and every tagged tmux session verified gone (else
//! nothing is deleted), then every row and Rubban's files; `rubban.toml` is kept.
//!
//! Stopping every project needs the launch layer (`launch.project.stop_project`) and the
//! service's console sweep, which live in higher crates: [`run`] takes that step as `stop`, and
//! [`stop_names`] gives the projects it must stop.

use std::ffi::{CStr, CString};
use std::fs::OpenOptions;
use std::io;
use std::os::fd::{AsRawFd, FromRawFd, OwnedFd, RawFd};
use std::os::unix::fs::OpenOptionsExt;
use std::path::Path;
use std::time::{Duration, Instant};

use rusqlite::Connection;
use serde_json::{Value, json};

use super::db::{StoreError, py};
use super::repo::{self, Purged};
use crate::launch::{lock, tmux};
use crate::paths::{self, LocationError, Locations, Root};

/// in the state folder (data-model.md "Files")
pub const RESET_FILE: &str = lock::RESET_MARKER;
/// how long the reset waits for work under way to finish
pub const DRAIN_TIMEOUT: Duration = Duration::from_secs(60);

const CONFIG_FOLDERS: &[&str] = &["workspaces", "briefs"];
const CONFIG_FILES: &[&str] = &["spaces.toml"];
const STATE_FOLDERS: &[&str] = &["workspaces", "plans", "spool", "attachments", "running", "briefs", "tmp"];
/// In `<state>/locks`: these stay (the service's lock and the reset's own).
const KEPT_LOCKS: &[&str] = &["service.lock", "reset-run.lock"];
/// Listed as kept (FR-032): the host settings and the private-data denylist.
pub const KEPT: &[&str] = &["rubban.toml", "private-denylist.txt"];

#[derive(Debug, thiserror::Error)]
pub enum ResetError {
    /// A session did not stop (or tmux could not be read): nothing was deleted (SC-008).
    #[error("{}", if sessions.is_empty() { "unknown".to_owned() } else { sessions.join(", ") })]
    Blocked { sessions: Vec<String>, unknown: bool },
    /// A reset already runs, or work under way did not finish in time: nothing was done.
    #[error("{0}")]
    Busy(String),
    #[error(transparent)]
    Store(#[from] StoreError),
    #[error(transparent)]
    Location(#[from] LocationError),
    #[error(transparent)]
    Lock(#[from] lock::LockError),
    #[error(transparent)]
    Io(#[from] io::Error),
}

impl From<rusqlite::Error> for ResetError {
    fn from(e: rusqlite::Error) -> Self {
        ResetError::Store(e.into())
    }
}

pub type Result<T> = std::result::Result<T, ResetError>;

// --- files ---------------------------------------------------------------------------------------

fn cstr(s: &str) -> io::Result<CString> {
    CString::new(s).map_err(|_| io::Error::from(io::ErrorKind::InvalidInput))
}

fn lstat_at(dir: RawFd, name: &CString) -> io::Result<libc::stat> {
    // SAFETY: valid fd and C string; st is written by fstatat.
    let mut st: libc::stat = unsafe { std::mem::zeroed() };
    if unsafe { libc::fstatat(dir, name.as_ptr(), &mut st, libc::AT_SYMLINK_NOFOLLOW) } != 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(st)
}

fn is_dir(st: &libc::stat) -> bool {
    st.st_mode & libc::S_IFMT == libc::S_IFDIR
}

/// The entry names of the directory `fd` (not `.` or `..`).
fn list_at(fd: RawFd) -> io::Result<Vec<CString>> {
    // SAFETY: fdopendir takes a duplicate we own; closedir closes it.
    let dup = unsafe { libc::fcntl(fd, libc::F_DUPFD_CLOEXEC, 0) };
    if dup < 0 {
        return Err(io::Error::last_os_error());
    }
    let dir = unsafe { libc::fdopendir(dup) };
    if dir.is_null() {
        let e = io::Error::last_os_error();
        unsafe { libc::close(dup) };
        return Err(e);
    }
    let mut out = Vec::new();
    loop {
        let ent = unsafe { libc::readdir(dir) };
        if ent.is_null() {
            break;
        }
        let name = unsafe { std::ffi::CStr::from_ptr((*ent).d_name.as_ptr()) };
        // The bytes as they are on disk: a name that is not UTF-8 must still be deletable.
        if !matches!(name.to_bytes(), b"." | b"..") {
            out.push(name.to_owned());
        }
    }
    unsafe { libc::closedir(dir) };
    Ok(out)
}

/// `shutil.rmtree(name, dir_fd=parent)`: never follows a link (a link is unlinked, not entered).
fn rmtree_at(parent: RawFd, name: &CStr) -> io::Result<()> {
    let gone = |e: &io::Error| e.kind() == io::ErrorKind::NotFound;
    // SAFETY: valid fd and C string.
    let raw = unsafe {
        libc::openat(parent, name.as_ptr(), libc::O_RDONLY | libc::O_DIRECTORY | libc::O_NOFOLLOW | libc::O_CLOEXEC)
    };
    if raw < 0 {
        return Err(io::Error::last_os_error());
    }
    let fd = unsafe { OwnedFd::from_raw_fd(raw) };
    for entry in list_at(fd.as_raw_fd())? {
        // An entry that vanished meanwhile is already what was wanted: go on with the rest, so
        // "deleted" never covers a tree that is partly still there.
        let step = match lstat_at(fd.as_raw_fd(), &entry) {
            Ok(st) if is_dir(&st) => rmtree_at(fd.as_raw_fd(), &entry),
            Ok(_) if unsafe { libc::unlinkat(fd.as_raw_fd(), entry.as_ptr(), 0) } != 0 => Err(io::Error::last_os_error()),
            Ok(_) => Ok(()),
            Err(e) => Err(e),
        };
        match step {
            Err(e) if !gone(&e) => return Err(e),
            _ => {}
        }
    }
    drop(fd);
    if unsafe { libc::unlinkat(parent, name.as_ptr(), libc::AT_REMOVEDIR) } != 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(())
}

fn ignorable(e: &io::Error) -> bool {
    matches!(e.kind(), io::ErrorKind::NotFound | io::ErrorKind::NotADirectory)
        || e.raw_os_error() == Some(libc::ENOTDIR)
}

/// `root/parent…/name` gone, file or folder, never through a link; missing is fine.
fn remove(root: &Path, parent: &[&str], name: &str) -> Result<()> {
    let fd = match paths::dir_at(Root::Path(root), parent, false) {
        Ok(fd) => fd,
        Err(LocationError::Unsafe(_)) => return Ok(()),
        Err(LocationError::Io(e)) if ignorable(&e) => return Ok(()),
        Err(e) => return Err(e.into()),
    };
    let step = || -> io::Result<()> {
        let c = cstr(name)?;
        let st = lstat_at(fd.as_raw_fd(), &c)?;
        if is_dir(&st) {
            rmtree_at(fd.as_raw_fd(), &c)
        } else if unsafe { libc::unlinkat(fd.as_raw_fd(), c.as_ptr(), 0) } != 0 {
            Err(io::Error::last_os_error())
        } else {
            Ok(())
        }
    };
    match step() {
        Ok(()) => Ok(()),
        Err(e) if ignorable(&e) => Ok(()),
        Err(e) => Err(e.into()),
    }
}

/// After `purge_removed` committed: each purged conversation's plan copies and images, and each
/// purged project's state folder and brief (Rubban's folders only).
pub fn purge_files(locs: &Locations, purged: &Purged) -> Result<()> {
    for cid in purged.conversations.iter().flatten() {
        remove(&locs.state, &["plans", "versions"], cid)?;
        remove(&locs.state, &["attachments"], cid)?;
    }
    for ws in purged.workspaces.iter().flatten() {
        remove(&locs.state, &["workspaces"], ws)?;
        remove(&locs.state, &["briefs"], ws)?;
        remove(&locs.config, &["briefs"], ws)?;
    }
    Ok(())
}

/// Delete removed records (every removed agent and project, or just the one named): rows in
/// one transaction, then their files.
pub fn purge(
    conn: &Connection,
    locs: &Locations,
    workspace: Option<&str>,
    agent: Option<&str>,
    project: Option<&str>,
) -> Result<Purged> {
    let purged = repo::purge_removed(conn, workspace, agent, project)?;
    purge_files(locs, &purged)?;
    Ok(purged)
}

// --- the reset marker ----------------------------------------------------------------------------

fn unreadable() -> Value {
    json!({"started_at": null, "phase": "stopping", "by": null})
}

/// The reset under way (`{started_at, phase, by}`), or None. An unreadable marker still means a
/// reset is under way (`phase: stopping`): never "none" (Principle V).
pub fn status(locs: &Locations) -> Option<Value> {
    let raw = match std::fs::read(locs.state.join(RESET_FILE)) {
        Ok(raw) => raw,
        Err(e) if e.kind() == io::ErrorKind::NotFound => return None,
        Err(_) => return Some(unreadable()),
    };
    match serde_json::from_slice::<Value>(&raw) {
        Ok(v @ Value::Object(_))
            if matches!(v.get("phase").and_then(Value::as_str), Some("stopping" | "deleting")) =>
        {
            Some(v)
        }
        _ => Some(unreadable()),
    }
}

pub fn in_progress(locs: &Locations) -> bool {
    locs.state.join(RESET_FILE).exists()
}

fn write_marker(locs: &Locations, phase: &str, started_at: &str, by: Option<&str>) -> Result<()> {
    // `json.dumps({"started_at", "phase", "by"})`, in that key order.
    let by = by.map(|b| py::dumps(&Value::String(b.into()))).unwrap_or_else(|| "null".into());
    let data = format!(
        "{{\"started_at\": {}, \"phase\": {}, \"by\": {by}}}",
        py::dumps(&Value::String(started_at.into())),
        py::dumps(&Value::String(phase.into()))
    );
    let tmp = locs.state.join(format!(".{RESET_FILE}.tmp"));
    paths::write_private_file(&tmp, data.as_bytes())?;
    std::fs::rename(&tmp, locs.state.join(RESET_FILE))?; // owner-only, replaced atomically
    Ok(())
}

fn clear_marker(locs: &Locations) {
    let _ = std::fs::remove_file(locs.state.join(RESET_FILE));
}

// --- stopping ------------------------------------------------------------------------------------

/// Every Rubban-tagged tmux session (main, partner and rub console servers). No tmux binary
/// means none can exist; any other TmuxError propagates: not knowing is never "none".
pub fn live_sessions() -> std::result::Result<Vec<String>, tmux::TmuxError> {
    let found = (|| -> std::result::Result<Vec<String>, tmux::TmuxError> {
        let mut found: Vec<String> =
            tmux::list_sessions()?.into_iter().filter(|s| s.workspace.is_some()).map(|s| s.name).collect();
        {
            let _partner = tmux::partner_server();
            found.extend(tmux::list_sessions()?.into_iter().filter(|s| s.workspace.is_some()).map(|s| s.name));
        }
        found.extend(tmux::console_sessions()?);
        Ok(found)
    })();
    match found {
        Ok(mut f) => {
            f.sort();
            f.dedup();
            Ok(f)
        }
        Err(e) if e.code == "tmux_missing" => Ok(vec![]),
        Err(e) => Err(e),
    }
}

/// The projects a reset must stop, by name, as `rub down --all` finds them: running records,
/// tagged sessions and launches still open. The caller stops each (`stop_project` under
/// `lock::hold(release=true)`), then ends every rub console.
pub fn stop_names(conn: &Connection, locs: &Locations) -> Result<Vec<String>> {
    let mut names: Vec<String> = lock::running(locs);
    if let Ok(sessions) = tmux::list_sessions() {
        names.extend(sessions.into_iter().filter_map(|s| s.workspace));
    }
    names.extend(repo::first_column(conn, "SELECT DISTINCT workspace FROM launch_record WHERE ended_at IS NULL", [])?);
    names.sort();
    names.dedup();
    Ok(names)
}

// --- deleting ------------------------------------------------------------------------------------

fn tables(conn: &Connection) -> Result<Vec<String>> {
    Ok(repo::first_column(
        conn,
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' \
         AND name NOT LIKE 'record_fts%'",
        [],
    )?)
}

/// Every row of every table, in one transaction (schema and `user_version` kept). The foreign
/// keys are checked at commit, when nothing is left to point at anything.
pub fn delete_rows(conn: &Connection) -> Result<()> {
    repo::transaction(conn, || {
        conn.execute_batch("PRAGMA defer_foreign_keys = ON")?;
        for table in tables(conn).map_err(|e| match e {
            ResetError::Store(s) => s,
            other => StoreError::Value(other.to_string()),
        })? {
            conn.execute(&format!("DELETE FROM \"{table}\""), [])?;
        }
        conn.execute("INSERT INTO record_fts (record_fts) VALUES ('delete-all')", [])?;
        Ok(())
    })?;
    conn.execute_batch("PRAGMA wal_checkpoint(TRUNCATE)")?; // gone from every file
    Ok(())
}

/// Rubban's own files of R11 step 3; `rubban.toml` stays.
pub fn delete_files(locs: &Locations) -> Result<()> {
    for name in CONFIG_FOLDERS.iter().chain(CONFIG_FILES) {
        remove(&locs.config, &[], name)?;
    }
    for name in STATE_FOLDERS {
        remove(&locs.state, &[], name)?;
    }
    if let Ok(entries) = std::fs::read_dir(&locs.state) {
        for e in entries.flatten() {
            let n = e.file_name().to_string_lossy().into_owned();
            // Python suppresses OSError around this loop: a stale file that will not go
            // must not fail a reset whose rows are already deleted.
            if n.starts_with("rename-") && n.ends_with(".json") && matches!(remove(&locs.state, &[], &n), Err(ResetError::Io(_) | ResetError::Location(LocationError::Io(_)))) {
                break;
            }
        }
    }
    if let Ok(entries) = std::fs::read_dir(locs.state.join("locks")) {
        for e in entries.flatten() {
            let n = e.file_name().to_string_lossy().into_owned();
            if n.ends_with(".lock") && !KEPT_LOCKS.contains(&n.as_str()) && matches!(remove(&locs.state, &["locks"], &n), Err(ResetError::Io(_) | ResetError::Location(LocationError::Io(_)))) {
                break;
            }
        }
    }
    Ok(())
}

fn delete(conn: &Connection, locs: &Locations) -> Result<()> {
    delete_rows(conn)?;
    delete_files(locs)
}

// --- the reset -----------------------------------------------------------------------------------

/// Held for a whole reset, so a service starting meanwhile never takes the live reset's marker
/// for one a crash left (`finish_interrupted`). Busy when held.
fn running_guard(locs: &Locations) -> Result<std::fs::File> {
    paths::ensure_private_dir(&locs.state.join("locks"))?;
    let f = OpenOptions::new()
        .read(true)
        .write(true)
        .create(true)
        .truncate(false)
        .mode(paths::FILE_MODE)
        .custom_flags(libc::O_NOFOLLOW)
        .open(locs.state.join("locks").join("reset-run.lock"))?;
    // SAFETY: flock on a descriptor we own; closing the file releases it.
    if unsafe { libc::flock(f.as_raw_fd(), libc::LOCK_EX | libc::LOCK_NB) } != 0 {
        return Err(ResetError::Busy("a reset is under way".into()));
    }
    Ok(f)
}

/// What a finished reset reports.
#[derive(Debug, Clone, PartialEq, serde::Serialize)]
pub struct Done {
    pub kept: Vec<&'static str>,
}

impl Default for Done {
    fn default() -> Self {
        Done { kept: KEPT.to_vec() }
    }
}

fn now_seconds() -> String {
    chrono::Utc::now().format("%Y-%m-%dT%H:%M:%S+00:00").to_string()
}

/// The barrier, exclusively: waits (up to `timeout`) for work under way; new work is already
/// refused by the marker.
fn exclusive(locs: &Locations, timeout: Duration) -> Result<lock::Flock> {
    let deadline = Instant::now() + timeout;
    loop {
        match lock::reset_barrier(locs, lock::BarrierMode::Exclusive, false) {
            Ok(f) => return Ok(f),
            Err(lock::LockError::BarrierBusy(_)) => {
                if Instant::now() >= deadline {
                    return Err(ResetError::Busy("work under way did not finish".into()));
                }
                std::thread::sleep(Duration::from_millis(50));
            }
            Err(e) => return Err(e.into()),
        }
    }
}

/// The steps a reset's caller supplies. `stop` stops every project and console (the launch and
/// service layers' `stop_everything`); `alive` defaults to [`live_sessions`].
pub struct ResetHooks<'a> {
    pub on_phase: Option<&'a mut dyn FnMut(&str)>,
    pub stop: &'a mut dyn FnMut(),
    pub alive: Option<&'a mut dyn FnMut() -> std::result::Result<Vec<String>, tmux::TmuxError>>,
    pub drain_timeout: Duration,
}

/// Reset Rubban (R11). Busy (one runs already, or work did not drain) or Blocked (a session
/// left: nothing deleted), with the marker removed either way.
pub fn run(conn: &Connection, locs: &Locations, by: Option<&str>, hooks: ResetHooks) -> Result<Done> {
    paths::ensure_private_dir(&locs.state)?;
    let _guard = running_guard(locs)?;
    run_held(conn, locs, by, hooks)
}

fn run_held(conn: &Connection, locs: &Locations, by: Option<&str>, mut hooks: ResetHooks) -> Result<Done> {
    let started = now_seconds();
    match OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(paths::FILE_MODE)
        .custom_flags(libc::O_NOFOLLOW)
        .open(locs.state.join(RESET_FILE))
    {
        Ok(_) => {}
        Err(e) if e.kind() == io::ErrorKind::AlreadyExists => {
            return Err(ResetError::Busy("a reset is under way".into()));
        }
        Err(e) => return Err(e.into()),
    }
    let mut deleting = false;
    let result = (|| -> Result<()> {
        write_marker(locs, "stopping", &started, by)?; // the "reset pending" marker
        if let Some(f) = hooks.on_phase.as_mut() {
            f("stopping");
        }
        let _barrier = exclusive(locs, hooks.drain_timeout)?;
        (hooks.stop)();
        let left = match hooks.alive.as_mut() {
            Some(f) => f(),
            None => live_sessions(),
        }
        .map_err(|_| ResetError::Blocked { sessions: vec![], unknown: true })?;
        if !left.is_empty() {
            return Err(ResetError::Blocked { sessions: left, unknown: false });
        }
        write_marker(locs, "deleting", &started, by)?;
        deleting = true;
        if let Some(f) = hooks.on_phase.as_mut() {
            f("deleting");
        }
        delete(conn, locs)
    })();
    if result.is_err() && !deleting {
        clear_marker(locs);
    }
    result?;
    clear_marker(locs);
    Ok(Done::default())
}

/// At service start (R11): a reset cut while `deleting` is finished (`"finished"`); one cut
/// while `stopping` deleted nothing, its marker goes (`"interrupted"`). None when none was left.
pub fn finish_interrupted(conn: &Connection, locs: &Locations) -> Result<Option<&'static str>> {
    if status(locs).is_none() {
        return Ok(None);
    }
    let _guard = match running_guard(locs) {
        Ok(g) => g, // held: the reset is not live in another process
        Err(ResetError::Busy(_)) => return Ok(None),
        Err(e) => return Err(e),
    };
    let Some(found) = status(locs) else { return Ok(None) };
    if found.get("phase").and_then(Value::as_str) == Some("deleting") {
        delete(conn, locs)?;
        clear_marker(locs);
        return Ok(Some("finished"));
    }
    clear_marker(locs);
    Ok(Some("interrupted"))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::PermissionsExt;

    /// A purge's files go only inside Rubban's folders: a link planted where a conversation's
    /// folder would be is unlinked, never followed.
    #[test]
    fn purge_files_never_follow_a_link() {
        let d = tempfile::tempdir().unwrap();
        std::fs::set_permissions(d.path(), std::fs::Permissions::from_mode(0o700)).unwrap();
        let locs = Locations { config: d.path().join("c"), state: d.path().join("s"), runtime: d.path().join("r") };
        let outside = d.path().join("member");
        std::fs::create_dir_all(&outside).unwrap();
        std::fs::write(outside.join("keep.txt"), b"x").unwrap();
        let plans = locs.state.join("plans").join("versions");
        paths::ensure_private_dir(&plans).unwrap();
        std::fs::create_dir(plans.join("C1")).unwrap();
        std::fs::write(plans.join("C1").join("a.md"), b"plan").unwrap();
        paths::ensure_private_dir(&locs.state.join("attachments")).unwrap();
        std::os::unix::fs::symlink(&outside, locs.state.join("attachments").join("C1")).unwrap();
        let purged = Purged { conversations: Some(vec!["C1".into()]), ..Default::default() };
        purge_files(&locs, &purged).unwrap();
        assert!(!plans.join("C1").exists());
        assert!(std::fs::symlink_metadata(locs.state.join("attachments").join("C1")).is_err());
        assert!(outside.join("keep.txt").exists());
    }
}
