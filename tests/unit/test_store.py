from __future__ import annotations

import json
import re
import sqlite3
import stat
import uuid
from datetime import UTC
from pathlib import Path

import pytest

from rubban.store import db


def test_connect_creates_private_db_with_schema(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "s" / "rubban.sqlite")
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {
        "launch_record",
        "observation",
        "card_view",
        "board_user",
        "auth_session",
        "auth_failure",
        "composer_entry",
    } <= tables
    assert stat.S_IMODE((tmp_path / "s" / "rubban.sqlite").stat().st_mode) == 0o600


def test_migrate_is_idempotent(tmp_path: Path) -> None:
    p = tmp_path / "rubban.sqlite"
    db.connect(p).close()
    db.connect(p).close()


def test_ids_are_uuid7() -> None:
    assert uuid.UUID(db.new_id()).version == 7


def test_theme_constraint(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "rubban.sqlite")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO board_user (id, username, display_name, theme, created_at)"
            " VALUES (?, 'a', 'A', 'neon', ?)",
            (db.new_id(), db.now()),
        )


def test_single_owner(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "rubban.sqlite")
    for name in ("a", "b"):
        if name == "b":
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO board_user (id, username, display_name, is_owner, created_at)"
                    " VALUES (?, ?, ?, 1, ?)",
                    (db.new_id(), name, name, db.now()),
                )
        else:
            conn.execute(
                "INSERT INTO board_user (id, username, display_name, is_owner, created_at)"
                " VALUES (?, ?, ?, 1, ?)",
                (db.new_id(), name, name, db.now()),
            )


def test_clean_detail_drops_conversation_text() -> None:
    out = json.loads(
        db.clean_detail(
            {
                "notification_type": "permission_prompt",
                "prompt": "secret user text",
                "last_assistant_message": "secret reply",
                "tool_input": {"command": "rm -rf /"},
                "tool_name": "Bash",
            }
        )
    )
    assert out == {"notification_type": "permission_prompt", "tool_name": "Bash"}


def test_concurrent_fresh_init(tmp_path: Path) -> None:
    import threading

    p = tmp_path / "rubban.sqlite"
    errors: list[BaseException] = []

    def go() -> None:
        try:
            db.connect(p).close()
        except BaseException as e:
            errors.append(e)

    threads = [threading.Thread(target=go) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []


def test_refuses_symlinked_database(tmp_path: Path) -> None:
    from rubban import paths

    target = tmp_path / "elsewhere.sqlite"
    target.write_bytes(b"")
    d = tmp_path / "state"
    d.mkdir(mode=0o700)
    (d / "rubban.sqlite").symlink_to(target)
    with pytest.raises(paths.UnsafeLocationError):
        db.connect(d / "rubban.sqlite")


def test_a_deleted_command_leaves_no_bytes_in_any_file(tmp_path: Path) -> None:
    """Constitution VI (akhiq T090 cycles 5-6): "deleted" means gone from the database file AND
    the write-ahead log, while the service keeps its connection open."""
    from rubban.store import repo

    path = tmp_path / "r.sqlite"
    conn = db.connect(path)
    marker = "PENDING-COMMAND-" + "q" * 64
    conn.execute(
        "INSERT INTO pending_dialog (request_id, launch_id, command, seen_at) VALUES (?, ?, ?, ?)",
        ("r1", "l1", marker, "2026-10-19T00:00:00Z"),
    )
    repo.forget_all_dialogs(conn, "l1")
    conn.execute("INSERT INTO pending_dialog (request_id, launch_id, command, seen_at)"
                 " VALUES ('r2', 'l2', 'other', 'x')")  # fmt: skip
    data = b"".join(p.read_bytes() for p in tmp_path.iterdir() if p.name.startswith("r.sqlite"))
    conn.close()
    assert marker.encode() not in data


# --- 002: conversations, claims, pins, reviews, lifecycle, brief revisions (T016) -------------

KEEP = {"max_age_days": 365, "max_messages": 2000}


@pytest.fixture
def conn(tmp_path: Path) -> sqlite3.Connection:
    return db.connect(tmp_path / "rubban.sqlite")


def _launch(conn: sqlite3.Connection, member: str | None = "api", ws: str = "alpha") -> str:
    from rubban.store import repo

    return repo.record_launch(
        conn,
        workspace=ws,
        member=member,
        kind="member_session" if member else "lead_session",
        tmux_session="s",
        tmux_window="claude",
        argv=[],
        settings_path=None,
        launch_mode="new",
    )


def test_create_and_get_conversation(conn: sqlite3.Connection) -> None:
    from rubban.store import repo

    cid = repo.create_conversation(
        conn,
        workspace="alpha",
        member="api",
        folder="/f",
        start_mode="plan",
        brief_revision_started=3,
    )
    c = repo.get_conversation(conn, cid)
    assert c is not None
    assert uuid.UUID(c.id).version == 7
    assert (c.workspace, c.member, c.folder, c.state, c.start_mode, c.origin) == (
        "alpha",
        "api",
        "/f",
        "running",
        "plan",
        "new",
    )
    assert (c.title, c.title_source, c.brief_revision_started) == ("", "first_message", 3)
    assert c.claude_session_id is None
    assert repo.get_conversation(conn, "nope") is None
    with pytest.raises(sqlite3.IntegrityError):  # an origin outside the model
        repo.create_conversation(conn, workspace="a", member=None, folder="/f", origin="x")


def test_brief_revision_started_is_immutable(conn: sqlite3.Connection) -> None:
    from rubban.store import repo

    cid = repo.create_conversation(
        conn, workspace="a", member=None, folder="/f", brief_revision_started=1
    )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE conversation SET brief_revision_started = 2 WHERE id = ?", (cid,))


def test_bind_conversation_once_and_uniquely(conn: sqlite3.Connection) -> None:
    from rubban.store import repo

    a = repo.create_conversation(conn, workspace="a", member="m", folder="/f")
    b = repo.create_conversation(conn, workspace="a", member="m", folder="/g")
    assert repo.bind_conversation(conn, a, "claude-1", "launch_flag")
    assert repo.bind_conversation(conn, a, "claude-1", "hook")  # same id again: fine
    assert not repo.bind_conversation(conn, a, "claude-2", "hook")  # never rebinds
    assert not repo.bind_conversation(conn, b, "claude-1", "hook")  # one conversation per id
    c = repo.get_conversation(conn, a)
    assert c is not None and (c.claude_session_id, c.bound_source) == ("claude-1", "launch_flag")
    found = repo.conversation_by_session(conn, "claude-1")
    assert found is not None and found.id == a


def test_launch_sessions_route_by_session_id(conn: sqlite3.Connection) -> None:
    """R2: after /clear one launch carries two sessions; each event goes to its own."""
    from rubban.store import repo

    lid = _launch(conn)
    first = repo.create_conversation(conn, workspace="alpha", member="api", folder="/f")
    repo.link_launch(conn, lid, first)  # session id not known yet
    assert repo.current_session(conn, lid) == (first, None)
    assert repo.session_conversation(conn, lid, "s1") is None
    assert repo.bind_launch_session(conn, lid, "s1") == first
    assert repo.bind_launch_session(conn, lid, "s9") is None  # no placeholder left
    assert repo.session_conversation(conn, lid, "s1") == first
    second = repo.create_conversation(
        conn, workspace="alpha", member="api", folder="/f", origin="after_clear", origin_id=first
    )
    assert repo.open_launch_session(conn, lid, second, "s2")
    assert not repo.open_launch_session(conn, lid, second, "s1")  # a replay never reopens
    assert repo.session_conversation(conn, lid, "s1") == first  # late Stop of the old one
    assert repo.session_conversation(conn, lid, "s2") == second
    assert repo.current_session(conn, lid) == (second, "s2")
    assert repo.conversation_launches(conn, first) == [lid]
    assert repo.conversation_sessions(conn, second) == ["s2"]
    repo.end_launch(conn, lid)
    assert repo.current_session(conn, lid) is None


def test_link_launch_with_known_session(conn: sqlite3.Connection) -> None:
    from rubban.store import repo

    lid = _launch(conn)
    cid = repo.create_conversation(conn, workspace="alpha", member="api", folder="/f")
    repo.link_launch(conn, lid, cid, "known")
    assert repo.session_conversation(conn, lid, "known") == cid
    assert repo.session_conversation(conn, lid, "") is None  # the placeholder is not a session


def test_transitions(conn: sqlite3.Connection) -> None:
    from rubban.store import repo

    lid = _launch(conn)
    cid = repo.create_conversation(conn, workspace="alpha", member="api", folder="/f")
    repo.link_launch(conn, lid, cid, "s1")
    with pytest.raises(repo.ConversationError) as e:
        repo.archive_conversation(conn, cid)  # FR-034
    assert e.value.code == "conversation_running"
    assert repo.mark_stopped(conn, cid)
    assert not repo.mark_stopped(conn, cid)  # already stopped
    repo.end_launch(conn, lid)
    repo.archive_conversation(conn, cid)
    repo.archive_conversation(conn, cid)  # twice is the same as once
    with pytest.raises(repo.ConversationError) as e:
        repo.mark_running(conn, cid)  # an archived conversation is unarchived first
    assert e.value.code == "bad_transition"
    assert not repo.mark_stopped(conn, cid)  # archived stays archived
    repo.unarchive_conversation(conn, cid)
    assert (c := repo.get_conversation(conn, cid)) is not None and c.state == "stopped"
    repo.mark_running(conn, cid)  # resume
    assert (c := repo.get_conversation(conn, cid)) is not None and c.state == "running"
    with pytest.raises(repo.ConversationError):
        repo.archive_conversation(conn, cid)
    with pytest.raises(repo.ConversationError) as e:
        repo.archive_conversation(conn, "missing")
    assert e.value.code == "not_found"


def test_archive_is_refused_while_a_live_launch_works_in_it(conn: sqlite3.Connection) -> None:
    """The stored state may lag; a live launch on the conversation always refuses (FR-034)."""
    from rubban.store import repo

    lid = _launch(conn)
    cid = repo.create_conversation(
        conn, workspace="alpha", member="api", folder="/f", state="stopped"
    )
    repo.link_launch(conn, lid, cid)
    with pytest.raises(repo.ConversationError):
        repo.archive_conversation(conn, cid)


def test_rename_and_first_message_title(conn: sqlite3.Connection) -> None:
    from rubban.store import repo

    cid = repo.create_conversation(conn, workspace="a", member="m", folder="/f")
    assert repo.title_from_first_message(conn, cid, "  Fix the login bug\nmore details  ")
    assert not repo.title_from_first_message(conn, cid, "second message")
    assert (c := repo.get_conversation(conn, cid)) is not None and c.title == "Fix the login bug"
    repo.rename_conversation(conn, cid, "  Mine  ")
    c = repo.get_conversation(conn, cid)
    assert c is not None and (c.title, c.title_source) == ("Mine", "user")
    with pytest.raises(repo.ConversationError):
        repo.rename_conversation(conn, cid, "   ")
    with pytest.raises(repo.ConversationError):
        repo.rename_conversation(conn, cid, "x" * 201)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("short", "short"),
        ("\n\n  first line  \nsecond", "first line"),
        ("a" * 100, "a" * 80),
        ("a" * 79 + "é" + "zzz", "a" * 79),  # never splits a letter from its mark
        ("a" * 78 + "👨‍👩‍👧" + "z", "a" * 78),  # nor a joined emoji sequence
        ("a" * 79 + "🇸🇦" + "z", "a" * 79),  # nor a flag
        ("a" * 79 + "👍🏽", "a" * 79),  # nor a skin-tone modifier
        ("ب" * 80 + "َ" + "z", "ب" * 79),  # an Arabic letter is never cut from its diacritic
        ("", ""),
        ("Check /srv/app/config.toml now\nsecond line", "Check /srv/app/config.toml now"),
        ("   \n  first real line  ", "first real line"),
    ],
)
def test_title_from_text(text: str, expected: str) -> None:
    from rubban.store import repo

    assert repo.title_from_text(text) == expected


def test_folder_claim(conn: sqlite3.Connection) -> None:
    from rubban.store import repo

    l1, l2 = _launch(conn), _launch(conn)
    a = repo.create_conversation(conn, workspace="alpha", member="api", folder="/f")
    b = repo.create_conversation(conn, workspace="beta", member="api", folder="/f")
    with repo.transaction(conn):
        repo.claim_folder(conn, folder="/f", conversation_id=a, launch_id=l1)
    with pytest.raises(repo.FolderHeld) as e, repo.transaction(conn):
        repo.claim_folder(conn, folder="/f", conversation_id=b, launch_id=l2)
    assert (e.value.code, e.value.holder, e.value.folder) == ("folder_held", a, "/f")
    assert repo.folder_holder(conn, "/f") == a
    repo.move_claim(conn, l1, b)  # /clear: the claim moves to the new conversation
    assert repo.folder_holder(conn, "/f") == b
    repo.release_claim(conn, l1)
    assert repo.folder_holder(conn, "/f") is None


def _case_insensitive(folder: Path) -> bool:
    probe = folder / "CaseProbe"
    probe.mkdir()
    try:
        return (folder / "caseprobe").exists()
    finally:
        probe.rmdir()


def test_one_claim_per_folder_whatever_its_case(conn: sqlite3.Connection, tmp_path: Path) -> None:
    """Codex G010-2: on a case-insensitive filesystem (macOS's default) /x/Repo and /x/repo are
    one folder, so they are one claim; a claim recorded in another spelling still matches."""
    from rubban.store import repo

    if not _case_insensitive(tmp_path):
        pytest.skip("this filesystem tells Repo and repo apart")
    (tmp_path / "Repo").mkdir()
    upper, lower = str(tmp_path / "Repo"), str(tmp_path / "repo")
    assert repo.canonical_folder(lower) == repo.canonical_folder(upper)
    copy = repo.canonical_folder(lower + "/.claude/worktrees/x")  # not created yet: kept as given
    assert copy.endswith("/Repo/.claude/worktrees/x")
    l1, l2 = _launch(conn), _launch(conn)
    a = repo.create_conversation(conn, workspace="alpha", member="api", folder=upper)
    b = repo.create_conversation(conn, workspace="beta", member="api", folder=lower)
    with repo.transaction(conn):
        repo.claim_folder(conn, folder=upper, conversation_id=a, launch_id=l1)
    with pytest.raises(repo.FolderHeld), repo.transaction(conn):
        repo.claim_folder(conn, folder=lower, conversation_id=b, launch_id=l2)
    assert repo.folder_holder(conn, lower) == a
    # A claim written in another spelling (before this rule) is respelt once, by database
    # migration 11, then still holds; lookups no longer respell every row (review W12).
    conn.execute("UPDATE folder_claim SET folder = ?", (lower,))
    assert repo.folder_holder(conn, upper) is None
    conn.execute("ALTER TABLE launch_record DROP COLUMN ended_by")  # re-added by migration 12
    undo_v13(conn)
    conn.execute("PRAGMA user_version=10")
    db.migrate(conn)
    assert repo.folder_holder(conn, upper) == a
    with pytest.raises(repo.FolderHeld), repo.transaction(conn):
        repo.claim_folder(conn, folder=upper, conversation_id=b, launch_id=l2)


def test_transaction_rolls_back_launch_and_claim_together(conn: sqlite3.Connection) -> None:
    from rubban.store import repo

    first = _launch(conn)
    a = repo.create_conversation(conn, workspace="alpha", member="api", folder="/f")
    repo.claim_folder(conn, folder="/f", conversation_id=a, launch_id=first)
    n = conn.execute("SELECT COUNT(*) FROM launch_record").fetchone()[0]
    with pytest.raises(repo.FolderHeld), repo.transaction(conn):
        lid = _launch(conn)
        repo.claim_folder(conn, folder="/f", conversation_id=a, launch_id=lid)
    assert conn.execute("SELECT COUNT(*) FROM launch_record").fetchone()[0] == n
    with repo.transaction(conn), repo.transaction(conn):  # nests
        _launch(conn)
    assert conn.execute("SELECT COUNT(*) FROM launch_record").fetchone()[0] == n + 1


def test_ended_launches_release_their_claims(conn: sqlite3.Connection) -> None:
    from rubban.store import repo

    l1, l2 = _launch(conn), _launch(conn)
    a = repo.create_conversation(conn, workspace="alpha", member="api", folder="/f")
    b = repo.create_conversation(conn, workspace="alpha", member="api", folder="/g")
    repo.claim_folder(conn, folder="/f", conversation_id=a, launch_id=l1)
    repo.claim_folder(conn, folder="/g", conversation_id=b, launch_id=l2)
    repo.end_launch(conn, l1)
    assert repo.folder_holder(conn, "/f") is None
    conn.execute("UPDATE launch_record SET ended_at = ? WHERE id = ?", (db.now(), l2))
    assert repo.release_ended_claims(conn) == 1
    assert repo.folder_holder(conn, "/g") is None


def test_pins_are_per_user(conn: sqlite3.Connection) -> None:
    from rubban.store import repo

    users = []
    for name in ("u1", "u2"):
        conn.execute(
            "INSERT INTO board_user (id, username, display_name, created_at) VALUES (?, ?, ?, ?)",
            (name, name, name, db.now()),
        )
        users.append(name)
    cid = repo.create_conversation(conn, workspace="a", member="m", folder="/f")
    repo.pin_conversation(conn, "u1", cid)
    repo.pin_conversation(conn, "u1", cid)
    assert repo.pinned_conversations(conn, "u1") == {cid}
    assert repo.pinned_conversations(conn, "u2") == set()
    repo.unpin_conversation(conn, "u1", cid)
    assert repo.pinned_conversations(conn, "u1") == set()


def test_plan_review_targets_one_version(conn: sqlite3.Connection) -> None:
    from rubban.store import repo

    cid = repo.create_conversation(conn, workspace="a", member="m", folder="/f")
    repo.mark_reviewed(
        conn, conversation_id=cid, user_id="u1", target_kind="plan_file", target_ref="plan.md@aaa"
    )
    assert repo.is_reviewed(conn, cid, "plan_file", "plan.md@aaa")
    assert not repo.is_reviewed(conn, cid, "plan_file", "plan.md@bbb")  # changed file
    with pytest.raises(sqlite3.IntegrityError):
        repo.mark_reviewed(
            conn, conversation_id=cid, user_id="u1", target_kind="other", target_ref="x"
        )


def test_lifecycle_events_keep_no_text(conn: sqlite3.Connection) -> None:
    from rubban.store import repo

    cid = repo.create_conversation(
        conn, workspace="a", member="m", folder="/f", at="2026-01-01T00:00:00.000+00:00"
    )
    repo.add_lifecycle_event(
        conn,
        cid,
        "renamed",
        "board",
        user_id="u1",
        detail={"title_length": 12, "title": "secret title"},
    )
    repo.add_lifecycle_event(conn, cid, "stopped", "hook:SessionEnd")
    events = repo.lifecycle_events(conn, cid)
    assert [(e.kind, e.source, e.user_id) for e in events] == [
        ("renamed", "board", "u1"),
        ("stopped", "hook:SessionEnd", None),
    ]
    assert events[0].detail == {"title_length": 12}
    c = repo.get_conversation(conn, cid)
    assert c is not None and c.last_activity_at > "2026-01-01T00:00:00.000+00:00"
    with pytest.raises(sqlite3.IntegrityError):
        repo.add_lifecycle_event(conn, cid, "exploded", "board")
    with pytest.raises(sqlite3.IntegrityError):
        repo.add_lifecycle_event(conn, cid, "stopped", "somewhere")


def test_brief_revisions_increase_per_workspace(conn: sqlite3.Connection) -> None:
    from rubban.store import repo

    assert repo.current_brief_revision(conn, "a") is None
    assert repo.add_brief_revision(conn, "a", sha256="x") == 1
    assert repo.add_brief_revision(conn, "a", sha256="y", user_id="u1") == 2
    assert repo.add_brief_revision(conn, "b", sha256="z") == 1
    assert repo.current_brief_revision(conn, "a") == 2


def test_conversation_record_retention_and_paging(conn: sqlite3.Connection) -> None:
    from rubban.store import repo

    cid = repo.create_conversation(
        conn, workspace="a", member="m", folder="/f", at="2026-09-01T00:00:00.000+00:00"
    )
    old = repo.add_conversation_message(
        conn,
        conversation_id=cid,
        author="user",
        text="old",
        created_at="2000-01-01T00:00:00.000+00:00",
        max_age_days=30,
        max_messages=60,
    )
    assert repo.get_conversation(conn, cid).pruned_at is not None  # type: ignore[union-attr]
    ids = [
        repo.add_conversation_message(
            conn,
            conversation_id=cid,
            author="agent",
            text=f"m{i}",
            created_at=f"2026-10-01T10:00:{i:02d}.000+00:00",
            **KEEP,
        )
        for i in range(55)
    ]
    assert old not in {m.id for m in repo.conversation_messages(conn, cid).messages}
    page = repo.conversation_messages(conn, cid, limit=20)
    assert [m.id for m in page.messages] == ids[-20:]  # oldest first within a page
    assert page.before is not None
    older = repo.conversation_messages(conn, cid, limit=20, before=page.before)
    assert [m.id for m in older.messages] == ids[-40:-20]
    oldest = repo.conversation_messages(conn, cid, limit=20, before=older.before)
    assert [m.id for m in oldest.messages] == ids[:15] and oldest.before is None
    assert repo.prune_conversation(conn, cid, max_age_days=3650, max_messages=50) == 5
    assert len(repo.conversation_messages(conn, cid, limit=500).messages) == 50
    c = repo.get_conversation(conn, cid)
    assert c is not None and c.last_activity_at == "2026-10-01T10:00:54.000+00:00"
    assert repo.clear_conversation(conn, cid) == 50
    assert repo.conversation_messages(conn, cid).messages == []
    with pytest.raises(ValueError):
        repo.conversation_messages(conn, cid, before="garbage")


def test_conversation_message_lands_in_its_thread_too(conn: sqlite3.Connection) -> None:
    """001 views keep working: a conversation's message shows in its member's thread."""
    from rubban.store import repo

    lead = repo.create_conversation(conn, workspace="a", member=None, folder="/f")
    repo.add_conversation_message(conn, conversation_id=lead, author="lead", text="hi", **KEEP)
    assert [m.text for m in repo.room_messages(conn, "a")] == ["hi"]


def test_legacy_room_messages_get_a_conversation(conn: sqlite3.Connection) -> None:
    from rubban.store import repo

    lid = _launch(conn, member="api")
    cid = repo.create_conversation(conn, workspace="alpha", member="api", folder="/f")
    repo.link_launch(conn, lid, cid, "s1")
    repo.add_room_message(
        conn, workspace="alpha", launch_id=lid, author="agent", text="x", thread="api"
    )
    repo.add_room_message(
        conn, workspace="alpha", launch_id=None, author="user", text="y", thread="room"
    )
    rows = {r["text"]: r["conversation_id"] for r in conn.execute("SELECT * FROM room_message")}
    assert rows["x"] == cid
    lead = repo.get_conversation(conn, rows["y"])
    assert lead is not None and lead.member is None and lead.workspace == "alpha"


def test_list_conversations(conn: sqlite3.Connection) -> None:
    from rubban.store import repo

    made = []
    for i in range(7):
        cid = repo.create_conversation(
            conn,
            workspace="alpha",
            member="api" if i % 2 else None,
            folder=f"/f{i}",
            state="stopped",
            at=f"2026-10-01T10:00:0{i}.000+00:00",
        )
        made.append(cid)
    other = repo.create_conversation(conn, workspace="beta", member="api", folder="/b")
    repo.archive_conversation(conn, made[0])
    page = repo.list_conversations(conn, workspaces=["alpha"], limit=3)
    assert [c.id for c in page.items] == made[6:3:-1]  # newest activity first
    rest = repo.list_conversations(conn, workspaces=["alpha"], limit=3, cursor=page.next_cursor)
    assert [c.id for c in rest.items] == made[3:0:-1]
    assert rest.next_cursor is None  # the archived one is not listed by default
    archived = repo.list_conversations(conn, workspaces=["alpha"], include_archived=True)
    assert len(archived.items) == 7
    assert {
        c.id for c in repo.list_conversations(conn, workspaces=["alpha"], member="api").items
    } == {made[1], made[3], made[5]}
    assert {
        c.id for c in repo.list_conversations(conn, workspaces=["alpha"], lead_only=True).items
    } == {made[2], made[4], made[6]}
    assert [c.id for c in repo.list_conversations(conn, workspaces=["beta"]).items] == [other]
    assert repo.list_conversations(conn, workspaces=[]).items == []
    only = repo.list_conversations(
        conn, workspaces=["alpha"], states=["archived"], include_archived=True
    )
    assert [c.id for c in only.items] == [made[0]]
    with pytest.raises(ValueError):
        repo.list_conversations(conn, workspaces=["alpha"], cursor="nope")


def test_launch_details_and_permission_mode(conn: sqlite3.Connection) -> None:
    from rubban.store import repo

    lid = repo.record_launch(
        conn,
        workspace="a",
        member="m",
        kind="member_session",
        tmux_session="s",
        tmux_window="claude",
        argv=[],
        settings_path=None,
        launch_mode="resume",
        brief_revision=2,
        board_origin=True,
        roster_hash="r1",  # 012 FR-036: a lead's roster at launch
    )
    repo.set_permission_mode(conn, lid, "plan")
    launch = repo.get_launch(conn, lid)
    assert launch is not None
    assert (launch.launch_mode, launch.brief_revision, launch.board_origin) == ("resume", 2, True)
    assert launch.roster_hash == "r1"
    assert launch.permission_mode == "plan" and launch.permission_mode_at is not None
    oid = repo.add_observation(
        conn, launch_id=lid, source="hook", kind="turn_ended", claude_session_id="s1"
    )
    r = conn.execute("SELECT claude_session_id FROM observation WHERE id = ?", (oid,)).fetchone()
    assert r[0] == "s1"


def _ended(conn: sqlite3.Connection, lid: str) -> tuple[str | None, str | None]:
    r = conn.execute("SELECT ended_at, ended_by FROM launch_record WHERE id = ?", (lid,)).fetchone()
    return r["ended_at"], r["ended_by"]


def test_v12_records_who_ended_a_launch(conn: sqlite3.Connection) -> None:
    """005 R1: ``ended_by`` is a checked column, written with ``ended_at`` in one update."""
    from rubban.store import repo

    assert "ended_by" in {r["name"] for r in conn.execute("PRAGMA table_info(launch_record)")}
    lid = _launch(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE launch_record SET ended_by = 'crash' WHERE id = ?", (lid,))
    repo.end_launch(conn, lid, ended_by="cli")
    at, by = _ended(conn, lid)
    assert at is not None and by == "cli"
    other = _launch(conn)
    repo.end_launch(conn, other)  # any other end (a dead window replaced, a refused start)
    at, by = _ended(conn, other)
    assert at is not None and by is None
    # Ending it again never rewrites who ended it, nor when.
    repo.end_launch(conn, lid, ended_by="board")
    assert _ended(conn, lid)[1] == "cli"


def test_v12_migration_leaves_old_rows_unknown(tmp_path: Path) -> None:
    """An ended launch from before v12 is "not known to be a Rubban stop": NULL, never a stop."""
    from rubban.store import repo

    conn = db.connect(tmp_path / "rubban.sqlite")
    lid = _launch(conn)
    repo.end_launch(conn, lid)
    conn.execute("ALTER TABLE launch_record DROP COLUMN ended_by")
    undo_v13(conn)
    conn.execute("PRAGMA user_version=11")
    db.migrate(conn)
    assert _ended(conn, lid)[1] is None
    assert repo.last_stop(conn, "alpha", "api", "member_session") is None


def test_last_stop_is_only_the_latest_launch_stopped_by_rubban(conn: sqlite3.Connection) -> None:
    from rubban.store import repo

    assert repo.last_stop(conn, "alpha", "api", "member_session") is None  # never launched
    first = _launch(conn)
    repo.end_launch(conn, first, ended_by="cli")
    at = _ended(conn, first)[0]
    assert repo.last_stop(conn, "alpha", "api", "member_session") == ("cli", at)
    # Per session: another member, another project, or the lead are not this one.
    assert repo.last_stop(conn, "alpha", "web", "member_session") is None
    assert repo.last_stop(conn, "beta", "api", "member_session") is None
    assert repo.last_stop(conn, "alpha", "lead", "lead_session") is None
    # Running again: not stopped, whatever an older launch says.
    again = _launch(conn)
    assert repo.last_stop(conn, "alpha", "api", "member_session") is None
    # A newer launch that ended any other way (NULL) is never a stop, nor does it let the
    # older stop show through.
    repo.end_launch(conn, again)
    assert repo.last_stop(conn, "alpha", "api", "member_session") is None
    # The lead, stopped from the board.
    lead = _launch(conn, member=None)
    repo.end_launch(conn, lead, ended_by="board")
    assert repo.last_stop(conn, "alpha", "lead", "lead_session") == ("board", _ended(conn, lead)[0])


def test_last_stop_needs_no_active_launch(conn: sqlite3.Connection) -> None:
    """A stop recorded on the newest launch while an older one is still active is not a stop."""
    from rubban.store import repo

    older = _launch(conn)
    newer = _launch(conn)
    conn.execute("UPDATE launch_record SET started_at = '2000-01-01T00:00:00+00:00' WHERE id = ?",
                 (older,))  # fmt: skip
    repo.end_launch(conn, newer, ended_by="cli")
    assert repo.last_stop(conn, "alpha", "api", "member_session") is None
    repo.end_launch(conn, older)  # the newest launch is the one that says how it ended
    assert repo.last_stop(conn, "alpha", "api", "member_session") == ("cli", _ended(conn, newer)[0])


# --- 006: saved prompts, attachments, session locks (schema v13, T003, T005) ------------------


V21_TABLES = ("scan_folder", "setup_token", "agent_alias", "removed_agent", "removed_project",
              "folder_observation")  # fmt: skip


def undo_v26(conn: sqlite3.Connection) -> None:
    """Back to a v25 database: no halo column, no Matrix (a Matrix user reads Ember)."""
    conn.executescript(
        "ALTER TABLE board_user DROP COLUMN halo;"
        " ALTER TABLE board_user ADD COLUMN palette_old TEXT NOT NULL DEFAULT 'ember'"
        " CHECK (palette_old IN ('ember', 'slate', 'tide', 'candy', 'pop'));"
        " UPDATE board_user SET palette_old = palette WHERE palette != 'matrix';"
        " ALTER TABLE board_user DROP COLUMN palette;"
        " ALTER TABLE board_user RENAME COLUMN palette_old TO palette;"
    )


def undo_v25(conn: sqlite3.Connection) -> None:
    """Back to a v24 database: no comic column; Candy is called Comic again."""
    undo_v26(conn)
    conn.executescript(
        "ALTER TABLE board_user DROP COLUMN comic;"
        " ALTER TABLE board_user ADD COLUMN palette_old TEXT NOT NULL DEFAULT 'ember'"
        " CHECK (palette_old IN ('ember', 'slate', 'tide', 'comic', 'pop'));"
        " UPDATE board_user SET palette_old ="
        " CASE palette WHEN 'candy' THEN 'comic' ELSE palette END;"
        " ALTER TABLE board_user DROP COLUMN palette;"
        " ALTER TABLE board_user RENAME COLUMN palette_old TO palette;"
    )


def undo_v24(conn: sqlite3.Connection) -> None:
    """Back to a v23 database: the palette column with its v23 CHECK (no Pop)."""
    undo_v25(conn)
    conn.executescript(
        "ALTER TABLE board_user ADD COLUMN palette_old TEXT NOT NULL DEFAULT 'ember'"
        " CHECK (palette_old IN ('ember', 'slate', 'tide', 'comic'));"
        " UPDATE board_user SET palette_old = palette WHERE palette != 'pop';"
        " ALTER TABLE board_user DROP COLUMN palette;"
        " ALTER TABLE board_user RENAME COLUMN palette_old TO palette;"
    )


def undo_v23(conn: sqlite3.Connection) -> None:
    """Back to a v22 database: the palette column with its v16 CHECK (no Comic)."""
    undo_v24(conn)
    conn.executescript(
        "ALTER TABLE board_user ADD COLUMN palette_old TEXT NOT NULL DEFAULT 'ember'"
        " CHECK (palette_old IN ('ember', 'slate', 'tide'));"
        " UPDATE board_user SET palette_old = palette WHERE palette != 'comic';"
        " ALTER TABLE board_user DROP COLUMN palette;"
        " ALTER TABLE board_user RENAME COLUMN palette_old TO palette;"
    )


def undo_v22(conn: sqlite3.Connection) -> None:
    """Back to a v21 database: ticket without its 013 columns (two carry a foreign key, so it is
    rebuilt, keys off, as undo_v19 does) and ticket_event with its v21 CHECKs."""
    undo_v23(conn)
    sql = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'ticket'").fetchone()[0]
    cut = re.sub(r", outcome TEXT.*suggested_at TEXT", "", sql, flags=re.S)
    assert cut != sql
    cols = [r["name"] for r in conn.execute("PRAGMA table_info(ticket)")
            if not r["name"].startswith(("outcome", "suggested"))]  # fmt: skip
    events = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'ticket_event'").fetchone()[0]
    old = events.replace(
        ", 'outcome_set', 'outcome_cleared', 'close_suggested',\n"
        "            'suggestion_dismissed'",
        "",
    ).replace(", 'rubban'", "")
    assert old != events
    conn.execute("PRAGMA foreign_keys=OFF")
    conn.execute("PRAGMA legacy_alter_table=ON")
    try:
        for table, create, keep in (("ticket", cut, cols), ("ticket_event", old, None)):
            name = re.sub(r'^CREATE TABLE "?\w+"?', f"CREATE TABLE {table}_old", create)
            conn.execute(name)
            columns = ", ".join(keep) if keep else "*"
            conn.execute(f"INSERT INTO {table}_old SELECT {columns} FROM {table}")
            conn.execute(f"DROP TABLE {table}")
            conn.execute(f"ALTER TABLE {table}_old RENAME TO {table}")
        conn.execute(
            "CREATE INDEX ticket_by_ws ON ticket (workspace, state, last_activity_at DESC)"
        )
        conn.execute("CREATE INDEX ticket_event_by_ticket ON ticket_event (ticket_id, at)")
    finally:
        conn.execute("PRAGMA legacy_alter_table=OFF")
        conn.execute("PRAGMA foreign_keys=ON")


def undo_v21(conn: sqlite3.Connection) -> None:
    """Back to a v20 database: the 012 tables and columns go."""
    undo_v22(conn)
    for table in V21_TABLES:
        conn.execute(f"DROP TABLE {table}")
    conn.execute("ALTER TABLE ticket_agent DROP COLUMN removed")
    conn.execute("ALTER TABLE launch_record DROP COLUMN roster_hash")
    conn.execute("ALTER TABLE settings_change DROP COLUMN source")


def undo_v20(conn: sqlite3.Connection) -> None:
    """Back to a v19 database: folder_claim keyed by folder again (one claim per folder)."""
    undo_v21(conn)
    conn.execute(
        "CREATE TABLE folder_claim_v9 (folder TEXT NOT NULL PRIMARY KEY, conversation_id TEXT"
        " NOT NULL REFERENCES conversation (id), launch_id TEXT NOT NULL REFERENCES"
        " launch_record (id), claimed_at TEXT NOT NULL)"
    )
    conn.execute(
        "INSERT OR IGNORE INTO folder_claim_v9 SELECT folder, conversation_id, launch_id,"
        " claimed_at FROM folder_claim"
    )
    conn.execute("DROP TABLE folder_claim")
    conn.execute("ALTER TABLE folder_claim_v9 RENAME TO folder_claim")
    conn.execute("CREATE INDEX folder_claim_by_launch ON folder_claim (launch_id)")


def undo_v19(conn: sqlite3.Connection) -> None:
    """Back to a v18 database: the 011 tables go, and conversation is rebuilt without its
    ticket columns (a column with a foreign key cannot be dropped in place)."""
    undo_v20(conn)
    conn.execute("DROP INDEX conversation_thread")
    conn.execute("ALTER TABLE launch_record DROP COLUMN session_name")
    sql = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'conversation'"
    ).fetchone()[0]
    cut = re.sub(r",\s*ticket_id TEXT REFERENCES ticket \(id\),\s*thread_ref TEXT NOT NULL"
                 r" DEFAULT ''", "", sql)  # fmt: skip
    assert cut != sql
    cols = [r["name"] for r in conn.execute("PRAGMA table_info(conversation)")
            if r["name"] not in ("ticket_id", "thread_ref")]  # fmt: skip
    extra = conn.execute(
        "SELECT sql FROM sqlite_master WHERE tbl_name = 'conversation' AND sql IS NOT NULL"
        " AND type IN ('index', 'trigger')"
    ).fetchall()
    conn.execute("PRAGMA foreign_keys=OFF")
    conn.execute("PRAGMA legacy_alter_table=ON")  # other tables' triggers name conversation
    try:
        conn.execute(cut.replace("CREATE TABLE conversation", "CREATE TABLE conversation_v18", 1))
        conn.execute(f"INSERT INTO conversation_v18 SELECT {', '.join(cols)} FROM conversation")
        conn.execute("DROP TABLE conversation")
        conn.execute("ALTER TABLE conversation_v18 RENAME TO conversation")
        for (stmt,) in extra:
            conn.execute(stmt)
        for table in ("agent_request", "ticket_event", "ticket_agent", "ticket_prefix",
                      "ticket_counter", "ticket"):  # fmt: skip
            conn.execute(f"DROP TABLE {table}")
    finally:
        conn.execute("PRAGMA legacy_alter_table=OFF")
        conn.execute("PRAGMA foreign_keys=ON")


def undo_v18(conn: sqlite3.Connection) -> None:
    """Back to a v17 database, so a test can run migration 18 again."""
    undo_v19(conn)
    conn.execute("DROP TABLE console_line")


def undo_v17(conn: sqlite3.Connection) -> None:
    """Back to a v16 database, so a test can run migration 17 again."""
    undo_v18(conn)
    conn.execute("ALTER TABLE launch_record DROP COLUMN permission_mode_event")


def undo_v16(conn: sqlite3.Connection) -> None:
    """Back to a v15 database, so a test can run migration 16 again."""
    undo_v17(conn)
    conn.execute("ALTER TABLE board_user DROP COLUMN palette")


def undo_v15(conn: sqlite3.Connection) -> None:
    """Back to a v14 database, so a test can run migration 15 again: the 007 tables go and
    launch_record is rebuilt with its v14 kind CHECK (foreign keys off, as the migration does)."""
    undo_v16(conn)
    for table in ("file_mark", "file_note", "file_version", "settings_change"):
        conn.execute(f"DROP TABLE {table}")
    sql = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'launch_record'"
    ).fetchone()[0]
    assert ", 'partner_shell')" in sql
    old = re.sub(r'^CREATE TABLE "?launch_record"?', "CREATE TABLE launch_record_old", sql)
    conn.execute("PRAGMA foreign_keys=OFF")
    try:
        conn.execute(old.replace(", 'partner_shell')", ")"))
        conn.execute("INSERT INTO launch_record_old SELECT * FROM launch_record")
        conn.execute("DROP TABLE launch_record")
        conn.execute("ALTER TABLE launch_record_old RENAME TO launch_record")
        conn.execute("CREATE INDEX launch_ws ON launch_record (workspace, ended_at)")
        conn.execute("CREATE INDEX launch_claude ON launch_record (claude_session_id)")
    finally:
        conn.execute("PRAGMA foreign_keys=ON")


def undo_v14(conn: sqlite3.Connection) -> None:
    """Back to a v13 database, so a test can run migration 14 again."""
    undo_v15(conn)
    for table in ("usage_daily", "usage_sample", "plan_usage"):
        conn.execute(f"DROP TABLE {table}")
    conn.execute("ALTER TABLE launch_record DROP COLUMN statusline")


def undo_v13(conn: sqlite3.Connection) -> None:
    """Back to a v12 database, so a test can run migration 13 (and earlier ones) again."""
    undo_v14(conn)
    for table in ("attachment", "saved_prompt", "session_lock"):
        conn.execute(f"DROP TABLE {table}")
    conn.execute("ALTER TABLE room_message DROP COLUMN kind")


def _user(conn: sqlite3.Connection, name: str) -> str:
    conn.execute(
        "INSERT INTO board_user (id, username, display_name, created_at) VALUES (?, ?, ?, ?)",
        (name, name, name.title(), db.now()),
    )
    return name


def test_v13_creates_the_006_tables_and_the_message_kind(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "rubban.sqlite")
    mid = db.new_id()
    undo_v13(conn)
    conn.execute(  # a v12 record row, from before Retry existed
        "INSERT INTO room_message (id, workspace, author, text, created_at)"
        " VALUES (?, 'a', 'user', 'continue', ?)",
        (mid, db.now()),
    )
    conn.execute("PRAGMA user_version=12")
    db.migrate(conn)
    old = conn.execute("SELECT text, kind FROM room_message WHERE id = ?", (mid,)).fetchone()
    assert (old["text"], old["kind"]) == ("continue", None)  # kept, and never tagged a Retry
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"saved_prompt", "attachment", "session_lock"} <= tables
    kind = next(r for r in conn.execute("PRAGMA table_info(room_message)") if r["name"] == "kind")
    assert kind["notnull"] == 0 and kind["dflt_value"] is None
    state = {r["name"] for r in conn.execute("PRAGMA table_info(attachment)")}
    assert {"state", "message_id", "media_type", "size", "name", "launch_id"} <= state


def test_v13_checks(conn: sqlite3.Connection) -> None:
    from rubban.service.composer import MAX_CHARS

    assert MAX_CHARS == 8000  # the saved_prompt.text CHECK in db.py says the same
    cid = db_conversation(conn)

    def prompt(**kw: object) -> None:
        row: dict[str, object] = {"id": db.new_id(), "workspace": "a", "scope": "project",
                                  "member": None, "label": "Run", "text": "Run the tests",
                                  "created_by": "u", "created_at": db.now()} | kw  # fmt: skip
        conn.execute(
            f"INSERT INTO saved_prompt ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
            tuple(row.values()),
        )

    def attachment(**kw: object) -> None:
        row: dict[str, object] = {"id": db.new_id(), "conversation_id": cid, "launch_id": "l",
                                  "state": "uploaded", "message_id": None, "uploaded_by": "u",
                                  "uploaded_at": db.now(), "media_type": "image/png", "size": 10,
                                  "name": "shot.png"} | kw  # fmt: skip
        conn.execute(
            f"INSERT INTO attachment ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
            tuple(row.values()),
        )

    prompt()
    prompt(scope="member", member="api")
    prompt(scope="lead")
    prompt(text="x" * MAX_CHARS)
    attachment()
    attachment(state="sent", message_id="m1")
    bad: list[tuple[str, dict[str, object]]] = [
        ("prompt", {"scope": "everyone"}),
        ("prompt", {"scope": "member"}),  # a member scope names its member
        ("prompt", {"member": "api"}),  # and no other scope does
        ("prompt", {"label": ""}),
        ("prompt", {"label": "x" * 81}),
        ("prompt", {"text": ""}),
        ("prompt", {"text": "x" * (MAX_CHARS + 1)}),  # one message's worth at most
        ("attachment", {"state": "lost"}),
        ("attachment", {"media_type": "image/svg+xml"}),
        ("attachment", {"size": 0}),
        ("attachment", {"size": 10_485_761}),
        ("attachment", {"name": "x" * 121}),
        ("attachment", {"state": "sent"}),  # sent always names its message
        ("attachment", {"message_id": "m1"}),  # and an unsent one never does
        ("attachment", {"conversation_id": "missing"}),
    ]
    for table, kw in bad:
        with pytest.raises(sqlite3.IntegrityError):
            (prompt if table == "prompt" else attachment)(**kw)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO session_lock (id, conversation_id, locked_by, locked_at, unlocked_by)"
            " VALUES (?, ?, 'u', ?, 'u')",
            (db.new_id(), cid, db.now()),
        )  # unlocked by and at are set together
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO room_message (id, workspace, author, text, created_at, kind)"
            " VALUES (?, 'a', 'user', 'x', ?, 'again')",
            (db.new_id(), db.now()),
        )


def db_conversation(conn: sqlite3.Connection) -> str:
    from rubban.store import repo

    return repo.create_conversation(conn, workspace="alpha", member="api", folder="/f")


def test_one_open_lock_per_conversation(conn: sqlite3.Connection) -> None:
    from rubban.store import repo

    cid = db_conversation(conn)
    owner = _user(conn, "owner")
    assert repo.open_lock(conn, cid) is None
    lk = repo.lock_conversation(conn, cid, owner)
    assert (lk.conversation_id, lk.locked_by, lk.unlocked_at) == (cid, owner, None)
    assert repo.open_lock(conn, cid) == lk
    with pytest.raises(repo.ConversationError) as e:
        repo.lock_conversation(conn, cid, owner)
    assert e.value.code == "already_locked"
    with pytest.raises(sqlite3.IntegrityError):  # the index itself refuses a second open lock
        conn.execute(
            "INSERT INTO session_lock (id, conversation_id, locked_by, locked_at)"
            " VALUES (?, ?, ?, ?)",
            (db.new_id(), cid, owner, db.now()),
        )
    done = repo.unlock_conversation(conn, cid, "brother")
    assert done.id == lk.id and done.unlocked_by == "brother" and done.unlocked_at is not None
    assert repo.open_lock(conn, cid) is None
    with pytest.raises(repo.ConversationError) as e:
        repo.unlock_conversation(conn, cid, owner)
    assert e.value.code == "not_locked"
    again = repo.lock_conversation(conn, cid, owner)  # history is kept: a new row
    assert again.id != lk.id
    assert [x.id for x in repo.session_locks(conn, cid)] == [lk.id, again.id]
    with pytest.raises(repo.ConversationError) as e:
        repo.lock_conversation(conn, "missing", owner)
    assert e.value.code == "not_found"


def test_lock_maps_only_the_open_lock_index_to_already_locked(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The row it returns is the one it inserted; a foreign-key failure (the conversation went
    between the check and the insert) is ``not_found``, never ``already_locked``."""
    from rubban.store import repo

    cid = db_conversation(conn)
    lk = repo.lock_conversation(conn, cid, "owner", at="2026-10-21T10:00:00.000+00:00")
    assert (lk.conversation_id, lk.locked_by, lk.locked_at) == (
        cid, "owner", "2026-10-21T10:00:00.000+00:00")  # fmt: skip
    assert repo.session_locks(conn, cid) == [lk]
    monkeypatch.setattr(repo, "_require", lambda _conn, _cid: None)  # the check passed, then
    with pytest.raises(repo.ConversationError) as e:
        repo.lock_conversation(conn, "gone", "owner")
    assert e.value.code == "not_found"
    assert not conn.in_transaction


def test_launch_conversation_of(conn: sqlite3.Connection) -> None:
    from rubban.store import repo

    lid = _launch(conn)
    assert repo.launch_conversation_of(conn, lid) is None
    cid = db_conversation(conn)
    repo.link_launch(conn, lid, cid)
    assert repo.launch_conversation_of(conn, lid) == cid


def test_006_rows_go_with_their_conversation(conn: sqlite3.Connection) -> None:
    from rubban.store import repo

    cid = db_conversation(conn)
    owner = _user(conn, "owner")
    repo.lock_conversation(conn, cid, owner)
    repo.add_attachment(conn, conversation_id=cid, launch_id="l", uploaded_by=owner,
                        media_type="image/png", size=3, name="a.png")  # fmt: skip
    conn.execute("DELETE FROM conversation WHERE id = ?", (cid,))
    assert conn.execute("SELECT COUNT(*) FROM session_lock").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM attachment").fetchone()[0] == 0


def test_saved_prompts(conn: sqlite3.Connection) -> None:
    from rubban.store import repo

    owner = _user(conn, "owner")
    a = repo.add_prompt(conn, workspace="alpha", scope="project", member=None, label="Run",
                        text="Run the tests", user_id=owner)  # fmt: skip
    b = repo.add_prompt(conn, workspace="alpha", scope="member", member="api", label="Ask",
                        text="رتّب الملفات", user_id=owner)  # fmt: skip
    repo.add_prompt(conn, workspace="beta", scope="lead", member=None, label="Plan",
                    text="/compact", user_id=owner)  # fmt: skip
    assert (a.scope, a.member, a.created_by, a.updated_at) == ("project", None, owner, None)
    assert [p.label for p in repo.list_prompts(conn, "alpha")] == ["Ask", "Run"]
    assert repo.get_prompt(conn, "alpha", b.id) == b
    assert repo.get_prompt(conn, "beta", b.id) is None  # another project's id is not found
    changed = repo.update_prompt(conn, "alpha", b.id, label="Tidy", user_id="brother")
    assert changed is not None and (changed.label, changed.text) == ("Tidy", "رتّب الملفات")
    assert changed.updated_by == "brother" and changed.updated_at is not None
    assert repo.update_prompt(conn, "beta", b.id, text="x", user_id=owner) is None
    assert not repo.delete_prompt(conn, "beta", a.id)
    assert repo.delete_prompt(conn, "alpha", a.id)
    assert [p.id for p in repo.list_prompts(conn, "alpha")] == [b.id]


def test_saved_prompt_limit_is_per_scope(conn: sqlite3.Connection) -> None:
    from rubban.store import repo

    for i in range(repo.PROMPT_LIMIT):
        repo.add_prompt(conn, workspace="alpha", scope="member", member="api", label=f"p{i}",
                        text="x", user_id="u")  # fmt: skip
    with pytest.raises(repo.PromptError) as e:
        repo.add_prompt(conn, workspace="alpha", scope="member", member="api", label="one more",
                        text="x", user_id="u")  # fmt: skip
    assert e.value.code == "prompt_limit"
    # Another member, the project, the lead and another project each have their own 50.
    repo.add_prompt(conn, workspace="alpha", scope="member", member="web", label="w", text="x",
                    user_id="u")  # fmt: skip
    repo.add_prompt(conn, workspace="alpha", scope="project", member=None, label="p", text="x",
                    user_id="u")  # fmt: skip
    repo.add_prompt(conn, workspace="beta", scope="member", member="api", label="b", text="x",
                    user_id="u")  # fmt: skip


def _upload(conn: sqlite3.Connection, cid: str, user: str = "owner", size: int = 3) -> str:
    from rubban.store import repo

    return repo.add_attachment(conn, conversation_id=cid, launch_id="l", uploaded_by=user,
                               media_type="image/png", size=size, name="shot.png").id  # fmt: skip


def test_attachment_lifecycle(conn: sqlite3.Connection) -> None:
    from rubban.store import repo

    cid, other = db_conversation(conn), db_conversation(conn)
    a, b = _upload(conn, cid), _upload(conn, cid)
    mine_elsewhere, theirs = _upload(conn, other), _upload(conn, cid, user="brother")
    got = repo.get_attachment(conn, a)
    assert got is not None and (got.state, got.message_id, got.conversation_id) == (
        "uploaded", None, cid)  # fmt: skip
    assert repo.get_attachment(conn, "missing") is None
    refused = [
        [a, a],  # a duplicate
        [a, "missing"],
        [a, mine_elsewhere],  # another conversation's
        [a, theirs],  # another user's upload
    ]
    for ids in refused:
        with pytest.raises(repo.AttachmentError) as e:
            repo.reserve_attachments(conn, ids, conversation_id=cid, user_id="owner")
        assert e.value.code == "bad_attachment"
        assert {x.state for x in map(lambda i: repo.get_attachment(conn, i), ids) if x} == {
            "uploaded"}  # nothing stays reserved  # fmt: skip
    repo.reserve_attachments(conn, [a, b], conversation_id=cid, user_id="owner")
    with pytest.raises(repo.AttachmentError):  # a second compose cannot take them too
        repo.reserve_attachments(conn, [a], conversation_id=cid, user_id="owner")
    assert repo.release_attachments(conn, [b]) == 1
    assert repo.get_attachment(conn, b).state == "uploaded"  # type: ignore[union-attr]
    with repo.transaction(conn):
        mid = repo.add_conversation_message(
            conn, conversation_id=cid, author="user", text="look", user_id="owner",
            max_age_days=None, max_messages=None,
        )  # fmt: skip
        repo.mark_sent(conn, [a], message_id=mid)
    sent = repo.get_attachment(conn, a)
    assert sent is not None and (sent.state, sent.message_id) == ("sent", mid)
    with pytest.raises(repo.AttachmentError):  # only reserved rows are marked sent
        repo.mark_sent(conn, [b], message_id=mid)
    assert repo.release_attachments(conn, [a]) == 0  # a sent one never goes back
    found = repo.attachments_for_messages(conn, [mid])
    assert {k: [x.id for x in v] for k, v in found.items()} == {mid: [a]}
    assert repo.attachments_for_messages(conn, []) == {}


def test_mark_sent_rolls_back_with_its_message(conn: sqlite3.Connection) -> None:
    from rubban.store import repo

    cid = db_conversation(conn)
    a = _upload(conn, cid)
    with pytest.raises(repo.AttachmentError), repo.transaction(conn):
        mid = repo.add_conversation_message(
            conn, conversation_id=cid, author="user", text="look", user_id="owner",
            max_age_days=None, max_messages=None,
        )  # fmt: skip
        repo.mark_sent(conn, [a], message_id=mid)  # never reserved
    assert repo.conversation_messages(conn, cid).messages == []


def test_unsent_upload_quota(conn: sqlite3.Connection) -> None:
    from rubban.store import repo

    cid = db_conversation(conn)
    for _ in range(repo.UNSENT_PER_USER):
        _upload(conn, cid)
    with pytest.raises(repo.AttachmentError) as e:
        _upload(conn, cid)
    assert e.value.code == "upload_quota"
    _upload(conn, cid, user="brother")  # per user
    big = repo.MAX_ATTACHMENT_BYTES
    while (
        conn.execute("SELECT SUM(size) FROM attachment WHERE state != 'sent'").fetchone()[0] + big
        <= repo.UNSENT_TOTAL_BYTES
    ):
        _upload(conn, cid, user=db.new_id(), size=big)
    with pytest.raises(repo.AttachmentError) as e:  # and in total
        _upload(conn, cid, user="someone new", size=big)
    assert e.value.code == "upload_quota"


def test_orphans_and_deletion(conn: sqlite3.Connection) -> None:
    from rubban.store import repo

    cid = db_conversation(conn)
    kept, pruned, fresh, old, sending = (_upload(conn, cid) for _ in range(5))
    conn.execute("UPDATE attachment SET uploaded_at = '2000-01-01T00:00:00.000+00:00'"
                 " WHERE id IN (?, ?)", (old, sending))  # fmt: skip
    mids = []
    for aid in (kept, pruned):
        repo.reserve_attachments(conn, [aid], conversation_id=cid, user_id="owner")
        mid = repo.add_conversation_message(
            conn, conversation_id=cid, author="user", text="x", user_id="owner",
            max_age_days=None, max_messages=None,
        )  # fmt: skip
        repo.mark_sent(conn, [aid], message_id=mid)
        mids.append(mid)
    repo.reserve_attachments(conn, [sending], conversation_id=cid, user_id="owner")
    conn.execute("DELETE FROM room_message WHERE id = ?", (mids[1],))  # pruned by retention
    assert [x.id for x in repo.orphaned_attachments(conn)] == [pruned]
    found = {x.id for x in repo.orphaned_attachments(conn, unsent_before="2020-01-01")}
    assert found == {pruned, old}  # never a reserved one, nor a recent upload
    assert repo.delete_attachment_rows(conn, [sending, fresh], state="uploaded",
                                       uploaded_by="brother") == 0  # fmt: skip
    assert repo.delete_attachment_rows(conn, [sending, fresh], state="uploaded",
                                       uploaded_by="owner") == 1  # fmt: skip
    assert repo.delete_attachment_rows(conn, [sending, pruned, old]) == 2  # sending stays
    assert repo.get_attachment(conn, sending) is not None
    conn.execute("UPDATE attachment SET reserved_at = '2000-01-01T00:00:00.000+00:00'"
                 " WHERE id = ?", (sending,))  # fmt: skip
    assert repo.release_stale_reservations(conn, reserved_before="2020-01-01") == 1
    assert repo.get_attachment(conn, sending).state == "uploaded"  # type: ignore[union-attr]
    assert repo.delete_conversation_attachments(conn, cid) == 2
    assert repo.get_attachment(conn, kept) is None


def test_room_message_kind(conn: sqlite3.Connection) -> None:
    from rubban.store import repo

    cid = db_conversation(conn)
    repo.add_conversation_message(conn, conversation_id=cid, author="user", text="continue",
                                  kind="retry", max_age_days=None, max_messages=None)  # fmt: skip
    repo.add_room_message(conn, workspace="alpha", launch_id=None, author="user", text="continue",
                          thread="api", kind="retry")  # fmt: skip
    repo.add_conversation_message(
        conn,
        conversation_id=cid,
        author="user",
        text="continue",
        max_age_days=None,
        max_messages=None,
    )  # typed: not tagged
    assert [m.kind for m in repo.conversation_messages(conn, cid).messages] == [
        "retry", "retry", None]  # fmt: skip


# --- 006 US2: attachment files (service/attachments.py, research R6, T014) --------------------

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24
IMAGES = {
    "image/png": PNG,
    "image/jpeg": b"\xff\xd8\xff\xe0" + b"\x00" * 16,
    "image/gif": b"GIF89a" + b"\x00" * 10,
    "image/webp": b"RIFF\x24\x00\x00\x00WEBPVP8 " + b"\x00" * 8,
}


@pytest.mark.parametrize(("media", "data"), [*IMAGES.items(), ("image/gif", b"GIF87a\x01")])
def test_sniff_reads_the_first_bytes(media: str, data: bytes) -> None:
    from rubban.service import attachments

    assert attachments.sniff(data) == media


@pytest.mark.parametrize(
    "data",
    [
        b"hello, I am a text file renamed to shot.png\n",
        b"",
        b"\x89PNG",  # cut short
        b"RIFF\x24\x00\x00\x00WAVEfmt ",  # RIFF, but sound
        b"<svg xmlns='http://www.w3.org/2000/svg'/>",
        b"GIF8",
    ],
)
def test_sniff_refuses_anything_else(data: bytes) -> None:
    from rubban.service import attachments

    assert attachments.sniff(data) is None


@pytest.mark.parametrize(
    ("given", "kept"),
    [
        ("shot.png", "shot.png"),
        ("../../etc/passwd", ".._.._etc_passwd"),
        ("a\\b.png", "a_b.png"),
        ("bad\x00\nname\x1b.png", "badname.png"),
        ("‮gnp.exe", "gnp.exe"),  # no direction override can disguise it
        ("لقطة شاشة.png", "لقطة شاشة.png"),
        ("x" * 200, "x" * 120),
        ("", "image"),
        ("  \t ", "image"),
        (None, "image"),
    ],
)
def test_display_names_are_sanitised(given: str | None, kept: str) -> None:
    from rubban.service import attachments

    assert attachments.clean_name(given) == kept


async def _chunks(*parts: bytes):  # type: ignore[no-untyped-def]
    for p in parts:
        yield p


def _store(
    conn: sqlite3.Connection, locs: object, cid: str, *parts: bytes, limit: int | None = None
):  # type: ignore[no-untyped-def]
    import asyncio

    from rubban.service import attachments

    kw = {} if limit is None else {"limit": limit}
    return asyncio.run(attachments.store(
        conn, locs, _chunks(*parts), conversation_id=cid, launch_id="l", user_id="owner",
        name="shot.png", **kw,
    ))  # type: ignore[arg-type]  # fmt: skip


def _files(locs: object, cid: str) -> list[str]:
    folder = locs.attachments / cid  # type: ignore[attr-defined]
    return sorted(p.name for p in folder.iterdir()) if folder.exists() else []


def test_an_upload_is_stored_owner_only_then_recorded(conn: sqlite3.Connection, locs) -> None:  # type: ignore[no-untyped-def]
    import stat as st

    from rubban.service import attachments

    cid = db_conversation(conn)
    a = _store(conn, locs, cid, PNG[:5], PNG[5:])  # sniffed across chunks
    assert (a.media_type, a.size, a.name, a.state) == (
        "image/png",
        len(PNG),
        "shot.png",
        "uploaded",
    )
    path = attachments.path_of(locs, a)
    assert path.is_absolute() and path == locs.attachments / cid / f"{a.id}.png"
    assert path.read_bytes() == PNG and _files(locs, cid) == [f"{a.id}.png"]  # no temp file left
    assert st.S_IMODE(path.stat().st_mode) == 0o600
    for d in (locs.attachments, path.parent):
        assert st.S_IMODE(d.stat().st_mode) == 0o700
    assert attachments.read(locs, a) == PNG


@pytest.mark.parametrize(
    ("parts", "code"),
    [
        ((b"hello, a renamed text file",), "not_an_image"),
        ((b"\x89PN",), "not_an_image"),
        ((b"",), "not_an_image"),
        ((PNG, b"\x00" * 100), "attachment_too_large"),
    ],
)
def test_a_refused_upload_leaves_nothing(conn: sqlite3.Connection, locs, parts, code) -> None:  # type: ignore[no-untyped-def]
    from rubban.store import repo

    cid = db_conversation(conn)
    with pytest.raises(repo.AttachmentError) as e:
        _store(conn, locs, cid, *parts, limit=len(PNG) + 10)
    assert e.value.code == code
    assert _files(locs, cid) == []
    assert conn.execute("SELECT COUNT(*) FROM attachment").fetchone()[0] == 0


def test_an_upload_exactly_at_the_cap_is_kept(conn: sqlite3.Connection, locs) -> None:  # type: ignore[no-untyped-def]
    from rubban.service import attachments

    assert attachments.MAX_BYTES == 10 * 1024 * 1024
    cid = db_conversation(conn)
    a = _store(conn, locs, cid, PNG, b"\x00" * 10, limit=len(PNG) + 10)
    assert a.size == len(PNG) + 10


def test_a_failed_insert_removes_the_file(conn: sqlite3.Connection, locs) -> None:  # type: ignore[no-untyped-def]
    from rubban.store import repo

    cid = db_conversation(conn)
    for _ in range(repo.UNSENT_PER_USER):
        _store(conn, locs, cid, PNG)
    with pytest.raises(repo.AttachmentError) as e:
        _store(conn, locs, cid, PNG)
    assert e.value.code == "upload_quota"
    assert len(_files(locs, cid)) == repo.UNSENT_PER_USER  # the refused one's file is gone


def _age(conn: sqlite3.Connection, aid: str, hours: float, column: str = "uploaded_at") -> None:
    from datetime import UTC, datetime, timedelta

    then = (datetime.now(UTC) - timedelta(hours=hours)).isoformat(timespec="milliseconds")
    conn.execute(f"UPDATE attachment SET {column} = ? WHERE id = ?", (then, aid))


def test_unsent_uploads_go_after_24_hours(conn: sqlite3.Connection, locs) -> None:  # type: ignore[no-untyped-def]
    import os
    import time

    from rubban.service import attachments
    from rubban.store import repo

    cid = db_conversation(conn)
    old, recent, reserved, stale_reserved = (_store(conn, locs, cid, PNG) for _ in range(4))
    for a in (old, reserved, stale_reserved):
        _age(conn, a.id, 25)
    _age(conn, recent.id, 23)
    repo.reserve_attachments(conn, [reserved.id, stale_reserved.id], conversation_id=cid,
                             user_id="owner")  # fmt: skip
    _age(conn, stale_reserved.id, 2, "reserved_at")
    stray = locs.attachments / cid / "0190-no-row.png"  # an upload cut short before its row
    fresh_stray = locs.attachments / cid / ".0190-in-flight.tmp"
    stray.write_bytes(PNG)
    fresh_stray.write_bytes(PNG)
    past = time.time() - 2 * 3600
    os.utime(stray, (past, past))
    gone = locs.attachments / "no-such-conversation"
    gone.mkdir(mode=0o700)
    os.utime(gone, (past, past))
    # A reservation older than an hour goes back first, so a day-old one goes with the rest.
    assert attachments.sweep_unsent(conn, locs) == 2
    for a in (old, stale_reserved):
        assert repo.get_attachment(conn, a.id) is None
        assert not attachments.path_of(locs, a).exists()
    for a in (recent, reserved):
        assert attachments.path_of(locs, a).exists()
    assert repo.get_attachment(conn, reserved.id).state == "sending"  # type: ignore[union-attr]
    assert not stray.exists() and fresh_stray.exists() and not gone.exists()


def test_retention_removes_only_the_pruned_messages_attachments(
    conn: sqlite3.Connection, locs
) -> None:  # type: ignore[no-untyped-def]
    from rubban.service import attachments
    from rubban.store import repo

    cid = db_conversation(conn)
    sent = []
    for text in ("first", "second"):
        a = _store(conn, locs, cid, PNG)
        repo.reserve_attachments(conn, [a.id], conversation_id=cid, user_id="owner")
        with repo.transaction(conn):
            mid = repo.add_conversation_message(conn, conversation_id=cid, author="user",
                                                text=text, user_id="owner", max_age_days=None,
                                                max_messages=None)  # fmt: skip
            repo.mark_sent(conn, [a.id], message_id=mid)
        sent.append(a)
    unsent = _store(conn, locs, cid, PNG)
    repo.prune_conversation(conn, cid, max_age_days=365, max_messages=1)
    assert attachments.sweep(conn, locs) == 1
    assert repo.get_attachment(conn, sent[0].id) is None
    assert not attachments.path_of(locs, sent[0]).exists()
    for a in (sent[1], unsent):
        assert repo.get_attachment(conn, a.id) is not None and attachments.path_of(locs, a).exists()
    assert attachments.delete_for_conversation(conn, locs, cid) == 2
    assert not (locs.attachments / cid).exists()


def test_clear_record_removes_the_conversations_attachments(conn: sqlite3.Connection, locs) -> None:  # type: ignore[no-untyped-def]
    from rubban.service import plans

    cid, other = db_conversation(conn), db_conversation(conn)
    _store(conn, locs, cid, PNG)
    kept = _store(conn, locs, other, PNG)
    plans.clear_record(conn, locs, cid)
    assert not (locs.attachments / cid).exists()
    assert conn.execute("SELECT id FROM attachment").fetchall()[0]["id"] == kept.id
    assert (locs.attachments / other).exists()


def test_the_retention_sweep_removes_orphaned_attachments(conn: sqlite3.Connection, locs) -> None:  # type: ignore[no-untyped-def]
    from rubban.service import attachments, reconcile
    from rubban.store import repo

    cid = db_conversation(conn)
    a = _store(conn, locs, cid, PNG)
    repo.reserve_attachments(conn, [a.id], conversation_id=cid, user_id="owner")
    with repo.transaction(conn):
        mid = repo.add_conversation_message(conn, conversation_id=cid, author="user", text="x",
                                            user_id="owner", max_age_days=None,
                                            max_messages=None)  # fmt: skip
        repo.mark_sent(conn, [a.id], message_id=mid)
    conn.execute("DELETE FROM room_message WHERE id = ?", (mid,))  # pruned elsewhere
    reconcile.sweep_retention(conn, locs)
    assert repo.get_attachment(conn, a.id) is None and not attachments.path_of(locs, a).exists()


# --- 008: usage samples, daily rows and the plan windows (data-model.md, research U4) -------

USID = "6f1c2a9e-3b4d-4c5e-8f70-1a2b3c4d5e6f"
SAMPLE: dict[str, object] = {
    "model": "claude-opus-5-5", "effort": "high", "version": "2.1.306", "cost": 0.5,
    "lines_added": 10, "lines_removed": 2, "duration_ms": 60_000, "context_size": 200_000,
    "context_tokens": 48_000, "context_pct": 24, "cur_input": 5, "cur_output": 60,
    "cur_cache_write": 300, "cur_cache_read": 47_000, "five_pct": 40,
    "five_resets_at": 1_900_000_000, "week_pct": 12, "week_resets_at": 1_900_500_000,
}  # fmt: skip


def _bound(
    conn: sqlite3.Connection, sid: str = USID, member: str | None = "api"
) -> tuple[str, str]:
    from rubban.store import repo

    lid = _launch(conn, member)
    cid = repo.create_conversation(conn, workspace="alpha", member=member, folder="/f",
                                   claude_session_id=sid, bound_source="launch_flag")  # fmt: skip
    repo.link_launch(conn, lid, cid, sid)
    return lid, cid


def _days(conn: sqlite3.Connection, sid: str = USID) -> list[tuple[object, ...]]:
    return [tuple(r) for r in conn.execute(
        "SELECT day, model, utc_offset_min, cost_usd, lines_added, at FROM usage_daily"
        " WHERE session_id = ? ORDER BY day, model", (sid,))]  # fmt: skip


def test_v14_migrates_a_v13_database_with_its_data(tmp_path: Path) -> None:
    from rubban.store import repo

    conn = db.connect(tmp_path / "rubban.sqlite")
    lid = _launch(conn)
    undo_v14(conn)
    conn.execute("PRAGMA user_version=13")
    db.migrate(conn)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    launch = repo.get_launch(conn, lid)
    assert launch is not None and launch.statusline is None  # started_before (U6)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"usage_sample", "usage_daily", "plan_usage"} <= tables
    pk = [r["name"] for r in sorted(conn.execute("PRAGMA table_info(usage_daily)"),
                                    key=lambda r: r["pk"]) if r["pk"]]  # fmt: skip
    assert pk == ["session_id", "day", "model"]
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(usage_sample)")}
    assert {"session_id", "launch_id", "conversation_id", "at", "baseline", "cost_usd",
            "five_resets_at", "cur_cache_read"} <= cols  # fmt: skip
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE launch_record SET statusline = 'sometimes' WHERE id = ?", (lid,))
    for state in ("installed", "too_old", "owner_off", "owner_unsupported", "managed"):
        conn.execute("UPDATE launch_record SET statusline = ? WHERE id = ?", (state, lid))
    with pytest.raises(sqlite3.IntegrityError):  # one row only
        conn.execute("INSERT INTO plan_usage (id, at) VALUES (2, ?)", (db.now(),))


def test_record_usage_keeps_the_newest_sample_daily_rows_and_the_plan(
    conn: sqlite3.Connection,
) -> None:
    from rubban.store import repo

    lid, cid = _bound(conn)
    assert repo.record_usage(conn, lid, USID, SAMPLE, "2026-01-01T10:00:00.000+00:00",
                             branch_first=False, local=UTC)  # fmt: skip
    s = repo.usage_for_session(conn, USID)
    assert s is not None and (s.launch_id, s.conversation_id, s.baseline) == (lid, cid, False)
    assert (s.model, s.cost_usd, s.context_tokens, s.five_pct, s.cur_cache_read) == (
        "claude-opus-5-5",
        0.5,
        48_000,
        40,
        47_000,
    )
    later = SAMPLE | {"cost": 0.9, "lines_added": 15}
    repo.record_usage(conn, lid, USID, later, "2026-01-01T11:00:00.000+00:00",
                      branch_first=False, local=UTC)  # fmt: skip
    older = SAMPLE | {"cost": 0.1}  # a late arrival never takes the newest's place
    repo.record_usage(conn, lid, USID, older, "2026-01-01T09:00:00.000+00:00",
                      branch_first=False, local=UTC)  # fmt: skip
    assert repo.usage_for_session(conn, USID).cost_usd == 0.9  # type: ignore[union-attr]
    assert _days(conn) == [("2026-01-01", "claude-opus-5-5", 0, 0.9, 15,
                            "2026-01-01T11:00:00.000+00:00")]  # fmt: skip
    switched = later | {"model": "claude-haiku-4-5", "cost": 1.0}  # a model switch, same day
    repo.record_usage(conn, lid, USID, switched, "2026-01-01T12:00:00.000+00:00",
                      branch_first=False, local=UTC)  # fmt: skip
    repo.record_usage(conn, lid, USID, switched | {"cost": 1.2}, "2026-01-02T08:00:00.000+00:00",
                      branch_first=False, local=UTC)  # fmt: skip
    # Amounts, not totals (U5): each row holds what its model added that day.
    assert [(d[0], d[1], d[3]) for d in _days(conn)] == [
        ("2026-01-01", "claude-haiku-4-5", pytest.approx(0.1)),
        ("2026-01-01", "claude-opus-5-5", pytest.approx(0.9)),
        ("2026-01-02", "claude-haiku-4-5", pytest.approx(0.2))]  # fmt: skip
    plan = repo.plan_usage(conn)
    assert plan is not None and (plan.launch_id, plan.five_pct, plan.week_resets_at) == (
        lid,
        40,
        1_900_500_000,
    )
    # A sample without plan windows leaves them as they were; one without cumulative values
    # adds no daily row.
    repo.record_usage(conn, lid, USID, {"model": "claude-haiku-4-5", "context_pct": 30},
                      "2026-01-03T08:00:00.000+00:00", branch_first=False, local=UTC)  # fmt: skip
    assert repo.plan_usage(conn) == plan
    assert len(_days(conn)) == 3
    s = repo.usage_for_session(conn, USID)
    # A counter the reading lacks keeps its last value: the next amount is measured from it.
    assert s is not None and s.context_pct == 30 and s.cost_usd == 1.2


def _amounts(conn: sqlite3.Connection, sid: str = USID) -> dict[tuple[str, str], float]:
    return {(d[0], d[1]): d[3] for d in _days(conn, sid)}  # type: ignore[misc]


def test_a_switch_back_to_a_model_adds_to_its_own_row(conn: sqlite3.Connection) -> None:
    """A -> B -> A the same day: each model's row gets only its own increases (U5)."""
    from rubban.store import repo

    lid, _cid = _bound(conn)
    for hour, model, cost in ((9, "opus", 1.0), (10, "haiku", 1.5), (11, "opus", 2.5)):
        repo.record_usage(conn, lid, USID, {"model": model, "cost": cost},
                          f"2026-01-01T{hour:02}:00:00.000+00:00", branch_first=False,
                          local=UTC)  # fmt: skip
    assert _amounts(conn) == {("2026-01-01", "opus"): pytest.approx(2.0),
                              ("2026-01-01", "haiku"): pytest.approx(0.5)}  # fmt: skip


def test_a_branchs_first_reading_is_its_baseline(conn: sqlite3.Connection) -> None:
    """A fork may carry its parent's total: $10 first, then $12, is $2 (U5)."""
    from rubban.store import repo

    lid, _cid = _bound(conn)
    repo.record_usage(conn, lid, USID, {"model": "m", "cost": 10.0},
                      "2026-01-01T09:00:00.000+00:00", branch_first=True, local=UTC)  # fmt: skip
    repo.record_usage(conn, lid, USID, {"model": "m", "cost": 12.0},
                      "2026-01-01T10:00:00.000+00:00", branch_first=True, local=UTC)  # fmt: skip
    assert _amounts(conn) == {("2026-01-01", "m"): pytest.approx(2.0)}


def test_a_branchs_baseline_is_per_counter(conn: sqlite3.Connection) -> None:
    """A branch's first reading with only the model, then the inherited $10: that first cost
    is still its baseline (0), and $12 next adds $2 (U5, per counter)."""
    from rubban.store import repo

    lid, _cid = _bound(conn)
    for hour, usage in ((8, {"model": "m"}), (9, {"model": "m", "cost": 10.0}),
                        (10, {"model": "m", "cost": 12.0, "lines_added": 7}),
                        (11, {"model": "m", "cost": 12.0, "lines_added": 9})):  # fmt: skip
        repo.record_usage(conn, lid, USID, usage, f"2026-01-01T{hour:02}:00:00.000+00:00",
                          branch_first=True, local=UTC)  # fmt: skip
    assert _amounts(conn) == {("2026-01-01", "m"): pytest.approx(2.0)}
    lines = conn.execute("SELECT lines_added FROM usage_daily").fetchone()[0]
    assert lines == 2  # 7 was the baseline of that counter too


def test_a_counter_that_goes_down_starts_a_new_epoch(conn: sqlite3.Connection) -> None:
    from rubban.store import repo

    lid, _cid = _bound(conn)
    for hour, cost in ((9, 3.0), (10, 1.0), (11, 1.5)):
        repo.record_usage(conn, lid, USID, {"model": "m", "cost": cost},
                          f"2026-01-01T{hour:02}:00:00.000+00:00", branch_first=False,
                          local=UTC)  # fmt: skip
    assert _amounts(conn) == {("2026-01-01", "m"): pytest.approx(4.5)}  # 3 + 1 + 0.5


def test_a_resumed_session_continues_and_a_clear_starts_at_zero(conn: sqlite3.Connection) -> None:
    """The same session id over two launches continues its counters; /clear's new id has its
    own (U1)."""
    from rubban.store import repo

    lid, cid = _bound(conn)
    repo.record_usage(conn, lid, USID, {"model": "m", "cost": 1.0},
                      "2026-01-01T09:00:00.000+00:00", branch_first=False, local=UTC)  # fmt: skip
    resumed = _launch(conn, "api")
    repo.link_launch(conn, resumed, cid, USID)
    repo.record_usage(conn, resumed, USID, {"model": "m", "cost": 1.4},
                      "2026-01-02T09:00:00.000+00:00", branch_first=False, local=UTC)  # fmt: skip
    assert _amounts(conn) == {("2026-01-01", "m"): 1.0, ("2026-01-02", "m"): pytest.approx(0.4)}
    cleared = "0b7c1d2e-3f40-4a5b-9c6d-7e8f90a1b2c3"
    repo.record_usage(conn, resumed, cleared, {"model": "m", "cost": 0.3},
                      "2026-01-02T10:00:00.000+00:00", branch_first=False, local=UTC)  # fmt: skip
    assert _amounts(conn, cleared) == {("2026-01-02", "m"): 0.3}


def test_a_daily_row_is_the_hosts_local_day_with_its_offset(conn: sqlite3.Connection) -> None:
    from datetime import timedelta, timezone

    from rubban.store import repo

    lid, _cid = _bound(conn)
    repo.record_usage(conn, lid, USID, SAMPLE, "2026-01-01T22:30:00.000+00:00",
                      branch_first=False, local=timezone(timedelta(hours=3)))  # fmt: skip
    assert [(d[0], d[2]) for d in _days(conn)] == [("2026-01-02", 180)]


def test_unbound_sessions_are_kept_without_a_conversation(conn: sqlite3.Connection) -> None:
    from rubban.store import repo

    lid, _cid = _bound(conn)
    other = "0b7c1d2e-3f40-4a5b-9c6d-7e8f90a1b2c3"
    repo.record_usage(conn, lid, other, SAMPLE, db.now(), branch_first=False)
    s = repo.usage_for_session(conn, other)
    assert s is not None and s.conversation_id is None and s.launch_id == lid
    row = conn.execute("SELECT conversation_id, workspace, member FROM usage_daily"
                       " WHERE session_id = ?", (other,)).fetchone()  # fmt: skip
    assert tuple(row) == (None, "alpha", "api")
    assert not repo.record_usage(conn, "no-such-launch", other, SAMPLE, db.now(),
                                 branch_first=False)  # fmt: skip


def test_a_branch_launchs_first_sample_is_a_baseline(conn: sqlite3.Connection) -> None:
    from rubban.store import repo

    lid, _cid = _bound(conn)
    repo.record_usage(conn, lid, USID, SAMPLE, "2026-01-01T10:00:00.000+00:00",
                      branch_first=True)  # fmt: skip
    repo.record_usage(conn, lid, USID, SAMPLE, "2026-01-01T11:00:00.000+00:00",
                      branch_first=False)  # fmt: skip
    assert repo.usage_for_session(conn, USID).baseline is True  # type: ignore[union-attr]


def test_record_usage_is_all_or_nothing(conn: sqlite3.Connection) -> None:
    from rubban.store import repo

    lid, _cid = _bound(conn)
    conn.execute("CREATE TEMP TRIGGER no_plan BEFORE INSERT ON plan_usage"
                 " BEGIN SELECT RAISE(ABORT, 'planted'); END")  # fmt: skip
    with pytest.raises(sqlite3.IntegrityError):
        repo.record_usage(conn, lid, USID, SAMPLE, db.now(), branch_first=False)
    assert repo.usage_for_session(conn, USID) is None and _days(conn) == []


def test_usage_rows_go_with_the_conversations_clear(conn: sqlite3.Connection, locs) -> None:  # type: ignore[no-untyped-def]
    from rubban.service import plans
    from rubban.store import repo

    lid, cid = _bound(conn)
    other_sid = "0b7c1d2e-3f40-4a5b-9c6d-7e8f90a1b2c3"
    other_lid, other_cid = _bound(conn, other_sid, member="web")
    repo.record_usage(conn, other_lid, other_sid, SAMPLE, "2026-01-01T09:00:00.000+00:00",
                      branch_first=False)  # fmt: skip
    repo.record_usage(conn, lid, USID, SAMPLE, "2026-01-01T10:00:00.000+00:00",
                      branch_first=False)  # fmt: skip
    assert repo.plan_usage(conn).launch_id == lid  # type: ignore[union-attr]
    plans.clear_record(conn, locs, cid)
    assert repo.usage_for_session(conn, USID) is None and _days(conn) == []
    plan = repo.plan_usage(conn)  # account-wide: the windows stay, the link to it goes
    assert plan is not None and plan.launch_id is None and plan.five_pct == 40
    assert repo.usage_for_session(conn, other_sid) is not None  # another's rows stay
    assert len(_days(conn, other_sid)) == 1
    assert other_cid != cid


def test_a_reading_from_the_future_is_kept_as_received_now(conn: sqlite3.Connection) -> None:
    """A reading time ahead of the service's clock is clamped to now (review): a skewed or
    forged time never makes every later, true reading look older and be ignored."""
    from datetime import datetime

    from rubban.store import repo

    lid, _cid = _bound(conn)
    before = datetime.fromisoformat(db.now())
    repo.record_usage(conn, lid, USID, {"model": "m", "cost": 1.0},
                      "2999-01-01T10:00:00.000+00:00", branch_first=False)  # fmt: skip
    s = repo.usage_for_session(conn, USID)
    assert s is not None
    assert before <= datetime.fromisoformat(s.at) <= datetime.fromisoformat(db.now())
    repo.record_usage(conn, lid, USID, {"model": "m", "cost": 1.5}, db.now(), branch_first=False)
    assert repo.usage_for_session(conn, USID).cost_usd == 1.5  # type: ignore[union-attr]


def test_a_sessions_earlier_readings_join_its_conversation_once_bound(
    conn: sqlite3.Connection,
) -> None:
    """Readings recorded before the launch's session binding was known get its conversation
    when it is (review): the first binding, a /clear session and a late past session alike."""
    from rubban.store import repo

    def owner(sid: str) -> set[object]:
        rows = conn.execute("SELECT conversation_id FROM usage_daily WHERE session_id = ?"
                            " UNION ALL SELECT conversation_id FROM usage_sample"
                            " WHERE session_id = ?", (sid, sid))  # fmt: skip
        return {r[0] for r in rows}

    lid = _launch(conn)
    first = repo.create_conversation(conn, workspace="alpha", member="api", folder="/f")
    repo.link_launch(conn, lid, first)  # Rubban could not choose the id: a placeholder
    repo.record_usage(conn, lid, USID, SAMPLE, db.now(), branch_first=False)
    assert owner(USID) == {None}
    assert repo.bind_launch_session(conn, lid, USID) == first
    assert owner(USID) == {first}
    cleared, past = "0b7c1d2e-3f40-4a5b-9c6d-7e8f90a1b2c3", "1b7c1d2e-3f40-4a5b-9c6d-7e8f90a1b2c3"
    after = repo.create_conversation(conn, workspace="alpha", member="api", folder="/f")
    repo.record_usage(conn, lid, cleared, SAMPLE, db.now(), branch_first=False)
    assert repo.open_launch_session(conn, lid, after, cleared)
    assert owner(cleared) == {after}
    older = repo.create_conversation(conn, workspace="alpha", member="api", folder="/f")
    repo.record_usage(conn, lid, past, SAMPLE, db.now(), branch_first=False)
    repo.add_past_launch_session(conn, lid, older, past, db.now())
    assert owner(past) == {older}
    # A row that already has a conversation keeps it.
    repo.add_past_launch_session(conn, lid, first, past, db.now())
    assert owner(past) == {older}


# --- 007: schema v15 (data-model.md; research W1, W6, W9.6) -----------------------------------


def test_v15_checks_launch_record_and_its_child_tables_only(tmp_path: Path) -> None:
    """Review: after the rebuild, the foreign keys of launch_record and of the tables that point
    at it are checked, not the whole database: a dangling row elsewhere does not stop the
    migration, one in a child table does, named in the error, and it rolls back whole."""
    conn = db.connect(tmp_path / "rubban.sqlite")
    _launch(conn)
    undo_v15(conn)
    conn.execute("PRAGMA user_version=14")
    conn.execute("PRAGMA foreign_keys=OFF")
    conn.execute("INSERT INTO lifecycle_event (id, conversation_id, at, kind, source)"
                 " VALUES ('e1', 'no-conversation', ?, 'started', 'cli')", (db.now(),))  # fmt: skip
    conn.execute("INSERT INTO observation (id, launch_id, source, kind, received_at)"
                 " VALUES ('o1', 'no-launch', 'tmux', 'pane_alive', ?)", (db.now(),))  # fmt: skip
    conn.execute("PRAGMA foreign_keys=ON")
    with pytest.raises(sqlite3.IntegrityError, match=r"in table observation point at no row"):
        db.migrate(conn)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 14  # rolled back whole
    conn.execute("DELETE FROM observation WHERE id = 'o1'")
    db.migrate(conn)  # the dangling lifecycle_event row is not launch_record's business
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION


def test_v15_migrates_a_v14_database_with_its_data(tmp_path: Path) -> None:
    """The launch_record rebuild keeps every row, column and index, and every table that points
    at it keeps its rows: nothing cascades, nothing is set to NULL (foreign keys are off only
    while the table is rebuilt, and on again after)."""
    from rubban.store import repo

    conn = db.connect(tmp_path / "rubban.sqlite")
    lid = _launch(conn)
    conn.execute(
        "UPDATE launch_record SET statusline = 'installed', ended_by = 'board', exited_at = ?,"
        " cwd = '/w/api', hook_token_hash = 'h', permission_mode = 'plan', board_origin = 1"
        " WHERE id = ?",
        (db.now(), lid),
    )
    cid = repo.create_conversation(conn, workspace="alpha", member="api", folder="/f",
                                   claude_session_id=USID, bound_source="launch_flag")  # fmt: skip
    repo.link_launch(conn, lid, cid, USID)
    repo.record_usage(conn, lid, USID, SAMPLE, db.now(), branch_first=False)
    repo.add_observation(conn, launch_id=lid, source="hook:x", kind="session_started")
    before = conn.execute("SELECT * FROM launch_record WHERE id = ?", (lid,)).fetchone()
    counts = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
              for t in ("usage_sample", "usage_daily", "plan_usage", "observation",
                        "launch_conversation")}  # fmt: skip
    undo_v15(conn)
    conn.execute("PRAGMA user_version=14")
    db.migrate(conn)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    after = conn.execute("SELECT * FROM launch_record WHERE id = ?", (lid,)).fetchone()
    assert dict(after) == dict(before)
    for table, n in counts.items():
        assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == n, table
    assert conn.execute("SELECT launch_id FROM plan_usage").fetchone()[0] == lid
    indexes = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'index'"
        " AND tbl_name = 'launch_record'")}  # fmt: skip
    assert {"launch_ws", "launch_claude"} <= indexes
    assert not conn.execute("PRAGMA foreign_key_check").fetchall()
    # The new kind, and nothing else.
    conn.execute("UPDATE launch_record SET kind = 'partner_shell' WHERE id = ?", (lid,))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE launch_record SET kind = 'helper' WHERE id = ?", (lid,))
    with pytest.raises(sqlite3.IntegrityError):  # 008's statusline CHECK is kept
        conn.execute("UPDATE launch_record SET statusline = 'sometimes' WHERE id = ?", (lid,))
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"settings_change", "file_version", "file_note", "file_mark"} <= tables
    assert "launch_record_v15" not in tables
    # Foreign keys still hold on the rebuilt table.
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO card_view (user_id, launch_id, last_opened_at)"
                     " VALUES ('nobody', 'no-launch', ?)", (db.now(),))  # fmt: skip


def test_a_rebuild_that_breaks_a_foreign_key_is_rolled_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """007 review I1: a rebuild runs with foreign keys off, so nothing stops a faulty copy from
    leaving rows that point nowhere. The migration checks every key before it commits and
    rolls the whole version back on any such row."""
    from rubban.store import repo

    conn = db.connect(tmp_path / "rubban.sqlite")
    lid = _launch(conn)
    repo.add_observation(conn, launch_id=lid, source="hook:x", kind="session_started")
    undo_v15(conn)
    conn.execute("PRAGMA user_version=14")
    broken = db._MIGRATIONS[15].replace(  # pyright: ignore[reportPrivateUsage]
        "statusline FROM launch_record;", "statusline FROM launch_record WHERE 0;"
    )
    assert broken != db._MIGRATIONS[15]  # pyright: ignore[reportPrivateUsage]
    monkeypatch.setitem(db._MIGRATIONS, 15, broken)  # pyright: ignore[reportPrivateUsage]
    with pytest.raises(sqlite3.IntegrityError, match="foreign_key_check"):
        db.migrate(conn)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 14
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert conn.execute("SELECT id FROM launch_record").fetchall()[0][0] == lid  # kept
    assert not conn.execute("PRAGMA foreign_key_check").fetchall()
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "settings_change" not in tables and "launch_record_v15" not in tables


def test_v15_checks(conn: sqlite3.Connection) -> None:
    from rubban.store import repo

    cid = db_conversation(conn)
    vid = repo.record_file_version(conn, cid, "out/a.png", 1, 10)
    assert vid is not None
    with pytest.raises(sqlite3.IntegrityError):  # one row per (conversation, rel, mtime, size)
        conn.execute("INSERT INTO file_version (id, conversation_id, rel, mtime_ns, size,"
                     " first_seen_at) VALUES ('x', ?, 'out/a.png', 1, 10, ?)",
                     (cid, db.now()))  # fmt: skip
    good = {"x_pct": 10.0, "y_pct": 20.0, "kind": "image", "text": "ok", "state": "unsent",
            "sent_at": None}  # fmt: skip
    for bad in ({"x_pct": 100.5}, {"y_pct": -1.0}, {"kind": "audio"}, {"text": ""},
                {"text": "x" * 1001}, {"state": "gone"}, {"state": "sent"},
                {"sent_at": db.now()}):  # fmt: skip
        row = good | bad
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO file_note (id, conversation_id, rel, version_id, state, kind, x_pct,"
                " y_pct, text, author, created_at, sent_at)"
                " VALUES (?, ?, 'out/a.png', ?, ?, ?, ?, ?, ?, 'u', ?, ?)",
                (db.new_id(), cid, vid, row["state"], row["kind"], row["x_pct"], row["y_pct"],
                 row["text"], db.now(), row["sent_at"]),
            )  # fmt: skip
    with pytest.raises(sqlite3.IntegrityError):  # a note names a recorded version
        conn.execute(
            "INSERT INTO file_note (id, conversation_id, rel, version_id, kind, x_pct, y_pct,"
            " text, author, created_at) VALUES ('n', ?, 'out/a.png', 'nope', 'image', 1, 1,"
            " 't', 'u', ?)",
            (cid, db.now()),
        )
    repo.set_mark(conn, cid, vid, "approved", "u")
    repo.set_mark(conn, cid, vid, "changes", "u")  # one mark per version: replaced
    assert [m.mark for m in repo.file_marks(conn, cid).values()] == ["changes"]
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE file_mark SET mark = 'maybe'")


def test_versions_are_capped_and_annotated_ones_are_never_evicted(
    conn: sqlite3.Connection,
) -> None:
    """W9.6: at most MAX_VERSIONS per (conversation, path), oldest first, except a version that
    has notes or a mark; the newest one is always kept. Notes reference the version's id."""
    from rubban.store import repo

    cid = db_conversation(conn)
    first = repo.record_file_version(conn, cid, "a.png", 1, 1, at="2026-10-01T00:00:00.001+00:00")
    second = repo.record_file_version(conn, cid, "a.png", 2, 1, at="2026-10-01T00:00:00.002+00:00")
    assert first and second
    assert repo.record_file_version(conn, cid, "a.png", 1, 1) == first  # seen again: the same row
    note = repo.add_file_note(conn, version_id=first, kind="image", x_pct=1, y_pct=2, t_ms=None,
                              page=None, text="keep me", author="u")  # fmt: skip
    assert note.version_id == first and note.rel == "a.png" and note.state == "unsent"
    repo.set_mark(conn, cid, second, "approved", "u")
    for i in range(3, 30):
        repo.record_file_version(conn, cid, "a.png", i, 1,
                                 at=f"2026-10-01T00:00:{i:02d}.000+00:00")  # fmt: skip
    kept = repo.file_versions(conn, cid)
    assert len(kept) == repo.MAX_VERSIONS
    ids = [v.id for v in kept]
    assert first in ids and second in ids  # annotated: never evicted
    assert [v.mtime_ns for v in kept][-1] == 29  # the newest stays
    assert [v.mtime_ns for v in kept][2:] == list(range(12, 30))  # the oldest others went
    other = repo.record_file_version(conn, cid, "b.png", 1, 1)  # per path
    assert other and len(repo.file_versions(conn, cid, "b.png")) == 1


def test_the_newest_version_stays_when_every_older_one_is_annotated(
    conn: sqlite3.Connection,
) -> None:
    from rubban.store import repo

    cid = db_conversation(conn)
    for i in range(repo.MAX_VERSIONS):
        vid = repo.record_file_version(conn, cid, "a.png", i, 1,
                                       at=f"2026-10-01T00:00:{i:02d}.000+00:00")  # fmt: skip
        assert vid
        repo.set_mark(conn, cid, vid, "approved", "u")
    newest = repo.record_file_version(conn, cid, "a.png", 99, 1)
    assert newest and newest in [v.id for v in repo.file_versions(conn, cid)]
    assert len(repo.file_versions(conn, cid)) == repo.MAX_VERSIONS + 1


def test_notes_reserve_release_send_and_their_limit(conn: sqlite3.Connection) -> None:
    """W9.9: a Send reserves a version's unsent notes at once (a second finds none); a refusal
    gives them back; delivery marks them sent with the time. At most MAX_UNSENT per file."""
    from rubban.store import repo

    cid = db_conversation(conn)
    v1 = repo.record_file_version(conn, cid, "a.png", 1, 1)
    v2 = repo.record_file_version(conn, cid, "a.png", 2, 1)
    assert v1 and v2

    def add(vid: str, text: str) -> repo.FileNote:
        return repo.add_file_note(conn, version_id=vid, kind="image", x_pct=50, y_pct=50,
                                  t_ms=None, page=None, text=text, author="u")  # fmt: skip

    a, b, c = add(v1, "a"), add(v1, "b"), add(v2, "c")
    taken = repo.reserve_file_notes(conn, cid, v1)
    assert [n.id for n in taken] == [a.id, b.id]
    assert repo.reserve_file_notes(conn, cid, v1) == []  # a second Send finds nothing
    with pytest.raises(repo.NoteError) as exc:
        repo.update_file_note(conn, a.id, text="changed")
    assert exc.value.code == "note_sent"
    assert repo.release_file_notes(conn, [a.id, b.id]) == 2
    assert {n.state for n in repo.file_notes(conn, cid, version_id=v1)} == {"unsent"}
    taken = repo.reserve_file_notes(conn, cid, v1)
    repo.mark_file_notes_sent(conn, [n.id for n in taken])
    sent = repo.file_notes(conn, cid, version_id=v1)
    assert {n.state for n in sent} == {"sent"} and all(n.sent_at for n in sent)
    assert repo.release_file_notes(conn, [a.id]) == 0  # a sent note never goes back
    with pytest.raises(repo.NoteError):
        repo.delete_file_note(conn, a.id)
    assert repo.get_file_note(conn, c.id).state == "unsent"  # type: ignore[union-attr]
    # A reservation the service left (stopped mid-send) goes back at start.
    repo.reserve_file_notes(conn, cid, v2)
    assert repo.release_sending_file_notes(conn) == 1
    # The unsent limit is per file (all of its versions), sent ones not counted.
    for i in range(repo.MAX_UNSENT - 1):
        add(v2, f"n{i}")
    with pytest.raises(repo.NoteError) as exc:
        add(v1, "one too many")
    assert exc.value.code == "too_many_notes"


def test_settings_changes_are_recorded_newest_first(conn: sqlite3.Connection) -> None:
    from rubban.store import repo

    repo.add_settings_change(conn, "alpha", "tools.files", True, "u1",
                             at="2026-10-01T00:00:00.000+00:00")  # fmt: skip
    repo.add_settings_change(conn, "alpha", "tools.files", False, "u1",
                             at="2026-10-02T00:00:00.000+00:00")  # fmt: skip
    repo.add_settings_change(conn, "beta", "show_cost", True, "u1")
    rows = repo.settings_changes(conn, "alpha")
    assert [(r.key, r.value, r.user_id) for r in rows] == [
        ("tools.files", False, "u1"), ("tools.files", True, "u1")]  # fmt: skip


def test_clear_record_removes_versions_notes_and_marks(conn: sqlite3.Connection, locs) -> None:  # type: ignore[no-untyped-def]
    from rubban.service import plans
    from rubban.store import repo

    cid, other = db_conversation(conn), db_conversation(conn)
    for c in (cid, other):
        vid = repo.record_file_version(conn, c, "a.png", 1, 1)
        assert vid
        repo.add_file_note(conn, version_id=vid, kind="image", x_pct=1, y_pct=1, t_ms=None,
                           page=None, text="private words", author="u")  # fmt: skip
        repo.set_mark(conn, c, vid, "approved", "u")
    plans.clear_record(conn, locs, cid)
    for table in ("file_version", "file_note", "file_mark"):
        rows = conn.execute(f"SELECT conversation_id FROM {table}").fetchall()
        assert [r[0] for r in rows] == [other], table


def test_retention_takes_the_versions_of_pruned_replies_and_expires_notes_and_marks(
    conn: sqlite3.Connection,
) -> None:
    """When retention prunes messages, a version only a pruned reply named goes, unless it has
    notes or a mark; notes and marks older than ``max_age_days`` expire. No row is left
    pointing at nothing."""
    from datetime import UTC, datetime, timedelta

    from rubban.store import repo

    cid = db_conversation(conn)
    old = (datetime.now(UTC) - timedelta(days=40)).isoformat()
    recent = (datetime.now(UTC) - timedelta(days=1)).isoformat()

    def message(at: str) -> str:
        return repo.add_conversation_message(conn, conversation_id=cid, author="agent",
                                             text="reply", max_age_days=None, max_messages=None,
                                             created_at=at)  # fmt: skip

    gone, kept = message(old), message(recent)
    plain = repo.record_file_version(conn, cid, "a.png", 1, 1, message_id=gone, at=old)
    noted = repo.record_file_version(conn, cid, "a.png", 2, 1, message_id=gone, at=old)
    marked = repo.record_file_version(conn, cid, "a.png", 3, 1, message_id=gone, at=old)
    fresh_note = repo.record_file_version(conn, cid, "a.png", 4, 1, message_id=gone, at=old)
    named = repo.record_file_version(conn, cid, "b.png", 1, 1, message_id=kept, at=recent)
    assert plain and noted and marked and fresh_note and named
    note_args = {"kind": "image", "x_pct": 1, "y_pct": 1, "t_ms": None, "page": None,
                 "author": "u"}  # fmt: skip
    old_note = repo.add_file_note(conn, version_id=noted, text="old", at=old, **note_args)
    new_note = repo.add_file_note(conn, version_id=fresh_note, text="new", at=recent,
                                  **note_args)  # fmt: skip
    repo.set_mark(conn, cid, marked, "approved", "u")
    conn.execute("UPDATE file_mark SET at = ? WHERE version_id = ?", (old, marked))
    repo.set_mark(conn, cid, named, "changes", "u")
    assert repo.prune_conversation(conn, cid, max_age_days=30, max_messages=100) == 1
    left = {v.id for v in repo.file_versions(conn, cid)}
    # The pruned reply's versions went once nothing kept them; a recent note keeps its own.
    assert left == {fresh_note, named}
    assert {n.id for n in repo.file_notes(conn, cid)} == {new_note.id}
    assert old_note.id not in {r[0] for r in conn.execute("SELECT id FROM file_note")}
    assert set(repo.file_marks(conn, cid)) == {named}
    for table in ("file_note", "file_mark"):  # nothing points at a version that went
        assert not conn.execute(
            f"SELECT 1 FROM {table} t WHERE NOT EXISTS"
            " (SELECT 1 FROM file_version v WHERE v.id = t.version_id)"
        ).fetchall(), table


def test_retention_never_deletes_a_note_being_sent(conn: sqlite3.Connection) -> None:
    """Review: a note past the age limit while its Send is typing it stays, with its version;
    once given back (or sent), the next sweep decides as for any other."""
    from datetime import UTC, datetime, timedelta

    from rubban.store import repo

    cid = db_conversation(conn)
    old = (datetime.now(UTC) - timedelta(days=40)).isoformat()
    vid = repo.record_file_version(conn, cid, "a.png", 1, 1, at=old)
    assert vid
    note = repo.add_file_note(conn, version_id=vid, text="old", at=old, kind="image", x_pct=1,
                              y_pct=1, t_ms=None, page=None, author="u")  # fmt: skip
    assert [n.id for n in repo.reserve_file_notes(conn, cid, vid)] == [note.id]  # sending
    repo.prune_conversation(conn, cid, max_age_days=30, max_messages=100)
    assert [n.id for n in repo.file_notes(conn, cid)] == [note.id]
    assert {v.id for v in repo.file_versions(conn, cid)} == {vid}
    repo.release_file_notes(conn, [note.id])
    repo.prune_conversation(conn, cid, max_age_days=30, max_messages=100)
    assert repo.file_notes(conn, cid) == [] and repo.file_versions(conn, cid) == []


# --- 010: schema v16, the user's palette (plan.md) --------------------------------------------


def test_v16_migrates_a_v15_database_keeping_every_user(tmp_path: Path) -> None:
    """Every user row survives with its data and reads Ember; only the three palettes fit."""
    conn = db.connect(tmp_path / "rubban.sqlite")
    _user(conn, "ana")
    conn.execute("UPDATE board_user SET theme = 'dark', locale = 'ar' WHERE id = 'ana'")
    _user(conn, "bo")
    before = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM board_user")}
    undo_v16(conn)
    conn.execute("PRAGMA user_version=15")
    assert "palette" not in {r["name"] for r in conn.execute("PRAGMA table_info(board_user)")}
    db.migrate(conn)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    after = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM board_user")}
    assert after == before
    assert {r["palette"] for r in after.values()} == {"ember"}
    col = next(r for r in conn.execute("PRAGMA table_info(board_user)") if r["name"] == "palette")
    assert col["notnull"] == 1 and col["dflt_value"] == "'ember'"
    for ok in ("ember", "slate", "candy", "pop", "matrix", "tide"):
        conn.execute("UPDATE board_user SET palette = ? WHERE id = 'ana'", (ok,))
    for bad in ("Ember", "", "neon", None):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("UPDATE board_user SET palette = ? WHERE id = 'ana'", (bad,))
    assert conn.execute("SELECT palette FROM board_user WHERE id = 'ana'").fetchone()[0] == "tide"


def test_a_broken_v16_rolls_back_and_keeps_every_user(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A v16 that fails part way (here: a planted bad statement after the column is added)
    leaves the database at v15, with no palette column and every user row as it was."""
    conn = db.connect(tmp_path / "rubban.sqlite")
    _user(conn, "ana")
    undo_v16(conn)
    conn.execute("PRAGMA user_version=15")
    before = [dict(r) for r in conn.execute("SELECT * FROM board_user")]
    good = db._MIGRATIONS[16]  # pyright: ignore[reportPrivateUsage]
    broken = good + "\n    UPDATE board_user SET palette = 'neon';\n"
    monkeypatch.setitem(db._MIGRATIONS, 16, broken)  # pyright: ignore[reportPrivateUsage]
    with pytest.raises(sqlite3.IntegrityError):
        db.migrate(conn)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 15
    assert "palette" not in {r["name"] for r in conn.execute("PRAGMA table_info(board_user)")}
    assert [dict(r) for r in conn.execute("SELECT * FROM board_user")] == before


def test_v26_keeps_every_choice_and_turns_the_halo_on(tmp_path: Path) -> None:
    """014 FR-031: palette, theme and comic survive; every user gets the halo on; Matrix fits."""
    conn = db.connect(tmp_path / "rubban.sqlite")
    _user(conn, "ana")
    conn.execute("UPDATE board_user SET palette = 'candy', comic = 1, theme = 'dark'"
                 " WHERE id = 'ana'")  # fmt: skip
    _user(conn, "bo")
    undo_v26(conn)
    conn.execute("PRAGMA user_version=25")
    before = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM board_user")}
    db.migrate(conn)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION == 26
    after = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM board_user")}
    assert {k: v.pop("halo") for k, v in after.items()} == {"ana": 1, "bo": 1}
    assert after == before
    conn.execute("UPDATE board_user SET palette = 'matrix', halo = 0 WHERE id = 'bo'")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE board_user SET halo = 2 WHERE id = 'bo'")


def test_v17_keeps_every_launch_and_adds_the_mode_event(tmp_path: Path) -> None:
    """010 review: the hook event that reported a permission mode is kept; a v16 launch keeps
    its mode and reads no event (its badge then says "hook", as before)."""
    from rubban.store import repo

    conn = db.connect(tmp_path / "rubban.sqlite")
    lid = repo.record_launch(
        conn, workspace="demo", member="api", kind="member_session", tmux_session="rub_demo_api",
        tmux_window="claude", argv=["claude"], settings_path=None,
    )  # fmt: skip
    repo.set_permission_mode(conn, lid, "auto", "2026-10-21T10:00:00.000+00:00")
    undo_v17(conn)
    conn.execute("PRAGMA user_version=16")
    before = dict(conn.execute("SELECT * FROM launch_record WHERE id = ?", (lid,)).fetchone())
    db.migrate(conn)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION == 26
    after = dict(conn.execute("SELECT * FROM launch_record WHERE id = ?", (lid,)).fetchone())
    assert after.pop("permission_mode_event") is None and after.pop("session_name") is None
    assert after.pop("roster_hash") is None
    assert after == before
    repo.set_permission_mode(conn, lid, "auto", None, "PreToolUse")
    got = repo.get_launch(conn, lid)
    assert got is not None and got.permission_mode_event == "PreToolUse"


def test_v18_adds_the_console_record_and_keeps_every_launch(tmp_path: Path) -> None:
    """009 FR-006: the console record arrives empty beside everything already kept; a run line
    has its argument list and a refused one only its reason, which the table itself enforces."""
    from rubban.store import repo

    conn = db.connect(tmp_path / "rubban.sqlite")
    lid = repo.record_launch(
        conn, workspace="demo", member="api", kind="member_session", tmux_session="rub_demo_api",
        tmux_window="claude", argv=["claude"], settings_path=None,
    )  # fmt: skip
    before = dict(conn.execute("SELECT * FROM launch_record WHERE id = ?", (lid,)).fetchone())
    undo_v18(conn)
    conn.execute("PRAGMA user_version=17")
    db.migrate(conn)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION == 26
    after = conn.execute("SELECT * FROM launch_record WHERE id = ?", (lid,)).fetchone()
    assert dict(after) == before
    assert repo.console_lines(conn) == []
    ran = repo.record_console_line(
        conn, user_id="u1", address="127.0.0.1", workspace="demo", target="demo",
        argv=["status", "-w", "demo"],
    )  # fmt: skip
    repo.finish_console_line(conn, ran, 3)
    repo.record_console_line(
        conn, user_id="u1", address="127.0.0.1", workspace="demo", reason="not_rub"
    )
    lines = repo.console_lines(conn)
    assert [(x.outcome, x.argv, x.exit_code, x.reason, x.command) for x in lines] == [
        ("refused", None, None, "not_rub", None),
        ("ran", ["status", "-w", "demo"], 3, None, None),
    ]
    with pytest.raises(sqlite3.IntegrityError):  # a refused line never keeps an argument list
        conn.execute(
            "INSERT INTO console_line (id, at, address, outcome, argv, reason)"
            " VALUES ('x', '2026-10-22', 'local', 'refused', '[\"ls\"]', 'not_rub')"
        )
    with pytest.raises(ValueError):
        repo.record_console_line(conn, user_id=None, address="local", workspace=None)


# --- 011: schema v19 (tickets) and v20 (several claims per folder), data-model.md ---


def _conv(conn: sqlite3.Connection, ws: str, member: str | None, at: str, **kw: object) -> str:
    from rubban.store import repo

    return repo.create_conversation(
        conn, workspace=ws, member=member, folder=f"/w/{member or 'lead'}", at=at,
        **kw,  # pyright: ignore[reportArgumentType]
    )  # fmt: skip


def _tickets(conn: sqlite3.Connection) -> dict[str, tuple[str, int, str]]:
    rows = conn.execute(
        "SELECT c.id, t.workspace, t.number, c.thread_ref FROM conversation c"
        " JOIN ticket t ON t.id = c.ticket_id"
    ).fetchall()
    return {r["id"]: (r["workspace"], r["number"], r["thread_ref"]) for r in rows}


def test_v19_gives_every_conversation_a_ticket(conn: sqlite3.Connection) -> None:
    """research R10: oldest first; a plan member and an after-/clear conversation join their
    origin's ticket; everything else (a branch included) starts its own; numbers per project."""
    t = "2026-10-0{}T10:00:00.000+00:00"
    lead = _conv(conn, "alpha", None, t.format(1), title="Pricing page", title_source="user")
    web = _conv(conn, "alpha", "web", t.format(2), origin="plan_member", origin_id=lead)
    api = _conv(conn, "alpha", "api", t.format(3), title="api work")
    clear = _conv(conn, "alpha", "api", t.format(4), origin="after_clear", origin_id=api)
    branch = _conv(conn, "alpha", "api", t.format(5), origin="branch", origin_id=api,
                   state="archived")  # fmt: skip
    beta = _conv(conn, "beta", "api", t.format(6))
    conn.execute("UPDATE conversation SET ticket_id = NULL, thread_ref = ''")
    conn.execute("DELETE FROM ticket_agent")
    conn.execute("DELETE FROM ticket")
    db.migrate_v19_data(conn)
    got = _tickets(conn)
    assert got[lead] == ("alpha", 1, "") and got[web] == ("alpha", 1, "web")
    assert got[api] == ("alpha", 2, "") and got[clear] == ("alpha", 2, "api-2")
    assert got[branch] == ("alpha", 3, "") and got[beta] == ("beta", 1, "")
    first = conn.execute("SELECT * FROM ticket WHERE workspace = 'alpha' AND number = 1").fetchone()
    assert (first["title"], first["title_source"], first["title_settled"]) == (
        "Pricing page", "user", 1)  # fmt: skip
    assert first["started_agent"] == "" and first["state"] == "open"
    roster = conn.execute(
        "SELECT agent, added_how FROM ticket_agent WHERE ticket_id = ? ORDER BY agent",
        (first["id"],),
    ).fetchall()
    assert [(r["agent"], r["added_how"]) for r in roster] == [("", "migrated"), ("web", "migrated")]
    third = conn.execute("SELECT state FROM ticket WHERE workspace = 'alpha' AND number = 3")
    assert third.fetchone()["state"] == "archived"  # all its conversations archived
    counters = dict(conn.execute("SELECT workspace, next_number FROM ticket_counter").fetchall())
    assert counters == {"alpha": 4, "beta": 2}
    db.migrate_v19_data(conn)  # safe to run again
    assert _tickets(conn) == got


def test_v19_checks(conn: sqlite3.Connection) -> None:
    def bad(sql: str, *args: object) -> None:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(sql, args)

    now = db.now()
    ins = ("INSERT INTO ticket (id, workspace, number, title_source, state, started_agent,"
           " created_at, last_activity_at) VALUES (?, 'a', ?, ?, ?, '', ?, ?)")  # fmt: skip
    conn.execute(ins, ("t1", 1, "session", "open", now, now))
    bad(ins, "t2", 1, "session", "open", now, now)  # number reused in the project
    bad(ins, "t3", 0, "session", "open", now, now)
    bad(ins, "t4", 2, "guessed", "open", now, now)
    bad(ins, "t5", 2, "user", "deleted", now, now)
    bad("UPDATE ticket SET title = ? WHERE id = 't1'", "x" * 201)
    bad("UPDATE ticket SET title_replies = 4 WHERE id = 't1'")
    bad("INSERT INTO ticket_agent (ticket_id, agent, added_at, added_by, added_how)"
        " VALUES ('t1', 'api', ?, 'session', 'started')", now)  # fmt: skip
    bad("INSERT INTO ticket_event (id, ticket_id, at, kind, source) VALUES"
        " ('e', 't1', ?, 'title_guessed', 'cli')", now)  # fmt: skip
    lid = _launch(conn, None)
    req = ("INSERT INTO agent_request (id, ticket_id, agent, launch_id, requested_at)"
           " VALUES (?, 't1', 'api', ?, ?)")  # fmt: skip
    conn.execute(req, ("r1", lid, now))
    bad(req, "r2", lid, now)  # one pending request per agent
    bad("UPDATE agent_request SET state = 'approved' WHERE id = 'r1'")  # decided needs a time


def test_v20_lets_a_folder_hold_up_to_its_limit(conn: sqlite3.Connection) -> None:
    from rubban.store import repo

    a, b, c = (_conv(conn, "alpha", "api", db.now()) for _ in range(3))
    l1, l2, l3 = _launch(conn), _launch(conn), _launch(conn)
    with repo.transaction(conn):
        repo.claim_folder(conn, folder="/f", conversation_id=a, launch_id=l1, limit=2)
    with repo.transaction(conn):
        repo.claim_folder(conn, folder="/f", conversation_id=b, launch_id=l2, limit=2)
    with pytest.raises(repo.FolderHeld) as e, repo.transaction(conn):
        repo.claim_folder(conn, folder="/f", conversation_id=c, launch_id=l3, limit=2)
    assert e.value.holders == (a, b) and e.value.holder == a
    assert repo.folder_holders(conn, "/f") == [a, b]
    repo.release_claim(conn, l1)
    with repo.transaction(conn):
        repo.claim_folder(conn, folder="/f", conversation_id=c, launch_id=l3, limit=2)
    assert repo.folder_holders(conn, "/f") == [b, c]


def test_v20_one_running_thread_per_agent_in_a_ticket(conn: sqlite3.Connection) -> None:
    from rubban.store import repo

    a, b, other = (_conv(conn, "alpha", "api", db.now()) for _ in range(3))
    now = db.now()
    for tid in ("t1", "t2"):
        conn.execute(
            "INSERT INTO ticket (id, workspace, number, started_agent, created_at,"
            " last_activity_at) VALUES (?, 'alpha', ?, '', ?, ?)",
            (tid, int(tid[1]), now, now),
        )
    conn.execute("UPDATE conversation SET ticket_id = 't1', thread_ref = ? WHERE id = ?",
                 ("api", a))  # fmt: skip
    conn.execute("UPDATE conversation SET ticket_id = 't1', thread_ref = ? WHERE id = ?",
                 ("api-2", b))  # fmt: skip
    conn.execute("UPDATE conversation SET ticket_id = 't2', thread_ref = '' WHERE id = ?",
                 (other,))  # fmt: skip
    l1, l2, l3 = _launch(conn), _launch(conn), _launch(conn)
    with repo.transaction(conn):
        repo.claim_folder(conn, folder="/f", conversation_id=a, launch_id=l1, limit=3)
    with pytest.raises(repo.AlreadyInTicket) as e, repo.transaction(conn):
        repo.claim_folder(conn, folder="/g", conversation_id=b, launch_id=l2, limit=3)
    assert e.value.holder == a
    with repo.transaction(conn):  # another ticket's thread of the same member: alongside
        repo.claim_folder(conn, folder="/f", conversation_id=other, launch_id=l3, limit=3)


# --- 012: schema v21 (projects and agents from the board), data-model.md ---


def test_v21_migrates_a_v20_database_with_its_data(tmp_path: Path) -> None:
    """The 012 tables arrive empty beside everything kept; a v20 roster entry reads not removed,
    a v20 launch has no roster hash and a v20 settings change no known source."""
    from rubban.store import repo

    conn = db.connect(tmp_path / "rubban.sqlite")
    lid = _launch(conn)
    tid = repo.create_ticket(conn, workspace="alpha", prefix="AL", started_agent="api").id
    repo.add_settings_change(conn, "alpha", "tools.files", True, "u1")
    undo_v21(conn)
    conn.execute("PRAGMA user_version=20")
    launch_before = dict(
        conn.execute("SELECT * FROM launch_record WHERE id = ?", (lid,)).fetchone()
    )
    roster_before = [dict(r) for r in conn.execute("SELECT * FROM ticket_agent")]
    db.migrate(conn)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION == 26
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert set(V21_TABLES) <= tables
    for table in V21_TABLES:
        assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
    launch = dict(conn.execute("SELECT * FROM launch_record WHERE id = ?", (lid,)).fetchone())
    assert launch.pop("roster_hash") is None and launch == launch_before
    roster = [dict(r) for r in conn.execute("SELECT * FROM ticket_agent")]
    assert [r.pop("removed") for r in roster] == [0] and roster == roster_before
    assert roster_before[0]["ticket_id"] == tid
    change = conn.execute("SELECT source FROM settings_change").fetchone()
    assert change["source"] is None  # recorded before v21: where from is not known


def test_v22_keeps_closed_tickets_as_not_recorded(tmp_path: Path) -> None:
    """013: a ticket closed or archived before outcomes reads ``not_recorded`` (never a guess),
    an open one none; every event is kept in its order."""
    from rubban.store import repo

    conn = db.connect(tmp_path / "rubban.sqlite")
    ids = [repo.create_ticket(conn, workspace="alpha", prefix="AL", started_agent="").id
           for _ in range(3)]  # fmt: skip
    repo.set_ticket_state(conn, ids[1], "closed", source="cli", user_id=None)
    repo.set_ticket_state(conn, ids[2], "archived", source="board", user_id="u1")
    conn.execute("DELETE FROM ticket_event WHERE kind = 'outcome_set'")  # no such event before 22
    undo_v22(conn)
    conn.execute("PRAGMA user_version=21")
    events = [tuple(r) for r in conn.execute("SELECT id, kind FROM ticket_event ORDER BY rowid")]
    db.migrate(conn)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION == 26
    got = [repo.require_ticket(conn, t) for t in ids]
    assert [t.outcome for t in got] == [None, "not_recorded", "not_recorded"]
    assert [t.outcome_source for t in got] == [None, "migrated", "migrated"]
    assert got[1].outcome_at == got[1].closed_at
    assert [tuple(r) for r in conn.execute("SELECT id, kind FROM ticket_event ORDER BY rowid")
            ] == events  # fmt: skip
    repo.add_ticket_event(conn, ids[0], "close_suggested", "rubban")  # the new CHECKs hold
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_v21_checks(conn: sqlite3.Connection) -> None:
    """Each CHECK of data-model.md refuses what it names; the good row beside it is kept."""

    def bad(sql: str, *args: object) -> None:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(sql, args)

    now = db.now()
    scan = "INSERT INTO scan_folder (path, source, added_at) VALUES (?, ?, ?)"
    conn.execute(scan, ("/w/a", "board", now))
    conn.execute(scan, ("/w/b", "cli", now))
    bad(scan, "/w/c", "api", now)
    bad(scan, "/w/a", "cli", now)  # one row per folder
    token = ("INSERT INTO setup_token (id, token_hash, issued_at, expires_at)"
             " VALUES (?, ?, ?, ?)")  # fmt: skip
    conn.execute(token, (1, b"h", now, now))
    bad(token, 2, b"h", now, now)  # at most one setup token
    bad(token, 1, b"h", now, now)
    obs = ("INSERT INTO folder_observation (workspace, agent, state, signals, inherited,"
           " seen_before, observed_at) VALUES ('alpha', ?, ?, '[]', '[]', ?, ?)")  # fmt: skip
    for i, state in enumerate(("present", "missing", "unreadable", "refused")):
        conn.execute(obs, (f"m{i}", state, "unknown", now))
    bad(obs, "x", "gone", "unknown", now)
    bad(obs, "y", "present", "maybe", now)
    bad(obs, "m0", "present", "yes", now)  # one per agent
    lid = _launch(conn)
    tid = "t1"
    conn.execute(
        "INSERT INTO ticket (id, workspace, number, started_agent, created_at, last_activity_at)"
        " VALUES (?, 'alpha', 1, 'api', ?, ?)",
        (tid, now, now),
    )
    conn.execute(
        "INSERT INTO ticket_agent (ticket_id, agent, added_at, added_by, added_how)"
        " VALUES (?, 'api', ?, 'start', 'started')",
        (tid, now),
    )
    bad("UPDATE ticket_agent SET removed = 2 WHERE ticket_id = ?", tid)
    conn.execute("UPDATE ticket_agent SET removed = 1 WHERE ticket_id = ?", (tid,))
    conn.execute("UPDATE launch_record SET roster_hash = 'abc' WHERE id = ?", (lid,))
    bad("INSERT INTO settings_change (id, workspace, key, value, at, source)"
        " VALUES ('c', 'alpha', 'member.add', '\"api\"', ?, 'tmux')", now)  # fmt: skip
    bad("INSERT INTO agent_alias (workspace, old_name, agent_id, renamed_at)"
        " VALUES ('alpha', 'api', NULL, ?)", now)  # fmt: skip


# --- 012: agent names across renames and removals, scan folders (research T1, R1, R9) ---

# Every text column of the schema, classified. A column that holds an agent's name is rewritten
# by a rename (NAME_COLUMNS); every other one never holds a name Rubban gave it: ids, times,
# enums, paths, hashes, and text kept exactly as typed (a message, a note, a typed command).
# A new column fails test_every_text_column_is_classified until it is put in one of the two.
NAME_COLUMNS = {
    ("launch_record", c) for c in ("member", "session_name", "tmux_session", "tmux_window", "argv")
} | {
    ("conversation", "member"), ("conversation", "thread_ref"),
    ("conversation", "title"),  # a migrated conversation is titled with its member's name
    ("room_message", "thread"), ("room_message", "mentions"),
    ("search_doc", "member"), ("search_doc", "text"),  # the migrated title's index row
    ("saved_prompt", "member"), ("usage_daily", "member"),
    ("ticket", "started_agent"), ("ticket", "title"), ("ticket_agent", "agent"),
    ("ticket_event", "agent"), ("agent_request", "agent"), ("folder_observation", "agent"),
    ("settings_change", "value"),  # e.g. partner_opened, member.edit
}  # fmt: skip
NOT_NAMES = {
    "agent_alias": "workspace old_name agent_id renamed_at",  # old_name is the alias itself
    "agent_request": "id ticket_id launch_id state choice requested_at decided_at decided_by",
    "attachment": "id conversation_id launch_id state message_id reserved_at uploaded_by"
    " uploaded_at media_type name",
    "auth_failure": "key locked_until",
    "auth_session": "id user_id token_hash csrf_token created_at expires_at last_seen_at"
    " revoked_at client",
    "board_user": "id username display_name auth_method password_hash external_subject roles"
    " locale theme created_at disabled_at palette",
    "brief_revision": "workspace created_at user_id sha256",
    "card_view": "user_id launch_id last_opened_at",
    "composer_entry": "id user_id launch_id sent_at outcome text",
    "console_line": "id at user_id address workspace target outcome argv reason command",
    "conversation": "id workspace folder worktree title_source state start_mode origin origin_id"
    " claude_session_id bound_at bound_source created_at last_activity_at pruned_at"
    " resume_failed ticket_id",
    "file_mark": "conversation_id rel version_id mark user_id at",
    "file_note": "id conversation_id rel version_id state kind text author created_at sent_at",
    "file_version": "id conversation_id rel first_seen_at message_id",
    "folder_claim": "conversation_id folder launch_id claimed_at",
    "folder_observation": "workspace state signals inherited seen_before observed_at",
    "launch_activation": "launch_id conversation_id from_at to_at",
    "launch_conversation": "launch_id conversation_id claude_session_id from_at to_at",
    "launch_record": "id workspace kind settings_path started_at ended_at claude_session_id cwd"
    " hook_token_hash bound_at launch_mode permission_mode permission_mode_at exited_at ended_by"
    " statusline permission_mode_event roster_hash",
    "lifecycle_event": "id conversation_id at kind user_id source detail",
    "observation": "id launch_id source kind received_at prompt_id origin detail event_id"
    " claude_session_id",
    "pending_dialog": "request_id launch_id fingerprint command seen_at",
    "permission_answer": "id request_id launch_id user_id decision outcome answered_at",
    "pin": "user_id conversation_id pinned_at",
    "plan_review": "id conversation_id user_id reviewed_at target_kind target_ref",
    "plan_usage": "at launch_id",
    "plan_version": "conversation_id sha256 name captured_at",
    "removed_agent": "workspace name agent_id removed_at removed_by",
    "removed_project": "name prefix removed_at removed_by",
    "room_message": "id workspace launch_id author user_id text origin created_at"
    " conversation_id kind",
    "saved_prompt": "id workspace scope label text created_by created_at updated_by updated_at",
    "scan_folder": "path added_by source added_at",
    "search_doc": "kind ref_id conversation_id workspace author created_at",
    "session_lock": "id conversation_id locked_by locked_at unlocked_by unlocked_at",
    "settings_change": "id workspace key user_id at source",
    "setup_token": "token_hash issued_at expires_at used_at",
    "ticket": "id workspace title_source state created_at last_activity_at closed_at"
    # 013: the notes are the user's or the Lead's words, never rewritten by a rename
    " outcome outcome_note outcome_ticket outcome_source outcome_at suggested_outcome"
    " suggested_note suggested_ticket suggested_at",
    "ticket_agent": "ticket_id added_at added_by added_how user_id removed_at",
    "ticket_counter": "workspace",
    "ticket_event": "id ticket_id at kind user_id source detail",
    "ticket_prefix": "prefix workspace first_used_at",
    "usage_daily": "session_id day model conversation_id launch_id workspace at",
    "usage_sample": "session_id launch_id conversation_id at model effort version",
}


def _text_columns(conn: sqlite3.Connection) -> set[tuple[str, str]]:
    out: set[tuple[str, str]] = set()
    tables = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        " AND name NOT LIKE 'record_fts%'"  # the FTS index: derived from search_doc.text
    ).fetchall()
    for (table,) in tables:
        for col in conn.execute(f'PRAGMA table_info("{table}")'):
            if col["type"] in ("TEXT", "BLOB", ""):
                out.add((table, col["name"]))
    return out


def _holds(value: object, name: str) -> bool:
    """A cell holds ``name``: as itself, as a part of a session name, thread or reference
    (``AL-1-backend-2``, ``rub_alpha_backend``), or inside a JSON list or object."""
    if isinstance(value, list | tuple):
        return any(_holds(v, name) for v in value)  # pyright: ignore[reportUnknownVariableType]
    if isinstance(value, dict):
        return any(_holds(v, name) for v in value.values())  # pyright: ignore[reportUnknownVariableType]
    if not isinstance(value, str):
        return False
    if value == name or re.search(rf"(?:^|[-_]){re.escape(name)}(?:[-_]|$)", value):
        return True
    if value[:1] in ("[", "{", '"'):
        try:
            return _holds(json.loads(value), name)
        except ValueError:
            return False
    return False


def _holders(conn: sqlite3.Connection, name: str) -> set[tuple[str, str, int]]:
    """Every (table, column, rowid) whose text holds ``name``, across the whole database."""
    out: set[tuple[str, str, int]] = set()
    for table, column in sorted(_text_columns(conn)):
        for r in conn.execute(f'SELECT rowid, "{column}" FROM "{table}"'):
            if _holds(r[1], name):
                out.add((table, column, r[0]))
    return out


def _agent_records(conn: sqlite3.Connection, ws: str, name: str, prefix: str) -> None:
    """One of everything an agent leaves behind, so every name column holds ``name``."""
    from rubban.store import repo

    ref = f"{prefix}-1-{name}"
    lid = repo.record_launch(
        conn, workspace=ws, member=name, kind="member_session", tmux_session=f"rub_{ws}_{name}",
        tmux_window=ref, argv=["claude", "--name", ref], settings_path=None, cwd="/w/folder",
        session_name=ref,
    )  # fmt: skip
    repo.record_launch(
        conn, workspace=ws, member=name, kind="partner_shell",
        tmux_session=f"rub_{ws}_{name}_partner", tmux_window="shell", argv=["sh"],
        settings_path=None,
    )  # fmt: skip
    repo.create_conversation(conn, workspace=ws, member=name, folder="/w/folder", title=name,
                             title_source="migrated", origin="migrated")  # fmt: skip
    mine = repo.create_ticket(conn, workspace=ws, prefix=prefix, started_agent=name)
    conn.execute("UPDATE ticket SET title = ?, title_source = 'migrated' WHERE id = ?",
                 (name, mine.id))  # fmt: skip
    lead = repo.create_ticket(conn, workspace=ws, prefix=prefix, started_agent="")
    repo.add_to_roster(conn, lead.id, name, added_by="user", added_how="mention", source="board")
    cid = repo.create_conversation(conn, workspace=ws, member=name, folder="/w/folder",
                                   ticket_id=lead.id, thread_ref=f"{name}-2")  # fmt: skip
    repo.link_launch(conn, lid, cid, None)
    repo.add_conversation_message(
        conn, conversation_id=cid, author="user", text="hello", max_age_days=None,
        max_messages=None, launch_id=lid, mentions=(name, "other"),
    )  # fmt: skip
    repo.add_room_message(conn, workspace=ws, launch_id=None, author="user", text="hi",
                          mentions=(name,))  # fmt: skip
    conn.execute(  # a 001 row: its thread is the member's name and no conversation
        "INSERT INTO room_message (id, workspace, thread, author, text, created_at)"
        " VALUES (?, ?, ?, 'agent', 'done', ?)",
        (db.new_id(), ws, name, db.now()),
    )
    repo.add_prompt(conn, workspace=ws, scope="member", member=name, label="go", text="go",
                    user_id="u1")  # fmt: skip
    conn.execute(
        "INSERT INTO usage_daily (session_id, day, utc_offset_min, conversation_id, launch_id,"
        " workspace, member, at) VALUES (?, '2026-10-23', 0, ?, ?, ?, ?, ?)",
        (db.new_id(), cid, lid, ws, name, db.now()),
    )
    conn.execute(
        "INSERT INTO agent_request (id, ticket_id, agent, launch_id, requested_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (db.new_id(), mine.id, name, lid, db.now()),
    )
    conn.execute(
        "INSERT INTO folder_observation (workspace, agent, state, signals, inherited,"
        " seen_before, observed_at) VALUES (?, ?, 'present', '[]', '[]', 'unknown', ?)",
        (ws, name, db.now()),
    )
    repo.add_settings_change(conn, ws, "partner_opened", name, "u1")
    repo.add_settings_change(conn, ws, "member.edit", {"member": name, "role": "x"}, "u1",
                             source="cli")  # fmt: skip


def test_every_text_column_is_classified(conn: sqlite3.Connection) -> None:
    """A column added later is either a name column (and the rename below rewrites it) or
    declared not to hold one; it can never be missed silently."""
    declared = NAME_COLUMNS | {(t, c) for t, cols in NOT_NAMES.items() for c in cols.split()}
    assert _text_columns(conn) == declared


def test_a_rename_leaves_no_row_with_the_old_name(conn: sqlite3.Connection) -> None:
    """research R1, SC-009 (data part): every name column of the project moves to the new name
    in one transaction, an alias keeps the old one's links, and another project's agent of the
    same name keeps its own."""
    from rubban.store import repo

    _agent_records(conn, "beta", "backend", "BE")  # another project, same agent name
    baseline = _holders(conn, "backend")
    _agent_records(conn, "alpha", "backend", "AL")
    before = _holders(conn, "backend") - baseline
    assert {(t, c) for t, c, _ in before} == NAME_COLUMNS  # the fixture reaches every column
    assert not _holders(conn, "server")
    repo.rename_agent(conn, "alpha", "backend", "server", "id-1")
    assert _holders(conn, "backend") - baseline == {
        ("agent_alias", "old_name", r[0])
        for r in conn.execute("SELECT rowid FROM agent_alias")
    }  # fmt: skip
    moved = _holders(conn, "server")
    assert {(t, c) for t, c, _ in moved} == NAME_COLUMNS
    assert {r for t, c, r in moved if (t, c) == ("launch_record", "member")} == {
        r for t, c, r in before if (t, c) == ("launch_record", "member")}  # fmt: skip
    rows = conn.execute(
        "SELECT * FROM conversation WHERE workspace = 'alpha' AND member IS NOT NULL"
    ).fetchall()
    assert sorted((r["member"], r["thread_ref"]) for r in rows) == [
        ("server", ""), ("server", "server-2")]  # fmt: skip
    launch = conn.execute(
        "SELECT * FROM launch_record WHERE workspace = 'alpha' AND kind = 'member_session'"
    ).fetchone()
    assert (launch["session_name"], launch["tmux_window"], launch["tmux_session"]) == (
        "AL-1-server", "AL-1-server", "rub_alpha_server")  # fmt: skip
    assert json.loads(launch["argv"]) == ["claude", "--name", "AL-1-server"]
    found = conn.execute(  # the search index follows the migrated title
        "SELECT s.member FROM record_fts f JOIN search_doc s ON s.rowid = f.rowid"
        " WHERE record_fts MATCH 'server' AND s.workspace = 'alpha'"
    ).fetchall()
    assert [r["member"] for r in found] == ["server"]
    assert repo.settings_changes(conn, "alpha")[0].source == "cli"


def test_running_a_rename_again_changes_nothing(conn: sqlite3.Connection) -> None:
    """research R1 recovery: a journal finished on the next run repeats the DB step."""
    from rubban.store import repo

    _agent_records(conn, "alpha", "backend", "AL")
    repo.rename_agent(conn, "alpha", "backend", "server", "id-1")

    def dump() -> dict[str, list[tuple[object, ...]]]:
        tables = [t for (t,) in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'record_fts%'"
            " AND name NOT LIKE 'sqlite_%'")]  # fmt: skip
        return {t: [tuple(r) for r in conn.execute(f'SELECT * FROM "{t}" ORDER BY rowid')]
                for t in tables}  # fmt: skip

    once = dump()
    repo.rename_agent(conn, "alpha", "backend", "server", "id-1")
    assert dump() == once


def test_a_rename_that_fails_part_way_changes_nothing(conn: sqlite3.Connection) -> None:
    """One transaction: a thread suffix the new name would collide with (another member's
    ``server-2`` in the same ticket) stops the rename after rows were already rewritten, and
    every one of them goes back."""
    from rubban.store import repo

    _agent_records(conn, "alpha", "backend", "AL")
    tid = conn.execute("SELECT ticket_id FROM conversation WHERE thread_ref = 'backend-2'")
    repo.create_conversation(conn, workspace="alpha", member="x", folder="/w/x",
                             ticket_id=tid.fetchone()[0], thread_ref="server-2")  # fmt: skip
    before = _holders(conn, "backend")
    with pytest.raises(sqlite3.IntegrityError):
        repo.rename_agent(conn, "alpha", "backend", "server", "id-1")
    assert _holders(conn, "backend") == before
    assert conn.execute("SELECT COUNT(*) FROM agent_alias").fetchone()[0] == 0
    assert not conn.in_transaction


def test_an_alias_resolves_to_the_agents_current_name(conn: sqlite3.Connection) -> None:
    from rubban.store import repo

    _agent_records(conn, "alpha", "backend", "AL")
    repo.rename_agent(conn, "alpha", "backend", "server", "id-1")
    repo.rename_agent(conn, "alpha", "server", "api", "id-1")
    members = {"id-1": "api", "id-2": "web"}
    assert repo.resolve_agent_name(conn, "alpha", "backend", members) == "api"
    assert repo.resolve_agent_name(conn, "alpha", "server", members) == "api"
    assert repo.resolve_agent_name(conn, "alpha", "web", members) == "web"  # no alias: itself
    assert repo.resolve_agent_name(conn, "beta", "backend", members) == "backend"  # per project
    assert repo.resolve_agent_name(conn, "alpha", "backend", {"id-2": "web"}) is None  # gone
    assert repo.name_held(conn, "alpha", "backend") == "alias"
    assert repo.name_held(conn, "alpha", "server") == "alias"
    repo.rename_agent(conn, "alpha", "api", "backend", "id-1")  # its own old name: allowed
    assert repo.resolve_agent_name(conn, "alpha", "api", {"id-1": "backend"}) == "backend"
    assert repo.name_held(conn, "alpha", "backend") == "records"  # the agent's own, current
    assert not {(t, c) for t, c, _ in _holders(conn, "api")} - {("agent_alias", "old_name")}


def test_a_renamed_agents_old_name_is_not_given_to_another(conn: sqlite3.Connection) -> None:
    """FR-017: an old name keeps opening the renamed agent's records, so no other agent of the
    project may take it."""
    from rubban.store import repo

    _agent_records(conn, "alpha", "backend", "AL")
    repo.rename_agent(conn, "alpha", "backend", "server", "id-1")
    assert repo.name_held(conn, "alpha", "backend") == "alias"
    _agent_records(conn, "alpha", "web", "AL")
    with pytest.raises(repo.AgentNameError) as e:
        repo.rename_agent(conn, "alpha", "web", "backend", "id-2")
    assert (e.value.code, e.value.name) == ("name_held", "backend")
    assert repo.name_held(conn, "beta", "backend") is None  # another project's names are free


def test_a_removed_agents_name_is_held_while_its_records_are_kept(
    conn: sqlite3.Connection,
) -> None:
    """FR-017, FR-024: remove, then the same name for a new agent is refused while the removed
    one's records are kept; after they are deleted the name is free and starts with no history."""
    from rubban.store import repo

    assert repo.name_held(conn, "alpha", "backend") is None
    _agent_records(conn, "alpha", "backend", "AL")
    repo.mark_removed_agent(conn, "alpha", "backend", "id-1", removed_by="u1")
    repo.mark_removed_agent(conn, "alpha", "backend", "id-1", removed_by="u2")  # once
    assert [(a.name, a.agent_id, a.removed_by) for a in repo.removed_agents(conn, "alpha")] == [
        ("backend", "id-1", "u1")]  # fmt: skip
    assert repo.name_held(conn, "alpha", "backend") == "removed"
    assert conn.execute("SELECT COUNT(*) FROM folder_observation").fetchone()[0] == 0
    _agent_records(conn, "alpha", "web", "AL")
    with pytest.raises(repo.AgentNameError) as e:  # rename into it: refused, nothing moved
        repo.rename_agent(conn, "alpha", "web", "backend", "id-2")
    assert e.value.code == "name_held"
    assert conn.execute("SELECT COUNT(*) FROM agent_alias").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM conversation WHERE member = 'web'").fetchone()[0]
    # The purge (research R10) deletes its records and then its label; simulated here.
    for sql in ("DELETE FROM folder_claim", "DELETE FROM agent_request",
                "DELETE FROM usage_daily", "DELETE FROM launch_activation",
                "DELETE FROM launch_conversation",
                "DELETE FROM room_message WHERE thread = 'backend' OR mentions LIKE '%backend%'",
                "DELETE FROM search_doc WHERE member = 'backend'",
                "DELETE FROM conversation WHERE member = 'backend'",
                "DELETE FROM ticket WHERE started_agent = 'backend'",
                "DELETE FROM ticket_agent WHERE agent = 'backend'",
                "DELETE FROM ticket_event WHERE agent = 'backend'",
                "DELETE FROM launch_record WHERE member = 'backend'",
                "DELETE FROM saved_prompt WHERE member = 'backend'",
                "DELETE FROM settings_change",
                "DELETE FROM removed_agent"):  # fmt: skip
        conn.execute(sql)
    assert repo.name_held(conn, "alpha", "backend") is None
    assert not _holders(conn, "backend")  # a new agent with the name starts with no history


def test_a_removed_agent_left_in_a_shared_ticket_does_not_hold_its_name(
    conn: sqlite3.Connection,
) -> None:
    """FR-031: after a purge a shared ticket keeps the agent as a removed participant; that row
    is no kept record, so the name is free."""
    from rubban.store import repo

    lead = repo.create_ticket(conn, workspace="alpha", prefix="AL", started_agent="")
    repo.add_to_roster(
        conn, lead.id, "backend", added_by="user", added_how="mention", source="board"
    )
    assert repo.name_held(conn, "alpha", "backend") == "records"
    conn.execute("UPDATE ticket_agent SET removed = 1 WHERE agent = 'backend'")
    assert repo.name_held(conn, "alpha", "backend") is None


@pytest.mark.parametrize("bad", ["", "room"])
def test_a_rename_needs_two_member_names(conn: sqlite3.Connection, bad: str) -> None:
    from rubban.store import repo

    with pytest.raises(repo.AgentNameError) as e:
        repo.rename_agent(conn, "alpha", "backend", bad, "id-1")
    assert e.value.code == "bad_name"
    with pytest.raises(repo.AgentNameError):
        repo.rename_agent(conn, "alpha", bad, "server", "id-1")


def test_a_removed_project_keeps_its_retention_name_and_prefix(conn: sqlite3.Connection) -> None:
    """research R9: its records age with the retention it had; its name and prefix stay
    reserved while the row exists."""
    from rubban.store import repo

    conn.execute(
        "INSERT INTO folder_observation (workspace, agent, state, signals, inherited,"
        " seen_before, observed_at) VALUES ('alpha', '', 'present', '[]', '[]', 'no', ?)",
        (db.now(),),
    )
    repo.mark_removed_project(conn, "alpha", prefix="AL", history_max_age_days=30,
                              history_max_messages=500, removed_by="u1")  # fmt: skip
    repo.mark_removed_project(conn, "alpha", prefix="ZZ", history_max_age_days=1,
                              history_max_messages=1)  # fmt: skip  # once: the first stays
    got = repo.removed_project(conn, "alpha")
    assert got is not None
    assert (got.prefix, got.history_max_age_days, got.history_max_messages, got.removed_by) == (
        "AL", 30, 500, "u1")  # fmt: skip
    assert [p.name for p in repo.removed_projects(conn)] == ["alpha"]
    assert repo.removed_project_holding(conn, name="alpha", prefix="NEW") == got
    assert repo.removed_project_holding(conn, name="other", prefix="al") == got
    assert repo.removed_project_holding(conn, name="other", prefix="OT") is None
    assert repo.removed_project(conn, "beta") is None
    assert conn.execute("SELECT COUNT(*) FROM folder_observation").fetchone()[0] == 0


def test_scan_folders_are_kept_resolved(conn: sqlite3.Connection, tmp_path: Path) -> None:
    """research R7: a scan folder is stored as the folder it resolves to, once."""
    from rubban.store import repo

    real = tmp_path / "code"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real)
    other = tmp_path / "more"
    other.mkdir()
    resolved = repo.canonical_folder(str(real))
    assert repo.add_scan_folder(conn, str(link), source="board", added_by="u1") == resolved
    assert repo.add_scan_folder(conn, str(real), source="cli") == resolved  # already there
    repo.add_scan_folder(conn, str(other), source="cli")
    got = repo.scan_folders(conn)
    assert [(f.path, f.source, f.added_by) for f in got] == [
        (resolved, "board", "u1"), (repo.canonical_folder(str(other)), "cli", None)]  # fmt: skip
    assert repo.inside_scan_folder(conn, str(link / "app")) == resolved
    assert repo.inside_scan_folder(conn, str(real)) == resolved
    assert repo.inside_scan_folder(conn, str(tmp_path / "codex")) is None  # a prefix is no parent
    assert repo.inside_scan_folder(conn, str(tmp_path)) is None
    with pytest.raises(ValueError, match="not_absolute"):
        repo.add_scan_folder(conn, "relative/path", source="cli")
    with pytest.raises(ValueError, match="bad_source"):
        repo.add_scan_folder(conn, str(real), source="tmux")
    assert repo.remove_scan_folder(conn, str(link)) is True  # by any spelling of it
    assert repo.remove_scan_folder(conn, str(link)) is False
    assert [f.path for f in repo.scan_folders(conn)] == [repo.canonical_folder(str(other))]


def test_lifecycle_settings_are_the_data_models_and_say_where_from(
    conn: sqlite3.Connection,
) -> None:
    """FR-028: each change records board or CLI; a lifecycle key outside data-model.md's list
    is refused, so a typo never lands in the record."""
    from rubban.store import repo

    data_model = {
        "member.add", "member.rename", "member.archive", "member.restore", "member.remove",
        "member.relocate", "member.edit", "lead.folder", "lead.inherit", "lead.enabled",
        "lead.model", "lead.remote_control", "lead.detected", "tickets.prefix", "project.create",
        "project.archive", "project.restore", "project.remove", "scan_folder.add",
        "scan_folder.rm"}  # fmt: skip
    assert data_model == repo.LIFECYCLE_SETTINGS
    for key in sorted(repo.LIFECYCLE_SETTINGS):
        repo.add_settings_change(conn, "alpha", key, {"member": "x"}, None, source="cli")
    repo.add_settings_change(conn, "alpha", "tools.files", True, "u1")  # 007's: board
    sources = {c.key: c.source for c in repo.settings_changes(conn, "alpha", limit=100)}
    assert sources == {**dict.fromkeys(repo.LIFECYCLE_SETTINGS, "cli"), "tools.files": "board"}
    for key in ("member.delete", "lead.folders", "lead.remote", "project.rename",
                "scan_folder.list"):  # fmt: skip
        with pytest.raises(ValueError, match="unknown_setting"):
            repo.add_settings_change(conn, "alpha", key, None, None, source="cli")
    with pytest.raises(ValueError, match="bad_source"):
        repo.add_settings_change(conn, "alpha", "member.add", None, None, source="tmux")  # pyright: ignore[reportArgumentType]


def test_012_lead_roster_changed_and_lead_folder_kind(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """FR-036, FR-035 (T024 board fields): a lead card's ``roster_changed`` compares the roster
    recorded at its launch with the project's now (null when unknown); a lead conversation's
    ``lead_folder_kind`` is ``rubban`` or ``chosen``, null for an agent's."""
    from rubban.config import models as cfg
    from rubban.launch import lead
    from rubban.service import live
    from rubban.store import repo

    root = tmp_path / "root"
    api = {"name": "api", "path": str(root / "api")}
    ws = cfg.Workspace.model_validate({"name": "demo", "root": str(root), "members": [api]})

    def launch(kind: str, roster: str | None) -> repo.Launch:
        lid = repo.record_launch(conn, workspace="demo", member=None, kind=kind, tmux_session="s",
                                 tmux_window="w", argv=[], settings_path=None,
                                 roster_hash=roster)  # fmt: skip
        found = repo.get_launch(conn, lid)
        assert found is not None
        return found

    assert live.roster_changed(launch("lead_session", lead.roster_hash(ws)), ws) is False
    assert live.roster_changed(launch("lead_session", "older"), ws) is True
    assert live.roster_changed(launch("lead_session", None), ws) is None
    assert live.roster_changed(launch("member_session", "x"), ws) is None
    chosen = ws.model_copy(update={"lead": ws.lead.model_copy(update={"folder": tmp_path})})
    lead_conv = repo.get_conversation(conn, repo.create_conversation(
        conn, workspace="demo", member=None, folder=None))  # fmt: skip
    agent_conv = repo.get_conversation(conn, repo.create_conversation(
        conn, workspace="demo", member="api", folder=None))  # fmt: skip
    assert lead_conv is not None and agent_conv is not None
    assert live.lead_folder_kind(lead_conv, ws) == "rubban"
    assert live.lead_folder_kind(lead_conv, chosen) == "chosen"
    assert live.lead_folder_kind(agent_conv, ws) is None
