# Rubban Constitution — amendment history

The Sync Impact Reports of earlier amendments, newest first, moved here verbatim from the top of
`constitution.md` by amendment v1.11.0. The current report stays at the top of `constitution.md`.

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
