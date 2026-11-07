"""Web terminal: a session's real pane behind the board's sign-in (FR-050, FR-067, FR-068; 016).

Off unless ``terminal.enabled``. Each socket is one viewer: after the Origin check, sign-in and
authorisation it gets its own tmux control client (``termbridge``), which ends with the socket.
Sockets close when their sign-in ends. Nothing is proxied and no other process is involved.
"""

from __future__ import annotations

import asyncio
import contextlib
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from fastapi import FastAPI, WebSocket

from rubban.launch import partner, tmux
from rubban.service import auth, proxyheaders, termbridge
from rubban.service.authz import Action, authorize
from rubban.store import repo

if TYPE_CHECKING:
    from rubban.service.app import Board

PREFIX = "/term"


@dataclass
class Terminals:
    """The open terminal sockets and who sets each window's size. A viewer lives and dies with its
    socket's own handler; ``viewers`` is only so a stopping service can close them."""

    sizes: termbridge.SizeRegistry = field(default_factory=termbridge.SizeRegistry)
    sockets: dict[str, set[WebSocket]] = field(default_factory=lambda: defaultdict(set))
    viewers: set[termbridge.TmuxViewer] = field(default_factory=lambda: set())

    async def stop_all(self) -> None:
        """The service is stopping: every terminal socket closes and its viewer ends before the loop
        does, so none waits for the next start's sweep. Console viewers end with ``end_all``."""
        for sockets in list(self.sockets.values()):
            for ws in list(sockets):
                with contextlib.suppress(Exception):
                    await ws.close(code=1001)
        await asyncio.gather(*(v.close() for v in list(self.viewers)), return_exceptions=True)

    async def close_sessions(self, session_ids: set[str]) -> None:
        for sockets in list(self.sockets.values()):
            for ws in list(sockets):
                if getattr(ws.state, "rubban_session", None) in session_ids:
                    with contextlib.suppress(Exception):
                        await ws.close(code=4401)

    async def close_dead_sessions(self, conn: sqlite3.Connection) -> None:
        # A copy: another socket opens or ends while a close is awaited here.
        for sockets in list(self.sockets.values()):
            for ws in list(sockets):
                sid = getattr(ws.state, "rubban_session", None)
                if sid is not None and not auth.session_alive(conn, sid):
                    with contextlib.suppress(Exception):
                        await ws.close(code=4401)

    async def close_launch(self, launch_id: str, code: int) -> None:
        """Close every terminal socket open on one launch with ``code`` (007 W9.3: a partner
        shell whose tool was turned off)."""
        for ws in list(self.sockets.get(launch_id, ())):
            with contextlib.suppress(Exception):
                await ws.close(code=code)

    def mount(self, app: FastAPI, board: Board) -> None:
        from rubban.service.app import (  # local: avoid import cycle
            COOKIE,
            WS_CLOSE_FORBIDDEN,
            tool_on,
        )

        def session_launch(
            cookie: str | None, card_id: str
        ) -> tuple[auth.Session, repo.Launch] | int:
            """The sign-in and launch this socket may view, or the close code that refuses it."""
            session = auth.session_for(board.conn, cookie)
            if session is None:
                return termbridge.CLOSE_SIGNED_OUT
            launch = repo.get_launch(board.conn, card_id)
            # A partner shell (007 W9.4) is the owner's: its action is asked instead, once.
            # (``is_partner``: the ``partner`` module is imported here and stays unshadowed.)
            is_partner = launch is not None and launch.kind == partner.KIND
            action = Action.PARTNER_SHELL if is_partner else Action.SESSION_TERMINAL
            if not authorize(session.user, action, card_id):
                return termbridge.CLOSE_FORBIDDEN
            if launch is None or launch.ended_at is not None or launch.kind == "aux_window":
                return termbridge.CLOSE_ENDED
            if is_partner and not tool_on(board.workspace(launch.workspace), "partner"):
                return termbridge.CLOSE_FORBIDDEN  # only while the partner tool is on (W9.3)
            return session, launch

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
                await ws.close(code=4403)  # a foreign page never gets a socket at all
                return
            # Accepted first: a browser reads a close code only on an accepted socket, and the
            # board must tell "signed out" and "ended" (never retry) from a network failure.
            await ws.accept()
            found = session_launch(ws.cookies.get(COOKIE), card_id)
            if isinstance(found, int):
                await ws.close(code=found)
                return
            session, launch = found
            server = "partner" if launch.kind == partner.KIND else "main"
            target = termbridge.Target(
                server, launch.tmux_session, launch.tmux_window or tmux.CLAUDE_WINDOW
            )
            size = termbridge.size_from_query(
                ws.query_params.get("cols"), ws.query_params.get("rows")
            )
            viewer = termbridge.TmuxViewer(target, ws, self.sizes, size)
            self.viewers.add(viewer)
            code = termbridge.CLOSE_FAILED
            try:
                await viewer.start()
                ws.state.rubban_session = session.id
                if launch.kind == partner.KIND:
                    # Registered under the project's partner lock, then checked again (007 review
                    # P2): a change that turned partner off meanwhile closed only the sockets it
                    # knew of, so this one closes itself, and its viewer ends.
                    async with board.partner_locks[launch.workspace]:
                        self.sockets[card_id].add(ws)
                        if not isinstance(session_launch(ws.cookies.get(COOKIE), card_id), tuple):
                            await self.close_launch(card_id, WS_CLOSE_FORBIDDEN)
                            return
                else:
                    self.sockets[card_id].add(ws)

                def ended() -> int | None:
                    if not auth.session_alive(board.conn, session.id):
                        return termbridge.CLOSE_SIGNED_OUT
                    now = repo.get_launch(board.conn, card_id)
                    return termbridge.CLOSE_ENDED if now is None or now.ended_at else None

                code = await termbridge.bridge(ws, viewer, ended=ended)
            except termbridge.TargetGoneError:
                code = termbridge.CLOSE_ENDED
            except (OSError, tmux.TmuxError) as e:  # tmux missing, too old or failing
                code = termbridge.close_code_for(e)
            finally:
                held = self.sockets.get(card_id)
                if held is not None:
                    held.discard(ws)
                    if not held:
                        del self.sockets[card_id]
                # A sign-in that ended (logout, expiry, revocation) closes with 4401, like the
                # live feed, so the board knows to show sign-in rather than "offline".
                if not auth.session_alive(board.conn, session.id):
                    code = termbridge.CLOSE_SIGNED_OUT
                with contextlib.suppress(Exception):
                    await ws.close(code=code)
                await asyncio.shield(viewer.close())
                self.viewers.discard(viewer)
