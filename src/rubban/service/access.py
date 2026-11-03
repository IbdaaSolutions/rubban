"""Who may connect: the access gate in front of every route, and the record of recent peers
(015 US3, research D7, D14).

The gate runs before routing, cookies and sign-in, for page requests and WebSocket upgrades
alike, and decides from the TCP peer and the service's ``[access]`` settings only:

1. a blocked peer is refused (``blocked``);
2. with access "proxy_only", a peer that is neither a trusted proxy nor this computer is
   refused (``direct_refused``);
3. a trusted proxy's proxied request must say ``https`` when HTTPS is required (``not_https``)
   and forward exactly the public address's host when one is set (``wrong_host``). The host is
   the forwarded claim (``X-Forwarded-Host``, ``Forwarded: host=``) or, when a proxied request
   carries none, its ``Host`` header, which the proxy sets (Nginx Proxy Manager and nginx's
   usual ``proxy_set_header Host $host`` send no forwarded host). ``proxyheaders.resolve``
   reads it the same way. A peer that is not a trusted proxy never gets this far.

A refusal is a bare 403 (a WebSocket is closed before it is accepted) that says nothing about
the board. Being let through never replaces sign-in (Constitution VIII). Open WebSockets are
re-checked whenever the settings change, and closed when the new settings refuse them.

The peer record lives in memory only, at most ``MAX_PEERS`` peers, and keeps no path, query,
cookie, credential, body or user: only the peer, counts, times and the three forwarded claims.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable, MutableMapping
from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING, Any, Final

from rubban import hostos
from rubban.config import models as cfg
from rubban.service import proxyheaders

if TYPE_CHECKING:
    from rubban.service.app import Board

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

log = logging.getLogger("rubban.service")

MAX_PEERS: Final = 100
OWN_ADDRESSES_EVERY: Final = 60.0
WS_POLICY_CLOSE: Final = 1008
SERVED: Final = "served"


@dataclass
class Peer:
    peer: str
    requests: int = 0
    refused: int = 0
    first_seen: float = 0.0
    last_seen: float = 0.0
    forwarded: bool = False
    claimed_host: str | None = None
    claimed_proto: str | None = None
    claimed_for: str | None = None
    outcome: str = SERVED


@dataclass(frozen=True)
class Claims:
    """What a request's forwarded headers say (only meaningful from a trusted proxy)."""

    forwarded: bool
    host: str | None
    proto: str | None
    client: str | None


def claims(headers: dict[str, str]) -> Claims:
    """``X-Forwarded-*`` first (what the documented proxies set), else the right-most element
    of ``Forwarded``, as ``proxyheaders.resolve`` reads them; a proxied request without a
    forwarded host claims the ``Host`` its proxy set."""
    xf = {k: headers[k] for k in ("x-forwarded-for", "x-forwarded-proto", "x-forwarded-host")
          if k in headers}  # fmt: skip

    def last(v: str | None) -> str | None:
        part = v.split(",")[-1].strip() if v else ""
        return part or None

    host = headers.get("host") or None
    if xf:
        return Claims(True, last(xf.get("x-forwarded-host")) or host,
                      last(xf.get("x-forwarded-proto")),
                      last(xf.get("x-forwarded-for")))  # fmt: skip
    if "forwarded" in headers:
        elements = proxyheaders.forwarded_elements(headers["forwarded"])
        el = elements[-1] if elements else {}
        return Claims(True, el.get("host") or host, el.get("proto") or None,
                      el.get("for") or None)  # fmt: skip
    # Not proxied, but a trusted proxy may still send only Host (no forwarding headers at all):
    # the host check reads it from there too.
    return Claims(False, host, None, None)


def _same_host(claimed: str, public: str) -> bool:
    """``board.example.net`` and ``board.example.net:443`` are the same https host."""

    def norm(h: str) -> str:
        h = h.strip().lower()
        return h[: -len(":443")] if h.endswith(":443") else h

    return norm(claimed) == norm(public)


@dataclass(eq=False)  # hashed by identity: one per open WebSocket
class _Live:
    peer: str
    claims: Claims  # only what the gate re-checks: no cookie is kept for the socket's life
    killed: asyncio.Event = field(default_factory=asyncio.Event)


class Access:
    """The gate's state for one service: the peer record, this computer's addresses and the
    open WebSockets. Reads the settings from ``board.service`` on every decision, so a reload
    applies at once.

    Deciding never lists interfaces (a subprocess): it reads this computer's addresses as last
    listed by ``refresh_own``, which the gate awaits before a decision that needs them and
    which lists them off the event loop at most every ``OWN_ADDRESSES_EVERY`` seconds.
    Loopback is always local, also before the first listing."""

    def __init__(self, board: Board) -> None:
        self.board = board
        self.peers: OrderedDict[str, Peer] = OrderedDict()
        self.live: set[_Live] = set()
        self._own: tuple[float, frozenset[str]] = (float("-inf"), frozenset())
        self._primed = False

    # --- what this computer is ----------------------------------------------------------------

    def own_addresses(self) -> frozenset[str]:
        """This computer's addresses as last listed (never lists them itself)."""
        return self._own[1]

    async def refresh_own(self) -> None:
        """List this computer's addresses in a worker thread when the last listing is older
        than ``OWN_ADDRESSES_EVERY``. The first listing is awaited; later ones are claimed
        first, so concurrent requests start one listing and decide on the previous set."""
        at, found = self._own
        if time.monotonic() - at <= OWN_ADDRESSES_EVERY:
            return
        if self._primed:
            self._own = (time.monotonic(), found)  # claimed: one listing at a time
        try:
            listed = await asyncio.to_thread(hostos.interface_addresses)
        except Exception:
            log.warning("this computer's addresses were not listed", exc_info=True)
            self._own = (time.monotonic(), found)  # tried: again after OWN_ADDRESSES_EVERY
            return
        addrs = {str(ip) for _i, a in listed if (ip := cfg.canonical_ip(a)) is not None}
        self._own = (time.monotonic(), frozenset(addrs))
        self._primed = True

    def needs_own(self, peer: str) -> bool:
        """Whether deciding for ``peer`` can depend on this computer's own addresses: only in
        "proxied only" mode or for a trusted proxy, and never for loopback. Otherwise nothing is
        listed at all."""
        ip = cfg.canonical_ip(peer)
        if ip is None or ip.is_loopback:
            return False
        return self.board.service.access.mode == cfg.ACCESS_PROXY_ONLY or self.is_trusted(peer)

    def is_local(self, peer: str) -> bool:
        ip = cfg.canonical_ip(peer)
        return ip is not None and (ip.is_loopback or str(ip) in self.own_addresses())

    def is_trusted(self, peer: str) -> bool:
        return proxyheaders.trusted_peer(peer, self.board.trusted)

    def is_blocked(self, peer: str) -> bool:
        ip = cfg.canonical_ip(peer)
        return ip is not None and str(ip) in self.board.service.access.blocked

    # --- the decision -------------------------------------------------------------------------

    def decide(self, peer: str, headers: dict[str, str]) -> str | None:
        """The refusal reason for a request from ``peer``, or None when it may go on."""
        return self._decide(peer, claims(headers))

    def would_refuse(
        self,
        peer: str,
        headers: dict[str, str],
        access: cfg.AccessCfg | None = None,
        trusted_proxies: tuple[str, ...] | None = None,
    ) -> bool:
        """Whether a proposed, not yet saved policy (``access``, ``trusted_proxies``; the
        current one for what is not given) would refuse this very request."""
        nets = None if trusted_proxies is None else proxyheaders.networks(trusted_proxies)
        return self._decide(peer, claims(headers), access, nets) is not None

    def _decide(
        self,
        peer: str,
        c: Claims,
        access: cfg.AccessCfg | None = None,
        nets: list[proxyheaders.Network] | None = None,
    ) -> str | None:
        access = access or self.board.service.access
        ip = cfg.canonical_ip(peer)
        if ip is not None and str(ip) in access.blocked:
            return "blocked"
        trusted = proxyheaders.trusted_peer(peer, self.board.trusted if nets is None else nets)
        if access.mode == cfg.ACCESS_PROXY_ONLY and not trusted and not self.is_local(peer):
            return "direct_refused"
        if not trusted:
            return None
        # A trusted proxy on this computer cannot be told from a local browser: its request is
        # checked as proxied only when it carries forwarded headers.
        if c.forwarded or not self.is_local(peer):
            if access.require_https and (c.proto or "").lower() != "https":
                return "not_https"
            public = access.public_host()
            if public is not None and not (c.host and _same_host(c.host, public)):
                return "wrong_host"
        return None

    def record(self, peer: str, headers: dict[str, str], reason: str | None) -> None:
        key = str(cfg.canonical_ip(peer) or peer)
        now = time.time()
        p = self.peers.pop(key, None) or Peer(peer=key, first_seen=now)
        c = claims(headers)
        p.requests += 1
        p.refused += reason is not None
        p.last_seen = now
        p.forwarded = c.forwarded
        # Only a proxied request's claims are kept (data-model.md): a direct peer's Host is not.
        p.claimed_host = c.host if c.forwarded else None
        p.claimed_proto, p.claimed_for = c.proto, c.client
        p.outcome = reason or SERVED
        self.peers[key] = p
        while len(self.peers) > MAX_PEERS:
            self.peers.popitem(last=False)

    def view(self) -> list[dict[str, object]]:
        """The record, most recent first, with trust, block and locality as they are now."""
        out: list[dict[str, object]] = []
        for p in reversed(self.peers.values()):
            row: dict[str, object] = asdict(p)
            row.update(trusted=self.is_trusted(p.peer), blocked=self.is_blocked(p.peer),
                       local=self.is_local(p.peer))  # fmt: skip
            out.append(row)
        return out

    def recheck(self) -> int:
        """After a settings change: close every open WebSocket the new settings refuse."""
        closed = 0
        for conn in list(self.live):
            if not conn.killed.is_set() and self._decide(conn.peer, conn.claims) is not None:
                conn.killed.set()
                closed += 1
        return closed


def request_headers(request: Any) -> dict[str, str]:
    """A route's request headers in the form the gate decides on."""
    return _headers(request.scope)


def _headers(scope: Scope) -> dict[str, str]:
    out: dict[str, str] = {}
    for k, v in scope.get("headers", ()):
        name, value = k.decode("latin-1").lower(), v.decode("latin-1")
        out[name] = f"{out[name]},{value}" if name in out else value
    return out


class AccessGate:
    """Outermost ASGI middleware (``app.add_middleware(AccessGate, access=…)``)."""

    def __init__(self, app: ASGIApp, access: Access) -> None:
        self.app = app
        self.access = access

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        kind = scope.get("type")
        if kind not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        client = scope.get("client")
        peer = str(client[0]) if client else ""
        headers = _headers(scope)
        if self.access.needs_own(peer):  # off the loop, at most every OWN_ADDRESSES_EVERY
            await self.access.refresh_own()
        reason = self.access.decide(peer, headers)
        self.access.record(peer, headers, reason)
        if reason is not None:
            await (self._refuse_http(send) if kind == "http" else self._refuse_ws(receive, send))
            return
        if kind == "http":
            await self.app(scope, receive, send)
            return
        conn = _Live(peer, claims(headers))
        self.access.live.add(conn)

        async def close_when_killed() -> None:  # also when the app is not receiving
            await conn.killed.wait()
            with contextlib.suppress(Exception):
                await send({"type": "websocket.close", "code": WS_POLICY_CLOSE})

        watcher = asyncio.create_task(close_when_killed())
        try:
            await self.app(scope, _guarded(receive, conn), _closed_after_kill(send, conn))
        finally:
            watcher.cancel()
            self.access.live.discard(conn)

    @staticmethod
    async def _refuse_http(send: Send) -> None:
        await send({"type": "http.response.start", "status": 403,
                    "headers": [(b"content-type", b"text/plain; charset=utf-8"),
                                (b"cache-control", b"no-store")]})  # fmt: skip
        await send({"type": "http.response.body", "body": b"forbidden"})

    @staticmethod
    async def _refuse_ws(receive: Receive, send: Send) -> None:
        message = await receive()  # websocket.connect
        if message.get("type") == "websocket.connect":
            await send({"type": "websocket.close", "code": WS_POLICY_CLOSE})


def _guarded(receive: Receive, conn: _Live) -> Receive:
    """``receive`` that gives the app a disconnect once the gate kills the connection (the
    client gets the policy close from the gate's watcher)."""

    async def guarded() -> Message:
        if conn.killed.is_set():
            return {"type": "websocket.disconnect", "code": WS_POLICY_CLOSE}
        got = asyncio.ensure_future(receive())
        kill = asyncio.ensure_future(conn.killed.wait())
        try:
            await asyncio.wait({got, kill}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            kill.cancel()
        if got.done():
            return got.result()
        got.cancel()
        return {"type": "websocket.disconnect", "code": WS_POLICY_CLOSE}

    return guarded


def _closed_after_kill(send: Send, conn: _Live) -> Send:
    """``send`` that drops what the app sends once the gate closed the connection."""

    async def guarded(message: Message) -> None:
        if conn.killed.is_set():
            return
        await send(message)

    return guarded
