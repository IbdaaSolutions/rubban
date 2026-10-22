# Research: Usage and status facts (008)

Labels follow `docs/research.md`: **MEASURED** (source + date), **INFERRED**, **GUESSED**.
Code facts were read on 2026-10-21 (branch `006-session-actions`, with 006 work in progress).
Codex reviewed the first draft. Its 16 findings are resolved below, and each is cited as (C*n*).

## U1 — What Claude Code's status-line input carries

- **Fact (MEASURED, host, 2026-10-21, Claude Code 2.1.306, haiku)**: an interactive session in a
  throwaway folder, started with `--settings <file>`, where the file names a `statusLine`
  command. The command ran with one JSON object on stdin at startup and after each update. Its
  stdout replaced the bottom line. Fields (values redacted):

  | Group | Fields |
  |-------|--------|
  | identity | `session_id`, `prompt_id`, `session_name`, `version` |
  | paths (never kept) | `transcript_path`, `cwd`, `scratchpad_dir`, `workspace.current_dir`, `workspace.project_dir`, `workspace.added_dirs` |
  | model | `model.id`, `model.display_name`, `effort.level`, `fast_mode`, `thinking.enabled`, `output_style.name` |
  | cost | `cost.total_cost_usd`, `cost.total_duration_ms`, `cost.total_api_duration_ms`, `cost.total_lines_added`, `cost.total_lines_removed` |
  | context | `context_window.context_window_size`, `used_percentage`, `remaining_percentage`, `total_input_tokens`, `total_output_tokens`, `current_usage.{input_tokens, output_tokens, cache_creation_input_tokens, cache_read_input_tokens}`, `exceeds_200k_tokens` |
  | cache | `prompt_cache.{warm, hit_ratio, requests, misses, ttl, expires_at, …}` |
  | plan windows | `rate_limits.five_hour.{used_percentage, resets_at}`, `rate_limits.seven_day.{used_percentage, resets_at}` (epoch seconds) |

- **Fact (MEASURED, same run)**: the `--settings` status line replaced the owner's own status line
  from the user settings file.
- **Counters (MEASURED, 2026-10-21, same host)**, as observed across these steps:

  | Step | `session_id` | cost (USD) | `total_input_tokens` | `total_output_tokens` |
  |------|--------------|-----------|----------------------|-----------------------|
  | start | A | 0 | 0 | 0 |
  | turn 1 | A | 0.00436 | 47,887 | 67 |
  | turn 2 | A | 0.00487 | 47,989 | 10 |
  | `/clear` | **B** (new) | 0 | 0 | 0 |
  | turn after clear | B | 0.00385 | 48,029 | 5 |
  | quit, `claude --resume A`, at start | A | 0.00540 | 47,989 | — |
  | turn after resume | A | 0.00594 | 48,255 | — |

  So:
  - **cost, lines and duration are cumulative per Claude session id**, and survive a resume;
  - `/clear` starts a new session id at zero;
  - **`total_input_tokens` is the current context size, not a running total**, and
    `total_output_tokens` is the last call's output;
  - `rate_limits` was present on every sample after the first turn.
- **INFERRED**: a branch (`--fork-session`) gets a new session id whose cost may start from the
  parent's total. This is not measured. The baseline rule in U5 makes either case safe.
- **Fact (MEASURED, docs: code.claude.com/docs/en/statusline, read 2026-10-21)**: every field
  Rubban uses is **documented** (VII):
  - `cost.total_cost_usd` is "computed client-side at list price" and resets on `/clear`;
  - `context_window.total_*` are "tokens currently in the context window";
  - `effort.level` ∈ low…max, absent when the model has no effort;
  - `rate_limits.*.used_percentage` is 0–100 and **may be fractional**, and `resets_at` is
    epoch seconds. It is present only for Pro/Max (or a gateway), after the first response, and
    a window is dropped once its reset passes;
  - `padding` and `refreshInterval` (minimum 1) are documented;
  - updates are debounced at 300 ms, and **a new update cancels the in-flight script**.
- **Decision**: capability `statusline_usage` at `(2, 1, 306)`. On an older CLI no status line is
  added, and the launch records that (U6).

## U2 — Coexisting with the owner's status line (FR-003, FR-008; C3, C4, C6, C9)

- **Resolution** (`launch/settings.py: owner_status_line(folder, config_dir)`), read only, at
  launch, for the **actual launch folder** (the member, its separate copy, or the lead's
  Rubban-owned folder), C8. The first file that **has the key** decides, so an explicit `null`
  in a higher layer is respected and never falls through to a lower one (C4):
  1. managed settings (`/Library/Application Support/ClaudeCode/managed-settings.json` on
     macOS). If they have `statusLine`, Rubban adds **none** of its own: managed settings win,
     and Rubban must not appear to override them;
  2. `<folder>/.claude/settings.local.json`;
  3. `<folder>/.claude/settings.json`;
  4. `<config_dir>/settings.json` (`CLAUDE_CONFIG_DIR`, else `~/.claude`).

  An unreadable or malformed file counts as "has no key" and is logged. The outcome is one of:
  - `none` (no layer has it): Rubban adds its status line with no owner command;
  - `command`: the owner's `{type: "command", command: str}`; Rubban adds its status line and
    passes the command through;
  - `off`: an explicit `null` or `false`. Rubban adds **none**, because the owner turned it off,
    and usage shows `owner_off`;
  - `unsupported`: any other shape or type. Rubban adds **none** and leaves the owner's setting in
    force; usage shows `owner_unsupported`.
- **Residual risk (INFERRED, not measured)**: the ingest token is part of the wrapper's argv
  (`--token=…`), so another local process of the same user can read it from the process list
  (`ps`) while the wrapper runs. This is the same pre-existing pattern the hook forwarder uses,
  not new with 008. The token only authorises posting status-line envelopes to the local
  ingest socket (a socket restricted to the owner, mode checked by the safety tests); it does
  not read anything back. The risk is accepted for consistency with the hook forwarder. A
  later change could pass the token through the environment or a file descriptor for both.
- **Copied keys** (C9): only `padding` (an integer from 0 to 10) and `refreshInterval` (an
  integer from 1 to 3600 seconds) are copied onto Rubban's object, after validation. A
  `refreshInterval` only adds samples. Freshness is shown as the sample's age either way.
- **Argv** (C3): the settings `command` string is `shlex.join([sys.executable, "-m",
  "rubban.statusfwd", "--socket", …, "--token=…", "--launch=…", "--owner-command=" + owner])`.
  The owner command is one argv element, so the outer shell cannot expand it. The wrapper
  passes it to `/bin/sh -c` itself, which is what Claude Code would have done (INFERRED: Claude Code runs the command through a shell; the exact shell is not measured). Tests feed
  commands containing `$(…)`, backticks, quotes, `;` and newlines, and assert they reach `sh -c`
  byte for byte, and that `shlex.split` of the settings command gives back the same argv.
- **The wrapper** (`src/rubban/statusfwd.py`, standard library only), with the owner first (C6):
  1. read **all** of stdin (no cap for the owner: it gets the identical bytes);
  2. if there is an owner command, run it with `/bin/sh -c` in its own process group, the same
     cwd and environment, and stdin = those bytes. Copy its stdout to ours unchanged; discard
     stderr. If it is still running after 10 s, kill the group and print what it wrote so far
     (Claude Code would show nothing or partial output in that case too);
  3. then, inside `try/except BaseException`, build the minimal envelope (U3) from the bytes
     **only if** they are at most 1 MiB and parse as a JSON object. Send it over the ingest
     socket with a 0.3 s timeout. It is never spooled. Any failure is silent;
  4. exit 0.

  When Claude Code cancels the wrapper (a new update, per the docs), the wrapper forwards SIGTERM
  to the owner's process group and exits 0, so no owner process is left running.

  Telemetry can therefore never delay, alter or suppress the owner's output.
- `rub status --show-config` reports the outcome and the layer it came from, never the owner's
  command text, which may embed secrets (`none`, `command`, `off`,
  `unsupported`, `managed`, `too_old`).
- **Alternatives**: running the owner's command in the service was rejected, because it would run
  outside the session's environment. Reading the screen was rejected (VII).

## U3 — The envelope and its validation (C7)

- It is a **dedicated** envelope, not `hookfwd.envelope`, so no `cwd` or other hook fields:
  `{v: 2, kind: "statusline", launch, token, received_at, session_id, usage}`.
- `usage` is built from an allow-list, with each value validated in the wrapper **and again at
  ingest**:

  | Field | Rule |
  |-------|------|
  | `model` | `model.id`, matching `^[A-Za-z0-9][A-Za-z0-9._:\[\]-]{0,79}$` |
  | `effort` | `effort.level` ∈ {`low`, `medium`, `high`, `xhigh`, `max`} |
  | `version` | `^\d+\.\d+\.\d+$` |
  | `cost` | finite float, 0 ≤ x < 1e6 |
  | `lines_added`, `lines_removed`, `duration_ms` | int, 0 ≤ x < 1e12 |
  | `context_size`, `context_tokens` (`total_input_tokens`) | int, 0 ≤ x < 1e9 |
  | `context_pct` | int, 0–100 |
  | `cur_input`, `cur_output`, `cur_cache_write`, `cur_cache_read` | int, 0 ≤ x < 1e9 |
  | `five_pct`, `week_pct` | number 0–100, rounded to an int (fractional per the docs; values above 100 are clamped) |
  | `five_resets_at`, `week_resets_at` | int epoch seconds, within ±40 days of now |
  | `session_id` | UUID form |

  Anything else is dropped. A field failing its rule is dropped alone. Nested objects, wrong
  types, NaN and infinity, unknown keys and path-like strings are all refused (tests). The raw
  input, paths included, goes only to the owner command.

## U4 — Storage, retention and clear (C1, C5, C11, C13)

- The ingest routes `kind: "statusline"` after the v2 secret check. The conversation is found
  from the launch plus `session_id`, through the existing binding (`launch_conversation`, as
  hooks do). An unbound session id is kept against the launch only, with no conversation.
- **Not an observation**: a sample never changes a lane (Principle V).
- Tables (data-model.md):
  - `usage_sample`, keyed by **Claude session id**: the newest values;
  - `usage_daily`, keyed by `(session_id, day, model)`: the last cumulative values seen that
    day for that model;
  - `plan_usage`: one row, the newest plan windows;
  - `launch_record.statusline`: what U2 decided for this launch (C13).
- **Clear** (C5): `plans.clear_record` also deletes the conversation's `usage_sample` and
  `usage_daily` rows, and sets `plan_usage.launch_id = NULL` if it came from that conversation's
  launch. The plan windows are account-wide and stay. **Retention**: `usage_daily` rows older
  than the conversation's `max_age_days` are deleted by the existing retention sweep. They hold
  no text, so the message count does not apply.

## U5 — Dashboard maths (C10, C11)

- **Days**: a sample's day is the host's local date when it was received, stored with the UTC
  offset in force (`day`, `utc_offset_min`). Figures are labelled "by the day Claude Code
  reported them" (sample-attributed). A delta that spans unsampled days goes to the day it was
  observed. A DST shift or a timezone change only moves the label of later samples.
- **Delta per row**: for a session id, rows are ordered by `(day, at)` across all its models and
  launches. A row's amount is its cumulative value minus the previous row's (baseline 0 for the
  first). If a value decreases, a counter reset is treated as a new epoch: the amount is the
  value itself. A **branch launch's first sample** is a baseline (amount 0), because a fork may
  carry the parent's total (U1, INFERRED). Baselines come from all rows **before** the range
  filter is applied; then rows are filtered by range.
- **Model switch**: rows are keyed by model, so each model's share is its own delta.
- **Tokens**: input and output tokens are not cumulative (U1), so the dashboard shows **no token
  totals**. It shows:
  - cost (where shown);
  - lines added and removed;
  - active time (`duration_ms` deltas);
  - the **latest context size** per conversation;
  - **cache efficiency of the latest calls**: Σ cache_read / Σ(input + cache_read +
    cache_write) over the newest sample of each conversation in range. Null when the
    denominator is 0.
- **Turns** (spec US5) are counted from Rubban's own record: the Stop observations per
  conversation in range. They are labelled "turns Rubban saw".
- **7 days vs the 7 before**: the percentage is null when the earlier week is 0.
- **Without usage**: conversations active in range (they have a launch in range) but with no
  `usage_daily` row.
- Every figure carries its source (`statusline` or `rubban`) in the API, and the page footnotes
  it.

## U6 — Reset times, missing states and freshness (C12, C13, C15)

- **Rate-limited reset** (FR-006):
  1. the session's own newest sample if it has `rate_limits`, else the global `plan_usage` if
     it is at most 6 h old;
  2. take a window with `pct ≥ 100` and `resets_at` in the future (the later one if both);
  3. otherwise null. Past times are never shown.
- **Footer**: `plan_usage` is shown when at most 6 h old. The board hides it client-side once it
  ages past 6 h, using `at`, with no new event needed. Windows whose `resets_at` has passed show
  "—" for that window.
- **Missing reasons** (`usage_missing`, per card):
  - `too_old`: `launch_record.statusline = 'too_old'`;
  - `started_before`: NULL, a launch from before v14;
  - `owner_off`, `owner_unsupported`, `managed`;
  - `not_reported`: a status line is installed but no sample has arrived yet.

  Each surface shows "—" plus the reason, the tile included (C15). A present sample with a null
  field shows "—" for that field, with the reason "not reported by Claude Code".

## U7 — Network and latency (C14)

- The wrapper's own code may use only `socket.AF_UNIX`. A safety test scans `statusfwd.py` for
  other socket families and for HTTP and URL modules. The owner's command is the owner's own,
  outside this guarantee, and the docs say so.
- Latency: the owner's output comes first, so the wrapper adds only Python start-up plus a
  `sh -c` spawn. The budget is p95 ≤ 150 ms on the maintainer's machine, measured in the host
  test (T116) over 20 runs.

## U8a — Staleness of a session's usage (A13)

A sample's age is always shown. The card's `usage` is marked `stale: true` when either:
- its sample is older than the card's own latest signal by more than 60 seconds (Claude Code
  reruns the status line on every update, so a newer hook with no newer sample means the line
  stopped reporting); or
- it is more than 30 minutes old while the session is Working.

The board shows stale values dimmed, with "as of {{age}}".

## U8 — Rate-limited signal (C16)

Rate-limited itself comes from 005 R4 (StopFailure `rate_limit`, tests in
`tests/unit/test_state_lanes.py`). 008 adds only the reset time (U6) and does not change the
signal. Clearing on the next activity is the existing `derive` behaviour, and a test is added.

## U9 — Revisions after the implementation review (2026-10-21). These supersede U4 and U5 where they differ.

- **Daily rows hold amounts, not cumulative values.** For each reading:
  - delta = current − previous for each cumulative counter (cost, lines, active time) of that
    Claude session;
  - if a counter went down (a reset), delta = current;
  - for a branch session's first reading, delta = 0: it is the baseline;
  - the delta is added to `usage_daily(session, day, model)`, and `usage_sample` keeps the
    latest cumulative values. Both happen in one transaction.

  This keeps a model switched A → B → A attributed correctly, and keeps a branch's inherited
  total out of its spend. The dashboard sums amounts.
- **Branch detection**: a session is a branch baseline when no earlier reading exists for it
  and either the launch's `launch_mode` is `branch` or the bound conversation's origin is
  `branch`. `launch_mode` is known before the session binding arrives.
- **stdin (MEASURED, host, 2026-10-21)**: Claude Code closes the status-line command's stdin
  after writing the JSON. In the U1 probe, `cat > file; echo …` returned at once and its echo
  was displayed. The wrapper still reads through EOF for the owner, with no deadline that
  could truncate the owner's input; telemetry limits apply only to its own parse.
- **Cancellation**: on SIGTERM the wrapper signals the owner's group with SIGTERM, waits up to
  1 s, then sends SIGKILL and reaps. SIGTERM is blocked around `Popen`, so the group is
  registered before it can arrive.
- **GUESSED**: how Claude Code itself treats a status-line command's non-zero exit or stderr.
  The wrapper passes stdout through unchanged whatever the exit code. SC-004 compares stdout
  only.
- **INFERRED**: a separate copy's first launch, before Claude Code creates the copy, reads the
  project layer from the member folder (the copy will contain the same committed files), and
  skips the local layer. Only the system `managed-settings.json` path is read (macOS);
  drop-in directories are not.

## U10 — Host measurement through Rubban's own wrapper (MEASURED, 2026-10-21, Claude Code 2.1.306, haiku)

- **Setup**: a throwaway project whose `.claude/settings.json` has the status line `printf
  OWNER-MARKER-%s ok`. Its launch settings were built by `settings.owner_status_line` →
  `status_line_entry(status_command(...))`, with a stand-in socket listener in place of the
  service.
- **Display**: the session's bottom line showed `OWNER-MARKER-ok`, the owner's output unchanged
  (FR-003, SC-004).
- **Forwarding**: the listener received four `statusline` envelopes during one short turn. They
  contained only the U3 fields (model, effort, version, cost, lines, active time, context size
  and tokens, `five_pct`/`week_pct` with resets), and none contained a path or a transcript
  reference.
- **Latency** (20 runs, same payload): the owner command alone took a 3 ms median and 4 ms p95.
  Through the wrapper it took 33 ms median and 38 ms p95, so the wrapper adds about 35 ms,
  within U7's 150 ms budget.
