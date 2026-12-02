//! Port of src/rubban/store/search.py: search over kept records and conversation titles
//! (research R9, FR-031).
//!
//! User text never reaches FTS5 syntax: every word becomes a quoted string, only the last one
//! may match as a prefix, and everything goes in as a bound parameter. Results are newest first
//! and paged with an opaque cursor.

use rusqlite::{Connection, types::Value as Sql};
use serde::Serialize;
use serde_json::{Value, json};

use super::db::{Result, StoreError, py};

pub const PAGE: i64 = 50;
/// Highlight markers handed to FTS5 snippet(): Unicode noncharacters.
const OPEN: char = '\u{FDD0}';
const CLOSE: char = '\u{FDD1}';
const SNIPPET_TOKENS: i64 = 24;

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct SearchHit {
    /// "message" | "title"
    pub kind: String,
    /// room_message.id, or the conversation id for a title
    pub ref_id: String,
    pub conversation_id: Option<String>,
    pub workspace: String,
    /// None for the lead
    pub member: Option<String>,
    /// "user" | "lead" | "agent"; None for a title
    pub author: Option<String>,
    pub created_at: String,
    pub snippet: String,
    /// Matched ranges in `snippet` as [start, end) code point offsets.
    pub highlights: Vec<(usize, usize)>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct SearchPage {
    pub hits: Vec<SearchHit>,
    pub next_cursor: Option<String>,
}

/// The FTS5 query for what a user typed, or None when it has nothing to search for.
pub fn fts_query(text: &str) -> Option<String> {
    let words: Vec<&str> =
        text.split_whitespace().filter(|w| w.chars().any(char::is_alphanumeric)).collect();
    if words.is_empty() {
        return None;
    }
    let quoted: Vec<String> = words.iter().map(|w| format!("\"{}\"", w.replace('"', "\"\""))).collect();
    Some(quoted.join(" ") + "*")
}

fn cursor(created_at: &str, rowid: i64) -> String {
    py::dumps_compact(&json!([created_at, rowid]))
}

fn parse_cursor(cursor: &str) -> Result<(String, i64)> {
    match serde_json::from_str::<Value>(cursor) {
        Ok(Value::Array(a)) if a.len() == 2 => match (&a[0], &a[1]) {
            (Value::String(at), Value::Number(n)) if n.is_i64() => Ok((at.clone(), n.as_i64().unwrap_or(0))),
            _ => Err(StoreError::BadCursor),
        },
        _ => Err(StoreError::BadCursor),
    }
}

/// Strip the markers from a snippet and return where they were.
fn highlights(marked: &str) -> (String, Vec<(usize, usize)>) {
    let mut out = String::new();
    let mut spans = Vec::new();
    let mut start: Option<usize> = None;
    let mut length = 0;
    for ch in marked.chars() {
        if ch == OPEN {
            start = Some(length);
        } else if ch == CLOSE {
            if let Some(s) = start.filter(|s| length > *s) {
                spans.push((s, length));
            }
            start = None;
        } else {
            out.push(ch);
            length += 1;
        }
    }
    (out, spans)
}

/// Filters for [`search`]; `Default` is "no filter", `limit` defaults to PAGE.
#[derive(Debug, Clone, Default)]
pub struct SearchQuery<'a> {
    pub member: Option<&'a str>,
    pub lead_only: bool,
    pub since: Option<&'a str>,
    pub until: Option<&'a str>,
    /// "me" | "agent"
    pub author: Option<&'a str>,
    pub user_id: Option<&'a str>,
    pub cursor: Option<&'a str>,
    pub limit: Option<i64>,
}

/// Messages and titles matching `text` in the given projects, newest first. `since` inclusive,
/// `until` exclusive; `author="me"` keeps `user_id`'s messages, `"agent"` session replies.
/// ValueError `bad_author` / `author_me_needs_user`; BadCursor for a foreign cursor.
pub fn search(conn: &Connection, text: &str, workspaces: &[String], q: &SearchQuery) -> Result<SearchPage> {
    if !matches!(q.author, None | Some("me") | Some("agent")) {
        return Err(StoreError::Value("bad_author".into()));
    }
    if q.author == Some("me") && q.user_id.is_none_or(str::is_empty) {
        return Err(StoreError::Value("author_me_needs_user".into()));
    }
    let Some(query) = fts_query(text) else { return Ok(SearchPage { hits: vec![], next_cursor: None }) };
    if workspaces.is_empty() {
        return Ok(SearchPage { hits: vec![], next_cursor: None });
    }
    let mut wh = vec![
        "record_fts MATCH ?".to_owned(),
        "d.workspace IN (SELECT value FROM json_each(?))".to_owned(),
    ];
    let mut args: Vec<Sql> = vec![Sql::Text(query), Sql::Text(py::dumps_strs(workspaces))];
    if q.lead_only {
        wh.push("d.member IS NULL".into());
    } else if let Some(m) = q.member {
        wh.push("d.member = ?".into());
        args.push(Sql::Text(m.into()));
    }
    if let Some(s) = q.since {
        wh.push("d.created_at >= ?".into());
        args.push(Sql::Text(s.into()));
    }
    if let Some(u) = q.until {
        wh.push("d.created_at < ?".into());
        args.push(Sql::Text(u.into()));
    }
    match q.author {
        Some("me") => {
            wh.push("d.kind = 'message' AND m.author = 'user' AND m.user_id = ?".into());
            args.push(Sql::Text(q.user_id.unwrap_or_default().into()));
        }
        Some("agent") => wh.push("d.kind = 'message' AND d.author IN ('agent', 'lead')".into()),
        _ => {}
    }
    if let Some(c) = q.cursor {
        let (at, rowid) = parse_cursor(c)?;
        wh.push("(d.created_at < ? OR (d.created_at = ? AND d.rowid < ?))".into());
        args.extend([Sql::Text(at.clone()), Sql::Text(at), Sql::Integer(rowid)]);
    }
    let limit = q.limit.unwrap_or(PAGE).clamp(1, PAGE);
    // Only the fixed fragments above are joined in; every value is a bound parameter.
    let sql = format!(
        "SELECT d.rowid AS rowid, d.kind, d.ref_id, d.conversation_id, d.workspace, d.member, \
         d.author, d.created_at, snippet(record_fts, 0, ?, ?, '…', ?) AS marked \
         FROM record_fts JOIN search_doc d ON d.rowid = record_fts.rowid \
         LEFT JOIN room_message m ON d.kind = 'message' AND m.id = d.ref_id \
         WHERE {} ORDER BY d.created_at DESC, d.rowid DESC LIMIT ?",
        wh.join(" AND ")
    );
    let mut all: Vec<Sql> =
        vec![Sql::Text(OPEN.to_string()), Sql::Text(CLOSE.to_string()), Sql::Integer(SNIPPET_TOKENS)];
    all.extend(args);
    all.push(Sql::Integer(limit + 1));
    let run = || -> rusqlite::Result<Vec<(i64, SearchHit)>> {
        let mut stmt = conn.prepare(&sql)?;
        let rows = stmt.query_map(rusqlite::params_from_iter(all.iter()), |r| {
            let marked: Option<String> = r.get("marked")?;
            let (snippet, spans) = highlights(marked.as_deref().unwrap_or(""));
            Ok((
                r.get::<_, i64>("rowid")?,
                SearchHit {
                    kind: r.get("kind")?,
                    ref_id: r.get("ref_id")?,
                    conversation_id: r.get("conversation_id")?,
                    workspace: r.get("workspace")?,
                    member: r.get("member")?,
                    author: r.get("author")?,
                    created_at: r.get("created_at")?,
                    snippet,
                    highlights: spans,
                },
            ))
        })?;
        rows.collect()
    };
    let mut rows = match run() {
        Ok(rows) => rows,
        // A quoted word the tokenizer reduces to nothing: no match, never an error page.
        Err(e) if e.to_string().to_lowercase().contains("fts5") => {
            return Ok(SearchPage { hits: vec![], next_cursor: None });
        }
        Err(e) => return Err(e.into()),
    };
    let more = rows.len() as i64 > limit;
    rows.truncate(limit as usize);
    let next_cursor = match rows.last() {
        Some((rowid, hit)) if more => Some(cursor(&hit.created_at, *rowid)),
        _ => None,
    };
    Ok(SearchPage { hits: rows.into_iter().map(|(_, h)| h).collect(), next_cursor })
}
