import { describe, expect, test } from "vitest";

import { activityTime, groupByDate, monthLabel } from "../../src/app/DateGroups";

// FR-004 / T036: groups are counted in the viewer's time zone on fixed clocks, never the test
// machine's; month names come from locale data.
type Item = { id: string; last_activity_at: string; running: boolean; pinned: boolean };
const item = (id: string, at: string, extra: Partial<Item> = {}): Item => ({
  id,
  last_activity_at: at,
  running: false,
  pinned: false,
  ...extra,
});
const shape = (groups: ReturnType<typeof groupByDate<Item>>) => groups.map((g) => [g.id, g.items.map((i) => i.id)]);

describe("groupByDate", () => {
  const now = new Date("2026-10-20T10:00:00Z");

  test("running, then pinned, then Today / Yesterday / 7 / 30 days / months, newest first", () => {
    const items = [
      item("old-aug", "2026-08-06T09:00:00Z"),
      item("today-early", "2026-10-20T01:00:00Z"),
      item("pinned-old", "2026-03-01T09:00:00Z", { pinned: true }),
      item("yesterday", "2026-10-19T23:59:00Z"),
      item("d3", "2026-10-17T12:00:00Z"),
      item("d7", "2026-10-13T00:00:00Z"),
      item("d8", "2026-10-12T23:00:00Z"),
      item("d30", "2026-09-20T05:00:00Z"),
      item("sep", "2026-09-10T05:00:00Z"),
      item("live", "2026-10-01T00:00:00Z", { running: true, pinned: true }),
      item("today-late", "2026-10-20T09:59:00Z"),
      item("last-year", "2025-12-31T12:00:00Z"),
    ];
    expect(shape(groupByDate(items, now, "UTC"))).toEqual([
      ["running", ["live"]],
      ["pinned", ["pinned-old"]],
      ["today", ["today-late", "today-early"]],
      ["yesterday", ["yesterday"]],
      ["previous_7_days", ["d3", "d7"]],
      ["previous_30_days", ["d8", "d30"]],
      ["month-2026-09", ["sep"]],
      ["month-2026-08", ["old-aug"]],
      ["month-2025-12", ["last-year"]],
    ]);
  });

  test("days are the viewer's: the same instant is today in UTC and yesterday in Los Angeles", () => {
    const items = [item("a", "2026-10-20T02:00:00Z")];
    expect(shape(groupByDate(items, now, "UTC"))).toEqual([["today", ["a"]]]);
    expect(shape(groupByDate(items, now, "America/Los_Angeles"))).toEqual([["yesterday", ["a"]]]);
  });

  test("month boundary: the last evening of October is yesterday on November 1, not a month", () => {
    const nov1 = new Date("2026-11-01T08:00:00Z");
    const items = [item("oct31", "2026-10-31T20:00:00Z"), item("sep30", "2026-09-30T20:00:00Z")];
    expect(shape(groupByDate(items, nov1, "UTC"))).toEqual([
      ["yesterday", ["oct31"]],
      ["month-2026-09", ["sep30"]],
    ]);
    // 23:30 UTC on August 31 is already September 1 in Riyadh (UTC+3).
    const late = [item("x", "2026-08-31T23:30:00Z")];
    expect(groupByDate(late, nov1, "Asia/Riyadh")[0]?.id).toBe("month-2026-09");
    expect(groupByDate(late, nov1, "UTC")[0]?.id).toBe("month-2026-08");
  });

  test("a time slightly ahead of this clock is today; an unreadable time sorts last", () => {
    const items = [item("bad", "not a time"), item("ahead", "2026-10-20T10:05:00Z")];
    const groups = groupByDate(items, now, "UTC");
    expect(groups[0]).toMatchObject({ id: "today", items: [{ id: "ahead" }] });
    expect(groups.at(-1)?.items.map((i) => i.id)).toEqual(["bad"]);
  });
});

describe("labels from locale data", () => {
  const now = new Date("2026-10-20T10:00:00Z");

  test("month names in English and Arabic; the year only for another year", () => {
    expect(monthLabel(2026, 9, "en", now, "UTC")).toBe("September");
    expect(monthLabel(2025, 12, "en", now, "UTC")).toBe("December 2025");
    expect(monthLabel(2026, 9, "ar", now, "UTC")).toContain("سبتمبر");
    expect(monthLabel(2026, 9, "ar", now, "UTC")).not.toMatch(/2026|٢٠٢٦/);
    expect(monthLabel(2025, 12, "ar", now, "UTC")).toMatch(/ديسمبر.*(2025|٢٠٢٥)/);
  });

  test("a row's time: clock time today, day and month this year, full date before", () => {
    const today = activityTime("2026-10-20T08:05:00Z", "en", now, "UTC");
    expect(today).toMatch(/8:05/);
    expect(activityTime("2026-09-10T08:05:00Z", "en", now, "UTC")).toBe("Sep 10");
    expect(activityTime("2025-09-10T08:05:00Z", "en", now, "UTC")).toBe("Sep 10, 2025");
    expect(activityTime("2026-09-10T08:05:00Z", "ar", now, "UTC")).toContain("سبتمبر");
    expect(activityTime("nonsense", "en", now, "UTC")).toBe("");
  });
});
