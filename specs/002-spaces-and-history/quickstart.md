# Quickstart — validating 002-spaces-and-history

End-to-end checks that prove the feature, mapped to the spec's success criteria. Shapes are in
[contracts/](./contracts/) and [data-model.md](./data-model.md); this guide only says what to run
and what to expect. Use placeholder names; record real runs redacted (Constitution X).

## Prerequisites

- 001 prerequisites (macOS, tmux ≥ 3.7, Python ≥ 3.14, uv, Claude Code ≥ 2.1.304 signed in).
- `.env` from `.env.example`; `scripts/dev.sh` for the demo board.
- Two throwaway projects, `alpha` (members `api`, `web`) and `beta` (member `docs`), made with
  `rub init` over scratch git repos (never real repos for V8/V9).

## Scenarios

| # | Do | Expect | Covers |
|---|----|--------|--------|
| V1 | `scripts/dev.sh` (demo) | Home lists the seeded projects; each member shows conversations grouped Today / Yesterday / Previous 7 days / months (seeded with back-dated rows); Arabic board mirrors and groups with Arabic month names. | US1, SC-009 |
| V2 | `rub up -w alpha`, `rub up -w beta`; `rub project list` | Both running under one service and one board address; `rub status --all` shows both. | US3, FR-020 |
| V3 | In beta, trigger a permission prompt in `docs` while viewing alpha | Home and the switcher show it within 2 s; one click opens it. | SC-005 |
| V4 | Board: New conversation with `api` (normal), send a message, Stop, Resume | Running within 10 s; after resume the session recalls the first message; same record continues. | US2, SC-002 |
| V5 | Branch V4's conversation | New conversation "(branch)" linked to the origin; origin unchanged. | FR-015 |
| V6 | Start a second conversation on `api` while one runs; also run `tests/integration/test_folder_claim.py` (100 concurrent starts) | Refusal naming the holder; zero double claims. | FR-012, SC-006 |
| V7 | Delete a conversation's transcript file (scratch copy of Claude's folder via `CLAUDE_CONFIG_DIR`), reopen it | Resume not offered, reason `expired`; record still readable; "Start a related conversation" offered. | FR-013, SC-007 |
| V8 | New conversation with `web`, mode Plan first | Badge shows plan mode from the hook (source + age); the plan document appears labelled; mark Reviewed; "Start implementation" pre-fills the composer. | US5, FR-040–FR-045 |
| V9 | Lead plan conversation naming `api` and `web` | Rubban starts linked member plan conversations; the lead coordinates them; the plan reply shows in the lead record. | FR-041 |
| V10 | Write a brief, tick it for `api` only, start conversations with `api` and `web`; `rub status --show-config` | Only `api` was given the brief (launch argv in status); revision recorded; editing the brief marks `api`'s conversation outdated. | US6, FR-050–FR-053 |
| V11 | Search a word from one retained reply in each locale; clear that conversation; search again | Found under 1 s with excerpt and scope note; gone after clear. | US4, FR-030/FR-031 |
| V12 | Rename, pin (as owner), archive; sign in as a second user | Title and archive shared; pin only for the owner. | FR-033 |
| V13 | Create spaces "Personal" and "Client work"; move projects; delete one space | Switcher and Home group by space; deleting the space keeps its projects. | US7 |
| V14 | Turn `worktrees = true` for `api`; start two conversations in separate copies | Board shows where each copy will be; both run; `api`'s own folder still free; stopping says the copies are yours. | US8 |
| V15 | Restart Rubban; rename member `web` → `site` | Every conversation and record still listed; old ones under the old name or Former members. | SC-003 |
| V16 | `uv run pytest -m perf tests/integration/test_scale.py` (seeds 20 projects, 200 members, 5,000 conversations, 50,000 messages) | List, Home and search each under 1 s. | SC-004 |
| V17 | Safety suite (`uv run pytest tests/safety`) | No member writes from any 002 action (US8 measured against its opt-in); no bypass flag in any launch combination; every new string in every locale. | SC-008, SC-009 |
| V18 | Hallway test: maintainer plans across three members and starts implementation without docs | Completed without help. | SC-010 |
| V19 | Maintainer finds a three-week-old seeded conversation by date groups and by search, timed, 10 tries | ≥ 9 of 10 under 15 s. | SC-001 |
