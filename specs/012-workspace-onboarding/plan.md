# Implementation Plan: Set up and manage projects and agents from the board

**Branch**: `012-workspace-onboarding` | **Date**: 2026-10-23 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/012-workspace-onboarding/spec.md`

## Summary

Rubban starts without a project: `rub up` brings up the board only and, on a fresh host, prints a
one-time setup link (secret in the URL fragment) that creates the owner account in the browser.
A board wizard then scans folders the owner names (bounded, read-only, credential paths never
entered), lets them tick agents, review each, choose the lead's folder (Rubban's own, or e.g. a
project root with its own CLAUDE.md, per Constitution III v1.6.0) and create the project, writing
only Rubban's project file. A project's **Agents** page adds, edits, renames, archives, restores,
relocates and removes agents with the CLI's rules, serialised with launches by the workspace lock.
Projects can be archived and removed. Settings gains a readiness check and a danger zone (delete
removed records; full reset with a safe stop-then-delete sequence). The lead's roster moves from a
generated CLAUDE.md into the launch's one appended prompt file, so a chosen lead folder is never
written to.

## Technical Context

**Language/Version**: Python 3.14 (service, CLI); TypeScript 5 / React 19 (board).

**Primary Dependencies**: Typer/Click, FastAPI, sqlite3, tmux, existing board stack. **No new
dependency.**

**Storage**: state DB schema v20 → v21 (scan folders, setup token, aliases, removed agents and
projects, folder observations, two columns). Workspace TOML gains optional keys only
(data-model.md).

**Testing**: pytest unit (config rules, scan bounds and skip set, rename cascade, purge, reset
phases, readiness), contract (every new route: owner-only, unauthenticated refusals, setup link
rules and race, stale saves, 503 while resetting), integration (`rub up` board-only, `down`
semantics, lead in a chosen folder, archive guard vs. a concurrent start, reset blocked by a
session that will not stop), host H1–H3 with real `claude`; Vitest (wizard draft, overlap
wording choice); Playwright (wizard end to end at phone width, Agents page actions, danger zone,
Arabic, axe AA).

**Target Platform**: macOS (Apple silicon) host; Chrome/Safari desktop and phone.

**Project Type**: CLI + local web service + web board.

**Performance Goals**: scan returns or stops within 3 s for 10,000 folders (SC-005); Agents page
loads with observations in one request.

**Constraints**: nothing written under scan, member or chosen lead folders (SC-003); no Claude
credential path opened (SC-010); every new string in every locale; phone width first.

**Scale/Scope**: one owner; a handful of projects; tens of agents per project; scan folders of up
to tens of thousands of directories.

## Constitution Check

| Principle | Status |
|---|---|
| I Official CLI only | PASS — scans and readiness never open Claude's credential paths or the keychain (R7, SC-010); `claude --version` only; no Claude file is read (`opened_before` checks a folder's existence). |
| II Members not Rubban's | PASS — scans read names and signal entries only; Create/edit write only Rubban's project file; the lead's roster and brief go in a Rubban-owned appended prompt (R2), and `plansDirectory` is never relative in a chosen folder (R3); reset and purge delete only Rubban's folders. Diff tests (SC-003, SC-008), host H3. |
| III One member, one context | PASS (v1.6.0) — a chosen lead folder is an explicit, recorded, shown choice (`rub status --show-config`, board); its inherited files are decided as a member's; overlaps with members are warned and confirmed (FR-037/038). Members still never share a session. |
| IV Permissions stand | PASS — bypass keeps its per-member setting, notice and board display; nothing new answers prompts. |
| V Truthful state | PASS — folder states present/missing/unreadable/refused with time; readiness "seen before / not yet / unknown" with source, never "trusted" (R8); a lead shows when its roster changed since start; chosen-folder plan view says when plans cannot be shown (R3). |
| VI Real sessions only | PASS — `rub down -w` and `--board` never stop agents by stopping the board; nothing new is kept from sessions. |
| VII Documented interfaces | PASS with host tests — `--append-system-prompt-file` (measured single file), `claudeMdExcludes`, `plansDirectory` (measured fallback); H1–H3 before use. |
| VIII Private by default | PASS — listening unchanged; the only additions reachable without a session are the static setup page (no data) and one POST authenticated by a one-time, hashed, fragment-carried secret (R5), like sign-in authenticates by password; no route reveals whether an owner exists to a caller without that secret; all other routes owner-only with Origin/CSRF; scanning bounded to owner-named folders. |
| IX Generic tool | PASS — no workspace names; skip set uses generic home-relative paths. |
| X Public-safe | PASS — setup secret never logged or stored readable; docs use placeholders. |
| XI Multilingual | PASS — new keys in every locale; paths, commands, model names isolated LTR; the typed confirmation word is a catalogue value per locale. |
| XII Every screen | PASS — wizard, Agents page, danger zone designed phone-first, touch, AA. |

**Decisions to record** (docs/decisions.md): **D-31** Rubban starts without a project; the board
stops only explicitly (supersedes D-26's "service stops with the last project"); **D-32** setup
link for the first owner; **D-33** chosen lead folder and roster in the appended prompt
(Constitution III v1.6.0); **D-34** archive / remove / danger zone. Maintainer approvals are in the
spec's Clarifications (2026-10-23).

Post-design re-check: unchanged.

## Project Structure

### Documentation (this feature)

```text
specs/012-workspace-onboarding/
├── spec.md  plan.md  research.md  data-model.md  quickstart.md
├── contracts/api.md  contracts/cli.md
├── checklists/requirements.md
└── tasks.md
```

### Source Code

```text
src/rubban/
├── config/models.py            # member id, archived_at; lead folder/inherit/overlap_confirmed; project archived_at; lead-or-member rule
├── config/__init__.py          # save keeps ids; list_workspaces(include_archived)
├── discovery/candidates.py     # skip set (R7), count/time bounds, status; resolved re-check
├── discovery/overlaps.py       # new: resolved-path overlaps across projects (FR-018a)
├── discovery/observe.py        # new: folder observation (state, signals, inherited, seen_before)
├── store/db.py                 # v21
├── store/repo.py               # scan folders, setup token, aliases, removed rows, rename cascade, purge_removed
├── store/reset.py              # new: reset phases (R11)
├── launch/lead.py              # roster into the appended prompt; no CLAUDE.md; chosen folder cwd + excludes; roster hash
├── launch/conversation.py      # require_active guard; lead claim in chosen folder; prompt composition
├── launch/settings.py          # plansDirectory only for Rubban's own lead folder (or H2 result)
├── launch/project.py           # archived refusal; lifecycle checks (live threads, windows, requests)
├── service/readiness.py        # new: R8, shared by rub doctor and the route
├── service/setup.py            # new: setup token issue/verify, owner creation (R5)
├── service/manage.py           # new: project/agent/lead/scan-folder routes (contracts/api.md)
├── service/app.py              # register routes; first-start state; 503 while resetting; danger routes
├── service/authz.py            # Action.SETUP (owner)
├── service/runner.py           # start without a workspace
├── service/live.py, summary.py # setup/reset in summary; archived filtering
├── service/reconcile.py        # retention of removed rows; finish/report interrupted reset at start
├── cli/session.py              # up/serve/down semantics (R4); setup link print
├── cli/member.py               # rename, archive, restore, relocate, rm --clear-records
├── cli/project.py              # archive, restore, rm; lead folder
├── cli/folders.py              # new: rub folders
├── cli/doctor.py               # new: rub doctor, purge-removed, reset
├── cli/init.py                 # member ids; --lead-folder
board/src/
├── api.ts                      # new types and calls
├── app/router.ts               # /-/setup, /-/new-project, /<p>/agents (settings), /-/readiness, /-/danger
├── app/Setup.tsx               # new: account step (fragment secret)
├── app/Wizard.tsx              # new: steps, draft (localStorage, try/catch)
├── app/wizard.ts               # new: pure draft rules, suggested names/root/prefix
├── app/FolderPicker.tsx        # new: browse within scan folders
├── app/Agents.tsx              # new: list, actions, observations, lead section
├── app/AgentEditor.tsx         # new: one agent's fields (shared by wizard review and Edit)
├── app/OverlapNote.tsx         # new: overlap warnings and confirmation
├── app/Readiness.tsx           # new
├── app/DangerZone.tsx          # new
├── app/NeedsYouOverlay.tsx     # new: needs-you items answered in place (US9)
├── app/AgentRequest.tsx, QueueDetail.tsx, LeftPane.tsx, Header.tsx, CommandPalette.tsx, Conversation.tsx   # detail views reused in place; inline items in their conversation
├── app/Home.tsx, More.tsx, ProjectSettings.tsx, App.tsx   # Add project, Archived, links
i18n/{en,ar}/board.json, cli.json
tests/unit/test_config.py, test_discovery.py, test_store.py, test_retention.py, test_lead_roster.py, test_authz.py
tests/contract/test_projects_api.py, test_api_auth.py (+ new test_setup_api.py)
tests/integration/test_up_down.py, test_lead.py, test_member_rename_live.py, test_multi_project.py (+ new test_reset.py)
tests/host/test_spike_lead_folder.py (new: H1–H3)
board/tests/unit/wizard.test.ts (new); board/tests/e2e/home.spec.ts, organise.spec.ts (+ new setup.spec.ts)
docs/decisions.md (D-31 to D-34), README.md (start/stop, setup), docs/example-workspace.md
```

**Structure Decision**: existing layout; new modules only where a concern is new (setup, manage
routes, readiness, reset, overlaps, observation, two CLI groups, wizard and agents views). New tests
go in existing per-area files where one fits (maintainer preference); four new files are for
concerns with no existing home.

## Design notes

1. **One writer for project files.** Board routes and `rub member/project/lead` call the same
   `manage` functions, under the lock order of research R9 (reset barrier shared → `lock.config`
   → `lock.launching` for the agents concerned): load the file **inside the locks** → check
   revision → validate (models) → lifecycle checks → write → record `settings_change`. Every
   existing config writer (`cli/member.py`, `cli/project.py`, the settings and member routes in
   `service/app.py`) moves onto `manage`.
2. **Rename** = journal → DB transaction (name columns of research T1 + `agent_alias`) → project
   file → drop journal; finished on the next run if interrupted (R1). Names held by aliases or kept
   removed records are refused (`name_held`). Ref resolution (011 `refs`) falls back to aliases.
3. **Launch guard**: every launch path takes the reset barrier and its `lock.launching`, reloads
   the project file inside it and runs `require_active` on that fresh copy (start, resume, branch,
   restart, implement, side windows, lead requests); archived/removed → `LaunchRefusedError
   (agent_archived | agent_removed)`; archived project → `project_archived`. The folder claim
   uses `effective_folder_limit(folder)`: the lowest `[tickets] folder_limit` of every project
   with a member or lead in that resolved folder.
4. **Lead delivery**: `lead.write_prompt` gains the roster (and inlined brief); `write_folder`
   stops writing `CLAUDE.md`/`brief.md` and deletes stale ones in Rubban's own folder. With
   `[lead] folder`, cwd = folder and settings carry `claudeMdExcludes` from `[lead] inherit`.
5. **Scan** runs in a worker thread with a deadline, descriptor-based with no link followed (R7);
   results include overlaps and `seen_before`.
6. **Reset** as research R11, with `reset.json` checked by a middleware and by mutating CLI
   commands.
7. **Needs you in place (US9)**: one `NeedsYouOverlay` hosting the existing detail views
   (`AgentRequest.tsx` `RequestDetail`, `QueueDetail.tsx` per kind) in a `Modal`/sheet, opened by
   Needs you, the header count and the palette instead of navigating to `/-/queue/...`; in a
   conversation, the items whose `ref` belongs to it render inline above the composer (the
   existing `action-card` pattern of `AgentChoice.tsx`). The URL gains `?item=<id>` so Back closes
   the overlay. No service change: the same summary items and decision routes.
8. **Board**: the wizard reuses `AgentEditor` for its review step and the Agents page's Edit; all
   destructive actions use the existing confirm pattern; the danger zone asks for the password and
   the typed word.

## Complexity Tracking

No constitution violations (III amended to v1.6.0 by the maintainer, 2026-10-23).

| Cost | Why needed | Simpler alternative rejected because |
|------|------------|-------------------------------------|
| Rename cascade across name columns + alias table | History must follow a rename (FR-017) | Id columns in ~15 tables: large migration for a rare action |
| Reset state file + phased reset | A reset must never delete records while sessions run (FR-032a) | Deleting the DB file: breaks the live service connection and is not atomic |
| One unauthenticated POST (setup) | First owner from the browser (Q2) | `rub user add` only: maintainer asked for both |
