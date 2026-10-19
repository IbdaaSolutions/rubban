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
    "notification_type":"…|null","tool_name":"…|null","source":"…|null","reason":"…|null",
    "error":"…|null"}
   ```
   **Allow-list only.** `prompt`, `last_assistant_message`, `tool_input`,
   `tool_response` and `transcript_path` contents are **dropped**. Rubban never stores
   conversation text from hooks.
3. Connects to `<state>/run/ingest.sock` (owner-only Unix socket) with a 500 ms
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
