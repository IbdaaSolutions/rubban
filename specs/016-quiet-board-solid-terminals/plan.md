# Implementation Plan: Quiet board and solid terminals

**Branch**: `016-quiet-board-solid-terminals` | **Date**: 2026-11-04 | **Spec**: [spec.md](spec.md) | **Research**: [research.md](research.md)

## Summary

Replace the ttyd iframe with the board's own xterm.js 6 and a service-side bridge over one tmux control-mode
client per viewer (research option C). Replace the board's chrome with one sidebar and one thin session head
(spec audit). tmux stays the owner of every session (Principle VI). ttyd stops being a dependency.

## Technical context

- Python 3.14, FastAPI, asyncio subprocess pipes. No new Python dependency. tmux minimum stays 3.6.
- Board: React 19, Vite. New: `@xterm/xterm` 6.0.0, `@xterm/addon-fit` 0.11.0, `@xterm/addon-webgl` 0.19.0,
  `@xterm/addon-unicode-graphemes` 0.4.0 (all MIT, checked upstream 2026-11-04). A symbols font subset for
  FR-012, licence checked before it is added. All recorded in `docs/dependencies.md`.
- The terminal library loads only when a terminal opens (dynamic import), so a phone that never opens one does
  not pay for it.

## Constitution check

| Principle | How it holds |
|-----------|--------------|
| IV Permissions | Input frames carry only what a signed-in person pressed. The bridge sends one fixed form, hex-encoded, to a pane the service chose. R5 gains one exemption for that form in one file and loses the copy-mode one, and the scanner also learns to read `send-keys` inside any string. Nothing else may send. |
| V Truthful state | FR-020 to FR-024. R9 is extended by real interaction. No amendment. |
| VI Real sessions | The viewer is one tmux client among any others. Closing the board leaves the session running. Terminal output is never stored or logged. |
| VIII Security | Same Origin, sign-in, authorisation, tool-off and sign-in-end closure as today. Terminal off by default stays. The browser never sends a command, target or flag. |
| X Private data | Screenshots with host or account names stay out of the repository. |
| XI i18n | All strings in every locale, Arabic composed by `i18n-specialist`. Terminal stays LTR, layout mirrors. |
| XII Accessibility | WCAG AA, touch, phone to desktop, all palettes and Comic/halo settings. |

No amendment proposed. D-04, D-20 and D-36 are amended in `docs/decisions.md`. R5 and R9 profile rows change.

## Terminal design

### Wire contract (one socket, both sides build to this)

Routes keep their paths: `/term/{card_id}/ws` and `/console/ws`. No subprotocol. Query: `cols`, `rows`.

| Direction | Frame | Meaning |
|-----------|-------|---------|
| Browser → service | binary | Bytes the person typed. Max 64 KiB a frame, else closed. |
| Browser → service | text `{"t":"size","cols":n,"rows":m}` | Size wish. Integers, cols 2–500, rows 2–200, else ignored. Any other text is ignored. |
| Service → browser | text `{"t":"reset"}` | Clear the terminal; a screen image follows. |
| Service → browser | binary | Terminal bytes. |
| Service → browser | text `{"t":"live"}` | The image is complete; the stream is live. |
| Service → browser | text `{"t":"size","cols":n,"rows":m,"mine":bool}` | The session's real size, and whether this viewer sets it. |
| Service → browser | text `{"t":"resync"}` | This viewer fell behind and is being rebuilt; a `reset` follows. |

Close codes: 4401 signed out (never retry), 4403 forbidden or tool off (never retry), 4404 session ended (never
retry), 4426 tmux too old (never retry), 1011 failed to start, others retry with back-off.

### Bridge (`src/rubban/service/termbridge.py`)

One `TmuxViewer` per socket: one `tmux -C` client on a named `rubview_<pid>_<hex>` session grouped with the
session, with its own current window, on the right server (main, partner, console). No shell, fixed commands, built only from validated
integers, the service's pane id and hex bytes. Never `destroy-unattached`: that crashed tmux 3.7c (research.md). The
bridge kills the session after its client leaves, and a service start clears what a dead service left; the pid in the
name keeps it from touching another live service's viewers.

- **Seed boundary (P1).** One line on the same client: `display-message -p` of size, cursor and mode formats, then
  `capture-pane -p -e` of history and the screen. tmux is single-threaded and keeps notifications and command
  replies in one ordered stream, so `%output` before the capture's `%end` is already in the image and is dropped;
  what follows it is new. Verify under sustained output with a counter program.
- **Rebuild (P2).** Reset, history and main screen, `?1049h` plus the alternate screen when on, cursor, then modes
  from tmux's formats. Each mode is taken from tmux and restored explicitly.
- **Replies.** tmux answers a program's terminal queries, so the board's xterm must not: parser handlers swallow
  its DA, DSR, DECRQM, XTVERSION and colour query replies. Anything the person typed still goes through.
- **Backpressure (P3).** `refresh-client -f pause-after=<s>`; parse `%extended-output`, `%output`, `%pause`,
  `%continue`, `%layout-change`, `%exit`, `%begin/%end/%error`. A byte-bounded queue per viewer. On overflow or
  `%pause`: drop the queue, send `resync`, re-seed, continue. Never `off` a pane. The browser side closes and
  reconnects if xterm's own pending writes pass a limit.
- **Input (FR-017, FR-018).** Binary frames become `send-keys -t <pane> -H <hex>`, chunked. Session checked on each
  frame. One function builds this line, in `launch/tmux.py`.
- **Size (FR-010, P5).** A per-window registry knows the viewer that typed last. It holds the size; other viewers'
  clients carry `ignore-size` and show the real size from `%layout-change`. Typing moves the role. A native client
  that types becomes latest through tmux itself; viewers follow its size. Server-wide options stay untouched.
- **Load (P6).** Async pipes, bounded chunks, no blocking call on the loop. Hook ingest delay is measured during a
  flood. A worker process is added only if that measurement says so.

`terminal.py` keeps its route checks and drops `_Ttyd`, the HTTP proxy, `leave-scroll`, `TERMINAL_RENDERER` and
`TERMINAL_THEME`. `console.py` uses the same bridge with its own owner rules and server. `view_argv` stays only if
something else needs it. `ttyd` leaves `versioncheck`, `readiness`, `live`, `cli/session.py`, README and docs; the
terminal's availability now means tmux, so the `missing` state is removed where nothing can cause it.

### Board (`board/src/app/terminal/`)

- `terminalStore.ts`: one live terminal per key (card id or console), outside React: the xterm instance, a stable
  host element, the socket, reconnect state. Survives layout changes, switching to the conversation, and remounts
  (FR-008). Dropped on close, on sign-out, or a moment after its session's page is left.
- `TerminalSurface.tsx`: attaches the host element wherever it is shown, fits, reports state.
- Renderer: WebGL when it works, DOM on failure or lost context (a real check at device pixel ratios 1 and 2, plus
  Safari; research final.json shows both drawing at both ratios).
- Keys: Shift+Enter and Ctrl+Enter as `CSI 13;2u` and `CSI 13;5u`; everything else as xterm sends it.
- Wheel: xterm's own scrollback, or the program's when it asks for the mouse. First key returns to the bottom.
- Copy: selection to the clipboard on selection end, on a user gesture. Shift-drag selects under a capturing program.
  Phone: a Select action in the key bar turns touch into selection and offers Copy. OSC 52: write-only, while focused
  (FR-006); P4 is resolved or the limit documented.
- Reconnect: state line from the catalogue over the terminal, input disabled while disconnected and nothing queued,
  back-off 0.25 s to 2 s, immediate on `online` and `visibilitychange`.
- Size: fit when this viewer holds the size; otherwise scale down or letterbox and say so, with "Use my size" being
  simply typing.
- Keep from 010 and 014: font size, palette grounds, opacity, Overlay and Floating, phone key bar (D-36) with
  `term.input(data, true)`. `scrollKeys.ts`, iframe code and `leave-scroll` client go.

## Layout design

Mockups: the published proposal. Components:

- `Sidebar.tsx` (replaces `Header`, `IconNav`, `AppFooter`, `BottomTabs`, the tabs in `LeftPane`): brand and search,
  Needs you group, spaces and projects, agents with the lead first and the open conversation's agents under it,
  history control, Overview under the brand name, foot menu (Usage, Spaces, Projects, Settings, Users, console, versions, connection,
  account, sign out), collapse remembered per device. On a phone it is a drawer opened from the head's menu button
  with a badge.
- `AgentRow`: shape + word + age; the state is a button opening source and age (FR-021). Stale, unknown, missing,
  disconnected always visible.
- `SessionHead.tsx` (replaces thread head, tool strip, `StatusBar`): one 44 px line: menu (phone), name, word +
  source + age, lock and non-default mode at rest, conversation/terminal switch, overflow menu with every moved tool.
  The context meter surfaces at its threshold.
- `Thread.tsx` keeps the conversation and composer. Terminal shares the same main area; both stay mounted.
- `ContextPane` stops being a column: files, plan, partner and record open through the existing dialogs (`FileDialog`,
  `ToolDialog`). Tab strip only with two or more open.
- Permission card sits over the session, all Principle IV checks unchanged. `NeedsYouOverlay` keeps its route.
- Routes do not change, so old links work. `More` goes; its route lands on Overview (the Home page).
- `Banners`: connection lost, usage at limit, version below minimum surface with no action (FR-032).
- Second go. Side by side (FR-036): `splitPanes.ts` holds up to three more agents per project per device, not on a phone;
  each pane is that session's own terminal and viewer; `Thread.tsx` lays them out. tmux's own splits are not used. The
  sidebar's Conversations section lists each open conversation with its agents (FR-037); Agents lists the rest.

- Overview: tiles (what needs you, what runs, plan usage), the Needs you and Running now lists while they have something
  to show, then the projects with their open conversations beside the latest replies. `GET /api/v1/replies?project=…`
  (signed in, read only): the newest 5 replies across the named projects, each with its conversation, cut to 200 characters, inside each project's retention, from at most 20 recently active conversations per project. A project's open conversations load when its card comes into view.

## Test plan (lean)

Few tests, in existing files, per the project's rule. No break-the-code proofs, except the profile's known-bad rows.

- `tests/integration/test_view_windows.py` (renamed cases, real tmux on a private server): seed then counter stream has
  no gap or double; input hex reaches the pane; slow viewer resyncs with a bounded queue; two viewers size by last typist.
- `tests/contract/test_ws_security.py`, `test_console_api.py`: Origin, sign-in, ended sign-in, junk text ignored, oversized
  frame closed, partner tool-off.
- `tests/safety/test_launch_modes.py`: R5 exemption, including `send-keys` inside any string.
- `board/tests/e2e/board.spec.ts`: terminal main path; R9 interaction on sidebar rows; layout per width; existing specs
  updated for the moved controls. `board/tests/unit/`: store reconnect never replays input.

Measured, not left as tests: before/after table, 10 real Claude Code Shift+Enter tries, key-to-frame.

## Order

1. Terminal: Python bridge and board terminal in parallel, built to the wire contract.
2. Layout on top, one board agent.
3. i18n: Arabic composed; parity.
4. Proofs P1–P6, measurements, screenshots, profile checks, CI rehearsal, one review.

## Project-profile changes

- R5 row: exemption text; `key_sends` also reads strings.
- R9 row: FR-020 to FR-022 by interaction.
- Files added by 016 listed under Domains.
