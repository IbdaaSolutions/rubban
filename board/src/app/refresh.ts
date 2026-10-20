import { useEffect, useRef } from "react";

import { useLive } from "./live";

// Views that load their own data (history) refresh when the live feed reports a change or comes
// back after a disconnect (Constitution V: never leave old data looking current). Refreshes are
// throttled: at most one per `gapMs`, the last change always followed by one.
export function useLiveRefresh(refresh: () => void, gapMs = 2000): void {
  const { revision } = useLive();
  const latest = useRef(refresh);
  const lastRun = useRef(0);
  const timer = useRef<number | undefined>(undefined);
  const seen = useRef(revision);

  useEffect(() => {
    latest.current = refresh;
  }, [refresh]);

  useEffect(() => {
    if (lastRun.current === 0) lastRun.current = Date.now(); // the view's own first load
  }, []);

  useEffect(() => {
    if (seen.current === revision) return; // nothing new since mount
    seen.current = revision;
    if (timer.current !== undefined) return; // one already waiting covers this change too
    const wait = Math.max(0, lastRun.current + gapMs - Date.now());
    timer.current = window.setTimeout(() => {
      timer.current = undefined;
      lastRun.current = Date.now();
      latest.current();
    }, wait);
  }, [revision, gapMs]);

  useEffect(
    () => () => {
      if (timer.current !== undefined) window.clearTimeout(timer.current);
    },
    [],
  );
}
