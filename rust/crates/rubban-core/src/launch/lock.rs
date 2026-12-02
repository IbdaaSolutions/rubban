//! Port of src/rubban/launch/lock.py: per-project start/stop locks and the record of running
//! projects (002 research R4, D-26).
//!
//! `<state>/locks/<ws>.lock` is held (`flock`) for the whole of one project's start or stop;
//! `<state>/running/<ws>` records that a project was started and not yet stopped. Python's
//! context managers become guards: the lock is held until the returned value is dropped.

use std::fs::{self, File, OpenOptions};
use std::io;
use std::os::fd::AsRawFd;
use std::os::unix::fs::OpenOptionsExt;
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

use crate::paths::{self, Locations, LocationError};

#[derive(Debug, thiserror::Error)]
pub enum LockError {
    /// Another command is starting or stopping this same project right now.
    #[error("workspace locked: {0}")]
    WorkspaceLocked(String),
    /// A reset holds the barrier (012 research R11): new work is refused (503 `resetting`).
    #[error("resetting: {0}")]
    Resetting(String),
    /// Work still holds the barrier: a reset that would not wait cannot begin.
    #[error("barrier busy: {0}")]
    BarrierBusy(String),
    #[error(transparent)]
    Location(#[from] LocationError),
    #[error(transparent)]
    Io(#[from] io::Error),
}

pub type Result<T> = std::result::Result<T, LockError>;

/// An open, locked file; closing it (drop) releases the lock.
#[derive(Debug)]
pub struct Flock {
    _file: File,
}

fn lock_path(locs: &Locations, workspace: &str) -> PathBuf {
    locs.state.join("locks").join(format!("{workspace}.lock"))
}

fn marker(locs: &Locations, workspace: &str) -> PathBuf {
    locs.state.join("running").join(workspace)
}

fn open_lock(path: &Path, nofollow: bool) -> io::Result<File> {
    let mut o = OpenOptions::new();
    o.read(true).write(true).create(true).mode(paths::FILE_MODE);
    if nofollow {
        o.custom_flags(libc::O_NOFOLLOW);
    }
    o.open(path)
}

/// `flock(op)`; Ok(false) when non-blocking and held elsewhere.
fn flock(f: &File, op: libc::c_int) -> io::Result<bool> {
    loop {
        // SAFETY: valid fd.
        if unsafe { libc::flock(f.as_raw_fd(), op) } == 0 {
            return Ok(true);
        }
        let e = io::Error::last_os_error();
        match e.raw_os_error() {
            Some(libc::EWOULDBLOCK) => return Ok(false),
            Some(libc::EINTR) => continue,
            _ => return Err(e),
        }
    }
}

fn locks_dir(locs: &Locations) -> Result<PathBuf> {
    paths::ensure_private_dir(&locs.state)?;
    Ok(paths::ensure_private_dir(&locs.state.join("locks"))?)
}

/// Projects recorded as started, oldest first.
pub fn running(locs: &Locations) -> Vec<String> {
    adopt_legacy(locs);
    let Ok(rd) = fs::read_dir(locs.state.join("running")) else { return vec![] };
    let mut markers: Vec<(std::time::SystemTime, String)> = rd
        .flatten()
        .filter(|e| e.path().is_file())
        .filter_map(|e| {
            let mtime = e.metadata().ok()?.modified().ok()?;
            Some((mtime, e.file_name().to_string_lossy().into_owned()))
        })
        .collect();
    markers.sort();
    markers.into_iter().map(|(_, n)| n).collect()
}

/// 001 recorded its one active workspace in `<state>/active.lock`: keep it running.
fn adopt_legacy(locs: &Locations) {
    let legacy = locs.state.join("active.lock");
    if let Ok(text) = fs::read_to_string(&legacy) {
        let name = text.trim();
        if !name.is_empty() {
            let _ = mark(locs, name);
        }
        let _ = fs::remove_file(&legacy);
    }
}

/// The oldest running project (001 API alias).
pub fn holder(locs: &Locations) -> Option<String> {
    running(locs).into_iter().next()
}

fn flock_ws(locs: &Locations, workspace: &str) -> Result<Flock> {
    locks_dir(locs)?;
    let f = open_lock(&lock_path(locs, workspace), false)?;
    if !flock(&f, libc::LOCK_EX | libc::LOCK_NB)? {
        return Err(LockError::WorkspaceLocked(workspace.to_string()));
    }
    Ok(Flock { _file: f })
}

/// A held project lock (`hold`). Call `finish` once the operation succeeded: for a stop it
/// clears the running record under the lock. Dropping without `finish` keeps the record (a stop
/// that failed did not stop everything).
#[derive(Debug)]
pub struct Hold {
    locs: Locations,
    workspace: String,
    release: bool,
    _lock: Flock,
}

impl Hold {
    pub fn finish(self) -> Result<()> {
        if self.release {
            match fs::remove_file(marker(&self.locs, &self.workspace)) {
                Ok(()) => {}
                Err(e) if e.kind() == io::ErrorKind::NotFound => {}
                Err(e) => return Err(e.into()),
            }
        }
        Ok(())
    }
}

/// Hold this project's lock for a whole start (`release=false`) or stop operation. A start
/// records the project as running on entry unless `mark_on_entry` is false.
pub fn hold(locs: &Locations, workspace: &str, release: bool, mark_on_entry: bool) -> Result<Hold> {
    let lock = flock_ws(locs, workspace)?;
    if !release && mark_on_entry {
        mark(locs, workspace)?;
    }
    Ok(Hold { locs: locs.clone(), workspace: workspace.to_string(), release, _lock: lock })
}

/// A conversation started in `workspace`: the project runs (Codex G005-2). No lock.
pub fn mark_running(locs: &Locations, workspace: &str) -> Result<()> {
    mark(locs, workspace)
}

fn mark(locs: &Locations, workspace: &str) -> Result<()> {
    paths::ensure_private_dir(&locs.state.join("running"))?;
    let m = marker(locs, workspace);
    if !m.exists() {
        paths::write_private_file(&m, b"")?;
    }
    Ok(())
}

/// Seconds a start waits for another start of the same session to finish.
pub const LAUNCH_WAIT: Duration = Duration::from_secs(15);

fn launch_lock_path(locs: &Locations, workspace: &str, name: &str) -> PathBuf {
    locs.state.join("locks").join(format!("launch-{workspace}-{name}.lock"))
}

/// Serialise every launch into one member's (or the lead's) tmux session, across processes.
/// WorkspaceLocked if another start holds it longer than `wait` (zero: one attempt).
pub fn launching(locs: &Locations, workspace: &str, name: &str, wait: Duration) -> Result<Flock> {
    locks_dir(locs)?;
    let f = open_lock(&launch_lock_path(locs, workspace, name), false)?;
    let deadline = Instant::now() + wait;
    loop {
        if flock(&f, libc::LOCK_EX | libc::LOCK_NB)? {
            return Ok(Flock { _file: f });
        }
        if Instant::now() >= deadline {
            return Err(LockError::WorkspaceLocked(workspace.to_string()));
        }
        std::thread::sleep(Duration::from_millis(50));
    }
}

/// One writer at a time for a project's definition (Codex G006-3). Blocks.
pub fn config(locs: &Locations, workspace: &str) -> Result<Flock> {
    locks_dir(locs)?;
    let f = open_lock(&locs.state.join("locks").join(format!("config-{workspace}.lock")), false)?;
    flock(&f, libc::LOCK_EX)?;
    Ok(Flock { _file: f })
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum BarrierMode {
    Shared,
    Exclusive,
}

/// store::reset::RESET_FILE: a reset is pending or under way.
pub const RESET_MARKER: &str = "reset.json";

fn barrier_path(locs: &Locations) -> PathBuf {
    locs.state.join("reset.lock")
}

/// The reset barrier on `<state>/reset.lock` (012 research R11). Work holds it shared; a reset
/// holds it exclusive. `wait=false` makes one attempt. A shared hold is also refused while the
/// reset marker exists (checked once held: flock has no writer preference).
pub fn reset_barrier(locs: &Locations, mode: BarrierMode, wait: bool) -> Result<Flock> {
    paths::ensure_private_dir(&locs.state)?;
    let path = barrier_path(locs);
    let f = open_lock(&path, true)?;
    let op = if mode == BarrierMode::Shared { libc::LOCK_SH } else { libc::LOCK_EX };
    if !flock(&f, if wait { op } else { op | libc::LOCK_NB })? {
        let p = path.display().to_string();
        return Err(match mode {
            BarrierMode::Shared => LockError::Resetting(p),
            BarrierMode::Exclusive => LockError::BarrierBusy(p),
        });
    }
    let marker = locs.state.join(RESET_MARKER);
    if mode == BarrierMode::Shared && marker.exists() {
        return Err(LockError::Resetting(marker.display().to_string()));
    }
    Ok(Flock { _file: f })
}

/// Host-wide lock for deciding whether the one shared service starts or stops (D-26). Blocks.
pub fn service(locs: &Locations) -> Result<Flock> {
    locks_dir(locs)?;
    let f = open_lock(&locs.state.join("locks").join("service.lock"), false)?;
    flock(&f, libc::LOCK_EX)?;
    Ok(Flock { _file: f })
}

/// True while some process holds this session's launch lock (a start is mid-way).
pub fn launch_in_progress(locs: &Locations, workspace: &str, name: &str) -> bool {
    let Ok(f) = OpenOptions::new().read(true).write(true).open(launch_lock_path(locs, workspace, name)) else {
        return false;
    };
    match flock(&f, libc::LOCK_EX | libc::LOCK_NB) {
        Ok(true) => {
            let _ = flock(&f, libc::LOCK_UN);
            false
        }
        Ok(false) => true,
        Err(_) => false,
    }
}

/// Record `workspace` as running (a short operation).
pub fn acquire(locs: &Locations, workspace: &str) -> Result<()> {
    hold(locs, workspace, false, true)?.finish()
}

pub fn release(locs: &Locations, workspace: &str) -> Result<()> {
    hold(locs, workspace, true, true)?.finish()
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::PermissionsExt;

    fn locs(t: &Path) -> Locations {
        fs::set_permissions(t, fs::Permissions::from_mode(0o700)).unwrap();
        Locations { config: t.join("c"), state: t.join("s"), runtime: t.join("r") }
    }

    #[test]
    fn hold_marks_and_excludes() {
        let t = tempfile::tempdir().unwrap();
        let l = locs(t.path());
        let h = hold(&l, "web", false, true).unwrap();
        assert!(matches!(hold(&l, "web", true, true), Err(LockError::WorkspaceLocked(_))));
        h.finish().unwrap();
        assert_eq!(running(&l), vec!["web".to_string()]);
        release(&l, "web").unwrap();
        assert!(running(&l).is_empty());
        let _shared = reset_barrier(&l, BarrierMode::Shared, false).unwrap();
        assert!(matches!(reset_barrier(&l, BarrierMode::Exclusive, false), Err(LockError::BarrierBusy(_))));
    }
}
