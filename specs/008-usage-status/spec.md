# Feature Specification: Usage and status facts for each session

**Feature Branch**: `006-session-actions` (shared branch for 006–008, maintainer 2026-10-21)

**Created**: 2026-10-20

**Status**: Active (clarified 2026-10-21; research measured 2026-10-21)

**Input**: Maintainer, 2026-10-20, on a similar tool's status bar (account, tokens of the context
window, percentage, API-equivalent cost, lines added and removed, session time, 5-hour and weekly
usage with reset times, model and effort): "even the status stuff". Approved the proposed context
meter and Rate-limited state in `docs/design/screens/sample-*.png`.

## Context

005 gives each thread a status bar and adds a Rate-limited display state. This spec decides which
numbers can fill it **truthfully** (Principle V) and from where. Each must come from:

- a documented Claude Code interface (Principle VII); or
- an optional, version-checked extra that shows "—" (unknown) when it breaks.

Hard limits:

- Never call the Anthropic API or read credentials to get usage (Principle I, gate R7).
- Never fetch prices or status from third parties (Principle VIII).
- Never replace the owner's own status line (Platform constraints: coexist).

**This spec starts with research.** Each fact below lists where it might come from. Plan only
after `research.md` labels each MEASURED, INFERRED or GUESSED.

| Fact | Candidate source | If unavailable |
|------|------------------|----------------|
| Context used (tokens, % of window) | Claude Code's documented status-line input, received alongside the owner's own status line (clarified: no transcripts) | "—" |
| Latest context size and latest-call tokens (not lifetime totals; research U1) | Same | "—" |
| Estimated cost | Claude Code's own `cost.total_cost_usd` (clarified), labelled "Claude Code's estimate", off by default | Absent |
| Lines added and removed | Claude Code's own count of the session's edits (clarified) | "—" |
| Conversation age and turn time | Rubban's own records (already observed) | — |
| Model and effort | Status-line input (`model.id`, `effort.level`, documented) | Effort absent |
| Plan usage windows (5-hour, weekly) with reset times | Only if Claude Code reports them through a documented interface such as status-line input. Never from an API call | Absent |
| Rate-limited, and its reset time | Rate-limited from the StopFailure `rate_limit` hook (005 R4); the reset time from a full plan window in the status-line input (research U6) | No time shown |

**Constitution affected.** Reading transcripts for usage fields conflicts with Principle VI as
applied: the README says Rubban "never reads Claude Code's transcripts", and spec 004 puts
transcript reading out of scope.
**Resolved at clarify (2026-10-21)**: no transcript reading; status-line input only.

## Clarifications

### Session 2026-10-21

The maintainer delegated the clarify answers to Codex for this run. The facts behind the
questions were measured first on the host (Claude Code 2.1.306). A session started with Rubban's
`--settings` status line runs that command with JSON on stdin after each update, and that
setting replaces the owner's own status line. The JSON carries:

- context window: size, used and remaining %, total input and output tokens, and the current
  call's input, output, cache-write and cache-read tokens;
- Claude Code's own cost estimate (`cost.total_cost_usd`) and the session's lines added and
  removed;
- model and effort;
- the 5-hour and 7-day plan windows, as used % and reset time.

- Q: Where do the facts come from, and how does Rubban coexist with the owner's status line? →
  A: Rubban adds a status line to its launch settings, pointing at a Rubban-owned wrapper. The
  wrapper forwards an allow-listed subset of the input through the existing secret-verified hook
  path. It never forwards the transcript path, the working folders or the scratchpad. It then
  runs the owner's own effective status-line command with the same input and prints its output
  unchanged. Claude Code's precedence is followed, read only: the member's local settings, then
  its project settings, then the user's. With none configured it prints nothing. `rub status
  --show-config` says so.
- Q: Transcripts? → A: Never read. Status-line input only. The README promise stands.
- Q: Cost? → A: Claude Code's own figure, labelled "Claude Code's estimate", off by default per
  project. No price table is shipped.
- Q: Lines changed? → A: Claude Code's own count of the session's edits, labelled as such. No git
  command is run.
- Q: Plan usage windows? → A: Shown in the app footer: the 5-hour and weekly used % with reset
  times, from the newest sample across all sessions (they are account-wide), with source and
  age. Hidden when no sample is newer than 6 hours.
- Q: Rate-limited reset time? → A: When a session is Rate-limited and its newest sample has a
  window at ≥100% used, "resets HH:MM" comes from that window (the later one if both are full).
  Otherwise no time is shown. Refined in plan (research U6): without plan windows in the
  session's own sample, the account-wide reading (≤ 6 h old) is used. A time already past is
  never shown.
- Q: How long are samples kept? → A: The newest sample per Claude session (cost, lines and
  time are cumulative; research U1), plus one row per session, day and model for the dashboard. Both follow the
  conversation's retention and clear action.
- Q: The usage dashboard? → A: Built from the per-conversation daily rows. Money shows only
  where cost display is on for that project; otherwise token figures only. Every money figure is
  labelled "Claude Code's estimate". Conversations with no samples are counted and shown as such.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Context and tokens at a glance (Priority: P1)

On each tile and thread the owner sees how full the agent's context is, so they know when to
compact or restart (006).

**Acceptance Scenarios**:

1. **Given** a measured source, **Then** the status bar shows "Context 61% · 122k of 200k" with
   its source and age. The tile shows the same as a bar.
2. **Given** no source, or the source fails its version check, **Then** "—" shows, with "Rubban
   can't read context use from this Claude Code version".

---

### User Story 2 - Rate-limited, truthfully (Priority: P1)

When a session hits a usage limit, every surface says Rate-limited with the reset time, so the
owner doesn't mistake it for Idle.

**Acceptance Scenarios**:

1. **Given** the measured limit signal, **Then** the state is Rate-limited, its source and the
   reset time as reported. It clears on the next turn activity.
2. **Given** the signal cannot be matched exactly, **Then** the state stays as observed otherwise.
   It is never guessed.

---

### User Story 3 - What a conversation cost and changed (Priority: P2)

The status bar shows lines added and removed since the conversation began and, if turned on, an
estimated cost. A Usage page sums them per project, member and day.

**Acceptance Scenarios**:

1. **Given** a sample, **Then** "+412 −96" shows: Claude Code's own count of this session's
   edits, labelled as such.
2. **Given** cost display is on for the project, **Then** the cost shows as "≈ $14.86, Claude
   Code's estimate".

---

### User Story 4 - Plan usage windows (Priority: P3)

Claude Code reports plan usage in its documented status-line input (research U1), so the footer
shows the 5-hour and weekly windows with reset times.

**Acceptance Scenarios**:

1. **Given** a reading at most 6 hours old, **Then** the footer shows "5 h 41% · resets 18:47 ·
   Week 12%", with source and age.
2. **Given** the newest reading is older than 6 hours, **Then** the footer hides the windows,
   even with no new event.
3. **Given** a window's reset time has passed, **Then** that window shows "—".

### User Story 5 - Usage dashboard (Priority: P2)

Added 2026-10-20: the maintainer liked a similar tool's usage dashboard. It is reached from the
icon navigation's **Usage** (005 FR-025) and built only from facts this spec measures.

**Acceptance Scenarios**:

1. **Given** usage samples exist, **Then** the page shows three headline cards:
   - estimated cost to date (lines changed when no project in scope shows cost);
   - the last 7 days against the 7 before (+/− %);
   - cache efficiency (share of input served from cache).

   Each is labelled "Claude Code's estimate" where it is money.
2. **Then** it shows:
   - cost over time (per day), and lines changed and active time;
   - a model breakdown;
   - cache efficiency of the latest calls (Claude Code reports token counts for the current
     context and the latest call only, not running totals: research U1, MEASURED; so there is
     no lifetime token split);
   - cost per project and per member, as bars with conversation counts;
   - a conversations table: member, model, cost, lines, context size, turns Rubban saw, date.
     Each row opens that conversation's record.
3. **Given** filters, **Then** the owner narrows by space, project, member, model, range (7 days,
   30 days, all) and search. There is no provider or account filter: Rubban runs one Claude Code
   sign-in and never touches accounts (Principle I).
4. **Given** conversations active in the range with no usage reading (an older Claude Code, a
   session started before 008, or a status line the owner turned off), **Then** the page says how
   many ("12 conversations without usage data") instead of counting them as zero.
5. **Given** a phone, **Then** cards stack, charts keep a readable minimum height, and the table
   becomes a list. Charts also offer their numbers as a table, never colour alone (Principle XII).

### Edge Cases

- The owner's own status-line command exists: Rubban must still run it and show its output
  unchanged in the terminal. How both coexist is the first research item.
- Claude Code reports no lines or cost yet (before the first response): "—" with the reason.
- Claude Code reports no cost for a session: cost reads "—", never $0.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: No fact here may come from an Anthropic API call, a credential, or a third-party
  fetch (Principles I, VIII).
- **FR-002**: Every displayed fact MUST carry source and age. Facts from undocumented formats MUST
  be optional extras that show "—" when their version check fails (Principle VII).
- **FR-003**: Rubban MUST NOT replace or suppress the owner's own status line.
- **FR-004**: No git command is run for this feature. Lines changed come from Claude Code's own
  count.
- **FR-005**: Cost MUST be Claude Code's own figure, labelled "Claude Code's estimate", and be
  off by default per project.
- **FR-006**: Rate-limited MUST be set only from an exactly matched, measured signal, and record
  its source.
- **FR-007**: Every new string MUST be in every locale. Numbers with units are LTR islands.
- **FR-008**: The status-line wrapper MUST forward only allow-listed fields, never a transcript
  path, working folder or scratchpad. It MUST run the owner's own effective status-line command
  with the same input and print its output unchanged.
- **FR-009**: Samples MUST follow the conversation's retention and clear action. Only the newest
  sample per Claude session and one daily row per session, day and model are kept.

### Key Entities

- **Usage sample**: Claude session, launch, conversation, at, context size and tokens, cost,
  lines, active time, model, effort, plan windows, version (source: status line).
- **Daily usage**: Claude session, day, model, and the **amounts** (cost, lines added and
  removed, active time) added that day for that model, stored as deltas between successive
  cumulative readings (research U9), not as readings or snapshots (data-model.md `usage_daily`).
- **Plan windows**: the newest 5-hour and weekly used % with reset times, account-wide, with the
  launch and time they came from.

## Success Criteria *(mandatory)*

- **SC-001**: Every status value on screen traces to a recorded source in a test fixture.
- **SC-002**: With no sample (an older Claude Code, or a session started before 008), the board
  shows "—" and the reason, never a number.
- **SC-003**: A safety test proves no network call leaves the host for any fact here.
- **SC-004**: With an owner status line configured, the session's terminal shows exactly the
  owner's status-line output (tested with a fixture command).

## Assumptions

- Claude Code's status-line input includes the context, cost, lines and plan-window fields.
  MEASURED on 2.1.306 (2026-10-21). Recorded as the capability `statusline_usage`.

## Out of Scope

- Several accounts, account switching, or per-account usage (Principle I).
- Provider status pages (status.claude.com) and live price feeds (Principle VIII).
