export type Theme = "system" | "light" | "dark";

/** System preference by default; a manual choice overrides it (FR-081). */
export function applyTheme(theme: Theme): void {
  if (theme === "system") delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = theme;
}

// 010 FR-001: the palettes, each light and dark (tokens.css). A second choice, independent of
// the theme: the palette sets the colours, the theme picks light or dark. Palettes are colours only.
export const PALETTES = ["ember", "slate", "tide", "candy", "pop", "matrix"] as const;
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

/** Comic style, a third choice beside the palette and the theme: data-comic on <html> gives any
 *  palette ink outlines, hard shadows and bold type (comic.css). Only an exact true turns it on. */
export function applyComic(value: unknown): boolean {
  const on = value === true;
  if (on) document.documentElement.dataset.comic = "on";
  else delete document.documentElement.dataset.comic;
  return on;
}

/** 014: the cloud halo (halo.css), on unless the user turned it off. data-halo="off" on <html>
 *  only for an exact false: absent (an older service) or anything else leaves it on (FR-030). */
export function applyHalo(value: unknown): boolean {
  const on = value !== false;
  if (on) delete document.documentElement.dataset.halo;
  else document.documentElement.dataset.halo = "off";
  return on;
}

