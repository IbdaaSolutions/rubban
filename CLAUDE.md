# Rubban — contributor guide for Claude Code

Rubban (`rub`) launches and coordinates unmodified Claude Code sessions, one per
workspace member folder, plus a lead session and a live board.

**New features land in the Rust port, `rust/`.** The Python app (`src/rubban/`, `board/` served by it)
gets fixes only, until the conditions in decision D-44 are met.

## Read when

- Always: `.specify/memory/constitution.md`, the principles every change must keep.
- Before running checks, gating a phase or reviewing: the **Project profile** in
  `.claude/skills/akhiq/SKILL.md`. It holds the domains, the exact check commands, which checks are
  proven, and which principles apply to which files. Use those commands, not ones from memory.
- Before a design choice: `docs/decisions.md` (the newest entry on a subject wins).
- Before relying on a Claude Code or platform behaviour: `docs/research.md` and `specs/*/research.md`,
  labelled MEASURED / INFERRED / GUESSED.
- Before adding or changing a user-visible string: the `rubban-catalogue` skill.

## Rules for every change

- No `git commit` or `git push` unless the maintainer explicitly asks, and don't announce that work
  is ready to commit. Stage only if asked. When the maintainer asks for a commit message, give a paste-ready Conventional Commits one.
- Never put private information in the repo (Principle X): no names, home paths, emails, hostnames, IPs
  or private project names, in files or commit messages. Runtime data lives in Rubban's config and
  state folders.
- Every user-visible string comes from `i18n/` and lands in every locale in the same change
  (Principle XI).
- Keep tests few: one or two per behaviour that matters (security rules, data safety, the main path).
  Run them once when a task is done. A new check is proven against a known-bad probe kept in the
  tests, never by breaking real code.
- Feature work follows spec-kit (specify → clarify → plan → tasks → implement) on a `NNN-short-name`
  branch, with `/akhiq.gate` at each `[G]` and one `/akhiq.review` over the finished branch.

## Setup

```bash
uv sync                          # Python env (3.14+)
(cd board && npm install)
```
