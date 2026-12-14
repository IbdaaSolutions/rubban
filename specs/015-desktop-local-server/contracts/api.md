# Contract: Server settings API (owner only)

All routes: signed in, `Action.SETUP` (owner), CSRF header on changes, refused while a reset runs
(as every owner route). Every change carries `password` (the owner's, throttled as sign-in;
`403 bad_password`) and is written to the service log (`server settings: <change>`, who, what —
never the password). If `rubban.toml` cannot be read, every route answers `409 config_invalid`
with the settings error's code in `params.code`. Only editing the file repairs it (`rub server
show` names the error); `rub server reset-network` cannot rewrite a file it cannot read.

## `GET /api/v1/server`

```json
{
  "version": "0.1.0",
  "started_at": 1762171200.5,
  "peer_limit": 100,
  "listen": {
    "now": ["127.0.0.1:8420", "192.0.2.5:8420"],
    "saved": {"host": "127.0.0.1", "port": 8420},
    "missing": [],
    "restart_needed": false,
    "candidates": [{"interface": "en0", "address": "192.0.2.5"}, {"interface": "lo0", "address": "127.0.0.1"}]
  },
  "access": {"mode": "any", "public_url": "", "require_https": false},
  "trusted_proxies": ["192.0.2.2"],
  "blocked": [],
  "tickets": {"lead_may_add_agents": false},
  "you": {"peer": "192.0.2.2", "via_proxy": true, "local": false},
  "peers": [
    {"peer": "192.0.2.2", "requests": 120, "refused": 0, "first_seen": 1762, "last_seen": 1763,
     "forwarded": true, "claimed_host": "board.example.net", "claimed_proto": "https",
     "claimed_for": "192.0.2.9", "trusted": true, "blocked": false, "local": false,
     "outcome": "served"}
  ]
}
```

`listen.saved.host` is `"127.0.0.1"`, `"private"`, one other private address, or a list of
addresses. `restart_needed` when saved differs from what is bound. `missing` is what this
server's start tried and could not bind, from the record it wrote then (never a saved change it
has not tried yet). The board polls this every 3 s while the page is open.
`started_at` is when this server process started (seconds since the epoch): it changes on every
restart, so the board knows the restart happened when it changes, never from a timer.
`peer_limit` is how many recent peers are kept.

## `PUT /api/v1/server/access`

Body: `{password, mode?, public_url?, require_https?}`. Applies at once (no restart).
`mode: "proxy_only"` while the requester is neither a trusted proxy nor this computer would refuse
its own next request: `409 would_lock_out` unless `confirm: true`.
Errors: `400 public_url_invalid`, `400 bad_request`. Reply: the `GET` body.

## `PUT /api/v1/server/tickets`

Body: `{password, lead_may_add_agents}` (a boolean). The server's default for whether a project's
lead may bring members into a conversation without asking; a project's or a conversation's own
setting wins over it. Saved to `[tickets]` in `rubban.toml`, applies at once.
Errors: `400 bad_request`. Reply: the `GET` body.

## `POST /api/v1/server/peers`

Body: `{password, peer, action}` with `action` ∈ `trust | untrust | block | unblock`. `peer` must be
an IP address; `trust` is accepted only for a peer in the ledger (an address that actually
connected) or one typed by the owner (`typed: true`), else `400 unknown_peer`. `untrust` of an
address removes every saved entry that trusts it, a saved range included; `untrust` of a saved
entry (a range as written) removes that entry. Blocking the
requester's own address is refused (`400 cannot_block_self`). A `trust` or `untrust` that would
make the server refuse this very request answers `409 would_lock_out`; the same body plus
`confirm: true` goes ahead. `untrust`: the requester reaches the server through that proxy (e.g. in
proxied-only mode). `trust`: the requester connects from that address directly while Require HTTPS
or a public address is set, and once trusted its requests are checked as a proxy's. Applies at once.
Reply: the `GET` body.

## `PUT /api/v1/server/listen`

Body: `{password, host, port, confirm?}`; `host` as `listen.host`. If the saved setting would not
serve the requester's current connection (the address and port it reached are not among the new
ones; this holds for a request through a proxy too, whose upstream is that address and port),
`409 would_lock_out` unless `confirm: true`.
Errors: `400 listen_host_not_private`, `400 listen_host_must_be_ip`, `400 bad_port`.
Saved only; `restart_needed` becomes true.

## `POST /api/v1/server/restart`

Body: `{password}`. `202 {"restarting": true}`, then the service restarts in place (research D6).
`409 cannot_restart` when this process cannot restart itself (it was not started as the service).

## Refusals by the access gate (any route)

HTTP: `403`, body `forbidden`, `Cache-Control: no-store`. WebSocket: closed before accept (HTTP 403).
No JSON error code, no hint of which rule refused.
