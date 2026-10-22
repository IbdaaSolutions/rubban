import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, type About } from "../api";
import { Ltr } from "../components/Ltr";
import { useTicker } from "../components/ticker";
import { relativeAge } from "../components/time";
import { percentText, PLAN_MAX_AGE_S, planAge, planView, resetText, type PlanWindowView } from "../components/usage";
import { openConsole, useConsoleOffered, useConsoleUnavailable } from "./consoleStore";
import { useLive } from "./live";
import { Icon } from "../components/Icon";

// The app footer (005 FR-024): whether the board is connected, Rubban's version, and Claude
// Code's with whether it meets the recorded minimum (the existing version check). 008 US4: the
// account-wide plan windows, from the newest status-line sample, with source and age.
export function useAbout(): About | null {
  const [about, setAbout] = useState<About | null>(null);
  useEffect(() => {
    api.about().then(setAbout, () => setAbout(null));
  }, []);
  return about;
}

export function Versions({ about }: { about: About | null }) {
  const { t } = useTranslation();
  if (!about) return null;
  const c = about.claude;
  return (
    <>
      <span>{t("footer.rubban", { version: about.rubban })}</span>
      <span>
        {c.version === null
          ? t("footer.claude_unknown")
          : t(c.meets === false ? "footer.claude_below" : "footer.claude_meets", { version: c.version, minimum: c.minimum })}
      </span>
    </>
  );
}

export function Connection() {
  const { t } = useTranslation();
  const { online } = useLive();
  return (
    <span className={`footer-conn ${online ? "status-ready_to_review" : "status-waiting_on_me"}`} role="status">
      <span className="footer-dot" aria-hidden="true" />
      {online ? t("footer.connected") : t("header.reconnecting")}
    </span>
  );
}

/** The plan windows (008 US4): "5-hour 41% resets 18:47 · Week 12%". Hidden when there is no
 * reading or the newest is older than 6 h, which the board works out itself, with no new event
 * (research U6). A window whose reset time has passed shows "—": it has reset since. */
export function PlanWindows() {
  const { t, i18n } = useTranslation();
  const { plan, serviceNow } = useLive();
  // This device's clock and the service's, read together outside render, at each tick.
  const [clock, setClock] = useState(() => ({ local: Date.now(), service: serviceNow().getTime() }));
  // Ages move on; and exactly at the next boundary (6 h old, or a reset time) it is redrawn.
  const ticks = useTicker(30_000); // the shared clock
  useEffect(() => {
    const tick = () => setClock({ local: Date.now(), service: serviceNow().getTime() });
    tick(); // a new reading is aged from now, and again at every tick
  }, [serviceNow, plan, ticks]);
  useEffect(() => {
    if (!plan) return;
    // Measured from now, not from the last tick, which may be up to 30 s old.
    const local = Date.now();
    const service = clock.service + (local - clock.local);
    const age = planAge(plan.value, plan.receivedAt, local, service);
    const waits: number[] = [];
    if (age !== null) waits.push((PLAN_MAX_AGE_S - age) * 1000);
    for (const w of [plan.value.five, plan.value.week]) {
      const at = w?.resets_at ? Date.parse(w.resets_at) : NaN;
      if (!Number.isNaN(at)) waits.push(at - service);
    }
    const next = Math.min(...waits.filter((ms) => ms >= 0)); // at the boundary itself: just after it
    if (!Number.isFinite(next)) return;
    const id = window.setTimeout(
      () => setClock({ local: Date.now(), service: serviceNow().getTime() }),
      Math.min(next + 50, 2 ** 31 - 1),
    );
    return () => window.clearTimeout(id);
  }, [plan, clock, serviceNow]);

  if (!plan) return null;
  const service = clock.service;
  const age = planAge(plan.value, plan.receivedAt, clock.local, service);
  const view = planView(plan.value, age, service);
  if (!view || age === null) return null;
  const source = t("usage.plan.source", { age: relativeAge(age, i18n.language) });
  const locale = i18n.language;
  const one = (label: string, w: PlanWindowView) => {
    if (w === null || w === "past") {
      const why = t(w === "past" ? "usage.plan.reset_passed" : "usage.missing.field");
      return (
        <span className="plan-w" title={why}>
          <span>{label}</span>
          <span>{t("context.unknown")}</span>
          <span className="visually-hidden">{why}</span>
        </span>
      );
    }
    const pct = percentText(w.pct, locale);
    const resets = resetText(w.resetsAt, locale, new Date(service));
    return (
      <span className="plan-w">
        <span>{label}</span>
        <span
          className="ctx-meter"
          role="meter"
          aria-label={label}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={w.pct}
          aria-valuetext={pct}
        >
          <span className="ctx-fill" style={{ inlineSize: `${Math.max(0, Math.min(100, w.pct))}%` }} />
        </span>
        <span className="plan-pct" aria-hidden="true">
          <Ltr value={pct} />
        </span>
        {resets && <span>{t("usage.resets", { time: resets })}</span>}
      </span>
    );
  };
  return (
    <span className="plan" role="group" aria-label={t("usage.plan.label")} title={source}>
      {one(t("usage.plan.five"), view.five)}
      {one(t("usage.plan.week"), view.week)}
      <span className="visually-hidden">{source}</span>
    </span>
  );
}

export function AppFooter() {
  const { t } = useTranslation();
  const about = useAbout();
  const offered = useConsoleOffered();
  const missing = useConsoleUnavailable();
  return (
    <footer className="app-footer" aria-label={t("footer.versions")}>
      <Connection />
      <Versions about={about} />
      <PlanWindows />
      {offered && (
        <button type="button" className="button button-quiet footer-console" onClick={() => openConsole()}>
          <Icon name="shell" size={16} />
          <span>{t("console.title")}</span>
          {missing && <span className="entry-note">{t("console.unavailable_short")}</span>}
        </button>
      )}
    </footer>
  );
}
