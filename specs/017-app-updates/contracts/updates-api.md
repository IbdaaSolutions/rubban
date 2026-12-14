# Contract: board API for updates

Served by both services (Rust `updates_routes.rs`, Python `updates_routes.py`) with the same
shapes, because they serve the same board. Every route needs a signed-in session (Constitution VIII).
Changes need the same rights as the other Server settings routes (the existing `owner(…, write)`
check) and the CSRF header, as on those routes.

## `GET /api/v1/updates` (any signed-in user)

```json
{
  "managed": true,
  "settings": {"check": false, "asked": true, "when_found": "notify", "channel": "stable", "skipped": null},
  "settings_error": null,
  "state": {
    "checked_at": "2026-12-03T09:00:00.000+00:00", "result": "available", "failure": null,
    "installed": "0.1.5", "app": "rust-macos", "can_install": true,
    "offered": {"version": "0.1.6", "prerelease": false, "notes_url": "https://github.com/IbdaaSolutions/rubban/releases/tag/v0.1.6"},
    "pending": null, "install": null
  },
  "request": null,
  "can_change": true
}
```

- `settings.check`: `null` until the user has answered the first-start question, then true or
  false. `asked` is `check != null`. The board can't set it back to `null`.
- `state` holds only the fields shown: `offered` is `{version, prerelease, notes_url, file_name,
  notes, notes_cut}` (018: the release's own notes, at most 32 KB, `notes_cut` when shortened),
  `pending` is `{version, verified, signed_by_team}`. The desktop app's pid, download addresses and
  file paths stay in the file and are never served.
- `state.install`: `{state, reason, version}` or null. `state` is `downloading` or `installing`
  while the desktop app works (the board disables Install and Check now), then `failed` or
  `rolled_back`; `reason` codes are in data-model.md. 018 adds `step` (`download`, `verify`,
  `unpack`, `check`, `swap`, `restart`) and, while downloading, `done` and `total` in bytes; all
  three are null when unknown or absent (files written by 0.1.6).
- `managed`: false when no desktop app runs for this server. The board then shows "Updates are
  managed by the desktop app" and hides Check now and Install.
- `can_change`: whether this user may change settings or install (FR-019).
- `settings_error`: null, or `invalid_value` / `invalid_toml` / `unreadable` when `updates.toml` can't be
  used. Checks are then off, and `settings` holds the defaults.
- "Checked, not signed" is shown from `pending.signed_by_team == false` (data-model.md).
- Later (FR-007) is dismissing the notice. It isn't stored, so the notice comes back after the next check.
- `state` is `null` until a desktop app has started once (it writes the state at start, before any check). Users without change rights get the same body, so
  they can see that an update exists.

## `PUT /api/v1/updates/settings` (change rights)

Body: any subset of `{"check", "when_found", "channel", "skipped"}`. It's validated as in
[data-model.md](../data-model.md), written to `updates.toml`, and answered with the new `GET` body.
Turning `check` off also clears `offered` and `pending`, and deletes any downloaded file. That's
done by the desktop app on its next poll, through an `off` result.

Errors use the app's own shape, `{"error": {"code", "params"}}`: `400` `invalid_value` with
`params.field`, `400` `bad_request` for an unknown key or a body that is not an object, `403`
`forbidden` (or `csrf` without the header, `resetting` during a reset), `500` `not_saved` when the
file can't be written. A refused change writes nothing. Codes below are written short.

## `POST /api/v1/updates/request` (change rights)

Body `{"action": "check"}` or `{"action": "install"}`.

- `409 {"code": "checks_off"}` when `check` is false.
- `409 {"code": "not_managed"}` when no desktop app runs.
- `409 {"code": "nothing_to_install"}` for `install` with neither `offered` nor `pending`.
- `409 {"code": "cannot_install"}` for `install` when `can_install` is false.

Otherwise `202` with the `GET` body, and `request` set to the action.

## Board text

Every label, result, failure code and next step comes from the `updates.*` keys in the shared
catalogue, in every locale (FR-021). Version numbers and the notes link are shown from the release
host as text; since 018 the release's notes also show, in the Release notes overlay, through the
board's safe Markdown renderer.

---

# Contract: menu-bar menu (both desktop apps)

A new **Updates** part of the existing menu:

| Item | Shown when | Does |
|---|---|---|
| "Version X is available…" | `offered` is set | Opens the board's Server settings page at the Updates section. |
| Install update | Rust app, `offered` or `pending`, `can_install` | Same as `POST …/request install`, asked first with the existing sheet. |
| Skip this version | `offered` is set | Writes `skipped`. |
| Check for updates | `check` is true | Checks now. |
| Check for updates automatically | always (checkbox) | Toggles `check`. |

The first-start question uses the app's existing ask dialog (research U10).
