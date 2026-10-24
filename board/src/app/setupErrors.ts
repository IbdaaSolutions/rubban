import i18next from "i18next";

import { ApiError } from "../api";
import { countOptions } from "../components/numbers";

// A refusal of the setup routes (012, contracts/api.md as built in T018) in the reader's words:
// errors.<code> with the refusal's own values (a path, a name, a prefix, the app macOS asks
// about). The codes are the CLI's (FR-012); a code with no sentence yet reads as the generic one.

type T = (key: string, options?: Record<string, unknown>) => string;

const text = (v: unknown): string => (typeof v === "string" ? v : "");
/** A list of setting names (data, not words) in the page's own list format. */
const names = (v: unknown): string =>
  Array.isArray(v)
    ? new Intl.ListFormat(document.documentElement.lang || undefined).format(v.filter((x): x is string => typeof x === "string"))
    : "";

export function setupErrorText(t: T, err: unknown): string {
  if (!(err instanceof ApiError)) return t("errors.unknown_error");
  const p = err.params;
  const fallback = t("errors.unknown_error");
  switch (err.code) {
    case "refused_by_system":
      // The app macOS privacy asks about, when Rubban knows it (FR-004: what to change, for the
      // process Rubban actually runs as); else the general way.
      return text(p.hint_app)
        ? t("errors.refused_by_system", { path: text(p.path), hint_app: text(p.hint_app), defaultValue: fallback })
        : t("errors.refused_by_system_no_app", { path: text(p.path), defaultValue: fallback });
    case "password_too_short":
    case "throttled": {
      const n = Number(p.min ?? p.seconds ?? 0);
      return t(`errors.${err.code}`, { ...countOptions(n, i18next.language), defaultValue: fallback });
    }
    case "unsafe_location": {
      // Each reason says what is wrong with the folder (contracts/api.md, as built); a reason
      // this board does not know reads as the general sentence.
      const general = t("errors.unsafe_location", { path: text(p.path), defaultValue: fallback });
      return text(p.reason) ? t(`errors.unsafe_location_reason.${text(p.reason)}`, { path: text(p.path), defaultValue: general }) : general;
    }
    default:
      return t(`errors.${err.code}`, {
        path: text(p.path),
        name: text(p.name),
        prefix: text(p.prefix),
        project: text(p.project),
        fields: names(p.fields),
        defaultValue: fallback,
      });
  }
}

/** Whether the refusal may pass if the owner tries again (the system's privacy answer can change
 *  once the owner allows the app, FR-004). */
export function canRetry(err: unknown): boolean {
  return err instanceof ApiError && (err.code === "refused_by_system" || err.code === "folder_unreadable" || err.code === "network");
}
