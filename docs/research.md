# Rubban — platform research

Read on **2026-10-19** against **Claude Code 2.1.303** (local `claude --version`),
tmux 3.7c, macOS (Darwin 27).

Labels:

- **MEASURED** — read in current docs (URL given, read 2026-10-19) or observed
  on this machine (command given). Doc quotes came through a fetch tool, so
  they are near-verbatim rather than byte-exact.
- **INFERRED** — follows from measured facts but not directly stated/observed.
- **GUESSED** — plausible, unverified; must be tested before it is relied on.

Doc root: `https://code.claude.com/docs/en/` (abbreviated `docs/` below).

> **Update 2026-11-04 (016):** this file is historic, written 2026-10-19 and left as it was. The
> web terminal is no longer ttyd: it is the board's own xterm.js over tmux control mode
> ([D-42](decisions.md#2026-11-04)). Every "use ttyd" line below records what was true and planned
> then. Measurements and current terminal facts are in
> `specs/016-quiet-board-solid-terminals/research.md`.

---

## 1. Agents as unmodified interactive `claude` processes in tmux

| # | Claim | Label | Evidence |
|---|-------|-------|----------|
| 1.1 | `-n, --name <name>` sets a display name ("shown in the prompt box, /resume picker, and terminal title"). | MEASURED | `claude --help`; docs/cli-reference |
| 1.2 | The `--name` value is also the session's cross-session messaging address: "A session answers to the name you set with the `/rename` command or the `--name` flag. When you don't set one, Claude Code names the session itself." | MEASURED | docs/cross-session-messaging |
| 1.3 | Auto-generated names look like `<cwd-basename>-<2 hex>` (e.g. `tawaasal-app-37`, `rubban-30`), with a short ref `[8e977a]`. | MEASURED | `ListAgents` in this session |
| 1.4 | `--remote-control [name]` (alias `--rc`) starts an interactive session with Remote Control on. | MEASURED | `claude --help`; docs/remote-control |
| 1.5 | Running `claude` inside a tmux pane works for messaging. The socket design doesn't depend on the terminal, but the docs never mention tmux. | INFERRED | docs/cross-session-messaging (no tmux mention) |
| 1.6 | `tmux attach` from iTerm to a Rubban-started session works like any tmux session. | INFERRED | standard tmux behaviour |
| 1.7 | **NEW:** Claude Code has native background sessions: `claude --bg`, `claude attach <id\|name>`, `claude logs`, `claude stop`, `claude respawn`, `claude rm`, and `claude agents` (agent view). | MEASURED | `claude --help`, `claude agents --help` |
| 1.8 | **NEW:** `claude agents --json` lists active sessions, both interactive and background, with fields `pid, cwd, kind, sessionId, name, startedAt, status`. Observed `status` values: `busy`, `idle`. It includes sessions running in plain iTerm tabs. | MEASURED | `claude agents --json` (5 sessions listed) |
| 1.9 | Whether `claude agents --json` output is a documented, stable interface. | GUESSED (unknown) | not checked; treat as unstable until verified |
| 1.10 | Native background sessions could replace tmux for the agents. They can't host the dev-server/venv windows, so tmux (or similar) is still needed for those. | INFERRED | 1.7; no process-hosting feature for non-claude commands seen |

## 2. Instruction/config loading and isolation

| # | Claim | Label | Evidence |
|---|-------|-------|----------|
| 2.1 | CLAUDE.md is loaded from **cwd and every parent directory**: "Claude Code loads `CLAUDE.md` and `CLAUDE.local.md` from your current working directory and every directory above it." Loading goes root-first, down to cwd. | MEASURED | docs/memory |
| 2.2 | Observed live: this session, started at `tawaasal/rubban/`, loaded `tawaasal/CLAUDE.md`, the orchestrator guide. | MEASURED | this session's context (before the repo was moved) |
| 2.3 | A nested member such as `tawaasal/tawaasal-app` therefore also loads `tawaasal/CLAUDE.md` and `~/.claude/CLAUDE.md`. | INFERRED | 2.1 |
| 2.4 | `claudeMdExcludes` excludes CLAUDE.md files: "Patterns are matched against absolute file paths using glob syntax. You can configure `claudeMdExcludes` at any settings layer: user, project, local, or managed policy. Arrays merge across layers." | MEASURED | docs/memory |
| 2.5 | So Rubban can drop the parent CLAUDE.md per member, without touching the member, by passing `claudeMdExcludes` via `--settings` at launch. | INFERRED | 2.4 + 4.3 (`--settings` is a settings layer); untested |
| 2.6 | Subdirectory CLAUDE.md files load lazily, once Claude touches a file in that subdirectory. | MEASURED | docs/memory |
| 2.7 | AGENTS.md is read natively **only when no CLAUDE.md exists in cwd or above** (v2.1.277+). A setting `claude-md-and-agents-md` loads both. | MEASURED | docs/memory |
| 2.8 | Consequence: for a nested member, a parent `CLAUDE.md` (e.g. `tawaasal/CLAUDE.md`) suppresses that member's own `AGENTS.md`, unless the member has its own CLAUDE.md, which Tawaasal repos do as symlinks. | INFERRED | 2.1 + 2.7; untested |
| 2.9 | Whether `.claude/` folders in parent directories (skills, agents, settings, commands) are also discovered. Docs say only "from your project directory and from `~/.claude`". | GUESSED (probably not) | docs/memory; must test with a nested member |
| 2.10 | How "project root" is decided for a git repo nested inside another git repo. | GUESSED (unknown) | docs only say auto-memory derives `<project>` from the git repo |
| 2.11 | `--add-dir` grants file access but "doesn't discover most .claude/ configuration from these directories". | MEASURED | docs/cli-reference |
| 2.12 | `--setting-sources user,project,local` picks which file sources load. `--bare` and `--safe-mode` disable hooks/CLAUDE.md/etc. and are unusable for Rubban agents. | MEASURED | `claude --help` |

## 3. Cross-session messaging (lead ↔ members)

Source: docs/cross-session-messaging and the anthropics/claude-code CHANGELOG.md.

| # | Claim | Label | Evidence |
|---|-------|-------|----------|
| 3.1 | `ListAgents` / `SendMessage` over a Unix domain socket on macOS. Same-machine delivery "never through Anthropic servers". | MEASURED | docs/cross-session-messaging |
| 3.2 | Minimum version: v2.1.224 (macOS/Linux). The doc says v2.1.234 for native Windows, the changelog says 2.1.239. Irrelevant for us. | MEASURED | docs + CHANGELOG 2.1.224, 2.1.239 |
| 3.3 | On by default: "When a session meets the requirements, messaging is on with nothing to enable." | MEASURED | docs |
| 3.4 | Plain text only. | MEASURED | docs |
| 3.5 | The receiver's own permission prompts and rules still apply. A message "can't approve anything … can't answer a pending permission prompt". | MEASURED | docs |
| 3.6 | An idle receiver starts a new turn with the message. | MEASURED | docs |
| 3.7 | `notify_when_idle`: one-shot notice back when the target next goes idle or exits. Needs v2.1.236+ in both sessions, expires after 12 h, only the main conversation can subscribe, local sessions only. | MEASURED | docs; CHANGELOG 2.1.236 |
| 3.8 | `crossSessionInbound` = `accept` \| `hold` \| `refuse`, settable at any settings layer. Sessions in bypass-permissions mode hold inbound messages for approval by default. The approval dialog expires after 5 min (`dialogExpiry`). | MEASURED (values); MEASURED (bypass default) | docs/cross-session-messaging; settings-reference entry not fully read |
| 3.9 | Limits: about 1 M characters per message, bursts refused at the sender, loop throttling, at most 50 queued accepted messages, held inbound capped at 100. | MEASURED | docs |
| 3.10 | A container session and a host session can't reach each other, so everything runs natively on macOS. | MEASURED | docs |
| 3.11 | Works on this machine today: `ListAgents` shows 4 peer sessions with states `interactive`, `idle`, `shell`. | MEASURED | `ListAgents` in this session |
| 3.12 | There is **no hook event** for receiving a cross-session message. | MEASURED (absence) | docs/hooks event list (33 events) |
| 3.13 | Opt-out per session: `crossSessionInbound: "refuse"` plus `permissions.deny: ["SendMessage","ListAgents"]`. | MEASURED | docs |
| 3.14 | Research-preview status. | GUESSED (not stated) | docs don't say |

## 4. Hooks → board state

Source: docs/hooks (~273 k chars; the agent read the first 200 k, so the
SessionEnd input schema is unread) and docs/settings.

| # | Claim | Label | Evidence |
|---|-------|-------|----------|
| 4.1 | 33 hook events exist, including SessionStart, UserPromptSubmit, Notification, Stop, StopFailure, SessionEnd, SubagentStart, SubagentStop, **PermissionRequest**, PermissionDenied, PreToolUse, PostToolUse, TaskCreated/Completed, TeammateIdle, CwdChanged, InstructionsLoaded, PreCompact/PostCompact. | MEASURED | docs/hooks |
| 4.2 | HTTP hooks: `"type": "http"` with `url`, `headers` (`$VAR`/`${VAR}`), per-hook `allowedEnvVars`, and `timeout` (default 600 s; 30 s on UserPromptSubmit). Settings-level `allowedHttpHookUrls` (merged allowlist) and `httpHookAllowedEnvVars`. | MEASURED | docs/hooks |
| 4.3 | Settings precedence, high to low: managed > command line (`--settings`) > `.claude/settings.local.json` > `.claude/settings.json` > `~/.claude/settings.json`. | MEASURED | docs/settings |
| 4.4 | **Hooks merge across layers, they don't replace each other**: "user, project, and local settings add their own hooks"; "All matching hooks run in parallel." | MEASURED | docs/settings |
| 4.5 | So Rubban can inject its hooks per launch with `--settings <file>`, without editing members' `.claude/settings.json` or the user's `~/.claude/settings.json`. | INFERRED | 4.3 + 4.4; untested |
| 4.6 | Risk: a member's `"disableAllHooks"` setting (or the user's) turns Rubban's injected hooks off. Only managed settings outrank that. The card must then show **unknown**. | INFERRED | docs/settings (disableAllHooks semantics) |
| 4.7 | Common input fields: `session_id`, `cwd`, `transcript_path`, `hook_event_name`, plus `permission_mode`, `agent_id`/`agent_type` (in subagents or with `--agent`), and `prompt_id`. **There is no general session-name field.** `session_title` arrives on SessionStart only. | MEASURED | docs/hooks |
| 4.8 | Consequence: Rubban must map `session_id` → member from SessionStart (title or cwd), or from the launch it performed itself. | INFERRED | 4.7 |
| 4.9 | Notification `notification_type` values include `permission_prompt`, `idle_prompt`, `agent_needs_input`, `agent_completed`, `elicitation_dialog`, `auth_success`, and quota_* types. These drive a "Waiting on me" lane. | MEASURED | docs/hooks |
| 4.10 | `async: true` (and `asyncRewake`) exist for **command** hooks only. No async option was found for HTTP hooks. An unreachable board URL could slow turns up to the timeout. | MEASURED (async scope); INFERRED (latency risk) | docs/hooks |
| 4.11 | The reference machine already has user-level command hooks on 10 events (a terminal status-line script), with `remoteControlAtStartup: false`. Rubban hooks must coexist with pre-existing user hooks. Per 4.4 they do. | MEASURED (config); INFERRED (coexist) | `~/.claude/settings.json` (keys/targets only) |

## 5. Transcripts (for showing agent-to-agent conversation)

| # | Claim | Label | Evidence |
|---|-------|-------|----------|
| 5.1 | Path: `~/.claude/projects/<cwd with non-alphanumerics → '-'>/<session-id>.jsonl`. | MEASURED | docs/sessions |
| 5.2 | **The format is explicitly unstable**: "The entry format is internal to Claude Code and changes between versions, so scripts that parse these files directly can break on any release. To build on session data, use `/export` or the script interfaces instead." | MEASURED | docs/sessions |
| 5.3 | `transcript_path` may lag the in-memory conversation, because writes are async. | MEASURED | docs/hooks |
| 5.4 | Default retention is 30 days (`cleanupPeriodDays`). | MEASURED | docs/sessions |
| 5.5 | Option (a), parsing JSONL, conflicts with "never fake state" whenever the format shifts. Option (b), an MCP tool the agents call (`--mcp-config` per launch, see 6.1), is the documented-interface route. Option (c), showing only hook-derived events, is the most honest but can't show message bodies. | INFERRED | 5.2, 6.1 |

## 6. MCP per launch

| # | Claim | Label | Evidence |
|---|-------|-------|----------|
| 6.1 | `--mcp-config <file-or-json...>` adds MCP servers for one session. `--strict-mcp-config` ignores all others. Neither edits project files. | MEASURED | docs/cli-reference, docs/mcp |
| 6.2 | A managed `managed-mcp.json` can restrict this. | MEASURED (caveat exists) | docs/cli-reference |

## 7. Remote Control (phone / laptop)

| # | Claim | Label | Evidence |
|---|-------|-------|----------|
| 7.1 | Connects claude.ai/code and the Claude iOS/Android app to a local session. | MEASURED | docs/remote-control |
| 7.2 | Plans: Pro, Max, Team, Enterprise. API keys not supported. On Team/Enterprise an Owner must enable it. | MEASURED | docs/remote-control |
| 7.3 | "One remote session per interactive process." Separate `claude --rc` processes each get their own. Server mode (`claude remote-control`) runs several from one process. | MEASURED | docs/remote-control |
| 7.4 | The local process must keep running. Closing the terminal takes it offline. tmux keeps it alive. | MEASURED; INFERRED (tmux) | docs/remote-control |
| 7.5 | A session URL is shown or posted in the conversation, but **the URL format isn't documented**. | MEASURED (exists); GUESSED (format) | docs/remote-control |
| 7.6 | So a board "open in Claude app" link can't be built from a documented pattern yet. It would have to be captured from the session, or the board links to the claude.ai/code session list instead. | INFERRED | 7.5 |
| 7.7 | Approving a permission prompt from the phone. The docs only mention push notifications for prompts. | GUESSED (unverified) | docs/remote-control |
| 7.8 | Cross-machine messaging needs a claude.ai sign-in plus the Remote Control requirements. | MEASURED | docs/cross-session-messaging |

## 8. Claude Code Projects — why it doesn't fit

| # | Claim | Label | Evidence |
|---|-------|-------|----------|
| 8.1 | "A project is one ongoing conversation where Claude coordinates a stream of related work." Public beta on Pro/Max, not on Team/Enterprise yet. | MEASURED | docs/claude-projects |
| 8.2 | Cloud threads need code "on github.com rather than GitHub Enterprise Server, GitLab, or Bitbucket" plus the Claude GitHub App. That rules out repos hosted on a self-hosted GitLab. | MEASURED | docs/claude-projects |
| 8.3 | It spawns its own sessions: "You can't add a session you started yourself on your machine to a project." | MEASURED | docs/claude-projects |

## 9. Legal — authentication and credential use

Source: docs/legal-and-compliance, section "Authentication and credential use"
(the full section was quoted by the research agent).

- 9.1 MEASURED: OAuth is "intended exclusively for purchasers of Claude Free,
  Pro, Max, Team, and Enterprise subscription plans … to support ordinary use of
  Claude Code and other native Anthropic applications."
- 9.2 MEASURED: Developers, "including those using the Agent SDK, should use API
  key authentication"; third parties may not "route requests through Free, Pro,
  or Max plan credentials on behalf of their users" nor "collect, store, or
  intermediate Claude.ai credentials or session tokens".
- 9.3 MEASURED: It does not "prevent an end user from signing in to the
  unmodified Claude Code binary with their own Claude subscription".
- 9.4 INFERRED: Rubban fits 9.3 only while it launches the unmodified `claude`
  binary that the user signed in to, uses no SDK or API, and never touches
  tokens. These are the constitution's hard constraints.

## 10. Prior art

| Tool | License / activity (MEASURED) | Model (MEASURED) | Verdict (INFERRED) |
|------|------------------------------|------------------|--------------------|
| AutoForge — github.com/AutoForgeAI/autoforge | AGPL-3.0 (README); "no longer actively maintained"; last push 2026-07-16 | Agent SDK; React Kanban on SQLite via MCP server; WebSocket updates | Not a fit (SDK/auth model, AGPL). Idea: agent-writable board via a tiny MCP tool. |
| hcom — github.com/aannoo/hcom | MIT; push 2026-10-15 | Real `claude` in tmux/kitty/PTY; hook-based messaging in SQLite; wakes idle agents; TUI, no web | Borrow wake-on-idle/event ideas; fallback if native messaging falls short. |
| clideck — github.com/rustykuntz/clideck | MIT; push 2026-10-06 | Real terminals in a localhost web app; working/idle/needs-attention, unread counts | Borrow card semantics. Not a fit: localhost, **no auth**, mobile removed. |
| 5dive — github.com/5dive-ai/5dive | MIT; push 2026-10-19 | Linux server, one Linux user per agent, systemd + tmux, per-agent credentials | Not a fit (server org model, credentials per agent). |
| Comet | not found on the awesome-agent-orchestrators list, nor by web search | — | Need a URL from the user. |
| **MulmoTerminal** — github.com/receptron/mulmoterminal | MIT; push 2026-10-19 | Real interactive CLI in a dedicated `tmux -L` server; "We don't use -p/headless mode or the Agent SDK"; hooks **injected per spawn** POST to `/api/hook`; xterm.js grid; Web Push | **Closest match.** Loopback only, no web login, no lead↔member messaging. Before building, check whether "injected per spawn" writes into repos. |
| **agent-of-empires** — github.com/agent-of-empires/agent-of-empires | MIT; ~3.4 k stars; push 2026-10-19 | One tmux session per agent; TUI + web (`aoe serve`) + HTTP API; "multi-repo workspaces"; phone-friendly web | Most mature overlap. Web auth, claude handling and messaging not documented. Evaluate hands-on. |
| repomon — github.com/AliHamzaAzam/repomon | Apache-2.0; push 2026-10-04 | Daemon + SQLite, multi-repo fleet, tmux on macOS, user-signed-in CLIs; Tauri + TUI, no web | Borrow fleet model. Not a fit (no web board). |
| **herdr** — github.com/herdrdev/herdr (+ herdr-app, herdr-core) | Apache-2.0; ~48 k stars; created 2026-03-27, push 2026-11-03; release v0.7.3 2026-07-07; desktop app and core repos created 2026-10-16 (checked 2026-11-03) | Rust terminal multiplexer, "the runtime your coding agents live on"; real terminals for unmodified `claude`, Codex and others; background server keeps them running; working/blocked/idle per pane; agents spawn and prompt each other via CLI and socket API; remote machines over SSH; native desktop app on macOS, Linux, Windows | **Missed by the 2026-10-19 survey** (it describes itself as a runtime, not an orchestrator or board). Large overlap for one user at a desktop. No web board, no multi-user sign-in documented. Evaluate hands-on. |
| ttyd — github.com/tsl0922/ttyd | MIT; push 2026-08-12; latest release 1.7.7 (2024-03-30) | Read-only unless `-W`; auth via basic `-c`, proxy header `-H`, TLS client cert `-A`; can run `tmux attach -t <name>` | Use for the web terminal, behind an auth proxy or client cert. Slow release cadence. |

INFERRED overall: no surveyed tool combines unmodified `claude` + native
lead↔member messaging + an authenticated web board over the private network +
no writes into member repos. MulmoTerminal and agent-of-empires are worth
about an hour of hands-on evaluation before committing to build.

Update 2026-11-03: herdr (above) was missed in the first survey. It is the most widely used
tool in this space and covers much of Rubban for a single user at a desktop. The INFERRED
conclusion still holds: it has no authenticated web board for phones or several users.

## 11. Environment and naming

| # | Claim | Label | Evidence |
|---|-------|-------|----------|
| 11.1 | `rub` collides with nothing on PATH, no Homebrew formula (`brew info rub` → "No available formula"), PyPI 404. npm has a dormant `rub` package (v2.0.0, 2022) with **no `bin`**. | MEASURED | local commands |
| 11.2 | Tailscale is installed (`/usr/local/bin/tailscale`); ZeroTier and WireGuard CLIs are not. | MEASURED | `which` |
| 11.3 | Which overlay the user actually uses for the board. | GUESSED (Tailscale, likely) | ask the user |
| 11.4 | ttyd is not installed. tmux 3.7c is. | MEASURED | `which ttyd`, `tmux -V` |
| 11.5 | spec-kit: this repo uses 1.2.2.dev0 (installed CLI). tawaasal-app uses 1.1.3.dev0. Both have the `git` and `agent-context` extensions. | MEASURED | `.specify/init-options.json`, `specify extension list` |

## 12. Feature research elsewhere

- 009 rub console: tmux running a program without a shell, a console-only tmux server with no
  key to a shell, editline's escape keys —
  [specs/009-rub-console/research.md](../specs/009-rub-console/research.md) (MEASURED 2026-10-22).

## Open items to verify before /speckit.plan

Update 2026-10-19: items 1 and 3 (partly) were measured in
`specs/001-rub-mvp/research.md` (E1–E10). New finding there: SessionStart
can't use HTTP hooks (E3), and a hung HTTP hook endpoint adds about 2.7 s per
turn (E6). The design therefore uses async command hooks.

Update 2026-10-21: session actions (Claude Code 2.1.306), in
`specs/006-session-actions/research.md`:

- R1: a session can read an image by absolute path (MEASURED, 2026-10-21, 2.1.306).
- R2: a pasted `/compact` runs as the command, and the slash menu opens above
  the input box (MEASURED, 2026-10-21, 2.1.306).

Update 2026-10-21: usage and status, in `specs/008-usage-status/research.md`:

- U1: the status-line input fields (MEASURED, 2026-10-21, 2.1.306; also documented at
  code.claude.com/docs/en/statusline).
- U9: revisions after the implementation review (per-reading deltas, branch baselines, stdin
  and cancellation behaviour of the wrapper).

Update 2026-10-21: following the agents' work (file references, progress, Markdown), in
`specs/004-follow-agent-work/research.md`:

- P1–P5: how progress, Markdown and file references are derived and served, with the revisions
  after review (P5; credential locations refused by name, hard links refused). Platform claims
  there are labelled in place; the PDF-under-sandbox behaviour is INFERRED, not measured.

Update 2026-10-21: workbench panes, in `specs/007-workbench/research.md`:

- W1–W9: how each tool is switched on, file versions and notes, `gh` read-only, memory paths
  and the partner shell. Browser preview and Ask Rubban are deferred (W8, W9.11).

1. Run a nested member with `--settings '{"claudeMdExcludes":[…]}'` and
   confirm the parent CLAUDE.md is gone (2.5) and AGENTS.md behaviour holds (2.8).
2. Check whether parent `.claude/` skills, agents and settings are discovered (2.9).
3. Confirm `--settings`-injected HTTP hooks fire alongside the user's
   pre-existing user-level hooks (4.5), and measure turn latency when the board is down (4.10).
4. Find out whether `claude agents --json` is documented or stable (1.9).
5. Remote Control: URL format and phone permission approval (7.5, 7.7).
6. Read the hooks SessionEnd schema and the settings-reference entry for
   `crossSessionInbound`.
7. Hands-on try-out of MulmoTerminal and agent-of-empires (§10).
