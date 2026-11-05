import { type ReactNode, useEffect, useLayoutEffect, useRef } from "react";
import { useTranslation } from "react-i18next";

import { Ltr, slot, withIslands } from "../../components/Ltr";
import {
  attachTerminal,
  fitTerminal,
  releaseTerminal,
  setTerminalLabel,
  type TerminalSnapshot,
  useTerminal,
} from "./terminalStore";

// 016: where a terminal shows. The terminal itself lives in terminalStore.ts, so this can mount,
// unmount and move anywhere with no effect on its connection (FR-008). The terminal's own content
// is always left to right and never translated (XI); the state lines around it are the catalogue's,
// in the page's direction, and say in words what state it is in (V, XII).

/** What to tell the person now, if anything. The size line has its numbers as an island. */
function stateLine(state: TerminalSnapshot, t: (key: string, o?: Record<string, unknown>) => string): { text: string; alert: boolean } | null {
  switch (state.status) {
    case "opening":
      return { text: t("terminal.opening"), alert: false };
    case "reconnecting":
      return { text: t("terminal.state.reconnecting"), alert: false };
    case "rebuilding":
      return { text: t("terminal.state.rebuilding"), alert: false };
    case "failed":
      return { text: t("terminal.unavailable"), alert: true };
    case "signed_out":
      return { text: t("errors.signed_out"), alert: true };
    case "forbidden":
      return { text: t("terminal.state.forbidden"), alert: true };
    case "ended":
      return { text: t("terminal.state.ended"), alert: false };
    case "live":
      if (state.rebuilt) return { text: t("terminal.state.rebuilding"), alert: false };
      break;
  }
  if (state.copy === "failed") return { text: t("terminal.copy_failed"), alert: true };
  if (state.copy === "copied") return { text: t("terminal.copied"), alert: false };
  return null;
}

export function TerminalSurface({
  termKey,
  path,
  title,
  leaveTo,
  keep = false,
  className = "terminal-frame",
  notice = null,
}: {
  /** One live terminal per key (``card:<id>``, or the console's). */
  termKey: string;
  /** Its socket's path. */
  path: string;
  /** Names the terminal for assistive technology. */
  title: string;
  /** Where Ctrl+] takes focus (FR-015). */
  leaveTo: () => HTMLElement | null;
  /** true: it stays connected after this surface goes (until the store's idle limit), for a place
   *  that will show it again; false: it closes with its last surface. */
  keep?: boolean;
  className?: string;
  /** Something else to say over a live terminal (the board's feed is down, Thread.tsx). */
  notice?: string | null;
}) {
  const { t } = useTranslation();
  const state = useTerminal(termKey);
  const place = useRef<HTMLDivElement>(null);

  const leave = useRef(leaveTo);
  useLayoutEffect(() => {
    leave.current = leaveTo;
  });

  useLayoutEffect(() => {
    const el = place.current;
    if (!el) return;
    return attachTerminal(termKey, path, el, () => leave.current()?.focus());
  }, [termKey, path]);

  useEffect(() => {
    if (keep) return;
    return () => releaseTerminal(termKey);
  }, [termKey, keep]);

  useEffect(() => {
    setTerminalLabel(termKey, t("terminal.input_label"));
  }, [termKey, t, state.ready]);

  useEffect(() => {
    const el = place.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    let frame = 0;
    const watch = new ResizeObserver(() => {
      window.cancelAnimationFrame(frame);
      frame = window.requestAnimationFrame(() => fitTerminal(termKey));
    });
    watch.observe(el);
    return () => {
      window.cancelAnimationFrame(frame);
      watch.disconnect();
    };
  }, [termKey]);

  const line = stateLine(state, t) ?? (notice === null ? null : { text: notice, alert: true });
  let sizeNote: ReactNode = null;
  if (state.size && !state.size.mine)
    sizeNote = withIslands(t("terminal.state.other_size", { size: slot("size") }), {
      size: <Ltr value={`${state.size.cols}×${state.size.rows}`} />,
    });
  // The font leaves the size line its room (terminalStore.ts): worked out again as it comes and goes.
  const noted = sizeNote !== null;
  useLayoutEffect(() => fitTerminal(termKey), [termKey, noted]);

  return (
    <div className={`${className} terminal-surface`} role="group" aria-label={title} data-terminal={termKey} data-status={state.status}>
      <div ref={place} className="terminal-place-host" />
      {/* Over the terminal, in room the font leaves it. Kept in place, unseen, while another line
          speaks: its going would change the font for a moment. */}
      {noted && (
        <p className="terminal-size-note" role="status" data-quiet={state.status === "live" ? undefined : ""}>
          {sizeNote}
        </p>
      )}
      {/* Over the terminal: appearing never changes the session's size. */}
      {line && (
        <p className="terminal-state" role={line.alert ? "alert" : "status"}>
          {line.text}
        </p>
      )}
    </div>
  );
}
