import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { api } from "../api";
import { cardFor, ROOM, useLive } from "./live";
import { closeTerminal } from "./router";
import { TerminalSheet } from "./TerminalSheet";

export {
  applyFontSize,
  FONT_MAX,
  FONT_MIN,
  leaveWithCtrlBracket,
  sendTerminalKey,
  storedFontSize,
  storedPlace,
  TERMINAL_KEYS,
  type TerminalPlace,
  termOf,
} from "./TerminalSheet";

// The real session's terminal, only on request (FR-092), on the shared terminal sheet
// (TerminalSheet: a drawer, an overlay, or a full sheet on phones). The board stays live
// underneath. The terminal's content is always left-to-right and never translated (XI).
export function TerminalHost({
  thread,
  cardId = null,
}: {
  thread: string;
  cardId?: string | null;
}) {
  const { t } = useTranslation();
  const { cards, project } = useLive();
  // A launch named by the address (005 research R2) is that launch or none: never another one
  // of the same name.
  const card = cardId
    ? (cards?.find((c) => c.id === cardId) ?? null)
    : cardFor(cards, thread);
  const name = thread === ROOM ? t("room.lead") : thread;
  const close = () => closeTerminal(project, thread);
  const src = card ? `/term/${encodeURIComponent(card.id)}/` : null;
  // Check the terminal answers before showing it, so a failure reads as a sentence, never as a
  // raw error body inside the frame (akhiq T090 cycle 5).
  const [check, setCheck] = useState<{ src: string; ok: boolean } | null>(null);
  useEffect(() => {
    if (!src || !card?.terminal_available) return;
    let live = true;
    fetch(src, { credentials: "same-origin" }).then(
      (r) => live && setCheck({ src, ok: r.ok }),
      () => live && setCheck({ src, ok: false }),
    );
    return () => {
      live = false;
    };
  }, [src, card?.terminal_available]);
  const state = check?.src !== src ? "checking" : check.ok ? "ok" : "failed";
  const id = card?.id;
  // Only a session's own card says the terminal is off; until the cards arrive it is opening,
  // and a launch not among them is not running (Principle V).
  const notice = !card?.terminal_available
    ? cards === null
      ? t("terminal.opening")
      : !card
        ? t("session.not_running")
        : t(`terminal.${card.terminal_state ?? "off"}`, {
            defaultValue: t("terminal.off"),
          })
    : state === "failed"
      ? t("terminal.unavailable")
      : state === "checking"
        ? t("terminal.opening")
        : null;
  return (
    <TerminalSheet
      title={t("terminal.frame_title", { name })}
      label={t("terminal.title")}
      src={src}
      notice={notice}
      alert={card?.terminal_available === true && state === "failed"}
      leaveScroll={id ? () => api.leaveScroll(id) : null}
      onClose={close}
    />
  );
}
