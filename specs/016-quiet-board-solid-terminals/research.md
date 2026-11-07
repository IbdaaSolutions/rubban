# 016 research: terminal measurements and the board audit

Labels follow Constitution VII: MEASURED (source and date), INFERRED, GUESSED. All measurements were
taken on 2026-11-04 on macOS on Apple silicon, against a throwaway demo service
(`tests/fixtures/board_demo.py`) with its own tmux server, in Chromium with the real GPU
(ANGLE Metal). The real agent runs used Claude Code 2.1.318 in plan mode in an empty temporary folder.
The maintainer's server and projects were not touched. Screenshots from these runs stay outside the
repository because they show host and account names (Constitution X).

## T1. What was run

| Stack | Path |
|-------|------|
| Today | browser iframe → ttyd 1.7.7's bundled xterm (DOM renderer) → service proxy → ttyd → `tmux new-session -t` viewer |
| B | xterm.js 6.0.0 in the page → PTY bridge → the same tmux viewer |
| C | xterm.js 6.0.0 in the page → one `tmux -C` control client per viewer (no tmux drawing) |
| D | ghostty-web 0.4.0 (libghostty-vt as WASM) on either path |
| Herdr core | herdr-core 0.1.17 with its own `HC_SESSION` and scratch XDG folders |

The terminal under test was asked from inside by a probe program (mode reports, cursor reports, width,
flood, full-screen frames, raw input log), so the same questions reach every stack.

**Herdr gap.** Herdr's window (the native renderer and its key handling) could not be driven: window
control was not granted. Herdr rows below are its core's engine answers only. No key-to-pixel, wheel,
copy or resize figure exists for Herdr's window. Not reproduced, so not claimed.

## T2. Results, before

| Measure | Today | B | C | D | Herdr core |
|---------|-------|---|---|---|------------|
| Key to next frame, p50 / p95 (ms, 104 keys, one method) | 26.7 / 33.9 | 26.1–27.3 / 33.3 | 25.4–26.5 / 33.5 | 41–44 / 50 (earlier run) | not measurable |
| Terminal reply round trip, p50 (ms) | 0.03 (tmux answers) | 0.03 | 0.05 | 0.03–0.06 | 0.07 |
| 4 MB flood, program side (MB/s) | 22.8 (tmux absorbs it) | 24–25.6 | 25.2–26.5 | 29–35 | 105 |
| Browser long tasks during flood and frames | not recorded on today | 0 | 0 | 0 | n/a |
| Torn frames at 60 full-screen frames a second | 1 of 237 | 8 of 238 (DOM) | 0 of 237 (DOM) | not sampled | n/a |
| Grapheme width table (emoji, ZWJ, flags, CJK, combining) | correct | correct | correct | correct | correct |
| `TERM` a session sees | tmux-256color | tmux-256color | tmux-256color | tmux-256color | xterm-256color |
| Kitty keyboard query | no answer | no answer | no answer | no answer | answers |

**Latency is not the defect.** The Python proxy, ttyd and tmux add nothing measurable on one machine.
Network latency to a phone is unmeasured. Replacing the renderer or Python for speed has no evidence
behind it.

## T3. The defects, today (MEASURED)

| # | Found | Evidence |
|---|-------|----------|
| F1 | **Shift+Enter sends the message.** tmux has `extended-keys` off, so Shift+Enter and Ctrl+Enter reach the program as a bare CR. With real Claude Code a half-written line was submitted; it replied to "aaa". Alt+Enter works. | Input log; session screen |
| F2 | Keys rewritten on the way: Home/End become `ESC[1~`/`ESC[4~`; focus events never arrive. | Input log, today versus C |
| F3 | No scrollback in the terminal. xterm sits in the alternate screen with an empty buffer. A wheel goes to tmux copy mode, whose first notch moves nothing, and shows tmux's own `[20/1900]` marker. The first key after is held by `scrollKeys.ts` and a `leave-scroll` request. | `baseY` 0, `pane_in_mode` 1 |
| F4 | Drag selection never reaches the browser's clipboard. It lands in a tmux buffer on the host. | `show-buffer` versus `clipboard.readText()` |
| F5 | tmux's status line occupies a row inside the terminal, in tmux's green. On a phone it prints garbage after a redraw. | Screenshots |
| F6 | A socket loss shows ttyd's own overlay, "Press ⏎ to Reconnect": English only, serif, and asks a phone for a key its keyboard may not be showing (Constitution XI). | Phone screenshot |
| F7 | Crossing a layout breakpoint destroys the iframe and reconnects. 2 of 6 resizes reloaded the terminal. | Frame marker lost |
| F8 | The terminal gets 68 columns at 1440 px wide, because a drawer shares the screen with three other columns. | `term.cols` |
| F9 | The Nerd Font glyphs of a user's status line draw as empty boxes (no font ships them). Herdr shows them. | Screenshots; Herdr screenshot from the maintainer |
| F10 | Phone: ⇧Tab and ← overlap in the key bar. | Phone screenshot |
| F11 | The upstream proxy task can raise `ConnectionClosedError` into the service log when ttyd dies. | Demo log |

Not reproduced: lost keystrokes in normal typing (104 of 104 arrived on every stack), rendering stalls.
One tmux server loss happened during a kill test that used a broad process match; the cause was not
isolated, so it is not listed as a defect.

## T4. Options

| Option | Fixes | Cost and risk |
|--------|-------|---------------|
| A. Tune ttyd in its iframe | F5, F10, part of F1 | xterm stays at ttyd's 2024 build. F3, F4, F6, F7 stay. |
| B. Own xterm 6 + plain tmux attach | F5–F10; F1 by mapping Shift+Enter to ESC CR | F2 and F3 stay: tmux still redraws and owns the wheel. `extended-keys` is a server option on the user's own tmux, so Rubban must not set it. |
| **C. Own xterm 6 + tmux control mode** | F1–F10, and `scrollKeys.ts` and `leave-scroll` go away; ttyd stops being a dependency | New bridge code. Reattach must rebuild modes and the screen. Slow-viewer flow control is new work. Needs a narrow R5 exemption. |
| D. ghostty-web 0.4.0 | As B or C | Measured slower in key-to-frame; young API (MIT, 75 open issues); no gain shown. |
| E. Replace tmux | Everything | Breaks "reach every session without Rubban" (Principle VI). Rejected. |

Recommendation: **C**, ranked C → B → A → D → E; Codex independently ranked it the same.

### Open proofs for C (none shown yet)

- P1. Seed ordering: output arriving between the screen capture and the stream must be neither lost nor
  doubled, under sustained output.
- P2. Reload during the alternate screen. Mode restore was shown on one reload (bracketed paste, mouse any,
  SGR restored; Shift+Enter multi-line afterwards). The main buffer behind the alternate screen is not restored.
- P3. A slow phone: bounded queues, `%pause`, visible resync, no growth without limit.
- P4. OSC 52: Claude Code's own selection did not reach the clipboard in the one run tried. Unresolved then; resolved below, in the results table.
- P5. Several viewers at different sizes, and a native `tmux attach` beside them.
- P6. Hook ingest delay during a flood through the bridge.

### Found while building C: a tmux server crash (MEASURED 2026-11-04, tmux 3.7c)

A control client on a grouped session with `destroy-unattached` can segfault the tmux server when it leaves, which
ends every session on that server. Closing 2–4 viewers at once lost the server at the first cycle, idle and under
flood. INFERRED from tmux's `-vv` log, source not read: tmux destroys the session of a client still leaving.

Designed out: viewers use a named `rubview_<hex>` session with no `destroy-unattached`. The close order is stdin,
wait for the client, then `kill-session`; the service sweeps orphans at start. 240 abrupt open-and-close cycles
through the real bridge lost no server and added no crash report.

Not closed: `rub attach` still uses `destroy-unattached` (60 native cycles lost nothing). If the service is
SIGKILLed during output, the control client stays alive until the next service start, and a `kill-server` before
that wedges that server. Not reported upstream yet. tmux 3.6, the recorded minimum, is not measured yet.

### Decided while fixing: no re-seed on a size change (MEASURED 2026-11-04)

A program that does not redraw, with a full screen, history and its cursor mid-screen, diverges from tmux when the
terminal grows (40 of 40 rows, on a built test). A debounced re-seed cures it (0 rows at 7 sizes), but on a 8,000-line
log with the reader at line 1000 it cuts the browser's scrollback from 7,971 lines to 1,971 with tmux's default
history, and moves the reader to the bottom, for every viewer, on every size change. Left out: few programs gain and
every resize would lose. The board's own banner no longer resizes the terminal, which removes the common trigger. A
repaint of the screen rows only kept scrollback but still differed at two sizes and lost one line under flood.

### What carries over from Herdr, and what does not

| Herdr technique | Carries over? |
|-----------------|---------------|
| One process owns the terminal state; viewers receive it and survive a detach | Yes in effect: tmux owns it, and control mode gives raw bytes rather than a repaint |
| libghostty-vt native engine with a native renderer | No. A browser runs xterm.js or WASM; the WASM build measured slower here |
| Kitty keyboard from a terminal that says it supports it | Partly. Sessions see tmux as their terminal, so the board sends the CSI u forms programs accept, measured for Shift+Enter |
| Clipboard forwarding from the terminal to the host | Yes through the browser's clipboard, subject to browser permission and P4 |
| Per-client frame diffs over its own protocol | No need: xterm.js coalesces at the frame rate and showed no long tasks |
| Agent status from a screen snapshot with explicit gates | Rubban's hooks stay the source (Principle V); unchanged |
| Spaces and agents in a quiet sidebar, thin pane head, small status bar | Yes, as our own design |

## T5. Results, after (MEASURED)

Measured 2026-11-04 by the new board and bridge, same machine, same demo fixture, Chromium with the real GPU
(ANGLE Metal), tmux 3.7c, Claude Code 2.1.318 (haiku, plan mode, empty temporary folder, scrubbed environment).
The harnesses and raw results stay outside the repository. Three real turns reached the model: Ctrl+Enter sent one
(see F1) and bash-mode `!` input sent two (Claude Code answered them). No Shift+Enter try reached the transcript.

### Before and after, against T2

| Measure | Today (T2) | After |
|---------|-----------|-------|
| Key to next frame, p50 / p95 (ms, 104 keys, T2's method, emulated DPR 2) | 26.7 / 33.9 | 25.8 / 33.3; a second run 27.1 / 33.3 |
| The same at DPR 1; at a real scale of 2 | not recorded | 25.9 / 33.9; 26.0 / 33.5 |
| Terminal reply round trip, p50 (ms) | 0.03 | 0.04 |
| 4 MB flood, program side (MB/s) | 22.8 | 28.1; sustained 10–25 s: 26–31 |
| Browser long tasks during flood and frames | not recorded | 0 (probe run, and 10–25 s floods) |
| Torn frames at 60 full-screen frames a second | 1 of 237 | 0 of 239 (DOM fallback, by DOM rows); WebGL has no DOM rows: 3 of 239 by reading xterm's buffer at frame time, a proxy, not pixels |
| Grapheme width table | correct | correct |
| `TERM` a session sees | tmux-256color | tmux-256color |
| Kitty keyboard query | no answer | no answer |
| Columns at 1440×900 | 68 | 147 (53 rows) |
| Reconnects across 6 resizes | 2 | 0 |
| Controls on a session page, desktop (T2's audit selector, demo with 12 sidebar rows) | 45–54 | 39–46, of which 32–33 in the sidebar |
| Controls on a session page, phone | 18–30 | 9–16 |

### Success criteria

| SC | Target | Measured | Result |
|----|--------|----------|--------|
| SC-001 | Shift+Enter never submits, 10 of 10 | 10 of 10 multi-line in real Claude Code; no marker in its transcript | Pass |
| SC-002 | FR-002 keys match a direct terminal | 85 presses, plus typed `é`, inserted Arabic and `STOP`, identical byte for byte in 4 runs (Mac and non-Mac platform, normal and application cursor keys). Reference: xterm 6 on a bare PTY, not a native terminal. | Pass, with that reference; Alt letters below |
| SC-003 | ≥140 columns, ≥75% | 147 columns; host 79.3%, drawn screen 76.9% | Pass |
| SC-004 | ≥80% of the height on 390×844 | Host 83.3%, drawn screen 81.5%, with the key bar outside it | Pass |
| SC-005 | One sidebar and one 44 px head; ≤25 controls | Sidebar 240 px, head 44 px (a tab strip of 42 px only with two or more tabs). Controls: 39–46 on desktop, 9–16 on a phone | **Chrome passes; the desktop control count fails** |
| SC-006 | Back within 3 s, screen matches | With the browser's `online` event: 23–35 ms (4 of 4). With no such event (server or path drop): 0.74–0.79 s after 1–3 s out, 2.8 s after 20 s, **4.8 s** after 8 s. Real Claude Code, 3 s out: 0.75 s, 0 rows differ, modes equal. Typed-while-down text never replayed, 7 of 7. | **Pass with `online`; fails at worst without it** (back-off cap is 5 s) |
| SC-007 | 0 reconnects, 6 resizes across every width | 0 new sockets, same xterm, at 1279, 1000, 767, 500, 800, 1440; also 0 across the conversation switch and a rotation | Pass |
| SC-008 | Within 10% of 27 ms p50 | 25.8–27.1 ms | Pass |
| SC-009 | Every state, every surface, en and ar, phone and desktop | R9 e2e at 1440 and 390 in English: 15 passed, 1 skipped. Arabic by a script: 12 of 12 rows show word and age and open a panel at both widths, as in English. Not a full run of every state in Arabic. | Pass in English; Arabic partly measured |

### Defects F1–F11

| # | Result | Evidence |
|---|--------|----------|
| F1 | Fixed | SC-001. Shift+Enter sends `CSI 13;2u`, Ctrl+Enter `CSI 13;5u`. Real Claude Code treats that Ctrl+Enter as submit; Alt+Enter and paste stay multi-line. |
| F2 | Fixed | Home/End arrive as `ESC[H`/`ESC[F`; focus events arrive. |
| F3 | Fixed | First notch moved 3 rows; `pane_in_mode` 0; no marker on screen; first key arrives as pressed and returns to the bottom. `scrollKeys.ts` is gone. |
| F4 | Fixed | Drag and Shift-drag reach `navigator.clipboard.readText()`. On the iOS Simulator the device pasteboard held the text (`simctl pbpaste`). Headless Chromium's clipboard did not touch the macOS pasteboard, so the macOS pasteboard itself is not measured. |
| F5 | Fixed | Terminal rows equal pane rows; no status text in the stream. |
| F6 | Fixed | The state line comes from the catalogue, in both languages, and asks for no key. |
| F7 | Fixed | SC-007. |
| F8 | Fixed | 147 columns. |
| F9 | Partly | The subset draws most glyphs; U+F1801 of a real status line still draws as an empty box. |
| F10 | Fixed | 10 keys, 0 overlaps, all at least 44 px, at 360 and 390, both directions. |
| F11 | Fixed | ttyd is gone from `src/`; the service log stayed empty through every run here. |

### Open proofs P1–P6

| Proof | Result | Evidence |
|-------|--------|----------|
| P1 Seed ordering | Holds | `tests/integration/test_view_windows.py`: 6 passed. After a flood through the real bridge, 10 050 numbered lines in the scrollback with 0 gaps. |
| P2 Reload in the alternate screen | Holds | 3 of 3 reloads with real Claude Code: alternate screen, any-motion mouse, SGR and bracketed paste restored, 0 rows differ, Shift+Enter multi-line, about 1 s. The main buffer behind it is now restored too, one row off after leaving the alternate screen (plain program). |
| P3 Slow phone | Bounded; the notice is not seen | A real throttled TCP path (30 and 60 kB/s) under a flood of 700 MB: service RSS flat at 130–162 MB (it then fell), 2–4 resyncs, screen matches at the end. Between `resync` and `live` there are 4–5 ms, so at 60 kB/s the state line never showed in 4 resyncs at a 50 ms poll, and at 30 kB/s it showed for 84 ms (FR-009 "told"). CDP throttling also led to a resync. |
| P4 OSC 52 | Resolved, no change needed | With `set-clipboard external` and `allow-passthrough off` as they are, control mode gives the raw pane bytes. Real Claude Code's own drag selection reached the clipboard, with `TMUX` unset (plain OSC 52) and set (plain and DCS-wrapped, plus a tmux buffer). A plain program's write arrived only while focused; a `?` query got no reply and the clipboard stayed. The earlier failure did not reproduce. |
| P5 Several viewers, native attach | Holds, with two defects below | Tests above, and a real `tmux attach` on a PTY beside two viewers: typing moves the size among all three, viewers follow, the "another viewer" line shows, no socket drops when it leaves. A native client on a grouped session with `destroy-unattached` drops both viewers as it leaves. |
| P6 Hook ingest during a flood | Holds; no worker needed | Hook to live-feed frame, p50 / p95 ms, direct on the ingest socket: quiet 113 / 126, one flood 131 / 135, two floods 143 / 153. Through real `rub-hook`: 152 / 155, 179 / 183, 195 / 199. The flood adds 18–30 ms; the 110 ms floor is there without a flood. |

Renderer: WebGL at DPR 1, and at a real scale of 2 with `--force-device-scale-factor=2` (canvas 2352 px for 1176 CSS px),
Metal through ANGLE. With WebGL refused it starts on the DOM renderer; after a lost context it moves there in about 3 s.

### New findings (MEASURED)

1. **Closing one viewer drops every other viewer of that session** (close code 1013, "Connection lost" for about 0.3 s, a full
   rebuild). tmux sends `%window-close @n` to other control clients when a grouped session goes, though the window still
   exists (reproduced on plain tmux); `_line` in `termbridge.py` takes it as the end. Against FR-008 and FR-009.
2. **iOS Safari, on-screen keyboard over the terminal**: the page stays scrolled by 167 pt, so the head is off screen, the top
   rows are under the status bar and a blank band of 166 pt sits under the key bar. `window.scrollTo(0, 0)` when the viewport
   changes, injected by hand, gave the right layout, and it held while typing.
3. **iOS Safari, sign-in**: its inputs are 14 px and the page was zoomed on focus. The zoom stayed after sign-in: head under the
   status bar, key bar clipped at both ends, its second row under Safari's bar. A fresh tab is correct. INFERRED: the 14 px
   causes it (Safari zooms below 16 px); a fix is not measured.
4. **A taller terminal diverges from tmux for a program that does not redraw**: tmux pulls lines back from history, xterm does
   not. 20 rows differed and the cursor was on row 14 versus 20, until the program scrolls on. Real Claude Code redraws: 0 rows
   at the end, 1–4 rows differ at some intermediate widths. The board's own banner causes this on a drop (2 rows and back,
   which also resizes the session).
5. **tmux 3.7c server crash, new form**: `respawn-pane -k` on a pane with output running and a control client attached ends the
   server. 0 clients: 3 of 3 survive. 1–2 clients: 11 of 12 lost it. `kill-pane`, `kill-window` and SIGKILL of the program
   survive every time (15 of 15 each). Rubban's source does not call `respawn-pane`, so this is for a person's own use; not reported upstream.
   A `respawn-pane` that does not crash leaves viewers' screens stale, since tmux sends nothing. 12 viewer closes under flood
   lost no server.
6. CDP offline does not close an open WebSocket in this Chromium, so T2's offline method is not a drop. A TCP proxy that cuts
   the connection was used for the times above.
7. xterm moves 3 rows per wheel event whatever its size, on the board and on a plain xterm page alike: 30 events of 4 px moved
   94 rows. Trackpad feel on hardware is not measured.

### WebKit (MEASURED; first test on this engine)

iOS 27 Simulator Safari, through a test proxy that added a script to read values: WebGL2 on "Apple GPU" at DPR 3, 46 × 31 on a
402 pt screen. Typing arrived. Key bar bytes correct for all 9 keys in the input log. Swipe moved the scrollback (250 pt, 14 rows).
Select then Copy reached the device pasteboard. Conversation fine. The first tap after leaving Select does not focus; the second does.
Defects 2 and 3 above.

pywebview on macOS (the app's web view family, **not the app**): the terminal opens, WebGL on "Apple GPU", 127 × 46 in a 1280 px
window, a byte through `rubbanTerm` reached the program, xterm selection and board text selection both work.

Playwright's `webkit` is not installed and was not downloaded.

### Not measured

Real iPhone hardware; network latency to a phone; the macOS app itself; a real trackpad; the macOS pasteboard; torn frames in WebGL
pixels; wrapped-line reflow against tmux after a resize; Herdr's window; tmux 3.6; every state in Arabic through R9.

Hand checklist for the macOS app: open a terminal; type, Shift+Enter, type; drag to select and paste elsewhere; Shift-drag in Claude
Code; scroll with the trackpad; close the window and reopen; check the title bar's controls do not cover the sidebar head.

## L1. Layout measurements, today (MEASURED)

Rectangles from the running board at 1440×900 and 390×844.

| Surface | Fixed chrome | Left for the session |
|---------|--------------|----------------------|
| Desktop, thread | Top bar 56, icon rail 72, left pane 320, tabs 42, head 74, tool strip about 50, footer 37 | 1048 × about 500 px before the composer; the terminal drawer then takes 40% of the width |
| Phone, thread | Top bar 56, head 55, status strip 45, composer about 70, bottom tabs 57 | about 560 of 844 px |

Visible controls on one screen: 46–55 on desktop session pages, 18–30 on a phone.

No element uses CSS `position: sticky`; the always-visible pieces are grid tracks and `overflow` panes, so the
audit in `spec.md` is by component.

## L2. Truthful state with less on screen

Principle V says a state must be traceable to its source and age. It does not say always expanded (INFERRED from
its text; Codex read it the same way). Precedent: the permission-mode badge already discloses on press
(`Thread.tsx`). See `spec.md` FR-020 to FR-024 for the design, which needs **no amendment** and makes R9 stricter.

## Versions (checked upstream 2026-11-04)

`@xterm/xterm` 6.0.0 (MIT, released 2025-12-22), `@xterm/addon-webgl` 0.19.0, `@xterm/addon-fit` 0.11.0,
`@xterm/addon-unicode-graphemes` 0.4.0, `@xterm/addon-clipboard` 0.2.0 (all MIT), ghostty-web 0.4.0 (MIT),
ttyd 1.7.7 (2024-03-30, the latest release), tmux 3.7c installed, minimum recorded 3.6.
