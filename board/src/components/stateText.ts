import { useCallback } from "react";
import { useTranslation } from "react-i18next";

import { useLive } from "../app/live";
import { sourceText } from "./ConversationState";
import type { Shown } from "./displayState";
import { duration, relativeAge, relativeAgeTiny } from "./time";
import { resetText } from "./usage";

/** Seconds since a shown state was observed, on the service's clock (Constitution V). */
function useStateAge(): (shown: Pick<Shown, "ageSeconds" | "at">) => number | null {
  const { elapsed, serviceNow } = useLive();
  return useCallback(
    (shown) => {
      if (shown.ageSeconds !== null) return shown.ageSeconds + elapsed();
      const at = shown.at === null ? NaN : Date.parse(shown.at);
      return Number.isNaN(at) ? null : Math.max(0, (serviceNow().getTime() - at) / 1000);
    },
    [elapsed, serviceNow],
  );
}

/** The words around a shown state: where it was observed and how long ago ("Claude Code
 *  (PreToolUse), 4 seconds ago"), its age alone, and the sentence some states need (Stale,
 *  Stopped, Rate-limited). Nothing observed says so, never a guess. */
export function useStateText() {
  const { t, i18n } = useTranslation();
  const { serviceNow } = useLive();
  const ageOf = useStateAge();
  const observed = useCallback(
    (shown: Pick<Shown, "source" | "ageSeconds" | "at">): string | null => {
      if (shown.source === null) return null;
      const seconds = ageOf(shown);
      const source = sourceText(t, shown.source);
      return seconds === null ? source : t("card.observed", { source, age: relativeAge(seconds, i18n.language) });
    },
    [ageOf, t, i18n.language],
  );
  const age = useCallback((shown: Shown) => relativeAge(ageOf(shown), i18n.language), [ageOf, i18n.language]);
  const ageTiny = useCallback((shown: Pick<Shown, "ageSeconds" | "at">) => relativeAgeTiny(ageOf(shown), i18n.language), [ageOf, i18n.language]);
  const detail = useCallback(
    (shown: Shown): string | null => {
      if (shown.state === "stale") {
        const seconds = ageOf(shown);
        return seconds === null || shown.reason === "no_signal"
          ? t("display.no_signal")
          : t("display.stale_since", { age: duration(seconds, i18n.language) });
      }
      if (shown.state === "stopped" && (shown.source === "cli" || shown.source === "board"))
        return t(`display.stopped_by.${shown.source}`);
      if (shown.state === "rate_limited") {
        // The reset time only from a full window still ahead (008 research U6); a past one is never said.
        const time = resetText(shown.resetsAt, i18n.language, serviceNow());
        return time ? t("display.rate_limited_resets", { time }) : t("display.rate_limited_detail");
      }
      if (shown.state === "offline" && shown.source === null) return t("display.not_running");
      return null;
    },
    [ageOf, t, i18n.language, serviceNow],
  );
  /** "resets 14:05" for a Rate-limited state whose reset time is known and ahead, else null. */
  const resets = useCallback(
    (shown: Pick<Shown, "state" | "resetsAt">): string | null => {
      if (shown.state !== "rate_limited") return null;
      const time = resetText(shown.resetsAt, i18n.language, serviceNow());
      return time ? t("usage.resets", { time }) : null;
    },
    [t, i18n.language, serviceNow],
  );
  return { observed, age, ageTiny, detail, resets };
}
