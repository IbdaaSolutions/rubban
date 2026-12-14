# Implementation Plan: Lean development setup

**Branch**: `020-lean-dev-setup` | **Date**: 2026-12-14 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/020-lean-dev-setup/spec.md`

## Summary

This plan reworks the repository's Claude Code instruction files into a thin akhiq layer over stock spec-kit.

**What the layer keeps:**

- the Project profile, unchanged in substance;
- a deterministic gate;
- one review over the finished branch;
- one read-only reviewer agent;
- one language-writing skill.

**What goes:**

- the swarm and its domain roster;
- the start-of-session ritual;
- the refinement sweep;
- the `ultrathink` mode;
- the boosters;
- the generic checklists;
- the history tables.

The constitution's history moves to its own file through a governance amendment that awaits the maintainer's approval. `CLAUDE.md` becomes a short entry point that says new work lands in Rust. The design rationale is in [research.md](research.md).

## Technical Context

- **Language/Version**: Markdown instruction files for Claude Code. No product code changes.
- **Primary Dependencies**: Claude Code (skills, commands and subagent definitions) and stock GitHub spec-kit 1.5.1.dev0, which stays untouched.
- **Storage**: Files in the repository. The constitution history goes to `.specify/memory/constitution-history.md`.
- **Testing**: The repository-wide checks:
  - R1, the secret scan;
  - R4, the private-data scan;
  - R2, locale parity.

  The existing suites run unchanged, as evidence that nothing depends on the removed files. A grep checks for dangling references, and one fresh-context review checks for contradictions.
- **Target Platform**: Claude Code sessions in this repository on macOS and Linux.
- **Project Type**: Development tooling and documentation.
- **Performance Goals**: Fewer instruction tokens per session and per review run. The size target is in spec SC-002.
- **Constraints**:
  - Do not edit stock spec-kit files.
  - Keep principles I-XII and the Platform Constraints byte-identical.
  - Keep `/akhiq.gate` and `/akhiq.review`, with their names and arguments, because the shared orchestrators call them.
  - Commit nothing.
- **Scale/Scope**: About 15 files in the repository and 2 user-level files. For the user-level files, only the one-line booster fix is applied; everything else is a proposed diff.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Principle | Applies? | Result |
|---|---|---|
| I Official CLI only | No product code | Pass. Nothing touches launch or credentials. |
| II Members not Rubban's to change | No | Pass |
| III One member, one context | No | Pass |
| IV The user's permissions stand | Indirectly | Pass. The never-commit rule and the approval rules are kept. No permission setting or hook changes without the maintainer. |
| V Truthful state | Indirectly | Pass. The check result vocabulary and the trust rule are kept word for word. X1 stays UNPROVEN. |
| VI Real sessions only | No | Pass |
| VII Documented interfaces first | Yes (claims about Claude Code behaviour) | Pass. Claims about skills, commands and agents are limited to what the repository already relies on. Research labels the article's figures as Anthropic's own illustrative measurements. |
| VIII Private by default | No | Pass |
| IX Generic tool, specific config | No | Pass |
| X Public-safe repository | Yes | Pass, provided `research.md` carries only project-level findings, with no home paths, private project names or user-level details. R1 and R4 run over the new folder. |
| XI Multilingual and RTL | No strings change | Pass. Locale parity runs unchanged. The XI-b rules move intact into a skill. |
| XII A board for every screen | No | Pass |
| Governance (amendments) | Yes | The amendment follows the procedure: a version bump, a Sync Impact Report and the date. It is marked as awaiting the maintainer's approval. It is not ratified by this branch alone. |

There are no violations. The post-design check below repeats this result.

## Project Structure

### Documentation (this feature)

```text
specs/020-lean-dev-setup/
├── spec.md
├── plan.md               # this file
├── research.md           # decisions, audit findings (project-level), outside views
├── quickstart.md         # how to verify the rework
├── proposed-user-level.md  # proposed diff for the shared user-level orchestrators (no private paths)
├── checklists/requirements.md
└── tasks.md              # from /speckit-tasks
```

There is no `data-model.md` and no `contracts/`. This is configuration only, and the one interface that must stay stable is listed under Constraints: the names and arguments of `/akhiq.gate` and `/akhiq.review` and the review's severity mapping.

### Source (repository root): target shape

```text
CLAUDE.md                                  # rewrite: ~35 lines, entry point
.claude/skills/akhiq/SKILL.md              # rewrite: intro + Project profile (~190 lines, was 349)
.claude/skills/rubban-catalogue/SKILL.md   # new: XI-b composition rules + language_writer (from i18n-specialist)
.claude/commands/akhiq.gate.md             # rewrite: deterministic checks (~60 lines, was 199)
.claude/commands/akhiq.review.md           # rewrite: one branch review (~90 lines, was 386)
.claude/commands/akhiq.bearings.md         # delete
.claude/commands/akhiq.ralph.md            # delete (two questions move to review)
.claude/commands/akhiq.swarm.md            # delete
.claude/agents/quality-advocate.md         # rewrite: optional fresh-context reviewer
.claude/agents/{python,board,docs}-engineer.md, i18n-specialist.md   # delete
.specify/memory/constitution.md            # amend: history out, governance clause, commit sentence, v1.11.0
.specify/memory/constitution-history.md    # new: the earlier Sync Impact Reports, verbatim
docs/decisions.md                          # new D-49 (pending approval), amends D-16
```

User-level (outside the repository): the shared orchestrators get the booster line only, after a backup. The rest is in `proposed-user-level.md`.

**Structure Decision**:

- The Project profile stays inside the akhiq skill. The constitution (lines 494-498) and `CLAUDE.md` point there, and moving it would change three references for no gain.
- The language skill gets its own name, `rubban-catalogue`, so that it triggers on catalogue work alone and not on every akhiq use.

## Phase 1 re-check

The design adds no product code, keeps every check row and status, and keeps principles I-XII untouched. The Constitution Check still passes.

## Complexity Tracking

None.
