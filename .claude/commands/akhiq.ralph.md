---
description: Single refinement sweep over the feature branch — finds completeness gaps and integration wiring the compiler and profile checks cannot catch, and fixes them.
argument-hint: "[swarm]"
---

## User Input

```text
$ARGUMENTS
```

You **MUST** consider the user input before proceeding (if not empty).

## Usage

```
/akhiq.ralph              # Solo: one sweep over the branch
/akhiq.ralph swarm        # Swarm: one parallel domain agent per changed domain
```

## What this is

**One sweep, two check categories.** Ralph looks for exactly the two classes of defect that
no deterministic check in this repo can see:

1. **Completeness gaps** — TODOs, placeholder returns, empty bodies. A type checker happily accepts
   `return []`.
2. **Integration wiring** — CLI commands, routers, auth dependencies, entry points, board routes,
   catalogue keys. Code passes its checks while being unreachable.

Everything else is already covered and must **not** be re-implemented here:

| Not Ralph's job | Covered by |
|---|---|
| Types and contracts | The profile's type checks (Python types, `tsc -b`) |
| Quality and polish | `/akhiq.review` Phase 3 and the profile's repo-wide checks |
| Re-checking finished work | Nothing. A model-driven pass that re-verifies work already done produces over-verification, not coverage. |

There is no pass counter, no progress file, and no convergence ladder.

**The loop**: `/speckit-implement` → `/akhiq.ralph` → `/akhiq.review` → PR.

Domains, paths and checks come from the **Project profile** in `.claude/skills/akhiq/SKILL.md`.

## Two Modes

### Solo (default)
One agent sweeps the whole branch. Correct for almost everything — single domain, small
diffs, targeted follow-ups.

### Swarm (`swarm` argument)
One agent per changed domain, each with its own context and a hard file fence. Use only when
the diff genuinely spans multiple domains **and** is large enough that a single context would
strain (roughly 40+ changed files across 3+ domains). Below that, solo is faster and cheaper —
a subagent costs a full context re-establishment before it does any useful work.

## Execution Protocol

### STEP 1: SETUP

1. Run `.specify/scripts/bash/check-prerequisites.sh --json --require-tasks --include-tasks` from repo
   root. Parse FEATURE_DIR. All paths must be absolute. For single quotes in args like "I'm Groot",
   use escape syntax: e.g 'I'\''m Groot' (or double-quote if possible: "I'm Groot").

2. **Load state files:**
   - `FEATURE_DIR/tasks.md` — verify tasks exist and check completion status
   - `FEATURE_DIR/plan.md` — for architecture context
   - the Project profile — domains, paths, checks

3. **Verify implementation exists:**
   - Check tasks.md: at least 50% of tasks should be marked `[x]`
   - If less than 50% complete, STOP and suggest: "Run `/speckit-implement` first — Ralph works best on already-implemented code."

4. **Show header:**
   ```
   Ralph Sweep — {feature-name}
   Implementation: X/Y tasks complete
   Mode: solo | swarm
   ```

### STEP 2: COLLECT CHANGED FILES

```bash
git diff --name-only main...HEAD
git diff --name-only HEAD
git ls-files --others --exclude-standard
```

Combine into a single file list. This is the **scan scope** — Ralph only examines files that
are part of this feature. Skip the profile's "Not review targets".

### STEP 3: RUN THE SWEEP

In swarm mode, skip to **SWARM MODE PROTOCOL** below.

#### CHECK 1: Completeness

| Category | Pattern | Action |
|----------|---------|--------|
| **TODO/FIXME** | `TODO`, `FIXME`, `HACK`, `XXX`, `TEMP` | Implement what the TODO describes, then remove the comment |
| **Placeholder returns** | `return []`, `return {}`, `return None`, `pass`, `...`, `raise NotImplementedError`, `throw new Error("not implemented")` | Implement the actual logic |
| **Empty bodies** | Functions, handlers or components with no real body | Implement per spec |
| **User-visible literals** (board) | String literals in JSX, `aria-label`, `title`, toasts, errors, empty states | Add the key to **every** locale folder (composed per language, XI-b) and reference it |
| **Scattered CLI strings** | CLI messages written inline instead of in the one place the plan chose | Move them there |
| **Missing error handling** | I/O, subprocess, sqlite or network calls whose failure is unhandled | Handle per project patterns; surface, don't swallow |
| **Unknown not represented** | A state field with no path for unknown / stale / missing (V) | Add it; never default to "idle" |
| **Incomplete match/switch** | Missing cases over an enum or a union of states | Add missing cases |

#### CHECK 2: Integration & Wiring

| Category | Check | Action |
|----------|-------|--------|
| **CLI registration** | Every new `rub` command is registered with the Typer app and has help text | Register it |
| **Router inclusion** | Every new FastAPI router / WebSocket route is mounted | Mount it |
| **Auth dependency** | Every mounted route — HTTP, WebSocket, terminal proxy, read-only views — goes through the auth dependency and the single authorisation point | Add it (VIII) |
| **Entry points** | Package entry points (console scripts) and packaged board assets match the plan | Add missing entries |
| **Launch wiring** | Hooks, settings and instruction exclusions a session needs are supplied at launch from Rubban-owned files, not written into the member (II) | Fix the wiring, never the member |
| **Board routes and navigation** | New views are routed and reachable from the board | Add route and entry |
| **Client ↔ service contract** | Board API / WebSocket calls match the service's routes and payloads | Cross-check against `contracts/` |
| **Exports** | New modules and components exported where the codebase expects them | Add missing exports |
| **Catalogue keys** | Every key used in code resolves in every locale folder | Run the profile's parity check |
| **Version gates** | A new dependency on a Claude Code feature records its minimum version and is checked at start (VII) | Add the record and the check |

**Process:**
1. Read each changed file before editing it.
2. For each new file the feature created, trace its integration points top-down:
   CLI command / board view → service route → auth → store / launch logic.
3. Fix findings as you go. Do not open a subagent to verify a fix — verification belongs in
   this loop (see Scope Discipline).

### STEP 4: VALIDATION

After all fixes, run from the profile:

- the quick-tier checks of every domain that changed;
- every `always` check.

Report each by ID with the profile's result vocabulary (`PASS` / `FAIL` / `UNPROVEN` /
`NOT RUN — <reason>` / `SKIPPED — no diff`). A check that is not `PROVEN` never reports `PASS`.

If any check fails → fix before finishing. Use the tools' own safe auto-fixes for lint and format,
then re-run the failing check.

### STEP 5: SUMMARY

Report to the user directly — there is no progress file to write.

```
Ralph Sweep Complete — {feature-name}
  Completeness:  {n} found, {n} fixed
  Integration:   {n} found, {n} fixed
  Deferred:      {n} (listed below, with reasons)

  Checks: {pass} PASS · {fail} FAIL · {unproven} UNPROVEN · {notrun} NOT RUN · {skipped} SKIPPED

  Not swept: {domains/files skipped and why — "nothing" only if true}

  Next: /akhiq.review
```

---

## SWARM MODE PROTOCOL

When `$ARGUMENTS` contains `swarm`, replace STEP 3 with this.

### SWARM STEP 1: CATEGORIZE FILES BY DOMAIN

Map each changed file to a domain with the profile's **Domains** table (paths → owner agent).
Domains owned by "lead only" stay with you. Only spawn agents for domains that have changed files.

**Display the breakdown before spawning:**
```
Ralph Swarm — Domain Analysis:
| Domain | Files Changed | Agent |
|--------|--------------|-------|
| python | 31 files | python-engineer |
| i18n   | 4 files  | i18n-specialist |
| board  | 0 files  | (skipped) |

Spawning 2 agents.
```

### SWARM STEP 2: SPAWN AGENTS

Spawn all domain agents **in parallel** — a single message with multiple Agent tool calls:
`subagent_type` = the domain's owner agent, `name` = `ralph-{domain}`.

> Do not pass `team_name` — it is accepted-but-ignored (single implicit team per session).
> `name` is what matters: it makes the agent addressable via `SendMessage`.

**Spawn ceiling — hard limits:**
- **One agent per domain. Never two agents on the same domain**, however many files it has.
- **At most one agent per profile domain** — the domain list is the cap.
- **Do not spawn a reviewer, verifier, or advocate agent.** Cross-domain review happens in
  SWARM STEP 3, in the lead's own loop.
- If only one domain changed, **do not use swarm at all** — run the solo sweep.

**Agent prompt template** (adapt per domain):

```
You are running a Ralph refinement sweep on {domain} files for feature {feature-name}.

YOUR SCOPE — ONLY these files:
{list of changed files in this domain}

Run both checks on every file in your scope, and fix what you find.

## CHECK 1: Completeness
{Check 1 table — rows relevant to this domain}

## CHECK 2: Integration & Wiring
{Check 2 table — rows relevant to this domain}

## Rules
- Read each file before editing it.
- Only touch files in YOUR scope, listed above. If you find a problem outside your scope,
  report it — do not fix it. Another agent owns those files and will conflict with you.
- Fix what the two checks above cover. Do NOT expand scope: no refactors, no new
  abstractions, no tidying adjacent code, no "while I'm here" improvements.
- Do not spawn subagents. Verify your own work in this loop.
- Never run git write commands.
- After all fixes, run your domain's quick-tier checks from the Project profile:
  {check IDs and commands for this domain}
  Report each as PASS / FAIL / UNPROVEN / NOT RUN — <reason>. Never PASS for a check that is
  not PROVEN in the profile.

## When Done
Report a structured findings table:
| # | Category | File:Line | Finding | Status |
|---|----------|-----------|---------|--------|

State the total: "Found X, fixed Y, deferred Z, out-of-scope W".
Keep the report to the table plus that one line — no narrative summary.
```

### SWARM STEP 3: COLLECT & RECONCILE

1. **Wait for all domain agents** to report.
2. **Reconcile cross-domain issues yourself** — this is the lead's job, not a spawned
   reviewer's. Check the seams the agents cannot see individually:
   - Does a board API or WebSocket call match the route and payload the python agent registered?
   - Do keys the board agent used exist in **every** locale folder?
   - Did two agents make incompatible assumptions about the same contract?
3. **Collect out-of-scope reports** from agents and decide: fix in the lead loop, or defer.
4. **Run STEP 4 validation** across every changed domain.
5. **Shut down agents** via `SendMessage` `shutdown_request`. There is no team to delete.

Then produce the STEP 5 summary, aggregated across agents.

---

## Scope Discipline

These bound the sweep. They matter more than the check tables — an unbounded "fix everything
you find" instruction across a whole branch is how a refinement sweep turns into an unrequested
refactor.

1. **Fix only what the two checks cover.** Completeness gaps and integration wiring. Nothing else.
2. **Never expand scope.** No refactors, no new abstractions, no defensive error handling for
   cases that cannot happen, no renaming for consistency, no "while I'm here" cleanups.
3. **Read before edit** — always read a file before modifying it.
4. **Preserve working code.** If it works and passes its checks, leave it. Not broken is not a finding.
5. **Feature scope only** — files changed on this branch vs main. Pre-existing problems elsewhere
   get reported, not fixed.
6. **Don't delegate verification.** Do not spawn an agent to review, double-check, or verify
   your work. Run the profile checks in STEP 4 and read your own diff.
7. **No commits.** Ralph fixes code. The maintainer commits when ready — never run `git commit` or
   `git push`. Finish with "ready to commit".
8. **Checks must pass.** If you break something while fixing, fix the breakage before finishing.
9. **State what you skipped.** A domain, file, or check you passed over goes in the summary.
   An unstated omission reads as coverage.

## Deferred Issues

Some findings should be deferred rather than fixed:
- Issues that require a maintainer decision
- Issues blocked by incomplete work in another domain
- Design decisions that need product input
- A locale string you cannot compose well — escalate per XI-b, never guess

List each in the summary with the reason and the file:line. Do not guess at product intent.
