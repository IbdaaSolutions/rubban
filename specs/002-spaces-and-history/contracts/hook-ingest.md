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
  INFERRED from that order, not measured separately for these two keys. Rubban therefore never
  takes Remote Control state from the command line: it comes from the hooks (below). The classic
  renderer is needed because Rubban reads the visible screen (the dialog check before typing),
  which fullscreen replaces. Nothing else is added: no permission or inbound setting.
- Lead plan conversations: `"plansDirectory": "./plans/<launch_id>"`, inside the lead's Rubban-owned
  folder (S3: honoured only inside the project root; member plan conversations get none); files are
  captured into the conversation's `plan_version` rows (data-model).
- The hook command gains `--launch <launch_id>`.
- Every Claude window Rubban starts runs as `env -u CLAUDE_CODE_BRIDGE_SESSION_ID <argv>`
  (research F-rc, measured): a session started from inside another Claude Code session, or from a
  tmux server started there, would otherwise inherit that session's Remote Control id, and its
  hooks would report another session's connection. `env` replaces itself with the program, so
  the pane's process id stays Claude Code's own (research E21; INFERRED from `env` exec'ing its
  program, not measured; the missing variable is: `test_tmux_driver.py`).

## Envelope (v2)

Adds `"v":2`, `"launch":"<launch_id>"`, `"permission_mode":"…|null"` (from the payload). v1
envelopes (no `launch`) are still accepted and bound as in 001.

Both versions add `"rc_session":"session_<id>"` when the hook's environment has
`CLAUDE_CODE_BRIDGE_SESSION_ID` matching `^session_[A-Za-z0-9]{8,64}$` (research F-rc: Claude
Code sets it while the session has an active Remote Control connection and removes it when the
connection ends). A value set in any other form is dropped and the line carries
`"rc_unknown":true` instead: it says neither on nor off. Absent means no connection. Both are
kept in a line cut to its identifying core, and never written to the spool (dropped there, like
a reply or a pending command: the id maps to the session's claude.ai address, Constitution VI,
X).

## Ingest changes

- Binding: an envelope with `launch` binds to exactly that launch; it is accepted only if the
  launch has a `hook_token_hash` and sha256(`token`) matches. `ws`/`member` must match the launch
  too (mismatch → dropped, observation `kind=other` with reason `launch_mismatch`).
- `permission_mode` updates `launch_record.permission_mode(_at)` (FR-040).
- `rc_session`: a live (not spooled) envelope of a launch proven by its hook secret sets that
  launch's Remote Control state in the service's memory: on with `https://claude.ai/code/<id>`, or
  off without it, as of the envelope's `received_at`; an older envelope never overrides a newer
  one, a SessionStart without it says nothing for a launch started with `--remote-control`, an
  envelope with `rc_unknown` says nothing, and "off" is concluded only when the installed Claude
  Code has the `bridge_env` capability (2.1.304, research F-rc), else the state stays unknown
  (contracts/service-api.md, Cards). A spooled line's `rc_session` is dropped and its silence says
  nothing. Never in an observation, the database or the log.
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
