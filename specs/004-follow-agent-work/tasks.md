---
description: "Task list for 004 US3–US5"
---

# Tasks: Follow agent work (US3–US5)

Legend and rules are as in 006's tasks.md.

## Phase 1: Progress (US3)

- [x] T201 Failing tests in `tests/unit/test_state_lanes.py` (research P5.5):
  - `progress()` counts tools of the current `prompt_id` only;
  - the last observed tool;
  - a delayed event from the previous turn;
  - parallel calls to the same tool;
  - a permission wait;
  - `/clear`;
  - None after the turn ends;
  - stale cards.
- [x] T202 `live.progress` and `card.progress`, plus the demo agent's PreToolUse/PostToolUse
  for 3 tools. [V]
- [x] T203 [P] `components/ProgressLine.tsx` on the thread subline, the rail row and the tile.
  Keys in every locale. Vitest. [V]
- [x] G201 [G] Gate + Chrome F1.

## Phase 2: Markdown (US5)

- [x] T204 Add `react-markdown@10.1.0` and `remark-gfm@4.0.1` (exact versions). Record them in
  `docs/dependencies.md`.
- [x] T205 `components/Markdown.tsx` (research P2), used in `Messages.tsx` for agent replies
  only, plus a Copy button. Vitest:
  - raw HTML (a block and inline tags) shows as literal text and nothing runs (P5.6);
  - the `safeUrl` cases in P5.9, with no `<img>` in the DOM;
  - an image becomes its alt text, linked only when safe;
  - the Copy button copies exactly the stored text;
  - code is LTR;
  - an Arabic paragraph is `dir=auto`;
  - user messages stay plain. [V]
- [x] T206 Demo replies with Markdown. [V]
- [x] G202 [G] Gate + Chrome F2, F5.

## Phase 3: Files (US4)

- [x] T207 Failing tests (`tests/contract/test_conversations_api.py`, files section):
  - detection (backticks, relative, absolute, trailing punctuation, duplicates, Arabic and
    space names, the cap of 20 candidates (P5.11));
  - 50 crafted refusals with no path echoed (SC-003);
  - Range 206 and 416;
  - headers; SVG and HTML as attachments;
  - preview with a 1 MB cap;
  - a deleted file gives 404;
  - a worktree root;
  - open-locally:
    - off by default (`[board] open_locally`);
    - refused for a non-loopback peer and through a trusted proxy;
    - refused for non-openable kinds;
    - accepted for loopback with the setting on (`open` faked);
  - `/me` reports `local` from the same predicate;
  - descriptor walk: a symlink component and a parent swapped for a symlink between detection
    and serving are refused; a FIFO does not block;
  - dotfiles and credential names, with a root set to a fake home (P5.4);
  - the Range grammar (P5.7) and MIME rules (P5.8), including disguised HTML/SVG, a UTF-8
    boundary and control characters in filenames;
  - signed-out and cross-project requests;
  - a 2 GB sparse file streamed with bounded memory (tracemalloc);
  - the historical root (P5.10): a worktree reply after another conversation becomes current;
  - 200 messages within the walk cap.
- [x] T208 `service/files.py` and the routes; `message_json.files`; `me.local`. [V]
- [x] T209 Safety: `tests/safety/test_no_member_writes.py` gains serving, preview and
  open-locally (faked) with no member change. [V]
- [x] T210 [P] Board: file chips in `Messages.tsx`; `FileViewer.tsx` in the ContextPane `file`
  mode and a phone sheet; Download, new tab and Open on this computer. Keys. Vitest. [V]
- [x] T211 Demo files (P4). [V]
- [x] G203 [G] Gate + Chrome F3, F4, F6.

## Phase 4: Polish

- [x] T212 [P] Playwright F1–F5, axe AA in en/ar and light/dark.
- [x] T213 [P] i18n-specialist review. README section "Following the agents' work".
- [x] G204 [G] Final gate.
