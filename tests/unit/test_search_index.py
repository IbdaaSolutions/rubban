"""Search over kept records and titles (research R9): one content table feeding FTS5, kept in
step by triggers, queried only through the quoting helper."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from rubban.store import db, repo, search

KEEP = {"max_age_days": 365, "max_messages": 2000}


@pytest.fixture
def conn(tmp_path: Path) -> sqlite3.Connection:
    return db.connect(tmp_path / "rubban.sqlite")


def _conv(
    conn: sqlite3.Connection, ws: str = "alpha", member: str | None = "api", **kw: str
) -> str:
    return repo.create_conversation(conn, workspace=ws, member=member, folder="/x", **kw)


def _say(conn: sqlite3.Connection, cid: str, text: str, **kw: object) -> str:
    kw = {**KEEP, **kw}
    return repo.add_conversation_message(conn, conversation_id=cid, author="agent", text=text, **kw)  # type: ignore[arg-type]


def _texts(page: search.SearchPage) -> list[str]:
    return [h.snippet for h in page.hits]


def test_index_shape(conn: sqlite3.Connection) -> None:
    sql = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'record_fts'").fetchone()[0]
    assert "content='search_doc'" in sql
    assert "unicode61 remove_diacritics 0" in sql
    cols = {r["name"]: r for r in conn.execute("PRAGMA table_info(search_doc)")}
    assert cols["rowid"]["type"] == "INTEGER" and cols["rowid"]["pk"] == 1


def test_finds_arabic_words_and_english_prefixes(conn: sqlite3.Connection) -> None:
    cid = _conv(conn)
    _say(conn, cid, "مرحبا بالعالم")
    _say(conn, cid, "Deploying the server now")
    _say(conn, cid, "nothing to see")
    assert search.search(conn, "بالعالم", workspaces=["alpha"]).hits[0].conversation_id == cid
    assert len(search.search(conn, "مرح", workspaces=["alpha"]).hits) == 1  # prefix
    assert len(search.search(conn, "deplo", workspaces=["alpha"]).hits) == 1
    assert len(search.search(conn, "DEPLOYING server", workspaces=["alpha"]).hits) == 1
    assert search.search(conn, "server deplo", workspaces=["alpha"]).hits  # prefix on last only
    assert search.search(conn, "deplo server", workspaces=["alpha"]).hits == []


def test_diacritics_are_kept(conn: sqlite3.Connection) -> None:
    cid = _conv(conn)
    _say(conn, cid, "مَرحبا")
    assert search.search(conn, "مَرح", workspaces=["alpha"]).hits
    assert search.search(conn, "مرح", workspaces=["alpha"]).hits == []  # remove_diacritics 0


def test_title_only_conversations_are_found_and_renames_follow(conn: sqlite3.Connection) -> None:
    cid = _conv(conn)
    repo.rename_conversation(conn, cid, "Payment refactor")
    hit = search.search(conn, "paym", workspaces=["alpha"]).hits
    assert [(h.kind, h.conversation_id) for h in hit] == [("title", cid)]
    repo.rename_conversation(conn, cid, "Ledger cleanup")
    assert search.search(conn, "payment", workspaces=["alpha"]).hits == []
    assert len(search.search(conn, "ledger", workspaces=["alpha"]).hits) == 1
    assert conn.execute("SELECT COUNT(*) FROM search_doc WHERE kind = 'title'").fetchone()[0] == 1


def test_deleting_and_clearing_remove_results(conn: sqlite3.Connection) -> None:
    cid = _conv(conn)
    mid = _say(conn, cid, "alpha bravo")
    _say(conn, cid, "alpha charlie")
    conn.execute("DELETE FROM room_message WHERE id = ?", (mid,))
    assert len(search.search(conn, "alpha", workspaces=["alpha"]).hits) == 1
    assert search.search(conn, "bravo", workspaces=["alpha"]).hits == []
    repo.clear_conversation(conn, cid)
    assert search.search(conn, "alpha", workspaces=["alpha"]).hits == []
    assert conn.execute("SELECT COUNT(*) FROM search_doc WHERE kind = 'message'").fetchone()[0] == 0


def test_retention_removes_search_rows(conn: sqlite3.Connection) -> None:
    cid = _conv(conn)
    _say(conn, cid, "ancient words", created_at="2000-01-01T00:00:00.000+00:00", max_age_days=36500)
    fresh = _say(conn, cid, "fresh words")
    repo.prune_conversation(conn, cid, max_age_days=30, max_messages=100)
    page = search.search(conn, "words", workspaces=["alpha"])
    assert [h.ref_id for h in page.hits] == [fresh]
    assert _texts(page) == ["fresh words"]


def test_user_text_never_becomes_fts_syntax(conn: sqlite3.Connection) -> None:
    cid = _conv(conn)
    _say(conn, cid, 'NOT AND OR NEAR "quoted" a*b col:x (paren) ^start')
    _say(conn, cid, "plain text")
    for q in [
        "NOT",
        "AND",
        "OR",
        "NEAR(a b)",
        '"quoted',
        "a*",
        "col:x",
        "(paren",
        "^start",
        "-plain",
        "text NOT plain",
        '"',
        "*",
        "",
        "   ",
        '""""',
    ]:
        search.search(conn, q, workspaces=["alpha"])  # never raises
    assert len(search.search(conn, "NOT AND", workspaces=["alpha"]).hits) == 1
    assert len(search.search(conn, '"quoted', workspaces=["alpha"]).hits) == 1
    assert len(search.search(conn, "col:x", workspaces=["alpha"]).hits) == 1
    assert search.search(conn, "text NOT plain", workspaces=["alpha"]).hits == []
    assert search.search(conn, "*", workspaces=["alpha"]).hits == []


def test_quote_helper() -> None:
    assert search.fts_query("hello wor") == '"hello" "wor"*'
    assert search.fts_query('say "hi"') == '"say" """hi"""*'
    assert search.fts_query("  ") is None
    assert search.fts_query("- * :") is None
    assert search.fts_query("NEAR") == '"NEAR"*'


def test_filters(conn: sqlite3.Connection) -> None:
    a = _conv(conn, "alpha", "api")
    lead = _conv(conn, "alpha", None)
    b = _conv(conn, "beta", "api")
    repo.add_conversation_message(
        conn, conversation_id=a, author="user", user_id="u1", text="k1", **KEEP
    )
    repo.add_conversation_message(
        conn, conversation_id=a, author="user", user_id="u2", text="k1", **KEEP
    )
    _say(conn, a, "k1", created_at="2026-01-01T00:00:00.000+00:00")
    repo.add_conversation_message(conn, conversation_id=lead, author="lead", text="k1", **KEEP)
    _say(conn, b, "k1")

    def n(**kw: object) -> int:
        return len(search.search(conn, "k1", **kw).hits)  # type: ignore[arg-type]

    assert n(workspaces=["alpha"]) == 4
    assert n(workspaces=["alpha", "beta"]) == 5
    assert n(workspaces=[]) == 0
    assert n(workspaces=["alpha"], member="api") == 3
    assert n(workspaces=["alpha"], lead_only=True) == 1
    assert n(workspaces=["alpha"], author="me", user_id="u1") == 1
    assert n(workspaces=["alpha"], author="agent") == 2
    assert n(workspaces=["alpha"], since="2026-06-01T00:00:00.000+00:00") == 3
    assert n(workspaces=["alpha"], until="2026-06-01T00:00:00.000+00:00") == 1
    with pytest.raises(ValueError):
        search.search(conn, "k1", workspaces=["alpha"], author="me")  # needs user_id


def test_cursor_paging(conn: sqlite3.Connection) -> None:
    cid = _conv(conn)
    for i in range(120):
        _say(
            conn, cid, f"needle {i}", created_at=f"2026-10-01T10:00:{i // 2:02d}.{i % 2:03d}+00:00"
        )
    seen: list[str] = []
    page = search.search(conn, "needle", workspaces=["alpha"])
    assert len(page.hits) == search.PAGE == 50
    while True:
        seen += [h.ref_id for h in page.hits]
        if page.next_cursor is None:
            break
        page = search.search(conn, "needle", workspaces=["alpha"], cursor=page.next_cursor)
    assert len(seen) == len(set(seen)) == 120
    with pytest.raises(search.BadCursor):
        search.search(conn, "needle", workspaces=["alpha"], cursor="nonsense")


def test_snippet_highlights(conn: sqlite3.Connection) -> None:
    cid = _conv(conn)
    _say(conn, cid, "the quick brown fox; مرحبا بالعالم")
    hit = search.search(conn, "brow", workspaces=["alpha"]).hits[0]
    assert "﷐" not in hit.snippet and "﷑" not in hit.snippet
    assert [hit.snippet[s:e] for s, e in hit.highlights] == ["brown"]
    hit = search.search(conn, "بالعالم", workspaces=["alpha"]).hits[0]
    assert [hit.snippet[s:e] for s, e in hit.highlights] == ["بالعالم"]
