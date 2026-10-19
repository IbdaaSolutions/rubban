# Contract — board service (HTTP + WebSocket)

**Base:** `http://<listen.host>:<listen.port>`. All paths sit under `/`; the
board SPA is served at `/` and the API at `/api/v1`.

**Auth:** every route except `GET /api/v1/auth/methods`,
`POST /api/v1/auth/login`, `GET /api/v1/locales`, static assets and the public catalogue
(`GET /i18n/<locale>/<ns>.json`, which the login page needs) returns **401**
without a valid session. CSRF applies to every state-changing route except
`POST /api/v1/auth/login`. Static assets reveal no state. Every authenticated route then calls
`authorize(user, action, target)` (FR-064). In the MVP it allows any active
user.

## Forwarded headers (FR-061)

Only when the TCP peer address is in `trusted_proxies`, the service honours:

- `X-Forwarded-Proto` / `Forwarded: proto=`: decides the cookie `Secure` flag;
- `X-Forwarded-Host` / `Forwarded: host=`: the host the browser addressed,
  used as the board's own origin in the WebSocket `Origin` check (FR-067).
  It never grants access by itself: sign-in and `authorize` still apply;
- `X-Forwarded-For` / `Forwarded: for=`: the right-most untrusted hop becomes
  the client address for throttling and audit.

From any other peer these headers are ignored. Proxy requirements in the
docs: pass `Upgrade`/`Connection` for WebSockets, and do not buffer
`/api/v1/live` or `/term/`.

## WebSocket origin and connection lifetime (FR-067)

`/api/v1/live` and `/term/…` refuse the upgrade (403) unless `Origin`
matches the board's own origin, or an entry in `allowed_origins`. The
board's own origin is the request host, after trusted-proxy resolution.
The service keeps a registry of open connections per auth session and
closes them (4401) on logout, expiry, revoke and user removal.

## Cookies

`rubban_session`: an opaque 256-bit token, HttpOnly, SameSite=Strict, Path=/.
Secure when the original scheme is HTTPS. Its lifetime comes from
`session.lifetime_hours`. State-changing requests also require the
`X-Rubban-CSRF` header to match the per-session token from `GET /api/v1/me`.

## Endpoints

| Method + path | Action (authz) | Purpose |
|---|---|---|
| `GET /api/v1/auth/methods` | public | `{"methods":["password"]}`. Extension point (FR-066). |
| `POST /api/v1/auth/login` | public | `{username,password}`. 200 + cookie, 401 on bad credentials, 429 with `Retry-After` when throttled. Same response time whether or not the user exists. |
| `POST /api/v1/auth/logout` | `session.end` | Revokes the current session. |
| `GET /api/v1/me` | `me.read` | Username, display name, locale, theme, owner flag, CSRF token. |
| `PATCH /api/v1/me` | `me.update` | `{locale?, theme?}`. The locale must be an active catalogue. |
| `GET /api/v1/locales` | public | Active locales with `{code, dir, native_name}`, discovered at **runtime** from `i18n/` shipped in the package. Adding a locale needs a restart, not a rebuild. |
| `GET /api/v1/workspace` | `board.read` | Workspace name, members (name, role, path) and lead state. All users have full access in the MVP. Hiding paths becomes a role decision later, made in `authorize`. |
| `GET /api/v1/cards` | `board.read` | All cards as seen by this user: `{id, name, kind, lane, reason, error, origin, source, observed_at, age_seconds, remote_control:{url, kind:"session|generic"}, terminal_available, terminal_state:"ready|off|missing", composer_available, composer_block_reason, message_policy:"accept|hold|refuse|unknown"}`. `message_policy` is `unknown` unless observed (FR-031). |
| `POST /api/v1/cards/{id}/opened` | `card.open` | Marks the card seen by this user (Ready to review → Idle for this user only). |
| `POST /api/v1/cards/{id}/compose` | `session.type` | `{text}` (≤ 8000 chars, sent unaltered). Delivered under a per-session lock. Text goes in as one bracketed paste (`tmux load-buffer` + `paste-buffer -p`), never as keystrokes, so embedded newlines can't submit early. A single Enter follows only after the guard re-check (research R7). 202 delivered; 409 `waiting_on_me`, `offline`, `unknown` or `composer_disabled` with a reason code; the outcome is recorded (FR-065). |
| `GET /api/v1/live` (WebSocket) | `board.read` | Server→client messages: `{"type":"hello","server_time":…}` once, then a snapshot `{"type":"workspace",…}` (same body as `GET /api/v1/workspace`) followed by `{"type":"cards","cards":[…]}` on connect, on every change and at least every 10 s, plus `{"type":"room","messages":[…]}` on connect and whenever the thread changed since that connection last received it. The client may send `{"type":"ping"}` (answered with `pong`); the board does not need to. Closed with 4401 when the session ends. |
| `GET /term/{card_id}/…` (HTTP + WebSocket) | `session.terminal` | Reverse proxy to that session's ttyd over its Unix socket (research R8). Started on demand. 401/403 before any proxying. **404 for everyone when `terminal.enabled = false`** (FR-068). |
| `GET /api/v1/room` | `board.read` | The room thread: `{messages:[{id, author:"user|lead", user, mentions, text, truncated, created_at}]}`, oldest first, newest 200 (FR-086). |
| `POST /api/v1/room` | `session.type` | `{mentions:[member…] or ["all"], text}`. Sends `@m1 @m2 <text>` to the lead through the composer path (all FR-065 guards). 202 delivered, and the message joins the thread; 400 `bad_mention`/`empty_text`/`text_too_long`; 409 `no_lead` or a composer reason. Undelivered text is not kept. |
| `DELETE /api/v1/room` | `room.clear` | Clears the thread (FR-087). |
| `GET /api/v1/users`, `POST`, `DELETE /api/v1/users/{id}`, `POST /api/v1/users/{id}/revoke` | `users.manage` (owner only, even in the MVP) | User management mirror of `rub user …`. |

Errors use `{"error":{"code":"<stable_code>","params":{…}}}`. The board turns
`code` into text through the catalogue (`errors.<code>`), so the server never
sends UI prose (Constitution XI).
