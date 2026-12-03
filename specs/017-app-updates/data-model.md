# Data model: App updates

Everything lives in Rubban's own config and state folders, never in the repository (Constitution X).

## Update settings: `<config>/updates.toml`

| Key | Values | Default | Notes |
|---|---|---|---|
| `check` | `true` / `false` | absent | Absent means the user hasn't been asked. The app treats it as `false` and asks once (FR-020). |
| `when_found` | `"notify"` / `"download"` / `"install_next_start"` | `"notify"` | |
| `channel` | `"stable"` / `"prerelease"` | `"stable"` | |
| `skipped` | a version such as `"0.1.6"`, or absent | absent | Only this exact version is skipped (spec US2-4). |

Its own file, not a table in `rubban.toml`: `rubban.toml` refuses keys it doesn't know
(`extra_forbidden`), so an older app after a rollback or a downgrade would stop reading its config.
No older version reads `updates.toml`. Validation: an unknown value is a config error with code
`invalid_value`; an unreadable file counts as checks off and is shown on the board; unknown keys are
ignored. Written owner-only and atomically under an `flock` beside the file, by the service (board)
and by the desktop app (first-start answer, the menu's Skip).

## Update state: `<state>/updates.json`

Written only by the desktop app, atomically (temp file + rename). Read by the service for the board.

| Field | Type | Meaning |
|---|---|---|
| `checked_at` | ISO-8601 or null | When the last check finished. |
| `result` | `"up_to_date"` / `"available"` / `"failed"` / `"off"` | |
| `failure` | `"network"` / `"timeout"` / `"limited"` / `"bad_answer"` / null | A code, shown through i18n. Never raw response text. |
| `installed` | version | The version of this app. |
| `offered` | object or null | `{version, prerelease, notes_url, file_name, file_url, file_size, digest, sums_url}` (the file fields are null for `python-clone`). Set only when the release passes FR-005. `notes_url` must start with `https://github.com/IbdaaSolutions/rubban/releases/`. |
| `pending` | object or null | `{version, path, verified, signed_by_team}`. A downloaded and checked file waiting to install. |
| `install` | object or null | `{state, reason, version}`. `state` is `downloading` or `installing` while the desktop app works, then `failed` or `rolled_back` from the last attempt. `reason` is one of `nothing_to_install`, `cannot_install`, `checks_off`, `no_file`, `download`, `not_verified`, `unpack`, `bad_app`, `bad_signature`, `not_saved`, `restore`. A version that failed or rolled back is not downloaded or installed again on its own, only on Install; the one exception is a download the network cut (`download`), tried again at the next check. A quit or turning checks off mid-download records nothing. |
| `app_pid` | int or null | The desktop app's pid, written at start and cleared when it quits. The service reports `managed` while that process is alive (signal 0). It never touches the app's lock. |
| `app` | `"rust-macos"` / `"python-macos"` / `"python-deb"` / `"python-clone"` | Which next step the board shows (U9). |
| `can_install` | bool | True only for the Rust Mac app when its folder is writable (FR-013). |

Release notes were not stored in 017. Since 018 the offer keeps the release's notes (`notes`, at
most 32 KB, `notes_cut` when shortened), and `install` carries `step`, `done` and `total` while the
desktop app works: see [018's plan](../018-update-progress-notes/plan.md).

## Request: `<state>/updates-request`

One word, written by the service, then read and deleted by the desktop app on its next poll:
`check` or `install`. A newer request replaces an older one. A missing desktop app leaves the file in
place, and the board says the desktop app isn't running.

## Install marker: `<state>/updates/installing.json`

`{from, to, old_pid, started: bool}`. Exists only while a replacement is in progress (research U6).
At start the app reads it before anything else. The `to` version sets `started: true`, waits for
`old_pid` to go, then removes `.previous` and the marker. If the old app died mid-install, the app in
place is the `to` version, so the next start finishes the update this way. The `from` version, with
`old_pid` gone, only removes the marker (the swap was already undone).

## States of one update

```text
off ──(check on)──> idle ──check──> up_to_date
                      │                 │
                      └──> available ◄──┘ (a later check)
                               │ skip ──> idle (version stored in skipped)
                               │ download / install
                               ▼
                           downloading ──fail──> available (install.state = failed)
                               ▼
                           pending (verified)
                               │ install now, or next start with install_next_start
                               ▼
                           replacing ──timeout──> rolled_back (old app runs)
                               ▼
                           started on new version ──> up_to_date
```
