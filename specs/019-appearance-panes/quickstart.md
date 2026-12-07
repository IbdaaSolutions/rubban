# Quickstart: validate 019

## Run

```bash
(cd board && npm install && npx tsc -b && npx eslint . && npx vitest run && npm run build)
uv run python tests/fixtures/board_demo.py --port 8432 --terminal --composer
```

Open `http://localhost:8432/` in a browser. Check once in English and once in Arabic, light and
dark, at 1600px, 1000px and 375px.

## Scenarios

1. **Page** (US1): account menu → Appearance: the page opens at `/-/appearance` with its section
   list; change Theme, the board changes at once; Back returns. Same from the palette (Ctrl+K,
   "Appearance"). Reload stays on the page.
2. **Width** (US2): Full width spreads the thread to the pane; Centred brings the column back.
   Column width Narrow/Wide changes the column; the choice is hidden under Full width.
3. **Sidebar** (US3): drag the edge, reload: kept. Tab to it; arrows, Shift+arrows, Home, End,
   Enter. In Arabic the arrows follow the edge.
4. **Both** (US4): open a project session, press Both: conversation and terminal side by side;
   the direction button stacks them; drag and key the divider; reload: same. Hide the sidebar on a
   narrow window or widen the sidebar until the pane is under about 48.5rem: Both falls back to one place;
   widen again: Both returns as it was. A wide, short window (1440×400, sidebar a drawer) offers no
   Both.
5. **Wide content** (US5): send "show wide" in the demo: the table and long code use the extra width;
   no page scrolls sideways at any width.
6. **Formats** (FR-015a): send "show formats": headings, framed code with language and Copy, coloured
   code, plain diff with marks, no HTML comment, an English table not mirrored in Arabic.
7. **More choices** (US6): Text size Large (board text grows, terminal text does not), Density
   Compact, Reduce motion Always (the halo stops), Message style Plain; reload: all kept. With Larger
   text and the narrowest sidebar, labels truncate (full text on hover or focus) and never overlap. At 768px
   with Larger text the sidebar stays 12rem and the main pane takes the rest. Reset
   layout: sidebar and splits back to defaults, with a status line saying so.
8. **Terminal borders**: split a terminal (016); its border moves by keys with Shift steps and by
   drag, as before.
9. **Touch**: in a touch emulation at 1024px, drag each divider by finger.
10. **Phone**: at 375px the conversation and terminal layout is as before 019 (no handles, no
    Both); the Appearance page works by touch, one column.

## e2e

```bash
(cd board && npx playwright test tests/e2e/board.spec.ts)
```
