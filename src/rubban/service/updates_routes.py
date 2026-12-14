"""App updates on the board (017 T008; contracts/updates-api.md). Mirrors the Rust service's
``updates_routes.rs``: the same shapes, status codes and error codes.

The service never asks the release page itself: it reads and writes ``updates.toml``, reads
``<state>/updates.json`` that the desktop app writes, and leaves the desktop app a request
(research U4). Anyone signed in may see whether an update exists. Changing the settings or asking
for a check or an install needs the same right as Server settings (``Action.SETUP``) and the CSRF
header, but not the owner's password.
"""

from __future__ import annotations

import asyncio
import logging
import os
from typing import TYPE_CHECKING

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from rubban import paths, updates
from rubban.config.models import ConfigError
from rubban.service import auth
from rubban.service.authz import Action
from rubban.store import reset as reset_mod

if TYPE_CHECKING:
    from rubban.service.app import Board

log = logging.getLogger("rubban.service")
SETTINGS_KEYS = ("check", "when_found", "channel", "skipped")
_PID_MAX = 2**31 - 1


def managed(locs: paths.Locations) -> bool:
    """Whether the desktop app that wrote the state is still running (signal 0, never its
    lock). A process we may not signal counts as not running, as in the Rust port."""
    st = updates.read_state(locs)
    pid = st.app_pid if st is not None else None
    if pid is None or not 0 < pid <= _PID_MAX:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def public_state(st: updates.State | None) -> dict[str, object] | None:
    """The state as the contract shows it: no pid, no download addresses, sizes, digests or
    paths."""
    if st is None:
        return None
    o, p = st.offered, st.pending
    return {
        "checked_at": st.checked_at,
        "result": st.result,
        "failure": st.failure,
        "installed": st.installed,
        "app": st.app,
        "can_install": st.can_install,
        "offered": None if o is None else {
            "version": o.version, "prerelease": o.prerelease, "notes_url": o.notes_url,
            "file_name": o.file_name, "notes": o.notes, "notes_cut": o.notes_cut,
        },
        "pending": None if p is None else {
            "version": p.version, "verified": p.verified, "signed_by_team": p.signed_by_team,
        },
        "install": None if st.install is None else {
            "state": st.install.state, "reason": st.install.reason,
            "version": st.install.version, "step": st.install.step,
            "done": st.install.done, "total": st.install.total,
        },
    }  # fmt: skip


def body(locs: paths.Locations, can_change: bool) -> dict[str, object]:
    """The GET body. Blocking (file reads): run it in a worker thread."""
    settings_error: str | None = None
    try:
        settings = updates.load_settings(locs)
    except ConfigError as exc:
        settings, settings_error = updates.Settings(), exc.code
    s = settings.to_value()
    s["asked"] = settings.check is not None
    st = updates.read_state(locs)
    req = updates.peek_request(locs)
    return {
        "managed": managed(locs),
        "settings": s,
        "settings_error": settings_error,
        "state": public_state(st),
        "request": req.value if req is not None else None,
        "can_change": can_change,
    }


class _Refused(Exception):
    def __init__(self, status: int, code: str, field: str | None = None) -> None:
        super().__init__(code)
        self.status, self.code, self.field = status, code, field


def _save(locs: paths.Locations, changes: dict[str, object]) -> None:
    """``changes`` over the settings read inside the write lock, validated, then written; a
    wrong value writes nothing. Blocking."""
    try:
        updates.apply_settings(locs, changes)
    except ConfigError as exc:
        raise _Refused(400, exc.code, exc.detail) from None
    except OSError, paths.UnsafeLocationError:
        raise _Refused(500, "not_saved") from None


def _ask(locs: paths.Locations, action: updates.Request) -> str | None:
    """Leave ``action`` for the desktop app, or the 409 code that refuses it. Blocking."""
    try:
        on = updates.load_settings(locs).checks_on()
    except ConfigError:
        on = False
    if not on:
        return "checks_off"
    if not managed(locs):
        return "not_managed"
    if action is updates.Request.INSTALL:
        st = updates.read_state(locs) or updates.State()
        if st.offered is None and st.pending is None:
            return "nothing_to_install"
        if not st.can_install:
            return "cannot_install"
    updates.put_request(locs, action)
    return None


def mount(app: FastAPI, board: Board) -> None:
    from rubban.service import app as app_mod  # its guard pieces; avoid a cycle
    from rubban.service.app import COOKIE, CSRF_HEADER, error, json_object

    def owner(request: Request) -> auth.Session | JSONResponse:
        """The same checks as a Server settings write (``server_routes``), without the
        password."""
        s = auth.session_for(board.conn, request.cookies.get(COOKIE))
        if s is None:
            return error(401, "signed_out")
        if not auth.csrf_ok(s, request.headers.get(CSRF_HEADER)):
            return error(403, "csrf")
        if not app_mod.authorize(s.user, Action.SETUP):
            return error(403, "forbidden")
        if reset_mod.in_progress(board.locs):
            return error(503, "resetting")
        return s

    async def reply(can_change: bool, status: int = 200) -> JSONResponse:
        data = await asyncio.to_thread(body, board.locs, can_change)
        return JSONResponse(data, status_code=status)

    @app.get("/api/v1/updates")
    async def updates_get(request: Request) -> JSONResponse:
        s = auth.session_for(board.conn, request.cookies.get(COOKIE))
        if s is None:
            return error(401, "signed_out")
        # One authorize per route (Constitution VIII): reading is board.read; whether this user
        # may change it follows Server settings' rule, which is the owner's (authz.OWNER_ONLY).
        if not app_mod.authorize(s.user, Action.BOARD_READ):
            return error(403, "forbidden")
        return await reply(s.user.is_owner)

    @app.put("/api/v1/updates/settings")
    async def updates_settings(request: Request) -> JSONResponse:
        s = owner(request)
        if isinstance(s, JSONResponse):
            return s
        changes = await json_object(request)
        if not changes or any(k not in SETTINGS_KEYS for k in changes):
            return error(400, "bad_request")
        try:
            await asyncio.to_thread(_save, board.locs, changes)
        except _Refused as exc:
            if exc.field is not None:
                return error(exc.status, exc.code, field=exc.field)
            return error(exc.status, exc.code)
        log.info("update settings: %s by %s", ", ".join(changes), s.user.username)
        return await reply(True)

    @app.post("/api/v1/updates/request")
    async def updates_request(request: Request) -> JSONResponse:
        s = owner(request)
        if isinstance(s, JSONResponse):
            return s
        got = await json_object(request)
        raw = got.get("action") if got is not None else None
        if raw not in ("check", "install"):
            return error(400, "bad_request")
        action = updates.Request(raw)
        refused = await asyncio.to_thread(_ask, board.locs, action)
        if refused is not None:
            return error(409, refused)
        log.info("update request: %s by %s", action.value, s.user.username)
        return await reply(True, 202)
