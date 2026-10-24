---
description: "Task list for 012-workspace-onboarding"
---

# Tasks: Set up and manage projects and agents from the board

**Input**: `specs/012-workspace-onboarding/`: spec.md, plan.md, research.md, data-model.md,
contracts/ (api.md, cli.md), quickstart.md.

**Tests**: required (Constitution workflow; I, II, VIII and XI behaviour needs automated tests).
- New tests go in the existing per-area files plan.md names; only
  `tests/host/test_spike_lead_folder.py`, `tests/contract/test_setup_api.py`,
  `tests/integration/test_reset.py`, `board/tests/unit/wizard.test.ts` and
  `board/tests/e2e/setup.spec.ts` are new.
- Keep tests few: one or two per behaviour that matters (security rules, data safety, the main
  path); the test lists in the tasks below are a ceiling, not a checklist. Run them once when a
  task is done; no planted-break proofs.
- Every new board/CLI string goes in every locale in the same task, Arabic composed by the i18n
  specialist (never translated word for word). Board strings say "agent" for a member.
- Throwaway config/state (`RUBBAN_CONFIG_DIR`, `RUBBAN_STATE_DIR`) and temp folders only; never a
  real repository (Principle II).

**Chrome validation**: once, at T052, on the new screens (390 × 844 and wide, English and Arabic).

Legend:
- **[P]** can run in parallel with the other [P] tasks of its phase (different files).
- **[V]** after the task, run the targeted tests once (and `tsc`/`ruff` for the files touched); no full-suite run per task.
- **[G]** phase gate: folded into T052. Run no per-phase gate, review or Chrome check; the final gate (T052) is the only one.
- **[USn]** the user story the task serves.

## Phase 1: Setup and host facts

- [X] T001 [V] `tests/host/test_spike_lead_folder.py` (new, `-m host`, uses `tests/host/claude_probe.py`): **H1** a lead started with cwd = a temp folder holding its own `CLAUDE.md` (a token instruction) and `--append-system-prompt-file` holding a roster with a second token → one reply shows it followed both. **H2** with `--add-dir <rubban plans folder>` and `plansDirectory` set to that absolute folder, a plan-mode turn writes its plan there (else note the fallback to Claude Code's default). **H3** start + one turn + stop leaves the folder's file list, contents and mtimes unchanged. Record results with date and Claude Code version in research.md (R2, R3, R6) as MEASURED; if H1 or H3 fails, stop and raise to the maintainer before Phase 5.
- [X] T002 [P] [V] `src/rubban/config/models.py`, `src/rubban/config/__init__.py`: per data-model.md — `Member.id` (12-char slug, generated when absent on save, never changed by edits), `Member.archived_at: datetime | None`, `Workspace.archived_at`, `Lead.folder: Path | None` (structural only: absolute, not one of Rubban's folders → `lead_folder_rubban`; existence is checked when chosen and at launch, so a vanished folder still loads), `Lead.inherit`, `Lead.detected`, `Lead.overlap_confirmed` as `{project, participant, path}` entries; `members` `min_length=0` with a model validator "a lead or at least one member" (`no_agents`); `list_workspaces(locs, include_archived=False)`; `save_workspace` keeps ids. Tests in `tests/unit/test_config.py`: pre-012 files load unchanged (examples/*.toml), id stable across edits, `no_agents`, lead folder rules, a project whose lead folder was deleted still loads, archived filtered.
- [X] T003 [G] Phase 1 gate (gate passed; review below).

## Phase 2: Foundational (schema, one writer, launch guard, owner action)

- [X] T004 [V] `src/rubban/store/db.py`: schema **v21** exactly as data-model.md (`scan_folder`, `setup_token` with `CHECK (id = 1)`, `agent_alias`, `removed_agent`, `removed_project`, `folder_observation` with its CHECKs; `ticket_agent.removed`, `launch_record.roster_hash`). Tests in `tests/unit/test_store.py`: v20 → v21 migrates an existing DB; CHECKs refuse bad values.
- [X] T005 [V] `src/rubban/store/repo.py`: scan folders (add resolved / rm / list), `rename_agent(conn, ws, old, new, agent_id)` rewriting every name column of research T1 in one idempotent transaction plus `agent_alias`; `resolve_agent_name(ws, name)` via aliases; `name_held(ws, name)` (alias, or removed agent with kept records); `mark_removed_agent`, `mark_removed_project` (with its retention); `settings_change` values of data-model.md. Tests in `tests/unit/test_store.py`: after a rename no row holds the old name; alias resolves; running the rename twice is a no-op; remove → recreate the same name refused while records are kept, allowed after purge with no history; rename → reuse the old name refused; rename into a removed name with kept records refused (SC-009 data part).
- [X] T006 [V] `src/rubban/launch/lock.py`, `src/rubban/service/manage.py` (new): `lock.reset_barrier(shared|exclusive)` on `<state>/reset.lock`; the one writer for project files used by board and CLI (plan design note 1), under the lock order of research R9: barrier (shared) → `lock.config` → `lock.launching` (sorted) → load inside the locks → revision check (`stale`) → validate → lifecycle check (live/starting launches, side windows, pending `agent_request`, claims → `agent_live` / `project_live` with what) → write → `settings_change` with source; rename with the journal of research R1 (finished by `manage` and at service start). Review carry-over from T002: `list_workspaces` now hides archived projects, so callers that must still see them pass `include_archived=True` (`cli/common.py` `ready_all`, `cli/session.py` `_users_db` and conversation short ids, `cli/project.py` prefix-clash check, `cli/member.py`, `cli/console.py`, `cli/space.py`) so an archived project's folders stay protected (Constitution II); `cli/common.py` `save()` also catches `ConfigError` (`lead_folder_rubban`). Move the existing writers (`cli/member.py`, `cli/project.py`, the settings and member routes in `service/app.py`) onto it. Functions: `create_project`, `add_member`, `edit_member`, `rename_member`, `archive_member`, `restore_member`, `relocate_member`, `remove_member`, `set_lead`, `archive_project`, `restore_project`, `remove_project`. Tests in `tests/unit/test_config.py` (validation parity with `rub member`) and `tests/integration/test_multi_project.py`: an archive racing a start never leaves both succeeding (FR-014); a rename cut after the journal, after the DB step and after the file step is finished on the next run with file and records agreeing (SC-009).
- [X] T007 [V] `src/rubban/launch/conversation.py`, `src/rubban/launch/project.py`, `src/rubban/launch/partner.py`, `src/rubban/store/repo.py`: every launch path (start, resume, branch, restart, implement, side windows, partner shell, lead request start) takes the reset barrier and its `lock.launching`, **reloads the project file inside it** and runs `require_active` on the fresh copy → `agent_archived`, `agent_removed`, `project_archived`; `effective_folder_limit(folder)` (lowest limit among the projects using that resolved folder) for every claim path (FR-018a). Tests in `tests/integration/test_conversation_launch.py`: each path refuses an archived member; a launch holding a `Workspace` loaded before the archive is refused; `rub up -w` refuses an archived project; `tests/integration/test_folder_claim.py`: two projects with limits 1 and 3 sharing a folder, started in both orders, never exceed 1.
- [X] T008 [P] [V] `src/rubban/service/authz.py`: `Action.SETUP` (owner only, like `PROJECT_SETTINGS`). Tests in `tests/unit/test_authz.py`.
- [X] T009 [G] Phase 2 gate (gate and review done; findings fixed).

## Phase 3: User Story 1 - Start Rubban without choosing a project (Priority: P1) 🎯 MVP

- [X] T010 [US1] [V] `src/rubban/service/runner.py`, `src/rubban/service/__main__.py`: `--workspace` optional; the service starts with no project and with no workspace file at all (FR-002). Tests in `tests/integration/test_up_down.py`.
- [X] T011 [US1] [V] `src/rubban/cli/session.py`, `src/rubban/cli/__init__.py`: `up`/`serve` without `-w` → board only, address printed, no tool check, never picks a project (FR-001); `down` per contracts/cli.md (no arg: list, stop nothing; `-w`: project only, board stays; `--all`; new `--board`; `--keep-service` with `--all`) (FR-003); `cli.json` keys in every locale. Tests in `tests/integration/test_up_down.py`: **SC-007** (no lead/agent process after `rub up`; board still up after `rub down -w` of the last project; `--board` leaves agents running).
- [X] T012 [US1] [V] `board/src/app/Home.tsx`, `board/src/app/App.tsx`, `src/rubban/service/live.py`: Home with no project shows the first-start empty state leading to Add project (wizard route placeholder until Phase 4); `i18n/*/board.json`. Tests: `board/tests/e2e/home.spec.ts` (no projects → empty state, phone width, Arabic). (`service/live.py` needed no change: the live feed already handles zero projects.)
- [X] T013 [US1] [G] Phase 3 gate (gate, Chrome check and review done; findings fixed).

## Phase 4: User Story 2 - First start: the setup wizard (Priority: P1)

- [X] T014 [US2] [V] `src/rubban/service/setup.py` (new), `src/rubban/cli/session.py`: setup token per research R5 (32 random bytes, SHA-256 + 15-min expiry in `setup_token`, replaced on each issue; link printed by `up`/`serve` only when no owner; never written to `service.log`); `POST /api/v1/setup/owner` in `src/rubban/service/app.py` (one `BEGIN IMMEDIATE` transaction; constant-time compare; rate limit as sign-in; signed-in session on success); `rub user add` takes the same write lock. Tests in `tests/contract/test_setup_api.py` (new): wrong/used/expired/replaced secret → 403 and no user; owner exists → 409; race between the POST and `create_user` → exactly one owner (**SC-004**); the secret never appears in any log line; every other new route refuses an unauthenticated caller (extend `tests/contract/test_api_auth.py`). Carry-over (T011): the setup-link print belongs here (`rub up` already names `rub user add` until then).
- [X] T015 [US2] [V] `src/rubban/discovery/candidates.py`: skip set of research R7 (Rubban's folders, Claude config folder, credential folders), descriptor-based walk (`O_DIRECTORY | O_NOFOLLOW` relative to the parent descriptor, `scandir(fd)`, no link followed), bounds 5,000 dirs / 2.5 s, `status` + `bound`, `refused` / `missing` entries. Tests in `tests/unit/test_discovery.py`: **SC-010** (fixture home with `.ssh`, `.claude`, `.aws`, Keychains: an `os.scandir`/`open` spy sees none of them opened), a directory swapped for a link between the check and the open is not followed (hook in the walker), 10,000-folder fixture returns within 3 s with `stopped_early` (**SC-005**), `PermissionError` → refused.
- [X] T016 [US2] [P] [V] `src/rubban/discovery/overlaps.py` (new): resolved-path overlaps (equal, ancestor, descendant) across all projects' members and lead folders. Tests in `tests/unit/test_discovery.py`.
- [X] T017 [US2] [P] [V] `src/rubban/service/readiness.py` (new): research R8 groups and checks, `seen_before` from `opened_before`, `checked_at`; no Claude file read. Tests in `tests/unit/test_versioncheck.py` (tool missing / too old / found; ttyd only when the terminal is on).
- [X] T018 [US2] [V] `src/rubban/service/manage.py`, `src/rubban/service/app.py`: routes of contracts/api.md for scan folders, browse, scan, inherited, readiness, `POST /projects` (create via `manage.create_project`, `path_changed`, `name_taken`/`prefix_taken` incl. removed projects, `overlap_unconfirmed`); `src/rubban/cli/folders.py` (new) `rub folders add|rm|list`. Tests in `tests/contract/test_projects_api.py`: owner-only without folder names in refusals (**FR-027**), outside-scan-folder refused, **SC-003** (diff of the scan folder before/after scan + create is empty), **SC-006** (board create == `rub init` with the same choices, member `id`s set aside). Review carry-over (Phase 3): every new route goes through `authorize` (`Action.SETUP`/`PROJECT_SETTINGS`) and is added to `tests/contract/test_api_auth.py` in the same change; owner-only is a server rule, not only a hidden link. Carry-over (T015/T016): routes use `discovery.is_skipped()` for scan-folder add (`rubban_folder`) and browse; call `cfg.with_ids(ws)` before `overlaps.Folders.load(..., replacing=ws)` (a member without an id can never be confirmed); an overlap confirmation is two `[lead] overlap_confirmed` entries from `confirmation_entries(overlap)`; `/scan` also returns `entries: [{path, state}]` for refused/missing folders; overlap views carry `participant`. Open R7 gaps to decide at the Phase 4 review: `~/.claude.json` folder entries are not in the skip set (reading it would read a Claude file), and a credential folder that is itself a link is matched by its link spelling.
- [X] T019 [US2] [V] `board/src/api.ts`, `board/src/app/router.ts`, `board/src/app/Setup.tsx` (new), `board/src/app/Wizard.tsx` (new), `board/src/app/wizard.ts` (new), `board/src/app/FolderPicker.tsx` (new), `board/src/app/AgentEditor.tsx` (new): `/-/setup` (clean path, matched before every other route) reads the fragment, strips it (`history.replaceState`), account form → signed in → wizard steps of spec US2 (readiness, folders, agents with review via `AgentEditor`, lead step placeholder until Phase 5, project with root/prefix/settings of FR-010a, create, start now); draft in `localStorage` per user with try/catch, never the password or secret (FR-008); `i18n/*/board.json`. Tests: `board/tests/unit/wizard.test.ts` (new: suggested names/root/prefix, draft never holds secrets), `board/tests/e2e/setup.spec.ts` (new: opens the exact URL `rub up` prints on a fresh load, fragment gone from the address bar; whole wizard at 390 × 844 in English and Arabic, resume after reload, used link refused, axe AA).
- [X] T020 [US2] [G] Phase 4 gate (gate, Chrome check and review done; findings fixed; full e2e 889 passed).

## Phase 5: User Story 7 - Choose the lead's folder (Priority: P1)

- [X] T021 [US7] [V] `src/rubban/launch/lead.py`, `src/rubban/launch/lead_template.md`: roster and inlined brief go into the launch's appended prompt (`write_prompt`) for every lead; `write_folder` stops writing `CLAUDE.md`/`brief.md` and removes stale ones in Rubban's own lead folder; `roster_hash` stored on the launch (research R2). Tests: one in `tests/unit/test_lead_roster.py` (roster, brief, plan and ticket sections in the one file; nothing written outside Rubban's folders).
- [X] T022 [US7] [V] `src/rubban/launch/conversation.py`, `src/rubban/launch/settings.py`: with `[lead] folder`, cwd = that folder, `claudeMdExcludes` from `[lead] inherit`, a folder claim on the resolved folder through `effective_folder_limit` (T007; shares the limit with a member there), `plansDirectory` per T001's H2 result (never relative in a chosen folder, research R3); missing/unreadable folder → `lead_folder_missing` (FR-039). Tests: **SC-008** in `tests/integration/test_lead.py` (a chosen folder is unchanged after start + stop) and one settings case in `tests/contract/test_launch_settings.py`.
- [X] T023 [US7] [V] `src/rubban/service/manage.py`, `src/rubban/cli/project.py`, `src/rubban/cli/init.py`: `PATCH /projects/{p}/lead` and the wizard's lead step use overlaps (T016) → `overlap_unconfirmed` until confirmed (FR-037, FR-038); `rub lead folder PATH | --rubban` with the same warnings and `--yes`; `rub init --lead-folder`; `rub status --show-config` shows the lead folder and what it loads. Tests: one in `tests/contract/test_projects_api.py` (lead folder with overlap confirmation). Review carry-over: `cli:manage.lead_folder_rubban` names `rub lead folder --rubban`; keep that spelling when the command is added.
- [X] T024 [US7] [V] `board/src/app/Wizard.tsx`, `board/src/app/OverlapNote.tsx` (new), `board/src/app/Thread.tsx`: lead step (Rubban's own / a folder I choose, picker within scan folders, overlap warnings with keep both / drop the agent / pick another); the lead's thread shows "the roster changed since this lead started" when `roster_hash` differs; chosen-folder plan view says when plans cannot be shown (if H2 failed); `i18n/*/board.json`. Tests: one e2e in `board/tests/e2e/setup.spec.ts` (lead step with an overlap).
- [X] T025 [US7] [G] Phase 5 gate.

## Phase 6: User Story 3 - Manage agents from the board (Priority: P1)

- [X] T026 [US3] [V] `src/rubban/service/manage.py`, `src/rubban/service/app.py`: agent routes of contracts/api.md (GET with live threads and observations; add; PATCH with `applies_to: new_threads`; rename refused while live; archive/restore/remove with `agent_live`, `no_agents`, `clear_records`); existing `PATCH /projects/{p}/members/{member}` served by the same code. Tests: `tests/contract/test_projects_api.py`: the main add/edit/archive/remove path, one `agent_live` refusal, one stale save (409), non-owner read-only. Review carry-over (Phase 2): board `errors.*` keys for manage codes the existing routes can emit (`rename_unfinished`, `liveness_unknown`, `unsafe_location`, `stale`, `agent_live`, `project_live`, `name_held`, `name_taken`) land here or earlier, with the routes that emit them.
- [X] T027 [US3] [V] `src/rubban/cli/member.py`: `rub member rename|archive|restore|relocate`, `rm --clear-records` via `manage`; `cli.json` keys. Tests: one in `tests/integration/test_member_rename_live.py` (rename keeps threads and old refs open, **SC-009**; refused while live).
- [X] T028 [US3] [V] `src/rubban/store/tickets.py`, `src/rubban/service/ticket_routes.py`, `src/rubban/service/live.py`: refs and thread links resolve through aliases; archived agents shown in rosters as archived and refused for add/mention (FR-015); removed agents keep "Former members" (011). Tests: one in `tests/unit/test_tickets.py` (refs resolve through aliases).
- [X] T029 [US3] [V] `board/src/app/Agents.tsx` (new), `board/src/app/AgentEditor.tsx`, `board/src/app/ProjectSettings.tsx`, `board/src/app/router.ts`: Agents page (list with folder, role, model, loads, running; Add agent via picker; Edit, Archive/Restore, Remove with record choice; lead section; actions hidden for non-owners; refusals with Stop actions; a running thread of an edited agent says it runs with the earlier settings; the project's change list labels every new `settings_change` value (FR-028)); `i18n/*/board.json`. Tests: one e2e flow in `board/tests/e2e/organise.spec.ts` (add, edit, archive, remove at phone width).
- [X] T030 [US3] [G] Phase 6 gate.

## Phase 7: User Story 4 - Add, archive and remove projects (Priority: P2)

- [X] T031 [US4] [V] `src/rubban/service/manage.py`, `src/rubban/service/app.py`, `src/rubban/cli/project.py`: project archive/restore/remove routes and `rub project archive|restore|rm` (`project_live`; name and prefix reserved while records are kept; `removed_project` keeps its retention; `GET /removed-projects` and history with `?removed=1`; `sweep_retention` ages removed projects' records with no project file); Home, switcher, spaces and `/projects` omit archived; `?archived=1` lists them. Tests: one contract test for archive/restore/remove and one in `tests/unit/test_retention.py` (a removed project's records age out).
- [X] T032 [US4] [V] `board/src/app/Home.tsx`, `board/src/app/ProjectSwitcher.tsx`, `board/src/app/ProjectSettings.tsx`, `board/src/app/Spaces.tsx`: Add project (wizard without the account step), Archived list with Restore, Archive/Remove in project settings with Stop in the refusal; `i18n/*/board.json`. Tests: one e2e in `board/tests/e2e/home.spec.ts` (add project, archived list).
- [X] T033 [US4] [G] Phase 7 gate.

## Phase 8: User Story 5 - Keep agents in step with their folders (Priority: P2)

- [X] T034 [US5] [V] `src/rubban/discovery/observe.py` (new), `src/rubban/service/manage.py`: folder observation per agent and lead folder (state, signals compared with the accepted `detected` baseline, inherited files with decided/excludable, seen_before, observed_at) stored in `folder_observation` on each Agents page load, never changing the baseline; `POST …/refresh` and `rub member refresh` accept the current signals (FR-018); newly found excludable files excluded until kept (FR-013); relocate re-decides inherited files (same path carries over) and marks earlier conversations not resumable when Claude Code cannot resume them (FR-018). Tests: one in `tests/unit/test_inheritance_scan.py` (a change stays shown until refreshed) and one launch refusal for a missing folder.
- [X] T035 [US5] [V] `board/src/app/Agents.tsx`: observation badges with time, Relocate, decide new inherited files, refresh detected; `i18n/*/board.json`. Tests: covered by the T029 e2e flow.
- [X] T036 [US5] [G] Phase 8 gate.

## Phase 9: User Story 6 - Readiness at a glance (Priority: P3)

- [X] T037 [US6] [V] `src/rubban/cli/doctor.py` (new): `rub doctor [-w] [--json]` from `readiness`; `board/src/app/Readiness.tsx` (new), `board/src/app/More.tsx`: Settings → Readiness with re-run; `i18n/*`. Tests: one in `tests/unit/test_versioncheck.py` (JSON shape). Carry-over (T017): `readiness()` returns codes, not prose (`source: claude_project_history`, `mode`, `state`, `seen_before`, `result`), so `rub doctor` and the board need catalogue keys for every code; extra fields `kind`, `state_source`, `mode`, `address`, `checked_at`; no terminal group when the terminal is off; folders are top-level (contracts/api.md to be aligned). `GET /readiness` goes through `authorize` (owner) and into `test_api_auth.py` (T018).
- [X] T038 [US6] [G] Phase 9 gate.

## Phase 10: User Story 8 - Danger zone (Priority: P3)

- [X] T039 [US8] [V] `src/rubban/store/repo.py` `purge_removed(conn)` per research R10 (threads, conversations, launches, plans, attachments rows then files, notes, search rows; sole-agent tickets deleted; shared tickets keep `ticket_agent.removed = 1`); retention in `src/rubban/service/reconcile.py` deletes removed rows at normal age. Tests: one in `tests/unit/test_retention.py` (only removed agents' records go; a shared ticket keeps others' threads). Review carry-over: purge/retention also deletes the purged agent's `agent_alias` and `removed_agent` rows, else a renamed-then-removed agent's old name stays held.
- [X] T040 [US8] [V] `src/rubban/store/reset.py` (new), `src/rubban/service/app.py`, `src/rubban/service/reconcile.py`, `src/rubban/cli/doctor.py`: reset per research R11 (exclusive reset barrier drains work under way; `reset.json` phases; 503 `resetting` for writes, starts and scans, and CLI refusal; stop all and verify; abort with nothing deleted; delete rows in one transaction then Rubban's files; keep `rubban.toml`; finish or report an interrupted reset at start); `POST /danger/purge-removed`, `POST /danger/reset` (password + typed word from the catalogue); `rub purge-removed`, `rub reset` (typed word only; stops the board first and leaves it stopped). Tests in `tests/integration/test_reset.py` (new), two only: a session that will not stop → nothing deleted and named (**SC-008**); a completed reset → the next `rub up` prints a setup link and member/lead folders are unchanged. Review carry-over: take a 'reset pending' marker (or `lock.service`) before waiting on the exclusive barrier so new shared attempts are refused first (flock has no writer preference).
- [X] T041 [US8] [V] `board/src/app/DangerZone.tsx` (new), `board/src/app/More.tsx`: two actions, what is and is not deleted, password + typed word, results with counts; owner only; `i18n/*/board.json` (the confirmation word composed per locale). Tests: one e2e in `board/tests/e2e/zz-actions.spec.ts`.
- [X] T042 [US8] [G] Phase 10 gate.

## Phase 11: User Story 9 - Answer what needs you where you are (Priority: P2)

- [X] T043 [US9] [V] `board/src/app/NeedsYouOverlay.tsx` (new), `board/src/app/AgentRequest.tsx`, `board/src/app/QueueDetail.tsx`: an overlay (desktop `Modal`, phone full-height sheet) hosting the existing detail views per item kind with the same actions; `?item=<id>` in the URL so Back closes it; "no longer needs you" state that accepts no action (FR-043); next item with "1 of N" after an answer (FR-044); for items the board may not answer, open the session's terminal sheet in place (FR-042); `i18n/*/board.json` only for new wording. Tests: one unit case next to the existing queue tests.
- [X] T044 [US9] [V] `board/src/app/LeftPane.tsx`, `board/src/app/Header.tsx`, `board/src/app/CommandPalette.tsx`, `board/src/app/App.tsx`: Needs you rows, the header count and palette entries open the overlay instead of navigating to `/-/queue/...`; Home's queue unchanged (FR-040, FR-044).
- [X] T045 [US9] [V] `board/src/app/Conversation.tsx`, `board/src/app/Composer.tsx`: items whose `ref` belongs to the open conversation render inline above the message box as they arrive (the `action-card` pattern of `AgentChoice.tsx`), with the busy-agent choice where it applies (FR-040).
- [X] T046 [US9] [V] `board/tests/e2e/board.spec.ts`: **SC-011** — one e2e: a request approved from Needs you leaves the same page and draft; Back closes the overlay.
- [X] T047 [US9] [G] Phase 11 gate.

## Phase 12: Polish and cross-cutting

- [X] T048 [P] `docs/decisions.md` (D-31 to D-34), `README.md` (start/stop, setup link, `rub folders`, `rub doctor`, `rub reset`), `docs/example-workspace.md`, `examples/*.toml` (commented `[lead] folder`, `archived_at`).
- [X] T049 [P] `tests/fixtures/board_demo.py`: demo with archived agent, removed agent, chosen lead folder, overlap, observations, readiness lines.
- [X] T050 i18n review of every new key by the i18n specialist (composed, one term per concept); `scripts/check_i18n_parity.py`.
- [X] T051 Run quickstart.md Q1–Q5 on a throwaway config; record Q5 (macOS privacy) result in research R7.
- [X] T052 [G] Final gate (`full`), `/akhiq.review`.

## Dependencies

- Phase 1 → Phase 2 → US1 (Phase 3) → US2 (Phase 4) → US7 (Phase 5) → US3 (Phase 6). US4
  (Phase 7) and US5 (Phase 8) need Phase 6's `manage` routes; US6 needs T017 only; US8 needs
  Phase 2 and T014 (setup link after reset).
- US9 (Phase 11) needs nothing from earlier phases (board only) and can be done first or in
  parallel with any phase.
- T001 (H1/H3) blocks Phase 5; its H2 result decides T022's `plansDirectory`.
- T004 blocks every repo task; T006 blocks every route and CLI change; T015/T016 block T018.

## Parallel examples

- Phase 1: T002 alongside T001.
- Phase 4: T016 and T017 alongside T015.
- After Phase 6: Phase 7 and Phase 8 in parallel; Phase 9 any time after T017.

## Implementation strategy

MVP = Phases 1–4 (board-only start, setup link, wizard creating a project). Then the lead folder
(the maintainer's own setup needs it), then the Agents page, then projects and folder upkeep, then
readiness and the danger zone. Each phase ends at a [G] gate with `/akhiq.review`.
