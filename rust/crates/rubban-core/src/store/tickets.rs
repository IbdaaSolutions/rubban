//! Port of src/rubban/store/tickets.py: ticket references, thread references and the title
//! marker (011 research R1, R5, R12). Pure functions: no database, no config.
//!
//! A ticket's reference is its project's prefix and number (`RB-1083`); a thread's is the
//! ticket's plus the thread's own suffix (`RB-1083-backend-2`), fixed at creation.

use std::sync::LazyLock;

use regex::Regex;

use super::db::py;

/// the lead in a roster
pub const LEAD_AGENT: &str = "";
/// the lead's name in a thread suffix (a member can never be called "lead")
pub const LEAD_THREAD: &str = "lead";
pub const TITLE_MAX: usize = 200;
/// proposals count after the starting thread's first, second and third reply
pub const TITLE_REPLIES: i64 = 3;

static REF: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"^(?:([A-Za-z]{1,6})-)?([0-9]{1,9})(?:-([a-z0-9][a-z0-9-]{0,40}))?$").expect("re")
});
static MARKER: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"^\[\[title:\s*(.+?)\s*\]\]$").expect("re"));

/// What a typed reference asks for. `prefix` None: a bare number, in the current project.
/// `thread` None: the ticket itself.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RefQuery {
    pub prefix: Option<String>,
    pub number: i64,
    pub thread: Option<String>,
}

pub fn format_ref(prefix: &str, number: i64) -> String {
    format!("{prefix}-{number}")
}

/// The fixed label of one conversation in a ticket: the bare reference for its first thread.
pub fn thread_id(prefix: &str, number: i64, thread_ref: &str) -> String {
    let r = format_ref(prefix, number);
    if thread_ref.is_empty() { r } else { format!("{r}-{thread_ref}") }
}

/// The session name a thread is launched with, its messaging address (research R4).
pub fn address(prefix: &str, number: i64, agent: &str, first: bool, worktree: Option<&str>) -> String {
    let mut name = format_ref(prefix, number);
    if !first {
        name = format!("{name}-{}", if agent.is_empty() { LEAD_THREAD } else { agent });
    }
    match worktree {
        None => name,
        Some(w) => format!("{name}-{w}"),
    }
}

/// `1083`, `rb-1083`, `RB-1083-backend`, `RB-1083-backend-2`; None for anything else. A thread
/// suffix needs a prefix (`1083-api` is not a reference).
pub fn parse_ref(text: &str) -> Option<RefQuery> {
    let m = REF.captures(text.trim())?;
    if m.get(3).is_some() && m.get(1).is_none() {
        return None;
    }
    Some(RefQuery {
        prefix: m.get(1).map(|p| p.as_str().to_uppercase()),
        number: m[2].parse().ok()?,
        thread: m.get(3).map(|t| t.as_str().to_owned()),
    })
}

/// The suffix of an agent's next thread in a ticket: `''` for the ticket's very first thread; a
/// member's first is its name, then `name-2`, `name-3`; the starting agent continues at `name-2`.
pub fn next_thread_ref<S: AsRef<str>>(existing: &[S], agent: &str, first_agent: &str) -> String {
    if existing.is_empty() {
        return String::new();
    }
    let has = |s: &str| existing.iter().any(|e| e.as_ref() == s);
    let name = if agent.is_empty() { LEAD_THREAD } else { agent };
    if agent != first_agent && !has(name) {
        return name.to_owned();
    }
    let mut n = 2;
    while has(&format!("{name}-{n}")) {
        n += 1;
    }
    format!("{name}-{n}")
}

/// A reply without a title proposal on its last non-empty line.
pub fn without_title_line(reply: &str) -> String {
    if title_marker(reply).is_none() {
        return reply.to_owned();
    }
    let lines = py::splitlines(reply.trim_end());
    let kept = &lines[..lines.len().saturating_sub(1)];
    kept.join("\n").trim_end().to_owned()
}

/// The title a reply proposes on its last non-empty line, exactly as written (FR-034). None when
/// there is none, or when it is over the limit or holds a control character.
pub fn title_marker(reply: &str) -> Option<String> {
    let last = py::splitlines(reply).into_iter().filter(|l| !l.trim().is_empty()).next_back()?;
    let m = MARKER.captures(last.trim())?;
    let title = m[1].to_owned();
    if title.trim().is_empty() || title.chars().count() > TITLE_MAX || title.chars().any(char::is_control) {
        return None;
    }
    Some(title)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn refs_and_threads() {
        assert_eq!(parse_ref("rb-12-api-2").unwrap().prefix.as_deref(), Some("RB"));
        assert!(parse_ref("12-api").is_none());
        assert_eq!(next_thread_ref::<&str>(&[], "api", ""), "");
        assert_eq!(next_thread_ref(&["", "api"], "api", ""), "api-2");
        assert_eq!(next_thread_ref(&[""], "", ""), "lead-2");
        assert_eq!(title_marker("hi\n[[title: Fix it ]]\n").as_deref(), Some("Fix it"));
    }
}
