# Dependencies and their licences

Constitution X: every dependency must be licence-compatible with open-source publication, and
its licence recorded. This file is that record. Change it in the same change as
`pyproject.toml` or `board/package.json`.

Rubban's own licence is Apache-2.0 (D-02, [LICENSE](../LICENSE), [NOTICE](../NOTICE)).

**How these were read:** MEASURED on 2026-10-20 from the installed packages' own metadata.
Python packages: `License-Expression`, `License` or their licence classifiers, read with
`importlib.metadata`. Board packages: the `license` field of `board/node_modules/<name>/package.json`.
Versions are the pinned ones.

## Python: runtime

| Package | Version | Licence |
|---------|---------|---------|
| typer | 0.27.3 | MIT |
| rich | 15.0.0 | MIT (already installed with typer; pinned directly for the CLI's tables, `src/rubban/cli/out.py`; licence read 2026-10-31) |
| fastapi | 0.148.0 | MIT |
| uvicorn | 0.54.0 | BSD-3-Clause |
| pydantic | 2.14.1 | MIT |
| argon2-cffi | 25.1.0 | MIT |
| tomli-w | 1.2.0 | MIT |
| platformdirs | 4.13.5 | MIT |
| httpx | 0.28.1 | BSD-3-Clause |
| websockets | 17.2 | BSD-3-Clause |
| tomlkit | 0.15.2 | MIT (edits `rubban.toml` keeping comments and order; licence read 2026-11-03) |

## Python: desktop app (the `desktop` extra)

Used by the tray / menu-bar app (`python -m rubban.desktop`, 015) and bundled into the desktop
apps. Versions are pinned in `pyproject.toml`. Licences read 2026-11-03 from the installed
metadata (`python-xlib`, Linux only, read from the Ubuntu 26.04 build).

| Package | Version | Licence |
|---------|---------|---------|
| pystray | 0.19.5 | LGPL-3.0 (metadata: "LGPLv3") |
| pillow | 13.0.0 | MIT-CMU |
| pyobjc-framework-Quartz (macOS) | 13.0 | MIT |
| pyobjc-core (macOS, brought by the above) | 13.0 | MIT |
| pyobjc-framework-Cocoa (macOS, brought by the above) | 13.0 | MIT |
| pywebview (macOS: the app window) | 6.2.1 | BSD-3-Clause |
| pyobjc-framework-WebKit, -Security, -UniformTypeIdentifiers (macOS, brought by pywebview) | 13.0 | MIT |
| proxy-tools, bottle (brought by pywebview) | 0.1.0, 0.13.4 | MIT |
| python-xlib (Linux) | 0.33 | LGPL-2.0-or-later |
| six (needed by pystray) | 1.17.0 | MIT |

**The bundled Python.** The apps ship a standalone CPython from python-build-standalone: the PSF
licence, plus the licences of the libraries bundled in that build (see the licence files in its
distribution).

**LGPL packages.** `pystray` and `python-xlib` are shipped unmodified, as ordinary, replaceable
Python files in the app's `site-packages`; you can substitute your own version of either.

## Python: development only

| Package | Version | Licence |
|---------|---------|---------|
| pytest | 9.1.1 | MIT |
| pytest-asyncio | 1.4.0 | Apache-2.0 |
| pytest-timeout | 2.4.0 | MIT |
| pytest-xdist | 3.8.0 | MIT |
| execnet (needed by pytest-xdist) | 2.1.2 | MIT |
| ruff | 0.17.1 | MIT |
| pyright | 1.1.414 | MIT |
| hatchling (build backend) | 1.32.4 | MIT (read from its metadata in an isolated install, since the development environment does not include it) |

## Board: shipped in the built board

| Package | Version | Licence |
|---------|---------|---------|
| react | 19.3.1 | MIT |
| react-dom | 19.3.1 | MIT |
| i18next | 26.5.2 | MIT |
| react-i18next | 17.1.0 | MIT |
| react-markdown | 10.1.0 | MIT (renders agent replies, 004 US5; no raw HTML) |
| remark-gfm | 4.0.1 | MIT (tables and task lists for react-markdown) |
| @fontsource/ibm-plex-sans | 5.3.0 | OFL-1.1 (font files) |
| @fontsource/ibm-plex-sans-arabic | 5.3.0 | OFL-1.1 (font files) |
| @xterm/xterm | 6.0.0 | MIT (the board's terminal, 016; loaded only when a terminal opens) |
| @xterm/addon-fit | 0.11.0 | MIT |
| @xterm/addon-webgl | 0.19.0 | MIT |
| @xterm/addon-unicode-graphemes | 0.4.0 | MIT |
| Symbols Nerd Font Mono, a subset (a file in the repository, not a package) | Nerd Fonts 3.5.1 | MIT file from the release, glyphs by source: MIT, CC BY 4.0 (Font Awesome), Apache-2.0 (Material Design Icons), Powerline's free licence; see below |

The xterm versions are the latest on npm's `latest` tag and their licences were read from the
installed packages on 2026-11-04. Only betas are newer.

**The symbols font.** `board/src/app/terminal/fonts/symbols-nerd-font-mono-subset.woff2`: 772 code
points, 85 KB, fetched when a terminal first opens (FR-012). The release archive's
`LICENSE` file, MIT, sits beside it. Upstream's `license-audit.md` gives each glyph source its own
licence, so `fonts/NOTICE.md` there lists the sources this subset uses. Font Awesome's CC BY 4.0
requires attribution and Material Design Icons' Apache-2.0 requires its notice, so both belong in
the third-party notices due with the licence choice (D-02).

The OFL-1.1 fonts ship inside the built board, so a release must include their licence text in
the repository's third-party notices (see [design/README.md](design/README.md)). There is no
notices file yet. It is now due, before the first public release (D-02).

## Board: development only

| Package | Version | Licence |
|---------|---------|---------|
| @axe-core/playwright | 4.14.0 | MPL-2.0 (used in tests only, never shipped) |
| @playwright/test | 1.64.1 | Apache-2.0 |
| @eslint/js | 10.0.1 | MIT |
| eslint | 10.13.0 | MIT |
| eslint-plugin-react-hooks | 7.1.1 | MIT |
| typescript-eslint | 8.71.2 | MIT |
| typescript | 6.0.3 | Apache-2.0 |
| @testing-library/react | 16.3.3 | MIT |
| @types/node | 26.6.5 | MIT |
| @types/react | 19.3.0 | MIT |
| @types/react-dom | 19.3.0 | MIT |
| @vitejs/plugin-react | 6.1.2 | MIT |
| vite | 8.3.4 | MIT |
| vitest | 5.0.5 | MIT |
| jsdom | 30.1.3 | MIT |
| globals | 17.13.0 | MIT |

Transitive packages of the board are not listed one by one. `npm ls --all` in `board/` lists them.
