import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, ApiError, type ConsoleState } from "../api";
import { Icon } from "../components/Icon";
import { closeConsole, useConsoleOpen } from "./consoleStore";
import { TerminalSheet } from "./TerminalSheet";

// 009: the rub console, on the same sheet as a session's terminal (010 key bar, text size,
// drawer or overlay). It opens this sign-in's console for the project being viewed (the service
// reuses one already running), then checks every few seconds that it still runs, so an ended
// console (exit, idle, signed out) says so rather than leaving a dead frame (Principle V). The
// terminal's content is rub's own, left-to-right and never translated (XI).
const CHECK_MS = 3000;

type Phase =
  | { kind: "opening" }
  | { kind: "running"; attempt: number }
  | { kind: "ended" }
  | { kind: "unreachable" }
  | { kind: "failed" }
  | { kind: "unavailable"; reason: ConsoleState["reason"] };

/** No answer at all (status 0) is the service out of reach; any answer is the service's own. */
const unreachable = (e: unknown) => !(e instanceof ApiError) || e.status === 0;

/** ``project``: the one the address names (none on Home and the other views outside a project,
 *  FR-005), never the live feed's last viewed one. */
export function ConsoleHost({ project }: { project: string | null }) {
  const open = useConsoleOpen();
  return open ? <ConsoleSheet project={project} /> : null;
}

const REASONS = new Set(["ttyd_missing", "tmux_missing"]);

function ConsoleSheet({ project }: { project: string | null }) {
  const { t } = useTranslation();
  const [from] = useState(project); // the project being viewed when it opened
  const [attempt, setAttempt] = useState(0);
  const [phase, setPhase] = useState<Phase>({ kind: "opening" });

  useEffect(() => {
    let live = true;
    api.openConsole(from).then(
      (s) => {
        if (!live) return;
        if (s.state === "running") setPhase({ kind: "running", attempt });
        else if (s.state === "unavailable")
          setPhase(REASONS.has(s.reason ?? "") ? { kind: "unavailable", reason: s.reason } : { kind: "failed" });
        else setPhase({ kind: "ended" });
      },
      (e: unknown) => {
        if (!live) return;
        // FR-012: the service says why it cannot start one here (ttyd or tmux missing).
        if (e instanceof ApiError && e.code === "console_unavailable" && REASONS.has(String(e.params.reason)))
          setPhase({ kind: "unavailable", reason: e.params.reason === "tmux_missing" ? "tmux_missing" : "ttyd_missing" });
        else setPhase({ kind: unreachable(e) ? "unreachable" : "failed" });
      },
    );
    return () => {
      live = false;
    };
  }, [from, attempt]);

  const running = phase.kind === "running";
  useEffect(() => {
    if (!running) return;
    let live = true; // an answer that arrives after this console was ended or reopened is old
    const id = window.setInterval(() => {
      api.console().then(
        (s) => {
          if (live && s.state !== "running") setPhase({ kind: "ended" });
        },
        (e: unknown) => {
          if (!live) return;
          // Only the service's own word ends it: no console (404). Out of reach is said so; any
          // other answer leaves the state as it was, to be checked again (Principle V).
          if (unreachable(e)) setPhase({ kind: "unreachable" });
          else if (e instanceof ApiError && e.status === 404) setPhase({ kind: "ended" });
        },
      );
    }, CHECK_MS);
    return () => {
      live = false;
      window.clearInterval(id);
    };
  }, [running]);

  const again = () => {
    setPhase({ kind: "opening" });
    setAttempt((n) => n + 1);
  };
  const end = () => {
    api.endConsole().then(
      () => setPhase({ kind: "ended" }),
      (e: unknown) => {
        // A refused End leaves the console running: the sheet stays as it is.
        if (unreachable(e)) setPhase({ kind: "unreachable" });
        else if (e instanceof ApiError && e.status === 404) setPhase({ kind: "ended" });
      },
    );
  };
  const notice =
    phase.kind === "running"
      ? null
      : phase.kind === "unavailable"
        ? t(phase.reason === "tmux_missing" ? "console.unavailable_tmux" : "console.unavailable_ttyd")
        : t(`console.${phase.kind}`);
  const retry = phase.kind === "ended" || phase.kind === "unreachable" || phase.kind === "failed";
  return (
    <TerminalSheet
      title={t("console.title")}
      label={t("console.title")}
      // A new address per opening, so a reopened console is a fresh frame.
      src={running ? `/console/?n=${phase.attempt}` : null}
      notice={notice}
      alert={phase.kind === "failed" || phase.kind === "unreachable"}
      noticeActions={
        retry ? (
          <button type="button" className="button touch-target" onClick={again}>
            {t("console.open_again")}
          </button>
        ) : null
      }
      leaveScroll={running ? () => api.consoleLeaveScroll() : null}
      onClose={closeConsole}
      returnFocus={false} // consoleStore returns it to the entry that opened the console
      actions={
        running ? (
          <button type="button" className="button button-quiet touch-target terminal-end" onClick={end} aria-label={t("console.end")}>
            <Icon name="interrupt" size={18} />
            <span aria-hidden="true">{t("console.end")}</span>
          </button>
        ) : null
      }
    />
  );
}

