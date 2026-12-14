# Research: Lean development setup

## Sources

- **Anthropic, "Unhobbling agent harnesses", claude.dev blog, 2026-12-08** (Lance Martin). The article's argument:
  - Structure written for earlier models (verification rituals, a reviewer at every step, reasoning scaffolds, fixed processes, narrow tools, fixed sub-agent roles with forced delegation, undersized budgets, no sense of time, and emphasis boosters) now adds cost without adding quality.
  - What to keep: required approvals, hard limits as backstops, narrow tools that enforce a boundary, and safety checks.
  - Its figures come from an internal toy benchmark into which the authors planted each pattern. The article calls them illustrative. Commentators add that each figure measures what a pattern adds to a clean harness, so removing a pattern may save less than the figure suggests.
- **A prompt audit** of the repository's Claude Code instruction files, using the Claude API skill's `prompt-audit` guide and targeting Claude Opus 5.5. Its project-level findings are listed below.
- **Two independent reads of the same material**, one by Codex and one by Claude Fable 5.2, each given the same brief and run read-only. They agreed on almost every point. Where they differed, the decision below says which way this feature goes and why.

## Project-level audit findings

| # | Where | Pattern | Disposition |
|---|---|---|---|
| A1 | `akhiq/SKILL.md` "Boundary Reviews" | It says the boundary orchestrator reviews at every boundary, but the orchestrator itself reviews once at the end. | Rewritten to the single cadence (FR-001) |
| A2 | `akhiq/SKILL.md` "When to use which" | Says ralph should run in "multiple passes", while ralph calls itself "one sweep". | Removed, along with ralph (FR-006) |
| A3 | `akhiq.swarm.md` | Requires a quality-advocate review at every phase gate. | Removed with the swarm. One review over the finished branch remains (FR-001, FR-010) |
| A4 | `akhiq.swarm.md` keyword routing, `python-engineer.md` | Sends new service and launch work to Python, against D-44. | Removed. `CLAUDE.md` states where new work lands (FR-002) |
| A5 | the swarm and the four domain agents | A fixed roster of sub-agents with forced delegation. | Removed. Delegation is the model's call (FR-005) |
| A6 | `akhiq.review.md` `ultrathink` | Prose that steers thinking depth. On Opus 5.5 thinking is always on, and effort sets its depth. | Removed. The concrete-failure test is kept (FR-006, FR-009) |
| A7 | five commands | "You **MUST** consider the user input" | Rewritten in plain words (FR-007) |
| A8 | `akhiq.bearings.md`, "Best Practices" | A start-of-every-session ritual. | Removed (FR-006) |
| A9 | `akhiq.review.md` Phase 3, `akhiq.gate.md` step 5a-c | Generic programming checklists. | Removed. The project-specific checks stay in the constitution map (FR-007) |
| A10 | `akhiq/SKILL.md` | "Files added by 002/009/016" tables and the "(path TBD)" stale fact. | Removed and corrected (FR-007, FR-008) |
| A11 | `.specify/memory/constitution.md` | The first 145 lines are amendment history, read by every session first. | Moved by amendment (FR-014) |

The audit found nothing to change in Rubban's own session templates (`src/rubban/launch/*_template.md`). They are short, carry no boosters, and almost every "never" in them is a Principle II or Principle IV boundary. The reads flagged three items, recorded as follow-ups (FR-019):

- a hardcoded language name in `lead_template.md`;
- mandatory fan-out in `lead_plan_template.md`;
- the parsed three-reply title protocol.

## Decisions

### D1: akhiq becomes a thin layer: profile, gate, review

- **Decision**:
  - Keep the akhiq skill as the Project profile, with a short introduction.
  - Keep `/akhiq.gate` for deterministic checks (plus a constitution read of any domain no proven check covers, today Rust) and `/akhiq.review` for one review of the branch.
  - Delete `/akhiq.bearings`, `/akhiq.ralph` and `/akhiq.swarm`.
- **Rationale**:
  - Both outside reads independently proposed this shape.
  - The gate is the only point that runs the X and XI checks before work is handed over, because pre-commit never fires while sessions do not commit.
  - The review is called by the shared orchestrator, which stops without it.
- **Alternatives considered**:
  - Drop akhiq and rely on stock spec-kit alone. This would lose the profile and the trust rule, which are project knowledge, and it would break the orchestrator.
  - Keep ralph as a review mode. Its two useful questions (anything unfinished, and anything new left unreachable) fit inside the review.

### D2: Keep the Checks table and the trust rule as they are

- **Decision**: Every row of the Checks table, its command, its known-bad proof and its status stay word for word. X1 stays UNPROVEN.
- **Rationale**:
  - The table is the one thing a model cannot guess.
  - "A check that cannot fail is worse than none" is a truthfulness rule from the constitution, not a model ritual.
  - One outside read suggested collapsing the status column, but its premise was wrong: it took P5 for unproven, and P5 is PROVEN.
- **Alternatives considered**: A single exception flag. Rejected because the constitution (lines 494-498) points to the per-check record.

### D3: One read-only reviewer, optional, at the end

- **Decision**:
  - `quality-advocate` stays as the only subagent: read-only, with a fresh context, used once over a finished branch when a fresh read is wanted.
  - The review keeps "classify, never suppress" and requires a concrete failure for every finding above INFO.
- **Rationale**:
  - The article keeps one separate grader and removes reviews at every step.
  - The "do not filter" rule guards against a known failure mode: review filters that drop real findings.
  - Requiring a concrete failure keeps the noise down.
- **Alternatives considered**:
  - Delete the agent. That would lose the fresh-context read, which is the only reason to delegate review.
  - Keep a review per phase. This is the article's redundant-review pattern.

### D4: The language rules become a skill

- **Decision**:
  - The XI-b composition rules and the `language_writer` setting move from the `i18n-specialist` agent to a project skill, `rubban-catalogue`.
  - The skill triggers when catalogue strings are added or changed.
  - D-16's writer setting keeps working, and a new decision records the amendment.
- **Rationale**:
  - Composing in each language is real specialist context.
  - A skill brings that context into whichever session is doing the work.
  - An agent costs a hand-off and a lossy summary.
- **Alternatives considered**: Keep the agent. This is the article's case of "a single agent with skills beat specialists".

### D5: The constitution's history moves out by amendment

- **Decision**:
  - All eleven earlier Sync Impact Reports (v1.0.0 to v1.10.0) move, verbatim, to `.specify/memory/constitution-history.md`.
  - The constitution keeps only the new v1.11.0 report and a pointer to the history file.
  - The governance clause on where reports go is amended.
  - The Development Workflow's commit sentence is aligned with FR-003.
  - The version goes from 1.10.0 to 1.11.0. It is MINOR because a governance procedure changes.
  - Principles I-XII and the Platform Constraints stay byte-identical.
  - The amendment awaits the maintainer's approval.
- **Rationale**:
  - The history makes up 28% of a file that every session reads first.
  - The rules themselves are product requirements, not prompt emphasis.
  - Both reads say keep them and keep their MUSTs.
- **Alternatives considered**:
  - Drop the "(NON-NEGOTIABLE)" and "(BLOCKING)" heading tags. Codex and Fable both call them cosmetic, but removing them would touch principle text. Left for the maintainer.

### D6: Commit wording

- **Decision**:
  - Sessions never commit or push without the maintainer's explicit instruction.
  - They do not announce "ready to commit".
  - When asked, they give a paste-ready Conventional Commits message.
  - This one wording appears in `CLAUDE.md` and the constitution. The akhiq files no longer repeat it.
- **Rationale**: The maintainer's most recent stated preference replaces the older "finish with 'ready to commit'". Stating it in two places, not six, removes the chance of drift.

### D7: Shared user-level orchestrators

- **Decision**: In the shared orchestrators, apply only the booster-line fix, after a backup. Everything else goes to `proposed-user-level.md` as a proposed diff:
  - the per-task fast checks;
  - the goal ceremony;
  - the insertion of `[V]` markers;
  - the output templates.
- **Rationale**: Another product's repository uses the same orchestrators and an older akhiq layer, so they must keep working there.

### D8: Out of scope

The following are recorded in the spec (FR-019) and left unchanged:

- the session templates;
- the product ideas: showing sessions time and usage, and a problem-report channel;
- the missing Rust safety gate (X1 UNPROVEN, D-44);
- a settings hook that refuses `git commit` and `git push`, which needs the maintainer's authorisation;
- user-level configuration outside Rubban (an image skill that loads in every project, dangling skill links, duplicate skills), reported to the maintainer.

## Measurement

There is no runnable eval for instruction files. The feature uses four measures:

- **Consistency**: one fresh-context review, asked only whether any two surviving files disagree.
- **No dependents**: a search showed that no code, test, CI step or hook reads the removed files. The only references are test docstrings that cite past review IDs and historical specs.
- **Recall**: the rewritten review is run once over an already-merged branch, to see whether it re-finds what that branch's review found (SC-006).
- **Cost**: the maintainer compares the next feature's token use and the defects found by hand with a comparable earlier branch. That is a follow-up, not part of this branch.

## Recall result (SC-006, 2026-12-14)

- **Range**: the 002 branch from its base (`c944964`) to the commit before its final review-fix commit (`6eed2bb^`), limited to `src/rubban/cli/{member,space,session}.py` (about 500 changed lines).
- **What the old review fixed there** (from `6eed2bb`):
  - G1: `member add/edit/rm/rescan` saved outside the config lock on a stale read, so a revoked copy opt-in could come back (II);
  - G2: rescan saved a stale workspace after a long discovery;
  - G3: `member add` checked for a taken path on a stale read;
  - G4: `rub status` claimed the current Remote Control state, which only the service can see (V).
- **The rewritten review, general agent**: no BLOCKER or ERROR; 4 WARNINGs and 3 INFOs, all plausible, none of G1 to G4. **0 of 4.**
- **The rewritten review, `quality-advocate` (Fable)**: 1 ERROR and 5 WARNINGs that look real and differ from the old review's. It found G1, but only under "not covered", because the unsafe saves sat in lines the diff did not change. G2 to G4 were not found. **1 of 4, partly.**
- **Reading**:
  - n=1, on a narrow slice. The old review saw the whole branch over several rounds.
  - The defects missed were mostly in unchanged code that shared an invariant with changed code.
  - The review now says to read past the diff where an invariant is shared.
  - Neither run supports trusting a single lean review on a safety-relevant branch. Until a further measurement says otherwise, use the `quality-advocate` read at the end of any branch that touches launch, config writes or state.
