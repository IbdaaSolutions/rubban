---
description: Execute the implementation plan using a team of specialized agents working in parallel across domains.
argument-hint: "[phase N | task TXXX | continue]"
---

## User Input

```text
$ARGUMENTS
```

You **MUST** consider the user input before proceeding (if not empty).

## Usage

```
/akhiq.swarm                     # Start/resume from first incomplete task
/akhiq.swarm phase 2             # Start/resume from Phase 2
/akhiq.swarm task T015           # Start from specific task
/akhiq.swarm continue            # Resume from last incomplete task
```

## Overview

This command is the **parallel team-based** alternative to `/speckit-implement`. Instead of executing
tasks sequentially in a single agent, it spawns specialized domain agents that work in parallel on their
assigned tasks, with a quality advocate reviewing each phase as a whole.

**Use `/akhiq.swarm` when:** Feature spans multiple domains (e.g. service + board + catalogue), or has
10+ tasks across domains.
**Use `/speckit-implement` when:** Feature is single-domain, small, or sequential by nature.

Domains, their paths, owner agents and checks come from the **Project profile** in
`.claude/skills/akhiq/SKILL.md`. Read it in STEP 1.

## Execution Protocol

### STEP 1: SETUP

**Detect Feature Context:**
- Extract feature name from current git branch (pattern: `NNN-feature-name`)
- Set `FEATURE_DIR = specs/{feature}/`
- Example: Branch `002-stale-badges` -> `specs/002-stale-badges/`

**Load Required Files:**

MANDATORY (abort if missing):
- `FEATURE_DIR/tasks.md` - If missing, suggest running `/speckit-tasks` first
- `FEATURE_DIR/plan.md` - Needed for tech stack and architecture context
- The Project profile - If its Domains table still has TBD paths for domains this feature touches,
  STOP: "Fill in the Project profile from plan.md first — agents need file fences."

OPTIONAL (load if present):
- `FEATURE_DIR/spec.md` - For requirement traceability to user stories
- `FEATURE_DIR/data-model.md` - For entity relationships and schema
- `FEATURE_DIR/contracts/` - For service ↔ board contracts
- `docs/decisions.md` - Decisions the plan must honour

**Parse tasks.md Structure:**
- Extract all tasks (format: `- [ ] TXXX` or `- [x] TXXX`)
- Identify phases (format: `## Phase N: {name}`)
- Identify task markers: `[V]`, `[P]`, `[G]`, `[US#N]`
- Find first incomplete task (`- [ ]`)
- Calculate completion stats (X completed / Y total)

**Process User Arguments:**
- No args -> start from first incomplete task
- `phase N` -> find first incomplete task in Phase N
- `task TXXX` -> start from that specific task
- `continue` -> same as no args (resume mode)

**Show Progress Summary:**
```
Feature: {feature-name}
Progress: X/Y tasks (Z%)
Current Phase: Phase N - {phase_name}
Starting from: TXXX - {task description}
Mode: SWARM (parallel team execution)
```

### STEP 2: TASK CATEGORIZATION

Assign each incomplete task to a domain. **File paths decide first**: if the task names a path, the
profile's Domains globs pick the owner. Only when a task names no path, fall back to keywords:

| Keywords in Task Description | Domain → Agent |
|------------------------------|----------------|
| `CLI`, `rub <command>`, `Typer`, `service`, `FastAPI`, `endpoint`, `WebSocket`, `auth`, `sqlite`, `store`, `launch`, `session`, `tmux`, `ttyd`, `Claude Code hook`, `pyproject` | python → **python-engineer** |
| `board`, `card`, `lane`, `component`, `page`, `view`, `React hook`, `composer`, `theme`, `token`, `RTL layout`, `Vitest`, `Playwright`, `package.json` | board → **board-engineer** |
| `catalogue`, `locale`, `translation`, `i18n`, `key` | i18n → **i18n-specialist** |
| `docs/`, `documentation`, `guide`, `README`, `CHANGELOG`, `example config` | docs → **docs-engineer** |
| `[G]` gate marker | **lead** (run directly, never delegated) |
| `[V]` validation marker | **lead** (run directly after task agent finishes) |

> **"hook" is ambiguous here.** A Claude Code hook (state reporting, supplied at launch) is python; a
> React hook is board. Decide by path, and if there is none, by the task's context — ask if unclear.

**Cross-domain tasks** (touching multiple domains): split into sub-tasks per domain. Example:
"Show a stale badge on cards" becomes:
- python-engineer: add the age and staleness fields to the state the service emits
- board-engineer: render the badge with source and age, state not by colour alone
- i18n-specialist: add the badge and tooltip keys to every locale

**Display Categorization Table:**
```
Task Assignments:
| Task | Description | Agent | Markers |
|------|-------------|-------|---------|
| T001 | Add staleness to state model | python-engineer | [P] |
| T002 | Render stale badge | board-engineer | [P] |
| T003 | Add badge keys | i18n-specialist | [P] |
| T004 | Validation checkpoint | lead | [V] |
| T005 | Phase gate | lead | [G] |
```

### STEP 3: CONDITIONAL TEAM CREATION

**Determine Required Agents:**
Only spawn agents that have tasks assigned to them.

```
Required agents for this feature:
- python-engineer: 8 tasks
- board-engineer: 6 tasks
- i18n-specialist: 3 tasks
- quality-advocate: spawned once per phase gate (not per task)
- docs-engineer: 0 tasks (NOT spawning)
```

**Spawn ceiling — hard limits:**
- **One agent per domain.** Never two agents on the same domain, however many tasks it holds.
  Tasks queue within a domain; they do not justify a second agent.
- **Maximum concurrent agents = profile domains with an owner agent + the quality-advocate.**
  The domain list is the cap.
- **If only one domain has tasks, don't swarm** — run `/speckit-implement` directly. A single
  subagent for a single domain is pure context-re-establishment overhead with no parallelism won.
- Never spawn an agent for work the lead can finish in a handful of tool calls.

**Track Tasks:**
`tasks.md` is the task board — there is no separate task tool. For each incomplete task, prepare a
brief for its domain agent containing:
- Task ID (TXXX)
- Full task description from tasks.md
- Domain context (which files to read/modify — within the profile's paths for that domain)
- Relevant constitution principles (from the profile's Constitution map)
- The domain's quick-tier check IDs and commands from the profile
- Dependencies on other tasks (hold a dependent task back until its prerequisite is reported done)

**Spawn Agents:**
For each needed domain agent, use the Agent tool with:
- `subagent_type`: The agent type matching `.claude/agents/{agent-name}.md`
- `name`: The agent name (e.g., `python-engineer`) — this is what makes it addressable via SendMessage
- Initial prompt: Plan summary + assigned tasks + domain-specific context, plus these standing rules:

```
- Implement ONLY your assigned tasks, at the scope they specify. Do not refactor, add
  abstractions, tidy adjacent code, or add error handling for cases that cannot happen.
- Only edit files in your domain's paths. If you find a problem outside them, report it to
  the lead — do not fix it. Another agent owns those files and will conflict with you.
- Do not spawn subagents. Verify your own work by running your domain's checks. Report each
  as PASS / FAIL / UNPROVEN / NOT RUN — <reason>; never PASS for a check the profile does not
  mark PROVEN.
- Never run git write commands (`git commit`, `git push`, or any other).
- Write nothing private: no names, home paths, emails, hostnames, IPs, private project names.
- Report completion with the task ID, files changed, catalogue keys needed, and anything you
  deferred or found out of scope. Keep it to that — no narrative summary.
```

> There is no team to create. The session has a single implicit team, and `team_name` is
> accepted-but-ignored — don't pass it. Agents coordinate via `SendMessage` to the `name` above.

**Do not spawn quality-advocate up front.** It is spawned at each `[G]` phase gate, reviews the
whole phase's diff at once, and exits.

### STEP 4: PHASE-BY-PHASE EXECUTION

**Critical Rule: Phases are STRICTLY sequential.** A phase gate must pass before the next phase begins.

**Within a Phase:**

1. **Assign all tasks for the current phase** to their respective domain agents by message (SendMessage to the agent's `name`)
2. **Parallel execution**: Tasks with `[P]` marker run concurrently across agents. Tasks without `[P]` run sequentially within their domain.
3. **Monitor progress**: Watch for agent completion messages

**Per-Task Flow:**
1. Lead assigns task to domain agent via message: "Implement TXXX: {description}. Read {context files} first."
2. Agent reads context, implements, **verifies its own work**, and reports completion with a summary of changes
3. Lead marks the checkbox in tasks.md (`- [x] TXXX`)
4. Lead records the suggested commit message — **does not run `git commit`.**

> **No per-task review round-trip.** Agents verify their own work, and a spawned reviewer that
> re-checks a single fresh task produces over-verification rather than coverage. Adversarial review
> moves to the `[G]` gate, where the advocate sees the whole phase at once and can catch the
> cross-task and cross-domain seams a per-task view never shows.

> **Never run `git commit` or `git push`.** At the end of a phase, state "ready to commit", show the
> changed set, and hand over a paste-ready Conventional Commits message, e.g.
> `git commit -m "feat(board): show stale badge on cards" -m "Task: TXXX"`. The maintainer runs it.
> Commit messages carry nothing private (Principle X).

**i18n Coordination ("write with, not after"):**
- When board-engineer reports keys it needs, lead forwards them to i18n-specialist at once.
- A board task is not done until its keys exist in **every** locale folder — the `[V]` after it
  includes the parity check. A later "translation pass" means Principle XI was broken.
- This can happen in parallel with other work.

**`[V]` Validation Checkpoints:**
Lead runs directly (not delegated): the quick-tier checks from the profile for the domain(s) the task
touched, plus the parity check if catalogue or board files changed. Report results with the profile's
vocabulary. On `FAIL`: STOP, fix issues (delegate fixes to domain agents), re-validate.

**`[G]` Quality Gates:**
Lead runs directly at phase boundaries:

1. **Profile checks** — run the `/akhiq.gate` protocol: quick tier for changed domains, every `always`
   check, full tier on the final phase. Never a remembered subset.

2. **Constitution map** — apply it to the phase's changed files.

3. **Adversarial review — one quality-advocate for the whole phase.**
   Spawn a single `quality-advocate` with the phase's full diff and let it exit when done:
   - `subagent_type`: `quality-advocate`, `name`: `advocate-phase{N}`
   - Prompt: the phase's task IDs, `git diff` scope for the phase, the constitution principles
     relevant to the changed file types, and: *"Review this phase as a whole. Prioritise the
     seams — cross-task and cross-domain contracts, integration gaps, and constitution
     violations. Report every finding with severity; do not filter to what you judge important.
     Do not modify files."*
   - Route each **BLOCKER** to the owning domain agent as a fix task, then re-run steps 1–2.
     Do not re-spawn the advocate to confirm a fix — verify it with the deterministic checks.

Gate verdict follows `/akhiq.gate`: FAILED → STOP, fix all BLOCKING issues, re-run. INCOMPLETE
(checks `UNPROVEN` or `NOT RUN`) → not a pass; wire/prove them or ask the maintainer. Only proceed
when the gate PASSES or the maintainer has accepted the named untrusted checks.

### STEP 5: COORDINATION RULES

**File Ownership (Prevents Conflicts):**
- Each agent owns exactly the paths its domain has in the profile's Domains table
- Domains marked "lead only" (specs, tooling) are the lead's
- **Lead** is sole owner of `tasks.md` (checkbox updates) and of the profile itself

**Conflict Prevention:**
- If two agents need the same file: lead sequences access (one waits)
- Cross-domain dependencies: task B blocked by task A means B's agent waits for A's completion
- Lead monitors for file conflicts and resolves by sequencing

**Communication Protocol:**
- Agents report to lead (not to each other) unless explicitly instructed
- Lead coordinates cross-domain handoffs (e.g., "the state route is ready, board-engineer can now render it")
- Quality-advocate reports to lead only; lead forwards blockers to responsible agent

### STEP 6: COMPLETION

When ALL tasks in ALL phases are completed and ALL gates passed:

**Per-Agent Contribution Summary:**
```
Agent Contributions:
| Agent | Tasks | Files Modified |
|-------|-------|----------------|
| python-engineer | T001, T003 | {paths} |
| board-engineer | T002, T004 | {paths} |
| i18n-specialist | T005 | {catalogue}/{every locale}/... |
| quality-advocate | 2 phase-gate reviews | 3 blockers caught, 2 warnings |
```

**Spec Coverage Report (if spec.md exists):**
1. Extract user stories from `spec.md`
2. Map completed tasks to user stories (via `[US#N]` markers)
3. Show coverage per user story

**Shutdown Agents:**
1. Send `shutdown_request` to all agents
2. Wait for confirmations

> There is no team to delete.

**Next Steps:**
```
Next steps:
  1. Run /akhiq.review for comprehensive final review
  2. Try the feature against a throwaway workspace (temporary member folders, never real repos)
  3. Ready to commit — then open a PR against main
```

## Important Rules

1. **NEVER skip the phase-gate review** — Every `[G]` gate includes a quality-advocate pass over the whole phase.
2. **Phases are sequential** — Never start Phase N+1 until Phase N gate passes
3. **Lead owns tasks.md and the profile** — Only the lead updates checkboxes or profile rows
4. **File ownership** — Each agent edits only its domain's paths
5. **Gate tasks run inline** — `[G]` and `[V]` markers are handled by lead, never delegated
6. **Never commit** — no `git commit` or `git push`. Hand the maintainer a paste-ready command at each phase boundary.
7. **Cross-domain splits** — Tasks spanning domains are split into sub-tasks per agent
8. **Respect the spawn ceiling** — One agent per domain, no second agent on a domain, no verifier agents. If one domain has all the tasks, don't swarm at all.
9. **Never expand scope** — Agents implement their assigned tasks. Problems outside the task get reported to the lead, not fixed.
10. **Untrusted checks are not passes** — `UNPROVEN` and `NOT RUN` never count as `PASS`.
11. **Stop on gate failure** — Don't proceed until all BLOCKING issues are resolved
12. **State what was skipped** — Any domain, check, or task passed over goes in the completion summary. An unstated omission reads as coverage.

## Integration with Other Commands

- **Before**: `/speckit-tasks` (or `/akhiq.speckit-prepare`) and a filled-in Project profile
- **Instead of**: `/speckit-implement` (this is the parallel alternative)
- **At Gates**: Uses the `/akhiq.gate` protocol, run inline
- **After**: Run `/akhiq.review` for final comprehensive review before PR

## Error Handling

- **Missing tasks.md**: Abort with message: "No tasks.md found. Run /speckit-tasks first."
- **Missing plan.md**: Abort with message: "No plan.md found. Run /speckit-plan first."
- **Profile paths TBD**: Abort with message: "Fill in the Project profile from plan.md first."
- **Agent failure**: If an agent errors out, lead takes over that agent's remaining tasks sequentially
- **Gate failure**: STOP at phase boundary, show issues, delegate fixes, re-run gate
- **File conflict**: Lead sequences access — one agent waits while other finishes
- **No tasks for domain**: Don't spawn that agent (zero cost)
