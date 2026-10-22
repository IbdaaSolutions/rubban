# Research: Follow agent work, US3–US5 (004)

Code facts were read on 2026-10-21 (shared branch `006-session-actions`). US1 and US2 are parked
(see spec, Clarifications).

## P1 — Progress from existing observations (US3)

- **Fact (MEASURED, code)**:
  - PreToolUse is ingested as `tool_started` and PostToolUse as `tool_completed`, each with
    `detail.tool_name` (`ingest.py` KINDS, detail allow-list).
  - `live.turn_started_at(card, obs)` finds the current turn's `prompt_submitted`.
  - Staleness is `STALE_TOOL` (120 min) while a tool runs, otherwise `STALE_WORKING` (30 min)
    (`state.py`).
  - Tool input is never forwarded (`hookfwd.envelope`).
- **Decision**: `live.progress(card, obs, now) -> {tool, count, since, running} | None`:
  - it applies while the turn is open (the same rule as `turn_started_at`);
  - `count` = the `tool_started` observations after the turn's prompt;
  - `tool` = the newest `tool_started`'s tool name;
  - `running` = whether that tool has no matching later `tool_completed`;
  - `since` = `turn_started_at`.

  When the card is stale, the board shows "stale" with the age, never "running"
  (Principle V). Nothing new is stored, and progress is gone when the turn ends.
  PostToolUseFailure is not registered and is not needed: a failed tool still had a
  `tool_started`.
- **Board**:
  - the thread header subline, the rail row and the deck tile show "Running {{tool}} · {{count}}
    tools · {{elapsed}}", or "{{count}} tools · {{elapsed}}" between tools;
  - the tool name is an LTR island and is never translated;
  - elapsed comes from the service clock (`serviceNow`).

## P2 — Markdown (US5)

- **Fact (MEASURED, npm registry, 2026-10-21)**: `react-markdown` 10.1.0 (MIT, last published
  2025-03-07) and `remark-gfm` 4.0.1 (MIT, 2025-02-10). Both are latest stable and support React
  19 (peer `react >= 18`).
- **Decision**: `components/Markdown.tsx` wraps `react-markdown` with:
  - `remarkPlugins=[remarkGfm]`;
  - `skipHtml` (raw HTML is dropped, never rendered; the text of an HTML tag is not shown
    either, which is react-markdown's safe default);
  - `urlTransform`: http, https and mailto only, anything else becomes `""`, so the element is
    rendered as text without an href;
  - `components`:
    - `a` opens in a new tab with `rel="noopener noreferrer"`;
    - `code` and `pre` get `dir="ltr"` (an LTR island);
    - `p`, `li`, headings and `blockquote` get `dir="auto"`, so each paragraph takes its own
      direction;
    - `img` is rendered as a link, never loaded, so no third-party fetch (Principle VIII);
    - `table` sits in a scroll wrapper.
  - Agent replies only (clarify). The owner's messages stay plain text.
- **Copy fidelity**: rendering changes no characters of the stored reply (XI). A "Copy reply"
  button copies the original text. Selecting rendered text copies the visible text, which is
  the browser's behaviour.
- **Licences**: recorded in `docs/dependencies.md`.
- **Alternatives**: markdown-it plus DOMPurify with innerHTML was rejected because it adds an
  HTML sink. An in-house renderer was rejected: tables and nested lists are error-prone.

## P3 — File references (US4)

- **Detection** (`service/files.py: references(text, root) -> list[FileRef]`), when a reply is
  served, never stored:
  - tokens: backtick spans, plus whitespace-separated words that contain `/` or end with a
    known extension. Trailing punctuation `.,;:)]}'"` is trimmed. At most 50 candidates per
    reply;
  - absolute paths must lie under the root. Relative ones are joined to the root;
  - the root is `live.launch_path(...)` for the reply's launch: the member folder, its separate
    copy, or the lead's folder. Each candidate is resolved with `os.path.realpath`, and must be
    an existing regular file whose real path is inside the root's real path.
    `FileRef = {path (as written), rel (relative to root), size, kind}`, with `kind` ∈ {video,
    audio, image, pdf, text, other} from the extension, then checked by magic bytes when served.
- **Serving** (`GET /api/v1/files?conversation=<id>&path=<rel>`, BOARD_READ, project target):
  - the root comes from the conversation's launch (or folder);
  - a fresh realpath plus a containment check on every request;
  - opened with `O_NOFOLLOW` on the final component after resolving;
  - `fstat` must show S_ISREG;
  - streamed in 64 KiB chunks;
  - `Range: bytes=a-b` gives 206 (one range only);
  - headers: `nosniff`, `Cache-Control: no-store`, and CSP `default-src 'none'; img-src 'self';
    media-src 'self'; sandbox`;
  - inline only for video, audio, raster images (png/jpeg/gif/webp/avif), PDF and plain text,
    each verified by magic bytes, or for text by UTF-8 decoding of the first 1 MB;
  - SVG and HTML are always `attachment` with `text/plain`. Anything else is
    `application/octet-stream`, `attachment`;
  - a refusal is 404 `not_found` and never echoes the path (SC-003).
- **Text preview**: `GET … &preview=1` returns at most 1 MB as JSON `{text, truncated}`. The board
  shows it in a `<pre dir="auto">`, read-only.
- **Open on this computer** (`POST /api/v1/files/open`, body `{conversation, path}`, SESSION_TYPE,
  CSRF):
  - accepted only when `request.client.host` is a loopback address (the raw peer, never a
    forwarded header) **and** the request is not from a trusted proxy;
  - runs `subprocess.run(["/usr/bin/open", "--", realpath])` with no shell and a timeout;
  - card JSON tells the board `can_open_locally` from the same check on the viewing request
    (the `/api/v1/me` response gains `local: bool`).
- **Board**:
  - chips under the reply (name, size, kind icon);
  - tapping opens the 005 context pane in a new `file` mode (video, audio, an image or a text
    preview). A PDF opens in a new tab, because embedding it would need a looser CSP;
  - the text preview shows in the pane;
  - phones get a full-screen sheet;
  - Download, Open in a new tab, and Open on this computer (when local).

## P4 — Demo

The fake agent's reply for a member includes Markdown (a heading, a list, `code`, a table and a
link). It names a file it creates in its own folder at start-up (a small PNG and a `.txt`), plus
one path outside the folder and one that does not exist. Before Stop it sends PreToolUse and
PostToolUse for 3 tools.

## P5 — Revisions after the Codex review (2026-10-21). These supersede P1–P3 where they differ.

1. **Descriptor-anchored reads (C1)**:
   - files are reached by walking from an fd of the root, one component at a time, with
     `O_NOFOLLOW | O_DIRECTORY` (the `paths.dir_at` pattern, without its owner check). **No
     symlink is followed anywhere below the root**: a symlink component is refused. This is
     narrower than the spec's "after following links", and safer;
   - the final file is opened with `O_NOFOLLOW | O_NONBLOCK` (so a FIFO cannot block), checked
     `S_ISREG` with `fstat`, and then sniffed, sized and streamed from that same fd;
   - detection uses the same walk, read-only.
2. **One local predicate (C2)**: `is_local(request)` = the raw peer is loopback **and** is not a
   configured trusted proxy. `/me.local` and the open route both use it. An *unregistered* local
   reverse proxy cannot be told apart from a local browser. So Open on this computer is
   **off unless the owner turns it on** (`[board] open_locally = true` in the service config),
   and the docs say to register any local proxy in `trusted_proxies`.
3. **Local open (C3)**:
   - only for the inline-safe kinds: video, audio, raster images, PDF and plain text, verified
     by magic bytes, or for text by the text rule (8) from the opened fd;
   - application bundles, scripts, `.command`, `.html`, `.svg`, `.webloc`, archives and
     anything else are refused (`not_openable`);
   - the path handed to `open` is the validated real path. Residual risk, documented: a local
     process that can rewrite the member folder in the moment between the check and `open`
     could swap the file. Such a process already has local write access;
   - the folder-snapshot test proves only that Rubban writes nothing. The handler's own
     behaviour is out of scope.
4. **Credentials and hidden files (C4)**: any path with a component starting with `.` is refused
   (dotfiles, `.claude/`, `.ssh/`, `.aws/`, `.env`). So is any file named
   `.credentials.json`, `*.pem`, `*.key` or `id_*`, and any path under the user's Claude config
   dir, `~/Library/Keychains` or `~/.ssh`, however the root is set. This applies to detection,
   serving, preview and local open. A test uses a root set to a fake home.
5. **Progress (C5)**:
   - filtered by the current turn's `prompt_id` (observations carry it), within the current
     launch and Claude session;
   - shows the **last observed tool** and the count: "Last: {{tool}} · {{count}} tools ·
     {{elapsed}}". There is no "running" claim, because tool calls cannot be paired reliably;
   - tests cover a delayed event from the previous turn, parallel calls to the same tool, a
     permission wait, and `/clear`.
6. **Raw HTML (C6)**: no `skipHtml`. react-markdown's default shows raw HTML as **escaped
   text**, matching US5 ("Raw HTML in a reply is shown as text"). No `rehype-raw`. Tests: an HTML
   block and inline tags stay visible as literal text, and nothing runs.
7. **Range (C7)**:
   - one range of the form `bytes=a-b`, `bytes=a-` or `bytes=-n`;
   - multiple ranges or another unit → the full 200;
   - unsatisfiable (start ≥ size, or a zero-length file with a range) → 416 with
     `Content-Range: bytes */size`;
   - the end is clamped to size − 1;
   - numbers are capped at 20 digits;
   - 206 carries `Content-Range`, `Content-Length` and `Accept-Ranges: bytes`;
   - `preview` and `download` cannot be combined (400).
8. **Types (C8)**:
   - inline types come from **magic bytes only**:
     - images: PNG, JPEG, GIF, WebP, AVIF (`ftypavif`);
     - video: MP4/MOV (`ftyp`) and WebM (EBML);
     - audio: MP3 (ID3 or a frame sync), WAV (`RIFF…WAVE`), OGG;
     - documents: PDF (`%PDF-`);
   - text: the extension is in an allow-list (`.txt .md .log .csv .json .yaml .yml .toml`), the
     first 1 MB has no NUL and decodes as UTF-8 after dropping a split trailing character. It is
     served as `text/plain; charset=utf-8`;
   - everything else: `application/octet-stream` as an attachment;
   - `Content-Disposition` uses RFC 5987 `filename*`;
   - security headers go on every response, errors and partials included.
9. **URL policy (C9)**: a single `safeUrl(raw)` serves anchors and image-derived links:
   - control characters and whitespace are stripped, then the scheme is matched
     case-insensitively against http, https and mailto;
   - protocol-relative and relative URLs are refused;
   - a refused destination renders as plain text;
   - images are never loaded: an image renders as its alt text, linked only if `safeUrl`
     passes;
   - tests cover mixed-case `JaVaScript:`, entity- and percent-encoded schemes, embedded tabs
     and newlines, `//host`, `data:` and `vbscript:`, an SVG payload, and no `<img>` in the
     DOM.
10. **Historical root (C10)**: a reply's root is the folder of **its own conversation**, as
    recorded (the conversation's folder, or its worktree copy). It is passed into
    `message_json` from the thread route. If the folder is unknown or the conversation is gone,
    the reply gets no chips.
11. **Detection (C11)**:
    - candidates are backtick spans, quoted spans, and whitespace tokens with `/` or a known
      extension;
    - each is tried exactly first, then with trailing `.,;:)]}'"` trimmed;
    - deduplicated by the opened file's `(st_dev, st_ino)`;
    - at most 20 candidates per reply and 200 walks per response (more stay plain text);
    - a page test covers 200 messages.
12. **PDF (C12)**: it opens in a new tab through the files route (inline, sandbox CSP). Whether
    each browser's built-in PDF viewer renders under `Content-Security-Policy: sandbox` is
    INFERRED, not measured. If one refuses, Download still works. The spec
    scenario is aligned below.
13. **Validation (C13)**: tasks add:
    - a 2 GB sparse-file stream test with a bounded memory check (tracemalloc);
    - signed-out and cross-project tests;
    - MIME-mismatch and race tests (parent swapped for a symlink between detection and serving);
    - Copy-button fidelity (the clipboard equals the stored text);
    - axe at 390, 1024 and 1440 in en/ar and light/dark.

    SC-005 "every width" is read as those three.
14. **Credential locations (Principle I)**. The implemented rules, in the shared module
    `src/rubban/service/credentials.py` (they supersede item 4 where they differ). All name
    matches are case-insensitive:
    - (a) a path is refused if any component is `keychains`, or ends `.keychain` or
      `.keychain-db`;
    - (b) a path is refused if it is, or lies under, `~/.claude`, `$CLAUDE_CONFIG_DIR` (when
      set), `~/Library/Keychains`, `~/.ssh`, `~/.aws` or `~/.gnupg`. These are compared **as
      spelled**: the parent is resolved, but the folder itself is never stat'ed or resolved, so
      Rubban does not touch a credential location even to refuse it;
    - (c) files route only: any hidden component (leading `.`) is refused, and so is `..`;
    - (d) a final name of `credentials.json`, `token.json`, `id_*`, `*.pem`, `*.key`, `*.p12`,
      `*.pfx`, `*.keychain` or `*.keychain-db` is refused;
    - (e) the file must be a regular file with `st_nlink == 1`, reached without following
      links (a hard link cannot be told from a copy by path);
    - (f) content: a credential JSON key or an `sk-ant-` token refuses text files, on serve and
      on preview.

    The `Keychains` case is covered by a test.

    **Trade-off (recorded)**: a `CLAUDE_CONFIG_DIR` reached through a symlinked spelling is no
    longer matched by identity (that would need a stat of the folder, against (b)). Its
    `.credentials.json` is still refused, as a hidden name (c) and by content (f). The
    hard-link rule (e) is a deliberate over-refusal: a legitimately hard-linked file shows as
    plain text.
