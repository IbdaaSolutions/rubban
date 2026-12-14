"""The board service: HTTP + WebSocket API, the built board, the public catalogue
(contracts/service-api.md; FR-040 to FR-068).

Every route except sign-in, the setup link's (012), the public catalogue and static assets
requires a signed-in session, and every authenticated route calls ``authorize`` exactly once.
State-changing routes require the CSRF header. WebSocket upgrades check ``Origin``. Live and
terminal connections are closed when their sign-in ends. Routes are ``async`` so they share the
service's event-loop thread (and its SQLite connection) with hook ingest. The exception is
password hashing at sign-in and user creation: it runs in a worker thread so a slow hash never
stalls the loop, using the same connection, whose access SQLite serialises.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import sqlite3
import threading
import time
import unicodedata
from collections import defaultdict
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from starlette.websockets import WebSocketDisconnect

import rubban
from rubban import messages, paths, versioncheck
from rubban.config import brief as brief_mod
from rubban.config import models as cfg
from rubban.config import spaces as spaces_mod
from rubban.launch import agents_probe, conversation, lock, partner, resumable, tmux
from rubban.launch import argv as argv_mod
from rubban.launch import project as project_mod
from rubban.service import access as access_mod
from rubban.service import (
    attachments,
    auth,
    files,
    manage,
    plans,
    proxyheaders,
    server_routes,
    ticket_routes,
    updates_routes,
)
from rubban.service import memory as memory_mod
from rubban.service import prompts as prompts_mod
from rubban.service import prs as prs_mod
from rubban.service import setup as setup_mod
from rubban.service import usage as usage_mod
from rubban.service import workbench_files as wb
from rubban.service.authz import Action, authorize
from rubban.service.composer import (
    COMPACT_TEXT,
    MAX_CHARS,
    RETRY_TEXT,
    Composer,
    UnsettledError,
    attach_block,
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
    found_files,
    history,
    live_snapshot,
    messages_json,
    observed_alive,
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
    session_lock_json,
    thread_conversation,
    thread_meta,
    thread_names,
    user_session_ids,
    workspace_json,
)
from rubban.service.remote import RemoteControl
from rubban.store import db, repo
from rubban.store import reset as reset_mod
from rubban.store import search as search_mod
from rubban.store import tickets as tickets_mod

COOKIE = "rubban_session"
CSRF_HEADER = "x-rubban-csrf"
if TYPE_CHECKING:
    from rubban.service.console import ConsoleManager
    from rubban.service.terminal import Terminals

log = logging.getLogger("rubban.service")
STATIC = Path(__file__).resolve().parent / "static"
WS_CLOSE_FORBIDDEN = 4403
REPLIES_SHOWN = 5  # Overview shows the newest few across the projects it names
REPLY_PROJECTS_MAX = 200  # names one request may ask about: a config read and queries for each
REPLY_CHARS = 200  # a reply as Overview lists it: one line's worth, never the whole of it
# 012: the word the danger zone asks the owner to type, per locale (the board's catalogue).
DANGER_CONFIRM_KEY = "board:danger.confirm_word"
RESET_TASKS: set[asyncio.Future[Any]] = set()  # work a reset left running past its reply
ROOM_EVERYONE = "all"  # the lead's mention for every member (lead_template.md)


@dataclass
class Board:
    conn: sqlite3.Connection
    locs: paths.Locations
    service: cfg.Service
    terminal: Terminals | None = None  # attached when enabled
    console: ConsoleManager | None = None  # 009: attached when [console] and [terminal] are on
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
    # 011: the ticket each live viewer has open in that project; None shows every agent.
    ticket_views: dict[WebSocket, str | None] = field(default_factory=dict[WebSocket, str | None])
    # 006: uploads streaming now, so the quota holds before a body is read (review boundary 2).
    uploads: attachments.UploadSlots = field(default_factory=attachments.UploadSlots)
    # 007 US2: the owner's own gh, found once when the service starts (W9.5), and its cache.
    prs: prs_mod.Prs = field(default_factory=lambda: prs_mod.Prs(None))
    # 007 review P2: per project, one of a partner open, a settings change (with the ending of
    # partner shells it may bring) and a partner terminal's registration at a time.
    partner_locks: defaultdict[str, asyncio.Lock] = field(
        default_factory=lambda: defaultdict(asyncio.Lock)
    )

    # 012 research R11: a reset found cut short at start ("interrupted": nothing deleted;
    # "finished": completed then), said on the live summary while this service runs.
    reset_note: str | None = None

    # 015: the access gate's state (peer record, open WebSockets), made by create_app.
    access: access_mod.Access | None = None
    # 015 research D6: set by "Restart server now"; the serve loop stops and the process
    # restarts in place.
    restart: Callable[[], None] | None = None
    # 015: the settings file as the serve loop last applied it (its mtime); None makes the
    # loop read and apply the file again at its next tick (a board save sets it, D7).
    settings_seen: float | None = None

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

    def active_projects(self, *, archived: bool = False) -> list[str]:
        """The projects Home, the switcher and spaces list: archived ones left out (012
        FR-021); with ``archived``, only those (Home's Archived list)."""
        active = set(cfg.list_workspaces(self.locs))
        return [n for n in self.projects() if (n in active) != archived]


def removed_project_json(r: repo.RemovedProject) -> dict[str, object]:
    """A removed project whose records are kept (contracts/api.md ``GET /removed-projects``):
    ``expires_at`` is when retention deletes them, None when its records have no age limit."""
    expires: str | None = None
    if r.history_max_age_days is not None:
        removed_at = datetime.fromisoformat(r.removed_at)
        expires = (removed_at + timedelta(days=r.history_max_age_days)).isoformat()
    return {"name": r.name, "prefix": r.prefix, "removed_at": r.removed_at,
            "expires_at": expires}  # fmt: skip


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
# GET /api/v1/attachments/{id} (006 contracts): shown as an image, never run, guessed or kept.
# no-store stays: a cleared record must leave no copy in the browser's cache (Principle VI).
ATTACHMENT_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Content-Disposition": "inline",
    "Cache-Control": "private, no-store",
    "Content-Security-Policy": "default-src 'none'; img-src 'self'; sandbox",
}
PROMPT_BODY_MAX = 64 * 1024  # a saved prompt: a label and at most MAX_CHARS of text, as JSON


def tool_on(ws: cfg.Workspace | None, name: str) -> bool:
    """The one guard of every 007 route (research W1): is the project's tool on? A route whose
    tool is off answers 404 ``not_found``, as if it did not exist (SC-002)."""
    return ws is not None and ws.board.tools.on(name)


def tool_switches(tools: object) -> bool:
    """``tools`` in a settings change: known names only, each a real boolean."""
    if not isinstance(tools, dict):
        return False
    given = cast(dict[object, object], tools)
    return all(k in cfg.TOOL_NAMES and isinstance(v, bool) for k, v in given.items())


settings_values = manage.settings_values  # the one definition, shared with ``rub project set``


def ticket_settings(value: object) -> bool:
    """A board edit of ``[tickets]`` (011): only the switch, the limit and (013) the auto-close
    days (null: off), of the right types (the ranges are the definition's own validators')."""
    if not isinstance(value, dict) or not value:
        return False
    v = cast(dict[str, object], value)
    if set(v) - {"lead_may_add_agents", "folder_limit", "auto_close_days"}:
        return False
    switch = v.get("lead_may_add_agents")  # null: as the server says
    switch_ok = switch is None or isinstance(switch, bool)
    limit = v.get("folder_limit", 1)
    days = v.get("auto_close_days", 1)
    days_ok = days is None or (isinstance(days, int) and not isinstance(days, bool))
    return switch_ok and days_ok and isinstance(limit, int) and not isinstance(limit, bool)


def create_app(board: Board) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.state.board = board
    # Uploads never sent, and reservations a stopped service left, go when it starts (006 R6).
    with contextlib.suppress(OSError, paths.UnsafeLocationError):
        attachments.sweep_unsent(board.conn, board.locs)
    repo.release_sending_file_notes(board.conn)  # 007: a Send the stopped service left (W9.9)
    # 012 research R11: a reset cut while deleting is finished, one cut while stopping (which
    # deleted nothing) is reported, before anything else reads the records.
    try:
        board.reset_note = reset_mod.finish_interrupted(board.conn, board.locs)
    except Exception:
        log.warning("an interrupted reset was not finished", exc_info=True)
        board.reset_note = "interrupted"
    if board.reset_note is not None:
        log.warning("reset: an interrupted reset was %s", board.reset_note)
    # 012 research R1: a rename an interruption left is finished before anything reads names.
    try:  # never stops the service: an unfinished one keeps its journal (review ERROR-2)
        manage.finish_interrupted_renames(board.locs)
    except Exception:
        log.warning("interrupted renames were not finished", exc_info=True)

    if board.access is None:  # one per service, whichever app object serves it
        board.access = access_mod.Access(board)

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
        request: Request,
        action: Action | None,
        *,
        write: bool = False,
        target: str | None = None,
    ) -> auth.Session | JSONResponse:
        """Signed in (and the CSRF header for a change), then ``action`` authorised (on
        ``target``, a project, when the route names one). ``None`` only for a route that
        authorises itself once it knows its action or target (``allowed``)."""
        session = session_of(request)
        if session is None:
            return error(401, "signed_out")
        if write and not auth.csrf_ok(session, request.headers.get(CSRF_HEADER)):
            return error(403, "csrf")
        if action is not None and not authorize(session.user, action, target):
            return error(403, "forbidden")
        if write and reset_mod.in_progress(board.locs):
            return error(503, "resetting")  # 012 R11: every change and start, until it ends
        return session

    def allowed(s: auth.Session, action: Action, target: str | None) -> JSONResponse | None:
        """The one ``authorize`` of a route that first had to look up its target (006: an
        attachment's project). Asked even when nothing was found, so a refusal is 403 whatever
        exists, and a missing thing is 404 only to a user who may ask."""
        return None if authorize(s.user, action, target) else error(403, "forbidden")

    def composer() -> Composer:
        """The one composer: its per-session locks and its Escape cooldown are shared."""
        if board.composer is None:
            board.composer = Composer(board.conn, board.service.composer.enabled)
        return board.composer

    def live_launch(card_id: str) -> repo.Launch | None:
        """A running session's launch a card action may type into, or None (404)."""
        launch = repo.get_launch(board.conn, card_id)
        if launch is None or launch.ended_at is not None or launch.side:
            return None  # nothing is typed into a start-command window or a partner shell
        return launch

    def card_conversation(launch_id: str, asked: str) -> str | None:
        """The conversation a card's launch works in now. Ended since (a Restart stopped it),
        the one it worked in last, when that is still the one asked for: the conversation goes
        on, in its new launch."""
        now_in = repo.launch_conversation_of(board.conn, launch_id)
        launch = repo.get_launch(board.conn, launch_id)
        if now_in is None and launch is not None and launch.ended_at is not None:
            past = repo.launch_sessions(board.conn, launch_id)
            return asked if past and past[-1][0] == asked else None
        return now_in

    def running_in(conversation_id: str) -> Callable[[], tuple[str | None, str | None]]:
        """For ``Composer.holding``: the conversation, with the launch running in it now."""

        def target() -> tuple[str | None, str | None]:
            live = conversation.live_launch(board.conn, conversation_id)
            return (live.id if live else None), conversation_id

        return target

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
        return signed_in(user, origin, {})

    def signed_in(
        user: auth.User, origin: proxyheaders.Origin, body: dict[str, object], status: int = 200
    ) -> JSONResponse:
        """A new sign-in session for ``user``: its cookie, and its CSRF token in the body. The
        one way a session starts, from sign-in and from the setup link (012 FR-007a)."""
        lifetime = timedelta(hours=board.service.session.lifetime_hours)
        token, session = auth.start_session(
            board.conn, user, lifetime=lifetime, client=origin.client
        )
        resp = JSONResponse({**body, "csrf": session.csrf_token}, status_code=status)
        resp.set_cookie(
            COOKIE, token, max_age=int(lifetime.total_seconds()), httponly=True,
            samesite="strict", secure=origin.scheme == "https", path="/",
        )  # fmt: skip
        return resp

    # 012 FR-007, research R5: the setup routes, the only ones without sign-in. The secret is
    # checked before anything else is said, so no caller without it learns whether an owner
    # exists; failures count against the sign-in throttle of the caller's address.
    @app.post("/api/v1/setup/owner")
    async def setup_owner(request: Request) -> Response:
        origin = request_origin(board, request)
        body = await json_object(request)
        if body is None:
            return error(400, "bad_request")
        keys = [f"addr:{origin.client}"]
        wait = auth.throttled_for(board.conn, keys)
        if wait:
            resp = error(429, "throttled", seconds=wait)
            resp.headers["Retry-After"] = str(wait)
            return resp
        secret = body.get("secret")
        if not setup_mod.valid(board.conn, secret):
            auth.record_failure(
                board.conn, keys,
                max_failures=board.service.auth.max_failures,
                backoff=board.service.auth.backoff_seconds,
            )  # fmt: skip
            return error(403, "setup_invalid")
        if setup_mod.owner_exists(board.conn):
            return error(409, "owner_exists")
        username, password = body.get("username"), body.get("password")
        if not isinstance(username, str) or not isinstance(password, str):
            return error(400, "bad_request")
        if not auth.normalise(username):
            return error(400, "username_required")
        if len(password) < auth.MIN_PASSWORD:
            return error(400, "password_too_short", min=auth.MIN_PASSWORD)
        # The slow hash first, off the loop; then one short write transaction (R5).
        hashed = await asyncio.to_thread(auth.hash_password, password)
        try:
            user = setup_mod.create_owner(board.conn, secret, username, hashed)
        except setup_mod.SetupInvalidError:
            return error(403, "setup_invalid")  # used or replaced meanwhile
        except setup_mod.OwnerExistsError:
            return error(409, "owner_exists")
        except auth.UserExistsError:
            return error(409, "user_exists")
        auth.clear_failures(board.conn, keys)
        shown = {"id": user.id, "username": user.username, "display_name": user.display_name,
                 "is_owner": user.is_owner}  # fmt: skip
        return signed_in(user, origin, {"user": shown}, status=201)

    @app.get(setup_mod.PATH)
    async def setup_page() -> Response:
        """The board's own page; the fragment carrying the secret never reaches here, and
        opening the page consumes nothing. No referrer ever leaves it."""
        return board_index(headers={"Referrer-Policy": "no-referrer", "Cache-Control": "no-store"})

    def board_index(headers: dict[str, str]) -> Response:
        index = STATIC / "index.html"
        if not index.is_file():
            resp = error(503, "board_not_built")
            resp.headers.update(headers)
            return resp
        return FileResponse(index, headers=headers)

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
        # Revalidated on every load (its ETag makes that cheap): heuristically cached, an old
        # catalogue outlived an upgrade on a phone and new keys showed as their names (014).
        return FileResponse(
            path, media_type="application/json", headers={"Cache-Control": "no-cache"}
        )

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

    def console_switch() -> str:
        from rubban.service.console import unavailable  # local: avoid import cycle

        if board.console is None:
            return "off"
        return "unavailable" if unavailable() is not None else "on"

    @app.get("/api/v1/me")
    async def me(request: Request) -> Response:
        s = guard(request, Action.ME_READ)
        if isinstance(s, JSONResponse):
            return s
        u = s.user
        return JSONResponse({
            "id": u.id,  # 011: the board keys per-user device memory by it
            "username": u.username, "display_name": u.display_name, "locale": u.locale,
            "theme": u.theme, "palette": u.palette, "comic": u.comic, "halo": u.halo,
            "is_owner": u.is_owner,
            "csrf": s.csrf_token,
            # 004 US4: whether this viewer may "Open on this computer" (the open route's own
            # check: the owner's setting, and a raw loopback peer that is no trusted proxy).
            "local": opens_locally(request),
            # 009: the rub console, for the owner only ("on", "off" or "unavailable").
            **({"console": console_switch()} if u.is_owner else {}),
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
        locale, theme, palette = body.get("locale"), body.get("theme"), body.get("palette")
        comic, halo = body.get("comic"), body.get("halo")
        if not (
            isinstance(locale, str | None)
            and isinstance(theme, str | None)
            and isinstance(palette, str | None)
            and isinstance(comic, bool | None)
            and isinstance(halo, bool | None)
        ):
            return error(400, "bad_request")
        if locale is not None and locale not in {loc["code"] for loc in active_locales()}:
            return error(400, "unknown_locale")
        if theme is not None and theme not in ("system", "light", "dark"):
            return error(400, "unknown_theme")
        palettes = ("ember", "slate", "tide", "candy", "pop", "matrix")
        if palette is not None and palette not in palettes:
            return error(400, "unknown_palette")
        auth.update_preferences(
            board.conn, s.user.id,
            locale=locale,
            theme=theme,
            palette=palette,
            comic=comic,
            halo=halo,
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
        ids = attachment_ids(body)
        if isinstance(ids, JSONResponse):
            return ids
        text = message_text(body.get("text"), ids)
        if isinstance(text, JSONResponse):
            return text
        command = compact_command(text, ids)
        if command is not False:
            return command if isinstance(command, JSONResponse) else await compact_as(s, launch)
        return await send_message(s, launch, text, ids, sent_record(s, launch, text, ids))

    def sent_record(
        s: auth.Session, launch: repo.Launch, text: str, ids: list[str]
    ) -> Callable[[], str | None]:
        """How a delivered board message is kept. The agent's thread holds what you sent it
        (FR-090); undelivered text is not kept. A message with images is kept in the lead's
        record too: its images belong to a message."""
        thread = launch.member or (repo.ROOM if ids else None)

        def record() -> str | None:
            if thread is None:
                return None
            mid = repo.add_room_message(
                board.conn, workspace=launch.workspace, thread=thread, launch_id=launch.id,
                author="user", user_id=s.user.id, text=text, **history(board, launch.workspace),
            )  # fmt: skip
            repo.title_from_first_message(  # FR-032: titled by what the user first sent
                board.conn,
                repo.thread_conversation(board.conn, launch.workspace, thread, launch.id),
                text,
            )
            return mid

        return record

    def attachment_ids(body: dict[str, object]) -> list[str] | JSONResponse:
        """A compose's ``attachments``: 0-5 upload ids (006 contracts "Compose")."""
        raw = body.get("attachments", [])
        if not isinstance(raw, list) or not all(
            isinstance(i, str) for i in cast(list[object], raw)
        ):
            return error(400, "bad_request")
        ids = cast(list[str], raw)
        if len(ids) > attachments.MAX_PER_MESSAGE:
            return error(400, "too_many_attachments", max=attachments.MAX_PER_MESSAGE)
        return ids

    def message_text(text: object, ids: list[str]) -> str | JSONResponse:
        """The owner's text, checked; it may be empty when the message carries images."""
        if not isinstance(text, str) and not (text is None and ids):
            return error(400, "empty_text")
        text = text if isinstance(text, str) else ""
        if ids and not text.strip():
            return ""
        problem = text_problem(text)
        return text if problem is None else error(400, problem, max=MAX_CHARS)

    def compact_command(text: str, ids: list[str], *, more: bool = False) -> bool | JSONResponse:
        """006 R7: a message that is exactly ``/compact`` (trimmed) with nothing else (``ids``:
        no images; ``more``: no mentions) is sent through Compact, the button's guarded path:
        True. ``/compact`` with anything else is refused, before an upload is reserved. Any
        other text, ``/`` or not, is the owner's own message: False."""
        words = text.split()
        if not words or words[0] != COMPACT_TEXT:
            return False
        if len(words) == 1 and not ids and not more:
            return True
        return error(400, "slash_not_allowed")

    async def send_message(
        s: auth.Session,
        launch: repo.Launch,
        message: str,
        ids: list[str],
        record: Callable[[], str | None],
        *,
        conversation: str | None = None,
    ) -> Response:
        """Deliver ``message`` and its images to ``launch`` (006 R6): the uploads are reserved
        first (all or none, so two composes never send one), named by absolute path after the
        text, given back on any refusal or failure, and marked sent in the transaction that
        records the message (``record``, which returns its row id). ``conversation``: the one
        the message was written for (else the launch's now), read before any wait and checked
        again under the composer's mutexes: a launch moved meanwhile gets nothing."""
        cid = conversation or repo.launch_conversation_of(board.conn, launch.id)
        try:
            if ids and cid is None:
                raise repo.AttachmentError("bad_attachment")
            files = attachments.resolve_for_send(
                board.conn, board.locs, ids, conversation_id=cid or "", user_id=s.user.id
            )
        except repo.AttachmentError as exc:
            return error(400, exc.code)
        try:
            wire = attachments.delivered_text(message, files)
            if len(wire) > MAX_CHARS:  # the paths count: the session receives them all
                attachments.release(board.conn, ids)
                return error(400, "text_too_long", max=MAX_CHARS)
            result = await composer().deliver(s.user.id, launch, wire, conversation=cid)
        except BaseException:
            attachments.release(board.conn, ids)
            raise
        if result.outcome != "delivered":
            attachments.release(board.conn, ids)
            await broadcast(board)
            return error(409, result.code)
        delivered(launch, ids, record)
        await broadcast(board)
        return JSONResponse({"outcome": "delivered"}, status_code=202)

    def delivered(launch: repo.Launch, ids: list[str], record: Callable[[], str | None]) -> None:
        """Record a message the session got, its reserved images marked sent with it. If that
        fails the session has the text all the same: the answer stays "delivered", the images
        go back to ``uploaded`` (never left reserved) and the failure is logged."""
        try:
            with repo.transaction(board.conn):
                mid = record()
                if mid is not None and ids:
                    # Cleared while it was being typed: the message stays, its images are gone.
                    with contextlib.suppress(repo.AttachmentError):
                        repo.mark_sent(board.conn, ids, message_id=mid)
        except Exception:
            log.exception("delivered to launch %s but not recorded", launch.id)
            attachments.release(board.conn, ids)
            return
        if ids:
            sweep_attachments()  # retention may just have removed an older message's images

    async def clear_record(conversation_id: str) -> int:
        """``plans.clear_record``, its images' folder removed off the event loop (rmtree)."""
        removed = plans.clear_record(board.conn, board.locs, conversation_id,
                                     attachment_folder=False)  # fmt: skip
        await asyncio.to_thread(attachments.remove_folder, board.locs, conversation_id)
        return removed

    def sweep_attachments() -> None:
        with contextlib.suppress(OSError, paths.UnsafeLocationError):
            attachments.sweep(board.conn, board.locs)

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

    # --- 006 US3: Retry (contracts/service-api.md "Retry", research R4) ----------------------

    @app.post("/api/v1/cards/{card_id}/retry")
    async def retry(card_id: str, request: Request) -> Response:
        """Type RETRY_TEXT into a Rate-limited session, through the composer's guards."""
        s = guard(request, Action.SESSION_TYPE, write=True)
        if isinstance(s, JSONResponse):
            return s
        return await retry_as(s, card_id)

    async def retry_as(s: auth.Session, card_id: str) -> Response:
        """Retry for a request authorized once already (FR-064): both routes end here. The
        record keeps it like any message the user sent, marked ``kind = 'retry'``; the board's
        draft is never read or cleared."""
        launch = live_launch(card_id)
        if launch is None:
            return error(404, "not_found")
        result = await composer().retry(s.user.id, launch)
        log.info("retry: user %s, launch %s: %s", s.user.id, launch.id, result.code)
        if result.outcome != "delivered":
            await broadcast(board)
            return error(409, result.code)

        def record() -> str:
            return repo.add_room_message(
                board.conn, workspace=launch.workspace, thread=launch.member or repo.ROOM,
                launch_id=launch.id, author="user", user_id=s.user.id, text=RETRY_TEXT,
                kind="retry", **history(board, launch.workspace),
            )  # fmt: skip

        delivered(launch, [], record)
        await broadcast(board)
        return JSONResponse({"outcome": "delivered"}, status_code=202)

    # --- 006 US4: Compact (contracts/service-api.md "Compact", research R2) --------------------

    @app.post("/api/v1/cards/{card_id}/compact")
    async def compact(card_id: str, request: Request) -> Response:
        """Type Claude Code's ``/compact`` into an idle session, through the composer's guards."""
        s = guard(request, Action.SESSION_TYPE, write=True)
        if isinstance(s, JSONResponse):
            return s
        launch = live_launch(card_id)
        if launch is None:
            return error(404, "not_found")
        return await compact_as(s, launch)

    async def compact_as(s: auth.Session, launch: repo.Launch) -> Response:
        """Compact for a request authorized once already (FR-064): the routes and a compose of
        exactly ``/compact`` end here. Nothing is kept in the thread: it is a command (the
        composer's audit keeps who, when and the outcome), and "sent" never claims the
        compaction finished (Principle V)."""
        capable = versioncheck.supports("typed_compact", board.claude_version())
        result = await composer().compact(s.user.id, launch, capable=capable)
        log.info("compact: user %s, launch %s: %s", s.user.id, launch.id, result.code)
        await broadcast(board)
        if result.outcome == "sent":
            return JSONResponse({"outcome": "sent"}, status_code=202)
        return error(409, result.code)

    # --- 006 US5: the session lock (contracts/service-api.md "Session lock", research R3) -----

    @app.post("/api/v1/cards/{card_id}/lock")
    async def card_lock(card_id: str, request: Request) -> Response:
        return await session_lock_route(request, card_id=card_id, lock=True)

    @app.post("/api/v1/cards/{card_id}/unlock")
    async def card_unlock(card_id: str, request: Request) -> Response:
        return await session_lock_route(request, card_id=card_id, lock=False)

    @app.post("/api/v1/conversations/{conversation_id}/lock")
    async def conversation_lock(conversation_id: str, request: Request) -> Response:
        return await session_lock_route(request, conversation_id=conversation_id, lock=True)

    @app.post("/api/v1/conversations/{conversation_id}/unlock")
    async def conversation_unlock(conversation_id: str, request: Request) -> Response:
        return await session_lock_route(request, conversation_id=conversation_id, lock=False)

    async def session_lock_route(
        request: Request,
        *,
        lock: bool,
        card_id: str | None = None,
        conversation_id: str | None = None,
    ) -> Response:
        """Lock a conversation against typing from the board, or unlock it; a card resolves to
        the conversation its launch works in now. Written under the composer's mutexes of the
        launch (a card's own; by conversation, the one running in it) and of that conversation
        (``Composer.holding``), so an action in flight (a paste settling, Remote Control's
        panel, a Restart's stop and relaunch) ends first, also one typed for the conversation
        the launch has just left, and no key is pressed after the lock is recorded. Both are
        read again once held: a card whose launch moved meanwhile locks the conversation it
        works in now, never the one it left, and one that works in none is 409 ``not_running``.
        Stop, Restart, Resume and the terminal are not affected."""
        s = guard(request, None, write=True)
        if isinstance(s, JSONResponse):
            return s
        if card_id is not None:
            bound = live_launch(card_id)
            denied = allowed(s, Action.SESSION_LOCK, bound.workspace if bound else None)
            if denied is not None:
                return denied
            if bound is None:
                return error(404, "not_found")
            asked = repo.launch_conversation_of(board.conn, bound.id)
            if asked is None:
                return error(409, "no_conversation")
            lid = bound.id

            def target() -> tuple[str | None, str | None]:
                return lid, card_conversation(lid, asked)
        else:
            c = repo.get_conversation(board.conn, conversation_id or "")
            denied = allowed(s, Action.SESSION_LOCK, c.workspace if c else None)
            if denied is not None:
                return denied
            if c is None:
                return error(404, "not_found")
            target = running_in(c.id)
        change = repo.lock_conversation if lock else repo.unlock_conversation
        try:
            async with composer().holding(target) as cid:
                if cid is None:
                    return error(409, "not_running")
                change(board.conn, cid, s.user.id)
        except UnsettledError:  # it kept moving: as Restart says (launch_busy)
            return error(409, "launch_busy")
        except repo.ConversationError as exc:
            return error(404 if exc.code == "not_found" else 409, exc.code)
        log.info("session %s: user %s, conversation %s", "lock" if lock else "unlock",
                 s.user.id, cid)  # fmt: skip
        await push_conversation(board, cid)
        await broadcast(board)
        return JSONResponse({"session_lock": session_lock_json(board, cid)})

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

    # --- attachments (006 US2, contracts/service-api.md "Attachments", research R6) -----------

    @app.post("/api/v1/cards/{card_id}/attachments")
    async def attachment_upload(card_id: str, request: Request) -> Response:
        """One image as the raw body (no multipart). Its type is read from its first bytes,
        never from Content-Type; ``?name=`` is display text only."""
        s = guard(request, None, write=True)
        if isinstance(s, JSONResponse):
            return s
        launch = live_launch(card_id)
        denied = allowed(s, Action.SESSION_TYPE, launch.workspace if launch else None)
        if denied is not None:
            return denied
        if launch is None:
            return error(404, "not_found")
        return await upload_as(s, launch, request)

    @app.post("/api/v1/conversations/{conversation_id}/attachments")
    async def conversation_attachment_upload(conversation_id: str, request: Request) -> Response:
        """An upload addressed by conversation: it is kept for that conversation's live launch."""
        s = guard(request, None, write=True)
        if isinstance(s, JSONResponse):
            return s
        c = repo.get_conversation(board.conn, conversation_id)
        denied = allowed(s, Action.SESSION_TYPE, c.workspace if c else None)
        if denied is not None:
            return denied
        live = conversation_launch(conversation_id)
        if isinstance(live, JSONResponse):
            return live
        launch = live_launch(live)
        if launch is None:
            return error(409, "not_running")
        return await upload_as(s, launch, request)

    async def upload_as(s: auth.Session, launch: repo.Launch, request: Request) -> Response:
        """Refused as the card's Attach is (``attach_block``), before a byte is read; then
        streamed to disk, capped, and recorded with the quota (409 ``upload_quota``)."""
        cid = repo.launch_conversation_of(board.conn, launch.id)
        blocked = attach_block(
            board.service.composer.enabled,
            locked=cid is not None and repo.open_lock(board.conn, cid) is not None,
            capable=versioncheck.supports("image_path_read", board.claude_version()),
            conversation=cid is not None,
        )
        if blocked is not None or cid is None:
            return error(409, blocked or "no_conversation")
        declared = request.headers.get("content-length", "")
        size = int(declared) if declared.isdecimal() else attachments.MAX_BYTES
        if size > attachments.MAX_BYTES:  # said to be too large: not one byte is read
            return error(413, "attachment_too_large", max=attachments.MAX_BYTES)
        with contextlib.suppress(OSError, paths.UnsafeLocationError):
            # Day-old uploads never sent; strays wait for the reconciler (it lists every folder).
            attachments.sweep_unsent(board.conn, board.locs, strays=False)
        try:
            # A slot first (per user, a byte budget, and the unsent quota with what streams now
            # counted), then the body, capped at the size it said it had.
            with board.uploads.hold(board.conn, s.user.id, size):
                a = await attachments.store(
                    board.conn, board.locs, request.stream(), conversation_id=cid,
                    launch_id=launch.id, user_id=s.user.id,
                    name=request.query_params.get("name"), limit=size,
                )  # fmt: skip
        except repo.AttachmentError as exc:
            if exc.code == "attachment_too_large":
                return error(413, exc.code, max=attachments.MAX_BYTES)
            return error(415 if exc.code == "not_an_image" else 409, exc.code)
        log.info("attachment: user %s, launch %s: %s bytes", s.user.id, launch.id, a.size)
        body = {"id": a.id, "name": a.name, "size": a.size, "media_type": a.media_type}
        return JSONResponse(body, status_code=201)

    def attachment_target(attachment_id: str) -> tuple[repo.Attachment | None, str | None]:
        """An attachment and its project (the authorisation target), while its conversation
        exists."""
        a = repo.get_attachment(board.conn, attachment_id)
        c = repo.get_conversation(board.conn, a.conversation_id) if a else None
        return (a, c.workspace) if a and c else (None, None)

    @app.get("/api/v1/attachments/{attachment_id}")
    async def attachment_get(attachment_id: str, request: Request) -> Response:
        """A sent image, to every user who may read its project, while its message is kept; an
        unsent one only to its uploader. Served so a browser never runs or guesses it."""
        s = guard(request, None)
        if isinstance(s, JSONResponse):
            return s
        a, project = attachment_target(attachment_id)
        denied = allowed(s, Action.BOARD_READ, project)
        if denied is not None:
            return denied
        visible = a is not None and (
            repo.message_exists(board.conn, a.message_id)
            if a.message_id is not None
            else a.uploaded_by == s.user.id
        )
        data = await asyncio.to_thread(attachments.read, board.locs, a) if a and visible else None
        if a is None or data is None:
            return error(404, "not_found")
        return Response(content=data, media_type=a.media_type, headers=ATTACHMENT_HEADERS)

    @app.delete("/api/v1/attachments/{attachment_id}")
    async def attachment_delete(attachment_id: str, request: Request) -> Response:
        """Its uploader removes an upload not sent yet; anything else is not found."""
        s = guard(request, None, write=True)
        if isinstance(s, JSONResponse):
            return s
        a, project = attachment_target(attachment_id)
        denied = allowed(s, Action.SESSION_TYPE, project)
        if denied is not None:
            return denied
        if a is None or not attachments.delete_upload(board.conn, board.locs, a, s.user.id):
            return error(404, "not_found")
        return Response(status_code=204)

    # --- files named in agent replies (004 US4; research P3, P5) ------------------------------

    def opens_locally(request: Request) -> bool:
        """P5.2: one predicate for /me and the open route."""
        peer = request.client.host if request.client else ""
        return board.service.board.open_locally and files.is_local(peer, board.trusted)

    def file_answer(response: Response) -> Response:
        response.headers.update(files.HEADERS)  # every answer, errors and partials too
        return response

    def file_target(cid: object) -> tuple[repo.Conversation | None, str | None]:
        c = repo.get_conversation(board.conn, cid) if isinstance(cid, str) and cid else None
        return c, (c.workspace if c is not None else None)

    async def open_named(c: repo.Conversation | None, path: object) -> files.Opened | None:
        root = files.conversation_root(c)
        if root is None or not isinstance(path, str) or not path:
            return None
        try:
            return await asyncio.to_thread(files.open_file, root, path)
        except files.NotFoundError:
            return None

    @app.get("/api/v1/files")
    async def file_get(request: Request) -> Response:
        """A file an agent named, inside its conversation's own folder, re-checked on every
        request: inline only for magic-byte media and plain text, else a download; one Range;
        a text preview as JSON. Every refusal is the same 404, which never echoes the path."""
        s = guard(request, None)
        if isinstance(s, JSONResponse):
            return file_answer(s)
        q = request.query_params
        c, project = file_target(q.get("conversation"))
        denied = allowed(s, Action.BOARD_READ, project)
        if denied is not None:
            return file_answer(denied)
        want_preview, download = q.get("preview") == "1", q.get("download") == "1"
        version = wb.parse_token(q["v"]) if "v" in q else None
        if (want_preview and download) or ("v" in q and version is None):
            return file_answer(error(400, "bad_request"))
        opened = await open_named(c, q.get("path"))
        if opened is None:
            return file_answer(error(404, "not_found"))
        # 007 W9.8: the version the board shows, checked on the very descriptor served.
        if version is not None and not wb.matches(opened.fd, version):
            opened.close()
            return file_answer(error(409, "stale_version"))
        if want_preview:
            if opened.kind != "text":
                opened.close()
                return file_answer(error(409, "not_previewable"))
            try:
                shown = await asyncio.to_thread(files.preview, opened)
            except files.NotFoundError:  # looks like credentials: the one refusal (SC-003)
                return file_answer(error(404, "not_found"))
            if shown is None:
                return file_answer(error(409, "not_previewable"))
            return file_answer(JSONResponse(shown))
        size = opened.size
        span = files.byte_range(request.headers.get("range"), size)
        if span == files.UNSATISFIABLE or isinstance(span, str):
            opened.close()
            r = error(416, "range_not_satisfiable")
            r.headers["Content-Range"] = f"bytes */{size}"
            return file_answer(r)
        inline = opened.media is not None and opened.kind in files.INLINE
        start, end = span if span is not None else (0, size - 1)
        length = max(0, end - start + 1)
        headers = {
            "Content-Disposition": files.disposition(inline and not download, opened.name),
            "Accept-Ranges": "bytes",
            "Content-Length": str(length),
        }
        if span is not None:
            headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        return file_answer(StreamingResponse(
            files.chunks(opened.fd, start, length),
            status_code=206 if span is not None else 200,
            media_type=opened.media if inline else "application/octet-stream",
            headers=headers,
        ))  # fmt: skip

    @app.post("/api/v1/files/open")
    async def file_open(request: Request) -> Response:
        """Open on this computer (P5.2, P5.3): only when the owner turned it on and the raw peer
        is loopback and no trusted proxy; only inline-safe kinds; macOS ``open`` with the
        validated real path as one argument, no shell. Rubban writes nothing (Principle II).
        ``{conversation, path, v?}``: with ``v`` (the version token GET /files takes), a file no
        longer that version is 409 ``stale_version`` and not opened; a bad token is 400."""
        s = guard(request, None, write=True)
        if isinstance(s, JSONResponse):
            return s
        body = await json_object(request)
        c, project = file_target(body.get("conversation") if body else None)
        denied = allowed(s, Action.SESSION_TYPE, project)
        if denied is not None:
            return denied
        if not opens_locally(request):
            return error(403, "not_local")
        if body is None:
            return error(400, "bad_request")
        raw_v = body.get("v")  # the version the board shows, as GET /files takes it (W9.8)
        version = wb.parse_token(raw_v) if isinstance(raw_v, str) else None
        if "v" in body and version is None:
            return error(400, "bad_request")
        opened = await open_named(c, body.get("path"))
        if opened is None:
            return error(404, "not_found")
        try:
            if version is not None and not wb.matches(opened.fd, version):
                return error(409, "stale_version")  # changed since it was shown: not opened
            if not files.openable(opened):  # an inline kind under a name of that kind (P5.3)
                return error(409, "not_openable")
            real = files.real_path(opened)
        finally:
            opened.close()
        if real is None:
            return error(404, "not_found")
        try:
            await asyncio.to_thread(files.launch, real)
        except OSError, files.subprocess.SubprocessError:
            return error(502, "open_failed")
        return JSONResponse({"outcome": "opened"}, status_code=202)

    # --- 007 US1: Files and notes (research W2, W3, W9.6 to W9.10) ---------------------------

    def workbench(
        s: auth.Session, conversation_id: str, action: Action, tool: str
    ) -> repo.Conversation | JSONResponse:
        """A workbench route's conversation, once ``action`` is authorised on its project and
        its ``tool`` is on there (``tool_on``); 404 ``not_found`` before anything else when the
        tool is off (SC-002)."""
        c = repo.get_conversation(board.conn, conversation_id)
        denied = allowed(s, action, c.workspace if c else None)
        if denied is not None:
            return denied
        if c is None or not tool_on(board.workspace(c.workspace), tool):
            return error(404, "not_found")
        return c

    def note_target(s: auth.Session, note_id: str) -> repo.FileNote | JSONResponse:
        note = repo.get_file_note(board.conn, note_id)
        c = workbench(s, note.conversation_id if note else "", Action.FILE_NOTE, "notes")
        if isinstance(c, JSONResponse):
            return c
        return note if note is not None else error(404, "not_found")

    def own_version(c: repo.Conversation, version_id: object) -> repo.FileVersion | None:
        v = repo.get_file_version(board.conn, version_id) if isinstance(version_id, str) else None
        return v if v is not None and v.conversation_id == c.id else None

    async def note_body(request: Request) -> dict[str, object] | JSONResponse:
        try:
            body = await capped_json(request, wb.NOTE_BODY_MAX)
        except BodyTooLargeError:
            return error(413, "note_too_long", max=wb.NOTE_MAX)
        return body if body is not None else error(400, "bad_request")

    async def still_present(c: repo.Conversation, v: repo.FileVersion) -> bool:
        seen = await asyncio.to_thread(wb.stat_files, files.conversation_root(c), [v.rel])
        now = seen.get(v.rel)
        return now is not None and (now.mtime_ns, now.size) == (v.mtime_ns, v.size)

    @app.get("/api/v1/conversations/{conversation_id}/files")
    async def workbench_files_list(conversation_id: str, request: Request) -> Response:
        """Every file the conversation's replies named, by path, with the versions seen,
        newest first; only the one the file matches now is ``present`` (W2, W9.7)."""
        s = guard(request, None)
        if isinstance(s, JSONResponse):
            return s
        c = workbench(s, conversation_id, Action.BOARD_READ, "files")
        if isinstance(c, JSONResponse):
            return c
        groups = wb.grouped(repo.file_versions(board.conn, c.id))
        listed = groups[: wb.MAX_LISTED]
        rels = [g[0].rel for g in listed]
        seen = await asyncio.to_thread(wb.stat_files, files.conversation_root(c), rels)
        out = wb.files_json(listed, seen, repo.file_marks(board.conn, c.id), s.user,
                            auth.display_names(board.conn))  # fmt: skip
        # ``at``: the service's time of this look, so the board says when it checked.
        return JSONResponse({"files": out, "more": len(groups) > len(listed),
                             "at": datetime.now(UTC).isoformat(timespec="seconds")})  # fmt: skip

    @app.get("/api/v1/conversations/{conversation_id}/notes")
    async def workbench_notes_list(conversation_id: str, request: Request) -> Response:
        s = guard(request, None)
        if isinstance(s, JSONResponse):
            return s
        c = workbench(s, conversation_id, Action.BOARD_READ, "notes")
        if isinstance(c, JSONResponse):
            return c
        q = request.query_params
        notes = repo.file_notes(board.conn, c.id, rel=q.get("rel") or None,
                                version_id=q.get("version") or None)  # fmt: skip
        names = auth.display_names(board.conn)
        return JSONResponse({"notes": [wb.note_json(n, s.user, names) for n in notes]})

    @app.post("/api/v1/conversations/{conversation_id}/notes")
    async def workbench_note_add(conversation_id: str, request: Request) -> Response:
        """Pin a note on a version the file still matches (W9.8): kept as typed, never sent
        until Send is pressed."""
        s = guard(request, None, write=True)
        if isinstance(s, JSONResponse):
            return s
        c = workbench(s, conversation_id, Action.FILE_NOTE, "notes")
        if isinstance(c, JSONResponse):
            return c
        body = await note_body(request)
        if isinstance(body, JSONResponse):
            return body
        text, kind, vid = body.get("text"), body.get("kind"), body.get("version_id")
        where = wb.position(body)
        # Types first: an unhashable value is never looked up in a set (400, never a 500).
        if (
            where is None
            or not isinstance(kind, str)
            or kind not in wb.NOTE_KINDS
            or not isinstance(vid, str)
        ):
            return error(400, "bad_request")
        if (problem := wb.note_problem(text)) is not None:
            return error(400, problem, max=wb.NOTE_MAX)
        assert isinstance(text, str) and isinstance(kind, str)
        v = own_version(c, vid)
        if v is None:
            return error(404, "not_found")
        if not await still_present(c, v):
            return error(409, "stale_version")
        try:
            note = repo.add_file_note(
                board.conn, version_id=v.id, kind=kind, x_pct=cast(float, where["x_pct"]),
                y_pct=cast(float, where["y_pct"]), t_ms=cast(int | None, where["t_ms"]),
                page=cast(int | None, where["page"]), text=text, author=s.user.id,
            )  # fmt: skip
        except repo.NoteError as exc:
            if exc.code == "not_found":
                return error(404, exc.code)
            return error(409, exc.code, max=repo.MAX_UNSENT)
        names = auth.display_names(board.conn)
        return JSONResponse({"note": wb.note_json(note, s.user, names)}, status_code=201)

    @app.patch("/api/v1/notes/{note_id}")
    async def workbench_note_edit(note_id: str, request: Request) -> Response:
        """Change an unsent note's text or place (its version stays)."""
        s = guard(request, None, write=True)
        if isinstance(s, JSONResponse):
            return s
        note = note_target(s, note_id)
        if isinstance(note, JSONResponse):
            return note
        body = await note_body(request)
        if isinstance(body, JSONResponse):
            return body
        where = wb.position(body, partial=True)
        change = dict(where or {})
        if "text" in body:
            if (problem := wb.note_problem(body["text"])) is not None:
                return error(400, problem, max=wb.NOTE_MAX)
            change["text"] = body["text"]
        if where is None or not change or not body.keys() <= {*change, "text"}:
            return error(400, "bad_request")
        try:
            note = repo.update_file_note(board.conn, note.id, **change)
        except repo.NoteError as exc:
            return error(404 if exc.code == "not_found" else 409, exc.code)
        names = auth.display_names(board.conn)
        return JSONResponse({"note": wb.note_json(note, s.user, names)})

    @app.delete("/api/v1/notes/{note_id}")
    async def workbench_note_delete(note_id: str, request: Request) -> Response:
        s = guard(request, None, write=True)
        if isinstance(s, JSONResponse):
            return s
        note = note_target(s, note_id)
        if isinstance(note, JSONResponse):
            return note
        try:
            repo.delete_file_note(board.conn, note.id)
        except repo.NoteError as exc:
            return error(404 if exc.code == "not_found" else 409, exc.code)
        return Response(status_code=204)

    sending: set[asyncio.Task[Response]] = set()  # notes deliveries under way (kept referenced)

    def finished_send(task: asyncio.Task[Response]) -> None:
        sending.discard(task)
        if not task.cancelled() and (exc := task.exception()) is not None:
            log.error("notes send failed", exc_info=exc)  # its request may have gone already

    @app.post("/api/v1/conversations/{conversation_id}/notes/send")
    async def workbench_notes_send(conversation_id: str, request: Request) -> Response:
        """Send a version's unsent notes as one message (W3, W9.9, W9.10), through the compose
        path (``send_message``): the lock, waiting and state guards and both mutexes apply,
        and a refusal types nothing. The notes are reserved first, so a second press finds
        none (409 ``no_notes``); given back on any refusal or failure; sent on delivery."""
        s = guard(request, None, write=True)
        if isinstance(s, JSONResponse):
            return s
        c = workbench(s, conversation_id, Action.SESSION_TYPE, "notes")
        if isinstance(c, JSONResponse):
            return c
        body = await note_body(request)
        if isinstance(body, JSONResponse):
            return body
        if not isinstance(body.get("version_id"), str):
            return error(400, "bad_request")
        v = own_version(c, body["version_id"])
        if v is None:
            return error(404, "not_found")
        live = conversation_launch(c.id)
        launch = live_launch(live) if isinstance(live, str) else None
        if launch is None:
            return live if isinstance(live, JSONResponse) else error(409, "not_running")
        notes = repo.reserve_file_notes(board.conn, c.id, v.id)
        if not notes:
            return error(409, "no_notes")
        ids = [n.id for n in notes]
        try:
            n, _of = wb.numbered(repo.file_versions(board.conn, c.id, v.rel))[v.id]
            text = wb.wire(v.rel, n, v.mtime_ns, notes)
            if len(text) > MAX_CHARS:
                repo.release_file_notes(board.conn, ids)
                fit = wb.fitting(v.rel, n, v.mtime_ns, notes, MAX_CHARS)
                return error(400, "notes_too_long", fit=fit, max=MAX_CHARS)
            kept = sent_record(s, launch, text, [])
        except BaseException:
            repo.release_file_notes(board.conn, ids)
            raise

        def record() -> str | None:
            mid = kept()
            repo.mark_file_notes_sent(board.conn, ids)  # with the message, all or nothing
            return mid

        async def deliver() -> Response:
            try:
                answer = await send_message(s, launch, text, [], record, conversation=c.id)
            except asyncio.CancelledError:
                # Only the service stopping cancels this task: whether the text was typed is
                # not known, so the notes stay reserved (the next start gives them back).
                raise
            except BaseException:
                repo.release_file_notes(board.conn, ids)
                raise
            if answer.status_code != 202:  # not delivered: confirmed, so given back
                repo.release_file_notes(board.conn, ids)
                return answer
            # The session has the text even if keeping it failed (``delivered`` logs that).
            repo.mark_file_notes_sent(board.conn, ids)
            log.info("notes sent: user %s, conversation %s: %d", s.user.id, c.id, len(ids))
            return JSONResponse({"outcome": "delivered", "sent": len(ids)}, status_code=202)

        # 007 review P2: a request that goes away (the browser closed) never cancels a delivery
        # under way. Typing and recording finish in a task of their own; the route waits for it.
        task = asyncio.create_task(deliver())
        sending.add(task)
        task.add_done_callback(finished_send)
        return await asyncio.shield(task)

    @app.put("/api/v1/conversations/{conversation_id}/marks")
    async def workbench_mark(conversation_id: str, request: Request) -> Response:
        """Approved, Needs changes, or none, on one version: recorded and shown, never sent."""
        s = guard(request, None, write=True)
        if isinstance(s, JSONResponse):
            return s
        c = workbench(s, conversation_id, Action.FILE_NOTE, "notes")
        if isinstance(c, JSONResponse):
            return c
        body = await note_body(request)
        if isinstance(body, JSONResponse):
            return body
        mark, vid = body.get("mark", ...), body.get("version_id")
        if not isinstance(vid, str) or not (
            mark is None or (isinstance(mark, str) and mark in wb.MARKS)
        ):
            return error(400, "bad_request")
        try:
            done = repo.set_mark(board.conn, c.id, vid, mark, s.user.id)
        except repo.NoteError:
            return error(404, "not_found")
        names = auth.display_names(board.conn)
        return JSONResponse({"mark": wb.mark_json(done, s.user, names)})

    # --- 007 US2 to US4: PRs & CI, Memory, Partner (research W4 to W6, W9.1 to W9.5) ---------

    def member_tool(
        project: str, member: str, tool: str
    ) -> tuple[cfg.Workspace, cfg.Member] | JSONResponse:
        """A member route's project and member, once its ``tool`` is on there; 404 otherwise,
        whatever exists (SC-002)."""
        ws = board.workspace(project) if project in board.projects() else None
        if ws is None or not tool_on(ws, tool):
            return error(404, "not_found")
        m = ws.member(member)
        return (ws, m) if m is not None else error(404, "not_found")

    prs_locks: defaultdict[tuple[str, str], asyncio.Lock] = defaultdict(asyncio.Lock)

    @app.get("/api/v1/projects/{project}/members/{member}/prs")
    async def member_prs(project: str, member: str, request: Request) -> Response:
        """The member's open PRs and their checks from the owner's own gh, at most once a
        minute per member; an outcome code when gh cannot say (W4, W9.5)."""
        s = guard(request, Action.BOARD_READ, target=project)
        if isinstance(s, JSONResponse):
            return s
        found = member_tool(project, member, "prs")
        if isinstance(found, JSONResponse):
            return found
        ws, m = found
        key = (ws.name, m.name)
        async with prs_locks[key]:  # one gh run per member at a time; the rest share it
            result = board.prs.cached(key)
            if result is None:
                result = await asyncio.to_thread(prs_mod.fetch, board.prs.gh, m.path)
                board.prs.keep(key, result)
        if not prs_locks[key].locked():
            prs_locks.pop(key, None)
        return JSONResponse(result, headers={"Cache-Control": "private, no-store"})

    def memory_others() -> tuple[list[Path], bool]:
        """Every other folder Claude Code may keep memory for (members of every project, their
        separate copies, the leads), and whether every project could be read: one that could
        not might hold a folder of the same name (W9.1 fails closed)."""
        folders: list[Path] = []
        complete = True
        for name in board.projects():
            w = board.workspace(name)
            if w is None:
                complete = False
                continue
            folders += [m.path for m in w.members]
            folders.append(board.locs.lead_dir(name))
        return folders, complete

    async def memory_target(project: str, member: str) -> tuple[cfg.Member, bool] | JSONResponse:
        found = member_tool(project, member, "memory")
        if isinstance(found, JSONResponse):
            return found
        m = found[1]
        copies = [argv_mod.copy_folder(Path(f), slug) for f, slug in repo.copy_folders(board.conn)]

        def unclear() -> bool:
            others, complete = memory_others()
            return not complete or memory_mod.ambiguous(m.path, [*others, *copies])

        return m, await asyncio.to_thread(unclear)

    @app.get("/api/v1/projects/{project}/members/{member}/memory")
    async def member_memory(project: str, member: str, request: Request) -> Response:
        """The member's instruction files and its folder's auto-memory, read-only (W5, W9.1)."""
        s = guard(request, Action.BOARD_READ, target=project)
        if isinstance(s, JSONResponse):
            return s
        found = await memory_target(project, member)
        if isinstance(found, JSONResponse):
            return found
        m, unclear = found
        listed = await asyncio.to_thread(
            memory_mod.listing, m.path, resumable.claude_home(), ambiguous=unclear
        )
        now = datetime.now(UTC)
        return JSONResponse({"files": [e.json(now) for e in listed], "memory_ambiguous": unclear,
                             "at": now.isoformat(timespec="seconds")},
                            headers={"Cache-Control": "private, no-store"})  # fmt: skip

    @app.get("/api/v1/projects/{project}/members/{member}/memory/{file_id}")
    async def member_memory_file(
        project: str, member: str, file_id: str, request: Request
    ) -> Response:
        """One listed file's first 256 KB as text (W5, W9.2); 404 for anything not listed."""
        s = guard(request, Action.BOARD_READ, target=project)
        if isinstance(s, JSONResponse):
            return s
        found = await memory_target(project, member)
        if isinstance(found, JSONResponse):
            return found
        m, unclear = found

        def read() -> dict[str, object] | None:
            fd = memory_mod.open_entry(m.path, resumable.claude_home(), file_id,
                                       ambiguous=unclear)  # fmt: skip
            return memory_mod.content(fd, memory_mod.entry_name(file_id))

        try:
            shown = await asyncio.to_thread(read)
        except memory_mod.NotFoundError:
            return error(404, "not_found")
        except memory_mod.CredentialsError as exc:  # Principle I: listed as refused, not served
            code = "too_large" if exc.code == memory_mod.TOO_LARGE else "looks_like_credentials"
            return error(409, code)
        if shown is None:
            return error(409, "not_text")
        return JSONResponse(shown, headers={"Cache-Control": "private, no-store"})

    @app.post("/api/v1/projects/{project}/members/{member}/partner")
    async def member_partner(project: str, member: str, request: Request) -> Response:
        """Open (or reuse) the member's partner shell: the owner's, with the partner tool and
        the web terminal both on (W6, W9.3, W9.4). The open is recorded."""
        s = guard(request, Action.PARTNER_SHELL, write=True, target=project)
        if isinstance(s, JSONResponse):
            return s
        # Under the project's partner lock, with the config read afresh inside it: a change
        # turning partner off either ends this shell after it is made or is seen here (P2).
        async with board.partner_locks[project]:
            found = member_tool(project, member, "partner")
            if isinstance(found, JSONResponse):
                return found
            ws, m = found
            if not board.service.terminal.enabled:
                return error(409, "terminal_off")

            def run() -> partner.Opened:
                conn = db.connect(board.locs.database)
                try:
                    return partner.open_shell(board.locs, conn, ws, m)
                finally:
                    conn.close()

            try:
                opened = await asyncio.to_thread(run)
            except partner.PartnerError as exc:
                return error(_REFUSAL_STATUS.get(exc.code, 409), exc.code)
            except lock.WorkspaceLockedError:
                return error(409, "launch_busy")
            except tmux.TmuxError:
                return error(503, "tmux_failed")
            repo.add_settings_change(board.conn, ws.name, "partner_opened", m.name, s.user.id)
        return JSONResponse({"card": opened.card, "reused": opened.reused}, status_code=201)

    async def end_partners(project: str) -> None:
        """The partner tool was turned off (W9.3): the project's partner shells end and their
        terminal sockets close (4403). One tmux could not end stays recorded, for reconcile."""
        for launch in repo.active_launches(board.conn, project):
            if launch.kind != partner.KIND:
                continue
            if board.terminal is not None:
                await board.terminal.close_launch(launch.id, WS_CLOSE_FORBIDDEN)
            try:
                await asyncio.to_thread(partner.kill, launch)
            except tmux.TmuxError:
                continue
            repo.end_launch(board.conn, launch.id)

    # --- the room: the lead's conversation (FR-083 to FR-087) --------------------------------

    @app.get("/api/v1/room")
    async def room(request: Request) -> Response:
        s = guard(request, Action.BOARD_READ)
        if isinstance(s, JSONResponse):
            return s
        ws = viewed(request)
        return JSONResponse({"messages": await room_json(board, ws.name, s.user) if ws else []})

    @app.post("/api/v1/room")
    async def room_send(request: Request) -> Response:
        s = guard(request, Action.SESSION_TYPE, write=True)
        if isinstance(s, JSONResponse):
            return s
        body = await json_object(request)
        if body is None:
            return error(400, "bad_request")
        ticket: repo.Ticket | None = None
        if body.get("ticket") is not None:  # 011: the open conversation's own lead thread
            tid = body.get("ticket")
            ticket = repo.get_ticket(board.conn, tid) if isinstance(tid, str) else None
            if ticket is None:
                return error(404, "not_found")
            ws = project_config(board, ticket.workspace)
            lead_thread = repo.latest_thread(board.conn, ticket.id, "")
            lead = conversation.live_launch(board.conn, lead_thread.id) if lead_thread else None
        else:
            ws = viewed(request)
            launches = repo.active_launches(board.conn, ws.name) if ws else []
            lead = next((lch for lch in launches if lch.kind == "lead_session"), None)
        if ws is None or lead is None:
            return error(409, "no_lead")
        ids = attachment_ids(body)
        if isinstance(ids, JSONResponse):
            return ids
        text, raw_mentions = message_text(body.get("text"), ids), body.get("mentions", [])
        if isinstance(text, JSONResponse):
            return text
        if not isinstance(raw_mentions, list):
            return error(400, "bad_request")
        allowed = {m.name for m in ws.members} | {ROOM_EVERYONE}
        mentions = tuple(dict.fromkeys(str(m) for m in cast(list[object], raw_mentions)))
        if not set(mentions) <= allowed or (ROOM_EVERYONE in mentions and len(mentions) > 1):
            return error(400, "bad_mention")
        command = compact_command(text, ids, more=bool(mentions))
        if command is not False:
            return command if isinstance(command, JSONResponse) else await compact_as(s, lead)
        addresses: dict[str, str] = {}
        if ticket is not None:
            # 011 FR-013: each member mentioned is in the conversation, running, before the
            # lead reads the message; a member that cannot be is refused and nothing is sent.
            joined = await bring_in(s, ticket, ws, [m for m in mentions if m != ROOM_EVERYONE])
            if isinstance(joined, JSONResponse):
                return joined
            addresses = joined
        # The text goes exactly as typed (FR-084); mentions are prefixed, never mixed in, each
        # with its address in this conversation (011) for the lead to send to.
        message = (
            "".join(f"@{m} ({addresses[m]}) " if m in addresses else f"@{m} " for m in mentions)
            + text
        )
        if len(message) > MAX_CHARS:
            return error(400, "text_too_long", max=MAX_CHARS)
        project = ws.name

        def record() -> str:
            mid = repo.add_room_message(
                board.conn, workspace=project, launch_id=lead.id, author="user",
                user_id=s.user.id, mentions=mentions, text=text, **history(board, project),
            )  # fmt: skip
            repo.title_from_first_message(  # FR-032 (the mentions are not part of the title)
                board.conn, repo.thread_conversation(board.conn, project, repo.ROOM, lead.id), text
            )
            return mid

        # Images go to the lead's current conversation, uploaded to the lead's card (006).
        return await send_message(s, lead, message, ids, record)

    async def bring_in(
        s: auth.Session, t: repo.Ticket, ws: cfg.Workspace, names: list[str]
    ) -> dict[str, str] | JSONResponse:
        """Each named member's address in ticket ``t``, started (or resumed) there first when
        its thread is not running (011 FR-013), as one action of the user's. A refusal (busy
        elsewhere, folder full) is returned for the board's choice; nothing is sent then."""
        out: dict[str, str] = {}
        for name in names:
            latest = repo.latest_thread(board.conn, t.id, name)
            launch = conversation.live_launch(board.conn, latest.id) if latest else None
            if launch is None:
                if not authorize(s.user, Action.CONVERSATION_START, ws.name):
                    return error(403, "forbidden")
                try:
                    started = await launch_action(
                        conversation.join, ws, ticket=t.id, member=name, user_id=s.user.id,
                        added_how="mention",
                    )  # fmt: skip
                except conversation.LaunchRefusedError as exc:
                    return refused(exc)
                launch = repo.get_launch(board.conn, started.launch_id)
                await seen_starting(started.conversation_id)
            if launch is not None and launch.session_name:
                out[name] = launch.session_name
        if names:
            await broadcast(board)
        return out

    async def seen_starting(conversation_id: str, timeout: float = 20.0) -> None:
        """Wait (bounded) until a just-started session has said it is up, so the lead's message
        to it does not arrive before it can be received. It is sent anyway after the bound."""
        loop = asyncio.get_running_loop()
        end = loop.time() + timeout
        while loop.time() < end and not observed_alive(board, conversation_id):
            await asyncio.sleep(0.25)

    # --- projects (002 US3, contracts/service-api.md "Projects and spaces") ---------------

    @app.get("/api/v1/projects")
    async def projects_list(request: Request) -> Response:
        s = guard(request, Action.BOARD_READ)
        if isinstance(s, JSONResponse):
            return s
        space = request.query_params.get("space") or None
        if space is not None and not any(x.name == space for x in board_spaces(board)):
            return error(404, "unknown_space", name=space)
        archived = request.query_params.get("archived") in ("1", "true")  # 012 FR-021
        return JSONResponse({"projects": project_summaries(board, s.user, space,
                                                           archived=archived)})  # fmt: skip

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
        return JSONResponse(
            spaces_mod.view(cast(list[spaces_mod.Space], found), board.active_projects())
        )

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
        space = spaces_mod.space_json(cast(spaces_mod.Space, made), board.active_projects())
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
        space = spaces_mod.space_json(cast(spaces_mod.Space, changed), board.active_projects())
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
        view = await space_call(lambda: spaces_mod.view(spaces_mod.load(board.locs),
                                                        board.active_projects()))  # fmt: skip
        return view if isinstance(view, JSONResponse) else JSONResponse(view)

    # --- 012 setup: scan folders, browsing, scans, readiness, new projects -----------------
    # Owner only (``Action.SETUP``), asked before anything is read, so a refusal names no folder
    # (FR-027). Folder work runs on a worker thread with its own connection (``manage``).

    def setup_user(request: Request) -> auth.Session | JSONResponse:
        return guard(request, Action.SETUP, write=request.method != "GET")

    def setup_error(exc: manage.ManageError) -> JSONResponse:
        """A refusal with its own code: the CLI's codes, validation rules included (FR-012)."""
        return error(exc.status, exc.code, **exc.params)

    async def setup_call(work: Callable[[], object]) -> object | JSONResponse:
        try:
            return await asyncio.to_thread(work)
        except manage.ManageError as exc:
            return setup_error(exc)

    def scan_folder_json(f: repo.ScanFolder) -> dict[str, object]:
        return {"path": f.path, "added_at": f.added_at, "source": f.source}

    @app.get("/api/v1/scan-folders")
    async def scan_folders_list(request: Request) -> Response:
        s = setup_user(request)
        if isinstance(s, JSONResponse):
            return s
        found = await setup_call(lambda: manage.scan_folders(board.locs))
        if isinstance(found, JSONResponse):
            return found
        return JSONResponse([scan_folder_json(f) for f in cast(list[repo.ScanFolder], found)])

    @app.post("/api/v1/scan-folders")
    async def scan_folder_add(request: Request) -> Response:
        s = setup_user(request)
        if isinstance(s, JSONResponse):
            return s
        body = await json_object(request)
        raw = body.get("path") if body else None
        if not isinstance(raw, str) or not raw:
            return error(400, "bad_request")
        done = await setup_call(lambda: manage.add_scan_folder(
            board.locs, Path(raw), source="board", user_id=s.user.id))  # fmt: skip
        if isinstance(done, JSONResponse):
            return done
        listed = [f for f in repo.scan_folders(board.conn) if f.path == done]
        shown = scan_folder_json(listed[0]) if listed else {"path": done}
        return JSONResponse(shown, status_code=201)

    @app.delete("/api/v1/scan-folders")
    async def scan_folder_remove(request: Request) -> Response:
        s = setup_user(request)
        if isinstance(s, JSONResponse):
            return s
        raw = request.query_params.get("path")
        if not raw:
            return error(400, "bad_request")
        done = await setup_call(lambda: manage.remove_scan_folder(
            board.locs, raw, source="board", user_id=s.user.id))  # fmt: skip
        return done if isinstance(done, JSONResponse) else Response(status_code=204)

    @app.get("/api/v1/folders/browse")
    async def folders_browse(request: Request) -> Response:
        s = setup_user(request)
        if isinstance(s, JSONResponse):
            return s
        raw = request.query_params.get("path")
        if not raw:
            return error(400, "bad_request")
        found = await setup_call(lambda: manage.browse(board.locs, raw))
        return found if isinstance(found, JSONResponse) else JSONResponse(found)

    @app.post("/api/v1/scan")
    async def folders_scan(request: Request) -> Response:
        s = setup_user(request)
        if isinstance(s, JSONResponse):
            return s
        body = await json_object(request)
        folder, folded = (body.get("folder"), body.get("show_folded", False)) if body else (
            None, False)  # fmt: skip
        if not isinstance(folder, str) or not folder or not isinstance(folded, bool):
            return error(400, "bad_request")
        found = await setup_call(lambda: manage.scan(board.locs, folder, show_folded=folded))
        return found if isinstance(found, JSONResponse) else JSONResponse(found)

    @app.get("/api/v1/inherited")
    async def folder_inherited(request: Request) -> Response:
        s = setup_user(request)
        if isinstance(s, JSONResponse):
            return s
        raw = request.query_params.get("folder")
        if not raw:
            return error(400, "bad_request")
        found = await setup_call(lambda: manage.inherited(board.locs, raw))
        return found if isinstance(found, JSONResponse) else JSONResponse(found)

    @app.get("/api/v1/readiness")
    async def readiness_check(request: Request) -> Response:
        """R8: every configured project's folders, or ``?project=``'s; a board-only start has
        none. The tool probes run on a worker thread (each bounded)."""
        s = setup_user(request)
        if isinstance(s, JSONResponse):
            return s
        from rubban.service import readiness  # here: readiness reaches the runner, which
        # imports this module

        wanted = request.query_params.get("project") or None
        if wanted is not None and wanted not in board.projects():
            return error(404, "not_found")
        names = [wanted] if wanted else board.projects()
        projects = [ws for ws in (board.workspace(n) for n in names) if ws is not None]
        report = await asyncio.to_thread(readiness.readiness, board.locs, board.service, projects)
        return JSONResponse(report)

    # --- 012 danger zone (contracts/api.md "Readiness and danger zone"; FR-031 to FR-034) ------
    # Owner only (``Action.SETUP``); the owner's password again (throttled as sign-in) and the
    # typed word of the page's locale. A wrong one deletes nothing.

    async def danger_checked(
        request: Request,
    ) -> tuple[auth.Session, dict[str, object]] | JSONResponse:
        s = setup_user(request)
        if isinstance(s, JSONResponse):
            return s
        body = await json_object(request)
        if body is None:
            return error(400, "bad_request")
        password, confirm, locale = body.get("password"), body.get("confirm"), body.get("locale")
        if not isinstance(password, str) or not isinstance(confirm, str) or (
                locale is not None and not isinstance(locale, str)):  # fmt: skip
            return error(400, "bad_request")
        keys = [f"user:{auth.normalise(s.user.username)}"]
        wait = auth.throttled_for(board.conn, keys)
        if wait:
            resp = error(429, "throttled", seconds=wait)
            resp.headers["Retry-After"] = str(wait)
            return resp
        user = await asyncio.to_thread(
            auth.METHODS["password"].authenticate,
            board.conn, {"username": s.user.username, "password": password},
        )  # fmt: skip
        if user is None or user.id != s.user.id:
            auth.record_failure(
                board.conn, keys,
                max_failures=board.service.auth.max_failures,
                backoff=board.service.auth.backoff_seconds,
            )  # fmt: skip
            return error(403, "bad_password")
        auth.clear_failures(board.conn, keys)
        codes = {loc["code"] for loc in active_locales()}
        chosen = locale if locale in codes else (
            s.user.locale if s.user.locale in codes else messages.SOURCE_LOCALE)  # fmt: skip
        word = messages.value_in(str(chosen), DANGER_CONFIRM_KEY)
        typed = unicodedata.normalize("NFC", confirm).strip()  # as the board does
        if not word or typed != unicodedata.normalize("NFC", word).strip():
            return error(400, "bad_confirm")
        return s, body

    def purge_alone() -> dict[str, int]:
        """The purge on its own connection, under the barrier like every write (R11)."""
        with manage.barrier(board.locs):
            conn = db.connect(board.locs.database)
            try:
                return reset_mod.purge(conn, board.locs).counts()
            finally:
                conn.close()

    @app.post("/api/v1/danger/purge-removed")
    async def danger_purge_removed(request: Request) -> Response:
        checked = await danger_checked(request)
        if isinstance(checked, JSONResponse):
            return checked
        deleted = await setup_call(purge_alone)
        if isinstance(deleted, JSONResponse):
            return deleted
        await broadcast(board)
        return JSONResponse({"deleted": deleted})

    @app.post("/api/v1/danger/reset")
    async def danger_reset(request: Request) -> Response:
        """R11 in this process: 202 once every session stopped and the deletion began (the
        sign-ins go with it, so the board then shows first start); 409 ``reset_blocked`` with
        the sessions that would not stop, nothing deleted; 503 ``resetting`` when one runs or
        work under way did not finish."""
        checked = await danger_checked(request)
        if isinstance(checked, JSONResponse):
            return checked
        s, _body = checked
        loop = asyncio.get_running_loop()
        deleting: asyncio.Future[None] = loop.create_future()

        def on_phase(phase: str) -> None:
            def tell() -> None:
                if phase == "deleting" and not deleting.done():
                    deleting.set_result(None)
                RESET_TASKS.add(asyncio.ensure_future(broadcast_summaries(board)))

            loop.call_soon_threadsafe(tell)

        def work() -> None:
            conn = db.connect(board.locs.database)
            try:
                reset_mod.run(conn, board.locs, by=s.user.id, origin="board", on_phase=on_phase)
            finally:
                conn.close()

        task = asyncio.ensure_future(asyncio.to_thread(work))
        await asyncio.wait({task, deleting}, return_when=asyncio.FIRST_COMPLETED)
        if task.done() and task.exception() is not None:
            exc = task.exception()
            await broadcast_summaries(board)
            if isinstance(exc, reset_mod.ResetBlockedError):
                return error(409, "reset_blocked", sessions=exc.sessions, unknown=exc.unknown)
            if isinstance(exc, reset_mod.ResetBusyError):
                return error(503, "resetting")
            raise cast(BaseException, exc)

        async def after() -> None:
            with contextlib.suppress(Exception):
                await task
            board.reset_note = None
            await close_sessions(board, set(board.live))  # every device is signed out
            await broadcast_summaries(board)

        RESET_TASKS.add(asyncio.ensure_future(after()))
        return JSONResponse({"phase": "deleting", "kept": list(reset_mod.KEPT)},
                            status_code=202)  # fmt: skip

    def new_project(body: dict[str, object]) -> tuple[dict[str, object], list[manage.Confirmed]]:
        """``POST /projects``'s body (contracts/api.md) as a project definition, and the
        overlaps it confirms. A prefix equal to the one derived from the name is not written,
        as ``rub init`` never writes it (SC-006). ValueError: not of the contract's shape."""
        name, lead, tickets = body.get("name"), body.get("lead", {}), body.get("tickets", {})
        prefix, members = body.get("prefix"), body.get("members", [])
        if (
            set(body) - {"name", "root", "prefix", "lead", "members", "tickets", "remote_control"}
            or not isinstance(name, str)
            or not isinstance(lead, dict)
            or not isinstance(tickets, dict)
            or not isinstance(members, list)
            or not all(isinstance(m, dict) for m in cast(list[object], members))
            or (prefix is not None and not isinstance(prefix, str))
            or ("remote_control" in body and not isinstance(body["remote_control"], bool))
        ):
            raise ValueError("bad_request")
        lead_data = dict(cast(dict[str, object], lead))
        given: object = lead_data.pop("overlap_confirmed", None) or []
        if not isinstance(given, list):
            raise ValueError("bad_request")
        confirmed: list[manage.Confirmed] = []
        for item in cast(list[object], given):
            fields = cast(dict[str, object], item) if isinstance(item, dict) else {}
            values = [fields.get(k) for k in ("subject", "subject_path", "project", "agent",
                                               "path")]  # fmt: skip
            if not all(isinstance(v, str) and v for v in values):
                raise ValueError("bad_request")
            confirmed.append(manage.Confirmed(*cast(list[str], values)))
        ticket_data = dict(cast(dict[str, object], tickets))
        if prefix and prefix.upper() != cfg.derive_prefix(name):
            ticket_data["prefix"] = prefix
        data: dict[str, object] = {
            "name": name, "root": body.get("root"), "lead": lead_data, "members": members,
            "tickets": ticket_data, "remote_control": body.get("remote_control", False),
        }  # fmt: skip
        return data, confirmed

    @app.post("/api/v1/projects")
    async def project_create(request: Request) -> Response:
        """FR-009, FR-012: a project file from the wizard's choices, written as ``rub init``
        writes it (SC-006); nothing under any folder."""
        s = setup_user(request)
        if isinstance(s, JSONResponse):
            return s
        body = await json_object(request)
        if body is None:
            return error(400, "bad_request")
        try:
            data, confirmed = new_project(body)
        except ValueError:
            return error(400, "bad_request")
        done = await setup_call(lambda: manage.create_project(
            board.locs, data, source="board", user_id=s.user.id, require_scan_folder=True,
            confirmed=confirmed))  # fmt: skip
        if isinstance(done, JSONResponse):
            return done
        made = cast(manage.Done, done)
        assert made.workspace is not None
        await broadcast_summaries(board)
        return JSONResponse({"project": made.workspace.name, "revision": made.revision,
                             "overlaps": made.overlaps}, status_code=201)  # fmt: skip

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
            "show_cost": ws.show_cost,  # 008: Claude Code's cost estimate on the board
            "tickets": ws.tickets.model_dump(),  # 011: lead_may_add_agents, folder_limit, prefix
            # What a project that follows the server gets (its own null)
            "server_lead_may_add_agents": board.service.tickets.lead_may_add_agents,
            "tools": ws.board.tools.model_dump(),  # 007: the workbench switches (W9.12)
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

        # A stop ends the partner shells too (W9.3): their open terminal sockets close (4403).
        partners = [] if start else [
            lch.id for lch in repo.active_launches(board.conn, ws.name) if lch.kind == partner.KIND
        ]  # fmt: skip
        try:
            result = await asyncio.to_thread(run)
        except lock.WorkspaceLockedError:
            return error(409, "project_busy")
        except conversation.LaunchRefusedError as exc:
            return refused(exc)
        except tmux.TmuxError:
            return error(503, "tmux_failed")
        if board.terminal is not None:
            for launch_id in partners:
                await board.terminal.close_launch(launch_id, WS_CLOSE_FORBIDDEN)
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
        project: str,
        change: Callable[[dict[str, object]], None],
        user_id: str | None = None,
        *,
        record: bool = False,
    ) -> cfg.Workspace | JSONResponse:
        """Read, change and save a project's definition through ``service.manage``, which reads
        it afresh under the project's locks: two changes never overwrite each other (Codex
        G006-3). ``record``: each changed setting is recorded, with who and from where."""
        try:
            done = manage.change_project(
                board.locs, project, change, source="board", user_id=user_id,
                record=None if record else (lambda _old, _new: ()),
            )  # fmt: skip
        except manage.ManageError as exc:
            return managed_error(exc)
        assert done.workspace is not None
        return done.workspace

    def managed_error(exc: manage.ManageError) -> JSONResponse:
        """A refusal of ``service.manage``: its code and parameters; a rule of the models is
        ``out_of_range``, as these routes have always answered."""
        if exc.validation:
            return error(400, "out_of_range")
        return error(exc.status, exc.code, **exc.params)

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
        known = {"history", "start_conversations", "remote_control", "show_cost", "tools",
                 "tickets"}  # fmt: skip
        if body is None or not (known & body.keys()):
            return error(400, "bad_request")
        history, tools, tickets_body = body.get("history"), body.get("tools"), body.get("tickets")
        if (
            not strict_bools(body, "start_conversations", "remote_control", "show_cost")
            or ("history" in body and not isinstance(history, dict))
            or ("tools" in body and not tool_switches(tools))
            or ("tickets" in body and not ticket_settings(tickets_body))
        ):
            return error(400, "bad_request")

        def change(data: dict[str, object]) -> None:
            if isinstance(history, dict):  # merged: an omitted limit keeps its value (G006-4)
                current = data["history"]
                assert isinstance(current, dict)
                data["history"] = current | history
            # The board section is merged (W9.12): a start_conversations edit keeps the tools,
            # and a tools edit keeps every switch it does not name.
            current_board = data["board"]
            assert isinstance(current_board, dict)
            board_cfg = cast(dict[str, object], current_board)
            if "start_conversations" in body:
                board_cfg = board_cfg | {"start_conversations": body["start_conversations"]}
            if isinstance(tools, dict):
                current_tools = board_cfg["tools"]
                assert isinstance(current_tools, dict)
                merged = cast(dict[str, object], current_tools) | cast(dict[str, object], tools)
                if merged["notes"] and not merged["files"]:  # notes are pinned on files
                    raise manage.ManageError("needs_files")
                board_cfg = board_cfg | {"tools": merged}
            data["board"] = board_cfg
            if "remote_control" in body:  # new sessions only; running ones keep theirs (D-27)
                data["remote_control"] = body["remote_control"]
            if "show_cost" in body:  # 008: what the board shows; nothing a session gets
                data["show_cost"] = body["show_cost"]
            if isinstance(tickets_body, dict):  # 011: merged, as the board section is
                current_tickets = data.get("tickets")
                base = cast(dict[str, object], current_tickets) if isinstance(
                    current_tickets, dict) else {}  # fmt: skip
                data["tickets"] = base | cast(dict[str, object], tickets_body)

        # The project's partner lock (P2): no partner open or partner terminal is half way
        # through while the switch changes and the shells it turned off end. Each change is
        # recorded with who, when and from where (research W1, 012 FR-028).
        async with board.partner_locks[project]:
            new = await asyncio.to_thread(mutate_config, project, change, s.user.id, record=True)
            if isinstance(new, JSONResponse):
                return new
            if not new.board.tools.on("partner"):
                await end_partners(project)  # off: no partner shell outlives its switch (W9.3)
        await broadcast(board)
        return JSONResponse({"history": new.history.model_dump(), "board": new.board.model_dump(),
                             "remote_control": new.remote_control,
                             "show_cost": new.show_cost,
                             "tools": new.board.tools.model_dump(),
                             "tickets": new.tickets.model_dump()})  # fmt: skip

    @app.get("/api/v1/projects/{project}/settings/history")
    async def project_settings_history(project: str, request: Request) -> Response:
        """The project's newest settings changes (research W1): the owner's, never tool-gated."""
        s = owned_project(request, project)
        if isinstance(s, JSONResponse):
            return s
        names = auth.display_names(board.conn)
        changes: list[dict[str, object]] = []
        for c in repo.settings_changes(board.conn, project):
            name, removed = names.get(c.user_id, (None, False)) if c.user_id else (None, False)
            changes.append({"key": c.key, "value": c.value, "user": name,
                            "user_removed": removed, "at": c.at})  # fmt: skip
        return JSONResponse({"changes": changes})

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

        def change(data: dict[str, object]) -> None:
            presets = cast(list[dict[str, object]], data.get("presets") or [])
            target = name if body is None else body.get("name")
            kept = [p for p in presets if p.get("name") != target]
            if body is None and len(kept) == len(presets):
                raise manage.ManageError("not_found")
            # Unknown fields (e.g. a permission mode) fail validation (Constitution IV).
            data["presets"] = kept if body is None else [*kept, body]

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
        try:  # the one writer (012): fresh read under the locks, recorded with who and where
            done = await asyncio.to_thread(
                manage.edit_member, board.locs, project, member, wanted, source="board",
                user_id=s.user.id,
            )  # fmt: skip
        except manage.ManageError as exc:
            return managed_error(exc)
        new = done.workspace
        assert new is not None
        changed = new.member(member)
        assert changed is not None
        return JSONResponse({
            "name": member, "brief": changed.brief, "worktrees": changed.worktrees,
            "remote_control": changed.remote_control,
            "remote_control_effective": new.remote_control_for(member)[0],
        })  # fmt: skip

    # --- 012 Agents page: agents, the lead, observations (contracts/api.md "Agents") -------
    # Reads are any signed-in user's (non-owners see the same view, with no actions, FR-027);
    # every change is the owner's (``Action.SETUP``), asked before anything is read, and goes
    # through ``service.manage`` on a worker thread (the one writer, plan design note 1).

    def agent_error(exc: manage.ManageError) -> JSONResponse:
        """A refusal with its own code; ``stale`` carries the project as it is now (FR-016)."""
        if exc.code == "stale" and exc.current is not None:
            return error(409, "stale", revision=exc.params.get("revision"),
                         **manage.settings_view(exc.current))  # fmt: skip
        return error(exc.status, exc.code, **exc.params)

    async def agent_call(work: Callable[[], object]) -> object | JSONResponse:
        try:
            return await asyncio.to_thread(work)
        except manage.ManageError as exc:
            return agent_error(exc)

    def project_owner(request: Request, project: str) -> auth.Session | JSONResponse:
        s = guard(request, Action.SETUP, write=request.method != "GET")
        if isinstance(s, JSONResponse):
            return s
        if not cfg.SLUG_RE.fullmatch(project) or project not in board.projects():
            return error(404, "not_found")
        return s

    def revision_in(body: dict[str, object]) -> str | None:
        rev = body.get("revision")
        if rev is not None and not isinstance(rev, str):
            raise ValueError("bad_request")
        return rev

    def confirmations(body: Mapping[str, object]) -> list[manage.Confirmed]:
        """``overlap_confirmed``: the items of ``409 overlap_unconfirmed`` sent back."""
        given: object = body.get("overlap_confirmed") or []
        if not isinstance(given, list):
            raise ValueError("bad_request")
        out: list[manage.Confirmed] = []
        for item in cast(list[object], given):
            fields = cast(dict[str, object], item) if isinstance(item, dict) else {}
            values = [fields.get(k) for k in ("subject", "subject_path", "project", "agent",
                                               "path")]  # fmt: skip
            if not all(isinstance(v, str) and v for v in values):
                raise ValueError("bad_request")
            out.append(manage.Confirmed(*cast(list[str], values)))
        return out

    def done_json(done: manage.Done, name: str | None = None) -> dict[str, object]:
        ws = done.workspace
        m = ws.member(name) if ws is not None and name else None
        out: dict[str, object] = {"revision": done.revision,
                                  "agent": manage.member_settings(m) if m else None}  # fmt: skip
        if done.live:
            out |= {"applies_to": "new_threads", "live": done.live}
        if done.undecided:
            out["undecided"] = done.undecided
        if done.deleted is not None:  # ``clear_records``: what the purge deleted (R10)
            out["deleted"] = done.deleted
        return out

    async def agents_body(request: Request) -> dict[str, object] | JSONResponse:
        body = await json_object(request)
        return error(400, "bad_request") if body is None else body

    @app.get("/api/v1/projects/{project}/agents")
    async def agents_list(project: str, request: Request) -> Response:
        s = guard(request, Action.BOARD_READ)
        if isinstance(s, JSONResponse):
            return s
        if not cfg.SLUG_RE.fullmatch(project) or project not in board.projects():
            return error(404, "not_found")
        found = await agent_call(lambda: manage.agents_view(board.locs, project))
        return found if isinstance(found, JSONResponse) else JSONResponse(found)

    @app.post("/api/v1/projects/{project}/agents")
    async def agent_add(project: str, request: Request) -> Response:
        s = project_owner(request, project)
        if isinstance(s, JSONResponse):
            return s
        body = await agents_body(request)
        if isinstance(body, JSONResponse):
            return body
        member = body.get("member")
        try:
            rev, confirmed = revision_in(body), confirmations(body)
        except ValueError:
            return error(400, "bad_request")
        if not isinstance(member, dict) or not isinstance(
                cast(dict[str, object], member).get("path"), str):  # fmt: skip
            return error(400, "bad_request")
        data = {k: v for k, v in cast(dict[str, object], member).items()
                if k not in ("id", "archived_at")}  # fmt: skip
        done = await agent_call(lambda: manage.add_member(
            board.locs, project, data, source="board", user_id=s.user.id, revision=rev,
            require_scan_folder=True, confirmed=confirmed))  # fmt: skip
        if isinstance(done, JSONResponse):
            return done
        await broadcast(board)
        return JSONResponse(done_json(cast(manage.Done, done), str(data.get("name"))),
                            status_code=201)  # fmt: skip

    @app.patch("/api/v1/projects/{project}/agents/{agent}")
    async def agent_edit(project: str, agent: str, request: Request) -> Response:
        """Settings apply to new threads; running ones keep theirs (``applies_to``, FR-014). A
        new ``name`` is a rename (FR-017), refused while the agent is live, and sent on its own:
        a changed name with other changes is ``bad_field`` (two writes could leave half done).
        Turning separate copies on needs ``confirm`` after the notice that Claude Code writes
        inside the member (Constitution II v1.5.0), as the member settings route does."""
        s = project_owner(request, project)
        if isinstance(s, JSONResponse):
            return s
        body = await agents_body(request)
        if isinstance(body, JSONResponse):
            return body
        changes = body.get("changes")
        try:
            rev = revision_in(body)
        except ValueError:
            return error(400, "bad_request")
        if not isinstance(changes, dict) or not changes:
            return error(400, "bad_request")
        fields = dict(cast(dict[str, object], changes))
        confirm = fields.pop("confirm", body.get("confirm", False))
        if not isinstance(confirm, bool):
            return error(400, "bad_request")
        new_name = fields.pop("name", None)
        if new_name is not None and not isinstance(new_name, str):
            return error(400, "bad_request")
        if fields.get("worktrees") is True and not confirm:
            return JSONResponse({"notice": "worktrees_write_inside_member"}, status_code=409)

        def run() -> tuple[manage.Done, str]:
            ws = board.workspace(project)
            if ws is None:
                raise manage.ManageError("not_found")
            name = manage.member_name(ws, agent)
            if name == manage.LEAD:
                raise manage.ManageError("unknown_member", name=agent)
            done: manage.Done | None = None
            revision = rev
            if new_name is not None and new_name != name and fields:
                raise manage.ManageError("bad_field", fields=["name"])  # refused before any write
            if new_name is not None and new_name != name:
                done = manage.rename_member(board.locs, project, name, new_name, source="board",
                                            user_id=s.user.id, revision=revision)  # fmt: skip
                name, revision = new_name, done.revision
            if fields:
                done = manage.edit_member(board.locs, project, name, fields, source="board",
                                          user_id=s.user.id, revision=revision)  # fmt: skip
            assert done is not None
            return done, name

        result = await agent_call(run)
        if isinstance(result, JSONResponse):
            return result
        done, name = cast(tuple[manage.Done, str], result)
        await broadcast(board)
        return JSONResponse(done_json(done, name))

    async def agent_change(
        request: Request, project: str, agent: str,
        work: Callable[[auth.Session, str, dict[str, object]], manage.Done],
    ) -> Response:  # fmt: skip
        s = project_owner(request, project)
        if isinstance(s, JSONResponse):
            return s
        body = await agents_body(request)
        if isinstance(body, JSONResponse):
            return body

        def run() -> tuple[manage.Done, str]:
            ws = board.workspace(project)
            if ws is None:
                raise manage.ManageError("not_found")
            name = manage.member_name(ws, agent)
            return work(s, name, body), name

        try:  # the body's shape, judged before any work (each ``work`` reads it again)
            revision_in(body)
            confirmations(body)
        except ValueError:
            return error(400, "bad_request")
        result = await agent_call(run)
        if isinstance(result, JSONResponse):
            return result
        done, name = cast(tuple[manage.Done, str], result)
        await broadcast(board)
        return JSONResponse(done_json(done, name))

    def _member_only(name: str, ref: str) -> None:
        if name == manage.LEAD:
            raise manage.ManageError("unknown_member", name=ref)

    @app.post("/api/v1/projects/{project}/agents/{agent}/archive")
    async def agent_archive(project: str, agent: str, request: Request) -> Response:
        def work(s: auth.Session, name: str, body: dict[str, object]) -> manage.Done:
            _member_only(name, agent)
            return manage.archive_member(board.locs, project, name, source="board",
                                         user_id=s.user.id, revision=revision_in(body))  # fmt: skip

        return await agent_change(request, project, agent, work)

    @app.post("/api/v1/projects/{project}/agents/{agent}/restore")
    async def agent_restore(project: str, agent: str, request: Request) -> Response:
        def work(s: auth.Session, name: str, body: dict[str, object]) -> manage.Done:
            _member_only(name, agent)
            return manage.restore_member(board.locs, project, name, source="board",
                                         user_id=s.user.id, revision=revision_in(body),
                                         confirmed=confirmations(body))  # fmt: skip

        return await agent_change(request, project, agent, work)

    @app.post("/api/v1/projects/{project}/agents/{agent}/relocate")
    async def agent_relocate(project: str, agent: str, request: Request) -> Response:
        def work(s: auth.Session, name: str, body: dict[str, object]) -> manage.Done:
            _member_only(name, agent)
            raw = body.get("path")
            if not isinstance(raw, str) or not raw:
                raise manage.ManageError("bad_request")
            return manage.relocate_member(
                board.locs, project, name, Path(raw), source="board", user_id=s.user.id,
                revision=revision_in(body), require_scan_folder=True,
                confirmed=confirmations(body))  # fmt: skip

        return await agent_change(request, project, agent, work)

    @app.post("/api/v1/projects/{project}/agents/{agent}/refresh")
    async def agent_refresh(project: str, agent: str, request: Request) -> Response:
        def work(s: auth.Session, name: str, body: dict[str, object]) -> manage.Done:
            del name  # refresh_member resolves ``lead`` and ids itself
            return manage.refresh_member(board.locs, project, agent, source="board",
                                         user_id=s.user.id, revision=revision_in(body))  # fmt: skip

        return await agent_change(request, project, agent, work)

    @app.delete("/api/v1/projects/{project}/agents/{agent}")
    async def agent_remove(project: str, agent: str, request: Request) -> Response:
        def work(s: auth.Session, name: str, body: dict[str, object]) -> manage.Done:
            _member_only(name, agent)
            clear = body.get("clear_records", False)
            if not isinstance(clear, bool):
                raise manage.ManageError("bad_request")
            return manage.remove_member(board.locs, project, name, source="board",
                                        user_id=s.user.id, revision=revision_in(body),
                                        clear_records=clear)  # fmt: skip

        return await agent_change(request, project, agent, work)

    @app.patch("/api/v1/projects/{project}/lead")
    async def lead_settings(project: str, request: Request) -> Response:
        """FR-019, FR-035: ``folder: null`` is Rubban's own folder; a chosen one inside a scan
        folder, overlaps with agents confirmed (``overlap_unconfirmed``, FR-037, FR-038)."""
        s = project_owner(request, project)
        if isinstance(s, JSONResponse):
            return s
        body = await agents_body(request)
        if isinstance(body, JSONResponse):
            return body
        allowed = {"revision", "enabled", "model", "folder", "inherit", "overlap_confirmed"}
        try:
            rev, confirmed = revision_in(body), confirmations(body)
        except ValueError:
            return error(400, "bad_request")
        folder, inherit, model = body.get("folder"), body.get("inherit"), body.get("model")
        if (
            set(body) - allowed
            or ("enabled" in body and not isinstance(body["enabled"], bool))
            or ("folder" in body and folder is not None and not isinstance(folder, str))
            or ("model" in body and model is not None and not isinstance(model, str))
            or ("inherit" in body and not (isinstance(inherit, list) and all(
                isinstance(p, str) for p in cast(list[object], inherit))))
        ):  # fmt: skip
            return error(400, "bad_request")
        kw: dict[str, Any] = {}
        if "enabled" in body:
            kw["enabled"] = body["enabled"]
        if "model" in body:
            kw["model"] = model
        if "folder" in body:
            kw["folder"] = Path(folder) if isinstance(folder, str) else None
        if "inherit" in body:
            kw["inherit"] = [Path(p) for p in cast(list[str], inherit)]
        done = await agent_call(lambda: manage.set_lead(
            board.locs, project, source="board", user_id=s.user.id, revision=rev,
            require_scan_folder=True, confirmed=confirmed, **kw))  # fmt: skip
        if isinstance(done, JSONResponse):
            return done
        made = cast(manage.Done, done)
        assert made.workspace is not None
        await broadcast(board)
        return JSONResponse({"revision": made.revision,
                             **manage.settings_view(made.workspace)})  # fmt: skip

    # --- 012 projects: archive, restore, remove (contracts/api.md "Projects", FR-021-FR-024) --

    async def project_lifecycle(
        request: Request, project: str, work: Callable[[auth.Session, dict[str, object]], object]
    ) -> Response:
        s = project_owner(request, project)
        if isinstance(s, JSONResponse):
            return s
        body = (await json_object(request)) or {}
        done = await agent_call(lambda: work(s, body))
        if isinstance(done, JSONResponse):
            return done
        await broadcast(board)
        out: dict[str, object] = {"project": project}
        if isinstance(done, manage.Done) and done.deleted is not None:
            out["deleted"] = done.deleted  # ``clear_records`` (R10)
        return JSONResponse(out)

    @app.post("/api/v1/projects/{project}/archive")
    async def project_archive(project: str, request: Request) -> Response:
        return await project_lifecycle(request, project, lambda s, _b: manage.archive_project(
            board.locs, project, source="board", user_id=s.user.id))  # fmt: skip

    @app.post("/api/v1/projects/{project}/restore")
    async def project_restore(project: str, request: Request) -> Response:
        return await project_lifecycle(request, project, lambda s, _b: manage.restore_project(
            board.locs, project, source="board", user_id=s.user.id))  # fmt: skip

    @app.delete("/api/v1/projects/{project}")
    async def project_remove(project: str, request: Request) -> Response:
        def work(s: auth.Session, body: dict[str, object]) -> object:
            clear = body.get("clear_records", False)
            if not isinstance(clear, bool):
                raise manage.ManageError("bad_request")
            return manage.remove_project(board.locs, project, source="board",
                                         user_id=s.user.id, clear_records=clear)  # fmt: skip

        return await project_lifecycle(request, project, work)

    @app.get("/api/v1/removed-projects")
    async def removed_projects(request: Request) -> Response:
        """Removed projects whose records are kept (FR-024), with when they expire; their
        conversations are listed by ``GET /projects/{p}/conversations?removed=1``."""
        s = setup_user(request)
        if isinstance(s, JSONResponse):
            return s
        return JSONResponse([removed_project_json(r)
                             for r in repo.removed_projects(board.conn)])  # fmt: skip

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

    # --- saved prompts (006 US1, contracts/service-api.md "Saved prompts") -----------------

    def prompt_project(project: str) -> cfg.Workspace | None:
        return project_config(board, project) if project in board.projects() else None

    def prompt_refused(exc: prompts_mod.PromptInvalidError) -> JSONResponse:
        limit = {"text_too_long": MAX_CHARS, "label_too_long": prompts_mod.LABEL_MAX}.get(exc.code)
        return error(400, exc.code) if limit is None else error(400, exc.code, max=limit)

    async def prompt_body(request: Request) -> dict[str, object] | JSONResponse:
        try:
            body = await capped_json(request, PROMPT_BODY_MAX)
        except BodyTooLargeError:
            return error(400, "text_too_long", max=MAX_CHARS)
        return error(400, "bad_request") if body is None else body

    @app.get("/api/v1/projects/{project}/prompts")
    async def prompts_list(project: str, request: Request) -> Response:
        s = guard(request, Action.BOARD_READ, target=project)
        if isinstance(s, JSONResponse):
            return s
        if prompt_project(project) is None:
            return error(404, "not_found")
        names = auth.display_names(board.conn)
        found = repo.list_prompts(board.conn, project)
        return JSONResponse({"prompts": [prompts_mod.prompt_json(p, names) for p in found]})

    @app.post("/api/v1/projects/{project}/prompts")
    async def prompt_create(project: str, request: Request) -> Response:
        """Saved, never sent: no prompt route reaches a session (FR-003)."""
        s = guard(request, Action.PROMPT_EDIT, write=True, target=project)
        if isinstance(s, JSONResponse):
            return s
        ws = prompt_project(project)
        if ws is None:
            return error(404, "not_found")
        body = await prompt_body(request)
        if isinstance(body, JSONResponse):
            return body
        try:
            new = prompts_mod.check_new(body, ws)
            made = repo.add_prompt(
                board.conn, workspace=project, scope=new.scope, member=new.member,
                label=new.label, text=new.text, user_id=s.user.id,
            )  # fmt: skip
        except prompts_mod.PromptInvalidError as exc:
            return prompt_refused(exc)
        except repo.PromptError as exc:
            return error(409, exc.code, max=repo.PROMPT_LIMIT)
        names = auth.display_names(board.conn)
        return JSONResponse(prompts_mod.prompt_json(made, names), status_code=201)

    @app.patch("/api/v1/projects/{project}/prompts/{prompt_id}")
    async def prompt_update(project: str, prompt_id: str, request: Request) -> Response:
        s = guard(request, Action.PROMPT_EDIT, write=True, target=project)
        if isinstance(s, JSONResponse):
            return s
        if (
            prompt_project(project) is None
            or repo.get_prompt(board.conn, project, prompt_id) is None
        ):
            return error(404, "not_found")
        body = await prompt_body(request)
        if isinstance(body, JSONResponse):
            return body
        try:
            label, text = prompts_mod.check_change(body)
        except prompts_mod.PromptInvalidError as exc:
            return prompt_refused(exc)
        changed = repo.update_prompt(
            board.conn, project, prompt_id, user_id=s.user.id, label=label, text=text
        )
        if changed is None:
            return error(404, "not_found")
        return JSONResponse(prompts_mod.prompt_json(changed, auth.display_names(board.conn)))

    @app.delete("/api/v1/projects/{project}/prompts/{prompt_id}")
    async def prompt_delete(project: str, prompt_id: str, request: Request) -> Response:
        s = guard(request, Action.PROMPT_EDIT, write=True, target=project)
        if isinstance(s, JSONResponse):
            return s
        if not repo.delete_prompt(board.conn, project, prompt_id):
            return error(404, "not_found")
        return Response(status_code=204)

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
        refs: dict[str, str | None] = {}
        hits: list[dict[str, object]] = []
        for h in page.hits:
            cid = h.conversation_id
            if cid and cid not in titles:
                conv_row = repo.get_conversation(board.conn, cid)
                titles[cid] = conv_row.title if conv_row else ""
                refs[cid] = thread_ref_of(conv_row)
            hits.append({
                "ref": refs.get(cid or ""),  # 011: its thread id, e.g. RB-1083-backend
                "kind": h.kind, "conversation": cid, "title": titles.get(cid or "", ""),
                "project": h.workspace, "member": h.member, "author": h.author,
                "created_at": h.created_at,
                "excerpt": {"text": h.snippet, "highlights": [list(x) for x in h.highlights]},
            })  # fmt: skip
        return JSONResponse(
            {"hits": hits, "next_cursor": page.next_cursor, "scope": "records_and_titles"}
        )

    def thread_ref_of(c: repo.Conversation | None) -> str | None:
        t = repo.get_ticket(board.conn, c.ticket_id) if c is not None and c.ticket_id else None
        ws = project_config(board, t.workspace) if t is not None else None
        if c is None or t is None or ws is None:
            return None
        return tickets_mod.thread_id(ws.ticket_prefix, t.number, c.thread_ref)

    # --- usage (008, contracts/service-api.md) ---------------------------------------------

    @app.get("/api/v1/usage/plan")
    async def usage_plan(request: Request) -> Response:
        s = guard(request, Action.BOARD_READ)
        if isinstance(s, JSONResponse):
            return s
        return JSONResponse(usage_mod.plan_json(board.conn))

    @app.get("/api/v1/usage")
    async def usage_report(request: Request) -> Response:
        q = request.query_params
        # One authorisation, on the project asked for (none: every project). The MVP policy reads
        # no target; per-project roles later narrow this in authorize alone.
        s = guard(request, Action.BOARD_READ, target=q.get("project") or None)
        if isinstance(s, JSONResponse):
            return s
        range_ = q.get("range") or "30d"
        if range_ not in usage_mod.RANGES:
            return error(400, "bad_request")
        names = board.projects()
        project = q.get("project") or None
        if project is not None and project not in names:
            return error(404, "not_found")
        space = q.get("space") or None
        if space is not None:
            found = next((x for x in board_spaces(board) if x.name == space), None)
            if found is None:
                return error(404, "unknown_space", name=space)
            names = [n for n in names if n in found.projects]
        if project is not None:
            names = [n for n in names if n == project]
        show_cost = {
            n: ws.show_cost for n in names if (ws := board.workspace(n)) is not None
        }  # fmt: skip
        scope = usage_mod.Scope(
            projects=names, show_cost=show_cost, member=q.get("member") or None,
            model=q.get("model") or None, q=q.get("q") or None,
        )  # fmt: skip

        def run() -> dict[str, object]:
            # The page sums every reading in scope: off the event loop, on its own connection.
            conn = db.connect(board.locs.database)
            try:
                return usage_mod.report(conn, scope, range_)
            finally:
                conn.close()

        return JSONResponse(await asyncio.to_thread(run))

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
        removed = await clear_record(conversation_id)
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
        events = repo.conversation_timeline(board.conn, conversation_id)
        names = auth.display_names(board.conn)
        for ev in events:
            if "user_id" in ev:  # 006: who locked or unlocked it, by display name
                name, removed = names.get(str(ev.pop("user_id")), (None, False))
                ev["user"], ev["user_removed"] = name, removed
        return JSONResponse({"events": events})

    # --- conversations (002 US1, contracts/service-api.md "Conversations") ---------------

    @app.get("/api/v1/projects/{project}/conversations")
    async def conversations_list(project: str, request: Request) -> Response:
        s = guard(request, Action.BOARD_READ)
        if isinstance(s, JSONResponse):
            return s
        ws = project_config(board, project)
        q = request.query_params
        removed = q.get("removed") in ("1", "true") and cfg.SLUG_RE.fullmatch(project) and (
            repo.removed_project(board.conn, project) is not None)  # fmt: skip
        if ws is None and not removed:  # 012 FR-024: a removed project's records stay readable
            return error(404, "not_found")
        try:
            limit = max(1, min(int(q.get("limit", repo.LIST_PAGE)), repo.LIST_PAGE))
        except ValueError:
            return error(400, "bad_request")
        states = [x for x in q.get("state", "").split(",") if x] or None
        outcome = q.get("outcome") or None  # 013: only threads of tickets that ended so
        if outcome is not None and outcome not in repo.OUTCOMES:
            return error(400, "bad_request")
        try:
            page = repo.list_conversations(
                board.conn, workspaces=[project], member=q.get("member") or None,
                lead_only=q.get("lead") in ("1", "true"), states=states,
                include_archived=q.get("archived") in ("1", "true") or "archived" in (states or []),
                cursor=q.get("cursor") or None, limit=limit, viewer_id=s.user.id,
                outcome=outcome,
            )  # fmt: skip
        except ValueError:
            return error(400, "bad_cursor")
        pins = repo.pinned_conversations(board.conn, s.user.id)
        names = auth.display_names(board.conn)
        items = [conversation_json(board, c, s.user, pins, ws, names) for c in page.items]
        return JSONResponse({"items": items, "next_cursor": page.next_cursor})

    @app.get("/api/v1/replies")
    async def recent_replies(request: Request) -> Response:
        """Overview's latest replies across the projects named by ``project``: the newest
        ``REPLIES_SHOWN``, each with its conversation, cut to a line's worth. One request however
        many projects, so a live refresh does not fan out. A name that is no project shows
        nothing."""
        s = guard(request, Action.BOARD_READ)
        if isinstance(s, JSONResponse):
            return s
        found: list[tuple[str, repo.RoomMessage, cfg.Workspace]] = []
        for project in list(dict.fromkeys(request.query_params.getlist("project")))[
            :REPLY_PROJECTS_MAX
        ]:
            # From a query, unlike a path segment, a name could hold a "/": only a project's name
            # ever becomes a file name.
            ws = project_config(board, project) if cfg.SLUG_RE.fullmatch(project) else None
            if ws is not None:
                max_age = history(board, project)["max_age_days"]
                found.extend(
                    (cid, m, ws)
                    for cid, m in repo.recent_replies(
                        board.conn, project, limit=REPLIES_SHOWN, max_age_days=max_age
                    )
                )
        found.sort(key=lambda f: f[1].created_at, reverse=True)
        pins = repo.pinned_conversations(board.conn, s.user.id)
        names = auth.display_names(board.conn)
        items: list[dict[str, object]] = []
        for cid, m, ws in found[:REPLIES_SHOWN]:
            c = repo.get_conversation(board.conn, cid)
            if c is not None:
                shown = conversation_json(board, c, s.user, pins, ws, names)
                text = tickets_mod.without_title_line(m.text)[:REPLY_CHARS]
                items.append({**shown, "reply": {"text": text, "at": m.created_at}})
        return JSONResponse({"items": items})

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
        found = await found_files(page.messages, files.conversation_root(c))
        wb.record_found(board.conn, c.id, found)  # 007 W9.7: served, so seen
        return JSONResponse({
            "conversation": conversation_json(
                board, c, s.user, pins, project_config(board, c.workspace), names
            ),
            "record": {
                "messages": messages_json(board, page.messages, s.user, names, found),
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
        "resetting": 503,  # 012 research R11: as every route during a reset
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
        if code in ("folder_held", "busy_elsewhere") and isinstance(raw.get("holders"), list):
            params["holders"] = [holder_json(str(h)) for h in cast(list[object], raw["holders"])]
        return params

    def holder_json(cid: str) -> dict[str, object]:
        """One conversation holding a folder or an agent (011): its ticket reference and title,
        so the board can name it in the switch / run alongside choice."""
        c = repo.get_conversation(board.conn, cid)
        t = repo.get_ticket(board.conn, c.ticket_id) if c and c.ticket_id else None
        ws = project_config(board, c.workspace) if c else None
        ref = tickets_mod.thread_id(ws.ticket_prefix, t.number, c.thread_ref) if (
            c and t and ws) else None  # fmt: skip
        return {"conversation": cid, "ref": ref, "title": c.title if c else None,
                "project": c.workspace if c else None}  # fmt: skip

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
        alongside = body.get("alongside", False)  # 011 FR-020: the user's choice for a busy agent
        switch = body.get("switch", False)
        if (
            not isinstance(alongside, bool)
            or not isinstance(switch, bool)
            or (alongside and switch)
        ):
            return error(400, "bad_request")
        if switch and not lead and isinstance(member, str):
            # Stop it where it runs (records kept), then start it here, all on the service.
            if not authorize(s.user, Action.CONVERSATION_STOP, ws.name):
                return error(403, "forbidden")
            await launch_action(switch_member, ws, member=member, keep_ticket=None,
                                user_id=s.user.id)  # fmt: skip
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
                    remote_control=remote, alongside=alongside,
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

    def switch_member(
        locs: paths.Locations, conn: sqlite3.Connection, ws: cfg.Workspace, *,
        member: str, keep_ticket: str | None, user_id: str, origin: str,
    ) -> conversation.Started:  # fmt: skip
        """``launch_action``'s shape for the switch's stops (no launch: an empty Started)."""
        conversation.switch_away(locs, conn, ws, member, keep_ticket, origin=origin,
                                 user_id=user_id)  # fmt: skip
        return conversation.Started("", "", "switched")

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
        alongside = (body or {}).get("alongside", False)  # 011 FR-020, the user's choice
        switch = (body or {}).get("switch", False)
        if (
            not isinstance(alongside, bool)
            or not isinstance(switch, bool)
            or (alongside and switch)
        ):
            return error(400, "bad_request")
        if alongside:
            extra["alongside"] = True
        if switch and _c.member is not None:
            # Resume keeps its ticket; a branch or a related conversation is a new one.
            if not authorize(s.user, Action.CONVERSATION_STOP, ws.name):
                return error(403, "forbidden")
            keep = _c.ticket_id if fn is conversation.resume else None
            await launch_action(switch_member, ws, member=_c.member, keep_ticket=keep,
                                user_id=s.user.id)  # fmt: skip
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

    # --- 006 US4: Restart (contracts/service-api.md "Restart", research R5) -------------------

    @app.post("/api/v1/conversations/{conversation_id}/restart")
    async def conversation_restart(conversation_id: str, request: Request) -> Response:
        return await restart_route(request, conversation_id=conversation_id)

    @app.post("/api/v1/cards/{card_id}/restart")
    async def card_restart(card_id: str, request: Request) -> Response:
        """A card resolves to the conversation its launch works in now."""
        return await restart_route(request, card_id=card_id)

    async def restart_route(
        request: Request, *, conversation_id: str | None = None, card_id: str | None = None
    ) -> Response:
        """Stop and resume, as one lifecycle action (conversation.restart), authorised once on
        the conversation's project. Not a typing action: the lock and the composer switch
        do not apply, and it never presses a key in the session. It holds the composer's
        mutexes of the launch running in it and of the conversation from its checks to the
        relaunch, so a lock or a typing action asked
        meanwhile waits for it: the lock is then the conversation's, and an action for the old
        launch is refused ``not_running``. Every refusal found before the stop is 409 with
        Resume's own code; nothing was stopped for any of them."""
        s = guard(request, None, write=True)
        if isinstance(s, JSONResponse):
            return s
        if card_id is not None:
            launch = live_launch(card_id)
            cid = repo.launch_conversation_of(board.conn, launch.id) if launch else None
        else:
            cid = conversation_id
        found = owned(cid) if cid is not None else None
        denied = allowed(s, Action.CONVERSATION_RESTART, found[1].name if found else None)
        if denied is not None:
            return denied
        if found is None:
            return error(404, "not_found")
        c, ws = found
        body = await json_object(request) if await request.body() else {}
        confirm = (body or {}).get("confirm_unknown", False)
        if body is None or not isinstance(confirm, bool):
            return error(400, "bad_request")

        def run() -> conversation.Started:
            conn = db.connect(board.locs.database)
            try:
                return conversation.restart(
                    board.locs, conn, ws, c.id, origin="board", user_id=s.user.id,
                    allow_unknown=confirm,
                )  # fmt: skip
            finally:
                conn.close()

        try:
            try:
                async with composer().holding(running_in(c.id)):  # always this conversation
                    started = await asyncio.to_thread(run)
            except UnsettledError as exc:  # it kept moving: as the lock says (launch_busy)
                raise conversation.LaunchRefusedError("launch_busy") from exc
        except conversation.LaunchRefusedError as exc:
            await broadcast(board)
            code = exc.code
            status = 404 if code == "not_found" else 409
            params = refusal_params(code, exc.params)  # restart_failed carries a ``code``
            return JSONResponse({"error": {"code": code, "params": params}}, status_code=status)
        log.info("restart: user %s, conversation %s: launch %s", s.user.id, c.id,
                 started.launch_id)  # fmt: skip
        await broadcast(board)
        await push_conversation(board, c.id)
        return JSONResponse({"outcome": "restarted", "card": started.launch_id}, status_code=202)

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

    @app.post("/api/v1/conversations/{conversation_id}/retry")
    async def conversation_retry(conversation_id: str, request: Request) -> Response:
        """Retry, addressed by conversation: it goes to that conversation's live launch."""
        s = guard(request, Action.SESSION_TYPE, write=True)
        if isinstance(s, JSONResponse):
            return s
        live = conversation_launch(conversation_id)
        if isinstance(live, JSONResponse):
            return live
        return await retry_as(s, live)

    @app.post("/api/v1/conversations/{conversation_id}/compact")
    async def conversation_compact(conversation_id: str, request: Request) -> Response:
        """Compact, addressed by conversation: it goes to that conversation's live launch."""
        s = guard(request, Action.SESSION_TYPE, write=True)
        if isinstance(s, JSONResponse):
            return s
        live = conversation_launch(conversation_id)
        if isinstance(live, JSONResponse):
            return live
        launch = live_launch(live)
        if launch is None:
            return error(409, "not_running")
        return await compact_as(s, launch)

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
        if ws is not None and thread not in thread_names(ws):  # an old link (012 FR-017)
            ids = {m.id: m.name for m in ws.members if m.id is not None}
            thread = repo.resolve_agent_name(board.conn, ws.name, thread, ids) or thread
        if ws is None or thread not in thread_names(ws):
            return error(404, "not_found")
        return JSONResponse({
            "messages": await room_json(board, ws.name, s.user, thread),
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
            await clear_record(cid)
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
            await clear_record(cid)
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
        if len(password) < auth.MIN_PASSWORD:
            return error(400, "password_too_short", min=auth.MIN_PASSWORD)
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
            ws.headers.get("origin"), origin, board.service.accepted_origins()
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
            for message in await live_snapshot(board, session.user, ws):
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
                    ticket = cast(dict[str, object], msg).get("ticket")  # 011: its roster
                    board.ticket_views[ws] = ticket if isinstance(ticket, str) and ticket else None
                    board.room_seen.pop(ws, None)
                    for message in await live_snapshot(board, session.user, ws):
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

    # --- 011: tickets ------------------------------------------------------------------------

    ticket_routes.mount(app, board)
    server_routes.mount(app, board)  # 015: Server settings
    updates_routes.mount(app, board)  # 017: app updates

    # --- terminal (off unless enabled) --------------------------------------------------------

    if board.terminal is not None:
        board.terminal.mount(app, board)
    if board.console is not None:
        board.console.mount(app, board)
    else:
        # 009 FR-003: the console's addresses answer the same whether it is on or off: signed out
        # 401, otherwise 404 (never 405 from the board's own GET), so nobody learns its switch.
        def console_off(request: Request) -> Response:
            s = guard(request, None, write=request.method != "GET")
            if isinstance(s, JSONResponse):
                return s
            authorize(s.user, Action.CONSOLE)  # asked once, as when on; 404 whatever it says
            return error(404, "not_found")

        app.add_api_route("/api/v1/console", console_off, methods=["GET", "POST", "DELETE"])

        @app.websocket("/console/ws")
        async def console_off_ws(ws: WebSocket) -> None:
            peer = ws.client.host if ws.client else ""
            headers = {k.lower(): v for k, v in ws.headers.items()}
            scheme = "https" if ws.url.scheme == "wss" else "http"
            origin = _origin(board, peer, scheme, ws.headers.get("host", ""), headers)
            if not proxyheaders.origin_allowed(
                ws.headers.get("origin"), origin, board.service.accepted_origins()
            ):
                await ws.close(code=WS_CLOSE_FORBIDDEN)  # first, as when on
                return
            session = auth.session_for(board.conn, ws.cookies.get(COOKIE))
            await ws.close(code=WS_CLOSE_SIGNED_OUT if session is None else WS_CLOSE_FORBIDDEN)

    # --- the board itself ---------------------------------------------------------------------

    @app.get("/{path:path}")
    async def spa(path: str) -> Response:
        if (
            path.startswith(("api/", "term/", "i18n/"))
            or path == "console"
            or path.startswith("console/")
        ):
            return error(404, "not_found")
        target = (STATIC / path).resolve()
        if path and target.is_file() and target.is_relative_to(STATIC.resolve()):
            return FileResponse(target)
        return board_index(headers={"Cache-Control": "no-cache"})

    # 015: the access gate, outermost, before any route or sign-in (research D7).
    app.add_middleware(access_mod.AccessGate, access=board.access)
    return app
