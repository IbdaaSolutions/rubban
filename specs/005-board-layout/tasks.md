---
description: "Task list for 005-board-layout"
---

# Tasks: Board layout to the target design

**Input**: `specs/005-board-layout/`: plan.md, spec.md, research.md, data-model.md,
contracts/, quickstart.md. Design: `docs/design/` (README, directions, tokens.json, screens,
reference renderer, which is never imported).

**Tests**: required. The constitution's workflow mandates them for IV (no key answers), VI (no
command in summaries), X and XI (key parity, no literals). Every check must first fail on
known-bad input. New tests go in the **existing per-area files** (maintainer preference), unless
an area is genuinely new.

**i18n rule (Constitution XI)**: every task that adds a user-visible string adds its key to
**every** locale in the same task. Arabic is composed by the `i18n-specialist` from the concept,
and unconfirmed entries are listed in `i18n/ar/_review.json`.

**Sequencing (spec)**: 003 and 004 are parked.

- **Wired**: what exists is wired into the new layout.
- **Built**: what 005 owns is built.
- **Absent**: slots owned by 003, 004 and 006–008 render nothing.

**Chrome validation**: at every `[G]`, run `scripts/dev.sh demo --composer --terminal --answer`
and check the phase's quickstart rows in Chrome (screenshots compared with
`docs/design/screens/`).

## Legend

- **[P]**: can run in parallel with other [P] tasks in the same phase (different files, no
  dependency on unfinished tasks).
- **[V]**: validation checkpoint. After the task, run the quick-tier checks for the touched
  domains, as the akhiq Project profile lists them (`.claude/skills/akhiq/SKILL.md`).
- **[G]**: phase quality gate. Run `/akhiq.gate` plus the phase's Chrome check. The next phase
  is blocked until it PASSES.
- **[USn]**: user story from spec.md.

---

## Phase 1: Setup

**Purpose**: the tokens, viewports, demo states and catalogue skeleton that every later task
uses.

- [x] T001 [P] Add the design tokens to `board/src/theme/tokens.css` in light, dark (media) and
  `[data-theme=dark]`:
  - `--terminal-dim` `#8fa3ae`, `--terminal-warn` `#f2b257` and `--terminal-track` `#2b3b47`
    (the same in both themes);
  - `--id-lead` and `--id-1`…`--id-6`, with the light and dark values of
    `docs/design/tokens.json` `id-lead`, `id-api`, `id-web`, `id-studio`, `id-app`, `id-infra`
    and `id-docs`;
  - pane widths: `--rail-w: 20rem`, `--rail-w-wide: 24rem`, `--context-w: 26rem`,
    `--context-w-wide: max(44rem, 36vw)` (≥700px from 1800, FR-004) and `--inav-w: 4.5rem`;
  - `--measure: 70ch`.
- [x] T002 [P] Add the Playwright projects `phone-390` (390×844), `tablet` (1024×768) and `wide`
  (2000×1140) in `board/playwright.config.ts`, keeping 360, 700 and 1440.
- [x] T003 [P] Extend the demo seed in `tests/fixtures/board_demo.py`:
  - harbour `infra` Stale: a `tool_started` observation 3 h old;
  - `--model=sonnet` and `--model=opus` in two members' argv;
  - a third waiting Bash permission in atlas (a second member);
  - keep the existing `rate_limit` member.

  Document the seeded states in the fixture's docstring.
- [x] T004 [P] Add the catalogue skeleton to `i18n/en/board.json` and `i18n/ar/board.json`
  (contracts/board-ui.md "Catalogue namespaces"):
  - `display.{working,waiting_on_me,ready_to_review,idle,stopped,offline,stale,unknown,starting,rate_limited,failed}`;
  - `source.cli` ("rub command") and `source.launch` ("launch settings");
  - `display.stale_since` ("No signal for {{age}}") and `display.no_signal` ("No signal since
    launch").

  Arabic is composed by the i18n-specialist. Record unconfirmed entries in
  `i18n/ar/_review.json`. [V]

---

## Phase 2: Foundational

**Purpose**: the service data and the shared board building blocks. No user story can start
before this phase.

### Service (python)

- [x] T005 Write failing tests first:
  - `tests/unit/test_store.py`:
    - migration v12 adds `launch_record.ended_by` with `CHECK (ended_by IN ('cli','board'))`;
    - `end_launch(..., ended_by='cli')` sets it with `ended_at`;
    - `last_stop` returns `(source, at)` only when no launch of that session is active and no
      newer launch exists;
    - a NULL `ended_by` is never a stop.
  - `tests/unit/test_state_lanes.py`: a stopped member is not derived as anything (no card).
- [x] T006 Implement schema v12 in `src/rubban/store/db.py` (`SCHEMA_VERSION = 12`, migration
  `ALTER TABLE launch_record ADD COLUMN ended_by TEXT CHECK (ended_by IN ('cli','board'))`, no
  data migration). Implement `end_launch(conn, launch_id, ended_by: Literal['cli','board'] |
  None = None)` and `last_stop(conn, workspace, name, kind)` in `src/rubban/store/repo.py`. [V]
- [x] T007 Pass `ended_by=origin` from `stop_sessions` in `src/rubban/launch/project.py` and
  from the conversation stop in `src/rubban/launch/conversation.py` (≈ line 692). Leave the
  dead-window replacement (≈221) and the refused start (≈288) without it. Seed the demo's
  Stopped member in `tests/fixtures/board_demo.py` (harbour `docs`, stopped by `rub down`, so
  `ended_by='cli'`). Add tests in
  `tests/unit/test_cli_conv.py` (CLI → `cli`) and `tests/contract/test_conversation_actions.py`
  (board → `board`). [V]
- [x] T008 Card fields in `src/rubban/service/live.py` `card_json`:
  - `model`: the `--model=` value from the launch argv, else null;
  - `turn_started_at`: the open turn's last `prompt_submitted`, else null;
  - `session`: `launch.tmux_session`;
  - `path`: the folder the session was started in. That is the conversation's copy folder in a
    separate copy, else `launch_record.cwd`. Config (member path, `paths.lead_dir`) is used only
    for launches with no recorded `cwd`. Test: changing a member's configured path after launch
    does not change `card.path`.

  In `workspace_json`, add `members[].stopped` (`{source, at}`|null), `lead.stopped` and
  `lead.path`. In `thread_meta`, add `started_at` (the conversation's `created_at`). Write the
  tests in `tests/contract/test_room.py` first. [V]
- [x] T009 Summary in `src/rubban/service/summary.py`:
  - `needs_you_items[]` gains `source`, `observed_at`, `age_seconds`, `tool` (name only),
    `turn_from` (reuse `live.turn_from` logic through a shared helper; no import cycle),
    `terminal_state` and `remote_control_url` (session control; command-free);
  - items are sorted `waiting_on_me` first, then `observed_at` ascending, with nulls last;
  - add `sessions[]`, as data-model.md describes it (lead first, then members in workspace
    order, stopped sessions included with `card: null, lane: null`, plus `terminal_state` and
    `remote_control_url`).

  Write the tests in `tests/contract/test_projects_api.py` first. They must include an
  assertion that **no summary contains `permission`, `command`, `digest` or tool input**, shown
  failing on a planted `command` field (Principle VI). [V]
- [x] T010 Add `GET /api/v1/about` in `src/rubban/service/app.py`:
  - `{rubban: rubban.__version__, claude: {version, minimum: versioncheck.MINIMUMS['claude'],
    meets}}`;
  - `meets` and `version` are null when the version is unknown;
  - signed-in users only (401 otherwise).

  Write the tests in `tests/contract/test_api_auth.py` (auth) and `test_projects_api.py`
  (shape). Re-run the P5 perf check. [V]

### Board (shared)

- [x] T011 [P] Add the new fields to `board/src/api.ts`: the CardData additions,
  `WorkspaceInfo` members and lead `stopped` and `path`, `ThreadMeta.started_at`,
  `ProjectSummary.needs_you_items[]` additions, `sessions[]`, an `about()` client, and
  `thread(name, project)` / `room(project)` readers if they do not take a project yet. In
  `board/src/app/live.tsx`, add `summaryRevision`, bumped on every `summary` message.
- [x] T012 [P] Write `board/src/components/displayState.ts`, which implements the data-model
  "Display state" table in its exact order: Stopped, Offline, Waiting, Rate-limited, Failed,
  Stale, Starting, Unknown, then lanes. It returns `{state, sourceKey, sourceParams, at}`. Write
  the table-driven tests in `board/tests/unit/state-observed.test.ts` first, one row per table
  line. [V]
- [x] T013 [P] Add glyphs to `board/src/components/LaneIcon.tsx`:
  - `stopped`: a circle with a bar;
  - `stale`: a dashed clock;
  - `rate_limited`: an hourglass;
  - `starting`: a dashed ring.

  Every glyph stays `aria-hidden`. Export a `StateIcon({state})` keyed by display state.
- [x] T014 Add `board/src/components/StateBadge.tsx`: glyph, word (`display.*`), and optional
  `observed` (source · age) using `sourceText`/`card.observed`. Variants are `inline`, `chip`
  (team strip, word visible) and `tab` (word as accessible name and tooltip; used **only** in
  tabs, FR-012). Classes are `.state[data-state=…]` with the
  lane colour. Keep `StatusBadge` as a thin wrapper until US4 replaces its uses. [V]
- [x] T015 [P] Add `board/src/components/Icon.tsx`: inline 24px stroke icons (terminal,
  open-in-app, history, new, interrupt, more, search, home, projects, settings, users, record,
  back, send, close, flag, team, lead), drawn for this system. Back, send and open-in-app mirror
  in RTL via the `.mirror` class. Every icon is `aria-hidden`; the button gives the name.
- [x] T016 Add `board/src/components/SessionControl.tsx`:
  - Terminal (`openTerminal(project, thread, cardId)`, or the `onTerminal` prop for the context
    pane) and Open in Claude app (`remote_control.url`, from a card or a summary row). It takes
    a small `{cardId, project, thread, terminal_state, remote_control_url}` input, so summary rows
    can feed it;
  - `router.ts`: the terminal route carries `?card=<id>`, and `TerminalHost.tsx` prefers that
    launch id over `cardFor` (research R2, terminal targeting);
  - variants `full`, `icon` (accessible names `thread.terminal`/`card.open_remote`) and `block`
    (phone, full width);
  - Terminal is disabled with the `terminal.off`/`terminal.missing` text when unavailable;
  - Claude app is disabled with `card.no_remote` when there is no link;
  - add any new key to every locale. [V]
- [x] T017 Extract `board/src/components/PermissionCard.tsx` from `Thread.tsx` `ActionCard`
  **without behaviour change**: the digest and request answer, the "only for a command the user
  can see" rule, the failed-turn "Send again", and the results. Then add the forms
  `data-form=full|compact|touch`:
  - compact (rail, band): a short command block of up to 4 lines, then scroll;
  - touch: 44px buttons, Allow and Deny side by side in the thumb zone;
  - every form shows the tool, an LTR `<pre dir=ltr>` command, `in <folder>` (from `card.path`)
    and Answer in terminal.

  Keep `board/tests/e2e/zz-actions.spec.ts` green. [V]
- [x] T018 Grid shell in `board/src/app/App.tsx` and `board/src/theme/app.css`:
  - `.shell[data-layout=phone|split|wide]` from a `useLayout()` hook on `matchMedia` at 768 and
    1280px;
  - named grid areas `header inav rail main context footer`;
  - ≥1800: wider rail and context;
  - logical properties only.

  Keep the current views rendering in their areas. Existing e2e stays green (selectors are
  updated in the same task). [V]
- [x] T019 [G] Phase 2 quality gate: `/akhiq.gate`. In Chrome, the demo renders unchanged views
  in the new shell at 390, 1024, 1440 and 2000 with no horizontal scroll.

---

## Phase 3: User Story 4: Truthful state, everywhere (P1)

**Goal**: one observed state per agent, as glyph + word + source + age, on every surface.

**Independent test**: each demo member shows its state correctly in English and Arabic, light
and dark. Greyscale still tells them apart (SC-004).

- [x] T020 [US4] Replace `StatusBadge` and the ad-hoc `thread-row-state` text in
  `board/src/app/ThreadList.tsx`, `Thread.tsx` and `Home.tsx` with `StateBadge` fed by
  `displayState(card, stopRecord)`. The stop record comes from `workspace.members[].stopped` or
  `workspace.lead.stopped`. Delete `StatusBadge.tsx` once it has no use. [V]
- [x] T021 [US4] Write e2e tests in `board/tests/e2e/board.spec.ts`:
  - docs shows Stopped "rub command" with its age;
  - infra shows Stale with "No signal for …";
  - the `rate_limit` member shows Rate-limited with "Claude Code (StopFailure)";
  - a Waiting member never shows Rate-limited;
  - a greyscale pass: with the `filter: grayscale(1)` page style, each state's glyph `path d`
    differs (SC-004). [V]
- [x] T022 [G] Phase 3 gate. Chrome check of quickstart S1 and S2 in English and Arabic, light
  and dark.

---

## Phase 4: User Story 1: See what needs me, across projects, first (P1) 🎯 MVP

**Goal**: Home leads with the cross-project queue, and a permission can be answered from it.

**Independent test**: Q1–Q3 in quickstart.md.

- [x] T023 [US1] Route `#/q/<project>/<card>` and `#/more` in `board/src/app/router.ts`, with
  `parse`/`href` round-trip tests in `board/tests/unit/live-refresh.test.tsx`. Keep every
  existing route. [V]
- [x] T024 [US1] Build `board/src/app/Queue.tsx`: sections Needs you (from the sorted
  `needs_you_items` across the summaries in the space filter), Running now (`sessions[]` with
  lane `working`) and Quiet (the rest, Stale and Stopped labelled, never hidden). Each item
  shows:
  - the kind (Permission · tool / New reply / Failed / Stale);
  - the agent;
  - the project, hidden when only one project exists;
  - the age (from `age_seconds` plus elapsed);
  - a SessionControl icon, whose terminal opens in the item's project.

  It is a list of item links with roving focus: J/K move focus, Enter opens, T opens that
  item's terminal **by its launch id**. The SessionControl sits beside each link. **No shortcut
  answers.** Membership is exactly the service's `needs_you()`, so Stale and Unknown are in
  Needs you, and Quiet holds Idle, Stopped, Offline and Starting. Keys `queue.*`, in every
  locale. [V]
- [x] T025 [US1] Build `board/src/app/QueueDetail.tsx`:
  - for a permission item, fetch `api.cards(project)` on open and on every `summaryRevision`,
    find the card by id, and render the full `PermissionCard`;
  - a generation counter discards a response that is not for the current selection and
    revision;
  - hold the card in component state only, dropped when the item leaves Needs you
    (Principle VI);
  - for a reply, fetch the thread (`/threads/{name}?project=` or `/room?project=`), render its
    last reply and the "Open thread" link, and post `/cards/{id}/opened`;
  - for failed, rate-limited, stale or unknown: StateBadge with its source and reason sentence,
    Open thread, and the SessionControl;
  - desktop: the context pane with that card's live-session facts;
  - phone: full screen with "{{n}} of {{total}}", previous and next above, and the touch
    PermissionCard in the thumb zone. [V]
- [x] T026 [US1] Recompose `board/src/app/Home.tsx`: the queue (wide: queue list | detail |
  context; split: list | detail; phone: list, then the item full screen), then the existing
  project cards and space filter below the queue. Keep the project Start and Stop flows
  unchanged.
- [x] T027 [US1] Write e2e tests in `board/tests/e2e/home.spec.ts`:
  - three items, oldest permission first, project labels;
  - J/K move the selection;
  - **with focus in the queue, pressing J, K, Enter, T, Alt+digits, Space and y/n while a
    permission is selected sends no request to `/permission`** (a route spy); shown failing on a
    planted key handler (FR-023);
  - focusing Allow once and pressing Enter does answer (a deliberate press);
  - a permission answered elsewhere (an API call in the test) while its detail is open: the
    command disappears from the DOM within one summary update (Principle VI);
  - a queue item from a project other than the viewed one opens its terminal by its launch id;
  - at 390, answering takes at most 2 taps from `#/` (SC-001);
  - axe AA in light and dark, English and Arabic. [V]
- [x] T028 [G] Phase 4 gate. Chrome check of Q1–Q3 against `c-queue-1440.png` and
  `c-queue-phone.png`.

---

## Phase 5: User Story 2: The team at a glance in a project (P1)

**Goal**: the project view is the deck.

**Independent test**: D1 and D2 in quickstart.md.

- [x] T029 [P] [US2] Build `board/src/components/AgentTile.tsx`:
  - identity top edge (`--id-n`, decorative);
  - glyph, name, age;
  - role · model (model only when `card.model`, with the "launch settings" source in its
    title);
  - StateBadge;
  - live line: today, the turn origin (`nav.turn.*`). The 004 progress slot renders nothing
    until 004;
  - the last reply summary from `threads[name].at(-1)`, clipped to 2 lines;
  - the state source;
  - Open thread;
  - SessionControl `icon`.

  `.tile--waiting` gets an amber border. Effort is never shown (FR-014: no source). **No tool
  input ever** (Product rule 7). [V]
- [x] T030 [P] [US2] Build `board/src/components/TeamStrip.tsx`: chips with glyph, name, word
  and age, horizontally scrollable, with each chip a link to its thread.
- [x] T031 [US2] Build `board/src/app/Deck.tsx` at `#/p/<project>`:
  - wide and split: the Lead room in the start column (the `Thread` for `room` in `compact`
    mode), and the deck in the rest;
  - an amber `NeedsBand` with compact PermissionCards (live cards) and unread reply items;
  - a "Team · n" heading;
  - a tile grid with `repeat(auto-fill, minmax(17rem, 1fr))`;
  - more than 9 agents: filter chips All · Working · Needs you;
  - no members: an empty state linking to Project settings (003 placeholder → today's settings
    page);
  - the Lead room is `Thread` with `variant="room-column"`: no tabs, toolbar or status bar,
    and a header without History or New conversation;
  - Lead not running: Offline or Stopped, with `rub up` or the project Start hint;
  - phone: the Team tab is two columns of `tile--mini`, under the band.

  Keys `deck.*`, in every locale. [V]
- [x] T032 [US2] Write e2e tests in `board/tests/e2e/board.spec.ts`: six tiles with the correct
  words, sources and ages; the band holds the waiting member's compact card; the phone shows two
  columns; axe AA. [V]
- [x] T033 [G] Phase 5 gate. Chrome check of D1 and D2 against `b-deck-1440.png`,
  `b-deck-2000.png` and `b-deck-phone.png`.

---

## Phase 6: User Story 3: A thread that uses the screen (P1)

**Goal**: rail, thread at its measure, context pane, and a header on one row.

**Independent test**: T1–T3 in quickstart.md.

- [x] T034 [P] [US3] Build `board/src/components/AgentRow.tsx`: identity mark, name, role,
  model, age, StateBadge and activity line (moved from `ThreadList.activity`), with the selected
  row marked by `accent-soft` and a `rule` inline-start mark. (Built as the rail's `row()` in
  `ThreadList.tsx` rather than a separate file: it is used only there.)
- [x] T035 [US3] Turn `board/src/app/ThreadList.tsx` into the rail:
  - filter chips All · Working · Needs you (replacing the select; reuse `filter.*` keys and add
    `filter.needs_you`);
  - Needs you, with compact PermissionCards for waiting sessions and rows for the others;
  - the Lead row;
  - "Agents · n" with AgentRows;
  - footer links All conversations · Search · Project settings (owner).

  Update the selectors in the e2e specs in the same task. [V]
- [x] T036 [US3] Build `board/src/app/ContextPane.tsx`:
  - "Live session · <name>";
  - facts: This turn (turn origin), Started (`turn_started_at`), Session (`session`, LTR) and
    Path (`path`, LTR);
  - SessionControl `block`;
  - pressing Terminal mounts the existing terminal iframe inside the pane (no auto-attach,
    research R7), with Close.

  It is shown at ≥1280. At 768–1279 it is a drawer (`.drawer`, `shadow`, `slow` easing, Escape
  closes, focus trapped and returned). It is never shown on a phone. Keys `context.*`. [V]
- [x] T037 [US3] Reshape `board/src/app/Thread.tsx`:
  - the header on one row (title + StateBadge + observed; actions);
  - below 1280, History and New conversation become icon buttons with accessible names;
  - below 768, only SessionControl `icon` and ⋯ remain, and History, New conversation and
    Interrupt move into ⋯;
  - messages start-aligned at `max-inline-size: var(--measure)`, each with an author line and
    "Reply to …" (existing turn-origin labels);
  - the record note row with "Full session in the terminal";
  - the PermissionCard `full` replaces the inline ActionCard;
  - while it waits, the Composer and Interrupt are disabled, each with its sentence (FR-022).

  Update `board/src/app/Messages.tsx` for the label and measure. [V]
- [x] T038 [US3] Lead thread:
  - the Composer shows "To: Lead" plus the @mention chips (existing mentions) in
    `board/src/app/Composer.tsx`;
  - on a phone, a TeamStrip sits above the record.
- [x] T039 [US3] Write e2e tests in `board/tests/e2e/board.spec.ts`:
  - at 1440: rail, thread and context are side by side, and the header's bounding box is one
    line tall;
  - at 2000: the message width is at most 70ch and the extra width goes to the panes (SC-002);
  - at 1024: the context opens as a drawer;
  - at 360 and 390: the header holds only the session control and ⋯;
  - no horizontal scroll at any project width (SC-003). [V]
- [x] T040 [G] Phase 6 gate. Chrome check of T1–T3 against `a-bridge-2000.png` and
  `a-bridge-phone.png`.

---

## Phase 7: User Story 5: The real session is one action away (P2)

**Independent test**: from each surface, one click reaches the terminal or the Claude app.

- [x] T041 [US5] Audit every surface (thread header, tile, queue item, queue detail, context
  pane, rail compact card) for SessionControl. Fill any gaps. On a phone the terminal opens the
  existing full-screen sheet route. Add an e2e test in `board/tests/e2e/zz-actions.spec.ts` that
  clicks Terminal from a tile, a queue item and the context pane, and checks the disabled
  reasons with the terminal off (`terminal.off`) and with no Remote Control link. [V]
- [x] T042 [G] Phase 7 gate.

---

## Phase 8: User Story 7: A workbench around each session (P2)

**Goal**: tabs, toolbar, status bar, footer, icon navigation, phone bottom tabs and More,
identity, jumps, Rate-limited.

**Independent test**: W1, F1 and K1 in quickstart.md. No 006–008 placeholder (SC-007).

- [x] T043 [P] [US7] Add `board/src/components/Identity.tsx` (a 10px mark, `aria-hidden`,
  `--id-{(index mod 6)+1}`, `--id-lead`). Use it in AgentRow, AgentTile, TeamStrip and the tabs.
  Never alone: it always sits beside the name.
- [x] T044 [US7] Build `board/src/app/TabStrip.tsx` (≥1280):
  - open threads per project, kept in `sessionStorage["rubban.tabs.<project>"]` and wrapped in
    try/catch;
  - each tab shows identity, a `StateBadge variant="tab"` (word as accessible name and tooltip,
    FR-012), the name, and a waiting count when one exists;
  - close (stops nothing);
  - a `nav` list of links with `aria-current="page"` (they open pages, so not ARIA tabs: an
    axe AA finding at implementation); ←/→ move (mirrored in RTL); Home and End jump;
  - opening a thread adds its tab, and a member who left is dropped.

  Keys `tabs.*`. [V]
- [x] T045 [US7] Build `board/src/app/Toolbar.tsx` under the Composer: tools in the fixed order
  Attach, Terminal, Record, Files, PRs & CI, Memory, Partner, Browser, Lock. **005 renders only
  Terminal and Record (History)**. Every other tool is absent (no element). Below 1600 and with
  the context pane open, the tools are icon-only except the open one. On a phone the toolbar
  lives in ⋯. Keys `toolbar.*`. [V]
- [x] T046 [US7] Build `board/src/app/StatusBar.tsx`:
  - model (from `card.model`), with "launch settings · since <launch start>" as its title and
    accessible description, or "—" with the reason ("Started without a model choice: Claude
    Code's default");
  - this conversation's age (`threadMeta.started_at`), with "Rubban's record · started <time>"
    (FR-019: every value says its source and age);
  - no context, tokens, cost, lines, plan or Compact/Restart elements (008 and 006 are absent);
  - no effort element (FR-014: no source reports it);
  - phone: one strip under the header.

  Keys `statusbar.*`. [V]
- [x] T047 [US7] Build `board/src/app/AppFooter.tsx` (≥1280; on a phone it is inside More):
  - Board connected / Reconnecting (`useLive().online`);
  - "Rubban {{version}}";
  - "Claude Code {{version}} · meets {{minimum}}", "below {{minimum}}", or "version unknown",
    from `api.about()`.

  Keys `footer.*`. [V]
- [x] T048 [US7] Build `board/src/app/IconNav.tsx` (≥1280): Home, Search, Projects and spaces,
  Settings (opens the existing account menu in `Header.tsx`, which keeps language, theme, Users,
  Spaces and sign out at every width; nothing is moved), and Users (owner). From 768 to 1279
  there is no IconNav: the header menu, the project switcher and search cover it. Test those at
  768 and 1024. Each item has an icon, a visible label on hover and focus (a tooltip), and an
  accessible name. Activity, Usage, Help and Ask Rubban are absent. Keys `inav.*`. [V]
- [x] T049 [US7] Build `board/src/app/BottomTabs.tsx` and `board/src/app/More.tsx` (<768):
  - the tabs are Needs you (with count) → `#/`, Team → `#/p/<project>`, Lead →
    `#/p/<project>/t/room` and More → `#/more`, each at least 44px, with `aria-current`;
  - More lists Home, Search, Projects and spaces, Settings (language, theme, sign out) and Users
    (owner), plus the footer facts;
  - the phone header keeps the wordmark, the project switcher and the search icon.

  Keys `bottom.*`. [V]
- [x] T050 [US7] Add `board/src/components/keys.ts`: the global Alt/Option+`Digit0`–`Digit9`
  handler on `event.code`. 0 opens the Lead, and 1–9 open agents in deck order. It is ignored
  when the target is editable, inside the terminal iframe or `.terminal`, or during
  `isComposing`. The hint text uses `keys.alt` (⌥ on Apple platforms, detected with `navigator.userAgentData?.platform` and a UA-string
  fallback).
  Show the hints in AgentRow ("⌥1") at ≥1280. Write unit tests in
  `board/tests/unit/live-refresh.test.tsx`: the editable guard, the digit mapping, and no handler
  answering. [V]
- [x] T051 [US7] Write e2e tests in `board/tests/e2e/board.spec.ts`:
  - three tabs open and close without a stop request;
  - Alt+1 opens the first agent and Alt+0 the Lead;
  - Alt+1 in the Composer types nothing and navigates nowhere;
  - the toolbar has exactly Terminal and Record;
  - the status bar has no 008 element (SC-007);
  - the footer shows the versions;
  - bottom tabs at 390;
  - axe AA. [V]
- [x] T052 [G] Phase 8 gate. Chrome check of W1, F1 and K1 against `workbench-1440.png` and
  `workbench-phone.png`, ignoring the dashed placeholders.

---

## Phase 9: User Story 6: Arabic, right to left (P2)

**Independent test**: the `*-phone-ar.png` screens are reproducible in Arabic.

- [x] T053 [US6] The i18n-specialist reviews every 005 key in `i18n/ar/board.json`, composed in
  Arabic: one concept, one term (Stopped and Stale vs the existing Offline and Not running
  wording). Confirm or list each entry in `i18n/ar/_review.json`. Run
  `scripts/check_i18n_parity.py`. [V]
- [x] T054 [US6] Run an RTL sweep in `board/src/theme/app.css` and the components: logical
  properties only (grep `left|right` must be empty outside comments); back, send and open-in-app
  mirror; terminal glyphs and command blocks stay LTR. Extend the e2e tests in
  `board/tests/e2e/i18n.spec.ts` to cover the queue, deck, thread and bottom tabs in Arabic at
  390, with no horizontal scroll. [V]
- [x] T055 [G] Phase 9 gate. Chrome check of R1 against `a-bridge-phone-ar.png`,
  `b-deck-phone-ar.png` and `c-queue-phone-ar.png`.

---

## Phase 10: Polish & cross-cutting

- [x] T056 [P] Sweep the edge cases in spec.md and fix any gap:
  - a permission arriving while typing keeps the draft;
  - a long command wraps;
  - Interrupt is disabled while waiting;
  - offline: every surface says so;
  - one project only: no project labels.
- [x] T057 [P] Write the a11y sweep in `board/tests/e2e/demo.ts`: axe on Home, the deck, the
  thread, More and the drawer at every project width, in light and dark, English and Arabic
  (SC-006). Check the 3px focus ring and the tab order. [V]
- [x] T058 [P] Docs:
  - `docs/design/README.md`: note what 005 built vs what is absent, and SC-005's permitted
    differences. The screenshot regeneration to-do (Bridge 1440, tiles without tool input) stays
    open for the design pass;
  - add Stopped, Stale and Rate-limited to the user-facing lane docs where lanes are described
    (`README.md`);
  - record the IBM Plex OFL licence check if it is still open.
- [x] T059 Run `/akhiq.ralph`, one sweep: no TODOs or placeholders, every route and key wired,
  no user-visible literal.
- [x] T060 [G] Final gate: `/akhiq.gate full`. Run every quickstart row in Chrome at 360, 390,
  768, 1024, 1280, 1440 and 2000, English and Arabic, light and dark (SC-003, SC-005).

---

## Dependencies & execution order

- Setup (T001–T004) → Foundational (T005–T019) → US4 (Phase 3) → US1, US2, US3. These can follow
  in any order after US4, but they share `App.tsx` and `app.css`, so they run sequentially here.
- US5 needs US1–US3 (it audits their surfaces).
- US7 needs US3 (the thread and rail exist).
- US6 runs after every string exists. Polish comes last.
- Inside Foundational, T005 comes before T006 and T007. T008 and T009 need T006. T011–T016 can
  run beside the service work. T017 comes before T018.

## Parallel examples

- Phase 1: T001, T002, T003 and T004 together.
- Phase 2: T011, T012, T013 and T015 while T006–T010 run.
- Phase 5: T029 and T030 together.

## Implementation strategy

The MVP is Phases 1–4 (Truthful state and the Home queue), checked in Chrome. Then the deck,
the three-pane thread, the session control audit, the workbench and RTL, each gated. Each phase
leaves the board fully working, and the existing e2e suite stays green throughout.
