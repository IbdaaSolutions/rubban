import { useCallback, useEffect, useRef, useState } from "react";

import { api, ApiError, type UpdateStep, type UpdatesView } from "../api";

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

/** 018 US1: the update the desktop app is downloading or installing now, with how far it has got.
 *  Null when none, or when no desktop app runs (a left-over working state then means nothing). */
export interface UpdateProgress {
  version: string | null;
  /** Swapping or restarting; otherwise downloading or checking the download (nothing installed). */
  installing: boolean;
  step: UpdateStep | null;
  /** Bytes, while downloading; null when unknown. */
  done: number | null;
  total: number | null;
  /** 0–100 while downloading with a known size; null otherwise (the bar then has no value). */
  percent: number | null;
}

const STEPS = new Set<string>(["download", "verify", "unpack", "check", "swap", "restart"]);
const bytes = (v: unknown) => (typeof v === "number" && Number.isFinite(v) && v >= 0 ? v : null);

export function progressOf(view: UpdatesView | null): UpdateProgress | null {
  const i = view?.state?.install;
  if (!view?.managed || !i || (i.state !== "downloading" && i.state !== "installing")) return null;
  const step = typeof i.step === "string" && STEPS.has(i.step) ? i.step : null;
  const done = step === "download" ? bytes(i.done) : null;
  const total = step === "download" ? bytes(i.total) : null;
  const percent = done !== null && total ? Math.min(100, Math.floor((done / total) * 100)) : null;
  return { version: i.version ?? null, installing: i.state === "installing", step, done, total, percent };
}

/** An update under way, or a request the desktop app has yet to pick up: poll at the busy pace. */
const underWay = (v: UpdatesView) => v.managed && (progressOf(v) !== null || v.request !== null);

/** Every mounted useUpdates: an answer one of them got from a change (Install, a setting) reaches
 *  the others at once, so the notice starts showing progress without waiting for its own poll. */
const listeners = new Set<(v: UpdatesView) => void>();

/** A poll still unanswered after this is given up (a sleeping laptop, a half-open connection). */
const STALE_MS = 30_000;

/** The refusals after which an older or closed route is left alone (the notice stops quietly). */
const GONE = new Set([401, 403, 404]);

/** ``busyMs``: the interval while an update is under way (018: the notice's percent moves). */
export function useUpdates(intervalMs: number, stopWhenGone = false, busyMs?: number) {
  const [view, setView] = useState<UpdatesView | null>(null);
  const [readAt, setReadAt] = useState<number | null>(null);
  const [checkedAt, setCheckedAt] = useState<number | null>(null);
  const [failed, setFailed] = useState<unknown>(null);
  const [gone, setGone] = useState(false);
  const busyRef = useRef(false); // the last answer showed an update under way (or asked for)
  useEffect(() => {
    if (gone) return;
    let live = true;
    let timer: number | undefined;
    let lastAt = 0; // when the last request went out: never closer together than the interval
    const every = () => (busyRef.current && busyMs ? busyMs : intervalMs);
    // The request in flight (0: none). One that has not answered after STALE_MS is given up: a
    // later load sends a new one, and the old one's answer is dropped and schedules nothing.
    let seq = 0;
    let flightSince = 0;
    const flying = () => flightSince !== 0 && Date.now() - flightSince < STALE_MS;
    let shownAt = 0; // when show() last gave an answer: an older poll's answer is dropped
    const load = () => {
      window.clearTimeout(timer);
      if (flying()) return; // its answer schedules the next poll
      if (document.visibilityState === "hidden") return; // picked up again when visible
      const wait = lastAt + every() - Date.now();
      if (wait > 0) {
        timer = window.setTimeout(load, wait); // visible again sooner than that: the rest of the wait
        return;
      }
      lastAt = Date.now();
      const sentAt = lastAt;
      const token = ++seq;
      flightSince = sentAt;
      let stop = false;
      api
        .updates()
        .then(
          (v) => {
            // Given up, or older than an answer show() gave meanwhile.
            if (!live || token !== seq || sentAt < shownAt) return;
            busyRef.current = underWay(v);
            setView(v);
            setReadAt(Date.now());
            setFailed(null);
          },
          (err: unknown) => {
            if (!live || token !== seq) return;
            if (stopWhenGone && err instanceof ApiError && GONE.has(err.status)) {
              stop = true;
              setView(null);
              setGone(true);
              return;
            }
            if (sentAt >= shownAt) setFailed(err); // never over a newer answer from show()
          },
        )
        .finally(() => {
          if (token !== seq) return; // given up: a newer request owns the chain
          flightSince = 0;
          if (!live || stop) return;
          setCheckedAt(Date.now());
          timer = window.setTimeout(load, every());
        });
    };
    load();
    // An answer from show(), in this instance or another: shown here, and the next poll at this
    // one's pace from now.
    const onShown = (v: UpdatesView) => {
      busyRef.current = underWay(v);
      const at = Date.now();
      shownAt = at;
      setView(v);
      setReadAt(at);
      setCheckedAt(at);
      setFailed(null);
      if (flying()) return; // its own answer schedules the next poll
      window.clearTimeout(timer);
      lastAt = at;
      timer = window.setTimeout(load, every());
    };
    listeners.add(onShown);
    const onVisible = () => {
      if (document.visibilityState === "visible") load();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      live = false;
      listeners.delete(onShown);
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [intervalMs, stopWhenGone, gone, busyMs]);
  /** The service's newest answer, from a change's reply: shown here and in every other instance. */
  const show = useCallback((v: UpdatesView) => {
    const at = Date.now();
    busyRef.current = underWay(v);
    setView(v);
    setReadAt(at);
    setCheckedAt(at);
    setFailed(null);
    listeners.forEach((l) => l(v));
  }, []);
  return { view, readAt, checkedAt, failed, show };
}
