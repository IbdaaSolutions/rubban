# Research: Session actions the owner presses (006)

Labels follow `docs/research.md`: **MEASURED** (source + date), **INFERRED**, **GUESSED**.
Code facts were read from the repository on 2026-10-21 (branch `006-session-actions`, base `main`
at `c3077cc`).

## R1 — Does Claude Code read an image named by absolute path in a prompt?

- **Fact (MEASURED, host, 2026-10-21, Claude Code 2.1.306, haiku)**: an interactive session in a
  throwaway folder, started in tmux. A bracketed paste of "What single colour fills this image?
  Answer in one word." plus a newline and the absolute path of a 64×64 red PNG, then Enter. The
  session showed `Read 1 file` and answered `Red`.
- **Fact (MEASURED, same run)**: it read the file through its Read tool. The image sat outside
  the session's folder, and the owner's permission mode on that host allowed the read without a
  prompt. In a stricter mode Claude Code may ask to read a path outside the project. That
  question is answered by the owner like any other (Principle IV).
- **Decision**: attachments are stored in Rubban's state folder and named by absolute path, one
  line per image, after the owner's text (FR-005). Rubban adds no `--add-dir` and changes no
  permission rule for them (Principle IV: the member's own rules stand). The thread notes this:
  "The agent may ask to read it."
- **Alternatives**: copying the image into the member folder was rejected (Principle II).
  Passing `--add-dir` for the attachments folder at launch was rejected. It widens what every
  session may read without asking, which is a permission change the owner did not make.

## R2 — Does a pasted `/compact` run as Claude Code's command?

- **Fact (MEASURED, host, 2026-10-21, 2.1.306)**: after one turn, a bracketed paste of
  `/compact` opened the slash-command menu with `/compact` on top. Enter ran it, and the
  conversation showed `❯ /compact` then `⎿  Compacted (ctrl+o to see full summary)`.
- **Fact (MEASURED, code)**: 002's `Composer.remote_control_on` already types a slash command
  through `_type_and_enter(command=True)`. That checks the input box holds only the command
  before Enter (`holds_only`), and it refuses with `not_submitted_draft` otherwise.
- **Fact (MEASURED, host, 2026-10-21, 2.1.306, review follow-up)**: the slash-command menu opens
  **above** the input box. With a draft ` keep the API notes` in the box and `/compact` pasted at
  its start, the box reads `❯ /compact keep the API notes`, and Enter would send the draft as
  compact instructions. So the box must hold exactly `/compact` (an equality check, not a prefix
  check), and the composer tests use both screens, redacted.
- **Decision**: Compact reuses that path: `Composer.compact(launch)`. It runs only while the
  lane is Idle or Ready to review and no request is pending (`_idle_block`), never with a dialog
  on screen, and with the box holding only `/compact`. The board says "Compact sent". Rubban
  does not claim the compaction finished: no hook result is relied on (Principle V).
- **Alternatives**: a `PreCompact` hook to confirm the compaction was considered and deferred to
  008, which owns status facts.

## R3 — Where does a lock live, and which routes does it guard?

- **Fact (MEASURED, code)**: the routes that type into a session are `compose` (card,
  conversation), `room_send` (to the lead), `interrupt` (card, conversation), `remote-control`
  on and off (card, conversation) and `permission`. The conversation routes resolve to the card
  routes (`compose_as`, `interrupt_as`, `remote_control_as`). A launch's conversation is
  `launch_conversation` (`repo.launch_conversation_id`-style lookups at repo.py:911).
- **Decision**: a new table `session_lock` (schema v13) holds one row per lock: conversation,
  locked by and at, unlocked by and at. The open lock is the row with `unlocked_at IS NULL`; a
  unique partial index allows one. One function, `locks.lock_of(conn, launch)`, resolves the
  launch's conversation and returns the open lock or None. It is called first in:
  `Composer.deliver`, `Composer.interrupt`, `Composer.remote_control_on`,
  `Composer.remote_control_off`, `Composer.answer`, `Composer.compact`, and Retry (which calls
  `deliver`). Putting it in the composer, the only module that presses keys (safety test
  `test_enter_is_guarded`), means no route can skip it. Each refusal has code `locked`.
- **Decision (Codex review)**: lock and unlock take the composer's per-launch `asyncio.Lock`
  (`Composer.locks[launch.id]`) for the launch currently bound to the conversation before
  writing, and `_lock_block` is read inside that same lock. A lock therefore takes effect once
  any in-flight action (a paste settling, Remote Control navigation) has finished, and no key is
  pressed after a lock is recorded. A test locks while a fake paste is settling and asserts the
  lock waits, then that the next send is refused.
- **Decision**: lock history is shown in the conversation's existing timeline: `locked` and
  `unlocked` entries with who and when, merged from `session_lock` rows by
  `repo.conversation_timeline` (no lifecycle CHECK change). A removed user shows as "a removed
  user".
- **Decision (review follow-up)**: the mutex is per **conversation**, shared by every typing
  action, lock and unlock, and Restart. Under it the live launch is re-resolved, so a lock or a
  send never acts on a launch that Restart has replaced. A `/clear` rebind carries an open lock
  to the new conversation.
- **Decision**: Stop, Restart and Resume are not guarded. The lock stays on the conversation
  across them, because it is keyed by conversation, not launch.
- **Decision**: the name is "session lock" in the catalogue and `session_lock` in code, to avoid
  clashing with `launch/lock.py` (file locks) and `launch_busy`.
- **Alternatives**: a column on `conversation` was rejected because it keeps no history of who
  unlocked. A lifecycle event kind was rejected because the kind CHECK needs a table rebuild,
  and the lock must be a current state, not just a log.

## R4 — Retry

- **Fact (MEASURED, code)**: Rate-limited is `card.error && card.reason == "rate_limit"` (005
  R4). The lane is Idle or Ready to review, which the composer already allows. No reset time is
  observed.
- **Decision**: `POST /api/v1/cards/{id}/retry` (and the conversation route) checks the card is
  Rate-limited now, then calls `Composer.deliver(user, launch, "continue")`. The board shows the
  translated label and note. The wire text is the constant `RETRY_TEXT = "continue"`. The record
  of replies keeps it like any message, with `room_message.kind = 'retry'` (a nullable column
  added in v13; NULL for every other message). A manually typed "continue" is not tagged. The board's draft is untouched,
  because Retry never reads or clears it.
- **Alternatives**: retrying from the queue without opening the thread was kept: it is still a
  press.

## R5 — Restart

- **Fact (MEASURED, code)**: `conversation.stop` and `conversation.resume` exist.
  `_check_resumable` raises `not_resumable` with a reason. Resume launches with
  `mode=c.start_mode` and Claude Code restores the permission mode (002 research F3). The
  safety test `test_no_forbidden_calls` forbids message routes from calling start, resume, stop
  or kill.
- **Decision**: a new route `POST /api/v1/conversations/{id}/restart` (and
  `POST /api/v1/cards/{id}/restart`, resolved to its conversation) in its own function,
  `conversation.restart(...)`. In order:
  1. refuse `waiting_on_me` while a request is pending (FR-012);
  2. **preflight every predictable resume refusal before stopping** (Codex review), through a
     `resume_preflight(...)` that `resume` itself also calls, so the two never drift:
     resumable (`not_resumable` with its reason), `board_start_disabled`, `unknown_member`,
     `missing_path`, `worktrees_not_enabled`, `unsupported` capability, `archived`;
  3. hold `lock.launching` for that member across preflight, stop and relaunch (inner,
     lock-free `_stop` and `_resume` steps), so no other start slips in between;
  4. stop with `ended_by="board"`;
  5. resume with the same origin, user and `remote_control` as the stopped launch, and
     `allow_unknown` only if the owner confirmed an unknown resumability, as Resume does today.

  If the relaunch still fails after the stop (`tmux_failed`, `claude_missing`), the route
  answers 409 `restart_failed` with the inner code. The conversation is then stopped and
  resumable, and the board shows the error plus the normal Resume action.

  It never adds a permission flag (FR-007, tested on the argv). A lifecycle event `restarted` is
  not added (CHECK rebuild); the existing `stopped` and `resumed` events record it.
- **Decision**: while Working, the board's confirmation says the turn will be cut off. The
  service does not refuse Working.

## R6 — Attachments: storage, upload, serving

- **Fact (MEASURED, code)**: the brief docs upload (`PUT .../brief/docs/{name}`) reads a raw body
  with `capped_body` and has no multipart. `paths.py` gives `ensure_private_dir`,
  `write_private_file`, `dir_at` (O_NOFOLLOW) and modes 0700/0600. Plans precedent:
  `<state>/plans/versions/<conversation>/…`, cleared by `plans.clear_record`.
- **Decision**:
  - Upload: `POST /api/v1/cards/{id}/attachments` with the raw image as the body and
    `Content-Type` naming it. It is capped at 10 MB + 1 byte read (413 `attachment_too_large`).
    The type comes from the magic bytes only: PNG `89 50 4E 47 0D 0A 1A 0A`, JPEG `FF D8 FF`,
    GIF `GIF87a`/`GIF89a`, WebP `RIFF....WEBP`. Anything else is 415 `not_an_image`. The header
    is ignored for the decision.
  - Storage: `<state>/attachments/<conversation_id>/<attachment_id>.<ext>`, dir 0700, file
    0600, written atomically. The name the owner gave is kept only as a display name, sanitised
    (at most 120 characters, no control characters or path separators). It never forms a path.
  - Row `attachment` (v13): id, conversation, launch, uploaded by and at, media type, size,
    display name, `state` (`uploaded`, `sending`, `sent`), `message_id` (null until sent).
  - Writes: the file goes to a temp name in the same dir, is fsynced and renamed, then the row
    is inserted. If the insert fails the file is unlinked. A sweep removes files with no row.
  - Quota (Codex review): at most 20 unsent uploads per user and 200 MB of unsent uploads in
    total, checked in the same transaction as the insert (409 `upload_quota`).
  - Send: `compose`, conversation compose and `room_send` accept `attachments: [id, …]` (at most
    5). Each must belong to the same conversation and project, be the sender's own upload, and
    be reserved atomically: `UPDATE attachment SET state='sending' WHERE id IN (…) AND
    state='uploaded' AND uploaded_by=?` must change exactly as many rows as ids were given
    (duplicates refused). Otherwise `bad_attachment`, with nothing reserved. On a refusal or
    failure the rows go back to `uploaded`; on delivery they become `sent`, with `message_id`
    set in the same transaction as the message row. DELETE and the sweep touch only
    `uploaded` rows; the sweep also returns `sending` rows older than one hour to `uploaded`.
    The delivered text is the owner's text, then `\n` and one absolute path per line. The total
    length is checked against `MAX_CHARS`. On delivery the rows get `message_id`. The thread
    record keeps the owner's text only, plus the attachment list.
  - Serving: `GET /api/v1/attachments/{id}` (BOARD_READ, authorised with the attachment's
    project as the target; today every active user may read every project, D-11, and the
    target is passed so future roles cover it). It is sent with its sniffed media
    type, `X-Content-Type-Options: nosniff`, `Content-Disposition: inline` and
    `Cache-Control: private, no-store`, only for an attachment whose conversation still exists.
  - Clean-up:
    - `plans.clear_record` deletes the whole conversation's attachments (rows and folder);
    - retention pruning deletes only the pruned messages' attachments: after
      `prune_conversation` / `prune_room`, `attachments.sweep` removes `sent` rows whose
      message no longer exists, and their files (Codex review: never the whole
      conversation's);
    - unsent uploads older than 24 hours are removed when the service starts and on each
      upload.
- **Alternatives**: base64 in the compose JSON was rejected: a third larger, and it holds the
  message until the upload ends, which is slow on a phone. Multipart was rejected: it would add a
  dependency (`python-multipart`) for one route.

## R7 — Saved prompts

- **Decision**: table `saved_prompt` (v13): id, workspace, scope (`project`, `member`, `lead`),
  member (for scope `member`), label, text, created by and at, updated by and at. Limits: 50 per
  (workspace, scope, member), label 1–80 characters, text 1–8,000 characters
  (`composer.MAX_CHARS`), no control characters (`text_problem`). A text starting with `/` must
  equal `/compact` exactly (FR-003).
- **Sending `/compact` (Codex review)**: a compose whose text is exactly `/compact` (after
  trimming) and has no attachments is routed by the service to `Composer.compact`, the same
  guarded path as the button (`command=True`, refuses a draft). `/compact` with attachments, or
  `/compact <more>`, is refused at compose with `slash_not_allowed`. Other text starting with
  `/` is the owner's own message and is sent as typed, as today.
- **Routes**: `GET/POST /api/v1/projects/{p}/prompts`, `PATCH/DELETE
  /api/v1/projects/{p}/prompts/{id}`. Any signed-in user (clarify Q4) with a new authz action
  `PROMPT_EDIT`.
- **Board**: chips above the message box. For a member thread: that member's prompts, then the
  project's. For the Lead room: the Lead's, then the project's. Then "+ New". Tapping inserts at
  the cursor (or replaces an empty box). Long-press or a small edit button opens the editor.

## R8 — How the board knows what is blocked

- **Decision**: `card_json` gains:
  - `session_lock` (`{by, at}` | null; `by` is the user's display name);
  - `retry_block_reason`, `compact_block_reason` and `restart_block_reason` (string | null),
    computed like `composer_block_reason`.

  When locked, `composer_block_reason`, `interrupt_block_reason`, both Remote Control reasons and
  the permission card's state all report `locked`. `conversation_json` gains `session_lock` too,
  so a stopped conversation shows it.
