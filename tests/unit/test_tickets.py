"""011: ticket references, thread suffixes, the title marker, and the ticket store."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from rubban.store import db, repo
from rubban.store import tickets as tk

# --- references (research R1, R12) ---


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("1083", tk.RefQuery(None, 1083, None)),
        (" rb-1083 ", tk.RefQuery("RB", 1083, None)),
        ("RB-1083-backend", tk.RefQuery("RB", 1083, "backend")),
        ("RB-1083-backend-2", tk.RefQuery("RB", 1083, "backend-2")),
        ("MWA-7-lead-3", tk.RefQuery("MWA", 7, "lead-3")),
        ("1083-backend", None),  # a thread needs its ticket's prefix
        ("RB-", None),
        ("RB-x", None),
        ("ABCDEFG-1", None),
        ("RB-1083-", None),
        ("RB-1083--x", None),
        ("RB-1083-Back", None),
        ("", None),
        ("-1", None),
        ("RB-1 ; rm", None),
        ("١٠٨٣", None),  # Arabic-Indic digits are not a reference
    ],
)
def test_parse_ref(text: str, want: tk.RefQuery | None) -> None:
    assert tk.parse_ref(text) == want


def test_thread_id_and_address() -> None:
    assert tk.thread_id("RB", 12, "") == "RB-12"
    assert tk.thread_id("RB", 12, "api-2") == "RB-12-api-2"
    assert tk.address("RB", 12, "", first=True, worktree=None) == "RB-12"
    assert tk.address("RB", 12, "api", first=True, worktree=None) == "RB-12"
    assert tk.address("RB", 12, "api", first=False, worktree=None) == "RB-12-api"
    assert tk.address("RB", 12, "", first=False, worktree=None) == "RB-12-lead"
    assert tk.address("RB", 12, "api", first=False, worktree="fix") == "RB-12-api-fix"


def test_next_thread_ref() -> None:
    assert tk.next_thread_ref([], "", first_agent="") == ""
    assert tk.next_thread_ref([""], "api", first_agent="") == "api"
    assert tk.next_thread_ref(["", "api"], "api", first_agent="") == "api-2"
    assert tk.next_thread_ref(["", "api", "api-2"], "api", first_agent="") == "api-3"
    assert tk.next_thread_ref([""], "", first_agent="") == "lead-2"
    assert tk.next_thread_ref([""], "api", first_agent="api") == "api-2"
    # a member called "lead-2" took the suffix the lead's second thread would have had
    assert tk.next_thread_ref(["", "lead-2"], "", first_agent="") == "lead-3"
    assert tk.next_thread_ref(["", "lead-2"], "lead-2", first_agent="") == "lead-2-2"


# --- the title marker (research R5, FR-034) ---


@pytest.mark.parametrize(
    ("reply", "want"),
    [
        ("Hello.\n\n[[title: Fix the Duo layout]]", "Fix the Duo layout"),
        ("Hello.\n[[title:   spaced out   ]]\n\n", "spaced out"),
        ("مرحبا\n[[title: اختبار العنوان]]", "اختبار العنوان"),
        ("x\n[[title: ‏مقدمة‏ v2]]", "‏مقدمة‏ v2"),  # RLM kept exactly
        ("[[title: first]]\nthen more text", None),  # not on the last line
        ("x\n[[title: ]]", None),
        ("x\n[[title: a\u0007b]]", None),  # control character: ignored, not altered
        ("x\n[[title: " + "a" * 201 + "]]", None),
        ("x\n[[title: " + "a" * 200 + "]]", "a" * 200),
        ("x\n[[Title: case]]", None),
        ("", None),
    ],
)
def test_title_marker(reply: str, want: str | None) -> None:
    assert tk.title_marker(reply) == want
    # What is ignored as a proposal stays in the text; only a real proposal comes off.
    assert (tk.without_title_line(reply) == reply) == (want is None)


# --- the ticket store (data-model.md) ---


@pytest.fixture
def conn(tmp_path: Path) -> sqlite3.Connection:
    return db.connect(tmp_path / "rubban.sqlite")


def _ticket(
    conn: sqlite3.Connection, ws: str = "alpha", *, prefix: str = "AL", bootstrap: bool = False
) -> str:
    with repo.transaction(conn):
        t = repo.create_ticket(conn, workspace=ws, prefix=prefix, started_agent="",
                               bootstrap=bootstrap)  # fmt: skip
        repo.create_conversation(conn, workspace=ws, member=None, folder="/w", ticket_id=t.id)
    return t.id


def test_numbers_count_per_project_and_are_never_reused(conn: sqlite3.Connection) -> None:
    a1, a2 = _ticket(conn), _ticket(conn)
    b1 = _ticket(conn, "beta", prefix="BE")
    numbers = [repo.require_ticket(conn, t).number for t in (a1, a2, b1)]
    assert numbers == [1, 2, 1]
    conn.execute("DELETE FROM conversation WHERE ticket_id = ?", (a2,))
    conn.execute("DELETE FROM ticket WHERE id = ?", (a2,))  # even if one were ever removed
    assert repo.require_ticket(conn, _ticket(conn)).number == 3


def test_a_prefix_belongs_to_one_project_for_good(conn: sqlite3.Connection) -> None:
    _ticket(conn, "alpha", prefix="RB")
    with pytest.raises(repo.ConversationError) as e:
        _ticket(conn, "beta", prefix="RB")
    assert e.value.code == "prefix_taken"
    assert conn.execute("SELECT COUNT(*) FROM ticket WHERE workspace = 'beta'").fetchone()[0] == 0
    with repo.transaction(conn):
        repo.reserve_prefix(conn, "alpha", "AA")  # alpha moves to AA: RB stays alpha's
    with pytest.raises(repo.ConversationError):
        repo.reserve_prefix(conn, "beta", "RB")
    assert repo.prefix_owner(conn, "rb") == "alpha"


def test_title_rules(conn: sqlite3.Connection) -> None:
    """FR-030 to FR-034: first message, then proposals after replies 1-3, then settled."""
    tid = _ticket(conn)
    cid = repo.ticket_conversations(conn, tid)[0].id
    assert repo.title_from_first_message(conn, cid, "Fix the Duo layout please\nmore")
    t = repo.require_ticket(conn, tid)
    assert (t.title, t.title_source, t.title_settled) == ("Fix the Duo layout please",
                                                          "first_message", False)  # fmt: skip
    assert repo.record_title_reply(conn, tid, "Duo layout") is True
    assert repo.record_title_reply(conn, tid, None) is False
    assert repo.record_title_reply(conn, tid, "تخطيط شاشة Duo") is True
    t = repo.require_ticket(conn, tid)
    assert (t.title, t.title_source, t.title_settled) == ("تخطيط شاشة Duo", "session", True)
    assert repo.record_title_reply(conn, tid, "Too late") is False  # a fourth reply: ignored
    assert repo.get_conversation(conn, cid).title == "تخطيط شاشة Duo"  # type: ignore[union-attr]


def test_a_user_title_stops_every_proposal(conn: sqlite3.Connection) -> None:
    tid = _ticket(conn)
    cid = repo.ticket_conversations(conn, tid)[0].id
    repo.rename_conversation(conn, cid, "Mine")  # renaming a thread renames its ticket
    assert repo.record_title_reply(conn, tid, "Theirs") is False
    t = repo.require_ticket(conn, tid)
    assert (t.title, t.title_source, t.title_settled) == ("Mine", "user", True)
    later = repo.create_conversation(conn, workspace="alpha", member="api", folder="/w",
                                     ticket_id=tid, thread_ref="api")  # fmt: skip
    assert repo.get_conversation(conn, later).title == "Mine"  # type: ignore[union-attr]


def test_roster_add_remove_and_back(conn: sqlite3.Connection) -> None:
    tid = _ticket(conn)
    assert repo.add_to_roster(conn, tid, "api", added_by="user", added_how="mention",
                              source="board", user_id="u")  # fmt: skip
    assert not repo.add_to_roster(conn, tid, "api", added_by="user", added_how="choice",
                                  source="board")  # fmt: skip
    assert [e.agent for e in repo.roster(conn, tid)] == ["", "api"]
    with pytest.raises(repo.ConversationError):
        repo.remove_from_roster(conn, tid, "", source="board", user_id="u")
    assert repo.remove_from_roster(conn, tid, "api", source="board", user_id="u")
    assert [e.agent for e in repo.roster(conn, tid)] == [""]
    assert repo.add_to_roster(conn, tid, "api", added_by="lead", added_how="lead_request",
                              source="lead")  # fmt: skip
    entry = repo.roster(conn, tid)[1]
    assert (entry.agent, entry.added_by, entry.removed_at) == ("api", "lead", None)


def test_one_pending_request_per_agent_and_decisions(conn: sqlite3.Connection) -> None:
    tid = _ticket(conn)
    lid = repo.record_launch(conn, workspace="alpha", member=None, kind="lead_session",
                             tmux_session="s", tmux_window="claude", argv=[],
                             settings_path=None)  # fmt: skip
    r1 = repo.create_agent_request(conn, tid, "api", lid)
    assert repo.create_agent_request(conn, tid, "api", lid).id == r1.id  # asking twice: one ask
    assert [r.id for r in repo.pending_agent_requests(conn, "alpha")] == [r1.id]
    done = repo.decide_agent_request(conn, r1.id, approve=True, choice="alongside", user_id="u",
                                     source="board")  # fmt: skip
    assert (done.state, done.choice) == ("approved", "alongside")
    with pytest.raises(repo.ConversationError) as e:
        repo.decide_agent_request(conn, r1.id, approve=False, choice=None, user_id="u",
                                  source="board")  # fmt: skip
    assert e.value.code == "request_not_pending"
    old = repo.create_agent_request(conn, tid, "web", lid)
    conn.execute("UPDATE agent_request SET requested_at = '2000-01-01T00:00:00+00:00'"
                 " WHERE id = ?", (old.id,))  # fmt: skip
    assert repo.expire_agent_requests(conn) == 1
    assert repo.get_agent_request(conn, old.id).state == "expired"  # type: ignore[union-attr]


def test_an_unused_bootstrap_ticket_is_not_listed(conn: sqlite3.Connection) -> None:
    unused = _ticket(conn, bootstrap=True)
    used = _ticket(conn, bootstrap=True)
    named = _ticket(conn, bootstrap=True)
    plain = _ticket(conn)
    repo.add_conversation_message(
        conn, conversation_id=repo.ticket_conversations(conn, used)[0].id, author="user",
        text="hi", max_age_days=None, max_messages=None,
    )  # fmt: skip
    repo.set_ticket_title(conn, named, "Kept", "user")
    listed = {t.id for t in repo.list_tickets(conn, "alpha")}
    assert listed == {used, named, plain} and unused not in listed
    assert repo.get_ticket(conn, unused) is not None  # hidden, never deleted


def _age(conn: sqlite3.Connection, *ids: str) -> None:
    """Stopped, and older than the grace a starting ticket gets."""
    for t in ids:
        conn.execute("UPDATE ticket SET last_activity_at = '2026-01-01T00:00:00+00:00'"
                     " WHERE id = ?", (t,))  # fmt: skip
        conn.execute("UPDATE conversation SET state = 'stopped' WHERE ticket_id = ?", (t,))


def test_a_ticket_nothing_was_written_in_is_dropped_once_stopped(conn: sqlite3.Connection) -> None:
    kept = _ticket(conn)  # 1
    empty_mid = _ticket(conn)  # 2
    replied = _ticket(conn)  # 3: a reply to a prompt typed in the terminal is use too
    named = _ticket(conn)  # 4
    running = _ticket(conn)  # 5
    starting = _ticket(conn)  # 6: just created, may still be starting
    empty_last = _ticket(conn, bootstrap=True)  # 7
    conv = {t: repo.ticket_conversations(conn, t)[0].id for t in (kept, replied, running)}
    for t, author in ((kept, "user"), (replied, "lead")):
        repo.add_conversation_message(
            conn, conversation_id=conv[t], author=author, text="hi",
            max_age_days=None, max_messages=None,
        )  # fmt: skip
    repo.set_ticket_title(conn, named, "Kept", "user")
    _age(conn, kept, replied, named, running, empty_mid, empty_last)
    conn.execute("UPDATE conversation SET state = 'running' WHERE id = ?", (conv[running],))

    assert repo.drop_empty_tickets(conn, "alpha") == 2
    assert {t.id for t in repo.list_tickets(conn, "alpha")} == {kept, replied, named, running,
                                                                  starting}  # fmt: skip
    for gone in (empty_mid, empty_last):
        assert repo.get_ticket(conn, gone) is None
        left = conn.execute("SELECT 1 FROM conversation WHERE ticket_id = ?", (gone,))
        assert not left.fetchall()
    assert repo.drop_empty_tickets(conn, "alpha") == 0
    # the newest number comes back, so no gap; one in the middle stays a gap
    assert repo.require_ticket(conn, _ticket(conn)).number == 7


def _launched(conn: sqlite3.Connection) -> tuple[str, str, str]:
    """A ticket whose lead ran in /w and was stopped (``rub down``), aged past the grace."""
    with repo.transaction(conn):
        t = repo.create_ticket(conn, workspace="alpha", prefix="AL", started_agent="")
        cid = repo.create_conversation(conn, workspace="alpha", member=None, folder="/w",
                                       ticket_id=t.id)  # fmt: skip
        lid = repo.record_launch(
            conn, workspace="alpha", member=None, kind="lead_session", tmux_session="s",
            tmux_window="w", argv=["claude"], settings_path="/x", cwd="/w",
            hook_token_hash="h", session_name=f"AL-{t.number}",
        )  # fmt: skip
        repo.link_launch(conn, lid, cid, f"sess-{t.number}")
        repo.claim_folder(conn, folder="/w", conversation_id=cid, launch_id=lid, limit=8)
    return t.id, cid, lid


def _stop(conn: sqlite3.Connection, tid: str, cid: str, lid: str) -> None:
    repo.end_launch(conn, lid, "cli")
    repo.release_ended_claims(conn)
    repo.mark_stopped(conn, cid)
    _age(conn, tid)


def test_pages_never_skip_tickets_that_share_a_time(conn: sqlite3.Connection) -> None:
    """Migrated tickets all carry one activity time: paging goes by (time, number)."""
    ids = [_ticket(conn) for _ in range(5)]
    conn.execute("UPDATE ticket SET last_activity_at = '2026-01-01T00:00:00+00:00'")
    seen: list[str] = []
    before = None
    while page := repo.list_tickets(conn, "alpha", limit=2, before=before):
        seen += [t.id for t in page]
        before = repo.ticket_cursor(page[-1])
    assert seen == ids[::-1]
    with pytest.raises(ValueError, match="bad_cursor"):
        repo.list_tickets(conn, "alpha", before='["2026-01-01", "x"]')


def test_an_agent_runs_one_thread_per_ticket(conn: sqlite3.Connection) -> None:
    """011 FR-020: a second running thread for the same agent in one ticket is refused, naming the
    one running; another agent, or the same agent in another ticket, is not."""
    tid, lead, _lid = _launched(conn)
    other = _ticket(conn)

    def start(member: str | None, ticket: str, ref: str, folder: str) -> str:
        with repo.transaction(conn):
            cid = repo.create_conversation(conn, workspace="alpha", member=member, folder=folder,
                                           ticket_id=ticket, thread_ref=ref)  # fmt: skip
            lid = repo.record_launch(
                conn, workspace="alpha", member=member, kind="member_session",
                tmux_session="s", tmux_window=ref, argv=["claude"], settings_path="/x",
                cwd=folder, hook_token_hash="h", session_name=ref,
            )  # fmt: skip
            repo.claim_folder(conn, folder=folder, conversation_id=cid, launch_id=lid, limit=8)
        return cid

    api = start("api", tid, "api", "/w/api")
    with pytest.raises(repo.AlreadyInTicket) as twin:
        start("api", tid, "api-2", "/w/api/.claude/worktrees/fix")  # a copy counts too
    assert twin.value.holder == api
    with pytest.raises(repo.AlreadyInTicket):
        start(None, tid, "lead-2", "/w")  # the lead is an agent like any other
    start("web", tid, "web", "/w/web")
    start("api", other, "api", "/w/api")  # the same agent in another ticket: FR-020's choice
    assert lead


def test_dropping_takes_the_launch_and_keeps_terminal_work(conn: sqlite3.Connection) -> None:
    typed = _launched(conn)  # 1: a prompt typed in the terminal, no reply recorded (service down)
    repo.add_observation(conn, launch_id=typed[2], source="hook:UserPromptSubmit", kind="prompt")
    empty = _launched(conn)  # 2: started, never used: its start hook and zero usage sample only
    repo.add_observation(conn, launch_id=empty[2], source="hook:SessionStart", kind="session")
    spent = _launched(conn)  # 3: no reply or prompt seen, but usage that cost something
    for t, cost in ((empty, 0.0), (spent, 0.02)):
        conn.execute(
            "INSERT INTO usage_sample (session_id, launch_id, conversation_id, at, cost_usd)"
            " VALUES (?, ?, ?, ?, ?)",
            (f"s-{t[2]}", t[2], t[1], db.now(), cost),
        )
    conn.execute("INSERT INTO plan_usage (id, at, launch_id, five_pct) VALUES (1, ?, ?, 40)",
                 (db.now(), empty[2]))  # fmt: skip
    live = _launched(conn)  # 4: its session still runs
    for t in (typed, empty, spent):
        _stop(conn, *t)
    _age(conn, live[0])

    assert repo.drop_empty_tickets(conn, "alpha") == 1
    assert repo.get_ticket(conn, empty[0]) is None
    assert repo.get_launch(conn, empty[2]) is None
    assert not conn.execute("SELECT 1 FROM observation WHERE launch_id = ?", (empty[2],)).fetchall()
    for kept in (typed, spent, live):
        assert repo.get_ticket(conn, kept[0]) is not None
    plan = repo.plan_usage(conn)  # the account's plan reading outlives the launch that sent it
    assert plan is not None and plan.five_pct == 40
    assert conn.execute("SELECT launch_id FROM plan_usage").fetchone()[0] is None
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_012_old_thread_refs_resolve_through_a_rename(conn: sqlite3.Connection) -> None:
    """FR-017 (research R1): after a rename, a thread reference typed with the old name
    (``api``, ``api-2``) reads as the agent's current one; an unknown suffix stays unresolved."""
    tid = _ticket(conn)
    repo.create_conversation(conn, workspace="alpha", member="api", folder="/w/api",
                             ticket_id=tid, thread_ref="api-2")  # fmt: skip
    repo.rename_agent(conn, "alpha", "api", "svc", "id-api")
    members = {"id-api": "svc"}
    assert repo.alias_thread_ref(conn, "alpha", "api-2", members) == "svc-2"
    assert repo.thread_by_ref(conn, tid, "svc-2") is not None
    assert repo.alias_thread_ref(conn, "alpha", "web", members) is None


# --- 013: how a conversation ended (plan.md "Data") ---


def test_013_outcome_rules_through_close_reopen_and_close(conn: sqlite3.Connection) -> None:
    a, b = _ticket(conn), _ticket(conn)
    elsewhere = _ticket(conn, "beta", prefix="BE")
    with pytest.raises(repo.ConversationError, match="not_closed"):
        repo.set_outcome(conn, a, "done", source="board")
    repo.set_ticket_state(conn, a, "closed", source="cli", user_id=None)
    t = repo.require_ticket(conn, a)
    assert (t.outcome, t.outcome_source) == ("not_recorded", "cli")  # never a guess
    for outcome, by, note, code in (
        ("replaced", a, None, "replaced_by_invalid"),  # itself
        ("replaced", elsewhere, None, "replaced_by_invalid"),  # another project's
        ("replaced", None, None, "replaced_by_invalid"),
        ("done", b, None, "replaced_by_invalid"),
        ("done", None, "x" * 501, "note_too_long"),
        ("inactive", None, None, "bad_outcome"),  # Rubban's alone
    ):
        with pytest.raises(repo.ConversationError, match=code):
            repo.set_outcome(conn, a, outcome, replaced_by=by, note=note, source="board")
    repo.set_outcome(conn, a, "replaced", replaced_by=b, note="moved on", source="board",
                     user_id="u1", suggested=True)  # fmt: skip
    t = repo.require_ticket(conn, a)
    assert (t.outcome, t.outcome_ticket, t.outcome_note, t.outcome_suggested) == (
        "replaced", b, "moved on", True)  # fmt: skip
    assert [r.id for r in repo.replacing(conn, b)] == [a]
    assert [x.id for x in repo.list_tickets(conn, "alpha", outcome="replaced")] == [a]
    repo.set_ticket_state(conn, a, "open", source="board", user_id="u1")
    t = repo.require_ticket(conn, a)
    assert (t.outcome, t.outcome_note, t.outcome_ticket) == (None, None, None)
    repo.set_ticket_state(conn, a, "closed", source="board", user_id="u1")
    assert repo.require_ticket(conn, a).outcome == "not_recorded"  # asked again, not kept
    kinds = [e["kind"] for e in repo.ticket_events(conn, a)]
    assert kinds[-5:] == ["outcome_set", "reopened", "outcome_cleared", "closed", "outcome_set"]
    details = " ".join(e["detail"] for e in repo.ticket_events(conn, a))
    assert "moved on" not in details  # Constitution VI: the note stays on the row


def test_013_auto_close_skips_live_pending_and_suggested(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    from rubban.config import models as cfg
    from rubban.launch import conversation

    def used(tid: str) -> str:
        repo.set_ticket_title(conn, tid, f"work {tid[-4:]}", "user")
        _age(conn, tid)
        return tid

    idle, suggested = used(_ticket(conn)), used(_ticket(conn))
    repo.suggest_close(conn, suggested, "done", note="all published")
    live = _launched(conn)  # its launch still works in it
    used(live[0])
    pending = _launched(conn)
    _stop(conn, *pending)
    used(pending[0])
    repo.create_agent_request(conn, pending[0], "api", pending[2])
    ws = cfg.Workspace.model_validate(
        {"name": "alpha", "root": str(tmp_path), "tickets": {"auto_close_days": 7}}
    )
    assert conversation.auto_close(conn, ws) == [idle]
    t = repo.require_ticket(conn, idle)
    assert (t.state, t.outcome, t.outcome_days, t.outcome_source) == (
        "closed", "inactive", 7, "rubban")  # fmt: skip
    for kept in (suggested, live[0], pending[0]):
        assert repo.require_ticket(conn, kept).state == "open"
    repo.set_ticket_state(conn, idle, "open", source="board", user_id="u1")
    assert conversation.auto_close(conn, ws) == []  # its clock starts again at the reopening
