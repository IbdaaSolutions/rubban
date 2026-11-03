# Quickstart: validating 015

Placeholders: `<lan-ip>` this computer's private address, `<proxy-ip>` the reverse proxy's,
`board.example.net` the proxy's name.

## 1. Build and open the app (US1)

```bash
uv run python scripts/desktop/build.py          # on macOS: dist/Rubban-<v>-macos-arm64.zip
                                                 # on Linux: dist/rubban_<v>_amd64.deb
```

- macOS: unzip, move `Rubban.app` to Applications, right-click → Open once. The menu-bar icon
  shows "Server stopped". Start → "Running on 127.0.0.1:8420". Open board → the browser opens it.
- Linux: `sudo apt install ./dist/rubban_<v>_amd64.deb`, then open "Rubban" from the app list.
- Quit the app; `rub status` (the bundled `rub`) still shows the board running.

## 2. Start at login (US2)

```bash
rub autostart on            # shows the file and command, asks, starts the server under it
rub autostart status --json # registered, command_exists, running
kill -9 "$(cat <state>/service.pid)"; sleep 20; rub autostart status   # running again
rub down --board; sleep 20; rub autostart status                       # stays stopped
rub autostart off
```

Sign out and in with it on: the board answers within 30 s.

## 3. Proxied connections (US3, US4)

1. Server settings → Listening → choose `<lan-ip>` → Save → Restart server now. "Now" shows
   `<lan-ip>:8420`.
2. From the proxy machine: `curl -H 'X-Forwarded-Proto: https' -H 'X-Forwarded-Host: board.example.net' http://<lan-ip>:8420/`.
   Server settings lists `<proxy-ip>`: "sends proxy headers, not trusted", with the claims.
3. Trust as proxy → the next request through the proxy is served as `https://board.example.net`
   (secure cookie on sign-in).
4. Public address `https://board.example.net`, Require HTTPS on, Access "proxied only".
   A direct `curl http://<lan-ip>:8420/` from a third device → `403 forbidden`, listed as
   "direct connection refused". Through the proxy → served.
5. Lock-out recovery: menu → Reset network settings (or `rub server reset-network`) → the board
   answers on `127.0.0.1:8420` again.

## 4. Release (US5)

Merge a `feat:` PR into `main` → CI passes on Ubuntu; a "chore(main): release 0.2.0" PR appears
with the changelog. Merge it → release `v0.2.0` with `Rubban-0.2.0-macos-arm64.zip`,
`rubban_0.2.0_amd64.deb` and `SHA256SUMS`.

## Checks

```bash
uv run pytest && uv run ruff check . && uv run pyright
(cd board && npx tsc -b && npx eslint . && npm run build)
uv run python scripts/check_i18n_parity.py && uv run python scripts/check_private_data.py
gitleaks dir . --no-banner --redact --config .gitleaks.toml
```
