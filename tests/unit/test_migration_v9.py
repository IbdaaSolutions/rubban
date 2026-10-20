"""Migration v9 (research R11): 001 threads and launches become conversations, nothing is lost,
nothing is invented."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from rubban.store import db

T0 = "2026-10-01T10:00:00.000+00:00"


def _at(minute: int) -> str:
    return f"2026-10-01T10:{minute:02d}:00.000+00:00"


def _launch(
    conn: sqlite3.Connection,
    lid: str,
    *,
    ws: str,
    member: str | None,
    kind: str,
    started: int,
    ended: int | None,
    claude: str | None,
    cwd: str | None,
) -> None:
    conn.execute(
        "INSERT INTO launch_record (id, workspace, member, kind, tmux_session, tmux_window, argv,"
        " started_at, ended_at, claude_session_id, cwd, bound_at) VALUES"
        " (?, ?, ?, ?, 's', 'claude', '[]', ?, ?, ?, ?, ?)",
        (
            lid,
            ws,
            member,
            kind,
            _at(started),
            _at(ended) if ended is not None else None,
            claude,
            cwd,
            _at(started) if claude else None,
        ),
    )


def _message(conn: sqlite3.Connection, mid: str, *, ws: str, thread: str, minute: int) -> None:
    conn.execute(
        "INSERT INTO room_message (id, workspace, thread, author, text, created_at)"
        " VALUES (?, ?, ?, 'user', ?, ?)",
        (mid, ws, thread, f"text of {mid}", _at(minute)),
    )


@pytest.fixture
def v8(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A v8 database with every shape R11 names."""
    path = tmp_path / "state" / "rubban.sqlite"
    folders = {n: tmp_path / "members" / n for n in ("alpha", "api", "web", "beta-api")}
    for f in folders.values():
        f.mkdir(parents=True)
    with monkeypatch.context() as m:
        m.setattr(db, "SCHEMA_VERSION", 8)
        conn = db.connect(path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 8
    # The lead of alpha: an ended launch and a still-running one, with room messages.
    _launch(
        conn,
        "L1",
        ws="alpha",
        member=None,
        kind="lead_session",
        started=1,
        ended=2,
        claude="c-lead-1",
        cwd=str(folders["alpha"]),
    )
    _launch(
        conn,
        "L2",
        ws="alpha",
        member=None,
        kind="lead_session",
        started=3,
        ended=None,
        claude="c-lead-2",
        cwd=str(folders["alpha"]),
    )
    _message(conn, "m1", ws="alpha", thread="room", minute=4)
    _message(conn, "m2", ws="alpha", thread="room", minute=5)
    # Member api: two historical launches with different Claude ids, and messages.
    _launch(
        conn,
        "A1",
        ws="alpha",
        member="api",
        kind="member_session",
        started=1,
        ended=2,
        claude="c-api-1",
        cwd=str(folders["api"]),
    )
    _launch(
        conn,
        "A2",
        ws="alpha",
        member="api",
        kind="member_session",
        started=6,
        ended=9,
        claude="c-api-2",
        cwd=str(folders["api"]),
    )
    for i, minute in enumerate((7, 8, 9)):
        _message(conn, f"a{i}", ws="alpha", thread="api", minute=minute)
    # Member web: a launch that never bound and never replied.
    _launch(
        conn,
        "W1",
        ws="alpha",
        member="web",
        kind="member_session",
        started=2,
        ended=3,
        claude=None,
        cwd=str(folders["web"]),
    )
    # Member docs: messages only (its launches are long gone).
    _message(conn, "d1", ws="alpha", thread="docs", minute=10)
    # An auxiliary window, still open: no conversation, no claim.
    _launch(
        conn,
        "X1",
        ws="alpha",
        member="api",
        kind="aux_window",
        started=5,
        ended=None,
        claude=None,
        cwd=str(folders["api"]),
    )
    # Another project: a running member launch with no messages.
    _launch(
        conn,
        "B1",
        ws="beta",
        member="api",
        kind="member_session",
        started=4,
        ended=None,
        claude="c-beta",
        cwd=str(folders["beta-api"]),
    )
    conn.execute(
        "INSERT INTO observation (id, launch_id, source, kind, received_at)"
        " VALUES ('o1', 'A2', 'hook', 'turn_ended', ?)",
        (_at(9),),
    )
    conn.close()
    return path


def _counts(conn: sqlite3.Connection) -> dict[str, int]:
    return {
        t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        for t in (
            "launch_record",
            "room_message",
            "observation",
            "conversation",
            "launch_conversation",
            "folder_claim",
            "search_doc",
        )
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (t,)).fetchone()
    }


def _conversation(conn: sqlite3.Connection, ws: str, member: str | None) -> sqlite3.Row:
    rows = conn.execute(
        "SELECT * FROM conversation WHERE workspace = ? AND member IS ?", (ws, member)
    ).fetchall()
    assert len(rows) == 1, (ws, member, len(rows))
    return rows[0]


def test_v9_keeps_every_row_and_adds_no_message(v8: Path) -> None:
    raw = sqlite3.connect(v8)
    before = _counts(raw)
    ids_before = {r[0] for r in raw.execute("SELECT id FROM room_message")}
    raw.close()
    conn = db.connect(v8)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    after = _counts(conn)
    for t in ("launch_record", "room_message", "observation"):
        assert after[t] == before[t], t
    assert {r[0] for r in conn.execute("SELECT id FROM room_message")} == ids_before


def test_one_migrated_conversation_per_session_found_in_messages_or_launches(v8: Path) -> None:
    conn = db.connect(v8)
    found = {(r["workspace"], r["member"]) for r in conn.execute("SELECT * FROM conversation")}
    assert found == {
        ("alpha", None),
        ("alpha", "api"),
        ("alpha", "web"),
        ("alpha", "docs"),
        ("beta", "api"),
    }
    assert conn.execute("SELECT COUNT(*) FROM conversation").fetchone()[0] == 5
    for r in conn.execute("SELECT * FROM conversation"):
        assert r["origin"] == "migrated"
        assert r["title_source"] == "migrated"
        assert r["start_mode"] == "normal"
    assert _conversation(conn, "alpha", "api")["title"] == "api"
    assert _conversation(conn, "alpha", None)["title"] == ""  # shown from a catalogue key
    # Times come from its own rows.
    api = _conversation(conn, "alpha", "api")
    assert api["created_at"] == _at(1)
    assert api["last_activity_at"] == _at(9)


def test_every_member_and_lead_launch_is_linked_and_aux_windows_are_not(v8: Path) -> None:
    conn = db.connect(v8)
    links = {
        r["launch_id"]: r
        for r in conn.execute("SELECT * FROM launch_conversation ORDER BY launch_id")
    }
    assert set(links) == {"L1", "L2", "A1", "A2", "W1", "B1"}
    assert conn.execute("SELECT COUNT(*) FROM launch_conversation").fetchone()[0] == 6
    api = _conversation(conn, "alpha", "api")["id"]
    assert links["A1"]["conversation_id"] == links["A2"]["conversation_id"] == api
    assert links["A1"]["claude_session_id"] == "c-api-1"
    assert links["A2"]["claude_session_id"] == "c-api-2"
    assert links["A1"]["to_at"] == _at(2)
    assert links["L2"]["to_at"] is None
    # A launch that never bound gets a placeholder row.
    assert links["W1"]["claude_session_id"] == db.NO_SESSION
    assert links["W1"]["conversation_id"] == _conversation(conn, "alpha", "web")["id"]


def test_conversation_is_bound_to_its_most_recent_launch(v8: Path) -> None:
    conn = db.connect(v8)
    assert _conversation(conn, "alpha", "api")["claude_session_id"] == "c-api-2"
    assert _conversation(conn, "alpha", None)["claude_session_id"] == "c-lead-2"
    assert _conversation(conn, "beta", "api")["claude_session_id"] == "c-beta"
    assert _conversation(conn, "alpha", "web")["claude_session_id"] is None
    assert _conversation(conn, "alpha", "docs")["claude_session_id"] is None


def test_running_launches_claim_their_folders(v8: Path) -> None:
    conn = db.connect(v8)
    claims = {r["launch_id"]: r for r in conn.execute("SELECT * FROM folder_claim")}
    assert set(claims) == {"L2", "B1"}
    assert claims["L2"]["conversation_id"] == _conversation(conn, "alpha", None)["id"]
    assert _conversation(conn, "alpha", None)["state"] == "running"
    assert _conversation(conn, "beta", "api")["state"] == "running"
    assert _conversation(conn, "alpha", "api")["state"] == "stopped"


def test_every_message_belongs_to_its_threads_conversation(v8: Path) -> None:
    conn = db.connect(v8)
    lead = _conversation(conn, "alpha", None)["id"]
    api = _conversation(conn, "alpha", "api")["id"]
    docs = _conversation(conn, "alpha", "docs")["id"]
    got = {r["id"]: r["conversation_id"] for r in conn.execute("SELECT * FROM room_message")}
    assert got == {"m1": lead, "m2": lead, "a0": api, "a1": api, "a2": api, "d1": docs}
    # ...and is searchable, as is every title.
    assert conn.execute("SELECT COUNT(*) FROM search_doc WHERE kind = 'message'").fetchone()[0] == 6
    titles = {r[0] for r in conn.execute("SELECT text FROM search_doc WHERE kind = 'title'")}
    assert titles == {"api", "web", "docs"}


def test_migration_is_idempotent(v8: Path) -> None:
    db.connect(v8).close()
    conn = db.connect(v8)
    first = _counts(conn)
    conversations = sorted(tuple(r) for r in conn.execute("SELECT * FROM conversation"))
    # Running the data step again (as a retried migration would) changes nothing.
    conn.execute("BEGIN IMMEDIATE")
    db.migrate_v9_data(conn)
    conn.execute("COMMIT")
    assert _counts(conn) == first
    assert sorted(tuple(r) for r in conn.execute("SELECT * FROM conversation")) == conversations


def test_a_failed_migration_leaves_v8_untouched(v8: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(conn: sqlite3.Connection) -> None:
        raise RuntimeError("boom")

    monkeypatch.setitem(db._DATA_MIGRATIONS, 9, boom)  # pyright: ignore[reportPrivateUsage]
    with pytest.raises(RuntimeError):
        db.connect(v8)
    raw = sqlite3.connect(v8)
    assert raw.execute("PRAGMA user_version").fetchone()[0] == 8
    assert raw.execute("SELECT 1 FROM sqlite_master WHERE name = 'conversation'").fetchone() is None


def test_a_running_001_launch_switches_conversations_at_clear(v8: Path) -> None:
    """Codex final-6: a launch started before the upgrade keeps sending v1 envelopes. After
    /clear its replies go to a new (after_clear) conversation, the claim moves with it, and a
    late reply of the earlier session still lands in the earlier conversation."""
    import json

    from rubban.launch import settings
    from rubban.service.ingest import Ingest
    from rubban.store import repo

    raw = sqlite3.connect(v8)
    raw.execute("UPDATE launch_record SET hook_token_hash = ? WHERE id = 'L2'",
                (settings.token_hash("secret"),))  # fmt: skip
    cwd = raw.execute("SELECT cwd FROM launch_record WHERE id = 'L2'").fetchone()[0]
    raw.commit()
    raw.close()
    conn = db.connect(v8)
    ing = Ingest(conn)
    before = repo.session_conversation(conn, "L2", "c-lead-2")
    assert before is not None

    def v1(event: str, session: str, minute: int, **kw: object) -> bytes:
        return json.dumps({
            "v": 1, "ws": "alpha", "member": "lead", "event": event, "session_id": session,
            "token": "secret", "cwd": cwd,
            "received_at": f"2026-10-02T10:{minute:02d}:00.000+00:00",
        } | kw).encode()  # fmt: skip

    assert ing.handle(v1("SessionStart", "c-lead-3", 1, source="clear", session_title="lead"))
    after = repo.session_conversation(conn, "L2", "c-lead-3")
    assert after is not None and after != before
    new = repo.get_conversation(conn, after)
    assert new is not None and (new.origin, new.origin_id) == ("after_clear", before)
    assert repo.current_session(conn, "L2") == (after, "c-lead-3")
    assert ing.handle(v1("Stop", "c-lead-3", 2, reply="after the clear"))
    assert ing.handle(v1("Stop", "c-lead-2", 3, reply="late, from before"))
    texts = {cid: [m.text for m in repo.conversation_messages(conn, cid).messages]
             for cid in (before, after)}  # fmt: skip
    assert "after the clear" in texts[after] and "after the clear" not in texts[before]
    assert "late, from before" in texts[before]
    old = repo.get_conversation(conn, before)
    assert old is not None and old.state == "stopped"
