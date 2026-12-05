# Feature Specification: Update progress and release notes

**Feature Branch**: `018-update-progress-notes`
**Created**: 2026-12-03
**Status**: Draft
**Input**: "Improve the update process so that it shows update progress and release notes, so that
when clicked they show in an overlay with a link to open the GitHub release page if required."
Builds on [017 app updates](../017-app-updates/spec.md).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - I can see how far an update has got (Priority: P1)

While the Rust app downloads and installs an update, the owner sees how far it has got. On Server
settings that means a bar with the percent and the size, then the step it's on. Everyone signed in
sees the same percent on the board's update notice. The tray's Updates item shows it too. Today
these places only say "Downloading…" or "Installing…".

**Independent Test**: with checks on and an update offered, choose Install. The bar in Server
settings, the notice and the tray all move from 0% to 100%, then name the checking and installing
steps, and stop when the app restarts or the install fails.

**Acceptance Scenarios**:

1. **Given** a download in progress, **When** Server settings is open, **Then** a bar shows the
   percent and "x MB of y MB", updated at least every 3 seconds.
2. **Given** the download has finished, **When** the file is being checked and unpacked, **Then**
   the bar has no percent and names that step.
3. **Given** the size is unknown, **When** downloading, **Then** the bar shows the bytes received
   without a percent.
4. **Given** the download fails or is stopped, **Then** the progress disappears and the failure is
   shown as in 017.
5. **Given** a download in progress, **Then** the board notice and the tray's Updates item show
   the percent.

### User Story 2 - I can read what's in an update before installing it (Priority: P1)

Wherever the offered version is shown (the board notice and Server settings), its release notes
open in an overlay on the board. The overlay has a link that opens the release page on GitHub.

**Independent Test**: with an update offered, click "Release notes" in the notice or in Server
settings. An overlay shows the notes of that release, formatted, with "Open on GitHub". Escape or
Close closes it.

**Acceptance Scenarios**:

1. **Given** an offer whose release has notes, **When** "Release notes" is clicked, **Then** an
   overlay shows them formatted, scrollable, with the version in its title.
2. **Given** the overlay is open, **When** "Open on GitHub" is clicked, **Then** the release page
   opens in a new tab.
3. **Given** an offer whose release has no notes, **Then** the overlay says there are none and
   still offers the link.
4. **Given** notes longer than the limit, **Then** the overlay shows the first part and says the
   rest is on GitHub.
5. **Given** the notes contain HTML, scripts, images or links of other kinds, **Then** none of
   that runs or loads. HTML shows as text, images show as links, and only http, https and mailto
   links work.

### Edge Cases

- A state file written by 0.1.6 has no notes or progress fields. It still reads, and the overlay
  says there are no notes.
- The Python app (notify only) records notes too. It never downloads, so it shows no progress.
- Quitting during a download leaves no stale progress (017 already clears the install record).
- The notice is polled once a minute. While an update is in progress, or a request waits for the
  desktop app, it polls every 3 seconds, so the percent moves. In the tab where Install was chosen
  it learns at once. Another user's notice can take up to a minute to start showing the percent
  (also when its poll lands in the instant between the desktop app taking the request and writing
  its first progress).
- While the download is checked and unpacked, nothing is installed yet. The notice and the tray say
  the update is being got ready, never "installing", until the swap starts.
- Notes are the release's own text, in the language it was written in. They are not board strings
  and aren't translated.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: While downloading, the desktop app records the bytes received and the expected size.
  It writes them to the state file at most twice a second, plus once at the end.
- **FR-002**: The desktop app records the step it's on. While downloading that is `download`.
  After the download it is `verify`, then `unpack`, then `check` (bundle id, version, signature,
  team). While installing it is `swap`, then `restart`.
- **FR-003**: Server settings shows a progress bar for the update in progress. The percent and the
  sizes show when known, and the step name always shows. The board notice shows the percent, and
  so does the tray's Updates item.
- **FR-004**: The check keeps the offered release's notes (the API's `body`), at most 32 KB of
  UTF-8. Longer notes are cut at a character boundary and marked as cut. No extra request is made:
  the notes come in the same answer as the release list.
- **FR-005**: The updates route returns the notes and the cut flag with the offer, to every
  signed-in user, as it already does the version.
- **FR-006**: "Release notes" in the notice and in Server settings opens an overlay. It uses the
  board's one Modal and the existing safe Markdown renderer. It has a link to the release page
  (the existing `notes_url` check: only the project's own release pages).
- **FR-007**: Every new board and tray string is in every locale (Constitution XI).

### Key Entities

- **Offer** (017) gains `notes` (text or null) and `notes_cut` (bool).
- **Install record** (017) gains `step` (one of the FR-002 words or null), plus `done` and `total`
  (bytes, or null).

## Success Criteria *(mandatory)*

- **SC-001**: During a real download, the percent shown on Server settings is never more than 3
  seconds behind.
- **SC-002**: The notes of an offered release can be read without leaving the board, in 1 click
  from the notice.
- **SC-003**: No HTML in the notes runs and no image in them loads (an existing Markdown test
  covers the renderer).

## Assumptions

- The notes of the offered release only. A user several versions behind follows the link for the
  ones in between.
- The board's existing Markdown renderer is safe for release text, because it is already used for
  agent replies, which are less trusted.
- No constitution change is needed. The notes come in the answer 017 already allows, and the board
  loads nothing from them.
