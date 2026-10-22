# Implementation Plan: Session actions the owner presses

**Branch**: `006-session-actions` | **Date**: 2026-10-21 | **Spec**: [spec.md](./spec.md)

**Input**: Feature specification from `specs/006-session-actions/spec.md`

## Summary

006 adds six owner-pressed actions to the board, each through the existing guarded paths:

- **saved prompts**: shared chips that fill the message box;
- **attach image**: uploaded to Rubban's state, named by absolute path in the message;
- **Retry**: sends "continue" while Rate-limited;
- **Compact**: types `/compact` like 002's `/remote-control`;
- **Restart**: checks resumable, then stops and resumes;
- **session lock**: per conversation, blocks every route that types into the session.

Both platform assumptions were measured on the host (research R1, R2). The lock is checked
inside the composer, the only module that presses keys, so no route can skip it (R3).

## Technical Context

**Language/Version**: Python ≥ 3.14 (service). TypeScript 6.0.3 and React 19.3.1 (board), as in
`board/package.json` (unchanged since 005).

**Primary Dependencies**: unchanged. **No new runtime or dev dependency.** Uploads use raw
bodies (R6), not multipart.

**Storage**: SQLite schema v12 → v13, which adds `saved_prompt`, `attachment` and
`session_lock` (data-model.md). Image files go under `<state>/attachments/<conversation>/`,
dir 0700, file 0600.

**Testing**:

- pytest:
  - store and migration (`tests/unit/test_store.py`);
  - contract: routes and lock coverage on every send route (`tests/contract/test_composer.py`,
    `test_conversation_actions.py`, `test_room.py`, `test_permission.py`);
  - safety: no member writes, Enter guarded, restart outside message routes, no permission
    flag on restart (existing `tests/safety/*` files);
- vitest: composer chips, attachment chip state, lock marks (existing `board/tests/unit` files
  where they fit);
- Playwright: `board/tests/e2e/zz-actions.spec.ts` and `i18n.spec.ts`, axe AA in en and ar.

**Target Platform**: as 005: current Chrome, Safari and Firefox, desktop and mobile; the
service on macOS.

**Project Type**: web application (Python service + React board).

**Performance Goals**: a 5 MB phone screenshot uploads and is named in the message in under
10 s on a home network (SC-002). Upload is streamed to disk with a 10 MB cap. Card fields add
one indexed lookup per card.

**Constraints**:

- Nothing is written under a member folder.
- The lock is checked before any key.
- Restart never stops a conversation it cannot resume.
- Every string is in every locale; logical properties only.

**Scale/Scope**: 3 tables; about 12 routes; about 6 board components (SavedPrompts,
PromptEditor, AttachmentChips, RetryButton, LockToggle, LockMark) and 6 touched; about 70
catalogue keys per locale.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-checked after Phase 1 design.*

| Principle | Status | How |
|-----------|--------|-----|
| I Official CLI only | PASS | Nothing calls Claude except typing into the user's own sessions. Restart uses `claude --resume` as 002 does |
| II Members not Rubban's | PASS | Attachments and prompts live in Rubban state. No `--add-dir`. The safety test scans member folders before and after each action (SC-004) |
| III One member, one context | PASS | Prompts are scoped. An attachment is accepted only for its own conversation |
| IV Permissions stand | PASS | Every action is a press, through the composer's guards. The slash allowlist is `/compact` only. Restart keeps the start mode and adds no flag (tested). The lock also blocks permission answers. Nothing is on a timer |
| V Truthful state | PASS | Compact says "sent", not "compacted". No reset time is shown. The lock shows who and when |
| VI Real sessions only | PASS | Attachments are part of the owner's own board message, which the conversation exception allows the thread to keep; they are not tool input or output. They stayunder the conversation's retention and clear. The terminal and the Claude app stay open while locked |
| VII Documented interfaces | PASS | Both platform facts were MEASURED (R1, R2) and recorded as capabilities at 2.1.306 (`image_path_read`, `typed_compact`); older versions refuse Attach and Compact. Typed slash commands follow 002's measured precedent |
| VIII Private by default | PASS | Every new route is signed in, with CSRF on writes. Images are served with nosniff, a sandbox CSP and no-store. No new listener |
| IX Generic tool | PASS | The demo uses invented names |
| X Public-safe repo | PASS | No real data. Probe output is redacted to placeholders |
| XI Multilingual and RTL | PASS | Keys go to every locale in the same task, composed per locale by the i18n specialist. File names and paths are LTR islands. Saved prompts are user data, never translated. The "continue" wire text is not user-visible copy |
| XII A board for every screen | PASS | Chips scroll on phones, targets are 44px, editors use a sheet on phones. axe AA in both themes and locales |

Post-design re-check: PASS. No amendment needed. Complexity Tracking is empty.

## Project Structure

### Documentation (this feature)

```text
specs/006-session-actions/
├── plan.md  research.md  data-model.md  quickstart.md
├── contracts/ (service-api.md, board-ui.md)
├── checklists/requirements.md
└── tasks.md
```

### Source Code (changes)

```text
src/rubban/
├── paths.py                 # Locations.attachments
├── store/db.py              # v13: saved_prompt, attachment, session_lock
├── store/repo.py            # prompts CRUD, attachments, locks, prune hooks
├── service/authz.py         # PROMPT_EDIT, SESSION_LOCK
├── service/composer.py      # lock check first in every key-pressing method; compact(); RETRY_TEXT
├── service/attachments.py   # NEW: sniff, store, resolve, delete, sweep
├── service/prompts.py       # NEW: validation (limits, slash allowlist)
├── service/plans.py         # clear_record also clears attachments
├── service/live.py          # card/conversation/message fields
├── service/app.py           # routes (prompts, attachments, retry, compact, restart, lock)
└── launch/conversation.py   # restart()

board/src/
├── api.ts                   # new calls and fields
├── app/Composer.tsx         # chips row, attach, upload state, lock line
├── app/SavedPrompts.tsx  PromptEditor.tsx  Attachments.tsx   # NEW
├── app/Thread.tsx           # record thumbnails, Retry notice, lock subline
├── app/StatusBar.tsx        # Compact, Restart
├── app/Toolbar.tsx          # Lock toggle
├── app/TabStrip.tsx  Queue.tsx  ThreadList.tsx   # lock mark, Retry (ThreadList is the rail row)
├── components/AgentTile.tsx  PermissionCard.tsx  # Retry, lock mark
└── components/LockMark.tsx  RetryButton.tsx   # NEW

i18n/{en,ar}/board.json       # actions.*, prompts.*, attach.*, lock.*, errors.*
tests/fixtures/board_demo.py   # demo seeds for 006
```

**Structure Decision**: the existing web-application layout (`src/rubban`, `board/`, `i18n/`,
`tests/`) is unchanged. Two new service modules keep validation out of `app.py`, which is
already large.

## Complexity Tracking

Empty: no violations.
