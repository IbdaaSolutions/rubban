<!--
## Sync Impact Report (v1.10.0, approved by the maintainer for 017-app-updates, 2026-12-02)

**Version Change:** 1.9.0 → 1.10.0 (MINOR: Platform Constraints gains one exception)
**Modified sections:**
- Platform Constraints — the reach limit gains one exception: the desktop app may ask the project's
  own public release page whether a newer version exists, and download a release the user chose to
  install or that the user's update settings say to download (the maintainer approved this
  wording on 2026-12-03 to cover the download-automatically settings; the maintainer: "the app when opened should check for new releases and update on the
  fly, with proper settings to manage updates"). It is anonymous, sends nothing about the user, is
  off until the user turns it on (the maintainer: off by default, 2026-12-02), and the core works
  the same without it. Measured: the release page answers without credentials (017 research U1).
**Templates:** none edited.

## Sync Impact Report (v1.9.0, requested by the maintainer for 015-desktop-local-server, 2026-11-03)

**Version Change:** 1.8.0 → 1.9.0 (MINOR: Platform Constraints and Development Workflow expanded)
**Modified sections:**
- Platform Constraints — Ubuntu 26.04 on x86-64 becomes a tested host beside macOS on Apple
  silicon (the maintainer: "your main focus is macos and linux"). Measured: the full suite on
  Ubuntu 26.04 with tmux 3.6 (015 research D13). The desktop app is bound by XI and XII wherever
  it shows text.
- Development Workflow — release automation may commit the version bump and changelog to its own
  release-proposal branch, and tag and publish when the maintainer merges that proposal (the
  maintainer asked for "a github action that builds and increases release versions and also add
  changelog when we merge into main"). Nothing else changes: no commit or push to `main` without
  the maintainer.
**Templates:** none edited.

## Sync Impact Report (v1.8.0, approved by the maintainer 2026-11-02)

**Version Change:** 1.7.0 → 1.8.0 (MINOR: Principle IV gains the queued-message exception)
**Modified principles:** IV — a board message MAY be typed into a session that is working (Claude
Code queues it), with its residual risk stated: a permission dialog drawn in the milliseconds
between the last screen read and the Enter is answered "Yes" by that Enter. Found by the
014-appearance-halo-matrix review (MEASURED 2026-11-02: Claude Code draws the dialog before its
PermissionRequest hook starts, so the screen read is the earliest sign); approved by the
maintainer ("Keep, record risk"). Decision D-35.
**Templates:** none edited.

## Sync Impact Report (v1.7.0, approved by the maintainer 2026-10-23)

**Version Change:** 1.6.0 → 1.7.0 (MINOR: the Development Workflow test rules are narrowed)
**Modified rules:** Development Workflow — "every gate MUST be shown to fail on a known-bad
input" now applies to gates (lint, types, secret scan, locale parity), proven once when wired
and recorded in the akhiq profile; feature tests are not re-proven by breaking code on purpose,
and tests for principles I, II, IV, VIII, X and XI are kept few (one or two per rule). Raised
by the maintainer during 012-workspace-onboarding: the per-test break-the-code proofs and large
test sets made implementation far too slow and costly.
**Templates:** none edited.

## Sync Impact Report (v1.6.0, approved by the maintainer 2026-10-23)

**Version Change:** 1.5.0 → 1.6.0 (MINOR: Principle III gains the chosen lead folder)
**Modified principles:** III — the lead may run in a folder the owner explicitly picks for that
project (e.g. a project root whose CLAUDE.md already coordinates the repositories below it),
recorded and shown, never written into by Rubban, its inherited files decided as for a member,
overlaps with members warned and confirmed. Raised by an external review (Codex) of
012-workspace-onboarding; approved by the maintainer ("Approve amendment") during
/speckit-specify (spec FR-035 to FR-039).
**Templates:** none edited.

## Sync Impact Report (v1.5.0, approved by the maintainer 2026-10-20)

**Version Change:** 1.4.0 → 1.5.0 (MINOR: Principle VI gains the plan exception; Principle II
clarified)
**Modified principles:**
- VI — "the plan exception": the board MAY show plan documents that a session in plan mode writes
  to a Rubban-owned plans folder for its conversation, labelled as plans, under the conversation's
  retention and clear action. No other tool input or output is kept.
- II — clarification: a launch option that makes Claude Code itself create or change files inside
  a member (e.g. a separate working copy) counts as a write by Rubban and needs the recorded,
  shown, per-member opt-in. Rubban itself never creates, cleans, merges or deletes working copies.
Approved by the maintainer ("Show plan docs", "Opt-in per member") during /speckit-specify for
002-spaces-and-history (spec FR-045, FR-070–FR-073; decisions D-24, D-25).
**Templates:** none edited.

## Sync Impact Report (v1.4.0, approved by the maintainer 2026-10-19)

**Version Change:** 1.3.0 → 1.4.0 (MINOR: Principle VI widened for pending permission requests)
**Modified principles:** VI — the board MAY show the command of a pending permission request
(Bash: from Claude Code's PermissionRequest hook, checked against the dialog on screen), only
while that request is pending; deleted as soon as it is not, never spooled, never kept in a
thread or history. (Initially drafted as "read from the screen"; an adversarial review showed
command text could pose as the dialog's own structure, so the hook's exact command is the
source and the screen is checked against it.)
Approved by the maintainer ("Show it, from the screen") after a fresh-eyes review ranked
approving without seeing the command a BLOCKER.

## Sync Impact Report (v1.3.0, approved by the maintainer 2026-10-19)

**Version Change:** 1.2.0 → 1.3.0 (MINOR: Principle IV gains a narrow, guarded exception)
**Modified principles:** IV — "the explicit-answer exception": when the owner turns it on, a
signed-in user may answer ONE specific pending permission request from the board with "Allow
once" or "Deny". Rubban delivers it only after re-checking that the request is still the one the
user saw and that the bottom of the session's screen shows exactly the measured dialog (Bash,
E27), with the fingerprint recorded when the request appeared and "Yes" selected (E16); once per
request; recorded with who answered. Tightened after an adversarial review showed that searching
the whole screen could be spoofed by command text and could answer a replacing dialog. Never "always allow", never a mode switch,
never automatically. Approved by the maintainer ("Allow / Deny buttons") after two fresh-eyes
reviews ranked answering from the board the top need (spec FR-100–FR-104, D-21).

## Sync Impact Report (v1.2.0, approved by the maintainer 2026-10-19)

**Version Change:** 1.1.0 → 1.2.0 (MINOR: Principle VI's room exception widened)
**Modified principles:** VI — "the room exception" becomes "the conversation exception": the
board may keep and show, per session (lead and members), the user's board messages and that
session's final reply per turn from the Stop hook. Still never tool input/output, transcripts or
another session's text; same retention and clear rules, per thread. Approved by the maintainer
("Yes, final replies") for the chat-first board redesign (spec US6, FR-088–FR-099, D-20).

## Sync Impact Report (v1.1.0, approved by the maintainer 2026-10-19)

**Version Change:** 1.0.0 → 1.1.0 (MINOR: Principle VI materially expanded)
**Modified principles:** VI. Real Sessions Only — adds the room exception: the board
may keep and show the user's room messages and the lead's final replies (Claude Code's
documented Stop hook field), labelled as a record, never members' text, tool input/output or
transcripts, with a retention limit and a clear action. Approved by the maintainer
("Chat thread") after reviewing the demo room.
**Templates:** none edited. **Follow-up:** spec FR-083–FR-087, contracts hook-ingest and
service-api, decision D-19.

## Sync Impact Report (v1.0.0, approved by the maintainer 2026-10-19)

**Version Change:** template → 1.0.0 (initial ratification)
**Added principles:** I–XII (all new)
**Added sections:** Platform Constraints; Development Workflow; Governance
**Removed sections:** none
**Templates:** plan/spec/tasks templates read this file at runtime; none edited.
**Deferred TODOs:** TODO(LICENSE): choose a permissive, no-warranty licence
(e.g. MIT or Apache-2.0) and add it before the repo goes public (Principle X).
**Sources:** maintainer brief "Hard constraints" (2026-10-19); docs/research.md.
Principles XI–XII and parts of Development Workflow are adapted from the
maintainer's other project constitution (i18n "write with, not after",
"write for the language", reuse-first keys, responsive/a11y/theming, version
verification, conventional commits). Ideas only, no text copied wholesale.
-->

# Rubban Constitution

Rubban (CLI `rub`) is a personal, local-first tool that launches and coordinates
several unmodified Claude Code sessions, one per workspace member folder, plus a
lead session and a board. These principles are non-negotiable. A spec, plan or
task that violates one is blocked until the conflict is removed or the
constitution is amended.

## Core Principles

### I. Official CLI Only, Credentials Untouched (NON-NEGOTIABLE)

- Rubban MUST interact with Claude only by launching the official, unmodified
  `claude` CLI that the user has signed in to themselves.
- Rubban MUST NOT call the Anthropic API, use the Claude Agent SDK, or use any
  other library that talks to Claude on Rubban's behalf.
- Rubban MUST NOT read, copy, store, log, proxy or forward Claude credentials,
  OAuth tokens, API keys or session tokens. Paths known to hold them (e.g. the
  macOS keychain entries and Claude Code's credential files) are off-limits,
  including in diagnostics and bug reports.
- Rubban MUST NOT patch, wrap, re-sign or replace the `claude` binary, and MUST
  NOT make the board answer as if it were Claude.

Rationale: Anthropic's "Authentication and credential use" terms allow an end
user to sign in to the unmodified binary with their own plan, and forbid third
parties from routing or intermediating those credentials
(docs/research.md §9).

### II. Members Are Not Rubban's to Change

- Rubban MUST NOT run git write operations (commit, push, checkout, reset,
  stash, branch, tag, merge, rebase, config writes, etc.) in any member.
- Rubban MUST NOT create, modify or delete any file inside a member folder
  unless the user has explicitly opted in for that specific write. The opt-in
  is recorded in workspace config, and the write is shown before it happens.
- Everything Rubban needs a session to load (hooks, settings, MCP servers,
  instruction exclusions) MUST be supplied at launch through documented CLI
  flags or Rubban-owned files outside the members. Never by editing a member's
  `.claude/`, CLAUDE.md, AGENTS.md or settings.
- Rubban MUST NOT edit the user's global Claude Code config
  (`~/.claude/settings.json`, `~/.claude/CLAUDE.md`) without the same explicit
  opt-in.

- A launch option that makes Claude Code itself create or change files inside a
  member (for example, starting a session in a separate working copy) counts as
  a write by Rubban: it needs the same recorded, shown, per-member opt-in.
  Rubban itself MUST NOT create, clean, merge or delete working copies.

The agents themselves work in their repos. That is the user's business, under
each member's own rules, and is outside this principle.

### III. One Member, One Context

- Each member agent MUST start with its working directory set to that member's
  path, so it loads that member's own instructions, agents, skills, hooks,
  settings and spec-kit constitution.
- The lead session MUST run from a Rubban-owned directory, unless the owner
  explicitly picks another folder for that project's lead. That choice MUST be
  recorded and shown (`rub status` and the board); Rubban MUST NOT create or
  change any file in that folder; the folder's inherited instruction files are
  decided as for a member; and any overlap with a member's folder (the same
  folder, or one inside or around it) MUST be warned about and confirmed.
- Unless the user explicitly chooses otherwise, the lead MUST NOT load any
  member's instruction files.
- Context inherited from parent directories (e.g. a workspace-root CLAUDE.md
  loaded by a nested member) MUST be an explicit, per-member, visible
  decision: included or excluded. Never an accident of folder layout.
  `rub status` MUST be able to show what each session was configured to load.
- Members MUST NOT share a session, and Rubban MUST NOT merge one member's rules
  into another's.

### IV. The User's Permissions Stand

- Rubban MUST NOT pass `--dangerously-skip-permissions`, a bypass permission
  mode, or any equivalent by default. Enabling one requires an explicit,
  per-member setting that is shown on the board while active.
- Rubban MUST NOT approve, deny or answer a permission prompt on the user's
  behalf, by any route (keystrokes into a terminal, hooks returning allow,
  messages, or automation).
- **The explicit-answer exception.** Only when the owner enables it, a
  signed-in user MAY answer one specific pending permission request from the
  board with "Allow once" or "Deny". Rubban MUST deliver that answer only if
  the request is still the one the user saw, the session was launched with a
  hook secret, and the bottom of the session's screen shows, read twice just
  before the key, exactly the measured dialog for that tool (only dialogs
  whose layout was measured are supported) with the same fingerprint it had
  when the request appeared and "Yes" (allow once) as the single selected
  option. It answers each request at most once and records who answered and
  the outcome. It MUST NEVER choose "always allow" or any mode switch, and
  MUST NEVER answer on its own, on a timer, or because a message, hook or
  other session asked. Residual risk, accepted by the owner when enabling it:
  a person pressing keys in the same terminal in the few milliseconds between
  the last read and the key.
- **The queued-message exception.** A signed-in user's board message (and a
  file-workbench note sent through it) MAY be typed into a session that is
  working, for Claude Code to queue. Rubban MUST type it exactly as for an
  idle session: refused while a request is pending, before the paste and
  again after it; then one bracketed paste, and one Enter only when the
  bottom of the screen, read just before the key, shows the pasted text in
  the input box and no dialog. Retry, Compact, Remote
  Control and every other action still wait for an idle session. Residual
  risk, accepted by the maintainer: a permission dialog Claude Code draws in
  the few milliseconds between that last read and the Enter is answered
  "Yes" by it (the dialog is drawn before its hook runs, so it cannot be
  seen sooner).
- Rubban MUST NOT weaken a member's own permission rules or a
  `crossSessionInbound` choice set by the member or the user.

### V. Truthful State

- The board and `rub status` MUST show only state that Rubban has observed. If
  something is not known, they MUST show it as **unknown**, never a guess
  presented as fact.
- Every displayed state MUST be traceable to its source (hook event, process
  check, tmux, CLI query) and its age. State that is too old to trust MUST be
  shown as stale.
- A missing signal (hooks disabled by a member, board unreachable during a
  turn, session crashed) MUST be shown as missing, not treated as "idle" or
  "done".

### VI. Real Sessions Only

- Opening a card MUST reach the real running session: a terminal attached to
  the actual process, or Claude's own Remote Control. Rubban MUST NOT
  re-implement a chat UI that pretends to be a session.
- **The conversation exception.** For each session (the lead and every member)
  the board MAY keep and show a thread of the user's own board messages to it
  and that session's final reply per turn, taken only from Claude Code's
  documented Stop hook field of that session's own, secret-verified launch. A
  thread MUST be labelled as a record of replies, with the real session one
  action away. Rubban MUST NOT show or keep tool input or output, transcripts,
  or one session's text in another's thread. Threads live only in Rubban's
  owner-only state database, have a retention limit, and can each be cleared
  from the board.
- **The pending-request exception.** While a permission request is pending,
  the board MAY show what it asks for: for Bash, the command Claude Code's own
  PermissionRequest hook reports, which must match the dialog on screen
  exactly, character for character, before any answer (a command the screen
  cannot show exactly, including every multi-line command, is answered in the
  session, not from the board). No
  other tool input is kept. It is kept only while that request
  is pending, never spooled to disk, and deleted as soon as it is not.
- **The plan exception.** For a conversation started in plan mode, the board
  MAY show the plan documents that session writes to a Rubban-owned plans
  folder for that conversation (never a member folder), labelled as plans,
  with the real session one action away. They follow the conversation's
  retention and clear action. Approving a plan stays in the session
  (Principle IV).
- The user MUST always be able to reach every session without Rubban
  (e.g. `tmux attach` from a terminal). Stopping Rubban's board MUST NOT stop
  the agents.

### VII. Documented Interfaces First

- Rubban MUST build on documented Claude Code interfaces: CLI flags, settings,
  hooks, MCP, and native cross-session messaging.
- An undocumented or explicitly unstable interface (e.g. transcript JSONL,
  whose format "changes between versions") MAY be used only as an optional,
  isolated, version-checked extra that degrades to **unknown** when it breaks.
  The MVP MUST work without it.
- Each Claude Code feature Rubban depends on MUST have its minimum version
  recorded. `rub` MUST check the installed version and refuse or degrade
  clearly when it is too old.
- Platform claims in docs MUST be labelled MEASURED (source + date), INFERRED
  or GUESSED, and MUST be re-verified when the Claude Code version they were
  measured against changes materially.

### VIII. Private by Default

- Every network listener Rubban opens MUST bind to loopback or a private
  network interface chosen by the user. Never to a public interface, and never
  exposed to the public internet.
- Every board and web-terminal endpoint MUST require authentication,
  including on the LAN or VPN and including read-only views.
- Web terminals are full shell access to the host. They MUST be treated as
  such: authentication required, off unless configured, and never exposed
  without the board's auth in front.
- Rubban MUST NOT send workspace data to any third-party service. Claude's own
  Remote Control, initiated by the `claude` CLI, is not Rubban sending data.

### IX. Generic Tool, Specific Config

- Code, tests and defaults MUST NOT contain the names, paths or conventions of
  any particular workspace (e.g. "tawaasal"). Real workspaces appear only as
  example configuration in docs.
- Anything workspace-specific (members, roles, models, start commands,
  inheritance choices) MUST live in configuration, not code.

### X. Public-Safe Repository (NON-NEGOTIABLE)

The repository is written to be published as open source at any time. Nothing
private may enter it: not in code, tests, fixtures, docs, specs, research notes,
screenshots, commit messages or git history.

- Private information MUST NOT be committed. That includes:
  - secrets: tokens, keys, passwords, certificates, auth cookies, the board's
    own credentials;
  - personal data: real names other than in authorship metadata, email
    addresses, phone numbers;
  - infrastructure identifiers: hostnames, IPs, VPN or tailnet names, device
    names, SSH configs;
  - absolute home-directory paths (`/Users/<name>/…`);
  - names of private projects or clients;
  - session transcripts, hook payloads, logs or board state captured from real
    use.
- Docs and examples MUST use placeholders (`~/code/<workspace>`, `example.ts.net`,
  `<member>`) or the sanctioned public example (Principle IX). Measured output
  pasted into docs MUST be redacted to that standard first.
- Runtime data MUST live outside the repository, in Rubban's config and state
  directories. That covers workspace configs, the state store, logs, captured
  session URLs and board credentials. Repository ignore rules MUST also cover
  any in-repo fallback location.
- A secret scan MUST run before every commit, and in CI once CI exists. A
  finding blocks the commit. A scan that cannot fail (misconfigured, scanning
  nothing) counts as no scan.
- If private data is ever committed, the fix is a history rewrite plus
  rotating the exposed secret, not a follow-up commit. It MUST be raised to
  the maintainer immediately.
- Dependencies and any third-party material MUST be licence-compatible with
  open-source publication, and their licences MUST be recorded.

### XI. Multilingual and RTL From the Start (BLOCKING — write with, not after)

Rubban is **multilingual**, never "bilingual". It launches with English (`en`)
and Arabic (`ar`), but nothing in code may assume that set or its size.

- **Scope.** Two surfaces matter to users who are not English speakers:
  - the **board**, whose interface is fully multilingual;
  - the **conversation** with agents. Users MUST be able to write instructions
    to the lead and to members in any language, Arabic included, from every
    surface Rubban offers. That text MUST reach the session exactly as typed.
  
  The `rub` CLI's own output (help, errors, status) MAY stay English-only at
  first. Moving it into the catalogue is a later feature, not a code
  rewrite, so CLI strings MUST still be kept in one place rather than
  scattered.
- **One shared catalogue.** Every user-visible board string comes from a single
  shared i18n catalogue in the repository. That covers status and lane names,
  labels, tooltips, aria-labels, notifications, errors and empty states. No
  component keeps private strings. Code references keys
  (`namespace:section.element`), never literals.
- **Not translated:** data and machine interfaces. These include member names,
  paths, shell commands, session names, Claude's own output, the terminal
  stream, machine-readable output (`--json`, exit codes), log keys and protocol
  values. Machine-readable output MUST be language-neutral.
- **Data-driven locale set.** A locale is active when its catalogue folder
  exists. Adding a language MUST NOT need a code change. Every active locale
  MUST have full key parity, enforced by an automated test. Text direction,
  plural rules and number/date formats MUST come from locale data. Code MUST
  NOT check for specific language codes.
- **Write with, not after.** A string is not written until its key exists in
  every active locale in the same change. A later "translation pass" means this
  principle was broken.
- **Reuse first.** Search the catalogue before adding a key. One concept gets
  one key. Semantic duplicates are defects.
- **No assembled sentences.** Use named interpolation and locale-aware
  plural/number/date formatting. Never concatenate fragments, because word
  order differs by language.
- **RTL is first-class on the board.**
  - Layout follows the document direction, using logical properties
    (start/end, never left/right).
  - Directional icons mirror.
  - LTR islands are direction-isolated so they cannot scramble the
    surrounding text: paths, commands, member and session names, code,
    numbers with units.
  - The embedded terminal is always LTR and is never translated.
- **Conversation text is never altered.** Rubban MUST NOT reshape,
  reorder, transliterate or translate what users or agents write. Many
  terminals, including browser terminal emulators, cannot lay out RTL text.
  Where Rubban offers a way to type to a session, the spec MUST name a path
  that displays RTL input correctly. Any display-only reshaping MUST NOT
  reach the session, stored data, logs, config or machine-readable output.

#### XI-b. Write for the language, never translate from English

- The source of a string is the **concept**, not the English wording. Each
  locale entry is composed in that language for its reader and surface:
  button, error, heading, help text.
- **One concept, one term, per locale.** Before introducing a term, check how
  the catalogue already words that concept in that locale and reuse it.
- If the author doesn't know the language well enough, escalate: ask the
  maintainer, or brief another reviewer with the concept, the reader and the
  surface. Never guess, and never transliterate.
- **Blocks a merge:** a string known to be wrong, or one that was guessed or
  transliterated.
- **Does not block:** a string composed properly from the concept that no
  native reader has confirmed yet. It is recorded as unconfirmed.
- No automated check may claim to verify meaning. Key parity proves presence,
  not correctness.

### XII. A Board for Every Screen

- The board MUST work from phone width (including a folded and unfolded
  foldable) through laptop to desktop. Every function works by touch. Layout
  is mobile-first.
- Light and dark themes follow the system preference with a manual override.
  Colours, spacing and type come from centralised design tokens, never
  hard-coded per component.
- The board MUST meet WCAG 2.1 AA in every supported locale:
  - keyboard operable;
  - labelled controls;
  - sufficient contrast;
  - session state never conveyed by colour alone (text or icon too).
- The board SHOULD be installable to a phone home screen. It MUST NOT queue
  actions offline or present cached state as live (Principle V). Offline means
  showing that it is offline.

## Platform Constraints

- Targets: macOS on Apple silicon and Ubuntu 26.04 on x86-64, running natively.
  Another platform is supported only once the suite has been measured on it.
  Agents MUST NOT run in containers, because a containerised session cannot
  reach host sessions over native messaging (docs/research.md §3.10).
- The desktop app (a menu-bar / tray app that runs the server and opens the
  board) follows Principles XI and XII wherever it shows text: every string from
  the shared catalogue, in the computer's language when the catalogue has it.
- Rubban is local-first: its core (start, stop, status, attach, board) MUST
  work with no Rubban-operated cloud service. Network reach beyond the host is
  limited to the user's private network.
- One exception to the reach limit: the desktop app MAY ask the project's own
  public release page whether a newer version exists, and download a release the
  user chose to install or that the user's update settings say to download. It
  sends no credentials and nothing about the user, the computer or the
  workspace. It is off until the user turns it on, and turning it off stops
  every such request. The core (start, stop, status, attach, board)
  MUST work the same when the release page cannot be reached.
- Rubban MUST coexist with the user's existing Claude Code hooks and settings.
  Its own hooks are added alongside them, never in place of them.
- Dependencies MUST be few, mature and licence-compatible. Code from
  AGPL-licensed or otherwise incompatible prior art MUST NOT be copied. Ideas
  are fine.

## Development Workflow

- Feature work follows spec-kit: specify → clarify → plan → tasks → implement.
  The plan's Constitution Check MUST list each principle with a pass or a
  justified violation.
- `main` is the protected base branch. Feature work happens on spec-kit
  branches (`NNN-short-name`) cut from `main`.
- No git commit or push without the maintainer's explicit instruction. Work
  finishes with "ready to commit". The one exception is release automation:
  it MAY commit the version bump and changelog to its own release-proposal
  branch, and tag and publish a release when the maintainer merges that
  proposal into `main`. Commit messages follow Conventional Commits
  (`type(scope): description`) and contain no private information
  (Principle X).
- Behaviour that touches principles I, II, IV, VIII, X or XI MUST have
  automated tests proving the rule holds. Keep them few: one or two per
  rule, on the main path, not a case per input. Examples:
  - launch arguments never contain skip-permission flags by default;
  - nothing is written under a member path;
  - every listener requires auth;
  - the secret scan runs;
  - locale key parity holds;
  - no user-visible literals in code.
- A gate (lint, types, secret scan, locale parity) that cannot fail is worse
  than none, because it is trusted. Each gate is shown to fail on a known-bad
  input once, when it is wired, and that proof is recorded in the akhiq
  profile. Tests written for a feature are not re-proven by breaking the code
  on purpose.
- Versions named in a plan (Claude Code, runtimes, libraries) MUST be checked
  against the installed tool or lockfile, or against current upstream release
  data. They are never taken from memory. Dependencies track their latest
  stable release.
- Ambiguity is resolved by asking the user. Architectural choices are
  presented as options, not decided silently.

## Governance

- This constitution overrides every other Rubban practice or document. Where a
  spec or plan conflicts with it, the constitution wins until amended.
- Amendments require the user's approval, a Sync Impact Report at the top of
  this file, and a semantic version bump:
  - MAJOR when a principle is removed or redefined.
  - MINOR when one is added or materially expanded.
  - PATCH for wording.
- Every plan and review MUST check compliance. Unjustified violations block
  completion.

**Version**: 1.10.0 | **Ratified**: 2026-10-19 | **Last Amended**: 2026-12-02
