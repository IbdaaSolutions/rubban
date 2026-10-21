# Board UI contract (007)

The toolbar (005 order): Attach, Terminal, Record, **Files**, **PRs & CI**, **Memory**,
**Partner**, Lock. Each entry is present only when its tool is in `card.tools`. Each opens the
context pane in its mode (wide) or a sheet (phone). The pane's header has a title and Close.

- **Files**:
  - newest first; per path: an icon, the name (LTR), "v2 of 2", size, and an Approved or Needs
    changes badge;
  - older versions are listed, and marked "missing" when not present;
  - tap opens the 004 viewer.

  With the notes tool, the viewer adds a pin layer: tap to place a pin (with the time for
  video, or the page for PDF opened in the pane), then type a note. Below it: the pins list,
  "Send N notes to {{name}}" (disabled with the composer's reason when blocked), and Approved /
  Needs changes toggles.
- **PRs & CI**: rows with #number, title (LTR), the checks state as an icon and word (failing
  names listed), the review state and the age. Opening one goes to a new tab. Footnote: "Read
  through your own gh on this computer. Nothing is sent anywhere new." Error states explain how
  to fix it on the host. Refreshed while open, at most once a minute.
- **Memory**: a list with label, size, age and a "stale" badge. Tap shows the text read-only
  (`pre`, dir=auto), with "first 256 KB" when truncated.
- **Partner**: the button "Open your shell" opens the terminal for the returned card in the
  pane or drawer. The header reads "Your shell, not the agent's".
- **Ask Rubban**: deferred (research W9.11).
- **Project settings → Tools**: a switch for each tool, with help text, and a "Recent changes"
  list.
