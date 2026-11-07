// Locale-aware times from locale data (Intl), never hand-built strings (Constitution XI).

/** "3 minutes ago" from an age in seconds measured by the service clock. */
export function relativeAge(seconds: number | null, locale: string): string | null {
  if (seconds === null) return null;
  const s = Math.round(seconds);
  const rtf = new Intl.RelativeTimeFormat(locale, { numeric: "auto" });
  if (s < 60) return rtf.format(-s, "second");
  if (s < 3600) return rtf.format(-Math.round(s / 60), "minute");
  if (s < 86400) return rtf.format(-Math.round(s / 3600), "hour");
  return rtf.format(-Math.round(s / 86400), "day");
}

/** An age with nothing around it, for a row: 20s, 3m, 2h (the state's panel has the whole words). */
export function relativeAgeTiny(seconds: number | null, locale: string): string | null {
  if (seconds === null) return null;
  const s = Math.max(0, Math.round(seconds));
  const [n, unit] = s < 60 ? [s, "second"] : s < 3600 ? [s / 60, "minute"] : s < 86400 ? [s / 3600, "hour"] : [s / 86400, "day"];
  return new Intl.NumberFormat(locale, { style: "unit", unit, unitDisplay: "narrow", maximumFractionDigits: 0 }).format(n);
}

/** A message time: the clock time today, the date and time on other days (FR-097). */
export function messageTime(iso: string, locale: string): string {
  const at = new Date(iso);
  const today = new Date().toDateString() === at.toDateString();
  return new Intl.DateTimeFormat(locale, today ? { timeStyle: "short" } : { dateStyle: "medium", timeStyle: "short" }).format(at);
}

/** "41 minutes", "3 hours": how long something has lasted (005 Stale), from locale data. */
export function duration(seconds: number, locale: string): string {
  const s = Math.max(0, Math.round(seconds));
  const [value, unit] =
    s < 60 ? [s, "second"] : s < 3600 ? [Math.round(s / 60), "minute"] : s < 86400 ? [Math.round(s / 3600), "hour"] : [Math.round(s / 86400), "day"];
  return new Intl.NumberFormat(locale, { style: "unit", unit, unitDisplay: "long" }).format(value);
}
