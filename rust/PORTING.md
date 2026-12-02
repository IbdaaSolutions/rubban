# Rubban → Rust port: the rules the port was made under

> A record, kept for the reasoning in it. These were the rules while several agents ported the
> Python app at once, in November 2026. They are not the rules for new work: since D-44
> ([docs/decisions.md](../docs/decisions.md)) new features are written here first and may change
> the board and `i18n/`. Where this page and the code differ, the code is right.

The Python package `src/rubban/` and the board contract `board/src/api.ts` are the spec. The Rust
port must be a drop-in replacement: same on-disk formats and the same HTTP/WebSocket contract, so
the unchanged React board (`board/`) and an existing Rubban install's config and state work with
either implementation.

## Toolchain

```bash
cd rust && cargo build -p <crate> && cargo test -p <crate>
```

No clippy/rustfmt are installed. Keep the build warning-free. Add a dependency only through the
workspace `[workspace.dependencies]` table in `rust/Cargo.toml` (append; do not reorder).

## Layout

| Crate | Holds |
|-------|-------|
| `rubban-core` | paths, hostos, messages (i18n), config/*, store/* (SQLite), discovery/*, versioncheck, autostart, `state` (service/state.py), launch::{lock, resumable, tmux} |
| `rubban-launch` | launch/* higher level: argv, settings, project, lead, partner, conversation, agents_probe |
| `rubban-service` | service/* : axum app on the same routes, ingest socket, live WebSocket, termbridge, auth, composer, … |
| `rubban-cli` | `rub` (clap, cli/*), `rub-hook` (hookfwd.py), statusfwd.py |
| `rubban-desktop` | desktop/* with tao + wry + tray-icon + muda (replaces pystray + pywebview) |

## Fidelity rules

- Port behaviour faithfully, function by function; keep Python names in snake_case so a reader can
  map them. Keep the Python docstrings' intent as short `///` comments (not copied wholesale).
- Same file locations (platformdirs semantics), same file/dir modes (0700/0600), same TOML keys,
  same SQLite schema (copy the migration SQL verbatim), same JSON field names and error codes, same
  Unix-socket line protocol, same i18n keys. Messages come from the repo's `i18n/` catalogue
  (embed with `include_str!` from the repo root or honour `RUBBAN_I18N_DIR`) — never hard-code
  user-visible English (Constitution XI).
- Constitution (`.specify/memory/constitution.md`) applies unchanged: never read Claude
  credentials, never press keys Rubban is not allowed to press, never store conversation text
  beyond the listed exceptions, keep private data out of the repo.
- Blocking I/O (sqlite, tmux subprocesses) is fine in core; the service wraps it in
  `spawn_blocking` where it matters.
- Errors: `thiserror` enums where callers branch on the kind (Python exception classes with
  `.code`), `anyhow` elsewhere.
- Tests: few — one or two per behaviour that matters (security rules, data safety, main path), as
  `#[cfg(test)]` modules. Do not port the whole Python test suite.
- If a Python function is genuinely dead or test-only, skip it and list it in your report.
- Do not edit Python, the board, i18n or anything outside `rust/` (except reading). Never commit.

## Handoff

Each crate keeps an `API.md` at its root: a terse list of the public modules, types and functions
other crates use, updated when you finish. Downstream porters read it instead of the whole source.

## Service crate split (three porters work in `rubban-service` at once)

`lib.rs` already declares every module; each stub file names its owner. Edit only your files.

| Owner | Python | Rust files |
|-------|--------|------------|
| service-core | app.py lines 1–739, 1780–1894 (room), 2111–2280 (readiness, danger), 4004–end (room delete, users, live WS, console WS, static catch-all); access, auth/, authz, proxyheaders, setup, server_routes, runner, ingest, live, summary, reconcile, remote, readiness, credentials, `__main__` | app.rs (+ the module of the same name for the others) |
| service-conversation | app.py 740–1619 and 3232–4003; composer, attachments, plans, files, workbench_files, terminal, termbridge, console | routes_conversation.rs + its modules |
| service-projects | app.py 1620–1779, 1895–2110, 2281–3231; ticket_routes, manage, usage, memory, prs, prompts | routes_projects.rs, ticket_routes.rs + its modules |

Contract owned by **service-core**, written FIRST (before anything else) in `app.rs`:
`Board` (the Python dataclass; the SQLite connection behind a `std::sync::Mutex`, mutable config
behind `RwLock`), `AppState = Arc<Board>`, `ApiError`/`error(status, code, params)` producing the
same JSON body FastAPI returns, the request helpers (`json_object`, `capped_json`, session lookup,
`guard` = sign-in + CSRF + authorize exactly once), and `create_app(board) -> Router` which merges
`routes_conversation::routes()`, `routes_projects::routes()` and `ticket_routes::routes()` (each
`pub fn routes() -> Router<AppState>`). Live-broadcast helpers (`live::broadcast`,
`push_conversation`, …) are service-core's too. Others: port your non-route modules first (they
need only core/launch), then wire routes once the contract exists; read `app.rs` for it. If the
crate fails to build only in another porter's file, wait a little and retry — never edit it.
