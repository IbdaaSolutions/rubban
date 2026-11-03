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

Proxy on another machine of your network (for example Nginx Proxy Manager)? Jump to
[A reverse proxy on another machine](#a-reverse-proxy-on-another-machine).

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

## A reverse proxy on another machine

The common home or office setup: Rubban runs on this computer and listens on its **private LAN
address** (`192.0.2.10` below). A reverse proxy such as Nginx Proxy Manager runs on **another
machine of the same network** (`192.0.2.20`), terminates TLS with its own certificate, and
forwards a DNS name (`board.example.net`) to `http://192.0.2.10:8420` over plain HTTP.

```text
browser ──HTTPS──▶ proxy 192.0.2.20 (board.example.net) ──HTTP──▶ Rubban on 192.0.2.10:8420
```

Rubban reads `X-Forwarded-For`, `X-Forwarded-Proto` and `X-Forwarded-Host` (and `Forwarded`) only
from a peer in `trusted_proxies`; from anyone else it ignores them. The proxy **must pass
WebSocket upgrades** (in Nginx Proxy Manager, turn on "Websockets Support"), or the board loads
and stays "connecting". Do all the steps below from the board's **Server settings** page (menu
bar: **Server settings…**), signed in as the owner, on this computer.

1. **Listening.** Under Listening, choose this computer's LAN address (`192.0.2.10`), Save, then
   **Restart server now**. "Now" shows `192.0.2.10:8420`. (Public addresses and `0.0.0.0` are
   refused.)
2. **Let the proxy be seen.** Open the board through the proxy once. Under Connections,
   `192.0.2.20` appears flagged "sends proxy headers but isn't trusted", with the address,
   scheme and host it claims. If that is your proxy, press **Trust as proxy**.
3. **Say how the world sees the board.** Set Public address to `https://board.example.net`,
   turn **Require HTTPS from proxies** on, and set Access to **Proxied only**. Direct requests to
   `192.0.2.10:8420` from other devices are now refused with `403` and listed as "Refused: only
   proxied connections are answered". Changes to trust, access and blocks apply within 2 seconds,
   without a restart. The host checked is the proxy's `X-Forwarded-Host` or, when it sends none,
   the `Host` header it sets (Nginx Proxy Manager's default proxy settings send `Host` and no
   `X-Forwarded-Host`: INFERRED from its templates, not measured here). If every request through
   the proxy is refused after this step, look at the host the Connections list shows it claiming.
4. Open `https://board.example.net`. The session cookie is marked `Secure`.

The same from a terminal on this computer:

```bash
rub server listen --address 192.0.2.10 && rub server restart
rub server show                        # what is saved, what is bound now, who is trusted
rub server trust 192.0.2.20
rub server public-url https://board.example.net
rub server require-https on
rub server access proxy-only
```

**If you lock yourself out** (a wrong address, a proxy not trusted): on this computer use the
menu's **Reset network settings**, or `rub server reset-network`. It listens on `127.0.0.1` only,
sets Access back to "direct and proxied" and clears the block list, keeps trusted proxies and the
public address, and restarts a running server. Agents keep running.

**Keep the board private.** A public DNS name for the proxy is fine (for example, to get a
certificate), but the board must stay unreachable from the internet (Constitution VIII): do not
forward a router port to the proxy or to Rubban, and do not use a tunnel that publishes it. The
sign-in page is for people on your own network or VPN.

## Check it

```bash
curl -s -o /dev/null -w '%{http_code}\n' https://board.example.internal/api/v1/cards   # 401
curl -s https://board.example.internal/manifest.webmanifest | head -3                 # the app manifest
```

On the phone, Chrome's menu shows **Install app** (or **Add to Home screen**) once the page is
served over trusted HTTPS. If the board loads but stays "connecting", the address is missing from
`allowed_origins`.
