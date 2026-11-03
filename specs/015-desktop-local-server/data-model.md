# Data model: 015

## Service settings file (`<config>/rubban.toml`) — additions

```toml
trusted_proxies = []          # existing; edited by the board and `rub server trust`

[access]                      # new
mode = "any"                  # "any" (direct and proxied) | "proxy_only"
public_url = ""               # "" or an https:// origin, no path: "https://board.example.net"
require_https = false         # refuse a trusted proxy's request that is not forwarded as https
blocked = []                  # TCP peer addresses (IPs, no networks) refused outright
```

Validation (the `Service` model, stable error codes):

| Field | Rule | Code |
|---|---|---|
| `access.mode` | one of `any`, `proxy_only` | pydantic literal |
| `access.public_url` | empty, or `https://host[:port]` with no path, query or fragment | `public_url_invalid` |
| `access.blocked[]` | an IP address, unique | `blocked_peer_invalid` |
| `listen.host` | existing rules (private only, D-22) | existing |

`public_url`, when set, is also an accepted origin for live connections and terminals (as if in
`allowed_origins`).

## Peer record (in memory, `service/access.py`)

| Field | Meaning |
|---|---|
| `peer` | TCP peer address (the key) |
| `requests` | count since first seen (HTTP requests and WebSocket upgrades) |
| `first_seen`, `last_seen` | epoch seconds |
| `forwarded` | whether the last request carried `X-Forwarded-*` or `Forwarded` |
| `claimed_host`, `claimed_proto`, `claimed_for` | what those headers said (last request), shown as claims |
| `trusted` | peer is in `trusted_proxies` (evaluated at view time) |
| `blocked` | peer is in `access.blocked` (evaluated at view time) |
| `local` | peer is this computer |
| `outcome` | `served` or a refusal reason: `blocked`, `direct_refused`, `not_https`, `wrong_host` |
| `refused` | count of refused requests |

At most 100 peers; least recently seen evicted. Never written anywhere. No path, query, cookie,
header other than the three forwarded claims, body or user.

## Login registration (files Rubban writes, outside the repository)

| Platform | Server | App |
|---|---|---|
| macOS | `~/Library/LaunchAgents/rubban.server.plist` | `~/Library/LaunchAgents/rubban.app.plist` |
| Linux | `~/.config/systemd/user/rubban.service` | `~/.config/autostart/rubban.desktop` |

Each file carries a marker (`RubbanManaged` key / `# Managed by Rubban` comment); Rubban removes
only a file with its marker. State reported by `rub autostart status --json`:

```json
{"server": {"registered": true, "file": "…", "command_exists": true, "ours": true, "running": true,
            "failed": null},
 "app": {"registered": false, "file": "…", "available": true}}
```

`failed` is `null` or `"restarting_too_often"`.

## Supervised starts (`<state>/supervised-starts.json`, macOS)

`{"starts": [epoch, …]}`: start times within the last 5 minutes, written only when the service
runs under the login job (`RUBBAN_SUPERVISED=1`, set by the job). More than 5 → exit 0 and write
`{"failed": "restarting_too_often", "at": epoch}`. A run that stays up 60 s clears the record.

## Version

One version: `pyproject.toml` `[project] version`, mirrored in `board/package.json` and
`board/package-lock.json` by release-please. Read at run time with
`importlib.metadata.version("rubban")`.
