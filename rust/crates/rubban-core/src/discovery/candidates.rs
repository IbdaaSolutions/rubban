//! Port of src/rubban/discovery/candidates.py: find folders under a workspace root that look
//! like agent homes (FR-002; 012 FR-005, FR-005a, FR-006, research R7).
//!
//! A folder is a candidate when it has a version-control folder, CLAUDE.md, AGENTS.md, a
//! `.claude/` folder or `.specify/`. Read-only. Scanning safely (research R7): a skip set decided
//! from names before anything is opened (tooling folders, hidden folders, Rubban's folders,
//! Claude Code's config folder, credential folders, keychains); a descriptor-based walk that
//! never follows a link; bounds of depth 3, 5,000 folders and 2.5 s.

use std::collections::{HashSet, VecDeque};
use std::ffi::{CStr, CString, OsStr};
use std::io;
use std::os::fd::{AsRawFd, FromRawFd, OwnedFd, RawFd};
use std::os::unix::ffi::OsStrExt;
use std::path::{Component, Path, PathBuf};
use std::time::Instant;

use serde_json::{Map, Value, json};

use crate::config::models::RESERVED_MEMBER_NAMES;
use crate::launch::resumable;
use crate::paths::{self, Locations};

pub const MAX_DEPTH: usize = 3;
pub const MAX_DIRS: usize = 5000;
pub const TIME_LIMIT: f64 = 2.5;
pub const MAX_BROWSE: usize = 2000;
pub const SKIP_DIRS: [&str; 9] = ["node_modules", ".venv", "venv", "__pycache__", ".git", ".hg", "dist", "build", ".tox"];
/// Under the home folder: credentials and the system's privacy database (research R7).
pub const SECRET_FOLDERS: [&str; 10] = [
    ".ssh", ".gnupg", ".aws", ".azure", ".config/gcloud", ".kube", ".docker", ".netrc",
    "Library/Keychains", "Library/Application Support/com.apple.TCC",
];
const KEYCHAINS: &str = "keychains";
const KEYCHAIN_SUFFIXES: [&str; 2] = [".keychain", ".keychain-db"];
const DIR_FLAGS: libc::c_int = libc::O_RDONLY | libc::O_DIRECTORY | libc::O_NOFOLLOW | libc::O_CLOEXEC;
const MAX_LINKS: usize = 40;
const SIGNALS: [(&str, &str); 5] =
    [("git", ".git"), ("claude_md", "CLAUDE.md"), ("agents_md", "AGENTS.md"), ("claude_dir", ".claude"), ("specify", ".specify")];

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Candidate {
    pub path: PathBuf,
    pub name: String,
    pub signals: Vec<&'static str>,
    pub depth: usize,
    /// The enclosing candidate repository, for module folders.
    pub inside: Option<PathBuf>,
}

/// A folder the scan could not read: "refused" or "missing".
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Entry {
    pub path: PathBuf,
    pub state: &'static str,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Scan {
    pub folder: PathBuf,
    /// "complete" | "stopped_early"
    pub status: &'static str,
    /// "depth" | "count" | "time", set when stopped early
    pub bound: Option<&'static str>,
    pub candidates: Vec<Candidate>,
    pub entries: Vec<Entry>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct BrowseEntry {
    pub name: String,
    pub path: PathBuf,
    /// "present" | "refused" | "unreadable"
    pub state: &'static str,
    pub signals: Vec<&'static str>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Browse {
    pub path: PathBuf,
    /// "present" | "refused" | "missing" | "skipped"
    pub state: &'static str,
    pub entries: Vec<BrowseEntry>,
}

// --- the skip set ------------------------------------------------------------------------------

/// `os.path.abspath`: absolute and normalised, links untouched.
pub fn abspath(p: &Path) -> PathBuf {
    PathBuf::from(crate::config::models::normpath(&paths::absolute(p).to_string_lossy()))
}

fn fold(s: &str) -> String {
    s.to_lowercase()
}

/// `path` as written and with its parent resolved, casefolded. The folder itself is never
/// resolved: that would look at it (Principle I).
fn spellings(path: &Path) -> Vec<String> {
    let absolute = abspath(path);
    let mut out = vec![fold(&absolute.to_string_lossy())];
    if let (Some(parent), Some(name)) = (absolute.parent(), absolute.file_name()) {
        out.push(fold(&paths::resolve_path(parent).join(name).to_string_lossy()));
    }
    out
}

/// Paths a scan never enters or looks at (research R7). Decided from names only.
#[derive(Debug, Clone)]
pub struct SkipSet {
    pub folders: Vec<String>,
}

impl SkipSet {
    pub fn new<I: IntoIterator<Item = PathBuf>>(folders: I) -> Self {
        let mut spelled: Vec<String> = folders.into_iter().flat_map(|f| spellings(&f)).collect();
        spelled.sort();
        spelled.dedup();
        SkipSet { folders: spelled }
    }

    /// Rubban's folders, Claude Code's config folder and the credential folders, each also where
    /// it points when it is itself a link (review E1).
    pub fn default_for(locs: Option<&Locations>) -> Self {
        let locs = locs.cloned().unwrap_or_else(paths::resolve);
        let home = paths::home_dir().unwrap_or_default();
        let mut folders = vec![locs.config, locs.state, locs.runtime, home.join(".claude"), resumable::claude_home()];
        folders.extend(SECRET_FOLDERS.iter().map(|f| home.join(f)));
        let targets: Vec<PathBuf> = folders.iter().map(|f| paths::resolve_path(f)).collect();
        folders.extend(targets);
        SkipSet::new(folders)
    }

    /// `path` (absolute) is, or lies under, a skipped folder, or has a keychain part.
    pub fn hit(&self, path: &Path) -> bool {
        let low = fold(&crate::config::models::normpath(&path.to_string_lossy()));
        if low.split('/').filter(|p| !p.is_empty()).any(|p| p == KEYCHAINS || KEYCHAIN_SUFFIXES.iter().any(|s| p.ends_with(s))) {
            return true;
        }
        self.folders.iter().any(|f| low == *f || low.starts_with(&format!("{}/", f.trim_end_matches('/'))))
    }
}

/// For routes: `path` resolves into a skipped folder (or is spelled as one).
pub fn is_skipped(path: &Path, skip: Option<&SkipSet>) -> bool {
    let owned;
    let skip = match skip {
        Some(s) => s,
        None => {
            owned = SkipSet::default_for(None);
            &owned
        }
    };
    skip.hit(&abspath(path)) || matches!(resolve_checked(path, skip), Ok(None))
}

fn enterable(name: &str) -> bool {
    !SKIP_DIRS.contains(&name) && !name.starts_with('.')
}

// --- descriptors -------------------------------------------------------------------------------

fn cstr(s: &OsStr) -> io::Result<CString> {
    CString::new(s.as_bytes()).map_err(|_| io::Error::from(io::ErrorKind::InvalidInput))
}

fn readlink(p: &Path) -> io::Result<PathBuf> {
    std::fs::read_link(p)
}

/// `path` absolute with every link resolved, each step checked against `skip` before it is
/// looked at: None when it is, or leads through a link into, a skipped folder. A step that does
/// not exist ends the walk, the rest kept as written. Err(ELOOP) after too many links.
fn resolve_checked(path: &Path, skip: &SkipSet) -> io::Result<Option<PathBuf>> {
    let abs = paths::absolute(path);
    let mut pending: VecDeque<String> = abs
        .components()
        .filter_map(|c| match c {
            Component::Normal(s) => Some(s.to_string_lossy().into_owned()),
            Component::ParentDir => Some("..".into()),
            _ => None,
        })
        .collect();
    let mut cur = PathBuf::from("/");
    let mut links = 0;
    while let Some(part) = pending.pop_front() {
        if part.is_empty() || part == "." {
            continue;
        }
        if part == ".." {
            cur = cur.parent().map(Path::to_path_buf).unwrap_or_else(|| PathBuf::from("/"));
            continue;
        }
        let nxt = cur.join(&part);
        if skip.hit(&nxt) {
            return Ok(None);
        }
        match readlink(&nxt) {
            Ok(target) => {
                links += 1;
                if links > MAX_LINKS {
                    return Err(io::Error::from_raw_os_error(libc::ELOOP));
                }
                if target.is_absolute() {
                    cur = PathBuf::from("/");
                }
                let parts: Vec<String> = target
                    .components()
                    .filter_map(|c| match c {
                        Component::Normal(s) => Some(s.to_string_lossy().into_owned()),
                        Component::ParentDir => Some("..".into()),
                        Component::CurDir => Some(".".into()),
                        _ => None,
                    })
                    .collect();
                for p in parts.into_iter().rev() {
                    pending.push_front(p);
                }
            }
            Err(e) if e.raw_os_error() == Some(libc::EINVAL) => cur = nxt,
            Err(_) => {
                let mut out = nxt;
                out.extend(pending.iter());
                return Ok(Some(out));
            }
        }
    }
    Ok(Some(cur))
}

fn open_at(dirfd: RawFd, name: &OsStr) -> io::Result<OwnedFd> {
    let c = cstr(name)?;
    // SAFETY: valid fd and C string.
    let fd = unsafe { libc::openat(dirfd, c.as_ptr(), DIR_FLAGS) };
    if fd < 0 {
        return Err(io::Error::last_os_error());
    }
    // SAFETY: fresh descriptor owned here.
    Ok(unsafe { OwnedFd::from_raw_fd(fd) })
}

/// A descriptor of the resolved folder `real`, every step from `/` opened without following a
/// link.
fn open_resolved(real: &Path) -> io::Result<OwnedFd> {
    let root = cstr(OsStr::new("/"))?;
    // SAFETY: valid C string.
    let fd = unsafe { libc::open(root.as_ptr(), DIR_FLAGS) };
    if fd < 0 {
        return Err(io::Error::last_os_error());
    }
    // SAFETY: fresh descriptor owned here.
    let mut fd = unsafe { OwnedFd::from_raw_fd(fd) };
    for c in real.components() {
        if let Component::Normal(name) = c {
            fd = open_at(fd.as_raw_fd(), name)?;
        }
    }
    Ok(fd)
}

/// `fstatat(fd, name, AT_SYMLINK_NOFOLLOW)` mode.
pub(crate) fn lstat_at(fd: RawFd, name: &str) -> io::Result<u32> {
    let c = cstr(OsStr::new(name))?;
    // SAFETY: zeroed stat is a valid out buffer.
    let mut st: libc::stat = unsafe { std::mem::zeroed() };
    // SAFETY: valid fd, C string and out pointer.
    if unsafe { libc::fstatat(fd, c.as_ptr(), &mut st, libc::AT_SYMLINK_NOFOLLOW) } != 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(st.st_mode as u32)
}

const S_IFMT: u32 = libc::S_IFMT as u32;
fn is_lnk(m: u32) -> bool {
    m & S_IFMT == libc::S_IFLNK as u32
}
fn is_dir(m: u32) -> bool {
    m & S_IFMT == libc::S_IFDIR as u32
}
fn is_reg(m: u32) -> bool {
    m & S_IFMT == libc::S_IFREG as u32
}

/// The signals of the folder open as `fd` (at `path`), never through a link: a link named like a
/// signal counts by its name and is not followed. A skipped path gives no signal.
fn signals_at(fd: RawFd, path: &Path, skip: &SkipSet) -> Vec<&'static str> {
    let mut found = vec![];
    for (signal, entry) in SIGNALS {
        if skip.hit(&path.join(entry)) {
            continue;
        }
        let Ok(mode) = lstat_at(fd, entry) else { continue };
        let folder_like = entry.starts_with('.');
        if is_lnk(mode) || (folder_like && is_dir(mode)) || ((!folder_like || entry == ".git") && is_reg(mode)) {
            found.push(signal);
        }
    }
    found
}

/// The signals of one folder (a member's), read as the scan reads them; empty when the folder
/// is missing, unreadable or skipped.
pub fn signals_for(path: &Path, skip: Option<&SkipSet>) -> Vec<&'static str> {
    let owned;
    let skip = match skip {
        Some(s) => s,
        None => {
            owned = SkipSet::default_for(None);
            &owned
        }
    };
    let Ok(Some(real)) = resolve_checked(path, skip) else { return vec![] };
    let Ok(fd) = open_resolved(&real) else { return vec![] };
    signals_at(fd.as_raw_fd(), &real, skip)
}

/// `os.scandir(fd)`: (name, is a real directory) for every entry. The descriptor is duplicated.
pub(crate) fn list_dir(fd: RawFd) -> io::Result<Vec<(String, bool)>> {
    // SAFETY: duplicating an open descriptor; fdopendir takes ownership of the copy.
    let dup = unsafe { libc::fcntl(fd, libc::F_DUPFD_CLOEXEC, 0) };
    if dup < 0 {
        return Err(io::Error::last_os_error());
    }
    // SAFETY: dup is a directory descriptor we own.
    let dir = unsafe { libc::fdopendir(dup) };
    if dir.is_null() {
        let e = io::Error::last_os_error();
        // SAFETY: fdopendir failed, so dup is still ours to close.
        unsafe { libc::close(dup) };
        return Err(e);
    }
    // SAFETY: rewind so the listing starts at the beginning whatever the copy's offset.
    unsafe { libc::rewinddir(dir) };
    let mut out = vec![];
    loop {
        // SAFETY: errno reset then readdir on a valid DIR*.
        unsafe { *errno_ptr() = 0 };
        let ent = unsafe { libc::readdir(dir) };
        if ent.is_null() {
            let err = unsafe { *errno_ptr() };
            unsafe { libc::closedir(dir) };
            if err != 0 {
                return Err(io::Error::from_raw_os_error(err));
            }
            break;
        }
        // SAFETY: d_name is a NUL-terminated string inside the dirent.
        let name = unsafe { CStr::from_ptr((*ent).d_name.as_ptr()) }.to_string_lossy().into_owned();
        if name == "." || name == ".." {
            continue;
        }
        let dtype = unsafe { (*ent).d_type };
        let dir_like = match dtype {
            libc::DT_DIR => true,
            libc::DT_UNKNOWN => lstat_at(fd, &name).map(is_dir).unwrap_or(false),
            _ => false,
        };
        out.push((name, dir_like));
    }
    Ok(out)
}

#[cfg(target_os = "macos")]
unsafe fn errno_ptr() -> *mut libc::c_int {
    unsafe { libc::__error() }
}
#[cfg(not(target_os = "macos"))]
unsafe fn errno_ptr() -> *mut libc::c_int {
    unsafe { libc::__errno_location() }
}

// --- the walk ----------------------------------------------------------------------------------

struct Walk<'a> {
    skip: &'a SkipSet,
    max_depth: usize,
    max_dirs: Option<usize>,
    time_limit: Option<f64>,
    clock: &'a dyn Fn() -> f64,
    start: f64,
    opened: usize,
    stopped: Option<&'static str>,
    depth_hit: bool,
    found: Vec<(PathBuf, Vec<&'static str>, usize)>,
    entries: Vec<Entry>,
}

impl Walk<'_> {
    fn out_of_budget(&mut self) -> bool {
        if self.stopped.is_none() {
            if self.time_limit.is_some_and(|t| (self.clock)() - self.start >= t) {
                self.stopped = Some("time");
            } else if self.max_dirs.is_some_and(|m| self.opened >= m) {
                self.stopped = Some("count");
            }
        }
        self.stopped.is_some()
    }

    /// The names below `fd` a walk may enter, sorted; names are checked before anything is asked
    /// about the entry.
    fn subfolders(&self, fd: RawFd, path: &Path) -> io::Result<Vec<String>> {
        let mut names: Vec<String> = list_dir(fd)?
            .into_iter()
            .filter(|(n, dir)| enterable(n) && !self.skip.hit(&path.join(n)) && *dir)
            .map(|(n, _)| n)
            .collect();
        names.sort();
        Ok(names)
    }

    fn visit(&mut self, fd: RawFd, path: &Path, depth: usize) {
        let sig = signals_at(fd, path, self.skip);
        if !sig.is_empty() {
            self.found.push((path.to_path_buf(), sig, depth));
        }
        let names = match self.subfolders(fd, path) {
            Ok(n) => n,
            Err(e) if e.kind() == io::ErrorKind::NotFound => {
                self.entries.push(Entry { path: path.into(), state: "missing" });
                return;
            }
            Err(_) => {
                self.entries.push(Entry { path: path.into(), state: "refused" });
                return;
            }
        };
        if depth >= self.max_depth {
            self.depth_hit = self.depth_hit || !names.is_empty();
            return;
        }
        for name in names {
            if self.out_of_budget() {
                return;
            }
            let child = path.join(&name);
            let child_fd = match open_at(fd, OsStr::new(&name)) {
                Ok(c) => c,
                Err(e) if e.kind() == io::ErrorKind::PermissionDenied => {
                    self.entries.push(Entry { path: child, state: "refused" });
                    continue;
                }
                Err(e) if e.kind() == io::ErrorKind::NotFound => {
                    self.entries.push(Entry { path: child, state: "missing" });
                    continue;
                }
                Err(_) => continue, // now a link (ELOOP) or not a folder: never followed
            };
            self.opened += 1;
            self.visit(child_fd.as_raw_fd(), &child, depth + 1);
        }
    }
}

fn monotonic() -> f64 {
    use std::sync::OnceLock;
    static T0: OnceLock<Instant> = OnceLock::new();
    T0.get_or_init(Instant::now).elapsed().as_secs_f64()
}

/// Options of `scan` (Python keyword arguments); `Default` is the board's bounded scan.
pub struct ScanOptions<'a> {
    pub max_depth: usize,
    pub max_dirs: Option<usize>,
    pub time_limit: Option<f64>,
    pub clock: &'a dyn Fn() -> f64,
    pub skip: Option<&'a SkipSet>,
}

impl Default for ScanOptions<'_> {
    fn default() -> Self {
        ScanOptions { max_depth: MAX_DEPTH, max_dirs: Some(MAX_DIRS), time_limit: Some(TIME_LIMIT), clock: &monotonic, skip: None }
    }
}

/// Candidates under `folder` (research R7). A skipped `folder` gives nothing (FR-005a).
pub fn scan(folder: &Path, opts: ScanOptions<'_>) -> Scan {
    let owned;
    let skip = match opts.skip {
        Some(s) => s,
        None => {
            owned = SkipSet::default_for(None);
            &owned
        }
    };
    let empty = |folder: PathBuf, entries: Vec<Entry>| Scan { folder, status: "complete", bound: None, candidates: vec![], entries };
    let real = match resolve_checked(folder, skip) {
        Err(_) => {
            let real = abspath(folder);
            return empty(real.clone(), vec![Entry { path: real, state: "missing" }]);
        }
        Ok(None) => return empty(abspath(folder), vec![]),
        Ok(Some(r)) => r,
    };
    let fd = match open_resolved(&real) {
        Ok(fd) => fd,
        Err(e) if e.kind() == io::ErrorKind::PermissionDenied => {
            return empty(real.clone(), vec![Entry { path: real, state: "refused" }]);
        }
        Err(_) => return empty(real.clone(), vec![Entry { path: real, state: "missing" }]),
    };
    let mut walk = Walk {
        skip,
        max_depth: opts.max_depth,
        max_dirs: opts.max_dirs,
        time_limit: opts.time_limit,
        clock: opts.clock,
        start: (opts.clock)(),
        opened: 1,
        stopped: None,
        depth_hit: false,
        found: vec![],
        entries: vec![],
    };
    walk.visit(fd.as_raw_fd(), &real, 0);
    let bound = walk.stopped.or(if walk.depth_hit { Some("depth") } else { None });
    Scan {
        candidates: candidates(&real, &walk.found),
        folder: real,
        status: if bound.is_some() { "stopped_early" } else { "complete" },
        bound,
        entries: walk.entries,
    }
}

/// `rub init`'s candidates: bounded by depth only.
pub fn discover(root: &Path, max_depth: usize) -> Vec<Candidate> {
    scan(root, ScanOptions { max_depth, max_dirs: None, time_limit: None, ..Default::default() }).candidates
}

fn candidates(root: &Path, found: &[(PathBuf, Vec<&'static str>, usize)]) -> Vec<Candidate> {
    let names = unique_names(
        &found.iter().map(|(p, _, _)| slugify(&p.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default())).collect::<Vec<_>>(),
        &HashSet::new(),
    );
    let repos: Vec<&PathBuf> = found.iter().filter(|(p, s, _)| s.contains(&"git") && p != root).map(|(p, _, _)| p).collect();
    found
        .iter()
        .zip(names)
        .map(|((p, s, d), n)| Candidate {
            path: p.clone(),
            name: n,
            signals: s.clone(),
            depth: *d,
            inside: if s.contains(&"git") { None } else { enclosing(p, &repos) },
        })
        .collect()
}

/// The nearest candidate repository strictly above `path`, if any.
fn enclosing(path: &Path, repos: &[&PathBuf]) -> Option<PathBuf> {
    repos
        .iter()
        .filter(|r| r.as_path() != path && path.starts_with(r))
        .max_by_key(|r| r.components().count())
        .map(|r| (*r).clone())
}

// --- one level, for the folder picker ----------------------------------------------------------

/// The folders directly inside `folder` with their signals: hidden, tooling and skipped folders
/// are never listed; links are not followed.
pub fn browse(folder: &Path, skip: Option<&SkipSet>, limit: usize) -> Browse {
    let owned;
    let skip = match skip {
        Some(s) => s,
        None => {
            owned = SkipSet::default_for(None);
            &owned
        }
    };
    let b = |path: PathBuf, state: &'static str| Browse { path, state, entries: vec![] };
    let real = match resolve_checked(folder, skip) {
        Err(_) => return b(abspath(folder), "missing"),
        Ok(None) => return b(abspath(folder), "skipped"),
        Ok(Some(r)) => r,
    };
    let fd = match open_resolved(&real) {
        Ok(fd) => fd,
        Err(e) if e.kind() == io::ErrorKind::PermissionDenied => return b(real, "refused"),
        Err(_) => return b(real, "missing"),
    };
    let walk = Walk {
        skip, max_depth: 1, max_dirs: None, time_limit: None, clock: &monotonic, start: 0.0, opened: 0,
        stopped: None, depth_hit: false, found: vec![], entries: vec![],
    };
    let names = match walk.subfolders(fd.as_raw_fd(), &real) {
        Ok(n) => n.into_iter().take(limit).collect::<Vec<_>>(),
        Err(e) if e.kind() == io::ErrorKind::PermissionDenied => return b(real, "refused"),
        Err(_) => return b(real, "missing"),
    };
    let mut out = vec![];
    for name in names {
        let p = real.join(&name);
        match open_at(fd.as_raw_fd(), OsStr::new(&name)) {
            Ok(child) => {
                let signals = signals_at(child.as_raw_fd(), &p, skip);
                out.push(BrowseEntry { name, path: p, state: "present", signals });
            }
            Err(e) if e.kind() == io::ErrorKind::PermissionDenied => out.push(BrowseEntry { name, path: p, state: "refused", signals: vec![] }),
            Err(e) if e.kind() == io::ErrorKind::NotFound => {}
            Err(_) => out.push(BrowseEntry { name, path: p, state: "unreadable", signals: vec![] }),
        }
    }
    Browse { path: real, state: "present", entries: out }
}

// --- names and the board's view ----------------------------------------------------------------

/// Has Claude Code ever run in `path`? Its folder under Claude Code's `projects` exists. Only
/// `stat` (Principle I); a folder that cannot be looked at is "unknown" (Principle V).
pub fn seen_state(path: &Path, claude_dir: Option<&Path>) -> &'static str {
    let home = claude_dir.map(Path::to_path_buf).unwrap_or_else(resumable::claude_home);
    let target = home.join("projects").join(resumable::encoded(path));
    match std::fs::metadata(&target) {
        Ok(m) if m.is_dir() => "yes",
        Ok(_) => "unknown",
        Err(e) if e.kind() == io::ErrorKind::NotFound || e.raw_os_error() == Some(libc::ENOTDIR) => "no",
        Err(_) => "unknown",
    }
}

pub fn seen_before(path: &Path, claude_dir: Option<&Path>) -> bool {
    seen_state(path, claude_dir) == "yes"
}

/// One candidate as `POST /scan` returns it (contracts/api.md, FR-006, FR-018a).
pub fn candidate_view(c: &Candidate, seen: bool, already_in: &[Map<String, Value>]) -> Value {
    let mut v = json!({
        "path": c.path.to_string_lossy(),
        "name": c.name,
        "signals": c.signals,
        "depth": c.depth,
        "seen_before": seen,
    });
    if let Some(i) = &c.inside {
        v["inside"] = json!(i.to_string_lossy());
    }
    if !already_in.is_empty() {
        v["already_in"] = json!(already_in);
    }
    v
}

/// `POST /scan`'s body. `already_in` names the agents using a folder.
pub fn scan_view(
    result: &Scan,
    show_folded: bool,
    already_in: &dyn Fn(&Path) -> Vec<Map<String, Value>>,
    claude_dir: Option<&Path>,
) -> Value {
    let mut v = json!({
        "folder": result.folder.to_string_lossy(),
        "status": result.status,
        "candidates": result.candidates.iter()
            .filter(|c| show_folded || c.inside.is_none())
            .map(|c| candidate_view(c, seen_before(&c.path, claude_dir), &already_in(&c.path)))
            .collect::<Vec<_>>(),
        "entries": result.entries.iter().map(|e| json!({"path": e.path.to_string_lossy(), "state": e.state})).collect::<Vec<_>>(),
    });
    if let Some(b) = result.bound {
        v["bound"] = json!(b);
    }
    v
}

pub fn slugify(name: &str) -> String {
    let lower = name.to_lowercase();
    let mut slug = String::new();
    let mut dash = false;
    for c in lower.chars() {
        if c.is_ascii_lowercase() || c.is_ascii_digit() {
            slug.push(c);
            dash = false;
        } else if !dash {
            slug.push('-');
            dash = true;
        }
    }
    let trimmed: String = slug.trim_matches('-').chars().take(32).collect();
    let out = trimmed.trim_matches('-').to_string();
    if out.is_empty() { "member".into() } else { out }
}

/// Make suggested names unique (`api`, `api-2`…); never a reserved name.
pub fn unique_names(names: &[String], taken: &HashSet<String>) -> Vec<String> {
    let mut used: HashSet<String> = taken.clone();
    used.extend(RESERVED_MEMBER_NAMES.iter().map(|s| s.to_string()));
    let mut out = vec![];
    for n in names {
        let mut candidate = n.clone();
        let mut i = 2;
        while used.contains(&candidate) {
            let suffix = format!("-{i}");
            let keep: String = n.chars().take(32usize.saturating_sub(suffix.len())).collect();
            candidate = format!("{keep}{suffix}");
            i += 1;
        }
        used.insert(candidate.clone());
        out.push(candidate);
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn scan_skips_and_never_follows_links() {
        let t = tempfile::tempdir().unwrap();
        let root = paths::resolve_path(t.path());
        std::fs::create_dir_all(root.join("api/.git")).unwrap();
        std::fs::create_dir_all(root.join("api/backend")).unwrap();
        std::fs::write(root.join("api/backend/CLAUDE.md"), "x").unwrap();
        std::fs::create_dir_all(root.join("node_modules/pkg/.git")).unwrap();
        std::fs::create_dir_all(root.join("secret/.git")).unwrap();
        std::os::unix::fs::symlink(root.join("api"), root.join("alias")).unwrap();
        let skip = SkipSet::new([root.join("secret")]);
        let s = scan(&root, ScanOptions { skip: Some(&skip), ..Default::default() });
        let found: Vec<(&str, Option<String>)> = s
            .candidates
            .iter()
            .map(|c| (c.name.as_str(), c.inside.as_ref().map(|i| i.file_name().unwrap().to_string_lossy().into_owned())))
            .collect();
        assert_eq!(found, vec![("api", None), ("backend", Some("api".to_string()))]);
        assert_eq!(s.status, "complete");
        assert_eq!(unique_names(&["lead".into(), "api".into(), "api".into()], &HashSet::new()), vec!["lead-2", "api", "api-2"]);
        assert_eq!(slugify("My App!"), "my-app");
    }
}
