"""Forwarded headers from trusted proxies only, and WebSocket origin checks (FR-061, FR-067).

Rubban never terminates TLS. Behind the operator's reverse proxy, the original scheme, host and
client address come from ``X-Forwarded-*`` / ``Forwarded`` — but only when the TCP peer is a
configured trusted proxy. From anyone else those headers are ignored.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable
from dataclasses import dataclass
from urllib.parse import urlsplit

from rubban.config.models import canonical_ip, canonical_network

Network = ipaddress.IPv4Network | ipaddress.IPv6Network


@dataclass(frozen=True)
class Origin:
    scheme: str  # "http" | "https"
    host: str  # host[:port] as the browser addressed it
    client: str  # client address used for throttling and audit


def networks(items: Iterable[str]) -> list[Network]:
    """Saved trusted proxies, IPv4-mapped spellings as IPv4 (peers are compared that way)."""
    return [canonical_network(i) for i in items]


def trusted_peer(addr: str, trusted: list[Network]) -> bool:
    """``addr`` (canonical form: an IPv4-mapped IPv6 peer is its IPv4 address, 015 D14) is in a
    trusted network."""
    ip = canonical_ip(addr)
    if ip is None:
        return False
    return any(ip.version == n.version and ip in n for n in trusted)


_trusted = trusted_peer


def forwarded_elements(header: str) -> list[dict[str, str]]:
    """Every element of an RFC 7239 Forwarded header (left to right), lower-cased keys."""
    elements: list[dict[str, str]] = []
    for element in header.split(","):
        out: dict[str, str] = {}
        for part in element.split(";"):
            if "=" in part:
                k, v = part.split("=", 1)
                out[k.strip().lower()] = v.strip().strip('"')
        if out:
            elements.append(out)
    return elements


def _node(value: str) -> str:
    """An address from an X-Forwarded-For / Forwarded ``for=`` node: ``192.0.2.1``,
    ``192.0.2.1:1234``, ``[2001:db8::1]`` or ``[2001:db8::1]:1234``. Anything else (``unknown``,
    obfuscated ``_name``) is returned as is, and so is never a trusted proxy."""
    v = value.strip().strip('"')
    if v.startswith("["):
        return v[1 : v.find("]")] if "]" in v else v
    if v.count(":") == 1:  # IPv4 with a port; a bare IPv6 address has several colons
        return v.split(":", 1)[0]
    return v


def resolve(
    *, peer: str, scheme: str, host: str, headers: dict[str, str], trusted: list[Network]
) -> Origin:
    """``headers`` keys are lower-case. Returns what the original request looked like."""
    if not _trusted(peer, trusted):
        return Origin(scheme, host, peer)
    # X-Forwarded-* wins when present: the documented proxies set (overwrite) those, and may
    # pass a client's own "Forwarded" header through untouched (akhiq T090 cycle 4 E2).
    # "Forwarded" is read only from a proxy that sends no X-Forwarded-* at all.
    x_forwarded = any(
        k in headers for k in ("x-forwarded-for", "x-forwarded-proto", "x-forwarded-host")
    )
    elements = [] if x_forwarded else forwarded_elements(headers.get("forwarded", ""))
    # proto/host come from the element our nearest proxy added (the right-most one).
    last = elements[-1] if elements else {}
    proto = (last.get("proto") or headers.get("x-forwarded-proto", "").split(",")[-1]).strip()
    fhost = (last.get("host") or headers.get("x-forwarded-host", "").split(",")[-1]).strip()
    chain = [_node(h) for h in headers.get("x-forwarded-for", "").split(",") if h.strip()]
    if elements:
        chain = [_node(e["for"]) for e in elements if e.get("for")]
    # The client is the right-most hop that is not one of our trusted proxies.
    client = peer
    for hop in reversed(chain):
        client = hop
        if not _trusted(hop, trusted):
            break
    return Origin(proto if proto in ("http", "https") else scheme, fhost or host, client)


def origin_allowed(origin_header: str | None, board: Origin, allowed: Iterable[str]) -> bool:
    """Browsers always send Origin on WebSocket upgrades; anything but ours (or an allowed
    origin) is refused, so a hostile page cannot open a terminal with the user's cookie."""
    if not origin_header:
        return False
    if origin_header in set(allowed):
        return True
    parts = urlsplit(origin_header)
    return parts.scheme == board.scheme and parts.netloc == board.host


_forwarded = forwarded_elements
