# Research: Workbench panes (007)

Code facts were read on 2026-10-21 on the shared branch. 004 (file references) and 008 (schema
v14) land before 007, so 007's schema is **v15**. Browser preview (US5) is deferred (clarify).

## W1 — Tool switches and their record (FR-001)

- **Decision**: `BoardCfg.tools: Tools` holds `files`, `notes`, `prs`, `memory`, `partner` and
  `ask_rubban`. Each is a bool, False by default, dropped from the dump when all are false.
  `PATCH /api/v1/projects/{p}/settings` accepts `tools: {name: bool}` (owner only, strict bools,
  unknown names give 400).
- A new table, `settings_change(id, workspace, key, value, user_id, at)`, records each change.
  The project settings page lists the last 20.
- Every 007 route first checks its tool through one guard, `tool_on(ws, name)`, and answers 404
  `not_found` when the tool is off. A parametrized test proves it for each route with every
  tool off (SC-002). The card's `tools` field lists the enabled tools, so the board renders
  nothing for the others.

## W2 — Files and versions (US1, FR-002)

- **Fact (MEASURED, code)**: 004's `service/files.py` detects references when a reply is
  served, and walks from the root fd with no symlinks. It refuses dotfiles and credential
  names.
- **Decision**: when `message_json` computes a reply's `files` and the files tool is on, it
  upserts `file_version(conversation_id, rel, mtime_ns, size, first_seen_at, message_id)`
  (unique on conversation, rel, mtime_ns, size). At most 20 per (conversation, rel), and the
  oldest are dropped. The rows cascade from the conversation, and clear deletes them.
- `GET /api/v1/conversations/{id}/files` returns paths grouped, newest first, each with
  `versions: [{n, of, mtime, size, current, present}]`. Only the version matching the current
  `fstat` is `present`, because Rubban never copies files. The current file is served through
  004's route.

## W3 — Notes and marks (US1, FR-003)

- Tables:
  - `file_note(id, conversation_id, rel, version_n, kind, x_pct, y_pct, t_ms, page, text,
    author, created_at, sent_at)`. `text` is 1–1000 characters with no control characters;
    20 unsent notes per file.
  - `file_mark(conversation_id, rel, version_n, mark ∈ {approved, changes}, user_id, at)`.
- `POST /api/v1/conversations/{id}/notes/send`, with body `{rel, version_n}`, builds one
  plain-text message and sends it through the **same** compose path (`compose_as`) under the
  launch and conversation mutexes, so the lock, waiting and state guards apply (FR-003). It
  uses catalogue-free, English-on-the-wire wording, like Retry's "continue": the text is for
  the agent, not board copy. Its shape:

  ```
  Notes on <rel> (version <n>, modified <ISO time>):
  1. at 0:12, 18% from the left, 28% from the top: <note>
  2. page 3, 40% from the left, 10% from the top: <note>
  ```

  Sent notes get `sent_at`. Nothing is sent without the press. Marks are never sent.
- The wire wording is fixed English, so the agent reads it predictably (like `RETRY_TEXT`). The
  owner's note text is kept exactly as typed (XI).

## W4 — PRs & CI (US2, FR-004)

- **Fact (MEASURED, host, 2026-10-21, gh 2.102.0)**: `gh pr list --state open --json
  number,title,url,headRefName,updatedAt,reviewDecision,statusCheckRollup --limit 20` returns
  exactly those keys. `gh repo view --json url` works in a GitHub-backed repo.
  `statusCheckRollup` items carry `name`, `status` and `conclusion` (CheckRun) or `context`
  and `state` (StatusContext). This is INFERRED from the gh docs, and parsed defensively.
- **Decision**: `service/prs.py`:
  - `ALLOWED = (("pr","list",…), ("repo","view","--json","url"))` is the only argv set, run with
    `subprocess.run([gh, *argv], cwd=member, env=os.environ, stdin=DEVNULL, timeout=10)`. No
    token comes from Rubban, and there is no shell;
  - results are cached per member for 60 s;
  - the board polls only while the pane is open, at most once a minute;
  - outcomes:
    - `gh` missing → `gh_missing`;
    - a non-zero exit with "auth" or "login" in stderr → `gh_signed_out` (stderr is never
      returned);
    - no remote → `no_github_remote`;
    - a timeout → `gh_timeout`.
- A safety test asserts that `prs.run` refuses any argv not in `ALLOWED` and that the module has
  no other subprocess call (an AST scan, shown to fail on a planted one).

## W5 — Memory (US3, FR-005)

- **Fact (MEASURED, host, 2026-10-21)**: Claude Code's per-folder auto memory lives at
  `<config_dir>/projects/<encoded>/memory/*.md`. `<encoded>` is the absolute folder with every
  non-alphanumeric character replaced by `-`, as observed for several folders.
- **Decision**: `service/memory.py` lists:
  - the member's `CLAUDE.md`, `CLAUDE.local.md`, `.claude/CLAUDE.md` and `AGENTS.md` (an
    explicit allow-list: the dotfile rule of 004 does not apply to these exact names);
  - `<config_dir>/projects/<encoded member path>/memory/*.md` (regular files only, through
    the fd walk with no symlinks).

  For each: `{id, label, size, mtime, stale (>30 days)}`. The content route returns the first
  256 KB as text, plus `truncated`. Nothing else in the config dir is ever opened: a test
  plants `.credentials.json` and `settings.json` next to it and asserts they are never listed
  or served.

## W6 — Partner shell (US4, FR-006)

- **Decision**: v15 rebuilds `launch_record` to add `partner_shell` to the kind CHECK (the v5
  rebuild is the precedent). `POST /api/v1/projects/{p}/members/{m}/partner` (requires
  `[terminal] enabled` and the partner tool; owner and users alike, SESSION_TERMINAL):
  - reuses an open partner window or creates one: tmux window `partner` in the member's own
    session if it is running, else a dedicated session `rub_<ws>_<m>_partner`;
  - argv is `[$SHELL or the passwd shell, "-l"]` and cwd is the member folder;
  - it records a launch of kind `partner_shell`;
  - it writes a timeline/settings record (who opened it, when) to `lifecycle_event` when the
    member has a current conversation, else to `settings_change` with key `partner_opened`;
  - it returns `{card: <launch id>}`.

  The terminal route serves `partner_shell` launches like member ones. Every other "is it a
  session" filter excludes the kind, as it does `aux_window`. Rubban never types into it (no
  composer route accepts it; tested).
- Closing: the window ends when the shell exits. Reconcile marks the launch ended.

## W7 — Ask Rubban (US6, FR-008)

- **Package data**: `README.md` and `docs/*.md` (not `docs/design/`) are shipped as
  `rubban/help_docs/` through hatch `force-include`, and read with `importlib.resources`.
- **Decision**: a per-project helper session:
  - kind `helper_session` (in the v15 CHECK);
  - reserved member name `@rubban`, which no config member can have (names are `[a-z0-9-]`);
  - folder `<state>/workspaces/<ws>/helper/`, holding a fresh copy of the help docs (rewritten
    on each start) and a CLAUDE.md saying it answers questions about Rubban from these docs
    only;
  - `claude --name=rubban-help --settings=<file> --permission-mode=plan`, plus the normal
    hooks and secret;
  - started from the board (`POST /api/v1/projects/{p}/helper`, tool on) and stopped like a
    conversation;
  - its replies are recorded in thread `@rubban` through the Stop hook, under the existing
    conversation exception.

  The board's Ask Rubban opens that thread in a sheet. The Claude app link appears only when
  Remote Control is observed (clarify).
- Everything that branches on `member is None` for the lead is untouched; the helper is never
  `None`.

## W8 — Deferred

US5 (Browser preview) needs research on origin isolation (a separate origin or port, cookies,
and the service worker scope) before any route exists. It is listed for the maintainer.

## W9 — Revisions after the Codex review (2026-10-21). These supersede W1–W8 where they differ.

1. **Memory provenance (C1)**: auto-memory is shown only when the member's encoded folder name
   is unambiguous. No other configured member folder, separate copy or lead folder may encode
   to the same name. Otherwise the pane says "Memory for this folder can't be told apart from
   another folder's" and lists the instruction files only. A collision fixture covers
   `/w/a-b` against `/w/a_b`.
2. **Memory content (C2, revised after the implementation review)**:
   - only the exact allow-listed paths are opened, through the fd walk;
   - regular files with `st_nlink == 1` only. A hard-linked entry is listed with
     `refused: "linked"`, so the board says why, rather than hidden;
   - Principle I forbids touching credential paths, so Rubban does not stat or compare them.
     Instead, content that looks like Claude credentials is refused (`looks_like_credentials`,
     listed with `refused: "credentials"`). That means JSON keys such as `accessToken`,
     `refreshToken`, `claudeAiOauth`, `apiKey`, `primaryApiKey`, or an `sk-ant-…` token. This
     covers a credential file moved into the memory folder;
   - what the owner wrote inside their own instruction files is their content, shown to
     signed-in users of that project like the rest of the board. The pane says so.
3. **Tool state on every path (C3)**:
   - the terminal route refuses `partner_shell` launches when the partner tool is off;
   - turning the tool off kills the partner sessions of that project and closes their sockets
     (code 4403);
   - a test toggles on → off with an open socket.
4. **Partner is owner-only (C4)**, using the new authz action `PARTNER_SHELL` in `OWNER_ONLY`.
   There is one shell per member in its own tmux session `rub_<ws>_<m>_partner`, never inside
   the member's session, so stopping or restarting the member doesn't touch it. A creation lock
   applies; a dead pane is replaced; the session ends when the member is removed from config
   (reconcile). The open is recorded in `settings_change` (`partner_opened`), with no lifecycle
   CHECK change.
5. **gh (C5)**:
   - one canonical argv set: `pr list --state open --json
     number,title,url,headRefName,updatedAt,reviewDecision,statusCheckRollup --limit 20` and
     `repo view --json url`;
   - the executable comes from `shutil.which("gh")` once at service start;
   - environment: only `HOME`, `PATH`, `USER`, `LANG`, `LC_ALL`, `TMPDIR`, `XDG_CONFIG_HOME`
     and `GH_CONFIG_DIR` are passed, plus `GH_PROMPT_DISABLED=1`, `NO_COLOR=1` and
     `GH_NO_UPDATE_NOTIFIER=1`. `GH_TOKEN`, `GITHUB_TOKEN`, `GH_HOST`, `GH_REPO` and `GH_DEBUG`
     are **never** passed, so gh uses the owner's own stored sign-in for the repo's own remote;
   - stderr is never returned or logged;
   - **Fact (MEASURED, host, 2026-10-21, gh 2.102.0, empty `GH_CONFIG_DIR`)**: signed out, gh
     exits 4. A bad token prints "HTTP 401: Bad credentials" and exits 1. Rubban classifies
     exit 4, or any of the phrases "gh auth login", "not logged in", "http 401" or
     "authentication required" (case-insensitive), as `gh_signed_out`. The phrases are read
     from stderr inside the classifier only; stderr itself is never returned or logged;
   - tests cover hostile overrides in the service's environment.
6. **Version identity (C6)**: notes and marks reference `file_version.id`. Display numbers are
   computed by order. The cap of 20 evicts only versions with no notes or marks.
7. **When a version is observed (C7)**: at **reply ingestion** (the Stop hook that records the
   reply), file references are resolved and versions recorded, with the files tool on or off.
   This is cheap: at most 20 candidates. Viewing records again. US1's "changed between them" is
   met when the replies arrive at different times. The demo's two replies are seeded with
   distinct mtimes.
8. **Stale previews (C8)**: the files route accepts `v=<mtime_ns>-<size>`. A mismatch on the
   opened fd gives 409 `stale_version`, and nothing is streamed. A note placed on a version that
   is no longer present is refused (`stale_version`). It uses 004 P5.10's historical root.
9. **Send budget and races (C9)**: the wire message must fit `MAX_CHARS`, or 400
   `notes_too_long` with the count that fits. Sending reserves the unsent notes of that version
   atomically (`sending`, as attachments do). Delivery marks them `sent_at`; a refusal or
   failure releases them. A second concurrent Send finds nothing to send (`no_notes`).
10. **Wire format (C10)**: the file name and each note are JSON string literals, so line breaks
    and quotes cannot forge structure:

    ```
    Notes on file "out/promo.png" (version 2, modified 2026-10-21T09:12:00Z):
    1. at 0:12, 18% from the left, 28% from the top: "Logo too small here"
    ```

    Note text allows tab and newline (escaped by JSON) and refuses other control characters.
    Tests use a hostile file name with `\n2. ` and an ESC.
11. **Ask Rubban is deferred (C12)**, together with Browser preview. The helper needs special
    handling across launch, resume, restart, reconcile, hooks and threads (every path that
    assumes a configured member or the lead). "Docs only" would also be an initial folder,
    not an enforced boundary. Both are listed for the maintainer with this design as a
    starting point. US6's switch is not added.
12. **Settings merge (C13)**: the settings PATCH merges `board` subfields, so a
    `start_conversations` edit keeps `tools`. GET project returns `tools`. The settings route
    itself is never tool-gated.
13. **Others**:
    - PRs show `reviewDecision` (approved, changes requested, review required) instead of a
      review count. The spec is aligned. Unknown or error check states show "unknown";
    - PDF notes are page notes listed in the pane (the PDF itself opens in a new tab, as in
      004);
    - `notes` requires `files`: the PATCH refuses `notes=true` with `files=false` (400
      `needs_files`);
    - SC-003 covers Rubban's own writes; the owner's commands in their shell are theirs.

14. **Project stop (implementation decision, 2026-10-21)**: `rub down` and the board's project Stop
    also end the project's partner shells: they are sessions Rubban started for that project.
    Stopping or restarting a single member does not touch its partner shell.
15. **Partner isolation (implementation review)**: partner shells run on a dedicated tmux server
    (their own socket), so no client of the main server, such as a member's web terminal, can
    `switch-client` into one. Creation, disabling the tool and terminal registration share one
    lock per project. A socket registered after the tool was turned off is closed (4403).
16. **Privacy note**: file versions (path relative to the member, mtime, size) are recorded at
    reply ingestion even while the Files tool is off (W9.7). They hold no content, and follow the
    conversation's retention and clear.
