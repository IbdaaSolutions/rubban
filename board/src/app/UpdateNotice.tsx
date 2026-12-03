import { useState, type MouseEvent } from "react";
import { useTranslation } from "react-i18next";

import { Icon } from "../components/Icon";
import { Ltr, slot, withIslands } from "../components/Ltr";
import { relativeAge } from "../components/time";
import { useLive } from "./live";
import { href, navigate } from "./router";
import { shownOffer, useUpdates } from "./updates";
import { UPDATES_ANCHOR } from "./UpdatesSection";

// 017 US2 (FR-007): a small notice for every signed-in user while the desktop app has found a
// newer version. Later is dismissing it: not stored, so it comes back after a reload or once the
// next check's answer differs. The version is the only value shown from the release host. It
// reads GET /api/v1/updates at most once a minute, only while the page is visible, and stops
// quietly when the route refuses or does not exist (an older server).

const POLL_MS = 60_000;

export function UpdateNotice({ owner }: { owner: boolean }) {
  const { t, i18n } = useTranslation();
  const { serviceNow } = useLive();
  const { view } = useUpdates(POLL_MS, true);
  const [dismissed, setDismissed] = useState<string | null>(null);
  const offered = shownOffer(view);
  if (!view || !offered) return null;
  // What was set aside: this offer from this check. A later check's answer brings it back.
  const shown = `${offered.version}\u0000${view.state?.checked_at ?? ""}`;
  if (dismissed === shown) return null;
  // No desktop app polls to clear it: say how old the offer is.
  const checkedAt = view.state?.checked_at ? Date.parse(view.state.checked_at) : NaN;
  const age = view.managed || Number.isNaN(checkedAt) ? null : relativeAge(Math.max(0, (serviceNow().getTime() - checkedAt) / 1000), i18n.language);
  const target = `${href({ name: "server" })}#${UPDATES_ANCHOR}`;
  const open = (e: MouseEvent<HTMLAnchorElement>) => {
    if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    // The board's own link handling (capture phase) may already have gone to the page without the
    // anchor: then this replaces that entry, so Back still returns here in one step.
    const handled = e.defaultPrevented;
    e.preventDefault();
    navigate(target, handled, handled ? window.history.state : null);
    document.getElementById(UPDATES_ANCHOR)?.scrollIntoView({ block: "start" }); // already there
  };
  return (
    <div className="banners">
      <p className="banner" role="status">
        <Icon name="download" size={18} />
        <span>
          {withIslands(t("updates.notice", { version: slot("version") }), {
            version: <Ltr value={offered.version} />,
          })}
        </span>
        {age && <span>{t("updates.last_checked", { time: age })}</span>}
        {/* Server settings is the owner's page; everyone else is told, with nowhere to go. */}
        {owner && (
          <a className="banner-link touch-target" href={target} onClick={open}>
            {t("updates.notice_open")}
          </a>
        )}
        <button type="button" className="button button-quiet icon-button touch-target" aria-label={t("updates.dismiss")} onClick={() => setDismissed(shown)}>
          <Icon name="close" size={16} />
        </button>
      </p>
    </div>
  );
}
