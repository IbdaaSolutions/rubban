---
description: Context establishment ritual — show feature progress, current phase, next task, profile readiness and suggested action at session start.
---

## User Input

```text
$ARGUMENTS
```

You **MUST** consider the user input before proceeding (if not empty).

## Goal

Quick context establishment at the start of a session. Shows where you are, what's done, which quality
checks can actually be trusted yet, and what to do next.

## Execution Protocol

### 1. Detect Feature Context

Extract feature name from current git branch:
```bash
git branch --show-current
```

Parse branch name (pattern: `NNN-feature-name`).
Set `FEATURE_DIR = specs/{feature}/`

If branch doesn't match pattern (e.g., `main`):
- Report: "Not on a feature branch. `main` is protected — switch to a feature branch or run
  `/speckit-specify` to start a new feature."
- Still run steps 4–5 and the profile readiness line (step 5b), then stop.

### 2. Check Available Artifacts

Check which design artifacts exist in `FEATURE_DIR`:

| Artifact | Path | Status |
|----------|------|--------|
| Spec | `FEATURE_DIR/spec.md` | EXISTS / MISSING |
| Plan | `FEATURE_DIR/plan.md` | EXISTS / MISSING |
| Tasks | `FEATURE_DIR/tasks.md` | EXISTS / MISSING |
| Research | `FEATURE_DIR/research.md` | EXISTS / MISSING |
| Data Model | `FEATURE_DIR/data-model.md` | EXISTS / MISSING |
| Contracts | `FEATURE_DIR/contracts/` | EXISTS / MISSING |
| Quickstart | `FEATURE_DIR/quickstart.md` | EXISTS / MISSING |
| Checklists | `FEATURE_DIR/checklists/` | EXISTS / MISSING |

### 3. Parse Task Progress (if tasks.md exists)

Count task statuses:
- Completed: `- [x]` entries
- Pending: `- [ ]` entries
- Total: sum of both
- Percentage: completed / total * 100

Identify current phase:
- Find first phase containing an incomplete (`- [ ]`) task
- Extract phase name from `## Phase N: {name}` heading

Identify next task:
- Find first incomplete task (`- [ ]`)
- Extract task ID and description

Check markers: if `tasks.md` has no `[G]` tasks, note "tasks.md has no `[G]` gates — stock
`/speckit-tasks` output; add them (see `/akhiq.speckit-prepare`) before implementing".

### 4. Git Status

```bash
git status --short
git log --oneline -5
```

Summarize:
- Uncommitted changes count (modified, added, deleted)
- Untracked files count
- Whether there are staged changes
- Last 5 commits for recent activity context

### 5. Constitution Version and Profile Readiness

a. Read the version line of `.specify/memory/constitution.md`.

b. Read the **Project profile** in `.claude/skills/akhiq/SKILL.md`:
- count TBD paths in the Domains table;
- count checks by status (`NOT WIRED` / `WIRED` / `PROVEN`).

If the plan exists but the profile still has TBD paths, say so — the profile is filled in by the lead
after `/speckit-plan`, not by the stock skill.

### 6. Output Context Report

```markdown
## Bearings: {feature-name}

**Branch**: {branch-name}
**Constitution**: v{version}
**Profile**: {n} TBD paths · checks {p} PROVEN / {w} WIRED / {u} NOT WIRED

### Artifacts
| Artifact | Status |
|----------|--------|
| Spec | {status} |
| Plan | {status} |
| Tasks | {status} |
| ... | ... |

### Progress
{X}/{Y} tasks completed ({Z}%)
Current Phase: Phase {N} - {phase_name}
Next Task: {TXXX} - {task description}

### Git Status
- {N} uncommitted changes
- {M} untracked files

### Recent Activity
- {commit 1}
- ...

### Suggested Action
{action}
```

### 7. Suggest Next Action

Based on the state detected, suggest the most appropriate next step:

| State | Suggestion |
|-------|-----------|
| No spec.md | "Run `/speckit-specify` to create a feature specification" |
| Spec exists, no plan | "Run `/akhiq.speckit-prepare` (or `/speckit-plan` → `/speckit-tasks` → `/speckit-analyze`)" |
| Plan exists, no tasks | "Run `/speckit-tasks`, then add the `[V]`/`[G]` markers" |
| Plan exists, profile still TBD | "Fill in the Project profile in `.claude/skills/akhiq/SKILL.md` from plan.md" |
| Tasks exist, uncommitted changes | "Review the working tree and commit when ready (your call), then continue with `/akhiq.speckit-branch-delivered` (or `/speckit-implement` for a small remainder)" |
| Tasks exist, mid-phase | "Continue with `/akhiq.speckit-branch-delivered` — next task: {TXXX}: {description}" |
| Phase boundary (all tasks in phase done, gate pending) | "Run `/akhiq.gate` for Phase {N} quality gate" |
| All tasks done, no review | "Run `/akhiq.review` for final comprehensive review before PR" |
| All tasks done, reviewed | "Ready to create PR — all tasks complete and reviewed" |

## Important Notes

- This command is READ-ONLY — it never modifies any files
- Run at the start of every session to establish context
- Quick and token-efficient — only reads what's needed
- If tasks.md doesn't exist, focus on artifact status and suggest next workflow step
