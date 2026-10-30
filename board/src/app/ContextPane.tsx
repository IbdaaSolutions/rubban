import { useEffect, useRef, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { api, type CardData } from "../api";
import { Icon } from "../components/Icon";
import { Ltr } from "../components/Ltr";
import { Modal } from "../components/Modal";
import { SessionControl, cardTarget } from "../components/SessionControl";
import { messageTime } from "../components/time";
import { takeContextFocus } from "./contextHidden";
import { FileViewer } from "./FileViewer";
import type { OpenFile } from "./fileView";
import { ToolPane } from "./WorkbenchPanes";
import type { OpenTool } from "./workbench";
import { ROOM } from "./live";
import { leaveWithCtrlBracket } from "./TerminalHost";
import { installScrollGate } from "./scrollKeys";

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
  file = null,
  tool = null,
  local = false,
}: {
  project: string | null;
  thread: string;
  name: string; // as shown
  card: CardData | null;
  /** 004 US4: a file a reply named, shown here instead of the session until it is closed. */
  file?: OpenFile | null;
  /** 007: a workbench tool (Files, PRs & CI, Memory, Partner) opened from the toolbar, shown here until it is closed. */
  tool?: OpenTool | null;
  /** Whether "Open on this computer" is offered (the service's `me.local`). */
  local?: boolean;
  /** Beside a thread at wide widths the pane can be hidden; the thread header brings it back. */
  onHide?: () => void;
}) {
  const { t } = useTranslation();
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
  // The pane's `file` mode (004 US4): Close goes back to the live session.
  // The pane's tool mode (007): a file opened from it is shown in its place, and Close goes back
  // to the list (kept, hidden, so focus returns to the row that opened the file).
  if (file || tool)
    return (
      <aside className={file ? "context context-file" : "context context-tool"}>
        {tool && (
          <div className="context-tool-body" hidden={file !== null}>
            <ToolPane tool={tool} variant="pane" />
          </div>
        )}
        {file && <FileViewer key={`${file.conversation}\u0000${file.file.rel}\u0000${file.version?.id ?? ""}`} open={file} local={local} variant="pane" />}
      </aside>
    );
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
        <PaneTerminal cardId={card.id} title={t("terminal.frame_title", { name })} onLeave={() => close.current?.focus()} />
      ) : (
        <div className="context-body">
          <SessionControl target={cardTarget(project, thread, name, card)} variant="block" onTerminal={() => setTerminal(true)} />
          <SessionFacts card={card} />
        </div>
      )}
    </aside>
  );
}

/** The session's own facts (005 FR-008): what this turn answers, when it began, the session's
 *  name and folder. Every fact is observed or configured; one not known is a dash. */
export function SessionFacts({ card }: { card: CardData | null }) {
  const { t, i18n } = useTranslation();
  const turn = card?.turn_from
    ? t(`nav.turn.${card.turn_from.kind}`, { name: card.turn_from.name ?? "" })
    : null;
  const dash = t("context.unknown");
  return (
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
  );
}

/** A terminal inside the pane, by its card (a session's, or 007's partner shell): checked before
 *  it is shown, so a failure reads as a sentence (as in the full-screen terminal), never a raw
 *  error inside the frame. Always left to right and never translated (Constitution XI). */
export function PaneTerminal({ cardId, title, onLeave }: { cardId: string; title: string; onLeave: () => void }) {
  const { t } = useTranslation();
  const frame = useRef<HTMLIFrameElement>(null);
  const src = `/term/${encodeURIComponent(cardId)}/`;
  const [state, setState] = useState<{ src: string; ok: boolean } | null>(null);
  const stopGateLook = useRef<() => void>(() => undefined);
  useEffect(() => () => stopGateLook.current(), []);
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
        title={title}
        dir="ltr"
        onLoad={() => {
          leaveWithCtrlBracket(frame.current, onLeave);
          // 010 FR-020: the first key after a scroll leaves tmux copy mode first (scrollKeys.ts).
          stopGateLook.current();
          stopGateLook.current = installScrollGate(frame.current, () => api.leaveScroll(cardId));
        }}
      />
    </>
  );
}

/** The live session as a drawer from the end side (768–1279, FR-002): a modal dialog, so focus
 *  stays in it; Escape or Close shut it and focus returns to what opened it. */
export function ContextDrawer({ onClose, children }: { onClose: () => void; children: ReactNode }) {
  const { t } = useTranslation();
  return (
    <Modal className="drawer" label={t("context.open")} onClose={onClose} backdropClose>
      <button type="button" className="button button-quiet drawer-close" onClick={onClose}>
        <Icon name="close" size={18} />
        <span>{t("context.close")}</span>
      </button>
      {children}
    </Modal>
  );
}
