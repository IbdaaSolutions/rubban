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
import threading
import time
from collections import defaultdict
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, cast

from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import ValidationError
from starlette.websockets import WebSocketDisconnect

import rubban
from rubban import messages, paths, versioncheck
from rubban.config import brief as brief_mod
from rubban.config import models as cfg
from rubban.config import spaces as spaces_mod
from rubban.launch import agents_probe, conversation, lock, tmux
from rubban.launch import argv as argv_mod
from rubban.launch import project as project_mod
from rubban.service import auth, plans, proxyheaders
from rubban.service.authz import Action, authorize
from rubban.service.composer import (
    MAX_CHARS,
    Composer,
    text_problem,
)
from rubban.service.live import (
    WS_CLOSE_SIGNED_OUT,
    board_spaces,
    broadcast,
    broadcast_summaries,
    cards_for,
    close_sessions,
    close_socket,
    conversation_json,
    history,
    live_snapshot,
    message_json,
    plan_json,
    plan_ref,
    project_config,
    project_summaries,
    project_summary,
    push_conversation,
    refresh_plan,
    review_json,
    reviewed_plan_text,
    room_json,
    thread_conversation,
    thread_meta,
    thread_names,
    user_session_ids,
    workspace_json,
)
from rubban.service.remote import RemoteControl
from rubban.store import db, repo
from rubban.store import search as search_mod

COOKIE = "rubban_session"
CSRF_HEADER = "x-rubban-csrf"
if TYPE_CHECKING:
    from rubban.service.terminal import TerminalProxy

log = logging.getLogger("rubban.service")
STATIC = Path(__file__).resolve().parent / "static"
WS_CLOSE_FORBIDDEN = 4403
ROOM_EVERYONE = "all"  # the lead's mention for every member (lead_template.md)


@dataclass
class Board:
    conn: sqlite3.Connection
    locs: paths.Locations
    service: cfg.Service
    terminal: TerminalProxy | None = None  # attached when enabled
    composer: Composer | None = None
    # Remote Control per launch, from its hooks (002 research F-rc), shared with the ingest.
    remote: RemoteControl = field(default_factory=RemoteControl)
    live: dict[str, set[WebSocket]] = field(default_factory=lambda: defaultdict(set))
    owners: dict[WebSocket, auth.Session] = field(default_factory=dict[WebSocket, auth.Session])
    room_seen: dict[WebSocket, dict[str, str]] = field(
        default_factory=dict[WebSocket, dict[str, str]]
    )
    # The project each live viewer is looking at (002 US3); None follows the default.
    views: dict[WebSocket, str | None] = field(default_factory=dict[WebSocket, str | None])

    _claude: tuple[float, tuple[int, ...] | None] = (float("-inf"), None)

    _claude_refreshing: bool = False

    def __post_init__(self) -> None:
        # A hook without a Remote Control id means "off" only on a Claude Code measured to send
        # one (versioncheck "bridge_env", research F-rc); otherwise the state stays unknown.
        self.remote.silence_means_off = lambda: versioncheck.supports(
            "bridge_env", self.claude_version()
        )

    def claude_version(self) -> tuple[int, ...] | None:
        """The installed Claude Code's version. Checked once (the service primes it on a worker
        thread before serving), then refreshed every minute in the background, so a slow
        ``claude --version`` never stalls the event loop (Codex review G004-3)."""
        at, found = self._claude
        if at == float("-inf"):
            self._refresh_claude()  # first use outside the service (tests, CLI tools)
            return self._claude[1]
        if time.monotonic() - at > 60 and not self._claude_refreshing:
            self._claude_refreshing = True
            threading.Thread(target=self._refresh_claude, daemon=True).start()
        return found

    def _refresh_claude(self) -> None:
        try:
            self._claude = (time.monotonic(), conversation.claude_version())
        finally:
            self._claude_refreshing = False

    @property
    def trusted(self) -> list[proxyheaders.Network]:
        return proxyheaders.networks(self.service.trusted_proxies)

    def workspace(self, project: str | None = None) -> cfg.Workspace | None:
        """``project``'s definition; without one, the oldest running project (the 001 board's
        single workspace, kept as the default view)."""
        name = project or lock.holder(self.locs)
        if not name or not cfg.SLUG_RE.fullmatch(name):
            return None
        with contextlib.suppress(cfg.ConfigError):
            return cfg.load_workspace(self.locs.workspaces / f"{name}.toml")
        return None

    def projects(self) -> list[str]:
        """Every configured project (D-26: several may run at once)."""
        folder = self.locs.workspaces
        if not folder.is_dir():
            return []
        return sorted(p.stem for p in folder.glob("*.toml") if cfg.SLUG_RE.fullmatch(p.stem))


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


def launch_remote_control(body: dict[str, object]) -> bool | str | JSONResponse | None:
    """A launch's one-off Remote Control choice (D-27): ``remote_control`` (true, false or left
    out to follow the settings) and ``remote_control_name``, which titles the session and turns
    it on. A refusal is returned as the response to send."""
    on, name = body.get("remote_control"), body.get("remote_control_name")
    if (on is not None and not isinstance(on, bool)) or (
        name is not None and not isinstance(name, str)
    ):
        return error(400, "bad_request")
    if name is None:
        return on
    if on is False:
        return error(400, "rc_name_without_remote_control")
    return rc_name(name)


def rc_name(name: str) -> str | JSONResponse:
    """A Remote Control title, trimmed, or the refusal to send (remote_control_name_problem)."""
    problem = argv_mod.remote_control_name_problem(name)
    if problem is not None:
        return error(400, problem, max=argv_mod.REMOTE_CONTROL_NAME_MAX)
    return name.strip()


class BodyTooLargeError(ValueError):
    pass


async def capped_body(request: Request, limit: int) -> bytes:
    """The request body, read in chunks and refused past ``limit`` bytes whatever the headers
    claim (a chunked body has no length): nothing larger is ever held or parsed."""
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > limit:
            raise BodyTooLargeError
    return bytes(data)


async def capped_json(request: Request, limit: int) -> dict[str, object] | None:
    """``json_object`` with ``capped_body`` in front (BodyTooLargeError past ``limit``)."""
    raw = await capped_body(request, limit)
    try:
        body: object = json.loads(raw)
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


BRIEF_BODY_MAX = 64 * 1024  # PUT …/brief: {instructions (≤ 16 KB of UTF-8), base_revision}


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
        request: Request, action: Action | None, *, write: bool = False
    ) -> auth.Session | JSONResponse:
        """Signed in (and the CSRF header for a change), then ``action`` authorised. ``None``
        only for a route that authorises each action itself once it knows them."""
        session = session_of(request)
        if session is None:
            return error(401, "signed_out")
        if write and not auth.csrf_ok(session, request.headers.get(CSRF_HEADER)):
            return error(403, "csrf")
        if action is not None and not authorize(session.user, action):
            return error(403, "forbidden")
        return session

    def composer() -> Composer:
        """The one composer: its per-session locks and its Escape cooldown are shared."""
        if board.composer is None:
            board.composer = Composer(board.conn, board.service.composer.enabled)
        return board.composer

    def live_launch(card_id: str) -> repo.Launch | None:
        """A running session's launch a card action may type into, or None (404)."""
        launch = repo.get_launch(board.conn, card_id)
        if launch is None or launch.ended_at is not None or launch.kind == "aux_window":
            return None
        return launch

    def conversation_launch(conversation_id: str) -> str | JSONResponse:
        """The live launch an action addressed by conversation goes to, or the refusal."""
        if repo.get_conversation(board.conn, conversation_id) is None:
            return error(404, "not_found")
        live = conversation.live_launch(board.conn, conversation_id)
        return error(409, "not_running") if live is None else live.id

    def viewed(request: Request) -> cfg.Workspace | None:
        """The project a board request is about: ``?project=``, else the default view."""
        return board.workspace(request.query_params.get("project") or None)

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

    @app.get("/api/v1/about")
    async def about(request: Request) -> Response:
        """What runs: Rubban's version and Claude Code's, against the measured minimum (005
        footer). Unknown when ``claude --version`` could not be read. No paths, hosts or
        credentials."""
        s = guard(request, Action.BOARD_READ)
        if isinstance(s, JSONResponse):
            return s
        found = await asyncio.to_thread(board.claude_version)
        minimum = versioncheck.MINIMUMS["claude"]
        return JSONResponse({
            "rubban": rubban.__version__,
            "claude": {
                "version": ".".join(map(str, found)) if found is not None else None,
                "minimum": ".".join(map(str, minimum)),
                "meets": versioncheck.meets(found, minimum) if found is not None else None,
            },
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
        return JSONResponse(workspace_json(board, viewed(request)))

    @app.get("/api/v1/cards")
    async def cards(request: Request) -> Response:
        s = guard(request, Action.BOARD_READ)
        if isinstance(s, JSONResponse):
            return s
        return JSONResponse({"cards": cards_for(board, s.user, viewed(request))})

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
        return await compose_as(s, card_id, request)

    async def compose_as(s: auth.Session, card_id: str, request: Request) -> Response:
        """Compose for a request authorized once already (FR-064): both routes end here."""
        launch = live_launch(card_id)
        if launch is None:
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
        result = await composer().deliver(s.user.id, launch, text)
        if result.outcome == "delivered" and launch.member:
            # The agent's thread holds what you sent it (FR-090); undelivered text is not kept.
            repo.add_room_message(
                board.conn, workspace=launch.workspace, thread=launch.member, launch_id=launch.id,
                author="user", user_id=s.user.id, text=text, **history(board, launch.workspace),
            )  # fmt: skip
            repo.title_from_first_message(  # FR-032: titled by what the user first sent
                board.conn,
                repo.thread_conversation(board.conn, launch.workspace, launch.member, launch.id),
                text,
            )
        await broadcast(board)
        if result.outcome == "delivered":
            return JSONResponse({"outcome": "delivered"}, status_code=202)
        return error(409, result.code)

    @app.post("/api/v1/cards/{card_id}/interrupt")
    async def interrupt(card_id: str, request: Request) -> Response:
        """Stop the session's current turn (one Escape), never while it asks for permission."""
        s = guard(request, Action.SESSION_TYPE, write=True)
        if isinstance(s, JSONResponse):
            return s
        return await interrupt_as(s, card_id)

    async def interrupt_as(s: auth.Session, card_id: str) -> Response:
        """Interrupt for a request authorized once already (FR-064): both routes end here."""
        launch = live_launch(card_id)
        if launch is None:
            return error(404, "not_found")
        result = await composer().interrupt(launch)
        log.info("interrupt: user %s, launch %s: %s", s.user.id, launch.id, result.code)
        await broadcast(board)
        if result.outcome in ("interrupted", "uncertain"):  # one Escape was sent
            return JSONResponse({"outcome": result.code}, status_code=202)
        return error(409, result.code)

    @app.post("/api/v1/cards/{card_id}/remote-control")
    async def remote_control_on(card_id: str, request: Request) -> Response:
        """Turn Remote Control on in a running session (D-27, per conversation): its documented
        in-session command, ``/remote-control <name>``, under the composer's guards. ``name``
        titles the session on claude.ai and in the Claude app; left out, the session's name."""
        return await remote_control_switch(card_id, request, turn_on=True)

    @app.post("/api/v1/cards/{card_id}/remote-control/off")
    async def remote_control_off(card_id: str, request: Request) -> Response:
        """Disconnect Remote Control: its status panel's first choice, verified on screen."""
        return await remote_control_switch(card_id, request, turn_on=False)

    async def remote_control_switch(card_id: str, request: Request, *, turn_on: bool) -> Response:
        s = guard(request, Action.SESSION_TYPE, write=True)
        if isinstance(s, JSONResponse):
            return s
        return await remote_control_as(s, card_id, request, turn_on=turn_on)

    async def remote_control_as(
        s: auth.Session, card_id: str, request: Request, *, turn_on: bool
    ) -> Response:
        """Remote Control on or off for a request authorized once already (FR-064)."""
        launch = live_launch(card_id)
        if launch is None:
            return error(404, "not_found")
        name = launch.name
        if turn_on:
            body = await json_object(request) if await request.body() else {}
            given = (body or {}).get("name")
            if body is None or (given is not None and not isinstance(given, str)):
                return error(400, "bad_request")
            if isinstance(given, str):
                checked = rc_name(given)
                if isinstance(checked, JSONResponse):
                    return checked
                name = checked
        if turn_on:
            result = await composer().remote_control_on(launch, remote=board.remote, name=name)
        else:
            result = await composer().remote_control_off(launch, remote=board.remote)
        log.info(
            "remote control %s: user %s, launch %s: %s",
            "on" if turn_on else "off", s.user.id, launch.id, result.code,
        )  # fmt: skip
        await broadcast(board)
        if result.outcome in ("requested", "confirm"):
            return JSONResponse({"outcome": result.code}, status_code=202)
        return error(409, result.code)

    @app.post("/api/v1/cards/{card_id}/permission")
    async def permission(card_id: str, request: Request) -> Response:
        """Constitution IV, the explicit-answer exception (FR-100 to FR-102)."""
        s = guard(request, Action.SESSION_ANSWER, write=True)
        if isinstance(s, JSONResponse):
            return s
        launch = live_launch(card_id)
        if launch is None:
            return error(404, "not_found")
        body = await json_object(request)
        req, decision = (body or {}).get("request"), (body or {}).get("decision")
        digest = (body or {}).get("digest")
        if not isinstance(req, str) or not isinstance(decision, str) or not isinstance(digest, str):
            return error(400, "bad_request")
        result = await composer().answer(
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
        ws = viewed(request)
        return JSONResponse({"messages": room_json(board, ws.name, s.user) if ws else []})

    @app.post("/api/v1/room")
    async def room_send(request: Request) -> Response:
        s = guard(request, Action.SESSION_TYPE, write=True)
        if isinstance(s, JSONResponse):
            return s
        body = await json_object(request)
        if body is None:
            return error(400, "bad_request")
        ws = viewed(request)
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
        result = await composer().deliver(s.user.id, lead, message)
        if result.outcome == "delivered":
            repo.add_room_message(
                board.conn, workspace=ws.name, launch_id=lead.id, author="user",
                user_id=s.user.id, mentions=mentions, text=text, **history(board, ws.name),
            )  # fmt: skip
            repo.title_from_first_message(  # FR-032 (the mentions are not part of the title)
                board.conn, repo.thread_conversation(board.conn, ws.name, repo.ROOM, lead.id), text
            )
        await broadcast(board)
        if result.outcome == "delivered":
            return JSONResponse({"outcome": "delivered"}, status_code=202)
        return error(409, result.code)

    # --- projects (002 US3, contracts/service-api.md "Projects and spaces") ---------------

    @app.get("/api/v1/projects")
    async def projects_list(request: Request) -> Response:
        s = guard(request, Action.BOARD_READ)
        if isinstance(s, JSONResponse):
            return s
        space = request.query_params.get("space") or None
        if space is not None and not any(x.name == space for x in board_spaces(board)):
            return error(404, "unknown_space", name=space)
        return JSONResponse({"projects": project_summaries(board, s.user, space)})

    # --- spaces (002 US7, FR-060, FR-061) ---------------------------------------------------

    _SPACE_STATUS = {"unknown_space": 404, "space_exists": 409, "project_in_two_spaces": 409,
                     "spaces_invalid": 409, "spaces_too_large": 409}  # fmt: skip

    async def space_call(change: Callable[[], object]) -> object | JSONResponse:
        """A change to ``spaces.toml`` on a worker thread (it takes the config lock); a refusal
        becomes the contract's error."""
        try:
            return await asyncio.to_thread(change)
        except spaces_mod.SpacesError as exc:
            params = {k: v for k, v in exc.params.items() if k in ("name", "project", "max")}
            return error(_SPACE_STATUS.get(exc.code, 400), exc.code, **params)

    def space_editor(request: Request) -> auth.Session | JSONResponse:
        return guard(request, Action.SPACE_EDIT, write=True)

    @app.get("/api/v1/spaces")
    async def spaces_list(request: Request) -> Response:
        s = guard(request, Action.BOARD_READ)
        if isinstance(s, JSONResponse):
            return s
        found = await space_call(lambda: spaces_mod.load(board.locs))
        if isinstance(found, JSONResponse):
            return found
        return JSONResponse(spaces_mod.view(cast(list[spaces_mod.Space], found), board.projects()))

    @app.post("/api/v1/spaces")
    async def space_create(request: Request) -> Response:
        s = space_editor(request)
        if isinstance(s, JSONResponse):
            return s
        body = await json_object(request)
        name, title = (body.get("name"), body.get("title")) if body else (None, None)
        if not isinstance(name, str) or not isinstance(title, str):
            return error(400, "bad_request")
        made = await space_call(lambda: spaces_mod.add(board.locs, name, title))
        if isinstance(made, JSONResponse):
            return made
        await broadcast_summaries(board)
        space = spaces_mod.space_json(cast(spaces_mod.Space, made), board.projects())
        return JSONResponse({"space": space}, status_code=201)

    @app.patch("/api/v1/spaces/{name}")
    async def space_update(name: str, request: Request) -> Response:
        s = space_editor(request)
        if isinstance(s, JSONResponse):
            return s
        body = await json_object(request)
        title, position = (body.get("title"), body.get("position")) if body else (None, None)
        if (
            body is None
            or not ({"title", "position"} & body.keys())
            or (title is not None and not isinstance(title, str))
            or isinstance(position, bool)
            or (position is not None and not isinstance(position, int))
        ):
            return error(400, "bad_request")
        changed = await space_call(
            lambda: spaces_mod.update(board.locs, name, title=title, position=position)
        )
        if isinstance(changed, JSONResponse):
            return changed
        await broadcast_summaries(board)
        space = spaces_mod.space_json(cast(spaces_mod.Space, changed), board.projects())
        return JSONResponse({"space": space})

    @app.delete("/api/v1/spaces/{name}")
    async def space_delete(name: str, request: Request) -> Response:
        """Projects become unassigned; no project and no workspace file is touched (FR-060)."""
        s = space_editor(request)
        if isinstance(s, JSONResponse):
            return s
        gone = await space_call(lambda: spaces_mod.remove(board.locs, name))
        if isinstance(gone, JSONResponse):
            return gone
        await broadcast_summaries(board)
        return Response(status_code=204)

    @app.put("/api/v1/spaces/{name}/projects")
    async def space_projects(name: str, request: Request) -> Response:
        """The space's projects in order; each leaves any other space. Answers with the whole
        view, since other spaces may have changed too."""
        s = space_editor(request)
        if isinstance(s, JSONResponse):
            return s
        body = await json_object(request)
        listed = body.get("projects") if body else None
        if not isinstance(listed, list) or not all(
            isinstance(p, str) for p in cast(list[object], listed)
        ):
            return error(400, "bad_request")
        known = board.projects()
        unknown = [p for p in cast(list[str], listed) if p not in known]
        if unknown:
            return error(404, "not_found", project=unknown[0])
        done = await space_call(
            lambda: spaces_mod.set_projects(board.locs, name, cast(list[str], listed), known)
        )
        if isinstance(done, JSONResponse):
            return done
        await broadcast_summaries(board)
        # Read again off the loop, like the change: a file made unreadable in between is the
        # contract's 409, never a 500.
        view = await space_call(lambda: spaces_mod.view(spaces_mod.load(board.locs), known))
        return view if isinstance(view, JSONResponse) else JSONResponse(view)

    @app.get("/api/v1/projects/{project}")
    async def project_get(project: str, request: Request) -> Response:
        s = guard(request, Action.BOARD_READ)
        if isinstance(s, JSONResponse):
            return s
        ws = board.workspace(project) if project in board.projects() else None
        if ws is None:
            return error(404, "not_found")
        members = [
            {"name": m.name, "role": m.role, "path": str(m.path), "brief": m.brief,
             "worktrees": m.worktrees,
             # Remote Control (D-27): the member's own choice (None: the project's), and what
             # its next session gets.
             "remote_control": m.remote_control,
             "remote_control_effective": ws.remote_control_for(m.name)[0],
             # Where Claude Code makes this member's copies, for the notice before a first
             # start (FR-071); the same path the start route's notice names.
             "worktree_root": str(m.path.resolve() / argv_mod.WORKTREES)}
            for m in ws.members
        ]  # fmt: skip
        return JSONResponse(workspace_json(board, ws) | {
            "members": members, "summary": project_summary(board, s.user, project),
            "history": ws.history.model_dump(), "board": ws.board.model_dump(),
            "remote_control": ws.remote_control,
            "lead_remote_control_effective": ws.remote_control_for(None)[0],
        })  # fmt: skip

    async def project_action(request: Request, project: str, *, start: bool) -> Response:
        s = guard(request, Action.PROJECT_START if start else Action.PROJECT_STOP, write=True)
        if isinstance(s, JSONResponse):
            return s
        ws = board.workspace(project) if project in board.projects() else None
        if ws is None:
            return error(404, "not_found")

        def run() -> dict[str, object]:
            conn = db.connect(board.locs.database)
            try:
                with lock.hold(board.locs, ws.name, release=not start):
                    if start:
                        r = project_mod.start_project(board.locs, conn, ws, origin="board")
                        return {"members": r.members, "lead": r.lead, "detail": r.detail}
                    stopped = project_mod.stop_project(
                        conn, ws.name, origin="board", locs=board.locs
                    )
                    # FR-072: the copies of the conversations it ended stay; the user's (E4).
                    return {"stopped": stopped.killed, "copies": stopped.copies}
            finally:
                conn.close()

        try:
            result = await asyncio.to_thread(run)
        except lock.WorkspaceLockedError:
            return error(409, "project_busy")
        except conversation.LaunchRefusedError as exc:
            return refused(exc)
        except tmux.TmuxError:
            return error(503, "tmux_failed")
        await broadcast(board)
        return JSONResponse(result | {"summary": project_summary(board, s.user, project)},
                            status_code=202)  # fmt: skip

    @app.post("/api/v1/projects/{project}/start")
    async def project_start(project: str, request: Request) -> Response:
        return await project_action(request, project, start=True)

    @app.post("/api/v1/projects/{project}/stop")
    async def project_stop(project: str, request: Request) -> Response:
        return await project_action(request, project, start=False)

    # --- project settings and presets (002 US4: FR-006, FR-018, FR-019) -------------------

    def owned_project(request: Request, project: str) -> auth.Session | JSONResponse:
        s = guard(request, Action.PROJECT_SETTINGS, write=request.method != "GET")
        if isinstance(s, JSONResponse):
            return s
        if project not in board.projects() or board.workspace(project) is None:
            return error(404, "not_found")
        return s

    def mutate_config(
        project: str, change: Callable[[dict[str, object]], JSONResponse | None]
    ) -> cfg.Workspace | JSONResponse:
        """Read, change and save a project's definition under its config lock, reading it
        afresh inside the lock: two changes never overwrite each other (Codex G006-3)."""
        with lock.config(board.locs, project):
            ws = board.workspace(project)
            if ws is None:
                return error(404, "not_found")
            data = ws.model_dump(by_alias=True)
            refused = change(data)
            if refused is not None:
                return refused
            try:
                new = cfg.Workspace.model_validate(data)
            except ValidationError:
                return error(400, "out_of_range")
            cfg.save_workspace(board.locs, new)
            return new

    def strict_bools(body: dict[str, object], *keys: str) -> bool:
        """Settings that change behaviour take only real booleans: 1 or "true" never count
        (Codex G006-1: they would skip the worktree confirmation)."""
        return all(k not in body or isinstance(body[k], bool) for k in keys)

    @app.patch("/api/v1/projects/{project}/settings")
    async def project_settings(project: str, request: Request) -> Response:
        s = owned_project(request, project)
        if isinstance(s, JSONResponse):
            return s
        body = await json_object(request)
        if body is None or not ({"history", "start_conversations", "remote_control"} & body.keys()):
            return error(400, "bad_request")
        history = body.get("history")
        if not strict_bools(body, "start_conversations", "remote_control") or (
            "history" in body and not isinstance(history, dict)
        ):
            return error(400, "bad_request")

        def change(data: dict[str, object]) -> JSONResponse | None:
            if isinstance(history, dict):  # merged: an omitted limit keeps its value (G006-4)
                current = data["history"]
                assert isinstance(current, dict)
                data["history"] = current | history
            if "start_conversations" in body:
                data["board"] = {"start_conversations": body["start_conversations"]}
            if "remote_control" in body:  # new sessions only; running ones keep theirs (D-27)
                data["remote_control"] = body["remote_control"]
            return None

        new = await asyncio.to_thread(mutate_config, project, change)
        if isinstance(new, JSONResponse):
            return new
        await broadcast(board)
        return JSONResponse({"history": new.history.model_dump(), "board": new.board.model_dump(),
                             "remote_control": new.remote_control})  # fmt: skip

    @app.get("/api/v1/projects/{project}/presets")
    async def presets_list(project: str, request: Request) -> Response:
        s = guard(request, Action.BOARD_READ)
        if isinstance(s, JSONResponse):
            return s
        ws = board.workspace(project) if project in board.projects() else None
        if ws is None:
            return error(404, "not_found")
        return JSONResponse({"presets": [p.model_dump() for p in ws.presets]})

    async def preset_write(request: Request, project: str, name: str | None) -> Response:
        s = owned_project(request, project)
        if isinstance(s, JSONResponse):
            return s
        body: dict[str, object] | None = None
        if request.method != "DELETE":
            body = await json_object(request)
            if body is None:
                return error(400, "bad_request")
            body = body | ({"name": name} if name else {})

        def change(data: dict[str, object]) -> JSONResponse | None:
            presets = cast(list[dict[str, object]], data.get("presets") or [])
            target = name if body is None else body.get("name")
            kept = [p for p in presets if p.get("name") != target]
            if body is None and len(kept) == len(presets):
                return error(404, "not_found")
            # Unknown fields (e.g. a permission mode) fail validation (Constitution IV).
            data["presets"] = kept if body is None else [*kept, body]
            return None

        new = await asyncio.to_thread(mutate_config, project, change)
        if isinstance(new, JSONResponse):
            return new
        return JSONResponse({"presets": [p.model_dump() for p in new.presets]})

    @app.post("/api/v1/projects/{project}/presets")
    async def preset_create(project: str, request: Request) -> Response:
        return await preset_write(request, project, None)

    @app.put("/api/v1/projects/{project}/presets/{name}")
    async def preset_update(project: str, name: str, request: Request) -> Response:
        return await preset_write(request, project, name)

    @app.delete("/api/v1/projects/{project}/presets/{name}")
    async def preset_delete(project: str, name: str, request: Request) -> Response:
        return await preset_write(request, project, name)

    @app.patch("/api/v1/projects/{project}/members/{member}")
    async def member_settings(project: str, member: str, request: Request) -> Response:
        """FR-051 (brief) and US8 (separate copies, Constitution II v1.5.0): owner only; turning
        copies on needs ``confirm`` after the notice that Claude Code writes inside the member."""
        s = owned_project(request, project)
        if isinstance(s, JSONResponse):
            return s
        ws = board.workspace(project)
        if ws is None or ws.member(member) is None:
            return error(404, "not_found")
        body = await json_object(request)
        if body is None or not strict_bools(body, "brief", "worktrees", "confirm"):
            return error(400, "bad_request")
        if "remote_control" in body and not (
            body["remote_control"] is None or isinstance(body["remote_control"], bool)
        ):
            return error(400, "bad_request")  # true, false, or null: follow the project (D-27)
        if body.get("worktrees") is True and body.get("confirm") is not True:
            return JSONResponse({"notice": "worktrees_write_inside_member"}, status_code=409)
        wanted = {k: v for k, v in body.items() if k in ("brief", "worktrees", "remote_control")}

        def change(data: dict[str, object]) -> JSONResponse | None:
            for m in cast(list[dict[str, object]], data["members"]):
                if m.get("name") == member:
                    m.update(wanted)
            return None

        new = await asyncio.to_thread(mutate_config, project, change)
        if isinstance(new, JSONResponse):
            return new
        changed = new.member(member)
        assert changed is not None
        return JSONResponse({
            "name": member, "brief": changed.brief, "worktrees": changed.worktrees,
            "remote_control": changed.remote_control,
            "remote_control_effective": new.remote_control_for(member)[0],
        })  # fmt: skip

    # --- the project brief (002 US6: FR-050, FR-051) ---------------------------------------

    _BRIEF_STATUS = {
        "instructions_too_long": 400, "bad_text": 400, "bad_name": 400, "too_many_docs": 409,
        "docs_too_large": 413, "stale_revision": 409, "unknown_doc": 404,
    }  # fmt: skip

    async def brief_call(
        project: str, change: Callable[[sqlite3.Connection], object] | None = None
    ) -> Response:
        """Run a brief change (or just a read) on a worker thread with its own connection,
        then answer with the brief as it is now. The editable brief is in Rubban's config."""

        def run() -> brief_mod.Brief:
            conn = db.connect(board.locs.database)
            try:
                if change is not None:
                    change(conn)
                return brief_mod.read(board.locs, conn, project)
            finally:
                conn.close()

        try:
            b = await asyncio.to_thread(run)
        except brief_mod.BriefError as exc:
            if exc.code == "symlink":  # the config holds a link: never read through it
                return error(409, "brief_unreadable")
            return error(_BRIEF_STATUS.get(exc.code, 400), exc.code, **exc.params)
        if change is not None:
            # Every open board re-learns which conversations now started with an older brief.
            for cid in repo.briefed_conversations(board.conn, project):
                await push_conversation(board, cid)
        names = auth.display_names(board.conn)
        return JSONResponse({
            "revision": b.revision, "instructions": b.instructions,
            "docs": [{"name": d.name, "size": d.size} for d in b.docs],
            "updated_at": b.updated_at,
            "updated_by": names.get(b.updated_by, (None, False))[0] if b.updated_by else None,
        })  # fmt: skip

    def brief_owner(request: Request, project: str) -> auth.Session | JSONResponse:
        s = guard(request, Action.BRIEF_EDIT, write=True)
        if isinstance(s, JSONResponse):
            return s
        if project not in board.projects() or board.workspace(project) is None:
            return error(404, "not_found")
        return s

    @app.get("/api/v1/projects/{project}/brief")
    async def brief_get(project: str, request: Request) -> Response:
        s = guard(request, Action.BOARD_READ)
        if isinstance(s, JSONResponse):
            return s
        if project not in board.projects():
            return error(404, "not_found")
        return await brief_call(project)

    @app.put("/api/v1/projects/{project}/brief")
    async def brief_put(project: str, request: Request) -> Response:
        s = brief_owner(request, project)
        if isinstance(s, JSONResponse):
            return s
        try:  # 16 KB of instructions, even fully escaped, fits well within this (G008-4)
            body = await capped_json(request, BRIEF_BODY_MAX)
        except BodyTooLargeError:
            return error(413, "instructions_too_long")
        text = body.get("instructions") if body else None
        base = body.get("base_revision") if body else None
        if (
            body is None
            or not isinstance(text, str)
            or "base_revision" not in body
            or not (base is None or (isinstance(base, int) and not isinstance(base, bool)))
        ):
            return error(400, "bad_request")
        return await brief_call(project, lambda conn: brief_mod.save_instructions(
            board.locs, conn, project, text, base_revision=base, user_id=s.user.id))  # fmt: skip

    @app.put("/api/v1/projects/{project}/brief/docs/{name}")
    async def brief_doc_put(project: str, name: str, request: Request) -> Response:
        """One reference document, the raw file as the body (≤ 10 MB in all; no multipart
        parser is needed). Only its bytes are kept, never where it came from."""
        s = brief_owner(request, project)
        if isinstance(s, JSONResponse):
            return s
        if not brief_mod.valid_name(name):
            return error(400, "bad_name", name=name)
        try:
            data = await capped_body(request, brief_mod.MAX_DOCS_BYTES)
        except BodyTooLargeError:
            return error(413, "docs_too_large")
        return await brief_call(project, lambda conn: brief_mod.add_doc(
            board.locs, conn, project, name, data, user_id=s.user.id))  # fmt: skip

    @app.delete("/api/v1/projects/{project}/brief/docs/{name}")
    async def brief_doc_delete(project: str, name: str, request: Request) -> Response:
        s = brief_owner(request, project)
        if isinstance(s, JSONResponse):
            return s
        return await brief_call(project, lambda conn: brief_mod.remove_doc(
            board.locs, conn, project, name, user_id=s.user.id))  # fmt: skip

    # --- find and organise (002 US4) -------------------------------------------------------

    @app.get("/api/v1/search")
    async def search_route(request: Request) -> Response:
        s = guard(request, Action.BOARD_READ)
        if isinstance(s, JSONResponse):
            return s
        q = request.query_params
        text = q.get("q", "")
        if len(text.strip()) < 2:
            return error(400, "query_too_short")
        project = q.get("project") or None
        names = board.projects()
        if project is not None and project not in names:
            return error(404, "not_found")
        space = q.get("space") or None
        if space is not None:  # Codex G006-6: only that space's projects
            found = next((x for x in board_spaces(board) if x.name == space), None)
            if found is None:
                return error(404, "unknown_space", name=space)
            names = [n for n in names if n in found.projects]
            if project is not None and project not in names:
                names = []
        author = q.get("author") or None
        if author not in (None, "me", "agent"):
            return error(400, "bad_request")
        try:
            page = search_mod.search(
                board.conn, text, workspaces=[project] if project and project in names else names,
                member=q.get("member") or None, lead_only=q.get("lead") in ("1", "true"),
                since=q.get("since") or None, until=q.get("until") or None, author=author,
                user_id=s.user.id, cursor=q.get("cursor") or None,
            )  # fmt: skip
        except search_mod.BadCursor:
            return error(400, "bad_cursor")
        titles: dict[str, str] = {}
        hits: list[dict[str, object]] = []
        for h in page.hits:
            cid = h.conversation_id
            if cid and cid not in titles:
                conv_row = repo.get_conversation(board.conn, cid)
                titles[cid] = conv_row.title if conv_row else ""
            hits.append({
                "kind": h.kind, "conversation": cid, "title": titles.get(cid or "", ""),
                "project": h.workspace, "member": h.member, "author": h.author,
                "created_at": h.created_at,
                "excerpt": {"text": h.snippet, "highlights": [list(x) for x in h.highlights]},
            })  # fmt: skip
        return JSONResponse(
            {"hits": hits, "next_cursor": page.next_cursor, "scope": "records_and_titles"}
        )

    @app.patch("/api/v1/conversations/{conversation_id}")
    async def conversation_patch(conversation_id: str, request: Request) -> Response:
        # Signed in, with the CSRF header, before the body is even read; then every change the
        # body asks for is authorised, both when it asks for both (akhiq review W6).
        s = guard(request, None, write=True)
        if isinstance(s, JSONResponse):
            return s
        body = await json_object(request)
        wanted = [a for k, a in (("title", Action.CONVERSATION_RENAME),
                                 ("archived", Action.CONVERSATION_ARCHIVE))
                  if body is not None and k in body] or [Action.CONVERSATION_RENAME]  # fmt: skip
        if not all(authorize(s.user, a) for a in wanted):
            return error(403, "forbidden")
        if body is None or not ({"title", "archived"} & body.keys()):
            return error(400, "bad_request")
        if repo.get_conversation(board.conn, conversation_id) is None:
            return error(404, "not_found")
        title, archived = body.get("title"), body.get("archived")
        # Validate everything first, then apply it all or nothing (Codex G006-7).
        if "title" in body and (not isinstance(title, str) or text_problem(title) is not None):
            return error(400, "bad_title")
        if archived is not None and not isinstance(archived, bool):
            return error(400, "bad_request")
        try:
            with repo.transaction(board.conn):
                if isinstance(title, str):
                    repo.rename_conversation(board.conn, conversation_id, title)
                    repo.add_lifecycle_event(
                        board.conn, conversation_id, "renamed", "board", user_id=s.user.id,
                        detail={"title_length": len(title.strip())},
                    )  # fmt: skip
                if archived is not None:
                    (repo.archive_conversation if archived else repo.unarchive_conversation)(
                        board.conn, conversation_id
                    )
                    repo.add_lifecycle_event(
                        board.conn, conversation_id, "archived" if archived else "unarchived",
                        "board", user_id=s.user.id,
                    )  # fmt: skip
        except repo.ConversationError as exc:
            code = "running" if exc.code == "conversation_running" else exc.code
            return error(409 if code == "running" else 400, code)
        await push_conversation(board, conversation_id)
        return JSONResponse({"conversation": item(s, conversation_id)})

    async def pin_route(request: Request, conversation_id: str, *, pin: bool) -> Response:
        s = guard(request, Action.CONVERSATION_PIN, write=True)
        if isinstance(s, JSONResponse):
            return s
        if repo.get_conversation(board.conn, conversation_id) is None:
            return error(404, "not_found")
        if pin:
            repo.pin_conversation(board.conn, s.user.id, conversation_id)
        else:
            repo.unpin_conversation(board.conn, s.user.id, conversation_id)
        await push_conversation(board, conversation_id)
        return JSONResponse({"conversation": item(s, conversation_id)})

    @app.put("/api/v1/conversations/{conversation_id}/pin")
    async def conversation_pin(conversation_id: str, request: Request) -> Response:
        return await pin_route(request, conversation_id, pin=True)

    @app.delete("/api/v1/conversations/{conversation_id}/pin")
    async def conversation_unpin(conversation_id: str, request: Request) -> Response:
        return await pin_route(request, conversation_id, pin=False)

    @app.delete("/api/v1/conversations/{conversation_id}/record")
    async def conversation_clear(conversation_id: str, request: Request) -> Response:
        s = guard(request, Action.CONVERSATION_CLEAR, write=True)
        if isinstance(s, JSONResponse):
            return s
        if repo.get_conversation(board.conn, conversation_id) is None:
            return error(404, "not_found")
        removed = plans.clear_record(board.conn, board.locs, conversation_id)
        repo.add_lifecycle_event(board.conn, conversation_id, "cleared", "board",
                                 user_id=s.user.id)  # fmt: skip
        await push_conversation(board, conversation_id)
        await broadcast(board)
        return JSONResponse({"removed": removed, "conversation": item(s, conversation_id)})

    @app.get("/api/v1/conversations/{conversation_id}/timeline")
    async def conversation_timeline(conversation_id: str, request: Request) -> Response:
        s = guard(request, Action.BOARD_READ)
        if isinstance(s, JSONResponse):
            return s
        if repo.get_conversation(board.conn, conversation_id) is None:
            return error(404, "not_found")
        return JSONResponse({"events": repo.conversation_timeline(board.conn, conversation_id)})

    # --- conversations (002 US1, contracts/service-api.md "Conversations") ---------------

    @app.get("/api/v1/projects/{project}/conversations")
    async def conversations_list(project: str, request: Request) -> Response:
        s = guard(request, Action.BOARD_READ)
        if isinstance(s, JSONResponse):
            return s
        ws = project_config(board, project)
        if ws is None:
            return error(404, "not_found")
        q = request.query_params
        try:
            limit = max(1, min(int(q.get("limit", repo.LIST_PAGE)), repo.LIST_PAGE))
        except ValueError:
            return error(400, "bad_request")
        states = [x for x in q.get("state", "").split(",") if x] or None
        try:
            page = repo.list_conversations(
                board.conn, workspaces=[project], member=q.get("member") or None,
                lead_only=q.get("lead") in ("1", "true"), states=states,
                include_archived=q.get("archived") in ("1", "true") or "archived" in (states or []),
                cursor=q.get("cursor") or None, limit=limit, viewer_id=s.user.id,
            )  # fmt: skip
        except ValueError:
            return error(400, "bad_cursor")
        pins = repo.pinned_conversations(board.conn, s.user.id)
        items = [conversation_json(board, c, s.user, pins, ws) for c in page.items]
        return JSONResponse({"items": items, "next_cursor": page.next_cursor})

    @app.get("/api/v1/conversations/{conversation_id}")
    async def conversation_get(conversation_id: str, request: Request) -> Response:
        s = guard(request, Action.BOARD_READ)
        if isinstance(s, JSONResponse):
            return s
        c = repo.get_conversation(board.conn, conversation_id)
        if c is None:
            return error(404, "not_found")
        limits = history(board, c.workspace)
        try:
            page = repo.conversation_messages(
                board.conn, c.id, before=request.query_params.get("before") or None, **limits
            )
        except ValueError:
            return error(400, "bad_cursor")
        c = repo.get_conversation(board.conn, c.id) or c  # retention may have just marked it
        await refresh_plan(board, c.id)
        pins = repo.pinned_conversations(board.conn, s.user.id)
        names = auth.display_names(board.conn)
        return JSONResponse({
            "conversation": conversation_json(
                board, c, s.user, pins, project_config(board, c.workspace)
            ),
            "record": {
                "messages": [message_json(m, s.user, names) for m in page.messages],
                "before": page.before,
            },
            "plan": plan_json(board, c.id, names),
            "reviews": [review_json(r, s.user, names) for r in repo.reviews(board.conn, c.id)],
        })  # fmt: skip

    # Launches run on a worker thread with their own connection: tmux and the per-member launch
    # lock never block the loop that also serves hooks (002 research R5).
    _REFUSAL_STATUS = {
        "board_start_disabled": 403, "not_found": 404, "unknown_member": 404,
        "bad_worktree": 400,
        "holder_changed": 409,
        "tmux_failed": 503, "claude_missing": 503,
    }  # fmt: skip

    def refusal_params(code: str, raw: Mapping[str, object]) -> dict[str, object]:
        params = dict(raw)
        if code == "folder_held" and isinstance(params.get("conversation"), str):
            holder = repo.get_conversation(board.conn, str(params["conversation"]))
            # Its title too, so the board can say which conversation holds the folder.
            params = {"conversation": params["conversation"],
                      "project": holder.workspace if holder else None,
                      "title": holder.title if holder else None}  # fmt: skip
        params.pop("folder", None)  # a path is not needed to explain the refusal
        return params

    def refused(exc: conversation.LaunchRefusedError) -> JSONResponse:
        params = refusal_params(exc.code, exc.params)
        return error(_REFUSAL_STATUS.get(exc.code, 409), exc.code, **params)

    async def launch_action(
        fn: Callable[..., conversation.Started], ws: cfg.Workspace, *args: object, **kw: object
    ) -> conversation.Started:
        def run() -> conversation.Started:
            conn = db.connect(board.locs.database)
            try:
                return fn(board.locs, conn, ws, *args, origin="board", **kw)
            finally:
                conn.close()

        return await asyncio.to_thread(run)

    def item(s: auth.Session, cid: str) -> dict[str, object] | None:
        c = repo.get_conversation(board.conn, cid)
        if c is None:
            return None
        pins = repo.pinned_conversations(board.conn, s.user.id)
        return conversation_json(board, c, s.user, pins, project_config(board, c.workspace))

    @app.post("/api/v1/projects/{project}/conversations")
    async def conversation_start(project: str, request: Request) -> Response:
        s = guard(request, Action.CONVERSATION_START, write=True)
        if isinstance(s, JSONResponse):
            return s
        ws = project_config(board, project)
        if ws is None:
            return error(404, "not_found")
        body = await json_object(request)
        if body is None:
            return error(400, "bad_request")
        member, lead, mode = (
            body.get("member"),
            body.get("lead") is True,
            body.get("mode", "normal"),
        )
        if mode not in ("normal", "plan") or (lead == isinstance(member, str)):
            return error(400, "bad_request")  # exactly one of member / lead; no other mode (IV)
        with_members = body.get("with", [])
        if not isinstance(with_members, list) or not all(
            isinstance(m, str) for m in cast(list[object], with_members)
        ):
            return error(400, "bad_request")
        named = cast(list[str], with_members)
        if named and not (lead and mode == "plan"):
            return error(400, "with_needs_lead_plan")  # FR-041: members join a lead plan only
        preset = body.get("preset")
        if preset is not None and (not isinstance(preset, str) or "mode" in body or named):
            return error(400, "bad_request")  # a preset brings its own mode (W3)
        remote = launch_remote_control(body)  # this launch only; None follows the settings
        if isinstance(remote, JSONResponse):
            return remote
        if remote is not None and named:
            return error(400, "bad_request")
        if not ws.board.start_conversations:
            return error(403, "board_start_disabled")  # before any probe (FR-018)
        warning = None
        target = ws.member(str(member)) if not lead else None
        if target is not None:  # optional, never blocking (R15): a session we did not start?
            known = {c.claude_session_id for c in repo.list_conversations(
                board.conn, workspaces=[ws.name], member=target.name, limit=repo.LIST_PAGE
            ).items if c.claude_session_id}  # fmt: skip
            busy = await asyncio.to_thread(
                agents_probe.others_working, target.path, board.claude_version(), known
            )
            warning = "another_session_here" if busy else None
        worktree = body.get("worktree")
        if worktree is not None:  # Claude Code's own copy, behind the member's opt-in (US8)
            if not isinstance(worktree, str) or lead or named:
                return error(400, "bad_request")
            if target is None:
                return error(404, "unknown_member", member=str(member))
            if not target.worktrees:
                return error(409, "worktrees_not_enabled", member=str(member))
            if not cfg.SLUG_RE.fullmatch(worktree):
                return error(400, "bad_worktree", worktree=worktree)
            copy = conversation.copy_folder(target.path.resolve(), worktree)
            if not copy.exists() and body.get("confirm") is not True:
                # FR-071: before the first start, say where Claude Code will create the copy.
                return JSONResponse({"notice": "worktree_created_inside_member",
                                     "path": str(copy)}, status_code=409)  # fmt: skip
        outcomes: list[conversation.MemberOutcome] = []
        try:
            if named:
                started, outcomes = await launch_plan(ws, named, s.user.id)
            else:
                started = await launch_action(
                    conversation.start, ws, member=None if lead else member, mode=mode,
                    user_id=s.user.id, preset=preset, worktree=worktree,
                    remote_control=remote,
                )  # fmt: skip
        except conversation.LaunchRefusedError as exc:
            return refused(exc)
        await broadcast(board)
        body_out: dict[str, object] = {
            "conversation": item(s, started.conversation_id),
            "warning": warning,
        }
        if named:
            body_out["members"] = [outcome_json(o) for o in outcomes]
        return JSONResponse(body_out, status_code=202)

    async def launch_plan(
        ws: cfg.Workspace, named: list[str], user_id: str
    ) -> tuple[conversation.Started, list[conversation.MemberOutcome]]:
        def run() -> tuple[conversation.Started, list[conversation.MemberOutcome]]:
            conn = db.connect(board.locs.database)
            try:
                return conversation.start_lead_plan(
                    board.locs, conn, ws, named, origin="board", user_id=user_id
                )
            finally:
                conn.close()

        return await asyncio.to_thread(run)

    def outcome_json(o: conversation.MemberOutcome) -> dict[str, object]:
        out: dict[str, object] = {"member": o.member, "outcome": o.outcome}
        if o.conversation is not None:
            out["conversation"] = o.conversation
        if o.code is not None:
            out["code"] = o.code
            out["params"] = refusal_params(o.code, o.params)
        return out

    def owned(cid: str) -> tuple[repo.Conversation, cfg.Workspace] | None:
        c = repo.get_conversation(board.conn, cid)
        ws = project_config(board, c.workspace) if c is not None else None
        return (c, ws) if c is not None and ws is not None else None

    async def act(
        request: Request, cid: str, action: Action, fn: Callable[..., conversation.Started]
    ) -> Response:
        s = guard(request, action, write=True)
        if isinstance(s, JSONResponse):
            return s
        found = owned(cid)
        if found is None:
            return error(404, "not_found")
        _c, ws = found
        body = await json_object(request) if await request.body() else {}
        if body and body.get("worktree") is not None:
            # A branch runs where its origin ran (its copy, if any): a new copy cannot resume a
            # conversation Claude Code keeps under another folder (research F9, S5).
            return error(400, "bad_request")
        extra: dict[str, object] = {}
        remote = launch_remote_control(body or {})  # a one-off choice for this launch (D-27)
        if isinstance(remote, JSONResponse):
            return remote
        if remote is not None:
            extra["remote_control"] = remote
        if (
            fn in (conversation.resume, conversation.branch)
            and body
            and body.get("confirm_unknown") is True
        ):
            extra["allow_unknown"] = True  # the user chose to try although it is unknown
        if fn is conversation.related:  # carries nothing but the link: the mode asked for (W2)
            mode = (body or {}).get("mode", "normal")
            if mode not in ("normal", "plan"):
                return error(400, "bad_request")
            extra["mode"] = mode
        try:
            started = await launch_action(fn, ws, cid, user_id=s.user.id, **extra)
        except conversation.LaunchRefusedError as exc:
            return refused(exc)
        await broadcast(board)
        return JSONResponse({"conversation": item(s, started.conversation_id)}, status_code=202)

    @app.post("/api/v1/conversations/{conversation_id}/resume")
    async def conversation_resume(conversation_id: str, request: Request) -> Response:
        return await act(request, conversation_id, Action.CONVERSATION_RESUME, conversation.resume)

    @app.post("/api/v1/conversations/{conversation_id}/branch")
    async def conversation_branch(conversation_id: str, request: Request) -> Response:
        return await act(request, conversation_id, Action.CONVERSATION_BRANCH, conversation.branch)

    @app.post("/api/v1/conversations/{conversation_id}/related")
    async def conversation_related(conversation_id: str, request: Request) -> Response:
        return await act(request, conversation_id, Action.CONVERSATION_START, conversation.related)

    @app.post("/api/v1/conversations/{conversation_id}/stop")
    async def conversation_stop(conversation_id: str, request: Request) -> Response:
        s = guard(request, Action.CONVERSATION_STOP, write=True)
        if isinstance(s, JSONResponse):
            return s
        found = owned(conversation_id)
        if found is None:
            return error(404, "not_found")
        _c, ws = found

        def run() -> bool:
            conn = db.connect(board.locs.database)
            try:
                return conversation.stop(
                    conn, ws, conversation_id, origin="board", user_id=s.user.id,
                    locs=board.locs,
                )  # fmt: skip
            finally:
                conn.close()

        try:
            if not await asyncio.to_thread(run):
                return error(409, "not_running")
        except conversation.LaunchRefusedError as exc:
            return refused(exc)
        await broadcast(board)
        return JSONResponse({"conversation": item(s, conversation_id)}, status_code=202)

    # --- plans (002 US5, FR-042, FR-044) -----------------------------------------------------

    @app.post("/api/v1/conversations/{conversation_id}/reviews")
    async def conversation_review(conversation_id: str, request: Request) -> Response:
        """Mark one exact final reply or plan document version "Reviewed plan" (FR-042). A
        reply no longer kept, or a plan document that changed since it was shown, is refused:
        the mark never lands on something the user did not see."""
        s = guard(request, Action.PLAN_REVIEW, write=True)
        if isinstance(s, JSONResponse):
            return s
        c = repo.get_conversation(board.conn, conversation_id)
        if c is None:
            return error(404, "not_found")
        body = await json_object(request)
        kind = body.get("target_kind") if body else None
        ref = body.get("target_ref") if body else None
        if kind not in ("reply", "plan_file") or not isinstance(ref, str) or not ref:
            return error(400, "bad_request")
        if kind == "reply":
            m = repo.conversation_message(board.conn, c.id, ref)
            if m is None or m.author not in ("lead", "agent") or m.missed:
                return error(409, "stale_target")  # gone, or not a final reply
        else:
            await refresh_plan(board, c.id)  # a document changed on disk is no longer this one
            found = plans.latest(
                board.conn, board.locs, c.id, history(board, c.workspace)["max_age_days"]
            )
            if found is None or plan_ref(found[0]) != ref:
                return error(409, "stale_target")  # the plan changed since it was shown
        with repo.transaction(board.conn):
            if repo.mark_reviewed(board.conn, conversation_id=c.id, user_id=s.user.id,
                                  target_kind=kind, target_ref=ref):  # fmt: skip
                repo.add_lifecycle_event(board.conn, c.id, "plan_reviewed", "board",
                                         user_id=s.user.id, detail={"target": kind})  # fmt: skip
        await push_conversation(board, c.id)
        names = auth.display_names(board.conn)
        mine = next(
            r for r in repo.reviews(board.conn, c.id)
            if (r.target_kind, r.target_ref, r.user_id) == (kind, ref, s.user.id)
        )  # fmt: skip
        return JSONResponse({"review": review_json(mine, s.user, names)}, status_code=201)

    @app.post("/api/v1/conversations/{conversation_id}/implement")
    async def conversation_implement(conversation_id: str, request: Request) -> Response:
        """From a reviewed plan to normal conversations, in two steps (FR-044, research R19):
        first what holds each chosen member's folder, then, confirmed, stop and start."""
        s = guard(request, Action.CONVERSATION_IMPLEMENT, write=True)
        if isinstance(s, JSONResponse):
            return s
        found = owned(conversation_id)
        if found is None:
            return error(404, "not_found")
        _c, ws = found
        body = await json_object(request)
        members = body.get("members") if body else None
        if (
            not isinstance(members, list)
            or not members
            or not all(isinstance(m, str) for m in cast(list[object], members))
        ):
            return error(400, "bad_request")
        names = list(dict.fromkeys(cast(list[str], members)))
        for name in names:
            if ws.member(name) is None:
                return error(404, "unknown_member", member=name)
        draft = reviewed_plan_text(board, conversation_id)
        if draft is None:
            return error(409, "not_reviewed")  # only a reviewed plan starts implementation
        if body is None or body.get("confirm") is not True:

            def holding() -> list[dict[str, object]]:
                conn = db.connect(board.locs.database)
                try:
                    out: list[dict[str, object]] = []
                    for name in names:
                        held = conversation.holding(conn, ws, name)
                        out.append({"member": name, "holding": None if held is None else {
                            "conversation": held.id, "start_mode": held.start_mode}})  # fmt: skip
                    return out
                finally:
                    conn.close()

            return JSONResponse({"members": await asyncio.to_thread(holding)})
        # Step 2 names, per member, the holder step 1 showed (null: free), so only what the
        # user confirmed is stopped (Codex G007-1).
        raw = body.get("holders")
        if not isinstance(raw, dict):
            return error(400, "bad_request")
        seen = cast(dict[object, object], raw)
        if set(seen) != set(names) or not all(
            v is None or isinstance(v, str) for v in seen.values()
        ):
            return error(400, "bad_request")
        confirmed = {name: cast(str | None, seen[name]) for name in names}
        if not ws.board.start_conversations:
            return error(403, "board_start_disabled")  # before anything is stopped (FR-018)

        def run() -> list[conversation.MemberOutcome]:
            conn = db.connect(board.locs.database)
            try:
                return conversation.implement(
                    board.locs, conn, ws, conversation_id, confirmed, origin="board",
                    user_id=s.user.id,
                )  # fmt: skip
            finally:
                conn.close()

        try:
            outcomes = await asyncio.to_thread(run)
        except conversation.LaunchRefusedError as exc:
            return refused(exc)
        await broadcast(board)
        await push_conversation(board, conversation_id)
        return JSONResponse(
            {"results": [outcome_json(o) for o in outcomes], "draft": draft}, status_code=202
        )

    @app.post("/api/v1/conversations/{conversation_id}/compose")
    async def conversation_compose(conversation_id: str, request: Request) -> Response:
        """001 compose, addressed by conversation: it goes to that conversation's live launch."""
        s = guard(request, Action.SESSION_TYPE, write=True)
        if isinstance(s, JSONResponse):
            return s
        live = conversation_launch(conversation_id)
        if isinstance(live, JSONResponse):
            return live
        return await compose_as(s, live, request)

    @app.post("/api/v1/conversations/{conversation_id}/interrupt")
    async def conversation_interrupt(conversation_id: str, request: Request) -> Response:
        """Interrupt, addressed by conversation: it goes to that conversation's live launch."""
        s = guard(request, Action.SESSION_TYPE, write=True)
        if isinstance(s, JSONResponse):
            return s
        live = conversation_launch(conversation_id)
        if isinstance(live, JSONResponse):
            return live
        return await interrupt_as(s, live)

    @app.post("/api/v1/conversations/{conversation_id}/remote-control")
    async def conversation_remote_control(conversation_id: str, request: Request) -> Response:
        """Turn Remote Control on, addressed by conversation: its live launch."""
        return await conversation_remote_control_switch(conversation_id, request, turn_on=True)

    @app.post("/api/v1/conversations/{conversation_id}/remote-control/off")
    async def conversation_remote_control_off(conversation_id: str, request: Request) -> Response:
        """Turn Remote Control off, addressed by conversation: its live launch."""
        return await conversation_remote_control_switch(conversation_id, request, turn_on=False)

    async def conversation_remote_control_switch(
        conversation_id: str, request: Request, *, turn_on: bool
    ) -> Response:
        s = guard(request, Action.SESSION_TYPE, write=True)
        if isinstance(s, JSONResponse):
            return s
        live = conversation_launch(conversation_id)
        if isinstance(live, JSONResponse):
            return live
        return await remote_control_as(s, live, request, turn_on=turn_on)

    @app.get("/api/v1/threads/{thread}")
    async def thread_get(thread: str, request: Request) -> Response:
        s = guard(request, Action.BOARD_READ)
        if isinstance(s, JSONResponse):
            return s
        ws = viewed(request)
        if ws is None or thread not in thread_names(ws):
            return error(404, "not_found")
        return JSONResponse({
            "messages": room_json(board, ws.name, s.user, thread),
            **thread_meta(board, ws.name, thread),
        })  # fmt: skip

    @app.delete("/api/v1/threads/{thread}")
    async def thread_clear(thread: str, request: Request) -> Response:
        s = guard(request, Action.ROOM_CLEAR, write=True)
        if isinstance(s, JSONResponse):
            return s
        ws = viewed(request)
        if ws is None or thread not in thread_names(ws):
            return error(404, "not_found")
        cid = thread_conversation(board, ws.name, thread)
        if cid is not None:  # FR-035: one conversation's record, never every past one
            plans.clear_record(board.conn, board.locs, cid)
            repo.add_lifecycle_event(board.conn, cid, "cleared", "board", user_id=s.user.id)
        await broadcast(board)
        return JSONResponse({"ok": True})

    @app.delete("/api/v1/room")
    async def room_clear(request: Request) -> Response:
        s = guard(request, Action.ROOM_CLEAR, write=True)
        if isinstance(s, JSONResponse):
            return s
        ws = viewed(request)
        cid = thread_conversation(board, ws.name, repo.ROOM) if ws is not None else None
        if cid is not None:
            plans.clear_record(board.conn, board.locs, cid)
            repo.add_lifecycle_event(board.conn, cid, "cleared", "board", user_id=s.user.id)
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
                elif isinstance(msg, dict) and cast(dict[str, object], msg).get("type") == "view":
                    # The viewer chose a project (002 US3): a fresh snapshot of that one.
                    wanted = cast(dict[str, object], msg).get("project")
                    board.views[ws] = wanted if isinstance(wanted, str) and wanted else None
                    board.room_seen.pop(ws, None)
                    for message in live_snapshot(board, session.user, ws):
                        await ws.send_json(message)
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
