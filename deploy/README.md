# Reaching the board from your phone

The board must be served over **HTTPS with a certificate your phone trusts** before Chrome will
install it as an app (and before a browser allows a microphone, should dictation come later).
Rubban itself serves plain HTTP on loopback and never handles TLS (`docs/decisions.md` D-13), so a
proxy in front of it does that part.

```text
phone (Chrome app) ──HTTPS──▶ proxy on your private network ──HTTP──▶ Rubban on 127.0.0.1:8420
                                                                     │
                                                       tmux · Claude Code · your folders
```

## Why Rubban stays on the host, not in a container

Rubban starts real Claude Code sessions in tmux, in your project folders, signed in as you. A
container would need all of that from the host:

- **Your Claude sign-in.** On macOS Claude Code keeps it in the login Keychain, which a Linux
  container cannot read. Copying credentials into a container is exactly what Rubban promises
  never to do (Constitution I: official CLI only, credentials untouched).
- **Your folders and tools.** Every member folder, `git`, `gh`, your shell configuration and the
  same paths the sessions already use.
- **The sessions themselves.** `tmux attach` from your own terminal must keep working, and
  stopping the board must never stop the agents.

So run Rubban as you do now (`rub up`), and put only the **proxy** in a container if you want one.

## Rubban settings (both options)

In Rubban's config file, `rubban.toml` (on macOS in `~/Library/Application Support/rubban/`; `examples/rubban.example.toml` lists
every setting):

```toml
trusted_proxies = ["127.0.0.1"]   # the proxy reaches Rubban from this machine
allowed_origins = ["https://board.example.internal"]   # the address you open on the phone (placeholder)

[listen]
host = "127.0.0.1"
port = 8420
```

Restart Rubban after changing it (`rub down --board && rub up`).

## Option A (recommended): Tailscale Serve, no container

If the Mac and the phone are on the same tailnet, Tailscale issues a real certificate for the
Mac's `*.ts.net` name and proxies to Rubban. Only devices on your tailnet can reach it.

1. In the Tailscale admin console, turn on **MagicDNS** and **HTTPS certificates**.
2. On the Mac:

   ```bash
   tailscale serve --bg --https=443 http://127.0.0.1:8420
   tailscale serve status        # prints https://<machine>.<tailnet>.ts.net
   ```

3. Put that address in `allowed_origins` above and restart Rubban.
4. On the phone, open the address in Chrome, sign in, then **⋮ → Add to Home screen → Install**.

To stop: `tailscale serve --https=443 off`. Never use `tailscale funnel` for the board: that
publishes it to the internet (`docs/reverse-proxy.md`).

## Option B: Caddy in a container

For your own domain or certificate, or when you prefer a proxy you control. Files are in
[`caddy/`](caddy/).

1. Get a certificate the phone trusts for the name you will use, for example from Tailscale for
   the Mac's `<machine>.<tailnet>.ts.net` name (use that name below and as `BOARD_HOST`):

   ```bash
   mkdir -p caddy/certs
   tailscale cert --cert-file caddy/certs/board.crt --key-file caddy/certs/board.key <machine>.<tailnet>.ts.net
   ```

   (Tailscale certificates last 90 days: run it again before then and `docker compose restart`.)
   A certificate from Caddy's own `tls internal` CA is **not** trusted by the phone, and Chrome will
   not install the app from it.
2. `cp caddy/.env.example caddy/.env` and set `BOARD_HOST` and `BIND_ADDRESS` (the Mac's private
   address the phone reaches, for example its Tailscale address; never `0.0.0.0`).
3. `cd caddy && docker compose up -d`.

The container reaches Rubban through `host.docker.internal`. With Docker Desktop on a Mac that
connection is expected to arrive at Rubban from `127.0.0.1` (INFERRED from how Docker Desktop
forwards to the host, not measured here), which is why `trusted_proxies = ["127.0.0.1"]` should
work. Check it: after signing in through the proxy, the session cookie must be marked `Secure`
(the browser's developer tools show it). If it is not, the proxy's address is not trusted: with
the board open through the proxy, `lsof -nP -iTCP:8420 -sTCP:ESTABLISHED` on the Mac lists the
connections to Rubban, and the address on the far side of each is the peer Rubban sees; put it in
`trusted_proxies`.

On a Linux host, use `network_mode: host` instead of `ports:` and `extra_hosts:`, and set
`RUBBAN_UPSTREAM=127.0.0.1:8420`, and add `CADDY_BIND` under `environment:` with the same address
as `BIND_ADDRESS`: with host networking the `ports:` mapping no longer applies, and the Caddyfile's
`bind` is what keeps Caddy off every other interface. Either way, `lsof -nP -iTCP:443 -sTCP:LISTEN`
(or `ss -ltn` on Linux) must show that address, never `*:443`.

## Check it

```bash
curl -s -o /dev/null -w '%{http_code}\n' https://board.example.internal/api/v1/cards   # 401
curl -s https://board.example.internal/manifest.webmanifest | head -3                 # the app manifest
```

On the phone, Chrome's menu shows **Install app** (or **Add to Home screen**) once the page is
served over trusted HTTPS. If the board loads but stays "connecting", the address is missing from
`allowed_origins`.
