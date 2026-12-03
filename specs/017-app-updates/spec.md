# Feature Specification: App updates from public releases

**Feature Branch**: `017-app-updates`
**Created**: 2026-12-02
**Status**: Draft
**Input**: The maintainer wants the app to check for new releases when it opens and update itself,
with settings to manage updates, for both the Python and the Rust apps. Releases are public on GitHub
(`github.com/IbdaaSolutions/rubban`) since 0.1.5, and one release carries both apps (D-44). No token is used.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - The Rust app tells me about a new version and installs it (Priority: P1)

I run the Rust desktop app on my Mac. When it starts, and then once a day, it asks the public release
page whether a newer version exists. If one does, the menu-bar menu and the board say so, with the
version number and a link to what changed. I choose **Install**: the app downloads its own file from
that release, checks it, replaces itself and starts again. My agents keep running, and the board is
back within a minute.

**Why this priority**: This is the request. Rust is where new features land (D-44), and macOS is
where the Rust app runs today.

**Independent Test**: Install an older release, start it, see the notice, choose Install, and confirm
the app restarts on the newer version while every running agent is still running and reachable.

**Acceptance Scenarios**:

1. **Given** update checks are on and the Rust app is older than the latest stable release, **When** it starts, **Then** within
   a minute the menu-bar menu and the board show "Version X is available", with a link to its
   release notes.
2. **Given** an update is shown, **When** I choose Install, **Then** the app downloads only its own
   file, checks it against the release's checksum list, replaces itself, restarts, and reports the new
   version.
3. **Given** agents are running, **When** the app replaces itself and restarts, **Then** every agent
   is still running afterwards and the board shows them as before.
4. **Given** the downloaded file does not match the checksum list, or the new app does not carry the
   expected signature once releases are signed, **When** it is checked, **Then** nothing is replaced,
   the file is deleted, and the notice says the update could not be verified.
5. **Given** the app is already the latest version, **When** it checks, **Then** nothing is shown
   apart from "Up to date" and the time it last checked, in settings.

---

### User Story 2 - I control whether and how updates happen (Priority: P1)

On the board's Server settings page, and in the menu-bar menu, I can turn update checks off. Off means
no request leaves the computer. When checks are on I choose what happens when a new version is found:
only tell me, download it in the background, or download it and install when the app next starts. I
can choose stable releases only or pre-releases too, check now, skip a version I don't want, and see
when the app last checked and what it found.

**Why this priority**: Without settings the check is a call to the internet that the user cannot
stop, which the constitution does not allow (see Constitution amendment below).

**Independent Test**: Turn checks off, restart the app, and observe that no request is made to the
release host. Turn them on with "only tell me", skip the shown version, and confirm it is not offered
again while a later version still is.

**Acceptance Scenarios**:

1. **Given** checks are off, **When** the app runs for a day and is restarted, **Then** it makes no
   request to the release host, and settings show "Update checks are off".
2. **Given** "only tell me", **When** a newer version is found, **Then** nothing is downloaded until I
   choose Install.
3. **Given** "download and install at next start", **When** a newer version is found, **Then** it is
   downloaded and checked in the background, the notice says it will be installed at next start, and
   the next start installs it before the board opens.
4. **Given** I choose "Skip this version" for X, **When** later checks find X again, **Then** X is
   not offered; **When** X+1 appears, **Then** X+1 is offered.
5. **Given** "stable only", **When** the newest release is a pre-release, **Then** it is not offered.
6. **Given** I choose Check now, **When** the check finishes, **Then** settings show the result and
   the time within a few seconds, or a plain reason if the check failed.

---

### User Story 3 - The Python app tells me there is a newer version (Priority: P2)

The Python app gets fixes only (D-44), so it does not replace itself. It checks the same way, follows
the same settings, and when a newer version exists it says so with the right next step for how it was
installed: a download link for the Mac app, the install command for the Linux package, or the upgrade
command for a command-line install.

**Why this priority**: Python users should not be left on an old version without knowing, but
building a full updater into the app being retired is not worth it.

**Independent Test**: Run an older Python app in each install form and confirm the notice shows the
matching next step and a link to the release.

**Acceptance Scenarios**:

1. **Given** the Python Mac app is older than the latest release, **When** it checks, **Then** the
   notice links to the Python Mac file of that release, never the Rust one.
2. **Given** the Python app was installed from the Linux package, **When** a newer version exists,
   **Then** the notice shows the command that installs the newer package.
3. **Given** the Python app was installed as a command-line tool, **When** a newer version exists,
   **Then** the notice shows the upgrade command for that kind of install.

---

### Edge Cases

- **The release host cannot be reached, is slow, or answers with an error or a limit.** Start, stop,
  status, attach and the board work exactly as without updates; the check gives up after a short
  timeout and settings show "Could not check" with the time. The next check happens at the next
  scheduled time, not in a loop.
- **The latest release has no file for this app** (for example a build failed and the release is
  still a draft or partial). Nothing is offered.
- **A version was skipped.** Only that exact version is not offered; any other newer version still is.
- **The installed version is newer than the latest release** (a local build). Nothing is offered.
- **The app cannot write where it is installed** (for example it was copied somewhere only an
  administrator can change). The notice offers the download link instead and says why.
- **The download stops halfway, or the computer sleeps.** The partial file is discarded; the next
  attempt starts again. Nothing is half-replaced.
- **The new version fails to start after replacing.** The previous version is kept until the new
  one has started, and is put back if the new one does not start; the notice says the update was
  rolled back.
- **Two copies of the app are open.** Only one of them checks and installs.
- **Several users share one board.** Only someone allowed to change Server settings can install or
  change update settings; everyone signed in may see that an update exists.
- **The release notes or file names contain unexpected text.** Shown as plain text, never run or
  rendered as markup.

## Requirements *(mandatory)*

### Functional Requirements

**Checking**

- **FR-001**: The desktop app MUST check for a newer release when it starts and then once every 24
  hours while it runs, when update checks are on.
- **FR-002**: A check MUST be one anonymous request to the public release page of the project's own
  repository. It MUST NOT carry a token, an identifier of the user, the computer, the workspace or
  anything else beyond what any client sends to fetch a public page.
- **FR-003**: When update checks are off the app MUST make no request to the release host at all,
  for checking or downloading.
- **FR-004**: A check MUST time out within a short limit and MUST never block, slow or fail start,
  stop, status, attach or the board. A failed check is reported in settings and retried only at the
  next scheduled time or on Check now.
- **FR-005**: The app MUST offer a release only when it is newer than the installed version, matches
  the chosen channel (stable, or stable and pre-release), is not a skipped version, and carries this
  app's own file and the checksum list.
- **FR-006**: Each app MUST recognise only its own file in a release: the Rust Mac app, the Python
  Mac app and the Python Linux package each by their own name pattern.

**Telling the user**

- **FR-007**: When a release is offered, the menu-bar menu and the board MUST show its version, a
  link to its release notes and the actions that fit the app (Install, Skip this version, Later).
- **FR-008**: Release text taken from the release host MUST be shown as plain text only.

**Installing (Rust app on macOS)**

- **FR-009**: The Rust app MUST download only its own file, to a private temporary place, and MUST
  check it against the release's checksum list before using it.
- **FR-010**: Once released Mac apps are signed (D-45), the Rust app MUST also refuse a new app that
  is not signed by the same developer team as the running one. Until then the checksum check alone
  applies, and settings say the update is checked but not signed.
- **FR-011**: Replacing the app MUST keep the previous version until the new one has started, and
  MUST put the previous version back if the new one does not start.
- **FR-012**: Replacing and restarting the app MUST NOT stop, restart or detach any running agent.
- **FR-013**: When the app cannot replace itself (no write access, a failed check), it MUST say why
  and offer the release link instead.
- **FR-014**: With "download and install at next start", the update MUST be installed before the
  board opens on the next start, and only if it was fully downloaded and checked.

**Python app**

- **FR-015**: The Python app MUST follow the same checking rules and settings and MUST NOT replace
  itself. Its notice MUST show the next step for how it was installed: the Mac app's download link,
  the Linux package install command, or the command-line tool upgrade command.
- **FR-016**: On Linux, both apps MUST only notify until a Linux build of the Rust app exists.

**Settings**

- **FR-017**: The board's Server settings page and the menu-bar menu MUST offer: update checks on or
  off; what to do when an update is found (only tell me, download, download and install at next
  start); channel (stable, or stable and pre-release); Check now; Skip this version; and the time and
  result of the last check.
- **FR-018**: Update settings MUST be kept in Rubban's own settings, outside the repository, and
  survive updates and rollbacks; an older version must still start with them in place.
- **FR-019**: Only users allowed to change Server settings MAY change update settings or install an
  update. Any signed-in user MAY see that an update exists.
- **FR-020**: Update checks MUST be off on a fresh install: no request is made until the user turns
  them on. On its first start, the desktop app MUST ask once whether to check for updates
  (Yes / No); the answer sets the setting, and dismissing it leaves checks off. The action
  when found defaults to "only tell me" and the channel to stable. (Maintainer, 2026-12-02.)

**Text and principles**

- **FR-021**: Every string the user sees for updates, on the board and in the menu-bar menu, MUST come
  from the shared catalogue and exist in every locale in the same change (Constitution XI).
- **FR-022**: The constitution MUST be amended before this ships, as below, and the decision recorded
  in `docs/decisions.md`.

### Constitution amendment

Today the constitution says Rubban's network reach beyond the host is limited to the user's private
network. The amendment adds one exception: **the update check and the download of a release the user
chose to install or that the user's update settings say to download, from the project's own public
release page, anonymous and without credentials, which the user can turn off.** Turning it off MUST leave every other behaviour unchanged, and the core
(start, stop, status, attach, board) MUST keep working when the release host cannot be reached.

### Key Entities

- **Release**: a published version of Rubban on the public release page; has a version, whether it is
  a pre-release, release notes, a list of files and a checksum list.
- **App file**: one file in a release for one app and platform (Rust Mac app, Python Mac app, Python
  Linux package).
- **Update settings**: checks on or off, action when found, channel, skipped version, time and result
  of the last check.
- **Pending update**: a downloaded and checked file waiting to be installed, with its version.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: On a Mac running an older Rust app with checks on, a newer stable release is shown
  within 1 minute of start.
- **SC-002**: From choosing Install to the board being back on the new version takes under 2 minutes on
  a normal home connection, and every agent running before is still running after (measured with at
  least 3 agents).
- **SC-003**: With checks off, a day of use plus a restart produces zero requests to the release host.
- **SC-004**: With the release host unreachable, start-to-board time is no more than 2 seconds longer
  than with checks off.
- **SC-005**: A tampered or truncated download is refused in 100% of attempts, and the installed app
  is left unchanged.
- **SC-006**: Every update string exists in every locale; the catalogue parity check passes.

## Assumptions

- Releases stay on the public `github.com/IbdaaSolutions/rubban` release page, with one release per version for
  both apps, file names as today (`Rubban-<v>-macos-arm64.zip`, `Rubban-Rust-<v>-macos-arm64.zip`,
  `rubban_<v>_amd64.deb`) and a `SHA256SUMS` file. The release workflow publishes a release only once
  all files are attached (D-40), so a published release is complete.
- Restarting the server already leaves agents running (desktop docs: "Agents are never stopped");
  that the whole app can be replaced and restarted without touching agents still has to be measured
  on the Rust app.
- Signing and notarising (D-45) is being finished separately; this feature uses it once it lands and
  does not change the release workflow's signing.
- The anonymous request limit of the release host (about 60 an hour per address) is far above one
  check a day plus occasional Check now.
- Python Linux users installed the `.deb`; other Linux forms get the command-line tool hint.
- Rolling back after a failed start is limited to the version just replaced; there is no picker for
  older versions.
- Out of scope: updating Claude Code or tmux, delta updates, Windows, and a server started without
  the desktop app (`rub` on its own), which does not check.
