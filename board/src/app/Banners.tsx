import { useState } from "react";
import { useTranslation } from "react-i18next";

import { Icon } from "../components/Icon";
import { relativeAge } from "../components/time";
import { percentText, type PlanWindowView } from "../components/usage";
import { usePlanNow, useAbout } from "./BoardFacts";
import { useLive } from "./live";

// 016 FR-032: what must reach you with nothing pressed. A lost connection is loud and stays while it
// lasts (Constitution V, VI: last-known state is not current state, and nothing is queued). Plan
// usage past its threshold and Claude Code below its minimum say so once, with where the reading
// comes from; they can be set aside for this page's life, and the sidebar foot's menu keeps them.
// Over a terminal in the main area this line takes no rows, which would resize the session (quiet.css):
// it lies over a terminal that is not live, and a live one says it itself.
// A context past its threshold surfaces in the session's own head (SessionHead.tsx).

/** The share of a plan window from which the board says so unasked. */
export const USAGE_HIGH_PCT = 80;
const USAGE_LIMIT_PCT = 100;

function highest(windows: readonly (readonly [string, PlanWindowView])[]): { key: string; pct: number } | null {
  let top: { key: string; pct: number } | null = null;
  for (const [key, w] of windows) {
    if (w === null || w === "past") continue;
    if (top === null || w.pct > top.pct) top = { key, pct: w.pct };
  }
  return top;
}

export function Banners() {
  const { t, i18n } = useTranslation();
  const { online } = useLive();
  const plan = usePlanNow();
  const about = useAbout();
  const [setAside, setSetAside] = useState<ReadonlySet<string>>(() => new Set());
  const dismiss = (id: string) => setSetAside((was) => new Set([...was, id]));
  const top = plan && highest([["usage.plan.five", plan.view.five], ["usage.plan.week", plan.view.week]]);
  const atLimit = top !== null && top.pct >= USAGE_LIMIT_PCT;
  const high = top !== null && top.pct >= USAGE_HIGH_PCT;
  // A new level is a new thing to say: setting aside "high" does not set aside "at the limit".
  const usageId = atLimit ? "usage-limit" : "usage-high";
  const below = about?.claude.meets === false;
  return (
    <div className="banners">
      {!online && (
        <p className="banner banner-loud banner-offline" role="alert">
          <Icon name="check_failing" size={18} />
          <span>{t("header.reconnecting")}</span>
        </p>
      )}
      {high && plan && top && !setAside.has(usageId) && (
        <p className={atLimit ? "banner banner-loud" : "banner"} role="status">
          <Icon name="usage" size={18} />
          <span>
            {t(atLimit ? "banner.usage_limit" : "banner.usage_high", {
              window: t(top.key),
              pct: percentText(top.pct, i18n.language),
              source: t("usage.plan.source", { age: relativeAge(plan.age, i18n.language) }),
            })}
          </span>
          <a className="banner-link touch-target" href="/-/usage">
            {t("inav.usage")}
          </a>
          <button type="button" className="button button-quiet icon-button touch-target" aria-label={t("banner.dismiss")} onClick={() => dismiss(usageId)}>
            <Icon name="close" size={16} />
          </button>
        </p>
      )}
      {below && about && !setAside.has("version") && (
        <p className="banner" role="status">
          <Icon name="check_pending" size={18} />
          <span>{t("footer.claude_below", { version: about.claude.version, minimum: about.claude.minimum })}</span>
          <button type="button" className="button button-quiet icon-button touch-target" aria-label={t("banner.dismiss")} onClick={() => dismiss("version")}>
            <Icon name="close" size={16} />
          </button>
        </p>
      )}
    </div>
  );
}
