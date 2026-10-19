# Contract — hook forwarding and launch settings

## Generated launch settings (`<state>/workspaces/<ws>/launch/<member>.settings.json`)

Passed with `claude --settings <file>`. Rubban writes it, owner-only, on every
`up`. It never touches member or user settings files (FR-022), and it merges
with them (docs/research.md §4.3–4.4).

```json
{
  "claudeMdExcludes": ["<abs path of each scanned-but-unticked source>"],
  "hooks": {
    "SessionStart":      [{"hooks": [{"type": "command", "command": "<rub-hook path> --ws <ws> --member <m>", "async": true}]}],
    "UserPromptSubmit":  [{"hooks": [{"type": "command", "command": "…same…", "async": true}]}],
    "Notification":      [{"hooks": [{"type": "command", "command": "…same…", "async": true}]}],
    "PermissionRequest": [{"hooks": [{"type": "command", "command": "…same…", "async": true}]}],
    "Stop":              [{"hooks": [{"type": "command", "command": "…same…", "async": true}]}],
    "StopFailure":       [{"hooks": [{"type": "command", "command": "…same…", "async": true}]}],
    "PreToolUse":        [{"hooks": [{"type": "command", "command": "…same…", "async": true}]}],
    "PostToolUse":       [{"hooks": [{"type": "command", "command": "…same…", "async": true}]}],
    "PermissionDenied":  [{"hooks": [{"type": "command", "command": "…same…", "async": true}]}],
    "SubagentStart":     [{"hooks": [{"type": "command", "command": "…same…", "async": true}]}],
    "SubagentStop":      [{"hooks": [{"type": "command", "command": "…same…", "async": true}]}],
    "SessionEnd":        [{"hooks": [{"type": "command", "command": "…same…", "async": true}]}]
  }
}
```

Rules:

- **Never decide permissions.** No hook ever writes a decision to stdout
  (`allow`, `deny`, `block`, `continue: false`). The forwarder prints nothing
  and exits 0 (Constitution IV). A safety test asserts this.
- **Async only.** Every Rubban hook is `async: true`, so no turn ever waits
  on Rubban (research E6, SC-007).
- **No inbound-message setting.** No `crossSessionInbound` or permission keys
  are set (FR-031, Constitution IV).

## `rub-hook` (stdlib-only console script)

1. Reads the stdin JSON (max 1 MiB; anything larger is truncated and flagged).
2. Builds the envelope:
   ```json
   {"v":1,"ws":"<ws>","member":"<m or lead>","received_at":"<UTC ms>",
    "event":"<hook_event_name>","session_id":"…","session_title":"…|null",
    "cwd":"…","prompt_id":"…|null",
    "notification_type":"…|null","tool_name":"…|null","prompt_origin":"user|message:<sender>|unknown|null","source":"…|null","reason":"…|null",
    "error":"…|null"}
   ```
   `prompt_origin` is derived from the first characters of `prompt` (research
   E21); the prompt itself is then discarded.
   **Allow-list only.** `prompt`, `last_assistant_message`, `tool_input`,
   `tool_response` and `transcript_path` contents are **dropped**, with one
   exception (Constitution VI v1.2.0, the conversation exception): a **Stop**
   event's `last_assistant_message` (the session's final reply for the turn,
   lead or member) is kept as `"reply"` (at most 16,000 characters, with
   `"reply_truncated": true` when shortened). Nothing else is ever kept: no
   prompts, tool input/output, transcripts or subagent text. A line over
   60 KiB (socket) or 4 KiB (spool) is reduced to its identifying core, and a
   reply that cannot be carried becomes `"reply_missed": true`. Every envelope
   carries a fresh `"eid"`, so a replayed spool never counts an event twice. A reply is **never spooled**: when the
   service is unreachable the spooled event carries `"reply_missed": true`
   instead, and the room shows that a reply was missed.
   For a **PermissionRequest of the Bash tool only**, `tool_input.command` is
   forwarded as `"pending_command"` (under 4,000 chars; a command cut at the limit is never offered for answering; Constitution VI v1.4.0); it
   is never spooled and is kept by the service only while that request is
   pending. No other tool input is ever forwarded.
   Each launch's hook command carries `--token <secret>` (minted per new
   process, written only into that launch's owner-only settings file); the
   envelope carries it as `"token"`.
   **Threat model:** the secret stops spoofing by name, folder or session id
   (all public). It does not stop a process of the same OS user that reads the
   owner-only settings files or `ps` output: every member runs as the owner,
   so the threads are as trustworthy as the members themselves.
3. Connects to `<runtime>/ingest.sock` (owner-only runtime dir; research R12) with a 500 ms
   timeout and sends the envelope as one newline-terminated JSON line.
4. On any failure, appends the line to `<state>/spool/<ws>.jsonl`, using
   O_APPEND writes under 4 KiB, which are atomic. The service replays and
   truncates the spool on start, keeping the original `received_at`.
5. Always exits 0 and prints nothing.

## Service ingest

- Validates `v`, `ws` and `event`. Unknown events are stored as observations
  with `kind=other` and never move a card.
- Binds `session_id` to a launch record (research R3), matching on
  `ws`/`member` plus `session_title` plus `cwd`.
- Maps events to observation kinds (data-model). PreToolUse → `tool_started`,
  PostToolUse → `tool_completed`, PermissionDenied → `permission_denied`.
  Only `tool_name` is kept; inputs and outputs are dropped.
- `member:"lead"` binds to the lead's launch record (`member` column NULL).
- A launch with a stored `hook_token_hash` accepts an event only when
  sha256(`token`) matches (constant-time). Name, folder and session id are
  public and never prove identity, so a forged SessionStart cannot rebind it.
- A `reply` is stored only from a **Stop** event of the session's own
  token-verified launch, into that session's thread (`room` for the lead, the
  member's name otherwise), capped at 16,000 characters; a `reply_missed` Stop
  adds a "missed" entry. A spooled line never brings reply text. Anything else
  is discarded.
