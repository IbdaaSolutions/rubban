//! One copy of the app at a time. The first takes a lock it holds until it exits; a later launch
//! leaves a request for that copy to show its window, then exits.

use std::fs::{File, OpenOptions};
use std::os::fd::AsRawFd;
use std::os::unix::fs::OpenOptionsExt;
use std::path::PathBuf;
use std::sync::Mutex;

use rubban_core::paths::Locations;

/// The lock's file, kept open for the life of the process.
static HELD: Mutex<Option<File>> = Mutex::new(None);

fn lock_file(locs: &Locations) -> PathBuf {
    locs.runtime.join("desktop.lock")
}

fn request_file(locs: &Locations) -> PathBuf {
    locs.runtime.join("desktop.show")
}

/// True if this is the only copy running (and now holds the lock).
pub fn claim(locs: &Locations) -> std::io::Result<bool> {
    let f = OpenOptions::new().read(true).write(true).create(true).truncate(false).mode(0o600).open(lock_file(locs))?;
    // SAFETY: flock on a descriptor we own.
    if unsafe { libc::flock(f.as_raw_fd(), libc::LOCK_EX | libc::LOCK_NB) } != 0 {
        return Ok(false);
    }
    *HELD.lock().unwrap_or_else(|e| e.into_inner()) = Some(f);
    take_show_request(locs); // one a crashed copy left: not this start's to act on
    Ok(true)
}

/// Give up the lock (an update hands it to the new app; `claim` takes it back on a rollback).
pub fn release() {
    *HELD.lock().unwrap_or_else(|e| e.into_inner()) = None;
}

pub fn request_show(locs: &Locations) {
    let _ = OpenOptions::new().write(true).create(true).truncate(false).mode(0o600).open(request_file(locs));
}

pub fn take_show_request(locs: &Locations) -> bool {
    std::fs::remove_file(request_file(locs)).is_ok()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_second_copy_leaves_a_show_request() {
        let dir = tempfile::tempdir().unwrap();
        let locs = Locations { config: dir.path().into(), state: dir.path().into(), runtime: dir.path().into() };
        assert!(claim(&locs).unwrap());
        // flock locks belong to the open file: a second open in this process is a second copy.
        let other = File::options().read(true).write(true).open(lock_file(&locs)).unwrap();
        assert_ne!(unsafe { libc::flock(other.as_raw_fd(), libc::LOCK_EX | libc::LOCK_NB) }, 0);
        request_show(&locs);
        assert!(take_show_request(&locs));
        assert!(!take_show_request(&locs));
    }
}
