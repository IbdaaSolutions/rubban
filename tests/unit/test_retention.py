"""FR-006 / D-23: retention per project and per conversation, applied on write, on read and by
the sweep; it marks the conversation and takes search rows with it (002 T033)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from rubban import paths
from rubban.config import models as cfg
from rubban.store import db, repo, search


def ago(days: float) -> str:
    return (datetime.now(UTC) - timedelta(days=days)).isoformat(timespec="milliseconds")


@pytest.fixture
def conn(locs: paths.Locations):  # type: ignore[no-untyped-def]
    c = db.connect(locs.database)
    yield c
    c.close()


def _conv(conn) -> str:  # type: ignore[no-untyped-def]
    return repo.create_conversation(conn, workspace="demo", member="api", folder="/w/api")


def _add(conn, cid: str, text: str, at: str, age: int | None = None, count: int | None = None):  # type: ignore[no-untyped-def]
    repo.add_conversation_message(conn, conversation_id=cid, author="agent", text=text,
                                  created_at=at, max_age_days=age, max_messages=count)  # fmt: skip


def test_defaults_match_the_decision() -> None:
    h = cfg.History()
    assert (h.max_age_days, h.max_messages) == (365, 2000)


def test_count_limit_on_write_keeps_the_newest(conn) -> None:  # type: ignore[no-untyped-def]
    cid = _conv(conn)
    for i in range(55):
        _add(conn, cid, f"apple {i}", ago(1 - i / 1e4), 365, 50)
    texts = [m.text for m in repo.conversation_messages(conn, cid).messages]
    assert len(texts) == 50 and texts[0] == "apple 5"
    c = repo.get_conversation(conn, cid)
    assert c is not None and c.pruned_at is not None
    hits = search.search(conn, "apple", workspaces=["demo"], limit=50).hits
    assert all(h.snippet != "apple 0" for h in hits)  # removed text is no longer found


def test_age_limit_applies_on_read_with_no_new_message(conn) -> None:  # type: ignore[no-untyped-def]
    cid = _conv(conn)
    _add(conn, cid, "kept", ago(10))
    _add(conn, cid, "old", ago(40))
    page = repo.conversation_messages(conn, cid, max_age_days=30, max_messages=2000)
    assert [m.text for m in page.messages] == ["kept"]


def test_limits_are_per_conversation_never_shared(conn) -> None:  # type: ignore[no-untyped-def]
    a, b = _conv(conn), _conv(conn)
    for cid in (a, b):
        for i in range(50):
            repo.add_conversation_message(
                conn, conversation_id=cid, author="agent", text=f"m{i}",
                created_at=ago(1 - i / 1e4), max_age_days=365, max_messages=50,
            )  # fmt: skip
    for cid in (a, b):
        assert len(repo.conversation_messages(conn, cid).messages) == 50


def test_unknown_limits_never_delete(conn) -> None:  # type: ignore[no-untyped-def]
    cid = _conv(conn)
    _add(conn, cid, "ancient", ago(4000))
    repo.conversation_messages(conn, cid)  # no limits given: nothing pruned
    assert [m.text for m in repo.conversation_messages(conn, cid).messages] == ["ancient"]


def test_the_sweep_reaches_conversations_nobody_opens(locs: paths.Locations, conn) -> None:  # type: ignore[no-untyped-def]
    """Codex review G003: FR-006's periodic sweep, with each project's own limits."""
    from rubban.service.reconcile import sweep_retention

    w = cfg.Workspace.model_validate({"name": "demo", "root": "/tmp/r", "history": {
        "max_age_days": 30}, "members": [{"name": "api", "path": "/tmp/r/api"}]})  # fmt: skip
    cfg.save_workspace(locs, w)
    cid = _conv(conn)
    _add(conn, cid, "old", ago(40))
    _add(conn, cid, "new", ago(1))
    orphan = repo.create_conversation(conn, workspace="gone", member="x", folder="/w/x")
    _add(conn, orphan, "unknown project", ago(4000))
    assert sweep_retention(conn, locs) == 1
    assert [m.text for m in repo.conversation_messages(conn, cid).messages] == ["new"]
    assert len(repo.conversation_messages(conn, orphan).messages) == 1  # no config: untouched


def test_the_sweep_prunes_usage_rows_by_age_only(locs: paths.Locations, conn) -> None:  # type: ignore[no-untyped-def]
    """008 research U4, U9: daily amounts follow the project's age limit; they hold no text, so
    the message count does not apply. Unbound daily rows of the project go by age too. The
    newest sample per session is the next amount's base and is never pruned by age: it goes
    with its conversation or launch, or the clear (review)."""
    from rubban.service.reconcile import sweep_retention

    w = cfg.Workspace.model_validate({"name": "demo", "root": "/tmp/r", "history": {
        "max_age_days": 30, "max_messages": 50},
        "members": [{"name": "api", "path": "/tmp/r/api"}]})  # fmt: skip
    cfg.save_workspace(locs, w)
    lid = repo.record_launch(conn, workspace="demo", member="api", kind="member_session",
                             tmux_session="s", tmux_window="claude", argv=[],
                             settings_path=None)  # fmt: skip
    cid = _conv(conn)
    sids = {age: f"0b7c1d2e-3f40-4a5b-9c6d-7e8f90a1b2{age:02d}" for age in (1, 40, 41, 50)}
    for age in (1, 40):
        repo.link_launch(conn, lid, cid, sids[age])
    for age, sid in sids.items():  # 41 and 50: never bound to a conversation
        repo.record_usage(conn, lid, sid, {"cost": 1.0, "model": "m"}, ago(age),
                          branch_first=False)  # fmt: skip
    gone_lid = repo.record_launch(conn, workspace="gone", member="x", kind="member_session",
                                  tmux_session="g", tmux_window="claude", argv=[],
                                  settings_path=None)  # fmt: skip
    orphan = "0b7c1d2e-3f40-4a5b-9c6d-7e8f90a1b299"
    repo.record_usage(conn, gone_lid, orphan, {"cost": 1.0}, ago(4000), branch_first=False)
    repo.create_conversation(conn, workspace="gone", member="x", folder="/w/x")
    sweep_retention(conn, locs)
    kept = {r["session_id"] for r in conn.execute("SELECT session_id FROM usage_daily")}
    assert kept == {sids[1], orphan}  # no config for "gone": untouched
    samples = {r["session_id"] for r in conn.execute("SELECT session_id FROM usage_sample")}
    assert samples == {*sids.values(), orphan}
    # A late resume of the 40-day-old session adds only its increase, never its whole total.
    repo.record_usage(conn, lid, sids[40], {"cost": 1.5, "model": "m"}, ago(0),
                      branch_first=False)  # fmt: skip
    (added,) = conn.execute("SELECT cost_usd FROM usage_daily WHERE session_id = ?", (sids[40],))
    assert added[0] == pytest.approx(0.5)


def test_console_record_keeps_only_keep_days(conn) -> None:  # type: ignore[no-untyped-def]
    """009 FR-006: lines older than ``[console] keep_days`` go; newer ones stay."""
    old = repo.record_console_line(conn, user_id=None, address="local", workspace=None,
                                   argv=["status"])  # fmt: skip
    new = repo.record_console_line(conn, user_id=None, address="local", workspace=None,
                                   reason="not_rub")  # fmt: skip
    conn.execute("UPDATE console_line SET at = ? WHERE id = ?", (ago(91), old))
    conn.execute("UPDATE console_line SET at = ? WHERE id = ?", (ago(89), new))
    assert repo.prune_console_lines(conn, 90) == 1
    assert [x.id for x in repo.console_lines(conn)] == [new]
    assert repo.prune_console_lines(conn, 90) == 0


def test_012_a_removed_projects_records_age_out_with_its_retention(  # type: ignore[no-untyped-def]
    conn, locs: paths.Locations
) -> None:
    """FR-024 (research R9): with no project file left, the sweep ages a removed project's
    records by the retention it had when removed; an unknown project is left alone."""
    from rubban.service.reconcile import sweep_retention

    gone = repo.create_conversation(conn, workspace="gone", member="api", folder="/w/api")
    _add(conn, gone, "kept", ago(5))
    _add(conn, gone, "old", ago(40))
    other = repo.create_conversation(conn, workspace="stray", member="api", folder="/w/api")
    _add(conn, other, "old", ago(40))
    repo.mark_removed_project(conn, "gone", prefix="GO", history_max_age_days=30,
                              history_max_messages=2000)  # fmt: skip
    sweep_retention(conn, locs)
    assert [m.text for m in repo.conversation_messages(conn, gone).messages] == ["kept"]
    assert [m.text for m in repo.conversation_messages(conn, other).messages] == ["old"]


def test_012_purge_deletes_only_removed_agents_records(  # type: ignore[no-untyped-def]
    conn, locs: paths.Locations, tmp_path: Path
) -> None:
    """FR-031 (research R10): a removed agent's sole ticket goes whole; in a shared ticket its
    thread goes (search too) and its roster place stays as removed, the other agent's thread
    stays; its alias and removal label go, so its names are free; retention later removes a
    removed agent whose records reached the age limit."""
    from rubban.service.reconcile import sweep_retention
    from rubban.store import reset

    def thread(agent: str, ticket: repo.Ticket, text: str) -> str:
        cid = repo.create_conversation(conn, workspace="demo", member=agent, folder="/w/x",
                                       ticket_id=ticket.id, state="stopped",
                                       thread_ref=f"{ticket.number}-{agent}")  # fmt: skip
        _add(conn, cid, text, ago(1))
        return cid

    with repo.transaction(conn):
        sole = repo.create_ticket(conn, workspace="demo", prefix="DE", started_agent="old")
        shared = repo.create_ticket(conn, workspace="demo", prefix="DE", started_agent="api")
        repo.add_to_roster(conn, shared.id, "old", added_by="user", added_how="mention",
                           source="board")  # fmt: skip
    thread("old", sole, "zebra alone")
    gone = thread("old", shared, "zebra shared")
    kept = thread("api", shared, "giraffe kept")
    conn.execute("INSERT INTO agent_alias (workspace, old_name, agent_id, renamed_at)"
                 " VALUES ('demo', 'older', 'id-old', ?)", (ago(2),))  # fmt: skip
    repo.mark_removed_agent(conn, "demo", "old", "id-old")
    deleted = reset.purge(conn, locs).counts()
    assert deleted == {"agents": 1, "projects": 0, "threads": 2, "tickets": 1, "attachments": 0}
    assert repo.get_conversation(conn, gone) is None and repo.get_conversation(conn, kept)
    assert conn.execute("SELECT count(*) FROM ticket").fetchone()[0] == 1
    roster = {r["agent"]: r["removed"] for r in conn.execute(
        "SELECT agent, removed FROM ticket_agent WHERE ticket_id = ?", (shared.id,))}  # fmt: skip
    assert roster == {"api": 0, "old": 1}
    assert search.search(conn, "zebra", workspaces=["demo"], limit=10).hits == []
    assert repo.name_held(conn, "demo", "old") is None
    assert repo.name_held(conn, "demo", "older") is None
    # Retention: a removed agent whose newest record is older than the age limit goes too.
    root = tmp_path / "root"
    (root / "web").mkdir(parents=True)
    paths.ensure_private_dir(locs.workspaces)
    (locs.workspaces / "demo.toml").write_text(
        f'schema = 1\nname = "demo"\nroot = "{root}"\n[history]\nmax_age_days = 30\n'
        f'[[members]]\nname = "web"\npath = "{root / "web"}"\n'
    )
    cfg.load_workspace(locs.workspaces / "demo.toml")
    repo.mark_removed_agent(conn, "demo", "api", "id-api")
    conn.execute("UPDATE removed_agent SET removed_at = ?", (ago(40),))
    conn.execute("UPDATE conversation SET created_at = ?1, last_activity_at = ?1", (ago(41),))
    sweep_retention(conn, locs)
    assert repo.get_conversation(conn, kept) is None
    assert repo.removed_agents(conn, "demo") == []
