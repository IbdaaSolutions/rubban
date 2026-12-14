# Feature Specification: Lean development setup

**Feature Branch**: `020-lean-dev-setup`

**Created**: 2026-12-14

**Status**: Draft

**Input**: User description: "Lean development setup after Anthropic's 'Unhobbling agent harnesses' (claude.dev, 2026-12-08). Rework Rubban's own Claude Code development configuration (CLAUDE.md, the akhiq skill and its commands, the subagent definitions, and the constitution's development rules) so it fits what current Claude models (Opus 5.5, Fable 5.2, Sonnet 5.5) do unprompted: remove verification rituals, per-phase reviews, reasoning scaffolds, fixed process rituals, a fixed domain roster of sub-agents with forced delegation, and boosters; resolve the contradictions between akhiq files about review cadence and about where new work lands (Rust, D-44); keep stock spec-kit untouched and in use; keep every product principle, safety gate, approval and the check-trust rule (a check is trusted only once proven to fail on known-bad input; X1 stays UNPROVEN)."

## Context

The maintainer develops Rubban with Claude Code sessions guided by the following:

- `CLAUDE.md`.
- The constitution.
- Stock spec-kit skills.
- A project layer called **akhiq**: a skill holding the Project profile, five commands and five subagent definitions.
- Two akhiq orchestrators in the maintainer's user-level configuration.

Most of the akhiq layer was written for earlier models. A prompt audit, an independent read by Codex and one by Fable agree on the following:

- The layer contradicts itself on review cadence:
  - The skill says the boundary orchestrator reviews at every boundary.
  - The orchestrator itself reviews once at the end.
  - The swarm reviews every phase.
  - The skill says to run ralph in several passes, while ralph says it is one sweep.
- It routes new service and launch work to the Python app, though D-44 sends new work to Rust.
- It keeps a fixed roster of domain sub-agents with forced delegation.
- It carries dated prompt text: a "think harder" mode, MUST boosters, a start-of-session ritual, generic checklists, and history tables that load on every run.

The project-specific parts are load-bearing and must survive:

- The constitution's principles.
- The Checks table and its trust rule.
- The constitution map.
- The language-writing rules.

## Clarifications

### Session 2026-12-14 (maintainer away; answers chosen by the lead from the audit and the two outside views, each to be confirmed at review)

- Q: Is the fresh-context reviewer kept as a subagent or folded into the review command? → A: Kept as `quality-advocate`, one read-only agent. `/akhiq.review` runs it once over the finished branch when the maintainer or the orchestrator asks for a fresh-context read. A single agent with a narrow, read-only job is the one split the article keeps: a separate grader.
- Q: Where do the language rules live once the i18n agent goes? → A: In a project skill that triggers when catalogue strings are added or changed, carrying the XI-b composition rules and the `language_writer` setting. Composing in each language is specialist context, and a skill loads it into whichever session needs it.
- Q: Which sentences say how sessions finish? → A: Never commit or push. Do not announce "ready to commit". Give a paste-ready message when asked. This follows the maintainer's latest stated preference, which overrides the older "finish with 'ready to commit'" wording.
- Q: Do the shared user-level orchestrators change? → A: Only the one-line booster fix. Their other dated parts (per-task checks, the goal ceremony, `[V]` insertion) are handed over as a proposed diff, because another repository uses them too.
- Q: Is the "Report every severity; do not filter" rule kept? → A: Yes, as "classify, never suppress". Every finding also needs a concrete failure, and anything without one is INFO. It guards against a known failure mode: review filters that silently drop real findings.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - One consistent way to build a feature (Priority: P1)

The maintainer starts a feature, and every Claude session reads one coherent account of how work proceeds:

- stock spec-kit from spec to tasks;
- implementation;
- deterministic checks at phase gates;
- one review over the finished branch.

No two instruction files disagree about when reviews happen, which app new work goes to, or what a session must do first.

**Why this priority**: Contradictory instructions make the model guess which rule is current. This is the main defect found, and it affects every future feature.

**Independent Test**: Read every surviving instruction file side by side and confirm the review cadence, the target app for new work and the commit rule are each stated once, with no disagreement. No reference to a deleted command or agent remains outside historical `specs/`.

**Acceptance Scenarios**:

1. **Given** the reworked setup, **When** a session looks up how review works, **Then** every file that mentions review describes the same cadence: deterministic checks at each gate, and one review over the finished branch.
2. **Given** a new feature that touches the service or launch code, **When** a session decides where to write it, **Then** the instructions point it to `rust/`, with Python for fixes only.
3. **Given** the reworked setup, **When** a session searches for a command or agent that was removed, **Then** nothing outside historical feature folders still names it.

---

### User Story 2 - Less process text for the model to wade through (Priority: P2)

Sessions load only what carries project knowledge. That covers paths, check commands, the trust rule, the constitution map, the language rules and the real safety boundaries. Rituals, boosters, generic programming advice and change-history logs are gone from the files that load during work.

**Why this priority**: The article and Rubban's own credits experience both say dated process text costs tokens and steers models badly. It matters less than consistency, but it is the bulk of the work.

**Independent Test**: Compare the size of the akhiq layer and `CLAUDE.md` before and after, and confirm none of the dated patterns the audit names remains.

**Acceptance Scenarios**:

1. **Given** the reworked commands, **When** they are searched for "think deeply", "ultrathink" or "You **MUST** consider", **Then** nothing is found.
2. **Given** the reworked setup, **When** a session starts, **Then** no instruction tells it to run a context ritual first.
3. **Given** the reworked profile, **When** a check is looked up, **Then** its command, scope, tier, known-bad proof and status are still there, unchanged.

---

### User Story 3 - The constitution reads as rules, not history (Priority: P3)

Every session reads the constitution first. Today the first 145 lines are amendment history. After this feature the principles come first, and the history lives in a separate file that the constitution points to. The governance rule about where Sync Impact Reports go changes to match. That is an amendment, made and recorded the way the constitution's governance requires.

**Why this priority**: It is useful and cheap, but it changes governance, so it needs the maintainer's approval before merge.

**Independent Test**: Diff the constitution. The twelve principles and the Platform Constraints are unchanged byte for byte, the history is in the new file with nothing lost, and the version and amendment date are updated.

**Acceptance Scenarios**:

1. **Given** the amended constitution, **When** it is opened, **Then** the first section after the title is the Core Principles, preceded only by the current Sync Impact Report and a short pointer to the history file.
2. **Given** the history file, **When** compared with the removed text, **Then** every earlier Sync Impact Report is present, unchanged.

### Edge Cases

- **Something reads a removed file.** No code, test, CI step or hook reads the akhiq files. This was verified by search, and the only references are in test docstrings and historical specs. If one were found, the file stays or the reader is updated in the same change.
- **The user-level orchestrators are shared with other repositories** (another repository uses akhiq too). They must keep working unchanged there. Only a change that is safe for every repository is made to them, after a backup. Anything else is handed to the maintainer as a proposed diff.
- **The i18n agent is the configured language writer.** It is named in decision D-16 as the `i18n-specialist`. Its rules move to a skill, the `language_writer` setting keeps working, and the decision log records the change.
- **The Rust port still has no proven safety gate.** X1 stays UNPROVEN, and nothing in the rework may read as if a lighter process were safe for Rust safety work.
- **Spec-kit's own git hooks offer to commit after each stage.** Every such offer is declined, because the maintainer commits.

## Requirements *(mandatory)*

### Functional Requirements

**Consistency**

- **FR-001**: Every surviving instruction file MUST describe the same review cadence: deterministic checks at each `[G]` gate, and one review over the finished branch. A per-boundary review is an opt-in for risky branches only.
- **FR-002**: The instructions MUST say that new features land in `rust/` and the Python app gets fixes only (D-44). No routing rule may send new work to the Python app.
- **FR-003**: The commit rule MUST be stated the same way everywhere:
  - Sessions never commit or push without the maintainer's explicit instruction.
  - Sessions do not announce "ready to commit".
  - When the maintainer asks, they give a paste-ready Conventional Commits message.
- **FR-004**: No reference to a removed command, agent or mode may remain anywhere except in historical `specs/*` folders, test docstrings that cite past review IDs, and decision entries in `docs/decisions.md` that record the removal or are marked as amended by it.

**Removal of dated structure**

- **FR-005**: The fixed domain roster MUST go:
  - the swarm command;
  - the python, board and docs engineer agents;
  - the swarm mode of the sweep.

  Delegation becomes the model's own choice, guided by one sentence on when it pays.
- **FR-006**: Rituals and modes MUST go:
  - the start-of-session context ritual (`/akhiq.bearings`);
  - the multi-pass refinement sweep (`/akhiq.ralph`), whose two useful questions (is anything left unfinished, and is everything new reachable and wired) move into the review;
  - the `ultrathink` review mode and its "think deeply" prose.
- **FR-007**: Boosters, generic programming checklists and per-feature file-history tables MUST be removed from files that load during work.

**What stays**

- **FR-008**: The Project profile MUST keep its project-specific content unchanged:
  - Domains and paths.
  - The Checks table with every command, scope, tier, known-bad proof and status (X1 stays UNPROVEN).
  - The result vocabulary and trust rule.
  - The constitution map.
  - The tool traps.
  - The language-writer setting.
- **FR-009**: `/akhiq.gate` and `/akhiq.review` MUST keep their names, arguments (`[phase N | full]` and `[quick]`) and severity mapping, because the user-level orchestrators call them.
  - The gate runs deterministic checks, plus one read against the constitution map for any changed domain that no proven check covers (today the Rust port, X1 UNPROVEN).
  - The review covers spec traceability, the constitution map, wiring and completeness, each finding with a concrete failure.
  - The review classifies findings by severity and never suppresses them.
- **FR-010**: A fresh-context read-only reviewer MUST remain available for the end-of-branch review. Using it is optional, not mandated per phase.
- **FR-011**: The language-composition rules (XI-b) MUST remain available whenever catalogue strings are added or changed, as a skill.
- **FR-012**: Stock spec-kit files (`.claude/skills/speckit-*`, `.agents/skills/speckit-*`, `.specify/scripts`, `.specify/templates`) MUST NOT be edited.
- **FR-013**: The constitution's twelve principles and its Platform Constraints MUST remain unchanged byte for byte.

**Constitution and decisions**

- **FR-014**: The constitution's amendment history MUST move to a separate file in the same folder:
  - The constitution keeps the current Sync Impact Report and a pointer.
  - The governance clause about where reports go changes accordingly.
  - The Development Workflow's commit sentence matches FR-003.
  - The version is bumped and dated.
  - The amendment is marked as awaiting the maintainer's approval.
- **FR-015**: `docs/decisions.md` MUST record this rework as a new decision:
  - what changed and why;
  - the amendment to D-16, whose writer moves from an agent to a skill;
  - that it awaits the maintainer's approval.
- **FR-016**: `CLAUDE.md` MUST be a short entry point:
  - what Rubban is;
  - where new work goes;
  - what to read and when;
  - the rules that apply to every change (commit, Principle X, Principle XI, few tests);
  - one pointer to the profile for check commands, instead of a second copy.

**User-level configuration**

- **FR-017**: The two user-level orchestrators MAY receive only changes that are safe for every repository that uses them, after a backup outside any loaded folder. Any further change MUST be delivered as a proposed diff for the maintainer.
- **FR-018**: User-level findings outside Rubban MUST be reported to the maintainer, not acted on:
  - the image skill that loads in every project;
  - dangling skill links;
  - duplicate skills.

**Out of scope, recorded as follow-ups**

- **FR-019**: The feature MUST list these follow-ups and change none of them:
  - Rubban's own session templates (`src/rubban/launch/*_template.md`): a hardcoded language name, mandatory fan-out in the plan template, and the title protocol.
  - The product ideas of showing sessions time and usage, and a problem-report channel.
  - The missing Rust safety gate.
  - A settings hook that refuses commits, which needs the maintainer's authorisation.

### Key Entities

- **Instruction file**: any file that Claude Code loads into a session for this repository:
  - `CLAUDE.md`;
  - skills;
  - commands;
  - subagent definitions;
  - the constitution, which `CLAUDE.md` sends sessions to.
- **Project profile**: the table set in the akhiq skill that lists domains, check commands, the trust status of each check, and which principles apply to which files.
- **Check**: a deterministic command with a recorded known-bad proof and a status (PROVEN, WIRED or UNPROVEN).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Zero contradictions about review cadence, target app or commit rule across the surviving instruction files. Verified by one fresh-context review whose only question is whether any two files disagree.
- **SC-002**: The akhiq commands, agents and skill shrink by at least half in total lines (from about 2,000), and `CLAUDE.md` stays under 45 lines.
- **SC-003**: Zero occurrences of the dated patterns the audit names in files that load during work: `ultrathink`, "think deeply", "You **MUST** consider the user input", "start every session", "run multiple passes", and the per-feature path tables.
- **SC-004**: 100% of the Checks table rows survive with identical command, proof and status text.
- **SC-005**: The repository-wide checks (secret scan, private-data scan, locale parity) and the existing test suite pass unchanged after the rework.
- **SC-006**: The rewritten review, run once over an already-merged branch, re-finds the concrete defects that branch's own review found and fixed. This is measured once and recorded, with no break-the-code exercise.

## Assumptions

- The maintainer's broad instruction ("rebuild our skills, our CLAUDE.md, maybe our constitution… I'm going to let you decide most things") authorises these edits on a feature branch.
  - Governance-level changes (the constitution amendment and the new decision) are made but marked as awaiting approval at merge.
  - Nothing is committed.
- akhiq stays as Rubban's name for its thin layer over spec-kit, because the user-level orchestrators and the constitution refer to it.
- The `[V]` marker stays defined. It runs deterministic quick checks, not a model review, and the shared orchestrators add it for every repository.
- Clarification is done without the maintainer, who is away. Each choice that would normally be asked is recorded with its reason under Clarifications, and questions that only the maintainer can answer are batched for the end.
- No product code, test or board string changes, so Principle XI's locale parity is unaffected.
