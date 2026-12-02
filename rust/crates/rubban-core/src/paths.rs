//! Port of src/rubban/paths.py: where Rubban keeps its files (research R12, E18; Constitution II, X).
//!
//! Three locations, all outside the source repository, every member and every workspace root:
//! config (user-editable TOML), state (SQLite, generated files, spool, logs, secrets) and runtime
//! (Unix sockets only; short on purpose, macOS limits socket paths to ~104 bytes).
//!
//! Defaults follow platformdirs 4.x exactly so the Python and Rust builds share one install:
//! `$XDG_CONFIG_HOME/rubban` / `$XDG_STATE_HOME/rubban` when set to an absolute path (on macOS
//! too), else `~/Library/Application Support/rubban` for both on macOS and `~/.config/rubban`,
//! `~/.local/state/rubban` on Linux.

use std::ffi::{CString, OsStr};
use std::fs;
use std::io::{self, Read, Write};
use std::os::fd::{AsRawFd, FromRawFd, OwnedFd, RawFd};
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::{DirBuilderExt, MetadataExt, OpenOptionsExt, PermissionsExt};
use std::path::{Path, PathBuf};

pub const APP: &str = "rubban";
pub const DIR_MODE: u32 = 0o700;
pub const FILE_MODE: u32 = 0o600;

pub const LOCATION_CODES: [&str; 6] = [
    "location_inside_protected_tree",
    "not_a_real_directory",
    "not_a_real_file",
    "wrong_owner",
    "wrong_mode",
    "unsafe_parent",
];

/// A Rubban location would put runtime data somewhere it must never live (`.code` as in Python).
#[derive(Debug, thiserror::Error)]
#[error("{code}: {}", path.display())]
pub struct UnsafeLocationError {
    pub code: &'static str,
    pub path: PathBuf,
}

/// Either an unsafe location or a plain OS error (Python lets OSError through).
#[derive(Debug, thiserror::Error)]
pub enum LocationError {
    #[error(transparent)]
    Unsafe(#[from] UnsafeLocationError),
    #[error(transparent)]
    Io(#[from] io::Error),
}

impl LocationError {
    pub fn unsafe_(code: &'static str, path: impl Into<PathBuf>) -> Self {
        LocationError::Unsafe(UnsafeLocationError { code, path: path.into() })
    }
    /// The `.code` of an unsafe location, None for an OS error.
    pub fn code(&self) -> Option<&'static str> {
        match self {
            LocationError::Unsafe(u) => Some(u.code),
            LocationError::Io(_) => None,
        }
    }
    pub fn is_not_found(&self) -> bool {
        matches!(self, LocationError::Io(e) if e.kind() == io::ErrorKind::NotFound)
    }
}

pub type Result<T> = std::result::Result<T, LocationError>;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Locations {
    pub config: PathBuf,
    pub state: PathBuf,
    pub runtime: PathBuf,
}

impl Locations {
    pub fn workspaces(&self) -> PathBuf {
        self.config.join("workspaces")
    }
    pub fn service_config(&self) -> PathBuf {
        self.config.join("rubban.toml")
    }
    pub fn database(&self) -> PathBuf {
        self.state.join("rubban.sqlite")
    }
    pub fn spool(&self) -> PathBuf {
        self.state.join("spool")
    }
    pub fn ingest_socket(&self) -> PathBuf {
        self.runtime.join("ingest.sock")
    }
    pub fn workspace_state(&self, workspace: &str) -> PathBuf {
        self.state.join("workspaces").join(workspace)
    }
    /// The lead's own working folder: Rubban's, never a project's (Constitution III).
    pub fn lead_dir(&self, workspace: &str) -> PathBuf {
        self.workspace_state(workspace).join("lead")
    }
    /// A project's editable brief: `instructions.md` and `docs/` (FR-050).
    pub fn brief_source(&self, workspace: &str) -> PathBuf {
        self.config.join("briefs").join(workspace)
    }
    /// Immutable copies of each brief revision, one folder per revision (R8).
    pub fn brief_snapshots(&self, workspace: &str) -> PathBuf {
        self.state.join("briefs").join(workspace)
    }
    /// Copies of captured plan documents, one folder per conversation (FR-045).
    pub fn plan_versions(&self) -> PathBuf {
        self.state.join("plans").join("versions")
    }
    /// Images attached to board messages, one folder per conversation (006 R6).
    pub fn attachments(&self) -> PathBuf {
        self.state.join("attachments")
    }
}

pub(crate) fn uid() -> u32 {
    // SAFETY: getuid never fails.
    unsafe { libc::getuid() }
}

/// Expand a leading `~` like os.path.expanduser (an empty HOME counts as unset, as platformdirs).
pub fn expand_user(p: &str) -> PathBuf {
    if (p == "~" || p.starts_with("~/"))
        && let Some(home) = home_dir()
    {
        let rest = p.trim_start_matches('~').trim_start_matches('/');
        return if rest.is_empty() { home } else { home.join(rest) };
    }
    PathBuf::from(p)
}

/// `$HOME` when non-empty, else the password database.
pub fn home_dir() -> Option<PathBuf> {
    match std::env::var_os("HOME") {
        Some(h) if !h.is_empty() => Some(PathBuf::from(h)),
        _ => dirs::home_dir().filter(|p| !p.as_os_str().is_empty()),
    }
}

fn xdg_dir(var: &str) -> Option<PathBuf> {
    let v = std::env::var(var).ok()?;
    let v = v.trim();
    v.starts_with('/').then(|| PathBuf::from(v))
}

fn home_rel(rel: &str) -> PathBuf {
    expand_user(&format!("~/{rel}"))
}

/// platformdirs `user_config_dir("rubban")`.
pub fn user_config_dir() -> PathBuf {
    if let Some(p) = xdg_dir("XDG_CONFIG_HOME") {
        return p.join(APP);
    }
    if cfg!(target_os = "macos") {
        home_rel("Library/Application Support").join(APP)
    } else {
        home_rel(".config").join(APP)
    }
}

/// platformdirs `user_state_dir("rubban")`.
pub fn user_state_dir() -> PathBuf {
    if let Some(p) = xdg_dir("XDG_STATE_HOME") {
        return p.join(APP);
    }
    if cfg!(target_os = "macos") {
        home_rel("Library/Application Support").join(APP)
    } else {
        home_rel(".local/state").join(APP)
    }
}

fn default_runtime() -> PathBuf {
    PathBuf::from("/tmp").join(format!("{APP}-{}", uid()))
}

fn env_nonempty(name: &str) -> Option<String> {
    std::env::var(name).ok().filter(|v| !v.is_empty())
}

/// Resolve locations from `RUBBAN_CONFIG_DIR` / `RUBBAN_STATE_DIR` / `RUBBAN_RUNTIME_DIR` or the
/// platform defaults.
pub fn resolve() -> Locations {
    Locations {
        config: env_nonempty("RUBBAN_CONFIG_DIR").map(|v| expand_user(&v)).unwrap_or_else(user_config_dir),
        state: env_nonempty("RUBBAN_STATE_DIR").map(|v| expand_user(&v)).unwrap_or_else(user_state_dir),
        runtime: env_nonempty("RUBBAN_RUNTIME_DIR").map(|v| expand_user(&v)).unwrap_or_else(default_runtime),
    }
}

/// `p` made absolute against the current directory, without touching links (Path.absolute()).
pub fn absolute(p: &Path) -> PathBuf {
    if p.is_absolute() {
        p.to_path_buf()
    } else {
        std::env::current_dir().map(|c| c.join(p)).unwrap_or_else(|_| p.to_path_buf())
    }
}

/// Like Python's `Path.resolve()` (non-strict, `os.path.realpath`): every link followed step by
/// step, `..` applied to the resolved prefix, a missing step (or a dangling link's missing
/// target) kept as written with the walk going on, so a later `..` still climbs.
pub fn resolve_path(p: &Path) -> PathBuf {
    use std::collections::VecDeque;
    use std::ffi::OsString;
    use std::path::Component;
    const MAX_LINKS: usize = 40;
    fn parts(p: &Path) -> impl DoubleEndedIterator<Item = OsString> + '_ {
        p.components().filter_map(|c| match c {
            Component::Normal(s) => Some(s.to_os_string()),
            Component::ParentDir => Some(OsString::from("..")),
            _ => None,
        })
    }
    let abs = absolute(p);
    let mut pending: VecDeque<OsString> = parts(&abs).collect();
    let mut cur = PathBuf::from("/");
    let mut links = 0;
    while let Some(part) = pending.pop_front() {
        if part == ".." {
            cur.pop();
            continue;
        }
        let nxt = cur.join(&part);
        match fs::read_link(&nxt) {
            Ok(target) if links < MAX_LINKS => {
                links += 1;
                if target.is_absolute() {
                    cur = PathBuf::from("/");
                }
                for t in parts(&target).rev() {
                    pending.push_front(t);
                }
            }
            // Not a link, missing, unreadable, or a link loop: the step as written.
            _ => cur = nxt,
        }
    }
    on_disk_spelling(cur)
}

/// macOS volumes are usually case-insensitive: give the existing part of an already resolved
/// path its on-disk spelling, so `/users/x` and `/Users/x` compare equal. Elsewhere: unchanged.  // private-data: allow
fn on_disk_spelling(resolved: PathBuf) -> PathBuf {
    if !cfg!(target_os = "macos") {
        return resolved;
    }
    for prefix in resolved.ancestors() {
        if let Ok(real) = fs::canonicalize(prefix) {
            return match resolved.strip_prefix(prefix) {
                Ok(tail) if tail.as_os_str().is_empty() => real,
                Ok(tail) => real.join(tail),
                Err(_) => resolved,
            };
        }
    }
    resolved
}

/// `child` lies at or below `parent` once both are resolved.
pub fn is_within(child: &Path, parent: &Path) -> bool {
    resolve_path(child).starts_with(resolve_path(parent))
}

/// The Rubban source checkout this binary runs from, if it runs from one.
pub fn source_tree() -> Option<PathBuf> {
    let exe = std::env::current_exe().ok()?;
    let exe = fs::canonicalize(&exe).unwrap_or(exe);
    exe.ancestors()
        .skip(1)
        .find(|p| p.join("pyproject.toml").is_file() && p.join("src").join("rubban").is_dir())
        .map(Path::to_path_buf)
}

/// Refuse locations inside the source tree or inside any member / workspace root (FR-062).
pub fn check_locations(locs: &Locations, forbidden_roots: &[PathBuf]) -> Result<()> {
    let mut forbidden: Vec<PathBuf> = forbidden_roots.to_vec();
    if let Some(src) = source_tree() {
        forbidden.push(src);
    }
    for loc in [&locs.config, &locs.state, &locs.runtime] {
        for root in &forbidden {
            if is_within(loc, root) {
                return Err(LocationError::unsafe_("location_inside_protected_tree", loc));
            }
        }
    }
    Ok(())
}

/// Every existing ancestor must be unwritable by others, or sticky (like /tmp).
fn check_ancestors(path: &Path) -> Result<()> {
    let abs = absolute(path);
    for parent in abs.ancestors().skip(1) {
        let md = match fs::metadata(parent) {
            Ok(md) => md,
            Err(e) if e.kind() == io::ErrorKind::NotFound => continue,
            Err(e) => return Err(e.into()),
        };
        let mode = md.mode();
        let loose = mode & 0o022;
        if loose != 0 && mode & 0o1000 == 0 {
            return Err(LocationError::unsafe_("unsafe_parent", parent));
        }
    }
    Ok(())
}

fn cstr(s: &OsStr) -> io::Result<CString> {
    CString::new(s.as_bytes()).map_err(|_| io::Error::from(io::ErrorKind::InvalidInput))
}

pub(crate) fn fstat(fd: RawFd) -> io::Result<libc::stat> {
    // SAFETY: zeroed stat is a valid out buffer.
    let mut st: libc::stat = unsafe { std::mem::zeroed() };
    // SAFETY: fd is open, st is a valid out pointer.
    if unsafe { libc::fstat(fd, &mut st) } != 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(st)
}

const S_IFMT: u32 = libc::S_IFMT as u32;
const DIR_FLAGS: libc::c_int = libc::O_RDONLY | libc::O_DIRECTORY | libc::O_NOFOLLOW | libc::O_CLOEXEC;

fn open_raw(dirfd: Option<RawFd>, name: &CString, flags: libc::c_int, mode: u32) -> io::Result<OwnedFd> {
    // SAFETY: valid C string, plain int flags.
    let fd = unsafe {
        match dirfd {
            Some(d) => libc::openat(d, name.as_ptr(), flags, mode as libc::c_uint),
            None => libc::open(name.as_ptr(), flags, mode as libc::c_uint),
        }
    };
    if fd < 0 {
        return Err(io::Error::last_os_error());
    }
    // SAFETY: fd was just opened and is owned here.
    Ok(unsafe { OwnedFd::from_raw_fd(fd) })
}

/// Create `path` (0700) if needed, then verify it is a real directory owned by us, 0700, on an
/// `O_NOFOLLOW` descriptor of the directory itself. Never re-permissions an existing folder.
pub fn ensure_private_dir(path: &Path) -> Result<PathBuf> {
    check_ancestors(path)?;
    let missing: Vec<&Path> =
        path.ancestors().filter(|p| !p.as_os_str().is_empty() && !p.exists()).collect();
    for p in missing.iter().rev() {
        match fs::DirBuilder::new().mode(DIR_MODE).create(p) {
            Ok(()) => {}
            Err(e) if e.kind() == io::ErrorKind::AlreadyExists => {}
            Err(e) => return Err(e.into()),
        }
    }
    let fd = open_raw(None, &cstr(path.as_os_str())?, DIR_FLAGS, 0)
        .map_err(|_| LocationError::unsafe_("not_a_real_directory", path))?;
    let st = fstat(fd.as_raw_fd())?;
    if st.st_mode as u32 & S_IFMT != libc::S_IFDIR as u32 {
        return Err(LocationError::unsafe_("not_a_real_directory", path));
    }
    if st.st_uid != uid() {
        return Err(LocationError::unsafe_("wrong_owner", path));
    }
    if st.st_mode as u32 & 0o077 != 0 {
        return Err(LocationError::unsafe_("wrong_mode", path));
    }
    Ok(path.to_path_buf())
}

fn tmp_suffix() -> String {
    hex::encode(rand::random::<[u8; 6]>())
}

/// Write a file readable only by its owner, atomically: a unique exclusive temp file, then rename.
pub fn write_private_file(path: &Path, data: &[u8]) -> Result<()> {
    let parent = path.parent().filter(|p| !p.as_os_str().is_empty()).unwrap_or(Path::new("."));
    ensure_private_dir(parent)?;
    let name = path.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
    let (tmp_path, mut f) = loop {
        let candidate = parent.join(format!(".{name}.{}.tmp", tmp_suffix()));
        match fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .mode(FILE_MODE)
            .custom_flags(libc::O_NOFOLLOW)
            .open(&candidate)
        {
            Ok(f) => break (candidate, f),
            Err(e) if e.kind() == io::ErrorKind::AlreadyExists => continue,
            Err(e) => return Err(e.into()),
        }
    };
    let res = f
        .set_permissions(fs::Permissions::from_mode(FILE_MODE))
        .and_then(|_| f.write_all(data))
        .and_then(|_| f.sync_all());
    drop(f);
    if let Err(e) = res {
        let _ = fs::remove_file(&tmp_path);
        return Err(e.into());
    }
    fs::rename(&tmp_path, path)?;
    Ok(())
}

/// Validate and create every location.
pub fn prepare(locs: &Locations, forbidden_roots: &[PathBuf]) -> Result<Locations> {
    check_locations(locs, forbidden_roots)?;
    for d in [&locs.config, &locs.state, &locs.runtime] {
        ensure_private_dir(d)?;
    }
    Ok(locs.clone())
}

// --- descriptor-anchored access below one of Rubban's own folders (Codex G008-1, -2) ----------

/// Where `dir_at` starts: a validated folder path, or a descriptor of one (duplicated).
pub enum Root<'a> {
    Path(&'a Path),
    Fd(RawFd),
}

/// A descriptor of `root/parts…`, each step opened relative to the previous one without
/// following a link, and each step owned by us. With `create` missing steps are made 0700.
/// NotFound (an `Io` error, see `is_not_found`) when a step is missing.
pub fn dir_at(root: Root<'_>, parts: &[&str], create: bool) -> Result<OwnedFd> {
    let mut fd = match root {
        Root::Fd(raw) => {
            // SAFETY: duplicating a caller-owned open descriptor.
            let d = unsafe { libc::fcntl(raw, libc::F_DUPFD_CLOEXEC, 0) };
            if d < 0 {
                return Err(io::Error::last_os_error().into());
            }
            // SAFETY: d is a fresh descriptor owned here.
            unsafe { OwnedFd::from_raw_fd(d) }
        }
        Root::Path(p) => match open_raw(None, &cstr(p.as_os_str())?, DIR_FLAGS, 0) {
            Ok(fd) => fd,
            Err(e) if e.kind() == io::ErrorKind::NotFound => return Err(e.into()),
            Err(_) => return Err(LocationError::unsafe_("not_a_real_directory", p)),
        },
    };
    for part in parts {
        if part.is_empty() || *part == "." || *part == ".." || part.contains('/') {
            return Err(LocationError::unsafe_("not_a_real_directory", *part));
        }
        let c = cstr(OsStr::new(part))?;
        if create {
            // SAFETY: valid fd and C string.
            let rc = unsafe { libc::mkdirat(fd.as_raw_fd(), c.as_ptr(), DIR_MODE as libc::mode_t) };
            if rc != 0 {
                let e = io::Error::last_os_error();
                if e.kind() != io::ErrorKind::AlreadyExists {
                    return Err(e.into());
                }
            }
        }
        fd = match open_raw(Some(fd.as_raw_fd()), &c, DIR_FLAGS, 0) {
            Ok(n) => n,
            Err(e) if e.kind() == io::ErrorKind::NotFound => return Err(e.into()),
            Err(_) => return Err(LocationError::unsafe_("not_a_real_directory", *part)),
        };
        if fstat(fd.as_raw_fd())?.st_uid != uid() {
            return Err(LocationError::unsafe_("wrong_owner", *part));
        }
    }
    Ok(fd)
}

/// An owner-only file in the directory `dir_fd`, written aside and swapped in.
pub fn write_at(dir_fd: RawFd, name: &str, data: &[u8]) -> Result<()> {
    let tmp = format!(".{name}.{}.tmp", tmp_suffix());
    let ctmp = cstr(OsStr::new(&tmp))?;
    let cdst = cstr(OsStr::new(name))?;
    let fd = open_raw(
        Some(dir_fd),
        &ctmp,
        libc::O_WRONLY | libc::O_CREAT | libc::O_EXCL | libc::O_NOFOLLOW | libc::O_CLOEXEC,
        FILE_MODE,
    )?;
    let mut f = fs::File::from(fd);
    let res = f.write_all(data).and_then(|_| f.sync_all());
    drop(f);
    if let Err(e) = res {
        // SAFETY: valid fd and C string.
        unsafe { libc::unlinkat(dir_fd, ctmp.as_ptr(), 0) };
        return Err(e.into());
    }
    // SAFETY: valid fds and C strings.
    if unsafe { libc::renameat(dir_fd, ctmp.as_ptr(), dir_fd, cdst.as_ptr()) } != 0 {
        return Err(io::Error::last_os_error().into());
    }
    Ok(())
}

/// A regular file in `dir_fd`, never through a link: None when missing, at most `limit + 1`
/// bytes (the caller tells "too large" by the length).
pub fn read_at(dir_fd: RawFd, name: &str, limit: usize) -> Result<Option<Vec<u8>>> {
    let c = cstr(OsStr::new(name))?;
    let flags = libc::O_RDONLY | libc::O_NOFOLLOW | libc::O_NONBLOCK | libc::O_CLOEXEC;
    let fd = match open_raw(Some(dir_fd), &c, flags, 0) {
        Ok(fd) => fd,
        Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(None),
        Err(_) => return Err(LocationError::unsafe_("not_a_real_file", name)),
    };
    let st = fstat(fd.as_raw_fd())?;
    if st.st_mode as u32 & S_IFMT != libc::S_IFREG as u32 {
        return Err(LocationError::unsafe_("not_a_real_file", name));
    }
    let mut out = Vec::new();
    fs::File::from(fd).take(limit as u64 + 1).read_to_end(&mut out)?;
    Ok(Some(out))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn private_dir_and_file_modes() {
        let t = tempfile::tempdir().unwrap();
        fs::set_permissions(t.path(), fs::Permissions::from_mode(0o700)).unwrap();
        let d = t.path().join("a").join("b");
        ensure_private_dir(&d).unwrap();
        assert_eq!(fs::metadata(t.path().join("a")).unwrap().mode() & 0o777, 0o700);
        let f = d.join("x.toml");
        write_private_file(&f, b"hi").unwrap();
        assert_eq!(fs::metadata(&f).unwrap().mode() & 0o777, 0o600);
        // A loose existing folder is refused, never re-permissioned.
        let loose = t.path().join("loose");
        fs::create_dir(&loose).unwrap();
        fs::set_permissions(&loose, fs::Permissions::from_mode(0o755)).unwrap();
        assert_eq!(ensure_private_dir(&loose).unwrap_err().code(), Some("wrong_mode"));
        // dir_at never follows a link.
        std::os::unix::fs::symlink(&d, t.path().join("link")).unwrap();
        let err = dir_at(Root::Path(t.path()), &["link"], false).unwrap_err();
        assert_eq!(err.code(), Some("not_a_real_directory"));
        let fd = dir_at(Root::Path(t.path()), &["a", "b"], false).unwrap();
        write_at(fd.as_raw_fd(), "y", b"abc").unwrap();
        assert_eq!(read_at(fd.as_raw_fd(), "y", 10).unwrap().unwrap(), b"abc");
        assert_eq!(read_at(fd.as_raw_fd(), "nope", 10).unwrap(), None);
    }

    #[test]
    fn resolve_path_climbs_through_missing_steps_and_dangling_links() {
        let t = tempfile::tempdir().unwrap();
        let root = fs::canonicalize(t.path()).unwrap();
        let member = root.join("member");
        fs::create_dir(&member).unwrap();
        // `..` after a missing step still climbs: this lands inside the member folder.
        let sneaky = root.join("nope").join("..").join("member").join("state");
        assert_eq!(resolve_path(&sneaky), member.join("state"));
        assert!(is_within(&sneaky, &member));
        // A dangling link is followed to where it points.
        std::os::unix::fs::symlink(member.join("later"), root.join("alias")).unwrap();
        assert!(is_within(&root.join("alias"), &member));
        assert!(!is_within(&root.join("member-2").join("x"), &member));
        // The existing part takes its on-disk spelling where the volume ignores case.
        #[cfg(target_os = "macos")]
        if root.join("MEMBER").exists() {
            assert_eq!(resolve_path(&root.join("MEMBER").join("state")), member.join("state"));
        }
    }

    #[test]
    fn platform_defaults_match_platformdirs() {
        // Env mutation: everything that depends on it lives in this one test.
        // SAFETY: no other test in this crate reads these variables.
        unsafe {
            std::env::set_var("HOME", "/home/u");  // private-data: allow
            std::env::remove_var("XDG_CONFIG_HOME");
            std::env::set_var("XDG_STATE_HOME", "relative/ignored");
            std::env::remove_var("RUBBAN_CONFIG_DIR");
            std::env::remove_var("RUBBAN_STATE_DIR");
            std::env::set_var("RUBBAN_RUNTIME_DIR", "~/run");
        }
        let l = resolve();
        if cfg!(target_os = "macos") {
            assert_eq!(l.config, PathBuf::from("/home/u/Library/Application Support/rubban"));  // private-data: allow
            assert_eq!(l.state, l.config);
        } else {
            assert_eq!(l.config, PathBuf::from("/home/u/.config/rubban"));  // private-data: allow
            assert_eq!(l.state, PathBuf::from("/home/u/.local/state/rubban"));  // private-data: allow
        }
        assert_eq!(l.runtime, PathBuf::from("/home/u/run"));  // private-data: allow
        // SAFETY: as above.
        unsafe { std::env::set_var("XDG_CONFIG_HOME", " /x/cfg ") };
        assert_eq!(resolve().config, PathBuf::from("/x/cfg/rubban"));
    }
}
