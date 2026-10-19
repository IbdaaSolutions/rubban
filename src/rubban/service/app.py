"""The board service: HTTP + WebSocket API, the built board, the public catalogue
(contracts/service-api.md; FR-040 to FR-068).

Every route except sign-in, the public catalogue and static assets requires a signed-in session,
and every authenticated route calls ``authorize`` exactly once. State-changing routes require
the CSRF header. WebSocket upgrades check ``Origin``. Live and terminal connections are closed
when their sign-in ends. Routes are ``async`` so they share the service's event-loop thread
(and its SQLite connection) with hook ingest. The exception is password hashing at sign-in and
user creation: it runs in a worker thread so a slow hash never stalls the loop, using the same
connection, whose access SQLite serialises.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import sqlite3
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, cast

from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import FileResponse, JSONResponse, Response
from starlette.websockets import WebSocketDisconnect

from rubban import messages, paths
from rubban.config import models as cfg
from rubban.launch import lock
from rubban.service import auth, proxyheaders
from rubban.service.authz import Action, authorize
from rubban.service.composer import (
    MAX_CHARS,
    Composer,
    answerable,
    block_reason,
    command_digest,
    text_problem,
)
from rubban.service.reconcile import Reconciler
from rubban.service.state import Card, derive
from rubban.store import repo

COOKIE = "rubban_session"
CSRF_HEADER = "x-rubban-csrf"
if TYPE_CHECKING:
    from rubban.service.terminal import TerminalProxy

log = logging.getLogger("rubban.service")
STATIC = Path(__file__).resolve().parent / "static"
WS_CLOSE_SIGNED_OUT = 4401
WS_CLOSE_FORBIDDEN = 4403
ROOM_EVERYONE = "all"  # the lead's mention for every member (lead_template.md)


@dataclass
class Board:
    conn: sqlite3.Connection
    locs: paths.Locations
    service: cfg.Service
    reconciler: Reconciler | None = None
    terminal: TerminalProxy | None = None  # attached when enabled
    composer: Composer | None = None
    live: dict[str, set[WebSocket]] = field(default_factory=lambda: defaultdict(set))
    owners: dict[WebSocket, auth.Session] = field(default_factory=dict[WebSocket, auth.Session])
    room_seen: dict[WebSocket, dict[str, str]] = field(
        default_factory=dict[WebSocket, dict[str, str]]
    )

    @property
    def trusted(self) -> list[proxyheaders.Network]:
        return proxyheaders.networks(self.service.trusted_proxies)

    def workspace(self) -> cfg.Workspace | None:
        name = lock.holder(self.locs)
        if not name:
            return None
        with contextlib.suppress(cfg.ConfigError):
            return cfg.load_workspace(self.locs.workspaces / f"{name}.toml")
        return None


def error(status: int, code: str, **params: object) -> JSONResponse:
    """Errors carry stable codes; the board turns them into catalogue text (Constitution XI)."""
    return JSONResponse({"error": {"code": code, "params": params}}, status_code=status)


async def json_object(request: Request) -> dict[str, object] | None:
    """The request body as a JSON object, or None when it is not valid JSON or not an object."""
    try:
        body: object = await request.json()
    except ValueError:
        return None
    return cast(dict[str, object], body) if isinstance(body, dict) else None


def _origin(
    board: Board, scope_client: str, scheme: str, host: str, headers: dict[str, str]
) -> proxyheaders.Origin:
    return proxyheaders.resolve(
        peer=scope_client, scheme=scheme, host=host, headers=headers, trusted=board.trusted
    )


def request_origin(board: Board, request: Request) -> proxyheaders.Origin:
    headers = {k.lower(): v for k, v in request.headers.items()}
    peer = request.client.host if request.client else ""
    return _origin(board, peer, request.url.scheme, request.headers.get("host", ""), headers)


# --- card view ------------------------------------------------------------------------------------


def card_json(board: Board, launch: repo.Launch, card: Card, now: datetime) -> dict[str, object]:
    rc_url = board.reconciler.rc_urls.get(launch.id) if board.reconciler else None
    blocked = block_reason(board.service.composer.enabled, card.lane)
    waiting = card.lane.value == "waiting_on_me"
    pending = repo.pending_request(board.conn, launch.id) if waiting else None
    command = repo.dialog_command(board.conn, pending[0]) if pending else None
    terminal_ok = bool(board.terminal and board.terminal.available)
    # "off" by configuration, "missing" when enabled but ttyd is not installed (FR-050, FR-068).
    terminal_state = "ready" if terminal_ok else ("missing" if board.terminal else "off")
    return {
        "id": launch.id,
        "name": launch.name,
        "kind": launch.kind,
        "lane": card.lane.value,
        "reason": card.reason,
        "error": card.error,
        "origin": card.origin,
        "source": card.source,
        "observed_at": card.observed_at.isoformat() if card.observed_at else None,
        "age_seconds": card.age_seconds(now),
        "remote_control": (
            {"url": rc_url, "kind": "session"}
            if rc_url
            else {"url": "https://claude.ai/code", "kind": "generic"}
        ),
        "terminal_available": terminal_ok,
        "terminal_state": terminal_state,
        "composer_available": blocked is None,
        "composer_block_reason": blocked,
        "message_policy": "unknown",  # not observable (research E25, FR-031)
        # What a waiting session asks permission for (FR-089), and the request the user may
        # answer from the board when the owner allows it (FR-100).
        "tool": pending[1] if pending else None,
        "permission": {
            "request": pending[0],
            "tool": pending[1],
            # The command Claude Code reported for this pending request (VI v1.4.0), and its
            # digest, which an answer must carry back: it answers exactly what was shown.
            "command": command,
            "digest": command_digest(command) if command else None,
        }
        if pending
        else None,
        # Only a pending command the screen can show exactly is ever answered here; any other
        # (none reported yet, multi-line, non-ASCII) is answered in the session.
        "can_answer": board.service.composer.answer_permissions
        and launch.hook_token_hash is not None
        and command is not None
        and answerable(command)
        # ...and only once its dialog was seen on screen: until then an answer is refused
        # (dialog_unseen), so no button is offered (akhiq T090 cycle 5).
        and pending is not None
        and repo.dialog_fingerprint(board.conn, pending[0]) is not None,
    }


def workspace_json(board: Board) -> dict[str, object]:
    ws = board.workspace()
    if ws is None:
        return {"workspace": None}
    lead_running = any(
        lch.kind == "lead_session" for lch in repo.active_launches(board.conn, ws.name)
    )
    return {
        "workspace": ws.name,
        "members": [{"name": m.name, "role": m.role, "path": str(m.path)} for m in ws.members],
        "lead": {"enabled": ws.lead.enabled, "running": lead_running},
    }


def room_json(
    board: Board, workspace: str, viewer: auth.User, thread: str = repo.ROOM
) -> list[dict[str, object]]:
    """A thread as ``viewer`` sees it: authors are named, never assumed to be the viewer."""
    names = auth.display_names(board.conn)
    out: list[dict[str, object]] = []
    for m in repo.room_messages(board.conn, workspace, thread):
        name, removed = names.get(m.user_id, (None, False)) if m.user_id else (None, False)
        out.append({
            "id": m.id, "author": m.author, "user": name, "user_removed": removed,
            "mine": m.user_id is not None and m.user_id == viewer.id,
            "mentions": list(m.mentions), "text": m.text, "truncated": m.truncated,
            "missed": m.missed, "origin": m.origin, "created_at": m.created_at,
        })  # fmt: skip
    return out


def thread_names(ws: cfg.Workspace) -> list[str]:
    """The lead's room first, then one thread per member in workspace order (FR-088)."""
    return [repo.ROOM, *(m.name for m in ws.members)]


def live_snapshot(board: Board, user: auth.User, ws: WebSocket) -> list[dict[str, object]]:
    """What a live connection receives on connect and on every broadcast. Threads are included
    only when they changed since this connection last received them."""
    out: list[dict[str, object]] = [
        {"type": "workspace", **workspace_json(board)},
        {"type": "cards", "cards": cards_for(board, user)},
    ]
    workspace = board.workspace()
    if workspace is not None:
        seen = board.room_seen.setdefault(ws, {})
        repo.drop_unknown_threads(board.conn, workspace.name, thread_names(workspace))
        changed: dict[str, object] = {}
        for name in thread_names(workspace):
            version = repo.room_version(board.conn, workspace.name, name)
            if seen.get(name) != version:
                seen[name] = version
                changed[name] = room_json(board, workspace.name, user, name)
        if changed or not seen.get("_sent"):
            seen["_sent"] = "1"
            out.append({"type": "threads", "threads": changed})
    return out


def cards_for(board: Board, user: auth.User) -> list[dict[str, object]]:
    ws = board.workspace()
    if ws is None:
        return []
    now = datetime.now(UTC)
    out: list[dict[str, object]] = []
    for launch in repo.active_launches(board.conn, ws.name):
        if launch.kind == "aux_window":
            continue
        card = derive(
            repo.observations(board.conn, launch.id),
            launched_at=launch.started_at,
            ended_at=launch.ended_at,
            last_opened_at=repo.last_opened(board.conn, user.id, launch.id),
            now=now,
        )
        out.append(card_json(board, launch, card, now))
    return out


async def broadcast(board: Board) -> None:
    """Push fresh cards to every open live connection, each as its own user sees them."""
    for ws in list(board.owners):
        session = board.owners[ws]
        if not auth.session_alive(board.conn, session.id):
            await close_socket(board, ws)
            continue
        try:
            for message in live_snapshot(board, session.user, ws):
                await ws.send_json(message)
        except Exception:
            # Never a silent stale board: the viewer sees "offline" and reconnects for a fresh
            # snapshot (akhiq T090 cycle 4 W7).
            log.exception("live update failed; closing the viewer's feed")
            await close_socket(board, ws, code=1011)


async def close_socket(board: Board, ws: WebSocket, code: int = WS_CLOSE_SIGNED_OUT) -> None:
    board.room_seen.pop(ws, None)
    session = board.owners.pop(ws, None)
    if session is not None:
        board.live[session.id].discard(ws)
    with contextlib.suppress(Exception):
        await ws.close(code=code)


async def close_sessions(board: Board, session_ids: set[str]) -> None:
    for sid in session_ids:
        for ws in list(board.live.get(sid, ())):
            await close_socket(board, ws)
    if board.terminal is not None:
        await board.terminal.close_sessions(session_ids)


def user_session_ids(board: Board, user_id: str) -> set[str]:
    rows = board.conn.execute("SELECT id FROM auth_session WHERE user_id = ?", (user_id,))
    return {r["id"] for r in rows}


# --- locales -----------------------------------------------------------------------------------


def active_locales() -> list[dict[str, str]]:
    root = messages.catalogue_root()
    out: list[dict[str, str]] = []
    for d in sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith((".", "_"))):
        meta_path = d / "_meta.json"
        try:
            meta = cast(dict[str, str], json.loads(meta_path.read_text("utf-8")))
        except OSError, ValueError:
            continue
        out.append(
            {
                "code": d.name,
                "dir": meta.get("dir", "ltr"),
                "native_name": meta.get("native_name", d.name),
            }
        )
    return out


def create_app(board: Board) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.state.board = board

    @app.middleware("http")
    async def security(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        return response

    def session_of(request: Request) -> auth.Session | None:
        return auth.session_for(board.conn, request.cookies.get(COOKIE))

    def guard(
        request: Request, action: Action, *, write: bool = False
    ) -> auth.Session | JSONResponse:
        session = session_of(request)
        if session is None:
            return error(401, "signed_out")
        if write and not auth.csrf_ok(session, request.headers.get(CSRF_HEADER)):
            return error(403, "csrf")
        if not authorize(session.user, action):
            return error(403, "forbidden")
        return session

    # --- public -------------------------------------------------------------------------------

    @app.get("/api/v1/auth/methods")
    async def methods() -> dict[str, list[str]]:
        return {"methods": sorted(auth.METHODS)}

    @app.post("/api/v1/auth/login")
    async def login(request: Request) -> Response:
        origin = request_origin(board, request)
        body = await json_object(request)
        if body is None:
            return error(400, "bad_request")
        username = str(body.get("username", ""))
        keys = [f"user:{auth.normalise(username)}", f"addr:{origin.client}"]
        wait = auth.throttled_for(board.conn, keys)
        if wait:
            resp = error(429, "throttled", seconds=wait)
            resp.headers["Retry-After"] = str(wait)
            return resp
        # Argon2 is deliberately slow: run it off the event loop that also ingests hooks.
        user = await asyncio.to_thread(
            auth.METHODS["password"].authenticate,
            board.conn,
            {"username": username, "password": str(body.get("password", ""))},
        )
        if user is None:
            auth.record_failure(
                board.conn, keys,
                max_failures=board.service.auth.max_failures,
                backoff=board.service.auth.backoff_seconds,
            )  # fmt: skip
            return error(401, "bad_credentials")
        auth.clear_failures(board.conn, keys)
        lifetime = timedelta(hours=board.service.session.lifetime_hours)
        token, session = auth.start_session(
            board.conn, user, lifetime=lifetime, client=origin.client
        )
        resp = JSONResponse({"csrf": session.csrf_token})
        resp.set_cookie(
            COOKIE, token, max_age=int(lifetime.total_seconds()), httponly=True,
            samesite="strict", secure=origin.scheme == "https", path="/",
        )  # fmt: skip
        return resp

    @app.get("/api/v1/locales")
    async def locales() -> dict[str, object]:
        return {"locales": active_locales(), "source": messages.SOURCE_LOCALE}

    @app.get("/i18n/{locale}/{namespace}.json")
    async def catalogue(locale: str, namespace: str) -> Response:
        if (
            not locale.replace("-", "").isalnum()
            or not namespace.isalnum()
            or namespace.startswith("_")
        ):
            return error(404, "not_found")
        if locale not in {loc["code"] for loc in active_locales()}:
            return error(404, "not_found")
        path = messages.catalogue_root() / locale / f"{namespace}.json"
        if not path.is_file():
            return error(404, "not_found")
        return FileResponse(path, media_type="application/json")

    # --- signed in ----------------------------------------------------------------------------

    @app.post("/api/v1/auth/logout")
    async def logout(request: Request) -> Response:
        s = guard(request, Action.SESSION_END, write=True)
        if isinstance(s, JSONResponse):
            return s
        auth.end_session(board.conn, s.id)
        await close_sessions(board, {s.id})
        resp = JSONResponse({"ok": True})
        resp.delete_cookie(COOKIE, path="/")
        return resp

    @app.get("/api/v1/me")
    async def me(request: Request) -> Response:
        s = guard(request, Action.ME_READ)
        if isinstance(s, JSONResponse):
            return s
        u = s.user
        return JSONResponse({
            "username": u.username, "display_name": u.display_name, "locale": u.locale,
            "theme": u.theme, "is_owner": u.is_owner, "csrf": s.csrf_token,
        })  # fmt: skip

    @app.patch("/api/v1/me")
    async def update_me(request: Request) -> Response:
        s = guard(request, Action.ME_UPDATE, write=True)
        if isinstance(s, JSONResponse):
            return s
        body = await json_object(request)
        if body is None:
            return error(400, "bad_request")
        locale, theme = body.get("locale"), body.get("theme")
        if not isinstance(locale, str | None) or not isinstance(theme, str | None):
            return error(400, "bad_request")
        if locale is not None and locale not in {loc["code"] for loc in active_locales()}:
            return error(400, "unknown_locale")
        if theme is not None and theme not in ("system", "light", "dark"):
            return error(400, "unknown_theme")
        auth.update_preferences(
            board.conn, s.user.id,
            locale=locale,
            theme=theme,
        )  # fmt: skip
        return JSONResponse({"ok": True})

    @app.get("/api/v1/workspace")
    async def workspace(request: Request) -> Response:
        s = guard(request, Action.BOARD_READ)
        if isinstance(s, JSONResponse):
            return s
        return JSONResponse(workspace_json(board))

    @app.get("/api/v1/cards")
    async def cards(request: Request) -> Response:
        s = guard(request, Action.BOARD_READ)
        if isinstance(s, JSONResponse):
            return s
        return JSONResponse({"cards": cards_for(board, s.user)})

    @app.post("/api/v1/cards/{card_id}/opened")
    async def opened(card_id: str, request: Request) -> Response:
        s = guard(request, Action.CARD_OPEN, write=True)
        if isinstance(s, JSONResponse):
            return s
        if repo.get_launch(board.conn, card_id) is None:
            return error(404, "not_found")
        repo.mark_opened(board.conn, s.user.id, card_id)
        await broadcast(board)
        return JSONResponse({"ok": True})

    @app.post("/api/v1/cards/{card_id}/compose")
    async def compose(card_id: str, request: Request) -> Response:
        s = guard(request, Action.SESSION_TYPE, write=True)
        if isinstance(s, JSONResponse):
            return s
        launch = repo.get_launch(board.conn, card_id)
        if launch is None or launch.ended_at is not None or launch.kind == "aux_window":
            return error(404, "not_found")
        body = await json_object(request)
        if body is None:
            return error(400, "bad_request")
        text = body.get("text")
        if not isinstance(text, str):
            return error(400, "empty_text")
        problem = text_problem(text)
        if problem is not None:
            return error(400, problem, max=MAX_CHARS)
        composer = board.composer or Composer(board.conn, board.service.composer.enabled)
        board.composer = composer
        result = await composer.deliver(s.user.id, launch, text)
        if result.outcome == "delivered" and launch.member:
            # The agent's thread holds what you sent it (FR-090); undelivered text is not kept.
            repo.add_room_message(
                board.conn, workspace=launch.workspace, thread=launch.member, launch_id=launch.id,
                author="user", user_id=s.user.id, text=text,
            )  # fmt: skip
        await broadcast(board)
        if result.outcome == "delivered":
            return JSONResponse({"outcome": "delivered"}, status_code=202)
        return error(409, result.code)

    @app.post("/api/v1/cards/{card_id}/permission")
    async def permission(card_id: str, request: Request) -> Response:
        """Constitution IV, the explicit-answer exception (FR-100 to FR-102)."""
        s = guard(request, Action.SESSION_ANSWER, write=True)
        if isinstance(s, JSONResponse):
            return s
        launch = repo.get_launch(board.conn, card_id)
        if launch is None or launch.ended_at is not None or launch.kind == "aux_window":
            return error(404, "not_found")
        body = await json_object(request)
        req, decision = (body or {}).get("request"), (body or {}).get("decision")
        digest = (body or {}).get("digest")
        if not isinstance(req, str) or not isinstance(decision, str) or not isinstance(digest, str):
            return error(400, "bad_request")
        composer = board.composer or Composer(board.conn, board.service.composer.enabled)
        board.composer = composer
        result = await composer.answer(
            s.user.id, launch, req, decision, digest,
            enabled=board.service.composer.answer_permissions,
        )  # fmt: skip
        await broadcast(board)
        if result.outcome in ("answered", "uncertain"):
            return JSONResponse({"outcome": result.outcome}, status_code=202)
        return error(400 if result.code == "bad_request" else 409, result.code)

    # --- the room: the lead's conversation (FR-083 to FR-087) --------------------------------

    @app.get("/api/v1/room")
    async def room(request: Request) -> Response:
        s = guard(request, Action.BOARD_READ)
        if isinstance(s, JSONResponse):
            return s
        ws = board.workspace()
        return JSONResponse({"messages": room_json(board, ws.name, s.user) if ws else []})

    @app.post("/api/v1/room")
    async def room_send(request: Request) -> Response:
        s = guard(request, Action.SESSION_TYPE, write=True)
        if isinstance(s, JSONResponse):
            return s
        body = await json_object(request)
        if body is None:
            return error(400, "bad_request")
        ws = board.workspace()
        launches = repo.active_launches(board.conn, ws.name) if ws else []
        lead = next((lch for lch in launches if lch.kind == "lead_session"), None)
        if ws is None or lead is None:
            return error(409, "no_lead")
        text, raw_mentions = body.get("text"), body.get("mentions", [])
        if not isinstance(text, str) or not text.strip():
            return error(400, "empty_text")
        problem = text_problem(text)
        if problem is not None:
            return error(400, problem, max=MAX_CHARS)
        if not isinstance(raw_mentions, list):
            return error(400, "bad_request")
        allowed = {m.name for m in ws.members} | {ROOM_EVERYONE}
        mentions = tuple(dict.fromkeys(str(m) for m in cast(list[object], raw_mentions)))
        if not set(mentions) <= allowed or (ROOM_EVERYONE in mentions and len(mentions) > 1):
            return error(400, "bad_mention")
        # The text goes exactly as typed (FR-084); mentions are prefixed, never mixed in.
        message = "".join(f"@{m} " for m in mentions) + text
        if len(message) > MAX_CHARS:
            return error(400, "text_too_long", max=MAX_CHARS)
        composer = board.composer or Composer(board.conn, board.service.composer.enabled)
        board.composer = composer
        result = await composer.deliver(s.user.id, lead, message)
        if result.outcome == "delivered":
            repo.add_room_message(
                board.conn, workspace=ws.name, launch_id=lead.id, author="user",
                user_id=s.user.id, mentions=mentions, text=text,
            )  # fmt: skip
        await broadcast(board)
        if result.outcome == "delivered":
            return JSONResponse({"outcome": "delivered"}, status_code=202)
        return error(409, result.code)

    @app.get("/api/v1/threads/{thread}")
    async def thread_get(thread: str, request: Request) -> Response:
        s = guard(request, Action.BOARD_READ)
        if isinstance(s, JSONResponse):
            return s
        ws = board.workspace()
        if ws is None or thread not in thread_names(ws):
            return error(404, "not_found")
        return JSONResponse({"messages": room_json(board, ws.name, s.user, thread)})

    @app.delete("/api/v1/threads/{thread}")
    async def thread_clear(thread: str, request: Request) -> Response:
        s = guard(request, Action.ROOM_CLEAR, write=True)
        if isinstance(s, JSONResponse):
            return s
        ws = board.workspace()
        if ws is None or thread not in thread_names(ws):
            return error(404, "not_found")
        repo.clear_room(board.conn, ws.name, thread)
        await broadcast(board)
        return JSONResponse({"ok": True})

    @app.delete("/api/v1/room")
    async def room_clear(request: Request) -> Response:
        s = guard(request, Action.ROOM_CLEAR, write=True)
        if isinstance(s, JSONResponse):
            return s
        ws = board.workspace()
        if ws is not None:
            repo.clear_room(board.conn, ws.name)
        await broadcast(board)
        return JSONResponse({"ok": True})

    # --- users (owner) ------------------------------------------------------------------------

    @app.get("/api/v1/users")
    async def users(request: Request) -> Response:
        s = guard(request, Action.USERS_MANAGE)
        if isinstance(s, JSONResponse):
            return s
        users = [
            {"id": u.id, "username": u.username, "display_name": u.display_name,
             "is_owner": u.is_owner}
            for u in auth.list_users(board.conn)
        ]  # fmt: skip
        return JSONResponse({"users": users})

    @app.post("/api/v1/users")
    async def add_user(request: Request) -> Response:
        s = guard(request, Action.USERS_MANAGE, write=True)
        if isinstance(s, JSONResponse):
            return s
        body = await json_object(request)
        if body is None:
            return error(400, "bad_request")
        username, password = str(body.get("username", "")), str(body.get("password", ""))
        if len(password) < 12:
            return error(400, "password_too_short", min=12)
        try:
            u = await asyncio.to_thread(auth.create_user, board.conn, username, password)
        except auth.UserExistsError:
            return error(409, "user_exists")
        return JSONResponse({"id": u.id})

    @app.delete("/api/v1/users/{user_id}")
    async def delete_user(user_id: str, request: Request) -> Response:
        s = guard(request, Action.USERS_MANAGE, write=True)
        if isinstance(s, JSONResponse):
            return s
        sids = user_session_ids(board, user_id)
        if not auth.remove_user(board.conn, user_id):
            return error(400, "cannot_remove")
        await close_sessions(board, sids)
        return JSONResponse({"ok": True})

    @app.post("/api/v1/users/{user_id}/revoke")
    async def revoke(user_id: str, request: Request) -> Response:
        s = guard(request, Action.USERS_MANAGE, write=True)
        if isinstance(s, JSONResponse):
            return s
        sids = user_session_ids(board, user_id)
        auth.revoke_user_sessions(board.conn, user_id)
        await close_sessions(board, sids)
        return JSONResponse({"ok": True})

    # --- live feed ----------------------------------------------------------------------------

    @app.websocket("/api/v1/live")
    async def live(ws: WebSocket) -> None:
        headers = {k.lower(): v for k, v in ws.headers.items()}
        peer = ws.client.host if ws.client else ""
        origin = _origin(
            board,
            peer,
            "https" if ws.url.scheme == "wss" else "http",
            ws.headers.get("host", ""),
            headers,
        )
        if not proxyheaders.origin_allowed(
            ws.headers.get("origin"), origin, board.service.allowed_origins
        ):
            await ws.close(code=WS_CLOSE_FORBIDDEN)
            return
        session = auth.session_for(board.conn, ws.cookies.get(COOKIE))
        if session is None:
            await ws.close(code=WS_CLOSE_SIGNED_OUT)
            return
        if not authorize(session.user, Action.BOARD_READ):
            await ws.close(code=WS_CLOSE_FORBIDDEN)
            return
        await ws.accept()
        board.live[session.id].add(ws)
        board.owners[ws] = session
        # One close rule for the feed (akhiq T090 cycle 5): 4401 only when the sign-in has
        # ended, 1011 (logged) when the service failed, otherwise a normal close.
        code = 1000
        try:
            await ws.send_json({"type": "hello", "server_time": datetime.now(UTC).isoformat()})
            for message in live_snapshot(board, session.user, ws):
                await ws.send_json(message)
            while True:
                try:
                    msg = await ws.receive_json()
                except RuntimeError:
                    break  # the viewer went away (receiving after a disconnect)
                except ValueError, KeyError:
                    code = 1003  # not the live protocol: bad JSON, or a binary frame
                    break
                if not auth.session_alive(board.conn, session.id):
                    break
                if isinstance(msg, dict) and cast(dict[str, object], msg).get("type") == "ping":
                    await ws.send_json({"type": "pong"})
        except WebSocketDisconnect:
            pass  # the viewer went away
        except Exception:
            log.exception("live feed failed; closing the viewer's feed")
            code = 1011
        finally:
            try:
                if not auth.session_alive(board.conn, session.id):
                    code = WS_CLOSE_SIGNED_OUT
            finally:
                await close_socket(board, ws, code=code)  # always unregistered (cycle 6 I6)

    # --- terminal (off unless enabled) --------------------------------------------------------

    if board.terminal is not None:
        board.terminal.mount(app, board)

    # --- the board itself ---------------------------------------------------------------------

    @app.get("/{path:path}")
    async def spa(path: str) -> Response:
        if path.startswith(("api/", "term/", "i18n/")):
            return error(404, "not_found")
        target = (STATIC / path).resolve()
        if path and target.is_file() and target.is_relative_to(STATIC.resolve()):
            return FileResponse(target)
        index = STATIC / "index.html"
        if not index.is_file():
            return error(503, "board_not_built")
        return FileResponse(index, headers={"Cache-Control": "no-cache"})

    return app
