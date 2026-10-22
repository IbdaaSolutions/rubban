# Data model: 004 US3–US5

No schema change.

- `card.progress`: `{tool: string|null, count: int, since: ISO}` (the last observed tool; research P5.5) | null. It is
  computed from observations and never stored.
- A message (`message_json`) for an agent reply gains `files: [{path, rel, size, kind}]`,
  computed when served. It is absent for user messages.
- `GET /api/v1/me` gains `local: bool`: the raw peer is loopback and not a trusted proxy.
