import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";

// Conversation lists grouped by when they last had activity (FR-004): running ones first, then
// the viewer's pinned ones, then Today, Yesterday, Previous 7 days, Previous 30 days and one
// group per month. Days are counted in the viewer's time zone; every name comes from the
// catalogue or from locale data (Intl), never from code (Constitution XI).

export type GroupKind =
  | "running"
  | "pinned"
  | "today"
  | "yesterday"
  | "previous_7_days"
  | "previous_30_days"
  | "month";

export interface Dated {
  last_activity_at: string;
  running: boolean;
  pinned: boolean;
}

export interface DateGroup<T> {
  /** Stable per group: the kind, or "month-YYYY-MM". */
  id: string;
  kind: GroupKind;
  /** For a month group: the Gregorian year and month (1–12) the group covers. */
  year?: number;
  month?: number;
  items: T[];
}

interface Day {
  year: number;
  month: number;
  day: number;
}

/** The calendar day an instant falls on in a time zone (default: the viewer's). Only numbers are
 * read from the parts, in Latin digits on the Gregorian calendar, so no locale choice shows. */
export function dayOf(at: Date, timeZone?: string): Day {
  const parts = new Intl.DateTimeFormat(undefined, {
    timeZone,
    calendar: "gregory",
    numberingSystem: "latn",
    year: "numeric",
    month: "numeric",
    day: "numeric",
  }).formatToParts(at);
  const part = (type: Intl.DateTimeFormatPartTypes) => Number(parts.find((p) => p.type === type)?.value);
  return { year: part("year"), month: part("month"), day: part("day") };
}

const dayNumber = (d: Day) => Math.round(Date.UTC(d.year, d.month - 1, d.day) / 86_400_000);

function when(item: Dated): number {
  const t = Date.parse(item.last_activity_at);
  return Number.isNaN(t) ? 0 : t;
}

/** Group a list (pure; `now` and `timeZone` are parameters so tests can fix them). */
export function groupByDate<T extends Dated>(items: readonly T[], now: Date, timeZone?: string): DateGroup<T>[] {
  const sorted = [...items].sort((a, b) => when(b) - when(a));
  const today = dayNumber(dayOf(now, timeZone));
  const order: GroupKind[] = ["running", "pinned", "today", "yesterday", "previous_7_days", "previous_30_days"];
  const named = new Map<GroupKind, T[]>(order.map((k) => [k, []]));
  const months = new Map<string, DateGroup<T>>(); // insertion order = newest month first
  for (const item of sorted) {
    if (item.running) {
      named.get("running")?.push(item);
      continue;
    }
    if (item.pinned) {
      named.get("pinned")?.push(item);
      continue;
    }
    const day = dayOf(new Date(when(item)), timeZone);
    const ago = today - dayNumber(day);
    // A time slightly ahead of this device's clock still reads as today, never as "the future".
    const kind: GroupKind | null =
      ago <= 0 ? "today" : ago === 1 ? "yesterday" : ago <= 7 ? "previous_7_days" : ago <= 30 ? "previous_30_days" : null;
    if (kind) {
      named.get(kind)?.push(item);
      continue;
    }
    const id = `month-${day.year}-${String(day.month).padStart(2, "0")}`;
    let group = months.get(id);
    if (!group) {
      group = { id, kind: "month", year: day.year, month: day.month, items: [] };
      months.set(id, group);
    }
    group.items.push(item);
  }
  const groups: DateGroup<T>[] = order.map((kind) => ({ id: kind, kind, items: named.get(kind) ?? [] }));
  return [...groups, ...months.values()].filter((g) => g.items.length > 0);
}

/** A month group's name from locale data: "September", or "December 2025" for another year. */
export function monthLabel(year: number, month: number, locale: string, now: Date, timeZone?: string): string {
  const sameYear = dayOf(now, timeZone).year === year;
  // Mid-month noon in UTC names that month in every time zone; the calendar is the one the
  // groups were counted in.
  return new Intl.DateTimeFormat(locale, {
    calendar: "gregory",
    timeZone: "UTC",
    month: "long",
    ...(sameYear ? {} : { year: "numeric" }),
  }).format(new Date(Date.UTC(year, month - 1, 15, 12)));
}

/** When a row last had activity: the time today, the day this year, the full date before. */
export function activityTime(iso: string, locale: string, now: Date, timeZone?: string): string {
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return "";
  const a = dayOf(at, timeZone);
  const n = dayOf(now, timeZone);
  const options: Intl.DateTimeFormatOptions =
    dayNumber(a) === dayNumber(n)
      ? { timeStyle: "short" }
      : a.year === n.year
        ? { month: "short", day: "numeric" }
        : { dateStyle: "medium" };
  return new Intl.DateTimeFormat(locale, { ...options, timeZone }).format(at);
}

/** The full date and time, for the conversation view and for a row's tooltip. */
export function fullTime(iso: string, locale: string, timeZone?: string): string {
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return "";
  return new Intl.DateTimeFormat(locale, { dateStyle: "long", timeStyle: "short", timeZone }).format(at);
}

/** The grouped list: one labelled section per group. */
export function DateGroups<T extends Dated & { id: string }>({
  items,
  now,
  idPrefix,
  renderItem,
}: {
  items: readonly T[];
  now: Date;
  idPrefix: string;
  renderItem: (item: T) => ReactNode;
}) {
  const { t, i18n } = useTranslation();
  return (
    <>
      {groupByDate(items, now).map((group) => {
        const heading = `${idPrefix}-${group.id}`;
        return (
          <section key={group.id} className="date-group" aria-labelledby={heading}>
            <h2 className="threads-heading date-group-heading" id={heading}>
              {group.kind === "month" && group.year !== undefined && group.month !== undefined
                ? monthLabel(group.year, group.month, i18n.language, now)
                : t(`dates.${group.kind}`)}
            </h2>
            <ul className="thread-rows">{group.items.map(renderItem)}</ul>
          </section>
        );
      })}
    </>
  );
}
