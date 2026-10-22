# Contract: console routes (service)

Every route, in this order: the WebSocket with an allowed Origin first (else 4403); signed in
(else 401 `signed_out`, WebSocket close 4401); POST/DELETE with the CSRF header (else 403
`csrf`) — the board's existing rules — then owner only and the console on (`[console] enabled` and `[terminal]
enabled`): else **404 `not_found`** (WebSocket 4403). The answers are the same whether the
console is on or off, so neither a non-owner nor a signed-out caller learns the switch (FR-003). A
POST body that is not a JSON object is 400 `bad_request`, as on every board route. Errors use the board's `{"error": {"code", "params"}}`
shape. Authorisation is `Action.CONSOLE` (owner only) through `authorize()`.

## GET `/api/v1/console`

The state of this sign-in's console, for the sheet and the entry points.

```json
{ "state": "none" | "running" | "unavailable", "reason": "ttyd_missing" | "tmux_missing" | null,
  "project": "<slug>" | null }
```

`project` is the project the console was opened with; `use` inside the console changes only the
console process's own (shown in its prompt).

## POST `/api/v1/console`  (CSRF header)

Body `{"project": "<slug>" | null}`. Opens this sign-in's console, or returns the running one
unchanged (its project stays). An unknown project → 404 `unknown_project`. ttyd or tmux missing →
503 `console_unavailable` with `params.reason` (`ttyd_missing`, `tmux_missing`) when no console runs and none can start; 503 `terminal_unavailable` when starting failed. Reply: as GET, with `state: "running"`. GET answers `running` whenever this sign-in's console runs, whatever the host lacks now.

## DELETE `/api/v1/console`  (CSRF header)

Ends this sign-in's console now (the sheet's "End console"). Reply `{"ok": true}`.

## POST `/api/v1/console/leave-scroll`  (CSRF header)

010 FR-020 for the console's pane: `{"left": bool}`. 404 when no console.

## GET `/console/{rest}` and WebSocket `/console/ws`

Reverse-proxied to this sign-in's console ttyd (owner-only Unix socket, `-b /console`). The
WebSocket checks Origin (4403), sign-in (4401), owner and switches (4403), and closes 4401 within
5 s of the sign-in ending. No console → 404 / close 4404. Keys through the socket update the
console's last activity.

## GET `/api/v1/me`

Gains `"console": "on" | "off" | "unavailable"` for the owner only (absent for others).
