# Contract: CLI additions

Text from the `cli` catalogue; `--json` where shown is language-neutral. Exit codes as today
(0 ok, 2 usage, 3 precondition, 4 conflict).

## `rub --version`

Prints `rub <version>`.

## `rub server`

| Command | Effect |
|---|---|
| `rub server show [--json]` | Saved listening, what the running server binds, access settings, trusted proxies, blocked peers. |
| `rub server listen (--local \| --private \| --address ADDR …) [--port N]` | Saves listening; applies at restart. |
| `rub server trust ADDR` / `untrust ADDR` | Edits `trusted_proxies` (an IP or network, never `/0`). |
| `rub server block ADDR` / `unblock ADDR` | Edits `access.blocked`. |
| `rub server public-url URL` / `--clear` | Sets `access.public_url`. |
| `rub server require-https on\|off` | Sets `access.require_https`. |
| `rub server access any\|proxy-only` | Sets `access.mode`. |
| `rub server restart` | Stops and starts the server (board alone); under the login job, through it. |
| `rub server reset-network` | Listening → `127.0.0.1`, mode → `any`, blocked → `[]`; trusted proxies and public URL kept; restarts a running server. |

A running server picks up trust, block and access changes within 2 s (it watches the file).

## `rub autostart`

| Command | Effect |
|---|---|
| `rub autostart status [--json]` | The registration state (data-model.md). |
| `rub autostart on [--yes]` | Shows the file and command, asks (unless `--yes`), writes it, starts the server under it (a detached server running is stopped first; agents keep running). |
| `rub autostart off` | Removes Rubban's file; the running server keeps running. |
| `rub autostart app on\|off` | The app's own login item (only when running from an installed app). |

## `python -m rubban.desktop`

The tray app. `--no-tray` opens the board and exits (also the fallback when no tray can be shown).
