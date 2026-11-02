# Feature Specification: Appearance — cloud halo, a Matrix palette and one place for the look

**Feature Branch**: `014-appearance-halo-matrix`
**Created**: 2026-10-31
**Status**: Draft
**Input**: Maintainer, after reviewing the "AI-age concepts" design canvas (the cloud halo demo and
its palette-aware recipe): "yes build it, properly spec it. And whilst you're at it, give me
matrix like theme please!. and improve the way to manage the colors and theme, currently it
shows in this dropdown menu when I click on the user, could be grouped better right?, and like
the 'comic' tick, the new halo effects can probably be a tickbox too." Earlier in the same
conversation: the halo must "work with the current color pallets defined within the app … so the
effects are dynamic and will adapt and not fixed to the 'perplexity' colors … influenced by the
design but not to copy cat it."

## Context

### What the board does today (MEASURED, 2026-10-31, `main` at 1585a1a)

- **Look choices live in the account menu**, opened from the avatar, stacked between Language and
  the owner's pages: a Theme segmented control (System, Light, Dark), five palette swatches
  (Ember, Slate, Tide, Candy, Pop) and a Comic style tick box with a two-line note. The menu then
  continues with Users, Spaces, Readiness, Danger zone, rub console and Sign out, with no
  grouping between "how the board looks", "this workspace" and "this session". At 1000 px tall
  the menu fills the screen (maintainer's screenshot).
- **Palettes** are colours only, each light and dark, on one token contract checked pair by pair
  for contrast by an automated test (010). Comic style is a separate choice that works with any
  palette. Theme, palette and Comic style are saved per user and apply at once, without reload.
- **Floating surfaces** today use one generic drop shadow: the terminal in its Overlay form (a
  movable window) and its drawer, the command palette, the Needs you overlay and the account
  menu. The Needs you notice that appears above the message box when something arrives in the
  open conversation sits flat in the page.

### The halo, as designed (canvas "Rubban — AI-age concepts", artboards "Cloud halo")

A floating surface appears to rise out of a soft, slowly drifting cloud of light: a wide pale
mist beneath it, a few blurred tints behind it and a thin light rim on its edge. (The canvas
drew the surface as frosted glass; the board keeps reading surfaces opaque, FR-007.) It has **no colours of its own**: what the surface is showing picks one of the active
palette's colours, and light or dark decides how it glows. The maintainer approved this
direction and asked for it to be built.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Floating things rise out of a cloud that means something (Priority: P1)

A user opens the terminal in its Overlay form, presses the command palette, or a permission
request arrives in the conversation they are reading. Each of these appears with a soft halo
around it, tinted by what it is: the palette's main colour for an open terminal or a summoned
tool, the palette's "needs you" colour while something is actually waiting on them. The halo blooms as
the surface appears and then settles. In a calm moment it is barely noticed; when
something needs the user it is noticed from across the desk.

**Why this priority**: It is the feature the maintainer asked to build, and the halo carries
meaning (needs you vs live), which serves the board's purpose rather than decorating it.

**Independent Test**: With the halo on, open the Overlay terminal, the command palette and a
Needs you item in each of the six palettes, light and dark; each shows a halo in that palette's
own colours, amber-family only for needs you.

**Acceptance Scenarios**:

1. **Given** the halo is on and the palette is Ember dark, **When** the user opens the terminal
   in Overlay form, **Then** the window rises in with a halo tinted by Ember's main colour, and
   the terminal's own text and colours are unchanged.
2. **Given** the halo is on, **When** a permission request arrives in the conversation the user
   has open, **Then** the Needs you notice above the message box appears with a halo in the
   palette's needs-you colour, and its flag glyph and words still say what it is.
3. **Given** the halo is on in any palette, **When** the user switches palette or light/dark
   with a halo-bearing surface open, **Then** the halo re-tints at once to the new palette with
   no reload.
4. **Given** the user's system asks for reduced motion, **When** a surface with a halo opens,
   **Then** the halo appears at once: no bloom, no rise.
5. **Given** the user's system asks for more contrast or uses forced colours, **When** a surface
   opens, **Then** no halo is drawn and the surface keeps a clear solid edge.
6. **Given** the halo is on, **When** the user opens the terminal in Overlay form, **Then** it
   has no visible border or panel edge: the terminal's dark ground continues past its box as a
   dark mist that fades into the board, tinted at its rim by the palette, so typed text appears
   to flow in a cloud. The text area itself stays on the terminal's solid dark ground (unchanged
   contrast), and its title, move, resize and close controls stay usable.
7. **Given** the Overlay terminal is opening, off or failed to connect, **When** it shows its
   notice, **Then** it has no halo; the halo appears once the terminal frame is shown. The
   terminal's glow is the tool tint and never claims the session is healthy (its state stays in
   words and glyphs).
8. **Given** the Needs you overlay shows an item that was answered elsewhere, expired, or a reply
   already read, or the board is offline, **When** the user looks at it, **Then** it has no
   needs-you glow.

---

### User Story 2 - One clear place to choose how the board looks (Priority: P1)

A user wants to change the colours. They open their account menu and see one "Appearance" entry
that already says what is chosen (for example "Pop · Light · Comic style"). It opens a panel
grouped into **Theme** (System, Light, Dark — System says which it is now, e.g. "System · now
Dark"), **Colours** (the palettes, each with its fixed three-colour chip and name) and **Effects**
and two more groups: **Style** (Plain or Comic style) and **Effects** (a
"Glow around pop-ups" tick box, the Cloud halo), plus **Terminal window** (opacity). A small live **preview** at the
top shows a sample tool card and a sample needs-you notice in the current choices, so the user
can judge a palette and the halo without leaving the panel. Every choice applies at once and is
saved. The account menu itself becomes short and grouped:
preferences, the workspace's pages (owners), tools, and Sign out.

**Why this priority**: The maintainer called out the current menu directly; adding a sixth
palette and a second effect to it would make it worse.

**Independent Test**: From the account menu, open Appearance, change mode, palette and both
effects by mouse, keyboard and touch on a desktop and a phone; each change applies immediately,
survives a reload, and the account menu fits a 390 × 844 phone without scrolling for a
non-owner.

**Acceptance Scenarios**:

1. **Given** the account menu is open, **When** the user reads it, **Then** it shows Language, an
   Appearance entry with a summary of the current choices, the owner's workspace pages under
   their own heading (owners only), tools, and Sign out — and no palette swatches or theme
   controls inline.
2. **Given** the Appearance panel is open, **When** the user picks a palette, **Then** the board
   re-colours at once, the chosen palette is marked with a check and its name (never by colour
   alone), and the account menu's summary reflects it.
3. **Given** a phone, **When** the user opens Appearance, **Then** it opens as a bottom sheet that
   works by touch with 44 px targets, and closing it returns to where they were.
4. **Given** a saving failure (including being offline), **When** the user changes a choice,
   **Then** it still applies now, the panel says which kind of choice was not saved and offers
   Try again, and the note survives closing and reopening the panel until a save succeeds.
5. **Given** the command palette, **When** the user types "appearance", **Then** they can open
   the Appearance panel from it, and closing the panel returns focus to where they were.
6. **Given** the board in Arabic (RTL), **When** the user opens the menu and the panel, **Then**
   every label, group name, note and the summary read in Arabic, notes wrap rather than cut, and
   the layout mirrors.

---

### User Story 3 - A Matrix palette (Priority: P2)

A user picks **Matrix** under Colours. In dark mode the board turns to near-black planes with
phosphor-green text accents, like a classic terminal; in light mode it reads as green ink on
pale "terminal paper". Needs you stays clearly distinct from the green, state still reads by
glyph and word, and the halo glows green for live surfaces.

**Why this priority**: Requested by name; it is one more palette on an existing contract, so it
lands after the panel that has room for it.

**Independent Test**: Choose Matrix light and dark; every token pair meets the same contrast
rules every other palette meets; the swatch previews it; it is saved and restored.

**Acceptance Scenarios**:

1. **Given** Matrix dark, **When** the user reads a conversation, **Then** body text, meta text,
   lines, controls and state colours meet the same contrast checks as every other palette.
2. **Given** Matrix, **When** something needs the user or is ready to review, **Then** the
   needs-you colour is not a green, and the ready colour is a clearly different hue from the
   green accent (state never reads as "the accent").
3. **Given** a user saved Matrix, **When** they open the board on another device, **Then** it
   opens in Matrix.
4. **Given** an older board version that does not know Matrix reads a saved "matrix",
   **Then** it falls back to the default palette rather than failing.

---

### User Story 4 - Turning the halo on or off (Priority: P2)

A user who finds motion or glow distracting unticks **Glow around pop-ups** in Appearance › Effects.
Floating surfaces return to the plain shadow. The choice is saved like Comic style.

**Why this priority**: The maintainer asked for it to be a tick box; it also respects users who
prefer a quieter board.

**Independent Test**: Untick, reload, open the Overlay terminal: no halo. Tick: halo returns.

**Acceptance Scenarios**:

1. **Given** Cloud halo is unticked, **When** any floating surface opens, **Then** it shows the
   plain shadow it has today.
2. **Given** Comic style and the halo are both on, **When** a floating surface opens, **Then** the
   board is drawn in Comic style and that surface shows the halo instead of Comic's hard shadow.
3. **Given** the system asks for less motion or more contrast, **When** the user opens
   Appearance, **Then** the Cloud halo note says the halo is drawn still, or hidden, because of
   the system setting.

### Edge Cases

- **Unknown saved values**: a palette saved by a newer board (unknown here) falls back to the
  default; an absent halo choice from an older service counts as the default.
- **Many surfaces at once**: a Needs you notice arriving while the Overlay terminal is open —
  each keeps its own halo; the halo is soft enough that two together do not glare.
- **Phone**: the terminal opens as a full-screen sheet on a phone and the Docked terminal sits in
  the layout; neither floats, so neither has a halo. Only floating surfaces glow.
- **Notices in a scrolling stack**: several Needs you notices above the message box sit in their
  own scrolling frame; their glow stays inside that frame and never covers the message box.
- **Weak devices or no frosted-glass support**: the halo is drawn without any effect the browser
  lacks, and a plain shadow is a valid fallback; drift pauses while a surface is moved or
  resized and while the page is hidden.
- **Focus origin gone**: if what opened the Appearance panel no longer exists when it closes
  (the account menu closed), focus goes to the account button.
- **Printing or screenshots for docs**: the halo is decorative; nothing it shows is information
  that is not also in words.
- **RTL**: the halo is symmetrical and needs no mirroring; the Appearance panel's layout follows
  the document direction.
- **Terminal**: the terminal stays LTR, dark in every palette, and its colours are never tinted
  by the halo.

## Requirements *(mandatory)*

### Functional Requirements

**Halo**

- **FR-001**: The board MUST draw a halo (a mist beneath, soft tints behind, a light rim) around
  these floating surfaces when Cloud halo is on: the terminal in its Overlay window form, the
  command palette, the Needs you overlay, and each Needs you notice that appears in the open
  conversation. Docked terminals, phone full-screen sheets, menus and other dialogs keep their
  plain look.
- **FR-001a**: The terminal MUST offer a third position, **Floating**, beside Docked and Overlay
  (split and wide layouts; per device like the others). Floating is a *cloud terminal*, whatever the
  effect chosen: no
  border or divider lines; its terminal ground extends beyond the box as a solid band that then
  fades out (a dark mist), with the tool tint glowing beyond it; the head's controls stay visible
  and operable. Text and the cursor stay on the terminal ground, which the maintainer asked to be
  very slightly see-through (FR-001b's opacity; text stays AA) — the one exception to
  FR-007's opaque rule. Under more contrast or forced colours it
  falls back to the bordered window. Overlay keeps its bordered window (with the ordinary halo
  glow when the halo is chosen).
- **FR-001c**: In Floating the terminal's own ground MUST take a per-palette very dark tint (one
  token per palette, terminal text and dim text AA on it), the cloud MUST carry the palette's colours
  (pale on a light board), and the cloud MUST NOT flicker while the window moves or resizes.
- **FR-001b**: The Overlay and Floating terminal's opacity MUST be its own setting (Appearance ›
  Terminal window, 80–100 %, default 98 %, saved on the device), applied to both positions; Docked
  and the phone sheet stay solid, and more contrast or forced colours force it solid.
- **FR-002**: The halo MUST take every colour from the active palette's existing colour tokens;
  it MUST NOT define colours of its own beyond neutral transparency.
- **FR-003**: Each halo-bearing surface MUST declare a meaning from observed state, and the
  meaning MUST choose the tint: *tool* (command palette; Overlay terminal while its frame is
  shown) uses the palette's main action colour and claims nothing about session state; *needs
  you* (Needs you overlay and notice, only while the board is online and the item still waits on
  the user) uses the palette's needs-you colour. A surface with no current meaning (a terminal
  showing a notice; an item answered elsewhere, expired or a read reply; anything while offline)
  MUST show no needs-you halo. No other surface may use the needs-you tint.
- **FR-004**: In dark mode the halo MUST glow (light added over the background); in light mode it
  MUST read as a soft tinted cloud on the page, never a grey shadow.
- **FR-005**: The halo MUST bloom in as its surface appears (under 1.2 s). It MAY then drift
  slowly (cycles of 10 s or more); a still halo is valid. Under reduced motion it MUST be still
  and appear without bloom.
- **FR-006**: The halo MUST NOT be drawn when the system asks for more contrast or uses forced
  colours. Under Comic style the halo replaces Comic's hard shadow on the surfaces of FR-001.
- **FR-007**: The halo MUST NOT change any text, glyph, control, focus ring or terminal colour,
  MUST NOT carry information that is not also in words, and MUST NOT make any reading or control
  surface translucent: what the user reads sits on an opaque palette surface.
- **FR-008**: The halo MUST use a small fixed number of soft layers per surface, never animate
  its blur, pause any drift while its surface is moved or resized and while the page is hidden,
  and degrade to the plain shadow where the browser cannot draw it.
- **FR-009**: A halo inside a scrolling frame (the Needs you notice stack) MUST stay within that
  frame and MUST NOT cover the message box or the conversation.

**Appearance panel and account menu**

- **FR-010**: The account menu MUST replace its inline theme, palette and Comic style controls
  with one Appearance entry showing a short summary of the current theme, palette and effects.
- **FR-011**: The Appearance panel MUST group its choices under labelled groups: Theme,
  Colours, Style, Effects and Terminal window (not on a phone, where the terminal is always a
  solid sheet). Style MUST be a choice of Plain or Comic style (the whole board), and Effects a
  Cloud halo tick box (floating surfaces), each with a short note that wraps; both may be on, and
  then floating surfaces show the halo instead of Comic style's hard shadow (maintainer,
  2026-10-31, after trying them as one choice). Theme's System option MUST say which mode is in effect now, and update when the
  system changes.
- **FR-012**: Each palette option MUST show its fixed three-colour chip and its name; the chosen
  one MUST be marked by a check and its pressed state, never by colour alone.
- **FR-012a**: The panel MUST show a live preview (a sample tool card and a sample needs-you
  notice) drawn in the current mode, palette and effects, updating as choices change.
- **FR-012b**: The Cloud halo option's note MUST state when the halo is not shown as chosen and
  why: drawn without its bloom because the system asks for less motion; hidden because the system
  asks for more contrast.
- **FR-013**: Every choice in the panel MUST apply at once without reload and be saved to the
  user, keeping today's one-write-at-a-time ordering. A failed save (including offline) MUST be
  reported per kind of choice, offer Try again (resending the current choices), persist across
  closing and reopening the panel, and clear only when that choice is saved. Nothing is queued
  for later.
- **FR-014**: On a phone the panel MUST open as a bottom sheet (respecting safe areas and short
  landscape screens); on wider screens as a dialog. It MUST be fully keyboard operable; Escape closes
  only the panel; on close focus returns to what opened it, or to the account button
  if that is gone; and it meets WCAG 2.1 AA, including at 200 % zoom.
- **FR-015**: The account menu MUST group its remaining entries: preferences (Language,
  Appearance), the workspace's pages (owners only, under a heading), tools (rub console when
  offered), and Sign out last.
- **FR-016**: The command palette MUST offer "Appearance" so the panel can be opened from it.
- **FR-017**: Settings entries elsewhere (icon navigation, phone More) that open the account
  menu today MUST keep doing so.

**Matrix palette**

- **FR-020**: The board MUST offer a sixth palette, Matrix, light and dark, on the same token
  contract as the other five, passing the same automated contrast checks.
- **FR-021**: Matrix's needs-you colour MUST NOT be a green, and its working, ready, needs-you and
  error colours MUST each differ in hue from its accent and from each other, as the other
  palettes require.
- **FR-022**: The service MUST accept and store Matrix as a palette; an unknown palette value
  sent to the service MUST still be refused.

**Saved choice**

- **FR-030**: The Cloud halo choice MUST be saved per user beside Comic style, default on, and be
  returned with the user's other preferences; an older service that does not return it MUST be
  treated as on.
- **FR-031**: Existing users' saved palettes, themes and Comic style MUST be kept unchanged by
  the upgrade.

**Language**

- **FR-040**: Every new string (Appearance, group names, Matrix, Cloud halo and its notes, the
  summary, the command palette entry, the menu headings) MUST be added to every active locale in
  the same change, composed for each language.

### Key Entities

- **User appearance preferences**: mode (system, light, dark), palette (one of six), Comic style
  (on/off), Cloud halo (on/off). Saved per board user. Terminal window opacity (80–100 %, default 98 %) is saved per device.
- **Halo meaning**: the reason a floating surface glows — *live* or *needs you* — which picks the
  tint from the active palette.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: In all 12 palette × mode combinations, the four kinds of halo-bearing surface show a halo
  whose tint comes from that palette (verified by switching with each surface open).
- **SC-002**: All six palettes, light and dark, pass the existing automated contrast checks with
  no new exceptions.
- **SC-003**: A non-owner's account menu fits a 390 × 844 phone screen without scrolling; an
  owner's needs at most one short scroll.
- **SC-004**: A user can change palette from a closed menu in 3 actions or fewer (open menu,
  Appearance, palette).
- **SC-005**: With Cloud halo on, a scripted 30-second run (typing into the Overlay terminal and
  scrolling a long conversation at desktop width; scrolling only at 390 px, where the terminal is a
  sheet) records at most one more long frame (over 50 ms) than the same run with the halo off.
- **SC-006**: No new user-visible string is missing from any locale (key parity check passes),
  and the Arabic entries are composed in Arabic and recorded as unconfirmed until a native reader
  confirms them.
- **SC-007**: With reduced motion on, nothing in the halo moves.
- **SC-008**: In every palette and mode, text and controls on a halo-bearing surface keep the
  same contrast they have with the halo off.

## Assumptions

- The halo defaults **on** for new and existing users; it is subtle, motion respects system
  settings, and the tick box turns it off.
- "Matrix-like" means a **colour palette** (near-black and phosphor green, or pale terminal paper
  and deep green), like the other palettes. Fonts, falling-glyph animation and sounds are not part
  of a palette and are out of scope here.
- Comic style (the whole board) and the halo (floating surfaces) are independent; with both on,
  floating surfaces glow instead of taking Comic's hard shadow.
- External review (Codex, 2026-10-31) shaped FR-003, FR-007–FR-009, FR-012a/b, FR-013, FR-014,
  FR-021, SC-005 and SC-008; its suggestion to drop a glow limit on simultaneous surfaces and to
  allow a still halo was taken.
- Menus (the account menu itself, small pop-up menus) and modal dialogs other than those named in
  FR-001 keep the plain shadow, so the halo stays rare and meaningful.
- The design canvas is the visual reference; exact blur sizes and opacities are tuned in
  implementation within FR-004/FR-005.
- Language choice stays in the account menu (it is not part of how the board looks).

## Out of Scope

- A summon bar that floats outside the browser when the board is minimised (needs a desktop
  shell the board does not have).
- Other ideas from the concept canvas (fleet weather, fog of staleness, tide chart,
  constellation, while-you-were-away, hold-to-talk).
- Per-project or per-device appearance; preferences stay per user.
