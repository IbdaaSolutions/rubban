---
description: "Task list for 006-session-actions"
---

# Tasks: Session actions the owner presses

**Input**: `specs/006-session-actions/`: plan.md, spec.md, research.md, data-model.md,
contracts/, quickstart.md. Design: `docs/design/screens/sample-thread-1440.png` and
`workbench-1440.png` (the "Proposed · 006" slots).

**Tests**: required. The constitution mandates them for:

- IV: no action without a press; the lock blocks every send route; Restart adds no flag;
- II: no member writes;
- VIII: auth on every route;
- XI: key parity, no literals.

Every check must first fail on known-bad input. New tests go in the **existing per-area files**
(maintainer preference).

**i18n rule (Constitution XI)**: every task that adds a user-visible string adds its key to
**every** locale in the same task. Arabic is composed by the `i18n-specialist` from the concept;
unconfirmed entries go to `i18n/ar/_review.json`.

**Chrome validation**: at every `[G]`, run `scripts/dev.sh demo --composer --terminal --answer`
and check the phase's quickstart rows in Chrome.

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

- [x] T001 Extend `tests/fixtures/board_demo.py` (docstring lists the states) with:
  - two project prompts ("Run the tests", "Summarise what changed") and one for `studio`
    ("Open a PR");
  - one sent message in `studio`'s thread with a small generated PNG attachment, stored under
    the demo's state folder;
  - a session lock on `infra`'s conversation, by the owner;
  - keep `app`'s `rate_limit`.

  This depends on T004–T005 for the tables. Write the seed code here and run it at G002, so
  every later gate's Chrome check starts from these states (Codex review).
- [x] T002 [P] Add `Locations.attachments` (`<state>/attachments`) to `src/rubban/paths.py`,
  plus a test in `tests/unit/test_paths.py` that it is created 0700 under the state dir. [V]

---

## Phase 2: Foundational

**Purpose**: schema v13, repo functions, authz actions and card fields that every story uses.

- [x] T003 Write failing tests in `tests/unit/test_store.py`:
  - migration v12→v13 creates `saved_prompt`, `attachment` (with `state`) and `session_lock`
    with their CHECKs, and adds the nullable `room_message.kind`;
  - the unique open-lock index refuses a second open lock;
  - `ON DELETE CASCADE` from `conversation`.
- [x] T004 Implement v13 in `src/rubban/store/db.py` (`SCHEMA_VERSION = 13`), per data-model.md.
- [x] T005 Add to `src/rubban/store/repo.py`:
  - prompts: `list_prompts`, `add_prompt` (raises at the 50 limit), `update_prompt`,
    `delete_prompt`;
  - attachments: `add_attachment` (quota checked in the same transaction), `get_attachment`,
    `reserve_attachments` (atomic `uploaded`→`sending`, exact row count), `release_attachments`,
    `mark_sent` (with the message, one transaction), `attachments_for_messages`,
    `orphaned_attachments`, `delete_attachment_rows`;
  - `add_room_message(..., kind=None)`;
  - locks: `open_lock(conn, conversation_id)`, `lock_conversation`, `unlock_conversation`;
  - `launch_conversation_of(conn, launch_id)` if no helper exists.

  Tests in `tests/unit/test_store.py`. [V]
- [x] T006 Add `Action.PROMPT_EDIT` and `Action.SESSION_LOCK` to `src/rubban/service/authz.py`
  (any active user), with a test in `tests/unit/test_authz.py`. [V]
- [x] T007 Card, conversation and message fields in `src/rubban/service/live.py`:
  - `session_lock` (`{by, at}`, `by` the display name);
  - `retry_block_reason`, `compact_block_reason`, `restart_block_reason`;
  - `message_json.attachments` and `kind`;
  - `composer_block_reason`, `interrupt_block_reason` and both Remote Control reasons report
    `locked` first.

  Block precedence as in data-model.md. Tests in `tests/unit/test_state_lanes.py` or the
  existing live/card test file. [V]
- [x] T008 Board types and calls in `board/src/api.ts`:
  - `CardData` fields and message `attachments` and `kind`;
  - `prompts.list/create/update/remove`;
  - `uploadAttachment(target, file, onProgress)` (XHR for progress, raw body, CSRF header,
    one CSRF retry like `call()`), `removeAttachment`;
  - `compose(..., attachments)`, `retry`, `compact`, `restart`, `lock`, `unlock`;
  - `conversationAction` additions. [V]
- [x] T008a Add `image_path_read` and `typed_compact` at `(2, 1, 306)` to
  `CAPABILITIES` in `src/rubban/versioncheck.py` (research R1, R2), with
  `attach_block_reason` / `compact_block_reason` `too_old` and refusals (409 `too_old`) on the
  upload and compact routes. Test in `tests/unit/test_versioncheck.py` that 2.1.305 is refused
  and 2.1.306 passes (fails first on a copy without the entries). [V]
- [x] G002 [G] Phase 2 quality gate. Run T001's demo seed and confirm it loads.

---

## Phase 3: User Story 1: Saved prompts (P1) 🎯 MVP

**Independent test**: quickstart A1, A2.

- [x] T009 [US1] Failing contract tests in `tests/contract/test_composer.py` (prompts section):
  - CRUD round trip;
  - each error code;
  - the 50 limit;
  - `/compact` accepted, and `/permissions`, `/model x` and `/compact now` refused;
  - 401 without a cookie and 403 without CSRF;
  - a prompt is never sent by any prompt route (no tmux call);
  - an Arabic prompt round-trips byte for byte (FR-013).
- [x] T010 [US1] `src/rubban/service/prompts.py` (validation: scope, member exists in config,
  label and text limits, `text_problem`, the slash allowlist `ALLOWED_COMMANDS = ("/compact",)`)
  and the four routes in `src/rubban/service/app.py`. [V]
- [x] T011 [P] [US1] `board/src/app/SavedPrompts.tsx`:
  - chips (scope-first, then project, then "+ New") with an edit button per chip;
  - inserts at the caret through a ref from Composer;
  - horizontal scroll on phones.

  Keys `prompts.*` in every locale.
- [x] T012 [P] [US1] `board/src/app/PromptEditor.tsx`:
  - dialog or sheet with label, text and scope (this member or Lead / project);
  - Save, Delete with a confirm, Cancel;
  - `dir="auto"` on label and text (FR-013);
  - server errors from the catalogue (`prompts.errors.*`);
  - focus trap and Escape to close.

  Keys in every locale.
- [x] T013 [US1] Wire into `board/src/app/Composer.tsx` (room → `lead` scope, member thread →
  `member` scope). Refetch on save, plus vitest in `board/tests/unit` for insert-at-caret and
  ordering. [V]
- [x] G003 [G] Phase 3 gate + Chrome A1, A2 (390 and 1440).

---

## Phase 4: User Story 2: Attach an image (P1)

**Independent test**: quickstart A3, A4.

- [x] T014 [US2] Failing tests:
  - unit, `tests/unit/test_store.py` (attachments section): magic-byte sniff
    for each type plus a renamed text file, size cap, display-name sanitising, sweep of unsent
    uploads after 24 h;
  - contract, `tests/contract/test_composer.py`: upload, then compose with attachments, which
    delivers text + `\n` + absolute paths, each path existing under `<state>/attachments` and
    never under a member;
  - refusals: >5, duplicate ids, another conversation or project, already sent, another
    user's upload, too long with paths; nothing stays reserved after a refusal;
  - two concurrent composes with the same id: exactly one delivers (Codex review);
  - a delivery failure returns the rows to `uploaded`;
  - DELETE and the sweep never touch `sending` rows;
  - quota: the 21st unsent upload gives `upload_quota`;
  - partial retention pruning removes only the pruned messages' attachments and files, and a
    clear removes the whole folder;
  - GET is authorised with the attachment's project as target (authz called with it);
  - GET headers (nosniff, CSP, no-store) and 401;
  - DELETE only while unsent;
  - room send with an attachment.
- [x] T015 [US2] `src/rubban/service/attachments.py`:
  - `sniff`, `store` (streamed, capped, atomic, 0600 via `paths` helpers), `resolve_for_send`,
    `path_of`, `delete_for_conversation`, `sweep_unsent`;
  - `plans.clear_record` calls `delete_for_conversation` (whole record);
  - retention pruning calls `sweep`, which removes only orphaned `sent` rows and their files,
    stale unsent uploads, and files with no row. [V]
- [x] T016 [US2] Routes in `src/rubban/service/app.py`:
  - upload (card and conversation), GET and DELETE;
  - compose, conversation compose and `room_send` take `attachments`: reserve before
    `deliver`, mark sent with the message row, release on refusal or failure;
  - `message_json` lists them;
  - sweep at service start. [V]
- [x] T017 [P] [US2] `board/src/app/Attachments.tsx`: the Attach button (hidden file input),
  paste and drop handlers, chips (thumbnail, name, size, progress, error, remove), and the
  in-flight state reported to Composer. Keys `attach.*` in every locale.
- [x] T018 [US2] Wire into Composer (Send disabled while uploading, an empty text allowed with
  attachments, chips cleared after delivery). Thumbnails in the record in `Thread.tsx`
  (message view), with a fixed box and lazy loading. Vitest for the send-enable rule. [V]
- [x] G004 [G] Phase 4 gate + Chrome A3, A4 (390 phone file picker; 1440 paste).

---

## Phase 5: User Story 5: Lock a session (P2)

**Independent test**: quickstart A8.

- [x] T019 [US5] Failing tests:
  - `tests/contract/test_composer.py`: for every route that exists by now (compose card,
    compose conversation, room, attachments upload, interrupt card and conversation,
    remote-control on and off on card and conversation) a locked conversation gives 409
    `locked` and **zero** tmux calls. Retry and Compact add their own case in T023 and T026;
  - a lock requested while a fake paste is settling waits for it, and the next send is
    refused (Codex review: no key after a lock is recorded);
  - the timeline lists `locked` and `unlocked` with who and when;
  - `tests/contract/test_permission.py`: the permission answer gives `locked`;
  - lock and unlock round trip, `already_locked`, `not_locked`, survives a service restart
    (new app on the same DB), and Stop/Restart still work while locked;
  - safety `tests/safety/test_enter_is_guarded.py`: every public `Composer` method that presses
    a key calls `_lock_block` first (AST check, shown to fail on a copy without it).
- [x] T020 [US5] `Composer._lock_block(launch)` in `src/rubban/service/composer.py`, called
  first in `deliver`, `interrupt`, `remote_control_on`, `remote_control_off`, `answer` and
  `compact`. Lock and unlock routes (card and conversation) in `app.py` take the composer's
  per-launch lock of the bound launch before writing. The attachments upload checks the lock.
  `repo.conversation_timeline` merges `session_lock` rows as `locked` and `unlocked` events,
  and `Timeline.tsx` has their keys in every locale. [V]
- [x] T021 [P] [US5] `board/src/components/LockMark.tsx` (glyph, sr text and title). Use it on
  the rail row (`ThreadList.tsx`), AgentTile, the TabStrip tab, the queue row and the thread subline. Keys `lock.*`
  in every locale.
- [x] T022 [US5] The Lock toggle in `board/src/app/Toolbar.tsx` (`aria-pressed`). Composer
  locked line with Unlock. PermissionCard disabled with the line (Answer in terminal stays).
  Interrupt and the Remote Control menu items are disabled with the reason. The Lead room gets
  the same toggle and lock line (board-ui.md "Lead room"). Vitest for the
  disabled states. [V]
- [x] G005 [G] Phase 5 gate + Chrome A8.

---

## Phase 6: User Story 3: Retry after a rate limit (P2)

**Independent test**: quickstart A5.

- [x] T023 [US3] Failing contract tests (`tests/contract/test_composer.py`):
  - Retry delivers exactly `continue` only while `rate_limit`;
  - otherwise `not_rate_limited`;
  - refused while waiting or locked;
  - the record keeps it with `room_message.kind = 'retry'`; a typed "continue" has no kind;
  - a locked conversation gives `locked` and zero tmux calls.
- [x] T024 [US3] `RETRY_TEXT` and the retry routes (card and conversation) in `app.py`, plus
  `retry_block_reason` in `live.py` (from T007). [V]
- [x] T025 [P] [US3] `board/src/components/RetryButton.tsx` (pending and result line).
  - Placed in the thread's rate-limited notice (with the note), the rail row (`ThreadList.tsx`), AgentTile and the
    queue row.
  - The record shows a Retry tag for `kind: "retry"`.
  - Keys `retry.*` in every locale. [V]
- [x] G006 [G] Phase 6 gate + Chrome A5.

---

## Phase 7: User Story 4: Compact and Restart (P3)

**Independent test**: quickstart A6, A7.

- [x] T026 [US4] Failing tests:
  - Compact:
    - types `/compact` with `command=True` only when Idle or Ready to review with no request
      pending;
    - refused with a draft in the box (`not_submitted_draft`);
    - refused while Working;
    - a compose whose text is exactly `/compact` goes through `Composer.compact`
      (`command=True`), and `/compact` with attachments or more text is `slash_not_allowed`;
    - locked gives `locked` and zero tmux calls;
  - Restart:
    - refused while waiting;
    - refused **before stopping** for every preflight code (`not_resumable`,
      `board_start_disabled`, `unknown_member`, `missing_path`, `worktrees_not_enabled`,
      `unsupported`, `archived`): the window is still alive;
    - a relaunch failure after the stop gives `restart_failed`, and the conversation is
      stopped and resumable;
    - `launch_busy` while another start holds the member's launching lock;
    - stops then resumes with the same `start_mode` and Remote Control choice;
    - the new argv has no permission-bypass flag;
    - allowed while locked, and the lock remains;
  - `tests/safety/test_no_forbidden_calls.py` still passes: restart is not a message route.
- [x] T027 [US4] `Composer.compact` in `composer.py`, the compact routes in `app.py`, the exact
  `/compact` routing in the three compose routes, and `compact_block_reason` in `live.py`. [V]
- [x] T028 [US4] `resume_preflight(...)` (also called by `resume`) and `conversation.restart(...)`
  in `src/rubban/launch/conversation.py`, holding `lock.launching` across preflight, stop and
  relaunch. The restart routes (card and conversation) in `app.py`, and
  `restart_block_reason`. [V]
- [x] T029 [P] [US4] Compact and Restart in `board/src/app/StatusBar.tsx`, with confirm dialogs
  (the Working warning for Restart, `confirm_unknown` when resumability is unknown). After a
  restart, the thread follows the new card id. Keys `statusbar.compact*` and
  `statusbar.restart*` in every locale. [V]
- [x] G007 [G] Phase 7 gate + Chrome A6, A7.

---

## Phase 8: Polish & cross-cutting

- [x] T030 Confirm every quickstart row's starting state in the demo (seeded since G002).
- [x] T031 [P] SC-004: `tests/safety/test_no_member_writes.py` gains a service-level case. It
  snapshots a member folder, then runs prompts CRUD, upload, compose with an attachment,
  retry, compact (fake tmux), lock and unlock, and finds no change.
- [x] T032 [P] Playwright in `board/tests/e2e/zz-actions.spec.ts`: chips fill the box, attach
  (setInputFiles) then send shows a thumbnail, lock disables the composer, Retry on `app`,
  Compact confirm. Add A9 (Arabic, 390) to `i18n.spec.ts`, with axe AA light and dark.
- [x] T033 [P] The i18n-specialist reviews every new `ar` entry and records the unconfirmed
  ones in `i18n/ar/_review.json`. Run `scripts/check_i18n_parity.py`. [V]
- [x] T034 [P] Docs: README "On the board" section (saved prompts, attachments, Retry, Compact,
  Restart, lock), and `docs/research.md` index entries for 006 R1 and R2 (MEASURED).
- [x] T035 Run quickstart A1–A9 in Chrome. Time a 5 MB PNG from Attach to delivered on the
  demo (budget: under 10 s on loopback, SC-002; record the time). Full-tier checks.
- [x] G008 [G] Final gate.

---

## Dependencies & execution order

- Phase 1 → Phase 2 → stories. US1, US2 and US5 can run in either order after Phase 2. US3 and
  US4 rely on US5's `_lock_block` (their tests assert `locked`).
- Within a story: tests first, then service, then board.
- `[P]` board tasks run beside the service task of the same story once api.ts (T008) is in.

## Implementation strategy

MVP is Phase 3 (saved prompts). Each later phase is independently shippable behind its own
gate.
