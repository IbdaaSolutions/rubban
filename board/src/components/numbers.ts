// Counts in the reader's own digits, from locale data (Constitution XI): never a raw number.

/** A count as the locale writes it ("12", or the locale's own digits). */
export function formatCount(n: number, locale: string): string {
  return new Intl.NumberFormat(locale).format(n);
}

/** Options for a plural catalogue sentence: the form is picked from the number, the text gets it
 *  in the locale's digits. Every other placeholder goes in `values` (numbers formatted too). */
export function countOptions(
  n: number,
  locale: string,
  values: Record<string, string | number> = {},
): { count: number; replace: Record<string, string> } {
  const replace: Record<string, string> = {};
  for (const [k, v] of Object.entries(values)) replace[k] = typeof v === "number" ? formatCount(v, locale) : v;
  return { count: n, replace: { ...replace, count: formatCount(n, locale) } };
}

/** A size as the locale writes it, with its unit (Constitution XI: numbers with units). */
export function sizeText(bytes: number, locale: string): string {
  const [value, unit] = bytes < 1024 ? [bytes, "byte"] : bytes < 1024 * 1024 ? [bytes / 1024, "kilobyte"] : [bytes / 1024 / 1024, "megabyte"];
  return new Intl.NumberFormat(locale, { style: "unit", unit, unitDisplay: "short", maximumFractionDigits: 1 }).format(value);
}
