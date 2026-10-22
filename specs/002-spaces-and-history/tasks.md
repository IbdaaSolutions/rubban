---
description: "Task list for 002-spaces-and-history"
---

# Tasks: Spaces, projects and conversation history

**Input**: `specs/002-spaces-and-history/` — plan.md, spec.md, research.md, data-model.md,
contracts/, quickstart.md. Base: the 001 code and docs.

**Tests**: REQUIRED. The constitution's Development Workflow mandates automated tests for
Principles I, II, IV, VIII, X and XI, and gates shown to fail on known-bad input. Test tasks come
before the implementation they cover.

**i18n rule (Constitution XI, "write with, not after")**: every task that adds a user-visible
string (board or CLI) adds its key to **every** active locale in the same task, each composed
from the concept; Arabic entries are confirmed or listed in `i18n/ar/_review.json`. The
i18n-specialist writes Arabic (D-16).

**Organization**: Phase 1 Setup, Phase 2 Foundational + spikes, Phases 3–10 one per user story
in priority order (US1–US3 P1, US4–US6 P2, US7–US8 P3), Phase 11 Polish.

## Legend

- **[P]**: can run in parallel with other [P] tasks in the same phase (different files, no
  dependency on unfinished tasks).
- **[V]**: validation checkpoint. After the task, run the fast checks for the touched domains, as
  listed in the akhiq project profile (`.claude/skills/akhiq/SKILL.md`).
- **[G]**: phase quality gate. Run `/akhiq.gate`. The next phase is blocked until the gate
  PASSES, or the maintainer explicitly accepts named untrusted checks.
- **[USn]**: user story from spec.md.

Paths follow plan.md → Project Structure.

---

## Phase 1: Setup

**Purpose**: Config surface, test doubles and catalogue structure every later task uses.

- [x] T001 [P] Extend `examples/workspace.example.toml` with every 002 key per
  contracts/workspace-config.md (`[history]`, `[board]`, a commented `[[presets]]`, member
  `brief` and `worktrees`), placeholders only; add `examples/spaces.example.toml`. [V]
- [x] T002 [P] Extend `tests/fixtures/fake_claude.py` to accept `--session-id`, `--resume`,
  `--fork-session`, `--permission-mode`, `--append-system-prompt-file`, `--add-dir`,
  `--worktree`, and to emit SessionStart (with `source`), `permission_mode` on every payload, a
  second SessionStart with a new `session_id` on a scripted `/clear`, and a plan file into
  `plansDirectory` from its `--settings`. [V]
- [x] T003 [P] Catalogue groups for 002 (`board.json`: `home`, `projects`, `conversations`,
  `dates`, `search`, `palette`, `plan`, `brief`, `spaces`, `timeline`; `cli.json`: `project`,
  `conv`, `brief`, `space`) are created with their first real key by the task that needs them, in
  every locale (Constitution XI "write with, not after"; no empty placeholder groups). Parity
  check green. [V]
- [x] T004 [P] Add `perf` and keep `host` pytest markers in `pyproject.toml`; `perf` excluded
  from default runs. [V]
- [x] G001 [G] Phase 1 quality gate — PASSED 2026-10-20 (P1–P3, R1, R2, R4–R8). The gate caught the example using keys the loader refused; config fields for history, board, presets, member brief/worktrees were brought forward from T034/T045/T065 with tests.

---

## Phase 2: Foundational (blocking prerequisites + spikes)

**Purpose**: Spikes that can change later phases, the v9 data model, launch-bound hooks, the
shared launch module, locks and claims. No user story starts before G002.

### Spikes (host tests, throwaway repos and a scratch `CLAUDE_CONFIG_DIR`; record results in research.md as MEASURED with date and version)

- [x] T005 [P] Spike S1 in `tests/host/test_spike_resume_fork.py`: new with `--session-id` +
  `--name`; `--resume <id>` restores mode and memory; `--resume --fork-session --session-id`
  honoured or not; `/clear` SessionStart `source` value. Update research F3/F12 and R1. [V]
- [x] T006 [P] Spike S2 in `tests/host/test_spike_resume_settings.py`: stop + resume with a
  regenerated `--settings` keeps hooks and the messaging name. [V]
- [x] T007 [P] Spike S3 in `tests/host/test_spike_plans_dir.py`: `plansDirectory` via
  `--settings` places member and lead plan files in a given folder. Update R7. [V]
- [x] T008 [P] Spike S4 in `tests/host/test_spike_append_prompt.py`:
  `--append-system-prompt-file` accepted; `--add-dir` folder visible to the session. Update F5/R8. [V]
- [x] T009 [P] Spike S5 in `tests/host/test_spike_worktree.py`: `--worktree <slug>` with
  `--session-id`, `--name <member>-<slug>` (messaging address works), hook `cwd`, then
  `--worktree <slug> --resume <id>`. Update R12. [V]
- [x] T010 [P] Spike S6 in `tests/host/test_spike_resumable.py`: transcript-existence check
  against fresh, resumed, forked, deleted and `CLAUDE_CONFIG_DIR` cases. Update R6. [V]
- [x] T011 Record spike outcomes and chosen fallbacks in research.md "Spikes" and set the
  per-capability minimum versions in `src/rubban/versioncheck.py`
  (`session_id_flag`, `resume`, `fork_session`, `plan_mode`, `append_prompt_file`, `worktree`,
  `agents_json`) with a unit test in `tests/unit/test_versioncheck.py` that an older version
  refuses each capability (FR-083). [V]

### Data model (schema v9)

- [x] T012 Write `tests/unit/test_migration_v9.py` first, per research R11: from a seeded v8
  database (including a member launch with no messages, an auxiliary window, a member with two
  historical launches and different Claude ids, and a still-running launch), the migration creates
  one `migrated` conversation per (workspace, member-or-lead) found in messages **or** launches;
  links every member/lead launch through `launch_conversation`; leaves auxiliary launches
  unlinked; binds each conversation to its most recent launch's Claude id; creates folder claims
  for unended launches; adds **no** message rows; keeps counts equal; is idempotent. [V]
- [x] T013 Implement migration v9 in `src/rubban/store/db.py` per data-model.md: tables
  `conversation` (title "≤ 200 chars", `title_source` ∈ `first_message|user|migrated`, `state` ∈
  `running|stopped|archived`, `start_mode` ∈ `normal|plan`, `origin` ∈
  `new|branch|after_clear|plan_member|migrated`, `claude_session_id` unique where not NULL),
  `folder_claim` (`folder` PRIMARY KEY), `launch_conversation` (PK `(launch_id,
  claude_session_id)`, `from_at`, `to_at`), `pin` (PK `(user_id, conversation_id)`),
  `plan_review` (`target_kind` ∈ `reply|plan_file`), `plan_version` (PK `(conversation_id,
  sha256)`), `lifecycle_event`, `brief_revision` (PK `(workspace, revision)`); columns
  `conversation.brief_revision_started` (immutable), `launch_record.launch_mode` ∈
  `new|resume|branch`, `permission_mode`, `permission_mode_at`, `brief_revision`, `board_origin`;
  `room_message.conversation_id`; `observation.claude_session_id`; the data migration of R11.
  Bump `SCHEMA_VERSION` to 9. [V]
- [x] T014 Write `tests/unit/test_search_index.py` first: `search_doc` (integer rowid, one row per
  message and per title) feeds FTS5 `record_fts` (`content='search_doc'`, tokenizer `unicode61
  remove_diacritics 0`); finds Arabic words and English prefixes; title-only conversations are
  found; a rename updates the title row; deleting messages or clearing removes them from
  results. [V]
- [x] T015 Add `search_doc`, `record_fts` and their triggers to migration v9 in
  `src/rubban/store/db.py`, and
  `src/rubban/store/search.py` with a quoting helper (user text never reaches FTS syntax) and
  cursor paging (50). [V]
- [x] T016 Add conversation, claim, pin, review, lifecycle and brief-revision repository
  functions to `src/rubban/store/repo.py` with unit tests in `tests/unit/test_store.py`
  (create, bind, transitions per data-model "Transitions", archive refused while running). [V]

### Launch-bound hooks

- [x] T017 [P] Write `tests/contract/test_hookfwd.py` additions first: envelope v2 carries
  `launch` and `permission_mode`; the allow-list still drops prompts, tool input/output and
  transcript paths; v1 envelopes still produced when `--launch` is absent. [V]
- [x] T018 Implement `--launch` and `permission_mode` in `src/rubban/hookfwd.py` and
  `src/rubban/launch/settings.py` (`hook_command(..., launch=...)`, per-launch settings file
  `<state>/workspaces/<ws>/launch/<launch_id>.settings.json`). [V]
- [x] T019 Write `tests/unit/test_ingest.py` additions first: v2 binds by launch + token;
  ws/member mismatch → dropped with `launch_mismatch`; v1 binds as in 001; `permission_mode`
  stored with time; a second SessionStart with a new `session_id` ends the conversation and
  creates an `after_clear` one that takes the folder claim (FR-008); **a delayed Stop of the old
  session after `/clear` lands in the old conversation**; a replayed SessionStart of an old session
  id never reopens or rebinds; an unknown session id is dropped with `session_mismatch`;
  observations carry `claude_session_id` (FR-003, Constitution VI). [V]
- [x] T020 Implement those rules in `src/rubban/service/ingest.py` (routing through
  `launch_conversation`, contracts/hook-ingest.md). [V]

### Launch argv, locks, claims, shared launch module

- [x] T021 [P] Extend `tests/safety/test_no_forbidden_calls.py` / add
  `tests/safety/test_launch_modes.py` first: every argv combination (new, resume, branch × plan
  × brief × worktree × preset) contains no bypass flag and no `--permission-mode` other than
  `plan`; presets cannot express a mode beyond `normal|plan` (Constitution IV, FR-019). [V]
- [x] T022 Extend `src/rubban/launch/argv.py` (`build(...)` with `session_id`, `resume`,
  `fork`, `plan`, `brief_file`, `brief_docs`, `worktree`) per contracts/hook-ingest.md, with
  `tests/unit/test_argv_builder.py` cases. [V]
- [x] T023 Write `tests/unit/test_lock.py` and `tests/integration/test_folder_claim.py` first:
  per-project locks serialise `up`/`down` of one project and never block another; 100
  concurrent starts on one folder produce exactly one claim (SC-006); claims are released on
  pane death and `end_launch`. [V]
- [x] T024 Replace the host-wide lock in `src/rubban/launch/lock.py` with per-project locks
  `<state>/locks/<ws>.lock`; insert/release `folder_claim` inside the launch transaction in
  `src/rubban/store/repo.py`; release in `src/rubban/service/reconcile.py`. Remove `active.lock`
  uses in `src/rubban/cli/session.py` and `src/rubban/service/app.py`. [V]
- [x] T025 Write `tests/integration/test_conversation_launch.py` first (fake claude, private tmux
  server): `start` creates conversation + launch + claim + window `claude` and passes
  `--session-id`; `stop` ends the window and releases the claim; refusals `folder_held`,
  `unsupported`; every outcome writes a `lifecycle_event` with user and source. [V]
- [x] T026 Implement `src/rubban/launch/conversation.py` (`start`, `stop`, plus internal
  `_launch(conversation, mode, origin)` that writes per-launch settings and secret, and refuses
  `origin=board` with `board_start_disabled` when the project's `board.start_conversations` is
  false — the one policy check every entry point uses, research R18) and move the member
  and lead launch steps of `src/rubban/cli/session.py` onto it; `rub up` now starts one new
  conversation per member and the lead. Window naming per research R3 in
  `src/rubban/launch/tmux.py`. [V]
- [x] T027 Add authz actions `conversation.start|resume|branch|stop|rename|archive|clear|pin`,
  `project.start|stop`, `project.settings` (owner), `plan.review`, `brief.edit` (owner),
  `space.edit` (owner) to
  `src/rubban/service/authz.py` with `tests/unit/test_authz.py` cases. [V]
- [x] T028 Extract the WebSocket fan-out from `src/rubban/service/app.py` into
  `src/rubban/service/live.py` with the `project` field on every message; existing live tests
  stay green. [V]
- [x] T029 Retire 001's name-based record deletion: remove `repo.drop_unknown_threads` and its call
  in the live snapshot (`src/rubban/service/app.py`), replacing tests that expected deletion with
  `tests/integration/test_member_rename_live.py`: rename and remove a member while a board
  WebSocket is connected, reconnect, and every record is still there (FR-005). [V]
- [x] T030 Window-targeted viewing (research R3): `tmux.view_argv(session, window)` creates a
  per-viewer grouped session (`new-session -t`, `select-window`, `destroy-unattached on`); the web
  terminal (`src/rubban/service/terminal.py`) and `rub conv attach` use it; test in
  `tests/integration/test_view_windows.py` opens two conversation windows of one member and
  asserts each viewer sees its own window and neither switches the other. [V]
- [x] G002 [G] Phase 2 quality gate — PASSED 2026-10-20 (P1–P4, R1, R2, R3, R4, R5, R6, R8, R9, B4). Spike outcomes recorded (S3 partial → member plan files deferred to the maintainer). Review: own pass 6 findings + Codex 3 passes (6 + 7 + 1) — all fixed with tests; browser check of the demo board clean.

---

## Phase 3: User Story 1 — Conversations that last across days (P1) 🎯 MVP part 1

**Goal**: Every member and the lead have a list of durable conversations, grouped by date, with
records that survive restarts and renames.

**Independent Test**: Two conversations on different (simulated) days, restart, both listed in
the right groups with records intact (quickstart V1, V15).

- [x] T031 [P] [US1] Write `tests/contract/test_conversations_api.py` first:
  `GET /api/v1/projects/{p}/conversations` (filters, paging cursor, viewer's pins) and
  `GET /api/v1/conversations/{c}` (record newest 200, `before` cursor, `pruned`) per
  contracts/service-api.md; 401 without sign-in; 404 for unknown ids. [V]
- [x] T032 [US1] Implement both routes in `src/rubban/service/app.py` using the repo layer;
  former members flagged when absent from config (FR-005). [V]
- [x] T033 [P] [US1] Write `tests/unit/test_retention.py` first: per-project `max_age_days`
  (default 365, range 1–3650) and `max_messages` (default 2000, range 50–20000) applied on write
  and read; `pruned_at` set; FTS rows removed with them. [V]
- [x] T034 [US1] Add `history` to `src/rubban/config/models.py` and apply retention per
  conversation in `src/rubban/store/repo.py` (replacing the 500/30 rule, D-23). [V]
- [x] T035 [US1] Title from the first user message: first line, ≤ 80 chars on a grapheme
  boundary, `title_source = first_message`, in `src/rubban/store/repo.py`, unit-tested with
  Arabic, emoji and an LTR path (R17). [V]
- [x] T036 [P] [US1] Board `board/src/app/DateGroups.tsx`: groups Today / Yesterday / Previous 7 days /
  Previous 30 days / month, viewer's time zone, labels via `Intl`, running and pinned first; Vitest
  cases with fixed clocks and the `ar` locale; keys `dates.*` in every locale. [V]
- [x] T037 [US1] Board `board/src/app/ConversationList.tsx` (a History view per member and the lead,
  `#/history/<thread>`, plus `#/history` for all; the chat-first `ThreadList.tsx` stays the way to
  talk to running sessions — decided during delivery, 2026-10-20): rows show title, member, state (text + icon), last activity; "Former members"
  section; keys in every locale. [V]
- [x] T038 [US1] Update `board/src/app/Thread.tsx` to open a conversation: record labelled as a record
  of replies, "older messages removed" notice when `pruned`, the real session or Resume one
  action away (Resume wired in US2). [V]
- [x] T039 [US1] Playwright `board/tests/e2e/history.spec.ts`: date groups in `en` and `ar`
  (RTL), 360 px and desktop, axe clean. Seed back-dated conversations in
  `tests/fixtures/board_demo.py`. [V]
- [x] T040 [US1] Integration test `tests/integration/test_history_survives.py`: restart the
  service and rename a member; every conversation and record still listed (SC-003); a running
  conversation keeps running through a config change and new conversations use the new config. [V]
- [x] G003 [G] Phase 3 quality gate — PASSED 2026-10-20 (P1–P4, B1–B5 incl. 119 e2e, R1–R6, R8). Review: board agent self-report (4 notes) + Codex (6 findings) — all fixed with tests; Chrome walkthrough of history list, record and live thread clean.

---

## Phase 4: User Story 2 — Start, resume and branch conversations (P1) 🎯 MVP part 2

**Goal**: New, resume, branch and stop from board and CLI, with truthful resumability and the
one-conversation-per-folder rule.

**Independent Test**: Start, message, stop, resume (session remembers), branch (both exist,
origin unchanged) (quickstart V4–V7).

- [x] T041 [P] [US2] Write `tests/unit/test_resumable.py` first: `available` only for a non-empty
  regular readable file; `no` for `never_bound`, `expired` (missing), empty file, directory at the
  path, unreadable file, `version`, and `failed` after an observed failed resume; `unknown` when
  the projects folder is missing or unreadable; honours `CLAUDE_CONFIG_DIR`; the check never
  opens the file (assert via a mock) (SC-007). [V]
- [x] T042 [US2] Implement `src/rubban/launch/resumable.py` (isolated, version-gated, R6). [V]
- [x] T043 [US2] Add `resume` and `branch` to `src/rubban/launch/conversation.py` per research
  R1 (fallback from T005 applied), regenerating settings and secret per launch; failures set
  `resume_failed` and a lifecycle event; integration cases in
  `tests/integration/test_conversation_launch.py`, including that a resumed or branched
  conversation shows as running within 10 s with the fake claude (SC-002). [V]
- [x] T044 [P] [US2] Write `tests/contract/test_conversation_actions.py` first:
  `POST …/conversations` (normal/plan; 403 `board_start_disabled`; 409 `folder_held` with
  `params.conversation`/`params.project`, `unsupported`), `…/resume` (409 `not_resumable` with
  reason, `running`), `…/branch`, `…/stop` (409 `not_running`), conversation `compose`
  (409 `not_running`). [V]
- [x] T045 [US2] Implement those routes in `src/rubban/service/app.py`, `board.start_conversations`
  in `src/rubban/config/models.py` (default `true`, FR-018). [V]
- [x] T046 [US2] "Start a related conversation" (FR-013a): `related` in
  `src/rubban/launch/conversation.py`, `POST /api/v1/conversations/{c}/related`, `rub conv new
  --related CONV`; offered on the board wherever Resume is not; contract test in
  `tests/contract/test_conversation_actions.py`. [V]
- [x] T047 [US2] Board-start policy test `tests/contract/test_conversation_actions.py` (`test_board_start_switch…`): with
  `start_conversations = false`, new, resume, branch, related, project start, implement and lead
  plan with members all answer 403 `board_start_disabled` from the board, and the same actions
  succeed from the CLI (FR-018, research R18). [V]
- [x] T048 [US2] Optional `src/rubban/launch/agents_probe.py` (`claude agents --json --cwd`,
  version-gated, R15) adding a non-blocking "another session is working here" warning to the
  start response; unit test that failure yields no warning and never "free". [V]
- [x] T049 [P] [US2] CLI `src/rubban/cli/conversation.py`: `rub conv list|new|resume|branch|stop|
  attach` per contracts/cli.md, exit codes 3/4/6, `--json` shapes; keys in `cli.json` for every
  locale; tests in `tests/unit/test_cli_conv.py`. [V]
- [x] T050 [US2] Board `board/src/app/NewConversation.tsx` (member/lead, Normal / Plan first, preset
  picker hidden until US4's presets exist) and Resume / Branch / Stop actions with confirmation
  and refusal messages from `errors.*`; keys in every locale. [V]
- [x] T051 [US2] Playwright `board/tests/e2e/zz-actions.spec.ts`: start, refusal on a held
  folder, stop, resume, branch, not-resumable explanation; `ar` + 360 px + axe. [V]
- [x] G004 [G] Phase 4 quality gate — PASSED 2026-10-20 (P1–P4 incl. 702 tests, B1–B5 incl. 139 e2e, R1, R2, R4). Review: Codex 7 findings (stop race, recorded folder, version check off the loop, resume honours resumability, failed resume marking, unknown needs confirmation, starting vs running) + board agent notes (demo read the real ~/.claude — now isolated) — all fixed with tests. Chrome walkthrough: held-folder refusal → stop-and-retry → resume of yesterday's conversation → message and reply in the same record.

---

## Phase 5: User Story 3 — Several projects at once, one board (P1) 🎯 MVP part 3

**Goal**: Several projects run under one service; Home and the switcher show every project and a
combined "Needs you".

**Independent Test**: Two projects running; a wait in one appears on Home while viewing the other
(quickstart V2, V3).

- [x] T052 [P] [US3] Write `tests/integration/test_multi_project.py` first: two projects up at
  once under one service; stopping one leaves the other's sessions, records and WebSocket
  untouched (FR-021); a shared folder is claimed once across both (US3 scenario 5). [V]
- [x] T053 [US3] Make `rub up [--resume-last]` / `rub down [--all]` / `rub status --all` per contracts/cli.md in
  `src/rubban/cli/session.py`; add `rub project list` in `src/rubban/cli/project.py`; keys in every
  locale. [V]
- [x] T054 [P] [US3] Write `tests/contract/test_projects_api.py` first: `GET /api/v1/projects`,
  `GET /api/v1/projects/{p}`, `POST …/start|stop` (409 `project_busy`, partial results), and the
  `GET /api/v1/workspace` alias. [V]
- [x] T055 [US3] Implement project routes in `src/rubban/service/app.py`; project start/stop call
  the shared launch module. [V]
- [x] T056 [US3] Live `summary` messages in `src/rubban/service/live.py` (on connect, on change,
  every ≤ 10 s) and per-project needs-you counts for the viewer; latency test in
  `tests/integration/test_latency_faults.py` extended to a second project (p95 < 2 s, SC-005). [V]
- [x] T057 [P] [US3] Board `board/src/app/Home.tsx` and `board/src/app/ProjectSwitcher.tsx`: project state,
  needs-you counts, last activity, start/stop with confirmation; combined Needs you list; keys in
  every locale. [V]
- [x] T058 [US3] Board navigation: hash routes `#/`, `#/p/<project>`, `#/c/<conversation>`;
  stacked phone layout (Home → project → list → conversation); update `board/src/app/App.tsx` and
  `board/src/app/Header.tsx`. [V]
- [x] T059 [US3] Playwright `board/tests/e2e/home.spec.ts`: two demo projects, cross-project
  needs-you, start/stop; `ar` + 360 px + foldable width + axe. Extend
  `tests/fixtures/board_demo.py` with a second project. [V]
- [x] G005 [G] Phase 5 quality gate (MVP = US1–US3: demo to the maintainer) — PASSED 2026-10-20 (P1–P4 incl. 722+ tests, B1–B5 incl. 153 e2e, R1, R2, R4; cross-project SC-005 p95 0.028 s). Review: Codex 5 findings (stop/launch race, board-started project marker, dead sessions counted running, rub up exit on folder_held, Home ignoring member failures) + board agent notes (item kind, one needs-you rule) — all fixed with tests. Chrome walkthrough: Home with cross-project Needs you → atlas's waiting session via the switcher.

---

## Phase 6: User Story 4 — Find and organise (P2)

**Goal**: Search, rename, pin, archive, clear, timeline, palette, presets.

**Independent Test**: Search finds a retained word in < 1 s; rename/pin/archive behave (quickstart
V11, V12).

- [x] T060 [P] [US4] Write `tests/contract/test_search_api.py` first: `GET /api/v1/search`
  filters (project, space, member, since/until, author), excerpt highlights, `scope`, 400
  `query_too_short` (< 2 characters), FTS operators in user text treated as text, cleared text no
  longer found. [V]
- [x] T061 [US4] Implement `/api/v1/search` in `src/rubban/service/app.py` over
  `src/rubban/store/search.py`. [V]
- [x] T062 [P] [US4] Write `tests/contract/test_conversations_api.py` + `test_conversation_actions.py` first: `PATCH` title
  (≤ 200 chars, control characters refused) and archive (409 `running`), pin per viewer,
  `DELETE …/record` removes rows, plan documents and index entries; live `conversation` messages
  reach every open board. [V]
- [x] T063 [US4] Implement rename/archive/pin/clear routes and lifecycle events in
  `src/rubban/service/app.py`; CLI `rub conv rename|archive|unarchive|clear|search` in
  `src/rubban/cli/conversation.py`; keys in every locale. [V]
- [x] T064 [US4] `GET /api/v1/conversations/{c}/timeline` (lifecycle + observations selected by
  the conversation's own Claude session ids, so events from before a `/clear` stay with the
  earlier conversation; never content) with a contract test asserting no text field is present
  (FR-036). [V]
- [x] T065 [P] [US4] Board `board/src/app/Search.tsx` (filters, highlighted excerpts as LTR-isolated
  islands where needed, scope note), rename/pin/archive/clear menus, Archived filter, and
  `board/src/app/Timeline.tsx`; keys in every locale. [V]
- [x] T066 [P] [US4] Board `board/src/app/CommandPalette.tsx` (⌘K / Ctrl+K and a touch button): search,
  switch project, new conversation, open needs-you; keyboard and screen-reader tested; keys in
  every locale. [V]
- [x] T067 [US4] Presets (FR-019): `presets` in `src/rubban/config/models.py` (fields `name`,
  `mode` ∈ `normal|plan`, `model`, `brief`, `side_windows`; no permission field), presets API per
  contracts/service-api.md, shown in full before use in `NewConversation.tsx`, `--preset` in the
  CLI; covered by T021's safety test. [V]
- [x] T068 [US4] Project settings (FR-006, FR-018): `PATCH /api/v1/projects/{p}/settings`
  (owner; `history` ranges 1–3650 days / 50–20000 messages, `start_conversations`) writing the
  workspace TOML, `rub project set -w WS --max-age-days N --max-messages N --board-start on|off`,
  and an owner settings panel in `board/src/app/ProjectSettings.tsx`; contract test in
  `tests/contract/test_projects_api.py`; keys in every locale. [V]
- [x] T069 [US4] Performance test `tests/integration/test_scale.py` (`-m perf`): 20 projects, 200
  members, 5,000 conversations, 50,000 messages; list, Home and search each < 1 s (SC-004). [V]
- [x] T070 [US4] Playwright `board/tests/e2e/organise.spec.ts`: search in `en` and `ar`, rename,
  pin (second user does not see it), archive, clear, palette; 360 px + axe. [V]
- [x] G006 [G] Phase 6 quality gate
  PASSED 2026-10-20: P1–P4, perf, B1–B5 (177 e2e), R1, R2, R4 all PASS. Codex G006: 8 findings,
  1–4, 7, 8 fixed with tests; 5 (preset brief) → T081, 6 (search space filter) → T086.
  Chrome walkthrough: search with highlights, rename, pin, ⌘K palette, retention save (persisted,
  other limit kept). Found and fixed: the demo seeded conversations without lifecycle events, so
  every state read "source unknown"; the demo now records them and history.spec.ts covers both.

---

## Phase 7: User Story 5 — Plan first, then build, across repos (P2)

**Goal**: Plan-mode conversations with a truthful mode badge, plan documents shown under the plan
exception, reviewed marks and "Start implementation".

**Independent Test**: A member plan conversation shows its reported mode and plan document; a lead
plan reply can be marked reviewed (quickstart V8, V9).

- [x] T071 [P] [US5] Write `tests/unit/test_plans.py` first: `src/rubban/service/plans.py`
  captures the newest `*.md` in `<state>/plans/launch/<launch_id>/` into `plan_version` for the
  conversation the routing rule names (a capture after `/clear` goes to the new conversation),
  only when its sha256 is new; refuses symlinks and anything outside that folder; caps at 256 KB
  with `truncated`; keeps ≤ 20 versions; a version older than `max_age_days` disappears through
  the reconciler sweep **with no new message in the conversation**; clear removes every version
  and the launch folders. [V]
- [x] T072 [US5] Implement `src/rubban/service/plans.py` (capture on verified Stop and on open),
  the 10-minute retention sweep for records and plan versions in `src/rubban/service/reconcile.py`,
  and `plansDirectory` in per-launch settings for plan conversations (S3 outcome). [V]
- [x] T073 [P] [US5] Write `tests/contract/test_conversation_actions.py` (`test_review_*`) first: `POST …/reviews` for a
  reply and for a plan file; 409 `stale_target` for a changed hash or removed reply; a newer reply
  has no review (FR-042). [V]
- [x] T074 [US5] Implement reviews and the two-step `POST …/implement` (research R19): list the
  plan conversations holding each chosen member's folder; on `confirm`, stop them (records, plan
  versions, reviews kept), start normal conversations, report `started|stop_failed|start_failed`
  per member, return the plan text as an unsent `draft` (FR-044) in `src/rubban/service/app.py`.
  Integration test `tests/contract/test_conversation_actions.py` (`test_implement_*`) + `tests/integration/test_conversation_launch.py`: lead plan with two members still
  running → implement → both normal conversations running, no `folder_held`, plan records intact,
  one stop failure reported without affecting the other member. [V]
- [x] T075 [US5] Lead plan conversations (FR-041): starting a lead plan conversation with named
  members (board picker, `rub conv new --lead --plan --with M…`) also starts a plan conversation
  per named member (`plan_member` origin, `origin_id` = the lead's conversation); the lead template
  in `src/rubban/launch/lead_template.md` tells the lead which member sessions belong to the plan.
  Integration test in `tests/integration/test_lead.py`, plus a safety test that no ingest or
  message path can start, resume or stop a conversation. [V]
- [x] T076 [US5] Board `board/src/app/PlanPanel.tsx`: mode badge (value, source, age; text + icon),
  plan document labelled as a plan, Reviewed mark, "Start implementation" picker that fills the
  composer without sending; keys in every locale. [V]
- [x] T077 [US5] Safety test `tests/safety/test_launch_modes.py`: no code path sends keys to
  answer an ExitPlanMode dialog or switch modes (FR-043). [V]
- [x] T078 [US5] Playwright `board/tests/e2e/plan.spec.ts`: plan badge, plan document, review,
  implement draft; `ar` + 360 px + axe. [V]
- [x] G007 [G] Phase 7 quality gate
  PASSED 2026-10-20: P1–P4 (779), B1–B5 (188 e2e), R1–R4 all PASS. Codex G007: 8 findings, all
  fixed with red-proven tests (implement bound to confirmed holders + `holder_changed`, clear
  keeps successor plans, capture bounded to ownership interval, dir-fd walk with O_NOFOLLOW,
  bounded reads off the event loop, review captures first, A→B→A latest, mtime retention).
  Added in-phase: board lead-plan member picker (T075 board half). Contracts and data-model
  corrected to the lead-only plan folder, `conversation.implement`, `not_reviewed`, `--with`.
  Chrome: plan document, Reviewed mark, implement with a plan holder (stopped, started, draft in
  the box, unsent) and a normal holder (refused with link). Not directly tested: GET capture off
  the event loop (goes through asyncio.to_thread; the ingest path has a timing test).

---

## Phase 8: User Story 6 — Project brief (P2)

**Goal**: A per-project brief given to the lead and to ticked members, with revisions.

**Independent Test**: Brief ticked for one of two members; only that session got it; status and
board say so (quickstart V10).

- [x] T079 [P] [US6] Write `tests/unit/test_brief.py` first: `instructions.md` ≤ 16 KB; docs
  ≤ 50 files, ≤ 10 MB, names `[A-Za-z0-9._-]{1,100}`, no symlinks; each save creates revision
  n+1 and an immutable snapshot with a manifest; a tampered snapshot is rebuilt before launch. [V]
- [x] T080 [US6] Implement `src/rubban/config/brief.py` and `brief_revision` rows. [V]
- [x] T081 [US6] Launch wiring: the lead's generated CLAUDE.md imports the current snapshot
  (`src/rubban/launch/lead.py`); ticked members get `--append-system-prompt-file` (or the S4
  fallback) and `--add-dir` for docs; the conversation records `brief_revision_started` once
  (never overwritten) and each launch its `brief_revision`; untick → nothing passed. Integration
  tests assert argv per member and that resuming a revision-3 conversation under revision 5 keeps
  it marked outdated (FR-052). [V]
  Also (Codex G006-5): a preset with `brief: true` must give the brief to the launch it starts.
- [x] T082 [P] [US6] Extend `tests/safety/test_no_member_writes.py`: brief edit, snapshot,
  launch with brief write nothing under any member or root (FR-053, SC-008). [V]
- [x] T083 [US6] Brief API (`GET/PUT …/brief` with `base_revision` → 409 `stale_revision`, doc
  upload/delete) in `src/rubban/service/app.py`; CLI `rub brief show|edit|add-doc|rm-doc` and
  `rub member set M --brief on|off` in `src/rubban/cli/brief.py` / `member.py`;
  `rub status --show-config` lists the brief choice; keys in every locale. [V]
- [x] T084 [US6] Board `board/src/app/BriefEditor.tsx` (owner), per-member tick through
  `PATCH /api/v1/projects/{p}/members/{m}` `{brief}` (contract test in `tests/contract/test_projects_api.py`), "started with an older
  brief" notice with the resume explanation (US6 scenario 4); keys in every locale; Playwright
  cases in `board/tests/e2e/organise.spec.ts` (`ar`, 360 px, axe). [V]
- [x] G008 [G] Phase 8 quality gate
  PASSED 2026-10-20: P1–P4 (821), B1–B5 (198 e2e), R1–R4, R6 all PASS. Codex G008: 5 findings,
  all fixed with red-proven tests (dir-fd walk for every brief path via `paths.dir_at`, rm-doc
  through a validated descriptor, locked read, capped request bodies with 413, per-launch brief
  copy from verified bytes + sweep). Also: a brief change pushes conversation items so open boards
  refresh `brief_outdated`; G006-5 (preset brief) closed in T081. Chrome: brief save → revision 3;
  the revision-1 conversation shows "older brief … now at revision 3" with the resume note. Demo
  brief/plan blocks now record lifecycle events. Known gap: `brief_invalid` shows a generic
  sentence, not `params.reason`.

---

## Phase 9: User Story 7 — Spaces (P3)

**Goal**: Group projects into spaces; filter switcher, Home and search.

**Independent Test**: Two spaces, projects moved, filters work, deleting a space keeps projects
(quickstart V13).

- [x] T085 [P] [US7] Write `tests/unit/test_spaces.py` first: `spaces.toml` validation (slug
  `[a-z0-9-]{1,32}`, title ≤ 60 chars, unique names, a project in at most one space, unknown
  projects kept as missing); delete never touches workspace files; projects in one space share no
  brief, record or launch setting (FR-062). [V]
- [x] T086 [US7] Implement `src/rubban/config/spaces.py`, the five space routes in
  `src/rubban/service/app.py` exactly per contracts/service-api.md (contract tests in the
  existing `tests/contract/test_projects_api.py`), CLI `rub space …` in `src/rubban/cli/space.py`;
  keys in every locale. [V]
  Also (Codex G006-6): `GET /api/v1/search?space=` filters to that space's projects.
- [x] T087 [US7] Board `board/src/app/Spaces.tsx` (owner management) and space grouping/filter in
  `ProjectSwitcher.tsx`, `Home.tsx`, `Search.tsx`; Playwright cases in
  `board/tests/e2e/home.spec.ts` (Home, switcher, management) and `board/tests/e2e/organise.spec.ts`
  (search filter) (`ar`, 360 px, axe). [V]
- [x] G009 [G] Phase 9 quality gate
  PASSED 2026-10-20: P1–P4 (840), B1–B5 (210 e2e), R1–R4, R6 all PASS. Codex G009: 2 P2 findings,
  both fixed with red-proven tests (`spaces_too_large` before write; `spaces_revision` on the live
  summary, board reloads on change). Also fixed in-phase: PUT kept no-longer-project names; G006-6
  (search `space=`) closed in T086. Chrome: Home grouped by space with per-space needs-you; a
  rename on #/spaces reached a second open tab live.

---

## Phase 10: User Story 8 — Parallel conversations in separate copies (P3)

**Goal**: Behind the per-member opt-in, conversations run in Claude Code's own separate copies.

**Independent Test**: Opt-in on; two copy conversations run; the member's own folder stays free;
stopping says the copies are the user's (quickstart V14).

- [x] T088 [P] [US8] Write the tests first, in the existing `tests/safety/test_launch_modes.py`
  (static) and `tests/safety/test_no_member_writes.py` (runtime): without
  `worktrees = true` no argv ever contains `--worktree`; Rubban code never invokes git or deletes
  under `.claude/worktrees/` (static and runtime checks); the member-tree snapshot test allows
  only Claude Code's copy under the opt-in (Constitution II v1.5.0). [V]
- [x] T089 [US8] Implement copy conversations in `src/rubban/launch/conversation.py` (window
  `wt-<slug>`, folder claim on `<member>/.claude/worktrees/<slug>`, name `<member>-<slug>`,
  resume per S5), `rub member set M --worktrees on|off` (prints what it allows) and
  `PATCH /api/v1/projects/{p}/members/{m}` `{worktrees, confirm}` (refused without `confirm`). [V]
- [x] T090 [US8] Board: the "in its own copy" option only for opted-in members, the
  where-it-will-be notice before first start, and the "the copy is yours" notice on stop/archive;
  keys in every locale; Playwright cases in `board/tests/e2e/organise.spec.ts` (label, option,
  opt-in tick, `ar`, 360 px, axe) and `board/tests/e2e/zz-actions.spec.ts` (start in a copy, stop). [V]
- [x] G010 [G] Phase 10 quality gate
  PASSED 2026-10-20: P1–P4 (858), B1–B5 (223 e2e), R1–R6 all PASS. Codex G010: 3 findings, all
  fixed with red-proven tests (in-session /resume bound to the same copy and cwd; claims use the
  on-disk spelling on case-insensitive filesystems, old rows respelled on use; `wt-` reserved for
  copy windows). Chrome found and fixed: the new-conversation dialog showed the copy notice twice
  with two start buttons, and a renamed copy kept the old confirmation (now withdrawn on rename;
  unit test red-proven for both). Chrome: copy walk-1 ran beside studio's own conversation, stop
  said "the copy is yours", the folder was still on disk afterwards. Branching into a new copy is
  refused (not measured); contracts say so.

---

## Phase 11: Polish & cross-cutting

- [x] T091 [P] Docs: README (projects, conversations, history, plan mode, brief, spaces),
  `docs/example-workspace.md`, `docs/decisions.md` cross-links, CLI reference in
  `specs/002-spaces-and-history/contracts/cli.md` kept in sync. [V]
- [x] T092 [P] Arabic review list: every new `ar` key confirmed or listed in
  `i18n/ar/_review.json` (Constitution XI-b); parity check green. [V]
  (That file started with 002's keys but now lists the unconfirmed Arabic terms and keys across
  features, 001 to 008; each later feature adds its own, and an entry is deleted once confirmed.)
- [x] T093 Update the akhiq Project profile (`.claude/skills/akhiq/SKILL.md`) for new paths and
  the `perf` marker; prove any new check fails on known-bad input
  (`tests/safety/test_gates_fail_on_bad_input.py`). [V]
- [ ] T094 Run quickstart V1–V19 with the maintainer on the real host; record redacted results in
  `specs/002-spaces-and-history/checklists/quickstart-run.md`.
- [x] T095 Run `/akhiq.review` on the branch and resolve every BLOCKER/ERROR finding.
  Done 2026-10-20: 1 BLOCKER (thread/room clear left plans and reviews) and 5 ERRORs fixed with
  red-proven tests; warnings W1–W8 and INFO resolved (decisions recorded in the contracts).
  Whole-branch Codex: 10 findings fixed (schema v10: `launch_activation`, `exited_at`).
- [x] G011 [G] Final quality gate (full)
  PASSED 2026-10-20: P1–P5 (881 + perf), B1–B5 (61 unit, 223 e2e), R1–R9 and the 45 gate proofs
  all PASS. Crossed with T094 open: the quickstart run on the real host needs the maintainer.

---

## Phase 12: Follow-ups after G011 (maintainer requests, 2026-10-20)

- [x] T096 Remote Control from Claude Code's own hook signal (FR-084, D-27, research F-rc):
  `rub-hook` forwards `CLAUDE_CODE_BRIDGE_SESSION_ID` as `rc_session` (never spooled) or
  `rc_unknown`; `src/rubban/service/remote.py` keeps on/off/unknown/requested per launch in
  memory, trusts "off" only on a Claude Code with the `bridge_env` capability, and forgets ended
  launches; `launch/tmux.py` starts every Claude window without an inherited id; the board's
  `RemoteControl.tsx` and `Thread.tsx` show it with source and age. Tests:
  `tests/unit/test_ingest.py`, `tests/contract/test_hookfwd.py`, `tests/contract/test_composer.py`,
  `tests/integration/test_tmux_driver.py`, `board/tests/unit/live-refresh.test.tsx`. [V]
- [x] T097 Interrupt (FR-085, research F-esc): one Escape only with the working line on screen,
  no request pending, no dialog and no numbered choice; a turn seen stopped is recorded
  (`turn_interrupted_by_board`), since no Stop hook follows. `service/composer.py`,
  `service/state.py`; tests in `tests/contract/test_composer.py`, `tests/unit/test_state_lanes.py`. [V]
- [x] T098 Who a turn answers (FR-086): `turn_from` on working cards, from observations only.
  `service/live.py`; test `test_who_a_turn_after_a_board_message_answers`. [V]
- [x] T099 Parallel tests: `pytest-xdist` (`-n auto`, `-n0` for one process); licence recorded in
  `docs/dependencies.md`. [V]
- [x] T100 Record what landed on this branch outside 002's specify-to-tasks: the terminal tick-box
  picker (`src/rubban/cli/picker.py`, `cli/init.py`), the board design notes (`docs/design/**`),
  the developer script (`scripts/dev.sh`, `.env.example`, listening on loopback unless chosen)
  and the drafted specs `specs/003-*` to `specs/009-*` (drafts for later features, not part of 002).
- [x] T101 Run `/akhiq.review` on the branch again and fix every finding: Remote Control "off" is
  version-gated and an unreadable id is unknown; the board's Interrupt ends the turn; `rub member`
  saves under the config lock with a fresh read; compose, answers and the retention sweep run
  off the event loop; a command is never sent on top of a draft; conversation routes authorize
  once; commit messages are scanned for session links (R4 `--commits`). Commit-history rewrite
  for the two `Claude-Session:` trailers is the maintainer's (Constitution X).

---

## Dependencies & execution order

- **Phase 1 → Phase 2 → stories.** Spikes T005–T010 run in parallel first; their fallbacks may
  change US2, US5, US6, US8 tasks (applied at G002).
- **US1 → US2 → US3** are the MVP and run in that order (US2 needs conversations; US3 needs the
  shared launch module exercised by US2).
- **US4, US5, US6** depend on US1–US2 and are independent of each other.
- **US7** depends on US3 (projects) and US4 (search filters). **US8** depends on US2.
- Within a phase: tests before implementation; [P] tasks touch different files.

## Parallel examples

- Phase 2: T005–T010 (spikes) together; then T017 + T021 + T023 (test-first files) together.
- US4: T060 + T062 (tests), then T065 + T066 (board) while T063/T064 land.
- After G005: one agent per story US4 / US5 / US6 (python-engineer + board-engineer +
  i18n-specialist per the akhiq profile).

## Implementation strategy

1. **MVP (US1–US3)**: durable conversations, start/resume/branch, several projects with Home.
   Demo at G005: this alone answers "history, dates, grouping by project".
2. **P2 (US4–US6)**: search and organisation, plan mode, brief — the "architect" layer.
3. **P3 (US7–US8)**: spaces and separate copies.
Each phase ends shippable and gated; nothing in a later phase is needed to use an earlier one.
