import { useId } from "react";
import { useTranslation } from "react-i18next";

import type { CardData } from "../api";
import { openTerminal } from "../app/router";
import { Icon } from "./Icon";
import { showWhy } from "./WhyNote";

// The real session, one action away (Constitution VI, 005 FR-020): Terminal · Open in Claude app,
// the same two-part control on every thread header, tile, queue item and live pane. It takes the
// few facts a card or a project summary row both carry, so a queue item of a project the board is
// not viewing reaches its own launch (research R2). A part that cannot work is shown disabled with
// its reason, never hidden as if the session had none; a press on it shows that reason on screen
// (010 FR-011: a touch screen never shows a title).
export interface SessionTarget {
  project: string | null;
  thread: string; // "room" for the lead, else the member's name
  name: string; // as shown
  card: string | null; // the launch id; null: no session runs
  terminal_state: CardData["terminal_state"] | null;
  remote_control_url: string | null;
}

/** The target of a live card. */
export function cardTarget(project: string | null, thread: string, name: string, card: CardData | null): SessionTarget {
  return {
    project,
    thread,
    name,
    card: card?.id ?? null,
    terminal_state: card ? card.terminal_state : null,
    remote_control_url: card?.remote_control?.url ?? null,
  };
}

export function SessionControl({
  target,
  variant = "full",
  onTerminal,
  terminalId,
  showReasons = false,
}: {
  target: SessionTarget;
  /** An id for the Terminal part (the thread header's, where the terminal returns focus). */
  terminalId?: string;
  variant?: "full" | "icon" | "block";
  /** Where Terminal opens instead of the full-screen route (the context pane). */
  onTerminal?: () => void;
  /** Say why a part cannot work as visible text under the control (the needs-you item), not only
   *  to assistive tech and on press. */
  showReasons?: boolean;
}) {
  const { t } = useTranslation();
  const running = target.card !== null;
  const terminalWhy = !running
    ? t("session.not_running")
    : target.terminal_state === "off"
      ? t("terminal.off")
      : target.terminal_state === "missing"
        ? t("terminal.missing")
        : null;
  const appWhy = !running ? t("session.not_running") : target.remote_control_url ? null : t("session.no_app");
  const icon = variant === "icon";
  // An unavailable part stays focusable with its reason (aria-disabled + description), so
  // keyboard and screen-reader users hear why, not just that it is off.
  const id = useId();
  // One reason said once: when both parts are off for the same reason, both point to it.
  const appWhyId = appWhy !== null && appWhy === terminalWhy ? `${id}-t` : `${id}-a`;
  const whyClass = showReasons ? "session-why" : "visually-hidden";
  return (
    <span className={`session-control session-control-${variant}`} role="group" aria-label={t("session.label", { name: target.name })}>
      <button
        id={terminalId}
        type="button"
        className="session-part touch-target"
        aria-disabled={terminalWhy !== null || undefined}
        aria-describedby={terminalWhy ? `${id}-t` : undefined}
        title={terminalWhy ?? (icon ? t("session.terminal_named", { name: target.name }) : undefined)}
        aria-label={icon ? t("session.terminal_named", { name: target.name }) : undefined}
        onClick={(e) => {
          if (terminalWhy !== null) {
            showWhy(terminalWhy, e.currentTarget);
            return;
          }
          if (onTerminal) onTerminal();
          else openTerminal(target.project, target.thread, target.card);
        }}
      >
        <Icon name="terminal" size={18} />
        {!icon && <span>{t("thread.terminal")}</span>}
      </button>
      {appWhy === null && target.remote_control_url ? (
        <a
          className="session-part touch-target"
          href={target.remote_control_url}
          target="_blank"
          rel="noreferrer noopener"
          title={icon ? t("session.app_named", { name: target.name }) : undefined}
          aria-label={icon ? t("session.app_named", { name: target.name }) : undefined}
        >
          <Icon name="open_app" size={18} />
          {!icon && (
            <>
              <span className="long">{t("card.open_remote")}</span>
              <span className="short" aria-hidden="true">
                {t("session.claude_app")}
              </span>
            </>
          )}
        </a>
      ) : (
        <button
          type="button"
          className="session-part touch-target"
          aria-disabled="true"
          aria-describedby={appWhyId}
          title={appWhy ?? undefined}
          onClick={(e) => appWhy && showWhy(appWhy, e.currentTarget)}
          aria-label={icon ? t("session.app_named", { name: target.name }) : undefined}
        >
          <Icon name="open_app" size={18} />
          {!icon && (
            <>
              <span className="long">{t("card.open_remote")}</span>
              <span className="short" aria-hidden="true">
                {t("session.claude_app")}
              </span>
            </>
          )}
        </button>
      )}
      {terminalWhy && (
        <span className={whyClass} id={`${id}-t`}>
          {terminalWhy}
        </span>
      )}
      {appWhy && appWhy !== terminalWhy && (
        <span className={whyClass} id={`${id}-a`}>
          {appWhy}
        </span>
      )}
    </span>
  );
}
