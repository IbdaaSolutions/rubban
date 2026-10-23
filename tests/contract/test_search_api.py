"""002 US4 (T060): GET /api/v1/search — filters, highlights, scope, refusals; FTS syntax in user
text is plain text; cleared text is no longer found (FR-030, FR-031)."""

from __future__ import annotations

from pathlib import Path

import pytest

from rubban import paths
from rubban.store import repo
from tests.contract.conftest import Env, make_env

KEEP = {"max_age_days": None, "max_messages": None}


@pytest.fixture
def seeded(locs: paths.Locations, tmp_path: Path) -> tuple[Env, str, str]:
    e = make_env(locs, tmp_path)
    a = repo.create_conversation(
        e.board.conn, workspace="demo", member="api", folder="/w/a", state="stopped",
        title="Refund policy", title_source="user",
    )  # fmt: skip
    b = repo.create_conversation(e.board.conn, workspace="demo", member=None, folder="/w/l",
                                 state="stopped")  # fmt: skip
    repo.add_conversation_message(e.board.conn, conversation_id=a, author="user",
                                  user_id=e.owner.id, text="What did we decide about refunds?",
                                  created_at="2026-10-01T10:00:00.000+00:00", **KEEP)  # fmt: skip
    repo.add_conversation_message(e.board.conn, conversation_id=a, author="agent",
                                  text="Refunds are allowed within 30 days.",
                                  created_at="2026-10-02T10:00:00.000+00:00", **KEEP)  # fmt: skip
    repo.add_conversation_message(e.board.conn, conversation_id=b, author="lead",
                                  text="سياسة الاسترداد خلال ثلاثين يوما",
                                  created_at="2026-10-03T10:00:00.000+00:00", **KEEP)  # fmt: skip
    e.login()
    return e, a, b


def test_search_finds_text_and_titles_with_highlights_and_scope(seeded) -> None:  # type: ignore[no-untyped-def]
    e, a, _ = seeded
    body = e.client.get("/api/v1/search", params={"q": "refund"}).json()
    assert body["scope"] == "records_and_titles"
    assert {h["conversation"] for h in body["hits"]} == {a}
    kinds = sorted(h["kind"] for h in body["hits"])
    assert kinds == ["message", "message", "title"]  # prefix match on the last word
    hit = next(h for h in body["hits"] if h["author"] == "agent")
    start, end = hit["excerpt"]["highlights"][0]
    assert hit["excerpt"]["text"][start:end].lower() == "refunds"
    assert hit["title"] == "Refund policy" and hit["project"] == "demo"


def test_arabic_and_filters(seeded) -> None:  # type: ignore[no-untyped-def]
    e, _a, b = seeded
    ar = e.client.get("/api/v1/search", params={"q": "الاسترداد"}).json()["hits"]
    assert [h["conversation"] for h in ar] == [b]
    lead = e.client.get("/api/v1/search", params={"q": "refund", "lead": "1"}).json()["hits"]
    assert lead == []
    mine = e.client.get("/api/v1/search", params={"q": "refund", "author": "me"}).json()["hits"]
    assert [h["author"] for h in mine] == ["user"]
    since_q = {"q": "refund", "since": "2026-10-02T00:00:00"}
    since = e.client.get("/api/v1/search", params=since_q).json()["hits"]
    assert {h["author"] for h in since} == {"agent", None}


def test_refusals_and_operators_as_text(seeded) -> None:  # type: ignore[no-untyped-def]
    e, _a, _b = seeded
    r = e.client.get("/api/v1/search", params={"q": "r"})
    assert (r.status_code, r.json()["error"]["code"]) == (400, "query_too_short")
    for q in ('refunds OR "x"', "NEAR(refunds days)", "title:refund", "refund*"):
        assert e.client.get("/api/v1/search", params={"q": q}).status_code == 200, q
    assert (
        e.client.get("/api/v1/search", params={"q": "refund", "project": "nope"}).status_code == 404
    )
    assert e.client.get("/api/v1/search", params={"q": "refund", "author": "x"}).status_code == 400


def test_cleared_text_is_no_longer_found(seeded) -> None:  # type: ignore[no-untyped-def]
    e, a, _ = seeded
    csrf = e.login()
    r = e.client.delete(f"/api/v1/conversations/{a}/record", headers={"x-rubban-csrf": csrf})
    assert r.status_code == 200 and r.json()["removed"] == 2
    hits = e.client.get("/api/v1/search", params={"q": "refunds"}).json()["hits"]
    assert all(h["kind"] == "title" for h in hits)  # only the title remains


def test_search_needs_sign_in(locs: paths.Locations, tmp_path: Path) -> None:
    e = make_env(locs, tmp_path)
    assert e.client.get("/api/v1/search", params={"q": "refund"}).status_code == 401


def test_search_by_space_keeps_to_that_spaces_projects(  # Codex G006-6, FR-061
    seeded, locs: paths.Locations, tmp_path: Path
) -> None:  # type: ignore[no-untyped-def]
    from rubban.config import models as cfg
    from rubban.config import spaces

    e, a, _ = seeded
    cfg.save_workspace(locs, cfg.Workspace.model_validate({
        "name": "other", "root": str(tmp_path / "o"),
        "members": [{"name": "app", "path": str(tmp_path / "o" / "app")}]}))  # fmt: skip
    c = repo.create_conversation(e.board.conn, workspace="other", member="app", folder="/o",
                                 state="stopped")  # fmt: skip
    repo.add_conversation_message(e.board.conn, conversation_id=c, author="agent",
                                  text="Refunds in the other project.", **KEEP)  # fmt: skip
    spaces.add(locs, "work", "Work")
    spaces.set_projects(locs, "work", ["other"])

    def found(**params: str) -> set[str]:
        r = e.client.get("/api/v1/search", params={"q": "refunds", **params})
        assert r.status_code == 200, r.text
        return {h["conversation"] for h in r.json()["hits"]}

    assert found() == {a, c}
    assert found(space="work") == {c}
    assert found(space="work", project="demo") == set()  # not in that space
    spaces.add(locs, "empty", "Empty")
    assert found(space="empty") == set()
    r = e.client.get("/api/v1/search", params={"q": "refunds", "space": "nope"})
    assert (r.status_code, r.json()["error"]) == (404, {"code": "unknown_space",
                                                         "params": {"name": "nope"}})  # fmt: skip


def test_a_hit_names_its_conversations_reference(seeded) -> None:  # type: ignore[no-untyped-def]
    """011 FR-050: a hit says which conversation (and thread) it is in; none before tickets."""
    e, a, _ = seeded
    with repo.transaction(e.board.conn):
        t = repo.create_ticket(e.board.conn, workspace="demo", prefix="DE", started_agent="")
    e.board.conn.execute("UPDATE conversation SET ticket_id = ?, thread_ref = 'api' WHERE id = ?",
                         (t.id, a))  # fmt: skip
    hits = e.client.get("/api/v1/search", params={"q": "refund"}).json()["hits"]
    assert {h["ref"] for h in hits} == {"DE-1-api"}
    arabic = e.client.get("/api/v1/search", params={"q": "الاسترداد"}).json()["hits"]
    assert [h["ref"] for h in arabic] == [None]  # a conversation with no ticket
