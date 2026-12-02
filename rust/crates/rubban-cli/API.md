# rubban-cli API

Binaries only; no library. Port of `src/rubban/cli/*`, `hookfwd.py`, `statusfwd.py`.

## Binaries
- `rub` (feature `full`, the default): the clap tree in `src/tree.rs`, generated once from the
  typer app so command names, options, defaults and help keys match. Exit codes = contracts/cli.md
  (`common::Exit`); usage errors 2 as click.
  - hidden `rub rubban.service [--workspace NAME]` = Python `python -m rubban.service`: calls
    `rubban_service::runner::main_entry()`. `main` sets
    `autostart::set_service_command([current_exe, "rubban.service"])`, so the login job and
    `runner::start_detached` run this same binary.
- `rub-hook` (hookfwd.py): std + serde_json + libc only. Same argv
  (`--ws --member --socket --spool [--token=] [--launch=]`), same allow-list, same JSON line
  (byte-identical to Python apart from `received_at`/`eid`), same spool rules; never prints,
  always exits 0 (a panic hook `_exit(0)`s, since release builds abort on panic).
- `rub-hook statusfwd …` = `rub-status …` (either form works for the status line).
- `rub-status` (statusfwd.py): the status-line wrapper; same argv (`--socket --token= --launch=
  [--owner-command=]`), owner command via `/bin/sh -c` in its own process group, SIGTERM
  forwarded, telemetry envelope ASCII-escaped as Python's `json.dumps`.

`cargo build -p rubban-cli --no-default-features --bins` builds the two forwarders without
rubban-launch/rubban-service.

## For other crates
- Launch writes `<dir of current_exe>/rub-hook` and `rub-status` into settings
  (`rubban_launch::settings::hook_program/status_program`).
- The service's ingest ports `statusfwd.clean/session_id/KIND` and `hookfwd.REPLY_MAX/COMMAND_MAX/LEAD`
  itself (cli depends on service, not the reverse).
