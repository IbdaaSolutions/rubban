// Runtime i18n (Constitution XI, research R14). Locales are discovered from the service at
// runtime: adding a catalogue folder needs a restart, not a rebuild. Direction comes from
// locale data (Intl.Locale text info) with the catalogue's _meta.json as fallback; no code
// branches on a particular language.
import i18next from "i18next";
import { initReactI18next } from "react-i18next";

import { api, type LocaleInfo } from "./api";

const NAMESPACES = ["common", "board"] as const;

// Every value put into a catalogue sentence is direction-isolated (Constitution XI): member,
// session and user names, tools, codes, counts, and catalogue text alike. First Strong Isolate
// takes each value's own direction, so "web-" stays left-to-right inside Arabic and an Arabic
// name or phrase stays right-to-left inside English. React still escapes the markup.
// Direction controls inside a value are dropped, so no value can close its isolate early and
// reorder the sentence around it (akhiq T090 cycle 3).
const BIDI_CONTROLS = /[\u200e\u200f\u061c\u202a-\u202e\u2066-\u2069\u2028\u2029]/g; // and line/paragraph separators
export function isolate(value: string): string {
  return `\u2068${value.replace(BIDI_CONTROLS, "")}\u2069`;
}
export const INTERPOLATION = { escapeValue: true, escape: isolate } as const;
let available: LocaleInfo[] = [];
// The catalogue every key is authored in, as the service reports it: the fallback for gaps and
// for when neither the user nor the browser picks an active locale. Never a literal here.
let source = "";

export function locales(): LocaleInfo[] {
  return available;
}

function textDirection(code: string, meta: LocaleInfo | undefined): "ltr" | "rtl" {
  try {
    const loc = new Intl.Locale(code) as Intl.Locale & {
      getTextInfo?: () => { direction: "ltr" | "rtl" };
      textInfo?: { direction: "ltr" | "rtl" };
    };
    const info = loc.getTextInfo?.() ?? loc.textInfo;
    if (info?.direction) return info.direction;
  } catch {
    // fall through to the catalogue's own metadata
  }
  return meta?.dir ?? "ltr";
}

export function pickLocale(preferred: string | null): string {
  const codes = available.map((l) => l.code);
  if (preferred && codes.includes(preferred)) return preferred;
  for (const lang of navigator.languages) {
    const base = new Intl.Locale(lang).language;
    if (codes.includes(lang)) return lang;
    if (codes.includes(base)) return base;
  }
  return codes.includes(source) ? source : (codes[0] ?? source);
}

async function loadBundles(code: string): Promise<void> {
  for (const ns of NAMESPACES) {
    if (i18next.hasResourceBundle(code, ns)) continue;
    // Always checked with the service: a copy the browser kept from before an upgrade would
    // show new keys as their names (014; the service also sends no-cache, but a copy cached
    // before that is still used until it expires).
    const res = await fetch(`/i18n/${encodeURIComponent(code)}/${ns}.json`, {
      credentials: "same-origin",
      cache: "no-cache",
    });
    if (res.ok) i18next.addResourceBundle(code, ns, await res.json(), true, true);
  }
}

export async function setLanguage(code: string): Promise<void> {
  await loadBundles(code);
  await loadBundles(source); // already-loaded bundles are skipped
  await i18next.changeLanguage(code);
  const meta = available.find((l) => l.code === code);
  document.documentElement.lang = code;
  document.documentElement.dir = textDirection(code, meta);
}

export async function initI18n(preferred: string | null = null): Promise<void> {
  const found = await api.locales();
  available = found.locales;
  source = found.source;
  await i18next.use(initReactI18next).init({
    resources: {},
    lng: source,
    fallbackLng: source,
    ns: [...NAMESPACES],
    defaultNS: "board",
    interpolation: INTERPOLATION,
    returnNull: false,
  });
  await setLanguage(pickLocale(preferred));
}

export default i18next;
