---
description: Constitution-aware code review with severity levels, spec traceability, and auto-fix capabilities. Supports `quick` mode for in-flight sweeps and `ultrathink` for max reasoning depth.
argument-hint: "[quick] [ultrathink]"
---

## User Input

```text
$ARGUMENTS
```

You **MUST** consider the user input before proceeding (if not empty).

## Mode Detection

Parse `$ARGUMENTS` for these flags (combinable, any order):

| Flag | Effect |
|------|--------|
| `quick` | Scope to `git diff HEAD` only. Skip constitution mapping, spec traceability, and severity classification. Run quick-tier checks only. Fast in-flight sweep. |
| `ultrathink` | Apply maximum reasoning depth to every finding. **Not a scope/check change** — it changes how hard you reason, not what you run. Works with any scope. |
| _(none)_ | Default: full branch review (`main...HEAD` plus uncommitted) with constitution compliance + spec traceability + severity classification. |

Modes combine: `/akhiq.review quick ultrathink` is valid ("deep review of what I just changed").

## Goal

Comprehensive, constitution-aware code review. Default mode is the final checkpoint before a PR. Quick
mode is an in-flight sweep of uncommitted changes.

Domains, paths, checks and the constitution map come from the **Project profile** in
`.claude/skills/akhiq/SKILL.md`. Read it first. This file never hard-codes them.

## Execution Protocol

### Phase 1: GATHER CHANGES

**Quick mode:**
```bash
git status --short
git diff HEAD --name-only
git ls-files --others --exclude-standard
```
Scope = uncommitted (staged + unstaged + untracked) files only.

**Default / ultrathink mode:**
```bash
git status --short
git diff HEAD --name-only
git diff main...HEAD --name-only    # three dots — see note
git ls-files --others --exclude-standard
git log main..HEAD --oneline
```
Scope = everything on this branch vs main (committed + uncommitted).

> **Use three dots for the file diff.** `main..HEAD` diffs the two *tips*, so if `main` has
> advanced since you branched, every commit landed on `main` shows up as a reverse-change in
> your review and you waste the pass on other people's code. `main...HEAD` diffs from the
> merge base — i.e. what *this branch* actually changed. Keep `git log main..HEAD` on two dots;
> that one is already merge-base-relative.

**Categorize files (both modes)** by the profile's **Domains** table. Files no glob matches go to
"Other" and are still reviewed. Skip the profile's **Not review targets** — flag one only if it
changed *without* its source.

Commit messages on the branch are in scope too: Conventional Commits, and nothing private (X).

### Phase 2: CONSTITUTION COMPLIANCE

**Skip this phase in `quick` mode.**

Load `.specify/memory/constitution.md` and the profile's **Constitution map**. For each changed file,
read it and check it against every principle the map assigns to its kind. Report findings with
`file:line` references.

Principles that apply to **every** file, whatever the map says:

- **X — Public-safe.** No secrets, home-directory paths, emails, hostnames, IPs, tailnet or device names,
  private project or client names, or captured transcripts / hook payloads / logs. Placeholders only.
- **IX — Generic tool.** No real workspace's names, paths or conventions in code, tests or defaults.

Rules that are easy to get subtly wrong — read the code, don't pattern-match:

- **I.** A transitive dependency counts. Check lockfiles for Claude API / SDK packages, and any
  diagnostic or bug-report path for credential files or keychain access.
- **II.** "Writes under a member path" includes temp files, caches, lock files, hook config and
  `.claude/` inside the member. Git *read* commands are fine; any write subcommand is not.
- **IV.** The bypass rule is about *defaults*. An explicit per-member opt-in is allowed only if it is
  shown on the board while active. Nothing may approve, deny or answer a permission prompt — including
  the composer, which must be disabled while a decision is pending.
- **V.** "idle" or "done" inferred from silence is a guess. Missing signal → missing; old → stale.
- **VIII.** WebSocket upgrades and the terminal path need auth too, and read-only views are not exempt.
  Forwarded headers are honoured only when the *peer* is a configured trusted proxy.
- **XI.** No code may branch on a specific language code; direction, plurals and formats come from
  locale data. No assembled sentences. The terminal stays LTR and untranslated. Conversation text is
  never reshaped, reordered, transliterated or translated.

### Phase 3: STANDARD QUALITY CHECKS

**Runs in both modes.**

For each changed file, check:

#### Code Cleanup
- [ ] **Unused imports / variables / functions** — remove dead code
- [ ] **Debug statements** — `print()`, `breakpoint()`, `console.log`, `debugger`
- [ ] **Commented-out code** — remove unless justified
- [ ] **TODO/FIXME comments** — address or remove

#### Python
- [ ] **Types** — public functions typed; no unexplained `Any` / `# type: ignore`
- [ ] **sqlite3** — parameterised queries only; connections and transactions closed
- [ ] **Subprocess** — argument lists, never `shell=True` with interpolated input; git invoked read-only
- [ ] **Async** — no blocking calls on the event loop in the service
- [ ] **CLI strings** — kept in one place (XI); machine-readable output language-neutral
- [ ] **Tests** — rules under I, II, IV, VIII, X, XI have tests that would fail if the rule broke

#### TypeScript / React (board)
- [ ] **Type safety** — no `any`, proper typing
- [ ] **Strings** — every user-visible string (labels, tooltips, `aria-label`, errors, empty states)
      is a catalogue key; no private component strings
- [ ] **RTL** — logical properties (start/end), never left/right; directional icons mirror; LTR
      islands (paths, commands, names, numbers with units) direction-isolated
- [ ] **Theming** — colours, spacing, type from design tokens, never hard-coded (XII)
- [ ] **Accessibility** — keyboard operable, labelled controls, contrast, state not by colour alone
- [ ] **Responsive** — works at phone width through desktop, by touch
- [ ] **Truthful state** — every state shows source and age; no offline queueing; offline shown as offline
- [ ] **React hooks rules** — dependency arrays correct

#### Catalogue
- [ ] **Parity** — every new key exists in **every** locale folder on disk, not just `en`/`ar`
- [ ] **Reuse first** — no semantic duplicate of an existing key
- [ ] **Composed, not translated** (XI-b) — no copied English in non-`en` locales; one concept, one term
- [ ] **Interpolation** — named placeholders; plurals per locale's own categories

#### Cross-Cutting
- [ ] **Error handling** — errors surfaced, not swallowed; no defensive handling for impossible cases
- [ ] **Security** — input validation, no secrets, auth on every endpoint
- [ ] **Versions** — any version a change relies on was verified (installed tool, lockfile, upstream
      release data), not taken from memory
- [ ] **Docs** — platform claims labelled MEASURED / INFERRED / GUESSED (VII)
- [ ] **Changelog** — if the plan adopts one, notable changes logged under `## [Unreleased]`

### Phase 4: SPEC TRACEABILITY

**Skip this phase in `quick` mode.**

If `FEATURE_DIR/tasks.md` exists:

1. Load tasks.md and extract all tasks with their file path references
2. For each changed file on the branch:
   - Try to map to a task in tasks.md (by file path in task description)
   - If no task maps: flag as **UNEXPECTED CHANGE**
   - Categorize: intentional refactor? bug fix? scope creep?
3. For each completed task (`- [x]`):
   - Extract expected file paths from description
   - Check if those files actually changed (appear in git diff)
   - If task marked done but file unchanged: flag as **POTENTIALLY INCOMPLETE**
4. For each FR touched by the branch, check the behaviour matches the spec's wording, not just its intent.

### Phase 5: RUN AUTOMATED CHECKS

Run the profile's **Checks** table — all of it that applies, never a remembered subset.

- **Quick mode:** quick-tier checks for changed domains, plus every `always` check.
- **Default / ultrathink:** quick **and** full tiers for changed domains, plus every `always` check.

Report each check by ID with the profile's result vocabulary: `PASS`, `FAIL`, `UNPROVEN`,
`NOT RUN — <reason>`, `SKIPPED — no diff in <domain>`. A check that is not `PROVEN` never reports
`PASS`, and a crash, a missing tool or a scan of zero files is `NOT RUN`, never a pass. Do not
stop on the first failure — you want the full list.

Repo-wide (`always`) checks are cheap and run on every review, because a Python-only diff can still
leak a home path into a doc or a fixture.

**Auto-fix note**: if lint/format checks fail, offer the tool's own auto-fix before recording a
finding. Re-run the failing check after auto-fix.

### Phase 6: SEVERITY CLASSIFICATION

**Skip this phase in `quick` mode** (report findings as a flat list instead).

Classify all findings:

**BLOCKER** (must fix before commit):
- Constitution MUST violations
- Private information in any file or commit message (X) — raise immediately; if already committed,
  the fix is a history rewrite plus rotation, decided by the maintainer
- Security issues (secrets, injection, XSS, unauthenticated endpoint, forwarded headers trusted from anyone)
- Any profile check `FAIL`

**ERROR** (must fix before PR):
- User-visible strings without keys in every locale; copied English in a non-`en` locale
- Accessibility failures against WCAG 2.1 AA
- TypeScript `any` in new code
- A rule under I, II, IV, VIII, X or XI with no test proving it
- A selected check `UNPROVEN` or `NOT RUN` while its domain changed

**WARNING** (should fix):
- Code style inconsistencies
- TODO/FIXME in new code
- Unlabelled platform claims in docs

**INFO** (optional suggestions):
- Minor refactoring opportunities
- Documentation suggestions
- Alternative approaches

> **Mapping for orchestrators** that speak CRITICAL/HIGH/MEDIUM/LOW (e.g. `/akhiq.speckit-branch-delivered`):
> BLOCKER = CRITICAL, ERROR = HIGH, WARNING = MEDIUM, INFO = LOW.

### Phase 7: GENERATE REPORT

**Quick mode report:**

```markdown
## Quick Review: {branch-name}

### Issues Found
- [{file}:{line}] {description}

### Checks
| ID | Result |
|----|--------|

### Clean Files
- {list}
```

**Default / ultrathink mode report:**

```markdown
## Akhiq Review: {feature-name}

### Constitution Compliance
| Principle | Status | Files Checked | Issues |
|-----------|--------|---------------|--------|
| I. Official CLI only | PASS/FAIL/N/A | {count} | {details} |
| II. Members not ours to change | ... | ... | ... |
| ... (every principle I–XII, XI-b) | ... | ... | ... |

### Spec Coverage (if tasks.md exists)
| User Story | Completed Tasks | Changed Files | Coverage |
|------------|----------------|---------------|----------|
| US1: ... | A/B | N files | COVERED/PARTIAL/UNCOVERED |

### Unexpected Changes
- {file} — changed but no task references this file

### Potentially Incomplete Tasks
- {TXXX} — marked done but expected file unchanged

### Issues by Severity

#### BLOCKER ({count})
- [{file}:{line}] {description}

#### ERROR ({count})
- [{file}:{line}] {description}

#### WARNING ({count})
- [{file}:{line}] {description}

#### INFO ({count})
- [{file}:{line}] {description}

### Checks
| ID | Check | Result |
|----|-------|--------|

State the counts explicitly: "{pass} PASS · {fail} FAIL · {unproven} UNPROVEN · {notrun} NOT RUN ·
{skipped} SKIPPED". A silently partial run reads as a clean one.
```

### Phase 8: FIX ISSUES

After presenting the report:

1. **Auto-fixable issues**: offer to fix automatically:
   - Remove debug statements and unused imports
   - Apply the lint/format tools' own auto-fix
   - Add missing catalogue keys — **with a value composed in each language for every locale folder.**
     Never insert English placeholders into other locales: parity compares keys, not values,
     so placeholders turn a red check green while shipping untranslated UI. That is worse than
     the original finding, because the next review sees a pass. If you cannot compose a locale
     well, escalate (XI-b) instead of guessing.

2. **Manual review needed**: list issues requiring a human decision:
   - Architecture questions
   - Constitution trade-offs or proposed amendments
   - Anything touching private data already committed

3. **Never silently narrow scope.** If you skipped a domain, a check, or a file because it
   looked unrelated, say so in the report. An unstated omission reads as coverage.

### Phase 9: FINAL VERIFICATION

After fixes, re-run the profile checks for every domain you touched **and** every `always` check —
a fix in one domain can trip a check in another.

**Report the actual result** — if something still fails, say so with the output rather than declaring
readiness.

## Ultrathink Directive

If `$ARGUMENTS` contains `ultrathink`:

- **Think deeply about each finding** — don't just pattern-match; trace the actual logic.
- **Consider second-order effects** — does proposing this fix break something else? Is there a subtle invariant the pattern assumes?
- **Read surrounding code, not just changed lines** — understand the context the change lives in.
- **Question whether intended behavior matches the spec** — don't just check that code works; check that it does the right thing.
- **Look for what's *missing*** — not every issue shows up as a pattern match. A skipped edge case is invisible unless you think about it.
- **Verify the finding before reporting it.** For each candidate, construct the concrete failure:
  what input or state produces what wrong output? If you cannot, it is INFO at most. A confident
  wrong finding costs more review time than a missed subtle one.

The checks list doesn't change — your reasoning depth does.

**Report every severity, always.** Do not filter to "just the important ones", and do not add
such an instruction to this file later. Severity is *classified* in Phase 6, never *suppressed*
— a suppression filter reliably drops real findings along with the noise. If the list is long,
order it by severity; don't truncate it.

Related but distinct: `/code-review ultra` is a separate, user-triggered multi-agent cloud
review of the branch. It cannot be launched from here — do not attempt to invoke it.
`ultrathink` is this command reasoning harder in-session.

## Output Summary Format

```markdown
## Review Summary

### Mode
{default / quick / ultrathink / quick+ultrathink}

### Issues Found & Fixed
- [{file}:{line}] {description} -> Fixed

### Issues Found (Manual Review Needed)
- [{file}:{line}] {description} - {reason it needs human decision}

### Clean Files
- {list of files reviewed with no issues}

### Checks
- {pass} PASS · {fail} FAIL · {unproven} UNPROVEN · {notrun} NOT RUN · {skipped} SKIPPED

### Not Covered
- {domain/check/file skipped and why — write "nothing" only if that is true}

### Readiness
- READY FOR PR / NEEDS FIXES ({count} remaining issues) / IN-FLIGHT SWEEP COMPLETE
```

`READY FOR PR` requires: zero BLOCKERs, zero ERRORs, and every selected check `PASS` or
`SKIPPED — no diff`. An `UNPROVEN` or `NOT RUN` check on a changed domain means NEEDS FIXES.
Then: "ready to commit" — never commit or push yourself.

## When to Use Which Mode

| Mode | Scope | When |
|------|-------|------|
| `/akhiq.review` | Full branch | Final pre-PR review with constitution + spec traceability |
| `/akhiq.review quick` | Uncommitted (`HEAD`) | In-flight sweep before committing a task — leftovers, types, lint |
| `/akhiq.review ultrathink` | Full branch | Last look before merge — max reasoning depth on full checks |
| `/akhiq.review quick ultrathink` | Uncommitted | Deep review of a small but critical change |

## Important Notes

- **Quick mode is not a substitute for the full review.** Run default or ultrathink before creating a PR — quick alone skips constitution compliance and spec traceability.
- **Ultrathink doesn't add checks; it adds reasoning depth.**
- **Constitution violations are always BLOCKER** in default/ultrathink modes (quick mode doesn't classify).
- **Use `/akhiq.gate` for phase gates** — that's a programmatic gate with pass/fail semantics, different purpose.
- **All auto-fixes are offered, not forced** — user must approve.
- **Spec traceability only works if tasks.md has file path references** in task descriptions.
- **A check is trusted only once shown to fail on known-bad input.** Report the rest as `UNPROVEN`.
- **Reproduce behavioural findings, don't argue them from the diff.** For anything about what `rub`
  or the board *does* at runtime, reproduce it against a throwaway workspace whose members are
  temporary folders — never against real repositories (Principle II).
- **Check new surfaces against the project's own canon**, not against generic best practice: a new
  card against its sibling cards, a new command's output against the existing commands'. "Looks
  reasonable in isolation" is how inconsistent surfaces ship.
- **Second occurrence of a UI-mechanics bug is a design finding, not a bug finding.** If the same
  class of defect is being patched locally for the second time, the correct fix is a shared
  primitive plus a repo-wide sweep and a profile check — say that instead of approving patch #2.
- Never `git commit` or `git push` as part of a review.
