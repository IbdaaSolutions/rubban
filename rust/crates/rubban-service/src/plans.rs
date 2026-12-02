//! owner: service-conversation agent
//!
//! Plan documents of lead plan conversations (FR-045; Constitution VI, the plan exception).
//! Port of `service/plans.py`.
//!
//! A lead plan launch writes its plans into `<lead folder>/plans/<launch_id>/`. On each verified
//! Stop and each board open, the newest `*.md` there written while the conversation owned the
//! launch becomes the conversation's latest version, as an owner-only copy in
//! `<state>/plans/versions/<conversation_id>/<sha256>.md`. Folders are reached one descriptor
//! at a time from the state folder, never through a link; work is bounded (`MAX_ENTRIES` names,
//! `MAX_BYTES + 1` bytes). Nothing else a session writes is read or kept.

use std::os::fd::{AsRawFd, OwnedFd, RawFd};

use chrono::{DateTime, Duration, Utc};
use rubban_core::launch::lock;
use rubban_core::paths::{self, Locations, Root};
use rubban_core::store::db::{self, StoreError};
use rubban_core::store::repo::{self, Launch, PlanVersion};
use rusqlite::Connection;
use sha2::{Digest, Sha256};

use crate::attachments;
use crate::files::{DIR_FLAGS, at};

pub const MAX_BYTES: usize = 256 * 1024;
pub const MAX_VERSIONS: usize = 20;
pub const MAX_ENTRIES: usize = 1000;
const VERSIONS: [&str; 2] = ["plans", "versions"];

struct Found {
    name: String,
    sha256: String,
    data: Vec<u8>,
    size: i64,
    truncated: bool,
    written_at: String,
}

fn iso(ts: f64) -> String {
    let secs = ts.floor() as i64;
    let micros = ((ts - secs as f64) * 1e6).round() as u32;
    DateTime::<Utc>::from_timestamp(secs, micros.min(999_999) * 1000)
        .unwrap_or_default()
        .format("%Y-%m-%dT%H:%M:%S%.6f+00:00")
        .to_string()
}

fn timestamp(s: &str) -> Option<f64> {
    db::py::fromisoformat(s).map(|d| d.timestamp() as f64 + d.timestamp_subsec_micros() as f64 / 1e6)
}

/// A descriptor of `<lead folder>/plans/<launch>` (or of `plans` with `parent`), opened step by
/// step from the state folder without following any link; None for a member launch or when any
/// step is missing or not a real directory.
fn plan_folder(locs: &Locations, launch: &Launch, parent: bool) -> Option<OwnedFd> {
    if launch.kind != "lead_session" {
        return None;
    }
    let lead = locs.lead_dir(&launch.workspace);
    let rel = lead.strip_prefix(&locs.state).ok()?;
    let mut parts: Vec<String> = rel.iter().map(|p| p.to_string_lossy().into_owned()).collect();
    parts.push(rubban_launch::settings::PLANS_FOLDER.to_string());
    if !parent {
        parts.push(launch.id.clone());
    }
    let mut fd = at::open(None, &locs.state.to_string_lossy(), DIR_FLAGS, 0).ok()?;
    for part in &parts {
        fd = at::open(Some(fd.as_raw_fd()), part, DIR_FLAGS, 0).ok()?;
    }
    Some(fd)
}

fn read_plan(dir: RawFd, name: &str, written_at: String) -> Option<Found> {
    let fd = at::open(Some(dir), name, libc::O_RDONLY | libc::O_NOFOLLOW | libc::O_NONBLOCK | libc::O_CLOEXEC, 0).ok()?;
    let st = at::fstat(fd.as_raw_fd()).ok()?;
    if !at::is_reg(&st) {
        return None;
    }
    let kept = at::pread(fd.as_raw_fd(), 0, MAX_BYTES + 1).ok()?;
    let truncated = kept.len() > MAX_BYTES;
    let mut data = kept[..kept.len().min(MAX_BYTES)].to_vec();
    if truncated {
        // never end on half a character (Python's decode "ignore": invalid bytes dropped)
        data = data.utf8_chunks().flat_map(|c| c.valid().as_bytes().to_vec()).collect();
    }
    let size = (st.st_size as i64).max(kept.len() as i64);
    let sha256 = hex::encode(Sha256::digest(&data));
    Some(Found { name: name.to_string(), sha256, data, size, truncated, written_at })
}

/// Written while `conversation_id` owned the launch: from its from_at up to its to_at.
fn owned(sessions: &[(String, String, Option<String>)], conversation_id: &str, mtime: f64) -> bool {
    sessions.iter().any(|(cid, start, end)| {
        cid == conversation_id
            && timestamp(start).is_some_and(|s| s <= mtime)
            && end.as_deref().is_none_or(|e| timestamp(e).is_some_and(|e| mtime < e))
    })
}

/// (name, modified time) of the regular `*.md` files directly in the folder, bounded.
fn entries(dir: RawFd) -> Vec<(String, f64)> {
    let Ok(names) = at::listdir(dir, MAX_ENTRIES) else { return Vec::new() };
    names
        .into_iter()
        .filter(|n| n.ends_with(".md"))
        .filter_map(|n| {
            let st = at::lstat_at(dir, &n).ok()?;
            at::is_reg(&st).then(|| (n, at::mtime(&st)))
        })
        .collect()
}

fn versions_dir(locs: &Locations, conversation_id: &str, create: bool) -> Option<OwnedFd> {
    paths::dir_at(Root::Path(&locs.state), &[VERSIONS[0], VERSIONS[1], conversation_id], create).ok()
}

/// One capture or clear of a conversation's plans at a time, across threads and processes.
fn guarded(locs: &Locations, conversation_id: &str) -> Result<lock::Flock, StoreError> {
    lock::config(locs, &format!(".plans-{conversation_id}")).map_err(|e| StoreError::Io(std::io::Error::other(e.to_string())))
}

/// Make the launch's newest plan written while `conversation_id` owned it the latest version
/// of that conversation; None when nothing changed. `max_age_days` skips a document too old.
pub fn capture(
    conn: &Connection,
    locs: &Locations,
    launch_id: &str,
    conversation_id: &str,
    max_age_days: Option<i64>,
) -> Result<Option<PlanVersion>, StoreError> {
    let _g = guarded(locs, conversation_id)?;
    capture_held(conn, locs, launch_id, conversation_id, max_age_days)
}

fn capture_held(
    conn: &Connection,
    locs: &Locations,
    launch_id: &str,
    conversation_id: &str,
    max_age_days: Option<i64>,
) -> Result<Option<PlanVersion>, StoreError> {
    let Some(launch) = repo::get_launch(conn, launch_id)? else { return Ok(None) };
    let sessions = repo::launch_sessions(conn, launch_id)?;
    let cutoff = max_age_days.map(|d| (Utc::now() - Duration::days(d)).timestamp() as f64);
    let Some(dir) = plan_folder(locs, &launch, false) else { return Ok(None) };
    let mine = entries(dir.as_raw_fd())
        .into_iter()
        .filter(|(_, m)| owned(&sessions, conversation_id, *m) && cutoff.is_none_or(|c| *m >= c))
        .max_by(|a, b| a.1.total_cmp(&b.1).then_with(|| a.0.cmp(&b.0)));
    let Some((name, mtime)) = mine else { return Ok(None) };
    let Some(found) = read_plan(dir.as_raw_fd(), &name, iso(mtime)) else { return Ok(None) };
    drop(dir);
    let versions = repo::plan_versions(conn, conversation_id)?;
    if versions.first().is_some_and(|v| v.sha256 == found.sha256) {
        return Ok(None); // already the latest
    }
    if versions.iter().any(|v| v.sha256 == found.sha256) {
        // Back to earlier content (A -> B -> A): that version is the latest again.
        repo::touch_plan_version(conn, conversation_id, &found.sha256, &found.written_at)?;
        return Ok(repo::plan_versions(conn, conversation_id)?.into_iter().next());
    }
    let fd = versions_dir(locs, conversation_id, true)
        .ok_or_else(|| StoreError::Io(std::io::Error::other("plan versions folder")))?;
    paths::write_at(fd.as_raw_fd(), &format!("{}.md", found.sha256), &found.data)?;
    repo::add_plan_version(
        conn,
        conversation_id,
        &found.sha256,
        &found.name,
        found.size,
        found.truncated,
        Some(&found.written_at),
    )?;
    for old in repo::plan_versions(conn, conversation_id)?.into_iter().skip(MAX_VERSIONS) {
        drop_version(conn, locs, &old)?;
    }
    Ok(repo::plan_versions(conn, conversation_id)?.into_iter().next())
}

/// On board open: capture from the launch this conversation is running in now, if any.
pub fn capture_open(conn: &Connection, locs: &Locations, conversation_id: &str, max_age_days: Option<i64>) -> Result<(), StoreError> {
    for lid in repo::conversation_launches(conn, conversation_id)? {
        let Some(launch) = repo::get_launch(conn, &lid)? else { continue };
        let current = repo::current_session(conn, &lid)?;
        if launch.ended_at.is_none() && current.is_some_and(|c| c.0 == conversation_id) {
            capture(conn, locs, &lid, conversation_id, max_age_days)?;
        }
    }
    Ok(())
}

fn drop_version(conn: &Connection, locs: &Locations, v: &PlanVersion) -> Result<(), StoreError> {
    repo::delete_plan_version(conn, &v.conversation_id, &v.sha256)?;
    if let Some(fd) = versions_dir(locs, &v.conversation_id, false) {
        let _ = at::unlink(fd.as_raw_fd(), &format!("{}.md", v.sha256), 0);
    }
    Ok(())
}

/// Remove versions whose document is older than the project's age limit.
pub fn expire(conn: &Connection, locs: &Locations, conversation_id: &str, max_age_days: i64) -> Result<usize, StoreError> {
    let cutoff = Utc::now() - Duration::days(max_age_days);
    let gone: Vec<PlanVersion> = repo::plan_versions(conn, conversation_id)?
        .into_iter()
        .filter(|v| db::py::fromisoformat(&v.captured_at).is_some_and(|t| t < cutoff))
        .collect();
    for v in &gone {
        drop_version(conn, locs, v)?;
    }
    Ok(gone.len())
}

/// The newest kept version and its text. Unknown limits (None) never delete.
pub fn latest(
    conn: &Connection,
    locs: &Locations,
    conversation_id: &str,
    max_age_days: Option<i64>,
) -> Result<Option<(PlanVersion, String)>, StoreError> {
    if let Some(days) = max_age_days {
        expire(conn, locs, conversation_id, days)?;
    }
    for v in repo::plan_versions(conn, conversation_id)? {
        if let Some(text) = read_text(locs, &v) {
            return Ok(Some((v, text)));
        }
    }
    Ok(None)
}

pub fn read_text(locs: &Locations, v: &PlanVersion) -> Option<String> {
    let fd = versions_dir(locs, &v.conversation_id, false)?;
    let data = paths::read_at(fd.as_raw_fd(), &format!("{}.md", v.sha256), MAX_BYTES).ok()??;
    Some(String::from_utf8_lossy(&data[..data.len().min(MAX_BYTES)]).into_owned())
}

/// The clear action: every version and its copy, and the source documents this conversation
/// owns. A launch folder goes whole only when no other conversation used the launch.
pub fn clear(conn: &Connection, locs: &Locations, conversation_id: &str) -> Result<(), StoreError> {
    let _g = guarded(locs, conversation_id)?;
    repo::clear_plan_versions(conn, conversation_id)?;
    if let Ok(fd) = paths::dir_at(Root::Path(&locs.state), &VERSIONS, false) {
        let _ = at::rmtree(fd.as_raw_fd(), conversation_id); // never through a link
    }
    for lid in repo::conversation_launches(conn, conversation_id)? {
        let Some(launch) = repo::get_launch(conn, &lid)? else { continue };
        let sessions = repo::launch_sessions(conn, &lid)?;
        if sessions.iter().all(|(cid, _, _)| cid == conversation_id) {
            if let Some(plans_fd) = plan_folder(locs, &launch, true) {
                let _ = at::rmtree(plans_fd.as_raw_fd(), &lid);
            }
            continue;
        }
        let Some(dir) = plan_folder(locs, &launch, false) else { continue };
        for (name, mtime) in entries(dir.as_raw_fd()) {
            if owned(&sessions, conversation_id, mtime) {
                let _ = at::unlink(dir.as_raw_fd(), &name, 0);
            }
        }
    }
    Ok(())
}

/// The one clear action (FR-035): the record and its search entries, its plan documents and
/// their sources, the review marks, every image attached to its messages, its usage readings,
/// its file versions, notes and marks, and its past board locks (an open lock stays). Returns
/// the messages removed. `attachment_folder` false leaves the images' folder to the caller.
pub fn clear_record(conn: &Connection, locs: &Locations, conversation_id: &str, attachment_folder: bool) -> Result<usize, StoreError> {
    let removed = repo::clear_conversation(conn, conversation_id)?;
    attachments::delete_for_conversation(conn, locs, conversation_id, attachment_folder)?;
    clear(conn, locs, conversation_id)?;
    repo::clear_reviews(conn, conversation_id)?;
    repo::clear_usage(conn, conversation_id)?;
    repo::clear_workbench(conn, conversation_id)?;
    repo::clear_session_locks(conn, conversation_id)?;
    Ok(removed)
}
