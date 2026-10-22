"""009 contracts/console-api.md: the rub console's routes and life (FR-003, FR-004, FR-010,
SC-003, SC-006), over a real state database and a private tmux server. ttyd is not needed for
these: only the proxy (covered by the terminal's own tests) uses it."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from rubban import paths
from rubban.config import models as cfg
from rubban.launch import tmux
from rubban.service import auth
from rubban.service import console as console_mod
from rubban.service.app import create_app
from rubban.service.terminal import TerminalProxy
from tests.contract.conftest import Env, make_env

BOARD = "http://testserver"
ON = {"terminal": {"enabled": True}, "console": {"enabled": True}}


@pytest.fixture
def on(locs: paths.Locations, tmp_path: Path, tmux_socket: str,
       monkeypatch: pytest.MonkeyPatch) -> Iterator[Env]:  # fmt: skip
    """The console on, ttyd and tmux "installed", and a stand-in console program: ``cat``, so
    nothing here depends on the real prompt (tests/unit/test_console.py covers that)."""
    del tmux_socket
    monkeypatch.setattr(console_mod, "unavailable", lambda: None)
    real = tmux.create_console

    def create(*, name: str, cwd: Path, argv: list[str], env: dict[str, str]) -> None:
        assert argv[:5] == [sys.executable, "-P", "-m", "rubban.cli", "console"]
        assert env == {"EDITRC": os.devnull, "INPUTRC": os.devnull}
        real(name=name, cwd=cwd, argv=["cat", "-"], env=env)

    monkeypatch.setattr(tmux, "create_console", create)
    e = make_env(locs, tmp_path, cfg.Service.model_validate(ON))
    e.board.terminal = TerminalProxy(locs.runtime, 15)
    e.board.console = console_mod.ConsoleManager(15, e.board.terminal)
    e.client = TestClient(create_app(e.board), base_url=BOARD)
    yield e
    asyncio.run(e.board.console.end_all())


def owner_client(e: Env) -> tuple[TestClient, dict[str, str]]:
    c = TestClient(e.client.app, base_url=BOARD)
    return c, {"x-rubban-csrf": e.login("owner", client=c)}


def sign_in_id(e: Env, user: auth.User) -> str:
    rows = e.board.conn.execute(
        "SELECT id FROM auth_session WHERE user_id = ? ORDER BY expires_at DESC", (user.id,)
    ).fetchall()
    return str(rows[0][0])


@pytest.mark.parametrize("service", [{}, {"console": {"enabled": True}}])
def test_off_means_404_for_everyone(
    locs: paths.Locations, tmp_path: Path, service: dict[str, object]
) -> None:
    """FR-004: off by default, or with the terminal off: every console address is unknown."""
    e = make_env(locs, tmp_path, cfg.Service.model_validate(service))
    routes = (("GET", "/api/v1/console"), ("POST", "/api/v1/console"),
              ("DELETE", "/api/v1/console"), ("POST", "/api/v1/console/leave-scroll"),
              ("GET", "/console/"))  # fmt: skip
    # Signed out: 401 as when it is on; signed in (owner or not): 404 as a non-owner gets when on.
    for method, path in routes:
        assert e.client.request(method, path, json={}).status_code == 401, (method, path)
    for user in ("owner", "brother"):
        csrf = e.login(user)
        for method, path in routes:
            r = e.client.request(method, path, headers={"x-rubban-csrf": csrf}, json={})
            assert r.status_code == 404 and r.json()["error"]["code"] == "not_found", (user, path)
        with pytest.raises(WebSocketDisconnect) as exc, e.client.websocket_connect(
            "/console/ws", headers={"origin": BOARD}) as ws:  # fmt: skip
            ws.receive_bytes()
        assert exc.value.code == 4403
    e.client.cookies.clear()
    with pytest.raises(WebSocketDisconnect) as exc, e.client.websocket_connect(
        "/console/ws", headers={"origin": "http://evil.test"}) as ws:  # fmt: skip
        ws.receive_bytes()
    assert exc.value.code == 4403  # Origin first, as when on (review round 2)
    e.login("owner")
    assert e.client.get("/api/v1/me").json()["console"] == "off"


def test_routes_refuse_signed_out_non_owner_csrf_and_foreign_origin(on: Env) -> None:
    """FR-003, SC-003: signed out 401/4401; not the owner 404/4403 and nothing started; a change
    without the CSRF header 403; a WebSocket from a foreign page 4403."""
    for method, path in (("GET", "/api/v1/console"), ("POST", "/api/v1/console"),
                         ("DELETE", "/api/v1/console"), ("POST", "/api/v1/console/leave-scroll"),
                         ("GET", "/console/")):  # fmt: skip
        assert on.client.request(method, path, json={}).status_code == 401, (method, path)
    with pytest.raises(WebSocketDisconnect) as exc, on.client.websocket_connect(
        "/console/ws", headers={"origin": BOARD}) as ws:  # fmt: skip
        ws.receive_bytes()
    assert exc.value.code == 4401
    other = TestClient(on.client.app, base_url=BOARD)
    csrf = on.login("brother", client=other)
    for method, path in (("GET", "/api/v1/console"), ("POST", "/api/v1/console"),
                         ("DELETE", "/api/v1/console"), ("POST", "/api/v1/console/leave-scroll"),
                         ("GET", "/console/")):  # fmt: skip
        r = other.request(method, path, json={}, headers={"x-rubban-csrf": csrf})
        assert r.status_code == 404 and r.json()["error"]["code"] == "not_found", (method, path)
    assert "console" not in other.get("/api/v1/me").json()
    with pytest.raises(WebSocketDisconnect) as exc, other.websocket_connect(
        "/console/ws", headers={"origin": BOARD}) as ws:  # fmt: skip
        ws.receive_bytes()
    assert exc.value.code == 4403
    c, h = owner_client(on)
    assert c.post("/api/v1/console", json={}).status_code == 403  # no CSRF header
    assert c.delete("/api/v1/console").status_code == 403
    with pytest.raises(WebSocketDisconnect) as exc, c.websocket_connect(
        "/console/ws", headers={"origin": "http://evil.test"}) as ws:  # fmt: skip
        ws.receive_bytes()
    assert exc.value.code == 4403
    with pytest.raises(WebSocketDisconnect) as exc, c.websocket_connect(
        "/console/ws", headers={"origin": BOARD}) as ws:  # fmt: skip
        ws.receive_bytes()
    assert exc.value.code == console_mod.WS_CLOSE_NONE  # the owner, but no console yet
    assert on.board.console is not None and on.board.console.consoles == {}
    assert c.get("/api/v1/me").json()["console"] == "on"
    del h


def test_one_console_per_sign_in_reused_until_ended(on: Env) -> None:
    """FR-010: open reuses this sign-in's console; another sign-in gets its own; DELETE ends it;
    an unknown project is refused."""
    assert on.board.console is not None
    c, h = owner_client(on)
    assert c.get("/api/v1/console").json() == {"state": "none", "reason": None, "project": None}
    r = c.post("/api/v1/console", json={"project": "nope"}, headers=h)
    assert r.status_code == 404 and r.json()["error"]["code"] == "unknown_project"
    first = c.post("/api/v1/console", json={"project": "demo"}, headers=h).json()
    assert first == {"state": "running", "reason": None, "project": "demo"}
    again = c.post("/api/v1/console", json={"project": None}, headers=h).json()
    assert again["project"] == "demo"  # the running one, unchanged
    phone, h2 = owner_client(on)
    phone.post("/api/v1/console", json={}, headers=h2)
    assert len(on.board.console.consoles) == 2
    assert sorted(tmux.console_sessions()) == sorted(
        x.name for x in on.board.console.consoles.values()
    )
    assert c.delete("/api/v1/console", headers=h).json() == {"ok": True}
    assert c.get("/api/v1/console").json()["state"] == "none"
    assert len(tmux.console_sessions()) == 1  # the phone's stays


def test_concurrent_opens_make_one_console(on: Env) -> None:
    """Research C16: two opens at once for one sign-in never make two consoles."""
    assert on.board.console is not None
    manager = on.board.console
    on.login("owner")
    session = auth.session_for(on.board.conn, on.client.cookies.get("rubban_session"))
    assert session is not None

    async def both() -> None:
        await asyncio.gather(*(manager.open(on.board.conn, session, None, "127.0.0.1")
                               for _ in range(3)))  # fmt: skip

    asyncio.run(both())
    assert len(manager.consoles) == 1 and len(tmux.console_sessions()) == 1


def test_ended_sign_in_idle_and_exited_consoles_end(on: Env) -> None:
    """SC-006, FR-010: a revoked sign-in's console ends at the next check; an idle one ends; a
    console whose program exited is forgotten."""
    manager = on.board.console
    assert manager is not None
    c, h = owner_client(on)
    c.post("/api/v1/console", json={}, headers=h)
    sid = sign_in_id(on, on.owner)
    auth.revoke_user_sessions(on.board.conn, on.owner.id)
    started = time.monotonic()
    asyncio.run(manager.tick(on.board.conn))
    assert manager.consoles == {} and tmux.console_sessions() == []
    assert time.monotonic() - started < 5
    del sid
    c, h = owner_client(on)
    c.post("/api/v1/console", json={}, headers=h)
    (con,) = manager.consoles.values()
    con.last_key = time.time() - 3600
    pane = tmux.console_pane(con.name)
    assert pane is not None and time.time() - pane[1] < 60  # just made: output is recent
    manager.idle_minutes = 0  # anything older than now is idle
    time.sleep(1.1)
    asyncio.run(manager.tick(on.board.conn))
    assert manager.consoles == {}
    manager.idle_minutes = 15
    c.post("/api/v1/console", json={}, headers=h)
    (con,) = manager.consoles.values()
    tmux.kill_console(con.name)  # as if the program exited (exit, Ctrl-D)
    assert c.get("/api/v1/console").json()["state"] == "none"


def test_ending_stops_a_command_that_ignores_hang_up(tmux_socket: str, tmp_path: Path) -> None:
    """Research C15: a console's command that ignores SIGHUP and SIGTERM still stops when the
    console ends; a session on the user's own tmux server stays."""
    del tmux_socket
    pidfile = tmp_path / "child.pid"
    script = tmp_path / "stubborn.py"
    script.write_text(
        "import os, signal, subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import signal, time\\n"
        "signal.signal(signal.SIGHUP, signal.SIG_IGN)\\nsignal.signal(signal.SIGTERM, "
        "signal.SIG_IGN)\\ntime.sleep(60)'])\n"
        f"open({str(pidfile)!r}, 'w').write(str(child.pid))\n"
        "child.wait()\n"
    )
    tmux.create_console(name="rubcon_s", cwd=tmp_path, argv=[sys.executable, str(script)], env={})
    tmux.create_session(name="rub_demo_api", workspace="demo", member="api", cwd=tmp_path,
                        window="claude", argv=["sleep", "60"])  # fmt: skip
    deadline = time.monotonic() + 5
    while not pidfile.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    child = int(pidfile.read_text())
    started = time.monotonic()
    console_mod.stop_program("rubcon_s")
    assert time.monotonic() - started < 5
    time.sleep(0.2)
    with pytest.raises(ProcessLookupError):
        os.kill(child, 0)
    assert tmux.console_sessions() == []
    assert tmux.find("rub_demo_api") is not None  # the user's server: untouched


def test_a_service_start_leaves_no_console_from_before(tmux_socket: str, tmp_path: Path) -> None:
    """SC-006: leftovers end at start whatever the switches (kill_leftovers runs before serving
    in the runner even when the console is off)."""
    del tmux_socket
    tmux.create_console(name="rubcon_old", cwd=tmp_path, argv=["cat", "-"], env={})
    console_mod.kill_leftovers()
    assert tmux.console_sessions() == []
    console_mod.kill_leftovers()  # nothing left: fine


def test_leave_scroll_reaches_only_this_consoles_pane(on: Env) -> None:
    """010 FR-020 for the console: only a pane in copy mode, only this sign-in's console."""
    c, h = owner_client(on)
    assert c.post("/api/v1/console/leave-scroll", headers=h).status_code == 404  # none yet
    c.post("/api/v1/console", json={}, headers=h)
    assert on.board.console is not None
    (con,) = on.board.console.consoles.values()
    assert c.post("/api/v1/console/leave-scroll", headers=h).json() == {"left": False}
    server = ["tmux", "-L", tmux.console_socket(), "-f", str(tmux.CONSOLE_CONF)]
    subprocess.run([*server, "copy-mode", "-t", f"={con.name}:={tmux.CONSOLE_WINDOW}"],
                   check=True)  # fmt: skip
    assert c.post("/api/v1/console/leave-scroll", headers=h).json() == {"left": True}


def test_an_open_that_cannot_start_says_why_and_a_running_console_stays_running(
    on: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-012 (review E1): POST answers 503 with the reason; W7: a running console is running
    whatever the host lacks now (Principle V)."""
    c, h = owner_client(on)
    monkeypatch.setattr(console_mod, "unavailable", lambda: "ttyd_missing")
    r = c.post("/api/v1/console", json={}, headers=h)
    assert r.status_code == 503
    why = {"code": "console_unavailable", "params": {"reason": "ttyd_missing"}}
    assert r.json()["error"] == why
    assert c.get("/api/v1/console").json()["state"] == "unavailable"
    monkeypatch.setattr(console_mod, "unavailable", lambda: None)
    c.post("/api/v1/console", json={}, headers=h)
    monkeypatch.setattr(console_mod, "unavailable", lambda: "ttyd_missing")
    assert c.get("/api/v1/console").json() == {"state": "running", "reason": None, "project": None}
    assert c.post("/api/v1/console", json={}, headers=h).json()["state"] == "running"


class StubTtyd:
    """A stand-in for ttyd's WebSocket on a Unix socket, in a thread of its own: it echoes
    output, so the proxy runs as it does with the real one."""

    def __init__(self, path: Path) -> None:
        import threading

        import websockets

        self.path = str(path)
        self.loop = asyncio.new_event_loop()
        ready = threading.Event()

        async def echo(ws: websockets.ServerConnection) -> None:
            async for m in ws:
                await ws.send(m)

        async def main() -> None:
            self.server = await websockets.unix_serve(echo, self.path, subprotocols=[
                websockets.Subprotocol("tty")])  # fmt: skip
            ready.set()
            await self.server.wait_closed()

        self.thread = threading.Thread(target=lambda: self.loop.run_until_complete(main()),
                                       daemon=True)  # fmt: skip
        self.thread.start()
        ready.wait(5)

    def stop(self) -> None:
        self.loop.call_soon_threadsafe(self.server.close)
        self.thread.join(5)


def test_a_signed_out_console_socket_closes_4401_within_5_s(
    on: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SC-006 (review W9): the socket half, through the real proxy (a stub ttyd behind it). Keys
    count as activity; while the socket is open the ttyd's idle sweep leaves it (review E2)."""
    from types import SimpleNamespace

    manager = on.board.console
    assert manager is not None and on.board.terminal is not None
    stub = StubTtyd(Path("/tmp") / f"rubstub-{os.getpid()}.sock")
    ttyd = SimpleNamespace(socket=stub.path, last_used=time.monotonic(),
                           proc=SimpleNamespace(poll=lambda: None))  # fmt: skip

    async def start_view(key: str, base: str, view: list[str]) -> object:
        del base, view
        on.board.terminal.procs[key] = ttyd  # type: ignore[assignment]
        return ttyd

    monkeypatch.setattr(on.board.terminal, "start_view", start_view)
    killed: list[str] = []

    async def kill(key: str) -> None:
        killed.append(key)
        on.board.terminal.procs.pop(key, None)

    monkeypatch.setattr(on.board.terminal, "kill", kill)
    c, h = owner_client(on)
    c.post("/api/v1/console", json={}, headers=h)
    (con,) = manager.consoles.values()
    try:
        with c.websocket_connect("/console/ws", headers={"origin": BOARD}) as ws:
            before = con.last_key
            ws.send_text("1{}")  # a resize: not a key
            assert ws.receive_bytes() == b"1{}"
            assert con.last_key == before
            ws.send_text("0x")  # ttyd's input frame: a key
            assert ws.receive_bytes() == b"0x"
            assert con.last_key > before
            ttyd.last_used = time.monotonic() - 3600  # long silent: still busy, still kept
            asyncio.run(on.board.terminal.stop_idle())
            assert con.key in on.board.terminal.procs and killed == []
            auth.revoke_user_sessions(on.board.conn, on.owner.id)
            started = time.monotonic()
            with pytest.raises(WebSocketDisconnect) as exc:
                while True:
                    ws.receive_bytes()
            assert exc.value.code == 4401
            assert time.monotonic() - started < 5
    finally:
        stub.stop()


@pytest.mark.parametrize("body", ["[]", "42", '"text"', "null", "{not json"])
def test_a_body_that_is_not_an_object_opens_nothing(on: Env, body: str) -> None:
    """As every board route (review E2): 400, and no console."""
    c, h = owner_client(on)
    r = c.post("/api/v1/console", content=body, headers={**h, "content-type": "application/json"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "bad_request"
    assert on.board.console is not None and on.board.console.consoles == {}


def test_open_and_end_at_once_leave_no_console_untracked(on: Env) -> None:
    """Research C16 (review E3): an open and an end racing leave the map and tmux agreeing."""
    manager = on.board.console
    assert manager is not None
    on.login("owner")
    session = auth.session_for(on.board.conn, on.client.cookies.get("rubban_session"))
    assert session is not None

    async def race() -> None:
        await asyncio.gather(manager.open(on.board.conn, session, None, "127.0.0.1"),
                             manager.end(session.id),
                             manager.open(on.board.conn, session, None, "127.0.0.1"),
                             manager.end(session.id))  # fmt: skip

    asyncio.run(race())
    assert sorted(x.name for x in manager.consoles.values()) == sorted(tmux.console_sessions())


def test_a_check_that_read_an_old_console_never_ends_its_replacement(
    on: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Final review 3: the watch reads a pane outside the lock; if that console is ended and a
    new one opened meanwhile, the old reading ("gone") ends nothing."""
    manager = on.board.console
    assert manager is not None
    on.login("owner")
    session = auth.session_for(on.board.conn, on.client.cookies.get("rubban_session"))
    assert session is not None
    real = tmux.console_pane
    entered, release = threading.Event(), threading.Event()

    async def scenario() -> tuple[str, str]:
        old = await manager.open(on.board.conn, session, None, "127.0.0.1")
        assert old is not None

        def pane(name: str) -> tuple[int, float] | None:
            if name != old.name or entered.is_set():
                return real(name)  # every other reading (ending it, the new one) is real
            entered.set()  # the watch's reading: held until the console has been replaced
            release.wait(5)
            return None  # the old console's program is gone

        monkeypatch.setattr(tmux, "console_pane", pane)
        watch = asyncio.create_task(manager.tick(on.board.conn))
        await asyncio.to_thread(entered.wait, 5)
        await manager.end(session.id)
        new = await manager.open(on.board.conn, session, None, "127.0.0.1")
        assert new is not None
        release.set()
        await watch
        return old.name, new.name

    old, new = asyncio.run(scenario())
    assert manager.consoles[session.id].name == new
    assert tmux.console_sessions() == [new]
    assert old != new


@pytest.mark.parametrize("failure", [tmux.TmuxError("tmux_failed", "no server"),
                                     FileNotFoundError("tmux")])  # fmt: skip
def test_a_console_tmux_could_not_stop_is_stopped_on_a_later_tick(
    on: Env, monkeypatch: pytest.MonkeyPatch, failure: Exception
) -> None:
    """Final review 4: an End that cannot reach tmux keeps the program on a list the watch works
    through, never forgotten while it still runs."""
    manager = on.board.console
    assert manager is not None
    on.login("owner")
    session = auth.session_for(on.board.conn, on.client.cookies.get("rubban_session"))
    assert session is not None
    c = asyncio.run(manager.open(on.board.conn, session, None, "127.0.0.1"))
    assert c is not None
    real_pane, real_kill = tmux.console_pane, tmux.kill_console

    def refused(name: str) -> None:
        raise failure  # tmux refused, or (review 5) no tmux at all

    monkeypatch.setattr(tmux, "console_pane", refused)
    monkeypatch.setattr(tmux, "kill_console", refused)
    asyncio.run(manager.end(session.id))
    assert manager.consoles == {} and manager.stopping == {c.name}
    assert tmux.console_sessions() == [c.name]  # still running: not forgotten
    asyncio.run(manager.tick(on.board.conn))
    assert manager.stopping == {c.name}  # tmux still refused: kept
    monkeypatch.setattr(tmux, "console_pane", real_pane)
    monkeypatch.setattr(tmux, "kill_console", real_kill)
    asyncio.run(manager.tick(on.board.conn))
    assert manager.stopping == set() and tmux.console_sessions() == []


def test_a_tmux_that_cannot_be_read_never_ends_a_console(
    on: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review W1: a timeout or a refused socket is unknown, not "the program exited" (V)."""
    manager = on.board.console
    assert manager is not None
    c, h = owner_client(on)
    c.post("/api/v1/console", json={}, headers=h)
    real = tmux._exec  # pyright: ignore[reportPrivateUsage]

    def timed_out(argv: list[str], text_in: str | None = None) -> subprocess.CompletedProcess[str]:
        if "display-message" in argv:
            return subprocess.CompletedProcess(argv, 124, "", "tmux timed out")
        return real(argv, text_in)

    monkeypatch.setattr(tmux, "_exec", timed_out)
    with pytest.raises(tmux.TmuxError):
        tmux.console_pane(next(iter(manager.consoles.values())).name)
    asyncio.run(manager.tick(on.board.conn))
    assert len(manager.consoles) == 1
    assert c.get("/api/v1/console").json()["state"] == "running"
