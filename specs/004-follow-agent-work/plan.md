# Implementation Plan: Follow agent work, US3–US5

**Branch**: `006-session-actions` (shared) | **Date**: 2026-10-21 | **Spec**: [spec.md](./spec.md)

## Summary

Three parts:

- **Progress** from the tool hooks Rubban already stores (P1).
- **Markdown** for agent replies through `react-markdown` + `remark-gfm`, with no HTML and safe
  links (P2).
- **File chips** for files an agent names inside its own folder. They are served by a signed-in,
  re-checked, range-capable route and opened in the 005 context pane or a sheet, with Open on
  this computer for loopback viewers (P3).

US1 and US2 stay parked pending the maintainer's amendment.

## Technical Context

**Language/Version**: Python ≥ 3.14; TypeScript 6.0.3 / React 19.3.1.
**Primary Dependencies**: + `react-markdown` 10.1.0 and `remark-gfm` 4.0.1 (MIT; checked on the
npm registry on 2026-10-21; licences go in `docs/dependencies.md`).
**Storage**: none.
**Testing**:

- pytest: `tests/unit/test_state_lanes.py` (progress); a files section in
  `tests/contract/test_conversations_api.py` (50 crafted paths, Range, headers, open-locally
  peer rules); `tests/safety/test_no_member_writes.py` (no writes);
- vitest: Markdown safety (script, javascript: links, images as links, RTL paragraphs);
- Playwright: F1–F5 in existing specs.

**Performance Goals**: a 2 GB file streams without reading it into memory (SC-004). Detection
costs at most 50 stats per reply.
**Constraints**: no third-party fetch (images are not loaded). The conversation text is never
altered.

## Constitution Check

| Principle | Status | How |
|-----------|--------|-----|
| I | PASS | No Claude API |
| II | PASS | Reads only. Open-locally runs `open` on a file, which writes nothing (a safety test snapshots the folder) |
| III | PASS | The file root is the replying launch's own folder |
| IV | PASS | Nothing typed |
| V | PASS | Progress carries source and age; stale shows as stale |
| VI | PASS | Tool names only. File references are computed and never stored. No transcript. Replies were already kept under the conversation exception |
| VII | PASS | Documented hooks only |
| VIII | PASS | The route is signed in, with no-store, CSP and nosniff. Open-locally is raw-peer loopback only. No image fetches from Markdown |
| IX, X | PASS | Demo data invented |
| XI | PASS | Markdown changes no characters. Per-paragraph `dir=auto`. Code and paths are LTR islands |
| XII | PASS | Sheet on phones, scroll wrappers for tables and code, axe AA |

## Project Structure (changes)

```text
src/rubban/service/live.py      # progress(), message files, me.local
src/rubban/service/files.py     # NEW: references, resolve, serve, open_locally
src/rubban/service/app.py       # /api/v1/files, /api/v1/files/open
board/src/components/Markdown.tsx  # NEW
board/src/app/Messages.tsx  ContextPane.tsx  FileViewer.tsx (NEW)  Thread.tsx  ThreadList.tsx
board/src/components/AgentTile.tsx  ProgressLine.tsx (NEW)
board/package.json               # react-markdown, remark-gfm
docs/dependencies.md
tests/fixtures/demo_agent.py
```
