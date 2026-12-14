import { readFileSync } from "node:fs";
import { join } from "node:path";

import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import i18next from "i18next";
import { useState } from "react";
import { initReactI18next } from "react-i18next";
import { afterEach, beforeAll, expect, test, vi } from "vitest";

import { AppearanceView, PaletteSwatches, StyleChoice } from "../../src/app/Appearance";
import { bothSplit, sidebarWidth } from "../../src/app/deviceLook";
import { prefWriter } from "../../src/app/prefs";
import { OPACITY_MIN } from "../../src/app/terminalOpacity";
import { applyComic, applyHalo, applyPalette, knownPalette, type Palette } from "../../src/app/theme";
import { INTERPOLATION } from "../../src/i18n";

const tokensCss = readFileSync(join(process.cwd(), "src", "theme", "tokens.css"), "utf-8");
const haloCss = readFileSync(join(process.cwd(), "src", "theme", "halo.css"), "utf-8");
const en = JSON.parse(readFileSync(join(process.cwd(), "..", "i18n", "en", "board.json"), "utf-8")) as object;

beforeAll(async () => {
  await i18next.use(initReactI18next).init({
    lng: "en",
    resources: { en: { board: en } },
    defaultNS: "board",
    interpolation: INTERPOLATION,
  });
});
afterEach(() => {
  cleanup();
  delete document.documentElement.dataset.palette;
  delete document.documentElement.dataset.comic;
  delete document.documentElement.dataset.halo;
  for (const name of ["text", "density", "column", "motion"]) document.documentElement.removeAttribute(`data-${name}`);
});

// 010 FR-001..FR-003, XII: every palette, light and dark, read straight from tokens.css. The check
// is the source's own cascade: Ember sits on bare :root (light) and :root[data-theme="dark"];
// another palette is a complete light block on :root[data-palette="p"] plus a complete dark
// block on :root[data-palette="p"][data-theme="dark"]. The system-dark media copies must equal
// the data-theme="dark" blocks, so "system" can never drift from "dark".

const PALETTES = ["ember", "slate", "tide", "candy", "pop", "matrix"] as const;
type Mode = "light" | "dark";
type Tokens = Record<string, string>;

// The token contract (plan.md, Design: palettes). Every palette block defines all of these.
const CONTRACT = [
  "chrome", "bg", "rail", "surface", "raised", "sunk", "strip", "panel", "hover",
  "line", "line-strong", "control-line",
  "ink", "ink-soft",
  "accent", "accent-fill", "accent-ink", "accent-soft", "focus",
  "attention", "attention-bg", "error", "error-bg",
  "msg-agent", "msg-lead", "msg-mine", "msg-mine-line",
  "lane-working", "lane-waiting", "lane-ready", "lane-idle", "lane-offline", "lane-unknown",
  "id-lead", "id-1", "id-2", "id-3", "id-4", "id-5", "id-6",
  "shadow", "panel-shadow", "card-shadow", "comic-shadow-color",
  "brand", "selected-rule",
  "terminal-ground", // 014: the Floating terminal's ground
];

interface Block {
  selector: string;
  media: string | null;
  decls: Tokens;
}

/** Top-level rules and rules one @media deep: enough for tokens.css, which is flat by design. */
function blocks(css: string): Block[] {
  const src = css.replace(/\/\*[\s\S]*?\*\//g, "");
  const out: Block[] = [];
  const decls = (body: string): Tokens =>
    Object.fromEntries([...body.matchAll(/--([\w-]+)\s*:\s*([^;]+);/g)].map((m) => [m[1] ?? "", (m[2] ?? "").trim()]));
  let i = 0;
  const rule = /\s*([^{}]+?)\s*\{/y;
  while (i < src.length) {
    rule.lastIndex = i;
    const m = rule.exec(src);
    if (!m) break;
    const head = m[1] ?? "";
    let j = rule.lastIndex;
    if (head.startsWith("@media")) {
      for (;;) {
        rule.lastIndex = j;
        const inner = rule.exec(src);
        if (!inner) break;
        const end = src.indexOf("}", rule.lastIndex);
        out.push({ selector: (inner[1] ?? "").replace(/\s+/g, " "), media: head.replace(/\s+/g, " "), decls: decls(src.slice(rule.lastIndex, end)) });
        j = end + 1;
        const close = /\s*\}/y;
        close.lastIndex = j;
        if (close.exec(src)) {
          j = close.lastIndex;
          break;
        }
      }
      i = j;
    } else {
      const end = src.indexOf("}", j);
      out.push({ selector: head.replace(/\s+/g, " "), media: null, decls: decls(src.slice(j, end)) });
      i = end + 1;
    }
  }
  return out;
}

const DARK_MEDIA = "@media (prefers-color-scheme: dark)";
const sel = (p: string, dark: boolean, media: boolean) => {
  const base = p === "ember" ? ":root" : `:root[data-palette="${p}"]`;
  if (!dark) return base;
  return media ? `${base}:not([data-theme="light"])` : `${base}[data-theme="dark"]`;
};

function find(all: Block[], selector: string, media: string | null): Tokens {
  const hit = all.filter((b) => b.selector === selector && b.media === media);
  expect(hit, `${media ?? ""} ${selector}`).toHaveLength(1);
  return hit[0]?.decls ?? {};
}

/** The resolved colour tokens of one palette in one mode, as the browser would see them. */
function palette(css: string, p: string, mode: Mode): Tokens {
  const all = blocks(css);
  const root = find(all, ":root", null);
  const own = p === "ember" ? root : find(all, sel(p, false, false), null);
  const merged: Tokens = { ...root, ...own, ...(mode === "dark" ? find(all, sel(p, true, false), null) : {}) };
  const resolve = (v: string, depth = 0): string => {
    const ref = /^var\(--([\w-]+)\)$/.exec(v);
    return ref && depth < 5 ? resolve(merged[ref[1] ?? ""] ?? v, depth + 1) : v;
  };
  return Object.fromEntries(Object.entries(merged).map(([k, v]) => [k, resolve(v)]));
}

// --- colour maths (WCAG 2.1 relative luminance) ----------------------------------------------

function rgb(hex: string): [number, number, number] {
  const m = /^#([0-9a-f]{6})$/i.exec(hex);
  if (!m) throw new Error(`not a #rrggbb colour: ${hex}`);
  const n = parseInt(m[1] ?? "", 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

function luminance(hex: string): number {
  const [r, g, b] = rgb(hex).map((c) => {
    const s = c / 255;
    return s <= 0.04045 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  }) as [number, number, number];
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x) as [number, number];
  return (hi + 0.05) / (lo + 0.05);
}

/** Hue in degrees and saturation 0..1 (HSL). */
function hue(hex: string): { h: number; s: number } {
  const [r, g, b] = rgb(hex).map((c) => c / 255) as [number, number, number];
  const max = Math.max(r, g, b);
  const min = Math.min(r, g, b);
  const d = max - min;
  const l = (max + min) / 2;
  if (d === 0) return { h: 0, s: 0 };
  const s = d / (1 - Math.abs(2 * l - 1));
  const h = max === r ? ((g - b) / d) % 6 : max === g ? (b - r) / d + 2 : (r - g) / d + 4;
  return { h: (h * 60 + 360) % 360, s };
}

const hueGap = (a: string, b: string) => {
  const d = Math.abs(hue(a).h - hue(b).h);
  return Math.min(d, 360 - d);
};

// --- the pairs ---------------------------------------------------------------------------------

const TEXT_PLANES = [
  "chrome", "bg", "rail", "surface", "raised", "sunk", "strip", "panel", "hover",
  "msg-agent", "msg-lead", "msg-mine", "accent-soft", "attention-bg", "error-bg",
];
const LANES = ["lane-working", "lane-waiting", "lane-ready", "lane-idle", "lane-offline", "lane-unknown"];
// Where a lane's word is read: the footer (chrome), rows on the rail (plain, hovered, selected, needs-you), cards.
const LANE_PLANES = ["chrome", "bg", "rail", "surface", "raised", "hover", "accent-soft", "attention-bg"];

type Rule = [kind: string, fg: string, bg: string, min: number];

function rules(): Rule[] {
  const r: Rule[] = [];
  for (const plane of TEXT_PLANES) r.push(["text", "ink", plane, 4.5], ["text", "ink-soft", plane, 4.5]);
  for (const plane of ["chrome", "bg", "rail", "surface", "raised", "sunk", "strip", "panel", "accent-soft"])
    r.push(["text", "accent", plane, 4.5]); // links, active navigation, selected labels
  // 019 (D-47): the colours code borrows stay AA on a code block's ground
  for (const fg of ["lane-ready", "lane-working", "attention"]) r.push(["text", fg, "sunk", 4.5]);
  r.push(["text", "accent-ink", "accent-fill", 4.5]); // the primary action, the selected segment
  // 014: the Floating terminal's palette ground keeps the terminal's text and its dim text AA
  r.push(["text", "terminal-ink", "terminal-ground", 4.5], ["text", "terminal-dim", "terminal-ground", 4.5]);
  for (const plane of ["attention-bg", "bg", "rail", "surface"]) r.push(["text", "attention", plane, 4.5]);
  r.push(["text", "surface", "attention", 4.5]); // the needs-you count badge
  for (const plane of ["error-bg", "bg", "rail", "surface"]) r.push(["text", "error", plane, 4.5]);
  for (const lane of LANES) for (const plane of LANE_PLANES) r.push(["text", lane, plane, 4.5]);
  // non-text (WCAG 1.4.11): control edges, focus, identity marks, the brand, the selected rule
  for (const plane of ["chrome", "bg", "rail", "surface", "panel"]) r.push(["ui", "focus", plane, 3]);
  for (const plane of ["bg", "rail", "surface", "raised", "panel", "strip"]) r.push(["ui", "control-line", plane, 3]);
  for (const id of ["id-lead", "id-1", "id-2", "id-3", "id-4", "id-5", "id-6"]) r.push(["ui", id, "surface", 3]);
  r.push(["ui", "brand", "chrome", 3], ["ui", "selected-rule", "accent-soft", 3], ["ui", "selected-rule", "rail", 3]);
  r.push(["ui", "attention", "attention-bg", 3]);
  // FR-002: lines show on every plane they separate
  for (const plane of ["chrome", "bg", "rail", "surface", "strip", "panel"]) r.push(["line", "line", plane, 1.6]);
  // FR-002: the plane ladder, frame < canvas < rail < card < raised, each a visible step
  r.push(
    ["plane", "chrome", "bg", 1.12],
    ["plane", "bg", "rail", 1.12],
    ["plane", "rail", "surface", 1.12],
    ["plane", "surface", "raised", 1.12],
    ["plane", "panel", "bg", 1.12], // the message box against the thread
    ["plane", "strip", "panel", 1.12], // the tool strip under the box
    ["plane", "hover", "rail", 1.12],
    ["plane", "msg-lead", "bg", 1.12],
    ["plane", "msg-mine", "bg", 1.12],
    ["plane", "attention-bg", "bg", 1.12],
  );
  return r;
}

/** Every rule a palette breaks, as readable lines. */
function violations(t: Tokens): string[] {
  const bad: string[] = [];
  for (const [kind, fg, bg, min] of rules()) {
    const a = t[fg];
    const b = t[bg];
    if (!a || !b) {
      bad.push(`${kind} ${fg} on ${bg}: missing`);
      continue;
    }
    const c = contrast(a, b);
    if (c < min) bad.push(`${kind} ${fg} ${a} on ${bg} ${b}: ${c.toFixed(2)} < ${min}`);
  }
  // FR-003: working, needs-you, ready and error are distinct hues, and none shares the accent's
  // hue (Slate defines needs-you as its orange, apart from its blue accent, so this holds there too).
  const chromatic = ["lane-working", "lane-waiting", "lane-ready", "error"];
  for (const [i, a] of chromatic.entries()) {
    for (const b of chromatic.slice(i + 1)) {
      const g = hueGap(t[a] ?? "#000000", t[b] ?? "#000000");
      if (g < 25) bad.push(`hue ${a} vs ${b}: ${g.toFixed(0)}° < 25°`);
    }
    const g = hueGap(t[a] ?? "#000000", t.accent ?? "#000000");
    if (g < 20) bad.push(`hue ${a} vs accent: ${g.toFixed(0)}° < 20°`);
  }
  // Idle and offline are quiet (low saturation), and read apart from each other by lightness or hue.
  const idle = t["lane-idle"] ?? "#000000";
  const off = t["lane-offline"] ?? "#000000";
  if (hueGap(idle, off) < 20 && contrast(idle, off) < 1.1) bad.push(`idle ${idle} and offline ${off} read alike`);
  return bad;
}

// --- tests -------------------------------------------------------------------------------------

test("every palette block defines the whole token contract, in both modes", () => {
  const all = blocks(tokensCss);
  for (const p of PALETTES) {
    const light = p === "ember" ? find(all, ":root", null) : find(all, sel(p, false, false), null);
    const dark = find(all, sel(p, true, false), null);
    for (const [mode, decls] of [["light", light], ["dark", dark]] as const) {
      const missing = CONTRACT.filter((k) => !(k in decls));
      expect(missing, `${p} ${mode}`).toEqual([]);
    }
  }
});

test("the system-dark copy of each palette equals its dark block", () => {
  const all = blocks(tokensCss);
  for (const p of PALETTES) {
    expect(find(all, sel(p, true, true), DARK_MEDIA), p).toEqual(find(all, sel(p, true, false), null));
  }
});

test.each(PALETTES.flatMap((p) => (["light", "dark"] as const).map((m) => [p, m] as const)))(
  "%s %s: AA text, visible lines, a stepped plane ladder and distinct lane hues",
  (p, mode) => {
    expect(violations(palette(tokensCss, p, mode))).toEqual([]);
  },
);

// 014: the terminal window's opacity fades its text with its ground. At the lowest opacity offered,
// over the worst board behind it (white), the terminal's text and dim text stay AA on every ground.
test("terminal ink and dim stay AA on every ground at the lowest window opacity, over white", () => {
  const a = OPACITY_MIN / 100;
  const over = (hex: string) =>
    "#" + rgb(hex).map((c) => Math.round(a * c + (1 - a) * 255).toString(16).padStart(2, "0")).join("");
  for (const p of PALETTES)
    for (const mode of ["light", "dark"] as const) {
      const t = palette(tokensCss, p, mode);
      const ground = over(t["terminal-ground"] ?? "");
      for (const fg of ["terminal-ink", "terminal-dim"])
        expect(contrast(over(t[fg] ?? ""), ground), `${p} ${mode} ${fg}`).toBeGreaterThanOrEqual(4.5);
    }
});

test("the contrast check fails on a planted low-contrast pair", () => {
  const ok = palette(tokensCss, "ember", "dark");
  expect(violations(ok)).toEqual([]);
  // ink-soft one shade off the card: unreadable, and the check must say so
  expect(violations({ ...ok, "ink-soft": "#3a3f45" }).some((v) => v.startsWith("text ink-soft"))).toBe(true);
  // a line lost on its plane
  expect(violations({ ...ok, line: ok.surface ?? "" }).some((v) => v.startsWith("line line"))).toBe(true);
  // two planes that blend (the 006 complaint)
  expect(violations({ ...ok, rail: ok.bg ?? "" }).some((v) => v.startsWith("plane bg"))).toBe(true);
  // working in the accent's own hue
  expect(violations({ ...ok, "lane-working": ok.accent ?? "" }).some((v) => v.startsWith("hue lane-working"))).toBe(true);
  expect(contrast("#000000", "#ffffff")).toBeCloseTo(21, 5);
});

test("prefers-contrast: more strengthens lines in every palette", () => {
  expect(tokensCss).toMatch(/@media \(prefers-contrast: more\)\s*\{\s*:root(\[[^\]]+\])*\s*\{[^}]*--line:\s*var\(--line-strong\)\s*!important/);
});

// --- choosing a palette (010 US2, FR-004, FR-005) -----------------------------------------------

test("applyPalette sets data-palette; an unknown or missing value falls back to Ember", () => {
  expect(applyPalette("slate")).toBe("slate");
  expect(document.documentElement.dataset.palette).toBe("slate");
  expect(applyPalette("neon")).toBe("ember"); // saved by a newer board: the default
  expect(document.documentElement.dataset.palette).toBe("ember");
  expect(applyPalette(undefined)).toBe("ember");
  expect(knownPalette("Tide")).toBe("ember"); // values are exact
  expect(applyPalette("tide")).toBe("tide");
});

test("applyPalette leaves the light/dark choice alone", () => {
  document.documentElement.dataset.theme = "dark";
  applyPalette("slate");
  expect(document.documentElement.dataset.theme).toBe("dark");
  delete document.documentElement.dataset.theme;
});

test("the swatches: six named buttons, the chosen one pressed and checked, a press switches", () => {
  function Harness() {
    const [value, setValue] = useState<Palette>("ember");
    return <PaletteSwatches value={value} onChange={(p) => setValue(applyPalette(p))} />;
  }
  render(<Harness />);
  expect(screen.getByRole("group", { name: "Colours" })).toBeTruthy();
  const ember = screen.getByRole("button", { name: "Ember" });
  const slate = screen.getByRole("button", { name: "Slate" });
  expect(screen.getAllByRole("button")).toHaveLength(6);
  expect(screen.getByRole("button", { name: "Candy" })).toBeTruthy();
  expect(screen.getByRole("button", { name: "Pop" })).toBeTruthy();
  expect(screen.getByRole("button", { name: "Matrix" })).toBeTruthy();
  expect(ember.getAttribute("aria-pressed")).toBe("true");
  expect(slate.getAttribute("aria-pressed")).toBe("false");
  // the chosen one carries a check, not only a colour (its visibility follows aria-pressed in CSS)
  expect(ember.querySelector(".swatch-check svg")).not.toBeNull();
  fireEvent.click(slate);
  expect(slate.getAttribute("aria-pressed")).toBe("true");
  expect(ember.getAttribute("aria-pressed")).toBe("false");
  expect(document.documentElement.dataset.palette).toBe("slate");
});

// 014: Comic style is the board's style, a radio of its own; choosing it sets data-comic at once
// and saves {comic: true} alone through the one-at-a-time writer, leaving the halo as it was.
test("choosing Comic style sets data-comic and saves comic alone", async () => {
  const sent: unknown[] = [];
  const writer = prefWriter(
    (change) => {
      sent.push(change);
      return Promise.resolve();
    },
    () => {},
  );
  function Harness() {
    const [on, setOn] = useState(false);
    return (
      <StyleChoice
        comic={on}
        onChange={(next) => {
          setOn(applyComic(next));
          writer.write({ comic: next });
        }}
      />
    );
  }
  applyPalette("slate");
  applyHalo(undefined);
  render(<Harness />);
  expect((screen.getByRole("radio", { name: /Plain/ }) as HTMLInputElement).checked).toBe(true);
  const comic = screen.getByRole("radio", { name: /Comic style/ });
  fireEvent.click(comic);
  expect((comic as HTMLInputElement).checked).toBe(true);
  expect(document.documentElement.dataset.comic).toBe("on");
  expect(document.documentElement.dataset.halo).toBeUndefined(); // the halo is its own choice
  expect(document.documentElement.dataset.palette).toBe("slate");
  expect(sent).toEqual([{ comic: true }]);
  expect(applyComic("true")).toBe(false); // only an exact true
});

// --- the cloud halo (014 US1, US4) -----------------------------------------------------------------

// FR-002, FR-006: halo.css takes every colour from the palette's tokens (no colour of its own but
// transparent), and is drawn only where the user and the system allow it.
test("the halo uses palette tokens only, and is off when turned off, more contrast or forced colours", () => {
  const src = haloCss.replace(/\/\*[\s\S]*?\*\//g, "");
  expect(src).not.toMatch(/#[0-9a-f]{3,8}\b|\b(rgba?|hsla?|oklch|oklab|lab|lch)\(/i);
  const words = src.match(/\bcolor-mix\(in (?:oklab|oklch), ([^,]+),/g) ?? [];
  expect(words.length).toBeGreaterThan(0);
  const tokens = [...src.matchAll(/var\(--([\w-]+)\)/g)].map((m) => m[1] ?? "");
  const own = new Set(["halo-base", "halo-tone", "halo-partner", "halo-dx", "halo-rim", "halo-a", "halo-b", "halo-mist", "halo-k", "cloud-a", "cloud-b", "cloud-ground", "cloud-blur", "cloud-wash"]);
  const allowed = new Set([...CONTRACT, "shadow", "terminal-bg", "terminal-ink", "terminal-dim", "terminal-cursor", "radius-lg", "radius-md", "ease"]);
  // the Floating cloud's per-opening draw (TerminalSheet.tsx cloudDraw): numbers, not colours
  expect(tokens.filter((t) => !own.has(t) && !allowed.has(t) && !/^cloud-[sp]\d$/.test(t) && !/^space-\d$/.test(t))).toEqual([]);
  // every drawn halo sits under the opt-out scope and the system's media (the Floating terminal's
  // cloud, after it, is that place's own look: only the system's media turn it off)
  const at = src.lastIndexOf("@media not ((prefers-contrast: more)");
  const [effect, cloud] = [src.slice(0, at), src.slice(at)];
  expect(cloud).toMatch(/^@media[^{]*\{\s*\.terminal-window\[data-halo-cloud\] \{/);
  for (const part of [effect, cloud]) expect(part).toMatch(/@media not \(\(prefers-contrast: more\) or \(forced-colors: active\)\)/);
  const drawn = [...effect.matchAll(/([^{}]+)\{[^{}]*\b(box-shadow|animation):/g)].map((m) => (m[1] ?? "").trim());
  expect(drawn.length).toBeGreaterThan(0);
  for (const sel of drawn) expect(sel).toMatch(/^:root:not\(\[data-halo="off"\]\) /);
  expect(src).toMatch(/@media \(prefers-reduced-motion: no-preference\)/);
  // only an exact false turns it off (an older service sends nothing: on)
  expect(applyHalo(false)).toBe(false);
  expect(document.documentElement.dataset.halo).toBe("off");
  expect(applyHalo(undefined)).toBe(true);
  expect(document.documentElement.dataset.halo).toBeUndefined();
  applyHalo(false);
  expect(applyHalo("false")).toBe(true);
  expect(document.documentElement.dataset.halo).toBeUndefined();
});

// --- the Appearance page (014 US2, 019 US1) -------------------------------------------------------

test("Appearance: Theme, Colours, Style, Effects and the terminal window; what was not saved", () => {
  const onHalo = vi.fn();
  const onRetry = vi.fn();
  const props = {
    theme: "system" as const,
    palette: "tide" as const,
    comic: true,
    halo: true,
    onTheme: () => {},
    onPalette: () => {},
    onComic: () => {},
    onHalo,
    onRetry,
  };
  const { rerender } = render(<AppearanceView {...props} user="owner" failed={new Set()} />);
  const dialog = screen.getByRole("region", { name: "Appearance" });
  expect(within(dialog).getByRole("group", { name: "Theme" })).toBeTruthy();
  const colours = within(dialog).getByRole("group", { name: "Colours" });
  expect(within(colours).getAllByRole("button")).toHaveLength(6);
  expect(within(colours).getByRole("button", { name: "Tide" }).getAttribute("aria-pressed")).toBe("true");
  expect(within(colours).getByRole("button", { name: "Matrix" }).getAttribute("aria-pressed")).toBe("false");
  // Comic style and the halo at once: each in its own group
  const style = within(dialog).getByRole("group", { name: "Style" });
  expect((within(style).getByRole("radio", { name: /Comic style/ }) as HTMLInputElement).checked).toBe(true);
  const halo = within(within(dialog).getByRole("group", { name: "Effects" })).getByRole("checkbox", { name: /Glow around pop-ups/ });
  expect((halo as HTMLInputElement).checked).toBe(true);
  fireEvent.click(halo);
  expect(onHalo).toHaveBeenCalledWith(false);
  // the terminal window's opacity, this device's: 98% at first, applied on <html> as it moves
  const terminal = within(dialog).getByRole("group", { name: "Terminal window" });
  const slider = within(terminal).getByRole("slider", { name: "Opacity" });
  expect((slider as HTMLInputElement).value).toBe("98");
  fireEvent.change(slider, { target: { value: "80" } });
  expect(document.documentElement.style.getPropertyValue("--terminal-window-opacity")).toBe("0.8");
  expect(within(dialog).queryByRole("button", { name: "Try again" })).toBeNull();
  // a palette not saved: the note names its group, and Try again asks for it again
  rerender(<AppearanceView {...props} user="owner" failed={new Set(["palette"])} />);
  expect(within(dialog).getAllByRole("status")[0]?.textContent?.replace(/[\u2066-\u2069]/g, "")).toContain("Not saved: Colours.");
  fireEvent.click(within(dialog).getByRole("button", { name: "Try again" }));
  expect(onRetry).toHaveBeenCalledTimes(1);
  // Comic style is the board's Style: a failed comic save names that group
  rerender(<AppearanceView {...props} user="owner" failed={new Set(["comic"])} />);
  expect(within(dialog).getAllByRole("status")[0]?.textContent?.replace(/[\u2066-\u2069]/g, "")).toContain("Not saved: Style.");
  localStorage.clear();
});

// 019 US6: this device's choices draw at once and are remembered; Reset layout puts the sidebar and
// every Both split back (even, side by side), a project not opened this visit too, and keeps Both's
// switch.
test("Appearance: text size, density and column width apply and stay; Reset layout says what it did", () => {
  const props = {
    theme: "system" as const,
    palette: "ember" as const,
    comic: false,
    halo: false,
    onTheme: () => {},
    onPalette: () => {},
    onComic: () => {},
    onHalo: () => {},
    onRetry: () => {},
  };
  localStorage.setItem("rubban.both.owner:far", JSON.stringify({ on: true, dir: "column", ratio: 0.7 }));
  sidebarWidth("owner").set(22);
  render(<AppearanceView {...props} user="owner" failed={new Set()} />);
  const page = screen.getByRole("region", { name: "Appearance" });
  fireEvent.click(within(within(page).getByRole("group", { name: "Text size" })).getByRole("radio", { name: "Large" }));
  fireEvent.click(within(page).getByRole("radio", { name: /^Compact/ }));
  fireEvent.click(within(within(page).getByRole("group", { name: "Column width" })).getByRole("radio", { name: "Wide" }));
  const html = document.documentElement;
  expect([html.dataset.text, html.dataset.density, html.dataset.column]).toEqual(["large", "compact", "wide"]);
  expect(["text", "density", "column"].map((k) => localStorage.getItem(`rubban.look.${k}`))).toEqual(['"large"', '"compact"', '"wide"']);

  fireEvent.click(within(page).getByRole("button", { name: "Reset layout" }));
  expect(sidebarWidth("owner").get()).toBe(15);
  expect(JSON.parse(localStorage.getItem("rubban.both.owner:far") ?? "null")).toEqual({ on: true, dir: "row", ratio: 0.5 });
  expect(bothSplit("owner", "far").get()).toEqual({ on: true, dir: "row", ratio: 0.5 }); // opened later this visit: reset too
  expect(within(page).getByText("Layout reset.")).toBeTruthy();
  localStorage.clear();
});
