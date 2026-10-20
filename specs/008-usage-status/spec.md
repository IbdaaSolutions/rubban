# Feature Specification: Usage and status facts for each session

**Feature Branch**: `008-usage-status` (not created yet; this spec is written ahead)

**Created**: 2026-10-20

**Status**: Draft (future; research first; not clarified, not planned)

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
| Context used (tokens, % of window) | Claude Code's documented status-line input, received alongside the owner's own status line; or transcript usage fields as an optional extra [NEEDS CLARIFICATION: see "Constitution affected" below] | "—" |
| Tokens this conversation (in, out, cache) | Same | "—" |
| Estimated cost | Tokens × a price table shipped with Rubban, dated, labelled "estimate at list prices" | Absent |
| Lines added and removed | `git diff --shortstat` in the member folder, read-only, since the conversation started | "—" if not a git repository |
| Conversation age and turn time | Rubban's own records (already observed) | — |
| Model and effort | Launch settings and hooks (already partly observed) | Effort absent |
| Plan usage windows (5-hour, weekly) with reset times | Only if Claude Code reports them through a documented interface such as status-line input. Never from an API call | Absent |
| Rate-limited, and its reset time | A hook or notification Claude Code sends, or the measured on-screen limit message, matched exactly like the permission dialog | Not shown |

**Constitution affected.** Reading transcripts for usage fields conflicts with Principle VI as
applied: the README says Rubban "never reads Claude Code's transcripts", and spec 004 puts
transcript reading out of scope. [NEEDS CLARIFICATION: the transcript source needs a maintainer
decision or a Constitution amendment before plan. Until then, plan only the status-line input.]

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

1. **Given** a git repository, **Then** "+412 −96" shows, counted from the commit or working tree
   recorded at conversation start.
2. **Given** cost estimates are on, **Then** the cost shows as "≈ $14.86 at list prices (table
   dated <date>)". The price table updates only with Rubban releases.

---

### User Story 4 - Plan usage windows (Priority: P3)

If, and only if, Claude Code reports plan usage through a documented interface, the footer shows
the 5-hour and weekly windows with reset times.

### User Story 5 - Usage dashboard (Priority: P2)

Added 2026-10-20: the maintainer liked a similar tool's usage dashboard. It is reached from the
icon navigation's **Usage** (005 FR-025) and built only from facts this spec measures.

**Acceptance Scenarios**:

1. **Given** usage samples exist, **Then** the page shows three headline cards:
   - estimated cost to date;
   - the last 7 days against the 7 before (+/− %);
   - cache efficiency (share of input served from cache).

   Each is labelled "estimate at list prices" where it is money.
2. **Then** it shows:
   - cost over time (per day);
   - a model breakdown;
   - the input / output / cache-read / cache-write split;
   - cost per project and per member, as bars with conversation counts;
   - a conversations table: member, model, cost, input, output, cache, turns, date. Each row
     opens that conversation's record.
3. **Given** filters, **Then** the owner narrows by space, project, member, model, range (7 days,
   30 days, all) and search. There is no provider or account filter: Rubban runs one Claude Code
   sign-in and never touches accounts (Principle I).
4. **Given** a range where some samples came from a source that later failed its version check,
   **Then** the page says how many conversations have no usage ("12 conversations without usage
   data") instead of counting them as zero.
5. **Given** a phone, **Then** cards stack, charts keep a readable minimum height, and the table
   becomes a list. Charts also offer their numbers as a table, never colour alone (Principle XII).

### Edge Cases

- The owner's own status-line command exists: Rubban must still run it and show its output
  unchanged in the terminal. How both coexist is the first research item.
- A member is not a git repository: lines changed are absent.
- The price table lacks a model: cost reads "no price for <model>", never $0.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: No fact here may come from an Anthropic API call, a credential, or a third-party
  fetch (Principles I, VIII).
- **FR-002**: Every displayed fact MUST carry source and age. Facts from undocumented formats MUST
  be optional extras that show "—" when their version check fails (Principle VII).
- **FR-003**: Rubban MUST NOT replace or suppress the owner's own status line.
- **FR-004**: Git reads MUST be read-only commands, run in the member folder (existing gate R6).
- **FR-005**: Cost MUST be labelled an estimate, with the price table's date, and be off by
  default.
- **FR-006**: Rate-limited MUST be set only from an exactly matched, measured signal, and record
  its source.
- **FR-007**: Every new string MUST be in every locale. Numbers with units are LTR islands.

### Key Entities

- **Usage sample**: session, conversation, at, context tokens, window size, input, output, cache,
  source, version.
- **Change count**: conversation, base reference, lines added, lines removed, at.
- **Limit event**: session, at, reset time (if reported), source.

## Success Criteria *(mandatory)*

- **SC-001**: Every status value on screen traces to a recorded source in a test fixture.
- **SC-002**: With research items unmeasured, the board shows no number from them.
- **SC-003**: A safety test proves no network call leaves the host for any fact here.

## Assumptions

- Claude Code's status-line input includes context and cost fields in current versions. This is
  GUESSED; it is the first thing to measure.
- Plan usage windows may not be reported at all; then User Story 4 is dropped.

## Out of Scope

- Several accounts, account switching, or per-account usage (Principle I).
- Provider status pages (status.claude.com) and live price feeds (Principle VIII).
