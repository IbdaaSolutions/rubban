import { useTranslation } from "react-i18next";

import type { CardProgress } from "../api";
import { useLive } from "../app/live";
import type { Shown } from "./displayState";
import { Ltr, slot, withIslands } from "./Ltr";
import { countOptions } from "./numbers";
import { useStateText } from "./stateText";
import { useTicker } from "./ticker";
import { duration } from "./time";

// What the open turn has done so far (004 US3, research P5.5): "Last: Bash · 7 tools · 3 minutes".
// The last tool observed, never a "running" claim (tool calls cannot be paired reliably), shown
// as reported: an LTR island, never translated. The time since the turn was asked is measured on
// the service's clock and keeps moving. A stale card says it is stale instead (Constitution V):
// what it last did is not shown as if it were still going on.

/** Seconds since ``since`` on the service's clock, moving every second; null when not a time. */
function useSince(since: string | null): number | null {
  const { serviceNow } = useLive();
  useTicker(1000, since !== null); // the shared clock: drawn again each second
  const at = since === null ? NaN : Date.parse(since);
  return Number.isNaN(at) ? null : Math.max(0, (serviceNow().getTime() - at) / 1000);
}

/** The progress sentence, or the stale text for a stale card; nothing when no turn is open. */
export function ProgressLine({ progress, shown }: { progress: CardProgress | null | undefined; shown: Shown }) {
  const { t, i18n } = useTranslation();
  const text = useStateText();
  const seconds = useSince(progress?.since ?? null);
  if (!progress) return null;
  if (shown.state === "stale") return <>{text.detail(shown)}</>;
  const elapsed = seconds === null ? t("context.unknown") : duration(seconds, i18n.language);
  if (progress.tool === null)
    return <>{t("progress.no_tool", countOptions(progress.count, i18n.language, { elapsed }))}</>;
  const options = countOptions(progress.count, i18n.language, { elapsed });
  return (
    <>
      {withIslands(t("progress.last", { ...options, replace: { ...options.replace, tool: slot("tool") } }), {
        tool: <Ltr value={progress.tool} />,
      })}
    </>
  );
}
