# Rubban in Rust (preview)

A full port of the Python service, CLI, hook forwarders and desktop app of
Rubban, in this folder of the same repository. The React board (`board/`), the i18n catalogue
(`i18n/`) and the session templates (`src/rubban/launch/`) are not copied here: both
implementations read them from the repository root. The Rust service serves the same board build on the same HTTP/WebSocket contract.
Config (TOML), state (SQLite schema v26), pid/lock/address files and the hook socket protocol
are shared, so either implementation can open the other's install and see its running service.

## Layout

| Crate | Replaces | Lines |
|-------|----------|------:|
| `rubban-core` | paths, config, i18n messages, store (SQLite), discovery, autostart, tmux/lock | 16.0k |
| `rubban-launch` | launch/* (conversation, lead, partner, settings, argv) | 3.8k |
| `rubban-service` | service/* (axum: 143 routes, live WS, ingest socket, termbridge, composer) | 19.4k |
| `rubban-cli` | `rub` (clap), `rub-hook`, `rub-status` | 8.1k |
| `rubban-desktop` | desktop/* (tao + wry + tray-icon + muda instead of pywebview + pystray + pyobjc) | 1.6k |

## Build and run

```bash
cd rust
scripts/build-board.sh                      # the board, into ../src/rubban/service/static
cargo build --release && cargo test --workspace
# The board build is found via RUBBAN_STATIC_DIR, else a `static` folder beside the executable.
# Only debug builds also look in the source tree, so for a release build run from the checkout:
# export RUBBAN_STATIC_DIR=$PWD/../src/rubban/service/static
target/release/rub serve --detach        # or: rub up, rub down --board, rub server restart …
target/release/rubban-desktop            # the app window + menu-bar icon
target/release/rubban-desktop --remote https://board.example   # only the window, on another computer's board
scripts/make-app.sh                      # target/dist/Rubban Rust.app (ad hoc signed; releases re-sign it, ../scripts/macos-sign.sh), with rub and the board inside
```

The board, catalogue and templates are the ones in this checkout, so a change to any of them
reaches both implementations in the same commit.

To try it without touching a real install, point `RUBBAN_CONFIG_DIR`, `RUBBAN_STATE_DIR`,
`RUBBAN_RUNTIME_DIR` at empty private folders and set `RUBBAN_TMUX_SOCKET` to a private name.

To run it on an existing install while keeping the configured port for the Python service, set
`RUBBAN_PORT` (1024 or above): the Rust service listens there and `rubban.toml` is not changed.
Only one service can run on an install at a time.

## Beyond the Python service

- Terminal panes' own shells: `POST /api/v1/projects/{project}/shells` (`{"member": name | null}`,
  null being the lead's folder) starts one more shell of the owner's, and `DELETE
  …/shells/{card}` ends it. Same switches as the partner shell (owner, the project's partner tool,
  the web terminal), same launch kind, at most 12 per project. The Python service answers 404
  and its reconcile ends a lead-folder shell it finds.

## Measured differences (2026-11-13, Apple silicon Mac, release build)

| | Python | Rust |
|---|---:|---:|
| `rub --version` startup | 273 ms | 4 ms |
| `rub workspace list` | 248 ms | 4.5 ms |
| `rub-hook` per hook event | 34.5 ms | 2.2 ms |
| Service throughput (20 clients, mixed GETs) | 275 req/s | 1,690 req/s |
| Service latency p50 / p99 | 56 / 257 ms | 3 / 56 ms |
| Service memory idle / under load | 79 / 143 MB | 32 / 107 MB (flat over 13k requests) |
| Binaries | Python 3.14 + venv | `rub` 11.5 MB, `rub-hook` 0.5 MB, desktop 4.2 MB |

API parity: 45 board calls run against both services side by side on fresh sandboxes give the
same status codes and JSON bodies; the only differences are ports, random ids and sandbox paths.
The generated workspace TOML and the Claude settings file (hooks) match byte for byte. About 50
CLI commands give identical stdout/stderr/exit codes.

End to end on the Rust stack (real Claude Code 2.1.323 on a private tmux server): the board
signs in, starts a project, flags the lead's waiting screen, sends a message through the
composer, shows the lead's reply from the Stop hook (via `rub-hook` → ingest → live WebSocket),
proposes a title, renders the web terminal and passes typed input through it, posts to the room,
survives `rub server restart`, and stops cleanly with `rub down --all`.

## Desktop stability: what changed

- One event loop owns the window, tray and menus; worker threads only post events to it. The
  Python app drove AppKit from pystray and pywebview threads, patched their internals, and could
  race.
- Confirmations are window sheets, so the loop never blocks on a modal.
- Native Edit menu plus the right-click Copy fix from `desktop-copy-menu` (6387138).
- SIGTERM/SIGINT quit cleanly; ⌘W hides, ⌘Q quits, reopen shows; single instance hands "show"
  to the running copy.
- Its own fixed WebKit data store, so sign-in no longer depends on the executable's name.

## Bugs found and fixed during integration

- **Deadlock (service froze on a failed sign-in).** Rust keeps a lock taken in a `match` /
  `if let` condition alive for the whole block, so a nested `board.db()` waited on itself. The
  connection now sits behind a re-entrant mutex, which matches Python's single shared connection
  on one thread.
- **Service ignored SIGTERM once wedged.** A watchdog (10 s, or a second signal) now ends it
  after tidying its pid, address and socket files and its console sessions; a reset that is
  deleting is given longer. Callers wait 15 s for the exit, so a slow stop is not misreported.
- **Panics.** Release builds unwind instead of aborting: a failed request answers 500 and the
  service carries on (locks are poison-tolerant); a panic in one of its own loops ends the
  process. Desktop actions catch a panic, log it and stay up.
- **JSON key order.** serde_json sorted object keys; `preserve_order` restores Python's
  insertion order, and the three places Python writes `sort_keys=True` now sort explicitly.
- **Review round (2026-11-13), read against the Python source.** Path containment now resolves
  like `Path.resolve()` (`..` after a missing step, dangling links); typing and launching
  actions finish even when the request goes away; the nested settings read lock and the
  database lock held through password hashing are gone; every WebSocket has a keepalive, a
  size cap and a bounded close; the hook socket and live feeds are bounded; subprocess
  timeouts cover their output; `rub brief edit --from -` no longer saves an empty brief on
  unreadable input.

## Known gaps / not verified

- Packaging: `scripts/make-app.sh` assembles an ad-hoc signed `.app`. The repository's release
  workflow builds it, signs it with a Developer ID, has it notarised (`../scripts/macos-sign.sh`,
  D-45) and attaches it. In the app, "Connect to another computer…" (app menu)
  asks for a board address and remembers it; "Use this computer's server" goes back.
- Desktop checked by running it and watching its connections, not visually: right-click menu,
  ⌘W/Dock reopen, tray clicks and sign-in persistence still need a person. Linux desktop was not
  compiled. Sign-in does not carry over from the Python app (different cookie store).
- Not exercised live: member sessions and ticket starts with several agents, partner shells,
  the rub console (also no readline/Tab completion), attachments, answering permission prompts
  from the board, `gh` PR lists, Linux in general.
- `rub --help` screens are plain clap text, not Rich boxes.
- Small edge cases: Unicode casefold is approximated by lowercase (ß); ticket writes answer
  503 `resetting` during a reset (Python's ticket routes did not).
- The fixes of the review round are compiled and unit-tested, not exercised live.
- The generated hook command points at the `rub-hook` binary instead of `python -m
  rubban.hookfwd` (by design; same arguments).
- No clippy/rustfmt pass (not installed in this toolchain).

See `PORTING.md` for the porting rules and each crate's `API.md` for its public surface.
