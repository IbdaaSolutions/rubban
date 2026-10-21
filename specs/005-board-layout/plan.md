# Implementation Plan: Board layout to the target design

**Branch**: `005-board-layout` | **Date**: 2026-10-20 | **Spec**: [spec.md](./spec.md)

**Input**: Feature specification from `specs/005-board-layout/spec.md`

## Summary

005 rebuilds the board's frame to the design in `docs/design/`. Three views are built:

- **Home: a cross-project queue** (Needs you · Running now · Quiet). It answers permissions in
  any project.
- **The project view: a deck** of agent tiles beside the Lead room, under an amber Needs you
  band.
- **Threads: three panes.** The rail, the thread at a 70ch measure, and a context pane with the
  live session.

Around them comes the workbench chrome. On wider screens: tabs, a toolbar, a status bar, an app
footer and an icon navigation. On phones: bottom tabs and a More screen. Every slot whose feature
belongs to 003, 004 or 006–008 is absent (spec, Sequencing).

The service changes are small and additive (research R1–R10):

- a `launch_record.ended_by` column (schema v12), so **Stopped** is an observation;
- richer project summaries, so Home can show every project without pushing commands
  (Principle VI);
- four card fields: `model`, `turn_started_at`, `session` and `path`;
- the conversation's `started_at`;
- `GET /api/v1/about` for the footer.

The board gains:

- a single **display-state** function: Stopped, Stale and Rate-limited join today's lanes;
- shared components: StateBadge, SessionControl, PermissionCard, AgentRow, AgentTile, TeamStrip;
- a grid shell with 768, 1280 and 1800px breakpoints;
- Alt/Option+0–9 jumps (browsers keep ⌘+digits, R3).

## Technical Context

**Language/Version**: Python ≥ 3.14 (service). TypeScript 6.0.3 and React 19.3.1 (board), as in
`board/package.json` (checked 2026-10-20).

**Primary Dependencies**: unchanged. **No new runtime or dev dependency.**

**Storage**: SQLite schema v11 → v12, which adds one nullable column (`launch_record.ended_by`).
Board-only state (open tabs) lives in `sessionStorage`, wrapped in try/catch.

**Testing**:

- pytest: unit (stop record, summary, card fields), contract (summary shape, no command in
  summaries, `/about`, auth), safety (unchanged gates);
- vitest: display-state table, identity, the keys helper, the no-ui-literals rule;
- Playwright: new projects at phone 390, tablet 1024 and wide 2000, beside 360, 700 and 1440.
  Tests are added to the existing `home`, `board` and `i18n` specs. axe AA in light and dark,
  English and Arabic.

**Target Platform**: the board in current Chrome, Safari and Firefox, desktop and mobile. The
service runs on macOS.

**Project Type**: web application (Python service + React board), as in 001 and 002.

**Performance Goals**: Home and the deck render within one live update. The summary for 20
projects stays inside P5's 1 s budget (sessions add one derive per launch, which is already
computed for needs-you).

**Constraints**:

- No horizontal scroll at 360–2000.
- No header wraps (SC-003).
- Logical properties only.
- Every string comes from `i18n/`, in every locale.
- No placeholder for unbuilt features (SC-007).

**Scale/Scope**: about 9 new board components, about 4 reshaped views (Home, project, thread,
shell), about 120 catalogue keys per locale, 6 service files touched.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-checked after Phase 1 design.*

| Principle | Status | How |
|-----------|--------|-----|
| I Official CLI only | PASS | No Claude API use. The version comes from the existing `claude --version` check |
| II Members not Rubban's | PASS | Nothing is written in members. `path` is read from config |
| III One member, one context | PASS | Unchanged |
| IV Permissions stand | PASS | Answers stay on the existing route, with its request and digest re-check. No key or gesture answers (FR-023, tested). The queue fetches the card fresh before showing Allow |
| V Truthful state | PASS | Stopped comes only from `ended_by`, recorded at the stop. Stale shows the age of the last signal. Rate-limited comes from the observed StopFailure. Model comes from the launch argv, with its source. Unknown values show "—" and why |
| VI Real sessions only | PASS | SessionControl is on every surface. Summaries never carry commands, and the queue holds the pending command in memory only. Tiles show tool names only (Product rule 7). Threads keep the record label |
| VII Documented interfaces | PASS | Only hooks already used. `claude --version` is existing |
| VIII Private by default | PASS | `/about` requires auth. No new listener |
| IX Generic tool | PASS | The demo uses the invented "harbour" and "atlas" |
| X Public-safe repo | PASS | No real data. Screenshots come from the demo |
| XI Multilingual and RTL | PASS | Keys go to every locale in the same task. Arabic is composed by the i18n specialist. Mirrored layouts, LTR islands |
| XII A board for every screen | PASS | Breakpoints from 360 to 2000+, touch targets of 44px, tokens centralised, axe AA in both themes |

Post-design re-check: PASS. No amendment needed. Complexity Tracking is empty.

## Project Structure

### Documentation (this feature)

```text
specs/005-board-layout/
├── plan.md  research.md  data-model.md  quickstart.md
├── contracts/ (service-api.md, board-ui.md)
├── checklists/requirements.md
└── tasks.md
```

### Source Code (changes)

```text
src/rubban/
├── store/db.py              # v12: launch_record.ended_by
├── store/repo.py            # end_launch(ended_by=), last_stop()
├── launch/project.py        # stop_sessions passes ended_by=origin
├── launch/conversation.py   # conversation stop passes ended_by=origin
├── service/summary.py       # items: source/age/tool/turn_from, sorted; sessions[]
├── service/live.py          # card model/turn_started_at/session/path; workspace stopped/path; meta started_at
└── service/app.py           # GET /api/v1/about

board/src/
├── api.ts                   # new fields, about()
├── theme/tokens.css         # terminal-dim/warn/track, id-1..6, id-lead, pane widths
├── theme/app.css            # shell grid, breakpoints, new component styles
├── components/
│   ├── displayState.ts      # the display-state table (data-model)
│   ├── LaneIcon.tsx         # + stopped, stale, rate_limited, starting glyphs
│   ├── StateBadge.tsx       # replaces StatusBadge usage
│   ├── SessionControl.tsx  PermissionCard.tsx  AgentRow.tsx  AgentTile.tsx  TeamStrip.tsx
│   ├── Identity.tsx  Icon.tsx   # identity mark; inline stroke icons
│   └── keys.ts              # Alt+digit jumps, editable-target guard
├── app/
│   ├── App.tsx              # grid shell, data-layout, regions
│   ├── Home.tsx → Queue.tsx (+ QueueDetail)   # Home leads with the queue
│   ├── Deck.tsx             # project view
│   ├── ThreadList.tsx       # becomes the rail (AgentRow, compact PermissionCards)
│   ├── Thread.tsx           # header one row, PermissionCard, toolbar, status bar
│   ├── ContextPane.tsx  TabStrip.tsx  Toolbar.tsx  StatusBar.tsx
│   ├── AppFooter.tsx  IconNav.tsx  BottomTabs.tsx  More.tsx
│   └── router.ts            # #/q/…, #/more
└── tests/{unit,e2e}/        # tests appended to existing per-area files

i18n/{en,ar}/board.json      # new keys, every locale
tests/fixtures/board_demo.py # stopped, stale, models, third permission
board/playwright.config.ts   # 390, 1024, 2000 projects
```

**Structure Decision**: keep the 001/002 web-app layout. New board components go in
`board/src/components` when shared across views, and in `board/src/app` when they are a view.

## Phasing (maps to tasks.md)

1. **Setup**: tokens, Playwright viewports, demo fixture states, i18n key skeleton.
2. **Foundational**:
   - service: v12, stop record, card and summary fields, `/about`;
   - board: display state, glyphs, StateBadge, SessionControl, PermissionCard, grid shell.
3. **US4 Truthful state (P1)**: every surface uses StateBadge. Stopped, Stale and Rate-limited
   are visible.
4. **US1 Queue Home (P1)**.
5. **US2 Deck (P1)**.
6. **US3 Three-pane thread (P1)**: the rail, the context pane, the header on one row.
7. **US5 Session control everywhere (P2)**.
8. **US7 Workbench (P2)**: tabs, toolbar, status bar, footer, icon navigation, bottom tabs and
   More, identity, keys.
9. **US6 Arabic and RTL (P2)**: a verification pass. Strings are written with each task.
10. **Polish**: a11y sweep, greyscale, phone and wide checks in Chrome, design README to-do.

Each phase ends with a `[G]` gate and a Chrome check of its quickstart rows.

## Risks

- **The thread rewrite touches 642 lines with permission logic.** Moving ActionCard into
  PermissionCard must keep:
  - the digest and request flow;
  - the "only for a command the user can see" rule;
  - the existing e2e `zz-actions` spec.

  Mitigation: extract without changing behaviour first, keep the tests green, then reshape.
- **Existing e2e selectors** (`.thread-row`, `.threads`) are used by the 001 and 002 specs. They
  are updated in the same task as the markup change.
- **Summary size** grows with `sessions[]`. It is bounded by the project's sessions (tens). P5
  is re-run.

## Complexity Tracking

No constitution violations.
