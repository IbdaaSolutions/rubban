# Contract: `/api/v1/me` (changes in 014)

## GET /api/v1/me

The response gains `halo`:

```json
{ "theme": "dark", "palette": "matrix", "comic": false, "halo": true, "...": "unchanged fields" }
```

- `halo`: boolean, the user's Cloud halo choice (default `true`).
- `palette` may now be `"matrix"`.

## PATCH /api/v1/me (CSRF header required, as before)

The body may carry `halo` (a boolean) beside `theme`, `locale`, `palette` and `comic`. Each field is optional and only fields present are written.

| Body | Result |
|------|--------|
| `{"halo": false}` | 200 `{ok: true}`; GET returns `halo: false` |
| `{"palette": "matrix"}` | 200; GET returns `palette: "matrix"` |
| `{"halo": "false"}` (not a boolean) | 400 `bad_request`; nothing written |
| `{"palette": "neon"}` | 400 `unknown_palette`; nothing written (unchanged rule) |

Older boards ignore `halo`. A board that finds no `halo` in GET treats it as `true`.
