# Quickstart: validating 012

Use a throwaway config and state (`RUBBAN_CONFIG_DIR`, `RUBBAN_STATE_DIR` pointing into a temp
folder) and throwaway folders as members (Principle II). Never point a scan at a real repository.

## Prerequisites

- `uv sync`; board built (`cd board && npm run build`).
- `claude`, tmux on the path (Q3 removes tmux on purpose).
- A temp folder `$T/code` holding three `git init`-ed folders `a`, `b`, `c`, and a `CLAUDE.md` in
  `$T/code` itself.

## Q1 — Board only, first start (US1, US2)

1. `rub up` → prints the board address and a setup link; `tmux ls` shows no Rubban session.
2. Open the link at phone width, create the owner. Open the link again → refused.
3. Readiness lists `claude`, tmux found with versions and times.
4. Add `$T/code` as scan folder; tick `a`, `b`; review; lead folder **A folder I choose** →
   `$T/code` → warning that `a`, `b` are inside it; confirm; Create.
5. `rub status --show-config -w <p>` shows exactly those choices; `find $T/code -newer <marker>`
   prints nothing.

## Q2 — Lead in a chosen folder (US7)

1. Start the project from Home. The lead runs in `$T/code`, follows `$T/code/CLAUDE.md`, and knows
   `a` and `b` by address.
2. One turn, stop. `$T/code` tree and mtimes unchanged (H3).

## Q3 — Agents page (US3, US5)

1. Add `c`; rename `b` → `bee` (stopped); archive `a`; ask the lead for `a` → refused as archived.
2. Old link to a `b` thread opens it under `bee`.
3. `mv $T/code/c $T/code/c2` → Agents page shows `c` missing; Relocate to `c2`; it starts.
4. Rename tmux out of the path; Settings → Readiness → tmux missing; restore it.

## Q4 — Projects and danger zone (US4, US8)

1. Archive the project → gone from Home, under Archived; `rub up -w <p>` refuses it; restore.
2. Remove `bee` keeping records → its threads show "removed". Danger zone → Delete removed
   records now → counts shown; `bee`'s threads gone; others intact.
3. Start the project, Reset Rubban (password + word) → everything stops, sign-out, first-start
   state; `rub up` prints a new setup link; `$T/code` unchanged.

## Q5 — macOS privacy (manual, INFERRED in research R7)

Add `~/Documents/<temp>` as a scan folder from a terminal without Files and Folders access to
Documents → shown as refused with the terminal app's name; grant it, Try again → listed.

## Automated

Unit, contract, integration and e2e suites per `tasks.md`; host tests H1–H3
(`uv run pytest -m host tests/host/test_spike_lead_folder.py`).
