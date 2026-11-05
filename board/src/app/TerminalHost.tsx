import type { TFunction } from "i18next";
import { useTranslation } from "react-i18next";

import type { CardData } from "../api";
import { cardFor, ROOM, useLive } from "./live";
import { closeTerminal } from "./router";
import { cardTerminal } from "./terminal/terminalRoutes";
import { TerminalSheet } from "./TerminalSheet";

/** Only a session's own card says the terminal is off; until the cards arrive it is opening, and a
 *  launch not among them is not running (Principle V). From there on the terminal says its own
 *  state, from its socket (terminal/TerminalSurface.tsx). */
export function terminalNotice(t: TFunction, cards: readonly CardData[] | null, card: CardData | null): string | null {
  if (card?.terminal_available) return null;
  if (cards === null) return t("terminal.opening");
  if (!card) return t("session.not_running");
  return t("terminal.off");
}

// 016: a session's terminal in the floating window, when its place on this device is Overlay or
// Floating (Docked is the session's main area: Thread.tsx). The board stays live underneath. The
// terminal's content is always left-to-right and never translated (XI).
export function TerminalHost({
  thread,
  cardId = null,
  onClose,
}: {
  thread: string;
  cardId?: string | null;
  /** How it closes when not from a thread's own address (a conversation's). */
  onClose?: () => void;
}) {
  const { t } = useTranslation();
  const { cards, project } = useLive();
  // A launch named by the address (005 research R2) is that launch or none: never another one
  // of the same name.
  const card = cardId
    ? (cards?.find((c) => c.id === cardId) ?? null)
    : cardFor(cards, thread);
  const name = thread === ROOM ? t("room.lead") : thread;
  return (
    <TerminalSheet
      title={t("terminal.frame_title", { name })}
      label={t("terminal.title")}
      terminal={card ? cardTerminal(card.id) : null}
      notice={terminalNotice(t, cards, card)}
      onClose={onClose ?? (() => closeTerminal(project, thread))}
    />
  );
}
