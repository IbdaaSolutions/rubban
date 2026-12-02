# Rubban — contributor guide for Claude Code

Rubban (`rub`) launches and coordinates unmodified Claude Code sessions, one per
workspace member folder, plus a lead session and a live board.

## Read first

- `.specify/memory/constitution.md` — non-negotiable principles. Violations block work.
- `docs/decisions.md` — decisions made with the maintainer (stack, config, auth, network).
- `docs/research.md` and `specs/*/research.md` — platform facts, labelled MEASURED / INFERRED / GUESSED.
- `.claude/skills/akhiq/SKILL.md` → **Project profile** — domains, paths and the exact
  check commands. Gates and reviews use that table, never commands written down elsewhere.

## Rules

- Never `git commit` or `git push`. Stage if asked; finish with "ready to commit".
- Never put private information in the repo (Constitution X). Runtime data lives in
  Rubban's config/state folders, never here.
- Every user-visible board string comes from `i18n/` and is added to every locale in the
  same change (Constitution XI).
- Keep tests few: one or two per behaviour that matters (security rules, data safety, the main
  path), not a case per refusal or per input. Run them once when a task is done. Do not break
  code on purpose to prove a test can fail.
- Feature work follows spec-kit: specify → clarify → plan → tasks → implement.

## Quick commands

```bash
uv sync                                   # Python env (3.14+)
uv run pytest                             # tests, in parallel (-n0: one process; host tests: -m host)
uv run ruff check . && uv run pyright     # lint + types
(cd board && npm install && npx tsc -b && npx eslint . && npm run build)
(cd rust && scripts/build-board.sh && cargo test --workspace --locked)   # the Rust port (D-44)
uv run python scripts/check_i18n_parity.py
uv run python scripts/check_private_data.py
gitleaks dir . --no-banner --redact --config .gitleaks.toml
```
