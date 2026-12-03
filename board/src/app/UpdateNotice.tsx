import { useState, type MouseEvent } from "react";
import { useTranslation } from "react-i18next";

import { Icon } from "../components/Icon";
import { Ltr, slot, withIslands } from "../components/Ltr";
import { relativeAge } from "../components/time";
import { useLive } from "./live";
import { href, navigate } from "./router";
import { ReleaseNotes } from "./ReleaseNotes";
import { progressOf, shownOffer, useUpdates } from "./updates";
import { UPDATES_ANCHOR } from "./UpdatesSection";

// 017 US2 (FR-007): a small notice for every signed-in user while the desktop app has found a
// newer version. Later is dismissing it: not stored, so it comes back after a reload or once the
// next check's answer differs. The version is the only value shown in it from the release host;
// Release notes opens the release's notes in an overlay (018 US2). It reads GET /api/v1/updates
// at most once a minute, every 3 seconds while an update is under way (018 US1: the percent
// moves), only while the page is visible, and stops quietly when the route refuses or does not
// exist (an older server).

const POLL_MS = 60_000;
const BUSY_POLL_MS = 3_000;

export function UpdateNotice({ owner }: { owner: boolean }) {
  const { t, i18n } = useTranslation();
  const { serviceNow } = useLive();
  const { view } = useUpdates(POLL_MS, true, BUSY_POLL_MS);
  const [dismissed, setDismissed] = useState<string | null>(null);
  const [notesFor, setNotesFor] = useState<string | null>(null); // the version whose notes are open
  const offered = shownOffer(view);
  // Notes opened for an offer that has gone stay closed when it comes back.
  if (notesFor !== null && notesFor !== offered?.version) setNotesFor(null);
  if (!view || !offered) return null;
  const progress = progressOf(view);
  const pct = new Intl.NumberFormat(i18n.language, { style: "percent", maximumFractionDigits: 0 });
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
      <p className="banner update-banner">
        <Icon name="download" size={18} />
        {/* Announced when it changes; the percent beside it is not (it changes every few seconds). */}
        <span className="update-banner-text" role="status">
          {withIslands(
            t(
              !progress
                ? "updates.notice"
                : progress.installing
                  ? "updates.notice_installing"
                  : progress.step === "download"
                    ? "updates.notice_downloading"
                    : "updates.notice_preparing",
              { version: slot("version") },
            ),
            { version: <Ltr value={progress?.version ?? offered.version} /> },
          )}
        </span>
        {progress && progress.percent !== null && !progress.installing && (
          <span className="update-banner-percent">
            <Ltr value={pct.format(progress.percent / 100)} />
          </span>
        )}
        {age && <span className="update-banner-age">{t("updates.last_checked", { time: age })}</span>}
        <button type="button" className="banner-link button-link touch-target" onClick={() => setNotesFor(offered.version)}>
          {t("updates.notes")}
        </button>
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
      {notesFor === offered.version && <ReleaseNotes offer={offered} onClose={() => setNotesFor(null)} />}
    </div>
  );
}
