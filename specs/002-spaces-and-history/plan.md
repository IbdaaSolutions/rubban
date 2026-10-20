# Implementation Plan: Spaces, projects and conversation history

**Branch**: `002-spaces-and-history` | **Date**: 2026-10-20 | **Spec**: [spec.md](./spec.md)

**Input**: Feature specification from `specs/002-spaces-and-history/spec.md`

## Summary

002 turns Rubban from "one workspace, one chat per member" into a multi-project console:

- **Conversation becomes an entity** (UUIDv7) that outlives processes. Each launch belongs to one.
  Rubban fixes the Claude session id at start (`--session-id`), resumes with `--resume`, branches
  with `--resume … --fork-session`, and never reads transcripts; resumability is a version check
  plus a file-existence check, else unknown (research R1, R6).
- **Hooks bind by launch** (`--launch` + secret), so several conversations and projects can run at
  once (R2). One tmux session per member stays; each conversation is a window (`claude`, or
  `wt-<slug>` for separate copies) (R3).
- **Several projects at once**: the host-wide lock goes; per-project locks serialise `up`/`down`;
  a `folder_claim` primary key makes "one running conversation per folder" atomic (R4). The one
  service already watches every project; the API becomes project-scoped, with Home summaries
  over the WebSocket (R14).
- **Launching moves to `launch/conversation.py`**, shared by CLI and service, behind `authorize`,
  with one board-origin policy check for every entry point, and recorded as lifecycle events
  (R5, R18). Events are routed to conversations by Claude session id, so `/clear` splits a launch
  cleanly (R2). Viewers attach to a conversation's own window through per-viewer grouped tmux
  sessions (R3). 001's name-based record deletion is retired (FR-005).
- **History**: per-project retention (365 days / 2,000 messages), FTS5 search over records and
  titles (Arabic measured), titles from the first message, pins per user, archive, clear,
  timeline (R9–R10, R17).
- **Plan mode**: `--permission-mode plan`; the badge from the hook's `permission_mode`; plan
  documents in a Rubban-owned `plansDirectory` per launch, captured as versions per conversation
  with their own age-based expiry, shown under Constitution VI's plan exception (v1.5.0);
  "Reviewed" marks; a two-step "Start implementation" that stops plan conversations holding the
  folders and starts normal ones with an unsent draft (R7, R19).
- **Brief**: instructions + docs in config, immutable snapshots per revision in state; the lead
  imports it; ticked members get `--append-system-prompt-file` and `--add-dir` (R8).
- **Spaces**: `spaces.toml`, organisation only (R16).
- **Separate copies** (US8): Claude Code's `--worktree`, behind the per-member opt-in of
  Constitution II v1.5.0 (R12).
- **Migration v9** maps every 001 thread to one conversation without inventing data (R11).

Six spikes (S1–S6) come first and decide fallbacks before dependent work.

## Technical Context

**Language/Version**: Python ≥ 3.14 (CLI + service), TypeScript (board): unchanged from 001.

**Primary Dependencies**: unchanged from 001 (D-04, D-05): Typer, FastAPI, uvicorn, pydantic,
argon2-cffi, tomli-w, platformdirs, httpx; React, Vite, i18next. **No new runtime dependency**:
SQLite FTS5 ships with Python's sqlite3 (3.53.4, research F14); date grouping uses `Intl`.
Exact versions are re-checked against the lockfiles at implementation (Constitution workflow).

**Storage**: SQLite schema v9 (conversation, folder_claim, pin, plan_review, lifecycle_event,
brief_revision, record_fts); TOML config gains `history`, `board`, `presets`, member `brief` and
`worktrees`, plus `spaces.toml`; brief files in config, brief snapshots and plan documents in
state.

**Testing**: pytest (unit, contract, integration with the fake `claude` extended for
`--session-id`, `--resume`, `--fork-session`, `--permission-mode`, `--worktree`, SessionStart on
`/clear`), safety tests, host tests for the spikes (`-m host`), a `perf` marker for SC-004;
Vitest + Playwright (RTL, 360 px, axe) for the board.

**Target Platform**: macOS on Apple silicon (unchanged).

**Project Type**: CLI + local web service + SPA, one Python package (unchanged).

**Performance Goals**: list/Home/search < 1 s at 20 projects / 5,000 conversations / 50,000
messages (SC-004); live updates p95 < 2 s across projects (SC-005); start/resume running within
10 s (SC-002).

**Constraints**: 001's constraints, plus: nothing written in members except Claude Code's own
separate copies behind the opt-in; no transcript reading beyond an existence check; every
capability version-gated.

**Scale/Scope**: up to ~20 projects, ~200 members, thousands of conversations; < 10 board users.

## Constitution Check

*GATE before Phase 0: PASS. Re-checked after Phase 1 design: PASS.* (Constitution v1.5.0.)

| # | Principle | How the design complies | Status |
|---|-----------|------------------------|--------|
| I | Official CLI only | Only documented `claude` flags (F1–F11). No SDK/API. Transcripts are `stat`ed, never opened; credential paths untouched. Safety test extended to the new modules. | PASS |
| II | Members not Rubban's | Briefs, snapshots, plans, spaces, records: all in Rubban's folders. The only in-member write is Claude Code's own `--worktree` copy, behind the recorded, shown per-member opt-in (v1.5.0 clarification); Rubban never runs git or removes copies. Member-tree snapshot test covers every 002 action, with US8 measured against its opt-in. | PASS |
| III | One member, one context | cwd = member folder (or its copy). The brief reaches a member only when ticked, listed in `rub status --show-config`; no member's rules go to another. The lead still runs in a Rubban-owned folder. | PASS |
| IV | Permissions stand | Allowed launch modes: default or `plan` only; presets cannot express a mode or bypass; plan approval and mode switches stay in the session; no new answering path. Safety test enumerates every launch combination. | PASS |
| V | Truthful state | Running/stopped from launches and liveness; permission mode from hooks with source and age; resumable is available (a labelled candidate signal)/no/unknown with reason; brief outdated is computed, not guessed; `agents --json` only ever adds a warning. | PASS |
| VI | Real sessions only | Every conversation is a real session; records keep only user messages and verified Stop replies (conversation exception); plan documents only from the Rubban-owned plans folder (plan exception, v1.5.0); retention + clear apply to both; search indexes only those. | PASS |
| VII | Documented interfaces | Flags from `claude --help` 2.1.304; per-capability minimums in `versioncheck.py`; spikes S1–S6 measure before reliance; the transcript-path check is isolated and degrades to unknown. | PASS |
| VIII | Private by default | No new listener; every new route signed-in + `authorize`; brief uploads size- and name-checked; no third-party calls (push notifications out of scope). | PASS |
| IX | Generic tool | No project names in code; fixtures invented (`alpha`, `beta`, `harbour`). | PASS |
| X | Public-safe repo | All runtime data outside the repo; examples placeholders only; private-data scan and gitleaks unchanged. | PASS |
| XI | Multilingual, RTL | All new strings in every locale in the same change; dates/plurals from `Intl`; titles, excerpts and paths as isolated LTR islands where needed; Arabic search measured (F14); conversation text never altered. | PASS |
| XII | Every screen | Stacked phone navigation (Home → project → conversations → conversation); palette reachable by a touch button; axe on every new view; state by text + icon. | PASS |

No violations; Complexity Tracking is empty.

## Project Structure

### Documentation (this feature)

```text
specs/002-spaces-and-history/
├── plan.md  research.md  data-model.md  quickstart.md
├── contracts/{cli.md, service-api.md, hook-ingest.md, workspace-config.md}
├── checklists/requirements.md
└── tasks.md            # /speckit-tasks
```

### Source Code (changes to the 001 layout)

```text
src/rubban/
├── versioncheck.py              # + per-capability minimums (FR-083)
├── config/models.py             # + history, board, presets, member brief/worktrees; spaces.toml
├── config/spaces.py             # new: load/save spaces.toml
├── config/brief.py              # new: brief files, revisions, snapshots, hash check
├── launch/
│   ├── conversation.py          # new: start/resume/branch/stop shared by CLI + service (R5)
│   ├── argv.py                  # + session id, resume, fork, plan, brief, worktree
│   ├── settings.py              # + per-launch file, plansDirectory, --launch in hook command
│   ├── resumable.py             # new: isolated transcript-existence check (R6)
│   ├── agents_probe.py          # new: optional `claude agents --json` reader (R15)
│   ├── lock.py                  # host-wide lock → per-project locks (R4)
│   └── tmux.py                  # + conversation windows
├── hookfwd.py                   # + --launch, permission_mode, envelope v2
├── store/db.py                  # migration v9 + data migration (R11)
├── store/repo.py                # + conversations, claims, pins, reviews, lifecycle, search
├── store/search.py              # new: FTS5 query quoting + paging (R9)
├── service/
│   ├── app.py                   # project-scoped routes; conversation, search, brief, spaces
│   ├── ingest.py                # bind by launch; /clear → new conversation; permission_mode
│   ├── reconcile.py             # release claims; retention; per-project summaries
│   ├── live.py                  # new: WebSocket fan-out extracted from app.py; summary/conversation/record messages (R14)
│   └── plans.py                 # new: read latest plan document safely (size cap, no symlinks)
└── cli/{conversation.py, project.py, brief.py, space.py}   # new command groups
board/src/app/
├── Home.tsx  ProjectSwitcher.tsx  ConversationList.tsx  DateGroups.tsx  Search.tsx
├── CommandPalette.tsx  NewConversation.tsx  PlanPanel.tsx  BriefEditor.tsx  Spaces.tsx  Timeline.tsx
└── (Thread.tsx, Composer.tsx, live.tsx updated for conversations)
i18n/<every locale>/{board,cli}.json   # new keys, same change
tests/{unit,contract,integration,safety,host}/…  # per tasks.md
```

**Structure Decision**: same single package and SPA as 001; new behaviour lands in new modules
where it is a new concept (conversation launch, resumability, plans, briefs, spaces, search) and
in place where 001 code changes meaning (ingest binding, locks, routes). The akhiq Project
profile's domains (python, board, i18n, docs) are unchanged.

## Risks and spikes (early tasks)

| Risk | Mitigation |
|------|-----------|
| Flag combinations behave differently than documented (S1, S2, S4, S5) | Host spikes first; each has a recorded fallback (research table); dependent tasks start after G-gate of the spike phase. |
| `plansDirectory` ignored (S3) | Plan documents not shown; plan replies still are (spec fallback); maintainer told at the gate. |
| Transcript layout changes (S6) | Isolated check; any surprise → unknown, never "resumable". |
| Hook rebinding regressions while moving from (ws, member) to launch binding | v1 envelopes still accepted; contract tests replay 001 recorded payloads; secret check unchanged. |
| A late reply after `/clear` lands in the wrong conversation (Constitution VI) | Routing by `session_id` through `launch_conversation`; tests for delayed Stop and replayed SessionStart. |
| 001 code deletes records of renamed/removed members (`drop_unknown_threads`) | Retired in Phase 2 with a live rename/remove test. |
| Terminals show the session's current window, not the conversation's | Per-viewer grouped tmux sessions targeting the window; two-viewer test. |
| "Resumable" overstated | `available` is labelled a candidate signal; empty/dir/unreadable cases tested; failed resumes shown as failed. |
| Two conversations racing for a folder | `folder_claim` primary key inside the launch transaction; 100-way concurrency test (SC-006). |
| Migration loses or invents data | Migration tested on a copy of a seeded 001 database: row counts equal, no new message rows, every row assigned. |
| Board complexity on a phone | Stacked navigation designed mobile-first; Playwright at 360 px and on a foldable width for every new view. |
| Brief docs give sessions write access to the snapshot (F10) | Snapshot hash verified before each launch and rebuilt; the editable source lives in config, never given to sessions. |

## Complexity Tracking

None. No constitution violations to justify.
