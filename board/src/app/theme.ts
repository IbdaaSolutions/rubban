export type Theme = "system" | "light" | "dark";

/** System preference by default; a manual choice overrides it (FR-081). */
export function applyTheme(theme: Theme): void {
  if (theme === "system") delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = theme;
}
