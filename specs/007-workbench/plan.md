# Implementation Plan: Workbench panes

**Branch**: `006-session-actions` (shared) | **Date**: 2026-10-21 | **Spec**: [spec.md](./spec.md)

## Summary

Five owner-enabled tools (Ask Rubban deferred), off by default and per project (W1):

- **Files** with versions and **notes** sent as one guarded message (W2, W3);
- **PRs & CI** through the owner's own `gh`, behind a fixed read-only argv allow-list (W4);
- **Memory**, read-only and allow-listed (W5);
- a **Partner** shell, a separate tmux window behind the terminal's sign-in (W6);
- Ask Rubban and Browser preview are deferred (W9.11, W8).

Browser preview is deferred (W8). Schema v15.

## Technical Context

**Language/Version**: Python ≥ 3.14; TypeScript 6.0.3 / React 19.3.1. **Dependencies**: none
new; `gh` is the owner's own optional tool, gh 2.102.0 measured.
**Storage**: v15 (data-model.md). **Testing**:

- pytest: unit and contract in the existing area files; a safety test for gh argv, no member
  writes, tools-off 404s (SC-002) and memory never reading credentials;
- vitest: the pin layer and grouping;
- Playwright: K1–K8.

**Constraints**: nothing is written under a member; no tool input or output is shown; `gh` is
read-only.

## Constitution Check

| Principle | Status | How |
|-----------|--------|-----|
| I | PASS | Memory never opens credential files (tested). Ask Rubban (deferred) would be the unmodified CLI |
| II | PASS | Everything is read-only. Notes and versions live in Rubban state. The partner shell is the owner's own typing |
| III | PASS | The tools are scoped per member. Ask Rubban (deferred) would run in a Rubban-owned folder with no member folders |
| IV | PASS | Notes are sent only by a press, through the guarded compose. Nothing types into the partner shell. Ask Rubban (deferred) would be in plan mode |
| V | PASS | Versions are shown as present or missing, never a stale copy. PR data carries its age |
| VI | PASS | No transcripts. (Deferred Ask Rubban would use the conversation exception for helper replies) |
| VII | PASS | Documented CLI flags. The memory path was MEASURED |
| VIII | PASS | All routes signed in. `gh` talks to GitHub, which already hosts the repo, as the owner's own tool (clarify). Browser preview deferred. The partner shell sits behind `[terminal] enabled` |
| IX, X | PASS | Demo data invented |
| XI | PASS | Strings in every locale. Names and paths are LTR islands. Note text is kept as typed |
| XII | PASS | Sheets on phones, 44px pins and controls, axe AA |
