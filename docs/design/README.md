# Board design system

The target design for the board. Feature work builds towards it (spec `005-board-layout`).
The layout chosen is the mix recommended in [directions.md](directions.md): **A's three panes
for threads, B's deck as the project view, C's cross-project queue as Home and the phone's
first tab.**

> **Superseded for chrome by 016 (2026-11-04, [D-43](../decisions.md#2026-11-04)).** The board
> now has one collapsible sidebar and one thin session head. The top bar, icon navigation, footer,
> left-pane tabs, bottom tabs, tool strip, context pane and More screen described below and drawn
> in `screens/` and `reference/` no longer exist; their items live in the sidebar's foot menu, the
> session head's menu and the command palette (audit table in
> `specs/016-quiet-board-solid-terminals/spec.md`). The terminal is no longer ttyd in a drawer: it
> is the board's own xterm.js in the session's main area ([D-42](../decisions.md#2026-11-04)).
> Tokens, palettes, states and product rules below still hold. Where a sentence below names a
> removed element it is history of 005 and 010. The screens and reference renderer have not been
> redrawn.

- [`tokens.json`](tokens.json): the 005 reference tokens, the board's `board/src/theme/tokens.css`
  values of that time plus three proposed terminal colours. Superseded for colour by `tokens.css`
  (spec 010, see **Palettes**), which stays the source the board reads.
- [`directions.md`](directions.md): the three directions, their trade-offs, the recommendation.
- [`screens/`](screens/): each direction as a desktop screen at 1440 and 2000 wide, and four phone
  screens in English and Arabic. Project "harbour" and its agents are invented. The intended
  file names are `<direction>-1440.png`, `<direction>-2000.png`, `<direction>-phone.png` (English)
  and `<direction>-phone-ar.png` (Arabic). Bridge has no 1440-wide render yet (see **Screenshot to-do**
  below).
- `screens/sample-*.png`: the chosen design with the **approved additions** (2026-10-20) drawn as
  placeholders in dashed blue outlines, each tagged with the spec that owns it:
  - **005**: agent identity colours, effort, ⌘0–9, the Rate-limited state, tabs, toolbar, status
    bar, footer and icon navigation;
  - **003**: start several members at once;
  - **006**: saved prompts, attach image, Retry, Compact, Restart, Lock;
  - **007**: Files and notes, PRs & CI, Memory, Partner shell, Browser, Ask Rubban;
  - **008**: context, tokens, cost estimate, lines changed and plan usage, research first.

  The `id-*` colour tokens in `tokens.json` are sample values only.

  All screenshots predate the rule that tiles show tool names only (see Product rules, 7). The
  working tile in each one shows tool input such as file names and commands. That is wrong. Fix it
  the next time the screens are rendered. The reference renderer already shows names only.
- `screens/workbench-*.png`, `screens/usage-1440.png`: the workbench (tabs, toolbar, status bar,
  footer, icon navigation, Files and notes, the 009 rub console button) and the 008 Usage page,
  drawn the same way.
- [`reference/`](reference/): the plain HTML/CSS renderer the screens were drawn with
  (`window.Rubban.c.*` components, `window.Rubban.dir.*` screens). Reference only: the board
  rebuilds these as React components and never imports this code.

---

Rubban's board is a pilot's instrument panel for a small team of Claude Code sessions: one per repository, plus a Lead. It is calm and factual, dense but readable, and never pretends to be the session. The three layout directions under **Directions** share every token and component below.

## Product rules the design enforces

1. **The real session is always one action away.** Every thread header, agent tile and live pane carries `SessionControl` (Terminal · Open in Claude app). Label threads as a *record of replies* (`rb-record`), never as "the chat".
2. **Permissions are the owner's.** A `PermissionCard` shows the exact command. Its answers are Allow once, Deny and Answer in terminal. While it waits, the `Composer` and Interrupt are off and each says why. No keyboard shortcut answers a permission.
3. **Phone first, desktop well.** Every view works by touch at 360px (`touch` = 44px targets) and *uses* a 2000px screen with more panes, not wider text.
4. **Arabic and English, RTL and LTR.** Use logical properties only. Paths, commands, model names, agent names and code are `<bdi dir="ltr">` islands. Arabic copy is composed in Arabic.
5. **Accessible.** WCAG 2.1 AA. State is shape + word, never colour alone. Focus ring: 3px `focus`, 2px offset.
6. **Truthful state.** The states are those of spec 005's Display state: Working, Waiting on me, Ready to review, Idle, Stopped, Offline, Stale, Unknown and Starting. Rate-limited is added only from an observed signal (005 FR-015). Each is shown with its source and age. Never guess Idle or done from silence. With no recent signal, show **Stale**.
7. **Tiles show tool names, counts and elapsed time only.** Never tool input (file names, commands, patterns). Rubban does not read Claude Code's transcripts (Principle VI; spec 004 FR-005). A permission card is the one place a command appears, because the owner must answer it.

## Content

- Use sentence case and plain verbs. Address the owner as "you". Never use exclamation marks, emoji or chatty filler.
- Say what happened and where it came from: "Claude Code (PreToolUse) · 4 s ago", "Reply to the lead", "web is working on a request from the lead…".
- When something is unavailable, give the reason in one sentence: "Answer the session's question in the session itself first."
- Agents are named by their folder (`api`, `web`, `studio`). The Lead is "the lead" in English and «القائدة» in Arabic, matching `i18n/`.
- Pull strings from `i18n/`. New strings shown here, such as the Arabic labels for Offline and Stale, are proposals and must reach every locale in the same change.

## Colour

- Use `bg` behind panes and `surface` for panes, threads and cards. Use `raised` for your own messages and strips, and `sunk` for code and disabled controls.
- Set text in `ink` and meta (source, age, role) in `ink-soft`. Dividers are `line`. Control borders are `control-line` (3:1).
- `accent` marks one primary action per view, the selected row and the SessionControl. Its hue depends on the palette (see **Palettes**).
- `attention` means **needs you** and nothing else: permission cards, Needs you counts and bands. Its hue depends on the palette (gold in Ember, orange in Slate, amber in Tide). `error` (coral) means failure and nothing else.
- State colours are `lane-working`, `lane-waiting`, `lane-ready`, `lane-idle`, `lane-offline` and `lane-unknown`. Always place them beside their glyph and word.
- Terminals, command blocks and the video stage use `terminal-bg` / `terminal-ink` in both themes. `terminal-dim`, `terminal-warn` and `terminal-track` are additions this system proposes.

### Palettes (010, 014)

Six palettes, each in light and dark, on one token contract in `board/src/theme/tokens.css`
(the source of truth for every value). `data-palette` on `<html>` picks the palette and
`data-theme` picks light or dark; they are independent. Each user chooses a palette in the
Appearance panel (account menu › Appearance, or the command palette, 014); it is stored with the user and returned by `/api/v1/me` as `palette`.

- **Ember** (default): neutral graphite and paper planes with no hue, so colour that appears
  means something. Orange `accent` marks the brand, the primary action, the active and selected
  item, links and the context meter. **Gold is needs you** (with its flag). Orange never marks state.
- **Slate**: blue-grey planes and a blue accent. **Orange is needs you**, and violet is working, so
  working never collides with the accent.
- **Tide**: the 006 teal palette, adjusted so working is blue and the planes separate.
- **Candy**: a crisp pale canvas with flat bright fills: a sunny yellow primary action with ink
  text, and pink, cyan and lime only for identities and message bubbles.
- **Pop**: Candy without pink: mint for the Lead's messages and a blue focus ring.
- **Matrix** (014): near-black, green-tinted planes and a phosphor-green accent in dark; pale
  "terminal paper" and deep green in light. **Amber is needs you**, working is cyan and ready is
  chartreuse, so no state reads as the green accent.

**Comic style** is a separate choice on top of any palette and theme: `data-comic` on `<html>`,
stored with the user and returned by `/api/v1/me` as `comic`. `board/src/theme/comic.css` adds
ink outlines, hard offset shadows (in each palette's `comic-shadow-color`, a visible mid tone in
dark), bold headings and buttons that press in (no movement under reduced motion). Without it,
every palette has its usual soft shadows and thin lines.

**Cloud halo** (014; labelled "Glow around pop-ups") is a separate effect for floating surfaces, on by default (Appearance ›
Effects), independent of Comic style (Appearance › Style); with both on, floating surfaces glow
instead of taking Comic's hard shadow: `data-halo="off"` on `<html>` turns it
off, stored with the user and returned by `/api/v1/me` as `halo`. A floating surface opts in with
`data-halo-tone`, set from observed state: `tool` (the command palette; the Overlay terminal
while its frame shows) glows in the palette's `accent-fill` and `accent`; `needs` (the Needs you
overlay and inline notices, only while an item waits and the board is online) glows in
`attention`. `board/src/theme/halo.css` draws it as layered shadows mixed from those tokens,
so every palette and mode gets its own halo with no new colours; reading surfaces stay opaque.
The terminal's third position, **Floating** (`data-halo-cloud`), loses its border: its dark ground
fades into a mist with the palette's glow and the text seems to float in the cloud. In Floating the terminal
itself takes the palette's `--terminal-ground` (a curated very dark tint: indigo for Pop and Candy,
petrol for Tide, green-black for Matrix), set on the xterm through the board's same-origin bridge;
the cloud carries two lobes of `accent-fill` and `accent`, pale on a light board. While the window
moves or resizes the blurred layers step aside for a plain ground, so it never flickers. Overlay and
Floating share one opacity setting (Appearance › Terminal window, per device, default 98 %). The halo blooms once (none under
reduced motion) and is not drawn under `prefers-contrast: more` or forced colours.
The halo never carries meaning alone: the flag and the words still say what needs you.

Planes form one ladder, from the frame in: `chrome` (the sidebar and session head since 016;
before it, header, icon navigation, footer, tabs) <
`bg` (reading canvas) < `rail` (rail and side pane) < `surface` (cards) < `raised` (raised
controls). `panel` (the message box) and `strip` (the tool strip under it) sit beside the ladder.
The contrast rules (spec FR-002): each plane step is at least 1.12:1, `line` is at least 1.6:1 on
every plane, and text is AA on all planes. State is still shape + word, and each lane has its own
hue, none in the accent's (except Slate, where the accent is a different hue from needs-you orange).
`board/tests/unit/palettes.test.tsx` reads `tokens.css` and enforces these for every palette and
mode. `prefers-contrast: more` raises `line` to `line-strong` in every palette.

## Deck and team (010)

005 drew the deck in workspace order. 010 (FR-018) orders it by need; the full design is in
`specs/010-palettes-and-phone/plan.md` (**Design: deck**).

- The order is needs-you first, then working, then the rest. Workspace order holds inside each
  group. The team rail keeps workspace order.
- Idle agents with no turn yet fold into one roster row when there are 3 or more. An agent that
  shows a permission-mode badge never folds.
- Each tile is one link to its thread. The terminal and app icons sit outside the link, so a tile
  holds no nested interactive element.
- The needs-you count counts every project's needs-you items (010; since 016 it is the sidebar's
  needs-you group, and a badge on the phone's menu button).
- The permission-mode badge (FR-021, `PermissionModeBadge`) shows any mode other than `default`
  or `plan`, with its source and age. It is display only: nothing in Rubban reads it to press a
  key or switch a mode.
- The terminal has a Docked/Overlay switch (010 FR-019) on split and wide layouts. Since 016,
  **Docked means the session's main area** (one switch from the conversation), not a drawer column.
  Overlay floats the terminal over the session on a background about 92% opaque with a slight blur,
  while the text stays opaque. The choice is per device; the phone is unchanged.
- The wheel, trackpad or a swipe scrolls the terminal's own scrollback directly (016 FR-003; it was
  tmux copy mode in 010 FR-020); the program gets the wheel when it asks for the mouse.

## Phone and touch (010)

The compact thread (`useCompactThread`) is on for the phone layout, for a coarse pointer at any
width, and for a short viewport. The styling uses media queries and the structure uses the hook.

- (010, before 016) The status bar folded to one line. Since 016 the session head is that line and
  the readings, Compact and Restart are in its menu; the context meter surfaces at high use.
- The record notice sits behind an ⓘ button on every layout.
- The composer is one row: saved prompts, attach, an auto-growing box, Send. The reason line shows
  only when there is one.
- (010, before 016) The header and bottom tabs stepped aside while the box had focus and the
  keyboard was open. Both are gone; the one thin session head remains.
- The ⋯ menu and the account menu are bottom sheets (`Modal` `variant="sheet"`).
- The terminal gets a key bar (every key from D-36, including ⇧Tab; 016 kept them all) pinned above the keyboard and a
  text size control (A−, A+). Each key is sent as input through the board's xterm to the terminal the user opened.
- `WhyNote`: on `(hover: none)`, a press on an `aria-disabled` control shows its reason on screen.
- Renderer: the board's xterm uses WebGL when it works and falls back to the DOM renderer. History:
  with ttyd 1.7.7's bundled xterm the default WebGL renderer drew no text at device pixel ratio 2, so
  010 used its DOM renderer (MEASURED 2026-10-21; `specs/010-palettes-and-phone/plan.md`, T033).
  The 016 plan (`specs/016-quiet-board-solid-terminals/plan.md`) asks for a real check at ratios 1
  and 2 and in Safari before the renderer is relied on (not recorded here as done). The
  terminal also ships a symbols font subset so a status line's glyphs draw (016 FR-012).

## Type

- Use IBM Plex Sans with IBM Plex Sans Arabic (`--font-sans`, `--font-ar`), self-hosted in the board build through the `@fontsource` packages (`board/src/main.tsx`), never loaded from a third-party server, and the system monospace for code (`--font-mono`).
- `heading` is the thread name, `title` is a pane title, `body` is message text, `meta` is rows and buttons, and `caption` is labels. In RTL use `body-ar` (line height 1.7).
- The IBM Plex fonts are OFL-1.1, recorded in `docs/dependencies.md` from the installed packages' own licence fields. A release must ship the licence text with the built board (see that file).
- Message text keeps a measure of at most 70ch, start-aligned. Extra width becomes another pane.

## Shape, space, depth

- Use spacing `space-1` to `space-6` (4–32px). Radii: `radius-sm` for controls and rows, `radius-md` for cards, messages and the message box, `radius-lg` for sheets, `radius-pill` for counts and team chips.
- Panes are separated by `line` hairlines. Only floating things (sheets, the sidebar drawer on a phone, the Overlay terminal, menus) get the `shadow` token.
- Mark selection with `accent-soft` plus a `rule`-wide inline-start mark. Never use a coloured left border on a card.

## State glyphs

These are the board's buoyage shapes (`LaneIcon.tsx`): Working is a compass needle, Waiting on me a flag, Ready to review a cone, Idle still water, and Offline a crossed can. This system adds **Stopped** (a circle with a bar) and **Stale** (a dashed clock). Glyphs are `aria-hidden`; the word is the name.

## Iconography

Icons are inline 24px strokes (2px, round caps) drawn for this system: terminal, open-in-app, history, new, interrupt, more, video, search, folder, send and back. Back, send and open-in-app mirror in RTL. The Rubban mark is the board's own `icon.svg` (compass needle inside a ring on deep ink), copied exactly.

## Motion

Use `fast` (120ms) for hover and press and `slow` (180ms) for sheets and drawers, both with `ease`. Everything stops under `prefers-reduced-motion`.

## Components

`StateBadge`, `SessionControl`, `PermissionCard`, `AgentRow`, `AgentTile`, `TeamStrip`, `ThreadHeader`, `Message`, `WorkingLine`, `Composer`, `FileChip`, `FilePanel` and `Terminal` are CSS classes in `reference/rubban-reference.css` (prefix `rb-`). `window.Rubban.c.*` in `reference/rubban-reference.js` renders reference HTML from them, in English or Arabic. The board's React components should match these renderings, not import them.

## What the board builds (005)

Spec `005-board-layout` built the chosen layout: the cross-project queue as Home, the deck as the
project view, three-pane threads, the state glyphs (Stopped, Stale and Rate-limited added), the
session control on every surface, tabs, the toolbar and status bar frames, the footer, the icon
navigation and the phone's bottom tabs and More screen (all of these chrome pieces were removed
by 016, see the note at the top). What another spec owns is absent from the
board, not drawn as a placeholder: the 004 data slots (progress line, file chips and viewer,
Markdown, "From the lead"), 003's project setup, 006's actions (saved prompts, attach, Retry,
Compact, Restart, Lock), 007's panes, 008's usage figures and 009's console.

Differences from these screens that are intended (spec SC-005): agent jumps are Alt/Option+0–9,
since browsers keep ⌘+digits for their own tabs; tiles never show tool input (Product rules, 7);
and the dashed placeholders are not built.

## Screenshot to-do

The screens were renamed on 2026-10-20 to match what each shows (pixel sizes measured with `sips`:
desktop at 1440 is 1460×920, at 2000 is 2050×1140, phone sheets are 1800×920). Still missing:

- Bridge at 1440 wide (`a-bridge-1440.png`).
- Every working tile shows tool input; re-render with the reference renderer, which shows tool
  names only (Product rules, 7).
