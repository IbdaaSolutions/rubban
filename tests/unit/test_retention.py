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
