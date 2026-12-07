# Implementation Plan: Appearance page and resizable panes

**Branch**: `019-appearance-panes` | **Date**: 2026-12-07 | **Spec**: [spec.md](spec.md)
**Input**: Feature specification from `specs/019-appearance-panes/spec.md`

## Summary

Appearance becomes a settings page in the shared settings layout, with every look choice on it.
The conversation can be centred (default) or full width. The sidebar's edge is resizable. A
session's head switch gains Both, which shows the conversation and the terminal area together,
side by side or stacked, with one divider. Wide tables and code break out of the column up to the
pane's width. Replies read clearly in two message styles, and code is coloured.

Most of this already runs as the preview the maintainer steered (research, "What the runnable
preview already settled"). What remains:

- the decisions entry for the three-way switch;
- Text size, Density, Column width, Reduce motion and Reset layout;
- one Divider for every handle, including 016's terminal borders;
- touch-sized hit areas;
- Both gated on the pane rather than the window;
- the e2e test that still expects the Appearance sheet.

All of it is board-only and device-local.

## Technical Context

**Language/Version**: TypeScript 5 (board), React 19, Vite. Python 3.14 only for the demo fixture.
**Primary Dependencies**: react-markdown 10, remark-gfm 4. New: lowlight 3.3.0 and highlight.js
11.11.2, pinned exactly (D-47). Nothing else new.
**Storage**: browser `localStorage` only ([data-model.md](data-model.md)). Theme, colours, style
and effects keep 014's service storage, unchanged.
**Testing**: vitest unit tests in existing files (`palettes.test.tsx`, `markdown.test.tsx`, plus
existing per-area files for dividers and layout). The Playwright e2e test in
`board/tests/e2e/board.spec.ts` is updated, not added to. Manual checks in
[quickstart.md](quickstart.md).
**Target Platform**: the board in current browsers, from 320px to 2560px, served by both the
Python and Rust apps (D-44).
**Project Type**: web board inside a local service.
**Performance Goals**: a choice shows its effect within a second (SC-002), and a drag follows the
pointer without visible lag at 1600px with two terminals open. While dragging, nothing is stored;
the shell (sidebar) or the thread (Both) re-renders with the live value, and the terminals are
never remounted (they only receive their new size, as 016 already does).
**Constraints**:
- No service change, nothing new sent to a session (FR-014).
- Logical properties only, tokens only (Principle XII).
- Every string goes in every locale (Principle XI).
- The phone layout is unchanged (SC-005).
**Scale/Scope**: about 12 board files touched, 3 new (`Divider.tsx`, `SidebarEdge.tsx`,
`deviceLook.ts`), plus `copy.ts`. About 40 i18n keys.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Principle | Status | How |
|---|---|---|
| I, II, III | Pass | Board only; no Claude Code, credential or member-folder contact. |
| IV. User's permissions stand | Pass | No permission handling changes. |
| V. Truthful state | Pass | An unsaved service choice still says so with Try again (FR-004); Reset layout says what it reset. |
| VI. Real sessions only | Pass | Both shows the existing terminal; showing it never starts a session (FR-012). |
| VII. Documented interfaces | Pass | Standard DOM APIs (pointer capture, ResizeObserver, storage event). |
| VIII. Private by default | Pass | No new route beyond a board page behind sign-in; device choices never leave the browser. |
| IX. Generic tool | Pass | No project-specific values. |
| X. Public-safe repository | Pass | No private data; the check passes. |
| XI. Multilingual and RTL | Pass with work | Every new key in `en` and `ar`. The Arabic is composed in Arabic and listed unconfirmed in `i18n/ar/_review.json`. Arrows and dividers follow `direction`. A reply's direction comes from its own words; no language-code checks. |
| XII. Every screen | Pass with work | Tokens for every size and colour (`--column`, `--sidebar-w`, `--code-*`). Keyboard on every handle. Touch hit areas (research R7). Code colours checked AA on every palette and mode. Phone unchanged. |
| Development workflow | Pass | Few tests, in existing files. New dependencies pinned exactly and recorded (D-47). |

D-43 and D-20 are amended in `docs/decisions.md` (D-48, research R9). No constitution amendment.

**Re-check after design**: unchanged. All rows pass, with the work above as tasks.

## Project Structure

### Documentation (this feature)

```text
specs/019-appearance-panes/
├── spec.md
├── plan.md              # this file
├── research.md          # R1–R10 and what the preview settled
├── data-model.md        # device keys and values
├── quickstart.md        # validation run
├── contracts/
│   └── device-look.md   # <html> attributes, the Divider, the route
├── checklists/requirements.md
└── tasks.md             # /speckit-tasks
```

### Source Code (repository root)

```text
board/src/
├── app/
│   ├── Appearance.tsx        # the page (SettingsFrame), every choice
│   ├── appearanceStore.ts    # openAppearance → route
│   ├── Account.tsx           # Look context, menu item
│   ├── App.tsx               # route, sidebar width, SidebarEdge
│   ├── router.ts             # /-/appearance
│   ├── deviceLook.ts         # device stores and apply* (new)
│   ├── SidebarEdge.tsx       # sidebar handle (new)
│   ├── SessionHead.tsx       # Conversation / Terminal / Both switch
│   ├── Thread.tsx            # Both layout, pane-width gate
│   ├── TerminalPanes.tsx     # border → Divider
│   └── Messages.tsx          # copy helper
├── components/
│   ├── Divider.tsx           # one resize handle (new)
│   ├── Markdown.tsx          # formats, direction, colouring
│   └── copy.ts               # clipboard with fallback (new)
├── theme/{tokens,app,quiet}.css
└── main.tsx                  # apply device look before first paint
board/tests/unit/{palettes,markdown,…}.test.tsx
board/tests/e2e/board.spec.ts
i18n/{en,ar}/board.json, i18n/ar/_review.json
docs/decisions.md             # D-47 (done), D-48
tests/fixtures/demo_agent.py  # "wide" and "formats" replies
```

**Structure Decision**: board only, inside the existing `board/src/app`, `components` and `theme`
folders. No service, CLI or Rust change.

## Complexity Tracking

No violations to justify.
