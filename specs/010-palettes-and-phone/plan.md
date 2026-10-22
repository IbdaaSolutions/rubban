# Implementation Plan: Palettes and a phone board that works

**Branch**: `010-palettes-and-phone` | **Date**: 2026-10-21 | **Spec**: [spec.md](spec.md)

## Summary

- **Palettes:** three palettes (Ember, Slate, Tide), each with light and dark, built on one token contract. `data-palette` on `<html>` selects the palette, beside the existing `data-theme`. The palette is saved per user (schema v16, `user.palette`) and chosen from swatches in the account menu and in Settings.
- **Phone layout:** the phone layout folds everything that isn't conversation into compact controls and bottom sheets. It steps aside for the keyboard.
- **Terminal on a phone:** the terminal gains a key bar and text size, and every unavailable control says why on a press.

## Technical Context

- **Service**: Python 3.14, FastAPI, sqlite3. Changes:
  - one column on `user`, with schema v15 → v16;
  - GET and PATCH `/api/v1/me` gain `palette`.
- **Board**: React 19, Vite, TypeScript. Changes are in the theme tokens, Header (account menu), Settings, Thread, StatusBar, Composer, SavedPrompts, TerminalHost, Queue and Modal (sheet variant).
- **Terminal**: ttyd is served same-origin through `/term/<card>/` in an iframe (`TerminalHost.tsx`), so the board can reach the iframe's `window`.
  - **MEASURED 2026-10-21 (T020)**, on the demo with `--terminal`, Homebrew ttyd, in Chrome:
    - the iframe window exposes `term` (xterm), with `input()` and `paste()`;
    - `term.input("…", true)` reached the session: an echoed line appeared in the pane;
    - setting `term.options.fontSize = 18` and then dispatching `resize` on the iframe window refitted it from 45 to 36 columns.
  - The key bar uses `term.input(seq, true)`, and the text size uses `options.fontSize` plus `resize`.
  - The key bar and the text size need no new service route. FR-020 adds one: POST `/api/v1/cards/{id}/terminal/leave-scroll` (see Scrollback below).
  - If `term` is missing (another ttyd build), the key bar and size control are not shown, and the terminal still works.
  - **Renderer, MEASURED 2026-10-21 (T033)**: ttyd 1.7.7 (Homebrew), its own page `/term/<card>/` on the demo with `--terminal`, Playwright Chromium 156 and installed Chrome 155, frame 360 × 740 at device pixel ratio 1 and 2, and 2 and 3 with `isMobile` and `hasTouch` (390 × 844 for 3). The xterm buffer was read through `window.term`, the `.xterm-screen` was screenshotted, and pixels away from the background were counted in the rows the buffer holds text in (tmux's status line left out).
    - ttyd's client has all three renderers, `webgl` by default. It takes `-t rendererType=dom|canvas|webgl` and falls back webgl → canvas → dom when one fails to load.
    - `webgl` (default): text draws at ratio 1 but not at ratio 2 or 3, in both browsers. The buffer holds the text, but the WebGL canvas keeps a ratio-1 backing (328 × 720 next to a 656 × 1440 link layer), and only coloured cells such as the status line show.
    - `canvas`: every layer keeps a ratio-1 backing at ratio 2, so the text comes out magnified and the right side and status line are cut off.
    - `dom`: text draws correctly at ratios 1, 2 and 3 in both browsers. The DOM rows hold the buffer's text, and the counted pixels grow with the ratio (835 at ratio 1, 2792 at ratio 2).
    - Chosen: `-t rendererType=dom` in `terminal.py` `_spawn`, beside `fontSize=14` (`TERMINAL_RENDERER`). This depends on the environment: a desktop Retina Chrome drew WebGL text, so the default cannot be relied on.
- **Scrollback (T064, FR-020)**: `mouse on` is set as a SESSION option, never `-g`, in the same tmux command that creates the session. This covers every `rub_` session `create_session` makes, partner-server sessions included, and each viewer's grouped session from `view_argv`. A ttyd client is attached to that viewer session and follows ITS options, not the grouped `rub_` session's. The user's other sessions and their tmux.conf are untouched. Covered by integration tests in `tests/integration/test_tmux_driver.py` and `tests/integration/test_view_windows.py`. The demo needs nothing extra: it creates sessions through `create_session`, and its terminal goes through `view_argv`.
- **Typing after a scroll (FR-020)**:
  - **MEASURED 2026-10-21, tmux 3.7c**, a private server (`-L`, `-f /dev/null`), a session running `cat` with `mouse on` as a session option, and a real client attached through a pty to a grouped viewer session (as `view_argv` makes):
    - an SGR wheel-up report from the client puts the pane in copy mode (`#{pane_in_mode}` 1, `#{pane_mode}` `copy-mode`);
    - a typed `x` then stays in copy mode and never reaches `cat`; `q` leaves copy mode and reaches nothing either;
    - `send-keys -t <pane> -X cancel` leaves copy mode; out of a mode it exits 1 with "not in a mode" and sends nothing;
    - the default tables: `copy-mode` binds `q`, `Escape` and `C-c` to `cancel` (Enter unbound, so swallowed); `copy-mode-vi` binds `q` and `C-c` to `cancel`, Enter to `copy-pipe-and-cancel`, Escape to `clear-selection`. None of the four reaches the program while the pane is in copy mode.
    - Copy mode is per pane, and a viewer session shares the `rub_` session's panes, so `={session}:={window}` is the pane every viewer sees.
  - **MEASURED 2026-10-21, ttyd 1.7.7** (Homebrew; its served client read from the page, and in Playwright Chromium on the demo): `window.term` is xterm's `Terminal` with public `attachCustomKeyEventHandler`, `attachCustomWheelEventHandler`, `input(data, wasUserInput = true)` and `modes` (`applicationCursorKeysMode`). ttyd sets no custom key handler of its own. A handler returning false on keydown makes xterm drop the key; `preventDefault` stops the keypress and the text input after it.
  - Copy mode's key tables are the whole server's, and Rubban's sessions run on the user's own server, so no key binding or global option is changed. Instead (`board/src/app/scrollKeys.ts`, `tmux.leave_copy_mode`, route POST `/api/v1/cards/{id}/terminal/leave-scroll`: signed in, CSRF, the terminal's own authorisation, only the launch's own tagged session, only while in copy mode; a partner shell's launch is refused with 404, as for every card action (007 W6), so there the key goes on as pressed):
    - a wheel-up or a swipe over the terminal arms the gate; the first key after it is held, the route is called, and then the held keys are typed through `term.input(data, true)`;
    - when the answer is `left: true`, a held Enter, Escape, `q` or Ctrl-C is dropped (see the tables above); otherwise every held key is typed as pressed;
    - keys it cannot reproduce byte for byte (composition, dead keys, Alt or Meta chords, function keys) are never re-made: they go on as pressed, and the pane is still taken out of copy mode;
    - the phone key bar goes through the same gate.
  - Tests: `tests/contract/test_ws_security.py` (the route), `tests/safety/test_launch_modes.py` (the exemption), the scroll-gate unit tests in `board/tests/unit/live-refresh.test.tsx`, and the e2e "after a wheel, a typed letter leaves copy mode and reaches the session" (wide).
- **Permission mode (T060, FR-021)**:
  - **MEASURED 2026-10-21, Claude Code 2.1.306**, `claude -p --model=haiku` in a throwaway folder, with `--settings` hooks that recorded only the event, the payload's top-level key names and `permission_mode`. No payload was kept.
    - Runs: no flag, and `--permission-mode` set to `manual`, `plan`, `acceptEdits`, `auto` and `dontAsk`. `bypassPermissions` was not run (IV).
    - Top-level `permission_mode` is on UserPromptSubmit, PreToolUse, PostToolUse and Stop, and is absent from SessionStart and SessionEnd. This matches 002 research F8 on 2.1.304.
    - The value is the mode's name: `default` (with no flag and with `manual`), `plan`, `acceptEdits`, `auto` and `dontAsk`. The maintainer's "auto mode on" is `auto`.
    - Other key names seen:
      - every event: `cwd`, `hook_event_name`, `session_id`, `transcript_path`;
      - SessionStart: `source`;
      - UserPromptSubmit: `prompt`, `prompt_id`;
      - PreToolUse: `effort`, `prompt_id`, `tool_input`, `tool_name`, `tool_use_id`;
      - PostToolUse: the PreToolUse keys plus `duration_ms` and `tool_response`;
      - Stop: `background_tasks`, `effort`, `last_assistant_message`, `prompt_id`, `session_crons`, `stop_hook_active`;
      - SessionEnd: `prompt_id`, `reason`.
    - The status line did not run under `-p`. Its input, measured interactively on 2.1.306 (008 research U1), has no permission-mode field, so the hooks are the only source.
    - INFERRED, not measured: a Shift+Tab switch mid-session shows at the next hook, because each hook reports the mode current then.
  - **Result**: the mode is carried. It already flowed hookfwd → ingest → `launch_record.permission_mode`/`permission_mode_at` → the conversation JSON (002). The card JSON now has the same object: `permission_mode: {value, source: "hook", at, age_seconds}`.
    - It is all null before any hook reports one, and while the card is offline.
    - The source is `"hook"`, as on the conversation. Which event reported it is not stored.
    - Nothing reads it to press a key or switch a mode (IV). A contract test checks that every `*_block_reason` is unchanged by it.
- **Keyboard detection**: `window.visualViewport` resize. INFERRED; confirmed in Chrome device emulation, and on a device by the maintainer.
- **Testing**:
  - pytest for the preference and migration;
  - vitest for the palette switch, folding and key bar;
  - Playwright at 390 × 844, 390 × 500, 844 × 390, 768 and 2000, with axe for every palette × mode.

## Constitution Check

| Principle | How this plan meets it |
|---|---|
| I, II, VI, VIII, X | No change in reach: one column on the board's own DB, and an authenticated route that already exists. |
| IV | Key bar: one key per press, into the terminal the user opened. It never answers anything itself. The phone composer keeps the permission-pending block. Scroll gate (FR-020): after a wheel-up or swipe the first key is held, POST `.../terminal/leave-scroll` cancels copy mode only while that launch's own Rubban pane has `#{pane_mode}` = `copy-mode` (`send-keys -X cancel`, a copy-mode command, never a key), then the held keys are typed as pressed. When the answer is `left: true`, a held Enter, Escape, `q` or Ctrl-C is dropped, as copy mode would have used it only to leave: replayed, an Enter pressed to "get back" could accept a permission dialog out of view. Keys the gate cannot reproduce exactly are never re-made. R5's key scanner exempts exactly that one `-X cancel` form in `launch/tmux.py`. |
| V | The folded status line shows stale or unknown, and the sheet shows each reading's source and age. |
| XI | New strings go in every locale. The sheets and key bar use logical properties. The terminal stays LTR. |
| XII | Every palette is checked for AA by axe and by a contrast script over the token pairs. Touch targets stay 44 px. No horizontal scroll at 360. |

## Design: palettes

One token contract for all palettes, extending what 006 introduced:

- `--chrome`, `--bg`, `--rail`, `--surface`, `--raised`, `--sunk`, `--strip`, `--panel`, `--hover`;
- `--line`, `--line-strong`, `--control-line`;
- `--ink`, `--ink-soft`;
- `--accent`, `--accent-ink`, `--accent-soft`, `--focus`;
- `--attention`, `--attention-bg`, `--error`, `--error-bg`;
- `--msg-agent`, `--msg-lead`, `--msg-mine`, `--msg-mine-line`;
- `--lane-*`, `--id-*`, `--shadow`, `--panel-shadow`;
- **new:** `--brand` (the wordmark mark) and `--selected-rule`.

### Ember (default): graphite, orange accent

The planes are neutral, with no hue, so colour means something wherever it appears.

**Dark anchors:**
- planes: chrome `#0f1012`, bg `#16181b`, rail `#1d2024`, surface `#25292e`, raised `#2f343a`, panel `#2a2f35`, strip `#1a1d21`, hover `#363c43`;
- lines: line `#454b53`, line-strong `#626973`;
- ink: ink `#f2f0ed`, ink-soft `#b6bac0`;
- accent: accent `#ff8a3d`, accent-ink `#1c0d02`, accent-soft `#4a2b16`, focus `#7db3ff`;
- attention (needs you): `#f5c84b` gold, on `#3a3014`;
- error: `#ff6b6b`.
- Lanes:
  - working `#6ea8ff` (blue);
  - waiting `#f5c84b` (gold);
  - ready `#5fd38d` (green);
  - idle `#9aa1a9`;
  - offline/unknown `#80868d` (dashed or icon).
- Messages:
  - mine: `#2b2f3d` with an accent rule;
  - lead: `#2a2620` (warm);
  - agent: the surface colour.

**Light anchors:**
- planes: chrome `#e2e0dc`, bg `#efeeeb`, rail `#f8f7f5`, surface `#ffffff`, raised `#f3f2ef`, panel `#ffffff` with a shadow, strip `#e9e7e3`;
- lines: line `#c4bfb8`, line-strong `#958f86`;
- ink: ink `#1b1a18`, ink-soft `#55514b`;
- accent `#c2410c` (AA on white);
- attention `#8a6100` on `#fff3c4`;
- working `#1f5fd1`, ready `#1d7a43`.

### Where orange goes (Ember)

Orange appears in:
- the brand mark;
- the primary action (Send, Save);
- the active tab or nav item and the selected row's start rule;
- links;
- the context meter fill;
- the selected palette's check.

It never marks state: "needs you" is gold with a flag icon.

### Slate: cool blue-grey, orange for what needs you

- planes: blue-grey (dark bg about `#141a22`, with clear steps);
- accent: blue `#5b9cff`;
- **orange `#ff8a3d` is the attention colour**, so needs-you rows, permission cards and the header count are orange;
- working is violet `#a78bfa`, so it never collides with the blue accent.

### Tide

The 006 tokens as they are, mapped into the contract.

### Mechanism

- **CSS:** `:root[data-palette="ember"]` plus the light and dark selectors, as today.
  - Ember also sits on bare `:root`, so a missing attribute falls back to it.
  - `@media (prefers-contrast: more)` raises `--line` to `--line-strong` in every palette.
- **Board:** `theme.ts` gets `applyPalette(p)`.
- **Header:** the account menu gets a "Palette" group of three swatch buttons (`aria-pressed`, with a check icon).
- **Settings:** shows the same group.

## Design: phone (< 48rem)

| Today | Phone after |
|---|---|
| Full status bar above the messages (≈150 px) | One line, `.status-fold`: the context meter, the model, and a stale or unknown flag. A press opens a sheet with every reading, its source and age, plus Compact and Restart. |
| Conversation notice (≈80 px) | An ⓘ button in the thread head that opens the notice as a sheet. |
| Thread head subtitle (truncated) | Dropped. Its items go into the ⋯ sheet. |
| Lead team strip | One row (40 px) that scrolls on its own. |
| Composer: three rows plus a hint | One row: ⚡ (saved prompts, as a sheet), 📎 attach, an auto-growing box (up to 40vh), Send. The reason line appears only when there is a reason. No keyboard hint on `(hover: none)`. |
| App header and bottom tabs always shown | Hidden while the box has focus and `visualViewport.height < innerHeight − 120`. |
| ⋯ menu and account menu as dropdowns | Bottom sheets: Modal with `variant="sheet"`, max-height 85dvh, scrollable. |
| Unavailable reason only in `title` | On `(hover: none)`, a press on an `aria-disabled` control opens a small note with the reason: one shared `showWhy()` and a `<WhyNote>` (in a Modal, its `.why-note-slot`). |
| Home rows with two icon buttons each | Text only, full width. The actions are in the opened item. Retry goes on its own line. |
| Header count 4 vs tab badge 6 | One selector for both; T030 finds which set each counts. |

### Terminal on a phone

- **Top bar:** Close, plus A− and A+ (font size 11–20, stored in `localStorage` per device, wrapped in try/catch). The Ctrl+] hint is hidden on touch.
- **Key bar:** pinned above the keyboard, using `visualViewport`. Its keys are Esc, Tab, ←, ↑, ↓, →, Ctrl‑C and ⏎. Each sends one sequence: `\x1b`, `\t`, `\x1b[D`, `\x1b[A`, `\x1b[B`, `\x1b[C`, `\x03`, `\r`.
- **Sizing:** after a font change, the board calls the iframe's fit, through ttyd's resize on window resize, by dispatching `resize` to the iframe window.

## Design: deck

FR-018. `board/src/app/deckOrder.ts` decides the order and the roster; `Deck.tsx` and
`AgentTile.tsx` draw it.

- **Tile anatomy:** an `article.tile-card` holds one link (`.tile-link`) to the thread, with the
  name, role, state word, age and source, the last reply's first line (cut, never reshaped) and the
  readings. The terminal and Open in app controls (`.tile-tools`) sit outside the link, so no
  interactive element is nested in another. A tile shows a permission-mode badge when the mode is
  one the board must show (FR-021).
- **Ordering:** `deckRank` gives 0 to needs-you (also waiting on me, rate-limited, failed), 1 to
  working, 2 to the rest. Within a rank the workspace order holds (a stable sort). The team rail
  is not reordered.
- **Roster rule:** an agent is quiet when it is idle, the service's own reason is `no_turn_yet`,
  it has no progress, no message and no mode worth a badge. When `ROSTER_MIN` (3) or more are
  quiet they fold into one row (`.deck-roster`) of name links, with the age and source once if
  they are shared. Below 3 they stay ordinary tiles. Nothing is guessed (V), and an agent with a
  non-default mode badge never folds (IV).

## Design: terminal overlay

FR-019, in `TerminalHost.tsx` with `board/src/theme/app.css`.

- **Choice:** Docked (the drawer beside the thread, or the box over the board between 768 and
  1279) or Overlay, kept per device in `localStorage` (`rubban.terminal.place`, in try/catch,
  default Docked). The phone is unchanged.
- **Overlay:** floats over the thread and its context pane, not modal. The container's background
  is `color-mix(in srgb, var(--terminal-bg) 92%, transparent)` with `backdrop-filter: blur(3px)`,
  so the board shows faintly through it.
- **Text stays opaque:** ttyd's xterm paints its own backdrop behind the text (the DOM renderer
  paints it on `.xterm-viewport`). Because the frame is same-origin, `frameSeeThrough` adds a
  `<style id="rubban-see-through">` to the frame's document that clears that backdrop. Cell colours
  are left alone, so text and cell colours are fully opaque.

## Project Structure

Service files:

```text
src/rubban/store/db.py          v16: board_user.palette TEXT NOT NULL DEFAULT 'ember' CHECK (...)
src/rubban/service/auth/__init__.py  User.palette, update_preferences(palette=)
src/rubban/service/app.py       GET/PATCH /api/v1/me palette, 400 unknown_palette
```

As built (T001–T003): the users table is `board_user`, and `User` lives in
`rubban.service.auth`, not `repo.py`. v16 is an in-place `ALTER TABLE ... ADD COLUMN` (a
constant default and a column CHECK need no rebuild), so existing rows keep their data and read
`ember`; a failing v16 rolls back whole with the other migrations. PATCH `/me`: `palette` is a
string or absent; a non-string is 400 `bad_request`, a string outside `ember`/`slate`/`tide`
(case-sensitive) is 400 `unknown_palette`, checked before anything is saved.

Contract:

- `GET /api/v1/me` returns `palette` (`ember`, `slate` or `tide`). `PATCH /api/v1/me` accepts
  `palette`; an unknown value is 400 `unknown_palette`.
- The header needs-you count now counts every project's needs-you items, the same set as the
  bottom tab's badge. This changes 005's per-project header count.

Board files:

```text
board/src/theme/tokens.css      three palettes × two modes
board/src/app/theme.ts          applyPalette
board/src/app/Header.tsx        swatches; account menu as a sheet on phone
board/src/app/Settings…         swatches
board/src/components/Modal.tsx  variant="sheet"
board/src/components/WhyNote.tsx  reason on press (touch)
board/src/app/{Thread,StatusBar,Composer,SavedPrompts,TeamStrip,Queue,TerminalHost}.tsx
board/src/theme/app.css         phone folding; terminal Overlay
board/src/theme/deck.css        deck tiles and roster (new)
board/src/theme/phone.css       phone and touch styling (new)
board/src/app/deckOrder.ts      deck rank, roster rule (new)
board/src/app/keyboard.ts       keyboard-open detection, header/tabs step aside (new)
board/src/app/needsCount.ts     one needs-you count for header and bottom tab (new)
board/src/app/prefs.ts          preference writer for theme, locale, palette (new)
board/src/app/scrollKeys.ts     wheel scroll-back gate: leaves copy mode on a key (new)
board/src/components/PermissionModeBadge.tsx  mode badge, display only (new)
board/src/components/WhyNote.tsx  reason on press (new)
```

Service and launch, added for FR-020 and FR-021:

```text
src/rubban/service/summary.py   permission_mode on the card JSON (launch_permission_mode, card_permission_mode)
src/rubban/launch/tmux.py       mouse on for the rub_ and viewer sessions; leave_copy_mode()
src/rubban/service/terminal.py  POST /api/v1/cards/{card_id}/terminal/leave-scroll
```

The `i18n/{en,ar}/board.json` catalogues get the new keys.
