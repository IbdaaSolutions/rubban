"""The rub console in the service (009 US1, US3; contracts/console-api.md).

One console per board sign-in: a ``rub console`` program in a session on the consoles' own tmux
server (``tmux.console_server``: Rubban's configuration, no key that reaches a shell), viewed
through the terminal's bridge (``termbridge``) behind the board's sign-in, owner only. A control
client ignores key tables, so the configuration does not bound it: the bridge's fixed commands
do, and they send only hex bytes to this console's pane. Mounted only while ``[console] enabled``
and ``[terminal] enabled``; otherwise every console address is unknown (404), to the owner too.

A console ends when its program exits, when it has been idle (no key through the board and no
output) for the terminal's idle limit, when its sign-in ends, and when the service stops or
starts. Ending stops its whole process group, a command that ignores the hang-up included
(research C15); sessions that command started live on the user's tmux server and stay.
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import os
import secrets
import shutil
import signal
import sqlite3
import sys
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import JSONResponse, Response

from rubban.config import models as cfg
from rubban.launch import tmux
from rubban.service import auth, proxyheaders, termbridge
from rubban.service.authz import Action, authorize
from rubban.service.terminal import Terminals

if TYPE_CHECKING:
    from rubban.service.app import Board

PREFIX = "/console"
API = "/api/v1/console"
STOP_WAIT = 2.0  # SIGTERM, then SIGKILL after this many seconds (research C15)
WS_CLOSE_NONE = 4404  # no console for this sign-in
WS_CLOSE_SIGNED_OUT = 4401


@dataclass
class Console:
    token: str
    user_id: str
    project: str | None  # the project it opened with; ``use`` changes the program's own
    address: str
    last_key: float = field(default_factory=time.time)  # wall clock, as tmux activity (C16)

    @property
    def name(self) -> str:
        return f"rubcon_{self.token}"


def unavailable() -> str | None:
    """Why no console can start here, or None."""
    if shutil.which("tmux") is None:
        return "tmux_missing"
    return None


def stop_program(name: str) -> bool:
    """End a console: SIGTERM to its process group (the console leads it), SIGKILL to what is
    left after ``STOP_WAIT``, then the tmux session (with its viewers). False when tmux could not
    be reached to end it (the caller tries again). Blocking: call it in a worker thread."""
    try:
        try:
            pane = tmux.console_pane(name)
        except tmux.TmuxError:
            pane = None  # unreadable: still try to end the session below
        if pane is not None:
            group = pane[0]
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(group, signal.SIGTERM)
                end = time.monotonic() + STOP_WAIT
                while time.monotonic() < end:
                    os.killpg(group, 0)  # ProcessLookupError once the group is empty
                    time.sleep(0.05)
                os.killpg(group, signal.SIGKILL)
        tmux.kill_console(name)
    except tmux.TmuxError, OSError:  # OSError: tmux itself missing now (final review 5)
        return False
    return True


def kill_leftovers() -> None:
    """Every console the consoles' server still has (a crash, or a service stopped while one was
    open) ends: at every service start, whatever the switches (research C16)."""
    with contextlib.suppress(tmux.TmuxError):
        for name in tmux.console_sessions():
            stop_program(name)


@dataclass
class ConsoleManager:
    idle_minutes: int
    terminal: Terminals
    consoles: dict[str, Console] = field(default_factory=dict[str, Console])  # by sign-in id
    locks: defaultdict[str, asyncio.Lock] = field(default_factory=lambda: defaultdict(asyncio.Lock))
    sockets: defaultdict[str, set[WebSocket]] = field(
        default_factory=lambda: defaultdict(set[WebSocket])
    )
    # Ended consoles whose program tmux could not be reached to stop: tried again every tick, so
    # none is left running untracked (final review 4).
    stopping: set[str] = field(default_factory=set[str])

    async def open(
        self, conn: sqlite3.Connection, session: auth.Session, project: str | None, address: str
    ) -> Console | None:
        """This sign-in's console, started when it has none. One at a time per sign-in; the
        sign-in is checked again under the lock, so an ended sign-in never gets a console."""
        sid = session.id
        async with self.locks[sid]:
            c = self.consoles.get(sid)
            if c is not None:
                if await asyncio.to_thread(tmux.console_pane, c.name) is not None:
                    return c
                await self._end(sid, c)  # its program exited
            if not auth.session_alive(conn, sid):
                return None
            c = Console(token=secrets.token_hex(6), user_id=session.user.id, project=project,
                        address=address)  # fmt: skip
            argv = [sys.executable, "-P", "-m", "rubban.cli", "console",
                    *(["--project", project] if project else []),
                    "--user-id", c.user_id, "--address", address]  # fmt: skip
            # The line editor's own files are never read (research C13).
            env = {"EDITRC": os.devnull, "INPUTRC": os.devnull}
            await asyncio.to_thread(
                tmux.create_console, name=c.name, cwd=Path.home(), argv=argv, env=env
            )
            self.consoles[sid] = c
            return c

    def get(self, session_id: str) -> Console | None:
        return self.consoles.get(session_id)

    async def end(self, session_id: str, code: int = 1000, *, only: Console | None = None) -> None:
        """End this sign-in's console. With ``only``, just that one: a check that read its pane
        outside the lock never ends a console opened since (final review 3)."""
        async with self.locks[session_id]:
            c = self.consoles.get(session_id)
            if c is not None and (only is None or c is only):
                await self._end(session_id, c, code)

    async def _close_sockets(self, session_id: str, code: int) -> None:
        for ws in list(self.sockets.get(session_id, ())):
            with contextlib.suppress(Exception):
                await ws.close(code=code)

    async def _end(self, session_id: str, c: Console, code: int = 1000) -> None:
        self.consoles.pop(session_id, None)
        await self._close_sockets(session_id, code)
        self.sockets.pop(session_id, None)
        if not await asyncio.to_thread(stop_program, c.name):
            self.stopping.add(c.name)

    async def tick(self, conn: sqlite3.Connection) -> None:
        """Forget consoles whose program exited; end idle ones and those of ended sign-ins."""
        limit = self.idle_minutes * 60
        for name in list(self.stopping):
            if await asyncio.to_thread(stop_program, name):
                self.stopping.discard(name)
        # Ended sign-ins first, every socket closed (4401, as the live feed) before any program is
        # stopped, so several at once still close within 5 s (SC-006).
        dead = [sid for sid in list(self.consoles) if not auth.session_alive(conn, sid)]
        for sid in dead:
            await self._close_sockets(sid, WS_CLOSE_SIGNED_OUT)
        for sid in dead:
            await self.end(sid, WS_CLOSE_SIGNED_OUT)
        for sid in list(self.consoles):
            c = self.consoles.get(sid)
            if c is None:
                continue
            try:
                pane = await asyncio.to_thread(tmux.console_pane, c.name)
            except tmux.TmuxError:
                continue  # unreadable now: decide next time, never end on a guess
            if pane is None or time.time() - max(c.last_key, pane[1]) > limit:
                await self.end(sid, only=c)

    async def end_all(self) -> None:
        for sid in list(self.consoles):
            await self.end(sid)
        await asyncio.to_thread(kill_leftovers)

    def mount(self, app: FastAPI, board: Board) -> None:
        from rubban.service.app import (  # local: avoid import cycle
            COOKIE,
            CSRF_HEADER,
            error,
            json_object,
            request_origin,
        )

        def owner(cookie: str | None) -> auth.Session | str:
            s = auth.session_for(board.conn, cookie)
            if s is None:
                return "signed_out"
            # A non-owner learns nothing about a console: the same 404 as when it is off.
            return s if authorize(s.user, Action.CONSOLE) else "not_found"

        def allowed(request: Request, *, write: bool = False) -> auth.Session | JSONResponse:
            """The board's order, on and off alike (app.py ``console_off``): signed in (401),
            the CSRF header for a change (403), then the one authorisation (404 if refused)."""
            s = auth.session_for(board.conn, request.cookies.get(COOKIE))
            if s is None:
                return error(401, "signed_out")
            if write and not auth.csrf_ok(s, request.headers.get(CSRF_HEADER)):
                return error(403, "csrf")
            if not authorize(s.user, Action.CONSOLE):
                return error(404, "not_found")
            return s

        def state(s: auth.Session) -> JSONResponse:
            # A running console is running, whatever the host lacks now (Principle V).
            c = self.get(s.id)
            why = None if c is not None else unavailable()
            return JSONResponse({
                "state": "running" if c is not None else ("unavailable" if why else "none"),
                "reason": why,
                "project": c.project if c is not None else None,
            })  # fmt: skip

        @app.get(API)
        async def console_state(request: Request) -> Response:
            s = allowed(request)
            if isinstance(s, JSONResponse):
                return s
            c = self.get(s.id)
            gone = False
            if c is not None:
                with contextlib.suppress(tmux.TmuxError):  # unreadable now: not "ended" (V)
                    gone = await asyncio.to_thread(tmux.console_pane, c.name) is None
            if gone:  # its program exited: say so now, not at the next tick
                await self.end(s.id, only=c)
            return state(s)

        @app.post(API)
        async def console_open(request: Request) -> Response:
            s = allowed(request, write=True)
            if isinstance(s, JSONResponse):
                return s
            body = await json_object(request)
            if body is None:
                return error(400, "bad_request")
            project = body.get("project")
            if project is not None and (
                not isinstance(project, str) or not cfg.SLUG_RE.fullmatch(project)
                or project not in board.projects()
            ):  # fmt: skip
                return error(404, "unknown_project")
            why = unavailable()
            if why is not None and self.get(s.id) is None:
                return error(503, "console_unavailable", reason=why)  # FR-012: and why
            address = request_origin(board, request).client
            try:  # only an address reaches the record and tmux's argv; else the peer's own
                address = str(ipaddress.ip_address(address))
            except ValueError:
                address = request.client.host if request.client else "unknown"
            try:
                await self.open(board.conn, s, project, address)
            except OSError, tmux.TmuxError:
                return error(503, "terminal_unavailable")
            return state(s)

        @app.delete(API)
        async def console_end(request: Request) -> Response:
            s = allowed(request, write=True)
            if isinstance(s, JSONResponse):
                return s
            await self.end(s.id)
            return JSONResponse({"ok": True})

        @app.websocket(PREFIX + "/ws")
        async def console_ws(ws: WebSocket) -> None:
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
            # Accepted first: a browser reads a close code only on an accepted socket.
            await ws.accept()
            s = owner(ws.cookies.get(COOKIE))
            if isinstance(s, str):
                await ws.close(code=4401 if s == "signed_out" else 4403)
                return
            c = self.get(s.id)
            if c is None:
                await ws.close(code=WS_CLOSE_NONE)
                return
            target = termbridge.Target("console", c.name, tmux.CONSOLE_WINDOW)
            size = termbridge.size_from_query(
                ws.query_params.get("cols"), ws.query_params.get("rows")
            )
            viewer = termbridge.TmuxViewer(target, ws, self.terminal.sizes, size)
            code = termbridge.CLOSE_FAILED
            try:
                await viewer.start()
                if self.get(s.id) is not c:  # it ended meanwhile: nothing left to view
                    code = WS_CLOSE_NONE
                    return
                self.sockets[s.id].add(ws)

                def ended() -> int | None:
                    if not auth.session_alive(board.conn, s.id):
                        return WS_CLOSE_SIGNED_OUT
                    return None if self.get(s.id) is c else WS_CLOSE_NONE

                # FR-010: typing counts as activity; a resize, focus or mouse report does not.
                def key_pressed() -> None:
                    c.last_key = time.time()

                code = await termbridge.bridge(ws, viewer, ended=ended, on_key=key_pressed)
            except termbridge.TargetGoneError:
                code = WS_CLOSE_NONE
            except (OSError, tmux.TmuxError) as e:
                code = termbridge.close_code_for(e)
            finally:
                self.sockets[s.id].discard(ws)
                if not auth.session_alive(board.conn, s.id):
                    code = WS_CLOSE_SIGNED_OUT
                with contextlib.suppress(Exception):
                    await ws.close(code=code)
                await asyncio.shield(viewer.close())
