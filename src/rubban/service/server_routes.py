"""Server settings: listening, access and the record of recent peers (015 US3, US4;
contracts/api.md).

Owner only (``Action.SETUP``), and every change needs the owner's password again, as the danger
zone does (FR-035). Changes are written to ``rubban.toml`` (comments kept) and take effect at
once, except listening, which applies when the server restarts. Each change is recorded in the
owner-only service log: who and what, never the password.
"""

from __future__ import annotations

import asyncio
import json
import logging
import socket
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, cast

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

import rubban
from rubban import hostos
from rubban.config import models as cfg
from rubban.config import service_file
from rubban.service import access as access_mod
from rubban.service import auth
from rubban.service.authz import Action
from rubban.store import reset as reset_mod

if TYPE_CHECKING:
    from rubban.service.app import Board

log = logging.getLogger("rubban.service")
PEER_ACTIONS = ("trust", "untrust", "block", "unblock")


# When this process started (a restart in place, os.execv, imports this again): the board tells
# the new server from the old one by it, not by a timer.
STARTED_AT: float = time.time()


def version() -> str:
    return rubban.__version__


def bound(board: Board, key: str = "addresses") -> list[tuple[str, int]]:
    """What the running service listens on (``addresses``) or tried at its start and could not
    bind (``failed``), from its own record."""
    from rubban.service import runner  # avoid a cycle

    try:
        record = json.loads(runner.addresses_file(board.locs).read_text())
        return [(str(h), int(p)) for h, p in record.get(key, [])]
    except OSError, ValueError, TypeError:
        return []


def canonical_host(host: str) -> str:
    """One spelling per address: an IP in its canonical form, a name ("localhost") as the
    address it resolves to first, the way ``runner.board_sockets`` binds it."""
    ip = cfg.canonical_ip(host)
    if ip is not None:
        return str(ip)
    try:
        resolved = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)[0][4][0]
    except OSError:
        return host
    return str(cfg.canonical_ip(str(resolved)) or resolved)


def _hostport(host: str, port: int) -> str:
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"


def saved_hosts(listen: cfg.Listen) -> list[str]:
    """The addresses a saved ``listen`` will bind ("private" expanded as at a start)."""
    from rubban.service import runner

    return runner.listen_addresses(listen)


class LockedOut(Exception):
    """A change that would refuse the request that asks for it (409 would_lock_out)."""


def requester_peer(request: Request) -> str:
    """The TCP peer of this request (a proxy's address when it came through one)."""
    return request.client.host if request.client else ""


def requester(request: Request) -> str:
    """The TCP peer of this request, canonical (what the access gate decides on)."""
    peer = request.client.host if request.client else ""
    return str(cfg.canonical_ip(peer) or peer)


def live_view(board: Board, request: Request) -> tuple[list[dict[str, object]], dict[str, object]]:
    """The peer rows and the requester's own row, built on the event loop: the gate changes the
    peer record there, so it is never iterated from a worker thread."""
    assert board.access is not None
    peer = request.client.host if request.client else ""
    you: dict[str, object] = {
        "peer": requester(request),
        "via_proxy": board.access.is_trusted(peer),
        "local": board.access.is_local(peer),
    }
    return board.access.view(), you


def state(
    board: Board, peers: list[dict[str, object]], you: dict[str, object]
) -> dict[str, object]:
    """The GET body. Blocking (reads files, may list interfaces): run it in a worker thread,
    with ``peers`` and ``you`` from ``live_view``. Raises ConfigError when the file is invalid."""
    svc = board.service
    saved = cfg.load_service(board.locs.service_config)  # what the next start will use
    now = bound(board)
    wanted = {(canonical_host(h), saved.listen.port) for h in saved_hosts(saved.listen)}
    # What this start tried, bound or not: a saved address that could not bind is not a reason
    # to restart again, and one spelled differently is the same address (Principle V).
    tried = {(canonical_host(h), p) for h, p in (*now, *bound(board, "failed"))}
    candidates = [
        {"interface": i, "address": a}
        for i, a in hostos.interface_addresses()
        if cfg.private_address(a)
    ]
    host = saved.listen.host
    saved_host = host if isinstance(host, str) else list(host)
    return {
        "version": version(),
        "started_at": STARTED_AT,
        "peer_limit": access_mod.MAX_PEERS,
        "listen": {
            "now": [_hostport(h, p) for h, p in now],
            "saved": {"host": saved_host, "port": saved.listen.port},
            # What this server's start tried and could not bind (Principle V: recorded, never
            # inferred from a saved change it has not tried yet).
            "missing": sorted(_hostport(h, p) for h, p in bound(board, "failed")),
            "restart_needed": bool(now) and tried != wanted,
            "candidates": candidates,
        },
        "access": {
            "mode": svc.access.mode,
            "public_url": svc.access.public_url,
            "require_https": svc.access.require_https,
        },
        "trusted_proxies": list(svc.trusted_proxies),
        "blocked": list(svc.access.blocked),
        "tickets": {"lead_may_add_agents": svc.tickets.lead_may_add_agents},
        "you": you,
        "peers": peers,
    }


def apply(board: Board, service: cfg.Service) -> None:
    """Saved settings take effect now: trust, origins, access and the projects' default for
    "Lead may add agents" (never listening, which is what this process bound), then open
    WebSockets the new settings refuse are closed."""
    board.service = board.service.model_copy(update={
        "trusted_proxies": service.trusted_proxies,
        "allowed_origins": service.allowed_origins,
        "access": service.access,
        "tickets": service.tickets,  # the projects' default for "Lead may add agents"
    })  # fmt: skip
    if board.access is not None:
        board.access.recheck()


async def would_lock_out(request: Request, listen: cfg.Listen) -> bool:
    """015 FR-033 (research D14 7): would the requester's own way in stop working? Its
    connection reached ``scope["server"]``; through a trusted proxy, any change of that address
    or of the port also breaks the proxy's upstream."""
    server = request.scope.get("server") or ("", 0)
    reached = (str(cfg.canonical_ip(str(server[0])) or server[0]), int(server[1] or 0))
    hosts = await asyncio.to_thread(saved_hosts, listen)  # "private" lists interfaces
    new_hosts = await asyncio.to_thread(lambda: {canonical_host(h) for h in hosts})
    return reached[0] not in new_hosts or reached[1] != listen.port


def mount(app: FastAPI, board: Board) -> None:
    from rubban.service import app as app_mod  # its guard pieces; avoid a cycle
    from rubban.service.app import COOKIE, CSRF_HEADER, error, json_object

    def owner(request: Request, *, write: bool) -> auth.Session | JSONResponse:
        s = auth.session_for(board.conn, request.cookies.get(COOKIE))
        if s is None:
            return error(401, "signed_out")
        if write and not auth.csrf_ok(s, request.headers.get(CSRF_HEADER)):
            return error(403, "csrf")
        if not app_mod.authorize(s.user, Action.SETUP):
            return error(403, "forbidden")
        if write and reset_mod.in_progress(board.locs):
            return error(503, "resetting")  # 012 R11: no change while a reset runs
        return s

    def config_invalid(exc: cfg.ConfigError) -> JSONResponse:
        """``error``'s shape; its own ``code`` argument is the error's, so params are built here.
        Repaired by ``rub server reset-network`` or by editing the file."""
        return JSONResponse({"error": {"code": "config_invalid", "params": {"code": exc.code}}},
                            status_code=409)  # fmt: skip

    async def reply(request: Request) -> JSONResponse:
        assert board.access is not None
        await board.access.refresh_own()  # "local" shown as the gate would decide it (V)
        peers, you = live_view(board, request)
        try:
            return JSONResponse(await asyncio.to_thread(state, board, peers, you))
        except cfg.ConfigError as exc:
            return config_invalid(exc)

    async def checked(request: Request) -> tuple[auth.Session, dict[str, object]] | JSONResponse:
        """Owner, CSRF, a JSON body, the owner's password (throttled as sign-in) and a
        readable ``rubban.toml``."""
        s = owner(request, write=True)
        if isinstance(s, JSONResponse):
            return s
        body = await json_object(request)
        password = body.get("password") if body is not None else None
        if body is None or not isinstance(password, str):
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
            auth.record_failure(board.conn, keys, max_failures=board.service.auth.max_failures,
                                backoff=board.service.auth.backoff_seconds)  # fmt: skip
            return error(403, "bad_password")
        auth.clear_failures(board.conn, keys)
        try:
            await asyncio.to_thread(cfg.load_service, board.locs.service_config)
        except cfg.ConfigError as exc:
            return config_invalid(exc)
        return s, body

    saving = asyncio.Lock()  # write and apply as one step: two saves never apply out of order

    async def save(
        s: auth.Session,
        what: str,
        change: Callable[[service_file.Document], object],
        request: Request | None = None,
        confirm: bool = False,
    ) -> JSONResponse | None:
        """Write and apply ``change``. With ``request`` and no ``confirm``: refused with
        ``409 would_lock_out`` when the settings it would leave (proxied only, HTTPS required,
        the public address, the trusted proxies) would refuse that very request — checked
        against the result itself, inside the lock, so two changes cannot each pass alone."""
        assert board.access is not None
        access = board.access
        # "This computer" from a current listing, for the lock-out check and for recheck().
        await access.refresh_own()
        accept: Callable[[cfg.Service], None] | None = None
        if request is not None and not confirm:
            peer, headers = requester_peer(request), access_mod.request_headers(request)

            def refuses(new: cfg.Service) -> None:
                if access.would_refuse(peer, headers, new.access, new.trusted_proxies):
                    raise LockedOut

            accept = refuses

        async with saving:
            try:
                service = await asyncio.to_thread(
                    service_file.update, board.locs.service_config, change, accept
                )
            except LockedOut:
                return error(409, "would_lock_out")  # its own next request would be refused
            except cfg.ConfigError as exc:
                return error(400, exc.code)
            apply(board, service)
            # Another writer (the CLI) may have saved after this write and been applied
            # already: the serve loop re-reads the file at its next tick, so the newest saved
            # settings are the ones in force, whatever order the two applied in.
            board.settings_seen = None
        log.info("server settings: %s by %s", what, s.user.username)
        return None

    @app.get("/api/v1/server")
    async def server_get(request: Request) -> JSONResponse:
        s = owner(request, write=False)
        if isinstance(s, JSONResponse):
            return s
        return await reply(request)

    @app.put("/api/v1/server/access")
    async def server_access(request: Request) -> JSONResponse:
        got = await checked(request)
        if isinstance(got, JSONResponse):
            return got
        s, body = got
        values: dict[str, object] = {}
        for key, kind in (("mode", str), ("public_url", str), ("require_https", bool)):
            if key in body:
                if not isinstance(body[key], kind):
                    return error(400, "bad_request")
                values[key] = body[key]
        if "mode" in values and values["mode"] not in (cfg.ACCESS_ANY, cfg.ACCESS_PROXY_ONLY):
            return error(400, "bad_request")
        # FR-028 "what": the new values (none is a secret; the password is never among them).
        what = " ".join(f"{k}={values[k]!r}" for k in sorted(values))
        failed = await save(s, f"access {what}",
                            lambda doc: service_file.set_access(doc, **values),
                            request, body.get("confirm") is True)  # fmt: skip
        return failed or await reply(request)

    @app.post("/api/v1/server/peers")
    async def server_peers(request: Request) -> JSONResponse:
        got = await checked(request)
        if isinstance(got, JSONResponse):
            return got
        s, body = got
        action, raw = body.get("action"), body.get("peer")
        assert board.access is not None
        if action in ("untrust", "unblock") and isinstance(raw, str):
            # Removed as the file says, read inside the save's lock: the entry as written, any
            # spelling of the same address, and for untrust every saved range that trusts it
            # (the peer row shows it trusted). Nothing saved matching is a 400.
            key, section = ("trusted_proxies", None) if action == "untrust" \
                else ("blocked", "access")  # fmt: skip
            matches = service_file.removal_matches(raw, ranges=action == "untrust")
            failed = await save(s, f"{action} {raw}", lambda doc: service_file.remove_matching(
                doc, key, matches, section=section),
                request, body.get("confirm") is True)  # fmt: skip
            return failed or await reply(request)
        ip = cfg.canonical_ip(raw) if isinstance(raw, str) else None
        if action not in PEER_ACTIONS or ip is None:
            return error(400, "bad_request")
        peer = str(ip)
        if action == "trust" and peer not in board.access.peers and body.get("typed") is not True:
            return error(400, "unknown_peer")  # only an address that connected, or one typed
        if action == "block" and peer == requester(request):
            return error(400, "cannot_block_self")
        key, section = ("trusted_proxies", None) if action in ("trust", "untrust") \
            else ("blocked", "access")  # fmt: skip
        add = action in ("trust", "block")
        # Trusting the address this request comes from makes the gate check it as a proxy's
        # (HTTPS required, the public address): save() refuses one that would cut it off.
        # Block is not checked here: blocking oneself is refused above, and blocking the proxy
        # this page comes through is what the page's own warning has the owner confirm.
        guarded = request if action == "trust" else None
        failed = await save(s, f"{action} {peer}", lambda doc: service_file.edit_list(
            doc, key, peer, add=add, section=section),
            guarded, body.get("confirm") is True)  # fmt: skip
        return failed or await reply(request)

    @app.put("/api/v1/server/listen")
    async def server_listen(request: Request) -> JSONResponse:
        got = await checked(request)
        if isinstance(got, JSONResponse):
            return got
        s, body = got
        raw, port = body.get("host"), body.get("port")
        host: str | list[str]
        if isinstance(raw, list):
            host = [str(h) for h in cast(list[object], raw)]
        elif isinstance(raw, str):
            host = raw
        else:
            return error(400, "bad_request")
        if not isinstance(port, int) or isinstance(port, bool):
            return error(400, "bad_request")
        if not 1 <= port <= 65535:
            return error(400, "bad_port")
        try:
            listen = cfg.validate_service({"listen": {"host": host, "port": port}}).listen
        except cfg.ConfigError as exc:
            return error(400, exc.code)
        if body.get("confirm") is not True and await would_lock_out(request, listen):
            return error(409, "would_lock_out")
        failed = await save(s, f"listen {host} port {port}",
                            lambda doc: service_file.set_listen(doc, host, port))  # fmt: skip
        return failed or await reply(request)

    @app.put("/api/v1/server/tickets")
    async def server_tickets(request: Request) -> JSONResponse:
        """The default for projects that do not set their own: whether the lead may bring
        agents in without asking. Applies at once; it only starts agents."""
        got = await checked(request)
        if isinstance(got, JSONResponse):
            return got
        s, body = got
        value = body.get("lead_may_add_agents")
        if not isinstance(value, bool):
            return error(400, "bad_request")
        failed = await save(s, f"tickets lead_may_add_agents={value!r}",
                            lambda doc: service_file.set_tickets(doc, value))  # fmt: skip
        return failed or await reply(request)

    @app.post("/api/v1/server/restart")
    async def server_restart(request: Request) -> JSONResponse:
        got = await checked(request)
        if isinstance(got, JSONResponse):
            return got
        s, _body = got
        if board.restart is None:
            return error(409, "cannot_restart")
        log.info("server settings: restart by %s", s.user.username)
        asyncio.get_running_loop().call_later(0.2, board.restart)  # after this reply is sent
        return JSONResponse({"restarting": True}, status_code=202)
