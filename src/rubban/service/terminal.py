"""Web terminal: ttyd behind the board's sign-in (research R8, E18; FR-050, FR-067, FR-068).

Off unless ``terminal.enabled``. When on, one ttyd per session is started on demand, listening
only on an owner-only Unix socket in the runtime dir (0700 — ttyd makes the socket 0660), and
attached to the session's real tmux session. The board reverse-proxies HTTP and WebSocket to it
after sign-in, authorisation and an Origin check. ttyd is never reachable directly. Idle ttyd
processes are stopped; connections close when their sign-in ends.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import secrets
import shutil
import sqlite3
import subprocess
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import httpx
import websockets
from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import JSONResponse, Response
from starlette.websockets import WebSocketDisconnect

from rubban import paths
from rubban.launch import partner, tmux
from rubban.service import auth, proxyheaders
from rubban.service.authz import Action, authorize
from rubban.store import repo

if TYPE_CHECKING:
    from rubban.service.app import Board

PREFIX = "/term"
# xterm.js renderer ttyd's client uses: "dom" draws text at every device pixel ratio (010 T033).
TERMINAL_RENDERER = "dom"
# ttyd's own colours, from the board's --terminal-* tokens (kept equal by a test, XII).
TERMINAL_THEME = '{"background": "#0b1218", "foreground": "#d9e4ea", "cursor": "#5cc3be"}'
SESSION_CHECK_SECONDS = 2.0


@dataclass
class _Ttyd:
    proc: subprocess.Popen[bytes]
    socket: str
    last_used: float


def _reap(t: _Ttyd) -> None:
    with contextlib.suppress(ProcessLookupError):
        t.proc.terminate()
    try:
        t.proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        t.proc.kill()  # never leave an untracked ttyd behind
        t.proc.wait(timeout=3)
    with contextlib.suppress(FileNotFoundError):
        os.unlink(t.socket)


@dataclass
class TerminalProxy:
    runtime: paths.Path
    idle_minutes: int
    procs: dict[str, _Ttyd] = field(default_factory=dict[str, _Ttyd])
    starting: dict[str, asyncio.Lock] = field(default_factory=lambda: defaultdict(asyncio.Lock))
    sockets: dict[str, set[WebSocket]] = field(default_factory=lambda: defaultdict(set))

    @property
    def available(self) -> bool:
        return shutil.which("ttyd") is not None

    async def _start(self, launch: repo.Launch) -> _Ttyd:
        return await self.start_view(launch.id, f"{PREFIX}/{launch.id}", self._view(launch))

    async def start_view(self, key: str, base: str, view: list[str]) -> _Ttyd:
        """The ttyd for ``key`` (a launch id, or a console's key, 009), serving ``view`` under
        ``base``. One start per key at a time: concurrent requests share one ttyd, so none is
        ever spawned outside ``procs`` (and so outside idle cleanup and shutdown)."""
        async with self.starting[key]:
            existing = self.procs.get(key)
            if existing is not None and existing.proc.poll() is None:
                existing.last_used = time.monotonic()
                return existing
            if existing is not None:
                await self._kill(key)  # exited: reap it and free its socket path
            return await self._spawn(key, base, view)

    async def _spawn(self, key: str, base: str, view: list[str]) -> _Ttyd:
        paths.ensure_private_dir(self.runtime)
        sock = str(self.runtime / f"t-{secrets.token_hex(4)}.sock")  # short: AF_UNIX path limit
        argv = [
            shutil.which("ttyd") or "ttyd", "-W", "-i", sock,
            "-b", base,
            # The board's terminal colours and a readable size (client options, not the session).
            "-t", f"theme={TERMINAL_THEME}", "-t", "fontSize=14",
            # ttyd's default WebGL renderer draws no text at a device pixel ratio above 1 (phones,
            # HiDPI); the DOM renderer draws at every ratio (010 plan.md, T033, MEASURED).
            "-t", f"rendererType={TERMINAL_RENDERER}",
            *view,
        ]  # fmt: skip
        proc = subprocess.Popen(  # noqa: S603 — fixed argv, no shell
            argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        t = _Ttyd(proc, sock, time.monotonic())
        self.procs[key] = t  # tracked before any await: a cancelled start is still reaped
        deadline = time.monotonic() + 5
        while not os.path.exists(sock) and time.monotonic() < deadline and proc.poll() is None:
            await asyncio.sleep(0.02)  # never block the loop that also ingests hooks
        return t

    @staticmethod
    def _view(launch: repo.Launch) -> list[str]:
        """A partner shell is viewed on its own tmux server, every session on the main one."""
        if launch.kind == partner.KIND:
            return partner.view_argv(launch)
        return tmux.view_argv(launch.tmux_session, launch.tmux_window or tmux.CLAUDE_WINDOW)

    async def stop_idle(self) -> None:
        limit = self.idle_minutes * 60
        for lid, t in list(self.procs.items()):
            busy = any(True for _ in self.sockets.get(lid, ()))
            if t.proc.poll() is not None or (not busy and time.monotonic() - t.last_used > limit):
                await self._kill(lid)

    async def kill(self, key: str) -> None:
        """Stop the ttyd for ``key`` now (a console that ended, 009)."""
        await self._kill(key)

    async def _kill(self, launch_id: str) -> None:
        t = self.procs.pop(launch_id, None)
        lock = self.starting.get(launch_id)
        if lock is not None and not lock.locked():
            del self.starting[launch_id]  # keep the map bounded by live terminals
        if t is None:
            return
        # Waiting runs in a worker thread: the event loop keeps serving hooks meanwhile.
        await asyncio.to_thread(_reap, t)

    async def stop_all(self) -> None:
        for lid in list(self.procs):
            await self._kill(lid)

    async def close_sessions(self, session_ids: set[str]) -> None:
        for sockets in self.sockets.values():
            for ws in list(sockets):
                if getattr(ws.state, "rubban_session", None) in session_ids:
                    with contextlib.suppress(Exception):
                        await ws.close(code=4401)

    async def close_dead_sessions(self, conn: sqlite3.Connection) -> None:
        for sockets in self.sockets.values():
            for ws in list(sockets):
                sid = getattr(ws.state, "rubban_session", None)
                if sid is not None and not auth.session_alive(conn, sid):
                    with contextlib.suppress(Exception):
                        await ws.close(code=4401)

    async def close_launch(self, launch_id: str, code: int) -> None:
        """Close every terminal socket open on one launch with ``code`` and stop its ttyd
        (007 W9.3: a partner shell whose tool was turned off)."""
        for ws in list(self.sockets.get(launch_id, ())):
            with contextlib.suppress(Exception):
                await ws.close(code=code)
        await self._kill(launch_id)

    def mount(self, app: FastAPI, board: Board) -> None:
        from rubban.service.app import (  # local: avoid import cycle
            COOKIE,
            CSRF_HEADER,
            WS_CLOSE_FORBIDDEN,
            error,
            tool_on,
        )

        def session_launch(
            cookie: str | None, card_id: str
        ) -> tuple[auth.Session, repo.Launch] | str:
            session = auth.session_for(board.conn, cookie)
            if session is None:
                return "signed_out"
            launch = repo.get_launch(board.conn, card_id)
            # A partner shell (007 W9.4) is the owner's: its action is asked instead, once.
            # (``is_partner``: the ``partner`` module is imported here and stays unshadowed.)
            is_partner = launch is not None and launch.kind == partner.KIND
            action = Action.PARTNER_SHELL if is_partner else Action.SESSION_TERMINAL
            if not authorize(session.user, action, card_id):
                return "forbidden"
            if launch is None or launch.ended_at is not None or launch.kind == "aux_window":
                return "not_found"
            if is_partner and not tool_on(board.workspace(launch.workspace), "partner"):
                return "not_found"  # only while the project's partner tool is on (W9.3)
            return session, launch

        @app.post("/api/v1/cards/{card_id}/terminal/leave-scroll")
        async def term_leave_scroll(card_id: str, request: Request) -> Response:
            """010 FR-020: the terminal's next key after a wheel goes to the program, not tmux
            copy mode. The board holds that key, calls this, then sends the same key (and only
            it). Same sign-in and authorisation as the terminal, plus the CSRF header; only a
            pane of this launch's own Rubban session, and only while in copy mode."""
            cookie = request.cookies.get(COOKIE)
            signed_in = auth.session_for(board.conn, cookie)
            if signed_in is None:
                return error(401, "signed_out")
            if not auth.csrf_ok(signed_in, request.headers.get(CSRF_HEADER)):
                return error(403, "csrf")
            found = session_launch(cookie, card_id)
            if isinstance(found, str):
                return error(
                    401 if found == "signed_out" else (404 if found == "not_found" else 403), found
                )
            _session, launch = found
            del _session
            # No card action reaches a partner shell (007 W6): there the key goes on as pressed.
            if launch.kind == partner.KIND:
                return error(404, "not_found")
            window = launch.tmux_window or tmux.CLAUDE_WINDOW
            try:
                left = await asyncio.to_thread(
                    tmux.leave_copy_mode, launch.tmux_session, launch.workspace, window
                )
            except OSError, tmux.TmuxError:
                return error(503, "terminal_unavailable")
            return JSONResponse({"left": left})

        @app.websocket(PREFIX + "/{card_id}/ws")
        async def term_ws(ws: WebSocket, card_id: str) -> None:
            headers = {k.lower(): v for k, v in ws.headers.items()}
            peer = ws.client.host if ws.client else ""
            origin = proxyheaders.resolve(
                peer=peer, scheme="https" if ws.url.scheme == "wss" else "http",
                host=ws.headers.get("host", ""), headers=headers, trusted=board.trusted,
            )  # fmt: skip
            if not proxyheaders.origin_allowed(
                ws.headers.get("origin"), origin, board.service.accepted_origins()
            ):
                await ws.close(code=4403)
                return
            found = session_launch(ws.cookies.get(COOKIE), card_id)
            if isinstance(found, str):
                await ws.close(code=4401 if found == "signed_out" else 4403)
                return
            session, launch = found
            try:
                t = await self._start(launch)
            except OSError, tmux.TmuxError:  # ttyd or tmux missing or failing
                await ws.close(code=1011)
                return
            await ws.accept(subprotocol="tty")
            ws.state.rubban_session = session.id
            if launch.kind == partner.KIND:
                # Registered under the project's partner lock, then checked again (007 review
                # P2): a change that turned partner off meanwhile closed only the sockets it
                # knew of, so this one closes itself, and its ttyd stops.
                async with board.partner_locks[launch.workspace]:
                    self.sockets[card_id].add(ws)
                    if not isinstance(session_launch(ws.cookies.get(COOKIE), card_id), tuple):
                        await self.close_launch(card_id, WS_CLOSE_FORBIDDEN)
                        self.sockets[card_id].discard(ws)
                        return
            else:
                self.sockets[card_id].add(ws)
            try:
                async with websockets.unix_connect(
                    t.socket,
                    uri=f"ws://ttyd{PREFIX}/{card_id}/ws",  # ttyd serves under its -b base path
                    subprotocols=[websockets.Subprotocol("tty")],
                ) as up:

                    async def down_to_up() -> None:
                        while True:
                            msg = await ws.receive()
                            if msg["type"] == "websocket.disconnect":
                                return
                            if not auth.session_alive(board.conn, session.id):
                                return
                            t.last_used = time.monotonic()
                            data: Any = (  # bytes or str, as the browser sent it
                                msg.get("bytes")
                                if msg.get("bytes") is not None
                                else msg.get("text", "")
                            )
                            await up.send(data)

                    async def up_to_down() -> None:
                        async for m in up:
                            await ws.send_bytes(m if isinstance(m, bytes) else m.encode())

                    async def watch_session() -> None:
                        # Output must stop when the sign-in ends, even if the viewer types nothing.
                        while auth.session_alive(board.conn, session.id):
                            await asyncio.sleep(SESSION_CHECK_SECONDS)

                    tasks = [
                        asyncio.create_task(down_to_up()),
                        asyncio.create_task(up_to_down()),
                        asyncio.create_task(watch_session()),
                    ]
                    _done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                    for p in pending:
                        p.cancel()
            except OSError, websockets.WebSocketException, WebSocketDisconnect:
                pass
            finally:
                self.sockets[card_id].discard(ws)
                # A sign-in that ended (logout, expiry, revocation) closes with 4401, like the
                # live feed, so the board knows to show sign-in rather than "offline".
                ended = not auth.session_alive(board.conn, session.id)
                with contextlib.suppress(Exception):
                    await ws.close(code=4401 if ended else 1000)

        @app.get(PREFIX + "/{card_id}/{rest:path}")
        async def term_http(card_id: str, rest: str, request: Request) -> Response:
            found = session_launch(request.cookies.get(COOKIE), card_id)
            if isinstance(found, str):
                return error(
                    401 if found == "signed_out" else (404 if found == "not_found" else 403), found
                )
            _session, launch = found
            del _session
            # ttyd or tmux missing or failing: a stable code, never a bare 500 (akhiq T090 W5).
            try:
                t = await self._start(launch)
                transport = httpx.AsyncHTTPTransport(uds=t.socket)
                async with httpx.AsyncClient(transport=transport, base_url="http://ttyd") as client:
                    r = await client.get(
                        f"{PREFIX}/{card_id}/{rest}", params=dict(request.query_params)
                    )
            except OSError, tmux.TmuxError, httpx.HTTPError:
                return error(503, "terminal_unavailable")
            return Response(
                r.content, status_code=r.status_code, media_type=r.headers.get("content-type")
            )
