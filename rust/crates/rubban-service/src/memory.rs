//! owner: service-projects agent
//!
//! Port of service/memory.py: a member's instruction files and Claude Code's auto-memory for its
//! folder, read-only (007 research W5, W9.1, W9.2). Only exact, allow-listed paths are opened:
//! the member's `CLAUDE.md`, `CLAUDE.local.md`, `.claude/CLAUDE.md`, `AGENTS.md` (004's walk:
//! no link, never into a protected folder), and `<config>/projects/<encoded>/memory/*.md`, one
//! component at a time, never through a link. A file must be regular with one name; a link or
//! another name is listed `refused: "linked"` and never read. Text that looks like Claude
//! credentials is listed `refused: "credentials"` and never served (Principle I); JSON too long
//! to check, not named `.md`, is `too_large`. Rubban only reads here (Principle II).

use std::ffi::CString;
use std::io;
use std::os::fd::{AsRawFd, FromRawFd, OwnedFd, RawFd};
use std::path::Path;

use chrono::{DateTime, Duration, SecondsFormat, Utc};
use serde_json::{Value, json};

use rubban_core::launch::resumable;

use crate::{credentials, files};

pub const CONTENT_MAX: usize = 256 * 1024;
pub const STALE_AFTER_DAYS: i64 = 30;
/// files listed from the memory folder
pub const MEMORY_MAX: usize = 200;
pub const NAME_MAX: usize = 255;
pub const INSTRUCTIONS: &[(&str, &[&str])] = &[
    ("claude-md", &["CLAUDE.md"]),
    ("claude-local-md", &["CLAUDE.local.md"]),
    ("dot-claude-claude-md", &[".claude", "CLAUDE.md"]),
    ("agents-md", &["AGENTS.md"]),
];
pub const MEMORY_PREFIX: &str = "memory-";
/// what the listing reads of each file to tell credentials apart
pub const SCAN_MAX: usize = 64 * 1024;
pub const LINKED: &str = "linked";
pub const CREDENTIALS: &str = credentials::CREDENTIALS;
pub const TOO_LARGE: &str = credentials::TOO_LARGE;
const CHUNK: usize = 64 * 1024;

/// Not listed, not there, a link, not a regular file or with another name: one answer.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
#[error("not found")]
pub struct NotFoundError;

/// Looks like credentials (`credentials`), or non-Markdown JSON too long to check (`too_large`).
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
#[error("{code}")]
pub struct CredentialsError {
    pub code: &'static str,
}

/// Why opening a listed name failed.
enum Open {
    NotFound,
    /// a symbolic link on the way: its own status, never followed
    Linked(Stat),
}

#[derive(Debug, Clone, Copy)]
struct Stat {
    mode: u32,
    size: u64,
    mtime_ns: i128,
    nlink: u64,
}

impl Stat {
    fn of(st: &libc::stat) -> Self {
        Stat {
            mode: st.st_mode as u32,
            size: st.st_size as u64,
            mtime_ns: st.st_mtime as i128 * 1_000_000_000 + st.st_mtime_nsec as i128,
            nlink: st.st_nlink as u64,
        }
    }
    fn regular(&self) -> bool {
        self.mode & libc::S_IFMT as u32 == libc::S_IFREG as u32
    }
    fn link(&self) -> bool {
        self.mode & libc::S_IFMT as u32 == libc::S_IFLNK as u32
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Entry {
    pub id: String,
    pub label: String,
    /// "instructions" | "memory"
    pub kind: &'static str,
    pub size: u64,
    pub mtime_ns: i128,
    /// LINKED | CREDENTIALS | TOO_LARGE: listed, never shown (V)
    pub refused: Option<&'static str>,
}

impl Entry {
    pub fn json(&self, now: DateTime<Utc>) -> Value {
        let mtime = DateTime::<Utc>::from_timestamp_nanos(self.mtime_ns.clamp(i64::MIN as i128, i64::MAX as i128) as i64);
        json!({"id": self.id, "label": self.label, "kind": self.kind, "size": self.size,
               "mtime": mtime.fixed_offset().to_rfc3339_opts(SecondsFormat::Secs, false),
               "stale": now - mtime > Duration::days(STALE_AFTER_DAYS), "refused": self.refused})
    }
}

/// Whether JSON that cannot be read whole is refused: for anything not named `.md`.
pub fn fail_closed(name: &str) -> bool {
    !name.to_lowercase().ends_with(".md")
}

/// `credentials::verdict` says `data` may not be served, for a file called `name`.
pub fn looks_like_credentials(data: &[u8], complete: bool, name: &str) -> bool {
    credentials::verdict(data, complete, fail_closed(name)).is_some()
}

fn realpath(p: &Path) -> String {
    rubban_core::paths::resolve_path(p).to_string_lossy().into_owned()
}

/// Another folder (not this one, however spelled) encodes to this member's memory name.
pub fn ambiguous(member: &Path, others: &[std::path::PathBuf]) -> bool {
    let (real, mine) = (realpath(member), resumable::encoded(member));
    others.iter().any(|o| realpath(o) != real && resumable::encoded(o) == mine)
}

/// The memory file an id names, when it may be one: `<name>.md`, not hidden, one component.
pub fn memory_name(file_id: &str) -> Option<String> {
    let hexed = file_id.strip_prefix(MEMORY_PREFIX)?;
    let name = String::from_utf8(hex::decode(hexed).ok()?).ok()?;
    memory_listed(&name).then_some(name)
}

fn memory_listed(name: &str) -> bool {
    name.ends_with(".md")
        && name.chars().count() > 3
        && !name.starts_with('.')
        && !name.contains('/')
        && !name.contains('\0')
        && name.len() <= NAME_MAX
}

// --- descriptor helpers --------------------------------------------------------------------------

const DIR_FLAGS: libc::c_int = libc::O_RDONLY | libc::O_DIRECTORY | libc::O_NOFOLLOW | libc::O_CLOEXEC;
const FILE_FLAGS: libc::c_int = libc::O_RDONLY | libc::O_NOFOLLOW | libc::O_NONBLOCK | libc::O_CLOEXEC;

fn cstr(s: &str) -> io::Result<CString> {
    CString::new(s).map_err(|_| io::Error::from(io::ErrorKind::InvalidInput))
}

fn open_at(dir: RawFd, name: &str, flags: libc::c_int) -> io::Result<OwnedFd> {
    let c = cstr(name)?;
    // SAFETY: valid C string; the returned descriptor is owned by the OwnedFd.
    let fd = unsafe { libc::openat(dir, c.as_ptr(), flags) };
    if fd < 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(unsafe { OwnedFd::from_raw_fd(fd) })
}

fn open_path(path: &str, flags: libc::c_int) -> io::Result<OwnedFd> {
    let c = cstr(path)?;
    // SAFETY: as open_at.
    let fd = unsafe { libc::open(c.as_ptr(), flags) };
    if fd < 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(unsafe { OwnedFd::from_raw_fd(fd) })
}

fn fstat(fd: RawFd) -> io::Result<Stat> {
    // SAFETY: st is written by fstat.
    let mut st: libc::stat = unsafe { std::mem::zeroed() };
    if unsafe { libc::fstat(fd, &mut st) } != 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(Stat::of(&st))
}

/// `name` in `dir` when it is a symbolic link: the link's own status, else None.
fn link(dir: RawFd, name: &str) -> Option<Stat> {
    let c = cstr(name).ok()?;
    // SAFETY: st is written by fstatat; the link is not followed.
    let mut st: libc::stat = unsafe { std::mem::zeroed() };
    if unsafe { libc::fstatat(dir, c.as_ptr(), &mut st, libc::AT_SYMLINK_NOFOLLOW) } != 0 {
        return None;
    }
    let s = Stat::of(&st);
    s.link().then_some(s)
}

fn read(fd: RawFd, limit: usize) -> Vec<u8> {
    let mut data: Vec<u8> = Vec::with_capacity(limit.min(CHUNK));
    while data.len() < limit {
        let want = CHUNK.min(limit - data.len());
        let mut buf = vec![0u8; want];
        // SAFETY: buf has `want` bytes.
        let got = unsafe { libc::pread(fd, buf.as_mut_ptr().cast(), want, data.len() as libc::off_t) };
        if got <= 0 {
            break;
        }
        data.extend_from_slice(&buf[..got as usize]);
    }
    data
}

fn list_dir(dir: RawFd) -> io::Result<Vec<String>> {
    // SAFETY: fdopendir takes ownership of the duplicated descriptor; closedir frees it.
    let dup = unsafe { libc::dup(dir) };
    if dup < 0 {
        return Err(io::Error::last_os_error());
    }
    let d = unsafe { libc::fdopendir(dup) };
    if d.is_null() {
        unsafe { libc::close(dup) };
        return Err(io::Error::last_os_error());
    }
    unsafe { libc::rewinddir(d) };
    let mut out = vec![];
    loop {
        let ent = unsafe { libc::readdir(d) };
        if ent.is_null() {
            break;
        }
        let name = unsafe { std::ffi::CStr::from_ptr((*ent).d_name.as_ptr()) }.to_string_lossy().into_owned();
        if name != "." && name != ".." {
            out.push(name);
        }
    }
    unsafe { libc::closedir(d) };
    Ok(out)
}

fn regular(fd: OwnedFd) -> Result<OwnedFd, Open> {
    match fstat(fd.as_raw_fd()) {
        Ok(st) if st.regular() => Ok(fd),
        _ => Err(Open::NotFound),
    }
}

/// The first symbolic link on the way to `parts` from the member folder, or None.
fn instruction_link(top: RawFd, parts: &[&str]) -> Option<Stat> {
    // SAFETY: dup of a valid descriptor, owned below.
    let first = unsafe { libc::dup(top) };
    if first < 0 {
        return None;
    }
    let mut fd = unsafe { OwnedFd::from_raw_fd(first) };
    for (i, part) in parts.iter().enumerate() {
        if let Some(st) = link(fd.as_raw_fd(), part) {
            return Some(st);
        }
        if i == parts.len() - 1 {
            return None;
        }
        fd = open_at(fd.as_raw_fd(), part, DIR_FLAGS).ok()?;
    }
    None
}

/// The instruction file `parts` below the member folder, by 004's walk, regular.
fn open_instruction(member: &Path, parts: &[&str]) -> Result<OwnedFd, Open> {
    let top = files::open_root(member).map_err(|_| Open::NotFound)?;
    let owned: Vec<String> = parts.iter().map(|p| p.to_string()).collect();
    // 004's walk answers NotFound for anything; a link on the way is told apart afterwards.
    let fd = match files::walk(&top, &owned, false) {
        Ok(fd) => fd,
        Err(_) => {
            // A protected-folder refusal is not found outright: never probe inside it (P5.4).
            let mut joined = std::path::PathBuf::from(&top.real);
            joined.extend(parts);
            if credentials::protected_path(&joined.to_string_lossy(), &top.protected) {
                return Err(Open::NotFound);
            }
            return Err(match instruction_link(top.fd.as_raw_fd(), parts) {
                Some(st) => Open::Linked(st),
                None => Open::NotFound,
            });
        }
    };
    regular(fd)
}

/// `<config>/projects/<encoded>/memory`, one component at a time, never through a link.
fn open_memory_dir(config: &Path, member: &Path) -> Option<OwnedFd> {
    let mut fd = open_path(&realpath(config), DIR_FLAGS).ok()?;
    for part in ["projects", resumable::encoded(member).as_str(), "memory"] {
        fd = open_at(fd.as_raw_fd(), part, DIR_FLAGS).ok()?;
    }
    Some(fd)
}

fn open_memory(dir: RawFd, name: &str) -> Result<OwnedFd, Open> {
    match open_at(dir, name, FILE_FLAGS) {
        Ok(fd) => regular(fd),
        Err(_) => Err(match link(dir, name) {
            Some(st) => Open::Linked(st), // ELOOP for a link (O_NOFOLLOW)
            None => Open::NotFound,
        }),
    }
}

/// The first SCAN_MAX bytes, or as much as the content route would serve for JSON. Why it is
/// refused, or None.
fn scan(fd: RawFd, size: u64, name: &str) -> Option<&'static str> {
    let data = read(fd, SCAN_MAX);
    let closed = fail_closed(name);
    if size > SCAN_MAX as u64 && credentials::looks_json(&data) {
        let data = read(fd, CONTENT_MAX);
        return credentials::verdict(&data, size <= CONTENT_MAX as u64, closed);
    }
    credentials::verdict(&data, size <= SCAN_MAX as u64, closed)
}

fn entry(fd: OwnedFd, file_id: &str, label: &str, kind: &'static str) -> Option<Entry> {
    let st = fstat(fd.as_raw_fd()).ok()?;
    let refused = if st.nlink != 1 { Some(LINKED) } else { scan(fd.as_raw_fd(), st.size, label) };
    Some(Entry { id: file_id.into(), label: label.into(), kind, size: st.size, mtime_ns: st.mtime_ns, refused })
}

fn linked(st: Stat, file_id: &str, label: &str, kind: &'static str) -> Entry {
    Entry { id: file_id.into(), label: label.into(), kind, size: st.size, mtime_ns: st.mtime_ns, refused: Some(LINKED) }
}

/// The member's instruction files that exist, then its auto-memory (unless ambiguous).
pub fn listing(member: &Path, config: &Path, ambiguous: bool) -> Vec<Entry> {
    let mut out = vec![];
    for (file_id, parts) in INSTRUCTIONS {
        let label = parts.join("/");
        match open_instruction(member, parts) {
            Ok(fd) => out.extend(entry(fd, file_id, &label, "instructions")),
            Err(Open::Linked(st)) => out.push(linked(st, file_id, &label, "instructions")),
            Err(Open::NotFound) => {}
        }
    }
    if ambiguous {
        return out;
    }
    let Some(dir) = open_memory_dir(config, member) else { return out };
    let Ok(mut names) = list_dir(dir.as_raw_fd()) else { return out };
    names.retain(|n| memory_listed(n));
    names.sort();
    names.truncate(MEMORY_MAX);
    for name in names {
        let file_id = format!("{MEMORY_PREFIX}{}", hex::encode(name.as_bytes()));
        match open_memory(dir.as_raw_fd(), &name) {
            Ok(fd) => out.extend(entry(fd, &file_id, &name, "memory")),
            Err(Open::Linked(st)) => out.push(linked(st, &file_id, &name, "memory")),
            Err(Open::NotFound) => {}
        }
    }
    out
}

fn instruction_parts(file_id: &str) -> Option<&'static [&'static str]> {
    INSTRUCTIONS.iter().find(|(id, _)| *id == file_id).map(|(_, p)| *p)
}

/// A descriptor of the listed file `file_id` names, with one name; NotFoundError otherwise.
pub fn open_entry(member: &Path, config: &Path, file_id: &str, ambiguous: bool) -> Result<OwnedFd, NotFoundError> {
    let opened = match instruction_parts(file_id) {
        Some(parts) => open_instruction(member, parts),
        None => {
            let name = memory_name(file_id).filter(|_| !ambiguous).ok_or(NotFoundError)?;
            let dir = open_memory_dir(config, member).ok_or(NotFoundError)?;
            open_memory(dir.as_raw_fd(), &name)
        }
    };
    let fd = opened.map_err(|_| NotFoundError)?; // a link is listed as refused, never opened
    match fstat(fd.as_raw_fd()) {
        Ok(st) if st.nlink == 1 => Ok(fd),
        _ => Err(NotFoundError),
    }
}

/// The file name a listed id stands for (`""` for none): what `content` judges by.
pub fn entry_name(file_id: &str) -> String {
    match instruction_parts(file_id) {
        Some(parts) => parts[parts.len() - 1].to_string(),
        None => memory_name(file_id).unwrap_or_default(),
    }
}

/// The first CONTENT_MAX bytes of the file called `name` as `{text, truncated, size}`; None when
/// it is not text; CredentialsError when any of it looks like credentials or (not Markdown) it is
/// JSON cut off. Closes `fd`.
pub fn content(fd: OwnedFd, name: &str) -> Result<Option<Value>, CredentialsError> {
    let size = fstat(fd.as_raw_fd()).map(|s| s.size).unwrap_or(0);
    let data = read(fd.as_raw_fd(), (size as usize).min(CONTENT_MAX));
    drop(fd);
    let cut = size > data.len() as u64;
    if let Some(why) = credentials::verdict(&data, !cut, fail_closed(name)) {
        return Err(CredentialsError { code: why });
    }
    Ok(files::decode_text(&data, cut).map(|text| json!({"text": text, "truncated": cut, "size": size})))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn memory_ids_are_plain_markdown_names() {
        let id = format!("{MEMORY_PREFIX}{}", hex::encode("notes.md"));
        assert_eq!(memory_name(&id).as_deref(), Some("notes.md"));
        for bad in ["../x.md", ".hidden.md", "a/b.md", "creds.json"] {
            assert_eq!(memory_name(&format!("{MEMORY_PREFIX}{}", hex::encode(bad))), None);
        }
    }
}
