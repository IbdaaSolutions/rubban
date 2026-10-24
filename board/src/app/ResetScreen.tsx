import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, ApiError } from "../api";
import { Ltr, slot, withIslands } from "../components/Ltr";

// 012 US8 (FR-032a): while Rubban is being reset, and once it has been, the board says so in one
// steady page instead of the errors every refused request would give (503 `resetting`), and
// instead of a sign-in form no one can use (every account is gone). What it shows is what the
// service answers: it asks who is signed in every few seconds; "being reset" while the service
// says `resetting` (or cannot be reached), "has been reset" once the sign-in is gone.

const RESET_EVENT = "rubban:reset";
/** The phases of a reset under way (research R11); after a start, the summary may also say
 *  "interrupted" or "finished", which are notes about one that was cut short. */
export const RESET_UNDER_WAY: ReadonlySet<string> = new Set(["stopping", "deleting"]);
const POLL_MS = 2000;
const COMMAND = "rub up"; // a command: never translated, shown left to right

/** Say that Rubban is being reset (its phase when known): the board shows this page. */
export function announceReset(phase: string | null): void {
  window.dispatchEvent(new CustomEvent<string | null>(RESET_EVENT, { detail: phase }));
}

/** The reset seen on this device (its phase, or null when unknown); undefined: none. */
export function useResetSeen(): [string | null | undefined, () => void] {
  const [phase, setPhase] = useState<string | null | undefined>(undefined);
  useEffect(() => {
    const on = (e: Event) => setPhase((e as CustomEvent<string | null>).detail ?? null);
    window.addEventListener(RESET_EVENT, on);
    return () => window.removeEventListener(RESET_EVENT, on);
  }, []);
  return [phase, () => setPhase(undefined)];
}

type Seen = "underway" | "done" | "signed_in";

export function ResetScreen({ phase, onBack }: { phase: string | null; onBack: () => void }) {
  const { t } = useTranslation();
  const [seen, setSeen] = useState<Seen>("underway");
  useEffect(() => {
    let live = true;
    const ask = () => {
      api.me().then(
        () => live && setSeen("signed_in"),
        (err: unknown) => {
          if (!live) return;
          setSeen(err instanceof ApiError && err.status === 401 ? "done" : "underway");
        },
      );
    };
    ask();
    const timer = window.setInterval(ask, POLL_MS);
    return () => {
      live = false;
      window.clearInterval(timer);
    };
  }, []);
  if (seen === "done")
    return (
      <section className="page reset-screen" aria-labelledby="reset-title">
        <div className="panel panel-wide">
          <h1 id="reset-title">{t("reset_state.done_title")}</h1>
          <p role="status">
            {withIslands(t("reset_state.done_body", { command: slot("command") }), {
              command: (
                <code>
                  <Ltr value={COMMAND} />
                </code>
              ),
            })}
          </p>
        </div>
      </section>
    );
  return (
    <section className="page reset-screen" aria-labelledby="reset-title">
      <div className="panel panel-wide">
        <h1 id="reset-title">{t("reset_state.title")}</h1>
        <p role="status">
          {phase ? t(`reset_state.phase.${phase}`, { defaultValue: t("reset_state.body") }) : t("reset_state.body")}
        </p>
        <p>{t("reset_state.note")}</p>
        {seen === "signed_in" && (
          <div className="action-buttons">
            <button type="button" className="button" onClick={onBack}>
              {t("reset_state.back")}
            </button>
          </div>
        )}
      </div>
    </section>
  );
}
