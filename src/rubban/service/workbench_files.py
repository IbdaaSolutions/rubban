"""007 US1: the Files tool's versions, notes and marks (research W2, W3, W9.6 to W9.10).

A version is a (modified time, size) a file had when a reply naming it was recorded or served
(W9.7). Rubban never copies a file, so only the version that still matches it is ``present``;
older ones are listed, never shown from a copy (Principle V). Files are reached only through
004's walk from the conversation's own folder (``files``): nothing is written under a member
(Principle II).

Notes are sent only when the owner presses Send, as one message through the guarded compose
path. The message's wording is fixed English for the agent, like Retry's text; the file name
and each note are JSON string literals, so a line break, a quote or an escape character in
either can never forge another note line (W9.10). The owner's note text is kept as typed.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from rubban.service import auth, files
from rubban.store import repo

NOTE_MAX: Final = 1000  # characters of one note (data-model file_note.text)
NOTE_BODY_MAX: Final = 16 * 1024  # a note request, as JSON
NOTE_KINDS: Final = frozenset({"image", "video", "pdf", "text", "other"})
MARKS: Final = frozenset({"approved", "changes"})
MAX_LISTED: Final = files.MAX_WALKS  # paths listed (and walked) per Files request
# Tab and newline are allowed in a note (JSON escapes them on the wire); no other control.
_NOTE_CONTROL: Final = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
# What JSON leaves unescaped but a terminal or an input box may take as a control or a break.
_EXTRA_ESCAPES: Final = re.compile(r"[\x7f-\x9f\u2028\u2029]")
_TOKEN: Final = re.compile(r"(\d{1,20})-(\d{1,20})")
INT_MAX: Final = 2**31 - 1  # the largest video time (ms) or page a note may name


# --- version tokens -----------------------------------------------------------------------------


def token(mtime_ns: int, size: int) -> str:
    """How the board names one version to the files route: ``v=<mtime_ns>-<size>`` (W9.8)."""
    return f"{mtime_ns}-{size}"


def parse_token(raw: str) -> tuple[int, int] | None:
    m = _TOKEN.fullmatch(raw)
    return (int(m.group(1)), int(m.group(2))) if m else None


def matches(fd: int, want: tuple[int, int]) -> bool:
    """The opened file is still that version: checked on the descriptor that would be served."""
    st = os.fstat(fd)
    return (st.st_mtime_ns, st.st_size) == want


def modified(mtime_ns: int) -> str:
    """A version's modified time, UTC to the second (``2026-10-21T09:12:00Z``)."""
    at = datetime.fromtimestamp(mtime_ns // 1_000_000_000, UTC)
    return at.strftime("%Y-%m-%dT%H:%M:%SZ")


# --- notes ----------------------------------------------------------------------------------


def note_problem(text: object) -> str | None:
    """A stable error code when ``text`` cannot be a note, else None."""
    if not isinstance(text, str):
        return "bad_request"
    if not text.strip():
        return "empty_text"
    if len(text) > NOTE_MAX:
        return "note_too_long"
    if _NOTE_CONTROL.search(text):
        return "control_characters"
    return None


def quoted(text: str) -> str:
    """``text`` as one JSON string literal, every control and line-break character escaped."""
    return _EXTRA_ESCAPES.sub(
        lambda m: f"\\u{ord(m.group()):04x}", json.dumps(text, ensure_ascii=False)
    )


def clock(t_ms: int) -> str:
    """A video time as ``m:ss`` (``h:mm:ss`` from an hour)."""
    sec = t_ms // 1000
    h, rest = divmod(sec, 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _pct(value: float) -> str:
    return f"{round(value)}%"


def note_line(i: int, note: repo.FileNote) -> str:
    where: list[str] = []
    if note.t_ms is not None:
        where.append(f"at {clock(note.t_ms)}")
    if note.page is not None:
        where.append(f"page {note.page}")
    # A PDF page note is a note on the page, listed in the pane: it has no position (W9.13).
    # A text note is on a line: how far down it is, never a position across.
    if note.kind == "text":
        where.append(f"{_pct(note.y_pct)} from the top")
    elif not (note.kind == "pdf" and note.page is not None):
        where += [f"{_pct(note.x_pct)} from the left", f"{_pct(note.y_pct)} from the top"]
    return f"{i}. {', '.join(where)}: {quoted(note.text)}"


def wire(rel: str, n: int, mtime_ns: int, notes: Sequence[repo.FileNote]) -> str:
    """The one message a Send types (W9.10)."""
    head = f"Notes on file {quoted(rel)} (version {n}, modified {modified(mtime_ns)}):"
    return "\n".join([head, *(note_line(i, x) for i, x in enumerate(notes, 1))])


def fitting(rel: str, n: int, mtime_ns: int, notes: Sequence[repo.FileNote], limit: int) -> int:
    """How many of ``notes``, in order, fit one message of ``limit`` characters."""
    size = len(wire(rel, n, mtime_ns, []))
    for i, note in enumerate(notes, 1):
        size += 1 + len(note_line(i, note))
        if size > limit:
            return i - 1
    return len(notes)


# --- what is on disk now (filesystem only: runs on a worker thread) ---------------------------


@dataclass(frozen=True)
class Seen:
    mtime_ns: int
    size: int
    kind: files.Kind


def stat_files(root: Path | None, rels: Sequence[str]) -> dict[str, Seen | None]:
    """Each path's current (modified time, size, kind), reached as 004 reaches it (one walk
    from the conversation's folder, no link, no hidden or credential name); None when it is
    missing or may not be read."""
    out: dict[str, Seen | None] = dict.fromkeys(rels)
    if root is None or not rels:
        return out
    try:
        top = files.open_root(root)
    except OSError, files.NotFoundError:
        return out
    with top:
        for rel in rels:
            parts = files.parts_of(root, rel)
            if parts is None:
                continue
            try:
                fd = files.walk(top, parts)
            except OSError, files.NotFoundError:
                continue
            try:
                st = os.fstat(fd)
                kind, _media = files.sniff(fd, parts[-1], st.st_size, files.DETECT_TEXT)
                out[rel] = Seen(st.st_mtime_ns, st.st_size, kind)
            finally:
                os.close(fd)
    return out


def reply_files(root: Path | None, text: str) -> list[files.FileRef]:
    """The files one reply names, with their versions (W9.7): at most MAX_CANDIDATES walks."""
    if root is None or not text:
        return []
    try:
        top = files.open_root(root)
    except OSError, files.NotFoundError:
        return []
    with top:
        return files.references(text, root, top, files.Budget())


# --- the record ---------------------------------------------------------------------------------


def record_found(
    conn: sqlite3.Connection,
    conversation_id: str,
    found: Mapping[str, Sequence[files.FileRef]],
) -> None:
    """Record the version of every file the replies name (message id -> its files), in one
    transaction: a page of replies is one write, not one per file."""
    if not any(found.values()):
        return
    with repo.transaction(conn):
        for message_id, refs in found.items():
            # Only while the reply is still there, checked inside this transaction: a Clear
            # (or retention) that took it while its files were walked leaves nothing behind.
            if refs and not repo.conversation_has_message(conn, conversation_id, message_id):
                continue
            for ref in refs:
                repo.record_file_version(conn, conversation_id, ref["rel"], ref["mtime_ns"],
                                         ref["size"], message_id=message_id)  # fmt: skip


def numbered(versions: Sequence[repo.FileVersion]) -> dict[str, tuple[int, int]]:
    """Each version's display number and its path's count (W9.6: by order, never stored)."""
    by_rel: dict[str, list[repo.FileVersion]] = {}
    for v in versions:
        by_rel.setdefault(v.rel, []).append(v)
    out: dict[str, tuple[int, int]] = {}
    for group in by_rel.values():
        group.sort(key=lambda v: (v.first_seen_at, v.id))
        for n, v in enumerate(group, 1):
            out[v.id] = (n, len(group))
    return out


def grouped(versions: Sequence[repo.FileVersion]) -> list[list[repo.FileVersion]]:
    """Versions per path, newest first; paths by their newest version, newest first."""
    by_rel: dict[str, list[repo.FileVersion]] = {}
    for v in versions:
        by_rel.setdefault(v.rel, []).append(v)
    groups = [sorted(g, key=lambda v: (v.first_seen_at, v.id), reverse=True)
              for g in by_rel.values()]  # fmt: skip
    return sorted(groups, key=lambda g: (g[0].first_seen_at, g[0].id), reverse=True)


def _who(
    user_id: str, viewer: auth.User, names: Mapping[str, tuple[str, bool]]
) -> dict[str, object]:
    name, removed = names.get(user_id, (None, False))
    return {"user": name, "user_removed": removed, "mine": user_id == viewer.id}


def mark_json(
    m: repo.FileMark | None, viewer: auth.User, names: Mapping[str, tuple[str, bool]]
) -> dict[str, object] | None:
    if m is None:
        return None
    return {"mark": m.mark, **_who(m.user_id, viewer, names), "at": m.at}


def files_json(
    groups: Sequence[Sequence[repo.FileVersion]],
    seen: Mapping[str, Seen | None],
    marks: Mapping[str, repo.FileMark],
    viewer: auth.User,
    names: Mapping[str, tuple[str, bool]],
) -> list[dict[str, object]]:
    """The Files pane: one entry per path with its versions, newest first. Only the version
    the file matches now is ``present``; ``current`` is the newest seen."""
    out: list[dict[str, object]] = []
    for group in groups:
        rel, now = group[0].rel, seen.get(group[0].rel)
        of = len(group)
        versions: list[dict[str, object]] = []
        for i, v in enumerate(group):
            versions.append({
                "id": v.id, "n": of - i, "of": of, "v": token(v.mtime_ns, v.size),
                "mtime": modified(v.mtime_ns), "size": v.size, "current": i == 0,
                "present": now is not None and (now.mtime_ns, now.size) == (v.mtime_ns, v.size),
                "seen_at": v.first_seen_at,
                "mark": mark_json(marks.get(v.id), viewer, names),
            })  # fmt: skip
        out.append({
            "rel": rel, "name": rel.rsplit("/", 1)[-1],
            "kind": now.kind if now is not None else None,
            "size": now.size if now is not None else group[0].size,
            "present": now is not None, "versions": versions,
        })  # fmt: skip
    return out


def note_json(
    n: repo.FileNote, viewer: auth.User, names: Mapping[str, tuple[str, bool]]
) -> dict[str, object]:
    who = _who(n.author, viewer, names)
    return {
        "id": n.id, "version_id": n.version_id, "rel": n.rel, "kind": n.kind,
        "x_pct": n.x_pct, "y_pct": n.y_pct, "t_ms": n.t_ms, "page": n.page, "text": n.text,
        "state": n.state, "author": who["user"], "author_removed": who["user_removed"],
        "mine": who["mine"], "created_at": n.created_at, "sent_at": n.sent_at,
    }  # fmt: skip


def position(body: Mapping[str, object], *, partial: bool = False) -> dict[str, object] | None:
    """A note's place from a request (``x_pct``, ``y_pct`` 0 to 100; ``t_ms`` 0 and ``page`` 1
    to INT_MAX, each optional), or None when a value is not one. ``partial``: only the keys
    given."""
    out: dict[str, object] = {}
    for key in ("x_pct", "y_pct"):
        if key not in body and partial:
            continue
        v = body.get(key)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 100:
            return None
        out[key] = float(v)
    for key, low in (("t_ms", 0), ("page", 1)):
        if key not in body and partial:
            continue
        v = body.get(key)
        if v is not None and (
            isinstance(v, bool) or not isinstance(v, int) or not low <= v <= INT_MAX
        ):
            return None
        out[key] = v
    return out
