"""The room: the lead's conversation on the board (FR-083 to FR-087; Constitution VI, the room
exception). Only the user's room messages and the lead's final replies are ever kept."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rubban import hookfwd, paths
from rubban.config import models as cfg
from rubban.service import composer as comp
from rubban.service.app import create_app
from rubban.service.ingest import Ingest
from rubban.store import repo
from tests.contract.conftest import Env, make_env
from tests.contract.test_composer import FakeTmux

ARABIC = "ما الذي يتغيّر في صفحة الأسعار؟"


def room_env(
    locs: paths.Locations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, lead: bool = True
) -> tuple[Env, FakeTmux, str, str | None]:
    e = make_env(locs, tmp_path, cfg.Service.model_validate({"composer": {"enabled": True}}))
    lead_id = None
    if lead:
        lead_id = repo.record_launch(
            e.board.conn, workspace="demo", member=None, kind="lead_session",
            tmux_session="rub_demo_lead", tmux_window="claude", argv=["claude"],
            settings_path=None, cwd=str(tmp_path / "lead"),
        )  # fmt: skip
        repo.bind_claude_session(e.board.conn, lead_id, "lead-conv")
        repo.add_observation(
            e.board.conn, launch_id=lead_id, source="hook:x", kind="session_started"
        )
    e.client = TestClient(create_app(e.board), base_url="http://testserver")
    fake = FakeTmux()
    for name in ("paste", "press_enter", "capture"):
        monkeypatch.setattr(comp.tmux, name, getattr(fake, name))
    monkeypatch.setattr(comp, "SETTLE_SECONDS", 0)
    return e, fake, e.login(), lead_id


def send(e: Env, csrf: str, body: dict[str, object]):  # type: ignore[no-untyped-def]
    return e.client.post("/api/v1/room", json=body, headers={"x-rubban-csrf": csrf})


def test_mentions_reach_the_lead_exactly_once_and_are_kept(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    e, fake, csrf, _ = room_env(locs, tmp_path, monkeypatch)
    r = send(e, csrf, {"mentions": ["api"], "text": f"  {ARABIC}  "})
    assert r.status_code == 202, r.text
    assert fake.events == [("paste", f"@api {ARABIC}"), ("enter", "rub_demo_lead")]
    (msg,) = e.client.get("/api/v1/room").json()["messages"]
    assert msg["author"] == "user" and msg["user"] == "owner"
    assert msg["mentions"] == ["api"] and msg["text"] == ARABIC  # stored as typed, trimmed


@pytest.mark.parametrize(
    "body",
    [
        {"mentions": ["stranger"], "text": "hi"},
        {"mentions": ["all", "api"], "text": "hi"},
        {"mentions": "api", "text": "hi"},
    ],
)
def test_bad_mentions_are_refused_and_nothing_is_sent(  # type: ignore[no-untyped-def]
    locs, tmp_path, monkeypatch, body
) -> None:
    e, fake, csrf, _ = room_env(locs, tmp_path, monkeypatch)
    assert send(e, csrf, body).status_code == 400
    assert fake.events == [] and e.client.get("/api/v1/room").json()["messages"] == []


def test_no_lead_running(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    e, fake, csrf, _ = room_env(locs, tmp_path, monkeypatch, lead=False)
    r = send(e, csrf, {"mentions": [], "text": "hi"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "no_lead"
    assert fake.events == []


def test_a_message_that_was_not_delivered_is_not_kept(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    e, _fake, csrf, lead_id = room_env(locs, tmp_path, monkeypatch)
    repo.add_observation(e.board.conn, launch_id=lead_id, source="hook:x", kind="prompt_submitted")
    repo.add_observation(e.board.conn, launch_id=lead_id, source="hook:x", kind="tool_started")
    r = send(e, csrf, {"mentions": [], "text": "hi"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "working"
    assert e.client.get("/api/v1/room").json()["messages"] == []


def _envelope(member: str, reply: str, session: str) -> bytes:
    payload = {"hook_event_name": "Stop", "session_id": session, "last_assistant_message": reply}
    return json.dumps(hookfwd.envelope(payload, "demo", member)).encode()


def test_only_the_bound_leads_reply_is_kept(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    e, _fake, _csrf, _lead_id = room_env(locs, tmp_path, monkeypatch)
    ingest = Ingest(e.board.conn)
    repo.bind_claude_session(e.board.conn, e.launch_id, "api-conv")
    ingest.handle(_envelope("api", "a member's reply", "api-conv"))  # members: never kept
    ingest.handle(_envelope("lead", "a stranger's reply", "someone-else"))  # unbound: never
    ingest.handle(_envelope("lead", "app needs a /prices endpoint", "lead-conv"))
    messages = e.client.get("/api/v1/room").json()["messages"]
    assert [(m["author"], m["text"]) for m in messages] == [
        ("lead", "app needs a /prices endpoint")
    ]


def test_forwarder_keeps_reply_text_for_the_lead_only() -> None:
    payload = {"hook_event_name": "Stop", "session_id": "s", "last_assistant_message": "x" * 20}
    assert hookfwd.envelope(payload, "demo", "lead")["reply"] == "x" * 20
    assert "reply" not in hookfwd.envelope(payload, "demo", "api")
    prompt = {"hook_event_name": "UserPromptSubmit", "session_id": "s", "prompt": "secret"}
    assert "secret" not in json.dumps(hookfwd.envelope(prompt, "demo", "lead"))
    long = {**payload, "last_assistant_message": "y" * (hookfwd.REPLY_MAX + 5)}
    env = hookfwd.envelope(long, "demo", "lead")
    assert len(str(env["reply"])) == hookfwd.REPLY_MAX and env["reply_truncated"] is True


def test_clear_and_retention(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    e, _fake, csrf, lead_id = room_env(locs, tmp_path, monkeypatch)
    monkeypatch.setattr(repo, "ROOM_KEEP_MAX", 3)
    for i in range(5):
        repo.add_room_message(
            e.board.conn, workspace="demo", launch_id=lead_id, author="lead", text=f"m{i}"
        )
    texts = [m["text"] for m in e.client.get("/api/v1/room").json()["messages"]]
    assert texts == ["m2", "m3", "m4"]  # only the newest are kept
    repo.add_room_message(
        e.board.conn, workspace="demo", launch_id=lead_id, author="lead", text="old",
        created_at="2000-01-01T00:00:00.000+00:00",
    )  # fmt: skip
    assert "old" not in [m["text"] for m in e.client.get("/api/v1/room").json()["messages"]]
    r = e.client.delete("/api/v1/room", headers={"x-rubban-csrf": csrf})
    assert r.status_code == 200 and e.client.get("/api/v1/room").json()["messages"] == []


def test_live_feed_sends_the_thread_only_when_it_changes(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    e, _fake, csrf, _ = room_env(locs, tmp_path, monkeypatch)
    with e.client.websocket_connect("/api/v1/live", headers={"origin": "http://testserver"}) as ws:
        first = [ws.receive_json() for _ in range(4)]
        assert [m["type"] for m in first] == ["hello", "workspace", "cards", "room"]
        send(e, csrf, {"mentions": ["all"], "text": "status?"})
        update = [ws.receive_json() for _ in range(3)]
        room = next(m for m in update if m["type"] == "room")
        assert room["messages"][-1]["mentions"] == ["all"]
        e.client.post(f"/api/v1/cards/{e.launch_id}/opened", headers={"x-rubban-csrf": csrf})
        quiet = [ws.receive_json() for _ in range(2)]
        assert [m["type"] for m in quiet] == ["workspace", "cards"]  # unchanged room: not resent
