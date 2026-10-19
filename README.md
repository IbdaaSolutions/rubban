# Rubban

Rubban (CLI: `rub`) runs one real, unmodified Claude Code session per folder of a multi-repo
workspace, each in its own tmux session. A lead session coordinates them through Claude Code's
built-in cross-session messaging, and a small web board shows what every session is doing. You
can open the board from a desk, a laptop or a phone.

Rubban is a personal, local-first tool. It does not replace Claude Code. It starts the official
`claude` CLI you are already signed in to, and stays out of its way.

## What it does

- **`rub init`** scans a workspace root for candidate folders: git repositories, `CLAUDE.md`,
  `AGENTS.md`, `.claude/` and spec-kit setups. You pick the members. Instruction files a member
  would inherit from parent folders are listed, and you choose which ones to keep.
- **`rub up`** starts one `claude` session per member (cwd = the member folder, so it loads only
  that member's rules), each member's side windows (a dev server, for example), the lead, and the
  Rubban service.
- **`rub status`**, **`rub attach <member>`** and **`rub down`** do what they say. Plain
  `tmux attach` also works, because these are ordinary tmux sessions.
- **The board** is a chat: a list of conversations (what needs you first, then the lead and each
  member) and one open conversation at a time. Write to one session, or to the lead with
  `@member` / `@all` mentions; each session's final replies are kept in its thread. A session's
  state (Working, Waiting on me, Ready to review, Idle, Offline, Unknown) comes from Claude Code
  hooks and liveness checks, always with where it came from and how old it is. The real session
  opens on request: its terminal (if you turn it on) over the board, or Claude's Remote Control
  link.
- **Multilingual** from the start: English and Arabic (full right-to-left layout) ship today.
  All text lives in a shared catalogue under `i18n/`.

## Requirements

- macOS (Apple silicon is the tested platform), tmux ≥ 3.7, Python ≥ 3.14, uv
- Claude Code ≥ 2.1.303, signed in by you
- Optional: ttyd ≥ 1.7.7 for the in-browser terminal

## Install

```bash
uv tool install .      # from a checkout; the built board ships inside the package
rub -h
rub user add owner     # the first board user becomes the owner; prompts for a password
rub init ~/path/to/workspace-root
rub up
```

The board listens on `127.0.0.1:8420` by default. To reach it from other devices on your LAN or
VPN, set `listen.host = "private"` (loopback plus every private address of this machine), or put
it behind your own reverse proxy: see [docs/reverse-proxy.md](docs/reverse-proxy.md).
"Private" means a private address range, not a network you trust: on café or hotel Wi-Fi, a
carrier's shared address range or a VM bridge, the board's sign-in page is reachable by everyone
on that network. On a laptop that roams, list your VPN address instead (e.g.
`host = ["127.0.0.1", "<your VPN address>"]`).
Never expose it to the public internet.

Next steps:
- [specs/001-rub-mvp/quickstart.md](specs/001-rub-mvp/quickstart.md): a full end-to-end walk-through.
- [docs/example-workspace.md](docs/example-workspace.md): a worked example.
- [examples/](examples/): placeholder configs.

## Principles

The project constitution is [.specify/memory/constitution.md](.specify/memory/constitution.md).
In short:

1. **Official CLI only.** Rubban never calls the Anthropic API, never uses the Agent SDK, and
   never reads, stores or proxies Claude credentials or session tokens.
2. **Members are not Rubban's to change.** It runs no git write operations in member repos and
   writes nothing into a member without your explicit opt-in.
3. **One member, one context.** Each session starts in its own folder, so it loads only that
   member's rules.
4. **Your permissions stand.** Rubban never passes a permission bypass and never answers a
   permission prompt by itself. If you turn it on, the board can pass on *your* "Allow once" or
   "Deny" for one pending command, shown exactly as Claude Code asks it.
5. **Truthful state.** What isn't known shows as unknown, with its source and age.
6. **Real sessions only.** Every view is the live session itself, never a re-implementation.
   The board keeps only your messages and each session's final replies, as a record.
7. **Documented interfaces first.**
8. **Private by default.** The board sits on loopback, requires sign-in for everything, and has
   the terminal off.
9. **Generic tool, specific config.**
10. **Public-safe repository.** No personal data, hostnames or credentials, enforced by
    pre-commit scans.
11. **Multilingual and right-to-left from the start.**
12. **A board for every screen.** Phone, foldable and desktop.

## Development

```bash
uv sync                                     # Python deps (uses UV_PROJECT_ENVIRONMENT if set)
uv run pytest -q                            # unit, contract, integration, safety
cd board && npm ci && npm run build         # builds into src/rubban/service/static
RUBBAN_PYTHON="uv run python" npx playwright test
```

See [CLAUDE.md](CLAUDE.md) for contributor rules.

## Licence

Not yet chosen. Until a licence file is added, no licence is granted.
