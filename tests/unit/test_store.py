from __future__ import annotations

import json
import sqlite3
import stat
import uuid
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
    )
    repo.set_permission_mode(conn, lid, "plan")
    launch = repo.get_launch(conn, lid)
    assert launch is not None
    assert (launch.launch_mode, launch.brief_revision, launch.board_origin) == ("resume", 2, True)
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
