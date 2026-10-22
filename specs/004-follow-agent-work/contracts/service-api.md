# Service API changes (004 US3–US5)

- The card gains `progress` (data-model). Agent messages gain `files`. `/api/v1/me` gains
  `local`.
- `GET /api/v1/files?conversation=<id>&path=<rel>[&download=1][&preview=1]`: signed in,
  authorised for the project.
  - 200 or 206 (Range) with the research P3 headers. `preview=1` gives 200
    `{text, truncated}` JSON (text kinds only).
  - 404 `not_found` for anything outside the root, missing or not regular. No path is ever
    echoed. 416 for a bad range.
- `POST /api/v1/files/open` with `{conversation, path, v?}`: CSRF, raw-peer loopback only.
  `v` is an optional version token naming the version the owner is looking at.
  - 202 `{outcome: "opened"}`.
  - 400 `bad_request` for an invalid `v`.
  - 409 `stale_version` when the file is no longer at that version (nothing is opened).
  - 403 `not_local` (also when `[board] open_locally` is off), 409 `not_openable`, 404 `not_found`.
