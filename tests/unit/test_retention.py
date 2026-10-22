"""FR-006 / D-23: retention per project and per conversation, applied on write, on read and by
the sweep; it marks the conversation and takes search rows with it (002 T033)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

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
