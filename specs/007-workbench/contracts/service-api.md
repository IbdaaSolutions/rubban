# Service API changes (007)

Every route needs the session cookie, with CSRF on writes. Each one 404s when its tool is off.

| Method | Path | Tool | Result |
|--------|------|------|--------|
| PATCH | `/api/v1/projects/{p}/settings` `{tools:{…}}` | owner | 200 `{…, tools}` |
| GET | `/api/v1/projects/{p}/settings/history` | owner | 200 `{changes:[{key,value,user,at}]}` |
| GET | `/api/v1/conversations/{id}/files` | files | 200 `{files:[{rel, name, kind, size, versions:[…]}]}` |
| GET, POST | `/api/v1/conversations/{id}/notes?rel=&version=` / body `{version_id, kind, x_pct, y_pct, t_ms?, page?, text}` | notes | 200 / 201 |
| PATCH, DELETE | `/api/v1/notes/{id}` | notes | 200 / 204 (unsent only) |
| POST | `/api/v1/conversations/{id}/notes/send` `{version_id}` | notes | 202 `{outcome:"delivered", sent: n}`; 409 compose codes, `no_notes` |
| PUT | `/api/v1/conversations/{id}/marks` `{version_id, mark|null}` | notes | 200 |
| GET | `/api/v1/projects/{p}/members/{m}/prs` | prs | 200 `{prs:[{number,title,url,branch,updated_at,review,checks:{state: passing|failing|pending|none, failing:[name]}}], at}`; 200 `{error: gh_missing|gh_signed_out|no_github_remote|gh_timeout|gh_failed|missing_path}` |
| GET | `/api/v1/projects/{p}/members/{m}/memory` | memory | 200 `{files:[{id,label,size,mtime,stale,refused?}]}`; `refused` can be `linked`, `credentials` or `too_large` |
| GET | `/api/v1/projects/{p}/members/{m}/memory/{id}` | memory | 200 `{text, truncated, size}`; 409 `looks_like_credentials`, `not_text`, `too_large` |
| POST | `/api/v1/projects/{p}/members/{m}/partner` | partner + terminal | 201 `{card}`; 409 `terminal_off` |

`too_large` applies to a too-large file that is not `.md` (a `.md` file is shown truncated). The
fail-closed JSON credential rule (refuse a file that looks like Claude credentials) applies only
to non-`.md` names.

The card gains `tools`.
