"""FR-061: forwarded headers only from trusted proxies (synthetic addresses, built at runtime)."""

from __future__ import annotations

from rubban.service import proxyheaders as ph


def ip(*parts: int) -> str:
    return ".".join(map(str, parts))


PROXY = ip(10, 9, 9, 1)
CLIENT = ip(10, 1, 2, 3)
TRUSTED = ph.networks([PROXY + "/32"])


def test_untrusted_peer_headers_ignored() -> None:
    o = ph.resolve(
        peer=CLIENT, scheme="http", host="127.0.0.1:8420",
        headers={"x-forwarded-proto": "https", "x-forwarded-host": "board.example.com",
                 "x-forwarded-for": ip(10, 6, 6, 6)},
        trusted=TRUSTED,
    )  # fmt: skip
    assert (o.scheme, o.host, o.client) == ("http", "127.0.0.1:8420", CLIENT)


def test_trusted_proxy_headers_honoured() -> None:
    o = ph.resolve(
        peer=PROXY, scheme="http", host="127.0.0.1:8420",
        headers={"x-forwarded-proto": "https", "x-forwarded-host": "board.example.com",
                 "x-forwarded-for": f"{ip(10, 6, 6, 6)}, {CLIENT}"},
        trusted=TRUSTED,
    )  # fmt: skip
    # Right-most untrusted hop is the client: the left-most value is client-controlled.
    assert (o.scheme, o.host, o.client) == ("https", "board.example.com", CLIENT)


def test_rfc7239_forwarded() -> None:
    o = ph.resolve(
        peer=PROXY, scheme="http", host="h",
        headers={"forwarded": f'for="{CLIENT}";proto=https;host=board.example.com'},
        trusted=TRUSTED,
    )  # fmt: skip
    assert (o.scheme, o.host, o.client) == ("https", "board.example.com", CLIENT)


def test_bogus_proto_falls_back() -> None:
    o = ph.resolve(peer=PROXY, scheme="http", host="h", headers={"x-forwarded-proto": "gopher"},
                   trusted=TRUSTED)  # fmt: skip
    assert o.scheme == "http"


def test_origin_check() -> None:
    board = ph.Origin("https", "board.example.com", CLIENT)
    assert ph.origin_allowed("https://board.example.com", board, [])
    assert not ph.origin_allowed("https://evil.example.com", board, [])
    assert not ph.origin_allowed("http://board.example.com", board, [])  # scheme matters
    assert not ph.origin_allowed(None, board, [])
    assert ph.origin_allowed("https://other.example.com", board, ["https://other.example.com"])


def test_forwarded_chain_uses_rightmost_untrusted_hop() -> None:
    spoofed = ip(198, 51, 100, 11)
    o = ph.resolve(
        peer=PROXY, scheme="http", host="h",
        headers={"forwarded": f"for={spoofed}, for={CLIENT};proto=https"},
        trusted=TRUSTED,
    )  # fmt: skip
    assert o.client == CLIENT  # the attacker-supplied first element is ignored
    assert o.scheme == "https"


def test_forwarded_nodes_with_ports_are_addresses() -> None:
    hop = ip(10, 9, 9, 2)
    trusted = ph.networks([PROXY + "/32", hop + "/32"])
    o = ph.resolve(
        peer=PROXY, scheme="http", host="h",
        headers={"forwarded": f'for="{CLIENT}:4711", for="{hop}:80"'},
        trusted=trusted,
    )  # fmt: skip
    assert o.client == CLIENT  # the trusted hop with a port is recognised; the port is dropped
    v6 = ph.resolve(
        peer=PROXY, scheme="http", host="h",
        headers={"forwarded": 'for="[2001:db8::7]:4711"'}, trusted=TRUSTED,
    )  # fmt: skip
    assert v6.client == "2001:db8::7"
    xff = ph.resolve(
        peer=PROXY, scheme="http", host="h",
        headers={"x-forwarded-for": f"{CLIENT}:5555"}, trusted=TRUSTED,
    )  # fmt: skip
    assert xff.client == CLIENT


def test_a_clients_forwarded_header_never_beats_the_proxys_x_forwarded() -> None:
    """akhiq T090 cycle 4 E2: nginx/Caddy set X-Forwarded-* and may pass a client-sent
    Forwarded header through; trusting it would let a client pick its own address and host."""
    o = ph.resolve(
        peer=PROXY, scheme="http", host="127.0.0.1:8420",
        headers={"x-forwarded-for": CLIENT, "x-forwarded-proto": "https",
                 "x-forwarded-host": "board.example.com",
                 "forwarded": "for=198.51.100.77;host=evil.example;proto=http"},
        trusted=TRUSTED,
    )  # fmt: skip
    assert o == ph.Origin("https", "board.example.com", CLIENT)


def test_an_ipv4_mapped_trusted_proxy_matches_its_ipv4_peer() -> None:
    """015 review F21: peers are compared as IPv4, so saved mapped entries are too."""
    mapped = "::" + "ffff:" + ip(192, 0, 2, 2)
    nets = ph.networks([mapped, "::" + "ffff:" + ip(198, 51, 100, 0) + "/120"])
    assert ph.trusted_peer(ip(192, 0, 2, 2), nets)
    assert ph.trusted_peer(mapped, nets)
    assert ph.trusted_peer(ip(198, 51, 100, 9), nets)
    assert not ph.trusted_peer(ip(192, 0, 2, 3), nets)
