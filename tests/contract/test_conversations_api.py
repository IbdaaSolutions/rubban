"""002 contracts/service-api.md "Conversations": the list and one conversation's record (US1)."""

from __future__ import annotations

from pathlib import Path

from rubban import paths
from rubban.store import repo
from tests.contract.conftest import Env, make_env


def _seed(e: Env, n: int = 3) -> list[str]:
    ids = []
    for i in range(n):
        cid = repo.create_conversation(
            e.board.conn, workspace="demo", member="api", folder="/w/api", state="stopped",
            title=f"talk {i}", title_source="user", at=f"2026-10-0{i + 1}T10:00:00.000+00:00",
        )  # fmt: skip
        ids.append(cid)
    return ids


def test_list_needs_sign_in(locs: paths.Locations, tmp_path: Path) -> None:
    e = make_env(locs, tmp_path)
    assert e.client.get("/api/v1/projects/demo/conversations").status_code == 401
    assert e.client.get("/api/v1/conversations/x").status_code == 401


def test_list_is_newest_first_with_pins_and_cursor(locs: paths.Locations, tmp_path: Path) -> None:
    e = make_env(locs, tmp_path)
    ids = _seed(e)
    e.login()
    repo.pin_conversation(e.board.conn, e.owner.id, ids[0])
    r = e.client.get("/api/v1/projects/demo/conversations", params={"member": "api", "limit": 2})
    assert r.status_code == 200
    body = r.json()
    assert [c["id"] for c in body["items"]] == [ids[0], ids[2]]  # the pin first (FR-004)
    assert body["next_cursor"]
    more = e.client.get(
        "/api/v1/projects/demo/conversations",
        params={"member": "api", "limit": 2, "cursor": body["next_cursor"]},
    ).json()
    assert [c["id"] for c in more["items"]] == [ids[1]] and more["next_cursor"] is None
    assert body["items"][0]["pinned"] is True
    item = body["items"][0]
    for key in ("title", "member", "state", "start_mode", "origin", "created_at",
                "last_activity_at", "former_member", "running", "pruned"):  # fmt: skip
        assert key in item
    # Pins are per viewer.
    e.client.post("/api/v1/auth/logout", headers={"x-rubban-csrf": e.login()})
    e.login("brother")
    other = e.client.get("/api/v1/projects/demo/conversations", params={"member": "api"}).json()
    assert not any(c["pinned"] for c in other["items"])


def test_former_members_are_flagged_never_hidden(locs: paths.Locations, tmp_path: Path) -> None:
    e = make_env(locs, tmp_path)
    gone = repo.create_conversation(
        e.board.conn, workspace="demo", member="retired", folder="/w/retired", state="stopped"
    )
    e.login()
    items = e.client.get("/api/v1/projects/demo/conversations").json()["items"]
    flagged = {c["id"]: c["former_member"] for c in items}
    assert flagged[gone] is True


def test_unknown_project_conversation_and_cursor(locs: paths.Locations, tmp_path: Path) -> None:
    e = make_env(locs, tmp_path)
    e.login()
    assert e.client.get("/api/v1/projects/nope/conversations").status_code == 404
    assert e.client.get("/api/v1/conversations/nope").status_code == 404
    r = e.client.get("/api/v1/projects/demo/conversations", params={"cursor": "garbage"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "bad_cursor"


def test_one_conversation_with_its_record_and_older_pages(
    locs: paths.Locations, tmp_path: Path
) -> None:
    e = make_env(locs, tmp_path)
    cid = _seed(e, 1)[0]
    for i in range(205):
        repo.add_conversation_message(
            e.board.conn, conversation_id=cid, author="agent", text=f"m{i}",
            created_at=f"2026-10-01T10:{i // 60:02d}:{i % 60:02d}.000+00:00",
            max_age_days=None, max_messages=None,
        )  # fmt: skip
    e.login()
    r = e.client.get(f"/api/v1/conversations/{cid}")
    assert r.status_code == 200
    body = r.json()
    assert body["conversation"]["id"] == cid
    texts = [m["text"] for m in body["record"]["messages"]]
    assert len(texts) == 200 and texts[-1] == "m204" and texts[0] == "m5"
    older = e.client.get(
        f"/api/v1/conversations/{cid}", params={"before": body["record"]["before"]}
    )
    assert [m["text"] for m in older.json()["record"]["messages"]] == ["m0", "m1", "m2", "m3", "m4"]
    assert body["conversation"]["pruned"] is False


def test_the_record_says_when_retention_shortened_it(locs: paths.Locations, tmp_path: Path) -> None:
    e = make_env(locs, tmp_path)
    cid = _seed(e, 1)[0]
    repo.add_conversation_message(
        e.board.conn, conversation_id=cid, author="agent", text="ancient",
        created_at="2000-01-01T00:00:00.000+00:00", max_age_days=None, max_messages=None,
    )  # fmt: skip
    e.login()
    body = e.client.get(f"/api/v1/conversations/{cid}").json()
    assert body["record"]["messages"] == [] and body["conversation"]["pruned"] is True
    first = body["conversation"]["pruned_at"]
    assert isinstance(first, str)
    import time

    time.sleep(0.01)  # a later sweep that removes more rows moves pruned_at (Codex final-10)
    repo.add_conversation_message(
        e.board.conn, conversation_id=cid, author="agent", text="also old",
        created_at="2000-01-02T00:00:00.000+00:00", max_age_days=None, max_messages=None,
    )  # fmt: skip
    again = e.client.get(f"/api/v1/conversations/{cid}").json()["conversation"]
    assert again["pruned_at"] not in (None, first)
    listed = e.client.get("/api/v1/projects/demo/conversations").json()["items"]
    assert next(i for i in listed if i["id"] == cid)["pruned_at"] == again["pruned_at"]


def test_the_live_thread_shows_only_the_current_conversation(
    locs: paths.Locations, tmp_path: Path
) -> None:
    """The member's live thread never mixes in past conversations; clearing it clears only
    the current one (board agent report, G003; FR-003, FR-035)."""
    e = make_env(locs, tmp_path)
    past = _seed(e, 1)[0]
    keep = {"max_age_days": None, "max_messages": None}
    repo.add_conversation_message(
        e.board.conn, conversation_id=past, author="agent", text="from yesterday", **keep
    )
    now = repo.create_conversation(e.board.conn, workspace="demo", member="api", folder="/w/api")
    repo.link_launch(e.board.conn, e.launch_id, now, "s-now")
    repo.add_conversation_message(
        e.board.conn, conversation_id=now, author="agent", text="from today", **keep
    )
    csrf = e.login()
    texts = [m["text"] for m in e.client.get("/api/v1/threads/api").json()["messages"]]
    assert texts == ["from today"]
    e.client.delete("/api/v1/threads/api", headers={"x-rubban-csrf": csrf})
    assert repo.conversation_messages(e.board.conn, now).messages == []
    kept = repo.conversation_messages(e.board.conn, past).messages
    assert [m.text for m in kept] == ["from yesterday"]


def test_state_carries_its_source_and_time(locs: paths.Locations, tmp_path: Path) -> None:
    e = make_env(locs, tmp_path)
    cid = _seed(e, 1)[0]
    repo.add_lifecycle_event(
        e.board.conn, cid, "stopped", "cli", at="2026-10-02T10:00:00.000+00:00"
    )
    e.login()
    item = e.client.get(f"/api/v1/conversations/{cid}").json()["conversation"]
    assert (item["state_source"], item["state_at"]) == ("cli", "2026-10-02T10:00:00.000+00:00")


def test_running_and_pinned_lead_every_page(locs: paths.Locations, tmp_path: Path) -> None:
    """Codex review G003 (FR-004): an old running or pinned conversation is never pushed to a
    later page by newer ones."""
    e = make_env(locs, tmp_path)
    old_running = repo.create_conversation(
        e.board.conn, workspace="demo", member="api", folder="/w/a", state="running",
        at="2026-01-01T00:00:00.000+00:00",
    )  # fmt: skip
    old_pinned = repo.create_conversation(
        e.board.conn, workspace="demo", member="api", folder="/w/b", state="stopped",
        at="2026-01-02T00:00:00.000+00:00",
    )  # fmt: skip
    for i in range(60):
        at = f"2026-10-{1 + i % 28:02d}T10:00:00.000+00:00"
        repo.create_conversation(
            e.board.conn, workspace="demo", member="api", folder="/w/c", state="stopped", at=at
        )
    repo.pin_conversation(e.board.conn, e.owner.id, old_pinned)
    e.login()
    first = e.client.get("/api/v1/projects/demo/conversations").json()
    assert [c["id"] for c in first["items"][:2]] == [old_running, old_pinned]
    rest = e.client.get("/api/v1/projects/demo/conversations",
                        params={"cursor": first["next_cursor"]}).json()["items"]  # fmt: skip
    ids = [c["id"] for c in first["items"]] + [c["id"] for c in rest]
    assert len(ids) == len(set(ids)) == 62  # every conversation exactly once


def test_a_clear_is_not_evidence_of_state(locs: paths.Locations, tmp_path: Path) -> None:
    e = make_env(locs, tmp_path)
    cid = _seed(e, 1)[0]
    repo.add_lifecycle_event(
        e.board.conn, cid, "stopped", "tmux", at="2026-10-02T10:00:00.000+00:00"
    )
    repo.add_lifecycle_event(
        e.board.conn, cid, "cleared", "board", at="2026-10-03T10:00:00.000+00:00"
    )
    e.login()
    item = e.client.get(f"/api/v1/conversations/{cid}").json()["conversation"]
    assert (item["state_source"], item["state_at"]) == ("tmux", "2026-10-02T10:00:00.000+00:00")


def test_the_live_thread_says_when_retention_shortened_it(
    locs: paths.Locations, tmp_path: Path
) -> None:
    e = make_env(locs, tmp_path)
    cid = repo.create_conversation(e.board.conn, workspace="demo", member="api", folder="/w/api")
    repo.link_launch(e.board.conn, e.launch_id, cid, "s-live")
    e.board.conn.execute("UPDATE conversation SET pruned_at = '2026-10-01' WHERE id = ?", (cid,))
    e.login()
    body = e.client.get("/api/v1/threads/api").json()
    assert body["pruned"] is True and body["conversation"] == cid


# --- US4: rename, archive, pin, clear, timeline (T062, T064) ---


def test_rename_archive_pin_and_their_refusals(locs: paths.Locations, tmp_path: Path) -> None:
    e = make_env(locs, tmp_path)
    cid = _seed(e, 1)[0]
    csrf = e.login()
    h = {"x-rubban-csrf": csrf}
    r = e.client.patch(
        f"/api/v1/conversations/{cid}", json={"title": "  Checkout flow  "}, headers=h
    )
    assert r.status_code == 200 and r.json()["conversation"]["title"] == "Checkout flow"
    for bad in ("x" * 201, "line\x07bell", "   "):
        r = e.client.patch(f"/api/v1/conversations/{cid}", json={"title": bad}, headers=h)
        assert (r.status_code, r.json()["error"]["code"]) == (400, "bad_title"), bad
    assert e.client.put(f"/api/v1/conversations/{cid}/pin", headers=h).json()["conversation"][
        "pinned"] is True  # fmt: skip
    r = e.client.patch(f"/api/v1/conversations/{cid}", json={"archived": True}, headers=h)
    assert r.json()["conversation"]["state"] == "archived"
    listed = e.client.get("/api/v1/projects/demo/conversations").json()["items"]
    assert cid not in [c["id"] for c in listed]  # hidden unless the Archived filter is on
    shown = e.client.get("/api/v1/projects/demo/conversations", params={"archived": "1"}).json()
    assert cid in [c["id"] for c in shown["items"]]
    running = repo.create_conversation(e.board.conn, workspace="demo", member="api", folder="/w")
    r = e.client.patch(f"/api/v1/conversations/{running}", json={"archived": True}, headers=h)
    assert (r.status_code, r.json()["error"]["code"]) == (409, "running")  # FR-034
    kinds = [
        x["kind"] for x in e.client.get(f"/api/v1/conversations/{cid}/timeline").json()["events"]
    ]
    assert kinds == ["renamed", "archived"]


def test_the_timeline_never_carries_content(locs: paths.Locations, tmp_path: Path) -> None:
    e = make_env(locs, tmp_path)
    cid = repo.create_conversation(e.board.conn, workspace="demo", member="api", folder="/w")
    repo.link_launch(e.board.conn, e.launch_id, cid, "s-t")
    repo.add_observation(e.board.conn, launch_id=e.launch_id, source="hook:PreToolUse",
                         kind="tool_started", detail={"tool_name": "Bash"},
                         claude_session_id="s-t")  # fmt: skip
    repo.add_observation(e.board.conn, launch_id=e.launch_id, source="hook:Stop",
                         kind="turn_ended", claude_session_id="other-session")  # fmt: skip
    e.login()
    events = e.client.get(f"/api/v1/conversations/{cid}/timeline").json()["events"]
    assert [x["kind"] for x in events] == ["tool_started"]  # another session's event stays out
    assert set(events[0]) == {"at", "kind", "source", "detail"}
    assert events[0]["detail"] == {"tool_name": "Bash"}


def test_a_refused_patch_changes_nothing(locs: paths.Locations, tmp_path: Path) -> None:
    """Codex G006-7: rename + archive on a running conversation is refused as a whole."""
    e = make_env(locs, tmp_path)
    running = repo.create_conversation(e.board.conn, workspace="demo", member="api", folder="/w",
                                       title="Before", title_source="user")  # fmt: skip
    h = {"x-rubban-csrf": e.login()}
    r = e.client.patch(f"/api/v1/conversations/{running}",
                       json={"title": "After", "archived": True}, headers=h)  # fmt: skip
    assert (r.status_code, r.json()["error"]["code"]) == (409, "running")
    c = repo.get_conversation(e.board.conn, running)
    assert c is not None and c.title == "Before" and c.state == "running"
    r = e.client.patch(f"/api/v1/conversations/{running}",
                       json={"title": "After", "archived": "yes"}, headers=h)  # fmt: skip
    assert r.status_code == 400 and repo.get_conversation(e.board.conn, running).title == "Before"  # type: ignore[union-attr]
