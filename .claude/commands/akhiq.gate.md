---
description: Phase gate — run the Project profile's deterministic checks for what changed, report each with the trust vocabulary, and tick the [G] task only on a real pass.
argument-hint: "[phase N | full]"
---

## Input

```text
$ARGUMENTS
```

`phase N` gates that phase. `full` adds the full-tier checks, as does the last phase's gate. With no
argument, gate the phase of the first unticked `[G]` task in the feature's `tasks.md`
(`.specify/feature.json` names the feature folder).

## What to do

1. Read the **Project profile** in `.claude/skills/akhiq/SKILL.md`: Domains, Checks, the trust rule,
   Not review targets. Run only checks the profile lists; never a remembered subset or a command it
   doesn't have.
2. Changed files: `git diff --name-only main...HEAD`, `git diff --name-only HEAD` and
   `git ls-files --others --exclude-standard`. Map them to domains; drop the Not review targets.
3. Select every `always` check, plus every check whose domain changed; quick tier, and full tier
   when asked. Say which checks you will not run and why before running anything.
4. Run every selected check, even after a failure, and give each one result from the profile's
   vocabulary: `PASS` only for a clean run of a `PROVEN` check; `UNPROVEN` for a clean run of a
   `WIRED` one; `NOT RUN — <reason>` for a missing tool, a crash or zero files scanned;
   `SKIPPED — no diff in <domain>`. A lint or format failure may be fixed with the tool's own fixer
   and re-run.
5. Locale parity (R2) is the check most often narrowed by mistake: it covers every locale folder on
   disk, never a fixed pair. Parity proves presence, not meaning; flag any value copied from another
   locale.
6. Where a changed domain has no `PROVEN` check covering its principles (today the Rust port: X1 is
   `UNPROVEN` and R5–R9 scan only the Python app), read those files against the profile's
   Constitution map before ticking. A violation there is a `FAIL` of the gate, the same as a failed
   check.

## Verdict

- **FAILED**: any `FAIL`, including a violation found in step 6. List each with its output; fix and re-run the gate.
- **INCOMPLETE**: no failure, but a selected check is `UNPROVEN` or `NOT RUN`. Not a pass; leave the
  `[G]` task unticked. If a task exists to wire or prove the missing check, do it first; otherwise ask
  the maintainer whether to cross with those checks untrusted, and if yes, tick the task and note the
  untrusted IDs beside it in `tasks.md`.
- **PASSED**: every selected check is `PASS` or `SKIPPED`. Tick the `[G]` task.

The next phase waits for PASSED, or for an INCOMPLETE the maintainer accepted.

Report a table of ID, check and result, with totals, then the verdict. Beyond step 6, constitution
review and code reading belong to `/akhiq.review`.
