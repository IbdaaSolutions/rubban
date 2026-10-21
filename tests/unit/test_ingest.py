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
