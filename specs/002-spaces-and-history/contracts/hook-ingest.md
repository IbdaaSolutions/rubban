# Contract — launch settings and hook ingest (002 changes)

Extends [../../001-rub-mvp/contracts/hook-ingest.md](../../001-rub-mvp/contracts/hook-ingest.md).
The allow-list, secrets, spool rules and "a reply only from a verified Stop" are unchanged.

## Launch argv (per conversation launch)

```text
claude --name=<member | member-<slug> | lead>
       [--remote-control=<title>]  only when chosen (D-27): the launch's own choice, else the
                                   member's or the lead's, else the project's (default off);
                                   <title> is the name chosen for this launch, else --name's
       --settings=<state>/workspaces/<ws>/launch/<launch_id>.settings.json
       [--model=<model>]
       new:     --session-id=<uuidv7>
       resume:  --resume=<claude_session_id>
       branch:  --resume=<origin claude_session_id> --fork-session --session-id=<uuidv7>   (S1)
       plan:    --permission-mode=plan
       brief:   --append-system-prompt-file=<state>/briefs/<ws>/launch/<launch_id>/instructions.md  (S4, members)
                [--add-dir=<state>/briefs/<ws>/launch/<launch_id>/docs]                        (members and lead)
                each launch gets its own copy, written from the verified revision (removed once it ended)
                the lead instead imports a copy from its own folder: CLAUDE.md `@brief.md`
       copy:    --worktree=<slug>                                                         (S5, opt-in)
```
Never a bypass flag or a permission mode other than `plan` (Constitution IV; the safety test
covers every combination). Settings files are now per **launch** (a resume gets a fresh file and
a fresh secret, F3).

## Launch settings additions

- Every launch: `"tui": "default"` and `"remoteControlAtStartup": <the launch's choice>` (D-27).
  The general precedence is MEASURED (Claude Code settings docs: managed > command line >
  project local > shared project > user; see `docs/research.md` section 4.3). That Rubban's
  `--settings` outranks a user's `"tui": "fullscreen"` or `"remoteControlAtStartup": true` is
  INFERRED from that order, not measured separately for these two keys. Rubban therefore treats
  Remote Control state as unknown unless the pane shows the banner or the disconnect line. The classic renderer is
  needed because Rubban reads the pane's scrollback (Remote Control link, the dialog check before
  typing), which fullscreen replaces. Nothing else is added: no permission or inbound setting.
- Lead plan conversations: `"plansDirectory": "./plans/<launch_id>"`, inside the lead's Rubban-owned
  folder (S3: honoured only inside the project root; member plan conversations get none); files are
  captured into the conversation's `plan_version` rows (data-model).
- The hook command gains `--launch <launch_id>`.

## Envelope (v2)

Adds `"v":2`, `"launch":"<launch_id>"`, `"permission_mode":"…|null"` (from the payload). v1
envelopes (no `launch`) are still accepted and bound as in 001.

## Ingest changes

- Binding: an envelope with `launch` binds to exactly that launch; it is accepted only if the
  launch has a `hook_token_hash` and sha256(`token`) matches. `ws`/`member` must match the launch
  too (mismatch → dropped, observation `kind=other` with reason `launch_mismatch`).
- `permission_mode` updates `launch_record.permission_mode(_at)` (FR-040).
- **Routing by session id**: every event is attributed through `launch_conversation`
  (launch, `session_id`). An unknown `session_id` on a launch is dropped with `session_mismatch`,
  except a verified **SessionStart**, which (e.g. after `/clear`, F12) closes the current row,
  stops that conversation (lifecycle `ended`, source `hook:SessionStart`) and opens a new
  conversation (origin `after_clear`, same folder) with a new row; the folder claim moves to it. A
  replayed or late SessionStart for a session id the launch already had never reopens or rebinds.
- A Stop `reply` goes into the record of the conversation its own `session_id` maps to — a late
  Stop from before `/clear` lands in the earlier conversation, never the new one (Constitution VI).
  The same rule attributes observations (`observation.claude_session_id`) and plan captures.
- `last_activity_at` of the conversation updates on record rows and on lifecycle changes only
  (not on every tool event).
