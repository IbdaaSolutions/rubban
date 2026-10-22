/// <reference types="node" />
import { readFileSync } from "node:fs";
import { join } from "node:path";

import i18next from "i18next";
import { expect, test } from "vitest";

import { stateObserved } from "../../src/components/ConversationState";
import { INTERPOLATION } from "../../src/i18n";
import { changeText, fieldMissing, linesText, missingKey, moneyText, percentText, planAge, planView, resetText, tokensText } from "../../src/components/usage";

// FR-081 / Constitution V: a conversation's state always says where it came from and how old it
// is; nothing observed reads as an unknown source, never as a guess. Real catalogues, every locale.
const catalogue = (code: string) =>
  JSON.parse(readFileSync(join(process.cwd(), "..", "i18n", code, "board.json"), "utf-8")) as object;
const FSI = "⁨";
const PDI = "⁩";
const strip = (s: string) => s.replaceAll(FSI, "").replaceAll(PDI, "");

async function tFor(code: string) {
  const i = i18next.createInstance();
  await i.init({ lng: code, resources: { [code]: { board: catalogue(code) } }, defaultNS: "board", interpolation: INTERPOLATION });
  return i.t.bind(i) as unknown as (key: string, options?: Record<string, unknown>) => string;
}

const now = new Date("2026-10-20T10:00:00Z");
const at = (source: string | null, iso: string | null = "2026-10-17T10:00:00Z") => ({ state_source: source, state_at: iso });

test("each source family has its own words, with the age (en)", async () => {
  const t = await tFor("en");
  expect(strip(stateObserved(t, at("hook:SessionStart"), "en", now))).toBe("Claude Code (SessionStart), 3 days ago");
  expect(strip(stateObserved(t, at("board"), "en", now))).toBe("board action, 3 days ago");
  expect(strip(stateObserved(t, at("cli"), "en", now))).toBe("rub command, 3 days ago");
  expect(strip(stateObserved(t, at("tmux"), "en", now))).toBe("process check, 3 days ago");
  expect(strip(stateObserved(t, at("something-new"), "en", now))).toBe("source unknown, 3 days ago");
  expect(stateObserved(t, at(null, null), "en", now)).toBe("source unknown");
});

test("Arabic: catalogue words and locale-formatted ages, nothing English", async () => {
  const t = await tFor("ar");
  const shown = strip(stateObserved(t, at("cli"), "ar", now));
  expect(shown).toContain("أمر rub");
  expect(shown).not.toMatch(/days|ago/);
  expect(stateObserved(t, at(null, null), "ar", now)).toBe("المصدر غير معروف");
});

// FR-040: the mode badge names the mode the session reported; nothing reported is unknown, and a
// mode the board has no words for is named as Claude Code names it, never guessed.
test("mode words in every locale: known, unknown and unfamiliar", async () => {
  const { modeWord } = await import("../../src/app/PlanPanel");
  for (const code of ["en", "ar"]) {
    const t = await tFor(code);
    expect(modeWord(t, "plan")).not.toBe(modeWord(t, null));
    expect(modeWord(t, "plan")).not.toContain("plan.mode");
    expect(strip(modeWord(t, "somethingNew"))).toContain("somethingNew");
    expect(strip(modeWord(t, "a.b"))).toContain("a.b"); // never read as a catalogue path
  }
  const t = await tFor("en");
  expect(modeWord(t, "plan")).toBe("Plan mode");
  expect(modeWord(t, null)).toBe("Mode not reported");
});

// Final review W1: every kind the service can record on a timeline has its own words in every
// locale, never the raw code through timeline.other. The list is read from the service's own
// source (lifecycle CHECK list, hook event kinds, liveness and board-answer kinds), so a kind added
// there without a catalogue key fails here. Notifications are worded through timeline.notified.
test("every recordable timeline kind has a catalogue key in every locale", () => {
  const src = (path: string) => readFileSync(join(process.cwd(), "..", "src", "rubban", path), "utf-8");
  const quoted = (text: string) => Array.from(text.matchAll(/"([a-z_]+)"|'([a-z_]+)'/g), (m) => m[1] ?? m[2] ?? "");
  const db = src("store/db.py");
  const lifecycle = /CREATE TABLE lifecycle_event[\s\S]*?kind TEXT NOT NULL CHECK \(kind IN \(([\s\S]*?)\)\)/.exec(db)?.[1] ?? "";
  const ingest = /KINDS: dict\[str, str\] = \{([\s\S]*?)\n\}/.exec(src("service/ingest.py"))?.[1] ?? "";
  const state = src("service/state.py");
  const liveness = /LIVENESS = frozenset\(\{([^}]*)\}\)/.exec(state)?.[1] ?? "";
  const board = Array.from(state.matchAll(/^BOARD_[A-Z]+ = "([a-z_]+)"/gm), (m) => m[1] ?? "");
  const kinds = new Set([
    ...quoted(lifecycle),
    ...Array.from(ingest.matchAll(/: "([a-z_]+)"/g), (m) => m[1] ?? ""),
    ...quoted(liveness),
    ...board,
    "other",
  ]);
  expect(kinds.size).toBeGreaterThan(25); // the sources were found and read
  expect(kinds).toContain("permission_answered");
  for (const code of ["en", "ar"]) {
    const kind = (catalogue(code) as { timeline: { kind: Record<string, string> } }).timeline.kind;
    expect([...kinds].filter((k) => !kind[k]), code).toEqual([]);
  }
});

// 005 data-model "Display state": one table, first match wins. Stopped only from Rubban's own
// stop record; Stale only from a stale or silent session; Rate-limited only from the observed
// failure, never over Waiting on me (FR-010, FR-011, FR-015).
import { displayState, type StateInput } from "../../src/components/displayState";

const c = (over: Partial<StateInput> = {}): StateInput => ({
  lane: "idle", reason: null, error: false, source: "hook:Stop", age_seconds: 5, ...over,
});

test.each([
  ["no card, stop record → stopped", null, { source: "cli", at: "2026-10-20T09:00:00Z" }, "stopped"],
  ["no card, no stop record → offline", null, null, "offline"],
  ["offline lane → offline, even with a stop record", c({ lane: "offline", reason: "pane_not_running", source: "tmux" }), { source: "board", at: "2026-10-20T09:00:00Z" }, "offline"],
  ["waiting wins over a rate-limit failure", c({ lane: "waiting_on_me", error: true, reason: "rate_limit" }), null, "waiting_on_me"],
  ["rate_limit failure → rate-limited", c({ lane: "ready_to_review", error: true, reason: "rate_limit", source: "hook:StopFailure" }), null, "rate_limited"],
  ["rate_limit failure seen → still rate-limited (over idle)", c({ lane: "idle", error: true, reason: "rate_limit" }), null, "rate_limited"],
  ["other failure → failed", c({ lane: "idle", error: true, reason: "server_error" }), null, "failed"],
  ["unknown stale → stale", c({ lane: "unknown", reason: "stale" }), null, "stale"],
  ["unknown no_signal → stale", c({ lane: "unknown", reason: "no_signal", source: null, age_seconds: null }), null, "stale"],
  ["unknown starting → starting", c({ lane: "unknown", reason: "starting", source: null, age_seconds: null }), null, "starting"],
  ["unknown conflict → unknown", c({ lane: "unknown", reason: "conflict" }), null, "unknown"],
  ["working → working", c({ lane: "working" }), null, "working"],
  ["ready → ready", c({ lane: "ready_to_review" }), null, "ready_to_review"],
  ["idle → idle", c(), null, "idle"],
] as const)("%s", (_name, card, stop, expected) => {
  expect(displayState(card, stop).state).toBe(expected);
});

test("stopped says who stopped it and when; offline with nothing observed says no source", () => {
  const stopped = displayState(null, { source: "board", at: "2026-10-20T09:00:00Z" });
  expect(stopped).toMatchObject({ state: "stopped", source: "board", at: "2026-10-20T09:00:00Z", ageSeconds: null });
  expect(displayState(null, null)).toMatchObject({ state: "offline", source: null, at: null, ageSeconds: null });
});

test("a card's state keeps the card's own source and age", () => {
  expect(displayState(c({ lane: "unknown", reason: "stale", source: "hook:PreToolUse", age_seconds: 9000 }), null)).toMatchObject({
    state: "stale", source: "hook:PreToolUse", ageSeconds: 9000,
  });
});

test("every display state has a word in every locale", () => {
  for (const code of ["en", "ar"]) {
    const display = (catalogue(code) as { display?: Record<string, string> }).display ?? {};
    for (const s of ["working", "waiting_on_me", "ready_to_review", "idle", "stopped", "offline", "stale", "unknown", "starting", "rate_limited", "failed"])
      expect(display[s], `${code} display.${s}`).toBeTruthy();
  }
});

// 008: usage figures in the locale's own formats, "—" with a reason when unknown, never 0.

const sample = {
  at: "2026-10-20T09:58:00Z", age_seconds: 120, stale: false, source: "statusline" as const, model: "opus", effort: "high",
  context_pct: 61, context_tokens: 122_000, context_size: 200_000, lines_added: 412, lines_removed: 96, cost_usd: 3.12,
};

test("usage numbers use the locale's formats: percent, compact tokens, dollars, signed lines", () => {
  expect(percentText(61, "en")).toBe("61%");
  expect(tokensText(122_000, "en")).toBe("122K");
  expect(moneyText(3.12, "en")).toBe("$3.12");
  expect(linesText(412, 96, "en")).toEqual({ added: "+412", removed: "-96" });
  // Another locale gets its own formatting from Intl, never an English string.
  expect(percentText(61, "ar")).toBe(new Intl.NumberFormat("ar", { style: "percent", maximumFractionDigits: 0 }).format(0.61));
});

test("a week-on-week change is signed, and has no figure when the earlier week was zero", () => {
  expect(changeText(29, "en")).toBe("+29%");
  expect(changeText(-12, "en")).toBe("-12%");
  expect(changeText(0, "en")).toBe("0%");
  expect(changeText(null, "en")).toBeNull();
  expect(changeText(Number.NaN, "en")).toBeNull();
});

test("every missing reason has words in every locale; an unknown code reads as the generic reason", async () => {
  for (const code of ["en", "ar"]) {
    const t = await tFor(code);
    for (const why of ["too_old", "started_before", "owner_off", "owner_unsupported", "managed", "not_reported"] as const) {
      const key = missingKey(why);
      expect(key).toBe(`usage.missing.${why}`);
      expect(t(key)).not.toBe(key);
    }
    expect(missingKey(null)).toBe("usage.missing.unknown");
    expect(missingKey("something_new" as never)).toBe("usage.missing.unknown");
    expect(t("usage.missing.unknown")).not.toBe("usage.missing.unknown");
    expect(t("usage.missing.field")).not.toBe("usage.missing.field");
  }
  // No sample: the card's reason. A sample with a null field: "not reported by Claude Code".
  expect(fieldMissing(null, "too_old", null)).toBe("usage.missing.too_old");
  expect(fieldMissing(sample, null, null)).toBe("usage.missing.field");
  expect(fieldMissing(sample, null, 0)).toBeNull(); // a reported zero is a value, not unknown
});

test("a reset time already past is never shown", () => {
  const nowD = new Date("2026-10-20T10:00:00");
  expect(resetText("2026-10-20T09:59:00", "en", nowD)).toBeNull();
  expect(resetText(null, "en", nowD)).toBeNull();
  expect(resetText("2026-10-20T18:47:00", "en", nowD)).toBe(new Intl.DateTimeFormat("en", { timeStyle: "short" }).format(new Date("2026-10-20T18:47:00")));
});

test("plan windows: hidden once older than 6 h, a passed reset shows as reset, an unreported window as unknown", () => {
  const nowMs = Date.parse("2026-10-20T10:00:00Z");
  const plan = {
    five: { pct: 41, resets_at: "2026-10-20T12:00:00Z" },
    week: { pct: 12, resets_at: "2026-10-20T09:00:00Z" },
    at: "2026-10-20T09:00:00Z",
    age_seconds: 3600,
  };
  expect(planView(plan, 3600, nowMs)).toEqual({ five: { pct: 41, resetsAt: "2026-10-20T12:00:00Z" }, week: "past" });
  expect(planView({ ...plan, week: null }, 3600, nowMs)?.week).toBeNull();
  expect(planView(plan, 6 * 3600, nowMs)).not.toBeNull();
  expect(planView(plan, 6 * 3600 + 1, nowMs)).toBeNull();
  expect(planView(null, 0, nowMs)).toBeNull();
  // Its age moves on with no new message: the service's age plus the time since it arrived.
  const received = nowMs;
  expect(planAge(plan, received, received + 5 * 3600 * 1000 + 1000, 0)).toBe(3600 + 5 * 3600 + 1);
  expect(planView(plan, planAge(plan, received, received + 5 * 3600 * 1000 + 1000, 0), nowMs)).toBeNull();
  // Without an age from the service, from its time on the service clock.
  expect(planAge({ ...plan, age_seconds: null }, received, received, nowMs)).toBe(3600);
});
