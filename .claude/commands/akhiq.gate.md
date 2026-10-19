---
description: Run programmatic quality gate checks at phase boundaries — every Project-profile check for the changed domains, every repo-wide check, and constitution compliance.
argument-hint: "[phase N | full]"
---

## User Input

```text
$ARGUMENTS
```

You **MUST** consider the user input before proceeding (if not empty).

## Goal

Run a quality gate at phase boundaries during implementation. `/speckit-implement` does NOT
trigger it (it is a stock SpecKit skill and knows nothing of akhiq): run it at each `[G]` marker yourself,
or let `/akhiq.speckit-branch-delivered` run it at every boundary. It can also be run manually at any time.

**Every check comes from the Project profile** in `.claude/skills/akhiq/SKILL.md`. Do not run a
remembered subset and do not invent commands the profile does not list.

## Execution Protocol

### 1. Detect Context

- Extract feature name from current git branch (pattern: `NNN-feature-name`)
- Set `FEATURE_DIR = specs/{feature}/`
- Load `FEATURE_DIR/tasks.md` to determine current phase progress
- Parse `$ARGUMENTS` for optional overrides:
  - `phase N` — run gate for specific phase
  - `full` — run quick **and** full tiers (also implied on the final phase gate)
  - No args — auto-detect current phase from first incomplete `[G]` task

### 2. Load the Profile and Scope the Run

1. Read the profile's **Domains**, **Checks** and **Constitution map** tables.
2. List changed files:
   ```bash
   git diff --name-only main...HEAD
   git diff --name-only HEAD
   git ls-files --others --exclude-standard
   ```
3. Map each file to a domain by the Domains table's globs. Drop "Not review targets".
4. Select checks:
   - every check whose Scope is **always**;
   - every check whose Scope names a domain that changed;
   - tier **quick**, plus tier **full** if `full` or this is the final phase.
5. Print the selection before running anything — including the checks you will NOT run and why.

### 3. Run the Selected Checks

For each selected check, from the root the profile gives:

- Status `NOT WIRED` or command `TBD` → do not run; result `NOT RUN — not wired yet`.
- Tool missing, path missing, or the command errors before checking anything → `NOT RUN — <reason>`.
  A crash is not a pass.
- Ran and found problems → `FAIL`, with output.
- Ran clean and status `PROVEN` → `PASS`.
- Ran clean and status only `WIRED` → `UNPROVEN — never shown to fail on known-bad input`.
- Scanned zero files → `NOT RUN — scanned nothing`.

Do not break on the first failure: run every selected check so the report is complete.

**On lint/format failure**: offer the tool's own auto-fix (e.g. `ruff check --fix`, `ruff format`,
`npm run lint -- --fix`) before treating it as a gate failure. Re-run the check after auto-fix.

### 4. Locale Parity (always)

Locale parity is a profile check (R2), and it is listed here too because it is the check most often
narrowed by mistake:

- Enumerate locale folders **from disk** in the catalogue path. Never assume `en` + `ar`, and never
  assume a count.
- Every file in any locale exists in every other; every key in any locale exists in every other
  (plural suffixes follow each locale's own plural categories — compare plural bases).
- Report missing files, missing keys, orphan keys, empty values.
- Key parity proves presence, not meaning (XI-b). A value copied from another locale is a defect
  even when parity passes; flag any you see.

If R2 is not wired yet but the catalogue exists, you may compare keys by hand to inform the report, but
the result line still reads `NOT RUN — not wired yet (manual comparison: …)`, never PASS.

### 5. Code-Level Review of the Diff

Read the changed files and check what no tool here covers yet:

#### a. Code Cleanup
- debug output (`print()`, `breakpoint()`, `console.log`, `debugger`)
- TODO/FIXME in new code (not pre-existing)
- commented-out code blocks

#### b. Type Safety
- `: any` / `as any` in TypeScript; `# type: ignore` / `cast(Any, …)` without a reason in Python
- missing return types on exported or public functions

#### c. Security
- hardcoded secrets, `.env` values in committed files
- SQL built by string concatenation or f-strings (sqlite3 takes parameters)
- `dangerouslySetInnerHTML`, `shell=True`, unvalidated subprocess arguments

#### d. Constitution Compliance
Apply the profile's **Constitution map** to each changed file and record findings by principle.

### 6. Generate Report

```markdown
## Phase Gate Report: Phase {N} - {phase_name}

### Checks
| ID | Check | Result | Details |
|----|-------|--------|---------|
| P1 | Python lint | PASS / FAIL / UNPROVEN / NOT RUN — {reason} / SKIPPED — no diff in python | {details} |
| ... | ... | ... | ... |

Totals: {pass} PASS · {fail} FAIL · {unproven} UNPROVEN · {notrun} NOT RUN · {skipped} SKIPPED

### Constitution compliance
| Principle | Result | Files | Findings |
|-----------|--------|-------|----------|

### BLOCKING (must fix before next phase):
- {file:line} — {description}

### NOT TRUSTED (UNPROVEN or NOT RUN while its domain changed):
- {ID} — {reason} — {what would make it trusted}

### WARNINGS (fix before PR):
- {file:line} — {description}

### INFO:
- {notes}

### Verdict: PASSED / FAILED / INCOMPLETE
```

### 7. Handle Results

Verdict:

- **FAILED** — any `FAIL`, or any BLOCKER from step 5.
- **INCOMPLETE** — no failures, but at least one selected check is `UNPROVEN` or `NOT RUN` (other than
  `SKIPPED — no diff`).
- **PASSED** — every selected check is `PASS`, and no BLOCKER.

**If FAILED:**
1. List all blocking issues with file paths and line numbers
2. Offer to auto-fix what can be automated
3. After fixes, re-run the gate
4. Only mark gate as PASSED when zero BLOCKING issues remain

**If INCOMPLETE:**
- Do not call it a pass, and do not tick the `[G]` task.
- If a phase task exists to wire or prove the missing check, it comes first.
- Otherwise ask the maintainer whether to cross the boundary with those checks untrusted. If they
  agree, tick the `[G]` task and add, in `tasks.md` next to it, the IDs crossed untrusted.

**If PASSED:**
```
Phase {N} gate PASSED — proceeding to Phase {N+1}
```

Mark the `[G]` task as complete in tasks.md: `- [x] G00N [G] Phase N quality gate`

## Quality Check Categories

### BLOCKER (Gate Fails)
- Any profile check `FAIL`
- Constitution MUST violations — always BLOCKING, never warnings
- Security issues (secrets, injection, unauthenticated endpoint, untrusted forwarded headers honoured)
- Private information in any changed file (Principle X)
- A user-visible board string without a key in every locale
- TypeScript `any` in new code

### WARNING (Gate Passes with Notes)
- TODO/FIXME comments in new code
- Accessibility gaps that do not break WCAG 2.1 AA outright
- Missing tests for a rule the workflow says must be tested

### INFO (Informational Only)
- Code style suggestions
- Minor refactoring opportunities
- Documentation suggestions

## Integration

- **Run at `[G]` markers** by you or by `/akhiq.speckit-branch-delivered` (never by `/speckit-implement`)
- **Manual run** anytime via `/akhiq.gate`
- **Used by** `/akhiq.review` for the final comprehensive check
- **Powered by** the project quality tooling listed in the Project profile

## Important Notes

- Gate tasks block the next phase — implementation MUST NOT continue until gate passes
- The final phase gate uses `full` mode
- This command is READ + VALIDATE focused — it identifies issues but asks before fixing
- A check is only trusted once it has been shown to fail on its known-bad input. Never report
  `PASS` for a check that is not `PROVEN`.
- Never `git commit` or `git push`. Finish with "ready to commit".
