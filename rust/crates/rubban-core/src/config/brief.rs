//! Port of src/rubban/config/brief.py: a project's brief, shared instructions and reference
//! documents (FR-050 to FR-053, R8).
//!
//! The editable brief lives in Rubban's config (`<config>/briefs/<ws>/instructions.md` and
//! `docs/`). Every change makes a new revision (a `brief_revision` row holding the hash of the
//! content manifest) and an immutable snapshot in state. Every file operation goes through
//! directory descriptors opened step by step without following a link (`paths::dir_at`). A
//! launch gets its own copy, written from verified bytes (Codex G008-5).

use std::collections::BTreeMap;
use std::ffi::{CString, OsStr};
use std::io;
use std::os::fd::{AsRawFd, OwnedFd, RawFd};
use std::os::unix::ffi::OsStrExt;
use std::path::PathBuf;
use std::sync::OnceLock;

use regex::Regex;
use rusqlite::Connection;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};

use crate::discovery::candidates::{list_dir, lstat_at};
use crate::launch::lock;
use crate::paths::{self, LocationError, Locations, Root};
use crate::store::repo;

pub const MAX_INSTRUCTIONS: usize = 16 * 1024;
pub const MAX_DOCS: usize = 50;
pub const MAX_DOCS_BYTES: usize = 10 * 1024 * 1024;
pub const INSTRUCTIONS: &str = "instructions.md";
pub const DOCS: &str = "docs";
pub const MANIFEST: &str = "manifest.json";
pub const LAUNCH: &str = "launch";

/// Every refusal code (the CLI's and the board's catalogue keys are these values).
pub const ERRORS: [&str; 8] =
    ["instructions_too_long", "bad_text", "bad_name", "too_many_docs", "docs_too_large", "symlink", "unknown_doc", "stale_revision"];

/// A refused brief change; `code` is a stable, language-neutral catalogue suffix.
#[derive(Debug, Clone, thiserror::Error)]
#[error("{code}")]
pub struct BriefError {
    pub code: String,
    pub params: Vec<(String, Value)>,
}

impl BriefError {
    fn new(code: &str) -> Self {
        BriefError { code: code.into(), params: vec![] }
    }
    fn with(code: &str, key: &str, v: Value) -> Self {
        BriefError { code: code.into(), params: vec![(key.into(), v)] }
    }
}

/// A brief refusal, or what Python lets through as another exception.
#[derive(Debug, thiserror::Error)]
pub enum Error {
    #[error(transparent)]
    Brief(#[from] BriefError),
    #[error(transparent)]
    Store(#[from] repo::StoreError),
    #[error(transparent)]
    Location(#[from] LocationError),
    #[error(transparent)]
    Lock(#[from] lock::LockError),
    #[error(transparent)]
    Io(#[from] io::Error),
}

type R<T> = Result<T, Error>;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Doc {
    pub name: String,
    pub size: usize,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Brief {
    /// None until the first save.
    pub revision: Option<i64>,
    pub instructions: String,
    pub docs: Vec<Doc>,
    pub updated_at: Option<String>,
    /// User id; None for the CLI or a change found on disk.
    pub updated_by: Option<String>,
}

/// What one launch is given: the revision and its verified content.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Given {
    pub revision: i64,
    pub instructions: Vec<u8>,
    pub docs: BTreeMap<String, Vec<u8>>,
}

/// Where one launch's own copy is (None when empty).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Delivered {
    pub revision: i64,
    pub instructions: Option<PathBuf>,
    pub docs: Option<PathBuf>,
    /// The instructions, for the lead's own folder (imported, never re-read).
    pub text: Vec<u8>,
}

pub fn valid_name(name: &str) -> bool {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r"^[A-Za-z0-9._-]{1,100}$").unwrap()).is_match(name) && name != "." && name != ".."
}

/// `paths::dir_at`, a missing folder as None and any link or foreign folder as `symlink`.
fn at(root: Root<'_>, parts: &[&str], create: bool) -> R<Option<OwnedFd>> {
    match paths::dir_at(root, parts, create) {
        Ok(fd) => Ok(Some(fd)),
        Err(e) if e.is_not_found() => Ok(None),
        Err(LocationError::Unsafe(u)) => {
            let name = u.path.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
            Err(BriefError::with("symlink", "name", json!(name)).into())
        }
        Err(e) => Err(e.into()),
    }
}

fn read(dir_fd: RawFd, name: &str, limit: usize, too_large: &str) -> R<Vec<u8>> {
    let data = match paths::read_at(dir_fd, name, limit) {
        Ok(d) => d,
        Err(LocationError::Unsafe(_)) => return Err(BriefError::with("symlink", "name", json!(name)).into()),
        Err(e) => return Err(e.into()),
    };
    match data {
        None => Ok(vec![]),
        Some(d) if d.len() > limit => Err(BriefError::with(too_large, "name", json!(name)).into()),
        Some(d) => Ok(d),
    }
}

fn listdir(fd: RawFd) -> io::Result<Vec<String>> {
    Ok(list_dir(fd)?.into_iter().map(|(n, _)| n).collect())
}

/// (instructions, {doc name: bytes}) of a brief folder, every limit checked.
fn content(folder_fd: Option<RawFd>) -> R<(Vec<u8>, BTreeMap<String, Vec<u8>>)> {
    let Some(fd) = folder_fd else { return Ok((vec![], BTreeMap::new())) };
    let text = read(fd, INSTRUCTIONS, MAX_INSTRUCTIONS, "instructions_too_long")?;
    let mut docs = BTreeMap::new();
    if let Some(docs_fd) = at(Root::Fd(fd), &[DOCS], false)? {
        let mut names = listdir(docs_fd.as_raw_fd())?;
        names.sort();
        if names.len() > MAX_DOCS {
            return Err(BriefError::new("too_many_docs").into());
        }
        for name in names {
            if !valid_name(&name) {
                return Err(BriefError::with("bad_name", "name", json!(name)).into());
            }
            let data = read(docs_fd.as_raw_fd(), &name, MAX_DOCS_BYTES, "docs_too_large")?;
            docs.insert(name, data);
        }
    }
    if docs.values().map(Vec::len).sum::<usize>() > MAX_DOCS_BYTES {
        return Err(BriefError::new("docs_too_large").into());
    }
    Ok((text, docs))
}

fn sha_hex(data: &[u8]) -> String {
    hex::encode(Sha256::digest(data))
}

fn manifest(text: &[u8], docs: &BTreeMap<String, Vec<u8>>) -> Value {
    let entry = |d: &[u8]| json!({"sha256": sha_hex(d), "size": d.len()});
    json!({
        "instructions": if text.is_empty() { Value::Null } else { entry(text) },
        "docs": docs.iter().map(|(n, d)| {
            let mut e = entry(d);
            e["name"] = json!(n);
            e
        }).collect::<Vec<_>>(),
    })
}

/// Python's `json.dumps(v, sort_keys=True, separators=(",", ":"))` (ASCII-escaped), written out
/// here so the digest never depends on serde_json's map order.
pub fn canonical_json(v: &Value) -> String {
    fn esc(s: &str, out: &mut String) {
        out.push('"');
        for c in s.chars() {
            match c {
                '"' => out.push_str("\\\""),
                '\\' => out.push_str("\\\\"),
                '\n' => out.push_str("\\n"),
                '\r' => out.push_str("\\r"),
                '\t' => out.push_str("\\t"),
                '\u{08}' => out.push_str("\\b"),
                '\u{0c}' => out.push_str("\\f"),
                c if (c as u32) < 0x20 || (c as u32) > 0x7e => {
                    let mut buf = [0u16; 2];
                    for u in c.encode_utf16(&mut buf) {
                        out.push_str(&format!("\\u{:04x}", u));
                    }
                }
                c => out.push(c),
            }
        }
        out.push('"');
    }
    fn go(v: &Value, out: &mut String) {
        match v {
            Value::Null => out.push_str("null"),
            Value::Bool(b) => out.push_str(if *b { "true" } else { "false" }),
            Value::Number(n) => out.push_str(&n.to_string()),
            Value::String(s) => esc(s, out),
            Value::Array(a) => {
                out.push('[');
                for (i, x) in a.iter().enumerate() {
                    if i > 0 {
                        out.push(',');
                    }
                    go(x, out);
                }
                out.push(']');
            }
            Value::Object(m) => {
                let mut keys: Vec<&String> = m.keys().collect();
                keys.sort();
                out.push('{');
                for (i, k) in keys.into_iter().enumerate() {
                    if i > 0 {
                        out.push(',');
                    }
                    esc(k, out);
                    out.push(':');
                    go(&m[k], out);
                }
                out.push('}');
            }
        }
    }
    let mut out = String::new();
    go(v, &mut out);
    out
}

fn digest(manifest: &Value) -> String {
    sha_hex(canonical_json(manifest).as_bytes())
}

fn source(locs: &Locations, workspace: &str, create: bool) -> R<Option<OwnedFd>> {
    at(Root::Path(&locs.config), &["briefs", workspace], create)
}

fn raw(fd: &Option<OwnedFd>) -> Option<RawFd> {
    fd.as_ref().map(AsRawFd::as_raw_fd)
}

/// The editable brief and its latest revision, read together under the project's config lock.
pub fn read_brief(locs: &Locations, conn: &Connection, workspace: &str) -> R<Brief> {
    let _l = lock::config(locs, workspace)?;
    let fd = source(locs, workspace, false)?;
    let (text, docs) = content(raw(&fd))?;
    let rev = repo::latest_brief_revision(conn, workspace)?;
    Ok(Brief {
        revision: rev.as_ref().map(|r| r.revision),
        instructions: String::from_utf8_lossy(&text).into_owned(),
        docs: docs.iter().map(|(n, d)| Doc { name: n.clone(), size: d.len() }).collect(),
        updated_at: rev.as_ref().map(|r| r.created_at.clone()),
        updated_by: rev.and_then(|r| r.user_id),
    })
}

// --- changing ----------------------------------------------------------------------------------

fn check_base(conn: &Connection, workspace: &str, base: Option<i64>) -> R<()> {
    let current = repo::current_brief_revision(conn, workspace)?;
    if current != base {
        return Err(BriefError::with("stale_revision", "revision", json!(current)).into());
    }
    Ok(())
}

/// Replace the instructions; a concurrent change refuses with `stale_revision`.
pub fn save_instructions(
    locs: &Locations,
    conn: &Connection,
    workspace: &str,
    text: &str,
    base_revision: Option<i64>,
    user_id: Option<&str>,
) -> R<i64> {
    let data = text.as_bytes();
    if data.len() > MAX_INSTRUCTIONS {
        return Err(BriefError::with("instructions_too_long", "max", json!(MAX_INSTRUCTIONS)).into());
    }
    if text.contains('\0') {
        return Err(BriefError::new("bad_text").into());
    }
    let _l = lock::config(locs, workspace)?;
    let fd = source(locs, workspace, true)?.ok_or_else(|| io::Error::from(io::ErrorKind::NotFound))?;
    check_base(conn, workspace, base_revision)?;
    content(Some(fd.as_raw_fd()))?; // never write into a brief folder that is not sound
    paths::write_at(fd.as_raw_fd(), INSTRUCTIONS, data)?;
    revise(locs, conn, workspace, fd.as_raw_fd(), user_id)
}

/// Add or replace one reference document; only the bytes are kept.
pub fn add_doc(locs: &Locations, conn: &Connection, workspace: &str, name: &str, data: &[u8], user_id: Option<&str>) -> R<i64> {
    if !valid_name(name) {
        return Err(BriefError::with("bad_name", "name", json!(name)).into());
    }
    if data.len() > MAX_DOCS_BYTES {
        return Err(BriefError::new("docs_too_large").into());
    }
    let _l = lock::config(locs, workspace)?;
    let fd = source(locs, workspace, true)?.ok_or_else(|| io::Error::from(io::ErrorKind::NotFound))?;
    let (_text, mut docs) = content(Some(fd.as_raw_fd()))?;
    docs.insert(name.into(), data.to_vec());
    if docs.len() > MAX_DOCS {
        return Err(BriefError::new("too_many_docs").into());
    }
    if docs.values().map(Vec::len).sum::<usize>() > MAX_DOCS_BYTES {
        return Err(BriefError::new("docs_too_large").into());
    }
    let docs_fd = at(Root::Fd(fd.as_raw_fd()), &[DOCS], true)?.ok_or_else(|| io::Error::from(io::ErrorKind::NotFound))?;
    paths::write_at(docs_fd.as_raw_fd(), name, data)?;
    revise(locs, conn, workspace, fd.as_raw_fd(), user_id)
}

fn cname(name: &str) -> io::Result<CString> {
    CString::new(OsStr::new(name).as_bytes()).map_err(|_| io::Error::from(io::ErrorKind::InvalidInput))
}

fn unlink_at(fd: RawFd, name: &str, dir: bool) -> io::Result<()> {
    let c = cname(name)?;
    // SAFETY: valid fd and C string.
    if unsafe { libc::unlinkat(fd, c.as_ptr(), if dir { libc::AT_REMOVEDIR } else { 0 }) } != 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(())
}

const S_IFMT: u32 = libc::S_IFMT as u32;

/// Remove one document, through the checked docs folder (Codex G008-1).
pub fn remove_doc(locs: &Locations, conn: &Connection, workspace: &str, name: &str, user_id: Option<&str>) -> R<i64> {
    if !valid_name(name) {
        return Err(BriefError::with("bad_name", "name", json!(name)).into());
    }
    let unknown = || BriefError::with("unknown_doc", "name", json!(name));
    let _l = lock::config(locs, workspace)?;
    let fd = source(locs, workspace, false)?.ok_or_else(unknown)?;
    let docs_fd = at(Root::Fd(fd.as_raw_fd()), &[DOCS], false)?.ok_or_else(unknown)?;
    let mode = match lstat_at(docs_fd.as_raw_fd(), name) {
        Ok(m) => m,
        Err(e) if e.kind() == io::ErrorKind::NotFound => return Err(unknown().into()),
        Err(e) => return Err(e.into()),
    };
    if mode & S_IFMT != libc::S_IFREG as u32 {
        return Err(unknown().into());
    }
    unlink_at(docs_fd.as_raw_fd(), name, false)?;
    drop(docs_fd);
    revise(locs, conn, workspace, fd.as_raw_fd(), user_id)
}

/// A new revision of what the editable brief holds now, and its snapshot.
fn revise(locs: &Locations, conn: &Connection, workspace: &str, source_fd: RawFd, user_id: Option<&str>) -> R<i64> {
    let (text, docs) = content(Some(source_fd))?;
    let rev = repo::add_brief_revision(conn, workspace, &digest(&manifest(&text, &docs)), user_id, None)?;
    write_snapshot(locs, workspace, &rev.to_string(), &text, &docs, Some(rev), &[])?;
    Ok(rev)
}

// --- snapshots and launch copies ---------------------------------------------------------------

pub fn snapshot_dir(locs: &Locations, workspace: &str, revision: i64) -> PathBuf {
    locs.brief_snapshots(workspace).join(revision.to_string())
}

/// Build a folder aside, then move it into place: nobody sees half of one.
fn write_snapshot(
    locs: &Locations,
    workspace: &str,
    name: &str,
    text: &[u8],
    docs: &BTreeMap<String, Vec<u8>>,
    manifest_revision: Option<i64>,
    under: &[&str],
) -> R<PathBuf> {
    let mut parts = vec!["briefs", workspace];
    parts.extend_from_slice(under);
    let parent = at(Root::Path(&locs.state), &parts, true)?.ok_or_else(|| io::Error::from(io::ErrorKind::NotFound))?;
    let pfd = parent.as_raw_fd();
    let tmp = format!(".{name}.{}", hex::encode(rand::random::<[u8; 6]>()));
    let ctmp = cname(&tmp)?;
    // SAFETY: valid fd and C string.
    if unsafe { libc::mkdirat(pfd, ctmp.as_ptr(), paths::DIR_MODE as libc::mode_t) } != 0 {
        return Err(io::Error::last_os_error().into());
    }
    let build = || -> R<()> {
        {
            let fd = at(Root::Fd(pfd), &[&tmp], false)?.ok_or_else(|| io::Error::from(io::ErrorKind::NotFound))?;
            if !text.is_empty() {
                paths::write_at(fd.as_raw_fd(), INSTRUCTIONS, text)?;
            }
            if !docs.is_empty() {
                let docs_fd = at(Root::Fd(fd.as_raw_fd()), &[DOCS], true)?.ok_or_else(|| io::Error::from(io::ErrorKind::NotFound))?;
                for (doc, data) in docs {
                    paths::write_at(docs_fd.as_raw_fd(), doc, data)?;
                }
            }
            if let Some(rev) = manifest_revision {
                let mut m = manifest(text, docs);
                m["revision"] = json!(rev);
                let pretty = serde_json::to_string_pretty(&m).unwrap_or_default();
                paths::write_at(fd.as_raw_fd(), MANIFEST, pretty.as_bytes())?;
            }
        }
        match remove_at(pfd, name) {
            Ok(()) => {}
            Err(e) if e.kind() == io::ErrorKind::NotFound => {}
            Err(e) => return Err(e.into()),
        }
        let cdst = cname(name)?;
        // SAFETY: valid fds and C strings.
        if unsafe { libc::renameat(pfd, ctmp.as_ptr(), pfd, cdst.as_ptr()) } != 0 {
            return Err(io::Error::last_os_error().into());
        }
        Ok(())
    };
    if let Err(e) = build() {
        let _ = remove_at(pfd, &tmp);
        return Err(e);
    }
    let mut out = locs.brief_snapshots(workspace);
    out.extend(under);
    Ok(out.join(name))
}

/// Remove `name` in `parent` (a whole folder, never following a link inside).
fn remove_at(parent: RawFd, name: &str) -> io::Result<()> {
    let mode = lstat_at(parent, name)?;
    if mode & S_IFMT != libc::S_IFDIR as u32 {
        return unlink_at(parent, name, false);
    }
    {
        let fd = paths::dir_at(Root::Fd(parent), &[name], false).map_err(|e| match e {
            LocationError::Io(io) => io,
            other => io::Error::other(other.to_string()),
        })?;
        for (child, _) in list_dir(fd.as_raw_fd())? {
            remove_at(fd.as_raw_fd(), &child)?;
        }
    }
    unlink_at(parent, name, true)
}

/// Exactly the revision's content: same hash, no extra or linked files (F10).
fn snapshot_intact(locs: &Locations, workspace: &str, rev: &repo::BriefRevision) -> bool {
    let check = || -> R<bool> {
        let Some(fd) = at(Root::Path(&locs.state), &["briefs", workspace, &rev.revision.to_string()], false)? else {
            return Ok(false);
        };
        if listdir(fd.as_raw_fd())?.iter().any(|n| ![INSTRUCTIONS, DOCS, MANIFEST].contains(&n.as_str())) {
            return Ok(false);
        }
        let (text, docs) = content(Some(fd.as_raw_fd()))?;
        let raw = read(fd.as_raw_fd(), MANIFEST, MAX_INSTRUCTIONS * 4, "bad")?;
        let written: Value = if raw.is_empty() { Value::Null } else { serde_json::from_slice(&raw).map_err(io::Error::other)? };
        let mut m = manifest(&text, &docs);
        let ok_digest = digest(&m) == rev.sha256;
        m["revision"] = json!(rev.revision);
        Ok(ok_digest && written == m)
    };
    check().unwrap_or(false)
}

/// The brief one launch is given, as verified bytes: an edit made on disk becomes a new revision
/// first, and a snapshot a session changed is rebuilt. None when there is none.
pub fn for_launch(locs: &Locations, conn: &Connection, workspace: &str) -> R<Option<Given>> {
    let (text, docs, rev) = {
        let _l = lock::config(locs, workspace)?;
        let fd = source(locs, workspace, false)?;
        let (text, docs) = content(raw(&fd))?;
        let rev = repo::latest_brief_revision(conn, workspace)?;
        if text.is_empty() && docs.is_empty() && rev.is_none() {
            return Ok(None);
        }
        if let Some(f) = &fd
            && rev.as_ref().is_none_or(|r| r.sha256 != digest(&manifest(&text, &docs)))
        {
            revise(locs, conn, workspace, f.as_raw_fd(), None)?; // changed outside Rubban
        }
        let Some(rev) = repo::latest_brief_revision(conn, workspace)? else { return Ok(None) };
        if !snapshot_intact(locs, workspace, &rev) {
            write_snapshot(locs, workspace, &rev.revision.to_string(), &text, &docs, Some(rev.revision), &[])?;
        }
        (text, docs, rev)
    };
    if text.is_empty() && docs.is_empty() {
        return Ok(None); // an emptied brief gives nothing
    }
    Ok(Some(Given { revision: rev.revision, instructions: text, docs }))
}

/// Write this launch's own copy from the verified bytes; any failure errs (the launch is then
/// refused as `brief_invalid`).
pub fn deliver(locs: &Locations, workspace: &str, launch_id: &str, given: &Given) -> R<Delivered> {
    if !valid_name(launch_id) {
        return Err(BriefError::with("bad_name", "name", json!(launch_id)).into());
    }
    let folder = write_snapshot(locs, workspace, launch_id, &given.instructions, &given.docs, None, &[LAUNCH])?;
    Ok(Delivered {
        revision: given.revision,
        instructions: (!given.instructions.is_empty()).then(|| folder.join(INSTRUCTIONS)),
        docs: (!given.docs.is_empty()).then(|| folder.join(DOCS)),
        text: given.instructions.clone(),
    })
}

/// Remove the copies of launches that ended (or that no record knows).
pub fn sweep_launch_copies(locs: &Locations, conn: &Connection) -> R<usize> {
    let mut removed = 0;
    let Some(briefs) = at(Root::Path(&locs.state), &["briefs"], false)? else { return Ok(0) };
    for workspace in listdir(briefs.as_raw_fd())? {
        if !valid_name(&workspace) {
            continue;
        }
        let fd = match at(Root::Fd(briefs.as_raw_fd()), &[&workspace, LAUNCH], false) {
            Ok(Some(fd)) => fd,
            Ok(None) | Err(Error::Brief(_)) => continue,
            Err(e) => return Err(e),
        };
        for name in listdir(fd.as_raw_fd())? {
            let launch = repo::get_launch(conn, &name)?;
            let gone = launch.as_ref().is_none_or(|l| l.ended_at.is_some());
            if (gone || repo::exited(conn, &name)?) && remove_at(fd.as_raw_fd(), &name).is_ok() {
                removed += 1;
            }
        }
    }
    Ok(removed)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn digest_matches_python_canonical_form() {
        // json.dumps({"docs": [], "instructions": {"sha256": "ab", "size": 2}}, sort_keys=True,
        // separators=(",", ":")) as Python writes it.
        let m = json!({"instructions": {"size": 2, "sha256": "ab"}, "docs": []});
        assert_eq!(canonical_json(&m), r#"{"docs":[],"instructions":{"sha256":"ab","size":2}}"#);
        assert_eq!(canonical_json(&json!("\u{e9}")), "\"\\u00e9\"");
        assert!(valid_name("notes.md") && !valid_name("..") && !valid_name("a/b"));
    }
}
