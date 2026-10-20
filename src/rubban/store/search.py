"""Search over kept records and conversation titles (research R9, FR-031).

User text never reaches FTS5 syntax: every word becomes a quoted string, only the last one may
match as a prefix, and everything goes in as a bound parameter. Results are newest first and
paged with an opaque cursor.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass

PAGE = 50
# Highlight markers handed to FTS5 snippet(): Unicode noncharacters, which never belong in
# exchanged text, so they cannot be confused with what a user or a session wrote.
_OPEN, _CLOSE = "﷐", "﷑"
_SNIPPET_TOKENS = 24


class BadCursor(ValueError):
    """A cursor this module did not produce."""


@dataclass(frozen=True)
class SearchHit:
    kind: str  # "message" | "title"
    ref_id: str  # room_message.id, or the conversation id for a title
    conversation_id: str | None
    workspace: str
    member: str | None  # None for the lead
    author: str | None  # "user" | "lead" | "agent"; None for a title
    created_at: str
    snippet: str
    # Matched ranges in ``snippet`` as [start, end) code point offsets.
    highlights: tuple[tuple[int, int], ...]


@dataclass(frozen=True)
class SearchPage:
    hits: list[SearchHit]
    next_cursor: str | None


def fts_query(text: str) -> str | None:
    """The FTS5 query for what a user typed, or None when it has nothing to search for.

    Each whitespace-separated word becomes a string literal (inner quotes doubled), so operators
    (AND, OR, NOT, NEAR), column filters, ``*``, ``^`` and brackets are plain text. Words without
    a letter or digit carry no token and are dropped. The last word matches as a prefix."""
    words = [w for w in text.split() if any(ch.isalnum() for ch in w)]
    if not words:
        return None
    quoted = ['"' + w.replace('"', '""') + '"' for w in words]
    return " ".join(quoted) + "*"


def _cursor(created_at: str, rowid: int) -> str:
    return json.dumps([created_at, rowid], separators=(",", ":"))


def _parse_cursor(cursor: str) -> tuple[str, int]:
    try:
        value = json.loads(cursor)
    except ValueError as e:
        raise BadCursor("bad_cursor") from e
    match value:
        case [str() as created_at, int() as rowid] if not isinstance(rowid, bool):
            return created_at, rowid
        case _:
            raise BadCursor("bad_cursor")


def _highlights(marked: str) -> tuple[str, tuple[tuple[int, int], ...]]:
    """Strip the markers from a snippet and return where they were."""
    out: list[str] = []
    spans: list[tuple[int, int]] = []
    start: int | None = None
    length = 0
    for ch in marked:
        if ch == _OPEN:
            start = length
        elif ch == _CLOSE:
            if start is not None and length > start:
                spans.append((start, length))
            start = None
        else:
            out.append(ch)
            length += 1
    return "".join(out), tuple(spans)


def search(
    conn: sqlite3.Connection,
    text: str,
    *,
    workspaces: Sequence[str],
    member: str | None = None,
    lead_only: bool = False,
    since: str | None = None,
    until: str | None = None,
    author: str | None = None,
    user_id: str | None = None,
    cursor: str | None = None,
    limit: int = PAGE,
) -> SearchPage:
    """Messages and titles matching ``text`` in the given projects, newest first.

    ``workspaces`` is the list the caller may see (empty: nothing). ``member`` narrows to one
    member, ``lead_only`` to the lead. ``since`` (inclusive) and ``until`` (exclusive) bound
    ``created_at``. ``author="me"`` keeps the messages ``user_id`` wrote; ``author="agent"``
    keeps session replies (members' and the lead's). Raises BadCursor for a foreign cursor."""
    if author not in (None, "me", "agent"):
        raise ValueError("bad_author")
    if author == "me" and not user_id:
        raise ValueError("author_me_needs_user")
    query = fts_query(text)
    if query is None or not workspaces:
        return SearchPage([], None)
    where = [
        "record_fts MATCH ?",
        "d.workspace IN (SELECT value FROM json_each(?))",
    ]
    args: list[object] = [query, json.dumps(list(workspaces))]
    if lead_only:
        where.append("d.member IS NULL")
    elif member is not None:
        where.append("d.member = ?")
        args.append(member)
    if since is not None:
        where.append("d.created_at >= ?")
        args.append(since)
    if until is not None:
        where.append("d.created_at < ?")
        args.append(until)
    if author == "me":
        where.append("d.kind = 'message' AND m.author = 'user' AND m.user_id = ?")
        args.append(user_id)
    elif author == "agent":
        where.append("d.kind = 'message' AND d.author IN ('agent', 'lead')")
    if cursor is not None:
        at, rowid = _parse_cursor(cursor)
        where.append("(d.created_at < ? OR (d.created_at = ? AND d.rowid < ?))")
        args += [at, at, rowid]
    # Only the fixed fragments above are joined in; every value is a bound parameter.
    sql = (
        "SELECT d.rowid AS rowid, d.kind, d.ref_id, d.conversation_id, d.workspace, d.member,"  # noqa: S608
        " d.author, d.created_at, snippet(record_fts, 0, ?, ?, '…', ?) AS marked"
        " FROM record_fts JOIN search_doc d ON d.rowid = record_fts.rowid"
        " LEFT JOIN room_message m ON d.kind = 'message' AND m.id = d.ref_id"
        f" WHERE {' AND '.join(where)}"
        " ORDER BY d.created_at DESC, d.rowid DESC LIMIT ?"
    )
    try:
        rows = conn.execute(
            sql, [_OPEN, _CLOSE, _SNIPPET_TOKENS, *args, max(1, min(limit, PAGE)) + 1]
        ).fetchall()
    except sqlite3.OperationalError as e:
        # A quoted word that the tokenizer reduces to nothing: no match, never an error page.
        if "fts5" in str(e).lower():
            return SearchPage([], None)
        raise
    page = rows[: max(1, min(limit, PAGE))]
    hits: list[SearchHit] = []
    for r in page:
        snippet, spans = _highlights(r["marked"] or "")
        hits.append(
            SearchHit(
                kind=r["kind"],
                ref_id=r["ref_id"],
                conversation_id=r["conversation_id"],
                workspace=r["workspace"],
                member=r["member"],
                author=r["author"],
                created_at=r["created_at"],
                snippet=snippet,
                highlights=spans,
            )
        )
    more = len(rows) > len(page)
    last = page[-1] if page else None
    return SearchPage(hits, _cursor(last["created_at"], last["rowid"]) if more and last else None)
