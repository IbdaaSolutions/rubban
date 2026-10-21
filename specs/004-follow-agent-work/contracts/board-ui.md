# Board UI contract (004 US3–US5)

- **Progress line**: "Last: {{tool}} · {{count}} tools · {{elapsed}}" (research P5.5). It goes on the thread
  subline, the rail row (truncated) and the deck tile (`tile-last`). The tool is an LTR island.
  When the card is stale, the existing stale text is shown instead.
- **Markdown**: agent replies render through `components/Markdown.tsx`:
  - headings are demoted under the thread's heading level (h1 becomes h4, and so on);
  - lists, emphasis, inline code, code blocks (LTR, horizontal scroll), quotes, tables (in a
    scroll wrapper) and links (new tab);
  - images are never loaded (no third-party fetch, Principle VIII). An image shows its alt text,
    as a link only when its address passes the URL policy (http, https, mailto); with no alt
    text the link shows the address itself (an LTR island). An image with an unsafe or missing
    address shows the alt text alone, or nothing if there is none.

  A "Copy" button on each reply copies the original text. User messages stay plain.
- **File chips** under a reply: icon by kind, file name (LTR island), size. Tap:
  - wide: the context pane switches to the file (video and audio with controls, an image, a
    text preview; other kinds show Download), with a header holding the name, Download, "Open
    in new tab", "Open on this computer" (when `me.local`) and Close (back to the live
    session);
  - phone: a full-screen sheet with the same contents.
- Strings in every locale. 44px targets. axe AA.
