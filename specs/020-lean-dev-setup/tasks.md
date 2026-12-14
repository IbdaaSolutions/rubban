# Tasks: Lean development setup

**Input**: Design documents in `specs/020-lean-dev-setup/`: spec.md, plan.md, research.md and quickstart.md.

**Tests**: None. No product behaviour changes. Verification is the repository-wide checks plus the searches in quickstart.md.

**Markers**:

- `[P]` means the task can run in parallel with others: it touches different files and depends on nothing unfinished.
- `[G]` is a gate. It runs the deterministic checks at a phase end.
- `[USn]` names the user story the task belongs to.

## Phase 1: Setup

- [x] T001 Back up the two shared user-level orchestrators. The backup goes to a dated folder outside every folder Claude Code loads commands from. Record that the backup exists, but not its path, in `specs/020-lean-dev-setup/proposed-user-level.md`.

## Phase 2: User Story 1, one consistent way to build a feature (P1)

**Goal**: Every surviving file describes the same review cadence, sends new work to Rust and states the commit rule the same way.

**Independent test**: quickstart step 1 finds nothing. The surviving files agree on the review cadence (FR-001), the target app (FR-002) and the commit rule (FR-003).

- [x] T002 [US1] Rewrite `.claude/skills/akhiq/SKILL.md`:
  - a short introduction: what akhiq is on top of stock spec-kit; the flow `/speckit-specify` → `/speckit-clarify` → `/akhiq.speckit-prepare` or plan/tasks/analyze → implement → `[G]` gates → `/akhiq.review`; the review cadence (FR-001); when delegation pays.
  - the Project profile, kept: Domains (no owner-agent column; Rust stays the lead's), Language writer (pointing to the skill), Checks with every row word for word, the two tool-trap notes, result vocabulary and trust rule, Constitution map, Not review targets (with the TBD corrected), Filling the profile (for new rows), Task markers `[P]`/`[V]`/`[G]`/`[USn]`.
  - corrected in passing: the Domains row for python lists P1–P5 (P5 was missing), docs drops "(if adopted)", and the rust row says new features land there.
  - dropped: the command catalogue, the workflow walkthrough, "When to use which", the per-feature path tables, Swarm Agents, Key Concepts, Repo Conventions and Best Practices.
- [x] T003 [US1] Rewrite `.claude/commands/akhiq.review.md` as one review of the branch:
  - Keep the arguments `[quick]` and the BLOCKER/ERROR/WARNING/INFO severities, with their CRITICAL/HIGH/MEDIUM/LOW mapping.
  - Scope: the merge-base diff plus uncommitted changes, and commit messages (X).
  - Cover the constitution map, spec traceability, and completeness and wiring (the two questions from ralph).
  - Run the profile checks.
  - Every finding needs a concrete failure, or it is INFO. Classify findings, never suppress them.
  - The optional fresh-context read is by `quality-advocate`.
  - Drop `ultrathink`, the generic checklists and the long templates.
- [x] T004 [US1] Rewrite `.claude/commands/akhiq.gate.md` to deterministic checks, with one constitution read where no proven check covers a domain:
  - Keep the arguments `[phase N | full]`, check selection from the profile, the result vocabulary, the verdict (PASSED / FAILED / INCOMPLETE) and the rule for the `[G]` tick.
  - Drop step 5a-c, the duplicated locale algorithm and the severity bureaucracy.
  - Keep one constitution read where no proven check covers a changed domain (today the Rust port, X1 UNPROVEN): those files are read against the Constitution map, and a violation fails the gate.
- [x] T005 [P] [US1] Rewrite `.claude/agents/quality-advocate.md` as the optional fresh-context, read-only reviewer of a finished branch. Remove the swarm framing. Use a concrete failure per finding, and classify findings rather than suppressing them.
- [x] T006 [P] [US1] Create `.claude/skills/rubban-catalogue/SKILL.md` from `.claude/agents/i18n-specialist.md`. It holds:
  - the XI-b composition rules;
  - parity across every locale folder;
  - the `language_writer` setting and how to use an external writer;
  - escalating, never guessing;
  - real Unicode in logical order.

  Its description triggers when catalogue strings in `i18n/` are added or changed.
- [x] T007 [US1] Delete `.claude/commands/akhiq.swarm.md`, `.claude/commands/akhiq.ralph.md`, `.claude/commands/akhiq.bearings.md`, `.claude/agents/python-engineer.md`, `.claude/agents/board-engineer.md`, `.claude/agents/docs-engineer.md` and `.claude/agents/i18n-specialist.md`.
- [x] T008 [US1] Rewrite `CLAUDE.md` as a short entry point (FR-016):
  - what Rubban is;
  - new work goes to `rust/` and Python gets fixes only (D-44);
  - what to read and when;
  - the commit rule (FR-003);
  - Principle X; Principle XI, pointing to the `rubban-catalogue` skill;
  - few tests;
  - spec-kit plus akhiq;
  - one pointer to the profile for check commands, plus the setup commands.
- [x] T009 [US1] Grep for references to the removed commands, agents and mode outside `specs/` and test docstrings (quickstart step 1), and fix each one. That includes `README.md`, `docs/` and `.pre-commit-config.yaml`.
- [x] G001 [G] Run quickstart steps 1 and 2.

## Phase 3: User Story 2, less process text (P2)

**Goal**: The dated patterns are gone from the files that load during work. Most of this is done by the rewrites in Phase 2. This phase handles what remains.

**Independent test**: quickstart steps 1 and 5. SC-002 and SC-003 are met.

- [x] T010 [P] [US2] Write `specs/020-lean-dev-setup/proposed-user-level.md`. It holds the proposed diff for the two shared orchestrators:
  - drop the per-task fast checks and the goal ceremony;
  - make `[V]` insertion sparing;
  - cut the output templates;
  - drop the reference to `/akhiq.bearings`;
  - add the boosters fixed in T011.

  It also lists the other user-level findings for the maintainer, with no private paths or names in the file.
- [x] T011 [US2] Apply the one safe fix to both shared user-level orchestrators: replace "You **MUST** consider the user input before proceeding (if not empty)." with "Take the user input into account if it isn't empty."
- [x] G002 [G] Run quickstart step 5 and confirm SC-002.

## Phase 4: User Story 3, the constitution reads as rules (P3)

**Goal**: Principles first, history in its own file, governance amended and awaiting approval.

**Independent test**: quickstart step 3, plus reading the diff by hand.

- [x] T012 [US3] Create `.specify/memory/constitution-history.md` with the Sync Impact Reports for v1.0.0 to v1.10.0, verbatim, in their current order. Add a one-line header saying what the file is.
- [x] T013 [US3] Amend `.specify/memory/constitution.md`:
  - remove the moved reports;
  - add a new Sync Impact Report for v1.11.0 (MINOR: governance changes where reports live; the Development Workflow commit sentence is aligned), marked as awaiting the maintainer's approval;
  - add a pointer to the history file;
  - amend the governance clause on reports;
  - align the commit sentence in Development Workflow with FR-003, keeping the release-automation exception;
  - set the version to 1.11.0 and the amendment date to 2026-12-14;
  - leave principles I-XII and the Platform Constraints byte-identical.
- [x] T014 [US3] Add D-49 to `docs/decisions.md`, under a 2026-12-14 heading, marked as awaiting approval. It records:
  - the lean development setup and its reasons;
  - what was removed and what was kept;
  - that the language writer moves from an agent to the `rubban-catalogue` skill (amends D-16);
  - the constitution amendment, v1.11.0.

  Add "(amended by D-49)" to the D-16 heading so its agent wording does not read as current.
- [x] G003 [G] Run quickstart step 3.

## Phase 5: Polish and review round

- [x] T015 Run the repository-wide checks and the existing Python test suite once (quickstart step 4): the secret scan, the private-data scan, locale parity and `uv run pytest`.
- [x] T016 Review round 1: one fresh-context review of the whole delta by Codex (read-only) and by a fresh agent. Ask each:
  - Do any two surviving instruction files disagree?
  - Does anything point at a removed file?
  - Was any check row, safety rule or principle lost?
  - Is anything private in the new files?
- [x] T017 Batch the fixes from round 1. Then run review round 2 on the delta of those fixes only.
- [x] T018 Recall check (SC-006): pick a merged branch whose review fixes landed in separate commits. Run the rewritten review's instructions over the explicit range from its merge base to the last commit before those fixes, and compare with what the fixes corrected. Record the range and the result in research.md.
- [x] G004 [G] Re-run quickstart steps 1 to 4 after all fixes.

## Dependencies

- T001 comes before T011.
- Phase 2 comes before T009 and G001.
- T002 comes before T008, because `CLAUDE.md` points to the profile's final shape.
- T012 comes before T013.
- Phases 2 to 4 come before Phase 5.
- Phases 3 and 4 do not depend on each other. T005 and T006 can run in parallel with T002 to T004.

## Implementation strategy

This is a single coordinated rewrite done in one session. Delegation does not pay here, because the files are small and they must agree with each other. The review is done once, over the whole delta, and then only the delta of the fixes is reviewed.
