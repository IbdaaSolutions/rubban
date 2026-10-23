from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from rubban import paths
from rubban.launch import settings
from rubban.service.ingest import Ingest, observation_kind
from rubban.store import db, repo


def env(event: str, **kw: object) -> bytes:
    base: dict[str, object] = {
        "v": 1, "ws": "demo", "member": "api", "event": event,
        "received_at": "2099-01-01T12:00:00.000+00:00", "session_id": "s1", "cwd": "/w/api",
    }  # fmt: skip
    base.update(kw)
    return json.dumps(base).encode()


def add_launch(
    conn: sqlite3.Connection, member: str | None, *, window: str = "claude", **kw: Any
) -> str:
    """A launch of ``member`` (None: the lead) in its own tmux session."""
    name = member or "lead"
    return repo.record_launch(
        conn, workspace="demo", member=member,
        kind="member_session" if member else "lead_session", tmux_session=f"rub_demo_{name}",
        tmux_window=window, argv=["claude"], settings_path=None, cwd=f"/w/{name}", **kw,
    )  # fmt: skip


def setup(locs: paths.Locations) -> tuple[Ingest, str]:
    conn = db.connect(locs.database)
    return Ingest(conn), add_launch(conn, "api")


def prompt_origins(ing: Ingest, lid: str) -> list[str | None]:
    return [o.origin for o in repo.observations(ing.conn, lid) if o.kind == "prompt_submitted"]


def test_mapping() -> None:
    assert observation_kind(
        {"event": "Notification", "notification_type": "permission_prompt"}
    ) == ("notified:permission_prompt")
    assert observation_kind({"event": "StopFailure"}) == "turn_failed"
    assert observation_kind({"event": "SomethingNew"}) == "other"


def test_binds_first_session_and_keeps_strangers_unbound(locs: paths.Locations) -> None:
    ing, lid = setup(locs)
    assert ing.handle(env("SessionStart", session_title="api", source="startup"))
    assert repo.get_launch(ing.conn, lid).claude_session_id == "s1"  # type: ignore[union-attr]
    ing.handle(env("Stop", session_id="someone-else"))
    rows = ing.conn.execute(
        "SELECT kind, launch_id FROM observation ORDER BY received_at"
    ).fetchall()
    assert [(r["kind"], r["launch_id"]) for r in rows] == [
        ("session_started", lid),
        ("turn_ended", None),
    ]


def test_clear_rebinds_only_with_matching_title(locs: paths.Locations) -> None:
    """A launch with a hook secret follows /clear to its new conversation."""
    ing, lid = setup(locs)
    ing.conn.execute(
        "UPDATE launch_record SET hook_token_hash = ? WHERE id = ?", (settings.token_hash("k"), lid)
    )
    ing.handle(env("SessionStart", session_title="api", token="k"))
    ing.handle(env("SessionStart", session_id="s2", session_title="not-api", token="k"))
    assert repo.get_launch(ing.conn, lid).claude_session_id == "s1"  # type: ignore[union-attr]
    ing.handle(env("SessionStart", session_id="s2", session_title="api", source="clear", token="k"))
    assert repo.get_launch(ing.conn, lid).claude_session_id == "s2"  # type: ignore[union-attr]
    # A replayed older announcement never takes it back to an older conversation.
    ing.handle(env("SessionStart", session_id="s1", session_title="api", token="k",
                   received_at="2098-01-01T12:00:00.000+00:00"))  # fmt: skip
    assert repo.get_launch(ing.conn, lid).claude_session_id == "s2"  # type: ignore[union-attr]


def test_a_launch_without_a_secret_never_rebinds(locs: paths.Locations) -> None:
    """Launched before hook secrets existed: its binding stays; nothing unproven moves it."""
    ing, lid = setup(locs)
    ing.handle(env("SessionStart", session_title="api"))
    ing.handle(env("SessionStart", session_id="s2", session_title="api", source="clear"))
    assert repo.get_launch(ing.conn, lid).claude_session_id == "s1"  # type: ignore[union-attr]


def test_a_replayed_event_counts_once(locs: paths.Locations) -> None:
    ing, lid = setup(locs)
    ing.handle(env("SessionStart", session_title="api"))
    stop = env("Stop", eid="e-1")
    assert ing.handle(stop) and ing.handle(stop)
    kinds = [o.kind for o in repo.observations(ing.conn, lid)]
    assert kinds.count("turn_ended") == 1


def test_origin_kept_only_for_prompts(locs: paths.Locations) -> None:
    ing, lid = setup(locs)
    ing.handle(env("SessionStart", session_title="api"))
    ing.handle(env("UserPromptSubmit", prompt_origin="message:uds:/tmp/x.sock", prompt_id="p1"))
    ing.handle(env("Stop", prompt_origin="message:bogus"))
    obs = repo.observations(ing.conn, lid)
    assert [(o.kind, o.origin) for o in obs] == [
        ("session_started", None),
        ("prompt_submitted", "message:"),  # a sender Rubban cannot name; its socket is not kept
        ("turn_ended", None),
    ]


def test_a_message_names_its_sender_when_rubban_runs_it(locs: paths.Locations) -> None:
    """The `from` of a cross-session message is the sender's socket, named after its process id
    (research E21): the pane Rubban started it in names it, the lead or a member. A member's
    separate copy runs in its own window: its messages are its member's (W4)."""
    ing, lid = setup(locs)
    lead = add_launch(ing.conn, None)
    web = add_launch(ing.conn, "web")
    copy = add_launch(ing.conn, "web", window="wt-fix")
    pids = {lead: 4101, lid: 4102, web: 4103, copy: 4300}
    ing.pane_pid = lambda launch: pids.get(launch.id)
    ing.handle(env("SessionStart", session_title="api"))
    for pid, prompt in ((4101, "p1"), (4103, "p2"), (4300, "p3"), (9999, "p4")):
        origin = f"message:uds:/tmp/cc-socks/{pid}.sock"
        asyncio.run(ing.receive(env("UserPromptSubmit", prompt_id=prompt, prompt_origin=origin)))
    # A `from` that only names a session proves nothing: whoever wrote it is unknown (W3).
    ing.handle(env("UserPromptSubmit", prompt_id="p5", prompt_origin="message:web"))
    ing.handle(env("UserPromptSubmit", prompt_id="p6", prompt_origin="message:lead"))
    assert prompt_origins(ing, lid) == [
        "message:lead", "message:web", "message:web", "message:", "message:", "message:",
    ]  # fmt: skip


def test_a_senders_pane_is_asked_of_tmux_once(locs: paths.Locations) -> None:
    """A pane's process id is fixed for its launch's life: one tmux question per sender, not one
    per message on the event loop (akhiq review E4)."""
    ing, _lid = setup(locs)
    lead = add_launch(ing.conn, None)
    asked: list[str] = []

    def pane_pid(launch: repo.Launch) -> int | None:
        asked.append(launch.id)
        return 4101 if launch.id == lead else None

    ing.pane_pid = pane_pid
    ing.handle(env("SessionStart", session_title="api"))
    for prompt in ("p1", "p2", "p3"):
        origin = "message:uds:/tmp/cc-socks/4101.sock"
        asyncio.run(ing.receive(env("UserPromptSubmit", prompt_id=prompt, prompt_origin=origin)))
    assert asked == [lead]


def test_a_pane_without_an_id_is_asked_once_per_window_never_from_handle(
    locs: paths.Locations,
) -> None:
    """A sender whose pane id tmux cannot give (None) is asked again only after a short window,
    and only off the event loop before ``handle``; ``handle`` itself never asks tmux (review
    round 2, item 3)."""
    ing, _lid = setup(locs)
    web = add_launch(ing.conn, "web")
    asked: list[str] = []

    def pane_pid(launch: repo.Launch) -> int | None:
        asked.append(launch.id)
        return None

    ing.pane_pid = pane_pid
    t = [100.0]
    ing.clock = lambda: t[0]
    ing.handle(env("SessionStart", session_title="api"))

    def line(prompt: str) -> bytes:
        return env("UserPromptSubmit", prompt_id=prompt,
                   prompt_origin="message:uds:/tmp/cc-socks/4101.sock")  # fmt: skip

    for prompt in ("p1", "p2"):
        ing.handle(line(prompt))
    assert asked == []  # handle() consults only what was fetched before it
    for prompt in ("p3", "p4", "p5"):
        asyncio.run(ing.receive(line(prompt)))
    assert asked == [web]
    t[0] += ing.PID_RETRY_SECONDS
    asyncio.run(ing.receive(line("p6")))
    assert asked == [web, web]
    assert prompt_origins(ing, _lid) == ["message:"] * 6


def test_invalid_envelopes_dropped(locs: paths.Locations) -> None:
    ing, _ = setup(locs)
    for bad in (b"not json", b"[]", json.dumps({"v": 2}).encode(), env("Stop", ws="")):
        assert not ing.handle(bad)
    assert ing.conn.execute("SELECT COUNT(*) FROM observation").fetchone()[0] == 0


def test_spool_replay_keeps_original_times(locs: paths.Locations) -> None:
    ing, lid = setup(locs)
    spool = locs.spool / "demo.jsonl"
    paths.ensure_private_dir(spool.parent)
    spool.write_bytes(
        env("SessionStart", session_title="api")
        + b"\n"
        + env("Stop", received_at="2099-01-01T12:05:00.000+00:00")
        + b"\n"
    )
    assert ing.replay_spool(locs.spool) == 2
    obs = repo.observations(ing.conn, lid)
    assert [o.at.isoformat() for o in obs] == [
        "2099-01-01T12:00:00+00:00",
        "2099-01-01T12:05:00+00:00",
    ]
    assert not spool.exists() and not list(Path(locs.spool).glob("*.replaying"))


def test_stale_or_untitled_events_never_bind(locs: paths.Locations) -> None:
    ing, lid = setup(locs)
    ing.handle(env("Stop", received_at="2000-01-01T00:00:00.000+00:00"))  # old spooled event
    ing.handle(
        env("SessionStart", session_title="api", received_at="2000-01-01T00:00:00.000+00:00")
    )
    ing.handle(env("Stop"))  # fresh, but no title: cannot prove it is our process
    assert repo.get_launch(ing.conn, lid).claude_session_id is None  # type: ignore[union-attr]
    ing.handle(env("SessionStart", session_title="api"))
    assert repo.get_launch(ing.conn, lid).claude_session_id == "s1"  # type: ignore[union-attr]


def test_binding_requires_the_launch_folder(locs: paths.Locations) -> None:
    ing, lid = setup(locs)
    ing.handle(env("SessionStart", session_title="api", cwd="/somewhere/else"))
    assert repo.get_launch(ing.conn, lid).claude_session_id is None  # type: ignore[union-attr]
    ing.handle(env("SessionStart", session_title="api"))
    assert repo.get_launch(ing.conn, lid).claude_session_id == "s1"  # type: ignore[union-attr]


# --- 002: v2 envelopes bind by launch and route by Claude session (contracts/hook-ingest.md) ---

TOKEN = "v2-secret"
SID = "01a15668-eac2-72fe-afa0-c2183fec0a5e"


def v2(event: str, lid: str, **kw: object) -> bytes:
    return env(event, **({"v": 2, "launch": lid, "token": TOKEN, "session_id": SID} | kw))


def setup_v2(locs: paths.Locations) -> tuple[Ingest, str, str]:
    """A 002 launch: one conversation, bound up front to the session id Rubban passed."""
    conn = db.connect(locs.database)
    lid = add_launch(conn, "api", hook_token_hash=settings.token_hash(TOKEN), launch_mode="new")
    cid = repo.create_conversation(
        conn, workspace="demo", member="api", folder="/w/api", claude_session_id=SID,
        bound_source="launch_flag",
    )  # fmt: skip
    repo.link_launch(conn, lid, cid, SID)
    repo.claim_folder(conn, folder="/w/api", conversation_id=cid, launch_id=lid)
    return Ingest(conn), lid, cid


def _replies(ing: Ingest, cid: str) -> list[str]:
    return [m.text for m in repo.conversation_messages(ing.conn, cid).messages]


def test_v2_binds_by_launch_and_token_and_keeps_the_mode(locs: paths.Locations) -> None:
    ing, lid, cid = setup_v2(locs)
    ing.handle(v2("SessionStart", lid, session_title="api", source="startup"))
    ing.handle(v2("UserPromptSubmit", lid, permission_mode="plan", prompt_id="p1"))
    ing.handle(v2("Stop", lid, reply="the plan is ready", permission_mode="plan"))
    launch = repo.get_launch(ing.conn, lid)
    assert launch is not None and launch.permission_mode == "plan"
    assert launch.permission_mode_event == "Stop"  # the event that said it last (010 review)
    assert _replies(ing, cid) == ["the plan is ready"]
    rows = ing.conn.execute("SELECT launch_id, claude_session_id FROM observation").fetchall()
    assert {(r["launch_id"], r["claude_session_id"]) for r in rows} == {(lid, SID)}


def test_v2_wrong_token_or_mismatched_member_never_binds(locs: paths.Locations) -> None:
    ing, lid, cid = setup_v2(locs)
    ing.handle(v2("Stop", lid, token="forged", reply="forged reply"))
    ing.handle(v2("Stop", lid, member="web", reply="from another member"))
    assert _replies(ing, cid) == []
    rows = ing.conn.execute("SELECT launch_id, detail FROM observation").fetchall()
    assert all(r["launch_id"] is None for r in rows)
    assert any("launch_mismatch" in (r["detail"] or "") for r in rows)


def test_clear_opens_a_new_conversation_and_late_replies_stay_put(locs: paths.Locations) -> None:
    ing, lid, cid = setup_v2(locs)
    ing.handle(v2("SessionStart", lid, session_title="api", source="startup"))
    new_sid = "01a15668-eac2-72fe-afa0-c2183fec0b00"
    ing.handle(v2("SessionEnd", lid, reason="clear"))
    ing.handle(v2("SessionStart", lid, session_id=new_sid, session_title="api", source="clear"))
    current = repo.current_session(ing.conn, lid)
    assert current is not None and current[1] == new_sid
    new_cid = current[0]
    assert new_cid != cid
    after = repo.get_conversation(ing.conn, new_cid)
    before = repo.get_conversation(ing.conn, cid)
    assert after is not None and after.origin == "after_clear" and after.origin_id == cid
    assert before is not None and before.state == "stopped"
    assert repo.folder_holder(ing.conn, "/w/api") == new_cid  # the claim moved with the work
    # A late Stop of the old session (async hooks) lands in the old conversation (FR-003).
    ing.handle(v2("Stop", lid, reply="late reply from before the clear"))
    ing.handle(v2("Stop", lid, session_id=new_sid, reply="first reply after the clear"))
    assert _replies(ing, cid) == ["late reply from before the clear"]
    assert _replies(ing, new_cid) == ["first reply after the clear"]


def test_a_terminal_clear_never_unlocks_the_board(locs: paths.Locations) -> None:
    """006 review: the lock is per conversation, and /clear (or /resume) in the terminal moves
    the launch to another one. A lock open on the old conversation is carried to the new one,
    by the same user, at the binding time; nothing is carried when it was not locked."""
    ing, lid, a = setup_v2(locs)
    ing.handle(v2("SessionStart", lid, session_title="api", source="startup",
                  received_at="2099-01-01T12:00:00.000+00:00"))  # fmt: skip
    held = repo.lock_conversation(ing.conn, a, "user-1")
    b_sid = "01a15668-eac2-72fe-afa0-c2183fec0e00"
    ing.handle(v2("SessionStart", lid, session_id=b_sid, session_title="api", source="clear",
                  received_at="2099-01-01T12:01:00.000+00:00"))  # fmt: skip
    current = repo.current_session(ing.conn, lid)
    assert current is not None and current[0] != a
    b = current[0]
    carried = repo.open_lock(ing.conn, b)
    assert carried is not None and carried.locked_by == "user-1"
    assert carried.locked_at == repo.current_session_since(ing.conn, lid)  # when it was bound
    assert repo.open_lock(ing.conn, a) == held  # the old one stays as it was
    # /resume back to A, already locked: nothing changes, nothing is refused.
    ing.handle(v2("SessionStart", lid, session_title="api", source="resume",
                  received_at="2099-01-01T12:02:00.000+00:00"))  # fmt: skip
    assert repo.current_session(ing.conn, lid) == (a, SID)
    assert repo.session_locks(ing.conn, a) == [held]
    # Unlocked on the board, then /clear: the next conversation is not locked.
    repo.unlock_conversation(ing.conn, a, "user-1")
    ing.handle(v2("SessionStart", lid, session_id="01a15668-eac2-72fe-afa0-c2183fec0e01",
                  session_title="api", source="clear",
                  received_at="2099-01-01T12:03:00.000+00:00"))  # fmt: skip
    after = repo.current_session(ing.conn, lid)
    assert after is not None and after[0] not in (a, b)
    assert repo.session_locks(ing.conn, after[0]) == []


def test_a_replayed_old_session_start_never_reopens(locs: paths.Locations) -> None:
    ing, lid, _cid = setup_v2(locs)
    new_sid = "01a15668-eac2-72fe-afa0-c2183fec0b01"
    ing.handle(v2("SessionStart", lid, session_id=new_sid, session_title="api", source="clear"))
    current = repo.current_session(ing.conn, lid)
    assert current is not None
    ing.handle(v2("SessionStart", lid, session_title="api", source="startup"))  # the old id again
    assert repo.current_session(ing.conn, lid) == current
    count = ing.conn.execute("SELECT COUNT(*) FROM conversation").fetchone()[0]
    assert count == 2


def test_an_unknown_session_id_is_dropped(locs: paths.Locations) -> None:
    ing, lid, cid = setup_v2(locs)
    ing.handle(v2("Stop", lid, session_id="someone-else", reply="not ours"))
    assert _replies(ing, cid) == []
    row = ing.conn.execute("SELECT launch_id, detail FROM observation").fetchone()
    assert row["launch_id"] is None and "session_mismatch" in row["detail"]


def test_resume_inside_the_session_continues_the_conversation_that_owns_it(
    locs: paths.Locations,
) -> None:
    """`/resume` typed in a session can switch to a Claude session another (stopped)
    conversation owns: that conversation continues, no duplicate is created (own review)."""
    ing, lid, cid = setup_v2(locs)
    owned = "01a15668-eac2-72fe-afa0-c2183fec0c00"
    other = repo.create_conversation(
        ing.conn, workspace="demo", member="api", folder="/w/api", state="stopped",
        claude_session_id=owned, bound_source="hook",
    )  # fmt: skip
    ing.handle(v2("SessionStart", lid, session_id=owned, session_title="api", source="resume"))
    current = repo.current_session(ing.conn, lid)
    assert current == (other, owned)
    first = repo.get_conversation(ing.conn, cid)
    assert first is not None and first.state == "stopped"
    assert ing.conn.execute("SELECT COUNT(*) FROM conversation").fetchone()[0] == 2


def test_resume_back_to_an_earlier_session_makes_it_current_again(
    locs: paths.Locations,
) -> None:
    """A -> B (/clear) -> /resume A: A is current again, holds the claim, B stops (Codex G002)."""
    ing, lid, a = setup_v2(locs)
    b_sid = "01a15668-eac2-72fe-afa0-c2183fec0d00"
    ing.handle(v2("SessionStart", lid, session_title="api", source="startup",
                  received_at="2099-01-01T12:00:00.000+00:00"))  # fmt: skip
    ing.handle(v2("SessionStart", lid, session_id=b_sid, session_title="api", source="clear",
                  received_at="2099-01-01T12:01:00.000+00:00"))  # fmt: skip
    b = repo.current_session(ing.conn, lid)
    assert b is not None and b[1] == b_sid
    ing.handle(v2("SessionStart", lid, session_title="api", source="resume",
                  received_at="2099-01-01T12:02:00.000+00:00"))  # fmt: skip
    assert repo.current_session(ing.conn, lid) == (a, SID)
    assert repo.folder_holder(ing.conn, "/w/api") == a
    back, gone = repo.get_conversation(ing.conn, a), repo.get_conversation(ing.conn, b[0])
    assert back is not None and back.state == "running"
    assert gone is not None and gone.state == "stopped"


def test_a_replayed_resume_never_switches_back(locs: paths.Locations) -> None:
    ing, lid, _a = setup_v2(locs)
    b_sid = "01a15668-eac2-72fe-afa0-c2183fec0d01"
    ing.handle(v2("SessionStart", lid, session_id=b_sid, session_title="api", source="clear",
                  received_at="2099-01-01T12:05:00.000+00:00"))  # fmt: skip
    current = repo.current_session(ing.conn, lid)
    ing.handle(
        v2(
            "SessionStart",
            lid,
            session_title="api",
            source="resume",
            received_at="2099-01-01T12:00:00.000+00:00",
        )
    )  # older than B: a replay
    assert repo.current_session(ing.conn, lid) == current


def test_in_session_resume_never_crosses_into_another_members_conversation(
    locs: paths.Locations,
) -> None:
    ing, lid, cid = setup_v2(locs)
    theirs = "01a15668-eac2-72fe-afa0-c2183fec0d02"
    repo.create_conversation(
        ing.conn, workspace="demo", member="web", folder="/w/web", state="stopped",
        claude_session_id=theirs, bound_source="hook",
    )  # fmt: skip
    ing.handle(v2("SessionStart", lid, session_id=theirs, session_title="api", source="resume"))
    assert repo.current_session(ing.conn, lid) == (cid, SID)  # unchanged
    row = ing.conn.execute("SELECT detail FROM observation ORDER BY rowid DESC LIMIT 1").fetchone()
    assert "session_mismatch" in row["detail"]


@pytest.mark.parametrize(
    ("worktree", "cwd"),
    [("fix-2", "/w/api/.claude/worktrees/fix-2"),  # another copy's conversation
     (None, "/w/elsewhere")],  # the right conversation, but the session is somewhere else
)  # fmt: skip
def test_in_session_resume_never_crosses_between_copies(
    locs: paths.Locations, worktree: str | None, cwd: str
) -> None:
    """Codex G010-1: the boundary includes the copy, and a reported cwd must be the target's
    own folder (its copy for a copy conversation); the claim never moves."""
    ing, lid, cid = setup_v2(locs)
    theirs = "01a15668-eac2-72fe-afa0-c2183fec0d07"
    repo.create_conversation(
        ing.conn, workspace="demo", member="api", folder="/w/api", worktree=worktree,
        state="stopped", claude_session_id=theirs, bound_source="hook",
    )  # fmt: skip
    ing.handle(v2("SessionStart", lid, session_id=theirs, session_title="api", source="resume",
                  cwd=cwd))  # fmt: skip
    assert repo.current_session(ing.conn, lid) == (cid, SID)  # unchanged
    assert repo.folder_holder(ing.conn, "/w/api") == cid
    row = ing.conn.execute("SELECT detail FROM observation ORDER BY rowid DESC LIMIT 1").fetchone()
    assert "session_mismatch" in row["detail"]


def test_in_session_resume_within_the_same_copy_still_switches(locs: paths.Locations) -> None:
    ing, lid, _cid = setup_v2(locs)
    ing.conn.execute("UPDATE conversation SET worktree = 'fix-1'")
    owned = "01a15668-eac2-72fe-afa0-c2183fec0d08"
    other = repo.create_conversation(
        ing.conn, workspace="demo", member="api", folder="/w/api", worktree="fix-1",
        state="stopped", claude_session_id=owned, bound_source="hook",
    )  # fmt: skip
    ing.handle(v2("SessionStart", lid, session_id=owned, session_title="api", source="resume",
                  cwd="/w/api/.claude/worktrees/fix-1"))  # fmt: skip
    assert repo.current_session(ing.conn, lid) == (other, owned)


def test_in_session_resume_of_an_archived_conversation_unarchives_it(
    locs: paths.Locations,
) -> None:
    ing, lid, _cid = setup_v2(locs)
    owned = "01a15668-eac2-72fe-afa0-c2183fec0d03"
    other = repo.create_conversation(
        ing.conn, workspace="demo", member="api", folder="/w/api", state="stopped",
        claude_session_id=owned, bound_source="hook",
    )  # fmt: skip
    repo.archive_conversation(ing.conn, other)
    ing.handle(v2("SessionStart", lid, session_id=owned, session_title="api", source="resume"))
    c = repo.get_conversation(ing.conn, other)
    assert c is not None and c.state == "running"
    assert repo.current_session(ing.conn, lid) == (other, owned)


def test_a_late_older_switch_never_undoes_a_newer_one(locs: paths.Locations) -> None:
    """A -> /resume B (12:01, announced late) -> /resume C (12:02, announced first): C stays
    current; B's own reply still lands in B's conversation (Codex review G002, pass 3)."""
    ing, lid, _a = setup_v2(locs)
    b, c = "01a15668-eac2-72fe-afa0-c2183fec0e0b", "01a15668-eac2-72fe-afa0-c2183fec0e0c"
    ing.handle(v2("SessionStart", lid, session_id=c, session_title="api", source="resume",
                  received_at="2099-01-01T12:02:00.000+00:00"))  # fmt: skip
    current = repo.current_session(ing.conn, lid)
    assert current is not None and current[1] == c
    ing.handle(v2("SessionStart", lid, session_id=b, session_title="api", source="resume",
                  received_at="2099-01-01T12:01:00.000+00:00"))  # fmt: skip
    assert repo.current_session(ing.conn, lid) == current
    ing.handle(v2("Stop", lid, session_id=b, reply="from B"))
    b_conv = repo.session_conversation(ing.conn, lid, b)
    assert b_conv is not None and _replies(ing, b_conv) == ["from B"]


def test_a_copy_sessions_events_route_although_cwd_is_the_copy(locs: paths.Locations) -> None:
    """US8: hooks of a session in Claude Code's copy report the copy as cwd (F9); the launch
    (and its secret) decide the conversation, never the folder."""
    ing, lid, cid = setup_v2(locs)
    assert ing.handle(v2("Stop", lid, cwd="/w/api/.claude/worktrees/fix-1", reply="done"))
    assert _replies(ing, cid) == ["done"]


# --- Remote Control from Claude Code's hook signal (002 research F-rc) -------------------------

RC_ID = "session_01AbCdEfGhIjKlMnOpQrStUv"
RC_LINK = "https://claude.ai/code/" + RC_ID


def at(minute: int) -> str:
    return f"2099-01-01T12:{minute:02d}:00.000+00:00"


def test_remote_control_follows_the_latest_verified_hook(locs: paths.Locations) -> None:
    ing, lid, _cid = setup_v2(locs)
    assert ing.remote.state(lid).state == "unknown"  # no hook since the service started
    ing.handle(v2("SessionStart", lid, source="startup", received_at=at(0)))
    assert ing.remote.state(lid).state == "off"  # started without it: no id
    ing.handle(v2("UserPromptSubmit", lid, rc_session=RC_ID, received_at=at(1)))
    rc = ing.remote.state(lid)
    assert (rc.state, rc.url, rc.source) == ("on", RC_LINK, "hook:UserPromptSubmit")
    assert rc.observed_at is not None and rc.observed_at.isoformat() == "2099-01-01T12:01:00+00:00"
    ing.handle(v2("Stop", lid, received_at=at(2)))  # disconnected since: the id is gone
    assert (ing.remote.state(lid).state, ing.remote.state(lid).url) == ("off", None)
    ing.handle(v2("PostToolUse", lid, rc_session=RC_ID, received_at=at(1)))  # an older one, late
    assert ing.remote.state(lid).state == "off"


def test_a_board_title_is_never_given_to_a_connection_it_did_not_open(
    locs: paths.Locations,
) -> None:
    """Review W1: asked to turn on while the state is unknown, the session may already have been
    connected; the hook that follows shows that connection, not one named by the board."""
    ing, lid, _cid = setup_v2(locs)
    assert ing.remote.state(lid).state == "unknown"
    ing.remote.request(lid, "on", datetime.fromisoformat(at(1)), title="foo")
    ing.handle(v2("UserPromptSubmit", lid, rc_session=RC_ID, received_at=at(2)))
    assert ing.remote.state(lid).state == "on" and ing.remote.title(lid) is None
    # From a verified "off", the next connection is the one the board asked for: named.
    ing.handle(v2("Stop", lid, received_at=at(3)))
    ing.remote.request(lid, "on", datetime.fromisoformat(at(4)), title="foo")
    ing.handle(v2("UserPromptSubmit", lid, rc_session=RC_ID, received_at=at(5)))
    assert ing.remote.title(lid) == "foo"


def test_remote_control_is_never_taken_from_an_unproven_or_spooled_hook(
    locs: paths.Locations,
) -> None:
    ing, lid, _cid = setup_v2(locs)
    ing.handle(v2("Stop", lid, token="forged", rc_session=RC_ID))
    ing.handle(v2("Stop", lid, member="web", rc_session=RC_ID))
    assert ing.remote.state(lid).state == "unknown"
    # A spooled event never carries the id (rub-hook drops it), so its silence says nothing.
    ing.handle(v2("Stop", lid, received_at=at(3)), spooled=True)
    ing.handle(v2("Stop", lid, rc_session=RC_ID, received_at=at(4), eid="e4"), spooled=True)
    assert ing.remote.state(lid).state == "unknown"
    ing.handle(v2("Stop", lid, rc_session="session_x", received_at=at(5)))  # not its form
    assert ing.remote.state(lid).state == "unknown"
    # rub-hook saw an id it could not read: neither on nor off, whatever was known before.
    ing.handle(v2("UserPromptSubmit", lid, rc_session=RC_ID, received_at=at(6)))
    ing.handle(v2("Stop", lid, rc_unknown=True, received_at=at(7)))
    assert ing.remote.state(lid).state == "on"


def test_an_ended_launch_keeps_no_remote_control_state(locs: paths.Locations) -> None:
    """Its claude.ai address leaves memory with it (review W4): the service keeps only live
    launches each tick."""
    ing, lid, _cid = setup_v2(locs)
    ing.handle(v2("UserPromptSubmit", lid, rc_session=RC_ID, received_at=at(1)))
    ing.remote.request(lid, "off", datetime.fromisoformat(at(2)))
    ing.remote.keep_only(repo.live_launch_ids(ing.conn))
    assert ing.remote.state(lid).state == "on"  # still running: kept
    repo.end_launch(ing.conn, lid)
    ing.remote.keep_only(repo.live_launch_ids(ing.conn))
    assert (ing.remote.seen, ing.remote.asked, ing.remote.titles) == ({}, {}, {})


def test_the_remote_control_id_is_never_stored(
    locs: paths.Locations, caplog: pytest.LogCaptureFixture
) -> None:
    """It maps to a claude.ai address: memory only, in no table and no log line (Constitution
    VI, X)."""
    caplog.set_level(logging.DEBUG)
    ing, lid, _cid = setup_v2(locs)
    ing.handle(v2("UserPromptSubmit", lid, rc_session=RC_ID, prompt_id="p1"))
    ing.handle(v2("Stop", lid, rc_session=RC_ID, prompt_id="p1"))
    assert ing.remote.state(lid).state == "on"  # it was seen, so it could have been written
    tables = [r[0] for r in ing.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    assert "observation" in tables and "launch_record" in tables  # scanned something
    for table in tables:
        for row in ing.conn.execute(f'SELECT * FROM "{table}"').fetchall():
            assert "01AbCdEfGh" not in json.dumps([str(v) for v in tuple(row)]), table
    assert "01AbCdEfGh" not in caplog.text


def test_a_session_started_with_remote_control_is_not_off_at_its_start(
    locs: paths.Locations,
) -> None:
    """Its connection may not be up yet when SessionStart runs: that silence is not "off"."""
    ing, lid, _cid = setup_v2(locs)
    ing.conn.execute(
        "UPDATE launch_record SET argv = ? WHERE id = ?",
        (json.dumps(["claude", "--name=api", "--remote-control=Reel review"]), lid),
    )
    ing.handle(v2("SessionStart", lid, source="startup", received_at=at(0)))
    assert ing.remote.state(lid).state == "unknown"
    ing.handle(v2("UserPromptSubmit", lid, rc_session=RC_ID, received_at=at(1)))
    assert ing.remote.state(lid).state == "on"
    assert ing.remote.title(lid) == "Reel review"  # the title it was launched with


def test_a_board_request_stays_requested_until_a_later_hook(locs: paths.Locations) -> None:
    from datetime import datetime

    ing, lid, _cid = setup_v2(locs)
    ing.handle(v2("Stop", lid, received_at=at(0)))
    ing.remote.request(lid, "on", datetime.fromisoformat(at(2)), title="Reel review")
    assert ing.remote.requested(lid) == "on"
    ing.handle(v2("PostToolUse", lid, received_at=at(1)))  # sent before the request
    assert ing.remote.requested(lid) == "on"
    ing.handle(v2("UserPromptSubmit", lid, rc_session=RC_ID, received_at=at(3)))
    assert ing.remote.requested(lid) is None and ing.remote.state(lid).state == "on"
    assert ing.remote.title(lid) == "Reel review"
    other = "session_02ZyXwVuTsRqPoNmLkJiHgFe"
    ing.handle(v2("Stop", lid, rc_session=other, received_at=at(4)))  # reconnected elsewhere
    assert ing.remote.title(lid) is None  # a title given to another connection is not this one's


def test_a_time_without_a_zone_is_not_trusted(locs: paths.Locations) -> None:
    """A hook time with no zone is not an instant: ages computed from it would fail, so the
    service's own receipt time is kept instead (Principle V; 005 review)."""
    ing, _ = setup(locs)
    ing.handle(env("SessionStart", session_title="api", received_at="2026-10-21T10:00:00"))
    (row,) = ing.conn.execute("SELECT received_at FROM observation").fetchall()
    assert datetime.fromisoformat(row["received_at"]).tzinfo is not None


# --- 008: status-line readings (research U3, U4; T106) ----------------------------------------

READING: dict[str, object] = {
    "model": "claude-opus-5-5", "effort": "high", "cost": 0.25, "lines_added": 4,
    "duration_ms": 1000, "context_tokens": 48_000, "context_pct": 24, "five_pct": 40,
}  # fmt: skip


def status(lid: str, **kw: object) -> bytes:
    base: dict[str, object] = {
        "v": 2, "kind": "statusline", "launch": lid, "token": TOKEN,
        "received_at": "2026-01-01T12:00:00.000+00:00", "session_id": SID, "usage": READING,
    }  # fmt: skip
    return json.dumps(base | kw).encode()


def _card(ing: Ingest, lid: str) -> object:
    from datetime import UTC

    from rubban.service.state import derive

    launch = repo.get_launch(ing.conn, lid)
    assert launch is not None
    return derive(repo.observations(ing.conn, lid), launched_at=launch.started_at,
                  ended_at=None, last_opened_at=None,
                  now=datetime(2099, 1, 1, 12, 0, 30, tzinfo=UTC))  # fmt: skip


def test_a_status_reading_is_recorded_and_is_never_an_observation(locs: paths.Locations) -> None:
    ing, lid, cid = setup_v2(locs)
    changed: list[str] = []
    ing.on_change = changed.append
    ing.handle(v2("SessionStart", lid, session_title="api", source="startup"))
    ing.handle(v2("UserPromptSubmit", lid, prompt_id="p1"))
    before, count = _card(ing, lid), len(repo.observations(ing.conn, lid))
    assert ing.handle(status(lid))
    s = repo.usage_for_session(ing.conn, SID)
    assert s is not None and (s.conversation_id, s.launch_id) == (cid, lid)
    assert (s.model, s.cost_usd, s.context_pct, s.five_pct) == ("claude-opus-5-5", 0.25, 24, 40)
    assert s.at == "2026-01-01T12:00:00.000+00:00" and s.baseline is False
    assert len(repo.observations(ing.conn, lid)) == count  # Principle V: a lane never moves
    assert _card(ing, lid) == before
    assert changed[-1] == lid  # the board hears of it
    plan = repo.plan_usage(ing.conn)
    assert plan is not None and plan.launch_id == lid


def test_a_status_reading_with_a_huge_number_keeps_its_other_fields(
    locs: paths.Locations,
) -> None:
    """Re-validated at ingest: a cost too large for a float is dropped alone (U3)."""
    ing, lid, _cid = setup_v2(locs)
    ing.handle(v2("SessionStart", lid, session_title="api", source="startup"))
    assert ing.handle(status(lid, usage={"model": "opus", "cost": 10**400}))
    s = repo.usage_for_session(ing.conn, SID)
    assert s is not None and (s.model, s.cost_usd) == ("opus", None)


@pytest.mark.parametrize(
    "forged",
    [{"token": "forged"}, {"token": None}, {"launch": "no-such-launch"}, {"v": 1},
     {"session_id": "s1"}, {"session_id": "/w/api"}, {"kind": "other"}],
)  # fmt: skip
def test_an_unproven_or_malformed_reading_is_dropped(
    locs: paths.Locations, forged: dict[str, object]
) -> None:
    ing, lid, _cid = setup_v2(locs)
    assert not ing.handle(status(lid, **forged))
    assert ing.conn.execute("SELECT COUNT(*) FROM usage_sample").fetchone()[0] == 0
    assert ing.conn.execute("SELECT COUNT(*) FROM observation").fetchone()[0] == 0


def test_the_service_validates_a_reading_again(locs: paths.Locations) -> None:
    ing, lid, _cid = setup_v2(locs)
    bad: dict[str, object] = {
        "model": "/w/api/../model", "effort": "turbo", "cost": float("nan"), "lines_added": True,
        "context_pct": 150, "context_tokens": {"nested": 1}, "five_pct": 250, "cwd": "/w/api",
        "transcript_path": "/w/t.jsonl", "week_pct": 12.4,
    }  # fmt: skip
    assert ing.handle(status(lid, usage=bad))
    row = dict(ing.conn.execute("SELECT * FROM usage_sample").fetchone())
    assert "/w/" not in json.dumps(row)
    assert (row["model"], row["effort"], row["cost_usd"], row["lines_added"]) == (None,) * 4
    assert (row["context_pct"], row["context_tokens"]) == (None, None)
    assert (row["five_pct"], row["week_pct"]) == (100, 12)  # clamped, rounded
    assert ing.handle(status(lid, usage="not an object", received_at="2026-01-01T12:01:00+00:00"))
    assert ing.conn.execute("SELECT model FROM usage_sample").fetchone()[0] is None


def test_an_unbound_session_is_kept_without_a_conversation(locs: paths.Locations) -> None:
    ing, lid, _cid = setup_v2(locs)
    other = "0b7c1d2e-3f40-4a5b-9c6d-7e8f90a1b2c3"
    assert ing.handle(status(lid, session_id=other))
    s = repo.usage_for_session(ing.conn, other)
    assert s is not None and s.conversation_id is None and s.launch_id == lid


def test_a_reading_is_never_taken_from_the_spool(locs: paths.Locations) -> None:
    ing, lid, _cid = setup_v2(locs)
    assert not ing.handle(status(lid), spooled=True)
    locs.spool.mkdir(parents=True, exist_ok=True)
    (locs.spool / "demo.jsonl").write_bytes(status(lid) + b"\n")
    assert ing.replay_spool(locs.spool) == 0
    assert repo.usage_for_session(ing.conn, SID) is None


def test_a_branch_launchs_own_session_starts_from_a_baseline(locs: paths.Locations) -> None:
    conn = db.connect(locs.database)
    origin = repo.create_conversation(conn, workspace="demo", member="api", folder="/w/api")
    lid = add_launch(conn, "api", hook_token_hash=settings.token_hash(TOKEN), launch_mode="branch")
    cid = repo.create_conversation(
        conn, workspace="demo", member="api", folder="/w/api", origin="branch", origin_id=origin,
        claude_session_id=SID, bound_source="launch_flag",
    )  # fmt: skip
    repo.link_launch(conn, lid, cid, SID)
    ing = Ingest(conn)
    assert ing.handle(status(lid))
    assert repo.usage_for_session(conn, SID).baseline is True  # type: ignore[union-attr]
    # Only the branch's own session is a baseline: a /clear session on the same launch starts
    # at zero and its first reading is its own spend (review).
    after_clear = "0b7c1d2e-3f40-4a5b-9c6d-7e8f90a1b2c3"
    cleared = repo.create_conversation(
        conn, workspace="demo", member="api", folder="/w/api", origin="after_clear",
        origin_id=cid, claude_session_id=after_clear, bound_source="hook",
    )  # fmt: skip
    repo.open_launch_session(conn, lid, cleared, after_clear)
    assert ing.handle(status(lid, session_id=after_clear))
    assert repo.usage_for_session(conn, after_clear).baseline is False  # type: ignore[union-attr]
    unknown = "2b7c1d2e-3f40-4a5b-9c6d-7e8f90a1b2c3"  # a session this launch never bound
    assert ing.handle(status(lid, session_id=unknown))
    assert repo.usage_for_session(conn, unknown).baseline is False  # type: ignore[union-attr]
    # A later reading of the same session is never a baseline again: it adds its increase.
    assert ing.handle(status(lid, usage=READING | {"cost": 0.75},
                             received_at="2026-01-01T12:01:00.000+00:00"))  # fmt: skip
    (added,) = conn.execute("SELECT cost_usd FROM usage_daily WHERE session_id = ?", (SID,))
    assert added[0] == pytest.approx(0.5)
    new_lid, _new_cid = setup_v2_more(conn)
    assert ing.handle(status(new_lid, session_id="1b7c1d2e-3f40-4a5b-9c6d-7e8f90a1b2c3"))
    other = repo.usage_for_session(conn, "1b7c1d2e-3f40-4a5b-9c6d-7e8f90a1b2c3")
    assert other is not None and other.baseline is False


def test_a_branch_launchs_first_reading_before_its_binding_is_a_baseline(
    locs: paths.Locations,
) -> None:
    """``launch_mode`` is known before the session binding arrives (U9): the branch's first
    session, still unbound, starts from a baseline."""
    conn = db.connect(locs.database)
    origin = repo.create_conversation(conn, workspace="demo", member="api", folder="/w/api")
    lid = add_launch(conn, "api", hook_token_hash=settings.token_hash(TOKEN), launch_mode="branch")
    cid = repo.create_conversation(conn, workspace="demo", member="api", folder="/w/api",
                                   origin="branch", origin_id=origin)  # fmt: skip
    repo.link_launch(conn, lid, cid)
    assert Ingest(conn).handle(status(lid))
    assert repo.usage_for_session(conn, SID).baseline is True  # type: ignore[union-attr]


def setup_v2_more(conn: sqlite3.Connection) -> tuple[str, str]:
    """A second, non-branch launch: its readings are never baselines."""
    sid = "1b7c1d2e-3f40-4a5b-9c6d-7e8f90a1b2c3"
    lid = add_launch(conn, "web", hook_token_hash=settings.token_hash(TOKEN), launch_mode="new")
    cid = repo.create_conversation(conn, workspace="demo", member="web", folder="/w/web",
                                   claude_session_id=sid, bound_source="launch_flag")  # fmt: skip
    repo.link_launch(conn, lid, cid, sid)
    return lid, cid


def test_a_branch_conversation_on_an_unmarked_launch_starts_from_a_baseline(
    locs: paths.Locations,
) -> None:
    """The bound conversation's own origin also says branch (review)."""
    conn = db.connect(locs.database)
    origin = repo.create_conversation(conn, workspace="demo", member="api", folder="/w/api")
    lid = add_launch(conn, "api", hook_token_hash=settings.token_hash(TOKEN), launch_mode="new")
    cid = repo.create_conversation(
        conn, workspace="demo", member="api", folder="/w/api", origin="branch", origin_id=origin,
        claude_session_id=SID, bound_source="launch_flag",
    )  # fmt: skip
    repo.link_launch(conn, lid, cid, SID)
    assert Ingest(conn).handle(status(lid))
    assert repo.usage_for_session(conn, SID).baseline is True  # type: ignore[union-attr]


def test_usage_broadcasts_are_coalesced_per_launch_and_hooks_are_not(
    locs: paths.Locations,
) -> None:
    """At most one usage-driven change per launch per USAGE_EVERY; a held one still fires once
    the interval has passed (``flush_usage``); a hook's change is never held back."""
    ing, lid, _cid = setup_v2(locs)
    changed: list[str] = []
    ing.on_change = changed.append
    clock = [100.0]
    ing.clock = lambda: clock[0]
    stamp = iter(f"2026-01-01T12:00:{n:02}.000+00:00" for n in range(60))
    assert ing.handle(status(lid, received_at=next(stamp)))
    assert changed == [lid]  # the first fires at once
    clock[0] += 1
    ing.handle(status(lid, received_at=next(stamp)))
    ing.handle(status(lid, received_at=next(stamp)))
    assert changed == [lid]  # held: one pending
    ing.handle(v2("UserPromptSubmit", lid, prompt_id="p1"))
    assert changed == [lid, lid]  # a hook is never delayed
    ing.flush_usage()
    assert changed == [lid, lid]  # not due yet
    clock[0] += Ingest.USAGE_EVERY
    ing.flush_usage()
    assert changed == [lid] * 3  # the pending one fires, once
    ing.flush_usage()
    assert changed == [lid] * 3
    clock[0] += Ingest.USAGE_EVERY
    ing.handle(status(lid, received_at=next(stamp)))
    assert changed == [lid] * 4


def test_usage_timers_of_ended_launches_are_forgotten(locs: paths.Locations) -> None:
    """The per-launch usage interval is memory only and goes once the launch has ended, as
    Remote Control's link does (review)."""
    ing, lid, _cid = setup_v2(locs)
    ing.clock = lambda: 100.0
    ing.handle(status(lid, received_at="2026-01-01T12:00:00.000+00:00"))
    ing.handle(status(lid, received_at="2026-01-01T12:00:01.000+00:00"))
    assert lid in ing.usage_told and lid in ing.usage_held
    ing.pids[lid], ing.pid_misses["ended"] = 4242, 1.0  # pane ids, memory only too
    ing.keep_only_usage({lid})
    assert lid in ing.usage_told and lid in ing.usage_held and ing.pids == {lid: 4242}
    assert ing.pid_misses == {}
    ing.keep_only_usage(set())
    assert ing.usage_told == {} and ing.usage_held == set() and ing.pids == {}


async def test_a_held_usage_change_fires_on_the_event_loop(locs: paths.Locations) -> None:
    import asyncio

    ing, lid, _cid = setup_v2(locs)
    changed: list[str] = []
    ing.on_change = changed.append
    ing.USAGE_EVERY = 0.05  # type: ignore[misc]
    ing.handle(status(lid, received_at="2026-01-01T12:00:00.000+00:00"))
    ing.handle(status(lid, received_at="2026-01-01T12:00:01.000+00:00"))
    assert changed == [lid]
    await asyncio.sleep(0.2)
    assert changed == [lid, lid]


def test_fractional_plan_percentages_reach_the_board_rounded(locs: paths.Locations) -> None:
    """Claude Code may report fractional percentages (U1): the plan windows are whole numbers."""
    import time as clock

    from rubban.service import usage

    ing, lid, _cid = setup_v2(locs)
    reset = int(clock.time()) + 3_600
    reading = {"five_pct": 40.6, "five_resets_at": reset, "week_pct": 12.4}
    assert ing.handle(status(lid, usage=reading, received_at=db.now()))
    plan = usage.plan_json(ing.conn)
    assert plan is not None
    assert plan["five"] == {"pct": 41, "resets_at": usage._iso_epoch(reset),  # pyright: ignore[reportPrivateUsage]
                            "source": "statusline"}  # fmt: skip
    assert plan["week"] == {"pct": 12, "resets_at": None, "source": "statusline"}


# --- 007 W9.7: file versions are recorded when a reply is ingested ------------------------------


def test_a_reply_records_the_versions_of_the_files_it_names(
    locs: paths.Locations, tmp_path: Path
) -> None:
    """Recorded at the Stop that records the reply, whatever the tools say (the reply is
    recorded either way): a later reply after the file changed adds a second version."""
    member = tmp_path / "api"
    (member / "out").mkdir(parents=True)
    (member / "out" / "a.png").write_bytes(b"\x89PNG\r\n\x1a\n one")
    (member / ".env").write_text("SECRET=1")
    ing, lid, cid = setup_v2(locs)
    ing.conn.execute("UPDATE conversation SET folder = ? WHERE id = ?", (str(member), cid))
    ing.handle(v2("SessionStart", lid, session_title="api", source="startup"))
    ing.handle(v2("Stop", lid, reply="Made `out/a.png`, kept .env and `missing.png`."))
    first = repo.file_versions(ing.conn, cid)
    assert [(v.rel, v.size) for v in first] == [("out/a.png", 12)]
    mid = repo.conversation_messages(ing.conn, cid).messages[-1].id
    assert first[0].message_id == mid
    ing.handle(
        v2("Stop", lid, reply="Same `out/a.png`.", received_at="2099-01-01T12:01:00.000+00:00")
    )
    assert [v.id for v in repo.file_versions(ing.conn, cid)] == [first[0].id]  # the same one
    # Named by the newer reply now, so retention keeps it while a reply naming it is kept.
    newer = repo.conversation_messages(ing.conn, cid).messages[-1].id
    assert repo.file_versions(ing.conn, cid)[0].message_id == newer != mid
    (member / "out" / "a.png").write_bytes(b"\x89PNG\r\n\x1a\n two!")
    ing.handle(
        v2("Stop", lid, reply="Changed out/a.png.", received_at="2099-01-01T12:02:00.000+00:00")
    )
    assert [v.size for v in repo.file_versions(ing.conn, cid)] == [12, 13]


def test_a_reply_cleared_while_its_files_are_walked_records_no_version(
    locs: paths.Locations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The walk runs after the reply is recorded (on a worker, in the service). A Clear that
    lands meanwhile took the reply: its versions are not recorded afterwards, so nothing of
    the cleared record comes back. Checked where the versions are written."""
    from rubban.service import plans, workbench_files

    member = tmp_path / "api"
    (member / "out").mkdir(parents=True)
    (member / "out" / "a.png").write_bytes(b"\x89PNG\r\n\x1a\n one")
    ing, lid, cid = setup_v2(locs)
    ing.conn.execute("UPDATE conversation SET folder = ? WHERE id = ?", (str(member), cid))
    real = workbench_files.reply_files

    def walk_then_clear(root: Path | None, text: str) -> list[Any]:
        refs = real(root, text)
        assert refs  # the file was found
        plans.clear_record(ing.conn, locs, cid)  # a Clear between recording and writing
        return refs

    monkeypatch.setattr(workbench_files, "reply_files", walk_then_clear)
    ing.handle(v2("SessionStart", lid, session_title="api", source="startup"))
    ing.handle(v2("Stop", lid, reply="Made `out/a.png`."))
    assert repo.conversation_messages(ing.conn, cid).messages == []
    assert repo.file_versions(ing.conn, cid) == []


# --- 011: tickets ---


def _in_ticket(conn: sqlite3.Connection, cid: str, started_agent: str = "api") -> str:
    """Put a conversation in a new ticket of its own, as its first thread."""
    with repo.transaction(conn):
        t = repo.create_ticket(conn, workspace="demo", prefix="DE", started_agent=started_agent)
    conn.execute("UPDATE conversation SET ticket_id = ?, thread_ref = '' WHERE id = ?",
                 (t.id, cid))  # fmt: skip
    return t.id


def test_clear_keeps_the_work_in_its_ticket_as_the_next_thread(locs: paths.Locations) -> None:
    """011 spec edge case: after /clear the new conversation is the agent's next thread in the
    same ticket (the address is the process's, unchanged)."""
    ing, lid, cid = setup_v2(locs)
    tid = _in_ticket(ing.conn, cid)
    ing.handle(v2("SessionStart", lid, session_title="api", source="startup"))
    new_sid = "01a15668-eac2-72fe-afa0-c2183fec0b11"
    ing.handle(v2("SessionStart", lid, session_id=new_sid, session_title="api", source="clear"))
    current = repo.current_session(ing.conn, lid)
    assert current is not None
    after = repo.get_conversation(ing.conn, current[0])
    assert after is not None and (after.ticket_id, after.thread_ref) == (tid, "api-2")
    ing.handle(v2("Stop", lid, session_id=new_sid, reply="after the clear"))
    assert _replies(ing, after.id) == ["after the clear"]  # SC-005: by session, never by text
    assert _replies(ing, cid) == []


def test_resume_into_another_tickets_conversation_is_recorded_on_both(
    locs: paths.Locations,
) -> None:
    """011 research R12: Rubban cannot stop a /resume typed in the session; it records it."""
    ing, lid, cid = setup_v2(locs)
    mine = _in_ticket(ing.conn, cid)
    owned = "01a15668-eac2-72fe-afa0-c2183fec0c11"
    other = repo.create_conversation(
        ing.conn, workspace="demo", member="api", folder="/w/api", state="stopped",
        claude_session_id=owned, bound_source="hook",
    )  # fmt: skip
    theirs = _in_ticket(ing.conn, other)
    ing.handle(v2("SessionStart", lid, session_id=owned, session_title="api", source="resume"))
    assert repo.current_session(ing.conn, lid) == (other, owned)
    for tid, seen in ((mine, other), (theirs, cid)):
        rows = [r for r in repo.ticket_events(ing.conn, tid) if r["kind"] == "resumed_in"]
        assert len(rows) == 1 and seen in rows[0]["detail"]


def test_the_first_threads_replies_name_the_ticket_then_it_settles(locs: paths.Locations) -> None:
    """011 FR-031 to FR-033 (research R5): the reply is kept exactly; only its last line names."""
    ing, lid, cid = setup_v2(locs)
    tid = _in_ticket(ing.conn, cid)
    ing.handle(v2("SessionStart", lid, session_title="api", source="startup"))
    replies = ["Looking.\n[[title: Duo layout]]", "No title this time.",
               "Done.\n[[title: تخطيط شاشة Duo]]", "Later.\n[[title: Too late]]"]  # fmt: skip
    seen = []
    for text in replies:
        ing.handle(v2("Stop", lid, reply=text))
        t = repo.require_ticket(ing.conn, tid)
        seen.append((t.title, t.title_source, t.title_settled))
    arabic = ("تخطيط شاشة Duo", "session", True)
    assert seen == [("Duo layout", "session", False), ("Duo layout", "session", False), arabic,
                    arabic]  # fmt: skip
    assert _replies(ing, cid) == replies  # kept exactly as received, marker lines and all


def test_a_member_threads_title_line_never_renames_the_ticket(locs: paths.Locations) -> None:
    ing, lid, cid = setup_v2(locs)
    tid = _in_ticket(ing.conn, cid, started_agent="")  # started on the lead
    ing.conn.execute("UPDATE conversation SET thread_ref = 'api' WHERE id = ?", (cid,))
    ing.handle(v2("SessionStart", lid, session_title="api", source="startup"))
    ing.handle(v2("Stop", lid, reply="ok\n[[title: Not mine to give]]"))
    assert repo.require_ticket(ing.conn, tid).title == ""
