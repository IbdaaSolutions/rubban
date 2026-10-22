import type { CardUsage, PlanUsage, PlanWindow, UsageMissing } from "../api";

// Usage figures (008) in the reader's own number and time formats, from locale data (Intl), never
// hand-built (Constitution XI). Every value is Claude Code's own, from its status-line input; a
// value it did not report is null here and "—" on screen, never 0 (Constitution V, SC-002).

/** "61%": a whole percentage (0–100) as the locale writes it. */
export function percentText(pct: number, locale: string): string {
  return new Intl.NumberFormat(locale, { style: "percent", maximumFractionDigits: 0 }).format(pct / 100);
}

/** A share (0–1) as a percentage. */
export function shareText(ratio: number, locale: string): string {
  return new Intl.NumberFormat(locale, { style: "percent", maximumFractionDigits: 0 }).format(ratio);
}

/** "122K": a token count, compact. */
export function tokensText(n: number, locale: string): string {
  return new Intl.NumberFormat(locale, { notation: "compact", maximumFractionDigits: n < 10_000 ? 1 : 0 }).format(n);
}

/** "$3.12": Claude Code's estimate is in US dollars (`cost.total_cost_usd`). */
export function moneyText(usd: number, locale: string): string {
  return new Intl.NumberFormat(locale, { style: "currency", currency: "USD", maximumFractionDigits: 2, minimumFractionDigits: 2 }).format(usd);
}

/** "+412" and "−96": lines added and removed, each signed. */
export function linesText(added: number, removed: number, locale: string): { added: string; removed: string } {
  const f = new Intl.NumberFormat(locale, { signDisplay: "always" });
  return { added: f.format(added), removed: f.format(removed === 0 ? -0 : -removed) };
}

/** "+29%" / "−12%" / "0%": a change against the week before; null (the earlier week was zero) has
 * no figure. */
export function changeText(pct: number | null, locale: string): string | null {
  if (pct === null || !Number.isFinite(pct)) return null;
  return new Intl.NumberFormat(locale, { style: "percent", signDisplay: "exceptZero", maximumFractionDigits: 0 }).format(pct / 100);
}

/** The sum of the figures that were reported; null when none was (unknown, never 0). */
export function knownSum(values: readonly (number | null | undefined)[]): number | null {
  let total: number | null = null;
  for (const v of values) if (v !== null && v !== undefined && Number.isFinite(v)) total = (total ?? 0) + v;
  return total;
}

/** A plain count in the locale's digits. */
export function countText(n: number, locale: string): string {
  return new Intl.NumberFormat(locale).format(n);
}

/** When a window resets: the time today, the weekday and time within a week, else the date. A
 * time already past is never shown (research U6): null. */
export function resetText(iso: string | null | undefined, locale: string, now: Date): string | null {
  if (!iso) return null;
  const at = new Date(iso);
  const ms = at.getTime();
  if (Number.isNaN(ms) || ms <= now.getTime()) return null;
  const sameDay = at.toDateString() === now.toDateString();
  const options: Intl.DateTimeFormatOptions = sameDay
    ? { timeStyle: "short" }
    : ms - now.getTime() < 6 * 86400_000
      ? { weekday: "short", hour: "numeric", minute: "2-digit" }
      : { dateStyle: "medium", timeStyle: "short" };
  return new Intl.DateTimeFormat(locale, options).format(at);
}

/** A "YYYY-MM-DD" day (the host's local date, research U5) as the locale writes a short date. */
export function dayText(day: string, locale: string): string {
  const [y, m, d] = day.split("-").map(Number);
  if (!y || !m || !d) return day;
  return new Intl.DateTimeFormat(locale, { month: "short", day: "numeric" }).format(new Date(y, m - 1, d));
}

/** The catalogue key of why a usage figure is unknown: the card's reason, or "not reported by
 * Claude Code" when a sample exists but this field is null. Unknown codes read as the generic
 * reason, never as a guess. */
export function missingKey(missing: UsageMissing | null | undefined): string {
  const known: readonly string[] = ["too_old", "started_before", "owner_off", "owner_unsupported", "managed", "not_reported"];
  return missing && known.includes(missing) ? `usage.missing.${missing}` : "usage.missing.unknown";
}

export const FIELD_MISSING_KEY = "usage.missing.field";

/** Why one field of a card's usage is unknown (a catalogue key), or null when it is known. */
export function fieldMissing(usage: CardUsage | null | undefined, missing: UsageMissing | null | undefined, value: unknown): string | null {
  if (!usage) return missingKey(missing);
  return value === null || value === undefined ? FIELD_MISSING_KEY : null;
}

/** Plan windows older than this are hidden, with no new event needed (research U6). */
export const PLAN_MAX_AGE_S = 6 * 3600;

export type PlanWindowView = { pct: number; resetsAt: string | null } | "past" | null;

/** What the footer shows of the plan windows at `nowMs`: null (hidden: none, or older than 6 h),
 * else each window, "past" for one whose reset time has passed ("—": it has reset since), or null
 * for one Claude Code did not report. `ageS` is the reading's age now, in seconds. */
export function planView(
  plan: PlanUsage | null,
  ageS: number | null,
  nowMs: number,
): { five: PlanWindowView; week: PlanWindowView } | null {
  if (!plan || ageS === null || ageS > PLAN_MAX_AGE_S) return null;
  const one = (w: PlanWindow | null): PlanWindowView => {
    if (!w) return null;
    const reset = w.resets_at ? Date.parse(w.resets_at) : NaN;
    if (!Number.isNaN(reset) && reset <= nowMs) return "past";
    return { pct: w.pct, resetsAt: w.resets_at };
  };
  return { five: one(plan.five), week: one(plan.week) };
}

/** A plan reading's age now: the service's own age at sending plus the time since it arrived, or
 * from its time on the service clock when the service sent no age. */
export function planAge(plan: PlanUsage, receivedAt: number, nowMs: number, serviceNowMs: number): number | null {
  if (plan.age_seconds !== null && Number.isFinite(plan.age_seconds)) return plan.age_seconds + Math.max(0, (nowMs - receivedAt) / 1000);
  const at = Date.parse(plan.at);
  return Number.isNaN(at) ? null : Math.max(0, (serviceNowMs - at) / 1000);
}
