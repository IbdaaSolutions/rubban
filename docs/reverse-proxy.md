# Putting the board behind a reverse proxy

Rubban never handles TLS and never listens publicly. To open the board from a laptop or phone,
run your own web server on a **private network** (a VPN or mesh overlay, or your home LAN) and
let it forward to Rubban on loopback.

> **Do not expose the board to the public internet.** Its terminal, when enabled, is a shell on
> your machine, and the board shows your workspace's paths and activity. Sign-in, CSRF tokens
> and throttling are defence in depth, not a reason to publish it.

All hostnames and addresses below are placeholders (`192.0.2.0/24` is a documentation range;
use your private network's addresses).

## Rubban settings

Put these in `<config>/rubban.toml` (`examples/rubban.example.toml` shows every setting):

```toml
# Only these peers may set forwarded headers. Empty = trust none.
trusted_proxies = ["127.0.0.1"]       # your proxy runs on the same host

# Extra origins allowed to open live and terminal WebSockets. Usually empty: the board's own
# origin (as the browser sees it, via the trusted proxy's headers) is always allowed.
allowed_origins = []

[listen]
host = "127.0.0.1"                    # loopback; a private-network address is also accepted,
port = 8420                           # public addresses are refused

[terminal]
enabled = false                       # off by default; see "The terminal" below
```

When the proxy runs on another machine, set `listen.host` to this machine's private address (or
`"private"` for all of them; note that this includes any untrusted private network the machine
joins, so name the address on a roaming laptop) and
`trusted_proxies` to the proxy's address or network, for example `["192.0.2.5/32"]`. `/0`
networks are refused.

## Which forwarded headers are read

Forwarded headers are honoured **only** when the TCP peer is in `trusted_proxies`. From any other
peer they are ignored, and Rubban uses the connection as it sees it.

| Header | Used for |
|---|---|
| `Forwarded` (RFC 7239): `for=`, `proto=`, `host=` | Read only when the proxy sends **no** `X-Forwarded-*` header (a proxy that speaks only RFC 7239). Otherwise it is ignored, since many proxies pass a client's own `Forwarded` header through. `proto` and `host` come from the last element (the one your proxy added). |
| `X-Forwarded-Proto` | The original scheme (`http` or `https`; anything else is ignored). It decides the session cookie's `Secure` flag and the board origin for WebSocket checks. |
| `X-Forwarded-Host` | The host the browser addressed. Used as the board's own origin in the WebSocket `Origin` check. |
| `X-Forwarded-For` | The client address for sign-in throttling and audit. Rubban reads the chain right to left and takes the first hop that is not a trusted proxy, because the left-most value is whatever the client sent. |

Make sure your proxy **overwrites** these headers rather than appending to anything the client
sent. Rubban then reads them only from the hop it trusts.

## WebSockets

Three paths upgrade to WebSocket and must not be buffered:

- `/api/v1/live`: the board's live feed
- `/term/<card>/ws`: the web terminal, when enabled (one socket per open terminal view)
- `/console/ws`: the rub console, when both `[console]` and `[terminal]` are enabled (owner only)

These are the only terminal routes. There are no terminal pages: no `/term/<card>/` HTML, assets
or other HTTP routes exist, so nothing but the upgrade needs a rule. Everything else is the
board's ordinary pages and `/api/v1/...` calls (the console's own calls, `/api/v1/console`, are
ordinary HTTP).

The terminal sockets carry binary frames both ways (typed bytes up, terminal output down) plus
small JSON text frames. Pass them untouched: no compression rewriting, no frame size limit under
64 KiB (a larger frame from the browser makes Rubban close the socket), and no idle timeout shorter
than a typing pause. Close codes 4401 (signed out), 4403 (forbidden) and 4404 (session ended) tell
the board not to reconnect; the board reconnects by itself after other closes.

Pass `Upgrade` and `Connection`, disable response buffering, and allow long-lived connections.
Rubban checks `Origin` on every upgrade, so the browser must reach the board under the host your
proxy reports in `X-Forwarded-Host` (or one listed in `allowed_origins`).

### Caddy

```caddyfile
board.example.internal {
	tls internal
	reverse_proxy 127.0.0.1:8420 {
		flush_interval -1
	}
}
```

Caddy sets `X-Forwarded-For`, `X-Forwarded-Proto` and `X-Forwarded-Host` itself, passes
WebSocket upgrades through, and replaces any client-supplied values from untrusted sources.

### nginx

```nginx
server {
    listen 192.0.2.5:443 ssl;            # a private address, not 0.0.0.0
    server_name board.example.internal;
    # ssl_certificate / ssl_certificate_key: your private CA or overlay-issued certificate

    location / {
        proxy_pass http://127.0.0.1:8420;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $connection_upgrade;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Host $host;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Forwarded-For $remote_addr;   # overwrite, do not append
        proxy_buffering off;
        proxy_read_timeout 1h;
    }
}

# in the http {} block:
map $http_upgrade $connection_upgrade { default upgrade; '' close; }
```

## The terminal

The in-browser terminal (`[terminal] enabled = true`; it needs only tmux) is the board's own
terminal, joined to the real tmux session. Anyone signed in to the board can then type into your
sessions and your shell. It is **off by default**. While it is off, no terminal socket is
accepted and cards offer no terminal.

When on, each terminal socket gets one tmux control-mode client in the service. No other process
listens anywhere: there is no helper server, no Unix socket and no TCP port besides the board's.
Every socket passes the `Origin` check, sign-in, authorisation and the access gate before it gets a
client, and closes when the sign-in ends. The browser can send only typed bytes and a size wish,
never a tmux command. `idle_minutes` now applies to the rub console only.

## Checking your setup

```bash
# No cookie: every API route answers 401.
curl -s -o /dev/null -w '%{http_code}\n' https://board.example.internal/api/v1/cards

# From a host that is not a trusted proxy, forwarded headers change nothing.
curl -s -o /dev/null -w '%{http_code}\n' -H 'X-Forwarded-Proto: https' http://127.0.0.1:8420/api/v1/cards
```

Both should print `401`.
