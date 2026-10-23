---
description: "Task list for 011-conversation-tickets"
---

# Tasks: Conversations as tickets

**Input**: `specs/011-conversation-tickets/`: spec.md, plan.md, research.md, data-model.md,
contracts/ (cli.md, api.md, session-instructions.md), quickstart.md.

**Tests**: required (Constitution workflow; II, IV, V, VI, VIII and XI behaviour needs automated
tests).
- New tests go in the files plan.md names; only `tests/unit/test_tickets.py`,
  `tests/host/test_spike_ticket_names.py` and `board/tests/unit/tickets.test.ts` are new.
- Every new check must first fail on known-bad input.
- Every new board/CLI string goes in every locale in the same task, Arabic composed by the i18n
  specialist (never translated word for word).
- Board strings say "conversation" and "thread", never "ticket" (Clarifications 2026-10-22);
  "ticket" appears only in the CLI and specs.

**Chrome validation**: at every [G] from Phase 3 on, run the demo board
(`tests/fixtures/board_demo.py` via `scripts/dev.sh demo`) and check the changed screens at 2000
wide, 1024 and 390 × 844, in English and Arabic.

Legend:
- **[P]** can run in parallel with the other [P] tasks of its phase (different files).
- **[V]** run the quick checks for the changed domains after it (akhiq profile, quick tier).
- **[G]** phase gate: `/akhiq.gate`, then `/akhiq.review` (at most twice per boundary).
- **[USn]** the user story the task serves.

## Phase 1: Setup and host facts

- [X] T001 [V] `tests/host/test_spike_ticket_names.py` (new, `-m host`, uses `tests/host/claude_probe.py`): **H1** two sessions in one git folder with `--name RB-1-api` and `--name RB-2-api`; from a third session `ListAgents` lists both and `SendMessage(to="RB-2-api")` reaches only the second (token echo); names with upper case, digits and hyphens accepted. **H2** a prompt asking to end with `[[title: اختبار العنوان]]` → Stop's `last_assistant_message` ends with that exact line. **H3** a session started with `-e RUBBAN_*` env (as `launch/tmux.py` does) runs `env` through its Bash tool and sees the vars. Record results with date and Claude Code version in `specs/011-conversation-tickets/research.md` (R4–R6) as MEASURED; if H1 fails, apply R4's lower-case fallback or stop and raise to the maintainer before Phase 4.
- [X] T002 [P] [V] `src/rubban/config/models.py`: `TicketsCfg(_Strict)` with `prefix: str | None = None` (1–6 ASCII letters, upper-cased on load), `lead_may_add_agents: bool = False`, `folder_limit: int = Field(default=3, ge=1, le=8)`; `Workspace.tickets: TicketsCfg = TicketsCfg()`; effective prefix = configured or derived: initials of the slug's words split on `-`/`_` when there are 2–4 words, else the slug's first two letters; upper-cased, letters only (`my-web-app` → `MWA`, `rubban` → `RU`); fallback `T` when the slug has no letters. Cross-project uniqueness check where workspaces are loaded together (`prefix_taken`). Tests in `tests/unit/test_config.py`: derivation (`my-web-app` → `MWA`, `rubban` → `RU`, `a-b-c-d-e` → first two letters `AB`), bounds 0/9 rejected, digits rejected, clash rejected. `examples/*.toml` gains a commented `[tickets]` block.
- [X] T003 [G] Phase 1 gate.

## Phase 2: Foundational (schema, tickets core, claims, addresses)

- [X] T004 [V] `src/rubban/store/db.py`: schema **v19** exactly as data-model.md: tables `ticket` (`title` "≤ 200 chars", `title_source IN ('first_message','session','user','migrated')`, `title_settled IN (0,1)`, `title_replies BETWEEN 0 AND 3`, `state IN ('open','closed','archived')`, unique `(workspace, number)`), `ticket_counter`, `ticket_prefix`, `ticket_agent` (PK `(ticket_id, agent)`, `added_by IN ('start','user','lead')`, `added_how IN ('started','mention','choice','lead_request','migrated')`), `ticket_event` (kinds as data-model.md; `detail` allow-listed, never text), `agent_request` (`state IN ('pending','approved','declined','expired')`, `choice IN ('start','switch','alongside')`, partial unique index on `(ticket_id, agent) WHERE state='pending'`); `conversation` ADD `ticket_id` (→ ticket), `thread_ref TEXT NOT NULL DEFAULT ''` + unique index `(ticket_id, thread_ref)`; `launch_record` ADD `session_name`. Data step `migrate_v19_data` per data-model.md "Migration" (oldest first; `plan_member` and `after_clear` join the origin's ticket; thread refs `member`, `member-2`; roster `migrated`; counter = max + 1; titles copied, settled). Schema **v20**: `folder_claim` rebuilt in place with `conversation_id` PK and non-unique `folder` index. Tests in `tests/unit/test_store.py` next to its migration undo helpers (v18 → v20: every conversation has a ticket; lead plan + member plans share one; numbers 1..n; running conversation keeps its claim) and `tests/unit/test_store.py` (CHECKs refuse bad values).
- [X] T005 [P] [V] `src/rubban/store/tickets.py` (new, pure): `format_ref(prefix, number)`, `parse_ref(text, current_prefix) -> RefQuery(prefix|None, number, thread|None)` accepting `1083`, `rb-1083`, `RB-1083-backend`, `RB-1083-backend-2`; `address(prefix, number, thread_ref, worktree)`; `next_thread_ref(existing, agent)` per data-model.md (`''` for the first thread; `backend`, `backend-2`; the starting agent's later threads `<agent>-2`, the Lead's agent name `lead`); `title_marker(reply) -> str | None` (last non-empty line, `^\[\[title:\s*(.+?)\s*\]\]$`; captured text kept exactly, directional marks included; None when empty, over 200 characters or containing a control character — never altered, FR-034). Tests in `tests/unit/test_tickets.py` (new): table of refs incl. junk, Arabic titles and RLM/LRM marks kept exactly, marker not on last line ignored, 201-char proposal ignored, control character ignored.
- [X] T006 [V] `src/rubban/store/repo.py`: `create_ticket(conn, ws, started_agent, …)` (counter in the same transaction), `ticket_by_ref`, `ticket_by_id`, `tickets(conn, ws, state, cursor)`, `roster(conn, ticket)`, `add_roster(…)`/`remove_roster(…)`, `ticket_event(…)`, `set_ticket_title(conn, ticket, title, source)` mirroring the title to every conversation of the ticket (002 search triggers keep working), `record_title_reply(conn, ticket, proposal)` (applies rules FR-032/033, settles at 3), `create_agent_request`/`decide_agent_request`/`expire_requests(now, 30 min)`, `tickets(...)` hides an unused bootstrap ticket (only `bootstrap = 1` with no message or reply row ever — no `pruned_at`, never cleared — no user title and no roster change; research R9); nothing is ever deleted. Tests: a non-bootstrap empty ticket, a renamed bootstrap ticket and a cleared one are listed. `create_conversation` takes `ticket_id`, `thread_ref`. `title_from_first_message` writes the ticket title. Tests in `tests/unit/test_tickets.py`: numbers never reused after clear/delete; title rules (replies 1–3 apply, 4 ignored, user rename stops); one pending request per agent.
- [X] T007 [V] `src/rubban/store/repo.py` `claim_folder(conn, folder, conversation, launch, *, ticket, agent, limit)`: inside the launch transaction count claims on the canonical folder (`>= limit` → `FolderFull(holders)`), refuse a second running conversation with the same `(ticket, agent)` (`AlreadyInTicket`); `move_claim`, `release_claim`, `release_ended_claims`, `folder_holder` → `folder_holders` updated for the new key. Tests in `tests/integration/test_folder_claim.py`: two claims on one folder OK, limit refusal names holders, same ticket+agent refused, concurrent claims from two threads never exceed the limit.
- [X] T008 [V] `src/rubban/launch/argv.py`, `src/rubban/launch/conversation.py`, `src/rubban/launch/tmux.py`, `src/rubban/launch/lock.py`: `start(...)` takes `ticket` and `thread_ref`; `--name` = address (R4, plus `-<worktree>`), stored as `launch_record.session_name`; tmux window per thread `t-<REF>` in `rub_<ws>_<member>` (worktree keeps `wt-<slug>`); launch lock stays per member (starts of one member are serialised; the folder count is still checked in the launch transaction — implementation note); `_launch_locked` refusals `folder_held` (now "full", with every holder) and the new `already_in_ticket`; stopping one conversation kills its window only (`tmux.kill_window`), the session when its last window goes. Replace one-per-member lookups (`find_session_launch`, `running_in_window`) with conversation-scoped ones; add `running_threads(ws, member)`. Member starts, resumes and branches refuse `busy_elsewhere` (holders listed) unless `alongside` (FR-020; the lead and separate copies are never busy); the board API takes `"alongside": true`. Tests in `tests/unit/test_argv_builder.py` (name = address), `tests/integration/test_conversation_launch.py` (two tickets start the same fake member in one folder, separate windows, stop one leaves the other; **SC-005**: Stop replies from both threads, interleaved and across a `/clear` in one of them, are each recorded only in their own conversation and ticket), `tests/unit/test_lock.py`. Branch and related starts create a new ticket (first thread = the new conversation); 002's "Start implementation" replacement conversations join the plan's ticket as further threads (`tests/integration/test_conversation_launch.py`).
- [X] T009 [V] `src/rubban/service/ingest.py`: v1 binding compares `session_title` with `launch.session_name` (fallback to name for pre-v19 launches); v2 unchanged (`env["member"]` vs member); `/clear` in a ticket thread creates the new conversation in the same ticket with `next_thread_ref` (spec edge case); (no deletion on launch end: R9 hides unused bootstrap tickets in lists). In-session `/resume` of a conversation of another ticket (ingest.py:391–417): claim moves as today, `ticket_event resumed_in` on both tickets, invariant breaks surfaced as states, nothing stopped (research R12; integration test in `tests/integration/test_conversation_launch.py`). Tests in `tests/unit/test_ingest.py`.
- [X] T010 [V] `src/rubban/launch/lead.py`, `src/rubban/launch/ticket_template.md` (new), `src/rubban/launch/ticket_lead_template.md` (new), `src/rubban/launch/lead_template.md`: generic lead `CLAUDE.md` (members, addresses rule, no per-ticket text); per-launch Rubban-owned instructions file in the state dir combining the brief (when given) with the ticket templates per contracts/session-instructions.md (`{{ref}}`, `{{address}}`, `{{roster}}`, `{{rub}}` = absolute path of the running `rub`, filled at runtime only), passed with one `--append-system-prompt-file`; member starting threads get `ticket_template.md` only. Nothing written under a member folder (Principle II scanner R6 stays green). Tests in `tests/unit/test_lead_roster.py` (placeholders filled once; text in a member role never re-expanded; no absolute home path in the template assets).
- [X] T011 [G] Phase 2 gate.

## Phase 3: User Story 1 - Open a ticket and see only its agents (Priority: P1) 🎯 MVP

**Goal**: every new conversation is a ticket with a ref; the board's left pane shows the open
ticket's roster; reopening restores it without starting anything.
**Independent test**: quickstart step 1.

- [X] T012 [US1] `src/rubban/service/app.py`, `src/rubban/service/live.py`: `POST /api/v1/projects/{p}/tickets` (and `POST …/conversations` as an alias creating a ticket), `GET …/tickets`, `GET /api/v1/tickets/{id}`, `PATCH /api/v1/tickets/{id}` (title, `lead_may_add`), `DELETE /api/v1/tickets/{id}/agents/{agent}` per contracts/api.md, with `authz` and CSRF as existing conversation routes; live `view` accepts `ticket`; `threads`/`meta` keyed by roster agent resolved to the ticket's conversations; new `ticket` message; cards gain `conversation`, `ticket`, `ref`, `address`; RosterAgent states per data-model.md "Derived" (FR-016). Opening never starts a session (FR-017). Tests in `tests/contract/test_conversations_api.py` (create, list, detail, roster states incl. `not_started` and `unknown`, non-owner refusals, CSRF) and `tests/contract/test_ws_security.py` (view with a ticket of another project refused).
- [X] T013 [P] [US1] `src/rubban/cli/ticket.py` (new) registered in `src/rubban/cli/__init__.py`: `list`, `show`, `new`, `remove`, `rename` per contracts/cli.md (`--json` language-neutral); `src/rubban/cli/conversation.py`: `CONV` accepts thread refs, `list` shows ticket ref; `src/rubban/cli/session.py` + `src/rubban/launch/project.py`: `rub up` and the board's project start start only the lead, in a `bootstrap` ticket (research R9), `--only MEMBER` starts a new ticket on it (FR-015). `i18n/{en,ar}/cli.json` keys in the same task. Tests in `tests/unit/test_cli_conv.py` and `tests/integration/test_up_down.py` (eight members configured → only lead running).
- [X] T014 [P] [US1] `board/src/app/tickets.ts` (new, pure): `parseRef`, `rosterOrder` (started agent first, then `added_at`), `agentStateKey`; `board/src/api.ts`: `TicketItem`, `RosterAgent`, `TicketDetail`, calls per contracts/api.md. Tests in `board/tests/unit/tickets.test.ts` (new).
- [X] T015 [US1] `board/src/app/router.ts`, `board/src/app/App.tsx`, `board/src/app/live.tsx`: route `#/p/<project>/c/<REF>[/<agent>]`; legacy `#/c/<uuid>` redirects to its ticket/thread; `view` sends the ticket; bare `#/p/<project>` opens the last ticket for this device (`localStorage` `rubban.ticket.last.<user id>.<project>`, every access in try/catch like `contextHidden.ts`; a remembered ticket that is gone or not visible falls back), else most recent, else New conversation on the Lead (FR-011a). Route `#/p/<project>/c/<thread ref>` opens that exact conversation (refs resolve to a conversation, research R12); the agent row offers its older threads.
- [X] T016 [US1] `board/src/app/ThreadList.tsx`, `board/src/app/Header.tsx`, `board/src/app/Thread.tsx`: left pane lists the roster (lead or started agent first), each row with thread ref and real state; "Show all agents" toggle appends other members dimmed with an "Add" action (no auto-start); header shows ref (isolated LTR) + title with its source; removing an agent from the row menu (confirm). Linked-threads wording (FR-022). Extend `board/tests/unit/no-ui-literals.test.ts` (or the catalogue check it uses) to fail when an English board string contains "ticket". All strings in `i18n/{en,ar}/board.json` in this task (i18n specialist for Arabic). Tests: `board/tests/e2e/board.spec.ts` (only roster listed; reload restores; show all; Arabic; 390 px; axe).
- [X] T017 [US1] `tests/fixtures/board_demo.py`: demo tickets with rosters, a stopped thread, a not-started agent; used by the e2e above.
- [X] T018 [G] Phase 3 gate (Chrome validation of the roster pane and ref header).

## Phase 4: User Story 2 - Bring an agent in only when needed (Priority: P1)

**Goal**: mentions and choices add agents; the Lead requests agents (confirmed unless "Lead may
add agents"); busy agents switch or run alongside with shared-folder warnings.
**Independent test**: quickstart steps 1–3.

- [X] T019 [US2] `src/rubban/service/app.py` `POST /api/v1/tickets/{id}/agents` with `choice` (`start`, `switch`, `alongside`); busy member without choice → 409 `busy_elsewhere` with holders; `folder_held` → 409 with holders; switch stops the other tickets' threads of that member (records kept, `ticket_event switched`). `src/rubban/cli/ticket.py` `add` with `--switch|--alongside|--yes`. Tests in `tests/contract/test_conversations_api.py` and `tests/unit/test_cli_conv.py`.
- [X] T020 [US2] `src/rubban/service/app.py` `room_send`: request gains `ticket`; each mention not in the roster is added (`mention`) and started **before** the paste; a start failure aborts the send with the agent named and nothing pasted; the lead prefix names addresses (`@backend (RB-1083-backend)`), the user's text unchanged. A mentioned roster member with no running thread resumes its latest thread (else starts `-N`) before delivery; a resume failure aborts the send, naming it. A mentioned member that is busy elsewhere or whose folder is full → 409 (`busy_elsewhere` / `folder_held`, holders listed), nothing pasted; the composer then opens the add dialog (T024) and resends after the choice. Tests in `tests/contract/test_room.py` (order: start then paste; failure pastes nothing; Arabic text byte-identical).
- [X] T021 [US2] `src/rubban/cli/ticket.py` `request-agent`, `roster`, `requests`, `approve`, `decline`; env verification as hook ingest (launch id + token hash, running **lead** launch only, ticket from the launch, never an argument); `--wait` default 100, max 110; one output line per contracts/cli.md; with the effective setting on, add and start (or resume) at once **only if the agent is not running for another ticket**; a busy agent always waits for the user's switch/alongside choice (FR-020; research R6). Test: setting on + busy member → `pending`. `src/rubban/service/reconcile.py`: expire pending requests after 30 min. Tests in `tests/integration/test_lead.py` (fake lead env: pending → approve → joined; plain shell → `not_a_lead_session`; a member launch's env refused; forged ticket impossible).
- [X] T022 [US2] `src/rubban/service/summary.py`, `src/rubban/service/app.py` `POST /api/v1/agent-requests/{id}`: `agent_request` needs-you items counted in `needs_you`; every needs-you item (cards included) carries its ticket `ref` so the queue names the conversation it belongs to (FR-018); decision with choice for busy members. Tests in `tests/contract/test_conversations_api.py` (counts, decide, non-owner refused, decided twice → `request_not_pending`).
- [X] T023 [US2] `src/rubban/service/live.py`: shared-folder warning per running conversation per research R8 (`read_only` from plan mode with source/age, `changing_now` from progress tool ∈ {Edit, Write, MultiEdit, NotebookEdit}, `may_change` otherwise incl. Bash, `unknown` when stale; `caution` when ≥ 2 not read-only); pushed on claim, mode and progress changes. Tests in `tests/unit/test_state_lanes.py` (each write state from crafted observations; plan + normal → info; two normal → caution; worktree never warns).
- [X] T024 [US2] Board: `board/src/app/AddAgent.tsx` (new: add/busy dialog — switch or run alongside, holders listed, folder-full refusal), `board/src/app/SharedFolderNote.tsx` (new: in roster rows and above the composer before `LockLine`; caution text "be careful asking for changes here" composed per locale), `board/src/app/Composer.tsx` (mentions add agents; ticket sent with room messages), `board/src/app/Queue.tsx`, `board/src/app/QueueDetail.tsx`, `board/src/app/CommandPalette.tsx`, `board/src/app/ThreadList.tsx` (`agent_request` kind with approve/decline and choice), "Lead may add agents" switch in the ticket header menu — never using Claude Code mode words or the mode badge (FR-014a). Needs-you rows show the conversation ref (FR-018). Strings in `i18n/{en,ar}/board.json` in this task. Tests: `board/tests/e2e/board.spec.ts` (mention adds; busy mention opens the dialog then sends; request approve; busy dialog; warning in both tickets; phone; Arabic; axe) and `board/tests/unit/tickets.test.ts` (warning wording choice).
- [X] T025 [US2] `src/rubban/cli/project.py` `rub project set --ticket-prefix --lead-may-add-agents --folder-limit`; `src/rubban/cli/ticket.py` `set REF --lead-may-add-agents on|off|project`; board project settings fields in `board/src/app/ProjectSettings.tsx` (+ i18n). Tests in `tests/unit/test_cli_conv.py`, `tests/contract/test_projects_api.py`.
- [X] T026 [G] Phase 4 gate (Chrome validation: request flow, busy dialog, warnings at all widths).

## Phase 5: User Story 3 - A name that settles (Priority: P2)

**Independent test**: quickstart step 4.

- [X] T027 [US3] `src/rubban/service/ingest.py` `_record_reply`: for the ticket's starting thread, `title_marker(reply)` → `record_title_reply` (FR-031–FR-033); reply stored unchanged; `ticket_event title_proposed/title_settled`; push `ticket`. Tests in `tests/unit/test_ingest.py` (replies 1–3 change it, 4 doesn't; member thread proposals ignored; user rename stops; no marker keeps the provisional title; Arabic exact).
- [X] T028 [P] [US3] Board: title source and settled mark in `board/src/app/Header.tsx`, rename everywhere at once via the `ticket` push; `board/tests/e2e/history.spec.ts` (provisional → proposed → settled with the demo's scripted replies; rename wins). Strings in `i18n/{en,ar}/board.json`.
- [X] T029 [G] Phase 5 gate.

## Phase 6: User Story 4 - Find and reopen any ticket by ID (Priority: P2)

**Independent test**: quickstart step 5.

- [X] T030 [US4] `src/rubban/service/app.py` `GET /api/v1/projects/{p}/refs/{ref}` (number, ref, thread ref, old prefixes via `ticket_prefix`); `src/rubban/cli/project.py` and the board settings: prefix change records the new prefix in `ticket_prefix`; a prefix is refused (`prefix_taken`) if another project uses it now **or** holds it in `ticket_prefix` (prefixes reserved for good, data-model.md); test: A `RB`→`AA`, then B asking for `RB` is refused and `RB-1` still opens A's ticket; search results carry `ref`. Tests in `tests/contract/test_search_api.py` and `tests/contract/test_conversations_api.py`.
- [X] T031 [US4] Board: `board/src/app/CommandPalette.tsx` "Open RB-1083" first for ref-like queries; `board/src/app/ConversationList.tsx`, `board/src/app/Search.tsx`, `board/src/app/DateGroups.tsx` list tickets with ref, title, roster chips and state (FR-050). Tests: `board/tests/e2e/history.spec.ts` (⌘K `1`, `XX-1`, `XX-1-<member>`; old prefix; each opens in under 5 s on the demo, SC-003), `board/tests/unit/tickets.test.ts`.
- [X] T032 [G] Phase 6 gate.

## Phase 7: User Story 5 - Close, stop and resume as one (Priority: P3)

**Independent test**: quickstart step 6.

- [X] T033 [US5] `src/rubban/service/app.py` `PATCH` state close/archive and `POST /api/v1/tickets/{id}/reopen` (reopen starts nothing; `resume` resumes each roster agent's latest thread, older threads untouched); `src/rubban/cli/ticket.py` `close`, `reopen [--resume]`, `archive`, `unarchive`, `clear` (all threads' records; retention per thread unchanged, FR-041). Per-thread outcomes reported separately. Tests in `tests/contract/test_conversations_api.py`, `tests/unit/test_retention.py`.
- [X] T034 [P] [US5] Board close/reopen actions with the confirm listing running threads, in `board/src/app/ConversationActions.tsx` (+ i18n). Tests: `board/tests/e2e/history.spec.ts`.
- [X] T035 [G] Phase 7 gate.

## Phase 8: Polish and cross-cutting

- [X] T036 [P] `docs/decisions.md`: D-29 (conversations as tickets; supersedes D-20's full thread list, extends D-23) and D-30 (several running threads per folder, folder limit, shared-folder warning; supersedes D-26 in part; delivers 004 US2); `README.md` "Conversations as tickets" section (placeholders only); note that the user may allow `Bash(rub ticket request-agent:*)` themselves; `specs/004-follow-agent-work/spec.md` US2 marked delivered by 011.
- [X] T037 [P] `src/rubban/cli/session.py` `rub status`: address and ticket per running session; `--show-config` shows `[tickets]`. Test in `tests/unit/test_cli_conv.py`.
- [X] T038 Run `specs/011-conversation-tickets/quickstart.md` end to end, including the host tests (`uv run pytest -m host tests/host/test_spike_ticket_names.py`), and record outcomes. **Outcome (2026-10-22):** host spikes H1–H3 pass (research "Host results"); the automated rows pass (pytest 2,017; board unit 253; e2e 799/0 across 6 sizes); the by-hand rows are covered by those e2e flows on the demo board (Playwright, all sizes, Arabic, axe) rather than by a person in Chrome. One integration test (`test_a_first_copy_launch_reads_the_members_project_layer_and_no_local_one`) failed twice in full parallel runs while the e2e suite ran at the same time, and passed in every run since (8 alone, 3 full): recorded as load-sensitive, not fixed.
- [X] T039 [G] Final gate: all profile checks, `scripts/check_i18n_parity.py`, `scripts/check_private_data.py`, gitleaks; `/akhiq.review`.

## Phase 9: Navigation after trying the build (Clarifications, second 2026-10-22 session)

**Goal**: conversations and agents both one tap away in the left pane; addresses are the IDs.
**Independent test**: open `/<project>/<REF>-<agent>` in a fresh tab → the Conversations tab is
drilled into that conversation with the agent's thread open; refresh → identical; `/…/agents/<agent>`
→ the Agents tab drilled into that agent.

- [X] T040 [P] `src/rubban/config/models.py`: project (workspace) names `api`, `term`, `i18n`, `console`, `assets` refused (`project_name_reserved`), so a board path never shadows the service's own (FR-005a). Test in `tests/unit/test_config.py`.
- [X] T041 Board router: clean paths with the History API (`/<project>`, `/<project>/<REF>`, `/<project>/<REF>-<agent>[-N]`, `/<project>/agents/<agent>`, and the existing non-project pages under clean paths too); every link built by one helper; old `#/…` addresses redirect once (`history.replaceState`). Tests: `board/tests/unit/` (parse/format round-trip incl. Arabic project names percent-encoded), e2e (deep link + refresh lands identically; old hash link redirects).
- [X] T042 Board left pane: tabs with icons (Conversations, Agents), drill-in with back, drawn from the route (FR-011b); Needs you pinned in both, collapsible per device, reopened by a new permission request (FR-018a). Phone: the same tabs on the project screen. Strings in every locale. e2e at every size + axe.
- [X] T044 Board: the user's messages on the inline-end side (FR-022a); `[[title: …]]` last line drawn as a "proposed title" tag, characters kept; shared-folder warning dismissable per device and thread, back when its situation changes; a confirm modal before any start into a folder other threads run in (FR-023a). Service: no warning for the lead's own folder (done; test in `tests/contract/test_conversations_api.py`).
- [X] T043 [G] Phase 9 gate.

## Phase 10: After use and the second review (2026-10-23)

- [X] T045 Empty tickets are dropped: `repo.drop_empty_tickets` (from `sweep_retention` in `src/rubban/service/reconcile.py`) removes a stopped ticket nothing was written in (`_UNUSED`: no message or reply, no prompt or turn end hook, no usage that cost anything (a session reports a zero sample as it starts), no user title, no roster change; nothing pinned, attached, captured or claimed; past a 60 s grace), with its conversations and launches; the plan reading is unlinked, not deleted; the counter steps back when it held the newest number; a new ticket clears them first, inside its start's transaction, so `rub up` restarts leave no gaps (FR-002 amended, data-model, research R9). Tests: also `tests/integration/test_lead.py`. Tests: `tests/unit/test_tickets.py`.
- [X] T046 Board Copy works over plain http from another device: a selected off-screen text box when the clipboard API is missing or refuses (`board/src/app/Messages.tsx`). Test: `board/tests/unit/markdown.test.tsx`.
- [X] T047 Review fixes (service): approve-and-switch checks the stop right (`ticket_routes.py`); a member running only in a separate copy is not "busy elsewhere" (`live.agent_state`); one running thread per agent per ticket tested (`AlreadyInTicket`); `list_tickets` pages by (time, number) through `repo.ticket_cursor` (API `before`, `rub ticket list`). Tests: `tests/unit/test_tickets.py`, `tests/contract/test_conversations_api.py`.
- [X] T048 Review fixes (board): the Lead named, never "room", where it is not in the conversation; Needs you fold mirrored in RTL and reopened outside render; one key for "Running in"; the Lead's grammatical gender in Arabic sentences; no Remove for the Lead (the service can neither remove nor add it back); a full-folder refusal names whose start it was (`member` in `folder_held`, so the board never titles a member's choice as the Lead's); iOS selection for Copy.
- [X] T049 Board: the board's own pages (Projects, Usage, Users, More) show the project opened last on this device (`readLastProject`/`writeLastProject` in `board/src/app/lastTicket.ts`, used in `App.tsx`), not the one the service started first; Home and search still span every project. Test: `board/tests/e2e/home.spec.ts`.

## Dependencies

- Phase 1 → Phase 2 → US1 (Phase 3) → US2 (Phase 4). US3 (Phase 5) and US4 (Phase 6) need only
  US1 and can run in parallel with US2. US5 needs US1 (and US2's switch/stop helpers for
  `close`).
- T001 (H1) blocks the "run alongside" parts of T008/T019–T024 if it fails.
- T004 blocks every repo task; T006 blocks T012+; T008 blocks T019–T021.

## Parallel examples

- Phase 2: T005 alongside T004 (pure module vs schema).
- US1: T013 (CLI), T014 (board pure helpers) in parallel after T012's API shapes are fixed.
- After US1: US3 (T027–T028) and US4 (T030–T031) in parallel with US2.

## Implementation strategy

MVP = Phases 1–3 (tickets, refs, roster pane, lead-only `rub up`). Then US2 (the on-demand and
shared-folder work the maintainer asked for), then US3/US4 together, then US5 and polish. Each
phase ends at a [G] gate with `/akhiq.review`.
