export type Theme = "system" | "light" | "dark";

/** System preference by default; a manual choice overrides it (FR-081). */
export function applyTheme(theme: Theme): void {
  if (theme === "system") delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = theme;
}

// 010 FR-001: three palettes, each light and dark (tokens.css). A second choice, independent of
// the theme: the palette sets the colours, the theme picks light or dark.
export const PALETTES = ["ember", "slate", "tide"] as const;
export type Palette = (typeof PALETTES)[number];
export const DEFAULT_PALETTE: Palette = "ember";

/** A saved value this board knows, else the default (one saved by a newer board, spec edge case). */
export function knownPalette(value: unknown): Palette {
  return PALETTES.find((p) => p === value) ?? DEFAULT_PALETTE;
}

/** Sets data-palette on <html>; an unknown value falls back to Ember. */
export function applyPalette(value: unknown): Palette {
  const palette = knownPalette(value);
  document.documentElement.dataset.palette = palette;
  return palette;
}
