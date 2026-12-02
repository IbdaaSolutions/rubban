//! owner: service-conversation agent
//!
//! Files an agent names in its replies, and serving them (004 US4; research P3, P5). Port of
//! `service/files.py`.
//!
//! Every file is reached the same way, for detection, serving, preview and Open on this
//! computer: from a descriptor of the reply's own conversation folder, one component at a time,
//! refusing any link below that folder, any hidden component, any credential-looking name and
//! any protected folder, by name only (P5.1, P5.4; Principle I). The final file is opened
//! without following a link and without blocking, must be a regular file with one name, and is
//! typed, sized and streamed from that same descriptor. Rubban only reads here (Principle II).

use std::collections::HashSet;
use std::ffi::{CStr, CString, OsStr};
use std::os::fd::{AsRawFd, FromRawFd, OwnedFd, RawFd};
use std::os::unix::ffi::OsStrExt;
use std::path::{Path, PathBuf};
use std::sync::{Arc, OnceLock};
use std::time::Duration;

use regex::{Regex, RegexBuilder};
use rubban_core::store::repo::Conversation;
use rubban_core::{hostos, launch::resumable, paths};
use serde::Serialize;

use crate::credentials;

pub const MAX_CANDIDATES: usize = 20; // per reply (P5.11)
pub const MAX_WALKS: usize = 200; // per response (P5.11)
pub const CHUNK: usize = 64 * 1024;
pub const PREVIEW_MAX: usize = 1024 * 1024;
pub const DETECT_TEXT: usize = 8 * 1024;
pub const MAX_WRITTEN: usize = 4096;
pub const OPEN_TIMEOUT: Duration = Duration::from_secs(10);
pub const INLINE: &[&str] = &["video", "audio", "image", "pdf", "text"];
pub const TEXT_MEDIA: &str = "text/plain; charset=utf-8";
pub const TEXT_EXTENSIONS: &[&str] = &[".txt", ".md", ".log", ".csv", ".json", ".yaml", ".yml", ".toml"];
const OTHER_KNOWN: &[&str] = &[
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif", ".svg", ".mp4", ".m4v", ".mov", ".webm", ".mkv", ".mp3",
    ".m4a", ".wav", ".ogg", ".oga", ".flac", ".aac", ".pdf", ".html", ".htm", ".zip", ".gz", ".tar", ".py", ".ts",
    ".tsx", ".js", ".sh", ".xml", ".rtf", ".docx", ".xlsx",
];
pub const TRAILING: &str = ".,;:)]}'\"\u{060c}\u{061b}";
pub const LEADING: &str = "([{<'\"\u{201c}\u{2018}\u{00ab}";
pub const UNSATISFIABLE: &str = "unsatisfiable";
const VIDEO_BRANDS: &[&[u8]] =
    &[b"isom", b"iso2", b"iso4", b"iso5", b"iso6", b"mp41", b"mp42", b"avc1", b"dash", b"M4V ", b"mmp4"];
pub(crate) const DIR_FLAGS: i32 = libc::O_RDONLY | libc::O_DIRECTORY | libc::O_NOFOLLOW | libc::O_CLOEXEC;
const FILE_FLAGS: i32 = libc::O_RDONLY | libc::O_NOFOLLOW | libc::O_NONBLOCK | libc::O_CLOEXEC;

/// On every answer of the files route, errors and partial content included (P5.8).
pub const HEADERS: &[(&str, &str)] = &[
    ("X-Content-Type-Options", "nosniff"),
    ("Cache-Control", "no-store"),
    ("Content-Security-Policy", "default-src 'none'; img-src 'self'; media-src 'self'; sandbox"),
];

/// Outside the root, hidden, a credential, missing, a link, not a regular file or with another
/// name: one answer for all of them, which never names the path (SC-003). OSError folds in.
#[derive(Debug, thiserror::Error)]
#[error("not_found")]
pub struct NotFound;

impl From<std::io::Error> for NotFound {
    fn from(_: std::io::Error) -> Self {
        NotFound
    }
}

/// A file one reply names (never stored).
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct FileRef {
    /// as written in the reply
    pub path: String,
    /// relative to the conversation's folder, what the files route takes
    pub rel: String,
    pub size: i64,
    pub kind: &'static str,
    /// with size, the version seen (007 W9.7); never shown with the reply
    pub mtime_ns: i64,
}

/// Descriptor-relative helpers shared by attachments, plans and files: never through a link.
pub(crate) mod at {
    use super::*;

    pub fn cstr(name: &str) -> std::io::Result<CString> {
        CString::new(name).map_err(|_| std::io::Error::from(std::io::ErrorKind::InvalidInput))
    }

    pub fn open(dir: Option<RawFd>, name: &str, flags: i32, mode: u32) -> std::io::Result<OwnedFd> {
        let c = cstr(name)?;
        // SAFETY: valid C string; dir is an open descriptor or AT_FDCWD.
        let fd = unsafe { libc::openat(dir.unwrap_or(libc::AT_FDCWD), c.as_ptr(), flags, mode as libc::c_uint) };
        if fd < 0 {
            return Err(std::io::Error::last_os_error());
        }
        // SAFETY: fd is a fresh descriptor owned here.
        Ok(unsafe { OwnedFd::from_raw_fd(fd) })
    }

    pub fn fstat(fd: RawFd) -> std::io::Result<libc::stat> {
        // SAFETY: zeroed stat is a valid out-parameter.
        let mut st: libc::stat = unsafe { std::mem::zeroed() };
        // SAFETY: valid fd and out-parameter.
        if unsafe { libc::fstat(fd, &mut st) } != 0 {
            return Err(std::io::Error::last_os_error());
        }
        Ok(st)
    }

    /// `fstatat` without following a link.
    pub fn lstat_at(dir: RawFd, name: &str) -> std::io::Result<libc::stat> {
        let c = cstr(name)?;
        // SAFETY: zeroed stat is a valid out-parameter.
        let mut st: libc::stat = unsafe { std::mem::zeroed() };
        // SAFETY: valid fd, C string and out-parameter.
        if unsafe { libc::fstatat(dir, c.as_ptr(), &mut st, libc::AT_SYMLINK_NOFOLLOW) } != 0 {
            return Err(std::io::Error::last_os_error());
        }
        Ok(st)
    }

    pub fn is_reg(st: &libc::stat) -> bool {
        (st.st_mode as u32 & libc::S_IFMT as u32) == libc::S_IFREG as u32
    }

    pub fn is_dir(st: &libc::stat) -> bool {
        (st.st_mode as u32 & libc::S_IFMT as u32) == libc::S_IFDIR as u32
    }

    pub fn mtime_ns(st: &libc::stat) -> i64 {
        st.st_mtime as i64 * 1_000_000_000 + st.st_mtime_nsec as i64
    }

    pub fn mtime(st: &libc::stat) -> f64 {
        st.st_mtime as f64 + st.st_mtime_nsec as f64 / 1e9
    }

    pub fn unlink(dir: RawFd, name: &str, flags: i32) -> std::io::Result<()> {
        let c = cstr(name)?;
        // SAFETY: valid fd and C string.
        if unsafe { libc::unlinkat(dir, c.as_ptr(), flags) } != 0 {
            return Err(std::io::Error::last_os_error());
        }
        Ok(())
    }

    pub fn rename(dir: RawFd, from: &str, to: &str) -> std::io::Result<()> {
        let (a, b) = (cstr(from)?, cstr(to)?);
        // SAFETY: valid fds and C strings.
        if unsafe { libc::renameat(dir, a.as_ptr(), dir, b.as_ptr()) } != 0 {
            return Err(std::io::Error::last_os_error());
        }
        Ok(())
    }

    /// The names in a directory (no `.`/`..`), at most `limit`.
    pub fn listdir(dir: RawFd, limit: usize) -> std::io::Result<Vec<String>> {
        // SAFETY: duplicating an open descriptor; fdopendir takes ownership of the copy.
        let copy = unsafe { libc::fcntl(dir, libc::F_DUPFD_CLOEXEC, 0) };
        if copy < 0 {
            return Err(std::io::Error::last_os_error());
        }
        // SAFETY: copy is a directory descriptor owned by the DIR from here on.
        let d = unsafe { libc::fdopendir(copy) };
        if d.is_null() {
            let e = std::io::Error::last_os_error();
            // SAFETY: fdopendir failed, so the copy is still ours.
            unsafe { libc::close(copy) };
            return Err(e);
        }
        // SAFETY: rewind so a shared offset lists from its start.
        unsafe { libc::rewinddir(d) };
        let mut out = Vec::new();
        while out.len() < limit {
            // SAFETY: d is a valid DIR*.
            let e = unsafe { libc::readdir(d) };
            if e.is_null() {
                break;
            }
            // SAFETY: d_name is a NUL-terminated array inside a valid dirent.
            let name = unsafe { CStr::from_ptr((*e).d_name.as_ptr()) };
            let bytes = name.to_bytes();
            if bytes == b"." || bytes == b".." {
                continue;
            }
            out.push(OsStr::from_bytes(bytes).to_string_lossy().into_owned());
        }
        // SAFETY: closing the DIR also closes the copy.
        unsafe { libc::closedir(d) };
        Ok(out)
    }

    /// `shutil.rmtree(name, dir_fd=dir)`: never follows a link.
    pub fn rmtree(dir: RawFd, name: &str) -> std::io::Result<()> {
        let sub = open(Some(dir), name, DIR_FLAGS, 0)?;
        for entry in listdir(sub.as_raw_fd(), usize::MAX)? {
            let st = lstat_at(sub.as_raw_fd(), &entry)?;
            if is_dir(&st) {
                rmtree(sub.as_raw_fd(), &entry)?;
            } else {
                unlink(sub.as_raw_fd(), &entry, 0)?;
            }
        }
        drop(sub);
        unlink(dir, name, libc::AT_REMOVEDIR)
    }

    pub fn pread(fd: RawFd, offset: u64, length: usize) -> std::io::Result<Vec<u8>> {
        let mut out = Vec::with_capacity(length.min(CHUNK));
        let mut buf = vec![0u8; CHUNK];
        while out.len() < length {
            let want = CHUNK.min(length - out.len());
            // SAFETY: buf holds at least `want` bytes.
            let n = unsafe {
                libc::pread(fd, buf.as_mut_ptr().cast(), want, (offset + out.len() as u64) as libc::off_t)
            };
            if n < 0 {
                return Err(std::io::Error::last_os_error());
            }
            if n == 0 {
                break;
            }
            out.extend_from_slice(&buf[..n as usize]);
        }
        Ok(out)
    }
}

/// A file opened, checked and typed (`open_file`); the descriptor closes when dropped.
#[derive(Debug)]
pub struct Opened {
    pub fd: OwnedFd,
    /// the real path the root was opened by
    pub root: String,
    pub parts: Vec<String>,
    pub size: i64,
    pub dev: u64,
    pub ino: u64,
    pub kind: &'static str,
    /// the inline media type, None for anything served as a download
    pub media: Option<&'static str>,
}

impl Opened {
    pub fn name(&self) -> &str {
        self.parts.last().map_or("", String::as_str)
    }
    pub fn rel(&self) -> String {
        self.parts.join("/")
    }
}

/// Walks left for one response (P5.11).
#[derive(Debug, Clone)]
pub struct Budget {
    pub walks: usize,
}

impl Default for Budget {
    fn default() -> Self {
        Budget { walks: MAX_WALKS }
    }
}

/// A reply's root: its conversation's recorded folder, or that folder's separate copy (P5.10).
pub fn conversation_root(c: Option<&Conversation>) -> Option<PathBuf> {
    let c = c?;
    let folder = PathBuf::from(c.folder.as_deref().filter(|f| !f.is_empty())?);
    Some(match c.worktree.as_deref().filter(|w| !w.is_empty()) {
        Some(w) => resumable::copy_folder(&folder, w),
        None => folder,
    })
}

fn bases(path: &Path) -> Vec<String> {
    let spelled = path.to_string_lossy();
    let trimmed = spelled.trim_end_matches('/');
    let a = if trimmed.is_empty() { "/".to_string() } else { trimmed.to_string() };
    let b = paths::resolve_path(path).to_string_lossy().into_owned();
    if a == b { vec![a] } else { vec![a, b] }
}

/// The path the open folder `fd` has now (macOS `F_GETPATH`); `fallback` elsewhere.
fn fd_path(fd: RawFd, fallback: &str) -> String {
    #[cfg(target_os = "macos")]
    {
        let mut buf = vec![0u8; libc::PATH_MAX as usize];
        // SAFETY: buf holds PATH_MAX bytes, as F_GETPATH requires.
        if unsafe { libc::fcntl(fd, libc::F_GETPATH, buf.as_mut_ptr()) } == 0 {
            let end = buf.iter().position(|&b| b == 0).unwrap_or(buf.len());
            if end > 0 {
                return OsStr::from_bytes(&buf[..end]).to_string_lossy().into_owned();
            }
        }
        fallback.to_string()
    }
    #[cfg(not(target_os = "macos"))]
    {
        let _ = fd;
        fallback.to_string()
    }
}

/// The components below `root` that `written` names, or None when it may not be read.
pub fn parts_of(root: &Path, written: &str) -> Option<Vec<String>> {
    if written.is_empty() || written.chars().count() > MAX_WRITTEN || written.contains('\0') || written.ends_with('/') {
        return None;
    }
    let mut rel = written;
    if written.starts_with('/') {
        let base = bases(root).into_iter().find(|b| b != "/" && written.starts_with(&format!("{b}/")))?;
        rel = &written[base.len() + 1..];
    }
    let parts: Vec<String> = rel.split('/').filter(|p| !p.is_empty() && *p != ".").map(String::from).collect();
    if parts.is_empty() || parts.iter().any(|p| p == ".." || p.starts_with('.')) {
        return None;
    }
    if credentials::credential_name(parts.last()?) {
        return None;
    }
    Some(parts)
}

/// A conversation folder opened once: every walk starts from its descriptor.
#[derive(Debug)]
pub struct Root {
    pub fd: OwnedFd,
    pub real: String,
    pub protected: Vec<String>,
}

/// Resolve `root` once, open that real path without following a link, and refuse it when it is
/// or lies in a protected folder, by name (P5.4).
pub fn open_root(root: &Path) -> Result<Root, NotFound> {
    let real = paths::resolve_path(root).to_string_lossy().into_owned();
    let fd = at::open(None, &real, DIR_FLAGS, 0)?;
    let protected = credentials::protected_folders();
    let opened = fd_path(fd.as_raw_fd(), &real);
    if [&real, &opened].iter().any(|p| credentials::protected_path(p, &protected)) {
        return Err(NotFound);
    }
    Ok(Root { fd, real: opened, protected })
}

/// A descriptor of the regular file `parts…` below the opened root, with one name (unless
/// `one_name` is false), reached one component at a time, never through a link (P5.1) and never
/// into a protected folder, by name (P5.4).
pub fn walk<S: AsRef<str>>(top: &Root, parts: &[S], one_name: bool) -> Result<OwnedFd, NotFound> {
    let mut joined = PathBuf::from(&top.real);
    joined.extend(parts.iter().map(AsRef::as_ref));
    if credentials::protected_path(&joined.to_string_lossy(), &top.protected) {
        return Err(NotFound);
    }
    let (last, dirs) = parts.split_last().ok_or(NotFound)?;
    let mut cur: Option<OwnedFd> = None;
    for part in dirs {
        let from = cur.as_ref().map_or(top.fd.as_raw_fd(), |f| f.as_raw_fd());
        cur = Some(at::open(Some(from), part.as_ref(), DIR_FLAGS, 0)?);
    }
    let from = cur.as_ref().map_or(top.fd.as_raw_fd(), |f| f.as_raw_fd());
    let found = at::open(Some(from), last.as_ref(), FILE_FLAGS, 0)?;
    let st = at::fstat(found.as_raw_fd())?;
    // Another name for the same file (a hard link) could give a credential file this one.
    if !at::is_reg(&st) || (one_name && st.st_nlink != 1) {
        return Err(NotFound);
    }
    Ok(found)
}

fn mpeg_frame(head: &[u8]) -> bool {
    if head.len() < 3 || head[0] != 0xFF || head[1] & 0xE0 != 0xE0 {
        return false;
    }
    let (version, layer) = ((head[1] >> 3) & 3, (head[1] >> 1) & 3);
    let (bitrate, rate) = (head[2] >> 4, (head[2] >> 2) & 3);
    version != 1 && layer == 1 && bitrate != 0xF && rate != 3
}

/// The inline types, from magic bytes only (P5.8).
pub fn magic(head: &[u8]) -> Option<(&'static str, &'static str)> {
    let at = |a: usize, b: usize| head.get(a.min(head.len())..b.min(head.len())).unwrap_or(&[]);
    if head.starts_with(b"\x89PNG\r\n\x1a\n") {
        Some(("image", "image/png"))
    } else if head.starts_with(b"\xff\xd8\xff") {
        Some(("image", "image/jpeg"))
    } else if at(0, 6) == b"GIF87a" || at(0, 6) == b"GIF89a" {
        Some(("image", "image/gif"))
    } else if at(0, 4) == b"RIFF" && at(8, 12) == b"WEBP" {
        Some(("image", "image/webp"))
    } else if at(0, 4) == b"RIFF" && at(8, 12) == b"WAVE" {
        Some(("audio", "audio/wav"))
    } else if at(4, 8) == b"ftyp" {
        let brand = at(8, 12);
        if brand == b"avif" || brand == b"avis" {
            Some(("image", "image/avif"))
        } else if brand == b"qt  " {
            Some(("video", "video/quicktime"))
        } else if brand == b"M4A " {
            Some(("audio", "audio/mp4"))
        } else if VIDEO_BRANDS.contains(&brand) {
            Some(("video", "video/mp4"))
        } else {
            None
        }
    } else if head.starts_with(b"\x1a\x45\xdf\xa3") {
        Some(("video", "video/webm"))
    } else if head.starts_with(b"OggS") {
        Some(("audio", "audio/ogg"))
    } else if head.starts_with(b"ID3") || mpeg_frame(head) {
        Some(("audio", "audio/mpeg"))
    } else if head.starts_with(b"%PDF-") {
        Some(("pdf", "application/pdf"))
    } else {
        None
    }
}

/// The text rule (P5.8): no NUL, and UTF-8 once a character split by the cut is dropped.
pub fn decode_text(data: &[u8], cut: bool) -> Option<String> {
    if data.contains(&0) {
        return None;
    }
    match std::str::from_utf8(data) {
        Ok(s) => Some(s.to_string()),
        Err(e) => {
            let start = e.valid_up_to();
            let split = e.error_len().is_none() && start + 3 >= data.len();
            if !(cut && split) {
                return None;
            }
            std::str::from_utf8(&data[..start]).ok().map(String::from)
        }
    }
}

/// `pathlib.PurePath.suffix`, lowercased.
pub fn suffix(name: &str) -> String {
    let last = name.trim_end_matches('/').rsplit('/').next().unwrap_or("");
    match last.rfind('.') {
        Some(i) if i > 0 && i < last.len() - 1 => last[i..].to_lowercase(),
        _ => String::new(),
    }
}

pub fn sniff(fd: RawFd, name: &str, size: i64, text_limit: usize) -> (&'static str, Option<&'static str>) {
    let head = at::pread(fd, 0, 32).unwrap_or_default();
    if let Some((k, m)) = magic(&head) {
        return (k, Some(m));
    }
    if TEXT_EXTENSIONS.contains(&suffix(name).as_str()) {
        let data = at::pread(fd, 0, (size.max(0) as usize).min(text_limit)).unwrap_or_default();
        if decode_text(&data, size as usize > data.len()).is_some() {
            return ("text", Some(TEXT_MEDIA));
        }
    }
    ("other", None)
}

/// The file `written` names below `root`, opened, checked and typed. NotFound for any refusal.
pub fn open_file(root: &Path, written: &str, text_limit: usize) -> Result<Opened, NotFound> {
    let parts = parts_of(root, written).ok_or(NotFound)?;
    let top = open_root(root)?;
    let fd = walk(&top, &parts, true)?;
    let st = at::fstat(fd.as_raw_fd())?;
    let size = st.st_size as i64;
    let (kind, media) = sniff(fd.as_raw_fd(), parts.last().map_or("", String::as_str), size, text_limit);
    if kind == "text" {
        // what would be served as text: never what looks like credentials
        let data = at::pread(fd.as_raw_fd(), 0, (size as usize).min(text_limit))?;
        if credentials_in(&data, size as usize > data.len()) {
            return Err(NotFound);
        }
    }
    Ok(Opened { fd, root: top.real, parts, size, dev: st.st_dev as u64, ino: st.st_ino as u64, kind, media })
}

/// Memory's content rule on what is shown: a credential key or token refuses it.
pub fn credentials_in(data: &[u8], cut: bool) -> bool {
    credentials::verdict(data, !cut, false).is_some()
}

fn spans_re() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| {
        RegexBuilder::new(
            "`([^`\n]{1,1024})`|\"([^\"\n]{1,1024})\"|\u{201c}([^\u{201d}\n]{1,1024})\u{201d}|\u{00ab}([^\u{00bb}\n]{1,1024})\u{00bb}",
        )
        .size_limit(256 << 20)
        .build()
        .expect("valid regex")
    })
}

fn range_re() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r"^bytes=([0-9]{0,20})-([0-9]{0,20})$").expect("valid regex"))
}

/// Path-like strings in a reply, in order (P5.11): backtick and quoted spans, then the words
/// outside them that hold "/" or end with a known extension. At most MAX_CANDIDATES.
pub fn candidates(text: &str) -> Vec<String> {
    let mut found: Vec<(usize, String)> = Vec::new();
    let mut rest = text.as_bytes().to_vec();
    for m in spans_re().captures_iter(text) {
        let whole = m.get(0).expect("match");
        let span = (1..=4).find_map(|i| m.get(i)).map_or("", |g| g.as_str()).trim().to_string();
        found.push((whole.start(), span));
        rest[whole.start()..whole.end()].fill(b' ');
    }
    let rest = String::from_utf8(rest).unwrap_or_default();
    let mut pos = 0;
    for word in rest.split_whitespace() {
        let start = pos + rest[pos..].find(word).unwrap_or(0);
        pos = start + word.len();
        let word = word.trim_start_matches(|c| LEADING.contains(c));
        let bare = word.trim_end_matches(|c| TRAILING.contains(c));
        if bare.is_empty() || bare.contains("://") {
            continue;
        }
        let ext = suffix(bare);
        if bare.contains('/') || TEXT_EXTENSIONS.contains(&ext.as_str()) || OTHER_KNOWN.contains(&ext.as_str()) {
            found.push((start, word.to_string()));
        }
    }
    found.sort_by_key(|f| f.0);
    let mut out: Vec<String> = Vec::new();
    for (_, s) in found {
        if !s.is_empty() && !out.contains(&s) {
            out.push(s);
        }
        if out.len() == MAX_CANDIDATES {
            break;
        }
    }
    out
}

/// The existing regular files a reply names inside `root`, opened once as `top` (each tried as
/// written, then with trailing punctuation trimmed), once each by (device, inode).
pub fn references(text: &str, root: &Path, top: &Root, budget: &mut Budget) -> Vec<FileRef> {
    let mut out = Vec::new();
    let mut seen: HashSet<(u64, u64)> = HashSet::new();
    for cand in candidates(text) {
        let trimmed = cand.trim_end_matches(|c| TRAILING.contains(c)).to_string();
        let mut tries = vec![cand.clone()];
        if !trimmed.is_empty() && trimmed != cand {
            tries.push(trimmed);
        }
        for written in tries {
            let Some(parts) = parts_of(root, &written) else { continue };
            if budget.walks == 0 {
                return out;
            }
            budget.walks -= 1;
            let Ok(fd) = walk(top, &parts, true) else { continue };
            if let Ok(st) = at::fstat(fd.as_raw_fd())
                && seen.insert((st.st_dev as u64, st.st_ino as u64))
            {
                let name = parts.last().map_or("", String::as_str);
                let (kind, _) = sniff(fd.as_raw_fd(), name, st.st_size as i64, DETECT_TEXT);
                out.push(FileRef {
                    path: written.clone(),
                    rel: parts.join("/"),
                    size: st.st_size as i64,
                    kind,
                    mtime_ns: at::mtime_ns(&st),
                });
            }
            break;
        }
    }
    out
}

/// One range (P5.7). Ok(None) serves the whole file; `Err(UNSATISFIABLE)` is a 416.
pub fn byte_range(header: Option<&str>, size: i64) -> Result<Option<(i64, i64)>, &'static str> {
    let Some(m) = header.and_then(|h| range_re().captures(h.trim())) else { return Ok(None) };
    let (first, last) = (&m[1], &m[2]);
    if first.is_empty() && last.is_empty() {
        return Ok(None);
    }
    let num = |s: &str| s.parse::<i128>().unwrap_or(i128::MAX);
    if first.is_empty() {
        let n = num(last);
        if n == 0 || size == 0 {
            return Err(UNSATISFIABLE);
        }
        return Ok(Some(((size as i128 - n).max(0) as i64, size - 1)));
    }
    let start = num(first);
    let end = if last.is_empty() { size as i128 - 1 } else { num(last) };
    if !last.is_empty() && end < start {
        return Ok(None);
    }
    if start >= size as i128 {
        return Err(UNSATISFIABLE);
    }
    Ok(Some((start as i64, end.min(size as i128 - 1) as i64)))
}

/// `length` bytes from `start`, CHUNK at a time, each read on a worker; the descriptor closes
/// at the end or when the reader goes away.
pub fn chunks(fd: OwnedFd, start: u64, length: u64) -> impl futures::Stream<Item = std::io::Result<Vec<u8>>> + Send {
    let fd = Arc::new(fd);
    futures::stream::unfold((fd, 0u64), move |(fd, sent)| async move {
        if sent >= length {
            return None;
        }
        let want = (CHUNK as u64).min(length - sent) as usize;
        let f = fd.clone();
        let got = tokio::task::spawn_blocking(move || at::pread(f.as_raw_fd(), start + sent, want)).await;
        match got {
            Ok(Ok(b)) if b.is_empty() => None,
            Ok(Ok(b)) => {
                let n = b.len() as u64;
                Some((Ok(b), (fd, sent + n)))
            }
            Ok(Err(e)) => Some((Err(e), (fd, length))),
            Err(_) => Some((Err(std::io::Error::other("read failed")), (fd, length))),
        }
    })
}

/// At most PREVIEW_MAX of a text file as `{text, truncated}`; Ok(None) when not text;
/// NotFound when what it would show looks like credentials.
pub fn preview(opened: Opened) -> Result<Option<serde_json::Value>, NotFound> {
    let data = at::pread(opened.fd.as_raw_fd(), 0, (opened.size.max(0) as usize).min(PREVIEW_MAX))?;
    drop(opened.fd);
    let cut = opened.size as usize > data.len();
    if credentials_in(&data, cut) {
        return Err(NotFound);
    }
    Ok(decode_text(&data, cut).map(|text| serde_json::json!({"text": text, "truncated": cut})))
}

/// RFC 6266 with an RFC 5987 `filename*`; the plain fallback is `[A-Za-z0-9._-]` only.
pub fn disposition(inline: bool, name: &str) -> String {
    let plain: String =
        name.chars().map(|c| if c.is_ascii_alphanumeric() || "._-".contains(c) { c } else { '_' }).collect();
    let plain = if plain.is_empty() { "file".to_string() } else { plain };
    let mut quoted = String::new();
    for b in name.as_bytes() {
        if b.is_ascii_alphanumeric() || b"_.-~".contains(b) {
            quoted.push(*b as char);
        } else {
            quoted.push_str(&format!("%{b:02X}"));
        }
    }
    format!("{}; filename=\"{plain}\"; filename*=UTF-8''{quoted}", if inline { "inline" } else { "attachment" })
}

/// The raw TCP peer is loopback and is not a configured trusted proxy (P5.2). `trusted` is
/// `proxyheaders::trusted_peer` for the configured proxies. Never from a forwarded header.
pub fn is_local(peer: &str, trusted: impl Fn(&str) -> bool) -> bool {
    match peer.parse::<std::net::IpAddr>() {
        Ok(ip) => ip.is_loopback() && !trusted(peer),
        Err(_) => false,
    }
}

fn openable_suffixes(kind: &str) -> &'static [&'static str] {
    match kind {
        "image" => &[".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif"],
        "video" => &[".mp4", ".m4v", ".mov", ".webm"],
        "audio" => &[".mp3", ".wav", ".ogg", ".oga", ".m4a"],
        "pdf" => &[".pdf"],
        "text" => TEXT_EXTENSIONS,
        _ => &[],
    }
}

/// Open on this computer only for an inline-safe kind whose name also says that kind (P5.3).
pub fn openable(opened: &Opened) -> bool {
    if !INLINE.contains(&opened.kind) || opened.media.is_none() {
        return false;
    }
    openable_suffixes(opened.kind).contains(&suffix(opened.name()).as_str())
}

/// The validated real path handed to `open`: still the very file that was checked (P5.3).
pub fn real_path(opened: &Opened) -> Option<String> {
    let mut real = PathBuf::from(&opened.root);
    real.extend(&opened.parts);
    let c = CString::new(real.as_os_str().as_bytes()).ok()?;
    // SAFETY: zeroed stat is a valid out-parameter.
    let mut st: libc::stat = unsafe { std::mem::zeroed() };
    // SAFETY: valid C string and out-parameter.
    if unsafe { libc::stat(c.as_ptr(), &mut st) } != 0 {
        return None;
    }
    ((st.st_dev as u64, st.st_ino as u64) == (opened.dev, opened.ino)).then(|| real.to_string_lossy().into_owned())
}

/// `open` (macOS) or `xdg-open` (Linux) on one file: a fixed argv, no shell, a timeout.
pub fn launch(real: &str) -> std::io::Result<()> {
    let done = hostos::run_capture(&hostos::open_argv(real), None, OPEN_TIMEOUT)?;
    if done.code != 0 {
        return Err(std::io::Error::other("open failed"));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn candidates_and_ranges() {
        let c = candidates("See `src/main.rs` and docs/a.md, plus notes.txt. Not https://x.y/z.");
        assert_eq!(c, vec!["src/main.rs", "docs/a.md,", "notes.txt."]);
        assert_eq!(byte_range(Some("bytes=0-9"), 100), Ok(Some((0, 9))));
        assert_eq!(byte_range(Some("bytes=-10"), 100), Ok(Some((90, 99))));
        assert_eq!(byte_range(Some("bytes=200-"), 100), Err(UNSATISFIABLE));
        assert_eq!(byte_range(Some("bytes=0-1,5-6"), 100), Ok(None));
        assert_eq!(disposition(true, "a b\".png"), "inline; filename=\"a_b_.png\"; filename*=UTF-8''a%20b%22.png");
    }
}
