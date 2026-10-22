---
description: "Task list for 007-workbench"
---

# Tasks: Workbench panes

The legend and rules are as in 006's tasks.md. It depends on 004 US4 (files service) and 008
(schema v14).

## Phase 1: Foundation

- [x] T301 v15 migration:
  - the `launch_record` rebuild with the new kinds;
  - `settings_change`, `file_version`, `file_note`, `file_mark`.

  Tests in `tests/unit/test_store.py`, including a migration with data. [V]
- [x] T302 `BoardCfg.tools`:
  - PATCH and GET settings;
  - settings history route and record;
  - the `tool_on` guard;
  - card `tools`.

  Tests in `tests/contract/test_projects_api.py`:
  - SC-002, parametrized: every 007 route 404s with its tool off;
  - a `start_conversations` edit keeps `tools` (W9.12);
  - `needs_files`. [V]
- [x] G301 [G] Gate.

## Phase 2: Files and notes (US1)

- [x] T303 Failing tests:
  - versions recorded at reply ingestion and when served (W9.7);
  - the cap of 20, never evicting annotated versions; notes reference `file_version.id`;
  - `stale_version` on preview and note placement (W9.8);
  - the send budget, reservation and concurrent sends (W9.9);
  - the JSON-quoted wire format with a hostile file name and an ESC (W9.10);
  - present and missing;
  - notes CRUD and its limits;
  - send through the compose path (the lock, waiting and state refusals, zero tmux when
    refused);
  - the exact wire text;
  - marks;
  - clear removes everything.
- [x] T304 `service/workbench_files.py` and the routes. [V]
- [x] T305 [P] Board:
  - Files pane;
  - pin layer on images, video frames and text, with PDF page notes as a list entry;
  - notes list and Send;
  - marks;
  - keys in every locale. [V]
- [x] G302 [G] Gate + Chrome K1, K2.

## Phase 3: PRs, Memory (US2, US3)

- [x] T306 Failing tests:
  - prs:
    - the canonical argv only and the filtered environment (hostile `GH_TOKEN`, `GH_HOST`
      and `GH_REPO` never passed);
    - the output parsing (CheckRun and StatusContext, unknown states);
    - every error outcome with gh faked, and stderr never returned;
    - the cache;
  - the safety AST scan;
  - memory:
    - the allow-listed names and the encoded memory dir;
    - the collision fixture fails closed (W9.1);
    - hard links and symlinks refused;
    - a credential file's inode is never served (W9.2);
    - the 256 KB cap.
- [x] T307 `service/prs.py`, `service/memory.py` and the routes. [V]
- [x] T308 [P] Board PRs & CI and Memory panes, with keys. [V]
- [x] G303 [G] Gate + Chrome K3, K4.

## Phase 4: Partner (US4). Ask Rubban (US6) deferred, not in this delivery

- [x] T309 Failing tests for partner (research W6, W9.3, W9.4):
  - owner only;
  - requires both switches;
  - its own session, a creation lock, dead-pane replacement (fake tmux);
  - launch kind;
  - the terminal serves it only while the tool is on;
  - on → off kills it and closes open sockets;
  - no composer route accepts it;
  - the open is recorded in `settings_change`.
- [x] T310 Partner (`launch/partner.py`) and its route; exclude the kind from the session
  filters; reconcile ends partner sessions for removed members. [V]
- [x] T312 [P] Board Partner (owner only) and the settings Tools section (with `needs_files`).
  Keys. [V]
- [x] G304 [G] Gate + Chrome K5, K7.

## Phase 5: Polish

- [x] T313 [P] Playwright K1–K8, axe.
- [x] T314 [P] i18n review; README "Workbench tools"; deferred US5 and US6 noted for the
  maintainer.
- [x] G305 [G] Final gate.
