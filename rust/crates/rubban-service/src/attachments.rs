//! owner: service-conversation agent
//!
//! Images attached to board messages (006 US2, research R1 and R6). Port of
//! `service/attachments.py`.
//!
//! Kept in Rubban's own state folder, never in a member (Principle II), as
//! `<state>/attachments/<conversation_id>/<attachment_id>.<ext>` (folders 0700, files 0600), and
//! named to the session by absolute path. The type is decided by the first bytes only; the
//! name the owner gave is display text, never part of a path. An upload takes a slot before
//! its body is read (`UploadSlots::hold`), streams to a temporary file, is fsynced and renamed,
//! then recorded with the quota checked again. Every file operation goes through a descriptor
//! of the state folder (`paths::dir_at`), never through a link.

use std::collections::HashMap;
use std::os::fd::{AsRawFd, OwnedFd};
use std::path::PathBuf;
use std::sync::Mutex;

use chrono::{DateTime, Duration, Utc};
use futures::{Stream, StreamExt};
use rubban_core::paths::{self, Locations, Root};
use rubban_core::store::db::{self, StoreError};
use rubban_core::store::repo::{self, Attachment, NewAttachment};
use rusqlite::Connection;

use crate::composer::Db;
use crate::files::at;

pub const MAX_BYTES: i64 = repo::MAX_ATTACHMENT_BYTES; // 10,485,760
pub const MAX_PER_MESSAGE: usize = 5;
pub const NAME_MAX: usize = 120;
pub const DEFAULT_NAME: &str = "image";
const FOLDER: &str = "attachments";
const SNIFF_BYTES: usize = 12;
pub const MAX_UPLOADS_PER_USER: usize = 3;
pub const UPLOAD_BYTES_IN_FLIGHT: i64 = 8 * MAX_BYTES;

fn unsent_for() -> Duration {
    Duration::hours(24)
}
fn reserved_for() -> Duration {
    Duration::hours(1)
}
fn stray_file_for() -> Duration {
    Duration::hours(1)
}

pub fn extension(media_type: &str) -> Option<&'static str> {
    match media_type {
        "image/png" => Some("png"),
        "image/jpeg" => Some("jpg"),
        "image/gif" => Some("gif"),
        "image/webp" => Some("webp"),
        _ => None,
    }
}

fn quota() -> StoreError {
    StoreError::Attachment("upload_quota".into())
}

fn code(c: &str) -> StoreError {
    StoreError::Attachment(c.into())
}

/// Uploads streaming now, in memory, per service: who, and how many bytes each may still write.
pub struct UploadSlots {
    pub per_user: usize,
    pub budget: i64,
    state: Mutex<(HashMap<String, usize>, i64)>,
}

impl Default for UploadSlots {
    fn default() -> Self {
        UploadSlots { per_user: MAX_UPLOADS_PER_USER, budget: UPLOAD_BYTES_IN_FLIGHT, state: Mutex::default() }
    }
}

/// A slot taken by `UploadSlots::hold`, given back when dropped (whatever the way out).
pub struct Slot<'a> {
    slots: &'a UploadSlots,
    user_id: String,
    size: i64,
}

impl Drop for Slot<'_> {
    fn drop(&mut self) {
        let mut st = self.slots.state.lock().unwrap_or_else(|p| p.into_inner());
        st.1 -= self.size;
        if let Some(n) = st.0.get_mut(&self.user_id) {
            *n -= 1;
            if *n == 0 {
                st.0.remove(&self.user_id);
            }
        }
    }
}

impl UploadSlots {
    /// (uploads streaming, bytes they hold).
    pub fn in_flight(&self) -> (usize, i64) {
        let st = self.state.lock().unwrap_or_else(|p| p.into_inner());
        (st.0.values().sum(), st.1)
    }

    /// A slot for `size` bytes, or Attachment("upload_quota") with nothing taken.
    pub fn hold(&self, conn: &Connection, user_id: &str, size: i64) -> Result<Slot<'_>, StoreError> {
        let (kept_mine, kept_total) = repo::unsent_usage(conn, user_id)?;
        let mut st = self.state.lock().unwrap_or_else(|p| p.into_inner());
        let mine = st.0.get(user_id).copied().unwrap_or(0);
        if mine >= self.per_user
            || st.1 + size > self.budget
            || kept_mine + mine as i64 >= repo::UNSENT_PER_USER
            || kept_total + st.1 + size > repo::UNSENT_TOTAL_BYTES
        {
            return Err(quota());
        }
        st.0.insert(user_id.to_string(), mine + 1);
        st.1 += size;
        Ok(Slot { slots: self, user_id: user_id.to_string(), size })
    }
}

/// The media type the first bytes say (PNG, JPEG, GIF, WebP), or None.
pub fn sniff(head: &[u8]) -> Option<&'static str> {
    if head.starts_with(b"\x89PNG\r\n\x1a\n") {
        Some("image/png")
    } else if head.starts_with(b"\xff\xd8\xff") {
        Some("image/jpeg")
    } else if head.starts_with(b"GIF87a") || head.starts_with(b"GIF89a") {
        Some("image/gif")
    } else if head.len() >= SNIFF_BYTES && &head[..4] == b"RIFF" && &head[8..12] == b"WEBP" {
        Some("image/webp")
    } else {
        None
    }
}

/// Unicode categories Cc, Cf, Zl and Zp (Cs cannot occur in a Rust string).
fn dropped(c: char) -> bool {
    let u = c as u32;
    c.is_control()
        || matches!(u,
            0x00AD | 0x0600..=0x0605 | 0x061C | 0x06DD | 0x070F | 0x0890..=0x0891 | 0x08E2 | 0x180E
            | 0x200B..=0x200F | 0x2028 | 0x2029 | 0x202A..=0x202E | 0x2060..=0x2064 | 0x2066..=0x206F
            | 0xFEFF | 0xFFF9..=0xFFFB | 0x110BD | 0x110CD | 0x13430..=0x1343F | 0x1BCA0..=0x1BCA3
            | 0x1D173..=0x1D17A | 0xE0001 | 0xE0020..=0xE007F)
}

/// A display name: no control or format characters, no path separators, at most NAME_MAX
/// characters, trimmed; DEFAULT_NAME when nothing is left.
pub fn clean_name(name: Option<&str>) -> String {
    let kept: String = name.unwrap_or("").chars().filter(|c| !dropped(*c)).map(|c| if c == '/' || c == '\\' { '_' } else { c }).collect();
    let cut: String = kept.trim().chars().take(NAME_MAX).collect();
    let cut = cut.trim();
    if cut.is_empty() { DEFAULT_NAME.to_string() } else { cut.to_string() }
}

pub fn file_name(a: &Attachment) -> String {
    format!("{}.{}", a.id, extension(&a.media_type).unwrap_or("bin"))
}

/// The absolute path the session is given (FR-005). Only the service reads through it.
pub fn path_of(locs: &Locations, a: &Attachment) -> PathBuf {
    paths::absolute(&locs.attachments().join(&a.conversation_id).join(file_name(a)))
}

fn iso(t: DateTime<Utc>) -> String {
    t.format("%Y-%m-%dT%H:%M:%S%.3f+00:00").to_string()
}

fn folder(locs: &Locations, parts: &[&str], create: bool) -> Result<OwnedFd, StoreError> {
    let mut all = vec![FOLDER];
    all.extend_from_slice(parts);
    Ok(paths::dir_at(Root::Path(&locs.state), &all, create)?)
}

/// Write one upload as it arrives, then record it. Attachment `attachment_too_large` past
/// `limit` bytes (nothing more is read), `not_an_image`, `upload_quota` from the insert. Nothing
/// is left behind on a refusal.
#[allow(clippy::too_many_arguments)]
pub async fn store<S, B, E>(
    db: &Db,
    locs: &Locations,
    mut chunks: S,
    conversation_id: &str,
    launch_id: &str,
    user_id: &str,
    name: Option<&str>,
    limit: i64,
) -> Result<Attachment, StoreError>
where
    S: Stream<Item = Result<B, E>> + Unpin,
    B: AsRef<[u8]>,
    E: std::fmt::Display,
{
    let aid = db::new_id();
    let tmp = format!(".{aid}.{}.tmp", hex::encode(rand::random::<[u8; 6]>()));
    let dir = folder(locs, &[conversation_id], true)?;
    let fd = at::open(
        Some(dir.as_raw_fd()),
        &tmp,
        libc::O_WRONLY | libc::O_CREAT | libc::O_EXCL | libc::O_NOFOLLOW | libc::O_CLOEXEC,
        paths::FILE_MODE,
    )?;
    // Removes what was written on any way out but success: an error, or this future dropped
    // mid-stream (the request went away, the service is stopping). Python: `except BaseException`.
    struct Leftovers<'a> {
        dir: &'a std::os::fd::OwnedFd,
        names: Vec<String>,
    }
    impl Drop for Leftovers<'_> {
        fn drop(&mut self) {
            for name in &self.names {
                let _ = at::unlink(self.dir.as_raw_fd(), name, 0);
            }
        }
    }
    let mut leftovers = Leftovers { dir: &dir, names: vec![tmp.clone()] };
    let result = async {
        let mut file = tokio::fs::File::from_std(std::fs::File::from(fd));
        let (mut head, mut size, mut media): (Vec<u8>, i64, Option<&'static str>) = (Vec::new(), 0, None);
        while let Some(chunk) = chunks.next().await {
            let chunk = chunk.map_err(|e| StoreError::Io(std::io::Error::other(e.to_string())))?;
            let chunk = chunk.as_ref();
            if chunk.is_empty() {
                continue;
            }
            size += chunk.len() as i64;
            if size > limit {
                return Err(code("attachment_too_large"));
            }
            if media.is_none() {
                head.extend_from_slice(&chunk[..chunk.len().min(SNIFF_BYTES)]);
                head.truncate(SNIFF_BYTES);
                if head.len() >= SNIFF_BYTES {
                    media = Some(sniff(&head).ok_or_else(|| code("not_an_image"))?);
                }
            }
            tokio::io::AsyncWriteExt::write_all(&mut file, chunk).await?;
        }
        let media = media.or_else(|| sniff(&head)).ok_or_else(|| code("not_an_image"))?;
        file.sync_all().await?;
        drop(file);
        let fin = format!("{aid}.{}", extension(media).unwrap_or("bin"));
        at::rename(dir.as_raw_fd(), &tmp, &fin)?;
        leftovers.names.push(fin);
        let conn = db.conn();
        repo::add_attachment(
            &conn,
            &NewAttachment {
                conversation_id,
                launch_id,
                uploaded_by: user_id,
                media_type: media,
                size,
                name: &clean_name(name),
                attachment_id: Some(&aid),
                at: None,
            },
        )
    }
    .await;
    if result.is_ok() {
        leftovers.names.clear();
    }
    result
}

fn is_file(locs: &Locations, a: &Attachment) -> bool {
    let Ok(fd) = folder(locs, &[&a.conversation_id], false) else { return false };
    at::lstat_at(fd.as_raw_fd(), &file_name(a)).is_ok_and(|st| at::is_reg(&st))
}

/// Reserve a compose's uploads, all or none, and return their paths in the order given.
/// Attachment `bad_attachment` (nothing reserved) for anything not this user's to send.
pub fn resolve_for_send<S: AsRef<str>>(
    conn: &Connection,
    locs: &Locations,
    ids: &[S],
    conversation_id: &str,
    user_id: &str,
) -> Result<Vec<PathBuf>, StoreError> {
    if ids.is_empty() {
        return Ok(Vec::new());
    }
    repo::reserve_attachments(conn, ids, conversation_id, user_id, None)?;
    let mut files = Vec::new();
    for id in ids {
        if let Some(a) = repo::get_attachment(conn, id.as_ref())?
            && is_file(locs, &a)
        {
            files.push(a);
        }
    }
    if files.len() != ids.len() {
        repo::release_attachments(conn, ids)?;
        return Err(code("bad_attachment"));
    }
    Ok(files.iter().map(|a| path_of(locs, a)).collect())
}

/// What the session receives (FR-005): the owner's text, then one absolute path per line.
pub fn delivered_text(text: &str, files: &[PathBuf]) -> String {
    let mut lines: Vec<String> = Vec::new();
    if !text.is_empty() {
        lines.push(text.to_string());
    }
    lines.extend(files.iter().map(|f| f.to_string_lossy().into_owned()));
    lines.join("\n")
}

/// A refused or failed compose gives its reserved uploads back.
pub fn release<S: AsRef<str>>(conn: &Connection, ids: &[S]) -> Result<(), StoreError> {
    if !ids.is_empty() {
        repo::release_attachments(conn, ids)?;
    }
    Ok(())
}

/// The image's bytes, never through a link; None when its file is gone.
pub fn read(locs: &Locations, a: &Attachment) -> Option<Vec<u8>> {
    let fd = folder(locs, &[&a.conversation_id], false).ok()?;
    let data = paths::read_at(fd.as_raw_fd(), &file_name(a), MAX_BYTES as usize).ok()??;
    (data.len() as i64 <= MAX_BYTES).then_some(data)
}

fn unlink_all(locs: &Locations, found: &[Attachment]) {
    for a in found {
        if let Ok(fd) = folder(locs, &[&a.conversation_id], false) {
            let _ = at::unlink(fd.as_raw_fd(), &file_name(a), 0);
        }
    }
}

/// Its uploader removes an upload not sent (nor being sent); false for anything else.
pub fn delete_upload(conn: &Connection, locs: &Locations, a: &Attachment, user_id: &str) -> Result<bool, StoreError> {
    if repo::delete_attachment_rows(conn, &[a.id.as_str()], Some("uploaded"), Some(user_id))? == 0 {
        return Ok(false);
    }
    unlink_all(locs, std::slice::from_ref(a));
    Ok(true)
}

/// Clearing a conversation's record removes every one of its attachments. `folder` false leaves
/// the folder to the caller (`remove_folder`, off the event loop).
pub fn delete_for_conversation(
    conn: &Connection,
    locs: &Locations,
    conversation_id: &str,
    folder: bool,
) -> Result<usize, StoreError> {
    let removed = repo::delete_conversation_attachments(conn, conversation_id)?;
    if folder {
        remove_folder(locs, conversation_id);
    }
    Ok(removed)
}

/// A conversation's attachments folder, gone; never through a link. Touches no database.
pub fn remove_folder(locs: &Locations, conversation_id: &str) {
    if let Ok(fd) = folder(locs, &[], false) {
        let _ = at::rmtree(fd.as_raw_fd(), conversation_id);
    }
}

/// After retention pruned messages: remove the attachments of messages that no longer exist.
pub fn sweep(conn: &Connection, locs: &Locations) -> Result<usize, StoreError> {
    let found = repo::orphaned_attachments(conn, None)?;
    if found.is_empty() {
        return Ok(0);
    }
    let ids: Vec<&str> = found.iter().map(|a| a.id.as_str()).collect();
    repo::delete_attachment_rows(conn, &ids, Some("sent"), None)?;
    unlink_all(locs, &found);
    Ok(found.len())
}

/// Stale reservations go back to `uploaded`; uploads never sent for a day go, rows and files.
/// With `strays`, `sweep_strays` too. Returns the uploads removed.
pub fn sweep_unsent(conn: &Connection, locs: &Locations, at: Option<DateTime<Utc>>, strays: bool) -> Result<usize, StoreError> {
    let t = at.unwrap_or_else(Utc::now);
    repo::release_stale_reservations(conn, &iso(t - reserved_for()))?;
    let stale: Vec<Attachment> = repo::orphaned_attachments(conn, Some(&iso(t - unsent_for())))?
        .into_iter()
        .filter(|a| a.state == "uploaded")
        .collect();
    if !stale.is_empty() {
        let ids: Vec<&str> = stale.iter().map(|a| a.id.as_str()).collect();
        repo::delete_attachment_rows(conn, &ids, Some("uploaded"), None)?;
        unlink_all(locs, &stale);
    }
    if strays {
        sweep_strays(conn, locs, Some(t));
    }
    Ok(stale.len())
}

/// A file older than an hour with no row goes, as does the folder of a conversation that no
/// longer exists. Lists every folder: at service start and on the retention tick only.
pub fn sweep_strays(conn: &Connection, locs: &Locations, at: Option<DateTime<Utc>>) {
    let cutoff = (at.unwrap_or_else(Utc::now) - stray_file_for()).timestamp() as f64;
    let Ok(root) = folder(locs, &[], false) else { return };
    let Ok(names) = at::listdir(root.as_raw_fd(), usize::MAX) else { return };
    for name in names {
        if repo::get_conversation(conn, &name).ok().flatten().is_none() {
            if at::lstat_at(root.as_raw_fd(), &name).is_ok_and(|st| at::mtime(&st) < cutoff) {
                let _ = at::rmtree(root.as_raw_fd(), &name);
            }
            continue;
        }
        let Ok(fd) = paths::dir_at(Root::Fd(root.as_raw_fd()), &[&name], false) else { continue };
        let Ok(entries) = at::listdir(fd.as_raw_fd(), usize::MAX) else { continue };
        for entry in entries {
            let aid = entry.trim_start_matches('.').split('.').next().unwrap_or("");
            let known = repo::get_attachment(conn, aid).ok().flatten().is_some();
            if known && !entry.starts_with('.') {
                continue;
            }
            if at::lstat_at(fd.as_raw_fd(), &entry).is_ok_and(|st| at::mtime(&st) < cutoff) {
                let _ = at::unlink(fd.as_raw_fd(), &entry, 0);
            }
        }
    }
}
