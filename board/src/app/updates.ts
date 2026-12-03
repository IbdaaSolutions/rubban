import { useCallback, useEffect, useState } from "react";

import { api, ApiError, type UpdatesView } from "../api";

// 017 app updates: GET /api/v1/updates while the page is visible, never while it is hidden (as
// Server settings polls /api/v1/server). The view is what the service last answered, with when;
// a failed poll keeps it and says so (Constitution V).

/** Notes are linked only on the project's own release pages (data-model.md, FR-005). */
export const NOTES_PREFIX = "https://github.com/IbdaaSolutions/rubban/releases/";

export const notesLink = (url: string | null | undefined): string | null =>
  typeof url === "string" && url.startsWith(NOTES_PREFIX) ? url : null;

/** The offer worth showing: none while checks are off or this version is skipped. The desktop app
 *  clears a stale offer on its next poll, but it may not be running (Constitution V). */
export const shownOffer = (view: UpdatesView | null) => {
  const offered = view?.state?.offered ?? null;
  if (!view || !offered || view.settings.check !== true || view.settings.skipped === offered.version) return null;
  return offered;
};

/** The refusals after which an older or closed route is left alone (the notice stops quietly). */
const GONE = new Set([401, 403, 404]);

export function useUpdates(intervalMs: number, stopWhenGone = false) {
  const [view, setView] = useState<UpdatesView | null>(null);
  const [readAt, setReadAt] = useState<number | null>(null);
  const [checkedAt, setCheckedAt] = useState<number | null>(null);
  const [failed, setFailed] = useState<unknown>(null);
  const [gone, setGone] = useState(false);
  useEffect(() => {
    if (gone) return;
    let live = true;
    let timer: number | undefined;
    let lastAt = 0; // when the last request went out: never closer together than intervalMs
    const load = () => {
      window.clearTimeout(timer);
      if (document.visibilityState === "hidden") return; // picked up again when visible
      const wait = lastAt + intervalMs - Date.now();
      if (wait > 0) {
        timer = window.setTimeout(load, wait); // visible again sooner than that: the rest of the wait
        return;
      }
      lastAt = Date.now();
      let stop = false;
      api
        .updates()
        .then(
          (v) => {
            if (!live) return;
            setView(v);
            setReadAt(Date.now());
            setFailed(null);
          },
          (err: unknown) => {
            if (!live) return;
            if (stopWhenGone && err instanceof ApiError && GONE.has(err.status)) {
              stop = true;
              setView(null);
              setGone(true);
              return;
            }
            setFailed(err);
          },
        )
        .finally(() => {
          if (!live || stop) return;
          setCheckedAt(Date.now());
          timer = window.setTimeout(load, intervalMs);
        });
    };
    load();
    const onVisible = () => {
      if (document.visibilityState === "visible") load();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      live = false;
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [intervalMs, stopWhenGone, gone]);
  /** The service's newest answer, from a change's reply. */
  const show = useCallback((v: UpdatesView) => {
    const at = Date.now();
    setView(v);
    setReadAt(at);
    setCheckedAt(at);
    setFailed(null);
  }, []);
  return { view, readAt, checkedAt, failed, show };
}
