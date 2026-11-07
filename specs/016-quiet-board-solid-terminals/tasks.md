# Tasks: Quiet board and solid terminals

Few, rich tasks, one agent per layer. Tests with the code, run once at the end of a task.

## Phase 1: Terminal

- [X] T001 [US1, US2] Bridge: `src/rubban/service/termbridge.py`, input-line builder in `launch/tmux.py`, per plan's wire contract and bridge section. Route checks kept in `terminal.py` and `console.py`; partner and console through the same bridge. Remove ttyd from `terminal.py`, `console.py`, `versioncheck.py`, `readiness.py`, `live.py`, `cli/session.py`, `tests/fixtures/board_demo.py`. Remove `leave_copy_mode` and `leave-scroll`. R5: exemption and string scan in `tests/safety/test_launch_modes.py`. Tests per plan. FR-001 (bytes), FR-007, FR-009, FR-010, FR-016 to FR-019.
- [X] T002 [P] [US1, US2] Board terminal: `board/src/app/terminal/{terminalStore.ts,TerminalSurface.tsx}`, `TerminalSheet`, `TerminalHost`, `ConsoleHost`, phone key bar, font size, Floating/Overlay, no iframe, `scrollKeys.ts` gone, symbols font. Dependencies added and recorded in `docs/dependencies.md`. FR-001 to FR-008, FR-010 to FR-015.

## Phase 2: Layout

- [X] T003 [US3, US4, US5, US6, US7] Sidebar, agent rows with disclosure, session head, phone drawer, banners; remove `Header`, `IconNav`, `AppFooter`, `BottomTabs`, `More`, `StatusBar`, `Toolbar` as columns or bars, per the audit. `ContextPane` to dialogs. Terminal as main-area view that stays mounted. FR-008, FR-013, FR-020 to FR-032, FR-034, FR-035.
- [X] T004 [US3 to US7] Bring the e2e specs, R9 interaction test and layout tests in line. B1–B5 pass.

## Phase 3: i18n

- [X] T005 Every new string in every locale, composed for its language; removed keys removed; RTL layout checked. FR-033. R2 passes.

## Phase 4: Proof and finish

- [X] T006 Prove P1–P6; if a proof fails, say so and propose B for that part. Measure after-numbers; before/after in `research.md`; 10 of 10 Shift+Enter with real Claude Code. SC-001 to SC-008.
- [X] T007 Screenshots at phone and desktop, English and Arabic, before and after, against a throwaway workspace, kept outside the repository. iOS Simulator Safari. macOS app if access is granted; otherwise a short hand checklist for the maintainer.
- [X] T008 Docs: `docs/decisions.md` (D-04, D-20, D-36 and a new entry for the chosen approach), `docs/dependencies.md`, `docs/desktop.md`, `docs/reverse-proxy.md`, README, `docs/design/README.md`, the akhiq profile rows for R5 and R9 and the file list.
- [X] T009 Every Project-profile check; CI rehearsal in an Ubuntu 26.04 container (2 CPUs, `GITHUB_ACTIONS=true`, `/home/runner/work/rubban/rubban`); one review. Finish with "ready to commit".

## Second go (after the maintainer rejected the first look, 2026-11-04)

- [X] T010 Sidebar rows on one line with short words, flat replies, quiet edges, as the mockup. FR-020, FR-025.
- [X] T011 Agents side by side in the main area, up to four terminals, per device (`splitPanes.ts`). FR-036.
- [X] T012 A conversation lists its agents in the sidebar; an agent running in one is listed only there; All conversations shows when you are in history. FR-037.
- [X] T013 What opens, what is a button, what is a live state and what only informs look different: menus, History, Overview, past conversations. History groups an agent's thread under its conversation.
- [X] T014 Every check on the final code, (checks done; the verdict beside Herdr is the maintainer's). SC-005's control count still fails (39 to 46 against 25, research.md): the maintainer's call whether to change the target or the page. Small changes these tasks don't name: `desktop/window.py` (FR-035), `components/time.ts` (FR-021), `launch/partner.py` (T001), `scripts/check_private_data.py` (maintainer's decision).
