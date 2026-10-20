/// <reference types="node" />
import { readFileSync } from "node:fs";
import { join } from "node:path";

import i18next from "i18next";
import { expect, test } from "vitest";

import { stateObserved } from "../../src/components/ConversationState";
import { INTERPOLATION } from "../../src/i18n";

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
