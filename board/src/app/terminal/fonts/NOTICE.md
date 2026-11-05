# symbols-nerd-font-mono-subset.woff2

A subset of `SymbolsNerdFontMono-Regular.ttf` from Nerd Fonts v3.5.1
(https://github.com/ryanoasis/nerd-fonts/releases/tag/v3.5.1, `NerdFontsSymbolsOnly.tar.xz`,
sha256 `01172f37db8543edb102e5cb5c64101c9f4686630804d49b419aa07b23a69996`). `LICENSE` here is the
file shipped in that archive. 772 code points, 85 KB. Hinting and layout features removed.

Upstream's `license-audit.md` lists a licence per glyph source. The ones this subset draws on:

| Glyphs | Source | Licence |
|--------|--------|---------|
| U+E0A0-E0A3, U+E0B0-E0B3 | Powerline Symbols | Free licence (upstream's words) |
| U+E0B4-E0D7 | Powerline Extra Symbols | MIT |
| U+23FB-23FE, U+2B58 | IEC Power Symbols | MIT |
| U+F400-F533, U+2665, U+26A1 | Octicons | MIT |
| U+F000-F0FF and a few to U+F2DB | Font Awesome (attribution: fontawesome.com) | CC BY 4.0 |
| U+E626 | Seti-UI (modified by Nerd Fonts) | MIT |
| U+E70F-E7A8 (a few) | Devicons | MIT |
| U+F0004-F1801 (a few) | Material Design Icons | Apache 2.0 |

Rebuild with fontTools' `pyftsubset` and the `--unicodes` list in `symbols.css` (its `unicode-range`),
`--flavor=woff2 --no-hinting --layout-features=''`.

The whole Material block (U+F0001-F1AF0, 6896 glyphs) would make this file 574 KB, so only the code
points status lines commonly use are here; one outside them draws as an empty box.
