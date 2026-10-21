# Data model: Workbench (007)

Schema v14 → **v15**.

- `launch_record.kind` CHECK gains `partner_shell` (a table rebuild, as in
  v5).
- `settings_change(id PK, workspace, key, value TEXT, user_id, at)`, indexed `(workspace, at)`.
- `file_version(id PK, conversation_id FK CASCADE, rel, mtime_ns INTEGER, size INTEGER,
  first_seen_at, message_id)`, UNIQUE `(conversation_id, rel, mtime_ns, size)`, at most 20 per
  `(conversation_id, rel)`.
- `file_note(id PK, conversation_id FK CASCADE, rel, version_id FK file_version, state ∈ {unsent, sending, sent}, kind ∈ {image, video, pdf,
  text, other}, x_pct REAL 0–100, y_pct REAL 0–100, t_ms INTEGER NULL, page INTEGER NULL,
  text 1–1000, author, created_at, sent_at NULL)`.
- `file_mark(conversation_id, rel, version_id FK file_version, mark ∈ {approved, changes}, user_id, at)`,
  PK `(conversation_id, version_id)`.
- Config: `BoardCfg.tools: Tools(files, notes, prs, memory, partner: bool = False)`.
- Card: `tools: [names]` (enabled tools only).
