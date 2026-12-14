---
description: One review of the branch — constitution compliance by the profile's map, spec traceability, wiring and completeness, and the profile's checks; every finding classified by severity with a concrete failure. `quick` reviews only uncommitted changes.
argument-hint: "[quick]"
---

## Input

```text
$ARGUMENTS
```

## Scope

- **Default**: everything this branch changed. `git diff main...HEAD` (three dots: from the merge base,
  so commits that landed on `main` since branching are not reviewed as reverse changes), plus
  uncommitted and untracked files, plus `git log main..HEAD` for the commit messages.
- **`quick`**: uncommitted and untracked files only, quick-tier checks only, findings as one list.
  An in-flight sweep, not a substitute for the default review.

Read the **Project profile** in `.claude/skills/akhiq/SKILL.md` first: Domains, Checks, the trust rule,
the Constitution map, Not review targets. If the maintainer or the orchestrator asks for a fresh-context
read, hand the same scope to the `quality-advocate` agent and merge its findings with yours.

## What to look at

1. **Constitution**: for each changed file, the principles the Constitution map assigns to it, checked
   against `.specify/memory/constitution.md`. Every file and every commit message is checked for
   Principles IX and X; commit messages also follow Conventional Commits.
2. **Spec traceability** (when the feature folder has a `spec.md` and `tasks.md`): each requirement
   has code that meets it; each ticked task is really done; changes no requirement or task explains
   are listed as unexpected.
3. **Completeness and wiring**: nothing new is left half-done (TODOs, placeholders, stub returns,
   user-visible literals) or unreachable (a CLI command not registered, a route without its auth
   dependency, a board view no route opens, a catalogue key missing in a locale, a Rust module no
   caller reaches).
   Read past the diff where an invariant is shared: when a change makes one path safe (a lock, a
   fresh read, an auth check, a truthful state), check the unchanged paths that touch the same thing.
4. **Checks**: run the profile's checks for the changed domains, quick and full tier (quick only in
   `quick` mode), and report them with the trust vocabulary, exactly as `/akhiq.gate` does.

When a finding needs reproducing at run time, use throwaway member folders, never the maintainer's
real repositories or live sessions (Principle II).

## Findings

Each finding has a `file:line`, the concrete failure (which input or action produces which wrong
result) and a fix. A finding without a concrete failure is INFO. Classify every finding; never drop
one to keep the report short.

| Severity | Meaning | Orchestrator mapping |
|----------|---------|----------------------|
| BLOCKER | Breaks a constitution principle, a security rule or private data (X). Private data already committed needs a history rewrite and key rotation, which the maintainer decides | CRITICAL |
| ERROR | A bug or a requirement not met; a check `UNPROVEN` or `NOT RUN` while its domain changed | HIGH |
| WARNING | Works, but will cause trouble: fragile, misleading, hard to change | MEDIUM |
| INFO | Suggestion, or a concern without a concrete failure | LOW |

Fix what is unambiguous, then re-run the checks the fix touched. Ask before a fix that changes a
requirement or a decision.

## Report

Constitution results by principle, spec coverage, unexpected changes, findings by severity (fixed and
open), the checks table with totals, and what the review did not cover. Never report a check as passing
unless the trust rule allows it.
