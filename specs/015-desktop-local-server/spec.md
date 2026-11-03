# Feature Specification: Desktop app — run the local server, start at login, control proxied connections

**Feature Branch**: `015-desktop-local-server`
**Created**: 2026-11-03
**Status**: Draft
**Input**: Maintainer: "build this in desktop apps, your main focus is macos and linux, if Windows
is not much add it too. I want the desktop app to have ability to run a local server and to have
options to start at boot. Ask codex for what options to include of running a local server, and
also to control upcoming proxied connections." The maintainer's own setup, given as a reference
only: Rubban's service listens on a private LAN address of their computer, and a reverse proxy on
another machine of the same network terminates TLS with its own certificate and forwards a DNS
name to it over plain HTTP. "As this code is hosted on github, would be good to have a github
action that builds and increases release versions and also add changelog when we merge into
main … the repo in github is private and non-paid account." Clarifying questions were answered
by an external review (Codex), as the maintainer asked; its answers are recorded in Assumptions.

## Context

### What exists today (MEASURED, 2026-11-03, `main` at 14987ad)

- The service (the board, hook ingest, terminals) runs from `rub up` / `rub serve`, in the
  foreground or detached, one per host behind a lock. With no project it serves the board alone
  (012). Stopping it never stops agents (Constitution VI).
- Its listening addresses (`[listen] host`, `port`) and its trusted reverse proxies
  (`trusted_proxies`, `allowed_origins`) are set only by editing the settings file by hand, and
  apply when the service next starts. Forwarded headers are honoured only from a trusted proxy
  (D-13); there is no way to see which peers are connecting, whether they sent proxy headers, or
  why one was refused.
- Nothing starts Rubban when the user signs in to their computer, and there is no desktop app:
  Rubban runs only from a terminal. D-07 noted a desktop shell as future work.
- The repository has no continuous integration, no release process and no changelog. The Python
  package says `0.1.0.dev0`, the board's package says `0.1.0`.
- The constitution targets macOS on Apple silicon only.

## User Scenarios & Testing *(mandatory)*

### User Story 1 — Run the server from a desktop app (Priority: P1)

The maintainer opens "Rubban" like any other app. A small icon appears in the menu bar (macOS) or
the system tray (Linux). Its menu shows whether the server is running, at which addresses, and
offers Start, Stop, Restart, Open board, Server settings, Open log folder and Quit. Starting the
server starts the board alone: no project, lead or agent starts. Quitting the app leaves the
server and every agent running; stopping the server leaves the agents running.

**Why this priority**: Without it there is no desktop app; everything else hangs off it.

**Independent Test**: Install the built app on a clean account, open it, start the server from
the menu, open the board from the menu, sign in; quit the app and confirm the board still answers.

**Acceptance Scenarios**:

1. **Given** the server is not running, **When** the user chooses Start, **Then** the server starts
   for the board alone and the menu shows it running with the addresses it actually listens on.
2. **Given** the server is running with agents in tmux, **When** the user chooses Stop, **Then**
   the server stops, the menu says so, and every agent session is still running.
3. **Given** the server is running, **When** the user quits the app, **Then** the server keeps
   running and reopening the app shows it running.
4. **Given** the server was started from a terminal (`rub up`), **When** the app opens, **Then** it
   shows that server as running and can stop or restart it (one server per host).
5. **Given** the server fails to start (port taken, invalid settings), **When** the user chooses
   Start, **Then** the menu shows it is not running and why, and offers the log folder.

---

### User Story 2 — Start at login (Priority: P1)

From the app's menu (and from `rub`), the user turns on **Start server at login**. After the next
sign-in to the computer the server is running without opening anything. If the server crashes it
is restarted automatically, but a deliberate Stop is respected. A separate **Open app at login**
shows the menu icon after sign-in.

**Why this priority**: The maintainer's setup needs the board reachable through their proxy at any
time, without a terminal left open.

**Independent Test**: Turn it on, sign out and in (or reboot), confirm the board answers; kill the
server process and confirm it comes back; Stop from the menu and confirm it stays stopped.

**Acceptance Scenarios**:

1. **Given** Start server at login is off, **When** the user turns it on, **Then** the app shows
   exactly what it will register (the command, the file it writes in the user's own start-up
   folder) and the server starts now under that registration.
2. **Given** it is on, **When** the user signs in to the computer, **Then** the server is running
   within 30 seconds, for the board alone.
3. **Given** it is on and the server crashes, **Then** it is restarted, with a back-off, and a
   server that keeps crashing stops being restarted and shows as failed.
4. **Given** it is on, **When** the user chooses Stop, **Then** the server stays stopped until
   Start or the next sign-in.
5. **Given** it is on, **When** the user turns it off, **Then** the registration is removed (only
   the file Rubban wrote) and the running server keeps running until stopped.
6. **Given** the server runs under the login registration, **When** it is stopped, **Then** the
   agents it started keep running.

---

### User Story 3 — Control proxied connections (Priority: P1)

The owner opens **Server settings** (from the app's menu, which opens that page of the board) and
sees every peer that has connected recently: its address, how many requests, when last seen,
whether it sent reverse-proxy headers, what host and scheme those claimed, whether Rubban trusts
it as a proxy, and what happened (served, or refused and why). A peer that sends proxy headers
but is not trusted is flagged. The owner can **Trust as proxy**, **Stop trusting**, **Block** and
**Unblock** a peer, set the board's **public address** (the HTTPS name the proxy serves), require
that proxied requests arrive as HTTPS, and choose whether the board answers **direct and proxied**
connections or **proxied only** (plus this computer).

**Why this priority**: The maintainer reaches the board through a reverse proxy; today that needs
hand-edited settings with no way to see what the proxy actually sends.

**Independent Test**: With the server on a private address, send requests from a second machine
with and without proxy headers; the page lists both peers truthfully; trust one, switch to
proxied only, and confirm the other is refused while the trusted proxy's requests are served
with the forwarded host and scheme.

**Acceptance Scenarios**:

1. **Given** a peer sends requests with forwarded headers and is not trusted, **Then** it is listed
   as "sends proxy headers, not trusted", its claimed host and scheme are shown as claims, and its
   headers are ignored.
2. **Given** the owner chooses Trust as proxy for that peer, **Then** its forwarded headers are
   honoured from its next request, with no restart, and the change is recorded.
3. **Given** a public address is set and a trusted proxy forwards a different host, **Then** that
   request is refused and listed with the reason.
4. **Given** Require HTTPS from the proxy is on and a trusted proxy forwards plain HTTP, **Then**
   the request is refused and listed with the reason.
5. **Given** access is "proxied only", **When** another LAN device connects directly, **Then** it
   is refused (listed with the reason); requests from this computer itself are still served.
6. **Given** the owner blocks a peer, **Then** its requests and live connections are refused, and
   the page warns when the peer is a trusted proxy (everyone behind it is blocked).
7. **Given** any setting here is saved, **Then** sign-in is still required for every request
   (Constitution VIII); these settings never let a request skip it.

---

### User Story 4 — Choose how the server listens (Priority: P2)

In Server settings the owner chooses where the server listens: **this computer only** (default),
**all private addresses of this computer**, or chosen private addresses from a list of the ones
the computer has now (with their interface names), and the port. Addresses that are not private
are never offered. A change is saved and applies when the owner presses **Restart server now**
(or at the next start); the page shows what the server listens on now and what it will listen on
after the restart. If a change could lock the owner out, they are warned first, and the desktop
app (and `rub`) can always put the network settings back to "this computer only".

**Why this priority**: Needed for the proxy setup, but it already works by editing the file; this
makes it safe and visible.

**Independent Test**: Choose one private address and a new port, restart from the page, reach
the board at the new address; then reset from the app's menu and reach it on this computer again.

**Acceptance Scenarios**:

1. **Given** the owner picks addresses and a port and saves, **Then** nothing changes until
   restart, and the page shows "now" and "after restart" side by side.
2. **Given** a restart is requested, **Then** the server restarts in place within 10 seconds and
   agents keep running; if a chosen address cannot be listened on, the page and the app say which.
3. **Given** the owner is on a direct LAN connection and saves a choice that would no longer
   serve that connection, **Then** they are warned and must confirm.
4. **Given** the owner is locked out remotely, **When** they choose Reset network settings in the
   app (or run `rub server reset-network`), **Then** listening returns to this computer only,
   proxy-only access and blocks are cleared, and the server restarts.

---

### User Story 5 — Built apps and automatic releases (Priority: P2)

Merging a change into `main` checks it automatically and keeps a **release proposal** up to date:
the next version (from the kind of changes merged) and the changelog entries. When the maintainer
merges that proposal, a release is created with that version and changelog, and the macOS and
Linux apps are built from exactly that version and attached to it. Everything runs within the
free allowance of a private repository on a free plan.

**Why this priority**: Repeatable, versioned builds are how the apps reach the maintainer's
computers; useful only once the apps exist.

**Independent Test**: Merge a `feat:` change; the release proposal shows a minor bump and the
entry; merge the proposal; a release appears with the changelog and both apps attached, and the
apps report that version.

**Acceptance Scenarios**:

1. **Given** a change is merged into `main`, **Then** the checks run on Linux only and the release
   proposal is created or updated; no app is built.
2. **Given** the release proposal is merged, **Then** a version tag and release are created, the
   changelog file in the repository is updated, and the macOS (Apple silicon) and Linux (x86-64)
   apps are built from that tag and attached with checksums.
3. **Given** a build fails, **Then** the release keeps no partial set of apps and the failure is
   visible on the run.
4. **Given** the apps are installed, **Then** the app and `rub --version` report the released
   version.

---

### Edge Cases

- The server is already running (started from a terminal or at login) when Start is chosen: the
  app says so and does not start a second one.
- Login start is turned on while a server already runs detached: the running one is stopped and
  started again under the registration, after saying so; agents keep running.
- The app is moved or updated after Start server at login was turned on: the registration points
  to a command that no longer exists. The app detects this when it opens and offers to update it;
  `rub autostart status` reports it.
- The menu bar or tray is not available (some Linux desktops show no tray): opening the app opens
  the board instead and says that the tray is unavailable; every action is still reachable from
  the board and `rub`.
- A trusted proxy is on this computer itself: "proxied only" still serves it (it is this
  computer), and the page says that requests from this computer cannot be told apart from it.
- The recent-connections list is shown only to the owner and keeps only connection metadata, in
  memory, a bounded number of peers; it is empty after a restart.
- A peer's forwarded client chain is shown as a claim; only the trusted proxy's own address is
  ever offered for trust, never an address read from a header.
- Two owners change Server settings at the same time: the later save wins and both pages show the
  saved settings on refresh.
- `claude` or tmux is not installed: the server still starts (the board's readiness check reports
  it), as for `rub up` today.

## Requirements *(mandatory)*

### Functional Requirements

**Desktop app (US1)**

- **FR-001**: Rubban MUST ship a desktop app for macOS (Apple silicon) and Linux (x86-64, one
  stated distribution baseline) that shows a menu-bar / tray icon with the server's observed
  state (running with its actual addresses, starting, stopped, failed with reason, unknown).
- **FR-001a**: On macOS, opening the app MUST show an app window holding the board, starting the
  server first if it is stopped (the window says so while it starts, and says if it did not
  start). Closing the window MUST only hide it; opening the app again or clicking its Dock icon
  MUST show it; ⌘Q or Quit MUST quit the app (the server and agents keep running). Started at
  login, the window starts hidden. The window keeps its own sign-in between launches. Its icon is
  the board's. (Maintainer, 2026-11-03: "when I double click it, it should show me the app in
  full … When I click the 'x' it can be minimised, and if I click command+Q it will quit".)
  Linux keeps the tray icon and opens the board in the browser. Only one copy of the app runs;
  opening it again shows its window. A server run by another Rubban install is named as such,
  and the app offers (once per run, and on Server settings) to restart it with its own version.
  The server the app starts gets the user's shell PATH, not launchd's bare one.
- **FR-002**: The app's menu MUST offer Start, Stop, Restart, Open board, Server settings, Open log
  folder, Start server at login, Open app at login, Reset network settings, and Quit. Known gap
  (2026-11-03 review): the Linux `.deb`'s X11 tray backend has no menus, so on Linux clicking the
  icon is Open board (starting the server) and the rest is `rub server` / `rub autostart` until
  a GTK-based backend is bundled.
- **FR-003**: Starting from the app MUST start the service for the board alone, exactly as `rub up`
  with no project; it MUST NOT start any project, lead or agent.
- **FR-004**: Quitting the app MUST NOT stop the server; stopping the server MUST NOT stop agents.
- **FR-005**: The app MUST work with a server started any other way (terminal, login start) and
  MUST NOT start a second server.
- **FR-006**: The app MUST be self-contained: it MUST NOT need the user to install Python or the
  `rub` package; `claude`, tmux and the web terminal stay the user's own installs.
- **FR-007**: Every user-visible string of the app MUST come from the shared i18n catalogue in
  every active locale, shown in the computer's language when the catalogue has it, English
  otherwise (Constitution XI).
- **FR-008**: Where no tray is available, opening the app MUST open the board and say the tray is
  unavailable.

**Start at login (US2)**

- **FR-010**: The user MUST be able to turn Start server at login on and off from the app and with
  `rub autostart on|off|status`; Open app at login likewise from the app.
- **FR-011**: Turning it on MUST register a per-user start-up job in the user's own start-up folder
  (never a system-wide job and never one that runs before the user signs in), show the file and
  command first, and write only that one Rubban-named file; turning it off MUST remove only that
  file.
- **FR-012**: The registered job MUST run the service in the foreground for the board alone, with
  the tool search path the user had when turning it on, and MUST restart it after a crash with a
  back-off and a limit, but not after a deliberate stop.
- **FR-013**: Stopping the job MUST NOT stop agents started by the service.
- **FR-014**: `rub autostart status` and the app MUST report whether the job is registered, points
  to an existing command, and is running.

**Proxied connections (US3)**

- **FR-020**: The service MUST keep, in memory only, a bounded record of recent peers (at most 100
  peers): TCP peer address, request count, first and last seen, whether forwarded headers were
  sent, the claimed forwarded host and scheme, whether the peer is a trusted proxy, and the last
  outcome (served, refused with reason). It MUST NOT keep paths, query strings, cookies,
  credentials, bodies or user names.
- **FR-021**: The owner MUST be able to view that record on a Server settings page of the board,
  refreshed live, with untrusted peers that send proxy headers flagged.
- **FR-022**: The owner MUST be able to trust or stop trusting a peer as a proxy, and block or
  unblock a peer, from that page and from `rub server`; changes MUST apply to the next request
  without a restart. Only a TCP peer's own address is ever offered for trust from the peer list;
  the owner may also type an address to trust (a proxy that has not connected yet).
- **FR-023**: The owner MUST be able to set a public address (an `https://` origin). When set, a
  request through a trusted proxy whose forwarded host (or, when the proxy forwards none, the
  `Host` it sets) differs MUST be refused, and that origin
  MUST be accepted for live connections and terminals.
- **FR-024**: The owner MUST be able to require HTTPS from proxies: a request through a trusted
  proxy that does not report HTTPS MUST be refused.
- **FR-025**: The owner MUST be able to choose access "direct and proxied" (default) or "proxied
  only"; in "proxied only", a direct request from any address other than this computer's own MUST
  be refused.
- **FR-026**: Every refusal of FR-022 to FR-025 MUST apply to page requests and to live-connection
  and terminal upgrades alike, happen before sign-in is checked, reveal nothing about the board,
  and be listed with its reason in the record.
- **FR-027**: None of these settings MAY remove or weaken sign-in on any request (Constitution VIII).
- **FR-028**: Changes to these settings MUST be saved to the service settings file and recorded
  (who, when, what — never the password) in the service log.

**Listening (US4)**

- **FR-030**: The owner MUST be able to choose, on the Server settings page and with `rub server`,
  listening on this computer only, all private addresses, or chosen private addresses from those
  the computer has now, and the port. Public and wildcard addresses MUST NOT be offered and MUST
  be refused (Constitution VIII, D-22).
- **FR-031**: Listening changes MUST apply only on restart; the page MUST show the current and the
  saved-for-restart listening side by side, and offer Restart server now.
- **FR-032**: Restart server now MUST restart the service in place without stopping agents, and
  report addresses that could not be listened on.
- **FR-033**: A save that would no longer serve the owner's current connection MUST warn and need
  confirmation.
- **FR-034**: Reset network settings (app menu, `rub server reset-network`) MUST set listening to
  this computer only, access to "direct and proxied", clear blocked peers, and restart the server;
  trusted proxies and the public address are kept.
- **FR-035**: Changing any Server setting from the board MUST be limited to the owner and need the
  owner's password, as for the danger zone (D-34).

**Releases (US5)**

- **FR-040**: A merge into `main` MUST run the project's checks on Linux and create or update one
  release proposal holding the next version, computed from Conventional Commit types since the
  last release, and the changelog entries.
- **FR-041**: Merging the release proposal MUST tag the version, create the release with its
  changelog, and build and attach the macOS and Linux apps from that tag, with checksums.
- **FR-042**: One version MUST be shared by the Python package, the board and the apps, and shown
  by `rub --version` and the app.
- **FR-043**: The pipeline MUST stay within a free private plan's allowance: apps are built only
  for releases, intermediate files are kept at most one day, and app builds run on the least
  costly runner that can build them.
- **FR-044**: The pipeline MUST run the secret scan (Constitution X) on every merge.

**Platforms**

- **FR-050**: Rubban as a whole (CLI, service, agents in tmux) MUST run on the stated Linux
  baseline as on macOS; behaviour that depends on the platform (opening a file locally, start-up
  registration) MUST use that platform's own mechanism.
- **FR-051**: Windows is out of scope (see Assumptions).

### Key Entities

- **Peer record**: one TCP peer address seen recently; counts, times, proxy-header claims, trust,
  last outcome. In memory, owner-visible, bounded.
- **Access settings**: trusted proxies, blocked peers, public address, require-HTTPS, access mode;
  in the service settings file.
- **Listen settings**: existing `[listen]` host(s) and port.
- **Login registration**: the one per-user start-up file Rubban writes, its command and state.
- **Release proposal**: the next version and its changelog entries, held as a pull request.

## Success Criteria *(mandatory)*

- **SC-001**: From a fresh install, the maintainer starts the server and opens the board from the
  desktop app in under 1 minute, on macOS and on Linux.
- **SC-002**: With Start server at login on, the board answers within 30 seconds of signing in, in
  10 of 10 sign-ins; a killed server is back within 30 seconds.
- **SC-003**: Every peer that connects appears in Server settings within 5 seconds, with a
  truthful trusted / untrusted / blocked state; 0 requests from a blocked or refused peer reach
  the board.
- **SC-004**: The maintainer configures their reverse-proxy setup (trust the proxy, public address,
  HTTPS required, proxied only) entirely from Server settings, without editing a file.
- **SC-005**: A misconfiguration that locks the owner out is undone from the desktop app in one
  action (macOS; on Linux, until the tray has a menu, with `rub server reset-network`).
- **SC-006**: Each release costs at most one macOS build and one Linux build; ordinary merges
  build no apps.
- **SC-007**: Stopping, restarting or quitting the server or the app never stops a running agent
  (0 agents lost across all scenarios above).

## Assumptions

- **Linux tray without a menu (known gap, 2026-11-03 review).** The bundled X11 tray backend has
  no menus (research D4), so on Linux FR-002's menu, FR-010's login toggles and FR-034's app
  action are reached through the board's Server settings page and `rub server` / `rub autostart`;
  clicking the icon opens the board, starting the server if needed. A menu needs a GTK-based
  backend bundled with the app (a follow-up).

Answers from the external review (Codex, 2026-11-03), as the maintainer asked:

- **The desktop app is a menu-bar / tray app that opens the board in the browser**, not an
  embedded window: the board already is the multilingual, RTL, accessible interface, so the
  settings live there, and the app owns only what needs the computer itself (starting, login
  registration, recovery). An embedded window can come later.
- **"Start at boot" means start at sign-in to the computer.** Before sign-in the user's Claude
  sign-in (macOS Keychain) and session environment are not available, and copying credentials to
  get round that is forbidden (Constitution I). Linux "lingering" (start before sign-in) is
  documented as an advanced option, not built.
- **Linux baseline**: Ubuntu 26.04 LTS on x86-64 (also tested on arm64 in a container); other distributions may work, untested.
- **Windows is not included**: Rubban's host side needs tmux and Unix sockets, which native
  Windows lacks, so it is not "not much". Windows browsers already reach the board.
- **Unsigned apps**: the macOS app is not notarised (no paid developer account); the first open
  needs the user's one-time approval, documented. No advice to turn off Gatekeeper.
- **Releases**: batched through a release proposal the maintainer merges, not one release per
  merge, to stay within the free allowance (macOS minutes cost about ten Linux minutes). The
  repository's setting allowing GitHub Actions to open pull requests must be on.
- **A public DNS name is fine; public reachability is not**: the board stays on private addresses
  only; the proxy and DNS are the user's and stay on their private network.
- **Server settings from the board require the owner's password**, as the danger zone does.
- The constitution's Platform Constraints are amended to add the Linux baseline, the desktop app
  is bound by Principle XI like the board, and release automation that commits on merge of a
  maintainer-approved release proposal is recorded as allowed; the maintainer's request for this
  feature is taken as that approval and the amendment is shown for confirmation.
