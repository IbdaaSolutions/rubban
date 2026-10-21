# Quickstart: validating 005

## Run

```bash
scripts/dev.sh demo --composer --terminal --answer   # http://127.0.0.1:8432 · owner / demo-password-123
```

The demo seeds the invented projects "harbour" and "atlas":

- every lane;
- a Stopped member and a Stale member;
- a `rate_limit` failure;
- models on two members;
- three waiting permissions across the two projects.

## Scenarios (each checked in Chrome at the matching phase boundary)

| # | Width | Steps | Expected |
|---|-------|-------|----------|
| Q1 | 390 | Open `#/` | Needs you holds every item the header counts. The 3 permissions come first, oldest first, then reply, rate-limited and stale items, oldest first. Each shows project, agent, kind and age. Running now and Quiet follow. Bottom tabs read Needs you · Team · Lead · More |
| Q2 | 390 | Tap the first permission | Full-screen card, "1 of N" (N = the Needs you count), previous and next, Allow once and Deny at least 44px tall in the thumb zone. Answering takes at most 2 taps from opening the board (SC-001) |
| Q3 | 1440 | Open `#/` and press J and K | The selection moves. The middle pane shows the item and the end pane its live session. No key answers |
| D1 | 1440 | Open `#/p/harbour` | The Lead room is in the start column, the amber band above, and one tile per member. Tiles show glyph, word, source and age |
| D2 | 390 | Team tab | Two-column tiles under the band |
| T1 | 1440 | Open a member thread | Rail, thread (start-aligned, 70ch) and context pane side by side. The header is one row. Tabs show above |
| T2 | 2000 | Same | Extra width goes to the panes, not to the text (SC-002) |
| T3 | 1024 | Same | Rail and thread. The context pane opens as a drawer |
| S1 | any | Look at the docs and infra members | Stopped "rub command", and Stale with the age of the last signal. Greyscale still tells them apart (SC-004) |
| S2 | any | The member with `rate_limit` | Rate-limited, with source "Claude Code (StopFailure)" and its age. No reset time |
| K1 | 1440 | Press Alt/Option+1, then +0 | The first agent opens, then the Lead. Nothing happens while typing in the message box |
| W1 | 1440 | A thread | Toolbar: Terminal and Record only. Status bar: model, or "—" with its reason, and the conversation age. No 006–008 placeholder (SC-007) |
| F1 | 1440 | Footer | Board connected, Rubban version, Claude Code version and whether it meets the minimum |
| R1 | 390 | Switch to Arabic | Mirrored. Names, paths and commands stay LTR islands. Terminal glyphs do not mirror |

## Automated

```bash
uv run pytest tests/unit/test_store.py tests/unit/test_state_lanes.py tests/contract/test_projects_api.py tests/contract/test_room.py tests/contract/test_api_auth.py
(cd board && npx vitest run && RUBBAN_PYTHON=$(uv run which python) npx playwright test)
```

Then run every check in the akhiq Project profile (`/akhiq.gate full`).
