# Board UI contract (006)

Slots come from 005 (Toolbar, StatusBar, Composer, the rail row (`ThreadList`), AgentTile, TabStrip, queue rows).
Everything here is absent when its precondition is false (005 FR-018). No placeholders.

## Composer

- **Saved prompts row** (above the input; it scrolls horizontally on phones and never wraps
  the page). It shows chips for scope-first prompts, then project prompts, then "+ New". A chip
  is a button: its label, with the text as its accessible description.
  - Tap: insert at the caret (or replace an empty box) and focus the box.
  - Each chip has an edit affordance (a small "⋯" button), which opens the editor.
  - Absent when the composer is disabled in config. Present with only "+ New" when none exist.
- **Prompt editor** (dialog on desktop, sheet on phone). Label and text fields use
  `dir="auto"` (FR-013); the text is never trimmed or altered except for the check.
  - label, text and scope (this member or the Lead, or the whole project; fixed after
    creation);
  - Save, Delete (with a confirm) and Cancel;
  - server errors in place, from the catalogue.
- **Attach image** button (leading, under the input), plus paste and drop into the box.
  - A hidden `<input type=file accept="image/png,image/jpeg,image/gif,image/webp" multiple>`.
  - Each file uploads at once, showing a chip with a thumbnail (object URL), name, size,
    progress and remove (✕). Remove deletes the upload on the service.
  - Over 5, or a refusal, shows the reason on that chip.
  - Send is disabled while any upload is in flight, with the reason "Uploading…".
  - Send with only attachments is allowed.
- **Locked**: the input, chips, Attach and Send are disabled. The block line reads "Locked from
  the board by {{user}} at {{time}}" and offers Unlock.

## Thread record

A user message with attachments shows thumbnail chips after its text: an `<img>` from
`/api/v1/attachments/{id}`, lazy, with a fixed box (no layout shift), its name and size. Tapping
opens the image in a new tab. A Retry message shows the "Retry" tag instead of the text
"continue".

## Retry

Where the display state is Rate-limited and `retry_block_reason` is null:

- the thread notice (005), with the Retry button and the note "Retry sends “continue” to
  {{name}} when you press it. Rubban never retries on its own." plus "The limit may still
  apply.";
- the rail row (`ThreadList`) and the deck tile (AgentTile): a compact Retry button;
- the queue row for rate-limited (Home).

Pressing it shows a pending state, then the result line from the catalogue. The draft is
untouched.

## Status bar (thread)

- **Compact** (icon + label): it opens a confirm, "Send /compact to {{name}}? Claude Code
  summarises the conversation so far to free context." When `compact_block_reason` is set it is
  disabled, with the reason as its title and visible on focus.
- **Restart**: it opens a confirm, "Restart {{name}}? Rubban stops this conversation and resumes
  it with the same settings." When Working, it adds: "The current turn will be cut off." When
  `restart_block_reason` is set it is disabled, with the reason.

Both are absent for a card without a conversation.

## Toolbar

- **Lock / Unlock** (the 005 slot, last): `aria-pressed` reflects the lock. Lock asks for no
  confirm. Unlock asks for none either. Both are recorded and listed in the conversation's
  Timeline ("Locked by {{user}}", "Unlocked by {{user}}").

## Lead room

The Lead room's composer, header and toolbar get the same saved prompts (`lead` scope), Attach,
Lock toggle, lock line and Compact/Restart as a member thread. The lock applies to the Lead's
current conversation.

## Lock marks

A lock glyph, with the text "Locked" for screen readers and a title "Locked from the board by
{{user}} at {{time}}", on:

- the rail row (`ThreadList`), AgentTile, the TabStrip tab and the queue row;
- the thread header subline: "Locked from the board by {{user}} at {{time}}".

The permission card's Allow once and Deny are disabled while locked, with that line;
"Answer in terminal" stays.

## Accessibility and i18n

- Every control has a catalogue label. Disabled controls expose the reason through
  `aria-describedby`.
- Chips and buttons are 44px touch targets on phones.
- Paths, file names and sizes are LTR islands. Times use the locale's formatter.
