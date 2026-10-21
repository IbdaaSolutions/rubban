import { useEffect, useRef, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import type { CardData } from "../api";
import { Icon } from "../components/Icon";
import { Ltr } from "../components/Ltr";
import { SessionControl, cardTarget } from "../components/SessionControl";
import { messageTime } from "../components/time";
import { takeContextFocus } from "./contextHidden";
import { ROOM } from "./live";
import { leaveWithCtrlBracket } from "./TerminalHost";

// The live session beside a thread or a queue item (005 FR-008): what this turn answers, when it
// began, the session's name and folder, the session control, and the terminal itself once the
// owner opens it here. The terminal never attaches on its own: each attach is a viewer of the
// real session (research R7). Every fact is observed or configured; one not known is a dash.
export function ContextPane({
  project,
  thread,
  name,
  card,
  onHide,
}: {
  project: string | null;
  thread: string;
  name: string; // as shown
  card: CardData | null;
  /** Beside a thread at wide widths the pane can be hidden; the thread header brings it back. */
  onHide?: () => void;
}) {
  const { t, i18n } = useTranslation();
  const [terminal, setTerminal] = useState(false);
  const close = useRef<HTMLButtonElement>(null);
  const hide = useRef<HTMLButtonElement>(null);
  // Shown again from the thread header: focus comes into the pane, on its Hide button.
  useEffect(() => {
    if (takeContextFocus("pane")) hide.current?.focus();
  }, []);
  const id = card?.id ?? null;
  // Another session in the same pane starts closed.
  const [shownFor, setShownFor] = useState(id);
  if (shownFor !== id) {
    setShownFor(id);
    setTerminal(false);
  }
  const turn = card?.turn_from
    ? t(`nav.turn.${card.turn_from.kind}`, { name: card.turn_from.name ?? "" })
    : null;
  const dash = t("context.unknown");
  return (
    <aside className="context" aria-labelledby="context-title">
      <header className="context-head">
        <h2 id="context-title" className="context-title">
          {thread === ROOM ? t("context.title_lead") : t("context.title", { name })}
        </h2>
        {terminal && (
          <button ref={close} type="button" className="button button-quiet" onClick={() => setTerminal(false)}>
            <Icon name="close" size={18} />
            <span>{t("terminal.close")}</span>
          </button>
        )}
        {onHide && (
          <button ref={hide} type="button" className="button button-quiet icon-button" aria-label={t("context.hide")} title={t("context.hide")} onClick={onHide}>
            <Icon name="forward" size={18} />
          </button>
        )}
      </header>
      {terminal && card ? (
        <PaneTerminal card={card} name={name} onLeave={() => close.current?.focus()} />
      ) : (
        <div className="context-body">
          <SessionControl target={cardTarget(project, thread, name, card)} variant="block" onTerminal={() => setTerminal(true)} />
          <dl className="facts">
            <div>
              <dt>{t("context.turn")}</dt>
              {/* "No turn running" only when the session was seen to finish its turn (idle, ready
                  to review, or a failed turn); otherwise what it answers is not known: a dash. */}
              <dd>{turn ?? (card && (card.lane === "idle" || card.lane === "ready_to_review" || card.error) && !card.turn_started_at ? t("context.no_turn") : dash)}</dd>
            </div>
            <div>
              <dt>{t("context.started")}</dt>
              <dd>{card?.turn_started_at ? messageTime(card.turn_started_at, i18n.language) : dash}</dd>
            </div>
            <div>
              <dt>{t("context.session")}</dt>
              <dd className="mono">{card?.session ? <Ltr value={card.session} /> : dash}</dd>
            </div>
            <div>
              <dt>{t("context.path")}</dt>
              <dd className="mono">{card?.path ? <Ltr value={card.path} /> : dash}</dd>
            </div>
          </dl>
        </div>
      )}
    </aside>
  );
}

/** The session's terminal inside the pane: checked before it is shown, so a failure reads as a
 *  sentence (as in the full-screen terminal), never a raw error inside the frame. */
function PaneTerminal({ card, name, onLeave }: { card: CardData; name: string; onLeave: () => void }) {
  const { t } = useTranslation();
  const frame = useRef<HTMLIFrameElement>(null);
  const src = `/term/${encodeURIComponent(card.id)}/`;
  const [state, setState] = useState<{ src: string; ok: boolean } | null>(null);
  useEffect(() => {
    let live = true;
    fetch(src, { credentials: "same-origin" }).then(
      (r) => live && setState({ src, ok: r.ok }),
      () => live && setState({ src, ok: false }),
    );
    return () => {
      live = false;
    };
  }, [src]);
  if (state?.src !== src) return <p className="context-note">{t("terminal.opening")}</p>;
  if (!state.ok) return <p className="context-note">{t("terminal.unavailable")}</p>;
  return (
    <>
      <p className="context-note terminal-hint">{t("terminal.leave_hint")}</p>
      <iframe
        ref={frame}
        className="context-terminal"
        src={src}
        title={t("terminal.frame_title", { name })}
        onLoad={() => leaveWithCtrlBracket(frame.current, onLeave)}
      />
    </>
  );
}

/** The live session as a drawer from the end side (768–1279, FR-002): a modal dialog, so focus
 *  stays in it; Escape or Close shut it and focus returns to what opened it. */
export function ContextDrawer({ onClose, children }: { onClose: () => void; children: ReactNode }) {
  const { t } = useTranslation();
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const d = dialog.current;
    if (d && !d.open) d.showModal?.();
    return () => opener?.focus(); // back to what opened it
  }, []);
  return (
    <dialog
      ref={dialog}
      className="drawer"
      aria-label={t("context.open")}
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      onClick={(e) => {
        if (e.target === dialog.current) onClose(); // a click on the backdrop
      }}
    >
      <button type="button" className="button button-quiet drawer-close" onClick={onClose}>
        <Icon name="close" size={18} />
        <span>{t("context.close")}</span>
      </button>
      {children}
    </dialog>
  );
}
