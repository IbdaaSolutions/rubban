# Research: Board layout to the target design (005)

Labels follow `docs/research.md`: **MEASURED** (source + date), **INFERRED**, **GUESSED**.
Code facts below were read from the repository on 2026-10-20 (branch `005-board-layout`, base
`main` at `fbec173`). Codex was consulted on R1–R6 (maintainer: "codex can help answer").

## R1 — Stopped needs a record of who ended a launch

- **Fact (MEASURED, code 2026-10-20)**: `state.derive` returns `Card(OFFLINE, "stopped", "rubban",
  ended_at)` when `ended_at` is set, but `cards_for` and `summary.project_summary` read only
  `repo.active_launches` (`ended_at IS NULL`). A member Rubban stopped drops out of the cards, and
  the board shows "Not running". Who stopped it is kept only as a per-conversation lifecycle event
  (`stopped`, source `cli` or `board`), written only when the launch had a current conversation.
- **Decision**: schema v12 adds `launch_record.ended_by TEXT NULL` with values `cli` or `board`.
  It is set in the same statement as `ended_at` by `repo.end_launch(..., ended_by=…)` and passed
  only from the two stop paths: `launch/project.stop_sessions` (`rub down`, `rub lead stop`,
  board project Stop) and `launch/conversation.stop` (board or CLI conversation Stop). Replacing
  a dead window and a refused start leave it NULL. `repo.last_stop(conn, workspace, name, kind)`
  returns the newest ended launch for that session only when no launch for it is active and its
  `ended_by` is set. Rows from before v12 stay NULL: never Stopped (no inference from `ended_at`).
- **Rationale**: it survives retention pruning, covers launches with no conversation, and is one
  observation per stop action (Principle V).
- **Alternatives**: deriving from lifecycle events was rejected. It misses launches without a
  conversation, and it would hide a stop once retention prunes the conversation.

## R2 — Home across projects

- **Fact (MEASURED, code)**: the live feed pushes `workspace`, `cards` and `threads` only for the
  viewed project. `summary` goes to every viewer for every project. Its `needs_you_items` carry
  `name, lane, card, kind, reason, error`: no age, source, tool, or turn origin, and no order.
  `GET /api/v1/cards?project=X` returns full cards for any project. Every card action
  (`/permission`, `/interrupt`, `/compose`, `/remote-control`, `/term/{id}/ws`) is keyed by card
  id, not project.
- **Decision**:
  - `project_summary` items gain:
    - `observed_at` and `age_seconds`;
    - `source`;
    - `tool`, for a waiting session: the tool name only, never input;
    - `turn_from`.
  - Items are sorted waiting-on-me first, then oldest first.
  - A new `sessions` list holds one row per running or Rubban-stopped session, with `name`,
    `kind`, `card`, `lane`, `reason`, `error`, `source`, `observed_at`, `age_seconds`,
    `turn_from`, `stopped`, `model` and `remote_control_url`. It feeds Running now and Quiet.
  - A permission's command is never in a summary. Opening a queue item of another project
    fetches `GET /api/v1/cards?project=X` and keeps that card in component memory only. The
    fetch repeats on every summary revision and is dropped when the item is no longer waiting
    (Principle VI, pending-request exception). Answering uses the existing card-id route, with
    its request and digest re-check.
- **Rationale**: no new exposure of command text, and the answer path is unchanged
  (Principle IV).
- **Terminal targeting (Codex review)**:
  - `openTerminal(project, thread)` resolves a member name with `cardFor`, which takes the first
    live card. When a member also runs a separate-copy conversation, that can be another launch.
  - The queue and context pane pass the launch id: `#/p/<p>/t/<thread>/terminal?card=<id>`.
    `TerminalHost` prefers it.
  - Deck tiles keep 002's one-tile-per-member behaviour.
- **Refresh (Codex review)**: `live.tsx` gains `summaryRevision`, bumped on every `summary`
  message. The queue detail refetches on it, with a generation guard.
- **Alternatives**: pushing every project's cards was rejected. It multiplies broadcast size,
  and it would spread pending commands to views that do not show them.

## R3 — Keyboard jumps

- **Fact (INFERRED from vendor shortcut docs via Codex, 2026-10-20; verify in Chrome at T-check)**:
  Chrome, Safari and Firefox on macOS keep ⌘1–9 and Ctrl+Tab for their own tab switching. A page
  cannot reliably intercept them.
- **Fact (INFERRED from vendor shortcut docs, 2026-10-21; not measured)**: Firefox on Linux and
  Windows uses Alt+1…9 to switch its own tabs, so there the jumps are not reliable; they work in
  Chrome, Edge and Safari. The rail's links state their shortcut (`aria-keyshortcuts`) and stay
  one Tab stop away, so nothing is reachable only by a jump.
- **Decision**:
  - Alt/Option+`Digit0`…`Digit9` (matched on `KeyboardEvent.code`, so Option's special
    characters do not matter) opens the Lead (0) or the nth agent in deck order.
  - The jumps are ignored while focus is in an editable field or the terminal, or during IME
    composition.
  - The tab strip is a navigation list of links (`aria-current="page"` on the open one), not
    an ARIA `tablist`: each tab opens a page, and axe requires a tablist's children to be tabs.
  - Hints show "⌥1" on Apple platforms and "Alt+1" elsewhere. The modifier word comes from the
    catalogue.
- **Alternatives**: `g` then a digit (two keys) was rejected as less discoverable. ⌘+digit
  cannot be had.

## R4 — Rate-limited before 008

- **Fact (MEASURED, code)**: the StopFailure hook is ingested as `turn_failed` with
  `detail.error`. `state.derive` returns `error=True, reason=<error>`, and Claude Code documents
  `rate_limit` among its values (`specs/001-rub-mvp/research.md` E30). The demo seeds it.
- **Decision**: the board's display state maps `error && reason === "rate_limit"` to
  **Rate-limited**, with the card's source (`hook:StopFailure`) and age. It has no reset time
  (none is observed). A later turn replaces it, because `derive` already moves to Working on new
  activity. Waiting on me keeps priority, because a request is checked before the failed-turn
  branch.
- **Alternatives**: waiting for 008 was rejected. The signal is already observed, and leaving it
  as a generic "Failed" hides the most common cause.

## R5 — Phone navigation

- **Decision (768–1279)**: no icon navigation and no bottom tabs. The header keeps the account
  menu (language, theme, Users, Spaces, sign out), the project switcher and search, as today. At
  ≥1280, IconNav's Settings opens that same menu, so no settings are duplicated or moved.
- **Decision (phone)**: the bottom tabs are Needs you · Team · Lead · More
  (`workbench-phone.png`). More
  lists Home, Search, Projects and spaces, Settings, Users (owner) and the account menu's
  language and theme. Search also stays in the phone top bar (magnifier icon).

## R6 — Activity

- **Decision**: absent in 005. Only `GET /api/v1/conversations/{id}/timeline` exists. Each
  conversation's timeline stays reachable from its record.

## R7 — Layout mechanics

- **Fact (MEASURED, code)**:
  - The shell is `.shell > .header + .workspace(.threads | main.main | TerminalHost overlay)`,
    in `app.css` (2,184 lines).
  - Breakpoints in use: `max-width: 699px` (phone stack) and wider.
  - `ThreadList` already orders Needs you → Lead → agents and has the filters and links of
    FR-008. `Thread` holds the header actions, the action card (permission), the notices, the
    record, the activity line and the Composer.
- **Decision**:
  - **Shell regions**: CSS grid with named areas: `nav` (icon navigation, ≥1280), `rail`,
    `main`, `context`, `footer`.
  - **Breakpoints**:

    | Width | Layout |
    |-------|--------|
    | <768 | phone: one region and bottom tabs |
    | 768–1279 | rail + main, with the context pane as a drawer |
    | ≥1280 | nav + rail + main + context |
    | ≥1800 | wider rail (24rem) and context (max(44rem, 36vw), so the future file viewer is at least 700px, FR-004) |

    Media queries use these `px` values; tokens hold widths.
  - **Message measure**: `max-inline-size: 70ch`, start-aligned.
  - **Context pane** (live session):
    - the facts: this turn's origin, turn start, session name and path;
    - the SessionControl;
    - the terminal, mounted in the pane only after the owner presses Terminal. It is never
      auto-attached, because each viewer attach creates a grouped tmux session (`terminal.py`).
  - **Phone**: Terminal stays the existing full-screen overlay route (`/terminal`).
  - **Thread header**: one row at every width. Below 1280, History and New conversation become
    icon buttons with accessible names. Below 768, only the SessionControl (icon-only) and ⋯
    remain, and History, New conversation and Interrupt move into ⋯.
- **Rationale**: grid areas keep one DOM and order, so no layout duplicates components, and
  logical properties mirror for RTL for free.

## R8 — Model and effort

- **Fact (MEASURED, code)**: `--model=<m>` is in the launch argv (`launch/argv.py:86`, stored in
  `launch_record.argv`) when a model was chosen. No effort setting exists anywhere.
- **Decision**:
  - The card gains `model`: the `--model=` value of the launch's argv, or null when none was
    passed (Claude Code's default, which Rubban does not know, so nothing is shown).
  - Its source is "launch settings" (`source.launch`).
  - Effort is absent (FR-014).

## R9 — Context-pane facts

- **Decision**:
  - The card gains:
    - `turn_started_at`: the last `prompt_submitted` time of the open turn, or null;
    - `session`: `launch.tmux_session`;
    - `path`: the folder the session was started in. That is the conversation's copy folder in
      a separate copy, else `launch_record.cwd`, with config only for launches from before `cwd`
      was recorded (Codex review: config can change while a launch runs).
  - `thread_meta` gains `started_at`, the conversation's `created_at`, for the status bar's
    "conversation age".
  - All of these are observations or config, never inferred.

## R10 — Version footer

- **Fact (MEASURED, code)**: `versioncheck.MINIMUMS["claude"]` and `Board.claude_version()`
  exist. No endpoint exposes them.
- **Decision**: `GET /api/v1/about` (authenticated, any signed-in user) returns:
  - `rubban`: `rubban.__version__`;
  - `claude`: `{version, minimum, meets}`, with `version` null when unknown and `meets` null when
    unknown.

  The footer shows "Board connected" or "Reconnecting" from the live connection.

## R11 — Identity colours

- **Decision**:
  - Six identity tokens (`--id-1` … `--id-6`) plus `--id-lead`, in both themes. Values are the
    `tokens.json` samples (api, web, studio, app, infra, docs).
  - Member *n* (0-based, workspace order) uses `--id-{(n mod 6)+1}`.
  - The mark is decorative (`aria-hidden`) and always sits beside the name (FR-013).
  - Changing it waits for 003.

## R12 — Testing the layout

- **Fact (MEASURED, code)**: Playwright projects are phone 360×780, foldable 700×840 and desktop
  1440×900, seeded by `tests/fixtures/board_demo.py` with axe AA checks. Vitest runs jsdom unit
  tests.
- **Decision**:
  - Add Playwright projects for phone 390×844, tablet 1024×768 and wide 2000×1140.
  - Rename the foldable project to keep 700 (two panes start at 768, so 700 stays a phone).
  - Extend the demo:
    - a Stopped member (ended by `rub down`) and a Stale member (old tool start);
    - a model on two members;
    - a third waiting permission in "atlas";
    - a `rate_limit` member (already present).
  - New e2e tests go into the existing specs (`home.spec.ts` for the queue, `board.spec.ts` for
    the deck, thread layout and workbench, `i18n.spec.ts` for RTL), following the maintainer's
    preference against test-file sprawl. Selectors that move are updated in the same task.
- Chrome validation at each phase boundary uses `scripts/dev.sh demo --composer --terminal
  --answer` (`http://127.0.0.1:8432`, user `owner`).
