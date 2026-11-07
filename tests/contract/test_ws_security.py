"""FR-067/FR-068: WebSocket origin checks, sign-out closes connections, terminal off by default."""

from __future__ import annotations

from pathlib import Path

import pytest
from starlette.testclient import WebSocketTestSession
from starlette.websockets import WebSocketDisconnect

from rubban import paths
from rubban.config import models as cfg
from rubban.service import termbridge
from rubban.service.terminal import Terminals
from tests.contract.conftest import Env, make_env

BOARD = "http://testserver"  # the test client addresses WebSockets to host "testserver"


def snapshot(ws: WebSocketTestSession) -> dict[str, dict[str, object]]:
    """The hello + summary + workspace + cards + threads messages every live connection starts
    with (002 added the summary of every project)."""
    return {m["type"]: m for m in (ws.receive_json() for _ in range(5))}


def test_live_refuses_foreign_origin(env: Env) -> None:
    env.login()
    with (
        pytest.raises(WebSocketDisconnect) as exc,
        env.client.websocket_connect("/api/v1/live", headers={"origin": "http://evil.test"}) as ws,
    ):
        ws.receive_json()
    assert exc.value.code == 4403


def test_live_refuses_without_session(env: Env) -> None:
    with (
        pytest.raises(WebSocketDisconnect) as exc,
        env.client.websocket_connect("/api/v1/live", headers={"origin": BOARD}) as ws,
    ):
        ws.receive_json()
    assert exc.value.code == 4401


def test_live_sends_cards_with_source_and_age(env: Env) -> None:
    env.login()
    with env.client.websocket_connect("/api/v1/live", headers={"origin": BOARD}) as ws:
        msgs = snapshot(ws)
        assert set(msgs) == {"hello", "summary", "workspace", "cards", "threads"}
        assert msgs["workspace"]["workspace"] == "demo"
        (card,) = msgs["cards"]["cards"]  # type: ignore[misc]
        assert card["name"] == "api"
        assert {"lane", "reason", "source", "age_seconds", "remote_control"} <= set(card)
        # Started without Remote Control (the default, D-27): no link at all, not even the
        # Claude app's list, since the app cannot reach this session.
        assert card["remote_control"] is None


def test_allowed_origins_accepted(locs: paths.Locations, tmp_path: Path) -> None:
    e = make_env(
        locs,
        tmp_path,
        cfg.Service.model_validate({"allowed_origins": ["https://board.example.com"]}),
    )
    e.login()
    with e.client.websocket_connect(
        "/api/v1/live", headers={"origin": "https://board.example.com"}
    ) as ws:
        assert ws.receive_json()["type"] == "hello"


def test_the_public_address_is_an_accepted_origin(locs: paths.Locations, tmp_path: Path) -> None:
    """015 FR-023: the board reached through its proxy opens the live feed; another origin not."""
    svc = cfg.Service.model_validate({"access": {"public_url": "https://board.example.net"}})
    e = make_env(locs, tmp_path, svc)
    e.login()
    with e.client.websocket_connect(
        "/api/v1/live", headers={"origin": "https://board.example.net"}
    ) as ws:
        assert ws.receive_json()["type"] == "hello"
    with (
        pytest.raises(WebSocketDisconnect),
        e.client.websocket_connect(
            "/api/v1/live", headers={"origin": "https://other.example.net"}
        ) as ws,
    ):
        ws.receive_json()


def test_revoke_closes_open_connections(env: Env) -> None:
    """The owner revokes the brother through the real endpoint; his live feed closes (4401)."""
    from fastapi.testclient import TestClient

    owner = TestClient(env.client.app, base_url="http://testserver")  # type: ignore[arg-type]
    csrf = env.login("owner", client=owner)
    env.login("brother")
    with env.client.websocket_connect("/api/v1/live", headers={"origin": BOARD}) as ws:
        snapshot(ws)
        r = owner.post(f"/api/v1/users/{env.other.id}/revoke", headers={"x-rubban-csrf": csrf})
        assert r.status_code == 200
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
        assert exc.value.code == 4401
    assert env.client.get("/api/v1/me").status_code == 401


def test_terminal_is_404_for_everyone_when_disabled(env: Env) -> None:
    env.login()
    r = env.client.get(f"/term/{env.launch_id}/")
    assert r.status_code == 404
    cards = env.client.get("/api/v1/cards").json()["cards"]
    assert cards[0]["terminal_available"] is False
    assert cards[0]["terminal_state"] == "off"


def test_terminal_socket_contract(locs: paths.Locations, tmp_path: Path, tmux_socket: str) -> None:
    """016 wire contract and FR-016: the checks come first and start nothing; then image and live,
    junk text ignored, a key reaches the real session, an oversized frame closes, and an ended
    sign-in closes with 4401. A socket on a launch that is not there says 4404."""
    from fastapi.testclient import TestClient

    from rubban.launch import tmux
    from rubban.service.app import create_app
    from rubban.service.termbridge import MAX_INPUT_FRAME

    del tmux_socket
    e = make_env(locs, tmp_path, cfg.Service.model_validate({"terminal": {"enabled": True}}))
    (tmp_path / "ws" / "api").mkdir(parents=True, exist_ok=True)
    tmux.create_session(name="rub_demo_api", workspace="demo", member="api",
                        cwd=tmp_path / "ws" / "api", window="claude", argv=["cat"])  # fmt: skip
    e.board.terminal = Terminals()
    client = TestClient(create_app(e.board), base_url=BOARD)
    url = f"/term/{e.launch_id}/ws?cols=100&rows=30"

    def refused(headers: dict[str, str], where: str = url) -> int:
        with pytest.raises(WebSocketDisconnect) as exc, client.websocket_connect(
            where, headers=headers) as ws:  # fmt: skip
            ws.receive_bytes()
        return exc.value.code

    assert refused({"origin": "http://evil.test"}) == 4403
    assert refused({"origin": BOARD}) == 4401
    assert [s.name for s in tmux.list_sessions()] == ["rub_demo_api"]  # no viewer was started
    csrf = e.login(client=client)
    assert refused({"origin": BOARD}, "/term/nope/ws") in (4403, 4404)
    assert client.get(f"/term/{e.launch_id}/").status_code == 404  # no pages any more

    def open_view(ws: WebSocketTestSession) -> None:
        assert ws.receive_json() == {"t": "reset"}
        assert ws.receive_json() == {"t": "size", "cols": 100, "rows": 30, "mine": True}
        while ws.receive().get("text") != '{"t": "live"}':
            pass

    with client.websocket_connect(url, headers={"origin": BOARD}) as ws:
        open_view(ws)
        for junk in ("not json", '{"t":"size","cols":1,"rows":5}', '{"t":"other"}', "[]",
                     '{"t":"size","cols":true,"rows":5}'):  # fmt: skip
            ws.send_text(junk)
        ws.send_bytes(b"rubban-typed\r")
        seen = b""
        while b"rubban-typed" not in seen:  # echoed by the real session's `cat`
            seen += ws.receive().get("bytes") or b""
        ws.send_bytes(b"x" * (MAX_INPUT_FRAME + 1))
        with pytest.raises(WebSocketDisconnect) as exc:
            while True:
                ws.receive_bytes()
        assert exc.value.code == 1009
    with client.websocket_connect(url, headers={"origin": BOARD}) as ws:
        open_view(ws)
        assert (
            client.post("/api/v1/auth/logout", headers={"x-rubban-csrf": csrf}).status_code == 200
        )
        with pytest.raises(WebSocketDisconnect) as exc:
            while True:
                ws.receive_bytes()
        assert exc.value.code == 4401
    assert refused({"origin": BOARD}) == 4401


def test_expired_session_live_socket_is_closed_by_broadcast(env: Env) -> None:
    """Any broadcast (here: the owner marks a card seen) closes sockets whose sign-in expired."""
    from fastapi.testclient import TestClient

    owner = TestClient(env.client.app, base_url="http://testserver")  # type: ignore[arg-type]
    csrf = env.login("owner", client=owner)
    env.login("brother")
    with env.client.websocket_connect("/api/v1/live", headers={"origin": BOARD}) as ws:
        snapshot(ws)
        env.board.conn.execute(
            "UPDATE auth_session SET expires_at = '2000-01-01T00:00:00+00:00' WHERE user_id = ?",
            (env.other.id,),
        )
        owner.post(f"/api/v1/cards/{env.launch_id}/opened", headers={"x-rubban-csrf": csrf})
        with pytest.raises(WebSocketDisconnect) as exc:
            while True:
                ws.receive_json()
        assert exc.value.code == 4401


def test_logout_closes_that_sessions_connections(env: Env) -> None:
    csrf = env.login("brother")
    with env.client.websocket_connect("/api/v1/live", headers={"origin": BOARD}) as ws:
        snapshot(ws)
        r = env.client.post("/api/v1/auth/logout", headers={"x-rubban-csrf": csrf})
        assert r.status_code == 200
        with pytest.raises(WebSocketDisconnect) as exc:
            while True:
                ws.receive_json()
        assert exc.value.code == 4401


def test_removing_a_user_closes_their_connections(env: Env) -> None:
    from fastapi.testclient import TestClient

    owner = TestClient(env.client.app, base_url="http://testserver")  # type: ignore[arg-type]
    csrf = env.login("owner", client=owner)
    env.login("brother")
    with env.client.websocket_connect("/api/v1/live", headers={"origin": BOARD}) as ws:
        snapshot(ws)
        r = owner.delete(f"/api/v1/users/{env.other.id}", headers={"x-rubban-csrf": csrf})
        assert r.status_code == 200
        with pytest.raises(WebSocketDisconnect) as exc:
            while True:
                ws.receive_json()
        assert exc.value.code == 4401
    assert env.client.get("/api/v1/me").status_code == 401


def test_a_failed_live_update_closes_the_feed_instead_of_going_quiet(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """akhiq T090 cycle 4 W7: a broadcast that fails never leaves the board looking live."""
    from fastapi.testclient import TestClient

    from rubban.service import live as app_mod  # the live feed (002 T028)

    owner = TestClient(env.client.app, base_url="http://testserver")  # type: ignore[arg-type]
    csrf = env.login("owner", client=owner)
    env.login("brother")
    with env.client.websocket_connect("/api/v1/live", headers={"origin": BOARD}) as ws:
        snapshot(ws)

        def broken(*_a: object, **_k: object) -> list[object]:
            raise RuntimeError("snapshot failed")

        monkeypatch.setattr(app_mod, "cards_for", broken)
        owner.post(f"/api/v1/cards/{env.launch_id}/opened", headers={"x-rubban-csrf": csrf})
        with pytest.raises(WebSocketDisconnect) as exc:
            while True:
                ws.receive_json()
        assert exc.value.code == 1011


def test_a_failed_live_connect_is_a_server_error_not_a_sign_out(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """akhiq T090 cycle 5: 4401 means "signed out" to the board; a failure on connect is 1011."""
    from rubban.service import live as app_mod  # the live feed (002 T028)

    env.login("brother")

    def broken(*_a: object, **_k: object) -> list[object]:
        raise RuntimeError("snapshot failed")

    monkeypatch.setattr(app_mod, "cards_for", broken)
    with (
        pytest.raises(WebSocketDisconnect) as exc,
        env.client.websocket_connect("/api/v1/live", headers={"origin": BOARD}) as ws,
    ):
        while True:
            ws.receive_json()
    assert exc.value.code == 1011
    assert env.client.get("/api/v1/me").status_code == 200  # still signed in


def test_a_frame_that_is_not_the_live_protocol_closes_1003(env: Env) -> None:
    """akhiq T090 cycle 6 I3: bad JSON is the viewer's mistake, never "signed out" (4401)."""
    env.login("brother")
    with env.client.websocket_connect("/api/v1/live", headers={"origin": BOARD}) as ws:
        snapshot(ws)
        ws.send_text("this is not json")
        with pytest.raises(WebSocketDisconnect) as exc:
            while True:
                ws.receive_json()
    assert exc.value.code == 1003


def test_only_pointer_movement_skips_the_per_frame_check() -> None:
    assert termbridge.is_motion(b"\x1b[<35;10;4M\x1b[<32;11;4M")  # moved, moved while held
    for pressed in (b"\x1b[<0;10;4M", b"\x1b[<0;10;4m", b"\x1b[<35;10;4Mx", b"y", b"\x1b[I", b""):
        assert not termbridge.is_motion(pressed)  # a click, a key or anything else is checked
