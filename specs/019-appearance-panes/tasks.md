# Tasks: Appearance page and resizable panes

**Input**: [plan.md](plan.md), [spec.md](spec.md), [research.md](research.md),
[data-model.md](data-model.md), [contracts/device-look.md](contracts/device-look.md),
[quickstart.md](quickstart.md)

**Legend**: `[P]` can run in parallel (different files, no open dependency). `[V]` run the fast
checks for the touched domain after it (commands: the akhiq Project profile in
`.claude/skills/akhiq/SKILL.md`). `[G]` phase quality gate (every profile check for the changed
domains, plus the repo-wide checks). `[X]` was done in the runnable preview the maintainer steered
before this plan (research, "What the runnable preview already settled").

**Tests**: few, in existing per-area files (CLAUDE.md). Each test task names its file.

## Phase 1: Setup

- [X] T001 Add lowlight 3.3.0 and highlight.js 11.11.2, pinned exactly, in board/package.json and board/package-lock.json (D-47)
- [X] T002 Record D-47 (syntax colouring through lowlight) in docs/decisions.md
- [X] T003 [V] Record D-48 in docs/decisions.md, dated 2026-12-07: the session head's switch has three places (Conversation, Terminal, Both); Both is Docked-only and offered only when the thread body is wide or tall enough; the terminal stays one switch away. Amends D-43 and D-20; add the "Amended 2026-12-07 (019, D-48)" note to both rows; no constitution amendment (research R9)
- [X] G001 [G] Phase 1 quality gate

## Phase 2: Foundational

- [X] T004 Device stores with storage-event sync and try/catch in board/src/app/deviceLook.ts (conversation width, message style, sidebar width, Both split, resetLayout)
- [X] T005 Apply the device look before first paint in board/src/main.tsx
- [X] T006 One resize handle, board/src/components/Divider.tsx: separator role, orientation, value, valuetext; arrows following direction, Shift big step, Home/End, Enter and double-click reset; pointer capture with onLive/onChange
- [X] T007 [V] Add the remaining device stores to board/src/app/deviceLook.ts, each with an `apply*` that sets or removes its `<html>` attribute (contracts/device-look.md): `rubban.look.column` (`default`|`narrow`|`wide`, `data-column`), `rubban.look.text` (`default`|`small`|`large`|`larger`, `data-text`), `rubban.look.density` (`comfortable`|`compact`, `data-density`), `rubban.look.motion` (`system`|`reduce`, `data-motion`); unknown values fall back to the default; apply all four in board/src/main.tsx; make `useWindowRem` also update when the text size changes (not only on window resize), so the sidebar and Both limits follow a new text size at once; fix `resetLayout` so it resets every `rubban.both.<encoded user>:*` in storage by rewriting its JSON to ratio 0.5 and `row` while keeping `on` (also for projects not visited this visit), and also resets the in-memory Both stores when storage is off
- [X] T008 [V] Theme rules in board/src/theme/tokens.css: `data-column` narrow 48rem / wide 72rem (no effect under `data-conversation="full"`); `data-text` root font size 93.75% / 112.5% / 125%; `data-density="compact"` lowers `--space-2`…`--space-5` and the desktop row-height tokens by about a quarter, `--touch` kept; and in board/src/theme/app.css `data-motion="reduce"` ends transitions and animations at once and turns smooth scroll off (research R1–R4)
- [X] G002 [G] Phase 2 quality gate

## Phase 3: User Story 1 — Appearance is a settings page (P1)

**Independent test**: account menu → Appearance opens `/-/appearance`; a theme change applies at once; Back returns; same from the palette.

- [X] T009 [US1] Route `appearance` at `/-/appearance` in board/src/app/router.ts and its page in board/src/app/App.tsx
- [X] T010 [US1] Appearance page in SettingsFrame with sections and live preview, sheet removed, in board/src/app/Appearance.tsx, board/src/app/Account.tsx, board/src/app/appearanceStore.ts
- [X] T011 [US1] Page test renders AppearanceView as region "Appearance" in board/tests/unit/palettes.test.tsx
- [X] T012 [US1] [V] Update board/tests/e2e/board.spec.ts: `openAppearance` follows the menu item to the page (region named `settings.appearance`) instead of a dialog; `choose` changes theme and palette on the page, then goes Back (research R10)
- [X] G003 [G] Phase 3 quality gate

## Phase 4: User Story 2 — Centred or full width (P1)

**Independent test**: at 1600px the thread, activity line, cards and composer share one centred column; Full width spreads them; Centred brings it back.

- [X] T013 [US2] `--column` token and `data-conversation="full"` in board/src/theme/tokens.css, board/src/theme/app.css, board/src/theme/quiet.css
- [X] T014 [US2] Conversation width choice (Centred, Full width, each with a note) on the page in board/src/app/Appearance.tsx
- [X] G004 [G] Phase 4 quality gate

## Phase 5: User Story 3 — Resizable sidebar (P1)

**Independent test**: drag the edge, reload, still wider; Tab to it, arrows step, Home/End limits, Enter resets; in Arabic the arrows follow the edge.

- [X] T015 [US3] Sidebar edge from 768px, limits 12–28rem, default 15, max leaving the main pane 30rem, in board/src/app/SidebarEdge.tsx and board/src/app/App.tsx
- [X] T016 [P] [US3] [V] Touch hit area for every divider in board/src/theme/quiet.css: 7px on fine pointers, 24px under `@media (pointer: coarse)` through a transparent pseudo-element centred on the line, for `.divider` and `.term-border` (research R7)
- [X] G005 [G] Phase 5 quality gate

## Phase 6: User Story 4 — Both: conversation and terminal together (P2)

**Independent test**: at 1440px press Both, drag and key the divider, stack it, reload: same; narrow the pane under 52rem: one place at a time; widen: Both returns.

- [X] T017 [US4] Both in the head switch with a direction toggle in board/src/app/SessionHead.tsx
- [X] T018 [US4] Both layout with one Divider, split remembered per user and project, in board/src/app/Thread.tsx and board/src/theme/quiet.css
- [X] T019 [US4] [V] Gate Both on the thread body, not the window, in board/src/app/Thread.tsx and board/src/app/deviceLook.ts: measure `.thread-body` with a ResizeObserver; each side keeps a minimum (24rem wide in a row, 12rem tall in a column); offer Both only when the body holds both minimums plus the divider and the sidebar is not a drawer (use the drawer's own `useFoldedHead()` test, not only `layout !== "phone"`); derive the divider's min/max from the measured size (never looser than 0.25–0.75), showing the stored ratio clamped without overwriting it; otherwise one place at a time with the stored split untouched; when the project's terminal cannot be shown (no project, or its session is gone) the conversation fills the area (spec edge case); remove `BOTH_FROM` (research R8)
- [X] T020 [US4] [V] Merge 016's terminal pane border into Divider in board/src/app/TerminalPanes.tsx: behaviour from board/src/components/Divider.tsx, value in percent of the split, `className="term-border"` and its absolute `style` kept, gaining Shift steps and `aria-valuetext`; keep board/src/theme/quiet.css `.term-border` look, and make `.divider` rules not override it (research R6)
- [X] T021 [US4] One divider test in board/tests/unit/workbench.test.tsx, rendering board/src/components/Divider.tsx: arrows step, Shift steps more, Home/End reach the limits and the change is reported once
- [X] G006 [G] Phase 6 quality gate

## Phase 7: User Story 5 — Wide content (P2)

**Independent test**: send "show wide" in the demo: table and code use the extra width, prose keeps the measure, nothing scrolls the page sideways.

- [X] T022 [US5] Breakout up to the pane's width with container units, Plain centring and Bubbles card growth, in board/src/theme/app.css and board/src/theme/quiet.css
- [X] T023 [US5] Demo replies "wide" and "formats" in tests/fixtures/demo_agent.py
- [X] T024 [US5] Formats (FR-015a): code head with language and Copy, no empty last line, diff marks, HTML comments hidden, table direction, reply direction, in board/src/components/Markdown.tsx, board/src/components/copy.ts, board/src/app/Messages.tsx, board/src/theme/app.css
- [X] T025 [US5] Syntax colouring with lowlight, `--code-*` tokens and AA check, in board/src/components/Markdown.tsx, board/src/theme/tokens.css, board/src/theme/app.css, board/tests/unit/palettes.test.tsx, board/tests/unit/markdown.test.tsx
- [X] G007 [G] Phase 7 quality gate

## Phase 8: User Story 6 — Text size, density, column width, motion, reset (P3)

**Independent test**: Large text, Compact, Wide column; reload: kept; terminal text unchanged; Reset layout restores the sidebar and splits and says so.

- [X] T026 [US6] Message style (Bubbles default, Plain text) on the page and in board/src/theme/quiet.css
- [X] T027 [US6] [V] Add sections to board/src/app/Appearance.tsx in FR-002's order (Theme, Colours, Style, Effects, Message style, Text size, Density, Conversation width with Column width, Motion, Terminal window opacity, Layout): Text size (Small, Default, Large, Larger), Density (Comfortable, Compact), Column width (Narrow, Default, Wide; shown only while Centred), Motion (Follow the system, Always reduce; the preview's reduced-motion check also reads the device choice), Layout with a Reset layout button calling `resetLayout(user)` and a polite live status saying it was done
- [X] T028 [P] [US6] [V] Add every new string (section titles, option names and notes, Reset layout and its status) to i18n/en/board.json and i18n/ar/board.json, the Arabic composed in Arabic, and list each key as unconfirmed under `appearance_panes_019` in i18n/ar/_review.json
- [X] T029 [US6] One test in board/tests/unit/palettes.test.tsx: choosing Large text, Compact and Wide sets `data-text`, `data-density`, `data-column` on `<html>` and keeps them in storage; Reset layout returns the sidebar width to 15 and a stored Both split of a project not visited to ratio 0.5 with `on` kept; a sidebar width clamped by a narrow window stays stored as it was
- [X] G008 [G] Phase 8 quality gate

## Phase 9: Polish

- [X] T030 [V] Run quickstart.md scenarios 1–10 in the demo board (English and Arabic, light and dark, 1600px, 1000px, 375px, touch emulation) and fix what fails
- [X] T031 Update spec.md status to "Implemented" and checklist notes if anything changed
- [X] G009 [G] Final quality gate (all profile checks, i18n parity, private data, gitleaks)

## Dependencies

- Phase 1 → Phase 2 → stories. T007/T008 block T027 and T029. T006 blocks T020.
- Stories are independent of each other once Phase 2 is done; US4's T019–T021 touch Thread.tsx and TerminalPanes.tsx only.
- T028 can run beside T027 (different files); T016 beside anything not in quiet.css.

## Parallel examples

- After G002: T016 (quiet.css), T012 (e2e) and T028 (i18n) together.
- Inside US4: T019 (Thread.tsx) beside T020 (TerminalPanes.tsx), then T021.

## Implementation strategy

The P1 stories (US1–US3) are built and were accepted in the preview; the remaining work is
finishing (T003, T012, T016) and then US4's pane gate and divider merge, then US6's choices.
Each phase ends with its gate; nothing is committed by the assistant.
