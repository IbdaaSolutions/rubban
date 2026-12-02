//! owner: service-conversation agent
//!
//! 007 US1: the Files tool's versions, notes and marks (research W2, W3, W9.6 to W9.10). Port of
//! `service/workbench_files.py`.
//!
//! A version is a (modified time, size) a file had when a reply naming it was recorded or
//! served. Rubban never copies a file, so only the version that still matches it is `present`.
//! Notes are sent only when the owner presses Send, as one message through the guarded compose
//! path; the file name and each note are JSON string literals, so nothing in either can forge
//! another note line (W9.10).

use std::collections::HashMap;
use std::os::fd::AsRawFd;
use std::path::Path;
use std::sync::OnceLock;

use chrono::DateTime;
use regex::Regex;
use rubban_core::store::db::StoreError;
use rubban_core::store::repo::{self, FileMark, FileNote, FileVersion};
use rusqlite::Connection;
use serde_json::{Map, Value, json};

use crate::files::{self, FileRef, at};

pub const NOTE_MAX: usize = 1000;
pub const NOTE_BODY_MAX: usize = 16 * 1024;
pub const NOTE_KINDS: &[&str] = &["image", "video", "pdf", "text", "other"];
pub const MARKS: &[&str] = &["approved", "changes"];
pub const MAX_LISTED: usize = files::MAX_WALKS;
pub const INT_MAX: i64 = (1 << 31) - 1;

/// Display names by user id: (name, removed). `auth::display_names` builds it.
pub type Names = HashMap<String, (String, bool)>;

fn re(cell: &'static OnceLock<Regex>, pat: &str) -> &'static Regex {
    cell.get_or_init(|| Regex::new(pat).expect("valid regex"))
}

fn note_control() -> &'static Regex {
    static R: OnceLock<Regex> = OnceLock::new();
    re(&R, r"[\x00-\x08\x0b-\x1f\x7f-\x{9f}]")
}

fn extra_escapes() -> &'static Regex {
    static R: OnceLock<Regex> = OnceLock::new();
    re(&R, r"[\x7f-\x{9f}\x{2028}\x{2029}]")
}

fn token_re() -> &'static Regex {
    static R: OnceLock<Regex> = OnceLock::new();
    re(&R, r"^([0-9]{1,20})-([0-9]{1,20})$")
}

/// How the board names one version to the files route: `v=<mtime_ns>-<size>` (W9.8).
pub fn token(mtime_ns: i64, size: i64) -> String {
    format!("{mtime_ns}-{size}")
}

pub fn parse_token(raw: &str) -> Option<(i64, i64)> {
    let m = token_re().captures(raw)?;
    // A number too large for any real file is still a well-formed token: it names no version
    // (409 `stale_version`, as Python's unbounded ints), so it becomes one that matches nothing.
    match (m[1].parse(), m[2].parse()) {
        (Ok(mtime_ns), Ok(size)) => Some((mtime_ns, size)),
        _ => Some((i64::MIN, -1)),
    }
}

/// The opened file is still that version: checked on the descriptor that would be served.
pub fn matches(fd: &impl AsRawFd, want: (i64, i64)) -> bool {
    at::fstat(fd.as_raw_fd()).is_ok_and(|st| (at::mtime_ns(&st), st.st_size as i64) == want)
}

/// A version's modified time, UTC to the second (`2026-10-21T09:12:00Z`).
pub fn modified(mtime_ns: i64) -> String {
    DateTime::from_timestamp(mtime_ns.div_euclid(1_000_000_000), 0)
        .unwrap_or_default()
        .format("%Y-%m-%dT%H:%M:%SZ")
        .to_string()
}

/// A stable error code when `text` cannot be a note, else None.
pub fn note_problem(text: Option<&Value>) -> Option<&'static str> {
    let Some(Value::String(text)) = text else { return Some("bad_request") };
    if text.trim().is_empty() {
        return Some("empty_text");
    }
    if text.chars().count() > NOTE_MAX {
        return Some("note_too_long");
    }
    if note_control().is_match(text) {
        return Some("control_characters");
    }
    None
}

/// `text` as one JSON string literal, every control and line-break character escaped.
pub fn quoted(text: &str) -> String {
    let dumped = serde_json::to_string(text).unwrap_or_default();
    extra_escapes().replace_all(&dumped, |m: &regex::Captures| format!("\\u{:04x}", m[0].chars().next().map_or(0, |c| c as u32))).into_owned()
}

/// A video time as `m:ss` (`h:mm:ss` from an hour).
pub fn clock(t_ms: i64) -> String {
    let sec = t_ms / 1000;
    let (h, rest) = (sec / 3600, sec % 3600);
    let (m, s) = (rest / 60, rest % 60);
    if h > 0 { format!("{h}:{m:02}:{s:02}") } else { format!("{m}:{s:02}") }
}

fn pct(value: f64) -> String {
    format!("{}%", value.round_ties_even() as i64) // Python's round: half to even
}

pub fn note_line(i: usize, note: &FileNote) -> String {
    let mut place: Vec<String> = Vec::new();
    if let Some(t) = note.t_ms {
        place.push(format!("at {}", clock(t)));
    }
    if let Some(p) = note.page {
        place.push(format!("page {p}"));
    }
    if note.kind == "text" {
        place.push(format!("{} from the top", pct(note.y_pct)));
    } else if !(note.kind == "pdf" && note.page.is_some()) {
        place.push(format!("{} from the left", pct(note.x_pct)));
        place.push(format!("{} from the top", pct(note.y_pct)));
    }
    format!("{i}. {}: {}", place.join(", "), quoted(&note.text))
}

/// The one message a Send types (W9.10).
pub fn wire(rel: &str, n: usize, mtime_ns: i64, notes: &[FileNote]) -> String {
    let mut lines = vec![format!("Notes on file {} (version {n}, modified {}):", quoted(rel), modified(mtime_ns))];
    lines.extend(notes.iter().enumerate().map(|(i, x)| note_line(i + 1, x)));
    lines.join("\n")
}

/// How many of `notes`, in order, fit one message of `limit` characters.
pub fn fitting(rel: &str, n: usize, mtime_ns: i64, notes: &[FileNote], limit: usize) -> usize {
    let mut size = wire(rel, n, mtime_ns, &[]).chars().count();
    for (i, note) in notes.iter().enumerate() {
        size += 1 + note_line(i + 1, note).chars().count();
        if size > limit {
            return i;
        }
    }
    notes.len()
}

/// What is on disk now for one path.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Seen {
    pub mtime_ns: i64,
    pub size: i64,
    pub kind: &'static str,
}

/// Each path's current (modified time, size, kind), reached as 004 reaches it; None when it is
/// missing or may not be read. Filesystem only: run it on a worker.
pub fn stat_files(root: Option<&Path>, rels: &[String]) -> HashMap<String, Option<Seen>> {
    let mut out: HashMap<String, Option<Seen>> = rels.iter().map(|r| (r.clone(), None)).collect();
    let Some(root) = root else { return out };
    if rels.is_empty() {
        return out;
    }
    let Ok(top) = files::open_root(root) else { return out };
    for rel in rels {
        let Some(parts) = files::parts_of(root, rel) else { continue };
        let Ok(fd) = files::walk(&top, &parts, true) else { continue };
        if let Ok(st) = at::fstat(fd.as_raw_fd()) {
            let name = parts.last().map_or("", String::as_str);
            let (kind, _) = files::sniff(fd.as_raw_fd(), name, st.st_size as i64, files::DETECT_TEXT);
            out.insert(rel.clone(), Some(Seen { mtime_ns: at::mtime_ns(&st), size: st.st_size as i64, kind }));
        }
    }
    out
}

/// The files one reply names, with their versions (W9.7).
pub fn reply_files(root: Option<&Path>, text: &str) -> Vec<FileRef> {
    let Some(root) = root else { return Vec::new() };
    if text.is_empty() {
        return Vec::new();
    }
    let Ok(top) = files::open_root(root) else { return Vec::new() };
    files::references(text, root, &top, &mut files::Budget::default())
}

/// Record the version of every file the replies name (message id -> its files), in one
/// transaction, only while each reply is still there.
pub fn record_found<K: AsRef<str>, R: AsRef<[FileRef]>>(
    conn: &Connection,
    conversation_id: &str,
    found: impl IntoIterator<Item = (K, R)>,
) -> Result<(), StoreError> {
    let found: Vec<(K, R)> = found.into_iter().collect();
    if found.iter().all(|(_, r)| r.as_ref().is_empty()) {
        return Ok(());
    }
    repo::transaction(conn, || {
        for (message_id, refs) in &found {
            let refs = refs.as_ref();
            if !refs.is_empty() && !repo::conversation_has_message(conn, conversation_id, message_id.as_ref())? {
                continue;
            }
            for r in refs {
                repo::record_file_version(conn, conversation_id, &r.rel, r.mtime_ns, r.size, Some(message_id.as_ref()), None)?;
            }
        }
        Ok(())
    })
}

fn order(v: &FileVersion) -> (&str, &str) {
    (v.first_seen_at.as_str(), v.id.as_str())
}

/// Each version's display number and its path's count (W9.6: by order, never stored).
pub fn numbered(versions: &[FileVersion]) -> HashMap<String, (usize, usize)> {
    let mut by_rel: HashMap<&str, Vec<&FileVersion>> = HashMap::new();
    for v in versions {
        by_rel.entry(&v.rel).or_default().push(v);
    }
    let mut out = HashMap::new();
    for group in by_rel.values_mut() {
        group.sort_by(|a, b| order(a).cmp(&order(b)));
        let of = group.len();
        for (n, v) in group.iter().enumerate() {
            out.insert(v.id.clone(), (n + 1, of));
        }
    }
    out
}

/// Versions per path, newest first; paths by their newest version, newest first.
pub fn grouped(versions: &[FileVersion]) -> Vec<Vec<FileVersion>> {
    let mut keys: Vec<&str> = Vec::new();
    let mut by_rel: HashMap<&str, Vec<FileVersion>> = HashMap::new();
    for v in versions {
        if !by_rel.contains_key(v.rel.as_str()) {
            keys.push(&v.rel);
        }
        by_rel.entry(&v.rel).or_default().push(v.clone());
    }
    let mut groups: Vec<Vec<FileVersion>> = keys
        .into_iter()
        .map(|k| {
            let mut g = by_rel.remove(k).unwrap_or_default();
            g.sort_by(|a, b| order(b).cmp(&order(a)));
            g
        })
        .collect();
    groups.sort_by(|a, b| order(&b[0]).cmp(&order(&a[0])));
    groups
}

fn who(user_id: &str, viewer_id: &str, names: &Names) -> (Value, bool, bool) {
    match names.get(user_id) {
        Some((n, removed)) => (Value::String(n.clone()), *removed, user_id == viewer_id),
        None => (Value::Null, false, user_id == viewer_id),
    }
}

pub fn mark_json(m: Option<&FileMark>, viewer_id: &str, names: &Names) -> Value {
    let Some(m) = m else { return Value::Null };
    let (user, removed, mine) = who(&m.user_id, viewer_id, names);
    json!({"mark": m.mark, "user": user, "user_removed": removed, "mine": mine, "at": m.at})
}

/// The Files pane: one entry per path with its versions, newest first. Only the version the
/// file matches now is `present`; `current` is the newest seen.
pub fn files_json(
    groups: &[Vec<FileVersion>],
    seen: &HashMap<String, Option<Seen>>,
    marks: &HashMap<String, FileMark>,
    viewer_id: &str,
    names: &Names,
) -> Vec<Value> {
    groups
        .iter()
        .map(|group| {
            let rel = &group[0].rel;
            let now = seen.get(rel).copied().flatten();
            let of = group.len();
            let versions: Vec<Value> = group
                .iter()
                .enumerate()
                .map(|(i, v)| {
                    json!({
                        "id": v.id, "n": of - i, "of": of, "v": token(v.mtime_ns, v.size),
                        "mtime": modified(v.mtime_ns), "size": v.size, "current": i == 0,
                        "present": now.is_some_and(|n| (n.mtime_ns, n.size) == (v.mtime_ns, v.size)),
                        "seen_at": v.first_seen_at,
                        "mark": mark_json(marks.get(&v.id), viewer_id, names),
                    })
                })
                .collect();
            json!({
                "rel": rel, "name": rel.rsplit('/').next().unwrap_or(rel),
                "kind": now.map(|n| n.kind),
                "size": now.map_or(group[0].size, |n| n.size),
                "present": now.is_some(), "versions": versions,
            })
        })
        .collect()
}

pub fn note_json(n: &FileNote, viewer_id: &str, names: &Names) -> Value {
    let (user, removed, mine) = who(&n.author, viewer_id, names);
    json!({
        "id": n.id, "version_id": n.version_id, "rel": n.rel, "kind": n.kind,
        "x_pct": n.x_pct, "y_pct": n.y_pct, "t_ms": n.t_ms, "page": n.page, "text": n.text,
        "state": n.state, "author": user, "author_removed": removed,
        "mine": mine, "created_at": n.created_at, "sent_at": n.sent_at,
    })
}

/// A note's place from a request, or None when a value is not one. `partial`: only the keys
/// given. `x_pct`/`y_pct` come back as f64, `t_ms`/`page` as an optional integer.
pub fn position(body: &Map<String, Value>, partial: bool) -> Option<Map<String, Value>> {
    let mut out = Map::new();
    for key in ["x_pct", "y_pct"] {
        if !body.contains_key(key) && partial {
            continue;
        }
        let v = body.get(key).and_then(Value::as_f64).filter(|v| (0.0..=100.0).contains(v))?;
        out.insert(key.into(), json!(v));
    }
    for (key, low) in [("t_ms", 0i64), ("page", 1)] {
        if !body.contains_key(key) && partial {
            continue;
        }
        match body.get(key) {
            None | Some(Value::Null) => {
                out.insert(key.into(), Value::Null);
            }
            Some(v) => {
                let n = v.as_i64().filter(|n| (low..=INT_MAX).contains(n))?;
                out.insert(key.into(), json!(n));
            }
        }
    }
    Some(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn note_text_never_forges_a_line() {
        assert_eq!(quoted("a\nb\"\u{2028}\u{85}"), "\"a\\nb\\\"\\u2028\\u0085\"");
        assert_eq!(note_problem(Some(&json!("x\u{1b}"))), Some("control_characters"));
        assert_eq!(note_problem(Some(&json!(3))), Some("bad_request"));
        assert_eq!(pct(2.5), "2%");
        assert_eq!(clock(3_725_000), "1:02:05");
        let mut b = Map::new();
        b.insert("x_pct".into(), json!(true));
        assert!(position(&b, true).is_none());
    }
}
