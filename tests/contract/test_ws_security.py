"""FR-067/FR-068: WebSocket origin checks, sign-out closes connections, terminal off by default."""

from __future__ import annotations

from pathlib import Path

import pytest
from starlette.testclient import WebSocketTestSession
from starlette.websockets import WebSocketDisconnect

from rubban import paths
from rubban.config import models as cfg
from rubban.service.terminal import TerminalProxy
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


def test_terminal_enabled_without_ttyd_says_missing(
    locs: paths.Locations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastapi.testclient import TestClient

    from rubban.service import terminal as term_mod
    from rubban.service.app import create_app

    monkeypatch.setattr(term_mod.shutil, "which", lambda _name: None)
    e = make_env(locs, tmp_path, cfg.Service.model_validate({"terminal": {"enabled": True}}))
    e.board.terminal = TerminalProxy(locs.runtime, 15)
    client = TestClient(create_app(e.board), base_url=BOARD)
    e.login(client=client)
    (card,) = client.get("/api/v1/cards").json()["cards"]
    assert card["terminal_available"] is False and card["terminal_state"] == "missing"

    # Opening it anyway gets a stable code, never a bare 500 (akhiq T090 cycle 4 W5).
    def no_ttyd(*_a: object, **_k: object) -> object:
        raise FileNotFoundError("ttyd")

    monkeypatch.setattr(term_mod.subprocess, "Popen", no_ttyd)
    r = client.get(f"/term/{e.launch_id}/")
    assert r.status_code == 503 and r.json()["error"]["code"] == "terminal_unavailable"
    with (
        pytest.raises(WebSocketDisconnect) as exc,
        client.websocket_connect(f"/term/{e.launch_id}/ws", headers={"origin": BOARD}) as ws,
    ):
        ws.receive_bytes()
    assert exc.value.code == 1011


def test_terminal_requires_session_and_origin_when_enabled(
    locs: paths.Locations, tmp_path: Path
) -> None:
    e = make_env(locs, tmp_path, cfg.Service.model_validate({"terminal": {"enabled": True}}))
    e.board.terminal = TerminalProxy(locs.runtime, 15)
    from fastapi.testclient import TestClient

    from rubban.service.app import create_app

    client = TestClient(create_app(e.board), base_url=BOARD)
    assert client.get(f"/term/{e.launch_id}/").status_code == 401  # before any proxying
    with (
        pytest.raises(WebSocketDisconnect) as exc,
        client.websocket_connect(
            f"/term/{e.launch_id}/ws", headers={"origin": "http://evil.test"}
        ) as ws,
    ):
        ws.receive_bytes()
    assert exc.value.code == 4403
    with (
        pytest.raises(WebSocketDisconnect) as exc,
        client.websocket_connect(f"/term/{e.launch_id}/ws", headers={"origin": BOARD}) as ws,
    ):
        ws.receive_bytes()
    assert exc.value.code == 4401
    assert e.board.terminal.procs == {}  # nothing was started for an unauthenticated request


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


def test_terminal_leave_scroll_cancels_only_rubbans_own_pane_in_copy_mode(
    locs: paths.Locations, tmp_path: Path, tmux_socket: str
) -> None:
    """010 FR-020: after a wheel, the board's held key reaches the program because this route
    takes the launch's pane out of tmux copy mode first. Signed in, CSRF, the terminal's own
    authorisation; it cancels only a pane in copy mode, only in the launch's own Rubban session,
    and never types anything into the program."""
    import subprocess

    from fastapi.testclient import TestClient

    from rubban.launch import tmux
    from rubban.service.app import create_app
    from rubban.store import repo

    e = make_env(locs, tmp_path, cfg.Service.model_validate({"terminal": {"enabled": True}}))
    e.board.terminal = TerminalProxy(locs.runtime, 15)
    client = TestClient(create_app(e.board), base_url=BOARD)
    url = f"/api/v1/cards/{e.launch_id}/terminal/leave-scroll"
    sock = ["tmux", "-L", tmux_socket, "-f", "/dev/null"]
    cwd = tmp_path / "ws" / "api"
    cwd.mkdir(parents=True, exist_ok=True)
    tmux.create_session(name="rub_demo_api", workspace="demo", member="api", cwd=cwd,
                        window="claude", argv=["cat"])  # fmt: skip
    # The user's own session, in copy mode, which a launch row wrongly names (never touched).
    subprocess.run([*sock, "new-session", "-d", "-s", "mine", "-n", "claude", "cat"], check=True)

    def mode(session: str) -> str:
        return subprocess.run(
            [*sock, "display-message", "-p", "-t", f"={session}:=claude", "#{pane_in_mode}"],
            capture_output=True, text=True, check=True,
        ).stdout.strip()  # fmt: skip

    def screen(session: str) -> str:
        return subprocess.run([*sock, "capture-pane", "-p", "-t", f"={session}:=claude"],
                              capture_output=True, text=True, check=True).stdout  # fmt: skip

    for s in ("rub_demo_api", "mine"):
        subprocess.run([*sock, "copy-mode", "-t", f"={s}:=claude"], check=True)
    assert client.post(url).status_code == 401  # signed out
    csrf = e.login("owner", client=client)
    r = client.post(url)
    assert r.status_code == 403 and r.json()["error"]["code"] == "csrf"
    assert mode("rub_demo_api") == "1"  # nothing done for a refused request
    r = client.post(url, headers={"x-rubban-csrf": csrf})
    assert r.status_code == 200 and r.json() == {"left": True}
    assert mode("rub_demo_api") == "0"
    # Not in a mode: nothing to do, and nothing typed into the program.
    before = screen("rub_demo_api")
    r = client.post(url, headers={"x-rubban-csrf": csrf})
    assert r.status_code == 200 and r.json() == {"left": False}
    assert screen("rub_demo_api") == before and mode("rub_demo_api") == "0"
    # A launch that names a session Rubban did not start: refused by the session's own tags.
    other = repo.record_launch(
        e.board.conn, workspace="demo", member="api", kind="member_session", tmux_session="mine",
        tmux_window="claude", argv=["claude"], settings_path=None, cwd=str(cwd),
    )  # fmt: skip
    r = client.post(f"/api/v1/cards/{other}/terminal/leave-scroll", headers={"x-rubban-csrf": csrf})
    assert r.status_code == 200 and r.json() == {"left": False}
    assert mode("mine") == "1"
    # An unknown card is not found.
    r = client.post("/api/v1/cards/nope/terminal/leave-scroll", headers={"x-rubban-csrf": csrf})
    assert r.status_code == 404
