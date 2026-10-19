# Quickstart — validating the Rubban MVP

This is a run guide: it proves the feature works end to end. Contracts and the
data model hold the details; implementation belongs in tasks.md.

## Prerequisites

- macOS on Apple silicon, with tmux ≥ 3.7, ttyd 1.7.7, uv and Python ≥ 3.14.
- Claude Code ≥ 2.1.303, signed in by the user.
- A scratch workspace made of **invented** folders (never real repos in
  tests):
  ```text
  demo-root/            # git repo, has CLAUDE.md
  ├── CLAUDE.md
  ├── api/              # git repo, CLAUDE.md
  ├── web/              # git repo, AGENTS.md only (exercises research E2)
  ├── notes.md
  └── assets/
  elsewhere/tools/      # plain folder with CLAUDE.md, outside the root
  ```
- Each member folder opened once in Claude Code beforehand, so the trust
  dialog doesn't appear (or use V8 to see the trust handling).

## Install

```bash
uv tool install .          # from a checkout; board assets prebuilt into the package
rub -h
rub user add owner         # the first user becomes the owner; prompts for a password
```

## Scenarios

| ID | Steps | Expected | Proves |
|----|-------|----------|--------|
| V1 | `rub init demo-root --name demo`. Pick api, web, demo-root; add `elsewhere/tools`. Tick nothing in the inheritance checklists. | Candidates: api, web and demo-root, each with its reasons. `notes.md` and `assets` are not offered. The web checklist shows the "parent CLAUDE.md hides AGENTS.md" effect. The TOML is written under `<config>`. `git status` and a tree hash of every member and the root are unchanged. | US1, FR-002/003/007/020, SC-001/003 |
| V2 | `rub up` | Sessions `rub_demo_api`, `rub_demo_web`, `rub_demo_demo-root`, `rub_demo_tools` and `rub_demo_lead`, plus a `dev` window for each start command. Under 60 s. | US2, FR-010–013, SC-002 |
| V3 | `rub status --show-config` | Every session is listed with lane, source and age. The parent CLAUDE.md is listed as excluded for api and web. The argv contains no bypass flag. | FR-014, Constitution III/IV |
| V4 | In the api session ask "list every instruction file you loaded" | The root CLAUDE.md is absent. In the web session, the web AGENTS.md is present. | research E1/E2 |
| V5 | `rub attach api`, type a prompt, detach. Then `tmux attach -t rub_demo_api` without Rubban. | The real session in both cases. Detaching leaves it running. | FR-015/017, Constitution VI |
| V6 | In the lead: "ask api and web for their health endpoints and compare". | The lead uses ListAgents and SendMessage. Both members reply in their own folders. No copying by hand. | US3, SC-004 |
| V7 | Open the board via the operator's proxy on a phone and sign in. Trigger in api: a permission prompt, then let a turn finish; kill web's pane; disable hooks in tools (via its own settings). | Lanes: api → Waiting on me → (approve in the session) → Working → Ready to review (Idle once opened, for this user only); web → Offline; tools → Unknown "no_signal". Updates under 2 s. | US4, FR-040–043, SC-005/008 |
| V8 | Add a never-opened folder as a member and `rub up`. | The card shows Waiting on me, "folder trust needed". Rubban never answers the dialog. | research R6, Constitution IV |
| V9 | First confirm cards show no terminal while `terminal.enabled = false`. Then set it to `true`, restart, open a card's terminal from the phone, type, then sign out and reload the terminal URL. | Live session while signed in; 401 after sign-out, for both the HTTP and WebSocket paths. | FR-050/060, SC-006/009 |
| V10 | Switch to Arabic and type an Arabic instruction in the api composer. | Full Arabic UI, right-to-left, with paths and names readable left to right. The text arrives unchanged (check the session). The composer is disabled while api is Waiting on me. | US5, FR-052/070–073, SC-010 |
| V11 | Stop the service (`kill`), run a turn in api, start the service again. | The turn isn't delayed (≤ 1 s versus baseline). Spooled events replay with their original times, and the card is correct. | FR-044, SC-007, research R2 |
| V12 | `rub down` | Only `rub_demo_*` tagged sessions end. An unrelated tmux session survives. | FR-016 |
| V13 | `curl` the API with no cookie; and with `X-Forwarded-Proto: https` from an untrusted address. | 401; forwarded headers ignored. | FR-060/061 |
| V14 | Add `i18n/xx/` with one missing key, then run the parity check. | The check fails and names the key. Fix it, and `xx` appears in the locale picker with no code change. | FR-070/072 |
| V15 | With `[composer] enabled = true` and `answer_permissions = true`: on the board, write to api in its thread, then in the room mention `@web`. Make api ask to run a one-line Bash command (session in `--permission-mode default`); read the action card, open the terminal and compare, then press Allow once. Repeat with a multi-line command. | Messages and final replies appear in the right threads. The card shows the hook's command exactly as the dialog shows it, and Allow once runs that command once (recorded). **This run confirms research E28's layout assumptions on the real CLI**; if the dialog differs, answering refuses (`dialog_unclear`), never approves. The multi-line command offers no Allow once (answer in the terminal). The terminal opens over the board and closes back to the thread. | US6, FR-088–FR-104, research E28 |

## Automated suites

```bash
uv run pytest                      # unit, contract, integration (fake claude + real tmux), safety
(cd board && npm test && npx playwright test)   # incl. ar/RTL, 360px, axe
uv run python scripts/check_i18n_parity.py
gitleaks git --redact && uv run python scripts/check_private_data.py
```
